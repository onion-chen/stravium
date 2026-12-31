"""``toolbox_model_convert`` 单元测试。

覆盖：参数默认值/camelCase 与 snake_case/非法值与 ``draco=true`` 报错；OBJ+MTL、
GLB、glTF、STL、PLY、FBX 真实转换；upAxis/scale 旋转与缩放；材质基色与法线保留；
自包含 glTF data URI；目录与 ZIP 输入；贴图/材质丢失 warning；输出清理与取消。
"""

from __future__ import annotations

import json
import struct
import threading
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.model_convert_core import (
    Material,
    ModelGeometry,
    Primitive,
    parse_glb_bytes,
    parse_gltf_text,
    parse_obj_text,
    write_gltf,
)
from gis_processor.handlers.toolbox_model_convert import (
    ToolboxModelConvertHandler,
    parse_model_convert_options,
)
from gis_processor.models import Job

# ---------------------------------------------------------------------------
# 样本
# ---------------------------------------------------------------------------


def _colored_obj() -> str:
    """1 个三角形；顶点 (1,2,3) 便于校验 Z-up→Y-up 旋转与缩放。"""

    return "\n".join(
        [
            "mtllib cube.mtl",
            "o tri",
            "usemtl body",
            "v 1 2 3",
            "v 0 0 0",
            "v 1 0 0",
            "vn 0 1 0",
            "f 1//1 2//1 3//1",
            "",
        ]
    )


def _colored_mtl() -> str:
    return "\n".join(["newmtl body", "Kd 0.25 0.5 0.75", ""])


def _obj_box() -> str:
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
            '    Creator: "toolbox convert test fixture"',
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


def _tiny_png(width: int = 2, height: int = 2) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + bytes([200, 40, 40, 255]) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _tiny_textured_glb() -> bytes:
    """最小 glTF 2.0 二进制：1 个三角形 + 内嵌 PNG 贴图，用于验证贴图丢失告警。"""

    positions = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    indices = struct.pack("<3H", 0, 1, 2) + b"\x00\x00"
    image = _tiny_png()
    parts = [positions, indices, image]
    offsets: list[int] = []
    cursor = 0
    for part in parts:
        offsets.append(cursor)
        cursor += len(part)
    binary = b"".join(parts)
    gltf: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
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
            {"buffer": 0, "byteOffset": offsets[0], "byteLength": len(positions), "target": 34962},
            {"buffer": 0, "byteOffset": offsets[1], "byteLength": 6, "target": 34963},
            {"buffer": 0, "byteOffset": offsets[2], "byteLength": len(image)},
        ],
        "buffers": [{"byteLength": len(binary)}],
        "images": [{"bufferView": 2, "mimeType": "image/png"}],
        "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}],
        "textures": [{"source": 0, "sampler": 0}],
        "materials": [
            {
                "pbrMetallicRoughness": {
                    "baseColorTexture": {"index": 0},
                    "metallicFactor": 0.0,
                    "roughnessFactor": 1.0,
                }
            }
        ],
    }
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_bytes += b" " * ((4 - len(json_bytes) % 4) % 4)
    binary += b"\x00" * ((4 - len(binary) % 4) % 4)
    total = 12 + 8 + len(json_bytes) + 8 + len(binary)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<I4s", len(json_bytes), b"JSON")
        + json_bytes
        + struct.pack("<I4s", len(binary), b"BIN\x00")
        + binary
    )


# ---------------------------------------------------------------------------
# 测试辅助
# ---------------------------------------------------------------------------


def _make_ctx(
    tmp_path: Path,
    *,
    params: dict[str, Any],
    job_id: int = 1,
    cancel: bool = False,
    repo: InMemoryRepository | None = None,
    storage: FakeStorage | None = None,
) -> tuple[JobContext, list[int]]:
    settings = make_settings(tmp_path)
    event = threading.Event()
    if cancel:
        event.set()
    job = Job(
        id=job_id,
        dataset_id=None,
        job_type="toolbox_model_convert",
        queue="heavy",
        params_json=dict(params),
        task_name="model-convert-test",
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=None,
        settings=settings,
        repository=repo if repo is not None else InMemoryRepository(),
        storage=storage if storage is not None else FakeStorage(),
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress.append,
    )
    return ctx, progress


