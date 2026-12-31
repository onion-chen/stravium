"""防拖库边界（GetMap 尺寸、GFI 宽画布/要素数夹紧）与 X-Trace-Id 校验测试。"""

from __future__ import annotations

import re
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from conftest import make_layer
from gis_map_server import main as main_module
from gis_map_server.logging_setup import resolve_trace_id

OGC_NS = "http://www.opengis.net/ogc"
OWS_NS = "http://www.opengis.net/ows/1.1"
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _wms_exception_code(response) -> str | None:
    root = etree.fromstring(response.content)
    assert root.tag == f"{{{OGC_NS}}}ServiceExceptionReport"
    return root.find(f"{{{OGC_NS}}}ServiceException").get("code")


def _wfs_exception(response) -> etree._Element:
    root = etree.fromstring(response.content)
    assert root.tag == f"{{{OWS_NS}}}ExceptionReport"
    exception = root.find(f"{{{OWS_NS}}}Exception")
    assert exception is not None
    return exception


@pytest.mark.parametrize(
    ("width", "height", "expected_status"),
    [
        (64, 48, 200),
        (65, 48, 400),
        (64, 49, 400),
        (2049, 64, 400),
        (64, 2049, 400),
        (15, 48, 400),
        (64, 15, 400),
        (0, 48, 400),
        (-1, 48, 400),
        ("2147483648", 48, 400),
        ("64.0", 48, 400),
        ("+64", 48, 400),
    ],
)
def test_getmap_dimension_limits(app_factory, settings_factory, width, height, expected_status):
    settings = settings_factory(max_map_width=64, max_map_height=48, min_map_dimension=16)
    ctx = app_factory(settings=settings, layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response = client.get(
            "/ogc/wms",
            params={
                "SERVICE": "WMS",
                "REQUEST": "GetMap",
                "VERSION": "1.3.0",
                "LAYERS": "parks",
                "BBOX": "0,0,10,10",
                "CRS": "EPSG:4326",
                "WIDTH": str(width),
                "HEIGHT": str(height),
                "FORMAT": "image/png",
            },
        )
    assert response.status_code == expected_status
    if expected_status == 200:
        assert response.headers["content-type"] == "image/png"
        assert len(ctx.engine.wms_calls) == 1
    else:
        assert _wms_exception_code(response) == "InvalidParameterValue"
        assert ctx.engine.wms_calls == []
        assert ctx.catalog.get_calls == []


def test_default_global_getmap_limits_are_2048(app_factory, settings_factory):
    settings = settings_factory()
    assert settings.max_map_width == 2048
    assert settings.max_map_height == 2048
    ctx = app_factory(settings=settings, layers=[make_layer()])
    with TestClient(ctx.app) as client:
        width_response = client.get(
            "/ogc/wms?REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326"
            "&WIDTH=2049&HEIGHT=16&FORMAT=image/png"
        )
        height_response = client.get(
            "/ogc/wms?REQUEST=GetMap&LAYERS=parks&BBOX=0,0,10,10&CRS=EPSG:4326"
            "&WIDTH=16&HEIGHT=2049&FORMAT=image/png"
        )
    assert width_response.status_code == 400
    assert height_response.status_code == 400
    assert ctx.engine.wms_calls == []


@pytest.mark.parametrize(
    ("count", "expected_status", "expected_count"),
    [
        (0, 200, 0),
        (3, 200, 3),
        (4, 200, 3),
        (-1, 400, None),
        ("3.5", 400, None),
        ("x", 400, None),
        ("2147483648", 200, 3),
    ],
)
def test_wfs_count_limit_and_default_clamp(
    app_factory, settings_factory, count, expected_status, expected_count
):
    settings = settings_factory(max_wfs_features=3, wfs_default_count=100)
    assert settings.wfs_default_count == 3
    ctx = app_factory(settings=settings, layers=[make_layer()])
    with TestClient(ctx.app) as client:
        default = client.get("/ogc/wfs?REQUEST=GetFeature&TYPENAMES=parks")
        limited = client.get(
            "/ogc/wfs", params={"REQUEST": "GetFeature", "TYPENAMES": "parks", "COUNT": str(count)}
        )
    assert default.status_code == 200
    assert ctx.repo.calls[0] == ("query_features", "parks", 3, 0, None)
    assert limited.status_code == expected_status
    if expected_status == 400:
        exception = _wfs_exception(limited)
        assert exception.get("exceptionCode") == "InvalidParameterValue"
        assert exception.get("locator") == "COUNT"
        assert len(ctx.repo.calls) == 1
        assert limited.headers["x-trace-id"]
    else:
        assert limited.status_code == 200
        assert ctx.repo.calls[1] == ("query_features", "parks", expected_count, 0, None)


def test_wfs_110_maxfeatures_is_clamped_and_invalid_format_rejected(app_factory, settings_factory):
    settings = settings_factory(max_wfs_features=3, wfs_default_count=100)
    ctx = app_factory(settings=settings, layers=[make_layer(service_version="1.1.0")])
    with TestClient(ctx.app) as client:
        clamped = client.get(
            "/ogc/wfs?VERSION=1.1.0&REQUEST=GetFeature&TYPENAME=parks&MAXFEATURES=100"
        )
        invalid = client.get(
            "/ogc/wfs?VERSION=1.1.0&REQUEST=GetFeature&TYPENAME=parks&MAXFEATURES=-1"
        )
    assert clamped.status_code == 200
    assert ctx.repo.calls[-1] == ("query_features", "parks", 3, 0, None)
    assert invalid.status_code == 400
    assert _wfs_exception(invalid).get("exceptionCode") == "InvalidParameterValue"


def test_wfs_startindex_upper_bound_is_checked(app_factory):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        too_large = client.get(
            "/ogc/wfs?REQUEST=GetFeature&TYPENAMES=parks&STARTINDEX=9223372036854775808"
        )
        negative = client.get("/ogc/wfs?REQUEST=GetFeature&TYPENAMES=parks&STARTINDEX=-1")
    assert too_large.status_code == 400
    assert negative.status_code == 400
    assert _wfs_exception(too_large).get("locator") == "STARTINDEX"
    assert ctx.repo.calls == []


@pytest.mark.parametrize(
    ("count", "expected_status", "expected_count"),
    [
        (0, 200, None),
        (2, 200, 2),
        (3, 200, 2),
        (-1, 400, None),
        ("x", 400, None),
        ("1000", 200, 2),
    ],
)
def test_getfeatureinfo_feature_count_limit(
    app_factory, settings_factory, count, expected_status, expected_count
):
    settings = settings_factory(max_feature_info_features=2, gfi_default_feature_count=100)
    assert settings.gfi_default_feature_count == 2
    ctx = app_factory(settings=settings, layers=[make_layer()])
    base = (
        "/ogc/wms?REQUEST=GetFeatureInfo&LAYERS=parks&QUERY_LAYERS=parks"
        "&BBOX=0,0,10,10&CRS=EPSG:4326&WIDTH=32&HEIGHT=32&I=0&J=0"
    )
    with TestClient(ctx.app) as client:
        default = client.get(base)
        limited = client.get(f"{base}&FEATURE_COUNT={count}")
    assert default.status_code == 200
    assert ctx.repo.calls[0][-1] == 2
    assert limited.status_code == expected_status
    if expected_status == 400:
        assert _wms_exception_code(limited) == "InvalidParameterValue"
        assert len(ctx.repo.calls) == 1
    elif count == 0:
        assert limited.status_code == 200
        assert limited.json()["features"] == []
    else:
        assert limited.status_code == 200
        assert ctx.repo.calls[1][-1] == expected_count


def test_getfeatureinfo_allows_wide_canvas_beyond_getmap_limit(app_factory, settings_factory):
    settings = settings_factory()
    assert settings.max_feature_info_dimension == 16384
    ctx = app_factory(settings=settings, layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response_130 = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.3.0&LAYERS=parks&QUERY_LAYERS=parks"
            "&CRS=EPSG:4326&BBOX=0,0,10,10&WIDTH=2116&HEIGHT=1183&I=2115&J=1182"
            "&INFO_FORMAT=application/json"
        )
        response_111 = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&VERSION=1.1.1&LAYERS=parks&QUERY_LAYERS=parks"
            "&SRS=EPSG:4326&BBOX=0,0,10,10&WIDTH=2116&HEIGHT=1183&X=2115&Y=1182"
            "&INFO_FORMAT=application/json"
        )
        map_response = client.get(
            "/ogc/wms?REQUEST=GetMap&LAYERS=parks&CRS=EPSG:4326&BBOX=0,0,10,10"
            "&WIDTH=2116&HEIGHT=1183&FORMAT=image/png"
        )
    assert response_130.status_code == 200, response_130.text
    assert response_111.status_code == 200, response_111.text
    assert response_130.json()["type"] == "FeatureCollection"
    assert response_111.json()["type"] == "FeatureCollection"
    assert len(ctx.repo.calls) == 2
    # GetMap 仍需渲染画布，保持 2048 渲染上限以防 OOM。
    assert map_response.status_code == 400
    assert _wms_exception_code(map_response) == "InvalidParameterValue"
    assert ctx.engine.wms_calls == []


