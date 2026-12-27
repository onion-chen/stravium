"""测试公共工具：内存 Repository、FakeStorage、真实 GDAL 样本构造。"""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
import zipfile
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gis_processor.config import Settings
from gis_processor.handlers.base import HandlerRegistry, JobHandler
from gis_processor.models import (
    TERMINAL_JOB_STATUSES,
    ClaimOutcome,
    ClaimResult,
    Dataset,
    DatasetUpdate,
    FailureOutcome,
    Job,
    LeaseRenewal,
    VectorTableMetadata,
    spatial_table_name,
)
from gis_processor.storage.s3_client import (
    DirectoryUploadResult,
    StorageError,
    UploadCanceledError,
    validate_cog_key,
    validate_object_key,
)


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    """构造不依赖真实环境变量的测试配置。"""

    base: dict[str, Any] = {
        "service_name": "gis-processor-test",
        "log_level": "INFO",
        "worker_id": "test-worker",
        "metrics_port": 0,
        "queue_backend": "postgres",
        "worker_queues": "light,heavy",
        "worker_concurrency": 1,
        "pg_poll_interval_seconds": 0.02,
        "recovery_check_interval_seconds": 0.1,
        "rabbitmq_busy_retry_seconds": 0.02,
        "rabbitmq_busy_retry_max_seconds": 0.1,
        "rabbitmq_reconnect_delay_seconds": 0.05,
        "startup_retry_seconds": 0.02,
        "work_dir": tmp_path / "work",
        "max_retries": 3,
        "lease_ttl_seconds": 1.0,
        "heartbeat_interval_seconds": 0.1,
        "graceful_shutdown_seconds": 0.3,
        "task_timeout_seconds": 10.0,
        "error_message_max_length": 300,
        "max_zip_files": 50,
        "max_extract_bytes": 8 * 1024 * 1024,
        "gdal_command_poll_seconds": 0.02,
        "db_host": "127.0.0.1",
        "db_port": 5432,
        "db_name": "unit-test",
        "db_user": "unit",
        "db_password": "unit-secret",
        "db_sslmode": "prefer",
        "db_pool_min_size": 0,
        "db_pool_max_size": 2,
        "s3_endpoint_url": "http://127.0.0.1:9000",
        "s3_region": "us-east-1",
        "s3_access_key": "unit-key",
        "s3_secret_key": "unit-secret",
        "s3_raw_bucket": "gis-raw",
        "s3_cog_bucket": "gis-cog",
        "rabbitmq_host": "127.0.0.1",
        "rabbitmq_port": 5672,
        "rabbitmq_user": "guest",
        "rabbitmq_password": "guest",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


@dataclass
class _JobState:
    id: int
    dataset_id: int | None
    job_type: str
    queue: str
    status: str
    params_json: dict[str, Any]
    progress: int
    worker_id: str | None
    lease_until: float | None
    retry_count: int
    error_message: str | None
    trace_id: str | None
    created_at: float
    updated_at: float
    tenant_id: int | None = None
    started_at: float | None = None
    finished_at: float | None = None
    idempotency_key: str | None = None
    result_json: dict[str, Any] | None = None
    task_name: str | None = None
    output_dir: str | None = None

    @staticmethod
    def _as_datetime(value: float | None) -> datetime | None:
        return datetime.fromtimestamp(value, tz=UTC) if value is not None else None

    def to_job(self) -> Job:
        return Job(
            id=self.id,
            dataset_id=self.dataset_id,
            job_type=self.job_type,
            queue=self.queue,
            tenant_id=self.tenant_id,
            params_json=dict(self.params_json),
            status=self.status,
            progress=self.progress,
            worker_id=self.worker_id,
            lease_until=None,
            retry_count=self.retry_count,
            error_message=self.error_message,
            trace_id=self.trace_id,
            started_at=self._as_datetime(self.started_at),
            finished_at=self._as_datetime(self.finished_at),
            idempotency_key=self.idempotency_key,
            task_name=self.task_name,
            output_dir=self.output_dir,
            result_json=dict(self.result_json) if isinstance(self.result_json, dict) else {},
        )


@dataclass
class _DatasetState:
    id: int
    data_type: str
    raw_key: str
    name: str = "dataset"
    tenant_id: int | None = 0
    category: str | None = None
    cog_key: str | None = None
    table_name: str | None = None
    srid: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    center_lng: float | None = None
    center_lat: float | None = None
    center_alt: float | None = None
    meta_json: dict[str, Any] = field(default_factory=dict)
    status: str = "processing"
    updated_at: float = 0.0

    def to_dataset(self) -> Dataset:
        return Dataset(
            id=self.id,
            tenant_id=self.tenant_id,
            name=self.name,
            data_type=self.data_type,
            category=self.category,
            raw_key=self.raw_key,
            cog_key=self.cog_key,
            table_name=self.table_name,
            srid=self.srid,
            bbox=self.bbox,
            center_lng=self.center_lng,
            center_lat=self.center_lat,
            center_alt=self.center_alt,
            meta_json=dict(self.meta_json),
            status=self.status,
        )


class InMemoryRepository:
    """与 ``PostgresRepository`` 语义一致的内存替身，用于不依赖数据库的生命周期测试。"""

    def __init__(self) -> None:
        self.jobs: dict[int, _JobState] = {}
        self.datasets: dict[int, _DatasetState] = {}
        self.vector_metadata: dict[str, VectorTableMetadata] = {}
        self.vector_tables: set[str] = set()
        self.vector_features: dict[str, list[dict[str, Any]]] = {}
        self.buffer_calls: list[tuple[str, float, int]] = []
        self.simplify_calls: list[dict[str, Any]] = []
        self._lock = threading.RLock()

    # ---- 测试辅助 ----
    def add_dataset(
        self,
        dataset_id: int,
        *,
        data_type: str | None = None,
        category: str | None = None,
        raw_key: str | None = None,
        status: str = "processing",
        srid: int | None = None,
        cog_key: str | None = None,
        table_name: str | None = None,
        center_lng: float | None = None,
        center_lat: float | None = None,
        center_alt: float | None = None,
        bbox: tuple[float, float, float, float] | None = None,
        meta_json: dict[str, Any] | None = None,
    ) -> Dataset:
        with self._lock:
            if category is None and data_type is not None:
                category = {"vector": "vector", "raster": "imagery"}.get(data_type, data_type)
            if data_type is None:
                data_type = {
                    "vector": "vector",
                    "imagery": "raster",
                    "terrain": "raster",
                    "model_3d": "model_3d",
                    "three_model": "model_3d",
                    "gravity_field": "gravity_field",
                    "geology": "geology",
                }.get(category or "", "raster")
            state = _DatasetState(
                id=dataset_id,
                data_type=data_type,
                raw_key=raw_key or f"raw/{dataset_id}.bin",
                status=status,
                category=category,
                cog_key=cog_key,
                table_name=table_name,
                srid=srid,
                center_lng=center_lng,
                center_lat=center_lat,
                center_alt=center_alt,
                bbox=bbox,
                meta_json=dict(meta_json or {}),
            )
            self.datasets[dataset_id] = state
            return state.to_dataset()

    def add_job(
        self,
        job_id: int,
        *,
        dataset_id: int | None = None,
        job_type: str = "probe",
        queue: str = "light",
        status: str = "pending",
        retry_count: int = 0,
        trace_id: str | None = None,
        params_json: dict[str, Any] | None = None,
        task_name: str | None = None,
        output_dir: str | None = None,
    ) -> Job:
        with self._lock:
            now = time.time()
            state = _JobState(
                id=job_id,
                dataset_id=dataset_id,
                job_type=job_type,
                queue=queue,
                status=status,
                params_json=dict(params_json or {}),
                progress=0,
                worker_id=None,
                lease_until=None,
                retry_count=retry_count,
                error_message=None,
                trace_id=trace_id,
                created_at=now,
                updated_at=now,
                task_name=task_name,
                output_dir=output_dir,
            )
            self.jobs[job_id] = state
            return state.to_job()

    def job_result(self, job_id: int) -> dict[str, Any] | None:
        """返回内存任务最近写入的 result_json（测试辅助）。"""

        with self._lock:
            result = self.jobs[job_id].result_json
            return dict(result) if isinstance(result, dict) else result

    def job_state(self, job_id: int) -> Job:
        with self._lock:
            return self.jobs[job_id].to_job()

    def dataset_state(self, dataset_id: int) -> Dataset:
        with self._lock:
            return self.datasets[dataset_id].to_dataset()

    def expire_lease(self, job_id: int) -> None:
        with self._lock:
            self.jobs[job_id].lease_until = time.time() - 1.0

    def set_job_status(self, job_id: int, status: str) -> None:
        with self._lock:
            self.jobs[job_id].status = status
            self.jobs[job_id].updated_at = time.time()

    # ---- Repository 契约 ----
    def claim_job(
        self,
        job_id: int,
        *,
        worker_id: str,
        max_retries: int,
        lease_ttl_seconds: float,
    ) -> ClaimResult:
        with self._lock:
            state = self.jobs.get(job_id)
            if state is None:
                return ClaimResult(outcome=ClaimOutcome.MISSING)
            now = time.time()
            if state.status in TERMINAL_JOB_STATUSES:
                return ClaimResult(
                    outcome=ClaimOutcome.TERMINAL,
                    current_status=state.status,
                    job_type=state.job_type,
                )
            running_active = (
                state.status == "running"
                and state.lease_until is not None
                and state.lease_until >= now
            )
            if running_active:
                return ClaimResult(
                    outcome=ClaimOutcome.BUSY,
                    current_status=state.status,
                    job_type=state.job_type,
                    retry_after_seconds=max(0.0, (state.lease_until or now) - now),
                )
            claimable = state.status == "pending" or (
                state.status == "running" and (state.lease_until is None or state.lease_until < now)
            )
            if not claimable:
                return ClaimResult(
                    outcome=ClaimOutcome.TERMINAL,
                    current_status=state.status,
                    job_type=state.job_type,
                )
            if state.retry_count >= max_retries:
                self._mark_exhausted(state, now)
                return ClaimResult(
                    outcome=ClaimOutcome.EXHAUSTED,
                    current_status="failed",
                    job_type=state.job_type,
                )
            dataset = self.datasets.get(state.dataset_id) if state.dataset_id is not None else None
            state.status = "running"
            state.worker_id = worker_id
            state.lease_until = now + lease_ttl_seconds
            state.retry_count += 1
            state.progress = 0
            state.error_message = None
            state.started_at = state.started_at or now
            state.finished_at = None
            state.updated_at = now
            if state.dataset_id is None:
                if str(state.job_type).startswith("toolbox_"):
                    return ClaimResult(
                        outcome=ClaimOutcome.CLAIMED,
                        job=state.to_job(),
                        dataset=None,
                    )
                state.status = "failed"
                state.lease_until = None
                state.error_message = "dataset not found for job"
                state.finished_at = now
                return ClaimResult(
                    outcome=ClaimOutcome.EXHAUSTED,
                    current_status="failed",
                    job_type=state.job_type,
                )
            if dataset is None:
                state.status = "failed"
                state.lease_until = None
                state.error_message = "dataset not found for job"
                state.finished_at = now
                return ClaimResult(
                    outcome=ClaimOutcome.EXHAUSTED,
                    current_status="failed",
                    job_type=state.job_type,
                )
            return ClaimResult(
                outcome=ClaimOutcome.CLAIMED,
                job=state.to_job(),
                dataset=dataset.to_dataset(),
            )

    def claim_next_job(
        self,
        *,
        worker_id: str,
        queues: list[str],
        max_retries: int,
        lease_ttl_seconds: float,
    ) -> ClaimResult | None:
        with self._lock:
            now = time.time()
            ordered = sorted(self.jobs.values(), key=lambda item: (item.created_at, item.id))
            for state in ordered:
                if state.queue not in queues:
                    continue
                expired_running = state.status == "running" and (
                    state.lease_until is None or state.lease_until < now
                )
                if state.status != "pending" and not expired_running:
                    continue
                if state.retry_count >= max_retries:
                    continue
                dataset = (
                    self.datasets.get(state.dataset_id) if state.dataset_id is not None else None
                )
                state.status = "running"
                state.worker_id = worker_id
                state.lease_until = now + lease_ttl_seconds
                state.retry_count += 1
                state.progress = 0
                state.error_message = None
                state.started_at = state.started_at or now
                state.finished_at = None
                state.updated_at = now
                if state.dataset_id is None and str(state.job_type).startswith("toolbox_"):
                    return ClaimResult(
                        outcome=ClaimOutcome.CLAIMED,
                        job=state.to_job(),
                        dataset=None,
                    )
                if dataset is None:
                    state.status = "failed"
                    state.lease_until = None
                    state.finished_at = now
                    continue
                return ClaimResult(
                    outcome=ClaimOutcome.CLAIMED,
                    job=state.to_job(),
                    dataset=dataset.to_dataset(),
                )
            return None

    def fail_exhausted_jobs(self, *, queues: list[str], max_retries: int) -> int:
        with self._lock:
            now = time.time()
            count = 0
            for state in self.jobs.values():
                if state.queue not in queues or state.status not in ("pending", "running"):
                    continue
                if state.retry_count < max_retries:
                    continue
                expired = state.status == "pending" or (
                    state.lease_until is None or state.lease_until < now
                )
                if expired:
                    self._mark_exhausted(state, now)
                    count += 1
            return count

    def renew_lease(
        self,
        job_id: int,
        *,
        worker_id: str,
        attempt: int,
        lease_ttl_seconds: float,
        progress: int | None = None,
    ) -> LeaseRenewal:
        with self._lock:
            state = self.jobs.get(job_id)
            if state is None:
                return LeaseRenewal.LOST
            if (
                state.status == "running"
                and state.worker_id == worker_id
                and state.retry_count == attempt
            ):
                now = time.time()
                state.lease_until = now + lease_ttl_seconds
                if progress is not None:
                    state.progress = max(state.progress, progress)
                state.updated_at = now
                return LeaseRenewal.RENEWED
            if state.status == "canceled":
                return LeaseRenewal.CANCELED
            return LeaseRenewal.LOST

    def update_progress(
        self,
        job_id: int,
        *,
        worker_id: str,
        attempt: int,
        progress: int,
    ) -> bool:
        with self._lock:
            state = self.jobs.get(job_id)
            if state is None:
                return False
            if (
                state.status == "running"
                and state.worker_id == worker_id
                and state.retry_count == attempt
            ):
                state.progress = max(state.progress, progress)
                state.updated_at = time.time()
                return True
            return False

    def complete_job_success(
        self,
        job_id: int,
        *,
        worker_id: str,
        attempt: int,
        dataset_update: DatasetUpdate,
        result_json: dict[str, Any] | None = None,
    ) -> bool:
        with self._lock:
            state = self.jobs.get(job_id)
            if state is None or not self._owns(state, worker_id, attempt):
                return False
            state.status = "succeeded"
            state.progress = 100
            state.error_message = None
            state.lease_until = None
            state.started_at = state.started_at or time.time()
            state.finished_at = time.time()
            state.updated_at = time.time()
            if result_json is not None:
                state.result_json = dict(result_json)
            job_type = str(state.job_type)
            if job_type.startswith("toolbox_"):
                params = state.params_json
                if params.get("registerAsDataset") is True:
                    target_id = params.get("targetDatasetId")
                    if isinstance(target_id, bool) or not isinstance(target_id, int):
                        raise RuntimeError("toolbox 任务缺少合法 targetDatasetId")
                    dataset = self.datasets.get(target_id)
                    if dataset is None:
                        raise RuntimeError("dataset not found for job")
                    self._apply_dataset_update(dataset, dataset_update)
                return True
            dataset = self.datasets.get(state.dataset_id) if state.dataset_id is not None else None
            if dataset is None:
                raise RuntimeError("dataset not found for job")
            self._apply_dataset_update(dataset, dataset_update)
            return True

    def fail_job(
        self,
        job_id: int,
        *,
        worker_id: str,
        attempt: int,
        error_message: str | None,
        max_retries: int,
        max_error_length: int = 2000,
    ) -> FailureOutcome:
        with self._lock:
            state = self.jobs.get(job_id)
            if state is None or not self._owns(state, worker_id, attempt):
                return FailureOutcome.LOST
            message = (error_message or "").strip() or "unknown error"
            message = message[:max_error_length]
            now = time.time()
            if attempt >= max_retries:
                state.status = "failed"
                state.error_message = message
                state.lease_until = None
                state.finished_at = now
                state.updated_at = now
                dataset_id = state.dataset_id
                job_type = str(state.job_type)
                if job_type.startswith("toolbox_"):
                    params = state.params_json
                    target_id = (
                        params.get("targetDatasetId")
                        if params.get("registerAsDataset") is True
                        else None
                    )
                    dataset_id = (
                        target_id
                        if isinstance(target_id, int) and not isinstance(target_id, bool)
                        else None
                    )
                dataset = self.datasets.get(dataset_id) if dataset_id is not None else None
                if dataset is not None:
                    dataset.status = "failed"
                    if job_type.startswith("toolbox_"):
                        dataset.meta_json["toolboxError"] = message
                    dataset.updated_at = now
                return FailureOutcome.EXHAUSTED
            state.status = "pending"
            state.worker_id = None
            state.lease_until = None
            state.progress = 0
            state.error_message = message
            state.finished_at = None
            state.updated_at = now
            return FailureOutcome.RETRY

    def release_for_shutdown(
        self,
        job_id: int,
        *,
        worker_id: str,
        attempt: int,
    ) -> bool:
        with self._lock:
            state = self.jobs.get(job_id)
            if state is None or not self._owns(state, worker_id, attempt):
                return False
            state.status = "pending"
            state.worker_id = None
            state.lease_until = None
            state.progress = 0
            state.error_message = None
            state.finished_at = None
            state.retry_count = max(0, state.retry_count - 1)
            state.updated_at = time.time()
            return True

    def get_vector_table_metadata(self, table_name: str) -> VectorTableMetadata:
        with self._lock:
            if table_name not in self.vector_metadata:
                raise RuntimeError(f"未配置表元数据: {table_name}")
            return self.vector_metadata[table_name]

    def get_dataset(self, dataset_id: int) -> Dataset | None:
        with self._lock:
            state = self.datasets.get(dataset_id)
            return state.to_dataset() if state is not None else None

    def export_vector_features(self, table_name: str) -> list[dict[str, Any]]:
        with self._lock:
            if table_name not in self.vector_features:
                raise RuntimeError(f"未配置矢量要素导出: {table_name}")
            return [dict(item) for item in self.vector_features[table_name]]

    def vector_table_exists(self, table_name: str) -> bool:
        with self._lock:
            return table_name in self.vector_tables or table_name in self.vector_metadata

    def buffer_vector_table(
        self,
        table_name: str,
        *,
        distance_meters: float,
        segments: int = 8,
    ) -> None:
        with self._lock:
            if table_name not in self.vector_tables and table_name not in self.vector_metadata:
                raise RuntimeError(f"PostGIS 表 {table_name} 不存在，无法执行 buffer")
            self.buffer_calls.append((table_name, float(distance_meters), int(segments)))

    def simplify_vector_table(
        self,
        source_table: str,
        target_table: str,
        *,
        tolerance: float,
        preserve_topology: bool = True,
    ) -> None:
        with self._lock:
            if source_table not in self.vector_tables and source_table not in self.vector_metadata:
                raise RuntimeError(f"PostGIS 表 {source_table} 不存在，无法执行 simplify")
            self.simplify_calls.append(
                {
                    "source_table": source_table,
                    "target_table": target_table,
                    "tolerance": float(tolerance),
                    "preserve_topology": bool(preserve_topology),
                }
            )
            self.vector_tables.add(target_table)
            if source_table in self.vector_metadata and target_table not in self.vector_metadata:
                self.vector_metadata[target_table] = self.vector_metadata[source_table]

    # ---- 内部 ----
    @staticmethod
    def _owns(state: _JobState, worker_id: str, attempt: int) -> bool:
        return (
            state.status == "running"
            and state.worker_id == worker_id
            and state.retry_count == attempt
        )

    def _mark_exhausted(self, state: _JobState, now: float) -> None:
        state.status = "failed"
        state.error_message = state.error_message or "retry limit exceeded"
        state.lease_until = None
        state.finished_at = now
        state.updated_at = now
        dataset_id = state.dataset_id
        if str(state.job_type).startswith("toolbox_"):
            params = state.params_json
            if params.get("registerAsDataset") is True:
                target_id = params.get("targetDatasetId")
                dataset_id = (
                    target_id
                    if isinstance(target_id, int) and not isinstance(target_id, bool)
                    else None
                )
            else:
                dataset_id = None
        dataset = self.datasets.get(dataset_id) if dataset_id is not None else None
        if dataset is not None:
            dataset.status = "failed"
            if str(state.job_type).startswith("toolbox_"):
                dataset.meta_json["toolboxError"] = state.error_message
            dataset.updated_at = now

    def _apply_dataset_update(self, dataset: _DatasetState, update: DatasetUpdate) -> None:
        if update.status is not None:
            dataset.status = update.status
        if update.table_name is not None:
            if update.table_name != spatial_table_name(dataset.id):
                raise ValueError("非法表名")
            dataset.table_name = update.table_name
        allowed_artifacts = {
            f"cog/{dataset.id}.tif",
            f"terrain/{dataset.id}",
            f"models/{dataset.id}/tileset.json",
            f"models/{dataset.id}/model.glb",
            f"models/{dataset.id}/model.gltf",
            f"models/{dataset.id}/model.obj",
            f"tiles/{dataset.id}",
            f"gravity/{dataset.id}/manifest.json",
            f"geology/{dataset.id}",
        }
        effective_artifact = update.artifact_key
        if update.cog_key is not None:
            if update.cog_key != f"cog/{dataset.id}.tif":
                raise ValueError("非法 cog_key")
            if effective_artifact is not None and effective_artifact != update.cog_key:
                raise ValueError("cog_key 与 artifact_key 不一致")
            effective_artifact = update.cog_key
        if effective_artifact is not None:
            three_prefix = f"three/{dataset.id}/"
            three_ok = (
                effective_artifact.startswith(three_prefix)
                and len(effective_artifact) > len(three_prefix)
                and ".." not in effective_artifact.split("/")
                and "\\" not in effective_artifact
            )
            toolbox_prefix = f"toolbox/{dataset.id}/"
            toolbox_ok = effective_artifact == f"toolbox/{dataset.id}" or (
                effective_artifact.startswith(toolbox_prefix)
                and len(effective_artifact) > len(toolbox_prefix)
                and ".." not in effective_artifact.split("/")
                and "\\" not in effective_artifact
                and not effective_artifact.endswith("/")
            )
            if effective_artifact not in allowed_artifacts and not three_ok and not toolbox_ok:
                raise ValueError("非法 artifact_key")
            dataset.cog_key = effective_artifact
        if update.srid is not None:
            dataset.srid = update.srid
        if update.bbox is not None:
            dataset.bbox = tuple(update.bbox)  # type: ignore[assignment]
        if update.center_lng is not None:
            dataset.center_lng = float(update.center_lng)
        if update.center_lat is not None:
            dataset.center_lat = float(update.center_lat)
        if update.center_alt is not None:
            dataset.center_alt = float(update.center_alt)
        if update.meta_json is not None:
            dataset.meta_json.update(update.meta_json)


class FakeStorage:
    """内存对象存储替身：raw 读取本地样本，COG 上传记录字节内容。"""

    def __init__(self, raw_files: dict[str, Path] | None = None) -> None:
        self.raw_files: dict[str, Path] = dict(raw_files or {})
        self.cog_files: dict[str, Path] = {}
        self.uploaded: dict[str, bytes] = {}
        self.download_requests: list[str] = []
        self.cog_download_requests: list[str] = []
        self.upload_requests: list[tuple[str, int]] = []
        self.directory_upload_calls: list[dict[str, Any]] = []
        self.directory_uploads: dict[tuple[str, str], bytes] = {}
        self.upload_error: Exception | None = None
        self.download_error: Exception | None = None
        self._lock = threading.Lock()

    def download_raw(self, key: str, destination: Path | str) -> Path:
        validate_object_key(key)
        with self._lock:
            self.download_requests.append(key)
        if self.download_error is not None:
            raise self.download_error
        source = self.raw_files.get(key)
        if source is None:
            raise StorageError(f"raw 对象不存在: {key}")
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        return target

    def upload_cog(self, key: str, source: Path | str, *, dataset_id: int) -> str:
        validate_cog_key(key, dataset_id)
        if self.upload_error is not None:
            raise self.upload_error
        data = Path(source).read_bytes()
        with self._lock:
            self.uploaded[key] = data
            self.upload_requests.append((key, len(data)))
        return key

    def download_cog(self, key: str, destination: Path | str) -> Path:
        validate_object_key(key)
        with self._lock:
            self.cog_download_requests.append(key)
        if self.download_error is not None:
            raise self.download_error
        source = self.cog_files.get(key)
        if source is None:
            raise StorageError(f"COG 对象不存在: {key}")
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        return target

    def seed_object(self, bucket: str, key: str, data: bytes | Path) -> None:
        """写入内存对象存储（测试辅助）。"""

        validate_object_key(key)
        payload = data.read_bytes() if isinstance(data, Path) else bytes(data)
        with self._lock:
            self.directory_uploads[(bucket, key)] = payload

    def download_object(
        self,
        bucket: str,
        key: str,
        destination: Path | str,
        *,
        label: str = "对象",
    ) -> Path:
        validate_object_key(key)
        with self._lock:
            data = self.directory_uploads.get((bucket, key))
        if data is None:
            raise StorageError(f"{label}不存在: {bucket}/{key}")
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def download_prefix(
        self,
        bucket: str,
        prefix: str,
        destination_dir: Path | str,
        *,
        label: str = "对象目录",
        max_files: int = 100_000,
    ) -> list[Path]:
        safe_prefix = validate_object_key(prefix.strip().rstrip("/"))
        with self._lock:
            items = sorted(
                (key, data)
                for (item_bucket, key), data in self.directory_uploads.items()
                if item_bucket == bucket and key.startswith(f"{safe_prefix}/")
            )
        if not items:
            raise StorageError(f"{label}不存在: {bucket}/{safe_prefix}")
        if len(items) > max_files:
            raise StorageError(f"对象数量超过上限 {max_files}")
        root = Path(destination_dir)
        root.mkdir(parents=True, exist_ok=True)
        root_resolved = root.resolve()
        downloaded: list[Path] = []
        for key, data in items:
            relative = key[len(safe_prefix) + 1 :]
            validate_object_key(relative)
            target = (root / relative).resolve()
            if not target.is_relative_to(root_resolved):
                raise StorageError(f"对象 Key 越出下载目录根: {key}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            downloaded.append(target)
        return downloaded

    def upload_directory(
        self,
        bucket: str,
        prefix: str,
        local_dir: Path | str,
        *,
        progress_callback: Any = None,
        cancel_check: Any = None,
        max_concurrency: int | None = None,
    ) -> DirectoryUploadResult:
        del max_concurrency
        root = Path(local_dir)
        normalized_prefix = prefix.rstrip("/")
        validate_object_key(normalized_prefix)
        if cancel_check is not None and cancel_check():
            raise UploadCanceledError("目录批量上传已取消")
        files = sorted(path for path in root.rglob("*") if path.is_file())
        total = len(files)
        if progress_callback is not None:
            progress_callback(0, total)
        keys: list[str] = []
        for index, path in enumerate(files, start=1):
            if cancel_check is not None and cancel_check():
                raise UploadCanceledError("目录批量上传已取消")
            relative = path.relative_to(root).as_posix()
            key = f"{normalized_prefix}/{relative}"
            validate_object_key(key)
            data = path.read_bytes()
            with self._lock:
                self.directory_uploads[(bucket, key)] = data
                self.uploaded[key] = data
            keys.append(key)
            if progress_callback is not None:
                progress_callback(index, total)
        call = {
            "bucket": bucket,
            "prefix": normalized_prefix,
            "local_dir": root,
            "keys": keys,
        }
        with self._lock:
            self.directory_upload_calls.append(call)
        return DirectoryUploadResult(
            bucket=bucket,
            prefix=normalized_prefix,
            file_count=total,
            total_bytes=sum(len(self.directory_uploads[(bucket, key)]) for key in keys),
            uploaded_keys=tuple(keys),
        )


class RecordingHandler(JobHandler):
    """可编程测试算子：记录调用、模拟成功/失败/阻塞/取消。"""

    def __init__(
        self,
        job_type: str = "probe",
        *,
        result: DatasetUpdate | None = None,
        error: Exception | None = None,
        progress_steps: tuple[int, ...] = (),
        started: threading.Event | None = None,
        block_event: threading.Event | None = None,
        release_event: threading.Event | None = None,
        honor_cancel: bool = False,
        cleanup_probe: Path | None = None,
    ) -> None:
        self.job_type = job_type
        self.result = result or DatasetUpdate(status="ready")
        self.error = error
        self.progress_steps = progress_steps
        self.started = started or threading.Event()
        self.block_event = block_event
        self.release_event = release_event
        self.honor_cancel = honor_cancel
        self.cleanup_probe = cleanup_probe
        self.calls: list[int] = []
        self.job_dirs: list[Path] = []
        self.contexts: list[dict[str, Any]] = []
        self.observed_subdirs: list[tuple[bool, bool, bool]] = []

    def run(self, ctx: Any) -> DatasetUpdate:
        from structlog.contextvars import get_contextvars

        self.calls.append(ctx.job.id)
        self.job_dirs.append(ctx.job_dir)
        self.contexts.append(dict(get_contextvars()))
        self.observed_subdirs.append(
            (ctx.input_dir.is_dir(), ctx.scratch_dir.is_dir(), ctx.output_dir.is_dir())
        )
        (ctx.scratch_dir / "marker.tmp").write_text("temporary", encoding="utf-8")
        for value in self.progress_steps:
            ctx.report_progress(value)
        self.started.set()
        if self.block_event is not None:
            self.block_event.wait(timeout=10)
        if self.release_event is not None:
            while not self.release_event.wait(0.02):
                if self.honor_cancel and ctx.cancel_event.is_set():
                    from gis_processor.handlers.base import TaskCanceledError

                    raise TaskCanceledError("test handler canceled")
        if self.error is not None:
            raise self.error
        return replace(self.result)


def build_registry(*handlers: JobHandler) -> HandlerRegistry:
    registry = HandlerRegistry()
    for handler in handlers:
        registry.register(handler)
    return registry


# ----------------------------------------------------------------------
# 真实 GDAL 样本构造
# ----------------------------------------------------------------------
SAMPLE_GEOJSON_4326 = {
    "type": "FeatureCollection",
    "name": "cities",
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "Alpha", "pop": 10},
            "geometry": {"type": "Point", "coordinates": [116.0, 39.0]},
        },
        {
            "type": "Feature",
            "properties": {"name": "Beta", "pop": 20},
            "geometry": {"type": "Point", "coordinates": [117.0, 40.0]},
        },
    ],
}

