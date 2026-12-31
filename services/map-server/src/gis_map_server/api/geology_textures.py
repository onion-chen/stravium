"""地质贴图素材只读分发：``GET/HEAD /styles/geology-textures/{path}``。

控制面把地质贴图上传到固定 ``gis-styles`` 只读桶的 ``geology-textures/`` 前缀下
（``geology-textures/{tenantId}/{id}.{ext}``）。本路由不读取图层元数据，只做严格的
路径/类型白名单校验与流式对象转发：

- 路径安全：先拒绝原始请求路径中的任何 ``%`` 编码（阻断编码/二次编码穿越），再校验
  解码后的相对路径（``..``、绝对路径、反斜杠、空段/``.`` 段、控制字符/NUL、``/vsi``）。
- 类型白名单：仅 ``.png/.webp/.jpg/.jpeg/.svg``（扩展名大小写不敏感）；未知或缺失扩展名
  一律 400 且在访问对象存储前拒绝，避免把 ``gis-styles`` 桶中的样式 XML 等非贴图对象
  当成任意文件分发。
- 缓存语义：贴图没有图层元数据可用于校验 ``?v=`` 是否等于“当前版本”。``?v=`` 仅按
  :func:`parse_style_version` 校验格式并参与 URL 维度缓存隔离，不签发 ``immutable``；
  所有成功响应统一短缓存，并支持 ETag 与 ``If-None-Match`` → 304 再验证，使对象内容
  更新后无需等待一年即可生效。
- 安全响应头：``X-Content-Type-Options: nosniff``；SVG 额外附带限制性 CSP，禁止脚本与
  外部资源加载（允许内联样式与 ``data:`` 内嵌图）。
"""

from __future__ import annotations

import posixpath

from fastapi import APIRouter, Request
from starlette.responses import Response

from gis_map_server.api.common import SHORT_CACHE_CONTROL, parse_style_version
from gis_map_server.api.objects import (
    GEOLOGY_TEXTURE_SUFFIXES,
    mime_type_for_geology_texture,
    stream_object_response,
    validate_object_subpath,
)
from gis_map_server.errors import BadRequestError
from gis_map_server.logging_setup import set_endpoint_context

router = APIRouter(prefix="/styles/geology-textures", tags=["geology-textures"])

_TEXTURE_OBJECT_PREFIX = "geology-textures/"
_SVG_SUFFIX = ".svg"
_SVG_CONTENT_SECURITY_POLICY = (
    "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"
)
_SUPPORTED_SUFFIXES_TEXT = " / ".join(sorted(GEOLOGY_TEXTURE_SUFFIXES))


def _texture_suffix(relative_path: str) -> str:
    """返回小写扩展名（含点）；无扩展名返回空串。"""

    return posixpath.splitext(relative_path)[1].lower()


def _reject_encoded_request_path(request: Request) -> None:
    """拒绝原始请求路径中的任何 ``%`` 编码（含静态路由前缀被编码的情形）。

    比共享的 marker 辅助更严格：不依赖前缀是否按明文出现，只要原始路径（不含查询串）
    含 ``%`` 即拒绝，确保编码/二次编码穿越在校验扩展名与访问存储前就被拦截。
    """

    raw_path = request.scope.get("raw_path")
    if not raw_path:
        return
    raw_text = raw_path.decode("latin-1") if isinstance(raw_path, bytes) else str(raw_path)
    if "%" in raw_text.split("?", 1)[0]:
        raise BadRequestError("对象路径不允许 URL 编码字符", locator="path")


def _validate_texture_subpath(path: str) -> str:
    """校验解码后的贴图相对路径：先做通用相对路径安全校验，再做扩展名白名单。"""

    relative_path = validate_object_subpath(path)
    if _texture_suffix(relative_path) not in GEOLOGY_TEXTURE_SUFFIXES:
        raise BadRequestError(f"地质贴图仅支持 {_SUPPORTED_SUFFIXES_TEXT} 文件", locator="path")
    return relative_path


def _texture_cache_control(version_hint: int | None) -> str:
    """返回贴图响应的 Cache-Control；无论是否携带合法 ``?v=`` 都只做短缓存。

    ``version_hint`` 已由 :func:`parse_style_version` 校验，但贴图没有图层元数据可确认
    其是否等于“当前版本”（且对象可能在相同 Key 上被覆盖更新），因此不签发 ``immutable``。
    不同 ``?v=`` 由 URL 维度自然隔离缓存，内容是否变化交给 ETag 再验证。
    """

    return SHORT_CACHE_CONTROL


@router.head(
    "/{path:path}",
    name="geology_texture_head",
    include_in_schema=False,
    response_class=Response,
)
@router.get(
    "/{path:path}",
    name="geology_texture",
    summary="读取地质贴图素材（只读流式，支持 ETag 条件请求）",
    response_class=Response,
)
async def geology_texture_asset(path: str, request: Request) -> Response:
    """校验路径与类型后，从固定的 ``gis-styles`` 桶流式返回地质贴图素材。"""

    _reject_encoded_request_path(request)
    set_endpoint_context("geology_texture_asset")
    relative_path = _validate_texture_subpath(path)
    version_hint = parse_style_version(request.query_params.get("v"))
    container = request.app.state.container
    settings = container.settings
    response = await stream_object_response(
        request,
        container.storage,
        settings.s3_styles_bucket,
        f"{_TEXTURE_OBJECT_PREFIX}{relative_path}",
        content_type_resolver=lambda stored: mime_type_for_geology_texture(relative_path, stored),
        cache_control=_texture_cache_control(version_hint),
        allow_not_modified=True,
    )
    if _texture_suffix(relative_path) == _SVG_SUFFIX:
        response.headers["Content-Security-Policy"] = _SVG_CONTENT_SECURITY_POLICY
    return response
