"""WMS 1.3.0 / 1.1.1 只读地图端点：GetCapabilities、GetMap 与 GetFeatureInfo。

两个协议版本共享同一套图层与样式，但 KVP 参数名与 EPSG:4326 轴序不同：

* 1.3.0：读取 ``CRS``，BBOX 为 ``lat_min,lon_min,lat_max,lon_max``，GFI 像素坐标为
  ``I`` / ``J``；
* 1.1.1：读取 ``SRS``（兼容 ``CRS``），BBOX 为 ``lon_min,lat_min,lon_max,lat_max``，
  GFI 像素坐标为 ``X`` / ``Y``（兼容 ``I`` / ``J``）。

GetMap 支持 ``EPSG:3857`` 与上述按版本轴序解析的 ``EPSG:4326``，以及按 LAYERS 顺序叠加
多个图层。多图层通过将各图层的 RGBA PNG 在 Pillow 中以 ``alpha_composite`` 合成，
首个图层位于最底层。VERSION 缺省时，GetMap/GetFeatureInfo 采用首个请求图层的
``service_version``（不合法或缺失则回退 ``1.3.0``）；GetCapabilities 缺省为 ``1.3.0``。

严格 GetMap 仍校验 BBOX 经纬度范围；GetFeatureInfo 对 EPSG:4326 放宽范围校验以支持
小缩放级别多世界副本：按 BBOX 与像素中心算出目标点后将经度环绕到 [-180, 180]，目标
纬度超出 [-90, 90] 时返回 200 空 FeatureCollection；GetMap 不受该宽容影响。
"""

from __future__ import annotations

import math
import re
from io import BytesIO
from typing import Any

from fastapi import APIRouter, Request
from lxml import etree
from PIL import Image, ImageDraw, ImageFont
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from gis_map_server.api.common import (
    case_insensitive_query,
    ogc_endpoint_url,
    parse_uint,
    xml_bytes,
    xml_response,
)
from gis_map_server.api.objects import validate_artifact_prefix
from gis_map_server.errors import (
    BadRequestError,
    LayerNotFoundError,
    MapRenderError,
    UpstreamServiceError,
)
from gis_map_server.logging_setup import set_endpoint_context, set_layer_context
from gis_map_server.models import LayerRecord
from gis_map_server.render.projection import (
    WEB_MERCATOR_HALF_WORLD,
    BBox,
    ProjectionError,
    lonlat_to_mercator,
    mercator_to_lonlat,
    normalize_crs,
    parse_wms_bbox,
    parse_wms_bbox_for_feature_info,
)

router = APIRouter(prefix="/ogc", tags=["ogc"])

WMS_NAMESPACE = "http://www.opengis.net/wms"
OGC_NAMESPACE = "http://www.opengis.net/ogc"
XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"
XSI_NAMESPACE = "http://www.w3.org/2001/XMLSchema-instance"
WMS_MEDIA_TYPE = "application/vnd.ogc.wms_xml"
WMS_EXCEPTION_MEDIA_TYPE = "application/vnd.ogc.se_xml"
_WORLD_BBOX = (-180.0, -90.0, 180.0, 90.0)
WMS_SUPPORTED_VERSIONS = ("1.3.0", "1.1.1")
_DEFAULT_WMS_VERSION = "1.3.0"
# GFI 点击容差：默认约 8 像素；按当前 BBOX/WIDTH/HEIGHT 换算为地理度数，
# 使线/点要素无需像素级精准点击也能命中最近要素。
_FEATURE_INFO_TOLERANCE_PIXELS = 8.0
_METERS_PER_DEGREE = 111_320.0
_LEGEND_SIZE = (256, 64)
_TRANSPARENT_LEGEND_PNG: bytes | None = None
_HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_RGB_COLOR_RE = re.compile(
    r"^rgb\(\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*\)$",
    re.IGNORECASE,
)


def _q(tag: str) -> str:
    """构造 WMS 命名空间下的限定标签名。"""

    return f"{{{WMS_NAMESPACE}}}{tag}"


def _add(parent: etree._Element, tag: str) -> etree._Element:
    """在父元素下追加一个 WMS 命名空间子元素。"""

    return etree.SubElement(parent, _q(tag))


def _text(parent: etree._Element, tag: str, value: Any) -> etree._Element:
    """追加带文本内容的 WMS 子元素。"""

    element = _add(parent, tag)
    element.text = str(value)
    return element


def _href(parent: etree._Element, tag: str, url: str) -> etree._Element:
    """追加带 ``xlink:href`` 的 WMS 子元素。"""

    element = _add(parent, tag)
    element.set(f"{{{XLINK_NAMESPACE}}}href", url)
    return element


def _add_geographic_bbox(
    parent: etree._Element, west: float, south: float, east: float, north: float
) -> None:
    """追加 WMS 1.3.0 的 EX_GeographicBoundingBox（始终为经度／纬度顺序）。"""

    box = _add(parent, "EX_GeographicBoundingBox")
    _text(box, "westBoundLongitude", f"{west:.8f}")
    _text(box, "eastBoundLongitude", f"{east:.8f}")
    _text(box, "southBoundLatitude", f"{south:.8f}")
    _text(box, "northBoundLatitude", f"{north:.8f}")


