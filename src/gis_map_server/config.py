"""环境变量驱动的配置模型（pydantic-settings）。"""

from __future__ import annotations

import string
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """gis-map-server 全量运行配置。

    所有字段均可通过同名大写环境变量覆盖（如 ``PG_READ_HOST``、``MAP_CACHE_SIZE``），
    也支持项目根目录下的 ``.env`` 文件。字段默认值面向本地联调；生产环境请显式注入
    只读数据库口令与对象存储密钥，切勿把真实口令写入镜像或样式 XML。
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---- 应用与可观测性 ----
    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_access: bool = True
    service_title: str = "GIS Map Server"
    service_abstract: str = "Read-only OGC map tile and feature serving plane powered by Mapnik."
    public_base_url: str | None = None
    root_path: str = ""
    # 只读地图资源（/tiles、/ogc、/terrain、/3dtiles）的 CORS 允许源，逗号分隔；
    # 默认 "*" 支持下层前端/Cesium 浏览器直读；生产可收敛为实际前端来源。
    # 本服务不使用 Cookie 鉴权（私有图层由网关透传 Authorization/X-API-Key），
    # 因此 CORS 不启用 allow_credentials。
    cors_allow_origins: str = "*"

    # ---- PostgreSQL / PostGIS 只读契约（PgBouncer → 只读从库） ----
    pg_read_host: str = "127.0.0.1"
    pg_read_port: int = Field(default=5432, ge=1, le=65535)
    pg_read_db: str = "gis_console"
    pg_read_user: str = "gis_map_ro"
    pg_read_password: SecretStr = SecretStr("")
    pg_read_sslmode: Literal[
        "disable", "allow", "prefer", "require", "verify-ca", "verify-full"
    ] = "prefer"
    pg_read_connect_timeout_s: float = Field(default=5.0, gt=0, le=60)
    pg_read_pool_min_size: int = Field(default=1, ge=0, le=100)
    pg_read_pool_max_size: int = Field(default=8, ge=1, le=200)
    pg_read_pool_timeout_s: float = Field(default=5.0, gt=0, le=60)
    pg_read_statement_timeout_ms: int = Field(default=10_000, ge=100, le=600_000)
    pg_read_application_name: str = "gis-map-server"
    table_schema_cache_ttl_s: int = Field(default=300, ge=0, le=86_400)

    # ---- RustFS / 标准 S3 ----
    s3_endpoint: str = "http://127.0.0.1:9000"
    s3_region: str = "us-east-1"
    s3_access_key: SecretStr = SecretStr("")
    s3_secret_key: SecretStr = SecretStr("")
    s3_path_style: bool = True
    s3_styles_bucket: str = "gis-styles"
    s3_cog_bucket: str = "gis-cog"
    s3_tiles_bucket: str = "gis-tiles"
    s3_terrain_bucket: str = "gis-terrain"
    s3_models_bucket: str = "gis-models"
    # 重力数据（gravity_field）的只读对象桶（默认与 COG 共用 gis-cog）。
    s3_gravity_bucket: str = "gis-cog"
    s3_connect_timeout_s: float = Field(default=3.0, gt=0, le=60)
    s3_read_timeout_s: float = Field(default=15.0, gt=0, le=120)
    s3_max_attempts: int = Field(default=3, ge=1, le=10)
    tile_cache_backend: Literal["none", "s3"] = "none"
    tile_cache_max_bytes: int = Field(default=32 * 1024 * 1024, ge=1024, le=256 * 1024 * 1024)

    # ---- 元数据缓存 ----
    metadata_cache_backend: Literal["memory", "redis"] = "memory"
    metadata_cache_ttl_s: int = Field(default=30, ge=1, le=3600)
    metadata_cache_max_entries: int = Field(default=1024, ge=1, le=100_000)
    redis_url: str = "redis://127.0.0.1:6379/0"
    redis_key_prefix: str = "gis-map-server"
    redis_connect_timeout_s: float = Field(default=0.5, gt=0, le=10)
    redis_socket_timeout_s: float = Field(default=0.5, gt=0, le=10)

    # ---- Mapnik 渲染与进程内缓存 ----
    map_cache_size: int = Field(default=64, ge=1, le=4096)
    tile_buffer_size: int = Field(default=64, ge=0, le=512)
    style_cache_dir: Path = Path("./.cache/styles")
    # 兼容保留：样式 XML 的实际对象 Key 直接取 gis_layers.style_key，不再套用该模板。
    style_xml_key_template: str = "styles/{style_key}/v{style_version}/style.xml"
    style_xml_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    style_svg_max_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=32 * 1024 * 1024)
    font_directory: Path = Path("/usr/share/fonts")

    # ---- OGC / 瓦片硬保护限额 ----
    max_map_width: int = Field(default=2048, ge=1, le=8192)
    max_map_height: int = Field(default=2048, ge=1, le=8192)
    min_map_dimension: int = Field(default=16, ge=1, le=2048)
    # GetFeatureInfo 只做像素→坐标换算，不实际渲染画布；与 GetMap 的 2048 渲染上限解耦，
    # 支持宽屏/高分屏前端直接上报逻辑画布尺寸（避免 2116×1183 之类请求被误拒）。
    max_feature_info_dimension: int = Field(default=16384, ge=1, le=65536)
    max_wms_layers: int = Field(default=16, ge=1, le=64)
    max_tile_zoom: int = Field(default=20, ge=0, le=20)
    max_wfs_features: int = Field(default=1000, ge=1, le=100_000)
    wfs_default_count: int = Field(default=100, ge=1, le=100_000)
    max_feature_info_features: int = Field(default=50, ge=1, le=1000)
    gfi_default_feature_count: int = Field(default=10, ge=1, le=1000)
    style_max_svg_assets: int = Field(default=64, ge=1, le=512)
    readiness_timeout_s: float = Field(default=3.0, gt=0, le=30)

    @field_validator("public_base_url")
    @classmethod
    def _normalize_public_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().rstrip("/")
        if not cleaned:
            return None
        if not cleaned.lower().startswith(("http://", "https://")):
            raise ValueError("PUBLIC_BASE_URL 必须以 http:// 或 https:// 开头")
        return cleaned

    @field_validator("root_path")
    @classmethod
    def _normalize_root_path(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or cleaned == "/":
            return ""
        return "/" + cleaned.strip("/")

    @field_validator("s3_endpoint")
    @classmethod
    def _normalize_s3_endpoint(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @field_validator("style_xml_key_template")
    @classmethod
    def _validate_style_template(cls, value: str) -> str:
        cleaned = value.strip()
        fields: set[str] = set()
        try:
            parsed = list(string.Formatter().parse(cleaned))
        except ValueError as exc:
            raise ValueError("STYLE_XML_KEY_TEMPLATE 不是合法的格式模板") from exc
        for _literal, field_name, _format_spec, conversion in parsed:
            if field_name is None:
                continue
            if field_name not in {"style_key", "style_version"} or conversion:
                raise ValueError(
                    "STYLE_XML_KEY_TEMPLATE 仅允许 {style_key} 与 {style_version} 占位符"
                )
            fields.add(field_name)
        if fields != {"style_key", "style_version"}:
            raise ValueError("STYLE_XML_KEY_TEMPLATE 必须同时包含 {style_key} 与 {style_version}")
        if not cleaned or cleaned.startswith("/"):
            raise ValueError("STYLE_XML_KEY_TEMPLATE 不能为空或以 / 开头")
        return cleaned

    @field_validator("style_cache_dir", "font_directory")
    @classmethod
    def _expand_path(cls, value: Path) -> Path:
        return value.expanduser()

    @model_validator(mode="after")
    def _validate_consistency(self) -> Settings:
        if self.pg_read_pool_min_size > self.pg_read_pool_max_size:
            raise ValueError("PG_READ_POOL_MIN_SIZE 不能大于 PG_READ_POOL_MAX_SIZE")
        if self.min_map_dimension > min(self.max_map_width, self.max_map_height):
            raise ValueError("MIN_MAP_DIMENSION 不能大于 MAX_MAP_WIDTH / MAX_MAP_HEIGHT")
        # 默认条数跟随上限收缩，便于仅覆盖 *_MAX_* 环境变量进行压测或降级。
        if self.wfs_default_count > self.max_wfs_features:
            self.wfs_default_count = self.max_wfs_features
        if self.gfi_default_feature_count > self.max_feature_info_features:
            self.gfi_default_feature_count = self.max_feature_info_features
        return self

    def model_dump_safe(self) -> dict[str, Any]:
        """导出可安全写入启动日志的配置摘要（密钥始终脱敏）。"""

        return self.model_dump(
            mode="json",
            exclude={"pg_read_password", "s3_access_key", "s3_secret_key", "redis_url"},
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """返回进程级单例配置；测试可调用 ``get_settings.cache_clear()`` 后重建。"""

    return Settings()
