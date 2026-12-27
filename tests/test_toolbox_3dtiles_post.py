"""``toolbox_3dtiles_transform`` / ``toolbox_3dtiles_process`` 单元与集成测试。

覆盖：列主序矩阵数学与旋转/平移/缩放顺序、offset/absolute/重锚定语义、参数校验、
包复制与路径安全（外部 URI/穿越/符号链接）、根节点缺失补全；merge/upgrade 的 Python
基础实现；handler 端到端（含真实 Node 3d-tiles-tools merge/upgrade/pipeline 与自有
tiles_tools.mjs Draco/WebP 压缩，Node 不可用时跳过）、CLI 伪成功（退出码 0 + ERROR 日志）
识别、Node 不可用回退与错误不静默。
"""

from __future__ import annotations

import json
import math
import os
import shutil
import struct
import subprocess
import threading
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers.base import (
    CommandResult,
    GdalCommandError,
    GdalRunner,
    HandlerError,
    JobContext,
)
from gis_processor.handlers.model3d import (
    ecef_to_geodetic,
    enu_to_ecef_transform,
    inspect_tileset_package,
    validate_tileset_document,
)
from gis_processor.handlers.toolbox_3dtiles_core import (
    describe_root_bounds,
    merge_packages,
    parse_geometric_error,
    parse_transform_params,
    resolve_package_source,
    transform_tileset_payload,
    upgrade_package,
    upgrade_payload_to_1_1,
)
from gis_processor.handlers.toolbox_3dtiles_process import (
    Toolbox3DTilesProcessHandler,
    parse_process_params,
)
from gis_processor.handlers.toolbox_3dtiles_transform import Toolbox3DTilesTransformHandler
from gis_processor.handlers.toolbox_tiles_common import (
    compose_local_matrix,
    mat4_identity,
    mat4_multiply,
    mat4_rotation_x,
    mat4_rotation_y,
    mat4_rotation_z,
    mat4_scale,
    mat4_transform_point,
    mat4_translation,
    parse_matrix16,
)
from gis_processor.models import Job

REPO_ROOT = Path(__file__).resolve().parents[1]
NODE_MODULES = REPO_ROOT / "tools" / "toolbox-node" / "node_modules"
NODE_CLI = NODE_MODULES / "3d-tiles-tools" / "build" / "src" / "cli.mjs"

REGION_A = (
    math.radians(116.0),
    math.radians(39.0),
    math.radians(116.05),
    math.radians(39.05),
    0.0,
    100.0,
)
REGION_B = (
    math.radians(117.0),
    math.radians(40.0),
    math.radians(117.05),
    math.radians(40.05),
    10.0,
    80.0,
)


# ---------------------------------------------------------------------------
# 通用测试工具
# ---------------------------------------------------------------------------


def _find_node24() -> Path | None:
    """定位可用的 Node 24：环境变量 → 已知本地安装 → PATH。"""

    candidates: list[Path] = []
    for env_name in ("TOOLBOX_NODE_BIN", "GIS_TEST_NODE_BIN"):
        raw = os.environ.get(env_name, "").strip()
        if raw:
            candidates.append(Path(raw).expanduser())
    candidates.append(Path(r"D:\mise\installs\node\24.22.0\node.exe"))
    which = shutil.which("node")
    if which:
        candidates.append(Path(which))
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            completed = subprocess.run(
                [str(candidate), "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if completed.stdout.strip().startswith("v24."):
            return candidate
    return None


@pytest.fixture
def node24() -> Path:
    """真实 Node 24 + tools/toolbox-node/node_modules；不可用时跳过相关用例。"""

    node = _find_node24()
    if node is None:
        pytest.skip("未找到 Node 24（可设置 TOOLBOX_NODE_BIN）；跳过真实 Node 工具测试")
    if not NODE_CLI.is_file():
        pytest.skip("tools/toolbox-node/node_modules/3d-tiles-tools 未安装/不完整")
    if not (NODE_MODULES / "@gltf-transform" / "functions").is_dir():
        pytest.skip("node_modules 缺少 @gltf-transform/functions")
    return node


def _settings(tmp_path: Path, *, node_bin: Path | None = None, **overrides: Any) -> Any:
    extra: dict[str, Any] = {}
    if node_bin is not None:
        extra["toolbox_node_bin"] = node_bin
    extra.update(overrides)
    return make_settings(tmp_path, **extra)


def _no_node_settings(tmp_path: Path, **overrides: Any) -> Any:
    """模拟 Node 工具链不可用：Node 可执行文件与 node_modules 均指向不存在的路径。"""

    return _settings(
        tmp_path,
        node_bin=tmp_path / "missing-node.exe",
        toolbox_node_modules=tmp_path / "missing-node-modules",
        **overrides,
    )


def _make_ctx(
    settings: Any,
    *,
    job_type: str,
    params: dict[str, Any],
    job_id: int = 1,
) -> tuple[JobContext, list[int]]:
    repo = InMemoryRepository()
    storage = FakeStorage()
    event = threading.Event()
    job = Job(
        id=job_id,
        dataset_id=None,
        job_type=job_type,
        queue="heavy",
        params_json=dict(params),
        task_name="postprocess-test",
        output_dir=params.get("outputDir"),
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=None,
        settings=settings,
        repository=repo,
        storage=storage,
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress.append,
    )
    return ctx, progress


def _params(
    data_dir: Path,
    input_paths: list[str],
    output_rel: str = "outputs/postprocess/job_1",
    **tool: Any,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "dataDir": str(data_dir),
        "outputDir": output_rel,
        "inputMode": "workspace",
        "inputPaths": list(input_paths),
        "registerAsDataset": False,
    }
    params.update(tool)
    return params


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


def _tiny_glb(*, texture: bool = True) -> bytes:
    """最小 glTF 2.0 二进制（1 个三角形 + 可选内嵌 PNG 贴图），供真实压缩/升级测试。"""

    positions = struct.pack("<9f", 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    indices = struct.pack("<3H", 0, 1, 2) + b"\x00\x00"
    image = _tiny_png() if texture else b""
    parts = [positions, indices] + ([image] if image else [])
    offsets: list[int] = []
    cursor = 0
    for part in parts:
        offsets.append(cursor)
        cursor += len(part)
    binary = b"".join(parts)
    buffer_views: list[dict[str, Any]] = [
        {"buffer": 0, "byteOffset": offsets[0], "byteLength": len(positions), "target": 34962},
        {"buffer": 0, "byteOffset": offsets[1], "byteLength": 6, "target": 34963},
    ]
    gltf: dict[str, Any] = {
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
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(binary)}],
    }
    if image:
        buffer_views.append({"buffer": 0, "byteOffset": offsets[2], "byteLength": len(image)})
        gltf["images"] = [{"bufferView": 2, "mimeType": "image/png"}]
        gltf["samplers"] = [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}]
        gltf["textures"] = [{"source": 0, "sampler": 0}]
        gltf["materials"] = [
            {
                "pbrMetallicRoughness": {
                    "baseColorTexture": {"index": 0},
                    "metallicFactor": 0.0,
                    "roughnessFactor": 1.0,
                }
            }
        ]
        gltf["meshes"][0]["primitives"][0]["material"] = 0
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


def _glb_json(data: bytes) -> dict[str, Any]:
    assert data[:4] == b"glTF", "不是 GLB"
    length = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20 : 20 + length].decode("utf-8"))


