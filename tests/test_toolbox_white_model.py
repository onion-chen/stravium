"""``toolbox_white_model_3dtiles`` 单元测试：GeoJSON/Shapefile/GPKG 输入、高度字段、
LOD 层级、参数与路径安全、task-meta/result_json 与注册上传。"""

from __future__ import annotations

import json
import math
import struct
import threading
import zipfile
from pathlib import Path
from typing import Any

import pytest
from support import FakeStorage, InMemoryRepository, run_gdal_tool

import gis_processor.handlers.toolbox_white_model as white_model_module
from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.extrude_mesh import ExtrudeFeature, ExtrusionError
from gis_processor.handlers.model3d import enu_to_ecef_transform, validate_tileset_document
from gis_processor.handlers.toolbox_white_model import (
    ToolboxWhiteModel3DTilesHandler,
    locate_vector_candidates,
    parse_white_model_options,
)
from gis_processor.handlers.toolbox_white_model_core import (
    RawPolygonFeature,
    WhiteModelError,
    build_extrude_features,
    build_white_model_package,
    parse_geojson_payload,
    parse_geojson_text,
    vector_bbox,
)
from gis_processor.models import Job

ENVELOPE_KEYS = {
    "dataDir",
    "outputDir",
    "inputMode",
    "inputPaths",
    "registerAsDataset",
    "sourceDatasetId",
    "targetDatasetId",
}


@pytest.fixture
def settings(gdal_settings: Any) -> Any:
    return gdal_settings


# ---------------------------------------------------------------------------
# 样本与解析 helpers
# ---------------------------------------------------------------------------


def _square(lng: float, lat: float, size: float = 0.002) -> list[list[list[float]]]:
    return [
        [
            [lng, lat],
            [lng + size, lat],
            [lng + size, lat + size],
            [lng, lat + size],
            [lng, lat],
        ]
    ]


def _buildings(count: int = 5) -> list[dict[str, Any]]:
    features: list[dict[str, Any]] = []
    for index in range(count):
        lng = 116.40 + (index % 3) * 0.003
        lat = 39.90 + (index // 3) * 0.003
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": _square(lng, lat)},
                "properties": {
                    "name": f"b{index}",
                    "height": 10 + index * 5,
                    "base_z": 2,
                    "ogc_fid": index,
                },
            }
        )
    return features


