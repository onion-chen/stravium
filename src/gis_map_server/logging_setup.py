"""structlog JSON 日志配置、请求上下文与敏感信息脱敏。"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Iterable
from contextvars import ContextVar
from typing import Any

import structlog

TRACE_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}", re.ASCII)

trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
endpoint_var: ContextVar[str | None] = ContextVar("endpoint", default=None)
layer_var: ContextVar[str | None] = ContextVar("layer", default=None)


def resolve_trace_id(raw_header: str | None) -> str:
    """校验外部 ``X-Trace-Id``；非法或缺失时生成新的 UUID。

    仅接受 ASCII ``[A-Za-z0-9._-]`` 且长度 1..64 的请求头，避免日志注入与超长上下文。
    """

    if raw_header is not None and TRACE_ID_PATTERN.fullmatch(raw_header):
        return raw_header
    import uuid

    return str(uuid.uuid4())


def set_layer_context(layer: str | None) -> None:
    """绑定当前请求的图层上下文，供后续日志自动携带 ``layer`` 字段。"""

    layer_var.set(layer)


def set_endpoint_context(endpoint: str | None) -> None:
    """更新当前请求的操作名（如 tiles、wms_getmap、wfs_getfeature）。"""

    endpoint_var.set(endpoint)


def _inject_request_context(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """确保每条应用日志都带 traceId / layer / endpoint 三个字段。"""

    event_dict.setdefault("traceId", trace_id_var.get())
    event_dict.setdefault("layer", layer_var.get())
    event_dict.setdefault("endpoint", endpoint_var.get())
    return event_dict


def configure_logging(level: str = "INFO", *, json_output: bool = True) -> None:
    """配置 stdout JSON 日志；同时接管 stdlib/uvicorn 日志以保持单行 JSON。

    应用日志通过 structlog 输出；Gunicorn/uvicorn 的 stdlib 日志经
    ``ProcessorFormatter`` 也序列化为 JSON。HTTP 访问日志由 TraceIdMiddleware
    以结构化事件 ``http_request`` 记录，因此 Gunicorn access log 应关闭。
    """

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True, key="timestamp"),
        _inject_request_context,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]
    renderer: Any
    if json_output:
        renderer = structlog.processors.JSONRenderer(ensure_ascii=False, sort_keys=True)
    else:  # pragma: no cover - 本地调试用
        renderer = structlog.dev.ConsoleRenderer(colors=False)

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level)

    # 关闭 uvicorn/gunicorn 自带的重复 access 输出，统一走中间件 JSON 日志。
    for noisy in ("uvicorn.access", "gunicorn.access"):
        logging.getLogger(noisy).disabled = True

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        cache_logger_on_first_use=True,
    )


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """获取 structlog 日志器；未显式传入名称时使用调用模块名。"""

    return structlog.get_logger(name)


def redact_secrets(text: str, secrets: Iterable[str | None]) -> str:
    """把文本中出现的口令/密钥替换为 ``***``，用于异常日志兜底脱敏。"""

    redacted = text
    for secret in secrets:
        if secret and len(secret) >= 3:
            redacted = redacted.replace(secret, "***")
    return redacted
