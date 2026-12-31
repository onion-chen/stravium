"""工具箱基座测试：路径安全、输入物化、task-meta/result_json 与注册映射。"""

from __future__ import annotations

import json
import os
import threading
import zipfile
from pathlib import Path
from typing import Any

import pytest
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers import build_default_registry
from gis_processor.handlers.base import GdalRunner, HandlerError, JobContext
from gis_processor.handlers.toolbox_core import (
    TOOLBOX_ACTIVE_JOB_TYPES,
    TOOLBOX_JOB_TYPES,
    TOOLBOX_LEGACY_JOB_TYPES,
    expand_toolbox_inputs,
    finalize_toolbox_job,
    find_toolbox_files,
    resolve_toolbox_job,
    safe_param_path,
)
from gis_processor.models import Job, JobMessage, JobType


@pytest.fixture
def settings(tmp_path: Path) -> Any:
    return make_settings(tmp_path)


def _make_ctx(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    job_type: str = "toolbox_tiles_package",
    params: dict[str, Any],
    job_id: int = 1,
    dataset_id: int | None = None,
    task_name: str | None = "测试工具箱任务",
) -> tuple[JobContext, list[int]]:
    event = threading.Event()
    job = Job(
        id=job_id,
        dataset_id=dataset_id,
        job_type=job_type,
        queue="heavy",
        params_json=dict(params),
        task_name=task_name,
        output_dir=str(params.get("outputDir")) if params.get("outputDir") else None,
    )
    dataset = repo.dataset_state(dataset_id) if dataset_id is not None else None
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=dataset,
        settings=settings,
        repository=repo,
        storage=storage,
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress.append,
    )
    return ctx, progress


def _workspace(
    tmp_path: Path, *, input_mode: str = "workspace", register: bool = False, **extra: Any
) -> tuple[Path, dict[str, Any]]:
    data_dir = tmp_path / "data"
    (data_dir / "inputs").mkdir(parents=True, exist_ok=True)
    (data_dir / "outputs" / "tiles3d").mkdir(parents=True, exist_ok=True)
    source = data_dir / "inputs" / "sample.geojson"
    source.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    params: dict[str, Any] = {
        "dataDir": str(data_dir),
        "outputDir": "outputs/tiles3d/task_1",
        "inputMode": input_mode,
        "inputPaths": ["inputs/sample.geojson"],
        "registerAsDataset": register,
        "heightField": "height",
    }
    params.update(extra)
    return data_dir, params


def _write_outputs(output_dir: Path, files: dict[str, bytes | str]) -> None:
    for relative, content in files.items():
        target = output_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")


def test_models_job_types_cover_all_toolbox_tools() -> None:
    for name in TOOLBOX_JOB_TYPES:
        assert JobType(name).value == name
    # v1.13：控制面目录收敛为 6 组 17 个现行工具 + 6 个历史重试兜底工具。
    assert len(TOOLBOX_ACTIVE_JOB_TYPES) == 17
    assert len(TOOLBOX_LEGACY_JOB_TYPES) == 6
    assert len(TOOLBOX_JOB_TYPES) == 23
    assert set(TOOLBOX_ACTIVE_JOB_TYPES).isdisjoint(TOOLBOX_LEGACY_JOB_TYPES)
    assert set(TOOLBOX_JOB_TYPES) == set(TOOLBOX_ACTIVE_JOB_TYPES) | set(TOOLBOX_LEGACY_JOB_TYPES)


