"""任务生命周期单元测试：幂等抢占、重试上限、租约心跳、取消与优雅停机。

这些测试使用与 ``PostgresRepository`` 语义一致的内存替身，不依赖外部服务；
真实 PostgreSQL SQL 语义由 ``tests/test_repository_integration.py`` 覆盖。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from structlog.contextvars import get_contextvars
from support import (
    FakeStorage,
    InMemoryRepository,
    RecordingHandler,
    build_registry,
    make_settings,
)

from gis_processor.handlers.base import (
    HandlerRegistry,
    JobContext,
)
from gis_processor.metrics import Metrics
from gis_processor.models import (
    ClaimOutcome,
    DatasetUpdate,
    JobMessage,
)
from gis_processor.queue.pg_poller import PostgresPoller
from gis_processor.queue.rabbitmq import (
    DLQ_NAME,
    RabbitMQConsumer,
    extract_trace_header,
    main_queue_arguments,
    main_queue_name,
    parse_message_body,
)
from gis_processor.worker import (
    JobOutcome,
    JobProcessor,
    ShutdownController,
)


def _processor(
    settings: Any,
    repo: InMemoryRepository,
    registry: HandlerRegistry,
    *,
    storage: FakeStorage | None = None,
    shutdown: ShutdownController | None = None,
    metrics: Metrics | None = None,
) -> JobProcessor:
    return JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage or FakeStorage(),
        registry=registry,
        metrics=metrics or Metrics(registry=CollectorRegistry()),
        shutdown=shutdown or ShutdownController(settings.graceful_shutdown_seconds),
    )


def _message(
    job_id: int = 1,
    dataset_id: int = 1,
    job_type: str = "probe",
    trace_id: str | None = "trace-body",
) -> JobMessage:
    return JobMessage(
        job_id=job_id,
        dataset_id=dataset_id,
        job_type=job_type,
        trace_id=trace_id,
    )


def test_success_is_idempotent_and_terminal_messages_are_skipped(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    handler = RecordingHandler("probe", result=DatasetUpdate(status="ready", srid=4326))
    processor = _processor(settings, repo, build_registry(handler))

    first = processor.handle_message(_message(trace_id="trace-1"), queue="light")
    second = processor.handle_message(_message(trace_id="trace-1"), queue="light")

    assert first == JobOutcome.SUCCEEDED
    assert second == JobOutcome.SKIPPED
    assert handler.calls == [1]  # 重复投递不会重复执行
    job = repo.job_state(1)
    assert job.status == "succeeded"
    assert job.progress == 100
    assert job.retry_count == 1
    assert job.worker_id == settings.worker_id
    assert job.lease_until is None
    assert repo.dataset_state(1).status == "ready"
    assert repo.dataset_state(1).srid == 4326

    # 已取消的任务同样幂等跳过并 ACK。
    repo.add_dataset(2, data_type="raster", raw_key="raw/2.tif")
    repo.add_job(2, dataset_id=2, job_type="probe", status="canceled")
    assert processor.handle_message(_message(2, 2), queue="light") == JobOutcome.SKIPPED
    assert handler.calls == [1]


def test_missing_job_is_skipped(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    processor = _processor(settings, repo, HandlerRegistry())
    assert processor.handle_message(_message(999, 1), queue="light") == JobOutcome.SKIPPED


def test_retry_exhaustion_marks_job_and_dataset_failed_with_truncated_error(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path, max_retries=3, error_message_max_length=40)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    handler = RecordingHandler("probe", error=RuntimeError("boom-" + "x" * 200))
    processor = _processor(settings, repo, build_registry(handler))

    outcomes = [processor.handle_message(_message(), queue="light") for _ in range(3)]

    assert outcomes == [JobOutcome.RETRY, JobOutcome.RETRY, JobOutcome.FAILED]
    assert handler.calls == [1, 1, 1]
    job = repo.job_state(1)
    assert job.status == "failed"
    assert job.retry_count == 3
    assert job.lease_until is None
    assert job.error_message is not None
    assert job.error_message.startswith("RuntimeError: boom-")
    assert len(job.error_message) <= 40
    assert repo.dataset_state(1).status == "failed"

    # 已达上限的任务再次投递：直接跳过，不再执行。
    assert processor.handle_message(_message(), queue="light") == JobOutcome.SKIPPED
    assert handler.calls == [1, 1, 1]


def test_busy_job_is_deferred_then_claimed_after_lease_expiry(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, max_retries=3)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    # 另一 Worker 先抢占并持有租约。
    held = repo.claim_job(1, worker_id="other-worker", max_retries=3, lease_ttl_seconds=30.0)
    assert held.outcome == ClaimOutcome.CLAIMED

    handler = RecordingHandler("probe")
    processor = _processor(settings, repo, build_registry(handler))
    busy = processor.handle_message(_message(), queue="light")
    assert busy == JobOutcome.RETRY
    assert handler.calls == []
    assert repo.job_state(1).status == "running"
    assert repo.job_state(1).worker_id == "other-worker"

    # 租约过期后，本 Worker 可接管；重试计数 +1 后成功。
    repo.expire_lease(1)
    recovered = processor.handle_message(_message(), queue="light")
    assert recovered == JobOutcome.SUCCEEDED
    assert handler.calls == [1]
    job = repo.job_state(1)
    assert job.status == "succeeded"
    assert job.retry_count == 2
    assert job.worker_id == settings.worker_id


def test_claim_that_exhausts_retries_returns_failed_and_increments_metric(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path, max_retries=2)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe", status="running", retry_count=2)
    repo.expire_lease(1)
    registry = CollectorRegistry()
    metrics = Metrics(registry=registry)
    processor = _processor(settings, repo, HandlerRegistry(), metrics=metrics)

    outcome = processor.handle_message(_message(), queue="light")

    assert outcome == JobOutcome.FAILED
    assert repo.job_state(1).status == "failed"
    assert repo.dataset_state(1).status == "failed"
    assert (
        registry.get_sample_value("gis_jobs_total", {"job_type": "probe", "status": "failed"})
        == 1.0
    )


def test_heartbeat_renews_lease_while_long_task_runs(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        lease_ttl_seconds=0.3,
        heartbeat_interval_seconds=0.05,
        graceful_shutdown_seconds=1.0,
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    release = threading.Event()
    handler = RecordingHandler(
        "probe", release_event=release, honor_cancel=True, progress_steps=(10, 40, 70)
    )
    processor = _processor(
        settings,
        repo,
        build_registry(handler),
        shutdown=ShutdownController(1.0),
    )
    result: dict[str, JobOutcome] = {}

    def run() -> None:
        result["outcome"] = processor.handle_message(_message(), queue="light")

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    assert handler.started.wait(timeout=2.0)
    initial_lease = repo.jobs[1].lease_until
    assert initial_lease is not None
    time.sleep(0.22)  # 跨过多个心跳周期，但不结束任务
    assert worker.is_alive()
    assert repo.jobs[1].status == "running"
    assert repo.jobs[1].worker_id == settings.worker_id
    assert repo.jobs[1].lease_until is not None
    assert repo.jobs[1].lease_until > initial_lease + 0.1
    assert repo.jobs[1].progress == 70

    release.set()
    worker.join(timeout=3.0)
    assert not worker.is_alive()
    assert result["outcome"] == JobOutcome.SUCCEEDED
    assert repo.job_state(1).progress == 100


def test_external_cancel_aborts_task_without_marking_failed(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        lease_ttl_seconds=0.6,
        heartbeat_interval_seconds=0.05,
        graceful_shutdown_seconds=1.0,
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    handler = RecordingHandler("probe", release_event=threading.Event(), honor_cancel=True)
    registry = CollectorRegistry()
    metrics = Metrics(registry=registry)
    processor = _processor(
        settings,
        repo,
        build_registry(handler),
        shutdown=ShutdownController(1.0),
        metrics=metrics,
    )
    result: dict[str, JobOutcome] = {}

    worker = threading.Thread(
        target=lambda: result.update(outcome=processor.handle_message(_message(), queue="light")),
        daemon=True,
    )
    worker.start()
    assert handler.started.wait(timeout=2.0)
    repo.set_job_status(1, "canceled")
    worker.join(timeout=3.0)

    assert not worker.is_alive()
    assert result["outcome"] == JobOutcome.CANCELED
    assert repo.job_state(1).status == "canceled"
    assert repo.dataset_state(1).status == "processing"  # 外部取消不改数据集状态
    assert (
        registry.get_sample_value("gis_jobs_total", {"job_type": "probe", "status": "canceled"})
        == 1.0
    )
    assert registry.get_sample_value("gis_jobs_in_progress", {"queue": "light"}) == 0.0


def test_lease_lost_aborts_without_overwriting_state(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        lease_ttl_seconds=0.6,
        heartbeat_interval_seconds=0.05,
        graceful_shutdown_seconds=1.0,
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    handler = RecordingHandler("probe", release_event=threading.Event(), honor_cancel=True)
    processor = _processor(
        settings,
        repo,
        build_registry(handler),
        shutdown=ShutdownController(1.0),
    )
    result: dict[str, JobOutcome] = {}
    worker = threading.Thread(
        target=lambda: result.update(outcome=processor.handle_message(_message(), queue="light")),
        daemon=True,
    )
    worker.start()
    assert handler.started.wait(timeout=2.0)
    # 模拟任务被其他 Worker 接管（worker_id / attempt 不再匹配）。
    repo.jobs[1].worker_id = "other-worker"
    repo.jobs[1].retry_count = 2
    repo.jobs[1].lease_until = time.time() + 30.0
    worker.join(timeout=3.0)

    assert not worker.is_alive()
    assert result["outcome"] == JobOutcome.LOST
    job = repo.job_state(1)
    assert job.status == "running"
    assert job.worker_id == "other-worker"
    assert job.retry_count == 2
    assert repo.dataset_state(1).status == "processing"


def test_shutdown_grace_expiry_cancels_task_releases_lease_and_restores_retry(
    tmp_path: Path,
) -> None:
    settings = make_settings(
        tmp_path,
        lease_ttl_seconds=1.0,
        heartbeat_interval_seconds=0.05,
        graceful_shutdown_seconds=0.15,
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    handler = RecordingHandler("probe", release_event=threading.Event(), honor_cancel=True)
    registry = CollectorRegistry()
    metrics = Metrics(registry=registry)
    shutdown = ShutdownController(settings.graceful_shutdown_seconds)
    processor = _processor(
        settings, repo, build_registry(handler), metrics=metrics, shutdown=shutdown
    )
    result: dict[str, JobOutcome] = {}
    worker = threading.Thread(
        target=lambda: result.update(outcome=processor.handle_message(_message(), queue="light")),
        daemon=True,
    )
    worker.start()
    assert handler.started.wait(timeout=2.0)
    job_dir = handler.job_dirs[0]
    assert job_dir.is_dir()
    assert handler.observed_subdirs == [(True, True, True)]
    assert repo.job_state(1).retry_count == 1

    shutdown.request()
    time.sleep(0.05)
    assert worker.is_alive()  # 仍处于宽限期，允许在途任务正常收尾
    worker.join(timeout=3.0)

    assert not worker.is_alive()
    assert result["outcome"] == JobOutcome.RELEASED
    job = repo.job_state(1)
    assert job.status == "pending"
    assert job.worker_id is None
    assert job.lease_until is None
    assert job.progress == 0
    assert job.error_message is None
    assert job.retry_count == 0  # 本次尝试计数已回退，不消耗业务重试额度
    assert repo.dataset_state(1).status == "processing"
    assert not job_dir.exists()  # finally 中彻底清理任务目录
    assert registry.get_sample_value("gis_jobs_in_progress", {"queue": "light"}) == 0.0
    assert (
        registry.get_sample_value("gis_jobs_total", {"job_type": "probe", "status": "failed"})
        is None
    )


def test_shutdown_waits_for_inflight_task_completion_within_grace(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path,
        lease_ttl_seconds=1.0,
        heartbeat_interval_seconds=0.05,
        graceful_shutdown_seconds=1.5,
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    release = threading.Event()
    handler = RecordingHandler("probe", release_event=release, honor_cancel=True)
    shutdown = ShutdownController(settings.graceful_shutdown_seconds)
    processor = _processor(settings, repo, build_registry(handler), shutdown=shutdown)
    result: dict[str, JobOutcome] = {}
    worker = threading.Thread(
        target=lambda: result.update(outcome=processor.handle_message(_message(), queue="light")),
        daemon=True,
    )
    worker.start()
    assert handler.started.wait(timeout=2.0)
    shutdown.request()
    time.sleep(0.1)
    assert worker.is_alive()
    assert repo.job_state(1).status == "running"
    release.set()
    worker.join(timeout=3.0)

    assert result["outcome"] == JobOutcome.SUCCEEDED
    assert repo.job_state(1).status == "succeeded"
    assert repo.dataset_state(1).status == "ready"
    assert not handler.job_dirs[0].exists()


def test_job_claimed_after_shutdown_request_is_released_without_running_handler(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    handler = RecordingHandler("probe")
    shutdown = ShutdownController(0.2)
    shutdown.request()
    processor = _processor(settings, repo, build_registry(handler), shutdown=shutdown)

    outcome = processor.handle_message(_message(), queue="light")

    assert outcome == JobOutcome.RELEASED
    assert handler.calls == []
    job = repo.job_state(1)
    assert job.status == "pending"
    assert job.retry_count == 0
    assert job.worker_id is None


def test_unknown_job_type_fails_through_retries(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, max_retries=2)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="clip")
    processor = _processor(settings, repo, HandlerRegistry())

    first = processor.handle_message(_message(job_type="clip"), queue="light")
    second = processor.handle_message(_message(job_type="clip"), queue="light")

    assert first == JobOutcome.RETRY
    assert second == JobOutcome.FAILED
    job = repo.job_state(1)
    assert job.status == "failed"
    assert job.error_message is not None and "UnknownJobTypeError" in job.error_message


def test_progress_is_clamped_and_monotonic(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    observed: list[int] = []

    class ProgressHandler(RecordingHandler):
        def run(self, ctx: JobContext) -> DatasetUpdate:
            for value in (20, -5, 80, 50, 150, 100):
                ctx.report_progress(value)
                observed.append(ctx.repository.job_state(ctx.job.id).progress)
            return DatasetUpdate(status="ready")

    handler = ProgressHandler("probe")
    processor = _processor(settings, repo, build_registry(handler))
    assert processor.handle_message(_message(), queue="light") == JobOutcome.SUCCEEDED
    assert observed == [20, 20, 80, 80, 100, 100]
    assert repo.job_state(1).progress == 100


def test_job_dir_removed_on_failure_and_stale_dir_cleaned(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, max_retries=1)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    stale = settings.work_dir / "job_1"
    stale.mkdir(parents=True)
    (stale / "leftover.tmp").write_text("stale", encoding="utf-8")
    handler = RecordingHandler("probe", error=ValueError("bad input"))
    processor = _processor(settings, repo, build_registry(handler))

    assert processor.handle_message(_message(), queue="light") == JobOutcome.FAILED
    assert not stale.exists()
    assert handler.job_dirs == [stale.resolve()]


def test_trace_context_from_header_takes_precedence_and_is_cleared(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe", trace_id="trace-db")
    handler = RecordingHandler("probe")
    processor = _processor(settings, repo, build_registry(handler))

    outcome = processor.handle_message(
        _message(trace_id="trace-body"),
        queue="light",
        header_trace_id="trace-header",
    )

    assert outcome == JobOutcome.SUCCEEDED
    context = handler.contexts[0]
    assert context["traceId"] == "trace-header"
    assert context["jobId"] == 1
    assert context["service"] == settings.service_name
    assert context["workerId"] == settings.worker_id
    after = get_contextvars()
    assert after.get("traceId") == "-"
    assert after.get("jobId") is None


def test_header_absent_falls_back_to_message_trace_then_db(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    for dataset_id in (1, 2):
        repo.add_dataset(dataset_id, data_type="raster", raw_key=f"raw/{dataset_id}.tif")
        repo.add_job(
            dataset_id,
            dataset_id=dataset_id,
            job_type="probe",
            trace_id=f"trace-db-{dataset_id}",
        )
    handler = RecordingHandler("probe")
    processor = _processor(settings, repo, build_registry(handler))

    processor.handle_message(_message(1, 1, trace_id="trace-body-1"), queue="light")
    processor.handle_message(_message(2, 2, trace_id=None), queue="light")

    assert handler.contexts[0]["traceId"] == "trace-body-1"
    # 消息头与消息体均缺失时，回退到 gis_jobs.trace_id，保证日志可关联。
    assert handler.contexts[1]["traceId"] == "trace-db-2"


def test_shutdown_controller_freezes_deadline() -> None:
    controller = ShutdownController(0.2)
    assert not controller.is_requested()
    assert controller.grace_remaining() == float("inf")
    controller.request()
    first = controller.grace_remaining()
    time.sleep(0.05)
    controller.request()
    assert controller.grace_remaining() < first
    assert controller.wait(0.5) is True
    zero = ShutdownController(0)
    zero.request()
    assert zero.grace_remaining() == 0.0
    with pytest.raises(ValueError):
        ShutdownController(-1)


def test_postgres_poller_claims_executes_and_stops(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, pg_poll_interval_seconds=0.01)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/1.tif")
    repo.add_job(1, dataset_id=1, job_type="probe")
    handler = RecordingHandler("probe")
    shutdown = ShutdownController(0.5)
    processor = _processor(settings, repo, build_registry(handler), shutdown=shutdown)
    poller = PostgresPoller(
        name="pg-poller-test",
        settings=settings,
        repository=repo,
        processor=processor,
        shutdown=shutdown,
        metrics=Metrics(registry=CollectorRegistry()),
    )
    thread = threading.Thread(target=poller.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and repo.job_state(1).status != "succeeded":
        time.sleep(0.01)
    shutdown.request()
    thread.join(timeout=2.0)

    assert repo.job_state(1).status == "succeeded"
    assert handler.calls == [1]
    assert not thread.is_alive()
    assert not handler.job_dirs[0].exists()


# ----------------------------------------------------------------------
# RabbitMQ 辅助逻辑与 ACK/NACK 结算
# ----------------------------------------------------------------------


class _SettleChannel:
    def __init__(self) -> None:
        self.acked: list[int] = []
        self.nacked: list[tuple[int, bool]] = []

    def basic_ack(self, delivery_tag: int) -> None:
        self.acked.append(delivery_tag)

    def basic_nack(self, delivery_tag: int, requeue: bool = False) -> None:
        self.nacked.append((delivery_tag, requeue))


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (JobOutcome.SUCCEEDED, ("ack", None)),
        (JobOutcome.SKIPPED, ("ack", None)),
        (JobOutcome.CANCELED, ("ack", None)),
        (JobOutcome.LOST, ("ack", None)),
        (JobOutcome.FAILED, ("nack", False)),
        (JobOutcome.RETRY, ("nack", True)),
        (JobOutcome.RELEASED, ("nack", True)),
    ],
)
def test_rabbitmq_settle_mapping(tmp_path: Path, outcome: JobOutcome, expected: tuple) -> None:
    settings = make_settings(tmp_path, rabbitmq_busy_retry_seconds=0.01)
    shutdown = ShutdownController(1.0)
    shutdown.request()  # 避免 RETRY 结算真的等待
    consumer = RabbitMQConsumer(
        name="test-consumer",
        settings=settings,
        processor=object(),  # type: ignore[arg-type]
        shutdown=shutdown,
        metrics=Metrics(registry=CollectorRegistry()),
    )
    channel = _SettleChannel()
    consumer._settle(channel, 42, outcome, "light")
    if expected[0] == "ack":
        assert channel.acked == [42]
        assert channel.nacked == []
    else:
        assert channel.acked == []
        assert channel.nacked == [(42, expected[1])]


def test_rabbitmq_retry_uses_exponential_backoff_and_resets_on_ack(
    tmp_path: Path,
) -> None:
    settings = make_settings(
        tmp_path,
        rabbitmq_busy_retry_seconds=0.1,
        rabbitmq_busy_retry_max_seconds=0.25,
    )
    shutdown = ShutdownController(1.0)
    delays: list[float] = []

    def fake_wait(timeout: float | None = None) -> bool:
        if timeout is not None:
            delays.append(timeout)
        return False

    shutdown.wait = fake_wait  # type: ignore[method-assign]
    consumer = RabbitMQConsumer(
        name="backoff-consumer",
        settings=settings,
        processor=object(),  # type: ignore[arg-type]
        shutdown=shutdown,
        metrics=Metrics(registry=CollectorRegistry()),
    )
    channel = _SettleChannel()
    consumer._settle(channel, 1, JobOutcome.RETRY, "light")
    consumer._settle(channel, 2, JobOutcome.RETRY, "light")
    consumer._settle(channel, 3, JobOutcome.RETRY, "light")
    consumer._settle(channel, 4, JobOutcome.RETRY, "light")
    assert delays == pytest.approx([0.1, 0.2, 0.25, 0.25])
    # ACK 后重置退避。
    consumer._settle(channel, 5, JobOutcome.SUCCEEDED, "light")
    consumer._settle(channel, 6, JobOutcome.RETRY, "light")
    assert delays == pytest.approx([0.1, 0.2, 0.25, 0.25, 0.1])
    assert channel.acked == [5]
    assert channel.nacked == [(1, True), (2, True), (3, True), (4, True), (6, True)]


def test_parse_message_body_contract() -> None:
    body = b'{"jobId": 1024, "datasetId": 88, "jobType": "build_cog", "traceId": "t-1"}'
    message = parse_message_body(body)
    assert message.job_id == 1024
    assert message.dataset_id == 88
    assert message.job_type == "build_cog"
    assert message.trace_id == "t-1"
    assert message.to_dict() == {
        "jobId": 1024,
        "datasetId": 88,
        "jobType": "build_cog",
        "traceId": "t-1",
    }
    for bad in (
        b"not json",
        b"[]",
        b'{"jobId": "1", "datasetId": 1, "jobType": "probe"}',
        b'{"jobId": 0, "datasetId": 1, "jobType": "probe"}',
        b'{"jobId": 1, "datasetId": 1, "jobType": ""}',
        b'{"jobId": true, "datasetId": 1, "jobType": "probe"}',
        b"\xff\xfe",
    ):
        with pytest.raises(ValueError):
            parse_message_body(bad)


def test_extract_trace_header_is_case_insensitive_and_bytes_safe() -> None:
    assert extract_trace_header({"X-Trace-Id": "abc"}) == "abc"
    assert extract_trace_header({"x-trace-id": "abc"}) == "abc"
    assert extract_trace_header({b"X-Trace-Id": b"bytes-trace"}) == "bytes-trace"
    assert extract_trace_header({"X-Trace-Id": "  trimmed  "}) == "trimmed"
    assert extract_trace_header({"X-Trace-Id": ""}) is None
    assert extract_trace_header({"Other": "value"}) is None
    assert extract_trace_header(None) is None


def test_queue_topology_naming_and_arguments() -> None:
    assert main_queue_name("light") == "gis.jobs.light"
    assert main_queue_name("heavy") == "gis.jobs.heavy"
    with pytest.raises(ValueError):
        main_queue_name("default")
    args = main_queue_arguments()
    assert args["x-queue-type"] == "quorum"
    assert args["x-dead-letter-exchange"] == ""
    assert args["x-dead-letter-routing-key"] == DLQ_NAME == "gis.jobs.dlq"
    assert args["x-delivery-limit"] >= 100
