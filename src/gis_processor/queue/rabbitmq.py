"""RabbitMQ Quorum 队列消费者。

拓扑（由本服务幂等声明）：

- ``gis.jobs.light`` / ``gis.jobs.heavy``：Quorum 队列，持久化，配置 DLX；
- ``gis.jobs.dlq``：死信队列；被拒绝且不重入队的消息进入此处。

本模块基于 ``pika.BlockingConnection``，每个消费者线程独占一条连接，回调内
同步执行任务，因此 ACK/NACK 始终发生在连接所属线程。连接断开后按
``RABBITMQ_RECONNECT_DELAY_SECONDS`` 自动重连；未确认的消息由 Broker 重新投递，
配合数据库中的原子抢占与租约机制保证幂等。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from contextlib import suppress
from typing import Any

import pika

from gis_processor.config import Settings
from gis_processor.logging_setup import bind_job_context, clear_job_context, get_logger
from gis_processor.metrics import Metrics
from gis_processor.models import JobMessage
from gis_processor.queue.base import Consumer
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

_LOGGER = get_logger(__name__)

TRACE_HEADER = "X-Trace-Id"
DLQ_NAME = "gis.jobs.dlq"
MAIN_QUEUE_NAMES: dict[str, str] = {
    "light": "gis.jobs.light",
    "heavy": "gis.jobs.heavy",
}
# Quorum 队列每次重投都会增加 delivery count，达到 x-delivery-limit 会自动进入 DLQ。
# 业务重试上限由数据库 retry_count 控制；这里把底层安全阈值设得足够高，避免
# BUSY 重入队或长时间租约导致消息在业务重试未耗尽前被误送 DLQ。
_DELIVERY_LIMIT = 10_000


def main_queue_name(queue: str) -> str:
    """把逻辑队列名 ``light`` / ``heavy`` 映射为 RabbitMQ 队列名。"""

    try:
        return MAIN_QUEUE_NAMES[queue]
    except KeyError as exc:
        raise ValueError(f"未知逻辑队列: {queue!r}") from exc


def main_queue_arguments() -> dict[str, Any]:
    """Quorum 主队列的声明参数（DLX 指向 ``gis.jobs.dlq``）。"""

    return {
        "x-queue-type": "quorum",
        "x-dead-letter-exchange": "",
        "x-dead-letter-routing-key": DLQ_NAME,
        "x-delivery-limit": _DELIVERY_LIMIT,
    }


def extract_trace_header(headers: Mapping[Any, Any] | None) -> str | None:
    """从 AMQP 消息头读取 ``X-Trace-Id``（大小写不敏感，兼容 bytes）。"""

    if not headers:
        return None
    for raw_key, raw_value in headers.items():
        key = raw_key.decode("utf-8", "replace") if isinstance(raw_key, bytes) else str(raw_key)
        if key.lower() != TRACE_HEADER.lower():
            continue
        value: Any = raw_value
        if isinstance(value, bytes):
            value = value.decode("utf-8", "replace")
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def parse_message_body(body: bytes | bytearray | str) -> JobMessage:
    """解析并严格校验消息体；非法内容抛出 ``ValueError``（由消费者送 DLQ）。"""

    if isinstance(body, (bytes, bytearray)):
        try:
            text = bytes(body).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("消息体不是合法 UTF-8") from exc
    elif isinstance(body, str):
        text = body
    else:
        raise ValueError("消息体类型非法")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"消息体不是合法 JSON: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError("消息体必须是 JSON 对象")
    return JobMessage.from_dict(payload)


def declare_topology(channel: Any) -> None:
    """幂等声明 DLQ 与 light/heavy 两个 Quorum 主队列。

    总是声明全部三个队列，避免“重型池尚未扩容时控制面已发布任务”导致消息
    因队列不存在而被默认交换机丢弃。
    """

    channel.queue_declare(queue=DLQ_NAME, durable=True)
    arguments = main_queue_arguments()
    for queue_name in MAIN_QUEUE_NAMES.values():
        channel.queue_declare(queue=queue_name, durable=True, arguments=arguments)


class RabbitMQConsumer(Consumer):
    """单个 RabbitMQ 消费线程：每个实例独占连接并按 ``WORKER_QUEUES`` 消费。"""

    def __init__(
        self,
        *,
        name: str,
        settings: Settings,
        processor: JobProcessor,
        shutdown: ShutdownController,
        metrics: Metrics,
        connection_factory: Any | None = None,
    ) -> None:
        super().__init__(name=name)
        self._settings = settings
        self._processor = processor
        self._shutdown = shutdown
        self._metrics = metrics
        self._connection_factory = connection_factory
        # RETRY 重入队采用指数退避：起始 RABBITMQ_BUSY_RETRY_SECONDS，封顶
        # RABBITMQ_BUSY_RETRY_MAX_SECONDS，避免 BUSY 或连续失败时空转刷屏。
        self._next_retry_delay = settings.rabbitmq_busy_retry_seconds

    def _connection_parameters(self) -> pika.ConnectionParameters:
        password = (
            self._settings.rabbitmq_password.get_secret_value()
            if self._settings.rabbitmq_password is not None
            else ""
        )
        return pika.ConnectionParameters(
            host=self._settings.rabbitmq_host,
            port=self._settings.rabbitmq_port,
            virtual_host=self._settings.rabbitmq_vhost,
            credentials=pika.PlainCredentials(self._settings.rabbitmq_user, password),
            heartbeat=self._settings.rabbitmq_heartbeat_seconds,
            blocked_connection_timeout=max(1.0, self._settings.rabbitmq_connection_timeout_seconds),
            socket_timeout=self._settings.rabbitmq_connection_timeout_seconds,
            connection_attempts=1,
            client_properties={
                "connection_name": (
                    f"{self._settings.service_name}:{self._settings.worker_id}:{self.name}"
                )
            },
        )

    def run(self) -> None:
        """消费循环：断线自动重连，停机请求后取消消费者并安全关闭连接。"""

        reconnect_delay = self._settings.rabbitmq_reconnect_delay_seconds
        while not self._shutdown.is_requested():
            connection: Any | None = None
            try:
                connection = (
                    self._connection_factory()
                    if self._connection_factory is not None
                    else pika.BlockingConnection(self._connection_parameters())
                )
                self._consume_connection(connection)
            except Exception as exc:
                if self._shutdown.is_requested():
                    break
                _LOGGER.warning(
                    "rabbitmq.connection_error",
                    consumer=self.name,
                    errorType=type(exc).__name__,
                    error=str(exc)[:300],
                )
                self._shutdown.wait(reconnect_delay)
            finally:
                if connection is not None:
                    try:
                        if connection.is_closed is False:
                            connection.close()
                    except Exception:  # pragma: no cover - 关闭阶段忽略
                        pass
        _LOGGER.info("rabbitmq.consumer_stopped", consumer=self.name)

    def _consume_connection(self, connection: Any) -> None:
        channel = connection.channel()
        declare_topology(channel)
        channel.basic_qos(prefetch_count=self._settings.rabbitmq_prefetch_count)
        tags: list[str] = []
        for queue_label in self._settings.worker_queues:
            queue_name = main_queue_name(queue_label)

            def on_message(
                ch: Any,
                method: Any,
                properties: Any,
                body: bytes,
                *,
                label: str = queue_label,
                qname: str = queue_name,
            ) -> None:
                self._handle_delivery(
                    ch, method, properties, body, queue_label=label, queue_name=qname
                )

            tags.append(
                channel.basic_consume(
                    queue=queue_name,
                    on_message_callback=on_message,
                    auto_ack=False,
                )
            )
        _LOGGER.info(
            "rabbitmq.consumer_started",
            consumer=self.name,
            queues=[main_queue_name(q) for q in self._settings.worker_queues],
        )
        try:
            while not self._shutdown.is_requested():
                # 回调在 process_data_events 内同步执行；一次只处理一条消息。
                connection.process_data_events(time_limit=0.2)
        finally:
            for tag in tags:
                with suppress(Exception):
                    channel.basic_cancel(tag)
            # 给客户端缓冲中未确认的消息留出 Broker 重投的时机（关闭连接时自动 requeue）。
            with suppress(Exception):
                connection.process_data_events(time_limit=0.05)

    def _handle_delivery(
        self,
        channel: Any,
        method: Any,
        properties: Any,
        body: bytes,
        *,
        queue_label: str,
        queue_name: str,
    ) -> None:
        headers = getattr(properties, "headers", None)
        trace_header = extract_trace_header(headers)
        delivery_tag = method.delivery_tag

        # 收到停机请求后不再开始新任务：先取消当前消费者再重新入队，交给其他副本。
        if self._shutdown.is_requested():
            self._cancel_current_consumer(channel, method)
            self._settle(channel, delivery_tag, JobOutcome.RETRY, queue_label)
            return

        try:
            message = parse_message_body(body)
        except ValueError as exc:
            self._log_invalid_message(trace_header, queue_name, exc)
            self._settle(channel, delivery_tag, JobOutcome.FAILED, queue_label)
            return

        try:
            outcome = self._processor.handle_message(
                message,
                queue=queue_label,
                header_trace_id=trace_header,
            )
        except Exception as exc:  # 处理器缺陷也不能吞掉消息：重入队兜底
            _LOGGER.exception(
                "rabbitmq.processor_error",
                queue=queue_name,
                errorType=type(exc).__name__,
                error=str(exc)[:300],
            )
            outcome = JobOutcome.RETRY
        self._settle(channel, delivery_tag, outcome, queue_label)

    def _log_invalid_message(
        self, trace_header: str | None, queue_name: str, exc: ValueError
    ) -> None:
        # bind_job_context 内部固定写入 jobId（此处为 None），不要再通过 extra 重复传 jobId。
        bind_job_context(trace_id=trace_header or "-", queue=queue_name)
        try:
            _LOGGER.warning(
                "rabbitmq.invalid_message_dead_lettered",
                queue=queue_name,
                errorType=type(exc).__name__,
                error=str(exc)[:300],
            )
        finally:
            clear_job_context(
                self._settings.service_name,
                workerId=self._settings.worker_id,
            )

    @staticmethod
    def _cancel_current_consumer(channel: Any, method: Any) -> None:
        with suppress(Exception):
            channel.basic_cancel(method.consumer_tag, nowait=True)

    def _settle(
        self,
        channel: Any,
        delivery_tag: int,
        outcome: JobOutcome,
        queue_label: str,
    ) -> None:
        """按结果执行 ACK / NACK(requeue) / reject（进入 DLQ）。"""

        if outcome in (
            JobOutcome.SUCCEEDED,
            JobOutcome.SKIPPED,
            JobOutcome.CANCELED,
            JobOutcome.LOST,
        ):
            self._next_retry_delay = self._settings.rabbitmq_busy_retry_seconds
            channel.basic_ack(delivery_tag=delivery_tag)
            return
        if outcome == JobOutcome.FAILED:
            self._next_retry_delay = self._settings.rabbitmq_busy_retry_seconds
            # requeue=False -> DLX -> gis.jobs.dlq
            channel.basic_nack(delivery_tag=delivery_tag, requeue=False)
            return
        # RETRY：指数退避后重新入队，避免立即打转；RELEASED：停机释放，立即重入队。
        if outcome == JobOutcome.RETRY:
            delay = min(
                self._next_retry_delay,
                self._settings.rabbitmq_busy_retry_max_seconds,
            )
            if delay > 0:
                # 若停机已请求，wait 立即返回 True，不再等待。
                self._shutdown.wait(delay)
            self._next_retry_delay = min(
                max(delay * 2, self._settings.rabbitmq_busy_retry_seconds),
                self._settings.rabbitmq_busy_retry_max_seconds,
            )
        channel.basic_nack(delivery_tag=delivery_tag, requeue=True)


__all__ = [
    "DLQ_NAME",
    "MAIN_QUEUE_NAMES",
    "TRACE_HEADER",
    "RabbitMQConsumer",
    "declare_topology",
    "extract_trace_header",
    "main_queue_arguments",
    "main_queue_name",
    "parse_message_body",
]
