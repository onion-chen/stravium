"""3D Tiles 分发接口测试：前缀归属校验、MIME、ETag/缓存、HEAD 与路径穿越防护。"""

from __future__ import annotations

import gzip
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import FakeCatalog, make_layer, make_png
from gis_map_server.api.common import IMMUTABLE_CACHE_CONTROL, SHORT_CACHE_CONTROL
from gis_map_server.storage.s3_client import StorageUnavailableError


def _model_layer(**overrides: Any):
    defaults: dict[str, Any] = {
        "id": 9,
        "slug": "city",
        "name": "三维城市",
        "dataset_id": 12,
        "style_key": None,
        "style_version": 4,
        "service_type": "3dtiles",
        "category": "model_3d",
        "artifact_key": "models/12/tileset.json",
        "table_name": None,
        "srid": 4978,
        "bbox": (116.0, 39.0, 117.0, 40.0),
        "center_lng": 116.4,
        "center_lat": 39.9,
        "center_alt": 50.0,
    }
    defaults.update(overrides)
    return make_layer(**defaults)


def _models_ctx(app_factory, layers=None, *, catalog=None):
    ctx = app_factory(layers=layers or [_model_layer()], catalog=catalog)

    def put(key: str, data: bytes, **metadata: Any) -> None:
        pair = (ctx.settings.s3_models_bucket, key)
        ctx.storage.objects[pair] = data
        if metadata:
            ctx.storage.object_metadata[pair] = metadata

    ctx.put_object = put
    return ctx


def test_tileset_and_sibling_resources_mime_and_cache_headers(app_factory):
    ctx = _models_ctx(app_factory)
    tileset = b'{"asset":{"version":"1.1"},"geometricError":100,"root":{}}'
    nested_tileset = b'{"asset":{"version":"1.1"},"root":{"children":[]}}'
    resources: dict[str, tuple[bytes, str]] = {
        "models/12/0/0/0.b3dm": (b"b3dm-payload", "application/octet-stream"),
        "models/12/0/0/0.i3dm": (b"i3dm-payload", "application/octet-stream"),
        "models/12/0/0/0.pnts": (b"pnts-payload", "application/octet-stream"),
        "models/12/0/0/0.cmpt": (b"cmpt-payload", "application/octet-stream"),
        "models/12/0/0/0.glb": (b"glb-payload", "model/gltf-binary"),
        "models/12/0/0/0.gltf": (b'{"asset":{"version":"2.0"}}', "model/gltf+json"),
        "models/12/0/0/0.bin": (b"gltf-buffer", "application/octet-stream"),
        "models/12/tex/a.png": (make_png(4, 4), "image/png"),
        "models/12/tex/a.jpg": (b"\xff\xd8\xff-jpeg", "image/jpeg"),
        "models/12/tex/a.jpeg": (b"\xff\xd8\xff-jpeg2", "image/jpeg"),
        "models/12/tex/a.webp": (b"RIFF-webp", "image/webp"),
        "models/12/tex/a.ktx2": (b"\xabKTX 20\xbb\r\n\x1a\n", "image/ktx2"),
    }
    ctx.put_object("models/12/tileset.json", tileset, etag='"tileset-etag"')
    ctx.put_object("models/12/sub/tileset.json", nested_tileset)
    for key, (data, _mime) in resources.items():
        ctx.put_object(key, data)

    with TestClient(ctx.app) as client:
        response = client.get("/3dtiles/models/12/tileset.json")
        assert response.status_code == 200
        assert response.content == tileset
        assert response.headers["content-type"] == "application/json; charset=utf-8"
        assert response.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert response.headers["etag"] == '"tileset-etag"'
        assert response.headers["content-length"] == str(len(tileset))
        assert response.headers["x-content-type-options"] == "nosniff"

        versioned = client.get("/3dtiles/models/12/tileset.json?v=4")
        assert versioned.status_code == 200
        assert versioned.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert versioned.content == tileset

        stale_hint = client.get("/3dtiles/models/12/tileset.json?v=3")
        assert stale_hint.status_code == 200
        assert stale_hint.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert stale_hint.content == tileset
        assert ctx.catalog.get_calls[-1] == ("city", 3)

        nested = client.get("/3dtiles/models/12/sub/tileset.json?v=4")
        assert nested.status_code == 200
        assert nested.content == nested_tileset
        assert nested.headers["content-type"] == "application/json; charset=utf-8"
        assert nested.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL

        for key, (data, expected_mime) in resources.items():
            resource = client.get(f"/3dtiles/{key}?v=4")
            assert resource.status_code == 200, key
            assert resource.content == data, key
            assert resource.headers["content-type"] == expected_mime, key
            assert resource.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL, key
            assert resource.headers["content-length"] == str(len(data)), key
            assert resource.headers["etag"] == '"fake-etag"', key
            unversioned = client.get(f"/3dtiles/{key}")
            assert unversioned.status_code == 200, key
            assert unversioned.headers["cache-control"] == SHORT_CACHE_CONTROL, key

    assert {bucket for bucket, _key in ctx.storage.open_calls} == {"gis-models"}
    assert ("gis-models", "models/12/0/0/0.b3dm") in ctx.storage.open_calls
    assert ("gis-models", "models/12/tex/a.ktx2") in ctx.storage.open_calls


