"""Quantized-Mesh 1.0 地形瓦片编码与全球地理瓦片金字塔工具。

本模块为 ``toolbox_terrain_tiles`` 提供 Quantized-Mesh 1.0 的纯计算能力：

* **全球地理瓦片金字塔**：与 Cesium ``GeographicTilingScheme`` 一致，EPSG:4326，
  0 级 2×1 张瓦片，第 z 级 2^(z+1) × 2^z 张；瓦片坐标遵循 TMS（``y`` 自南向北递增），
  与 ``layer.json.scheme="tms"`` 对应；
* **二进制编码**：88 字节头（ECEF 中心、高程范围、包围球、椭球缩放空间的地平线遮挡点）、
  顶点 ``u/v/height``（0..32767，按顶点顺序做差分 + zig-zag 编码）、高水位编码的三角形索引、
  西/南/东/北四条边的边界顶点索引，以及可选的 ``octvertexnormals``（扩展 1）与
  ``watermask``（扩展 2）扩展；默认整块 gzip 压缩；
* **几何工具**：WGS84 经纬度转 ECEF、由高程梯度计算 ECEF 法线并做八面体编码、
  包围球与地平线遮挡点。

编码实现遵循 https://github.com/CesiumGS/quantized-mesh 规范；解码验证在测试中
以独立实现完成，不依赖本模块的解码逻辑。
"""

from __future__ import annotations

import gzip
import math
import struct
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from gis_processor.handlers.base import HandlerError
from gis_processor.handlers.gdal_utils import BBox

GEOGRAPHIC_EPSG = 4326
"""Quantized-Mesh 地理瓦片金字塔所用坐标系（EPSG:4326）。"""

QUANTIZED_RANGE = 32767
"""顶点 ``u/v/height`` 的量化上限（16 位有符号正半区）。"""

MESH_GRID_SIZE = 65
"""每个 Quantized-Mesh 瓦片的规则网格边长（65×65 = 4225 个顶点）。"""

EXTENSION_NORMALS = "octvertexnormals"
"""顶点法线扩展在 ``layer.json.extensions`` 中的名称。"""

EXTENSION_WATERMASK = "watermask"
"""水体掩膜扩展在 ``layer.json.extensions`` 中的名称。"""

SUPPORTED_EXTENSIONS: tuple[str, ...] = (EXTENSION_NORMALS, EXTENSION_WATERMASK)

_EXTENSION_ID_NORMALS = 1
_EXTENSION_ID_WATERMASK = 2
_WATERMASK_SIZE = 256 * 256
_WGS84_A = 6378137.0
_WGS84_F = 1.0 / 298.257223563
_WGS84_B = _WGS84_A * (1.0 - _WGS84_F)
_WGS84_E2 = _WGS84_F * (2.0 - _WGS84_F)
_BOUNDARY_EPS = 1e-9
_MAX_OCCLUSION_MAGNITUDE = 1.0e6
_HEADER_STRUCT = struct.Struct("<3d2f4d3d")
_HEADER_SIZE = _HEADER_STRUCT.size
assert _HEADER_SIZE == 88


# ----------------------------------------------------------------------
# 全球地理瓦片金字塔（EPSG:4326 / TMS 与你 xyz 互转）
# ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GeographicTileRange:
    """某一缩放级别下与 WGS84 bbox 相交的地理瓦片闭区间。

    ``y`` 使用 Cesium 内部/XYZ 约定（北侧为 0，向南递增）；写盘与 ``layer.json``
    的 ``available`` 前需通过 :func:`geographic_tms_y` 或 :func:`tms_range` 转为 TMS。
    """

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
        """按 ``y`` 外层、``x`` 内层的稳定顺序产出 ``(x, y_xyz)``。"""

        for tile_y in range(self.y_min, self.y_max + 1):
            for tile_x in range(self.x_min, self.x_max + 1):
                yield (tile_x, tile_y)

    def tms_bounds(self) -> tuple[int, int, int]:
        """返回 TMS 行区间 ``(y_min_tms, y_max_tms, y_tiles)``。"""

        y_tiles = 1 << self.zoom
        return (y_tiles - 1 - self.y_max, y_tiles - 1 - self.y_min, y_tiles)


def _validate_zoom(zoom: Any, *, maximum: int = 22) -> int:
    if isinstance(zoom, bool) or not isinstance(zoom, int) or zoom < 0 or zoom > maximum:
        raise ValueError(f"非法缩放级别: {zoom!r}（应为 0..{maximum} 的整数）")
    return zoom


