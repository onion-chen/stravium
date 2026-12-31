"""``ingest_terrain_tiles`` 单元测试：预切片地形 ZIP 入库全链路。

全部用例只依赖标准库 + 内存 Repository/FakeStorage，不需要 PostgreSQL、GDAL、
RabbitMQ 或真实对象存储。测试内独立构造 Quantized-Mesh（gzip 与未压缩）与
Terrain-RGB（PNG/WebP）ZIP 夹具，并覆盖布局、元数据、格式、安全解包、输入校验、
上传回执校验、取消与 Worker 管线。
"""

from __future__ import annotations

import gzip
import io
import json
import shutil
import stat
import threading
import warnings
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.ingest_terrain_tiles import IngestTerrainTilesHandler
from gis_processor.metrics import Metrics
from gis_processor.models import Job, JobMessage
from gis_processor.storage.s3_client import (
    DirectoryUploadResult,
    StorageError,
    UploadCanceledError,
)
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

DATASET_ID = 42
RAW_KEY = "raw/terrain/source.zip"
BOUNDS: tuple[float, float, float, float] = (116.0, 39.0, 118.0, 40.0)
CENTER_LNG = (BOUNDS[0] + BOUNDS[2]) / 2.0
CENTER_LAT = (BOUNDS[1] + BOUNDS[3]) / 2.0

GZIP_TILE = gzip.compress(b"quantized-mesh-gzip-fixture-bytes")
PLAIN_TILE = b"\x00\x01quantized-mesh-plain-fixture\xff"
PNG_TILE_A = b"\x89PNG\r\n\x1a\n" + b"terrain-rgb-png-fixture-a"
PNG_TILE_B = b"\x89PNG\r\n\x1a\n" + b"terrain-rgb-png-fixture-b"
WEBP_TILE_A = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"terrain-rgb-webp-fixture-a"
WEBP_TILE_B = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"terrain-rgb-webp-fixture-b"

_UNSET = object()
_DROP = object()


# ---------------------------------------------------------------------------
# 夹具构造与 ZIP 辅助
# ---------------------------------------------------------------------------


def _layer_bytes(*, bounds: Any = _UNSET, **fields: Any) -> bytes:
    """构造 ``layer.json`` 字节；``bounds=_DROP`` 表示省略 bounds。"""

    doc: dict[str, Any] = {}
    if bounds is _UNSET:
        doc["bounds"] = list(BOUNDS)
    elif bounds is not _DROP:
        doc["bounds"] = bounds
    for key, value in fields.items():
        doc[key] = value
    return json.dumps(doc, ensure_ascii=False, allow_nan=True).encode("utf-8")


def _quantized_files(
    prefix: str = "",
    *,
    layer: bytes | None = None,
    tiles: dict[str, bytes] | None = None,
    extra: dict[str, bytes] | None = None,
) -> dict[str, bytes]:
    tile_map = (
        {"0/0/0.terrain": GZIP_TILE, "1/1/0.terrain": PLAIN_TILE} if tiles is None else dict(tiles)
    )
    if layer is None:
        layer = _layer_bytes(
            format="quantized-mesh-1.0",
            scheme="tms",
            minzoom=0,
            maxzoom=1,
            tiles=["{z}/{x}/{y}.terrain"],
        )
    files: dict[str, bytes] = {f"{prefix}layer.json": layer}
    for relative, data in tile_map.items():
        files[f"{prefix}{relative}"] = data
    files.update(extra or {})
    return files


def _rgb_files(
    extension: str = "png",
    prefix: str = "",
    *,
    layer: bytes | None = None,
    tiles: dict[str, bytes] | None = None,
    extra: dict[str, bytes] | None = None,
) -> dict[str, bytes]:
    if tiles is None:
        if extension == "png":
            tile_map = {"0/0/0.png": PNG_TILE_A, "1/1/0.png": PNG_TILE_B}
        else:
            tile_map = {"0/0/0.webp": WEBP_TILE_A, "1/1/0.webp": WEBP_TILE_B}
    else:
        tile_map = dict(tiles)
    if layer is None:
        layer = _layer_bytes(
            format="terrain-rgb",
            encoding="mapbox-terrain-rgb",
            scheme="xyz",
            minzoom=0,
            maxzoom=1,
            tiles=[f"{{z}}/{{x}}/{{y}}.{extension}"],
        )
    files: dict[str, bytes] = {f"{prefix}layer.json": layer}
    for relative, data in tile_map.items():
        files[f"{prefix}{relative}"] = data
    files.update(extra or {})
    return files


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _zip_with_symlink(link_name: str, target: str, files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        info = zipfile.ZipInfo(link_name)
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, target)
    return buffer.getvalue()