def test_retired_imagery_tools_are_legacy_only_and_still_registered() -> None:
    retired = {
        "toolbox_imagery_mosaic",
        "toolbox_imagery_clip",
        "toolbox_imagery_nodata",
    }
    # 三个旧影像工具已从现行目录下线，仅作为历史任务重试兜底保留。
    assert retired.isdisjoint(TOOLBOX_ACTIVE_JOB_TYPES)
    assert "toolbox_imagery_tiles" in TOOLBOX_ACTIVE_JOB_TYPES
    assert set(TOOLBOX_LEGACY_JOB_TYPES) == {
        "toolbox_imagery_process",
        "toolbox_imagery_mosaic",
        "toolbox_imagery_clip",
        "toolbox_imagery_nodata",
        "toolbox_3dtiles_process",
        "toolbox_format_reproject",
    }
    assert retired <= set(TOOLBOX_LEGACY_JOB_TYPES)

    registry = build_default_registry()
    job_types = set(registry.job_types())
    assert len(job_types) == 41
    assert set(TOOLBOX_JOB_TYPES) <= job_types
    assert set(TOOLBOX_LEGACY_JOB_TYPES) <= job_types
    # 废弃 Handler 仍在默认注册表内，历史任务重试可执行。
    assert retired <= job_types


def test_resolve_toolbox_job_parses_workspace_and_tool_params(
    settings: Any, tmp_path: Path
) -> None:
    data_dir, params = _workspace(tmp_path)
    repo, storage = InMemoryRepository(), FakeStorage()
    ctx, _ = _make_ctx(settings, repo, storage, params=params)
    tb = resolve_toolbox_job(ctx)
    assert tb.data_dir == data_dir.resolve()
    assert tb.output_dir == (data_dir / "outputs" / "tiles3d" / "task_1").resolve()
    assert tb.output_dir.is_dir()
    assert tb.output_dir_rel == "outputs/tiles3d/task_1"
    assert tb.input_mode == "workspace"
    assert tb.input_paths == ("inputs/sample.geojson",)
    assert tb.inputs == ((data_dir / "inputs" / "sample.geojson").resolve(),)
    assert tb.register_as_dataset is False
    assert tb.target_dataset is None
    assert tb.task_name == "测试工具箱任务"
    assert tb.tool_params == {"heightField": "height"}
    assert "dataDir" not in tb.tool_params
    assert tb.input_records == (
        {"source": "workspace", "path": "inputs/sample.geojson", "kind": "file"},
    )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("outputDir", "../escape", "上级跳转"),
        ("outputDir", "/absolute/out", "绝对路径"),
        ("outputDir", "C:/absolute/out", "绝对路径"),
        ("outputDir", "outputs\\bad", "反斜杠"),
        ("outputDir", "outputs/../escape", "上级跳转"),
        ("outputDir", "outputs/vsicurl/http://evil", "虚拟路径"),
        ("outputDir", "", "不能为空"),
        ("outputDir", 123, "必须是字符串"),
        ("inputPaths", ["../outside.geojson"], "上级跳转"),
        ("inputPaths", ["/etc/passwd"], "绝对路径"),
        ("inputPaths", ["inputs\\sample.geojson"], "反斜杠"),
        ("inputPaths", ["inputs/vsis3/bucket/key"], "虚拟路径"),
        ("inputPaths", [], "非空"),
        ("inputPaths", ["inputs/missing.geojson"], "不存在"),
        ("inputMode", "other", "workspace 或 dataset"),
        ("registerAsDataset", "true", "布尔值"),
        ("sourceDatasetId", -1, "正整数"),
        ("dataDir", "relative/data", "绝对路径"),
        ("dataDir", "/tmp/../x", "上级跳转"),
    ],
)
def test_resolve_rejects_illegal_paths_and_params(
    settings: Any,
    tmp_path: Path,
    field: str,
    value: Any,
    message: str,
) -> None:
    _, params = _workspace(tmp_path)
    params[field] = value
    repo, storage = InMemoryRepository(), FakeStorage()
    ctx, _ = _make_ctx(settings, repo, storage, params=params)
    with pytest.raises(HandlerError) as excinfo:
        resolve_toolbox_job(ctx)
    assert message in str(excinfo.value)


