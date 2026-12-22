"""v1.6 Three.js 模型 & 重力场入库算子真实 PostGIS 集成测试。

默认跳过；设置 ``GIS_TEST_UNIFIED_PG_DSN`` 后使用真实 ``PostgresRepository`` +
真实数据库生命周期 + FakeStorage。覆盖 ``ingest_three_model`` 的直接数据集写回、
``three/{datasetId}/...`` 产物前缀与 white-list；``ingest_gravity_field`` 待补。
"""

from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path
from typing import Any

import psycopg
import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage

from gis_processor.db.repository import PostgresRepository
from gis_processor.handlers import build_default_registry
from gis_processor.handlers.extrude_mesh import build_glb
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
    status: str = "processing",
    srid: int | None = None,
    bbox: tuple[float, float, float, float] | None = None,
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets
                (name, category, raw_key, status, srid, bbox)
            VALUES (%s, %s, %s, %s, %s, %s::double precision[])
            RETURNING id
            """,
            (name, category, raw_key, status, srid, list(bbox) if bbox else None),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _insert_job(
    settings: Any, dataset_id: int, job_type: str, params: dict[str, Any] | None = None
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs
                (dataset_id, job_type, queue, params_json, status, trace_id)
            VALUES (%s, %s, 'heavy', %s::jsonb, 'pending', 'trace-v16')
            RETURNING id
            """,
            (dataset_id, job_type, json.dumps(params or {})),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _fetch_dataset(settings: Any, dataset_id: int) -> dict[str, Any]:
    columns = (
        "id",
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
    )
    with _connect(settings) as conn:
        row = conn.execute(
            f"SELECT {', '.join(columns)} FROM gis_core.gis_datasets WHERE id = %s",
            (dataset_id,),
        ).fetchone()
        assert row is not None
        data = dict(zip(columns, row, strict=True))
        if isinstance(data["meta_json"], str):
            data["meta_json"] = json.loads(data["meta_json"])
        return data


def _fetch_job(settings: Any, job_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            "SELECT status, progress, started_at, finished_at, error_message "
            "FROM gis_core.gis_jobs WHERE id = %s",
            (job_id,),
        ).fetchone()
        assert row is not None
        return {
            "status": row[0],
            "progress": row[1],
            "started_at": row[2],
            "finished_at": row[3],
            "error_message": row[4],
        }


def _run_job(
    settings: Any,
    repo: PostgresRepository,
    storage: FakeStorage,
    *,
    job_id: int,
    dataset_id: int,
    job_type: str,
) -> JobOutcome:
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=build_default_registry(),
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )
    return processor.handle_message(
        JobMessage(
            job_id=job_id,
            dataset_id=dataset_id,
            job_type=job_type,
            trace_id="trace-v16-live",
        ),
        queue="heavy",
    )


def _triangle_glb() -> bytes:
    return build_glb(
        positions=[(0.0, 1.0, 0.0), (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0)],
        normals=[(0.0, 0.0, 1.0), (0.0, 0.0, 1.0), (0.0, 0.0, 1.0)],
        batch_ids=[0, 0, 0],
        indices=[0, 1, 2],
        color=(0.8, 0.2, 0.1),
    )


