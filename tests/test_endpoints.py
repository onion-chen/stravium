"""基于 Fake 引擎、目录、仓储与存储的 Tiles / WMS 1.3.0 / WFS 2.0 路由测试。"""

from __future__ import annotations

from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from lxml import etree
from PIL import Image

from conftest import make_layer, make_png
from gis_map_server.errors import DatabaseUnavailableError, MapRenderError
from gis_map_server.models import FeatureRecord
from gis_map_server.render.projection import mercator_to_lonlat
from gis_map_server.storage.s3_client import StorageUnavailableError

WMS_NS = "http://www.opengis.net/wms"
OGC_NS = "http://www.opengis.net/ogc"
OWS_NS = "http://www.opengis.net/ows/1.1"
WFS_NS = "http://www.opengis.net/wfs/2.0"
WFS110_NS = "http://www.opengis.net/wfs"
OWS100_NS = "http://www.opengis.net/ows"
XLINK_NS = "http://www.w3.org/1999/xlink"


def _points_for(layers) -> list[FeatureRecord]:
    return [
        FeatureRecord(
            geometry={"type": "Point", "coordinates": [float(index), 1.0]},
            properties={"name": f"要素{index}", "rank": index},
            feature_id=f"{layers[0].slug}.{index}",
        )
        for index in range(1, 4)
    ]


def _wms_exception(response) -> etree._Element:
    root = etree.fromstring(response.content)
    assert root.tag == f"{{{OGC_NS}}}ServiceExceptionReport"
    assert root.get("version") == "1.3.0"
    exception = root.find(f"{{{OGC_NS}}}ServiceException")
    assert exception is not None
    return exception


def _wfs_exception(response) -> etree._Element:
    root = etree.fromstring(response.content)
    assert root.tag == f"{{{OWS_NS}}}ExceptionReport"
    exception = root.find(f"{{{OWS_NS}}}Exception")
    assert exception is not None
    return exception


# ---------------------------------------------------------------------------
# 探针与指标
# ---------------------------------------------------------------------------


def test_healthz_readyz_and_metrics_endpoint(app_factory):
    layer = make_layer()
    ctx = app_factory(layers=[layer])
    with TestClient(ctx.app) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.headers["x-trace-id"]

        ready = client.get("/readyz")
        assert ready.status_code == 200
        assert ready.json() == {
            "status": "ready",
            "checks": {"database": "ok", "styles_storage": "ok", "renderer": "ok"},
        }
        assert ctx.repo.calls[0][0] == "ping"
        assert ctx.storage.head_calls == 1
        assert ctx.engine.probe_calls == 1

        tile = client.get("/tiles/parks/1/1/0.png")
        assert tile.status_code == 200
        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        assert metrics.headers["content-type"].startswith("text/plain")
        text = metrics.text
        for name in (
            "gis_tile_requests_total",
            "gis_map_cache_entries",
            "gis_map_cache_hits_total",
            "gis_map_cache_misses_total",
            "gis_http_requests_total",
        ):
            assert name in text
        assert (
            ctx.metrics.registry.get_sample_value(
                "gis_tile_requests_total",
                {"endpoint": "tiles", "cache_status": "bypass", "http_status": "200"},
            )
            == 1.0
        )
        assert (
            ctx.metrics.registry.get_sample_value(
                "gis_http_requests_total", {"method": "GET", "http_status": "200"}
            )
            == 4.0
        )


@pytest.mark.parametrize("component", ["repo", "storage", "engine"])
def test_readyz_reports_unavailable_dependency_without_leaking_details(app_factory, component):
    ctx = app_factory(layers=[make_layer()])
    if component == "repo":
        ctx.repo.ping_error = DatabaseUnavailableError("internal-host:5432 secret")
    elif component == "storage":
        ctx.storage.head_error = StorageUnavailableError("internal-s3 secret")
    else:
        ctx.engine.probe_error = MapRenderError("internal-mapnik secret")
    with TestClient(ctx.app) as client:
        ready = client.get("/readyz")
        assert ready.status_code == 503
        body = ready.json()
        assert body["status"] == "not_ready"
        key = {"repo": "database", "storage": "styles_storage", "engine": "renderer"}[component]
        assert body["checks"][key] == "unavailable"
        assert "secret" not in ready.text
        assert "internal-" not in ready.text
        assert client.get("/healthz").status_code == 200
        assert ready.headers["x-trace-id"]


# ---------------------------------------------------------------------------
# Tiles
# ---------------------------------------------------------------------------


def test_tile_unversioned_png_headers_and_conditional_request(app_factory):
    layer = make_layer()
    ctx = app_factory(layers=[layer])
    ctx.engine.colors["parks"] = (10, 20, 30, 255)
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/parks/1/1/0.png")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        assert response.headers["cache-control"] == "public, max-age=60"
        etag = response.headers["etag"]
        assert etag.startswith('"') and etag.endswith('"')
        assert len(etag) == 34
        with Image.open(BytesIO(response.content)) as image:
            assert image.format == "PNG"
            assert image.size == (256, 256)
            assert image.convert("RGBA").getpixel((0, 0)) == (10, 20, 30, 255)
        call = ctx.engine.tile_calls[0]
        assert (call.layer.id, call.z, call.x, call.y, call.scale) == (1, 1, 1, 0, 1)
        assert ctx.catalog.get_calls == [("parks", None)]

        not_modified = client.get("/tiles/parks/1/1/0.png", headers={"If-None-Match": f"W/{etag}"})
        assert not_modified.status_code == 304
        assert not_modified.content == b""
        assert not_modified.headers["etag"] == etag
        assert not_modified.headers["cache-control"] == "public, max-age=60"
        # 无二级缓存时需要重新渲染当前表示才能计算并比较 ETag；条件响应本身不含正文。
        assert len(ctx.engine.tile_calls) == 2
        assert (
            ctx.metrics.registry.get_sample_value(
                "gis_tile_requests_total",
                {"endpoint": "tiles", "cache_status": "bypass", "http_status": "304"},
            )
            == 1.0
        )


def test_tile_versioned_is_immutable_and_stale_version_is_404(app_factory):
    layer = make_layer(style_version=4)
    ctx = app_factory(layers=[layer])
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/parks/0/0/0.png?v=4")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert response.headers["etag"]
        assert ctx.catalog.get_calls == [("parks", 4)]

        stale = client.get("/tiles/parks/0/0/0.png?v=3")
        assert stale.status_code == 404
        assert stale.json()["error"]["code"] == "STYLE_VERSION_UNAVAILABLE"
        assert stale.headers["cache-control"] == "no-store"
        assert stale.headers["x-trace-id"]
        assert ctx.catalog.get_calls[-1] == ("parks", 3)

        malformed = client.get("/tiles/parks/0/0/0.png?v=04")
        assert malformed.status_code == 400
        assert malformed.json()["error"]["code"] == "INVALID_PARAMETER"
        assert len(ctx.engine.tile_calls) == 1


