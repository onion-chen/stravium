"""``contour`` 算子：从源 ``terrain`` 数据集的原始 DEM 提取等高线并导入 PostGIS。

处理流程：

1. 严格校验 ``params_json``：``sourceDatasetId`` / ``targetDatasetId`` 为正整数且
   互不相同，目标必须与当前任务的数据集一致；源数据集必须为 ``terrain``、目标必须
   为 ``vector``；``interval`` 为有限正数（默认 ``50.0``）；``elevationField`` 为
   合法字段名（默认 ``elevation``）；``outputName`` 由控制面消费，本算子忽略；
2. 显式读取 ``sourceDatasetId`` 对应的源数据集，只用其 ``raw_key`` 从 ``gis-raw``
   下载原始 DEM（绝不把 ``terrain/{id}`` 瓦片 artifact 当作 DEM，也不信任派生目标
   复制来的 ``raw_key``）；``.zip`` 经 :func:`safe_extract_zip` 安全解包后定位栅格；
3. 通过 ``ctx.run_gdal`` 在独立子进程中执行
``gdal_contour -a {elevationField} -i {interval} -of GPKG``；输出必须是含要素的
GeoPackage（保留 DEM 原始 CRS，避免无 CRS 的 GeoJSON 丢失投影信息）——常量 DEM、
高程范围小于 ``interval`` 或全 NoData 时 gdal_contour 会写出
   空 FeatureCollection，此时明确报错而不是导入空表；
4. ``ogr2ogr -f PostgreSQL -t_srs EPSG:4326 -nlt GEOMETRY
   -nln gis_data.layer_{targetId}`` 生成目标表；``-select {elevationField}`` 丢弃
   gdal_contour 自带的 ``ID`` 属性，``-lco LAUNDER=NO`` 保证字段名与请求的
   ``elevationField`` 完全一致；口令仅经 ``PGPASSWORD`` 环境变量传递；
5. 从 PostGIS 读取目标表要素数、业务字段与 WGS84 bbox，回写 ``DatasetUpdate``：
   ``status=ready``、``table_name``、``srid=4326``、``bbox``、``meta_json``。源数据集
   与源对象只读；仅覆盖写入白名单目标表 ``gis_data.layer_{targetId}``。
"""

from __future__ import annotations

import json
import math
import re
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler, TaskCanceledError
from gis_processor.handlers.common import (
    RASTER_SUFFIXES,
    locate_raster_source,
    resolve_asset_kind,
)
from gis_processor.handlers.gdal_utils import load_gdal_json, summarize_vector
from gis_processor.logging_setup import get_logger
from gis_processor.models import (
    Dataset,
    DatasetUpdate,
    spatial_table_name,
)
from gis_processor.security.archive import ArchiveError, safe_extract_zip
from gis_processor.storage.s3_client import safe_suffix_from_key

_LOGGER = get_logger(__name__)

DEFAULT_INTERVAL = 50.0
"""默认等高距（米）。"""

DEFAULT_ELEVATION_FIELD = "elevation"
"""默认高程属性字段名。"""

_ELEVATION_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

# PostgreSQL 驱动的系统列：FID 列（``ogc_fid``，GeoPackage 源导入时 OGR 会沿用源
# FID 名 ``fid``）与几何列（``geom``），不属于业务字段。
_SYSTEM_COLUMNS = frozenset({"ogc_fid", "fid", "geom"})

# 与等高线输出/PostGIS 系统列冲突、无法保证按请求名落库的保留字段名（大小写不敏感）。
# gdal_contour 的 GeoJSON 输出自带 ``ID`` 属性；``geom`` / ``ogc_fid`` 与目标表列冲突。
_RESERVED_ELEVATION_FIELDS = frozenset({"id", "ogc_fid", "fid", "geom"})

