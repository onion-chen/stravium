"""真实 PostgreSQL 18 + PostGIS 3.7 集成测试（设置 GIS_TEST_PG_DSN 后启用）。

覆盖 Repository 的原子抢占、SKIP LOCKED 并发、重试上限、租约续期、终态回写，
以及 ``ingest_vector`` 通过真实 ``ogr2ogr`` 写入 PostGIS 的完整管线。
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import psycopg
import pytest
from prometheus_client import CollectorRegistry
from support import (
    SAMPLE_GEOJSON_3857,
    SAMPLE_GEOJSON_4326,
    FakeStorage,
    create_shapefile_zip,
    write_geojson,
)

from gis_processor.db.repository import PostgresRepository, RepositoryError
from gis_processor.handlers.base import HandlerRegistry
from gis_processor.handlers.ingest_vector import IngestVectorHandler
from gis_processor.metrics import Metrics
from gis_processor.models import (
    ClaimOutcome,
    DatasetUpdate,
    FailureOutcome,
    JobMessage,
    LeaseRenewal,
)
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController


def _connect(settings: Any, *, autocommit: bool = True) -> psycopg.Connection[Any]:
    return psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=settings.db_name,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        autocommit=autocommit,
        connect_timeout=5,
    )


def _insert_dataset(
    settings: Any,
    *,
    data_type: str = "raster",
    raw_key: str = "raw/sample.tif",
    status: str = "processing",
    meta: dict[str, Any] | None = None,
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets (name, data_type, raw_key, status, meta_json)
            VALUES (%s, %s, %s, %s, %s::jsonb)
            RETURNING id
            """,
            ("test-dataset", data_type, raw_key, status, json.dumps(meta or {})),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _insert_job(
    settings: Any,
    dataset_id: int,
    *,
    job_type: str = "probe",
    queue: str = "light",
    status: str = "pending",
    retry_count: int = 0,
    trace_id: str | None = "trace-db",
) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_jobs
                (dataset_id, job_type, queue, status, retry_count, trace_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (dataset_id, job_type, queue, status, retry_count, trace_id),
        ).fetchone()
        assert row is not None
        return int(row[0])


