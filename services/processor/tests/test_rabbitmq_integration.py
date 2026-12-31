"""真实 RabbitMQ 集成测试（设置 GIS_TEST_RABBITMQ=1 后启用）。

验证 Quorum 队列声明、消息头 traceId 透传、幂等 ACK、失败重试后进入 DLQ、
非法消息进入 DLQ，以及 BUSY 时重新入队等待租约过期的完整链路。
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import pika
import pytest
from prometheus_client import CollectorRegistry
from support import (
    FakeStorage,
    InMemoryRepository,
    RecordingHandler,
    make_settings,
)

from gis_processor.handlers.base import HandlerRegistry
from gis_processor.metrics import Metrics
from gis_processor.models import JobMessage
from gis_processor.queue.rabbitmq import (
    DLQ_NAME,
    MAIN_QUEUE_NAMES,
    RabbitMQConsumer,
    declare_topology,
)
from gis_processor.worker import JobProcessor, ShutdownController


def _rabbit_enabled() -> bool:
    return os.environ.get("GIS_TEST_RABBITMQ", "").strip().lower() in {"1", "true", "yes"}


def _rabbit_connection(settings: Any) -> pika.BlockingConnection:
    return pika.BlockingConnection(
        pika.ConnectionParameters(
            host=settings.rabbitmq_host,
            port=settings.rabbitmq_port,
            virtual_host=settings.rabbitmq_vhost,
            credentials=pika.PlainCredentials(
                settings.rabbitmq_user, settings.rabbitmq_password.get_secret_value()
            ),
            heartbeat=10,
            socket_timeout=5,
            blocked_connection_timeout=5,
        )
    )


def _purge_all(settings: Any) -> None:
    connection = _rabbit_connection(settings)
    try:
        channel = connection.channel()
        declare_topology(channel)
        for queue in (DLQ_NAME, *MAIN_QUEUE_NAMES.values()):
            channel.queue_purge(queue=queue)
            channel.queue_declare(queue=queue, passive=True)
        connection.process_data_events(time_limit=0.05)
    finally:
        connection.close()


@pytest.fixture
def rabbit_settings(tmp_path: Path, gdal_bin_dir: Path) -> Iterator[Any]:
    if not _rabbit_enabled():
        pytest.skip("未设置 GIS_TEST_RABBITMQ=1，跳过真实 RabbitMQ 集成测试")
    settings = make_settings(
        tmp_path,
        queue_backend="rabbitmq",
        worker_queues="light,heavy",
        rabbitmq_host=os.environ.get("GIS_TEST_RABBITMQ_HOST", "127.0.0.1"),
        rabbitmq_port=int(os.environ.get("GIS_TEST_RABBITMQ_PORT", "5672")),
        rabbitmq_user=os.environ.get("GIS_TEST_RABBITMQ_USER", "guest"),
        rabbitmq_password=os.environ.get("GIS_TEST_RABBITMQ_PASSWORD", "guest"),
        rabbitmq_vhost=os.environ.get("GIS_TEST_RABBITMQ_VHOST", "/"),
        rabbitmq_heartbeat_seconds=10,
        rabbitmq_prefetch_count=1,
        rabbitmq_busy_retry_seconds=0.05,
        rabbitmq_busy_retry_max_seconds=0.3,
        rabbitmq_reconnect_delay_seconds=0.15,
        lease_ttl_seconds=2.0,
        heartbeat_interval_seconds=0.2,
        graceful_shutdown_seconds=1.0,
        max_retries=2,
    )
    try:
        _purge_all(settings)
    except Exception as exc:  # pragma: no cover - 环境相关
        pytest.skip(f"无法连接本地 RabbitMQ: {exc}")
    yield settings
    with suppress(Exception):  # pragma: no cover
        _purge_all(settings)


def _publish(
    settings: Any,
    queue: str,
    body: dict[str, Any] | bytes,
    *,
    headers: dict[str, Any] | None = None,
) -> None:
    connection = _rabbit_connection(settings)
    try:
        channel = connection.channel()
        payload = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        channel.basic_publish(
            exchange="",
            routing_key=queue,
            body=payload,
            properties=pika.BasicProperties(
                content_type="application/json",
                delivery_mode=2,
                headers=headers or {},
            ),
        )
        connection.process_data_events(time_limit=0.05)
    finally:
        connection.close()


def _wait_for(predicate: Any, timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return bool(predicate())


def _receive_one(settings: Any, queue: str, timeout: float = 5.0) -> Any | None:
    connection = _rabbit_connection(settings)
    try:
        channel = connection.channel()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            method, properties, body = channel.basic_get(queue=queue, auto_ack=True)
            if method is not None:
                return properties, body
            time.sleep(0.02)
        return None
    finally:
        connection.close()


def _queue_depth(settings: Any, queue: str) -> int:
    connection = _rabbit_connection(settings)
    try:
        channel = connection.channel()
        result = channel.queue_declare(queue=queue, passive=True)
        return int(result.method.message_count)
    finally:
        connection.close()


def _start_consumer(
    settings: Any,
    repo: InMemoryRepository,
    handler: RecordingHandler,
    *,
    metrics: Metrics | None = None,
) -> tuple[RabbitMQConsumer, JobProcessor, ShutdownController, threading.Thread]:
    registry = HandlerRegistry()
    registry.register(handler)
    shutdown = ShutdownController(settings.graceful_shutdown_seconds)
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=FakeStorage(),
        registry=registry,
        metrics=metrics or Metrics(registry=CollectorRegistry()),
        shutdown=shutdown,
    )
    consumer = RabbitMQConsumer(
        name="it-consumer",
        settings=settings,
        processor=processor,
        shutdown=shutdown,
        metrics=metrics or Metrics(registry=CollectorRegistry()),
    )
    thread = threading.Thread(target=consumer.run, name="it-consumer", daemon=True)
    thread.start()
    return consumer, processor, shutdown, thread


def _stop(thread: threading.Thread, shutdown: ShutdownController) -> None:
    shutdown.request()
    thread.join(timeout=5.0)
    assert not thread.is_alive(), "RabbitMQ 消费者线程未在停机宽限内退出"


def test_queue_topology_is_quorum_with_dlq(rabbit_settings: Any) -> None:
    connection = _rabbit_connection(rabbit_settings)
    try:
        channel = connection.channel()
        declare_topology(channel)
        # 参数完全一致时重复声明成功；若现有队列不是 Quorum 或 DLX 配置不同会抛错。
        for queue in MAIN_QUEUE_NAMES.values():
            channel.queue_declare(
                queue=queue,
                durable=True,
                arguments={
                    "x-queue-type": "quorum",
                    "x-dead-letter-exchange": "",
                    "x-dead-letter-routing-key": DLQ_NAME,
                    "x-delivery-limit": 10_000,
                },
            )
    finally:
        connection.close()


def test_consumer_executes_job_acks_duplicate_and_uses_header_trace(
    rabbit_settings: Any,
) -> None:
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/sample.tif")
    repo.add_job(1, dataset_id=1, job_type="probe", queue="light")
    handler = RecordingHandler("probe")
    metrics = Metrics(registry=CollectorRegistry())
    _, _, shutdown, thread = _start_consumer(rabbit_settings, repo, handler, metrics=metrics)
    try:
        message = JobMessage(job_id=1, dataset_id=1, job_type="probe", trace_id="body-trace")
        _publish(
            rabbit_settings,
            "gis.jobs.light",
            message.to_dict(),
            headers={"X-Trace-Id": "header-trace-123"},
        )
        assert _wait_for(lambda: repo.job_state(1).status == "succeeded")
        # 重复投递同一条消息：应被幂等 ACK 跳过，不重复执行。
        _publish(
            rabbit_settings,
            "gis.jobs.light",
            message.to_dict(),
            headers={"X-Trace-Id": "header-trace-123"},
        )
        assert _wait_for(lambda: _queue_depth(rabbit_settings, "gis.jobs.light") == 0)
        time.sleep(0.2)
        assert handler.calls == [1]
        assert handler.contexts[0]["traceId"] == "header-trace-123"
        assert handler.contexts[0]["jobId"] == 1
        assert repo.job_state(1).status == "succeeded"
        assert repo.job_state(1).retry_count == 1
        assert _queue_depth(rabbit_settings, "gis.jobs.light") == 0
        assert _queue_depth(rabbit_settings, DLQ_NAME) == 0
        assert (
            metrics.registry.get_sample_value(
                "gis_jobs_total", {"job_type": "probe", "status": "succeeded"}
            )
            == 1.0
        )
    finally:
        _stop(thread, shutdown)


def test_retry_exhaustion_dead_letters_message(rabbit_settings: Any) -> None:
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/sample.tif")
    repo.add_job(1, dataset_id=1, job_type="probe", queue="light")
    handler = RecordingHandler("probe", error=RuntimeError("always fails"))
    _, _, shutdown, thread = _start_consumer(rabbit_settings, repo, handler)
    try:
        _publish(
            rabbit_settings,
            "gis.jobs.light",
            {"jobId": 1, "datasetId": 1, "jobType": "probe", "traceId": "trace-fail"},
        )
        assert _wait_for(lambda: repo.job_state(1).status == "failed")
        assert _wait_for(lambda: _queue_depth(rabbit_settings, DLQ_NAME) >= 1)
        received = _receive_one(rabbit_settings, DLQ_NAME)
        assert received is not None
        _, body = received
        payload = json.loads(body)
        assert payload == {
            "jobId": 1,
            "datasetId": 1,
            "jobType": "probe",
            "traceId": "trace-fail",
        }
        assert len(handler.calls) == 2  # max_retries=2
        job = repo.job_state(1)
        assert job.status == "failed" and job.retry_count == 2
        assert job.error_message is not None and "always fails" in job.error_message
        assert repo.dataset_state(1).status == "failed"
        assert _queue_depth(rabbit_settings, "gis.jobs.light") == 0
    finally:
        _stop(thread, shutdown)


def test_invalid_message_is_sent_to_dlq_without_job_side_effects(
    rabbit_settings: Any,
) -> None:
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/sample.tif")
    repo.add_job(1, dataset_id=1, job_type="probe", queue="light")
    handler = RecordingHandler("probe")
    _, _, shutdown, thread = _start_consumer(rabbit_settings, repo, handler)
    try:
        _publish(rabbit_settings, "gis.jobs.light", b"{not-a-valid-json")
        assert _wait_for(lambda: _queue_depth(rabbit_settings, DLQ_NAME) >= 1)
        received = _receive_one(rabbit_settings, DLQ_NAME)
        assert received is not None
        _, body = received
        assert body == b"{not-a-valid-json"
        assert handler.calls == []
        assert repo.job_state(1).status == "pending"
        assert _queue_depth(rabbit_settings, "gis.jobs.light") == 0
    finally:
        _stop(thread, shutdown)


def test_busy_job_requeues_until_lease_expires_then_succeeds(
    rabbit_settings: Any,
) -> None:
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/sample.tif")
    repo.add_job(1, dataset_id=1, job_type="probe", queue="light")
    # 其他 Worker 持有 0.6s 租约，消息会先收到 BUSY -> 重入队，租约过期后由本消费者接管。
    held = repo.claim_job(1, worker_id="other-worker", max_retries=2, lease_ttl_seconds=0.6)
    assert held.outcome.value == "claimed"
    handler = RecordingHandler("probe")
    _, _, shutdown, thread = _start_consumer(rabbit_settings, repo, handler)
    try:
        _publish(
            rabbit_settings,
            "gis.jobs.light",
            {"jobId": 1, "datasetId": 1, "jobType": "probe", "traceId": "trace-busy"},
        )
        assert _wait_for(lambda: repo.job_state(1).status == "succeeded", timeout=8.0)
        assert handler.calls == [1]
        job = repo.job_state(1)
        assert job.retry_count == 2
        assert job.worker_id == rabbit_settings.worker_id
        assert _queue_depth(rabbit_settings, "gis.jobs.light") == 0
        assert _queue_depth(rabbit_settings, DLQ_NAME) == 0
    finally:
        _stop(thread, shutdown)