def _zip_with_duplicate(name: str, first: bytes, second: bytes, files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for member, data in files.items():
                archive.writestr(member, data)
            archive.writestr(name, first)
            archive.writestr(name, second)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# 环境 / 上下文 / 断言辅助
# ---------------------------------------------------------------------------


def _make_env(
    tmp_path: Path,
    *,
    archive_bytes: bytes | None = None,
    raw_key: str = RAW_KEY,
    dataset_kwargs: dict[str, Any] | None = None,
    settings_overrides: dict[str, Any] | None = None,
    category: str | None = "terrain",
) -> tuple[Any, InMemoryRepository, FakeStorage, str]:
    settings = make_settings(tmp_path, **(settings_overrides or {}))
    repo = InMemoryRepository()
    fixture = tmp_path / "raw-fixtures" / "fixture.zip"
    fixture.parent.mkdir(parents=True, exist_ok=True)
    if archive_bytes is not None:
        fixture.write_bytes(archive_bytes)
    storage = FakeStorage({raw_key: fixture} if archive_bytes is not None else {})
    dataset: dict[str, Any] = {
        "category": category,
        "raw_key": raw_key,
        "status": "processing",
        "srid": None,
        "bbox": None,
        "center_lng": None,
        "center_lat": None,
        "center_alt": None,
        "meta_json": {"origin": "raw-upload"},
    }
    dataset.update(dataset_kwargs or {})
    repo.add_dataset(DATASET_ID, **dataset)
    return settings, repo, storage, raw_key


def _make_context(
    settings: Any,
    repo: InMemoryRepository,
    storage: Any,
    *,
    params: Any = _UNSET,
    dataset_id: int = DATASET_ID,
    job_dataset_id: int | None = None,
    job_id: int = 1,
    cancel_event: threading.Event | None = None,
    progress_callback: Any = None,
) -> tuple[JobContext, list[int]]:
    event = cancel_event or threading.Event()
    params_json = {} if params is _UNSET else params
    job = Job(
        id=job_id,
        dataset_id=dataset_id if job_dataset_id is None else job_dataset_id,
        job_type="ingest_terrain_tiles",
        queue="heavy",
        params_json=params_json,
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=repo.dataset_state(dataset_id),
        settings=settings,
        repository=repo,
        storage=storage,
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress_callback or progress.append,
    )
    return ctx, progress


def _run(
    settings: Any,
    repo: InMemoryRepository,
    storage: Any,
    **context_kwargs: Any,
) -> tuple[Any, JobContext, list[int]]:
    ctx, progress = _make_context(settings, repo, storage, **context_kwargs)
    update = IngestTerrainTilesHandler().run(ctx)
    return update, ctx, progress


def _assert_progress(progress: list[int]) -> None:
    assert progress, "必须上报进度"
    assert progress == sorted(progress), f"进度必须单调不减: {progress}"
    assert progress[0] == 5 and progress[-1] == 96, progress
    assert all(0 <= value <= 100 for value in progress)


def _assert_clean_success(
    tmp_path: Path,
    *,
    archive_bytes: bytes,
    expected_upload: dict[str, bytes],
    terrain_format: str,
    tile_format: str,
    raw_key: str = RAW_KEY,
    expected_scheme: str | None = None,
    expected_warnings: bool = False,
    params: Any = _UNSET,
    settings_overrides: dict[str, Any] | None = None,
    dataset_kwargs: dict[str, Any] | None = None,
) -> tuple[Any, InMemoryRepository, FakeStorage, JobContext, list[int], str]:
    settings, repo, storage, key = _make_env(
        tmp_path,
        archive_bytes=archive_bytes,
        raw_key=raw_key,
        dataset_kwargs=dataset_kwargs,
        settings_overrides=settings_overrides,
    )
    before = repo.dataset_state(DATASET_ID)
    update, ctx, progress = _run(settings, repo, storage, params=params)
    assert "layer.json" in expected_upload
    tile_items = {rel: data for rel, data in expected_upload.items() if rel != "layer.json"}
    assert tile_items
    prefix = f"terrain/{DATASET_ID}"

    assert update.status == "ready"
    assert update.artifact_key == prefix
    assert update.srid == 4326
    assert update.bbox == pytest.approx(BOUNDS)
    assert update.center_lng == pytest.approx(CENTER_LNG)
    assert update.center_lat == pytest.approx(CENTER_LAT)
    assert update.center_alt is None

    meta = update.meta_json
    assert isinstance(meta, dict)
    tiles_per_zoom: dict[str, int] = {}
    for relative in tile_items:
        zoom = int(relative.split("/", 1)[0])
        tiles_per_zoom[str(zoom)] = tiles_per_zoom.get(str(zoom), 0) + 1
    min_zoom = min(int(zoom) for zoom in tiles_per_zoom)
    max_zoom = max(int(zoom) for zoom in tiles_per_zoom)
    assert meta["kind"] == "terrain_tiles"
    assert meta["generator"] == "ingest_terrain_tiles"
    assert meta["datasetId"] == DATASET_ID
    assert meta["sourceType"] == "pre_tiled_zip"
    assert meta["sourceKey"] == key
    assert meta["terrainFormat"] == terrain_format
    assert meta["tileFormat"] == tile_format
    assert meta["minZoom"] == min_zoom
    assert meta["maxZoom"] == max_zoom
    assert meta["tileCount"] == len(tile_items)
    assert meta["tilesPerZoom"] == dict(
        sorted(tiles_per_zoom.items(), key=lambda item: int(item[0]))
    )
    assert meta["tileUrlTemplate"] == f"{{z}}/{{x}}/{{y}}.{tile_format}"
    assert meta["layerJsonKey"] == f"{prefix}/layer.json"
    assert meta["artifactKey"] == prefix
    assert meta["artifactPrefix"] == prefix
    assert meta["bbox"] == pytest.approx(list(BOUNDS))
    assert meta["wgs84Bounds"] == pytest.approx(list(BOUNDS))
    assert meta["fileCount"] == len(expected_upload) == len(tile_items) + 1
    assert meta["totalBytes"] == sum(len(data) for data in expected_upload.values())
    assert "minElevation" not in meta and "maxElevation" not in meta
    assert "meanElevation" not in meta and "centerAlt" not in meta
    if expected_scheme is None:
        assert "tileScheme" not in meta
    else:
        assert meta["tileScheme"] == expected_scheme
    if expected_warnings:
        assert meta.get("warnings")
        assert all(isinstance(item, str) and item for item in meta["warnings"])
    else:
        assert "warnings" not in meta

    _assert_progress(progress)
    assert progress[:7] == [5, 15, 20, 25, 30, 50, 70], progress
    assert progress[7] == 85, progress
    assert all(85 <= value <= 96 for value in progress[7:])

    expected_files = {f"{prefix}/{relative}": data for relative, data in expected_upload.items()}
    assert settings.s3_terrain_bucket == "gis-terrain"
    assert storage.directory_uploads == {
        ("gis-terrain", key_): data for key_, data in expected_files.items()
    }
    assert all(bucket == "gis-terrain" for bucket, _ in storage.directory_uploads)
    assert storage.upload_requests == []
    assert storage.download_requests == [key]
    assert len(storage.directory_upload_calls) == 1
    call = storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-terrain"
    assert call["prefix"] == prefix
    assert sorted(call["keys"]) == sorted(expected_files)
    assert call["local_dir"] == ctx.output_dir / "terrain"
    staged_files = {
        path.relative_to(call["local_dir"]).as_posix(): path.read_bytes()
        for path in call["local_dir"].rglob("*")
        if path.is_file()
    }
    assert staged_files == expected_upload

    fixture_bytes = (tmp_path / "raw-fixtures" / "fixture.zip").read_bytes()
    assert fixture_bytes == archive_bytes, "原始 raw 对象必须保持只读"
    assert repo.dataset_state(DATASET_ID) == before, "handler 不得直接写库"
    return update, repo, storage, ctx, progress, key


def _assert_rejected(
    tmp_path: Path,
    *,
    archive_bytes: bytes,
    needle: str,
    raw_key: str = RAW_KEY,
    settings_overrides: dict[str, Any] | None = None,
    params: Any = _UNSET,
    job_dataset_id: int | None = None,
) -> HandlerError:
    settings, repo, storage, _key = _make_env(
        tmp_path,
        archive_bytes=archive_bytes,
        raw_key=raw_key,
        settings_overrides=settings_overrides,
    )
    ctx, _progress = _make_context(
        settings,
        repo,
        storage,
        params=params,
        job_dataset_id=job_dataset_id,
    )
    with pytest.raises(HandlerError) as excinfo:
        IngestTerrainTilesHandler().run(ctx)
    assert needle in str(excinfo.value), str(excinfo.value)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    return excinfo.value


class _MutatingStorage(FakeStorage):
    """在真实上传后篡改返回结果，验证 Handler 对上传回执的严格校验。"""

    def __init__(self, raw_files: dict[str, Path], mutate: Any) -> None:
        super().__init__(raw_files)
        self._mutate = mutate

    def upload_directory(self, *args: Any, **kwargs: Any) -> DirectoryUploadResult:
        result = super().upload_directory(*args, **kwargs)
        return self._mutate(result)


def _make_processor(settings: Any, repo: InMemoryRepository, storage: Any) -> JobProcessor:
    registry = HandlerRegistry()
    registry.register(IngestTerrainTilesHandler())
    return JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )


# ---------------------------------------------------------------------------
# 契约与成功路径
# ---------------------------------------------------------------------------


def test_handler_job_type_and_manual_registration() -> None:
    handler = IngestTerrainTilesHandler()
    assert handler.job_type == "ingest_terrain_tiles"
    registry = HandlerRegistry()
    registry.register(handler)
    assert registry.get("ingest_terrain_tiles") is handler


