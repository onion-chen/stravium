"""工具箱栅格/地形算子共用的探测、镶嵌、打包辅助。

供 ``toolbox_imagery_process`` 与 ``toolbox_terrain_tiles`` 复用：

* :func:`probe_raster`：``gdalinfo -json`` 探测 CRS、WGS84 bbox、像元尺寸与 NoData；
* :func:`build_mosaic`：多源栅格统一 CRS/NoData/分辨率后经 ``gdalbuildvrt`` +
  ``gdal_translate`` 输出带压缩、分块的 GeoTIFF（单源直接压缩转存）；
* :func:`write_directory_zip`：把瓦片/单图产物目录安全打包为 ZIP；
* :func:`write_mbtiles_from_tiles`：把 ``{z}/{x}/{y}.ext`` 瓦片目录写入标准 MBTiles
  （SQLite ``metadata`` + ``tiles`` 表，行号按 TMS 规则存储）。

全部 GDAL 调用都经 ``ctx.run_gdal`` 独立子进程执行，异常统一转换为中文
:class:`HandlerError`。
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import sqlite3
import struct
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import GdalCommandError, HandlerError, JobContext
from gis_processor.handlers.gdal_utils import BBox, load_gdal_json, summarize_raster
from gis_processor.logging_setup import get_logger

_LOGGER = get_logger(__name__)

# 禁止 GDAL 在产物旁写入 .aux.xml 等附属文件，保证输出目录只包含规范产物。
GDAL_ENV = {"GDAL_PAM_ENABLED": "NO"}

_RESAMPLING_GDAL = {
    "nearest": "near",
    "near": "near",
    "bilinear": "bilinear",
    "cubic": "cubic",
    "average": "average",
}
_TILE_FILE_RE = re.compile(r"^(?P<z>\d+)/(?P<x>\d+)/(?P<y>\d+)\.(?P<ext>[A-Za-z0-9]+)$")
_MBTILES_APPLICATION_ID = 0x4D504258
_GEOTIFF_CREATION_OPTIONS = (
    "-co",
    "COMPRESS=DEFLATE",
    "-co",
    "TILED=YES",
    "-co",
    "BIGTIFF=IF_SAFER",
)
_STORED_ZIP_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".terrain", ".gz", ".zip"})


# ----------------------------------------------------------------------
# 栅格探测
# ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RasterProbe:
    """一次 ``gdalinfo -json`` 探测的归一化结果。"""

    path: Path
    srid: int | None
    bbox: BBox | None
    crs_wkt: str | None
    width: int
    height: int
    band_count: int
    data_type: str
    band_types: tuple[str, ...]
    geo_transform: tuple[float, float, float, float, float, float] | None
    nodata: float | None
    has_crs: bool
    color_interpretations: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def nodata_is_nan(self) -> bool:
        """NoData 是否为 NaN。"""

        return self.nodata is not None and math.isnan(self.nodata)

    @property
    def has_alpha(self) -> bool:
        """是否存在 Alpha 波段。"""

        return any("alpha" in item.lower() for item in self.color_interpretations)


def _parse_nodata(raw: Any) -> tuple[float | None, bool]:
    """解析 gdalinfo 的 ``noDataValue``；返回 ``(值, 是否可解析)``。"""

    if raw is None:
        return (None, True)
    if isinstance(raw, bool):
        return (None, False)
    if isinstance(raw, (int, float)):
        return (float(raw), True)
    if isinstance(raw, str):
        try:
            return (float(raw.strip()), True)
        except ValueError:
            return (None, False)
    return (None, False)


def format_nodata(value: float) -> str:
    """把 NoData 值格式化为 GDAL 命令行可接受的字符串（支持 nan/inf）。"""

    if math.isnan(value):
        return "nan"
    if math.isinf(value):
        return "inf" if value > 0 else "-inf"
    return repr(float(value))


def probe_raster(
    ctx: JobContext,
    path: Path,
    *,
    label: str = "栅格",
    require_crs: bool = True,
    require_bbox: bool = True,
    require_geotransform: bool = True,
) -> RasterProbe:
    """经 ``gdalinfo -json`` 探测栅格并校验 CRS/地理变换/WGS84 范围。

    参数校验与文件探测先于任何写操作；缺少 CRS、WGS84 范围或 ``geoTransform`` 时
    抛出明确的中文 :class:`HandlerError`。
    """

    target = Path(path)
    if not target.is_file() or target.stat().st_size <= 0:
        raise HandlerError(f"{label}文件不存在或为空: {target.name}")
    try:
        result = ctx.run_gdal(["gdalinfo", "-json", str(target)])
    except GdalCommandError as exc:
        raise HandlerError(f"无法读取{label}（gdalinfo 失败）: {exc}") from exc
    info = load_gdal_json(result.stdout, tool="gdalinfo")
    summary = summarize_raster(info)
    warnings: list[str] = []

    if require_crs and not summary.has_crs:
        raise HandlerError(
            f"{label}缺少 CRS（坐标参考系）定义，无法确定坐标系；"
            "请提供带 CRS 与地理参考的栅格（如带 .prj 的 GeoTIFF）"
        )
    if require_bbox and summary.bbox is None:
        raise HandlerError(
            f"{label}缺少有效的 WGS84 范围（gdalinfo 未返回可用的 wgs84Extent），"
            "无法确定地理范围；请检查地理参考是否完整"
        )

    raw_size = info.get("size")
    width = height = None
    if (
        isinstance(raw_size, Sequence)
        and not isinstance(raw_size, (str, bytes))
        and len(raw_size) >= 2
        and all(isinstance(item, int) and not isinstance(item, bool) for item in raw_size[:2])
    ):
        width, height = int(raw_size[0]), int(raw_size[1])
    if width is None or height is None or width <= 0 or height <= 0:
        raise HandlerError(f"{label}缺少有效的栅格尺寸（size），无法处理")

    raw_geo_transform = info.get("geoTransform")
    geo_transform: tuple[float, float, float, float, float, float] | None = None
    if (
        isinstance(raw_geo_transform, Sequence)
        and not isinstance(raw_geo_transform, (str, bytes))
        and len(raw_geo_transform) >= 6
    ):
        parsed: list[float] = []
        for value in raw_geo_transform[:6]:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                parsed = []
                break
            number = float(value)
            if not math.isfinite(number):
                parsed = []
                break
            parsed.append(number)
        if len(parsed) == 6:
            geo_transform = (parsed[0], parsed[1], parsed[2], parsed[3], parsed[4], parsed[5])
    if geo_transform is None:
        if require_geotransform:
            raise HandlerError(
                f"{label}缺少有效的地理变换参数（geoTransform），无法确定地理参考；"
                "请提供带地理参考的栅格（如 GeoTIFF）"
            )
    elif (
        math.hypot(geo_transform[1], geo_transform[4]) <= 0.0
        or math.hypot(geo_transform[2], geo_transform[5]) <= 0.0
    ):
        raise HandlerError(f"{label}的 geoTransform 像元尺寸为 0，地理参考无效")

    raw_bands = info.get("bands")
    bands: list[Mapping[str, Any]] = []
    if isinstance(raw_bands, Sequence) and not isinstance(raw_bands, (str, bytes)):
        bands = [band for band in raw_bands if isinstance(band, Mapping)]
    if not bands:
        raise HandlerError(f"{label}不包含任何波段，无法处理")
    band_types = tuple(str(band.get("type") or "Unknown") for band in bands)
    color_interpretations = tuple(str(band.get("colorInterpretation") or "") for band in bands)
    nodata, nodata_parsable = _parse_nodata(bands[0].get("noDataValue"))
    if not nodata_parsable:
        warnings.append(
            f"无法解析{label}的 NoData 值 {bands[0].get('noDataValue')!r}，将按无 NoData 处理"
        )
        nodata = None
    elif nodata is not None and not math.isfinite(nodata) and not math.isnan(nodata):
        warnings.append(f"{label}的 NoData 值 {nodata!r} 非有限，将按无 NoData 处理")
        nodata = None

    crs = info.get("coordinateSystem")
    crs_wkt: str | None = None
    if isinstance(crs, Mapping) and isinstance(crs.get("wkt"), str):
        crs_wkt = crs["wkt"]
    srid = summary.srid
    if srid is None and summary.has_crs:
        warnings.append(f"无法从{label}的 CRS 解析 EPSG 代码，将直接使用 WKT 进行坐标转换")
    return RasterProbe(
        path=target,
        srid=srid,
        bbox=summary.bbox,
        crs_wkt=crs_wkt,
        width=width,
        height=height,
        band_count=len(bands),
        data_type=band_types[0],
        band_types=band_types,
        geo_transform=geo_transform,
        nodata=nodata,
        has_crs=summary.has_crs,
        color_interpretations=color_interpretations,
        warnings=tuple(warnings),
    )


def gdal_resampling(resampling: str) -> str:
    """把算子协议的 ``resampling`` 映射为 gdalwarp ``-r`` 取值。"""

    try:
        return _RESAMPLING_GDAL[resampling]
    except KeyError as exc:
        raise HandlerError(
            f"不支持的 resampling={resampling!r}；仅支持 nearest / bilinear / cubic / average"
        ) from exc


def resolve_optional_tool(ctx: JobContext, name: str) -> str | None:
    """探测可选 GDAL 工具（如 ``gdal2tiles``）是否可用，返回可交给 ``run_gdal`` 的工具名。

    GdalRunner 在 Windows 上会自动为工具名追加 ``.exe``，因此这里只在确认文件存在后
    返回不带扩展名的工具名；找不到时返回 ``None``，由调用方选择回退路径。
    """

    bin_dir = ctx.settings.gdal_bin_dir
    if bin_dir is not None:
        directory = Path(bin_dir)
        candidates = (name, name + ".py") if os.name != "nt" else (name + ".exe",)
        for candidate in candidates:
            if (directory / candidate).is_file():
                return name
        # Windows 下仅有 gdal2tiles.py（非 .exe）时无法经 GdalRunner 直接启动。
        return None
    for candidate in (name, name + ".py"):
        if shutil.which(candidate):
            return candidate if candidate.endswith(".py") else name
    return None


# ----------------------------------------------------------------------
# 镶嵌
# ----------------------------------------------------------------------


def _source_srs(probe: RasterProbe) -> str | None:
    if probe.srid is not None:
        return f"EPSG:{probe.srid}"
    return probe.crs_wkt


def _same_crs(left: RasterProbe, right: RasterProbe) -> bool:
    if left.srid is not None and right.srid is not None:
        return left.srid == right.srid
    if left.crs_wkt is not None and right.crs_wkt is not None:
        return left.crs_wkt.strip() == right.crs_wkt.strip()
    return False


def merge_raster_types(types: Sequence[str]) -> str:
    """多源栅格数据类型不一致时选择统一的目标类型。"""

    distinct = set(types)
    if len(distinct) == 1:
        return next(iter(distinct))
    if distinct & {"Float64", "CFloat64"}:
        return "Float64"
    if distinct & {"Float32", "CFloat32"}:
        return "Float32"
    if distinct <= {"Byte", "Int8", "UInt16", "Int16"}:
        return "Int32"
    return "Float64"


def _nodata_fill(target_type: str) -> float:
    return -9999.0 if target_type in ("Float32", "Float64") else 0.0


_INTEGER_RANGES: dict[str, tuple[int, int]] = {
    "Byte": (0, 255),
    "Int8": (-128, 127),
    "UInt16": (0, 65535),
    "Int16": (-32768, 32767),
    "UInt32": (0, 4294967295),
    "Int32": (-2147483648, 2147483647),
    "UInt64": (0, 18446744073709551615),
    "Int64": (-9223372036854775808, 9223372036854775807),
}


def _validate_nodata_override(target_type: str, nodata: float) -> float:
    """校验调用方指定的输出 NoData 是否可被统一后的数据类型表示。"""

    if not math.isfinite(nodata):
        raise HandlerError("nodata 必须是有限数值")
    if target_type in _INTEGER_RANGES:
        minimum, maximum = _INTEGER_RANGES[target_type]
        if not float(nodata).is_integer() or not minimum <= nodata <= maximum:
            raise HandlerError(
                f"nodata={nodata:g} 超出输出数据类型 {target_type} 的可表示范围 "
                f"[{minimum}, {maximum}]"
            )
    elif target_type == "Float32":
        try:
            float32 = struct.pack("<f", nodata)
        except OverflowError as exc:
            raise HandlerError(f"nodata={nodata:g} 超出 Float32 可表示范围") from exc
        if not math.isfinite(struct.unpack("<f", float32)[0]):
            raise HandlerError(f"nodata={nodata:g} 超出 Float32 可表示范围")
    return nodata


def _transform_points(
    ctx: JobContext,
    points: Sequence[tuple[float, float]],
    *,
    source_srs: str,
    target_srs: str,
) -> list[tuple[float, float]]:
    """用 ``gdaltransform`` 把一组坐标从 source_srs 转到 target_srs。"""

    if source_srs == target_srs:
        return list(points)
    payload = "".join(f"{x:.16g} {y:.16g}\n" for x, y in points)
    result = ctx.run_gdal(
        ["gdaltransform", "-s_srs", source_srs, "-t_srs", target_srs],
        input_text=payload,
        extra_env=GDAL_ENV,
    )
    transformed: list[tuple[float, float]] = []
    for line in result.stdout.splitlines():
        tokens = line.split()
        if not tokens:
            continue
        try:
            x_value, y_value = float(tokens[0]), float(tokens[1])
        except (IndexError, ValueError) as exc:
            raise HandlerError(
                f"坐标转换失败（{source_srs} → {target_srs}），输出无法解析: {line[:80]!r}"
            ) from exc
        if not (math.isfinite(x_value) and math.isfinite(y_value)):
            raise HandlerError(f"坐标转换失败（{source_srs} → {target_srs}），结果含非有限数值")
        transformed.append((x_value, y_value))
    if len(transformed) != len(points):
        raise HandlerError(
            f"坐标转换失败（{source_srs} → {target_srs}）：期望 {len(points)} 个点，"
            f"实际 {len(transformed)} 个"
        )
    return transformed


def _pixel_sample_points(probe: RasterProbe) -> list[tuple[float, float]]:
    """返回源像元空间中的 7 个采样点：4 角、中心、中心右移 1 像元、中心下移 1 像元。"""

    gt0, gt1, gt2, gt3, gt4, gt5 = probe.geo_transform or (0.0,) * 6
    corners = [
        (0.0, 0.0),
        (float(probe.width), 0.0),
        (0.0, float(probe.height)),
        (float(probe.width), float(probe.height)),
    ]
    center = (probe.width / 2.0, probe.height / 2.0)
    points = [*corners, center, (center[0] + 1.0, center[1]), (center[0], center[1] + 1.0)]
    return [(gt0 + col * gt1 + row * gt2, gt3 + col * gt4 + row * gt5) for col, row in points]


def build_mosaic(
    ctx: JobContext,
    sources: Sequence[Path],
    output_path: Path,
    *,
    resampling: str = "bilinear",
    nodata: float | None = None,
    label: str = "栅格",
    warnings: list[str] | None = None,
) -> RasterProbe:
    """把多源栅格镶嵌为一个带压缩/分块的 GeoTIFF，返回输出探测结果。

    * 单源：直接 ``gdal_translate`` 转存 GeoTIFF，不改动像元值；
    * 多源：以首个输入的 CRS 为目标（异源 CRS 逐源重投影）、以最细像元尺寸为输出
      分辨率、统一数据类型与 NoData 填充值，经 ``gdalwarp`` 对齐到同一网格后用
      ``gdalbuildvrt`` + ``gdal_translate`` 合成。

    ``nodata`` 非 ``None`` 时作为输出 NoData（同时用于多源对齐时的空值填充）；
    未指定时沿用按输出数据类型推断的默认值。
    """

    if not sources:
        raise HandlerError(f"缺少{label}输入，无法镶嵌")
    note = warnings if warnings is not None else []
    probes = [probe_raster(ctx, Path(source), label=label) for source in sources]
    for probe in probes:
        note.extend(probe.warnings)
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    if len(probes) == 1:
        translate_args = [
            "gdal_translate",
            "-of",
            "GTiff",
            *_GEOTIFF_CREATION_OPTIONS,
        ]
        if nodata is not None:
            checked = _validate_nodata_override(probes[0].data_type, float(nodata))
            translate_args += ["-a_nodata", format_nodata(checked)]
            note.append(f"输出 NoData 已设置为 {format_nodata(checked)}")
        translate_args += [str(probes[0].path), str(destination)]
        ctx.run_gdal(
            translate_args,
            extra_env=GDAL_ENV,
        )
        return probe_raster(ctx, destination, label=label)

    target = probes[0]
    target_srs = _source_srs(target)
    if target_srs is None:
        raise HandlerError(f"{label}缺少可用的 CRS，无法确定镶嵌目标坐标系")
    if any(not _same_crs(probe, target) for probe in probes[1:]):
        other = sorted({f"EPSG:{p.srid}" if p.srid is not None else "未知 CRS" for p in probes[1:]})
        note.append(
            f"输入{label} CRS 不一致（目标 {target_srs}，其余 {'、'.join(other)}），"
            f"已统一重投影到 {target_srs}"
        )

    min_x = min_y = math.inf
    max_x = max_y = -math.inf
    res_x = res_y = math.inf
    for probe in probes:
        sample = _pixel_sample_points(probe)
        source_srs = _source_srs(probe)
        if source_srs is None:
            raise HandlerError(f"{label}缺少可用的 CRS，无法重投影")
        if _same_crs(probe, target):
            mapped = sample
        else:
            mapped = _transform_points(ctx, sample, source_srs=source_srs, target_srs=target_srs)
        corners = mapped[:4]
        center_x, center_y = mapped[4]
        step_x = math.hypot(mapped[5][0] - center_x, mapped[5][1] - center_y)
        step_y = math.hypot(mapped[6][0] - center_x, mapped[6][1] - center_y)
        if not all(math.isfinite(value) and value > 0.0 for value in (step_x, step_y)):
            raise HandlerError(f"{label}像元尺寸换算失败，无法确定镶嵌分辨率")
        res_x = min(res_x, step_x)
        res_y = min(res_y, step_y)
        for x_value, y_value in corners:
            min_x = min(min_x, x_value)
            max_x = max(max_x, x_value)
            min_y = min(min_y, y_value)
            max_y = max(max_y, y_value)
    if not all(math.isfinite(value) for value in (min_x, min_y, max_x, max_y, res_x, res_y)):
        raise HandlerError(f"{label}范围换算失败，无法确定镶嵌网格")
    width = max(1, math.ceil((max_x - min_x) / res_x - 1e-9))
    height = max(1, math.ceil((max_y - min_y) / res_y - 1e-9))

    target_type = merge_raster_types([probe.data_type for probe in probes])
    distinct_types = sorted({probe.data_type for probe in probes})
    if len(distinct_types) > 1:
        note.append(
            f"输入{label}数据类型不一致（{'、'.join(distinct_types)}），已统一为 {target_type}"
        )
    if nodata is not None:
        fill = _validate_nodata_override(target_type, float(nodata))
        note.append(f"输出 NoData 已设置为 {format_nodata(fill)}")
    else:
        fill = _nodata_fill(target_type)
    gdal_res = gdal_resampling(resampling)

    work_dir = ctx.scratch_dir / "mosaic"
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    warped: list[Path] = []
    for index, probe in enumerate(probes):
        ctx.check_cancelled()
        warped_path = work_dir / f"warp_{index:04d}.tif"
        command = [
            "gdalwarp",
            "-overwrite",
            "-t_srs",
            target_srs,
            "-te",
            f"{min_x:.10f}",
            f"{min_y:.10f}",
            f"{max_x:.10f}",
            f"{max_y:.10f}",
            "-ts",
            str(width),
            str(height),
            "-r",
            gdal_res,
            "-of",
            "GTiff",
            "-ot",
            target_type,
        ]
        if probe.nodata is not None:
            command.extend(["-srcnodata", format_nodata(probe.nodata)])
        command.extend(
            [
                "-dstnodata",
                format_nodata(fill),
                "-co",
                "COMPRESS=DEFLATE",
                str(probe.path),
                str(warped_path),
            ]
        )
        ctx.run_gdal(command, extra_env=GDAL_ENV)
        if not warped_path.is_file() or warped_path.stat().st_size <= 0:
            raise HandlerError(f"第 {index + 1} 个{label}重投影结果为空，镶嵌失败")
        warped.append(warped_path)

    vrt_path = work_dir / "mosaic.vrt"
    ctx.run_gdal(
        ["gdalbuildvrt", "-overwrite", str(vrt_path), *[str(path) for path in warped]],
        extra_env=GDAL_ENV,
    )
    ctx.run_gdal(
        [
            "gdal_translate",
            "-of",
            "GTiff",
            *_GEOTIFF_CREATION_OPTIONS,
            str(vrt_path),
            str(destination),
        ],
        extra_env=GDAL_ENV,
    )
    if not destination.is_file() or destination.stat().st_size <= 0:
        raise HandlerError("镶嵌结果为空，未能生成 GeoTIFF")
    _LOGGER.info(
        "toolbox.mosaic_built",
        sources=len(probes),
        width=width,
        height=height,
        targetSrs=target_srs,
        dataType=target_type,
    )
    return probe_raster(ctx, destination, label=label)


def translate_geotiff_options() -> tuple[str, ...]:
    """返回 GeoTIFF 创建选项（压缩 + 分块 + 大文件保护）。"""

    return _GEOTIFF_CREATION_OPTIONS


# ----------------------------------------------------------------------
# ZIP / MBTiles 打包
# ----------------------------------------------------------------------


def write_directory_zip(source_dir: Path, target_zip: Path) -> tuple[int, int]:
    """把目录内普通文件按相对 POSIX 路径打包进 ZIP（跳过 ``task-meta.json``）。

    已压缩的瓦片/影像等以 ``ZIP_STORED`` 存储，JSON 等文本使用 ``ZIP_DEFLATED``。
    返回 ``(文件数, 总字节数)``。
    """

    root = Path(source_dir)
    if not root.is_dir():
        raise HandlerError(f"待打包目录不存在: {root.name}")
    destination = Path(target_zip)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    members: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for dirname in dirnames:
            if (current / dirname).is_symlink():
                raise HandlerError(f"打包目录内不允许符号链接目录: {dirname}")
        for filename in filenames:
            path = current / filename
            if path.is_symlink() or not path.is_file():
                raise HandlerError(f"打包目录内仅允许普通文件: {filename}")
            relative = path.relative_to(root).as_posix()
            if relative == "task-meta.json":
                continue
            members.append((path, relative))
    if not members:
        raise HandlerError("待打包目录为空，无法生成 ZIP")
    members.sort(key=lambda item: item[1])
    file_count = 0
    total_bytes = 0
    try:
        with zipfile.ZipFile(
            destination, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True
        ) as archive:
            for path, relative in members:
                compression = (
                    zipfile.ZIP_STORED
                    if path.suffix.lower() in _STORED_ZIP_SUFFIXES
                    else zipfile.ZIP_DEFLATED
                )
                archive.write(path, arcname=relative, compress_type=compression)
                size = path.stat().st_size
                file_count += 1
                total_bytes += size
    except (OSError, zipfile.BadZipFile) as exc:
        if destination.exists():
            destination.unlink(missing_ok=True)
        raise HandlerError(f"生成 ZIP 包失败: {exc}") from exc
    return file_count, total_bytes


@dataclass(frozen=True, slots=True)
class MbtilesStats:
    """写出的 MBTiles 统计。"""

    tile_count: int
    tiles_per_zoom: dict[int, int]
    tile_bytes: int
    min_zoom: int | None
    max_zoom: int | None
    total_bytes: int


def write_mbtiles_from_tiles(
    tile_root: Path,
    target: Path,
    *,
    metadata: Mapping[str, str],
    tile_extension: str,
    source_scheme: str,
    tile_grid: str = "square",
) -> MbtilesStats:
    """把 ``{z}/{x}/{y}.ext`` 瓦片目录写成标准 MBTiles（SQLite）。

    ``source_scheme="xyz"`` 时把行号翻转为 TMS（``row = 2^z - 1 - y``）；
    ``source_scheme="tms"`` 时直接使用文件路径中的 ``y`` 作为行号。
    ``metadata`` 的键值全部写入 ``metadata`` 表；``tiles`` 表使用
    ``(zoom_level, tile_column, tile_row, tile_data)`` 结构并建立唯一索引。
    ``tile_grid="square"`` 对应 Web Mercator（每级 ``2^z × 2^z``）；
    ``tile_grid="geographic"`` 对应 Cesium 全球地理瓦片金字塔（每级 ``2^(z+1) × 2^z``，
    例如 Quantized-Mesh）。
    """

    root = Path(tile_root)
    if not root.is_dir():
        raise HandlerError(f"瓦片目录不存在: {root.name}")
    if source_scheme not in ("xyz", "tms"):
        raise HandlerError(f"不支持的瓦片方向: {source_scheme!r}")
    if tile_grid not in ("square", "geographic"):
        raise HandlerError(f"不支持的瓦片网格类型: {tile_grid!r}")
    extension = tile_extension.lower().lstrip(".")
    rows: list[tuple[int, int, int, bytes]] = []
    per_zoom: dict[int, int] = {}
    tile_bytes = 0
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for filename in filenames:
            path = current / filename
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            match = _TILE_FILE_RE.fullmatch(relative)
            if match is None or match.group("ext").lower() != extension:
                continue
            zoom = int(match.group("z"))
            column = int(match.group("x"))
            y_value = int(match.group("y"))
            limit = 1 << zoom
            x_limit = limit * 2 if tile_grid == "geographic" else limit
            if zoom > 22 or not (0 <= column < x_limit and 0 <= y_value < limit):
                raise HandlerError(f"瓦片坐标非法: {relative}")
            row = (limit - 1 - y_value) if source_scheme == "xyz" else y_value
            data = path.read_bytes()
            if not data:
                raise HandlerError(f"瓦片为空: {relative}")
            rows.append((zoom, column, row, data))
            per_zoom[zoom] = per_zoom.get(zoom, 0) + 1
            tile_bytes += len(data)
    if not rows:
        raise HandlerError("未找到可写入 MBTiles 的瓦片")
    rows.sort(key=lambda item: (item[0], item[1], item[2]))
    destination = Path(target)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    try:
        connection = sqlite3.connect(str(destination))
        try:
            connection.execute(f"PRAGMA application_id = {_MBTILES_APPLICATION_ID}")
            connection.execute("CREATE TABLE metadata (name TEXT, value TEXT)")
            connection.execute(
                "CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, "
                "tile_row INTEGER, tile_data BLOB)"
            )
            connection.execute(
                "CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row)"
            )
            connection.executemany(
                "INSERT INTO metadata (name, value) VALUES (?, ?)",
                [(str(key), str(value)) for key, value in metadata.items()],
            )
            connection.executemany(
                "INSERT INTO tiles (zoom_level, tile_column, tile_row, tile_data) "
                "VALUES (?, ?, ?, ?)",
                rows,
            )
            connection.commit()
            check = connection.execute("PRAGMA quick_check").fetchone()
            if check is None or str(check[0]).lower() != "ok":
                raise HandlerError(f"MBTiles 完整性检查失败: {check!r}")
        finally:
            connection.close()
    except HandlerError:
        destination.unlink(missing_ok=True)
        raise
    except sqlite3.Error as exc:
        destination.unlink(missing_ok=True)
        raise HandlerError(f"写入 MBTiles 失败: {exc}") from exc
    zooms = sorted(per_zoom)
    total_size = destination.stat().st_size
    _LOGGER.info(
        "toolbox.mbtiles_written",
        tiles=len(rows),
        zoomMin=zooms[0],
        zoomMax=zooms[-1],
        totalBytes=total_size,
    )
    return MbtilesStats(
        tile_count=len(rows),
        tiles_per_zoom={zoom: per_zoom[zoom] for zoom in zooms},
        tile_bytes=tile_bytes,
        min_zoom=zooms[0],
        max_zoom=zooms[-1],
        total_bytes=total_size,
    )


def read_json_object(path: Path, *, label: str) -> dict[str, Any]:
    """读取本地 JSON 文件并校验顶层为对象（错误信息包含中文标签）。"""

    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HandlerError(f"无法读取{label}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HandlerError(f"{label}不是合法 JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise HandlerError(f"{label}顶层必须是 JSON 对象")
    return data


__all__ = [
    "GDAL_ENV",
    "MbtilesStats",
    "RasterProbe",
    "build_mosaic",
    "format_nodata",
    "gdal_resampling",
    "merge_raster_types",
    "probe_raster",
    "read_json_object",
    "resolve_optional_tool",
    "translate_geotiff_options",
    "write_directory_zip",
    "write_mbtiles_from_tiles",
]
