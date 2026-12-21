"""``build_imagery_tiles`` 真实 PostGIS 集成测试（`GIS_TEST_UNIFIED_PG_DSN` 开启）。

真实 PG 布局 + 真实 GDAL 切片（本地缺少 gdal2tiles 时走 gdalwarp 回退）+ FakeStorage；
校验派生目标数据集回写、源数据集只读、瓦片对象路径/字节与 job 状态。
"""

from __future__ import annotations

import struct
from typing import Any

import psycopg
import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, create_geotiff

from gis_processor.db.repository import PostgresRepository
from gis_processor.handlers.base import HandlerRegistry
from gis_processor.handlers.build_imagery_tiles import BuildImageryTilesHandler
from gis_processor.metrics import Metrics
from gis_processor.models import JobMessage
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
    name: str,
    category: str,
    raw_key: str,
    status: str,
    bbox: tuple[float, float, float, float],
    srid: int = 4326,
    source_dataset_id: int | None = None,
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets
                (name, category, raw_key, status, bbox, srid, source_dataset_id)
            VALUES (%s, %s, %s, %s, %s::double precision[], %s, %s)
            RETURNING id
            """,
            (name, category, raw_key, status, list(bbox), srid, source_dataset_id),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _insert_job(settings: Any, target_id: int, params: dict[str, Any]) -> int:
    import json

    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs
                (dataset_id, job_type, queue, params_json, status, trace_id)
            VALUES (%s, 'build_imagery_tiles', 'heavy', %s::jsonb, 'pending', 'trace-imagery')
            RETURNING id
            """,
            (target_id, json.dumps(params)),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _fetch_dataset(settings: Any, dataset_id: int) -> dict[str, Any]:
    columns = (
        "id",
        "category",
        "status",
        "raw_key",
        "artifact_key",
        "bbox",
        "srid",
        "meta_json",
        "source_dataset_id",
    )
    with _connect(settings) as conn:
        row = conn.execute(
            f"SELECT {', '.join(columns)} FROM gis_core.gis_datasets WHERE id = %s",
            (dataset_id,),
        ).fetchone()
        assert row is not None
        return dict(zip(columns, row, strict=True))


def test_build_imagery_tiles_real_postgis_roundtrip(
    unified_pg_settings: Any, gdal_bin_dir: Any, tmp_path: Any
) -> None:
    settings = unified_pg_settings
    bbox = (116.0, 39.0, 118.0, 40.0)
    raw_key = "raw/imagery/integration-source.tif"
    source_tif = create_geotiff(
        gdal_bin_dir,
        tmp_path / "source_imagery.tif",
        width=64,
        height=64,
        bands=3,
        bounds=(116.0, 40.0, 118.0, 39.0),
    )
    source_id = _insert_dataset(
        settings,
        name="imagery-tiles-source",
        category="imagery",
        raw_key=raw_key,
        status="ready",
        bbox=bbox,
    )
    target_id = _insert_dataset(
        settings,
        name="imagery-tiles-target",
        category="imagery",
        raw_key=raw_key,
        status="processing",
        bbox=bbox,
        source_dataset_id=source_id,
    )
    job_id = _insert_job(
        settings,
        target_id,
        {
            "sourceDatasetId": source_id,
            "targetDatasetId": target_id,
            "minZoom": 0,
            "maxZoom": 2,
            "format": "png",
            "tileSize": 256,
            "resampling": "bilinear",
        },
    )
    storage = FakeStorage(raw_files={raw_key: source_tif})
    registry = HandlerRegistry()
    registry.register(BuildImageryTilesHandler())
    with PostgresRepository(settings) as repo:
        processor = JobProcessor(
            settings=settings,
            repository=repo,
            storage=storage,
            registry=registry,
            metrics=Metrics(registry=CollectorRegistry()),
            shutdown=ShutdownController(settings.graceful_shutdown_seconds),
        )
        outcome = processor.handle_message(
            JobMessage(
                job_id=job_id,
                dataset_id=target_id,
                job_type="build_imagery_tiles",
                trace_id="trace-imagery-live",
            ),
            queue="heavy",
        )

    assert outcome == JobOutcome.SUCCEEDED
    with _connect(settings) as conn:
        job_row = conn.execute(
            "SELECT status, progress, started_at, finished_at, error_message "
            "FROM gis_core.gis_jobs WHERE id = %s",
            (job_id,),
        ).fetchone()
        assert job_row is not None
        assert job_row[0] == "succeeded" and job_row[1] == 100
        assert job_row[2] is not None and job_row[3] is not None and job_row[4] is None
        assert conn.execute("SELECT to_regclass('public.gis_jobs')").fetchone() == (None,)

    target = _fetch_dataset(settings, target_id)
    assert target["status"] == "ready"
    assert target["artifact_key"] == f"tiles/{target_id}"
    assert target["source_dataset_id"] == source_id
    assert target["bbox"] == pytest.approx(bbox)
    meta = target["meta_json"]
    if isinstance(meta, str):
        import json

        meta = json.loads(meta)
    assert meta["kind"] == "imagery_tiles"
    assert meta["format"] == "png" and meta["tileSize"] == 256
    assert meta["minZoom"] == 0 and meta["maxZoom"] == 2
    assert meta["resampling"] == "bilinear"
    assert meta["sourceDatasetId"] == source_id and meta["targetDatasetId"] == target_id
    assert meta["sourceFrom"] == "raw" and meta["sourceKey"] == raw_key
    assert meta["tileCount"] == meta["fileCount"] == 3
    assert meta["tileCountByZoom"] == {"0": 1, "1": 1, "2": 1}
    assert meta["artifactKey"] == f"tiles/{target_id}"

    calls = storage.directory_upload_calls
    assert len(calls) == 1
    assert calls[0]["bucket"] == "gis-cog"
    assert calls[0]["prefix"] == f"tiles/{target_id}"
    expected = {
        f"tiles/{target_id}/0/0/0.png",
        f"tiles/{target_id}/1/1/0.png",
        f"tiles/{target_id}/2/3/1.png",
    }
    assert set(calls[0]["keys"]) == expected
    total = 0
    for key in expected:
        data = storage.directory_uploads[("gis-cog", key)]
        total += len(data)
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        width, height = struct.unpack(">II", data[16:24])
        assert (width, height) == (256, 256)
    assert meta["totalBytes"] == total

    source = _fetch_dataset(settings, source_id)
    assert source["status"] == "ready" and source["artifact_key"] is None
