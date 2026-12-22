"""环境变量模板完整性测试：与 Settings 字段对齐且可被 pydantic-settings 解析。"""

from __future__ import annotations

from pathlib import Path

from gis_map_server.config import Settings

ROOT = Path(__file__).resolve().parent.parent
DEPLOY_ONLY_KEYS = {
    "PORT",
    "GUNICORN_WORKERS",
    "GUNICORN_BIND",
    "GUNICORN_TIMEOUT",
    "GUNICORN_GRACEFUL_TIMEOUT",
    "GUNICORN_KEEPALIVE",
    "GUNICORN_MAX_REQUESTS",
    "GUNICORN_MAX_REQUESTS_JITTER",
    "GUNICORN_LOG_LEVEL",
    "PROMETHEUS_MULTIPROC_DIR",
    "POSTGRES_ADMIN_USER",
    "POSTGRES_ADMIN_PASSWORD",
}


def _env_example_keys() -> set[str]:
    keys: set[str] = set()
    for raw_line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        keys.add(line.split("=", 1)[0].strip())
    return keys


def _env_example_values() -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def test_env_example_covers_every_settings_field_and_only_known_deploy_keys():
    settings_keys = {name.upper() for name in Settings.model_fields}
    example_keys = _env_example_keys()
    assert settings_keys <= example_keys
    assert example_keys - settings_keys <= DEPLOY_ONLY_KEYS
    assert "PG_READ_PASSWORD" in example_keys
    assert "S3_SECRET_KEY" in example_keys
    assert "REDIS_URL" in example_keys
    # 模板中不得出现真实口令；占位值统一带 change-me 或为空。
    for raw_line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line.startswith(
            (
                "PG_READ_PASSWORD=",
                "S3_ACCESS_KEY=",
                "S3_SECRET_KEY=",
                "POSTGRES_ADMIN_PASSWORD=",
            )
        ):
            value = line.split("=", 1)[1]
            assert value.startswith("change-me-")


def test_env_example_can_be_parsed_by_settings():
    settings = Settings(_env_file=ROOT / ".env.example", _env_file_encoding="utf-8")
    assert settings.pg_read_user == "gis_map_ro"
    assert settings.s3_path_style is True
    assert settings.tile_cache_backend == "none"
    assert settings.metadata_cache_backend == "memory"
    assert settings.map_cache_size == 64
    assert settings.max_map_width == 2048
    assert settings.max_feature_info_dimension == 16384
    assert settings.max_wfs_features == 1000
    assert settings.public_base_url is None
    assert settings.root_path == ""
    assert settings.cors_allow_origins == "*"
    assert settings.s3_gravity_bucket == "gis-cog"


def test_local_dev_port_plan_and_v3_readonly_grants_contract():
    values = _env_example_values()
    # 本机四服务端口规划：map-server 固定 8082，
    # 避免与控制面 8081 / 前端 5173 / processor 9090 冲突。
    assert values["PORT"] == "8082"
    assert values["GUNICORN_BIND"] == "0.0.0.0:8082"

    script = (ROOT / "deploy" / "postgres" / "01-readonly-role.sh").read_text(encoding="utf-8")
    # V3 后只读角色只访问 gis_core 元数据表与 gis_data.*，不授予 public 业务表。
    assert "GRANT USAGE ON SCHEMA gis_core, gis_data TO" in script
    assert "GRANT SELECT ON gis_core.gis_layers, gis_core.gis_datasets TO" in script
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA gis_data TO" in script
    assert "GRANT USAGE ON SCHEMA public" not in script
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA public" not in script
    assert "public.gis_layers" not in script
    assert "public.gis_datasets" not in script
