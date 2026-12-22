"""RustFS / 标准 S3 访问封装、只读对象元数据与 GDAL ``/vsis3/`` 运行环境配置。"""

from __future__ import annotations

import os
from collections.abc import Mapping, MutableMapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from gis_map_server.config import Settings
from gis_map_server.logging_setup import get_logger, redact_secrets

logger = get_logger(__name__)

_NOT_FOUND_CODES = frozenset({"NoSuchKey", "NotFound", "404", "NoSuchObject"})


class StorageError(Exception):
    """对象存储访问异常基类。"""


class StorageInvalidKeyError(StorageError, ValueError):
    """对象 Key 不是合法的安全相对路径。"""


class StorageObjectNotFoundError(StorageError):
    """请求的 S3 对象不存在。"""


class StorageObjectTooLargeError(StorageError):
    """对象体积超过调用方允许的上限，已拒绝完整读取。"""


class StorageUnavailableError(StorageError):
    """对象存储连接失败、超时、鉴权失败或返回不可重试错误。"""


@dataclass(slots=True)
class StoredObject:
    """只读对象流与响应元数据；调用方或流式响应结束后必须调用 :meth:`close`。"""

    bucket: str
    key: str
    body: Any
    content_type: str | None = None
    content_encoding: str | None = None
    etag: str | None = None
    content_length: int | None = None

    def close(self) -> None:
        """幂等关闭底层响应流（例如 boto3 ``StreamingBody``），释放连接。"""

        close = getattr(self.body, "close", None)
        if callable(close):
            with suppress(Exception):
                close()


def validate_relative_object_key(key: str) -> str:
    """校验对象 Key 为安全相对路径并原样返回。

    拒绝空 Key、``..``、前导 ``/``、反斜杠、控制字符、``/vsi`` 虚拟文件系统前缀，
    以及空段或 ``.`` 段。对象 Key 永远只用于业务固定的只读桶，不接收任意桶名。
    """

    if not isinstance(key, str) or not key:
        raise StorageInvalidKeyError("对象 Key 必须是非空字符串")
    if ".." in key:
        raise StorageInvalidKeyError("对象 Key 禁止包含 ..")
    if key.startswith("/"):
        raise StorageInvalidKeyError("对象 Key 禁止前导 /")
    if "\\" in key:
        raise StorageInvalidKeyError("对象 Key 禁止反斜杠")
    if any(ord(char) < 32 or ord(char) == 127 for char in key):
        raise StorageInvalidKeyError("对象 Key 禁止控制字符")
    if "/vsi" in key.lower():
        raise StorageInvalidKeyError("对象 Key 禁止 /vsi 虚拟文件系统路径")
    if any(segment in ("", ".") for segment in key.split("/")):
        raise StorageInvalidKeyError("对象 Key 禁止空路径段或 . 路径段")
    return key


# 语义更短的别名，供只读资源 API 复用。
validate_relative_key = validate_relative_object_key


def tile_cache_key(layer_id: int, style_version: int, z: int, x: int, y: int) -> str:
    """生成持久化瓦片缓存 Key，严格为 ``{layerId}/{styleVersion}/{z}/{x}/{y}.png``。

    所有分段必须是非负整数，任何路径字符都会在类型/范围校验阶段被拒绝。
    """

    parts = (layer_id, style_version, z, x, y)
    if any(isinstance(part, bool) or not isinstance(part, int) or part < 0 for part in parts):
        raise ValueError("tile cache key 分段必须是非负整数")
    return f"{layer_id}/{style_version}/{z}/{x}/{y}.png"


