"""``ingest_imagery_tiles`` 单元测试：ZIP 安全解包、元数据解析、XYZ 归一化与回写。

全部用例只依赖标准库 + 内存 Repository/FakeStorage，不需要 PostgreSQL、GDAL、
RabbitMQ 或真实对象存储。
"""

from __future__ import annotations

import io
import json
import math
import threading
import zipfile
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers import build_default_registry
from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.ingest_imagery_tiles import (
    IngestImageryTilesHandler,
    _bbox_from_tiles,
    _SourceTile,
)
from gis_processor.handlers.ingest_terrain_tiles import IngestTerrainTilesHandler
from gis_processor.metrics import Metrics
from gis_processor.models import Job, JobMessage, JobType
from gis_processor.storage.s3_client import (
    DirectoryUploadResult,
    StorageError,
)
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

DATASET_ID = 42
TILE_BYTES = {
    "png": b"\x89PNG\r\n\x1a\nimagery-tile-png",
    "webp": b"RIFF\x10\x00\x00\x00WEBPimagery-tile",
    "jpg": b"\xff\xd8\xff\xe0imagery-tile-jpg",
}
SOURCE_BBOX = (116.4, 39.9, 116.5, 39.98)
SOURCE_CENTER = (116.45, 39.94, 12.5)


# ---------------------------------------------------------------------------
# ZIP 夹具
# ---------------------------------------------------------------------------


