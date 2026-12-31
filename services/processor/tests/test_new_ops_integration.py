"""真实统一资产目录数据库上的新算子往返测试（GIS_TEST_UNIFIED_PG_DSN 开启）。

覆盖 ``clip``/``buffer`` 对真实 PostGIS 表的读写，以及真实 GDAL 与真实数据库下
``build_terrain``/``package_3dtiles``/``probe`` 的元数据回写；对象存储仍使用
内存 ``FakeStorage``，无需 RustFS/RabbitMQ。
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import psycopg
import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, create_geotiff, write_geojson

from gis_processor.db.repository import PostgresRepository
from gis_processor.handlers import build_default_registry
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
    category: str,
    raw_key: str,
    name: str = "new-ops-dataset",
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets (name, category, raw_key, status)
            VALUES (%s, %s, %s, 'processing')
            RETURNING id
            """,
            (name, category, raw_key),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _insert_job(
    settings: Any,
    dataset_id: int,
    *,
    job_type: str,
    queue: str,
    params: dict[str, Any] | None = None,
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs
                (dataset_id, job_type, queue, params_json, status, trace_id)
            VALUES (%s, %s, %s, %s::jsonb, 'pending', 'trace-new-ops')
            RETURNING id
            """,
            (dataset_id, job_type, queue, json.dumps(params or {})),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _fetch_dataset(settings: Any, dataset_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            SELECT id, category, raw_key, artifact_key, table_name, srid, bbox,
                   center_lng, center_lat, center_alt, meta_json, status
            FROM gis_core.gis_datasets WHERE id = %s
            """,
            (dataset_id,),
        ).fetchone()
        assert row is not None
        columns = [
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
        ]
        return dict(zip(columns, row, strict=True))


def _fetch_job(settings: Any, job_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            "SELECT status, progress, retry_count, error_message "
            "FROM gis_core.gis_jobs WHERE id = %s",
            (job_id,),
        ).fetchone()
        assert row is not None
        return {
            "status": row[0],
            "progress": row[1],
            "retry_count": row[2],
            "error_message": row[3],
        }


def _run_job(
    settings: Any,
    repo: PostgresRepository,
    storage: FakeStorage,
    *,
    job_id: int,
    dataset_id: int,
    job_type: str,
    queue: str,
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
            trace_id="trace-new-ops",
        ),
        queue=queue,
    )


_POINTS_GEOJSON = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "Beijing", "pop": 21},
            "geometry": {"type": "Point", "coordinates": [116.5, 39.5]},
        },
        {
            "type": "Feature",
            "properties": {"name": "Shanghai", "pop": 25},
            "geometry": {"type": "Point", "coordinates": [121.5, 31.2]},
        },
    ],
}

_POLYGONS_GEOJSON = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "big-square"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [116.3, 39.3],
                        [116.7, 39.3],
                        [116.7, 39.7],
                        [116.3, 39.7],
                        [116.3, 39.3],
                    ]
                ],
            },
        },
        {
            "type": "Feature",
            "properties": {"name": "far-away"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [120.0, 30.0],
                        [120.2, 30.0],
                        [120.2, 30.2],
                        [120.0, 30.2],
                        [120.0, 30.0],
                    ]
                ],
            },
        },
    ],
}


