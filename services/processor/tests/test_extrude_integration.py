"""``extrude_3dtiles`` 真实 PostGIS 集成测试（`GIS_TEST_UNIFIED_PG_DSN` 开启）。

覆盖：从 ``gis_data.layer_{sourceDatasetId}`` 读取 Polygon（含孔洞）/MultiPolygon、
忽略 Point/LineString、高度/基底回退、ENU 白模生成、b3dm/GLB 落盘与上传、
以及回写派生目标数据集 ``targetDatasetId``（而非源矢量数据集）。
"""

from __future__ import annotations

import json
import math
import struct
from typing import Any

import psycopg
import pytest
from prometheus_client import CollectorRegistry
from psycopg import sql
from support import FakeStorage

from gis_processor.db.repository import PostgresRepository
from gis_processor.handlers import build_default_registry
from gis_processor.handlers.model3d import enu_to_ecef_transform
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
    bbox: tuple[float, float, float, float] | None = None,
    srid: int | None = None,
    source_dataset_id: int | None = None,
    table_name: str | None = None,
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets
                (name, category, raw_key, status, bbox, srid, source_dataset_id, table_name)
            VALUES (%s, %s, %s, %s, %s::double precision[], %s, %s, %s)
            RETURNING id
            """,
            (
                name,
                category,
                raw_key,
                status,
                list(bbox) if bbox is not None else None,
                srid,
                source_dataset_id,
                table_name,
            ),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _insert_job(
    settings: Any,
    target_id: int,
    params: dict[str, Any],
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs
                (dataset_id, job_type, queue, params_json, status, trace_id)
            VALUES (%s, 'extrude_3dtiles', 'heavy', %s::jsonb, 'pending', 'trace-extrude')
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
        "table_name",
        "srid",
        "bbox",
        "center_lng",
        "center_lat",
        "center_alt",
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


def _fetch_job(settings: Any, job_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            SELECT status, progress, retry_count, error_message, started_at, finished_at
            FROM gis_core.gis_jobs WHERE id = %s
            """,
            (job_id,),
        ).fetchone()
        assert row is not None
        return {
            "status": row[0],
            "progress": row[1],
            "retry_count": row[2],
            "error_message": row[3],
            "started_at": row[4],
            "finished_at": row[5],
        }


def _parse_b3dm(raw: bytes) -> dict[str, Any]:
    magic, version, total, ft_len, ft_bin, bt_len, bt_bin = struct.unpack_from("<4sIIIIII", raw, 0)
    assert (magic, version, total, ft_bin, bt_bin) == (b"b3dm", 1, len(raw), 0, 0)
    glb_offset = 28 + ft_len + bt_len
    assert glb_offset % 8 == 0
    feature_table = json.loads(raw[28 : 28 + ft_len])
    batch_table = json.loads(raw[28 + ft_len : glb_offset])
    glb = raw[glb_offset:]
    assert glb[:4] == b"glTF" and struct.unpack_from("<I", glb, 4)[0] == 2
    assert struct.unpack_from("<I", glb, 8)[0] == len(glb)
    chunks: dict[str, bytes] = {}
    offset = 12
    while offset < len(glb):
        length, kind = struct.unpack_from("<I4s", glb, offset)
        offset += 8
        chunks[kind.strip(b"\x00").decode("ascii")] = glb[offset : offset + length]
        offset += length
    assert offset == len(glb)
    gltf = json.loads(chunks["JSON"])
    binary = chunks["BIN"]

    def accessor(index: int) -> list[Any]:
        acc = gltf["accessors"][index]
        view = gltf["bufferViews"][acc["bufferView"]]
        fmt = {5126: "f", 5123: "H", 5125: "I"}[acc["componentType"]]
        width = {"SCALAR": 1, "VEC3": 3}[acc["type"]]
        values = struct.unpack_from(f"<{acc['count'] * width}{fmt}", binary, view["byteOffset"])
        if width == 1:
            return list(values)
        return [tuple(values[i * width : (i + 1) * width]) for i in range(acc["count"])]

    attributes = gltf["meshes"][0]["primitives"][0]["attributes"]
    return {
        "feature_table": feature_table,
        "batch_table": batch_table,
        "gltf": gltf,
        "positions": accessor(attributes["POSITION"]),
        "normals": accessor(attributes["NORMAL"]),
        "batch_ids": accessor(attributes["_BATCHID"]),
        "indices": accessor(gltf["meshes"][0]["primitives"][0]["indices"]),
    }