# 直接 raw_key 下载时允许的栅格扩展名：沿用 common.RASTER_SUFFIXES，并补充常见
# JPEG2000 / GRIB / NetCDF4 扩展名；ZIP 内定位同样优先使用 common 的优先级。
_EXTRA_RASTER_SUFFIXES: tuple[str, ...] = (
    ".j2k",
    ".j2c",
    ".bil",
    ".nc4",
    ".grib",
    ".grib2",
    ".grb",
)
CONTOUR_RASTER_SUFFIXES: tuple[str, ...] = tuple(
    dict.fromkeys((*RASTER_SUFFIXES, *_EXTRA_RASTER_SUFFIXES))
)

_LINE_GEOMETRY_TYPES = frozenset({"LineString", "MultiLineString"})

_SUPPORTED_DEM_HINT = ".tif/.tiff/.img/.jp2/.j2k/.vrt 等常见栅格或 .zip 压缩包"


@dataclass(frozen=True, slots=True)
class ContourParams:
    """已严格校验的 ``contour`` 任务参数。"""

    source_dataset_id: int
    target_dataset_id: int
    interval: float = DEFAULT_INTERVAL
    elevation_field: str = DEFAULT_ELEVATION_FIELD


# ----------------------------------------------------------------------
# 参数校验
# ----------------------------------------------------------------------


def _positive_int(value: Any, *, name: str) -> int:
    """仅接受正整数（拒绝 bool、浮点、字符串与 None）。"""

    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HandlerError(f"contour 参数 {name} 必须是正整数数据集 ID")
    return value


def validate_interval(value: Any) -> float:
    """严格校验 ``interval``：int/float（排除 bool）、有限且大于 0，返回 float。"""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HandlerError("contour 参数 interval 必须是大于 0 的有限数值（int 或 float）")
    try:
        number = float(value)
    except (OverflowError, ValueError) as exc:
        raise HandlerError("contour 参数 interval 超出可表示的数值范围") from exc
    if not math.isfinite(number) or number <= 0.0:
        raise HandlerError(f"contour 参数 interval 必须是大于 0 的有限数值，收到 {value!r}")
    return number


def validate_elevation_field(value: Any) -> str:
    """校验字段名：str、去首尾空白后匹配白名单正则且非保留字段名。"""

    if not isinstance(value, str):
        raise HandlerError("contour 参数 elevationField 必须是字符串字段名")
    field = value.strip()
    if not field or not _ELEVATION_FIELD_RE.fullmatch(field):
        raise HandlerError(
            "contour 参数 elevationField 必须匹配 ^[A-Za-z_][A-Za-z0-9_]{0,63}$"
            f"（仅字母/下划线开头，后接字母/数字/下划线，最长 64 字符），收到 {value!r}"
        )
    if field.lower() in _RESERVED_ELEVATION_FIELDS:
        raise HandlerError(
            f"contour 参数 elevationField 不能使用保留字段名 {field!r}："
            "它与 gdal_contour 输出的 ID 属性或 PostGIS 系统列（ogc_fid/geom）冲突"
        )
    return field


def parse_contour_params(params: Any) -> ContourParams:
    """解析并严格校验 ``contour`` 的 ``params_json``。

    - ``params`` 必须是 JSON 对象（Mapping）；
    - ``sourceDatasetId`` / ``targetDatasetId`` 必填且为正整数，二者不能相同；
    - ``interval`` 缺省或为 ``None`` 时取 ``50.0``，否则必须是有限正数；
    - ``elevationField`` 缺省或为 ``None`` 时取 ``elevation``，否则必须是合法字段名；
    - ``outputName`` 等其他键由控制面处理，本算子忽略。
    """

    if not isinstance(params, Mapping):
        raise HandlerError("contour 任务参数 params_json 必须是 JSON 对象")
    source_id = _positive_int(params.get("sourceDatasetId"), name="sourceDatasetId")
    target_id = _positive_int(params.get("targetDatasetId"), name="targetDatasetId")
    if source_id == target_id:
        raise HandlerError("contour 参数 sourceDatasetId 与 targetDatasetId 不能相同")
    raw_interval = params.get("interval")
    interval = DEFAULT_INTERVAL if raw_interval is None else validate_interval(raw_interval)
    raw_field = params.get("elevationField")
    elevation_field = (
        DEFAULT_ELEVATION_FIELD if raw_field is None else validate_elevation_field(raw_field)
    )
    return ContourParams(
        source_dataset_id=source_id,
        target_dataset_id=target_id,
        interval=interval,
        elevation_field=elevation_field,
    )


