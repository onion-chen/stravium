"""投影与 WMS 1.3.0 轴序模块的单元测试。

覆盖常量与异常层级、BBox 值对象、瓦片坐标校验、XYZ 边界框与精确拼接、分辨率、
CRS 规范化、WMS BBOX 轴序/范围/容差，以及 Web Mercator 正反算与极区策略。
所有用例均为纯函数测试，不访问网络或数据库。
"""

from __future__ import annotations

import inspect
import math
from dataclasses import FrozenInstanceError, is_dataclass

import pytest

import gis_map_server.render.projection as projection
from gis_map_server.render.projection import (
    GLOBAL_MAX_ZOOM,
    TILE_SIZE,
    WEB_MERCATOR_HALF_WORLD,
    BBox,
    InvalidBBoxError,
    ProjectionError,
    TileOutOfRangeError,
    UnsupportedCRSError,
    lonlat_to_mercator,
    mercator_to_lonlat,
    normalize_crs,
    parse_wms_bbox,
    parse_wms_bbox_for_feature_info,
    tile_resolution,
    validate_tile_coords,
    xyz_to_bbox,
)

HALF = WEB_MERCATOR_HALF_WORLD
WORLD = 2.0 * HALF
MAX_MERCATOR_LAT = 85.0511287798066
HUGE_INT = 10**5000


# ---------------------------------------------------------------------------
# 公开 API、常量与异常层级
# ---------------------------------------------------------------------------


def test_public_constants_have_contract_values():
    assert WEB_MERCATOR_HALF_WORLD == 20037508.342789244
    assert TILE_SIZE == 256
    assert GLOBAL_MAX_ZOOM == 20


def test_public_api_names_exist_and_are_exported():
    required = {
        "WEB_MERCATOR_HALF_WORLD",
        "TILE_SIZE",
        "GLOBAL_MAX_ZOOM",
        "ProjectionError",
        "TileOutOfRangeError",
        "UnsupportedCRSError",
        "InvalidBBoxError",
        "BBox",
        "validate_tile_coords",
        "xyz_to_bbox",
        "tile_resolution",
        "normalize_crs",
        "parse_wms_bbox",
        "mercator_to_lonlat",
        "lonlat_to_mercator",
    }
    assert required <= set(projection.__all__)
    for name in required:
        assert hasattr(projection, name)


