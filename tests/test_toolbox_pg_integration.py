"""真实 PostgreSQL 集成测试：工具箱任务无数据集/注册回写/失败隔离。

由 ``GIS_TEST_UNIFIED_PG_DSN`` 启用（库名必须包含 test）。
"""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from gis_processor.db.repository import PostgresRepository
from gis_processor.models import DatasetUpdate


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


def _insert_dataset(settings: Any, *, category: str, raw_key: str, status: str) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets (name, category, raw_key, status)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            ("toolbox-dataset", category, raw_key, status),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _insert_job(
    settings: Any,
    *,
    dataset_id: int | None,
    job_type: str,
    params: dict[str, Any],
    task_name: str = "工具箱测试任务",
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs
                (dataset_id, job_type, queue, status, params_json, task_name, trace_id)
            VALUES (%s, %s, 'heavy', 'pending', %s, %s, 'trace-toolbox')
            RETURNING id
            """,
            (dataset_id, job_type, Jsonb(params), task_name),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _job_row(settings: Any, job_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            SELECT status, result_json, error_message, dataset_id, task_name
            FROM gis_core.gis_jobs WHERE id = %s
            """,
            (job_id,),
        ).fetchone()
        assert row is not None
        return {
            "status": row[0],
            "result_json": row[1],
            "error_message": row[2],
            "dataset_id": row[3],
            "task_name": row[4],
        }


