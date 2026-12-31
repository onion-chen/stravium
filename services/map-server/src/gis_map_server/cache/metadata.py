"""图层元数据缓存：进程内 LRU+TTL 或可选 Redis（失败自动回源 PG）。"""

from __future__ import annotations

import json
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol

from redis.asyncio import Redis
from redis.exceptions import RedisError

from gis_map_server.config import Settings
from gis_map_server.logging_setup import get_logger
from gis_map_server.models import LayerRecord

if TYPE_CHECKING:  # pragma: no cover
    from gis_map_server.db.catalog_repo import CatalogRepo

logger = get_logger(__name__)

LAYER_KEY_PREFIX = "layer:"
LAYERS_LIST_KEY = "layers:publishable"


class MetadataCache(Protocol):
    """元数据缓存的最小异步接口（字符串值 + 秒级 TTL）。"""

    async def get(self, key: str) -> str | None: ...

    async def set(self, key: str, value: str, ttl_s: int) -> None: ...

    async def close(self) -> None: ...


class MemoryMetadataCache:
    """进程内短 TTL LRU 缓存；适合单实例或每个 Worker 独立缓存。"""

    def __init__(
        self,
        *,
        max_entries: int = 1024,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_entries = max(1, max_entries)
        self._clock = clock
        self._entries: OrderedDict[str, tuple[float, str]] = OrderedDict()

    async def get(self, key: str) -> str | None:
        """命中时刷新 LRU 次序；已过期条目立即清除并返回 None。"""

        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at <= self._clock():
            self._entries.pop(key, None)
            return None
        self._entries.move_to_end(key)
        return value

    async def set(self, key: str, value: str, ttl_s: int) -> None:
        """写入/覆盖条目，并在超出容量时淘汰最久未使用的条目。"""

        now = self._clock()
        expires_at = now + max(1, ttl_s)
        self._entries[key] = (expires_at, value)
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    async def close(self) -> None:
        """释放内存中的缓存项。"""

        self._entries.clear()

    def __len__(self) -> int:
        """当前（含可能已过期但尚未清理的）条目数量，用于诊断与测试。"""

        return len(self._entries)


class RedisMetadataCache:
    """Redis 元数据缓存；Redis 故障时 fail-open（返回未命中，由调用方回源 PG）。

    使用 ``decode_responses=True``，值均为 JSON 文本。键带 ``REDIS_KEY_PREFIX`` 前缀，
    便于多个环境共享 Redis 时隔离。
    """

    def __init__(
        self,
        *,
        url: str,
        key_prefix: str,
        connect_timeout_s: float = 0.5,
        socket_timeout_s: float = 0.5,
    ) -> None:
        self._key_prefix = key_prefix.strip(":")
        self._client: Redis = Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=connect_timeout_s,
            socket_timeout=socket_timeout_s,
            health_check_interval=30,
            retry_on_timeout=False,
        )

    def _key(self, key: str) -> str:
        return f"{self._key_prefix}:{key}" if self._key_prefix else key

    async def get(self, key: str) -> str | None:
        """读取 Redis 字符串；连接/协议错误只记告警并降级为未命中。"""

        try:
            value = await self._client.get(self._key(key))
            return value if isinstance(value, str) else None
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning(
                "metadata_cache_read_failed",
                backend="redis",
                error_type=type(exc).__name__,
            )
            return None

    async def set(self, key: str, value: str, ttl_s: int) -> None:
        """写入带 TTL 的字符串；失败只记告警，不影响请求处理。"""

        try:
            await self._client.set(self._key(key), value, ex=max(1, ttl_s))
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning(
                "metadata_cache_write_failed",
                backend="redis",
                error_type=type(exc).__name__,
            )

    async def close(self) -> None:
        """关闭 Redis 连接池。"""

        aclose = getattr(self._client, "aclose", None)
        if callable(aclose):
            await aclose()
        else:  # pragma: no cover - 兼容旧 redis-py
            await self._client.close()


def create_metadata_cache(settings: Settings) -> MetadataCache:
    """按 ``METADATA_CACHE_BACKEND`` 构建缓存实例（memory 或 redis）。"""

    if settings.metadata_cache_backend == "redis":
        return RedisMetadataCache(
            url=settings.redis_url,
            key_prefix=settings.redis_key_prefix,
            connect_timeout_s=settings.redis_connect_timeout_s,
            socket_timeout_s=settings.redis_socket_timeout_s,
        )
    return MemoryMetadataCache(max_entries=settings.metadata_cache_max_entries)


