"""V3 三层 Schema（gis_core）与 V2 任务时间字段的真实 PostgreSQL 集成测试。

由 ``GIS_TEST_UNIFIED_PG_DSN`` 启用；fixture 会移除测试库中残留的旧 public
业务表，因此这些用例同时证明 Worker 不再依赖 public.gis_jobs / public.gis_datasets。
"""

from __future__ import annotations

import json
from typing import Any

import psycopg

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


def _insert_dataset(settings: Any) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets (name, category, raw_key, status)
            VALUES ('schema-v3-dataset', 'vector', 'raw/vector/v3.geojson', 'processing')
            RETURNING id
            """
        ).fetchone()
        assert row is not None
        return int(row[0])


def _insert_job(
    settings: Any,
    dataset_id: int,
    *,
    job_idempotency_key: str | None = None,
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs
                (dataset_id, job_type, queue, params_json, status, trace_id, idempotency_key)
            VALUES (%s, 'probe', 'light', %s::jsonb, 'pending', 'trace-v3', %s)
            RETURNING id
            """,
            (dataset_id, json.dumps({}), job_idempotency_key),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _fetch_job(settings: Any, job_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            SELECT status, progress, retry_count, started_at, finished_at, idempotency_key
            FROM gis_core.gis_jobs WHERE id = %s
            """,
            (job_id,),
        ).fetchone()
        assert row is not None
        return {
            "status": row[0],
            "progress": row[1],
            "retry_count": row[2],
            "started_at": row[3],
            "finished_at": row[4],
            "idempotency_key": row[5],
        }


def test_v3_schema_only_and_started_finished_lifecycle(
    unified_pg_settings: Any,
) -> None:
    dataset_id = _insert_dataset(unified_pg_settings)
    job_id = _insert_job(unified_pg_settings, dataset_id, job_idempotency_key="v3-lifecycle-test")
    with _connect(unified_pg_settings) as conn:
        # 旧 public 业务表已被 fixture 清理；V3 业务表仅存在于 gis_core。
        assert conn.execute("SELECT to_regclass('public.gis_jobs')").fetchone() == (None,)
        assert conn.execute("SELECT to_regclass('public.gis_datasets')").fetchone() == (None,)
        assert conn.execute("SELECT to_regclass('gis_core.gis_jobs')").fetchone() != (None,)
        assert conn.execute("SELECT to_regclass('gis_core.gis_datasets')").fetchone() != (None,)

    with PostgresRepository(unified_pg_settings) as repo:
        initial = repo.get_job(job_id)
        assert initial is not None
        assert initial.idempotency_key == "v3-lifecycle-test"
        assert initial.started_at is None and initial.finished_at is None

        claim = repo.claim_job(job_id, worker_id="worker-v3", max_retries=3, lease_ttl_seconds=30.0)
        assert claim.outcome.value == "claimed"
        started = repo.get_job(job_id)
        assert started is not None
        assert started.started_at is not None
        assert started.finished_at is None
        first_started_at = started.started_at

        assert (
            repo.complete_job_success(
                job_id,
                worker_id="worker-v3",
                attempt=1,
                dataset_update=DatasetUpdate(status="ready", meta_json={"schema": "gis_core"}),
            )
            is True
        )
        completed = repo.get_job(job_id)
        assert completed is not None
        assert completed.status == "succeeded" and completed.progress == 100
        assert completed.started_at == first_started_at
        assert completed.finished_at is not None
        row = _fetch_job(unified_pg_settings, job_id)
        assert row["status"] == "succeeded"
        assert row["started_at"] is not None and row["finished_at"] is not None

    # 第二次尝试：先非终态失败回 pending（finished_at 必须为空、started_at 保留首次值），
    # 再达到重试上限进入 failed 终态（finished_at 必须写入）。
    retry_dataset_id = _insert_dataset(unified_pg_settings)
    retry_job_id = _insert_job(unified_pg_settings, retry_dataset_id)
    with PostgresRepository(unified_pg_settings) as repo:
        first_claim = repo.claim_job(
            retry_job_id, worker_id="worker-v3", max_retries=2, lease_ttl_seconds=30.0
        )
        assert first_claim.outcome.value == "claimed"
        first_state = repo.get_job(retry_job_id)
        assert first_state is not None and first_state.started_at is not None
        first_started_at = first_state.started_at

        outcome = repo.fail_job(
            retry_job_id,
            worker_id="worker-v3",
            attempt=1,
            error_message="transient-v3",
            max_retries=2,
        )
        assert outcome.value == "retry"
        pending_row = _fetch_job(unified_pg_settings, retry_job_id)
        assert pending_row["status"] == "pending"
        assert pending_row["started_at"] == first_started_at
        assert pending_row["finished_at"] is None

        second_claim = repo.claim_job(
            retry_job_id, worker_id="worker-v3", max_retries=2, lease_ttl_seconds=30.0
        )
        assert second_claim.outcome.value == "claimed"
        assert second_claim.job is not None
        second_state = repo.get_job(retry_job_id)
        assert second_state is not None
        assert second_state.started_at == first_started_at
        assert second_state.finished_at is None

        exhausted = repo.fail_job(
            retry_job_id,
            worker_id="worker-v3",
            attempt=2,
            error_message="fatal-v3",
            max_retries=2,
        )
        assert exhausted.value == "exhausted"
        failed = repo.get_job(retry_job_id)
        assert failed is not None
        assert failed.status == "failed"
        assert failed.finished_at is not None
        assert failed.started_at == first_started_at
        failed_row = _fetch_job(unified_pg_settings, retry_job_id)
        assert failed_row["status"] == "failed" and failed_row["finished_at"] is not None


def test_claim_next_job_sets_started_at(unified_pg_settings: Any) -> None:
    dataset_id = _insert_dataset(unified_pg_settings)
    job_id = _insert_job(unified_pg_settings, dataset_id)
    with PostgresRepository(unified_pg_settings) as repo:
        claim = repo.claim_next_job(
            worker_id="pg-v3",
            queues=["light", "heavy"],
            max_retries=3,
            lease_ttl_seconds=30.0,
        )
        assert claim is not None
        assert claim.outcome.value == "claimed"
        assert claim.job is not None and claim.job.id == job_id
        assert claim.job.started_at is not None
        assert claim.job.finished_at is None
        row = _fetch_job(unified_pg_settings, job_id)
        assert row["status"] == "running"
        assert row["started_at"] is not None and row["finished_at"] is None
        # 显式失败两次后让此任务进入终态，保证测试库在 fixture 清理前状态可控。
        repo.fail_job(
            job_id,
            worker_id="pg-v3",
            attempt=1,
            error_message="cleanup-v3",
            max_retries=1,
        )
        assert _fetch_job(unified_pg_settings, job_id)["finished_at"] is not None
