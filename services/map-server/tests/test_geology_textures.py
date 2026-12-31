"""地质贴图分发测试：/styles/geology-textures 的 MIME、HEAD、ETag/304、缓存、CORS 与路径安全。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import make_png
from gis_map_server.api.common import SHORT_CACHE_CONTROL
from gis_map_server.api.geology_textures import _validate_texture_subpath
from gis_map_server.errors import BadRequestError
from gis_map_server.storage.s3_client import (
    StorageError,
    StorageInvalidKeyError,
    StorageUnavailableError,
)

_TEXTURE_PREFIX = "/styles/geology-textures/"
_SVG_CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"


def _texture_url(relative_path: str) -> str:
    return f"{_TEXTURE_PREFIX}{relative_path}"


def _textures_ctx(app_factory, *, settings: Any | None = None):
    """构造无图层依赖的测试上下文，并提供向 ``gis-styles`` 桶写入对象的小工具。"""

    ctx = app_factory(layers=[], settings=settings)

    def put(key: str, data: bytes, **metadata: Any) -> None:
        pair = (ctx.settings.s3_styles_bucket, key)
        ctx.storage.objects[pair] = data
        if metadata:
            ctx.storage.object_metadata[pair] = metadata

    ctx.put_object = put
    return ctx


async def _asgi_request(
    app: Any,
    target: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """直接向 ASGI 应用发送原始 target，绕过测试客户端对字面量 ``..``/``//`` 的归一化。"""

    path, _, query = target.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": query.encode("latin-1"),
        "root_path": "",
        "headers": [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in (headers or {}).items()
        ],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    response_status = 0
    response_headers: dict[str, str] = {}
    body = bytearray()
    request_sent = False

    async def receive() -> dict[str, Any]:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}  # pragma: no cover - 仅在连接断开时到达

    async def send(message: dict[str, Any]) -> None:
        nonlocal response_status, response_headers
        if message["type"] == "http.response.start":
            response_status = int(message["status"])
            response_headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in message.get("headers", [])
            }
        elif message["type"] == "http.response.body":
            body.extend(message.get("body", b""))

    await app(scope, receive, send)
    return response_status, response_headers, bytes(body)


def test_geology_texture_routes_registered_for_get_and_head(app_factory):
    ctx = _textures_ctx(app_factory)
    for name in ("geology_texture", "geology_texture_head"):
        assert (
            ctx.app.url_path_for(name, path="tenant/1/tex.png")
            == "/styles/geology-textures/tenant/1/tex.png"
        )