def test_getfeatureinfo_rejects_canvas_above_feature_info_dimension(app_factory, settings_factory):
    settings = settings_factory(max_feature_info_dimension=128)
    ctx = app_factory(settings=settings, layers=[make_layer()])
    with TestClient(ctx.app) as client:
        too_wide = client.get(
            "/ogc/wms?REQUEST=GetFeatureInfo&LAYERS=parks&QUERY_LAYERS=parks"
            "&CRS=EPSG:4326&BBOX=0,0,10,10&WIDTH=129&HEIGHT=16&I=0&J=0"
            "&INFO_FORMAT=application/json"
        )
    assert too_wide.status_code == 400
    assert _wms_exception_code(too_wide) == "InvalidParameterValue"
    assert ctx.repo.calls == []


# ---------------------------------------------------------------------------
# X-Trace-Id
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "trace_id",
    ["abc.123_-", "A" * 64, "trace.2026-12-19_01", "a", "a-b_c.d"],
)
def test_valid_trace_id_is_preserved(app_factory, trace_id):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response = client.get("/healthz", headers={"X-Trace-Id": trace_id})
    assert response.status_code == 200
    assert response.headers["x-trace-id"] == trace_id


@pytest.mark.parametrize(
    "trace_id",
    ["", "x" * 65, "bad id", "bad/id", "bad$id", "bad:id", "id;drop", "../escape"],
)
def test_invalid_trace_id_is_replaced_with_uuid(app_factory, trace_id):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response = client.get("/healthz", headers={"X-Trace-Id": trace_id})
    generated = response.headers["x-trace-id"]
    assert generated != trace_id
    assert UUID_RE.fullmatch(generated)
    assert str(UUID(generated)) == generated


