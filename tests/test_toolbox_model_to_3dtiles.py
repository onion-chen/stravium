"""``toolbox_model_to_3dtiles`` 单元测试：格式解析（GLB/glTF/OBJ/STL/PLY/FBX）、
root.transform 矩阵与 WGS84 bbox、简化、参数/路径安全、注册与取消清理。"""

from __future__ import annotations

import json
import math
import struct
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from support import FakeStorage, InMemoryRepository

from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.model3d import (
    ecef_to_geodetic,
    enu_to_ecef_transform,
    validate_tileset_document,
)
from gis_processor.handlers.model_convert_core import (
    Material,
    ModelConvertError,
    ModelGeometry,
    Primitive,
    parse_glb_bytes,
    write_glb,
    write_gltf,
)
from gis_processor.handlers.toolbox_model_io import (
    apply_transform,
    build_model_tileset,
    compose_root_transform,
    compute_geodetic_bounds,
    enu_rotation_matrix,
    mat4_multiply,
    simplify_geometry,
    source_has_textures,
)
from gis_processor.handlers.toolbox_model_to_3dtiles import (
    ToolboxModelTo3DTilesHandler,
    locate_model_candidates,
    parse_model_to_tiles_options,
)
from gis_processor.models import DatasetUpdate, Job

ENVELOPE_KEYS = {
    "dataDir",
    "outputDir",
    "inputMode",
    "inputPaths",
    "registerAsDataset",
    "sourceDatasetId",
    "targetDatasetId",
}
LNG = 116.4
LAT = 39.9


@pytest.fixture
def settings(gdal_settings: Any) -> Any:
    return gdal_settings


# ---------------------------------------------------------------------------
# 样本
# ---------------------------------------------------------------------------


def _obj_box() -> str:
    """Z-up 长方体：x 0..2、y 0..4、z 0..10（12 个三角面，8 个顶点）。"""

    return "\n".join(
        [
            "o box",
            "v 0 0 0",
            "v 2 0 0",
            "v 2 4 0",
            "v 0 4 0",
            "v 0 0 10",
            "v 2 0 10",
            "v 2 4 10",
            "v 0 4 10",
            "f 1 4 3 2",
            "f 5 6 7 8",
            "f 1 2 6 5",
            "f 2 3 7 6",
            "f 3 4 8 7",
            "f 4 1 5 8",
            "",
        ]
    )


_BOX_POSITIONS = [
    (0.0, 0.0, 0.0),
    (2.0, 0.0, 0.0),
    (2.0, 0.0, -4.0),
    (0.0, 0.0, -4.0),
    (0.0, 10.0, 0.0),
    (2.0, 10.0, 0.0),
    (2.0, 10.0, -4.0),
    (0.0, 10.0, -4.0),
]
_BOX_INDICES = [
    0,
    3,
    2,
    0,
    2,
    1,
    4,
    5,
    6,
    4,
    6,
    7,
    0,
    1,
    5,
    0,
    5,
    4,
    1,
    2,
    6,
    1,
    6,
    5,
    2,
    3,
    7,
    2,
    7,
    6,
    3,
    0,
    4,
    3,
    4,
    7,
]


def _box_geometry() -> ModelGeometry:
    """Y-up 长方体：x 0..2（东）、y 0..10（上）、z -4..0（北）。"""

    return ModelGeometry(
        primitives=[
            Primitive(
                positions=list(_BOX_POSITIONS),
                normals=[(0.0, 1.0, 0.0)] * 8,
                indices=list(_BOX_INDICES),
                material=Material(base_color=(0.5, 0.5, 0.5, 1.0), name="box"),
            )
        ]
    )


def _glb_bytes() -> bytes:
    return write_glb(_box_geometry())


def _gltf_text() -> str:
    return write_gltf(_box_geometry()).decode("utf-8")


def _gltf_with_embedded_texture() -> str:
    payload = json.loads(_gltf_text())
    payload["images"] = [{"uri": "data:image/png;base64,iVBORw0KGgo="}]
    payload["textures"] = [{"source": 0}]
    return json.dumps(payload)


def _external_gltf_json(buffer_uri: str = "scene.bin") -> str:
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0.0, 0.0, 0.0],
                "max": [1.0, 1.0, 0.0],
            },
            {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"},
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 36},
            {"buffer": 0, "byteOffset": 36, "byteLength": 6},
        ],
        "buffers": [{"byteLength": 42, "uri": buffer_uri}],
    }
    return json.dumps(document)


def _external_buffer_bytes() -> bytes:
    return struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0) + struct.pack(
        "<3H", 0, 1, 2
    )


def _stl_ascii() -> str:
    return "\n".join(
        [
            "solid two",
            "facet normal 0 0 1",
            "  outer loop",
            "    vertex 0 0 0",
            "    vertex 1 0 0",
            "    vertex 0 1 0",
            "  endloop",
            "endfacet",
            "facet normal 1 0 0",
            "  outer loop",
            "    vertex 0 0 0",
            "    vertex 0 1 0",
            "    vertex 0 0 1",
            "  endloop",
            "endfacet",
            "endsolid two",
            "",
        ]
    )


def _ply_ascii() -> str:
    return "\n".join(
        [
            "ply",
            "format ascii 1.0",
            "element vertex 4",
            "property float x",
            "property float y",
            "property float z",
            "property uchar red",
            "property uchar green",
            "property uchar blue",
            "element face 1",
            "property list uchar int vertex_indices",
            "end_header",
            "0 0 0 255 0 0",
            "1 0 0 0 255 0",
            "1 1 0 0 0 255",
            "0 1 0 255 255 0",
            "4 0 1 2 3",
            "",
        ]
    )


def _fbx_ascii() -> str:
    return "\n".join(
        [
            "; FBX 7.4.0 project file",
            "FBXHeaderExtension:  {",
            "    FBXVersion: 7400",
            '    Creator: "toolbox test fixture"',
            "}",
            "Objects:  {",
            '    Geometry: 1001, "Geometry::Cube", "Mesh" {',
            "        Vertices: *12 {",
            "            a: 0,0,0,2,0,0,2,1,0,0,1,0",
            "        }",
            "        PolygonVertexIndex: *6 {",
            "            a: 0,1,-3,0,2,-4",
            "        }",
            "        GeometryVersion: 124",
            "    }",
            '    Material: 3000, "Material::Frame", "" {',
            "        Version: 102",
            "        Properties70:  {",
            '            P: "DiffuseColor", "Color", "", "A",0.8,0.2,0.1',
            "        }",
            "    }",
            "}",
            "Connections:  {",
            "}",
            "",
        ]
    )