def test_tiles3d_head_requests_return_headers_without_body(app_factory):
    ctx = _models_ctx(app_factory)
    payload = b'{"asset":{"version":"1.1"}}'
    b3dm = b"b3dm-head-payload"
    ctx.put_object("models/12/tileset.json", payload, etag='"head-tileset"')
    ctx.put_object("models/12/0/0/0.b3dm", b3dm)
    with TestClient(ctx.app) as client:
        head_tileset = client.head("/3dtiles/models/12/tileset.json?v=4")
        assert head_tileset.status_code == 200
        assert head_tileset.content == b""
        assert head_tileset.headers["content-length"] == str(len(payload))
        assert head_tileset.headers["content-type"] == "application/json; charset=utf-8"
        assert head_tileset.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert head_tileset.headers["etag"] == '"head-tileset"'

        head_b3dm = client.head("/3dtiles/models/12/0/0/0.b3dm")
        assert head_b3dm.status_code == 200
        assert head_b3dm.content == b""
        assert head_b3dm.headers["content-length"] == str(len(b3dm))
        assert head_b3dm.headers["content-type"] == "application/octet-stream"
        assert head_b3dm.headers["cache-control"] == SHORT_CACHE_CONTROL

        missing = client.head("/3dtiles/models/12/9/9/9.b3dm")
        assert missing.status_code == 404
    assert ctx.storage.open_calls == [
        ("gis-models", "models/12/tileset.json"),
        ("gis-models", "models/12/0/0/0.b3dm"),
        ("gis-models", "models/12/9/9/9.b3dm"),
    ]


