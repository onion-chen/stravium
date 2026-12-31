"""地形分发接口测试：layer.json、.terrain/PNG/WebP、gzip 透传、版本缓存与路径安全。"""

from __future__ import annotations

import gzip
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import make_layer, make_png
from gis_map_server.api.common import IMMUTABLE_CACHE_CONTROL, SHORT_CACHE_CONTROL
from gis_map_server.api.objects import validate_object_subpath
from gis_map_server.errors import BadRequestError
from gis_map_server.storage.s3_client import StorageUnavailableError


def _terrain_layer(**overrides: Any):
    defaults: dict[str, Any] = {
        "id": 7,
        "slug": "dem",
        "name": "演示地形",
        "dataset_id": 42,
        "style_key": None,
        "style_version": 3,
        "service_type": "terrain",
        "category": "terrain",
        "artifact_key": "terrain/42",
        "table_name": None,
        "center_lng": 116.4,
        "center_lat": 39.9,
        "center_alt": 48.0,
    }
    defaults.update(overrides)
    return make_layer(**defaults)


def _terrain_ctx(app_factory, layer=None, *, settings_overrides: dict[str, Any] | None = None):
    ctx = app_factory(layers=[layer or _terrain_layer()])

    def put(key: str, data: bytes, **metadata: Any) -> None:
        pair = (ctx.settings.s3_terrain_bucket, key)
        ctx.storage.objects[pair] = data
        if metadata:
            ctx.storage.object_metadata[pair] = metadata

    ctx.put_object = put
    return ctx


def test_terrain_layer_json_returns_json_metadata_and_version_cache_headers(app_factory):
    layer = _terrain_layer(artifact_key="terrain/42/")
    ctx = _terrain_ctx(app_factory, layer)
    payload = b'{"tilejson":"2.0.0","tiles":["{z}/{x}/{y}.terrain"]}'
    ctx.put_object("terrain/42/layer.json", payload, etag='"terrain-json-etag"')
    with TestClient(ctx.app) as client:
        response = client.get("/terrain/dem/layer.json")
        assert response.status_code == 200
        assert response.content == payload
        assert response.headers["content-type"] == "application/json; charset=utf-8"
        assert response.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert response.headers["etag"] == '"terrain-json-etag"'
        assert response.headers["content-length"] == str(len(payload))
        assert response.headers["x-content-type-options"] == "nosniff"
        assert ctx.catalog.get_calls[-1] == ("dem", None)

        versioned = client.get("/terrain/dem/layer.json?v=3")
        assert versioned.status_code == 200
        assert versioned.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert versioned.content == payload

        stale_hint = client.get("/terrain/dem/layer.json?v=2")
        assert stale_hint.status_code == 200
        assert stale_hint.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert ctx.catalog.get_calls[-1] == ("dem", 2)

        for bad_v in ("abc", "-1", "03", "1.5", ""):
            bad = client.get(f"/terrain/dem/layer.json?v={bad_v}")
            assert bad.status_code == 400, bad_v
    assert ctx.storage.open_calls == [
        ("gis-terrain", "terrain/42/layer.json"),
        ("gis-terrain", "terrain/42/layer.json"),
        ("gis-terrain", "terrain/42/layer.json"),
    ]