def test_real_postgis_buffer_on_ingested_points_rewrites_geometry(
    unified_pg_settings: Any,
    tmp_path: Path,
) -> None:
    raw = write_geojson(tmp_path / "points.geojson", _POINTS_GEOJSON)
    dataset_id = _insert_dataset(
        unified_pg_settings, category="vector", raw_key="raw/vector/points.geojson"
    )
    ingest_job = _insert_job(
        unified_pg_settings, dataset_id, job_type="ingest_vector", queue="heavy"
    )
    buffer_job = _insert_job(
        unified_pg_settings,
        dataset_id,
        job_type="buffer",
        queue="heavy",
        params={"distanceMeters": 500, "segments": 8},
    )
    storage = FakeStorage({"raw/vector/points.geojson": raw})
    table = f"gis_data.layer_{dataset_id}"
    with PostgresRepository(unified_pg_settings) as repo:
        ingest_outcome = _run_job(
            unified_pg_settings,
            repo,
            storage,
            job_id=ingest_job,
            dataset_id=dataset_id,
            job_type="ingest_vector",
            queue="heavy",
        )
        assert ingest_outcome == JobOutcome.SUCCEEDED
        with _connect(unified_pg_settings) as conn:
            before_type = conn.execute(
                "SELECT ST_GeometryType(geom) FROM " + table + " ORDER BY ogc_fid LIMIT 1"
            ).fetchone()
            assert before_type == ("ST_Point",)

        buffer_outcome = _run_job(
            unified_pg_settings,
            repo,
            storage,
            job_id=buffer_job,
            dataset_id=dataset_id,
            job_type="buffer",
            queue="heavy",
        )

    assert buffer_outcome == JobOutcome.SUCCEEDED
    buffer_row = _fetch_job(unified_pg_settings, buffer_job)
    assert buffer_row["status"] == "succeeded" and buffer_row["progress"] == 100
    dataset = _fetch_dataset(unified_pg_settings, dataset_id)
    assert dataset["status"] == "ready"
    assert dataset["table_name"] == table
    assert dataset["srid"] == 4326
    assert dataset["meta_json"]["featureCount"] == 2
    assert dataset["meta_json"]["buffer"] == {"distanceMeters": 500.0, "segments": 8}
    assert [field["name"] for field in dataset["meta_json"]["fields"]] == ["name", "pop"]
    assert dataset["bbox"] is not None
    # 500m buffer around Beijing/Shanghai expands bbox by roughly 0.006 degree.
    assert dataset["bbox"][0] < 116.5 and dataset["bbox"][2] > 121.5
    with _connect(unified_pg_settings) as conn:
        rows = conn.execute(
            f"""
            SELECT ST_GeometryType(geom), ST_SRID(geom),
                   ST_Area(geom::geography), ST_YMax(geom)
            FROM {table} ORDER BY ogc_fid
            """
        ).fetchall()
        assert len(rows) == 2
        for geometry_type, srid, area, _max_y in rows:
            assert geometry_type in ("ST_Polygon", "ST_MultiPolygon")
            assert srid == 4326
            assert area == pytest.approx(3.14159 * 500 * 500, rel=0.02)
        overall_max_y = conn.execute(f"SELECT max(ST_YMax(geom)) FROM {table}").fetchone()
        assert overall_max_y is not None and overall_max_y[0] > 39.5
        column_type = conn.execute(
            """
            SELECT type FROM geometry_columns
            WHERE f_table_schema = 'gis_data' AND f_table_name = %s
            """,
            (table.split(".", 1)[1],),
        ).fetchone()
        assert column_type is not None and column_type[0].upper() == "GEOMETRY"


def test_real_postgis_buffer_imports_raw_when_table_missing(
    unified_pg_settings: Any,
    tmp_path: Path,
) -> None:
    raw = write_geojson(tmp_path / "points.geojson", _POINTS_GEOJSON)
    dataset_id = _insert_dataset(
        unified_pg_settings, category="vector", raw_key="raw/vector/points.geojson"
    )
    job_id = _insert_job(
        unified_pg_settings,
        dataset_id,
        job_type="buffer",
        queue="heavy",
        params={"distance_meters": 250, "segments": 4},
    )
    storage = FakeStorage({"raw/vector/points.geojson": raw})
    with PostgresRepository(unified_pg_settings) as repo:
        outcome = _run_job(
            unified_pg_settings,
            repo,
            storage,
            job_id=job_id,
            dataset_id=dataset_id,
            job_type="buffer",
            queue="heavy",
        )
    assert outcome == JobOutcome.SUCCEEDED
    dataset = _fetch_dataset(unified_pg_settings, dataset_id)
    table = f"gis_data.layer_{dataset_id}"
    assert dataset["table_name"] == table
    assert dataset["srid"] == 4326
    assert dataset["meta_json"]["buffer"] == {"distanceMeters": 250.0, "segments": 4}
    assert dataset["meta_json"]["featureCount"] == 2
    with _connect(unified_pg_settings) as conn:
        count, min_area, max_area = conn.execute(
            "SELECT count(*), min(ST_Area(geom::geography)), "
            f"max(ST_Area(geom::geography)) FROM {table}"
        ).fetchone()
        assert count == 2
        assert min_area == pytest.approx(3.14159 * 250 * 250, rel=0.05)
        assert max_area == pytest.approx(3.14159 * 250 * 250, rel=0.05)


