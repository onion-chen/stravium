"""structlog JSON 日志配置与 traceId / jobId 上下文绑定。"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog
from structlog.types import EventDict, Processor, WrappedLogger

_DEFAULT_SERVICE = "gis-processor"


class _DynamicStdout:
    """始终写入“当前” ``sys.stdout`` 的轻量代理。

    测试捕获（pytest capsys）或运行时重定向标准输出时，structlog 的
    ``PrintLoggerFactory`` 如果持有配置时的旧流会在流关闭后抛
    ``ValueError: I/O operation on closed file``。通过代理在每次写入时解析
    当前流，既保持 stdout JSON 输出，也让日志与测试/重定向兼容。
    """

    def write(self, data: str) -> int:
        stream = sys.stdout
        if stream is None:  # pragma: no cover - 解释器退出阶段
            return len(data)
        return stream.write(data)

    def flush(self) -> None:
        stream = sys.stdout
        if stream is not None and not stream.closed:
            stream.flush()


_DYNAMIC_STDOUT = _DynamicStdout()


def _ensure_required_fields(
    logger: WrappedLogger, method_name: str, event_dict: EventDict
) -> EventDict:
    """保证每条日志都带 service、traceId、jobId 三个必选字段。"""

    event_dict.setdefault("service", _DEFAULT_SERVICE)
    event_dict.setdefault("traceId", "-")
    event_dict.setdefault("jobId", None)
    return event_dict


def _build_processors() -> list[Processor]:
    return [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True, key="timestamp"),
        _ensure_required_fields,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.processors.JSONRenderer(ensure_ascii=False),
    ]


def configure_logging(service_name: str = _DEFAULT_SERVICE, level: str = "INFO") -> None:
    """配置 stdout JSON 日志。应在进程启动时调用一次。"""

    numeric_level = getattr(logging, str(level).upper(), logging.INFO)
    structlog.configure(
        processors=_build_processors(),
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.PrintLoggerFactory(file=_DYNAMIC_STDOUT),
        cache_logger_on_first_use=False,
    )
    reset_log_context(service_name)


def reset_log_context(service_name: str = _DEFAULT_SERVICE, **base_fields: Any) -> None:
    """清空任务级上下文，重建进程级基础字段。"""

    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(
        service=service_name,
        traceId="-",
        jobId=None,
        **base_fields,
    )


def bind_job_context(
    *,
    trace_id: str | None = None,
    job_id: int | None = None,
    **extra: Any,
) -> None:
    """为当前任务绑定 traceId / jobId，供后续所有日志自动携带。"""

    structlog.contextvars.bind_contextvars(
        traceId=trace_id or "-",
        jobId=job_id,
        **extra,
    )


def clear_job_context(
    service_name: str = _DEFAULT_SERVICE,
    **base_fields: Any,
) -> None:
    """清除任务级字段并恢复基础上下文。"""

    reset_log_context(service_name, **base_fields)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """获取 structlog logger；name 仅作为调试标识使用。"""

    if name:
        return structlog.get_logger(name)
    return structlog.get_logger()