def _grid_obj(cells: int = 10) -> str:
    """Y-up 平面网格：11x11 顶点，10x10 单元（200 个三角面）。"""

    lines = ["o grid"]
    for i in range(cells + 1):
        for j in range(cells + 1):
            lines.append(f"v {i} 0 {j}")

    def vertex_id(i: int, j: int) -> int:
        return i * (cells + 1) + j + 1

    for i in range(cells):
        for j in range(cells):
            a, b, c, d = (
                vertex_id(i, j),
                vertex_id(i + 1, j),
                vertex_id(i + 1, j + 1),
                vertex_id(i, j + 1),
            )
            lines.append(f"f {a} {b} {c}")
            lines.append(f"f {a} {c} {d}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 上下文与环境 helpers
# ---------------------------------------------------------------------------


@dataclass
class _Env:
    data_dir: Path
    params: dict[str, Any]
    ctx: JobContext
    progress: list[int]
    event: threading.Event
    repo: InMemoryRepository
    storage: FakeStorage
    output_dir: Path
    result: DatasetUpdate | None = field(default=None)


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
        job_type="toolbox_model_to_3dtiles",
        queue="heavy",
        params_json=dict(params),
        task_name="模型转换测试任务",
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


def _prepare(
    settings: Any,
    tmp_path: Path,
    *,
    files: dict[str, str | bytes] | None = None,
    input_paths: list[str] | None = None,
    tool: dict[str, Any] | None = None,
    register: bool = False,
    target_id: int | None = None,
    envelope: dict[str, Any] | None = None,
    repo: InMemoryRepository | None = None,
    storage: FakeStorage | None = None,
    job_id: int = 1,
    dataset_id: int | None = None,
    on_progress: Any = None,
) -> _Env:
    data_dir = tmp_path / "data"
    (data_dir / "inputs").mkdir(parents=True, exist_ok=True)
    (data_dir / "outputs" / "tiles3d").mkdir(parents=True, exist_ok=True)
    written = {"inputs/box.obj": _obj_box()} if files is None else files
    for relative, content in written.items():
        path = data_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    if input_paths is None:
        input_paths = list(written)
    params: dict[str, Any] = {
        "dataDir": str(data_dir),
        "outputDir": "outputs/tiles3d/task_1",
        "inputMode": "workspace",
        "inputPaths": list(input_paths),
        "registerAsDataset": register,
    }
    if target_id is not None:
        params["targetDatasetId"] = target_id
    params.update({"lng": LNG, "lat": LAT} if tool is None else tool)
    if envelope:
        params.update(envelope)
    repo = repo if repo is not None else InMemoryRepository()
    storage = storage if storage is not None else FakeStorage()
    ctx, progress, event = _make_ctx(
        settings,
        repo,
        storage,
        params=params,
        job_id=job_id,
        dataset_id=dataset_id,
        on_progress=on_progress,
    )
    return _Env(
        data_dir=data_dir,
        params=params,
        ctx=ctx,
        progress=progress,
        event=event,
        repo=repo,
        storage=storage,
        output_dir=data_dir / params["outputDir"],
    )


def _run(env: _Env) -> DatasetUpdate:
    env.result = ToolboxModelTo3DTilesHandler().run(env.ctx)
    return env.result


def _tool_params(params: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in params.items() if key not in ENVELOPE_KEYS}


def _load_tileset(output_dir: Path) -> tuple[dict[str, Any], Any]:
    payload = json.loads((output_dir / "tileset.json").read_text(encoding="utf-8"))
    summary = validate_tileset_document(payload)
    for uri in summary.content_uris:
        assert (output_dir / uri).is_file(), f"tileset 引用的内容文件缺失: {uri}"
    return payload, summary


def _model_geometry(output_dir: Path) -> ModelGeometry:
    return parse_glb_bytes((output_dir / "model.glb").read_bytes(), label="model.glb")


def _assert_task_meta(env: _Env) -> dict[str, Any]:
    result = env.ctx.result_json
    meta = json.loads((env.output_dir / "task-meta.json").read_text(encoding="utf-8"))
    for key, value in result.items():
        assert meta[key] == value
    assert meta["parameters"] == _tool_params(env.params)
    return meta


# ---------------------------------------------------------------------------
# 端到端：OBJ + root.transform + Y-up 输出
# ---------------------------------------------------------------------------


def test_obj_success_defaults_and_y_up_gltf(settings: Any, tmp_path: Path) -> None:
    env = _prepare(
        settings,
        tmp_path,
        tool={"lng": LNG, "lat": LAT, "upAxis": "Z"},
    )
    update = _run(env)
    output_dir = env.output_dir
    assert sorted(path.name for path in output_dir.iterdir()) == [
        "model.glb",
        "task-meta.json",
        "tileset.json",
    ]
    assert env.progress == sorted(env.progress)
    assert env.progress[-1] <= 99 and max(env.progress) >= 85

    result = env.ctx.result_json
    assert result["success"] is True
    assert result["toolType"] == "toolbox_model_to_3dtiles"
    assert result["jobId"] == 1
    assert result["taskName"] == "模型转换测试任务"
    assert result["outputDir"] == "outputs/tiles3d/task_1"
    assert result["srid"] == 4326
    assert result["registered"] is False
    assert result["datasetId"] is None
    assert result["artifactKey"] is None
    assert result["files"] == [
        {"path": "model.glb", "size": (output_dir / "model.glb").stat().st_size},
        {"path": "tileset.json", "size": (output_dir / "tileset.json").stat().st_size},
    ]
    assert result["fileCount"] == 2
    assert update.has_updates() is False

    tileset, summary_doc = _load_tileset(output_dir)
    assert summary_doc.asset_version == "1.1"
    assert tileset["asset"]["version"] == "1.1"
    root = tileset["root"]
    assert root["refine"] == "ADD"
    assert root["content"] == {"uri": "model.glb"}
    assert root["geometricError"] == 0.0
    assert tileset["geometricError"] == 0.0
    assert root["transform"] == pytest.approx(enu_to_ecef_transform(LNG, LAT, 0.0))
    assert len(root["transform"]) == 16
    region = root["boundingVolume"]["region"]
    summary = result["summary"]
    assert region[0] == pytest.approx(math.radians(summary["bbox"][0]))
    assert region[1] == pytest.approx(math.radians(summary["bbox"][1]))
    assert region[2] == pytest.approx(math.radians(summary["bbox"][2]))
    assert region[3] == pytest.approx(math.radians(summary["bbox"][3]))
    assert region[4:] == pytest.approx(summary["heightRange"])
    assert "gltfUpAxis" not in tileset["asset"]

    assert summary["format"] == "3dtiles"
    assert summary["contentFormat"] == "glb"
    assert summary["tilesetVersion"] == "1.1"
    assert summary["gltfUpAxis"] == "Y"
    assert summary["sourceFile"] == "box.obj"
    assert summary["sourceFormat"] == "obj"
    assert summary["sourceUpAxis"] == "Z"
    assert summary["upAxis"] == "Y"
    assert summary["axisRotated"] is True
    assert summary["scale"] == 1.0
    assert summary["heading"] == 0.0 and summary["pitch"] == 0.0 and summary["roll"] == 0.0
    assert summary["anchor"] == {"lng": LNG, "lat": LAT, "alt": 0.0}
    assert summary["locationSource"] == "params"
    assert summary["vertexCount"] == 8
    assert summary["triangleCount"] == 12
    assert summary["originalVertexCount"] == 8
    assert summary["originalTriangleCount"] == 12
    assert summary["targetTriangleCount"] == 12
    assert summary["simplifyRatio"] == 1.0
    assert summary["simplifyApplied"] is False
    assert summary["draco"] is False
    assert summary["textureFormat"] == "original"
    assert summary["texturesPresent"] is False
    assert summary["texturesPreserved"] is False
    assert summary["modelBytes"] == (output_dir / "model.glb").stat().st_size
    assert summary["primitiveCount"] == 1
    assert summary["meshCount"] == 1
    assert summary["materialCount"] == 1
    assert summary["coordinateSystem"]["srid"] == 4326
    assert summary["coordinateSystem"]["gltfUpAxis"] == "Y"
    assert summary["rotationConvention"]["order"] == "Rz(-heading) @ Rx(pitch) @ Ry(roll)"
    assert result["bbox"] == summary["bbox"]
    assert result["warnings"] == []
    assert result["bbox"][0] == pytest.approx(LNG, abs=1e-9)
    assert result["bbox"][1] == pytest.approx(LAT, abs=1e-9)
    assert result["bbox"][2] - result["bbox"][0] == pytest.approx(
        2.0 / (111_320 * math.cos(math.radians(LAT))), rel=0.03
    )
    assert result["bbox"][3] - result["bbox"][1] == pytest.approx(4.0 / 110_540, rel=0.05)
    assert summary["heightRange"] == pytest.approx([0.0, 10.0], abs=1e-3)

    # Z-up→Y-up：高度 10 落在 +Y，原 +Y(4m) 旋转到 -Z（南）。
    glb = _model_geometry(output_dir)
    positions = glb.primitives[0].positions
    assert glb.triangle_count == 12
    assert glb.vertex_count == 8
    assert min(p[0] for p in positions) == pytest.approx(0.0)
    assert max(p[0] for p in positions) == pytest.approx(2.0)
    assert min(p[1] for p in positions) == pytest.approx(0.0)
    assert max(p[1] for p in positions) == pytest.approx(10.0)
    assert min(p[2] for p in positions) == pytest.approx(-4.0)
    assert max(p[2] for p in positions) == pytest.approx(0.0)
    # 根 transform 平移分量 = 锚点 ECEF；局部原点 (0,0,0) 对应 (LNG, LAT, alt)。
    origin = enu_to_ecef_transform(LNG, LAT, 0.0)
    assert tileset["root"]["transform"][12:15] == pytest.approx(origin[12:15])

    meta = _assert_task_meta(env)
    assert meta["coordinateSystem"] == {"srid": 4326, "bboxSrid": 4326}
    assert meta["inputs"] == [{"source": "workspace", "path": "inputs/box.obj", "kind": "file"}]


def test_default_location_zero_and_partial_lng_lat_rejected(settings: Any, tmp_path: Path) -> None:
    env = _prepare(settings, tmp_path, tool={"alt": 30.0, "upAxis": "Z"})
    _run(env)
    result = env.ctx.result_json
    summary = result["summary"]
    assert summary["anchor"] == {"lng": 0.0, "lat": 0.0, "alt": 30.0}
    assert summary["locationSource"] == "default"
    assert any("默认放置于经度 0、纬度 0" in item for item in result["warnings"])
    tileset, _ = _load_tileset(env.output_dir)
    assert tileset["root"]["transform"] == pytest.approx(enu_to_ecef_transform(0.0, 0.0, 30.0))
    assert summary["heightRange"] == pytest.approx([30.0, 40.0], abs=1e-3)
    assert result["bbox"][0] == pytest.approx(0.0, abs=1e-9)
    assert result["bbox"][1] == pytest.approx(0.0, abs=1e-9)

    for index, (tool, message) in enumerate(
        (
            ({"lng": LNG}, "同时提供"),
            ({"lat": LAT}, "同时提供"),
        )
    ):
        env2 = _prepare(settings, tmp_path / f"partial_{index}", tool=tool)
        with pytest.raises(HandlerError, match=message):
            _run(env2)
        assert not (env2.output_dir / "tileset.json").exists()


def test_heading_pitch_roll_scale_applied_via_root_transform(settings: Any, tmp_path: Path) -> None:
    env = _prepare(
        settings,
        tmp_path,
        tool={
            "lng": LNG,
            "lat": LAT,
            "alt": 100.0,
            "heading": 30.0,
            "pitch": 15.0,
            "roll": -10.0,
            "scale": 2.5,
            "upAxis": "Z",
        },
    )
    _run(env)
    result = env.ctx.result_json
    summary = result["summary"]
    tileset, _ = _load_tileset(env.output_dir)
    expected = compose_root_transform(
        LNG, LAT, 100.0, heading=30.0, pitch=15.0, roll=-10.0, scale=2.5
    )
    assert tileset["root"]["transform"] == pytest.approx(expected)
    assert tileset["root"]["transform"] != pytest.approx(enu_to_ecef_transform(LNG, LAT, 100.0))
    anchor_ecef = enu_to_ecef_transform(LNG, LAT, 100.0)
    assert tileset["root"]["transform"][12:15] == pytest.approx(anchor_ecef[12:15])
    # 平移（锚点）不随旋转缩放改变；缩放/旋转只作用于线性部分。
    assert summary["scale"] == 2.5
    assert summary["heading"] == 30.0
    assert summary["pitch"] == 15.0
    assert summary["roll"] == -10.0
    assert summary["anchor"] == {"lng": LNG, "lat": LAT, "alt": 100.0}
    # 几何本身不缩放、不旋转；scale 只经 root.transform 生效。
    glb = _model_geometry(env.output_dir)
    assert max(p[1] for p in glb.primitives[0].positions) == pytest.approx(10.0)
    assert max(p[0] for p in glb.primitives[0].positions) == pytest.approx(2.0)
    assert "scale" not in json.loads((env.output_dir / "tileset.json").read_text("utf-8"))


# ---------------------------------------------------------------------------
# 纯函数：矩阵、bbox、tileset 构建
# ---------------------------------------------------------------------------


def test_root_transform_matrix_conventions_and_validation() -> None:
    lng, lat, alt = LNG, LAT, 50.0
    base = enu_to_ecef_transform(lng, lat, alt)
    assert compose_root_transform(lng, lat, alt) == [float(value) for value in base]
    assert enu_rotation_matrix(0.0, 0.0, 0.0) == (
        1.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        1.0,
    )
    identity16 = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    assert mat4_multiply([float(v) for v in base], identity16) == pytest.approx(
        [float(v) for v in base], abs=1e-9
    )
    # 旋转/缩放只改变线性部分，平移分量始终是锚点 ECEF。
    rotated = compose_root_transform(lng, lat, alt, heading=90.0, pitch=90.0, roll=90.0, scale=3.0)
    assert len(rotated) == 16
    assert rotated[3] == rotated[7] == rotated[11] == 0.0
    assert rotated[15] == 1.0
    assert rotated[12:15] == pytest.approx(base[12:15])
    # heading=90°：ENU 北向 → 东向；pitch=90°：北向 → 上；roll=90°：东向 → 下；scale=3：东向 ×3。
    assert apply_transform(
        compose_root_transform(lng, lat, alt, heading=90.0), 0.0, 1.0, 0.0
    ) == pytest.approx(apply_transform(base, 1.0, 0.0, 0.0), abs=1e-6)
    assert apply_transform(
        compose_root_transform(lng, lat, alt, pitch=90.0), 0.0, 1.0, 0.0
    ) == pytest.approx(apply_transform(base, 0.0, 0.0, 1.0), abs=1e-6)
    assert apply_transform(
        compose_root_transform(lng, lat, alt, roll=90.0), 1.0, 0.0, 0.0
    ) == pytest.approx(apply_transform(base, 0.0, 0.0, -1.0), abs=1e-6)
    assert apply_transform(
        compose_root_transform(lng, lat, alt, scale=3.0), 1.0, 0.0, 0.0
    ) == pytest.approx(apply_transform(base, 3.0, 0.0, 0.0), abs=1e-6)
    # 组合顺序：先 roll 再 pitch 再 heading；heading=90、pitch=90 时北向先抬到上，绕 Z 旋转不变。
    combined = compose_root_transform(lng, lat, alt, heading=90.0, pitch=90.0)
    assert apply_transform(combined, 0.0, 1.0, 0.0) == pytest.approx(
        apply_transform(base, 0.0, 0.0, 1.0), abs=1e-6
    )
    # 缩放旋转不改变锚点。
    assert apply_transform(rotated, 0.0, 0.0, 0.0) == pytest.approx(base[12:15])

    for kwargs, message in (
        ({"lng": 181.0, "lat": 0.0}, "lng/lat"),
        ({"lng": 0.0, "lat": -91.0}, "lng/lat"),
        ({"lng": 0.0, "lat": 0.0, "scale": 0.0}, "scale"),
        ({"lng": 0.0, "lat": 0.0, "heading": float("nan")}, "有限数值"),
        ({"lng": 0.0, "lat": 0.0, "pitch": float("inf")}, "有限数值"),
    ):
        with pytest.raises(ModelConvertError, match=message):
            compose_root_transform(**kwargs)


def test_geodetic_bounds_and_tileset_builder() -> None:
    geometry = _box_geometry()
    transform = compose_root_transform(LNG, LAT, 50.0)
    bounds = compute_geodetic_bounds(geometry, transform)
    assert bounds.gltf_bbox_min == pytest.approx((0.0, 0.0, -4.0))
    assert bounds.gltf_bbox_max == pytest.approx((2.0, 10.0, 0.0))
    west, south, east, north = bounds.bbox
    assert west <= LNG <= east
    assert south <= LAT <= north
    assert bounds.min_height == pytest.approx(50.0, abs=1e-3)
    assert bounds.max_height == pytest.approx(60.0, abs=1e-3)
    assert bounds.center[0] == pytest.approx((west + east) / 2.0)
    assert bounds.center[1] == pytest.approx((south + north) / 2.0)
    assert bounds.center[2] == pytest.approx((bounds.min_height + bounds.max_height) / 2.0)
    assert east - west == pytest.approx(2.0 / (111_320 * math.cos(math.radians(LAT))), rel=0.03)
    assert north - south == pytest.approx(4.0 / 110_540, rel=0.05)

    # glTF Y-up 约定：局部 +Y 是“上”，经 (x, -z, y) 进入 ENU 并抬升高程；局部 +x 向东。
    def geodetic_of(x: float, y: float, z: float) -> tuple[float, float, float]:
        ecef = apply_transform(transform, x, -z, y)
        result = ecef_to_geodetic(*ecef)
        assert result is not None
        return result

    top_lat, top_lon, top_alt = geodetic_of(0.0, 10.0, 0.0)
    assert top_lat == pytest.approx(LAT, abs=1e-9)
    assert top_lon == pytest.approx(LNG, abs=1e-9)
    assert top_alt == pytest.approx(60.0, abs=1e-3)
    east_lat, east_lon, east_alt = geodetic_of(2.0, 0.0, 0.0)
    assert east_lat == pytest.approx(LAT, abs=1e-7)
    assert east_lon > LNG
    assert east_alt == pytest.approx(50.0, abs=1e-3)
    north_lat, north_lon, north_alt = geodetic_of(0.0, 0.0, -4.0)
    assert north_lat > LAT
    assert north_lon == pytest.approx(LNG, abs=1e-7)
    assert north_alt == pytest.approx(50.0, abs=1e-3)

    tileset = build_model_tileset("model.glb", transform=transform, bounds=bounds)
    summary = validate_tileset_document(tileset)
    assert summary.asset_version == "1.1"
    assert summary.content_uris == ("model.glb",)
    assert summary.geometric_error == 0.0
    region = tileset["root"]["boundingVolume"]["region"]
    assert region[:4] == pytest.approx([math.radians(v) for v in bounds.bbox])
    assert region[4:] == pytest.approx([bounds.min_height, bounds.max_height])
    assert tileset["root"]["transform"] == pytest.approx(transform)
    with pytest.raises(ModelConvertError, match="geometricError"):
        build_model_tileset("model.glb", transform=transform, bounds=bounds, geometric_error=-1.0)


# ---------------------------------------------------------------------------
# 格式：GLB / glTF / STL / PLY / FBX
# ---------------------------------------------------------------------------


def test_glb_and_gltf_inputs(settings: Any, tmp_path: Path) -> None:
    env = _prepare(
        settings,
        tmp_path / "glb",
        files={"inputs/model.glb": _glb_bytes()},
        tool={"lng": LNG, "lat": LAT},
    )
    _run(env)
    summary = env.ctx.result_json["summary"]
    assert summary["sourceFormat"] == "glb"
    assert summary["sourceUpAxis"] == "Y"
    assert summary["axisRotated"] is False
    assert summary["triangleCount"] == 12
    assert summary["vertexCount"] == 8
    assert env.ctx.result_json["warnings"] == []
    glb = _model_geometry(env.output_dir)
    assert max(p[1] for p in glb.primitives[0].positions) == pytest.approx(10.0)

    env2 = _prepare(
        settings,
        tmp_path / "gltf",
        files={"inputs/model.gltf": _gltf_text()},
        tool={"lng": LNG, "lat": LAT},
    )
    _run(env2)
    summary2 = env2.ctx.result_json["summary"]
    assert summary2["sourceFormat"] == "gltf"
    assert summary2["triangleCount"] == 12
    assert summary2["vertexCount"] == 8
    assert _load_tileset(env2.output_dir)[1].content_uris == ("model.glb",)


def test_gltf_textures_are_reported_not_preserved(settings: Any, tmp_path: Path) -> None:
    env = _prepare(
        settings,
        tmp_path,
        files={"inputs/textured.gltf": _gltf_with_embedded_texture()},
        tool={"lng": LNG, "lat": LAT},
    )
    _run(env)
    result = env.ctx.result_json
    summary = result["summary"]
    assert summary["sourceFormat"] == "gltf"
    assert summary["texturesPresent"] is True
    assert summary["texturesPreserved"] is False
    assert summary["textureFormat"] == "original"
    assert any("纹理/图像引用" in item and "不携带贴图" in item for item in result["warnings"])
    assert _model_geometry(env.output_dir).triangle_count == 12
    meta = _assert_task_meta(env)
    assert meta["summary"]["texturesPresent"] is True


def test_stl_input(settings: Any, tmp_path: Path) -> None:
    env = _prepare(
        settings,
        tmp_path,
        files={"inputs/two.stl": _stl_ascii()},
        tool={"lng": LNG, "lat": LAT},
    )
    _run(env)
    summary = env.ctx.result_json["summary"]
    assert summary["sourceFormat"] == "stl"
    assert summary["triangleCount"] == 2
    assert summary["vertexCount"] == 6
    assert summary["materialCount"] == 1
    assert env.ctx.result_json["warnings"] == []
    glb = _model_geometry(env.output_dir)
    assert glb.triangle_count == 2
    assert glb.primitives[0].normals[0] == pytest.approx((0.0, 0.0, 1.0))


def test_ply_input_with_vertex_color_warning(settings: Any, tmp_path: Path) -> None:
    env = _prepare(
        settings,
        tmp_path,
        files={"inputs/quad.ply": _ply_ascii()},
        tool={"lng": LNG, "lat": LAT},
    )
    _run(env)
    result = env.ctx.result_json
    summary = result["summary"]
    assert summary["sourceFormat"] == "ply"
    assert summary["triangleCount"] == 2
    assert summary["vertexCount"] == 4
    assert any("PLY" in item and "顶点颜色" in item for item in result["warnings"])
    glb = _model_geometry(env.output_dir)
    assert glb.triangle_count == 2
    assert glb.vertex_count == 4


def test_fbx_input_extracts_geometry_with_limitation_warnings(
    settings: Any, tmp_path: Path
) -> None:
    env = _prepare(
        settings,
        tmp_path,
        files={"inputs/cube.fbx": _fbx_ascii()},
        tool={"lng": LNG, "lat": LAT},
    )
    _run(env)
    result = env.ctx.result_json
    summary = result["summary"]
    assert summary["sourceFormat"] == "fbx"
    assert summary["triangleCount"] == 2
    assert summary["vertexCount"] == 4
    warnings = result["warnings"]
    assert any(
        "FBX 导入仅提取 Geometry 局部网格坐标" in item and "Lcl" in item for item in warnings
    )
    assert any("Material::Frame" in item or "Frame" in item for item in warnings)
    glb = _model_geometry(env.output_dir)
    assert glb.triangle_count == 2
    material = glb.primitives[0].material
    assert material.base_color[:3] == pytest.approx((0.8, 0.2, 0.1))
    assert material.name == "Frame"


# ---------------------------------------------------------------------------
# 网格简化
# ---------------------------------------------------------------------------


def test_simplify_ratio_reduces_grid_mesh(settings: Any, tmp_path: Path) -> None:
    env = _prepare(
        settings,
        tmp_path,
        files={"inputs/grid.obj": _grid_obj(10)},
        tool={"lng": LNG, "lat": LAT, "simplifyRatio": 0.5},
    )
    _run(env)
    result = env.ctx.result_json
    summary = result["summary"]
    assert summary["originalTriangleCount"] == 200
    assert summary["originalVertexCount"] == 121
    assert summary["simplifyRatio"] == 0.5
    assert summary["simplifyApplied"] is True
    assert summary["targetTriangleCount"] == 100
    assert 1 <= summary["triangleCount"] <= 100
    assert summary["triangleCount"] < summary["originalTriangleCount"]
    assert any("顶点聚类近似" in item for item in result["warnings"])
    glb = _model_geometry(env.output_dir)
    assert glb.triangle_count == summary["triangleCount"]
    assert glb.vertex_count == summary["vertexCount"]
    assert _load_tileset(env.output_dir)[1].content_uris == ("model.glb",)
    meta = _assert_task_meta(env)
    assert meta["summary"]["simplifyApplied"] is True


def test_simplify_no_reduction_warns_but_still_succeeds(settings: Any, tmp_path: Path) -> None:
    env = _prepare(
        settings,
        tmp_path,
        files={"inputs/box.obj": _obj_box()},
        tool={"lng": LNG, "lat": LAT, "upAxis": "Z", "simplifyRatio": 0.9},
    )
    _run(env)
    result = env.ctx.result_json
    summary = result["summary"]
    assert summary["originalTriangleCount"] == 12
    assert summary["simplifyApplied"] is False
    assert summary["triangleCount"] == 12
    assert any("未产生有效降面" in item for item in result["warnings"])
    assert _model_geometry(env.output_dir).triangle_count == 12


def test_simplify_unit_behaviour() -> None:
    box = _box_geometry()
    reported, report = simplify_geometry(box, 1.0)
    assert reported is box
    assert report.applied is False and report.warnings == ()

    reduced, report = simplify_geometry(box, 0.5)
    assert report.original_triangles == 12
    assert report.target_triangles == 6
    assert report.applied is True
    assert report.triangle_count == reduced.triangle_count < 12
    assert report.triangle_count <= report.target_triangles
    assert report.warnings and "顶点聚类近似" in report.warnings[0]
    reduced.validate()

    unchanged, report = simplify_geometry(box, 0.9)
    assert report.applied is False
    assert report.triangle_count == 12
    assert report.warnings and "未产生有效降面" in report.warnings[0]
    assert unchanged.triangle_count == 12

    _coarse, report = simplify_geometry(box, 0.05)
    assert report.target_triangles == 1
    assert report.applied is True
    assert report.triangle_count > report.target_triangles
    assert report.warnings and "未完全达到目标比例" in report.warnings[0]

    for ratio in (0.01, 1.5, "0.5", True):
        with pytest.raises(ModelConvertError, match="simplifyRatio"):
            simplify_geometry(box, ratio)  # type: ignore[arg-type]


def test_invalid_simplify_ratio_rejected_before_output(settings: Any, tmp_path: Path) -> None:
    for tool in (
        {"lng": LNG, "lat": LAT, "simplifyRatio": 0.04},
        {"lng": LNG, "lat": LAT, "simplifyRatio": 1.01},
        {"lng": LNG, "lat": LAT, "simplifyRatio": "abc"},
        {"lng": LNG, "lat": LAT, "simplifyRatio": True},
    ):
        env = _prepare(settings, tmp_path, tool=tool)
        with pytest.raises(HandlerError, match="simplifyRatio"):
            _run(env)
        assert not (env.output_dir / "tileset.json").exists()
        assert env.ctx.result_json == {}


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------


def test_draco_webp_ktx2_rejected_with_clear_reason(settings: Any, tmp_path: Path) -> None:
    cases = (
        ({"draco": True}, "Draco"),
        ({"textureFormat": "webp"}, "WebP/KTX2"),
        ({"textureFormat": "ktx2"}, "WebP/KTX2"),
    )
    for index, (extra, fragment) in enumerate(cases, start=1):
        env = _prepare(
            settings,
            tmp_path / f"case_{index}",
            tool={"lng": LNG, "lat": LAT, **extra},
        )
        with pytest.raises(HandlerError, match=fragment) as excinfo:
            _run(env)
        assert not (env.output_dir / "tileset.json").exists()
        assert not (env.output_dir / "model.glb").exists()
        assert env.ctx.result_json == {}
        assert env.progress == []
        if "textureFormat" in extra:
            assert str(extra["textureFormat"]) in str(excinfo.value)


@pytest.mark.parametrize(
    ("tool", "message"),
    [
        ({"lng": 181.0, "lat": 39.0}, "lng"),
        ({"lng": -181.0, "lat": 0.0}, "lng"),
        ({"lng": 0.0, "lat": 91.0}, "lat"),
        ({"lng": 0.0, "lat": -91.0}, "lat"),
        ({"lng": "abc", "lat": 39.0}, "必须是数值"),
        ({"lng": 116.4}, "同时提供"),
        ({"lat": 39.9}, "同时提供"),
        ({"alt": "high"}, "alt"),
        ({"heading": "x"}, "heading"),
        ({"pitch": float("inf")}, "pitch"),
        ({"roll": True}, "roll"),
        ({"scale": 0}, "大于 0"),
        ({"scale": -1}, "scale"),
        ({"scale": "abc"}, "scale"),
        ({"upAxis": "X"}, "upAxis"),
        ({"upAxis": 1}, "upAxis"),
        ({"draco": "maybe"}, "布尔值"),
        ({"textureFormat": "png"}, "textureFormat"),
        ({"simplifyRatio": "1.0.0"}, "simplifyRatio"),
    ],
)
def test_invalid_tool_params_rejected_before_output(
    settings: Any, tmp_path: Path, tool: dict[str, Any], message: str
) -> None:
    env = _prepare(settings, tmp_path, tool=tool)
    with pytest.raises(HandlerError, match=message):
        _run(env)
    assert not (env.output_dir / "tileset.json").exists()
    assert not (env.output_dir / "model.glb").exists()
    assert env.ctx.result_json == {}
    assert env.progress == []


def test_parse_options_defaults_and_overrides() -> None:
    defaults = parse_model_to_tiles_options({})
    assert defaults.lng is None and defaults.lat is None and defaults.alt is None
    assert defaults.heading == 0.0 and defaults.pitch == 0.0 and defaults.roll == 0.0
    assert defaults.scale == 1.0
    assert defaults.up_axis == "Y"
    assert defaults.draco is False
    assert defaults.texture_format == "original"
    assert defaults.simplify_ratio == 1.0
    assert parse_model_to_tiles_options({"lng": 0, "lat": 0}).lng == 0.0
    tuned = parse_model_to_tiles_options(
        {
            "lng": "116.4",
            "lat": "-39.9",
            "alt": "12",
            "heading": "30",
            "pitch": "-5",
            "roll": "0",
            "scale": "2",
            "upAxis": " z ",
            "draco": "true",
            "textureFormat": "ORIGINAL",
            "simplifyRatio": "0.5",
        }
    )
    assert tuned.lng == pytest.approx(116.4)
    assert tuned.lat == pytest.approx(-39.9)
    assert tuned.alt == pytest.approx(12.0)
    assert tuned.heading == 30.0
    assert tuned.pitch == -5.0
    assert tuned.roll == 0.0
    assert tuned.scale == 2.0
    assert tuned.up_axis == "Z"
    assert tuned.draco is True
    assert tuned.texture_format == "original"
    assert tuned.simplify_ratio == 0.5


# ---------------------------------------------------------------------------
# 输入定位、格式错误与清理
# ---------------------------------------------------------------------------


def test_no_candidates_and_path_security(settings: Any, tmp_path: Path) -> None:
    env = _prepare(
        settings,
        tmp_path,
        files={"inputs/notes.txt": "hello"},
    )
    with pytest.raises(HandlerError, match="未在输入路径中找到模型文件"):
        _run(env)
    assert not (env.output_dir / "tileset.json").exists()
    assert locate_model_candidates([env.data_dir / "inputs" / "notes.txt"]) == []

    for input_paths, message in (
        ([], "非空路径列表"),
        (["../escape.obj"], "上级跳转"),
        (["/absolute/escape.obj"], "绝对路径"),
        (["C:/absolute/escape.obj"], "绝对路径"),
        (["inputs\\bad.obj"], "反斜杠"),
        (["inputs/vsicurl/http://evil/x.obj"], "虚拟路径"),
        (["inputs/missing.obj"], "不存在"),
    ):
        current = _prepare(settings, tmp_path / f"path_{abs(hash(str(input_paths))) % 10_000}")
        current.params["inputPaths"] = input_paths
        ctx, _, _ = _make_ctx(
            settings,
            InMemoryRepository(),
            FakeStorage(),
            params=current.params,
        )
        with pytest.raises(HandlerError, match=message):
            ToolboxModelTo3DTilesHandler().run(ctx)


def test_corrupt_model_failure_cleans_stale_outputs(settings: Any, tmp_path: Path) -> None:
    env = _prepare(
        settings,
        tmp_path,
        files={"inputs/bad.obj": "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 99\n"},
    )
    output_dir = env.output_dir
    (output_dir / "tiles").mkdir(parents=True)
    (output_dir / "tiles" / "0.b3dm").write_bytes(b"stale")
    (output_dir / "tileset.json").write_text("stale", encoding="utf-8")
    (output_dir / "model.glb").write_bytes(b"stale")
    (output_dir / "task-meta.json").write_text("stale", encoding="utf-8")
    with pytest.raises(HandlerError, match="模型转 3D Tiles 失败"):
        _run(env)
    assert not (output_dir / "tiles").exists()
    assert not (output_dir / "tileset.json").exists()
    assert not (output_dir / "model.glb").exists()
    assert not (output_dir / "task-meta.json").exists()
    assert env.ctx.result_json == {}


def test_candidate_priority_directory_and_zip_inputs(settings: Any, tmp_path: Path) -> None:
    glb = _glb_bytes()
    obj = _obj_box()
    env = _prepare(
        settings,
        tmp_path / "multi",
        files={"inputs/multi/a.obj": obj, "inputs/multi/b.glb": glb},
        input_paths=["inputs/multi"],
    )
    _run(env)
    result = env.ctx.result_json
    assert result["summary"]["sourceFile"] == "b.glb"
    assert result["summary"]["sourceFormat"] == "glb"
    assert any("候选模型文件" in item and "b.glb" in item for item in result["warnings"])

    env2 = _prepare(
        settings,
        tmp_path / "folder",
        files={"inputs/folder/nested/scene.ply": _ply_ascii()},
        input_paths=["inputs/folder"],
    )
    _run(env2)
    assert env2.ctx.result_json["summary"]["sourceFile"] == "scene.ply"
    assert env2.ctx.result_json["summary"]["sourceFormat"] == "ply"

    zip_path = tmp_path / "zipcase" / "model.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("pack/model.obj", obj)
    env3 = _prepare(
        settings,
        tmp_path / "zipcase",
        files={"inputs/model.zip": zip_path.read_bytes()},
    )
    _run(env3)
    assert env3.ctx.result_json["summary"]["sourceFile"] == "model.obj"
    assert env3.ctx.result_json["summary"]["triangleCount"] == 12


def test_external_buffer_gltf_allowed_within_root_and_escape_rejected(
    settings: Any, tmp_path: Path
) -> None:
    env = _prepare(
        settings,
        tmp_path / "ok",
        files={
            "inputs/ext/scene.gltf": _external_gltf_json("scene.bin"),
            "inputs/ext/scene.bin": _external_buffer_bytes(),
        },
        input_paths=["inputs/ext/scene.gltf"],
        tool={"lng": LNG, "lat": LAT},
    )
    _run(env)
    summary = env.ctx.result_json["summary"]
    assert summary["sourceFormat"] == "gltf"
    assert summary["triangleCount"] == 1
    assert summary["vertexCount"] == 3

    env2 = _prepare(
        settings,
        tmp_path / "escape",
        files={
            "inputs/ext/bad.gltf": _external_gltf_json("../secret.bin"),
            "inputs/secret.bin": _external_buffer_bytes(),
        },
        input_paths=["inputs/ext/bad.gltf"],
    )
    with pytest.raises(HandlerError, match="模型转 3D Tiles 失败") as excinfo:
        _run(env2)
    assert "路径穿越" in str(excinfo.value)
    assert not (env2.output_dir / "model.glb").exists()
    assert not (env2.output_dir / "tileset.json").exists()


# ---------------------------------------------------------------------------
# 注册与 dataset 模式
# ---------------------------------------------------------------------------


def test_register_true_uploads_tileset_and_glb(settings: Any, tmp_path: Path) -> None:
    repo, storage = InMemoryRepository(), FakeStorage()
    repo.add_dataset(31, category="model_3d", status="processing")
    env = _prepare(
        settings,
        tmp_path,
        tool={"lng": LNG, "lat": LAT, "upAxis": "Z"},
        register=True,
        target_id=31,
        repo=repo,
        storage=storage,
        job_id=7,
        dataset_id=31,
    )
    update = _run(env)
    output_dir = env.output_dir
    result = env.ctx.result_json
    assert result["registered"] is True
    assert result["datasetId"] == 31
    assert result["artifactKey"] == "models/31/tileset.json"
    assert result["bucket"] == "gis-models"
    assert result["prefix"] == "models/31"
    assert result["files"] == [
        {"path": "model.glb", "size": (output_dir / "model.glb").stat().st_size},
        {"path": "tileset.json", "size": (output_dir / "tileset.json").stat().st_size},
    ]

    assert update.status == "ready"
    assert update.artifact_key == "models/31/tileset.json"
    assert update.srid == 4326
    assert update.bbox is not None
    assert update.bbox == tuple(result["summary"]["bbox"])
    assert update.center_lng is not None and update.center_lat is not None
    assert update.center_alt is not None
    meta_json = update.meta_json
    assert meta_json["kind"] == "toolbox"
    assert meta_json["generator"] == "toolbox_model_to_3dtiles"
    assert meta_json["toolboxTool"] == "toolbox_model_to_3dtiles"
    assert meta_json["artifactKey"] == "models/31/tileset.json"
    assert meta_json["artifactBucket"] == "gis-models"
    assert meta_json["artifactPrefix"] == "models/31"
    assert meta_json["modelFormat"] == "3dtiles"
    assert meta_json["contentFormat"] == "glb"
    assert meta_json["gltfUpAxis"] == "Y"
    assert meta_json["sourceFormat"] == "obj"
    assert meta_json["sourceUpAxis"] == "Z"
    assert meta_json["upAxis"] == "Y"
    assert meta_json["axisRotated"] is True
    assert meta_json["scale"] == 1.0
    assert meta_json["anchor"] == {"lng": LNG, "lat": LAT, "alt": 0.0}
    assert meta_json["locationSource"] == "params"
    assert meta_json["draco"] is False
    assert meta_json["vertexCount"] == 8
    assert meta_json["triangleCount"] == 12
    assert meta_json["fileCount"] == 2
    assert meta_json["srid"] == 4326
    assert meta_json["warnings"] == []

    assert len(storage.directory_upload_calls) == 1
    call = storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-models"
    assert call["prefix"] == "models/31"
    assert set(call["keys"]) == {"models/31/tileset.json", "models/31/model.glb"}
    assert "models/31/task-meta.json" not in storage.uploaded
    assert storage.uploaded["models/31/tileset.json"] == (output_dir / "tileset.json").read_bytes()
    assert storage.uploaded["models/31/model.glb"] == (output_dir / "model.glb").read_bytes()

    task_meta = _assert_task_meta(env)
    assert task_meta["registered"] is True
    assert task_meta["datasetId"] == 31
    assert task_meta["parameters"] == _tool_params(env.params)
    assert task_meta["coordinateSystem"] == {"srid": 4326, "bboxSrid": 4326}
    assert task_meta["inputs"] == [
        {"source": "workspace", "path": "inputs/box.obj", "kind": "file"}
    ]


def test_dataset_mode_uses_source_center_and_registers(settings: Any, tmp_path: Path) -> None:
    raw = tmp_path / "raw_box.obj"
    raw.write_text(_obj_box(), encoding="utf-8")
    repo, storage = InMemoryRepository(), FakeStorage(raw_files={"raw/model/box.obj": raw})
    repo.add_dataset(
        8,
        category="model_3d",
        raw_key="raw/model/box.obj",
        status="ready",
        bbox=(121.49, 31.19, 121.51, 31.21),
        center_lng=121.5,
        center_lat=31.2,
        center_alt=12.0,
    )
    repo.add_dataset(30, category="model_3d", status="processing")
    env = _prepare(
        settings,
        tmp_path,
        files={},
        tool={"upAxis": "Z"},
        register=True,
        target_id=30,
        envelope={
            "inputMode": "dataset",
            "inputPaths": [],
            "sourceDatasetId": 8,
        },
        repo=repo,
        storage=storage,
        job_id=5,
        dataset_id=30,
    )
    update = _run(env)
    result = env.ctx.result_json
    summary = result["summary"]
    assert result["inputMode"] == "dataset"
    assert summary["anchor"] == {"lng": 121.5, "lat": 31.2, "alt": 12.0}
    assert summary["locationSource"] == "sourceDataset"
    assert not any("默认放置于经度 0" in item for item in result["warnings"])
    # 基座把 dataset raw 下载到临时目录时统一命名为 raw.<ext>。
    assert summary["sourceFile"] == "raw.obj"
    assert summary["sourceFormat"] == "obj"
    assert storage.download_requests == ["raw/model/box.obj"]
    tileset, _ = _load_tileset(env.output_dir)
    assert tileset["root"]["transform"] == pytest.approx(enu_to_ecef_transform(121.5, 31.2, 12.0))
    assert summary["heightRange"] == pytest.approx([12.0, 22.0], abs=1e-3)

    assert update.status == "ready"
    assert update.artifact_key == "models/30/tileset.json"
    assert set(storage.uploaded) == {"models/30/tileset.json", "models/30/model.glb"}
    assert update.meta_json is not None
    assert update.meta_json["locationSource"] == "sourceDataset"
    assert update.meta_json["anchor"] == {"lng": 121.5, "lat": 31.2, "alt": 12.0}
    assert update.meta_json["sourceFile"] == "raw.obj"
    assert update.meta_json["sourceFormat"] == "obj"
    meta = _assert_task_meta(env)
    assert meta["inputs"][0]["source"] == "dataset"
    assert meta["inputs"][0]["datasetId"] == 8
    assert meta["parameters"] == {"upAxis": "Z"}


# ---------------------------------------------------------------------------
# 取消清理
# ---------------------------------------------------------------------------


def test_cancel_during_conversion_cleans_output(settings: Any, tmp_path: Path) -> None:
    output_dir = tmp_path / "data" / "outputs" / "tiles3d" / "task_1"

    def on_progress(value: int, event: threading.Event) -> None:
        if value >= 35:
            event.set()

    env = _prepare(settings, tmp_path, tool={"lng": LNG, "lat": LAT}, on_progress=on_progress)
    (output_dir / "tiles").mkdir(parents=True)
    (output_dir / "tiles" / "0.b3dm").write_bytes(b"stale")
    (output_dir / "tileset.json").write_text("stale", encoding="utf-8")
    (output_dir / "model.glb").write_bytes(b"stale")
    (output_dir / "task-meta.json").write_text("stale", encoding="utf-8")
    with pytest.raises(TaskCanceledError):
        _run(env)
    assert not (output_dir / "tiles").exists()
    assert not (output_dir / "tileset.json").exists()
    assert not (output_dir / "model.glb").exists()
    assert not (output_dir / "task-meta.json").exists()
    assert env.ctx.result_json == {}
    assert 35 in env.progress


# ---------------------------------------------------------------------------
# 纹理引用检测（纯函数）
# ---------------------------------------------------------------------------


def test_source_has_textures_detection(tmp_path: Path) -> None:
    gltf = tmp_path / "textured.gltf"
    gltf.write_text(_gltf_with_embedded_texture(), encoding="utf-8")
    plain = tmp_path / "plain.gltf"
    plain.write_text(_gltf_text(), encoding="utf-8")
    obj = tmp_path / "mapped.obj"
    obj.write_text("mtllib mapped.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    (tmp_path / "mapped.mtl").write_text(
        "newmtl m\nKd 1 1 1\nmap_Kd albedo.png\n", encoding="utf-8"
    )
    plain_obj = tmp_path / "plain.obj"
    plain_obj.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    assert source_has_textures(gltf) is True
    assert source_has_textures(plain) is False
    assert source_has_textures(obj) is True
    assert source_has_textures(plain_obj) is False
    assert source_has_textures(tmp_path / "missing.glb") is False