def test_output_dir_existing_file_rejected(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path)
    target = data_dir / "outputs" / "tiles3d" / "occupied"
    target.write_text("file", encoding="utf-8")
    params["outputDir"] = "outputs/tiles3d/occupied"
    ctx, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    with pytest.raises(HandlerError, match="不是文件夹"):
        resolve_toolbox_job(ctx)


def test_symlink_escape_rejected_for_input_and_output(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    link = data_dir / "inputs" / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境无法创建符号链接")
    ctx, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    params["inputPaths"] = ["inputs/link/secret.txt"]
    with pytest.raises(HandlerError, match="符号链接"):
        resolve_toolbox_job(ctx)
    params2 = dict(params)
    params2["inputPaths"] = ["inputs/sample.geojson"]
    params2["outputDir"] = "outputs/link/out"
    os.symlink(outside, data_dir / "outputs" / "link", target_is_directory=True)
    ctx2, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params2)
    with pytest.raises(HandlerError, match="符号链接"):
        resolve_toolbox_job(ctx2)


def test_safe_param_path_checks_inside_data_dir(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path)
    clip = data_dir / "inputs" / "clip.geojson"
    clip.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    ctx, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    tb = resolve_toolbox_job(ctx)
    assert safe_param_path(tb, "inputs/clip.geojson", label="clipGeoJsonPath") == clip.resolve()
    with pytest.raises(HandlerError):
        safe_param_path(tb, "../outside.geojson", label="clipGeoJsonPath")
    with pytest.raises(HandlerError, match="不存在"):
        safe_param_path(tb, "inputs/missing.geojson", label="clipGeoJsonPath")


def test_expand_toolbox_inputs_extracts_zip_safely(settings: Any, tmp_path: Path) -> None:
    data_dir, params = _workspace(tmp_path)
    archive = data_dir / "inputs" / "bundle.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("folder/a.txt", "hello")
        zf.writestr("folder/b.txt", "world")
    params["inputPaths"] = ["inputs/bundle.zip", "inputs/sample.geojson"]
    ctx, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    tb = resolve_toolbox_job(ctx)
    roots = expand_toolbox_inputs(ctx, tb)
    assert len(roots) == 2
    assert roots[0].is_dir()
    assert (roots[0] / "folder" / "a.txt").read_text(encoding="utf-8") == "hello"
    assert roots[1].name == "sample.geojson"


def test_find_toolbox_files_prefers_name_and_ignores_hidden(
    tmp_path: Path,
) -> None:
    root = tmp_path / "inputs"
    (root / "a").mkdir(parents=True)
    (root / "__MACOSX").mkdir()
    (root / ".hidden").mkdir()
    (root / "z.shp").write_text("x", encoding="utf-8")
    (root / "a" / "model.OBJ").write_text("o", encoding="utf-8")
    (root / "a" / "other.obj").write_text("o", encoding="utf-8")
    (root / "__MACOSX" / "ignored.obj").write_text("o", encoding="utf-8")
    (root / ".hidden" / "ignored.obj").write_text("o", encoding="utf-8")
    found = find_toolbox_files([root], [".obj", "shp"])
    assert [path.name for path in found] == ["z.shp", "model.OBJ", "other.obj"]
    preferred = find_toolbox_files([root], ["obj"], prefer_name="other.obj")
    assert preferred[0].name == "other.obj"