def _feature_collection(features: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": features}


def _write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _make_ctx(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    params: dict[str, Any],
    job_id: int = 1,
    dataset_id: int | None = None,
    on_progress: Any = None,
) -> tuple[JobContext, list[int], threading.Event]:
    event = threading.Event()
    job = Job(
        id=job_id,
        dataset_id=dataset_id,
        job_type="toolbox_white_model_3dtiles",
        queue="heavy",
        params_json=dict(params),
        task_name="白模测试任务",
    )
    dataset = repo.dataset_state(dataset_id) if dataset_id is not None else None
    progress: list[int] = []

    def record(value: int) -> None:
        progress.append(value)
        if on_progress is not None:
            on_progress(value, event)

    ctx = JobContext(
        job=job,
        dataset=dataset,
        settings=settings,
        repository=repo,
        storage=storage,
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=record,
    )
    return ctx, progress, event


def _workspace(
    tmp_path: Path,
    *,
    tool: dict[str, Any] | None = None,
    input_paths: tuple[str, ...] = ("inputs/buildings.geojson",),
    register: bool = False,
    target_id: int | None = None,
    features: list[dict[str, Any]] | None = None,
) -> tuple[Path, dict[str, Any]]:
    data_dir = tmp_path / "data"
    (data_dir / "inputs").mkdir(parents=True, exist_ok=True)
    (data_dir / "outputs" / "tiles3d").mkdir(parents=True, exist_ok=True)
    _write_json(
        data_dir / "inputs" / "buildings.geojson",
        _feature_collection(features if features is not None else _buildings()),
    )
    params: dict[str, Any] = {
        "dataDir": str(data_dir),
        "outputDir": "outputs/tiles3d/task_1",
        "inputMode": "workspace",
        "inputPaths": list(input_paths),
        "registerAsDataset": register,
    }
    if target_id is not None:
        params["targetDatasetId"] = target_id
    params.update({"heightField": "height"} if tool is None else tool)
    return data_dir, params


def _parse_b3dm(raw: bytes) -> dict[str, Any]:
    magic, version, total, ft_len, ft_bin, bt_len, bt_bin = struct.unpack_from("<4sIIIIII", raw, 0)
    assert magic == b"b3dm" and version == 1
    assert total == len(raw)
    assert ft_bin == 0 and bt_bin == 0
    glb_offset = 28 + ft_len + bt_len
    assert glb_offset % 8 == 0
    json_length = struct.unpack_from("<I", raw, glb_offset + 12)[0]
    gltf = json.loads(raw[glb_offset + 20 : glb_offset + 20 + json_length])
    return {
        "feature_table": json.loads(raw[28 : 28 + ft_len]),
        "batch_table": json.loads(raw[28 + ft_len : glb_offset]),
        "gltf": gltf,
    }


def _walk_tiles(tile: dict[str, Any], depth: int = 0) -> list[tuple[dict[str, Any], int]]:
    result = [(tile, depth)]
    for child in tile.get("children", []):
        result.extend(_walk_tiles(child, depth + 1))
    return result


def _load_tileset(output_dir: Path) -> tuple[dict[str, Any], Any]:
    payload = json.loads((output_dir / "tileset.json").read_text(encoding="utf-8"))
    summary = validate_tileset_document(payload)
    for uri in summary.content_uris:
        assert (output_dir / uri).is_file(), f"tileset 引用的内容文件缺失: {uri}"
    return payload, summary


def _output_tiles(output_dir: Path) -> dict[str, bytes]:
    tiles_dir = output_dir / "tiles"
    return {f"tiles/{path.name}": path.read_bytes() for path in sorted(tiles_dir.glob("*.b3dm"))}


def _tool_params(params: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in params.items() if key not in ENVELOPE_KEYS}


# ---------------------------------------------------------------------------
# 端到端：默认 LOD=2 产物结构、统计与 task-meta
# ---------------------------------------------------------------------------


def test_default_lod2_outputs_meta_and_attributes(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(
        tmp_path,
        tool={
            "heightField": "height",
            "baseHeightField": "base_z",
            "color": "#ff8800",
        },
    )
    repo, storage = InMemoryRepository(), FakeStorage()
    ctx, progress, _ = _make_ctx(settings, repo, storage, params=params)
    update = ToolboxWhiteModel3DTilesHandler().run(ctx)

    assert not update.has_updates()
    output_dir = data_dir / "outputs" / "tiles3d" / "task_1"
    assert (output_dir / "tileset.json").is_file()
    assert (output_dir / "task-meta.json").is_file()
    tiles = _output_tiles(output_dir)
    result = ctx.result_json
    assert result["success"] is True
    assert result["toolType"] == "toolbox_white_model_3dtiles"
    assert result["jobId"] == 1
    assert result["taskName"] == "白模测试任务"
    assert result["outputDir"] == "outputs/tiles3d/task_1"
    assert result["srid"] == 4326
    assert result["registered"] is False
    assert result["datasetId"] is None
    assert result["artifactKey"] is None
    assert result["bucket"] is None

    tileset, summary_doc = _load_tileset(output_dir)
    assert summary_doc.asset_version == "1.0"
    assert tileset["asset"] == {"version": "1.0", "gltfUpAxis": "Z"}
    root = tileset["root"]
    assert root["refine"] == "REPLACE"
    assert root["transform"] == pytest.approx(enu_to_ecef_transform(116.404, 39.9025, 0.0))
    assert root["content"]["uri"] in tiles
    assert len(tiles) == result["summary"]["tileCount"] == 2
    assert result["fileCount"] == 3
    assert result["files"] == [
        {"path": "tiles/0.b3dm", "size": len(tiles["tiles/0.b3dm"])},
        {"path": "tiles/1.b3dm", "size": len(tiles["tiles/1.b3dm"])},
        {"path": "tileset.json", "size": (output_dir / "tileset.json").stat().st_size},
    ]

    summary = result["summary"]
    assert summary["format"] == "3dtiles"
    assert summary["contentFormat"] == "b3dm"
    assert summary["featureCount"] == 5
    assert summary["triangleCount"] == 60
    assert summary["vertexCount"] == 180
    assert summary["proxyTriangleCount"] == 60
    assert summary["tileCount"] == 2
    assert summary["lodLevels"] == 2
    assert summary["achievedLodLevels"] == 2
    assert summary["keepAttributes"] is True
    assert summary["heightField"] == "height"
    assert summary["baseHeightField"] == "base_z"
    assert summary["color"] == "#FF8800"
    assert summary["bbox"] == pytest.approx([116.4, 39.9, 116.408, 39.905])
    assert summary["origin"] == {"lng": 116.404, "lat": 39.9025, "alt": 0.0}
    assert summary["heightRange"] == pytest.approx([10.0, 30.0])
    assert summary["baseHeightRange"] == pytest.approx([2.0, 2.0])
    assert summary["elevationRange"] == pytest.approx([2.0, 32.0])
    assert summary["geometricError"] > 100.0
    assert summary["coordinateSystem"]["srid"] == 4326
    assert summary["fallbackHeightCount"] == 0
    assert summary["skippedNonPolygonCount"] == 0
    assert result["bbox"] == summary["bbox"]
    any_lod_warning = [item for item in result["warnings"] if "近似 LOD" in item]
    assert len(any_lod_warning) == 1

    nodes = _walk_tiles(root)
    by_depth: dict[int, list[dict[str, Any]]] = {}
    for tile, depth in nodes:
        by_depth.setdefault(depth, []).append(tile)
        assert tile["refine"] == "REPLACE"
        region = tile["boundingVolume"]["region"]
        assert 0.0 < region[0] < region[2] < math.pi
        assert region[4] <= region[5]
        if depth == 0:
            assert tile["geometricError"] == pytest.approx(summary["geometricError"])
            assert tile["geometricError"] > 0.0
        elif "children" in tile:
            assert tile["geometricError"] == pytest.approx(summary["geometricError"] / (2.0**depth))
        else:
            assert tile["geometricError"] == 0.0
    assert sorted(by_depth) == [0, 1]
    assert len(by_depth[0]) == 1 and len(by_depth[1]) == 1

    # 根瓦片是包围盒代理（无业务属性）；最细层保留属性且排除系统字段。
    root_b3dm = _parse_b3dm(tiles[root["content"]["uri"]])
    assert root_b3dm["batch_table"] == {}
    leaf_b3dm = _parse_b3dm(tiles[by_depth[1][0]["content"]["uri"]])
    assert leaf_b3dm["feature_table"]["BATCH_LENGTH"] == 5
    assert leaf_b3dm["batch_table"]["name"] == ["b0", "b1", "b2", "b3", "b4"]
    assert leaf_b3dm["batch_table"]["height"] == [10, 15, 20, 25, 30]
    assert leaf_b3dm["batch_table"]["base_z"] == [2, 2, 2, 2, 2]
    assert "ogc_fid" not in leaf_b3dm["batch_table"]
    material = leaf_b3dm["gltf"]["materials"][0]["pbrMetallicRoughness"]
    assert material["baseColorFactor"][:3] == pytest.approx([1.0, 0x88 / 255.0, 0.0])

    meta = json.loads((output_dir / "task-meta.json").read_text(encoding="utf-8"))
    for key, value in result.items():
        assert meta[key] == value
    assert meta["parameters"] == _tool_params(params)
    assert meta["inputs"] == [
        {"source": "workspace", "path": "inputs/buildings.geojson", "kind": "file"}
    ]
    assert meta["coordinateSystem"] == {"srid": 4326, "bboxSrid": 4326}
    assert progress == sorted(progress)
    assert progress[-1] <= 99
    assert max(progress) >= 85
    assert not storage.directory_upload_calls


# ---------------------------------------------------------------------------
# 高度字段语义、LOD=1、keepAttributes
# ---------------------------------------------------------------------------


def test_lod1_flat_keep_attributes_false_and_height_fallbacks(
    settings: Any, tmp_path: Path
) -> None:
    features = _buildings(5)
    features[0]["properties"]["height"] = None
    features[1]["properties"]["height"] = 20
    features[2]["properties"]["height"] = -5
    features[3]["properties"]["height"] = "abc"
    features[4]["properties"]["height"] = "25.5"
    data_dir, params = _workspace(
        tmp_path,
        features=features,
        tool={
            "heightField": "height",
            "lodLevels": 1,
            "keepAttributes": False,
            "defaultHeight": 15,
        },
    )
    repo, storage = InMemoryRepository(), FakeStorage()
    ctx, _, _ = _make_ctx(settings, repo, storage, params=params)
    ToolboxWhiteModel3DTilesHandler().run(ctx)
    output_dir = data_dir / "outputs" / "tiles3d" / "task_1"
    result = ctx.result_json
    summary = result["summary"]

    assert summary["lodLevels"] == 1
    assert summary["achievedLodLevels"] == 1
    assert summary["keepAttributes"] is False
    assert summary["tileCount"] == 1
    assert summary["featureCount"] == 5
    assert summary["heightRange"] == pytest.approx([15.0, 25.5])
    assert summary["elevationRange"] == pytest.approx([0.0, 25.5])
    assert summary["fallbackHeightCount"] == 3
    assert summary["fallbackBaseCount"] == 0
    assert summary["baseHeightField"] is None
    warnings = result["warnings"]
    assert any("3 个要素缺少有效 heightField" in item for item in warnings)
    assert not any("近似 LOD" in item for item in warnings)

    tileset, _ = _load_tileset(output_dir)
    root = tileset["root"]
    assert root["refine"] == "ADD"
    assert "children" not in root
    assert root["content"]["uri"] == "tiles/0.b3dm"
    assert tileset["geometricError"] == 0.0
    leaf = _parse_b3dm((output_dir / "tiles" / "0.b3dm").read_bytes())
    assert leaf["feature_table"]["BATCH_LENGTH"] == 5
    assert leaf["batch_table"] == {}

    meta = json.loads((output_dir / "task-meta.json").read_text(encoding="utf-8"))
    assert meta["parameters"] == _tool_params(params)


def test_absent_height_field_warns_and_uses_default(settings: Any, tmp_path: Path) -> None:
    _data_dir, params = _workspace(
        tmp_path,
        tool={
            "heightField": "not_there",
            "baseHeightField": "no_base",
            "defaultHeight": 12,
            "lodLevels": 1,
        },
    )
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    ToolboxWhiteModel3DTilesHandler().run(ctx)
    result = ctx.result_json
    warnings = result["warnings"]
    assert any("未出现在任何要素属性中" in item and "not_there" in item for item in warnings)
    assert any("no_base" in item and "底面高程按 0" in item for item in warnings)
    assert result["summary"]["fallbackHeightCount"] == 5
    assert result["summary"]["fallbackBaseCount"] == 5
    assert result["summary"]["heightRange"] == pytest.approx([12.0, 12.0])
    assert result["summary"]["elevationRange"] == pytest.approx([0.0, 12.0])


def test_hundred_percent_fallback_when_height_values_invalid(settings: Any, tmp_path: Path) -> None:
    features = _buildings(2)
    for feature in features:
        feature["properties"]["height"] = ""
    _data_dir, params = _workspace(
        tmp_path,
        features=features,
        tool={"heightField": "height", "baseHeightField": "base_z", "lodLevels": 1},
    )
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    ToolboxWhiteModel3DTilesHandler().run(ctx)
    summary = ctx.result_json["summary"]
    assert summary["fallbackHeightCount"] == 2
    assert summary["fallbackBaseCount"] == 0
    assert summary["heightRange"] == pytest.approx([10.0, 10.0])
    assert summary["elevationRange"] == pytest.approx([2.0, 12.0])


# ---------------------------------------------------------------------------
# LOD 层级
# ---------------------------------------------------------------------------


def test_lod4_layers_regions_and_leaf_coverage(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(
        tmp_path,
        features=_buildings(9),
        tool={"heightField": "height", "baseHeightField": "base_z", "lodLevels": 4},
    )
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    ToolboxWhiteModel3DTilesHandler().run(ctx)
    output_dir = data_dir / "outputs" / "tiles3d" / "task_1"
    tileset, _ = _load_tileset(output_dir)
    summary = ctx.result_json["summary"]
    assert summary["lodLevels"] == 4
    assert summary["achievedLodLevels"] == 4
    assert not any("要素数量不足以构建" in item for item in ctx.result_json["warnings"])
    tiles = _output_tiles(output_dir)
    nodes = _walk_tiles(tileset["root"])
    assert len(tiles) == summary["tileCount"] == len(nodes)
    assert max(depth for _, depth in nodes) == 3
    # 根区域覆盖全部子区域，几何误差逐层减半、叶子为 0。
    by_uri = {tile["content"]["uri"]: (tile, depth) for tile, depth in nodes}
    leaf_names: list[str] = []
    leaf_tiles = 0
    proxy_tiles = 0
    for tile, depth in nodes:
        assert tile["refine"] == "REPLACE"
        for child in tile.get("children", []):
            parent_region = tile["boundingVolume"]["region"]
            child_region = child["boundingVolume"]["region"]
            assert child_region[0] >= parent_region[0] - 1e-12
            assert child_region[1] >= parent_region[1] - 1e-12
            assert child_region[2] <= parent_region[2] + 1e-12
            assert child_region[3] <= parent_region[3] + 1e-12
            assert child_region[4] >= parent_region[4] - 1e-9
            assert child_region[5] <= parent_region[5] + 1e-9
        if "children" in tile:
            assert tile["geometricError"] == pytest.approx(summary["geometricError"] / (2.0**depth))
        else:
            assert tile["geometricError"] == 0.0
        parsed = _parse_b3dm(tiles[tile["content"]["uri"]])
        if parsed["batch_table"]:
            leaf_tiles += 1
            leaf_names.extend(parsed["batch_table"]["name"])
        else:
            proxy_tiles += 1
    assert leaf_tiles >= 2
    assert proxy_tiles == len(nodes) - leaf_tiles
    assert sorted(leaf_names) == [f"b{index}" for index in range(9)]
    # 每个内容 URI 都被 tileset 引用且唯一。
    assert len(by_uri) == len(nodes)
    assert set(by_uri) == set(tiles)
    # 根瓦片带 transform，子瓦片不重复带 transform；根为代理瓦片。
    assert "transform" in tileset["root"]
    for tile, depth in nodes:
        if depth > 0:
            assert "transform" not in tile
    root_parsed = _parse_b3dm(tiles[tileset["root"]["content"]["uri"]])
    assert root_parsed["batch_table"] == {}
    assert summary["proxyTriangleCount"] > 0
    assert summary["triangleCount"] == 9 * 12
    assert summary["featureCount"] == 9


def test_lod_requested_above_feature_count_reports_achieved(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(
        tmp_path,
        features=_buildings(1),
        tool={"heightField": "height", "lodLevels": 4},
    )
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    ToolboxWhiteModel3DTilesHandler().run(ctx)
    output_dir = data_dir / "outputs" / "tiles3d" / "task_1"
    summary = ctx.result_json["summary"]
    assert summary["lodLevels"] == 4
    assert summary["achievedLodLevels"] == 2
    assert summary["tileCount"] == 2
    assert any(
        "要素数量不足以构建 4 级 LOD，实际生成 2 级" in item for item in ctx.result_json["warnings"]
    )
    tileset, _ = _load_tileset(output_dir)
    assert max(depth for _, depth in _walk_tiles(tileset["root"])) == 1


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "message"),
    [
        ({}, "缺少必填参数 heightField"),
        ({"heightField": ""}, "缺少必填参数 heightField"),
        ({"heightField": 123}, "必须是字符串字段名"),
        ({"heightField": "bad-name"}, "字段名非法"),
        ({"heightField": "1height"}, "字段名非法"),
        ({"heightField": "x" * 65}, "字段名非法"),
        ({"heightField": "height", "baseHeightField": "bad field"}, "字段名非法"),
        ({"heightField": "height", "baseHeightField": 7}, "必须是字符串字段名"),
        ({"heightField": "height", "heightScale": 0}, "大于 0"),
        ({"heightField": "height", "heightScale": -1}, "大于 0"),
        ({"heightField": "height", "heightScale": "abc"}, "必须是数值"),
        ({"heightField": "height", "heightScale": True}, "必须是数值"),
        ({"heightField": "height", "heightScale": float("nan")}, "有限数值"),
        ({"heightField": "height", "defaultHeight": 0}, "大于 0"),
        ({"heightField": "height", "defaultHeight": -2}, "大于 0"),
        ({"heightField": "height", "color": "red"}, "颜色格式非法"),
        ({"heightField": "height", "color": "#12345"}, "颜色格式非法"),
        ({"heightField": "height", "color": 123}, "颜色字符串"),
        ({"heightField": "height", "textureMode": "glass"}, "textureMode"),
        ({"heightField": "height", "lodLevels": 0}, "lodLevels"),
        ({"heightField": "height", "lodLevels": 5}, "lodLevels"),
        ({"heightField": "height", "lodLevels": 2.5}, "lodLevels"),
        ({"heightField": "height", "lodLevels": "x"}, "lodLevels"),
        ({"heightField": "height", "keepAttributes": "maybe"}, "布尔值"),
        ({"heightField": "height", "draco": "maybe"}, "布尔值"),
    ],
)
def test_invalid_tool_params_rejected_before_output(
    settings: Any, tmp_path: Path, tool: dict[str, Any], message: str
) -> None:
    data_dir, params = _workspace(tmp_path, tool=tool)
    output_dir = data_dir / "outputs" / "tiles3d" / "task_1"
    ctx, progress, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    with pytest.raises(HandlerError, match=message):
        ToolboxWhiteModel3DTilesHandler().run(ctx)
    assert not (output_dir / "tileset.json").exists()
    assert not (output_dir / "task-meta.json").exists()
    assert ctx.result_json == {}
    assert progress == []


def test_facade_and_draco_rejected_with_chinese_reason(settings: Any, tmp_path: Path) -> None:
    for tool, fragment in (
        ({"heightField": "height", "textureMode": "facade"}, "facade"),
        ({"heightField": "height", "draco": True}, "Draco"),
    ):
        data_dir, params = _workspace(tmp_path, tool=tool)
        output_dir = data_dir / "outputs" / "tiles3d" / "task_1"
        ctx, progress, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
        with pytest.raises(HandlerError, match=fragment):
            ToolboxWhiteModel3DTilesHandler().run(ctx)
        assert not (output_dir / "tileset.json").exists()
        assert ctx.result_json == {}
        assert progress == []


def test_parse_options_defaults_and_overrides() -> None:
    options = parse_white_model_options({"heightField": "h"})
    assert options.height_field == "h"
    assert options.base_height_field is None
    assert options.height_scale == 1.0
    assert options.default_height == 10.0
    assert options.color_hex == "#E2E8F0"
    assert options.texture_mode == "none"
    assert options.lod_levels == 2
    assert options.keep_attributes is True
    assert options.draco is False
    tuned = parse_white_model_options(
        {
            "heightField": "h",
            "baseHeightField": "b",
            "heightScale": "2.5",
            "defaultHeight": 5,
            "color": "#abc",
            "textureMode": "NONE",
            "lodLevels": "3",
            "keepAttributes": "false",
            "draco": "false",
        }
    )
    assert tuned.height_scale == 2.5
    assert tuned.default_height == 5.0
    assert tuned.color_hex == "#AABBCC"
    assert tuned.color_rgb == pytest.approx((170 / 255, 187 / 255, 204 / 255))
    assert tuned.lod_levels == 3
    assert tuned.keep_attributes is False
    assert parse_white_model_options({"heightField": "h", "lodLevels": 1}).lod_levels == 1


# ---------------------------------------------------------------------------
# 输入定位、候选回退与路径安全
# ---------------------------------------------------------------------------


def test_no_candidates_and_single_geojson_priority(tmp_path: Path, settings: Any) -> None:
    data_dir, _ = _workspace(tmp_path, input_paths=("inputs/notes.txt",))
    (data_dir / "inputs" / "notes.txt").write_text("hello", encoding="utf-8")
    assert locate_vector_candidates([data_dir / "inputs" / "notes.txt"]) == []
    ctx, _, _ = _make_ctx(
        settings,
        InMemoryRepository(),
        FakeStorage(),
        params={
            "dataDir": str(data_dir),
            "outputDir": "outputs/tiles3d/task_1",
            "inputMode": "workspace",
            "inputPaths": ["inputs/notes.txt"],
            "registerAsDataset": False,
            "heightField": "height",
        },
    )
    with pytest.raises(HandlerError, match="未在输入路径中找到矢量面文件"):
        ToolboxWhiteModel3DTilesHandler().run(ctx)

    _write_json(
        data_dir / "inputs" / "b.json",
        _feature_collection(_buildings(2)),
    )
    candidates = locate_vector_candidates([data_dir / "inputs" / "b.json"])
    assert [path.name for path in candidates] == ["b.json"]


@pytest.mark.parametrize(
    ("input_paths", "message"),
    [
        ([], "非空路径列表"),
        (["../escape.geojson"], "上级跳转"),
        (["/absolute/escape.geojson"], "绝对路径"),
        (["C:/absolute/escape.geojson"], "绝对路径"),
        (["inputs\\bad.geojson"], "反斜杠"),
        (["inputs/vsicurl/http://evil/x.geojson"], "虚拟路径"),
        (["inputs/vsis3/bucket/key.geojson"], "虚拟路径"),
        (["inputs/missing.geojson"], "不存在"),
    ],
)
def test_path_traversal_and_virtual_paths_rejected(
    settings: Any,
    tmp_path: Path,
    input_paths: list[str],
    message: str,
) -> None:
    data_dir, params = _workspace(tmp_path)
    _write_json(tmp_path / "escape.geojson", _feature_collection(_buildings(1)))
    params["inputPaths"] = input_paths
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    with pytest.raises(HandlerError, match=message):
        ToolboxWhiteModel3DTilesHandler().run(ctx)
    assert not (data_dir / "outputs" / "tiles3d" / "task_1" / "task-meta.json").exists()


def test_invalid_geojson_and_non_polygon_inputs(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path)
    bad_json = data_dir / "inputs" / "bad.geojson"
    bad_json.write_text("{not json", encoding="utf-8")
    params["inputPaths"] = ["inputs/bad.geojson"]
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    with pytest.raises(HandlerError, match="不是合法 JSON"):
        ToolboxWhiteModel3DTilesHandler().run(ctx)

    points = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [116.4, 39.9]},
                "properties": {"height": 5},
            }
        ],
    }
    _write_json(data_dir / "inputs" / "points.geojson", points)
    params["inputPaths"] = ["inputs/points.geojson"]
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    with pytest.raises(HandlerError, match="未包含可挤出的 Polygon/MultiPolygon 面要素"):
        ToolboxWhiteModel3DTilesHandler().run(ctx)

    out_of_range = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[200.0, 39.0], [201.0, 39.0], [201.0, 40.0], [200.0, 39.0]]],
                },
                "properties": {"height": 5},
            }
        ],
    }
    _write_json(data_dir / "inputs" / "oob.geojson", out_of_range)
    params["inputPaths"] = ["inputs/oob.geojson"]
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    with pytest.raises(HandlerError, match="未包含可挤出的 Polygon/MultiPolygon 面要素"):
        ToolboxWhiteModel3DTilesHandler().run(ctx)