def geographic_tile_range(bbox: BBox, zoom: int) -> GeographicTileRange:
    """计算与 WGS84 ``bbox=[west, south, east, north]`` 相交的地理瓦片范围。

    经纬度先钳制到 ``[-180,180] × [-90,90]``；恰好落在瓦片边界上的 bbox 不会多算
    相邻瓦片（例如 ``east=0`` 只包含西半球一侧瓦片）。返回的 ``y`` 为北向 0 的约定。
    """

    _validate_zoom(zoom)
    try:
        west, south, east, north = (float(value) for value in bbox)
    except (TypeError, ValueError) as exc:
        raise ValueError("bbox 必须是 4 个数值 [west, south, east, north]") from exc
    if not all(math.isfinite(value) for value in (west, south, east, north)):
        raise ValueError("bbox 含非有限数值，无法计算地理瓦片范围")
    if west > east or south > north:
        raise ValueError(f"bbox 最小值大于最大值: {bbox!r}")
    west = max(-180.0, min(180.0, west))
    east = max(-180.0, min(180.0, east))
    south = max(-90.0, min(90.0, south))
    north = max(-90.0, min(90.0, north))
    x_tiles = 1 << (zoom + 1)
    y_tiles = 1 << zoom
    span = 180.0 / y_tiles
    x_min = math.floor((west + 180.0) / span + _BOUNDARY_EPS)
    x_max = math.ceil((east + 180.0) / span - _BOUNDARY_EPS) - 1
    y_min = math.floor((90.0 - north) / span + _BOUNDARY_EPS)
    y_max = math.ceil((90.0 - south) / span - _BOUNDARY_EPS) - 1
    x_min = max(0, min(x_tiles - 1, int(x_min)))
    x_max = max(x_min, min(x_tiles - 1, int(x_max)))
    y_min = max(0, min(y_tiles - 1, int(y_min)))
    y_max = max(y_min, min(y_tiles - 1, int(y_max)))
    return GeographicTileRange(zoom=zoom, x_min=x_min, x_max=x_max, y_min=y_min, y_max=y_max)


def geographic_tile_bounds(zoom: int, x: int, y_xyz: int) -> BBox:
    """返回地理瓦片 ``(west, south, east, north)``；``y_xyz`` 以北极方向为 0。"""

    _validate_zoom(zoom)
    y_tiles = 1 << zoom
    x_tiles = y_tiles * 2
    if isinstance(x, bool) or not isinstance(x, int) or not 0 <= x < x_tiles:
        raise ValueError(f"x={x!r} 超出 zoom={zoom} 的瓦片范围 0..{x_tiles - 1}")
    if isinstance(y_xyz, bool) or not isinstance(y_xyz, int) or not 0 <= y_xyz < y_tiles:
        raise ValueError(f"y={y_xyz!r} 超出 zoom={zoom} 的瓦片范围 0..{y_tiles - 1}")
    span = 180.0 / y_tiles
    west = -180.0 + x * span
    north = 90.0 - y_xyz * span
    return (west, north - span, west + span, north)


def geographic_tms_y(zoom: int, y_xyz: int) -> int:
    """把北向为 0 的 ``y_xyz`` 转为 TMS 的 ``y``（自南向北递增）。"""

    _validate_zoom(zoom)
    y_tiles = 1 << zoom
    if isinstance(y_xyz, bool) or not isinstance(y_xyz, int) or not 0 <= y_xyz < y_tiles:
        raise ValueError(f"y={y_xyz!r} 超出 zoom={zoom} 的瓦片范围")
    return y_tiles - 1 - y_xyz


def geographic_xyz_y(zoom: int, y_tms: int) -> int:
    """把 TMS 的 ``y`` 转回北向为 0 的 ``y_xyz``。"""

    return geographic_tms_y(zoom, y_tms)


@dataclass(frozen=True, slots=True)
class GeographicZoomPlan:
    """Quantized-Mesh 实际使用的缩放级别方案。"""

    min_zoom: int
    max_zoom: int
    tile_count: int
    tiles_per_zoom: dict[int, int]
    requested_min_zoom: int
    requested_max_zoom: int
    warnings: tuple[str, ...] = ()


