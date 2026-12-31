"""pytest 公共 fixture：真实 GDAL 定位与可选外部服务（PostGIS）集成配置。"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
from psycopg import sql
from support import make_settings

_SCHEMA_SQL = Path(__file__).parent / "fixtures" / "schema.sql"
_UNIFIED_SCHEMA_SQL = Path(__file__).parent / "fixtures" / "schema_unified.sql"


def _find_gdal_bin_dir() -> Path | None:
    candidates: list[Path] = []
    for env_name in ("GIS_TEST_GDAL_BIN_DIR", "GDAL_BIN_DIR"):
        raw = os.environ.get(env_name, "").strip()
        if raw:
            candidates.append(Path(raw))
    which = shutil.which("gdalinfo")
    if which:
        candidates.append(Path(which).parent)
    candidates.append(Path(r"E:\vcpkg\installed\x64-windows-static\tools\gdal"))
    candidates.append(Path("/usr/bin"))
    for candidate in candidates:
        for filename in ("gdalinfo", "gdalinfo.exe"):
            if (candidate / filename).is_file():
                return candidate
    return None


@pytest.fixture(scope="session")
def gdal_bin_dir() -> Path:
    """返回含真实 GDAL CLI 的目录；找不到时跳过依赖真实 GDAL 的测试。"""

    found = _find_gdal_bin_dir()
    if found is None:
        pytest.skip(
            "未找到 GDAL 工具（gdalinfo/ogrinfo/ogr2ogr/gdalwarp/gdal_translate），"
            "请设置 GIS_TEST_GDAL_BIN_DIR 或 GDAL_BIN_DIR"
        )
    return found


@pytest.fixture
def gdal_settings(tmp_path: Path, gdal_bin_dir: Path) -> object:
    """带真实 GDAL_BIN_DIR 的基础测试配置。"""

    return make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir)


def _ensure_schema(conn: object, schema_path: Path = _SCHEMA_SQL) -> None:
    schema_sql = schema_path.read_text(encoding="utf-8")
    with conn.cursor() as cur:  # type: ignore[attr-defined]
        cur.execute(schema_sql)
        # V3 起业务表位于 gis_core；测试库若残留旧 public 业务表，必须先移除，
        # 以确保整套测试真正验证 Worker 只访问 gis_core 而不依赖 public 兼容表。
        cur.execute(
            "DROP TABLE IF EXISTS public.gis_jobs, public.gis_datasets, "
            "public.gis_layers, public.gis_outbox CASCADE"
        )


def _reset_test_db(conn: object) -> None:
    """清空 gis_jobs/gis_datasets 并删除所有 ``gis_data.layer_*`` 测试表。"""

    with conn.cursor() as cur:  # type: ignore[attr-defined]
        cur.execute(
            "TRUNCATE TABLE gis_core.gis_jobs, gis_core.gis_datasets RESTART IDENTITY CASCADE"
        )
        cur.execute(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'gis_data' AND tablename LIKE 'layer_%'"
        )
        for (table_name,) in cur.fetchall():
            cur.execute(
                sql.SQL("DROP TABLE IF EXISTS gis_data.{} CASCADE").format(
                    sql.Identifier(table_name)
                )
            )


def _prepare_pg_settings(
    dsn_env_name: str, schema_path: Path, tmp_path: Path, gdal_bin_dir: Path
) -> tuple[object, object]:
    dsn = os.environ.get(dsn_env_name, "").strip()
    if not dsn:
        pytest.skip(f"未设置 {dsn_env_name}，跳过真实 PostGIS 集成测试")
    parts = urlsplit(dsn)
    if parts.scheme not in ("postgresql", "postgres"):
        pytest.fail(f"{dsn_env_name} 必须是 postgresql:// DSN")
    db_name = parts.path.lstrip("/")
    if "test" not in db_name.lower():
        pytest.fail(f"{dsn_env_name} 指向的数据库名必须包含 'test'，拒绝在非测试库上运行")
    try:
        import psycopg
    except ImportError:  # pragma: no cover
        pytest.skip("psycopg 不可用")

    try:
        admin_conn = psycopg.connect(dsn, autocommit=True, connect_timeout=5)
    except Exception as exc:  # pragma: no cover - 环境相关
        pytest.skip(f"无法连接 {dsn_env_name} 指定的测试库: {exc}")

    _ensure_schema(admin_conn, schema_path)
    _reset_test_db(admin_conn)

    port = parts.port or 5432
    settings = make_settings(
        tmp_path,
        gdal_bin_dir=gdal_bin_dir,
        db_host=parts.hostname or "127.0.0.1",
        db_port=port,
        db_name=db_name,
        db_user=unquote(parts.username or "postgres"),
        db_password=unquote(parts.password or ""),
        db_sslmode="prefer",
        db_pool_min_size=0,
        db_pool_max_size=4,
        queue_backend="postgres",
    )
    return settings, admin_conn


@pytest.fixture
def pg_settings(tmp_path: Path, gdal_bin_dir: Path) -> Iterator[object]:
    """任务书契约布局（``data_type`` / ``cog_key``）的真实 PostGIS 集成配置。

    仅在设置 ``GIS_TEST_PG_DSN`` 时启用，且要求库名含 ``test``，避免误操作业务库。
    每个用例开始前执行 ``tests/fixtures/schema.sql``、清空业务表并删除所有
    ``gis_data.layer_*`` 测试表；用例结束后再次清理。
    """

    settings, admin_conn = _prepare_pg_settings(
        "GIS_TEST_PG_DSN", _SCHEMA_SQL, tmp_path, gdal_bin_dir
    )
    try:
        yield settings
    finally:
        with suppress(Exception):  # pragma: no cover - 清理失败不应掩盖测试结果
            _reset_test_db(admin_conn)
        admin_conn.close()


@pytest.fixture
def unified_pg_settings(tmp_path: Path, gdal_bin_dir: Path) -> Iterator[object]:
    """当前 gis-console-server 统一资产目录布局（``category`` / ``artifact_key``）集成配置。

    仅在设置 ``GIS_TEST_UNIFIED_PG_DSN`` 时启用，同样要求测试库名包含 ``test``。
    """

    settings, admin_conn = _prepare_pg_settings(
        "GIS_TEST_UNIFIED_PG_DSN", _UNIFIED_SCHEMA_SQL, tmp_path, gdal_bin_dir
    )
    try:
        yield settings
    finally:
        with suppress(Exception):  # pragma: no cover
            _reset_test_db(admin_conn)
        admin_conn.close()
