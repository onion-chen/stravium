"""网关鉴权 401/403 透传契约的静态回归约束（v1.16 API Key）。

Nginx 示例默认保持注释，避免本地单机联调控制面不在线时启动失败；本模块仅校验
配置中的鉴权示例：转发原始 Authorization / X-API-Key、捕获并透传 X-Tenant-Id，
且不包含会改写 401/403 的状态指令。真实 Nginx 1.26.2 + 控制面联调证据见
docs/archive/2026-12-completed.md。
"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_NGINX_CONF = _ROOT / "deploy" / "nginx" / "gis-map-server.conf"


def _nginx_text() -> str:
    return _NGINX_CONF.read_text(encoding="utf-8")


def _active_lines(text: str) -> list[str]:
    return [line.split("#", 1)[0] for line in text.splitlines()]


def _location_block(text: str, header: str) -> str:
    start = text.index(header)
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    raise AssertionError(f"unbalanced nginx block: {header}")


def _assert_braces_balanced(text: str) -> None:
    depth = 0
    for char in "".join(_active_lines(text)):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                raise AssertionError("unexpected closing brace in nginx config")
    assert depth == 0


def test_nginx_auth_subrequest_forwards_credentials_and_original_request():
    text = _nginx_text()
    _assert_braces_balanced(text)

    # 图层映射：瓦片/地形按 slug，地质模型按数字 gis_layers.id。
    assert (
        "~^/tiles/(?<gis_tiles_slug>[^/]+)/[0-9]+/[0-9]+/[0-9]+(?:@2x\\.png|\\.png|\\.webp|\\.jpg)(?:\\?.*)?$"
        in text
    )
    assert "~^/terrain/(?<gis_terrain_slug>[^/]+)/" in text
    assert "~^/geology/(?<gis_geology_layer_id>[0-9]+)/" in text
    assert "server gis-console-server:8080;" in text

    auth = _location_block(text, "# location = /_auth {")
    assert "internal;" in auth
    assert (
        "proxy_pass http://gis_console_auth/internal/auth/check-layer?layer=$gis_auth_layer;"
        in auth
    )
    assert "proxy_pass_request_body off;" in auth
    assert 'proxy_set_header Content-Length "";' in auth
    assert "proxy_set_header X-Original-URI $request_uri;" in auth
    assert "proxy_set_header X-Original-Method $request_method;" in auth
    assert "proxy_set_header Authorization $http_authorization;" in auth
    assert "proxy_set_header X-API-Key $http_x_api_key;" in auth
    assert "proxy_set_header X-Trace-Id $gis_trace_id;" in auth


def test_nginx_protected_locations_capture_tenant_id_from_auth_subrequest():
    text = _nginx_text()
    _assert_braces_balanced(text)
    blocks = {
        "tiles": _location_block(
            text,
            "location ~ ^/tiles/(?<gis_tiles_slug>[^/]+)/"
            "[0-9]+/[0-9]+/[0-9]+(?:@2x\\.png|\\.png|\\.webp|\\.jpg)$ {",
        ),
        "terrain": _location_block(text, "location /terrain/ {"),
        "geology-binary": _location_block(
            text, "location ~ ^/geology/[0-9]+/.*\\.(?:glb|gltf|bin)$ {"
        ),
        "geology-small": _location_block(text, "location /geology/ {"),
    }
    for name, block in blocks.items():
        assert "# auth_request /_auth;" in block, name
        assert "# auth_request_set $gis_tenant_id $upstream_http_x_tenant_id;" in block, name
        assert "# proxy_set_header X-Tenant-Id $gis_tenant_id;" in block, name
        assert "# add_header X-Tenant-Id $gis_tenant_id always;" in block, name

    # 示例默认保持注释：未启用鉴权的本地联调不依赖控制面在线。
    assert not any("auth_request " in line for line in _active_lines(text))


def test_nginx_auth_failures_are_not_rewritten_by_status_directives():
    text = _nginx_text()
    active = "\n".join(_active_lines(text))
    # auth_request 对子请求的 401/403 原样返回；禁止用错误页/拦截指令改写状态码。
    assert "error_page" not in active
    assert "proxy_intercept_errors" not in active
    assert "recursive_error_pages" not in active

    # 契约注释必须保留 v1.16 的拒绝语义（公开默认放行、私有按需授权）
    # 与不透传 401/403 正文/CORS 的边界说明。
    assert "v1.16 API Key 拒绝语义" in text
    assert "v1.10" not in text
    assert "X-API-Key 无效、过期或已吊销 → 401" in text
    assert "X-API-Key 有效且同租户访问公开图层默认放行 → 200（无需绑定）" in text
    assert "X-API-Key 有效但未授权目标私有图层或跨租户 → 403" in text
    assert "含公开图层" not in text
    assert "Nginx auth_request 对子请求返回的 401/403 原样返回（不改写为 404/500）" in text
    assert "请勿为受保护 location 配置 error_page 401/403 跳转或 proxy_intercept_errors on" in text
    assert "401/403 的响应体为 Nginx 默认错误页（非控制面 JSON）" in text


def test_docs_follow_v1_16_public_default_and_private_scoping():
    contract = (_ROOT / "docs" / "开发任务与接口契约.md").read_text(encoding="utf-8")
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")

    assert "| 文档版本 | v1.16 |" in contract
    assert "| 更新日期 | 2026-12-26 |" in contract
    assert "v1.16 API Key 拒绝语义" in contract
    assert "有效同租户密钥访问公开图层默认返回 `200`" in contract
    assert "未授权目标**私有**图层" in contract

    assert "v1.16 API Key 拒绝语义" in readme
    assert "有效同租户密钥访问公开图层默认返回 `200`" in readme
    assert "未授权目标私有图层或跨租户返回 `403`" in readme
    assert "含公开图层" not in readme
    assert "v1.10 API Key" not in readme
