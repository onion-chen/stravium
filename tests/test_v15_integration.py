"""v1.5 空间分析算子真实 PostGIS 集成测试（`GIS_TEST_UNIFIED_PG_DSN` 开启）。

覆盖真实 ``PostgresRepository`` + 真实 GDAL 子进程 + FakeStorage：
- ``reproject``：矢量真实重投影到 EPSG:3857 + 派生目标写回；影像真实 gdalwarp→COG 上传；
- ``simplify``：真实 PostGIS ``ST_SimplifyPreserveTopology`` / ``ST_Simplify``
  生成目标表与 GIST 索引；
- ``contour``：真实 ``gdal_contour`` 从 DEM 提取等高线并经 ``ogr2ogr`` 导入 PostGIS。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import psycopg
import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, create_geotiff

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
    name: str,
    category: str,
    raw_key: str,
    status: str,
    srid: int | None = None,
    bbox: tuple[float, float, float, float] | None = None,
    table_name: str | None = None,
    source_dataset_id: int | None = None,
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets
                (name, category, raw_key, status, srid, bbox, table_name, source_dataset_id)
            VALUES (%s, %s, %s, %s, %s, %s::double precision[], %s, %s)
            RETURNING id
            """,
            (
                name,
                category,
                raw_key,
                status,
                srid,
                list(bbox) if bbox is not None else None,
                table_name,
                source_dataset_id,
            ),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _insert_job(settings: Any, dataset_id: int, job_type: str, params: dict[str, Any]) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs
                (dataset_id, job_type, queue, params_json, status, trace_id)
            VALUES (%s, %s, 'heavy', %s::jsonb, 'pending', 'trace-v15')
            RETURNING id
            """,
            (dataset_id, job_type, json.dumps(params)),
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
        "meta_json",
        "status",
        "source_dataset_id",
    )
    with _connect(settings) as conn:
        row = conn.execute(
            f"SELECT {', '.join(columns)} FROM gis_core.gis_datasets WHERE id = %s",
            (dataset_id,),
        ).fetchone()
        assert row is not None
        return dict(zip(columns, row, strict=True))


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
            trace_id="trace-v15-live",
        ),
        queue="heavy",
    )


def _assert_job_succeeded(settings: Any, job_id: int) -> None:
    job = _fetch_job(settings, job_id)
    assert job["status"] == "succeeded" and job["progress"] == 100, job
    assert job["started_at"] is not None and job["finished_at"] is not None
    assert job["error_message"] is None


def _create_line_source_table(settings: Any, dataset_id: int) -> None:
    """建一张 EPSG:4326 的折线源表 ``gis_data.layer_{id}``（两条线含细小抖动）。"""
    with _connect(settings) as conn:
        conn.execute(f"DROP TABLE IF EXISTS gis_data.layer_{dataset_id} CASCADE")
        conn.execute(
            f"""
            CREATE TABLE gis_data.layer_{dataset_id} (
                ogc_fid serial PRIMARY KEY,
                geom geometry(LineString, 4326),
                name text
            )
            """
        )
        wiggly = [(116.0 + i * 0.01, 39.0 + (0.005 if i % 2 else 0.0)) for i in range(20)]
        wiggly_points = ", ".join(f"{x:.4f} {y:.4f}" for x, y in wiggly)
        conn.execute(
            f"""
            INSERT INTO gis_data.layer_{dataset_id} (geom, name)
            VALUES
                (ST_GeomFromText('LINESTRING({wiggly_points})', 4326), 'a'),
                (ST_GeomFromText('LINESTRING(120.0 30.0, 120.1 30.02, 120.2 30.0)', 4326), 'b')
            """
        )


def test_reproject_vector_real_postgis_roundtrip(
    unified_pg_settings: Any,
) -> None:
    settings = unified_pg_settings
    bbox = (116.0, 30.0, 120.2, 39.005)
    raw_key = "raw/vector/reproject-live.geojson"
    source_id = _insert_dataset(
        settings,
        name="reproject-vector-source",
        category="vector",
        raw_key=raw_key,
        status="ready",
        srid=4326,
        bbox=bbox,
        table_name="gis_data.layer_pending",
    )
    _create_line_source_table(settings, source_id)
    with _connect(settings) as conn:
        conn.execute(
            "UPDATE gis_core.gis_datasets SET table_name = %s WHERE id = %s",
            (f"gis_data.layer_{source_id}", source_id),
        )
    target_id = _insert_dataset(
        settings,
        name="reproject-vector-target",
        category="vector",
        raw_key=raw_key,
        status="processing",
        srid=4326,
        bbox=bbox,
        source_dataset_id=source_id,
    )
    job_id = _insert_job(
        settings,
        target_id,
        "reproject",
        {"sourceDatasetId": source_id, "targetDatasetId": target_id, "targetSrid": 3857},
    )
    storage = FakeStorage()
    with PostgresRepository(settings) as repo:
        outcome = _run_job(
            settings,
            repo,
            storage,
            job_id=job_id,
            dataset_id=target_id,
            job_type="reproject",
        )

    assert outcome == JobOutcome.SUCCEEDED
    _assert_job_succeeded(settings, job_id)
    target = _fetch_dataset(settings, target_id)
    assert target["status"] == "ready"
    assert target["table_name"] == f"gis_data.layer_{target_id}"
    assert target["srid"] == 3857
    assert target["bbox"] == pytest.approx(bbox, abs=1e-3)
    assert target["artifact_key"] is None
    meta = target["meta_json"]
    if isinstance(meta, str):
        meta = json.loads(meta)
    assert meta["kind"] == "vector" and meta["generator"] == "reproject"
    assert meta["reprojected"] is True
    assert meta["sourceDatasetId"] == source_id and meta["targetDatasetId"] == target_id
    assert meta["sourceSrid"] == 4326 and meta["targetSrid"] == 3857
    assert meta["featureCount"] == 2
    assert [field["name"] for field in meta["fields"]] == ["name"]
    assert meta["sourceTable"] == f"gis_data.layer_{source_id}"
    assert meta["targetTable"] == f"gis_data.layer_{target_id}"
    assert meta["bboxWgs84"] == pytest.approx(bbox, abs=1e-3)

    with _connect(settings) as conn:
        target_rows = conn.execute(
            f"SELECT name, ST_SRID(geom), ST_NPoints(geom), "
            f"ST_X(ST_StartPoint(ST_Transform(geom, 4326))) "
            f"FROM gis_data.layer_{target_id} ORDER BY name"
        ).fetchall()
        assert [row[0] for row in target_rows] == ["a", "b"]
        assert all(row[1] == 3857 for row in target_rows)
        assert target_rows[0][2] == 20 and target_rows[1][2] == 3
        assert target_rows[0][3] == pytest.approx(116.0, abs=1e-6)
        source_rows = conn.execute(
            "SELECT name, ST_SRID(geom), ST_NPoints(geom) "
            f"FROM gis_data.layer_{source_id} ORDER BY name"
        ).fetchall()
        assert [(row[0], row[1], row[2]) for row in source_rows] == [
            ("a", 4326, 20),
            ("b", 4326, 3),
        ]
    source = _fetch_dataset(settings, source_id)
    assert source["status"] == "ready" and source["table_name"] == f"gis_data.layer_{source_id}"


def test_reproject_imagery_real_postgis_and_cog_upload(
    unified_pg_settings: Any, gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = unified_pg_settings
    bbox = (116.0, 39.0, 118.0, 40.0)
    raw_key = "raw/imagery/reproject-live.tif"
    source_tif = create_geotiff(
        gdal_bin_dir,
        tmp_path / "reproject-source.tif",
        width=64,
        height=64,
        bands=3,
        bounds=(116.0, 40.0, 118.0, 39.0),
    )
    source_id = _insert_dataset(
        settings,
        name="reproject-imagery-source",
        category="imagery",
        raw_key=raw_key,
        status="ready",
        srid=4326,
        bbox=bbox,
    )
    with _connect(settings) as conn:
        conn.execute(
            "UPDATE gis_core.gis_datasets SET artifact_key = %s WHERE id = %s",
            (f"cog/{source_id}.tif", source_id),
        )
    target_id = _insert_dataset(
        settings,
        name="reproject-imagery-target",
        category="imagery",
        raw_key=raw_key,
        status="processing",
        srid=3857,
        bbox=bbox,
        source_dataset_id=source_id,
    )
    job_id = _insert_job(
        settings,
        target_id,
        "reproject",
        {"sourceDatasetId": source_id, "targetDatasetId": target_id, "targetSrid": 3857},
    )
    storage = FakeStorage()
    storage.cog_files[f"cog/{source_id}.tif"] = source_tif
    with PostgresRepository(settings) as repo:
        outcome = _run_job(
            settings,
            repo,
            storage,
            job_id=job_id,
            dataset_id=target_id,
            job_type="reproject",
        )

    assert outcome == JobOutcome.SUCCEEDED
    _assert_job_succeeded(settings, job_id)
    target = _fetch_dataset(settings, target_id)
    assert target["status"] == "ready"
    assert target["artifact_key"] == f"cog/{target_id}.tif"
    assert target["srid"] == 3857
    assert target["bbox"] == pytest.approx(bbox, abs=0.01)
    meta = target["meta_json"]
    if isinstance(meta, str):
        meta = json.loads(meta)
    assert meta["kind"] == "imagery" and meta["generator"] == "reproject"
    assert meta["reprojected"] is True
    assert meta["sourceDatasetId"] == source_id and meta["targetDatasetId"] == target_id
    assert meta["sourceSrid"] == 4326 and meta["targetSrid"] == 3857
    assert meta["sourceFrom"] == "cog" and meta["sourceKey"] == f"cog/{source_id}.tif"
    assert meta["cogKey"] == f"cog/{target_id}.tif"
    # 从 EPSG:4326 重投影到 EPSG:3857 后网格尺寸随纬度变化（本地 GDAL 为 76×49），
    # 只要求为正且波段数保留，不把具体重采样网格写死。
    assert meta["width"] > 0 and meta["height"] > 0 and meta["bandCount"] == 3
    assert f"cog/{target_id}.tif" in storage.uploaded
    uploaded = storage.uploaded[f"cog/{target_id}.tif"]
    assert uploaded[:4] in (b"II*\x00", b"MM\x00*")
    # 用真实 gdalinfo 确认上传字节的坐标系与 COG 布局。
    uploaded_path = tmp_path / "uploaded-cog.tif"
    uploaded_path.write_bytes(uploaded)
    gdalinfo = gdal_bin_dir / "gdalinfo.exe"
    if not gdalinfo.exists():
        gdalinfo = gdal_bin_dir / "gdalinfo"
    info = subprocess.run(
        [str(gdalinfo), "-json", str(uploaded_path)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout
    parsed = json.loads(info)
    assert "3857" in json.dumps(parsed.get("stac", {})) or "3857" in str(
        parsed.get("coordinateSystem", {})
    )
    layout = parsed.get("metadata", {}).get("IMAGE_STRUCTURE", {}).get("LAYOUT")
    assert layout == "COG"
    source_after = _fetch_dataset(settings, source_id)
    assert (
        source_after["status"] == "ready" and source_after["artifact_key"] == f"cog/{source_id}.tif"
    )


@pytest.mark.parametrize("preserve_topology", [True, False])
def test_simplify_real_postgis_roundtrip(unified_pg_settings: Any, preserve_topology: bool) -> None:
    settings = unified_pg_settings
    raw_key = "raw/vector/simplify-live.geojson"
    source_id = _insert_dataset(
        settings,
        name="simplify-source",
        category="vector",
        raw_key=raw_key,
        status="ready",
        srid=4326,
        bbox=(116.0, 30.0, 120.2, 39.005),
    )
    _create_line_source_table(settings, source_id)
    with _connect(settings) as conn:
        conn.execute(
            "UPDATE gis_core.gis_datasets SET table_name = %s WHERE id = %s",
            (f"gis_data.layer_{source_id}", source_id),
        )
    target_id = _insert_dataset(
        settings,
        name="simplify-target",
        category="vector",
        raw_key=raw_key,
        status="processing",
        srid=4326,
        bbox=(116.0, 30.0, 120.2, 39.005),
        source_dataset_id=source_id,
    )
    job_id = _insert_job(
        settings,
        target_id,
        "simplify",
        {
            "sourceDatasetId": source_id,
            "targetDatasetId": target_id,
            "tolerance": 0.02,
            "preserveTopology": preserve_topology,
        },
    )
    storage = FakeStorage()
    with PostgresRepository(settings) as repo:
        outcome = _run_job(
            settings,
            repo,
            storage,
            job_id=job_id,
            dataset_id=target_id,
            job_type="simplify",
        )

    assert outcome == JobOutcome.SUCCEEDED
    _assert_job_succeeded(settings, job_id)
    target = _fetch_dataset(settings, target_id)
    assert target["status"] == "ready"
    assert target["table_name"] == f"gis_data.layer_{target_id}"
    assert target["srid"] == 4326
    assert target["artifact_key"] is None
    assert target["bbox"] == pytest.approx((116.0, 30.0, 120.2, 39.005), abs=1e-3)
    meta = target["meta_json"]
    if isinstance(meta, str):
        meta = json.loads(meta)
    assert meta["kind"] == "vector" and meta["generator"] == "simplify"
    assert meta["sourceDatasetId"] == source_id and meta["targetDatasetId"] == target_id
    assert meta["tolerance"] == 0.02
    assert meta["preserveTopology"] is preserve_topology
    expected_method = "ST_SimplifyPreserveTopology" if preserve_topology else "ST_Simplify"
    assert meta["method"] == expected_method
    assert meta["featureCount"] == 2
    assert [field["name"] for field in meta["fields"]] == ["name"]
    assert meta["bboxWgs84"] == pytest.approx((116.0, 30.0, 120.2, 39.005), abs=1e-3)

    with _connect(settings) as conn:
        source_rows = conn.execute(
            "SELECT name, ST_NPoints(geom), ST_SRID(geom) "
            f"FROM gis_data.layer_{source_id} ORDER BY name"
        ).fetchall()
        target_rows = conn.execute(
            "SELECT name, ST_NPoints(geom), ST_SRID(geom) "
            f"FROM gis_data.layer_{target_id} ORDER BY name"
        ).fetchall()
        assert source_rows == [("a", 20, 4326), ("b", 3, 4326)]
        assert [row[0] for row in target_rows] == ["a", "b"]
        assert all(row[2] == 4326 for row in target_rows)
        assert target_rows[0][1] < 20 and target_rows[0][1] >= 2
        assert target_rows[1][1] <= 3
        indexes = conn.execute(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = 'gis_data' AND tablename = %s",
            (f"layer_{target_id}",),
        ).fetchall()
        assert any("USING gist" in indexdef for (indexdef,) in indexes), indexes
    source = _fetch_dataset(settings, source_id)
    assert source["status"] == "ready" and source["table_name"] == f"gis_data.layer_{source_id}"


def _make_dem_geotiff(tmp_path: Path, gdal_bin_dir: Path) -> Path:
    """写一个 20×20 的合成 DEM（EPSG:4326，116–118E / 39–41N，高程沿东/北递增）。"""
    asc_path = tmp_path / "contour-dem.asc"
    lines = [
        "ncols 20",
        "nrows 20",
        "xllcorner 116.0",
        "yllcorner 39.0",
        "cellsize 0.1",
        "NODATA_value -9999",
    ]
    for row in range(20):
        values = [f"{50.0 + col * 10.0 + row * 5.0:.2f}" for col in range(20)]
        lines.append(" ".join(values))
    asc_path.write_text("\n".join(lines) + "\n", encoding="ascii")
    tif_path = tmp_path / "contour-dem.tif"
    gdal_translate = gdal_bin_dir / "gdal_translate.exe"
    if not gdal_translate.exists():
        gdal_translate = gdal_bin_dir / "gdal_translate"
    subprocess.run(
        [
            str(gdal_translate),
            "-q",
            "-of",
            "GTiff",
            "-a_srs",
            "EPSG:4326",
            str(asc_path),
            str(tif_path),
        ],
        check=True,
        capture_output=True,
    )
    assert tif_path.is_file() and tif_path.stat().st_size > 0
    return tif_path


def test_contour_real_postgis_roundtrip(
    unified_pg_settings: Any, gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = unified_pg_settings
    bbox = (116.0, 39.0, 118.0, 41.0)
    raw_key = "raw/terrain/contour-live.tif"
    dem_path = _make_dem_geotiff(tmp_path, gdal_bin_dir)
    source_id = _insert_dataset(
        settings,
        name="contour-dem-source",
        category="terrain",
        raw_key=raw_key,
        status="ready",
        srid=4326,
        bbox=bbox,
    )
    target_id = _insert_dataset(
        settings,
        name="contour-target",
        category="vector",
        raw_key=raw_key,
        status="processing",
        srid=4326,
        bbox=bbox,
        source_dataset_id=source_id,
    )
    job_id = _insert_job(
        settings,
        target_id,
        "contour",
        {
            "sourceDatasetId": source_id,
            "targetDatasetId": target_id,
            "interval": 50.0,
            "elevationField": "elevation",
        },
    )
    storage = FakeStorage(raw_files={raw_key: dem_path})
    with PostgresRepository(settings) as repo:
        outcome = _run_job(
            settings,
            repo,
            storage,
            job_id=job_id,
            dataset_id=target_id,
            job_type="contour",
        )

    assert outcome == JobOutcome.SUCCEEDED
    _assert_job_succeeded(settings, job_id)
    target = _fetch_dataset(settings, target_id)
    assert target["status"] == "ready"
    assert target["table_name"] == f"gis_data.layer_{target_id}"
    assert target["srid"] == 4326
    assert target["artifact_key"] is None
    assert target["bbox"] is not None
    assert target["bbox"][0] == pytest.approx(116.0, abs=0.3)
    assert target["bbox"][2] == pytest.approx(118.0, abs=0.3)
    assert target["bbox"][1] == pytest.approx(39.0, abs=0.3)
    assert target["bbox"][3] == pytest.approx(41.0, abs=0.3)
    meta = target["meta_json"]
    if isinstance(meta, str):
        meta = json.loads(meta)
    assert meta["kind"] == "vector" and meta["generator"] == "contour"
    assert meta["sourceDatasetId"] == source_id and meta["targetDatasetId"] == target_id
    assert meta["interval"] == 50.0 and meta["elevationField"] == "elevation"
    assert meta["featureCount"] > 0
    assert [field["name"] for field in meta["fields"]] == ["elevation"]
    assert meta["bboxWgs84"] == pytest.approx(target["bbox"], abs=1e-6)

    with _connect(settings) as conn:
        row = conn.execute(
            f"""
            SELECT count(*), min(elevation), max(elevation),
                   bool_and(ST_SRID(geom) = 4326),
                   bool_and(ST_GeometryType(geom) IN ('ST_LineString', 'ST_MultiLineString'))
            FROM gis_data.layer_{target_id}
            """
        ).fetchone()
        assert row is not None
        assert row[0] == meta["featureCount"]
        assert row[1] >= 50.0 and row[2] <= 300.0
        assert row[3] is True and row[4] is True
        elevations = [
            float(r[0])
            for r in conn.execute(
                f"SELECT DISTINCT elevation FROM gis_data.layer_{target_id} ORDER BY elevation"
            ).fetchall()
        ]
        assert elevations
        assert all(abs(value / 50.0 - round(value / 50.0)) < 1e-6 for value in elevations)
    source = _fetch_dataset(settings, source_id)
    assert source["status"] == "ready"
    assert source["table_name"] is None