def test_geology_texture_mime_headers_head_and_streaming(app_factory):
    ctx = _textures_ctx(app_factory)
    png = make_png(8, 8)
    svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
        b'<rect width="8" height="8" fill="#C8A97E"/></svg>'
    )
    resources = [
        ("tenant/7/stratum.png", png, "image/png", None),
        ("tenant/7/stratum.webp", b"RIFF\x00\x00\x00\x00WEBP-VP8 ", "image/webp", None),
        ("tenant/7/stratum.jpg", b"\xff\xd8\xff\xe0jpeg-bytes", "image/jpeg", None),
        ("tenant/7/stratum.jpeg", b"\xff\xd8\xff\xe1jpeg-bytes", "image/jpeg", None),
        ("tenant/7/stratum.svg", svg, "image/svg+xml", _SVG_CSP),
        ("tenant/7/UPPER.PNG", png, "image/png", None),
        ("tenant/7/mixed.JpEg", b"\xff\xd8\xff\xe2jpeg-bytes", "image/jpeg", None),
        ("tenant/7/vector.SVG", svg, "image/svg+xml", _SVG_CSP),
    ]
    for index, (relative_path, payload, _mime, _csp) in enumerate(resources):
        ctx.put_object(f"geology-textures/{relative_path}", payload, etag=f'"texture-{index}"')
    origin = "http://127.0.0.1:5173"
    with TestClient(ctx.app) as client:
        for index, (relative_path, payload, mime, csp) in enumerate(resources):
            response = client.get(_texture_url(relative_path), headers={"Origin": origin})
            assert response.status_code == 200, relative_path
            assert response.content == payload, relative_path
            assert response.headers["content-type"] == mime, relative_path
            assert response.headers["cache-control"] == SHORT_CACHE_CONTROL, relative_path
            assert response.headers["etag"] == f'"texture-{index}"', relative_path
            assert response.headers["content-length"] == str(len(payload)), relative_path
            assert response.headers["x-content-type-options"] == "nosniff", relative_path
            assert response.headers["access-control-allow-origin"] == "*", relative_path
            exposed = response.headers["access-control-expose-headers"].lower()
            assert "etag" in exposed, relative_path
            if csp is None:
                assert "content-security-policy" not in response.headers, relative_path
            else:
                assert response.headers["content-security-policy"] == csp, relative_path

            head = client.head(_texture_url(relative_path), headers={"Origin": origin})
            assert head.status_code == 200, relative_path
            assert head.content == b"", relative_path
            assert head.headers["content-type"] == mime, relative_path
            assert head.headers["content-length"] == str(len(payload)), relative_path
            assert head.headers["etag"] == f'"texture-{index}"', relative_path
            assert head.headers["cache-control"] == SHORT_CACHE_CONTROL, relative_path
            assert head.headers["x-content-type-options"] == "nosniff", relative_path
            assert head.headers["access-control-allow-origin"] == "*", relative_path
            if csp is None:
                assert "content-security-policy" not in head.headers, relative_path
            else:
                assert head.headers["content-security-policy"] == csp, relative_path

    assert ctx.storage.open_calls == [
        ("gis-styles", f"geology-textures/{relative_path}")
        for relative_path, _payload, _mime, _csp in resources
        for _ in range(2)
    ]
    assert ctx.catalog.get_calls == []
    assert ctx.repo.calls == []
    assert ctx.engine.tile_calls == []
    assert ctx.engine.wms_calls == []


def test_geology_texture_mime_ignores_untrusted_stored_content_type(app_factory):
    ctx = _textures_ctx(app_factory)
    ctx.put_object(
        "geology-textures/tenant/1/spoofed.png",
        b"not-really-png",
        content_type="text/html; charset=utf-8",
        etag='"spoof"',
    )
    ctx.put_object(
        "geology-textures/tenant/1/spoofed.svg",
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
        content_type="text/html",
        etag='"spoof-svg"',
    )
    with TestClient(ctx.app) as client:
        png_response = client.get(_texture_url("tenant/1/spoofed.png"))
        svg_response = client.get(_texture_url("tenant/1/spoofed.svg"))
    assert png_response.status_code == 200
    assert png_response.headers["content-type"] == "image/png"
    assert png_response.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" not in png_response.headers
    assert svg_response.status_code == 200
    assert svg_response.headers["content-type"] == "image/svg+xml"
    assert svg_response.headers["content-security-policy"] == _SVG_CSP


def test_geology_texture_streams_payload_larger_than_chunk_size(app_factory):
    ctx = _textures_ctx(app_factory)
    payload = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 1024
    ctx.put_object("geology-textures/tenant/1/large.png", payload, etag='"large"')
    with TestClient(ctx.app) as client:
        response = client.get(_texture_url("tenant/1/large.png"))
    assert response.status_code == 200
    assert response.content == payload
    assert response.headers["content-length"] == str(len(payload))
    assert response.headers["etag"] == '"large"'


