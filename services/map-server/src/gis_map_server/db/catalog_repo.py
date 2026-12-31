"""只读 PostGIS 仓储：图层目录、WFS 要素查询与 GetFeatureInfo 点查。

安全约束：
- 元数据来自 V3 三层 Schema 隔离后的 ``gis_core.gis_layers`` / ``gis_core.gis_datasets``，
  只执行 SELECT（不读取 ``public`` 认证表）；
- 要素表名只由整型 ``dataset_id`` 生成 ``gis_data.layer_{dataset_id}``；
- 所有值参数使用 psycopg 预编译绑定，标识符一律通过 ``psycopg.sql.Identifier`` 构造；
- 每次事务以 ``SET TRANSACTION READ ONLY`` 开始，并强制设置 ``statement_timeout``；
- 关闭 psycopg 自动 prepared statement（``prepare_threshold=None``），兼容 PgBouncer
  事务级连接池。
"""

from __future__ import annotations

import json
import math
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from gis_map_server.config import Settings
from gis_map_server.errors import (
    AppError,
    DatabaseUnavailableError,
    FeatureQueryError,
)
from gis_map_server.logging_setup import get_logger, redact_secrets
from gis_map_server.models import (
    FeatureRecord,
    LayerRecord,
    TableSchema,
    feature_table_for,
    normalize_bbox,
    normalize_json_object,
)

logger = get_logger(__name__)

_MAX_SCHEMA_CACHE_ENTRIES = 256
_GEOMETRY_UDT_NAMES = frozenset({"geometry", "geography"})
# PostgreSQL 函数最多接收 100 个实参（FUNC_MAX_ARGS）；每个属性键值对占 2 个实参。
# 每块最多 40 对（80 实参）留出余量，再通过 jsonb || 拼接为同一个属性对象。
_JSONB_BUILD_OBJECT_MAX_PAIRS = 40
# GetFeatureInfo 直接调用仓储但未显式给出容差时的兜底值（约 0.001° ≈ 111m）；
# 正常 WMS GFI 路由会按 BBOX/WIDTH/HEIGHT 的 8 像素换算后显式传入 tolerance_deg。
_DEFAULT_FEATURE_INFO_TOLERANCE_DEG = 0.001
# 粗略的“每度对应米数”，用于把 tolerance_deg 换算到米制投影（如 EPSG:3857）图层单位。
_METERS_PER_DEGREE = 111_320.0
# MVT 矢量瓦片：PostGIS 原生 ST_AsMVT / ST_AsMVTGeom 参数与属性裁剪上限。
MVT_EXTENT = 4096
MVT_BUFFER = 64
MVT_MAX_ATTRIBUTES = 32


def _optional_float(value: Any) -> float | None:
    """把数据库中可空的双精度中心点字段转换为有限 float。"""

    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


_LAYER_SELECT = sql.SQL(
    """
    SELECT
        l.id,
        l.slug,
        l.name,
        l.dataset_id,
        l.service_type,
        l.service_version,
        l.style_key,
        l.style_version,
        l.visibility,
        l.min_zoom,
        l.max_zoom,
        l.enabled,
        d.category,
        d.artifact_key,
        d.table_name,
        d.srid,
        d.bbox,
        d.center_lng,
        d.center_lat,
        d.center_alt,
        d.meta_json,
        d.status
    FROM gis_core.gis_layers AS l
    JOIN gis_core.gis_datasets AS d ON d.id = l.dataset_id
    """
)