def test_public_signatures_match_contract():
    sig = inspect.signature(validate_tile_coords)
    assert list(sig.parameters) == ["z", "x", "y", "min_zoom", "max_zoom"]
    assert sig.parameters["min_zoom"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig.parameters["max_zoom"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig.parameters["min_zoom"].default == 0
    assert sig.parameters["max_zoom"].default == GLOBAL_MAX_ZOOM
    assert list(inspect.signature(xyz_to_bbox).parameters) == ["z", "x", "y"]
    assert list(inspect.signature(tile_resolution).parameters) == ["z"]
    assert list(inspect.signature(normalize_crs).parameters) == ["raw"]
    assert list(inspect.signature(parse_wms_bbox).parameters) == ["raw", "crs"]
    assert list(inspect.signature(mercator_to_lonlat).parameters) == ["x", "y"]
    assert list(inspect.signature(lonlat_to_mercator).parameters) == ["lon", "lat"]
    assert tuple(BBox.__dataclass_fields__) == ("minx", "miny", "maxx", "maxy")


def test_exception_hierarchy():
    assert issubclass(ProjectionError, ValueError)
    assert issubclass(TileOutOfRangeError, ProjectionError)
    assert issubclass(UnsupportedCRSError, ProjectionError)
    assert issubclass(InvalidBBoxError, ProjectionError)
    # 所有子类都能被 ValueError / ProjectionError 捕获。
    for error_cls in (TileOutOfRangeError, UnsupportedCRSError, InvalidBBoxError):
        assert issubclass(error_cls, ValueError)
        with pytest.raises(ProjectionError):
            raise error_cls("bad")


# ---------------------------------------------------------------------------
# BBox 值对象
# ---------------------------------------------------------------------------


def test_bbox_properties_and_tuple():
    bbox = BBox(minx=-10.0, miny=-20.0, maxx=30.0, maxy=60.0)
    assert bbox.width == 40.0
    assert bbox.height == 80.0
    assert bbox.center == (10.0, 20.0)
    assert bbox.as_tuple() == (-10.0, -20.0, 30.0, 60.0)


def test_bbox_is_frozen_slots_dataclass():
    bbox = BBox(0.0, 0.0, 1.0, 2.0)
    assert is_dataclass(BBox)
    assert is_dataclass(bbox)
    assert set(BBox.__slots__) == {"minx", "miny", "maxx", "maxy"}
    assert not hasattr(bbox, "__dict__")
    with pytest.raises(FrozenInstanceError):
        bbox.minx = 5.0  # type: ignore[misc]
    assert bbox == BBox(0.0, 0.0, 1.0, 2.0)
    assert hash(bbox) == hash(BBox(0.0, 0.0, 1.0, 2.0))
    assert len({bbox, BBox(0.0, 0.0, 1.0, 2.0)}) == 1
    assert bbox != BBox(0.0, 0.0, 2.0, 2.0)


def test_bbox_accepts_integer_fields_and_keyword_construction():
    bbox = BBox(minx=0, miny=0, maxx=10, maxy=20)
    assert bbox.width == 10
    assert bbox.height == 20
    assert bbox.center == (5.0, 10.0)
    assert bbox.as_tuple() == (0, 0, 10, 20)


# ---------------------------------------------------------------------------
# xyz_to_bbox：瓦片边界框与拼接
# ---------------------------------------------------------------------------


def test_xyz_to_bbox_z0_covers_world():
    bbox = xyz_to_bbox(0, 0, 0)
    assert bbox == BBox(-HALF, -HALF, HALF, HALF)
    assert bbox.as_tuple() == (-HALF, -HALF, HALF, HALF)
    assert bbox.width == WORLD
    assert bbox.height == WORLD
    assert bbox.center == (0.0, 0.0)


@pytest.mark.parametrize(
    ("x", "y", "expected"),
    [
        (0, 0, BBox(-HALF, 0.0, 0.0, HALF)),  # 左上（西北）
        (1, 0, BBox(0.0, 0.0, HALF, HALF)),  # 右上（东北）
        (0, 1, BBox(-HALF, -HALF, 0.0, 0.0)),  # 左下（西南）
        (1, 1, BBox(0.0, -HALF, HALF, 0.0)),  # 右下（东南）
    ],
)
def test_xyz_to_bbox_z1_quadrants(x, y, expected):
    assert xyz_to_bbox(1, x, y) == expected


def test_xyz_to_bbox_z2_grid_geometry():
    span = WORLD / 4
    for x in range(4):
        for y in range(4):
            bbox = xyz_to_bbox(2, x, y)
            assert bbox.minx == pytest.approx(-HALF + x * span, abs=1e-9)
            assert bbox.maxx == pytest.approx(-HALF + (x + 1) * span, abs=1e-9)
            assert bbox.maxy == pytest.approx(HALF - y * span, abs=1e-9)
            assert bbox.miny == pytest.approx(HALF - (y + 1) * span, abs=1e-9)
            assert bbox.width == pytest.approx(span, abs=1e-6)
            assert bbox.height == pytest.approx(span, abs=1e-6)
    # 左上原点：x 向东递增、y 向南递增。
    top_left = xyz_to_bbox(2, 0, 0)
    assert top_left.minx == -HALF
    assert top_left.maxy == HALF
    top_right = xyz_to_bbox(2, 3, 0)
    assert top_right.maxx == HALF
    assert top_right.miny == pytest.approx(span, abs=1e-9)
    bottom_left = xyz_to_bbox(2, 0, 3)
    assert bottom_left.miny == -HALF
    assert bottom_left.maxx == pytest.approx(-HALF + span, abs=1e-9)
    assert top_left.miny == top_right.miny
    assert bottom_left.maxy == pytest.approx(HALF - 3 * span, abs=1e-9)


def test_xyz_to_bbox_z10_hand_calculated_tile():
    # z=10：span = 2 * HALF / 1024 = 39135.75848201024 m。
    # 手算目标瓦片 (x=300, y=400)：
    #   minx = -HALF + 300 * span = -8296780.798186172
    #   maxx = -HALF + 301 * span = -8257645.039704161
    #   maxy =  HALF - 400 * span =  4383204.9499851465
    #   miny =  HALF - 401 * span =  4344069.191503137
    bbox = xyz_to_bbox(10, 300, 400)
    assert bbox.minx == pytest.approx(-8296780.798186172, abs=1e-6)
    assert bbox.miny == pytest.approx(4344069.191503137, abs=1e-6)
    assert bbox.maxx == pytest.approx(-8257645.039704161, abs=1e-6)
    assert bbox.maxy == pytest.approx(4383204.9499851465, abs=1e-6)
    assert bbox.width == pytest.approx(39135.75848201024, abs=1e-6)
    assert bbox.height == pytest.approx(39135.75848201024, abs=1e-6)
    assert bbox.center == pytest.approx((-8277212.9189451665, 4363637.070744142), abs=1e-6)


def test_xyz_to_bbox_z10_central_tile_straddles_origin_edges():
    bbox = xyz_to_bbox(10, 512, 512)
    span = WORLD / 1024
    assert bbox.minx == 0.0
    assert bbox.maxy == 0.0
    assert bbox.maxx == pytest.approx(span, abs=1e-6)
    assert bbox.miny == pytest.approx(-span, abs=1e-6)
    assert bbox.width == pytest.approx(span, abs=1e-6)
    assert bbox.height == pytest.approx(span, abs=1e-6)


@pytest.mark.parametrize("z", [0, 1, 2, 5, 10, 20])
def test_tile_grid_spans_full_world(z):
    last = (1 << z) - 1
    top_left = xyz_to_bbox(z, 0, 0)
    top_right = xyz_to_bbox(z, last, 0)
    bottom_left = xyz_to_bbox(z, 0, last)
    bottom_right = xyz_to_bbox(z, last, last)
    assert top_left.minx == -HALF
    assert top_left.maxy == HALF
    assert top_right.maxx == HALF
    assert top_right.miny == pytest.approx(top_left.miny, abs=1e-9)
    assert bottom_left.miny == -HALF
    assert bottom_left.maxx == pytest.approx(top_left.maxx, abs=1e-9)
    assert bottom_right.maxx == HALF
    assert bottom_right.miny == -HALF


@pytest.mark.parametrize("z", [0, 1, 2, 3, 5, 6])
def test_xyz_to_bbox_full_grid_is_contiguous(z):
    last = (1 << z) - 1
    for x in range(last + 1):
        for y in range(last + 1):
            bbox = xyz_to_bbox(z, x, y)
            assert -HALF <= bbox.minx < bbox.maxx <= HALF
            assert -HALF <= bbox.miny < bbox.maxy <= HALF
            if x < last:
                east = xyz_to_bbox(z, x + 1, y)
                assert bbox.maxx == east.minx
                assert bbox.miny == east.miny
                assert bbox.maxy == east.maxy
            if y < last:
                south = xyz_to_bbox(z, x, y + 1)
                assert bbox.miny == south.maxy
                assert bbox.minx == south.minx
                assert bbox.maxx == south.maxx


@pytest.mark.parametrize("z", [10, 20])
def test_xyz_to_bbox_high_zoom_samples_stitch_exactly(z):
    last = (1 << z) - 1
    samples = sorted({0, 1, 7, last // 3, last // 2, last - 1, last})
    for x in samples:
        for y in samples:
            bbox = xyz_to_bbox(z, x, y)
            assert -HALF <= bbox.minx < bbox.maxx <= HALF
            assert -HALF <= bbox.miny < bbox.maxy <= HALF
            if x < last:
                east = xyz_to_bbox(z, x + 1, y)
                assert bbox.maxx == east.minx
                assert bbox.miny == east.miny
                assert bbox.maxy == east.maxy
            if y < last:
                south = xyz_to_bbox(z, x, y + 1)
                assert bbox.miny == south.maxy
                assert bbox.minx == south.minx
                assert bbox.maxx == south.maxx


@pytest.mark.parametrize(
    ("z", "x", "y"),
    [
        (-1, 0, 0),
        (GLOBAL_MAX_ZOOM + 1, 0, 0),
        (21, 0, 0),
        (2, 4, 0),
        (2, 0, 4),
        (2, -1, 0),
        (2, 0, -1),
        (0, 1, 0),
        (0, 0, 1),
        (1.0, 0, 0),
        (1, 0.0, 0),
        (1, 0, 0.0),
        (True, 0, 0),
        (1, True, 0),
        (1, 0, False),
    ],
)
def test_xyz_to_bbox_rejects_invalid_coords(z, x, y):
    with pytest.raises(TileOutOfRangeError):
        xyz_to_bbox(z, x, y)


# ---------------------------------------------------------------------------
# tile_resolution
# ---------------------------------------------------------------------------


def test_tile_resolution_known_values():
    assert tile_resolution(0) == pytest.approx(156543.03392804097, rel=1e-12)
    assert tile_resolution(1) == pytest.approx(78271.51696402048, rel=1e-12)
    assert tile_resolution(10) == pytest.approx(152.8740565703525, rel=1e-12)
    assert tile_resolution(20) == pytest.approx(0.14929107086948487, rel=1e-12)


@pytest.mark.parametrize("z", list(range(GLOBAL_MAX_ZOOM + 1)))
def test_tile_resolution_formula_and_halving(z):
    expected = WORLD / (TILE_SIZE * (1 << z))
    assert tile_resolution(z) == pytest.approx(expected, rel=1e-15)
    if z > 0:
        assert tile_resolution(z) == pytest.approx(tile_resolution(z - 1) / 2.0, rel=1e-15)


@pytest.mark.parametrize("z", [0, 1, 2, 10, 20])
def test_tile_resolution_matches_bbox_span(z):
    bbox = xyz_to_bbox(z, 0, 0)
    expected_span = tile_resolution(z) * TILE_SIZE
    assert bbox.width == pytest.approx(expected_span, abs=1e-6)
    assert bbox.height == pytest.approx(expected_span, abs=1e-6)


@pytest.mark.parametrize(
    "z",
    [-1, -5, 21, 22, 100, 1.0, 2.5, "10", None, True, False],
)
def test_tile_resolution_rejects_invalid_zoom(z):
    with pytest.raises(TileOutOfRangeError):
        tile_resolution(z)


def test_tile_resolution_rejects_huge_integer_zoom_without_string_conversion():
    with pytest.raises(TileOutOfRangeError):
        tile_resolution(HUGE_INT)


# ---------------------------------------------------------------------------
# validate_tile_coords
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("z", "x", "y"),
    [
        (0, 0, 0),
        (1, 0, 0),
        (1, 1, 1),
        (2, 3, 3),
        (10, 1023, 0),
        (20, 0, 0),
        (20, (1 << 20) - 1, (1 << 20) - 1),
    ],
)
def test_validate_tile_coords_accepts_valid(z, x, y):
    assert validate_tile_coords(z, x, y) is None


@pytest.mark.parametrize("z", [5, 8, 12])
def test_validate_tile_coords_respects_layer_zoom_range(z):
    last = (1 << z) - 1
    assert validate_tile_coords(z, 0, 0, min_zoom=5, max_zoom=12) is None
    assert validate_tile_coords(z, last, last, min_zoom=5, max_zoom=12) is None


def test_validate_tile_coords_layer_zoom_single_level():
    assert validate_tile_coords(7, 0, 0, min_zoom=7, max_zoom=7) is None
    with pytest.raises(TileOutOfRangeError):
        validate_tile_coords(6, 0, 0, min_zoom=7, max_zoom=7)
    with pytest.raises(TileOutOfRangeError):
        validate_tile_coords(8, 0, 0, min_zoom=7, max_zoom=7)


@pytest.mark.parametrize("z", [0, 4, 13, 20])
def test_validate_tile_coords_rejects_outside_layer_zoom(z):
    with pytest.raises(TileOutOfRangeError):
        validate_tile_coords(z, 0, 0, min_zoom=5, max_zoom=12)


@pytest.mark.parametrize("z", [-1, -100, 21, 22, 100, 10**30])
def test_validate_tile_coords_rejects_out_of_range_zoom(z):
    with pytest.raises(TileOutOfRangeError):
        validate_tile_coords(z, 0, 0)


@pytest.mark.parametrize(
    ("z", "x", "y"),
    [
        (0, 1, 0),
        (0, 0, 1),
        (0, -1, 0),
        (0, 0, -1),
        (1, 2, 0),
        (1, 0, 2),
        (1, -1, 0),
        (1, 0, -1),
        (2, 4, 0),
        (2, 0, 4),
        (10, 1024, 0),
        (10, 0, 1024),
        (20, 1 << 20, 0),
        (20, 0, 1 << 20),
        (20, -1, 0),
        (20, 0, -1),
        (20, 10**30, 0),
        (20, 0, 10**30),
    ],
)
def test_validate_tile_coords_rejects_out_of_range_xy(z, x, y):
    with pytest.raises(TileOutOfRangeError):
        validate_tile_coords(z, x, y)


@pytest.mark.parametrize("z", [1.0, "1", None, True, False, 1 + 0j])
def test_validate_tile_coords_rejects_non_integer_zoom(z):
    with pytest.raises(TileOutOfRangeError):
        validate_tile_coords(z, 0, 0)


@pytest.mark.parametrize(
    ("x", "y"),
    [
        (1.0, 0),
        (0, 1.0),
        (0.5, 0),
        (0, 0.5),
        ("0", 0),
        (0, "0"),
        (None, 0),
        (0, None),
        (True, 0),
        (0, False),
        (1 + 0j, 0),
    ],
)
def test_validate_tile_coords_rejects_non_integer_xy(x, y):
    with pytest.raises(TileOutOfRangeError):
        validate_tile_coords(4, x, y)


@pytest.mark.parametrize(
    ("min_zoom", "max_zoom"),
    [
        (-1, 20),
        (0, 21),
        (-1, 21),
        (5, 4),
        (10, 9),
        (1.0, 20),
        (0, 20.0),
        (True, 20),
        (0, False),
        ("0", 20),
        (0, "20"),
        (None, 20),
        (0, None),
        (-(10**30), 20),
        (0, 10**30),
    ],
)
def test_validate_tile_coords_rejects_invalid_layer_zoom_bounds(min_zoom, max_zoom):
    with pytest.raises(TileOutOfRangeError):
        validate_tile_coords(0, 0, 0, min_zoom=min_zoom, max_zoom=max_zoom)


def test_validate_tile_coords_extreme_integers_do_not_explode():
    # 极端大整数必须在移位/十进制格式化之前被拒绝，不能触发内存或字符串长度问题。
    with pytest.raises(TileOutOfRangeError):
        tile_resolution(HUGE_INT)
    for args in ((HUGE_INT, 0, 0), (20, HUGE_INT, 0), (20, 0, HUGE_INT)):
        with pytest.raises(TileOutOfRangeError):
            validate_tile_coords(*args)
    with pytest.raises(TileOutOfRangeError):
        validate_tile_coords(0, 0, 0, min_zoom=-HUGE_INT)
    with pytest.raises(TileOutOfRangeError):
        validate_tile_coords(0, 0, 0, max_zoom=HUGE_INT)


def test_validate_tile_coords_error_messages_are_informative():
    with pytest.raises(TileOutOfRangeError, match=r"z=21"):
        validate_tile_coords(21, 0, 0)
    with pytest.raises(TileOutOfRangeError, match=r"x=4"):
        validate_tile_coords(2, 4, 0)
    with pytest.raises(TileOutOfRangeError, match=r"y=-1"):
        validate_tile_coords(2, 0, -1)
    with pytest.raises(TileOutOfRangeError, match=r"\[0, 3\]"):
        validate_tile_coords(2, 4, 0)
    with pytest.raises(TileOutOfRangeError, match=r"\[5, 12\]"):
        validate_tile_coords(4, 0, 0, min_zoom=5, max_zoom=12)
    with pytest.raises(TileOutOfRangeError, match=r"min_zoom"):
        validate_tile_coords(0, 0, 0, min_zoom=5, max_zoom=4)
    with pytest.raises(TileOutOfRangeError, match=r"整数"):
        validate_tile_coords(1.5, 0, 0)
    with pytest.raises(TileOutOfRangeError, match=r"整数"):
        validate_tile_coords(4, True, 0)
    with pytest.raises(TileOutOfRangeError, match=r"大整数"):
        validate_tile_coords(HUGE_INT, 0, 0)


# ---------------------------------------------------------------------------
# normalize_crs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("EPSG:3857", "EPSG:3857"),
        ("epsg:3857", "EPSG:3857"),
        ("  ePsG:3857\t", "EPSG:3857"),
        ("EPSG:4326", "EPSG:4326"),
        ("\nepsg:4326 ", "EPSG:4326"),
        (" epsg:4326\r\n", "EPSG:4326"),
    ],
)
def test_normalize_crs_accepts_supported(raw, expected):
    assert normalize_crs(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "EPSG:900913",
        "epsg:900913",
        "CRS:84",
        "OGC:CRS84",
        "",
        "   ",
        "EPSG:3857:extra",
        "EPSG:4326:extra",
        "EPSG 4326",
        "EPSG: 4326",
        "EPSG:3858",
        "EPSG:4327",
        "3857",
        "4326",
        "urn:ogc:def:crs:EPSG::3857",
        "urn:ogc:def:crs:EPSG::4326",
        "EPSG:3857,EPSG:4326",
    ],
)
def test_normalize_crs_rejects_unsupported_strings(raw):
    with pytest.raises(UnsupportedCRSError):
        normalize_crs(raw)


