"""领域模型与元数据缓存序列化测试：对齐 gis_console 统一目录字段。"""

from __future__ import annotations

import pytest

from conftest import make_layer
from gis_map_server.models import (
    GEOLOGY_MODEL_SERVICE_TYPES,
    GRAVITY_FIELD_SERVICE_TYPES,
    MODEL_3D_SERVICE_TYPES,
    MVT_SERVICE_TYPES,
    TERRAIN_SERVICE_TYPES,
    THREE_MODEL_SERVICE_TYPES,
    LayerRecord,
)


def test_layer_record_exposes_console_fields_and_service_capabilities():
    layer = make_layer(
        category="imagery",
        service_type="wms_wmts",
        artifact_key="cog/12/landcover.tif",
        center_lng=116.4,
        center_lat=39.9,
        center_alt=48.0,
    )
    assert layer.artifact_key == "cog/12/landcover.tif"
    assert layer.category == "imagery"
    assert layer.service_type == "wms_wmts"
    assert layer.service_version == "1.3.0"
    assert layer.center_lng == 116.4
    assert layer.center_lat == 39.9
    assert layer.center_alt == 48.0
    assert layer.is_raster is True
    assert layer.is_vector is False
    assert layer.is_terrain is False
    assert layer.is_model_3d is False
    assert layer.is_mvt is False
    assert layer.is_three_model is False
    assert layer.is_gravity_field is False
    assert layer.is_geology_model is False
    assert layer.is_pretiled_imagery is False
    assert frozenset({"terrain"}) == TERRAIN_SERVICE_TYPES
    assert frozenset({"3dtiles"}) == MODEL_3D_SERVICE_TYPES
    assert frozenset({"mvt"}) == MVT_SERVICE_TYPES
    assert frozenset({"three_model"}) == THREE_MODEL_SERVICE_TYPES
    assert frozenset({"gravity_field"}) == GRAVITY_FIELD_SERVICE_TYPES
    assert frozenset({"geology_model"}) == GEOLOGY_MODEL_SERVICE_TYPES

    terrain = make_layer(
        category="terrain",
        service_type="terrain",
        style_key=None,
        artifact_key="terrain/12",
    )
    assert terrain.style_key is None
    assert terrain.service_version == "1.0.0"
    assert terrain.is_terrain is True
    assert terrain.is_model_3d is False
    assert terrain.is_vector is False
    assert terrain.is_raster is False

    model = make_layer(
        category="model_3d",
        service_type="3dtiles",
        style_key=None,
        artifact_key="models/12/tileset.json",
    )
    assert model.is_model_3d is True
    assert model.service_version == "1.0"
    assert model.is_terrain is False
    assert model.is_vector is False
    assert model.is_raster is False

    # V7：资产类别统一为 model_3d，具体分发协议完全由 service_type 决定。
    three_model = make_layer(
        category="model_3d",
        service_type="three_model",
        style_key=None,
        artifact_key="three/12/model.glb",
    )
    assert three_model.category == "model_3d"
    assert three_model.is_three_model is True
    assert three_model.is_model_3d is False
    assert three_model.service_version == "1.0"

    geology_model = make_layer(
        category="geology",
        service_type="geology_model",
        style_key=None,
        artifact_key="geology/12",
    )
    assert geology_model.is_geology_model is True
    assert geology_model.is_model_3d is False
    assert geology_model.service_version == "1.0"

    pretiled = make_layer(
        category="imagery",
        service_type="wms_wmts",
        style_key=None,
        artifact_key="tiles/12",
    )
    assert pretiled.is_pretiled_imagery is True
    assert pretiled.is_raster is True
    assert make_layer(artifact_key="tiles/12", category="vector").is_pretiled_imagery is False
    assert make_layer(category="imagery", artifact_key="cog/12.tif").is_pretiled_imagery is False
    assert make_layer(category="imagery", artifact_key=None).is_pretiled_imagery is False

    # 兼容旧访问方式，但底层真源是 category / artifact_key。
    assert layer.data_type == "imagery"
    assert layer.cog_key == "cog/12/landcover.tif"
    assert terrain.cog_key is None


def test_layer_record_cache_dict_roundtrip_includes_new_fields_and_nullable_style():
    for layer in (
        make_layer(),
        make_layer(
            id=2,
            slug="dem",
            category="terrain",
            service_type="terrain",
            style_key=None,
            artifact_key="terrain/42",
            center_lng=120.5,
            center_lat=30.25,
            center_alt=12.5,
        ),
        make_layer(
            id=3,
            slug="city",
            category="model_3d",
            service_type="3dtiles",
            style_key=None,
            artifact_key="models/12/tileset.json",
        ),
    ):
        cached = layer.to_cache_dict()
        assert "data_type" not in cached
        assert "cog_key" not in cached
        assert cached["category"] == layer.category
        assert cached["service_type"] == layer.service_type
        assert cached["artifact_key"] == layer.artifact_key
        assert cached["center_lng"] == layer.center_lng
        assert cached["center_lat"] == layer.center_lat
        assert cached["center_alt"] == layer.center_alt
        restored = LayerRecord.from_cache_dict(cached)
        assert restored == layer


def test_layer_cache_accepts_nullable_style_key_and_missing_center_fields():
    payload = make_layer().to_cache_dict()
    payload["style_key"] = None
    payload.pop("center_lng")
    payload.pop("center_lat")
    payload.pop("center_alt")
    restored = LayerRecord.from_cache_dict(payload)
    assert restored.style_key is None
    assert restored.center_lng is None
    assert restored.center_lat is None
    assert restored.center_alt is None