def _add_bbox(
    parent: etree._Element, crs: str, minx: float, miny: float, maxx: float, maxy: float
) -> None:
    """追加一个 BoundingBox 元素，坐标顺序按 WMS 1.3.0 该 CRS 的轴序书写。"""

    box = _add(parent, "BoundingBox")
    box.set("CRS", crs)
    if crs == "EPSG:4326":
        # WMS 1.3.0 中 EPSG:4326 的 BoundingBox 属性顺序是 miny,minx,maxy,maxx。
        box.set("minx", f"{miny:.8f}")
        box.set("miny", f"{minx:.8f}")
        box.set("maxx", f"{maxy:.8f}")
        box.set("maxy", f"{maxx:.8f}")
    else:
        box.set("minx", f"{minx:.8f}")
        box.set("miny", f"{miny:.8f}")
        box.set("maxx", f"{maxx:.8f}")
        box.set("maxy", f"{maxy:.8f}")


def _layer_wgs84_bbox(layer: LayerRecord) -> tuple[float, float, float, float]:
    """把图层元数据 bbox 归一化并夹到合法经纬度范围；缺失或非法时回退到全球。"""

    if layer.bbox is None:
        return _WORLD_BBOX
    minx, miny, maxx, maxy = layer.bbox
    minx = min(180.0, max(-180.0, minx))
    maxx = min(180.0, max(-180.0, maxx))
    miny = min(90.0, max(-90.0, miny))
    maxy = min(90.0, max(-90.0, maxy))
    if not (minx < maxx and miny < maxy):
        return _WORLD_BBOX
    return (minx, miny, maxx, maxy)


def _add_latlon_bbox_111(
    parent: etree._Element, west: float, south: float, east: float, north: float
) -> None:
    """追加 WMS 1.1.1 的 LatLonBoundingBox（始终为经度／纬度顺序）。"""

    box = _add(parent, "LatLonBoundingBox")
    box.set("minx", f"{west:.8f}")
    box.set("miny", f"{south:.8f}")
    box.set("maxx", f"{east:.8f}")
    box.set("maxy", f"{north:.8f}")


def _add_bbox_111(
    parent: etree._Element, crs: str, minx: float, miny: float, maxx: float, maxy: float
) -> None:
    """追加 WMS 1.1.1 的 BoundingBox（固定 x/y 顺序，无需 1.3.0 的轴序反转）。"""

    box = _add(parent, "BoundingBox")
    box.set("SRS", crs)
    box.set("minx", f"{minx:.8f}")
    box.set("miny", f"{miny:.8f}")
    box.set("maxx", f"{maxx:.8f}")
    box.set("maxy", f"{maxy:.8f}")


def _add_dcp_111(parent: etree._Element, endpoint: str) -> None:
    """追加 WMS 1.1.1 的 DCPType/HTTP/Get/OnlineResource 结构。"""

    dcp = _add(parent, "DCPType")
    http = _add(dcp, "HTTP")
    get = _add(http, "Get")
    _href(get, "OnlineResource", endpoint)


def _build_wms_111_capabilities(settings: Any, layers: list[LayerRecord], endpoint: str) -> bytes:
    """基于已发布图层构建 WMS 1.1.1 Capabilities XML。

    1.1.1 使用 ``WMT_MS_Capabilities`` 根元素、``<SRS>`` 与 ``<LatLonBoundingBox>``；
    命名空间沿用 OGC WMS 默认命名空间，便于客户端统一解析。
    """

    root = etree.Element(
        _q("WMT_MS_Capabilities"),
        nsmap={None: WMS_NAMESPACE, "xlink": XLINK_NAMESPACE, "xsi": XSI_NAMESPACE},
    )
    root.set("version", "1.1.1")

    service = _add(root, "Service")
    _text(service, "Name", "OGC:WMS")
    _text(service, "Title", settings.service_title)
    if settings.service_abstract:
        _text(service, "Abstract", settings.service_abstract)
    _href(service, "OnlineResource", endpoint)

    capability = _add(root, "Capability")
    request = _add(capability, "Request")
    get_capabilities = _add(request, "GetCapabilities")
    _text(get_capabilities, "Format", WMS_MEDIA_TYPE)
    _add_dcp_111(get_capabilities, endpoint)
    get_map = _add(request, "GetMap")
    _text(get_map, "Format", "image/png")
    _add_dcp_111(get_map, endpoint)
    get_feature_info = _add(request, "GetFeatureInfo")
    _text(get_feature_info, "Format", "application/json")
    _add_dcp_111(get_feature_info, endpoint)
    get_legend = _add(request, "GetLegendGraphic")
    _text(get_legend, "Format", "image/png")
    _add_dcp_111(get_legend, endpoint)
    exception = _add(capability, "Exception")
    _text(exception, "Format", WMS_EXCEPTION_MEDIA_TYPE)

    root_layer = _add(capability, "Layer")
    root_layer.set("queryable", "1")
    _text(root_layer, "Title", settings.service_title)
    _text(root_layer, "SRS", "EPSG:4326")
    _text(root_layer, "SRS", "EPSG:3857")
    west, south, east, north = _WORLD_BBOX
    _add_latlon_bbox_111(root_layer, west, south, east, north)
    _add_bbox_111(root_layer, "EPSG:4326", west, south, east, north)
    half = WEB_MERCATOR_HALF_WORLD
    _add_bbox_111(root_layer, "EPSG:3857", -half, -half, half, half)

    for layer in layers:
        layer_element = _add(root_layer, "Layer")
        layer_element.set("queryable", "1" if layer.is_vector else "0")
        _text(layer_element, "Name", layer.slug)
        _text(layer_element, "Title", layer.name)
        _text(layer_element, "SRS", "EPSG:4326")
        _text(layer_element, "SRS", "EPSG:3857")
        west, south, east, north = _layer_wgs84_bbox(layer)
        _add_latlon_bbox_111(layer_element, west, south, east, north)
        _add_bbox_111(layer_element, "EPSG:4326", west, south, east, north)
        min_x, min_y = lonlat_to_mercator(west, south)
        max_x, max_y = lonlat_to_mercator(east, north)
        _add_bbox_111(layer_element, "EPSG:3857", min_x, min_y, max_x, max_y)
        style = _add(layer_element, "Style")
        _text(style, "Name", "default")
        _text(style, "Title", "default")

    return xml_bytes(root, pretty=True)