def test_terrain_subresources_mime_gzip_and_headers(app_factory):
    ctx = _terrain_ctx(app_factory)
    compressed = gzip.compress(b'{"quantized":"mesh"}')
    plain_mesh = b"not-gzip-quantized-mesh"
    gzip_plain = gzip.compress(b"declared-gzip-raw")
    png = make_png(8, 8, (10, 20, 30, 255))
    ctx.put_object("terrain/42/0/0/0.terrain", compressed, etag='"gz-etag"')
    ctx.put_object("terrain/42/1/0/0.terrain", plain_mesh)
    ctx.put_object("terrain/42/2/0/0.png", png, content_type="image/png")
    ctx.put_object("terrain/42/2/1/0.webp", b"RIFF-webp")
    ctx.put_object(
        "terrain/42/3/0/0.terrain",
        gzip_plain,
        content_encoding="gzip",
        content_type="application/octet-stream",
    )
    ctx.put_object(
        "terrain/42/4/0/0.custom",
        b"custom-binary",
        content_type="application/x-terrain-extra",
    )
    with TestClient(ctx.app) as client:
        gz = client.get("/terrain/dem/0/0/0.terrain?v=3")
        assert gz.status_code == 200
        # httpx 按 Content-Encoding 自动解压；线上原始传输仍是已压缩字节。
        assert gz.content == b'{"quantized":"mesh"}'
        assert gz.headers["content-encoding"] == "gzip"
        assert gz.headers["content-type"] == "application/vnd.quantized-mesh"
        assert gz.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert gz.headers["etag"] == '"gz-etag"'
        assert gz.headers["content-length"] == str(len(compressed))

        plain = client.get("/terrain/dem/1/0/0.terrain?v=2")
        assert plain.status_code == 200
        assert plain.content == plain_mesh
        assert "content-encoding" not in plain.headers
        assert plain.headers["content-type"] == "application/vnd.quantized-mesh"
        assert plain.headers["cache-control"] == SHORT_CACHE_CONTROL

        image_png = client.get("/terrain/dem/2/0/0.png")
        assert image_png.status_code == 200
        assert image_png.content == png
        assert image_png.headers["content-type"] == "image/png"

        image_webp = client.get("/terrain/dem/2/1/0.webp")
        assert image_webp.status_code == 200
        assert image_webp.headers["content-type"] == "image/webp"

        declared_gzip = client.get("/terrain/dem/3/0/0.terrain")
        assert declared_gzip.status_code == 200
        assert declared_gzip.content == b"declared-gzip-raw"
        assert declared_gzip.headers["content-encoding"] == "gzip"
        assert declared_gzip.headers["content-type"] == "application/vnd.quantized-mesh"

        unknown = client.get("/terrain/dem/4/0/0.custom")
        assert unknown.status_code == 200
        assert unknown.headers["content-type"] == "application/x-terrain-extra"
    assert ctx.storage.open_calls == [
        ("gis-terrain", "terrain/42/0/0/0.terrain"),
        ("gis-terrain", "terrain/42/1/0/0.terrain"),
        ("gis-terrain", "terrain/42/2/0/0.png"),
        ("gis-terrain", "terrain/42/2/1/0.webp"),
        ("gis-terrain", "terrain/42/3/0/0.terrain"),
        ("gis-terrain", "terrain/42/4/0/0.custom"),
    ]


def test_terrain_head_returns_headers_without_body(app_factory):
    ctx = _terrain_ctx(app_factory)
    payload = b'{"ok":true}'
    compressed = gzip.compress(b"head-terrain")
    ctx.put_object("terrain/42/layer.json", payload, etag='"head-etag"')
    ctx.put_object("terrain/42/0/0/0.terrain", compressed)
    with TestClient(ctx.app) as client:
        layer_json = client.head("/terrain/dem/layer.json?v=3")
        assert layer_json.status_code == 200
        assert layer_json.content == b""
        assert layer_json.headers["content-length"] == str(len(payload))
        assert layer_json.headers["content-type"] == "application/json; charset=utf-8"
        assert layer_json.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert layer_json.headers["etag"] == '"head-etag"'

        mesh = client.head("/terrain/dem/0/0/0.terrain")
        assert mesh.status_code == 200
        assert mesh.content == b""
        assert mesh.headers["content-length"] == str(len(compressed))
        assert mesh.headers["content-encoding"] == "gzip"
        assert mesh.headers["content-type"] == "application/vnd.quantized-mesh"
    assert ctx.storage.open_calls == [
        ("gis-terrain", "terrain/42/layer.json"),
        ("gis-terrain", "terrain/42/0/0/0.terrain"),
    ]


@pytest.mark.parametrize(
    "layer_overrides",
    [
        {"enabled": False},
        {"status": "processing"},
        {"status": "failed"},
        {"service_type": "wms_wmts", "category": "vector", "style_key": "styles/layer_7_v1.xml"},
        {"service_type": "wfs", "category": "vector", "style_key": None},
        {
            "service_type": "3dtiles",
            "category": "model_3d",
            "artifact_key": "models/12/tileset.json",
        },
    ],
)
def test_terrain_unpublished_or_wrong_service_type_is_404(app_factory, layer_overrides):
    layer = _terrain_layer(**layer_overrides)
    ctx = _terrain_ctx(app_factory, layer)
    ctx.put_object("terrain/42/layer.json", b"{}")
    ctx.put_object("terrain/42/0/0/0.terrain", gzip.compress(b"mesh"))
    with TestClient(ctx.app) as client:
        for path in (
            "/terrain/dem/layer.json",
            "/terrain/dem/layer.json?v=3",
            "/terrain/dem/0/0/0.terrain",
        ):
            response = client.get(path)
            assert response.status_code == 404, path
            assert response.json()["error"]["code"] == "LAYER_NOT_FOUND"
    assert ctx.storage.open_calls == []