def _zip_bytes(
    entries: dict[str, bytes],
    *,
    symlinks: dict[str, str] | None = None,
    extra_infos: list[zipfile.ZipInfo] | None = None,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
        for name, target in (symlinks or {}).items():
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o120777 << 16
            archive.writestr(info, target)
        for info in extra_infos or []:
            archive.writestr(info, b"extra")
    return buffer.getvalue()


def _metadata_json(**values: Any) -> bytes:
    return json.dumps(values, ensure_ascii=False).encode("utf-8")


def _tilemap_xml(
    *,
    srs: str = "EPSG:3857",
    minx: float = -20037508.342789244,
    miny: float = -20037508.342789244,
    maxx: float = 20037508.342789244,
    maxy: float = 20037508.342789244,
    origin_x: float = -20037508.342789244,
    origin_y: float = -20037508.342789244,
    extension: str = "png",
    orders: tuple[int, ...] = (0, 1),
    service: str = "http://tms.osgeo.org/1.0.0",
) -> bytes:
    tile_sets = "".join(
        f'<TileSet href="{index}" units-per-pixel="1" order="{order}"/>'
        for index, order in enumerate(orders)
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<TileMap version="1.0.0" tilemapservice="{service}">'
        "<Title>tiles</Title><Abstract></Abstract>"
        f"<SRS>{srs}</SRS>"
        f'<BoundingBox minx="{minx}" miny="{miny}" maxx="{maxx}" maxy="{maxy}"/>'
        f'<Origin x="{origin_x}" y="{origin_y}"/>'
        f'<TileFormat width="256" height="256" mime-type="image/{extension}" '
        f'extension="{extension}"/>'
        f'<TileSets profile="mercator">{tile_sets}</TileSets>'
        "</TileMap>"
    ).encode()


# ---------------------------------------------------------------------------
# 环境 / 上下文辅助
# ---------------------------------------------------------------------------


def _make_env(
    tmp_path: Path,
    *,
    raw_bytes: bytes,
    raw_key: str | None = "raw/imagery/pre_tiled.zip",
    dataset_kwargs: dict[str, Any] | None = None,
    settings_overrides: dict[str, Any] | None = None,
):
    settings = make_settings(tmp_path, **(settings_overrides or {}))
    repo = InMemoryRepository()
    key = raw_key if raw_key is not None else "raw/imagery/pre_tiled.zip"
    fixture = tmp_path / "raw-fixtures" / "source.zip"
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_bytes(raw_bytes)
    storage = FakeStorage({key: fixture})
    dataset: dict[str, Any] = {
        "category": "imagery",
        "raw_key": raw_key,
        "status": "processing",
        "srid": 4326,
        "bbox": SOURCE_BBOX,
        "center_lng": SOURCE_CENTER[0],
        "center_lat": SOURCE_CENTER[1],
        "center_alt": SOURCE_CENTER[2],
    }
    dataset.update(dataset_kwargs or {})
    repo.add_dataset(DATASET_ID, **dataset)
    return settings, repo, storage, key


def _make_context(
    settings: Any,
    repo: InMemoryRepository,
    storage: Any,
    *,
    params: dict[str, Any] | None = None,
    dataset_id: int = DATASET_ID,
    job_dataset_id: int | None = None,
    job_id: int = 1,
    cancel_event: threading.Event | None = None,
    progress_callback: Any = None,
) -> tuple[JobContext, list[int]]:
    event = cancel_event or threading.Event()
    job = Job(
        id=job_id,
        dataset_id=dataset_id if job_dataset_id is None else job_dataset_id,
        job_type="ingest_imagery_tiles",
        queue="heavy",
        params_json=dict(params or {}),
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
    *,
    params: dict[str, Any] | None = None,
    dataset_id: int = DATASET_ID,
    **context_kwargs: Any,
):
    ctx, progress = _make_context(
        settings, repo, storage, params=params, dataset_id=dataset_id, **context_kwargs
    )
    update = IngestImageryTilesHandler().run(ctx)
    return update, ctx, progress


def _assert_progress(progress: list[int]) -> None:
    assert progress, "必须上报进度"
    assert progress == sorted(progress), f"进度必须单调不减: {progress}"
    assert progress[0] == 5 and progress[-1] == 96, progress
    assert all(0 <= value <= 100 for value in progress)


def _uploaded(storage: FakeStorage, relative: str, dataset_id: int = DATASET_ID) -> bytes:
    return storage.directory_uploads[("gis-cog", f"tiles/{dataset_id}/{relative}")]


# ---------------------------------------------------------------------------
# 成功路径
# ---------------------------------------------------------------------------


def test_handler_job_type_and_manual_registration() -> None:
    handler = IngestImageryTilesHandler()
    assert handler.job_type == "ingest_imagery_tiles"
    registry = HandlerRegistry()
    registry.register(handler)
    assert registry.get("ingest_imagery_tiles") is handler


def test_default_registry_registers_new_operators_in_control_plane_order() -> None:
    registry = build_default_registry()
    job_types = list(registry.job_types())
    assert len(job_types) == 18
    assert job_types.index("ingest_imagery_tiles") == job_types.index("build_imagery_tiles") + 1
    assert job_types.index("ingest_terrain_tiles") == job_types.index("build_terrain") + 1
    assert isinstance(registry.get("ingest_imagery_tiles"), IngestImageryTilesHandler)
    assert isinstance(registry.get("ingest_terrain_tiles"), IngestTerrainTilesHandler)
    assert JobType.INGEST_IMAGERY_TILES.value == "ingest_imagery_tiles"
    assert JobType.INGEST_TERRAIN_TILES.value == "ingest_terrain_tiles"


def test_basic_xyz_success_meta_upload_and_bbox_from_tiles(tmp_path: Path) -> None:
    tiles = {
        "0/0/0.png": b"z0-tile",
        "1/0/0.png": b"z1-00",
        "1/1/0.png": b"z1-10",
        "1/0/1.png": b"z1-01",
        "1/1/1.png": b"z1-11",
    }
    settings, repo, storage, key = _make_env(tmp_path, raw_bytes=_zip_bytes(tiles))
    update, ctx, progress = _run(
        settings, repo, storage, params={"sourceDatasetId": 1, "unknown": {"x": 1}}
    )
    assert update.status == "ready"
    assert update.artifact_key == f"tiles/{DATASET_ID}"
    assert update.srid == 3857
    assert update.bbox == pytest.approx((-180.0, -85.0511287798066, 180.0, 85.0511287798066))
    assert update.center_lng is None and update.center_lat is None and update.center_alt is None
    meta = update.meta_json
    assert meta["kind"] == "imagery_tiles"
    assert meta["generator"] == "ingest_imagery_tiles"
    assert meta["sourceType"] == "pre_tiled_zip"
    assert meta["tileFormat"] == "png"
    assert meta["tileScheme"] == "xyz"
    assert meta["artifactTileScheme"] == "xyz"
    assert meta["minZoom"] == 0 and meta["maxZoom"] == 1
    assert meta["tileCount"] == 5
    assert meta["tilesPerZoom"] == {"0": 1, "1": 4}
    assert meta["fileCount"] == 5
    assert meta["totalBytes"] == sum(len(value) for value in tiles.values())
    assert meta["artifactKey"] == f"tiles/{DATASET_ID}"
    assert meta["sourceKey"] == key
    assert meta["bbox"] == list(update.bbox)
    assert meta["wgs84Bounds"] == list(update.bbox)
    assert meta["bboxSource"] == "tiles"
    assert "warnings" not in meta and "tmsNormalized" not in meta
    _assert_progress(progress)
    # 只上传到 gis-cog 的 tiles/{id}，且每个瓦片字节完全一致。
    assert all(bucket == "gis-cog" for bucket, _ in storage.directory_uploads)
    assert {
        key_.removeprefix(f"tiles/{DATASET_ID}/") for _, key_ in storage.directory_uploads
    } == set(tiles)
    for relative, data in tiles.items():
        assert _uploaded(storage, relative) == data
        assert (ctx.output_dir / "tiles" / relative).read_bytes() == data
    assert storage.upload_requests == []
    call = storage.directory_upload_calls[-1]
    assert call["bucket"] == "gis-cog" and call["prefix"] == f"tiles/{DATASET_ID}"
    assert storage.download_requests == [key]
    # 直接调用 Handler 只返回增量 update，不写库、不改动原有地理字段。
    dataset = repo.dataset_state(DATASET_ID)
    assert dataset.status == "processing" and dataset.artifact_key is None
    assert dataset.bbox == SOURCE_BBOX
    assert (dataset.center_lng, dataset.center_lat, dataset.center_alt) == pytest.approx(
        SOURCE_CENTER
    )


def test_wrapped_directory_layout_and_hidden_extra_files_ignored(tmp_path: Path) -> None:
    tiles = {"export/0/0/0.png": b"wrapped-0", "export/1/1/0.png": b"wrapped-1"}
    entries = {
        **tiles,
        "export/README.txt": b"readme",
        "export/preview.png": b"preview-not-a-tile",
        "export/leaflet.html": b"<html></html>",
        "export/.DS_Store": b"junk",
        "export/__MACOSX/0/0/1.png": b"macos-junk",
        "export/1/1/0.png.aux.xml": b"aux",
    }
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, progress = _run(settings, repo, storage)
    assert update.artifact_key == f"tiles/{DATASET_ID}"
    assert set(storage.directory_uploads) == {
        ("gis-cog", f"tiles/{DATASET_ID}/0/0/0.png"),
        ("gis-cog", f"tiles/{DATASET_ID}/1/1/0.png"),
    }
    assert update.meta_json["tileCount"] == 2
    assert update.meta_json["minZoom"] == 0 and update.meta_json["maxZoom"] == 1
    _assert_progress(progress)


def test_metadata_at_root_with_tiles_subdirectory(tmp_path: Path) -> None:
    entries = {
        "metadata.json": _metadata_json(
            tileScheme="xyz", tileFormat="webp", bounds=[116.1, 39.7, 116.7, 40.2]
        ),
        "tiles/0/0/0.webp": b"webp-0",
        "tiles/1/0/0.webp": b"webp-1",
    }
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    assert update.artifact_key == f"tiles/{DATASET_ID}"
    assert update.meta_json["tileFormat"] == "webp"
    assert update.meta_json["tileScheme"] == "xyz"
    assert update.meta_json["bboxSource"] == "metadata.json"
    assert update.bbox == pytest.approx((116.1, 39.7, 116.7, 40.2))
    assert set(storage.directory_uploads) == {
        ("gis-cog", f"tiles/{DATASET_ID}/0/0/0.webp"),
        ("gis-cog", f"tiles/{DATASET_ID}/1/0/0.webp"),
    }


def test_metadata_json_bounds_and_camel_case_bbox(tmp_path: Path) -> None:
    entries = {
        "metadata.json": _metadata_json(
            tileScheme="xyz",
            tileFormat="jpg",
            bbox=[116.2, 39.8, 116.6, 40.1],
            minZoom=0,
            maxZoom=1,
            tileSize=256,
        ),
        "0/0/0.jpg": b"jpg-0",
        "1/0/0.jpg": b"jpg-1",
        "1/0/1.jpg": b"jpg-2",
    }
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    meta = update.meta_json
    assert update.bbox == pytest.approx((116.2, 39.8, 116.6, 40.1))
    assert meta["bboxSource"] == "metadata.json"
    assert meta["tileFormat"] == "jpg"
    assert meta["tileSize"] == 256
    assert meta["minZoom"] == 0 and meta["maxZoom"] == 1
    assert meta["tileCount"] == 3
    assert "warnings" not in meta


def test_tilejson_metadata_fields(tmp_path: Path) -> None:
    entries = {
        "metadata.json": _metadata_json(
            tilejson="3.0.0",
            scheme="xyz",
            format="png",
            minzoom=0,
            maxzoom=1,
            bounds=[116.0, 39.5, 117.0, 40.5],
            tiles=["{z}/{x}/{y}.png"],
        ),
        "0/0/0.png": b"tile-0",
        "1/1/0.png": b"tile-1",
    }
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    assert update.bbox == pytest.approx((116.0, 39.5, 117.0, 40.5))
    assert update.meta_json["tileFormat"] == "png"
    assert update.meta_json["tileScheme"] == "xyz"


def test_tms_tilemapresource_flips_y_and_reads_gdal_degree_bbox(tmp_path: Path) -> None:
    entries = {
        "tilemapresource.xml": _tilemap_xml(
            srs="EPSG:3857",
            minx=116.2,
            miny=39.8,
            maxx=116.6,
            maxy=40.1,
            origin_x=116.2,
            origin_y=39.8,
            extension="png",
            orders=(1,),
        ),
        "1/0/0.png": b"tms-sw",
        "1/1/0.png": b"tms-se",
    }
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, ctx, progress = _run(settings, repo, storage)
    meta = update.meta_json
    assert update.bbox == pytest.approx((116.2, 39.8, 116.6, 40.1))
    assert meta["bboxSource"] == "tilemapresource.xml"
    assert meta["tileScheme"] == "tms"
    assert meta["artifactTileScheme"] == "xyz"
    assert meta["tmsNormalized"] is True
    assert meta["tileFormat"] == "png"
    assert meta["tileSize"] == 256
    assert meta["minZoom"] == 1 and meta["maxZoom"] == 1
    # TMS y=0（南）在 XYZ 中应为 y=1（南半球在底部）。
    assert set(storage.directory_uploads) == {
        ("gis-cog", f"tiles/{DATASET_ID}/1/0/1.png"),
        ("gis-cog", f"tiles/{DATASET_ID}/1/1/1.png"),
    }
    assert _uploaded(storage, "1/0/1.png") == b"tms-sw"
    assert _uploaded(storage, "1/1/1.png") == b"tms-se"
    assert (ctx.output_dir / "tiles" / "1" / "0" / "1.png").read_bytes() == b"tms-sw"
    _assert_progress(progress)


def test_tms_tilemapresource_meter_bbox_is_converted_to_wgs84(tmp_path: Path) -> None:
    entries = {
        "tilemapresource.xml": _tilemap_xml(
            srs="EPSG:3857",
            minx=12930000.0,
            miny=4800000.0,
            maxx=12980000.0,
            maxy=4860000.0,
            origin_x=12930000.0,
            origin_y=4800000.0,
            orders=(1,),
        ),
        "1/1/0.png": b"meter-tile",
    }
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    assert update.bbox == pytest.approx(
        (
            12930000.0 / 20037508.342789244 * 180.0,
            math.degrees(math.atan(math.sinh(4800000.0 / 6378137.0))),
            12980000.0 / 20037508.342789244 * 180.0,
            math.degrees(math.atan(math.sinh(4860000.0 / 6378137.0))),
        ),
        rel=1e-9,
    )
    assert update.meta_json["tileScheme"] == "tms"
    assert set(storage.directory_uploads) == {("gis-cog", f"tiles/{DATASET_ID}/1/1/1.png")}


def test_tilemapresource_top_left_origin_is_xyz_and_no_flip(tmp_path: Path) -> None:
    entries = {
        "tilemapresource.xml": _tilemap_xml(
            origin_x=-20037508.342789244,
            origin_y=20037508.342789244,
            orders=(1,),
        ),
        "1/0/0.png": b"xyz-nw",
        "1/1/0.png": b"xyz-ne",
    }
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    assert update.meta_json["tileScheme"] == "xyz"
    assert "tmsNormalized" not in update.meta_json
    assert set(storage.directory_uploads) == {
        ("gis-cog", f"tiles/{DATASET_ID}/1/0/0.png"),
        ("gis-cog", f"tiles/{DATASET_ID}/1/1/0.png"),
    }


def test_metadata_json_scheme_overrides_xml_and_conflict_warns(tmp_path: Path) -> None:
    entries = {
        "metadata.json": _metadata_json(tileScheme="xyz", bounds=[1.0, 2.0, 3.0, 4.0]),
        "tilemapresource.xml": _tilemap_xml(
            minx=1.0, miny=2.0, maxx=3.0, maxy=4.0, origin_x=1.0, origin_y=2.0, orders=(1,)
        ),
        "1/0/0.png": b"json-wins",
    }
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    assert update.meta_json["tileScheme"] == "xyz"
    assert "tileScheme 不一致" in " ".join(update.meta_json["warnings"])
    assert set(storage.directory_uploads) == {("gis-cog", f"tiles/{DATASET_ID}/1/0/0.png")}


@pytest.mark.parametrize(
    ("entries", "expected_bbox"),
    [
        (
            {"1/0/1.png": b"a", "1/1/1.png": b"b"},
            (-180.0, -85.0511287798066, 180.0, 0.0),
        ),
        (
            {"1/0/0.png": b"a", "1/1/0.png": b"b"},
            (-180.0, 0.0, 180.0, 85.0511287798066),
        ),
        (
            {"2/1/2.png": b"a", "2/2/2.png": b"b"},
            (-90.0, -66.51326044311186, 90.0, 0.0),
        ),
    ],
)
def test_bbox_from_tiles_union(tmp_path: Path, entries: dict[str, bytes], expected_bbox) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    assert update.bbox == pytest.approx(expected_bbox, abs=1e-9)
    assert update.meta_json["bboxSource"] == "tiles"


def test_metadata_format_mismatch_and_zoom_claims_only_warn(tmp_path: Path) -> None:
    entries = {
        "metadata.json": _metadata_json(tileFormat="webp", minZoom=2, maxZoom=4, tileSize=300),
        "0/0/0.png": b"png-tile",
        "1/0/0.png": b"png-tile-1",
    }
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    meta = update.meta_json
    assert meta["tileFormat"] == "png"
    assert meta["minZoom"] == 0 and meta["maxZoom"] == 1
    assert meta["tileSize"] == 300
    warnings = " ".join(meta["warnings"])
    assert "tileFormat" in warnings and "minZoom" in warnings and "tileSize" in warnings
    assert set(storage.directory_uploads) == {
        ("gis-cog", f"tiles/{DATASET_ID}/0/0/0.png"),
        ("gis-cog", f"tiles/{DATASET_ID}/1/0/0.png"),
    }


def test_unit_lowercase_normalized_in_output_keys(tmp_path: Path) -> None:
    entries = {"0/0/0.PNG": b"upper-ext"}
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    assert update.meta_json["tileFormat"] == "png"
    assert set(storage.directory_uploads) == {("gis-cog", f"tiles/{DATASET_ID}/0/0/0.png")}


def test_paths_with_leading_zeros_are_normalized(tmp_path: Path) -> None:
    entries = {"00/00/00.png": b"zero-padded"}
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    assert update.meta_json["minZoom"] == 0 and update.meta_json["tileCount"] == 1
    assert set(storage.directory_uploads) == {("gis-cog", f"tiles/{DATASET_ID}/0/0/0.png")}


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("category", ["vector", "terrain", "model_3d", "gravity_field", "geology"])
def test_wrong_dataset_category_rejected_before_io(tmp_path: Path, category: str) -> None:
    settings, repo, storage, _key = _make_env(
        tmp_path, raw_bytes=_zip_bytes({"0/0/0.png": b"x"}), dataset_kwargs={"category": category}
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="仅支持 imagery"):
        IngestImageryTilesHandler().run(ctx)
    assert storage.download_requests == [] and storage.directory_uploads == {}


def test_job_dataset_mismatch_rejected_before_io(tmp_path: Path) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes({"0/0/0.png": b"x"}))
    ctx, _progress = _make_context(settings, repo, storage, job_dataset_id=DATASET_ID + 1)
    with pytest.raises(HandlerError, match="直接重任务"):
        IngestImageryTilesHandler().run(ctx)
    assert storage.download_requests == []