def test_ingest_three_model_glb_real_postgis_roundtrip(
    unified_pg_settings: Any, tmp_path: Path
) -> None:
    settings = unified_pg_settings
    raw_key = "raw/model_3d/live-triangle.glb"
    source_path = tmp_path / "live-triangle.glb"
    glb_bytes = _triangle_glb()
    source_path.write_bytes(glb_bytes)
    dataset_id = _insert_dataset(
        settings,
        name="three-model-live",
        category="model_3d",
        raw_key=raw_key,
        status="processing",
        srid=4326,
    )
    job_id = _insert_job(settings, dataset_id, "ingest_three_model", {})
    storage = FakeStorage(raw_files={raw_key: source_path})
    with PostgresRepository(settings) as repo:
        outcome = _run_job(
            settings,
            repo,
            storage,
            job_id=job_id,
            dataset_id=dataset_id,
            job_type="ingest_three_model",
        )

    assert outcome == JobOutcome.SUCCEEDED
    job = _fetch_job(settings, job_id)
    assert job["status"] == "succeeded" and job["progress"] == 100
    assert job["started_at"] is not None and job["finished_at"] is not None
    assert job["error_message"] is None
    dataset = _fetch_dataset(settings, dataset_id)
    artifact_key = f"three/{dataset_id}/live-triangle.glb"
    assert dataset["status"] == "ready"
    assert dataset["artifact_key"] == artifact_key
    assert dataset["category"] == "model_3d"
    assert dataset["raw_key"] == raw_key
    assert dataset["table_name"] is None
    assert dataset["bbox"] is None  # 局部三维 bbox 只进 meta_json，不污染 WGS84 bbox
    meta = dataset["meta_json"]
    assert meta["kind"] == "three_model" and meta["generator"] == "ingest_three_model"
    assert meta["datasetId"] == dataset_id
    assert meta["sourceFormat"] == "glb"
    assert meta["modelFormat"] == "glb"
    assert meta["entryFile"] == "live-triangle.glb"
    assert meta["sourceKey"] == raw_key and meta["artifactKey"] == artifact_key
    assert meta["fileCount"] == 1 and meta["fileFormats"] == ["glb"]
    assert meta["totalBytes"] == len(glb_bytes)
    assert meta["vertexCount"] == 3 and meta["triangleCount"] == 1
    assert meta["meshCount"] >= 1 and meta["primitiveCount"] >= 1
    assert meta["materialCount"] >= 1 and isinstance(meta["materials"], list)
    assert meta["animations"] == []
    assert meta["bbox"] == {"min": [-1.0, 0.0, 0.0], "max": [1.0, 1.0, 0.0]}
    assert meta["modelBbox"] == meta["bbox"]
    assert meta["boundsSpace"] == "local-3d" and meta["upAxis"] == "Y"

    uploaded = storage.directory_uploads
    assert set(uploaded) == {("gis-models", artifact_key)}
    assert uploaded[("gis-models", artifact_key)] == glb_bytes
    call = storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-models"
    assert call["prefix"] == f"three/{dataset_id}"
    assert call["keys"] == [artifact_key]


def test_ingest_three_model_zip_preserves_assets_and_paths(
    unified_pg_settings: Any, tmp_path: Path
) -> None:
    settings = unified_pg_settings
    raw_key = "raw/model_3d/live-scene.zip"
    zip_path = tmp_path / "live-scene.zip"
    glb_bytes = _triangle_glb()
    texture_bytes = b"\x89PNG\r\n\x1a\nfake-texture"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("scene/model.glb", glb_bytes)
        archive.writestr("scene/textures/albedo.png", texture_bytes)
        archive.writestr("__MACOSX/._model.glb", b"junk")
    dataset_id = _insert_dataset(
        settings,
        name="three-model-zip-live",
        category="model_3d",
        raw_key=raw_key,
        status="processing",
        srid=4326,
    )
    job_id = _insert_job(settings, dataset_id, "ingest_three_model", {})
    storage = FakeStorage(raw_files={raw_key: zip_path})
    with PostgresRepository(settings) as repo:
        outcome = _run_job(
            settings,
            repo,
            storage,
            job_id=job_id,
            dataset_id=dataset_id,
            job_type="ingest_three_model",
        )

    assert outcome == JobOutcome.SUCCEEDED
    job = _fetch_job(settings, job_id)
    assert job["status"] == "succeeded" and job["progress"] == 100
    dataset = _fetch_dataset(settings, dataset_id)
    artifact_key = f"three/{dataset_id}/scene/model.glb"
    assert dataset["status"] == "ready" and dataset["artifact_key"] == artifact_key
    meta = dataset["meta_json"]
    assert meta["kind"] == "three_model" and meta["sourceFormat"] == "glb"
    assert meta["modelFormat"] == "glb"
    assert meta["entryFile"] == "scene/model.glb"
    assert meta["artifactKey"] == artifact_key
    assert meta["fileCount"] == 2
    assert meta["fileFormats"] == ["glb", "png"]
    assert meta["vertexCount"] == 3 and meta["triangleCount"] == 1
    uploaded = storage.directory_uploads
    assert uploaded[("gis-models", artifact_key)] == glb_bytes
    assert (
        uploaded[("gis-models", f"three/{dataset_id}/scene/textures/albedo.png")] == texture_bytes
    )
    assert all(bucket == "gis-models" for (bucket, _) in uploaded)
    call = storage.directory_upload_calls[0]
    assert call["prefix"] == f"three/{dataset_id}"
    assert set(call["keys"]) == {
        artifact_key,
        f"three/{dataset_id}/scene/textures/albedo.png",
    }