def test_finalize_non_register_writes_meta_and_result(settings: Any, tmp_path: Path) -> None:
    _data_dir, params = _workspace(tmp_path)
    repo, storage = InMemoryRepository(), FakeStorage()
    ctx, progress = _make_ctx(
        settings, repo, storage, job_type="toolbox_white_model_3dtiles", params=params
    )
    tb = resolve_toolbox_job(ctx)
    _write_outputs(
        tb.output_dir,
        {
            "tileset.json": '{"asset":{"version":"1.1"}}',
            "tiles/0.b3dm": b"b3dm",
        },
    )
    before = time_snapshot()
    update = finalize_toolbox_job(
        ctx,
        tb,
        summary={"featureCount": 2, "tileCount": 1},
        bbox=(116.0, 39.0, 117.0, 40.0),
        srid=4326,
        warnings=["示例告警"],
    )
    assert time_snapshot() >= before
    assert not update.has_updates()
    assert update.status is None
    meta = json.loads((tb.output_dir / "task-meta.json").read_text(encoding="utf-8"))
    result = ctx.result_json
    assert result["success"] is True
    assert result["schemaVersion"] == "1.0"
    assert result["jobId"] == 1
    assert result["toolType"] == "toolbox_white_model_3dtiles"
    assert result["taskName"] == "测试工具箱任务"
    assert result["outputDir"] == "outputs/tiles3d/task_1"
    assert result["inputMode"] == "workspace"
    assert result["srid"] == 4326
    assert result["bbox"] == [116.0, 39.0, 117.0, 40.0]
    assert result["files"] == [
        {"path": "tiles/0.b3dm", "size": 4},
        {"path": "tileset.json", "size": 27},
    ]
    assert result["fileCount"] == 2
    assert result["totalBytes"] == 31
    assert result["taskMeta"] == "task-meta.json"
    assert result["registered"] is False
    assert result["datasetId"] is None
    assert result["artifactKey"] is None
    assert result["bucket"] is None
    assert result["prefix"] is None
    assert result["summary"] == {"featureCount": 2, "tileCount": 1}
    assert result["warnings"] == ["示例告警"]
    assert result["durationMs"] >= 0
    assert result["generatedAt"].endswith("Z")
    # task-meta.json 与 result_json 核心字段对齐，并额外包含输入/参数/坐标系。
    for key, value in result.items():
        assert meta[key] == value
    assert meta["inputs"] == [
        {"source": "workspace", "path": "inputs/sample.geojson", "kind": "file"}
    ]
    assert meta["parameters"] == {"heightField": "height"}
    assert meta["coordinateSystem"] == {"srid": 4326, "bboxSrid": 4326}
    assert not storage.directory_upload_calls
    assert progress[-1] <= 99


def time_snapshot() -> int:
    import time

    return int(time.time() * 1000)


def test_finalize_empty_output_rejected(settings: Any, tmp_path: Path) -> None:
    _, params = _workspace(tmp_path)
    ctx, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    tb = resolve_toolbox_job(ctx)
    with pytest.raises(HandlerError, match="未产生任何产物"):
        finalize_toolbox_job(ctx, tb)


def test_finalize_rejects_invalid_bbox_and_srid(settings: Any, tmp_path: Path) -> None:
    _, params = _workspace(tmp_path)
    ctx, _ = _make_ctx(settings, InMemoryRepository(), FakeStorage(), params=params)
    tb = resolve_toolbox_job(ctx)
    _write_outputs(tb.output_dir, {"a.txt": "x"})
    with pytest.raises(HandlerError, match="bbox"):
        finalize_toolbox_job(ctx, tb, bbox=(200.0, 0.0, 201.0, 1.0), srid=4326)
    with pytest.raises(HandlerError, match="srid"):
        finalize_toolbox_job(ctx, tb, bbox=(0.0, 0.0, 1.0, 1.0), srid=True)
    with pytest.raises(HandlerError, match="NaN"):
        finalize_toolbox_job(ctx, tb, summary={"value": float("nan")})


def _register_ctx(
    settings: Any,
    tmp_path: Path,
    *,
    category: str,
    job_type: str,
    target_id: int = 20,
) -> tuple[JobContext, InMemoryRepository, FakeStorage]:
    _data_dir, params = _workspace(tmp_path, register=True, targetDatasetId=target_id)
    repo, storage = InMemoryRepository(), FakeStorage()
    repo.add_dataset(target_id, category=category, status="processing")
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        job_type=job_type,
        params=params,
        job_id=7,
        dataset_id=target_id,
    )
    return ctx, repo, storage


