"""``build_imagery_tiles`` 单元测试：参数校验、COG/raw 下载、GDAL 切片回退、上传与回写。"""

from __future__ import annotations

import struct
import threading
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository, create_geotiff

from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.build_imagery_tiles import BuildImageryTilesHandler
from gis_processor.metrics import Metrics
from gis_processor.models import Job, JobMessage
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

_BBOX = (116.0, 39.0, 118.0, 40.0)
_RAW_KEY = "raw/imagery/imagery-src.tif"
_COG_KEY = "cog/10.tif"


@pytest.fixture
def settings(gdal_settings: Any) -> Any:
    return gdal_settings


def _make_source(settings: Any, tmp_path: Path, *, bands: int = 3) -> Path:
    return create_geotiff(
        settings.gdal_bin_dir,
        tmp_path / "source_imagery.tif",
        width=64,
        height=64,
        bands=bands,
        bounds=(116.0, 40.0, 118.0, 39.0),
    )


def _setup(
    *,
    raw_key: str | None = _RAW_KEY,
    cog_key: str | None = None,
    source_bbox: tuple[float, float, float, float] | None = _BBOX,
    source_category: str = "imagery",
    target_category: str = "imagery",
) -> tuple[InMemoryRepository, FakeStorage, int, int]:
    repo = InMemoryRepository()
    storage = FakeStorage()
    repo.add_dataset(
        10,
        category=source_category,
        raw_key=raw_key,
        cog_key=cog_key,
        status="ready",
        srid=4326,
        bbox=source_bbox,
    )
    repo.add_dataset(
        20,
        category=target_category,
        raw_key=raw_key or "raw/imagery/derived.tif",
        status="processing",
        srid=4326,
        bbox=source_bbox,
    )
    if raw_key is None:
        repo.datasets[10].raw_key = None
    return repo, storage, 10, 20


def _default_params(**overrides: Any) -> dict[str, Any]:
    params: dict[str, Any] = {
        "sourceDatasetId": 10,
        "targetDatasetId": 20,
        "minZoom": 0,
        "maxZoom": 2,
        "format": "png",
        "tileSize": 256,
        "resampling": "bilinear",
    }
    params.update(overrides)
    return params