def _prepare(
    tmp_path: Path,
    files: dict[str, str | bytes],
    *,
    input_paths: list[str] | None = None,
    tool: dict[str, Any] | None = None,
    job_id: int = 1,
    cancel: bool = False,
) -> tuple[Path, Path, JobContext, list[int]]:
    data_dir = tmp_path / "data"
    for relative, content in files.items():
        path = data_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    output_rel = f"outputs/model_convert/job_{job_id}"
    params: dict[str, Any] = {
        "dataDir": str(data_dir),
        "outputDir": output_rel,
        "inputMode": "workspace",
        "inputPaths": list(input_paths if input_paths is not None else files),
        "registerAsDataset": False,
    }
    if tool:
        params.update(tool)
    ctx, progress = _make_ctx(tmp_path, params=params, job_id=job_id, cancel=cancel)
    return data_dir, data_dir / output_rel, ctx, progress


def _run(ctx: JobContext) -> Any:
    return ToolboxModelConvertHandler().run(ctx)


def _single_triangle(geometry: Any) -> tuple[list[tuple[float, float, float]], list[Any], Any]:
    assert geometry.triangle_count == 1
    assert len(geometry.primitives) == 1
    primitive = geometry.primitives[0]
    return primitive.positions, primitive.normals, primitive.material


# ===========================================================================
# 1. 参数校验
# ===========================================================================


def test_parse_model_convert_options_defaults_aliases_and_errors() -> None:
    defaults = parse_model_convert_options({})
    assert defaults.target_format == "glb"
    assert defaults.up_axis == "Y"
    assert defaults.scale == 1.0
    assert defaults.draco is False

    alias = parse_model_convert_options(
        {"target_format": "gltf", "up_axis": "z", "scale": "2.5", "draco": "false"}
    )
    assert alias.target_format == "gltf"
    assert alias.up_axis == "Z"
    assert alias.scale == 2.5
    assert alias.draco is False
    assert (
        parse_model_convert_options({"targetFormat": " OBJ ", "upAxis": "y"}).target_format == "obj"
    )
    assert parse_model_convert_options({"upAxis": "Z"}).up_axis == "Z"

    cases = [
        ({"targetFormat": "stl"}, "targetFormat 仅支持"),
        ({"targetFormat": 1}, "targetFormat 仅支持"),
        ({"upAxis": "X"}, "upAxis 仅支持"),
        ({"upAxis": 1}, "upAxis 仅支持"),
        ({"scale": 0}, "scale"),
        ({"scale": -1}, "scale"),
        ({"scale": "abc"}, "scale"),
        ({"scale": True}, "scale"),
        ({"draco": "maybe"}, "draco 必须是布尔值"),
        ({"draco": 2}, "draco 必须是布尔值"),
        ({"draco": True}, "draco=true 当前不可用"),
    ]
    for raw, fragment in cases:
        with pytest.raises(HandlerError, match=fragment):
            parse_model_convert_options(raw)


# ===========================================================================
# 2. 真实模型转换
# ===========================================================================


def test_convert_obj_with_mtl_to_glb_preserves_material_and_normals(tmp_path: Path) -> None:
    files = {"inputs/scene.obj": _colored_obj(), "inputs/cube.mtl": _colored_mtl()}
    data_dir = tmp_path / "data"
    stale_out = data_dir / "outputs" / "model_convert" / "job_1"
    stale_out.mkdir(parents=True, exist_ok=True)
    (stale_out / "model.obj").write_text("stale", encoding="utf-8")
    (stale_out / "task-meta.json").write_text("{}", encoding="utf-8")

    _, out, ctx, progress = _prepare(tmp_path, files, input_paths=["inputs/scene.obj"])
    _run(ctx)
    assert sorted(path.name for path in out.iterdir()) == ["model.glb", "task-meta.json"]

    geometry = parse_glb_bytes((out / "model.glb").read_bytes(), label="model.glb")
    positions, normals, material = _single_triangle(geometry)
    assert sorted(positions) == sorted([(1.0, 2.0, 3.0), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)])
    assert normals[0] == pytest.approx((0.0, 1.0, 0.0), abs=1e-6)
    assert material.base_color == pytest.approx((0.25, 0.5, 0.75, 1.0), abs=1e-6)

    payload = ctx.result_json
    assert payload["success"] is True
    assert payload["toolType"] == "toolbox_model_convert"
    assert payload["outputDir"] == "outputs/model_convert/job_1"
    assert payload["bbox"] is None and payload["srid"] == 4326
    assert [item["path"] for item in payload["files"]] == ["model.glb"]
    assert payload["fileCount"] == 1
    summary = payload["summary"]
    assert summary["targetFormat"] == "glb"
    assert summary["sourceFormat"] == "obj"
    assert summary["sourceUpAxis"] == "Y"
    assert summary["upAxis"] == "Y"
    assert summary["axisRotated"] is False
    assert summary["scale"] == 1.0
    assert summary["draco"] is False
    assert summary["materialBaseColorPreserved"] is True
    assert summary["vertexCount"] == 3 and summary["triangleCount"] == 1
    assert summary["materialCount"] == 1
    assert (
        "源格式 OBJ 的贴图不参与转换（贴图丢失）；输出仅保留几何、法线与材质基色"
        in payload["warnings"]
    )
    assert summary["georeferenced"] is False and summary["srid"] == 4326
    assert max(progress) <= 100 and progress[-1] == 99

    meta = json.loads((out / "task-meta.json").read_text(encoding="utf-8"))
    for key, value in payload.items():
        assert meta[key] == value
    # 参数缺省时 tool_params 为空，summary 中记录的是填充默认值后的生效值。
    assert meta["parameters"] == {}
    assert meta["inputs"][0]["path"] == "inputs/scene.obj"


