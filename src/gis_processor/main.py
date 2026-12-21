"""gis-processor 启动入口。

职责：加载并强校验配置、配置 JSON 日志、启动仅暴露 ``/healthz`` ``/readyz``
``/metrics`` 的内部探针服务、等待依赖就绪、按 ``QUEUE_BACKEND`` 启动消费线程，
并在 ``SIGTERM`` / ``SIGINT`` 时协作式优雅停机。
"""

from __future__ import annotations

import signal
import sys
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from gis_processor.config import Settings
from gis_processor.db.repository import PostgresRepository
from gis_processor.handlers import build_default_registry
from gis_processor.logging_setup import configure_logging, get_logger
from gis_processor.metrics import Metrics, ProbeServer
from gis_processor.queue.base import Consumer
from gis_processor.queue.pg_poller import PostgresPoller
from gis_processor.queue.rabbitmq import RabbitMQConsumer
from gis_processor.storage.s3_client import S3Storage
from gis_processor.worker import JobProcessor, ShutdownController

_LOGGER = get_logger(__name__)

# 优雅停机时等待消费者线程退出的额外余量（秒）：宽限期 + 子进程回收/清理时间。
_SHUTDOWN_JOIN_MARGIN_SECONDS = 15.0


@dataclass
class _SignalFlag:
    """信号处理函数只写入此普通属性，避免在信号上下文中获取锁导致死锁。"""

    signum: int | None = None


def _format_config_errors(exc: ValidationError) -> list[dict[str, str]]:
    """仅保留字段位置、错误类型与消息，绝不回显配置值（可能包含密钥）。"""

    details: list[dict[str, str]] = []
    for error in exc.errors(include_input=False):
        location = ".".join(str(part) for part in error.get("loc", ())) or "<root>"
        details.append(
            {
                "field": location,
                "type": str(error.get("type", "validation_error")),
                "message": str(error.get("msg", "")),
            }
        )
    return details


def _install_signal_handlers(flag: _SignalFlag) -> dict[int, Any]:
    """安装 SIGTERM/SIGINT 处理器；非主线程（如测试）下跳过。"""

    previous: dict[int, Any] = {}
    if threading.current_thread() is not threading.main_thread():
        return previous

    def handler(signum: int, _frame: Any) -> None:
        flag.signum = signum

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            previous[sig] = signal.getsignal(sig)
            signal.signal(sig, handler)
        except (ValueError, OSError):  # pragma: no cover - 平台不支持时降级
            _LOGGER.warning("signal.install_failed", signal=sig)
    return previous


def _restore_signal_handlers(previous: dict[int, Any]) -> None:
    """恢复启动前的信号处理器。"""

    for sig, old_handler in previous.items():
        with suppress(ValueError, OSError, TypeError):
            signal.signal(sig, old_handler)


def _apply_signal(flag: _SignalFlag, shutdown: ShutdownController, ready: threading.Event) -> bool:
    """若收到了停止信号，则置未就绪并请求协作式停机；返回是否已请求。"""

    if flag.signum is not None and not shutdown.is_requested():
        ready.clear()
        _LOGGER.info("service.shutdown_requested", signal=flag.signum)
        shutdown.request()
    return shutdown.is_requested()


def _sleep_interruptibly(
    flag: _SignalFlag,
    shutdown: ShutdownController,
    ready: threading.Event,
    seconds: float,
) -> bool:
    """分片休眠并响应信号；返回是否收到停机请求。"""

    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if _apply_signal(flag, shutdown, ready):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.1, remaining))


def _wait_for_dependencies(
    *,
    settings: Settings,
    repository: PostgresRepository,
    storage: S3Storage,
    flag: _SignalFlag,
    shutdown: ShutdownController,
    ready: threading.Event,
) -> bool:
    """启动依赖检查（PostgreSQL 连通性 + S3 桶可用），失败按间隔重试。"""

    attempt = 0
    while True:
        if _apply_signal(flag, shutdown, ready):
            return False
        attempt += 1
        try:
            if not repository.ping():
                raise RuntimeError("数据库 ping 未返回预期结果")
            storage.ensure_buckets()
            _LOGGER.info("service.dependencies_ready", attempt=attempt)
            return True
        except Exception as exc:
            _LOGGER.warning(
                "service.dependencies_not_ready",
                attempt=attempt,
                errorType=type(exc).__name__,
                error=str(exc)[:300],
            )
        if _sleep_interruptibly(flag, shutdown, ready, settings.startup_retry_seconds):
            return False