def test_real_postgis_clip_vector_raw_then_postgis_source(
    unified_pg_settings: Any,
    tmp_path: Path,
) -> None:
    raw = write_geojson(tmp_path / "polygons.geojson", _POLYGONS_GEOJSON)
    dataset_id = _insert_dataset(
        unified_pg_settings, category="vector", raw_key="raw/vector/polygons.geojson"
    )
    bbox_job = _insert_job(
        unified_pg_settings,
        dataset_id,
        job_type="clip",
        queue="heavy",
        params={"bbox": [116.4, 39.4, 116.6, 39.6]},
    )
    geojson_job = _insert_job(
        unified_pg_settings,
        dataset_id,
        job_type="clip",
        queue="heavy",
        params={
            "geojson": {
                "type": "Polygon",
                "coordinates": [
                    [
                        [116.42, 39.42],
                        [116.58, 39.42],
                        [116.58, 39.58],
                        [116.42, 39.58],
                        [116.42, 39.42],
                    ]
                ],
            }
        },
    )
    storage = FakeStorage({"raw/vector/polygons.geojson": raw})
    table = f"gis_data.layer_{dataset_id}"
    with PostgresRepository(unified_pg_settings) as repo:
        first = _run_job(
            unified_pg_settings,
            repo,
            storage,
            job_id=bbox_job,
            dataset_id=dataset_id,
            job_type="clip",
            queue="heavy",
        )
        assert first == JobOutcome.SUCCEEDED, _fetch_job(unified_pg_settings, bbox_job)
        after_first = _fetch_dataset(unified_pg_settings, dataset_id)
        assert after_first["status"] == "ready"
        assert after_first["table_name"] == table
        assert after_first["srid"] == 4326
        assert after_first["artifact_key"] is None
        assert after_first["meta_json"]["featureCount"] == 1
        assert after_first["meta_json"]["clipSource"] == "raw"
        assert [field["name"] for field in after_first["meta_json"]["fields"]] == ["name"]
        assert list(after_first["bbox"]) == pytest.approx([116.4, 39.4, 116.6, 39.6], abs=1e-6)
        with _connect(unified_pg_settings) as conn:
            row = conn.execute(
                f"SELECT ST_GeometryType(geom), ST_SRID(geom), count(*) FROM {table} GROUP BY 1, 2"
            ).fetchall()
            assert len(row) == 1
            assert row[0][0] in ("ST_Polygon", "ST_MultiPolygon")
            assert row[0][2] == 1

        second = _run_job(
            unified_pg_settings,
            repo,
            storage,
            job_id=geojson_job,
            dataset_id=dataset_id,
            job_type="clip",
            queue="heavy",
        )
        assert second == JobOutcome.SUCCEEDED, _fetch_job(unified_pg_settings, geojson_job)

    after_second = _fetch_dataset(unified_pg_settings, dataset_id)
    assert after_second["status"] == "ready"
    assert after_second["meta_json"]["clipSource"] == "postgis"
    assert after_second["meta_json"]["featureCount"] == 1
    assert after_second["meta_json"]["clip"]["mode"] == "geojson"
    assert list(after_second["bbox"]) == pytest.approx([116.42, 39.42, 116.58, 39.58], abs=1e-6)
    with _connect(unified_pg_settings) as conn:
        geom = conn.execute(f"SELECT geom FROM {table}").fetchone()
        assert geom is not None
        count_in = conn.execute(
            f"SELECT count(*) FROM {table} WHERE ST_Within("
            "geom, ST_MakeEnvelope(116.42, 39.42, 116.58, 39.58, 4326))"
        ).fetchone()
        assert count_in is not None and count_in[0] == 1
        # 目标表必须是通用 geometry 类型，能承载裁剪后 Polygon/MultiPolygon。
        column_type = conn.execute(
            "SELECT type FROM geometry_columns WHERE f_table_schema='gis_data' AND f_table_name=%s",
            (table.split(".", 1)[1],),
        ).fetchone()
        assert column_type is not None and column_type[0].upper() == "GEOMETRY"