@pytest.mark.parametrize(
    "raw", [None, 3857, 4326, 4326.0, b"EPSG:4326", ["EPSG:4326"], {"crs": 3857}, True]
)
def test_normalize_crs_rejects_non_strings(raw):
    with pytest.raises(UnsupportedCRSError):
        normalize_crs(raw)


def test_normalize_crs_error_is_value_error():
    with pytest.raises(ValueError):
        normalize_crs("EPSG:900913")


# ---------------------------------------------------------------------------
# parse_wms_bbox：WMS 1.3.0 轴序
# ---------------------------------------------------------------------------


def test_parse_wms_bbox_for_feature_info_allows_cross_world_but_keeps_format_and_3857_strict():
    bbox = parse_wms_bbox_for_feature_info(
        "-85.051129,-383.516134,85.051129,383.516134", "EPSG:4326"
    )
    assert bbox.as_tuple() == (
        -383.516134,
        -85.051129,
        383.516134,
        85.051129,
    )
    # 越极点纬度交由路由层在算出目标点后返回空结果，不为解析错误。
    assert parse_wms_bbox_for_feature_info("100,-180,110,180", "EPSG:4326").as_tuple() == (
        -180.0,
        100.0,
        180.0,
        110.0,
    )
    # 严格 GetMap 解析保持原样：同样的跨世界 BBOX 仍被拒绝。
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox("-85.051129,-383.516134,85.051129,383.516134", "EPSG:4326")
    # 退化/反转结构与数值格式仍非法。
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox_for_feature_info("10,10,0,20", "EPSG:4326")
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox_for_feature_info("10,20,30", "EPSG:4326")
    # EPSG:3857 仍沿用严格范围校验（x=-30000000 超出半世界）。
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox_for_feature_info("-30000000,-1000,1000,1000", "EPSG:3857")