def test_quantized_mesh_gzip_and_plain_tiles_root_layout_with_extras(tmp_path: Path) -> None:
    files = _quantized_files(
        extra={
            "README.md": b"readme",
            "index.html": b"<html/>",
            "mapml.xml": b"<mapml/>",
            "preview.jpg": b"\xff\xd8\xffpreview",
            "docs/preview.png": PNG_TILE_A,
            "0/0/0.terrain.aux.xml": b"<PAMDataset/>",
            "notes/readme.txt": b"notes",
            ".DS_Store": b"x",
            "__MACOSX/0/0/0.terrain": b"mac-resource-fork",
            ".hidden/0/0/0.terrain": b"hidden-tile-looking-file",
        }
    )
    archive = _zip_bytes(files)
    expected_upload = {
        "layer.json": files["layer.json"],
        "0/0/0.terrain": GZIP_TILE,
        "1/1/0.terrain": PLAIN_TILE,
    }
    update, repo, storage, ctx, progress, key = _assert_clean_success(
        tmp_path,
        archive_bytes=archive,
        expected_upload=expected_upload,
        terrain_format="quantized-mesh",
        tile_format="terrain",
        expected_scheme="tms",
    )
    assert GZIP_TILE.startswith(b"\x1f\x8b")
    uploaded_gzip = storage.directory_uploads[
        ("gis-terrain", f"terrain/{DATASET_ID}/0/0/0.terrain")
    ]
    uploaded_plain = storage.directory_uploads[
        ("gis-terrain", f"terrain/{DATASET_ID}/1/1/0.terrain")
    ]
    assert uploaded_gzip == GZIP_TILE, "gzip .terrain 必须原样上传，不得解压或改写"
    assert uploaded_plain == PLAIN_TILE, "未压缩 .terrain 必须原样上传"
    assert all("README" not in key_ for key_ in storage.uploaded)
    assert all("preview" not in key_ for key_ in storage.uploaded)
    assert storage.download_requests == [key]
    assert repo.dataset_state(DATASET_ID).status == "processing"
    # 解包目录中确实存在额外的非瓦片文件，但它们不参与上传。
    assert (ctx.input_dir / "extracted" / "README.md").is_file()
    assert (ctx.input_dir / "extracted" / "docs" / "preview.png").is_file()
    assert update.artifact_key == f"terrain/{DATASET_ID}"
    assert progress[-1] == 96


@pytest.mark.parametrize("prefix", ["mytiles/", "a/b/"], ids=["one-level", "multi-level"])
def test_quantized_mesh_wrapped_top_level_directory_layout(tmp_path: Path, prefix: str) -> None:
    files = _quantized_files(
        prefix=prefix,
        extra={"README.md": b"outer readme", f"{prefix}notes.txt": b"inner notes"},
    )
    expected_upload = {
        "layer.json": files[f"{prefix}layer.json"],
        "0/0/0.terrain": GZIP_TILE,
        "1/1/0.terrain": PLAIN_TILE,
    }
    _assert_clean_success(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        expected_upload=expected_upload,
        terrain_format="quantized-mesh",
        tile_format="terrain",
        expected_scheme="tms",
    )


def test_terrain_rgb_png_success(tmp_path: Path) -> None:
    files = _rgb_files("png", extra={"0/0/0.png.aux.xml": b"<PAMDataset/>"})
    expected_upload = {
        "layer.json": files["layer.json"],
        "0/0/0.png": PNG_TILE_A,
        "1/1/0.png": PNG_TILE_B,
    }
    update, _repo, storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        expected_upload=expected_upload,
        terrain_format="terrain-rgb",
        tile_format="png",
        expected_scheme="xyz",
    )
    assert update.meta_json["tileUrlTemplate"] == "{z}/{x}/{y}.png"
    assert (
        storage.directory_uploads[("gis-terrain", f"terrain/{DATASET_ID}/0/0/0.png")] == PNG_TILE_A
    )
    assert (
        storage.directory_uploads[("gis-terrain", f"terrain/{DATASET_ID}/1/1/0.png")] == PNG_TILE_B
    )


def test_terrain_rgb_webp_success_with_minimal_layer_json(tmp_path: Path) -> None:
    # 最小 layer.json 只有 bounds（无 format/encoding/scheme/tiles/zoom），格式按实际 .webp 推断。
    layer = (json.dumps({"bounds": list(BOUNDS)}, indent=2) + "\n").encode("utf-8")
    files = _rgb_files("webp", layer=layer)
    expected_upload = {
        "layer.json": layer,
        "0/0/0.webp": WEBP_TILE_A,
        "1/1/0.webp": WEBP_TILE_B,
    }
    update, _repo, storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        expected_upload=expected_upload,
        terrain_format="terrain-rgb",
        tile_format="webp",
        expected_scheme=None,
    )
    assert update.meta_json["tileUrlTemplate"] == "{z}/{x}/{y}.webp"
    uploaded_layer = storage.directory_uploads[("gis-terrain", f"terrain/{DATASET_ID}/layer.json")]
    assert uploaded_layer == layer, "layer.json 必须按原字节上传（含原始缩进/换行）"


@pytest.mark.parametrize(
    "format_value",
    [None, "quantized-mesh-1.0", "quantized-mesh", "quantized_mesh"],
    ids=["inferred-from-terrain", "v1.0", "dash", "underscore"],
)
def test_quantized_mesh_format_aliases_and_inference(
    tmp_path: Path, format_value: str | None
) -> None:
    fields: dict[str, Any] = {} if format_value is None else {"format": format_value}
    layer = _layer_bytes(**fields)
    files = _quantized_files(layer=layer, tiles={"0/0/0.terrain": GZIP_TILE})
    _assert_clean_success(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        expected_upload={"layer.json": layer, "0/0/0.terrain": GZIP_TILE},
        terrain_format="quantized-mesh",
        tile_format="terrain",
        expected_scheme=None,
    )


@pytest.mark.parametrize(
    ("format_value", "encoding_value", "expected_scheme"),
    [
        ("terrain-rgb", "mapbox-terrain-rgb", None),
        ("terrain_rgb", "terrain-rgb", "xyz"),
        ("mapbox-terrain-rgb", None, "xyz"),
    ],
    ids=["terrain-rgb", "terrain_rgb", "mapbox-terrain-rgb"],
)
def test_terrain_rgb_format_and_encoding_aliases(
    tmp_path: Path,
    format_value: str,
    encoding_value: str | None,
    expected_scheme: str | None,
) -> None:
    fields: dict[str, Any] = {"format": format_value}
    if encoding_value is not None:
        fields["encoding"] = encoding_value
    if expected_scheme is not None:
        fields["scheme"] = expected_scheme
    layer = _layer_bytes(**fields)
    files = _rgb_files("png", layer=layer, tiles={"0/0/0.png": PNG_TILE_A})
    _assert_clean_success(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        expected_upload={"layer.json": layer, "0/0/0.png": PNG_TILE_A},
        terrain_format="terrain-rgb",
        tile_format="png",
        expected_scheme=expected_scheme,
    )


def test_global_bounds_boundary_and_tms_y_preserved(tmp_path: Path) -> None:
    bounds = (-180.0, -90.0, 180.0, 90.0)
    layer = _layer_bytes(bounds=list(bounds), format="quantized-mesh", scheme="tms")
    files = _quantized_files(
        layer=layer,
        tiles={"1/0/0.terrain": GZIP_TILE, "1/0/1.terrain": PLAIN_TILE},
    )
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=_zip_bytes(files))
    update, _ctx, progress = _run(settings, repo, storage)
    _assert_progress(progress)
    assert update.bbox == pytest.approx(bounds)
    assert update.center_lng == pytest.approx(0.0)
    assert update.center_lat == pytest.approx(0.0)
    assert update.meta_json["tileScheme"] == "tms"
    prefix = f"terrain/{DATASET_ID}"
    # TMS 的 y 坐标保持原值，不做翻转：1/0/0 与 1/0/1 原样上传。
    assert f"{prefix}/1/0/0.terrain" in {key for _bucket, key in storage.directory_uploads}
    assert f"{prefix}/1/0/1.terrain" in {key for _bucket, key in storage.directory_uploads}


