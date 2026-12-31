"""Prometheus 指标定义与 /metrics 输出（兼容 Gunicorn 多进程聚合）。"""

from __future__ import annotations

import os
from collections.abc import Iterator

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

try:  # pragma: no cover - 仅在安装 prometheus_client 时可用
    from prometheus_client.multiprocess import MultiProcessCollector
except ImportError:  # pragma: no cover
    MultiProcessCollector = None  # type: ignore[assignment,misc]


class Metrics:
    """服务级 Prometheus 指标集合。

    当进程启动前设置 ``PROMETHEUS_MULTIPROC_DIR`` 时，``prometheus_client`` 自动启用
    多进程 mmap 模式；``/metrics`` 会通过 ``MultiProcessCollector`` 聚合所有 Gunicorn
    Worker 的计数，使 HPA 与告警不会因抓取到随机 Worker 而丢失数据。
    """

    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        self.tile_requests = Counter(
            "gis_tile_requests_total",
            "Total tile endpoint requests, including rejected requests.",
            ["endpoint", "cache_status", "http_status"],
            registry=self.registry,
        )
        self.render_duration = Histogram(
            "gis_render_duration_seconds",
            "Mapnik render duration in seconds (S3 tile cache hits are excluded).",
            ["endpoint"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
            registry=self.registry,
        )
        self.map_cache_entries = Gauge(
            "gis_map_cache_entries",
            "Number of Map objects currently cached in worker processes.",
            multiprocess_mode="livesum",
            registry=self.registry,
        )
        self.map_cache_hits = Counter(
            "gis_map_cache_hits_total",
            "Process-local Map LRU cache hits.",
            registry=self.registry,
        )
        self.map_cache_misses = Counter(
            "gis_map_cache_misses_total",
            "Process-local Map LRU cache misses.",
            registry=self.registry,
        )
        self.http_requests = Counter(
            "gis_http_requests_total",
            "Total HTTP requests handled by the service.",
            ["method", "http_status"],
            registry=self.registry,
        )
        self.http_request_duration = Histogram(
            "gis_http_request_duration_seconds",
            "HTTP request duration in seconds.",
            ["method"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0),
            registry=self.registry,
        )

    def render(self) -> tuple[bytes, str]:
        """返回当前指标文本与 Content-Type；多进程时聚合全部 Worker。"""

        if _multiprocess_enabled() and MultiProcessCollector is not None:  # pragma: no cover
            registry = CollectorRegistry()
            MultiProcessCollector(registry)
            return generate_latest(registry), CONTENT_TYPE_LATEST
        return generate_latest(self.registry), CONTENT_TYPE_LATEST

    def iter_metric_names(self) -> Iterator[str]:
        """列出当前注册的指标族名称，供自检/测试使用。"""

        for metric in self.registry.collect():
            yield metric.name


def _multiprocess_enabled() -> bool:
    """判断是否启用 prometheus_client 多进程模式。"""

    return bool(os.environ.get("PROMETHEUS_MULTIPROC_DIR"))


_METRICS: Metrics | None = None


def get_metrics() -> Metrics:
    """返回进程级指标单例，避免重复注册导致 CollectorRegistry 冲突。"""

    global _METRICS
    if _METRICS is None:
        _METRICS = Metrics()
    return _METRICS
