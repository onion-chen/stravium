"""MVT 矢量瓦片：``GET /mvt/{slug}/{z}/{x}/{y}.pbf``。

通过只读 PostGIS 白名单表执行 ``ST_TileEnvelope`` + ``ST_AsMVTGeom`` + ``ST_AsMVT``
生成 Mapbox Vector Tile；支持 gzip、ETag/304、``?v=`` 版本化缓存与空瓦片 204。
"""

from __future__ import annotations

import gzip
import hashlib
from typing import Any

from fastapi import APIRouter, Request
from starlette.responses import Response

from gis_map_server.api.common import (
    cache_control_for,
    parse_style_version,
    parse_uint,
)
from gis_map_server.errors import (
    BadRequestError,
    LayerNotFoundError,
    UpstreamServiceError,
)
from gis_map_server.logging_setup import set_endpoint_context, set_layer_context

router = APIRouter(prefix="/mvt", tags=["mvt"])

MVT_MEDIA_TYPE = "application/vnd.mapbox-vector-tile"


def _etag_for(payload: bytes) -> str:
    """根据实际响应载荷生成强 ETag（gzip 与明文载荷自然得到不同 ETag）。"""

    return '"' + hashlib.sha256(payload).hexdigest()[:32] + '"'


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    """基础 If-None-Match 匹配：支持逗号列表、通配符与弱前缀。"""

    if not if_none_match:
        return False
    for raw_token in if_none_match.split(","):
        token = raw_token.strip()
        if token == "*":
            return True
        if token.startswith("W/"):
            token = token[2:].strip()
        if token == etag:
            return True
    return False


def _accepts_gzip(header: str | None) -> bool:
    """解析 Accept-Encoding 中是否接受 gzip（尊重显式 q=0）。"""

    if not header:
        return False
    for part in header.split(","):
        encoding, _, params = part.strip().partition(";")
        if encoding.strip().lower() not in {"gzip", "*"}:
            continue
        quality = 1.0
        for param in params.split(";"):
            key, _, value = param.strip().partition("=")
            if key.strip().lower() == "q":
                try:
                    quality = float(value)
                except ValueError:
                    quality = 0.0
        if quality > 0:
            return True
    return False


async def _query_tile(container: Any, layer: Any, z: int, x: int, y: int) -> bytes:
    """调用仓储 MVT 查询（兼容 query_mvt_tile / query_mvt 两种命名）。"""

    repo = container.repo
    if repo is None:
        raise UpstreamServiceError("只读地理数据库不可用")
    query = getattr(repo, "query_mvt_tile", None) or getattr(repo, "query_mvt", None)
    if query is None:
        raise UpstreamServiceError("MVT 查询不可用")
    return await query(layer, z, x, y)


@router.head(
    "/{slug}/{z}/{x}/{y}.pbf",
    name="mvt_tile_head",
    include_in_schema=False,
    response_class=Response,
)
@router.get(
    "/{slug}/{z}/{x}/{y}.pbf",
    name="mvt_tile",
    summary="读取 MVT 矢量瓦片（PostGIS ST_AsMVT）",
    response_class=Response,
)
async def mvt_tile(slug: str, z: str, x: str, y: str, request: Request) -> Response:
    """校验图层、坐标与版本后返回 MVT 瓦片（支持 gzip 与条件请求）。"""

    container = request.app.state.container
    settings = container.settings
    set_endpoint_context("mvt_tile")
    set_layer_context(slug)
    z_value = parse_uint(z, "z", max_value=settings.max_tile_zoom)
    x_value = parse_uint(x, "x")
    y_value = parse_uint(y, "y")
    if x_value >= (1 << z_value):
        raise BadRequestError("瓦片 x 坐标超出 z 级范围", locator="x")
    if y_value >= (1 << z_value):
        raise BadRequestError("瓦片 y 坐标超出 z 级范围", locator="y")

    version_hint = parse_style_version(request.query_params.get("v"))
    layer = await container.catalog.get_layer(slug, version_hint=version_hint)
    if layer is None or not layer.is_publishable or not layer.is_mvt or not layer.is_vector:
        raise LayerNotFoundError("MVT 图层不存在或尚未就绪")

    raw = bytes(await _query_tile(container, layer, z_value, x_value, y_value))
    cache_control = cache_control_for(version_hint, layer.style_version)
    headers: dict[str, str] = {
        "Cache-Control": cache_control,
        "Vary": "Accept-Encoding",
        "X-Content-Type-Options": "nosniff",
    }
    if not raw:
        etag = _etag_for(b"")
        headers["ETag"] = etag
        headers["Content-Type"] = MVT_MEDIA_TYPE
        if _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        return Response(status_code=204, headers=headers)

    use_gzip = _accepts_gzip(request.headers.get("accept-encoding"))
    payload = gzip.compress(raw, mtime=0) if use_gzip else raw
    if use_gzip:
        headers["Content-Encoding"] = "gzip"
    etag = _etag_for(payload)
    headers["ETag"] = etag
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    if request.method.upper() == "HEAD":
        headers["Content-Type"] = MVT_MEDIA_TYPE
        headers["Content-Length"] = str(len(payload))
        return Response(status_code=200, headers=headers)
    return Response(content=payload, media_type=MVT_MEDIA_TYPE, headers=headers)
