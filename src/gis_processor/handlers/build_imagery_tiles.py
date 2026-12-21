"""``build_imagery_tiles`` 算子：影像 Web Mercator XYZ 瓦片金字塔切片。

流程：参数校验 → 从 gis-cog（``artifact_key``）优先或 gis-raw（``raw_key``）安全下载
源影像到任务目录 → 独立 GDAL 子进程生成 XYZ 瓦片（容器内优先 ``gdal2tiles``；
本地缺少该工具时回退为逐瓦片 ``gdalwarp``）→ 安全上传到 ``gis-cog`` 桶的
``tiles/{targetDatasetId}/{z}/{x}/{y}.{format}`` → 回写派生目标数据集的
``artifact_key='tiles/{targetDatasetId}'``、``bbox``、``meta_json``、``status=ready``。

任务由控制面预创建派生影像数据集（``job.dataset_id = targetDatasetId``），源影像
数据集 ID 位于 ``params_json.sourceDatasetId``；源数据集只读。
"""

from __future__ import annotations

import json
import math
import re
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import (
    GdalCommandError,
    GdalNotFoundError,
    HandlerError,
    JobContext,
    JobHandler,
    TaskCanceledError,
)
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate
from gis_processor.storage.s3_client import (
    UploadCanceledError,
    build_imagery_tiles_prefix,
    safe_suffix_from_key,
)

_LOGGER = get_logger(__name__)