# ----------------------------------------------------------------------
# DEM 源校验、下载与安全解包
# ----------------------------------------------------------------------


def resolve_dem_raw_key(source: Dataset) -> tuple[str, str]:
    """校验源数据集的 ``raw_key`` 并返回 ``(raw_key, 小写扩展名)``。

    仅接受相对对象 Key 与受支持的栅格扩展名/``.zip``；源数据集缺少 ``raw_key`` 时
    明确失败，不回退到 ``terrain/{id}`` 瓦片 artifact（瓦片不是可提取等高线的 DEM）。
    """

    raw_key = source.raw_key
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise HandlerError(
            "源地形数据集缺少 raw_key，无法下载 DEM；contour 不会把 terrain/{id} "
            "瓦片 artifact 当作 DEM 使用"
        )
    try:
        suffix = safe_suffix_from_key(raw_key)
    except ValueError as exc:
        raise HandlerError(
            f"contour 源 DEM 的原始对象 Key 非法（禁止 URL、/vsi 虚拟路径与路径穿越）: {exc}"
        ) from exc
    if suffix != ".zip" and suffix not in CONTOUR_RASTER_SUFFIXES:
        raise HandlerError(
            f"contour 源 DEM 文件类型 {suffix or '(无扩展名)'} 不受支持；"
            f"仅支持 {_SUPPORTED_DEM_HINT}"
        )
    return raw_key, suffix


def _is_ignored_relative(relative: Path) -> bool:
    """忽略隐藏文件与 macOS 资源叉目录（与 common.prepare_source 一致）。"""

    return any(part == "__MACOSX" or part.startswith(".") for part in relative.parts)


def locate_dem_raster(root: Path) -> Path:
    """在解包目录中定位 DEM 栅格：优先 common 的扩展名优先级，再回退补充扩展名。"""

    try:
        return locate_raster_source(root)
    except HandlerError:
        for suffix in _EXTRA_RASTER_SUFFIXES:
            candidates = sorted(
                path
                for path in root.rglob("*")
                if path.is_file()
                and not _is_ignored_relative(path.relative_to(root))
                and path.suffix.lower() == suffix
            )
            if candidates:
                return candidates[0]
        raise


def _download_dem(ctx: JobContext, *, raw_key: str, suffix: str) -> Path:
    """从 ``gis-raw`` 下载源 DEM 到任务 input 目录；报告进度 15。"""

    destination = ctx.input_dir / f"source{suffix}"
    destination.unlink(missing_ok=True)
    try:
        downloaded = ctx.storage.download_raw(raw_key, destination)
    except TaskCanceledError:
        raise
    except HandlerError:
        raise
    except Exception as exc:
        raise HandlerError(f"从 gis-raw 下载源 DEM 对象 {raw_key!r} 失败: {exc}") from exc
    ctx.check_cancelled()
    ctx.report_progress(15)
    dem_path = Path(downloaded)
    if not dem_path.is_file() or dem_path.stat().st_size == 0:
        raise HandlerError("从 gis-raw 下载的源 DEM 文件为空，无法提取等高线")
    return dem_path


def _extract_dem_zip(ctx: JobContext, archive: Path) -> Path:
    """安全解包源 DEM ZIP 并定位其中的栅格文件；报告进度 30。"""

    extract_dir = ctx.input_dir / "extracted"
    if extract_dir.exists():
        shutil.rmtree(extract_dir, ignore_errors=True)
    try:
        extraction = safe_extract_zip(
            archive,
            extract_dir,
            max_files=ctx.settings.max_zip_files,
            max_bytes=ctx.settings.max_extract_bytes,
        )
    except ArchiveError as exc:
        raise HandlerError(f"源 DEM 压缩包安全解包失败: {exc}") from exc
    ctx.check_cancelled()
    if extraction.file_count == 0:
        raise HandlerError("源 DEM 压缩包为空，未找到任何可用文件")
    try:
        located = locate_dem_raster(extract_dir)
    except HandlerError as exc:
        raise HandlerError(
            "源 DEM 压缩包中未找到受支持的 DEM 栅格文件（如 .tif/.tiff/.img/.jp2/.j2k）"
        ) from exc
    if not located.is_file() or located.stat().st_size == 0:
        raise HandlerError("源 DEM 压缩包中定位到的栅格文件为空，无法提取等高线")
    ctx.report_progress(30)
    return located