def test_tile_at_2x_is_512_png_and_bypasses_secondary_cache(app_factory, settings_factory):
    settings = settings_factory(tile_cache_backend="s3")
    ctx = app_factory(settings=settings, layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/parks/2/1/0@2x.png")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=60"
        with Image.open(BytesIO(response.content)) as image:
            assert image.size == (512, 512)
        call = ctx.engine.tile_calls[0]
        assert (call.z, call.x, call.y, call.scale) == (2, 1, 0, 2)
        assert ctx.storage.tile_gets == []
        assert ctx.storage.tile_puts == []
        assert (
            ctx.metrics.registry.get_sample_value(
                "gis_tile_requests_total",
                {"endpoint": "tiles", "cache_status": "bypass", "http_status": "200"},
            )
            == 1.0
        )


@pytest.mark.parametrize(
    ("path", "expected_status", "expected_code"),
    [
        ("/tiles/parks/21/0/0.png", 400, "INVALID_PARAMETER"),
        ("/tiles/parks/-1/0/0.png", 400, "INVALID_PARAMETER"),
        ("/tiles/parks/abc/0/0.png", 400, "INVALID_PARAMETER"),
        ("/tiles/parks/1/-1/0.png", 400, "INVALID_PARAMETER"),
        ("/tiles/parks/1/0/0@3x.png", 400, "INVALID_PARAMETER"),
        ("/tiles/parks/1/0/0@2x@2x.png", 400, "INVALID_PARAMETER"),
        ("/tiles/missing/1/0/0.png", 404, "LAYER_NOT_FOUND"),
    ],
)
def test_tile_coordinate_zoom_and_layer_limits(app_factory, path, expected_status, expected_code):
    layer = make_layer(min_zoom=2, max_zoom=5)
    ctx = app_factory(layers=[layer])
    with TestClient(ctx.app) as client:
        response = client.get(path)
        assert response.status_code == expected_status
        assert response.json()["error"]["code"] == expected_code
        assert response.headers["cache-control"] == "no-store"
        assert len(ctx.engine.tile_calls) == 0
    assert (
        ctx.metrics.registry.get_sample_value(
            "gis_tile_requests_total",
            {
                "endpoint": "tiles",
                "cache_status": "none",
                "http_status": str(expected_status),
            },
        )
        == 1.0
    )


def test_tile_outside_layer_data_range_returns_transparent_png(app_factory):
    layer = make_layer(min_zoom=2, max_zoom=5)
    ctx = app_factory(layers=[layer])
    paths = [
        "/tiles/parks/1/0/0.png",
        "/tiles/parks/6/0/0.png",
        "/tiles/parks/3/8/0.png",
        "/tiles/parks/3/0/8.png",
        "/tiles/parks/1/0/0@2x.png",
    ]
    with TestClient(ctx.app) as client:
        responses = [client.get(path) for path in paths]
        versioned = client.get("/tiles/parks/1/0/0.png?v=1")
    for path, response in zip(paths, responses, strict=True):
        assert response.status_code == 200, (path, response.text)
        assert response.headers["content-type"] == "image/png"
        assert response.headers["cache-control"] == "public, max-age=60"
        expected_size = 512 if path.endswith("@2x.png") else 256
        with Image.open(BytesIO(response.content)) as image:
            assert image.format == "PNG"
            assert image.size == (expected_size, expected_size)
            assert image.convert("RGBA").getextrema()[3] == (0, 0)
    assert versioned.status_code == 200
    assert versioned.headers["cache-control"] == "public, max-age=31536000, immutable"
    # 越界空瓦片不触发真实 Mapnik 渲染，仍返回合法透明 PNG。
    assert ctx.engine.tile_calls == []


def test_tile_disabled_or_not_ready_layer_is_hidden(app_factory):
    disabled = make_layer(slug="disabled", enabled=False)
    pending = make_layer(slug="pending", status="building")
    ctx = app_factory(layers=[disabled, pending])
    with TestClient(ctx.app) as client:
        for slug in ("disabled", "pending"):
            response = client.get(f"/tiles/{slug}/1/0/0.png")
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "LAYER_NOT_FOUND"
        assert ctx.engine.tile_calls == []


def test_tile_s3_cache_hit_returns_saved_png_without_rendering(app_factory, settings_factory):
    settings = settings_factory(tile_cache_backend="s3")
    ctx = app_factory(settings=settings, layers=[make_layer()])
    cached_png = make_png(color=(0, 255, 0, 255))
    ctx.storage.tiles["1/1/2/1/0.png"] = cached_png
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/parks/2/1/0.png")
        assert response.status_code == 200
        assert response.content == cached_png
        assert ctx.engine.tile_calls == []
        assert ctx.storage.tile_gets == [(1, 1, 2, 1, 0)]
        assert ctx.storage.tile_puts == []
        assert (
            ctx.metrics.registry.get_sample_value(
                "gis_tile_requests_total",
                {"endpoint": "tiles", "cache_status": "s3_hit", "http_status": "200"},
            )
            == 1.0
        )


def test_tile_s3_cache_miss_renders_writes_exact_key_and_then_hits(app_factory, settings_factory):
    settings = settings_factory(tile_cache_backend="s3")
    ctx = app_factory(settings=settings, layers=[make_layer(id=7, style_version=3)])
    with TestClient(ctx.app) as client:
        first = client.get("/tiles/parks/2/1/0.png")
        assert first.status_code == 200
        assert len(ctx.engine.tile_calls) == 1
        assert len(ctx.storage.tile_puts) == 1
        put = ctx.storage.tile_puts[0]
        assert put[:5] == (7, 3, 2, 1, 0)
        assert put[5] == first.content
        assert list(ctx.storage.tiles) == ["7/3/2/1/0.png"]
        assert ctx.storage.tiles["7/3/2/1/0.png"] == first.content
        assert (
            ctx.metrics.registry.get_sample_value(
                "gis_tile_requests_total",
                {"endpoint": "tiles", "cache_status": "s3_miss", "http_status": "200"},
            )
            == 1.0
        )

        second = client.get("/tiles/parks/2/1/0.png")
        assert second.status_code == 200
        assert second.content == first.content
        assert second.headers["etag"] == first.headers["etag"]
        assert len(ctx.engine.tile_calls) == 1
        assert len(ctx.storage.tile_puts) == 1
        assert (
            ctx.metrics.registry.get_sample_value(
                "gis_tile_requests_total",
                {"endpoint": "tiles", "cache_status": "s3_hit", "http_status": "200"},
            )
            == 1.0
        )


def test_tile_invalid_s3_object_is_rerendered_and_replaced(app_factory, settings_factory):
    settings = settings_factory(tile_cache_backend="s3")
    ctx = app_factory(settings=settings, layers=[make_layer()])
    ctx.storage.tiles["1/1/2/1/0.png"] = b"not a png"
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/parks/2/1/0.png")
        assert response.status_code == 200
        assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(ctx.engine.tile_calls) == 1
        assert len(ctx.storage.tile_puts) == 1
        assert ctx.storage.tiles["1/1/2/1/0.png"] == response.content


@pytest.mark.parametrize("failure", ["read", "write"])
def test_tile_s3_cache_failures_fail_open(app_factory, settings_factory, failure):
    settings = settings_factory(tile_cache_backend="s3")
    ctx = app_factory(settings=settings, layers=[make_layer()])
    error = StorageUnavailableError("S3 cache temporarily unavailable")
    if failure == "read":
        ctx.storage.get_error = error
    else:
        ctx.storage.put_error = error
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/parks/1/1/0.png")
        assert response.status_code == 200
        assert response.content.startswith(b"\x89PNG")
        assert len(ctx.engine.tile_calls) == 1
        assert (
            ctx.metrics.registry.get_sample_value(
                "gis_tile_requests_total",
                {"endpoint": "tiles", "cache_status": "s3_miss", "http_status": "200"},
            )
            == 1.0
        )


# ---------------------------------------------------------------------------
# WMS 1.3.0
# ---------------------------------------------------------------------------


def test_wms_capabilities_lists_only_published_layers_with_crs_and_axis_order(app_factory):
    vector = make_layer()
    raster = make_layer(
        id=2,
        slug="landcover",
        name="土地覆盖",
        dataset_id=20,
        category="imagery",
        artifact_key="landcover.tif",
        style_key="styles/layer_2_v1.xml",
    )
    disabled = make_layer(id=3, slug="hidden", enabled=False)
    pending = make_layer(id=4, slug="pending", status="processing")
    ctx = app_factory(layers=[vector, raster, disabled, pending])
    with TestClient(ctx.app) as client:
        response = client.get("/ogc/wms?service=WMS&ReQuEsT=getcapabilities&version=1.3.0")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.ogc.wms_xml")
    assert response.headers["cache-control"] == "no-store"
    root = etree.fromstring(response.content)
    assert root.tag == f"{{{WMS_NS}}}WMS_Capabilities"
    assert root.get("version") == "1.3.0"
    ns = {"wms": WMS_NS, "xlink": XLINK_NS}
    assert root.findtext("wms:Service/wms:Name", namespaces=ns) == "WMS"
    assert root.findtext("wms:Service/wms:MaxWidth", namespaces=ns) == "2048"
    assert root.findtext("wms:Service/wms:MaxHeight", namespaces=ns) == "2048"
    assert root.findtext("wms:Service/wms:LayerLimit", namespaces=ns) == "16"
    request = root.find("wms:Capability/wms:Request", ns)
    assert request is not None
    assert request.find("wms:GetMap/wms:Format", ns).text == "image/png"
    assert request.find("wms:GetFeatureInfo/wms:Format", ns).text == "application/json"
    href = request.find("wms:GetMap/wms:DCP/wms:HTTP/wms:Get", ns).get(f"{{{XLINK_NS}}}href")
    assert href.endswith("/ogc/wms")
    root_layer = root.find("wms:Capability/wms:Layer", ns)
    assert root_layer is not None
    assert [crs.text for crs in root_layer.findall("wms:CRS", ns)] == [
        "EPSG:4326",
        "EPSG:3857",
    ]
    root_bbox = root_layer.find("wms:BoundingBox[@CRS='EPSG:4326']", ns)
    # WMS 1.3.0：EPSG:4326 的 BoundingBox 属性按 CRS 轴序（纬度在前）编码。
    assert root_bbox.get("minx") == "-90.00000000"
    assert root_bbox.get("miny") == "-180.00000000"
    assert root_bbox.get("maxx") == "90.00000000"
    assert root_bbox.get("maxy") == "180.00000000"
    children = root_layer.findall("wms:Layer", ns)
    assert [child.findtext("wms:Name", namespaces=ns) for child in children] == [
        "parks",
        "landcover",
    ]
    assert [child.get("queryable") for child in children] == ["1", "0"]
    assert children[0].findtext("wms:Title", namespaces=ns) == "测试公园"
    layer_bbox = children[0].find("wms:BoundingBox[@CRS='EPSG:4326']", ns)
    assert layer_bbox.get("minx") == "39.00000000"
    assert layer_bbox.get("miny") == "116.00000000"
    assert layer_bbox.get("maxx") == "40.00000000"
    assert layer_bbox.get("maxy") == "117.00000000"
    ex = children[0].find("wms:EX_GeographicBoundingBox", ns)
    assert ex.findtext("wms:westBoundLongitude", namespaces=ns) == "116.00000000"
    assert ex.findtext("wms:southBoundLatitude", namespaces=ns) == "39.00000000"
    assert children[0].find("wms:Style/wms:Name", ns).text == "default"


def test_wms_getmap_epsg4326_axis_order_transparent_and_png(app_factory):
    ctx = app_factory(layers=[make_layer()])
    ctx.engine.colors["parks"] = (220, 30, 30, 140)
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms",
            params={
                "SeRvIcE": "wms",
                "REQUEST": "GetMap",
                "VERSION": "1.3.0",
                "LAYERS": "parks",
                "STYLES": "",
                "CRS": "epsg:4326",
                "BBOX": "20,10,40,30",
                "WIDTH": "128",
                "HEIGHT": "64",
                "FORMAT": "image/png",
                "TRANSPARENT": "TRUE",
            },
        )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "no-store"
    call = ctx.engine.wms_calls[0]
    # WMS 1.3.0 的 EPSG:4326 BBOX 为 (lat_min, lon_min, lat_max, lon_max)。
    assert call.bbox.as_tuple() == (10.0, 20.0, 30.0, 40.0)
    assert call.crs == "EPSG:4326"
    assert (call.width, call.height) == (128, 64)
    assert call.transparent is True
    with Image.open(BytesIO(response.content)) as image:
        assert image.size == (128, 64)
        rgba = image.convert("RGBA")
        assert rgba.getpixel((5, 5))[3] == 140