def test_tiles3d_conditional_requests_return_304_for_matching_etag(app_factory):
    ctx = _models_ctx(app_factory)
    tileset = b'{"asset":{"version":"1.1"},"root":{}}'
    b3dm = b"b3dm-conditional-payload"
    ctx.put_object("models/12/tileset.json", tileset, etag='"wm-tileset"')
    ctx.put_object("models/12/tiles/0.b3dm", b3dm, etag='"wm-b3dm"')
    origin = "http://127.0.0.1:5173"
    cases = [
        ("/3dtiles/models/12/tileset.json?v=4", '"wm-tileset"', IMMUTABLE_CACHE_CONTROL),
        ("/3dtiles/models/12/tiles/0.b3dm?v=4", '"wm-b3dm"', IMMUTABLE_CACHE_CONTROL),
        ("/3dtiles/models/12/tiles/0.b3dm", '"wm-b3dm"', SHORT_CACHE_CONTROL),
    ]
    with TestClient(ctx.app) as client:
        for path, etag, cache in cases:
            for if_none_match in (etag, f"W/{etag}", f'"other", {etag}', "*"):
                response = client.get(
                    path,
                    headers={"If-None-Match": if_none_match, "Origin": origin},
                )
                assert response.status_code == 304, (path, if_none_match)
                assert response.content == b""
                assert response.headers["etag"] == etag
                assert response.headers["cache-control"] == cache
                assert response.headers["access-control-allow-origin"] == "*"
                assert "etag" in response.headers["access-control-expose-headers"].lower()
            head = client.head(path, headers={"If-None-Match": etag, "Origin": origin})
            assert head.status_code == 304, path
            assert head.content == b""
            assert head.headers["etag"] == etag
            assert head.headers["access-control-allow-origin"] == "*"

        missed = client.get(
            "/3dtiles/models/12/tiles/0.b3dm",
            headers={"If-None-Match": '"stale"'},
        )
        assert missed.status_code == 200
        assert missed.content == b3dm
        assert missed.headers["etag"] == '"wm-b3dm"'


def test_tiles3d_passes_object_content_encoding_etag_and_compressed_content_length(app_factory):
    ctx = _models_ctx(app_factory)
    plain = b'{"asset":{"version":"1.1"},"root":{"children":[]}}'
    compressed = gzip.compress(plain)
    ctx.put_object(
        "models/12/gzip/tileset.json",
        compressed,
        content_type="application/json",
        content_encoding="gzip",
        etag='"gzip-etag"',
    )
    with TestClient(ctx.app) as client:
        response = client.get("/3dtiles/models/12/gzip/tileset.json")
        assert response.status_code == 200
        # httpx 依据 Content-Encoding 自动解压，传输原始长度来自压缩对象。
        assert response.content == plain
        assert response.headers["content-encoding"] == "gzip"
        assert response.headers["content-type"] == "application/json; charset=utf-8"
        assert response.headers["etag"] == '"gzip-etag"'
        assert response.headers["content-length"] == str(len(compressed))

        head = client.head("/3dtiles/models/12/gzip/tileset.json?v=4")
        assert head.status_code == 200
        assert head.content == b""
        assert head.headers["content-encoding"] == "gzip"
        assert head.headers["content-length"] == str(len(compressed))
        assert head.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL


@pytest.mark.parametrize(
    "layer_overrides",
    [
        {"enabled": False},
        {"status": "processing"},
        {"status": "failed"},
        {
            "service_type": "wms_wmts",
            "category": "imagery",
            "style_key": "styles/layer_9_v4.xml",
        },
        {"service_type": "terrain", "category": "terrain"},
        {"service_type": "wfs", "category": "vector"},
    ],
)
def test_unpublished_or_non_3dtiles_layers_are_404(app_factory, layer_overrides):
    layer = _model_layer(**layer_overrides)
    ctx = _models_ctx(app_factory, [layer])
    ctx.put_object("models/12/tileset.json", b"{}")
    ctx.put_object("models/12/0/0/0.b3dm", b"b3dm")
    with TestClient(ctx.app) as client:
        for path in (
            "/3dtiles/models/12/tileset.json",
            "/3dtiles/models/12/tileset.json?v=4",
            "/3dtiles/models/12/0/0/0.b3dm",
        ):
            response = client.get(path)
            assert response.status_code == 404, (layer_overrides, path)
            assert response.json()["error"]["code"] == "LAYER_NOT_FOUND"
    assert ctx.storage.open_calls == []


