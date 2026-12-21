"""Prometheus 指标与仅暴露内部探针端点的轻量 HTTP 服务。"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

from gis_processor.logging_setup import get_logger

_LOGGER = get_logger(__name__)

JOB_DURATION_BUCKETS = (
    0.1,
    0.5,
    1.0,
    2.0,
    5.0,
    10.0,
    30.0,
    60.0,
    120.0,
    300.0,
    600.0,
    1800.0,
    3600.0,
    7200.0,
)


class Metrics:
    """gis-processor 的 Prometheus 指标集合。

    默认使用独立的 ``CollectorRegistry``，便于测试时隔离状态；生产环境中
    Worker、探针服务共用同一个实例及其 Registry。
    """

    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry(auto_describe=True)
        self.jobs_total = Counter(
            "gis_jobs_total",
            "任务终态结果计数（按 job_type 与 status 维度）。",
            ["job_type", "status"],
            registry=self.registry,
        )
        self.job_duration_seconds = Histogram(
            "gis_job_duration_seconds",
            "任务单次执行耗时（秒，按 job_type 维度）。",
            ["job_type"],
            buckets=JOB_DURATION_BUCKETS,
            registry=self.registry,
        )
        self.jobs_in_progress = Gauge(
            "gis_jobs_in_progress",
            "当前正在执行的任务数（按 queue 维度）。",
            ["queue"],
            registry=self.registry,
        )

    def job_started(self, queue: str) -> None:
        """记录一个任务开始执行。"""

        self.jobs_in_progress.labels(queue=queue).inc()

    def job_finished(self, queue: str) -> None:
        """记录一个任务执行结束（用于回收 in-progress Gauge）。"""

        self.jobs_in_progress.labels(queue=queue).dec()

    def record_outcome(self, job_type: str, status: str) -> None:
        """记录一次终态结果。"""

        self.jobs_total.labels(job_type=job_type, status=status).inc()

    def observe_duration(self, job_type: str, duration_seconds: float) -> None:
        """记录一次任务尝试的执行耗时。"""

        self.job_duration_seconds.labels(job_type=job_type).observe(
            max(0.0, float(duration_seconds))
        )

    def render(self) -> bytes:
        """生成 Prometheus 文本格式响应。"""

        return generate_latest(self.registry)


class _ProbeHTTPServer(ThreadingHTTPServer):
    """带共享状态引用的内部 HTTP 服务。"""

    daemon_threads = True
    allow_reuse_address = True

    metrics: Metrics
    is_ready: Callable[[], bool]


class _ProbeRequestHandler(BaseHTTPRequestHandler):
    """仅实现探针与指标端点，不提供任何业务 API。"""

    server: _ProbeHTTPServer
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _route(self) -> str:
        return urlsplit(self.path).path

    def do_GET(self) -> None:
        try:
            route = self._route()
            if route == "/healthz":
                self._send_json(200, {"status": "ok"})
                return
            if route == "/readyz":
                try:
                    ready = bool(self.server.is_ready())
                except Exception:  # pragma: no cover - 防御性处理
                    ready = False
                if ready:
                    self._send_json(200, {"status": "ready"})
                else:
                    self._send_json(503, {"status": "not_ready"})
                return
            if route == "/metrics":
                self._send(200, self.server.metrics.render(), CONTENT_TYPE_LATEST)
                return
            self._send_json(404, {"error": "not_found"})
        except (BrokenPipeError, ConnectionResetError):  # pragma: no cover - 客户端提前断开
            return

    def _method_not_allowed(self) -> None:
        self._send_json(405, {"error": "method_not_allowed"})

    def do_POST(self) -> None:
        self._method_not_allowed()

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def log_message(self, fmt: str, *args: Any) -> None:
        """禁止 http.server 的默认 stderr 访问日志，避免破坏 JSON 日志。"""

        _LOGGER.debug("probe.http_access", client=self.client_address[0], message=fmt % args)


class ProbeServer:
    """仅暴露 ``/healthz``、``/readyz``、``/metrics`` 的内部 HTTP 服务。"""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        metrics: Metrics,
        is_ready: Callable[[], bool],
    ) -> None:
        self._host = host
        self._requested_port = port
        self._metrics = metrics
        self._is_ready = is_ready
        self._server: _ProbeHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def bound_port(self) -> int:
        """实际监听端口（端口配置为 0 时由操作系统分配）。"""

        if self._server is None:
            raise RuntimeError("probe server 尚未启动")
        return int(self._server.server_address[1])

    def start(self) -> None:
        """在后台线程启动探针服务。"""

        with self._lock:
            if self._server is not None:
                return
            server = _ProbeHTTPServer(
                (self._host, self._requested_port),
                _ProbeRequestHandler,
            )
            server.metrics = self._metrics
            server.is_ready = self._is_ready
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.2},
                name="gis-probe-server",
                daemon=True,
            )
            thread.start()
            self._server = server
            self._thread = thread
            _LOGGER.info(
                "probe.server_started",
                host=self._host,
                port=int(server.server_address[1]),
            )

    def stop(self) -> None:
        """停止探针服务并释放端口，重复调用安全。"""

        with self._lock:
            server = self._server
            thread = self._thread
            self._server = None
            self._thread = None
        if server is None:
            return
        server.shutdown()
        server.server_close()
        if thread is not None:
            thread.join(timeout=5.0)
        _LOGGER.info("probe.server_stopped")

    def __enter__(self) -> ProbeServer:
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()