def test_candidate_fallback_to_lower_priority_file(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path, input_paths=("inputs/mix",))
    mix = data_dir / "inputs" / "mix"
    mix.mkdir()
    (mix / "a.geojson").write_text("{broken", encoding="utf-8")
    _write_json(mix / "b.json", _feature_collection(_buildings(3)))
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    ToolboxWhiteModel3DTilesHandler().run(ctx)
    result = ctx.result_json
    assert result["summary"]["sourceFile"] == "b.json"
    assert result["summary"]["featureCount"] == 3
    assert any("候选矢量文件" in item and "a.geojson" in item for item in result["warnings"])


# ---------------------------------------------------------------------------
# 真实 GDAL：Shapefile / GeoPackage / ZIP / 候选优先级
# ---------------------------------------------------------------------------


def test_shapefile_input_with_prj_reprojects_to_wgs84(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path, input_paths=("inputs/shp/parcels.shp",))
    shp_dir = data_dir / "inputs" / "shp"
    shp_dir.mkdir()
    source = data_dir / "inputs" / "buildings.geojson"
    run_gdal_tool(
        settings.gdal_bin_dir,
        [
            "ogr2ogr",
            "-f",
            "ESRI Shapefile",
            "-t_srs",
            "EPSG:3857",
            str(shp_dir / "parcels.shp"),
            str(source),
        ],
    )
    assert (shp_dir / "parcels.prj").is_file()
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    ToolboxWhiteModel3DTilesHandler().run(ctx)
    summary = ctx.result_json["summary"]
    assert summary["sourceFile"] == "parcels.shp"
    assert summary["featureCount"] == 5
    # 源数据为 EPSG:3857，经 ogr2ogr 重投影回 WGS84 后范围应与原始 GeoJSON 一致。
    assert summary["bbox"] == pytest.approx([116.4, 39.9, 116.408, 39.905], abs=1e-4)
    assert ctx.result_json["srid"] == 4326