def test_register_model_tileset_uploads_to_models_prefix(settings: Any, tmp_path: Path) -> None:
    ctx, repo, storage = _register_ctx(
        settings,
        tmp_path,
        category="model_3d",
        job_type="toolbox_model_to_3dtiles",
    )
    tb = resolve_toolbox_job(ctx)
    _write_outputs(
        tb.output_dir,
        {"tileset.json": '{"asset":{"version":"1.1"}}', "model.glb": b"glb"},
    )
    update = finalize_toolbox_job(
        ctx, tb, summary={"vertexCount": 3}, bbox=(1.0, 2.0, 3.0, 4.0), srid=4326
    )
    assert update.status == "ready"
    assert update.artifact_key == "models/20/tileset.json"
    assert update.srid == 4326
    assert update.bbox == (1.0, 2.0, 3.0, 4.0)
    assert update.meta_json["generator"] == "toolbox_model_to_3dtiles"
    assert update.meta_json["artifactKey"] == "models/20/tileset.json"
    calls = storage.directory_upload_calls
    assert len(calls) == 1
    assert calls[0]["bucket"] == "gis-models"
    assert calls[0]["prefix"] == "models/20"
    assert set(calls[0]["keys"]) == {"models/20/model.glb", "models/20/tileset.json"}
    result = ctx.result_json
    assert result["registered"] is True
    assert result["datasetId"] == 20
    assert result["artifactKey"] == "models/20/tileset.json"
    assert result["bucket"] == "gis-models"
    assert result["prefix"] == "models/20"
    assert "task-meta.json" not in {key.rsplit("/", 1)[-1] for key in calls[0]["keys"]}
    # task-meta 不应随产物上传，但本地必须存在且字段与 result 对齐。
    assert (tb.output_dir / "task-meta.json").is_file()
    meta = json.loads((tb.output_dir / "task-meta.json").read_text(encoding="utf-8"))
    assert meta["registered"] is True
    assert meta["datasetId"] == 20
    assert meta["files"] == result["files"]
    assert repo.dataset_state(20).status == "processing"  # finalize 不直接写库


def test_register_terrain_tiles_uses_terrain_prefix(settings: Any, tmp_path: Path) -> None:
    ctx, _, storage = _register_ctx(
        settings,
        tmp_path,
        category="terrain",
        job_type="toolbox_terrain_tiles",
    )
    tb = resolve_toolbox_job(ctx)
    _write_outputs(
        tb.output_dir,
        {"layer.json": '{"format":"quantized-mesh-1.0"}', "0/0/0.terrain": b"gz"},
    )
    update = finalize_toolbox_job(ctx, tb, bbox=(1.0, 2.0, 3.0, 4.0), srid=3857)
    assert update.artifact_key == "terrain/20"
    assert storage.directory_upload_calls[0]["bucket"] == "gis-terrain"
    assert storage.directory_upload_calls[0]["prefix"] == "terrain/20"
    assert ctx.result_json["bucket"] == "gis-terrain"
    assert ctx.result_json["prefix"] == "terrain/20"


def test_register_imagery_tiles_uses_cog_tiles_prefix(settings: Any, tmp_path: Path) -> None:
    ctx, _, storage = _register_ctx(
        settings,
        tmp_path,
        category="imagery",
        job_type="toolbox_imagery_process",
    )
    tb = resolve_toolbox_job(ctx)
    _write_outputs(
        tb.output_dir,
        {
            "0/0/0.png": b"png",
            "1/0/0.png": b"png",
            "metadata.json": '{"scheme":"xyz"}',
        },
    )
    update = finalize_toolbox_job(ctx, tb, bbox=(1.0, 2.0, 3.0, 4.0), srid=3857)
    assert update.artifact_key == "tiles/20"
    assert storage.directory_upload_calls[0]["bucket"] == "gis-cog"
    assert storage.directory_upload_calls[0]["prefix"] == "tiles/20"
    assert "tiles/20/0/0/0.png" in storage.directory_upload_calls[0]["keys"]


