"""PostgreSQL Repository：任务抢占、租约、进度、终态回写与数据集元数据更新。

所有时间判断都使用数据库的 ``now()``，避免多个 Worker 节点之间的时钟漂移；
Job 的主键、队列名及查询条件全部使用参数化 SQL，空间表名只允许白名单格式。
"""

from __future__ import annotations

import json
import math
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from gis_processor.config import Settings
from gis_processor.logging_setup import get_logger
from gis_processor.models import (
    TERMINAL_JOB_STATUSES,
    ClaimOutcome,
    ClaimResult,
    Dataset,
    DatasetUpdate,
    FailureOutcome,
    Job,
    JobStatus,
    LeaseRenewal,
    VectorTableMetadata,
    spatial_table_name,
    validate_spatial_table_name,
)

_LOGGER = get_logger(__name__)

_JOB_BASE_COLUMNS: tuple[str, ...] = (
    "id",
    "tenant_id",
    "dataset_id",
    "job_type",
    "queue",
    "params_json",
    "status",
    "progress",
    "worker_id",
    "lease_until",
    "retry_count",
    "error_message",
    "trace_id",
    "started_at",
    "finished_at",
    "idempotency_key",
    "created_at",
    "updated_at",
)
_DATASET_STATUSES = frozenset({"processing", "ready", "failed"})
_RETRY_EXHAUSTED_MESSAGE = "retry limit exceeded"
_MISSING_DATASET_MESSAGE = "dataset not found for job"
_UNIFIED_CATEGORY_TO_DATA_TYPE: dict[str, str] = {
    "vector": "vector",
    "imagery": "raster",
    "terrain": "raster",
    "model_3d": "model_3d",
    "three_model": "model_3d",
    "gravity_field": "gravity_field",
    "geology": "geology",
}
_CENTER_COLUMNS: tuple[str, ...] = ("center_lng", "center_lat", "center_alt")


@dataclass(frozen=True, slots=True)
class _DatasetLayout:
    """``gis_datasets`` 实际列布局（兼容旧契约与统一资产目录两种迁移版本）。

    - 旧契约（任务书）：``data_type`` + ``cog_key``；
    - 当前控制面统一资产目录：``category`` + ``artifact_key``。
    """

    select_expr: str
    data_type_column: str
    cog_key_column: str | None
    center_columns: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class _JobLayout:
    """``gis_jobs`` 实际列布局（兼容 V11 之前没有 task_name/output_dir/result_json 的旧库）。"""

    columns: str
    columns_j: str
    has_task_name: bool
    has_output_dir: bool
    has_result_json: bool


def _normalise_data_type(value: Any) -> str | None:
    """把库内类型/类别值归一化为算子使用的 ``vector`` / ``raster``。"""

    if value is None:
        return None
    text = str(value)
    return _UNIFIED_CATEGORY_TO_DATA_TYPE.get(text, text)


def _coerce_params(raw: Any) -> dict[str, Any]:
    """把 ``params_json`` 归一化为 dict（兼容 jsonb 已解析或字符串两种形态）。"""

    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return dict(parsed) if isinstance(parsed, Mapping) else {}
    return {}


def _is_toolbox_job_type(job_type: Any) -> bool:
    return isinstance(job_type, str) and job_type.startswith("toolbox_")


def _toolbox_target_dataset_id(
    job_type: Any,
    params: Any,
    *,
    strict: bool = False,
) -> int | None:
    """解析工具箱任务注册的目标数据集 ID。

    ``toolbox_*`` 任务的 ``gis_jobs.dataset_id`` 在 dataset 输入且不注册时指向
    源数据集，绝不能把它当回写目标；只有 ``registerAsDataset=true`` 且携带
    合法 ``targetDatasetId`` 时才允许更新派生数据集。
    """

    if not _is_toolbox_job_type(job_type):
        return None
    parsed = _coerce_params(params)
    if parsed.get("registerAsDataset") is not True:
        return None
    target = parsed.get("targetDatasetId")
    if isinstance(target, bool) or not isinstance(target, int) or target <= 0:
        if strict:
            raise RepositoryError(
                "toolbox 任务声明 registerAsDataset=true 但缺少合法 targetDatasetId"
            )
        return None
    return int(target)


class RepositoryError(RuntimeError):
    """Repository 的不可恢复数据错误。"""


