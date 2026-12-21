"""只读 WFS 2.0.0 / 1.1.0 要素服务：GetCapabilities 与输出 GeoJSON 的 GetFeature。

要素表始终来自元数据白名单 ``gis_data.layer_{dataset_id}``，SQL 中的 BBOX、LIMIT、
OFFSET 全部通过 psycopg 绑定参数传入并由仓储层设置只读事务与 ``statement_timeout``。

两个 KVP 版本共享同一套 GeoJSON 输出与只读白名单：

* 2.0.0：``TYPENAMES``、``COUNT``、``STARTINDEX``、``BBOX``；
* 1.1.0：``TYPENAME``（单数，兼容 ``TYPENAMES``）、``MAXFEATURES``、``BBOX``，且
  ``BBOX`` 的经纬度轴序按 ``SRSNAME`` 归一化。
"""

from __future__ import annotations

import math
import re
from typing import Any

from fastapi import APIRouter, Request
from lxml import etree
from starlette.responses import JSONResponse, Response

from gis_map_server.api.common import (
    case_insensitive_query,
    ogc_endpoint_url,
    parse_uint,
    xml_bytes,
    xml_response,
)
from gis_map_server.errors import BadRequestError, LayerNotFoundError, UpstreamServiceError
from gis_map_server.logging_setup import set_endpoint_context, set_layer_context
from gis_map_server.models import LayerRecord

router = APIRouter(prefix="/ogc", tags=["ogc"])

WFS_NAMESPACE = "http://www.opengis.net/wfs/2.0"
OWS_NAMESPACE = "http://www.opengis.net/ows/1.1"
FES_NAMESPACE = "http://www.opengis.net/fes/2.0"
WFS110_NAMESPACE = "http://www.opengis.net/wfs"
OWS100_NAMESPACE = "http://www.opengis.net/ows"
XLINK_NAMESPACE = "http://www.w3.org/1999/xlink"
XSI_NAMESPACE = "http://www.w3.org/2001/XMLSchema-instance"
WFS_MEDIA_TYPE = "application/xml"
GEOJSON_MEDIA_TYPE = "application/geo+json"
_WORLD_BBOX = (-180.0, -90.0, 180.0, 90.0)
WFS_SUPPORTED_VERSIONS = ("2.0.0", "1.1.0")
_DEFAULT_WFS_VERSION = "2.0.0"
_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$", re.ASCII)
_WGS84_LONLAT_CRS = frozenset({"EPSG:4326", "CRS:84"})
_WGS84_LATLON_CRS = frozenset({"URN:OGC:DEF:CRS:EPSG::4326", "URN:OGC:DEF:CRS:EPSG:6.6:4326"})


def _q(namespace: str, tag: str) -> str:
    """构造指定 OGC 命名空间下的限定标签名。"""

    return f"{{{namespace}}}{tag}"


def _add(parent: etree._Element, namespace: str, tag: str) -> etree._Element:
    """追加指定命名空间的子元素。"""

    return etree.SubElement(parent, _q(namespace, tag))


def _text(parent: etree._Element, namespace: str, tag: str, value: Any) -> etree._Element:
    """追加带文本内容的子元素。"""

    element = _add(parent, namespace, tag)
    element.text = str(value)
    return element


def _add_operation(
    operations: etree._Element,
    name: str,
    endpoint: str,
    *,
    output_format: str | None = None,
    ows_namespace: str = OWS_NAMESPACE,
) -> None:
    """向 OWS OperationsMetadata 追加一个 GET 操作及其可选输出格式声明。"""

    operation = _add(operations, ows_namespace, "Operation")
    operation.set("name", name)
    dcp = _add(operation, ows_namespace, "DCP")
    http = _add(dcp, ows_namespace, "HTTP")
    get = _add(http, ows_namespace, "Get")
    get.set(_q(XLINK_NAMESPACE, "href"), endpoint)
    if output_format is not None:
        parameter = _add(operation, ows_namespace, "Parameter")
        parameter.set("name", "outputFormat")
        allowed = _add(parameter, ows_namespace, "AllowedValues")
        _text(allowed, ows_namespace, "Value", output_format)