def test_wms_getmap_epsg3857_passthrough_and_opaque_background(app_factory):
    ctx = app_factory(layers=[make_layer()])
    ctx.engine.colors["parks"] = (10, 100, 200, 90)
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?REQUEST=GetMap&LAYERS=parks&CRS=EPSG:3857"
            "&BBOX=-1000,-2000,3000,4000&WIDTH=64&HEIGHT=64&FORMAT=image/png"
        )
    assert response.status_code == 200, response.text
    call = ctx.engine.wms_calls[0]
    assert call.bbox.as_tuple() == (-1000.0, -2000.0, 3000.0, 4000.0)
    assert call.crs == "EPSG:3857"
    assert call.transparent is False
    with Image.open(BytesIO(response.content)) as image:
        assert image.size == (64, 64)
        assert image.convert("RGBA").getpixel((2, 2))[3] == 255


def test_wms_getmap_overlays_multiple_layers_in_layers_order(app_factory):
    bottom = make_layer(id=1, slug="bottom", name="底层", dataset_id=10)
    top = make_layer(id=2, slug="top", name="上层", dataset_id=11)
    ctx = app_factory(layers=[bottom, top])
    ctx.engine.colors["bottom"] = (255, 0, 0, 255)
    ctx.engine.colors["top"] = (0, 0, 255, 128)
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?REQUEST=GetMap&LAYERS=bottom,top&CRS=EPSG:4326"
            "&BBOX=0,0,10,10&WIDTH=32&HEIGHT=32&FORMAT=image/png&TRANSPARENT=true"
        )
    assert response.status_code == 200, response.text
    assert [call.layer.slug for call in ctx.engine.wms_calls] == ["bottom", "top"]
    with Image.open(BytesIO(response.content)) as image:
        red, green, blue, alpha = image.convert("RGBA").getpixel((10, 10))
    assert alpha == 255
    assert 120 <= red <= 135
    assert green == 0
    assert 125 <= blue <= 130


@pytest.mark.parametrize(
    "query",
    [
        "REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=2049&HEIGHT=64&FORMAT=image/png",
        "REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=64&HEIGHT=2049&FORMAT=image/png",
        "REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=15&HEIGHT=64&FORMAT=image/png",
        "REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=abc&HEIGHT=64&FORMAT=image/png",
        "REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=64&HEIGHT=64&FORMAT=image/jpeg",
        "REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:900913&WIDTH=64&HEIGHT=64&FORMAT=image/png",
        "REQUEST=GetMap&LAYERS=parks&BBOX=10,10,0,0&CRS=EPSG:4326&WIDTH=64&HEIGHT=64&FORMAT=image/png",
        "REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=64&HEIGHT=64&FORMAT=image/png&TRANSPARENT=MAYBE",
        "REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=64&HEIGHT=64&FORMAT=image/png&STYLES=dark",
        "REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&FORMAT=image/png",
    ],
)
def test_wms_getmap_invalid_or_oversize_parameters_return_wms_exception(app_factory, query):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response = client.get(f"/ogc/wms?{query}")
    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/vnd.ogc.se_xml")
    assert _wms_exception(response).get("code") in {
        "InvalidParameterValue",
        "InvalidFormat",
        "InvalidCRS",
    }
    assert ctx.engine.wms_calls == []
    assert ctx.catalog.get_calls == []


def test_wms_getmap_limits_layer_count_and_hides_unpublished_layer(app_factory, settings_factory):
    settings = settings_factory(max_wms_layers=2)
    ctx = app_factory(
        settings=settings, layers=[make_layer(), make_layer(id=2, slug="hidden", enabled=False)]
    )
    base = (
        "/ogc/wms?REQUEST=GetMap&CRS=EPSG:4326&BBOX=0,0,10,10&WIDTH=32&HEIGHT=32"
        "&FORMAT=image/png&LAYERS="
    )
    with TestClient(ctx.app) as client:
        too_many = client.get(base + "parks,other1,other2")
        assert too_many.status_code == 400
        assert "上限" in _wms_exception(too_many).text
        missing = client.get(base + "hidden")
        assert missing.status_code == 404
        assert _wms_exception(missing).get("code") == "LayerNotDefined"
    assert ctx.engine.wms_calls == []


def test_wms_getmap_engine_error_becomes_ogc_exception_report(app_factory):
    ctx = app_factory(layers=[make_layer()])
    ctx.engine.wms_error = MapRenderError("sensitive internal render details")
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?REQUEST=GetMap&LAYERS=parks&CRS=EPSG:4326"
            "&BBOX=0,0,10,10&WIDTH=32&HEIGHT=32&FORMAT=image/png"
        )
    assert response.status_code == 500
    exception = _wms_exception(response)
    assert exception.get("code") == "NoApplicableCode"
    assert "internal render" not in exception.text
    assert response.headers["x-trace-id"]