def configure_gdal_s3_environment(
    settings: Settings, env: MutableMapping[str, str] | None = None
) -> None:
    """在进程启动时配置 GDAL ``/vsis3/`` 与 CURL 优化环境变量。

    仅使用 ``setdefault``，显式 ``AWS_*``/``GDAL_*`` 环境变量优先，便于 K8s 注入连接参数。
    核心目标：Mapnik 的 gdal 插件通过内网 S3 endpoint 直接对 COG 发起 HTTP Range 请求，
    禁止目录枚举、仅允许 .tif/.tiff、强制 path-style 访问 RustFS。
    """

    target: MutableMapping[str, str] = os.environ if env is None else env
    endpoint = settings.s3_endpoint.strip()
    if endpoint:
        parsed = urlparse(endpoint if "://" in endpoint else f"http://{endpoint}")
        if parsed.netloc:
            target.setdefault("AWS_S3_ENDPOINT", parsed.netloc)
            target.setdefault("AWS_HTTPS", "YES" if parsed.scheme.lower() == "https" else "NO")
    else:
        target.setdefault("AWS_HTTPS", "YES")
    target.setdefault("AWS_VIRTUAL_HOSTING", "FALSE")
    target.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    target.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.tiff")

    access_key = settings.s3_access_key.get_secret_value()
    secret_key = settings.s3_secret_key.get_secret_value()
    if access_key:
        target.setdefault("AWS_ACCESS_KEY_ID", access_key)
    if secret_key:
        target.setdefault("AWS_SECRET_ACCESS_KEY", secret_key)
    if settings.s3_region:
        target.setdefault("AWS_REGION", settings.s3_region)
        target.setdefault("AWS_DEFAULT_REGION", settings.s3_region)