def test_geology_texture_is_stateless_and_styles_bucket_is_configurable(
    app_factory, settings_factory
):
    default_ctx = _textures_ctx(app_factory)
    default_ctx.put_object("geology-textures/tenant/1/tex.png", b"default")
    with TestClient(default_ctx.app) as client:
        response = client.get(_texture_url("tenant/1/tex.png"))
    assert response.status_code == 200
    assert default_ctx.storage.open_calls == [("gis-styles", "geology-textures/tenant/1/tex.png")]
    assert default_ctx.catalog.get_calls == []
    assert default_ctx.repo.calls == []
    assert default_ctx.engine.tile_calls == []
    assert default_ctx.engine.wms_calls == []

    settings = settings_factory(s3_styles_bucket="custom-styles")
    custom_ctx = _textures_ctx(app_factory, settings=settings)
    custom_ctx.put_object("geology-textures/tenant/1/tex.png", b"custom")
    with TestClient(custom_ctx.app) as client:
        custom = client.get(_texture_url("tenant/1/tex.png"))
    assert custom.status_code == 200
    assert custom.content == b"custom"
    assert custom_ctx.storage.open_calls == [("custom-styles", "geology-textures/tenant/1/tex.png")]


def test_geology_texture_cache_control_version_hint_and_etag_revalidation(app_factory):
    ctx = _textures_ctx(app_factory)
    first = b"texture-v1"
    second = b"texture-v2"
    ctx.put_object("geology-textures/tenant/1/tex.png", first, etag='"tex-v1"')
    origin = "http://127.0.0.1:5173"
    with TestClient(ctx.app) as client:
        for url in (
            _texture_url("tenant/1/tex.png"),
            _texture_url("tenant/1/tex.png") + "?v=0",
            _texture_url("tenant/1/tex.png") + "?v=7",
            _texture_url("tenant/1/tex.png") + "?v=123456789012345678",
        ):
            response = client.get(url, headers={"Origin": origin})
            assert response.status_code == 200, url
            assert response.content == first, url
            assert response.headers["cache-control"] == SHORT_CACHE_CONTROL, url
            assert "immutable" not in response.headers["cache-control"], url
            assert response.headers["etag"] == '"tex-v1"', url
            assert response.headers["access-control-allow-origin"] == "*", url

        conditional = client.get(
            _texture_url("tenant/1/tex.png") + "?v=7",
            headers={"Origin": origin, "If-None-Match": '"tex-v1"'},
        )
        assert conditional.status_code == 304
        assert conditional.content == b""
        assert conditional.headers["etag"] == '"tex-v1"'
        assert conditional.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert "immutable" not in conditional.headers["cache-control"]
        assert conditional.headers["access-control-allow-origin"] == "*"

        for token in ('W/"tex-v1"', '"other", "tex-v1"', "*"):
            cached = client.get(_texture_url("tenant/1/tex.png"), headers={"If-None-Match": token})
            assert cached.status_code == 304, token
            assert cached.content == b""

        head_cached = client.head(
            _texture_url("tenant/1/tex.png") + "?v=7",
            headers={"If-None-Match": '"tex-v1"'},
        )
        assert head_cached.status_code == 304
        assert head_cached.content == b""
        assert head_cached.headers["etag"] == '"tex-v1"'
        assert head_cached.headers["cache-control"] == SHORT_CACHE_CONTROL

        mismatch = client.get(
            _texture_url("tenant/1/tex.png"), headers={"If-None-Match": '"other"'}
        )
        assert mismatch.status_code == 200
        assert mismatch.content == first

        # 只检查请求路径的原始编码；查询串中的百分号编码不影响贴图读取。
        encoded_query = client.get(
            _texture_url("tenant/1/tex.png") + "?v=7&note=%E5%9C%B0%E8%B4%A8"
        )
        assert encoded_query.status_code == 200
        assert encoded_query.content == first
        assert encoded_query.headers["cache-control"] == SHORT_CACHE_CONTROL

        # 同一 Key 覆盖更新后旧 ETag 不再命中 304；即使带 ?v= 也不会被 immutable 钉死。
        ctx.put_object("geology-textures/tenant/1/tex.png", second, etag='"tex-v2"')
        refreshed = client.get(
            _texture_url("tenant/1/tex.png") + "?v=7",
            headers={"If-None-Match": '"tex-v1"'},
        )
        assert refreshed.status_code == 200
        assert refreshed.content == second
        assert refreshed.headers["etag"] == '"tex-v2"'
        assert refreshed.headers["cache-control"] == SHORT_CACHE_CONTROL

        revalidated = client.get(
            _texture_url("tenant/1/tex.png") + "?v=7",
            headers={"If-None-Match": '"tex-v2"'},
        )
        assert revalidated.status_code == 304
        assert revalidated.headers["etag"] == '"tex-v2"'