def test_wms_getfeatureinfo_pixel_to_lonlat_and_feature_count(app_factory):
    layers = [make_layer()]
    ctx = app_factory(layers=layers)
    ctx.repo.feature_info_result = _points_for(layers)
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&LAYERS=parks&QUERY_LAYERS=parks"
            "&BBOX=0,0,50,100&CRS=EPSG:4326&WIDTH=100&HEIGHT=50&I=10&J=5"
            "&INFO_FORMAT=application/json&FEATURE_COUNT=2"
        )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert body["type"] == "FeatureCollection"
    assert body["numberReturned"] == 2
    assert len(body["features"]) == 2
    assert body["features"][0]["layer"] == "parks"
    assert body["features"][0]["properties"]["name"] == "要素1"
    assert body["features"][0]["id"] == "parks.1"
    call = ctx.repo.calls[-1]
    assert call[0] == "query_feature_info"
    assert call[1] == "parks"
    assert call[2] == pytest.approx(10.5)
    assert call[3] == pytest.approx(44.5)
    assert call[4] == 2


def test_wms_getfeatureinfo_epsg3857_coordinate_conversion(app_factory):
    ctx = app_factory(layers=[make_layer()])
    half = 20037508.342789244
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&LAYERS=parks&QUERY_LAYERS=parks"
            f"&BBOX=0,0,{half},{half}&CRS=EPSG:3857&WIDTH=100&HEIGHT=100&I=50&J=50"
        )
    assert response.status_code == 200, response.text
    assert response.json()["features"] == []
    lon, lat = mercator_to_lonlat(0.505 * half, (1 - 0.505) * half)
    call = ctx.repo.calls[-1]
    assert call[2] == pytest.approx(lon)
    assert call[3] == pytest.approx(lat)
    assert call[4] == ctx.settings.gfi_default_feature_count


def test_wms_getfeatureinfo_multiple_query_layers_respect_total_count(app_factory):
    first = make_layer(id=1, slug="first", dataset_id=10)
    second = make_layer(id=2, slug="second", dataset_id=11)
    ctx = app_factory(layers=[first, second])
    ctx.repo.feature_info_by_layer = {
        "first": [
            FeatureRecord(geometry=None, properties={"name": "a"}, feature_id="first.1"),
            FeatureRecord(geometry=None, properties={"name": "b"}, feature_id="first.2"),
        ],
        "second": [
            FeatureRecord(geometry=None, properties={"name": "c"}, feature_id="second.1"),
        ],
    }
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&LAYERS=first,second&QUERY_LAYERS=first,second"
            "&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=32&HEIGHT=32&I=0&J=0&FEATURE_COUNT=3"
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [feature["properties"]["name"] for feature in body["features"]] == ["a", "b", "c"]
    assert [feature["layer"] for feature in body["features"]] == ["first", "first", "second"]
    assert [call[1:] for call in ctx.repo.calls] == [
        ("first", pytest.approx(5 / 32), pytest.approx(10 - 5 / 32), 3),
        ("second", pytest.approx(5 / 32), pytest.approx(10 - 5 / 32), 1),
    ]


@pytest.mark.parametrize(
    ("query", "expected_status", "expected_code"),
    [
        (
            "REQUEST=GetFeatureInfo&LAYERS=raster&QUERY_LAYERS=raster&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=32&HEIGHT=32&I=0&J=0",
            400,
            "LayerNotQueryable",
        ),
        (
            "REQUEST=GetFeatureInfo&LAYERS=missing&QUERY_LAYERS=missing&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=32&HEIGHT=32&I=0&J=0",
            404,
            "LayerNotDefined",
        ),
        (
            "REQUEST=GetFeatureInfo&LAYERS=parks&QUERY_LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=32&HEIGHT=32&I=0&J=0&FEATURE_COUNT=-1",
            400,
            "InvalidParameterValue",
        ),
        (
            "REQUEST=GetFeatureInfo&LAYERS=parks&QUERY_LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=32&HEIGHT=32&I=32&J=0",
            400,
            "InvalidParameterValue",
        ),
        (
            "REQUEST=GetFeatureInfo&LAYERS=parks&QUERY_LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=32&HEIGHT=32&I=0&J=-1",
            400,
            "InvalidParameterValue",
        ),
        (
            "REQUEST=GetFeatureInfo&LAYERS=parks&QUERY_LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=32&HEIGHT=32&I=0&J=0&INFO_FORMAT=text/html",
            400,
            "InvalidFormat",
        ),
        (
            "REQUEST=GetFeatureInfo&LAYERS=parks&QUERY_LAYERS=parks,other&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=32&HEIGHT=32&I=0&J=0",
            400,
            "InvalidParameterValue",
        ),
        (
            "REQUEST=GetFeatureInfo&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=32&HEIGHT=32&I=0&J=0",
            400,
            "InvalidParameterValue",
        ),
    ],
)
def test_wms_getfeatureinfo_validation_and_limits(
    app_factory, settings_factory, query, expected_status, expected_code
):
    settings = settings_factory(max_feature_info_features=5)
    raster = make_layer(
        id=2,
        slug="raster",
        dataset_id=20,
        category="imagery",
        artifact_key="raster.tif",
        style_key="styles/layer_2_v1.xml",
    )
    ctx = app_factory(settings=settings, layers=[make_layer(), raster])
    with TestClient(ctx.app) as client:
        response = client.get(f"/ogc/wms?{query}")
    assert response.status_code == expected_status
    assert _wms_exception(response).get("code") == expected_code
    assert [call for call in ctx.repo.calls if call[0] == "query_feature_info"] == []


def test_wms_rejects_unsupported_operation_and_version(app_factory):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        unsupported = client.get("/ogc/wms?REQUEST=GetStyles")
        bad_version = client.get("/ogc/wms?REQUEST=GetCapabilities&VERSION=1.0.0")
        missing = client.get("/ogc/wms")
    assert unsupported.status_code == 400
    assert _wms_exception(unsupported).get("code") == "OperationNotSupported"
    assert bad_version.status_code == 400
    assert _wms_exception(bad_version).get("code") == "InvalidParameterValue"
    assert missing.status_code == 400
    assert _wms_exception(missing).get("code") == "InvalidParameterValue"


def test_wms_getlegendgraphic_unstyled_returns_transparent_png(app_factory):
    ctx = app_factory(layers=[make_layer(style_key=None)])
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetLegendGraphic"
            "&LAYER=parks&FORMAT=image/png"
        )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "no-store"
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(BytesIO(response.content)) as image:
        assert image.mode == "RGBA"
        assert image.size == (256, 64)
        alpha = image.getchannel("A")
        assert alpha.getextrema() == (0, 0)


def test_wms_getlegendgraphic_uses_style_color_for_basic_swatch(app_factory):
    layer = make_layer()
    ctx = app_factory(layers=[layer])
    style_xml = (
        b'<Map><Style name="default"><Rule>'
        b'<PolygonSymbolizer><Fill><CssParameter name="fill">#ff0000</CssParameter>'
        b"</Fill></PolygonSymbolizer></Rule></Style></Map>"
    )
    ctx.storage.objects[("gis-styles", layer.style_key)] = style_xml
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?SERVICE=WMS&VERSION=1.1.1&REQUEST=GetLegendGraphic"
            "&LAYER=parks&FORMAT=image/png"
        )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/png"
    with Image.open(BytesIO(response.content)) as image:
        rgba = image.convert("RGBA")
        assert rgba.getpixel((28, 32)) == (255, 0, 0, 255)
        assert rgba.getchannel("A").getextrema()[1] == 255


def test_wms_getlegendgraphic_reads_mapnik_symbolizer_fill_attribute(app_factory):
    layer = make_layer()
    ctx = app_factory(layers=[layer])
    ctx.storage.objects[("gis-styles", layer.style_key)] = (
        b'<Map><Style name="default"><Rule>'
        b'<PolygonSymbolizer fill="#00ff00" fill-opacity="0.5"/>'
        b"</Rule></Style></Map>"
    )
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?SERVICE=WMS&REQUEST=GetLegendGraphic&LAYER=parks&FORMAT=image/png"
        )
    assert response.status_code == 200
    with Image.open(BytesIO(response.content)) as image:
        assert image.convert("RGBA").getpixel((28, 32)) == (0, 255, 0, 255)


