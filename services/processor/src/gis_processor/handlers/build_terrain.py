"""``build_terrain`` 算子：把 DEM 重投影为 Web Mercator 网格并生成 Terrain-RGB 瓦片。

处理流程：

1. 校验数据集类别必须是 ``terrain``（``resolve_asset_kind``）；解析 ``params_json``
   （``format`` / ``minZoom`` / ``maxZoom``，容忍 ``None`` 或非 dict）；
2. 经 ``prepare_source`` 从 ``gis-raw`` 下载 DEM（支持 ZIP 内 DEM）至本地任务目录；
3. ``gdalinfo -json`` 探测 CRS、WGS84 bbox、源 SRS、NoData、像元分辨率与波段；
   无 CRS / 无有效 bbox / 无地理变换时给出明确 ``HandlerError``；
4. 按 ``max_terrain_zoom`` 与 ``max_terrain_tiles`` 规划实际缩放范围（超限自动钳制/
   降级并记录 warning）；
5. ``gdalwarp`` 将第 1 波段重投影/重采样到与内部工作层级瓦片网格严格对齐的
   EPSG:3857 Float32 栅格（bilinear，NoData=-32768）；工作层级取 ``maxZoom``，若
   DEM 在该层级不足 32 像素则提高到足以覆盖 32 像素的最小层级，避免 warp 丢失
   小范围 DEM；``gdal_translate -of ENVI`` 导出后由标准库 ``array('f')`` 读取；
6. 纯标准库 ``zlib`` 切片并编码 256×256 8-bit RGB PNG（Terrain-RGB 编码），
   低缩放级别对工作栅格做最近邻采样（以有效像元包围盒约束采样范围）；NoData/
   越界像元统一编码为 ``RGB(0, 0, 0)``；同时统计重采样栅格的有效高程
   min/max/mean；
7. 生成 ``layer.json`` 与 ``{z}/{x}/{y}.png``，仅将最终产物目录上传到
   ``gis-terrain`` 的 ``terrain/{dataset_id}/``；
8. 返回 ``DatasetUpdate``：``artifact_key="terrain/{id}"``、WGS84 ``bbox``、
   ``center_lng/lat/alt``、``srid=4326``、``status="ready"`` 与地形 ``meta_json``。

当前镜像未集成 Quantized-Mesh 生成工具，``format=quantized_mesh`` 会明确失败并
提示仅支持 ``terrain_rgb``。
"""

from __future__ import annotations