def test_uppercase_tile_extension_is_normalized(tmp_path: Path) -> None:
    layer = _layer_bytes()
    files = {
        "layer.json": layer,
        "0/0/0.PNG": PNG_TILE_A,
    }
    _assert_clean_success(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        expected_upload={"layer.json": layer, "0/0/0.png": PNG_TILE_A},
        terrain_format="terrain-rgb",
        tile_format="png",
        expected_scheme=None,
    )


def test_uppercase_zip_raw_key_suffix_accepted(tmp_path: Path) -> None:
    layer = _layer_bytes(format="quantized-mesh-1.0", scheme="tms")
    files = _quantized_files(layer=layer, tiles={"0/0/0.terrain": GZIP_TILE})
    raw_key = "raw/terrain/SOURCE.ZIP"
    _assert_clean_success(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        expected_upload={"layer.json": layer, "0/0/0.terrain": GZIP_TILE},
        terrain_format="quantized-mesh",
        tile_format="terrain",
        raw_key=raw_key,
        expected_scheme="tms",
    )


# ---------------------------------------------------------------------------
# layer.json 校验
# ---------------------------------------------------------------------------


def test_missing_layer_json_rejected(tmp_path: Path) -> None:
    archive = _zip_bytes({"0/0/0.terrain": GZIP_TILE, "README.md": b"no layer"})
    exc = _assert_rejected(tmp_path, archive_bytes=archive, needle="缺少 layer.json")
    assert "layer.json" in str(exc)


def test_multiple_layer_json_candidates_rejected(tmp_path: Path) -> None:
    files = _quantized_files(prefix="mytiles/", extra={"layer.json": _layer_bytes()})
    exc = _assert_rejected(tmp_path, archive_bytes=_zip_bytes(files), needle="多个 layer.json")
    assert "mytiles/layer.json" in str(exc)


@pytest.mark.parametrize(
    ("raw_layer", "needle"),
    [
        (b"{not-json", "不是合法的 JSON"),
        (b"", "为空"),
        (b"\xff\xfe\x00\x01", "UTF-8"),
        (b"[1, 2, 3]", "JSON 对象"),
        (b'"just-a-string"', "JSON 对象"),
        (b"null", "JSON 对象"),
        (b"42", "JSON 对象"),
    ],
    ids=["bad-json", "empty", "bad-utf8", "array", "string", "null", "number"],
)
def test_invalid_layer_json_rejected(tmp_path: Path, raw_layer: bytes, needle: str) -> None:
    archive = _zip_bytes({"layer.json": raw_layer, "0/0/0.terrain": GZIP_TILE})
    _assert_rejected(tmp_path, archive_bytes=archive, needle=needle)


@pytest.mark.parametrize(
    ("bounds", "needle"),
    [
        (_DROP, "bounds"),
        (None, "bounds"),
        ([116.0, 39.0, 118.0], "bounds"),
        ([116.0, 39.0, 118.0, 40.0, 41.0], "bounds"),
        ({"west": 116.0, "south": 39.0, "east": 118.0, "north": 40.0}, "bounds"),
        ("116,39,118,40", "bounds"),
        ([116.0, "39", 118.0, 40.0], "bounds[1]"),
        ([True, 39.0, 118.0, 40.0], "bounds[0]"),
        ([116.0, 39.0, None, 40.0], "bounds[2]"),
    ],
    ids=[
        "missing",
        "null",
        "short",
        "long",
        "object",
        "string",
        "string-element",
        "bool-element",
        "null-element",
    ],
)
def test_invalid_bounds_shape_rejected(tmp_path: Path, bounds: Any, needle: str) -> None:
    layer = _layer_bytes(bounds=bounds)
    archive = _zip_bytes({"layer.json": layer, "0/0/0.terrain": GZIP_TILE})
    _assert_rejected(tmp_path, archive_bytes=archive, needle=needle)


@pytest.mark.parametrize(
    "raw_layer",
    [
        b'{"bounds": [NaN, 39, 118, 40]}',
        b'{"bounds": [116, 39, Infinity, 40]}',
        b'{"bounds": [116, 39, 118, -Infinity]}',
    ],
    ids=["nan", "pos-inf", "neg-inf"],
)
def test_non_finite_bounds_rejected(tmp_path: Path, raw_layer: bytes) -> None:
    archive = _zip_bytes({"layer.json": raw_layer, "0/0/0.terrain": GZIP_TILE})
    _assert_rejected(tmp_path, archive_bytes=archive, needle="有限数值")


@pytest.mark.parametrize(
    ("bounds", "needle"),
    [
        ([-181.0, 39.0, 118.0, 40.0], "经度越界"),
        ([116.0, 39.0, 181.0, 40.0], "经度越界"),
        ([116.0, -91.0, 118.0, 40.0], "纬度越界"),
        ([116.0, 39.0, 118.0, 91.0], "纬度越界"),
        ([118.0, 39.0, 116.0, 40.0], "顺序非法"),
        ([116.0, 40.0, 118.0, 39.0], "顺序非法"),
        ([116.0, 39.0, 116.0, 40.0], "顺序非法"),
        ([116.0, 39.0, 118.0, 39.0], "顺序非法"),
    ],
    ids=[
        "west-too-small",
        "east-too-large",
        "south-too-small",
        "north-too-large",
        "west-gt-east",
        "south-gt-north",
        "zero-width",
        "zero-height",
    ],
)
def test_out_of_range_or_reversed_bounds_rejected(
    tmp_path: Path, bounds: list[float], needle: str
) -> None:
    layer = _layer_bytes(bounds=bounds)
    archive = _zip_bytes({"layer.json": layer, "0/0/0.terrain": GZIP_TILE})
    _assert_rejected(tmp_path, archive_bytes=archive, needle=needle)


def test_layer_json_too_large_rejected(tmp_path: Path) -> None:
    layer = json.dumps({"bounds": list(BOUNDS), "padding": "x" * (1024 * 1024)}).encode("utf-8")
    assert len(layer) > 1024 * 1024
    archive = _zip_bytes({"layer.json": layer, "0/0/0.terrain": GZIP_TILE})
    exc = _assert_rejected(tmp_path, archive_bytes=archive, needle="layer.json 过大")
    assert "1048576" in str(exc)


def test_format_contradiction_and_unknown_format_rejected(tmp_path: Path) -> None:
    cases: list[tuple[dict[str, bytes], bytes, str]] = [
        (
            {"0/0/0.terrain": GZIP_TILE},
            _layer_bytes(format="terrain-rgb"),
            "矛盾",
        ),
        (
            {"0/0/0.png": PNG_TILE_A},
            _layer_bytes(format="quantized-mesh-1.0"),
            "矛盾",
        ),
        (
            {"0/0/0.webp": WEBP_TILE_A},
            _layer_bytes(format="quantized_mesh"),
            "矛盾",
        ),
        (
            {"0/0/0.png": PNG_TILE_A},
            _layer_bytes(format="heightmap-1.0"),
            "不受支持",
        ),
        (
            {"0/0/0.terrain": GZIP_TILE},
            _layer_bytes(format="gif"),
            "不受支持",
        ),
        (
            {"0/0/0.terrain": GZIP_TILE},
            _layer_bytes(format=123),
            "format",
        ),
        (
            {"0/0/0.png": PNG_TILE_A},
            _layer_bytes(format=["terrain-rgb"]),
            "format",
        ),
    ]
    for index, (tiles, layer, needle) in enumerate(cases):
        archive = _zip_bytes({"layer.json": layer, **tiles})
        _assert_rejected(tmp_path / f"case-{index}", archive_bytes=archive, needle=needle)