@pytest.mark.parametrize(
    ("query", "status", "code"),
    [
        ("REQUEST=GetLegendGraphic&FORMAT=image/png", 400, "InvalidParameterValue"),
        ("REQUEST=GetLegendGraphic&LAYER=parks", 400, "InvalidFormat"),
        ("REQUEST=GetLegendGraphic&LAYER=parks&FORMAT=image/jpeg", 400, "InvalidFormat"),
        ("REQUEST=GetLegendGraphic&LAYER=missing&FORMAT=image/png", 404, "LayerNotDefined"),
        (
            "REQUEST=GetLegendGraphic&LAYER=parks,missing&FORMAT=image/png",
            400,
            "InvalidParameterValue",
        ),
    ],
)
def test_wms_getlegendgraphic_validation(app_factory, query, status, code):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response = client.get(f"/ogc/wms?SERVICE=WMS&VERSION=1.3.0&{query}")
    assert response.status_code == status, response.text
    assert _wms_exception(response).get("code") == code


def test_wms_111_capabilities_use_wmt_ms_root_srs_and_latlon_bbox(app_factory):
    vector = make_layer(service_version="1.1.1")
    raster = make_layer(
        id=2,
        slug="landcover",
        name="土地覆盖",
        dataset_id=20,
        category="imagery",
        artifact_key="landcover.tif",
        style_key="styles/layer_2_v1.xml",
        service_version="1.1.1",
    )
    ctx = app_factory(layers=[vector, raster, make_layer(id=3, slug="hidden", enabled=False)])
    with TestClient(ctx.app) as client:
        response = client.get("/ogc/wms?service=WMS&REQUEST=GetCapabilities&VERSION=1.1.1")
        default_response = client.get("/ogc/wms?REQUEST=GetCapabilities")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.ogc.wms_xml")
    root = etree.fromstring(response.content)
    assert root.tag == f"{{{WMS_NS}}}WMT_MS_Capabilities"
    assert root.get("version") == "1.1.1"
    ns = {"wms": WMS_NS, "xlink": XLINK_NS}
    assert root.findtext("wms:Service/wms:Name", namespaces=ns) == "OGC:WMS"
    request = root.find("wms:Capability/wms:Request", ns)
    assert request is not None
    get_map = request.find("wms:GetMap", ns)
    assert get_map.findtext("wms:Format", namespaces=ns) == "image/png"
    href = get_map.find("wms:DCPType/wms:HTTP/wms:Get/wms:OnlineResource", ns).get(
        f"{{{XLINK_NS}}}href"
    )
    assert href.endswith("/ogc/wms")
    root_layer = root.find("wms:Capability/wms:Layer", ns)
    assert root_layer is not None
    assert [item.text for item in root_layer.findall("wms:SRS", ns)] == [
        "EPSG:4326",
        "EPSG:3857",
    ]
    assert root_layer.findall("wms:CRS", ns) == []
    root_llb = root_layer.find("wms:LatLonBoundingBox", ns)
    assert (root_llb.get("minx"), root_llb.get("miny")) == (
        "-180.00000000",
        "-90.00000000",
    )
    assert (root_llb.get("maxx"), root_llb.get("maxy")) == (
        "180.00000000",
        "90.00000000",
    )
    children = root_layer.findall("wms:Layer", ns)
    assert [child.findtext("wms:Name", namespaces=ns) for child in children] == [
        "parks",
        "landcover",
    ]
    layer_llb = children[0].find("wms:LatLonBoundingBox", ns)
    assert (layer_llb.get("minx"), layer_llb.get("miny")) == (
        "116.00000000",
        "39.00000000",
    )
    assert (layer_llb.get("maxx"), layer_llb.get("maxy")) == (
        "117.00000000",
        "40.00000000",
    )
    layer_bbox = children[0].find("wms:BoundingBox[@SRS='EPSG:4326']", ns)
    assert layer_bbox.get("minx") == "116.00000000"
    assert layer_bbox.get("miny") == "39.00000000"
    # 缺省 VERSION 的 GetCapabilities 保持 1.3.0，不因图层默认值改变。
    assert default_response.status_code == 200
    default_root = etree.fromstring(default_response.content)
    assert default_root.tag == f"{{{WMS_NS}}}WMS_Capabilities"
    assert default_root.get("version") == "1.3.0"


def test_wms_130_and_111_apply_opposite_epsg4326_axis_order(app_factory):
    ctx = app_factory(layers=[make_layer(service_version="1.3.0")])
    with TestClient(ctx.app) as client:
        response_130 = client.get(
            "/ogc/wms?REQUEST=GetMap&VERSION=1.3.0&LAYERS=parks&STYLES=&CRS=EPSG:4326"
            "&BBOX=10,20,40,30&WIDTH=64&HEIGHT=64&FORMAT=image/png"
        )
        response_111 = client.get(
            "/ogc/wms?REQUEST=GetMap&VERSION=1.1.1&LAYERS=parks&STYLES=&SRS=EPSG:4326"
            "&BBOX=10,20,40,30&WIDTH=64&HEIGHT=64&FORMAT=image/png"
        )
    assert response_130.status_code == 200, response_130.text
    assert response_111.status_code == 200, response_111.text
    calls = ctx.engine.wms_calls
    # 1.3.0：BBOX=lat_min,lon_min,lat_max,lon_max → 内部 (minx=20,miny=10,maxx=30,maxy=40)。
    assert calls[0].bbox.as_tuple() == (20.0, 10.0, 30.0, 40.0)
    # 1.1.1：BBOX=lon_min,lat_min,lon_max,lat_max → 内部 (minx=10,miny=20,maxx=40,maxy=30)。
    assert calls[1].bbox.as_tuple() == (10.0, 20.0, 40.0, 30.0)


def test_wms_111_defaults_version_from_layer_and_accepts_crs_fallback(app_factory):
    ctx = app_factory(layers=[make_layer(service_version="1.1.1")])
    with TestClient(ctx.app) as client:
        # 不传 VERSION、只传 1.1.1 的 SRS，并使用 1.3.0 下会越界的 lon/lat BBOX。
        defaulted = client.get(
            "/ogc/wms?REQUEST=GetMap&LAYERS=parks&SRS=EPSG:4326"
            "&BBOX=116,39,117,40&WIDTH=64&HEIGHT=64&FORMAT=image/png"
        )
        # 1.1.1 明确版本时兼容 CRS 参数名。
        crs_fallback = client.get(
            "/ogc/wms?REQUEST=GetMap&VERSION=1.1.1&LAYERS=parks&CRS=EPSG:4326"
            "&BBOX=116,39,117,40&WIDTH=64&HEIGHT=64&FORMAT=image/png"
        )
    assert defaulted.status_code == 200, defaulted.text
    assert crs_fallback.status_code == 200, crs_fallback.text
    assert ctx.engine.wms_calls[0].bbox.as_tuple() == (116.0, 39.0, 117.0, 40.0)
    assert ctx.engine.wms_calls[1].bbox.as_tuple() == (116.0, 39.0, 117.0, 40.0)
    assert [call.crs for call in ctx.engine.wms_calls] == ["EPSG:4326", "EPSG:4326"]


def test_wms_111_getfeatureinfo_uses_xy_and_lonlat_bbox(app_factory):
    layers = [make_layer(service_version="1.1.1")]
    ctx = app_factory(layers=layers)
    ctx.repo.feature_info_result = _points_for(layers)
    with TestClient(ctx.app) as client:
        xy = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.1.1&LAYERS=parks"
            "&QUERY_LAYERS=parks&SRS=EPSG:4326&BBOX=0,10,50,40&WIDTH=100&HEIGHT=50"
            "&X=10&Y=5&INFO_FORMAT=application/json&FEATURE_COUNT=2"
        )
        # 1.1.1 兼容像素坐标 I/J。
        ij = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.1.1&LAYERS=parks"
            "&QUERY_LAYERS=parks&SRS=EPSG:4326&BBOX=0,10,50,40&WIDTH=100&HEIGHT=50"
            "&I=10&J=5&INFO_FORMAT=application/json&FEATURE_COUNT=2"
        )
        # 缺省 VERSION 时按图层 1.1.1 解析 SRS 与 X/Y。
        defaulted = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&LAYERS=parks&QUERY_LAYERS=parks"
            "&SRS=EPSG:4326&BBOX=0,10,50,40&WIDTH=100&HEIGHT=50&X=10&Y=5"
            "&FEATURE_COUNT=2"
        )
    assert xy.status_code == 200, xy.text
    assert ij.status_code == 200, ij.text
    assert defaulted.status_code == 200, defaulted.text
    assert xy.json()["numberReturned"] == 2
    assert ij.json()["numberReturned"] == 2
    assert defaulted.json()["numberReturned"] == 2
    # 1.1.1 的 BBOX=0,10,50,40 是 lon=0..50,lat=10..40；X=10,Y=5 像素中心为 (5.25,36.7)。
    info_calls = [call for call in ctx.repo.calls if call[0] == "query_feature_info"]
    assert len(info_calls) == 3
    for call in info_calls:
        assert call[1] == "parks"
        assert call[2] == pytest.approx(5.25)
        assert call[3] == pytest.approx(36.7)
        assert call[4] == 2