def test_shapefile_missing_prj_warns_and_assumes_wgs84(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path, input_paths=("inputs/shp/parcels.shp",))
    shp_dir = data_dir / "inputs" / "shp"
    shp_dir.mkdir()
    source = data_dir / "inputs" / "buildings.geojson"
    run_gdal_tool(
        settings.gdal_bin_dir,
        ["ogr2ogr", "-f", "ESRI Shapefile", str(shp_dir / "parcels.shp"), str(source)],
    )
    (shp_dir / "parcels.prj").unlink()
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    ToolboxWhiteModel3DTilesHandler().run(ctx)
    assert ctx.result_json["summary"]["featureCount"] == 5
    assert ctx.result_json["summary"]["bbox"] == pytest.approx([116.4, 39.9, 116.408, 39.905])
    assert any("缺少 .prj" in item for item in ctx.result_json["warnings"])


def test_shapefile_missing_sidecar_rejected_with_clear_message(
    settings: Any, tmp_path: Path
) -> None:
    data_dir, params = _workspace(tmp_path, input_paths=("inputs/bare/parcels.shp",))
    shp_dir = data_dir / "inputs" / "bare"
    shp_dir.mkdir()
    source = data_dir / "inputs" / "buildings.geojson"
    built = tmp_path / "built_shp"
    built.mkdir()
    run_gdal_tool(
        settings.gdal_bin_dir,
        ["ogr2ogr", "-f", "ESRI Shapefile", str(built / "parcels.shp"), str(source)],
    )
    (shp_dir / "parcels.shp").write_bytes((built / "parcels.shp").read_bytes())
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    with pytest.raises(HandlerError, match="sidecar") as excinfo:
        ToolboxWhiteModel3DTilesHandler().run(ctx)
    assert "parcels.shx" in str(excinfo.value)
    assert "parcels.dbf" in str(excinfo.value)