def _write_netcdf(
    path: Path,
    *,
    fmt: str,
    data_variable: str,
    data: list[Any],
    lons: list[float],
    lats: list[float],
    time_values: list[float] | None = None,
) -> Path:
    """用真实 netCDF4 写测试数据（NETCDF4 / NETCDF3_CLASSIC）。"""
    netcdf4 = pytest.importorskip("netCDF4")
    dataset = netcdf4.Dataset(path, "w", format=fmt)
    try:
        dataset.createDimension("lon", len(lons))
        dataset.createDimension("lat", len(lats))
        lon_var = dataset.createVariable("lon", "f8", ("lon",))
        lat_var = dataset.createVariable("lat", "f8", ("lat",))
        lon_var[:] = lons
        lat_var[:] = lats
        lon_var.units = "degrees_east"
        lat_var.units = "degrees_north"
        dimensions: tuple[str, ...] = ("lat", "lon")
        if time_values is not None:
            dataset.createDimension("time", len(time_values))
            time_var = dataset.createVariable("time", "f8", ("time",))
            time_var.units = "days since 2020-01-01 00:00:00"
            time_var[:] = time_values
            dimensions = ("time", "lat", "lon")
        data_var = dataset.createVariable(data_variable, "f4", dimensions)
        data_var.units = "mGal"
        data_var[:] = data
    finally:
        dataset.close()
    assert path.is_file() and path.stat().st_size > 0
    return path


def test_ingest_gravity_field_nc4_time_varying_real_postgis(
    unified_pg_settings: Any, tmp_path: Path
) -> None:
    settings = unified_pg_settings
    raw_key = "raw/gravity_field/live-time.nc4"
    nc_path = _write_netcdf(
        tmp_path / "live-time.nc4",
        fmt="NETCDF4",
        data_variable="gravity_anomaly",
        data=[
            [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]],
            [[11.0, 12.0, 13.0], [14.0, 15.0, 16.0]],
        ],
        lons=[116.0, 117.0, 118.0],
        lats=[39.0, 40.0],
        time_values=[0.0, 30.0],
    )
    dataset_id = _insert_dataset(
        settings,
        name="gravity-time-live",
        category="gravity_field",
        raw_key=raw_key,
        status="processing",
        srid=4326,
    )
    job_id = _insert_job(settings, dataset_id, "ingest_gravity_field", {})
    storage = FakeStorage(raw_files={raw_key: nc_path})
    with PostgresRepository(settings) as repo:
        outcome = _run_job(
            settings,
            repo,
            storage,
            job_id=job_id,
            dataset_id=dataset_id,
            job_type="ingest_gravity_field",
        )

    assert outcome == JobOutcome.SUCCEEDED
    job = _fetch_job(settings, job_id)
    assert job["status"] == "succeeded" and job["progress"] == 100
    assert job["started_at"] is not None and job["finished_at"] is not None
    assert job["error_message"] is None
    dataset = _fetch_dataset(settings, dataset_id)
    artifact_key = f"gravity/{dataset_id}/manifest.json"
    assert dataset["status"] == "ready"
    assert dataset["artifact_key"] == artifact_key
    assert dataset["category"] == "gravity_field"
    assert dataset["srid"] == 4326
    assert dataset["bbox"] == pytest.approx([116.0, 39.0, 118.0, 40.0])
    assert dataset["raw_key"] == raw_key
    meta = dataset["meta_json"]
    assert meta["kind"] == "gravity_field" and meta["generator"] == "ingest_gravity_field"
    assert meta["schemaVersion"] == "1.0"
    assert meta["fieldType"] == "gravity_anomaly" and meta["quantity"] == "gravity_anomaly"
    assert meta["unit"] == "mGal"
    assert meta["timeVarying"] is True and meta["frameCount"] == 2
    assert meta["grid"]["width"] == 3 and meta["grid"]["height"] == 2
    assert meta["grid"]["bbox"] == [116.0, 39.0, 118.0, 40.0]
    assert meta["grid"]["rowOrder"] == "north_to_south"
    assert meta["grid"]["dataType"] == "float32" and meta["grid"]["byteOrder"] == "little"
    assert meta["valueRange"] == {"min": 1.0, "max": 16.0}
    assert meta["artifactKey"] == artifact_key
    assert meta["sourceKey"] == raw_key and meta["sourceFormat"] == "netcdf4"
    assert meta["fileCount"] == 3 and meta["totalBytes"] > 0
    assert meta["fileFormats"] == ["json", "f32"]
    assert [epoch["index"] for epoch in meta["epochs"]] == [0, 1]
    assert [epoch["file"] for epoch in meta["epochs"]] == [
        "frames/0000.f32",
        "frames/0001.f32",
    ]

    bucket = settings.s3_gravity_bucket
    uploaded = storage.directory_uploads
    expected_keys = {
        ("gis-cog" if bucket == "gis-cog" else bucket, artifact_key),
        (bucket, f"gravity/{dataset_id}/frames/0000.f32"),
        (bucket, f"gravity/{dataset_id}/frames/0001.f32"),
    }
    assert set(uploaded) == expected_keys
    call = storage.directory_upload_calls[0]
    assert call["bucket"] == bucket and call["prefix"] == f"gravity/{dataset_id}"
    manifest = json.loads(uploaded[(bucket, artifact_key)])
    assert manifest["schemaVersion"] == "1.0"
    assert manifest["timeVarying"] is True and manifest["frameCount"] == 2
    assert manifest["bbox"] == [116.0, 39.0, 118.0, 40.0]
    assert manifest["grid"]["width"] == 3 and manifest["grid"]["height"] == 2
    assert manifest["valueRange"] == {"min": 1.0, "max": 16.0}
    assert [epoch["file"] for epoch in manifest["epochs"]] == [
        "frames/0000.f32",
        "frames/0001.f32",
    ]
    assert manifest["epochs"][0]["byteLength"] == 3 * 2 * 4
    frame0 = uploaded[(bucket, f"gravity/{dataset_id}/frames/0000.f32")]
    frame1 = uploaded[(bucket, f"gravity/{dataset_id}/frames/0001.f32")]
    assert len(frame0) == len(frame1) == 24
    assert struct.unpack("<6f", frame0) == (4.0, 5.0, 6.0, 1.0, 2.0, 3.0)
    assert struct.unpack("<6f", frame1) == (14.0, 15.0, 16.0, 11.0, 12.0, 13.0)