def _feature_type_bbox(layer: LayerRecord) -> tuple[float, float, float, float]:
    """把图层 bbox 夹到 WGS84 合法范围；缺失或退化时回退全球范围。"""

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


def _build_wfs_110_capabilities(settings: Any, layers: list[LayerRecord], endpoint: str) -> bytes:
    """构建 WFS 1.1.0 Capabilities XML（WFS 1.1.0 / OWS 1.0 命名空间与 DefaultSRS）。"""

    root = etree.Element(
        _q(WFS110_NAMESPACE, "WFS_Capabilities"),
        nsmap={
            "wfs": WFS110_NAMESPACE,
            "ows": OWS100_NAMESPACE,
            "xlink": XLINK_NAMESPACE,
            "xsi": XSI_NAMESPACE,
        },
    )
    root.set("version", "1.1.0")
    root.set(
        _q(XSI_NAMESPACE, "schemaLocation"),
        f"{WFS110_NAMESPACE} http://schemas.opengis.net/wfs/1.1.0/wfs.xsd",
    )

    identification = _add(root, OWS100_NAMESPACE, "ServiceIdentification")
    _text(identification, OWS100_NAMESPACE, "Title", settings.service_title)
    if settings.service_abstract:
        _text(identification, OWS100_NAMESPACE, "Abstract", settings.service_abstract)
    _text(identification, OWS100_NAMESPACE, "ServiceType", "WFS")
    _text(identification, OWS100_NAMESPACE, "ServiceTypeVersion", "1.1.0")
    _text(identification, OWS100_NAMESPACE, "Fees", "NONE")
    _text(identification, OWS100_NAMESPACE, "AccessConstraints", "NONE")

    provider = _add(root, OWS100_NAMESPACE, "ServiceProvider")
    _text(provider, OWS100_NAMESPACE, "ProviderName", settings.service_title)
    _add(provider, OWS100_NAMESPACE, "ServiceContact")

    operations = _add(root, OWS100_NAMESPACE, "OperationsMetadata")
    _add_operation(operations, "GetCapabilities", endpoint, ows_namespace=OWS100_NAMESPACE)
    _add_operation(
        operations,
        "GetFeature",
        endpoint,
        output_format=GEOJSON_MEDIA_TYPE,
        ows_namespace=OWS100_NAMESPACE,
    )

    type_list = _add(root, WFS110_NAMESPACE, "FeatureTypeList")
    for layer in layers:
        feature_type = _add(type_list, WFS110_NAMESPACE, "FeatureType")
        _text(feature_type, WFS110_NAMESPACE, "Name", layer.slug)
        _text(feature_type, WFS110_NAMESPACE, "Title", layer.name)
        _text(
            feature_type,
            WFS110_NAMESPACE,
            "DefaultSRS",
            "urn:ogc:def:crs:EPSG::4326",
        )
        formats = _add(feature_type, WFS110_NAMESPACE, "OutputFormats")
        _text(formats, WFS110_NAMESPACE, "Format", GEOJSON_MEDIA_TYPE)
        west, south, east, north = _feature_type_bbox(layer)
        bbox = _add(feature_type, OWS100_NAMESPACE, "WGS84BoundingBox")
        _text(bbox, OWS100_NAMESPACE, "LowerCorner", f"{west:.8f} {south:.8f}")
        _text(bbox, OWS100_NAMESPACE, "UpperCorner", f"{east:.8f} {north:.8f}")

    return xml_bytes(root, pretty=True)