def test_gpkg_with_ogc_fid_attribute_and_zip_shapefile(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path, input_paths=("inputs/buildings.gpkg",))
    source = data_dir / "inputs" / "buildings.geojson"
    gpkg = data_dir / "inputs" / "buildings.gpkg"
    run_gdal_tool(
        settings.gdal_bin_dir,
        ["ogr2ogr", "-f", "GPKG", str(gpkg), str(source)],
    )
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    ToolboxWhiteModel3DTilesHandler().run(ctx)
    result = ctx.result_json
    assert result["summary"]["sourceFile"] == "buildings.gpkg"
    assert result["summary"]["featureCount"] == 5
    assert result["summary"]["bbox"] == pytest.approx([116.4, 39.9, 116.408, 39.905])
    output_dir = data_dir / "outputs" / "tiles3d" / "task_1"
    tileset, _ = _load_tileset(output_dir)
    leaf_uris = [
        tile["content"]["uri"] for tile, depth in _walk_tiles(tileset["root"]) if depth == 1
    ]
    leaf = _parse_b3dm((output_dir / leaf_uris[0]).read_bytes())
    assert sorted(leaf["batch_table"]) == ["base_z", "height", "name"]
    assert "ogc_fid" not in leaf["batch_table"]

    # ZIP 内 Shapefile（含 sidecar）由基座安全解包后读取。
    shp_dir = tmp_path / "zip_src"
    shp_dir.mkdir()
    run_gdal_tool(
        settings.gdal_bin_dir,
        ["ogr2ogr", "-f", "ESRI Shapefile", str(shp_dir / "parcels.shp"), str(source)],
    )
    zip_path = data_dir / "inputs" / "parcels.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for member in sorted(shp_dir.iterdir()):
            archive.write(member, arcname=f"parcels/{member.name}")
    params2 = dict(params)
    params2["inputPaths"] = ["inputs/parcels.zip"]
    params2["outputDir"] = "outputs/tiles3d/task_2"
    params2["lodLevels"] = 1
    ctx2, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params2, job_id=2)
    ToolboxWhiteModel3DTilesHandler().run(ctx2)
    assert ctx2.result_json["summary"]["sourceFile"] == "parcels.shp"
    assert ctx2.result_json["summary"]["featureCount"] == 5
    assert (data_dir / "outputs" / "tiles3d" / "task_2" / "tileset.json").is_file()