SAMPLE_GEOJSON_3857 = {
    "type": "FeatureCollection",
    "name": "cities",
    "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::3857"}},
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "Alpha", "pop": 10},
            "geometry": {"type": "Point", "coordinates": [11131949.08, 3503549.13]},
        },
        {
            "type": "Feature",
            "properties": {"name": "Beta", "pop": 20},
            "geometry": {"type": "Point", "coordinates": [11688546.53, 4163881.14]},
        },
    ],
}


def run_gdal_tool(bin_dir: Path, args: list[str], *, timeout: float = 90.0) -> str:
    """运行真实 GDAL 工具（测试样本构造与断言使用，与生产 GdalRunner 独立）。"""

    executable = bin_dir / (
        args[0] + (".exe" if Path(bin_dir).name and not args[0].endswith(".exe") else "")
    )
    if not executable.is_file():
        # Linux 容器内无 .exe 后缀
        executable = bin_dir / args[0]
    completed = subprocess.run(
        [str(executable), *args[1:]],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"{args[0]} 失败（exit={completed.returncode}）: {completed.stderr[-1000:]}"
        )
    return completed.stdout


def create_geotiff(
    bin_dir: Path,
    path: Path,
    *,
    width: int = 32,
    height: int = 32,
    epsg: int | None = 4326,
    bounds: tuple[float, float, float, float] = (116.0, 40.0, 117.0, 39.0),
    bands: int = 1,
) -> Path:
    """用真实 ``gdal_create`` 生成小 GeoTIFF；``bounds`` 为 (minx, maxy, maxx, miny)。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    args = [
        "gdal_create",
        "-of",
        "GTiff",
        "-outsize",
        str(width),
        str(height),
        "-bands",
        str(bands),
        "-ot",
        "Byte",
    ]
    if epsg is not None:
        args += ["-a_srs", f"EPSG:{epsg}"]
        args += ["-a_ullr", *(str(value) for value in bounds)]
    args.append(str(path))
    run_gdal_tool(bin_dir, args)
    return path


def write_geojson(path: Path, payload: dict[str, Any]) -> Path:
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def create_shapefile_zip(bin_dir: Path, geojson_path: Path, zip_path: Path) -> Path:
    """把 4326 GeoJSON 转为 Shapefile（含 .prj）并打 zip 包。"""

    work = zip_path.parent / zip_path.stem
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    shp = work / "cities.shp"
    run_gdal_tool(bin_dir, ["ogr2ogr", "-f", "ESRI Shapefile", str(shp), str(geojson_path)])
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for member in sorted(work.iterdir()):
            zf.write(member, arcname=f"cities/{member.name}")
    return zip_path
