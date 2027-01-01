"""``extrude_3dtiles`` 的纯 Python 白模构建器。

职责（无数据库/存储依赖，便于单元测试）：

- 将 WGS84 矢量面按数据集包围盒中心投影到局部 ENU（Z 向上、米制）；
- 用混合三角化（优先桥接 + 耳切；面积/三角形数校验失败时回退垂直条带分解）
  对带孔多边形做三角化，并拉伸为底面 + 顶面 + 侧面；
- 生成标准 3D Tiles 1.0 ``tileset.json`` + ``.b3dm`` 切片（内嵌 glTF 2.0 GLB，
  带 ``_BATCHID`` 与 Batch Table 业务属性）；
- 按要素数量/三角面数量分块，返回全部待上传文件及统计信息。

b3dm 结构遵循 3D Tiles 1.0：28 字节头 + Feature Table JSON + Batch Table JSON +
二进制 glTF；JSON 用空格补齐到 8 字节边界，使内嵌 GLB 起始偏移满足 8 字节对齐。
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gis_processor.handlers.model3d import enu_to_ecef_transform

WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)

DEFAULT_MAX_FEATURES_PER_TILE = 32
DEFAULT_MAX_TRIANGLES_PER_TILE = 20_000

XY = tuple[float, float]
Ring = tuple[XY, ...]


class ExtrusionError(ValueError):
    """输入几何无法生成有效白模。"""


@dataclass(frozen=True, slots=True)
class ExtrudeFeature:
    """一个待挤出要素。

    ``polygons`` 为 GeoJSON Polygon/MultiPolygon 的原始经纬度坐标结构：
    ``[polygon][ring][vertex][lng, lat(, alt)]``，第一环为外环，其余为孔洞。
    ``base_height`` / ``top_height`` 为该面的绝对高程（米，相对 WGS84 椭球）。
    """

    properties: Mapping[str, Any]
    polygons: Sequence[Any]
    base_height: float
    top_height: float


@dataclass(frozen=True, slots=True)
class ExtrusionResult:
    """一次白模构建的产物与统计（文件均为内存字节，不写盘）。"""

    files: dict[str, bytes]
    tileset: dict[str, Any]
    feature_count: int
    triangle_count: int
    vertex_count: int
    tile_count: int
    total_bytes: int
    bbox: tuple[float, float, float, float]
    min_height: float
    max_height: float
    min_base_height: float
    max_base_height: float
    min_elevation: float
    max_elevation: float
    skipped_feature_count: int = 0
    skipped_polygon_count: int = 0
    warnings: tuple[str, ...] = ()
    origin_lng: float = 0.0
    origin_lat: float = 0.0
    origin_alt: float = 0.0
    geometric_error: float = 0.0
    chunk_feature_counts: tuple[int, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class StreamingExtrusionResult:
    """流式白模构建的统计结果（所有产物已直接写入目标目录，不常驻内存）。"""

    file_count: int
    tileset: dict[str, Any]
    feature_count: int
    triangle_count: int
    vertex_count: int
    tile_count: int
    total_bytes: int
    bbox: tuple[float, float, float, float]
    min_height: float
    max_height: float
    min_base_height: float
    max_base_height: float
    min_elevation: float
    max_elevation: float
    skipped_feature_count: int = 0
    skipped_polygon_count: int = 0
    warnings: tuple[str, ...] = ()
    origin_lng: float = 0.0
    origin_lat: float = 0.0
    origin_alt: float = 0.0
    geometric_error: float = 0.0
    chunk_feature_counts: tuple[int, ...] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# 基础数学 / ENU 投影
# ---------------------------------------------------------------------------


def _signed_area(ring: Sequence[XY]) -> float:
    total = 0.0
    for index, (x1, y1) in enumerate(ring):
        x2, y2 = ring[(index + 1) % len(ring)]
        total += x1 * y2 - x2 * y1
    return total * 0.5


def _cross(a: XY, b: XY, c: XY) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _ecef(lng: float, lat: float, alt: float = 0.0) -> tuple[float, float, float]:
    lon_rad = math.radians(lng)
    lat_rad = math.radians(lat)
    sin_lat, cos_lat = math.sin(lat_rad), math.cos(lat_rad)
    sin_lon, cos_lon = math.sin(lon_rad), math.cos(lon_rad)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    return (
        (n + alt) * cos_lat * cos_lon,
        (n + alt) * cos_lat * sin_lon,
        (n * (1.0 - WGS84_E2) + alt) * sin_lat,
    )


class _EnuProjector:
    """以给定经纬度为原点的 WGS84 → 局部 ENU 水平坐标（米，Z 向上）投影。"""

    def __init__(self, origin_lng: float, origin_lat: float) -> None:
        self.origin_lng = float(origin_lng)
        self.origin_lat = float(origin_lat)
        self._origin = _ecef(origin_lng, origin_lat, 0.0)
        lon_rad = math.radians(origin_lng)
        lat_rad = math.radians(origin_lat)
        sin_lon, cos_lon = math.sin(lon_rad), math.cos(lon_rad)
        sin_lat, cos_lat = math.sin(lat_rad), math.cos(lat_rad)
        self._east = (-sin_lon, cos_lon, 0.0)
        self._north = (-sin_lat * cos_lon, -sin_lat * sin_lon, cos_lat)
        self._up = (cos_lat * cos_lon, cos_lat * sin_lon, sin_lat)

    @property
    def origin_ecef(self) -> tuple[float, float, float]:
        return self._origin

    def project(self, lng: float, lat: float) -> XY:
        # 水平坐标在椭球面（h=0）上计算，高程由 base/top_height 单独作为局部 Z，
        # 从而保证“垂直向上挤出”的墙面严格平行于局部 Z 轴。
        point = _ecef(lng, lat, 0.0)
        dx = point[0] - self._origin[0]
        dy = point[1] - self._origin[1]
        dz = point[2] - self._origin[2]
        east = dx * self._east[0] + dy * self._east[1] + dz * self._east[2]
        north = dx * self._north[0] + dy * self._north[1] + dz * self._north[2]
        return (east, north)


# ---------------------------------------------------------------------------
# 环规范化与耳切三角化
# ---------------------------------------------------------------------------


def _dedupe_ring(points: Sequence[XY], tol: float = 1e-7) -> list[XY]:
    result: list[XY] = []
    for point in points:
        if result and abs(point[0] - result[-1][0]) <= tol and abs(point[1] - result[-1][1]) <= tol:
            continue
        result.append(point)
    if (
        len(result) >= 2
        and abs(result[0][0] - result[-1][0]) <= tol
        and abs(result[0][1] - result[-1][1]) <= tol
    ):
        result.pop()
    return result


def _area_eps(ring: Sequence[XY]) -> float:
    if not ring:
        return 1e-9
    xs = [point[0] for point in ring]
    ys = [point[1] for point in ring]
    scale = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    return max(1e-9, 1e-12 * scale * scale)


def _normalise_exterior(projected: list[XY]) -> Ring | None:
    ring = _dedupe_ring(projected)
    if len(ring) < 3:
        return None
    area = _signed_area(ring)
    if abs(area) <= _area_eps(ring):
        return None
    if area < 0:
        ring.reverse()
    return tuple(ring)


def _normalise_hole(projected: list[XY]) -> Ring | None:
    ring = _dedupe_ring(projected)
    if len(ring) < 3:
        return None
    area = _signed_area(ring)
    if abs(area) <= _area_eps(ring):
        return None
    if area > 0:
        ring.reverse()
    return tuple(ring)


def _point_equals(a: XY, b: XY, tol: float) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def _point_on_segment(p: XY, a: XY, b: XY, tol: float) -> bool:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    length = math.hypot(dx, dy)
    if length <= tol:
        return _point_equals(p, a, tol)
    cross = abs((p[0] - a[0]) * dy - (p[1] - a[1]) * dx)
    if cross > tol * length:
        return False
    dot = (p[0] - a[0]) * dx + (p[1] - a[1]) * dy
    return -tol * length <= dot <= length * length + tol * length


def _segment_blocks_bridge(
    a: XY,
    b: XY,
    c: XY,
    d: XY,
    *,
    tol: float,
    eps: float,
) -> bool:
    """判断边 c-d 是否阻挡桥接线段 a-b（允许在 a/b 端点相接）。"""

    if _point_equals(c, a, tol) or _point_equals(c, b, tol):
        if _point_equals(d, a, tol) or _point_equals(d, b, tol):
            return False
        # 边从桥端点出发：仅当它穿过桥内部（共线重叠）时才阻挡。
        return (
            _point_on_segment(d, a, b, tol)
            and not _point_equals(d, a, tol)
            and not _point_equals(d, b, tol)
        )
    if _point_equals(d, a, tol) or _point_equals(d, b, tol):
        return (
            _point_on_segment(c, a, b, tol)
            and not _point_equals(c, a, tol)
            and not _point_equals(c, b, tol)
        )
    # c / d 落在桥线段内部（不含端点）视为阻挡（桥不能穿过其他顶点）。
    if _point_on_segment(c, a, b, tol) or _point_on_segment(d, a, b, tol):
        return True
    o1 = _cross(a, b, c)
    o2 = _cross(a, b, d)
    o3 = _cross(c, d, a)
    o4 = _cross(c, d, b)
    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    ):
        return True
    # 共线/近共线：桥端点落在边内部。
    return (
        _point_on_segment(a, c, d, tol)
        and not _point_equals(a, c, tol)
        and not _point_equals(a, d, tol)
    ) or (
        _point_on_segment(b, c, d, tol)
        and not _point_equals(b, c, tol)
        and not _point_equals(b, d, tol)
    )


def _bridge_holes(exterior: Ring, holes: Sequence[Ring]) -> list[XY]:
    """将孔洞按标准桥接法并入外环，得到弱简单多边形顶点序列。"""

    polygon: list[XY] = list(exterior)
    remaining = list(holes)
    xs = [p[0] for p in exterior] + [p[0] for hole in holes for p in hole]
    ys = [p[1] for p in exterior] + [p[1] for hole in holes for p in hole]
    scale = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    tol = max(1e-9, 1e-10 * scale)
    eps = max(1e-9, 1e-12 * scale * scale)

    while remaining:
        # 最右侧的孔洞优先桥接（标准 earcut 策略）。
        hole_index = max(
            range(len(remaining)),
            key=lambda idx: max(point[0] for point in remaining[idx]),
        )
        hole = remaining.pop(hole_index)
        hole_vertex_index = max(
            range(len(hole)),
            key=lambda idx: (hole[idx][0], hole[idx][1]),
        )
        hole_point = hole[hole_vertex_index]

        edges: list[tuple[XY, XY]] = []
        for index, current in enumerate(polygon):
            edges.append((current, polygon[(index + 1) % len(polygon)]))
        # 当前孔洞自身的边也必须参与阻挡检测：桥接必须从孔洞边界直接进入实体区域，
        # 不能先穿过当前孔洞内部（例如孔洞顶点到外环顶点的对角线穿过孔洞）。
        for other in [hole, *remaining]:
            for index, current in enumerate(other):
                edges.append((current, other[(index + 1) % len(other)]))

        best_index: int | None = None
        best_distance = math.inf
        fallback_index = 0
        fallback_distance = math.inf
        for index, candidate in enumerate(polygon):
            sx = candidate[0] - hole_point[0]
            sy = candidate[1] - hole_point[1]
            distance = sx * sx + sy * sy
            if distance < fallback_distance:
                fallback_distance = distance
                fallback_index = index
            if distance >= best_distance:
                continue
            blocked = False
            for c, d in edges:
                if _segment_blocks_bridge(hole_point, candidate, c, d, tol=tol, eps=eps):
                    blocked = True
                    break
            if not blocked:
                best_distance = distance
                best_index = index
        outer_index = fallback_index if best_index is None else best_index

        # O -> H -> 沿孔洞 CW 绕一圈回到 H -> O -> 继续外环。
        hole_sequence = (
            list(hole[hole_vertex_index:]) + list(hole[:hole_vertex_index]) + [hole_point]
        )
        polygon = polygon[: outer_index + 1] + hole_sequence + polygon[outer_index:]

    return polygon


def _clean_collinear(ring: list[XY], eps: float) -> list[XY]:
    cleaned = list(ring)
    changed = True
    guard = 0
    while changed and len(cleaned) > 3 and guard < len(ring) + 4:
        guard += 1
        changed = False
        count = len(cleaned)
        for index in range(count):
            prev = cleaned[(index - 1) % count]
            curr = cleaned[index]
            nxt = cleaned[(index + 1) % count]
            cross = _cross(prev, curr, nxt)
            if abs(cross) > eps:
                continue
            dot = (curr[0] - prev[0]) * (curr[0] - nxt[0]) + (curr[1] - prev[1]) * (
                curr[1] - nxt[1]
            )
            # 仅移除外环/孔环上严格位于相邻两点之间的冗余共线点。
            if dot < -eps or _point_equals(prev, nxt, eps**0.5):
                del cleaned[index]
                changed = True
                break
    return cleaned


def _point_in_triangle(p: XY, a: XY, b: XY, c: XY, eps: float) -> bool:
    if p[0] < min(a[0], b[0], c[0]) - eps or p[0] > max(a[0], b[0], c[0]) + eps:
        return False
    if p[1] < min(a[1], b[1], c[1]) - eps or p[1] > max(a[1], b[1], c[1]) + eps:
        return False
    # 仅严格内部算作阻挡：弱简单多边形（带桥接重复点/共线点）中，位于耳三角形
    # 边界上的点不阻止沿该边界切耳，从而避免所有凸点都被误判为“非耳”。
    return _cross(a, b, p) > eps and _cross(b, c, p) > eps and _cross(c, a, p) > eps


def _ear_clip(ring: Sequence[XY]) -> list[tuple[XY, XY, XY]]:
    """对逆时针弱简单多边形（可含桥接重复点）做耳切三角化。"""

    vertices = [p for p in ring]
    if len(vertices) < 3:
        return []
    xs = [p[0] for p in vertices]
    ys = [p[1] for p in vertices]
    scale = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    eps = max(1e-9, 1e-12 * scale * scale)
    vertices = _clean_collinear(vertices, eps)
    if len(vertices) < 3:
        return []
    if _signed_area(vertices) < 0:
        vertices.reverse()

    triangles: list[tuple[XY, XY, XY]] = []
    guard = 0
    max_guard = max(32, len(vertices) * len(vertices) * 4)
    while len(vertices) > 3 and guard < max_guard:
        guard += 1
        count = len(vertices)
        ear_index: int | None = None
        fallback_convex: int | None = None
        for index in range(count):
            a = vertices[(index - 1) % count]
            b = vertices[index]
            c = vertices[(index + 1) % count]
            area2 = _cross(a, b, c)
            if area2 <= eps:
                continue
            if fallback_convex is None:
                fallback_convex = index
            triangle_eps = max(eps, 1e-12 * max(scale, 1.0) * math.sqrt(max(area2, 0.0)))
            blocked = False
            for other_index, point in enumerate(vertices):
                if other_index in (index, (index - 1) % count, (index + 1) % count):
                    continue
                if (
                    _point_equals(point, a, triangle_eps)
                    or _point_equals(point, b, triangle_eps)
                    or _point_equals(point, c, triangle_eps)
                ):
                    continue
                if _point_in_triangle(point, a, b, c, triangle_eps):
                    blocked = True
                    break
            if not blocked:
                ear_index = index
                break
        if ear_index is None:
            # 数值退化保护：仅移除一个凸点，避免死循环（极少数含共线/自相交的脏数据）。
            ear_index = fallback_convex
        if ear_index is None:
            break
        a = vertices[(ear_index - 1) % count]
        b = vertices[ear_index]
        c = vertices[(ear_index + 1) % count]
        if _cross(a, b, c) > eps:
            triangles.append((a, b, c))
        del vertices[ear_index]

    if len(vertices) == 3 and _cross(vertices[0], vertices[1], vertices[2]) > eps:
        triangles.append((vertices[0], vertices[1], vertices[2]))
    return triangles


def _vertical_decomposition_triangulate(
    exterior: Ring, holes: Sequence[Ring]
) -> list[tuple[XY, XY, XY]]:
    """用垂直条带分解（even-odd 奇偶规则）三角化带孔多边形。

    在所有环顶点的 x 坐标处切分垂直条带；每个条带内没有顶点，多边形边界由
    若干条直线段组成。按条带中线处的 y 排序后两两配对（奇偶规则），每一对
    围成的凸梯形沿对角线切成两个逆时针三角形。该方法天然支持任意数量孔洞、
    凹多边形与任意环方向，且不依赖桥接/耳切等容易在弱简单多边形上退化的步骤。
    """

    rings = [exterior, *holes]
    edges: list[tuple[float, float, float, float]] = []
    xs_set: set[float] = set()
    ys: list[float] = []
    for ring in rings:
        count = len(ring)
        if count < 3:
            continue
        for index in range(count):
            x1, y1 = ring[index]
            x2, y2 = ring[(index + 1) % count]
            xs_set.add(x1)
            xs_set.add(x2)
            ys.extend((y1, y2))
            if x1 == x2:
                continue
            if x2 < x1:
                x1, x2, y1, y2 = x2, x1, y2, y1
            edges.append((x1, y1, x2, y2))
    if len(xs_set) < 2 or not edges:
        return []
    xs = sorted(xs_set)
    scale = max(xs[-1] - xs[0], max(ys) - min(ys), 1.0)
    eps = max(1e-9, 1e-12 * scale * scale)
    edges.sort(key=lambda edge: edge[0])

    active: list[tuple[float, float, float, float]] = []
    pointer = 0
    triangles: list[tuple[XY, XY, XY]] = []
    for slab_index in range(len(xs) - 1):
        xi = xs[slab_index]
        xj = xs[slab_index + 1]
        while pointer < len(edges) and edges[pointer][0] <= xi:
            active.append(edges[pointer])
            pointer += 1
        active = [edge for edge in active if edge[2] > xi]
        if not active:
            continue
        mid = (xi + xj) * 0.5
        crossings: list[tuple[float, float, float]] = []
        for x1, y1, x2, y2 in active:
            dx = x2 - x1
            slope = (y2 - y1) / dx
            ym = y1 + slope * (mid - x1)
            yl = y1 + slope * (xi - x1)
            yr = y1 + slope * (xj - x1)
            crossings.append((ym, yl, yr))
        crossings.sort(key=lambda crossing: crossing[0])
        pair_count = len(crossings) // 2
        for pair_index in range(pair_count):
            _, bottom_left_y, bottom_right_y = crossings[pair_index * 2]
            _, top_left_y, top_right_y = crossings[pair_index * 2 + 1]
            bottom_left = (xi, bottom_left_y)
            bottom_right = (xj, bottom_right_y)
            top_right = (xj, top_right_y)
            top_left = (xi, top_left_y)
            for a, b, c in (
                (bottom_left, bottom_right, top_left),
                (bottom_right, top_right, top_left),
            ):
                area2 = _cross(a, b, c)
                if area2 > eps:
                    triangles.append((a, b, c))
                elif area2 < -eps:
                    # 理论上不会出现；保持输出 CCW 约定。
                    triangles.append((a, c, b))
    return triangles


def triangulate_polygon_with_holes(
    exterior: Ring, holes: Sequence[Ring] = ()
) -> list[tuple[XY, XY, XY]]:
    """三角化带孔多边形；返回 CCW（XY 平面法线 +Z）三角形顶点三元组。

    优先使用桥接 + 耳切（产生最少的 ``n + 2h - 2`` 个三角形，常见矩形/带孔矩形
    结果简洁）；仅当耳切结果通过面积与三角形数双重校验失败时，回退到对任意
    凹多边形/多孔洞都稳健的垂直条带分解。
    """

    if len(exterior) < 3:
        return []
    expected_area = abs(_signed_area(exterior)) - sum(abs(_signed_area(hole)) for hole in holes)
    expected_count = len(exterior) + sum(len(hole) for hole in holes) + 2 * len(holes) - 2
    if expected_area > 0 and expected_count > 0:
        try:
            candidate = (
                _ear_clip(exterior) if not holes else _ear_clip(_bridge_holes(exterior, holes))
            )
        except (IndexError, ValueError):  # pragma: no cover - 病态输入保护
            candidate = []
        if len(candidate) == expected_count and all(_cross(*tri) > 0 for tri in candidate):
            candidate_area = sum(_cross(*tri) / 2.0 for tri in candidate)
            if abs(candidate_area - expected_area) <= 1e-6 * max(1.0, expected_area):
                return candidate
    return _vertical_decomposition_triangulate(exterior, holes)


# ---------------------------------------------------------------------------
# 白模几何构建
# ---------------------------------------------------------------------------


def _ring_lonlat_bbox(rings: Sequence[Any]) -> tuple[float, float, float, float] | None:
    min_lng = math.inf
    min_lat = math.inf
    max_lng = -math.inf
    max_lat = -math.inf
    for ring in rings:
        for coordinate in ring:
            if not isinstance(coordinate, (list, tuple)) or len(coordinate) < 2:
                continue
            lng = _finite_number(coordinate[0])
            lat = _finite_number(coordinate[1])
            if lng is None or lat is None:
                continue
            min_lng = min(min_lng, lng)
            min_lat = min(min_lat, lat)
            max_lng = max(max_lng, lng)
            max_lat = max(max_lat, lat)
    if not all(math.isfinite(value) for value in (min_lng, min_lat, max_lng, max_lat)):
        return None
    return (min_lng, min_lat, max_lng, max_lat)


def _project_ring(
    coordinates: Any,
    projector: _EnuProjector,
) -> list[XY] | None:
    if not isinstance(coordinates, (list, tuple)):
        return None
    projected: list[XY] = []
    for coordinate in coordinates:
        if not isinstance(coordinate, (list, tuple)) or len(coordinate) < 2:
            return None
        lng = _finite_number(coordinate[0])
        lat = _finite_number(coordinate[1])
        if lng is None or lat is None or not -90.0 <= lat <= 90.0:
            return None
        projected.append(projector.project(lng, lat))
    return projected


@dataclass(slots=True)
class _MeshFeature:
    properties: dict[str, Any]
    positions: list[tuple[float, float, float]]
    normals: list[tuple[float, float, float]]
    batch_ids: list[int]
    triangle_count: int
    lonlat_bbox: tuple[float, float, float, float]
    base_height: float
    top_height: float
    min_z: float
    max_z: float
    height: float


def _ring_edges(ring: Ring) -> list[tuple[XY, XY]]:
    return [(ring[index], ring[(index + 1) % len(ring)]) for index in range(len(ring))]


def _build_feature_mesh(
    feature: ExtrudeFeature,
    projector: _EnuProjector,
    warnings: list[str],
) -> tuple[_MeshFeature | None, int]:
    """投影 + 三角化 + 拉伸；返回 (网格, 跳过的无效面数)。"""

    skipped_polygons = 0
    normalised: list[tuple[Ring, list[Ring]]] = []
    raw_polygons = feature.polygons
    if not isinstance(raw_polygons, (list, tuple)):
        return None, 1
    for polygon in raw_polygons:
        if not isinstance(polygon, (list, tuple)) or not polygon:
            skipped_polygons += 1
            continue
        exterior_projected = _project_ring(polygon[0], projector)
        exterior = (
            _normalise_exterior(exterior_projected) if exterior_projected is not None else None
        )
        if exterior is None:
            skipped_polygons += 1
            continue
        holes: list[Ring] = []
        for raw_hole in polygon[1:]:
            hole_projected = _project_ring(raw_hole, projector)
            hole = _normalise_hole(hole_projected) if hole_projected is not None else None
            if hole is None:
                if len(warnings) < 20:
                    warnings.append("已忽略无效/退化的孔洞环")
                continue
            holes.append(hole)
        normalised.append((exterior, holes))

    if not normalised:
        return None, max(1, skipped_polygons)

    base = float(feature.base_height)
    top = float(feature.top_height)
    if not math.isfinite(base) or not math.isfinite(top) or top < base:
        raise ExtrusionError("要素高程非法：top_height 必须 >= base_height 且有限")

    positions: list[tuple[float, float, float]] = []
    normals: list[tuple[float, float, float]] = []
    batch_ids: list[int] = []
    triangle_count = 0

    def emit(
        p0: XY,
        p1: XY,
        p2: XY,
        z: float,
        normal: tuple[float, float, float],
    ) -> None:
        nonlocal triangle_count
        positions.extend(((p0[0], p0[1], z), (p1[0], p1[1], z), (p2[0], p2[1], z)))
        normals.extend((normal, normal, normal))
        batch_ids.extend((0, 0, 0))
        triangle_count += 1

    for exterior, holes in normalised:
        cap_triangles = triangulate_polygon_with_holes(exterior, holes)
        if not cap_triangles:
            skipped_polygons += 1
            if len(warnings) < 20:
                warnings.append("已跳过无法三角化的面（可能存在自相交或退化几何）")
            continue
        for a, b, c in cap_triangles:
            # 顶面（CCW，法线 +Z）
            emit(a, b, c, top, (0.0, 0.0, 1.0))
            # 底面（反向绕序，法线 -Z）
            emit(a, c, b, base, (0.0, 0.0, -1.0))

        height = top - base
        if height > 0.0:
            for ring in (exterior, *holes):
                for p, q in _ring_edges(ring):
                    dx = q[0] - p[0]
                    dy = q[1] - p[1]
                    length = math.hypot(dx, dy)
                    if length <= 0.0:
                        continue
                    # 外环 CCW / 孔环 CW 时，该法线均指向实体外侧。
                    normal = (dy / length, -dx / length, 0.0)
                    b0 = (p[0], p[1], base)
                    b1 = (q[0], q[1], base)
                    t1 = (q[0], q[1], top)
                    t0 = (p[0], p[1], top)
                    # 两个三角形共享同一平面法线；先发 b0,b1,t1，再发 b0,t1,t0。
                    positions.extend((b0, b1, t1, b0, t1, t0))
                    normals.extend((normal, normal, normal, normal, normal, normal))
                    batch_ids.extend((0, 0, 0, 0, 0, 0))
                    triangle_count += 2

    if triangle_count == 0:
        return None, max(1, skipped_polygons)

    rings_for_bbox = [
        rings for polygon in raw_polygons for rings in polygon if isinstance(polygon, (list, tuple))
    ]
    lonlat_bbox = _ring_lonlat_bbox(
        [polygon[0] for polygon in raw_polygons if isinstance(polygon, (list, tuple)) and polygon]
    )
    if lonlat_bbox is None:
        lonlat_bbox = _ring_lonlat_bbox(rings_for_bbox)
    if lonlat_bbox is None:
        return None, max(1, skipped_polygons)

    mesh = _MeshFeature(
        properties=dict(feature.properties),
        positions=positions,
        normals=normals,
        batch_ids=batch_ids,
        triangle_count=triangle_count,
        lonlat_bbox=lonlat_bbox,
        base_height=base,
        top_height=top,
        min_z=min(base, top),
        max_z=max(base, top),
        height=max(0.0, top - base),
    )
    return mesh, skipped_polygons


# ---------------------------------------------------------------------------
# glTF 2.0 GLB / b3dm / tileset
# ---------------------------------------------------------------------------


def _pad_to(data: bytes, alignment: int, fill: bytes = b" ") -> bytes:
    remainder = len(data) % alignment
    if remainder == 0:
        return data
    return data + fill * (alignment - remainder)


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


def build_glb(
    *,
    positions: Sequence[tuple[float, float, float]],
    normals: Sequence[tuple[float, float, float]],
    batch_ids: Sequence[int],
    indices: Sequence[int],
    color: tuple[float, float, float],
) -> bytes:
    """构建仅含三角网格的 glTF 2.0 二进制（Z-up 局部 ENU 坐标）。"""

    if not positions or len(positions) != len(normals) or len(positions) != len(batch_ids):
        raise ExtrusionError("vertices/normals/batch_ids 数量不匹配或为空")
    if not indices or len(indices) % 3 != 0:
        raise ExtrusionError("索引数量非法")
    if any(not 0 <= batch_id <= 0xFFFF for batch_id in batch_ids):
        raise ExtrusionError("_BATCHID 超出 UNSIGNED_SHORT 范围")

    pos_flat = [component for vertex in positions for component in vertex]
    norm_flat = [component for vertex in normals for component in vertex]
    position_bytes = struct.pack(f"<{len(pos_flat)}f", *pos_flat)
    normal_bytes = struct.pack(f"<{len(norm_flat)}f", *norm_flat)
    batch_bytes = struct.pack(f"<{len(batch_ids)}H", *batch_ids)
    index_bytes = struct.pack(f"<{len(indices)}I", *indices)

    blob = bytearray()

    def add_view(data: bytes, target: int) -> dict[str, int]:
        while len(blob) % 4:
            blob.append(0)
        offset = len(blob)
        blob.extend(data)
        return {"buffer": 0, "byteOffset": offset, "byteLength": len(data), "target": target}

    view_positions = add_view(position_bytes, 34962)
    view_normals = add_view(normal_bytes, 34962)
    view_batch = add_view(batch_bytes, 34962)
    view_indices = add_view(index_bytes, 34963)

    xs = [v[0] for v in positions]
    ys = [v[1] for v in positions]
    zs = [v[2] for v in positions]
    gltf = {
        "asset": {"version": "2.0", "generator": "gis-processor extrude_3dtiles"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "extruded-white-model"}],
        "meshes": [
            {
                "name": "extruded-white-model",
                "primitives": [
                    {
                        "attributes": {"POSITION": 0, "NORMAL": 1, "_BATCHID": 2},
                        "indices": 3,
                        "material": 0,
                        "mode": 4,
                    }
                ],
            }
        ],
        "materials": [
            {
                "name": "white-model",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [
                        float(color[0]),
                        float(color[1]),
                        float(color[2]),
                        1.0,
                    ],
                    "metallicFactor": 0.0,
                    "roughnessFactor": 0.85,
                },
                "doubleSided": True,
            }
        ],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [view_positions, view_normals, view_batch, view_indices],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(positions),
                "type": "VEC3",
                "min": [min(xs), min(ys), min(zs)],
                "max": [max(xs), max(ys), max(zs)],
            },
            {
                "bufferView": 1,
                "componentType": 5126,
                "count": len(normals),
                "type": "VEC3",
            },
            {
                "bufferView": 2,
                "componentType": 5123,
                "count": len(batch_ids),
                "type": "SCALAR",
            },
            {
                "bufferView": 3,
                "componentType": 5125,
                "count": len(indices),
                "type": "SCALAR",
            },
        ],
    }
    json_chunk = _pad_to(_json_bytes(gltf), 4, b" ")
    bin_chunk = _pad_to(bytes(blob), 4, b"\x00")
    total_length = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    header = struct.pack("<4sII", b"glTF", 2, total_length)
    json_header = struct.pack("<I4s", len(json_chunk), b"JSON")
    bin_header = struct.pack("<I4s", len(bin_chunk), b"BIN\x00")
    return header + json_header + json_chunk + bin_header + bin_chunk


def build_b3dm(
    *,
    positions: Sequence[tuple[float, float, float]],
    normals: Sequence[tuple[float, float, float]],
    batch_ids: Sequence[int],
    indices: Sequence[int],
    batch_length: int,
    batch_table: Mapping[str, Sequence[Any]],
    color: tuple[float, float, float],
) -> bytes:
    """构建带 Feature/Batch Table 的 b3dm（内嵌 glTF 2.0 GLB）。"""

    if batch_length <= 0:
        raise ExtrusionError("BATCH_LENGTH 必须为正整数")
    for name, values in batch_table.items():
        if not isinstance(name, str) or len(values) != batch_length:
            raise ExtrusionError(f"Batch Table 属性 {name!r} 长度与要素数不一致")

    feature_table = _pad_to(_json_bytes({"BATCH_LENGTH": batch_length}), 8, b" ")
    batch_json = _json_bytes(batch_table)
    # 让 28 + ft_len + bt_len 为 8 的倍数：glTF 二进制从 8 字节边界开始。
    batch_target = ((len(batch_json) + 7) // 8) * 8 + 4
    while (28 + len(feature_table) + batch_target) % 8 != 0:
        batch_target += 1
    batch_bytes = batch_json + b" " * (batch_target - len(batch_json))

    glb = build_glb(
        positions=positions,
        normals=normals,
        batch_ids=batch_ids,
        indices=indices,
        color=color,
    )
    total = 28 + len(feature_table) + len(batch_bytes) + len(glb)
    header = struct.pack(
        "<4sIIIIII",
        b"b3dm",
        1,
        total,
        len(feature_table),
        0,
        len(batch_bytes),
        0,
    )
    return header + feature_table + batch_bytes + glb


def _pad_hex_color(color: tuple[float, float, float]) -> tuple[float, float, float]:
    return (float(color[0]), float(color[1]), float(color[2]))


def _region(
    west: float,
    south: float,
    east: float,
    north: float,
    min_height: float,
    max_height: float,
) -> list[float]:
    return [
        math.radians(west),
        math.radians(south),
        math.radians(east),
        math.radians(north),
        float(min_height),
        float(max_height),
    ]


def _union_bbox(
    boxes: Sequence[tuple[float, float, float, float]],
) -> tuple[float, float, float, float]:
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _build_batch_table(
    chunk: Sequence[_MeshFeature],
    *,
    all_keys: Sequence[str],
) -> dict[str, list[Any]]:
    table: dict[str, list[Any]] = {}
    for key in all_keys:
        table[key] = [feature.properties.get(key) for feature in chunk]
    return table


def _batch_keys(features: Sequence[_MeshFeature]) -> list[str]:
    keys: list[str] = []
    seen: set[str] = set()
    for feature in features:
        for key in feature.properties:
            if key in seen:
                continue
            seen.add(key)
            keys.append(key)
    return keys


def build_extrusion_package(
    features: Sequence[ExtrudeFeature],
    *,
    origin_lng: float,
    origin_lat: float,
    color: tuple[float, float, float] = (226 / 255, 232 / 255, 240 / 255),
    max_features_per_tile: int = DEFAULT_MAX_FEATURES_PER_TILE,
    max_triangles_per_tile: int = DEFAULT_MAX_TRIANGLES_PER_TILE,
    cancel_check: Callable[[], None] | None = None,
) -> ExtrusionResult:
    """构建完整白模 3D Tiles 包（tileset.json + 分块 .b3dm），仅返回内存字节。"""

    if not features:
        raise ExtrusionError("没有可挤出的有效面要素")
    if max_features_per_tile <= 0 or max_triangles_per_tile <= 0:
        raise ExtrusionError("分块上限必须为正整数")
    origin_lng = float(origin_lng)
    origin_lat = float(origin_lat)
    if not (math.isfinite(origin_lng) and math.isfinite(origin_lat)):
        raise ExtrusionError("ENU 原点经纬度非法")

    projector = _EnuProjector(origin_lng, origin_lat)
    warnings: list[str] = []
    meshes: list[_MeshFeature] = []
    skipped_features = 0
    skipped_polygons = 0
    for index, feature in enumerate(features):
        if cancel_check is not None and index % 8 == 0:
            cancel_check()
        mesh, skipped = _build_feature_mesh(feature, projector, warnings)
        skipped_polygons += skipped
        if mesh is None:
            skipped_features += 1
            continue
        meshes.append(mesh)
    if not meshes:
        raise ExtrusionError("没有可挤出的有效面要素（几何无效或退化）")
    if cancel_check is not None:
        cancel_check()

    all_keys = _batch_keys(meshes)
    chunks: list[list[_MeshFeature]] = []
    current: list[_MeshFeature] = []
    current_triangles = 0
    for mesh in meshes:
        if current and (
            len(current) >= max_features_per_tile
            or current_triangles + mesh.triangle_count > max_triangles_per_tile
        ):
            chunks.append(current)
            current = []
            current_triangles = 0
        current.append(mesh)
        current_triangles += mesh.triangle_count
    if current:
        chunks.append(current)

    files: dict[str, bytes] = {}
    child_tiles: list[dict[str, Any]] = []
    total_triangles = 0
    total_vertices = 0
    chunk_feature_counts: list[int] = []
    for tile_index, chunk in enumerate(chunks):
        if cancel_check is not None:
            cancel_check()
        positions: list[tuple[float, float, float]] = []
        normals: list[tuple[float, float, float]] = []
        batch_ids: list[int] = []
        for batch_id, mesh in enumerate(chunk):
            positions.extend(mesh.positions)
            normals.extend(mesh.normals)
            batch_ids.extend([batch_id] * len(mesh.positions))
            total_triangles += mesh.triangle_count
            total_vertices += len(mesh.positions)
        if len(positions) > 0:
            indices = list(range(len(positions)))
            batch_table = _build_batch_table(chunk, all_keys=all_keys)
            b3dm = build_b3dm(
                positions=positions,
                normals=normals,
                batch_ids=batch_ids,
                indices=indices,
                batch_length=len(chunk),
                batch_table=batch_table,
                color=_pad_hex_color(color),
            )
        else:  # pragma: no cover - 构建器保证每个要素至少 2 个三角形
            raise ExtrusionError("分块没有顶点")
        uri = f"tiles/{tile_index}.b3dm"
        files[uri] = b3dm
        chunk_bbox = _union_bbox([mesh.lonlat_bbox for mesh in chunk])
        chunk_min_z = min(mesh.min_z for mesh in chunk)
        chunk_max_z = max(mesh.max_z for mesh in chunk)
        child_tiles.append(
            {
                "boundingVolume": {
                    "region": _region(
                        chunk_bbox[0],
                        chunk_bbox[1],
                        chunk_bbox[2],
                        chunk_bbox[3],
                        chunk_min_z,
                        chunk_max_z,
                    )
                },
                "geometricError": 0.0,
                "refine": "ADD",
                "content": {"uri": uri},
            }
        )
        chunk_feature_counts.append(len(chunk))

    bbox = _union_bbox([mesh.lonlat_bbox for mesh in meshes])
    min_height = min(mesh.height for mesh in meshes)
    max_height = max(mesh.height for mesh in meshes)
    min_base = min(mesh.base_height for mesh in meshes)
    max_base = max(mesh.base_height for mesh in meshes)
    # 绝对高程极值按所有要素的底面/顶面范围计算（base 可能高于 top？不会，top>=base）。
    min_elevation = min(m.min_z for m in meshes)
    max_elevation = max(m.max_z for m in meshes)
    root_error = 0.0 if len(chunks) == 1 else max(1.0, max_elevation - min_elevation)
    transform = enu_to_ecef_transform(origin_lng, origin_lat, 0.0)
    root_region = _region(
        bbox[0],
        bbox[1],
        bbox[2],
        bbox[3],
        min_elevation,
        max_elevation,
    )
    root: dict[str, Any] = {
        "transform": transform,
        "boundingVolume": {"region": root_region},
        "geometricError": root_error,
        "refine": "ADD",
    }
    if len(chunks) == 1:
        root["content"] = {"uri": "tiles/0.b3dm"}
    else:
        root["children"] = child_tiles
    tileset: dict[str, Any] = {
        "asset": {"version": "1.0", "gltfUpAxis": "Z"},
        "geometricError": root_error,
        "root": root,
    }
    files = {
        "tileset.json": (json.dumps(tileset, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        **files,
    }
    total_bytes = sum(len(data) for data in files.values())
    return ExtrusionResult(
        files=files,
        tileset=tileset,
        feature_count=len(meshes),
        triangle_count=total_triangles,
        vertex_count=total_vertices,
        tile_count=len(chunks),
        total_bytes=total_bytes,
        bbox=bbox,
        min_height=min_height,
        max_height=max_height,
        min_base_height=min_base,
        max_base_height=max_base,
        min_elevation=min_elevation,
        max_elevation=max_elevation,
        skipped_feature_count=skipped_features,
        skipped_polygon_count=skipped_polygons,
        warnings=tuple(dict.fromkeys(warnings)),
        origin_lng=origin_lng,
        origin_lat=origin_lat,
        origin_alt=0.0,
        geometric_error=root_error,
        chunk_feature_counts=tuple(chunk_feature_counts),
    )


def build_extrusion_package_streaming(
    features: Iterable[ExtrudeFeature],
    *,
    output_dir: Path,
    origin_lng: float,
    origin_lat: float,
    color: tuple[float, float, float] = (226 / 255, 232 / 255, 240 / 255),
    max_features_per_tile: int = DEFAULT_MAX_FEATURES_PER_TILE,
    max_triangles_per_tile: int = DEFAULT_MAX_TRIANGLES_PER_TILE,
    batch_keys: Sequence[str] | None = None,
    total_features_hint: int | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> StreamingExtrusionResult:
    """流式构建白模 3D Tiles 包：边三角化边按块写盘释放内存，适合超大规模建筑面。"""

    if max_features_per_tile <= 0 or max_triangles_per_tile <= 0:
        raise ExtrusionError("分块上限必须为正整数")
    origin_lng = float(origin_lng)
    origin_lat = float(origin_lat)
    if not (math.isfinite(origin_lng) and math.isfinite(origin_lat)):
        raise ExtrusionError("ENU 原点经纬度非法")

    tiles_dir = output_dir / "tiles"
    tiles_dir.mkdir(parents=True, exist_ok=True)
    color_hex = _pad_hex_color(color)
    base_keys = list(batch_keys) if batch_keys else []

    projector = _EnuProjector(origin_lng, origin_lat)
    warnings: list[str] = []
    skipped_features = 0
    skipped_polygons = 0
    feature_count = 0
    total_triangles = 0
    total_vertices = 0
    total_bytes = 0
    min_lng = math.inf
    min_lat = math.inf
    max_lng = -math.inf
    max_lat = -math.inf
    min_height = math.inf
    max_height = -math.inf
    min_base = math.inf
    max_base = -math.inf
    min_elevation = math.inf
    max_elevation = -math.inf

    child_tiles: list[dict[str, Any]] = []
    chunk_feature_counts: list[int] = []
    current: list[_MeshFeature] = []
    current_triangles = 0

    def flush_chunk() -> None:
        nonlocal total_triangles, total_vertices, total_bytes, current, current_triangles
        if not current:
            return
        if cancel_check is not None:
            cancel_check()
        tile_index = len(chunk_feature_counts)
        positions: list[tuple[float, float, float]] = []
        normals: list[tuple[float, float, float]] = []
        batch_ids: list[int] = []
        for batch_id, mesh in enumerate(current):
            positions.extend(mesh.positions)
            normals.extend(mesh.normals)
            batch_ids.extend([batch_id] * len(mesh.positions))
            total_triangles += mesh.triangle_count
            total_vertices += len(mesh.positions)
        if not positions:  # pragma: no cover - 构建器保证每个要素至少 2 个三角形
            raise ExtrusionError("分块没有顶点")
        chunk_keys = list(dict.fromkeys([*base_keys, *_batch_keys(current)]))
        batch_table = _build_batch_table(current, all_keys=chunk_keys)
        b3dm = build_b3dm(
            positions=positions,
            normals=normals,
            batch_ids=batch_ids,
            indices=list(range(len(positions))),
            batch_length=len(current),
            batch_table=batch_table,
            color=color_hex,
        )
        uri = f"tiles/{tile_index}.b3dm"
        (tiles_dir / f"{tile_index}.b3dm").write_bytes(b3dm)
        total_bytes += len(b3dm)
        chunk_bbox = _union_bbox([mesh.lonlat_bbox for mesh in current])
        chunk_min_z = min(mesh.min_z for mesh in current)
        chunk_max_z = max(mesh.max_z for mesh in current)
        child_tiles.append(
            {
                "boundingVolume": {
                    "region": _region(
                        chunk_bbox[0],
                        chunk_bbox[1],
                        chunk_bbox[2],
                        chunk_bbox[3],
                        chunk_min_z,
                        chunk_max_z,
                    )
                },
                "geometricError": 0.0,
                "refine": "ADD",
                "content": {"uri": uri},
            }
        )
        chunk_feature_counts.append(len(current))
        current = []
        current_triangles = 0

    processed = 0
    for index, feature in enumerate(features):
        processed = index + 1
        if cancel_check is not None and index % 8 == 0:
            cancel_check()
        mesh, skipped = _build_feature_mesh(feature, projector, warnings)
        skipped_polygons += skipped
        if mesh is None:
            skipped_features += 1
        else:
            if current and (
                len(current) >= max_features_per_tile
                or current_triangles + mesh.triangle_count > max_triangles_per_tile
            ):
                flush_chunk()
            current.append(mesh)
            current_triangles += mesh.triangle_count
            feature_count += 1
            west, south, east, north = mesh.lonlat_bbox
            min_lng = min(min_lng, west)
            min_lat = min(min_lat, south)
            max_lng = max(max_lng, east)
            max_lat = max(max_lat, north)
            min_height = min(min_height, mesh.height)
            max_height = max(max_height, mesh.height)
            min_base = min(min_base, mesh.base_height)
            max_base = max(max_base, mesh.base_height)
            min_elevation = min(min_elevation, mesh.min_z)
            max_elevation = max(max_elevation, mesh.max_z)
        if progress_callback is not None and processed % 500 == 0:
            progress_callback(processed, total_features_hint or processed)

    flush_chunk()
    if feature_count == 0:
        raise ExtrusionError("没有可挤出的有效面要素（几何无效或退化）")
    if progress_callback is not None:
        progress_callback(processed, total_features_hint or processed)
    if cancel_check is not None:
        cancel_check()

    bbox = (min_lng, min_lat, max_lng, max_lat)
    tile_count = len(chunk_feature_counts)
    root_error = 0.0 if tile_count == 1 else max(1.0, max_elevation - min_elevation)
    transform = enu_to_ecef_transform(origin_lng, origin_lat, 0.0)
    root_region = _region(bbox[0], bbox[1], bbox[2], bbox[3], min_elevation, max_elevation)
    root: dict[str, Any] = {
        "transform": transform,
        "boundingVolume": {"region": root_region},
        "geometricError": root_error,
        "refine": "ADD",
    }
    if tile_count == 1:
        root["content"] = {"uri": "tiles/0.b3dm"}
    else:
        root["children"] = child_tiles
    tileset: dict[str, Any] = {
        "asset": {"version": "1.0", "gltfUpAxis": "Z"},
        "geometricError": root_error,
        "root": root,
    }
    tileset_bytes = (json.dumps(tileset, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    (output_dir / "tileset.json").write_bytes(tileset_bytes)
    total_bytes += len(tileset_bytes)
    return StreamingExtrusionResult(
        file_count=tile_count + 1,
        tileset=tileset,
        feature_count=feature_count,
        triangle_count=total_triangles,
        vertex_count=total_vertices,
        tile_count=tile_count,
        total_bytes=total_bytes,
        bbox=bbox,
        min_height=min_height,
        max_height=max_height,
        min_base_height=min_base,
        max_base_height=max_base,
        min_elevation=min_elevation,
        max_elevation=max_elevation,
        skipped_feature_count=skipped_features,
        skipped_polygon_count=skipped_polygons,
        warnings=tuple(dict.fromkeys(warnings)),
        origin_lng=origin_lng,
        origin_lat=origin_lat,
        origin_alt=0.0,
        geometric_error=root_error,
        chunk_feature_counts=tuple(chunk_feature_counts),
    )


__all__ = [
    "DEFAULT_MAX_FEATURES_PER_TILE",
    "DEFAULT_MAX_TRIANGLES_PER_TILE",
    "ExtrudeFeature",
    "ExtrusionError",
    "ExtrusionResult",
    "StreamingExtrusionResult",
    "build_b3dm",
    "build_extrusion_package",
    "build_extrusion_package_streaming",
    "build_glb",
    "triangulate_polygon_with_holes",
]
