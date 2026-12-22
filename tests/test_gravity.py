"""重力数据分发测试：/gravity manifest、frames、白名单、缓存与 CORS。"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import make_layer
from gis_map_server.api.common import IMMUTABLE_CACHE_CONTROL, SHORT_CACHE_CONTROL


def _gravity_layer(**overrides: Any):
    defaults: dict[str, Any] = {
        "id": 13,
        "slug": "gravity-demo",
        "name": "时变重力数据",
        "dataset_id": 13,
        "style_key": None,
        "style_version": 2,
        "category": "gravity_field",
        "service_type": "gravity_field",
        "service_version": "1.0",
        "artifact_key": "gravity/13/manifest.json",
        "table_name": None,
        "srid": 4326,
        "bbox": (-180.0, -90.0, 180.0, 90.0),
    }
    defaults.update(overrides)
    return make_layer(**defaults)


def _gravity_ctx(app_factory, layers=None, *, settings=None):
    ctx = app_factory(layers=layers or [_gravity_layer()], settings=settings)

    def put(key: str, data: bytes, **metadata: Any) -> None:
        pair = (ctx.settings.s3_gravity_bucket, key)
        ctx.storage.objects[pair] = data
        if metadata:
            ctx.storage.object_metadata[pair] = metadata

    ctx.put_object = put
    return ctx


def test_gravity_manifest_and_frame_headers_cache_head_and_cors(app_factory):
    ctx = _gravity_ctx(app_factory)
    manifest = b'{"schemaVersion":1,"grid":{"width":2,"height":1}}'
    frame = b"\x00\x00\x80\x3f\x00\x00\x00\x40"
    preview = b"\x89PNG\r\n\x1a\n-preview"
    frame_json = b'{"epoch":"2024-01-01"}'
    ctx.put_object("gravity/13/manifest.json", manifest, etag='"gravity-manifest"')
    ctx.put_object("gravity/13/frames/0000.f32", frame, etag='"gravity-f32"')
    ctx.put_object("gravity/13/frames/0000.png", preview, etag='"gravity-png"')
    ctx.put_object("gravity/13/frames/0000.json", frame_json, etag='"gravity-json"')
    origin = "http://127.0.0.1:5173"
    with TestClient(ctx.app) as client:
        response = client.get(
            "/gravity/gravity-demo/manifest.json?v=2",
            headers={"Origin": origin},
        )
        assert response.status_code == 200
        assert response.content == manifest
        assert response.headers["content-type"] == "application/json; charset=utf-8"
        assert response.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert response.headers["etag"] == '"gravity-manifest"'
        assert response.headers["access-control-allow-origin"] == "*"
        assert "etag" in response.headers["access-control-expose-headers"].lower()

        unversioned = client.get("/gravity/gravity-demo/manifest.json")
        assert unversioned.status_code == 200
        assert unversioned.headers["cache-control"] == SHORT_CACHE_CONTROL
        stale_hint = client.get("/gravity/gravity-demo/manifest.json?v=1")
        assert stale_hint.status_code == 200
        assert stale_hint.headers["cache-control"] == SHORT_CACHE_CONTROL

        head = client.head(
            "/gravity/gravity-demo/manifest.json?v=2",
            headers={"Origin": origin},
        )
        assert head.status_code == 200
        assert head.content == b""
        assert head.headers["content-type"] == "application/json; charset=utf-8"
        assert head.headers["etag"] == '"gravity-manifest"'
        assert head.headers["access-control-allow-origin"] == "*"

        resources = [
            ("0000.f32", frame, "application/octet-stream", '"gravity-f32"'),
            ("0000.png", preview, "image/png", '"gravity-png"'),
            ("0000.json", frame_json, "application/json; charset=utf-8", '"gravity-json"'),
        ]
        for filename, payload, mime, etag in resources:
            path = f"/gravity/gravity-demo/frames/{filename}?v=2"
            frame_response = client.get(path, headers={"Origin": origin})
            assert frame_response.status_code == 200, filename
            assert frame_response.content == payload
            assert frame_response.headers["content-type"] == mime
            assert frame_response.headers["etag"] == etag
            assert frame_response.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
            assert frame_response.headers["access-control-allow-origin"] == "*"
            frame_head = client.head(path)
            assert frame_head.status_code == 200
            assert frame_head.content == b""
            assert frame_head.headers["content-type"] == mime
            assert frame_head.headers["etag"] == etag
    assert {bucket for bucket, _key in ctx.storage.open_calls} == {"gis-cog"}


@pytest.mark.parametrize(
    "filename",
    ["000.f32", "00000.f32", "0000.F32", "0000.txt", "abcd.f32", "0000.f32.bak", "-001.f32"],
)
def test_gravity_frame_filename_whitelist(app_factory, filename):
    ctx = _gravity_ctx(app_factory)
    ctx.put_object("gravity/13/manifest.json", b"{}")
    with TestClient(ctx.app) as client:
        response = client.get(f"/gravity/gravity-demo/frames/{filename}")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_PARAMETER"


def test_gravity_missing_object_and_wrong_layer(app_factory):
    wrong_category = make_layer(
        id=14,
        slug="not-gravity",
        dataset_id=14,
        category="model_3d",
        service_type="3dtiles",
        style_key=None,
        artifact_key="gravity/14/manifest.json",
    )
    disabled = _gravity_layer(id=15, slug="disabled-gravity", dataset_id=15, enabled=False)
    ctx = _gravity_ctx(app_factory, layers=[_gravity_layer(), wrong_category, disabled])
    ctx.put_object("gravity/13/manifest.json", b"{}")
    with TestClient(ctx.app) as client:
        missing = client.get("/gravity/gravity-demo/frames/0001.f32")
        assert missing.status_code == 404
        assert client.get("/gravity/gravity-demo/frames/9999.png").status_code == 404
        assert client.get("/gravity/not-gravity/manifest.json").status_code == 404
        assert client.get("/gravity/disabled-gravity/manifest.json").status_code == 404
        assert client.get("/gravity/unknown/manifest.json").status_code == 404
        for path in (
            "/gravity/gravity-demo/frames/..%2fmanifest.json",
            "/gravity/gravity-demo/frames/%2e%2e%2fmanifest.json",
        ):
            traversal = client.get(path)
            assert traversal.status_code in {400, 404}, path


def test_gravity_bucket_is_configurable(app_factory, settings_factory):
    settings = settings_factory(s3_gravity_bucket="custom-gravity")
    ctx = _gravity_ctx(app_factory, settings=settings)
    ctx.put_object("gravity/13/manifest.json", b'{"custom":true}')
    with TestClient(ctx.app) as client:
        response = client.get("/gravity/gravity-demo/manifest.json")
    assert response.status_code == 200
    assert response.content == b'{"custom":true}'
    assert ("custom-gravity", "gravity/13/manifest.json") in ctx.storage.open_calls