def test_register_single_geotiff_uploads_cog(settings: Any, tmp_path: Path) -> None:
    ctx, _, storage = _register_ctx(
        settings,
        tmp_path,
        category="imagery",
        job_type="toolbox_imagery_process",
    )
    tb = resolve_toolbox_job(ctx)
    _write_outputs(tb.output_dir, {"result.tif": b"II*\x00tiff"})
    update = finalize_toolbox_job(
        ctx, tb, bbox=(1.0, 2.0, 3.0, 4.0), srid=4326, primary_file="result.tif"
    )
    assert update.artifact_key == "cog/20.tif"
    assert "cog/20.tif" in storage.uploaded
    assert not storage.directory_upload_calls
    assert ctx.result_json["artifactKey"] == "cog/20.tif"
    assert ctx.result_json["bucket"] == "gis-cog"
    assert ctx.result_json["prefix"] == "cog/20"


def test_register_vector_package_uploads_all_files(settings: Any, tmp_path: Path) -> None:
    ctx, _, storage = _register_ctx(
        settings,
        tmp_path,
        category="vector",
        job_type="toolbox_vector_tiles",
    )
    tb = resolve_toolbox_job(ctx)
    _write_outputs(
        tb.output_dir,
        {
            "result.gpkg": b"gpkg",
            "metadata.json": '{"crs":"EPSG:4490"}',
        },
    )
    update = finalize_toolbox_job(
        ctx,
        tb,
        bbox=(1.0, 2.0, 3.0, 4.0),
        srid=4490,
        primary_file="result.gpkg",
    )
    assert update.artifact_key == "toolbox/20/result.gpkg"
    call = storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-cog"
    assert call["prefix"] == "toolbox/20"
    assert set(call["keys"]) == {
        "toolbox/20/metadata.json",
        "toolbox/20/result.gpkg",
    }


def test_register_multifile_without_primary_uses_prefix_artifact(
    settings: Any, tmp_path: Path
) -> None:
    ctx, _, _ = _register_ctx(
        settings,
        tmp_path,
        category="vector",
        job_type="toolbox_format_reproject",
    )
    tb = resolve_toolbox_job(ctx)
    _write_outputs(tb.output_dir, {"a.gpkg": b"a", "b.gpkg": b"b"})
    update = finalize_toolbox_job(ctx, tb, bbox=(1.0, 2.0, 3.0, 4.0), srid=4490)
    assert update.artifact_key == "toolbox/20"


