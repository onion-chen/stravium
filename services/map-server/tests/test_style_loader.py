"""样式安全装载与 Mapnik 引擎 LRU 测试：占位符、XXE、数据源白名单、SVG 与版本缓存。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from lxml import etree

import gis_map_server.render.mapnik_engine as mapnik_engine_module
from conftest import make_layer
from gis_map_server.errors import MapRenderError, UpstreamServiceError
from gis_map_server.metrics import Metrics
from gis_map_server.render.mapnik_engine import MapnikEngine
from gis_map_server.render.projection import xyz_to_bbox
from gis_map_server.render.style_loader import (
    LoadedStyle,
    StyleLoader,
    StyleResourceNotFoundError,
    StyleStorageError,
    StyleValidationError,
)
from gis_map_server.storage.s3_client import (
    StorageObjectNotFoundError,
    StorageObjectTooLargeError,
    StorageUnavailableError,
)

_SHELL = """<?xml version="1.0" encoding="utf-8"?>
<Map background-color="#ffffff">
  <Style name="s">
    <Rule>
      <PolygonSymbolizer fill="#336699"/>
      __SYMBOLIZER__
    </Rule>
  </Style>
  <Layer name="l" srs="+proj=longlat +datum=WGS84 +no_defs">
    <StyleName>s</StyleName>
    __DATASOURCE__
  </Layer>
  __EXTRA__
</Map>
"""

_POSTGIS = """<Datasource>
  <Parameter name="type">postgis</Parameter>
  <Parameter name="host">${PG_READ_HOST}</Parameter>
  <Parameter name="port">${PG_READ_PORT}</Parameter>
  <Parameter name="dbname">${PG_READ_DB}</Parameter>
  <Parameter name="user">${PG_READ_USER}</Parameter>
  <Parameter name="password">${PG_READ_PASSWORD}</Parameter>
  <Parameter name="table">__TABLE__</Parameter>
  <Parameter name="geometry_field">geom</Parameter>
  <Parameter name="srid">4326</Parameter>
</Datasource>"""

_GDAL = """<Datasource>
  <Parameter name="type">gdal</Parameter>
  <Parameter name="file">__FILE__</Parameter>
