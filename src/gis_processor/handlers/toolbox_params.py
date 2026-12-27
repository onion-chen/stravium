"""工具箱算子的参数解析工具。

控制面下发的 ``params_json`` 以 camelCase 为主，偶有字符串形式的数字或布尔值。
本模块统一做容错解析并给出可读中文错误，handler 不再自行猜测参数类型。
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

from gis_processor.handlers.base import HandlerError

_MISSING = object()
_SNAKE_BOUNDARY_RE = re.compile(r"(?<!^)(?=[A-Z])")
_INT_TEXT_RE = re.compile(r"[+-]?\d+")


def _to_snake(name: str) -> str:
    """把 camelCase 键名转换为 snake_case（用于兼容两种下发风格）。"""

    return _SNAKE_BOUNDARY_RE.sub("_", name).lower()


def _lookup(params: Mapping[str, Any], key: str) -> Any:
    """按键名或 snake_case 别名取值；缺失时返回哨兵对象。"""

    if key in params:
        return params[key]
    alias = _to_snake(key)
    if alias in params:
        return params[alias]
    return _MISSING


def _is_blank(raw: Any) -> bool:
    """None 或纯空白字符串视为未提供（表单常以空串表示“不修改”）。"""

    if raw is _MISSING or raw is None:
        return True
    return isinstance(raw, str) and not raw.strip()


def parse_bool(params: Mapping[str, Any], key: str, default: bool) -> bool:
    """解析布尔参数；接受 true/false、0/1 及常见字符串写法。"""

    raw = _lookup(params, key)
    if _is_blank(raw):
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        text = raw.strip().lower()
        if text in {"true", "1", "yes", "on"}:
            return True
        if text in {"false", "0", "no", "off"}:
            return False
    raise HandlerError(f"参数 {key} 必须是布尔值（true/false），收到 {raw!r}")


def parse_int(
    params: Mapping[str, Any],
    key: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    """解析闭区间整数参数；bool、非整数浮点与越界值一律拒绝。"""

    raw = _lookup(params, key)
    if _is_blank(raw):
        return default
    value: int
    if isinstance(raw, bool):
        raise HandlerError(f"参数 {key} 必须是 {minimum}..{maximum} 的整数，收到布尔值")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, float) and raw.is_integer():
        value = int(raw)
    elif isinstance(raw, str) and _INT_TEXT_RE.fullmatch(raw.strip()):
        value = int(raw.strip())
    else:
        raise HandlerError(f"参数 {key} 必须是 {minimum}..{maximum} 的整数，收到 {raw!r}")
    if not minimum <= value <= maximum:
        raise HandlerError(f"参数 {key} 必须在 {minimum}..{maximum} 之间，收到 {value}")
    return value


def parse_optional_int(
    params: Mapping[str, Any],
    key: str,
    *,
    minimum: int,
    maximum: int,
) -> int | None:
    """解析可省略的闭区间整数参数（省略或空串返回 None）。"""

    raw = _lookup(params, key)
    if _is_blank(raw):
        return None
    return parse_int(params, key, minimum, minimum=minimum, maximum=maximum)


def parse_float(
    params: Mapping[str, Any],
    key: str,
    default: float | None,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    exclusive_minimum: bool = False,
) -> float | None:
    """解析有限浮点参数，可选上下界（下界可设为开区间）。"""

    raw = _lookup(params, key)
    if _is_blank(raw):
        return default
    value: float
    if isinstance(raw, bool) or raw is _MISSING:
        raise HandlerError(f"参数 {key} 必须是数值，收到 {raw!r}")
    if isinstance(raw, (int, float)):
        value = float(raw)
    elif isinstance(raw, str):
        try:
            value = float(raw.strip())
        except ValueError as exc:
            raise HandlerError(f"参数 {key} 必须是数值，收到 {raw!r}") from exc
    else:
        raise HandlerError(f"参数 {key} 必须是数值，收到 {raw!r}")
    if not math.isfinite(value):
        raise HandlerError(f"参数 {key} 必须是有限数值，收到 {raw!r}")
    if minimum is not None:
        if exclusive_minimum and not value > minimum:
            raise HandlerError(f"参数 {key} 必须大于 {minimum:g}，收到 {value:g}")
        if not exclusive_minimum and value < minimum:
            raise HandlerError(f"参数 {key} 不能小于 {minimum:g}，收到 {value:g}")
    if maximum is not None and value > maximum:
        raise HandlerError(f"参数 {key} 不能大于 {maximum:g}，收到 {value:g}")
    return value


def parse_choice(
    params: Mapping[str, Any],
    key: str,
    default: str,
    choices: Sequence[str],
    *,
    aliases: Mapping[str, str] | None = None,
) -> str:
    """解析枚举参数（大小写不敏感，返回小写规范值）。"""

    raw = _lookup(params, key)
    if _is_blank(raw):
        return default
    if not isinstance(raw, str):
        raise HandlerError(f"参数 {key} 仅支持 {' / '.join(choices)}，收到 {raw!r}")
    value = raw.strip().lower()
    if aliases is not None:
        value = aliases.get(value, value)
    if value not in choices:
        raise HandlerError(f"参数 {key} 仅支持 {' / '.join(choices)}，收到 {raw!r}")
    return value


def parse_source_srid(
    params: Mapping[str, Any],
    *,
    key: str = "sourceSrid",
    minimum: int = 2000,
    maximum: int = 100000,
) -> int | None:
    """解析可选的源坐标系 EPSG 编码（闭区间，默认范围 2000..100000）。"""

    return parse_optional_int(params, key, minimum=minimum, maximum=maximum)


__all__ = [
    "parse_bool",
    "parse_choice",
    "parse_float",
    "parse_int",
    "parse_optional_int",
    "parse_source_srid",
]