@pytest.mark.parametrize(
    "path",
    [
        "/3dtiles/models/12/0/0/0.b3dm",
        "/3dtiles/models/120/0/0/0.b3dm",
        "/3dtiles/models/12extra/0/0/0.b3dm",
        "/3dtiles/models/1/0/0/0.b3dm",
        "/3dtiles/models/77/tileset.json",
        "/3dtiles/models/77/0/0/0.b3dm",
        "/3dtiles/other/12/tileset.json",
        "/3dtiles/tileset.json",
        "/3dtiles/12/tileset.json",
    ],
)
def test_only_published_artifact_prefix_is_served(app_factory, path):
    # 一个已发布的 models/12 图层、一个已下线（disabled）的 models/77 图层、一个其它类型前缀。
    published = _model_layer()
    offline = _model_layer(
        id=10,
        slug="offline",
        dataset_id=77,
        artifact_key="models/77/tileset.json",
        enabled=False,
    )
    ctx = _models_ctx(app_factory, [published, offline])
    ctx.put_object("models/77/tileset.json", b"offline-tileset")
    ctx.put_object("models/77/0/0/0.b3dm", b"offline-b3dm")
    ctx.put_object("models/12/0/0/0.b3dm", b"published-b3dm")
    ctx.put_object("models/120/0/0/0.b3dm", b"other-b3dm")
    with TestClient(ctx.app) as client:
        response = client.get(path)
        if path == "/3dtiles/models/12/0/0/0.b3dm":
            assert response.status_code == 200
            assert response.content == b"published-b3dm"
        else:
            assert response.status_code == 404, (path, response.status_code, response.text)
    if path != "/3dtiles/models/12/0/0/0.b3dm":
        assert ctx.storage.open_calls == []
    else:
        assert ctx.storage.open_calls == [("gis-models", "models/12/0/0/0.b3dm")]


@pytest.mark.parametrize(
    "bad_artifact_key",
    [
        None,
        "",
        "/models/12/tileset.json",
        "../models/12/tileset.json",
        "models/../12/tileset.json",
        "models\\12\\tileset.json",
        "models/12/%2e%2e/tileset.json",
        "models/12/tileset.json%00",
        "models//12/tileset.json",
        "models/12/tileset.txt",
        "/vsis3/gis-models/models/12/tileset.json",
    ],
)
def test_invalid_artifact_key_in_layer_metadata_cannot_authorize_prefix(
    app_factory, bad_artifact_key
):
    layer = _model_layer(artifact_key=bad_artifact_key)
    ctx = _models_ctx(app_factory, [layer])
    ctx.put_object("models/12/tileset.json", b"secret")
    ctx.put_object("models/12/0/0/0.b3dm", b"secret-b3dm")
    with TestClient(ctx.app) as client:
        for path in (
            "/3dtiles/models/12/tileset.json",
            "/3dtiles/models/12/0/0/0.b3dm",
        ):
            response = client.get(path)
            assert response.status_code == 404, (bad_artifact_key, path)
    assert ctx.storage.open_calls == []


@pytest.mark.parametrize(
    "path",
    [
        "/3dtiles/models/12/%2e%2e/13/tileset.json",
        "/3dtiles/models/12/%252e%252e/13/tileset.json",
        "/3dtiles/models/12/..%2f..%2fsecret",
        "/3dtiles/models/12/%2e%2e%2fsecret",
        "/3dtiles/models/12/0/%2e%2e/%2e%2e/secret",
        "/3dtiles/models/12/0/..%5c..%5csecret",
        "/3dtiles/models/12/%2fsecret",
        "/3dtiles/models/12/0/0/0.b3dm%00.png",
        "/3dtiles/models/12/0/%252e%252e/secret",
        "/3dtiles/%2e%2e/secret",
        "/3dtiles/models%2f12/tileset.json",
    ],
)
def test_tiles3d_endpoint_rejects_url_encoded_traversal(app_factory, path):
    ctx = _models_ctx(app_factory)
    ctx.put_object("models/12/tileset.json", b"{}")
    ctx.put_object("models/12/0/0/0.b3dm", b"b3dm")
    ctx.put_object("secret", b"secret")
    with TestClient(ctx.app) as client:
        response = client.get(path)
        assert response.status_code == 400, (path, response.status_code, response.text)
    assert ctx.storage.open_calls == []


