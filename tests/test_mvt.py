"""MVT 矢量瓦片端点测试：ST_AsMVT 输出、gzip、ETag/304、缓存与参数边界。"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from conftest import make_layer
from gis_map_server.api.common import IMMUTABLE_CACHE_CONTROL, SHORT_CACHE_CONTROL


def _mvt_layer(**overrides: Any):
    defaults: dict[str, Any] = {
        "id": 21,
        "slug": "roads",
        "name": "道路网",
        "dataset_id": 42,
        "style_key": None,
        "style_version": 3,
        "category": "vector",
        "service_type": "mvt",
        "service_version": "1.0",
        "artifact_key": None,
        "table_name": "gis_data.layer_42",
        "srid": 4326,
    }
    defaults.update(overrides)
    return make_layer(**defaults)


def test_mvt_tile_returns_postgis_bytes_with_cache_etag_and_head(app_factory):
    ctx = app_factory(layers=[_mvt_layer()])
    raw = b"\x1a\x0b\x0amock-mvt\x18\x01"
    ctx.repo.mvt_result = raw
    origin = "http://127.0.0.1:5173"
    with TestClient(ctx.app) as client:
        response = client.get(
            "/mvt/roads/3/2/1.pbf?v=3",
            headers={"Origin": origin, "Accept-Encoding": "identity"},
        )
        assert response.status_code == 200
        assert response.content == raw
        assert response.headers["content-type"] == "application/vnd.mapbox-vector-tile"
        assert response.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert response.headers["etag"]
        assert "Accept-Encoding" in response.headers["vary"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["access-control-allow-origin"] == "*"
        assert "etag" in response.headers["access-control-expose-headers"].lower()
        assert ctx.repo.calls[-1] == ("query_mvt_tile", "roads", 3, 2, 1)

        unversioned = client.get("/mvt/roads/3/2/1.pbf")
        assert unversioned.status_code == 200
        assert unversioned.headers["cache-control"] == SHORT_CACHE_CONTROL

        stale = client.get("/mvt/roads/3/2/1.pbf?v=2")
        assert stale.status_code == 200
        assert stale.headers["cache-control"] == SHORT_CACHE_CONTROL

        conditional = client.get(
            "/mvt/roads/3/2/1.pbf?v=3",
            headers={
                "Accept-Encoding": "identity",
                "If-None-Match": response.headers["etag"],
            },
        )
        assert conditional.status_code == 304
        assert conditional.content == b""
        assert conditional.headers["etag"] == response.headers["etag"]
        assert conditional.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL

        head = client.head("/mvt/roads/3/2/1.pbf?v=3", headers={"Accept-Encoding": "identity"})
        assert head.status_code == 200
        assert head.content == b""
        assert head.headers["content-type"] == "application/vnd.mapbox-vector-tile"
        assert head.headers["etag"] == response.headers["etag"]


def test_mvt_tile_gzip_negotiation_and_etag(app_factory):
    ctx = app_factory(layers=[_mvt_layer()])
    raw = b"mock-mvt-payload-" * 20
    ctx.repo.mvt_result = raw
    with TestClient(ctx.app) as client:
        identity = client.get("/mvt/roads/3/2/1.pbf?v=3", headers={"Accept-Encoding": "identity"})
        compressed = client.get("/mvt/roads/3/2/1.pbf?v=3", headers={"Accept-Encoding": "gzip"})
        disabled = client.get("/mvt/roads/3/2/1.pbf?v=3", headers={"Accept-Encoding": "gzip;q=0"})
        assert compressed.status_code == 200
        assert compressed.headers["content-encoding"] == "gzip"
        assert compressed.headers["content-type"] == "application/vnd.mapbox-vector-tile"
        assert "Accept-Encoding" in compressed.headers["vary"]
        # httpx/TestClient 会自动解压 gzip 响应体；Content-Encoding 头保留且长度与解压后不同。
        assert compressed.content == raw
        assert int(compressed.headers["content-length"]) > 0
        assert compressed.headers["etag"] != identity.headers["etag"]
        assert "content-encoding" not in disabled.headers
        assert disabled.content == raw

        not_modified = client.get(
            "/mvt/roads/3/2/1.pbf?v=3",
            headers={
                "Accept-Encoding": "gzip",
                "If-None-Match": compressed.headers["etag"],
            },
        )
        assert not_modified.status_code == 304
        assert not_modified.content == b""
        assert not_modified.headers["etag"] == compressed.headers["etag"]


def test_mvt_empty_tile_returns_204_and_304(app_factory):
    ctx = app_factory(layers=[_mvt_layer()])
    ctx.repo.mvt_result = b""
    with TestClient(ctx.app) as client:
        response = client.get("/mvt/roads/0/0/0.pbf?v=3")
        assert response.status_code == 204
        assert response.content == b""
        assert response.headers["content-type"] == "application/vnd.mapbox-vector-tile"
        assert response.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert response.headers["etag"]
        assert "Accept-Encoding" in response.headers["vary"]
        conditional = client.get(
            "/mvt/roads/0/0/0.pbf?v=3",
            headers={"If-None-Match": response.headers["etag"]},
        )
        assert conditional.status_code == 304
        assert conditional.content == b""


def test_mvt_validation_and_layer_selection(app_factory):
    wrong_service = make_layer(
        id=22,
        slug="vector-wms",
        dataset_id=43,
        category="vector",
        service_type="wms_wmts",
        style_key="styles/layer_22_v1.xml",
        table_name="gis_data.layer_43",
    )
    disabled = _mvt_layer(id=23, slug="disabled-mvt", dataset_id=44, enabled=False)
    ctx = app_factory(layers=[_mvt_layer(), wrong_service, disabled])
    ctx.repo.mvt_result = b"ok"
    with TestClient(ctx.app) as client:
        assert client.get("/mvt/unknown/0/0/0.pbf").status_code == 404
        assert client.get("/mvt/vector-wms/0/0/0.pbf").status_code == 404
        assert client.get("/mvt/disabled-mvt/0/0/0.pbf").status_code == 404
        invalid_paths = [
            "/mvt/roads/-1/0/0.pbf",
            "/mvt/roads/0/-1/0.pbf",
            "/mvt/roads/0/0/-1.pbf",
            "/mvt/roads/0/1/0.pbf",
            "/mvt/roads/0/0/1.pbf",
            "/mvt/roads/21/0/0.pbf",
            "/mvt/roads/abc/0/0.pbf",
            "/mvt/roads/0/abc/0.pbf",
            "/mvt/roads/0/0/abc.pbf",
        ]
        for path in invalid_paths:
            response = client.get(path)
            assert response.status_code == 400, path
            assert response.json()["error"]["code"] == "INVALID_PARAMETER"
        assert client.get("/mvt/roads/0/0/0.pbf?v=-1").status_code == 400
        assert client.get("/mvt/roads/0/0/0.pbf?v=01").status_code == 400
        assert client.get("/mvt/roads/0/0/0").status_code == 404
