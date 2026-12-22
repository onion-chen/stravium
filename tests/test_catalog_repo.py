"""只读 PostGIS 仓储测试：白名单表名、预编译绑定、只读事务与 statement_timeout。"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any

import psycopg
import pytest
from psycopg import sql
from psycopg_pool import PoolTimeout

from conftest import make_layer
from gis_map_server.db.catalog_repo import (
    MVT_BUFFER,
    MVT_EXTENT,
    MVT_MAX_ATTRIBUTES,
    CatalogRepo,
)
from gis_map_server.errors import DatabaseUnavailableError, FeatureQueryError
from gis_map_server.models import FeatureRecord


def _text(query: Any) -> str:
    if isinstance(query, str):
        return query
    return query.as_string(None)


class FakeCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    async def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)


class FakeConnection:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.queries: list[tuple[str, Any]] = []
        self.transaction_calls = 0
        self.execute_error: Exception | None = None

    @asynccontextmanager
    async def transaction(self):
        self.transaction_calls += 1
        yield

    async def execute(self, query: Any, params: Any = None) -> FakeCursor:
        text = _text(query)
        self.queries.append((text, params))
        if self.execute_error is not None:
            raise self.execute_error
        result = self.handler(text, params)
        return FakeCursor(result if isinstance(result, list) else [])


class FakePool:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection_object = connection
        self.connection_calls = 0
        self.error: Exception | None = None

    @asynccontextmanager
    async def connection(self):
        self.connection_calls += 1
        if self.error is not None:
            raise self.error
        yield self.connection_object


def _row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": 1,
        "slug": "parks",
        "name": "测试公园",
        "dataset_id": 42,
        "service_type": "wms_wmts",
        "service_version": "1.3.0",
        "style_key": "styles/layer_1_v2.xml",
        "style_version": 2,
        "visibility": "public",
        "min_zoom": 0,
        "max_zoom": 18,
        "enabled": True,
        "category": "vector",
        "artifact_key": None,
        "table_name": "gis_core.gis_layers",
        "srid": 3857,
        "bbox": [115.0, 38.0, 118.0, 41.0],
        "center_lng": None,
        "center_lat": None,
        "center_alt": None,
        "meta_json": {"source": "test"},
        "status": "ready",
    }
    row.update(overrides)
    return row


def _feature_handler(
    columns: list[dict[str, str]] | None = None, pks: list[dict[str, str]] | None = None
):
    schema_columns = (
        columns
        if columns is not None
        else [
            {"column_name": "id", "udt_name": "int4"},
            {"column_name": "name", "udt_name": "text"},
            {"column_name": "geom", "udt_name": "geometry"},
        ]
    )
    primary_keys = pks if pks is not None else [{"column_name": "id"}]

    def handler(query: str, params: Any) -> list[dict[str, Any]]:
        if "information_schema.columns" in query:
            return schema_columns
        if "information_schema.table_constraints" in query:
            return primary_keys
        if "ST_AsGeoJSON" in query:
            return [
                {
                    "geometry_json": json.dumps({"type": "Point", "coordinates": [116.4, 39.9]}),
                    "properties": {"id": 1, "name": "天坛"},
                    "feature_id": "1",
                }
            ]
        if "FROM gis_core.gis_layers AS l" in query:
            return [_row()]
        return []

    return handler


def _repo(settings_factory, handler=None) -> tuple[CatalogRepo, FakeConnection, FakePool]:
    connection = FakeConnection(handler or _feature_handler())
    pool = FakePool(connection)
    repo = CatalogRepo(settings_factory(), pool=pool)
    return repo, connection, pool


def test_row_to_layer_enforces_table_whitelist_and_flags():
    repo = CatalogRepo.__new__(CatalogRepo)  # 仅测试纯转换函数，不构造连接池。
    layer = repo._row_to_layer(
        _row(
            table_name="gis_core.gis_layers",
            category="IMAGERY",
            artifact_key="cog/dem.tif",
            srid=None,
            center_lng=116.4,
            center_lat=39.9,
            center_alt=48.5,
        )
    )
    assert layer.feature_table == "gis_data.layer_42"
    assert layer.table_name == "gis_data.layer_42"
    assert layer.is_vector is False
    assert layer.is_raster is True
    assert layer.category == "imagery"
    assert layer.service_type == "wms_wmts"
    assert layer.service_version == "1.3.0"
    assert layer.artifact_key == "cog/dem.tif"
    assert layer.srid == 4326
    assert layer.bbox == (115.0, 38.0, 118.0, 41.0)
    assert layer.center_lng == 116.4
    assert layer.center_lat == 39.9
    assert layer.center_alt == 48.5
    assert layer.meta_json == {"source": "test"}
    assert layer.is_publishable is True
    assert layer.is_terrain is False
    assert layer.is_model_3d is False
    vector = repo._row_to_layer(
        _row(
            category="vector",
            artifact_key=None,
            service_type="wfs",
            style_key=None,
            bbox="{bad",
            meta_json="not-json",
        )
    )
    assert vector.is_vector is True
    assert vector.is_raster is False
    assert vector.style_key is None
    assert vector.artifact_key is None
    assert vector.service_type == "wfs"
    assert vector.service_version == "2.0.0"
    assert vector.bbox is None
    assert vector.meta_json == {}
    wms_111 = repo._row_to_layer(
        _row(service_type="wms_wmts", service_version="1.1.1", style_key="styles/layer_1_v2.xml")
    )
    assert wms_111.service_version == "1.1.1"
    wfs_110 = repo._row_to_layer(_row(service_type="wfs", service_version="1.1.0"))
    assert wfs_110.service_version == "1.1.0"
    legacy_wfs = repo._row_to_layer(_row(service_type="wfs", service_version=None))
    assert legacy_wfs.service_version == "2.0.0"
    terrain = repo._row_to_layer(
        _row(
            category="terrain",
            artifact_key="terrain/42",
            service_type="terrain",
            style_key=None,
            center_lng="120.5",
            center_lat="30.25",
            center_alt="not-a-number",
        )
    )
    assert terrain.is_terrain is True
    assert terrain.is_vector is False
    assert terrain.is_raster is False
    assert terrain.center_lng == 120.5
    assert terrain.center_lat == 30.25
    assert terrain.center_alt is None
    model = repo._row_to_layer(
        _row(
            category="model_3d",
            artifact_key="models/42/tileset.json",
            service_type="3dtiles",
            style_key=None,
        )
    )
    assert model.is_model_3d is True
    assert model.is_terrain is False
    assert model.artifact_key == "models/42/tileset.json"


def test_layer_select_uses_unified_console_columns_and_no_legacy_names():
    from gis_map_server.db.catalog_repo import _LAYER_SELECT

    query = _text(_LAYER_SELECT)
    for column in (
        "l.service_type",
        "d.category",
        "d.artifact_key",
        "d.center_lng",
        "d.center_lat",
        "d.center_alt",
    ):
        assert column in query
    for legacy in ("d.data_type", "d.cog_key"):
        assert legacy not in query
    # V3__split_schemas.sql 后业务元数据表位于 gis_core，不再访问 public。
    assert "FROM gis_core.gis_layers AS l" in query
    assert "JOIN gis_core.gis_datasets AS d ON d.id = l.dataset_id" in query
    assert "l.service_version" in query
    assert "public." not in query


async def test_read_transaction_is_read_only_with_local_statement_timeout(settings_factory):
    repo, connection, _pool = _repo(settings_factory)
    async with repo._read_transaction() as conn:
        assert conn is connection
    assert connection.transaction_calls == 1
    assert connection.queries[0] == ("SET TRANSACTION READ ONLY", None)
    assert connection.queries[1][0] == "SELECT set_config('statement_timeout', %s, true)"
    assert connection.queries[1][1] == ("10000",)

    connection.queries.clear()
    async with repo._read_transaction(timeout_ms=1234):
        pass
    assert connection.queries[1][1] == ("1234",)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (PoolTimeout("pool timeout"), DatabaseUnavailableError),
        (psycopg.OperationalError("connection refused host=secret-host"), DatabaseUnavailableError),
        (psycopg.InterfaceError("closed"), DatabaseUnavailableError),
        (psycopg.ProgrammingError("syntax error in internal query"), FeatureQueryError),
    ],
)
async def test_read_transaction_maps_database_errors_without_leaking_dsn(
    settings_factory, error, expected
):
    repo, connection, pool = _repo(settings_factory)
    if isinstance(error, PoolTimeout):
        pool.error = error
    else:
        connection.execute_error = error
    with pytest.raises(expected) as info:
        async with repo._read_transaction():
            pass
    assert "secret-host" not in str(info.value)
    assert "syntax error" not in str(info.value)


async def test_layer_catalog_queries_and_none_result(settings_factory):
    repo, connection, _pool = _repo(settings_factory)
    layers = await repo.list_publishable_layers()
    assert len(layers) == 1
    assert layers[0].table_name == "gis_data.layer_42"
    query, params = connection.queries[-1]
    assert "FROM gis_core.gis_layers AS l" in query
    assert "JOIN gis_core.gis_datasets AS d ON d.id = l.dataset_id" in query
    assert "WHERE l.enabled = TRUE AND d.status = 'ready' ORDER BY l.id ASC" in query
    assert params is None
    # 只读事务控制语句在该查询前执行。
    assert connection.queries[0][0] == "SET TRANSACTION READ ONLY"
    assert connection.queries[1][0].startswith("SELECT set_config('statement_timeout'")

    layer = await repo.get_layer_by_slug("parks")
    assert layer is not None and layer.slug == "parks"
    query, params = connection.queries[-1]
    assert "WHERE l.slug = %s LIMIT 1" in query
    assert params == ("parks",)
    assert "parks" not in query

    repo_none, _connection_none, _ = _repo(settings_factory, lambda query, params: [])
    assert await repo_none.get_layer_by_slug("missing") is None


async def test_ping_runs_select_1_with_readonly_transaction(settings_factory):
    repo, connection, _pool = _repo(settings_factory)
    await repo.ping(timeout_ms=2500)
    assert connection.queries[0][0] == "SET TRANSACTION READ ONLY"
    assert connection.queries[1][1] == ("2500",)
    assert connection.queries[2][0] == "SELECT 1 AS ok"


async def test_query_features_builds_parameterized_sql_on_whitelisted_table(settings_factory):
    repo, connection, _pool = _repo(settings_factory)
    layer = make_layer(dataset_id=42, slug="parks", srid=3857, table_name="gis_core.gis_layers")
    records = await repo.query_features(
        layer,
        count=5,
        start_index=2,
        bbox_wgs84=(115.0, 38.0, 118.0, 41.0),
    )
    assert len(records) == 1
    record = records[0]
    assert isinstance(record, FeatureRecord)
    assert record.geometry == {"type": "Point", "coordinates": [116.4, 39.9]}
    assert record.properties == {"id": 1, "name": "天坛"}
    assert record.feature_id == "parks.1"
    feature_text, feature_params = connection.queries[-1]
    assert 'FROM "gis_data"."layer_42" AS t' in feature_text
    assert "gis_core.gis_layers" not in feature_text
    assert 'ST_AsGeoJSON(ST_Transform(t."geom", 4326), 6)' in feature_text
    assert (
        'ST_Intersects(t."geom", ST_Transform(ST_MakeEnvelope(%s, %s, %s, %s, 4326), %s))'
        in feature_text
    )
    assert "jsonb_build_object('id', t.\"id\", 'name', t.\"name\")" in feature_text
    assert 'ORDER BY t."id" ASC LIMIT %s OFFSET %s' in feature_text
    assert "115.0" not in feature_text and "116.4" not in feature_text
    assert feature_params == (115.0, 38.0, 118.0, 41.0, 3857, 5, 2)
    assert connection.transaction_calls == 1
    assert [query[0] for query in connection.queries[:2]] == [
        "SET TRANSACTION READ ONLY",
        "SELECT set_config('statement_timeout', %s, true)",
    ]
    assert len(connection.queries) == 5

    # 同表第二次查询命中进程内 schema 缓存，不再重复查询 information_schema。
    await repo.query_features(layer, count=1)
    assert len(connection.queries) == 8
    last_text, last_params = connection.queries[-1]
    assert "ST_Intersects" not in last_text
    assert "WHERE" not in last_text
    assert last_params == (1, 0)
    assert connection.transaction_calls == 2


async def test_query_features_without_primary_key_uses_ctid_and_no_bbox_where(settings_factory):
    repo, connection, _pool = _repo(settings_factory, _feature_handler(pks=[]))
    layer = make_layer(dataset_id=42, srid=4326)
    records = await repo.query_features(layer, count=1)
    assert records[0].feature_id == "parks.1"
    feature_text, feature_params = connection.queries[-1]
    assert "t.ctid::text AS feature_id" in feature_text
    assert "ORDER BY t.ctid ASC LIMIT %s OFFSET %s" in feature_text
    assert "ST_Intersects" not in feature_text
    assert feature_params == (1, 0)


async def test_query_feature_info_uses_st_dwithin_and_distance_order(settings_factory):
    repo, connection, _pool = _repo(settings_factory)
    layer = make_layer(dataset_id=42, srid=3857)
    records = await repo.query_feature_info(layer, lon=116.4, lat=39.9, count=3, tolerance_deg=0.01)
    assert len(records) == 1
    feature_text, feature_params = connection.queries[-1]
    assert (
        'ST_DWithin(t."geom", ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s), %s)'
        in feature_text
    )
    assert (
        'ORDER BY ST_Distance(t."geom", ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s))'
        ' ASC, t."id" ASC LIMIT %s OFFSET %s'
    ) in feature_text
    assert "ST_Intersects" not in feature_text
    assert 'FROM "gis_data"."layer_42" AS t' in feature_text
    # 3857 为米制投影：0.01° 容差按 1°≈111320m 换算后绑定为 1113.2m。
    assert feature_params[:3] == (116.4, 39.9, 3857)
    assert feature_params[3] == pytest.approx(1113.2)
    assert feature_params[4:] == (116.4, 39.9, 3857, 3, 0)
    assert "116.4" not in feature_text


async def test_query_feature_info_default_tolerance_for_wgs84_and_tiebreak(settings_factory):
    repo, connection, _pool = _repo(settings_factory)
    layer = make_layer(dataset_id=42, srid=4326)
    records = await repo.query_feature_info(layer, lon=116.4, lat=39.9, count=4)
    assert len(records) == 1
    feature_text, feature_params = connection.queries[-1]
    assert (
        'ST_DWithin(t."geom", ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s), %s)'
        in feature_text
    )
    assert (
        'ORDER BY ST_Distance(t."geom", ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s))'
        ' ASC, t."id" ASC LIMIT %s OFFSET %s'
    ) in feature_text
    # 4326 直接使用度数容差；未传 tolerance_deg 时用 0.001° 兜底。
    assert feature_params == (116.4, 39.9, 4326, 0.001, 116.4, 39.9, 4326, 4, 0)


@pytest.mark.parametrize(
    "bad_arguments",
    [
        {"lon": 116.4, "lat": 39.9, "count": 0},
        {"lon": float("nan"), "lat": 39.9, "count": 1},
        {"lon": 116.4, "lat": float("inf"), "count": 1},
        {"lon": 116.4, "lat": 39.9, "count": 1, "tolerance_deg": -0.01},
        {"lon": 116.4, "lat": 39.9, "count": 1, "tolerance_deg": float("nan")},
        {"lon": 116.4, "lat": 39.9, "count": 1, "tolerance_deg": float("inf")},
    ],
)
async def test_query_feature_info_argument_guards(settings_factory, bad_arguments):
    repo, connection, _pool = _repo(settings_factory)
    layer = make_layer(dataset_id=42)
    with pytest.raises(FeatureQueryError):
        await repo.query_feature_info(layer, **bad_arguments)
    assert connection.queries == []


async def test_feature_queries_reject_raster_and_invalid_layer_metadata(settings_factory):
    repo, connection, _pool = _repo(settings_factory)
    raster = make_layer(dataset_id=42, category="imagery", artifact_key="dem.tif")
    with pytest.raises(FeatureQueryError):
        await repo.query_features(raster, count=1)
    with pytest.raises(FeatureQueryError):
        await repo.query_feature_info(raster, lon=1.0, lat=1.0, count=1)
    vector = make_layer(dataset_id=42, srid=0)
    with pytest.raises(FeatureQueryError):
        await repo.query_features(vector, count=1)
    with pytest.raises(FeatureQueryError):
        await repo.query_features(vector, count=-1)
    assert connection.queries == []


@pytest.mark.parametrize(
    "columns",
    [
        [],
        [{"column_name": "id", "udt_name": "int4"}, {"column_name": "name", "udt_name": "text"}],
    ],
)
async def test_schema_without_geometry_or_missing_table_is_feature_query_error(
    settings_factory, columns
):
    repo, connection, _pool = _repo(settings_factory, _feature_handler(columns=columns))
    layer = make_layer(dataset_id=42)
    with pytest.raises(FeatureQueryError):
        await repo.query_features(layer, count=1)
    assert connection.transaction_calls == 1
    assert all("ST_AsGeoJSON" not in text for text, _ in connection.queries)


def test_select_expressions_ignore_non_geometry_columns_and_quote_identifiers():
    from gis_map_server.models import TableSchema

    schema = TableSchema(
        schema="gis_data",
        table="layer_42",
        geometry_column="geom",
        columns=("id", "weird name", "geom", "geog"),
        primary_key="id",
        geometry_columns=("geom", "geog"),
    )
    geometry_json, properties_json, feature_id, order_by = CatalogRepo._select_expressions(schema)
    geometry = _text(geometry_json)
    assert geometry == 'ST_AsGeoJSON(ST_Transform(t."geom", 4326), 6)'
    props = _text(properties_json)
    assert '"weird name"' in props
    assert "'weird name'" in props
    assert "geog" not in props
    assert _text(feature_id) == 't."id"::text'
    assert _text(order_by) == 't."id"'


@pytest.mark.parametrize("attribute_count", [0, 1, 39, 40, 41, 80, 81, 168])
def test_select_expressions_chunk_wide_table_jsonb_to_postgres_argument_limit(attribute_count):
    """宽表属性不能塞进单个 jsonb_build_object（PostgreSQL 单函数最多 100 实参）。"""

    from gis_map_server.models import TableSchema

    attributes = tuple(f"attr_{index:03d}" for index in range(attribute_count))
    schema = TableSchema(
        schema="gis_data",
        table="layer_60",
        geometry_column="geom",
        columns=("id", *attributes, "geom"),
        primary_key="id",
        geometry_columns=("geom",),
    )
    _geometry_json, properties_json, _feature_id, _order_by = CatalogRepo._select_expressions(
        schema
    )
    props = _text(properties_json)
    property_count = attribute_count + 1  # 含主键列 id
    if property_count <= 40:
        assert props.count("jsonb_build_object(") == 1
        assert " || " not in props
    else:
        assert " || " in props
    chunks = props.split(" || ")
    assert len(chunks) == (property_count + 39) // 40
    counted_pairs = 0
    for chunk in chunks:
        assert chunk.startswith("jsonb_build_object(") and chunk.endswith(")")
        inner = chunk[len("jsonb_build_object(") : -1]
        args = inner.split(", ")
        # 每块最多 80 实参（40 对），低于 PostgreSQL 的 100 实参硬上限。
        assert len(args) <= 100
        assert len(args) % 2 == 0
        pairs_in_chunk = len(args) // 2
        assert 1 <= pairs_in_chunk <= 50
        counted_pairs += pairs_in_chunk
    assert counted_pairs == property_count
    for name in ("id", *attributes):
        assert f"'{name}'" in props
        assert f't."{name}"' in props
    assert 't."geom"' not in props


def test_api_helpers_keep_identifier_sql_injection_out_of_query():
    ident = sql.SQL("SELECT * FROM {}.{}").format(
        sql.Identifier("gis_data"), sql.Identifier("layer_1; DROP TABLE x")
    )
    rendered = _text(ident)
    assert rendered == 'SELECT * FROM "gis_data"."layer_1; DROP TABLE x"'
    assert rendered.count(";") == 1


def _mvt_handler(columns=None, pks=None, tile: bytes = b"mvt-tile"):
    base = _feature_handler(columns, pks)

    def handler(query: str, params: Any) -> list[dict[str, Any]]:
        if "ST_AsMVT(" in query:
            return [{"tile": tile}]
        return base(query, params)

    return handler


async def test_query_mvt_tile_builds_postgis_mvt_query(settings_factory):
    repo, connection, _pool = _repo(
        settings_factory,
        handler=_mvt_handler(tile=b"mvt-payload"),
    )
    layer = make_layer(dataset_id=42, service_type="mvt", service_version="1.0")
    result = await repo.query_mvt_tile(layer, 3, 2, 1)
    assert result == b"mvt-payload"
    text, params = connection.queries[-1]
    assert "ST_TileEnvelope(%s, %s, %s)" in text
    assert (
        'ST_AsMVTGeom(ST_Transform(t."geom", 3857), bounds.geom, '
        f"{MVT_EXTENT}, {MVT_BUFFER}, true) AS geom"
    ) in text
    assert "ST_AsMVT(mvt_rows.*, %s, 4096, 'geom', %s) AS tile" in text
    assert 'FROM "gis_data"."layer_42" AS t' in text
    assert 't."id"' in text
    assert 't."name"' in text
    assert 'AS geom, t."geom"' not in text
    assert "ORDER BY" not in text
    assert params == (3, 2, 1, "parks", "id")
    assert "3" not in text.split("ST_TileEnvelope(")[1].split(")")[0]


async def test_query_mvt_tile_trims_wide_table_attributes(settings_factory):
    attribute_columns = [
        {"column_name": f"attr_{index:02d}", "udt_name": "text"} for index in range(60)
    ]
    columns = [
        {"column_name": "ogc_fid", "udt_name": "int4"},
        *attribute_columns,
        {"column_name": "geom", "udt_name": "geometry"},
    ]
    repo, connection, _pool = _repo(
        settings_factory,
        handler=_mvt_handler(columns=columns, pks=[{"column_name": "ogc_fid"}], tile=b"wide"),
    )
    layer = make_layer(dataset_id=60, service_type="mvt", service_version="1.0")
    assert await repo.query_mvt_tile(layer, 10, 844, 387) == b"wide"
    text, params = connection.queries[-1]
    assert MVT_MAX_ATTRIBUTES == 32
    assert 't."ogc_fid"' in text
    assert 't."attr_30"' in text
    assert 't."attr_31"' not in text
    assert 't."attr_59"' not in text
    assert 'AS geom, t."geom"' not in text
    assert params == (10, 844, 387, "parks", "ogc_fid")
    # 主键 + 31 个属性列，共 32 个白名单非几何列；几何只出现在 MVT 几何表达式中。
    assert text.count('t."attr_') == 31
    assert text.count('t."ogc_fid"') == 1


async def test_query_mvt_tile_empty_result_and_argument_guards(settings_factory):
    repo, connection, _pool = _repo(
        settings_factory,
        handler=_mvt_handler(tile=b""),
    )
    layer = make_layer(dataset_id=42, service_type="mvt", service_version="1.0")
    assert await repo.query_mvt_tile(layer, 0, 0, 0) == b""
    before = len(connection.queries)
    for args in (
        (0, 1, 0),
        (0, 0, 1),
        (21, 0, 0),
        (-1, 0, 0),
        (1, -1, 0),
    ):
        with pytest.raises(FeatureQueryError):
            await repo.query_mvt_tile(layer, *args)
    assert len(connection.queries) == before
