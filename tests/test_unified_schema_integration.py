"""兼容当前 gis-console-server 统一资产目录（category / artifact_key）的集成测试。

由 ``GIS_TEST_UNIFIED_PG_DSN`` 启用；真实 PostgreSQL + PostGIS + GDAL 管线。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import psycopg
import pytest
from prometheus_client import CollectorRegistry
from support import (
    SAMPLE_GEOJSON_3857,
    FakeStorage,
    create_geotiff,
    write_geojson,
)

from gis_processor.db.repository import PostgresRepository
from gis_processor.handlers import build_default_registry
from gis_processor.metrics import Metrics
from gis_processor.models import DatasetUpdate, JobMessage
from gis_processor.queue.pg_poller import PostgresPoller
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController


def _connect(settings: Any) -> psycopg.Connection[Any]:
    return psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        autocommit=True,
        connect_timeout=5,
    )


def _insert_dataset(
    settings: Any,
    *,
    category: str,
    raw_key: str,
    status: str = "processing",
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets (name, category, raw_key, status)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            ("unified-dataset", category, raw_key, status),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _insert_job(
    settings: Any,
    dataset_id: int,
    *,
    job_type: str,
    queue: str,
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs (dataset_id, job_type, queue, status, trace_id)
            VALUES (%s, %s, %s, 'pending', 'trace-unified')
            RETURNING id
            """,
            (dataset_id, job_type, queue),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _fetch_dataset(settings: Any, dataset_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            SELECT id, name, category, raw_key, artifact_key, table_name, srid,
                   bbox, center_lng, center_lat, center_alt, meta_json, status
            FROM gis_core.gis_datasets WHERE id = %s
            """,
            (dataset_id,),
        ).fetchone()
        assert row is not None
        columns = [
            "id",
            "name",
            "category",
            "raw_key",
            "artifact_key",
            "table_name",
            "srid",
            "bbox",
            "center_lng",
            "center_lat",
            "center_alt",
            "meta_json",
            "status",
        ]
        return dict(zip(columns, row, strict=True))


def _fetch_job(settings: Any, job_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            SELECT id, status, progress, retry_count, error_message, worker_id,
                   lease_until
            FROM gis_core.gis_jobs WHERE id = %s
            """,
            (job_id,),
        ).fetchone()
        assert row is not None
        columns = [
            "id",
            "status",
            "progress",
            "retry_count",
            "error_message",
            "worker_id",
            "lease_until",
        ]
        return dict(zip(columns, row, strict=True))


def test_repository_autodetects_unified_layout_and_maps_category(
    unified_pg_settings: Any,
) -> None:
    imagery_id = _insert_dataset(
        unified_pg_settings, category="imagery", raw_key="raw/imagery/a.tif"
    )
    vector_id = _insert_dataset(
        unified_pg_settings, category="vector", raw_key="raw/vector/a.geojson"
    )
    terrain_id = _insert_dataset(
        unified_pg_settings, category="terrain", raw_key="raw/terrain/a.tif"
    )
    job_id = _insert_job(unified_pg_settings, imagery_id, job_type="build_cog", queue="heavy")
    with PostgresRepository(unified_pg_settings) as repo:
        imagery = repo.get_dataset(imagery_id)
        vector = repo.get_dataset(vector_id)
        terrain = repo.get_dataset(terrain_id)
        assert imagery is not None and imagery.data_type == "raster"
        assert vector is not None and vector.data_type == "vector"
        assert terrain is not None and terrain.data_type == "raster"
        assert imagery.cog_key is None

        claim = repo.claim_job(
            job_id,
            worker_id="worker-a",
            max_retries=3,
            lease_ttl_seconds=30.0,
        )
        assert claim.outcome.value == "claimed"
        complete = repo.complete_job_success(
            job_id,
            worker_id="worker-a",
            attempt=1,
            dataset_update=DatasetUpdate(
                status="ready",
                cog_key=f"cog/{imagery_id}.tif",
                srid=4326,
                bbox=(116.0, 39.0, 117.0, 40.0),
                meta_json={"reprojected": True},
            ),
        )
        assert complete is True
        row = _fetch_dataset(unified_pg_settings, imagery_id)
        assert row["category"] == "imagery"  # 不修改控制面 category
        assert row["artifact_key"] == f"cog/{imagery_id}.tif"
        assert row["status"] == "ready"
        assert row["srid"] == 4326
        assert list(row["bbox"]) == pytest.approx([116.0, 39.0, 117.0, 40.0])
        assert row["meta_json"]["reprojected"] is True
        job = _fetch_job(unified_pg_settings, job_id)
        assert job["status"] == "succeeded" and job["progress"] == 100

        reread = repo.get_dataset(imagery_id)
        assert reread is not None and reread.cog_key == f"cog/{imagery_id}.tif"