def _job_from_row(row: Mapping[str, Any]) -> Job:
    params = row.get("params_json")
    return Job(
        id=int(row["id"]),
        dataset_id=(int(row["dataset_id"]) if row.get("dataset_id") is not None else None),
        job_type=str(row["job_type"]),
        queue=str(row["queue"]),
        tenant_id=row.get("tenant_id"),
        params_json=dict(params) if isinstance(params, Mapping) else {},
        status=str(row["status"]),
        progress=int(row.get("progress") or 0),
        worker_id=row.get("worker_id"),
        lease_until=row.get("lease_until"),
        retry_count=int(row.get("retry_count") or 0),
        error_message=row.get("error_message"),
        trace_id=row.get("trace_id"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
        started_at=row.get("started_at"),
        finished_at=row.get("finished_at"),
        idempotency_key=row.get("idempotency_key"),
        task_name=row.get("task_name"),
        output_dir=row.get("output_dir"),
        result_json=(
            dict(row.get("result_json")) if isinstance(row.get("result_json"), Mapping) else {}
        ),
    )


def _dataset_from_row(row: Mapping[str, Any]) -> Dataset:
    raw_bbox = row.get("bbox")
    bbox: tuple[float, float, float, float] | None = None
    if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
        bbox = (float(raw_bbox[0]), float(raw_bbox[1]), float(raw_bbox[2]), float(raw_bbox[3]))
    raw_meta = row.get("meta_json")

    def _optional_float(key: str) -> float | None:
        value = row.get(key)
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    raw_category = row.get("category")
    category = str(raw_category) if raw_category is not None else None
    return Dataset(
        id=int(row["id"]),
        tenant_id=row.get("tenant_id"),
        name=row.get("name"),
        data_type=_normalise_data_type(row.get("data_type")),
        category=category,
        raw_key=row.get("raw_key"),
        cog_key=row.get("cog_key"),
        table_name=row.get("table_name"),
        srid=int(row["srid"]) if row.get("srid") is not None else None,
        bbox=bbox,
        center_lng=_optional_float("center_lng"),
        center_lat=_optional_float("center_lat"),
        center_alt=_optional_float("center_alt"),
        meta_json=dict(raw_meta) if isinstance(raw_meta, Mapping) else {},
        status=row.get("status"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
    )


def _truncate_error(message: str | None, max_length: int) -> str:
    """把错误消息截断到指定字符数，永不返回空串。"""

    text = (message or "").strip() or "unknown error"
    if len(text) <= max_length:
        return text
    return text[:max_length]


def _validate_int_id(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} 必须是正整数")
    return value


def _validate_progress(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise ValueError("progress 必须是 0-100 的整数")
    return value


class PostgresRepository:
    """封装 gis_jobs / gis_datasets 的全部读写逻辑。

    一个实例可在多线程中使用：每次操作都从 ``psycopg_pool.ConnectionPool``
    借出独立连接，事务只覆盖单次短操作，绝不在事务中执行 GDAL。
    """

    def __init__(self, settings: Settings, *, pool: ConnectionPool | None = None) -> None:
        self._settings = settings
        self._owns_pool = pool is None
        self._layout: _DatasetLayout | None = None
        self._layout_lock = threading.Lock()
        self._job_layout_cache: _JobLayout | None = None
        self._job_layout_lock = threading.Lock()
        if pool is not None:
            self._pool = pool
            return
        conninfo = make_conninfo(
            host=settings.db_host,
            port=settings.db_port,
            dbname=settings.db_name,
            user=settings.db_user,
            password=settings.db_password.get_secret_value(),
            sslmode=settings.db_sslmode,
            connect_timeout=settings.db_connect_timeout_seconds,
            application_name=settings.service_name,
        )
        self._pool = ConnectionPool(
            conninfo=conninfo,
            kwargs={"row_factory": dict_row},
            min_size=settings.db_pool_min_size,
            max_size=settings.db_pool_max_size,
            open=False,
            timeout=settings.db_connect_timeout_seconds,
            name="gis-processor",
        )

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def open(self) -> None:
        """打开连接池（不会阻塞等待数据库立刻可用，首次操作时再连接）。"""

        self._pool.open(wait=False)

    def close(self) -> None:
        """关闭连接池，重复调用安全。"""

        with suppress(Exception):
            self._pool.close()

    def ping(self) -> bool:
        """执行 ``SELECT 1`` 验证数据库连通性。"""

        with self._pool.connection() as conn:
            row = conn.execute("SELECT 1 AS ok").fetchone()
            return bool(row and row["ok"] == 1)

    def __enter__(self) -> PostgresRepository:
        self.open()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # 数据集表列布局探测（兼容 data_type/cog_key 与 category/artifact_key）
    # ------------------------------------------------------------------
    def _supports_result_json(self) -> bool:
        """探测 V11 新增的 ``gis_jobs.result_json`` 列（旧库缺失时跳过回写）。"""

        return self._job_layout().has_result_json

    def _job_layout(self) -> _JobLayout:
        """探测并缓存 ``gis_core.gis_jobs`` 可选列（task_name/output_dir/result_json）。"""

        cached = self._job_layout_cache
        if cached is not None:
            return cached
        with self._job_layout_lock:
            if self._job_layout_cache is not None:
                return self._job_layout_cache
            with self._pool.connection() as conn:
                rows = conn.execute(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'gis_core' AND table_name = 'gis_jobs'
                    """
                ).fetchall()
            names = {str(row["column_name"]) for row in rows}
            if not names:
                raise RepositoryError(
                    "gis_core.gis_jobs 不存在，请先执行 gis-console-server 的数据库迁移"
                )
            missing_base = [column for column in _JOB_BASE_COLUMNS if column not in names]
            if missing_base:
                raise RepositoryError("gis_core.gis_jobs 缺少契约字段: " + ", ".join(missing_base))
            has_task_name = "task_name" in names
            has_output_dir = "output_dir" in names
            has_result_json = "result_json" in names
            columns = list(_JOB_BASE_COLUMNS)
            columns.append("task_name" if has_task_name else "NULL::varchar AS task_name")
            columns.append("output_dir" if has_output_dir else "NULL::varchar AS output_dir")
            columns.append("result_json" if has_result_json else "'{}'::jsonb AS result_json")
            columns_j = [f"j.{column}" for column in _JOB_BASE_COLUMNS]
            columns_j.append(
                "j.task_name AS task_name" if has_task_name else "NULL::varchar AS task_name"
            )
            columns_j.append(
                "j.output_dir AS output_dir" if has_output_dir else "NULL::varchar AS output_dir"
            )
            columns_j.append(
                "j.result_json AS result_json" if has_result_json else "'{}'::jsonb AS result_json"
            )
            layout = _JobLayout(
                columns=", ".join(columns),
                columns_j=", ".join(columns_j),
                has_task_name=has_task_name,
                has_output_dir=has_output_dir,
                has_result_json=has_result_json,
            )
            self._job_layout_cache = layout
            return layout

    def _dataset_layout(self) -> _DatasetLayout:
        """探测并缓存 ``gis_core.gis_datasets`` 的列布局。

        只读取 ``information_schema.columns`` 中的固定列名，不拼接任何用户输入。
        两种受支持布局：

        1. 任务书契约：``data_type`` + ``cog_key``；
        2. 当前 ``gis-console-server`` 统一资产目录：``category`` + ``artifact_key``。
        """

        cached = self._layout
        if cached is not None:
            return cached
        with self._layout_lock:
            if self._layout is not None:
                return self._layout
            with self._pool.connection() as conn:
                rows = conn.execute(
                    """
                    SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema = 'gis_core' AND table_name = 'gis_datasets'
                    """
                ).fetchall()
            names = {str(row["column_name"]) for row in rows}
            if not names:
                raise RepositoryError(
                    "gis_core.gis_datasets 不存在，请先执行 gis-console-server 的数据库迁移"
                )
            required = {
                "id",
                "tenant_id",
                "name",
                "raw_key",
                "table_name",
                "srid",
                "bbox",
                "meta_json",
                "status",
                "created_at",
                "updated_at",
            }
            missing = sorted(required - names)
            if missing:
                raise RepositoryError("gis_core.gis_datasets 缺少契约字段: " + ", ".join(missing))
            if "data_type" in names:
                data_type_column = "data_type"
                data_type_expr = "data_type"
            elif "category" in names:
                data_type_column = "category"
                data_type_expr = "category AS data_type"
            else:
                raise RepositoryError(
                    "gis_core.gis_datasets 缺少 data_type（或统一资产目录的 category）列"
                )
            if "cog_key" in names:
                cog_key_column: str | None = "cog_key"
                cog_key_expr = "cog_key"
            elif "artifact_key" in names:
                cog_key_column = "artifact_key"
                cog_key_expr = "artifact_key AS cog_key"
            else:
                cog_key_column = None
                cog_key_expr = "NULL::varchar AS cog_key"
            # 统一资产目录使用 category；旧契约只有 data_type 时用其值作为类别别名。
            if "category" in names:
                category_expr = "category"
            elif "data_type" in names:
                category_expr = "data_type AS category"
            else:  # pragma: no cover - 上方 required 已保证至少一种
                category_expr = "NULL::varchar AS category"
            center_columns = [name for name in _CENTER_COLUMNS if name in names]
            center_expr = ", ".join(
                name if name in center_columns else f"NULL::double precision AS {name}"
                for name in _CENTER_COLUMNS
            )
            select_expr = (
                "id, tenant_id, name, "
                f"{data_type_expr}, {category_expr}, raw_key, {cog_key_expr}, "
                f"table_name, srid, bbox, {center_expr}, "
                "meta_json, status, created_at, updated_at"
            )
            layout = _DatasetLayout(
                select_expr=select_expr,
                data_type_column=data_type_column,
                cog_key_column=cog_key_column,
                center_columns=frozenset(center_columns),
            )
            self._layout = layout
            return layout

    # ------------------------------------------------------------------
    # 抢占
    # ------------------------------------------------------------------
    def claim_job(
        self,
        job_id: int,
        *,
        worker_id: str,
        max_retries: int,
        lease_ttl_seconds: float,
    ) -> ClaimResult:
        """按 jobId 原子抢占（RabbitMQ 模式）。

        仅当任务为 pending，或为 running 且租约已过期，并且
        ``retry_count < max_retries`` 时才置为 running。其余情况返回明确分类，
        由消费者决定 ACK、延迟重试或拒绝进 DLQ。
        """

        _validate_int_id(job_id, "job_id")
        self._validate_claim_params(worker_id, max_retries, lease_ttl_seconds)
        self._dataset_layout()  # 在进入抢占事务前完成列布局探测，避免嵌套借用连接
        job_columns = self._job_layout().columns
        with self._pool.connection() as conn:
            for _ in range(3):
                row = conn.execute(
                    f"""
                    UPDATE gis_core.gis_jobs
                    SET status = 'running',
                        worker_id = %s,
                        lease_until = now() + make_interval(secs => %s),
                        retry_count = retry_count + 1,
                        progress = 0,
                        error_message = NULL,
                        started_at = COALESCE(started_at, now()),
                        finished_at = NULL,
                        updated_at = now()
                    WHERE id = %s
                      AND retry_count < %s
                      AND (
                          status = 'pending'
                          OR (
                              status = 'running'
                              AND (lease_until IS NULL OR lease_until < now())
                          )
                      )
                    RETURNING {job_columns}
                    """,
                    (worker_id, lease_ttl_seconds, job_id, max_retries),
                ).fetchone()
                if row is not None:
                    return self._claimed_result(conn, _job_from_row(row), worker_id)

                info = conn.execute(
                    """
                    SELECT status, retry_count, dataset_id, job_type,
                           GREATEST(
                               EXTRACT(EPOCH FROM (lease_until - now())), 0
                           )::double precision AS lease_remaining_seconds
                    FROM gis_core.gis_jobs
                    WHERE id = %s
                    """,
                    (job_id,),
                ).fetchone()
                if info is None:
                    return ClaimResult(outcome=ClaimOutcome.MISSING)
                status = str(info["status"])
                job_type = str(info["job_type"])
                if status in TERMINAL_JOB_STATUSES:
                    return ClaimResult(
                        outcome=ClaimOutcome.TERMINAL,
                        current_status=status,
                        job_type=job_type,
                    )
                remaining = float(info.get("lease_remaining_seconds") or 0.0)
                if status == JobStatus.RUNNING.value and remaining > 0:
                    return ClaimResult(
                        outcome=ClaimOutcome.BUSY,
                        current_status=status,
                        job_type=job_type,
                        retry_after_seconds=remaining,
                    )
                if int(info.get("retry_count") or 0) >= max_retries:
                    exhausted = self._mark_retry_exhausted_single_in_tx(conn, job_id, max_retries)
                    if exhausted:
                        return ClaimResult(
                            outcome=ClaimOutcome.EXHAUSTED,
                            current_status=JobStatus.FAILED.value,
                            job_type=job_type,
                        )
                    continue
                # 极小概率的状态竞争：重试一次抢占/分类。
            return ClaimResult(
                outcome=ClaimOutcome.BUSY,
                job_type=None,
                retry_after_seconds=0.5,
            )

    def claim_next_job(
        self,
        *,
        worker_id: str,
        queues: Sequence[str],
        max_retries: int,
        lease_ttl_seconds: float,
    ) -> ClaimResult | None:
        """PostgreSQL 降级模式：用 ``FOR UPDATE SKIP LOCKED`` 抢占下一个任务。

        返回 ``None`` 表示当前没有可执行任务；本轮数据库操作在单个短事务内完成。
        """

        self._validate_claim_params(worker_id, max_retries, lease_ttl_seconds)
        queue_list = self._validate_queues(queues)
        self._dataset_layout()  # 同上：先探测布局，再进入抢占事务
        job_columns_j = self._job_layout().columns_j
        with self._pool.connection() as conn:
            row = conn.execute(
                f"""
                WITH candidate AS (
                    SELECT id
                    FROM gis_core.gis_jobs
                    WHERE queue = ANY(%s)
                      AND retry_count < %s
                      AND (
                          status = 'pending'
                          OR (
                              status = 'running'
                              AND (lease_until IS NULL OR lease_until < now())
                          )
                      )
                    ORDER BY created_at ASC, id ASC
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                UPDATE gis_core.gis_jobs AS j
                SET status = 'running',
                    worker_id = %s,
                    lease_until = now() + make_interval(secs => %s),
                    retry_count = j.retry_count + 1,
                    progress = 0,
                    error_message = NULL,
                    started_at = COALESCE(j.started_at, now()),
                    finished_at = NULL,
                    updated_at = now()
                FROM candidate AS c
                WHERE j.id = c.id
                RETURNING {job_columns_j}
                """,
                (queue_list, max_retries, worker_id, lease_ttl_seconds),
            ).fetchone()
            if row is None:
                return None
            return self._claimed_result(conn, _job_from_row(row), worker_id)

    def fail_exhausted_jobs(
        self,
        *,
        queues: Sequence[str],
        max_retries: int,
    ) -> int:
        """把已无重试额度、但租约已过期或仍为 pending 的任务置为 failed。

        用于 PG 轮询模式下回收“最后一次尝试执行中 Worker 崩溃”等无法再被
        ``claim_next_job`` 选中的任务，并同步把对应数据集标记为 failed。
        """

        queue_list = self._validate_queues(queues)
        if max_retries < 1:
            raise ValueError("max_retries 必须 >= 1")
        with self._pool.connection() as conn:
            rows = conn.execute(
                """
                UPDATE gis_core.gis_jobs
                SET status = 'failed',
                    error_message = COALESCE(
                        NULLIF(error_message, ''),
                        %s
                    ),
                    lease_until = NULL,
                    finished_at = now(),
                    updated_at = now()
                WHERE queue = ANY(%s)
                  AND status IN ('pending', 'running')
                  AND retry_count >= %s
                  AND (
                      status = 'pending'
                      OR lease_until IS NULL
                      OR lease_until < now()
                    )
                RETURNING id, dataset_id, job_type, params_json
                """,
                (_RETRY_EXHAUSTED_MESSAGE, queue_list, max_retries),
            ).fetchall()
            dataset_ids: list[int] = []
            toolbox_dataset_ids: list[int] = []
            for row in rows:
                job_type = row.get("job_type")
                if _is_toolbox_job_type(job_type):
                    target = _toolbox_target_dataset_id(
                        job_type, row.get("params_json"), strict=False
                    )
                    if target is not None:
                        toolbox_dataset_ids.append(target)
                elif row.get("dataset_id") is not None:
                    dataset_ids.append(int(row["dataset_id"]))
            if dataset_ids:
                conn.execute(
                    """
                    UPDATE gis_core.gis_datasets
                    SET status = 'failed', updated_at = now()
                    WHERE id = ANY(%s)
                    """,
                    (dataset_ids,),
                )
            if toolbox_dataset_ids:
                conn.execute(
                    """
                    UPDATE gis_core.gis_datasets
                    SET status = 'failed',
                        meta_json = COALESCE(meta_json, '{}'::jsonb) || %s,
                        updated_at = now()
                    WHERE id = ANY(%s)
                    """,
                    (
                        Jsonb({"toolboxError": _RETRY_EXHAUSTED_MESSAGE}),
                        toolbox_dataset_ids,
                    ),
                )
            return len(rows)

    # ------------------------------------------------------------------
    # 执行期：心跳 / 进度
    # ------------------------------------------------------------------
    def renew_lease(
        self,
        job_id: int,
        *,
        worker_id: str,
        attempt: int,
        lease_ttl_seconds: float,
        progress: int | None = None,
    ) -> LeaseRenewal:
        """刷新租约，并可选地顺带持久化当前进度。

        ``attempt`` 即当前 attempt 的 ``retry_count``；条件更新同时校验
        worker_id 与 attempt，确保已经失去所有权的旧 Worker 不能续租。
        """

        _validate_int_id(job_id, "job_id")
        if attempt < 1 or lease_ttl_seconds <= 0:
            raise ValueError("attempt 必须 >= 1 且 lease_ttl_seconds > 0")
        if progress is not None:
            _validate_progress(progress)
        with self._pool.connection() as conn:
            row = conn.execute(
                """
                UPDATE gis_core.gis_jobs
                SET lease_until = now() + make_interval(secs => %s),
                    progress = CASE
                        WHEN %s::int IS NULL THEN progress
                        ELSE GREATEST(progress, %s::int)
                    END,
                    updated_at = now()
                WHERE id = %s
                  AND status = 'running'
                  AND worker_id = %s
                  AND retry_count = %s
                RETURNING id
                """,
                (lease_ttl_seconds, progress, progress, job_id, worker_id, attempt),
            ).fetchone()
            if row is not None:
                return LeaseRenewal.RENEWED
            info = conn.execute(
                "SELECT status FROM gis_core.gis_jobs WHERE id = %s",
                (job_id,),
            ).fetchone()
            if info is not None and info["status"] == JobStatus.CANCELED.value:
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
        """带所有权校验地更新进度；进度在同一次 attempt 内只增不减。"""

        _validate_int_id(job_id, "job_id")
        _validate_progress(progress)
        if attempt < 1:
            raise ValueError("attempt 必须 >= 1")
        with self._pool.connection() as conn:
            row = conn.execute(
                """
                UPDATE gis_core.gis_jobs
                SET progress = GREATEST(progress, %s),
                    updated_at = now()
                WHERE id = %s
                  AND status = 'running'
                  AND worker_id = %s
                  AND retry_count = %s
                RETURNING id
                """,
                (progress, job_id, worker_id, attempt),
            ).fetchone()
            return row is not None

    # ------------------------------------------------------------------
    # 终态回写
    # ------------------------------------------------------------------
    def complete_job_success(
        self,
        job_id: int,
        *,
        worker_id: str,
        attempt: int,
        dataset_update: DatasetUpdate,
        result_json: Mapping[str, Any] | None = None,
    ) -> bool:
        """原子地置任务 succeeded 并写回 gis_datasets。

        仅当任务仍为 running 且 worker_id / attempt 匹配时才生效；失去所有权的
        旧 Worker 既不能标记成功，也不能改写数据集元数据。返回 ``False`` 表示
        所有权已丢失。

        - 普通算子把 ``dataset_update`` 写到 ``job.dataset_id`` 对应的数据集；
        - ``toolbox_*`` 任务仅在 ``params_json.registerAsDataset=true`` 时把
          ``dataset_update`` 写到 ``params_json.targetDatasetId``（dataset 输入且
          不注册时 ``job.dataset_id`` 是只读源数据集，绝不回写）；
        - ``result_json`` 非空且库已应用 V11 迁移时写入 ``gis_jobs.result_json``。
        """

        _validate_int_id(job_id, "job_id")
        if attempt < 1:
            raise ValueError("attempt 必须 >= 1")
        layout = self._dataset_layout()
        supports_result = self._supports_result_json()
        if result_json is not None and not supports_result:
            _LOGGER.warning(
                "job.result_json_column_missing",
                jobId=job_id,
                hint="请执行 gis-console-server V11 迁移以支持 result_json 回写",
            )
        set_clauses = [
            "status = 'succeeded'",
            "progress = 100",
            "error_message = NULL",
            "lease_until = NULL",
            "started_at = COALESCE(started_at, now())",
            "finished_at = now()",
            "updated_at = now()",
        ]
        params: list[Any] = []
        if result_json is not None and supports_result:
            if not isinstance(result_json, Mapping):
                raise ValueError("result_json 必须是 JSON 对象")
            set_clauses.append("result_json = %s")
            params.append(Jsonb(dict(result_json)))
        with self._pool.connection() as conn:
            row = conn.execute(
                "UPDATE gis_core.gis_jobs SET "
                + ", ".join(set_clauses)
                + """
                WHERE id = %s
                  AND status = 'running'
                  AND worker_id = %s
                  AND retry_count = %s
                RETURNING dataset_id, job_type, params_json
                """,
                (*params, job_id, worker_id, attempt),
            ).fetchone()
            if row is None:
                return False
            job_type = row.get("job_type")
            if _is_toolbox_job_type(job_type):
                target_id = _toolbox_target_dataset_id(
                    job_type, row.get("params_json"), strict=True
                )
                if target_id is None:
                    # 未注册数据集的工具箱任务：只有 job 终态与 result_json，无数据集回写。
                    return True
                dataset_id = target_id
            elif row.get("dataset_id") is None:
                raise RepositoryError(f"job {job_id} 关联的数据集不存在，无法完成元数据回写")
            else:
                dataset_id = int(row["dataset_id"])
            updated = self._apply_dataset_update(conn, dataset_id, dataset_update, layout=layout)
            if updated == 0:
                raise RepositoryError(
                    f"数据集 {dataset_id} 不存在，无法完成 job {job_id} 的元数据回写"
                )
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
        """记录失败：未达上限回 pending；达到上限置 failed 并同步 dataset=failed。

        返回 ``LOST`` 时说明任务已被取消或被其他 Worker 接管，本次调用不会修改
        任何数据库状态。
        """

        _validate_int_id(job_id, "job_id")
        if attempt < 1 or max_retries < 1 or max_error_length < 1:
            raise ValueError("attempt/max_retries/max_error_length 必须为正整数")
        message = _truncate_error(error_message, max_error_length)
        supports_result = self._supports_result_json()
        with self._pool.connection() as conn:
            row = conn.execute(
                """
                SELECT status, worker_id, retry_count, dataset_id, job_type, params_json
                FROM gis_core.gis_jobs
                WHERE id = %s
                FOR UPDATE
                """,
                (job_id,),
            ).fetchone()
            if row is None:
                return FailureOutcome.LOST
            if (
                row["status"] != JobStatus.RUNNING.value
                or row["worker_id"] != worker_id
                or int(row["retry_count"]) != attempt
            ):
                return FailureOutcome.LOST
            job_type = row.get("job_type")
            if attempt >= max_retries:
                set_clauses = [
                    "status = 'failed'",
                    "error_message = %s",
                    "lease_until = NULL",
                    "finished_at = now()",
                    "updated_at = now()",
                ]
                params: list[Any] = [message]
                if supports_result and _is_toolbox_job_type(job_type):
                    set_clauses.append("result_json = %s")
                    params.append(
                        Jsonb(
                            {
                                "success": False,
                                "error": message,
                                "toolType": job_type,
                                "jobId": job_id,
                            }
                        )
                    )
                conn.execute(
                    "UPDATE gis_core.gis_jobs SET " + ", ".join(set_clauses) + " WHERE id = %s",
                    (*params, job_id),
                )
                if _is_toolbox_job_type(job_type):
                    target_id = _toolbox_target_dataset_id(
                        job_type, row.get("params_json"), strict=False
                    )
                    if target_id is not None:
                        conn.execute(
                            """
                            UPDATE gis_core.gis_datasets
                            SET status = 'failed',
                                meta_json = COALESCE(meta_json, '{}'::jsonb) || %s,
                                updated_at = now()
                            WHERE id = %s
                            """,
                            (Jsonb({"toolboxError": message}), target_id),
                        )
                elif row.get("dataset_id") is not None:
                    conn.execute(
                        """
                        UPDATE gis_core.gis_datasets
                        SET status = 'failed', updated_at = now()
                        WHERE id = %s
                        """,
                        (int(row["dataset_id"]),),
                    )
                return FailureOutcome.EXHAUSTED
            conn.execute(
                """
                UPDATE gis_core.gis_jobs
                SET status = 'pending',
                    worker_id = NULL,
                    lease_until = NULL,
                    progress = 0,
                    error_message = %s,
                    finished_at = NULL,
                    updated_at = now()
                WHERE id = %s
                """,
                (message, job_id),
            )
            return FailureOutcome.RETRY

    def release_for_shutdown(
        self,
        job_id: int,
        *,
        worker_id: str,
        attempt: int,
    ) -> bool:
        """优雅停机超时后释放任务回 pending。

        停机是部署事件，不应消耗重试额度：这里把本次 attempt 的 retry_count
        回退 1，使任务下次仍能被 ``retry_count < MAX_RETRIES`` 的抢占条件选中。
        """

        _validate_int_id(job_id, "job_id")
        if attempt < 1:
            raise ValueError("attempt 必须 >= 1")
        with self._pool.connection() as conn:
            row = conn.execute(
                """
                UPDATE gis_core.gis_jobs
                SET status = 'pending',
                    worker_id = NULL,
                    lease_until = NULL,
                    progress = 0,
                    error_message = NULL,
                    finished_at = NULL,
                    retry_count = GREATEST(retry_count - 1, 0),
                    updated_at = now()
                WHERE id = %s
                  AND status = 'running'
                  AND worker_id = %s
                  AND retry_count = %s
                RETURNING id
                """,
                (job_id, worker_id, attempt),
            ).fetchone()
            return row is not None

    # ------------------------------------------------------------------
    # 查询与 PostGIS 表元数据
    # ------------------------------------------------------------------
    def get_job(self, job_id: int) -> Job | None:
        """按主键读取任务（测试、运维排查使用）。"""

        _validate_int_id(job_id, "job_id")
        job_columns = self._job_layout().columns
        with self._pool.connection() as conn:
            row = conn.execute(
                f"SELECT {job_columns} FROM gis_core.gis_jobs WHERE id = %s",
                (job_id,),
            ).fetchone()
            return _job_from_row(row) if row is not None else None

    def get_dataset(self, dataset_id: int) -> Dataset | None:
        """按主键读取数据集（测试、运维排查使用）。"""

        _validate_int_id(dataset_id, "dataset_id")
        layout = self._dataset_layout()
        with self._pool.connection() as conn:
            row = conn.execute(
                f"SELECT {layout.select_expr} FROM gis_core.gis_datasets WHERE id = %s",
                (dataset_id,),
            ).fetchone()
            return _dataset_from_row(row) if row is not None else None

    def update_dataset(self, dataset_id: int, update: DatasetUpdate) -> bool:
        """在不改变任务状态的前提下原子更新数据集元数据（运维/测试辅助入口）。

        校验规则与 :meth:`complete_job_success` 内的回写完全一致：artifacts 只允许
        ``cog/{id}.tif`` / ``terrain/{id}`` / ``models/{id}/tileset.json`` /
        ``models/{id}/model.{glb,gltf,obj}`` / ``tiles/{id}``，center_*
        仅在表存在对应列时写入。
        """

        _validate_int_id(dataset_id, "dataset_id")
        if not isinstance(update, DatasetUpdate):
            raise ValueError("update 必须是 DatasetUpdate")
        layout = self._dataset_layout()
        with self._pool.connection() as conn:
            return bool(self._apply_dataset_update(conn, dataset_id, update, layout=layout))

    def get_vector_table_metadata(self, table_name: str) -> VectorTableMetadata:
        """读取 ``gis_data.layer_{id}`` 的要素数、字段列表与 4326 范围。"""

        validate_spatial_table_name(table_name)
        layer_name = table_name.split(".", 1)[1]
        table_ident = sql.Identifier("gis_data", layer_name)
        with self._pool.connection() as conn:
            field_rows = conn.execute(
                """
                SELECT column_name, data_type, udt_name, is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'gis_data' AND table_name = %s
                ORDER BY ordinal_position
                """,
                (layer_name,),
            ).fetchall()
            if not field_rows:
                raise RepositoryError(f"PostGIS 表 {table_name} 不存在或没有字段")
            stats = conn.execute(
                sql.SQL(
                    """
                    SELECT count(*)::bigint AS feature_count,
                           ST_XMin(ST_Extent(geom)) AS minx,
                           ST_YMin(ST_Extent(geom)) AS miny,
                           ST_XMax(ST_Extent(geom)) AS maxx,
                           ST_YMax(ST_Extent(geom)) AS maxy
                    FROM {}
                    """
                ).format(table_ident)
            ).fetchone()
            fields = tuple(
                {
                    "name": row["column_name"],
                    "type": row["data_type"] or row["udt_name"],
                    "nullable": row["is_nullable"] == "YES",
                }
                for row in field_rows
            )
            feature_count = int(stats["feature_count"] or 0) if stats is not None else 0
            bbox: tuple[float, float, float, float] | None = None
            if stats is not None and all(
                stats.get(key) is not None for key in ("minx", "miny", "maxx", "maxy")
            ):
                bbox = (
                    float(stats["minx"]),
                    float(stats["miny"]),
                    float(stats["maxx"]),
                    float(stats["maxy"]),
                )
            return VectorTableMetadata(
                feature_count=feature_count,
                fields=fields,
                bbox=bbox,
            )

    def export_vector_features(self, table_name: str) -> list[dict[str, Any]]:
        """按白名单表只读导出矢量要素（``ST_AsGeoJSON`` 几何 + 除 ``geom`` 外属性）。

        表名只接受 ``gis_data.layer_{id}`` 格式并经 SQL 标识符引用；返回的每个
        元素形如 ``{"geometry": <GeoJSON dict|null>, "properties": {...}}``。
        属性通过 ``to_jsonb(t) - 'geom'`` 读取，不拼接任何列名或用户输入。
        """

        validate_spatial_table_name(table_name)
        layer_name = table_name.split(".", 1)[1]
        table_ident = sql.Identifier("gis_data", layer_name)
        with self._pool.connection() as conn:
            rows = conn.execute(
                sql.SQL(
                    "SELECT ST_AsGeoJSON(t.geom)::json AS geometry, "
                    "(to_jsonb(t) - 'geom') AS properties FROM {} AS t"
                ).format(table_ident)
            ).fetchall()
        features: list[dict[str, Any]] = []
        for row in rows:
            geometry = row["geometry"]
            properties = row["properties"]
            features.append(
                {
                    "geometry": geometry if isinstance(geometry, Mapping) else None,
                    "properties": dict(properties) if isinstance(properties, Mapping) else {},
                }
            )
        return features

    def iter_vector_features(
        self, table_name: str, *, batch_size: int = 2000
    ) -> Iterator[dict[str, Any]]:
        """按白名单表分批流式导出矢量要素，避免大表一次性全量加载导致内存暴涨。

        表存在整数/数值列 ``ogc_fid`` 时按 ``ogc_fid > last_id ORDER BY ogc_fid LIMIT``
        游标分批读取（每批独立短查询，不持有长事务）；否则回退为
        :meth:`export_vector_features`。
        """

        validate_spatial_table_name(table_name)
        safe_batch = max(1, int(batch_size))
        layer_name = table_name.split(".", 1)[1]
        table_ident = sql.Identifier("gis_data", layer_name)
        with self._pool.connection() as conn:
            fid_col = conn.execute(
                """
                SELECT data_type
                FROM information_schema.columns
                WHERE table_schema = 'gis_data'
                  AND table_name = %s
                  AND column_name = 'ogc_fid'
                """,
                (layer_name,),
            ).fetchone()
        has_numeric_fid = bool(
            fid_col
            and str(fid_col.get("data_type", "")).lower()
            in {"smallint", "integer", "bigint", "numeric"}
        )
        if not has_numeric_fid:
            yield from self.export_vector_features(table_name)
            return

        last_fid: int | None = None
        while True:
            with self._pool.connection() as conn:
                if last_fid is None:
                    rows = conn.execute(
                        sql.SQL(
                            "SELECT t.ogc_fid AS _fid, "
                            "ST_AsGeoJSON(t.geom)::json AS geometry, "
                            "(to_jsonb(t) - 'geom') AS properties "
                            "FROM {} AS t ORDER BY t.ogc_fid LIMIT %s"
                        ).format(table_ident),
                        (safe_batch,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        sql.SQL(
                            "SELECT t.ogc_fid AS _fid, "
                            "ST_AsGeoJSON(t.geom)::json AS geometry, "
                            "(to_jsonb(t) - 'geom') AS properties "
                            "FROM {} AS t WHERE t.ogc_fid > %s ORDER BY t.ogc_fid LIMIT %s"
                        ).format(table_ident),
                        (last_fid, safe_batch),
                    ).fetchall()
            if not rows:
                break
            for row in rows:
                geometry = row["geometry"]
                properties = row["properties"]
                yield {
                    "geometry": geometry if isinstance(geometry, Mapping) else None,
                    "properties": dict(properties) if isinstance(properties, Mapping) else {},
                }
            if len(rows) < safe_batch:
                break
            last_fid = int(rows[-1]["_fid"])

    def vector_table_exists(self, table_name: str) -> bool:
        """判断白名单矢量表 ``gis_data.layer_{id}`` 是否已存在。"""

        validate_spatial_table_name(table_name)
        layer_name = table_name.split(".", 1)[1]
        with self._pool.connection() as conn:
            row = conn.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.tables
                    WHERE table_schema = 'gis_data' AND table_name = %s
                ) AS exists
                """,
                (layer_name,),
            ).fetchone()
            return bool(row and row["exists"])

    def buffer_vector_table(
        self,
        table_name: str,
        *,
        distance_meters: float,
        segments: int = 8,
    ) -> None:
        """对白名单矢量表原地执行 ``ST_Buffer(geom::geography, 米)``。

        使用 geography 计算以米为单位的测地缓冲区，再转回 EPSG:4326 几何；
        所有值与标识符均通过参数/白名单处理，不拼接用户输入。
        """

        validate_spatial_table_name(table_name)
        if (
            isinstance(distance_meters, bool)
            or not isinstance(distance_meters, (int, float))
            or not math.isfinite(float(distance_meters))
            or float(distance_meters) <= 0
        ):
            raise ValueError("distance_meters 必须是正的有限数值")
        if isinstance(segments, bool) or not isinstance(segments, int) or not 1 <= segments <= 64:
            raise ValueError("segments 必须是 1-64 的整数")
        layer_name = table_name.split(".", 1)[1]
        table_ident = sql.Identifier("gis_data", layer_name)
        with self._pool.connection() as conn:
            exists = conn.execute(
                "SELECT to_regclass(%s) IS NOT NULL AS exists", (table_name,)
            ).fetchone()
            if not exists or not exists["exists"]:
                raise RepositoryError(f"PostGIS 表 {table_name} 不存在，无法执行 buffer")
            # ingest_vector 可能生成带 typmod 的几何列（如 geometry(Point,4326)）；
            # 缓冲会把点/线变为面，先放宽为通用 geometry 再原地更新，保留 GIST 索引。
            conn.execute(
                sql.SQL("ALTER TABLE {} ALTER COLUMN geom TYPE geometry USING geom").format(
                    table_ident
                )
            )
            conn.execute(
                sql.SQL(
                    """
                    UPDATE {}
                    SET geom = ST_Buffer(
                        geom::geography, %s::double precision, %s::integer
                    )::geometry
                    WHERE geom IS NOT NULL
                    """
                ).format(table_ident),
                (float(distance_meters), int(segments)),
            )

    def simplify_vector_table(
        self,
        source_table: str,
        target_table: str,
        *,
        tolerance: float,
        preserve_topology: bool = True,
    ) -> None:
        """把白名单源表按容差抽稀为白名单目标表（PostGIS，只读源表）。

        ``preserve_topology=True`` 使用 ``ST_SimplifyPreserveTopology``，否则使用
        ``ST_Simplify``；属性列原样复制，几何列统一为通用 ``geometry`` 并建立 GIST
        索引。源表不被修改，目标表若已存在则先删除重建。
        """

        validate_spatial_table_name(source_table)
        validate_spatial_table_name(target_table)
        if source_table == target_table:
            raise ValueError("source_table 与 target_table 不能相同")
        if (
            isinstance(tolerance, bool)
            or not isinstance(tolerance, (int, float))
            or not math.isfinite(float(tolerance))
            or float(tolerance) <= 0
        ):
            raise ValueError("tolerance 必须是正的有限数值")
        if not isinstance(preserve_topology, bool):
            raise ValueError("preserve_topology 必须是布尔值")
        source_layer = source_table.split(".", 1)[1]
        target_layer = target_table.split(".", 1)[1]
        source_ident = sql.Identifier("gis_data", source_layer)
        target_ident = sql.Identifier("gis_data", target_layer)
        function = "ST_SimplifyPreserveTopology" if preserve_topology else "ST_Simplify"
        with self._pool.connection() as conn:
            exists = conn.execute(
                "SELECT to_regclass(%s) IS NOT NULL AS exists", (source_table,)
            ).fetchone()
            if not exists or not exists["exists"]:
                raise RepositoryError(f"PostGIS 源表 {source_table} 不存在，无法执行 simplify")
            column_rows = conn.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'gis_data' AND table_name = %s
                ORDER BY ordinal_position
                """,
                (source_layer,),
            ).fetchall()
            columns = [str(row["column_name"]) for row in column_rows]
            if "geom" not in columns:
                raise RepositoryError(f"PostGIS 源表 {source_table} 缺少 geom 列")
            attribute_columns = [name for name in columns if name != "geom"]
            select_parts = [
                sql.SQL("{}::geometry AS geom").format(
                    sql.SQL(f"{function}(geom, %s::double precision)")
                )
            ]
            if attribute_columns:
                select_parts.append(
                    sql.SQL(", ").join(sql.Identifier(name) for name in attribute_columns)
                )
            statement = sql.SQL("CREATE TABLE {} AS SELECT {} FROM {}").format(
                target_ident,
                sql.SQL(", ").join(select_parts),
                source_ident,
            )
            # 目标表由控制面派生的 dataset 预占；若上次失败残留，删除后重建。
            conn.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(target_ident))
            conn.execute(statement, (float(tolerance),))
            index_name = f"{target_layer}_geom_idx"
            conn.execute(
                sql.SQL("CREATE INDEX {} ON {} USING GIST (geom)").format(
                    sql.Identifier(index_name), target_ident
                )
            )

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    @staticmethod
    def _validate_claim_params(worker_id: str, max_retries: int, lease_ttl_seconds: float) -> None:
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("worker_id 不能为空")
        if max_retries < 1:
            raise ValueError("max_retries 必须 >= 1")
        if lease_ttl_seconds <= 0:
            raise ValueError("lease_ttl_seconds 必须 > 0")

    @staticmethod
    def _validate_queues(queues: Sequence[str]) -> list[str]:
        queue_list = list(queues)
        if not queue_list or any(item not in {"light", "heavy"} for item in queue_list):
            raise ValueError("queues 必须是非空的 light/heavy 列表")
        return queue_list

    def _claimed_result(self, conn: Any, job: Job, worker_id: str) -> ClaimResult:
        layout = self._dataset_layout()
        if job.dataset_id is None:
            if _is_toolbox_job_type(job.job_type):
                # workspace 输入且不注册数据集：允许没有关联数据集。
                return ClaimResult(
                    outcome=ClaimOutcome.CLAIMED,
                    job=job,
                    dataset=None,
                )
            conn.execute(
                """
                UPDATE gis_core.gis_jobs
                SET status = 'failed',
                    error_message = %s,
                    lease_until = NULL,
                    finished_at = now(),
                    updated_at = now()
                WHERE id = %s
                  AND status = 'running'
                  AND worker_id = %s
                  AND retry_count = %s
                """,
                (_MISSING_DATASET_MESSAGE, job.id, worker_id, job.retry_count),
            )
            return ClaimResult(
                outcome=ClaimOutcome.EXHAUSTED,
                current_status=JobStatus.FAILED.value,
                job_type=job.job_type,
            )
        dataset_row = conn.execute(
            f"SELECT {layout.select_expr} FROM gis_core.gis_datasets WHERE id = %s",
            (job.dataset_id,),
        ).fetchone()
        if dataset_row is None:
            conn.execute(
                """
                UPDATE gis_core.gis_jobs
                SET status = 'failed',
                    error_message = %s,
                    lease_until = NULL,
                    finished_at = now(),
                    updated_at = now()
                WHERE id = %s
                  AND status = 'running'
                  AND worker_id = %s
                  AND retry_count = %s
                """,
                (_MISSING_DATASET_MESSAGE, job.id, worker_id, job.retry_count),
            )
            return ClaimResult(
                outcome=ClaimOutcome.EXHAUSTED,
                current_status=JobStatus.FAILED.value,
                job_type=job.job_type,
            )
        return ClaimResult(
            outcome=ClaimOutcome.CLAIMED,
            job=job,
            dataset=_dataset_from_row(dataset_row),
        )

    @staticmethod
    def _mark_retry_exhausted_single_in_tx(conn: Any, job_id: int, max_retries: int) -> bool:
        row = conn.execute(
            """
            UPDATE gis_core.gis_jobs
            SET status = 'failed',
                error_message = COALESCE(NULLIF(error_message, ''), %s),
                lease_until = NULL,
                finished_at = now(),
                updated_at = now()
            WHERE id = %s
              AND status IN ('pending', 'running')
              AND retry_count >= %s
              AND (
                  status = 'pending'
                  OR lease_until IS NULL
                  OR lease_until < now()
              )
            RETURNING dataset_id, job_type, params_json
            """,
            (_RETRY_EXHAUSTED_MESSAGE, job_id, max_retries),
        ).fetchone()
        if row is None:
            return False
        job_type = row.get("job_type")
        if _is_toolbox_job_type(job_type):
            target_id = _toolbox_target_dataset_id(job_type, row.get("params_json"), strict=False)
            if target_id is not None:
                conn.execute(
                    """
                    UPDATE gis_core.gis_datasets
                    SET status = 'failed',
                        meta_json = COALESCE(meta_json, '{}'::jsonb) || %s,
                        updated_at = now()
                    WHERE id = %s
                    """,
                    (Jsonb({"toolboxError": _RETRY_EXHAUSTED_MESSAGE}), target_id),
                )
        elif row.get("dataset_id") is not None:
            conn.execute(
                """
                UPDATE gis_core.gis_datasets
                SET status = 'failed', updated_at = now()
                WHERE id = %s
                """,
                (int(row["dataset_id"]),),
            )
        return True

    def _apply_dataset_update(
        self,
        conn: Any,
        dataset_id: int,
        update: DatasetUpdate,
        *,
        layout: _DatasetLayout,
    ) -> int:
        assignments: list[str] = []
        params: list[Any] = []
        if update.status is not None:
            if update.status not in _DATASET_STATUSES:
                raise ValueError(f"非法 dataset status: {update.status!r}")
            assignments.append("status = %s")
            params.append(update.status)
        if update.table_name is not None:
            expected = spatial_table_name(dataset_id)
            if update.table_name != expected:
                raise ValueError(
                    f"表名 {update.table_name!r} 与数据集 {dataset_id} 的白名单表名不一致"
                )
            assignments.append("table_name = %s")
            params.append(update.table_name)
        expected_cog = f"cog/{dataset_id}.tif"
        if update.cog_key is not None and update.cog_key != expected_cog:
            raise ValueError(f"cog_key {update.cog_key!r} 不符合契约 cog/{dataset_id}.tif")
        effective_artifact: str | None = None
        if update.artifact_key is not None:
            allowed_artifacts = {
                expected_cog,
                f"terrain/{dataset_id}",
                f"models/{dataset_id}/tileset.json",
                f"models/{dataset_id}/model.glb",
                f"models/{dataset_id}/model.gltf",
                f"models/{dataset_id}/model.obj",
                f"tiles/{dataset_id}",
                f"gravity/{dataset_id}/manifest.json",
                f"geology/{dataset_id}",
            }
            three_prefix = f"three/{dataset_id}/"
            three_ok = (
                update.artifact_key.startswith(three_prefix)
                and len(update.artifact_key) > len(three_prefix)
                and ".." not in update.artifact_key.split("/")
                and "\\" not in update.artifact_key
            )
            toolbox_prefix = f"toolbox/{dataset_id}/"
            toolbox_ok = update.artifact_key == f"toolbox/{dataset_id}" or (
                update.artifact_key.startswith(toolbox_prefix)
                and len(update.artifact_key) > len(toolbox_prefix)
                and ".." not in update.artifact_key.split("/")
                and "\\" not in update.artifact_key
                and not update.artifact_key.endswith("/")
            )
            if update.artifact_key not in allowed_artifacts and not three_ok and not toolbox_ok:
                raise ValueError(
                    f"artifact_key {update.artifact_key!r} "
                    f"不符合数据集 {dataset_id} 的产物 Key 规范"
                )
            effective_artifact = update.artifact_key
        if update.cog_key is not None:
            if effective_artifact is not None and effective_artifact != update.cog_key:
                raise ValueError("cog_key 与 artifact_key 同时提供时必须一致")
            effective_artifact = update.cog_key
        if effective_artifact is not None:
            if layout.cog_key_column is None:
                raise RepositoryError(
                    "gis_core.gis_datasets 缺少 cog_key / artifact_key 列，无法写入 COG 产物 Key"
                )
            assignments.append(f"{layout.cog_key_column} = %s")
            params.append(effective_artifact)
        if update.srid is not None:
            if (
                isinstance(update.srid, bool)
                or not isinstance(update.srid, int)
                or update.srid <= 0
            ):
                raise ValueError("srid 必须是正整数")
            assignments.append("srid = %s")
            params.append(update.srid)
        if update.bbox is not None:
            bbox_values = tuple(update.bbox)
            if len(bbox_values) != 4 or not all(
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(float(value))
                for value in bbox_values
            ):
                raise ValueError("bbox 必须是 4 个有限数值 [minx, miny, maxx, maxy]")
            if bbox_values[0] > bbox_values[2] or bbox_values[1] > bbox_values[3]:
                raise ValueError("bbox 必须满足 minx <= maxx 且 miny <= maxy")
            assignments.append("bbox = %s")
            params.append([float(value) for value in bbox_values])
        center_values = (
            ("center_lng", update.center_lng, -180.0, 180.0),
            ("center_lat", update.center_lat, -90.0, 90.0),
            ("center_alt", update.center_alt, None, None),
        )
        for column, value, min_value, max_value in center_values:
            if value is None:
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
            ):
                raise ValueError(f"{column} 必须是有限数值")
            number = float(value)
            if min_value is not None and not min_value <= number <= max_value:
                raise ValueError(f"{column} 超出合法范围 [{min_value}, {max_value}]")
            # 旧契约表没有 center_* 列时跳过写回（保留在 meta_json 中），统一资产目录正常写入。
            if column not in layout.center_columns:
                continue
            assignments.append(f"{column} = %s")
            params.append(number)
        if update.meta_json is not None:
            if not isinstance(update.meta_json, Mapping):
                raise ValueError("meta_json 必须是 JSON 对象")
            assignments.append("meta_json = COALESCE(meta_json, '{}'::jsonb) || %s")
            params.append(Jsonb(dict(update.meta_json)))
        if not assignments:
            return 1
        assignments.append("updated_at = now()")
        query = (
            "UPDATE gis_core.gis_datasets SET "
            + ", ".join(assignments)
            + " WHERE id = %s RETURNING id"
        )
        row = conn.execute(query, (*params, dataset_id)).fetchone()
        return 1 if row is not None else 0