class S3Storage:
    """对 boto3 S3 client 的薄封装，统一错误语义、体积保护与缓存 Key 约定。"""

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client if client is not None else self._build_client(settings)

    @staticmethod
    def _build_client(settings: Settings) -> Any:
        """根据配置构建启用 path-style 与标准重试的 boto3 S3 client。"""

        config = Config(
            signature_version="s3v4",
            s3={"addressing_style": "path" if settings.s3_path_style else "virtual"},
            connect_timeout=settings.s3_connect_timeout_s,
            read_timeout=settings.s3_read_timeout_s,
            retries={"max_attempts": settings.s3_max_attempts, "mode": "standard"},
            max_pool_connections=32,
        )
        kwargs: dict[str, Any] = {
            "service_name": "s3",
            "region_name": settings.s3_region,
            "config": config,
        }
        if settings.s3_endpoint:
            kwargs["endpoint_url"] = settings.s3_endpoint
        access_key = settings.s3_access_key.get_secret_value()
        secret_key = settings.s3_secret_key.get_secret_value()
        if access_key:
            kwargs["aws_access_key_id"] = access_key
        if secret_key:
            kwargs["aws_secret_access_key"] = secret_key
        return boto3.client(**kwargs)

    def _secrets(self) -> tuple[str, ...]:
        return (
            self._settings.s3_access_key.get_secret_value(),
            self._settings.s3_secret_key.get_secret_value(),
        )

    def _log_storage_error(
        self, operation: str, bucket: str, key: str | None, exc: Exception
    ) -> None:
        """只记录脱敏后的错误类型与对象位置，不记录响应体或凭据。"""

        safe_message = redact_secrets(str(exc), self._secrets())[:500]
        logger.warning(
            "s3_operation_failed",
            operation=operation,
            bucket=bucket,
            object_key=key,
            error_type=type(exc).__name__,
            error=safe_message,
        )

    def get_object(self, bucket: str, key: str, *, max_bytes: int) -> bytes:
        """读取完整对象，并在读取前/读取中双重限制体积。

        ``max_bytes`` 用于限制样式 XML/SVG 与缓存瓦片，防止被超大对象拖垮内存。
        不存在抛 :class:`StorageObjectNotFoundError`，超限抛
        :class:`StorageObjectTooLargeError`，其余上游错误抛 :class:`StorageUnavailableError`。
        """

        stored = self.open_object(bucket, key)
        try:
            declared_size = stored.content_length
            if declared_size is not None and declared_size > max_bytes:
                raise StorageObjectTooLargeError("对象体积超过允许上限")
            data = stored.body.read(max_bytes + 1)
            if not isinstance(data, (bytes, bytearray, memoryview)):
                raise StorageUnavailableError("对象存储返回了非二进制响应体")
            payload = bytes(data)
            if len(payload) > max_bytes:
                raise StorageObjectTooLargeError("对象体积超过允许上限")
            return payload
        except StorageError:
            raise
        except (BotoCoreError, OSError, TimeoutError, ValueError) as exc:
            self._log_storage_error("get_object", bucket, key, exc)
            raise StorageUnavailableError("对象存储暂不可用") from exc
        finally:
            stored.close()

    def open_object(self, bucket: str, key: str) -> StoredObject:
        """打开只读对象流并返回元数据，不把完整对象读入内存。

        返回值携带 ``body``（可迭代读取的流）、``content_type``、``content_encoding``、
        ``etag`` 与 ``content_length``；调用方负责关闭。Key 先经过统一的相对路径校验，
        不存在的对象映射为 :class:`StorageObjectNotFoundError`。
        """

        normalized = validate_relative_object_key(key)
        try:
            response = self._client.get_object(Bucket=bucket, Key=normalized)
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if error_code in _NOT_FOUND_CODES or status == 404:
                raise StorageObjectNotFoundError("对象不存在") from exc
            self._log_storage_error("get_object", bucket, normalized, exc)
            raise StorageUnavailableError("对象存储读取失败") from exc
        except (BotoCoreError, OSError, TimeoutError, ValueError) as exc:
            self._log_storage_error("get_object", bucket, normalized, exc)
            raise StorageUnavailableError("对象存储暂不可用") from exc
        body = response.get("Body")
        if body is None:
            raise StorageUnavailableError("对象存储返回了空的响应体")
        try:
            content_length = (
                int(response["ContentLength"])
                if response.get("ContentLength") is not None
                else None
            )
        except (TypeError, ValueError):
            content_length = None
        return StoredObject(
            bucket=bucket,
            key=normalized,
            body=body,
            content_type=response.get("ContentType"),
            content_encoding=response.get("ContentEncoding"),
            etag=response.get("ETag"),
            content_length=content_length,
        )

    def put_object(self, bucket: str, key: str, body: bytes, *, content_type: str) -> None:
        """写入对象（仅用于可选 ``gis-tiles`` 持久化缓存）。失败统一抛上游异常。"""

        normalized = validate_relative_object_key(key)
        try:
            self._client.put_object(
                Bucket=bucket,
                Key=normalized,
                Body=body,
                ContentType=content_type,
            )
        except (ClientError, BotoCoreError, OSError, TimeoutError) as exc:
            self._log_storage_error("put_object", bucket, key, exc)
            raise StorageUnavailableError("对象存储写入失败") from exc

    def get_tile(self, layer_id: int, style_version: int, z: int, x: int, y: int) -> bytes | None:
        """读取二级瓦片缓存；对象不存在返回 ``None``，其余存储错误向上抛出。"""

        key = tile_cache_key(layer_id, style_version, z, x, y)
        try:
            return self.get_object(
                self._settings.s3_tiles_bucket, key, max_bytes=self._settings.tile_cache_max_bytes
            )
        except StorageObjectNotFoundError:
            return None

    def put_tile(
        self, layer_id: int, style_version: int, z: int, x: int, y: int, png: bytes
    ) -> None:
        """写入二级瓦片缓存，Key 严格遵循 ``{layerId}/{styleVersion}/{z}/{x}/{y}.png``。"""

        key = tile_cache_key(layer_id, style_version, z, x, y)
        self.put_object(
            self._settings.s3_tiles_bucket,
            key,
            png,
            content_type="image/png",
        )

    def head_styles_bucket(self) -> None:
        """就绪探针使用：检查只读样式桶是否可达/可访问。"""

        try:
            self._client.head_bucket(Bucket=self._settings.s3_styles_bucket)
        except (ClientError, BotoCoreError, OSError, TimeoutError) as exc:
            self._log_storage_error("head_bucket", self._settings.s3_styles_bucket, None, exc)
            raise StorageUnavailableError("样式桶不可访问") from exc

    def close(self) -> None:
        """释放 boto3 连接池（测试注入的 fake client 可无 close 方法）。"""

        close = getattr(self._client, "close", None)
        if callable(close):
            with suppress(Exception):  # pragma: no cover - 清理阶段忽略
                close()


def resolve_s3_settings_summary(settings: Settings) -> Mapping[str, object]:
    """返回可安全写入日志的 S3 配置摘要（不含访问密钥）。"""

    return {
        "endpoint": settings.s3_endpoint,
        "bucket_styles": settings.s3_styles_bucket,
        "bucket_cog": settings.s3_cog_bucket,
        "bucket_tiles": settings.s3_tiles_bucket,
        "bucket_terrain": settings.s3_terrain_bucket,
        "bucket_models": settings.s3_models_bucket,
        "bucket_gravity": settings.s3_gravity_bucket,
        "path_style": settings.s3_path_style,
        "tile_cache_backend": settings.tile_cache_backend,
    }