@pytest.mark.parametrize(
    "raw_v",
    [
        "",
        "-1",
        "01",
        "00",
        "1.0",
        "abc",
        " 1",
        "1 ",
        "+1",
        "0x10",
        "1e2",
        "１２",
        "1234567890123456789",
    ],
)
def test_geology_texture_rejects_malformed_version_hint(app_factory, raw_v):
    ctx = _textures_ctx(app_factory)
    ctx.put_object("geology-textures/tenant/1/tex.png", b"png")
    with TestClient(ctx.app) as client:
        response = client.get(_texture_url("tenant/1/tex.png"), params={"v": raw_v})
    assert response.status_code == 400
    payload = response.json()["error"]
    assert payload["code"] == "INVALID_PARAMETER"
    assert payload["locator"] == "v"
    assert ctx.storage.open_calls == []


def test_geology_texture_svg_csp_and_conditional_responses(app_factory):
    ctx = _textures_ctx(app_factory)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="1" height="1"/></svg>'
    ctx.put_object("geology-textures/tenant/1/pattern.svg", svg, etag='"svg-1"')
    with TestClient(ctx.app) as client:
        response = client.get(_texture_url("tenant/1/pattern.svg"))
        assert response.status_code == 200
        assert response.content == svg
        assert response.headers["content-type"] == "image/svg+xml"
        assert response.headers["content-security-policy"] == _SVG_CSP
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == SHORT_CACHE_CONTROL

        head = client.head(_texture_url("tenant/1/pattern.svg"))
        assert head.status_code == 200
        assert head.headers["content-security-policy"] == _SVG_CSP

        not_modified = client.get(
            _texture_url("tenant/1/pattern.svg"),
            headers={"If-None-Match": '"svg-1"'},
        )
        assert not_modified.status_code == 304
        assert not_modified.content == b""
        assert not_modified.headers["etag"] == '"svg-1"'
        assert not_modified.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert not_modified.headers["content-security-policy"] == _SVG_CSP


def test_geology_texture_cors_headers_and_preflight(app_factory):
    ctx = _textures_ctx(app_factory)
    ctx.put_object("geology-textures/tenant/1/cors.png", b"cors-png", etag='"cors"')
    origin = "http://127.0.0.1:5173"
    with TestClient(ctx.app) as client:
        response = client.get(_texture_url("tenant/1/cors.png"), headers={"Origin": origin})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == "*"
        exposed = response.headers["access-control-expose-headers"].lower()
        assert "etag" in exposed
        assert "content-length" in exposed

        ctx.storage.open_calls.clear()
        preflight = client.options(
            _texture_url("tenant/1/cors.png"),
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "if-none-match",
            },
        )
        assert preflight.status_code in {200, 204}
        assert preflight.headers["access-control-allow-origin"] == "*"
        allow_methods = preflight.headers["access-control-allow-methods"]
        assert "GET" in allow_methods
        assert "HEAD" in allow_methods
        assert "if-none-match" in preflight.headers["access-control-allow-headers"].lower()
        assert ctx.storage.open_calls == []


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_geology_texture_rejects_write_methods(app_factory, method):
    ctx = _textures_ctx(app_factory)
    ctx.put_object("geology-textures/tenant/1/tex.png", b"png")
    with TestClient(ctx.app) as client:
        response = client.request(method, _texture_url("tenant/1/tex.png"))
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert ctx.storage.open_calls == []


