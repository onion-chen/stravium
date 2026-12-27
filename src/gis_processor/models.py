"""领域模型与队列消息契约。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class QueueName(StrEnum):
    """RabbitMQ 队列和数据库 queue 字段的合法取值。"""

    LIGHT = "light"
    HEAVY = "heavy"


class JobStatus(StrEnum):
    """gis_jobs.status 的合法取值。"""

    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


class JobType(StrEnum):
    """内置算子类型（与控制面 GisJobServiceImpl 白名单保持一致）。"""

    PROBE = "probe"
    INGEST_VECTOR = "ingest_vector"
    BUILD_COG = "build_cog"
    BUILD_IMAGERY_TILES = "build_imagery_tiles"
    INGEST_IMAGERY_TILES = "ingest_imagery_tiles"
    BUILD_TERRAIN = "build_terrain"
    INGEST_TERRAIN_TILES = "ingest_terrain_tiles"
    PACKAGE_3DTILES = "package_3dtiles"
    EXTRUDE_3DTILES = "extrude_3dtiles"
    CONVERT_MODEL_3D = "convert_model_3d"
    INGEST_THREE_MODEL = "ingest_three_model"
    INGEST_GRAVITY_FIELD = "ingest_gravity_field"
    BUILD_GEOLOGY_MODEL = "build_geology_model"
    REPROJECT = "reproject"
    SIMPLIFY = "simplify"
    CONTOUR = "contour"
    CLIP = "clip"
    BUFFER = "buffer"
    TOOLBOX_WHITE_MODEL_3DTILES = "toolbox_white_model_3dtiles"
    TOOLBOX_MODEL_TO_3DTILES = "toolbox_model_to_3dtiles"
    TOOLBOX_POINTCLOUD_3DTILES = "toolbox_pointcloud_3dtiles"
    TOOLBOX_OSGB_3DTILES = "toolbox_osgb_3dtiles"
    TOOLBOX_3DTILES_TRANSFORM = "toolbox_3dtiles_transform"
    TOOLBOX_3DTILES_PROCESS = "toolbox_3dtiles_process"  # 已废弃：仅历史任务重试
    TOOLBOX_TILES_PACKAGE = "toolbox_tiles_package"
    TOOLBOX_IMAGERY_PROCESS = "toolbox_imagery_process"  # 已废弃：仅历史任务重试
    TOOLBOX_IMAGERY_TILES = "toolbox_imagery_tiles"
    TOOLBOX_IMAGERY_MOSAIC = "toolbox_imagery_mosaic"  # 已废弃：仅历史任务重试
    TOOLBOX_IMAGERY_CLIP = "toolbox_imagery_clip"  # 已废弃：仅历史任务重试
    TOOLBOX_IMAGERY_NODATA = "toolbox_imagery_nodata"  # 已废弃：仅历史任务重试
    TOOLBOX_TERRAIN_TILES = "toolbox_terrain_tiles"
    TOOLBOX_TERRAIN_MOSAIC = "toolbox_terrain_mosaic"
    TOOLBOX_DEM_CONTOUR = "toolbox_dem_contour"
    TOOLBOX_VECTOR_TILES = "toolbox_vector_tiles"
    TOOLBOX_VECTOR_SIMPLIFY = "toolbox_vector_simplify"
    TOOLBOX_REPROJECT = "toolbox_reproject"
    TOOLBOX_FORMAT_CONVERT = "toolbox_format_convert"
    TOOLBOX_FORMAT_REPROJECT = "toolbox_format_reproject"  # 已废弃：仅历史任务重试
    TOOLBOX_MODEL_CONVERT = "toolbox_model_convert"
    TOOLBOX_3DTILES_MERGE = "toolbox_3dtiles_merge"
    TOOLBOX_3DTILES_COMPRESS = "toolbox_3dtiles_compress"


class ClaimOutcome(StrEnum):
    """一次任务抢占尝试的结果分类。"""

    CLAIMED = "claimed"
    TERMINAL = "terminal"
    BUSY = "busy"
    MISSING = "missing"
    EXHAUSTED = "exhausted"


class LeaseRenewal(StrEnum):
    """续租结果：成功、任务被外部取消、或租约已不再属于当前 Worker。"""

    RENEWED = "renewed"
    CANCELED = "canceled"
    LOST = "lost"


class FailureOutcome(StrEnum):
    """失败回写结果：回到 pending、达到重试上限置 failed、或已失去所有权。"""

    RETRY = "retry"
    EXHAUSTED = "exhausted"
    LOST = "lost"


TERMINAL_JOB_STATUSES = frozenset(
    {JobStatus.SUCCEEDED.value, JobStatus.FAILED.value, JobStatus.CANCELED.value}
)

_SPATIAL_TABLE_RE = re.compile(r"^gis_data\.layer_([1-9][0-9]*)$")


def spatial_table_name(dataset_id: int) -> str:
    """按白名单格式生成矢量目标表名。

    这是唯一允许生成空间表名的入口；``dataset_id`` 必须是正整数，
    不接受任何字符串拼接，从源头杜绝 SQL 标识符注入。
    """

    if not _is_positive_int(dataset_id):
        raise ValueError("dataset_id 必须是正整数")
    return f"gis_data.layer_{dataset_id}"


def validate_spatial_table_name(table_name: str) -> str:
    """校验表名符合 ``gis_data.layer_{int}`` 白名单格式。"""

    if not isinstance(table_name, str) or not _SPATIAL_TABLE_RE.fullmatch(table_name):
        raise ValueError(f"非法空间表名: {table_name!r}")
    return table_name


@dataclass(frozen=True, slots=True)
class Job:
    """gis_core.gis_jobs 的一行。字段名与外部契约保持一致。"""

    id: int
    dataset_id: int | None
    job_type: str
    queue: str
    tenant_id: int | str | None = None
    params_json: dict[str, Any] = field(default_factory=dict)
    status: str = JobStatus.PENDING.value
    progress: int = 0
    worker_id: str | None = None
    lease_until: datetime | None = None
    retry_count: int = 0
    error_message: str | None = None
    trace_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    idempotency_key: str | None = None
    task_name: str | None = None
    output_dir: str | None = None
    result_json: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Dataset:
    """gis_core.gis_datasets 的一行（仅包含 Worker 需要的字段）。"""

    id: int
    tenant_id: int | str | None = None
    name: str | None = None
    data_type: str | None = None
    category: str | None = None
    raw_key: str | None = None
    cog_key: str | None = None
    table_name: str | None = None
    srid: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    center_lng: float | None = None
    center_lat: float | None = None
    center_alt: float | None = None
    meta_json: dict[str, Any] = field(default_factory=dict)
    status: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def artifact_key(self) -> str | None:
        """成品对象 Key 的统一读取入口（数据库列名为 ``cog_key`` 或 ``artifact_key``）。"""

        return self.cog_key


@dataclass(frozen=True, slots=True)
class ClaimResult:
    """Repository 抢占任务的返回值。

    - ``CLAIMED``：已成功置为 running，``job`` 与 ``dataset`` 有效。
    - ``TERMINAL``：任务已是 succeeded / failed / canceled，应 ACK 跳过。
    - ``BUSY``：任务正被其他 Worker 持有且租约未过期，应稍后重试。
    - ``MISSING``：数据库里不存在该任务。
    - ``EXHAUSTED``：任务已无重试额度，Repository 已将任务/数据集置为 failed。
    """

    outcome: ClaimOutcome
    job: Job | None = None
    dataset: Dataset | None = None
    current_status: str | None = None
    job_type: str | None = None
    retry_after_seconds: float = 0.0


@dataclass(slots=True)
class DatasetUpdate:
    """算子成功后需要原子写回 gis_datasets 的字段。

    值为 ``None`` 的字段表示“不修改”；``meta_json`` 非空时会与现有 JSONB 合并。
    """

    status: str | None = None
    table_name: str | None = None
    cog_key: str | None = None
    artifact_key: str | None = None
    srid: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    center_lng: float | None = None
    center_lat: float | None = None
    center_alt: float | None = None
    meta_json: dict[str, Any] | None = None

    def has_updates(self) -> bool:
        """是否至少包含一个待写回字段。"""

        return any(
            value is not None
            for value in (
                self.status,
                self.table_name,
                self.cog_key,
                self.artifact_key,
                self.srid,
                self.bbox,
                self.center_lng,
                self.center_lat,
                self.center_alt,
                self.meta_json,
            )
        )


@dataclass(frozen=True, slots=True)
class VectorTableMetadata:
    """``ingest_vector`` 成功后从 PostGIS 表提取的元数据。"""

    feature_count: int
    fields: tuple[dict[str, Any], ...] = ()
    bbox: tuple[float, float, float, float] | None = None


@dataclass(frozen=True, slots=True)
class JobMessage:
    """RabbitMQ 消息体契约（camelCase 字段名不可更改）。"""

    job_id: int
    dataset_id: int | None
    job_type: str
    trace_id: str | None = None

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> JobMessage:
        """严格校验消息体并转换为内部模型。

        校验失败会抛出 ``ValueError``，由消费者将消息拒绝并送入 DLQ。
        """

        if not isinstance(payload, Mapping):
            raise ValueError("消息体必须是 JSON 对象")
        raw_job_id = payload.get("jobId")
        raw_dataset_id = payload.get("datasetId")
        raw_job_type = payload.get("jobType")
        raw_trace_id = payload.get("traceId")

        if not _is_positive_int(raw_job_id):
            raise ValueError("jobId 必须是正整数")
        if not isinstance(raw_job_type, str) or not raw_job_type.strip():
            raise ValueError("jobType 必须是非空字符串")
        job_type = raw_job_type.strip()
        # 工具箱任务允许没有关联数据集（workspace 输入且不注册数据集），
        # 其余算子仍严格要求正整数 datasetId。
        if raw_dataset_id is None:
            if not job_type.startswith("toolbox_"):
                raise ValueError("datasetId 必须是正整数")
            dataset_id: int | None = None
        elif not _is_positive_int(raw_dataset_id):
            raise ValueError("datasetId 必须是正整数")
        else:
            dataset_id = int(raw_dataset_id)
        if raw_trace_id is not None and not isinstance(raw_trace_id, str):
            raise ValueError("traceId 必须是字符串或 null")
        trace_id = raw_trace_id.strip() if isinstance(raw_trace_id, str) else None
        return cls(
            job_id=int(raw_job_id),
            dataset_id=dataset_id,
            job_type=job_type,
            trace_id=trace_id or None,
        )

    def to_dict(self) -> dict[str, Any]:
        """序列化为外部契约要求的 camelCase 消息体。"""

        return {
            "jobId": self.job_id,
            "datasetId": self.dataset_id,
            "jobType": self.job_type,
            "traceId": self.trace_id,
        }


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0