class LayerCatalog:
    """面向路由层的发布目录：短 TTL 缓存 + 只读 PG 回源 + enabled/ready 门禁。

    - ``get_layer(slug, version_hint=v)``：携带显式样式版本号的瓦片请求若发现缓存
      版本不一致，会跳过陈旧缓存直接回源；这样控制面推进 ``style_version`` 后，
      新版本 URL 无需等待 TTL 或广播清缓存即可生效。
    - ``list_layers()``：供 WMS/WFS GetCapabilities 使用的发布图层列表，同样短 TTL
      缓存；WMS/WFS 无版本参数，元数据传播上限为 ``METADATA_CACHE_TTL_S``。
    """

    def __init__(
        self,
        repo: CatalogRepo,
        cache: MetadataCache,
        *,
        ttl_s: int = 30,
    ) -> None:
        self._repo = repo
        self._cache = cache
        self._ttl_s = ttl_s

    @staticmethod
    def _encode(record: LayerRecord) -> str:
        return json.dumps(record.to_cache_dict(), ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _decode_layer(raw: str) -> LayerRecord | None:
        try:
            payload: Any = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("缓存载荷不是 JSON 对象")
            return LayerRecord.from_cache_dict(payload)
        except (json.JSONDecodeError, TypeError, ValueError, KeyError):
            logger.warning("metadata_cache_corrupt_layer")
            return None

    def _decode_layers(self, raw: str) -> list[LayerRecord] | None:
        try:
            payload: Any = json.loads(raw)
            if not isinstance(payload, list):
                raise ValueError("缓存载荷不是 JSON 数组")
            records = [LayerRecord.from_cache_dict(item) for item in payload]
        except (json.JSONDecodeError, TypeError, ValueError, KeyError):
            logger.warning("metadata_cache_corrupt_layers")
            return None
        return [record for record in records if record.is_publishable]

    async def _cache_get(self, key: str) -> str | None:
        try:
            return await self._cache.get(key)
        except Exception as exc:  # 缓存实现不应拖垮主流程
            logger.warning(
                "metadata_cache_get_unexpected_error",
                error_type=type(exc).__name__,
            )
            return None

    async def _cache_set(self, key: str, value: str) -> None:
        try:
            await self._cache.set(key, value, self._ttl_s)
        except (TypeError, ValueError):
            logger.warning("metadata_cache_serialization_failed")
        except Exception as exc:
            logger.warning(
                "metadata_cache_set_unexpected_error",
                error_type=type(exc).__name__,
            )

    async def get_layer(self, slug: str, *, version_hint: int | None = None) -> LayerRecord | None:
        """按 slug 返回已发布图层；禁用、数据集未 ready 或不存在均返回 None。

        当 ``version_hint`` 非空且与缓存中的 ``style_version`` 不一致时，直接回源只读
        PG 获取最新版本，避免新版本瓦片 URL 被旧缓存误判为版本冲突。
        """

        cache_key = f"{LAYER_KEY_PREFIX}{slug}"
        cached_raw = await self._cache_get(cache_key)
        if cached_raw is not None:
            cached = self._decode_layer(cached_raw)
            if (
                cached is not None
                and cached.is_publishable
                and (version_hint is None or cached.style_version == version_hint)
            ):
                return cached

        record = await self._repo.get_layer_by_slug(slug)
        if record is None or not record.is_publishable:
            return None
        await self._cache_set(cache_key, self._encode(record))
        return record

    async def list_layers(self) -> list[LayerRecord]:
        """返回所有 ``enabled=true`` 且数据集 ``status='ready'`` 的发布图层。"""

        cached_raw = await self._cache_get(LAYERS_LIST_KEY)
        if cached_raw is not None:
            cached = self._decode_layers(cached_raw)
            if cached is not None:
                return cached

        records = [
            record for record in await self._repo.list_publishable_layers() if record.is_publishable
        ]
        try:
            payload = json.dumps(
                [record.to_cache_dict() for record in records],
                ensure_ascii=False,
                separators=(",", ":"),
            )
        except (TypeError, ValueError):
            logger.warning("metadata_cache_serialization_failed", scope="layers_list")
            return records
        await self._cache_set(LAYERS_LIST_KEY, payload)
        return records

    async def close(self) -> None:
        """关闭底层缓存连接（通常由应用 lifespan 调用）。"""

        await self._cache.close()