@pytest.mark.parametrize(
    "raw",
    [None, "", "x" * 65, "bad id", "bad/id", "bad:id", "中文", "line\nbreak", "valid.Trace-01"],
)
def test_resolve_trace_id_contract(raw):
    resolved = resolve_trace_id(raw)
    if raw is not None and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", raw, re.ASCII):
        assert resolved == raw
    else:
        assert UUID_RE.fullmatch(resolved)


def test_generated_trace_id_is_attached_to_error_responses(app_factory):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        tile_missing = client.get("/tiles/missing/1/0/0.png", headers={"X-Trace-Id": "bad id"})
        wms_bad = client.get(
            "/ogc/wms?REQUEST=GetMap",
            headers={"X-Trace-Id": "client-trace.1"},
        )
        wfs_bad = client.get(
            "/ogc/wfs?REQUEST=GetFeature",
            headers={"X-Trace-Id": "x" * 65},
        )
    assert tile_missing.status_code == 404
    generated = tile_missing.headers["x-trace-id"]
    assert UUID_RE.fullmatch(generated)
    assert tile_missing.json()["error"]["traceId"] == generated
    assert wms_bad.status_code == 400
    assert wms_bad.headers["x-trace-id"] == "client-trace.1"
    assert wfs_bad.status_code == 400
    assert UUID_RE.fullmatch(wfs_bad.headers["x-trace-id"])


def test_structured_access_log_contains_trace_layer_and_endpoint(
    app_factory, settings_factory, monkeypatch
):
    events: list[tuple[str, dict[str, object]]] = []

    class CaptureLogger:
        def info(self, event: str, **kwargs: object) -> None:
            events.append((event, kwargs))

        def exception(self, event: str, **kwargs: object) -> None:
            events.append((event, kwargs))

        def warning(self, event: str, **kwargs: object) -> None:
            events.append((event, kwargs))

    monkeypatch.setattr(main_module, "logger", CaptureLogger())
    ctx = app_factory(settings=settings_factory(log_access=True), layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/parks/1/1/0.png", headers={"X-Trace-Id": "log-trace.1"})
        failed = client.get("/tiles/parks/1/1/0.png?v=9", headers={"X-Trace-Id": "log-trace.2"})
    assert response.status_code == 200
    assert failed.status_code == 404
    access_events = [payload for event, payload in events if event == "http_request"]
    assert len(access_events) == 2
    first, second = access_events
    assert first["traceId"] == "log-trace.1"
    assert first["layer"] == "parks"
    assert first["endpoint"] == "tiles"
    assert first["http_status"] == 200
    assert second["traceId"] == "log-trace.2"
    assert second["layer"] == "parks"
    assert second["endpoint"] == "tiles"
    assert second["http_status"] == 404