def test_geology_texture_missing_object_is_404_without_leaking_internals(app_factory):
    ctx = _textures_ctx(app_factory)
    ctx.put_object("styles/layer_1_v1.xml", b"<Map/>")
    with TestClient(ctx.app) as client:
        response = client.get(_texture_url("tenant/9/missing.png"))
        head = client.head(_texture_url("tenant/9/missing.png"))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
    assert response.headers["x-trace-id"]
    assert response.headers["cache-control"] == "no-store"
    for leaked in ("gis-styles", "geology-textures", "tenant/9/missing.png", "layer_1_v1"):
        assert leaked not in response.text
    assert head.status_code == 404
    assert head.content == b""
    assert ctx.storage.open_calls == [
        ("gis-styles", "geology-textures/tenant/9/missing.png"),
        ("gis-styles", "geology-textures/tenant/9/missing.png"),
    ]


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_code"),
    [
        (StorageUnavailableError("rustfs down unit-test-secret"), 503, "UPSTREAM_UNAVAILABLE"),
        (StorageError("storage boom unit-test-secret"), 503, "UPSTREAM_UNAVAILABLE"),
        (TimeoutError("timed out unit-test-secret"), 503, "UPSTREAM_UNAVAILABLE"),
        (OSError("socket failed unit-test-secret"), 503, "UPSTREAM_UNAVAILABLE"),
        (StorageInvalidKeyError("bad key unit-test-secret"), 400, "INVALID_PARAMETER"),
    ],
)
def test_geology_texture_storage_errors_map_to_safe_responses(
    app_factory, error, expected_status, expected_code
):
    ctx = _textures_ctx(app_factory)
    ctx.storage.open_error = error
    with TestClient(ctx.app) as client:
        response = client.get(_texture_url("tenant/1/tex.png"))
        head = client.head(_texture_url("tenant/1/tex.png"))
    assert response.status_code == expected_status
    assert response.json()["error"]["code"] == expected_code
    for leaked in (
        "unit-test-secret",
        "gis-styles",
        "geology-textures",
        "rustfs down",
        "storage boom",
        "bad key",
    ):
        assert leaked not in response.text
    assert head.status_code == expected_status
    assert head.content == b""
    assert ctx.storage.open_calls


@pytest.mark.parametrize(
    "path",
    [
        "tenant/1/tex.png",
        "tenant/1/tex.webp",
        "tenant/1/tex.jpg",
        "tenant/1/tex.jpeg",
        "tenant/1/tex.svg",
        "tenant/1/TEX.PNG",
        "tenant/1/Tex.JpEg",
        "deep/tenant/7/id-42_0.svg",
    ],
)
def test_validate_texture_subpath_accepts_allowlisted_suffixes(path):
    assert _validate_texture_subpath(path) == path


@pytest.mark.parametrize(
    "path",
    [
        "",
        "../secret.png",
        "tenant/../../secret.png",
        "tenant/1/..",
        "tenant/1/../2/tex.png",
        "tenant/1/..png",
        "/etc/passwd.png",
        "tenant\\1\\tex.png",
        "tenant//1/tex.png",
        "tenant/./1/tex.png",
        "tenant/1/./tex.png",
        "tenant/1/tex.png/",
        "tenant/1/tex.png\x00",
        "tenant/1/tex\n.png",
        "tenant/1/tex\x7f.png",
        "tenant/1/tex%2epng",
        "tenant/1/tex%2e%2e.png",
        "tenant/1/tex%.png",
        "/vsis3/gis-raw/tex.png",
        "tenant/1/vsi/tex.png",
        "tenant/1/VSI/tex.png",
        "tenant/1/vsis3/tex.png",
        ".png",
        "tenant/1/.png",
    ],
)
def test_validate_texture_subpath_rejects_traversal_controls_and_encodings(path):
    with pytest.raises(BadRequestError) as excinfo:
        _validate_texture_subpath(path)
    assert excinfo.value.status_code == 400
    assert excinfo.value.code == "INVALID_PARAMETER"
    assert excinfo.value.locator == "path"