def _make_context(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    job_id: int = 1,
    target_id: int = 20,
    params: dict[str, Any] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[JobContext, list[int]]:
    event = cancel_event or threading.Event()
    job = Job(
        id=job_id,
        dataset_id=target_id,
        job_type="build_imagery_tiles",
        queue="heavy",
        params_json=_default_params(**(params or {})),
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


def _run_worker(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    job_id: int = 1,
    target_id: int = 20,
    params: dict[str, Any] | None = None,
) -> JobOutcome:
    repo.add_job(
        job_id,
        dataset_id=target_id,
        job_type="build_imagery_tiles",
        queue="heavy",
        params_json=_default_params(**(params or {})),
    )
    registry = HandlerRegistry()
    registry.register(BuildImageryTilesHandler())
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )
    return processor.handle_message(
        JobMessage(
            job_id=job_id,
            dataset_id=target_id,
            job_type="build_imagery_tiles",
            trace_id="trace-imagery-tiles",
        ),
        queue="heavy",
    )


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def test_worker_pipeline_generates_png_xyz_tiles_and_writes_target(
    settings: Any, tmp_path: Path
) -> None:
    repo, storage, source_id, target_id = _setup()
    source = _make_source(settings, tmp_path)
    storage.raw_files[_RAW_KEY] = source
    outcome = _run_worker(settings, repo, storage, job_id=1, target_id=target_id)
    assert outcome == JobOutcome.SUCCEEDED

    target = repo.dataset_state(target_id)
    assert target.status == "ready"
    assert target.artifact_key == f"tiles/{target_id}"
    assert target.bbox == pytest.approx(_BBOX)
    meta = target.meta_json
    assert meta["kind"] == "imagery_tiles"
    assert meta["generator"] == "build_imagery_tiles"
    assert meta["format"] == "png" and meta["tileFormat"] == "png"
    assert meta["minZoom"] == 0 and meta["maxZoom"] == 2
    assert meta["tileSize"] == 256 and meta["resampling"] == "bilinear"
    assert meta["tileScheme"] == "xyz" and meta["tileMatrixSet"] == "EPSG:3857"
    assert meta["sourceDatasetId"] == source_id and meta["targetDatasetId"] == target_id
    assert meta["sourceKey"] == _RAW_KEY and meta["sourceFrom"] == "raw"
    assert meta["artifactKey"] == f"tiles/{target_id}"
    assert meta["tileCount"] == meta["fileCount"] == sum(meta["tileCountByZoom"].values())
    assert meta["tileCount"] == 3
    assert meta["tileCountByZoom"] == {"0": 1, "1": 1, "2": 1}
    assert meta["engine"] == "gdalwarp"  # 本地 vcpkg GDAL 无 gdal2tiles，走回退

    calls = storage.directory_upload_calls
    assert len(calls) == 1
    call = calls[0]
    assert call["bucket"] == "gis-cog"
    assert call["prefix"] == f"tiles/{target_id}"
    expected_keys = {
        f"tiles/{target_id}/0/0/0.png",
        f"tiles/{target_id}/1/1/0.png",
        f"tiles/{target_id}/2/3/1.png",
    }
    assert set(call["keys"]) == expected_keys
    assert set(storage.directory_uploads) == {("gis-cog", key) for key in expected_keys}
    total_bytes = 0
    for key in expected_keys:
        data = storage.directory_uploads[("gis-cog", key)]
        total_bytes += len(data)
        assert _png_size(data) == (256, 256)
    assert meta["totalBytes"] == total_bytes > 0

    source_after = repo.dataset_state(source_id)
    assert source_after.status == "ready" and source_after.artifact_key is None
    job_state = repo.job_state(1)
    assert job_state.status == "succeeded" and job_state.progress == 100
    assert job_state.started_at is not None and job_state.finished_at is not None
    # Worker 清理任务目录
    assert not (settings.work_dir / "job_1").exists()


def test_cog_source_preferred_over_raw(settings: Any, tmp_path: Path) -> None:
    repo, storage, _source_id, target_id = _setup(raw_key=_RAW_KEY, cog_key=_COG_KEY)
    source = _make_source(settings, tmp_path)
    storage.cog_files[_COG_KEY] = source
    ctx, _ = _make_context(settings, repo, storage, params={"minZoom": 0, "maxZoom": 0})
    update = BuildImageryTilesHandler().run(ctx)
    assert update.status == "ready"
    assert update.artifact_key == f"tiles/{target_id}"
    meta = update.meta_json or {}
    assert meta["sourceFrom"] == "cog" and meta["sourceKey"] == _COG_KEY
    assert storage.cog_download_requests == [_COG_KEY]
    assert not storage.download_requests
    assert meta["tileCount"] == 1 and meta["tileCountByZoom"] == {"0": 1}
    assert meta["bbox"] == list(_BBOX)


def test_cog_failure_falls_back_to_raw_with_warning(settings: Any, tmp_path: Path) -> None:
    repo, storage, _source_id, _target_id = _setup(raw_key=_RAW_KEY, cog_key=_COG_KEY)
    storage.raw_files[_RAW_KEY] = _make_source(settings, tmp_path)
    ctx, _ = _make_context(settings, repo, storage, params={"minZoom": 0, "maxZoom": 0})
    update = BuildImageryTilesHandler().run(ctx)
    meta = update.meta_json or {}
    assert meta["sourceFrom"] == "raw"
    assert meta["warnings"] and any("gis-cog" in warning for warning in meta["warnings"])
    assert storage.cog_download_requests == [_COG_KEY]
    assert storage.download_requests == [_RAW_KEY]


@pytest.mark.parametrize(
    ("image_format", "extension", "magic"),
    [
        ("jpg", "jpg", b"\xff\xd8\xff"),
        ("webp", "webp", b"RIFF"),
    ],
)
def test_jpg_and_webp_formats_with_tile_size_512(
    settings: Any, tmp_path: Path, image_format: str, extension: str, magic: bytes
) -> None:
    repo, storage, _source_id, _target_id = _setup()
    storage.raw_files[_RAW_KEY] = _make_source(settings, tmp_path)
    ctx, progress = _make_context(
        settings,
        repo,
        storage,
        params={
            "minZoom": 0,
            "maxZoom": 1,
            "format": image_format,
            "tileSize": 512,
            "resampling": "nearest",
        },
    )
    update = BuildImageryTilesHandler().run(ctx)
    meta = update.meta_json or {}
    assert meta["format"] == image_format
    assert meta["tileSize"] == 512 and meta["resampling"] == "nearest"
    keys = [key for (bucket, key) in storage.directory_uploads if bucket == "gis-cog"]
    assert len(keys) == meta["tileCount"] == 2
    assert all(key.endswith(f".{extension}") for key in keys)
    for key in keys:
        data = storage.directory_uploads[("gis-cog", key)]
        assert data.startswith(magic)
        if extension == "webp":
            assert data[8:12] == b"WEBP"
    assert progress[-1] >= 96


def test_resampling_cubic_and_bounds_inset(settings: Any, tmp_path: Path) -> None:
    # 影像实际范围比数据集 bbox 略小；切片仍应按数据集 bbox 生成。
    repo, storage, _source_id, _target_id = _setup(source_bbox=(116.0, 39.0, 118.0, 40.0))
    source = create_geotiff(
        settings.gdal_bin_dir,
        tmp_path / "inset.tif",
        width=32,
        height=32,
        bands=1,
        bounds=(116.2, 39.8, 117.8, 39.2),
    )
    storage.raw_files[_RAW_KEY] = source
    ctx, _ = _make_context(
        settings,
        repo,
        storage,
        params={"minZoom": 0, "maxZoom": 1, "resampling": "cubic", "format": "png"},
    )
    update = BuildImageryTilesHandler().run(ctx)
    meta = update.meta_json or {}
    assert meta["resampling"] == "cubic" and meta["tileCount"] == 2
    assert meta["bbox"] == [116.0, 39.0, 118.0, 40.0]


def test_bbox_falls_back_to_gdalinfo_wgs84_extent(settings: Any, tmp_path: Path) -> None:
    repo, storage, _source_id, _target_id = _setup(source_bbox=None)
    storage.raw_files[_RAW_KEY] = _make_source(settings, tmp_path)
    ctx, _ = _make_context(settings, repo, storage, params={"minZoom": 0, "maxZoom": 0})
    update = BuildImageryTilesHandler().run(ctx)
    assert update.bbox is not None
    assert update.bbox[0] == pytest.approx(116.0, abs=1e-6)
    assert update.bbox[1] == pytest.approx(39.0, abs=1e-6)
    assert update.bbox[2] == pytest.approx(118.0, abs=1e-6)
    assert update.bbox[3] == pytest.approx(40.0, abs=1e-6)
    assert update.meta_json and update.meta_json["tileCount"] == 1


def test_rejects_invalid_params_and_dataset_kinds(settings: Any, tmp_path: Path) -> None:
    repo, storage, _source_id, target_id = _setup()
    storage.raw_files[_RAW_KEY] = _make_source(settings, tmp_path)

    def reject(params: dict[str, Any]) -> None:
        ctx, _ = _make_context(settings, repo, storage, params=params)
        with pytest.raises(HandlerError):
            BuildImageryTilesHandler().run(ctx)

    reject({"minZoom": 2, "maxZoom": 1})
    reject({"minZoom": -1, "maxZoom": 1})
    reject({"minZoom": 0, "maxZoom": 23})
    reject({"minZoom": "0", "maxZoom": 1})
    reject({"minZoom": True, "maxZoom": 1})
    reject({"minZoom": 0.5, "maxZoom": 1})
    reject({"format": "gif"})
    reject({"format": 123})
    reject({"tileSize": 300})
    reject({"tileSize": 128})
    reject({"tileSize": "256"})
    reject({"tileSize": True})
    reject({"resampling": "lanczos"})
    reject({"resampling": 1})
    reject({"sourceDatasetId": 0})
    reject({"targetDatasetId": target_id + 1})
    reject({"sourceDatasetId": "10"})
    assert not storage.directory_upload_calls

    # 数据集类别/存在性校验
    repo2, storage2, _source2, _target2 = _setup(source_category="vector")
    ctx, _ = _make_context(settings, repo2, storage2)
    with pytest.raises(HandlerError, match="imagery"):
        BuildImageryTilesHandler().run(ctx)

    repo3, storage3, _source3, _target3 = _setup(target_category="model_3d")
    ctx, _ = _make_context(settings, repo3, storage3)
    with pytest.raises(HandlerError, match="imagery"):
        BuildImageryTilesHandler().run(ctx)

    # 源数据不存在
    repo4, storage4, _, _target4 = _setup()
    ctx, _ = _make_context(settings, repo4, storage4)
    ctx = JobContext(
        job=ctx.job,
        dataset=ctx.dataset,
        settings=settings,
        repository=repo4,
        storage=storage4,
        runner=ctx.runner,
        job_dir=settings.work_dir / "job_missing_src",
        cancel_event=threading.Event(),
        progress_callback=lambda _: None,
    )
    repo4.datasets.pop(10)
    with pytest.raises(HandlerError, match="不存在"):
        BuildImageryTilesHandler().run(ctx)


def test_rejects_missing_or_unsupported_source_keys(settings: Any, tmp_path: Path) -> None:
    # 无 artifact/raw
    repo, storage, _, _target_id = _setup(raw_key=None, cog_key=None)
    ctx, _ = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="raw_key"):
        BuildImageryTilesHandler().run(ctx)

    # 非法/不支持的 raw 扩展名
    for raw_key in ("raw/imagery/source.zip", "raw/imagery/source.glb", "raw/imagery/source.json"):
        repo, storage, _, _ = _setup(raw_key=raw_key)
        ctx, _ = _make_context(settings, repo, storage)
        with pytest.raises(HandlerError):
            BuildImageryTilesHandler().run(ctx)

    # raw 对象不存在
    repo, storage, _, _ = _setup()
    ctx, _ = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="gis-raw"):
        BuildImageryTilesHandler().run(ctx)

    # COG 失败且 raw 不存在
    repo, storage, _, _ = _setup(raw_key=None, cog_key=_COG_KEY)
    ctx, _ = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="raw_key"):
        BuildImageryTilesHandler().run(ctx)


def test_cancellation_before_work(settings: Any, tmp_path: Path) -> None:
    repo, storage, _source_id, _target_id = _setup()
    storage.raw_files[_RAW_KEY] = _make_source(settings, tmp_path)
    event = threading.Event()
    event.set()
    ctx, _ = _make_context(settings, repo, storage, cancel_event=event)
    with pytest.raises(TaskCanceledError):
        BuildImageryTilesHandler().run(ctx)
    assert not storage.directory_upload_calls


def test_registry_contains_imagery_tiles_and_target_kind_helpers() -> None:
    from gis_processor.handlers import build_default_registry

    registry = build_default_registry()
    assert "build_imagery_tiles" in registry.job_types()
    assert isinstance(registry.get("build_imagery_tiles"), BuildImageryTilesHandler)
