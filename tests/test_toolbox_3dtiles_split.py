"""``toolbox_3dtiles_merge`` / ``toolbox_3dtiles_compress`` 单元与集成测试。

覆盖：

- merge 参数默认 ``geometricError=16.0`` / 覆盖值 / 非法值；Python 回退与真实
  Node 合并；单输入可执行；仅支持 workspace（拒绝 dataset）；bbox/result_json/
  task-meta。
- compress 参数默认值与非法组合（ktx2、draco=false + original）；Node 缺失报错；
  真实 Node 的 WebP（Draco 可选）/original pipeline；``upgradeTo11=true`` 先升级到
  scratch 再压缩（Node 升级与 Python 兜底两条路径）、只 finalize 一次；旧 b3dm
  内容经升级后可被 WebP 路径处理；dataset 单输入；输出文件上限。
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

import gis_processor.handlers.toolbox_3dtiles_compress as compress_module
import gis_processor.handlers.toolbox_3dtiles_process as process_module
from gis_processor.handlers.base import (
    CommandResult,
    GdalRunner,
    HandlerError,
    JobContext,
)
from gis_processor.handlers.toolbox_3dtiles_compress import (
    Toolbox3DTilesCompressHandler,
    parse_compress_params,
)
from gis_processor.handlers.toolbox_3dtiles_merge import (
    DEFAULT_GEOMETRIC_ERROR,
    Toolbox3DTilesMergeHandler,
    parse_merge_params,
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
    """模拟 Node 工具链不可用：Node 可执行文件与 node_modules 均指向不存在路径。"""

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
    repo: InMemoryRepository | None = None,
    storage: FakeStorage | None = None,
) -> tuple[JobContext, list[int]]:
    repository = repo if repo is not None else InMemoryRepository()
    fake_storage = storage if storage is not None else FakeStorage()
    event = threading.Event()
    job = Job(
        id=job_id,
        dataset_id=None,
        job_type=job_type,
        queue="heavy",
        params_json=dict(params),
        task_name="split-test",
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=None,
        settings=settings,
        repository=repository,
        storage=fake_storage,
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress.append,
    )
    return ctx, progress


def _params(
    data_dir: Path,
    input_paths: list[str],
    *,
    output_rel: str = "outputs/split/job_1",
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


def _tiny_glb(*, texture: bool = True) -> bytes:
    """最小 glTF 2.0 二进制（1 个三角形 + 可选内嵌 PNG 贴图）。"""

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


def _b3dm_from_glb(glb: bytes) -> bytes:
    """把 GLB 包进最小 b3dm（feature table JSON 4 字节，使 GLB 8 字节对齐）。"""

    feature = b"{}  "
    total = 28 + len(feature) + len(glb)
    return struct.pack("<4s6I", b"b3dm", 1, total, len(feature), 0, 0, 0) + feature + glb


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
) -> dict[str, Any]:
    return {
        "asset": {"version": version},
        "geometricError": geometric_error,
        "root": {
            "boundingVolume": {"region": list(region)},
            "geometricError": geometric_error,
            "content": {content_key: "tiles/0.glb"},
        },
    }


def _legacy_b3dm_payload() -> dict[str, Any]:
    payload = _tileset_payload(version="1.0", content_key="url")
    payload["root"]["content"] = {"url": "tiles/0.b3dm"}
    return payload


def _write_pkg(
    root: Path,
    payload: dict[str, Any] | None = None,
    *,
    glb: bool | bytes = True,
    entry_name: str = "tileset.json",
    content_name: str = "0.glb",
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "tiles").mkdir(parents=True, exist_ok=True)
    (root / entry_name).write_text(
        json.dumps(payload if payload is not None else _tileset_payload(), ensure_ascii=False),
        encoding="utf-8",
    )
    data: bytes | None
    if glb is True:
        data = _tiny_glb()
    elif isinstance(glb, bytes):
        data = glb
    else:
        data = None
    if data is not None:
        (root / "tiles" / content_name).write_bytes(data)
    return root


def _zip_pkg(zip_path: Path, *, prefix: str = "pkg/", content_name: str = "0.glb") -> None:
    """把默认 1.0/url 包（tiles/0.glb）打成 ZIP，用于 dataset 输入测试。"""

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{prefix}tileset.json", json.dumps(_tileset_payload()))
        archive.writestr(f"{prefix}tiles/{content_name}", _tiny_glb())


def _fake_run_toolbox_node(
    captured: list[tuple[str, list[str]]] | None = None,
    *,
    stats: dict[str, Any] | None = None,
):
    """模拟 tiles_tools.mjs compress：检查入参、把输入目录复制为输出并返回统计。"""

    payload = {
        "glbCount": 1,
        "glbCompressed": 1,
        "glbBytesBefore": 100,
        "glbBytesAfter": 90,
        "otherContentFiles": 0,
        "filesCopied": 2,
    }
    if stats:
        payload.update(stats)

    def _fake(
        ctx: JobContext,
        script_name: str,
        args: list[str] | tuple[str, ...],
        **kwargs: Any,
    ) -> CommandResult:
        assert script_name == "tiles_tools.mjs"
        if captured is not None:
            captured.append((script_name, [str(item) for item in args]))
        input_dir = Path(args[args.index("--input") + 1])
        output_dir = Path(args[args.index("--output") + 1])
        shutil.copytree(input_dir, output_dir, dirs_exist_ok=True)
        return CommandResult(
            tool="node:tiles_tools.mjs",
            args=tuple(str(item) for item in args),
            returncode=0,
            stdout="TILES_TOOLS_RESULT " + json.dumps(payload) + "\n",
            stderr="",
            duration_seconds=0.01,
        )

    return _fake


def _counting_finalize(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """包装新 compress 模块的 finalize_toolbox_job，记录调用次数与关键字参数。"""

    calls: list[dict[str, Any]] = []
    original = compress_module.finalize_toolbox_job

    def _wrapper(*args: Any, **kwargs: Any) -> Any:
        calls.append(dict(kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(compress_module, "finalize_toolbox_job", _wrapper)
    return calls


# ===========================================================================
# 1. 参数解析
# ===========================================================================


def test_parse_merge_params_defaults_aliases_and_validation() -> None:
    assert DEFAULT_GEOMETRIC_ERROR == 16.0
    assert parse_merge_params({}).geometric_error == 16.0
    assert parse_merge_params({"geometricError": " "}).geometric_error == 16.0
    assert parse_merge_params({"geometricError": None}).geometric_error == 16.0
    assert parse_merge_params({"geometricError": "3.5"}).geometric_error == 3.5
    assert parse_merge_params({"geometric_error": 8}).geometric_error == 8.0

    for raw in (
        {"geometricError": 0},
        {"geometricError": -1},
        {"geometricError": "abc"},
        {"geometricError": True},
        {"geometricError": float("inf")},
    ):
        with pytest.raises(HandlerError, match="geometricError"):
            parse_merge_params(raw)


def test_parse_compress_params_defaults_aliases_and_validation() -> None:
    defaults = parse_compress_params({})
    assert defaults.draco is True
    assert defaults.texture_format == "webp"
    assert defaults.upgrade_to11 is False

    alias = parse_compress_params(
        {"draco": "false", "texture_format": "webp", "upgrade_to11": "true"}
    )
    assert alias.draco is False
    assert alias.texture_format == "webp"
    assert alias.upgrade_to11 is True
    assert parse_compress_params({"textureFormat": "WEBP", "upgradeTo11": 1}).upgrade_to11 is True
    assert parse_compress_params({"textureFormat": "original"}).texture_format == "original"

    cases = [
        ({"textureFormat": "ktx2"}, "ktx2"),
        ({"textureFormat": "original", "draco": False}, "没有任何可执行压缩"),
        ({"textureFormat": "original", "draco": "false"}, "没有任何可执行压缩"),
        ({"textureFormat": "png"}, "textureFormat 仅支持"),
        ({"textureFormat": 1}, "textureFormat 仅支持"),
        ({"draco": "maybe"}, "draco 必须是布尔值"),
        ({"upgradeTo11": "maybe"}, "upgradeTo11 必须是布尔值"),
    ]
    for raw, fragment in cases:
        with pytest.raises(HandlerError, match=fragment):
            parse_compress_params(raw)


# ===========================================================================
# 2. merge
# ===========================================================================


def test_merge_handler_python_fallback_uses_default_geometric_error(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "a", _tileset_payload(region=REGION_A, geometric_error=20.0))
    _write_pkg(data_dir / "inputs" / "b", _tileset_payload(region=REGION_B, geometric_error=8.0))
    settings = _no_node_settings(tmp_path)
    ctx, progress = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_merge",
        params=_params(data_dir, ["inputs/a", "inputs/b"]),
    )
    Toolbox3DTilesMergeHandler().run(ctx)

    out = data_dir / "outputs" / "split" / "job_1"
    merged = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert merged["asset"] == {"version": "1.0"}
    assert merged["root"]["refine"] == "ADD"
    assert merged["root"]["geometricError"] == 16.0
    assert merged["geometricError"] == 16.0
    children = merged["root"]["children"]
    assert [item["content"]["uri"] for item in children] == [
        "input_000/tiles/0.glb",
        "input_001/tiles/0.glb",
    ]
    assert (out / "input_000" / "tiles" / "0.glb").is_file()
    assert (out / "input_001" / "tileset.json").is_file()

    payload = ctx.result_json
    assert payload["toolType"] == "toolbox_3dtiles_merge"
    assert payload["srid"] == 4326
    assert payload["bbox"] == pytest.approx([116.0, 39.0, 117.05, 40.05], abs=1e-6)
    assert "tileset.json" in {item["path"] for item in payload["files"]}
    summary = payload["summary"]
    assert summary["action"] == "merge"
    assert summary["tool"] == "python-fallback"
    assert summary["inputCount"] == 2
    assert summary["geometricError"] == 16.0
    assert summary["geometricErrorOverride"] == 16.0
    assert summary["childCount"] == 2
    assert summary["tileCount"] == 3
    assert summary["fallback"].startswith("merge_packages")
    assert any("Python 基础合并实现" in item for item in payload["warnings"])
    assert max(progress) <= 100 and progress[-1] == 99

    meta = json.loads((out / "task-meta.json").read_text(encoding="utf-8"))
    for key, value in payload.items():
        assert meta[key] == value
    assert meta["parameters"] == {}


def test_merge_handler_single_input_and_geometric_error_override(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "only", _tileset_payload(region=REGION_A))
    ctx, _ = _make_ctx(
        _no_node_settings(tmp_path),
        job_type="toolbox_3dtiles_merge",
        params=_params(data_dir, ["inputs/only"], geometricError=7.5),
    )
    Toolbox3DTilesMergeHandler().run(ctx)
    out = data_dir / "outputs" / "split" / "job_1"
    merged = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert len(merged["root"]["children"]) == 1
    assert merged["root"]["geometricError"] == 7.5
    summary = ctx.result_json["summary"]
    assert summary["inputCount"] == 1
    assert summary["geometricError"] == 7.5
    assert summary["geometricErrorOverride"] == 7.5


def test_merge_handler_node_e2e(tmp_path: Path, node24: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(
        data_dir / "inputs" / "alpha",
        _tileset_payload(region=REGION_A, geometric_error=20.0, content_key="url"),
    )
    _write_pkg(
        data_dir / "inputs" / "beta",
        _tileset_payload(region=REGION_B, geometric_error=8.0, content_key="uri"),
    )
    ctx, _ = _make_ctx(
        _settings(tmp_path, node_bin=node24),
        job_type="toolbox_3dtiles_merge",
        params=_params(data_dir, ["inputs/alpha", "inputs/beta"]),
    )
    Toolbox3DTilesMergeHandler().run(ctx)
    out = data_dir / "outputs" / "split" / "job_1"
    merged = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert merged["asset"]["version"] == "1.1"
    assert merged["root"]["refine"] == "ADD"
    assert merged["root"]["geometricError"] == 16.0
    assert merged["geometricError"] == 16.0
    assert len(merged["root"]["children"]) == 2
    assert [item["content"]["uri"] for item in merged["root"]["children"]] == [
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
    payload = ctx.result_json
    assert payload["bbox"][0] == pytest.approx(116.0, abs=0.1)
    assert payload["bbox"][1] == pytest.approx(39.0, abs=0.1)
    assert payload["bbox"][2] == pytest.approx(117.05, abs=0.1)
    assert payload["bbox"][3] == pytest.approx(40.05, abs=0.1)
    summary = payload["summary"]
    assert summary["tool"] == "3d-tiles-tools merge"
    assert summary["geometricError"] == 16.0
    assert summary["assetVersion"] == "1.1"
    assert not any("Python 基础合并实现" in item for item in payload["warnings"])


def test_merge_handler_rejects_dataset_mode_and_invalid_params(tmp_path: Path) -> None:
    # dataset 输入：merge 仅支持 workspace（基座先物化输入，再被本算子拒绝）。
    repo = InMemoryRepository()
    zip_path = tmp_path / "pkg.zip"
    _zip_pkg(zip_path)
    repo.add_dataset(1, category="model_3d", status="ready", raw_key="raw/model.zip")
    storage = FakeStorage({"raw/model.zip": zip_path})
    data_dir = tmp_path / "dataset_case" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    params = {
        "dataDir": str(data_dir),
        "outputDir": "outputs/split/job_1",
        "inputMode": "dataset",
        "sourceDatasetId": 1,
        "registerAsDataset": False,
    }
    ctx, _ = _make_ctx(
        _no_node_settings(tmp_path / "dataset_case"),
        job_type="toolbox_3dtiles_merge",
        params=params,
        repo=repo,
        storage=storage,
    )
    with pytest.raises(HandlerError, match="仅支持 workspace"):
        Toolbox3DTilesMergeHandler().run(ctx)
    out = data_dir / "outputs" / "split" / "job_1"
    assert not (out / "tileset.json").exists()

    # 非法 geometricError：在任何合并动作前拒绝。
    bad_data_dir = tmp_path / "bad" / "data"
    _write_pkg(bad_data_dir / "inputs" / "a", _tileset_payload())
    ctx2, _ = _make_ctx(
        _no_node_settings(tmp_path / "bad"),
        job_type="toolbox_3dtiles_merge",
        params=_params(bad_data_dir, ["inputs/a"], geometricError=0),
    )
    with pytest.raises(HandlerError, match="geometricError"):
        Toolbox3DTilesMergeHandler().run(ctx2)
    assert not (bad_data_dir / "outputs" / "split" / "job_1" / "tileset.json").exists()


# ===========================================================================
# 3. compress：参数与失败路径
# ===========================================================================


def test_compress_handler_rejects_bad_params_and_multi_inputs(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "a")
    _write_pkg(data_dir / "inputs" / "b")
    handler = Toolbox3DTilesCompressHandler()
    cases = [
        (["inputs/a"], {"textureFormat": "ktx2"}, "ktx2"),
        (
            ["inputs/a"],
            {"textureFormat": "original", "draco": False},
            "没有任何可执行压缩",
        ),
        (["inputs/a", "inputs/b"], {}, "仅支持单个 3D Tiles 输入包"),
    ]
    for index, (paths, tool, fragment) in enumerate(cases, start=1):
        output_rel = f"outputs/split/job_{index}"
        ctx, _ = _make_ctx(
            _no_node_settings(tmp_path),
            job_type="toolbox_3dtiles_compress",
            params=_params(data_dir, paths, output_rel=output_rel, **tool),
            job_id=index,
        )
        with pytest.raises(HandlerError, match=fragment):
            handler.run(ctx)
        assert not (data_dir / output_rel / "tileset.json").exists()


def test_compress_handler_requires_node_toolchain(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "a")
    ctx, _ = _make_ctx(
        _no_node_settings(tmp_path),
        job_type="toolbox_3dtiles_compress",
        params=_params(data_dir, ["inputs/a"], textureFormat="webp"),
    )
    with pytest.raises(HandlerError, match="需要 Node 24 工具链"):
        Toolbox3DTilesCompressHandler().run(ctx)
    assert not (data_dir / "outputs" / "split" / "job_1" / "tileset.json").exists()


# ===========================================================================
# 4. compress：真实 Node 路径
# ===========================================================================


def test_compress_webp_draco_false_node_e2e(tmp_path: Path, node24: Path) -> None:
    data_dir = tmp_path / "data"
    input_glb = _tiny_glb(texture=True)
    _write_pkg(data_dir / "inputs" / "textured", glb=input_glb)
    ctx, progress = _make_ctx(
        _settings(tmp_path, node_bin=node24),
        job_type="toolbox_3dtiles_compress",
        params=_params(data_dir, ["inputs/textured"], draco=False, textureFormat="webp"),
    )
    Toolbox3DTilesCompressHandler().run(ctx)
    out = data_dir / "outputs" / "split" / "job_1"
    compressed = (out / "tiles" / "0.glb").read_bytes()
    gltf = _glb_json(compressed)
    assert "EXT_texture_webp" in gltf.get("extensionsUsed", [])
    assert "KHR_draco_mesh_compression" not in gltf.get("extensionsUsed", [])
    assert b"WEBP" in compressed
    summary = ctx.result_json["summary"]
    assert summary["action"] == "compress"
    assert summary["draco"] is False
    assert summary["textureFormat"] == "webp"
    assert summary["upgradeTo11"] is False
    assert summary["preUpgraded"] is False
    assert summary["tool"].startswith("tiles_tools.mjs compress")
    assert summary["textureConversion"] == "webp（EXT_texture_webp）"
    assert ctx.result_json["bbox"] == pytest.approx([116.0, 39.0, 116.05, 39.05])
    assert max(progress) <= 100 and progress[-1] == 99


def test_compress_original_pipeline_node_e2e(tmp_path: Path, node24: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(
        data_dir / "inputs" / "mesh",
        _tileset_payload(version="1.0", content_key="url"),
        glb=_tiny_glb(texture=False),
    )
    ctx, _ = _make_ctx(
        _settings(tmp_path, node_bin=node24),
        job_type="toolbox_3dtiles_compress",
        params=_params(data_dir, ["inputs/mesh"], textureFormat="original", draco=True),
    )
    Toolbox3DTilesCompressHandler().run(ctx)
    out = data_dir / "outputs" / "split" / "job_1"
    tileset = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert tileset["asset"]["version"] == "1.1"
    assert tileset["root"]["content"] == {"uri": "tiles/0.glb"}
    gltf = _glb_json((out / "tiles" / "0.glb").read_bytes())
    assert "KHR_draco_mesh_compression" in gltf.get("extensionsUsed", [])
    assert "EXT_texture_webp" not in gltf.get("extensionsUsed", [])
    summary = ctx.result_json["summary"]
    assert summary["textureFormat"] == "original"
    assert summary["draco"] is True
    assert summary["upgradeTo11"] is False
    assert summary["preUpgraded"] is True
    assert summary["autoPreUpgraded"] is True
    assert summary["upgradeTool"].startswith("3d-tiles-tools upgrade")
    assert "pipeline" in summary["tool"]
    assert any("已先升级到 1.1" in item for item in ctx.result_json["warnings"])


def test_compress_upgrade_to11_node_e2e_webp(
    tmp_path: Path, node24: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(
        data_dir / "inputs" / "legacy",
        _legacy_b3dm_payload(),
        glb=_b3dm_from_glb(_tiny_glb(texture=True)),
        content_name="0.b3dm",
    )
    ctx, progress = _make_ctx(
        _settings(tmp_path, node_bin=node24),
        job_type="toolbox_3dtiles_compress",
        params=_params(
            data_dir,
            ["inputs/legacy"],
            draco=True,
            textureFormat="webp",
            upgradeTo11=True,
        ),
    )
    finalize_calls = _counting_finalize(monkeypatch)
    Toolbox3DTilesCompressHandler().run(ctx)
    out = data_dir / "outputs" / "split" / "job_1"
    tileset = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert tileset["asset"]["version"] == "1.1"
    content_uri = tileset["root"]["content"]["uri"]
    assert content_uri == "tiles/0.glb"
    compressed = (out / content_uri).read_bytes()
    gltf = _glb_json(compressed)
    assert "EXT_texture_webp" in gltf.get("extensionsUsed", [])
    assert "KHR_draco_mesh_compression" in gltf.get("extensionsUsed", [])
    assert b"WEBP" in compressed
    assert not (out / "tiles" / "0.b3dm").exists()
    summary = ctx.result_json["summary"]
    assert summary["upgradeTo11"] is True
    assert summary["preUpgraded"] is True
    assert summary["autoPreUpgraded"] is False
    assert summary["upgradeTool"] == "3d-tiles-tools upgrade --targetVersion 1.1"
    assert summary["inputAssetVersion"] == "1.0"
    assert summary["assetVersion"] == "1.1"
    assert summary["tool"].startswith("tiles_tools.mjs compress")
    assert any("已按 upgradeTo11=true" in item for item in ctx.result_json["warnings"])
    assert len(finalize_calls) == 1
    assert finalize_calls[0]["summary"]["upgradeTo11"] is True
    assert max(progress) <= 100 and progress[-1] == 99


def test_compress_upgrade_to11_node_e2e_original_pipeline(tmp_path: Path, node24: Path) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(
        data_dir / "inputs" / "legacy",
        _legacy_b3dm_payload(),
        glb=_b3dm_from_glb(_tiny_glb(texture=False)),
        content_name="0.b3dm",
    )
    ctx, _ = _make_ctx(
        _settings(tmp_path, node_bin=node24),
        job_type="toolbox_3dtiles_compress",
        params=_params(
            data_dir,
            ["inputs/legacy"],
            draco=True,
            textureFormat="original",
            upgradeTo11=True,
        ),
    )
    Toolbox3DTilesCompressHandler().run(ctx)
    out = data_dir / "outputs" / "split" / "job_1"
    tileset = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert tileset["asset"]["version"] == "1.1"
    assert tileset["root"]["content"] == {"uri": "tiles/0.glb"}
    gltf = _glb_json((out / "tiles" / "0.glb").read_bytes())
    assert "KHR_draco_mesh_compression" in gltf.get("extensionsUsed", [])
    assert "EXT_texture_webp" not in gltf.get("extensionsUsed", [])
    assert not (out / "tiles" / "0.b3dm").exists()
    summary = ctx.result_json["summary"]
    assert summary["textureFormat"] == "original"
    assert summary["upgradeTo11"] is True
    assert summary["preUpgraded"] is True
    assert summary["autoPreUpgraded"] is False
    assert summary["upgradeTool"] == "3d-tiles-tools upgrade --targetVersion 1.1"
    assert "pipeline" in summary["tool"]
    assert any("已按 upgradeTo11=true" in item for item in ctx.result_json["warnings"])


def test_compress_webp_without_upgrade_reports_b3dm_only_with_hint(
    tmp_path: Path, node24: Path
) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(
        data_dir / "inputs" / "b3dm_only",
        _legacy_b3dm_payload(),
        glb=_b3dm_from_glb(_tiny_glb(texture=True)),
        content_name="0.b3dm",
    )
    ctx, _ = _make_ctx(
        _settings(tmp_path, node_bin=node24),
        job_type="toolbox_3dtiles_compress",
        params=_params(data_dir, ["inputs/b3dm_only"]),
    )
    with pytest.raises(HandlerError) as excinfo:
        Toolbox3DTilesCompressHandler().run(ctx)
    message = str(excinfo.value)
    assert "未发现可压缩的 GLB 瓦片内容" in message
    assert "upgradeTo11=true" in message
    assert ctx.result_json == {}
    assert not (data_dir / "outputs" / "split" / "job_1" / "task-meta.json").exists()


# ===========================================================================
# 5. compress：upgradeTo11 的 Python 兜底、单次 finalize、模拟 Node 参数
# ===========================================================================


def test_compress_upgrade_to11_python_fallback_and_single_finalize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(
        data_dir / "inputs" / "legacy",
        _legacy_b3dm_payload(),
        glb=_b3dm_from_glb(_tiny_glb(texture=True)),
        content_name="0.b3dm",
    )
    captured: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(process_module, "run_toolbox_node", _fake_run_toolbox_node(captured))
    finalize_calls = _counting_finalize(monkeypatch)
    ctx, progress = _make_ctx(
        _no_node_settings(tmp_path),
        job_type="toolbox_3dtiles_compress",
        params=_params(
            data_dir,
            ["inputs/legacy"],
            upgradeTo11=True,
            textureFormat="webp",
            draco=True,
        ),
    )
    Toolbox3DTilesCompressHandler().run(ctx)
    out = data_dir / "outputs" / "split" / "job_1"
    assert sorted(
        path.relative_to(out).as_posix() for path in out.rglob("*") if path.is_file()
    ) == [
        "task-meta.json",
        "tiles/0.b3dm",
        "tileset.json",
    ]
    # 前置升级产物只存在于任务 scratch，且确实是 1.1/uri 形态。
    upgraded_dir = ctx.scratch_dir / "compress_upgrade_to_11"
    upgraded = json.loads((upgraded_dir / "tileset.json").read_text(encoding="utf-8"))
    assert upgraded["asset"]["version"] == "1.1"
    assert upgraded["root"]["content"] == {"uri": "tiles/0.b3dm"}
    assert upgraded_dir.resolve().is_relative_to(ctx.scratch_dir.resolve())

    # 压缩拿到的是升级后的 scratch 目录，输出目录只能是 tb.output_dir。
    assert len(captured) == 1
    script_name, args = captured[0]
    assert script_name == "tiles_tools.mjs"
    assert args[:3] == ["compress", "--input", str(upgraded_dir)]
    assert args[args.index("--output") + 1] == str(out)
    assert args[args.index("--draco") + 1] == "true"
    assert args[args.index("--texture-format") + 1] == "webp"

    # 虽然先升级、后压缩，但 finalize 只对最终输出调用一次。
    assert len(finalize_calls) == 1
    assert finalize_calls[0]["primary_file"] == "tileset.json"
    assert finalize_calls[0]["summary"]["action"] == "compress"
    assert finalize_calls[0]["summary"]["upgradeTo11"] is True

    summary = ctx.result_json["summary"]
    assert summary["upgradeTo11"] is True
    assert summary["preUpgraded"] is True
    assert summary["autoPreUpgraded"] is False
    assert summary["upgradeTool"] == "python-fallback"
    assert summary["tool"].startswith("tiles_tools.mjs compress")
    assert summary["inputAssetVersion"] == "1.0"
    assert summary["assetVersion"] == "1.1"
    assert summary["compression"]["glbCount"] == 1
    warnings = ctx.result_json["warnings"]
    assert any("Python 基础 1.1 升级实现" in item for item in warnings)
    assert any("已按 upgradeTo11=true" in item for item in warnings)
    meta = json.loads((out / "task-meta.json").read_text(encoding="utf-8"))
    assert meta["parameters"]["upgradeTo11"] is True
    assert max(progress) <= 100 and progress[-1] == 99


def test_compress_webp_draco_false_flag_and_no_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(
        data_dir / "inputs" / "a",
        _tileset_payload(version="1.0", content_key="url"),
        glb=_tiny_glb(texture=True),
    )
    captured: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(process_module, "run_toolbox_node", _fake_run_toolbox_node(captured))
    ctx, _ = _make_ctx(
        _no_node_settings(tmp_path),
        job_type="toolbox_3dtiles_compress",
        params=_params(data_dir, ["inputs/a"], draco=False, textureFormat="webp"),
    )
    Toolbox3DTilesCompressHandler().run(ctx)
    assert len(captured) == 1
    args = captured[0][1]
    assert args[args.index("--draco") + 1] == "false"
    assert args[args.index("--texture-format") + 1] == "webp"
    assert not (ctx.scratch_dir / "compress_upgrade_to_11").exists()
    out = data_dir / "outputs" / "split" / "job_1"
    # 未升级时保留输入 tileset 原始 1.0/url 形态。
    tileset = json.loads((out / "tileset.json").read_text(encoding="utf-8"))
    assert tileset["asset"]["version"] == "1.0"
    assert tileset["root"]["content"] == {"url": "tiles/0.glb"}
    summary = ctx.result_json["summary"]
    assert summary["draco"] is False
    assert summary["upgradeTo11"] is False
    assert summary["preUpgraded"] is False
    assert summary["autoPreUpgraded"] is False
    assert summary["upgradeTool"] is None
    assert ctx.result_json["warnings"] == []


def test_compress_dataset_input_single_zip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    zip_path = tmp_path / "model.zip"
    _zip_pkg(zip_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, category="model_3d", status="ready", raw_key="raw/model.zip")
    storage = FakeStorage({"raw/model.zip": zip_path})
    monkeypatch.setattr(process_module, "run_toolbox_node", _fake_run_toolbox_node())
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    params = {
        "dataDir": str(data_dir),
        "outputDir": "outputs/split/job_1",
        "inputMode": "dataset",
        "sourceDatasetId": 1,
        "registerAsDataset": False,
        "textureFormat": "webp",
    }
    ctx, _ = _make_ctx(
        _no_node_settings(tmp_path),
        job_type="toolbox_3dtiles_compress",
        params=params,
        repo=repo,
        storage=storage,
    )
    Toolbox3DTilesCompressHandler().run(ctx)
    out = data_dir / "outputs" / "split" / "job_1"
    assert (out / "tileset.json").is_file()
    assert (out / "tiles" / "0.glb").is_file()
    assert ctx.result_json["inputMode"] == "dataset"
    meta = json.loads((out / "task-meta.json").read_text(encoding="utf-8"))
    assert meta["inputs"][0]["source"] == "dataset"
    assert meta["inputs"][0]["datasetId"] == 1


def test_compress_output_file_limit_enforced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_pkg(data_dir / "inputs" / "a", glb=_tiny_glb(texture=True))
    monkeypatch.setattr(process_module, "run_toolbox_node", _fake_run_toolbox_node())
    settings = _no_node_settings(tmp_path, toolbox_max_output_files=1)
    ctx, _ = _make_ctx(
        settings,
        job_type="toolbox_3dtiles_compress",
        params=_params(data_dir, ["inputs/a"]),
    )
    with pytest.raises(HandlerError, match="超过上限"):
        Toolbox3DTilesCompressHandler().run(ctx)
    out = data_dir / "outputs" / "split" / "job_1"
    assert not (out / "task-meta.json").exists()
    assert ctx.result_json == {}