def test_encoding_contradiction_or_unsupported_rejected(tmp_path: Path) -> None:
    cases: list[tuple[dict[str, bytes], bytes, str]] = [
        (
            {"0/0/0.png": PNG_TILE_A},
            _layer_bytes(format="terrain-rgb", encoding="quantized-mesh"),
            "矛盾",
        ),
        (
            {"0/0/0.png": PNG_TILE_A},
            _layer_bytes(format="terrain-rgb", encoding="gzip"),
            "不受支持",
        ),
        (
            {"0/0/0.terrain": GZIP_TILE},
            _layer_bytes(format="quantized-mesh-1.0", encoding="mapbox-terrain-rgb"),
            "矛盾",
        ),
        (
            {"0/0/0.terrain": GZIP_TILE},
            _layer_bytes(format="quantized-mesh-1.0", encoding="foo"),
            "不受支持",
        ),
        (
            {"0/0/0.png": PNG_TILE_A},
            _layer_bytes(format="terrain-rgb", encoding=123),
            "encoding",
        ),
        (
            {"0/0/0.terrain": GZIP_TILE},
            _layer_bytes(format="quantized-mesh-1.0", encoding=["quantized-mesh"]),
            "encoding",
        ),
    ]
    for index, (tiles, layer, needle) in enumerate(cases):
        archive = _zip_bytes({"layer.json": layer, **tiles})
        _assert_rejected(tmp_path / f"case-{index}", archive_bytes=archive, needle=needle)


def test_optional_metadata_mismatch_warns_but_actual_values_win(tmp_path: Path) -> None:
    layer = _layer_bytes(
        format="quantized-mesh-1.0",
        scheme="not-a-scheme",
        minzoom=7,
        maxzoom=9,
        tiles=["{z}/{x}/{y}.png"],
    )
    files = _quantized_files(layer=layer)
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        expected_upload={
            "layer.json": layer,
            "0/0/0.terrain": GZIP_TILE,
            "1/1/0.terrain": PLAIN_TILE,
        },
        terrain_format="quantized-mesh",
        tile_format="terrain",
        expected_scheme=None,
        expected_warnings=True,
    )
    meta = update.meta_json
    assert meta["minZoom"] == 0 and meta["maxZoom"] == 1
    assert meta["tileCount"] == 2
    assert meta["tileUrlTemplate"] == "{z}/{x}/{y}.terrain"
    joined = "\n".join(meta["warnings"])
    assert "scheme" in joined and "minzoom" in joined and "maxzoom" in joined
    assert "tiles" in joined


def test_invalid_optional_metadata_types_warn_and_ignore(tmp_path: Path) -> None:
    layer = _layer_bytes(
        format="quantized-mesh-1.0",
        scheme="XYZ",
        minzoom="0",
        maxzoom=1.5,
        tiles="not-a-list",
    )
    files = _quantized_files(layer=layer)
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        expected_upload={
            "layer.json": layer,
            "0/0/0.terrain": GZIP_TILE,
            "1/1/0.terrain": PLAIN_TILE,
        },
        terrain_format="quantized-mesh",
        tile_format="terrain",
        expected_scheme="xyz",
        expected_warnings=True,
    )
    meta = update.meta_json
    assert meta["minZoom"] == 0 and meta["maxZoom"] == 1
    assert meta["tileScheme"] == "xyz"
    joined = "\n".join(meta["warnings"])
    assert "minzoom" in joined and "maxzoom" in joined and "tiles" in joined


# ---------------------------------------------------------------------------
# 瓦片校验
# ---------------------------------------------------------------------------


def test_no_tiles_rejected(tmp_path: Path) -> None:
    archive = _zip_bytes({"layer.json": _layer_bytes(), "README.md": b"no tiles"})
    _assert_rejected(tmp_path, archive_bytes=archive, needle="未找到任何")


@pytest.mark.parametrize(
    ("relative", "needle"),
    [
        ("23/0/0.terrain", "z=23"),
        ("99/0/0.terrain", "z=99"),
        ("1/2/0.terrain", "x/y 坐标超出"),
        ("1/0/2.terrain", "x/y 坐标超出"),
        ("0/1/0.terrain", "x/y 坐标超出"),
        ("2/4/0.terrain", "x/y 坐标超出"),
        ("2/0/4.terrain", "x/y 坐标超出"),
    ],
    ids=["z-23", "z-99", "x-out-z1", "y-out-z1", "x-out-z0", "x-out-z2", "y-out-z2"],
)
def test_tile_coordinates_out_of_range_rejected(tmp_path: Path, relative: str, needle: str) -> None:
    layer = _layer_bytes(format="quantized-mesh-1.0")
    archive = _zip_bytes({"layer.json": layer, relative: GZIP_TILE})
    _assert_rejected(tmp_path, archive_bytes=archive, needle=needle)


@pytest.mark.parametrize(
    "relative",
    [
        "00/0/0.terrain",
        "0/00/0.terrain",
        "0/0/00.terrain",
        "01/0/0.terrain",
    ],
    ids=["z-leading-zero", "x-leading-zero", "y-leading-zero", "z-multi-digit"],
)
def test_tile_leading_zero_coordinates_rejected(tmp_path: Path, relative: str) -> None:
    layer = _layer_bytes(format="quantized-mesh-1.0")
    archive = _zip_bytes({"layer.json": layer, relative: GZIP_TILE})
    _assert_rejected(tmp_path, archive_bytes=archive, needle="前导零")


@pytest.mark.parametrize(
    "tiles",
    [
        {"1/0/0.terrain": GZIP_TILE, "1/0/1.png": PNG_TILE_A},
        {"1/0/0.terrain": GZIP_TILE, "1/0/1.webp": WEBP_TILE_A},
        {"1/0/0.png": PNG_TILE_A, "1/0/1.webp": WEBP_TILE_A},
        {"1/0/0.png": PNG_TILE_A, "1/0/1.terrain": PLAIN_TILE},
    ],
    ids=["terrain-png", "terrain-webp", "png-webp", "png-terrain"],
)
def test_mixed_tile_formats_rejected(tmp_path: Path, tiles: dict[str, bytes]) -> None:
    archive = _zip_bytes({"layer.json": _layer_bytes(), **tiles})
    _assert_rejected(tmp_path, archive_bytes=archive, needle="混用")


@pytest.mark.parametrize(
    "extension",
    ["jpg", "jpeg", "gif", "tif", "tiff", "bmp", "JPG"],
)
def test_unsupported_tile_extensions_rejected(tmp_path: Path, extension: str) -> None:
    archive = _zip_bytes({"layer.json": _layer_bytes(), f"0/0/0.{extension}": b"not-allowed-tile"})
    exc = _assert_rejected(tmp_path, archive_bytes=archive, needle="不支持的瓦片扩展名")
    assert extension.lower() in str(exc)


@pytest.mark.parametrize("extension", ["terrain", "png", "webp"])
def test_empty_tile_rejected(tmp_path: Path, extension: str) -> None:
    archive = _zip_bytes(
        {
            "layer.json": _layer_bytes(),
            f"0/0/0.{extension}": b"",
            f"1/0/0.{extension}": PNG_TILE_A if extension == "png" else b"non-empty",
        }
    )
    _assert_rejected(tmp_path, archive_bytes=archive, needle="为空（0 字节）")