def build_wfs_capabilities(
    settings: Any,
    layers: list[LayerRecord],
    endpoint: str,
    version: str = _DEFAULT_WFS_VERSION,
) -> bytes:
    """基于已发布矢量图层构建对应版本的 WFS Capabilities XML（2.0.0 / 1.1.0）。"""

    if version == "1.1.0":
        return _build_wfs_110_capabilities(settings, layers, endpoint)
    if version != "2.0.0":
        raise ValueError(f"不支持的 WFS Capabilities 版本: {version!r}")

    root = etree.Element(
        _q(WFS_NAMESPACE, "WFS_Capabilities"),
        nsmap={
            "wfs": WFS_NAMESPACE,
            "ows": OWS_NAMESPACE,
            "fes": FES_NAMESPACE,
            "xlink": XLINK_NAMESPACE,
            "xsi": XSI_NAMESPACE,
        },
    )
    root.set("version", "2.0.0")
    root.set(
        _q(XSI_NAMESPACE, "schemaLocation"),
        f"{WFS_NAMESPACE} http://schemas.opengis.net/wfs/2.0/wfs.xsd",
    )

    identification = _add(root, OWS_NAMESPACE, "ServiceIdentification")
    _text(identification, OWS_NAMESPACE, "Title", settings.service_title)
    if settings.service_abstract:
        _text(identification, OWS_NAMESPACE, "Abstract", settings.service_abstract)
    _text(identification, OWS_NAMESPACE, "ServiceType", "WFS")
    _text(identification, OWS_NAMESPACE, "ServiceTypeVersion", "2.0.0")
    _text(identification, OWS_NAMESPACE, "Fees", "NONE")
    _text(identification, OWS_NAMESPACE, "AccessConstraints", "NONE")

    provider = _add(root, OWS_NAMESPACE, "ServiceProvider")
    _text(provider, OWS_NAMESPACE, "ProviderName", settings.service_title)
    _add(provider, OWS_NAMESPACE, "ServiceContact")

    operations = _add(root, OWS_NAMESPACE, "OperationsMetadata")
    _add_operation(operations, "GetCapabilities", endpoint)
    _add_operation(operations, "GetFeature", endpoint, output_format=GEOJSON_MEDIA_TYPE)

    type_list = _add(root, WFS_NAMESPACE, "FeatureTypeList")
    for layer in layers:
        feature_type = _add(type_list, WFS_NAMESPACE, "FeatureType")
        _text(feature_type, WFS_NAMESPACE, "Name", layer.slug)
        _text(feature_type, WFS_NAMESPACE, "Title", layer.name)
        _text(
            feature_type,
            WFS_NAMESPACE,
            "DefaultCRS",
            "urn:ogc:def:crs:EPSG::4326",
        )
        formats = _add(feature_type, WFS_NAMESPACE, "OutputFormats")
        _text(formats, WFS_NAMESPACE, "Format", GEOJSON_MEDIA_TYPE)
        west, south, east, north = _feature_type_bbox(layer)
        bbox = _add(feature_type, OWS_NAMESPACE, "WGS84BoundingBox")
        _text(bbox, OWS_NAMESPACE, "LowerCorner", f"{west:.8f} {south:.8f}")
        _text(bbox, OWS_NAMESPACE, "UpperCorner", f"{east:.8f} {north:.8f}")

    return xml_bytes(root, pretty=True)


def build_wfs_exception(code: str | None, message: str, locator: str | None = None) -> bytes:
    """构建 OWS 1.1 ExceptionReport XML（WFS 2.0 异常报文）。"""

    root = etree.Element(_q(OWS_NAMESPACE, "ExceptionReport"), nsmap={"ows": OWS_NAMESPACE})
    root.set("version", "1.1.0")
    exception = _add(root, OWS_NAMESPACE, "Exception")
    exception.set("exceptionCode", code or "NoApplicableCode")
    if locator:
        exception.set("locator", locator)
    _text(exception, OWS_NAMESPACE, "ExceptionText", message)
    return xml_bytes(root)