def test_upload_receipt_mismatch_fails(
    settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, _, storage = _register_ctx(
        settings,
        tmp_path,
        category="model_3d",
        job_type="toolbox_model_to_3dtiles",
    )
    tb = resolve_toolbox_job(ctx)
    _write_outputs(tb.output_dir, {"tileset.json": "{}"})
    original = storage.upload_directory

    def broken(*args: Any, **kwargs: Any) -> Any:
        result = original(*args, **kwargs)
        from dataclasses import replace

        return replace(result, file_count=result.file_count + 1)

    monkeypatch.setattr(storage, "upload_directory", broken)
    with pytest.raises(HandlerError, match="回执"):
        finalize_toolbox_job(ctx, tb, srid=4326)
    assert not ctx.result_json


def test_register_requires_existing_target_dataset(settings: Any, tmp_path: Path) -> None:
    _, params = _workspace(tmp_path, register=True, targetDatasetId=99)
    repo, storage = InMemoryRepository(), FakeStorage()
    ctx, _ = _make_ctx(settings, repo, storage, params=params, dataset_id=None)
    with pytest.raises(HandlerError, match="目标数据集不存在"):
        resolve_toolbox_job(ctx)


def test_dataset_mode_downloads_raw_and_never_updates_source(settings: Any, tmp_path: Path) -> None:
    _data_dir, params = _workspace(tmp_path, input_mode="dataset")
    params["inputPaths"] = []
    params["sourceDatasetId"] = 5
    params["registerAsDataset"] = False
    source_file = tmp_path / "source.geojson"
    source_file.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    repo, storage = (
        InMemoryRepository(),
        FakeStorage(raw_files={"raw/vector/source.geojson": source_file}),
    )
    repo.add_dataset(
        5,
        category="vector",
        raw_key="raw/vector/source.geojson",
        status="ready",
    )
    ctx, _ = _make_ctx(
        settings, repo, storage, params=params, dataset_id=5, job_type="toolbox_vector_tiles"
    )
    tb = resolve_toolbox_job(ctx)
    assert tb.input_mode == "dataset"
    assert tb.source_dataset is not None and tb.source_dataset.id == 5
    assert tb.target_dataset is None
    assert len(tb.inputs) == 1
    assert tb.inputs[0].name == "raw.geojson"
    assert tb.inputs[0].read_text(encoding="utf-8").startswith("{")
    assert tb.input_records[0]["source"] == "dataset"
    assert tb.input_records[0]["datasetId"] == 5
    _write_outputs(tb.output_dir, {"result.gpkg": b"gpkg"})
    update = finalize_toolbox_job(ctx, tb, srid=4326)
    assert not update.has_updates()
    assert storage.directory_upload_calls == []
    assert repo.dataset_state(5).status == "ready"


def test_dataset_mode_artifact_fallback_downloads_tileset_package(
    settings: Any, tmp_path: Path
) -> None:
    _, params = _workspace(tmp_path, input_mode="dataset")
    params["inputPaths"] = []
    params["sourceDatasetId"] = 6
    params["registerAsDataset"] = False
    repo, storage = InMemoryRepository(), FakeStorage()
    repo.add_dataset(
        6,
        category="model_3d",
        raw_key="raw/model_3d/missing.zip",
        cog_key="models/6/tileset.json",
        status="ready",
    )
    storage.seed_object("gis-models", "models/6/tileset.json", b'{"asset":{"version":"1.1"}}')
    storage.seed_object("gis-models", "models/6/model.glb", b"glb")
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        params=params,
        dataset_id=6,
        job_type="toolbox_3dtiles_transform",
    )
    tb = resolve_toolbox_job(ctx)
    assert len(tb.inputs) == 1
    assert tb.inputs[0].is_dir()
    assert (tb.inputs[0] / "tileset.json").is_file()
    assert (tb.inputs[0] / "model.glb").is_file()


def test_dataset_mode_vector_table_export_fallback(settings: Any, tmp_path: Path) -> None:
    _data_dir, params = _workspace(tmp_path, input_mode="dataset")
    params["inputPaths"] = []
    params["sourceDatasetId"] = 9
    params["registerAsDataset"] = False
    repo, storage = InMemoryRepository(), FakeStorage()
    repo.add_dataset(
        9,
        category="vector",
        raw_key=None,
        table_name="gis_data.layer_9",
        status="ready",
    )
    repo.vector_features["gis_data.layer_9"] = [
        {
            "geometry": {"type": "Point", "coordinates": [116.0, 39.0]},
            "properties": {"name": "A", "height": 12},
        }
    ]
    ctx, _ = _make_ctx(
        settings, repo, storage, params=params, dataset_id=9, job_type="toolbox_white_model_3dtiles"
    )
    tb = resolve_toolbox_job(ctx)
    assert tb.inputs[0].name == "export.geojson"
    payload = json.loads(tb.inputs[0].read_text(encoding="utf-8"))
    assert payload["features"][0]["properties"]["height"] == 12


def test_dataset_mode_source_not_ready_rejected(settings: Any, tmp_path: Path) -> None:
    _, params = _workspace(tmp_path, input_mode="dataset")
    params["inputPaths"] = []
    params["sourceDatasetId"] = 8
    repo, storage = InMemoryRepository(), FakeStorage()
    repo.add_dataset(8, category="vector", raw_key="raw/v.zip", status="processing")
    ctx, _ = _make_ctx(settings, repo, storage, params=params, job_type="toolbox_vector_tiles")
    with pytest.raises(HandlerError, match="尚未就绪"):
        resolve_toolbox_job(ctx)