@pytest.mark.parametrize(
    "files",
    [
        {
            "layer.json": b"__LAYER__",
            "0/0/0.terrain": GZIP_TILE,
            "extra/1/0/0.terrain": PLAIN_TILE,
        },
        {
            "a/layer.json": b"__LAYER__",
            "a/0/0/0.terrain": GZIP_TILE,
            "b/1/0/0.terrain": PLAIN_TILE,
        },
        {
            "layer.json": b"__LAYER__",
            "mytiles/0/0/0.terrain": GZIP_TILE,
        },
        {
            "a/layer.json": b"__LAYER__",
            "a/0/0/0.terrain": GZIP_TILE,
            "a/sub/1/0/0.terrain": PLAIN_TILE,
        },
    ],
    ids=["root-and-extra", "a-and-b", "layer-root-tiles-wrapped", "nested-under-a"],
)
def test_tiles_in_multiple_directories_rejected(tmp_path: Path, files: dict[str, bytes]) -> None:
    resolved = {
        name: (_layer_bytes() if data == b"__LAYER__" else data) for name, data in files.items()
    }
    archive = _zip_bytes(resolved)
    _assert_rejected(tmp_path, archive_bytes=archive, needle="同一目录")


# ---------------------------------------------------------------------------
# ZIP 安全 / 限额 / 空归档 / 损坏
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "evil_member",
    [
        "../evil.terrain",
        "a/../../evil.terrain",
        "/abs/evil.terrain",
        "C:/evil.terrain",
        "..\\evil.terrain",
    ],
    ids=["parent", "nested-parent", "absolute", "windows-drive", "backslash"],
)
def test_zip_slip_and_absolute_members_rejected(tmp_path: Path, evil_member: str) -> None:
    layer = _layer_bytes()
    archive = _zip_bytes(
        {
            "layer.json": layer,
            "0/0/0.terrain": GZIP_TILE,
            evil_member: b"evil",
        }
    )
    exc = _assert_rejected(tmp_path, archive_bytes=archive, needle="解包失败")
    assert "ZIP" in str(exc)
    assert not list(tmp_path.rglob("evil.terrain")), "Zip Slip 不得写出解压目录"


def test_zip_symlink_member_rejected(tmp_path: Path) -> None:
    archive = _zip_with_symlink(
        "0/0/0.terrain",
        "/etc/passwd",
        {"layer.json": _layer_bytes(), "1/0/0.terrain": GZIP_TILE},
    )
    exc = _assert_rejected(tmp_path, archive_bytes=archive, needle="解包失败")
    assert "符号链接" in str(exc)
    assert not (
        tmp_path / "work" / "job_1" / "input" / "extracted" / "0" / "0" / "0.terrain"
    ).exists()


def test_zip_file_count_limit_enforced(tmp_path: Path) -> None:
    files = _quantized_files()
    assert len(files) == 3
    _assert_rejected(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        needle="MAX_ZIP_FILES=2",
        settings_overrides={"max_zip_files": 2},
    )


def test_zip_extract_byte_limit_enforced(tmp_path: Path) -> None:
    files = _quantized_files()
    _assert_rejected(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        needle="MAX_EXTRACT_BYTES=32",
        settings_overrides={"max_extract_bytes": 32},
    )
    assert not list((tmp_path / "work" / "job_1" / "input" / "extracted").glob("**/*.terrain"))


def test_non_zip_and_damaged_zip_rejected(tmp_path: Path) -> None:
    valid = _zip_bytes(_quantized_files())
    cases = (
        ("not-zip", b"this is definitely not a zip archive"),
        ("truncated", valid[: len(valid) // 2]),
        ("bad-central-directory", valid[:-8] + b"\x00" * 8),
    )
    for index, (_, data) in enumerate(cases):
        _assert_rejected(tmp_path / f"case-{index}", archive_bytes=data, needle="解包失败")
        assert not list((tmp_path / f"case-{index}").rglob("*.terrain"))


def test_empty_zip_archive_rejected(tmp_path: Path) -> None:
    _assert_rejected(tmp_path, archive_bytes=_zip_bytes({}), needle="归档为空")


def test_duplicate_zip_member_rejected(tmp_path: Path) -> None:
    archive = _zip_with_duplicate(
        "0/0/0.terrain",
        GZIP_TILE,
        PLAIN_TILE,
        {"layer.json": _layer_bytes()},
    )
    exc = _assert_rejected(tmp_path, archive_bytes=archive, needle="解包失败")
    assert "重复" in str(exc)


def test_hidden_only_tiles_and_macos_entries_ignored(tmp_path: Path) -> None:
    archive = _zip_bytes(
        {
            "layer.json": _layer_bytes(),
            ".hidden/0/0/0.terrain": GZIP_TILE,
            "__MACOSX/0/0/0.terrain": PLAIN_TILE,
        }
    )
    _assert_rejected(tmp_path, archive_bytes=archive, needle="未找到任何")


# ---------------------------------------------------------------------------
# 输入 / 任务校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "category",
    ["vector", "imagery", "model_3d", "gravity_field", "geology", None],
    ids=["vector", "imagery", "model-3d", "gravity", "geology", "none"],
)
def test_wrong_dataset_kind_rejected_before_io(tmp_path: Path, category: str | None) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive, category=category)
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="terrain"):
        IngestTerrainTilesHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


def test_job_dataset_mismatch_rejected_before_io(tmp_path: Path) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive)
    ctx, _progress = _make_context(settings, repo, storage, job_dataset_id=DATASET_ID + 1)
    with pytest.raises(HandlerError, match=r"job\.dataset_id"):
        IngestTerrainTilesHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize("raw_value", ["", "   ", None])
def test_missing_raw_key_rejected_before_io(tmp_path: Path, raw_value: Any) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive)
    repo.datasets[DATASET_ID].raw_key = raw_value
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="raw_key"):
        IngestTerrainTilesHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize(
    ("raw_key", "needle"),
    [
        (" raw/terrain/source.zip", "空白"),
        ("raw/terrain/source.zip ", "空白"),
        ("https://example.com/source.zip", "URL"),
        ("s3://bucket/source.zip", "URL"),
        ("/vsi/foo.zip", "vsi"),
        ("vsi_curl/model.zip", "vsi"),
        ("raw/vsi_curl/model.zip", "vsi"),
        ("raw/vsis3/model.zip", "vsi"),
        ("raw\\terrain\\source.zip", "raw_key 非法"),
        ("raw/../evil.zip", "raw_key 非法"),
        ("/abs/source.zip", "raw_key 非法"),
        ("C:/source.zip", "raw_key 非法"),
        ("raw/terrain/source.glb", "仅支持 .zip"),
        ("raw/terrain/source.tar.gz", "仅支持 .zip"),
        ("raw/terrain/source", "仅支持 .zip"),
        ("raw/terrain/source.zips", "仅支持 .zip"),
    ],
    ids=[
        "leading-space",
        "trailing-space",
        "https-url",
        "s3-url",
        "vsi-absolute",
        "vsi-relative",
        "vsi-nested",
        "vsi-vsis3",
        "backslash",
        "traversal",
        "absolute",
        "windows-drive",
        "glb",
        "tar-gz",
        "no-suffix",
        "zips",
    ],
)
def test_unsafe_or_non_zip_raw_key_rejected_before_download(
    tmp_path: Path, raw_key: str, needle: str
) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive, raw_key=raw_key)
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError) as excinfo:
        IngestTerrainTilesHandler().run(ctx)
    assert needle in str(excinfo.value), str(excinfo.value)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize(
    "params",
    [
        {},
        {
            "minZoom": 99,
            "maxZoom": -5,
            "format": "gif",
            "rawKey": "raw/evil.zip",
            "datasetId": 999,
            "anything": [1, 2, 3],
        },
        "not-a-dict",
        ["a", "list"],
        12345,
        None,
        True,
    ],
    ids=["empty", "arbitrary-keys", "string", "list", "int", "none", "bool"],
)
def test_params_json_is_completely_ignored(tmp_path: Path, params: Any) -> None:
    files = _quantized_files()
    expected_upload = {
        "layer.json": files["layer.json"],
        "0/0/0.terrain": GZIP_TILE,
        "1/1/0.terrain": PLAIN_TILE,
    }
    _assert_clean_success(
        tmp_path,
        archive_bytes=_zip_bytes(files),
        expected_upload=expected_upload,
        terrain_format="quantized-mesh",
        tile_format="terrain",
        expected_scheme="tms",
        params=params,
    )