def test_candidate_priority_prefers_gpkg_over_geojson_and_shp(
    settings: Any, tmp_path: Path
) -> None:
    data_dir, params = _workspace(tmp_path)
    source_five = data_dir / "inputs" / "buildings.geojson"
    three = _write_json(data_dir / "inputs" / "three.geojson", _feature_collection(_buildings(3)))
    # 目录 1：gpkg(5 要素) + geojson(3 要素) → 选 gpkg。
    folder1 = data_dir / "inputs" / "with_gpkg"
    folder1.mkdir()
    run_gdal_tool(
        settings.gdal_bin_dir,
        ["ogr2ogr", "-f", "GPKG", str(folder1 / "data.gpkg"), str(source_five)],
    )
    (folder1 / "data.geojson").write_bytes(three.read_bytes())
    # 目录 2：geojson(3 要素) + shp(5 要素) + 无效 metadata.json → 选 geojson。
    folder2 = data_dir / "inputs" / "with_geojson"
    folder2.mkdir()
    (folder2 / "data.geojson").write_bytes(three.read_bytes())
    run_gdal_tool(
        settings.gdal_bin_dir,
        ["ogr2ogr", "-f", "ESRI Shapefile", str(folder2 / "data.shp"), str(source_five)],
    )
    (folder2 / "metadata.json").write_text("{}", encoding="utf-8")
    # 目录 3：shp(5 要素) + 无效 metadata.json → 选 shp。
    folder3 = data_dir / "inputs" / "with_shp"
    folder3.mkdir()
    run_gdal_tool(
        settings.gdal_bin_dir,
        ["ogr2ogr", "-f", "ESRI Shapefile", str(folder3 / "data.shp"), str(source_five)],
    )
    (folder3 / "metadata.json").write_text("{}", encoding="utf-8")

    for index, (folder, expected_name, expected_count) in enumerate(
        [
            ("with_gpkg", "data.gpkg", 5),
            ("with_geojson", "data.geojson", 3),
            ("with_shp", "data.shp", 5),
        ],
        start=1,
    ):
        current = dict(params)
        current["inputPaths"] = [f"inputs/{folder}"]
        current["outputDir"] = f"outputs/tiles3d/task_{index}"
        current["lodLevels"] = 1
        ctx, _, _ = _make_ctx(
            settings, InMemoryRepository(), FakeStorage(), params=current, job_id=index
        )
        ToolboxWhiteModel3DTilesHandler().run(ctx)
        summary = ctx.result_json["summary"]
        assert summary["sourceFile"] == expected_name, folder
        assert summary["featureCount"] == expected_count, folder
        assert any("候选矢量文件" in item for item in ctx.result_json["warnings"])


# ---------------------------------------------------------------------------
# dataset 模式与注册
# ---------------------------------------------------------------------------


def test_dataset_mode_downloads_raw_vector_and_reads_it(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path, input_paths=())
    raw = tmp_path / "raw_parcels.geojson"
    _write_json(raw, _feature_collection(_buildings(4)))
    repo, storage = InMemoryRepository(), FakeStorage(raw_files={"raw/vec/parcels.geojson": raw})
    repo.add_dataset(
        9,
        category="vector",
        raw_key="raw/vec/parcels.geojson",
        status="ready",
        bbox=(116.4, 39.9, 116.41, 39.91),
        center_lng=116.405,
        center_lat=39.905,
    )
    params["inputMode"] = "dataset"
    params["inputPaths"] = []
    params["sourceDatasetId"] = 9
    ctx, _, _ = _make_ctx(settings, repo, storage, params=params, dataset_id=None)
    ToolboxWhiteModel3DTilesHandler().run(ctx)
    result = ctx.result_json
    assert result["inputMode"] == "dataset"
    assert result["summary"]["featureCount"] == 4
    assert storage.download_requests == ["raw/vec/parcels.geojson"]
    meta = json.loads(
        (data_dir / "outputs" / "tiles3d" / "task_1" / "task-meta.json").read_text(encoding="utf-8")
    )
    assert meta["inputs"][0]["source"] == "dataset"
    assert meta["inputs"][0]["datasetId"] == 9
    assert meta["parameters"] == _tool_params(params)