def test_wms_getfeatureinfo_cross_world_bbox_wraps_target_longitude(app_factory):
    ctx = app_factory(layers=[make_layer()])
    # 与前端小缩放级别多世界副本实测一致：经度跨约 2 个世界（-383.5..383.5）。
    miny, minx, maxy, maxx = -85.051129, -383.516134, 85.051129, 383.516134
    width, height = 2116, 1183
    with TestClient(ctx.app) as client:
        response_130 = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.3.0&LAYERS=parks"
            "&QUERY_LAYERS=parks&CRS=EPSG:4326"
            f"&BBOX={miny},{minx},{maxy},{maxx}"
            f"&WIDTH={width}&HEIGHT={height}&I=0&J=0&INFO_FORMAT=application/json"
        )
        response_111 = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.1.1&LAYERS=parks"
            "&QUERY_LAYERS=parks&SRS=EPSG:4326"
            f"&BBOX={minx},{miny},{maxx},{maxy}"
            f"&WIDTH={width}&HEIGHT={height}&X=0&Y=0&INFO_FORMAT=application/json"
        )
    for response in (response_130, response_111):
        assert response.status_code == 200, response.text
        assert response.json() == {
            "type": "FeatureCollection",
            "features": [],
            "numberReturned": 0,
        }
        assert response.headers["cache-control"] == "no-store"
    assert len(ctx.repo.calls) == 2
    raw_lon = minx + 0.5 * (maxx - minx) / width
    raw_lat = maxy - 0.5 * (maxy - miny) / height
    wrapped_lon = ((raw_lon + 180.0) % 360.0) - 180.0
    assert -180.0 <= wrapped_lon < 180.0
    assert wrapped_lon != raw_lon
    for call in ctx.repo.calls:
        assert call[0] == "query_feature_info"
        assert call[1] == "parks"
        assert call[2] == pytest.approx(wrapped_lon)
        assert call[3] == pytest.approx(raw_lat)


def test_wms_getfeatureinfo_in_range_longitude_is_not_roundtripped(app_factory):
    """常规范围内经度原样传入点查：避免无谓的 +180/%360 舍入把点推离零宽线要素。"""

    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.3.0&LAYERS=parks"
            "&QUERY_LAYERS=parks&CRS=EPSG:4326"
            "&BBOX=-0.505,81.89548,0.495,82.89548"
            "&WIDTH=100&HEIGHT=100&I=50&J=50&INFO_FORMAT=application/json"
        )
    assert response.status_code == 200, response.text
    call = ctx.repo.calls[-1]
    assert call[2] == 82.40048
    # 仅越界经度才做环绕，因此该值不应被 +180/%360 舍入污染。
    assert call[2] != ((82.40048 + 180.0) % 360.0) - 180.0


def test_wms_getfeatureinfo_latitude_outside_poles_returns_empty_without_query(app_factory):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response_130 = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.3.0&LAYERS=parks"
            "&QUERY_LAYERS=parks&CRS=EPSG:4326&BBOX=100,-180,110,180"
            "&WIDTH=32&HEIGHT=32&I=0&J=0&INFO_FORMAT=application/json"
        )
        response_111 = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.1.1&LAYERS=parks"
            "&QUERY_LAYERS=parks&SRS=EPSG:4326&BBOX=-180,100,180,110"
            "&WIDTH=32&HEIGHT=32&X=0&Y=0&INFO_FORMAT=application/json"
        )
    for response in (response_130, response_111):
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/json")
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {
            "type": "FeatureCollection",
            "features": [],
            "numberReturned": 0,
        }
    # 目标纬度越极点时无需访问数据库，直接返回空结果。
    assert ctx.repo.calls == []


def test_wms_getmap_still_rejects_cross_world_out_of_range_longitude(app_factory):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response_130 = client.get(
            "/ogc/wms?REQUEST=GetMap&VERSION=1.3.0&LAYERS=parks&CRS=EPSG:4326"
            "&BBOX=-85.051129,-383.516134,85.051129,383.516134"
            "&WIDTH=64&HEIGHT=64&FORMAT=image/png"
        )
        response_111 = client.get(
            "/ogc/wms?REQUEST=GetMap&VERSION=1.1.1&LAYERS=parks&SRS=EPSG:4326"
            "&BBOX=-383.516134,-85.051129,383.516134,85.051129"
            "&WIDTH=64&HEIGHT=64&FORMAT=image/png"
        )
    for response in (response_130, response_111):
        assert response.status_code == 400
        assert _wms_exception(response).get("code") == "InvalidParameterValue"
    # 宽容仅作用于 GFI，严格 GetMap 仍拒绝越界并做出 400 而非渲染。
    assert ctx.engine.wms_calls == []


def test_wms_getfeatureinfo_line_near_click_uses_pixel_tolerance(app_factory):
    ctx = app_factory(layers=[make_layer()])
    ctx.repo.feature_info_result = [
        FeatureRecord(
            geometry={
                "type": "LineString",
                "coordinates": [[4.95, 4.90], [5.15, 5.00]],
            },
            properties={"name": "附近的河流"},
            feature_id="parks.9",
        )
    ]
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.3.0&LAYERS=parks"
            "&QUERY_LAYERS=parks&CRS=EPSG:4326&BBOX=0,0,10,10"
            "&WIDTH=100&HEIGHT=100&I=50&J=50&INFO_FORMAT=application/json"
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["numberReturned"] == 1
    feature = body["features"][0]
    assert feature["geometry"]["type"] == "LineString"
    assert feature["properties"]["name"] == "附近的河流"
    # 每像素 10/100=0.1°；默认 8 像素容差 => 0.8°，随 GFI 传给仓储用于 ST_DWithin。
    assert ctx.repo.feature_info_tolerances[-1] == ("parks", pytest.approx(0.8))


# ---------------------------------------------------------------------------
# WFS 2.0
# ---------------------------------------------------------------------------


def test_wfs_capabilities_lists_published_vector_layers(app_factory):
    vector = make_layer()
    raster = make_layer(
        id=2,
        slug="landcover",
        dataset_id=20,
        category="imagery",
        artifact_key="landcover.tif",
        style_key="styles/layer_2_v1.xml",
    )
    disabled = make_layer(id=3, slug="hidden", enabled=False)
    ctx = app_factory(layers=[vector, raster, disabled])
    with TestClient(ctx.app) as client:
        response = client.get("/ogc/wfs?SeRvIcE=wfs&ReQuEsT=getcapabilities")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    assert response.headers["cache-control"] == "no-store"
    root = etree.fromstring(response.content)
    assert root.tag == f"{{{WFS_NS}}}WFS_Capabilities"
    assert root.get("version") == "2.0.0"
    ns = {"wfs": WFS_NS, "ows": OWS_NS, "fes": "http://www.opengis.net/fes/2.0"}
    assert root.findtext("ows:ServiceIdentification/ows:ServiceType", namespaces=ns) == "WFS"
    operations = root.findall("ows:OperationsMetadata/ows:Operation", ns)
    assert [operation.get("name") for operation in operations] == [
        "GetCapabilities",
        "GetFeature",
    ]
    get_feature = operations[1]
    assert (
        get_feature.find("ows:Parameter[@name='outputFormat']/ows:AllowedValues/ows:Value", ns).text
        == "application/geo+json"
    )
    types = root.findall("wfs:FeatureTypeList/wfs:FeatureType", ns)
    assert [item.findtext("wfs:Name", namespaces=ns) for item in types] == ["parks"]
    feature_type = types[0]
    assert feature_type.findtext("wfs:Title", namespaces=ns) == "测试公园"
    assert feature_type.findtext("wfs:DefaultCRS", namespaces=ns) == "urn:ogc:def:crs:EPSG::4326"
    assert feature_type.find("wfs:OutputFormats/wfs:Format", ns).text == "application/geo+json"
    bbox = feature_type.find("ows:WGS84BoundingBox", ns)
    assert bbox.findtext("ows:LowerCorner", namespaces=ns) == "116.00000000 39.00000000"
    assert bbox.findtext("ows:UpperCorner", namespaces=ns) == "117.00000000 40.00000000"
    get_url = operations[1].find("ows:DCP/ows:HTTP/ows:Get", ns).get(f"{{{XLINK_NS}}}href")
    assert get_url.endswith("/ogc/wfs")