def test_parse_wms_bbox_epsg4326_lat_lon_axis_order():
    # 输入顺序 (miny, minx, maxy, maxx) = (10, 100, 20, 120)。
    bbox = parse_wms_bbox("10,100,20,120", "EPSG:4326")
    assert bbox == BBox(minx=100.0, miny=10.0, maxx=120.0, maxy=20.0)
    assert bbox.as_tuple() == (100.0, 10.0, 120.0, 20.0)
    assert bbox.width == 20.0
    assert bbox.height == 10.0


def test_parse_wms_bbox_epsg4326_global_and_whitespace():
    bbox = parse_wms_bbox(" -85 , -180 , 85 , 180 ", " epsg:4326 ")
    assert bbox == BBox(minx=-180.0, miny=-85.0, maxx=180.0, maxy=85.0)
    assert bbox.as_tuple() == (-180.0, -85.0, 180.0, 85.0)


def test_parse_wms_bbox_epsg4326_southern_western_hemisphere():
    # 纬度在前：minlat=-45, minlon=-120, maxlat=-10, maxlon=-60。
    bbox = parse_wms_bbox("-45,-120,-10,-60", "EPSG:4326")
    assert bbox == BBox(minx=-120.0, miny=-45.0, maxx=-60.0, maxy=-10.0)
    assert bbox.center == (-90.0, -27.5)


