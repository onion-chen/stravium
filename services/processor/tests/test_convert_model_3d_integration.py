"""``convert_model_3d`` 真实 PostGIS 集成测试（`GIS_TEST_UNIFIED_PG_DSN` 开启）。

真实 ``PostgresRepository`` + 真实任务生命周期 + FakeStorage：覆盖 glb/gltf/obj/3dtiles
四种目标产物的 artifact_key 白名单、派生目标数据集回写（sourceDatasetId/bbox/center/
meta）、源数据集只读与 job started_at/finished_at。
"""

from __future__ import annotations

import base64
import json
import struct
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
    raw_key: str,
    status: str,
    bbox: tuple[float, float, float, float] | None,
    center: tuple[float, float, float] | None = None,
    source_dataset_id: int | None = None,
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets
                (name, category, raw_key, status, bbox, srid,
                 center_lng, center_lat, center_alt, source_dataset_id)
            VALUES (%s, 'model_3d', %s, %s, %s::double precision[], 4326, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                name,
                raw_key,
                status,
                list(bbox) if bbox is not None else None,
                center[0] if center else None,
                center[1] if center else None,
                center[2] if center else None,
                source_dataset_id,
            ),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _insert_job(settings: Any, target_id: int, params: dict[str, Any]) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs
                (dataset_id, job_type, queue, params_json, status, trace_id)
            VALUES (%s, 'convert_model_3d', 'heavy', %s::jsonb, 'pending', 'trace-convert')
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
        "center_lng",
        "center_lat",
        "center_alt",
        "source_dataset_id",
        "meta_json",
    )
    with _connect(settings) as conn:
        row = conn.execute(
            f"SELECT {', '.join(columns)} FROM gis_core.gis_datasets WHERE id = %s",
            (dataset_id,),
        ).fetchone()
        assert row is not None
        return dict(zip(columns, row, strict=True))


def _triangle_glb() -> bytes:
    return build_glb(
        positions=[(0.0, 1.0, 0.0), (1.0, 0.0, 0.0), (-1.0, 0.0, 0.0)],
        normals=[(0.0, 0.0, 1.0), (0.0, 0.0, 1.0), (0.0, 0.0, 1.0)],
        batch_ids=[0, 0, 0],
        indices=[0, 1, 2],
        color=(0.8, 0.2, 0.1),
    )


def _read_gltf_positions(payload: dict[str, Any]) -> list[tuple[float, float, float]]:
    uri = payload["buffers"][0]["uri"]
    assert uri.startswith("data:application/octet-stream;base64,")
    binary = base64.b64decode(uri.split(",", 1)[1])
    accessor = payload["accessors"][0]
    view = payload["bufferViews"][accessor["bufferView"]]
    values = struct.unpack_from(f"<{accessor['count'] * 3}f", binary, view["byteOffset"])
    return [tuple(values[i * 3 : (i + 1) * 3]) for i in range(accessor["count"])]


_EXPECTED = {
    "glb": ("models/{id}/model.glb", ["model.glb"]),
    "gltf": ("models/{id}/model.gltf", ["model.gltf"]),
    "obj": ("models/{id}/model.obj", ["model.obj"]),
    "3dtiles": ("models/{id}/tileset.json", ["model.glb", "tileset.json"]),
}