class CatalogRepo:
    """只读元数据与矢量要素仓储。

    连接池由 lifespan 显式 ``open``/``close``；也可注入测试用连接池。仓储内部维护
    一个受 TTL 约束的白名单表结构缓存，避免每次 WFS/GFI 都重复读取
    ``information_schema``。
    """

    def __init__(self, settings: Settings, *, pool: Any | None = None) -> None:
        self._settings = settings
        self._owns_pool = pool is None
        self._pool: Any = pool if pool is not None else self._build_pool(settings)
        self._opened = False
        self._schema_cache: OrderedDict[str, tuple[float, TableSchema]] = OrderedDict()
        self._schema_cache_ttl = settings.table_schema_cache_ttl_s

    @staticmethod
    def _build_pool(settings: Settings) -> AsyncConnectionPool:
        """构建指向 PgBouncer → PostGIS 只读从库的 psycopg3 异步连接池。"""

        conn_kwargs: dict[str, Any] = {
            "host": settings.pg_read_host,
            "port": settings.pg_read_port,
            "dbname": settings.pg_read_db,
            "user": settings.pg_read_user,
            "sslmode": settings.pg_read_sslmode,
            "connect_timeout": max(1, math.ceil(settings.pg_read_connect_timeout_s)),
        }
        password = settings.pg_read_password.get_secret_value()
        if password:
            conn_kwargs["password"] = password
        conninfo = make_conninfo(**conn_kwargs)
        return AsyncConnectionPool(
            conninfo=conninfo,
            min_size=settings.pg_read_pool_min_size,
            max_size=settings.pg_read_pool_max_size,
            timeout=settings.pg_read_pool_timeout_s,
            open=False,
            kwargs={
                # PgBouncer transaction pooling 与自动 prepared statements 不兼容。
                "prepare_threshold": None,
                "application_name": settings.pg_read_application_name,
                "row_factory": dict_row,
            },
            name="gis-map-server-pg",
        )

    async def open(self) -> None:
        """打开连接池（懒建连，不阻塞进程启动）。"""

        if not self._owns_pool or self._opened:
            return
        await self._pool.open(wait=False)
        self._opened = True

    async def close(self) -> None:
        """关闭连接池并释放所有连接。"""

        if not self._owns_pool or not self._opened:
            return
        await self._pool.close()
        self._opened = False

    def _redact(self, exc: Exception) -> str:
        secrets = (self._settings.pg_read_password.get_secret_value(),)
        return redact_secrets(str(exc), secrets)[:500]

    @asynccontextmanager
    async def _read_transaction(self, *, timeout_ms: int | None = None) -> AsyncIterator[Any]:
        """开启只读事务并设置本地 ``statement_timeout``。

        通过 ``set_config(..., true)`` 强制事务级语句超时；即使 PgBouncer 复用后端连接，
        超时也不会泄漏到后续事务。所有 psycopg 异常被转换为不含连接串的 AppError。
        """

        effective_timeout = timeout_ms or self._settings.pg_read_statement_timeout_ms
        try:
            async with self._pool.connection() as conn, conn.transaction():
                await conn.execute("SET TRANSACTION READ ONLY")
                await conn.execute(
                    "SELECT set_config('statement_timeout', %s, true)",
                    (str(effective_timeout),),
                )
                yield conn
        except AppError:
            raise
        except PoolTimeout as exc:
            logger.warning(
                "database_pool_timeout",
                error_type=type(exc).__name__,
                error=self._redact(exc),
            )
            raise DatabaseUnavailableError("只读数据库连接池繁忙，请稍后重试") from exc
        except (psycopg.OperationalError, psycopg.InterfaceError, OSError, TimeoutError) as exc:
            logger.warning(
                "database_unavailable",
                error_type=type(exc).__name__,
                error=self._redact(exc),
            )
            raise DatabaseUnavailableError("只读地理数据库暂时不可用") from exc
        except psycopg.Error as exc:
            logger.warning(
                "database_query_failed",
                error_type=type(exc).__name__,
                error=self._redact(exc),
            )
            raise FeatureQueryError("要素查询执行失败") from exc

    @staticmethod
    def _row_to_layer(row: dict[str, Any]) -> LayerRecord:
        """把联表查询结果归一化成 LayerRecord，并强制使用白名单表名。"""

        dataset_id = int(row["dataset_id"])
        expected_table = feature_table_for(dataset_id)
        declared_table = row.get("table_name")
        if declared_table is not None and str(declared_table) not in {
            expected_table,
            f"layer_{dataset_id}",
        }:
            logger.warning(
                "dataset_table_name_mismatch",
                dataset_id=dataset_id,
                declared_table=str(declared_table),
                enforced_table=expected_table,
            )
        srid_raw = row.get("srid")
        style_key = row.get("style_key")
        category_raw = row.get("category")
        artifact_key = row.get("artifact_key")
        return LayerRecord(
            id=int(row["id"]),
            slug=str(row["slug"]),
            name=str(row["name"]),
            dataset_id=dataset_id,
            style_key=str(style_key) if style_key is not None else None,
            style_version=int(row["style_version"]),
            visibility=str(row.get("visibility") or ""),
            min_zoom=int(row["min_zoom"]),
            max_zoom=int(row["max_zoom"]),
            enabled=bool(row["enabled"]),
            category=(str(category_raw).strip().lower() if category_raw is not None else None),
            service_type=str(row.get("service_type") or "wms_wmts").strip().lower(),
            service_version=row.get("service_version"),
            artifact_key=str(artifact_key) if artifact_key is not None else None,
            table_name=expected_table,
            srid=int(srid_raw) if srid_raw is not None else 4326,
            bbox=normalize_bbox(row.get("bbox")),
            center_lng=_optional_float(row.get("center_lng")),
            center_lat=_optional_float(row.get("center_lat")),
            center_alt=_optional_float(row.get("center_alt")),
            meta_json=normalize_json_object(row.get("meta_json")),
            status=str(row.get("status") or "").strip().lower(),
        )

    async def get_layer_by_slug(self, slug: str) -> LayerRecord | None:
        """按 slug 查询单图层（不过滤 enabled/ready，由 LayerCatalog 统一门禁）。"""

        query = sql.SQL("{select} WHERE l.slug = %s LIMIT 1").format(select=_LAYER_SELECT)
        async with self._read_transaction() as conn:
            cursor = await conn.execute(query, (slug,))
            row = await cursor.fetchone()
        if row is None:
            return None
        return self._row_to_layer(dict(row))

    async def list_publishable_layers(self) -> list[LayerRecord]:
        """按 id 排序列出 enabled=true 且数据集 status='ready' 的图层。"""

        query = sql.SQL(
            "{select} WHERE l.enabled = TRUE AND d.status = 'ready' ORDER BY l.id ASC"
        ).format(select=_LAYER_SELECT)
        async with self._read_transaction() as conn:
            cursor = await conn.execute(query)
            rows = await cursor.fetchall()
        return [self._row_to_layer(dict(row)) for row in rows]

    async def ping(self, *, timeout_ms: int = 3000) -> None:
        """执行轻量只读探针 ``SELECT 1``，供 /readyz 使用。"""

        async with self._read_transaction(timeout_ms=timeout_ms) as conn:
            cursor = await conn.execute("SELECT 1 AS ok")
            await cursor.fetchone()

    # ------------------------------------------------------------------
    # 表结构白名单发现与缓存
    # ------------------------------------------------------------------

    def _cached_schema(self, cache_key: str) -> TableSchema | None:
        if self._schema_cache_ttl <= 0:
            return None
        entry = self._schema_cache.get(cache_key)
        if entry is None:
            return None
        expires_at, schema = entry
        if expires_at <= time.monotonic():
            self._schema_cache.pop(cache_key, None)
            return None
        self._schema_cache.move_to_end(cache_key)
        return schema

    def _store_schema(self, cache_key: str, schema: TableSchema) -> None:
        if self._schema_cache_ttl <= 0:
            return
        self._schema_cache[cache_key] = (time.monotonic() + self._schema_cache_ttl, schema)
        self._schema_cache.move_to_end(cache_key)
        while len(self._schema_cache) > _MAX_SCHEMA_CACHE_ENTRIES:
            self._schema_cache.popitem(last=False)

    async def _load_table_schema(self, conn: Any, layer: LayerRecord) -> TableSchema:
        """从 information_schema 读取表列与主键，并校验存在几何列。"""

        expected_table = layer.feature_table
        schema_name, table_name = expected_table.split(".", 1)
        cursor = await conn.execute(
            """
            SELECT column_name, udt_name
            FROM information_schema.columns
            WHERE table_schema = %s AND table_name = %s
            ORDER BY ordinal_position
            """,
            (schema_name, table_name),
        )
        rows = await cursor.fetchall()
        if not rows:
            raise FeatureQueryError("要素表尚未就绪或不存在")

        columns = tuple(str(row["column_name"]) for row in rows)
        geometry_columns = tuple(
            str(row["column_name"])
            for row in rows
            if str(row["udt_name"]).lower() in _GEOMETRY_UDT_NAMES
        )
        if not geometry_columns:
            raise FeatureQueryError("要素表缺少 geometry/geography 列")

        pk_cursor = await conn.execute(
            """
            SELECT kcu.column_name
            FROM information_schema.table_constraints AS tc
            JOIN information_schema.key_column_usage AS kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema = kcu.table_schema
             AND tc.table_name = kcu.table_name
            WHERE tc.table_schema = %s
              AND tc.table_name = %s
              AND tc.constraint_type = 'PRIMARY KEY'
            ORDER BY kcu.ordinal_position
            """,
            (schema_name, table_name),
        )
        pk_rows = await pk_cursor.fetchall()
        primary_key = str(pk_rows[0]["column_name"]) if pk_rows else None
        if primary_key is not None and primary_key not in columns:
            primary_key = None
        return TableSchema(
            schema=schema_name,
            table=table_name,
            geometry_column=geometry_columns[0],
            columns=columns,
            primary_key=primary_key,
            geometry_columns=geometry_columns,
        )

    async def _get_table_schema(self, conn: Any, layer: LayerRecord) -> TableSchema:
        """读取（或命中 TTL 缓存）要素表白名单结构。"""

        cache_key = layer.feature_table
        cached = self._cached_schema(cache_key)
        if cached is not None:
            return cached
        schema = await self._load_table_schema(conn, layer)
        self._store_schema(cache_key, schema)
        return schema

    # ------------------------------------------------------------------
    # 要素查询 SQL 构造（WFS / GetFeatureInfo 共用）
    # ------------------------------------------------------------------

    @staticmethod
    def _select_expressions(
        schema: TableSchema,
    ) -> tuple[sql.Composable, sql.Composable, sql.Composable, sql.Composable]:
        """构造属性 JSON 表达式与稳定主键/ctid 标识表达式。"""

        aliased = sql.SQL("t.{}").format(sql.Identifier(schema.geometry_column))
        geometry_json = sql.SQL("ST_AsGeoJSON(ST_Transform({geom}, 4326), 6)").format(geom=aliased)

        pairs: list[sql.Composable] = []
        for column in schema.property_columns:
            pairs.append(sql.SQL("{}").format(sql.Literal(column)))
            pairs.append(sql.SQL("t.{}").format(sql.Identifier(column)))
        if pairs:
            # 宽表（如 countries 属性列 169 个）不能把所有键值对塞进一个
            # jsonb_build_object：PostgreSQL 对单函数最多 100 个实参（50 对）。
            # 按 40 对分块后以 jsonb || 合并，结果仍是单个 JSONB 对象且保留白名单列。
            chunks: list[sql.Composable] = []
            step = _JSONB_BUILD_OBJECT_MAX_PAIRS * 2
            for offset in range(0, len(pairs), step):
                chunk = pairs[offset : offset + step]
                chunks.append(sql.SQL("jsonb_build_object({})").format(sql.SQL(", ").join(chunk)))
            properties_json = sql.SQL(" || ").join(chunks)
        else:
            properties_json = sql.SQL("'{}'::jsonb")

        if schema.primary_key:
            feature_id = sql.SQL("t.{}::text").format(sql.Identifier(schema.primary_key))
            order_by = sql.SQL("t.{}").format(sql.Identifier(schema.primary_key))
        else:
            feature_id = sql.SQL("t.ctid::text")
            order_by = sql.SQL("t.ctid")
        return geometry_json, properties_json, feature_id, order_by

    @staticmethod
    def _features_from_rows(layer: LayerRecord, rows: list[Any]) -> list[FeatureRecord]:
        """把数据库行转换为 FeatureRecord，并解析 GeoJSON/JSONB 字段。"""

        features: list[FeatureRecord] = []
        for raw_row in rows:
            row = dict(raw_row)
            geometry_raw = row.get("geometry_json")
            geometry: dict[str, Any] | None = None
            if geometry_raw is not None:
                try:
                    parsed = (
                        json.loads(geometry_raw) if isinstance(geometry_raw, str) else geometry_raw
                    )
                    geometry = parsed if isinstance(parsed, dict) else None
                except (json.JSONDecodeError, TypeError):
                    geometry = None
            props_raw = row.get("properties")
            if isinstance(props_raw, str):
                try:
                    props_raw = json.loads(props_raw)
                except json.JSONDecodeError:
                    props_raw = {}
            properties = props_raw if isinstance(props_raw, dict) else {}
            raw_id = row.get("feature_id")
            feature_id = f"{layer.slug}.{raw_id}" if raw_id is not None else None
            features.append(
                FeatureRecord(geometry=geometry, properties=properties, feature_id=feature_id)
            )
        return features

    async def _execute_feature_query(
        self,
        conn: Any,
        layer: LayerRecord,
        schema: TableSchema,
        *,
        where_clause: sql.Composable | None,
        where_params: tuple[Any, ...],
        count: int,
        start_index: int,
        distance_order_by: sql.Composable | None = None,
        distance_order_params: tuple[Any, ...] = (),
    ) -> list[FeatureRecord]:
        """在同一只读事务内执行已绑定参数的要素查询。"""

        geometry_json, properties_json, feature_id, order_by = self._select_expressions(schema)
        table_ident = sql.SQL("{}.{}").format(
            sql.Identifier(schema.schema), sql.Identifier(schema.table)
        )
        query_parts: list[sql.Composable] = [
            sql.SQL("SELECT "),
            geometry_json,
            sql.SQL(" AS geometry_json, "),
            properties_json,
            sql.SQL(" AS properties, "),
            feature_id,
            sql.SQL(" AS feature_id FROM "),
            table_ident,
            sql.SQL(" AS t "),
        ]
        if where_clause is not None:
            query_parts.extend([sql.SQL("WHERE "), where_clause, sql.SQL(" ")])
        if distance_order_by is not None:
            # GFI 邻近查询：先按空间距离升序（最近优先），距离相同再按主键/ctid 稳定排序。
            order_expression = sql.SQL("{distance} ASC, {tie} ASC").format(
                distance=distance_order_by, tie=order_by
            )
            execution_params = (*where_params, *distance_order_params, count, start_index)
        else:
            order_expression = sql.SQL("{} ASC").format(order_by)
            execution_params = (*where_params, count, start_index)
        query_parts.extend(
            [
                sql.SQL("ORDER BY "),
                order_expression,
                sql.SQL(" LIMIT %s OFFSET %s"),
            ]
        )
        query = sql.Composed(query_parts)
        cursor = await conn.execute(query, execution_params)
        rows = await cursor.fetchall()
        return self._features_from_rows(layer, list(rows))

    async def query_features(
        self,
        layer: LayerRecord,
        *,
        count: int,
        start_index: int = 0,
        bbox_wgs84: tuple[float, float, float, float] | None = None,
    ) -> list[FeatureRecord]:
        """执行 WFS GetFeature 查询；可选 BBOX 以 WGS84 经纬度传入。

        空间过滤在数据库内把 WGS84 包络框转换到要素表 SRID 后执行 ``ST_Intersects``，
        使 PostGIS 空间索引仍可用于要素列。``LIMIT/OFFSET`` 均为绑定参数。
        """

        if not layer.is_vector:
            raise FeatureQueryError("目标图层不是矢量图层")
        if count < 0 or start_index < 0:
            raise FeatureQueryError("要素数量与起始位置必须为非负整数")
        if layer.srid <= 0:
            raise FeatureQueryError("要素表 SRID 元数据非法")

        async with self._read_transaction() as conn:
            schema = await self._get_table_schema(conn, layer)
            where_clause: sql.Composable | None = None
            where_params: tuple[Any, ...] = ()
            if bbox_wgs84 is not None:
                geom_ident = sql.SQL("t.{}").format(sql.Identifier(schema.geometry_column))
                where_clause = sql.SQL(
                    "ST_Intersects({geom}, ST_Transform(ST_MakeEnvelope(%s, %s, %s, %s, 4326), %s))"
                ).format(geom=geom_ident)
                where_params = (
                    bbox_wgs84[0],
                    bbox_wgs84[1],
                    bbox_wgs84[2],
                    bbox_wgs84[3],
                    layer.srid,
                )
            return await self._execute_feature_query(
                conn,
                layer,
                schema,
                where_clause=where_clause,
                where_params=where_params,
                count=count,
                start_index=start_index,
            )

    async def query_feature_info(
        self,
        layer: LayerRecord,
        *,
        lon: float,
        lat: float,
        count: int,
        tolerance_deg: float | None = None,
    ) -> list[FeatureRecord]:
        """对 WGS84 点击点做带容差的邻近查询并返回最近要素（GetFeatureInfo 用）。

        使用 ``ST_DWithin`` 命中距离点击点不超过 ``tolerance_deg`` 的要素，并按
        ``ST_Distance`` 升序返回（同一图层内最近优先；面要素包含点击点时为 0 距离）。
        容差由 WMS GFI 路由按 BBOX/WIDTH/HEIGHT 的 8 像素换算为地理度数后传入；
        直接调用仓储未传时使用约 0.001° 的兜底值。

        ``tolerance_deg`` 为 WGS84 度数；对于非 4326 的图层，按 1°≈111320m 近似换算
        为图层单位（如 EPSG:3857 米）后再传给 ``ST_DWithin``，避免把 0.0x° 当成米而
        导致容差失效。所有数值仍是绑定参数，几何列来自白名单。
        """

        if not layer.is_vector:
            raise FeatureQueryError("GetFeatureInfo 仅支持矢量图层")
        if count < 1:
            raise FeatureQueryError("FEATURE_COUNT 必须为正整数")
        if layer.srid <= 0:
            raise FeatureQueryError("要素表 SRID 元数据非法")
        if not (math.isfinite(lon) and math.isfinite(lat)):
            raise FeatureQueryError("GetFeatureInfo 坐标非法")
        raw_tolerance = (
            _DEFAULT_FEATURE_INFO_TOLERANCE_DEG if tolerance_deg is None else tolerance_deg
        )
        if isinstance(raw_tolerance, bool):
            raise FeatureQueryError("GetFeatureInfo 点击容差必须为非负有限数值")
        try:
            tolerance_value = float(raw_tolerance)
        except (TypeError, ValueError) as exc:
            raise FeatureQueryError("GetFeatureInfo 点击容差必须为非负有限数值") from exc
        if not math.isfinite(tolerance_value) or tolerance_value < 0:
            raise FeatureQueryError("GetFeatureInfo 点击容差必须为非负有限数值")

        tolerance_in_layer_units = (
            tolerance_value if layer.srid == 4326 else tolerance_value * _METERS_PER_DEGREE
        )

        async with self._read_transaction() as conn:
            schema = await self._get_table_schema(conn, layer)
            geom_ident = sql.SQL("t.{}").format(sql.Identifier(schema.geometry_column))
            point_sql = sql.SQL("ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s)")
            where_clause = sql.SQL("ST_DWithin({geom}, {point}, %s)").format(
                geom=geom_ident, point=point_sql
            )
            distance_order = sql.SQL("ST_Distance({geom}, {point})").format(
                geom=geom_ident, point=point_sql
            )
            return await self._execute_feature_query(
                conn,
                layer,
                schema,
                where_clause=where_clause,
                where_params=(lon, lat, layer.srid, tolerance_in_layer_units),
                count=count,
                start_index=0,
                distance_order_by=distance_order,
                distance_order_params=(lon, lat, layer.srid),
            )

    # ------------------------------------------------------------------
    # MVT 矢量瓦片（PostGIS ST_AsMVT）
    # ------------------------------------------------------------------

    @staticmethod
    def _mvt_attribute_columns(schema: TableSchema) -> tuple[str, ...]:
        """选择 MVT 输出属性：主键优先，仅取白名单非几何列并裁剪到上限。"""

        attributes: list[str] = []
        if schema.primary_key and schema.primary_key in schema.property_columns:
            attributes.append(schema.primary_key)
        for column in schema.property_columns:
            if column not in attributes:
                attributes.append(column)
        return tuple(attributes[:MVT_MAX_ATTRIBUTES])

    @staticmethod
    def _build_mvt_query(
        schema: TableSchema,
        *,
        layer_name: str,
        z: int,
        x: int,
        y: int,
    ) -> tuple[sql.Composable, tuple[Any, ...]]:
        """构造只读、绑定参数的 MVT 查询；表名/列名只来自白名单结构。"""

        attributes = CatalogRepo._mvt_attribute_columns(schema)
        feature_id_name = (
            schema.primary_key
            if schema.primary_key is not None and schema.primary_key in attributes
            else None
        )
        table_ident = sql.SQL("{}.{}").format(
            sql.Identifier(schema.schema), sql.Identifier(schema.table)
        )
        geom_ident = sql.SQL("t.{}").format(sql.Identifier(schema.geometry_column))
        geometry_mvt = sql.SQL(
            "ST_AsMVTGeom(ST_Transform({geom}, 3857), bounds.geom, "
            "{extent}, {buffer}, true) AS geom"
        ).format(
            geom=geom_ident,
            extent=sql.Literal(MVT_EXTENT),
            buffer=sql.Literal(MVT_BUFFER),
        )
        select_columns: list[sql.Composable] = [geometry_mvt]
        for column in attributes:
            select_columns.append(sql.SQL("t.{}").format(sql.Identifier(column)))
        select_list = sql.SQL(", ").join(select_columns)
        feature_id_arg = sql.SQL("") if feature_id_name is None else sql.SQL(", %s")
        query = sql.SQL(
            "WITH bounds AS (SELECT ST_TileEnvelope(%s, %s, %s) AS geom), "
            "mvt_rows AS ("
            "SELECT {select_list} FROM {table} AS t, bounds "
            "WHERE ST_Intersects(ST_Transform({geom}, 3857), bounds.geom)"
            ") "
            "SELECT ST_AsMVT(mvt_rows.*, %s, {extent}, 'geom'{feature_id_arg}) AS tile "
            "FROM mvt_rows WHERE geom IS NOT NULL"
        ).format(
            select_list=select_list,
            table=table_ident,
            geom=geom_ident,
            extent=sql.Literal(MVT_EXTENT),
            feature_id_arg=feature_id_arg,
        )
        params: list[Any] = [z, x, y, layer_name]
        if feature_id_name is not None:
            params.append(feature_id_name)
        return query, tuple(params)

    async def query_mvt_tile(
        self,
        layer: LayerRecord,
        z: int,
        x: int,
        y: int,
    ) -> bytes:
        """执行白名单矢量表的 MVT 瓦片查询并返回 PBF 字节（空瓦片返回 b""）。"""

        if not layer.is_vector:
            raise FeatureQueryError("MVT 仅支持矢量图层")
        if layer.srid <= 0:
            raise FeatureQueryError("要素表 SRID 元数据非法")
        for value, name in ((z, "z"), (x, "x"), (y, "y")):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise FeatureQueryError(f"MVT {name} 必须为非负整数")
        if z > self._settings.max_tile_zoom:
            raise FeatureQueryError("MVT 缩放级别超出上限")
        if x >= (1 << z) or y >= (1 << z):
            raise FeatureQueryError("MVT 瓦片坐标越界")

        async with self._read_transaction() as conn:
            schema = await self._get_table_schema(conn, layer)
            query, params = self._build_mvt_query(
                schema,
                layer_name=layer.slug,
                z=z,
                x=x,
                y=y,
            )
            cursor = await conn.execute(query, params)
            row = await cursor.fetchone()
        if row is None:
            return b""
        if isinstance(row, dict):
            raw = row.get("tile")
        elif isinstance(row, (tuple, list)):
            raw = row[0] if row else None
        else:
            raw = None
        if raw is None:
            return b""
        if isinstance(raw, memoryview):
            return bytes(raw)
        if isinstance(raw, (bytes, bytearray)):
            return bytes(raw)
        raise FeatureQueryError("MVT 查询未返回二进制瓦片")

    async def query_mvt(
        self,
        layer: LayerRecord,
        z: int,
        x: int,
        y: int,
    ) -> bytes:
        """``query_mvt_tile`` 的兼容别名。"""

        return await self.query_mvt_tile(layer, z, x, y)