# ----------------------------------------------------------------------
# GDAL 命令构造
# ----------------------------------------------------------------------


def _format_interval(interval: float) -> str:
    """以最短可往返十进制表示传给 gdal_contour（如 50.0、0.25、1e-05）。"""

    return repr(float(interval))


def build_contour_command(
    *,
    source: Path,
    output: Path,
    interval: float,
    elevation_field: str,
) -> list[str]:
    """构造 ``gdal_contour`` 参数列表：``-a 字段 -i 等高距 -of GPKG``。

    输出使用 GeoPackage：它会保留 DEM 的完整原始 CRS（例如自定义 Lambert 等积
    投影的 WKT），后续 ``ogr2ogr -t_srs EPSG:4326`` 才能正确重投影；GeoJSON 输出
    默认不带 CRS，会导致投影 DEM 的等高线被误当作 WGS84。高程字段经白名单正则
    校验，等高距为有限正数，均作为独立 argv 传递。
    """

    safe_interval = validate_interval(interval)
    safe_field = validate_elevation_field(elevation_field)
    return [
        "gdal_contour",
        "-a",
        safe_field,
        "-i",
        _format_interval(safe_interval),
        "-of",
        "GPKG",
        str(source),
        str(output),
    ]


def build_contour_import_command(
    *,
    conninfo: str,
    target_dataset_id: int,
    contours: Path,
    elevation_field: str,
) -> list[str]:
    """构造把等高线 GeoJSON 导入白名单目标表的 ``ogr2ogr`` 参数列表。

    - ``-nlt GEOMETRY``：目标几何列为通用 geometry，避免子类型约束；
    - ``-select {elevationField}``：只导入高程属性，丢弃 gdal_contour 自带的 ``ID``；
    - ``-lco LAUNDER=NO``：保留字段名大小写，确保落库列名与请求完全一致；
    - 口令不经 argv，由调用方通过 ``ctx.postgres_env()``（``PGPASSWORD``）传入。
    """

    target_table = spatial_table_name(target_dataset_id)
    safe_field = validate_elevation_field(elevation_field)
    return [
        "ogr2ogr",
        "-f",
        "PostgreSQL",
        "-t_srs",
        "EPSG:4326",
        "-nlt",
        "GEOMETRY",
        "-nln",
        target_table,
        "-lco",
        "GEOMETRY_NAME=geom",
        "-lco",
        "SPATIAL_INDEX=GIST",
        "-lco",
        "LAUNDER=NO",
        "-overwrite",
        "-select",
        safe_field,
        conninfo,
        str(contours),
    ]


# ----------------------------------------------------------------------
# 元数据辅助
# ----------------------------------------------------------------------


def _require_non_empty_file(path: Path, *, what: str) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        raise HandlerError(f"{what}失败：未生成有效的本地文件 {path.name}")


def _count_geojson_features(path: Path) -> int | None:
    """兜底统计 GeoJSON 要素数（仅在 ogrinfo 未报告 featureCount 时读取文件）。"""

    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(document, Mapping) or document.get("type") != "FeatureCollection":
        return None
    features = document.get("features")
    return len(features) if isinstance(features, list) else None