def test_unified_catalog_real_gdal_probe_and_build_cog(
    unified_pg_settings: Any, gdal_bin_dir: Path, tmp_path: Path
) -> None:
    source = create_geotiff(gdal_bin_dir, tmp_path / "imagery.tif", width=64, height=64)
    dataset_id = _insert_dataset(
        unified_pg_settings, category="imagery", raw_key="raw/imagery/sample.tif"
    )
    probe_job = _insert_job(unified_pg_settings, dataset_id, job_type="probe", queue="light")
    build_job = _insert_job(unified_pg_settings, dataset_id, job_type="build_cog", queue="heavy")
    storage = FakeStorage({"raw/imagery/sample.tif": source})
    shutdown = ShutdownController(unified_pg_settings.graceful_shutdown_seconds)
    with PostgresRepository(unified_pg_settings) as repo:
        processor = JobProcessor(
            settings=unified_pg_settings,
            repository=repo,
            storage=storage,
            registry=build_default_registry(),
            metrics=Metrics(registry=CollectorRegistry()),
            shutdown=shutdown,
        )
        probe_outcome = processor.handle_message(
            JobMessage(
                job_id=probe_job,
                dataset_id=dataset_id,
                job_type="probe",
                trace_id="trace-probe",
            ),
            queue="light",
        )
        assert probe_outcome == JobOutcome.SUCCEEDED
        after_probe = _fetch_dataset(unified_pg_settings, dataset_id)
        assert after_probe["status"] == "ready"
        assert after_probe["srid"] == 4326
        assert list(after_probe["bbox"]) == pytest.approx([116.0, 39.0, 117.0, 40.0])
        assert after_probe["meta_json"]["kind"] == "raster"
        assert after_probe["artifact_key"] is None

        build_outcome = processor.handle_message(
            JobMessage(
                job_id=build_job,
                dataset_id=dataset_id,
                job_type="build_cog",
                trace_id="trace-cog",
            ),
            queue="heavy",
        )
        assert build_outcome == JobOutcome.SUCCEEDED
        after_build = _fetch_dataset(unified_pg_settings, dataset_id)
        assert after_build["status"] == "ready"
        assert after_build["artifact_key"] == f"cog/{dataset_id}.tif"
        assert f"cog/{dataset_id}.tif" in storage.uploaded
        assert after_build["meta_json"]["kind"] == "raster"
        assert after_build["category"] == "imagery"
        assert _fetch_job(unified_pg_settings, probe_job)["status"] == "succeeded"
        assert _fetch_job(unified_pg_settings, build_job)["status"] == "succeeded"
        assert not (unified_pg_settings.work_dir / f"job_{build_job}").exists()


