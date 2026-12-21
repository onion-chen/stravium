"""Terrain-RGB 瓦片的纯标准库工具：XYZ 瓦片范围、重采样、PNG 编码与 ``layer.json`` 构造。

本模块不依赖 Pillow、numpy、gdal2tiles 或 GDAL Python 绑定，仅使用
``math`` / ``struct`` / ``zlib`` / ``array`` 等标准库，供 ``build_terrain`` 算子与
单元测试复用。所有瓦片均为 256×256 的 8-bit RGB PNG（XYZ 方案，``y`` 向北为 0）。

Terrain-RGB 编码（Mapbox Terrain-RGB 约定）::

    elevation = -10000 + ((R * 256 * 256 + G * 256 + B) * 0.1)

其中高程单位为米，量化步长 0.1 m；可表示范围约为 ``[-10000, 1667721.5]`` 米。
NoData / 越界像元统一编码为 ``RGB(0, 0, 0)``（解码为 -10000 m），属于约定内的
“无数据”标记。
"""

from __future__ import annotations

import math
import struct
import sys
import zlib
from array import array
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError
from gis_processor.handlers.gdal_utils import BBox

TILE_SIZE = 256
"""瓦片边长（像素）。"""

WEB_MERCATOR_HALF_WORLD = 20037508.342789244
"""Web Mercator（EPSG:3857）半周长（米）。"""

WEB_MERCATOR_WORLD = WEB_MERCATOR_HALF_WORLD * 2.0
"""Web Mercator（EPSG:3857）全周长（米）。"""

MAX_MERCATOR_LAT = 85.0511287798066
"""Web Mercator 可表示的最大纬度（度）。"""

TERRAIN_RGB_BASE = -10000.0
"""Terrain-RGB 编码基准高程（米）。"""

TERRAIN_RGB_INTERVAL = 0.1
"""Terrain-RGB 编码量化步长（米）。"""

TERRAIN_RGB_MAX_VALUE = (1 << 24) - 1
"""Terrain-RGB 24 位无符号整数的最大值。"""

MAX_TERRAIN_RGB_ELEVATION = TERRAIN_RGB_BASE + TERRAIN_RGB_MAX_VALUE * TERRAIN_RGB_INTERVAL
"""Terrain-RGB 可表示的最大高程（约 1667721.5 米）。"""

DEFAULT_TILE_NODATA = -32768.0
"""重采样栅格中表示 NoData / 越界的哨兵值（Float32 可精确表示）。"""

TERRAIN_RGB_FORMULA = "elevation = -10000 + ((R * 256 * 256 + G * 256 + B) * 0.1)"
"""解码公式（写入 ``layer.json`` 与 ``meta_json``）。"""

_EQUATORIAL_METERS_PER_PIXEL = WEB_MERCATOR_WORLD / TILE_SIZE
_BOUNDARY_EPS = 1e-9
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_POSITIVE_INFINITY = math.inf
_NEGATIVE_INFINITY = -math.inf


# ----------------------------------------------------------------------
# XYZ 瓦片范围与网格
# ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TileRange:
    """某一缩放级别下与 WGS84 bbox 相交的 XYZ 瓦片闭区间（含边界）。"""

    zoom: int
    x_min: int
    x_max: int
    y_min: int
    y_max: int

    @property
    def columns(self) -> int:
        """x 方向瓦片数。"""

        return self.x_max - self.x_min + 1

    @property
    def rows(self) -> int:
        """y 方向瓦片数。"""

        return self.y_max - self.y_min + 1

    @property
    def count(self) -> int:
        """瓦片总数。"""

        return self.columns * self.rows

    def iter_tiles(self) -> Iterator[tuple[int, int]]:
        """按 ``y`` 外层、``x`` 内层的稳定顺序产出 ``(x, y)``。"""

        for tile_y in range(self.y_min, self.y_max + 1):
            for tile_x in range(self.x_min, self.x_max + 1):
                yield (tile_x, tile_y)


def _tile_count(zoom: int) -> int:
    if isinstance(zoom, bool) or not isinstance(zoom, int) or zoom < 0 or zoom > 30:
        raise ValueError(f"非法缩放级别: {zoom!r}")
    return 1 << zoom


def lon_to_tile_x(lon: float, zoom: int) -> float:
    """经度（度）转 XYZ 瓦片 x 的连续值（未取整）。"""

    return (float(lon) + 180.0) / 360.0 * _tile_count(zoom)


def lat_to_tile_y(lat: float, zoom: int) -> float:
    """纬度（度）转 XYZ 瓦片 y 的连续值（未取整；``y`` 向北为 0，向南递增）。"""

    clamped = max(-MAX_MERCATOR_LAT, min(MAX_MERCATOR_LAT, float(lat)))
    latitude_rad = math.radians(clamped)
    mercator = math.asinh(math.tan(latitude_rad))
    return (1.0 - mercator / math.pi) / 2.0 * _tile_count(zoom)