def _inspect_contour_output(ctx: JobContext, path: Path) -> tuple[int, str | None]:
    """用 ``ogrinfo -json -so -al`` 读取等高线要素数与几何类型（不把大文件读入内存）。"""

    try:
        result = ctx.run_gdal(["ogrinfo", "-json", "-so", "-al", str(path)])
        info = load_gdal_json(result.stdout, tool="ogrinfo")
        summary = summarize_vector(info)
    except TaskCanceledError:
        raise
    except HandlerError as exc:
        raise HandlerError(f"读取 gdal_contour 输出元数据失败: {exc}") from exc
    raw_count = summary.meta.get("featureCount")
    count = raw_count if isinstance(raw_count, int) and not isinstance(raw_count, bool) else None
    if count is None:
        count = _count_geojson_features(path)
    if count is None:
        raise HandlerError("无法确定 gdal_contour 生成的等高线要素数量，拒绝继续导入")
    geometry_type = summary.meta.get("geometryType")
    normalised: str | None = None
    if isinstance(geometry_type, str):
        compact = geometry_type.replace(" ", "")
        if compact in _LINE_GEOMETRY_TYPES:
            normalised = compact
    return count, normalised


def _business_fields(table_meta: Any) -> list[dict[str, Any]]:
    """过滤 PostGIS 系统列（``ogc_fid`` / ``fid`` / ``geom``），只保留业务属性字段。"""

    fields: list[dict[str, Any]] = []
    for field in getattr(table_meta, "fields", ()) or ():
        if not isinstance(field, Mapping):
            continue
        if str(field.get("name", "")).lower() in _SYSTEM_COLUMNS:
            continue
        fields.append(dict(field))
    return fields


# ----------------------------------------------------------------------
# 算子实现
# ----------------------------------------------------------------------


