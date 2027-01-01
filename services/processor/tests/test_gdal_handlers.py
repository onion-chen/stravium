"""真实 GDAL 管线测试：probe（矢量/栅格/ZIP）、build_cog（重投影、COG 校验）与安全约束。

真实 GDAL 工具由 ``gdal_bin_dir`` fixture 定位；对象存储与数据库使用内存替身，
因此无需启动外部服务即可运行。真实 PostGIS 导入测试见
``tests/test_postgis_integration.py``。
"""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import (
    SAMPLE_GEOJSON_3857,
    SAMPLE_GEOJSON_4326,
    FakeStorage,
    InMemoryRepository,
    create_geotiff,
    create_shapefile_zip,
    make_settings,
    run_gdal_tool,
    write_geojson,
)

from gis_processor.handlers.base import (
    GdalNotFoundError,
    GdalRunner,
    GdalTimeoutError,
    HandlerError,
    TaskCanceledError,
    build_ogr_postgres_conninfo,
)
from gis_processor.handlers.build_cog import BuildCogHandler
from gis_processor.handlers.common import locate_vector_source
from gis_processor.handlers.ingest_vector import (
    build_ogr2ogr_command,
)
from gis_processor.handlers.probe import ProbeHandler
from gis_processor.metrics import Metrics
from gis_processor.models import JobMessage
from gis_processor.storage.s3_client import StorageError
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController


def _run_job(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    handler: Any,
    *,
    job_id: int = 1,
    dataset_id: int = 1,
) -> tuple[JobOutcome, Metrics]:
    job = repo.job_state(job_id)
    metrics = Metrics(registry=CollectorRegistry())
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=_registry(handler),
        metrics=metrics,
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )
    outcome = processor.handle_message(
        JobMessage(
            job_id=job_id,
            dataset_id=dataset_id,
            job_type=job.job_type,
            trace_id="trace-gdal",
        ),
        queue=job.queue,
    )
    return outcome, metrics


def _registry(handler: Any) -> Any:
    from gis_processor.handlers.base import HandlerRegistry

    registry = HandlerRegistry()
    registry.register(handler)
    return registry


def _uploaded_gdalinfo(bin_dir: Path, data: bytes, tmp_path: Path) -> dict[str, Any]:
    path = tmp_path / "uploaded-cog.tif"
    path.write_bytes(data)
    raw = run_gdal_tool(bin_dir, ["gdalinfo", "-json", str(path)])
    return json.loads(raw.lstrip("\ufeff"))


# ----------------------------------------------------------------------
# probe
# ----------------------------------------------------------------------