@pytest.mark.parametrize(
    "raw_key",
    [
        None,
        "",
        "   ",
        " raw/imagery/a.zip",
        "raw/imagery/a.zip ",
        "https://example.com/a.zip",
        "/vsi3/gis-raw/a.zip",
        "raw/../a.zip",
        "raw\\imagery\\a.zip",
        "raw/imagery/a.tar",
        "raw/imagery/a.geojson",
        "raw/imagery/a.raster",
    ],
)
def test_missing_or_unsafe_raw_key_rejected_before_io(tmp_path: Path, raw_key: Any) -> None:
    settings, repo, storage, _key = _make_env(
        tmp_path, raw_bytes=_zip_bytes({"0/0/0.png": b"x"}), raw_key=raw_key
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError):
        IngestImageryTilesHandler().run(ctx)
    assert storage.download_requests == []


def test_download_failure_is_wrapped_as_handler_error(tmp_path: Path) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes({"0/0/0.png": b"x"}))
    storage.raw_files.clear()
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="下载"):
        IngestImageryTilesHandler().run(ctx)


def test_non_zip_bytes_with_zip_suffix_rejected(tmp_path: Path) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=b"not a zip")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="不是合法的 ZIP"):
        IngestImageryTilesHandler().run(ctx)
    assert storage.directory_uploads == {}