class ContourHandler(JobHandler):
    """DEM 等高线提取算子（``contour``，重型队列）：terrain → PostGIS vector。"""

    job_type = "contour"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """校验参数与数据集、下载源 DEM、提取等高线并导入目标 PostGIS 表。"""

        ctx.check_cancelled()
        params = parse_contour_params(ctx.job.params_json)
        self._validate_target(ctx, params)
        source = self._resolve_source(ctx, params.source_dataset_id)
        source_kind = resolve_asset_kind(source)
        if source_kind != "terrain":
            raise HandlerError(
                "contour 仅支持 category=terrain 的源地形数据集，"
                f"sourceDatasetId={source.id} 的类别为 {source_kind!r}"
            )
        raw_key, suffix = resolve_dem_raw_key(source)
        target_table = spatial_table_name(params.target_dataset_id)

        # 所有参数/数据集/对象 Key 校验均已完成，此后才会访问对象存储与 GDAL。
        ctx.check_cancelled()
        ctx.report_progress(5)

        dem_path = _download_dem(ctx, raw_key=raw_key, suffix=suffix)
        if suffix == ".zip":
            dem_path = _extract_dem_zip(ctx, dem_path)
        else:
            ctx.report_progress(30)
        ctx.check_cancelled()

        contour_path = ctx.scratch_dir / "contours.gpkg"
        contour_path.unlink(missing_ok=True)
        contour_command = build_contour_command(
            source=dem_path,
            output=contour_path,
            interval=params.interval,
            elevation_field=params.elevation_field,
        )
        try:
            ctx.run_gdal(contour_command)
        except TaskCanceledError:
            raise
        except HandlerError as exc:
            raise HandlerError(f"gdal_contour 提取等高线失败: {exc}") from exc
        ctx.check_cancelled()
        _require_non_empty_file(contour_path, what="gdal_contour 生成等高线")
        feature_count, geometry_type = _inspect_contour_output(ctx, contour_path)
        if feature_count == 0:
            raise HandlerError(
                "DEM 未生成任何等高线（高程范围可能小于 interval 或全部为 NoData），"
                "请调整 interval 或检查源 DEM 的高程数据"
            )
        ctx.check_cancelled()
        ctx.report_progress(50)

        import_command = build_contour_import_command(
            conninfo=ctx.postgres_ogr_conninfo(),
            target_dataset_id=params.target_dataset_id,
            contours=contour_path,
            elevation_field=params.elevation_field,
        )
        try:
            ctx.run_gdal(import_command, extra_env=ctx.postgres_env())
        except TaskCanceledError:
            raise
        except HandlerError as exc:
            raise HandlerError(f"导入等高线到 PostGIS 目标表 {target_table} 失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(75)

        try:
            table_meta = ctx.repository.get_vector_table_metadata(target_table)
        except TaskCanceledError:
            raise
        except Exception as exc:
            raise HandlerError(f"读取 PostGIS 目标表 {target_table} 元数据失败: {exc}") from exc

        fields = _business_fields(table_meta)
        field_names = [str(field.get("name", "")) for field in fields]
        if params.elevation_field not in field_names:
            raise HandlerError(
                f"导入后的目标表 {target_table} 缺少高程字段 {params.elevation_field!r}"
                f"（业务字段: {field_names}）"
            )
        imported_count = int(table_meta.feature_count)
        if imported_count != feature_count:
            raise HandlerError(
                f"导入后的目标表 {target_table} 要素数（{imported_count}）"
                f"与 gdal_contour 输出要素数（{feature_count}）不一致"
            )
        bbox = table_meta.bbox
        meta: dict[str, Any] = {
            "kind": "vector",
            "generator": "contour",
            "sourceDatasetId": source.id,
            "targetDatasetId": params.target_dataset_id,
            "sourceKey": raw_key,
            "sourceFrom": "raw",
            "interval": params.interval,
            "elevationField": params.elevation_field,
            "featureCount": imported_count,
            "fields": fields,
            "bboxWgs84": list(bbox) if bbox is not None else None,
        }
        if geometry_type is not None:
            meta["geometryType"] = geometry_type
        ctx.report_progress(85)

        _LOGGER.info(
            "contour.completed",
            targetTable=target_table,
            sourceDatasetId=source.id,
            targetDatasetId=params.target_dataset_id,
            sourceKey=raw_key,
            interval=params.interval,
            elevationField=params.elevation_field,
            featureCount=imported_count,
            fieldCount=len(fields),
            geometryType=geometry_type,
            bboxWgs84=list(bbox) if bbox is not None else None,
        )
        ctx.report_progress(94)
        return DatasetUpdate(
            status="ready",
            table_name=target_table,
            srid=4326,
            bbox=bbox,
            meta_json=meta,
        )

    @staticmethod
    def _validate_target(ctx: JobContext, params: ContourParams) -> None:
        """目标 ID 必须同时等于 ``ctx.dataset.id`` 与 ``ctx.job.dataset_id``，且为 vector。"""

        target_id = params.target_dataset_id
        if target_id != ctx.dataset.id or target_id != ctx.job.dataset_id:
            raise HandlerError(
                f"contour 参数 targetDatasetId={target_id} 与当前任务目标数据集不一致"
                f"（ctx.dataset.id={ctx.dataset.id}，ctx.job.dataset_id={ctx.job.dataset_id}）"
            )
        target_kind = resolve_asset_kind(ctx.dataset)
        if target_kind != "vector":
            raise HandlerError(
                "contour 的目标数据集必须是 category=vector 的派生矢量数据集，"
                f"当前目标任务类别为 {target_kind!r}"
            )

    @staticmethod
    def _resolve_source(ctx: JobContext, source_id: int) -> Dataset:
        """通过 Repository 读取源数据集；不存在或读取失败时抛出明确错误。"""

        try:
            source = ctx.repository.get_dataset(source_id)
        except TaskCanceledError:
            raise
        except Exception as exc:
            raise HandlerError(f"读取源数据集 sourceDatasetId={source_id} 失败: {exc}") from exc
        if source is None:
            raise HandlerError(f"sourceDatasetId={source_id} 指定的源数据集不存在")
        return source


__all__ = [
    "CONTOUR_RASTER_SUFFIXES",
    "DEFAULT_ELEVATION_FIELD",
    "DEFAULT_INTERVAL",
    "ContourHandler",
    "ContourParams",
    "build_contour_command",
    "build_contour_import_command",
    "locate_dem_raster",
    "parse_contour_params",
    "resolve_dem_raw_key",
    "validate_elevation_field",
    "validate_interval",
]