import json
import math
from array import array
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler, TaskCanceledError
from gis_processor.handlers.common import prepare_source, resolve_asset_kind
from gis_processor.handlers.gdal_utils import BBox, load_gdal_json, summarize_raster
from gis_processor.handlers.terrain_tiles import (
    DEFAULT_TILE_NODATA,
    TILE_SIZE,
    build_layer_json,
    compute_elevation_stats,
    compute_valid_bounds,
    encode_terrain_tile_png,
    fitting_zoom_for_bbox,
    maxzoom_ground_resolution,
    plan_zoom_levels,
    read_envi_float32,
    terrain_encoding_metadata,
    tile_grid_extent,
    tile_range_for_bbox,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate
from gis_processor.storage.s3_client import build_terrain_prefix

_LOGGER = get_logger(__name__)

TERRAIN_FORMAT_RGB = "terrain_rgb"
"""当前镜像实际支持的 Terrain 输出格式。"""

DEFAULT_MIN_ZOOM = 0
"""默认最小缩放级别。"""

DEFAULT_MAX_ZOOM = 10
"""默认最大缩放级别（可通过 ``max_terrain_zoom`` 进一步收紧）。"""

MAX_PARAM_ZOOM = 22
"""用户参数允许的最大缩放级别。"""

WORKING_MIN_PIXELS = 32.0
"""内部重采样栅格中 bbox 短边至少覆盖的像素数（避免小 DEM/低 maxZoom 被 warp 丢失）。"""

_EARTH_METERS_PER_DEGREE = 111_320.0
"""粗略的每度地面距离（米），仅用于估算源 DEM 分辨率。"""

# 仅在 PROJJSON / WKT 均不可用时用于判断地理坐标系（度）的常见 EPSG 兜底集合。
_GEOGRAPHIC_EPSG: frozenset[int] = frozenset({4214, 4258, 4269, 4283, 4322, 4326, 4490, 4610})


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------


def normalize_terrain_format(value: Any) -> str:
    """归一化 ``params_json.format``：仅接受 Terrain-RGB 别名；Quantized-Mesh 明确报错。"""

    if value is None:
        return TERRAIN_FORMAT_RGB
    if not isinstance(value, str) or not value.strip():
        raise HandlerError(f"参数 format 必须是非空字符串，当前仅支持 {TERRAIN_FORMAT_RGB}")
    key = value.strip().lower().replace("_", "").replace("-", "")
    if key == "terrainrgb":
        return TERRAIN_FORMAT_RGB
    if key == "quantizedmesh":
        raise HandlerError(
            "当前镜像未集成 Quantized-Mesh 生成工具，format=quantized_mesh 暂不可用；"
            "当前仅支持 format=terrain_rgb（输出 Terrain-RGB PNG 瓦片与 layer.json）"
        )
    raise HandlerError(
        f"不支持的 format={value!r}；当前仅支持 format=terrain_rgb"
        "（quantized_mesh 尚未集成，无法生成 .terrain 瓦片）"
    )


def parse_zoom_param(value: Any, *, name: str, default: int) -> int:
    """校验单个缩放级别参数：必须为 0..22 的整数（拒绝 bool/浮点/字符串）。"""

    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise HandlerError(f"参数 {name} 必须是 0..{MAX_PARAM_ZOOM} 的整数，实际为 {value!r}")
    if value < 0 or value > MAX_PARAM_ZOOM:
        raise HandlerError(f"参数 {name}={value} 超出允许范围 0..{MAX_PARAM_ZOOM}")
    return value


def _first_param(params: Mapping[str, Any], *names: str) -> Any:
    """按顺序读取首个非 None 的参数（支持 camelCase 与 snake_case 别名）。"""

    for name in names:
        if name in params and params[name] is not None:
            return params[name]
    return None


@dataclass(frozen=True, slots=True)
class TerrainParams:
    """``build_terrain`` 的用户参数（已完成格式归一化与范围校验）。"""

    terrain_format: str
    min_zoom: int
    max_zoom: int


def parse_terrain_params(params: Any) -> TerrainParams:
    """解析并校验 ``params_json``；``None`` 或非 dict 一律按空参数（全部默认值）处理。"""

    mapping: Mapping[str, Any] = params if isinstance(params, Mapping) else {}
    terrain_format = normalize_terrain_format(mapping.get("format"))
    min_zoom = parse_zoom_param(
        _first_param(mapping, "minZoom", "min_zoom"),
        name="minZoom",
        default=DEFAULT_MIN_ZOOM,
    )
    max_zoom = parse_zoom_param(
        _first_param(mapping, "maxZoom", "max_zoom"),
        name="maxZoom",
        default=DEFAULT_MAX_ZOOM,
    )
    if min_zoom > max_zoom:
        raise HandlerError(f"参数非法: minZoom={min_zoom} 不能大于 maxZoom={max_zoom}")
    return TerrainParams(terrain_format=terrain_format, min_zoom=min_zoom, max_zoom=max_zoom)


# ----------------------------------------------------------------------
# 源 DEM 探测
# ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SourceProbe:
    """源 DEM 的归一化探测结果。"""

    srid: int | None
    bbox: BBox
    width: int
    height: int
    band_count: int
    data_type: str
    nodata: float | None
    geo_transform: tuple[float, float, float, float, float, float]
    is_geographic: bool
    warnings: tuple[str, ...] = ()

    @property
    def nodata_is_nan(self) -> bool:
        """源 ``NoData`` 是否为 NaN（JSON 无法表示，写入 meta 时需单独标记）。"""

        return self.nodata is not None and math.isnan(self.nodata)


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer() and value > 0:
        return int(value)
    return None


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


def _iter_projjson_candidates(info: Mapping[str, Any]) -> Sequence[Any]:
    candidates: list[Any] = []
    coordinate_system = info.get("coordinateSystem")
    if isinstance(coordinate_system, Mapping):
        candidates.append(coordinate_system.get("projjson"))
    stac = info.get("stac")
    if isinstance(stac, Mapping):
        candidates.append(stac.get("proj:projjson"))
    return candidates


def _is_geographic_projjson(node: Any) -> bool | None:
    """判断 PROJJSON 是否为地理坐标系；无法判断时返回 ``None``。"""

    if not isinstance(node, Mapping):
        return None
    crs_type = node.get("type")
    if not isinstance(crs_type, str):
        return None
    lowered = crs_type.lower()
    if lowered.startswith("geographic"):
        return True
    if lowered.startswith(("projected", "engineered")):
        return False
    if lowered.startswith("compound"):
        components = node.get("components")
        if isinstance(components, Sequence) and not isinstance(components, (str, bytes)):
            for component in components:
                component_type = (
                    str(component.get("type", "")).lower() if isinstance(component, Mapping) else ""
                )
                if component_type.startswith("geographic"):
                    return True
                if component_type.startswith("projected"):
                    return False
        return False
    return None


def _detect_geographic(info: Mapping[str, Any], srid: int | None) -> bool:
    """判断源 CRS 是否为地理坐标系（单位为度），用于估算地面分辨率。"""

    for candidate in _iter_projjson_candidates(info):
        detected = _is_geographic_projjson(candidate)
        if detected is not None:
            return detected
    coordinate_system = info.get("coordinateSystem")
    if isinstance(coordinate_system, Mapping):
        wkt = coordinate_system.get("wkt")
        if isinstance(wkt, str):
            upper = wkt.lstrip().upper()
            if upper.startswith(("GEOGCRS", "GEOGCS", "GEODCRS", "GEODETICCRS")):
                return True
            if upper.startswith(("PROJCRS", "PROJCS", "PROJECTEDCRS")):
                return False
    return srid in _GEOGRAPHIC_EPSG


def inspect_source(info: Mapping[str, Any]) -> SourceProbe:
    """校验并归一化 ``gdalinfo -json`` 输出（纯函数，便于单测）。

    无 CRS、无有效 WGS84 bbox、无栅格尺寸或无有效 ``geoTransform`` 时抛出明确的
    :class:`HandlerError`；多波段仅选用第 1 波段并记录 warning。
    """

    summary = summarize_raster(dict(info))
    warnings: list[str] = []
    if not summary.has_crs:
        raise HandlerError(
            "DEM 缺少 CRS（坐标参考系）定义，无法重投影生成地形瓦片；"
            "请提供带 CRS 与地理参考的 DEM（如 GeoTIFF）"
        )
    if summary.bbox is None:
        raise HandlerError(
            "DEM 缺少有效的 WGS84 范围（gdalinfo 未返回可用的 wgs84Extent/bbox），"
            "无法切分地形瓦片；请检查 DEM 的地理参考是否完整"
        )

    raw_size = info.get("size")
    width = height = None
    if (
        isinstance(raw_size, Sequence)
        and not isinstance(raw_size, (str, bytes))
        and len(raw_size) >= 2
    ):
        width = _positive_int(raw_size[0])
        height = _positive_int(raw_size[1])
    if width is None or height is None:
        raise HandlerError("gdalinfo 未返回有效的栅格尺寸（size），无法生成地形瓦片")

    raw_geo_transform = info.get("geoTransform")
    geo_transform: tuple[float, float, float, float, float, float] | None = None
    if (
        isinstance(raw_geo_transform, Sequence)
        and not isinstance(raw_geo_transform, (str, bytes))
        and len(raw_geo_transform) >= 6
    ):
        parsed = [_finite_float(value) for value in raw_geo_transform[:6]]
        if all(value is not None for value in parsed):
            gt0, gt1, gt2, gt3, gt4, gt5 = (float(value) for value in parsed if value is not None)
            geo_transform = (gt0, gt1, gt2, gt3, gt4, gt5)
    if geo_transform is None:
        raise HandlerError("DEM 缺少有效的地理变换参数（geoTransform），无法计算源分辨率与地理参考")
    if (
        math.hypot(geo_transform[1], geo_transform[4]) <= 0.0
        or math.hypot(geo_transform[2], geo_transform[5]) <= 0.0
    ):
        raise HandlerError("DEM 的 geoTransform 像元尺寸为 0，地理参考无效")

    raw_bands = info.get("bands")
    bands: list[Mapping[str, Any]] = []
    if isinstance(raw_bands, Sequence) and not isinstance(raw_bands, (str, bytes)):
        bands = [band for band in raw_bands if isinstance(band, Mapping)]
    if not bands:
        raise HandlerError("DEM 不包含任何波段，无法生成地形瓦片")
    first_band = bands[0]
    band_count = len(bands)
    data_type = str(first_band.get("type") or "Unknown")
    nodata, nodata_parsable = _parse_nodata(first_band.get("noDataValue"))
    if not nodata_parsable:
        warnings.append(
            f"无法解析 DEM 的 NoData 值 {first_band.get('noDataValue')!r}，将按无 NoData 处理"
        )
        nodata = None
    elif nodata is not None and not math.isfinite(nodata) and not math.isnan(nodata):
        warnings.append(f"DEM 的 NoData 值 {nodata!r} 非有限，将按无 NoData 处理")
        nodata = None
    if band_count > 1:
        warnings.append(f"DEM 含 {band_count} 个波段，仅使用第 1 波段作为高程数据")

    srid = summary.srid
    if srid is None:
        warnings.append(
            "无法从 CRS 解析 EPSG 代码（sourceSrid 为空），源分辨率将按投影坐标单位（米）估算"
        )
    return SourceProbe(
        srid=srid,
        bbox=summary.bbox,
        width=width,
        height=height,
        band_count=band_count,
        data_type=data_type,
        nodata=nodata,
        geo_transform=geo_transform,
        is_geographic=_detect_geographic(info, srid),
        warnings=tuple(warnings),
    )


def estimate_source_resolution(probe: SourceProbe) -> tuple[float, float]:
    """估算源 DEM 在 bbox 中心处的近似地面分辨率 ``(x 米/像素, y 米/像素)``。

    地理坐标系按 ``111320 米/度``（经度方向乘以 ``cos(中心纬度)``）换算；投影坐标系
    假定线性单位为米。该值仅作元数据参考，不参与切片计算。
    """

    geo_transform = probe.geo_transform
    pixel_x = math.hypot(geo_transform[1], geo_transform[4])
    pixel_y = math.hypot(geo_transform[2], geo_transform[5])
    if not probe.is_geographic:
        return (pixel_x, pixel_y)
    center_lat = (probe.bbox[1] + probe.bbox[3]) / 2.0
    lon_scale = max(0.0, math.cos(math.radians(center_lat)))
    return (
        pixel_x * _EARTH_METERS_PER_DEGREE * lon_scale,
        pixel_y * _EARTH_METERS_PER_DEGREE,
    )


def _format_nodata(value: float) -> str:
    if math.isnan(value):
        return "nan"
    if math.isinf(value):
        return "inf" if value > 0 else "-inf"
    return repr(float(value))


def build_warp_command(
    source: Path,
    target: Path,
    *,
    extent: tuple[float, float, float, float],
    width: int,
    height: int,
    source_nodata: float | None,
) -> list[str]:
    """构造 ``gdalwarp`` 参数：EPSG:3857、bilinear、Float32 单波段、对齐瓦片网格。"""

    minx, miny, maxx, maxy = extent
    command = [
        "gdalwarp",
        "-overwrite",
        "-t_srs",
        "EPSG:3857",
        "-r",
        "bilinear",
        "-of",
        "GTiff",
        "-ot",
        "Float32",
        "-b",
        "1",
        "-dstnodata",
        _format_nodata(DEFAULT_TILE_NODATA),
    ]
    if source_nodata is not None:
        command.extend(["-srcnodata", _format_nodata(source_nodata)])
    command.extend(
        [
            "-te",
            f"{minx:.6f}",
            f"{miny:.6f}",
            f"{maxx:.6f}",
            f"{maxy:.6f}",
            "-ts",
            str(width),
            str(height),
            "-co",
            "COMPRESS=DEFLATE",
            str(source),
            str(target),
        ]
    )
    return command


# ----------------------------------------------------------------------
# 算子实现
# ----------------------------------------------------------------------


class BuildTerrainHandler(JobHandler):
    """DEM 转 Terrain-RGB 瓦片算子（``build_terrain``，重型队列）。

    输入必须是 ``category=terrain`` 的 DEM 数据集；输出上传到 ``gis-terrain`` 的
    ``terrain/{dataset_id}/`` 前缀下（``layer.json`` + ``{z}/{x}/{y}.png``），并
    回写 ``artifact_key``、``bbox``、``center_*``、``srid=4326`` 与地形元数据。
    """

    job_type = "build_terrain"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """执行地形切片并返回待原子写回的 ``gis_datasets`` 字段。"""

        kind = resolve_asset_kind(ctx.dataset)
        if kind != "terrain":
            raise HandlerError(
                f"build_terrain 仅支持 category=terrain 的地形数据集，当前数据集类别为 {kind!r}"
            )
        # 参数校验先于下载：非法 format / zoom 直接失败，不产生任何对象存储访问。
        params = parse_terrain_params(ctx.job.params_json)

        prepared = prepare_source(ctx, data_type="raster")
        source = prepared.path
        ctx.check_cancelled()

        ctx.report_progress(36)
        source_info = load_gdal_json(
            ctx.run_gdal(["gdalinfo", "-json", str(source)]).stdout,
            tool="gdalinfo",
        )
        probe = inspect_source(source_info)
        warnings: list[str] = list(probe.warnings)
        for message in warnings:
            _LOGGER.warning("build_terrain.source_warning", message=message)
        ctx.report_progress(38)
        ctx.check_cancelled()

        plan = plan_zoom_levels(
            probe.bbox,
            min_zoom=params.min_zoom,
            max_zoom=params.max_zoom,
            zoom_limit=ctx.settings.max_terrain_zoom,
            max_tiles=ctx.settings.max_terrain_tiles,
        )
        warnings.extend(plan.warnings)
        for message in plan.warnings:
            _LOGGER.warning("build_terrain.zoom_warning", message=message)
        if plan.max_zoom != params.max_zoom:
            _LOGGER.info(
                "build_terrain.zoom_adjusted",
                requestedMinZoom=params.min_zoom,
                requestedMaxZoom=params.max_zoom,
                minZoom=plan.min_zoom,
                maxZoom=plan.max_zoom,
                tileCount=plan.tile_count,
            )

        # 内部工作层级：至少等于用户 maxZoom；若 bbox 在 maxZoom 网格上过小（不足
        # WORKING_MIN_PIXELS 像素），提高到能覆盖足够像素的层级，避免 gdalwarp 因没有
        # 输出像元中心落入 DEM 而得到全 NoData。服务端仍只生成 [minZoom, maxZoom] 瓦片。
        working_zoom = max(
            plan.max_zoom,
            fitting_zoom_for_bbox(
                probe.bbox, min_pixels=WORKING_MIN_PIXELS, max_zoom=MAX_PARAM_ZOOM
            ),
        )
        if working_zoom != plan.max_zoom:
            _LOGGER.info(
                "build_terrain.working_zoom_raised",
                maxZoom=plan.max_zoom,
                workingZoom=working_zoom,
                minPixels=WORKING_MIN_PIXELS,
            )
        tile_bounds = tile_range_for_bbox(probe.bbox, working_zoom)
        grid_width = tile_bounds.columns * TILE_SIZE
        grid_height = tile_bounds.rows * TILE_SIZE
        grid_extent = tile_grid_extent(tile_bounds)

        # 重投影/重采样到与工作层级瓦片网格严格对齐的 EPSG:3857 Float32 栅格。
        warped = ctx.scratch_dir / "warped_3857.tif"
        ctx.report_progress(40)
        ctx.check_cancelled()
        ctx.run_gdal(
            build_warp_command(
                source,
                warped,
                extent=grid_extent,
                width=grid_width,
                height=grid_height,
                source_nodata=probe.nodata,
            )
        )
        ctx.report_progress(50)
        ctx.check_cancelled()

        # 导出为 ENVI 原始 Float32 二进制，再用标准库 array('f') 读取。
        raw_bin = ctx.scratch_dir / "dem.bin"
        ctx.run_gdal(
            [
                "gdal_translate",
                "-of",
                "ENVI",
                "-ot",
                "Float32",
                "-b",
                "1",
                str(warped),
                str(raw_bin),
            ]
        )
        ctx.report_progress(56)
        ctx.check_cancelled()
        grid: array = read_envi_float32(
            raw_bin, expected_width=grid_width, expected_height=grid_height
        )
        stats = compute_elevation_stats(grid, nodata=DEFAULT_TILE_NODATA)
        valid_bounds = compute_valid_bounds(
            grid, grid_width, grid_height, nodata=DEFAULT_TILE_NODATA
        )
        if (
            stats.valid_count == 0
            or valid_bounds is None
            or stats.minimum is None
            or stats.maximum is None
            or stats.mean is None
        ):
            raise HandlerError(
                "重采样后的 DEM 不包含任何有效高程像元（全部为 NoData/NaN），无法生成地形瓦片"
            )
        ctx.report_progress(60)
        ctx.check_cancelled()

        min_elevation = round(stats.minimum, 4)
        max_elevation = round(stats.maximum, 4)
        mean_elevation = round(stats.mean, 4)
        center_lng = (probe.bbox[0] + probe.bbox[2]) / 2.0
        center_lat = (probe.bbox[1] + probe.bbox[3]) / 2.0
        center_alt = mean_elevation

        res_x, res_y = estimate_source_resolution(probe)
        resolution = round((res_x + res_y) / 2.0, 4)
        if not math.isfinite(resolution) or resolution <= 0.0:
            raise HandlerError(
                f"无法估算 DEM 地面分辨率（resX={res_x!r}, resY={res_y!r} 米/像素），"
                "请检查 geoTransform 与 CRS"
            )
        tile_resolution = round(
            maxzoom_ground_resolution(plan.max_zoom) * max(0.0, math.cos(math.radians(center_lat))),
            4,
        )

        # 切片：仅把最终产物写入 output/terrain，中间栅格留在 scratch。
        terrain_dir = ctx.output_dir / "terrain"
        terrain_dir.mkdir(parents=True, exist_ok=True)
        total_tiles = plan.tile_count
        written = 0
        for zoom in range(plan.min_zoom, plan.max_zoom + 1):
            zoom_range = tile_range_for_bbox(probe.bbox, zoom)
            for tile_x, tile_y in zoom_range.iter_tiles():
                ctx.check_cancelled()
                png = encode_terrain_tile_png(
                    grid,
                    grid_width,
                    grid_height,
                    zoom=zoom,
                    max_zoom=working_zoom,
                    tile_x=tile_x,
                    tile_y=tile_y,
                    grid_x_min=tile_bounds.x_min,
                    grid_y_min=tile_bounds.y_min,
                    nodata=DEFAULT_TILE_NODATA,
                    valid_bounds=valid_bounds,
                )
                tile_path = terrain_dir / str(zoom) / str(tile_x) / f"{tile_y}.png"
                tile_path.parent.mkdir(parents=True, exist_ok=True)
                tile_path.write_bytes(png)
                written += 1
                ctx.report_progress(60 + int(22 * written / total_tiles))
        if written != total_tiles:
            raise HandlerError(
                f"地形瓦片生成数量与计划不一致: 计划 {total_tiles} 张，实际 {written} 张"
            )
        ctx.check_cancelled()
        ctx.report_progress(82)

        layer = build_layer_json(
            dataset_id=ctx.dataset.id,
            name=ctx.dataset.name,
            bbox=probe.bbox,
            center_lng=center_lng,
            center_lat=center_lat,
            center_alt=center_alt,
            min_zoom=plan.min_zoom,
            max_zoom=plan.max_zoom,
            min_elevation=min_elevation,
            max_elevation=max_elevation,
            mean_elevation=mean_elevation,
        )
        layer_path = terrain_dir / "layer.json"
        layer_path.write_text(
            json.dumps(layer, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )

        prefix = build_terrain_prefix(ctx.dataset.id)
        bucket = ctx.settings.s3_terrain_bucket
        layer_json_key = f"{prefix}/layer.json"
        expected_files = total_tiles + 1

        def on_upload_progress(done: int, total: int) -> None:
            if total <= 0:
                return
            percent = 82 + int(14 * done / total)
            ctx.report_progress(max(82, min(96, percent)))

        ctx.check_cancelled()
        try:
            upload_result = ctx.storage.upload_directory(
                bucket,
                prefix,
                terrain_dir,
                progress_callback=on_upload_progress,
                cancel_check=ctx.cancel_event.is_set,
                max_concurrency=ctx.settings.s3_upload_concurrency,
            )
        except TaskCanceledError:
            raise
        except Exception as exc:
            # 若取消标志已触发，upload_directory 抛出的取消异常统一归一为 TaskCanceledError。
            ctx.check_cancelled()
            raise HandlerError(f"上传地形瓦片到 {bucket} 失败: {exc}") from exc

        uploaded_keys = set(upload_result.uploaded_keys)
        if (
            upload_result.file_count != expected_files
            or upload_result.bucket != bucket
            or upload_result.prefix.rstrip("/") != prefix
            or layer_json_key not in uploaded_keys
        ):
            raise HandlerError(
                f"地形目录上传结果不完整或目标不一致: 期望 {bucket}/{prefix} 下 "
                f"{expected_files} 个对象（含 layer.json），实际 bucket={upload_result.bucket!r}、"
                f"prefix={upload_result.prefix!r}、file_count={upload_result.file_count}"
            )
        ctx.report_progress(96)

        encoding = terrain_encoding_metadata()
        meta: dict[str, Any] = {
            "kind": "terrain",
            "minElevation": min_elevation,
            "maxElevation": max_elevation,
            "meanElevation": mean_elevation,
            "elevationUnit": "meters",
            "resolution": resolution,
            "resolutionUnit": "meters",
            "tileResolution": tile_resolution,
            "tileResolutionUnit": "meters",
            "tileSize": TILE_SIZE,
            "rasterZoom": working_zoom,
            "rasterWidth": grid_width,
            "rasterHeight": grid_height,
            "sourceSrid": probe.srid,
            "sourceWidth": probe.width,
            "sourceHeight": probe.height,
            "dataType": probe.data_type,
            "noData": (
                None
                if probe.nodata is None or not math.isfinite(probe.nodata)
                else float(probe.nodata)
            ),
            "bandCount": probe.band_count,
            "selectedBand": 1,
            "terrainFormat": params.terrain_format,
            "minZoom": plan.min_zoom,
            "maxZoom": plan.max_zoom,
            "requestedMinZoom": params.min_zoom,
            "requestedMaxZoom": params.max_zoom,
            "tileCount": total_tiles,
            "tilesPerZoom": {str(zoom): count for zoom, count in plan.tiles_per_zoom.items()},
            "tileScheme": "xyz",
            "tileUrlTemplate": "{z}/{x}/{y}.png",
            "elevationEncoding": encoding,
            "layerJsonKey": layer_json_key,
            "artifactPrefix": prefix,
            "warnings": warnings,
        }
        if probe.nodata_is_nan:
            meta["noDataIsNaN"] = True

        _LOGGER.info(
            "build_terrain.completed",
            bucket=bucket,
            prefix=prefix,
            terrainFormat=params.terrain_format,
            minZoom=plan.min_zoom,
            maxZoom=plan.max_zoom,
            tileCount=total_tiles,
            fileCount=upload_result.file_count,
            totalBytes=upload_result.total_bytes,
            minElevation=min_elevation,
            maxElevation=max_elevation,
            meanElevation=mean_elevation,
        )
        return DatasetUpdate(
            status="ready",
            artifact_key=prefix,
            srid=4326,
            bbox=probe.bbox,
            center_lng=center_lng,
            center_lat=center_lat,
            center_alt=center_alt,
            meta_json=meta,
        )


__all__ = [
    "DEFAULT_MAX_ZOOM",
    "DEFAULT_MIN_ZOOM",
    "TERRAIN_FORMAT_RGB",
    "BuildTerrainHandler",
    "SourceProbe",
    "TerrainParams",
    "build_warp_command",
    "estimate_source_resolution",
    "inspect_source",
    "normalize_terrain_format",
    "parse_terrain_params",
    "parse_zoom_param",
]