def test_empty_archive_and_hidden_only_archive_rejected(tmp_path: Path) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes({}))
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="归档为空"):
        IngestImageryTilesHandler().run(ctx)

    settings, repo, storage, _key = _make_env(
        tmp_path / "hidden",
        raw_bytes=_zip_bytes({".hidden/0/0/0.png": b"x", "__MACOSX/0/0/0.png": b"y"}),
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="未找到形如"):
        IngestImageryTilesHandler().run(ctx)


# ---------------------------------------------------------------------------
# 瓦片布局 / 内容校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entries", "match"),
    [
        ({"README.txt": b"no tiles"}, "未找到形如"),
        ({"preview.png": b"not-a-tile"}, "未找到形如"),
        ({"0/0/0.gif": b"gif"}, "不支持的瓦片格式"),
        ({"0/0/0.jpeg": b"jpeg"}, "不支持的瓦片格式"),
        ({"0/0/0.png": b"a", "1/0/0.webp": b"b"}, "只能包含一种瓦片格式"),
        ({"23/0/0.png": b"z too high"}, "缩放级别越界"),
        ({"1/2/0.png": b"x too high"}, "行列号越界"),
        ({"1/0/2.png": b"y too high"}, "行列号越界"),
        ({"0/0/0.png": b""}, "为空"),
        ({"a/0/0/0.png": b"a", "b/0/0/0.png": b"b"}, "多个瓦片目录"),
        ({"0/0/0.png": b"a", "00/00/00.png": b"b"}, "重复"),
    ],
)
def test_invalid_tile_layouts_rejected(
    tmp_path: Path, entries: dict[str, bytes], match: str
) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match=match):
        IngestImageryTilesHandler().run(ctx)
    assert storage.directory_uploads == {}


