"""应用配置。

全部配置通过环境变量注入，并在进程启动时由 pydantic-settings 做强校验。
敏感信息使用 ``SecretStr`` 保存，避免在日志或 repr 中意外泄露。
"""

from __future__ import annotations

import os
import socket
import uuid
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

QueueBackend = Literal["rabbitmq", "postgres"]
QueueName = Literal["light", "heavy"]
_ALLOWED_QUEUES = ("light", "heavy")


def _default_worker_id() -> str:
    """生成不依赖外部配置的默认 Worker 标识。"""

    hostname = socket.gethostname() or "worker"
    return f"{hostname}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


class QueueBackendName(StrEnum):
    """任务队列后端类型。"""

    RABBITMQ = "rabbitmq"
    POSTGRES = "postgres"


class Settings(BaseSettings):
    """gis-processor 的全量运行配置。

    字段名与 ``.env.example`` 中的环境变量一一对应（大小写不敏感）。
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---- 基本信息 ----
    service_name: str = Field(default="gis-processor", min_length=1)
    log_level: str = "INFO"
    worker_id: str = Field(default_factory=_default_worker_id)

    # ---- 内部探针服务（只暴露 /healthz、/readyz、/metrics） ----
    metrics_host: str = "0.0.0.0"
    metrics_port: int = Field(default=9090, ge=0, le=65535)

    # ---- 任务与队列 ----
    queue_backend: QueueBackend = "rabbitmq"
    worker_queues: Annotated[tuple[QueueName, ...], NoDecode] = ("light", "heavy")
    worker_concurrency: int = Field(default=1, ge=1, le=64)
    pg_poll_interval_seconds: float = Field(default=0.5, gt=0)
    recovery_check_interval_seconds: float = Field(default=5.0, gt=0)
    rabbitmq_busy_retry_seconds: float = Field(default=0.5, gt=0)
    rabbitmq_busy_retry_max_seconds: float = Field(default=2.0, gt=0)
    startup_retry_seconds: float = Field(default=2.0, gt=0)

    # ---- 任务生命周期 ----
    work_dir: Path = Path("./work")
    max_retries: int = Field(default=3, ge=1)
    lease_ttl_seconds: float = Field(default=60.0, gt=0)
    heartbeat_interval_seconds: float = Field(default=10.0, gt=0)
    graceful_shutdown_seconds: float = Field(default=60.0, ge=0)
    task_timeout_seconds: float = Field(default=1800.0, gt=0)
    error_message_max_length: int = Field(default=2000, ge=1)
    max_zip_files: int = Field(default=1000, ge=1)
    max_extract_bytes: int = Field(default=1_073_741_824, ge=1)
    # 地形切片限额：用户 maxZoom 不得超过 MAX_TERRAIN_ZOOM；
    # 总瓦片数超过上限时自动降低实际 maxZoom。
    max_terrain_zoom: int = Field(default=12, ge=0, le=22)
    max_terrain_tiles: int = Field(default=1024, ge=1)

    # ---- 数据处理工具箱（v1.9）----
    # 可选：容器/联调时把控制面下发的 dataDir 映射到 Worker 本地挂载目录。
    # 留空时直接使用 params_json.dataDir（控制面与 Worker 共享同一路径的场景）。
    toolbox_data_dir: Path | None = None
    toolbox_node_bin: Path | None = None
    toolbox_node_modules: Path | None = None
    toolbox_max_output_files: int = Field(default=100_000, ge=1)
    toolbox_max_output_bytes: int = Field(default=50 * 1024 * 1024 * 1024, ge=1)

    # ---- GDAL 子进程 ----
    gdal_bin_dir: Path | None = None
    gdal_cache_max_mb: int | None = Field(default=None, ge=1)
    gdal_num_threads: int | None = Field(default=None, ge=1)
    gdal_command_poll_seconds: float = Field(default=0.2, gt=0)

    # ---- PostgreSQL / PostGIS ----
    db_host: str = Field(default="localhost", min_length=1)
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = Field(min_length=1)
    db_user: str = Field(min_length=1)
    db_password: SecretStr
    db_sslmode: str = "prefer"
    db_pool_min_size: int = Field(default=1, ge=0)
    db_pool_max_size: int = Field(default=5, ge=1)
    db_connect_timeout_seconds: float = Field(default=10.0, gt=0)

    # ---- RustFS / S3 ----
    s3_endpoint_url: str = Field(min_length=1)
    s3_region: str = "us-east-1"
    s3_access_key: str = Field(min_length=1)
    s3_secret_key: SecretStr
    s3_raw_bucket: str = Field(default="gis-raw", min_length=1)
    s3_cog_bucket: str = Field(default="gis-cog", min_length=1)
    s3_terrain_bucket: str = Field(default="gis-terrain", min_length=1)
    s3_models_bucket: str = Field(default="gis-models", min_length=1)
    s3_gravity_bucket: str = Field(default="gis-cog", min_length=1)
    s3_upload_concurrency: int = Field(default=4, ge=1, le=32)
    s3_path_style: bool = True
    s3_connect_timeout_seconds: float = Field(default=10.0, gt=0)
    s3_read_timeout_seconds: float = Field(default=120.0, gt=0)
    s3_max_attempts: int = Field(default=3, ge=1)

    # ---- RabbitMQ ----
    rabbitmq_host: str = Field(default="localhost", min_length=1)
    rabbitmq_port: int = Field(default=5672, ge=1, le=65535)
    rabbitmq_vhost: str = "/"
    rabbitmq_user: str = Field(default="gis", min_length=1)
    rabbitmq_password: SecretStr | None = None
    rabbitmq_heartbeat_seconds: int = Field(default=30, ge=0)
    rabbitmq_prefetch_count: int = Field(default=1, ge=1)
    rabbitmq_reconnect_delay_seconds: float = Field(default=5.0, gt=0)
    rabbitmq_connection_timeout_seconds: float = Field(default=10.0, gt=0)

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: Any) -> str:
        level = str(value).strip().upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL 必须是 DEBUG/INFO/WARNING/ERROR/CRITICAL 之一")
        return level

    @field_validator("worker_id", mode="before")
    @classmethod
    def _normalise_worker_id(cls, value: Any) -> str:
        if isinstance(value, str) and value.strip():
            return value.strip()
        return _default_worker_id()

    @field_validator("worker_queues", mode="before")
    @classmethod
    def _parse_worker_queues(cls, value: Any) -> tuple[str, ...]:
        if value is None:
            raise ValueError("WORKER_QUEUES 不能为空")
        if isinstance(value, str):
            raw_items = value.split(",")
        elif isinstance(value, (list, tuple, set)):
            raw_items = list(value)
        else:
            raise ValueError("WORKER_QUEUES 必须是逗号分隔的 light/heavy 列表")
        queues: list[str] = []
        for item in raw_items:
            queue = str(item).strip().lower()
            if not queue:
                continue
            if queue not in _ALLOWED_QUEUES:
                raise ValueError(f"不支持的队列 {queue!r}，可选值为 light、heavy")
            if queue not in queues:
                queues.append(queue)
        if not queues:
            raise ValueError("WORKER_QUEUES 至少需要包含 light 或 heavy")
        return tuple(queues)

    @field_validator(
        "gdal_bin_dir",
        "toolbox_data_dir",
        "toolbox_node_bin",
        "toolbox_node_modules",
        mode="before",
    )
    @classmethod
    def _empty_path_to_none(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("s3_endpoint_url")
    @classmethod
    def _validate_s3_endpoint(cls, value: str) -> str:
        endpoint = value.strip().rstrip("/")
        if not endpoint.startswith(("http://", "https://")):
            raise ValueError("S3_ENDPOINT_URL 必须以 http:// 或 https:// 开头")
        return endpoint

    @model_validator(mode="after")
    def _validate_cross_fields(self) -> Settings:
        if not self.db_password.get_secret_value():
            raise ValueError("DB_PASSWORD 不能为空")
        if not self.s3_secret_key.get_secret_value():
            raise ValueError("S3_SECRET_KEY 不能为空")
        if self.db_pool_max_size < self.db_pool_min_size:
            raise ValueError("DB_POOL_MAX_SIZE 必须大于或等于 DB_POOL_MIN_SIZE")
        if self.lease_ttl_seconds < self.heartbeat_interval_seconds * 2:
            raise ValueError(
                "LEASE_TTL_SECONDS 至少应为 HEARTBEAT_INTERVAL_SECONDS 的 2 倍，"
                "否则一次心跳抖动就可能导致任务被重复抢占"
            )
        if self.rabbitmq_busy_retry_max_seconds < self.rabbitmq_busy_retry_seconds:
            raise ValueError("RABBITMQ_BUSY_RETRY_MAX_SECONDS 不能小于 RABBITMQ_BUSY_RETRY_SECONDS")
        if self.queue_backend == QueueBackendName.RABBITMQ and (
            self.rabbitmq_password is None or not self.rabbitmq_password.get_secret_value()
        ):
            raise ValueError("QUEUE_BACKEND=rabbitmq 时必须设置 RABBITMQ_PASSWORD")
        return self

    @property
    def queues(self) -> tuple[QueueName, ...]:
        """强类型形式的本 Worker 消费队列列表。"""

        return self.worker_queues

    def model_copy_safe(self) -> dict[str, Any]:
        """返回可安全写入日志的配置摘要（不包含任何密钥）。"""

        return {
            "service": self.service_name,
            "workerId": self.worker_id,
            "queueBackend": self.queue_backend,
            "workerQueues": list(self.worker_queues),
            "workerConcurrency": self.worker_concurrency,
            "metricsPort": self.metrics_port,
            "dbHost": self.db_host,
            "dbName": self.db_name,
            "s3Endpoint": self.s3_endpoint_url,
            "s3TerrainBucket": self.s3_terrain_bucket,
            "s3ModelsBucket": self.s3_models_bucket,
            "s3GravityBucket": self.s3_gravity_bucket,
        }
