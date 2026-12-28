"""``toolbox_imagery_process`` 算子：已废弃复合影像算子（仅历史任务重试兼容）。

保留影像镶嵌、裁剪、去黑边与 XYZ 切片实现，供 ``toolbox_imagery_tiles`` 与旧复合算子
（``operation=tile|mosaic|clip|nodata_clean``）复用；v1.13 起控制面仅保留
``toolbox_imagery_tiles`` 等现行单职责工具，本模块的复合算子仅用于历史任务重试。

参数（均为可选，camelCase 为主，兼容 snake_case 别名）：

* ``operation``：``tile``（默认）| ``mosaic`` | ``clip`` | ``nodata_clean``；
* ``minZoom`` / ``maxZoom``：XYZ 瓦片缩放范围，默认 0..16，允许 0..22；
* ``format``：``png``（默认）| ``webp`` | ``jpg`` | ``geotiff``；
* ``outputPackage``：``directory``（默认）| ``mbtiles`` | ``zip`` | ``file``；
* ``resampling``：``nearest`` | ``bilinear``（默认）| ``cubic`` | ``average``；
* ``clipGeoJsonPath``：``operation=clip`` 必填，相对 ``dataDir`` 的 GeoJSON 路径
  （仅接受 Polygon / MultiPolygon 几何，经 ``safe_param_path`` 校验）；
* ``blackValue`` / ``blackTolerance``：``nodata_clean`` 的黑色判定值（默认 0）与容差（默认 0）。

切片（``_run_tile``，由 ``toolbox_imagery_tiles`` 传入）扩展参数：

* ``tileSrid``：切片坐标系，仅支持 ``3857``（Web Mercator，默认）或 ``4326``（WGS84
  geodetic；zoom 0 为 2 列×1 行，zoom z 时 x∈[0, 2^(z+1)-1]、y∈[0, 2^z-1]，y=0 在北）；
* ``nodataColor``（``#RRGGBB``，空串表示不启用）与 ``nodataTolerance``（0..50，默认 5）：
  启用时在 8-bit RGB/RGBA 切片源上调用 ``nearblack -setalpha`` 把与边界连通的近似目标色
  转为透明；JPG 不支持透明，透明区域按黑色合成并写 warning；
* ``sourceSrid``（可选，2000..100000）：仅当输入影像缺 CRS 或需显式覆盖其自带 CRS 时，
  用 ``gdal_translate -of VRT -a_srs EPSG:<sourceSrid>`` 在 scratch 下生成带坐标系的临时 VRT
  再参与合并与切片（不修改源文件，不传 ``/vsi*``）；缺 CRS 且未传入时明确报错；
* 多幅输入时先用 ``gdalbuildvrt -overwrite`` 合并为临时 VRT 再统一切片（单幅直接处理）。

处理流程：

1. 先做纯参数校验，再经 ``resolve_toolbox_job`` / ``expand_toolbox_inputs`` 准备输入；
2. 逐输入 ``gdalinfo -json`` 探测 CRS / WGS84 范围 / 波段 / NoData（缺失即中文报错）；
3. 按 operation 生成中间 GeoTIFF（均在 scratch，子进程经 ``ctx.run_gdal`` 执行）：

   * ``mosaic``：多源统一 CRS/分辨率/NoData 后 ``gdalbuildvrt`` + ``gdal_translate``；
     单源直接压缩转存；
   * ``clip``：校验并规范化裁剪 GeoJSON 后 ``gdalwarp -cutline -crop_to_cutline -dstalpha``；
   * ``nodata_clean``：``nearblack -setalpha`` 把与边界连通的黑色像素置为透明（仅 Byte RGB/RGBA）；
   * ``tile``：优先 ``gdal2tiles --xyz --profile=mercator|geodetic``，缺失时逐瓦片
     ``gdalwarp`` 回退；
     8-bit RGB/RGBA 之外的输入先转成 8-bit 渲染源，瓦片统一为 256×256 PNG（再经 Pillow 转
     webp/jpg），NoData/越界为透明；

4. 输出：``directory`` / ``file`` / ``zip``（安全 ZIP，瓦片或单图放在包根）/ ``mbtiles``
   （标准 SQLite：``metadata`` + ``tiles``，行号按 TMS 存储），瓦片目录/包附带
   ``metadata.json``（mbtiles 写入 metadata 表）；
5. ``finalize_toolbox_job`` 写 task-meta/result_json，按需上传注册。

产物约定（主产物 ``primary_file``）：``tile``+``directory`` → ``metadata.json``；
``tile``+``zip`` → ``tiles.zip``；``tile``+``mbtiles`` → ``tiles.mbtiles``；
单栅格操作 → ``{operation}.{ext}``（``mosaic.tif`` / ``clip.png`` 等），``zip`` 时为
``{operation}.zip``（包内为同名单文件）。
"""

from __future__ import annotations

