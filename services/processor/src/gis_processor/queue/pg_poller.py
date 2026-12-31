"""PostgreSQL 降级模式消费者：``SELECT ... FOR UPDATE SKIP LOCKED`` 轮询抢占。"""

from __future__ import annotations

import time
from typing import Any

from gis_processor.config import Settings
from gis_processor.logging_setup import get_logger
from gis_processor.metrics import Metrics
from gis_processor.queue.base import Consumer
from gis_processor.worker import JobProcessor, ShutdownController

_LOGGER = get_logger(__name__)


class PostgresPoller(Consumer):
    """无 RabbitMQ 时直接轮询 ``gis_core.gis_jobs`` 的消费者。

    每个线程独立调用 :meth:`PostgresRepository.claim_next_job`；并发抢占由
    ``FOR UPDATE SKIP LOCKED`` 保证互不重复。定期调用 ``fail_exhausted_jobs``
    回收重试额度已耗尽、无法再被抢占的僵死任务。
    """

    def __init__(
        self,
        *,
        name: str,
        settings: Settings,
        repository: Any,
        processor: JobProcessor,
        shutdown: ShutdownController,
        metrics: Metrics,
    ) -> None:
        super().__init__(name=name)
        self._settings = settings
        self._repository = repository
        self._processor = processor
        self._shutdown = shutdown
        self._metrics = metrics

    def run(self) -> None:
        """轮询循环：无任务时按 ``PG_POLL_INTERVAL_SECONDS`` 休眠，可被停机立即唤醒。"""

        poll_interval = self._settings.pg_poll_interval_seconds
        recovery_interval = self._settings.recovery_check_interval_seconds
        last_recovery_check = time.monotonic()
        queues = list(self._settings.worker_queues)
        _LOGGER.info("pg_poller.started", consumer=self.name, queues=queues)
        while not self._shutdown.is_requested():
            now = time.monotonic()
            if now - last_recovery_check >= recovery_interval:
                last_recovery_check = now
                self._recover_exhausted(queues)
            try:
                claim = self._repository.claim_next_job(
                    worker_id=self._settings.worker_id,
                    queues=queues,
                    max_retries=self._settings.max_retries,
                    lease_ttl_seconds=self._settings.lease_ttl_seconds,
                )
            except Exception as exc:
                if self._shutdown.is_requested():
                    break
                _LOGGER.warning(
                    "pg_poller.claim_failed",
                    consumer=self.name,
                    errorType=type(exc).__name__,
                    error=str(exc)[:300],
                )
                self._shutdown.wait(poll_interval)
                continue
            if claim is None:
                self._shutdown.wait(poll_interval)
                continue
            try:
                self._processor.process_claim(claim)
            except Exception as exc:
                # 极端情况下处理器抛出未收敛异常：任务仍为 running，租约到期后可被重新抢占。
                _LOGGER.exception(
                    "pg_poller.process_failed",
                    consumer=self.name,
                    errorType=type(exc).__name__,
                    error=str(exc)[:300],
                )
                self._shutdown.wait(0.1)
        _LOGGER.info("pg_poller.stopped", consumer=self.name)

    def _recover_exhausted(self, queues: list[str]) -> None:
        """把重试耗尽且租约已过期的僵死任务（以及 pending 残留）标记为 failed。"""

        try:
            count = self._repository.fail_exhausted_jobs(
                queues=queues,
                max_retries=self._settings.max_retries,
            )
        except Exception as exc:
            _LOGGER.warning(
                "pg_poller.recovery_failed",
                consumer=self.name,
                errorType=type(exc).__name__,
                error=str(exc)[:300],
            )
            return
        if count:
            _LOGGER.warning("pg_poller.exhausted_jobs_failed", count=int(count))


__all__ = ["PostgresPoller"]