def test_register_true_uploads_models_prefix_and_returns_update(
    settings: Any, tmp_path: Path
) -> None:
    data_dir, params = _workspace(
        tmp_path,
        register=True,
        target_id=20,
        tool={"heightField": "height", "baseHeightField": "base_z"},
    )
    repo, storage = InMemoryRepository(), FakeStorage()
    repo.add_dataset(20, category="model_3d", status="processing")
    ctx, _, _ = _make_ctx(settings, repo, storage, params=params, job_id=7, dataset_id=20)
    update = ToolboxWhiteModel3DTilesHandler().run(ctx)

    output_dir = data_dir / "outputs" / "tiles3d" / "task_1"
    result = ctx.result_json
    assert result["registered"] is True
    assert result["datasetId"] == 20
    assert result["artifactKey"] == "models/20/tileset.json"
    assert result["bucket"] == "gis-models"
    assert result["prefix"] == "models/20"
    assert result["files"] == [
        {"path": "tiles/0.b3dm", "size": (output_dir / "tiles" / "0.b3dm").stat().st_size},
        {"path": "tiles/1.b3dm", "size": (output_dir / "tiles" / "1.b3dm").stat().st_size},
        {"path": "tileset.json", "size": (output_dir / "tileset.json").stat().st_size},
    ]

    assert update.status == "ready"
    assert update.artifact_key == "models/20/tileset.json"
    assert update.srid == 4326
    assert update.bbox == pytest.approx((116.4, 39.9, 116.408, 39.905))
    assert update.center_lng == pytest.approx(116.404)
    assert update.center_lat == pytest.approx(39.9025)
    assert update.center_alt == pytest.approx(17.0)
    meta_json = update.meta_json
    assert meta_json["kind"] == "toolbox"
    assert meta_json["generator"] == "toolbox_white_model_3dtiles"
    assert meta_json["toolboxTool"] == "toolbox_white_model_3dtiles"
    assert meta_json["artifactBucket"] == "gis-models"
    assert meta_json["artifactPrefix"] == "models/20"
    assert meta_json["outputDir"] == "outputs/tiles3d/task_1"
    assert meta_json["taskMeta"] == "outputs/tiles3d/task_1/task-meta.json"
    assert meta_json["featureCount"] == 5
    assert meta_json["triangleCount"] == 60
    assert meta_json["tileCount"] == 2
    assert meta_json["lodLevels"] == 2
    assert meta_json["achievedLodLevels"] == 2
    assert meta_json["modelFormat"] == "3dtiles"
    assert meta_json["contentFormat"] == "b3dm"
    assert meta_json["draco"] is False
    assert meta_json["keepAttributes"] is True
    assert meta_json["origin"] == {"lng": 116.404, "lat": 39.9025, "alt": 0.0}
    assert meta_json["bbox"] == pytest.approx([116.4, 39.9, 116.408, 39.905])
    assert meta_json["srid"] == 4326
    assert meta_json["fileCount"] == 3

    assert len(storage.directory_upload_calls) == 1
    call = storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-models"
    assert call["prefix"] == "models/20"
    assert set(call["keys"]) == {
        "models/20/tileset.json",
        "models/20/tiles/0.b3dm",
        "models/20/tiles/1.b3dm",
    }
    assert "models/20/task-meta.json" not in storage.uploaded
    assert storage.uploaded["models/20/tileset.json"] == (output_dir / "tileset.json").read_bytes()
    assert (
        storage.uploaded["models/20/tiles/1.b3dm"] == (output_dir / "tiles" / "1.b3dm").read_bytes()
    )

    task_meta = json.loads((output_dir / "task-meta.json").read_text(encoding="utf-8"))
    for key, value in result.items():
        assert task_meta[key] == value
    assert task_meta["registered"] is True
    assert task_meta["datasetId"] == 20
    assert task_meta["parameters"] == _tool_params(params)
    assert task_meta["coordinateSystem"] == {"srid": 4326, "bboxSrid": 4326}


# ---------------------------------------------------------------------------
# 取消与失败清理
# ---------------------------------------------------------------------------


def test_cancel_during_build_cleans_output_and_raises(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path)
    output_dir = data_dir / "outputs" / "tiles3d" / "task_1"
    (output_dir / "tiles").mkdir(parents=True)
    (output_dir / "tiles" / "0.b3dm").write_bytes(b"stale")
    (output_dir / "tileset.json").write_text("stale", encoding="utf-8")

    def on_progress(value: int, event: threading.Event) -> None:
        if value >= 30:
            event.set()

    ctx, progress, _ = _make_ctx(
        settings,
        InMemoryRepository(),
        FakeStorage(),
        params=params,
        on_progress=on_progress,
    )
    with pytest.raises(TaskCanceledError):
        ToolboxWhiteModel3DTilesHandler().run(ctx)
    assert not (output_dir / "tileset.json").exists()
    assert not (output_dir / "tiles").exists()
    assert ctx.result_json == {}
    assert 30 in progress


def test_build_failure_cleans_stale_outputs(
    settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir, params = _workspace(tmp_path)
    output_dir = data_dir / "outputs" / "tiles3d" / "task_1"
    (output_dir / "tiles").mkdir(parents=True)
    (output_dir / "tiles" / "0.b3dm").write_bytes(b"stale")
    (output_dir / "tileset.json").write_text("stale", encoding="utf-8")
    (output_dir / "task-meta.json").write_text("stale", encoding="utf-8")

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise ExtrusionError("模拟几何失败")

    monkeypatch.setattr(white_model_module, "build_white_model_package", boom)
    ctx, _, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    with pytest.raises(HandlerError, match="模拟几何失败"):
        ToolboxWhiteModel3DTilesHandler().run(ctx)
    assert not (output_dir / "tileset.json").exists()
    assert not (output_dir / "tiles").exists()
    assert not (output_dir / "task-meta.json").exists()
    assert ctx.result_json == {}


# ---------------------------------------------------------------------------
# 纯函数：GeoJSON 解析、bbox、高度字段、LOD 装配
# ---------------------------------------------------------------------------


def test_parse_geojson_payload_variants() -> None:
    polygon = {
        "type": "Polygon",
        "coordinates": _square(116.4, 39.9),
    }
    multipolygon = {
        "type": "MultiPolygon",
        "coordinates": [_square(116.4, 39.9), _square(116.5, 39.8)],
    }
    collection = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": polygon, "properties": {"height": 5}},
            {"type": "Feature", "geometry": multipolygon, "properties": {"height": 6}},
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1, 2]}},
            {"type": "Feature", "geometry": None, "properties": {}},
            {
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[200.0, 39.0], [201.0, 39.0], [201.0, 40.0]]],
                },
                "properties": {},
            },
            {
                "type": "Feature",
                "geometry": {
                    "type": "GeometryCollection",
                    "geometries": [
                        {"type": "Point", "coordinates": [1, 2]},
                        polygon,
                    ],
                },
                "properties": {"height": 8},
            },
        ],
    }
    parsed = parse_geojson_payload(collection)
    assert len(parsed.features) == 3
    assert parsed.skipped_non_polygon == 2
    assert parsed.skipped_invalid_geometry == 1
    assert parsed.features[0].properties == {"height": 5}
    assert len(parsed.features[1].polygons) == 2
    assert len(parsed.features[2].polygons) == 1
    assert vector_bbox(parsed.features) == pytest.approx((116.4, 39.8, 116.502, 39.902))

    single = parse_geojson_payload({"type": "Feature", "geometry": polygon, "properties": {}})
    assert len(single.features) == 1
    bare = parse_geojson_payload(polygon)
    assert len(bare.features) == 1 and bare.features[0].properties == {}
    as_array = parse_geojson_payload(
        [{"type": "Feature", "geometry": polygon, "properties": {"a": 1}}]
    )
    assert len(as_array.features) == 1
    with pytest.raises(WhiteModelError, match="不是受支持的 GeoJSON"):
        parse_geojson_payload({"type": "Topology"})
    with pytest.raises(WhiteModelError, match="不是合法 JSON"):
        parse_geojson_text("{oops")
    assert vector_bbox([]) is None


