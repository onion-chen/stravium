"""应用层异常定义，统一映射为 JSON 或 OGC 异常报文。"""

from __future__ import annotations

from collections.abc import Mapping


class AppError(Exception):
    """可安全返回给调用方的业务异常。

    异常消息不得包含数据库口令、S3 密钥或完整样式 XML 等敏感信息。HTTP 层会按
    请求路径把 ``AppError`` 转成 JSON、WMS ServiceExceptionReport 或 WFS
    ExceptionReport，并附加 traceId。
    """

    status_code: int = 500
    code: str = "INTERNAL_ERROR"
    message: str = "服务器内部错误"
    ogc_code: str | None = None

    def __init__(
        self,
        message: str | None = None,
        *,
        status_code: int | None = None,
        code: str | None = None,
        locator: str | None = None,
        ogc_code: str | None = None,
        details: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.message = message or type(self).message
        if status_code is not None:
            self.status_code = status_code
        if code is not None:
            self.code = code
        if ogc_code is not None:
            self.ogc_code = ogc_code
        self.locator = locator
        self.details = dict(details) if details else None
        self.headers = dict(headers) if headers else {}
        super().__init__(self.message)


class BadRequestError(AppError):
    """请求参数缺失、非法或超出硬性限制。"""

    status_code = 400
    code = "INVALID_PARAMETER"
    message = "请求参数非法"
    ogc_code = "InvalidParameterValue"


class NotFoundError(AppError):
    """请求的资源不存在或未发布。"""

    status_code = 404
    code = "NOT_FOUND"
    message = "资源不存在"
    ogc_code = "NoApplicableCode"


class LayerNotFoundError(NotFoundError):
    """图层不存在，或其 enabled/数据集 ready 条件不满足。"""

    code = "LAYER_NOT_FOUND"
    message = "图层不存在或尚未就绪"
    ogc_code = "LayerNotDefined"


class TileNotFoundError(NotFoundError):
    """瓦片坐标越界或该缩放级别不在图层发布范围内。"""

    code = "TILE_NOT_FOUND"
    message = "瓦片不存在"


class StyleVersionUnavailableError(NotFoundError):
    """请求显式指定的 styleVersion 不是当前版本。"""

    code = "STYLE_VERSION_UNAVAILABLE"
    message = "请求的样式版本已失效，请刷新图层元数据"


class UpstreamServiceError(AppError):
    """依赖的只读数据库、对象存储或渲染引擎暂时不可用。"""

    status_code = 503
    code = "UPSTREAM_UNAVAILABLE"
    message = "上游服务暂时不可用"
    ogc_code = "NoApplicableCode"


class DatabaseUnavailableError(UpstreamServiceError):
    """只读 PostGIS / PgBouncer 连接池暂时不可用或查询超时。"""

    code = "DATABASE_UNAVAILABLE"
    message = "只读地理数据库暂时不可用"


class FeatureQueryError(AppError):
    """要素表结构不符合契约或空间查询执行失败。"""

    status_code = 500
    code = "FEATURE_QUERY_FAILED"
    message = "要素查询失败"
    ogc_code = "NoApplicableCode"


class MapRenderError(AppError):
    """Mapnik 加载样式或渲染 PNG 失败。"""

    status_code = 500
    code = "MAP_RENDER_FAILED"
    message = "地图渲染失败"
    ogc_code = "NoApplicableCode"