def build_wms_capabilities(
    settings: Any,
    layers: list[LayerRecord],
    endpoint: str,
    version: str = _DEFAULT_WMS_VERSION,
) -> bytes:
    """基于已发布图层动态构建对应版本的 WMS Capabilities XML（1.3.0 / 1.1.1）。"""

    if version == "1.1.1":
        return _build_wms_111_capabilities(settings, layers, endpoint)
    if version != "1.3.0":
        raise ValueError(f"不支持的 WMS Capabilities 版本: {version!r}")

    root = etree.Element(
        _q("WMS_Capabilities"),
        nsmap={None: WMS_NAMESPACE, "xlink": XLINK_NAMESPACE, "xsi": XSI_NAMESPACE},
    )
    root.set("version", "1.3.0")
    root.set(
        f"{{{XSI_NAMESPACE}}}schemaLocation",
        f"{WMS_NAMESPACE} http://schemas.opengis.net/wms/1.3.0/capabilities_1_3_0.xsd",
    )
    service = _add(root, "Service")
    _text(service, "Name", "WMS")
    _text(service, "Title", settings.service_title)
    if settings.service_abstract:
        _text(service, "Abstract", settings.service_abstract)
    _href(service, "OnlineResource", endpoint)
    _text(service, "LayerLimit", settings.max_wms_layers)
    _text(service, "MaxWidth", settings.max_map_width)
    _text(service, "MaxHeight", settings.max_map_height)

    capability = _add(root, "Capability")
    request = _add(capability, "Request")
    get_capabilities = _add(request, "GetCapabilities")
    _text(get_capabilities, "Format", WMS_MEDIA_TYPE)
    dcp = _add(get_capabilities, "DCP")
    http = _add(dcp, "HTTP")
    _href(http, "Get", endpoint)
    get_map = _add(request, "GetMap")
    _text(get_map, "Format", "image/png")
    dcp = _add(get_map, "DCP")
    http = _add(dcp, "HTTP")
    _href(http, "Get", endpoint)
    get_feature_info = _add(request, "GetFeatureInfo")
    _text(get_feature_info, "Format", "application/json")
    dcp = _add(get_feature_info, "DCP")
    http = _add(dcp, "HTTP")
    _href(http, "Get", endpoint)
    get_legend = _add(request, "GetLegendGraphic")
    _text(get_legend, "Format", "image/png")
    dcp = _add(get_legend, "DCP")
    http = _add(dcp, "HTTP")
    _href(http, "Get", endpoint)

    exception = _add(capability, "Exception")
    _text(exception, "Format", "XML")

    root_layer = _add(capability, "Layer")
    root_layer.set("queryable", "1")
    _text(root_layer, "Title", settings.service_title)
    _text(root_layer, "CRS", "EPSG:4326")
    _text(root_layer, "CRS", "EPSG:3857")
    west, south, east, north = _WORLD_BBOX
    _add_geographic_bbox(root_layer, west, south, east, north)
    _add_bbox(root_layer, "EPSG:4326", west, south, east, north)
    half = WEB_MERCATOR_HALF_WORLD
    _add_bbox(root_layer, "EPSG:3857", -half, -half, half, half)

    for layer in layers:
        layer_element = _add(root_layer, "Layer")
        layer_element.set("queryable", "1" if layer.is_vector else "0")
        _text(layer_element, "Name", layer.slug)
        _text(layer_element, "Title", layer.name)
        _text(layer_element, "CRS", "EPSG:4326")
        _text(layer_element, "CRS", "EPSG:3857")
        west, south, east, north = _layer_wgs84_bbox(layer)
        _add_geographic_bbox(layer_element, west, south, east, north)
        _add_bbox(layer_element, "EPSG:4326", west, south, east, north)
        min_x, min_y = lonlat_to_mercator(west, south)
        max_x, max_y = lonlat_to_mercator(east, north)
        _add_bbox(layer_element, "EPSG:3857", min_x, min_y, max_x, max_y)
        style = _add(layer_element, "Style")
        _text(style, "Name", "default")
        _text(style, "Title", "default")

    return xml_bytes(root, pretty=True)