def _build_consumers(
    *,
    settings: Settings,
    processor: JobProcessor,
    repository: PostgresRepository,
    shutdown: ShutdownController,
    metrics: Metrics,
) -> list[Consumer]:
    """按队列后端与 ``WORKER_CONCURRENCY`` 构造消费者实例列表。"""

    consumers: list[Consumer] = []
    for index in range(1, settings.worker_concurrency + 1):
        if settings.queue_backend == "rabbitmq":
            consumers.append(
                RabbitMQConsumer(
                    name=f"rabbitmq-consumer-{index}",
                    settings=settings,
                    processor=processor,
                    shutdown=shutdown,
                    metrics=metrics,
                )
            )
        else:
            consumers.append(
                PostgresPoller(
                    name=f"pg-poller-{index}",
                    settings=settings,
                    repository=repository,
                    processor=processor,
                    shutdown=shutdown,
                    metrics=metrics,
                )
            )
    return consumers


def _join_consumers(
    threads: list[threading.Thread],
    settings: Settings,
    flag: _SignalFlag,
    shutdown: ShutdownController,
    ready: threading.Event,
) -> None:
    """等待所有消费者线程退出，附带宽限期余量；超时记录告警后继续收尾。"""

    deadline = time.monotonic() + settings.graceful_shutdown_seconds + _SHUTDOWN_JOIN_MARGIN_SECONDS
    while True:
        _apply_signal(flag, shutdown, ready)
        alive = [thread for thread in threads if thread.is_alive()]
        if not alive:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _LOGGER.error(
                "service.shutdown_join_timeout",
                aliveConsumers=[thread.name for thread in alive],
            )
            return
        for thread in alive:
            thread.join(timeout=min(0.2, remaining))


def run() -> int:
    """启动服务主流程，返回进程退出码。"""

    # 先以默认服务名配置日志，确保配置校验失败时也是结构化 JSON 输出。
    configure_logging("gis-processor", "INFO")
    try:
        settings = Settings()
    except ValidationError as exc:
        _LOGGER.error("config.invalid", errors=_format_config_errors(exc))
        return 2
    configure_logging(settings.service_name, settings.log_level)

    flag = _SignalFlag()
    metrics = Metrics()
    shutdown = ShutdownController(settings.graceful_shutdown_seconds)
    ready = threading.Event()
    probe = ProbeServer(
        host=settings.metrics_host,
        port=settings.metrics_port,
        metrics=metrics,
        is_ready=lambda: ready.is_set() and not shutdown.is_requested(),
    )
    repository = PostgresRepository(settings)
    storage = S3Storage(settings)
    previous_handlers: dict[int, Any] = {}
    threads: list[threading.Thread] = []
    exit_code = 0

    try:
        try:
            probe.start()
        except OSError as exc:
            _LOGGER.error(
                "probe.bind_failed",
                host=settings.metrics_host,
                port=settings.metrics_port,
                error=str(exc)[:300],
            )
            return 1
        previous_handlers = _install_signal_handlers(flag)
        _LOGGER.info("service.starting", **settings.model_copy_safe())

        repository.open()
        if not _wait_for_dependencies(
            settings=settings,
            repository=repository,
            storage=storage,
            flag=flag,
            shutdown=shutdown,
            ready=ready,
        ):
            _LOGGER.info("service.stopped_before_ready")
            return 0

        registry = build_default_registry()
        processor = JobProcessor(
            settings=settings,
            repository=repository,
            storage=storage,
            registry=registry,
            metrics=metrics,
            shutdown=shutdown,
        )
        consumers = _build_consumers(
            settings=settings,
            processor=processor,
            repository=repository,
            shutdown=shutdown,
            metrics=metrics,
        )
        for consumer in consumers:
            thread = threading.Thread(
                target=consumer.run,
                name=consumer.name,
                daemon=True,
            )
            threads.append(thread)
        try:
            for thread in threads:
                thread.start()
            ready.set()
            _LOGGER.info(
                "service.started",
                consumers=[thread.name for thread in threads],
                jobTypes=list(registry.job_types()),
            )
            while not _apply_signal(flag, shutdown, ready):
                time.sleep(0.2)
        except KeyboardInterrupt:  # pragma: no cover - 未安装 SIGINT 处理器时的兜底
            ready.clear()
            shutdown.request()
        ready.clear()
        _LOGGER.info(
            "service.shutdown_waiting",
            gracefulShutdownSeconds=settings.graceful_shutdown_seconds,
        )
        _join_consumers(threads, settings, flag, shutdown, ready)
        _LOGGER.info("service.stopped", exitCode=exit_code)
        return exit_code
    except Exception:
        _LOGGER.exception("service.fatal_error")
        return 1
    finally:
        ready.clear()
        shutdown.request()
        _restore_signal_handlers(previous_handlers)
        probe.stop()
        repository.close()
        storage.close()


def main(argv: list[str] | None = None) -> int:
    """控制台脚本入口（``gis-processor``）。

    ``argv`` 仅为兼容 setuptools 控制台脚本签名保留；本服务没有命令行业务参数，
    所有配置均通过环境变量注入。
    """

    del argv
    return run()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())


__all__ = ["main", "run"]