# ---------------------------------------------------------------------------
# 下载 / 上传错误与回执校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [
        StorageError("raw 对象暂时不可用"),
        RuntimeError("连接被重置"),
    ],
    ids=["storage-error", "runtime-error"],
)
def test_download_failure_is_wrapped_as_handler_error(tmp_path: Path, error: Exception) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive)
    storage.download_error = error
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="下载地形瓦片 ZIP 失败") as excinfo:
        IngestTerrainTilesHandler().run(ctx)
    assert str(error) in str(excinfo.value)
    assert not isinstance(excinfo.value, TaskCanceledError)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    assert repo.dataset_state(DATASET_ID).status == "processing"


def test_download_handler_error_passthrough(tmp_path: Path) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive)
    error = HandlerError("下载阶段显式失败")
    storage.download_error = error
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError) as excinfo:
        IngestTerrainTilesHandler().run(ctx)
    assert excinfo.value is error, "HandlerError 必须原样透传，不得被包装吞掉"
    assert storage.directory_upload_calls == []


class _RaisingDirectoryStorage(FakeStorage):
    """下载正常、上传时抛出指定异常（含 HandlerError 透传验证）。"""

    def __init__(self, raw_files: dict[str, Path], error: BaseException) -> None:
        super().__init__(raw_files)
        self._error = error

    def upload_directory(self, *args: Any, **kwargs: Any) -> DirectoryUploadResult:
        raise self._error


@pytest.mark.parametrize(
    ("error", "needle", "expect_canceled"),
    [
        (StorageError("S3 暂时不可用"), "上传地形瓦片到 gis-terrain 失败", False),
        (RuntimeError("连接被重置"), "上传地形瓦片到 gis-terrain 失败", False),
        (UploadCanceledError("上传被存储层取消"), "上传被取消", True),
    ],
    ids=["storage-error", "runtime-error", "upload-canceled"],
)
def test_upload_exceptions_wrapped_or_normalized(
    tmp_path: Path, error: BaseException, needle: str, expect_canceled: bool
) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, base_storage, _key = _make_env(tmp_path, archive_bytes=archive)
    storage = _RaisingDirectoryStorage(base_storage.raw_files, error)
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match=needle) as excinfo:
        IngestTerrainTilesHandler().run(ctx)
    if expect_canceled:
        assert isinstance(excinfo.value, TaskCanceledError)
    else:
        assert not isinstance(excinfo.value, TaskCanceledError)
        assert str(error) in str(excinfo.value)
    assert repo.dataset_state(DATASET_ID).status == "processing"


def test_upload_handler_error_passthrough(tmp_path: Path) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, base_storage, _key = _make_env(tmp_path, archive_bytes=archive)
    error = HandlerError("上传阶段显式失败")
    storage = _RaisingDirectoryStorage(base_storage.raw_files, error)
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError) as excinfo:
        IngestTerrainTilesHandler().run(ctx)
    assert excinfo.value is error, "HandlerError 必须原样透传，不得被包装吞掉"


@pytest.mark.parametrize(
    "mutation",
    [
        lambda result: replace(result, bucket="gis-raw"),
        lambda result: replace(result, prefix=f"terrain/{DATASET_ID + 1}"),
        lambda result: replace(result, prefix=f"terrain/{DATASET_ID}/"),
        lambda result: replace(result, file_count=result.file_count + 1),
        lambda result: replace(result, file_count=result.file_count - 1),
        lambda result: replace(result, total_bytes=result.total_bytes + 1),
        lambda result: replace(result, total_bytes=result.total_bytes - 1),
        lambda result: replace(result, uploaded_keys=()),
        lambda result: replace(
            result, uploaded_keys=(*result.uploaded_keys, f"terrain/{DATASET_ID}/extra.terrain")
        ),
        lambda result: replace(
            result,
            uploaded_keys=tuple(
                key for key in result.uploaded_keys if not key.endswith("/layer.json")
            ),
        ),
        lambda result: replace(
            result,
            uploaded_keys=tuple(
                (f"terrain/{DATASET_ID}/extra.terrain" if key.endswith("/layer.json") else key)
                for key in result.uploaded_keys
            ),
        ),
        lambda result: replace(
            result, uploaded_keys=(*result.uploaded_keys, result.uploaded_keys[0])
        ),
    ],
    ids=[
        "bucket",
        "prefix-other",
        "prefix-trailing-slash",
        "file-count-plus",
        "file-count-minus",
        "bytes-plus",
        "bytes-minus",
        "empty-keys",
        "extra-key",
        "missing-layer-key",
        "wrong-layer-key",
        "duplicate-key",
    ],
)
def test_upload_result_verification_rejects_mismatch(tmp_path: Path, mutation: Any) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, base_storage, _key = _make_env(tmp_path, archive_bytes=archive)
    storage = _MutatingStorage(base_storage.raw_files, mutation)
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="上传结果校验失败"):
        IngestTerrainTilesHandler().run(ctx)
    assert repo.dataset_state(DATASET_ID).status == "processing"
    assert repo.dataset_state(DATASET_ID).artifact_key is None


# ---------------------------------------------------------------------------
# 取消
# ---------------------------------------------------------------------------


def test_cancellation_before_start_has_no_progress_or_io(tmp_path: Path) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive)
    event = threading.Event()
    event.set()
    ctx, progress = _make_context(settings, repo, storage, cancel_event=event)
    with pytest.raises(TaskCanceledError):
        IngestTerrainTilesHandler().run(ctx)
    assert progress == []
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []
    assert repo.dataset_state(DATASET_ID).status == "processing"


@pytest.mark.parametrize(
    ("cancel_at", "expected_progress", "download_done", "extracted"),
    [
        (15, [5, 15], True, False),
        (25, [5, 15, 20, 25], True, True),
        (30, [5, 15, 20, 25, 30], True, True),
        (50, [5, 15, 20, 25, 30, 50], True, True),
        (70, [5, 15, 20, 25, 30, 50, 70], True, True),
    ],
    ids=["after-download", "after-extract", "after-layout", "after-copy", "before-upload"],
)
def test_cancellation_at_progress_milestones_stops_before_upload(
    tmp_path: Path,
    cancel_at: int,
    expected_progress: list[int],
    download_done: bool,
    extracted: bool,
) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive)
    event = threading.Event()
    seen: list[int] = []

    def cancel_at_milestone(value: int) -> None:
        seen.append(value)
        if value >= cancel_at:
            event.set()

    ctx, _progress = _make_context(
        settings,
        repo,
        storage,
        cancel_event=event,
        progress_callback=cancel_at_milestone,
    )
    with pytest.raises(TaskCanceledError):
        IngestTerrainTilesHandler().run(ctx)
    assert seen == expected_progress
    assert (storage.download_requests == [RAW_KEY]) is download_done
    assert (ctx.input_dir / "extracted" / "layer.json").exists() is extracted
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    assert repo.dataset_state(DATASET_ID).status == "processing"
    assert repo.dataset_state(DATASET_ID).artifact_key is None