# ---------------------------------------------------------------------------
# 元数据校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("metadata", "match"),
    [
        (b"{not json", "不是合法 JSON"),
        (b"[]", "必须是 JSON 对象"),
        (_metadata_json(tileScheme="quadtree"), "不支持的 tileScheme"),
        (_metadata_json(bounds=[1, 2, 3]), "4 个数值"),
        (_metadata_json(bounds=[1, 2, "3", 4]), "只能包含数值"),
        (_metadata_json(bounds=[1, 2, 3, True]), "只能包含数值"),
        (_metadata_json(bounds=[1, 2, 3, float("nan")]), "NaN/Inf"),
        (_metadata_json(bounds=[4, 2, 3, 4]), "bbox 非法"),
        (_metadata_json(bounds=[-200, 2, 3, 4]), "经度范围"),
        (_metadata_json(bounds=[1, 2, 3, 100]), "范围"),
        (_metadata_json(minZoom=3, maxZoom=1), "minZoom"),
        (_metadata_json(minZoom="0"), "缩放级别"),
        (_metadata_json(tileSize=0), "tileSize"),
    ],
)
def test_invalid_metadata_json_rejected(tmp_path: Path, metadata: bytes, match: str) -> None:
    entries = {"metadata.json": metadata, "0/0/0.png": b"tile"}
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match=match):
        IngestImageryTilesHandler().run(ctx)
    assert storage.directory_uploads == {}