def _tileset_payload(
    *,
    version: str = "1.0",
    content_key: str = "uri",
    region: tuple[float, ...] = REGION_A,
    geometric_error: float = 12.5,
    root_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    root: dict[str, Any] = {
        "boundingVolume": {"region": list(region)},
        "geometricError": geometric_error,
        "content": {content_key: "tiles/0.glb"},
    }
    if root_extra:
        root.update(root_extra)
    return {
        "asset": {"version": version},
        "geometricError": geometric_error,
        "root": root,
    }


def _write_pkg(
    root: Path,
    payload: dict[str, Any] | None = None,
    *,
    glb: bool | bytes = True,
    entry_name: str = "tileset.json",
    extra: dict[str, bytes] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "tiles").mkdir(parents=True, exist_ok=True)
    (root / entry_name).write_text(
        json.dumps(payload if payload is not None else _tileset_payload(), ensure_ascii=False),
        encoding="utf-8",
    )
    if glb is True:
        (root / "tiles" / "0.glb").write_bytes(_tiny_glb())
    elif isinstance(glb, bytes):
        (root / "tiles" / "0.glb").write_bytes(glb)
    for relative, data in (extra or {}).items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return root


def _run(handler: Any, ctx: JobContext) -> Any:
    return handler.run(ctx)


# ===========================================================================
# 1. 矩阵数学与变换参数
# ===========================================================================


def test_column_major_matrix_helpers_roundtrip() -> None:
    identity = mat4_identity()
    matrix = compose_local_matrix(
        offset=(1.5, -2.0, 3.0), heading=30.0, pitch=45.0, roll=60.0, scale=2.0
    )
    assert mat4_multiply(identity, matrix) == pytest.approx(matrix)
    assert mat4_multiply(matrix, identity) == pytest.approx(matrix)
    # 列主序：平移位于 12/13/14。
    assert matrix[12:15] == pytest.approx([1.5, -2.0, 3.0])
    assert matrix[3] == 0.0 and matrix[7] == 0.0 and matrix[11] == 0.0 and matrix[15] == 1.0
    assert parse_matrix16(matrix) == matrix
    # 旋转 + 平移整体作用与逐级相乘一致。
    rotation = mat4_multiply(
        mat4_rotation_z(30.0),
        mat4_multiply(mat4_rotation_x(45.0), mat4_multiply(mat4_rotation_y(60.0), mat4_scale(2.0))),
    )
    explicit = mat4_multiply(mat4_translation(1.5, -2.0, 3.0), rotation)
    assert matrix == pytest.approx(explicit)


def test_rotation_axis_conventions_right_handed() -> None:
    # heading 绕 +Z：+X（东）→ +Y（北）。
    heading = compose_local_matrix(
        offset=(0.0, 0.0, 0.0), heading=90.0, pitch=0.0, roll=0.0, scale=1.0
    )
    assert mat4_transform_point(heading, 1.0, 0.0, 0.0) == pytest.approx((0.0, 1.0, 0.0))
    # pitch 绕 +X：+Y（北）→ +Z（上）。
    pitch = compose_local_matrix(
        offset=(0.0, 0.0, 0.0), heading=0.0, pitch=90.0, roll=0.0, scale=1.0
    )
    assert mat4_transform_point(pitch, 0.0, 1.0, 0.0) == pytest.approx((0.0, 0.0, 1.0))
    # roll 绕 +Y：+Z（上）→ +X（东）。
    roll = compose_local_matrix(
        offset=(0.0, 0.0, 0.0), heading=0.0, pitch=0.0, roll=90.0, scale=1.0
    )
    assert mat4_transform_point(roll, 0.0, 0.0, 1.0) == pytest.approx((1.0, 0.0, 0.0))


def test_transform_order_roll_then_pitch_then_heading_then_translate() -> None:
    # 先缩放，再 roll(绕Y)、pitch(绕X)、heading(绕Z)，最后平移；平移不受旋转缩放影响。
    matrix = compose_local_matrix(
        offset=(10.0, 20.0, 30.0), heading=90.0, pitch=90.0, roll=0.0, scale=2.0
    )
    # (1,0,0) --scale2--> (2,0,0) --Rx90--> (2,0,0) --Rz90--> (0,2,0) --T--> (10,22,30)
    assert mat4_transform_point(matrix, 1.0, 0.0, 0.0) == pytest.approx((10.0, 22.0, 30.0))
    # (0,1,0) --scale2--> (0,2,0) --Rx90--> (0,0,2) --Rz90--> (0,0,2) --T--> (10,20,32)
    assert mat4_transform_point(matrix, 0.0, 1.0, 0.0) == pytest.approx((10.0, 20.0, 32.0))


def test_parse_transform_params_supports_snake_case_and_numeric_strings() -> None:
    params = parse_transform_params(
        {
            "mode": "ABSOLUTE",
            "lng": "116",
            "lat": 39.0,
            "alt": "50",
            "offset_x": "10",
            "offsetY": "1.5",
            "offsetZ": "",
            "heading": "90",
            "pitch": "0",
            "roll": 0,
            "scale": "2",
        }
    )
    assert params.mode == "absolute"
    assert (params.lng, params.lat, params.alt) == (116.0, 39.0, 50.0)
    assert params.offset == (10.0, 1.5, 0.0)
    assert (params.heading, params.pitch, params.roll, params.scale) == (90.0, 0.0, 0.0, 2.0)
    # 空白值按“未提供”处理：mode/scale 取默认，offsetZ 取 0。
    defaults = parse_transform_params({"mode": "  ", "scale": "", "lng": " ", "lat": None})
    assert defaults.mode == "offset" and defaults.scale == 1.0 and defaults.lng is None


def test_parse_transform_params_defaults() -> None:
    params = parse_transform_params({})
    assert params.mode == "offset"
    assert params.lng is None and params.lat is None and params.alt == 0.0
    assert params.offset == (0.0, 0.0, 0.0)
    assert (params.heading, params.pitch, params.roll, params.scale) == (0.0, 0.0, 0.0, 1.0)


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        ({"mode": "relative"}, "mode 仅支持"),
        ({"lng": 116.0}, "lng 与 lat"),
        ({"lat": 39.0}, "lng 与 lat"),
        ({"alt": 10.0}, "alt 只能与"),
        ({"lng": 181.0, "lat": 39.0}, "lng 超出"),
        ({"lng": 116.0, "lat": -91.0}, "lat 超出"),
        ({"offsetX": "abc"}, "offsetX 必须是有限数值"),
        ({"offsetX": True}, "offsetX 必须是有限数值"),
        ({"offsetY": float("nan")}, "offsetY 必须是有限数值"),
        ({"heading": float("inf")}, "heading 必须是有限数值"),
        ({"scale": 0}, "scale 必须大于 0"),
        ({"scale": -1.0}, "scale 必须大于 0"),
        ({"scale": "abc"}, "scale 必须是有限数值"),
    ],
)
def test_parse_transform_params_rejects_invalid(raw: dict[str, Any], fragment: str) -> None:
    with pytest.raises(HandlerError, match=fragment):
        parse_transform_params(raw)


def test_parse_matrix16_rejects_invalid() -> None:
    for bad in (None, "x", [1.0] * 15, [1.0] * 17, [True] * 16, [float("nan")] * 16):
        with pytest.raises(HandlerError):
            parse_matrix16(bad)
    with pytest.raises(HandlerError, match="NaN/Inf"):
        parse_matrix16([1.0] * 15 + [float("inf")])


def _offset_params(**overrides: Any) -> Any:
    raw: dict[str, Any] = {"mode": "offset", "offsetX": 5.0, "heading": 90.0, "scale": 2.0}
    raw.update(overrides)
    return parse_transform_params(raw)


def test_offset_mode_right_multiplies_existing_transform() -> None:
    existing = mat4_translation(100.0, 0.0, 0.0)
    from gis_processor.handlers.toolbox_3dtiles_core import compute_root_transform

    result = compute_root_transform(_offset_params(), existing)
    local = compose_local_matrix(
        offset=(5.0, 0.0, 0.0), heading=90.0, pitch=0.0, roll=0.0, scale=2.0
    )
    assert result == pytest.approx(mat4_multiply(existing, local))
    # 平移在父系相加：100 + 5；旋转缩放只作用于模型坐标。
    assert result[12:15] == pytest.approx([105.0, 0.0, 0.0])
    moved = mat4_transform_point(result, 1.0, 0.0, 0.0)
    assert moved == pytest.approx((105.0, 2.0, 0.0))

    # 已有旋转时：existing * M，M 的平移会经过已有旋转。
    existing_rot = mat4_multiply(mat4_translation(100.0, 0.0, 0.0), mat4_rotation_z(90.0))
    result_rot = compute_root_transform(_offset_params(), existing_rot)
    assert result_rot == pytest.approx(mat4_multiply(existing_rot, local))
    assert result_rot[12:15] == pytest.approx((100.0, 5.0, 0.0))

    # 缺失 root.transform 按单位阵：结果即 M。
    assert compute_root_transform(_offset_params(), None) == pytest.approx(local)


def test_absolute_mode_replaces_existing_and_uses_enu_anchor() -> None:
    from gis_processor.handlers.toolbox_3dtiles_core import compute_root_transform

    params = parse_transform_params(
        {"mode": "absolute", "lng": 116.0, "lat": 39.0, "alt": 50.0, "offsetZ": 5.0, "scale": 2.0}
    )
    existing = mat4_translation(999.0, 999.0, 999.0)
    result = compute_root_transform(params, existing)
    enu = enu_to_ecef_transform(116.0, 39.0, 50.0)
    local = compose_local_matrix(
        offset=(0.0, 0.0, 5.0), heading=0.0, pitch=0.0, roll=0.0, scale=2.0
    )
    expected = mat4_multiply(enu, local)
    assert result == pytest.approx(expected)
    # 结果不再保留旧平移（999）。
    assert not all(
        abs(a - b) < 1e-6 for a, b in zip(result[12:15], (999.0, 999.0, 999.0), strict=True)
    )

    # 无 lng/lat 时 base 为单位阵，忽略已有矩阵。
    no_anchor = parse_transform_params({"mode": "absolute", "offsetX": 1.0})
    assert compute_root_transform(no_anchor, existing) == pytest.approx(
        mat4_translation(1.0, 0.0, 0.0)
    )
    assert compute_root_transform(no_anchor, None) == pytest.approx(mat4_translation(1.0, 0.0, 0.0))