@pytest.mark.parametrize(
    "path",
    [
        "/3dtiles/models/12/0//0/0.b3dm",
        "/3dtiles/models/12/./tileset.json",
        "/3dtiles/models/12/",
        "/3dtiles/models/12/tileset.json/",
    ],
)
def test_tiles3d_endpoint_rejects_malformed_paths(app_factory, path):
    ctx = _models_ctx(app_factory)
    with TestClient(ctx.app) as client:
        response = client.get(path)
        assert response.status_code in (400, 404), (path, response.status_code)
        for bucket, key in ctx.storage.open_calls:
            assert bucket == "gis-models"
            assert key.startswith("models/12/")


def test_tiles3d_missing_object_and_storage_error_mapping(app_factory):
    ctx = _models_ctx(app_factory)
    ctx.put_object("models/12/tileset.json", b"{}")
    with TestClient(ctx.app) as client:
        missing = client.get("/3dtiles/models/12/9/9/9.b3dm")
        assert missing.status_code == 404
        assert missing.headers["x-trace-id"]
        assert missing.json()["error"]["code"] == "NOT_FOUND"
        assert "gis-models" not in missing.text
        assert ctx.storage.open_calls[-1] == ("gis-models", "models/12/9/9/9.b3dm")

        ctx.storage.open_error = StorageUnavailableError("rustfs down")
        unavailable = client.get("/3dtiles/models/12/tileset.json")
        assert unavailable.status_code == 503
        assert unavailable.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
        assert "rustfs down" not in unavailable.text
        assert "unit-test-secret" not in unavailable.text
        assert "gis-models" not in unavailable.text


class StaleListCatalog(FakeCatalog):
    """模拟短 TTL 缓存：list_layers 返回旧版本，get_layer 回源返回新版本。"""

    def __init__(self, listed, fresh_items):
        super().__init__(listed)
        self.fresh = {layer.slug: layer for layer in fresh_items}
        self.refresh_calls: list[tuple[str, int | None]] = []

    async def get_layer(self, slug: str, *, version_hint: int | None = None):
        self.refresh_calls.append((slug, version_hint))
        return self.fresh.get(slug)


def test_version_hint_refreshes_stale_metadata_and_returns_immutable_cache_control(app_factory):
    cached = _model_layer(style_version=1, artifact_key="models/12/tileset.json")
    fresh = _model_layer(style_version=2, artifact_key="models/12/tileset.json")
    catalog = StaleListCatalog([cached], [fresh])
    ctx = _models_ctx(app_factory, catalog=catalog)
    ctx.put_object("models/12/tileset.json", b'{"version":2}')
    with TestClient(ctx.app) as client:
        # 无版本提示：沿用短 TTL 缓存（旧版本），只给短缓存。
        stale = client.get("/3dtiles/models/12/tileset.json")
        assert stale.status_code == 200
        assert stale.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert catalog.refresh_calls == []

        # 带新版本提示：回源刷新元数据，版本一致后返回 immutable。
        refreshed = client.get("/3dtiles/models/12/tileset.json?v=2")
        assert refreshed.status_code == 200
        assert refreshed.content == b'{"version":2}'
        assert refreshed.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert catalog.refresh_calls == [("city", 2)]
    assert ctx.storage.open_calls == [
        ("gis-models", "models/12/tileset.json"),
        ("gis-models", "models/12/tileset.json"),
    ]


def test_version_hint_refresh_rejects_layer_removed_or_moved_away(app_factory):
    cached = _model_layer(style_version=1, artifact_key="models/12/tileset.json")
    fresh = _model_layer(style_version=2, artifact_key="models/13/tileset.json")
    catalog = StaleListCatalog([cached], [fresh])
    ctx = _models_ctx(app_factory, catalog=catalog)
    ctx.put_object("models/12/tileset.json", b'{"version":1}')
    ctx.put_object("models/13/tileset.json", b'{"version":2}')
    with TestClient(ctx.app) as client:
        moved = client.get("/3dtiles/models/12/tileset.json?v=2")
        assert moved.status_code == 404
        assert catalog.refresh_calls == [("city", 2)]

        catalog.fresh = {}
        removed = client.get("/3dtiles/models/12/tileset.json?v=2")
        assert removed.status_code == 404
    assert ctx.storage.open_calls == []