def test_oversized_metadata_json_rejected(tmp_path: Path) -> None:
    entries = {"metadata.json": b" " * (1024 * 1024 + 1), "0/0/0.png": b"tile"}
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="大小上限"):
        IngestImageryTilesHandler().run(ctx)


@pytest.mark.parametrize(
    ("xml", "match"),
    [
        (b"<TileMap><SRS>EPSG:3857</SRS>", "解析失败"),
        (b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><TileMap/>', "DOCTYPE"),
        (b"<NotTileMap/>", "根元素必须为 TileMap"),
        (_tilemap_xml(srs="EPSG:4326"), "WGS84"),
        (_tilemap_xml(srs="EPSG:32650"), "不受支持"),
        (_tilemap_xml(srs="CUSTOM_CRS"), "无法识别"),
        (b"<TileMap><SRS>EPSG:3857</SRS><BoundingBox minx='1' miny='2'/></TileMap>", "四个数值"),
        (
            b"<TileMap><SRS>EPSG:3857</SRS>"
            b"<BoundingBox minx='a' miny='2' maxx='3' maxy='4'/></TileMap>",
            "不是合法数值",
        ),
        (_tilemap_xml(minx=4.0, maxx=3.0), "bbox 非法"),
        (_tilemap_xml(minx=1e9, maxx=1e9 + 1), "Web Mercator"),
    ],
)
def test_invalid_tilemapresource_rejected(tmp_path: Path, xml: bytes, match: str) -> None:
    entries = {"tilemapresource.xml": xml, "0/0/0.png": b"tile"}
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match=match):
        IngestImageryTilesHandler().run(ctx)
    assert storage.directory_uploads == {}