def _parse_bbox(
    raw: str | None, srsname: str | None = None
) -> tuple[float, float, float, float] | None:
    """解析 WFS BBOX 并返回 ``(min_lon, min_lat, max_lon, max_lat)``。

    缺省 CRS 或 ``EPSG:4326``/``CRS:84`` 令牌按经度、纬度顺序解释；显式
    ``urn:ogc:def:crs:EPSG::4326``（WFS 2.0 EPSG:4326 官方轴序）按纬度、经度解释。
    WFS 1.1.0 传入 ``srsname`` 时，即使 BBOX 只有 4 个数值，也按其 SRS 轴序归一化。
    """

    if raw is None or not raw.strip():
        return None
    tokens = [token.strip() for token in raw.split(",")]
    if len(tokens) not in (4, 5):
        raise BadRequestError("BBOX 必须为 4 个数值加可选的 CRS", locator="BBOX")
    srs_lat_first: bool | None = None
    if srsname is not None and srsname.strip():
        srs_token = srsname.strip().upper()
        if srs_token in _WGS84_LATLON_CRS:
            srs_lat_first = True
        elif srs_token in _WGS84_LONLAT_CRS:
            srs_lat_first = False
        else:
            raise BadRequestError("WFS BBOX 仅支持 WGS84 经纬度坐标", locator="BBOX")
    bbox_lat_first: bool | None = None
    if len(tokens) == 5:
        crs_token = tokens[4].upper()
        if crs_token in _WGS84_LATLON_CRS:
            bbox_lat_first = True
        elif crs_token not in _WGS84_LONLAT_CRS:
            raise BadRequestError("WFS BBOX 仅支持 WGS84 经纬度坐标", locator="BBOX")
        else:
            bbox_lat_first = False
    lat_first = (
        srs_lat_first
        if srs_lat_first is not None
        else (bbox_lat_first if bbox_lat_first is not None else False)
    )
    values: list[float] = []
    for token in tokens[:4]:
        if not _NUMBER_RE.fullmatch(token):
            raise BadRequestError("BBOX 包含非法数值", locator="BBOX")
        try:
            number = float(token)
        except (ValueError, OverflowError) as exc:
            raise BadRequestError("BBOX 数值无法解析", locator="BBOX") from exc
        if not math.isfinite(number):
            raise BadRequestError("BBOX 数值必须有限", locator="BBOX")
        values.append(number)
    first_a, first_b, second_a, second_b = values
    if lat_first:
        miny, minx, maxy, maxx = first_a, first_b, second_a, second_b
    else:
        minx, miny, maxx, maxy = first_a, first_b, second_a, second_b
    if not (-180.0 <= minx < maxx <= 180.0):
        raise BadRequestError("BBOX 经度范围非法或反转", locator="BBOX")
    if not (-90.0 <= miny < maxy <= 90.0):
        raise BadRequestError("BBOX 纬度范围非法或反转", locator="BBOX")
    return (minx, miny, maxx, maxy)


def _parse_wfs_version(raw: str | None) -> str:
    """解析 WFS VERSION；缺省 2.0.0，仅接受 2.0.0 / 1.1.0。"""

    version = (raw or "").strip()
    if not version:
        return _DEFAULT_WFS_VERSION
    if version not in WFS_SUPPORTED_VERSIONS:
        raise BadRequestError("仅支持 WFS 2.0.0 与 1.1.0", locator="VERSION")
    return version


async def _handle_capabilities(
    container: Any, request: Request, version: str = _DEFAULT_WFS_VERSION
) -> Response:
    """列出当前 ``enabled=true`` 且数据集 ready 的矢量图层，并按版本输出 Capabilities。"""

    set_endpoint_context("wfs_getcapabilities")
    set_layer_context(None)
    settings = container.settings
    layers = [layer for layer in await container.catalog.list_layers() if layer.is_vector]
    endpoint = ogc_endpoint_url(request, settings, "wfs")
    return xml_response(build_wfs_capabilities(settings, layers, endpoint, version), WFS_MEDIA_TYPE)


