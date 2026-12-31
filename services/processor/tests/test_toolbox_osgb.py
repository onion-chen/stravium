"""``toolbox_osgb_3dtiles`` 单测：参数与降级、metadata、定位覆盖、包围体与 handler。

不依赖数据库、对象存储或网络。真实 Node 24 + ``@haot/osgb-converter`` 的用例在
环境缺失时自动跳过；handler 成功路径通过替换 ``run_toolbox_node`` 验证业务逻辑。
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import threading
import zipfile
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
    TaskCanceledError,
)
from gis_processor.handlers.toolbox_node import ToolboxNodeUnavailableError
from gis_processor.handlers.toolbox_osgb import (
    OSGB_SCRIPT_NAME,
    TILESET_FILE_NAME,
    OsgbMetadata,
    OsgbOptions,
    ToolboxOsgb3DTilesHandler,
    apply_origin_override,
    compute_tileset_bounds,
    ecef_from_geographic,
    ecef_to_geographic,
    inspect_osgb_metadata,
    inspect_tileset_structure,
    metadata_anchor_altitude,
    option_degradations,
    parse_osgb_metadata_text,
    parse_osgb_options,
    plan_osgb_source,
    resolve_osgb_dataset,
    verify_content_files,
)
from gis_processor.models import Job

HANDLER = ToolboxOsgb3DTilesHandler()
JOB_TYPE = "toolbox_osgb_3dtiles"

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / "tools" / "toolbox-node"
MODULES_DIR = TOOLS_DIR / "node_modules"
SCRIPT_PATH = TOOLS_DIR / "osgb_convert.mjs"
_CONVERTER_INSTALLED = (MODULES_DIR / "@haot" / "osgb-converter" / "package.json").is_file()
_NODE_CANDIDATES = [
    Path(r"D:\mise\installs\node\24.22.0\node.exe"),
    Path(r"D:\mise\installs\node\24.22.0\node"),
    Path("/usr/local/bin/node"),
    Path("/usr/bin/node"),
]


def _node24() -> str | None:
    """返回可用的 Node 24.12+ 可执行文件（优先 TOOLBOX_NODE_BIN 与 mise 安装）。"""

    import os

    candidates: list[str] = []
    env_bin = os.environ.get("TOOLBOX_NODE_BIN", "").strip()
    if env_bin:
        candidates.append(env_bin)
    candidates += [str(path) for path in _NODE_CANDIDATES]
    which = shutil.which("node")
    if which:
        candidates.append(which)
    for candidate in candidates:
        path = Path(candidate)
        if path.is_dir():
            path = path / ("node.exe" if os.name == "nt" else "node")
        if not path.is_file():
            continue
        try:
            completed = subprocess.run(
                [str(path), "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        parts = completed.stdout.strip().lstrip("v").split(".")
        if len(parts) >= 2 and parts[0] == "24" and int(parts[1]) >= 12:
            return str(path)
    return None


NODE24 = _node24()
requires_node24 = pytest.mark.skipif(NODE24 is None, reason="需要 Node.js 24.12–24.x")


# ----------------------------------------------------------------------
# 辅助：metadata / 数据集 / 上下文
# ----------------------------------------------------------------------


def _metadata_text(
    *,
    srs: str | None = "EPSG:4547",
    origin: str = "500000,3300000,100",
    raw_srs: str | None = None,
) -> str:
    if raw_srs is not None:
        srs_element = raw_srs
    elif srs is None:
        srs_element = ""
    else:
        srs_element = f"<SRS>{srs}</SRS>"
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f"<metadata>{srs_element}<SRSOrigin>{origin}</SRSOrigin></metadata>\n"
    )


def _write_dataset(
    data_dir: Path,
    relative: str = "inputs/osgb/dataset",
    *,
    srs: str | None = "EPSG:4547",
    origin: str = "500000,3300000,100",
    raw_srs: str | None = None,
    with_osgb: bool = True,
    with_metadata: bool = True,
) -> Path:
    dataset = data_dir / relative
    dataset.mkdir(parents=True, exist_ok=True)
    if with_metadata:
        (dataset / "metadata.xml").write_text(
            _metadata_text(srs=srs, origin=origin, raw_srs=raw_srs), encoding="utf-8"
        )
    if with_osgb:
        tiles = dataset / "Data" / "Tile_0"
        tiles.mkdir(parents=True, exist_ok=True)
        (tiles / "Tile_0.osgb").write_bytes(b"fake-osgb-payload")
    return dataset


def _params(data_dir: Path, input_paths: list[str], **extra: Any) -> dict[str, Any]:
    (data_dir / "outputs" / "tiles3d").mkdir(parents=True, exist_ok=True)
    params: dict[str, Any] = {
        "dataDir": str(data_dir),
        "outputDir": "outputs/tiles3d/osgb_job",
        "inputMode": "workspace",
        "inputPaths": list(input_paths),
        "registerAsDataset": False,
    }
    params.update(extra)
    return params


def _output_dir(tmp_path: Path) -> Path:
    return tmp_path / "data" / "outputs" / "tiles3d" / "osgb_job"


def _make_ctx(
    tmp_path: Path,
    params: dict[str, Any],
    *,
    repository: Any = None,
    storage: Any = None,
    cancel_event: threading.Event | None = None,
    on_progress: Any = None,
    settings_overrides: dict[str, Any] | None = None,
) -> tuple[JobContext, list[int], threading.Event]:
    settings = make_settings(tmp_path, **(settings_overrides or {}))
    event = cancel_event or threading.Event()
    progress: list[int] = []

    def report(value: int) -> None:
        progress.append(value)
        if on_progress is not None:
            on_progress(value)

    job = Job(
        id=1,
        dataset_id=None,
        job_type=JOB_TYPE,
        queue="heavy",
        params_json=dict(params),
    )
    ctx = JobContext(
        job=job,
        dataset=None,
        settings=settings,
        repository=repository if repository is not None else InMemoryRepository(),
        storage=storage if storage is not None else FakeStorage(),
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=tmp_path / "job",
        cancel_event=event,
        progress_callback=report,
    )
    return ctx, progress, event


def _assert_output_clean(tmp_path: Path) -> None:
    output_dir = _output_dir(tmp_path)
    assert not (output_dir / "tileset.json").exists()
    assert not (output_dir / "tiles").exists()
    assert not (output_dir / "task-meta.json").exists()


# ----------------------------------------------------------------------
# 辅助：合成输出 tileset 与 Node 替身
# ----------------------------------------------------------------------


def _enu_transform(lng: float, lat: float, alt: float) -> list[float]:
    lon_r = math.radians(lng)
    lat_r = math.radians(lat)
    east = [-math.sin(lon_r), math.cos(lon_r), 0.0]
    north = [
        -math.sin(lat_r) * math.cos(lon_r),
        -math.sin(lat_r) * math.sin(lon_r),
        math.cos(lat_r),
    ]
    up = [math.cos(lat_r) * math.cos(lon_r), math.cos(lat_r) * math.sin(lon_r), math.sin(lat_r)]
    anchor = ecef_from_geographic(lng, lat, alt)
    return [*east, 0.0, *north, 0.0, *up, 0.0, *anchor, 1.0]


def _synthetic_tileset(
    lng: float = 114.0,
    lat: float = 30.0,
    alt: float = 100.0,
    *,
    include_transform: bool = True,
) -> dict[str, Any]:
    leaf_left = {
        "boundingVolume": {"box": [-10.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 5.0]},
        "geometricError": 0.0,
        "refine": "REPLACE",
        "content": {"uri": "tiles/tile_0.b3dm"},
    }
    leaf_right = {
        "boundingVolume": {"box": [10.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 5.0]},
        "geometricError": 0.0,
        "refine": "REPLACE",
        "content": {"uri": "tiles/tile_1.b3dm"},
    }
    root: dict[str, Any] = {
        "boundingVolume": {"box": [0.0, 0.0, 0.0, 20.0, 0.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 5.0]},
        "geometricError": 20.0,
        "refine": "REPLACE",
        "children": [leaf_left, leaf_right],
    }
    if include_transform:
        root["transform"] = _enu_transform(lng, lat, alt)
    return {"asset": {"version": "1.0"}, "geometricError": 20.0, "root": root}


def _default_stdout(*, srs: str = "EPSG:4547") -> str:
    payload = {
        "ok": True,
        "tilesetPath": "tileset.json",
        "georeference": {
            "crs": "EPSG:4479",
            "sourceCrs": srs,
            "heightReference": "assumed-ellipsoidal",
        },
        "anchorEcef": [1.0, 2.0, 3.0],
        "resources": 2,
        "geometries": 3,
        "vertices": 120,
        "outputBytes": 12345,
        "writtenFiles": 3,
        "writtenBytes": 12345,
    }
    return json.dumps(payload, ensure_ascii=False) + "\n"


def _install_mock_node(
    monkeypatch: pytest.MonkeyPatch,
    *,
    tileset: dict[str, Any] | None = None,
    tile_files: tuple[str, ...] = ("tiles/tile_0.b3dm", "tiles/tile_1.b3dm"),
    write_tileset: bool = True,
    stdout: str | None = None,
    srs: str = "EPSG:4547",
    side_effect: Any = None,
) -> list[dict[str, Any]]:
    """替换 ``toolbox_osgb.run_toolbox_node``，模拟 Node 侧写出产物并收集调用。"""

    import gis_processor.handlers.toolbox_osgb as osgb_module

    calls: list[dict[str, Any]] = []

    def fake_run(ctx: JobContext, script_name: str, args: list[str], **kwargs: Any) -> Any:
        calls.append(
            {"ctx": ctx, "script": script_name, "args": list(args), "kwargs": dict(kwargs)}
        )
        if side_effect is not None:
            side_effect(ctx, args)
        output_dir = Path(args[list(args).index("--output") + 1])
        if write_tileset:
            (output_dir / "tiles").mkdir(parents=True, exist_ok=True)
            for name in tile_files:
                target = output_dir / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"fake-b3dm")
            payload = tileset if tileset is not None else _synthetic_tileset()
            (output_dir / TILESET_FILE_NAME).write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
        out = stdout if stdout is not None else _default_stdout(srs=srs)
        return CommandResult(
            tool="node:osgb_convert.mjs",
            args=tuple(args),
            returncode=0,
            stdout=out,
            stderr="",
            duration_seconds=0.01,
        )

    monkeypatch.setattr(osgb_module, "run_toolbox_node", fake_run)
    return calls


# ----------------------------------------------------------------------
# 参数解析与降级
# ----------------------------------------------------------------------


def test_osgb_options_defaults() -> None:
    options = parse_osgb_options({})
    assert options == OsgbOptions(
        lng=None,
        lat=None,
        alt=None,
        source_srid=None,
        draco=False,
        texture_format="webp",
        rebuild_top_lod=True,
        max_concurrency=4,
    )


def test_osgb_options_accept_aliases_and_strings() -> None:
    options = parse_osgb_options(
        {
            "lng": "114.5",
            "lat": "30.25",
            "alt": "12.5",
            "source_srid": "4547",
            "draco": "false",
            "texture_format": "ORIGINAL",
            "rebuildTopLod": "false",
            "maxConcurrency": "8",
        }
    )
    assert options.lng == pytest.approx(114.5)
    assert options.lat == pytest.approx(30.25)
    assert options.alt == pytest.approx(12.5)
    assert options.source_srid == 4547
    assert options.draco is False
    assert options.texture_format == "original"
    assert options.rebuild_top_lod is False
    assert options.max_concurrency == 8
    # 空串按未提供处理
    assert parse_osgb_options({"lng": "", "lat": "", "alt": "", "sourceSrid": ""}).lng is None


@pytest.mark.parametrize(
    ("raw", "needle"),
    [
        ({"lng": 114.0}, "lng 与 lat"),
        ({"lat": 30.0}, "lng 与 lat"),
        ({"alt": 10.0}, "lng 与 lat"),
        ({"lng": 180.5, "lat": 30.0}, "lng"),
        ({"lng": 114.0, "lat": -90.5}, "lat"),
        ({"lng": 114.0, "lat": 30.0, "alt": "abc"}, "alt"),
        ({"lng": "abc", "lat": 30.0}, "lng"),
        ({"maxConcurrency": 0}, "maxConcurrency"),
        ({"maxConcurrency": 17}, "maxConcurrency"),
        ({"maxConcurrency": "x"}, "maxConcurrency"),
        ({"textureFormat": "jpg"}, "textureFormat"),
        ({"rebuildTopLod": "maybe"}, "rebuildTopLod"),
        ({"draco": "maybe"}, "draco"),
        ({"sourceSrid": 1999}, "sourceSrid"),
        ({"sourceSrid": 100001}, "sourceSrid"),
        ({"sourceSrid": "abc"}, "sourceSrid"),
        ({"sourceSrid": True}, "sourceSrid"),
    ],
)
def test_osgb_options_reject_invalid_values(raw: dict[str, Any], needle: str) -> None:
    with pytest.raises(HandlerError) as excinfo:
        parse_osgb_options(raw)
    assert needle in str(excinfo.value)


def test_option_degradations_defaults_are_explicit() -> None:
    options = parse_osgb_options({})
    warnings, degraded = option_degradations(options)
    assert set(degraded) == {"textureFormat", "maxConcurrency"}
    assert degraded["textureFormat"]["requested"] == "webp"
    assert degraded["textureFormat"]["effective"] == "original"
    assert degraded["maxConcurrency"]["requested"] == 4
    assert degraded["maxConcurrency"]["effective"] == 1
    joined = "；".join(warnings)
    assert "textureFormat=webp" in joined
    assert "已降级为 original" in joined
    assert "maxConcurrency=4" in joined
    assert "按 1 执行" in joined
    assert not any("rebuildTopLod" in item for item in warnings)


def test_option_degradations_rebuild_top_lod_and_supported_values() -> None:
    options = parse_osgb_options(
        {"textureFormat": "original", "maxConcurrency": 1, "rebuildTopLod": False}
    )
    warnings, degraded = option_degradations(options)
    assert list(degraded) == ["rebuildTopLod"]
    assert degraded["rebuildTopLod"] == {
        "requested": False,
        "effective": True,
        "reason": "转换器固定按 PagedLOD 引用递归生成 tileset 层级",
    }
    assert len(warnings) == 1
    assert "rebuildTopLod=false" in warnings[0]

    clean = parse_osgb_options(
        {"textureFormat": "original", "maxConcurrency": 1, "rebuildTopLod": True}
    )
    assert option_degradations(clean) == ([], {})

    ktx2 = parse_osgb_options({"textureFormat": "ktx2", "maxConcurrency": 16})
    warnings, degraded = option_degradations(ktx2)
    assert degraded["textureFormat"]["requested"] == "ktx2"
    assert degraded["maxConcurrency"]["requested"] == 16
    assert any("ktx2" in item for item in warnings)


# ----------------------------------------------------------------------
# metadata.xml 解析与源坐标系方案
# ----------------------------------------------------------------------


def test_parse_metadata_basic_and_variants() -> None:
    metadata = parse_osgb_metadata_text(_metadata_text())
    assert metadata == OsgbMetadata(
        srs_code=4547, srs_raw="EPSG:4547", origin=(500000.0, 3300000.0, 100.0)
    )
    spaced = parse_osgb_metadata_text(
        "<metadata><SRS>\n  EPSG:4490 \n</SRS><SRSOrigin> 114.0, 30.0, -2.5 </SRSOrigin></metadata>"
    )
    assert spaced.srs_code == 4490
    assert spaced.srs_raw == "EPSG:4490"
    assert spaced.origin == (114.0, 30.0, -2.5)

    empty = parse_osgb_metadata_text(_metadata_text(srs=""))
    assert empty.srs_code is None
    assert empty.srs_raw == ""
    missing_tag = parse_osgb_metadata_text(_metadata_text(srs=None))
    assert missing_tag.srs_code is None
    assert missing_tag.srs_raw is None

    unfamiliar = parse_osgb_metadata_text(_metadata_text(raw_srs="<SRS>WGS84</SRS>"))
    assert unfamiliar.srs_code is None
    assert unfamiliar.srs_raw == "WGS84"
    # 与转换器一致：EPSG 必须大写，小写不视为可识别
    lower = parse_osgb_metadata_text(_metadata_text(raw_srs="<SRS>epsg:4547</SRS>"))
    assert lower.srs_code is None
    assert lower.srs_raw == "epsg:4547"


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        (
            '<!DOCTYPE metadata [<!ENTITY xxe "x">]>'
            "<metadata><SRSOrigin>1,2,3</SRSOrigin></metadata>",
            "DOCTYPE/ENTITY",
        ),
        ("<metadata><SRS>EPSG:4547</SRS></metadata>", "SRSOrigin"),
        ("<metadata><SRSOrigin>1,2</SRSOrigin></metadata>", "三个数值"),
        ("<metadata><SRSOrigin>1,2,abc</SRSOrigin></metadata>", "非数值"),
        ("<metadata><SRSOrigin>1,2,nan</SRSOrigin></metadata>", "有限数值"),
    ],
)
def test_parse_metadata_rejects_bad_content(text: str, needle: str) -> None:
    with pytest.raises(HandlerError) as excinfo:
        parse_osgb_metadata_text(text)
    assert needle in str(excinfo.value)


def test_inspect_metadata_handles_encodings_and_size(tmp_path: Path) -> None:
    path = tmp_path / "metadata.xml"
    path.write_bytes(b"\xef\xbb\xbf" + _metadata_text().encode("utf-8"))
    assert inspect_osgb_metadata(path).srs_code == 4547
    path.write_bytes(_metadata_text().encode("utf-16"))
    assert inspect_osgb_metadata(path).origin == (500000.0, 3300000.0, 100.0)
    big = tmp_path / "huge.xml"
    big.write_bytes(b"x" * (1024 * 1024 + 1))
    with pytest.raises(HandlerError) as excinfo:
        inspect_osgb_metadata(big)
    assert "超过" in str(excinfo.value)


def _plan_for(srs: str | None, source: int | None, *, raw_srs: str | None = None) -> Any:
    metadata = parse_osgb_metadata_text(_metadata_text(srs=srs, raw_srs=raw_srs))
    return plan_osgb_source(metadata, source)


def test_plan_source_consistent_metadata() -> None:
    plan = _plan_for("EPSG:4547", None)
    assert plan.declared_srid == 4547
    assert plan.inject_srs is None
    assert plan.warnings == ()
    plan = _plan_for("EPSG:4547", 4547)
    assert plan.declared_srid == 4547
    assert plan.inject_srs is None
    # 地理坐标系 CGCS2000 也受支持
    assert _plan_for("EPSG:4490", None).declared_srid == 4490
    assert _plan_for("EPSG:4480", 4480).declared_srid == 4480
    assert _plan_for("EPSG:4554", None).declared_srid == 4554


def test_plan_source_injects_missing_srs_from_source_srid() -> None:
    plan = _plan_for(None, 4547)
    assert plan.declared_srid == 4547
    assert plan.inject_srs == 4547
    assert any("注入" in item for item in plan.warnings)
    assert any("EPSG:4547" in item for item in plan.warnings)

    empty_plan = _plan_for("", 4547)
    assert empty_plan.inject_srs == 4547


def test_plan_source_rejects_inconsistency_and_unsupported() -> None:
    # metadata 已声明 SRS 时以其为准；不一致的 sourceSrid 显式降级并写 warnings
    plan = _plan_for("EPSG:4547", 4548)
    assert plan.declared_srid == 4547
    assert plan.inject_srs is None
    assert plan.degraded == {
        "sourceSrid": {
            "requested": 4548,
            "effective": 4547,
            "reason": "metadata.xml 的 SRS 是 OSGB 转换器唯一地理参考，无法重投影",
        }
    }
    assert len(plan.warnings) == 1
    assert "sourceSrid=EPSG:4548" in plan.warnings[0]
    assert "不一致" in plan.warnings[0]
    assert "EPSG:4547" in plan.warnings[0]
    assert _plan_for("EPSG:4547", 4547).degraded == {}

    with pytest.raises(HandlerError) as excinfo:
        _plan_for("EPSG:4326", None)
    assert "不受支持" in str(excinfo.value)
    assert "CGCS2000" in str(excinfo.value)

    with pytest.raises(HandlerError) as excinfo:
        _plan_for(None, None)
    assert "缺少 <SRS>" in str(excinfo.value)
    assert "sourceSrid" in str(excinfo.value)

    with pytest.raises(HandlerError) as excinfo:
        _plan_for(None, 4326)
    assert "不受支持" in str(excinfo.value)

    with pytest.raises(HandlerError) as excinfo:
        _plan_for(None, 4547, raw_srs="<SRS>WGS84</SRS>")
    assert "无法识别" in str(excinfo.value)
    with pytest.raises(HandlerError) as excinfo:
        _plan_for(None, 4547, raw_srs="<SRS>epsg:4547</SRS>")
    assert "无法识别" in str(excinfo.value)


# ----------------------------------------------------------------------
# 数据集定位
# ----------------------------------------------------------------------


def test_resolve_dataset_from_directory_or_metadata_file(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    dataset = _write_dataset(data_dir, "inputs/osgb/MyDataset")
    root, metadata = resolve_osgb_dataset([data_dir / "inputs"])
    assert root == dataset
    assert metadata.srs_code == 4547
    # 直接输入 metadata.xml 文件
    root, _metadata = resolve_osgb_dataset([dataset / "metadata.xml"])
    assert root == dataset
    # 输入上级目录仍能定位唯一数据集
    root, _metadata = resolve_osgb_dataset([data_dir])
    assert root == dataset


def test_resolve_dataset_errors(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    empty = data_dir / "inputs" / "empty"
    empty.mkdir(parents=True, exist_ok=True)
    with pytest.raises(HandlerError) as excinfo:
        resolve_osgb_dataset([data_dir / "inputs"])
    assert "未在输入路径中找到 metadata.xml" in str(excinfo.value)

    _write_dataset(data_dir, "inputs/ds_a")
    _write_dataset(data_dir, "inputs/ds_b")
    with pytest.raises(HandlerError) as excinfo:
        resolve_osgb_dataset([data_dir / "inputs"])
    assert "多个 metadata.xml" in str(excinfo.value)

    only_xml = _write_dataset(data_dir, "inputs/only_xml", with_osgb=False)
    with pytest.raises(HandlerError) as excinfo:
        resolve_osgb_dataset([only_xml])
    assert ".osgb" in str(excinfo.value)

    # 只给 .osgb 文件本身无法定位 metadata.xml
    osgb_file = _write_dataset(data_dir, "inputs/direct_osgb") / "Data" / "Tile_0" / "Tile_0.osgb"
    with pytest.raises(HandlerError) as excinfo:
        resolve_osgb_dataset([osgb_file])
    assert "未在输入路径中找到 metadata.xml" in str(excinfo.value)


# ----------------------------------------------------------------------
# 包围体、定位覆盖与 tileset 校验
# ----------------------------------------------------------------------


def test_ecef_roundtrip_and_anchor_altitude() -> None:
    pytest.importorskip("pyproj")
    ecef = ecef_from_geographic(114.0, 30.0, 123.5)
    assert all(math.isfinite(value) for value in ecef)
    lon, lat, alt = ecef_to_geographic([ecef])
    assert lon[0] == pytest.approx(114.0, abs=1e-9)
    assert lat[0] == pytest.approx(30.0, abs=1e-9)
    assert alt[0] == pytest.approx(123.5, abs=1e-4)
    projected = parse_osgb_metadata_text(_metadata_text(origin="500000,3300000,100"))
    assert metadata_anchor_altitude(projected, 4547) == pytest.approx(100.0, abs=1e-3)
    geographic = parse_osgb_metadata_text(_metadata_text(origin="114,30,80"))
    assert metadata_anchor_altitude(geographic, 4490) == pytest.approx(80.0, abs=1e-3)


def test_compute_tileset_bounds_from_transform() -> None:
    pytest.importorskip("pyproj")
    tileset = _synthetic_tileset(114.0, 30.0, 100.0)
    bounds = compute_tileset_bounds(tileset)
    assert bounds.anchor_lng == pytest.approx(114.0, abs=1e-7)
    assert bounds.anchor_lat == pytest.approx(30.0, abs=1e-7)
    assert bounds.anchor_alt == pytest.approx(100.0, abs=1e-4)
    assert bounds.anchor_ecef == pytest.approx(ecef_from_geographic(114.0, 30.0, 100.0))
    west, south, east, north = bounds.bbox
    assert west < 114.0 < east
    assert south < 30.0 < north
    # ±20 m 东向、±10 m 北向：经纬度跨度与理论值一致
    assert (east - west) == pytest.approx(
        40.0 / (111_320.0 * math.cos(math.radians(30.0))), rel=0.02
    )
    assert (north - south) == pytest.approx(20.0 / 110_540.0, rel=0.02)
    assert bounds.center_lng == pytest.approx((west + east) / 2)
    assert bounds.center_lat == pytest.approx((south + north) / 2)
    assert 99.0 < bounds.center_alt < 101.0
    assert bounds.warnings == ()


def test_compute_tileset_bounds_without_transform_warns() -> None:
    pytest.importorskip("pyproj")
    tileset = _synthetic_tileset(include_transform=False)
    bounds = compute_tileset_bounds(tileset)
    assert any("缺少 transform" in item for item in bounds.warnings)
    assert all(math.isfinite(value) for value in bounds.bbox)
    with pytest.raises(HandlerError) as excinfo:
        apply_origin_override(tileset, lng=114.0, lat=30.0, alt=10.0)
    assert "缺少 transform" in str(excinfo.value)


def test_compute_tileset_bounds_rejects_bad_structure() -> None:
    tileset = _synthetic_tileset()
    tileset["root"]["boundingVolume"]["box"] = [0.0] * 11
    with pytest.raises(HandlerError) as excinfo:
        compute_tileset_bounds(tileset)
    assert "boundingVolume.box" in str(excinfo.value)
    tileset = _synthetic_tileset()
    tileset["root"]["transform"] = [1.0] * 15
    with pytest.raises(HandlerError) as excinfo:
        compute_tileset_bounds(tileset)
    assert "transform" in str(excinfo.value)
    with pytest.raises(HandlerError) as excinfo:
        compute_tileset_bounds({"asset": {"version": "1.0"}})
    assert "root" in str(excinfo.value)
    bad = _synthetic_tileset()
    bad["root"]["boundingVolume"]["box"][0] = float("nan")
    with pytest.raises(HandlerError) as excinfo:
        compute_tileset_bounds(bad)
    assert "有限数值" in str(excinfo.value)


def test_apply_origin_override_translates_only() -> None:
    pytest.importorskip("pyproj")
    tileset = _synthetic_tileset(114.0, 30.0, 100.0)
    original_transform = list(tileset["root"]["transform"])
    info = apply_origin_override(tileset, lng=121.5, lat=31.2, alt=10.5)
    updated = tileset["root"]["transform"]
    assert len(updated) == 16
    # 旋转基不变
    for index in range(12):
        if index in (3, 7, 11):
            continue
        assert updated[index] == pytest.approx(original_transform[index], abs=0.0)
    expected = ecef_from_geographic(121.5, 31.2, 10.5)
    assert updated[12:15] == pytest.approx(list(expected), abs=1e-6)
    assert updated[15] == 1.0
    assert info["method"] == "root-transform-translation"
    assert info["lng"] == 121.5
    assert info["lat"] == 31.2
    assert info["alt"] == 10.5
    assert info["ecef"] == pytest.approx(list(expected), abs=1e-6)

    bounds = compute_tileset_bounds(tileset)
    assert bounds.anchor_lng == pytest.approx(121.5, abs=1e-7)
    assert bounds.anchor_lat == pytest.approx(31.2, abs=1e-7)
    assert bounds.anchor_alt == pytest.approx(10.5, abs=1e-3)
    assert bounds.bbox[0] < 121.5 < bounds.bbox[2]
    assert bounds.bbox[1] < 31.2 < bounds.bbox[3]


def test_inspect_structure_and_verify_content(tmp_path: Path) -> None:
    tileset = _synthetic_tileset()
    stats = inspect_tileset_structure(tileset)
    assert stats.node_count == 3
    assert stats.content_count == 2
    assert stats.leaf_count == 2
    assert stats.max_depth == 2
    assert stats.uris == ("tiles/tile_0.b3dm", "tiles/tile_1.b3dm")

    output_dir = tmp_path / "out"
    (output_dir / "tiles").mkdir(parents=True)
    for name in stats.uris:
        (output_dir / name).write_bytes(b"b3dm")
    verify_content_files(stats.uris, output_dir)

    with pytest.raises(HandlerError) as excinfo:
        verify_content_files(["tiles/missing.b3dm"], output_dir)
    assert "不存在" in str(excinfo.value)
    for bad_uri in ("../escape.b3dm", "/abs.b3dm", "tiles/../../x.b3dm", "tiles/a\\b.b3dm"):
        with pytest.raises(HandlerError) as excinfo:
            verify_content_files([bad_uri], output_dir)
        assert "非法" in str(excinfo.value)

    tileset["root"]["children"] = [{"boundingVolume": {}, "content": {}}]
    with pytest.raises(HandlerError) as excinfo:
        inspect_tileset_structure(tileset)
    assert "content.uri" in str(excinfo.value)
    with pytest.raises(HandlerError) as excinfo:
        inspect_tileset_structure({"root": {"children": "oops"}})
    assert "children" in str(excinfo.value)


# ----------------------------------------------------------------------
# Handler：无需 Node 的错误分支
# ----------------------------------------------------------------------


def test_handler_draco_true_is_rejected(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "inputs/osgb/ds")
    params = _params(data_dir, ["inputs/osgb/ds"], draco=True, textureFormat="original")
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    with pytest.raises(HandlerError) as excinfo:
        HANDLER.run(ctx)
    message = str(excinfo.value)
    assert "Draco" in message
    assert "draco=false" in message
    _assert_output_clean(tmp_path)


@pytest.mark.parametrize(
    ("extra", "needle"),
    [
        ({"textureFormat": "jpg"}, "textureFormat"),
        ({"maxConcurrency": 0}, "maxConcurrency"),
        ({"maxConcurrency": 17}, "maxConcurrency"),
        ({"rebuildTopLod": "maybe"}, "rebuildTopLod"),
        ({"lng": 114.0}, "lng 与 lat"),
        ({"lng": 114.0, "lat": 30.0, "alt": "x"}, "alt"),
        ({"sourceSrid": 1999}, "sourceSrid"),
        ({"draco": "maybe"}, "draco"),
    ],
)
def test_handler_invalid_params_do_not_write_outputs(
    tmp_path: Path, extra: dict[str, Any], needle: str
) -> None:
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "inputs/osgb/ds")
    ctx, _progress, _event = _make_ctx(tmp_path, _params(data_dir, ["inputs/osgb/ds"], **extra))
    with pytest.raises(HandlerError) as excinfo:
        HANDLER.run(ctx)
    assert needle in str(excinfo.value)
    _assert_output_clean(tmp_path)


def test_handler_rejects_metadata_and_crs_problems(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    cases: list[tuple[Path, dict[str, Any], str]] = []

    unsupported = _write_dataset(data_dir, "inputs/ds_unsupported", srs="EPSG:4326")
    cases.append((unsupported, {}, "不受支持"))

    no_srs = _write_dataset(data_dir, "inputs/ds_no_srs", srs=None)
    cases.append((no_srs, {}, "缺少 <SRS>"))
    cases.append((no_srs, {"sourceSrid": 4326}, "不受支持"))

    weird = _write_dataset(data_dir, "inputs/ds_weird", raw_srs="<SRS>WGS84</SRS>")
    cases.append((weird, {}, "无法识别"))

    missing_metadata = _write_dataset(data_dir, "inputs/ds_no_meta", with_metadata=False)
    cases.append((missing_metadata, {}, "未在输入路径中找到 metadata.xml"))

    no_osgb = _write_dataset(data_dir, "inputs/ds_no_osgb", with_osgb=False)
    cases.append((no_osgb, {}, ".osgb"))

    bad_origin = _write_dataset(data_dir, "inputs/ds_bad_origin")
    (bad_origin / "metadata.xml").write_text(
        _metadata_text(origin="500000,3300000"), encoding="utf-8"
    )
    cases.append((bad_origin, {}, "三个数值"))

    for index, (dataset, extra, needle) in enumerate(cases):
        relative = dataset.relative_to(data_dir).as_posix()
        params = _params(
            data_dir, [relative], **{"outputDir": f"outputs/tiles3d/case_{index}", **extra}
        )
        ctx, _progress, _event = _make_ctx(tmp_path, params)
        with pytest.raises(HandlerError) as excinfo:
            HANDLER.run(ctx)
        assert needle in str(excinfo.value), f"case {index}: {excinfo.value}"
        out = data_dir / params["outputDir"]
        assert not (out / "tileset.json").exists()
        assert not (out / "tiles").exists()


def test_handler_unavailable_node_and_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 环境变量 TOOLBOX_NODE_BIN 会成为配置值缺失时的兜底；此处屏蔽以保证“配置不存在”分支稳定
    monkeypatch.delenv("TOOLBOX_NODE_BIN", raising=False)
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "inputs/osgb/ds")
    params = _params(data_dir, ["inputs/osgb/ds"])

    ctx, _progress, _event = _make_ctx(
        tmp_path,
        params,
        settings_overrides={"toolbox_node_bin": tmp_path / "missing-node.exe"},
    )
    with pytest.raises(ToolboxNodeUnavailableError) as excinfo:
        HANDLER.run(ctx)
    assert "Node" in str(excinfo.value)
    _assert_output_clean(tmp_path)

    fake_node = tmp_path / "node.exe"
    fake_node.write_bytes(b"fake")
    ctx, _progress, _event = _make_ctx(
        tmp_path,
        params,
        settings_overrides={
            "toolbox_node_bin": fake_node,
            "toolbox_node_modules": tmp_path / "no-such-tools" / "node_modules",
        },
    )
    with pytest.raises(ToolboxNodeUnavailableError) as excinfo:
        HANDLER.run(ctx)
    assert "node_modules" in str(excinfo.value)
    _assert_output_clean(tmp_path)


def test_handler_cancel_before_start_and_during_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "inputs/osgb/ds")

    event = threading.Event()
    event.set()
    ctx, _progress, _event = _make_ctx(
        tmp_path, _params(data_dir, ["inputs/osgb/ds"]), cancel_event=event
    )
    with pytest.raises(TaskCanceledError):
        HANDLER.run(ctx)
    _assert_output_clean(tmp_path)

    event = threading.Event()

    def side_effect(ctx: JobContext, args: list[str]) -> None:
        output_dir = Path(args[list(args).index("--output") + 1])
        (output_dir / "tiles").mkdir(parents=True, exist_ok=True)
        (output_dir / "tiles" / "tile_0.b3dm").write_bytes(b"partial")
        ctx.cancel_event.set()
        raise TaskCanceledError("模拟 Node 执行期间取消")

    import gis_processor.handlers.toolbox_osgb as osgb_module

    def fake_run(ctx: JobContext, script_name: str, args: list[str], **kwargs: Any) -> Any:
        side_effect(ctx, args)
        return _default_stdout()

    monkeypatch.setattr(osgb_module, "run_toolbox_node", fake_run)
    ctx, _progress, _event = _make_ctx(
        tmp_path, _params(data_dir, ["inputs/osgb/ds"]), cancel_event=event
    )
    with pytest.raises(TaskCanceledError):
        HANDLER.run(ctx)
    assert not (_output_dir(tmp_path) / "tileset.json").exists()
    assert not (_output_dir(tmp_path) / "tiles").exists()
    assert not (_output_dir(tmp_path) / "task-meta.json").exists()


# ----------------------------------------------------------------------
# Handler：Node 替身下的成功路径
# ----------------------------------------------------------------------


def test_handler_success_defaults_and_degradations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    dataset = _write_dataset(data_dir, "inputs/osgb/ds")
    calls = _install_mock_node(monkeypatch)
    params = _params(data_dir, ["inputs/osgb/ds"])
    ctx, progress, _event = _make_ctx(tmp_path, params)
    update = HANDLER.run(ctx)

    assert update.artifact_key is None
    output_dir = _output_dir(tmp_path)
    assert output_dir.is_dir()
    assert (output_dir / "tileset.json").is_file()
    assert (output_dir / "tiles" / "tile_0.b3dm").is_file()
    assert (output_dir / "tiles" / "tile_1.b3dm").is_file()
    assert (output_dir / "task-meta.json").is_file()

    assert len(calls) == 1
    call = calls[0]
    assert call["script"] == OSGB_SCRIPT_NAME == "osgb_convert.mjs"
    assert call["args"][:4] == ["--input", str(dataset), "--output", str(output_dir)]
    assert "--inject-srs" not in call["args"]

    result = ctx.result_json
    assert result["success"] is True
    assert result["toolType"] == JOB_TYPE
    assert result["srid"] == 4326
    assert result["registered"] is False
    assert result["fileCount"] == 3
    assert {item["path"] for item in result["files"]} == {
        "tileset.json",
        "tiles/tile_0.b3dm",
        "tiles/tile_1.b3dm",
    }
    assert result["totalBytes"] == sum(item["size"] for item in result["files"])

    # 默认 textureFormat=webp / maxConcurrency=4 必须显式降级并写入 warnings
    warnings = result["warnings"]
    assert any("textureFormat=webp" in item for item in warnings)
    assert any("maxConcurrency=4" in item for item in warnings)
    assert len(warnings) == 2

    summary = result["summary"]
    assert summary["format"] == "3dtiles"
    assert summary["contentFormat"] == "b3dm"
    assert summary["tilesetPath"] == "tileset.json"
    assert summary["assetVersion"] == "1.0"
    assert summary["tileCount"] == 2
    assert summary["nodeCount"] == 3
    assert summary["leafTileCount"] == 2
    assert summary["maxDepth"] == 2
    assert summary["b3dmCount"] == 2
    assert summary["outputFileCount"] == 3
    assert summary["resources"] == 2
    assert summary["geometries"] == 3
    assert summary["vertices"] == 120
    assert summary["convertedBytes"] == 12345
    assert summary["sourceCrs"] == "EPSG:4547"
    assert summary["targetCrs"] == "EPSG:4479"
    assert summary["heightReference"] == "assumed-ellipsoidal"
    assert summary["draco"] is False
    assert summary["textureFormat"] == "original"
    assert summary["rebuildTopLod"] is True
    assert summary["maxConcurrency"] == 1
    assert summary["requested"] == {
        "draco": False,
        "textureFormat": "webp",
        "rebuildTopLod": True,
        "maxConcurrency": 4,
        "lng": None,
        "lat": None,
        "alt": None,
        "sourceSrid": None,
    }
    assert set(summary["degraded"]) == {"textureFormat", "maxConcurrency"}
    assert summary["degraded"]["textureFormat"]["requested"] == "webp"
    assert summary["degraded"]["textureFormat"]["effective"] == "original"
    assert summary["degraded"]["maxConcurrency"]["effective"] == 1
    assert summary["originOverride"] is None
    assert summary["metadata"] == {
        "metadataFile": "metadata.xml",
        "declaredSrs": "EPSG:4547",
        "srsInjected": False,
        "srsOrigin": [500000.0, 3300000.0, 100.0],
    }
    assert summary["anchor"]["lng"] == pytest.approx(114.0, abs=1e-6)
    assert summary["anchor"]["lat"] == pytest.approx(30.0, abs=1e-6)
    assert summary["anchor"]["alt"] == pytest.approx(100.0, abs=1e-3)
    assert summary["anchorEcef"] == pytest.approx(
        list(ecef_from_geographic(114.0, 30.0, 100.0)), abs=1e-6
    )

    units = _synthetic_tileset()
    bounds = compute_tileset_bounds(units)
    assert result["bbox"] == pytest.approx(list(bounds.bbox), abs=1e-9)
    assert result["bbox"][0] < 114.0 < result["bbox"][2]
    assert result["bbox"][1] < 30.0 < result["bbox"][3]

    task_meta = json.loads((output_dir / "task-meta.json").read_text(encoding="utf-8"))
    assert task_meta["summary"] == summary
    assert task_meta["parameters"] == {}
    assert task_meta["inputs"][0]["path"] == "inputs/osgb/ds"
    assert task_meta["coordinateSystem"] == {"srid": 4326, "bboxSrid": 4326}

    assert progress == sorted(progress)
    assert progress[-1] == 99
    assert max(value for value in progress if value < 90) <= 85
    assert 84 in progress


def test_handler_origin_override_with_all_params(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "inputs/osgb/ds")
    _install_mock_node(monkeypatch)
    params = _params(
        data_dir,
        ["inputs/osgb/ds"],
        lng=121.5,
        lat=31.2,
        alt=10.5,
        textureFormat="original",
        maxConcurrency=1,
    )
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    HANDLER.run(ctx)
    output_dir = _output_dir(tmp_path)
    tileset = json.loads((output_dir / "tileset.json").read_text(encoding="utf-8"))
    transform = tileset["root"]["transform"]
    original = _enu_transform(114.0, 30.0, 100.0)
    for index in range(12):
        if index in (3, 7, 11):
            continue
        assert transform[index] == pytest.approx(original[index], abs=0.0)
    assert transform[12:15] == pytest.approx(
        list(ecef_from_geographic(121.5, 31.2, 10.5)), abs=1e-6
    )
    override = ctx.result_json["summary"]["originOverride"]
    assert override["method"] == "root-transform-translation"
    assert override["lng"] == 121.5
    assert override["lat"] == 31.2
    assert override["alt"] == 10.5
    assert override["altSource"] == "param"
    assert ctx.result_json["warnings"] == []
    bbox = ctx.result_json["bbox"]
    assert bbox[0] < 121.5 < bbox[2]
    assert bbox[1] < 31.2 < bbox[3]
    assert ctx.result_json["summary"]["anchor"]["lng"] == pytest.approx(121.5, abs=1e-6)
    assert ctx.result_json["summary"]["anchor"]["lat"] == pytest.approx(31.2, abs=1e-6)
    assert ctx.result_json["summary"]["anchor"]["alt"] == pytest.approx(10.5, abs=1e-3)


def test_handler_register_as_dataset_uploads_to_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "inputs/osgb/ds")
    _install_mock_node(monkeypatch)
    repository = InMemoryRepository()
    repository.add_dataset(11, data_type="model_3d", category="model_3d", status="processing")
    storage = FakeStorage()
    params = _params(
        data_dir,
        ["inputs/osgb/ds"],
        registerAsDataset=True,
        targetDatasetId=11,
        textureFormat="original",
        maxConcurrency=1,
    )
    ctx, _progress, _event = _make_ctx(tmp_path, params, repository=repository, storage=storage)
    update = HANDLER.run(ctx)
    assert update.status == "ready"
    assert update.artifact_key == "models/11/tileset.json"
    assert update.bbox is not None and len(update.bbox) == 4
    assert update.meta_json is not None
    assert update.meta_json["toolboxTool"] == JOB_TYPE
    result = ctx.result_json
    assert result["registered"] is True
    assert result["datasetId"] == 11
    assert result["artifactKey"] == "models/11/tileset.json"
    uploaded = set(storage.directory_uploads)
    assert ("gis-models", "models/11/tileset.json") in uploaded
    assert ("gis-models", "models/11/tiles/tile_0.b3dm") in uploaded
    assert ("gis-models", "models/11/tiles/tile_1.b3dm") in uploaded
    assert all("task-meta.json" not in key for _bucket, key in uploaded)


def test_handler_origin_override_without_alt_keeps_metadata_height(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "inputs/osgb/ds")
    _install_mock_node(monkeypatch)
    params = _params(
        data_dir,
        ["inputs/osgb/ds"],
        lng=121.5,
        lat=31.2,
        textureFormat="original",
        maxConcurrency=1,
    )
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    HANDLER.run(ctx)
    output_dir = _output_dir(tmp_path)
    tileset = json.loads((output_dir / "tileset.json").read_text(encoding="utf-8"))
    assert tileset["root"]["transform"][12:15] == pytest.approx(
        list(ecef_from_geographic(121.5, 31.2, 100.0)), abs=1e-5
    )
    override = ctx.result_json["summary"]["originOverride"]
    assert override["altSource"] == "metadata-anchor"
    assert override["alt"] == pytest.approx(100.0, abs=1e-3)
    assert any("未提供 alt" in item for item in ctx.result_json["warnings"])
    # 降级告警已关闭（original + 1 并发），只剩 alt 告警
    assert len(ctx.result_json["warnings"]) == 1


def test_handler_injects_srs_when_metadata_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "inputs/osgb/ds", srs=None)
    calls = _install_mock_node(monkeypatch)
    params = _params(
        data_dir,
        ["inputs/osgb/ds"],
        sourceSrid=4547,
        textureFormat="original",
        maxConcurrency=1,
    )
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    HANDLER.run(ctx)
    assert len(calls) == 1
    args = calls[0]["args"]
    assert args[args.index("--inject-srs") + 1] == "4547"
    summary = ctx.result_json["summary"]
    assert summary["metadata"]["srsInjected"] is True
    assert summary["metadata"]["declaredSrs"] == "EPSG:4547"
    assert summary["sourceCrs"] == "EPSG:4547"
    assert any("注入" in item for item in ctx.result_json["warnings"])
    assert ctx.result_json["fileCount"] == 3


def test_handler_source_srid_mismatch_degrades_to_metadata_srs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    dataset = _write_dataset(data_dir, "inputs/osgb/ds")  # metadata 声明 EPSG:4547
    calls = _install_mock_node(monkeypatch)
    params = _params(
        data_dir,
        ["inputs/osgb/ds"],
        sourceSrid=4490,
        textureFormat="original",
        maxConcurrency=1,
    )
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    HANDLER.run(ctx)
    assert calls[0]["args"][:4] == [
        "--input",
        str(dataset),
        "--output",
        str(_output_dir(tmp_path)),
    ]
    summary = ctx.result_json["summary"]
    assert summary["sourceCrs"] == "EPSG:4547"
    assert summary["requested"]["sourceSrid"] == 4490
    assert summary["degraded"] == {
        "sourceSrid": {
            "requested": 4490,
            "effective": 4547,
            "reason": "metadata.xml 的 SRS 是 OSGB 转换器唯一地理参考，无法重投影",
        }
    }
    assert len(ctx.result_json["warnings"]) == 1
    assert "sourceSrid=EPSG:4490" in ctx.result_json["warnings"][0]
    assert "不一致" in ctx.result_json["warnings"][0]


def test_handler_explicit_flags_report_requested_and_effective(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "inputs/osgb/ds")
    _install_mock_node(monkeypatch)
    params = _params(
        data_dir,
        ["inputs/osgb/ds"],
        textureFormat="original",
        rebuildTopLod=False,
        maxConcurrency=1,
    )
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    HANDLER.run(ctx)
    result = ctx.result_json
    assert result["summary"]["rebuildTopLod"] is True
    assert result["summary"]["requested"]["rebuildTopLod"] is False
    assert list(result["summary"]["degraded"]) == ["rebuildTopLod"]
    assert result["summary"]["textureFormat"] == "original"
    assert result["summary"]["maxConcurrency"] == 1
    assert len(result["warnings"]) == 1
    assert "rebuildTopLod=false" in result["warnings"][0]


def _write_mock_output(
    output_dir: Path,
    *,
    tileset: dict[str, Any] | None = None,
    tile_files: tuple[str, ...] = ("tiles/tile_0.b3dm",),
    write_tileset: bool = True,
    srs: str = "EPSG:4547",
    text_override: str | None = None,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "tiles").mkdir(parents=True, exist_ok=True)
    for name in tile_files:
        target = output_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"fake-b3dm")
    if write_tileset:
        payload = tileset if tileset is not None else _synthetic_tileset()
        (output_dir / TILESET_FILE_NAME).write_text(
            text_override if text_override is not None else json.dumps(payload),
            encoding="utf-8",
        )


@pytest.mark.parametrize(
    ("case", "needle"),
    [
        ("empty_stdout", "未返回结果摘要"),
        ("bad_json_stdout", "不是合法 JSON"),
        ("not_ok", "ok=true"),
        ("wrong_tileset_path", "tilesetPath"),
        ("missing_tileset", "未生成 tileset.json"),
        ("bad_tileset_json", "读取输出 tileset.json 失败"),
        ("missing_content_file", "不存在"),
        ("unsafe_content_uri", "非法内容 URI"),
        ("bad_srs", "不一致"),
    ],
)
def test_handler_rejects_bad_node_output_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str, needle: str
) -> None:
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "inputs/osgb/ds")

    def fake_run(ctx: JobContext, script_name: str, args: list[str], **kwargs: Any) -> Any:
        output_dir = Path(args[list(args).index("--output") + 1])
        stdout = _default_stdout()
        b3dm = ("tiles/tile_0.b3dm",)
        if case == "empty_stdout":
            _write_mock_output(output_dir, tile_files=b3dm)
            stdout = ""
        elif case == "bad_json_stdout":
            _write_mock_output(output_dir, tile_files=b3dm)
            stdout = "not-json\n"
        elif case == "not_ok":
            _write_mock_output(output_dir, tile_files=b3dm)
            stdout = json.dumps({"ok": False, "tilesetPath": "tileset.json"}) + "\n"
        elif case == "wrong_tileset_path":
            _write_mock_output(output_dir, tile_files=b3dm)
            stdout = json.dumps({"ok": True, "tilesetPath": "other.json"}) + "\n"
        elif case == "missing_tileset":
            _write_mock_output(output_dir, write_tileset=False, tile_files=b3dm)
        elif case == "bad_tileset_json":
            _write_mock_output(output_dir, tile_files=b3dm, text_override="{not json")
        elif case == "missing_content_file":
            tileset = _synthetic_tileset()
            tileset["root"]["children"] = [tileset["root"]["children"][0]]
            _write_mock_output(output_dir, tile_files=b3dm, tileset=tileset)
            for target in (output_dir / "tiles").glob("*"):
                target.unlink()
        elif case == "unsafe_content_uri":
            tileset = _synthetic_tileset()
            tileset["root"]["children"] = [
                {
                    "boundingVolume": {"box": [0.0] * 12},
                    "geometricError": 0.0,
                    "content": {"uri": "../escape.b3dm"},
                }
            ]
            _write_mock_output(output_dir, tile_files=b3dm, tileset=tileset)
        elif case == "bad_srs":
            _write_mock_output(output_dir, tile_files=b3dm)
            stdout = _default_stdout(srs="EPSG:4548")
        return CommandResult(
            tool="node:osgb_convert.mjs",
            args=tuple(args),
            returncode=0,
            stdout=stdout,
            stderr="",
            duration_seconds=0.01,
        )

    import gis_processor.handlers.toolbox_osgb as osgb_module

    monkeypatch.setattr(osgb_module, "run_toolbox_node", fake_run)
    params = _params(data_dir, ["inputs/osgb/ds"], textureFormat="original", maxConcurrency=1)
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    with pytest.raises(HandlerError) as excinfo:
        HANDLER.run(ctx)
    assert needle in str(excinfo.value), f"{case}: {excinfo.value}"
    _assert_output_clean(tmp_path)


def test_handler_dataset_mode_allowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    _write_dataset(data_dir, "source_ds")
    archive = data_dir / "source.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted((data_dir / "source_ds").rglob("*")):
            if path.is_file():
                zf.write(path, arcname=path.relative_to(data_dir / "source_ds").as_posix())
    calls = _install_mock_node(monkeypatch)
    repository = InMemoryRepository()
    repository.add_dataset(
        9, data_type="model_3d", category="model_3d", raw_key="raw/9.zip", status="ready"
    )
    storage = FakeStorage({"raw/9.zip": archive})
    params = {
        "dataDir": str(data_dir),
        "outputDir": "outputs/tiles3d/osgb_job",
        "inputMode": "dataset",
        "sourceDatasetId": 9,
        "registerAsDataset": False,
        "textureFormat": "original",
        "maxConcurrency": 1,
    }
    ctx, _progress, _event = _make_ctx(tmp_path, params, repository=repository, storage=storage)
    HANDLER.run(ctx)
    assert len(calls) == 1
    input_dir = Path(calls[0]["args"][1])
    assert (input_dir / "metadata.xml").is_file()
    assert ctx.result_json["inputMode"] == "dataset"
    assert ctx.result_json["summary"]["tileCount"] == 2


# ----------------------------------------------------------------------
# 真实 Node 24 + 转换器：CLI 校验与错误分支
# ----------------------------------------------------------------------


def _node_env() -> dict[str, str]:
    import os

    env = dict(os.environ)
    env["TOOLBOX_NODE_MODULES"] = str(MODULES_DIR)
    env["TOOLBOX_NODE_DIR"] = str(TOOLS_DIR)
    return env


@requires_node24
def test_node_cli_direct_validation(tmp_path: Path) -> None:
    assert NODE24 is not None
    assert SCRIPT_PATH.is_file()

    def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [NODE24, str(SCRIPT_PATH), *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_node_env(),
            timeout=60,
            check=False,
        )

    helped = run_cli("--help")
    assert helped.returncode == 0
    assert "用法" in helped.stdout

    missing = run_cli()
    assert missing.returncode == 1
    assert "必须提供 --input" in missing.stderr

    data_dir = tmp_path / "data"
    dataset = _write_dataset(data_dir, "ds_ok")
    output_dir = tmp_path / "cli_out"

    unsupported = _write_dataset(data_dir, "ds_bad_srs", srs="EPSG:4326")
    result = run_cli("--input", str(unsupported), "--output", str(output_dir))
    assert result.returncode == 1
    assert "不受支持" in result.stderr
    assert "CGCS2000" in result.stderr

    no_metadata = data_dir / "ds_no_metadata"
    no_metadata.mkdir(parents=True)
    result = run_cli("--input", str(no_metadata), "--output", str(output_dir))
    assert result.returncode == 1
    assert "没有 metadata.xml" in result.stderr

    result = run_cli("--input", str(dataset), "--output", str(dataset / "out"))
    assert result.returncode == 1
    assert "不能位于" in result.stderr

    result = run_cli("--input", str(dataset))
    assert result.returncode == 1
    assert "--output" in result.stderr

    ok_meta = run_cli("--input", str(dataset), "--output", str(output_dir), "--unknown", "x")
    assert ok_meta.returncode == 1
    assert "未知参数" in ok_meta.stderr

    if _CONVERTER_INSTALLED:
        # UTF-16 metadata 会被包装器转码为 UTF-8 后交给转换器；fake osgb 仍应报解码失败，
        # 而不是“缺少 SRSOrigin/SRS”。
        utf16_dataset = data_dir / "ds_utf16"
        (utf16_dataset / "Data").mkdir(parents=True)
        (utf16_dataset / "metadata.xml").write_bytes(_metadata_text().encode("utf-16"))
        (utf16_dataset / "Data" / "Tile_0.osgb").write_bytes(b"fake-osgb")
        result = run_cli("--input", str(utf16_dataset), "--output", str(output_dir))
        assert result.returncode == 1
        assert "OSGB conversion failed" in result.stderr or "OSGB decode failed" in result.stderr
        assert "SRSOrigin" not in result.stderr


@requires_node24
def test_handler_real_node_failure_on_fake_osgb(tmp_path: Path) -> None:
    assert NODE24 is not None
    if not _CONVERTER_INSTALLED:
        pytest.skip("tools/toolbox-node/node_modules 尚未安装 @haot/osgb-converter")
    data_dir = tmp_path / "data"
    dataset = _write_dataset(data_dir, "inputs/osgb/ds")
    params = _params(
        data_dir,
        ["inputs/osgb/ds"],
        textureFormat="original",
        maxConcurrency=1,
    )
    ctx, progress, _event = _make_ctx(
        tmp_path,
        params,
        settings_overrides={
            "toolbox_node_bin": Path(NODE24),
            "toolbox_node_modules": MODULES_DIR,
        },
    )
    with pytest.raises(GdalCommandError) as excinfo:
        HANDLER.run(ctx)
    message = str(excinfo.value)
    assert "OSGB" in message
    assert "conversion failed" in message or "OSGB 转换失败" in message
    assert str(dataset).lower() in message.lower() or "Tile_0.osgb" in message
    _assert_output_clean(tmp_path)
    assert ctx.result_json == {}
    assert progress == sorted(progress)
    assert 65 not in progress  # Node 调用失败，未进入产物校验阶段

    # metadata 缺少 SRS 时通过 sourceSrid 注入后真正到达转换器（而不是被预校验拦截）
    injected = _write_dataset(data_dir, "inputs/osgb/ds_no_srs", srs=None)
    params = _params(
        data_dir,
        ["inputs/osgb/ds_no_srs"],
        sourceSrid=4547,
        textureFormat="original",
        maxConcurrency=1,
    )
    ctx, _progress, _event = _make_ctx(
        tmp_path,
        params,
        settings_overrides={
            "toolbox_node_bin": Path(NODE24),
            "toolbox_node_modules": MODULES_DIR,
        },
    )
    with pytest.raises(GdalCommandError) as excinfo:
        HANDLER.run(ctx)
    message = str(excinfo.value)
    assert "conversion failed" in message or "OSGB 转换失败" in message
    assert "缺少 <SRS>" not in message
    assert str(injected).lower() in message.lower() or "Tile_0.osgb" in message
    _assert_output_clean(tmp_path)