def test_parse_wms_bbox_epsg4326_full_extent():
    bbox = parse_wms_bbox("-90,-180,90,180", "EPSG:4326")
    assert bbox == BBox(minx=-180.0, miny=-90.0, maxx=180.0, maxy=90.0)
    assert bbox.width == 360.0
    assert bbox.height == 180.0
    assert bbox.center == (0.0, 0.0)


def test_parse_wms_bbox_epsg3857_xy_axis_order():
    bbox = parse_wms_bbox("100000,200000,300000,400000", "EPSG:3857")
    assert bbox == BBox(minx=100000.0, miny=200000.0, maxx=300000.0, maxy=400000.0)
    assert bbox.as_tuple() == (100000.0, 200000.0, 300000.0, 400000.0)
    assert bbox.width == 200000.0
    assert bbox.height == 200000.0


def test_parse_wms_bbox_epsg3857_full_extent_boundaries():
    raw = f"{-HALF},{-HALF},{HALF},{HALF}"
    bbox = parse_wms_bbox(raw, "EPSG:3857")
    assert bbox == BBox(minx=-HALF, miny=-HALF, maxx=HALF, maxy=HALF)
    assert bbox.width == WORLD
    assert bbox.height == WORLD


def test_parse_wms_bbox_axis_order_depends_on_crs():
    raw = "10,100,20,120"
    assert parse_wms_bbox(raw, "EPSG:4326") == BBox(100.0, 10.0, 120.0, 20.0)
    assert parse_wms_bbox(raw, "EPSG:3857") == BBox(10.0, 100.0, 20.0, 120.0)


def test_parse_wms_bbox_accepts_crs_case_and_whitespace():
    assert parse_wms_bbox("100,200,300,400", " epsg:3857 ") == BBox(100.0, 200.0, 300.0, 400.0)
    assert parse_wms_bbox("10,100,20,120", " EPSG:4326\n") == BBox(100.0, 10.0, 120.0, 20.0)


def test_parse_wms_bbox_accepts_scientific_notation_and_signs():
    # (minlat, minlon, maxlat, maxlon) = (15, -20, 30, 40)。
    bbox = parse_wms_bbox("+1.5e1, -2E1, +3.0e1, 4e1", "EPSG:4326")
    assert bbox == BBox(minx=-20.0, miny=15.0, maxx=40.0, maxy=30.0)
    assert parse_wms_bbox("1e3,2e3,3e3,4e3", "EPSG:3857") == BBox(1000.0, 2000.0, 3000.0, 4000.0)


def test_parse_wms_bbox_returns_float_fields():
    bbox = parse_wms_bbox("0,0,10,20", "EPSG:3857")
    assert isinstance(bbox, BBox)
    assert all(isinstance(value, float) for value in bbox.as_tuple())


@pytest.mark.parametrize(
    "raw",
    [
        "",
        " ",
        ",",
        "1",
        "1,2",
        "1,2,3",
        "1,2,3,4,5",
        "1,2,3,4,",
        ",1,2,3,4",
        "1,2,3,",
        ",1,2,3",
        "1;2;3;4",
        "1 2 3 4",
        "1,,3,4",
        "1, 2, , 4",
    ],
)
def test_parse_wms_bbox_rejects_malformed_field_counts_or_empty_fields(raw):
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox(raw, "EPSG:3857")


@pytest.mark.parametrize(
    "raw",
    [
        "a,b,c,d",
        "nan,0,1,2",
        "0,nan,1,2",
        "0,0,NaN,2",
        "0,0,1,Inf",
        "0,0,1,-Infinity",
        "0,0,1,inf",
        "0,0,1,+inf",
        "0,0,1,1e999",
        "0,0,1,-1e999",
        "0,0,1,1_0",
        "0,0,1,0x10",
        "0,0,1,1e",
        "0,0,1,--1",
        "0,0,1,1.2.3",
        "0,0,1,null",
        "0,0,1,None",
        "0,0,1,12abc",
        "0,0,1, 1 2",
    ],
)
def test_parse_wms_bbox_rejects_non_numeric_or_non_finite(raw):
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox(raw, "EPSG:3857")


@pytest.mark.parametrize(
    "raw",
    [None, 123, 1.5, b"0,0,1,2", ["0", "0", "1", "2"], ("0", "0", "1", "2"), {"minx": 0}],
)
def test_parse_wms_bbox_rejects_non_string_raw(raw):
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox(raw, "EPSG:3857")


@pytest.mark.parametrize(
    "raw",
    [
        "10,100,10,120",  # 纬度相等（退化）
        "-10,100,10,100",  # 经度相等（退化）
        "20,100,10,120",  # minlat > maxlat（纬度反转）
        "-10,120,10,100",  # minlon > maxlon（经度反转）
        "10,100,20,100",  # 经度退化
        "20,100,20,120",  # 纬度退化
        "90,100,-90,120",  # 纬度整体反转
        "-10,180,10,-180",  # 经度整体反转
        "10,100,20,100.0",  # 经度退化（整型/浮点混写）
    ],
)
def test_parse_wms_bbox_epsg4326_rejects_degenerate_or_reversed(raw):
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox(raw, "EPSG:4326")


@pytest.mark.parametrize(
    "raw",
    [
        "0,100,0,200",  # x 退化
        "100,0,200,0",  # y 退化
        "300,0,100,10",  # minx > maxx
        "0,300,10,100",  # miny > maxy
        "0,0,0,0",
        "1,1,1,1",
        "0,0,10,0",
        "0,0,0,10",
    ],
)
def test_parse_wms_bbox_epsg3857_rejects_degenerate_or_reversed(raw):
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox(raw, "EPSG:3857")


