"""跨层共享的数据模型与元数据白名单规则。"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any

VECTOR_DATA_TYPES = frozenset({"vector", "postgis"})
RASTER_DATA_TYPES = frozenset({"raster", "cog", "imagery"})
TERRAIN_SERVICE_TYPES = frozenset({"terrain"})
MODEL_3D_SERVICE_TYPES = frozenset({"3dtiles"})
MVT_SERVICE_TYPES = frozenset({"mvt"})
THREE_MODEL_SERVICE_TYPES = frozenset({"three_model"})
GRAVITY_FIELD_SERVICE_TYPES = frozenset({"gravity_field"})
GEOLOGY_MODEL_SERVICE_TYPES = frozenset({"geology_model"})
READY_STATUS = "ready"
FEATURE_SCHEMA = "gis_data"

# V4__layer_service_version.sql 允许的 service_type → service_version 组合与默认值。
# 服务协议版本与样式版本（style_version）无关，只影响 WMS/WFS Capabilities/KVP 默认行为。
SERVICE_VERSION_DEFAULTS: dict[str, str] = {
    "wms_wmts": "1.3.0",
    "wfs": "2.0.0",
    "mvt": "1.0",
    "terrain": "1.0.0",
    "3dtiles": "1.0",
    "three_model": "1.0",
    "gravity_field": "1.0",
    "geology_model": "1.0",
}
SUPPORTED_SERVICE_VERSIONS: dict[str, frozenset[str]] = {
    "wms_wmts": frozenset({"1.3.0", "1.1.1"}),
    "wfs": frozenset({"2.0.0", "1.1.0"}),
    "mvt": frozenset({"1.0"}),
    "terrain": frozenset({"1.0.0"}),
    "3dtiles": frozenset({"1.0", "1.1"}),
    "three_model": frozenset({"1.0"}),
    "gravity_field": frozenset({"1.0"}),
    "geology_model": frozenset({"1.0"}),
}


def default_service_version(service_type: str) -> str:
    """返回某服务类型的默认协议版本；未知类型回退 WMS 1.3.0。"""

    return SERVICE_VERSION_DEFAULTS.get(str(service_type or "").strip().lower(), "1.3.0")


def normalize_service_version(service_type: str, service_version: Any) -> str:
    """把缺失/非法的服务版本归一化为该 service_type 的受支持默认值。

    数据库 V4 的 CHECK 约束已保证合法组合；这里额外兼容旧缓存、测试构造与
    迁移期间尚未回填的记录，避免把空值传入 OGC 响应或 KVP 解析。
    """

    normalized_type = str(service_type or "").strip().lower()
    allowed = SUPPORTED_SERVICE_VERSIONS.get(normalized_type)
    candidate = str(service_version or "").strip()
    if allowed is None:
        return candidate or default_service_version(normalized_type)
    return candidate if candidate in allowed else default_service_version(normalized_type)


def feature_table_for(dataset_id: int) -> str:
    """由整型 dataset_id 生成唯一允许查询的要素表名。

    服务永远不拼接 ``gis_datasets.table_name`` 中的原始字符串；表名只从整型主键
    生成并固定为 ``gis_data.layer_{dataset_id}``，从根上消除标识符注入风险。
    """

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id < 0:
        raise ValueError("dataset_id 必须是非负整数")
    return f"{FEATURE_SCHEMA}.layer_{dataset_id}"


def normalize_bbox(raw: Any) -> tuple[float, float, float, float] | None:
    """把数据库中的 JSON/文本 bbox 归一化为 (minx, miny, maxx, maxy)。"""

    if raw is None:
        return None
    value = raw
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            value = bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    if isinstance(value, dict):
        keys = ("minx", "miny", "maxx", "maxy")
        if all(key in value for key in keys):
            value = [value[key] for key in keys]
        else:
            return None
    if isinstance(value, (list, tuple)) and len(value) == 4:
        try:
            return (float(value[0]), float(value[1]), float(value[2]), float(value[3]))
        except (TypeError, ValueError):
            return None
    return None


def normalize_json_object(raw: Any) -> dict[str, Any]:
    """把 jsonb / text / bytes 形式的 JSON 对象归一化为 dict。"""

    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (bytes, bytearray, memoryview)):
        try:
            raw = bytes(raw).decode("utf-8")
        except UnicodeDecodeError:
            return {}
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _optional_finite_float(value: Any) -> float | None:
    """把可空浮点元数据转换为有限 float；缺失、非法或非有限值返回 None。"""

    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _infer_service_type(category: str | None) -> str:
    """无 service_type 的旧缓存记录按 category 推导服务类型。"""

    normalized = (category or "").strip().lower()
    if normalized == "terrain":
        return "terrain"
    if normalized == "model_3d":
        return "3dtiles"
    if normalized == "gravity_field":
        return "gravity_field"
    if normalized == "geology":
        return "geology_model"
    return "wms_wmts"


@dataclass(frozen=True, slots=True)
class LayerRecord:
    """``gis_layers`` 与 ``gis_datasets`` 联表后的只读图层快照。

    ``table_name`` 仅供审计/诊断；真正执行 SQL 时始终使用由整型 ``dataset_id`` 推导
    的 :attr:`feature_table`，不信任数据库里的自由文本表名。
    """

    id: int
    slug: str
    name: str
    dataset_id: int
    style_version: int
    visibility: str
    min_zoom: int
    max_zoom: int
    enabled: bool
    style_key: str | None = None
    category: str | None = None
    service_type: str = "wms_wmts"
    service_version: str = "1.3.0"
    artifact_key: str | None = None
    table_name: str | None = None
    srid: int = 4326
    bbox: tuple[float, float, float, float] | None = None
    center_lng: float | None = None
    center_lat: float | None = None
    center_alt: float | None = None
    meta_json: dict[str, Any] = field(default_factory=dict)
    status: str = READY_STATUS

    def __post_init__(self) -> None:
        """按 service_type 归一化 V4 协议版本（兼容直接构造与旧缓存缺失字段）。"""

        normalized = normalize_service_version(self.service_type, self.service_version)
        if normalized != self.service_version:
            object.__setattr__(self, "service_version", normalized)

    @property
    def is_publishable(self) -> bool:
        """只有 enabled=true 且数据集 status='ready' 的图层才可对外服务。"""

        return bool(self.enabled) and str(self.status).lower() == READY_STATUS

    @property
    def is_vector(self) -> bool:
        """是否为可执行 WFS / GetFeatureInfo 的矢量图层。"""

        return str(self.category or "").lower() in VECTOR_DATA_TYPES

    @property
    def is_raster(self) -> bool:
        """是否为通过 Mapnik gdal 插件读取 COG 的栅格图层。"""

        return str(self.category or "").lower() in RASTER_DATA_TYPES

    @property
    def is_terrain(self) -> bool:
        """是否为地形服务图层（``service_type='terrain'``）。"""

        return str(self.service_type).lower() in TERRAIN_SERVICE_TYPES

    @property
    def is_model_3d(self) -> bool:
        """是否为 3D Tiles 服务图层（``service_type='3dtiles'``）。"""

        return str(self.service_type).lower() in MODEL_3D_SERVICE_TYPES

    @property
    def is_mvt(self) -> bool:
        """是否为 MVT 矢量瓦片服务图层（``service_type='mvt'``）。"""

        return str(self.service_type).lower() in MVT_SERVICE_TYPES

    @property
    def is_three_model(self) -> bool:
        """是否为 Three.js 单体模型服务图层（``service_type='three_model'``）。"""

        return str(self.service_type).lower() in THREE_MODEL_SERVICE_TYPES

    @property
    def is_gravity_field(self) -> bool:
        """是否为重力数据服务图层（``service_type='gravity_field'``）。"""

        return str(self.service_type).lower() in GRAVITY_FIELD_SERVICE_TYPES

    @property
    def is_geology_model(self) -> bool:
        """是否为地质模型服务图层（``service_type='geology_model'``）。"""

        return str(self.service_type).lower() in GEOLOGY_MODEL_SERVICE_TYPES

    @property
    def is_pretiled_imagery(self) -> bool:
        """是否为预切片影像图层：``category='imagery'`` 且 ``artifact_key`` 以 ``tiles/`` 开头。"""

        artifact_key = self.artifact_key
        return (
            str(self.category or "").lower() == "imagery"
            and isinstance(artifact_key, str)
            and artifact_key.startswith("tiles/")
        )

    @property
    def data_type(self) -> str:
        """兼容旧字段访问：映射到受控的资产类别 ``category``。"""

        return str(self.category or "")

    @property
    def cog_key(self) -> str | None:
        """兼容旧字段访问：映射到数据集成品 Key ``artifact_key``。"""

        return self.artifact_key if self.is_raster else None

    @property
    def feature_table(self) -> str:
        """返回受白名单约束的要素表名 ``gis_data.layer_{dataset_id}``。"""

        return feature_table_for(self.dataset_id)

    def to_cache_dict(self) -> dict[str, Any]:
        """转换为适合写入内存/Redis 缓存的纯 JSON 字典。"""

        return {
            "id": self.id,
            "slug": self.slug,
            "name": self.name,
            "dataset_id": self.dataset_id,
            "style_key": self.style_key,
            "style_version": self.style_version,
            "visibility": self.visibility,
            "min_zoom": self.min_zoom,
            "max_zoom": self.max_zoom,
            "enabled": self.enabled,
            "category": self.category,
            "service_type": self.service_type,
            "service_version": self.service_version,
            "artifact_key": self.artifact_key,
            "table_name": self.table_name,
            "srid": self.srid,
            "bbox": list(self.bbox) if self.bbox is not None else None,
            "center_lng": self.center_lng,
            "center_lat": self.center_lat,
            "center_alt": self.center_alt,
            "meta_json": self.meta_json,
            "status": self.status,
        }

    @classmethod
    def from_cache_dict(cls, data: dict[str, Any]) -> LayerRecord:
        """从缓存字典恢复图层快照；字段不合法时抛出 ValueError 由缓存层降级回源。"""

        if not isinstance(data, dict):
            raise ValueError("缓存中的图层元数据不是对象")
        required = (
            "id",
            "slug",
            "name",
            "dataset_id",
            "style_version",
            "visibility",
            "min_zoom",
            "max_zoom",
            "enabled",
        )
        missing = [key for key in required if key not in data]
        if missing:
            raise ValueError(f"缓存中的图层元数据缺少字段: {', '.join(missing)}")
        raw_category = data.get("category")
        if raw_category is None:
            raw_category = data.get("data_type")
        category = str(raw_category).strip().lower() if raw_category is not None else None
        if category in {"postgis", "vector"}:
            category = "vector"
        elif category in {"raster", "cog", "imagery"}:
            category = "imagery"
        raw_service = data.get("service_type")
        service_type = (
            str(raw_service).strip().lower()
            if raw_service is not None and str(raw_service).strip()
            else _infer_service_type(category)
        )
        raw_artifact = data.get("artifact_key") if "artifact_key" in data else data.get("cog_key")
        style_key_value = data.get("style_key")
        return cls(
            id=int(data["id"]),
            slug=str(data["slug"]),
            name=str(data["name"]),
            dataset_id=int(data["dataset_id"]),
            style_key=str(style_key_value) if style_key_value is not None else None,
            style_version=int(data["style_version"]),
            visibility=str(data["visibility"]),
            min_zoom=int(data["min_zoom"]),
            max_zoom=int(data["max_zoom"]),
            enabled=bool(data["enabled"]),
            category=category,
            service_type=service_type,
            service_version=data.get("service_version"),
            artifact_key=str(raw_artifact) if raw_artifact is not None else None,
            table_name=str(data["table_name"]) if data.get("table_name") is not None else None,
            srid=int(data.get("srid", 4326)),
            bbox=normalize_bbox(data.get("bbox")),
            center_lng=_optional_finite_float(data.get("center_lng")),
            center_lat=_optional_finite_float(data.get("center_lat")),
            center_alt=_optional_finite_float(data.get("center_alt")),
            meta_json=normalize_json_object(data.get("meta_json")),
            status=str(data.get("status", READY_STATUS)).strip().lower(),
        )


@dataclass(frozen=True, slots=True)
class FeatureRecord:
    """WFS 与 GetFeatureInfo 共用的一条矢量要素记录。"""

    geometry: dict[str, Any] | None
    properties: dict[str, Any]
    feature_id: str | None = None

    def to_geojson(self, *, layer_slug: str | None = None) -> dict[str, Any]:
        """转换为 RFC 7946 Feature；GetFeatureInfo 可附加来源图层标识。"""

        feature: dict[str, Any] = {
            "type": "Feature",
            "geometry": self.geometry,
            "properties": self.properties,
        }
        if self.feature_id is not None:
            feature["id"] = self.feature_id
        if layer_slug is not None:
            feature["layer"] = layer_slug
        return feature


@dataclass(frozen=True, slots=True)
class TableSchema:
    """运行时从 information_schema 读取并缓存的白名单表结构。"""

    schema: str
    table: str
    geometry_column: str
    columns: tuple[str, ...]
    primary_key: str | None = None
    geometry_columns: tuple[str, ...] = ()

    @property
    def property_columns(self) -> tuple[str, ...]:
        """除全部 geometry/geography 列外的属性列。"""

        excluded = set(self.geometry_columns) | {self.geometry_column}
        return tuple(col for col in self.columns if col not in excluded)