def test_wfs_getfeature_returns_geojson_and_forwards_query_parameters(app_factory):
    layers = [make_layer()]
    ctx = app_factory(layers=layers)
    ctx.repo.features_result = [
        FeatureRecord(
            geometry={"type": "Point", "coordinates": [116.4, 39.9]},
            properties={"name": "天坛", "rank": 2},
            feature_id="parks.7",
        )
    ]
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wfs?SERVICE=WFS&VERSION=2.0.0&REQUEST=GetFeature&TYPENAMES=parks"
            "&COUNT=2&STARTINDEX=3&BBOX=115,38,118,41"
        )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/geo+json")
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body == {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "parks.7",
                "geometry": {"type": "Point", "coordinates": [116.4, 39.9]},
                "properties": {"name": "天坛", "rank": 2},
            }
        ],
        "numberReturned": 1,
    }
    assert ctx.repo.calls == [("query_features", "parks", 2, 3, (115.0, 38.0, 118.0, 41.0))]


def test_wfs_getfeature_default_count_and_optional_bbox_forms(app_factory, settings_factory):
    settings = settings_factory(wfs_default_count=7, max_wfs_features=10)
    ctx = app_factory(settings=settings, layers=[make_layer()])
    with TestClient(ctx.app) as client:
        default = client.get("/ogc/wfs?REQUEST=GetFeature&TYPENAMES=parks")
        named_crs = client.get(
            "/ogc/wfs?REQUEST=GetFeature&TYPENAMES=parks&COUNT=0&BBOX=115,38,118,41,EPSG:4326"
        )
        latlon_crs = client.get(
            "/ogc/wfs?REQUEST=GetFeature&TYPENAMES=parks&COUNT=3"
            "&BBOX=38,115,41,118,urn:ogc:def:crs:EPSG::4326"
        )
    assert default.status_code == 200
    assert default.json()["features"] == []
    assert ctx.repo.calls[0] == ("query_features", "parks", 7, 0, None)
    assert named_crs.status_code == 200
    assert named_crs.json()["features"] == []
    assert ctx.repo.calls[1] == ("query_features", "parks", 0, 0, (115.0, 38.0, 118.0, 41.0))
    assert latlon_crs.status_code == 200
    assert ctx.repo.calls[2] == ("query_features", "parks", 3, 0, (115.0, 38.0, 118.0, 41.0))


@pytest.mark.parametrize(
    ("query", "expected_status", "expected_code"),
    [
        ("REQUEST=GetFeature&TYPENAMES=parks&COUNT=1.5", 400, "InvalidParameterValue"),
        ("REQUEST=GetFeature&TYPENAMES=parks&COUNT=-1", 400, "InvalidParameterValue"),
        ("REQUEST=GetFeature&TYPENAMES=parks&COUNT=abc", 400, "InvalidParameterValue"),
        ("REQUEST=GetFeature&TYPENAMES=parks&STARTINDEX=-1", 400, "InvalidParameterValue"),
        ("REQUEST=GetFeature&TYPENAMES=parks&BBOX=0,0,1", 400, "InvalidParameterValue"),
        ("REQUEST=GetFeature&TYPENAMES=parks&BBOX=10,10,0,0", 400, "InvalidParameterValue"),
        ("REQUEST=GetFeature&TYPENAMES=parks&BBOX=0,0,200,10", 400, "InvalidParameterValue"),
        (
            "REQUEST=GetFeature&TYPENAMES=parks&BBOX=0,0,10,10,EPSG:3857",
            400,
            "InvalidParameterValue",
        ),
        ("REQUEST=GetFeature&TYPENAMES=raster", 400, "InvalidParameterValue"),
        ("REQUEST=GetFeature&TYPENAMES=missing", 404, "LayerNotDefined"),
        ("REQUEST=GetFeature&TYPENAMES=hidden", 404, "LayerNotDefined"),
        ("REQUEST=GetFeature", 400, "InvalidParameterValue"),
        ("REQUEST=GetFeature&TYPENAMES=parks,other", 400, "InvalidParameterValue"),
        ("REQUEST=DescribeFeatureType&TYPENAMES=parks", 400, "OperationNotSupported"),
        ("REQUEST=GetFeature&TYPENAMES=parks&VERSION=1.0.0", 400, "InvalidParameterValue"),
    ],
)
def test_wfs_validation_errors_return_ows_exception_report(
    app_factory, settings_factory, query, expected_status, expected_code
):
    settings = settings_factory(max_wfs_features=10, wfs_default_count=7)
    raster = make_layer(
        id=2,
        slug="raster",
        dataset_id=20,
        category="imagery",
        artifact_key="raster.tif",
        style_key="styles/layer_2_v1.xml",
    )
    hidden = make_layer(id=3, slug="hidden", enabled=False)
    ctx = app_factory(settings=settings, layers=[make_layer(), raster, hidden])
    with TestClient(ctx.app) as client:
        response = client.get(f"/ogc/wfs?{query}")
    assert response.status_code == expected_status
    assert response.headers["content-type"].startswith("application/xml")
    assert _wfs_exception(response).get("exceptionCode") == expected_code
    assert ctx.repo.calls == []


def test_wfs_110_capabilities_expose_version_namespace_srs_and_feature_types(app_factory):
    raster = make_layer(
        id=2,
        slug="landcover",
        dataset_id=20,
        category="imagery",
        artifact_key="landcover.tif",
        style_key="styles/layer_2_v1.xml",
        service_version="1.1.0",
    )
    ctx = app_factory(
        layers=[
            make_layer(service_version="1.1.0"),
            raster,
            make_layer(id=3, slug="hidden", enabled=False),
        ]
    )
    with TestClient(ctx.app) as client:
        response = client.get("/ogc/wfs?SERVICE=WFS&VERSION=1.1.0&REQUEST=GetCapabilities")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    root = etree.fromstring(response.content)
    assert root.tag == f"{{{WFS110_NS}}}WFS_Capabilities"
    assert root.get("version") == "1.1.0"
    ns = {"wfs": WFS110_NS, "ows": OWS100_NS}
    assert (
        root.findtext("ows:ServiceIdentification/ows:ServiceTypeVersion", namespaces=ns) == "1.1.0"
    )
    operations = root.findall("ows:OperationsMetadata/ows:Operation", ns)
    assert [operation.get("name") for operation in operations] == [
        "GetCapabilities",
        "GetFeature",
    ]
    get_url = operations[1].find("ows:DCP/ows:HTTP/ows:Get", ns).get(f"{{{XLINK_NS}}}href")
    assert get_url.endswith("/ogc/wfs")
    types = root.findall("wfs:FeatureTypeList/wfs:FeatureType", ns)
    assert [item.findtext("wfs:Name", namespaces=ns) for item in types] == ["parks"]
    feature_type = types[0]
    assert feature_type.findtext("wfs:Title", namespaces=ns) == "测试公园"
    assert feature_type.findtext("wfs:DefaultSRS", namespaces=ns) == "urn:ogc:def:crs:EPSG::4326"
    assert feature_type.find("wfs:OutputFormats/wfs:Format", ns).text == "application/geo+json"
    bbox = feature_type.find("ows:WGS84BoundingBox", ns)
    assert bbox.findtext("ows:LowerCorner", namespaces=ns) == "116.00000000 39.00000000"
    assert bbox.findtext("ows:UpperCorner", namespaces=ns) == "117.00000000 40.00000000"