def test_white_model_glb_b3dm_cors_etag_mime_and_preflight(app_factory):
    ctx = _models_ctx(app_factory)
    tileset = b'{"asset":{"version":"1.1"},"geometricError":10,"root":{}}'
    glb = b"glTF\x02\x00\x00\x00-white-model"
    b3dm = b"b3dm\x01\x00\x00\x00-white-model"
    ctx.put_object("models/12/tileset.json", tileset, etag='"wm-tileset"')
    ctx.put_object("models/12/0/0/0.glb", glb, etag='"wm-glb"')
    ctx.put_object("models/12/0/0/0.b3dm", b3dm, etag='"wm-b3dm"')
    origin = "http://127.0.0.1:5173"
    resources = [
        (
            "/3dtiles/models/12/tileset.json?v=4",
            tileset,
            "application/json; charset=utf-8",
            '"wm-tileset"',
        ),
        ("/3dtiles/models/12/0/0/0.glb?v=4", glb, "model/gltf-binary", '"wm-glb"'),
        (
            "/3dtiles/models/12/0/0/0.b3dm?v=4",
            b3dm,
            "application/octet-stream",
            '"wm-b3dm"',
        ),
    ]
    with TestClient(ctx.app) as client:
        for path, payload, mime, etag in resources:
            response = client.get(path, headers={"Origin": origin})
            assert response.status_code == 200, path
            assert response.content == payload
            assert response.headers["content-type"] == mime
            assert response.headers["etag"] == etag
            assert response.headers["access-control-allow-origin"] == "*"
            expose = response.headers["access-control-expose-headers"].lower()
            assert "etag" in expose
            assert "content-length" in expose
            assert "content-encoding" in expose
            assert response.headers["content-length"] == str(len(payload))

            head = client.head(path, headers={"Origin": origin})
            assert head.status_code == 200, path
            assert head.content == b""
            assert head.headers["content-type"] == mime
            assert head.headers["etag"] == etag
            assert head.headers["access-control-allow-origin"] == "*"
            assert "etag" in head.headers["access-control-expose-headers"].lower()
            assert head.headers["content-length"] == str(len(payload))

        # Cesium 携带 Authorization / X-API-Key / X-Trace-Id / If-None-Match 时的跨域预检。
        preflight = client.options(
            "/3dtiles/models/12/0/0/0.glb?v=4",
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
    assert ("gis-models", "models/12/0/0/0.glb") in ctx.storage.open_calls
    assert ("gis-models", "models/12/0/0/0.b3dm") in ctx.storage.open_calls


def test_cors_allow_origins_is_configurable(app_factory, settings_factory):
    settings = settings_factory(
        cors_allow_origins="https://maps.example.com, http://localhost:5173"
    )
    ctx = app_factory(settings=settings, layers=[_model_layer()])
    ctx.storage.objects[("gis-models", "models/12/tileset.json")] = b"{}"
    with TestClient(ctx.app) as client:
        allowed = client.get(
            "/3dtiles/models/12/tileset.json",
            headers={"Origin": "https://maps.example.com"},
        )
        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == "https://maps.example.com"
        local = client.get(
            "/3dtiles/models/12/tileset.json",
            headers={"Origin": "http://localhost:5173"},
        )
        assert local.headers["access-control-allow-origin"] == "http://localhost:5173"
        disallowed = client.get(
            "/3dtiles/models/12/tileset.json",
            headers={"Origin": "https://evil.example"},
        )
        assert disallowed.status_code == 200
        assert "access-control-allow-origin" not in disallowed.headers