def test_convert_obj_z_up_scale_to_gltf_self_contained(tmp_path: Path) -> None:
    files = {"inputs/scene.obj": _colored_obj(), "inputs/cube.mtl": _colored_mtl()}
    _, out, ctx, _ = _prepare(
        tmp_path,
        files,
        input_paths=["inputs/scene.obj"],
        tool={"targetFormat": "gltf", "upAxis": "z", "scale": 2.0},
    )
    _run(ctx)
    assert sorted(path.name for path in out.iterdir()) == ["model.gltf", "task-meta.json"]
    document = json.loads((out / "model.gltf").read_text(encoding="utf-8"))
    assert document["asset"]["version"] == "2.0"
    assert document["buffers"][0]["uri"].startswith("data:application/octet-stream;base64,")
    assert len(document["buffers"]) == 1

    geometry = parse_gltf_text((out / "model.gltf").read_text(encoding="utf-8"), label="model.gltf")
    positions, normals, material = _single_triangle(geometry)
    # Z-up → Y-up： (x, y, z) -> (x, z, -y)，再乘 scale=2。
    assert (2.0, 6.0, -4.0) in [tuple(round(value, 6) for value in item) for item in positions]
    assert (0.0, 0.0, 0.0) in positions
    assert (2.0, 0.0, 0.0) in [tuple(round(value, 6) for value in item) for item in positions]
    assert normals[0] == pytest.approx((0.0, 0.0, -1.0), abs=1e-6)
    assert material.base_color == pytest.approx((0.25, 0.5, 0.75, 1.0), abs=1e-6)

    summary = ctx.result_json["summary"]
    assert summary["targetFormat"] == "gltf"
    assert summary["sourceUpAxis"] == "Z"
    assert summary["upAxis"] == "Y"
    assert summary["axisRotated"] is True
    assert summary["scale"] == 2.0
    assert summary["modelPath"] == "model.gltf"
    assert summary["modelBytes"] == (out / "model.gltf").stat().st_size
    meta = json.loads((out / "task-meta.json").read_text(encoding="utf-8"))
    assert meta["parameters"] == {"targetFormat": "gltf", "upAxis": "z", "scale": 2.0}


def test_convert_textured_glb_to_obj_reports_texture_loss(tmp_path: Path) -> None:
    _, out, ctx, _ = _prepare(
        tmp_path,
        {"inputs/model.glb": _tiny_textured_glb()},
        tool={"targetFormat": "obj"},
    )
    _run(ctx)
    assert sorted(path.name for path in out.iterdir()) == ["model.obj", "task-meta.json"]
    obj_text = (out / "model.obj").read_text(encoding="utf-8")
    assert "mtllib" not in obj_text
    geometry = parse_obj_text(obj_text, label="model.obj")
    assert geometry.triangle_count == 1
    assert geometry.vertex_count == 3
    assert geometry.primitives[0].normals[0] == pytest.approx((0.0, 0.0, 1.0), abs=1e-6)

    payload = ctx.result_json
    assert payload["warnings"] == [
        "源模型包含贴图/纹理引用；当前转换仅保留几何、法线与材质基色，"
        "贴图不会写入输出（GLB 贴图丢失）"
    ]
    summary = payload["summary"]
    assert summary["targetFormat"] == "obj"
    assert summary["texturesPresent"] is True
    assert summary["texturesPreserved"] is False
    assert summary["materialBaseColorPreserved"] is False
    assert summary["axisRotated"] is False