@pytest.mark.parametrize(
    "raw",
    [
        "-90,-180.1,90,180",
        "-90,-180,90,180.1",
        "-90,-181,90,180",
        "-90,-180,90,181",
        "-91,-180,90,180",
        "-90,-180,91,180",
        "-90,-180,90.001,180",
        "-90,-180,90,180.001",
        "-90,-200,90,200",
        "-100,-180,100,180",
        "90.000002,-180,90.000003,180",
        "90.000002,180.000002,90.000003,180.000003",
    ],
)
def test_parse_wms_bbox_epsg4326_rejects_out_of_range(raw):
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox(raw, "EPSG:4326")


@pytest.mark.parametrize(
    "raw",
    [
        f"{-HALF - 1},{-HALF},{HALF},{HALF}",
        f"{-HALF},{-HALF - 1},{HALF},{HALF}",
        f"{-HALF},{-HALF},{HALF + 1},{HALF}",
        f"{-HALF},{-HALF},{HALF},{HALF + 1}",
        f"{-HALF},{-HALF},{HALF + 0.01},{HALF}",
        f"{-HALF},{-HALF},{HALF},{HALF + 0.01}",
        f"{-HALF - 1000},{-HALF},{HALF},{HALF}",
        "-1e9,0,1,2",
        "0,-1e9,1,2",
        "0,0,1e9,2",
        "0,0,1,1e9",
    ],
)
def test_parse_wms_bbox_epsg3857_rejects_out_of_range(raw):
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox(raw, "EPSG:3857")


def test_parse_wms_bbox_epsg4326_accepts_and_clamps_within_tolerance():
    # (minlat, minlon, maxlat, maxlon)，四端各超出边界 5e-7，夹回后应正好等于全球范围。
    bbox = parse_wms_bbox("-90.0000005,-180.0000005,90.0000005,180.0000005", "EPSG:4326")
    assert bbox == BBox(minx=-180.0, miny=-90.0, maxx=180.0, maxy=90.0)


def test_parse_wms_bbox_epsg3857_accepts_and_clamps_within_tolerance():
    raw = f"{-HALF - 5e-7},{-HALF - 5e-7},{HALF + 5e-7},{HALF + 5e-7}"
    bbox = parse_wms_bbox(raw, "EPSG:3857")
    assert bbox == BBox(minx=-HALF, miny=-HALF, maxx=HALF, maxy=HALF)


@pytest.mark.parametrize(
    ("raw", "crs"),
    [
        ("-90,-180.000002,90,180", "EPSG:4326"),
        ("-90,-180,90,180.000002", "EPSG:4326"),
        ("-90.000002,-180,90,180", "EPSG:4326"),
        ("-90,-180,90.000002,180", "EPSG:4326"),
        (f"{-HALF - 2e-6},{-HALF},{HALF},{HALF}", "EPSG:3857"),
        (f"{-HALF},{-HALF},{HALF + 2e-6},{HALF}", "EPSG:3857"),
        (f"{-HALF},{-HALF},{HALF},{HALF + 2e-6}", "EPSG:3857"),
    ],
)
def test_parse_wms_bbox_rejects_values_just_beyond_tolerance(raw, crs):
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox(raw, crs)


def test_parse_wms_bbox_rejects_degenerate_after_clamping():
    # 两端都只超出 1e-6 容差一点，夹回后相等，必须按退化 BBOX 拒绝。
    with pytest.raises(InvalidBBoxError):
        parse_wms_bbox("90.0000005,180.0000005,90.0000008,180.0000008", "EPSG:4326")


@pytest.mark.parametrize(
    "crs",
    [
        "EPSG:900913",
        "epsg:900913",
        "CRS:84",
        "OGC:CRS84",
        "",
        "   ",
        "EPSG:3858",
        "EPSG:4326:extra",
        "EPSG 4326",
        "3857",
        "urn:ogc:def:crs:EPSG::4326",
    ],
)
def test_parse_wms_bbox_rejects_unsupported_crs(crs):
    with pytest.raises(UnsupportedCRSError):
        parse_wms_bbox("-90,-180,90,180", crs)


@pytest.mark.parametrize("crs", [None, 4326, b"EPSG:4326"])
def test_parse_wms_bbox_rejects_non_string_crs(crs):
    with pytest.raises(UnsupportedCRSError):
        parse_wms_bbox("0,0,1,1", crs)


def test_parse_wms_bbox_unsupported_crs_takes_priority_over_bad_bbox():
    with pytest.raises(UnsupportedCRSError):
        parse_wms_bbox("not-a-bbox", "EPSG:900913")
    with pytest.raises(UnsupportedCRSError):
        parse_wms_bbox(None, "CRS:84")


def test_parse_wms_bbox_errors_are_invalid_bbox_error_and_value_error():
    with pytest.raises(InvalidBBoxError) as exc_info:
        parse_wms_bbox("3,0,1,10", "EPSG:3857")
    assert isinstance(exc_info.value, ProjectionError)
    assert isinstance(exc_info.value, ValueError)
    with pytest.raises(ValueError):
        parse_wms_bbox("1,2,3", "EPSG:3857")


# ---------------------------------------------------------------------------
# Web Mercator 正反算
# ---------------------------------------------------------------------------


def test_lonlat_to_mercator_known_anchors():
    assert lonlat_to_mercator(0.0, 0.0) == (0.0, 0.0)
    assert lonlat_to_mercator(90.0, 0.0) == pytest.approx((10018754.171394622, 0.0), abs=1e-9)
    assert lonlat_to_mercator(180.0, 0.0) == pytest.approx((HALF, 0.0), abs=1e-9)
    assert lonlat_to_mercator(-180.0, 0.0) == pytest.approx((-HALF, 0.0), abs=1e-9)
    assert lonlat_to_mercator(120.0, 30.0) == pytest.approx(
        (13358338.895192828, 3503549.843504374), abs=1e-6
    )
    assert lonlat_to_mercator(0.0, 45.0) == pytest.approx((0.0, 5621521.486192066), abs=1e-6)
    # 常见 GFI 城市坐标（北京）与标准公式结果一致。
    assert lonlat_to_mercator(116.391, 39.907) == pytest.approx(
        (12956586.852919903, 4852436.961991247), abs=1e-6
    )