def test_metadata_json_without_bounds_is_ok_and_tiles_used(tmp_path: Path) -> None:
    entries = {
        "metadata.json": _metadata_json(tileScheme="xyz", tileFormat="webp"),
        "0/0/0.webp": b"tile",
    }
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    update, _ctx, _progress = _run(settings, repo, storage)
    assert update.meta_json["bboxSource"] == "tiles"
    assert update.meta_json["tileFormat"] == "webp"


# ---------------------------------------------------------------------------
# ZIP 安全
# ---------------------------------------------------------------------------


def test_zip_slip_and_absolute_members_rejected(tmp_path: Path) -> None:
    for bad_name in ("../evil.png", "0/../../evil.png", "/abs/0/0/0.png", "C:/evil/0/0/0.png"):
        zip_bytes = _zip_bytes({bad_name: b"evil"})
        settings, repo, storage, _key = _make_env(
            tmp_path / bad_name.replace("/", "_"), raw_bytes=zip_bytes
        )
        ctx, _progress = _make_context(settings, repo, storage)
        with pytest.raises(HandlerError, match="安全解包失败"):
            IngestImageryTilesHandler().run(ctx)
        assert storage.directory_uploads == {}


def test_zip_symlink_member_rejected(tmp_path: Path) -> None:
    zip_bytes = _zip_bytes({"0/0/0.png": b"tile"}, symlinks={"0/0/1.png": "0/0/0.png"})
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=zip_bytes)
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="符号链接"):
        IngestImageryTilesHandler().run(ctx)


def test_zip_file_count_and_extract_size_limits_enforced(tmp_path: Path) -> None:
    entries = {f"0/0/{index}.png": b"x" for index in range(3)}
    settings, repo, storage, _key = _make_env(
        tmp_path / "count",
        raw_bytes=_zip_bytes(entries),
        settings_overrides={"max_zip_files": 2},
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="MAX_ZIP_FILES"):
        IngestImageryTilesHandler().run(ctx)

    settings, repo, storage, _key = _make_env(
        tmp_path / "size",
        raw_bytes=_zip_bytes({"0/0/0.png": b"x" * 100}),
        settings_overrides={"max_extract_bytes": 10},
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="MAX_EXTRACT_BYTES"):
        IngestImageryTilesHandler().run(ctx)


# ---------------------------------------------------------------------------
# 上传与取消
# ---------------------------------------------------------------------------


def test_upload_exception_is_wrapped_as_handler_error(tmp_path: Path) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes({"0/0/0.png": b"x"}))

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise StorageError("s3 down")

    storage.upload_directory = boom  # type: ignore[method-assign]
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="上传预切片栅格瓦片到桶 gis-cog 失败"):
        IngestImageryTilesHandler().run(ctx)


@pytest.mark.parametrize(
    "mutation",
    ["bucket", "prefix", "file_count", "total_bytes", "uploaded_keys", "missing_key"],
)
def test_upload_result_mismatch_rejected(tmp_path: Path, mutation: str) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes({"0/0/0.png": b"x"}))

    def tampered(*args: Any, **kwargs: Any) -> DirectoryUploadResult:
        result = FakeStorage.upload_directory(storage, *args, **kwargs)
        keys = list(result.uploaded_keys)
        if mutation == "bucket":
            return DirectoryUploadResult(
                "gis-wrong",
                result.prefix,
                result.file_count,
                result.total_bytes,
                result.uploaded_keys,
            )
        if mutation == "prefix":
            return DirectoryUploadResult(
                result.bucket,
                "tiles/999",
                result.file_count,
                result.total_bytes,
                result.uploaded_keys,
            )
        if mutation == "file_count":
            return DirectoryUploadResult(
                result.bucket,
                result.prefix,
                result.file_count + 1,
                result.total_bytes,
                result.uploaded_keys,
            )
        if mutation == "total_bytes":
            return DirectoryUploadResult(
                result.bucket,
                result.prefix,
                result.file_count,
                result.total_bytes + 1,
                result.uploaded_keys,
            )
        if mutation == "uploaded_keys":
            return DirectoryUploadResult(
                result.bucket,
                result.prefix,
                result.file_count,
                result.total_bytes,
                tuple(keys[:-1]) if len(keys) > 1 else ("tiles/42/9/9/9.png",),
            )
        return DirectoryUploadResult(
            result.bucket,
            result.prefix,
            result.file_count,
            result.total_bytes,
            (*tuple(keys), "tiles/42/extra.png"),
        )

    storage.upload_directory = tampered  # type: ignore[method-assign]
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="上传结果校验失败"):
        IngestImageryTilesHandler().run(ctx)