</Datasource>"""

_SAFE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
    '<defs><linearGradient id="g"><stop offset="0" stop-color="#fff"/></linearGradient>'
    '<path id="p" d="M0 0h10v10z"/></defs>'
    '<style>.a{fill:url(#g)}</style><use href="#p" class="a"/></svg>'
)


def _postgis_xml(table: str = "gis_data.layer_10", **replacements: str) -> str:
    datasource = _POSTGIS.replace("__TABLE__", table)
    for key, value in replacements.items():
        datasource = datasource.replace("${" + key + "}", value)
    return _SHELL.replace("__DATASOURCE__", datasource)


def _gdal_xml(file_value: str, extra_param: str = "") -> str:
    datasource = _GDAL.replace("__FILE__", file_value).replace(
        "</Datasource>", extra_param + "</Datasource>"
    )
    return _SHELL.replace("__DATASOURCE__", datasource)


def _symbol_xml(file_value: str, extra: str = "") -> str:
    symbolizer = f'<PointSymbolizer file="{file_value}" allow_overlap="false"/>'
    return _SHELL.replace("__SYMBOLIZER__", symbolizer).replace("__EXTRA__", extra)


class FakeStyleStorage:
    """只实现 ``get_object`` 的内存样式桶，模拟不存在的对象、超限与存储故障。"""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.calls: list[tuple[str, str, int]] = []
        self.error: Exception | None = None

    def get_object(self, bucket: str, key: str, *, max_bytes: int) -> bytes:
        self.calls.append((bucket, key, max_bytes))
        if self.error is not None:
            raise self.error
        if key not in self.objects:
            raise StorageObjectNotFoundError("missing")
        payload = self.objects[key]
        if len(payload) > max_bytes:
            raise StorageObjectTooLargeError("too large")
        return payload


@pytest.fixture
def loader_ctx(settings_factory):
    settings = settings_factory()
    storage = FakeStyleStorage()
    return SimpleNamespace(
        settings=settings, storage=storage, loader=StyleLoader(settings, storage)
    )


def _put_xml(ctx, layer, xml: str | bytes) -> str:
    key = layer.style_key or f"styles/layer_{layer.id}_v{layer.style_version}.xml"
    ctx.storage.objects[key] = xml.encode("utf-8") if isinstance(xml, str) else xml
    return key


# ---------------------------------------------------------------------------
# 占位符与 XML 安全
# ---------------------------------------------------------------------------


def test_postgis_placeholders_injected_safely_and_xml_escaped(loader_ctx):
    ctx, layer = loader_ctx, make_layer(style_version=3, style_key="styles/layer_1_v3.xml")
    secret = "pa&ss<\"' >$1-word"
    ctx.settings.pg_read_password = type(ctx.settings.pg_read_password)(secret)
    ctx.settings.pg_read_host = "postgis-ro.internal"
    ctx.settings.pg_read_port = 6543
    ctx.settings.pg_read_db = "gis_ro"
    ctx.settings.pg_read_user = "map_reader"
    xml_key = _put_xml(ctx, layer, _postgis_xml())
    raw = ctx.storage.objects[xml_key]
    assert b"${PG_READ_PASSWORD}" in raw
    assert secret.encode() not in raw

    loaded = ctx.loader.load(layer)
    assert loaded.xml_key == xml_key
    assert loaded.style_version == 3
    assert loaded.base_path == (ctx.settings.style_cache_dir / "layer_1" / "v3").resolve()
    assert loaded.base_path.is_dir()
    parsed = etree.fromstring(loaded.xml.encode("utf-8"))
    params = {item.get("name"): item.text for item in parsed.findall(".//Datasource/Parameter")}
    assert params == {
        "type": "postgis",
        "host": "postgis-ro.internal",
        "port": "6543",
        "dbname": "gis_ro",
        "user": "map_reader",
        "password": secret,
        "table": "gis_data.layer_10",
        "geometry_field": "geom",
        "srid": "4326",
    }
    assert "${PG_READ_" not in loaded.xml
    assert ctx.storage.calls == [
        ("gis-styles", "styles/layer_1_v3.xml", ctx.settings.style_xml_max_bytes)
    ]
    # S3 原始对象不被就地改写。
    assert ctx.storage.objects[xml_key] == raw


def test_unknown_placeholder_is_rejected_without_leaking_password(loader_ctx):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(ctx, layer, '<Map background-color="#fff" data-x="${NOT_SUPPORTED}"/>')
    with pytest.raises(StyleValidationError, match="NOT_SUPPORTED") as info:
        ctx.loader.load(layer)
    assert ctx.settings.pg_read_password.get_secret_value() not in str(info.value)


@pytest.mark.parametrize(
    "payload",
    [
        b'<?xml version="1.0"?><!DOCTYPE Map [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><Map><Title>&xxe;</Title></Map>',
        b'<!ENTITY xxe SYSTEM "file:///etc/passwd"><Map/>',
        b'<?xml version="1.0"?><?xml-stylesheet type="text/xsl" href="http://evil/xsl"?><Map/>',
        b"<Map>\xff\xfe</Map>",
        b"<Map><Style></Map>",
        b"not xml at all",
    ],
)
def test_xxe_dtd_entity_pi_and_invalid_xml_are_rejected(loader_ctx, payload):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(ctx, layer, payload)
    with pytest.raises(StyleValidationError):
        ctx.loader.load(layer)
    assert len(ctx.storage.calls) == 1


def test_invalid_style_key_version_and_missing_objects(loader_ctx):
    ctx = loader_ctx
    for style_key in (
        "../evil.xml",
        "styles/../evil.xml",
        "/etc/evil.xml",
        "styles\\evil.xml",
        "styles/evil.txt",
        "styles/evil.XML",
        "styles/layer_1 v1.xml",
        "styles/%2e%2e/escape.xml",
        "",
        None,
    ):
        with pytest.raises(StyleValidationError):
            ctx.loader.load(make_layer(style_key=style_key))
    with pytest.raises(StyleValidationError):
        ctx.loader.load(make_layer(style_key="styles/a//b.xml"))
    with pytest.raises(StyleValidationError):
        ctx.loader.load(make_layer(style_version=-1))
    assert ctx.storage.calls == []

    missing = make_layer()
    with pytest.raises(StyleResourceNotFoundError):
        ctx.loader.load(missing)
    _put_xml(ctx, missing, b"<Map/>" + b" " * 4096)
    ctx.settings.style_xml_max_bytes = 1024
    with pytest.raises(StyleValidationError):
        ctx.loader.load(missing)
    ctx.storage.error = StorageUnavailableError("s3 down")
    with pytest.raises(StyleStorageError):
        ctx.loader.load(missing)


# ---------------------------------------------------------------------------
# 数据源与外部路径白名单
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "table",
    [
        "gis_data.layer_99",
        "public.gis_layers",
        "gis_data.layer_10; DROP TABLE gis_data.layer_10",
        "(SELECT * FROM gis_data.layer_99) AS t",
        "(SELECT * FROM gis_data.layer_10) AS t; DROP TABLE x",
        "pg_catalog.pg_authid",
        "gis_data.layer_10 JOIN gis_data.layer_11 ON true",
    ],
)
def test_postgis_table_must_be_current_layer_whitelist(loader_ctx, table):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(ctx, layer, _postgis_xml(table))
    with pytest.raises(StyleValidationError, match="table"):
        ctx.loader.load(layer)


@pytest.mark.parametrize(
    "replacements",
    [
        {"PG_READ_PASSWORD": "plaintext-secret"},
        {"PG_READ_HOST": "db.evil.example"},
        {"PG_READ_USER": "other_user"},
        {"PG_READ_DB": "other_db"},
        {"PG_READ_PORT": "9999"},
    ],
)
def test_postgis_credentials_must_use_controlled_placeholders(loader_ctx, replacements):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(ctx, layer, _postgis_xml(**replacements))
    with pytest.raises(StyleValidationError, match="占位符"):
        ctx.loader.load(layer)


def test_postgis_missing_placeholder_or_alias_credential_rejected(loader_ctx):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(
        ctx,
        layer,
        _postgis_xml().replace('<Parameter name="password">${PG_READ_PASSWORD}</Parameter>', ""),
    )
    with pytest.raises(StyleValidationError, match="password"):
        ctx.loader.load(layer)
    _put_xml(
        ctx,
        layer,
        _postgis_xml().replace(
            "</Datasource>", '<Parameter name="database">other</Parameter></Datasource>'
        ),
    )
    with pytest.raises(StyleValidationError, match="database"):
        ctx.loader.load(layer)


@pytest.mark.parametrize(
    "table",
    [
        "gis_data.layer_10",
        "layer_10",
        "GIS_DATA.LAYER_10",
        "(SELECT * FROM gis_data.layer_10) AS t",
        "(select * from layer_10) t",
    ],
)
def test_postgis_allowed_table_forms_load(loader_ctx, table):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(ctx, layer, _postgis_xml(table))
    loaded = ctx.loader.load(layer)
    assert loaded.style_version == 1
    assert loaded.assets == ()


def test_postgis_geometry_table_whitelist_and_extra_parameters(loader_ctx):
    ctx, layer = loader_ctx, make_layer()
    allowed = _postgis_xml().replace(
        "</Datasource>",
        '<Parameter name="geometry_table">gis_data.layer_10</Parameter>'
        '<Parameter name="estimate_extent">true</Parameter></Datasource>',
    )
    _put_xml(ctx, layer, allowed)
    assert ctx.loader.load(layer).style_version == 1
    _put_xml(
        ctx,
        layer,
        _postgis_xml().replace(
            "</Datasource>",
            '<Parameter name="geometry_table">gis_data.layer_11</Parameter></Datasource>',
        ),
    )
    with pytest.raises(StyleValidationError, match="geometry_table"):
        ctx.loader.load(layer)


@pytest.mark.parametrize(
    "datasource",
    [
        '<Datasource><Parameter name="type">shapefile</Parameter>'
        '<Parameter name="file">/etc/passwd</Parameter></Datasource>',
        '<Datasource><Parameter name="type">ogr</Parameter>'
        '<Parameter name="file">/etc/passwd</Parameter></Datasource>',
        '<Datasource><Parameter name="type">csv</Parameter>'
        '<Parameter name="file">/etc/passwd</Parameter></Datasource>',
        "<Datasource/>",
    ],
)
def test_disallowed_datasource_types_and_external_paths_rejected(loader_ctx, datasource):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(ctx, layer, _SHELL.replace("__DATASOURCE__", datasource))
    with pytest.raises(StyleValidationError):
        ctx.loader.load(layer)


def test_gdal_datasource_only_for_raster_with_exact_vsis3_cog_key(loader_ctx):
    ctx = loader_ctx
    raster = make_layer(
        slug="dem",
        category="imagery",
        artifact_key="cog/dem.tif",
        style_key="styles/layer_1_v1.xml",
    )
    _put_xml(ctx, raster, _gdal_xml("/vsis3/gis-cog/cog/dem.tif"))
    loaded = ctx.loader.load(raster)
    assert loaded.xml_key == "styles/layer_1_v1.xml"

    for wrong_file in (
        "/vsis3/gis-cog/other.tif",
        "/vsis3/gis-cog/cog/../dem.tif",
        "/vsis3/gis-cog/../../etc/passwd",
        "http://evil.example/dem.tif",
        "/etc/passwd.tif",
        "/vsis3/other-bucket/cog/dem.tif",
    ):
        _put_xml(ctx, raster, _gdal_xml(wrong_file))
        with pytest.raises(StyleValidationError, match="file"):
            ctx.loader.load(raster)
    _put_xml(
        ctx,
        raster,
        _gdal_xml(
            "/vsis3/gis-cog/cog/dem.tif",
            extra_param='<Parameter name="base">http://evil</Parameter>',
        ),
    )
    with pytest.raises(StyleValidationError):
        ctx.loader.load(raster)
    # 图层类型与数据源不匹配。
    _put_xml(ctx, make_layer(), _gdal_xml("/vsis3/gis-cog/cog/dem.tif"))
    with pytest.raises(StyleValidationError):
        ctx.loader.load(make_layer())
    _put_xml(ctx, raster, _postgis_xml())
    with pytest.raises(StyleValidationError):
        ctx.loader.load(raster)


@pytest.mark.parametrize(
    "xml",
    [
        _SHELL.replace("__EXTRA__", '<FileSource name="x">/etc</FileSource>'),
        _SHELL.replace(
            "__DATASOURCE__", _POSTGIS.replace("__TABLE__", "gis_data.layer_10")
        ).replace("<Map ", '<Map font-directory="/etc" '),
        _SHELL.replace(
            "__DATASOURCE__",
            _POSTGIS.replace("__TABLE__", "gis_data.layer_10").replace(
                "<Datasource>", '<Datasource base="tpl">'
            ),
        ),
        _SHELL.replace("__EXTRA__", '<Parameter name="host">${PG_READ_HOST}</Parameter>'),
        _symbol_xml("symbols/pin.svg").replace("<PointSymbolizer ", '<PointSymbolizer base="fs" '),
        '<Map xmlns="http://example.com/ns"><Style/></Map>',
        "<NotMap/>",
    ],
)
def test_file_source_font_directory_datasource_base_and_namespaces_rejected(loader_ctx, xml):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(ctx, layer, xml)
    with pytest.raises(StyleValidationError):
        ctx.loader.load(layer)


# ---------------------------------------------------------------------------
# SVG 校验与本地缓存
# ---------------------------------------------------------------------------


def test_svg_assets_are_fetched_validated_cached_and_normalized(loader_ctx):
    ctx, layer = loader_ctx, make_layer(style_version=2, style_key="styles/layer_1_v2.xml")
    symbolizer = (
        '<PointSymbolizer file=\'url("symbols/pin.svg")\' allow_overlap="false"/>'
        '<PointSymbolizer file="symbols/flag.svg"/>'
        '<PointSymbolizer file="./symbols/pin.svg"/>'
    )
    _put_xml(
        ctx,
        layer,
        _symbol_xml("unused").replace(
            '<PointSymbolizer file="unused" allow_overlap="false"/>', symbolizer
        ),
    )
    pin = _SAFE_SVG.replace('fill="none"', "").encode("utf-8")
    flag = _SAFE_SVG.encode("utf-8")
    ctx.storage.objects["styles/symbols/pin.svg"] = pin
    ctx.storage.objects["styles/symbols/flag.svg"] = flag

    loaded = ctx.loader.load(layer)
    assert loaded.assets == ("symbols/pin.svg", "symbols/flag.svg")
    root = etree.fromstring(loaded.xml.encode("utf-8"))
    files = [item.get("file") for item in root.findall(".//PointSymbolizer")]
    assert files == ["symbols/pin.svg", "symbols/flag.svg", "symbols/pin.svg"]
    assert (loaded.base_path / "symbols" / "pin.svg").read_bytes() == pin
    assert (loaded.base_path / "symbols" / "flag.svg").read_bytes() == flag
    keys = [call[1] for call in ctx.storage.calls]
    assert keys == [
        "styles/layer_1_v2.xml",
        "styles/symbols/pin.svg",
        "styles/symbols/flag.svg",
    ]
    assert all(call[0] == "gis-styles" for call in ctx.storage.calls)


@pytest.mark.parametrize(
    "file_value",
    [
        "../escape.svg",
        "symbols/../../escape.svg",
        "/etc/passwd.svg",
        "https://evil.example/a.svg",
        "file:///etc/passwd.svg",
        "data:image/svg+xml;base64,PHN2Zy8+",
        "symbols\\\\pin.svg",
        "[file]",
        "symbols/pin.png",
        ".hidden.svg",
        "url(http://evil.example/a.svg)",
        "symbols/pin.svg?token=x",
        "",
    ],
)
def test_unsafe_svg_reference_paths_rejected(loader_ctx, file_value):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(ctx, layer, _symbol_xml(file_value))
    if file_value == "":
        # 空 file 属性被 Mapnik 视为无符号，允许但不拉取任何资源。
        assert ctx.loader.load(layer).assets == ()
        return
    with pytest.raises(StyleValidationError):
        ctx.loader.load(layer)
    assert [call[1] for call in ctx.storage.calls] == ["styles/layer_1_v1.xml"]


@pytest.mark.parametrize(
    "svg",
    [
        b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><svg xmlns="http://www.w3.org/2000/svg">&xxe;</svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><style>@import url(http://evil/x.css);</style></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><use href="http://evil/x.svg#a"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><use xlink:href="file:///etc/passwd" xmlns:xlink="http://www.w3.org/1999/xlink"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect style="fill:url(http://evil/x)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(http://evil/x#g)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><image href="data:image/png;base64,AAAA"/></svg>',
        b"<svg>\xff</svg>",
        b"<html/>",
        b"not xml",
    ],
)
def test_svg_active_content_and_external_references_rejected(loader_ctx, svg):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(ctx, layer, _symbol_xml("symbols/pin.svg"))
    ctx.storage.objects["styles/symbols/pin.svg"] = svg
    with pytest.raises(StyleValidationError):
        ctx.loader.load(layer)
    assert not (ctx.settings.style_cache_dir / "layer_1" / "v1" / "symbols" / "pin.svg").exists()


def test_safe_svg_with_internal_style_and_fragment_reference_allowed(loader_ctx):
    ctx, layer = loader_ctx, make_layer()
    _put_xml(ctx, layer, _symbol_xml("symbols/pin.svg"))
    ctx.storage.objects["styles/symbols/pin.svg"] = _SAFE_SVG.encode("utf-8")
    loaded = ctx.loader.load(layer)
    assert loaded.assets == ("symbols/pin.svg",)
    assert (loaded.base_path / "symbols" / "pin.svg").read_text(encoding="utf-8") == _SAFE_SVG


def test_svg_asset_count_missing_oversize_and_unavailable_storage(loader_ctx):
    ctx, layer = loader_ctx, make_layer()
    ctx.settings.style_max_svg_assets = 1
    _put_xml(
        ctx,
        layer,
        _symbol_xml("symbols/a.svg").replace(
            "</Map>", '<PointSymbolizer file="symbols/b.svg"/></Map>'
        ),
    )
    with pytest.raises(StyleValidationError, match="数量"):
        ctx.loader.load(layer)
    assert [call[1] for call in ctx.storage.calls] == ["styles/layer_1_v1.xml"]

    ctx.settings.style_max_svg_assets = 16
    ctx.settings.style_svg_max_bytes = 1024
    _put_xml(ctx, layer, _symbol_xml("symbols/a.svg"))
    with pytest.raises(StyleResourceNotFoundError):
        ctx.loader.load(layer)
    ctx.storage.objects["styles/symbols/a.svg"] = b"<svg>" + b"x" * 2048 + b"</svg>"
    with pytest.raises(StyleValidationError):
        ctx.loader.load(layer)
    ctx.storage.error = StorageUnavailableError("s3 down")
    with pytest.raises(StyleStorageError):
        ctx.loader.load(layer)


# ---------------------------------------------------------------------------
# MapnikEngine：LRU、style_version 与渲染调用
# ---------------------------------------------------------------------------


_MERC_SRS = (
    "+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 +x_0=0 +y_0=0 +k=1 "
    "+units=m +nadgrids=@null +wktext +no_defs"
)

_CONTROL_PLANE_VECTOR_XML = """<?xml version="1.0" encoding="utf-8"?>
<Map srs="__MERC_SRS__" buffer-size="64">
  <Style name="parks">
    <Rule>
      <PolygonSymbolizer fill="#3B82F6" fill-opacity="0.45"/>
      <LineSymbolizer stroke="#1D4ED8" stroke-width="1.2"/>
      <PointSymbolizer/>
      <TextSymbolizer
          face-name="Noto Sans CJK SC Regular" size="11" fill="#0F172A"
          halo-fill="#FFFFFF" halo-radius="1"
      >[name]</TextSymbolizer>
    </Rule>
  </Style>
  <Layer name="parks" srs="+init=epsg:4326">
    <StyleName>parks</StyleName>
    <Datasource>
      <Parameter name="type">postgis</Parameter>
      <Parameter name="host">${PG_READ_HOST}</Parameter>
      <Parameter name="port">${PG_READ_PORT}</Parameter>
      <Parameter name="dbname">${PG_READ_DB}</Parameter>
      <Parameter name="user">${PG_READ_USER}</Parameter>
      <Parameter name="password">${PG_READ_PASSWORD}</Parameter>
      <Parameter name="table">gis_data.layer_10</Parameter>
      <Parameter name="geometry_field">geom</Parameter>
      <Parameter name="srid">4326</Parameter>
      <Parameter name="extent">116.0,39.0,117.0,40.0</Parameter>
      <Parameter name="estimate_extent">false</Parameter>
    </Datasource>
  </Layer>