@pytest.mark.parametrize("target_format", ["glb", "gltf", "obj", "3dtiles"])
def test_convert_model_3d_real_postgis_roundtrip(
    unified_pg_settings: Any, target_format: str
) -> None:
    settings = unified_pg_settings
    bbox = (116.0, 39.0, 117.0, 40.0)
    center = (116.5, 39.5, 10.0)
    raw_key = "raw/model_3d/integration-source.glb"
    raw_file = settings.work_dir / f"convert-src-{target_format}.glb"
    raw_file.parent.mkdir(parents=True, exist_ok=True)
    raw_file.write_bytes(_triangle_glb())
    source_id = _insert_dataset(
        settings,
        name="convert-source",
        raw_key=raw_key,
        status="ready",
        bbox=bbox,
        center=center,
    )
    target_id = _insert_dataset(
        settings,
        name=f"convert-target-{target_format}",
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
            "targetFormat": target_format,
            "upAxis": "Z",
            "scale": 2.0,
            "draco": False,
        },
    )
    storage = FakeStorage(raw_files={raw_key: raw_file})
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
                job_type="convert_model_3d",
                trace_id="trace-convert-live",
            ),
            queue="heavy",
        )

    assert outcome == JobOutcome.SUCCEEDED
    with _connect(settings) as conn:
        row = conn.execute(
            "SELECT status, progress, started_at, finished_at, error_message "
            "FROM gis_core.gis_jobs WHERE id = %s",
            (job_id,),
        ).fetchone()
        assert row is not None
        assert row[0] == "succeeded" and row[1] == 100
        assert row[2] is not None and row[3] is not None and row[4] is None
        assert conn.execute("SELECT to_regclass('public.gis_jobs')").fetchone() == (None,)

    target = _fetch_dataset(settings, target_id)
    expected_artifact, expected_files = _EXPECTED[target_format]
    expected_artifact = expected_artifact.format(id=target_id)
    assert target["status"] == "ready"
    assert target["artifact_key"] == expected_artifact
    assert target["source_dataset_id"] == source_id
    assert target["bbox"] == pytest.approx(bbox)
    assert target["center_lng"] == pytest.approx(center[0])
    assert target["center_lat"] == pytest.approx(center[1])
    assert target["center_alt"] == pytest.approx(center[2])
    meta = target["meta_json"]
    if isinstance(meta, str):
        meta = json.loads(meta)
    assert meta["kind"] == "model_3d" and meta["generator"] == "convert_model_3d"
    assert meta["sourceDatasetId"] == source_id and meta["targetDatasetId"] == target_id
    assert meta["targetFormat"] == target_format and meta["sourceFormat"] == "glb"
    assert meta["upAxis"] == "Z" and meta["sourceUpAxis"] == "Y"
    assert meta["axisRotated"] is True and meta["scale"] == 2.0
    assert meta["vertexCount"] == 3 and meta["triangleCount"] == 1
    assert meta["draco"] is False
    assert meta["artifactKey"] == expected_artifact
    assert meta["fileCount"] == len(expected_files)
    if target_format == "3dtiles":
        assert meta["tileCount"] == 1 and meta["assetVersion"] == "1.1"
        assert meta["tilesetKey"] == expected_artifact
        # 与 package_3dtiles 的单模型封装约定一致：fileFormats 记录模型文件格式，
        # tileset.json 通过 tileCount/fileCount/tilesetKey 表达（fileCount 仍为 2）。
        assert meta["fileFormats"] == ["glb"] and meta["fileCount"] == 2

    prefix = f"models/{target_id}"
    expected_keys = {f"{prefix}/{name}" for name in expected_files}
    uploaded_keys = {key for (bucket, key) in storage.directory_uploads if bucket == "gis-models"}
    assert uploaded_keys == expected_keys
    assert storage.directory_upload_calls[0]["prefix"] == prefix

    if target_format == "gltf":
        payload = json.loads(storage.directory_uploads[("gis-models", f"{prefix}/model.gltf")])
        assert payload["asset"]["version"] == "2.0"
        positions = _read_gltf_positions(payload)
        # 源 (0,1,0),(1,0,0),(-1,0,0)；Y→Z + scale 2 → (0,0,2),(2,0,0),(-2,0,0)
        assert sorted(positions) == sorted([(0.0, 0.0, 2.0), (2.0, 0.0, 0.0), (-2.0, 0.0, 0.0)])
    elif target_format == "glb":
        data = storage.directory_uploads[("gis-models", f"{prefix}/model.glb")]
        assert data[:4] == b"glTF" and struct.unpack_from("<I", data, 4)[0] == 2
    elif target_format == "obj":
        text = storage.directory_uploads[("gis-models", f"{prefix}/model.obj")].decode()
        vertices = [line.split()[1:] for line in text.splitlines() if line.startswith("v ")]
        assert sorted(vertices) == sorted([["0", "0", "2"], ["2", "0", "0"], ["-2", "0", "0"]])
    else:
        tileset = json.loads(storage.directory_uploads[("gis-models", f"{prefix}/tileset.json")])
        assert tileset["asset"] == {"version": "1.1", "gltfUpAxis": "Z"}
        assert tileset["root"]["content"] == {"uri": "model.glb"}
        content = storage.directory_uploads[("gis-models", f"{prefix}/model.glb")]
        assert content[:4] == b"glTF"

    source = _fetch_dataset(settings, source_id)
    assert source["status"] == "ready" and source["artifact_key"] is None
    assert source["bbox"] == pytest.approx(bbox)