def test_unified_catalog_real_gdal_ingest_vector(
    unified_pg_settings: Any, gdal_bin_dir: Path, tmp_path: Path
) -> None:
    source = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_3857)
    dataset_id = _insert_dataset(
        unified_pg_settings, category="vector", raw_key="raw/vector/cities.geojson"
    )
    job_id = _insert_job(unified_pg_settings, dataset_id, job_type="ingest_vector", queue="heavy")
    storage = FakeStorage({"raw/vector/cities.geojson": source})
    with PostgresRepository(unified_pg_settings) as repo:
        processor = JobProcessor(
            settings=unified_pg_settings,
            repository=repo,
            storage=storage,
            registry=build_default_registry(),
            metrics=Metrics(registry=CollectorRegistry()),
            shutdown=ShutdownController(unified_pg_settings.graceful_shutdown_seconds),
        )
        outcome = processor.handle_message(
            JobMessage(
                job_id=job_id,
                dataset_id=dataset_id,
                job_type="ingest_vector",
                trace_id="trace-ingest",
            ),
            queue="heavy",
        )
    assert outcome == JobOutcome.SUCCEEDED
    row = _fetch_dataset(unified_pg_settings, dataset_id)
    table = f"gis_data.layer_{dataset_id}"
    assert row["status"] == "ready"
    assert row["table_name"] == table
    assert row["srid"] == 4326
    assert row["category"] == "vector"
    assert row["artifact_key"] is None
    assert list(row["bbox"]) == pytest.approx([100.0, 30.0, 105.0, 35.0], abs=1e-3)
    assert row["meta_json"]["featureCount"] == 2
    assert [field["name"] for field in row["meta_json"]["fields"]] == ["name", "pop"]
    with _connect(unified_pg_settings) as conn:
        result = conn.execute(
            f"SELECT count(*), min(ST_SRID(geom)), max(ST_SRID(geom)) FROM {table}"
        ).fetchone()
        assert result == (2, 4326, 4326)


