"""共享测试夹具：纯内存的目录、仓储、S3、渲染引擎与离线应用实例。"""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from gis_map_server.config import Settings
from gis_map_server.main import create_app
from gis_map_server.metrics import Metrics
from gis_map_server.models import FeatureRecord, LayerRecord
from gis_map_server.storage.s3_client import (
    StorageObjectNotFoundError,
    StoredObject,
)


def make_png(
    width: int = 256, height: int = 256, color: tuple[int, int, int, int] = (255, 0, 0, 255)
) -> bytes:
    """生成测试用 RGBA PNG 字节。"""

    buffer = BytesIO()
    Image.new("RGBA", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def make_layer(**overrides: Any) -> LayerRecord:
    """构造一个 enabled、ready 的矢量测试图层，可覆盖任意字段。"""

    defaults: dict[str, Any] = {
        "id": 1,
        "slug": "parks",
        "name": "测试公园",
        "dataset_id": 10,
        "style_key": "styles/layer_1_v1.xml",
        "style_version": 1,
        "visibility": "public",
        "min_zoom": 0,
        "max_zoom": 20,
        "enabled": True,
        "category": "vector",
        "service_type": "wms_wmts",
        "artifact_key": None,
        "table_name": "gis_data.layer_10",
        "srid": 4326,
        "bbox": (116.0, 39.0, 117.0, 40.0),
        "center_lng": None,
        "center_lat": None,
        "center_alt": None,
        "meta_json": {},
        "status": "ready",
    }
    defaults.update(overrides)
    return LayerRecord(**defaults)


class FakeRepo:
    """可配置结果与故障的异步只读仓储替身。"""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.ping_error: Exception | None = None
        self.feature_info_result: list[FeatureRecord] = []
        self.feature_info_by_layer: dict[str, list[FeatureRecord]] = {}
        self.feature_info_error: Exception | None = None
        self.feature_info_tolerances: list[tuple[str, float | None]] = []
        self.features_result: list[FeatureRecord] = []
        self.features_error: Exception | None = None
        self.mvt_result: bytes = b""
        self.mvt_by_tile: dict[tuple[str, int, int, int], bytes] = {}
        self.mvt_error: Exception | None = None

    async def ping(self, *, timeout_ms: int = 3000) -> None:
        self.calls.append(("ping", timeout_ms))
        if self.ping_error is not None:
            raise self.ping_error

    async def query_feature_info(
        self,
        layer: LayerRecord,
        *,
        lon: float,
        lat: float,
        count: int,
        tolerance_deg: float | None = None,
    ) -> list[FeatureRecord]:
        self.calls.append(("query_feature_info", layer.slug, lon, lat, count))
        self.feature_info_tolerances.append((layer.slug, tolerance_deg))
        if self.feature_info_error is not None:
            raise self.feature_info_error
        records = self.feature_info_by_layer.get(layer.slug, self.feature_info_result)
        return list(records)[:count]

    async def query_features(
        self,
        layer: LayerRecord,
        *,
        count: int,
        start_index: int = 0,
        bbox_wgs84: tuple[float, float, float, float] | None = None,
    ) -> list[FeatureRecord]:
        self.calls.append(("query_features", layer.slug, count, start_index, bbox_wgs84))
        if self.features_error is not None:
            raise self.features_error
        return list(self.features_result)[:count]

    async def query_mvt_tile(self, layer: LayerRecord, z: int, x: int, y: int) -> bytes:
        self.calls.append(("query_mvt_tile", layer.slug, z, x, y))
        if self.mvt_error is not None:
            raise self.mvt_error
        return self.mvt_by_tile.get((layer.slug, z, x, y), self.mvt_result)

    async def query_mvt(self, layer: LayerRecord, z: int, x: int, y: int) -> bytes:
        return await self.query_mvt_tile(layer, z, x, y)


class FakeCatalog:
    """按 slug 提供内存图层元数据的目录替身。"""

    def __init__(self, layers: list[LayerRecord] | None = None) -> None:
        self.layers = {layer.slug: layer for layer in (layers or [])}
        self.get_calls: list[tuple[str, int | None]] = []
        self.closed = False
        self.list_error: Exception | None = None

    async def get_layer(self, slug: str, *, version_hint: int | None = None) -> LayerRecord | None:
        self.get_calls.append((slug, version_hint))
        layer = self.layers.get(slug)
        if layer is None or not layer.is_publishable:
            return None
        return layer

    async def list_layers(self) -> list[LayerRecord]:
        if self.list_error is not None:
            raise self.list_error
        return [layer for layer in self.layers.values() if layer.is_publishable]

    async def close(self) -> None:
        self.closed = True


class FakeStorage:
    """内存 S3 替身：记录瓦片缓存读写，并提供地形/3D Tiles 只读对象流。"""

    def __init__(self, *, tiles_bucket: str = "gis-tiles", styles_bucket: str = "gis-styles"):
        self.tiles_bucket = tiles_bucket
        self.styles_bucket = styles_bucket
        self.tile_gets: list[tuple[int, int, int, int, int]] = []
        self.tile_puts: list[tuple[int, int, int, int, int, bytes]] = []
        self.tiles: dict[str, bytes] = {}
        self.get_error: Exception | None = None
        self.put_error: Exception | None = None
        self.head_error: Exception | None = None
        self.head_calls = 0
        self.closed = False
        self.objects: dict[tuple[str, str], bytes] = {}
        self.object_metadata: dict[tuple[str, str], dict[str, Any]] = {}
        self.open_calls: list[tuple[str, str]] = []
        self.open_error: Exception | None = None
        self.open_errors: dict[tuple[str, str], Exception] = {}

    def get_tile(self, layer_id: int, style_version: int, z: int, x: int, y: int) -> bytes | None:
        key = f"{layer_id}/{style_version}/{z}/{x}/{y}.png"
        self.tile_gets.append((layer_id, style_version, z, x, y))
        if self.get_error is not None:
            raise self.get_error
        return self.tiles.get(key)

    def put_tile(
        self,
        layer_id: int,
        style_version: int,
        z: int,
        x: int,
        y: int,
        png: bytes,
    ) -> None:
        key = f"{layer_id}/{style_version}/{z}/{x}/{y}.png"
        self.tile_puts.append((layer_id, style_version, z, x, y, png))
        if self.put_error is not None:
            raise self.put_error
        self.tiles[key] = png

    def head_styles_bucket(self) -> None:
        self.head_calls += 1
        if self.head_error is not None:
            raise self.head_error

    def open_object(self, bucket: str, key: str) -> StoredObject:
        """模拟 S3Storage.open_object：返回 BytesIO 流与对象元数据。"""

        self.open_calls.append((bucket, key))
        if self.open_error is not None:
            raise self.open_error
        if (bucket, key) in self.open_errors:
            raise self.open_errors[(bucket, key)]
        data = self.objects.get((bucket, key))
        if data is None:
            raise StorageObjectNotFoundError("对象不存在")
        metadata = dict(self.object_metadata.get((bucket, key), {}))
        return StoredObject(
            bucket=bucket,
            key=key,
            body=BytesIO(data),
            content_type=metadata.get("content_type"),
            content_encoding=metadata.get("content_encoding"),
            etag=metadata.get("etag", '"fake-etag"'),
            content_length=metadata.get("content_length", len(data)),
        )

    def get_object(self, bucket: str, key: str, *, max_bytes: int) -> bytes:
        """模拟 S3Storage.get_object：供 WMS GetLegendGraphic 读取样式 XML。"""

        self.open_calls.append((bucket, key))
        if self.open_error is not None:
            raise self.open_error
        if (bucket, key) in self.open_errors:
            raise self.open_errors[(bucket, key)]
        data = self.objects.get((bucket, key))
        if data is None:
            raise StorageObjectNotFoundError("对象不存在")
        if len(data) > max_bytes:
            raise StorageObjectNotFoundError("对象超过体积上限")
        return bytes(data)

    def close(self) -> None:
        self.closed = True


class FakeEngine:
    """可配置图层颜色、调用记录与故障的同步渲染引擎替身。"""

    def __init__(self) -> None:
        self.tile_calls: list[SimpleNamespace] = []
        self.wms_calls: list[SimpleNamespace] = []
        self.colors: dict[str, tuple[int, int, int, int]] = {}
        self.probe_error: Exception | None = None
        self.tile_error: Exception | None = None
        self.wms_error: Exception | None = None
        self.probe_calls = 0

    def probe(self) -> None:
        self.probe_calls += 1
        if self.probe_error is not None:
            raise self.probe_error

    def render_tile(self, layer: LayerRecord, z: int, x: int, y: int, *, scale: int = 1) -> bytes:
        self.tile_calls.append(SimpleNamespace(layer=layer, z=z, x=x, y=y, scale=scale))
        if self.tile_error is not None:
            raise self.tile_error
        color = self.colors.get(layer.slug, (220, 30, 30, 255))
        return make_png(256 * scale, 256 * scale, color)

    def render_wms_layer(
        self,
        layer: LayerRecord,
        bbox: Any,
        crs: str,
        width: int,
        height: int,
        *,
        transparent: bool = True,
    ) -> bytes:
        self.wms_calls.append(
            SimpleNamespace(
                layer=layer,
                bbox=bbox,
                crs=crs,
                width=width,
                height=height,
                transparent=transparent,
            )
        )
        if self.wms_error is not None:
            raise self.wms_error
        color = self.colors.get(layer.slug, (220, 30, 30, 140 if transparent else 255))
        return make_png(width, height, color)


@pytest.fixture
def settings_factory(tmp_path):
    """返回带隔离临时样式目录与默认测试限额的 Settings 工厂。"""

    def factory(**overrides: Any) -> Settings:
        defaults: dict[str, Any] = {
            "app_env": "test",
            "log_access": False,
            "pg_read_password": "unit-test-db-password",
            "s3_access_key": "unit-test-access",
            "s3_secret_key": "unit-test-secret",
            "style_cache_dir": tmp_path / "styles",
            "font_directory": tmp_path / "fonts",
            "tile_cache_backend": "none",
            "metadata_cache_backend": "memory",
            "readiness_timeout_s": 1.0,
        }
        defaults.update(overrides)
        return Settings(_env_file=None, **defaults)

    return factory


@pytest.fixture
def app_factory(settings_factory):
    """构建完全注入 Fake 依赖的 FastAPI 应用上下文，避免任何外部连接。"""

    def factory(
        *,
        settings: Settings | None = None,
        layers: list[LayerRecord] | None = None,
        repo: Any | None = None,
        storage: Any | None = None,
        engine: Any | None = None,
        catalog: Any | None = None,
        metrics: Any | None = None,
    ) -> SimpleNamespace:
        settings = settings or settings_factory()
        repo = repo if repo is not None else FakeRepo()
        catalog = catalog if catalog is not None else FakeCatalog(layers or [])
        storage = (
            storage
            if storage is not None
            else FakeStorage(
                tiles_bucket=settings.s3_tiles_bucket, styles_bucket=settings.s3_styles_bucket
            )
        )
        engine = engine if engine is not None else FakeEngine()
        metrics = metrics if metrics is not None else Metrics()
        app = create_app(
            settings=settings,
            catalog=catalog,
            repo=repo,
            storage=storage,
            engine=engine,
            metrics=metrics,
        )
        return SimpleNamespace(
            app=app,
            settings=settings,
            repo=repo,
            catalog=catalog,
            storage=storage,
            engine=engine,
            metrics=metrics,
        )

    return factory