def test_convert_obj_to_obj_warns_material_base_color_loss(tmp_path: Path) -> None:
    files = {"inputs/scene.obj": _colored_obj(), "inputs/cube.mtl": _colored_mtl()}
    _, out, ctx, _ = _prepare(
        tmp_path, files, input_paths=["inputs/scene.obj"], tool={"targetFormat": "obj"}
    )
    _run(ctx)
    assert (out / "model.obj").is_file()
    geometry = parse_obj_text((out / "model.obj").read_text(encoding="utf-8"), label="model.obj")
    assert geometry.triangle_count == 1
    warnings = ctx.result_json["warnings"]
    assert any("材质基色未写入" in item for item in warnings)
    assert any("OBJ 的贴图不参与转换" in item for item in warnings)
    assert ctx.result_json["summary"]["materialBaseColorPreserved"] is False


@pytest.mark.parametrize(
    ("filename", "content", "source_format"),
    [
        ("model.stl", _stl_ascii(), "stl"),
        ("model.ply", _ply_ascii(), "ply"),
        ("model.fbx", _fbx_ascii(), "fbx"),
    ],
)
def test_convert_other_supported_formats_to_glb(
    tmp_path: Path, filename: str, content: str, source_format: str
) -> None:
    _, out, ctx, _ = _prepare(tmp_path, {f"inputs/{filename}": content})
    _run(ctx)
    assert (out / "model.glb").is_file()
    geometry = parse_glb_bytes((out / "model.glb").read_bytes(), label="model.glb")
    assert geometry.triangle_count > 0
    assert geometry.vertex_count > 0
    summary = ctx.result_json["summary"]
    assert summary["sourceFormat"] == source_format
    assert any("贴图" in item for item in ctx.result_json["warnings"])


def test_convert_directory_and_zip_inputs_resolve_obj_resources(tmp_path: Path) -> None:
    # 目录输入：OBJ 通过 mtllib 引用同目录 MTL（安全资源根 = 该目录）。
    _, out_dir, ctx_dir, _ = _prepare(
        tmp_path / "dir_case",
        {"inputs/scene/model.obj": _colored_obj(), "inputs/scene/cube.mtl": _colored_mtl()},
        input_paths=["inputs/scene"],
    )
    _run(ctx_dir)
    geometry = parse_glb_bytes((out_dir / "model.glb").read_bytes(), label="model.glb")
    assert geometry.primitives[0].material.base_color == pytest.approx(
        (0.25, 0.5, 0.75, 1.0), abs=1e-6
    )

    # ZIP 输入：由基座安全解包为目录后再转换。
    zip_root = tmp_path / "zip_case" / "data"
    zip_root.mkdir(parents=True, exist_ok=True)
    zip_path = zip_root / "inputs" / "scene.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("scene/model.obj", _colored_obj())
        archive.writestr("scene/cube.mtl", _colored_mtl())
    _, out_zip, ctx_zip, _ = _prepare(
        tmp_path / "zip_case",
        {"inputs/readme.txt": "placeholder"},
        input_paths=["inputs/scene.zip"],
    )
    _run(ctx_zip)
    geometry = parse_glb_bytes((out_zip / "model.glb").read_bytes(), label="model.glb")
    assert geometry.triangle_count == 1
    assert geometry.primitives[0].material.base_color == pytest.approx(
        (0.25, 0.5, 0.75, 1.0), abs=1e-6
    )


def test_convert_gltf_input_to_glb_preserves_material(tmp_path: Path) -> None:
    geometry = ModelGeometry(
        primitives=[
            Primitive(
                positions=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)],
                normals=[(0.0, 0.0, 1.0)] * 3,
                indices=[0, 1, 2],
                material=Material(base_color=(0.1, 0.2, 0.3, 1.0), name="tint"),
            )
        ]
    )
    _, out, ctx, _ = _prepare(tmp_path, {"inputs/model.gltf": write_gltf(geometry).decode("utf-8")})
    _run(ctx)
    converted = parse_glb_bytes((out / "model.glb").read_bytes(), label="model.glb")
    assert converted.triangle_count == 1
    assert converted.primitives[0].material.base_color == pytest.approx(
        (0.1, 0.2, 0.3, 1.0), abs=1e-6
    )
    assert ctx.result_json["summary"]["sourceFormat"] == "gltf"
    # glTF 输入不含纹理引用时不应产生贴图丢失告警。
    assert ctx.result_json["warnings"] == []


