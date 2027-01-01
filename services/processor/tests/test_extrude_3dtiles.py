"""``extrude_3dtiles`` 白模算子单元测试：几何三角化、b3dm/GLB 结构、参数安全与回写。"""

from __future__ import annotations

import json
import math
import struct
import threading
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository

from gis_processor.handlers import build_default_registry
from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.extrude_3dtiles import Extrude3DTilesHandler, _resolve_tile_limits
from gis_processor.handlers.extrude_mesh import (
    DEFAULT_MAX_FEATURES_PER_TILE,
    DEFAULT_MAX_TRIANGLES_PER_TILE,
    ExtrudeFeature,
    ExtrusionError,
    build_b3dm,
    build_extrusion_package,
    build_extrusion_package_streaming,
    triangulate_polygon_with_holes,
)
from gis_processor.handlers.model3d import enu_to_ecef_transform
from gis_processor.metrics import Metrics
from gis_processor.models import Job, JobMessage, VectorTableMetadata
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController


@pytest.fixture
def settings(gdal_settings: Any) -> Any:
    """沿用 conftest 的临时目录/GDAL 假配置。"""

    return gdal_settings


# ---------------------------------------------------------------------------
# 解析 helpers
# ---------------------------------------------------------------------------


def _signed_area(ring: list[tuple[float, float]]) -> float:
    return 0.5 * sum(
        ring[i][0] * ring[(i + 1) % len(ring)][1] - ring[(i + 1) % len(ring)][0] * ring[i][1]
        for i in range(len(ring))
    )


def _tri_area(triangles: list[tuple[Any, Any, Any]]) -> float:
    total = 0.0
    for a, b, c in triangles:
        total += abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2.0
    return total


def _parse_b3dm(raw: bytes) -> dict[str, Any]:
    magic, version, total, ft_len, ft_bin, bt_len, bt_bin = struct.unpack_from("<4sIIIIII", raw, 0)
    assert magic == b"b3dm" and version == 1
    assert total == len(raw)
    assert ft_bin == 0 and bt_bin == 0
    glb_offset = 28 + ft_len + bt_len
    assert glb_offset % 8 == 0, "嵌入 GLB 必须从 8 字节边界开始"
    feature_table = json.loads(raw[28 : 28 + ft_len])
    batch_table = json.loads(raw[28 + ft_len : glb_offset])

    glb = raw[glb_offset:]
    glb_magic, glb_version, glb_length = struct.unpack_from("<4sII", glb, 0)
    assert glb_magic == b"glTF" and glb_version == 2
    assert glb_length == len(glb)
    chunks: dict[str, bytes] = {}
    offset = 12
    while offset < len(glb):
        chunk_length, chunk_type = struct.unpack_from("<I4s", glb, offset)
        offset += 8
        chunks[chunk_type.strip(b"\x00").decode("ascii")] = glb[offset : offset + chunk_length]
        offset += chunk_length
    assert offset == len(glb)
    gltf = json.loads(chunks["JSON"])
    binary = chunks["BIN"]

    def read_accessor(index: int) -> list[Any]:
        accessor = gltf["accessors"][index]
        view = gltf["bufferViews"][accessor["bufferView"]]
        component_types = {5126: "f", 5123: "H", 5125: "I"}
        widths = {"SCALAR": 1, "VEC3": 3}
        fmt = component_types[accessor["componentType"]]
        width = widths[accessor["type"]]
        count = accessor["count"]
        start = view["byteOffset"]
        values = struct.unpack_from(f"<{count * width}{fmt}", binary, start)
        if width == 1:
            return list(values)
        return [tuple(values[i * width : (i + 1) * width]) for i in range(count)]

    attributes = gltf["meshes"][0]["primitives"][0]["attributes"]
    return {
        "feature_table": feature_table,
        "batch_table": batch_table,
        "gltf": gltf,
        "positions": read_accessor(attributes["POSITION"]),
        "normals": read_accessor(attributes["NORMAL"]),
        "batch_ids": read_accessor(attributes["_BATCHID"]),
        "indices": read_accessor(gltf["meshes"][0]["primitives"][0]["indices"]),
    }


def _square(lng: float, lat: float, size: float = 0.02) -> list[list[float]]:
    return [
        [lng, lat],
        [lng + size, lat],
        [lng + size, lat + size],
        [lng, lat + size],
        [lng, lat],
    ]