_MIN_ZOOM = 0
_MAX_ZOOM = 22
_TILE_SIZES = (256, 512)
_FORMAT_EXTENSIONS = {"png": "png", "webp": "webp", "jpg": "jpg"}
_FORMAT_DRIVERS = {"png": "PNG", "webp": "WEBP", "jpg": "JPEG"}
_RESAMPLING_GDAL = {"bilinear": "bilinear", "nearest": "near", "cubic": "cubic"}
_TILE_FILE_RE = re.compile(r"^(?P<z>[0-9]+)/(?P<x>[0-9]+)/(?P<y>[0-9]+)\.(?P<ext>png|webp|jpe?g)$")
_RASTER_SUFFIXES = frozenset(
    {".tif", ".tiff", ".img", ".jp2", ".j2k", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
)
_WEB_MERCATOR_MAX_LAT = 85.05112878
_WORLD_HALF = 20037508.342789244
# 本地回退（逐瓦片 gdalwarp）的瓦片数上限，避免缺 gdal2tiles 时产生不可控子进程数。
_MAX_FALLBACK_TILES = 4096


def _int_param(
    params: Mapping[str, Any], name: str, default: int, minimum: int, maximum: int
) -> int:
    value = params.get(name)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise HandlerError(f"{name} 必须是整数")
    if value < minimum or value > maximum:
        raise HandlerError(f"{name} 必须在 {minimum}-{maximum} 之间")
    return int(value)


def _positive_int(params: Mapping[str, Any], name: str) -> int:
    value = params.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HandlerError(f"{name} 必须是正整数")
    return int(value)


def _string_choice(
    params: Mapping[str, Any],
    name: str,
    default: str,
    choices: tuple[str, ...],
) -> str:
    value = params.get(name)
    if value is None:
        return default
    if not isinstance(value, str):
        raise HandlerError(f"{name} 必须是字符串")
    normalized = value.strip().lower()
    if normalized not in choices:
        raise HandlerError(f"{name} 仅支持 {' / '.join(choices)}")
    return normalized


def _valid_bbox(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    numbers: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        number = float(item)
        if not math.isfinite(number):
            return None
        numbers.append(number)
    west, south, east, north = numbers
    if west > east or south > north:
        return None
    if west < -180.0 or east > 180.0 or south < -90.0 or north > 90.0:
        return None
    return (west, south, east, north)


def _bbox_from_gdalinfo(info: Mapping[str, Any]) -> tuple[float, float, float, float] | None:
    """从 gdalinfo -json 的 wgs84Extent 解析 WGS84 范围（无 georeference 时返回 None）。"""

    extent = info.get("wgs84Extent")
    if not isinstance(extent, Mapping):
        return None
    coordinates = extent.get("coordinates")
    min_lng = math.inf
    min_lat = math.inf
    max_lng = -math.inf
    max_lat = -math.inf
    found = False

    def visit(value: Any) -> None:
        nonlocal min_lng, min_lat, max_lng, max_lat, found
        if not isinstance(value, (list, tuple)) or not value:
            return
        if isinstance(value[0], (int, float)) and not isinstance(value[0], bool):
            if len(value) < 2:
                return
            lng, lat = value[0], value[1]
            if (
                isinstance(lng, (int, float))
                and isinstance(lat, (int, float))
                and math.isfinite(float(lng))
                and math.isfinite(float(lat))
            ):
                min_lng = min(min_lng, float(lng))
                max_lng = max(max_lng, float(lng))
                min_lat = min(min_lat, float(lat))
                max_lat = max(max_lat, float(lat))
                found = True
            return
        for item in value:
            visit(item)

    visit(coordinates)
    if not found:
        return None
    return _valid_bbox((min_lng, min_lat, max_lng, max_lat))


def _has_gdal2tiles(ctx: JobContext) -> bool:
    """只做可用性探测；真正解析/启动仍由 ctx.run_gdal / GdalRunner 完成。"""

    bin_dir = ctx.settings.gdal_bin_dir
    if bin_dir is not None:
        candidates = (
            ["gdal2tiles.exe", "gdal2tiles"] if Path(bin_dir).suffix == "" else ["gdal2tiles"]
        )
        return any((Path(bin_dir) / name).is_file() for name in candidates)
    return bool(shutil.which("gdal2tiles") or shutil.which("gdal2tiles.py"))


def _tile_ranges(
    bbox: tuple[float, float, float, float], min_zoom: int, max_zoom: int
) -> list[tuple[int, int, int, int, int]]:
    """返回每个 zoom 的 ``(z, x_min, x_max, y_min, y_max)``（含端点，已夹紧）。"""

    west, south, east, north = bbox
    ranges: list[tuple[int, int, int, int, int]] = []
    for zoom in range(min_zoom, max_zoom + 1):
        count = 1 << zoom
        x_min = max(0, min(count - 1, math.floor((west + 180.0) / 360.0 * count)))
        x_max = max(0, min(count - 1, math.floor((east + 180.0) / 360.0 * count)))
        clamped_north = max(-_WEB_MERCATOR_MAX_LAT, min(_WEB_MERCATOR_MAX_LAT, north))
        clamped_south = max(-_WEB_MERCATOR_MAX_LAT, min(_WEB_MERCATOR_MAX_LAT, south))
        north_rad = math.radians(clamped_north)
        south_rad = math.radians(clamped_south)
        y_min = math.floor((1.0 - math.asinh(math.tan(north_rad)) / math.pi) / 2.0 * count)
        y_max = math.floor((1.0 - math.asinh(math.tan(south_rad)) / math.pi) / 2.0 * count)
        y_min = max(0, min(count - 1, y_min))
        y_max = max(0, min(count - 1, y_max))
        if x_min > x_max:
            x_min, x_max = x_max, x_min
        if y_min > y_max:
            y_min, y_max = y_max, y_min
        ranges.append((zoom, x_min, x_max, y_min, y_max))
    return ranges


class BuildImageryTilesHandler(JobHandler):
    """影像切片算子：生成 Web Mercator XYZ 瓦片金字塔并上传 gis-cog。"""

    job_type = "build_imagery_tiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        params = ctx.job.params_json
        if not isinstance(params, Mapping):
            raise HandlerError("build_imagery_tiles 的 params_json 必须是 JSON 对象")
        if resolve_asset_kind(ctx.dataset) != "imagery":
            current = ctx.dataset.category or ctx.dataset.data_type
            raise HandlerError(
                f"build_imagery_tiles 的目标数据集必须为 imagery 类别，当前为 {current!r}"
            )
        source_id = _positive_int(params, "sourceDatasetId")
        target_id = _positive_int(params, "targetDatasetId")
        if target_id != ctx.dataset.id or target_id != ctx.job.dataset_id:
            raise HandlerError(
                "targetDatasetId 必须与任务关联的派生数据集一致："
                f"params={target_id}, dataset={ctx.dataset.id}, job={ctx.job.dataset_id}"
            )
        min_zoom = _int_param(params, "minZoom", 0, _MIN_ZOOM, _MAX_ZOOM)
        max_zoom = _int_param(params, "maxZoom", 14, _MIN_ZOOM, _MAX_ZOOM)
        if min_zoom > max_zoom:
            raise HandlerError("minZoom 不能大于 maxZoom")
        image_format = _string_choice(params, "format", "png", ("png", "webp", "jpg"))
        tile_size = _int_param(params, "tileSize", 256, 256, 512)
        if tile_size not in _TILE_SIZES:
            raise HandlerError("tileSize 仅支持 256 或 512")
        resampling = _string_choice(
            params, "resampling", "bilinear", ("bilinear", "nearest", "cubic")
        )
        gdal_resampling = _RESAMPLING_GDAL[resampling]
        driver = _FORMAT_DRIVERS[image_format]
        extension = _FORMAT_EXTENSIONS[image_format]

        ctx.check_cancelled()
        ctx.report_progress(4)
        try:
            source = ctx.repository.get_dataset(source_id)
        except Exception as exc:
            raise HandlerError(f"读取源影像数据集 {source_id} 失败: {exc}") from exc
        if source is None:
            raise HandlerError(f"源影像数据集 {source_id} 不存在")
        if resolve_asset_kind(source) != "imagery":
            current = source.category or source.data_type
            raise HandlerError(
                f"sourceDatasetId={source_id} 必须是 imagery 数据集，当前为 {current!r}"
            )
        target_prefix = build_imagery_tiles_prefix(target_id)

        warnings: list[str] = []
        source_path: Path | None = None
        source_key: str | None = None
        source_from: str | None = None
        artifact = source.artifact_key
        if isinstance(artifact, str) and artifact.startswith("cog/"):
            try:
                suffix = safe_suffix_from_key(artifact) or ".tif"
                destination = ctx.input_dir / f"source_cog{suffix}"
                downloaded = ctx.storage.download_cog(artifact, destination)
                source_path = Path(downloaded)
                source_key = artifact
                source_from = "cog"
            except Exception as exc:
                warnings.append(f"读取 gis-cog artifact_key 失败，回退 gis-raw: {exc}")
                _LOGGER.warning(
                    "build_imagery_tiles.cog_fallback", sourceDatasetId=source_id, error=str(exc)
                )
        if source_path is None:
            raw_key = source.raw_key
            if not isinstance(raw_key, str) or not raw_key.strip():
                raise HandlerError("源影像数据集缺少可用 artifact_key 与 raw_key，无法读取影像")
            try:
                suffix = safe_suffix_from_key(raw_key)
            except ValueError as exc:
                raise HandlerError(f"非法的源影像 raw_key: {exc}") from exc
            if suffix not in _RASTER_SUFFIXES:
                raise HandlerError(
                    f"源影像 raw_key 格式不受支持: {suffix or '<无扩展名>'}（仅支持常见 GDAL 栅格）"
                )
            destination = ctx.input_dir / f"source_raw{suffix}"
            try:
                downloaded = ctx.storage.download_raw(raw_key, destination)
            except Exception as exc:
                raise HandlerError(f"从 gis-raw 下载源影像失败: {exc}") from exc
            source_path = Path(downloaded)
            source_key = raw_key
            source_from = "raw"
        ctx.check_cancelled()
        if not source_path.is_file() or source_path.stat().st_size <= 0:
            raise HandlerError("下载的源影像为空或不存在")
        ctx.report_progress(14)

        bbox = _valid_bbox(source.bbox)
        if bbox is None:
            try:
                result = ctx.run_gdal(["gdalinfo", "-json", str(source_path)])
            except (GdalCommandError, GdalNotFoundError) as exc:
                raise HandlerError(f"无法通过 gdalinfo 确定源影像范围: {exc}") from exc
            try:
                info = json.loads(result.stdout)
            except (TypeError, ValueError) as exc:
                raise HandlerError("gdalinfo 输出不是合法 JSON，无法确定源影像范围") from exc
            bbox = _bbox_from_gdalinfo(info) if isinstance(info, Mapping) else None
        if bbox is None:
            raise HandlerError(
                "源影像缺少有效 WGS84 包围盒（gis_datasets.bbox 或 gdalinfo wgs84Extent）"
            )
        ctx.report_progress(20)

        upload_root = ctx.output_dir / "tiles"
        if upload_root.exists():
            shutil.rmtree(upload_root)
        upload_root.mkdir(parents=True, exist_ok=True)
        tile_count_by_zoom: dict[str, int] = {}
        engine = "gdal2tiles" if _has_gdal2tiles(ctx) else "gdalwarp"
        try:
            if engine == "gdal2tiles":
                tile_count_by_zoom = self._generate_with_gdal2tiles(
                    ctx,
                    source_path=source_path,
                    upload_root=upload_root,
                    bbox=bbox,
                    min_zoom=min_zoom,
                    max_zoom=max_zoom,
                    resampling=gdal_resampling,
                    tile_size=tile_size,
                    driver=driver,
                    extension=extension,
                )
            else:
                tile_count_by_zoom = self._generate_with_gdalwarp(
                    ctx,
                    source_path=source_path,
                    upload_root=upload_root,
                    bbox=bbox,
                    min_zoom=min_zoom,
                    max_zoom=max_zoom,
                    resampling=gdal_resampling,
                    tile_size=tile_size,
                    driver=driver,
                    extension=extension,
                )
        except TaskCanceledError:
            raise
        except HandlerError:
            raise
        except GdalCommandError as exc:
            raise HandlerError(f"{engine} 生成影像瓦片失败: {exc}") from exc
        except GdalNotFoundError as exc:
            raise HandlerError(f"缺少 GDAL 工具，无法生成影像瓦片: {exc}") from exc
        ctx.check_cancelled()
        # 清理 GDAL 可能写入的辅助文件（如 .aux.xml），只保留规范瓦片路径。
        for extra_path in sorted(upload_root.rglob("*")):
            if not extra_path.is_file() or extra_path.is_symlink():
                continue
            relative = extra_path.relative_to(upload_root).as_posix()
            if _TILE_FILE_RE.fullmatch(relative) is None:
                extra_path.unlink()
        tiles = [
            path
            for path in upload_root.rglob("*")
            if path.is_file() and _TILE_FILE_RE.fullmatch(path.relative_to(upload_root).as_posix())
        ]
        tile_count = len(tiles)
        if tile_count == 0:
            raise HandlerError("影像切片未生成任何瓦片")
        total_bytes = sum(path.stat().st_size for path in tiles)
        ctx.report_progress(80)

        def upload_progress(done: int, total: int) -> None:
            if total <= 0:
                return
            ctx.report_progress(min(96, 80 + int(done * 16 / total)))

        bucket = ctx.settings.s3_cog_bucket
        try:
            upload = ctx.storage.upload_directory(
                bucket,
                target_prefix,
                upload_root,
                progress_callback=upload_progress,
                cancel_check=ctx.cancel_event.is_set,
            )
        except UploadCanceledError as exc:
            ctx.check_cancelled()
            raise HandlerError(f"影像瓦片上传被取消: {exc}") from exc
        except Exception as exc:
            if isinstance(exc, HandlerError):
                raise
            raise HandlerError(f"上传影像瓦片到 gis-cog 失败: {exc}") from exc
        ctx.check_cancelled()
        uploaded_keys = tuple(upload.uploaded_keys)
        if (
            upload.bucket != bucket
            or upload.prefix != target_prefix
            or upload.file_count != tile_count
            or len(uploaded_keys) != tile_count
            or any(
                not key.startswith(target_prefix + "/")
                or not _TILE_FILE_RE.fullmatch(key[len(target_prefix) + 1 :])
                for key in uploaded_keys
            )
        ):
            raise HandlerError(
                "gis-cog 上传结果校验失败："
                f"bucket={upload.bucket!r}, prefix={upload.prefix!r}, "
                f"files={upload.file_count}, tiles={tile_count}"
            )
        ctx.report_progress(97)

        meta: dict[str, Any] = {
            "kind": "imagery_tiles",
            "generator": "build_imagery_tiles",
            "format": image_format,
            "tileFormat": image_format,
            "minZoom": min_zoom,
            "maxZoom": max_zoom,
            "tileSize": tile_size,
            "resampling": resampling,
            "tileScheme": "xyz",
            "profile": "mercator",
            "tileMatrixSet": "EPSG:3857",
            "tileCount": tile_count,
            "tileCountByZoom": tile_count_by_zoom,
            "tilesPerZoom": tile_count_by_zoom,
            "fileCount": upload.file_count,
            "fileFormats": [image_format],
            "totalBytes": total_bytes,
            "artifactKey": target_prefix,
            "artifactPrefix": target_prefix,
            "tilesPrefix": target_prefix,
            "tilePathTemplate": f"{target_prefix}/{{z}}/{{x}}/{{y}}.{extension}",
            "tileUrlTemplate": f"{{z}}/{{x}}/{{y}}.{extension}",
            "sourceDatasetId": source_id,
            "targetDatasetId": target_id,
            "sourceSrid": source.srid,
            "sourceKey": source_key,
            "sourceFrom": source_from,
            "bbox": list(bbox),
            "wgs84Bounds": list(bbox),
            "engine": engine,
        }
        if warnings:
            meta["warnings"] = list(dict.fromkeys(warnings))
        _LOGGER.info(
            "imagery_tiles.completed",
            source_dataset_id=source_id,
            target_dataset_id=target_id,
            format=image_format,
            tile_count=tile_count,
            min_zoom=min_zoom,
            max_zoom=max_zoom,
            engine=engine,
        )
        return DatasetUpdate(
            status="ready",
            artifact_key=target_prefix,
            bbox=bbox,
            meta_json=meta,
        )

    def _generate_with_gdal2tiles(
        self,
        ctx: JobContext,
        *,
        source_path: Path,
        upload_root: Path,
        bbox: tuple[float, float, float, float],
        min_zoom: int,
        max_zoom: int,
        resampling: str,
        tile_size: int,
        driver: str,
        extension: str,
    ) -> dict[str, int]:
        raw_root = ctx.scratch_dir / "gdal2tiles"
        if raw_root.exists():
            shutil.rmtree(raw_root)
        raw_root.mkdir(parents=True, exist_ok=True)
        ctx.report_progress(24)
        ctx.run_gdal(
            [
                "gdal2tiles",
                "--xyz",
                "--profile=mercator",
                f"--resampling={resampling}",
                f"--zoom={min_zoom}-{max_zoom}",
                f"--tilesize={tile_size}",
                f"--tiledriver={driver}",
                "--webviewer=none",
                "--no-kml",
                "--quiet",
                "--processes=1",
                str(source_path),
                str(raw_root),
            ],
            extra_env={"GDAL_PAM_ENABLED": "NO"},
        )
        ctx.check_cancelled()
        ctx.report_progress(75)
        counts: dict[str, int] = {}
        for path in raw_root.rglob("*"):
            if not path.is_file() or path.is_symlink():
                continue
            relative = path.relative_to(raw_root).as_posix()
            match = _TILE_FILE_RE.fullmatch(relative)
            if match is None:
                continue
            zoom_text = match.group("z")
            if not min_zoom <= int(zoom_text) <= max_zoom:
                continue
            target = upload_root / zoom_text / match.group("x") / f"{match.group('y')}.{extension}"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            counts[zoom_text] = counts.get(zoom_text, 0) + 1
        return counts

    def _generate_with_gdalwarp(
        self,
        ctx: JobContext,
        *,
        source_path: Path,
        upload_root: Path,
        bbox: tuple[float, float, float, float],
        min_zoom: int,
        max_zoom: int,
        resampling: str,
        tile_size: int,
        driver: str,
        extension: str,
    ) -> dict[str, int]:
        """缺少 gdal2tiles（如本地 Windows 开发机）时的逐瓦片 gdalwarp 回退。"""

        ranges = _tile_ranges(bbox, min_zoom, max_zoom)
        total_tiles = sum(
            (x_max - x_min + 1) * (y_max - y_min + 1) for _, x_min, x_max, y_min, y_max in ranges
        )
        if total_tiles <= 0:
            raise HandlerError("按包围盒与 zoom 范围计算得到 0 个瓦片")
        if total_tiles > _MAX_FALLBACK_TILES:
            raise HandlerError(
                f"当前环境缺少 gdal2tiles，回退 gdalwarp 需要生成 {total_tiles} 个瓦片，"
                f"超过安全上限 {_MAX_FALLBACK_TILES}；"
                "请改用包含 gdal2tiles 的容器镜像或减小 maxZoom 范围"
            )
        counts: dict[str, int] = {}
        processed = 0
        for zoom, x_min, x_max, y_min, y_max in ranges:
            count = 1 << zoom
            span = 2.0 * _WORLD_HALF / count
            for x in range(x_min, x_max + 1):
                for y in range(y_min, y_max + 1):
                    ctx.check_cancelled()
                    min_x = -_WORLD_HALF + x * span
                    max_x = min_x + span
                    max_y = _WORLD_HALF - y * span
                    min_y = max_y - span
                    target = upload_root / str(zoom) / str(x) / f"{y}.{extension}"
                    target.parent.mkdir(parents=True, exist_ok=True)
                    args = [
                        "gdalwarp",
                        "-overwrite",
                        "-t_srs",
                        "EPSG:3857",
                        "-te",
                        f"{min_x:.12f}",
                        f"{min_y:.12f}",
                        f"{max_x:.12f}",
                        f"{max_y:.12f}",
                        "-ts",
                        str(tile_size),
                        str(tile_size),
                        "-r",
                        resampling,
                        "-of",
                        driver,
                        "-ot",
                        "Byte",
                    ]
                    if extension == "png":
                        args.extend(["-dstalpha"])
                    elif extension in ("jpg", "webp"):
                        args.extend(["-co", "QUALITY=85"])
                    args.extend([str(source_path), str(target)])
                    ctx.run_gdal(args, extra_env={"GDAL_PAM_ENABLED": "NO"})
                    if not target.is_file() or target.stat().st_size <= 0:
                        raise HandlerError(f"gdalwarp 未生成有效瓦片 {zoom}/{x}/{y}")
                    processed += 1
                    counts[str(zoom)] = counts.get(str(zoom), 0) + 1
                    ctx.report_progress(min(78, 24 + int(processed * 54 / total_tiles)))
        return counts


__all__ = ["BuildImageryTilesHandler"]
