"""Gunicorn 多进程配置：UvicornWorker、按 CPU 核数启动、失败重启与 Prometheus 目录清理。"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path
from typing import Any

_log = logging.getLogger("gis_map_server.gunicorn")


def _quota_cpus(quota: str | int | None, period: str | int | None) -> int | None:
    """把 CFS CPU 配额换算为向上取整的可用核数；``max``/``-1`` 表示不限额。"""

    if quota is None or period is None:
        return None
    try:
        quota_value = int(quota)
        period_value = int(period)
    except (TypeError, ValueError):
        return None
    if quota_value <= 0 or period_value <= 0:
        return None
    return max(1, math.ceil(quota_value / period_value))


def _cgroup_quota_cpus() -> int | None:
    """读取 cgroup v2（cpu.max）或 v1 的 CPU 配额，避免在 CPU limit 场景下启动过多 Worker。"""

    try:
        parts = Path("/sys/fs/cgroup/cpu.max").read_text(encoding="utf-8").split()
        if len(parts) >= 2 and parts[0] != "max":
            quota = _quota_cpus(parts[0], parts[1])
            if quota is not None:
                return quota
    except OSError:
        pass
    try:
        quota_text = Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read_text(encoding="utf-8").strip()
        period_text = (
            Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read_text(encoding="utf-8").strip()
        )
        return _quota_cpus(quota_text, period_text)
    except OSError:
        return None


def _default_workers() -> int:
    """取 CPU 亲和性与 cgroup 配额的较小值，无容器约束时回退 ``os.cpu_count``。"""

    candidates: list[int] = []
    try:
        affinity = os.sched_getaffinity(0)  # type: ignore[attr-defined]
        if affinity:
            candidates.append(len(affinity))
    except (AttributeError, OSError):
        pass
    quota = _cgroup_quota_cpus()
    if quota is not None:
        candidates.append(quota)
    fallback = max(1, os.cpu_count() or 1)
    if candidates:
        return max(1, min(min(candidates), fallback))
    return fallback


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    """读取整数环境变量并保证不低于最小值。"""

    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        _log.warning("环境变量 %s=%r 不是整数，使用默认值 %s", name, raw, default)
        return default


bind = os.getenv("GUNICORN_BIND", f"0.0.0.0:{os.getenv('PORT', '8000')}")
workers = _env_int("GUNICORN_WORKERS", _default_workers())
worker_class = "uvicorn_worker.UvicornWorker"
preload_app = False
timeout = _env_int("GUNICORN_TIMEOUT", 120)
graceful_timeout = _env_int("GUNICORN_GRACEFUL_TIMEOUT", 30)
keepalive = _env_int("GUNICORN_KEEPALIVE", 5, minimum=0)
max_requests = _env_int("GUNICORN_MAX_REQUESTS", 5000)
max_requests_jitter = _env_int("GUNICORN_MAX_REQUESTS_JITTER", 500, minimum=0)
accesslog = None
errorlog = "-"
loglevel = os.getenv("GUNICORN_LOG_LEVEL", "info")


def on_starting(server: Any) -> None:
    """Master 启动前清空 ``PROMETHEUS_MULTIPROC_DIR`` 中上一次运行的指标文件。"""

    server.log.info("Starting gis-map-server with %s workers", workers)
    directory = os.getenv("PROMETHEUS_MULTIPROC_DIR")
    if not directory:
        _log.warning(
            "PROMETHEUS_MULTIPROC_DIR 未设置；多 Worker 时 /metrics 将只返回当前 Worker 的指标"
        )
        return
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    for child in path.iterdir():
        if child.is_file():
            try:
                child.unlink()
            except OSError:  # pragma: no cover - 并发清理失败不阻塞启动
                _log.warning("无法清理旧的 Prometheus 指标文件: %s", child)