def test_default_registry_contains_all_operators() -> None:
    registry = build_default_registry()
    assert set(registry.job_types()) == {
        "probe",
        "ingest_vector",
        "build_cog",
        "ingest_imagery_tiles",
        "build_terrain",
        "ingest_terrain_tiles",
        "package_3dtiles",
        "extrude_3dtiles",
        "build_imagery_tiles",
        "convert_model_3d",
        "ingest_three_model",
        "ingest_gravity_field",
        "reproject",
        "simplify",
        "contour",
        "clip",
        "buffer",
        "build_geology_model",
        "toolbox_white_model_3dtiles",
        "toolbox_model_to_3dtiles",
        "toolbox_model_convert",
        "toolbox_pointcloud_3dtiles",
        "toolbox_osgb_3dtiles",
        "toolbox_3dtiles_transform",
        "toolbox_3dtiles_merge",
        "toolbox_3dtiles_compress",
        "toolbox_3dtiles_process",
        "toolbox_tiles_package",
        "toolbox_imagery_process",
        "toolbox_imagery_tiles",
        "toolbox_imagery_mosaic",
        "toolbox_imagery_clip",
        "toolbox_imagery_nodata",
        "toolbox_terrain_tiles",
        "toolbox_terrain_mosaic",
        "toolbox_dem_contour",
        "toolbox_vector_tiles",
        "toolbox_vector_simplify",
        "toolbox_reproject",
        "toolbox_format_convert",
        "toolbox_format_reproject",
    }


def test_real_postgis_terrain_probe_and_build_terrain_roundtrip(
    unified_pg_settings: Any,
    gdal_bin_dir: Path,
    tmp_path: Path,
) -> None:
    dem = create_geotiff(
        gdal_bin_dir,
        tmp_path / "dem.tif",
        width=32,
        height=32,
    )
    dataset_id = _insert_dataset(
        unified_pg_settings, category="terrain", raw_key="raw/terrain/dem.tif"
    )
    probe_job = _insert_job(unified_pg_settings, dataset_id, job_type="probe", queue="light")
    build_job = _insert_job(
        unified_pg_settings,
        dataset_id,
        job_type="build_terrain",
        queue="heavy",
        params={"minZoom": 0, "maxZoom": 2},
    )
    storage = FakeStorage({"raw/terrain/dem.tif": dem})
    with PostgresRepository(unified_pg_settings) as repo:
        probe_outcome = _run_job(
            unified_pg_settings,
            repo,
            storage,
            job_id=probe_job,
            dataset_id=dataset_id,
            job_type="probe",
            queue="light",
        )
        assert probe_outcome == JobOutcome.SUCCEEDED, _fetch_job(unified_pg_settings, probe_job)
        after_probe = _fetch_dataset(unified_pg_settings, dataset_id)
        assert after_probe["status"] == "ready"
        assert after_probe["srid"] == 4326
        assert after_probe["center_lng"] == pytest.approx(116.5)
        assert after_probe["center_lat"] == pytest.approx(39.5)
        assert after_probe["center_alt"] == pytest.approx(0.0)
        assert after_probe["meta_json"]["kind"] == "terrain"
        assert after_probe["artifact_key"] is None

        build_outcome = _run_job(
            unified_pg_settings,
            repo,
            storage,
            job_id=build_job,
            dataset_id=dataset_id,
            job_type="build_terrain",
            queue="heavy",
        )
    assert build_outcome == JobOutcome.SUCCEEDED, _fetch_job(unified_pg_settings, build_job)
    build_row = _fetch_job(unified_pg_settings, build_job)
    assert build_row["status"] == "succeeded" and build_row["progress"] == 100
    dataset = _fetch_dataset(unified_pg_settings, dataset_id)
    assert dataset["category"] == "terrain"
    assert dataset["status"] == "ready"
    assert dataset["artifact_key"] == f"terrain/{dataset_id}"
    assert dataset["srid"] == 4326
    assert list(dataset["bbox"]) == pytest.approx([116.0, 39.0, 117.0, 40.0])
    assert dataset["center_lng"] == pytest.approx(116.5)
    assert dataset["center_lat"] == pytest.approx(39.5)
    assert dataset["center_alt"] == pytest.approx(0.0)
    meta = dataset["meta_json"]
    assert meta["kind"] == "terrain"
    assert meta["terrainFormat"] == "terrain_rgb"
    assert meta["minElevation"] == pytest.approx(0.0)
    assert meta["maxElevation"] == pytest.approx(0.0)
    assert meta["meanElevation"] == pytest.approx(0.0)
    assert meta["minZoom"] == 0 and meta["maxZoom"] == 2
    assert meta["tileCount"] >= 1
    assert meta["resolution"] > 0
    assert meta["layerJsonKey"] == f"terrain/{dataset_id}/layer.json"

    prefix = f"terrain/{dataset_id}/"
    terrain_keys = sorted(key for key in storage.uploaded if key.startswith(prefix))
    assert f"{prefix}layer.json" in terrain_keys
    png_keys = [key for key in terrain_keys if key.endswith(".png")]
    assert png_keys and len(png_keys) == meta["tileCount"]
    layer = json.loads(storage.uploaded[f"{prefix}layer.json"])
    assert layer["format"] == "terrain-rgb"
    assert layer["scheme"] == "xyz"
    assert layer["tiles"] == ["{z}/{x}/{y}.png"]
    assert layer["minzoom"] == 0 and layer["maxzoom"] == 2
    assert layer["bounds"] == pytest.approx([116.0, 39.0, 117.0, 40.0])
    assert layer["center"][0:2] == pytest.approx([116.5, 39.5])
    first_png = storage.uploaded[png_keys[0]]
    assert first_png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", first_png[16:24])
    assert (width, height) == (256, 256)
    assert storage.directory_upload_calls[-1]["bucket"] == unified_pg_settings.s3_terrain_bucket
    assert storage.directory_upload_calls[-1]["prefix"] == f"terrain/{dataset_id}"