def test_probe_raster_extracts_srid_bbox_and_band_metadata(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    source = create_geotiff(
        gdal_bin_dir,
        tmp_path / "sample.tif",
        width=24,
        height=16,
        bands=2,
        bounds=(116.0, 40.0, 117.0, 39.0),
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/sample.tif")
    repo.add_job(1, dataset_id=1, job_type="probe", queue="light")
    storage = FakeStorage({"raw/sample.tif": source})

    outcome, metrics = _run_job(gdal_settings, repo, storage, ProbeHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.srid == 4326
    assert dataset.bbox == pytest.approx((116.0, 39.0, 117.0, 40.0), abs=1e-6)
    meta = dataset.meta_json
    assert meta["kind"] == "raster"
    assert meta["driver"] == "GTiff"
    assert meta["width"] == 24 and meta["height"] == 16
    assert meta["bandCount"] == 2
    assert [band["index"] for band in meta["bands"]] == [1, 2]
    assert all(band["type"] == "Byte" for band in meta["bands"])
    assert all(band["blockSize"] == [24, 16] or band["blockSize"] for band in meta["bands"])
    assert storage.download_requests == ["raw/sample.tif"]
    assert storage.uploaded == {}
    assert repo.job_state(1).progress == 100
    assert not (gdal_settings.work_dir / "job_1").exists()
    assert (
        metrics.registry.get_sample_value(
            "gis_jobs_total", {"job_type": "probe", "status": "succeeded"}
        )
        == 1.0
    )
    assert (
        metrics.registry.get_sample_value("gis_job_duration_seconds_count", {"job_type": "probe"})
        == 1.0
    )


def test_probe_vector_4326_uses_layer_extent_without_reproject(
    tmp_path: Path, gdal_settings: Any
) -> None:
    source = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    repo.add_job(1, dataset_id=1, job_type="probe", queue="light")
    storage = FakeStorage({"raw/cities.geojson": source})

    outcome, _ = _run_job(gdal_settings, repo, storage, ProbeHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.srid == 4326
    assert dataset.bbox == pytest.approx((116.0, 39.0, 117.0, 40.0), abs=1e-6)
    meta = dataset.meta_json
    assert meta["kind"] == "vector"
    assert meta["featureCount"] == 2
    assert meta["geometryType"] == "Point"
    assert meta["fields"] == [
        {"name": "name", "type": "String", "nullable": True},
        {"name": "pop", "type": "Integer", "nullable": True},
    ]
    assert meta["driver"] == "GeoJSON"
    assert meta["layerName"] == "cities"
    assert meta["layerCount"] == 1
    assert dataset.table_name is None


def test_probe_vector_reprojects_wgs84_bbox_for_projected_layer(
    tmp_path: Path, gdal_settings: Any
) -> None:
    source = write_geojson(tmp_path / "cities3857.geojson", SAMPLE_GEOJSON_3857)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities3857.geojson")
    repo.add_job(1, dataset_id=1, job_type="probe", queue="light")
    storage = FakeStorage({"raw/cities3857.geojson": source})

    outcome, _ = _run_job(gdal_settings, repo, storage, ProbeHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.srid == 3857
    # 源坐标为 Web Mercator（lon 100..105, lat 30..35），bbox 必须是重投影后的 WGS84 范围。
    assert dataset.bbox == pytest.approx((100.0, 30.0, 105.0, 35.0), abs=1e-3)
    assert dataset.meta_json["featureCount"] == 2
    assert dataset.meta_json["fields"][0]["name"] == "name"


def test_probe_vector_from_safe_zip_shapefile(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    geojson = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)
    archive = create_shapefile_zip(gdal_bin_dir, geojson, tmp_path / "cities.zip")
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.zip")
    repo.add_job(1, dataset_id=1, job_type="probe", queue="light")
    storage = FakeStorage({"raw/cities.zip": archive})

    outcome, _ = _run_job(gdal_settings, repo, storage, ProbeHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.srid == 4326
    assert dataset.bbox == pytest.approx((116.0, 39.0, 117.0, 40.0), abs=1e-6)
    meta = dataset.meta_json
    assert meta["driver"] == "ESRI Shapefile"
    assert meta["featureCount"] == 2
    assert {field["name"] for field in meta["fields"]} == {"name", "pop"}
    assert not (gdal_settings.work_dir / "job_1").exists()


def test_probe_invalid_raster_fails_and_cleans_job_dir(tmp_path: Path, gdal_settings: Any) -> None:
    bogus = tmp_path / "broken.tif"
    bogus.write_bytes(b"this is not a tiff")
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/broken.tif")
    repo.add_job(1, dataset_id=1, job_type="probe", queue="light")
    storage = FakeStorage({"raw/broken.tif": bogus})

    outcome, _ = _run_job(gdal_settings, repo, storage, ProbeHandler())

    assert outcome == JobOutcome.RETRY
    job = repo.job_state(1)
    assert job.status == "pending"
    assert job.retry_count == 1
    assert job.error_message is not None and "gdalinfo" in job.error_message
    assert repo.dataset_state(1).status == "processing"
    assert not (gdal_settings.work_dir / "job_1").exists()


# ----------------------------------------------------------------------
# build_cog
# ----------------------------------------------------------------------


def test_build_cog_from_4326_geotiff_produces_valid_cog_with_overviews(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    source = create_geotiff(
        gdal_bin_dir,
        tmp_path / "sample.tif",
        width=1024,
        height=1024,
        bounds=(116.0, 40.0, 117.0, 39.0),
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/sample.tif")
    repo.add_job(1, dataset_id=1, job_type="build_cog", queue="heavy")
    storage = FakeStorage({"raw/sample.tif": source})

    outcome, _ = _run_job(gdal_settings, repo, storage, BuildCogHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.cog_key == "cog/1.tif"
    assert dataset.srid == 4326
    assert dataset.bbox == pytest.approx((116.0, 39.0, 117.0, 40.0), abs=1e-6)
    meta = dataset.meta_json
    assert meta["kind"] == "raster"
    assert meta["reprojected"] is False
    assert meta["width"] == 1024 and meta["height"] == 1024
    assert meta["bands"][0]["overviews"], "COG 应带内部金字塔（overviews）"
    assert [512, 512] in meta["bands"][0]["overviews"]
    assert "raw/sample.tif" in storage.download_requests
    assert list(storage.uploaded) == ["cog/1.tif"]

    # 用真实 gdalinfo 独立验证上传字节确为 COG，而不是仅信任算子自检。
    uploaded = storage.uploaded["cog/1.tif"]
    assert uploaded[:4] in (b"II*\x00", b"MM\x00*")  # TIFF 魔数
    info = _uploaded_gdalinfo(gdal_bin_dir, uploaded, tmp_path)
    assert info["driverShortName"] == "GTiff"
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"
    assert info["stac"]["proj:epsg"] == 4326
    assert info["size"] == [1024, 1024]
    assert info["bands"][0].get("overviews")
    assert not (gdal_settings.work_dir / "job_1").exists()
    assert repo.job_state(1).progress == 100


def test_build_cog_reprojects_projected_raster_to_4326(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    source_4326 = create_geotiff(
        gdal_bin_dir,
        tmp_path / "source4326.tif",
        width=64,
        height=64,
        bounds=(116.0, 40.0, 117.0, 39.0),
    )
    source_3857 = tmp_path / "source3857.tif"
    run_gdal_tool(
        gdal_bin_dir,
        ["gdalwarp", "-overwrite", "-t_srs", "EPSG:3857", str(source_4326), str(source_3857)],
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/source3857.tif")
    repo.add_job(1, dataset_id=1, job_type="build_cog", queue="heavy")
    storage = FakeStorage({"raw/source3857.tif": source_3857})

    outcome, _ = _run_job(gdal_settings, repo, storage, BuildCogHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.cog_key == "cog/1.tif"
    assert dataset.srid == 4326
    assert dataset.meta_json["reprojected"] is True
    assert dataset.bbox == pytest.approx((116.0, 39.0, 117.0, 40.0), abs=2e-3)
    info = _uploaded_gdalinfo(gdal_bin_dir, storage.uploaded["cog/1.tif"], tmp_path)
    assert info["stac"]["proj:epsg"] == 4326
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"


def test_build_cog_upload_failure_retries_and_cleans_up(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    source = create_geotiff(gdal_bin_dir, tmp_path / "sample.tif", width=16, height=16)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/sample.tif")
    repo.add_job(1, dataset_id=1, job_type="build_cog", queue="heavy")
    storage = FakeStorage({"raw/sample.tif": source})
    storage.upload_error = StorageError("rustfs unavailable")

    outcome, _ = _run_job(gdal_settings, repo, storage, BuildCogHandler())

    assert outcome == JobOutcome.RETRY
    job = repo.job_state(1)
    assert job.status == "pending"
    assert job.retry_count == 1
    assert job.error_message is not None and "上传 COG" in job.error_message
    assert repo.dataset_state(1).status == "processing"
    assert repo.dataset_state(1).cog_key is None
    assert storage.uploaded == {}
    assert not (gdal_settings.work_dir / "job_1").exists()


def test_build_cog_rejects_vector_dataset_before_download(
    tmp_path: Path, gdal_settings: Any
) -> None:
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    repo.add_job(1, dataset_id=1, job_type="build_cog", queue="heavy")
    storage = FakeStorage()

    outcome, _ = _run_job(gdal_settings, repo, storage, BuildCogHandler())

    assert outcome == JobOutcome.RETRY
    assert storage.download_requests == []
    assert repo.dataset_state(1).status == "processing"


# ----------------------------------------------------------------------
# GDAL 子进程封装与安全约束
# ----------------------------------------------------------------------


def test_gdal_runner_timeout_kills_child_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_settings(
        tmp_path,
        gdal_bin_dir=None,
        gdal_command_poll_seconds=0.02,
        task_timeout_seconds=0.25,
    )
    runner = GdalRunner(settings=settings)
    monkeypatch.setattr(runner, "_resolve_tool", lambda tool: sys.executable)
    started = time.monotonic()
    with pytest.raises(GdalTimeoutError):
        runner.run(["gdalinfo", "-c", "import time; time.sleep(30)"], timeout=0.25)
    elapsed = time.monotonic() - started
    assert elapsed < 6.0


def test_gdal_runner_cancel_event_terminates_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_settings(
        tmp_path,
        gdal_bin_dir=None,
        gdal_command_poll_seconds=0.02,
        task_timeout_seconds=30.0,
    )
    cancel = threading.Event()
    runner = GdalRunner(settings=settings, cancel_event=cancel)
    monkeypatch.setattr(runner, "_resolve_tool", lambda tool: sys.executable)
    timer = threading.Timer(0.2, cancel.set)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(TaskCanceledError):
            runner.run(["gdalinfo", "-c", "import time; time.sleep(30)"], timeout=20.0)
    finally:
        timer.cancel()
    assert time.monotonic() - started < 6.0


def test_gdal_runner_rejects_virtual_paths_before_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=None)
    runner = GdalRunner(settings=settings)
    called: list[str] = []
    monkeypatch.setattr(runner, "_resolve_tool", lambda tool: called.append(tool) or sys.executable)
    for arg in (
        "/vsicurl/https://evil.example/a.tif",
        "/vsis3/gis-raw/a.tif",
        "/vsicrypt/key=x/a.zip",
        "vsis3/gis-raw/a.tif",
    ):
        with pytest.raises(HandlerError, match="虚拟路径"):
            runner.run(["gdalinfo", arg])
    assert called == []


def test_gdal_runner_missing_tool_raises_clear_error(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=tmp_path / "no-tools")
    runner = GdalRunner(settings=settings)
    with pytest.raises(GdalNotFoundError, match="GDAL_BIN_DIR"):
        runner.run(["gdalinfo", "x.tif"])


def test_ogr_conninfo_never_contains_password(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, db_password="super-secret-pw")
    conninfo = build_ogr_postgres_conninfo(settings)
    assert conninfo.startswith("PG:")
    assert "super-secret-pw" not in conninfo
    assert "password" not in conninfo.lower()
    assert "dbname='unit-test'" in conninfo
    assert "host='127.0.0.1'" in conninfo


def test_build_ogr2ogr_command_contract(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, db_password="super-secret-pw")
    conninfo = build_ogr_postgres_conninfo(settings)
    source = tmp_path / "cities.geojson"
    command = build_ogr2ogr_command(
        conninfo=conninfo, dataset_id=7, source=source, layer_name="cities"
    )
    assert command[0] == "ogr2ogr"
    assert command[-2:] == [str(source), "cities"]
    assert "-f" in command and command[command.index("-f") + 1] == "PostgreSQL"
    assert "-t_srs" in command and command[command.index("-t_srs") + 1] == "EPSG:4326"
    assert "-nlt" in command and command[command.index("-nlt") + 1] == "GEOMETRY"
    assert command.count("-nlt") == 1
    assert "-nln" in command and command[command.index("-nln") + 1] == "gis_data.layer_7"
    assert "-overwrite" in command
    lco_values = [command[i + 1] for i, item in enumerate(command) if item == "-lco"]
    assert "GEOMETRY_NAME=geom" in lco_values
    assert "SPATIAL_INDEX=GIST" in lco_values
    assert "super-secret-pw" not in " ".join(command)
    # shell=True 禁用；参数必须是纯 list[str]。
    assert isinstance(command, list) and all(isinstance(item, str) for item in command)


def test_locate_vector_source_priority_and_hidden_ignored(tmp_path: Path) -> None:
    root = tmp_path / "extracted"
    (root / "__MACOSX").mkdir(parents=True)
    (root / "__MACOSX" / "._junk.shp").write_bytes(b"junk")
    (root / ".hidden").mkdir()
    (root / ".hidden" / "hidden.geojson").write_text("{}", encoding="utf-8")
    gpkg = root / "nested" / "data.gpkg"
    gpkg.parent.mkdir(parents=True)
    gpkg.write_bytes(b"gpkg")
    geojson = root / "data.geojson"
    geojson.write_text("{}", encoding="utf-8")
    assert locate_vector_source(root) == gpkg
    shp = root / "other" / "cities.shp"
    shp.parent.mkdir(parents=True)
    shp.write_bytes(b"shp")
    assert locate_vector_source(root) == shp
    # 优先级相同时按稳定排序选择第一个
    shp2 = root / "aaa" / "cities.shp"
    shp2.parent.mkdir(parents=True)
    shp2.write_bytes(b"shp")
    assert locate_vector_source(root) == shp2


def test_locate_vector_source_missing_raises(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    (root / "readme.txt").write_text("no vector", encoding="utf-8")
    with pytest.raises(HandlerError, match=r"\.shp"):
        locate_vector_source(root)