def test_offset_with_anchor_reanchors_translation_and_keeps_rotation() -> None:
    from gis_processor.handlers.toolbox_3dtiles_core import compute_root_transform

    params = parse_transform_params(
        {"mode": "offset", "lng": 116.0, "lat": 39.0, "alt": 20.0, "offsetX": 5.0, "heading": 90.0}
    )
    existing = mat4_multiply(
        mat4_translation(999.0, 999.0, 999.0),
        mat4_multiply(mat4_rotation_x(30.0), mat4_scale(2.0)),
    )
    result = compute_root_transform(params, existing)
    enu = enu_to_ecef_transform(116.0, 39.0, 20.0)
    stripped = list(existing)
    stripped[12] = stripped[13] = stripped[14] = 0.0
    local = compose_local_matrix(
        offset=(5.0, 0.0, 0.0), heading=90.0, pitch=0.0, roll=0.0, scale=1.0
    )
    expected = mat4_multiply(mat4_multiply(enu, stripped), local)
    assert result == pytest.approx(expected)
    # 平移列不再是旧值 999/999/999，而是 ENU 锚点叠加 E 的旋转缩放与 M 的平移。
    assert not all(
        abs(a - b) < 1e-6 for a, b in zip(result[12:15], (999.0, 999.0, 999.0), strict=True)
    )
    assert result[12:15] == pytest.approx(expected[12:15])
    # 根矩阵缺失时等价于 ENU * M。
    assert compute_root_transform(params, None) == pytest.approx(mat4_multiply(enu, local))


# ===========================================================================
# 2. tileset 改写、包围体与包处理纯逻辑
# ===========================================================================


def test_transform_tileset_payload_preserves_fields_and_sets_matrix() -> None:
    payload = _tileset_payload(
        content_key="uri",
        root_extra={
            "transform": mat4_translation(1.0, 2.0, 3.0),
            "children": [
                {
                    "boundingVolume": {"region": list(REGION_A)},
                    "geometricError": 2.0,
                    "content": {"uri": "tiles/1.glb"},
                }
            ],
        },
    )
    payload["asset"]["generator"] = "unit-test"
    payload["extras"] = {"custom": "keep-me"}
    params = parse_transform_params(
        {"mode": "offset", "offsetX": 10.0, "offsetY": 20.0, "offsetZ": 30.0}
    )
    result, warnings = transform_tileset_payload(payload, params)
    assert warnings == []
    assert result["asset"] == {"version": "1.0", "generator": "unit-test"}
    assert result["extras"] == {"custom": "keep-me"}
    assert result["root"]["transform"] == pytest.approx(
        mat4_multiply(mat4_translation(1.0, 2.0, 3.0), mat4_translation(10.0, 20.0, 30.0))
    )
    assert result["root"]["content"] == {"uri": "tiles/0.glb"}
    assert result["root"]["children"][0]["content"] == {"uri": "tiles/1.glb"}
    # 原 payload 不被修改。
    assert payload["root"]["transform"] == pytest.approx(mat4_translation(1.0, 2.0, 3.0))
    assert validate_tileset_document(result).tile_count == 2


def test_transform_tileset_payload_synthesizes_missing_root_and_asset() -> None:
    params = parse_transform_params(
        {"mode": "absolute", "lng": 116.0, "lat": 39.0, "alt": 10.0, "offsetX": 1.0}
    )
    result, warnings = transform_tileset_payload({"properties": {"a": 1}}, params)
    assert result["asset"] == {"version": "1.0"}
    assert result["properties"] == {"a": 1}
    root = result["root"]
    assert root["geometricError"] == 0.0
    region = root["boundingVolume"]["region"]
    assert region[0] == pytest.approx(math.radians(116.0 - 0.001))
    assert region[2] == pytest.approx(math.radians(116.0 + 0.001))
    assert region[3] == pytest.approx(math.radians(39.0 + 0.001))
    assert region[4] == pytest.approx(10.0 - 100.0)
    assert region[5] == pytest.approx(10.0 + 100.0)
    enu = enu_to_ecef_transform(116.0, 39.0, 10.0)
    local = compose_local_matrix(
        offset=(1.0, 0.0, 0.0), heading=0.0, pitch=0.0, roll=0.0, scale=1.0
    )
    assert root["transform"] == pytest.approx(mat4_multiply(enu, local))
    assert any("缺少 root" in item for item in warnings)
    assert any("asset" in item for item in warnings)
    assert validate_tileset_document(result).asset_version == "1.0"

    # 无定位参数时以 0,0,0 为锚点。
    fallback, fallback_warnings = transform_tileset_payload({}, parse_transform_params({}))
    assert fallback["root"]["boundingVolume"]["region"][4] == pytest.approx(-100.0)
    assert fallback["root"]["transform"] == pytest.approx(mat4_identity())
    assert any("缺少 root" in item for item in fallback_warnings)


def test_transform_rejects_external_or_escaping_content_uri() -> None:
    params = parse_transform_params({"mode": "offset"})
    for bad_uri in ("http://example.com/a.glb", "../outside.glb", "/abs/a.glb", "a/b?x=1"):
        payload = _tileset_payload()
        payload["root"]["content"] = {"uri": bad_uri}
        with pytest.raises(HandlerError):
            transform_tileset_payload(payload, params)

    payload = _tileset_payload()
    payload["root"] = ["not", "a", "mapping"]
    with pytest.raises(HandlerError, match="root 必须是对象"):
        transform_tileset_payload(payload, params)

    payload = _tileset_payload(root_extra={"transform": [1.0] * 15})
    with pytest.raises(HandlerError, match="transform"):
        transform_tileset_payload(payload, params)

    payload = _tileset_payload()
    payload["asset"] = "oops"
    with pytest.raises(HandlerError, match="asset 必须是对象"):
        transform_tileset_payload(payload, params)


def test_describe_root_bounds_region_box_sphere_and_transform() -> None:
    region_root = {
        "boundingVolume": {"region": list(REGION_A)},
        "transform": mat4_translation(9, 9, 9),
    }
    extent, warnings = describe_root_bounds(region_root)
    assert warnings == []
    assert extent is not None
    assert extent.bbox == pytest.approx((116.0, 39.0, 116.05, 39.05))
    assert (extent.min_height, extent.max_height) == pytest.approx((0.0, 100.0))

    # sphere：中心经 ENU→ECEF 锚定在 (116, 39, 0)，半径 100 m。
    sphere_root = {
        "boundingVolume": {"sphere": [0.0, 0.0, 0.0, 100.0]},
        "transform": enu_to_ecef_transform(116.0, 39.0, 0.0),
    }
    extent, warnings = describe_root_bounds(sphere_root)
    assert extent is not None
    assert all("等效球近似" in item for item in warnings), warnings
    west, south, east, north = extent.bbox
    assert west < 116.0 < east
    assert south < 39.0 < north
    assert east - 116.0 == pytest.approx(
        100.0 / (6378137.0 * math.cos(math.radians(39.0))) * 180.0 / math.pi, rel=0.05
    )
    assert (extent.min_height, extent.max_height) == pytest.approx((-100.0, 100.0), abs=1e-3)
    geodetic = ecef_to_geodetic(*enu_to_ecef_transform(116.0, 39.0, 0.0)[12:15])
    assert geodetic is not None
    assert geodetic[0] == pytest.approx(39.0, abs=1e-6)
    assert geodetic[1] == pytest.approx(116.0, abs=1e-6)

    # box：以 ENU 锚点为中心、各半轴 10 m，应用根矩阵后应覆盖锚点附近。
    box = [0.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 10.0]
    box_root = {
        "boundingVolume": {"box": box},
        "transform": enu_to_ecef_transform(116.0, 39.0, 50.0),
    }
    extent, warnings = describe_root_bounds(box_root)
    assert extent is not None
    assert all("8 个角点近似" in item for item in warnings), warnings
    assert extent.bbox[0] < 116.0 < extent.bbox[2]
    assert extent.bbox[1] < 39.0 < extent.bbox[3]
    assert extent.min_height == pytest.approx(40.0, abs=1e-3)
    assert extent.max_height == pytest.approx(60.0, abs=1e-3)

    extent, warnings = describe_root_bounds({"geometricError": 1.0})
    assert extent is None
    assert warnings


def test_parse_geometric_error_param() -> None:
    assert parse_geometric_error({}) is None
    assert parse_geometric_error({"geometricError": 12}) == 12.0
    assert parse_geometric_error({"geometricError": 0.5}) == 0.5
    assert parse_geometric_error({"geometric_error": "5"}) == 5.0
    assert parse_geometric_error({"geometricError": " "}) is None
    for bad in (0, -1, "abc", True, float("nan"), float("inf")):
        with pytest.raises(HandlerError, match="geometricError"):
            parse_geometric_error({"geometricError": bad})


def test_resolve_package_source_rejects_bad_inputs(tmp_path: Path) -> None:
    with pytest.raises(HandlerError, match="不存在"):
        resolve_package_source(tmp_path / "missing")
    other = tmp_path / "data.bin"
    other.write_bytes(b"not-json")
    with pytest.raises(HandlerError, match=r"仅支持 \.json"):
        resolve_package_source(other)
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(HandlerError, match=r"tileset\.json"):
        resolve_package_source(empty_dir)
    custom = tmp_path / "custom" / "scene.json"
    custom.parent.mkdir()
    custom.write_text("{}", encoding="utf-8")
    package_root, entry = resolve_package_source(custom)
    assert package_root == custom.parent.resolve()
    assert entry == custom.resolve()


# ---- merge / upgrade 纯实现 -------------------------------------------------