def test_convert_dataset_input_zip(tmp_path: Path) -> None:
    zip_path = tmp_path / "model.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("scene/model.obj", _colored_obj())
        archive.writestr("scene/cube.mtl", _colored_mtl())
    repo = InMemoryRepository()
    repo.add_dataset(1, category="model_3d", status="ready", raw_key="raw/model.zip")
    storage = FakeStorage({"raw/model.zip": zip_path})
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    output_rel = "outputs/model_convert/dataset_job"
    params = {
        "dataDir": str(data_dir),
        "outputDir": output_rel,
        "inputMode": "dataset",
        "sourceDatasetId": 1,
        "registerAsDataset": False,
    }
    ctx, _ = _make_ctx(tmp_path, params=params, repo=repo, storage=storage)
    _run(ctx)
    out = data_dir / output_rel
    geometry = parse_glb_bytes((out / "model.glb").read_bytes(), label="model.glb")
    assert geometry.primitives[0].material.base_color == pytest.approx(
        (0.25, 0.5, 0.75, 1.0), abs=1e-6
    )
    assert ctx.result_json["inputMode"] == "dataset"
    meta = json.loads((out / "task-meta.json").read_text(encoding="utf-8"))
    assert meta["inputs"][0]["source"] == "dataset"
    assert meta["inputs"][0]["datasetId"] == 1
    assert storage.download_requests == ["raw/model.zip"]


def test_convert_multiple_candidates_picks_priority_and_warns(tmp_path: Path) -> None:
    files = {
        "inputs/scene/model.obj": _obj_box(),
        "inputs/scene/other.fbx": _fbx_ascii(),
    }
    _, out, ctx, _ = _prepare(tmp_path, files, input_paths=["inputs/scene"])
    _run(ctx)
    assert (out / "model.glb").is_file()
    summary = ctx.result_json["summary"]
    assert summary["inputCandidateCount"] == 2
    assert summary["sourceFile"] == "model.obj"
    assert any("候选模型文件" in item for item in ctx.result_json["warnings"])


# ===========================================================================
# 3. 错误、清理与取消
# ===========================================================================


def test_convert_invalid_params_rejected_before_output(tmp_path: Path) -> None:
    files = {"inputs/scene.obj": _colored_obj()}
    cases = [
        ({"targetFormat": "stl"}, "targetFormat 仅支持"),
        ({"upAxis": "X"}, "upAxis 仅支持"),
        ({"scale": 0}, "scale"),
        ({"draco": True}, "draco=true 当前不可用"),
    ]
    for index, (tool, fragment) in enumerate(cases, start=1):
        _, out, ctx, _ = _prepare(tmp_path / f"case_{index}", files, tool=tool, job_id=index)
        with pytest.raises(HandlerError, match=fragment):
            _run(ctx)
        assert not out.exists() or not any(out.iterdir())


def test_convert_no_model_corrupt_model_and_multiple_inputs(tmp_path: Path) -> None:
    # 没有可识别模型。
    _, out, ctx, _ = _prepare(tmp_path / "empty", {"inputs/readme.txt": "hello"})
    with pytest.raises(HandlerError, match="未在输入中找到可转换的模型文件"):
        _run(ctx)
    assert not out.exists() or not any(out.iterdir())

    # 损坏模型：旧产物被清理，且不残留新产物。
    out_bad = tmp_path / "bad" / "data" / "outputs" / "model_convert" / "job_1"
    out_bad.mkdir(parents=True, exist_ok=True)
    (out_bad / "model.glb").write_bytes(b"stale")
    (out_bad / "task-meta.json").write_text("{}", encoding="utf-8")
    _, out, ctx, _ = _prepare(
        tmp_path / "bad", {"inputs/model.glb": b"this is not a valid glb file"}
    )
    with pytest.raises(HandlerError, match="模型转换失败"):
        _run(ctx)
    assert out == out_bad
    assert not any(out.iterdir())

    # 多输入：仅支持单输入。
    _, out, ctx, _ = _prepare(
        tmp_path / "multi",
        {"inputs/a.obj": _colored_obj(), "inputs/b.obj": _colored_obj()},
    )
    with pytest.raises(HandlerError, match="仅支持单个模型输入"):
        _run(ctx)
    assert not out.exists() or not any(out.iterdir())


def test_convert_cancel_before_start(tmp_path: Path) -> None:
    _, out, ctx, _ = _prepare(tmp_path, {"inputs/scene.obj": _colored_obj()}, cancel=True)
    with pytest.raises(TaskCanceledError):
        _run(ctx)
    assert not out.exists() or not any(out.iterdir())