def test_terrain_missing_slug_and_unusable_artifact_key_are_404(app_factory):
    ctx = _terrain_ctx(app_factory, _terrain_layer(slug="published"))
    with TestClient(ctx.app) as client:
        assert client.get("/terrain/missing/layer.json").status_code == 404
        assert client.get("/terrain/missing/0/0/0.terrain").status_code == 404
    assert ctx.storage.open_calls == []

    for bad_key in (
        None,
        "",
        "/terrain/42",
        "../secret",
        "terrain/../secret",
        "terrain/42/..",
        "terrain\\42",
        "terrain/42/%2e%2e/secret",
        "/vsis3/gis-raw/raw.tif",
        "terrain//42",
    ):
        layer = _terrain_layer(artifact_key=bad_key)
        bad_ctx = _terrain_ctx(app_factory, layer)
        bad_ctx.put_object("terrain/42/layer.json", b"{}")
        with TestClient(bad_ctx.app) as client:
            response = client.get("/terrain/dem/layer.json")
            assert response.status_code == 404, bad_key
        assert bad_ctx.storage.open_calls == []


@pytest.mark.parametrize(
    "path",
    [
        "../secret",
        "terrain/../../secret",
        "/etc/passwd",
        "terrain\\secret",
        "terrain//secret",
        "terrain/./secret",
        "terrain/secret/",
        "",
        "terrain/%2e%2e/secret",
        "terrain/secret%2f..%2f..%2fraw",
        "terrain/a\x00b",
        "terrain/a\nb",
        "terrain/./x",
    ],
)
def test_validate_object_subpath_rejects_traversal_and_encodings(path):
    with pytest.raises(BadRequestError):
        validate_object_subpath(path)


@pytest.mark.parametrize(
    "path",
    [
        "/terrain/dem/%2e%2e/secret",
        "/terrain/dem/%252e%252e/secret",
        "/terrain/dem/..%2fsecret",
        "/terrain/dem/%2e%2e%2fsecret",
        "/terrain/dem/0/..%5c..%5csecret",
        "/terrain/dem/%2fetc%2fpasswd",
        "/terrain/dem/0/%252e%252e/secret",
        "/terrain/dem/layer%2ejson",
        "/terrain/dem/0/0/0.terrain%00.png",
    ],
)
def test_terrain_endpoint_rejects_url_encoded_traversal(app_factory, path):
    ctx = _terrain_ctx(app_factory)
    ctx.put_object("terrain/42/layer.json", b"{}")
    ctx.put_object("terrain/42/0/0/0.terrain", gzip.compress(b"mesh"))
    with TestClient(ctx.app) as client:
        response = client.get(path)
        assert response.status_code in (400, 404), (path, response.status_code, response.text)
        assert response.status_code == 400, (path, response.status_code, response.text)
    assert ctx.storage.open_calls == []


@pytest.mark.parametrize(
    "path",
    [
        "/terrain/dem/a//b.png",
        "/terrain/dem/./a.png",
        "/terrain/dem/.hidden.png",
    ],
)
def test_terrain_endpoint_rejects_malformed_paths(app_factory, path):
    ctx = _terrain_ctx(app_factory)
    with TestClient(ctx.app) as client:
        response = client.get(path)
        assert response.status_code in (400, 404), (path, response.status_code)
        # 归一化后若仍落在合法前缀下，也只允许访问已有对象；绝不能越出 artifact 前缀。
        for bucket, key in ctx.storage.open_calls:
            assert bucket == ctx.settings.s3_terrain_bucket
            assert key.startswith("terrain/42/")


def test_terrain_missing_object_and_storage_unavailable_error_mapping(app_factory):
    ctx = _terrain_ctx(app_factory)
    ctx.put_object("terrain/42/layer.json", b"{}")
    with TestClient(ctx.app) as client:
        missing = client.get("/terrain/dem/9/9/9.terrain")
        assert missing.status_code == 404
        assert missing.headers["x-trace-id"]
        assert "gis-" not in missing.text  # 不泄露内部桶/对象 Key
        assert ctx.storage.open_calls[-1] == ("gis-terrain", "terrain/42/9/9/9.terrain")

        ctx.storage.open_error = StorageUnavailableError("rustfs down")
        unavailable = client.get("/terrain/dem/layer.json")
        assert unavailable.status_code == 503
        assert unavailable.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
        assert "rustfs down" not in unavailable.text
        assert "unit-test-secret" not in unavailable.text