def test_ingest_gravity_field_classic_nc_static_real_postgis(
    unified_pg_settings: Any, tmp_path: Path
) -> None:
    settings = unified_pg_settings
    raw_key = "raw/gravity_field/live-static.nc"
    nc_path = _write_netcdf(
        tmp_path / "live-static.nc",
        fmt="NETCDF3_CLASSIC",
        data_variable="gravity",
        data=[[-2.5, 0.0, 1.5], [3.0, 4.5, 6.0]],
        lons=[116.0, 117.0, 118.0],
        lats=[39.0, 40.0],
    )
    dataset_id = _insert_dataset(
        settings,
        name="gravity-static-live",
        category="gravity_field",
        raw_key=raw_key,
        status="processing",
        srid=4326,
    )
    job_id = _insert_job(settings, dataset_id, "ingest_gravity_field", {})
    storage = FakeStorage(raw_files={raw_key: nc_path})
    with PostgresRepository(settings) as repo:
        outcome = _run_job(
            settings,
            repo,
            storage,
            job_id=job_id,
            dataset_id=dataset_id,
            job_type="ingest_gravity_field",
        )

    assert outcome == JobOutcome.SUCCEEDED
    job = _fetch_job(settings, job_id)
    assert job["status"] == "succeeded" and job["progress"] == 100
    dataset = _fetch_dataset(settings, dataset_id)
    artifact_key = f"gravity/{dataset_id}/manifest.json"
    assert dataset["status"] == "ready" and dataset["artifact_key"] == artifact_key
    assert dataset["bbox"] == pytest.approx([116.0, 39.0, 118.0, 40.0])
    meta = dataset["meta_json"]
    assert meta["timeVarying"] is False and meta["frameCount"] == 1
    assert meta["valueRange"] == {"min": -2.5, "max": 6.0}
    assert meta["grid"]["width"] == 3 and meta["grid"]["height"] == 2
    assert meta["sourceFormat"] == "netcdf"
    bucket = settings.s3_gravity_bucket
    uploaded = storage.directory_uploads
    assert set(uploaded) == {
        (bucket, artifact_key),
        (bucket, f"gravity/{dataset_id}/frames/0000.f32"),
    }
    manifest = json.loads(uploaded[(bucket, artifact_key)])
    assert manifest["timeVarying"] is False and len(manifest["epochs"]) == 1
    frame = uploaded[(bucket, f"gravity/{dataset_id}/frames/0000.f32")]
    assert struct.unpack("<6f", frame) == (3.0, 4.5, 6.0, -2.5, 0.0, 1.5)