def tile_range_for_bbox(bbox: BBox, zoom: int) -> TileRange:
    """计算与 WGS84 ``bbox=[minLng, minLat, maxLng, maxLat]`` 相交的 XYZ 瓦片范围。

    经纬度先钳制到 Web Mercator 可表示范围；恰好落在瓦片边界上的 bbox 不会多算
    相邻瓦片（例如 ``maxLon=180`` 只包含最东侧瓦片）。
    """

    n = _tile_count(zoom)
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
    min_lat = max(-MAX_MERCATOR_LAT, min(MAX_MERCATOR_LAT, min_lat))
    max_lat = max(-MAX_MERCATOR_LAT, min(MAX_MERCATOR_LAT, max_lat))

    x_min = math.floor(lon_to_tile_x(min_lon, zoom) + _BOUNDARY_EPS)
    x_max = math.ceil(lon_to_tile_x(max_lon, zoom) - _BOUNDARY_EPS) - 1
    y_min = math.floor(lat_to_tile_y(max_lat, zoom) + _BOUNDARY_EPS)
    y_max = math.ceil(lat_to_tile_y(min_lat, zoom) - _BOUNDARY_EPS) - 1

    x_min = min(n - 1, max(0, int(x_min)))
    x_max = min(n - 1, max(x_min, int(x_max)))
    y_min = min(n - 1, max(0, int(y_min)))
    y_max = min(n - 1, max(y_min, int(y_max)))
    return TileRange(zoom=zoom, x_min=x_min, x_max=x_max, y_min=y_min, y_max=y_max)


def tile_grid_extent(tile_range: TileRange) -> tuple[float, float, float, float]:
    """返回瓦片范围对应的 EPSG:3857 矩形 ``(minx, miny, maxx, maxy)``（米）。"""

    span = WEB_MERCATOR_WORLD / _tile_count(tile_range.zoom)
    minx = -WEB_MERCATOR_HALF_WORLD + tile_range.x_min * span
    maxx = -WEB_MERCATOR_HALF_WORLD + (tile_range.x_max + 1) * span
    maxy = WEB_MERCATOR_HALF_WORLD - tile_range.y_min * span
    miny = WEB_MERCATOR_HALF_WORLD - (tile_range.y_max + 1) * span
    return (minx, miny, maxx, maxy)


def maxzoom_ground_resolution(zoom: int) -> float:
    """赤道处 Web Mercator 每像素地面分辨率（米/像素）。"""

    return _EQUATORIAL_METERS_PER_PIXEL / _tile_count(zoom)


def _mercator_xy(lon: float, lat: float) -> tuple[float, float]:
    """WGS84 经纬度转 Web Mercator 平面坐标（米）；纬度钳制到可表示范围。"""

    clamped_lon = max(-180.0, min(180.0, float(lon)))
    clamped_lat = max(-MAX_MERCATOR_LAT, min(MAX_MERCATOR_LAT, float(lat)))
    x = clamped_lon * WEB_MERCATOR_HALF_WORLD / 180.0
    y = 6378137.0 * math.log(math.tan(math.pi / 4.0 + math.radians(clamped_lat) / 2.0))
    return (x, y)


def fitting_zoom_for_bbox(
    bbox: BBox,
    *,
    min_pixels: float = 32.0,
    max_zoom: int = 22,
) -> int:
    """返回使 bbox 在 Web Mercator 下短边至少覆盖 ``min_pixels`` 像素的最小缩放级别。

    该值用于选择内部重采样栅格的工作层级：当用户请求的 ``maxZoom`` 很低（或 DEM
    范围很小）导致 bbox 在 ``maxZoom`` 网格上不足一个像素时，仍能在足够精细的层级
    上完成重采样，避免 ``gdalwarp`` 因没有输出像元中心落入 DEM 而得到全 NoData；
    随后各缩放级别的瓦片都从该工作栅格采样。
    """

    try:
        min_lon, min_lat, max_lon, max_lat = (float(value) for value in bbox)
    except (TypeError, ValueError) as exc:
        raise ValueError("bbox 必须是 4 个数值 [minLng, minLat, maxLng, maxLat]") from exc
    if not all(math.isfinite(value) for value in (min_lon, min_lat, max_lon, max_lat)):
        raise ValueError("bbox 含非有限数值")
    if min_lon > max_lon or min_lat > max_lat:
        raise ValueError(f"bbox 最小值大于最大值: {bbox!r}")
    if isinstance(min_pixels, bool) or not isinstance(min_pixels, (int, float)) or min_pixels <= 0:
        raise ValueError(f"min_pixels 必须是正数: {min_pixels!r}")
    if isinstance(max_zoom, bool) or not isinstance(max_zoom, int) or max_zoom < 0 or max_zoom > 30:
        raise ValueError(f"非法 max_zoom: {max_zoom!r}")
    x0, _ = _mercator_xy(min_lon, min_lat)
    x1, _ = _mercator_xy(max_lon, max_lat)
    _, y0 = _mercator_xy(min_lon, min_lat)
    _, y1 = _mercator_xy(max_lon, max_lat)
    span_x = abs(x1 - x0)
    span_y = abs(y1 - y0)
    for zoom in range(0, max_zoom + 1):
        pixel_size = WEB_MERCATOR_WORLD / (_tile_count(zoom) * TILE_SIZE)
        if span_x / pixel_size >= min_pixels and span_y / pixel_size >= min_pixels:
            return zoom
    return max_zoom