def test_layer_service_version_defaults_by_type_and_survives_cache_roundtrip():
    for service_type, expected in (
        ("wms_wmts", "1.3.0"),
        ("wfs", "2.0.0"),
        ("terrain", "1.0.0"),
        ("3dtiles", "1.0"),
        ("geology_model", "1.0"),
    ):
        layer = make_layer(service_type=service_type)
        assert layer.service_version == expected
        cached = layer.to_cache_dict()
        assert cached["service_version"] == expected
        assert LayerRecord.from_cache_dict(cached) == layer

    assert make_layer(service_version="1.1.1").service_version == "1.1.1"
    assert make_layer(service_type="wfs", service_version="1.1.0").service_version == "1.1.0"
    # 旧 Redis 缓存没有 service_version 时按 service_type 补默认值。
    legacy_wfs = make_layer(service_type="wfs").to_cache_dict()
    legacy_wfs.pop("service_version")
    assert LayerRecord.from_cache_dict(legacy_wfs).service_version == "2.0.0"
    # 非法/不匹配的版本回退该类型默认值，避免把坏值传入 Capabilities。
    assert make_layer(service_type="wfs", service_version="1.3.0").service_version == "2.0.0"
    assert make_layer(service_version="9.9.9").service_version == "1.3.0"


def test_v6_service_types_defaults_capabilities_and_cache_roundtrip():
    for service_type, category, predicate in (
        ("mvt", "vector", "is_mvt"),
        ("three_model", "model_3d", "is_three_model"),
        ("gravity_field", "gravity_field", "is_gravity_field"),
        ("geology_model", "geology", "is_geology_model"),
    ):
        layer = make_layer(
            category=category,
            service_type=service_type,
            service_version="9.9.9",
            style_key=None,
            artifact_key=f"{service_type}/7/model.bin",
        )
        assert layer.service_version == "1.0"
        assert getattr(layer, predicate) is True
        cached = layer.to_cache_dict()
        restored = LayerRecord.from_cache_dict(cached)
        assert restored.service_version == "1.0"
        assert restored.service_type == service_type
        assert getattr(restored, predicate) is True

    legacy_gravity = make_layer(
        category="gravity_field",
        service_type=None,  # type: ignore[arg-type]
        style_key=None,
        artifact_key=None,
    )
    # 直接构造时明确 service_type 为 None 会由缓存归一化路径推导。
    cached = legacy_gravity.to_cache_dict()
    cached.pop("service_type", None)
    inferred = LayerRecord.from_cache_dict(cached)
    assert inferred.service_type == "gravity_field"
    assert inferred.service_version == "1.0"


def test_v7_legacy_cache_inference_has_no_three_model_category_hardcode():
    """V7 起 category='three_model' 已废弃，不应再影响 service_type 推导。"""

    obsolete = make_layer(
        category="three_model",
        service_type="three_model",
        style_key=None,
        artifact_key=None,
    ).to_cache_dict()
    obsolete.pop("service_type")
    restored = LayerRecord.from_cache_dict(obsolete)
    assert restored.service_type == "wms_wmts"

    # model_3d 是唯一三维模型资产类别；无 service_type 的旧缓存按 3dtiles 兜底。
    legacy_model = make_layer(
        category="model_3d",
        service_type="3dtiles",
        style_key=None,
        artifact_key="models/12/tileset.json",
    ).to_cache_dict()
    legacy_model.pop("service_type")
    assert LayerRecord.from_cache_dict(legacy_model).service_type == "3dtiles"

    # v1.9 新增 geology 资产类别；缺少 service_type 的旧缓存按 category 推导。
    legacy_geology = make_layer(
        category="geology",
        service_type="geology_model",
        style_key=None,
        artifact_key="geology/12",
    ).to_cache_dict()
    legacy_geology.pop("service_type")
    inferred_geology = LayerRecord.from_cache_dict(legacy_geology)
    assert inferred_geology.service_type == "geology_model"
    assert inferred_geology.service_version == "1.0"
    assert inferred_geology.is_geology_model is True


def test_layer_cache_migrates_legacy_key_layout_and_type_names():
    legacy_vector = make_layer().to_cache_dict()
    legacy_vector.pop("category")
    legacy_vector.pop("service_type")
    legacy_vector.pop("artifact_key")
    legacy_vector.update({"data_type": "postgis", "cog_key": None})
    vector = LayerRecord.from_cache_dict(legacy_vector)
    assert vector.category == "vector"
    assert vector.service_type == "wms_wmts"
    assert vector.artifact_key is None

    legacy_raster = make_layer().to_cache_dict()
    legacy_raster.pop("category")
    legacy_raster.pop("service_type")
    legacy_raster.pop("artifact_key")
    legacy_raster.update({"data_type": "cog", "cog_key": "cog/legacy.tif"})
    raster = LayerRecord.from_cache_dict(legacy_raster)
    assert raster.category == "imagery"
    assert raster.is_raster is True
    assert raster.service_type == "wms_wmts"
    assert raster.artifact_key == "cog/legacy.tif"
    assert raster.cog_key == "cog/legacy.tif"

    legacy_terrain = make_layer().to_cache_dict()
    legacy_terrain.update({"category": "terrain", "style_key": None})
    legacy_terrain.pop("service_type")
    legacy_terrain.pop("artifact_key")
    terrain = LayerRecord.from_cache_dict(legacy_terrain)
    assert terrain.service_type == "terrain"
    assert terrain.is_terrain is True


@pytest.mark.parametrize(
    ("missing_field",),
    [("id",), ("slug",), ("dataset_id",), ("style_version",), ("enabled",)],
)
def test_layer_cache_rejects_missing_required_core_fields(missing_field):
    payload = make_layer().to_cache_dict()
    payload.pop(missing_field)
    with pytest.raises(ValueError, match="缺少字段"):
        LayerRecord.from_cache_dict(payload)