def _polygon_feature(
    name: str,
    *,
    lng: float = 116.49,
    lat: float = 39.49,
    height: Any = 20.0,
    base: Any = 0.0,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    props = {"name": name, "height": height, "base_z": base, "ogc_fid": 7}
    if extra:
        props.update(extra)
    return {
        "geometry": {"type": "Polygon", "coordinates": [_square(lng, lat)]},
        "properties": props,
    }


# ---------------------------------------------------------------------------
# 三角化与几何
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "outer", "holes"),
    [
        ("square", [(0, 0), (10, 0), (10, 10), (0, 10)], []),
        ("concave-L", [(0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)], []),
        (
            "concave-U",
            [(0, 0), (10, 0), (10, 10), (8, 10), (8, 2), (2, 2), (2, 10), (0, 10)],
            [],
        ),
        (
            "square+hole",
            [(0, 0), (10, 0), (10, 10), (0, 10)],
            [[(3, 3), (3, 7), (7, 7), (7, 3)]],
        ),
        (
            "square+2holes",
            [(0, 0), (10, 0), (10, 10), (0, 10)],
            [
                [(1.5, 1.5), (1.5, 3), (3, 3), (3, 1.5)],
                [(6, 6), (6, 8.5), (8.5, 8.5), (8.5, 6)],
            ],
        ),
    ],
)
def test_triangulate_complex_polygons_matches_area(
    name: str,
    outer: list[tuple[float, float]],
    holes: list[list[tuple[float, float]]],
) -> None:
    triangles = triangulate_polygon_with_holes(outer, holes)  # type: ignore[arg-type]
    expected = abs(_signed_area(outer)) - sum(abs(_signed_area(hole)) for hole in holes)
    assert triangles, name
    assert _tri_area(triangles) == pytest.approx(expected, rel=0, abs=1e-6)
    # 所有输出三角形均为逆时针（法线 +Z）。
    for a, b, c in triangles:
        assert (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 0


def test_triangulate_many_vertices_concave_star() -> None:
    star = []
    for index in range(10):
        radius = 5.0 if index % 2 == 0 else 2.0
        angle = math.pi / 2 + index * math.pi / 5
        star.append((10 + radius * math.cos(angle), 10 + radius * math.sin(angle)))
    triangles = triangulate_polygon_with_holes(star)
    assert len(triangles) >= len(star) - 2
    assert _tri_area(triangles) == pytest.approx(abs(_signed_area(star)), abs=1e-6)


# ---------------------------------------------------------------------------
# 纯构建器：tileset / GLB / b3dm / 分块
# ---------------------------------------------------------------------------


def test_build_package_b3dm_glb_tileset_and_batch_table() -> None:
    hole_polygon = [
        [
            [116.45, 39.45],
            [116.55, 39.45],
            [116.55, 39.55],
            [116.45, 39.55],
            [116.45, 39.45],
        ],
        [
            [116.48, 39.48],
            [116.48, 39.52],
            [116.52, 39.52],
            [116.52, 39.48],
            [116.48, 39.48],
        ],
    ]
    features = [
        ExtrudeFeature(
            properties={"name": "带孔建筑", "height": 30.0, "base_z": 5.0},
            polygons=[hole_polygon],
            base_height=5.0,
            top_height=35.0,
        ),
        ExtrudeFeature(
            properties={"name": "plain", "height": 20.0, "base_z": 0.0},
            polygons=[[_square(116.58, 39.45, 0.02)]],
            base_height=0.0,
            top_height=20.0,
        ),
    ]
    origin_lng, origin_lat = 116.5, 39.5
    color = (226 / 255, 232 / 255, 240 / 255)
    result = build_extrusion_package(
        features, origin_lng=origin_lng, origin_lat=origin_lat, color=color
    )

    assert set(result.files) == {"tileset.json", "tiles/0.b3dm"}
    assert result.tile_count == 1 and result.feature_count == 2
    assert result.triangle_count == 32 + 12  # 带孔面 32，简单方形 12
    assert result.vertex_count == result.triangle_count * 3
    assert result.bbox == pytest.approx((116.45, 39.45, 116.60, 39.55))
    assert result.min_height == 20.0 and result.max_height == 30.0
    assert result.min_elevation == 0.0 and result.max_elevation == 35.0
    assert result.total_bytes == sum(len(data) for data in result.files.values())

    tileset = json.loads(result.files["tileset.json"])
    assert tileset["asset"] == {"version": "1.0", "gltfUpAxis": "Z"}
    root = tileset["root"]
    assert root["transform"] == pytest.approx(enu_to_ecef_transform(origin_lng, origin_lat, 0.0))
    assert root["content"] == {"uri": "tiles/0.b3dm"}
    assert root["boundingVolume"]["region"] == pytest.approx(
        [
            math.radians(116.45),
            math.radians(39.45),
            math.radians(116.60),
            math.radians(39.55),
            0.0,
            35.0,
        ]
    )
    assert root["geometricError"] == 0.0 and tileset["geometricError"] == 0.0
    assert "children" not in root

    parsed = _parse_b3dm(result.files["tiles/0.b3dm"])
    assert parsed["feature_table"] == {"BATCH_LENGTH": 2}
    assert parsed["batch_table"] == {
        "name": ["带孔建筑", "plain"],
        "height": [30.0, 20.0],
        "base_z": [5.0, 0.0],
    }
    gltf = parsed["gltf"]
    assert gltf["asset"]["version"] == "2.0"
    primitive = gltf["meshes"][0]["primitives"][0]
    assert primitive["mode"] == 4 and primitive["material"] == 0
    assert set(primitive["attributes"]) == {"POSITION", "NORMAL", "_BATCHID"}
    material = gltf["materials"][0]["pbrMetallicRoughness"]
    assert material["baseColorFactor"] == pytest.approx([*color, 1.0])
    assert material["metallicFactor"] == 0.0
    assert gltf["materials"][0]["doubleSided"] is True
    assert gltf["accessors"][2]["componentType"] == 5123
    assert gltf["accessors"][3]["componentType"] == 5125

    positions = parsed["positions"]
    normals = parsed["normals"]
    batch_ids = parsed["batch_ids"]
    indices = parsed["indices"]
    assert len(positions) == len(normals) == len(batch_ids) == 3 * result.triangle_count
    assert indices == list(range(len(positions)))
    assert batch_ids.count(0) == 32 * 3
    assert batch_ids.count(1) == 12 * 3
    assert {round(p[2], 6) for p in positions} == {0.0, 5.0, 20.0, 35.0}
    # 所有法线均为单位向量；顶/底法线分别 +Z/-Z。
    for normal in normals:
        assert math.sqrt(sum(component * component for component in normal)) == pytest.approx(1.0)
    z_normals = [normal for normal in normals if abs(normal[2]) > 0.9]
    assert len(z_normals) == (8 + 2) * 3 * 2  # 顶/底各 8+2 个三角形，各 3 顶点
    assert {round(normal[2]) for normal in z_normals} == {-1, 1}

    # 顶面三角形绕序向上（法线 +Z）；底面绕序向下。
    for base in range(0, len(positions), 3):
        a, b, c = positions[base : base + 3]
        cross_z = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        normal = normals[base]
        if normal[2] > 0.9:
            assert cross_z > 0
        elif normal[2] < -0.9:
            assert cross_z < 0
        else:
            assert normal[2] == pytest.approx(0.0)

    # 原点经 root.transform 映射后应为 ECEF(origin, 0)，局部 (0,0,0) → ECEF 平移列。
    tx, ty, tz = root["transform"][12:15]
    lng_rad, lat_rad = math.radians(origin_lng), math.radians(origin_lat)
    a = 6378137.0
    e2 = (1 / 298.257223563) * (2 - 1 / 298.257223563)
    n = a / math.sqrt(1 - e2 * math.sin(lat_rad) ** 2)
    assert (tx, ty, tz) == pytest.approx(
        (
            n * math.cos(lat_rad) * math.cos(lng_rad),
            n * math.cos(lat_rad) * math.sin(lng_rad),
            n * (1 - e2) * math.sin(lat_rad),
        )
    )


def test_build_package_chunks_by_feature_count() -> None:
    features = [
        ExtrudeFeature(
            properties={"name": f"b{index}", "height": float(10 + index)},
            polygons=[
                [_square(116.40 + (index % 10) * 0.005, 39.40 + (index // 10) * 0.005, 0.003)]
            ],
            base_height=0.0,
            top_height=float(10 + index),
        )
        for index in range(70)
    ]
    result = build_extrusion_package(features, origin_lng=116.5, origin_lat=39.5)
    assert result.tile_count == 3
    assert result.chunk_feature_counts == (32, 32, 6)
    assert result.feature_count == 70
    assert result.triangle_count == 70 * 12
    assert len(result.files) == 4
    tileset = json.loads(result.files["tileset.json"])
    root = tileset["root"]
    assert "content" not in root
    children = root["children"]
    assert len(children) == 3
    assert [child["content"]["uri"] for child in children] == [
        "tiles/0.b3dm",
        "tiles/1.b3dm",
        "tiles/2.b3dm",
    ]
    assert root["geometricError"] > 0 and tileset["geometricError"] > 0
    assert root["transform"] == pytest.approx(enu_to_ecef_transform(116.5, 39.5, 0.0))
    batch_lengths = []
    for child in children:
        assert child["content"]["uri"] in result.files
        assert child["geometricError"] == 0.0
        parsed = _parse_b3dm(result.files[child["content"]["uri"]])
        batch_lengths.append(parsed["feature_table"]["BATCH_LENGTH"])
        assert len(parsed["batch_table"]["name"]) == parsed["feature_table"]["BATCH_LENGTH"]
        regions = child["boundingVolume"]["region"]
        assert regions[0] <= regions[2] and regions[1] <= regions[3]
        assert regions[4] <= regions[5]
    assert batch_lengths == [32, 32, 6]
    # 每个分块的 region 都被根 region 覆盖。
    root_region = root["boundingVolume"]["region"]
    for child in children:
        region = child["boundingVolume"]["region"]
        assert root_region[0] <= region[0] and region[2] <= root_region[2]
        assert root_region[1] <= region[1] and region[3] <= root_region[3]
        assert root_region[4] <= region[4] and region[5] <= root_region[5]


def test_build_package_rejects_degenerate_and_empty() -> None:
    with pytest.raises(ExtrusionError):
        build_extrusion_package([], origin_lng=0.0, origin_lat=0.0)
    bad = ExtrudeFeature(
        properties={},
        polygons=[[[[116.5, 39.5], [116.5, 39.5], [116.5, 39.5], [116.5, 39.5]]]],
        base_height=0.0,
        top_height=10.0,
    )
    with pytest.raises(ExtrusionError):
        build_extrusion_package([bad], origin_lng=116.5, origin_lat=39.5)
    with pytest.raises(ExtrusionError):
        build_b3dm(
            positions=[],
            normals=[],
            batch_ids=[],
            indices=[],
            batch_length=0,
            batch_table={},
            color=(1.0, 1.0, 1.0),
        )


# ---------------------------------------------------------------------------
# Handler：内存替身测试
# ---------------------------------------------------------------------------


def _setup_repo(
    *,
    category: str = "model_3d",
    source_category: str = "vector",
    features: list[dict[str, Any]] | None = None,
    bbox: tuple[float, float, float, float] = (116.45, 39.45, 116.60, 39.55),
) -> tuple[InMemoryRepository, FakeStorage, int, int]:
    repo = InMemoryRepository()
    source_id, target_id = 10, 20
    repo.add_dataset(
        source_id,
        category=source_category,
        raw_key="raw/vector/source.geojson",
        status="ready",
        bbox=bbox,
        srid=4326,
        table_name=f"gis_data.layer_{source_id}",
        meta_json={"fields": [{"name": "height"}]},
    )
    repo.add_dataset(
        target_id,
        category=category,
        raw_key="raw/model_3d/target.zip",
        status="processing",
    )
    return repo, FakeStorage(), source_id, target_id


def _configure_vector(
    repo: InMemoryRepository,
    source_id: int,
    *,
    features: list[dict[str, Any]] | None = None,
    fields: tuple[dict[str, Any], ...] | None = None,
    bbox: tuple[float, float, float, float] | None = (116.45, 39.45, 116.60, 39.55),
) -> str:
    table = f"gis_data.layer_{source_id}"
    if fields is None:
        fields = (
            {"name": "name", "type": "text", "nullable": True},
            {"name": "height", "type": "double precision", "nullable": True},
            {"name": "base_z", "type": "double precision", "nullable": True},
            {"name": "ogc_fid", "type": "integer", "nullable": False},
            {"name": "geom", "type": "geometry", "nullable": True},
        )
    repo.vector_metadata[table] = VectorTableMetadata(
        feature_count=len(features or []), fields=fields, bbox=bbox
    )
    repo.vector_tables.add(table)
    repo.vector_features[table] = features or []
    return table


def _make_context(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    target_id: int,
    source_id: int,
    job_id: int = 1,
    params: dict[str, Any] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[JobContext, list[int]]:
    event = cancel_event or threading.Event()
    job_params: dict[str, Any] = {
        "sourceDatasetId": source_id,
        "targetDatasetId": target_id,
        "heightField": "height",
    }
    if params:
        job_params.update(params)
    job = Job(
        id=job_id,
        dataset_id=target_id,
        job_type="extrude_3dtiles",
        queue="heavy",
        params_json=job_params,
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=repo.dataset_state(target_id),
        settings=settings,
        repository=repo,
        storage=storage,
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress.append,
    )
    return ctx, progress


def _base_features() -> list[dict[str, Any]]:
    return [
        _polygon_feature("alpha", lng=116.46, lat=39.46, height=30, base=5),
        _polygon_feature("beta", lng=116.50, lat=39.46, height=20, base=0),
    ]


def test_default_registry_registers_extrude_and_heavy_queue_contract() -> None:
    registry = build_default_registry()
    assert "extrude_3dtiles" in registry.job_types()
    assert len(registry.job_types()) == 41
    handler = registry.get("extrude_3dtiles")
    assert isinstance(handler, Extrude3DTilesHandler)
    assert handler.job_type == "extrude_3dtiles"


def test_handler_success_writes_target_dataset_and_models_objects(settings: Any) -> None:
    repo, storage, source_id, target_id = _setup_repo()
    _configure_vector(repo, source_id, features=_base_features())
    params = {
        "heightField": "height",
        "baseHeightField": "base_z",
        "heightScale": 1.5,
        "defaultHeight": 8.0,
        "color": "#abc",
        "outputName": "测试白模",
    }
    ctx, progress = _make_context(
        settings, repo, storage, target_id=target_id, source_id=source_id, params=params
    )
    update = Extrude3DTilesHandler().run(ctx)

    assert update.status == "ready"
    assert update.artifact_key == f"models/{target_id}/tileset.json"
    assert update.bbox == pytest.approx((116.45, 39.45, 116.60, 39.55))
    assert update.center_lng == pytest.approx(116.525)
    assert update.center_lat == pytest.approx(39.5)
    # 高度：alpha 30*1.5=45 (base 5 → top 50)；beta 20*1.5=30 (base 0 → top 30)
    assert update.center_alt == pytest.approx((0.0 + 50.0) / 2.0)
    meta = update.meta_json or {}
    assert meta["featureCount"] == 2 and meta["triangleCount"] == 24
    assert meta["baseHeightField"] == "base_z" and meta["heightField"] == "height"
    assert meta["heightScale"] == 1.5 and meta["defaultHeight"] == 8.0
    assert meta["color"] == "#AABBCC"
    assert meta["heightMin"] == 30.0 and meta["heightMax"] == 45.0
    assert meta["minHeight"] == 30.0 and meta["maxHeight"] == 45.0
    assert meta["baseHeightMin"] == 0.0 and meta["baseHeightMax"] == 5.0
    assert meta["elevationMin"] == 0.0 and meta["elevationMax"] == 50.0
    assert meta["origin"] == {"lng": 116.525, "lat": 39.5, "alt": 0.0}
    assert meta["tileCount"] == 1 and meta["fileCount"] == 2
    assert meta["fallbackHeightCount"] == 0 and meta["fallbackBaseCount"] == 0

    assert storage.directory_upload_calls, "必须通过 upload_directory 上传 models 目录"
    call = storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-models"
    assert call["prefix"] == f"models/{target_id}"
    assert sorted(call["keys"]) == sorted(
        [
            f"models/{target_id}/tileset.json",
            f"models/{target_id}/tiles/0.b3dm",
        ]
    )
    parsed = _parse_b3dm(
        storage.directory_uploads[("gis-models", f"models/{target_id}/tiles/0.b3dm")]
    )
    assert parsed["feature_table"] == {"BATCH_LENGTH": 2}
    assert parsed["batch_table"]["name"] == ["alpha", "beta"]
    assert parsed["batch_table"]["height"] == [30.0, 20.0]
    assert parsed["batch_table"]["base_z"] == [5.0, 0.0]
    assert "geom" not in parsed["batch_table"] and "ogc_fid" not in parsed["batch_table"]
    gltf = parsed["gltf"]
    material = gltf["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"]
    assert material == pytest.approx([170 / 255, 187 / 255, 204 / 255, 1.0])
    assert {round(p[2], 6) for p in parsed["positions"]} == {0.0, 5.0, 30.0, 50.0}
    assert progress[-1] >= 96 and ctx.job.id == 1


def test_handler_fallbacks_for_height_base_and_non_polygon(settings: Any) -> None:
    repo, storage, source_id, target_id = _setup_repo()
    features = [
        _polygon_feature("negative", lng=116.46, lat=39.46, height=-5, base=12),
        _polygon_feature("null-height", lng=116.48, lat=39.46, height=None, base=None),
        _polygon_feature("nonnumeric", lng=116.50, lat=39.46, height="abc", base="oops"),
        _polygon_feature("numeric-string", lng=116.52, lat=39.46, height="10.5", base="2.5"),
        {
            "geometry": {"type": "Point", "coordinates": [116.55, 39.5]},
            "properties": {"name": "point", "height": 99, "base_z": 0},
        },
        {
            "geometry": {
                "type": "LineString",
                "coordinates": [[116.55, 39.5], [116.56, 39.51]],
            },
            "properties": {"name": "line", "height": 99, "base_z": 0},
        },
    ]
    _configure_vector(repo, source_id, features=features)
    ctx, _ = _make_context(
        settings,
        repo,
        storage,
        target_id=target_id,
        source_id=source_id,
        params={
            "heightField": "height",
            "baseHeightField": "base_z",
            "heightScale": 2.0,
            "defaultHeight": 4.0,
            "color": "#123456",
        },
    )
    update = Extrude3DTilesHandler().run(ctx)
    meta = update.meta_json or {}
    assert meta["featureCount"] == 4
    assert meta["skippedNonPolygonCount"] == 2
    assert meta["fallbackHeightCount"] == 3  # negative / null / abc
    assert meta["fallbackBaseCount"] == 2  # base 12 与 "2.5" 有效；null / "oops" 回退
    # 高度分别为: 4*2=8, 4*2=8, 4*2=8, 10.5*2=21
    assert meta["heightMin"] == 8.0 and meta["heightMax"] == 21.0
    # 基底: 12, 0, 0, 2.5 → 绝对高程 max = 12+8=20 (also 2.5+21=23.5) → 23.5
    assert meta["baseHeightMin"] == 0.0 and meta["baseHeightMax"] == 12.0
    assert meta["elevationMax"] == pytest.approx(23.5)
    assert meta["color"] == "#123456"
    parsed = _parse_b3dm(
        storage.directory_uploads[("gis-models", f"models/{target_id}/tiles/0.b3dm")]
    )
    assert parsed["batch_table"]["name"] == [
        "negative",
        "null-height",
        "nonnumeric",
        "numeric-string",
    ]
    z_values = {round(p[2], 5) for p in parsed["positions"]}
    assert z_values == {0.0, 2.5, 8.0, 12.0, 20.0, 23.5}


def test_handler_base_field_missing_uses_zero_with_warning(settings: Any) -> None:
    repo, storage, source_id, target_id = _setup_repo()
    _configure_vector(repo, source_id, features=_base_features())
    ctx, _ = _make_context(
        settings,
        repo,
        storage,
        target_id=target_id,
        source_id=source_id,
        params={"heightField": "height", "baseHeightField": "missing_base"},
    )
    update = Extrude3DTilesHandler().run(ctx)
    meta = update.meta_json or {}
    assert meta["baseHeightField"] == "missing_base"
    assert meta["baseHeightMin"] == 0.0 and meta["baseHeightMax"] == 0.0
    assert any("missing_base" in warning for warning in meta["warnings"])
    parsed = _parse_b3dm(
        storage.directory_uploads[("gis-models", f"models/{target_id}/tiles/0.b3dm")]
    )
    assert {round(p[2], 5) for p in parsed["positions"]} == {0.0, 20.0, 30.0}


def test_handler_rejects_invalid_params_and_fields_before_processing(settings: Any) -> None:
    repo, storage, source_id, target_id = _setup_repo()
    _configure_vector(repo, source_id, features=_base_features())

    def run(params: dict[str, Any]) -> None:
        ctx, _ = _make_context(
            settings, repo, storage, target_id=target_id, source_id=source_id, params=params
        )
        with pytest.raises(HandlerError):
            Extrude3DTilesHandler().run(ctx)

    run({"heightField": "height; DROP TABLE gis_core.gis_jobs"})
    run({"heightField": "does_not_exist"})
    run({"heightField": "height", "baseHeightField": "bad-field"})
    run({"heightField": "height", "baseHeightField": "x" * 65})
    run({"heightField": "height", "heightScale": 0})
    run({"heightField": "height", "heightScale": -1})
    run({"heightField": "height", "heightScale": float("nan")})
    run({"heightField": "height", "heightScale": "2"})
    run({"heightField": "height", "heightScale": True})
    run({"heightField": "height", "defaultHeight": -1})
    run({"heightField": "height", "defaultHeight": float("inf")})
    run({"heightField": "height", "color": "red"})
    run({"heightField": "height", "color": "#12345"})
    run({"heightField": "height", "color": 123})
    run({"sourceDatasetId": 0, "targetDatasetId": target_id, "heightField": "height"})
    run({"sourceDatasetId": source_id, "targetDatasetId": target_id + 1, "heightField": "height"})
    run({"sourceDatasetId": "10", "targetDatasetId": target_id, "heightField": "height"})
    assert not storage.directory_upload_calls

    # 缺少 sourceDatasetId / heightField / targetDatasetId
    for missing in ("sourceDatasetId", "targetDatasetId", "heightField"):
        ctx, _ = _make_context(settings, repo, storage, target_id=target_id, source_id=source_id)
        params = dict(ctx.job.params_json)
        params.pop(missing)
        ctx = JobContext(
            job=Job(
                id=1,
                dataset_id=target_id,
                job_type="extrude_3dtiles",
                queue="heavy",
                params_json=params,
            ),
            dataset=ctx.dataset,
            settings=settings,
            repository=repo,
            storage=storage,
            runner=ctx.runner,
            job_dir=settings.work_dir / "job_missing",
            cancel_event=threading.Event(),
            progress_callback=lambda _: None,
        )
        with pytest.raises(HandlerError):
            Extrude3DTilesHandler().run(ctx)


def test_handler_rejects_wrong_dataset_kinds_and_empty_nonpolygon(settings: Any) -> None:
    repo, storage, source_id, target_id = _setup_repo(category="vector")
    _configure_vector(repo, source_id, features=_base_features())
    ctx, _ = _make_context(settings, repo, storage, target_id=target_id, source_id=source_id)
    with pytest.raises(HandlerError, match="model_3d"):
        Extrude3DTilesHandler().run(ctx)

    repo2, storage2, source2, target2 = _setup_repo(source_category="imagery")
    _configure_vector(repo2, source2, features=_base_features())
    ctx2, _ = _make_context(settings, repo2, storage2, target_id=target2, source_id=source2)
    with pytest.raises(HandlerError, match="vector"):
        Extrude3DTilesHandler().run(ctx2)

    repo3, storage3, source3, target3 = _setup_repo()
    _configure_vector(
        repo3,
        source3,
        features=[
            {
                "geometry": {"type": "Point", "coordinates": [116.5, 39.5]},
                "properties": {"height": 10},
            }
        ],
    )
    ctx3, _ = _make_context(settings, repo3, storage3, target_id=target3, source_id=source3)
    with pytest.raises(HandlerError, match="Polygon/MultiPolygon"):
        Extrude3DTilesHandler().run(ctx3)

    repo4, storage4, source4, target4 = _setup_repo()
    _configure_vector(repo4, source4, features=[])
    ctx4, _ = _make_context(settings, repo4, storage4, target_id=target4, source_id=source4)
    with pytest.raises(HandlerError, match="为空"):
        Extrude3DTilesHandler().run(ctx4)


def test_handler_respects_cancellation(settings: Any) -> None:
    repo, storage, source_id, target_id = _setup_repo()
    _configure_vector(repo, source_id, features=_base_features())
    event = threading.Event()
    event.set()
    ctx, _ = _make_context(
        settings, repo, storage, target_id=target_id, source_id=source_id, cancel_event=event
    )
    with pytest.raises(TaskCanceledError):
        Extrude3DTilesHandler().run(ctx)
    assert not storage.directory_upload_calls


def test_worker_pipeline_success_updates_target_and_job(settings: Any) -> None:
    repo, storage, source_id, target_id = _setup_repo()
    _configure_vector(repo, source_id, features=_base_features())
    job = repo.add_job(
        1,
        dataset_id=target_id,
        job_type="extrude_3dtiles",
        queue="heavy",
        params_json={
            "sourceDatasetId": source_id,
            "targetDatasetId": target_id,
            "heightField": "height",
            "baseHeightField": "base_z",
        },
    )
    assert job.queue == "heavy"
    registry = HandlerRegistry()
    registry.register(Extrude3DTilesHandler())
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )
    outcome = processor.handle_message(
        JobMessage(
            job_id=1,
            dataset_id=target_id,
            job_type="extrude_3dtiles",
            trace_id="trace-extrude",
        ),
        queue="heavy",
    )
    assert outcome == JobOutcome.SUCCEEDED
    target = repo.dataset_state(target_id)
    assert target.status == "ready"
    assert target.artifact_key == f"models/{target_id}/tileset.json"
    assert target.bbox == pytest.approx((116.45, 39.45, 116.60, 39.55))
    assert target.meta_json["featureCount"] == 2
    assert target.meta_json["sourceDatasetId"] == source_id
    assert target.meta_json["targetDatasetId"] == target_id
    state = repo.job_state(1)
    assert state.status == "succeeded" and state.progress == 100
    assert state.started_at is not None and state.finished_at is not None
    # 源矢量数据集未被改写
    source = repo.dataset_state(source_id)
    assert source.status == "ready" and source.artifact_key is None


def test_resolve_tile_limits_scales_for_large_datasets() -> None:
    assert _resolve_tile_limits(0) == (
        DEFAULT_MAX_FEATURES_PER_TILE,
        DEFAULT_MAX_TRIANGLES_PER_TILE,
    )
    assert _resolve_tile_limits(500) == (
        DEFAULT_MAX_FEATURES_PER_TILE,
        DEFAULT_MAX_TRIANGLES_PER_TILE,
    )
    max_features, max_triangles = _resolve_tile_limits(272_785)
    assert DEFAULT_MAX_FEATURES_PER_TILE < max_features <= 2000
    assert max_triangles == 100_000


def test_build_package_streaming_matches_in_memory_and_reports_progress(tmp_path: Path) -> None:
    features = [
        ExtrudeFeature(
            properties={"name": "alpha", "height": 30.0},
            polygons=[
                [
                    [
                        [116.45, 39.45],
                        [116.46, 39.45],
                        [116.46, 39.46],
                        [116.45, 39.46],
                        [116.45, 39.45],
                    ]
                ]
            ],
            base_height=5.0,
            top_height=35.0,
        ),
        ExtrudeFeature(
            properties={"name": "beta", "height": 20.0},
            polygons=[
                [
                    [
                        [116.48, 39.48],
                        [116.49, 39.48],
                        [116.49, 39.49],
                        [116.48, 39.49],
                        [116.48, 39.48],
                    ]
                ]
            ],
            base_height=0.0,
            top_height=20.0,
        ),
    ]
    in_memory = build_extrusion_package(
        features,
        origin_lng=116.47,
        origin_lat=39.47,
        max_features_per_tile=1,
    )
    progress_calls: list[tuple[int, int]] = []
    out_dir = tmp_path / "models"
    streamed = build_extrusion_package_streaming(
        iter(features),
        output_dir=out_dir,
        origin_lng=116.47,
        origin_lat=39.47,
        max_features_per_tile=1,
        batch_keys=["name", "height"],
        total_features_hint=2,
        progress_callback=lambda done, total: progress_calls.append((done, total)),
    )
    assert streamed.file_count == len(in_memory.files)
    assert streamed.tile_count == in_memory.tile_count == 2
    assert streamed.feature_count == in_memory.feature_count == 2
    assert streamed.triangle_count == in_memory.triangle_count
    assert streamed.vertex_count == in_memory.vertex_count
    assert streamed.bbox == pytest.approx(in_memory.bbox)
    assert streamed.chunk_feature_counts == in_memory.chunk_feature_counts == (1, 1)
    assert (out_dir / "tileset.json").is_file()
    assert (out_dir / "tiles" / "0.b3dm").is_file()
    assert (out_dir / "tiles" / "1.b3dm").is_file()
    assert progress_calls and progress_calls[-1] == (2, 2)


def test_handler_uses_streaming_iterator_when_available(settings: Any) -> None:
    repo, storage, source_id, target_id = _setup_repo()
    features = _base_features()
    _configure_vector(repo, source_id, features=features)
    iter_calls: list[str] = []

    def fake_iter(table_name: str, *, batch_size: int = 2000) -> Any:
        iter_calls.append(table_name)
        yield from features

    def fail_export(_table_name: str) -> Any:
        raise AssertionError("应优先使用 iter_vector_features 流式路径")

    repo.iter_vector_features = fake_iter  # type: ignore[attr-defined]
    repo.export_vector_features = fail_export  # type: ignore[method-assign]

    ctx, progress = _make_context(
        settings,
        repo,
        storage,
        target_id=target_id,
        source_id=source_id,
        params={"heightField": "height", "baseHeightField": "base_z"},
    )
    update = Extrude3DTilesHandler().run(ctx)
    assert iter_calls == [f"gis_data.layer_{source_id}"]
    assert update.status == "ready"
    assert (update.meta_json or {})["featureCount"] == 2
    assert progress[-1] >= 96