@dataclass(frozen=True, slots=True)
class ZoomPlan:
    """经过系统上限钳制与瓦片总数约束后的最终缩放级别方案。"""

    min_zoom: int
    max_zoom: int
    tile_count: int
    tiles_per_zoom: dict[int, int]
    warnings: tuple[str, ...] = ()


def plan_zoom_levels(
    bbox: BBox,
    *,
    min_zoom: int,
    max_zoom: int,
    zoom_limit: int,
    max_tiles: int,
) -> ZoomPlan:
    """规划实际使用的缩放级别并计算总瓦片数。

    - ``max_zoom`` 超过 ``zoom_limit``（``max_terrain_zoom``）时钳制并记录 warning；
    - 各缩放级别覆盖 bbox 的瓦片数之和超过 ``max_tiles``（``max_terrain_tiles``）时，
      逐级降低 ``max_zoom`` 直到满足，并记录 warning；
    - 钳制后 ``max_zoom < min_zoom``，或降到 ``min_zoom`` 仍超出上限时抛出
      :class:`HandlerError`。
    """

    for label, value in (("min_zoom", min_zoom), ("max_zoom", max_zoom)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{label} 必须是整数")
        if value < 0 or value > 22:
            raise ValueError(f"{label} 超出 0..22 范围: {value!r}")
    if min_zoom > max_zoom:
        raise ValueError(f"min_zoom={min_zoom} 不能大于 max_zoom={max_zoom}")
    if isinstance(zoom_limit, bool) or not isinstance(zoom_limit, int) or zoom_limit < 0:
        raise ValueError(f"zoom_limit 必须是非负整数: {zoom_limit!r}")
    if isinstance(max_tiles, bool) or not isinstance(max_tiles, int) or max_tiles < 1:
        raise ValueError(f"max_tiles 必须是正整数: {max_tiles!r}")

    warnings: list[str] = []
    effective_max = max_zoom
    if effective_max > zoom_limit:
        warnings.append(
            f"请求的 maxZoom={max_zoom} 超过系统上限 max_terrain_zoom={zoom_limit}，"
            f"已钳制为 {zoom_limit}"
        )
        effective_max = zoom_limit
    if effective_max < min_zoom:
        raise HandlerError(
            f"minZoom={min_zoom} 超过系统允许的最大层级 max_terrain_zoom={zoom_limit}，"
            "无法生成地形瓦片；请降低 minZoom 或调整 MAX_TERRAIN_ZOOM"
        )

    counts: dict[int, int] = {
        zoom: tile_range_for_bbox(bbox, zoom).count for zoom in range(min_zoom, effective_max + 1)
    }
    total = sum(counts.values())
    if total > max_tiles:
        original_total = total
        clamped_max = effective_max
        while total > max_tiles and effective_max > min_zoom:
            del counts[effective_max]
            effective_max -= 1
            total = sum(counts.values())
        if total > max_tiles:
            raise HandlerError(
                f"地形瓦片总数 {total}（仅 minZoom={min_zoom} 一层）已超过上限 "
                f"max_terrain_tiles={max_tiles}，即使自动降低 maxZoom 仍无法满足；"
                "请缩小 DEM 范围、提高 minZoom 或调整 MAX_TERRAIN_TILES"
            )
        warnings.append(
            f"瓦片总数 {original_total} 超过上限 max_terrain_tiles={max_tiles}，"
            f"已将 maxZoom 由 {clamped_max} 自动降低为 {effective_max}"
            f"（实际瓦片数 {total}）"
        )

    return ZoomPlan(
        min_zoom=min_zoom,
        max_zoom=effective_max,
        tile_count=total,
        tiles_per_zoom=counts,
        warnings=tuple(warnings),
    )


# ----------------------------------------------------------------------
# 高程量化与统计
# ----------------------------------------------------------------------


def quantize_elevation(elevation: float) -> int:
    """把高程（米）量化为 Terrain-RGB 的 24 位整数并钳制到 ``[0, 2**24-1]``。"""

    if isinstance(elevation, bool) or not isinstance(elevation, (int, float)):
        raise ValueError(f"无效高程值: {elevation!r}")
    value = float(elevation)
    if not math.isfinite(value):
        raise ValueError(f"无效高程值: {elevation!r}")
    encoded = round((value - TERRAIN_RGB_BASE) * 10.0)
    return max(0, min(TERRAIN_RGB_MAX_VALUE, encoded))


def elevation_to_rgb(elevation: float) -> tuple[int, int, int]:
    """把高程（米）编码为 ``(R, G, B)`` 三元组。"""

    encoded = quantize_elevation(elevation)
    return ((encoded >> 16) & 0xFF, (encoded >> 8) & 0xFF, encoded & 0xFF)


def decode_terrain_rgb(red: int, green: int, blue: int) -> float:
    """按 Terrain-RGB 公式解码 ``(R, G, B)`` 为高程（米）。"""

    channels = (red, green, blue)
    if any(
        isinstance(channel, bool) or not isinstance(channel, int) or not 0 <= channel <= 255
        for channel in channels
    ):
        raise ValueError(f"RGB 通道必须是 0..255 的整数: {channels!r}")
    encoded = red * 65536 + green * 256 + blue
    return TERRAIN_RGB_BASE + encoded * TERRAIN_RGB_INTERVAL


@dataclass(frozen=True, slots=True)
class ElevationStats:
    """有效高程像元统计（已排除 NoData / NaN / Inf）。"""

    valid_count: int
    minimum: float | None
    maximum: float | None
    mean: float | None


def compute_elevation_stats(
    data: Sequence[float],
    *,
    nodata: float | None = DEFAULT_TILE_NODATA,
) -> ElevationStats:
    """遍历重采样栅格，统计有效高程的像元数、最小值、最大值与均值。"""

    nodata_value: float | None = None
    if nodata is not None and not math.isnan(float(nodata)):
        nodata_value = float(nodata)
    count = 0
    total = 0.0
    minimum = _POSITIVE_INFINITY
    maximum = _NEGATIVE_INFINITY
    for raw in data:
        value = float(raw)
        if not math.isfinite(value):
            continue
        if nodata_value is not None and value == nodata_value:
            continue
        count += 1
        total += value
        if value < minimum:
            minimum = value
        if value > maximum:
            maximum = value
    if count == 0:
        return ElevationStats(valid_count=0, minimum=None, maximum=None, mean=None)
    return ElevationStats(
        valid_count=count,
        minimum=minimum,
        maximum=maximum,
        mean=total / count,
    )


def compute_valid_bounds(
    data: Sequence[float],
    grid_width: int,
    grid_height: int,
    *,
    nodata: float | None = DEFAULT_TILE_NODATA,
) -> tuple[int, int, int, int] | None:
    """返回有效高程像元的包围盒 ``(min_x, min_y, max_x, max_y)``（含边界）。

    没有任何有效像元时返回 ``None``。低缩放级别采样时用该包围盒约束目标像素的
    采样范围，避免因整个工作栅格中心恰好是 NoData（DEM 只占瓦片一角）而丢失
    有效数据。
    """

    for label, size in (("grid_width", grid_width), ("grid_height", grid_height)):
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError(f"{label} 必须是正整数: {size!r}")
    if len(data) < grid_width * grid_height:
        raise ValueError(f"栅格数据长度不足: 期望至少 {grid_width * grid_height}，实际 {len(data)}")
    nodata_value: float | None = None
    if nodata is not None and not math.isnan(float(nodata)):
        nodata_value = float(nodata)
    min_x = grid_width
    max_x = -1
    min_y = grid_height
    max_y = -1
    for y in range(grid_height):
        row_offset = y * grid_width
        for x in range(grid_width):
            value = data[row_offset + x]
            if value != value or value in (_POSITIVE_INFINITY, _NEGATIVE_INFINITY):
                continue
            if nodata_value is not None and value == nodata_value:
                continue
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y
    if max_x < 0:
        return None
    return (min_x, min_y, max_x, max_y)


# ----------------------------------------------------------------------
# 瓦片渲染与 PNG 编码
# ----------------------------------------------------------------------


def render_tile_rgb(
    data: Sequence[float],
    grid_width: int,
    grid_height: int,
    *,
    zoom: int,
    max_zoom: int,
    tile_x: int,
    tile_y: int,
    grid_x_min: int,
    grid_y_min: int,
    nodata: float | None = DEFAULT_TILE_NODATA,
    tile_size: int = TILE_SIZE,
    valid_bounds: tuple[int, int, int, int] | None = None,
) -> bytes:
    """把 ``max_zoom`` 重采样栅格渲染成一张 ``tile_size×tile_size`` 的 RGB 字节串。

    - ``max_zoom`` 层：瓦片像素与栅格像元一一对应（精确切片）；
    - 更低缩放级别：最近邻采样。对每个目标像素，取其在 ``max_zoom`` 栅格中的
      覆盖范围与有效高程区域交集的中点像元（若交集为空则该像素为无数据）；
      若中点恰为 NoData（不规则/带空洞的 DEM），再在交集内探测角点等候选像元。
      这样即使 bbox 远小于单个目标像素，也能采到覆盖区域内的真实高程，而不会
      因按像素左上角采样或采样到栅格空白中心而整块丢失。
    - NoData、NaN/Inf、越界像元统一输出 ``RGB(0, 0, 0)``；
    - 超出 ``[0, 2**24-1]`` 的量化值被钳制（低于 -10000 m 记为 0，高于约
      1667721.5 m 记为 16777215）。

    ``grid_x_min`` / ``grid_y_min`` 是 ``max_zoom`` 栅格左上角对应的全局瓦片坐标。
    ``valid_bounds`` 可选，为 :func:`compute_valid_bounds` 返回的有效像元包围盒
    ``(min_x, min_y, max_x, max_y)``（含边界）；只影响低于 ``max_zoom`` 的采样区域。
    返回值为行优先的 ``tile_size * tile_size * 3`` 字节 RGB 数据。
    """

    if isinstance(tile_size, bool) or not isinstance(tile_size, int) or tile_size <= 0:
        raise ValueError(f"tile_size 必须是正整数: {tile_size!r}")
    for label, size in (("grid_width", grid_width), ("grid_height", grid_height)):
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError(f"{label} 必须是正整数: {size!r}")
    if isinstance(zoom, bool) or not isinstance(zoom, int) or zoom < 0:
        raise ValueError(f"非法 zoom: {zoom!r}")
    if isinstance(max_zoom, bool) or not isinstance(max_zoom, int) or max_zoom < zoom:
        raise ValueError(f"max_zoom 必须是不小于 zoom 的整数: zoom={zoom!r}, max_zoom={max_zoom!r}")
    if len(data) < grid_width * grid_height:
        raise ValueError(f"栅格数据长度不足: 期望至少 {grid_width * grid_height}，实际 {len(data)}")
    max_tiles = 1 << max_zoom
    if not (0 <= tile_x < max_tiles and 0 <= tile_y < max_tiles):
        raise ValueError(
            f"瓦片坐标 ({tile_x}, {tile_y}) 超出 zoom={max_zoom} 的范围 0..{max_tiles - 1}"
        )
    if grid_x_min < 0 or grid_y_min < 0:
        raise ValueError("grid_x_min / grid_y_min 不能为负")
    if valid_bounds is not None:
        if len(valid_bounds) != 4 or any(
            isinstance(item, bool) or not isinstance(item, int) for item in valid_bounds
        ):
            raise ValueError("valid_bounds 必须是 4 个整数 (min_x, min_y, max_x, max_y)")
        bound_min_x, bound_min_y, bound_max_x, bound_max_y = valid_bounds
        if not (
            0 <= bound_min_x <= bound_max_x < grid_width
            and 0 <= bound_min_y <= bound_max_y < grid_height
        ):
            raise ValueError(f"valid_bounds 超出栅格范围: {valid_bounds!r}")

    out = bytearray(tile_size * tile_size * 3)
    row_bytes = tile_size * 3
    nodata_value = DEFAULT_TILE_NODATA if nodata is None else float(nodata)
    scale = 1 << (max_zoom - zoom)
    origin_x = grid_x_min * tile_size
    origin_y = grid_y_min * tile_size

    if scale == 1:
        # maxZoom：像素级精确切片，直接按行复制有效像元。
        x0 = tile_x * tile_size - origin_x
        y0 = tile_y * tile_size - origin_y
        px_start = max(0, -x0)
        px_end = min(tile_size, grid_width - x0)
        py_start = max(0, -y0)
        py_end = min(tile_size, grid_height - y0)
        if px_start >= px_end or py_start >= py_end:
            return bytes(out)
        for py in range(py_start, py_end):
            src_row = (y0 + py) * grid_width
            out_index = py * row_bytes + px_start * 3
            for gx in range(x0 + px_start, x0 + px_end):
                value = data[src_row + gx]
                if (
                    value == value
                    and value != nodata_value
                    and value != _POSITIVE_INFINITY
                    and value != _NEGATIVE_INFINITY
                ):
                    encoded = round((value - TERRAIN_RGB_BASE) * 10.0)
                    if encoded < 0:
                        encoded = 0
                    elif encoded > TERRAIN_RGB_MAX_VALUE:
                        encoded = TERRAIN_RGB_MAX_VALUE
                    out[out_index] = (encoded >> 16) & 0xFF
                    out[out_index + 1] = (encoded >> 8) & 0xFF
                    out[out_index + 2] = encoded & 0xFF
                out_index += 3
        return bytes(out)

    # 低缩放级别：目标像素覆盖 scale×scale 个 maxZoom 像元，取交集中心最近邻。
    # 采样区域为有效像元包围盒（未提供时退化为整个工作栅格）。
    if valid_bounds is None:
        region_x0, region_y0, region_x1, region_y1 = 0, 0, grid_width, grid_height
    else:
        bound_min_x, bound_min_y, bound_max_x, bound_max_y = valid_bounds
        region_x0, region_y0 = bound_min_x, bound_min_y
        region_x1, region_y1 = bound_max_x + 1, bound_max_y + 1
    region_width = region_x1 - region_x0
    region_height = region_y1 - region_y0
    base_x = tile_x * tile_size * scale - origin_x - region_x0
    base_y = tile_y * tile_size * scale - origin_y - region_y0
    px_start = max(0, (-base_x) // scale)
    px_end = min(tile_size, max(0, (region_width - base_x + scale - 1) // scale))
    py_start = max(0, (-base_y) // scale)
    py_end = min(tile_size, max(0, (region_height - base_y + scale - 1) // scale))
    if px_start >= px_end or py_start >= py_end:
        return bytes(out)

    for py in range(py_start, py_end):
        gy0 = base_y + py * scale
        gy1 = gy0 + scale
        clip_y0 = gy0 if gy0 > 0 else 0
        clip_y1 = gy1 if gy1 < region_height else region_height
        sample_y_local = (clip_y0 + clip_y1 - 1) // 2
        sample_y = region_y0 + sample_y_local
        gx0 = base_x + px_start * scale
        out_index = py * row_bytes + px_start * 3
        for _ in range(px_start, px_end):
            gx1 = gx0 + scale
            clip_x0 = gx0 if gx0 > 0 else 0
            clip_x1 = gx1 if gx1 < region_width else region_width
            sample_x_local = (clip_x0 + clip_x1 - 1) // 2
            value = data[sample_y * grid_width + region_x0 + sample_x_local]
            valid = (
                value == value
                and value != nodata_value
                and value != _POSITIVE_INFINITY
                and value != _NEGATIVE_INFINITY
            )
            if not valid:
                # 交集中心为 NoData 时，在交集内探测角点/边中点寻找有效高程。
                for cand_local_x, cand_local_y in (
                    (clip_x0, clip_y0),
                    (clip_x1 - 1, clip_y0),
                    (clip_x0, clip_y1 - 1),
                    (clip_x1 - 1, clip_y1 - 1),
                    (clip_x0, sample_y_local),
                    (clip_x1 - 1, sample_y_local),
                    (sample_x_local, clip_y0),
                    (sample_x_local, clip_y1 - 1),
                ):
                    candidate = data[
                        (region_y0 + cand_local_y) * grid_width + region_x0 + cand_local_x
                    ]
                    if (
                        candidate == candidate
                        and candidate != nodata_value
                        and candidate != _POSITIVE_INFINITY
                        and candidate != _NEGATIVE_INFINITY
                    ):
                        value = candidate
                        valid = True
                        break
            if valid:
                encoded = round((value - TERRAIN_RGB_BASE) * 10.0)
                if encoded < 0:
                    encoded = 0
                elif encoded > TERRAIN_RGB_MAX_VALUE:
                    encoded = TERRAIN_RGB_MAX_VALUE
                out[out_index] = (encoded >> 16) & 0xFF
                out[out_index + 1] = (encoded >> 8) & 0xFF
                out[out_index + 2] = encoded & 0xFF
            gx0 = gx1
            out_index += 3
    return bytes(out)


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    """构造一个带 CRC32 校验的 PNG chunk。"""

    crc = zlib.crc32(tag)
    crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)


def encode_png_rgb(
    rgb: bytes | bytearray | memoryview,
    width: int,
    height: int,
    *,
    compress_level: int = 6,
) -> bytes:
    """把行优先的 8-bit RGB 字节编码为 PNG（真彩色、无隔行、filter=None）。

    仅使用标准库 ``zlib`` + ``struct`` 实现，输出可被任何标准 PNG 解码器读取。
    """

    for label, size in (("width", width), ("height", height)):
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError(f"{label} 必须是正整数: {size!r}")
    if not 0 <= compress_level <= 9:
        raise ValueError(f"compress_level 必须在 0..9 之间: {compress_level!r}")
    stride = width * 3
    expected = stride * height
    if len(rgb) != expected:
        raise ValueError(f"RGB 数据长度应为 {expected}（{width}×{height}×3），实际 {len(rgb)}")

    raw = bytearray((stride + 1) * height)
    for row in range(height):
        source_start = row * stride
        target_start = row * (stride + 1)
        raw[target_start + 1 : target_start + 1 + stride] = rgb[
            source_start : source_start + stride
        ]
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        _PNG_SIGNATURE
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), compress_level))
        + _png_chunk(b"IEND", b"")
    )


def encode_terrain_tile_png(
    data: Sequence[float],
    grid_width: int,
    grid_height: int,
    *,
    zoom: int,
    max_zoom: int,
    tile_x: int,
    tile_y: int,
    grid_x_min: int,
    grid_y_min: int,
    nodata: float | None = DEFAULT_TILE_NODATA,
    tile_size: int = TILE_SIZE,
    compress_level: int = 6,
    valid_bounds: tuple[int, int, int, int] | None = None,
) -> bytes:
    """渲染并编码单张 Terrain-RGB 瓦片 PNG。"""

    rgb = render_tile_rgb(
        data,
        grid_width,
        grid_height,
        zoom=zoom,
        max_zoom=max_zoom,
        tile_x=tile_x,
        tile_y=tile_y,
        grid_x_min=grid_x_min,
        grid_y_min=grid_y_min,
        nodata=nodata,
        tile_size=tile_size,
        valid_bounds=valid_bounds,
    )
    return encode_png_rgb(rgb, tile_size, tile_size, compress_level=compress_level)


# ----------------------------------------------------------------------
# ENVI Float32 栅格读取（gdal_translate -of ENVI 的输出）
# ----------------------------------------------------------------------


def _parse_envi_header(text: str) -> dict[str, str]:
    """解析 ENVI ``.hdr`` 的简单 ``key = value`` 字段（跳过花括号多行块）。"""

    values: dict[str, str] = {}
    in_block = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if in_block:
            if "}" in line:
                in_block = False
            continue
        if not line or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().lower()
        value = value.strip()
        if not key:
            continue
        values[key] = value
        if value.startswith("{") and "}" not in value:
            in_block = True
    return values


def read_envi_float32(
    raw_path: Path | str,
    *,
    expected_width: int | None = None,
    expected_height: int | None = None,
) -> array:
    """读取 ``gdal_translate -of ENVI -ot Float32`` 生成的原始栅格为 ``array('f')``。

    只接受单波段 Float32；按头文件 ``byte order`` 自动处理大小端，并校验
    ``samples``/``lines`` 与期望尺寸一致以及数据长度完整。
    """

    raw = Path(raw_path)
    header = raw.with_suffix(".hdr")
    if not header.is_file():
        alternative = Path(f"{raw}.hdr")
        if alternative.is_file():
            header = alternative
        else:
            raise HandlerError(f"ENVI 头文件不存在（期望 {header.name}）")
    try:
        header_text = header.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise HandlerError(f"无法读取 ENVI 头文件 {header.name}: {exc}") from exc
    values = _parse_envi_header(header_text)

    def header_int(key: str, *, default: int | None = None) -> int:
        raw_value = values.get(key)
        if raw_value is None:
            if default is not None:
                return default
            raise HandlerError(f"ENVI 头文件缺少必需字段 {key!r}")
        try:
            return int(raw_value)
        except ValueError as exc:
            raise HandlerError(f"ENVI 头文件字段 {key!r} 不是整数: {raw_value!r}") from exc

    samples = header_int("samples")
    lines = header_int("lines")
    bands = header_int("bands", default=1)
    data_type = header_int("data type", default=4)
    byte_order = header_int("byte order", default=0)
    header_offset = header_int("header offset", default=0)
    if data_type != 4:
        raise HandlerError(f"ENVI 栅格数据类型不受支持（data type={data_type}），期望 Float32(4)")
    if bands != 1:
        raise HandlerError(f"ENVI 栅格应为单波段（bands={bands}），无法按单波段高程读取")
    if samples <= 0 or lines <= 0 or header_offset < 0:
        raise HandlerError(
            f"ENVI 头文件尺寸/偏移非法: samples={samples}, lines={lines}, offset={header_offset}"
        )
    if expected_width is not None and samples != expected_width:
        raise HandlerError(f"ENVI 栅格宽度 {samples} 与期望 {expected_width} 不一致")
    if expected_height is not None and lines != expected_height:
        raise HandlerError(f"ENVI 栅格高度 {lines} 与期望 {expected_height} 不一致")

    expected_bytes = samples * lines * bands * 4
    try:
        with raw.open("rb") as handle:
            handle.seek(header_offset)
            payload = handle.read(expected_bytes)
    except OSError as exc:
        raise HandlerError(f"无法读取 ENVI 原始栅格 {raw.name}: {exc}") from exc
    if len(payload) != expected_bytes:
        raise HandlerError(
            f"ENVI 原始栅格数据不完整（{raw.name}）: "
            f"期望 {expected_bytes} 字节，实际 {len(payload)} 字节"
        )

    data = array("f")
    if data.itemsize != 4:
        raise HandlerError("当前平台 array('f') 不是 4 字节，无法按 Float32 读取 ENVI 栅格")
    data.frombytes(payload)
    if (byte_order == 1) != (sys.byteorder == "big"):
        data.byteswap()
    return data


# ----------------------------------------------------------------------
# layer.json / 元数据
# ----------------------------------------------------------------------


def terrain_encoding_metadata() -> dict[str, Any]:
    """返回 Terrain-RGB 编码说明（同时用于 ``layer.json`` 与 ``meta_json``）。"""

    return {
        "encoding": "mapbox-terrain-rgb",
        "base": TERRAIN_RGB_BASE,
        "interval": TERRAIN_RGB_INTERVAL,
        "unit": "meters",
        "formula": TERRAIN_RGB_FORMULA,
        "noDataRgb": [0, 0, 0],
        "noDataElevation": TERRAIN_RGB_BASE,
        "encodedValueRange": [0, TERRAIN_RGB_MAX_VALUE],
        "elevationRange": [TERRAIN_RGB_BASE, MAX_TERRAIN_RGB_ELEVATION],
    }


def build_layer_json(
    *,
    dataset_id: int,
    name: str | None,
    bbox: BBox,
    center_lng: float,
    center_lat: float,
    center_alt: float,
    min_zoom: int,
    max_zoom: int,
    min_elevation: float,
    max_elevation: float,
    mean_elevation: float,
) -> dict[str, Any]:
    """构造地形瓦片目录的 ``layer.json`` 内容（全部为 JSON 可序列化的有限数值）。"""

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise ValueError(f"dataset_id 必须是正整数: {dataset_id!r}")
    if min_zoom < 0 or max_zoom < min_zoom:
        raise ValueError(f"非法缩放范围: minzoom={min_zoom}, maxzoom={max_zoom}")
    numeric_values = (
        center_lng,
        center_lat,
        center_alt,
        min_elevation,
        max_elevation,
        mean_elevation,
        *bbox,
    )
    if not all(math.isfinite(float(value)) for value in numeric_values):
        raise ValueError("layer.json 不能包含非有限数值")
    layer_name = name.strip() if isinstance(name, str) and name.strip() else f"terrain-{dataset_id}"
    encoding = terrain_encoding_metadata()
    encoding_options = {key: value for key, value in encoding.items() if key != "encoding"}
    return {
        "tilejson": "3.0.0",
        "name": layer_name,
        "description": (
            "Terrain-RGB elevation tiles (Web Mercator XYZ, 256x256 PNG) "
            "generated by gis-processor build_terrain."
        ),
        "version": "1.0.0",
        "scheme": "xyz",
        "format": "terrain-rgb",
        "encoding": encoding["encoding"],
        "encodingOptions": encoding_options,
        "projection": "EPSG:3857",
        "crs": "EPSG:3857",
        "tiles": ["{z}/{x}/{y}.png"],
        "minzoom": int(min_zoom),
        "maxzoom": int(max_zoom),
        "bounds": [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])],
        "center": [float(center_lng), float(center_lat), float(center_alt)],
        "tileSize": TILE_SIZE,
        "noDataRgb": [0, 0, 0],
        "elevationRange": {
            "min": float(min_elevation),
            "max": float(max_elevation),
            "mean": float(mean_elevation),
            "unit": "meters",
        },
    }


__all__ = [
    "DEFAULT_TILE_NODATA",
    "MAX_MERCATOR_LAT",
    "MAX_TERRAIN_RGB_ELEVATION",
    "TERRAIN_RGB_BASE",
    "TERRAIN_RGB_FORMULA",
    "TERRAIN_RGB_INTERVAL",
    "TERRAIN_RGB_MAX_VALUE",
    "TILE_SIZE",
    "WEB_MERCATOR_HALF_WORLD",
    "WEB_MERCATOR_WORLD",
    "ElevationStats",
    "TileRange",
    "ZoomPlan",
    "build_layer_json",
    "compute_elevation_stats",
    "compute_valid_bounds",
    "decode_terrain_rgb",
    "elevation_to_rgb",
    "encode_png_rgb",
    "encode_terrain_tile_png",
    "fitting_zoom_for_bbox",
    "lat_to_tile_y",
    "lon_to_tile_x",
    "maxzoom_ground_resolution",
    "plan_zoom_levels",
    "quantize_elevation",
    "read_envi_float32",
    "render_tile_rgb",
    "terrain_encoding_metadata",
    "tile_grid_extent",
    "tile_range_for_bbox",
]
