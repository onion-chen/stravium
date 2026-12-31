"""``toolbox_white_model_3dtiles`` 的纯算法辅助模块（无 IO/数据库/存储依赖）。

职责：

- 解析 WGS84 GeoJSON（FeatureCollection / Feature / Polygon / MultiPolygon /
  GeometryCollection）为待挤出的面要素，校验坐标范围并统计跳过数量；
- 按 ``heightField`` / ``baseHeightField`` / ``heightScale`` / ``defaultHeight``
  计算每个要素的绝对高程与属性（``keepAttributes=false`` 时不保留属性）；
- 调用 :mod:`gis_processor.handlers.extrude_mesh` 组装 ``tileset.json`` 与
  ``tiles/*.b3dm``。``lodLevels=1`` 时直接使用 extrude_mesh 的平铺瓦片；
  ``lodLevels>1`` 时构建 HLOD 树：上层瓦片使用要素外接矩形包围盒代理几何
  （按同高拉伸、不含属性），最细层使用原始轮廓与属性（近似实现，见 warnings）；
- 所有产物仅返回内存字节，写盘/注册/回写由 Handler 与工具箱基座负责。

安全约束：坐标仅接受有限 WGS84 数值（经度 [-180, 180]、纬度 [-90, 90]），
不读取任何外部资源，也不接受 ``/vsi*`` 等虚拟路径。
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from gis_processor.handlers.extrude_mesh import (
    DEFAULT_MAX_FEATURES_PER_TILE,
    DEFAULT_MAX_TRIANGLES_PER_TILE,
    ExtrudeFeature,
    ExtrusionError,
    build_extrusion_package,
)
from gis_processor.handlers.model3d import enu_to_ecef_transform

#: 输入矢量候选扩展名优先级（目录/多文件时优先使用靠前的格式）。
VECTOR_SUFFIX_PRIORITY: tuple[str, ...] = (".gpkg", ".geojson", ".shp", ".json")
#: 不进入 Batch Table 的系统字段。
SYSTEM_PROPERTIES: frozenset[str] = frozenset({"geom", "ogc_fid"})
_WGS84_A = 6378137.0


class WhiteModelError(ValueError):
    """输入矢量/高度字段无法生成白模（由 Handler 转为中文 ``HandlerError``）。"""


@dataclass(frozen=True, slots=True)
class RawPolygonFeature:
    """一个已通过结构校验的面要素（坐标仍为 GeoJSON 原始嵌套列表）。"""

    polygons: list[Any]
    properties: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ParsedVector:
    """GeoJSON 解析结果与非面要素统计。"""

    features: tuple[RawPolygonFeature, ...]
    skipped_non_polygon: int = 0
    skipped_invalid_geometry: int = 0


@dataclass(frozen=True, slots=True)
class FeatureBuildOutcome:
    """高度字段解析后的挤出要素与统计。"""

    features: tuple[ExtrudeFeature, ...]
    fallback_height_count: int
    fallback_base_count: int
    height_field_present: bool
    base_field_present: bool


@dataclass(frozen=True, slots=True)
class WhiteModelPackage:
    """一次白模 3D Tiles 构建的全部内存产物与统计。"""

    files: dict[str, bytes]
    tileset: dict[str, Any]
    feature_count: int
    triangle_count: int
    vertex_count: int
    tile_count: int
    proxy_triangle_count: int
    proxy_vertex_count: int
    bbox: tuple[float, float, float, float]
    min_height: float
    max_height: float
    min_base_height: float
    max_base_height: float
    min_elevation: float
    max_elevation: float
    origin_lng: float
    origin_lat: float
    geometric_error: float
    lod_levels: int
    achieved_lod_levels: int
    skipped_feature_count: int
    skipped_polygon_count: int
    warnings: tuple[str, ...]
    chunk_feature_counts: tuple[int, ...] = field(default_factory=tuple)
    keep_attributes: bool = True

    @property
    def total_bytes(self) -> int:
        return sum(len(data) for data in self.files.values())


# ---------------------------------------------------------------------------
# GeoJSON 解析
# ---------------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _valid_ring(ring: Any) -> bool:
    """校验单个环：至少 3 个位置，每个位置为有限 WGS84 经纬度。"""

    if not isinstance(ring, (list, tuple)) or len(ring) < 3:
        return False
    for position in ring:
        if not isinstance(position, (list, tuple)) or len(position) < 2:
            return False
        lng, lat = position[0], position[1]
        if not (_is_number(lng) and _is_number(lat)):
            return False
        lng_value, lat_value = float(lng), float(lat)
        if not (math.isfinite(lng_value) and math.isfinite(lat_value)):
            return False
        if not (-180.0 <= lng_value <= 180.0 and -90.0 <= lat_value <= 90.0):
            return False
    return True


def _valid_polygon(polygon: Any) -> bool:
    if not isinstance(polygon, (list, tuple)) or not polygon:
        return False
    return all(_valid_ring(ring) for ring in polygon)


def _geometry_polygons(geometry: Any) -> tuple[list[Any] | None, str]:
    """把几何体归一为 ``[polygon][ring][vertex]``；返回 (polygons, 状态)。

    状态为 ``"ok"`` / ``"non_polygon"`` / ``"invalid"``；GeometryCollection 中
    只要包含面几何即提取全部面，不含面则视为非面几何。
    """

    if not isinstance(geometry, Mapping):
        return None, "non_polygon"
    geometry_type = geometry.get("type")
    if geometry_type == "Polygon":
        coordinates = geometry.get("coordinates")
        if not _valid_polygon(coordinates):
            return None, "invalid"
        return [coordinates], "ok"
    if geometry_type == "MultiPolygon":
        coordinates = geometry.get("coordinates")
        if not isinstance(coordinates, (list, tuple)) or not coordinates:
            return None, "invalid"
        if not all(_valid_polygon(polygon) for polygon in coordinates):
            return None, "invalid"
        return list(coordinates), "ok"
    if geometry_type == "GeometryCollection":
        geometries = geometry.get("geometries")
        if not isinstance(geometries, (list, tuple)) or not geometries:
            return None, "non_polygon"
        polygons: list[Any] = []
        saw_polygon = False
        for item in geometries:
            nested, status = _geometry_polygons(item)
            if status == "invalid":
                return None, "invalid"
            if status == "ok" and nested:
                saw_polygon = True
                polygons.extend(nested)
        if not saw_polygon:
            return None, "non_polygon"
        return polygons, "ok"
    return None, "non_polygon"


def _coerce_geojson_payload(payload: Any) -> tuple[list[Any], str]:
    """把顶层 GeoJSON 文档归一为 Feature 列表。"""

    if isinstance(payload, Mapping):
        kind = payload.get("type")
        if kind == "FeatureCollection":
            features = payload.get("features")
            if not isinstance(features, (list, tuple)):
                raise WhiteModelError("GeoJSON FeatureCollection 缺少 features 数组")
            return list(features), "FeatureCollection"
        if kind == "Feature":
            return [payload], "Feature"
        if kind in ("Polygon", "MultiPolygon", "GeometryCollection"):
            return [{"type": "Feature", "geometry": payload, "properties": {}}], str(kind)
        raise WhiteModelError(
            "不是受支持的 GeoJSON：顶层需为 FeatureCollection / Feature / Polygon / "
            "MultiPolygon / GeometryCollection"
        )
    if isinstance(payload, (list, tuple)):
        return list(payload), "FeatureArray"
    raise WhiteModelError("不是受支持的 GeoJSON：顶层需为 JSON 对象或 Feature 数组")


def parse_geojson_payload(payload: Any) -> ParsedVector:
    """解析已反序列化的 GeoJSON，提取面要素并统计跳过数量。"""

    raw_features, _kind = _coerce_geojson_payload(payload)
    features: list[RawPolygonFeature] = []
    skipped_non_polygon = 0
    skipped_invalid = 0
    for item in raw_features:
        if not isinstance(item, Mapping):
            skipped_non_polygon += 1
            continue
        item_type = item.get("type")
        if item_type == "Feature" or item_type is None:
            geometry = item.get("geometry")
            raw_properties = item.get("properties")
        else:
            # 容忍 Feature 数组里直接嵌套面几何。
            geometry = item
            raw_properties = None
        if geometry is None:
            skipped_non_polygon += 1
            continue
        polygons, status = _geometry_polygons(geometry)
        if status == "non_polygon":
            skipped_non_polygon += 1
            continue
        if status == "invalid" or not polygons:
            skipped_invalid += 1
            continue
        properties = (
            {str(key): value for key, value in raw_properties.items()}
            if isinstance(raw_properties, Mapping)
            else {}
        )
        features.append(RawPolygonFeature(polygons=list(polygons), properties=properties))
    return ParsedVector(
        features=tuple(features),
        skipped_non_polygon=skipped_non_polygon,
        skipped_invalid_geometry=skipped_invalid,
    )


def parse_geojson_text(text: str, *, label: str = "GeoJSON") -> ParsedVector:
    """解析 GeoJSON 文本；非法 JSON 抛出 ``WhiteModelError``。"""

    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise WhiteModelError(f"{label} 不是合法 JSON: {exc}") from exc
    return parse_geojson_payload(payload)


def vector_bbox(features: Sequence[RawPolygonFeature]) -> tuple[float, float, float, float] | None:
    """计算全部面要素（含孔洞环）的 WGS84 包围盒；无有效坐标返回 None。"""

    min_lng = math.inf
    min_lat = math.inf
    max_lng = -math.inf
    max_lat = -math.inf
    found = False
    for feature in features:
        for polygon in feature.polygons:
            for ring in polygon:
                for position in ring:
                    if not isinstance(position, (list, tuple)) or len(position) < 2:
                        continue
                    lng, lat = position[0], position[1]
                    if not (_is_number(lng) and _is_number(lat)):
                        continue
                    lng_value, lat_value = float(lng), float(lat)
                    if not (
                        math.isfinite(lng_value)
                        and math.isfinite(lat_value)
                        and -180.0 <= lng_value <= 180.0
                        and -90.0 <= lat_value <= 90.0
                    ):
                        continue
                    min_lng = min(min_lng, lng_value)
                    max_lng = max(max_lng, lng_value)
                    min_lat = min(min_lat, lat_value)
                    max_lat = max(max_lat, lat_value)
                    found = True
    if not found:
        return None
    return (min_lng, min_lat, max_lng, max_lat)


# ---------------------------------------------------------------------------
# 高度字段解析
# ---------------------------------------------------------------------------


def _finite_number(value: Any) -> float | None:
    """把字段值转为有限数值；空值/布尔/非数值/NaN 返回 None。"""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _json_safe(value: Any) -> Any:
    """把属性值转换为可写入 Batch Table 的 JSON 安全值。"""

    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return str(value)


def build_extrude_features(
    raw_features: Sequence[RawPolygonFeature],
    *,
    height_field: str,
    base_field: str | None,
    height_scale: float,
    default_height: float,
    keep_attributes: bool = True,
) -> FeatureBuildOutcome:
    """按高度字段生成 ``ExtrudeFeature`` 列表。

    * 高度缺失/为空/负数/非数值时回退 ``defaultHeight`` 并计数；
    * 底高字段缺失/无效时回退 0.0 并计数；
    * 顶面高程 = 底高 + 高度 × ``heightScale``，必须有限且不小于底高。
    """

    if not (math.isfinite(height_scale) and height_scale > 0):
        raise WhiteModelError("heightScale 必须是大于 0 的有限数值")
    if not (math.isfinite(default_height) and default_height > 0):
        raise WhiteModelError("defaultHeight 必须是大于 0 的有限数值")

    fallback_height = 0
    fallback_base = 0
    height_present = False
    base_present = False
    features: list[ExtrudeFeature] = []
    for raw in raw_features:
        properties = raw.properties
        if height_field in properties:
            height_present = True
        if base_field is not None and base_field in properties:
            base_present = True

        raw_height = _finite_number(properties.get(height_field))
        if raw_height is None or raw_height < 0.0:
            raw_height = default_height
            fallback_height += 1
        extrusion_height = raw_height * height_scale
        if not math.isfinite(extrusion_height):
            extrusion_height = default_height * height_scale
            fallback_height += 1

        base_height = 0.0
        if base_field is not None:
            base_value = _finite_number(properties.get(base_field))
            if base_value is None:
                fallback_base += 1
            else:
                base_height = base_value
        top_height = base_height + extrusion_height
        if not math.isfinite(top_height):
            raise WhiteModelError(
                f"要素顶面高程超出可表示范围（底高 {base_height!r}，挤出高度 {extrusion_height!r}）"
            )
        if top_height < base_height:
            raise WhiteModelError("要素顶面高程必须不小于底面高程")

        kept: dict[str, Any] = {}
        if keep_attributes:
            kept = {
                str(key): _json_safe(value)
                for key, value in properties.items()
                if str(key).casefold() not in SYSTEM_PROPERTIES
            }
        features.append(
            ExtrudeFeature(
                properties=kept,
                polygons=raw.polygons,
                base_height=float(base_height),
                top_height=float(top_height),
            )
        )
    return FeatureBuildOutcome(
        features=tuple(features),
        fallback_height_count=fallback_height,
        fallback_base_count=fallback_base,
        height_field_present=height_present,
        base_field_present=base_present,
    )


# ---------------------------------------------------------------------------
# LOD 白模装配
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _TileNode:
    """HLOD 树节点：一个 b3dm 内容瓦片及其子节点。"""

    depth: int
    region: list[float]
    b3dm: bytes
    children: list[_TileNode] = field(default_factory=list)


def _feature_height_stats(
    features: Sequence[ExtrudeFeature],
) -> tuple[float, float, float, float]:
    """返回 (min_height, max_height, min_base, max_base)；高度为顶面减底面。"""

    heights = [max(0.0, float(f.top_height) - float(f.base_height)) for f in features]
    bases = [float(f.base_height) for f in features]
    return (min(heights), max(heights), min(bases), max(bases))


def _feature_centroid(feature: ExtrudeFeature) -> tuple[float, float]:
    """取要素首个多边形外环的包围盒中心，作为 LOD 划分依据。"""

    lngs: list[float] = []
    lats: list[float] = []
    for polygon in feature.polygons:
        if not isinstance(polygon, (list, tuple)) or not polygon:
            continue
        ring = polygon[0]
        if not isinstance(ring, (list, tuple)):
            continue
        for position in ring:
            if not isinstance(position, (list, tuple)) or len(position) < 2:
                continue
            if _is_number(position[0]) and _is_number(position[1]):
                lngs.append(float(position[0]))
                lats.append(float(position[1]))
        break
    if not lngs or not lats:
        return (0.0, 0.0)
    return ((min(lngs) + max(lngs)) / 2.0, (min(lats) + max(lats)) / 2.0)


def _split_features(
    features: Sequence[ExtrudeFeature],
) -> tuple[list[ExtrudeFeature], list[ExtrudeFeature]]:
    """按质心在较长轴上做中位数二分，返回两个非空子集（要素数 >= 2 时）。"""

    centers = [_feature_centroid(feature) for feature in features]
    lngs = [center[0] for center in centers]
    lats = [center[1] for center in centers]
    mean_lat = sum(lats) / len(lats)
    lng_span = (max(lngs) - min(lngs)) * max(0.05, abs(math.cos(math.radians(mean_lat))))
    lat_span = max(lats) - min(lats)
    axis = 0 if lng_span >= lat_span else 1
    order = sorted(range(len(features)), key=lambda index: (centers[index][axis], index))
    middle = len(order) // 2
    first = [features[index] for index in order[:middle]]
    second = [features[index] for index in order[middle:]]
    return first, second


def _proxy_feature(feature: ExtrudeFeature) -> ExtrudeFeature:
    """生成要素的 LOD 代理：每个多边形替换为其外环外接矩形（按原底/顶高拉伸）。"""

    proxies: list[Any] = []
    for polygon in feature.polygons:
        if not isinstance(polygon, (list, tuple)) or not polygon:
            return feature
        ring = polygon[0]
        if not isinstance(ring, (list, tuple)) or len(ring) < 3:
            return feature
        lngs: list[float] = []
        lats: list[float] = []
        for position in ring:
            if not isinstance(position, (list, tuple)) or len(position) < 2:
                return feature
            lng, lat = position[0], position[1]
            if not (_is_number(lng) and _is_number(lat)):
                return feature
            lng_value, lat_value = float(lng), float(lat)
            if not (math.isfinite(lng_value) and math.isfinite(lat_value)):
                return feature
            lngs.append(lng_value)
            lats.append(lat_value)
        min_lng, max_lng = min(lngs), max(lngs)
        min_lat, max_lat = min(lats), max(lats)
        if max_lng <= min_lng or max_lat <= min_lat:
            # 退化外接矩形无法代表要素，回退原始轮廓由三角化器判定。
            return feature
        proxies.append(
            [
                [
                    [min_lng, min_lat],
                    [max_lng, min_lat],
                    [max_lng, max_lat],
                    [min_lng, max_lat],
                    [min_lng, min_lat],
                ]
            ]
        )
    if not proxies or len(proxies) != len(feature.polygons):
        return feature
    return ExtrudeFeature(
        properties={},
        polygons=proxies,
        base_height=feature.base_height,
        top_height=feature.top_height,
    )


def _region_error(region: Sequence[float]) -> float:
    """按根区域计算一个米制几何误差尺度（覆盖整个数据集）。"""

    west, south, east, north, min_h, max_h = (float(value) for value in region)
    mid_lat = (south + north) / 2.0
    width = (east - west) * _WGS84_A * max(0.0, math.cos(mid_lat))
    depth = (north - south) * _WGS84_A
    return max(1.0, math.hypot(width, depth), max_h - min_h)


class _LodBuilder:
    """组装 LOD 白模：上层包围盒代理 + 最细层原始轮廓（经 extrude_mesh）。"""

    def __init__(
        self,
        *,
        origin_lng: float,
        origin_lat: float,
        color: tuple[float, float, float],
        keep_attributes: bool,
        cancel_check: Callable[[], None] | None,
    ) -> None:
        self.origin_lng = origin_lng
        self.origin_lat = origin_lat
        self.color = color
        self.keep_attributes = keep_attributes
        self.cancel_check = cancel_check
        self.warnings: list[str] = []
        self.detail_feature_count = 0
        self.detail_triangle_count = 0
        self.detail_vertex_count = 0
        self.detail_tile_count = 0
        self.proxy_triangle_count = 0
        self.proxy_vertex_count = 0
        self.proxy_tile_count = 0
        self.skipped_feature_count = 0
        self.skipped_polygon_count = 0
        self.chunk_feature_counts: list[int] = []

    def _build_package(
        self,
        features: Sequence[ExtrudeFeature],
        *,
        max_features_per_tile: int,
        max_triangles_per_tile: int,
    ) -> Any:
        return build_extrusion_package(
            features,
            origin_lng=self.origin_lng,
            origin_lat=self.origin_lat,
            color=self.color,
            max_features_per_tile=max_features_per_tile,
            max_triangles_per_tile=max_triangles_per_tile,
            cancel_check=self.cancel_check,
        )

    def proxy_tile(self, features: Sequence[ExtrudeFeature]) -> tuple[bytes, list[float]]:
        proxies = [_proxy_feature(feature) for feature in features]
        # 单瓦片：要素上限放大到全部代理；三角面上限设为足够大，避免个别退化的
        # 原始轮廓回退导致代理包被拆成多块（代理节点必须只有一个 content）。
        package = self._build_package(
            proxies,
            max_features_per_tile=max(1, len(proxies)),
            max_triangles_per_tile=2_000_000_000,
        )
        root = package.tileset["root"]
        content = root.get("content")
        if not isinstance(content, Mapping) or not isinstance(content.get("uri"), str):
            raise ExtrusionError("代理瓦片生成失败：未返回单瓦片 content")
        region = root["boundingVolume"]["region"]
        self.proxy_triangle_count += package.triangle_count
        self.proxy_vertex_count += package.vertex_count
        self.proxy_tile_count += 1
        return package.files[content["uri"]], [float(value) for value in region]

    def detail_tiles(self, features: Sequence[ExtrudeFeature]) -> list[tuple[bytes, list[float]]]:
        package = self._build_package(
            features,
            max_features_per_tile=DEFAULT_MAX_FEATURES_PER_TILE,
            max_triangles_per_tile=DEFAULT_MAX_TRIANGLES_PER_TILE,
        )
        self.detail_feature_count += package.feature_count
        self.detail_triangle_count += package.triangle_count
        self.detail_vertex_count += package.vertex_count
        self.skipped_feature_count += package.skipped_feature_count
        self.skipped_polygon_count += package.skipped_polygon_count
        self.warnings.extend(package.warnings)
        self.chunk_feature_counts.extend(package.chunk_feature_counts)
        root = package.tileset["root"]
        tiles: list[tuple[bytes, list[float]]] = []
        if "content" in root:
            uri = root["content"]["uri"]
            region = root["boundingVolume"]["region"]
            self.detail_tile_count += 1
            tiles.append((package.files[uri], [float(value) for value in region]))
        else:
            for child in root["children"]:
                uri = child["content"]["uri"]
                region = child["boundingVolume"]["region"]
                self.detail_tile_count += 1
                tiles.append((package.files[uri], [float(value) for value in region]))
        return tiles

    def build_aggregate(
        self,
        features: Sequence[ExtrudeFeature],
        *,
        depth: int,
        max_aggregate_depth: int,
    ) -> _TileNode:
        b3dm, region = self.proxy_tile(features)
        node = _TileNode(depth=depth, region=region, b3dm=b3dm)
        if depth < max_aggregate_depth and len(features) >= 2:
            first, second = _split_features(features)
            node.children.append(
                self.build_aggregate(
                    first, depth=depth + 1, max_aggregate_depth=max_aggregate_depth
                )
            )
            node.children.append(
                self.build_aggregate(
                    second, depth=depth + 1, max_aggregate_depth=max_aggregate_depth
                )
            )
        else:
            for child_b3dm, child_region in self.detail_tiles(features):
                node.children.append(
                    _TileNode(depth=depth + 1, region=child_region, b3dm=child_b3dm)
                )
        return node


def _node_max_depth(node: _TileNode) -> int:
    if not node.children:
        return node.depth
    return max(_node_max_depth(child) for child in node.children)


def _assemble_lod_tree(
    features: Sequence[ExtrudeFeature],
    *,
    origin_lng: float,
    origin_lat: float,
    color: tuple[float, float, float],
    keep_attributes: bool,
    lod_levels: int,
    cancel_check: Callable[[], None] | None,
) -> WhiteModelPackage:
    """构建 ``lodLevels>1`` 的 HLOD 树并返回完整包。"""

    builder = _LodBuilder(
        origin_lng=origin_lng,
        origin_lat=origin_lat,
        color=color,
        keep_attributes=keep_attributes,
        cancel_check=cancel_check,
    )
    root = builder.build_aggregate(features, depth=0, max_aggregate_depth=lod_levels - 2)
    root_error = _region_error(root.region)
    files: dict[str, bytes] = {}
    counter = 0

    def flatten(node: _TileNode, *, is_root: bool) -> dict[str, Any]:
        nonlocal counter
        uri = f"tiles/{counter}.b3dm"
        counter += 1
        files[uri] = node.b3dm
        tile: dict[str, Any] = {
            "boundingVolume": {"region": node.region},
            "geometricError": 0.0 if not node.children else root_error / (2.0**node.depth),
            "refine": "REPLACE",
            "content": {"uri": uri},
        }
        if is_root:
            tile["transform"] = enu_to_ecef_transform(origin_lng, origin_lat, 0.0)
        if node.children:
            tile["children"] = [flatten(child, is_root=False) for child in node.children]
        return tile

    root_tile = flatten(root, is_root=True)
    achieved_levels = _node_max_depth(root) + 1
    tileset: dict[str, Any] = {
        "asset": {"version": "1.0", "gltfUpAxis": "Z"},
        "geometricError": root_error,
        "root": root_tile,
    }
    files = {
        "tileset.json": (json.dumps(tileset, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        **files,
    }
    bbox = (
        math.degrees(root.region[0]),
        math.degrees(root.region[1]),
        math.degrees(root.region[2]),
        math.degrees(root.region[3]),
    )
    min_height, max_height, min_base, max_base = _feature_height_stats(features)
    warnings = [
        "lodLevels>1 采用近似 LOD：上层瓦片使用要素外接矩形包围盒代理几何（按同高拉伸、"
        "不含业务属性），最细层保留原始轮廓与属性；请求层级为上限，要素较少时实际层级可能更少"
    ]
    if achieved_levels < lod_levels:
        warnings.append(
            f"要素数量不足以构建 {lod_levels} 级 LOD，实际生成 {achieved_levels} 级瓦片层级"
        )
    warnings.extend(builder.warnings)
    return WhiteModelPackage(
        files=files,
        tileset=tileset,
        feature_count=builder.detail_feature_count,
        triangle_count=builder.detail_triangle_count,
        vertex_count=builder.detail_vertex_count,
        tile_count=builder.detail_tile_count + builder.proxy_tile_count,
        proxy_triangle_count=builder.proxy_triangle_count,
        proxy_vertex_count=builder.proxy_vertex_count,
        bbox=bbox,
        min_height=min_height,
        max_height=max_height,
        min_base_height=min_base,
        max_base_height=max_base,
        min_elevation=float(root.region[4]),
        max_elevation=float(root.region[5]),
        origin_lng=origin_lng,
        origin_lat=origin_lat,
        geometric_error=root_error,
        lod_levels=lod_levels,
        achieved_lod_levels=achieved_levels,
        skipped_feature_count=builder.skipped_feature_count,
        skipped_polygon_count=builder.skipped_polygon_count,
        warnings=tuple(dict.fromkeys(warnings)),
        chunk_feature_counts=tuple(builder.chunk_feature_counts),
        keep_attributes=keep_attributes,
    )


def _assemble_flat(
    features: Sequence[ExtrudeFeature],
    *,
    origin_lng: float,
    origin_lat: float,
    color: tuple[float, float, float],
    keep_attributes: bool,
    cancel_check: Callable[[], None] | None,
) -> WhiteModelPackage:
    """``lodLevels=1``：直接使用 extrude_mesh 的平铺瓦片。"""

    result = build_extrusion_package(
        features,
        origin_lng=origin_lng,
        origin_lat=origin_lat,
        color=color,
        cancel_check=cancel_check,
    )
    return WhiteModelPackage(
        files=dict(result.files),
        tileset=result.tileset,
        feature_count=result.feature_count,
        triangle_count=result.triangle_count,
        vertex_count=result.vertex_count,
        tile_count=result.tile_count,
        proxy_triangle_count=0,
        proxy_vertex_count=0,
        bbox=result.bbox,
        min_height=result.min_height,
        max_height=result.max_height,
        min_base_height=result.min_base_height,
        max_base_height=result.max_base_height,
        min_elevation=result.min_elevation,
        max_elevation=result.max_elevation,
        origin_lng=origin_lng,
        origin_lat=origin_lat,
        geometric_error=result.geometric_error,
        lod_levels=1,
        achieved_lod_levels=1,
        skipped_feature_count=result.skipped_feature_count,
        skipped_polygon_count=result.skipped_polygon_count,
        warnings=tuple(result.warnings),
        chunk_feature_counts=tuple(result.chunk_feature_counts),
        keep_attributes=keep_attributes,
    )


def build_white_model_package(
    features: Sequence[ExtrudeFeature],
    *,
    origin_lng: float,
    origin_lat: float,
    color: tuple[float, float, float] = (226 / 255, 232 / 255, 240 / 255),
    lod_levels: int = 1,
    keep_attributes: bool = True,
    cancel_check: Callable[[], None] | None = None,
) -> WhiteModelPackage:
    """构建白模 3D Tiles 包（``tileset.json`` + ``tiles/*.b3dm``）。

    ``lod_levels=1`` 复用 extrude_mesh 默认分块；``2..4`` 构建 HLOD 树，
    上层为包围盒代理瓦片、最细层为原始轮廓瓦片（见模块与 warnings 说明）。
    """

    if not features:
        raise ExtrusionError("没有可挤出的有效面要素")
    if not (math.isfinite(origin_lng) and math.isfinite(origin_lat)):
        raise ExtrusionError("ENU 原点经纬度非法")
    if lod_levels < 1 or lod_levels > 4:
        raise WhiteModelError("lodLevels 必须在 1..4 之间")
    if keep_attributes is False:
        # 即使调用方传入带属性的要素，也不写出任何 Batch Table 业务属性。
        features = tuple(
            ExtrudeFeature(
                properties={},
                polygons=feature.polygons,
                base_height=feature.base_height,
                top_height=feature.top_height,
            )
            for feature in features
        )
    if lod_levels == 1:
        return _assemble_flat(
            features,
            origin_lng=origin_lng,
            origin_lat=origin_lat,
            color=color,
            keep_attributes=keep_attributes,
            cancel_check=cancel_check,
        )
    return _assemble_lod_tree(
        features,
        origin_lng=origin_lng,
        origin_lat=origin_lat,
        color=color,
        keep_attributes=keep_attributes,
        lod_levels=lod_levels,
        cancel_check=cancel_check,
    )


__all__ = [
    "SYSTEM_PROPERTIES",
    "VECTOR_SUFFIX_PRIORITY",
    "FeatureBuildOutcome",
    "ParsedVector",
    "RawPolygonFeature",
    "WhiteModelError",
    "WhiteModelPackage",
    "build_extrude_features",
    "build_white_model_package",
    "parse_geojson_payload",
    "parse_geojson_text",
    "vector_bbox",
]