def test_build_extrude_features_height_semantics() -> None:
    raw = [
        RawPolygonFeature(
            polygons=[_square(116.4, 39.9)],
            properties={
                "h": 10,
                "b": 3,
                "name": "a",
                "ogc_fid": 1,
                "geom": "x",
                "flag": True,
                "none": None,
            },
        ),
        RawPolygonFeature(polygons=[_square(116.4, 39.9)], properties={"h": None, "b": None}),
        RawPolygonFeature(polygons=[_square(116.4, 39.9)], properties={"h": -1, "b": "abc"}),
        RawPolygonFeature(polygons=[_square(116.4, 39.9)], properties={"h": "12.5", "b": 1.5}),
        RawPolygonFeature(polygons=[_square(116.4, 39.9)], properties={}),
    ]
    outcome = build_extrude_features(
        raw,
        height_field="h",
        base_field="b",
        height_scale=2.0,
        default_height=7.0,
        keep_attributes=True,
    )
    assert len(outcome.features) == 5
    assert outcome.height_field_present is True
    assert outcome.base_field_present is True
    assert outcome.fallback_height_count == 3
    assert outcome.fallback_base_count == 3
    tops = [(feature.base_height, feature.top_height) for feature in outcome.features]
    assert tops == [(3.0, 23.0), (0.0, 14.0), (0.0, 14.0), (1.5, 26.5), (0.0, 14.0)]
    properties = outcome.features[0].properties
    assert properties["name"] == "a"
    assert properties["flag"] is True and properties["none"] is None
    assert "ogc_fid" not in properties and "geom" not in properties

    stripped = build_extrude_features(
        raw,
        height_field="h",
        base_field=None,
        height_scale=1.0,
        default_height=7.0,
        keep_attributes=False,
    )
    assert all(feature.properties == {} for feature in stripped.features)
    assert stripped.base_field_present is False
    assert stripped.fallback_base_count == 0
    assert (stripped.features[0].base_height, stripped.features[0].top_height) == (0.0, 10.0)

    absent = build_extrude_features(
        raw[:1],
        height_field="missing",
        base_field="missing_base",
        height_scale=1.0,
        default_height=7.0,
    )
    assert absent.height_field_present is False
    assert absent.base_field_present is False
    assert absent.fallback_height_count == 1

    with pytest.raises(WhiteModelError, match="heightScale"):
        build_extrude_features(
            raw[:1], height_field="h", base_field=None, height_scale=0, default_height=7.0
        )
    with pytest.raises(WhiteModelError, match="defaultHeight"):
        build_extrude_features(
            raw[:1], height_field="h", base_field=None, height_scale=1.0, default_height=0
        )


def test_build_white_model_package_lod_validation_and_origin() -> None:
    features = tuple(
        build_extrude_features(
            [RawPolygonFeature(polygons=[_square(116.4 + index * 0.001, 39.9)], properties={})],
            height_field="h",
            base_field=None,
            height_scale=1.0,
            default_height=10.0,
        ).features[0]
        for index in range(4)
    )
    with pytest.raises(WhiteModelError, match="lodLevels"):
        build_white_model_package(features, origin_lng=116.4, origin_lat=39.9, lod_levels=5)
    with pytest.raises(ExtrusionError, match="没有可挤出"):
        build_white_model_package((), origin_lng=116.4, origin_lat=39.9)
    with pytest.raises(ExtrusionError, match="原点"):
        build_white_model_package(features, origin_lng=float("nan"), origin_lat=39.9)

    package = build_white_model_package(
        features, origin_lng=116.4, origin_lat=39.9, lod_levels=2, keep_attributes=True
    )
    assert package.lod_levels == 2
    assert package.achieved_lod_levels == 2
    assert package.keep_attributes is True
    assert package.feature_count == 4
    assert package.tile_count == len(_walk_tiles(package.tileset["root"]))
    assert package.tileset["root"]["transform"] == pytest.approx(
        enu_to_ecef_transform(116.4, 39.9, 0.0)
    )
    assert package.total_bytes == sum(len(value) for value in package.files.values())
    assert all(not feature.properties for feature in features)  # 输入要素本身不带属性

    # features 带属性时 keep_attributes=False 也必须清空 Batch Table。
    with_attrs = tuple(
        ExtrudeFeature(
            properties={"name": "x"},
            polygons=feature.polygons,
            base_height=feature.base_height,
            top_height=feature.top_height,
        )
        for feature in features
    )
    stripped = build_white_model_package(
        with_attrs, origin_lng=116.4, origin_lat=39.9, lod_levels=1, keep_attributes=False
    )
    assert all(batch == {} for batch in _batch_tables(stripped.files))


def _batch_tables(files: dict[str, bytes]) -> list[dict[str, Any]]:
    return [
        _parse_b3dm(data)["batch_table"]
        for relative, data in files.items()
        if relative.endswith(".b3dm")
    ]