def test_merge_packages_fallback_inlines_roots_and_unions_region(tmp_path: Path) -> None:
    src = tmp_path / "src"
    pkg_a = _write_pkg(
        src / "a",
        _tileset_payload(region=REGION_A, geometric_error=20.0),
        extra={"tiles/extra.bin": b"extra"},
    )
    pkg_b = _write_pkg(
        src / "b",
        _tileset_payload(region=REGION_B, geometric_error=8.0),
        glb=_tiny_glb(texture=False),
    )
    out = tmp_path / "out"
    result = merge_packages([pkg_a, pkg_b], out, max_files=100, max_bytes=10 * 1024 * 1024)

    assert result.input_count == 2 and result.child_count == 2
    assert result.asset_version == "1.0"
    assert result.geometric_error == 20.0
    assert result.bbox == pytest.approx((116.0, 39.0, 117.05, 40.05), abs=1e-6)
    assert (result.min_height, result.max_height) == pytest.approx((0.0, 100.0))
    merged = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert merged["asset"] == {"version": "1.0"}
    assert merged["geometricError"] == 20.0
    root = merged["root"]
    assert root["refine"] == "ADD"
    assert root["geometricError"] == 20.0
    region = root["boundingVolume"]["region"]
    assert region[0] == pytest.approx(math.radians(116.0))
    assert region[1] == pytest.approx(math.radians(39.0))
    assert region[2] == pytest.approx(math.radians(117.05))
    assert region[3] == pytest.approx(math.radians(40.05))
    assert region[4] == pytest.approx(0.0) and region[5] == pytest.approx(100.0)
    children = root["children"]
    assert [item["content"]["uri"] for item in children] == [
        "input_000/tiles/0.glb",
        "input_001/tiles/0.glb",
    ]
    assert children[0]["geometricError"] == 20.0
    assert children[1]["geometricError"] == 8.0
    for relative in (
        "input_000/tileset.json",
        "input_000/tiles/0.glb",
        "input_000/tiles/extra.bin",
        "input_001/tileset.json",
        "input_001/tiles/0.glb",
    ):
        assert (out / relative).is_file(), relative
    assert validate_tileset_document(merged).tile_count == 3
    inspection = inspect_tileset_package(out)
    assert inspection.summary.bounding.bbox == pytest.approx((116.0, 39.0, 117.05, 40.05), abs=1e-4)
    # 输出文件总数：合并入口 + 各输入包全部文件（a: tileset+glb+extra=3；b: tileset+glb=2）。
    assert result.file_count == 6
    assert result.total_bytes == sum(
        path.stat().st_size for path in out.rglob("*") if path.is_file()
    )
    assert result.warnings == []


def test_merge_packages_fallback_uses_highest_version_and_override(tmp_path: Path) -> None:
    src = tmp_path / "src"
    pkg_a = _write_pkg(src / "a", _tileset_payload(version="1.0", region=REGION_A))
    payload_b = _tileset_payload(version="1.1", region=REGION_B)
    payload_b["extensionsUsed"] = ["EXT_mesh_features"]
    payload_b["extensionsRequired"] = ["EXT_mesh_features"]
    pkg_b = _write_pkg(src / "b", payload_b)
    out = tmp_path / "out"
    result = merge_packages([pkg_a, pkg_b], out, geometric_error=99.5)
    assert result.asset_version == "1.1"
    assert result.geometric_error == 99.5
    assert result.extensions_used == ["EXT_mesh_features"]
    assert result.extensions_required == ["EXT_mesh_features"]
    merged = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert merged["asset"] == {"version": "1.1"}
    assert merged["root"]["geometricError"] == 99.5
    assert merged["geometricError"] == 99.5
    assert merged["extensionsUsed"] == ["EXT_mesh_features"]