def test_cancellation_during_copy_loop_stops_before_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive)
    event = threading.Event()
    ctx, progress = _make_context(settings, repo, storage, cancel_event=event)
    real_copyfile = shutil.copyfile
    copied: list[Path] = []

    def copy_then_cancel(src: Any, dst: Any, *args: Any, **kwargs: Any) -> Any:
        result = real_copyfile(src, dst, *args, **kwargs)
        target = Path(dst)
        if target.is_relative_to(ctx.output_dir / "terrain"):
            copied.append(target)
            event.set()
        return result

    monkeypatch.setattr(shutil, "copyfile", copy_then_cancel)
    with pytest.raises(TaskCanceledError):
        IngestTerrainTilesHandler().run(ctx)
    assert copied, "应至少复制一个瓦片后触发取消"
    assert progress == [5, 15, 20, 25, 30], "取消发生在复制循环中，不应上报 50"
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    assert repo.dataset_state(DATASET_ID).status == "processing"
    staging = ctx.output_dir / "terrain"
    assert (staging / "layer.json").is_file()
    staged_tiles = [path for path in staging.rglob("*.terrain")]
    assert len(staged_tiles) == len(copied)


def test_cancellation_during_upload_is_task_canceled(tmp_path: Path) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive)
    event = threading.Event()
    seen: list[int] = []

    def cancel_on_upload_start(value: int) -> None:
        seen.append(value)
        if value >= 85:
            event.set()

    ctx, _progress = _make_context(
        settings,
        repo,
        storage,
        cancel_event=event,
        progress_callback=cancel_on_upload_start,
    )
    with pytest.raises(TaskCanceledError):
        IngestTerrainTilesHandler().run(ctx)
    assert seen[:8] == [5, 15, 20, 25, 30, 50, 70, 85]
    assert storage.directory_uploads == {}
    assert storage.directory_upload_calls == []
    assert repo.dataset_state(DATASET_ID).status == "processing"
    assert repo.dataset_state(DATASET_ID).artifact_key is None


@pytest.mark.parametrize("cancel_at", [95, 96], ids=["after-upload-done", "on-final-96"])
def test_cancellation_after_upload_never_returns_ready(tmp_path: Path, cancel_at: int) -> None:
    archive = _zip_bytes(_quantized_files())
    settings, repo, storage, _key = _make_env(tmp_path, archive_bytes=archive)
    event = threading.Event()
    seen: list[int] = []

    def cancel_late(value: int) -> None:
        seen.append(value)
        if value >= cancel_at:
            event.set()

    ctx, _progress = _make_context(
        settings,
        repo,
        storage,
        cancel_event=event,
        progress_callback=cancel_late,
    )
    with pytest.raises(TaskCanceledError):
        IngestTerrainTilesHandler().run(ctx)
    assert seen[-1] == cancel_at
    assert all(85 <= value <= 96 for value in seen[7:])
    if cancel_at == 96:
        assert 96 in seen
    else:
        assert 96 not in seen
    # 上传已实际完成，但取消后绝不返回 ready、不写库。
    assert len(storage.directory_uploads) == 3
    assert len(storage.directory_upload_calls) == 1
    assert repo.dataset_state(DATASET_ID).status == "processing"
    assert repo.dataset_state(DATASET_ID).artifact_key is None


# ---------------------------------------------------------------------------
# Worker / JobProcessor 端到端
# ---------------------------------------------------------------------------


def test_worker_pipeline_success_updates_same_dataset_and_cleans_job_dir(
    tmp_path: Path,
) -> None:
    files = _quantized_files(prefix="mytiles/")
    archive = _zip_bytes(files)
    settings, repo, storage, key = _make_env(tmp_path, archive_bytes=archive)
    job = repo.add_job(
        1,
        dataset_id=DATASET_ID,
        job_type="ingest_terrain_tiles",
        queue="heavy",
        params_json={"ignored": True},
    )
    assert job.queue == "heavy"
    processor = _make_processor(settings, repo, storage)
    outcome = processor.handle_message(
        JobMessage(
            job_id=1,
            dataset_id=DATASET_ID,
            job_type="ingest_terrain_tiles",
            trace_id="trace-terrain-tiles",
        ),
        queue="heavy",
    )
    assert outcome == JobOutcome.SUCCEEDED
    state = repo.job_state(1)
    assert state.status == "succeeded" and state.progress == 100
    assert state.started_at is not None and state.finished_at is not None
    assert state.error_message is None

    assert list(repo.datasets) == [DATASET_ID], "直接任务不得创建派生数据集"
    dataset = repo.dataset_state(DATASET_ID)
    assert dataset.id == DATASET_ID and dataset.raw_key == key
    assert dataset.category == "terrain"
    assert dataset.status == "ready"
    assert dataset.artifact_key == f"terrain/{DATASET_ID}"
    assert dataset.srid == 4326
    assert dataset.bbox == pytest.approx(BOUNDS)
    assert dataset.center_lng == pytest.approx(CENTER_LNG)
    assert dataset.center_lat == pytest.approx(CENTER_LAT)
    assert dataset.center_alt is None
    meta = dataset.meta_json
    assert meta["origin"] == "raw-upload"
    assert meta["sourceType"] == "pre_tiled_zip"
    assert meta["terrainFormat"] == "quantized-mesh"
    assert meta["minZoom"] == 0 and meta["maxZoom"] == 1
    assert meta["tileCount"] == 2
    assert meta["tileScheme"] == "tms"
    prefix = f"terrain/{DATASET_ID}"
    expected_keys = {
        f"{prefix}/layer.json",
        f"{prefix}/0/0/0.terrain",
        f"{prefix}/1/1/0.terrain",
    }
    uploaded = {
        key_: value
        for (bucket, key_), value in storage.directory_uploads.items()
        if bucket == "gis-terrain"
    }
    assert set(uploaded) == expected_keys
    assert uploaded[f"{prefix}/layer.json"] == files["mytiles/layer.json"]
    assert uploaded[f"{prefix}/0/0/0.terrain"] == GZIP_TILE
    assert uploaded[f"{prefix}/1/1/0.terrain"] == PLAIN_TILE
    assert not (settings.work_dir / "job_1").exists()


def test_worker_cleans_job_dir_on_failure(tmp_path: Path) -> None:
    archive = _zip_bytes({"layer.json": _layer_bytes(), "0/0/0.jpg": b"bad-extension"})
    settings, repo, storage, _key = _make_env(
        tmp_path,
        archive_bytes=archive,
        settings_overrides={"max_retries": 1},
    )
    repo.add_job(
        1,
        dataset_id=DATASET_ID,
        job_type="ingest_terrain_tiles",
        queue="heavy",
        params_json={},
    )
    processor = _make_processor(settings, repo, storage)
    outcome = processor.handle_message(
        JobMessage(job_id=1, dataset_id=DATASET_ID, job_type="ingest_terrain_tiles"),
        queue="heavy",
    )
    assert outcome == JobOutcome.FAILED
    state = repo.job_state(1)
    assert state.status == "failed"
    assert state.error_message is not None
    assert "HandlerError" in state.error_message
    assert "不支持的瓦片扩展名" in state.error_message
    assert repo.dataset_state(DATASET_ID).status == "failed"
    assert repo.dataset_state(DATASET_ID).artifact_key is None
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    assert not (settings.work_dir / "job_1").exists()
