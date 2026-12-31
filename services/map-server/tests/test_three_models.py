"""Three.js 单体模型分发测试：/models 的 MIME、Range、缓存、ETag 与防穿越。"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from conftest import FakeCatalog, make_layer
from gis_map_server.api.common import IMMUTABLE_CACHE_CONTROL, SHORT_CACHE_CONTROL


def _model_layer(**overrides: Any):
    defaults: dict[str, Any] = {
        "id": 9,
        "slug": "drone",
        "name": "无人机单体模型",
        "dataset_id": 11,
        "style_key": None,
        "style_version": 4,
        "category": "model_3d",
        "service_type": "three_model",
        "service_version": "1.0",
        "artifact_key": "three/11/model.glb",
        "table_name": None,
        "srid": 4978,
        "bbox": None,
        "center_lng": 116.4,
        "center_lat": 39.9,
        "center_alt": 0.0,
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


def test_three_model_mime_headers_cache_and_head(app_factory):
    ctx = _models_ctx(app_factory)
    main_payload = b"glTF\x02\x00\x00\x00-three-model"
    ctx.put_object("three/11/model.glb", main_payload, etag='"three-glb"')
    resources = {
        "three/11/model.gltf": (b'{"asset":{"version":"2.0"}}', "model/gltf+json"),
        "three/11/scene.obj": (b"v 0 0 0\n", "model/obj"),
        "three/11/scene.mtl": (b"newmtl mat", "model/mtl"),
        "three/11/scene.fbx": (b"fbx-binary", "application/octet-stream"),
        "three/11/scene.stl": (b"solid model", "model/stl"),
        "three/11/scene.ply": (b"ply\nformat ascii 1.0\n", "model/ply"),
        "three/11/scene.bin": (b"buffer-bytes", "application/octet-stream"),
        "three/11/tex/albedo.png": (b"png-bytes", "image/png"),
        "three/11/tex/albedo.jpg": (b"jpeg-bytes", "image/jpeg"),
        "three/11/tex/albedo.jpeg": (b"jpeg2-bytes", "image/jpeg"),
        "three/11/tex/albedo.webp": (b"webp-bytes", "image/webp"),
    }
    for key, (data, _mime) in resources.items():
        ctx.put_object(key, data)
    with TestClient(ctx.app) as client:
        response = client.get("/models/three/11/model.glb?v=4")
        assert response.status_code == 200
        assert response.content == main_payload
        assert response.headers["content-type"] == "model/gltf-binary"
        assert response.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert response.headers["etag"] == '"three-glb"'
        assert response.headers["accept-ranges"] == "bytes"
        assert response.headers["content-length"] == str(len(main_payload))
        assert response.headers["x-content-type-options"] == "nosniff"

        unversioned = client.get("/models/three/11/model.glb")
        assert unversioned.status_code == 200
        assert unversioned.headers["cache-control"] == SHORT_CACHE_CONTROL

        head = client.head("/models/three/11/model.glb?v=4")
        assert head.status_code == 200
        assert head.content == b""
        assert head.headers["content-type"] == "model/gltf-binary"
        assert head.headers["etag"] == '"three-glb"'
        assert head.headers["content-length"] == str(len(main_payload))
        assert head.headers["accept-ranges"] == "bytes"

        for key, (data, expected_mime) in resources.items():
            resource = client.get(f"/models/{key}?v=4")
            assert resource.status_code == 200, key
            assert resource.content == data, key
            assert resource.headers["content-type"] == expected_mime, key
            assert resource.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL, key
            assert resource.headers["etag"] == '"fake-etag"', key
    assert {bucket for bucket, _key in ctx.storage.open_calls} == {"gis-models"}


def test_three_model_range_requests(app_factory):
    ctx = _models_ctx(app_factory)
    payload = b"0123456789"
    ctx.put_object("three/11/model.glb", payload, etag='"range-etag"')
    origin = "http://127.0.0.1:5173"
    with TestClient(ctx.app) as client:
        first = client.get(
            "/models/three/11/model.glb",
            headers={"Range": "bytes=0-3", "Origin": origin},
        )
        assert first.status_code == 206
        assert first.content == b"0123"
        assert first.headers["content-range"] == "bytes 0-3/10"
        assert first.headers["content-length"] == "4"
        assert first.headers["accept-ranges"] == "bytes"
        assert first.headers["etag"] == '"range-etag"'
        assert first.headers["content-type"] == "model/gltf-binary"
        assert first.headers["access-control-allow-origin"] == "*"
        assert "content-range" in first.headers["access-control-expose-headers"].lower()

        open_ended = client.get("/models/three/11/model.glb", headers={"Range": "bytes=5-"})
        assert open_ended.status_code == 206
        assert open_ended.content == b"56789"
        assert open_ended.headers["content-range"] == "bytes 5-9/10"

        suffix = client.get("/models/three/11/model.glb", headers={"Range": "bytes=-3"})
        assert suffix.status_code == 206
        assert suffix.content == b"789"
        assert suffix.headers["content-range"] == "bytes 7-9/10"

        clamped = client.get("/models/three/11/model.glb", headers={"Range": "bytes=8-99"})
        assert clamped.status_code == 206
        assert clamped.content == b"89"
        assert clamped.headers["content-range"] == "bytes 8-9/10"

        for bad_range in ("bytes=10-", "bytes=5-4", "bytes=abc", "bytes=0-1,4-5", "items=0-1"):
            bad = client.get("/models/three/11/model.glb", headers={"Range": bad_range})
            assert bad.status_code == 416, bad_range
            assert bad.content == b""
            assert bad.headers["content-range"] == "bytes */10"
            assert bad.headers["accept-ranges"] == "bytes"

        head_range = client.head("/models/three/11/model.glb", headers={"Range": "bytes=2-4"})
        assert head_range.status_code == 206
        assert head_range.content == b""
        assert head_range.headers["content-range"] == "bytes 2-4/10"
        assert head_range.headers["content-length"] == "3"


def test_three_model_artifact_boundary_and_wrong_service_type(app_factory):
    other = _model_layer(
        id=10,
        slug="building",
        dataset_id=12,
        artifact_key="three/12/model.glb",
    )
    wrong = make_layer(
        id=11,
        slug="city",
        dataset_id=13,
        category="model_3d",
        service_type="3dtiles",
        style_key=None,
        artifact_key="three/13/model.glb",
    )
    ctx = _models_ctx(app_factory, layers=[_model_layer(), other, wrong])
    ctx.put_object("three/11/model.glb", b"model-11")
    ctx.put_object("three/11/tex.png", b"tex-11")
    ctx.put_object("three/12/model.glb", b"model-12")
    ctx.put_object("three/120/model.glb", b"model-120")
    ctx.put_object("three/13/model.glb", b"wrong-service")
    with TestClient(ctx.app) as client:
        assert client.get("/models/three/11/model.glb").status_code == 200
        assert client.get("/models/three/11/tex.png").status_code == 200
        # 前缀边界：three/11/ 不能命中 three/110/...，也不能命中其他模型目录。
        assert client.get("/models/three/110/model.glb").status_code == 404
        assert client.get("/models/three/12/model.glb").status_code == 200
        assert client.get("/models/three/120/model.glb").status_code == 404
        assert client.get("/models/three/13/model.glb").status_code == 404
        assert client.get("/models/not-found/model.glb").status_code == 404
        assert client.get("/models/three/11/%2e%2e/12/model.glb").status_code == 400
        assert client.get("/models/three/11/..%2f12/model.glb").status_code == 400


def test_three_model_falls_back_to_slug_model_glb_when_artifact_missing(app_factory):
    layer = _model_layer(artifact_key=None)
    ctx = _models_ctx(app_factory, layers=[layer])
    ctx.put_object("drone/model.glb", b"fallback-model")
    with TestClient(ctx.app) as client:
        response = client.get("/models/drone/model.glb")
    assert response.status_code == 200
    assert response.content == b"fallback-model"


class StaleThreeCatalog(FakeCatalog):
    def __init__(self, cached: list[Any], fresh: list[Any]) -> None:
        super().__init__(cached)
        self.fresh = {layer.slug: layer for layer in fresh}

    async def get_layer(self, slug: str, *, version_hint: int | None = None):
        self.get_calls.append((slug, version_hint))
        layer = self.layers.get(slug) if version_hint is None else self.fresh.get(slug)
        return layer if layer is not None and layer.is_publishable else None


def test_three_model_version_hint_refreshes_stale_metadata(app_factory):
    cached = _model_layer(style_version=1, artifact_key="three/11/model.glb")
    fresh = _model_layer(style_version=2, artifact_key="three/11/model.glb")
    catalog = StaleThreeCatalog([cached], [fresh])
    ctx = _models_ctx(app_factory, catalog=catalog)
    ctx.put_object("three/11/model.glb", b"latest-model")
    with TestClient(ctx.app) as client:
        response = client.get("/models/three/11/model.glb?v=2")
    assert response.status_code == 200
    assert response.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL


def test_v7_model_3d_category_dispatches_3dtiles_and_three_model_by_service_type(app_factory):
    """V7 收敛后 category=model_3d 可发布为 3dtiles 或 three_model，按 service_type 分发。

    两类产物分别位于各自数据集的 ``artifact_key`` 下（同为 ``category='model_3d'``）。
    """

    tiles_layer = make_layer(
        id=20,
        slug="city-tiles",
        dataset_id=20,
        category="model_3d",
        service_type="3dtiles",
        service_version="1.1",
        style_version=4,
        style_key=None,
        artifact_key="models/20/tileset.json",
    )
    mesh_layer = _model_layer(
        id=21,
        slug="city-mesh",
        dataset_id=21,
        category="model_3d",
        service_type="three_model",
        artifact_key="three/21/model.glb",
    )
    ctx = _models_ctx(app_factory, layers=[tiles_layer, mesh_layer])
    ctx.put_object("models/20/tileset.json", b'{"asset":{"version":"1.1"}}')
    ctx.put_object("models/20/0/0/0.b3dm", b"b3dm-payload")
    ctx.put_object("three/21/model.glb", b"glb-payload")

    with TestClient(ctx.app) as client:
        tileset = client.get("/3dtiles/models/20/tileset.json?v=4")
        assert tileset.status_code == 200
        assert tileset.headers["content-type"] == "application/json; charset=utf-8"
        assert tileset.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert client.get("/3dtiles/models/20/0/0/0.b3dm").content == b"b3dm-payload"

        model = client.get("/models/three/21/model.glb?v=4")
        assert model.status_code == 200
        assert model.content == b"glb-payload"
        assert model.headers["content-type"] == "model/gltf-binary"
        assert model.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL

        # 两条路由均只按 service_type 选层，不按资产类别互串。
        assert client.get("/3dtiles/three/21/model.glb").status_code == 404
        assert client.get("/models/models/20/tileset.json").status_code == 404
