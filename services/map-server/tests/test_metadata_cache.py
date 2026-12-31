"""元数据缓存与发布目录测试：内存 LRU+TTL、版本提示回源、损坏降级与 Redis fail-open。"""

from __future__ import annotations

from typing import Any

from redis.exceptions import RedisError

import gis_map_server.cache.metadata as metadata_module
from conftest import make_layer
from gis_map_server.cache.metadata import (
    LAYER_KEY_PREFIX,
    LAYERS_LIST_KEY,
    LayerCatalog,
    MemoryMetadataCache,
    RedisMetadataCache,
    create_metadata_cache,
)


class MemoryRepo:
    """LayerCatalog 所需的只读目录仓储替身。"""

    def __init__(self, layers: list) -> None:
        self.layers = {layer.slug: layer for layer in layers}
        self.get_calls: list[str] = []
        self.list_calls = 0

    async def get_layer_by_slug(self, slug: str):
        self.get_calls.append(slug)
        return self.layers.get(slug)

    async def list_publishable_layers(self):
        self.list_calls += 1
        return list(self.layers.values())


class BrokenCache:
    async def get(self, key: str):
        raise RuntimeError("cache backend crashed")

    async def set(self, key: str, value: str, ttl_s: int):
        raise RuntimeError("cache backend crashed")

    async def close(self):
        return None


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


async def test_memory_cache_lru_eviction_and_ttl_expiry():
    clock = FakeClock()
    cache = MemoryMetadataCache(max_entries=2, clock=clock)
    await cache.set("a", "1", ttl_s=10)
    await cache.set("b", "2", ttl_s=10)
    assert await cache.get("a") == "1"  # a 变为最近使用
    await cache.set("c", "3", ttl_s=10)
    assert await cache.get("b") is None
    assert await cache.get("a") == "1"
    assert await cache.get("c") == "3"
    assert len(cache) == 2
    clock.advance(11)
    assert await cache.get("a") is None
    assert await cache.get("c") is None
    assert len(cache) == 0
    await cache.close()
    await cache.set("x", "y", ttl_s=1)
    await cache.close()
    assert len(cache) == 0


async def test_layer_catalog_memory_cache_ttl_and_negative_results_not_cached():
    clock = FakeClock()
    cache = MemoryMetadataCache(max_entries=8, clock=clock)
    published = make_layer()
    disabled = make_layer(id=2, slug="disabled", enabled=False)
    pending = make_layer(id=3, slug="pending", status="processing")
    repo = MemoryRepo([published, disabled, pending])
    catalog = LayerCatalog(repo, cache, ttl_s=30)

    assert await catalog.get_layer("parks") == published
    assert await catalog.get_layer("parks") == published
    assert repo.get_calls == ["parks"]
    assert await catalog.get_layer("disabled") is None
    assert await catalog.get_layer("disabled") is None
    assert repo.get_calls == ["parks", "disabled", "disabled"]
    assert await catalog.get_layer("pending") is None
    assert await catalog.get_layer("missing") is None
    assert await catalog.get_layer("missing") is None
    # 不可发布图层与不存在图层不应被缓存。
    assert await cache.get(f"{LAYER_KEY_PREFIX}disabled") is None
    assert await cache.get(f"{LAYER_KEY_PREFIX}missing") is None

    clock.advance(31)
    assert await catalog.get_layer("parks") == published
    assert repo.get_calls.count("parks") == 2
    await catalog.close()


async def test_layer_catalog_version_hint_bypasses_stale_cache():
    clock = FakeClock()
    cache = MemoryMetadataCache(max_entries=8, clock=clock)
    v1 = make_layer(style_version=1)
    repo = MemoryRepo([v1])
    catalog = LayerCatalog(repo, cache, ttl_s=300)
    assert (await catalog.get_layer("parks")).style_version == 1
    repo.layers["parks"] = make_layer(style_version=2)
    # 没有版本提示时仍命中短 TTL 旧缓存。
    assert (await catalog.get_layer("parks")).style_version == 1
    # 新版本 URL 的 ?v=2 强制回源，立即看到新样式版本。
    fresh = await catalog.get_layer("parks", version_hint=2)
    assert fresh.style_version == 2
    assert repo.get_calls == ["parks", "parks"]
    # 新版本已缓存，同一提示不再回源。
    assert (await catalog.get_layer("parks", version_hint=2)).style_version == 2
    assert (await catalog.get_layer("parks")).style_version == 2
    assert repo.get_calls == ["parks", "parks"]
    # 显式提示不存在的新版本时目录回源返回当前版本，由路由层判定 404。
    current = await catalog.get_layer("parks", version_hint=99)
    assert current.style_version == 2
    assert repo.get_calls == ["parks", "parks", "parks"]