def build_wms_exception(code: str | None, message: str) -> bytes:
    """构建 WMS 1.3.0 ServiceExceptionReport XML。"""

    root = etree.Element(f"{{{OGC_NAMESPACE}}}ServiceExceptionReport", nsmap={None: OGC_NAMESPACE})
    root.set("version", "1.3.0")
    exception = etree.SubElement(root, f"{{{OGC_NAMESPACE}}}ServiceException")
    exception.set("code", code or "NoApplicableCode")
    exception.text = message
    return xml_bytes(root)


def _parse_layers(raw: str | None, name: str, settings: Any) -> list[str]:
    """解析逗号分隔的图层名列表，去重保序并执行数量上限保护。"""

    if raw is None or not raw.strip():
        raise BadRequestError(f"缺少参数 {name}", locator=name)
    parts = [part.strip() for part in raw.split(",")]
    if any(not part for part in parts):
        raise BadRequestError(f"参数 {name} 包含空图层名", locator=name)
    unique = list(dict.fromkeys(parts))
    if len(unique) > settings.max_wms_layers:
        raise BadRequestError(
            f"参数 {name} 的图层数量超过 {settings.max_wms_layers} 上限", locator=name
        )
    return unique


def _feature_collection_response(features: list[dict[str, Any]]) -> JSONResponse:
    """GetFeatureInfo 的统一 GeoJSON 响应（无命中时同样是 200 + 空 FeatureCollection）。"""

    return JSONResponse(
        content={
            "type": "FeatureCollection",
            "features": features,
            "numberReturned": len(features),
        },
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


def _parse_bool(raw: str | None, *, default: bool, name: str) -> bool:
    """严格解析 WMS 布尔参数（TRUE/FALSE，不区分大小写）。"""

    if raw is None or not raw.strip():
        return default
    lowered = raw.strip().lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    raise BadRequestError(f"参数 {name} 只能为 TRUE 或 FALSE", locator=name)


def _parse_wms_version(raw: str | None) -> str | None:
    """解析显式 VERSION；缺省返回 None 交由图层 service_version 决定，非法值立即 400。"""

    version = (raw or "").strip()
    if not version:
        return None
    if version not in WMS_SUPPORTED_VERSIONS:
        raise BadRequestError("仅支持 WMS 1.3.0 与 1.1.1", locator="VERSION")
    return version


def _resolve_version_from_layers(layers: list[LayerRecord]) -> str:
    """请求未传 VERSION 时取首个图层的 service_version；非法/缺失回退 1.3.0。"""

    for layer in layers:
        candidate = getattr(layer, "service_version", None)
        if candidate in WMS_SUPPORTED_VERSIONS:
            return str(candidate)
    return _DEFAULT_WMS_VERSION


def _normalize_111_lonlat_tokens(raw_bbox: str, crs: str, version: str) -> str:
    """把 1.1.1 EPSG:4326 的 lon/lat 输入交换为内部 lat/lon 顺序；其余原样返回。"""

    if version == "1.1.1" and crs == "EPSG:4326":
        parts = raw_bbox.split(",")
        if len(parts) == 4:
            # parse_wms_bbox 是 1.3.0 的 lat,lon,lat,lon 实现；1.1.1 交换为 lat_min,lon_min,
            # lat_max,lon_max 后复用同一套数值/范围/夹取校验，错误语义保持一致。
            raw_bbox = ",".join((parts[1], parts[0], parts[3], parts[2]))
    return raw_bbox


def _parse_bbox_for_version(raw_bbox: str, crs: str, version: str) -> BBox:
    """按 WMS 版本严格解析 BBOX（GetMap）：1.3.0 EPSG:4326 为 lat/lon，1.1.1 为 lon/lat。"""

    raw_bbox = _normalize_111_lonlat_tokens(raw_bbox, crs, version)
    return parse_wms_bbox(raw_bbox, crs)


def _parse_bbox_for_gfi(raw_bbox: str, crs: str, version: str) -> BBox:
    """按版本解析 GetFeatureInfo 的 BBOX；EPSG:4326 允许跨世界/越极点，交由目标点换算容错。"""

    raw_bbox = _normalize_111_lonlat_tokens(raw_bbox, crs, version)
    return parse_wms_bbox_for_feature_info(raw_bbox, crs)


def _parse_crs_bbox(
    params: dict[str, str], version: str, *, feature_info: bool = False
) -> tuple[str, BBox]:
    """按 WMS 版本解析并校验 CRS/SRS 与 BBOX（版本相关的参数名与轴序在此收口）。"""

    if version == "1.1.1":
        raw_crs = params.get("srs")
        if raw_crs is None or not raw_crs.strip():
            raw_crs = params.get("crs")
        crs_locator = "SRS"
    else:
        raw_crs = params.get("crs")
        crs_locator = "CRS"
    if raw_crs is None or not raw_crs.strip():
        raise BadRequestError(f"缺少参数 {crs_locator}", locator=crs_locator, ogc_code="InvalidCRS")
    try:
        crs = normalize_crs(raw_crs)
    except ProjectionError as exc:
        raise BadRequestError(str(exc), locator=crs_locator, ogc_code="InvalidCRS") from exc
    raw_bbox = params.get("bbox")
    if raw_bbox is None or not raw_bbox.strip():
        raise BadRequestError("缺少参数 BBOX", locator="BBOX")
    try:
        if feature_info:
            bbox = _parse_bbox_for_gfi(raw_bbox, crs, version)
        else:
            bbox = _parse_bbox_for_version(raw_bbox, crs, version)
    except ProjectionError as exc:
        raise BadRequestError(str(exc), locator="BBOX") from exc
    return crs, bbox


def _parse_dimensions(
    params: dict[str, str],
    *,
    min_dimension: int,
    max_width: int,
    max_height: int,
) -> tuple[int, int]:
    """解析 WIDTH/HEIGHT 并执行调用方给定的尺寸边界（GetMap 与 GFI 分别限制）。"""

    width = parse_uint(
        params.get("width"),
        "WIDTH",
        min_value=min_dimension,
        max_value=max_width,
    )
    height = parse_uint(
        params.get("height"),
        "HEIGHT",
        min_value=min_dimension,
        max_value=max_height,
    )
    return width, height


def _parse_map_geometry(
    params: dict[str, str], settings: Any, version: str
) -> tuple[str, BBox, int, int]:
    """解析 GetMap 几何与 WIDTH/HEIGHT；仍受 2048 级渲染上限保护，防止出图 OOM。"""

    crs, bbox = _parse_crs_bbox(params, version)
    width, height = _parse_dimensions(
        params,
        min_dimension=settings.min_map_dimension,
        max_width=settings.max_map_width,
        max_height=settings.max_map_height,
    )
    return crs, bbox, width, height


def _parse_feature_info_geometry(
    params: dict[str, str], settings: Any, version: str
) -> tuple[str, BBox, int, int]:
    """解析 GetFeatureInfo 几何与逻辑画布尺寸，使用独立的 max_feature_info_dimension。

    GFI 只根据像素中心做坐标反算与 PostGIS 点查，不分配/渲染 WIDTH×HEIGHT 图像，
    因此宽屏前端（如 2116×1183）可超过 GetMap 的 2048 渲染上限而无需 400。
    """

    crs, bbox = _parse_crs_bbox(params, version, feature_info=True)
    max_dimension = settings.max_feature_info_dimension
    width, height = _parse_dimensions(
        params,
        min_dimension=min(settings.min_map_dimension, max_dimension),
        max_width=max_dimension,
        max_height=max_dimension,
    )
    return crs, bbox, width, height


def _feature_info_tolerance_deg(crs: str, bbox: BBox, width: int, height: int, lat: float) -> float:
    """按当前视口每像素跨度换算 GetFeatureInfo 点击容差（8 像素对应的地理度数）。"""

    pixel_span = max(bbox.width / width, bbox.height / height)
    if crs == "EPSG:4326":
        return pixel_span * _FEATURE_INFO_TOLERANCE_PIXELS
    # EPSG:3857 的 BBOX 单位是米；按点击纬度 cos 缩放得到地面米，再换算为度数。
    cos_lat = max(0.1, math.cos(math.radians(lat))) if math.isfinite(lat) else 0.1
    return pixel_span * cos_lat * _FEATURE_INFO_TOLERANCE_PIXELS / _METERS_PER_DEGREE


def _parse_pixel_axis(
    params: dict[str, str], primary: str, fallback: str | None, locator: str
) -> int:
    """解析一个像素坐标：1.1.1 优先 X/Y 并兼容 I/J；1.3.0 只读 I/J。"""

    if primary in params:
        return parse_uint(params.get(primary), locator)
    if fallback is not None and fallback in params:
        return parse_uint(params.get(fallback), locator)
    return parse_uint(None, locator)


def _parse_gfi_params(
    params: dict[str, str], settings: Any, version: str
) -> tuple[str, BBox, int, int, int, int]:
    """按版本解析 GetFeatureInfo 的几何、像素坐标与边界。"""

    crs, bbox, width, height = _parse_feature_info_geometry(params, settings, version)
    if version == "1.1.1":
        pixel_i = _parse_pixel_axis(params, "x", "i", "X")
        pixel_j = _parse_pixel_axis(params, "y", "j", "Y")
        locator_i, locator_j = "X", "Y"
    else:
        pixel_i = _parse_pixel_axis(params, "i", None, "I")
        pixel_j = _parse_pixel_axis(params, "j", None, "J")
        locator_i, locator_j = "I", "J"
    if pixel_i >= width:
        raise BadRequestError(f"{locator_i} 超出 GetMap 像素宽度", locator=locator_i)
    if pixel_j >= height:
        raise BadRequestError(f"{locator_j} 超出 GetMap 像素高度", locator=locator_j)
    return crs, bbox, width, height, pixel_i, pixel_j


def _prevalidate_geometry_candidates(
    params: dict[str, str], settings: Any, *, feature_info: bool
) -> None:
    """VERSION 缺省时在查询图层前确认至少一种受支持版本可完整解析请求。

    这样无效的 CRS/BBOX/WIDTH/HEIGHT/像素参数仍会在访问数据库前直接 400；通过后再按
    图层实际 service_version 严格重放解析，避免对 1.1.1 图层的合法 lon/lat BBOX 误判。
    """

    first_error: BadRequestError | None = None
    for candidate in WMS_SUPPORTED_VERSIONS:
        try:
            if feature_info:
                _parse_gfi_params(params, settings, candidate)
            else:
                _parse_map_geometry(params, settings, candidate)
            return
        except BadRequestError as exc:
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error
    raise BadRequestError("WMS 请求参数无法解析", locator="VERSION")


async def _lookup_layers(container: Any, slugs: list[str]) -> list[LayerRecord]:
    """按请求顺序从发布目录加载图层；任一不存在或未就绪都返回 LayerNotDefined。"""

    records: list[LayerRecord] = []
    for slug in slugs:
        record = await container.catalog.get_layer(slug)
        if record is None:
            raise LayerNotFoundError(f"图层不存在或尚未就绪: {slug}", locator="LAYERS")
        records.append(record)
    return records


def render_wms_layers(
    engine: Any,
    layers: list[LayerRecord],
    bbox: BBox,
    crs: str,
    width: int,
    height: int,
    *,
    transparent: bool,
) -> bytes:
    """逐层调用引擎渲染并在 Pillow 中按 LAYERS 顺序合成 RGBA PNG。"""

    background = (0, 0, 0, 0) if transparent else (255, 255, 255, 255)
    base = Image.new("RGBA", (width, height), background)
    for layer in layers:
        raw_png = engine.render_wms_layer(layer, bbox, crs, width, height, transparent=transparent)
        try:
            with Image.open(BytesIO(raw_png)) as image:
                image.load()
                if image.size != (width, height):
                    raise MapRenderError("图层渲染结果尺寸与 GetMap 请求不一致")
                rendered = image.convert("RGBA")
        except MapRenderError:
            raise
        except Exception as exc:
            raise MapRenderError("图层渲染结果不是合法 PNG") from exc
        base = Image.alpha_composite(base, rendered)
    output = BytesIO()
    try:
        base.save(output, format="PNG")
    except Exception as exc:
        raise MapRenderError("合成 WMS PNG 失败") from exc
    return output.getvalue()


def _transparent_legend_png() -> bytes:
    """无样式图层的基础图例：透明 RGBA PNG（200，不报错）。"""

    global _TRANSPARENT_LEGEND_PNG
    if _TRANSPARENT_LEGEND_PNG is None:
        image = Image.new("RGBA", _LEGEND_SIZE, (0, 0, 0, 0))
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        _TRANSPARENT_LEGEND_PNG = buffer.getvalue()
    return _TRANSPARENT_LEGEND_PNG


def _parse_legend_color(value: str) -> tuple[int, int, int] | None:
    """解析样式中的 ``#RGB``/``#RRGGBB``/``rgb(r,g,b)`` 颜色值。"""

    value = value.strip()
    hex_match = _HEX_COLOR_RE.match(value)
    if hex_match:
        digits = hex_match.group(1)
        if len(digits) == 3:
            digits = "".join(char * 2 for char in digits)
        return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)
    rgb_match = _RGB_COLOR_RE.match(value)
    if rgb_match:
        red, green, blue = (min(255, max(0, int(part))) for part in rgb_match.groups())
        return red, green, blue
    return None


