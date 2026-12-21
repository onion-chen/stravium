"""Mapnik 渲染引擎：进程内 Map LRU、字体注册、PNG 瓦片与 WMS 图层渲染。

Mapnik 的 ``Map`` 对象不是线程安全的。本服务以 Gunicorn 多进程横向扩展，并在单个
Worker 进程内用一把可重入锁串行化所有 ``Map`` 的加载、变更视口与渲染操作；缓存键为
``(layer_id, style_version)``，控制面递增版本号后会自然命中新的缓存项，无需跨节点广播。
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from gis_map_server.config import Settings
from gis_map_server.errors import AppError, MapRenderError, UpstreamServiceError
from gis_map_server.logging_setup import get_logger, redact_secrets
from gis_map_server.metrics import Metrics, get_metrics
from gis_map_server.models import LayerRecord
from gis_map_server.render.projection import TILE_SIZE, BBox, xyz_to_bbox
from gis_map_server.render.style_loader import (
    StyleLoader,
    StyleLoadError,
    StyleResourceNotFoundError,
    StyleStorageError,
    StyleValidationError,
)
from gis_map_server.storage.s3_client import configure_gdal_s3_environment

logger = get_logger(__name__)

__all__ = ["MapnikEngine"]


@dataclass(slots=True)
class _CachedMap:
    """缓存项保存 Mapnik Map 与样式原始背景色，后者在渲染透明 WMS 前需被还原。"""

    map: Any
    background: Any


class MapnikEngine:
    """可注入 Mapnik 模块的进程内渲染引擎，所有 Map 访问都由实例锁保护。"""

    def __init__(
        self,
        settings: Settings,
        *,
        storage: Any | None = None,
        loader: StyleLoader | Any | None = None,
        metrics: Metrics | None = None,
        mapnik_module: Any | None = None,
    ) -> None:
        if loader is None and storage is None:
            raise ValueError("MapnikEngine 需要 storage 或 loader")
        self._settings = settings
        self._loader = loader if loader is not None else StyleLoader(settings, storage)
        self._metrics = metrics if metrics is not None else get_metrics()
        self._mapnik = mapnik_module
        self._lock = threading.RLock()
        self._cache: OrderedDict[tuple[int, int], _CachedMap] = OrderedDict()
        self._fonts_registered = False

    # ------------------------------------------------------------------
    # 启动与诊断
    # ------------------------------------------------------------------

    def _backend(self) -> Any:
        """惰性导入 python-mapnik，避免未安装绑定时影响模块导入与单元测试。"""

        if self._mapnik is None:
            try:
                import mapnik  # type: ignore[import-not-found]
            except ImportError as exc:
                raise MapRenderError(
                    "Mapnik Python 绑定不可用，请使用包含 python3-mapnik 的镜像"
                ) from exc
            self._mapnik = mapnik
        return self._mapnik

    def register_fonts(self) -> None:
        """配置 GDAL S3 环境并注册 ``FONT_DIRECTORY`` 下的字体，进程生命周期内只执行一次。"""

        with self._lock:
            if self._fonts_registered:
                return
            configure_gdal_s3_environment(self._settings)
            mapnik = self._backend()
            directory = self._settings.font_directory
            if not directory.is_dir():
                raise MapRenderError(f"字体目录不存在: {directory}")
            try:
                registered = mapnik.FontEngine.register_fonts(str(directory), True)
            except Exception as exc:  # pragma: no cover - 依赖本机 Mapnik 行为
                raise MapRenderError("Mapnik 注册字体失败") from exc
            if registered is False:
                logger.warning("mapnik_font_registration_empty", font_directory=str(directory))
            self._fonts_registered = True
            logger.info("mapnik_fonts_registered", font_directory=str(directory))

    def probe(self) -> None:
        """只读就绪探针：确认 Mapnik 绑定可导入；不可用时抛 ``MapRenderError``。"""

        self._backend()

    @property
    def cache_size(self) -> int:
        """返回当前 Worker 内缓存的 Map 数量。"""

        with self._lock:
            return len(self._cache)

    def clear_cache(self) -> None:
        """清空进程内 Map 缓存并同步 Gauge（诊断或测试使用）。"""

        with self._lock:
            self._cache.clear()
            self._metrics.map_cache_entries.set(0)

    # ------------------------------------------------------------------
    # Map 加载与 LRU
    # ------------------------------------------------------------------

    def _secrets(self) -> tuple[str, ...]:
        """返回日志脱敏所需的本服务敏感值。"""

        return (
            self._settings.pg_read_password.get_secret_value(),
            self._settings.s3_access_key.get_secret_value(),
            self._settings.s3_secret_key.get_secret_value(),
        )

    def _load_style(self, layer: LayerRecord) -> Any:
        """调用样式加载器并把样式层异常映射为对外的应用层异常。"""

        try:
            return self._loader.load(layer)
        except StyleResourceNotFoundError as exc:
            logger.error(
                "style_resource_missing",
                layer=layer.slug,
                style_key=layer.style_key,
                style_version=layer.style_version,
                error=str(exc),
            )
            raise MapRenderError("图层样式资源缺失") from exc
        except StyleStorageError as exc:
            logger.warning(
                "style_storage_unavailable",
                layer=layer.slug,
                style_version=layer.style_version,
                error_type=type(exc).__name__,
            )
            raise UpstreamServiceError("样式对象存储暂时不可用") from exc
        except StyleValidationError as exc:
            logger.error(
                "style_validation_failed",
                layer=layer.slug,
                style_key=layer.style_key,
                style_version=layer.style_version,
                error=str(exc),
            )
            raise MapRenderError("图层样式未通过安全校验") from exc
        except StyleLoadError as exc:
            logger.error(
                "style_load_failed",
                layer=layer.slug,
                style_version=layer.style_version,
                error_type=type(exc).__name__,
            )
            raise MapRenderError("图层样式加载失败") from exc

    def _get_or_load(self, layer: LayerRecord) -> _CachedMap:
        """在调用方持锁的前提下命中 LRU，或用当前 ``style_version`` 从 S3 加载新 Map。"""

        key = (layer.id, layer.style_version)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            self._metrics.map_cache_hits.inc()
            return cached

        self._metrics.map_cache_misses.inc()
        if not self._fonts_registered:
            self.register_fonts()
        loaded = self._load_style(layer)
        mapnik = self._backend()
        try:
            map_object = mapnik.Map(TILE_SIZE, TILE_SIZE)
            mapnik.load_map_from_string(map_object, loaded.xml, False, str(loaded.base_path))
            background = map_object.background
            if background is None:
                # 控制面 MapnikStyleBuilder 不写 <Map background-color>；python-mapnik 此时返回
                # None，而回写 None 会抛 ArgumentError。按 Mapnik 默认透明背景显式存储，
                # 保证瓦片渲染与 WMS 透明/非透明切换后都能恢复一致背景。
                background = mapnik.Color(0, 0, 0, 0)
            entry = _CachedMap(map=map_object, background=background)
        except Exception as exc:
            safe_message = redact_secrets(str(exc), self._secrets())[:500]
            logger.error(
                "mapnik_style_load_failed",
                layer=layer.slug,
                style_key=layer.style_key,
                style_version=layer.style_version,
                error_type=type(exc).__name__,
                error=safe_message,
            )
            raise MapRenderError("Mapnik 加载样式失败") from exc

        self._cache[key] = entry
        self._cache.move_to_end(key)
        while len(self._cache) > self._settings.map_cache_size:
            self._cache.popitem(last=False)
        self._metrics.map_cache_entries.set(len(self._cache))
        logger.info(
            "mapnik_style_loaded",
            layer=layer.slug,
            style_key=layer.style_key,
            style_version=layer.style_version,
            svg_assets=len(loaded.assets),
            cache_entries=len(self._cache),
        )
        return entry

    # ------------------------------------------------------------------
    # 渲染
    # ------------------------------------------------------------------

    @staticmethod
    def _encode_png(image: Any) -> bytes:
        """把 Mapnik Image 编码为 PNG 字节并检查返回值类型。"""

        payload = image.tostring("png")
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise MapRenderError("Mapnik 返回了非二进制的 PNG 数据")
        return bytes(payload)

    def _log_render_failure(self, layer: LayerRecord, exc: Exception) -> None:
        """记录脱敏后的渲染错误；不在日志中输出 XML、SQL 或凭据。"""

        safe_message = redact_secrets(str(exc), self._secrets())[:500]
        logger.error(
            "mapnik_render_failed",
            layer=layer.slug,
            style_version=layer.style_version,
            error_type=type(exc).__name__,
            error=safe_message,
        )

    def render_tile(self, layer: LayerRecord, z: int, x: int, y: int, *, scale: int = 1) -> bytes:
        """渲染 256×256（或 ``@2x`` 512×512）Web Mercator XYZ/XYZ@2x PNG 瓦片。

        ``scale`` 只接受 1 或 2；缓冲像素随倍率同比放大，使文字标注跨瓦片放置策略一致。
        调用方负责校验 z/x/y 与图层缩放范围，本方法再调用 ``xyz_to_bbox`` 做防御性校验。
        """

        if scale not in (1, 2):
            raise ValueError("scale 只支持 1 或 2")
        bbox: BBox = xyz_to_bbox(z, x, y)
        width = TILE_SIZE * scale
        with self._lock:
            started = time.perf_counter()
            try:
                entry = self._get_or_load(layer)
                mapnik = self._backend()
                map_object = entry.map
                map_object.resize(width, width)
                map_object.srs = "epsg:3857"
                map_object.buffer_size = self._settings.tile_buffer_size * scale
                map_object.background = entry.background
                map_object.zoom_to_box(mapnik.Box2d(bbox.minx, bbox.miny, bbox.maxx, bbox.maxy))
                image = mapnik.Image(width, width)
                mapnik.render(map_object, image)
                return self._encode_png(image)
            except AppError:
                raise
            except Exception as exc:  # pragma: no cover - 依赖本机 Mapnik 行为
                self._log_render_failure(layer, exc)
                raise MapRenderError("Mapnik 渲染瓦片失败") from exc
            finally:
                self._metrics.render_duration.labels(endpoint="tiles").observe(
                    max(0.0, time.perf_counter() - started)
                )

    def render_wms_layer(
        self,
        layer: LayerRecord,
        bbox: BBox,
        crs: str,
        width: int,
        height: int,
        *,
        transparent: bool = True,
    ) -> bytes:
        """按给定 CRS、BBOX 与像素尺寸渲染单个 WMS 图层为 RGBA PNG。

        API 层负责校验尺寸、CRS 与 BBOX 并负责多图层叠加；本方法只设置当前 Map 的视口
        与背景。``transparent=True`` 时强制透明背景，否则恢复样式 XML 的原始背景色。
        """

        if crs not in {"EPSG:4326", "EPSG:3857"}:
            raise ValueError("仅支持 EPSG:4326 与 EPSG:3857")
        if (
            isinstance(width, bool)
            or isinstance(height, bool)
            or not isinstance(width, int)
            or not isinstance(height, int)
            or width < 1
            or height < 1
            or width > self._settings.max_map_width
            or height > self._settings.max_map_height
        ):
            raise ValueError("GetMap 尺寸超出引擎限制")
        srs = "epsg:4326" if crs == "EPSG:4326" else "epsg:3857"
        with self._lock:
            started = time.perf_counter()
            try:
                entry = self._get_or_load(layer)
                mapnik = self._backend()
                map_object = entry.map
                map_object.resize(width, height)
                map_object.srs = srs
                map_object.buffer_size = 0
                map_object.background = (
                    mapnik.Color(0, 0, 0, 0) if transparent else entry.background
                )
                map_object.zoom_to_box(mapnik.Box2d(bbox.minx, bbox.miny, bbox.maxx, bbox.maxy))
                image = mapnik.Image(width, height)
                mapnik.render(map_object, image)
                return self._encode_png(image)
            except AppError:
                raise
            except Exception as exc:  # pragma: no cover - 依赖本机 Mapnik 行为
                self._log_render_failure(layer, exc)
                raise MapRenderError("Mapnik 渲染 WMS 图层失败") from exc
            finally:
                self._metrics.render_duration.labels(endpoint="wms").observe(
                    max(0.0, time.perf_counter() - started)
                )
