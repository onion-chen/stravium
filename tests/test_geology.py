"""地质模型分发测试：/geology 的图层归属、MIME、缓存、HEAD、CORS 与防穿越。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import FakeCatalog, make_layer
from gis_map_server.api.common import IMMUTABLE_CACHE_CONTROL, SHORT_CACHE_CONTROL
from gis_map_server.storage.s3_client import (
    StorageError,
    StorageInvalidKeyError,
    StorageObjectNotFoundError,
    StorageUnavailableError,
)

_NGINX_CONF = Path(__file__).resolve().parents[1] / "deploy" / "nginx" / "gis-map-server.conf"


def _geology_layer(**overrides: Any):
    defaults: dict[str, Any] = {
        "id": 21,
        "slug": "geo-site",
        "name": "工程地质模型",
        "dataset_id": 10,
        "style_key": None,
        "style_version": 5,
        "category": "geology",
        "service_type": "geology_model",
        "service_version": "1.0",
        "artifact_key": "geology/10/manifest.json",
        "table_name": None,
        "srid": 4326,
        "bbox": (116.0, 39.0, 117.0, 40.0),
        "center_lng": 116.4,
        "center_lat": 39.9,
        "center_alt": 0.0,
    }
    defaults.update(overrides)
    return make_layer(**defaults)


def _geology_ctx(app_factory, layers=None, *, catalog=None, settings=None):
    ctx = app_factory(layers=layers or [_geology_layer()], catalog=catalog, settings=settings)

    def put(key: str, data: bytes, **metadata: Any) -> None:
        pair = (ctx.settings.s3_models_bucket, key)
        ctx.storage.objects[pair] = data
        if metadata:
            ctx.storage.object_metadata[pair] = metadata

    ctx.put_object = put
    return ctx


class RecordingCatalog(FakeCatalog):
    """记录 ``list_layers`` 调用次数，用于断言非法请求不触达目录与对象存储。"""

    def __init__(self, layers: list[Any]) -> None:
        super().__init__(layers)
        self.list_calls = 0

    async def list_layers(self):
        self.list_calls += 1
        return await super().list_layers()


class UnfilteredCatalog(FakeCatalog):
    """模拟未预过滤的目录实现：list_layers 原样返回全部图层，由路由自行判定可发布性。"""

    async def list_layers(self):
        return list(self.layers.values())


class StaleGeologyCatalog(FakeCatalog):
    """模拟短 TTL 缓存：list_layers 返回旧版本，get_layer 回源返回新版本。"""

    def __init__(self, listed: list[Any], fresh: list[Any]) -> None:
        super().__init__(listed)
        self.fresh = {layer.slug: layer for layer in fresh}
        self.refresh_calls: list[tuple[str, int | None]] = []

    async def get_layer(self, slug: str, *, version_hint: int | None = None):
        self.refresh_calls.append((slug, version_hint))
        return self.fresh.get(slug)


def _raw_path_client(app, raw_path: str) -> TestClient:
    """绕过 httpx 的 URL 规范化，按“已解码但未经路径清洗”的原始路径发送请求。"""

    async def asgi(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "path": raw_path, "raw_path": raw_path.encode("latin-1")}
        await app(scope, receive, send)

    return TestClient(asgi)


def test_geology_model_assets_mime_cache_etag_cors_and_bucket_confinement(app_factory):
    ctx = _geology_ctx(app_factory)
    resources: dict[str, tuple[bytes, str]] = {
        "geology/10/manifest.json": (
            b'{"schemaVersion":1,"origin":{"lng":116.4,"lat":39.9,"alt":0.0}}',
            "application/json; charset=utf-8",
        ),
        "geology/10/boreholes.json": (
            b'{"boreholes":[],"survey":[]}',
            "application/json; charset=utf-8",
        ),
        "geology/10/model.glb": (b"glTF\x02\x00\x00\x00-geology", "model/gltf-binary"),
        "geology/10/strata/1_Q4ml.glb": (b"glTF\x02\x00\x00\x00-stratum-1", "model/gltf-binary"),
        "geology/10/surfaces.bin": (b"\x00\x00\x80?\x00\x00\x00@", "application/octet-stream"),
        "geology/10/tex/albedo.png": (b"\x89PNG\r\n\x1a\n-geology", "image/png"),
        "geology/10/tex/albedo.jpg": (b"\xff\xd8\xff-geology", "image/jpeg"),
        "geology/10/tex/albedo.jpeg": (b"\xff\xd8\xff-geology2", "image/jpeg"),
        "geology/10/tex/albedo.webp": (b"RIFF-geology-webp", "image/webp"),
    }
    for key, (data, _mime) in resources.items():
        ctx.put_object(key, data, etag=f'"{key.rsplit("/", 1)[-1]}-etag"')

    origin = "http://127.0.0.1:5173"
    with TestClient(ctx.app) as client:
        manifest = client.get(
            "/geology/21/manifest.json?v=5",
            headers={"Origin": origin},
        )
        assert manifest.status_code == 200
        assert manifest.content == resources["geology/10/manifest.json"][0]
        assert manifest.headers["content-type"] == "application/json; charset=utf-8"
        assert manifest.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert manifest.headers["etag"] == '"manifest.json-etag"'
        assert manifest.headers["content-length"] == str(len(manifest.content))
        assert manifest.headers["x-content-type-options"] == "nosniff"
        assert manifest.headers["access-control-allow-origin"] == "*"
        expose = manifest.headers["access-control-expose-headers"].lower()
        assert "etag" in expose and "content-length" in expose

        unversioned = client.get("/geology/21/manifest.json")
        assert unversioned.status_code == 200
        assert unversioned.headers["cache-control"] == SHORT_CACHE_CONTROL

        # 版本提示与缓存不一致时回源刷新；刷新后仍不一致只能短缓存（不误标 immutable）。
        stale_hint = client.get("/geology/21/manifest.json?v=4")
        assert stale_hint.status_code == 200
        assert stale_hint.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert ctx.catalog.get_calls == [("geo-site", 4)]

        for key, (data, expected_mime) in resources.items():
            relative = key.removeprefix("geology/10/")
            response = client.get(f"/geology/21/{relative}?v=5")
            assert response.status_code == 200, key
            assert response.content == data, key
            assert response.headers["content-type"] == expected_mime, key
            assert response.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL, key
            assert response.headers["content-length"] == str(len(data)), key
            assert response.headers["etag"] == f'"{key.rsplit("/", 1)[-1]}-etag"', key
            assert response.headers["x-content-type-options"] == "nosniff", key

        # Three.js / Cesium 跨域携带凭据头、条件缓存头的预检。
        preflight = client.options(
            "/geology/21/model.glb?v=5",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": (
                    "authorization, x-api-key, x-trace-id, if-none-match"
                ),
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "*"
        methods = preflight.headers["access-control-allow-methods"].upper()
        assert "GET" in methods and "HEAD" in methods
        allowed_headers = preflight.headers["access-control-allow-headers"].lower()
        for header in ("authorization", "x-api-key", "x-trace-id", "if-none-match"):
            assert header in allowed_headers

    assert {bucket for bucket, _key in ctx.storage.open_calls} == {"gis-models"}
    assert all(key.startswith("geology/10/") for _bucket, key in ctx.storage.open_calls)
    assert all("gis-raw" not in f"{bucket}/{key}" for bucket, key in ctx.storage.open_calls)


def test_geology_model_unknown_extension_falls_back_to_object_content_type(app_factory):
    ctx = _geology_ctx(app_factory)
    ctx.put_object("geology/10/notes.txt", b"notes", content_type="text/plain; charset=utf-8")
    ctx.put_object("geology/10/blob.dat", b"opaque")
    with TestClient(ctx.app) as client:
        typed = client.get("/geology/21/notes.txt")
        assert typed.status_code == 200
        assert typed.headers["content-type"] == "text/plain; charset=utf-8"
        opaque = client.get("/geology/21/blob.dat")
        assert opaque.status_code == 200
        assert opaque.headers["content-type"] == "application/octet-stream"


def test_geology_model_head_requests_return_headers_without_body(app_factory):
    ctx = _geology_ctx(app_factory)
    manifest = b'{"schemaVersion":1}'
    model = b"glTF\x02\x00\x00\x00-head-geology"
    ctx.put_object("geology/10/manifest.json", manifest, etag='"head-manifest"')
    ctx.put_object("geology/10/model.glb", model, etag='"head-model"')
    with TestClient(ctx.app) as client:
        head_manifest = client.head("/geology/21/manifest.json?v=5")
        assert head_manifest.status_code == 200
        assert head_manifest.content == b""
        assert head_manifest.headers["content-type"] == "application/json; charset=utf-8"
        assert head_manifest.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert head_manifest.headers["etag"] == '"head-manifest"'
        assert head_manifest.headers["content-length"] == str(len(manifest))

        head_model = client.head("/geology/21/model.glb")
        assert head_model.status_code == 200
        assert head_model.content == b""
        assert head_model.headers["content-type"] == "model/gltf-binary"
        assert head_model.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert head_model.headers["etag"] == '"head-model"'
        assert head_model.headers["content-length"] == str(len(model))

        missing = client.head("/geology/21/strata/9_missing.glb")
        assert missing.status_code == 404
    assert ctx.storage.open_calls == [
        ("gis-models", "geology/10/manifest.json"),
        ("gis-models", "geology/10/model.glb"),
        ("gis-models", "geology/10/strata/9_missing.glb"),
    ]


def test_geology_model_if_none_match_returns_304_with_etag_cache_and_cors(app_factory):
    ctx = _geology_ctx(app_factory)
    manifest_v1 = b'{"schemaVersion":1,"revision":1}'
    manifest_v2 = b'{"schemaVersion":1,"revision":2}'
    model = b"glTF\x02\x00\x00\x00-conditional"
    ctx.put_object("geology/10/manifest.json", manifest_v1, etag='"geo-manifest-v1"')
    ctx.put_object("geology/10/model.glb", model, etag='"geo-model-v1"')
    origin = "http://127.0.0.1:5173"
    with TestClient(ctx.app) as client:
        matching = client.get(
            "/geology/21/manifest.json?v=5",
            headers={"Origin": origin, "If-None-Match": '"geo-manifest-v1"'},
        )
        assert matching.status_code == 304
        assert matching.content == b""
        assert matching.headers["etag"] == '"geo-manifest-v1"'
        assert matching.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert matching.headers["access-control-allow-origin"] == "*"
        assert "etag" in matching.headers["access-control-expose-headers"].lower()

        # 弱比较、逗号列表与通配符均可命中 304。
        for token in ('W/"geo-manifest-v1"', '"other", "geo-manifest-v1"', "*"):
            cached = client.get("/geology/21/manifest.json?v=5", headers={"If-None-Match": token})
            assert cached.status_code == 304, token
            assert cached.content == b""

        head_cached = client.head(
            "/geology/21/model.glb?v=5",
            headers={"If-None-Match": '"geo-model-v1"'},
        )
        assert head_cached.status_code == 304
        assert head_cached.content == b""
        assert head_cached.headers["etag"] == '"geo-model-v1"'
        assert head_cached.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL

        # 不匹配 -> 200 完整正文；无版本提示命中 304 时只给短缓存。
        mismatch = client.get(
            "/geology/21/manifest.json?v=5",
            headers={"If-None-Match": '"geo-manifest-old"'},
        )
        assert mismatch.status_code == 200
        assert mismatch.content == manifest_v1
        assert mismatch.headers["etag"] == '"geo-manifest-v1"'
        assert mismatch.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL

        unversioned = client.get(
            "/geology/21/manifest.json",
            headers={"If-None-Match": '"geo-manifest-v1"'},
        )
        assert unversioned.status_code == 304
        assert unversioned.headers["cache-control"] == SHORT_CACHE_CONTROL

        # 过期 ?v= 的 304 同样只能短缓存；不匹配时仍为 200 短缓存，不误伤刷新语义。
        stale_cached = client.get(
            "/geology/21/manifest.json?v=4",
            headers={"If-None-Match": '"geo-manifest-v1"'},
        )
        assert stale_cached.status_code == 304
        assert stale_cached.headers["cache-control"] == SHORT_CACHE_CONTROL
        stale_miss = client.get("/geology/21/manifest.json?v=4")
        assert stale_miss.status_code == 200
        assert stale_miss.content == manifest_v1
        assert stale_miss.headers["cache-control"] == SHORT_CACHE_CONTROL

        # 同一 Key 内容/ETag 更新后旧 ETag 不再命中；新 ETag 命中 304。
        ctx.put_object("geology/10/manifest.json", manifest_v2, etag='"geo-manifest-v2"')
        refreshed = client.get(
            "/geology/21/manifest.json?v=5",
            headers={"If-None-Match": '"geo-manifest-v1"'},
        )
        assert refreshed.status_code == 200
        assert refreshed.content == manifest_v2
        assert refreshed.headers["etag"] == '"geo-manifest-v2"'

        revalidated = client.get(
            "/geology/21/manifest.json?v=5",
            headers={"If-None-Match": '"geo-manifest-v2"'},
        )
        assert revalidated.status_code == 304
        assert revalidated.headers["etag"] == '"geo-manifest-v2"'
        assert revalidated.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL

        # 对象不存在时即使带 * 也返回 404，而不是 304。
        missing = client.get(
            "/geology/21/strata/9_missing.glb",
            headers={"If-None-Match": "*"},
        )
        assert missing.status_code == 404
    assert {bucket for bucket, _key in ctx.storage.open_calls} == {"gis-models"}


def test_geology_model_version_hint_refreshes_stale_metadata_and_dataset(app_factory):
    cached = _geology_layer(style_version=1, dataset_id=10)
    fresh = _geology_layer(style_version=2, dataset_id=30)
    catalog = StaleGeologyCatalog([cached], [fresh])
    ctx = _geology_ctx(app_factory, catalog=catalog)
    ctx.put_object("geology/10/manifest.json", b'{"version":1}')
    ctx.put_object("geology/30/manifest.json", b'{"version":2}')
    with TestClient(ctx.app) as client:
        # 无版本提示：沿用短 TTL 缓存（旧版本/旧数据集），只给短缓存且不回源。
        stale = client.get("/geology/21/manifest.json")
        assert stale.status_code == 200
        assert stale.content == b'{"version":1}'
        assert stale.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert catalog.refresh_calls == []

        # 版本提示等于缓存版本：无需回源，返回 immutable。
        cached_version = client.get("/geology/21/manifest.json?v=1")
        assert cached_version.status_code == 200
        assert cached_version.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert catalog.refresh_calls == []

        # 带新版本提示：回源刷新元数据，按刷新后的 dataset_id 读取新数据集并给 immutable。
        refreshed = client.get("/geology/21/manifest.json?v=2")
        assert refreshed.status_code == 200
        assert refreshed.content == b'{"version":2}'
        assert refreshed.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert catalog.refresh_calls == [("geo-site", 2)]
    assert ctx.storage.open_calls == [
        ("gis-models", "geology/10/manifest.json"),
        ("gis-models", "geology/10/manifest.json"),
        ("gis-models", "geology/30/manifest.json"),
    ]


@pytest.mark.parametrize(
    "fresh_overrides",
    [
        None,
        {"service_type": "3dtiles"},
        {"service_type": "wms_wmts"},
        {"enabled": False},
        {"status": "processing"},
        {"id": 22},
        {"dataset_id": "30/../10"},
        {"dataset_id": 0},
    ],
)
def test_geology_model_version_hint_rejects_unavailable_or_foreign_layer(
    app_factory, fresh_overrides
):
    cached = _geology_layer(style_version=1)
    fresh = None if fresh_overrides is None else _geology_layer(style_version=2, **fresh_overrides)
    catalog = StaleGeologyCatalog([cached], [fresh] if fresh is not None else [])
    ctx = _geology_ctx(app_factory, catalog=catalog)
    ctx.put_object("geology/10/manifest.json", b'{"version":1}')
    with TestClient(ctx.app) as client:
        response = client.get("/geology/21/manifest.json?v=2")
    assert response.status_code == 404, (fresh_overrides, response.status_code, response.text)
    assert response.json()["error"]["code"] == "LAYER_NOT_FOUND"
    assert catalog.refresh_calls == [("geo-site", 2)]
    assert ctx.storage.open_calls == []


@pytest.mark.parametrize(
    "layer_overrides",
    [
        {"enabled": False},
        {"status": "processing"},
        {"status": "failed"},
        {"service_type": "wms_wmts", "category": "vector"},
        {
            "service_type": "3dtiles",
            "category": "model_3d",
            "artifact_key": "models/10/tileset.json",
        },
        {
            "service_type": "three_model",
            "category": "model_3d",
            "artifact_key": "three/10/model.glb",
        },
        {"service_type": "terrain", "category": "terrain"},
        {"service_type": "gravity_field", "category": "gravity_field"},
        {"service_type": "mvt", "category": "vector"},
    ],
)
def test_unpublished_or_non_geology_layers_are_404(app_factory, layer_overrides):
    layer = _geology_layer(**layer_overrides)
    ctx = _geology_ctx(app_factory, [layer])
    ctx.put_object("geology/10/manifest.json", b"secret-geology")
    ctx.put_object("models/10/tileset.json", b"secret-tiles")
    with TestClient(ctx.app) as client:
        for path in ("/geology/21/manifest.json", "/geology/21/manifest.json?v=5"):
            response = client.get(path)
            assert response.status_code == 404, (layer_overrides, path)
            assert response.json()["error"]["code"] == "LAYER_NOT_FOUND"
    assert ctx.storage.open_calls == []


def test_route_filters_publishable_and_geology_service_type_even_from_unfiltered_list(app_factory):
    disabled = _geology_layer(id=21, slug="disabled-geo", dataset_id=10, enabled=False)
    published = _geology_layer(id=22, slug="published-geo", dataset_id=20)
    foreign_type = make_layer(
        id=23,
        slug="tiles",
        dataset_id=30,
        service_type="3dtiles",
        category="model_3d",
        style_key=None,
        artifact_key="models/30/tileset.json",
    )
    catalog = UnfilteredCatalog([disabled, published, foreign_type])
    ctx = _geology_ctx(app_factory, catalog=catalog)
    ctx.put_object("geology/10/manifest.json", b"disabled-dataset")
    ctx.put_object("geology/20/manifest.json", b"published-dataset")
    ctx.put_object("geology/30/manifest.json", b"foreign-dataset")
    with TestClient(ctx.app) as client:
        disabled_response = client.get("/geology/21/manifest.json")
        assert disabled_response.status_code == 404
        assert disabled_response.json()["error"]["code"] == "LAYER_NOT_FOUND"

        published_response = client.get("/geology/22/manifest.json")
        assert published_response.status_code == 200
        assert published_response.content == b"published-dataset"

        foreign_response = client.get("/geology/23/manifest.json")
        assert foreign_response.status_code == 404
        assert foreign_response.json()["error"]["code"] == "LAYER_NOT_FOUND"
    assert ctx.storage.open_calls == [("gis-models", "geology/20/manifest.json")]


def test_layer_id_selects_only_matching_published_geology_layer_and_dataset(app_factory):
    first = _geology_layer(id=21, slug="geo-a", dataset_id=10)
    second = _geology_layer(id=22, slug="geo-b", dataset_id=20)
    foreign_type = make_layer(
        id=23,
        slug="not-geology",
        dataset_id=20,
        service_type="3dtiles",
        category="model_3d",
        style_key=None,
        artifact_key="models/20/tileset.json",
    )
    ctx = _geology_ctx(app_factory, [first, second, foreign_type])
    ctx.put_object("geology/10/manifest.json", b"dataset-10")
    ctx.put_object("geology/20/manifest.json", b"dataset-20")
    ctx.put_object("geology/10/20/manifest.json", b"nested-under-dataset-10")
    with TestClient(ctx.app) as client:
        by_first_id = client.get("/geology/21/manifest.json")
        assert by_first_id.status_code == 200
        assert by_first_id.content == b"dataset-10"

        by_second_id = client.get("/geology/22/manifest.json")
        assert by_second_id.status_code == 200
        assert by_second_id.content == b"dataset-20"

        # 请求路径中的自由文本永远只是相对 Key；不会切换数据集前缀。
        nested = client.get("/geology/21/20/manifest.json")
        assert nested.status_code == 200
        assert nested.content == b"nested-under-dataset-10"

        # 伪造“另一数据集”前缀仍落在当前图层的 dataset_id 下，对象不存在即 404。
        forged_prefix = client.get("/geology/21/geology/20/manifest.json")
        assert forged_prefix.status_code == 404

        # 数字 ID 存在但 service_type 非 geology_model：不可借用其它类型图层的数据集。
        wrong_type = client.get("/geology/23/manifest.json")
        assert wrong_type.status_code == 404
        assert wrong_type.json()["error"]["code"] == "LAYER_NOT_FOUND"

        unknown = client.get("/geology/99/manifest.json")
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "LAYER_NOT_FOUND"

    assert ctx.storage.open_calls == [
        ("gis-models", "geology/10/manifest.json"),
        ("gis-models", "geology/20/manifest.json"),
        ("gis-models", "geology/10/20/manifest.json"),
        ("gis-models", "geology/10/geology/20/manifest.json"),
    ]


@pytest.mark.parametrize(
    "raw_layer_id",
    [
        "abc",
        "0",
        "01",
        "021",
        "-1",
        "+21",
        "21.0",
        "21x",
        "9223372036854775808",
        "99999999999999999999",
    ],
)
def test_non_canonical_layer_id_is_400_before_catalog_or_storage(app_factory, raw_layer_id):
    catalog = RecordingCatalog([_geology_layer()])
    ctx = _geology_ctx(app_factory, catalog=catalog)
    ctx.put_object("geology/10/manifest.json", b"secret")
    with TestClient(ctx.app) as client:
        response = client.get(f"/geology/{raw_layer_id}/manifest.json")
    assert response.status_code == 400, (raw_layer_id, response.status_code, response.text)
    assert response.json()["error"]["code"] == "INVALID_PARAMETER"
    assert response.json()["error"]["locator"] == "layerId"
    assert catalog.list_calls == 0
    assert ctx.storage.open_calls == []


def test_max_bigint_layer_id_is_accepted_then_not_found_without_storage_access(app_factory):
    catalog = RecordingCatalog([_geology_layer()])
    ctx = _geology_ctx(app_factory, catalog=catalog)
    with TestClient(ctx.app) as client:
        response = client.get("/geology/9223372036854775807/manifest.json")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "LAYER_NOT_FOUND"
    assert catalog.list_calls == 1
    assert ctx.storage.open_calls == []


def test_layer_slug_is_rejected_because_numeric_layer_id_is_required(app_factory):
    """URL 只接受数字 ``gis_layers.id``；即使 slug 对应已发布图层也返回 400。"""

    catalog = RecordingCatalog([_geology_layer(slug="geo-site")])
    ctx = _geology_ctx(app_factory, catalog=catalog)
    ctx.put_object("geology/10/manifest.json", b"secret")
    with TestClient(ctx.app) as client:
        for slug in ("geo-site", "geo_site", "geo21", "geo-site-21"):
            response = client.get(f"/geology/{slug}/manifest.json")
            assert response.status_code == 400, (slug, response.status_code, response.text)
            assert response.json()["error"]["code"] == "INVALID_PARAMETER"
            assert response.json()["error"]["locator"] == "layerId"
    assert catalog.list_calls == 0
    assert ctx.storage.open_calls == []


@pytest.mark.parametrize(
    "path",
    [
        "/geology/21/%2e%2e/30/manifest.json",
        "/geology/21/%252e%252e/30/manifest.json",
        "/geology/21/..%2f30%2fmanifest.json",
        "/geology/21/%2e%2e%2f30%2fmanifest.json",
        "/geology/21/strata/%2e%2e/%2e%2e/secret.glb",
        "/geology/21/..%5c30%5cmanifest.json",
        "/geology/21/%2fmanifest.json",
        "/geology/21/surfaces.bin%00.png",
        "/geology/21/1%5fQ4ml.glb",
        "/geology/21/manifest%2ejson",
        "/geology/21/albedo%20copy.png",
        "/geology/%32%31/manifest.json",
        "/geology/21%2f..%2f30/manifest.json",
        "/geology/21/%76sis3/gis-models/geology/10/manifest.json",
        "/geology%2f21/manifest.json",
        "/geology%2F21/manifest.json",
        "/%67eology/21/manifest.json",
    ],
)
def test_url_encoded_paths_are_rejected_before_catalog_or_storage(app_factory, path):
    catalog = RecordingCatalog([_geology_layer()])
    ctx = _geology_ctx(app_factory, catalog=catalog)
    ctx.put_object("geology/10/manifest.json", b"secret")
    ctx.put_object("geology/30/manifest.json", b"other-secret")
    with TestClient(ctx.app) as client:
        response = client.get(path)
    assert response.status_code == 400, (path, response.status_code, response.text)
    assert response.json()["error"]["code"] == "INVALID_PARAMETER"
    assert catalog.list_calls == 0
    assert ctx.storage.open_calls == []


@pytest.mark.parametrize(
    "raw_path",
    [
        "/geology/21/../30/manifest.json",
        "/geology/21/strata/../../30/manifest.json",
        "/geology/21/..\\30\\manifest.json",
        "/geology/21/./manifest.json",
        "/geology/21/strata/./1_Q4ml.glb",
        "/geology/21/strata//1_Q4ml.glb",
        "/geology/21//manifest.json",
        "/geology/21/manifest.json/",
        "/geology/21/",
        "/geology/21/manifest\x00.json",
        "/geology/21/manif\test.json",
        "/geology/21/100%manifest.json",
        "/geology/21/vsis3/gis-models/geology/10/manifest.json",
        "/geology/21/strata/vsi/1_Q4ml.glb",
        "/geology/21//vsis3/gis-models/geology/10/manifest.json",
        "/geology/21/VSI/1_Q4ml.glb",
    ],
)
def test_decoded_traversal_and_malformed_segments_are_rejected(app_factory, raw_path):
    catalog = RecordingCatalog([_geology_layer()])
    ctx = _geology_ctx(app_factory, catalog=catalog)
    ctx.put_object("geology/10/manifest.json", b"secret")
    ctx.put_object("geology/30/manifest.json", b"other-secret")
    with _raw_path_client(ctx.app, raw_path) as client:
        response = client.get("/geology/21/placeholder")
    assert response.status_code == 400, (raw_path, response.status_code, response.text)
    assert response.json()["error"]["code"] == "INVALID_PARAMETER"
    assert catalog.list_calls == 0
    assert ctx.storage.open_calls == []


def test_pathless_geology_url_is_rejected_without_storage_access(app_factory):
    ctx = _geology_ctx(app_factory)
    ctx.put_object("geology/10/manifest.json", b"secret")
    with TestClient(ctx.app) as client:
        response = client.get("/geology/21")
    # 无路径时 307 补斜杠后命中空 path，按空路径 400 拒绝（或直接 404），且不触达存储。
    assert response.status_code in (400, 404)
    assert ctx.storage.open_calls == []


@pytest.mark.parametrize(
    "style_version",
    ["abc", "-1", "01", "5.0", "", "1234567890123456789"],
)
def test_invalid_style_version_is_400_before_catalog_or_storage(app_factory, style_version):
    catalog = RecordingCatalog([_geology_layer()])
    ctx = _geology_ctx(app_factory, catalog=catalog)
    ctx.put_object("geology/10/manifest.json", b"secret")
    with TestClient(ctx.app) as client:
        response = client.get(f"/geology/21/manifest.json?v={style_version}")
    assert response.status_code == 400, (style_version, response.status_code, response.text)
    assert response.json()["error"]["code"] == "INVALID_PARAMETER"
    assert response.json()["error"]["locator"] == "v"
    assert catalog.list_calls == 0
    assert ctx.storage.open_calls == []


def test_geology_model_missing_object_and_storage_error_mapping(app_factory):
    ctx = _geology_ctx(app_factory)
    ctx.put_object("geology/10/manifest.json", b'{"schemaVersion":1}')
    with TestClient(ctx.app) as client:
        missing = client.get("/geology/21/strata/9_missing.glb")
        assert missing.status_code == 404
        assert missing.headers["x-trace-id"]
        assert missing.json()["error"]["code"] == "NOT_FOUND"
        assert "gis-models" not in missing.text
        assert "geology/10" not in missing.text
        assert ctx.storage.open_calls[-1] == ("gis-models", "geology/10/strata/9_missing.glb")

        missing_head = client.head("/geology/21/strata/9_missing.glb")
        assert missing_head.status_code == 404
        assert missing_head.headers["x-trace-id"]


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_code"),
    [
        (StorageUnavailableError("rustfs down"), 503, "UPSTREAM_UNAVAILABLE"),
        (StorageError("broken storage"), 503, "UPSTREAM_UNAVAILABLE"),
        (OSError("io down"), 503, "UPSTREAM_UNAVAILABLE"),
        (TimeoutError("slow storage"), 503, "UPSTREAM_UNAVAILABLE"),
        (StorageObjectNotFoundError("gone"), 404, "NOT_FOUND"),
        (StorageInvalidKeyError("bad key"), 400, "INVALID_PARAMETER"),
    ],
)
def test_storage_errors_map_to_safe_http_responses(
    app_factory, error, expected_status, expected_code
):
    ctx = _geology_ctx(app_factory)
    ctx.put_object("geology/10/manifest.json", b'{"schemaVersion":1}')
    ctx.storage.open_error = error
    with TestClient(ctx.app) as client:
        response = client.get("/geology/21/manifest.json")
    assert response.status_code == expected_status
    assert response.json()["error"]["code"] == expected_code
    assert "unit-test-secret" not in response.text
    assert "gis-models" not in response.text
    assert "geology/10" not in response.text
    assert str(error) not in response.text


def test_geology_models_bucket_follows_configuration(app_factory, settings_factory):
    settings = settings_factory(s3_models_bucket="custom-models")
    ctx = _geology_ctx(app_factory, settings=settings)
    ctx.put_object("geology/10/manifest.json", b'{"custom":true}')
    with TestClient(ctx.app) as client:
        response = client.get("/geology/21/manifest.json")
    assert response.status_code == 200
    assert response.content == b'{"custom":true}'
    assert ctx.storage.open_calls == [("custom-models", "geology/10/manifest.json")]


# ---------------------------------------------------------------------------
# Nginx 网关配置（无需 nginx 二进制即可做的静态约束校验）
# ---------------------------------------------------------------------------


def _nginx_text() -> str:
    return _NGINX_CONF.read_text(encoding="utf-8")


def _active_lines(text: str) -> list[str]:
    return [line.split("#", 1)[0] for line in text.splitlines()]


def _location_block(text: str, header: str) -> str:
    start = text.index(header)
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    raise AssertionError(f"unbalanced nginx block: {header}")


def _assert_braces_balanced(text: str) -> None:
    depth = 0
    for char in "".join(_active_lines(text)):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                raise AssertionError("unexpected closing brace in nginx config")
    assert depth == 0


def test_nginx_geology_config_captures_numeric_layer_id_and_wires_auth_example():
    text = _nginx_text()
    _assert_braces_balanced(text)
    # 私有图层鉴权示例：/geology/{layerId}/... 直接由 map 捕获数字 layerId（控制面需扩展
    # check-layer 支持数字 gis_layers.id）。
    assert "~^/geology/(?<gis_geology_layer_id>[0-9]+)/" in text
    assert "$gis_geology_layer_id;" in text
    # 注释明确 /geology 只接受数字 layerId；启用 auth_request 时 OPTIONS 预检需网关跳过。
    assert "不接受 slug" in text
    assert "OPTIONS 预检" in text and "跳过 auth_request" in text

    # 大体积二进制流式透传，不进入共享缓存；小对象（JSON 等）走对象缓存。
    binary = _location_block(text, "location ~ ^/geology/[0-9]+/.*\\.(?:glb|gltf|bin)$ {")
    assert "proxy_pass http://gis_map_upstream;" in binary
    assert "proxy_buffering off;" in binary
    assert "proxy_max_temp_file_size 0;" in binary
    assert "proxy_no_cache 1;" in binary
    assert "proxy_cache_bypass 1;" in binary
    assert "proxy_read_timeout 300s;" in binary

    small = _location_block(text, "location /geology/ {")
    assert "proxy_pass http://gis_map_upstream;" in small
    assert "proxy_cache gis_objects;" in small
    assert 'proxy_cache_key "$scheme$proxy_host$uri$is_args$args";' in small

    for block in (binary, small):
        assert "# auth_request /_auth;" in block
        assert "# auth_request_set $gis_tenant_id $upstream_http_x_tenant_id;" in block
        assert "# proxy_set_header X-Tenant-Id $gis_tenant_id;" in block
        assert "# add_header X-Tenant-Id $gis_tenant_id always;" in block
        assert "add_header Access-Control-Expose-Headers" in block

    # 示例默认保持注释，避免本地单机联调时控制面不存在导致 Nginx 启动失败。
    assert not any("auth_request " in line for line in _active_lines(text))


def test_nginx_covers_pretiled_image_formats_and_geology_textures_location():
    text = _nginx_text()
    _assert_braces_balanced(text)
    # 预切片直出允许 png/webp/jpg；@2x 仍仅 PNG（渲染瓦片的超采样约定）。
    tiles_regex = (
        "location ~ ^/tiles/(?<gis_tiles_slug>[^/]+)/[0-9]+/[0-9]+/[0-9]+"
        "(?:@2x\\.png|\\.png|\\.webp|\\.jpg)$ {"
    )
    assert tiles_regex in text
    tiles = _location_block(text, tiles_regex)
    assert "proxy_pass http://gis_map_upstream;" in tiles
    assert "proxy_cache gis_tiles;" in tiles
    # 鉴权 map 示例需同步覆盖 webp/jpg，避免预切片瓦片鉴权取不到 slug。
    assert "(?:@2x\\.png|\\.png|\\.webp|\\.jpg)(?:\\?.*)?$" in text

    # 地质贴图素材：公开只读图片，走对象缓存，不启用图层 auth_request，保留 ?v= 隔离。
    textures = _location_block(text, "location /styles/geology-textures/ {")
    assert "proxy_pass http://gis_map_upstream;" in textures
    assert "proxy_cache gis_objects;" in textures
    assert 'proxy_cache_key "$scheme$proxy_host$uri$is_args$args";' in textures
    assert "proxy_cache_methods GET HEAD;" in textures
    assert "add_header Access-Control-Expose-Headers" in textures
    assert "auth_request" not in "\n".join(
        line for line in textures.splitlines() if not line.lstrip().startswith("#")
    )


def test_geology_model_conditional_requests_return_304_for_matching_etag(app_factory):
    ctx = _geology_ctx(app_factory)
    payload = b'{"schemaVersion":1}'
    ctx.put_object("geology/10/manifest.json", payload, etag='"geo-manifest"')
    origin = "http://127.0.0.1:5173"
    with TestClient(ctx.app) as client:
        for if_none_match in ('"geo-manifest"', 'W/"geo-manifest"', '"other", "geo-manifest"', "*"):
            response = client.get(
                "/geology/21/manifest.json?v=5",
                headers={"If-None-Match": if_none_match, "Origin": origin},
            )
            assert response.status_code == 304, if_none_match
            assert response.content == b""
            assert response.headers["etag"] == '"geo-manifest"'
            assert response.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
            assert response.headers["access-control-allow-origin"] == "*"
            assert "etag" in response.headers["access-control-expose-headers"].lower()

        head = client.head(
            "/geology/21/manifest.json",
            headers={"If-None-Match": '"geo-manifest"'},
        )
        assert head.status_code == 304
        assert head.content == b""
        assert head.headers["cache-control"] == SHORT_CACHE_CONTROL

        missed = client.get(
            "/geology/21/manifest.json",
            headers={"If-None-Match": '"stale"'},
        )
        assert missed.status_code == 200
        assert missed.content == payload
    assert ctx.storage.open_calls == [
        ("gis-models", "geology/10/manifest.json"),
        ("gis-models", "geology/10/manifest.json"),
        ("gis-models", "geology/10/manifest.json"),
        ("gis-models", "geology/10/manifest.json"),
        ("gis-models", "geology/10/manifest.json"),
        ("gis-models", "geology/10/manifest.json"),
    ]


def test_map_server_leaves_api_key_validation_and_401_403_to_gateway(app_factory):
    """v1.16：凭据校验与 401/403 由网关 auth_request 负责，出图面不解析也不改写。"""

    ctx = _geology_ctx(app_factory)
    ctx.put_object("geology/10/manifest.json", b'{"schemaVersion":1}')
    with TestClient(ctx.app) as client:
        anonymous = client.get("/geology/21/manifest.json")
        assert anonymous.status_code == 200
        for headers in (
            {"X-API-Key": "not-a-real-key"},
            {"X-API-Key": "expired-or-revoked-key"},
            {"Authorization": "Bearer not-a-real-token"},
        ):
            response = client.get("/geology/21/manifest.json", headers=headers)
            assert response.status_code == 200
            assert response.content == b'{"schemaVersion":1}'
    assert {bucket for bucket, _key in ctx.storage.open_calls} == {"gis-models"}
