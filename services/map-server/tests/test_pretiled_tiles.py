"""预切片影像瓦片直出测试：MIME/缓存/ETag/304/HEAD、格式解析与回退、路径安全与错误映射。

语义契约（与 ``api/tiles.py`` 模块文档一致）：

* 请求扩展名仅允许小写 ``png`` / ``webp`` / ``jpg``；``jpeg`` 与未知扩展名在访问 S3
  前返回 400 ``INVALID_PARAMETER``。非预切片图层仅允许 ``png``，其它扩展名 400。
* 预切片图层的元数据合法格式（``tileFormat`` 优先，兼容 ``format``）是权威主格式，
  候选对象 Key 顺序为“元数据格式 → 请求扩展名”并去重；仅对象缺失（404）时尝试下一个
  候选，存储故障不触发回退。元数据缺失时仅尝试请求扩展名。
* 预切片 ``@2x`` 返回 400；越界坐标/缩放与全部候选缺失返回 404 ``TILE_NOT_FOUND``，
  不生成透明瓦片、不访问 S3；非法 ``artifact_key`` 返回 404 ``LAYER_NOT_FOUND`` 且不
  访问 S3。
* 预切片直出不调用 Mapnik、不读/写 S3 二级瓦片缓存；指标 ``gis_tile_requests_total``
  对预切片响应记 ``cache_status='bypass'``，每个请求只记一次。
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import make_layer, make_png
from gis_map_server.api.common import IMMUTABLE_CACHE_CONTROL, SHORT_CACHE_CONTROL
from gis_map_server.storage.s3_client import StorageUnavailableError

PNG_BYTES = make_png(8, 8, (11, 22, 33, 255))
WEBP_BYTES = b"RIFF\x1a\x00\x00\x00WEBPpretiled-webp"
JPG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIFpretiled-jpg\xff\xd9"
SAMPLES: dict[str, tuple[bytes, str, str]] = {
    "png": (PNG_BYTES, "image/png", '"etag-png"'),
    "webp": (WEBP_BYTES, "image/webp", '"etag-webp"'),
    "jpg": (JPG_BYTES, "image/jpeg", '"etag-jpg"'),
}


def _pretiled_layer(**overrides: Any):
    """构造 ``wms_wmts`` 预切片影像图层；可覆盖任意 LayerRecord 字段。"""

    defaults: dict[str, Any] = {
        "id": 31,
        "slug": "ortho",
        "name": "正射影像",
        "dataset_id": 41,
        "style_key": None,
        "style_version": 5,
        "category": "imagery",
        "service_type": "wms_wmts",
        "artifact_key": "tiles/41",
        "min_zoom": 0,
        "max_zoom": 18,
        "meta_json": {"tileFormat": "png"},
    }
    defaults.update(overrides)
    return make_layer(**defaults)


def _ctx(app_factory, *layers: Any, settings: Any | None = None):
    """构建应用上下文，并挂载向 ``S3_COG_BUCKET`` 写入对象的 ``put_cog`` 辅助。"""

    ctx = app_factory(settings=settings, layers=list(layers) or [_pretiled_layer()])

    def put_cog(key: str, data: bytes, **metadata: Any) -> None:
        pair = (ctx.settings.s3_cog_bucket, key)
        ctx.storage.objects[pair] = data
        ctx.storage.object_metadata[pair] = metadata

    ctx.put_cog = put_cog
    return ctx


def _tile_metric(ctx: Any, cache_status: str, http_status: str) -> float:
    """读取 ``gis_tile_requests_total`` 样本值；未创建时视为 0。"""

    value = ctx.metrics.registry.get_sample_value(
        "gis_tile_requests_total",
        {"endpoint": "tiles", "cache_status": cache_status, "http_status": http_status},
    )
    return 0.0 if value is None else float(value)


# ---------------------------------------------------------------------------
# 直出、头与隔离性
# ---------------------------------------------------------------------------


def test_pretiled_png_webp_jpg_direct_stream_without_engine_or_tile_cache(
    app_factory, settings_factory
):
    settings = settings_factory(tile_cache_backend="s3")
    # 无元数据声明：每个请求只按 URL 扩展名直读对应对象，验证三种扩展名的 MIME/直传。
    layer = _pretiled_layer(style_key="styles/must-not-be-read.xml", meta_json={})
    ctx = _ctx(app_factory, layer, settings=settings)
    ctx.engine.tile_error = RuntimeError("Mapnik must not render pre-tiled layers")
    for ext, (payload, _mime, etag) in SAMPLES.items():
        # 对象元数据故意写入错误 Content-Type，验证 MIME 由实际扩展名决定。
        ctx.put_cog(
            f"tiles/41/3/2/1.{ext}",
            payload,
            etag=etag,
            content_type="application/x-wrong",
        )
    # 预置同 Key 的二级瓦片缓存：预切片分支不得命中、改写或删除它。
    ctx.storage.tiles["31/5/3/2/1.png"] = b"stale-tile-cache"

    with TestClient(ctx.app) as client:
        for ext, (payload, mime, etag) in SAMPLES.items():
            response = client.get(f"/tiles/ortho/3/2/1.{ext}")
            assert response.status_code == 200, response.text
            assert response.content == payload
            assert response.headers["content-type"] == mime
            assert response.headers["etag"] == etag
            assert response.headers["cache-control"] == SHORT_CACHE_CONTROL
            assert response.headers["content-length"] == str(len(payload))
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["x-trace-id"]

        versioned = client.get("/tiles/ortho/3/2/1.png?v=5")
        assert versioned.status_code == 200
        assert versioned.content == PNG_BYTES
        assert versioned.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert versioned.headers["etag"] == '"etag-png"'

        stale = client.get("/tiles/ortho/3/2/1.png?v=4")
        assert stale.status_code == 404
        assert stale.json()["error"]["code"] == "STYLE_VERSION_UNAVAILABLE"
        assert stale.headers["cache-control"] == "no-store"

    assert ctx.engine.tile_calls == []
    assert ctx.storage.tile_gets == []
    assert ctx.storage.tile_puts == []
    assert ctx.storage.tiles == {"31/5/3/2/1.png": b"stale-tile-cache"}
    assert ctx.storage.open_calls == [
        ("gis-cog", "tiles/41/3/2/1.png"),
        ("gis-cog", "tiles/41/3/2/1.webp"),
        ("gis-cog", "tiles/41/3/2/1.jpg"),
        ("gis-cog", "tiles/41/3/2/1.png"),
    ]
    assert ctx.catalog.get_calls == [
        ("ortho", None),
        ("ortho", None),
        ("ortho", None),
        ("ortho", 5),
        ("ortho", 4),
    ]
    assert _tile_metric(ctx, "bypass", "200") == 4.0
    assert _tile_metric(ctx, "none", "404") == 1.0


def test_pretiled_artifact_key_trailing_slash_is_normalized(app_factory):
    layer = _pretiled_layer(artifact_key="tiles/41/", meta_json={"tileFormat": "webp"})
    ctx = _ctx(app_factory, layer)
    ctx.put_cog("tiles/41/1/0/0.webp", WEBP_BYTES, etag='"trailing"')
    # 元数据声明 webp，即使请求 .png 也只读取权威的 .webp 一个对象。
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/1/0/0.png")
    assert response.status_code == 200
    assert response.content == WEBP_BYTES
    assert response.headers["content-type"] == "image/webp"
    assert response.headers["etag"] == '"trailing"'
    assert ctx.storage.open_calls == [("gis-cog", "tiles/41/1/0/0.webp")]
    assert ctx.engine.tile_calls == []


# ---------------------------------------------------------------------------
# 元数据格式优先与回退
# ---------------------------------------------------------------------------


def test_metadata_format_is_primary_and_avoids_double_s3_get(app_factory):
    layer = _pretiled_layer(meta_json={"tileFormat": "webp"})
    ctx = _ctx(app_factory, layer)
    # 两个候选对象都存在时，权威元数据 webp 胜出且只打开一个对象。
    ctx.put_cog("tiles/41/2/1/0.webp", WEBP_BYTES, etag='"meta-webp"')
    ctx.put_cog("tiles/41/2/1/0.png", PNG_BYTES, etag='"url-png"')
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/2/1/0.png")
        explicit = client.get("/tiles/ortho/2/1/0.webp")
    for result in (response, explicit):
        assert result.status_code == 200
        assert result.content == WEBP_BYTES
        assert result.headers["content-type"] == "image/webp"
        assert result.headers["etag"] == '"meta-webp"'
    assert ctx.storage.open_calls == [
        ("gis-cog", "tiles/41/2/1/0.webp"),
        ("gis-cog", "tiles/41/2/1/0.webp"),
    ]
    assert _tile_metric(ctx, "bypass", "200") == 2.0
    assert ctx.engine.tile_calls == []


def test_metadata_jpg_primary_is_served_for_png_url_in_one_open(app_factory):
    layer = _pretiled_layer(meta_json={"tileFormat": "jpg"})
    ctx = _ctx(app_factory, layer)
    ctx.put_cog("tiles/41/2/1/0.jpg", JPG_BYTES, etag='"meta-jpg"')
    ctx.put_cog("tiles/41/2/1/0.png", PNG_BYTES, etag='"url-png"')
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/2/1/0.png")
    assert response.status_code == 200
    assert response.content == JPG_BYTES
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["etag"] == '"meta-jpg"'
    assert ctx.storage.open_calls == [("gis-cog", "tiles/41/2/1/0.jpg")]


def test_missing_metadata_format_object_falls_back_to_requested_ext(app_factory):
    layer = _pretiled_layer(meta_json={"tileFormat": "webp"})
    ctx = _ctx(app_factory, layer)
    # 元数据声明 webp，但对象实际仍是旧的 png：先读 webp 缺失，再回退 png。
    ctx.put_cog("tiles/41/1/0/0.png", PNG_BYTES, etag='"fallback-png"')
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/1/0/0.png")
    assert response.status_code == 200
    assert response.content == PNG_BYTES
    # MIME 按实际命中的 png 对象设置，而不是请求扩展名或元数据 webp。
    assert response.headers["content-type"] == "image/png"
    assert response.headers["etag"] == '"fallback-png"'
    assert ctx.storage.open_calls == [
        ("gis-cog", "tiles/41/1/0/0.webp"),
        ("gis-cog", "tiles/41/1/0/0.png"),
    ]
    assert _tile_metric(ctx, "bypass", "200") == 1.0
    assert ctx.engine.tile_calls == []


def test_format_field_is_compatible_when_tileFormat_is_absent(app_factory):
    layer = _pretiled_layer(meta_json={"format": "webp"})
    ctx = _ctx(app_factory, layer)
    ctx.put_cog("tiles/41/2/1/0.png", PNG_BYTES, etag='"format-fallback"')
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/2/1/0.png")
    assert response.status_code == 200
    assert response.content == PNG_BYTES
    assert response.headers["content-type"] == "image/png"
    assert ctx.storage.open_calls == [
        ("gis-cog", "tiles/41/2/1/0.webp"),
        ("gis-cog", "tiles/41/2/1/0.png"),
    ]


def test_valid_tileFormat_takes_precedence_over_format_field(app_factory):
    layer = _pretiled_layer(meta_json={"tileFormat": "webp", "format": "jpg"})
    ctx = _ctx(app_factory, layer)
    # 仅存在 .jpg：tileFormat=webp 合法，因此候选只有 webp、png，不会尝试 format=jpg。
    ctx.put_cog("tiles/41/1/0/0.jpg", JPG_BYTES)
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/1/0/0.png")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TILE_NOT_FOUND"
    assert ctx.storage.open_calls == [
        ("gis-cog", "tiles/41/1/0/0.webp"),
        ("gis-cog", "tiles/41/1/0/0.png"),
    ]


def test_invalid_tileFormat_falls_through_to_format_field(app_factory):
    layer = _pretiled_layer(meta_json={"tileFormat": "avif", "format": " JPG "})
    ctx = _ctx(app_factory, layer)
    ctx.put_cog("tiles/41/1/0/0.jpg", JPG_BYTES, etag='"format-only"')
    ctx.put_cog("tiles/41/1/0/0.png", PNG_BYTES)
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/1/0/0.png")
    assert response.status_code == 200
    assert response.content == JPG_BYTES
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["etag"] == '"format-only"'
    assert ctx.storage.open_calls == [("gis-cog", "tiles/41/1/0/0.jpg")]


@pytest.mark.parametrize(
    ("meta_json", "request_ext", "stored_ext", "expected_ext", "expected_open_exts"),
    [
        # jpeg 元数据：.jpeg 与 .jpg 对象 Key 都考虑，按 jpeg -> jpg 顺序。
        ({"tileFormat": "jpeg"}, "png", "jpeg", "jpeg", ["jpeg"]),
        ({"tileFormat": "jpeg"}, "png", "jpg", "jpg", ["jpeg", "jpg"]),
        ({"tileFormat": "jpeg"}, "png", "png", "png", ["jpeg", "jpg", "png"]),
        # 请求 jpg 与元数据 jpeg 是同一别名族：去重后只探测 jpeg、jpg。
        ({"tileFormat": "jpeg"}, "jpg", "jpg", "jpg", ["jpeg", "jpg"]),
        ({"tileFormat": "JPEG"}, "webp", "jpg", "jpg", ["jpeg", "jpg"]),
        # 大小写/空白/前导点归一，jpg/webp 元数据只探测对应后缀。
        ({"tileFormat": " PNG "}, "webp", "png", "png", ["png"]),
        ({"tileFormat": ".webp"}, "png", "webp", "webp", ["webp"]),
    ],
)
def test_metadata_jpeg_and_format_aliases_candidate_order(
    app_factory,
    meta_json,
    request_ext,
    stored_ext,
    expected_ext,
    expected_open_exts,
):
    payload, mime, etag = SAMPLES["jpg" if expected_ext == "jpeg" else expected_ext]
    layer = _pretiled_layer(meta_json=meta_json)
    ctx = _ctx(app_factory, layer)
    ctx.put_cog(f"tiles/41/1/0/0.{stored_ext}", payload, etag=etag)
    with TestClient(ctx.app) as client:
        response = client.get(f"/tiles/ortho/1/0/0.{request_ext}")
    assert response.status_code == 200, response.text
    assert response.content == payload
    assert response.headers["content-type"] == mime
    assert response.headers["etag"] == etag
    assert ctx.storage.open_calls == [
        ("gis-cog", f"tiles/41/1/0/0.{item}") for item in expected_open_exts
    ]
    assert _tile_metric(ctx, "bypass", "200") == 1.0


@pytest.mark.parametrize(
    "meta_json",
    [
        {},
        None,
        {"tileFormat": None},
        {"tileFormat": 123, "format": ["webp"]},
        {"tileFormat": "gif", "format": "bmp"},
        {"tileFormat": "avif"},
    ],
)
def test_no_valid_metadata_uses_requested_ext_only(app_factory, meta_json):
    layer = _pretiled_layer(meta_json=meta_json)
    ctx = _ctx(app_factory, layer)
    ctx.put_cog("tiles/41/1/0/0.png", PNG_BYTES, etag='"no-meta"')
    with TestClient(ctx.app) as client:
        hit = client.get("/tiles/ortho/1/0/0.png")
        ctx.put_cog("tiles/41/1/0/1.png", PNG_BYTES)
        missing = client.get("/tiles/ortho/1/0/1.webp")
    assert hit.status_code == 200
    assert hit.content == PNG_BYTES
    assert hit.headers["etag"] == '"no-meta"'
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "TILE_NOT_FOUND"
    # 只尝试请求扩展名，绝不猜测元数据格式。
    assert ctx.storage.open_calls == [
        ("gis-cog", "tiles/41/1/0/0.png"),
        ("gis-cog", "tiles/41/1/0/1.webp"),
    ]


# ---------------------------------------------------------------------------
# 缺失对象、存储错误与指标
# ---------------------------------------------------------------------------


def test_missing_objects_after_all_candidates_is_tile_not_found(app_factory):
    layer = _pretiled_layer(meta_json={"tileFormat": "webp"})
    ctx = _ctx(app_factory, layer)
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/3/2/1.png")
    assert response.status_code == 404
    payload = response.json()
    assert payload["error"]["code"] == "TILE_NOT_FOUND"
    assert payload["error"]["message"] == "瓦片不存在"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-trace-id"] == payload["error"]["traceId"]
    # 不泄露内部桶名或对象 Key。
    assert "gis-cog" not in response.text
    assert "tiles/41" not in response.text
    assert ctx.storage.open_calls == [
        ("gis-cog", "tiles/41/3/2/1.webp"),
        ("gis-cog", "tiles/41/3/2/1.png"),
    ]
    assert ctx.engine.tile_calls == []
    assert ctx.storage.tile_gets == []
    assert ctx.storage.tile_puts == []
    assert _tile_metric(ctx, "bypass", "404") == 1.0


def test_storage_error_on_metadata_candidate_does_not_fall_back(app_factory):
    layer = _pretiled_layer(meta_json={"tileFormat": "webp"})
    ctx = _ctx(app_factory, layer)
    ctx.put_cog("tiles/41/1/0/0.png", PNG_BYTES)
    ctx.storage.open_errors[("gis-cog", "tiles/41/1/0/0.webp")] = StorageUnavailableError(
        "rustfs down"
    )
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/1/0/0.png")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert response.headers["cache-control"] == "no-store"
    assert "rustfs down" not in response.text
    assert "gis-cog" not in response.text
    # 主候选是存储故障而非对象缺失：不得继续尝试请求扩展名。
    assert ctx.storage.open_calls == [("gis-cog", "tiles/41/1/0/0.webp")]
    assert ctx.engine.tile_calls == []
    assert _tile_metric(ctx, "bypass", "503") == 1.0


def test_storage_error_on_fallback_candidate_is_upstream_unavailable(app_factory):
    layer = _pretiled_layer(meta_json={"tileFormat": "webp"})
    ctx = _ctx(app_factory, layer)
    ctx.storage.open_errors[("gis-cog", "tiles/41/1/0/0.png")] = StorageUnavailableError(
        "rustfs down"
    )
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/1/0/0.png")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert ctx.storage.open_calls == [
        ("gis-cog", "tiles/41/1/0/0.webp"),
        ("gis-cog", "tiles/41/1/0/0.png"),
    ]
    assert _tile_metric(ctx, "bypass", "503") == 1.0


def test_unconditional_storage_unavailable_returns_503(app_factory):
    ctx = _ctx(app_factory)
    ctx.put_cog("tiles/41/1/0/0.png", PNG_BYTES)
    ctx.storage.open_error = StorageUnavailableError("rustfs down")
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/1/0/0.png")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert "rustfs down" not in response.text
    assert "unit-test-secret" not in response.text
    assert ctx.storage.open_calls == [("gis-cog", "tiles/41/1/0/0.png")]
    assert ctx.engine.tile_calls == []
    assert ctx.storage.tile_gets == []
    assert _tile_metric(ctx, "bypass", "503") == 1.0


# ---------------------------------------------------------------------------
# ETag / 304 / HEAD
# ---------------------------------------------------------------------------


def test_pretiled_etag_304_and_head_semantics(app_factory):
    layer = _pretiled_layer(meta_json={"tileFormat": "webp"})
    ctx = _ctx(app_factory, layer)
    ctx.put_cog("tiles/41/2/1/0.webp", WEBP_BYTES, etag='"pretiled-etag"')

    with TestClient(ctx.app) as client:
        head = client.head("/tiles/ortho/2/1/0.png")
        assert head.status_code == 200
        assert head.content == b""
        assert head.headers["content-type"] == "image/webp"
        assert head.headers["content-length"] == str(len(WEBP_BYTES))
        assert head.headers["etag"] == '"pretiled-etag"'
        assert head.headers["cache-control"] == SHORT_CACHE_CONTROL

        head_versioned = client.head("/tiles/ortho/2/1/0.png?v=5")
        assert head_versioned.status_code == 200
        assert head_versioned.content == b""
        assert head_versioned.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert head_versioned.headers["etag"] == '"pretiled-etag"'

        head_not_modified = client.head(
            "/tiles/ortho/2/1/0.png", headers={"If-None-Match": '"pretiled-etag"'}
        )
        assert head_not_modified.status_code == 304
        assert head_not_modified.content == b""
        assert head_not_modified.headers["etag"] == '"pretiled-etag"'

        get = client.get("/tiles/ortho/2/1/0.webp?v=5")
        assert get.status_code == 200
        assert get.content == WEBP_BYTES
        assert get.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL

        weak_match = client.get(
            "/tiles/ortho/2/1/0.png?v=5",
            headers={"If-None-Match": 'W/"pretiled-etag"'},
        )
        assert weak_match.status_code == 304
        assert weak_match.content == b""
        assert weak_match.headers["etag"] == '"pretiled-etag"'
        assert weak_match.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL

        wildcard = client.get(
            "/tiles/ortho/2/1/0.png",
            headers={"If-None-Match": '"other", *'},
        )
        assert wildcard.status_code == 304
        assert wildcard.headers["cache-control"] == SHORT_CACHE_CONTROL

        mismatch = client.get(
            "/tiles/ortho/2/1/0.png",
            headers={"If-None-Match": '"stale-etag"'},
        )
        assert mismatch.status_code == 200
        assert mismatch.content == WEBP_BYTES

    # 每次 GET/HEAD 都按权威元数据读取 .webp；304 也先读对象以取得/比较 ETag。
    assert ctx.storage.open_calls == [("gis-cog", "tiles/41/2/1/0.webp")] * 7
    assert ctx.storage.tile_gets == []
    assert ctx.storage.tile_puts == []
    assert ctx.engine.tile_calls == []
    # 7 个请求恰好各记一次指标：4×200 + 3×304。
    assert _tile_metric(ctx, "bypass", "200") == 4.0
    assert _tile_metric(ctx, "bypass", "304") == 3.0


def test_pretiled_head_on_missing_object_returns_404(app_factory):
    ctx = _ctx(app_factory)
    with TestClient(ctx.app) as client:
        response = client.head("/tiles/ortho/9/9/9.png")
    assert response.status_code == 404
    assert response.content == b""
    assert ctx.storage.open_calls == [("gis-cog", "tiles/41/9/9/9.png")]
    assert _tile_metric(ctx, "bypass", "404") == 1.0


# ---------------------------------------------------------------------------
# 路径与 artifact_key 安全
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_artifact_key",
    [
        "tiles/",
        "tiles/../secret",
        "tiles/41/../../secret.png",
        "tiles/41/..",
        "tiles/41/%2e%2e/secret.png",
        "tiles/41/%252e%252e/secret.png",
        "tiles//41",
        "tiles/41/./0",
        "tiles/41\\..\\secret",
        "tiles/41/vsis3/raw",
        "tiles/41 ",
        "tiles/41\x00",
        "tiles/41\n",
    ],
)
def test_malicious_or_unusable_pretiled_artifact_key_is_layer_not_found(
    app_factory, bad_artifact_key
):
    layer = _pretiled_layer(artifact_key=bad_artifact_key)
    ctx = _ctx(app_factory, layer)
    ctx.put_cog("tiles/41/1/0/0.png", PNG_BYTES)
    ctx.put_cog("secret", PNG_BYTES)
    with TestClient(ctx.app) as client:
        response = client.get("/tiles/ortho/1/0/0.png")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "LAYER_NOT_FOUND"
    assert response.headers["cache-control"] == "no-store"
    assert ctx.storage.open_calls == []
    assert ctx.engine.tile_calls == []
    assert ctx.storage.tile_gets == []
    assert _tile_metric(ctx, "bypass", "404") == 1.0


@pytest.mark.parametrize(
    "path",
    [
        "/tiles/ortho/1/0/%2e%2e%2fsecret.png",
        "/tiles/ortho/1/0/..%2f..%2fsecret.png",
        "/tiles/ortho/1/0/%252e%252e/secret.png",
        "/tiles/ortho/1/0/..%5c..%5csecret.png",
        "/tiles/ortho/1/0/0.png%00.png",
        "/tiles/ortho/1/0/0@2x@2x.png",
        "/tiles/ortho/1/0/0@3x.png",
        "/tiles/ortho/1/0/0..png",
        "/tiles/ortho/1/0/0.png/extra",
        "/tiles/ortho/1/0/0.webp%2f..%2fsecret",
    ],
)
def test_pretiled_tile_url_rejects_traversal_and_malformed_coordinates(app_factory, path):
    ctx = _ctx(app_factory)
    ctx.put_cog("tiles/41/1/0/0.png", PNG_BYTES)
    ctx.put_cog("secret", PNG_BYTES)
    with TestClient(ctx.app) as client:
        response = client.get(path)
    assert response.status_code in (400, 404), (path, response.status_code, response.text)
    assert ctx.storage.open_calls == []
    assert ctx.engine.tile_calls == []
    for bucket, key in ctx.storage.open_calls:
        assert bucket == "gis-cog"
        assert key.startswith("tiles/41/")


# ---------------------------------------------------------------------------
# 坐标越界、@2x 与错误映射
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/tiles/ortho/1/0/0.png",  # z < min_zoom (2)
        "/tiles/ortho/6/0/0.png",  # z > max_zoom (5)
        "/tiles/ortho/3/8/0.png",  # x 超出 [0, 7]
        "/tiles/ortho/3/0/8.png",  # y 超出 [0, 7]
        "/tiles/ortho/1/0/0@2x.png",  # 越界 z 与 @2x 同时出现时仍为 400 @2x
    ],
)
def test_pretiled_out_of_range_or_at_2x_never_reads_storage(app_factory, path):
    layer = _pretiled_layer(min_zoom=2, max_zoom=5)
    ctx = _ctx(app_factory, layer)
    # 即便桶内意外存在范围外的对象，也不得读取或返回。
    for ext in ("png", "webp", "jpg"):
        ctx.put_cog(f"tiles/41/1/0/0.{ext}", SAMPLES[ext][0])
        ctx.put_cog(f"tiles/41/3/0/0.{ext}", SAMPLES[ext][0])
    with TestClient(ctx.app) as client:
        response = client.get(path)
    if path.endswith("@2x.png"):
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "INVALID_PARAMETER"
        assert response.json()["error"]["locator"] == "y"
        assert response.headers["cache-control"] == "no-store"
        assert ctx.storage.open_calls == []
        assert ctx.engine.tile_calls == []
        assert ctx.storage.tile_gets == []
        return
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "TILE_NOT_FOUND"
    assert response.headers["cache-control"] == "no-store"
    assert ctx.storage.open_calls == []
    assert ctx.engine.tile_calls == []
    assert ctx.storage.tile_gets == []
    assert _tile_metric(ctx, "bypass", "404") == 1.0


@pytest.mark.parametrize("ext", ["png", "webp", "jpg"])
def test_pretiled_at_2x_is_rejected_before_storage(app_factory, ext):
    ctx = _ctx(app_factory)
    for sample_ext, (payload, _mime, _etag) in SAMPLES.items():
        ctx.put_cog(f"tiles/41/2/1/0.{sample_ext}", payload)
    with TestClient(ctx.app) as client:
        response = client.get(f"/tiles/ortho/2/1/0@2x.{ext}")
    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "INVALID_PARAMETER"
    assert payload["error"]["locator"] == "y"
    assert response.headers["cache-control"] == "no-store"
    assert ctx.storage.open_calls == []
    assert ctx.storage.tile_gets == []
    assert ctx.engine.tile_calls == []
    assert _tile_metric(ctx, "bypass", "400") == 1.0


@pytest.mark.parametrize(
    "layer_overrides",
    [
        {
            "service_type": "terrain",
            "category": "terrain",
            "artifact_key": "terrain/42",
            "style_key": None,
        },
        {
            "service_type": "3dtiles",
            "category": "model_3d",
            "artifact_key": "models/12/tileset.json",
            "style_key": None,
        },
        {
            "service_type": "three_model",
            "category": "model_3d",
            "artifact_key": "three/11/model.glb",
            "style_key": None,
        },
        {"service_type": "wfs", "category": "vector", "artifact_key": None, "style_key": None},
        {"service_type": "mvt", "category": "vector", "artifact_key": None, "style_key": None},
        {
            "service_type": "gravity_field",
            "category": "gravity_field",
            "artifact_key": "gravity/12/manifest.json",
            "style_key": None,
        },
        # 即便 category + artifact_key 满足 is_pretiled_imagery，非 wms_wmts 也不得直出。
        {
            "service_type": "wfs",
            "category": "imagery",
            "artifact_key": "tiles/41",
            "style_key": None,
        },
        {
            "service_type": "terrain",
            "category": "imagery",
            "artifact_key": "tiles/41",
            "style_key": None,
        },
    ],
)
def test_non_wms_wmts_layers_are_not_served_by_tile_route(app_factory, layer_overrides):
    layer = _pretiled_layer(**layer_overrides)
    ctx = _ctx(app_factory, layer)
    ctx.put_cog("tiles/41/1/0/0.png", PNG_BYTES)
    ctx.put_cog("tiles/41/1/0/0.webp", WEBP_BYTES)
    with TestClient(ctx.app) as client:
        for ext in ("png", "webp"):
            response = client.get(f"/tiles/ortho/1/0/0.{ext}")
            assert response.status_code == 404, (layer_overrides, ext, response.text)
            assert response.json()["error"]["code"] == "LAYER_NOT_FOUND"
            assert response.headers["cache-control"] == "no-store"
    assert ctx.storage.open_calls == []
    assert ctx.engine.tile_calls == []
    assert ctx.storage.tile_gets == []
    assert _tile_metric(ctx, "none", "404") == 2.0


# ---------------------------------------------------------------------------
# 渲染路径保持既有行为
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ext", ["webp", "jpg", "jpeg", "gif", "PNG", "svg", "JPG"])
def test_non_pretiled_layers_reject_non_png_extensions_before_render(app_factory, ext):
    ctx = app_factory(layers=[make_layer()])
    with TestClient(ctx.app) as client:
        response = client.get(f"/tiles/parks/1/1/0.{ext}")
    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "INVALID_PARAMETER"
    assert payload["error"]["locator"] == "ext"
    assert response.headers["cache-control"] == "no-store"
    assert ctx.engine.tile_calls == []
    assert ctx.storage.open_calls == []
    assert ctx.storage.tile_gets == []
    assert _tile_metric(ctx, "none", "400") == 1.0


@pytest.mark.parametrize("ext", ["jpeg", "gif", "PNG", "svg"])
def test_pretiled_rejects_extensions_outside_allowlist_before_storage(app_factory, ext):
    ctx = _ctx(app_factory)
    with TestClient(ctx.app) as client:
        response = client.get(f"/tiles/ortho/1/0/0.{ext}")
    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "INVALID_PARAMETER"
    assert payload["error"]["locator"] == "ext"
    assert ctx.storage.open_calls == []
    assert ctx.engine.tile_calls == []
    assert _tile_metric(ctx, "none", "400") == 1.0


def test_non_pretiled_imagery_and_vector_with_tiles_key_still_render(app_factory):
    cog = make_layer(
        id=2,
        slug="landcover",
        name="土地覆盖",
        dataset_id=20,
        category="imagery",
        artifact_key="cog/20/landcover.tif",
        style_key="styles/layer_2_v1.xml",
    )
    vector_with_tiles_key = make_layer(
        id=3,
        slug="vector-tiles",
        name="矢量瓦片前缀",
        dataset_id=21,
        category="vector",
        artifact_key="tiles/21",
        style_key="styles/layer_3_v1.xml",
    )
    ctx = _ctx(app_factory, cog, vector_with_tiles_key)
    ctx.put_cog("tiles/21/1/1/0.png", b"must-not-be-served-statically")
    with TestClient(ctx.app) as client:
        cog_png = client.get("/tiles/landcover/1/1/0.png")
        vector_png = client.get("/tiles/vector-tiles/1/1/0.png")
        cog_webp = client.get("/tiles/landcover/1/1/0.webp")
        vector_webp = client.get("/tiles/vector-tiles/1/1/0.webp")
    assert cog_png.status_code == 200
    assert cog_png.headers["content-type"] == "image/png"
    assert cog_png.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert vector_png.status_code == 200
    assert vector_png.headers["content-type"] == "image/png"
    assert vector_png.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert vector_png.content != b"must-not-be-served-statically"
    assert cog_webp.status_code == 400
    assert cog_webp.json()["error"]["locator"] == "ext"
    assert vector_webp.status_code == 400
    assert vector_webp.json()["error"]["locator"] == "ext"
    # 进入 Mapnik 渲染分支，未从 gis-cog 直出预切片对象，也未触发预切片缓存旁路。
    assert [call.layer.slug for call in ctx.engine.tile_calls] == ["landcover", "vector-tiles"]
    assert ctx.storage.open_calls == []
    assert ctx.storage.tile_gets == []
    assert _tile_metric(ctx, "bypass", "200") == 2.0
    assert _tile_metric(ctx, "none", "400") == 2.0


def test_rendered_layers_keep_at_2x_and_transparent_png_behavior(app_factory):
    layer = make_layer(min_zoom=2, max_zoom=5)
    ctx = app_factory(layers=[layer])
    with TestClient(ctx.app) as client:
        out_of_range = client.get("/tiles/parks/1/0/0.png")
        at_2x = client.get("/tiles/parks/3/1/0@2x.png")
        versioned = client.get("/tiles/parks/1/0/0.png?v=1")
    for response in (out_of_range, versioned):
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        with Image.open(BytesIO(response.content)) as image:
            assert image.format == "PNG"
            assert image.size == (256, 256)
            assert image.convert("RGBA").getextrema()[3] == (0, 0)
    assert out_of_range.headers["cache-control"] == SHORT_CACHE_CONTROL
    assert versioned.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
    assert at_2x.status_code == 200
    with Image.open(BytesIO(at_2x.content)) as image:
        assert image.size == (512, 512)
    assert len(ctx.engine.tile_calls) == 1
    assert ctx.engine.tile_calls[0].scale == 2
    assert ctx.storage.open_calls == []
    assert _tile_metric(ctx, "bypass", "200") == 1.0


# ---------------------------------------------------------------------------
# CORS / OPTIONS
# ---------------------------------------------------------------------------


def test_pretiled_cors_etag_exposure_and_options_preflight(app_factory):
    layer = _pretiled_layer(meta_json={"tileFormat": "webp"})
    ctx = _ctx(app_factory, layer)
    ctx.put_cog("tiles/41/2/1/0.webp", WEBP_BYTES, etag='"cors-etag"')
    origin = "http://127.0.0.1:5173"
    with TestClient(ctx.app) as client:
        response = client.get(
            "/tiles/ortho/2/1/0.png?v=5",
            headers={"Origin": origin},
        )
        assert response.status_code == 200
        assert response.content == WEBP_BYTES
        assert response.headers["content-type"] == "image/webp"
        assert response.headers["etag"] == '"cors-etag"'
        assert response.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert response.headers["access-control-allow-origin"] == "*"
        expose = response.headers["access-control-expose-headers"].lower()
        assert "etag" in expose
        assert "content-length" in expose

        not_modified = client.get(
            "/tiles/ortho/2/1/0.png?v=5",
            headers={"Origin": origin, "If-None-Match": '"cors-etag"'},
        )
        assert not_modified.status_code == 304
        assert not_modified.content == b""
        assert not_modified.headers["etag"] == '"cors-etag"'
        assert not_modified.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL
        assert not_modified.headers["access-control-allow-origin"] == "*"
        assert "etag" in not_modified.headers["access-control-expose-headers"].lower()

        head = client.head("/tiles/ortho/2/1/0.png", headers={"Origin": origin})
        assert head.status_code == 200
        assert head.content == b""
        assert head.headers["access-control-allow-origin"] == "*"
        assert "etag" in head.headers["access-control-expose-headers"].lower()

        preflight = client.options(
            "/tiles/ortho/2/1/0.png?v=5",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": (
                    "authorization, x-api-key, x-trace-id, if-none-match"
                ),
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "*"
        methods = preflight.headers["access-control-allow-methods"].upper()
        assert "GET" in methods and "HEAD" in methods and "OPTIONS" in methods
        allowed_headers = preflight.headers["access-control-allow-headers"].lower()
        for header in ("authorization", "x-api-key", "x-trace-id", "if-none-match"):
            assert header in allowed_headers
        assert preflight.headers["access-control-max-age"] == "600"

    # GET、304、HEAD 各读取一次权威 .webp；OPTIONS 预检不触达对象存储/引擎/缓存。
    assert ctx.storage.open_calls == [("gis-cog", "tiles/41/2/1/0.webp")] * 3
    assert ctx.storage.tile_gets == []
    assert ctx.storage.tile_puts == []
    assert ctx.engine.tile_calls == []
    assert _tile_metric(ctx, "bypass", "200") == 2.0
    assert _tile_metric(ctx, "bypass", "304") == 1.0