def test_toolbox_job_lifecycle_without_dataset() -> None:
    repo = InMemoryRepository()
    repo.add_job(
        3,
        dataset_id=None,
        job_type="toolbox_tiles_package",
        queue="heavy",
        params_json={
            "dataDir": "D:/data",
            "outputDir": "outputs/postprocess/task_3",
            "inputMode": "workspace",
            "inputPaths": ["inputs/a.zip"],
            "registerAsDataset": False,
        },
    )
    claim = repo.claim_next_job(
        worker_id="test-worker",
        queues=["heavy"],
        max_retries=3,
        lease_ttl_seconds=30,
    )
    assert claim is not None and claim.outcome.value == "claimed"
    assert claim.job is not None and claim.job.dataset_id is None
    assert claim.dataset is None
    assert repo.complete_job_success(
        3,
        worker_id="test-worker",
        attempt=1,
        dataset_update=_empty_update(),
        result_json={"success": True, "toolType": "toolbox_tiles_package"},
    )
    assert repo.job_state(3).status == "succeeded"
    assert repo.job_result(3) == {"success": True, "toolType": "toolbox_tiles_package"}


def _empty_update() -> Any:
    from gis_processor.models import DatasetUpdate

    return DatasetUpdate()


def test_toolbox_failure_only_marks_registered_target_dataset() -> None:
    repo = InMemoryRepository()
    repo.add_dataset(5, category="vector", raw_key="raw/v.zip", status="ready")
    repo.add_dataset(20, category="model_3d", raw_key="toolbox/out", status="processing")
    repo.add_job(
        1,
        dataset_id=5,
        job_type="toolbox_vector_tiles",
        queue="heavy",
        params_json={
            "dataDir": "D:/data",
            "outputDir": "outputs/vector/t",
            "inputMode": "dataset",
            "inputPaths": [],
            "registerAsDataset": False,
            "sourceDatasetId": 5,
        },
    )
    repo.add_job(
        2,
        dataset_id=20,
        job_type="toolbox_model_to_3dtiles",
        queue="heavy",
        params_json={
            "dataDir": "D:/data",
            "outputDir": "outputs/tiles3d/t",
            "inputMode": "workspace",
            "inputPaths": ["inputs/m.obj"],
            "registerAsDataset": True,
            "targetDatasetId": 20,
        },
    )
    for _ in range(2):
        claim = repo.claim_next_job(
            worker_id="w", queues=["heavy"], max_retries=1, lease_ttl_seconds=30
        )
        assert claim is not None and claim.job is not None
        outcome = repo.fail_job(
            claim.job.id,
            worker_id="w",
            attempt=claim.job.retry_count,
            error_message="boom",
            max_retries=1,
        )
        assert outcome.value == "exhausted"
    assert repo.job_state(1).status == "failed"
    assert repo.job_state(2).status == "failed"
    assert repo.dataset_state(5).status == "ready"  # 源数据集只读
    assert repo.dataset_state(20).status == "failed"
    assert repo.dataset_state(20).meta_json["toolboxError"] == "boom"


def test_job_message_allows_null_dataset_only_for_toolbox() -> None:
    message = JobMessage.from_dict(
        {"jobId": 5, "datasetId": None, "jobType": "toolbox_tiles_package", "traceId": "t"}
    )
    assert message.dataset_id is None
    assert message.to_dict() == {
        "jobId": 5,
        "datasetId": None,
        "jobType": "toolbox_tiles_package",
        "traceId": "t",
    }
    with pytest.raises(ValueError):
        JobMessage.from_dict({"jobId": 5, "datasetId": None, "jobType": "probe"})
    with pytest.raises(ValueError):
        JobMessage.from_dict({"jobId": 5, "datasetId": 0, "jobType": "toolbox_tiles_package"})