def test_wfs_110_getfeature_accepts_typename_and_maxfeatures(app_factory):
    layers = [make_layer(service_version="1.1.0")]
    ctx = app_factory(layers=layers)
    ctx.repo.features_result = [
        FeatureRecord(
            geometry={"type": "Point", "coordinates": [116.4, 39.9]},
            properties={"name": "天坛"},
            feature_id="parks.7",
        )
    ]
    with TestClient(ctx.app) as client:
        singular = client.get(
            "/ogc/wfs?SERVICE=WFS&VERSION=1.1.0&REQUEST=GetFeature"
            "&TYPENAME=parks&MAXFEATURES=2&STARTINDEX=3"
        )
        # 控制面 WFS URL 对 1.1.0 仍使用 typenames 参数，需兼容。
        aliased = client.get(
            "/ogc/wfs?SERVICE=WFS&VERSION=1.1.0&REQUEST=GetFeature&TYPENAMES=parks&MAXFEATURES=1"
        )
    assert singular.status_code == 200, singular.text
    assert aliased.status_code == 200, aliased.text
    assert singular.headers["content-type"].startswith("application/geo+json")
    body = singular.json()
    assert body["type"] == "FeatureCollection"
    assert body["numberReturned"] == 1
    assert body["features"][0]["id"] == "parks.7"
    assert ctx.repo.calls == [
        ("query_features", "parks", 2, 3, None),
        ("query_features", "parks", 1, 0, None),
    ]


def test_wfs_110_bbox_axis_order_is_normalized_from_srsname(app_factory):
    ctx = app_factory(layers=[make_layer(service_version="1.1.0")])
    with TestClient(ctx.app) as client:
        latlon_urn = client.get(
            "/ogc/wfs?VERSION=1.1.0&REQUEST=GetFeature&TYPENAME=parks"
            "&BBOX=39,116,40,117&SRSNAME=urn:ogc:def:crs:EPSG::4326"
        )
        lonlat_plain = client.get(
            "/ogc/wfs?VERSION=1.1.0&REQUEST=GetFeature&TYPENAME=parks"
            "&BBOX=116,39,117,40&SRSNAME=EPSG:4326"
        )
        bbox_crs = client.get(
            "/ogc/wfs?VERSION=1.1.0&REQUEST=GetFeature&TYPENAME=parks"
            "&BBOX=39,116,40,117,urn:ogc:def:crs:EPSG::4326"
        )
        lonlat_crs84 = client.get(
            "/ogc/wfs?VERSION=1.1.0&REQUEST=GetFeature&TYPENAME=parks"
            "&BBOX=116,39,117,40&SRSNAME=CRS:84"
        )
    assert latlon_urn.status_code == 200, latlon_urn.text
    assert lonlat_plain.status_code == 200, lonlat_plain.text
    assert bbox_crs.status_code == 200, bbox_crs.text
    assert lonlat_crs84.status_code == 200, lonlat_crs84.text
    assert [call[4] for call in ctx.repo.calls] == [
        (116.0, 39.0, 117.0, 40.0),
        (116.0, 39.0, 117.0, 40.0),
        (116.0, 39.0, 117.0, 40.0),
        (116.0, 39.0, 117.0, 40.0),
    ]


def test_wfs_110_maxfeatures_srsname_and_version_validation(app_factory, settings_factory):
    settings = settings_factory(max_wfs_features=10, wfs_default_count=7)
    ctx = app_factory(settings=settings, layers=[make_layer(service_version="1.1.0")])
    with TestClient(ctx.app) as client:
        invalid_maxfeatures = client.get(
            "/ogc/wfs?VERSION=1.1.0&REQUEST=GetFeature&TYPENAME=parks&MAXFEATURES=-1"
        )
        unsupported_srs = client.get(
            "/ogc/wfs?VERSION=1.1.0&REQUEST=GetFeature&TYPENAME=parks"
            "&BBOX=0,0,10,10&SRSNAME=EPSG:3857"
        )
        wrong_axis = client.get(
            "/ogc/wfs?VERSION=1.1.0&REQUEST=GetFeature&TYPENAME=parks"
            "&BBOX=116,39,117,40&SRSNAME=urn:ogc:def:crs:EPSG::4326"
        )
        unsupported_version = client.get("/ogc/wfs?VERSION=1.0.0&REQUEST=GetFeature&TYPENAME=parks")
    for response in (invalid_maxfeatures, unsupported_srs, wrong_axis, unsupported_version):
        assert response.status_code == 400
        assert _wfs_exception(response).get("exceptionCode") == "InvalidParameterValue"
    assert ctx.repo.calls == []


def test_wfs_repository_failure_is_ows_no_applicable_code(app_factory):
    ctx = app_factory(layers=[make_layer()])
    ctx.repo.features_error = DatabaseUnavailableError("db host secret")
    with TestClient(ctx.app) as client:
        response = client.get("/ogc/wfs?REQUEST=GetFeature&TYPENAMES=parks")
    assert response.status_code == 503
    exception = _wfs_exception(response)
    assert exception.get("exceptionCode") == "NoApplicableCode"
    message = exception.findtext(f"{{{OWS_NS}}}ExceptionText") or ""
    assert "secret" not in message
    assert response.headers["x-trace-id"]


def test_empty_feature_results_return_200_empty_geojson(app_factory):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        gfi_130 = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.3.0&LAYERS=parks"
            "&QUERY_LAYERS=parks&CRS=EPSG:4326&BBOX=0,0,10,10"
            "&WIDTH=32&HEIGHT=32&I=0&J=0&INFO_FORMAT=application/json"
        )
        gfi_111 = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.1.1&LAYERS=parks"
            "&QUERY_LAYERS=parks&SRS=EPSG:4326&BBOX=0,0,10,10"
            "&WIDTH=32&HEIGHT=32&X=0&Y=0&INFO_FORMAT=application/json"
        )
        wfs_200 = client.get("/ogc/wfs?REQUEST=GetFeature&VERSION=2.0.0&TYPENAMES=parks&COUNT=5")
        wfs_110 = client.get(
            "/ogc/wfs?REQUEST=GetFeature&VERSION=1.1.0&TYPENAME=parks"
            "&MAXFEATURES=5&SRSNAME=EPSG:4326&BBOX=-180,-85,180,85"
        )
    for response in (gfi_130, gfi_111, wfs_200, wfs_110):
        assert response.status_code == 200
        assert response.json() == {
            "type": "FeatureCollection",
            "features": [],
            "numberReturned": 0,
        }
    assert gfi_130.headers["content-type"].startswith("application/json")
    assert gfi_111.headers["content-type"].startswith("application/json")
    assert wfs_200.headers["content-type"].startswith("application/geo+json")
    assert wfs_110.headers["content-type"].startswith("application/geo+json")


def test_unknown_route_and_method_return_json_errors(app_factory):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        unknown = client.get("/does-not-exist")
        post_wms = client.post("/ogc/wms")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "NOT_FOUND"
    assert unknown.headers["x-trace-id"]
    assert post_wms.status_code == 405
    assert post_wms.headers["content-type"].startswith("application/vnd.ogc.se_xml")
    assert _wms_exception(post_wms).get("code") == "OperationNotSupported"


def test_unexpected_exceptions_return_traceable_500_without_leaking_details(app_factory):
    ctx = app_factory(layers=[make_layer()])
    ctx.engine.tile_error = RuntimeError("secret internal stack details")
    ctx.engine.wms_error = RuntimeError("secret internal render details")
    with TestClient(ctx.app, raise_server_exceptions=False) as client:
        tile = client.get("/tiles/parks/1/0/0.png", headers={"X-Trace-Id": "hidden-trace.1"})
        wms = client.get(
            "/ogc/wms?REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326"
            "&WIDTH=32&HEIGHT=32&FORMAT=image/png",
            headers={"X-Trace-Id": "hidden-trace.2"},
        )
    assert tile.status_code == 500
    assert tile.headers["x-trace-id"] == "hidden-trace.1"
    payload = tile.json()
    assert payload["error"]["code"] == "INTERNAL_ERROR"
    assert payload["error"]["traceId"] == "hidden-trace.1"
    assert payload["error"]["message"] == "服务器内部错误"
    assert "secret" not in tile.text and "RuntimeError" not in tile.text
    assert tile.headers["cache-control"] == "no-store"
    assert wms.status_code == 500
    assert wms.headers["x-trace-id"] == "hidden-trace.2"
    assert wms.headers["content-type"].startswith("application/vnd.ogc.se_xml")
    exception = _wms_exception(wms)
    assert exception.get("code") == "NoApplicableCode"
    assert "internal" not in exception.text and "secret" not in exception.text