def _dataset_row(settings: Any, dataset_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            SELECT status, artifact_key, srid, bbox, meta_json
            FROM gis_core.gis_datasets WHERE id = %s
            """,
            (dataset_id,),
        ).fetchone()
        assert row is not None
        return {
            "status": row[0],
            "artifact_key": row[1],
            "srid": row[2],
            "bbox": row[3],
            "meta_json": row[4],
        }


def test_toolbox_workspace_job_without_dataset_roundtrip(
    unified_pg_settings: Any,
) -> None:
    settings = unified_pg_settings
    params = {
        "dataDir": "D:/data/toolbox",
        "outputDir": "outputs/postprocess/20261227_task_1",
        "inputMode": "workspace",
        "inputPaths": ["inputs/a.zip"],
        "registerAsDataset": False,
        "minZoom": 0,
        "maxZoom": 2,
    }
    job_id = _insert_job(
        settings,
        dataset_id=None,
        job_type="toolbox_tiles_package",
        params=params,
        task_name="瓦片打包测试",
    )
    result = {
        "success": True,
        "toolType": "toolbox_tiles_package",
        "jobId": job_id,
        "taskName": "瓦片打包测试",
        "outputDir": params["outputDir"],
        "files": [{"path": "result.mbtiles", "size": 10}],
        "fileCount": 1,
        "totalBytes": 10,
    }
    with PostgresRepository(settings) as repo:
        claim = repo.claim_next_job(
            worker_id="test-worker",
            queues=["heavy"],
            max_retries=3,
            lease_ttl_seconds=30,
        )
        assert claim is not None
        assert claim.outcome.value == "claimed"
        assert claim.job is not None and claim.job.id == job_id
        assert claim.job.dataset_id is None
        assert claim.dataset is None
        assert claim.job.task_name == "瓦片打包测试"
        assert repo.complete_job_success(
            job_id,
            worker_id="test-worker",
            attempt=claim.job.retry_count,
            dataset_update=DatasetUpdate(),
            result_json=result,
        )
    row = _job_row(settings, job_id)
    assert row["status"] == "succeeded"
    assert row["dataset_id"] is None
    assert row["result_json"] == result
    assert row["error_message"] is None
    assert row["task_name"] == "瓦片打包测试"


def test_toolbox_register_success_updates_target_only(
    unified_pg_settings: Any,
) -> None:
    settings = unified_pg_settings
    source_id = _insert_dataset(
        settings, category="vector", raw_key="raw/vector/source.geojson", status="ready"
    )
    target_id = _insert_dataset(
        settings,
        category="model_3d",
        raw_key="toolbox/outputs/tiles3d/task/model",
        status="processing",
    )
    params = {
        "dataDir": "D:/data/toolbox",
        "outputDir": "outputs/tiles3d/task",
        "inputMode": "dataset",
        "inputPaths": [],
        "registerAsDataset": True,
        "sourceDatasetId": source_id,
        "targetDatasetId": target_id,
        "heightField": "height",
    }
    job_id = _insert_job(
        settings,
        dataset_id=target_id,
        job_type="toolbox_white_model_3dtiles",
        params=params,
    )
    result = {"success": True, "toolType": "toolbox_white_model_3dtiles"}
    with PostgresRepository(settings) as repo:
        claim = repo.claim_next_job(
            worker_id="test-worker",
            queues=["heavy"],
            max_retries=3,
            lease_ttl_seconds=30,
        )
        assert claim is not None and claim.job is not None
        assert claim.job.id == job_id
        assert claim.dataset is not None and claim.dataset.id == target_id
        update = DatasetUpdate(
            status="ready",
            artifact_key=f"models/{target_id}/tileset.json",
            srid=4326,
            bbox=(116.0, 39.0, 117.0, 40.0),
            meta_json={"kind": "toolbox", "fileCount": 2},
        )
        assert repo.complete_job_success(
            job_id,
            worker_id="test-worker",
            attempt=claim.job.retry_count,
            dataset_update=update,
            result_json=result,
        )
    target = _dataset_row(settings, target_id)
    assert target["status"] == "ready"
    assert target["artifact_key"] == f"models/{target_id}/tileset.json"
    assert target["srid"] == 4326
    assert list(target["bbox"]) == [116.0, 39.0, 117.0, 40.0]
    assert target["meta_json"]["kind"] == "toolbox"
    assert target["meta_json"]["fileCount"] == 2
    source = _dataset_row(settings, source_id)
    assert source["status"] == "ready"
    assert source["artifact_key"] is None
    assert source["meta_json"] == {}
    row = _job_row(settings, job_id)
    assert row["status"] == "succeeded"
    assert row["result_json"] == result


def test_toolbox_failure_does_not_mark_source_dataset_failed(
    unified_pg_settings: Any,
) -> None:
    settings = unified_pg_settings
    source_id = _insert_dataset(
        settings, category="vector", raw_key="raw/vector/source.geojson", status="ready"
    )
    params = {
        "dataDir": "D:/data/toolbox",
        "outputDir": "outputs/vector/task",
        "inputMode": "dataset",
        "inputPaths": [],
        "registerAsDataset": False,
        "sourceDatasetId": source_id,
    }
    job_id = _insert_job(
        settings,
        dataset_id=source_id,
        job_type="toolbox_vector_tiles",
        params=params,
    )
    with PostgresRepository(settings) as repo:
        claim = repo.claim_next_job(
            worker_id="test-worker",
            queues=["heavy"],
            max_retries=1,
            lease_ttl_seconds=30,
        )
        assert claim is not None and claim.job is not None
        outcome = repo.fail_job(
            job_id,
            worker_id="test-worker",
            attempt=claim.job.retry_count,
            error_message="样例输入无法读取",
            max_retries=1,
        )
        assert outcome.value == "exhausted"
    assert _job_row(settings, job_id)["status"] == "failed"
    assert _dataset_row(settings, source_id)["status"] == "ready"
    assert _dataset_row(settings, source_id)["meta_json"] == {}


def test_toolbox_register_failure_marks_target_failed_with_error(
    unified_pg_settings: Any,
) -> None:
    settings = unified_pg_settings
    target_id = _insert_dataset(
        settings,
        category="terrain",
        raw_key="toolbox/outputs/terrain/task",
        status="processing",
    )
    params = {
        "dataDir": "D:/data/toolbox",
        "outputDir": "outputs/terrain/task",
        "inputMode": "workspace",
        "inputPaths": ["inputs/dem.tif"],
        "registerAsDataset": True,
        "targetDatasetId": target_id,
    }
    job_id = _insert_job(
        settings,
        dataset_id=target_id,
        job_type="toolbox_terrain_tiles",
        params=params,
    )
    with PostgresRepository(settings) as repo:
        claim = repo.claim_next_job(
            worker_id="test-worker",
            queues=["heavy"],
            max_retries=1,
            lease_ttl_seconds=30,
        )
        assert claim is not None and claim.job is not None
        outcome = repo.fail_job(
            job_id,
            worker_id="test-worker",
            attempt=claim.job.retry_count,
            error_message="DEM 缺少坐标系",
            max_retries=1,
        )
        assert outcome.value == "exhausted"
    row = _job_row(settings, job_id)
    assert row["status"] == "failed"
    assert row["error_message"] == "DEM 缺少坐标系"
    assert row["result_json"]["success"] is False
    assert "DEM 缺少坐标系" in row["result_json"]["error"]
    target = _dataset_row(settings, target_id)
    assert target["status"] == "failed"
    assert target["meta_json"]["toolboxError"] == "DEM 缺少坐标系"


def test_repository_old_schema_without_v11_columns_still_completes(
    pg_settings: Any,
) -> None:
    """未执行 V11 的旧库：缺 task_name/output_dir/result_json 时普通算子仍可完成。"""

    settings = pg_settings
    with _connect(settings) as conn:
        dataset_row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets (name, data_type, raw_key, status)
            VALUES ('old-schema', 'vector', 'raw/old.geojson', 'processing')
            RETURNING id
            """
        ).fetchone()
        assert dataset_row is not None
        dataset_id = int(dataset_row[0])
        job_row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs (dataset_id, job_type, queue, status)
            VALUES (%s, 'ingest_vector', 'heavy', 'pending')
            RETURNING id
            """,
            (dataset_id,),
        ).fetchone()
        assert job_row is not None
        job_id = int(job_row[0])
    with PostgresRepository(settings) as repo:
        claim = repo.claim_next_job(
            worker_id="test-worker",
            queues=["heavy"],
            max_retries=2,
            lease_ttl_seconds=30,
        )
        assert claim is not None and claim.job is not None
        assert claim.job.id == job_id
        assert claim.job.task_name is None
        assert claim.job.output_dir is None
        assert claim.job.result_json == {}
        assert repo.complete_job_success(
            job_id,
            worker_id="test-worker",
            attempt=claim.job.retry_count,
            dataset_update=DatasetUpdate(status="ready"),
            result_json={"success": True},
        )
    with _connect(settings) as conn:
        row = conn.execute(
            "SELECT status FROM gis_core.gis_jobs WHERE id = %s", (job_id,)
        ).fetchone()
        assert row is not None and row[0] == "succeeded"