def plan_geographic_zoom_levels(
    bbox: BBox,
    *,
    min_zoom: int,
    max_zoom: int,
    zoom_limit: int,
    max_tiles: int,
) -> GeographicZoomPlan:
    """规划 Quantized-Mesh 的地理瓦片金字塔并计算瓦片数。

    Cesium 通常从 0 级开始遍历地形四叉树，因此本方案**始终生成 0..maxZoom 的完整金字塔**：
    ``min_zoom>0`` 时忽略该下界并记录 warning（实际 ``min_zoom`` 恒为 0）。``max_zoom``
    超过 ``zoom_limit`` 或总瓦片数超过 ``max_tiles`` 时逐级降低并记录 warning；降到 0 级
    仍超限时抛出 :class:`HandlerError`。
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
    if min_zoom > effective_max:
        raise HandlerError(
            f"minZoom={min_zoom} 超过系统允许的最大层级 max_terrain_zoom={zoom_limit}，"
            "无法生成地形瓦片；请降低 minZoom 或调整 MAX_TERRAIN_ZOOM"
        )
    if min_zoom > 0:
        warnings.append(
            f"Quantized-Mesh 采用 Cesium 地理瓦片金字塔，需从 0 级开始生成；"
            f"已忽略 minZoom={min_zoom}，实际从 0 级切至 {effective_max} 级"
        )

    counts: dict[int, int] = {
        zoom: geographic_tile_range(bbox, zoom).count for zoom in range(0, effective_max + 1)
    }
    total = sum(counts.values())
    if total > max_tiles:
        original_total = total
        clamped_max = effective_max
        while total > max_tiles and effective_max > 0:
            del counts[effective_max]
            effective_max -= 1
            total = sum(counts.values())
        if total > max_tiles:
            raise HandlerError(
                f"Quantized-Mesh 0 级瓦片数 {total} 已超过上限 max_terrain_tiles={max_tiles}，"
                "即使自动降低 maxZoom 仍无法满足；请调整 MAX_TERRAIN_TILES"
            )
        warnings.append(
            f"瓦片总数 {original_total} 超过上限 max_terrain_tiles={max_tiles}，"
            f"已将 maxZoom 由 {clamped_max} 自动降低为 {effective_max}"
            f"（实际瓦片数 {total}）"
        )
    return GeographicZoomPlan(
        min_zoom=0,
        max_zoom=effective_max,
        tile_count=total,
        tiles_per_zoom=counts,
        requested_min_zoom=min_zoom,
        requested_max_zoom=max_zoom,
        warnings=tuple(warnings),
    )


# ----------------------------------------------------------------------
# WGS84 / ECEF / 法线
# ----------------------------------------------------------------------


def geodetic_to_ecef(lon_deg: Any, lat_deg: Any, height: Any) -> np.ndarray:
    """WGS84 经纬度（度）与椭球高（米）转 ECEF（米），支持 numpy 广播。"""

    lon = np.radians(np.asarray(lon_deg, dtype=np.float64))
    lat = np.radians(np.asarray(lat_deg, dtype=np.float64))
    elev = np.asarray(height, dtype=np.float64)
    sin_lat = np.sin(lat)
    cos_lat = np.cos(lat)
    prime_vertical = _WGS84_A / np.sqrt(1.0 - _WGS84_E2 * sin_lat * sin_lat)
    x = (prime_vertical + elev) * cos_lat * np.cos(lon)
    y = (prime_vertical + elev) * cos_lat * np.sin(lon)
    z = (prime_vertical * (1.0 - _WGS84_E2) + elev) * sin_lat
    return np.stack(np.broadcast_arrays(x, y, z), axis=-1).astype(np.float64)


def _enu_basis(lon_deg: Any, lat_deg: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    lon, lat = np.broadcast_arrays(
        np.radians(np.asarray(lon_deg, dtype=np.float64)),
        np.radians(np.asarray(lat_deg, dtype=np.float64)),
    )
    sin_lon, cos_lon = np.sin(lon), np.cos(lon)
    sin_lat, cos_lat = np.sin(lat), np.cos(lat)
    east = np.stack([-sin_lon, cos_lon, np.zeros_like(lon)], axis=-1)
    north = np.stack([-sin_lat * cos_lon, -sin_lat * sin_lon, cos_lat], axis=-1)
    up = np.stack([cos_lat * cos_lon, cos_lat * sin_lon, sin_lat], axis=-1)
    return east, north, up


def normals_from_gradients(
    lon_deg: Any,
    lat_deg: Any,
    dz_deast: Any,
    dz_dnorth: Any,
) -> np.ndarray:
    """由局部 ENU 高程梯度（米/米）计算 ECEF 单位法线（shape (..., 3)）。

    曲面在 ENU 中的法线为 ``(-dz/dEast, -dz/dNorth, 1)``，再旋转到 ECEF 并归一化。
    """

    east, north, up = _enu_basis(lon_deg, lat_deg)
    grad_e = np.asarray(dz_deast, dtype=np.float64)
    grad_n = np.asarray(dz_dnorth, dtype=np.float64)
    normal = east * (-grad_e)[..., None] + north * (-grad_n)[..., None] + up
    length = np.linalg.norm(normal, axis=-1, keepdims=True)
    return normal / length


def oct_encode_normals(normals: np.ndarray) -> np.ndarray:
    """把 ECEF 单位法线（shape (V, 3)）八面体编码为 ``uint8`` 的 ``(V, 2)`` 数组。

    采用 Cesium ``AttributeCompression.octEncode`` 的编码流程：L1 归一化 → 负 Z 半球
    折叠 → 线性映射到 ``[0, 255]`` 并四舍五入。
    """

    array = np.asarray(normals, dtype=np.float64)
    if array.ndim != 2 or array.shape[1] != 3:
        raise ValueError(f"normals 形状必须为 (V, 3)，实际 {array.shape}")
    if not np.all(np.isfinite(array)):
        raise ValueError("normals 含非有限数值")
    lengths = np.linalg.norm(array, axis=1)
    if np.any(lengths <= 0.0):
        raise ValueError("normals 不允许为零向量")
    unit = array / lengths[:, None]
    x = unit[:, 0].copy()
    y = unit[:, 1].copy()
    z = unit[:, 2]
    l1 = np.abs(x) + np.abs(y) + np.abs(z)
    x /= l1
    y /= l1
    z = z / l1
    negative = z < 0.0
    old_x = x.copy()
    old_y = y.copy()
    x = np.where(negative, (1.0 - np.abs(old_y)) * np.where(old_x < 0.0, -1.0, 1.0), x)
    y = np.where(negative, (1.0 - np.abs(old_x)) * np.where(old_y < 0.0, -1.0, 1.0), y)
    encoded_x = np.clip(np.round((x * 0.5 + 0.5) * 255.0), 0, 255).astype(np.uint8)
    encoded_y = np.clip(np.round((y * 0.5 + 0.5) * 255.0), 0, 255).astype(np.uint8)
    return np.stack([encoded_x, encoded_y], axis=1)


def oct_decode_normals(encoded: np.ndarray) -> np.ndarray:
    """把八面体编码的 ``uint8`` 数组（shape (V, 2)）解码为 ECEF 单位法线。"""

    array = np.asarray(encoded)
    if array.ndim != 2 or array.shape[1] != 2:
        raise ValueError(f"encoded normals 形状必须为 (V, 2)，实际 {array.shape}")
    x = array[:, 0].astype(np.float64) / 255.0 * 2.0 - 1.0
    y = array[:, 1].astype(np.float64) / 255.0 * 2.0 - 1.0
    z = 1.0 - np.abs(x) - np.abs(y)
    negative = z < 0.0
    old_x = x.copy()
    old_y = y.copy()
    x = np.where(negative, (1.0 - np.abs(old_y)) * np.where(old_x < 0.0, -1.0, 1.0), x)
    y = np.where(negative, (1.0 - np.abs(old_x)) * np.where(old_y < 0.0, -1.0, 1.0), y)
    normals = np.stack([x, y, z], axis=1)
    lengths = np.linalg.norm(normals, axis=1)
    return normals / lengths[:, None]


# ----------------------------------------------------------------------
# 包装球 / 地平线遮挡点
# ----------------------------------------------------------------------


def compute_bounding_sphere(positions_ecef: np.ndarray) -> tuple[np.ndarray, float]:
    """由 ECEF 顶点计算包围球（轴对齐盒中心 + 到最远顶点的距离）。"""

    points = np.asarray(positions_ecef, dtype=np.float64).reshape(-1, 3)
    if points.shape[0] == 0 or not np.all(np.isfinite(points)):
        raise ValueError("计算包围球需要非空且有限的 ECEF 顶点")
    center = (points.min(axis=0) + points.max(axis=0)) / 2.0
    radius = float(np.linalg.norm(points - center, axis=1).max())
    return center, radius


def compute_horizon_occlusion_point(
    positions_ecef: np.ndarray,
    direction_ecef: np.ndarray,
) -> np.ndarray:
    """计算椭球缩放空间（ellipsoid-scaled ECEF）中的地平线遮挡点。

    实现 Cesium ``EllipsoidalOccluder.computeHorizonCullingPoint`` 的公式：给定瓦片
    方向向量与全部顶点位置，求使瓦片完全不可见所需的最小缩放空间位置。若结果退化
    （分母非正或非有限，常见于覆盖半球以上的 0 级瓦片），返回 ``(0,0,0)``——Cesium 对
    零向量不做剔除，等价于保守地始终绘制。
    """

    points = np.asarray(positions_ecef, dtype=np.float64).reshape(-1, 3)
    direction = np.asarray(direction_ecef, dtype=np.float64).reshape(3)
    direction_norm = float(np.linalg.norm(direction))
    if not math.isfinite(direction_norm) or direction_norm <= 0.0:
        return np.zeros(3, dtype=np.float64)
    radii = np.array([_WGS84_A, _WGS84_A, _WGS84_B], dtype=np.float64)
    scaled_positions = points / radii
    # 与 Cesium 一致：``direction_ecef`` 是椭球面附近的位置向量（模长约等于地球半径），
    # 先缩放到椭球缩放空间（模长约 1），再作为方向向量参与公式，不能预先归一化。
    scaled_direction = direction / radii
    scaled_direction_norm = float(np.linalg.norm(scaled_direction))
    if not math.isfinite(scaled_direction_norm) or scaled_direction_norm <= 0.0:
        return np.zeros(3, dtype=np.float64)
    magnitude_squared = np.sum(scaled_positions * scaled_positions, axis=1)
    magnitude = np.sqrt(magnitude_squared)
    if np.any(magnitude <= 0.0):
        return np.zeros(3, dtype=np.float64)
    unit = scaled_positions / magnitude[:, None]
    magnitude_squared = np.maximum(magnitude_squared, 1.0)
    magnitude = np.maximum(magnitude, 1.0)
    cos_alpha = unit @ scaled_direction
    sin_alpha = np.linalg.norm(np.cross(unit, scaled_direction), axis=1)
    cos_beta = 1.0 / magnitude
    sin_beta = np.sqrt(magnitude_squared - 1.0) * cos_beta
    denominator = cos_alpha * cos_beta - sin_alpha * sin_beta
    if not np.all(np.isfinite(denominator)) or np.any(denominator <= 0.0):
        return np.zeros(3, dtype=np.float64)
    required = 1.0 / denominator
    result_magnitude = float(required.max())
    if not math.isfinite(result_magnitude) or result_magnitude <= 0.0:
        return np.zeros(3, dtype=np.float64)
    result_magnitude = min(result_magnitude, _MAX_OCCLUSION_MAGNITUDE)
    return scaled_direction * result_magnitude


def sample_height_grid(
    heights: np.ndarray,
    valid_mask: np.ndarray,
    bbox: BBox,
    lon_deg: Any,
    lat_deg: Any,
    *,
    fallback: float,
) -> tuple[np.ndarray, np.ndarray]:
    """从规则经纬度 DEM 网格双线性采样顶点高程（带 NoData 与越界夹紧处理）。

    ``heights`` 形状 ``(rows, cols)``，行自北向南、列自西向东，覆盖 ``bbox``
    ``[west, south, east, north]``；像素中心位于 ``west + (col+0.5)*dx`` 与
    ``north - (row+0.5)*dy``。采样规则：

    * 双线性加权时**剔除 NoData 邻点**并重新归一化权重（避免 NoData 污染高程）；
    * 若 4 个邻点都无效（顶点位于 DEM 有效范围之外），把坐标夹紧到 DEM 边缘后
      **取最近像元高程**（最近邻夹紧填充）；若最近像元也无效则用 ``fallback``；
    * 该函数只依赖经纬度与网格内容，因此相邻瓦片共享边界顶点的采样结果严格一致。

    返回 ``(采样高程, 是否位于有效覆盖之外)``，形状与 ``lon_deg``/``lat_deg`` 的广播
    结果一致；“覆盖之外”包括 4 个邻点全部无效，或经纬度超出 DEM bbox。
    """

    grid = np.asarray(heights, dtype=np.float64)
    valid = np.asarray(valid_mask, dtype=bool)
    if grid.ndim != 2 or grid.shape != valid.shape:
        raise ValueError("heights / valid_mask 必须是同形状的二维数组")
    rows, cols = grid.shape
    if rows <= 0 or cols <= 0:
        raise ValueError("DEM 网格不能为空")
    west, south, east, north = (float(value) for value in bbox)
    if not (east > west and north > south):
        raise ValueError(f"bbox 非法: {bbox!r}")
    lon = np.asarray(lon_deg, dtype=np.float64)
    lat = np.asarray(lat_deg, dtype=np.float64)
    lon, lat = np.broadcast_arrays(lon, lat)
    dx = (east - west) / cols
    dy = (north - south) / rows
    col_float = np.clip((lon - west) / dx - 0.5, 0.0, cols - 1.0)
    row_float = np.clip((north - lat) / dy - 0.5, 0.0, rows - 1.0)
    col0 = np.floor(col_float).astype(np.int64)
    row0 = np.floor(row_float).astype(np.int64)
    col1 = np.minimum(col0 + 1, cols - 1)
    row1 = np.minimum(row0 + 1, rows - 1)
    frac_col = col_float - col0
    frac_row = row_float - row0
    weights = (
        (1.0 - frac_col) * (1.0 - frac_row),
        frac_col * (1.0 - frac_row),
        (1.0 - frac_col) * frac_row,
        frac_col * frac_row,
    )
    neighbours = ((row0, col0), (row0, col1), (row1, col0), (row1, col1))
    total_weight = np.zeros(lon.shape, dtype=np.float64)
    weighted_sum = np.zeros(lon.shape, dtype=np.float64)
    for weight, (r_index, c_index) in zip(weights, neighbours, strict=True):
        neighbour_valid = valid[r_index, c_index]
        total_weight += np.where(neighbour_valid, weight, 0.0)
        weighted_sum += np.where(neighbour_valid, weight * grid[r_index, c_index], 0.0)
    has_bilinear = total_weight > 0.0
    safe_weight = np.where(has_bilinear, total_weight, 1.0)
    bilinear = weighted_sum / safe_weight

    nearest_row = np.clip(np.round(row_float).astype(np.int64), 0, rows - 1)
    nearest_col = np.clip(np.round(col_float).astype(np.int64), 0, cols - 1)
    nearest_valid = valid[nearest_row, nearest_col]
    nearest_value = np.where(nearest_valid, grid[nearest_row, nearest_col], fallback)
    values = np.where(has_bilinear, bilinear, nearest_value)
    outside_bounds = (lon < west) | (lon > east) | (lat < south) | (lat > north)
    return values, (~has_bilinear) | outside_bounds


# ----------------------------------------------------------------------
# 二进制编码（delta + zig-zag、高水位索引、扩展）
# ----------------------------------------------------------------------


def zigzag_encode(values: np.ndarray) -> np.ndarray:
    """对整数数组做 zig-zag 编码：``n -> (n << 1) ^ (n >> 63)``（按 int64 计算）。"""

    array = np.asarray(values, dtype=np.int64)
    return ((array << 1) ^ (array >> 63)).astype(np.uint32)


def zigzag_decode(values: np.ndarray) -> np.ndarray:
    """zig-zag 解码：``(v >> 1) ^ (-(v & 1))``。"""

    array = np.asarray(values, dtype=np.int64)
    return (array >> 1) ^ (-(array & 1))


def _delta_zigzag_bytes(values: np.ndarray) -> bytes:
    """把 0..32767 的顶点属性编码为差分 + zig-zag 的小端 ``uint16`` 字节。"""

    array = np.asarray(values, dtype=np.int64)
    deltas = np.diff(array, prepend=np.zeros(1, dtype=np.int64))
    encoded = zigzag_encode(deltas)
    if encoded.size and int(encoded.max()) > 0xFFFF:
        raise ValueError("顶点属性差分 zig-zag 编码超出 uint16 范围")
    return encoded.astype("<u2").tobytes()


def _first_occurrence_order(triangles: np.ndarray, vertex_count: int) -> np.ndarray:
    """按三角形索引中首次出现的顺序重排顶点，返回新顶点顺序（旧索引数组）。"""

    flat = np.asarray(triangles, dtype=np.int64).reshape(-1)
    if flat.size == 0:
        raise ValueError("三角形索引不能为空")
    if flat.min() < 0 or flat.max() >= vertex_count:
        raise ValueError("三角形索引超出顶点范围")
    unique, first_index = np.unique(flat, return_index=True)
    order = unique[np.argsort(first_index, kind="stable")].astype(np.int64)
    if order.size != vertex_count:
        remaining = np.setdiff1d(np.arange(vertex_count, dtype=np.int64), order)
        order = np.concatenate([order, remaining])
    return order


def high_water_encode(indices: np.ndarray) -> np.ndarray:
    """高水位编码已按首次出现顺序编号的索引序列（``0..V-1`` 依次引入）。

    解码规则为 ``index = highest - code; if code == 0: highest += 1``，因此编码时
    ``code = highest - index``，``index == highest`` 时 ``code=0`` 且 ``highest`` 加一。
    """

    flat = np.asarray(indices, dtype=np.int64).reshape(-1)
    if flat.size == 0:
        return np.zeros(0, dtype=np.uint16)
    if flat.min() < 0:
        raise ValueError("索引不能为负")
    vertex_count = int(flat.max()) + 1
    unique, first_index = np.unique(flat, return_index=True)
    if unique.size != vertex_count:
        raise ValueError("高水位编码要求顶点索引从 0 连续编号")
    order = unique[np.argsort(first_index, kind="stable")]
    if not np.array_equal(order, np.arange(vertex_count, dtype=np.int64)):
        raise ValueError("高水位编码要求顶点按首次出现顺序从 0 依次引入")
    first_positions = np.empty(vertex_count, dtype=np.int64)
    first_positions[unique] = first_index
    highest = np.searchsorted(first_positions, np.arange(flat.size), side="left")
    codes = highest - flat
    if int(codes.max()) > 0xFFFF and vertex_count <= 65536:
        raise ValueError("高水位编码结果超出 16 位索引范围")
    return codes


def high_water_decode(codes: Sequence[int] | np.ndarray) -> np.ndarray:
    """高水位解码（供调用方自检/测试使用）。"""

    decoded: list[int] = []
    highest = 0
    for code in np.asarray(codes, dtype=np.int64).reshape(-1):
        value = int(code)
        decoded.append(highest - value)
        if value == 0:
            highest += 1
    return np.asarray(decoded, dtype=np.int64)


def _integer_array(value: Any, *, label: str, low: int, high: int) -> np.ndarray:
    array = np.asarray(value)
    if array.ndim != 1:
        raise ValueError(f"{label} 必须是一维数组")
    if array.dtype.kind not in ("i", "u"):
        raise ValueError(f"{label} 必须是整数数组")
    array = array.astype(np.int64)
    if array.size and (int(array.min()) < low or int(array.max()) > high):
        raise ValueError(f"{label} 超出范围 {low}..{high}")
    return array


def encode_quantized_mesh_tile(
    *,
    u: Any,
    v: Any,
    height: Any,
    triangles: Any,
    edge_indices: Mapping[str, Any],
    center_ecef: Any,
    min_height: float,
    max_height: float,
    bounding_sphere_center: Any,
    bounding_sphere_radius: float,
    horizon_occlusion_point: Any,
    normals: Any = None,
    water_mask: Any = None,
    compress: bool = True,
) -> bytes:
    """把一块规则网格编码为 Quantized-Mesh 1.0 字节串（默认 gzip 压缩）。

    入参均为**解码后**的顶点属性与索引：

    * ``u`` / ``v`` / ``height``：长度 V 的整数序列，取值 0..32767；
    * ``triangles``：形状 (T, 3) 的顶点索引，逆时针绕序；
    * ``edge_indices``：键 ``west`` / ``south`` / ``east`` / ``north``，值为沿边排列的顶点索引；
    * ``normals``：可选，(V, 3) 的 ECEF 单位法线；``water_mask``：可选，单字节 ``int``
      （0..255）或 65536 字节的 ``bytes``（北→南、西→东）；
    * 头部字段使用 ECEF 米制坐标与高程范围（米）。

    编码时顶点会按“三角形索引中首次出现顺序”重排，以保证高水位编码合法；边界索引与
    ``normals`` 同步重排。返回值为 ``gzip`` 压缩后的字节（``compress=False`` 时返回原始字节）。
    """

    u_array = _integer_array(u, label="u", low=0, high=QUANTIZED_RANGE)
    v_array = _integer_array(v, label="v", low=0, high=QUANTIZED_RANGE)
    height_array = _integer_array(height, label="height", low=0, high=QUANTIZED_RANGE)
    vertex_count = int(u_array.size)
    if v_array.size != vertex_count or height_array.size != vertex_count:
        raise ValueError("u/v/height 长度必须一致")
    if vertex_count <= 0:
        raise ValueError("顶点数必须大于 0")
    triangle_array = np.asarray(triangles)
    if (
        triangle_array.ndim != 2
        or triangle_array.shape[1] != 3
        or triangle_array.dtype.kind
        not in (
            "i",
            "u",
        )
    ):
        raise ValueError("triangles 必须是形状 (T, 3) 的整数数组")
    triangle_array = triangle_array.astype(np.int64)
    if triangle_array.shape[0] <= 0:
        raise ValueError("三角形数量必须大于 0")

    order = _first_occurrence_order(triangle_array, vertex_count)
    remap = np.empty(vertex_count, dtype=np.int64)
    remap[order] = np.arange(vertex_count, dtype=np.int64)
    reordered_u = u_array[order]
    reordered_v = v_array[order]
    reordered_height = height_array[order]
    remapped_triangles = remap[triangle_array]

    codes = high_water_encode(remapped_triangles.reshape(-1))
    use_32 = vertex_count > 65536
    index_dtype = "<u4" if use_32 else "<u2"

    edge_payload = bytearray()
    for name in ("west", "south", "east", "north"):
        if name not in edge_indices:
            raise ValueError(f"edge_indices 缺少 {name!r} 边")
        edge = _integer_array(
            edge_indices[name], label=f"edge_indices[{name}]", low=0, high=vertex_count - 1
        )
        remapped_edge = remap[edge]
        edge_payload += struct.pack("<I", int(remapped_edge.size))
        edge_payload += remapped_edge.astype(index_dtype).tobytes()

    header = _HEADER_STRUCT.pack(
        float(center_ecef[0]),
        float(center_ecef[1]),
        float(center_ecef[2]),
        float(min_height),
        float(max_height),
        float(bounding_sphere_center[0]),
        float(bounding_sphere_center[1]),
        float(bounding_sphere_center[2]),
        float(bounding_sphere_radius),
        float(horizon_occlusion_point[0]),
        float(horizon_occlusion_point[1]),
        float(horizon_occlusion_point[2]),
    )
    payload = bytearray(header)
    payload += struct.pack("<I", vertex_count)
    payload += _delta_zigzag_bytes(reordered_u)
    payload += _delta_zigzag_bytes(reordered_v)
    payload += _delta_zigzag_bytes(reordered_height)

    alignment = 4 if use_32 else 2
    remainder = len(payload) % alignment
    if remainder:
        payload += b"\x00" * (alignment - remainder)

    payload += struct.pack("<I", int(remapped_triangles.shape[0]))
    payload += codes.astype(index_dtype).tobytes()
    payload += edge_payload

    if normals is not None:
        normal_array = np.asarray(normals, dtype=np.float64)
        if normal_array.shape != (vertex_count, 3):
            raise ValueError("normals 形状必须为 (V, 3)")
        encoded_normals = oct_encode_normals(normal_array[order])
        normal_bytes = encoded_normals.astype(np.uint8).tobytes()
        payload += struct.pack("<BI", _EXTENSION_ID_NORMALS, len(normal_bytes))
        payload += normal_bytes

    if water_mask is not None:
        if isinstance(water_mask, (int, np.integer)) and not isinstance(water_mask, bool):
            value = int(water_mask)
            if not 0 <= value <= 255:
                raise ValueError("water_mask 单字节值必须在 0..255")
            mask_bytes = bytes([value])
        elif isinstance(water_mask, (bytes, bytearray, memoryview)):
            mask_bytes = bytes(water_mask)
            if len(mask_bytes) != _WATERMASK_SIZE:
                raise ValueError(f"water_mask 字节长度必须为 {_WATERMASK_SIZE}")
        else:
            raise ValueError("water_mask 必须是 0..255 的整数或 65536 字节的 bytes")
        payload += struct.pack("<BI", _EXTENSION_ID_WATERMASK, len(mask_bytes))
        payload += mask_bytes

    raw = bytes(payload)
    if not compress:
        return raw
    return gzip.compress(raw, compresslevel=6, mtime=0)


# ----------------------------------------------------------------------
# layer.json
# ----------------------------------------------------------------------


def build_quantized_mesh_layer_json(
    *,
    name: str,
    bbox: BBox,
    min_zoom: int,
    max_zoom: int,
    available: Mapping[int, Sequence[tuple[int, int, int, int]]],
    extensions: Sequence[str] = (),
    center: Sequence[float] | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """构造 Quantized-Mesh 的 ``layer.json``（Cesium 兼容，``scheme=tms``）。

    ``available`` 以缩放级别为键，值为若干 ``(startX, startY, endX, endY)`` 范围；
    ``startY/endY`` 必须是 TMS 行号（自南向北递增），与 ``scheme="tms"`` 一致。
    """

    unknown = [item for item in extensions if item not in SUPPORTED_EXTENSIONS]
    if unknown:
        raise ValueError(f"不支持的 Quantized-Mesh 扩展: {unknown!r}")
    if min_zoom < 0 or max_zoom < min_zoom:
        raise ValueError(f"非法缩放范围: minzoom={min_zoom}, maxzoom={max_zoom}")
    for zoom in range(min_zoom, max_zoom + 1):
        if zoom not in available:
            raise ValueError(f"available 缺少 zoom={zoom} 的可用范围")
    west, south, east, north = (float(value) for value in bbox)
    if not all(math.isfinite(value) for value in (west, south, east, north)):
        raise ValueError("layer.json 的 bounds 不能包含非有限数值")
    if not (-180.0 <= west < east <= 180.0 and -90.0 <= south < north <= 90.0):
        raise ValueError(f"layer.json 的 bounds 非法: {bbox!r}")
    availability_levels: list[list[dict[str, int]]] = []
    for zoom in range(min_zoom, max_zoom + 1):
        y_tiles = 1 << zoom
        ranges = []
        for start_x, start_y, end_x, end_y in available[zoom]:
            if not (0 <= start_x <= end_x < 2 * y_tiles and 0 <= start_y <= end_y < y_tiles):
                raise ValueError(
                    f"available zoom={zoom} 范围越界: {(start_x, start_y, end_x, end_y)!r}"
                )
            ranges.append(
                {
                    "startX": int(start_x),
                    "startY": int(start_y),
                    "endX": int(end_x),
                    "endY": int(end_y),
                }
            )
        if not ranges:
            raise ValueError(f"available zoom={zoom} 至少需要一个范围")
        availability_levels.append(ranges)
    layer: dict[str, Any] = {
        "tilejson": "2.1.0",
        "name": name.strip() if isinstance(name, str) and name.strip() else "quantized-mesh",
        "description": description
        or "Quantized-Mesh 1.0 terrain generated by gis-processor toolbox_terrain_tiles.",
        "version": "1.0.0",
        "format": "quantized-mesh-1.0",
        "scheme": "tms",
        "projection": "EPSG:4326",
        "tiles": ["{z}/{x}/{y}.terrain"],
        "minzoom": int(min_zoom),
        "maxzoom": int(max_zoom),
        "bounds": [west, south, east, north],
        "available": availability_levels,
    }
    extension_list = [item for item in SUPPORTED_EXTENSIONS if item in extensions]
    if extension_list:
        layer["extensions"] = extension_list
    if center is not None:
        if len(center) != 3 or not all(math.isfinite(float(value)) for value in center):
            raise ValueError("center 必须是 [lng, lat, alt] 三个有限数值")
        layer["center"] = [float(value) for value in center]
    return layer


__all__ = [
    "EXTENSION_NORMALS",
    "EXTENSION_WATERMASK",
    "GEOGRAPHIC_EPSG",
    "MESH_GRID_SIZE",
    "QUANTIZED_RANGE",
    "SUPPORTED_EXTENSIONS",
    "GeographicTileRange",
    "GeographicZoomPlan",
    "build_quantized_mesh_layer_json",
    "compute_bounding_sphere",
    "compute_horizon_occlusion_point",
    "encode_quantized_mesh_tile",
    "geodetic_to_ecef",
    "geographic_tile_bounds",
    "geographic_tile_range",
    "geographic_tms_y",
    "geographic_xyz_y",
    "high_water_decode",
    "high_water_encode",
    "normals_from_gradients",
    "oct_decode_normals",
    "oct_encode_normals",
    "plan_geographic_zoom_levels",
    "sample_height_grid",
    "zigzag_decode",
    "zigzag_encode",
]
