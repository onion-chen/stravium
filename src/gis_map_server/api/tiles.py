"""XYZ / WMTS 风格栅格瓦片端点：渲染 PNG、预切片影像直出、``?v=`` 缓存与可选 S3 二级缓存。

路由：``GET/HEAD /tiles/{slug}/{z}/{x}/{y}.{ext}``。仅 ``service_type='wms_wmts'`` 的
可发布图层可被服务（其它服务类型返回 404 ``LAYER_NOT_FOUND``）。

渲染分支（非预切片图层）
------------------------
``ext`` 必须严格为小写 ``png``；其它扩展名返回 400 ``INVALID_PARAMETER``
（``locator='ext'``）。``@2x`` 仅在该分支生效（Mapnik 渲染 512×512 PNG；无 S3 二级缓存
时绕过瓦片缓存）。坐标/缩放越出图层发布范围时保持既有透明 PNG（200）语义，不触发渲染。
其它行为（内容 ETag、条件请求 304、陈旧版本 404、指标）保持既有语义。

预切片直出分支（``layer.is_pretiled_imagery``）
----------------------------------------------
判定条件：``category == 'imagery'`` 且 ``artifact_key`` 以 ``tiles/`` 开头。本分支不读取
``style_key``、不调用 Mapnik、不读写 S3 二级瓦片缓存，直接从 ``S3_COG_BUCKET`` 流式读取
``{artifact_key}/{z}/{x}/{y}.{ext}``：

* 请求扩展名白名单：仅小写 ``png`` / ``webp`` / ``jpg``，其它扩展名（含 ``jpeg``、
  ``gif`` 与大写）在访问对象存储前即返回 400 ``INVALID_PARAMETER``。响应 MIME 以实际
  命中对象的扩展名为准（``png``→``image/png``、``webp``→``image/webp``、
  ``jpg``/``jpeg``→``image/jpeg``），不信任对象元数据里的 Content-Type。
* ``artifact_key`` 经 :func:`validate_artifact_prefix` 校验并规范化（允许末尾 ``/``，但
  规范化后必须以 ``tiles/`` 开头）；缺失或含 ``..``、``%``、反斜杠、控制字符、空段、
  前导 ``/``、``/vsi`` 等非法路径时按不可用图层返回 404 ``LAYER_NOT_FOUND``（与
  ``/3dtiles``、``/models`` 的 artifact 校验语义一致），不访问对象存储。
* 缩放级别不在 ``[min_zoom, max_zoom]`` 或 x/y 超出 ``[0, 2**z - 1]`` 时返回 404
  ``TILE_NOT_FOUND``：预切片不做透明瓦片兜底，也不访问对象存储。
* 预切片产物只含 ``{z}/{x}/{y}.{ext}`` 单倍率文件，暂不支持 ``@2x``；预切片图层的
  ``@2x`` 请求返回 400 ``INVALID_PARAMETER``（``locator='y'``），避免把 1x 对象误当 2x
  返回。
* 格式解析与回退：合法元数据声明（``meta_json['tileFormat']`` 优先，缺失/非法时兼容取
  ``meta_json['format']``；值忽略空白/前导点/大小写）是预切片图层的权威主格式，候选对象 Key 顺序
  为“元数据格式 → URL 请求扩展名”，并去除重复别名（例如元数据 ``webp`` + 请求 ``png``
  只先读 ``.webp``；元数据 ``jpeg`` 依次尝试 ``.jpeg``、``.jpg``，且与请求 ``jpg`` 去重）。
  仅当当前候选对象不存在（S3 404）时才尝试下一个候选；全部不存在返回 404
  ``TILE_NOT_FOUND``；对象存储故障（503 ``UPSTREAM_UNAVAILABLE``）不触发回退。元数据
  缺失或无合法格式时仅尝试请求的扩展名。控制面/前端仍可发 ``.png`` URL：元数据为
  ``webp``/``jpg`` 时直接命中对应对象（仅一次 S3 读取），元数据过期时再回退到请求的
  ``.png``。
* 缓存与条件请求：``?v=`` 与 ``style_version`` 一致 -> ``immutable``；不一致 -> 404
  ``STYLE_VERSION_UNAVAILABLE``；缺省 -> 短缓存。透传 S3 对象 ETag，并对 GET/HEAD 按
  ``If-None-Match`` 返回无正文 304（``stream_object_response(..., allow_not_modified=True)``）。
CORS 由全局中间件处理（暴露 ETag/Content-Length 等）。
* 指标：图层解析为预切片之后的所有响应/错误（含 304、400、404、503）以
  ``cache_status='bypass'`` 记录 ``gis_tile_requests_total``；图层解析前的参数/版本错误
  沿用 ``cache_status='none'``。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from io import BytesIO
from typing import Any

from fastapi import APIRouter, Request
from PIL import Image
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from gis_map_server.api.common import (
    IMMUTABLE_CACHE_CONTROL,
    SHORT_CACHE_CONTROL,
    cache_control_for,
    parse_style_version,
    parse_uint,
)
from gis_map_server.api.objects import stream_object_response, validate_artifact_prefix
from gis_map_server.errors import (
    AppError,
    BadRequestError,
    LayerNotFoundError,
    MapRenderError,
    NotFoundError,
    StyleVersionUnavailableError,
    TileNotFoundError,
)
from gis_map_server.logging_setup import get_logger, set_endpoint_context, set_layer_context
from gis_map_server.models import LayerRecord
from gis_map_server.render.projection import TileOutOfRangeError, validate_tile_coords
from gis_map_server.storage.s3_client import StorageError

logger = get_logger(__name__)

router = APIRouter(prefix="/tiles", tags=["tiles"])

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_TRANSPARENT_PNG_CACHE: dict[int, bytes] = {}

_WMS_SERVICE_TYPE = "wms_wmts"
_REQUEST_TILE_EXTENSIONS = frozenset({"png", "webp", "jpg"})
_TILE_MIME_TYPES: dict[str, str] = {
    "png": "image/png",
    "webp": "image/webp",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
}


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


def _is_wms_layer(layer: LayerRecord) -> bool:
    """栅格瓦片端点仅服务 ``service_type='wms_wmts'`` 的图层。"""

    return str(layer.service_type or "").strip().lower() == _WMS_SERVICE_TYPE


def _metadata_tile_extensions(meta_json: Any) -> tuple[str, ...]:
    """解析预切片元数据声明的格式，返回优先探测的对象扩展名（按序）。

    优先取 ``tileFormat``，缺失/非字符串/不在受支持白名单内时兼容取 ``format``。
    值忽略首尾空白、前导点与大小写：``png``/``webp``/``jpg`` 返回自身；``jpeg`` 依次返回
    ``jpeg``、``jpg``（源产物可能保留任一种后缀）；没有可用声明时返回空元组。
    """

    if not isinstance(meta_json, Mapping):
        return ()
    for field_name in ("tileFormat", "format"):
        raw = meta_json.get(field_name)
        if not isinstance(raw, str):
            continue
        token = raw.strip().lower().lstrip(".")
        if token in ("png", "webp", "jpg"):
            return (token,)
        if token == "jpeg":
            return ("jpeg", "jpg")
    return ()


async def _serve_pretiled_tile(
    request: Request,
    *,
    container: Any,
    layer: LayerRecord,
    z: int,
    x: int,
    y: int,
    scale: int,
    ext: str,
    version_hint: int | None,
    cache_status: str,
) -> Response:
    """从固定 ``S3_COG_BUCKET`` 直读预切片对象；元数据格式优先，缺失时回退到请求扩展名。"""

    if scale != 1:
        raise BadRequestError("预切片图层不支持 @2x 瓦片倍率", locator="y")

    prefix = validate_artifact_prefix(layer.artifact_key)
    if prefix is None or not prefix.startswith("tiles/"):
        raise LayerNotFoundError()
    try:
        validate_tile_coords(z, x, y, min_zoom=layer.min_zoom, max_zoom=layer.max_zoom)
    except TileOutOfRangeError as exc:
        raise TileNotFoundError() from exc

    settings = container.settings
    cache_control = cache_control_for(version_hint, layer.style_version)
    candidates = list(_metadata_tile_extensions(layer.meta_json))
    if ext not in candidates:
        candidates.append(ext)

    response: Response | None = None
    for index, candidate_ext in enumerate(candidates):
        if index > 0:
            logger.info(
                "tile_pretiled_format_fallback",
                layer=layer.slug,
                z=z,
                x=x,
                y=y,
                requested_ext=ext,
                fallback_ext=candidate_ext,
            )
        object_key = f"{prefix}/{z}/{x}/{y}.{candidate_ext}"
        try:
            response = await stream_object_response(
                request,
                container.storage,
                settings.s3_cog_bucket,
                object_key,
                content_type_resolver=lambda stored, served_ext=candidate_ext: _TILE_MIME_TYPES[
                    served_ext
                ],
                cache_control=cache_control,
                allow_not_modified=True,
            )
        except NotFoundError:
            continue
        break

    if response is None:
        raise TileNotFoundError()

    container.metrics.tile_requests.labels(
        endpoint="tiles",
        cache_status=cache_status,
        http_status=str(response.status_code),
    ).inc()
    return response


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


@router.head(
    "/{slug}/{z}/{x}/{y}.{ext}",
    name="tiles_head",
    include_in_schema=False,
    response_class=Response,
)
@router.get(
    "/{slug}/{z}/{x}/{y}.{ext}",
    name="tiles",
    summary="渲染 XYZ/WMTS 栅格瓦片（256×256 或 @2x 512×512）或直出预切片瓦片",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
)
async def get_tile(slug: str, z: str, x: str, y: str, ext: str, request: Request) -> Response:
    """返回指定图层的 Web Mercator 瓦片：渲染 PNG 或预切片对象直出。"""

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
        if ext not in _REQUEST_TILE_EXTENSIONS:
            raise BadRequestError("瓦片扩展名仅支持 png / webp / jpg", locator="ext")

        version_hint = parse_style_version(request.query_params.get("v"))
        layer = await container.catalog.get_layer(slug, version_hint=version_hint)
        if layer is None or not _is_wms_layer(layer):
            raise LayerNotFoundError()
        if version_hint is not None and version_hint != layer.style_version:
            raise StyleVersionUnavailableError()

        if layer.is_pretiled_imagery:
            cache_status = "bypass"
            return await _serve_pretiled_tile(
                request,
                container=container,
                layer=layer,
                z=z_value,
                x=x_value,
                y=y_value,
                scale=scale,
                ext=ext,
                version_hint=version_hint,
                cache_status=cache_status,
            )

        if ext != "png":
            raise BadRequestError("非预切片图层的瓦片扩展名仅支持 png", locator="ext")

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