def test_cancel_before_download(tmp_path: Path) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes({"0/0/0.png": b"x"}))
    event = threading.Event()
    event.set()
    ctx, _progress = _make_context(settings, repo, storage, cancel_event=event)
    with pytest.raises(TaskCanceledError):
        IngestImageryTilesHandler().run(ctx)
    assert storage.download_requests == [] and storage.directory_uploads == {}


def test_cancel_after_extraction_stops_before_upload(tmp_path: Path) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes({"0/0/0.png": b"x"}))
    event = threading.Event()

    def cancel_at_25(value: int) -> None:
        if value >= 25:
            event.set()

    ctx, _progress = _make_context(
        settings, repo, storage, cancel_event=event, progress_callback=cancel_at_25
    )
    with pytest.raises(TaskCanceledError):
        IngestImageryTilesHandler().run(ctx)
    assert storage.download_requests == ["raw/imagery/pre_tiled.zip"]
    assert storage.directory_uploads == {} and storage.directory_upload_calls == []


def test_cancel_during_upload_normalizes_to_task_canceled(tmp_path: Path) -> None:
    entries = {"0/0/0.png": b"x", "1/0/0.png": b"y"}
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_zip_bytes(entries))
    event = threading.Event()

    def cancel_on_upload(value: int) -> None:
        if value >= 75:
            event.set()

    ctx, _progress = _make_context(
        settings, repo, storage, cancel_event=event, progress_callback=cancel_on_upload
    )
    with pytest.raises(TaskCanceledError):
        IngestImageryTilesHandler().run(ctx)


# ---------------------------------------------------------------------------
# Worker 端到端
# ---------------------------------------------------------------------------


def _make_processor(settings: Any, repo: InMemoryRepository, storage: Any) -> JobProcessor:
    registry = HandlerRegistry()
    registry.register(IngestImageryTilesHandler())
    return JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )


def test_worker_pipeline_success_updates_same_dataset_and_cleans_job_dir(tmp_path: Path) -> None:
    entries = {"0/0/0.png": b"zero", "1/1/0.png": b"one"}
    settings, repo, storage, key = _make_env(
        tmp_path, raw_bytes=_zip_bytes(entries), dataset_kwargs={"meta_json": {"origin": "upload"}}
    )
    job = repo.add_job(
        1,
        dataset_id=DATASET_ID,
        job_type="ingest_imagery_tiles",
        queue="heavy",
        params_json={},
    )
    assert job.queue == "heavy"
    processor = _make_processor(settings, repo, storage)
    outcome = processor.handle_message(
        JobMessage(
            job_id=1,
            dataset_id=DATASET_ID,
            job_type="ingest_imagery_tiles",
            trace_id="trace-imagery",
        ),
        queue="heavy",
    )
    assert outcome == JobOutcome.SUCCEEDED
    state = repo.job_state(1)
    assert state.status == "succeeded" and state.progress == 100
    assert state.started_at is not None and state.finished_at is not None
    assert state.error_message is None
    assert list(repo.datasets) == [DATASET_ID]
    dataset = repo.dataset_state(DATASET_ID)
    assert dataset.status == "ready"
    assert dataset.artifact_key == f"tiles/{DATASET_ID}"
    assert dataset.srid == 3857
    assert dataset.bbox == pytest.approx((-180.0, -85.0511287798066, 180.0, 85.0511287798066))
    assert dataset.raw_key == key
    meta = dataset.meta_json
    assert meta["origin"] == "upload"
    assert meta["sourceType"] == "pre_tiled_zip"
    assert meta["tileFormat"] == "png"
    assert meta["tileCount"] == 2
    assert set(storage.directory_uploads) == {
        ("gis-cog", f"tiles/{DATASET_ID}/0/0/0.png"),
        ("gis-cog", f"tiles/{DATASET_ID}/1/1/0.png"),
    }
    assert not (settings.work_dir / "job_1").exists()


# ---------------------------------------------------------------------------
# 纯函数补充
# ---------------------------------------------------------------------------


def test_bbox_from_tiles_respects_tms_flip() -> None:
    tiles = [_SourceTile(path=Path("x"), relative="1/0/0.png", z=1, x=0, y=0, ext="png", size=1)]
    assert _bbox_from_tiles(tiles, source_scheme="tms") == pytest.approx(
        (-180.0, -85.0511287798066, 0.0, 0.0)
    )
    assert _bbox_from_tiles(tiles, source_scheme="xyz") == pytest.approx(
        (-180.0, 0.0, 0.0, 85.0511287798066)
    )