@pytest.mark.parametrize(
    "path",
    [
        "tenant/1/tex.txt",
        "tenant/1/tex.xml",
        "tenant/1/tex.html",
        "tenant/1/tex.json",
        "tenant/1/tex.js",
        "tenant/1/tex.svgz",
        "tenant/1/tex.png.bak",
        "tenant/1/tex",
        "tenant/1/tex.",
        "tenant/1/tex.bmp",
        "tenant/1/tex.gif",
        "tenant/1/layer_1_v1.xml",
    ],
)
def test_validate_texture_subpath_rejects_non_allowlisted_extensions(path):
    with pytest.raises(BadRequestError) as excinfo:
        _validate_texture_subpath(path)
    assert excinfo.value.status_code == 400
    assert excinfo.value.code == "INVALID_PARAMETER"
    assert excinfo.value.locator == "path"


def test_validate_texture_subpath_checks_path_safety_before_extension():
    with pytest.raises(BadRequestError) as excinfo:
        _validate_texture_subpath("../secret.txt")
    assert ".." in excinfo.value.message
    assert "地质贴图仅支持" not in excinfo.value.message


@pytest.mark.parametrize(
    "path",
    [
        "/styles/geology-textures/%2e%2e/styles/layer_1_v1.xml",
        "/styles/geology-textures/%252e%252e/styles/layer_1_v1.xml",
        "/styles/geology-textures/tenant/1/..%2f..%2fstyles%2flayer_1_v1.xml",
        "/styles/geology-textures/tenant/1/%2e%2e%2f%2e%2e%2fsecret.png",
        "/styles/geology-textures/tenant/1/..%5c..%5csecret.png",
        "/styles/geology-textures/%2fetc%2fpasswd.png",
        "/styles/geology-textures/tenant/1/a.png%00",
        "/styles/geology-textures/tenant/1/a%2epng",
        "/styles/geology-textures/tenant%2f1%2fa.png",
        "/styles/geology-textures/tenant/1/a%20b.png",
        "/styles/geology-textures/tenant/1/a%252epng",
        "/styles/geology-textures/%2e%2e%2f%2e%2e%2fstyles%2flayer_1_v1.xml",
        "/styles/geology-textures/tenant/1/%2e%2e/%2e%2e/secret.png",
        "/styles/geology-textures/%2e%2e%2fsecret.png",
        "/styles/geology-textures/..%2f..%2fstyles%2flayer_1_v1.xml",
        "/styles/geology%2dtextures/tenant/1/a.png",
        "/styles%2fgeology-textures%2ftenant%2f1%2fa.png",
    ],
)
def test_geology_texture_endpoint_rejects_raw_encoded_paths(app_factory, path):
    ctx = _textures_ctx(app_factory)
    ctx.put_object("styles/layer_1_v1.xml", b"<Map/>", etag='"layer-style"')
    ctx.put_object("geology-textures/tenant/1/a.png", b"png", etag='"png"')
    ctx.put_object("geology-textures/secret.png", b"secret")
    with TestClient(ctx.app) as client:
        response = client.get(path)
    assert response.status_code == 400, (path, response.status_code, response.text)
    assert response.json()["error"]["code"] == "INVALID_PARAMETER"
    assert ctx.storage.open_calls == []


def test_geology_texture_checks_raw_encoding_before_extension_and_storage(app_factory):
    ctx = _textures_ctx(app_factory)
    ctx.put_object("geology-textures/tenant/1/a.txt", b"txt")
    with TestClient(ctx.app) as client:
        encoded = client.get(_texture_url("tenant/1/a%2etxt"))
        plain = client.get(_texture_url("tenant/1/a.txt"))
    assert encoded.status_code == 400
    assert "编码" in encoded.json()["error"]["message"]
    assert plain.status_code == 400
    assert "地质贴图仅支持" in plain.json()["error"]["message"]
    assert ctx.storage.open_calls == []