def test_mercator_to_lonlat_known_anchors():
    assert mercator_to_lonlat(0.0, 0.0) == (0.0, 0.0)
    assert mercator_to_lonlat(10018754.171394622, 0.0) == pytest.approx((90.0, 0.0), abs=1e-9)
    assert mercator_to_lonlat(13358338.895192828, 3503549.843504374) == pytest.approx(
        (120.0, 30.0), abs=1e-9
    )
    assert mercator_to_lonlat(0.0, 5621521.486192066) == pytest.approx((0.0, 45.0), abs=1e-9)
    assert mercator_to_lonlat(-HALF, 0.0) == pytest.approx((-180.0, 0.0), abs=1e-9)
    assert mercator_to_lonlat(0.0, -HALF) == pytest.approx((0.0, -MAX_MERCATOR_LAT), abs=1e-9)


def test_mercator_to_lonlat_world_corners():
    lon, lat = mercator_to_lonlat(HALF, HALF)
    assert lon == 180.0
    assert lat == pytest.approx(MAX_MERCATOR_LAT, abs=1e-9)
    lon, lat = mercator_to_lonlat(-HALF, -HALF)
    assert lon == -180.0
    assert lat == pytest.approx(-MAX_MERCATOR_LAT, abs=1e-9)
    # 反向组合：经度 180、纬度 -85.05... 与 -180、+85.05...。
    lon, lat = mercator_to_lonlat(HALF, -HALF)
    assert lon == 180.0
    assert lat == pytest.approx(-MAX_MERCATOR_LAT, abs=1e-9)
    lon, lat = mercator_to_lonlat(-HALF, HALF)
    assert lon == -180.0
    assert lat == pytest.approx(MAX_MERCATOR_LAT, abs=1e-9)


@pytest.mark.parametrize(
    ("lon", "lat"),
    [
        (-180.0, 0.0),
        (-179.999, -85.0),
        (-123.456789, 45.123456),
        (-90.0, -66.5),
        (-73.9857, 40.7484),
        (-1e-7, 1e-7),
        (0.0, 0.0),
        (1e-7, -1e-7),
        (2.3522, 48.8566),
        (45.5, 30.25),
        (90.0, 85.0),
        (116.391, 39.907),
        (120.25, -30.75),
        (121.4737, 31.2304),
        (179.999, MAX_MERCATOR_LAT),
        (180.0, -MAX_MERCATOR_LAT),
        (180.0, MAX_MERCATOR_LAT),
        (-180.0, -MAX_MERCATOR_LAT),
        (-180.0, 90.0),
        (180.0, -90.0),
        (45.0, 90.0),
        (-45.0, -90.0),
    ],
)
def test_lonlat_mercator_round_trip(lon, lat):
    x, y = lonlat_to_mercator(lon, lat)
    assert -HALF <= x <= HALF
    assert -HALF <= y <= HALF
    expected_lat = max(-MAX_MERCATOR_LAT, min(MAX_MERCATOR_LAT, lat))
    back_lon, back_lat = mercator_to_lonlat(x, y)
    assert back_lon == pytest.approx(lon, abs=1e-9)
    assert back_lat == pytest.approx(expected_lat, abs=1e-9)


def test_lonlat_mercator_round_trip_on_dense_grid():
    lats = [
        -MAX_MERCATOR_LAT,
        -80.0,
        -60.5,
        -30.25,
        -1e-6,
        0.0,
        1e-6,
        30.25,
        60.5,
        80.0,
        MAX_MERCATOR_LAT,
    ]
    lons = [-180.0, -150.5, -90.0, -45.25, -1e-6, 0.0, 1e-6, 45.25, 90.0, 150.5, 180.0]
    for lon in lons:
        for lat in lats:
            x, y = lonlat_to_mercator(lon, lat)
            back_lon, back_lat = mercator_to_lonlat(x, y)
            assert back_lon == pytest.approx(lon, abs=1e-9)
            assert back_lat == pytest.approx(lat, abs=1e-9)


@pytest.mark.parametrize(
    ("x", "y"),
    [
        (0.0, 0.0),
        (1e-7, 1e-7),
        (-1e-7, -1e-7),
        (HALF, HALF),
        (-HALF, -HALF),
        (HALF, -HALF),
        (-HALF, HALF),
        (10018754.171394622, 0.0),
        (0.0, 5621521.486192066),
        (13358338.895192828, 3503549.843504374),
        (1234567.89, -7654321.01),
        (-19999999.0, 9999999.5),
        (12956413.520061743, 4842290.271365086),
    ],
)
def test_mercator_lonlat_round_trip(x, y):
    lon, lat = mercator_to_lonlat(x, y)
    assert -180.0 <= lon <= 180.0
    assert -90.0 <= lat <= 90.0
    back_x, back_y = lonlat_to_mercator(lon, lat)
    assert back_x == pytest.approx(x, abs=1e-6)
    assert back_y == pytest.approx(y, abs=1e-6)


@pytest.mark.parametrize("lon", [-180.0, -123.456, -45.5, -1.0, 1.0, 45.5, 123.456, 179.999])
@pytest.mark.parametrize("lat", [-85.0, -45.0, -0.5, 0.5, 30.0, 84.0])
def test_lonlat_to_mercator_is_odd_in_both_axes(lon, lat):
    x_pos, y_pos = lonlat_to_mercator(lon, lat)
    x_neg, y_neg = lonlat_to_mercator(-lon, -lat)
    assert x_neg == pytest.approx(-x_pos, abs=1e-9)
    assert y_neg == pytest.approx(-y_pos, abs=1e-6)