import json
import math
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from gis_processor.handlers.base import (
    GdalCommandError,
    GdalNotFoundError,
    HandlerError,
    JobContext,
    JobHandler,
)
from gis_processor.handlers.terrain_tiles import (
    TILE_SIZE,
    WEB_MERCATOR_HALF_WORLD,
    WEB_MERCATOR_WORLD,
    TileRange,
    tile_range_for_bbox,
)
from gis_processor.handlers.toolbox_core import (
    ToolboxJob,
    expand_toolbox_inputs,
    finalize_toolbox_job,
    find_toolbox_files,
    resolve_toolbox_job,
    safe_param_path,
)
from gis_processor.handlers.toolbox_raster_common import (
    GDAL_ENV,
    RasterProbe,
    build_mosaic,
    gdal_resampling,
    probe_raster,
    resolve_optional_tool,
    translate_geotiff_options,
    write_directory_zip,
    write_mbtiles_from_tiles,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

OPERATIONS: tuple[str, ...] = ("tile", "mosaic", "clip", "nodata_clean")
FORMATS: tuple[str, ...] = ("png", "webp", "jpg", "geotiff")
PACKAGES: tuple[str, ...] = ("directory", "mbtiles", "zip", "file")
RESAMPLINGS: tuple[str, ...] = ("nearest", "bilinear", "cubic", "average")
RASTER_SUFFIXES: tuple[str, ...] = (".tif", ".tiff", ".img", ".jp2", ".vrt")
TILE_SRIDS: tuple[int, ...] = (3857, 4326)

DEFAULT_MIN_ZOOM = 0
DEFAULT_MAX_ZOOM = 16
MIN_ZOOM = 0
MAX_ZOOM = 22
MAX_INPUT_RASTERS = 512
MAX_CLIP_GEOJSON_BYTES = 16 * 1024 * 1024

_IMAGE_EXTENSIONS = {"png": "png", "webp": "webp", "jpg": "jpg", "geotiff": "tif"}
_FORMAT_ALIASES = {"jpeg": "jpg", "tif": "geotiff", "tiff": "geotiff"}
_SINGLE_OUTPUT_HINTS = "mosaic / clip / nodata_clean 请使用 outputPackage=directory、file 或 zip"
_FEATURE_TYPES = ("Polygon", "MultiPolygon")
_BOUNDARY_EPS = 1e-9
_TILE_PROFILES = {3857: "mercator", 4326: "geodetic"}
_TILE_TARGET_SRS = {3857: "EPSG:3857", 4326: "EPSG:4326"}


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ImageryParams:
    """``toolbox_imagery_process`` 的已校验参数。"""

    operation: str
    min_zoom: int
    max_zoom: int
    image_format: str
    output_package: str
    resampling: str
    clip_geojson_path: str | None = None
    black_value: int = 0
    black_tolerance: int = 0
    tile_srid: int = 3857
    nodata_color: str = ""
    nodata_tolerance: int = 5
    source_srid: int | None = None


def _first_param(params: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in params and params[name] is not None:
            return params[name]
    return None


def _normalise_choice(
    value: Any,
    *,
    label: str,
    default: str,
    choices: tuple[str, ...],
    aliases: Mapping[str, str] | None = None,
) -> str:
    if value is None:
        return default
    if not isinstance(value, str) or not value.strip():
        raise HandlerError(f"参数 {label} 必须是字符串，可选值：{' / '.join(choices)}")
    text = value.strip().lower()
    if aliases and text in aliases:
        text = aliases[text]
    if text not in choices:
        raise HandlerError(f"参数 {label}={value!r} 非法，仅支持 {' / '.join(choices)}")
    return text


def _int_param(
    value: Any,
    *,
    label: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise HandlerError(f"参数 {label} 必须是 {minimum}..{maximum} 的整数，实际为 {value!r}")
    if value < minimum or value > maximum:
        raise HandlerError(f"参数 {label}={value} 超出允许范围 {minimum}..{maximum}")
    return int(value)


def parse_imagery_params(params: Any) -> ImageryParams:
    """解析并校验算子参数以及 operation/format/outputPackage 的组合合法性。"""

    if not isinstance(params, Mapping):
        raise HandlerError("params_json 必须是 JSON 对象")
    operation = _normalise_choice(
        _first_param(params, "operation"),
        label="operation",
        default="tile",
        choices=OPERATIONS,
        aliases={"nodata-clean": "nodata_clean", "nodataclean": "nodata_clean"},
    )
    min_zoom = _int_param(
        _first_param(params, "minZoom", "min_zoom"),
        label="minZoom",
        default=DEFAULT_MIN_ZOOM,
        minimum=MIN_ZOOM,
        maximum=MAX_ZOOM,
    )
    max_zoom = _int_param(
        _first_param(params, "maxZoom", "max_zoom"),
        label="maxZoom",
        default=DEFAULT_MAX_ZOOM,
        minimum=MIN_ZOOM,
        maximum=MAX_ZOOM,
    )
    if min_zoom > max_zoom:
        raise HandlerError(f"参数非法: minZoom={min_zoom} 不能大于 maxZoom={max_zoom}")
    image_format = _normalise_choice(
        _first_param(params, "format"),
        label="format",
        default="png",
        choices=FORMATS,
        aliases=_FORMAT_ALIASES,
    )
    output_package = _normalise_choice(
        _first_param(params, "outputPackage", "output_package"),
        label="outputPackage",
        default="directory",
        choices=PACKAGES,
    )
    resampling = _normalise_choice(
        _first_param(params, "resampling"),
        label="resampling",
        default="bilinear",
        choices=RESAMPLINGS,
        aliases={"near": "nearest"},
    )
    clip_raw = _first_param(params, "clipGeoJsonPath", "clip_geojson_path")
    if clip_raw is not None and (not isinstance(clip_raw, str) or not clip_raw.strip()):
        raise HandlerError("参数 clipGeoJsonPath 必须是非空字符串（相对 dataDir 的 GeoJSON 路径）")
    black_value = _int_param(
        _first_param(params, "blackValue", "black_value"),
        label="blackValue",
        default=0,
        minimum=0,
        maximum=255,
    )
    black_tolerance = _int_param(
        _first_param(params, "blackTolerance", "black_tolerance"),
        label="blackTolerance",
        default=0,
        minimum=0,
        maximum=255,
    )

    if operation == "tile":
        if image_format == "geotiff":
            raise HandlerError(
                "operation=tile 不支持 format=geotiff：XYZ 瓦片仅支持 png / webp / jpg；"
                "如需 GeoTIFF 请使用 mosaic / clip / nodata_clean"
            )
        if output_package == "file":
            raise HandlerError(
                "operation=tile 不支持 outputPackage=file：瓦片请使用 directory / zip / mbtiles"
            )
    else:
        if output_package == "mbtiles":
            raise HandlerError(
                f"outputPackage=mbtiles 仅支持 operation=tile；{_SINGLE_OUTPUT_HINTS}"
            )
        if operation == "clip":
            if clip_raw is None:
                raise HandlerError(
                    "operation=clip 必须提供 clipGeoJsonPath（相对 dataDir 的 GeoJSON 裁剪面路径）"
                )
        elif clip_raw is not None:
            # 非 clip 操作忽略该参数（解析后由 handler 写入 warning）。
            pass
    return ImageryParams(
        operation=operation,
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        image_format=image_format,
        output_package=output_package,
        resampling=resampling,
        clip_geojson_path=clip_raw.strip() if isinstance(clip_raw, str) else None,
        black_value=black_value,
        black_tolerance=black_tolerance,
    )


# ----------------------------------------------------------------------
# 缩放规划（Web Mercator XYZ）
# ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ImageryZoomPlan:
    """影像 XYZ 瓦片缩放方案（受 ``max_terrain_tiles`` 总量约束）。"""

    min_zoom: int
    max_zoom: int
    tile_count: int
    tiles_per_zoom: dict[int, int]
    warnings: tuple[str, ...] = ()


def plan_imagery_zooms(
    bbox: tuple[float, float, float, float],
    *,
    min_zoom: int,
    max_zoom: int,
    max_tiles: int,
    tile_srid: int = 3857,
) -> ImageryZoomPlan:
    """规划实际生成的缩放级别：总瓦片数超过 ``max_tiles`` 时逐级降低 ``max_zoom``。

    ``tile_srid=3857`` 按 Web Mercator XYZ 网格计算，``tile_srid=4326`` 按 WGS84
    geodetic 网格计算（zoom 0 为 2 列×1 行，zoom z 为 2^(z+1) 列×2^z 行）。
    """

    if not isinstance(max_tiles, bool) and isinstance(max_tiles, int) and max_tiles >= 1:
        pass
    else:
        raise ValueError(f"max_tiles 必须是正整数: {max_tiles!r}")
    if min_zoom < 0 or max_zoom > MAX_ZOOM or min_zoom > max_zoom:
        raise ValueError(f"非法缩放范围: minZoom={min_zoom}, maxZoom={max_zoom}")
    if tile_srid not in TILE_SRIDS:
        raise ValueError(f"不支持的 tile_srid: {tile_srid!r}（仅支持 3857 或 4326）")
    counts: dict[int, int] = {
        zoom: _tile_range_for_srid(bbox, zoom, tile_srid).count
        for zoom in range(min_zoom, max_zoom + 1)
    }
    total = sum(counts.values())
    effective_max = max_zoom
    warnings: list[str] = []
    if total > max_tiles:
        original_total = total
        original_max = max_zoom
        while total > max_tiles and effective_max > min_zoom:
            del counts[effective_max]
            effective_max -= 1
            total = sum(counts.values())
        if total > max_tiles:
            raise HandlerError(
                f"影像瓦片总数 {total}（仅 minZoom={min_zoom} 一层）已超过上限 "
                f"max_terrain_tiles={max_tiles}，即使自动降低 maxZoom 仍无法满足；"
                "请缩小影像范围、提高 minZoom 或调整 MAX_TERRAIN_TILES"
            )
        warnings.append(
            f"瓦片总数 {original_total} 超过上限 max_terrain_tiles={max_tiles}，"
            f"已将 maxZoom 由 {original_max} 自动降低为 {effective_max}"
            f"（实际瓦片数 {total}）"
        )
    return ImageryZoomPlan(
        min_zoom=min_zoom,
        max_zoom=effective_max,
        tile_count=total,
        tiles_per_zoom=counts,
        warnings=tuple(warnings),
    )


def geodetic_tile_range_for_bbox(bbox: tuple[float, float, float, float], zoom: int) -> TileRange:
    """计算与 WGS84 ``bbox`` 相交的 EPSG:4326 geodetic XYZ 瓦片范围。

    与 ``gdal2tiles --profile=geodetic --xyz`` / Cesium ``GeographicTilingScheme`` 一致：
    zoom 0 为 2 列×1 行（每瓦片 180°×180°）；zoom z 时 x∈[0, 2^(z+1)-1]、
    y∈[0, 2^z-1]（y=0 在北），瓦片经纬跨度均为 ``180/2^z`` 度。
    """

    if isinstance(zoom, bool) or not isinstance(zoom, int) or zoom < 0 or zoom > MAX_ZOOM:
        raise ValueError(f"非法缩放级别: {zoom!r}")
    try:
        min_lon, min_lat, max_lon, max_lat = (float(value) for value in bbox)
    except (TypeError, ValueError) as exc:
        raise ValueError("bbox 必须是 4 个数值 [minLng, minLat, maxLng, maxLat]") from exc
    if not all(math.isfinite(value) for value in (min_lon, min_lat, max_lon, max_lat)):
        raise ValueError("bbox 含非有限数值，无法计算瓦片范围")
    if min_lon > max_lon or min_lat > max_lat:
        raise ValueError(f"bbox 最小值大于最大值: {bbox!r}")
    min_lon = max(-180.0, min(180.0, min_lon))
    max_lon = max(-180.0, min(180.0, max_lon))
    min_lat = max(-90.0, min(90.0, min_lat))
    max_lat = max(-90.0, min(90.0, max_lat))
    x_limit = 1 << (zoom + 1)
    y_limit = 1 << zoom
    span = 180.0 / float(y_limit)
    x_min = math.floor((min_lon + 180.0) / span + _BOUNDARY_EPS)
    x_max = math.ceil((max_lon + 180.0) / span - _BOUNDARY_EPS) - 1
    y_min = math.floor((90.0 - max_lat) / span + _BOUNDARY_EPS)
    y_max = math.ceil((90.0 - min_lat) / span - _BOUNDARY_EPS) - 1
    x_min = min(x_limit - 1, max(0, int(x_min)))
    x_max = min(x_limit - 1, max(x_min, int(x_max)))
    y_min = min(y_limit - 1, max(0, int(y_min)))
    y_max = min(y_limit - 1, max(y_min, int(y_max)))
    return TileRange(zoom=zoom, x_min=x_min, x_max=x_max, y_min=y_min, y_max=y_max)


def _tile_range_for_srid(
    bbox: tuple[float, float, float, float], zoom: int, tile_srid: int
) -> TileRange:
    """按切片坐标系选择 XYZ 瓦片范围计算（3857 Web Mercator / 4326 geodetic）。"""

    if tile_srid == 4326:
        return geodetic_tile_range_for_bbox(bbox, zoom)
    if tile_srid == 3857:
        return tile_range_for_bbox(bbox, zoom)
    raise ValueError(f"不支持的 tile_srid: {tile_srid!r}（仅支持 3857 或 4326）")


# ----------------------------------------------------------------------
# 裁剪 GeoJSON 校验
# ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ClipMaskInfo:
    """已规范化并写入 scratch 的裁剪面信息。"""

    path: Path
    feature_count: int
    geometry_types: tuple[str, ...]
    vertex_count: int


def _validate_position(value: Any, *, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        raise HandlerError(f"裁剪 GeoJSON 的{label}坐标必须是至少含 2 个数值的数组")
    x_value, y_value = value[0], value[1]
    if isinstance(x_value, bool) or isinstance(y_value, bool):
        raise HandlerError(f"裁剪 GeoJSON 的{label}坐标必须是数值")
    if not isinstance(x_value, (int, float)) or not isinstance(y_value, (int, float)):
        raise HandlerError(f"裁剪 GeoJSON 的{label}坐标必须是数值")
    x, y = float(x_value), float(y_value)
    if not (math.isfinite(x) and math.isfinite(y)):
        raise HandlerError(f"裁剪 GeoJSON 的{label}坐标含非有限数值")
    if not (-180.0 <= x <= 180.0 and -90.0 <= y <= 90.0):
        raise HandlerError(
            f"裁剪 GeoJSON 的{label}坐标超出 WGS84 经纬度范围 [-180,180]×[-90,90]: ({x}, {y})"
        )
    return [x, y]


def _validate_ring(value: Any, *, label: str) -> list[list[float]]:
    if not isinstance(value, (list, tuple)) or len(value) < 4:
        raise HandlerError(f"裁剪 GeoJSON 的{label}至少需要 4 个坐标点（首尾闭合）")
    points = [_validate_position(item, label=label) for item in value]
    if points[0] != points[-1]:
        points.append(list(points[0]))
    return points


def _validate_polygon(value: Any, *, label: str) -> list[list[list[float]]]:
    if not isinstance(value, (list, tuple)) or not value:
        raise HandlerError(f"裁剪 GeoJSON 的{label}坐标不能为空")
    return [_validate_ring(ring, label=f"{label}环") for ring in value]


def _validate_geometry(geometry: Any, *, index: int) -> tuple[str, Any, int]:
    if not isinstance(geometry, Mapping):
        raise HandlerError(f"裁剪 GeoJSON 第 {index} 个要素的 geometry 必须是对象")
    geometry_type = geometry.get("type")
    if geometry_type not in _FEATURE_TYPES:
        raise HandlerError(
            "裁剪 GeoJSON 仅支持 Polygon / MultiPolygon 几何，"
            f"第 {index} 个要素的几何类型为 {geometry_type!r}"
        )
    coordinates = geometry.get("coordinates")
    if geometry_type == "Polygon":
        rings = _validate_polygon(coordinates, label=f"第 {index} 个 Polygon 的")
        return ("Polygon", rings, sum(len(ring) for ring in rings))
    if not isinstance(coordinates, (list, tuple)) or not coordinates:
        raise HandlerError(f"裁剪 GeoJSON 第 {index} 个 MultiPolygon 的坐标不能为空")
    polygons = []
    vertex_count = 0
    for polygon_index, polygon in enumerate(coordinates, start=1):
        rings = _validate_polygon(
            polygon, label=f"第 {index} 个 MultiPolygon 第 {polygon_index} 个面"
        )
        polygons.append(rings)
        vertex_count += sum(len(ring) for ring in rings)
    return ("MultiPolygon", polygons, vertex_count)


def validate_clip_geojson(data: Any) -> tuple[list[dict[str, Any]], tuple[str, ...], int]:
    """校验裁剪 GeoJSON 并返回 ``(规范化 features, 几何类型, 顶点数)``。

    仅接受 Polygon / MultiPolygon（裸几何、Feature 或 FeatureCollection），坐标必须是
    WGS84 经度/纬度范围内的有限数值；Polygon 环太短会被拒绝，未闭合的环自动补闭合点。
    """

    if not isinstance(data, Mapping):
        raise HandlerError("裁剪 GeoJSON 顶层必须是 JSON 对象")
    root_type = data.get("type")
    raw_geometries: list[tuple[Any, int]] = []
    if root_type == "FeatureCollection":
        raw_features = data.get("features")
        if not isinstance(raw_features, (list, tuple)) or not raw_features:
            raise HandlerError("裁剪 GeoJSON 的 features 必须是非空数组")
        for feature_index, feature in enumerate(raw_features, start=1):
            if not isinstance(feature, Mapping) or feature.get("type") != "Feature":
                raise HandlerError(f"裁剪 GeoJSON 第 {feature_index} 个要素必须是 GeoJSON Feature")
            raw_geometries.append((feature.get("geometry"), feature_index))
    elif root_type == "Feature":
        raw_geometries.append((data.get("geometry"), 1))
    elif root_type in _FEATURE_TYPES:
        raw_geometries.append((data, 1))
    else:
        raise HandlerError(
            "裁剪 GeoJSON 仅支持 Polygon / MultiPolygon（GeoJSON 顶层类型可为 "
            f"FeatureCollection / Feature / Polygon / MultiPolygon），当前为 {root_type!r}"
        )

    features: list[dict[str, Any]] = []
    geometry_types: set[str] = set()
    vertex_count = 0
    for geometry, index in raw_geometries:
        geometry_type, coordinates, count = _validate_geometry(geometry, index=index)
        geometry_types.add(geometry_type)
        vertex_count += count
        features.append(
            {
                "type": "Feature",
                "properties": {},
                "geometry": {"type": geometry_type, "coordinates": coordinates},
            }
        )
    if not features:
        raise HandlerError("裁剪 GeoJSON 未包含任何 Polygon / MultiPolygon 要素")
    return features, tuple(sorted(geometry_types)), vertex_count


def _write_clip_mask(
    ctx: JobContext, tb: ToolboxJob, raw_path: str, work_dir: Path
) -> ClipMaskInfo:
    """校验 ``clipGeoJsonPath`` 并把规范化裁剪面写入 scratch。"""

    clip_path = safe_param_path(tb, raw_path, label="clipGeoJsonPath")
    if not clip_path.is_file():
        raise HandlerError("clipGeoJsonPath 必须指向 GeoJSON 文件")
    try:
        size = clip_path.stat().st_size
    except OSError as exc:
        raise HandlerError(f"无法读取裁剪 GeoJSON: {exc}") from exc
    if size <= 0:
        raise HandlerError("裁剪 GeoJSON 为空文件")
    if size > MAX_CLIP_GEOJSON_BYTES:
        raise HandlerError(
            f"裁剪 GeoJSON 过大（{size / (1024 * 1024):.1f} MB），"
            f"上限为 {MAX_CLIP_GEOJSON_BYTES // (1024 * 1024)} MB"
        )
    try:
        text = clip_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise HandlerError(f"无法以 UTF-8 读取裁剪 GeoJSON: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HandlerError(f"裁剪 GeoJSON 不是合法 JSON: {exc.msg}（第 {exc.lineno} 行）") from exc
    features, geometry_types, vertex_count = validate_clip_geojson(data)
    cutline_dir = work_dir / "cutline"
    cutline_dir.mkdir(parents=True, exist_ok=True)
    cutline_path = cutline_dir / "cutline.geojson"
    cutline_path.write_text(
        json.dumps(
            {"type": "FeatureCollection", "features": features},
            ensure_ascii=False,
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    _LOGGER.info(
        "toolbox.clip_mask_ready",
        jobId=tb.job_id,
        features=len(features),
        geometryTypes=list(geometry_types),
        vertices=vertex_count,
        bytes=size,
    )
    return ClipMaskInfo(
        path=cutline_path,
        feature_count=len(features),
        geometry_types=geometry_types,
        vertex_count=vertex_count,
    )


# ----------------------------------------------------------------------
# 影像格式转换辅助
# ----------------------------------------------------------------------


def _layer_name(tb: ToolboxJob) -> str:
    for candidate in (
        tb.task_name,
        tb.target_dataset.name if tb.target_dataset is not None else None,
        tb.source_dataset.name if tb.source_dataset is not None else None,
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return f"imagery-{tb.job_id}"


def _alpha_band_index(probe: RasterProbe) -> int | None:
    for index, interpretation in enumerate(probe.color_interpretations, start=1):
        if "alpha" in interpretation.lower():
            return index
    return None


def _render_band_selection(probe: RasterProbe) -> tuple[list[int], list[str]]:
    """为 XYZ 切片选择 8-bit RGB/RGBA 输出波段（必要时复制灰度波段）。"""

    count = probe.band_count
    alpha_band = _alpha_band_index(probe)
    if count == 1:
        return [1, 1, 1], ["输入为单波段影像，切片时已复制为 RGB 三波段（按 Byte 缩放/读取）"]
    if count == 2:
        if alpha_band == 2:
            return [1, 1, 1, 2], ["输入为灰度+Alpha 影像，切片时已扩展为 RGBA"]
        return [1, 1, 1], ["输入第 2 波段不是 Alpha，切片时已忽略并复制第 1 波段为 RGB"]
    if count == 3:
        return [1, 2, 3], []
    if count == 4 and alpha_band == 4:
        return [1, 2, 3, 4], []
    if alpha_band is not None and alpha_band > 3:
        return [1, 2, 3, alpha_band], [
            f"输入含 {count} 个波段，切片仅使用红/绿/蓝与 Alpha 波段（第 {alpha_band} 波段）"
        ]
    return [1, 2, 3], [f"输入含 {count} 个波段，切片仅使用前 3 个波段"]


def _image_band_selection(probe: RasterProbe) -> tuple[list[int], list[str]]:
    """为单图 PNG 转换选择波段（保留灰度/灰度+Alpha/RGB/RGBA 语义）。"""

    count = probe.band_count
    alpha_band = _alpha_band_index(probe)
    if count == 1:
        return [1], []
    if count == 2:
        if alpha_band == 2:
            return [1, 2], []
        return [1], ["输入第 2 波段不是 Alpha，单图输出仅使用第 1 波段"]
    if count == 3:
        return [1, 2, 3], []
    if count == 4:
        if alpha_band == 4:
            return [1, 2, 3, 4], []
        return [1, 2, 3], ["输入第 4 波段不是 Alpha，单图输出仅使用前 3 个波段"]
    if alpha_band is not None and alpha_band > 3:
        return [1, 2, 3, alpha_band], [
            f"输入含 {count} 个波段，单图输出仅使用红/绿/蓝与 Alpha 波段（第 {alpha_band} 波段）"
        ]
    return [1, 2, 3], [f"输入含 {count} 个波段，单图输出仅使用前 3 个波段"]


def _to_rgb_or_rgba(image: Image.Image) -> Image.Image:
    if image.mode in ("RGB", "RGBA"):
        return image.copy()
    if "A" in image.getbands():
        return image.convert("RGBA")
    return image.convert("RGB")


def _flatten_to_rgb(image: Image.Image) -> Image.Image:
    """去掉透明通道并合成到黑色背景（JPEG 不支持 Alpha）。"""

    if "A" in image.getbands():
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (0, 0, 0))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if image.mode in ("L", "RGB"):
        return image.copy()
    return image.convert("RGB")


def _pillow_convert_png(source_png: Path, target: Path, image_format: str) -> None:
    """把 PNG 转为 WEBP 或 JPG（经 Pillow；JPG 透明区域合成到黑色背景）。"""

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with Image.open(source_png) as image:
            if image_format == "webp":
                converted = _to_rgb_or_rgba(image)
                converted.save(target, format="WEBP", quality=90, method=4)
            elif image_format == "jpg":
                flattened = _flatten_to_rgb(image)
                flattened.save(target, format="JPEG", quality=90)
            else:
                raise HandlerError(f"不支持的 Pillow 转换目标格式: {image_format}")
    except HandlerError:
        raise
    except OSError as exc:
        raise HandlerError(f"使用 Pillow 转换 {image_format} 失败: {exc}") from exc
    if not target.is_file() or target.stat().st_size <= 0:
        raise HandlerError(f"Pillow 未生成有效的 {image_format} 文件: {target.name}")


def _translate_to_png(
    ctx: JobContext,
    source_tif: Path,
    target_png: Path,
    probe: RasterProbe,
    *,
    output_kind: str,
    warnings: list[str],
) -> None:
    """把地理栅格转为 8-bit PNG（非 Byte 输入自动按波段统计值缩放）。"""

    selection, notes = (
        _render_band_selection(probe) if output_kind == "tile" else _image_band_selection(probe)
    )
    warnings.extend(notes)
    command = ["gdal_translate", "-of", "PNG", "-ot", "Byte"]
    if probe.data_type != "Byte":
        command.append("-scale")
    for band in selection:
        command.extend(["-b", str(band)])
    command.extend([str(source_tif), str(target_png)])
    target_png.parent.mkdir(parents=True, exist_ok=True)
    ctx.run_gdal(command, extra_env=GDAL_ENV)
    if not target_png.is_file() or target_png.stat().st_size <= 0:
        raise HandlerError(f"gdal_translate 未生成有效 PNG: {target_png.name}")


def _prepare_tile_source(
    ctx: JobContext,
    source: Path,
    probe: RasterProbe,
    work_dir: Path,
    warnings: list[str],
) -> Path:
    """为切片准备 8-bit RGB/RGBA 源：已是规范 Byte RGB/RGBA 时直接用原文件。"""

    alpha_band = _alpha_band_index(probe)
    if probe.data_type == "Byte" and (
        (probe.band_count == 3)
        or (probe.band_count == 4 and alpha_band == 4)
        or (probe.band_count == 2 and alpha_band == 2)
    ):
        return source
    if probe.data_type == "Byte" and probe.band_count == 1:
        # 单波段 Byte：按灰度复制为 RGB；无需缩放。
        pass
    target = work_dir / "render_source.tif"
    command = ["gdal_translate", "-of", "GTiff", "-ot", "Byte"]
    if probe.data_type != "Byte":
        command.append("-scale")
    selection, notes = _render_band_selection(probe)
    warnings.extend(notes)
    for band in selection:
        command.extend(["-b", str(band)])
    command.extend(
        [
            "-co",
            "COMPRESS=DEFLATE",
            "-co",
            "TILED=YES",
            str(source),
            str(target),
        ]
    )
    ctx.run_gdal(command, extra_env=GDAL_ENV)
    if not target.is_file() or target.stat().st_size <= 0:
        raise HandlerError("生成 8-bit 切片渲染源失败（gdal_translate 输出为空）")
    return target


def _convert_geotiff_to_image(
    ctx: JobContext,
    source_tif: Path,
    target: Path,
    image_format: str,
    work_dir: Path,
    probe: RasterProbe,
    warnings: list[str],
) -> None:
    """把中间 GeoTIFF 转为 png/webp/jpg 单图。"""

    target.parent.mkdir(parents=True, exist_ok=True)
    if image_format == "png":
        _translate_to_png(ctx, source_tif, target, probe, output_kind="single", warnings=warnings)
        return
    scratch_png = work_dir / f"single_render.{image_format}.png"
    _translate_to_png(ctx, source_tif, scratch_png, probe, output_kind="single", warnings=warnings)
    _pillow_convert_png(scratch_png, target, image_format)
    scratch_png.unlink(missing_ok=True)


# ----------------------------------------------------------------------
# XYZ 瓦片生成
# ----------------------------------------------------------------------


def _tile_extent_mercator(zoom: int, tile_x: int, tile_y: int) -> tuple[float, float, float, float]:
    """返回 XYZ 瓦片对应的 EPSG:3857 范围 ``(minx, miny, maxx, maxy)``。"""

    span = WEB_MERCATOR_WORLD / float(1 << zoom)
    min_x = -WEB_MERCATOR_HALF_WORLD + tile_x * span
    max_x = min_x + span
    max_y = WEB_MERCATOR_HALF_WORLD - tile_y * span
    min_y = max_y - span
    return (min_x, min_y, max_x, max_y)


def _tile_extent_geodetic(zoom: int, tile_x: int, tile_y: int) -> tuple[float, float, float, float]:
    """返回 geodetic XYZ 瓦片对应的 EPSG:4326 范围 ``(minx, miny, maxx, maxy)``（度）。"""

    span = 180.0 / float(1 << zoom)
    min_x = -180.0 + tile_x * span
    max_x = min_x + span
    max_y = 90.0 - tile_y * span
    min_y = max_y - span
    return (min_x, min_y, max_x, max_y)


def _check_tile_srid(tile_srid: int) -> int:
    if tile_srid not in TILE_SRIDS:
        raise HandlerError(f"不支持的切片坐标系 tileSrid={tile_srid!r}，仅支持 3857 或 4326")
    return tile_srid


def _generate_tiles_gdalwarp(
    ctx: JobContext,
    *,
    source: Path,
    tile_root: Path,
    work_dir: Path,
    plan: ImageryZoomPlan,
    image_format: str,
    resampling: str,
    bbox: tuple[float, float, float, float],
    only_missing: bool = False,
    tile_srid: int = 3857,
) -> dict[int, int]:
    """逐瓦片 ``gdalwarp`` 回退（缺少 gdal2tiles 或补齐其遗漏瓦片时使用）。

    ``only_missing=True`` 时跳过磁盘上已存在的瓦片，用于补齐 gdal2tiles 在小范围
    数据/低缩放级别下未写出的瓦片。
    ``tile_srid=3857`` 输出 Web Mercator XYZ 瓦片（米），``tile_srid=4326`` 输出
    WGS84 geodetic XYZ 瓦片（度，zoom 0 为 2 列×1 行）。
    """

    tile_srid = _check_tile_srid(tile_srid)
    ext = _IMAGE_EXTENSIONS[image_format]
    gdal_res = gdal_resampling(resampling)
    target_srs = _TILE_TARGET_SRS[tile_srid]
    tmp_dir = work_dir / "warp_tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[int, int] = {}
    total = plan.tile_count
    processed = 0
    for zoom in range(plan.min_zoom, plan.max_zoom + 1):
        tile_range = _tile_range_for_srid(bbox, zoom, tile_srid)
        for tile_x, tile_y in tile_range.iter_tiles():
            ctx.check_cancelled()
            if tile_srid == 4326:
                min_x, min_y, max_x, max_y = _tile_extent_geodetic(zoom, tile_x, tile_y)
            else:
                min_x, min_y, max_x, max_y = _tile_extent_mercator(zoom, tile_x, tile_y)
            tmp_png = tmp_dir / f"{zoom}_{tile_x}_{tile_y}.png"
            command = [
                "gdalwarp",
                "-overwrite",
                "-t_srs",
                target_srs,
                "-te",
                f"{min_x:.12f}",
                f"{min_y:.12f}",
                f"{max_x:.12f}",
                f"{max_y:.12f}",
                "-ts",
                str(TILE_SIZE),
                str(TILE_SIZE),
                "-r",
                gdal_res,
                "-of",
                "PNG",
                "-ot",
                "Byte",
                "-dstalpha",
                str(source),
                str(tmp_png),
            ]
            ctx.run_gdal(command, extra_env=GDAL_ENV)
            if not tmp_png.is_file() or tmp_png.stat().st_size <= 0:
                raise HandlerError(f"gdalwarp 未生成有效瓦片 {zoom}/{tile_x}/{tile_y}")
            target = tile_root / str(zoom) / str(tile_x) / f"{tile_y}.{ext}"
            if only_missing and target.is_file() and target.stat().st_size > 0:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if image_format == "png":
                if target.exists():
                    target.unlink()
                shutil.move(str(tmp_png), str(target))
            else:
                _pillow_convert_png(tmp_png, target, image_format)
                tmp_png.unlink(missing_ok=True)
            counts[zoom] = counts.get(zoom, 0) + 1
            processed += 1
            if total > 0:
                ctx.report_progress(min(80, 22 + int(58 * processed / total)))
    return counts


def _generate_tiles_gdal2tiles(
    ctx: JobContext,
    *,
    tool: str,
    source: Path,
    tile_root: Path,
    work_dir: Path,
    plan: ImageryZoomPlan,
    image_format: str,
    resampling: str,
    allowed_tiles: set[tuple[int, int, int]],
    tile_srid: int = 3857,
) -> dict[int, int]:
    """调用 ``gdal2tiles`` 生成 XYZ PNG 瓦片，再按需经 Pillow 转为 webp/jpg。

    只接收规划范围内的瓦片（``allowed_tiles`` 为 ``(z, x, y)`` 集合），多余的瓦片会被
    忽略；遗漏的瓦片由调用方用 ``gdalwarp`` 补齐（gdal2tiles 对小于单个像元的数据范围
    在低缩放级别下可能不输出任何瓦片）。
    ``tile_srid=3857`` 使用 ``--profile=mercator``；``tile_srid=4326`` 使用
    ``--profile=geodetic``（x 上限为 ``2^(z+1)``、y 上限为 ``2^z``）。
    """

    tile_srid = _check_tile_srid(tile_srid)
    ext = _IMAGE_EXTENSIONS[image_format]
    gdal_res = gdal_resampling(resampling)
    profile = _TILE_PROFILES[tile_srid]
    raw_root = work_dir / "gdal2tiles_raw"
    if raw_root.exists():
        shutil.rmtree(raw_root)
    raw_root.mkdir(parents=True, exist_ok=True)
    command = [
        tool,
        "--xyz",
        f"--profile={profile}",
        f"--resampling={gdal_res}",
        f"--zoom={plan.min_zoom}-{plan.max_zoom}",
        f"--tilesize={TILE_SIZE}",
        "--tiledriver=PNG",
        "--webviewer=none",
        "--no-kml",
        "--quiet",
        "--processes=1",
        str(source),
        str(raw_root),
    ]
    ctx.report_progress(30)
    ctx.run_gdal(command, extra_env=GDAL_ENV)
    ctx.check_cancelled()
    counts: dict[int, int] = {}
    raw_files = [
        path
        for path in raw_root.rglob("*")
        if path.is_file() and not path.is_symlink() and path.suffix.lower() == ".png"
    ]
    raw_files.sort(key=lambda item: item.relative_to(raw_root).as_posix())
    for path in raw_files:
        relative = path.relative_to(raw_root).as_posix()
        parts = relative.split("/")
        if len(parts) != 3:
            continue
        zoom_text, x_text, y_text = parts
        if not (zoom_text.isdigit() and x_text.isdigit() and y_text[:-4].isdigit()):
            continue
        zoom = int(zoom_text)
        if zoom < plan.min_zoom or zoom > plan.max_zoom:
            continue
        tile_x = int(x_text)
        tile_y = int(y_text[:-4])
        x_limit = (1 << (zoom + 1)) if tile_srid == 4326 else (1 << zoom)
        y_limit = 1 << zoom
        if not (0 <= tile_x < x_limit and 0 <= tile_y < y_limit):
            continue
        if (zoom, tile_x, tile_y) not in allowed_tiles:
            continue
        ctx.check_cancelled()
        target = tile_root / str(zoom) / str(tile_x) / f"{tile_y}.{ext}"
        target.parent.mkdir(parents=True, exist_ok=True)
        if image_format == "png":
            if target.exists():
                target.unlink()
            shutil.copyfile(path, target)
        else:
            _pillow_convert_png(path, target, image_format)
        counts[zoom] = counts.get(zoom, 0) + 1
    return counts


# ----------------------------------------------------------------------
# 切片输入准备（多输入 VRT / 按颜色去边）
# ----------------------------------------------------------------------


def _inspect_tile_inputs(
    ctx: JobContext,
    files: Sequence[Path],
) -> list[RasterProbe]:
    """逐幅探测切片输入影像（允许缺 CRS / geoTransform，由后续步骤按参数校验）。"""

    probes: list[RasterProbe] = []
    for path in files:
        ctx.check_cancelled()
        probes.append(
            probe_raster(
                ctx,
                path,
                label="影像栅格",
                require_crs=False,
                require_bbox=False,
                require_geotransform=False,
            )
        )
    return probes


def _apply_source_srid_vrt(
    ctx: JobContext,
    source: Path,
    *,
    index: int,
    source_srid: int,
    work_dir: Path,
) -> Path:
    """用 ``gdal_translate -of VRT -a_srs`` 生成带坐标系的临时 VRT（不修改源文件）。"""

    vrt_path = work_dir / f"source_srid_{index}.vrt"
    if vrt_path.exists():
        vrt_path.unlink()
    command = [
        "gdal_translate",
        "-q",
        "-of",
        "VRT",
        "-a_srs",
        f"EPSG:{source_srid}",
        str(source),
        str(vrt_path),
    ]
    try:
        ctx.run_gdal(command, extra_env=GDAL_ENV)
    except (GdalCommandError, GdalNotFoundError) as exc:
        raise HandlerError(
            f"为输入影像 {source.name} 补齐坐标系（sourceSrid=EPSG:{source_srid}）失败: {exc}"
        ) from exc
    if not vrt_path.is_file() or vrt_path.stat().st_size <= 0:
        raise HandlerError(
            f"为输入影像 {source.name} 生成带坐标系的临时 VRT 失败（未写出有效文件）"
        )
    return vrt_path


def _prepare_tile_sources(
    ctx: JobContext,
    files: Sequence[Path],
    probes: Sequence[RasterProbe],
    *,
    source_srid: int | None,
    work_dir: Path,
    warnings: list[str],
) -> tuple[list[Path], bool]:
    """按需为缺 CRS/需覆盖 CRS 的输入生成临时 VRT，返回（输入路径列表, 是否覆盖）。"""

    prepared: list[Path] = []
    overridden = False
    for index, (path, info) in enumerate(zip(files, probes, strict=True)):
        missing_crs = not info.has_crs
        if missing_crs and source_srid is None:
            raise HandlerError(
                f"输入影像 {path.name} 缺少 CRS（坐标参考系）定义，无法切片；"
                "请通过 sourceSrid 手动指定原始坐标系（EPSG 编码，如 4547 或 EPSG:4547）"
            )
        if info.geo_transform is None:
            raise HandlerError(
                f"输入影像 {path.name} 缺少有效的地理变换参数"
                "（geoTransform，即无地理定位），无法确定地理坐标；"
                "即使指定 sourceSrid 也需先完成地理配准（如为 GeoTIFF 写入 GeoTransform）"
            )
        needs_override = source_srid is not None and info.has_crs and info.srid != source_srid
        if not missing_crs and not needs_override:
            prepared.append(path)
            continue
        assert source_srid is not None
        vrt_path = _apply_source_srid_vrt(
            ctx,
            path,
            index=index,
            source_srid=source_srid,
            work_dir=work_dir,
        )
        if missing_crs:
            warnings.append(
                f"输入影像 {path.name} 缺少 CRS，已按 sourceSrid=EPSG:{source_srid} 补齐坐标系"
            )
        else:
            detected = "未知 CRS" if info.srid is None else f"EPSG:{info.srid}"
            warnings.append(
                f"已按 sourceSrid=EPSG:{source_srid} 解释输入影像 {path.name} 的坐标系"
                f"（忽略其自带 CRS: {detected}）"
            )
        prepared.append(vrt_path)
        overridden = True
    return prepared, overridden


def _prepare_tile_input(ctx: JobContext, files: Sequence[Path], work_dir: Path) -> Path:
    """返回切片输入：单幅直接使用原文件；多幅先 ``gdalbuildvrt`` 合并为临时 VRT。

    VRT 仅合并而不重投影（保持输入顺序），后续 ``probe_raster`` 与切片均作用于合并后的
    VRT；合并失败或未生成有效文件时抛出中文 :class:`HandlerError`。
    """

    if len(files) == 1:
        return files[0]
    merged_vrt = work_dir / "merged.vrt"
    if merged_vrt.exists():
        merged_vrt.unlink()
    command = [
        "gdalbuildvrt",
        "-overwrite",
        str(merged_vrt),
        *[str(path) for path in files],
    ]
    try:
        ctx.run_gdal(command, extra_env=GDAL_ENV)
    except (GdalCommandError, GdalNotFoundError) as exc:
        raise HandlerError(f"多幅影像合并（gdalbuildvrt）失败，无法生成切片源: {exc}") from exc
    if not merged_vrt.is_file() or merged_vrt.stat().st_size <= 0:
        raise HandlerError("多幅影像合并（gdalbuildvrt）未生成有效的 VRT 文件")
    _LOGGER.info("toolbox_imagery.merged_vrt", sources=len(files), vrt=merged_vrt.name)
    return merged_vrt


def _parse_hex_color(value: str) -> tuple[int, int, int]:
    """把已校验的 ``#RRGGBB`` 颜色转换为 ``(r, g, b)``。"""

    text = value.lstrip("#")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def _ensure_nearblack_source(
    ctx: JobContext,
    tile_source: Path,
    *,
    source_probe: RasterProbe,
    work_dir: Path,
    warnings: list[str],
) -> Path:
    """确保 nearblack 输入为 8-bit 3/4 波段 RGB/RGBA 源。

    ``_prepare_tile_source`` 会让 Byte 的 2 波段灰度+Alpha 源原样通过；此时按
    ``_render_band_selection`` 规则用 ``gdal_translate`` 扩展为 RGBA 后再去边。
    """

    if tile_source == source_probe.path:
        render_probe = source_probe
    else:
        render_probe = probe_raster(ctx, tile_source, label="8-bit 切片渲染源")
    if render_probe.band_count in (3, 4):
        return tile_source
    selection, notes = _render_band_selection(render_probe)
    warnings.extend(notes)
    target = work_dir / "nodata_rgb_source.tif"
    if target.exists():
        target.unlink()
    command = ["gdal_translate", "-of", "GTiff", "-ot", "Byte"]
    for band in selection:
        command.extend(["-b", str(band)])
    command.extend(
        [
            "-colorinterp",
            "red,green,blue,alpha" if len(selection) == 4 else "red,green,blue",
            "-co",
            "COMPRESS=DEFLATE",
            "-co",
            "TILED=YES",
            str(tile_source),
            str(target),
        ]
    )
    ctx.run_gdal(command, extra_env=GDAL_ENV)
    if not target.is_file() or target.stat().st_size <= 0:
        raise HandlerError("生成去黑边所需 8-bit RGB/RGBA 源失败（gdal_translate 输出为空）")
    return target


def _apply_nodata_color(
    ctx: JobContext,
    tile_source: Path,
    *,
    source_probe: RasterProbe,
    params: ImageryParams,
    work_dir: Path,
    warnings: list[str],
) -> Path:
    """按 ``nodataColor``/``nodataTolerance`` 调用 nearblack 将边界连通目标色转为透明。"""

    nearblack_source = _ensure_nearblack_source(
        ctx,
        tile_source,
        source_probe=source_probe,
        work_dir=work_dir,
        warnings=warnings,
    )
    red, green, blue = _parse_hex_color(params.nodata_color)
    target = work_dir / "nodata_tile_source.tif"
    if target.exists():
        target.unlink()
    command = [
        "nearblack",
        "-of",
        "GTiff",
        "-nb",
        "0",
        "-near",
        str(params.nodata_tolerance),
        "-color",
        f"{red},{green},{blue}",
        "-setalpha",
        *translate_geotiff_options(),
        "-o",
        str(target),
        str(nearblack_source),
    ]
    ctx.run_gdal(command, extra_env=GDAL_ENV)
    if not target.is_file() or target.stat().st_size <= 0:
        raise HandlerError("按颜色去边（nearblack）未生成有效结果")
    return target


# ----------------------------------------------------------------------
# 算子
# ----------------------------------------------------------------------


class ToolboxImageryProcessHandler(JobHandler):
    """影像处理算子（``toolbox_imagery_process``，重型队列）。"""

    job_type = "toolbox_imagery_process"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """校验参数 → 物化输入 → 处理 → 打包 → ``finalize_toolbox_job``。"""

        raw_params = ctx.job.params_json
        if not isinstance(raw_params, Mapping):
            raise HandlerError("params_json 必须是 JSON 对象")
        params = parse_imagery_params(raw_params)
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(4)
        roots = expand_toolbox_inputs(ctx, tb)
        files = find_toolbox_files(roots, RASTER_SUFFIXES)
        if not files:
            raise HandlerError(
                "未在输入路径中找到影像栅格文件（支持 .tif/.tiff/.img/.jp2/.vrt）；"
                "请检查 inputPaths 是否包含栅格文件、目录或包含栅格的 ZIP"
            )
        if len(files) > MAX_INPUT_RASTERS:
            raise HandlerError(
                f"输入栅格数量 {len(files)} 超过上限 {MAX_INPUT_RASTERS}，请拆分任务后重试"
            )
        if params.operation != "mosaic" and len(files) != 1:
            raise HandlerError(
                f"operation={params.operation} 仅支持单个栅格输入，当前找到 {len(files)} 个；"
                "多输入镶嵌请使用 operation=mosaic"
            )
        warnings: list[str] = []
        if params.operation != "clip" and params.clip_geojson_path is not None:
            warnings.append("clipGeoJsonPath 仅在 operation=clip 时生效，当前操作已忽略该参数")
        if params.operation == "tile":
            return self._run_tile(ctx, tb, params, files, warnings)
        return self._run_single(ctx, tb, params, files, warnings)

    # ---- tile ----

    def _run_tile(
        self,
        ctx: JobContext,
        tb: ToolboxJob,
        params: ImageryParams,
        files: Sequence[Path],
        warnings: list[str],
    ) -> DatasetUpdate:
        tile_srid = _check_tile_srid(params.tile_srid)
        nodata_color = params.nodata_color
        nodata_tolerance = params.nodata_tolerance
        work_dir = ctx.scratch_dir / "imagery_tiles"
        if work_dir.exists():
            shutil.rmtree(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        ctx.check_cancelled()

        merged = len(files) > 1
        input_probes = _inspect_tile_inputs(ctx, files)
        source_crs_detected = all(item.has_crs for item in input_probes)
        prepared_files, source_srid_overridden = _prepare_tile_sources(
            ctx,
            files,
            input_probes,
            source_srid=params.source_srid,
            work_dir=work_dir,
            warnings=warnings,
        )
        source_path = _prepare_tile_input(ctx, prepared_files, work_dir)
        ctx.report_progress(8)
        probe = probe_raster(ctx, source_path, label="影像栅格")
        warnings.extend(probe.warnings)
        effective_source_srid = params.source_srid if source_srid_overridden else probe.srid
        bbox = probe.bbox
        assert bbox is not None  # probe_raster 已校验
        ctx.report_progress(12)

        plan = plan_imagery_zooms(
            bbox,
            min_zoom=params.min_zoom,
            max_zoom=params.max_zoom,
            max_tiles=int(ctx.settings.max_terrain_tiles),
            tile_srid=tile_srid,
        )
        warnings.extend(plan.warnings)
        for message in plan.warnings:
            _LOGGER.warning("toolbox_imagery.zoom_warning", jobId=tb.job_id, message=message)
        ctx.check_cancelled()

        tile_source = _prepare_tile_source(ctx, source_path, probe, work_dir, warnings)
        if nodata_color:
            tile_source = _apply_nodata_color(
                ctx,
                tile_source,
                source_probe=probe,
                params=params,
                work_dir=work_dir,
                warnings=warnings,
            )
            if params.image_format == "jpg":
                warnings.append("输出格式 jpg 不支持透明通道，去黑边产生的透明区域将按黑色合成")
        ctx.report_progress(20)

        image_format = params.image_format
        ext = _IMAGE_EXTENSIONS[image_format]
        tool = resolve_optional_tool(ctx, "gdal2tiles")
        if params.output_package == "directory":
            tile_root = tb.output_dir
        else:
            tile_root = work_dir / "tiles_out"
            if tile_root.exists():
                shutil.rmtree(tile_root)
            tile_root.mkdir(parents=True, exist_ok=True)

        planned_tiles: set[tuple[int, int, int]] = set()
        for zoom in range(plan.min_zoom, plan.max_zoom + 1):
            for tile_x, tile_y in _tile_range_for_srid(bbox, zoom, tile_srid).iter_tiles():
                planned_tiles.add((zoom, tile_x, tile_y))

        tiles_per_zoom: dict[int, int] = {}
        gdal2tiles_tiles = 0
        fallback_tiles = 0
        if tool is not None:
            try:
                generated = _generate_tiles_gdal2tiles(
                    ctx,
                    tool=tool,
                    source=tile_source,
                    tile_root=tile_root,
                    work_dir=work_dir,
                    plan=plan,
                    image_format=image_format,
                    resampling=params.resampling,
                    allowed_tiles=planned_tiles,
                    tile_srid=tile_srid,
                )
            except (GdalCommandError, GdalNotFoundError) as exc:
                warnings.append(f"gdal2tiles 执行失败，已回退为逐瓦片 gdalwarp 生成瓦片: {exc}")
                generated = {}
            gdal2tiles_tiles = sum(generated.values())
            for zoom, count in generated.items():
                tiles_per_zoom[zoom] = tiles_per_zoom.get(zoom, 0) + count
            missing_tiles = plan.tile_count - gdal2tiles_tiles
            if missing_tiles > 0:
                if gdal2tiles_tiles == 0:
                    warnings.append(
                        "gdal2tiles 未生成任何瓦片"
                        "（小范围数据在低缩放级别下可能小于单个瓦片像元），"
                        f"已改用逐瓦片 gdalwarp 生成全部 {missing_tiles} 张瓦片"
                    )
                else:
                    warnings.append(
                        f"gdal2tiles 仅生成 {gdal2tiles_tiles} 张瓦片"
                        "（小范围数据或低缩放级别下数据不足一个瓦片像元时会被跳过），"
                        f"已用 gdalwarp 补齐其余 {missing_tiles} 张瓦片"
                    )
                filled = _generate_tiles_gdalwarp(
                    ctx,
                    source=tile_source,
                    tile_root=tile_root,
                    work_dir=work_dir,
                    plan=plan,
                    image_format=image_format,
                    resampling=params.resampling,
                    bbox=bbox,
                    only_missing=True,
                    tile_srid=tile_srid,
                )
                fallback_tiles = sum(filled.values())
                for zoom, count in filled.items():
                    tiles_per_zoom[zoom] = tiles_per_zoom.get(zoom, 0) + count
        else:
            tiles_per_zoom = _generate_tiles_gdalwarp(
                ctx,
                source=tile_source,
                tile_root=tile_root,
                work_dir=work_dir,
                plan=plan,
                image_format=image_format,
                resampling=params.resampling,
                bbox=bbox,
                tile_srid=tile_srid,
            )
            fallback_tiles = sum(tiles_per_zoom.values())
        if gdal2tiles_tiles > 0 and fallback_tiles > 0:
            engine = "gdal2tiles+gdalwarp"
        elif gdal2tiles_tiles > 0:
            engine = "gdal2tiles"
        else:
            engine = "gdalwarp"
        ctx.check_cancelled()
        tiles_per_zoom = {
            zoom: count for zoom, count in sorted(tiles_per_zoom.items()) if count > 0
        }
        tile_count = sum(tiles_per_zoom.values())
        if tile_count <= 0:
            raise HandlerError("影像切片未生成任何瓦片；请检查输入影像范围与 zoom 参数")
        max_tiles = int(ctx.settings.max_terrain_tiles)
        if tile_count > max_tiles:
            raise HandlerError(
                f"实际生成瓦片数 {tile_count} 超过上限 max_terrain_tiles={max_tiles}，"
                "请降低 maxZoom、提高 minZoom 或缩小影像范围"
            )
        if tile_count != plan.tile_count:
            warnings.append(
                f"实际生成瓦片数 {tile_count} 与规划值 {plan.tile_count} 不一致，已按实际产物统计"
            )
        ctx.report_progress(82)

        actual_min_zoom = min(tiles_per_zoom)
        actual_max_zoom = max(tiles_per_zoom)
        name = _layer_name(tb)
        center_lng = (bbox[0] + bbox[2]) / 2.0
        center_lat = (bbox[1] + bbox[3]) / 2.0
        tile_template = f"{{z}}/{{x}}/{{y}}.{ext}"

        summary: dict[str, Any] = {
            "operation": "tile",
            "inputCount": len(files),
            "merged": merged,
            "format": image_format,
            "outputFormat": ext,
            "outputPackage": params.output_package,
            "resampling": params.resampling,
            "minZoom": actual_min_zoom,
            "maxZoom": actual_max_zoom,
            "requestedMinZoom": params.min_zoom,
            "requestedMaxZoom": params.max_zoom,
            "tileCount": tile_count,
            "tilesPerZoom": {str(zoom): count for zoom, count in tiles_per_zoom.items()},
            "tileSize": TILE_SIZE,
            "tileScheme": "xyz",
            "tileSrid": tile_srid,
            "projection": f"EPSG:{tile_srid}",
            "tileUrlTemplate": tile_template,
            "engine": engine,
            "usedGdal2tiles": gdal2tiles_tiles > 0,
            "gdal2tilesAvailable": tool is not None,
            "gdal2tilesTileCount": gdal2tiles_tiles,
            "fallbackTileCount": fallback_tiles,
            "sourceSrid": effective_source_srid,
            "sourceCrsDetected": source_crs_detected,
            "sourceSridOverridden": source_srid_overridden,
            "srid": tile_srid,
            "bbox": [float(value) for value in bbox],
            "nodataColor": nodata_color,
            "nodataTolerance": nodata_tolerance,
            "nodataApplied": bool(nodata_color),
            "georeferenced": True,
        }

        if params.output_package == "directory":
            # 目录瓦片输出根目录只允许 {z}/{x}/{y}.{ext}，不写任何额外元数据文件；
            # 瓦片元信息全部进入 summary / task-meta.json（control plane 的影像瓦片检查要求）。
            primary: str | None = None
        elif params.output_package == "zip":
            zip_path = tb.output_dir / "tiles.zip"
            file_count, member_bytes = write_directory_zip(tile_root, zip_path)
            primary = "tiles.zip"
            summary["zipMemberCount"] = file_count
            summary["zipMemberBytes"] = member_bytes
        elif params.output_package == "mbtiles":
            metadata_rows = {
                "name": name,
                "format": image_format,
                "bounds": ",".join(f"{float(value):.10f}" for value in bbox),
                "center": f"{center_lng:.10f},{center_lat:.10f},{actual_min_zoom}",
                "minzoom": str(actual_min_zoom),
                "maxzoom": str(actual_max_zoom),
                "type": "baselayer",
                "version": "1.0.0",
                "description": (
                    f"XYZ imagery tiles ({image_format}, EPSG:{tile_srid}) generated by "
                    f"gis-processor {tb.tool_type}; stored as TMS rows per MBTiles spec."
                ),
                "generator": tb.tool_type,
                "tileSize": str(TILE_SIZE),
                "scheme": "tms",
                "tileFormat": image_format,
                "tileSrid": str(tile_srid),
                "srid": str(tile_srid),
                "tileCount": str(tile_count),
                "tilesPerZoom": json.dumps(
                    {str(zoom): count for zoom, count in tiles_per_zoom.items()}
                ),
                "resampling": params.resampling,
                "engine": engine,
                "sourceSrid": "" if effective_source_srid is None else str(effective_source_srid),
                "sourceCrsDetected": "true" if source_crs_detected else "false",
                "sourceSridOverridden": "true" if source_srid_overridden else "false",
            }
            stats = write_mbtiles_from_tiles(
                tile_root,
                tb.output_dir / "tiles.mbtiles",
                metadata=metadata_rows,
                tile_extension=ext,
                source_scheme="xyz",
                tile_grid="geographic" if tile_srid == 4326 else "square",
            )
            if stats.tile_count != tile_count:
                raise HandlerError(
                    f"MBTiles 写入瓦片数 {stats.tile_count} 与生成瓦片数 {tile_count} 不一致"
                )
            primary = "tiles.mbtiles"
            summary["mbtilesBytes"] = stats.total_bytes
            summary["mbtilesTileBytes"] = stats.tile_bytes
            warnings.append(
                "MBTiles 为单文件打包格式，Cesium 等客户端不能按 URL 模板直接读取；"
                "请解包或通过支持 MBTiles 的服务发布（tiles 表行号已按 TMS 存储）"
            )
        else:  # pragma: no cover - parse_imagery_params 已拒绝
            raise HandlerError(f"不支持的 outputPackage={params.output_package!r}")

        summary["primaryFile"] = primary
        summary["georeferenced"] = True
        ctx.report_progress(84)
        _LOGGER.info(
            "toolbox_imagery.tile_completed",
            jobId=tb.job_id,
            format=image_format,
            package=params.output_package,
            engine=engine,
            tileCount=tile_count,
            minZoom=actual_min_zoom,
            maxZoom=actual_max_zoom,
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bbox,
            srid=tile_srid,
            warnings=list(dict.fromkeys(warnings)),
            primary_file=primary,
            result_extra={"tileSrid": tile_srid},
        )

    # ---- mosaic / clip / nodata_clean ----

    def _run_single(
        self,
        ctx: JobContext,
        tb: ToolboxJob,
        params: ImageryParams,
        files: Sequence[Path],
        warnings: list[str],
    ) -> DatasetUpdate:
        operation = params.operation
        probe = probe_raster(ctx, files[0], label="影像栅格")
        warnings.extend(probe.warnings)
        ctx.report_progress(12)

        work_dir = ctx.scratch_dir / "imagery_single"
        if work_dir.exists():
            shutil.rmtree(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        work_tif = work_dir / f"{operation}.tif"
        summary_extra: dict[str, Any] = {}

        if operation == "mosaic":
            final_probe = build_mosaic(
                ctx,
                files,
                work_tif,
                resampling=params.resampling,
                label="影像栅格",
                warnings=warnings,
            )
            summary_extra["mosaicSourceCount"] = len(files)
            if len(files) > 1:
                summary_extra["mosaicked"] = True
            ctx.report_progress(35)
        elif operation == "clip":
            clip_raw = params.clip_geojson_path
            if clip_raw is None:  # pragma: no cover - parse_imagery_params 已校验
                raise HandlerError("operation=clip 必须提供 clipGeoJsonPath")
            clip_info = _write_clip_mask(ctx, tb, clip_raw, work_dir)
            ctx.report_progress(25)
            ctx.check_cancelled()
            command = [
                "gdalwarp",
                "-overwrite",
                "-cutline",
                str(clip_info.path),
                "-crop_to_cutline",
                "-r",
                gdal_resampling(params.resampling),
                "-of",
                "GTiff",
                "-dstalpha",
                *translate_geotiff_options(),
                str(files[0]),
                str(work_tif),
            ]
            ctx.run_gdal(command, extra_env=GDAL_ENV)
            if not work_tif.is_file() or work_tif.stat().st_size <= 0:
                raise HandlerError(
                    "裁剪结果为空：裁剪 GeoJSON 可能与输入栅格没有交集，或裁剪面无效"
                )
            final_probe = probe_raster(ctx, work_tif, label="裁剪结果栅格")
            summary_extra.update(
                {
                    "clipGeoJsonPath": clip_raw,
                    "clipFeatureCount": clip_info.feature_count,
                    "clipGeometryTypes": list(clip_info.geometry_types),
                    "clipVertexCount": clip_info.vertex_count,
                }
            )
            warnings.append("裁剪结果通过 Alpha 通道标记裁剪面外部区域（不透明区域位于多边形内）")
            ctx.report_progress(60)
        elif operation == "nodata_clean":
            if probe.data_type != "Byte" or probe.band_count not in (3, 4):
                raise HandlerError(
                    "operation=nodata_clean 仅支持 8-bit RGB/RGBA 影像"
                    "（Byte 类型、3 或 4 个波段），"
                    f"当前为 {probe.data_type} 类型、{probe.band_count} 个波段；"
                    "其他类型请先转换为 8-bit RGB 影像"
                )
            black_value = params.black_value
            tolerance = params.black_tolerance
            clean_tif = work_dir / "clean.tif"
            ctx.report_progress(22)
            ctx.run_gdal(
                [
                    "nearblack",
                    "-of",
                    "GTiff",
                    "-setalpha",
                    "-nb",
                    "0",
                    "-near",
                    str(tolerance),
                    "-color",
                    f"{black_value},{black_value},{black_value}",
                    *translate_geotiff_options(),
                    "-o",
                    str(clean_tif),
                    str(files[0]),
                ],
                extra_env=GDAL_ENV,
            )
            if not clean_tif.is_file() or clean_tif.stat().st_size <= 0:
                raise HandlerError("去黑边处理（nearblack）未生成有效结果")
            final_probe = probe_raster(ctx, clean_tif, label="去黑边结果栅格")
            preview_png = work_dir / "clean_preview.png"
            ctx.run_gdal(
                [
                    "gdal_translate",
                    "-of",
                    "PNG",
                    "-ot",
                    "Byte",
                    str(clean_tif),
                    str(preview_png),
                ],
                extra_env=GDAL_ENV,
            )
            try:
                with Image.open(preview_png) as preview:
                    rgba = preview.convert("RGBA")
                    total_pixels = rgba.width * rgba.height
                    transparent_pixels = rgba.getchannel("A").histogram()[0]
            except OSError as exc:
                raise HandlerError(f"无法统计去黑边结果: {exc}") from exc
            existing_transparent = 0
            if probe.has_alpha:
                source_png = work_dir / "clean_source.png"
                ctx.run_gdal(
                    [
                        "gdal_translate",
                        "-of",
                        "PNG",
                        "-ot",
                        "Byte",
                        str(files[0]),
                        str(source_png),
                    ],
                    extra_env=GDAL_ENV,
                )
                try:
                    with Image.open(source_png) as source_image:
                        existing_transparent = (
                            source_image.convert("RGBA").getchannel("A").histogram()[0]
                        )
                except OSError as exc:
                    raise HandlerError(f"无法统计输入影像的透明像素: {exc}") from exc
            cleaned_pixels = max(0, transparent_pixels - existing_transparent)
            if cleaned_pixels <= 0:
                warnings.append(
                    f"未检测到与边界连通的黑色像素（blackValue={black_value}，"
                    f"blackTolerance={tolerance}），未新增透明像素"
                )
            summary_extra.update(
                {
                    "blackValue": black_value,
                    "blackTolerance": tolerance,
                    "alphaBand": True,
                    "alphaBandAdded": not probe.has_alpha,
                    "cleanedPixels": cleaned_pixels,
                    "transparentPixels": transparent_pixels,
                    "existingTransparentPixels": existing_transparent,
                    "totalPixels": total_pixels,
                    "cleanedRatio": round(cleaned_pixels / max(1, total_pixels), 6),
                    "cleanedSource": str(files[0].name),
                    "cleanedAlgorithm": "nearblack-setalpha-border-connected",
                }
            )
            warnings.append(
                "去黑边仅清理与影像边界连通的黑色像素（nearblack -setalpha -nb 0），"
                "内部黑色区域保持不变；输出新增 Alpha 通道（透明像素 Alpha=0）"
            )
            ctx.report_progress(60)
        else:  # pragma: no cover - parse_imagery_params 已限定
            raise HandlerError(f"不支持的 operation={operation!r}")

        if final_probe.bbox is None:  # pragma: no cover - probe_raster 已校验
            raise HandlerError("处理结果缺少有效的 WGS84 范围")
        bbox = final_probe.bbox
        srid = final_probe.srid if final_probe.srid is not None else probe.srid
        ext = _IMAGE_EXTENSIONS[params.image_format]
        file_name = f"{operation}.{ext}"

        if params.output_package == "zip":
            package_dir = work_dir / "package"
            if package_dir.exists():
                shutil.rmtree(package_dir)
            package_dir.mkdir(parents=True, exist_ok=True)
            target = package_dir / file_name
        else:
            target = tb.output_dir / file_name
        target.parent.mkdir(parents=True, exist_ok=True)

        ctx.check_cancelled()
        ctx.report_progress(65)
        if operation == "nodata_clean":
            assert "preview_png" in locals() and "clean_tif" in locals()
            if params.image_format == "geotiff":
                shutil.copyfile(clean_tif, target)
            elif params.image_format == "png":
                shutil.copyfile(preview_png, target)
            else:
                _pillow_convert_png(preview_png, target, params.image_format)
        elif params.image_format == "geotiff":
            shutil.copyfile(work_tif, target)
        else:
            _convert_geotiff_to_image(
                ctx,
                work_tif,
                target,
                params.image_format,
                work_dir,
                final_probe,
                warnings,
            )
        if not target.is_file() or target.stat().st_size <= 0:
            raise HandlerError(f"未能生成有效的输出文件 {target.name}")
        ctx.report_progress(75)

        if params.image_format != "geotiff":
            warnings.append(
                f"单图输出 format={params.image_format} 仅保留像素内容、不内嵌 CRS/地理参考；"
                "如需带地理参考的结果请使用 format=geotiff"
            )
        if params.image_format == "jpg" and (
            final_probe.has_alpha or operation in ("clip", "nodata_clean")
        ):
            warnings.append("JPG 不支持透明通道，透明区域已按黑色背景合成")

        primary = file_name
        file_count = 1
        if params.output_package == "zip":
            zip_name = f"{operation}.zip"
            zip_path = tb.output_dir / zip_name
            write_directory_zip(package_dir, zip_path)
            primary = zip_name
            summary_extra["zipMemberCount"] = 1
        elif params.output_package not in ("directory", "file"):  # pragma: no cover
            raise HandlerError(f"不支持的 outputPackage={params.output_package!r}")

        summary: dict[str, Any] = {
            "operation": operation,
            "inputCount": len(files),
            "format": params.image_format,
            "outputFormat": ext,
            "outputPackage": params.output_package,
            "resampling": params.resampling,
            "fileCount": file_count,
            "srid": srid,
            "bbox": [float(value) for value in bbox],
            "width": final_probe.width,
            "height": final_probe.height,
            "bandCount": final_probe.band_count,
            "dataType": final_probe.data_type,
            "georeferenced": params.image_format == "geotiff",
            "primaryFile": primary,
            "sourceSrid": probe.srid,
            **summary_extra,
        }
        if operation == "mosaic":
            summary["inputCount"] = len(files)

        ctx.report_progress(84)
        _LOGGER.info(
            "toolbox_imagery.single_completed",
            jobId=tb.job_id,
            operation=operation,
            format=params.image_format,
            package=params.output_package,
            primary=primary,
            inputCount=len(files),
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bbox,
            srid=srid,
            warnings=list(dict.fromkeys(warnings)),
            primary_file=primary,
        )


__all__ = [
    "DEFAULT_MAX_ZOOM",
    "DEFAULT_MIN_ZOOM",
    "FORMATS",
    "OPERATIONS",
    "PACKAGES",
    "RASTER_SUFFIXES",
    "RESAMPLINGS",
    "TILE_SRIDS",
    "ClipMaskInfo",
    "ImageryParams",
    "ImageryZoomPlan",
    "ToolboxImageryProcessHandler",
    "geodetic_tile_range_for_bbox",
    "parse_imagery_params",
    "plan_imagery_zooms",
    "validate_clip_geojson",
]