_FEATURES = [
    (
        "POLYGON(("
        "116.45 39.45,116.55 39.45,116.55 39.55,116.45 39.55,116.45 39.45"
        "),("
        "116.48 39.48,116.48 39.52,116.52 39.52,116.52 39.48,116.48 39.48"
        "))",
        "hole-building",
        30.0,
        5.0,
    ),
    (
        "MULTIPOLYGON((("
        "116.60 39.46,116.70 39.46,116.70 39.54,116.60 39.54,116.60 39.46"
        ")),(("
        "116.61 39.47,116.63 39.47,116.63 39.49,116.61 39.49,116.61 39.47"
        ")))",
        "multi-negative-fallback",
        -5.0,
        None,
    ),
    (
        "POLYGON((116.46 39.46,116.49 39.46,116.49 39.49,116.46 39.49,116.46 39.46))",
        "null-height-fallback",
        None,
        5.0,
    ),
    ("POINT(116.5 39.5)", "ignored-point", 99.0, 0.0),
    ("LINESTRING(116.5 39.5,116.51 39.51)", "ignored-line", 99.0, 0.0),
]


def test_extrude_3dtiles_real_postgis_roundtrip(unified_pg_settings: Any) -> None:
    settings = unified_pg_settings
    source_bbox = (116.45, 39.45, 116.70, 39.55)
    source_id = _insert_dataset(
        settings,
        name="extrude-source",
        category="vector",
        raw_key="raw/vector/extrude-source.geojson",
        status="ready",
        bbox=source_bbox,
        srid=4326,
    )
    target_id = _insert_dataset(
        settings,
        name="extrude-target",
        category="model_3d",
        raw_key="raw/model_3d/extrude-target.zip",
        status="processing",
        bbox=source_bbox,
        srid=4326,
        source_dataset_id=source_id,
    )
    layer_name = f"layer_{source_id}"
    with _connect(settings) as conn:
        conn.execute(
            sql.SQL(
                """
                CREATE TABLE gis_data.{} (
                    ogc_fid integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    geom geometry,
                    name text,
                    height double precision,
                    base_z double precision
                )
                """
            ).format(sql.Identifier(layer_name))
        )
        for wkt, name, height, base_z in _FEATURES:
            conn.execute(
                sql.SQL(
                    "INSERT INTO gis_data.{} (geom, name, height, base_z) "
                    "VALUES (ST_GeomFromText(%s, 4326), %s, %s, %s)"
                ).format(sql.Identifier(layer_name)),
                (wkt, name, height, base_z),
            )
        conn.execute(
            "UPDATE gis_core.gis_datasets SET table_name = %s WHERE id = %s",
            (f"gis_data.{layer_name}", source_id),
        )

    params = {
        "sourceDatasetId": source_id,
        "targetDatasetId": target_id,
        "heightField": "height",
        "baseHeightField": "base_z",
        "heightScale": 1.0,
        "defaultHeight": 20.0,
        "color": "#E2E8F0",
    }
    job_id = _insert_job(settings, target_id, params)
    storage = FakeStorage()
    with PostgresRepository(settings) as repo:
        processor = JobProcessor(
            settings=settings,
            repository=repo,
            storage=storage,
            registry=build_default_registry(),
            metrics=Metrics(registry=CollectorRegistry()),
            shutdown=ShutdownController(settings.graceful_shutdown_seconds),
        )
        outcome = processor.handle_message(
            JobMessage(
                job_id=job_id,
                dataset_id=target_id,
                job_type="extrude_3dtiles",
                trace_id="trace-extrude-live",
            ),
            queue="heavy",
        )

    assert outcome == JobOutcome.SUCCEEDED
    job = _fetch_job(settings, job_id)
    assert job["status"] == "succeeded" and job["progress"] == 100
    assert job["started_at"] is not None and job["finished_at"] is not None
    assert job["error_message"] is None

    target = _fetch_dataset(settings, target_id)
    assert target["status"] == "ready"
    assert target["artifact_key"] == f"models/{target_id}/tileset.json"
    assert target["source_dataset_id"] == source_id
    assert target["bbox"] == pytest.approx(source_bbox)
    assert target["center_lng"] == pytest.approx(116.575)
    assert target["center_lat"] == pytest.approx(39.5)
    # alpha: base 5 + height 30 = 35；beta: 默认高度 20（base 0）；gamma: base 5 + 默认 20 = 25
    # → 绝对高程极值 [0, 35]
    assert target["center_alt"] == pytest.approx(17.5)
    meta = target["meta_json"]
    if isinstance(meta, str):
        meta = json.loads(meta)
    assert meta["kind"] == "model_3d"
    assert meta["sourceDatasetId"] == source_id and meta["targetDatasetId"] == target_id
    assert meta["heightField"] == "height" and meta["baseHeightField"] == "base_z"
    assert meta["featureCount"] == 3
    assert meta["skippedNonPolygonCount"] == 2
    assert meta["fallbackHeightCount"] == 2  # negative + null height
    assert meta["fallbackBaseCount"] == 1  # null base_z
    assert meta["triangleCount"] == 32 + 24 + 12
    assert meta["vertexCount"] == meta["triangleCount"] * 3
    assert meta["tileCount"] == 1 and meta["fileCount"] == 2
    assert meta["heightMin"] == 20.0 and meta["heightMax"] == 30.0
    assert meta["baseHeightMin"] == 0.0 and meta["baseHeightMax"] == 5.0
    assert meta["elevationMin"] == 0.0 and meta["elevationMax"] == 35.0
    assert meta["origin"] == {"lng": 116.575, "lat": 39.5, "alt": 0.0}
    assert meta["tilesetKey"] == f"models/{target_id}/tileset.json"
    assert meta["color"] == "#E2E8F0"

    # 源矢量数据集保持只读：状态、artifact_key 与表名均未被改写。
    source = _fetch_dataset(settings, source_id)
    assert source["status"] == "ready" and source["artifact_key"] is None
    assert source["table_name"] == f"gis_data.{layer_name}"

    prefix = f"models/{target_id}"
    uploaded_keys = {key for (bucket, key) in storage.directory_uploads if bucket == "gis-models"}
    assert uploaded_keys == {f"{prefix}/tileset.json", f"{prefix}/tiles/0.b3dm"}

    tileset = json.loads(storage.directory_uploads[("gis-models", f"{prefix}/tileset.json")])
    assert tileset["asset"] == {"version": "1.0", "gltfUpAxis": "Z"}
    root = tileset["root"]
    assert root["content"] == {"uri": "tiles/0.b3dm"}
    assert root["transform"] == pytest.approx(enu_to_ecef_transform(116.575, 39.5, 0.0))
    region = root["boundingVolume"]["region"]
    assert region[:4] == pytest.approx(
        [math.radians(value) for value in (116.45, 39.45, 116.70, 39.55)]
    )
    assert region[4:] == pytest.approx([0.0, 35.0])

    parsed = _parse_b3dm(storage.directory_uploads[("gis-models", f"{prefix}/tiles/0.b3dm")])
    assert parsed["feature_table"] == {"BATCH_LENGTH": 3}
    table = parsed["batch_table"]
    assert set(table) == {"name", "height", "base_z"}
    names = table["name"]
    by_name = {name: index for index, name in enumerate(names)}
    assert set(by_name) == {
        "hole-building",
        "multi-negative-fallback",
        "null-height-fallback",
    }
    assert table["height"][by_name["hole-building"]] == 30.0
    assert table["base_z"][by_name["hole-building"]] == 5.0
    assert table["height"][by_name["multi-negative-fallback"]] == -5.0
    assert table["base_z"][by_name["multi-negative-fallback"]] is None
    assert table["height"][by_name["null-height-fallback"]] is None
    assert table["base_z"][by_name["null-height-fallback"]] == 5.0

    positions = parsed["positions"]
    normals = parsed["normals"]
    batch_ids = parsed["batch_ids"]
    assert len(positions) == len(normals) == len(batch_ids) == 3 * meta["triangleCount"]
    assert parsed["indices"] == list(range(len(positions)))
    assert {round(position[2], 5) for position in positions} == {0.0, 5.0, 20.0, 25.0, 35.0}
    for normal in normals:
        assert math.sqrt(sum(component * component for component in normal)) == pytest.approx(1.0)
    # 每个 batch ID 对应一个要素；带孔面 32 三角形→96 顶点，MultiPolygon 24→72，普通面 12→36。
    expected_vertices = {
        by_name["hole-building"]: 96,
        by_name["multi-negative-fallback"]: 72,
        by_name["null-height-fallback"]: 36,
    }
    assert {batch: batch_ids.count(batch) for batch in expected_vertices} == expected_vertices
    material = parsed["gltf"]["materials"][0]["pbrMetallicRoughness"]
    assert material["baseColorFactor"] == pytest.approx([226 / 255, 232 / 255, 240 / 255, 1.0])

    # 确认没有触碰任何非目标数据集或旧 public 表；目标记录成功回写。
    with _connect(settings) as conn:
        assert conn.execute("SELECT to_regclass('public.gis_jobs')").fetchone() == (None,)
        assert conn.execute("SELECT to_regclass('gis_core.gis_jobs')").fetchone() != (None,)
        source_status = conn.execute(
            "SELECT status FROM gis_core.gis_datasets WHERE id = %s", (source_id,)
        ).fetchone()
        assert source_status == ("ready",)