def test_pg_poller_runs_real_job_on_unified_database(
    unified_pg_settings: Any, gdal_bin_dir: Path, tmp_path: Path
) -> None:
    source = create_geotiff(gdal_bin_dir, tmp_path / "sample.tif", width=24, height=24)
    dataset_id = _insert_dataset(
        unified_pg_settings, category="imagery", raw_key="raw/imagery/poll.tif"
    )
    job_id = _insert_job(unified_pg_settings, dataset_id, job_type="probe", queue="light")
    settings = unified_pg_settings
    shutdown = ShutdownController(settings.graceful_shutdown_seconds)
    storage = FakeStorage({"raw/imagery/poll.tif": source})
    with PostgresRepository(settings) as repo:
        processor = JobProcessor(
            settings=settings,
            repository=repo,
            storage=storage,
            registry=build_default_registry(),
            metrics=Metrics(registry=CollectorRegistry()),
            shutdown=shutdown,
        )
        poller = PostgresPoller(
            name="pg-poller-unified",
            settings=settings,
            repository=repo,
            processor=processor,
            shutdown=shutdown,
            metrics=Metrics(registry=CollectorRegistry()),
        )
        thread = threading.Thread(target=poller.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if _fetch_job(settings, job_id)["status"] == "succeeded":
                break
            time.sleep(0.02)
        shutdown.request()
        thread.join(timeout=3.0)
        assert not thread.is_alive()
    assert _fetch_job(settings, job_id)["status"] == "succeeded"
    row = _fetch_dataset(settings, dataset_id)
    assert row["status"] == "ready"
    assert row["srid"] == 4326
    assert row["meta_json"]["kind"] == "raster"


def test_repository_reads_and_writes_center_and_new_artifact_keys(
    unified_pg_settings: Any,
) -> None:
    terrain_id = _insert_dataset(
        unified_pg_settings, category="terrain", raw_key="raw/terrain/dem.tif"
    )
    model_id = _insert_dataset(
        unified_pg_settings, category="model_3d", raw_key="raw/model/model.glb"
    )
    terrain_job = _insert_job(
        unified_pg_settings, terrain_id, job_type="build_terrain", queue="heavy"
    )
    model_job = _insert_job(
        unified_pg_settings, model_id, job_type="package_3dtiles", queue="heavy"
    )
    with PostgresRepository(unified_pg_settings) as repo:
        terrain = repo.get_dataset(terrain_id)
        model = repo.get_dataset(model_id)
        assert terrain is not None
        assert terrain.category == "terrain" and terrain.data_type == "raster"
        assert terrain.center_lng is None and terrain.center_lat is None
        assert terrain.center_alt is None
        assert model is not None
        assert model.category == "model_3d" and model.data_type == "model_3d"

        for job_id in (terrain_job, model_job):
            claim = repo.claim_job(
                job_id,
                worker_id="worker-center",
                max_retries=3,
                lease_ttl_seconds=30.0,
            )
            assert claim.outcome.value == "claimed"

        terrain_ok = repo.complete_job_success(
            terrain_job,
            worker_id="worker-center",
            attempt=1,
            dataset_update=DatasetUpdate(
                status="ready",
                artifact_key=f"terrain/{terrain_id}",
                srid=4326,
                bbox=(116.0, 39.0, 117.0, 40.0),
                center_lng=116.5,
                center_lat=39.5,
                center_alt=350.25,
                meta_json={"terrainFormat": "terrain_rgb", "maxZoom": 4},
            ),
        )
        assert terrain_ok is True
        model_ok = repo.complete_job_success(
            model_job,
            worker_id="worker-center",
            attempt=1,
            dataset_update=DatasetUpdate(
                status="ready",
                artifact_key=f"models/{model_id}/tileset.json",
                bbox=(116.0, 39.0, 117.0, 40.0),
                center_lng=116.4,
                center_lat=39.9,
                center_alt=50.0,
                meta_json={"tileCount": 2, "fileFormats": ["b3dm", "glb"]},
            ),
        )
        assert model_ok is True

        terrain_row = _fetch_dataset(unified_pg_settings, terrain_id)
        assert terrain_row["category"] == "terrain"
        assert terrain_row["artifact_key"] == f"terrain/{terrain_id}"
        assert terrain_row["center_lng"] == pytest.approx(116.5)
        assert terrain_row["center_lat"] == pytest.approx(39.5)
        assert terrain_row["center_alt"] == pytest.approx(350.25)
        assert terrain_row["meta_json"]["terrainFormat"] == "terrain_rgb"
        assert terrain_row["status"] == "ready"

        model_row = _fetch_dataset(unified_pg_settings, model_id)
        assert model_row["category"] == "model_3d"
        assert model_row["artifact_key"] == f"models/{model_id}/tileset.json"
        assert model_row["center_lng"] == pytest.approx(116.4)
        assert model_row["center_lat"] == pytest.approx(39.9)
        assert model_row["center_alt"] == pytest.approx(50.0)
        assert model_row["meta_json"]["tileCount"] == 2
        assert model_row["status"] == "ready"

        reread_terrain = repo.get_dataset(terrain_id)
        reread_model = repo.get_dataset(model_id)
        assert reread_terrain is not None
        assert reread_terrain.center_lng == pytest.approx(116.5)
        assert reread_terrain.center_alt == pytest.approx(350.25)
        assert reread_model is not None
        assert reread_model.center_lng == pytest.approx(116.4)
        assert reread_model.center_lat == pytest.approx(39.9)
        assert reread_model.center_alt == pytest.approx(50.0)


def test_repository_rejects_bad_artifact_key_and_center_ranges(
    unified_pg_settings: Any,
) -> None:
    dataset_id = _insert_dataset(
        unified_pg_settings, category="model_3d", raw_key="raw/model/model.glb"
    )
    with PostgresRepository(unified_pg_settings) as repo:
        bad_update = DatasetUpdate(
            status="ready",
            artifact_key=f"models/{dataset_id + 100}/tileset.json",
        )
        with pytest.raises(ValueError, match="artifact_key"):
            repo.update_dataset(dataset_id, bad_update)
        with pytest.raises(ValueError, match="center_lat"):
            repo.update_dataset(dataset_id, DatasetUpdate(center_lat=123.0))
        with pytest.raises(ValueError, match="center_lng"):
            repo.update_dataset(dataset_id, DatasetUpdate(center_lng=999.0))
        with pytest.raises(ValueError, match="center_alt"):
            repo.update_dataset(dataset_id, DatasetUpdate(center_alt=float("nan")))
        assert repo.get_dataset(dataset_id) is not None
        row = _fetch_dataset(unified_pg_settings, dataset_id)
        assert row["artifact_key"] is None
        assert row["center_lng"] is None