def _fetch_job(settings: Any, job_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            SELECT id, dataset_id, job_type, queue, status, progress, worker_id,
                   lease_until, retry_count, error_message, trace_id
            FROM gis_core.gis_jobs WHERE id = %s
            """,
            (job_id,),
        ).fetchone()
        assert row is not None
        columns = [
            "id",
            "dataset_id",
            "job_type",
            "queue",
            "status",
            "progress",
            "worker_id",
            "lease_until",
            "retry_count",
            "error_message",
            "trace_id",
        ]
        return dict(zip(columns, row, strict=True))


def _fetch_dataset(settings: Any, dataset_id: int) -> dict[str, Any]:
    with _connect(settings) as conn:
        row = conn.execute(
            """
            SELECT id, data_type, raw_key, cog_key, table_name, srid, bbox,
                   meta_json, status
            FROM gis_core.gis_datasets WHERE id = %s
            """,
            (dataset_id,),
        ).fetchone()
        assert row is not None
        columns = [
            "id",
            "data_type",
            "raw_key",
            "cog_key",
            "table_name",
            "srid",
            "bbox",
            "meta_json",
            "status",
        ]
        return dict(zip(columns, row, strict=True))


def test_claim_job_atomic_lease_busy_reclaim_and_terminal(pg_settings: Any) -> None:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(pg_settings)
    job_id = _insert_job(pg_settings, dataset_id)
    with PostgresRepository(pg_settings) as repo:
        first = repo.claim_job(job_id, worker_id="worker-a", max_retries=3, lease_ttl_seconds=30.0)
        assert first.outcome == ClaimOutcome.CLAIMED
        assert first.job is not None and first.dataset is not None
        assert first.job.retry_count == 1
        assert first.job.worker_id == "worker-a"
        assert first.job.status == "running"
        row = _fetch_job(pg_settings, job_id)
        assert row["status"] == "running" and row["worker_id"] == "worker-a"
        assert row["retry_count"] == 1 and row["progress"] == 0
        assert row["lease_until"] is not None
        remaining = row["lease_until"].timestamp() - time.time()
        assert 20 < remaining <= 31

        # 租约未过期：其他 Worker 看到 BUSY，不重复执行。
        busy = repo.claim_job(job_id, worker_id="worker-b", max_retries=3, lease_ttl_seconds=30.0)
        assert busy.outcome == ClaimOutcome.BUSY
        assert busy.job_type == "probe"
        assert busy.retry_after_seconds > 0
        assert _fetch_job(pg_settings, job_id)["worker_id"] == "worker-a"
        assert _fetch_job(pg_settings, job_id)["retry_count"] == 1

        # 模拟租约过期：其他 Worker 可以接管并递增 retry_count。
        with _connect(pg_settings) as conn:
            conn.execute(
                "UPDATE gis_core.gis_jobs "
                "SET lease_until = now() - interval '5 seconds' WHERE id = %s",
                (job_id,),
            )
        reclaimed = repo.claim_job(
            job_id, worker_id="worker-b", max_retries=3, lease_ttl_seconds=30.0
        )
        assert reclaimed.outcome == ClaimOutcome.CLAIMED
        assert reclaimed.job is not None and reclaimed.job.retry_count == 2
        assert _fetch_job(pg_settings, job_id)["worker_id"] == "worker-b"

        assert repo.complete_job_success(
            job_id,
            worker_id="worker-b",
            attempt=2,
            dataset_update=DatasetUpdate(),
        )
        row = _fetch_job(pg_settings, job_id)
        assert row["status"] == "succeeded" and row["progress"] == 100
        assert row["lease_until"] is None
        terminal = repo.claim_job(
            job_id, worker_id="worker-c", max_retries=3, lease_ttl_seconds=30.0
        )
        assert terminal.outcome == ClaimOutcome.TERMINAL
        assert terminal.current_status == "succeeded"


def test_claim_job_returns_missing_and_handles_exhausted(pg_settings: Any) -> None:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(pg_settings)
    with PostgresRepository(pg_settings) as repo:
        assert (
            repo.claim_job(999999, worker_id="w", max_retries=3, lease_ttl_seconds=10.0)
        ).outcome == ClaimOutcome.MISSING

        # retry_count 已达上限且租约过期：不再执行，直接置 failed 并同步 dataset。
        job_id = _insert_job(pg_settings, dataset_id, status="running", retry_count=3)
        with _connect(pg_settings) as conn:
            conn.execute(
                """
                UPDATE gis_core.gis_jobs
                SET worker_id = 'dead-worker', lease_until = now() - interval '1 minute'
                WHERE id = %s
                """,
                (job_id,),
            )
        result = repo.claim_job(job_id, worker_id="worker-a", max_retries=3, lease_ttl_seconds=10.0)
        assert result.outcome == ClaimOutcome.EXHAUSTED
        assert result.job_type == "probe"
        row = _fetch_job(pg_settings, job_id)
        assert row["status"] == "failed" and row["retry_count"] == 3
        assert row["error_message"] == "retry limit exceeded"
        assert _fetch_dataset(pg_settings, dataset_id)["status"] == "failed"
        # 再次查看应为终态。
        again = repo.claim_job(job_id, worker_id="worker-b", max_retries=3, lease_ttl_seconds=10.0)
        assert again.outcome == ClaimOutcome.TERMINAL


def test_claim_next_job_skip_locked_concurrency(pg_settings: Any) -> None:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(pg_settings)
    job_ids = [_insert_job(pg_settings, dataset_id) for _ in range(12)]
    with PostgresRepository(pg_settings) as repo:

        def drain(worker: str) -> list[int]:
            claimed: list[int] = []
            while True:
                result = repo.claim_next_job(
                    worker_id=worker,
                    queues=["light"],
                    max_retries=3,
                    lease_ttl_seconds=30.0,
                )
                if result is None:
                    return claimed
                assert result.outcome == ClaimOutcome.CLAIMED and result.job is not None
                claimed.append(result.job.id)

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(drain, [f"worker-{i}" for i in range(6)]))
        claimed_ids = [job_id for chunk in results for job_id in chunk]
        assert sorted(claimed_ids) == sorted(job_ids)
        assert len(set(claimed_ids)) == len(job_ids)
        with _connect(pg_settings) as conn:
            rows = conn.execute(
                "SELECT status, retry_count FROM gis_core.gis_jobs WHERE id = ANY(%s)",
                (job_ids,),
            ).fetchall()
        assert all(row == ("running", 1) for row in rows)
        # 没有更多可抢占任务
        assert (
            repo.claim_next_job(
                worker_id="another", queues=["light"], max_retries=3, lease_ttl_seconds=30.0
            )
            is None
        )


def test_fail_job_retry_exhaustion_and_error_truncation(pg_settings: Any) -> None:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(pg_settings)
    job_id = _insert_job(pg_settings, dataset_id)
    with PostgresRepository(pg_settings) as repo:
        assert (
            repo.fail_job(
                999999,
                worker_id="w",
                attempt=1,
                error_message="x",
                max_retries=3,
            )
            == FailureOutcome.LOST
        )
        claimed = repo.claim_job(
            job_id, worker_id="worker-a", max_retries=3, lease_ttl_seconds=30.0
        )
        assert claimed.outcome == ClaimOutcome.CLAIMED
        retry = repo.fail_job(
            job_id,
            worker_id="worker-a",
            attempt=1,
            error_message="first failure: " + "x" * 500,
            max_retries=3,
            max_error_length=40,
        )
        assert retry == FailureOutcome.RETRY
        row = _fetch_job(pg_settings, job_id)
        assert row["status"] == "pending"
        assert row["worker_id"] is None and row["lease_until"] is None
        assert row["progress"] == 0 and row["retry_count"] == 1
        assert row["error_message"] is not None
        assert len(row["error_message"]) == 40
        assert row["error_message"].startswith("first failure")
        assert _fetch_dataset(pg_settings, dataset_id)["status"] == "processing"

        # 错误的 worker / attempt 不能回写
        assert (
            repo.fail_job(
                job_id,
                worker_id="other",
                attempt=2,
                error_message="bad",
                max_retries=3,
            )
            == FailureOutcome.LOST
        )

        claimed2 = repo.claim_job(
            job_id, worker_id="worker-b", max_retries=3, lease_ttl_seconds=30.0
        )
        assert claimed2.outcome == ClaimOutcome.CLAIMED
        assert claimed2.job is not None and claimed2.job.retry_count == 2
        final = repo.fail_job(
            job_id,
            worker_id="worker-b",
            attempt=2,
            error_message="second failure",
            max_retries=2,
        )
        assert final == FailureOutcome.EXHAUSTED
        row = _fetch_job(pg_settings, job_id)
        assert row["status"] == "failed"
        assert row["error_message"] == "second failure"
        assert row["lease_until"] is None
        assert _fetch_dataset(pg_settings, dataset_id)["status"] == "failed"
        # 已失败终态不可被 fail_job 再次改写
        assert (
            repo.fail_job(
                job_id,
                worker_id="worker-b",
                attempt=2,
                error_message="again",
                max_retries=2,
            )
            == FailureOutcome.LOST
        )


def test_renew_lease_progress_ownership_and_cancel(pg_settings: Any) -> None:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(pg_settings)
    job_id = _insert_job(pg_settings, dataset_id)
    with PostgresRepository(pg_settings) as repo:
        claim = repo.claim_job(job_id, worker_id="worker-a", max_retries=3, lease_ttl_seconds=20.0)
        assert claim.outcome == ClaimOutcome.CLAIMED
        initial = _fetch_job(pg_settings, job_id)["lease_until"]
        time.sleep(0.05)
        assert (
            repo.renew_lease(
                job_id,
                worker_id="worker-a",
                attempt=1,
                lease_ttl_seconds=60.0,
                progress=40,
            )
            == LeaseRenewal.RENEWED
        )
        row = _fetch_job(pg_settings, job_id)
        assert row["progress"] == 40
        assert row["lease_until"] > initial
        # progress 在单次尝试内只增不减
        assert (
            repo.renew_lease(
                job_id,
                worker_id="worker-a",
                attempt=1,
                lease_ttl_seconds=60.0,
                progress=10,
            )
            == LeaseRenewal.RENEWED
        )
        assert _fetch_job(pg_settings, job_id)["progress"] == 40
        assert repo.update_progress(job_id, worker_id="worker-a", attempt=1, progress=70)
        # GREATEST 保证进度只增不减：较低值不会回退，但所有权匹配仍返回 True。
        assert repo.update_progress(job_id, worker_id="worker-a", attempt=1, progress=10)
        assert _fetch_job(pg_settings, job_id)["progress"] == 70
        # 非所有者不能续租或改进度
        assert (
            repo.renew_lease(job_id, worker_id="other", attempt=1, lease_ttl_seconds=60.0)
            == LeaseRenewal.LOST
        )
        assert (
            repo.renew_lease(job_id, worker_id="worker-a", attempt=9, lease_ttl_seconds=60.0)
            == LeaseRenewal.LOST
        )
        assert not repo.update_progress(job_id, worker_id="other", attempt=1, progress=99)

        # 外部取消：续租返回 CANCELED，进度不再可写。
        with _connect(pg_settings) as conn:
            conn.execute(
                "UPDATE gis_core.gis_jobs SET status = 'canceled' WHERE id = %s", (job_id,)
            )
        assert (
            repo.renew_lease(job_id, worker_id="worker-a", attempt=1, lease_ttl_seconds=60.0)
            == LeaseRenewal.CANCELED
        )
        assert not repo.update_progress(job_id, worker_id="worker-a", attempt=1, progress=100)
        # 取消后幂等跳过
        assert (
            repo.claim_job(
                job_id, worker_id="worker-b", max_retries=3, lease_ttl_seconds=10.0
            ).outcome
            == ClaimOutcome.TERMINAL
        )


def test_release_for_shutdown_restores_retry_and_reclaim(pg_settings: Any) -> None:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(pg_settings)
    job_id = _insert_job(pg_settings, dataset_id)
    with PostgresRepository(pg_settings) as repo:
        claim = repo.claim_job(job_id, worker_id="worker-a", max_retries=3, lease_ttl_seconds=30.0)
        assert claim.outcome == ClaimOutcome.CLAIMED
        assert not repo.release_for_shutdown(job_id, worker_id="other", attempt=1)
        assert repo.release_for_shutdown(job_id, worker_id="worker-a", attempt=1)
        row = _fetch_job(pg_settings, job_id)
        assert row["status"] == "pending"
        assert row["worker_id"] is None and row["lease_until"] is None
        assert row["progress"] == 0 and row["retry_count"] == 0
        assert row["error_message"] is None
        # 重新抢占仍可成功，且不会因停机消耗重试额度。
        again = repo.claim_job(job_id, worker_id="worker-b", max_retries=3, lease_ttl_seconds=30.0)
        assert again.outcome == ClaimOutcome.CLAIMED
        assert again.job is not None and again.job.retry_count == 1


def test_complete_job_success_atomically_updates_job_and_dataset(pg_settings: Any) -> None:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(pg_settings, meta={"existing": "keep", "nested": 1})
    job_id = _insert_job(pg_settings, dataset_id)
    with PostgresRepository(pg_settings) as repo:
        claim = repo.claim_job(job_id, worker_id="worker-a", max_retries=3, lease_ttl_seconds=30.0)
        assert claim.outcome == ClaimOutcome.CLAIMED
        update = DatasetUpdate(
            status="ready",
            table_name=f"gis_data.layer_{dataset_id}",
            cog_key=None,
            srid=4326,
            bbox=(116.0, 39.0, 117.0, 40.0),
            meta_json={"featureCount": 2, "fields": [{"name": "n"}], "nested": 2},
        )
        assert not repo.complete_job_success(
            job_id, worker_id="other", attempt=1, dataset_update=update
        )
        assert repo.complete_job_success(
            job_id, worker_id="worker-a", attempt=1, dataset_update=update
        )
        job = _fetch_job(pg_settings, job_id)
        assert job["status"] == "succeeded" and job["progress"] == 100
        assert job["error_message"] is None and job["lease_until"] is None
        dataset = _fetch_dataset(pg_settings, dataset_id)
        assert dataset["status"] == "ready"
        assert dataset["table_name"] == f"gis_data.layer_{dataset_id}"
        assert dataset["srid"] == 4326
        assert list(dataset["bbox"]) == pytest.approx([116.0, 39.0, 117.0, 40.0])
        assert dataset["meta_json"]["existing"] == "keep"
        assert dataset["meta_json"]["nested"] == 2  # 浅合并覆盖同名键
        assert dataset["meta_json"]["featureCount"] == 2
        assert dataset["cog_key"] is None

        # COG 任务：写入 cog/{dataset_id}.tif，且拒绝不符合契约的 key。
        dataset2 = _insert_dataset(pg_settings, data_type="raster")
        job2 = _insert_job(pg_settings, dataset2, job_type="build_cog", queue="heavy")
        assert (
            repo.claim_job(
                job2, worker_id="worker-a", max_retries=3, lease_ttl_seconds=30.0
            ).outcome
            == ClaimOutcome.CLAIMED
        )
        assert repo.complete_job_success(
            job2,
            worker_id="worker-a",
            attempt=1,
            dataset_update=DatasetUpdate(status="ready", cog_key=f"cog/{dataset2}.tif", srid=4326),
        )
        assert _fetch_dataset(pg_settings, dataset2)["cog_key"] == f"cog/{dataset2}.tif"

        job3 = _insert_job(pg_settings, dataset2, job_type="build_cog", queue="heavy")
        assert (
            repo.claim_job(
                job3, worker_id="worker-a", max_retries=3, lease_ttl_seconds=30.0
            ).outcome
            == ClaimOutcome.CLAIMED
        )
        with pytest.raises(ValueError, match=r"cog/2\.tif"):
            repo.complete_job_success(
                job3,
                worker_id="worker-a",
                attempt=1,
                dataset_update=DatasetUpdate(status="ready", cog_key="cog/999.tif"),
            )
        # 校验失败时事务回滚：任务仍保持 running，数据集未被修改。
        assert _fetch_job(pg_settings, job3)["status"] == "running"
        assert _fetch_dataset(pg_settings, dataset2)["cog_key"] == f"cog/{dataset2}.tif"


def test_complete_job_success_missing_dataset_rolls_back(pg_settings: Any) -> None:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(pg_settings)
    job_id = _insert_job(pg_settings, dataset_id)
    with PostgresRepository(pg_settings) as repo:
        assert (
            repo.claim_job(
                job_id, worker_id="worker-a", max_retries=3, lease_ttl_seconds=30.0
            ).outcome
            == ClaimOutcome.CLAIMED
        )
        with _connect(pg_settings) as conn:
            conn.execute("DELETE FROM gis_core.gis_datasets WHERE id = %s", (dataset_id,))
        with pytest.raises(RepositoryError):
            repo.complete_job_success(
                job_id,
                worker_id="worker-a",
                attempt=1,
                dataset_update=DatasetUpdate(status="ready"),
            )
        assert _fetch_job(pg_settings, job_id)["status"] == "running"


def test_fail_exhausted_jobs_only_touches_expired_or_pending(pg_settings: Any) -> None:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(pg_settings)
    expired = _insert_job(pg_settings, dataset_id, status="running", retry_count=3)
    pending_exhausted = _insert_job(pg_settings, dataset_id, status="pending", retry_count=3)
    active = _insert_job(pg_settings, dataset_id, status="running", retry_count=3)
    still_retryable = _insert_job(pg_settings, dataset_id, status="running", retry_count=1)
    other_queue = _insert_job(
        pg_settings, dataset_id, status="running", retry_count=3, queue="heavy"
    )
    with _connect(pg_settings) as conn:
        conn.execute(
            """
            UPDATE gis_core.gis_jobs
            SET worker_id = 'dead', lease_until = now() - interval '1 minute'
            WHERE id = ANY(%s)
            """,
            ([expired, still_retryable, other_queue],),
        )
        conn.execute(
            "UPDATE gis_core.gis_jobs SET worker_id = 'alive', "
            "lease_until = now() + interval '10 minutes' WHERE id = %s",
            (active,),
        )
    with PostgresRepository(pg_settings) as repo:
        count = repo.fail_exhausted_jobs(queues=["light"], max_retries=3)
        assert count == 2
        assert _fetch_job(pg_settings, expired)["status"] == "failed"
        assert _fetch_job(pg_settings, pending_exhausted)["status"] == "failed"
        assert _fetch_job(pg_settings, expired)["error_message"] == "retry limit exceeded"
        assert _fetch_job(pg_settings, active)["status"] == "running"
        assert _fetch_job(pg_settings, still_retryable)["status"] == "running"
        assert _fetch_job(pg_settings, other_queue)["status"] == "running"
        assert _fetch_dataset(pg_settings, dataset_id)["status"] == "failed"
        # 幂等：再次调用不会重复计数。
        assert repo.fail_exhausted_jobs(queues=["light"], max_retries=3) == 0
        # heavy 队列中的僵死任务由 heavy 池回收。
        assert repo.fail_exhausted_jobs(queues=["heavy"], max_retries=3) == 1
        assert _fetch_job(pg_settings, other_queue)["status"] == "failed"


def test_get_vector_table_metadata_and_table_name_whitelist(pg_settings: Any) -> None:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(pg_settings, data_type="vector")
    table = f"gis_data.layer_{dataset_id}"
    with _connect(pg_settings) as conn:
        conn.execute(
            f"""
            CREATE TABLE {table} (
                ogc_fid serial PRIMARY KEY,
                geom geometry(Point, 4326) NOT NULL,
                name text,
                pop integer
            )
            """
        )
        conn.execute(
            f"""
            INSERT INTO {table} (geom, name, pop) VALUES
                (ST_SetSRID(ST_MakePoint(116.0, 39.0), 4326), 'A', 1),
                (ST_SetSRID(ST_MakePoint(117.0, 40.0), 4326), 'B', 2)
            """
        )
    with PostgresRepository(pg_settings) as repo:
        meta = repo.get_vector_table_metadata(table)
        assert meta.feature_count == 2
        assert list(meta.bbox or ()) == pytest.approx([116.0, 39.0, 117.0, 40.0])
        names = [field["name"] for field in meta.fields]
        assert names == ["ogc_fid", "geom", "name", "pop"]
        assert "ogc_fid" in names and "geom" in names
        for bad in (
            "gis_core.gis_jobs",
            "gis_data.layer_1; DROP TABLE gis_core.gis_jobs",
            "gis_data.layer_0",
            "layer_1",
            'gis_data."layer_1"',
        ):
            with pytest.raises(ValueError, match="非法空间表名"):
                repo.get_vector_table_metadata(bad)
        with pytest.raises(RepositoryError, match="不存在"):
            repo.get_vector_table_metadata("gis_data.layer_99999")


def _run_ingest_job(
    pg_settings: Any,
    gdal_bin_dir: Path,
    tmp_path: Path,
    *,
    raw_key: str,
    source_path: Path,
) -> tuple[int, JobOutcome]:
    from gis_processor.db.repository import PostgresRepository

    dataset_id = _insert_dataset(
        pg_settings, data_type="vector", raw_key=raw_key, status="processing"
    )
    job_id = _insert_job(pg_settings, dataset_id, job_type="ingest_vector", queue="heavy")
    storage = FakeStorage({raw_key: source_path})
    shutdown = ShutdownController(pg_settings.graceful_shutdown_seconds)
    with PostgresRepository(pg_settings) as repo:
        registry = HandlerRegistry()
        registry.register(IngestVectorHandler())
        processor = JobProcessor(
            settings=pg_settings,
            repository=repo,
            storage=storage,
            registry=registry,
            metrics=Metrics(registry=CollectorRegistry()),
            shutdown=shutdown,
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
    return dataset_id, outcome


def test_ingest_vector_geojson_3857_to_postgis_end_to_end(
    pg_settings: Any, gdal_bin_dir: Path, tmp_path: Path
) -> None:
    source = write_geojson(tmp_path / "cities3857.geojson", SAMPLE_GEOJSON_3857)
    dataset_id, outcome = _run_ingest_job(
        pg_settings,
        gdal_bin_dir,
        tmp_path,
        raw_key="raw/cities3857.geojson",
        source_path=source,
    )

    assert outcome == JobOutcome.SUCCEEDED
    dataset = _fetch_dataset(pg_settings, dataset_id)
    table = f"gis_data.layer_{dataset_id}"
    assert dataset["status"] == "ready"
    assert dataset["table_name"] == table
    assert dataset["srid"] == 4326
    assert list(dataset["bbox"]) == pytest.approx([100.0, 30.0, 105.0, 35.0], abs=1e-3)
    meta = dataset["meta_json"]
    assert meta["featureCount"] == 2
    assert [field["name"] for field in meta["fields"]] == ["name", "pop"]
    assert meta["geometryType"] == "Point"
    assert meta["driver"] == "GeoJSON"
    job = _fetch_job(pg_settings, _latest_job_id(pg_settings, dataset_id))
    assert job["status"] == "succeeded" and job["progress"] == 100
    assert not (pg_settings.work_dir / f"job_{job['id']}").exists()

    with _connect(pg_settings) as conn:
        geometry_rows = conn.execute(
            f"SELECT name, pop, ST_SRID(geom), ST_AsText(geom) FROM {table} ORDER BY ogc_fid"
        ).fetchall()
        assert len(geometry_rows) == 2
        assert all(row[2] == 4326 for row in geometry_rows)
        assert set(row[0] for row in geometry_rows) == {"Alpha", "Beta"}
        # 输入的 EPSG:3857 坐标已转换为 WGS84 经纬度。
        import re

        match = re.match(r"POINT\(([-0-9.]+) ([-0-9.]+)\)", geometry_rows[0][3])
        assert match is not None
        assert float(match.group(1)) == pytest.approx(100.0, abs=1e-3)
        assert float(match.group(2)) == pytest.approx(30.0, abs=1e-3)
        index_names = [
            row[0]
            for row in conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = 'gis_data' AND tablename = %s",
                (f"layer_{dataset_id}",),
            ).fetchall()
        ]
        assert any("geom" in name.lower() for name in index_names)
        index_defs = [
            row[0]
            for row in conn.execute(
                "SELECT indexdef FROM pg_indexes WHERE schemaname = 'gis_data' AND tablename = %s",
                (f"layer_{dataset_id}",),
            ).fetchall()
        ]
        assert any("USING gist" in definition for definition in index_defs)


def test_ingest_vector_zip_shapefile_end_to_end(
    pg_settings: Any, gdal_bin_dir: Path, tmp_path: Path
) -> None:
    geojson = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)
    archive = create_shapefile_zip(gdal_bin_dir, geojson, tmp_path / "cities.zip")
    dataset_id, outcome = _run_ingest_job(
        pg_settings,
        gdal_bin_dir,
        tmp_path,
        raw_key="raw/cities.zip",
        source_path=archive,
    )

    assert outcome == JobOutcome.SUCCEEDED
    dataset = _fetch_dataset(pg_settings, dataset_id)
    assert dataset["status"] == "ready"
    assert dataset["table_name"] == f"gis_data.layer_{dataset_id}"
    assert dataset["srid"] == 4326
    assert list(dataset["bbox"]) == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=1e-6)
    assert dataset["meta_json"]["featureCount"] == 2
    assert {f["name"] for f in dataset["meta_json"]["fields"]} == {"name", "pop"}
    assert dataset["meta_json"]["driver"] == "ESRI Shapefile"
    with _connect(pg_settings) as conn:
        row = conn.execute(
            f"SELECT count(*), min(ST_SRID(geom)), max(ST_SRID(geom)) "
            f"FROM gis_data.layer_{dataset_id}"
        ).fetchone()
        assert row == (2, 4326, 4326)


def test_ingest_vector_zip_shapefile_mixed_polygon_and_multipolygon(
    pg_settings: Any, gdal_bin_dir: Path, tmp_path: Path
) -> None:
    mixed_geojson = {
        "type": "FeatureCollection",
        "name": "parcels",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "Single"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [116.0, 39.0],
                            [116.1, 39.0],
                            [116.1, 39.1],
                            [116.0, 39.1],
                            [116.0, 39.0],
                        ]
                    ],
                },
            },
            {
                "type": "Feature",
                "properties": {"name": "Multi"},
                "geometry": {
                    "type": "MultiPolygon",
                    "coordinates": [
                        [
                            [
                                [116.2, 39.0],
                                [116.3, 39.0],
                                [116.3, 39.1],
                                [116.2, 39.1],
                                [116.2, 39.0],
                            ]
                        ],
                        [
                            [
                                [116.4, 39.0],
                                [116.5, 39.0],
                                [116.5, 39.1],
                                [116.4, 39.1],
                                [116.4, 39.0],
                            ]
                        ],
                    ],
                },
            },
        ],
    }
    geojson = write_geojson(tmp_path / "parcels.geojson", mixed_geojson)
    archive = create_shapefile_zip(gdal_bin_dir, geojson, tmp_path / "parcels.zip")
    dataset_id, outcome = _run_ingest_job(
        pg_settings,
        gdal_bin_dir,
        tmp_path,
        raw_key="raw/parcels.zip",
        source_path=archive,
    )

    assert outcome == JobOutcome.SUCCEEDED
    dataset = _fetch_dataset(pg_settings, dataset_id)
    assert dataset["status"] == "ready"
    assert dataset["table_name"] == f"gis_data.layer_{dataset_id}"
    assert dataset["srid"] == 4326
    assert dataset["meta_json"]["featureCount"] == 2
    with _connect(pg_settings) as conn:
        row = conn.execute(
            f"SELECT count(*), min(ST_SRID(geom)), max(ST_SRID(geom)) "
            f"FROM gis_data.layer_{dataset_id}"
        ).fetchone()
        assert row == (2, 4326, 4326)


def _latest_job_id(settings: Any, dataset_id: int) -> int:
    with _connect(settings) as conn:
        row = conn.execute(
            "SELECT id FROM gis_core.gis_jobs WHERE dataset_id = %s ORDER BY id DESC LIMIT 1",
            (dataset_id,),
        ).fetchone()
        assert row is not None
        return int(row[0])


def test_legacy_layout_reads_and_skips_missing_center_columns(pg_settings: Any) -> None:
    dataset_id = _insert_dataset(pg_settings, data_type="raster", raw_key="raw/legacy.tif")
    with PostgresRepository(pg_settings) as repo:
        before = repo.get_dataset(dataset_id)
        assert before is not None
        assert before.category == "raster" and before.data_type == "raster"
        assert before.center_lng is None and before.center_lat is None and before.center_alt is None
        # 旧契约表没有 center_* 列：写入时跳过这些列，但其余字段仍成功回写。
        updated = repo.update_dataset(
            dataset_id,
            DatasetUpdate(
                status="ready",
                artifact_key=f"cog/{dataset_id}.tif",
                srid=4326,
                bbox=(116.0, 39.0, 117.0, 40.0),
                center_lng=116.5,
                center_lat=39.5,
                center_alt=100.0,
                meta_json={"center": {"lng": 116.5, "lat": 39.5, "alt": 100.0}},
            ),
        )
        assert updated is True
        after = repo.get_dataset(dataset_id)
        assert after is not None
        assert after.status == "ready"
        assert after.cog_key == f"cog/{dataset_id}.tif"
        assert after.srid == 4326
        assert after.meta_json["center"]["alt"] == 100.0
