"""任务执行生命周期：抢占结果处理、租约心跳、超时/停机取消、重试与临时目录清理。

本模块与具体队列实现解耦：RabbitMQ 消费者通过 :meth:`JobProcessor.handle_message`
处理消息并依据返回的 :class:`JobOutcome` 做 ACK/NACK；PostgreSQL 轮询消费者通过
:meth:`JobProcessor.process_claim` 处理 ``SELECT ... FOR UPDATE SKIP LOCKED``
抢占到的任务。两者共用同一套幂等、心跳、重试与优雅停机语义。
"""

from __future__ import annotations

import shutil
import threading
import time
from enum import StrEnum
from pathlib import Path
from typing import Any

from gis_processor.config import Settings
from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    UnknownJobTypeError,
)
from gis_processor.logging_setup import bind_job_context, clear_job_context, get_logger
from gis_processor.metrics import Metrics
from gis_processor.models import (
    ClaimOutcome,
    ClaimResult,
    Dataset,
    DatasetUpdate,
    FailureOutcome,
    Job,
    JobMessage,
    LeaseRenewal,
)

_LOGGER = get_logger(__name__)
_CLEANUP_RETRIES = 3
_CLEANUP_RETRY_DELAY_SECONDS = 0.2
_SHORT_ERROR_LIMIT = 400


def _allows_missing_dataset(job: Job) -> bool:
    """工具箱任务（如 workspace 输入且不注册数据集）允许没有关联数据集。"""

    return str(getattr(job, "job_type", "")).startswith("toolbox_")


class JobOutcome(StrEnum):
    """一次消息/抢占处理的结果，消费者据此决定确认语义。

    - ``SUCCEEDED``：任务成功完成，ACK。
    - ``RETRY``：本次尝试失败但已释放回 pending（或任务暂时 BUSY），
      RabbitMQ 模式应 NACK 并重入队。
    - ``FAILED``：重试耗尽，任务与数据集已置 failed，RabbitMQ 模式应拒绝且
      不重入队（进入 ``gis.jobs.dlq``）。
    - ``CANCELED``：任务在执行期间被外部取消，ACK。
    - ``SKIPPED``：任务已是终态或不存在，幂等跳过并 ACK。
    - ``RELEASED``：优雅停机超时，租约已释放回 pending，RabbitMQ 模式应重入队。
    - ``LOST``：当前 Worker 已失去任务所有权，不修改数据库，ACK 丢弃旧消息。
    """

    SUCCEEDED = "succeeded"
    RETRY = "retry"
    FAILED = "failed"
    CANCELED = "canceled"
    SKIPPED = "skipped"
    RELEASED = "released"
    LOST = "lost"


class ShutdownController:
    """协作式优雅停机控制器，记录首次停机请求的单调时钟时刻。

    信号处理函数、各消费者线程与任务看门狗共享同一个实例。首次调用
    :meth:`request` 会冻结停机时刻，后续重复调用不会顺延宽限时间。
    """

    def __init__(self, grace_seconds: float = 60.0) -> None:
        if grace_seconds < 0:
            raise ValueError("grace_seconds 不能为负数")
        self._grace_seconds = float(grace_seconds)
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._requested_at: float | None = None

    @property
    def grace_seconds(self) -> float:
        """在途任务允许的收尾宽限秒数。"""

        return self._grace_seconds

    def request(self) -> None:
        """请求停机；仅第一次调用会记录时间，幂等。"""

        with self._lock:
            if self._requested_at is None:
                self._requested_at = time.monotonic()
        self._event.set()

    def is_requested(self) -> bool:
        """是否已经请求停机。"""

        return self._event.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        """等待停机请求；返回是否已请求。"""

        return self._event.wait(timeout)

    def grace_remaining(self) -> float:
        """距优雅停机截止还剩多少秒；未请求时返回 ``inf``。"""

        with self._lock:
            if self._requested_at is None:
                return float("inf")
            elapsed = time.monotonic() - self._requested_at
        return max(0.0, self._grace_seconds - elapsed)


