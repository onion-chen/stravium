"""FastAPI 应用装配：依赖生命周期、TraceId 与 HTTP 指标中间件、探针、指标与错误响应。"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from gis_map_server import __version__
from gis_map_server.api import (
    geology,
    geology_textures,
    gravity,
    mvt,
    terrain,
    three_models,
    tiles,
    tiles3d,
    wfs,
    wms,
)
from gis_map_server.api.wfs import WFS_MEDIA_TYPE, build_wfs_exception
from gis_map_server.api.wms import (
    WMS_EXCEPTION_MEDIA_TYPE,
    build_wms_exception,
)
from gis_map_server.app_state import ServiceContainer
from gis_map_server.cache.metadata import LayerCatalog, create_metadata_cache
from gis_map_server.config import Settings, get_settings
from gis_map_server.db.catalog_repo import CatalogRepo
from gis_map_server.errors import AppError, BadRequestError
from gis_map_server.logging_setup import (
    configure_logging,
    endpoint_var,
    get_logger,
    layer_var,
    resolve_trace_id,
    trace_id_var,
)
from gis_map_server.metrics import Metrics, get_metrics
from gis_map_server.render.mapnik_engine import MapnikEngine
from gis_map_server.storage.s3_client import S3Storage

logger = get_logger(__name__)

__all__ = ["HttpMetricsMiddleware", "TraceIdMiddleware", "app", "create_app"]

_CORS_EXPOSE_HEADERS = [
    "ETag",
    "Content-Encoding",
    "Content-Length",
    "Content-Range",
    "Content-Disposition",
    "Accept-Ranges",
    "X-Trace-Id",
    "X-Tenant-Id",
    "X-Cache-Status",
]


def _cors_origins(raw: str) -> list[str]:
    """把逗号分隔的 CORS_ALLOW_ORIGINS 解析为列表；空值回退通配符（只读地图资源）。"""

    origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
    return origins or ["*"]


def _is_ogc_path(path: str, endpoint: str) -> bool:
    """判断请求路径是否指向 WMS 或 WFS 端点（兼容 root_path 前缀）。"""

    return path.rstrip("/").endswith(f"/ogc/{endpoint}")


def _error_response(path: str, error: AppError) -> Response:
    """把 ``AppError`` 按端点协议转换为 JSON、WMS 或 WFS 异常报文。"""

    headers = {"Cache-Control": "no-store", **error.headers}
    # 5xx 是服务端内部故障：对客户端只返回异常类定义的通用文案，避免把底层错误细节带出边界。
    message = error.message if error.status_code < 500 else type(error).message
    if _is_ogc_path(path, "wms"):
        body = build_wms_exception(error.ogc_code, message)
        headers["Content-Type"] = f"{WMS_EXCEPTION_MEDIA_TYPE}; charset=utf-8"
        return Response(content=body, status_code=error.status_code, headers=headers)
    if _is_ogc_path(path, "wfs"):
        body = build_wfs_exception(error.ogc_code, message, error.locator)
        headers["Content-Type"] = f"{WFS_MEDIA_TYPE}; charset=utf-8"
        return Response(content=body, status_code=error.status_code, headers=headers)
    payload: dict[str, Any] = {
        "error": {
            "code": error.code,
            "message": message,
            "traceId": trace_id_var.get(),
        }
    }
    if error.locator:
        payload["error"]["locator"] = error.locator
    if error.details:
        payload["error"]["details"] = dict(error.details)
    return JSONResponse(content=payload, status_code=error.status_code, headers=headers)


class TraceIdMiddleware:
    """纯 ASGI 链路追踪中间件：校验/生成 X-Trace-Id、绑定日志上下文并回填响应头。"""

    def __init__(self, app: ASGIApp, *, log_access: bool = True) -> None:
        self.app = app
        self._log_access = log_access

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        trace_id = resolve_trace_id(headers.get("x-trace-id"))
        trace_token = trace_id_var.set(trace_id)
        layer_token = layer_var.set(None)
        endpoint_token = endpoint_var.set(None)
        starting = time.perf_counter()
        status_code = 500
        response_started = False
        path = str(scope.get("path", ""))

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                response_started = True
                raw_headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != b"x-trace-id"
                ]
                raw_headers.append((b"x-trace-id", trace_id.encode("ascii")))
                message = {**message, "headers": raw_headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            # 预期业务异常已由 ExceptionMiddleware 处理；这里兜底未知 500，确保仍带 TraceId。
            if not response_started:
                internal = AppError(
                    "服务器内部错误",
                    status_code=500,
                    code="INTERNAL_ERROR",
                    ogc_code="NoApplicableCode",
                )
                await _error_response(path, internal)(scope, receive, send_wrapper)
            logger.exception(
                "unhandled_request_exception",
                method=scope.get("method"),
                path=path,
            )
            raise
        finally:
            duration_ms = round((time.perf_counter() - starting) * 1000.0, 3)
            endpoint = endpoint_var.get()
            if endpoint is None:
                route = scope.get("route")
                endpoint = getattr(route, "name", None) or path
            if self._log_access:
                logger.info(
                    "http_request",
                    method=scope.get("method"),
                    path=path,
                    http_status=status_code,
                    duration_ms=duration_ms,
                    endpoint=endpoint,
                    layer=layer_var.get(),
                    traceId=trace_id,
                )
            layer_var.reset(layer_token)
            endpoint_var.reset(endpoint_token)
            trace_id_var.reset(trace_token)


class HttpMetricsMiddleware:
    """记录通用 HTTP 请求计数与耗时；瓦片专用指标由瓦片端点记录。"""

    def __init__(self, app: ASGIApp, *, metrics: Metrics) -> None:
        self.app = app
        self._metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method", "GET"))
        status_code = 500
        starting = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration = max(0.0, time.perf_counter() - starting)
            self._metrics.http_requests.labels(method=method, http_status=str(status_code)).inc()
            self._metrics.http_request_duration.labels(method=method).observe(duration)


def create_app(
    settings: Settings | None = None,
    *,
    catalog: Any | None = None,
    repo: Any | None = None,
    storage: Any | None = None,
    engine: Any | None = None,
    metrics: Metrics | None = None,
    metadata_cache: Any | None = None,
) -> FastAPI:
    """构建应用实例。

    所有外部依赖均可注入用于离线单元测试；未注入的依赖由本函数构造并在 lifespan 中
    启动/关闭。``engine`` 由本函数创建时，启动阶段会注册字体并配置 GDAL S3 环境。
    """

    settings = settings or get_settings()
    metrics = metrics or get_metrics()
    owns_storage = storage is None
    if storage is None:
        storage = S3Storage(settings)
    owns_repo = repo is None
    if repo is None:
        repo = CatalogRepo(settings)
    owns_cache = False
    if catalog is None:
        if metadata_cache is None:
            metadata_cache = create_metadata_cache(settings)
            owns_cache = True
        catalog = LayerCatalog(repo, metadata_cache, ttl_s=settings.metadata_cache_ttl_s)
    owns_engine = engine is None
    if engine is None:
        engine = MapnikEngine(settings, storage=storage, metrics=metrics)

    container = ServiceContainer(
        settings=settings,
        catalog=catalog,
        repo=repo,
        storage=storage,
        engine=engine,
        metrics=metrics,
        owns_repo=owns_repo,
        owns_storage=owns_storage,
        owns_engine=owns_engine,
        owns_cache=owns_cache,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if container.owns_engine:
            configure_logging(settings.log_level)
            container.engine.register_fonts()
        logger.info(
            "application_startup",
            env=settings.app_env,
            tile_cache_backend=settings.tile_cache_backend,
            metadata_cache_backend=settings.metadata_cache_backend,
            map_cache_size=settings.map_cache_size,
        )
        if container.owns_repo and hasattr(container.repo, "open"):
            await container.repo.open()
        try:
            yield
        finally:
            if container.owns_cache and hasattr(container.catalog, "close"):
                try:
                    await container.catalog.close()
                except Exception as exc:  # pragma: no cover - 清理阶段只记录
                    logger.warning("metadata_cache_close_failed", error_type=type(exc).__name__)
            if container.owns_repo and hasattr(container.repo, "close"):
                try:
                    await container.repo.close()
                except Exception as exc:  # pragma: no cover
                    logger.warning("repo_close_failed", error_type=type(exc).__name__)
            if container.owns_storage and hasattr(container.storage, "close"):
                try:
                    container.storage.close()
                except Exception as exc:  # pragma: no cover
                    logger.warning("storage_close_failed", error_type=type(exc).__name__)
            logger.info("application_shutdown")

    application = FastAPI(
        title=settings.service_title,
        version=__version__,
        description=settings.service_abstract,
        root_path=settings.root_path,
        lifespan=lifespan,
        redoc_url=None,
    )
    application.state.container = container
    application.add_middleware(TraceIdMiddleware, log_access=settings.log_access)
    application.add_middleware(HttpMetricsMiddleware, metrics=metrics)
    # 只读地图/Cesium 直读：允许跨域 GET/HEAD 及预检；不启用 credentials，
    # 私有图层鉴权仍由网关透传 Authorization/X-API-Key（不使用 Cookie）。
    application.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(settings.cors_allow_origins),
        allow_credentials=False,
        allow_methods=["GET", "HEAD", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=_CORS_EXPOSE_HEADERS,
        max_age=600,
    )
    application.include_router(tiles.router)
    application.include_router(terrain.router)
    application.include_router(tiles3d.router)
    application.include_router(three_models.router)
    application.include_router(gravity.router)
    application.include_router(geology.router)
    application.include_router(geology_textures.router)
    application.include_router(mvt.router)
    application.include_router(wms.router)
    application.include_router(wfs.router)

    # ------------------------------------------------------------------
    # 异常处理
    # ------------------------------------------------------------------

    @application.exception_handler(AppError)
    async def _handle_app_error(request: Request, exc: Exception) -> Response:
        error = exc if isinstance(exc, AppError) else AppError()
        if error.status_code >= 500:
            logger.error(
                "request_failed",
                code=error.code,
                http_status=error.status_code,
                path=request.url.path,
            )
        return _error_response(request.url.path, error)

    @application.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(request: Request, exc: Exception) -> Response:
        http_exc = exc if isinstance(exc, StarletteHTTPException) else StarletteHTTPException(500)
        status = http_exc.status_code
        if isinstance(http_exc.detail, str) and http_exc.detail:
            message = http_exc.detail
        else:
            message = {
                404: "资源不存在",
                405: "请求方法不允许",
            }.get(status, "HTTP 请求失败")
        error = AppError(
            message,
            status_code=status,
            code={404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(status, "HTTP_ERROR"),
            ogc_code="OperationNotSupported" if status == 405 else "NoApplicableCode",
            headers=http_exc.headers,
        )
        return _error_response(request.url.path, error)

    @application.exception_handler(RequestValidationError)
    async def _handle_validation_error(request: Request, exc: Exception) -> Response:
        locator: str | None = None
        if isinstance(exc, RequestValidationError) and exc.errors():
            first = exc.errors()[0]
            loc = first.get("loc", ())
            if loc:
                locator = ".".join(str(item) for item in loc)
        error = BadRequestError("请求参数校验失败", locator=locator or None)
        return _error_response(request.url.path, error)

    # ------------------------------------------------------------------
    # 探针与指标
    # ------------------------------------------------------------------

    @application.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        """存活探针：只反映进程可响应，不访问任何外部依赖。"""

        return {"status": "ok", "service": "gis-map-server", "version": __version__}

    @application.get("/readyz", include_in_schema=False)
    async def readyz() -> Response:
        """就绪探针：并发检查只读数据库、样式桶与 Mapnik 绑定，任一失败返回 503。"""

        timeout_s = settings.readiness_timeout_s

        async def check_database() -> None:
            if container.repo is None or not hasattr(container.repo, "ping"):
                raise RuntimeError("read-only DB probe unavailable")
            await asyncio.wait_for(
                container.repo.ping(timeout_ms=max(100, int(timeout_s * 1000))),
                timeout=timeout_s,
            )

        async def check_storage() -> None:
            if container.storage is None or not hasattr(container.storage, "head_styles_bucket"):
                raise RuntimeError("styles bucket probe unavailable")
            await asyncio.wait_for(
                asyncio.to_thread(container.storage.head_styles_bucket),
                timeout=timeout_s,
            )

        async def check_renderer() -> None:
            probe = getattr(container.engine, "probe", None)
            if probe is None:
                raise RuntimeError("renderer probe unavailable")
            outcome = probe()
            if inspect.isawaitable(outcome):
                await asyncio.wait_for(outcome, timeout=timeout_s)

        results = await asyncio.gather(
            check_database(), check_storage(), check_renderer(), return_exceptions=True
        )
        names = ("database", "styles_storage", "renderer")
        checks: dict[str, str] = {}
        failed: list[str] = []
        for name, result in zip(names, results, strict=True):
            if isinstance(result, BaseException):
                checks[name] = "unavailable"
                failed.append(name)
                logger.warning(
                    "readiness_check_failed",
                    component=name,
                    error_type=type(result).__name__,
                )
            else:
                checks[name] = "ok"
        ready = not failed
        return JSONResponse(
            content={"status": "ready" if ready else "not_ready", "checks": checks},
            status_code=200 if ready else 503,
            headers={"Cache-Control": "no-store"},
        )

    @application.get("/metrics", include_in_schema=False)
    async def metrics_endpoint() -> Response:
        """暴露 Prometheus 指标；多进程模式下聚合全部 Worker 的计数器。"""

        body, content_type = container.metrics.render()
        return Response(
            content=body,
            headers={"Content-Type": content_type, "Cache-Control": "no-store"},
        )

    return application


app = create_app()