def test_merge_packages_fallback_requires_parsable_bounds_and_empty_output(tmp_path: Path) -> None:
    src = tmp_path / "src"
    pkg_a = _write_pkg(src / "a", _tileset_payload(region=REGION_A))
    bad_payload = _tileset_payload(region=REGION_B)
    bad_payload["root"].pop("boundingVolume")
    pkg_bad = _write_pkg(src / "bad", bad_payload)
    with pytest.raises(HandlerError, match="boundingVolume"):
        merge_packages([pkg_a, pkg_bad], tmp_path / "out_bad")

    non_empty = tmp_path / "out_nonempty"
    non_empty.mkdir()
    (non_empty / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(HandlerError, match="输出目录必须为空"):
        merge_packages([pkg_a], non_empty)

    # 路径穿越/外部 URI 在读取输入时被校验拒绝。
    evil = tmp_path / "src" / "evil"
    evil_payload = _tileset_payload(region=REGION_A)
    evil_payload["root"]["content"] = {"uri": "../escape.glb"}
    _write_pkg(evil, evil_payload)
    with pytest.raises(HandlerError):
        merge_packages([evil], tmp_path / "out_evil")


def test_copy_package_tree_excludes_limits_and_rejects_symlinks(tmp_path: Path) -> None:
    from gis_processor.handlers.toolbox_tiles_common import copy_package_tree

    src = _write_pkg(
        tmp_path / "src",
        _tileset_payload(),
        entry_name="scene.json",
        extra={"tiles/extra.bin": b"0123456789", "nested/deep.txt": b"deep"},
    )
    entry = src / "scene.json"
    out = tmp_path / "out"
    result = copy_package_tree(
        src,
        out,
        exclude=[entry],
        max_files=10,
        max_bytes=10_000,
        label="测试输出",
    )
    assert result.files == ("nested/deep.txt", "tiles/0.glb", "tiles/extra.bin")
    assert result.file_count == 3
    assert result.total_bytes == sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    assert not (out / "scene.json").exists()
    assert (out / "tiles" / "extra.bin").read_bytes() == b"0123456789"

    with pytest.raises(HandlerError, match="文件数超过上限 2"):
        copy_package_tree(src, tmp_path / "o_files", max_files=2, label="测试输出")
    with pytest.raises(HandlerError, match="总大小超过上限 10 字节"):
        copy_package_tree(src, tmp_path / "o_bytes", max_bytes=10, label="测试输出")

    # 输出目录位于源树内时不得递归复制自身。
    inner = tmp_path / "src" / "outputs"
    copied = copy_package_tree(src, inner, exclude=[entry], label="测试输出")
    assert copied.file_count == 3
    assert not (inner / "outputs").exists()
    assert sorted(p.name for p in inner.iterdir()) == ["nested", "tiles"]

    try:
        os.symlink(src / "tileset.json", src / "link.json")
    except (OSError, NotImplementedError):
        pytest.skip("当前环境无法创建符号链接，跳过符号链接拒绝用例")
    with pytest.raises(HandlerError, match="符号链接"):
        copy_package_tree(src, tmp_path / "o_link", label="测试输出")


def test_merge_packages_fallback_with_box_and_transform(tmp_path: Path) -> None:
    # 输入根为 ENU 定位矩阵 + box 包围体（模型转换算子常见输出形态）。
    anchor_a = (116.0, 39.0, 50.0)
    anchor_b = (117.0, 40.0, 20.0)
    box = [0.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 10.0]
    pkg_a = _write_pkg(
        tmp_path / "src" / "a",
        {
            "asset": {"version": "1.1"},
            "geometricError": 16.0,
            "root": {
                "boundingVolume": {"box": box},
                "geometricError": 16.0,
                "transform": enu_to_ecef_transform(*anchor_a),
                "content": {"uri": "tiles/0.glb"},
            },
        },
    )
    pkg_b = _write_pkg(
        tmp_path / "src" / "b",
        {
            "asset": {"version": "1.1"},
            "geometricError": 4.0,
            "root": {
                "boundingVolume": {"box": box},
                "geometricError": 4.0,
                "transform": enu_to_ecef_transform(*anchor_b),
                "content": {"uri": "tiles/0.glb"},
            },
        },
    )
    out = tmp_path / "out"
    result = merge_packages([pkg_a, pkg_b], out)
    assert result.asset_version == "1.1"
    assert result.geometric_error == 16.0
    assert result.bbox is not None
    west, south, east, north = result.bbox
    # 两个锚点 (116,39) 与 (117,40) 各 ±约 10 m。
    assert west < 116.0 and east > 117.0
    assert south < 39.0 and north > 40.0
    assert (west, south) == pytest.approx((116.0, 39.0), abs=0.001)
    assert (east, north) == pytest.approx((117.0, 40.0), abs=0.001)
    assert result.min_height == pytest.approx(10.0, abs=0.01)
    assert result.max_height == pytest.approx(60.0, abs=0.01)
    merged = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    children = merged["root"]["children"]
    # 子节点保留各自定位矩阵；合并根无 transform（region 为 WGS84 弧度）。
    assert children[0]["transform"] == pytest.approx(enu_to_ecef_transform(*anchor_a))
    assert children[1]["transform"] == pytest.approx(enu_to_ecef_transform(*anchor_b))
    assert "transform" not in merged["root"]
    region = merged["root"]["boundingVolume"]["region"]
    assert region[0] == pytest.approx(math.radians(west))
    assert region[4] == pytest.approx(10.0, abs=0.01)
    assert region[5] == pytest.approx(60.0, abs=0.01)
    validate_tileset_document(merged)


def test_upgrade_payload_to_1_1_rewrites_legacy_fields() -> None:
    payload = {
        "asset": {"version": "1.0", "generator": "legacy-tool"},
        "geometricError": 16.0,
        "extensionsUsed": ["3DTILES_content_gltf", "CESIUM_rtc", "3DTILES_implicit_tiling"],
        "extensionsRequired": ["3DTILES_content_gltf"],
        "root": {
            "boundingVolume": {"region": list(REGION_A)},
            "geometricError": 16.0,
            "content": {"url": "tiles/0.b3dm"},
            "children": [
                {
                    "boundingVolume": {"region": list(REGION_A)},
                    "geometricError": 4.0,
                    "content": {"url": "tiles/1.b3dm"},
                },
                {
                    "boundingVolume": {"region": list(REGION_A)},
                    "geometricError": 4.0,
                    "content": {"uri": "tiles/2.glb"},
                },
            ],
        },
    }
    upgraded, warnings, stats = upgrade_payload_to_1_1(payload)
    assert upgraded["asset"] == {"version": "1.1", "generator": "legacy-tool"}
    assert upgraded["geometricError"] == 16.0
    root = upgraded["root"]
    assert root["content"] == {"uri": "tiles/0.b3dm"}
    assert root["children"][0]["content"] == {"uri": "tiles/1.b3dm"}
    assert root["children"][1]["content"] == {"uri": "tiles/2.glb"}
    assert "url" not in root["content"]
    assert upgraded["extensionsUsed"] == ["CESIUM_rtc"]
    assert "extensionsRequired" not in upgraded
    assert stats["urlRenamed"] == 2 and stats["urlRemoved"] == 0
    assert stats["legacyContent"] == 2
    assert stats["previousVersion"] == "1.0"
    assert sorted(stats["removedExtensions"]) == ["3DTILES_content_gltf", "3DTILES_implicit_tiling"]
    assert any("旧版 b3dm" in item for item in warnings)
    assert any("3d-tiles-tools upgrade" in item for item in warnings)
    # 原 payload 不被就地修改。
    assert payload["root"]["content"] == {"url": "tiles/0.b3dm"}
    assert payload["asset"]["version"] == "1.0"
    assert validate_tileset_document(upgraded).tile_count == 3


def test_upgrade_payload_to_1_1_edge_cases() -> None:
    # url 与 uri 同时存在：保留 uri，按不一致记 warning。
    payload = _tileset_payload(version="1.0")
    payload["root"]["content"] = {"url": "tiles/a.glb", "uri": "tiles/b.glb"}
    upgraded, warnings, stats = upgrade_payload_to_1_1(payload)
    assert upgraded["root"]["content"] == {"uri": "tiles/b.glb"}
    assert stats["urlRemoved"] == 1 and stats["urlRenamed"] == 0
    assert any("不一致" in item for item in warnings)

    # 外部 tileset 引用：保留相对引用并提示嵌套 tileset 不升级。
    payload = _tileset_payload(version="1.0")
    payload["root"] = {
        "boundingVolume": {"region": list(REGION_A)},
        "geometricError": 8.0,
        "content": {"uri": "subtrees/tileset.json"},
    }
    upgraded, warnings, stats = upgrade_payload_to_1_1(payload)
    assert upgraded["root"]["content"] == {"uri": "subtrees/tileset.json"}
    assert stats["externalTilesets"] == 1
    assert any("外部 tileset" in item for item in warnings)

    # geometricError 覆盖同时更新根与顶层字段；缺失 asset 时补 1.1。
    upgraded, warnings, stats = upgrade_payload_to_1_1(
        {
            "geometricError": 3.0,
            "root": {"boundingVolume": {"region": list(REGION_A)}, "geometricError": 3.0},
        },
        geometric_error=7.5,
    )
    assert upgraded["asset"] == {"version": "1.1"}
    assert upgraded["geometricError"] == 7.5
    assert upgraded["root"]["geometricError"] == 7.5
    assert stats["previousVersion"] is None

    with pytest.raises(HandlerError, match="缺少 root"):
        upgrade_payload_to_1_1({"asset": {"version": "1.0"}})


def test_upgrade_package_fallback_copies_resources(tmp_path: Path) -> None:
    payload = _tileset_payload(version="1.0", content_key="url")
    payload["extensionsUsed"] = ["3DTILES_content_gltf"]
    pkg = _write_pkg(
        tmp_path / "pkg",
        payload,
        glb=b"legacy-b3dm-placeholder",
        extra={"tiles/readme.txt": b"hello"},
    )
    out = tmp_path / "out"
    result = upgrade_package(pkg, out)
    assert result.previous_version == "1.0"
    assert result.asset_version == "1.1"
    assert result.url_renamed == 1
    assert result.legacy_content_count == 0
    assert result.bbox == pytest.approx((116.0, 39.0, 116.05, 39.05))
    upgraded = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert upgraded["asset"]["version"] == "1.1"
    assert upgraded["root"]["content"] == {"uri": "tiles/0.glb"}
    assert "extensionsUsed" not in upgraded
    assert (out / "tiles" / "0.glb").read_bytes() == b"legacy-b3dm-placeholder"
    assert (out / "tiles" / "readme.txt").read_bytes() == b"hello"
    assert result.file_count == 3
    assert result.total_bytes == sum(p.stat().st_size for p in out.rglob("*") if p.is_file())

    non_empty = tmp_path / "nonempty"
    non_empty.mkdir()
    (non_empty / "x").write_text("x", encoding="utf-8")
    with pytest.raises(HandlerError, match="输出目录必须为空"):
        upgrade_package(pkg, non_empty)

    custom = _write_pkg(tmp_path / "custom", payload, entry_name="scene.json")
    out_custom = tmp_path / "out_custom"
    result = upgrade_package(custom / "scene.json", out_custom)
    assert result.asset_version == "1.1"
    assert (out_custom / "tileset.json").is_file()
    assert not (out_custom / "scene.json").exists()


# ===========================================================================
# 3. handler：transform 端到端
# ===========================================================================


def test_transform_handler_offset_end_to_end(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    pkg = _write_pkg(
        data_dir / "inputs" / "pkg",
        _tileset_payload(
            content_key="uri",
            root_extra={"extras": {"note": "keep"}},
        ),
        extra={"tiles/extra.bin": b"resource"},
    )
    source_bytes = (pkg / "tiles" / "0.glb").read_bytes()
    params = _params(
        data_dir,
        ["inputs/pkg"],
        mode="offset",
        offsetX=10.0,
        offsetY=20.0,
        offsetZ=30.0,
        heading=90.0,
        pitch=0.0,
        roll=0.0,
        scale=2.0,
    )
    ctx, progress = _make_ctx(
        _settings(tmp_path), job_type="toolbox_3dtiles_transform", params=params
    )
    _run(Toolbox3DTilesTransformHandler(), ctx)

    out = data_dir / "outputs" / "postprocess" / "job_1"
    result = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    expected_matrix = compose_local_matrix(
        offset=(10.0, 20.0, 30.0), heading=90.0, pitch=0.0, roll=0.0, scale=2.0
    )
    assert result["root"]["transform"] == pytest.approx(expected_matrix)
    assert result["asset"] == {"version": "1.0"}
    assert result["root"]["extras"] == {"note": "keep"}
    assert result["root"]["content"] == {"uri": "tiles/0.glb"}
    assert (out / "tiles" / "0.glb").read_bytes() == source_bytes
    assert (out / "tiles" / "extra.bin").read_bytes() == b"resource"
    assert (out / "task-meta.json").is_file()

    payload = ctx.result_json
    assert payload["success"] is True
    assert payload["toolType"] == "toolbox_3dtiles_transform"
    assert payload["srid"] == 4326
    assert payload["bbox"] == pytest.approx([116.0, 39.0, 116.05, 39.05])
    summary = payload["summary"]
    assert summary["mode"] == "offset"
    assert summary["matrix"] == pytest.approx(expected_matrix)
    assert summary["anchor"] is None and summary["anchorApplied"] is False
    assert summary["offset"] == {"x": 10.0, "y": 20.0, "z": 30.0}
    assert summary["rotationDegrees"] == {"heading": 90.0, "pitch": 0.0, "roll": 0.0}
    assert summary["scale"] == 2.0
    assert summary["assetVersion"] == "1.0"
    assert summary["tileCount"] == 1
    # summary.output 统计 handler 产出（tileset + glb + extra = 3）；finalize 之后
    # result_json.files 额外包含 task-meta.json，共 4 个。
    assert summary["output"]["fileCount"] == 3
    # result_json.files 不含 task-meta.json（由基座单独写出并登记在 taskMeta 字段）。
    assert {item["path"] for item in payload["files"]} >= {
        "tileset.json",
        "tiles/0.glb",
        "tiles/extra.bin",
    }
    assert payload["taskMeta"] == "task-meta.json"
    meta = json.loads((out / "task-meta.json").read_text(encoding="utf-8"))
    assert meta["coordinateSystem"] == {"srid": 4326, "bboxSrid": 4326}
    assert meta["parameters"]["mode"] == "offset"
    assert meta["warnings"] == []
    assert progress == sorted(progress)
    assert max(progress) <= 100


def test_transform_handler_absolute_zip_with_custom_entry(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    zip_path = data_dir / "inputs" / "bundle.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    payload = _tileset_payload(content_key="uri", root_extra={"extras": {"from": "zip"}})
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("bundle/tileset.json", json.dumps(payload))
        archive.writestr("bundle/tiles/0.glb", _tiny_glb())
        archive.writestr("bundle/tiles/extra.bin", b"zipped-resource")

    params = _params(
        data_dir,
        ["inputs/bundle.zip"],
        mode="absolute",
        lng=116.0,
        lat=39.0,
        alt=50.0,
        offsetZ=5.0,
        scale=1.0,
    )
    ctx, _ = _make_ctx(_settings(tmp_path), job_type="toolbox_3dtiles_transform", params=params)
    _run(Toolbox3DTilesTransformHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    result = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    enu = enu_to_ecef_transform(116.0, 39.0, 50.0)
    local = compose_local_matrix(
        offset=(0.0, 0.0, 5.0), heading=0.0, pitch=0.0, roll=0.0, scale=1.0
    )
    assert result["root"]["transform"] == pytest.approx(mat4_multiply(enu, local))
    assert result["root"]["extras"] == {"from": "zip"}
    assert result["root"]["content"] == {"uri": "tiles/0.glb"}
    assert (out / "tiles" / "0.glb").is_file()
    assert (out / "tiles" / "extra.bin").read_bytes() == b"zipped-resource"
    assert not (out / "scene.json").exists()
    summary = ctx.result_json["summary"]
    assert summary["sourceEntryFile"] == "tileset.json"
    assert summary["anchor"] == {"lng": 116.0, "lat": 39.0, "alt": 50.0}
    assert summary["anchorApplied"] is True and summary["reanchored"] is False
    assert summary["mode"] == "absolute"
    assert ctx.result_json["bbox"] == pytest.approx([116.0, 39.0, 116.05, 39.05])


def test_transform_handler_json_entry_with_sphere_bbox(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    inputs = data_dir / "inputs"
    (inputs / "tiles").mkdir(parents=True, exist_ok=True)
    payload = {
        "asset": {"version": "1.0"},
        "geometricError": 12.0,
        "root": {
            "boundingVolume": {"sphere": [0.0, 0.0, 0.0, 100.0]},
            "geometricError": 12.0,
            "content": {"uri": "tiles/0.glb"},
        },
    }
    (inputs / "scene.json").write_text(json.dumps(payload), encoding="utf-8")
    (inputs / "tiles" / "0.glb").write_bytes(_tiny_glb())
    (inputs / "unrelated.txt").write_text("workspace sibling", encoding="utf-8")

    params = _params(
        data_dir,
        ["inputs/scene.json"],
        mode="offset",
        lng=116.0,
        lat=39.0,
        alt=0.0,
        offsetX=100.0,
    )
    ctx, _ = _make_ctx(_settings(tmp_path), job_type="toolbox_3dtiles_transform", params=params)
    _run(Toolbox3DTilesTransformHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    result = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    # offset + 锚点：平移列被重新锚定，再右乘 M（M 仅平移 100 m 东）。
    enu = enu_to_ecef_transform(116.0, 39.0, 0.0)
    expected = mat4_multiply(enu, mat4_translation(100.0, 0.0, 0.0))
    assert result["root"]["transform"] == pytest.approx(expected)
    bbox = ctx.result_json["bbox"]
    assert bbox[0] < 116.0 < bbox[2] and bbox[1] < 39.0 < bbox[3]
    # 球心移到锚点东侧 100 m，bbox 东边界应明显大于西边界；中心经度 ≈ 116.001。
    assert (bbox[0] + bbox[2]) / 2.0 == pytest.approx(
        116.0 + 100.0 / (111319.49 * math.cos(math.radians(39.0))), abs=0.002
    )
    assert (out / "tiles" / "0.glb").is_file()
    assert (out / "unrelated.txt").is_file()
    assert not (out / "scene.json").exists()
    assert ctx.result_json["summary"]["tileCount"] == 1


def test_transform_handler_synthesizes_missing_root_with_anchor(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    pkg = data_dir / "inputs" / "sparse"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "tileset.json").write_text(
        json.dumps({"asset": {"version": "1.0"}, "extras": {"k": "v"}}), encoding="utf-8"
    )
    params = _params(
        data_dir,
        ["inputs/sparse"],
        mode="absolute",
        lng=116.5,
        lat=39.5,
        alt=10.0,
        offsetX=2.0,
    )
    ctx, _ = _make_ctx(_settings(tmp_path), job_type="toolbox_3dtiles_transform", params=params)
    _run(Toolbox3DTilesTransformHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    result = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert result["extras"] == {"k": "v"}
    assert result["root"]["transform"] == pytest.approx(
        mat4_multiply(enu_to_ecef_transform(116.5, 39.5, 10.0), mat4_translation(2.0, 0.0, 0.0))
    )
    assert ctx.result_json["bbox"] == pytest.approx([116.499, 39.499, 116.501, 39.501], abs=1e-6)
    warnings = ctx.result_json["warnings"]
    assert any("缺少 root" in item for item in warnings)
    assert ctx.result_json["summary"]["tileCount"] == 1


def test_transform_handler_rejects_multiple_inputs_and_unsafe_content(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "a")
    _write_pkg(data_dir / "inputs" / "b")
    ctx, _ = _make_ctx(
        _settings(tmp_path),
        job_type="toolbox_3dtiles_transform",
        params=_params(data_dir, ["inputs/a", "inputs/b"]),
    )
    with pytest.raises(HandlerError, match="仅支持单个"):
        _run(Toolbox3DTilesTransformHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    assert not (out / "tileset.json").exists()

    evil_payload = _tileset_payload()
    evil_payload["root"]["content"] = {"uri": "../escape.glb"}
    _write_pkg(data_dir / "inputs" / "evil", evil_payload)
    ctx2, _ = _make_ctx(
        _settings(tmp_path),
        job_type="toolbox_3dtiles_transform",
        params=_params(data_dir, ["inputs/evil"], output_rel="outputs/postprocess/job_2"),
        job_id=2,
    )
    with pytest.raises(HandlerError):
        _run(Toolbox3DTilesTransformHandler(), ctx2)
    out2 = data_dir / "outputs" / "postprocess" / "job_2"
    assert not (out2 / "tileset.json").exists()
    assert not (out2 / "tiles").exists()


# ===========================================================================
# 4. handler：process 参数与回退
# ===========================================================================


def test_parse_process_params_defaults_and_validation() -> None:
    params = parse_process_params({"action": "merge"})
    assert params.action == "merge"
    assert params.draco is True and params.texture_format == "webp"
    assert params.geometric_error is None
    # action 缺省为 compress（接口契约）；兼容 snake_case、字符串布尔与 0/1。
    assert parse_process_params({}).action == "compress"
    assert parse_process_params({"action": " "}).action == "compress"
    alias = parse_process_params(
        {
            "action": "COMPRESS",
            "draco": "false",
            "texture_format": "original",
            "geometric_error": "3.5",
        }
    )
    assert alias.action == "compress" and alias.draco is False
    assert alias.texture_format == "original" and alias.geometric_error == 3.5
    assert parse_process_params({"draco": 1}).draco is True
    assert parse_process_params({"action": "compress", "draco": "off"}).draco is False
    assert (
        parse_process_params({"action": "upgrade_1_1", "geometricError": 3}).texture_format
        == "webp"
    )
    for raw, fragment in [
        ({"action": "split"}, "action 仅支持"),
        ({"action": 1}, "action 仅支持"),
        ({"action": "merge", "draco": "maybe"}, "draco 必须是布尔值"),
        ({"action": "merge", "draco": 2}, "draco 必须是布尔值"),
        ({"action": "compress", "textureFormat": "png"}, "textureFormat 仅支持"),
        ({"action": "compress", "textureFormat": 1}, "textureFormat 仅支持"),
        ({"action": "merge", "geometricError": 0}, "geometricError"),
        ({"action": "merge", "geometricError": "abc"}, "geometricError"),
    ]:
        with pytest.raises(HandlerError, match=fragment):
            parse_process_params(raw)


def test_process_merge_fallback_when_node_unavailable(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "a", _tileset_payload(region=REGION_A, geometric_error=20.0))
    _write_pkg(data_dir / "inputs" / "b", _tileset_payload(region=REGION_B, geometric_error=8.0))
    settings = _no_node_settings(tmp_path)
    ctx, progress = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_process",
        params=_params(data_dir, ["inputs/a", "inputs/b"], action="merge", geometricError=99.5),
    )
    _run(Toolbox3DTilesProcessHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    merged = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert merged["asset"] == {"version": "1.0"}
    assert merged["root"]["refine"] == "ADD"
    assert merged["root"]["geometricError"] == 99.5
    assert merged["geometricError"] == 99.5
    children = merged["root"]["children"]
    assert [item["content"]["uri"] for item in children] == [
        "input_000/tiles/0.glb",
        "input_001/tiles/0.glb",
    ]
    assert (out / "input_000" / "tiles" / "0.glb").is_file()
    assert (out / "input_001" / "tileset.json").is_file()

    payload = ctx.result_json
    assert payload["srid"] == 4326
    assert payload["bbox"] == pytest.approx([116.0, 39.0, 117.05, 40.05], abs=1e-6)
    summary = payload["summary"]
    assert summary["action"] == "merge"
    assert summary["tool"] == "python-fallback"
    assert summary["inputCount"] == 2
    assert summary["assetVersion"] == "1.0"
    assert summary["geometricError"] == 99.5
    assert summary["tileCount"] == 3
    assert summary["childCount"] == 2
    assert summary["fallback"].startswith("merge_packages")
    warnings = payload["warnings"]
    assert any("Python 基础合并实现" in item for item in warnings)
    assert max(progress) <= 100


def test_process_upgrade_fallback_when_node_unavailable(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    payload = _tileset_payload(version="1.0", content_key="url")
    payload["root"]["content"] = {"url": "tiles/0.b3dm"}
    payload["extensionsUsed"] = ["3DTILES_content_gltf"]
    _write_pkg(data_dir / "inputs" / "legacy", payload, glb=b"placeholder-b3dm")
    settings = _no_node_settings(tmp_path)
    ctx, _ = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_process",
        params=_params(data_dir, ["inputs/legacy"], action="upgrade_1_1"),
    )
    _run(Toolbox3DTilesProcessHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    upgraded = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert upgraded["asset"]["version"] == "1.1"
    assert upgraded["root"]["content"] == {"uri": "tiles/0.b3dm"}
    assert "extensionsUsed" not in upgraded
    assert (out / "tiles" / "0.glb").read_bytes() == b"placeholder-b3dm"
    summary = ctx.result_json["summary"]
    assert summary["action"] == "upgrade_1_1"
    assert summary["tool"] == "python-fallback"
    assert summary["previousAssetVersion"] == "1.0"
    assert summary["assetVersion"] == "1.1"
    warnings = ctx.result_json["warnings"]
    assert any("Python 基础 1.1 升级实现" in item for item in warnings)
    assert any("旧版 b3dm" in item for item in warnings)
    assert ctx.result_json["bbox"] == pytest.approx([116.0, 39.0, 116.05, 39.05])


def test_process_upgrade_rejects_multiple_inputs(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "a")
    _write_pkg(data_dir / "inputs" / "b")
    ctx, _ = _make_ctx(
        _no_node_settings(tmp_path),
        job_type="toolbox_3dtiles_process",
        params=_params(data_dir, ["inputs/a", "inputs/b"], action="upgrade_1_1"),
    )
    with pytest.raises(HandlerError, match="仅支持单个"):
        _run(Toolbox3DTilesProcessHandler(), ctx)


def test_process_compress_parameter_and_multi_input_errors(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "a")
    _write_pkg(data_dir / "inputs" / "b")
    handler = Toolbox3DTilesProcessHandler()
    cases = [
        (["inputs/a"], {"action": "compress", "textureFormat": "ktx2"}, "ktx2"),
        (
            ["inputs/a"],
            {"action": "compress", "textureFormat": "original", "draco": False},
            "至少一项压缩",
        ),
        (["inputs/a", "inputs/b"], {"action": "compress", "textureFormat": "webp"}, "仅支持单个"),
    ]
    for index, (paths, tool, fragment) in enumerate(cases):
        ctx, _ = _make_ctx(
            _no_node_settings(tmp_path),
            job_type="toolbox_3dtiles_process",
            params=_params(
                data_dir, paths, output_rel=f"outputs/postprocess/job_{index + 1}", **tool
            ),
            job_id=index + 1,
        )
        with pytest.raises(HandlerError, match=fragment):
            _run(handler, ctx)
        out = data_dir / "outputs" / "postprocess" / f"job_{index + 1}"
        assert not (out / "tileset.json").exists()


def test_process_compress_requires_node_toolchain(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "a")
    ctx, _ = _make_ctx(
        _no_node_settings(tmp_path),
        job_type="toolbox_3dtiles_process",
        params=_params(data_dir, ["inputs/a"], action="compress", textureFormat="webp"),
    )
    with pytest.raises(HandlerError, match="需要 Node 24 工具链"):
        _run(Toolbox3DTilesProcessHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    assert not (out / "tileset.json").exists()


def test_process_node_failure_not_silent_and_no_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gis_processor.handlers.toolbox_3dtiles_process as process_module

    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "a")
    _write_pkg(data_dir / "inputs" / "b")

    # 非零退出：GdalCommandError → 中文错误，且不回退 Python 实现。
    def _raise_nonzero(*args: Any, **kwargs: Any) -> Any:
        raise GdalCommandError(tool="node:cli", returncode=2, stderr="simulated crash")

    monkeypatch.setattr(process_module, "run_toolbox_node_entry", _raise_nonzero)
    ctx, _ = _make_ctx(
        _settings(tmp_path),
        job_type="toolbox_3dtiles_process",
        params=_params(data_dir, ["inputs/a", "inputs/b"], action="merge"),
    )
    with pytest.raises(HandlerError, match="3d-tiles-tools merge 执行失败"):
        _run(Toolbox3DTilesProcessHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    assert not (out / "tileset.json").exists()

    # 退出码 0 但日志 ERROR：必须识别为失败（3d-tiles-tools 0.5.4 的伪成功）。
    def _fake_error_log(*args: Any, **kwargs: Any) -> CommandResult:
        return CommandResult(
            tool="node:cli",
            args=(),
            returncode=0,
            stdout="",
            stderr="[12:00:00.000] ERROR (CLI): simulated failure\n",
            duration_seconds=0.01,
        )

    monkeypatch.setattr(process_module, "run_toolbox_node_entry", _fake_error_log)
    ctx2, _ = _make_ctx(
        _settings(tmp_path),
        job_type="toolbox_3dtiles_process",
        params=_params(
            data_dir,
            ["inputs/a", "inputs/b"],
            output_rel="outputs/postprocess/job_2",
            action="merge",
        ),
        job_id=2,
    )
    with pytest.raises(HandlerError, match="CLI 输出错误日志"):
        _run(Toolbox3DTilesProcessHandler(), ctx2)
    out2 = data_dir / "outputs" / "postprocess" / "job_2"
    assert not (out2 / "tileset.json").exists()

    # 退出码 0 且无错误日志但没有输出：仍视为失败。
    def _fake_no_output(*args: Any, **kwargs: Any) -> CommandResult:
        return CommandResult(
            tool="node:cli", args=(), returncode=0, stdout="", stderr="", duration_seconds=0.01
        )

    monkeypatch.setattr(process_module, "run_toolbox_node_entry", _fake_no_output)
    ctx3, _ = _make_ctx(
        _settings(tmp_path),
        job_type="toolbox_3dtiles_process",
        params=_params(
            data_dir,
            ["inputs/a", "inputs/b"],
            output_rel="outputs/postprocess/job_3",
            action="merge",
        ),
        job_id=3,
    )
    with pytest.raises(HandlerError, match=r"未生成 tileset\.json"):
        _run(Toolbox3DTilesProcessHandler(), ctx3)


# ===========================================================================
# 5. handler：真实 Node 工具（merge / upgrade / compress）
# ===========================================================================


def test_process_merge_node_e2e(tmp_path: Path, node24: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(
        data_dir / "inputs" / "alpha",
        _tileset_payload(region=REGION_A, geometric_error=20.0, content_key="url"),
    )
    _write_pkg(
        data_dir / "inputs" / "beta",
        _tileset_payload(region=REGION_B, geometric_error=8.0, content_key="uri"),
    )
    settings = _settings(tmp_path, node_bin=node24)
    ctx, progress = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_process",
        params=_params(
            data_dir,
            ["inputs/alpha", "inputs/beta"],
            action="merge",
            geometricError=99.5,
        ),
    )
    _run(Toolbox3DTilesProcessHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    merged = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert merged["asset"]["version"] == "1.1"
    assert merged["root"]["refine"] == "ADD"
    assert merged["root"]["geometricError"] == 99.5
    assert merged["geometricError"] == 99.5
    children = merged["root"]["children"]
    assert len(children) == 2
    assert [item["content"]["uri"] for item in children] == [
        "input_000/tileset.json",
        "input_001/tileset.json",
    ]
    for relative in (
        "input_000/tileset.json",
        "input_000/tiles/0.glb",
        "input_001/tileset.json",
        "input_001/tiles/0.glb",
    ):
        assert (out / relative).is_file(), relative
    # 输出根包围体被换算回 WGS84 bbox，覆盖两个输入区域。
    payload = ctx.result_json
    assert payload["srid"] == 4326
    bbox = payload["bbox"]
    assert bbox[0] == pytest.approx(116.0, abs=0.1)
    assert bbox[1] == pytest.approx(39.0, abs=0.1)
    assert bbox[2] == pytest.approx(117.05, abs=0.1)
    assert bbox[3] == pytest.approx(40.05, abs=0.1)
    summary = payload["summary"]
    assert summary["action"] == "merge"
    assert summary["tool"] == "3d-tiles-tools merge"
    assert summary["inputCount"] == 2
    assert summary["assetVersion"] == "1.1"
    assert summary["geometricError"] == 99.5
    assert summary["childCount"] == 2
    assert summary["tileCount"] == 3
    assert summary["output"]["fileCount"] >= 5
    assert not any("Python 基础合并实现" in item for item in payload["warnings"])
    assert max(progress) <= 100


def test_process_upgrade_node_e2e(tmp_path: Path, node24: Path) -> None:
    data_dir = tmp_path / "data"
    payload = _tileset_payload(version="1.0", content_key="url", geometric_error=15.0)
    payload["extensionsUsed"] = ["3DTILES_content_gltf"]
    _write_pkg(data_dir / "inputs" / "legacy", payload)
    settings = _settings(tmp_path, node_bin=node24)
    ctx, progress = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_process",
        params=_params(data_dir, ["inputs/legacy"], action="upgrade_1_1", geometricError=7.5),
    )
    _run(Toolbox3DTilesProcessHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    upgraded = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert upgraded["asset"]["version"] == "1.1"
    assert upgraded["root"]["content"] == {"uri": "tiles/0.glb"}
    assert "extensionsUsed" not in upgraded
    assert upgraded["root"]["geometricError"] == 7.5
    assert (out / "tiles" / "0.glb").read_bytes()[:4] == b"glTF"
    payload_result = ctx.result_json
    summary = payload_result["summary"]
    assert summary["action"] == "upgrade_1_1"
    assert summary["tool"] == "3d-tiles-tools upgrade --targetVersion 1.1"
    assert summary["previousAssetVersion"] == "1.0"
    assert summary["assetVersion"] == "1.1"
    assert summary["geometricError"] == 7.5
    assert payload_result["bbox"] == pytest.approx([116.0, 39.0, 116.05, 39.05])
    assert not any("Python 基础 1.1 升级实现" in item for item in payload_result["warnings"])
    assert max(progress) <= 100


def test_process_upgrade_bad_glb_node_reports_error(tmp_path: Path, node24: Path) -> None:
    """真实 Node：损坏 GLB 导致 CLI 日志 ERROR（退出码 0）时必须报错且不产出成功结果。"""

    data_dir = tmp_path / "data"
    payload = _tileset_payload(version="1.0", content_key="url")
    _write_pkg(
        data_dir / "inputs" / "broken",
        payload,
        glb=b"glTF" + b"\x00" * 40,
    )
    settings = _settings(tmp_path, node_bin=node24)
    ctx, _ = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_process",
        params=_params(data_dir, ["inputs/broken"], action="upgrade_1_1"),
    )
    with pytest.raises(HandlerError) as excinfo:
        _run(Toolbox3DTilesProcessHandler(), ctx)
    message = str(excinfo.value)
    assert "3d-tiles-tools upgrade_1_1 执行失败" in message
    assert "glb" in message.lower()
    assert ctx.result_json == {}


def test_process_compress_webp_node_e2e(tmp_path: Path, node24: Path) -> None:
    data_dir = tmp_path / "data"
    input_glb = _tiny_glb(texture=True)
    _write_pkg(
        data_dir / "inputs" / "textured",
        _tileset_payload(version="1.0", content_key="url"),
        glb=input_glb,
    )
    settings = _settings(tmp_path, node_bin=node24)
    handler = Toolbox3DTilesProcessHandler()
    ctx, progress = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_process",
        params=_params(
            data_dir,
            ["inputs/textured"],
            action="compress",
            draco=True,
            textureFormat="webp",
        ),
    )
    _run(handler, ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    tileset = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    # webp 路径不改写 tileset（保留 1.0 url 与原扩展结构）。
    assert tileset["asset"]["version"] == "1.0"
    assert tileset["root"]["content"] == {"url": "tiles/0.glb"}
    compressed = (out / "tiles" / "0.glb").read_bytes()
    assert compressed[:4] == b"glTF"
    assert compressed != input_glb
    gltf = _glb_json(compressed)
    extensions = gltf.get("extensionsUsed", [])
    assert "EXT_texture_webp" in extensions
    assert "KHR_draco_mesh_compression" in extensions
    assert b"WEBP" in compressed
    summary = ctx.result_json["summary"]
    assert summary["action"] == "compress"
    assert summary["draco"] is True and summary["textureFormat"] == "webp"
    assert summary["tool"].startswith("tiles_tools.mjs compress")
    assert summary["textureConversion"] == "webp（EXT_texture_webp）"
    assert summary["preUpgraded"] is False
    compression = summary["compression"]
    assert compression["glbCount"] == 1 and compression["glbCompressed"] == 1
    assert compression["glbBytesBefore"] == len(input_glb)
    assert compression["glbBytesAfter"] == len(compressed)
    assert compression["otherContentFiles"] == 0
    assert ctx.result_json["bbox"] == pytest.approx([116.0, 39.0, 116.05, 39.05])
    assert ctx.result_json["warnings"] == []
    assert max(progress) <= 100

    # draco=false：只做 WebP 纹理转换，不写 Draco 扩展。
    ctx2, _ = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_process",
        params=_params(
            data_dir,
            ["inputs/textured"],
            output_rel="outputs/postprocess/job_2",
            action="compress",
            draco=False,
            textureFormat="webp",
        ),
        job_id=2,
    )
    _run(handler, ctx2)
    out2 = data_dir / "outputs" / "postprocess" / "job_2"
    gltf2 = _glb_json((out2 / "tiles" / "0.glb").read_bytes())
    assert "EXT_texture_webp" in gltf2.get("extensionsUsed", [])
    assert "KHR_draco_mesh_compression" not in gltf2.get("extensionsUsed", [])
    assert ctx2.result_json["summary"]["draco"] is False


def test_process_compress_webp_without_glb_content_errors(tmp_path: Path, node24: Path) -> None:
    data_dir = tmp_path / "data"
    payload = _tileset_payload(version="1.0", content_key="url")
    _write_pkg(data_dir / "inputs" / "b3dm_only", payload, glb=b"\x00" * 32)
    (data_dir / "inputs" / "b3dm_only" / "tiles" / "0.glb").rename(
        data_dir / "inputs" / "b3dm_only" / "tiles" / "0.b3dm"
    )
    payload["root"]["content"] = {"url": "tiles/0.b3dm"}
    (data_dir / "inputs" / "b3dm_only" / "tileset.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )
    settings = _settings(tmp_path, node_bin=node24)
    ctx, _ = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_process",
        params=_params(data_dir, ["inputs/b3dm_only"], action="compress", textureFormat="webp"),
    )
    with pytest.raises(HandlerError, match="未发现可压缩的 GLB 瓦片内容"):
        _run(Toolbox3DTilesProcessHandler(), ctx)


def test_process_compress_original_draco_node_e2e(tmp_path: Path, node24: Path) -> None:
    data_dir = tmp_path / "data"
    input_glb = _tiny_glb(texture=False)
    _write_pkg(
        data_dir / "inputs" / "mesh",
        _tileset_payload(version="1.0", content_key="url"),
        glb=input_glb,
    )
    settings = _settings(tmp_path, node_bin=node24)
    ctx, progress = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_process",
        params=_params(
            data_dir,
            ["inputs/mesh"],
            action="compress",
            draco=True,
            textureFormat="original",
        ),
    )
    _run(Toolbox3DTilesProcessHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    tileset = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    # pipeline 需要 1.1/uri：已前置升级，输出为 1.1。
    assert tileset["asset"]["version"] == "1.1"
    assert tileset["root"]["content"] == {"uri": "tiles/0.glb"}
    compressed = (out / "tiles" / "0.glb").read_bytes()
    assert compressed[:4] == b"glTF"
    gltf = _glb_json(compressed)
    assert "KHR_draco_mesh_compression" in gltf.get("extensionsUsed", [])
    assert "EXT_texture_webp" not in gltf.get("extensionsUsed", [])
    summary = ctx.result_json["summary"]
    assert summary["action"] == "compress"
    assert summary["draco"] is True and summary["textureFormat"] == "original"
    assert summary["preUpgraded"] is True
    assert "pipeline" in summary["tool"]
    assert summary["assetVersion"] == "1.1"
    assert any("已先升级到 1.1" in item for item in ctx.result_json["warnings"])
    assert ctx.result_json["bbox"] == pytest.approx([116.0, 39.0, 116.05, 39.05])
    assert max(progress) <= 100


def test_process_compress_node_custom_entry_name(tmp_path: Path, node24: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(
        data_dir / "inputs" / "custom",
        _tileset_payload(version="1.1", content_key="uri"),
        glb=_tiny_glb(texture=True),
        entry_name="scene.json",
    )
    settings = _settings(tmp_path, node_bin=node24)
    ctx, _ = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_process",
        params=_params(
            data_dir, ["inputs/custom/scene.json"], action="compress", textureFormat="webp"
        ),
    )
    _run(Toolbox3DTilesProcessHandler(), ctx)
    out = data_dir / "outputs" / "postprocess" / "job_1"
    assert (out / "tileset.json").is_file()
    assert not (out / "scene.json").exists()
    assert "EXT_texture_webp" in _glb_json((out / "tiles" / "0.glb").read_bytes()).get(
        "extensionsUsed", []
    )
