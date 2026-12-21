"""XYZ / WMTS 风格栅格瓦片端点，支持 ``?v=`` 不可变缓存、``@2x`` 与可选 S3 二级缓存。"""

from __future__ import annotations

import hashlib
from io import BytesIO
from typing import Any

from fastapi import APIRouter, Request
from PIL import Image
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from gis_map_server.api.common import (
    IMMUTABLE_CACHE_CONTROL,
    SHORT_CACHE_CONTROL,
    parse_style_version,
    parse_uint,
)
from gis_map_server.errors import (
    AppError,
    BadRequestError,
    LayerNotFoundError,
    MapRenderError,
    StyleVersionUnavailableError,
)
from gis_map_server.logging_setup import get_logger, set_endpoint_context, set_layer_context
from gis_map_server.render.projection import TileOutOfRangeError, validate_tile_coords
from gis_map_server.storage.s3_client import StorageError

logger = get_logger(__name__)

router = APIRouter(prefix="/tiles", tags=["tiles"])

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_TRANSPARENT_PNG_CACHE: dict[int, bytes] = {}


def _parse_y(raw_y: str) -> tuple[int, int]:
    """解析 ``{y}`` 或 ``{y}@2x``，返回 ``(y, scale)``；仅允许 1x 与 2x。"""

    if "@" in raw_y:
        if not raw_y.endswith("@2x"):
            raise BadRequestError("瓦片倍率仅支持路径后缀 @2x", locator="y")
        y_text = raw_y[: -len("@2x")]
        if not y_text:
            raise BadRequestError("瓦片 y 坐标缺失", locator="y")
        return parse_uint(y_text, "y"), 2
    return parse_uint(raw_y, "y"), 1


def _is_png(payload: Any) -> bool:
    """用 PNG 魔数校验 S3 缓存对象，避免把损坏或被替换的对象直接回传给客户端。"""

    return (
        isinstance(payload, (bytes, bytearray, memoryview))
        and bytes(payload[: len(_PNG_SIGNATURE)]) == _PNG_SIGNATURE
    )


def _etag_for(png: bytes) -> str:
    """根据 PNG 内容生成强 ETag；1x/2x 与不同样式版本的内容自然得到不同 ETag。"""

    return '"' + hashlib.sha256(png).hexdigest()[:32] + '"'


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    """实现基础 If-None-Match 匹配，支持逗号列表、通配符与弱校验前缀。"""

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


def _transparent_png(scale: int) -> bytes:
    """生成（并按倍率缓存）无数据范围的透明 RGBA PNG，避免 404 与无谓渲染。"""

    cached = _TRANSPARENT_PNG_CACHE.get(scale)
    if cached is not None:
        return cached
    size = 256 * scale
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    png = buffer.getvalue()
    _TRANSPARENT_PNG_CACHE[scale] = png
    return png


def _tile_response(
    png: bytes,
    *,
    version_hint: int | None,
    cache_status: str,
    request: Request,
    metrics: Any,
) -> Response:
    """为真实渲染/缓存瓦片与透明空瓦片统一设置缓存头、ETag 与请求指标。"""

    headers = {
        "Cache-Control": (
            IMMUTABLE_CACHE_CONTROL if version_hint is not None else SHORT_CACHE_CONTROL
        ),
        "ETag": _etag_for(png),
    }
    if _etag_matches(request.headers.get("if-none-match"), headers["ETag"]):
        metrics.tile_requests.labels(
            endpoint="tiles", cache_status=cache_status, http_status="304"
        ).inc()
        return Response(status_code=304, headers=headers)
    metrics.tile_requests.labels(
        endpoint="tiles", cache_status=cache_status, http_status="200"
    ).inc()
    return Response(content=png, media_type="image/png", headers=headers)


@router.get(
    "/{slug}/{z}/{x}/{y}.png",
    name="tiles",
    summary="渲染 XYZ/WMTS 栅格瓦片（256×256 或 @2x 512×512）",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
)
async def get_tile(slug: str, z: str, x: str, y: str, request: Request) -> Response:
    """渲染指定图层的单个 Web Mercator PNG 瓦片，并记录请求指标与结构化上下文。"""

    container = request.app.state.container
    settings = container.settings
    metrics = container.metrics
    set_endpoint_context("tiles")
    set_layer_context(slug)
    cache_status = "none"
    try:
        z_value = parse_uint(z, "z", max_value=settings.max_tile_zoom)
        x_value = parse_uint(x, "x")
        y_value, scale = _parse_y(y)

        version_hint = parse_style_version(request.query_params.get("v"))
        layer = await container.catalog.get_layer(slug, version_hint=version_hint)
        if layer is None:
            raise LayerNotFoundError()
        if version_hint is not None and version_hint != layer.style_version:
            raise StyleVersionUnavailableError()
        try:
            validate_tile_coords(
                z_value,
                x_value,
                y_value,
                min_zoom=layer.min_zoom,
                max_zoom=layer.max_zoom,
            )
        except TileOutOfRangeError:
            # 图层存在且版本有效，只是请求坐标/缩放不在其数据发布范围内：
            # 返回透明 PNG（200）而不是 404，前端无需按错误提示处理空白瓦片。
            png = _transparent_png(scale)
            return _tile_response(
                png,
                version_hint=version_hint,
                cache_status=cache_status,
                request=request,
                metrics=metrics,
            )

        png: bytes | None = None
        use_s3_cache = (
            settings.tile_cache_backend == "s3" and scale == 1 and container.storage is not None
        )
        if use_s3_cache:
            cache_status = "s3_miss"
            try:
                cached = await run_in_threadpool(
                    container.storage.get_tile,
                    layer.id,
                    layer.style_version,
                    z_value,
                    x_value,
                    y_value,
                )
            except StorageError as exc:
                logger.warning(
                    "tile_cache_read_failed",
                    layer=slug,
                    z=z_value,
                    x=x_value,
                    y=y_value,
                    error_type=type(exc).__name__,
                )
                cached = None
            if cached is not None:
                if _is_png(cached):
                    png = bytes(cached)
                    cache_status = "s3_hit"
                else:
                    logger.warning(
                        "tile_cache_invalid_object",
                        layer=slug,
                        z=z_value,
                        x=x_value,
                        y=y_value,
                    )
        else:
            cache_status = "bypass"

        if png is None:
            rendered = await run_in_threadpool(
                container.engine.render_tile,
                layer,
                z_value,
                x_value,
                y_value,
                scale=scale,
            )
            if not _is_png(rendered):
                raise MapRenderError("渲染引擎未返回合法 PNG")
            png = bytes(rendered)
            if use_s3_cache:
                try:
                    await run_in_threadpool(
                        container.storage.put_tile,
                        layer.id,
                        layer.style_version,
                        z_value,
                        x_value,
                        y_value,
                        png,
                    )
                except StorageError as exc:
                    logger.warning(
                        "tile_cache_write_failed",
                        layer=slug,
                        z=z_value,
                        x=x_value,
                        y=y_value,
                        error_type=type(exc).__name__,
                    )

        return _tile_response(
            png,
            version_hint=version_hint,
            cache_status=cache_status,
            request=request,
            metrics=metrics,
        )
    except AppError as exc:
        metrics.tile_requests.labels(
            endpoint="tiles",
            cache_status=cache_status,
            http_status=str(exc.status_code),
        ).inc()
        raise
    except Exception:
        metrics.tile_requests.labels(
            endpoint="tiles", cache_status=cache_status, http_status="500"
        ).inc()
        raise