def test_real_postgis_package_3dtiles_single_glb_writes_center_and_artifact(
    unified_pg_settings: Any,
    tmp_path: Path,
) -> None:
    raw = tmp_path / "model.glb"
    raw.write_bytes(b"glTF" + struct.pack("<II", 2, 12) + b"model-payload")
    dataset_id = _insert_dataset(
        unified_pg_settings, category="model_3d", raw_key="raw/model_3d/model.glb"
    )
    probe_job = _insert_job(
        unified_pg_settings,
        dataset_id,
        job_type="probe",
        queue="light",
        params={"lng": 116.4, "lat": 39.9, "alt": 50.0},
    )
    package_job = _insert_job(
        unified_pg_settings,
        dataset_id,
        job_type="package_3dtiles",
        queue="heavy",
        params={"lng": 116.4, "lat": 39.9, "alt": 50.0},
    )
    storage = FakeStorage({"raw/model_3d/model.glb": raw})
    with PostgresRepository(unified_pg_settings) as repo:
        probe_outcome = _run_job(
            unified_pg_settings,
            repo,
            storage,
            job_id=probe_job,
            dataset_id=dataset_id,
            job_type="probe",
            queue="light",
        )
        assert probe_outcome == JobOutcome.SUCCEEDED, _fetch_job(unified_pg_settings, probe_job)
        after_probe = _fetch_dataset(unified_pg_settings, dataset_id)
        assert after_probe["status"] == "ready"
        assert after_probe["meta_json"]["hasTileset"] is False
        assert after_probe["meta_json"]["modelFileCount"] == 1
        assert after_probe["center_lng"] == pytest.approx(116.4)
        assert after_probe["artifact_key"] is None

        package_outcome = _run_job(
            unified_pg_settings,
            repo,
            storage,
            job_id=package_job,
            dataset_id=dataset_id,
            job_type="package_3dtiles",
            queue="heavy",
        )
    assert package_outcome == JobOutcome.SUCCEEDED, _fetch_job(unified_pg_settings, package_job)
    dataset = _fetch_dataset(unified_pg_settings, dataset_id)
    assert dataset["category"] == "model_3d"
    assert dataset["artifact_key"] == f"models/{dataset_id}/tileset.json"
    assert dataset["status"] == "ready"
    assert dataset["center_lng"] == pytest.approx(116.4)
    assert dataset["center_lat"] == pytest.approx(39.9)
    assert dataset["center_alt"] == pytest.approx(50.0)
    assert dataset["meta_json"]["tileCount"] == 1
    assert dataset["meta_json"]["fileFormats"] == ["glb"]
    assert dataset["meta_json"]["assetVersion"] == "2.0"
    assert dataset["meta_json"]["totalBytes"] == len(raw.read_bytes()) + len(
        storage.uploaded[f"models/{dataset_id}/tileset.json"]
    )
    tileset = json.loads(storage.uploaded[f"models/{dataset_id}/tileset.json"])
    assert tileset["root"]["content"]["uri"] == "model.glb"
    assert len(tileset["root"]["transform"]) == 16
    assert storage.uploaded[f"models/{dataset_id}/model.glb"] == raw.read_bytes()
    assert storage.directory_upload_calls[-1]["bucket"] == unified_pg_settings.s3_models_bucket
    assert storage.directory_upload_calls[-1]["prefix"] == f"models/{dataset_id}"