async def _handle_get_feature(
    container: Any, params: dict[str, str], version: str = _DEFAULT_WFS_VERSION
) -> Response:
    """按 WFS 2.0.0 / 1.1.0 的 KVP 参数读取单个已发布矢量图层的 GeoJSON。"""

    set_endpoint_context("wfs_getfeature")
    settings = container.settings
    if version == "1.1.0":
        primary_type_param, alias_type_param = "typename", "typenames"
    else:
        primary_type_param, alias_type_param = "typenames", "typename"
    type_locator = primary_type_param.upper()
    raw_typenames = params.get(primary_type_param, "").strip()
    if not raw_typenames:
        raw_typenames = params.get(alias_type_param, "").strip()
    if not raw_typenames:
        raise BadRequestError(f"缺少参数 {type_locator}", locator=type_locator)
    typenames = [name.strip() for name in raw_typenames.split(",")]
    if any(not name for name in typenames):
        raise BadRequestError(f"{type_locator} 包含空名称", locator=type_locator)
    if len(typenames) != 1:
        raise BadRequestError(f"{type_locator} 每次仅支持单个要素类型", locator=type_locator)
    slug = typenames[0]
    set_layer_context(slug)

    if version == "1.1.0":
        primary_count_param, alias_count_param = "maxfeatures", "count"
    else:
        primary_count_param, alias_count_param = "count", "maxfeatures"
    count_param = (
        primary_count_param
        if primary_count_param in params
        else (alias_count_param if alias_count_param in params else None)
    )
    if count_param is not None:
        # 超限夹紧到上限（非安全边界偏差不报 400）；负数/非整数格式仍拒绝。
        count = min(
            parse_uint(params.get(count_param), count_param.upper()),
            settings.max_wfs_features,
        )
    else:
        count = min(settings.wfs_default_count, settings.max_wfs_features)
    start_index = (
        parse_uint(
            params.get("startindex"),
            "STARTINDEX",
            max_value=9_223_372_036_854_775_807,
        )
        if "startindex" in params
        else 0
    )
    if version == "1.1.0":
        bbox = _parse_bbox(params.get("bbox"), srsname=params.get("srsname"))
    else:
        bbox = _parse_bbox(params.get("bbox"))

    layer = await container.catalog.get_layer(slug)
    if layer is None:
        raise LayerNotFoundError(f"要素类型不存在或尚未就绪: {slug}", locator=type_locator)
    if not layer.is_vector:
        raise BadRequestError("目标图层不是可查询的矢量图层", locator=type_locator)
    if container.repo is None:
        raise UpstreamServiceError("只读地理数据库不可用")
    records = await container.repo.query_features(
        layer, count=count, start_index=start_index, bbox_wgs84=bbox
    )
    features = [record.to_geojson() for record in records]
    return JSONResponse(
        content={
            "type": "FeatureCollection",
            "features": features,
            "numberReturned": len(features),
        },
        media_type=GEOJSON_MEDIA_TYPE,
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/wfs",
    name="wfs",
    summary="WFS 2.0.0 / 1.1.0 只读：GetCapabilities / GetFeature (GeoJSON)",
    response_class=Response,
)
async def wfs_endpoint(request: Request) -> Response:
    """WFS 2.0.0 / 1.1.0 KVP 入口；参数名大小写不敏感，仅接受 GET。"""

    set_endpoint_context("wfs")
    set_layer_context(None)
    container = request.app.state.container
    params = case_insensitive_query(request)
    service = params.get("service", "").strip().upper()
    if service and service != "WFS":
        raise BadRequestError("SERVICE 必须为 WFS", locator="SERVICE")
    version = _parse_wfs_version(params.get("version"))
    operation = params.get("request", "").strip().upper()
    if not operation:
        raise BadRequestError("缺少 REQUEST 参数", locator="REQUEST")
    if operation == "GETCAPABILITIES":
        return await _handle_capabilities(container, request, version)
    if operation == "GETFEATURE":
        return await _handle_get_feature(container, params, version)
    raise BadRequestError(
        f"不支持的 WFS REQUEST: {operation}",
        locator="REQUEST",
        code="OPERATION_NOT_SUPPORTED",
        ogc_code="OperationNotSupported",
    )