def _legend_color_from_style(style_xml: bytes) -> tuple[int, int, int] | None:
    """从样式 XML 提取首个可用的 fill/stroke 颜色（用于基础色块图例）。

    同时兼容 Mapnik 简写属性（``<PolygonSymbolizer fill="#3b82f6">``）与
    SLD/CSS 参数形式（``<CssParameter name="fill">#3b82f6</CssParameter>``）。
    """

    try:
        root = etree.fromstring(
            style_xml,
            etree.XMLParser(
                resolve_entities=False,
                no_network=True,
                load_dtd=False,
                huge_tree=False,
            ),
        )
    except Exception:
        return None
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        try:
            local_name = etree.QName(element).localname
        except ValueError:
            continue
        if local_name == "CssParameter":
            name = (element.get("name") or "").strip().lower()
            if name not in {"fill", "stroke", "fill-color", "stroke-color"}:
                continue
            color = _parse_legend_color(element.text or "")
            if color is not None:
                return color
            continue
        if local_name.endswith("Symbolizer"):
            for attribute in ("fill", "stroke"):
                color = _parse_legend_color(element.get(attribute) or "")
                if color is not None:
                    return color
    return None


def _render_legend_png(layer: LayerRecord, color: tuple[int, int, int]) -> bytes:
    """绘制基础图例：样式首色色块 + 图层名称（默认字体不支持中文时回退 slug）。"""

    image = Image.new("RGBA", _LEGEND_SIZE, (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (12, 14, 44, 50),
        radius=6,
        fill=(*color, 255),
        outline=(255, 255, 255, 235),
        width=2,
    )
    font = ImageFont.load_default()
    for label in (layer.name, layer.slug):
        if not label:
            continue
        try:
            draw.text((56, 24), str(label), fill=(238, 242, 247, 255), font=font)
            break
        except Exception:
            continue
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


async def _legend_png_for_layer(container: Any, layer: LayerRecord) -> bytes:
    """读取图层样式并生成基础图例；无样式/样式不可用时返回透明 PNG（不报错）。"""

    style_key = validate_artifact_prefix(layer.style_key)
    if style_key is None or container.storage is None:
        return _transparent_legend_png()
    try:
        style_xml = await run_in_threadpool(
            container.storage.get_object,
            container.settings.s3_styles_bucket,
            style_key,
            max_bytes=container.settings.style_xml_max_bytes,
        )
    except Exception:
        return _transparent_legend_png()
    color = _legend_color_from_style(style_xml)
    if color is None:
        return _transparent_legend_png()
    return _render_legend_png(layer, color)


async def _handle_capabilities(
    container: Any, request: Request, version: str = _DEFAULT_WMS_VERSION
) -> Response:
    """返回基于当前发布图层动态生成的对应版本 WMS Capabilities（1.3.0 / 1.1.1）。"""

    set_endpoint_context("wms_getcapabilities")
    settings = container.settings
    layers = list(await container.catalog.list_layers())
    endpoint = ogc_endpoint_url(request, settings, "wms")
    payload = build_wms_capabilities(settings, layers, endpoint, version)
    return xml_response(payload, WMS_MEDIA_TYPE)


async def _handle_get_map(
    container: Any, params: dict[str, str], requested_version: str | None = None
) -> Response:
    """校验 GetMap 参数、解析发布图层并返回合成后的 PNG 地图。"""

    set_endpoint_context("wms_getmap")
    settings = container.settings
    layer_slugs = _parse_layers(params.get("layers"), "LAYERS", settings)
    set_layer_context(",".join(layer_slugs))
    raw_format = params.get("format", "").strip().lower()
    if not raw_format:
        raise BadRequestError("缺少参数 FORMAT", locator="FORMAT", ogc_code="InvalidFormat")
    if raw_format != "image/png":
        raise BadRequestError("仅支持 FORMAT=image/png", locator="FORMAT", ogc_code="InvalidFormat")
    if params.get("styles", "").strip():
        raise BadRequestError("仅支持默认样式，STYLES 必须为空", locator="STYLES")
    transparent = _parse_bool(params.get("transparent"), default=False, name="TRANSPARENT")
    if requested_version is None:
        _prevalidate_geometry_candidates(params, settings, feature_info=False)
        layers = await _lookup_layers(container, layer_slugs)
        version = _resolve_version_from_layers(layers)
        crs, bbox, width, height = _parse_map_geometry(params, settings, version)
    else:
        version = requested_version
        crs, bbox, width, height = _parse_map_geometry(params, settings, version)
        layers = await _lookup_layers(container, layer_slugs)
    png = await run_in_threadpool(
        render_wms_layers,
        container.engine,
        layers,
        bbox,
        crs,
        width,
        height,
        transparent=transparent,
    )
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


async def _handle_get_feature_info(
    container: Any, params: dict[str, str], requested_version: str | None = None
) -> Response:
    """把版本对应的像素坐标中心换算为经纬度，对 QUERY_LAYERS 做只读空间点查。"""

    set_endpoint_context("wms_getfeatureinfo")
    settings = container.settings
    layer_slugs = _parse_layers(params.get("layers"), "LAYERS", settings)
    query_slugs = _parse_layers(params.get("query_layers"), "QUERY_LAYERS", settings)
    set_layer_context(",".join(query_slugs))
    if any(slug not in layer_slugs for slug in query_slugs):
        raise BadRequestError("QUERY_LAYERS 必须是 LAYERS 的子集", locator="QUERY_LAYERS")
    info_format = params.get("info_format", "application/json").strip().lower()
    if info_format != "application/json":
        raise BadRequestError(
            "仅支持 INFO_FORMAT=application/json",
            locator="INFO_FORMAT",
            ogc_code="InvalidFormat",
        )
    if "feature_count" in params:
        # 超限属于非安全边界偏差：按上限夹紧而不是 400；负数/非整数仍按非法格式拒绝。
        requested_count = parse_uint(params.get("feature_count"), "FEATURE_COUNT")
        feature_count = min(requested_count, settings.max_feature_info_features)
    else:
        feature_count = min(settings.gfi_default_feature_count, settings.max_feature_info_features)

    if requested_version is None:
        _prevalidate_geometry_candidates(params, settings, feature_info=True)
        layers = await _lookup_layers(container, layer_slugs)
        version = _resolve_version_from_layers(layers)
        crs, bbox, width, height, pixel_i, pixel_j = _parse_gfi_params(params, settings, version)
    else:
        version = requested_version
        crs, bbox, width, height, pixel_i, pixel_j = _parse_gfi_params(params, settings, version)
        layers = await _lookup_layers(container, layer_slugs)
    by_slug = {item.slug: item for item in layers}
    for slug in query_slugs:
        if not by_slug[slug].is_vector:
            raise BadRequestError(
                f"图层 {slug} 不是可查询的矢量图层",
                locator="QUERY_LAYERS",
                ogc_code="LayerNotQueryable",
            )
    if container.repo is None:
        raise UpstreamServiceError("只读地理数据库不可用")

    map_x = bbox.minx + (pixel_i + 0.5) * bbox.width / width
    map_y = bbox.maxy - (pixel_j + 0.5) * bbox.height / height
    if crs == "EPSG:4326":
        lon, lat = map_x, map_y
        if not (math.isfinite(lon) and math.isfinite(lat)):
            return _feature_collection_response([])
        # 小缩放级别多世界副本可见时 BBOX 经度可超出 [-180,180]；按像素中心换算后
        # 仅对越界经度环绕归一化（保持常规范围内坐标的原始浮点值，避免点落在
        # 零宽线要素上时被额外的 +180/%360 舍入误差推离），再对越极点返回空结果。
        if lon < -180.0 or lon > 180.0:
            lon = ((lon + 180.0) % 360.0) - 180.0
        if not (-90.0 <= lat <= 90.0):
            return _feature_collection_response([])
    else:
        lon, lat = mercator_to_lonlat(map_x, map_y)
    tolerance_deg = _feature_info_tolerance_deg(crs, bbox, width, height, lat)

    features: list[dict[str, Any]] = []
    remaining = feature_count
    for slug in query_slugs:
        if remaining <= 0:
            break
        records = await container.repo.query_feature_info(
            by_slug[slug],
            lon=lon,
            lat=lat,
            count=remaining,
            tolerance_deg=tolerance_deg,
        )
        for record in records:
            if remaining <= 0:
                break
            features.append(record.to_geojson(layer_slug=slug))
            remaining -= 1
    return _feature_collection_response(features)


async def _handle_get_legend_graphic(container: Any, params: dict[str, str]) -> Response:
    """返回基础图例 PNG；缺少图层/格式非法按 WMS 异常拒绝，无样式返回透明 PNG。"""

    set_endpoint_context("wms_getlegendgraphic")
    settings = container.settings
    layer_slugs = _parse_layers(params.get("layer") or params.get("layers"), "LAYER", settings)
    if len(layer_slugs) != 1:
        raise BadRequestError("GetLegendGraphic 一次仅支持一个图层", locator="LAYER")
    set_layer_context(layer_slugs[0])
    raw_format = params.get("format", "").strip().lower()
    if not raw_format:
        raise BadRequestError("缺少参数 FORMAT", locator="FORMAT", ogc_code="InvalidFormat")
    if raw_format != "image/png":
        raise BadRequestError("仅支持 FORMAT=image/png", locator="FORMAT", ogc_code="InvalidFormat")
    layer = await container.catalog.get_layer(layer_slugs[0])
    if layer is None or not layer.is_publishable:
        raise LayerNotFoundError("图层不存在或尚未就绪", locator="LAYER")
    png = await _legend_png_for_layer(container, layer)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get(
    "/wms",
    name="wms",
    summary="WMS 1.3.0 / 1.1.1：GetCapabilities / GetMap / GetFeatureInfo",
    response_class=Response,
)
async def wms_endpoint(request: Request) -> Response:
    """WMS 1.3.0 / 1.1.1 KVP 入口；参数名大小写不敏感，仅接受 GET。"""

    set_endpoint_context("wms")
    set_layer_context(None)
    container = request.app.state.container
    params = case_insensitive_query(request)
    service = params.get("service", "").strip().upper()
    if service and service != "WMS":
        raise BadRequestError("SERVICE 必须为 WMS", locator="SERVICE")
    requested_version = _parse_wms_version(params.get("version"))
    operation = params.get("request", "").strip().upper()
    if not operation:
        raise BadRequestError("缺少 REQUEST 参数", locator="REQUEST")
    if operation == "GETCAPABILITIES":
        return await _handle_capabilities(
            container, request, requested_version or _DEFAULT_WMS_VERSION
        )
    if operation == "GETMAP":
        return await _handle_get_map(container, params, requested_version)
    if operation == "GETFEATUREINFO":
        return await _handle_get_feature_info(container, params, requested_version)
    if operation == "GETLEGENDGRAPHIC":
        return await _handle_get_legend_graphic(container, params)
    raise BadRequestError(
        f"不支持的 WMS REQUEST: {operation}",
        locator="REQUEST",
        code="OPERATION_NOT_SUPPORTED",
        ogc_code="OperationNotSupported",
    )
