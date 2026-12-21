"""路由层公共工具：大小写不敏感 KVP 解析、整数与尺寸边界、XML/URL 辅助。"""

from __future__ import annotations

import re

from fastapi import Request
from lxml import etree
from starlette.responses import Response

from gis_map_server.config import Settings
from gis_map_server.errors import BadRequestError

_DIGITS_RE = re.compile(r"^[0-9]+$", re.ASCII)
_CANONICAL_UINT_RE = re.compile(r"^(?:0|[1-9][0-9]*)$", re.ASCII)

IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"
SHORT_CACHE_CONTROL = "public, max-age=60"


def cache_control_for(version_hint: int | None, current_version: int) -> str:
    """仅当显式版本提示与当前 style_version 一致时返回一年 immutable，否则短缓存。"""

    if version_hint is not None and version_hint == current_version:
        return IMMUTABLE_CACHE_CONTROL
    return SHORT_CACHE_CONTROL


def case_insensitive_query(request: Request) -> dict[str, str]:
    """把查询参数名统一转为小写；同名参数重复出现时取最后一个值。"""

    return {key.lower(): value for key, value in request.query_params.items()}


def parse_uint(
    raw: str | None,
    name: str,
    *,
    min_value: int = 0,
    max_value: int | None = None,
) -> int:
    """严格解析非负十进制整数（仅 ASCII 数字），并按闭区间做边界校验。

    解析失败或越界统一抛 :class:`BadRequestError`（HTTP 400），``locator`` 指向 OGC 参数名。
    """

    if raw is None or raw == "":
        raise BadRequestError(f"缺少整数参数 {name}", locator=name)
    value_text = raw.strip()
    if not _DIGITS_RE.fullmatch(value_text) or len(value_text) > 32:
        raise BadRequestError(f"参数 {name} 必须是非负整数", locator=name)
    value = int(value_text)
    if value < min_value or (max_value is not None and value > max_value):
        upper = "" if max_value is None else f"，{max_value}"
        raise BadRequestError(f"参数 {name} 超出允许范围 [{min_value}{upper}]", locator=name)
    return value


def parse_style_version(raw: str | None) -> int | None:
    """解析瓦片 ``?v=`` 样式版本；缺省返回 None，非法或非规范写法返回 400。"""

    if raw is None:
        return None
    if not _CANONICAL_UINT_RE.fullmatch(raw) or len(raw) > 18:
        raise BadRequestError("参数 v 必须是非负的规范十进制整数", locator="v")
    return int(raw)


def _public_base(request: Request, settings: Settings) -> str:
    """计算对外基址：优先显式 ``PUBLIC_BASE_URL``，否则取请求基址并补齐 root_path。"""

    if settings.public_base_url:
        return settings.public_base_url
    base = str(request.base_url).rstrip("/")
    if settings.root_path and not base.endswith(settings.root_path):
        base += settings.root_path
    return base


def ogc_endpoint_url(request: Request, settings: Settings, endpoint: str) -> str:
    """生成 WMS/WFS Capabilities 中 OnlineResource 的绝对 URL。"""

    return f"{_public_base(request, settings)}/ogc/{endpoint}"


def xml_bytes(root: etree._Element, *, pretty: bool = False) -> bytes:
    """把 lxml 元素序列化为带 XML 声明的 UTF-8 字节串。"""

    return etree.tostring(root, encoding="UTF-8", xml_declaration=True, pretty_print=pretty)


def xml_response(
    payload: etree._Element | bytes, media_type: str, *, status_code: int = 200
) -> Response:
    """构造带显式 charset 的 XML 响应；OGC 响应默认禁止共享缓存。"""

    content = xml_bytes(payload) if isinstance(payload, etree._Element) else payload
    return Response(
        content=content,
        status_code=status_code,
        headers={"Content-Type": f"{media_type}; charset=utf-8", "Cache-Control": "no-store"},
    )