class _CancelState:
    """线程安全的取消原因：第一个触发者决定原因（shutdown / canceled / lease_lost）。"""

    def __init__(self, event: threading.Event) -> None:
        self.event = event
        self._lock = threading.Lock()
        self._reason: str | None = None

    @property
    def reason(self) -> str | None:
        with self._lock:
            return self._reason

    def trigger(self, reason: str) -> None:
        with self._lock:
            if self._reason is None:
                self._reason = reason
        self.event.set()


class _LeaseHeartbeat(threading.Thread):
    """后台续租线程：周期刷新 ``lease_until`` 并同步最新进度。"""

    def __init__(
        self,
        *,
        repository: Any,
        job: Job,
        worker_id: str,
        settings: Settings,
        cancel_state: _CancelState,
        progress_reader: Any,
    ) -> None:
        super().__init__(name=f"gis-heartbeat-{job.id}", daemon=True)
        self._repository = repository
        self._job = job
        self._worker_id = worker_id
        self._settings = settings
        self._cancel_state = cancel_state
        self._progress_reader = progress_reader
        self._stop_event = threading.Event()

    def stop(self) -> None:
        """请求心跳线程结束（唤醒其等待）。"""

        self._stop_event.set()

    def run(self) -> None:
        interval = self._settings.heartbeat_interval_seconds
        while not self._stop_event.wait(interval):
            progress = int(self._progress_reader())
            try:
                result = self._repository.renew_lease(
                    self._job.id,
                    worker_id=self._worker_id,
                    attempt=self._job.retry_count,
                    lease_ttl_seconds=self._settings.lease_ttl_seconds,
                    progress=progress,
                )
            except Exception as exc:  # 数据库短暂不可用时继续重试，租约到期由抢占条件兜底
                _LOGGER.warning(
                    "job.heartbeat_failed",
                    errorType=type(exc).__name__,
                    error=_short_error(exc),
                )
                continue
            if result == LeaseRenewal.RENEWED:
                _LOGGER.debug("job.heartbeat_renewed", progress=progress)
                continue
            if result == LeaseRenewal.CANCELED:
                _LOGGER.info("job.canceled_detected_by_heartbeat")
                self._cancel_state.trigger("canceled")
                return
            _LOGGER.warning("job.lease_lost_detected_by_heartbeat")
            self._cancel_state.trigger("lease_lost")
            return


def _short_error(exc: BaseException, limit: int = _SHORT_ERROR_LIMIT) -> str:
    """把异常压成单行短文本，避免日志被超长 stderr 淹没。"""

    text = " ".join(str(exc).split())
    if len(text) > limit:
        return text[:limit] + "…"
    return text


def _pick_trace(*candidates: str | None) -> str:
    """按优先级选择非空 traceId，全部缺失时返回 ``-``。"""

    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return "-"