def test_lonlat_to_mercator_clamps_polar_latitudes():
    assert lonlat_to_mercator(0.0, 90.0) == (0.0, HALF)
    assert lonlat_to_mercator(0.0, -90.0) == (0.0, -HALF)
    assert lonlat_to_mercator(45.0, 90.0) == lonlat_to_mercator(45.0, MAX_MERCATOR_LAT)
    assert lonlat_to_mercator(45.0, 89.5) == lonlat_to_mercator(45.0, MAX_MERCATOR_LAT)
    assert lonlat_to_mercator(-45.0, -90.0) == lonlat_to_mercator(-45.0, -MAX_MERCATOR_LAT)
    assert lonlat_to_mercator(-45.0, -89.5) == lonlat_to_mercator(-45.0, -MAX_MERCATOR_LAT)
    assert lonlat_to_mercator(0.0, 85.05112878)[1] == pytest.approx(HALF, abs=1e-6)


def test_lonlat_to_mercator_extreme_latitudes_stay_finite_and_bounded():
    for lat in (85.05112878, 86.0, 88.0, 89.5, 89.999999, 90.0, -85.05112878, -89.5, -90.0):
        x, y = lonlat_to_mercator(120.0, lat)
        assert math.isfinite(x)
        assert math.isfinite(y)
        assert -HALF <= x <= HALF
        assert -HALF <= y <= HALF
        assert x == pytest.approx(13358338.895192828, abs=1e-6)


@pytest.mark.parametrize("lon", [-180.0, 180.0, -0.0, 0.0])
@pytest.mark.parametrize("lat", [-90.0, 90.0, 0.0, MAX_MERCATOR_LAT, -MAX_MERCATOR_LAT])
def test_lonlat_to_mercator_accepts_domain_endpoints(lon, lat):
    x, y = lonlat_to_mercator(lon, lat)
    assert -HALF <= x <= HALF
    assert -HALF <= y <= HALF


@pytest.mark.parametrize(
    ("lon", "lat"),
    [
        (180.000001, 0.0),
        (-180.000001, 0.0),
        (180.5, 0.0),
        (-180.5, 0.0),
        (181.0, 0.0),
        (-181.0, 0.0),
        (200.0, 0.0),
        (0.0, 90.000001),
        (0.0, -90.000001),
        (0.0, 91.0),
        (0.0, -91.0),
        (0.0, 100.0),
        (0.0, -100.0),
        (float("nan"), 0.0),
        (0.0, float("nan")),
        (float("inf"), 0.0),
        (0.0, float("inf")),
        (float("-inf"), 0.0),
        (0.0, float("-inf")),
        (float("inf"), float("inf")),
    ],
)
def test_lonlat_to_mercator_rejects_out_of_range_or_non_finite(lon, lat):
    with pytest.raises(ProjectionError):
        lonlat_to_mercator(lon, lat)


@pytest.mark.parametrize(
    ("lon", "lat"),
    [
        ("0", 0.0),
        (0.0, "0"),
        (None, 0.0),
        (0.0, None),
        (True, 0.0),
        (0.0, True),
        (False, 0.0),
        (0.0, False),
        ([0.0], 0.0),
        (0.0, {"lat": 0.0}),
    ],
)
def test_lonlat_to_mercator_rejects_non_numeric_inputs(lon, lat):
    with pytest.raises(ProjectionError):
        lonlat_to_mercator(lon, lat)


@pytest.mark.parametrize(
    ("lon", "lat"), [(HUGE_INT, 0.0), (0.0, HUGE_INT)], ids=["huge-lon", "huge-lat"]
)
def test_lonlat_to_mercator_rejects_huge_integers(lon, lat):
    with pytest.raises(ProjectionError):
        lonlat_to_mercator(lon, lat)


@pytest.mark.parametrize(
    ("x", "y"),
    [
        (math.nextafter(HALF, math.inf), 0.0),
        (HALF + 1.0, 0.0),
        (math.nextafter(-HALF, -math.inf), 0.0),
        (-HALF - 1.0, 0.0),
        (HALF * 2, 0.0),
        (1e12, 0.0),
        (0.0, math.nextafter(HALF, math.inf)),
        (0.0, HALF + 1.0),
        (0.0, math.nextafter(-HALF, -math.inf)),
        (0.0, -HALF - 1.0),
        (0.0, HALF * 2),
        (0.0, -1e12),
        (HALF + 0.001, 0.0),
        (0.0, HALF + 0.001),
        (float("nan"), 0.0),
        (0.0, float("nan")),
        (float("inf"), 0.0),
        (0.0, float("inf")),
        (float("-inf"), 0.0),
        (0.0, float("-inf")),
    ],
)
def test_mercator_to_lonlat_rejects_out_of_range_or_non_finite(x, y):
    with pytest.raises(ProjectionError):
        mercator_to_lonlat(x, y)


@pytest.mark.parametrize(
    ("x", "y"),
    [
        ("0", 0.0),
        (0.0, "0"),
        (None, 0.0),
        (0.0, None),
        (True, 0.0),
        (0.0, True),
        (False, 0.0),
        (0.0, False),
        ([0.0], 0.0),
        (0.0, {"y": 0.0}),
    ],
)
def test_mercator_to_lonlat_rejects_non_numeric_inputs(x, y):
    with pytest.raises(ProjectionError):
        mercator_to_lonlat(x, y)


@pytest.mark.parametrize(("x", "y"), [(HUGE_INT, 0.0), (0.0, HUGE_INT)], ids=["huge-x", "huge-y"])
def test_mercator_to_lonlat_rejects_huge_integers(x, y):
    with pytest.raises(ProjectionError):
        mercator_to_lonlat(x, y)


def test_mercator_to_lonlat_accepts_domain_endpoints():
    for x in (-HALF, 0.0, HALF):
        for y in (-HALF, 0.0, HALF):
            lon, lat = mercator_to_lonlat(x, y)
            assert -180.0 <= lon <= 180.0
            assert -90.0 <= lat <= 90.0
    assert mercator_to_lonlat(HALF, HALF) == (180.0, MAX_MERCATOR_LAT)
    assert mercator_to_lonlat(-HALF, -HALF) == (-180.0, -MAX_MERCATOR_LAT)


def test_coordinate_errors_use_projection_error_base():
    with pytest.raises(ProjectionError) as exc_info:
        lonlat_to_mercator(181.0, 0.0)
    assert type(exc_info.value) is ProjectionError
    with pytest.raises(ProjectionError) as exc_info:
        mercator_to_lonlat(HALF + 1.0, 0.0)
    assert type(exc_info.value) is ProjectionError