@pytest.mark.parametrize(
    "target",
    [
        "/styles/geology-textures/../styles/layer_1_v1.xml",
        "/styles/geology-textures/tenant/1/../../styles/layer_1_v1.xml",
        "/styles/geology-textures/tenant/1/..",
        "/styles/geology-textures//etc/passwd.png",
        "/styles/geology-textures/tenant\\1\\a.png",
        "/styles/geology-textures/tenant/1\\..\\a.png",
        "/styles/geology-textures/tenant//1/a.png",
        "/styles/geology-textures/tenant/./1/a.png",
        "/styles/geology-textures/tenant/1/a.png/",
        "/styles/geology-textures/tenant/1/./a.png",
        "/styles/geology-textures/tenant/1/a\x00b.png",
        "/styles/geology-textures/",
        "/styles/geology-textures/tenant/1/%2e%2e/a.png",
    ],
)
async def test_geology_texture_endpoint_rejects_decoded_malformed_paths(app_factory, target):
    ctx = _textures_ctx(app_factory)
    ctx.put_object("styles/layer_1_v1.xml", b"<Map/>", etag='"layer-style"')
    ctx.put_object("geology-textures/tenant/1/a.png", b"png", etag='"png"')
    ctx.put_object("geology-textures/tenant/1/a\x00b.png", b"nul")
    status, _headers, body = await _asgi_request(ctx.app, target)
    assert status == 400, (target, status, body[:200])
    assert ctx.storage.open_calls == []
    text = body.decode("utf-8", "replace")
    payload = json.loads(body)
    assert payload["error"]["code"] == "INVALID_PARAMETER"
    assert payload["error"]["locator"] == "path"
    assert "gis-styles" not in text
    assert "layer_1_v1" not in text


async def test_geology_texture_rejects_newline_control_char_without_storage_access(app_factory):
    ctx = _textures_ctx(app_factory)
    ctx.put_object("geology-textures/tenant/1/a\nb.png", b"newline")
    ctx.put_object("geology-textures/tenant/1/a.png", b"png")
    status, _headers, body = await _asgi_request(
        ctx.app, "/styles/geology-textures/tenant/1/a\nb.png"
    )
    assert status in {400, 404}
    assert ctx.storage.open_calls == []
    assert b"newline" not in body
    with TestClient(ctx.app) as client:
        encoded = client.get(_texture_url("tenant/1/a%0ab.png"))
    assert encoded.status_code in {400, 404}
    assert ctx.storage.open_calls == []


def test_geology_texture_prefix_confinement_and_extension_allowlist(app_factory):
    ctx = _textures_ctx(app_factory)
    ctx.put_object("styles/layer_1_v1.xml", b"<Map/>")
    ctx.put_object("styles/geology-textures/tenant/1/decoy.png", b"outside-prefix")
    ctx.put_object("geology-textures/tenant/1/valid.png", b"valid")
    disallowed = (
        "notes.xml",
        "notes.txt",
        "notes.html",
        "notes.json",
        "noext",
        "a.png.bak",
        "a.svgz",
    )
    for name in disallowed:
        ctx.put_object(f"geology-textures/tenant/1/{name}", f"content-{name}".encode())
    with TestClient(ctx.app) as client:
        ok = client.get(_texture_url("tenant/1/valid.png"))
        assert ok.status_code == 200
        assert ok.content == b"valid"
        assert ctx.storage.open_calls == [("gis-styles", "geology-textures/tenant/1/valid.png")]

        ctx.storage.open_calls.clear()
        for name in disallowed:
            response = client.get(_texture_url(f"tenant/1/{name}"))
            assert response.status_code == 400, name
            payload = response.json()["error"]
            assert payload["code"] == "INVALID_PARAMETER", name
            assert payload["locator"] == "path", name
            assert "gis-styles" not in response.text, name
        assert ctx.storage.open_calls == []

        # 外层 styles 桶中的样式 XML/对象永远无法通过本路由读取。
        assert client.get("/styles/layer_1_v1.xml").status_code == 404
        assert client.get(_texture_url("styles/layer_1_v1.xml")).status_code == 400
        assert ctx.storage.open_calls == []

        # 同名前缀但不在 geology-textures/ 下的诱饵对象不会被读取。
        decoy = client.get(_texture_url("tenant/1/decoy.png"))
        assert decoy.status_code == 404
        assert ctx.storage.open_calls == [("gis-styles", "geology-textures/tenant/1/decoy.png")]