class JobProcessor:
    """执行已抢占任务并维护租约、进度、重试与终态回写。

    所有重异常都会被转换为明确的 :class:`JobOutcome`，消费者线程不应因单个
    任务失败而退出。临时目录在 ``finally`` 中彻底删除。
    """

    def __init__(
        self,
        *,
        settings: Settings,
        repository: Any,
        storage: Any,
        registry: HandlerRegistry,
        metrics: Metrics,
        shutdown: ShutdownController,
    ) -> None:
        self._settings = settings
        self._repository = repository
        self._storage = storage
        self._registry = registry
        self._metrics = metrics
        self._shutdown = shutdown

    # ------------------------------------------------------------------
    # 入口：RabbitMQ 消息 / PG 抢占结果
    # ------------------------------------------------------------------
    def handle_message(
        self,
        message: JobMessage,
        *,
        queue: str,
        header_trace_id: str | None = None,
    ) -> JobOutcome:
        """处理一条 RabbitMQ 消息：绑定 trace 上下文、原子抢占并执行。

        优先级：消息头 ``X-Trace-Id`` > 消息体 ``traceId`` > 数据库中的 trace_id。
        """

        trace_id = _pick_trace(header_trace_id, message.trace_id)
        self._bind_context(
            trace_id=trace_id,
            job_id=message.job_id,
            job_type=message.job_type,
            dataset_id=message.dataset_id,
            queue=queue,
        )
        try:
            try:
                claim = self._repository.claim_job(
                    message.job_id,
                    worker_id=self._settings.worker_id,
                    max_retries=self._settings.max_retries,
                    lease_ttl_seconds=self._settings.lease_ttl_seconds,
                )
            except Exception as exc:
                # 抢占失败（例如数据库抖动）：让消息重入队，稍后重试。
                _LOGGER.warning(
                    "job.claim_failed",
                    errorType=type(exc).__name__,
                    error=_short_error(exc),
                )
                return JobOutcome.RETRY
            # 消息头与消息体都没有 traceId 时，回退到任务表中的 trace_id 并重新绑定上下文。
            if trace_id == "-" and claim.job is not None and claim.job.trace_id:
                trace_id = _pick_trace(claim.job.trace_id)
                self._bind_context(
                    trace_id=trace_id,
                    job_id=message.job_id,
                    job_type=message.job_type,
                    dataset_id=message.dataset_id,
                    queue=queue,
                )
            return self.handle_claim_result(claim, trace_id=trace_id)
        finally:
            self._clear_context()

    def process_claim(
        self,
        claim: ClaimResult,
        *,
        trace_id: str | None = None,
    ) -> JobOutcome:
        """处理 PG 轮询抢占结果；若为 CLAIMED 则绑定日志上下文并执行。"""

        if claim.outcome != ClaimOutcome.CLAIMED:
            return self.handle_claim_result(claim, trace_id=trace_id)
        job = claim.job
        dataset = claim.dataset
        if job is None or (dataset is None and not _allows_missing_dataset(job)):
            _LOGGER.error("job.claimed_without_payload")
            return JobOutcome.LOST
        effective_trace = _pick_trace(trace_id, job.trace_id)
        self._bind_context(
            trace_id=effective_trace,
            job_id=job.id,
            job_type=job.job_type,
            dataset_id=job.dataset_id,
            queue=job.queue,
        )
        try:
            return self._execute_claimed(job, dataset)
        finally:
            self._clear_context()

    def handle_claim_result(
        self,
        claim: ClaimResult,
        *,
        trace_id: str | None = None,
    ) -> JobOutcome:
        """把抢占结果映射为结果枚举；CLAIMED 时执行任务（调用方需已绑定上下文）。"""

        outcome = claim.outcome
        if outcome == ClaimOutcome.CLAIMED:
            if claim.job is None or (
                claim.dataset is None and not _allows_missing_dataset(claim.job)
            ):
                _LOGGER.error("job.claimed_without_payload")
                return JobOutcome.LOST
            # 对 RabbitMQ 入口，上下文已在 handle_message 绑定；PG 入口走 process_claim。
            return self._execute_claimed(claim.job, claim.dataset)
        if outcome == ClaimOutcome.TERMINAL:
            _LOGGER.info(
                "job.skipped_terminal",
                currentStatus=claim.current_status,
                jobType=claim.job_type,
            )
            return JobOutcome.SKIPPED
        if outcome == ClaimOutcome.MISSING:
            _LOGGER.warning("job.skipped_missing")
            return JobOutcome.SKIPPED
        if outcome == ClaimOutcome.BUSY:
            _LOGGER.info(
                "job.busy_retry_later",
                retryAfterSeconds=round(float(claim.retry_after_seconds), 3),
            )
            return JobOutcome.RETRY
        if outcome == ClaimOutcome.EXHAUSTED:
            job_type = claim.job_type or "unknown"
            self._metrics.record_outcome(job_type, JobOutcome.FAILED.value)
            _LOGGER.error("job.retry_already_exhausted", jobType=claim.job_type)
            return JobOutcome.FAILED
        # 理论上不可达；保守地让消息重入队。
        _LOGGER.warning("job.unknown_claim_outcome", outcome=str(outcome))
        return JobOutcome.RETRY

    # ------------------------------------------------------------------
    # 单次尝试执行
    # ------------------------------------------------------------------
    def _execute_claimed(self, job: Job, dataset: Dataset) -> JobOutcome:
        started = time.monotonic()
        self._metrics.job_started(job.queue)
        outcome = JobOutcome.RETRY
        try:
            if self._shutdown.is_requested():
                _LOGGER.info("job.released_before_start_due_to_shutdown")
                outcome = self._release_for_shutdown(job)
                return outcome
            try:
                outcome = self._run_attempt(job, dataset)
            except Exception as exc:  # 生命周期自身的意外异常也必须收敛为结果
                _LOGGER.exception(
                    "job.unhandled_attempt_error",
                    errorType=type(exc).__name__,
                    error=_short_error(exc),
                )
                outcome = self._record_failure(job, exc)
            return outcome
        finally:
            self._metrics.job_finished(job.queue)
            self._metrics.observe_duration(job.job_type, time.monotonic() - started)
            if outcome in (
                JobOutcome.SUCCEEDED,
                JobOutcome.FAILED,
                JobOutcome.CANCELED,
            ):
                self._metrics.record_outcome(job.job_type, outcome.value)
            _LOGGER.info(
                "job.attempt_finished",
                outcome=outcome.value,
                durationSeconds=round(time.monotonic() - started, 3),
            )

    def _run_attempt(self, job: Job, dataset: Dataset) -> JobOutcome:
        job_dir = self._prepare_job_dir(job.id)
        cancel_event = threading.Event()
        cancel_state = _CancelState(cancel_event)
        progress_lock = threading.Lock()
        progress_state = {"value": 0}
        done = threading.Event()
        heartbeat: _LeaseHeartbeat | None = None
        watchdog: threading.Thread | None = None

        def read_progress() -> int:
            with progress_lock:
                return int(progress_state["value"])

        def on_progress(percent: int) -> None:
            self._on_progress(job, percent, progress_state, progress_lock)

        try:
            try:
                handler = self._registry.get(job.job_type)
                ctx = JobContext(
                    job=job,
                    dataset=dataset,
                    settings=self._settings,
                    repository=self._repository,
                    storage=self._storage,
                    runner=GdalRunner(settings=self._settings, cancel_event=cancel_event),
                    job_dir=job_dir,
                    cancel_event=cancel_event,
                    progress_callback=on_progress,
                    _logger=get_logger(f"{__name__}.{job.job_type}"),
                )
                heartbeat = _LeaseHeartbeat(
                    repository=self._repository,
                    job=job,
                    worker_id=self._settings.worker_id,
                    settings=self._settings,
                    cancel_state=cancel_state,
                    progress_reader=read_progress,
                )
                heartbeat.start()
                watchdog = threading.Thread(
                    target=self._watch_grace,
                    args=(job, done, cancel_state),
                    name=f"gis-grace-{job.id}",
                    daemon=True,
                )
                watchdog.start()

                _LOGGER.info("job.started", jobType=job.job_type, queue=job.queue)
                update = handler.run(ctx)
                if not isinstance(update, DatasetUpdate):
                    raise HandlerError(
                        f"算子 {job.job_type!r} 返回了非 DatasetUpdate 结果: "
                        f"{type(update).__name__}"
                    )
                if _allows_missing_dataset(job) and not ctx.result_json.get("success"):
                    raise HandlerError(
                        f"工具箱算子 {job.job_type!r} 未通过 finalize_toolbox_job 写出结果摘要"
                    )
            except Exception as exc:
                return self._handle_attempt_exception(job, exc, cancel_state)

            _LOGGER.info("job.handler_completed", progress=read_progress())
            result_summary = (
                dict(ctx.result_json) if _allows_missing_dataset(job) and ctx.result_json else None
            )
            try:
                completed = self._repository.complete_job_success(
                    job.id,
                    worker_id=self._settings.worker_id,
                    attempt=job.retry_count,
                    dataset_update=update,
                    result_json=result_summary,
                )
            except Exception as exc:
                _LOGGER.exception(
                    "job.complete_record_failed",
                    errorType=type(exc).__name__,
                    error=_short_error(exc),
                )
                return self._record_failure(job, exc)
            if completed:
                _LOGGER.info("job.succeeded", jobType=job.job_type)
                return JobOutcome.SUCCEEDED
            _LOGGER.warning("job.ownership_lost_on_complete")
            return JobOutcome.LOST
        finally:
            done.set()
            if heartbeat is not None:
                heartbeat.stop()
                if heartbeat.ident is not None:
                    heartbeat.join(timeout=5.0)
                    if heartbeat.is_alive():  # pragma: no cover - 仅在数据库调用极端阻塞时
                        _LOGGER.warning("job.heartbeat_join_timeout", jobId=job.id)
            if watchdog is not None and watchdog.ident is not None:
                watchdog.join(timeout=2.0)
            self._cleanup_job_dir(job.id, job_dir)

    def _handle_attempt_exception(
        self,
        job: Job,
        exc: Exception,
        cancel_state: _CancelState,
    ) -> JobOutcome:
        """区分停机超时、外部取消、租约丢失与普通失败。"""

        reason = cancel_state.reason
        if (
            reason is None
            and self._shutdown.is_requested()
            and self._shutdown.grace_remaining() <= 0
        ):
            reason = "shutdown"
            cancel_state.trigger("shutdown")
        if reason == "shutdown":
            _LOGGER.info("job.aborted_for_shutdown", error=_short_error(exc))
            return self._release_for_shutdown(job)
        if reason == "canceled":
            _LOGGER.info("job.aborted_canceled", error=_short_error(exc))
            return JobOutcome.CANCELED
        if reason == "lease_lost":
            _LOGGER.warning("job.aborted_lease_lost", error=_short_error(exc))
            return JobOutcome.LOST
        _LOGGER.warning(
            "job.attempt_error",
            errorType=type(exc).__name__,
            error=_short_error(exc),
        )
        return self._record_failure(job, exc)

    def _watch_grace(
        self,
        job: Job,
        done: threading.Event,
        cancel_state: _CancelState,
    ) -> None:
        """看门狗：停机请求后等待宽限期，若任务仍未完成则触发取消并终止子进程。"""

        while not done.wait(0.1):
            if self._shutdown.is_requested():
                break
        if done.is_set():
            return
        remaining = self._shutdown.grace_remaining()
        if remaining > 0 and done.wait(remaining):
            return
        if done.is_set():
            return
        _LOGGER.warning(
            "job.grace_period_expired",
            jobId=job.id,
            gracefulShutdownSeconds=self._settings.graceful_shutdown_seconds,
        )
        cancel_state.trigger("shutdown")

    def _on_progress(
        self,
        job: Job,
        percent: int,
        progress_state: dict[str, int],
        lock: threading.Lock,
    ) -> None:
        """节流后的进度回调：仅接受 0-100 的单调递增值并立即持久化。"""

        try:
            value = int(percent)
        except (TypeError, ValueError):
            _LOGGER.warning("job.invalid_progress", progress=percent)
            return
        value = max(0, min(100, value))
        with lock:
            if value <= progress_state["value"]:
                return
            progress_state["value"] = value
        try:
            updated = self._repository.update_progress(
                job.id,
                worker_id=self._settings.worker_id,
                attempt=job.retry_count,
                progress=value,
            )
        except Exception as exc:
            _LOGGER.warning(
                "job.progress_update_failed",
                progress=value,
                errorType=type(exc).__name__,
                error=_short_error(exc),
            )
            return
        if not updated:
            # 可能已被取消或失去租约，由心跳线程/完成回写做最终判定。
            _LOGGER.debug("job.progress_update_rejected", progress=value)

    def _record_failure(self, job: Job, exc: BaseException) -> JobOutcome:
        """调用 Repository 回写失败并映射为 RETRY / FAILED / LOST。"""

        message = f"{type(exc).__name__}: {_short_error(exc, 1800)}"
        if not message.strip():
            message = type(exc).__name__
        try:
            result = self._repository.fail_job(
                job.id,
                worker_id=self._settings.worker_id,
                attempt=job.retry_count,
                error_message=message,
                max_retries=self._settings.max_retries,
                max_error_length=self._settings.error_message_max_length,
            )
        except Exception as db_exc:
            _LOGGER.exception(
                "job.fail_record_failed",
                errorType=type(db_exc).__name__,
                error=_short_error(db_exc),
            )
            return JobOutcome.RETRY
        if result == FailureOutcome.RETRY:
            _LOGGER.info(
                "job.failed_will_retry",
                retryCount=job.retry_count,
                maxRetries=self._settings.max_retries,
            )
            return JobOutcome.RETRY
        if result == FailureOutcome.EXHAUSTED:
            _LOGGER.error(
                "job.failed_final",
                retryCount=job.retry_count,
                maxRetries=self._settings.max_retries,
            )
            return JobOutcome.FAILED
        _LOGGER.warning("job.fail_record_lost_ownership")
        return JobOutcome.LOST

    def _release_for_shutdown(self, job: Job) -> JobOutcome:
        """停机宽限耗尽或尚未开始执行：释放租约回 pending 并回退本次重试计数。"""

        try:
            released = self._repository.release_for_shutdown(
                job.id,
                worker_id=self._settings.worker_id,
                attempt=job.retry_count,
            )
        except Exception as exc:
            _LOGGER.exception(
                "job.release_record_failed",
                errorType=type(exc).__name__,
                error=_short_error(exc),
            )
            # 返回 RETRY 让 RabbitMQ 重入队；PG 模式则等待租约过期后被重新抢占。
            return JobOutcome.RETRY
        if released:
            _LOGGER.info("job.released_for_shutdown", jobId=job.id)
            return JobOutcome.RELEASED
        _LOGGER.warning("job.release_failed_ownership", jobId=job.id)
        return JobOutcome.LOST

    # ------------------------------------------------------------------
    # 临时目录与日志上下文
    # ------------------------------------------------------------------
    def _prepare_job_dir(self, job_id: int) -> Path:
        """创建全新任务目录 ``{WORK_DIR}/job_{job_id}/``，先清理同名残留。"""

        root = Path(self._settings.work_dir).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        job_dir = root / f"job_{job_id}"
        if job_dir.exists():
            _LOGGER.warning("job.stale_dir_removed", jobId=job_id, path=str(job_dir))
            self._cleanup_job_dir(job_id, job_dir)
        job_dir.mkdir(parents=True, exist_ok=True)
        return job_dir

    def _cleanup_job_dir(self, job_id: int, job_dir: Path) -> None:
        """彻底删除任务临时目录；失败时有限重试并记录错误。"""

        for attempt in range(1, _CLEANUP_RETRIES + 1):
            try:
                if job_dir.exists():
                    shutil.rmtree(job_dir)
                return
            except OSError as exc:
                if attempt >= _CLEANUP_RETRIES:
                    _LOGGER.error(
                        "job.cleanup_failed",
                        jobId=job_id,
                        path=str(job_dir),
                        error=_short_error(exc),
                    )
                    return
                time.sleep(_CLEANUP_RETRY_DELAY_SECONDS * attempt)

    def _bind_context(
        self,
        *,
        trace_id: str,
        job_id: int,
        job_type: str,
        dataset_id: int,
        queue: str,
    ) -> None:
        bind_job_context(
            trace_id=trace_id,
            job_id=job_id,
            jobType=job_type,
            datasetId=dataset_id,
            queue=queue,
            workerId=self._settings.worker_id,
        )

    def _clear_context(self) -> None:
        clear_job_context(self._settings.service_name, workerId=self._settings.worker_id)

    def log_unregistered_job(self, job_type: str) -> None:
        """记录未注册算子（供消费者在异常情况下输出更明确的提示）。"""

        _LOGGER.warning("job.unknown_type", jobType=job_type)


__all__ = [
    "JobOutcome",
    "JobProcessor",
    "ShutdownController",
    "UnknownJobTypeError",
]