</Map>
""".replace("__MERC_SRS__", _MERC_SRS)

_CONTROL_PLANE_IMAGERY_XML = """<?xml version="1.0" encoding="utf-8"?>
<Map srs="__MERC_SRS__">
  <Style name="landcover">
    <Rule>
      <RasterSymbolizer opacity="1.0"/>
    </Rule>
  </Style>
  <Layer name="landcover" srs="+init=epsg:3857">
    <StyleName>landcover</StyleName>
    <Datasource>
      <Parameter name="type">gdal</Parameter>
      <Parameter name="file">/vsis3/gis-cog/cog/7/landcover.tif</Parameter>
    </Datasource>
  </Layer>
</Map>
""".replace("__MERC_SRS__", _MERC_SRS)


def test_actual_gis_layers_style_key_is_used_directly_and_legacy_template_is_ignored(loader_ctx):
    ctx = loader_ctx
    # 即使旧部署仍配置了历史模板，也不得改写数据库中的精确对象 Key。
    ctx.settings.style_xml_key_template = "legacy/{style_key}/v{style_version}/style.xml"
    layer = make_layer(
        id=501,
        slug="parks",
        dataset_id=10,
        style_key="styles/layer_501_v7.xml",
        style_version=7,
    )
    assert ctx.loader.style_key_for(layer) == "styles/layer_501_v7.xml"
    ctx.storage.objects["styles/layer_501_v7.xml"] = _CONTROL_PLANE_VECTOR_XML.encode("utf-8")
    ctx.storage.objects["legacy/layer_501_v7/v7/style.xml"] = b"<Map/>"
    loaded = ctx.loader.load(layer)
    assert loaded.xml_key == "styles/layer_501_v7.xml"
    assert (
        loaded.base_path == (ctx.settings.style_cache_dir.resolve() / "layer_501" / "v7").resolve()
    )
    assert loaded.base_path.is_dir()
    assert loaded.assets == ()
    parsed = etree.fromstring(loaded.xml.encode("utf-8"))
    assert parsed.tag == "Map"
    assert parsed.get("buffer-size") == "64"
    # 控制面生成的 +init=epsg:4326 在 PROJ 9 下不可解析，加载器必须规范化为 epsg:4326。
    assert parsed.get("srs") == _MERC_SRS
    assert parsed.find("Layer").get("srs") == "epsg:4326"
    assert "+init=epsg" not in loaded.xml
    params = {item.get("name"): item.text for item in parsed.findall(".//Datasource/Parameter")}
    assert params["table"] == "gis_data.layer_10"
    assert params["host"] == ctx.settings.pg_read_host
    assert params["dbname"] == ctx.settings.pg_read_db
    assert params["password"] == ctx.settings.pg_read_password.get_secret_value()
    assert params["extent"] == "116.0,39.0,117.0,40.0"
    assert params["estimate_extent"] == "false"
    assert [call[1] for call in ctx.storage.calls] == ["styles/layer_501_v7.xml"]
    text_symbolizer = parsed.find(".//TextSymbolizer")
    assert text_symbolizer is not None
    assert text_symbolizer.get("face-name") == "Noto Sans CJK SC Regular"


def test_control_plane_imagery_style_uses_artifact_key_for_exact_vsis3_path(loader_ctx):
    ctx = loader_ctx
    layer = make_layer(
        id=502,
        slug="landcover",
        dataset_id=77,
        category="imagery",
        service_type="wms_wmts",
        artifact_key="cog/7/landcover.tif",
        style_key="styles/layer_502_v3.xml",
        style_version=3,
    )
    ctx.storage.objects["styles/layer_502_v3.xml"] = _CONTROL_PLANE_IMAGERY_XML.encode("utf-8")
    loaded = ctx.loader.load(layer)
    assert loaded.xml_key == "styles/layer_502_v3.xml"
    parsed = etree.fromstring(loaded.xml.encode("utf-8"))
    assert parsed.find("Layer").get("srs") == "epsg:3857"
    assert "+init=epsg" not in loaded.xml
    file_param = next(
        item.text
        for item in parsed.findall(".//Datasource/Parameter")
        if item.get("name") == "file"
    )
    assert file_param == "/vsis3/gis-cog/cog/7/landcover.tif"
    assert [call[1] for call in ctx.storage.calls] == ["styles/layer_502_v3.xml"]

    for bad_artifact in (
        "../raw.tif",
        "cog/../../raw.tif",
        "/cog/landcover.tif",
        "cog\\landcover.tif",
        "cog//landcover.tif",
        "/vsis3/gis-cog/cog/landcover.tif",
        "",
    ):
        bad = make_layer(
            id=503,
            slug="bad-image",
            dataset_id=78,
            category="imagery",
            artifact_key=bad_artifact,
            style_key="styles/layer_503_v1.xml",
            style_version=1,
        )
        ctx.storage.objects["styles/layer_503_v1.xml"] = _CONTROL_PLANE_IMAGERY_XML.encode("utf-8")
        with pytest.raises(StyleValidationError):
            ctx.loader.load(bad)


def test_legacy_proj4_init_srs_is_normalized_on_map_and_layer(loader_ctx):
    ctx = loader_ctx
    layer = make_layer(style_key="styles/layer_1_v8.xml", style_version=8)
    xml = _postgis_xml().replace(
        '<Map background-color="#ffffff">',
        '<Map background-color="#ffffff" srs="+init=epsg:3857">',
    )
    xml = xml.replace(
        'srs="+proj=longlat +datum=WGS84 +no_defs"',
        'srs="+INIT=EPSG:4326"',
    )
    _put_xml(ctx, layer, xml)
    loaded = ctx.loader.load(layer)
    parsed = etree.fromstring(loaded.xml.encode("utf-8"))
    assert parsed.get("srs") == "epsg:3857"
    assert parsed.find("Layer").get("srs") == "epsg:4326"
    assert "+init=epsg" not in loaded.xml.lower()


# ---------------------------------------------------------------------------
# MapnikEngine：LRU、style_version 与渲染调用
# ---------------------------------------------------------------------------


class FakeColor:
    def __init__(self, *args: object) -> None:
        self.rgba = tuple(args) if len(args) == 4 else (255, 255, 255, 255)


class FakeBox2d:
    def __init__(self, minx: float, miny: float, maxx: float, maxy: float) -> None:
        self.bounds = (minx, miny, maxx, maxy)


class FakeMap:
    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.srs = "epsg:4326"
        self.buffer_size = 0
        self.background = FakeColor(255, 255, 255, 255)
        self.box: FakeBox2d | None = None

    def resize(self, width: int, height: int) -> None:
        self.width = width
        self.height = height

    def zoom_to_box(self, box: FakeBox2d) -> None:
        self.box = box


class FakeImage:
    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height

    def tostring(self, fmt: str) -> bytes:
        assert fmt == "png"
        return b"\x89PNG\r\n\x1a\n" + f"{self.width}x{self.height}".encode("ascii")


class FakeMapnik:
    def __init__(self) -> None:
        self.font_calls: list[tuple[str, bool]] = []
        self.load_calls: list[dict[str, object]] = []
        self.render_calls: list[SimpleNamespace] = []
        self.raise_on_load: Exception | None = None
        self.raise_on_render: Exception | None = None
        self.FontEngine = SimpleNamespace(register_fonts=self._register_fonts)

    def _register_fonts(self, directory: str, recurse: bool = False) -> bool:
        self.font_calls.append((directory, recurse))
        return True

    def Color(self, *args: object) -> FakeColor:
        return FakeColor(*args)

    def Box2d(self, *args: float) -> FakeBox2d:
        return FakeBox2d(*args)

    def Map(self, width: int, height: int) -> FakeMap:
        return FakeMap(width, height)

    def Image(self, width: int, height: int) -> FakeImage:
        return FakeImage(width, height)

    def load_map_from_string(
        self, map_object: FakeMap, xml: str, strict: bool, base_path: str
    ) -> None:
        self.load_calls.append({"xml": xml, "strict": strict, "base_path": base_path})
        if self.raise_on_load is not None:
            raise self.raise_on_load
        map_object.loaded_xml = xml  # type: ignore[attr-defined]

    def render(self, map_object: FakeMap, image: FakeImage) -> None:
        assert map_object.box is not None
        self.render_calls.append(
            SimpleNamespace(
                width=image.width,
                height=image.height,
                srs=map_object.srs,
                buffer_size=map_object.buffer_size,
                background=map_object.background.rgba,
                box=map_object.box.bounds,
            )
        )
        if self.raise_on_render is not None:
            raise self.raise_on_render


class FakeStyleLoader:
    def __init__(self, base_path: Path) -> None:
        self.base_path = base_path
        self.calls: list[tuple[int, int]] = []
        self.error: Exception | None = None

    def load(self, layer) -> LoadedStyle:
        self.calls.append((layer.id, layer.style_version))
        if self.error is not None:
            raise self.error
        return LoadedStyle(
            xml_key=f"style-{layer.id}-v{layer.style_version}",
            xml=f"<Map version='{layer.style_version}'/>",
            base_path=self.base_path,
            assets=(),
            style_version=layer.style_version,
        )


@pytest.fixture
def engine_ctx(settings_factory, tmp_path):
    return _make_engine_ctx(settings_factory, tmp_path)


def _make_engine_ctx(settings_factory, tmp_path, **setting_overrides) -> SimpleNamespace:
    settings = settings_factory(**setting_overrides)
    settings.font_directory.mkdir(parents=True, exist_ok=True)
    base_path = tmp_path / "style-assets"
    base_path.mkdir(exist_ok=True)
    metrics = Metrics()
    fake_mapnik = FakeMapnik()
    loader = FakeStyleLoader(base_path)
    engine = MapnikEngine(
        settings,
        loader=loader,
        metrics=metrics,
        mapnik_module=fake_mapnik,
    )
    return SimpleNamespace(
        settings=settings,
        metrics=metrics,
        mapnik=fake_mapnik,
        loader=loader,
        engine=engine,
    )


def test_engine_registers_fonts_once_and_renders_tile_with_buffer_and_metrics(engine_ctx):
    ctx, layer = engine_ctx, make_layer()
    ctx.engine.register_fonts()
    ctx.engine.register_fonts()
    assert ctx.mapnik.font_calls == [(str(ctx.settings.font_directory), True)]

    first = ctx.engine.render_tile(layer, 1, 1, 0)
    second = ctx.engine.render_tile(layer, 1, 0, 0)
    assert first == b"\x89PNG\r\n\x1a\n256x256"
    assert second == first
    assert ctx.loader.calls == [(1, 1)]
    assert len(ctx.mapnik.load_calls) == 1
    assert ctx.mapnik.load_calls[0]["base_path"] == str(ctx.loader.base_path)
    assert ctx.mapnik.load_calls[0]["xml"] == "<Map version='1'/>"
    assert len(ctx.mapnik.render_calls) == 2
    first_call, second_call = ctx.mapnik.render_calls
    assert (first_call.width, first_call.height) == (256, 256)
    assert first_call.srs == "epsg:3857"
    assert first_call.buffer_size == ctx.settings.tile_buffer_size
    assert first_call.background == (255, 255, 255, 255)
    expected_tile = xyz_to_bbox(1, 1, 0).as_tuple()
    assert first_call.box == pytest.approx(expected_tile)
    assert second_call.box == pytest.approx(xyz_to_bbox(1, 0, 0).as_tuple())
    assert ctx.metrics.registry.get_sample_value("gis_map_cache_hits_total", {}) == 1.0
    assert ctx.metrics.registry.get_sample_value("gis_map_cache_misses_total", {}) == 1.0
    assert ctx.metrics.registry.get_sample_value("gis_map_cache_entries", {}) == 1.0
    assert (
        ctx.metrics.registry.get_sample_value(
            "gis_render_duration_seconds_count", {"endpoint": "tiles"}
        )
        == 2.0
    )
    assert ctx.engine.cache_size == 1


def test_engine_at_2x_scales_canvas_and_buffer_and_rejects_bad_scale(engine_ctx):
    ctx, layer = engine_ctx, make_layer()
    ctx.settings.tile_buffer_size = 16
    png = ctx.engine.render_tile(layer, 2, 1, 0, scale=2)
    assert png == b"\x89PNG\r\n\x1a\n512x512"
    call = ctx.mapnik.render_calls[0]
    assert (call.width, call.height) == (512, 512)
    assert call.buffer_size == 32
    assert call.box == pytest.approx(xyz_to_bbox(2, 1, 0).as_tuple())
    with pytest.raises(ValueError, match="scale"):
        ctx.engine.render_tile(layer, 2, 1, 0, scale=3)
    assert len(ctx.mapnik.render_calls) == 1
    assert len(ctx.loader.calls) == 1


def test_engine_lru_keyed_by_layer_id_and_style_version_evicts_and_reloads(engine_ctx):
    ctx = engine_ctx
    ctx.settings.map_cache_size = 2
    layer_v1 = make_layer(id=1, style_version=1)
    layer_v2 = make_layer(id=1, style_version=2)
    other = make_layer(id=2, slug="other", dataset_id=20, style_key="other", style_version=1)
    third = make_layer(id=3, slug="third", dataset_id=30, style_key="third", style_version=1)
    ctx.engine.render_tile(layer_v1, 1, 0, 0)
    ctx.engine.render_tile(layer_v2, 1, 0, 0)
    assert ctx.loader.calls == [(1, 1), (1, 2)]
    ctx.engine.render_tile(other, 1, 0, 0)
    assert ctx.loader.calls == [(1, 1), (1, 2), (2, 1)]
    assert ctx.engine.cache_size == 2
    # layer_v1 已被淘汰，必须重新加载；layer_v2 与 other 仍按版本分别缓存。
    ctx.engine.render_tile(layer_v1, 1, 0, 0)
    assert ctx.loader.calls == [(1, 1), (1, 2), (2, 1), (1, 1)]
    assert ctx.engine.cache_size == 2
    # 当前 LRU 顺序为 [layer_v2, other, layer_v1]；命中 other 将其移到末尾。
    ctx.engine.render_tile(other, 1, 0, 0)
    assert len(ctx.loader.calls) == 4
    ctx.engine.render_tile(third, 1, 0, 0)
    assert ctx.loader.calls == [(1, 1), (1, 2), (2, 1), (1, 1), (3, 1)]
    assert ctx.engine.cache_size == 2
    assert ctx.metrics.registry.get_sample_value("gis_map_cache_hits_total", {}) == 1.0
    assert ctx.metrics.registry.get_sample_value("gis_map_cache_misses_total", {}) == 5.0
    assert ctx.metrics.registry.get_sample_value("gis_map_cache_entries", {}) == 2.0
    # 新 style_version 产出独立 Mapnik Map，没有错误复用旧版本。
    xml_payloads = [str(call["xml"]) for call in ctx.mapnik.load_calls]
    assert xml_payloads[:2] == ["<Map version='1'/>", "<Map version='2'/>"]


def test_engine_style_version_update_loads_new_map_without_reload_of_same_version(engine_ctx):
    ctx = engine_ctx
    layer_v1 = make_layer(style_version=1)
    layer_v2 = make_layer(style_version=2)
    ctx.engine.render_tile(layer_v1, 1, 0, 0)
    ctx.engine.render_tile(layer_v1, 1, 1, 0)
    ctx.engine.render_tile(layer_v2, 1, 0, 0)
    ctx.engine.render_tile(layer_v2, 1, 1, 0)
    assert ctx.loader.calls == [(1, 1), (1, 2)]
    assert [call["xml"] for call in ctx.mapnik.load_calls] == [
        "<Map version='1'/>",
        "<Map version='2'/>",
    ]
    assert ctx.engine.cache_size == 2
    ctx.engine.clear_cache()
    assert ctx.engine.cache_size == 0
    assert ctx.metrics.registry.get_sample_value("gis_map_cache_entries", {}) == 0.0


def test_engine_wms_render_srs_bbox_transparent_background_and_tile_restore(engine_ctx):
    ctx, layer = engine_ctx, make_layer()
    bbox = SimpleNamespace(minx=10.0, miny=20.0, maxx=30.0, maxy=40.0)
    ctx.engine.render_tile(layer, 1, 0, 0)
    wms_4326 = ctx.engine.render_wms_layer(layer, bbox, "EPSG:4326", 128, 64, transparent=True)
    assert wms_4326 == b"\x89PNG\r\n\x1a\n128x64"
    ctx.engine.render_tile(layer, 1, 1, 0)
    ctx.engine.render_wms_layer(layer, bbox, "EPSG:3857", 64, 32, transparent=False)
    calls = ctx.mapnik.render_calls
    assert len(calls) == 4
    assert calls[0].srs == "epsg:3857"
    assert calls[0].buffer_size == ctx.settings.tile_buffer_size
    assert calls[0].background == (255, 255, 255, 255)
    assert calls[1].srs == "epsg:4326"
    assert (calls[1].width, calls[1].height) == (128, 64)
    assert calls[1].buffer_size == 0
    assert calls[1].background == (0, 0, 0, 0)
    assert calls[1].box == (10.0, 20.0, 30.0, 40.0)
    # WMS 透明背景不得污染后续瓦片渲染。
    assert calls[2].srs == "epsg:3857"
    assert calls[2].background == (255, 255, 255, 255)
    assert calls[3].srs == "epsg:3857"
    assert calls[3].background == (255, 255, 255, 255)
    assert calls[3].buffer_size == 0
    assert ctx.loader.calls == [(1, 1)]
    assert (
        ctx.metrics.registry.get_sample_value(
            "gis_render_duration_seconds_count", {"endpoint": "wms"}
        )
        == 2.0
    )
    with pytest.raises(ValueError, match="尺寸"):
        ctx.engine.render_wms_layer(layer, bbox, "EPSG:4326", ctx.settings.max_map_width + 1, 16)
    with pytest.raises(ValueError, match="EPSG"):
        ctx.engine.render_wms_layer(layer, bbox, "EPSG:900913", 64, 64)


def test_engine_uses_transparent_fallback_when_map_background_is_unset(engine_ctx):
    """控制面样式省略 background-color 时 python-mapnik 的 Map.background 为 None。"""

    ctx, layer = engine_ctx, make_layer()
    original_load = ctx.mapnik.load_map_from_string

    def load_without_background(map_object, xml, strict, base_path):
        original_load(map_object, xml, strict, base_path)
        map_object.background = None

    ctx.mapnik.load_map_from_string = load_without_background
    tile = ctx.engine.render_tile(layer, 1, 0, 0)
    assert tile.startswith(b"\x89PNG\r\n\x1a\n")
    assert ctx.mapnik.render_calls[-1].background == (0, 0, 0, 0)

    bbox = SimpleNamespace(minx=10.0, miny=20.0, maxx=30.0, maxy=40.0)
    ctx.engine.render_wms_layer(layer, bbox, "EPSG:4326", 32, 32, transparent=False)
    assert ctx.mapnik.render_calls[-1].background == (0, 0, 0, 0)
    ctx.engine.render_tile(layer, 1, 1, 0)
    assert ctx.mapnik.render_calls[-1].background == (0, 0, 0, 0)


def test_engine_style_errors_map_to_app_errors_and_do_not_cache_failures(engine_ctx):
    ctx, layer = engine_ctx, make_layer()
    ctx.loader.error = StyleValidationError("bad style")
    with pytest.raises(MapRenderError) as validation_error:
        ctx.engine.render_tile(layer, 1, 0, 0)
    assert "bad style" not in validation_error.value.message
    assert ctx.engine.cache_size == 0
    assert ctx.mapnik.load_calls == []

    ctx.loader.error = StyleStorageError("s3 unreachable")
    with pytest.raises(UpstreamServiceError):
        ctx.engine.render_tile(layer, 1, 0, 0)
    assert ctx.engine.cache_size == 0
    ctx.loader.error = StyleResourceNotFoundError("style.xml missing")
    with pytest.raises(MapRenderError):
        ctx.engine.render_tile(layer, 1, 0, 0)
    assert ctx.engine.cache_size == 0


def test_engine_redacts_secrets_in_mapnik_error_logs_and_returns_generic_error(
    engine_ctx, monkeypatch
):
    ctx, layer = engine_ctx, make_layer()
    secret = ctx.settings.pg_read_password.get_secret_value()
    ctx.mapnik.raise_on_load = RuntimeError(f"bad datasource password={secret}")
    events: list[tuple[str, dict[str, object]]] = []

    class CaptureLogger:
        def error(self, event: str, **kwargs: object) -> None:
            events.append((event, kwargs))

        def warning(self, event: str, **kwargs: object) -> None:
            events.append((event, kwargs))

        def info(self, event: str, **kwargs: object) -> None:
            events.append((event, kwargs))

    monkeypatch.setattr(mapnik_engine_module, "logger", CaptureLogger())
    with pytest.raises(MapRenderError) as info:
        ctx.engine.render_tile(layer, 1, 0, 0)
    assert secret not in info.value.message
    assert any(event == "mapnik_style_load_failed" for event, _ in events)
    serialized = repr(events)
    assert secret not in serialized
    assert "***" in serialized
    assert ctx.engine.cache_size == 0

    ctx.mapnik.raise_on_load = None
    ctx.mapnik.raise_on_render = RuntimeError(f"render failure token={secret}")
    with pytest.raises(MapRenderError):
        ctx.engine.render_tile(layer, 1, 0, 0)
    assert secret not in repr(events)
    assert (
        ctx.metrics.registry.get_sample_value(
            "gis_render_duration_seconds_count", {"endpoint": "tiles"}
        )
        == 2.0
    )


def test_engine_requires_font_directory_and_reports_missing_binding(settings_factory, monkeypatch):
    import sys

    settings = settings_factory()
    engine = MapnikEngine(
        settings, loader=FakeStyleLoader(settings.style_cache_dir), mapnik_module=FakeMapnik()
    )
    with pytest.raises(MapRenderError, match="字体目录"):
        engine.register_fonts()
    missing = MapnikEngine(
        settings, loader=FakeStyleLoader(settings.style_cache_dir), mapnik_module=None
    )
    monkeypatch.setitem(sys.modules, "mapnik", None)
    with pytest.raises(MapRenderError, match="Mapnik"):
        missing.probe()