async def test_layer_catalog_list_layers_filters_and_caches_until_ttl():
    clock = FakeClock()
    cache = MemoryMetadataCache(max_entries=8, clock=clock)
    first = make_layer()
    disabled = make_layer(id=2, slug="disabled", enabled=False)
    repo = MemoryRepo([first, disabled])
    catalog = LayerCatalog(repo, cache, ttl_s=20)
    layers = await catalog.list_layers()
    assert [layer.slug for layer in layers] == ["parks"]
    assert repo.list_calls == 1
    assert await cache.get(LAYERS_LIST_KEY) is not None
    assert [layer.slug for layer in await catalog.list_layers()] == ["parks"]
    assert repo.list_calls == 1
    repo.layers["new"] = make_layer(id=3, slug="new", dataset_id=30)
    assert [layer.slug for layer in await catalog.list_layers()] == ["parks"]
    clock.advance(21)
    assert [layer.slug for layer in await catalog.list_layers()] == ["parks", "new"]
    assert repo.list_calls == 2
    await catalog.close()


async def test_layer_catalog_falls_back_to_repo_for_corrupt_cache_and_cache_failures():
    repo = MemoryRepo([make_layer()])
    cache = MemoryMetadataCache(max_entries=8)
    await cache.set(f"{LAYER_KEY_PREFIX}parks", "{broken-json", ttl_s=30)
    await cache.set(LAYERS_LIST_KEY, '{"not":"a list"}', ttl_s=30)
    catalog = LayerCatalog(repo, cache, ttl_s=30)
    assert (await catalog.get_layer("parks")).slug == "parks"
    assert [layer.slug for layer in await catalog.list_layers()] == ["parks"]
    assert repo.get_calls == ["parks"]
    assert repo.list_calls == 1

    # 缓存读写抛异常时，目录服务仍应回源 PG 并正常返回。
    broken_repo = MemoryRepo([make_layer()])
    broken_catalog = LayerCatalog(broken_repo, BrokenCache(), ttl_s=30)
    assert (await broken_catalog.get_layer("parks")).slug == "parks"
    assert [layer.slug for layer in await broken_catalog.list_layers()] == ["parks"]
    assert broken_repo.get_calls == ["parks"]
    assert broken_repo.list_calls == 1


async def test_redis_metadata_cache_fail_open_and_key_prefix(monkeypatch):
    created: dict[str, Any] = {}

    class FakeAsyncRedis:
        def __init__(self) -> None:
            self.values: dict[str, str] = {}
            self.fail = False
            self.closed = False

        async def get(self, key: str) -> str | None:
            if self.fail:
                raise RedisError("redis unavailable")
            return self.values.get(key)

        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            if self.fail:
                raise RedisError("redis unavailable")
            self.values[key] = value
            return True

        async def aclose(self) -> None:
            self.closed = True

    fake = FakeAsyncRedis()

    def fake_from_url(url: str, **kwargs: object) -> FakeAsyncRedis:
        created["url"] = url
        created["kwargs"] = kwargs
        return fake

    monkeypatch.setattr(metadata_module.Redis, "from_url", fake_from_url)
    cache = RedisMetadataCache(
        url="redis://cache.internal:6379/2",
        key_prefix="gis-map-test",
        connect_timeout_s=0.2,
        socket_timeout_s=0.3,
    )
    assert created["url"] == "redis://cache.internal:6379/2"
    assert created["kwargs"]["decode_responses"] is True
    assert created["kwargs"]["socket_connect_timeout"] == 0.2
    await cache.set("layer:parks", "value", ttl_s=30)
    assert fake.values == {"gis-map-test:layer:parks": "value"}
    assert await cache.get("layer:parks") == "value"
    fake.fail = True
    assert await cache.get("layer:parks") is None
    await cache.set("layer:parks", "ignored", ttl_s=30)  # fail-open，不抛异常
    await cache.close()
    assert fake.closed is True


def test_create_metadata_cache_switches_backend_by_setting(settings_factory):
    memory = create_metadata_cache(settings_factory(metadata_cache_backend="memory"))
    assert isinstance(memory, MemoryMetadataCache)
    redis_cache = create_metadata_cache(
        settings_factory(
            metadata_cache_backend="redis",
            redis_url="redis://cache.internal:6379/1",
            redis_key_prefix="gis-test",
        )
    )
    assert isinstance(redis_cache, RedisMetadataCache)
