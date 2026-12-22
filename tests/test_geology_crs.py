"""``geology_crs`` 单元测试：SRID 解析、投影反算、Local ENU 与包围盒换算。

参考坐标由 PROJ 9.8.1（EPSG 定义）生成并硬编码在测试中，运行不依赖
pyproj/GDAL/网络。WGS84 UTM、CGCS2000 高斯-克吕格（GRS80）与 Web 墨卡托的
正反算均与 PROJ 逐点比对；正向参考点误差阈值收窄到 5e-5 m，足以区分
GRS80 与 WGS84 椭球（同一位置北坐标差约 1e-4 m）。
"""

from __future__ import annotations

import math

import pytest

from gis_processor.handlers.geology_crs import (
    CGCS2000_GK_SRIDS,
    GEOGRAPHIC_SRIDS,
    GRS80_A,
    GRS80_F,
    SUPPORTED_SRIDS,
    UTM_SRIDS,
    WGS84_A,
    WGS84_F,
    CrsError,
    EnuProjector,
    enu_bbox_to_wgs84,
    from_wgs84,
    is_supported_srid,
    parse_srid,
    to_wgs84,
)

# 地理坐标系：(srid, lng, lat)。
_REF_GEOGRAPHIC: tuple[tuple[int, float, float], ...] = (
    (4326, 116.391, 39.907),
    (4326, -73.9857, 40.7484),
    (4326, 0.0, 0.0),
    (4326, 180.0, 0.0),
    (4326, -180.0, -90.0),
    (4490, 116.391, 39.907),
    (4490, 78.5, 35.2),
    (4610, 116.4, 39.9),
    (4214, 116.4, 39.9),
    (4269, -75.7, 45.4),
    (4258, 2.35, 48.85),
)

# PROJ 参考值：(srid, x/easting, y/northing, lng, lat)。
_REF_WEB_MERCATOR: tuple[tuple[float, float, float, float], ...] = (
    (12956586.852920, 4852436.961991, 116.391, 39.907),
    (-8236050.449984, 4975301.253790, -73.9857, 40.7484),
    (0.0, 0.0, 0.0, 0.0),
    (20037508.342789, 20037508.342789, 180.0, 85.0511287798),
    (-20037508.342789, -20037508.342789, -180.0, -85.0511287798),
)

_REF_UTM: tuple[tuple[int, float, float, float, float], ...] = (
    (32650, 447945.313411, 4417612.695563, 116.391, 39.907),
    (32650, 500000.000000, 3318785.352581, 117.0, 30.0),
    (32650, 191334.310577, 2491265.989702, 114.0, 22.5),
    (32633, 263553.973899, 4987329.504699, 12.0, 45.0),
    (32633, 500000.000000, 0.000000, 15.0, 0.0),
    (32610, 500000.000000, 4982950.400227, -123.0, 45.0),
    (32610, 367410.929794, 4151398.037587, -124.5, 37.5),
    (32601, 500000.000000, 1105412.491301, -177.0, 10.0),
    (32660, 500000.000000, 1105412.491301, 177.0, 10.0),
    (32750, 443673.448712, 6252224.234048, 116.391, -33.8688),
    (32756, 333510.650081, 6250800.241184, 151.2, -33.87),
    (32701, 290756.770155, 7787269.284855, -179.0, -20.0),
    (32760, 500000.000000, 8894587.508699, 177.0, -10.0),
)

_REF_CGCS2000_GK: tuple[tuple[int, float, float, float, float], ...] = (
    # 4491-4501：6 度带（zone 13-23，FE=zone*1e6+500000）
    (4491, 13500000.000000, 2212366.254103, 75.0, 20.0),
    (4491, 13773907.659405, 3878708.174809, 78.0, 35.0),
    (4491, 13679229.556015, 5543843.287018, 77.5, 50.0),
    (4491, 13247572.929133, 2768382.560122, 72.5, 25.0),
    (4498, 20500000.000000, 3320113.397845, 117.0, 30.0),
    (4498, 20447924.483204, 4419380.447628, 116.391, 39.907),
    (4498, 20310767.517287, 4987747.661701, 114.6, 45.0),
    (4501, 23500000.000000, 2766054.169063, 135.0, 25.0),
    (4501, 23334294.895903, 4653572.488311, 133.0, 42.0),
    # 4502-4512：6 度带（CM=75+6*(srid-4502)，FE=500000）
    (4502, 500000.000000, 2212366.254103, 75.0, 20.0),
    (4502, 247572.929133, 2768382.560122, 72.5, 25.0),
    (4509, 500000.000000, 3320113.397845, 117.0, 30.0),
    (4509, 447924.483204, 4419380.447628, 116.391, 39.907),
    (4509, 315104.097867, 4987620.614349, 114.655, 45.0),
    (4512, 500000.000000, 2766054.169063, 135.0, 25.0),
    # 4513-4533：3 度带（zone 25-45，FE=zone*1e6+500000）
    (4513, 25500000.000000, 2212366.254103, 75.0, 20.0),
    (4513, 25609548.566724, 3875250.959538, 76.2, 35.0),
    (4527, 39500000.000000, 3320113.397845, 117.0, 30.0),
    (4527, 39447924.483204, 4419380.447628, 116.391, 39.907),
    (4527, 39393950.991202, 4985824.618459, 115.655, 45.0),
    (4533, 45500000.000000, 2766054.169063, 135.0, 25.0),
    # 4534-4554：3 度带（CM=75+3*(srid-4534)，FE=500000）
    (4534, 500000.000000, 2212366.254103, 75.0, 20.0),
    (4534, 573031.354475, 3874885.353653, 75.8, 35.0),
    (4548, 500000.000000, 3320113.397845, 117.0, 30.0),
    (4548, 447924.483204, 4419380.447628, 116.391, 39.907),
    (4548, 405383.786693, 4985645.043985, 115.8, 45.0),
    (4553, 500000.000000, 3098441.747297, 132.0, 28.0),
    (4554, 500000.000000, 2766054.169063, 135.0, 25.0),
    (4554, 384007.704531, 4652585.213265, 133.6, 42.0),
)

_ANGLE_TOL = 1e-8  # 度；约 1 mm
_FORWARD_TOL = 5e-5  # 米；紧于 GRS80/WGS84 椭球差异（北坐标约 1.1e-4 m）


def _expected_utm_central_meridian(srid: int) -> float:
    zone = srid - 32600 if srid <= 32660 else srid - 32700
    return 6.0 * zone - 183.0


def _expected_gk(srid: int) -> tuple[float, float]:
    """返回 CGCS2000 GK 的 (中央经线, 假东坐标)。"""

    if 4491 <= srid <= 4501:
        zone = srid - 4491 + 13
        return 6.0 * zone - 3.0, zone * 1_000_000.0 + 500000.0
    if 4502 <= srid <= 4512:
        return 75.0 + 6.0 * (srid - 4502), 500000.0
    if 4513 <= srid <= 4533:
        zone = srid - 4513 + 25
        return 3.0 * zone, zone * 1_000_000.0 + 500000.0
    return 75.0 + 3.0 * (srid - 4534), 500000.0


# ---------------------------------------------------------------------------
# parse_srid / is_supported_srid / 常量
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (4326, 4326),
        (4548, 4548),
        (3857, 3857),
        ("4326", 4326),
        (" EPSG:4326 ", 4326),
        ("epsg:4547", 4547),
        ("EPSG: 4547", 4547),
        ("EpsG:32650", 32650),
        ("004326", 4326),
        (4326.0, 4326),
        (4548.0, 4548),
    ],
)
def test_parse_srid_accepts_int_integral_float_and_epsg_text(raw: object, expected: int) -> None:
    result = parse_srid(raw)
    assert result == expected
    assert isinstance(result, int)


@pytest.mark.parametrize(
    "bad",
    [
        True,
        False,
        0,
        -1,
        -4326,
        0.0,
        -4326.0,
        4326.5,
        0.5,
        float("nan"),
        float("inf"),
        float("-inf"),
        "",
        "   ",
        "EPSG:",
        "EPSG:abc",
        "EPSG:0",
        "EPSG:-4326",
        "EPSG:4326.0",
        "4326.0",
        "-4326",
        "4 326",
        "EPSG:4326x",
        "urn:ogc:def:crs:EPSG::4326",
        "4326;DROP TABLE",
        None,
        [],
        {},
        b"4326",
        1 + 2j,
    ],
)
def test_parse_srid_rejects_invalid_values(bad: object) -> None:
    with pytest.raises(CrsError):
        parse_srid(bad)


def test_parse_srid_error_is_value_error() -> None:
    assert issubclass(CrsError, ValueError)
    with pytest.raises(ValueError):
        parse_srid("garbage")


def test_supported_srid_sets() -> None:
    assert frozenset({4326, 4490, 4610, 4214, 4269, 4258}) == GEOGRAPHIC_SRIDS
    assert len(UTM_SRIDS) == 120
    assert {32601, 32660, 32701, 32760} <= UTM_SRIDS
    assert not ({32600, 32661, 32700, 32761} & UTM_SRIDS)
    assert frozenset(range(4491, 4555)) == CGCS2000_GK_SRIDS
    assert len(CGCS2000_GK_SRIDS) == 64
    assert GEOGRAPHIC_SRIDS | {3857} | UTM_SRIDS | CGCS2000_GK_SRIDS == SUPPORTED_SRIDS
    assert len(SUPPORTED_SRIDS) == 6 + 1 + 120 + 64
    # 椭球常量与 EPSG 定义一致。
    assert (WGS84_A, GRS80_A) == (6378137.0, 6378137.0)
    assert math.isclose(WGS84_F, 1.0 / 298.257223563, rel_tol=0, abs_tol=1e-15)
    assert math.isclose(GRS80_F, 1.0 / 298.257222101, rel_tol=0, abs_tol=1e-15)


@pytest.mark.parametrize(
    "value",
    [4326, "EPSG:4548", 3857, 32650, 32760, 4491, 4554, 4490, 4258, 4610, 4214, 4269],
)
def test_is_supported_srid_true(value: object) -> None:
    assert is_supported_srid(value) is True


@pytest.mark.parametrize(
    "value",
    [9999, 4555, 4489, 3858, "EPSG:9999", "abc", None, True, 0, -1, 4326.5, 32600, 32661],
)
def test_is_supported_srid_false(value: object) -> None:
    assert is_supported_srid(value) is False


# ---------------------------------------------------------------------------
# 地理坐标系
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("srid", "lng", "lat"), _REF_GEOGRAPHIC)
def test_to_wgs84_geographic_passthrough(srid: int, lng: float, lat: float) -> None:
    result = to_wgs84(lng, lat, srid)
    assert isinstance(result, tuple)
    assert result == (lng, lat)
    assert all(isinstance(item, float) for item in result)
    assert from_wgs84(lng, lat, srid) == (lng, lat)


@pytest.mark.parametrize("srid", sorted(GEOGRAPHIC_SRIDS))
def test_to_wgs84_geographic_accepts_int_and_text_srid(srid: int) -> None:
    assert to_wgs84(116.391, 39.907, srid) == (116.391, 39.907)
    assert to_wgs84(116.391, 39.907, str(srid)) == (116.391, 39.907)
    assert to_wgs84(116.391, 39.907, f"EPSG:{srid}") == (116.391, 39.907)
    assert to_wgs84(116.391, 39.907, f"epsg:{srid}") == (116.391, 39.907)


@pytest.mark.parametrize(
    ("x", "y"),
    [
        (180.0, 90.0),
        (-180.0, -90.0),
        (180.0, -90.0),
        (-180.0, 90.0),
        (0.0, 0.0),
        (179.999999, 89.999999),
    ],
)
def test_to_wgs84_geographic_accepts_boundaries(x: float, y: float) -> None:
    assert to_wgs84(x, y, 4326) == (x, y)


@pytest.mark.parametrize(
    ("x", "y"),
    [
        (180.001, 0.0),
        (-180.001, 0.0),
        (181.0, 39.0),
        (-181.0, 39.0),
        (116.0, 90.001),
        (116.0, -90.001),
        (116.0, 91.0),
        (116.0, -91.0),
        (200.0, 100.0),
        (float("nan"), 39.0),
        (116.0, float("inf")),
    ],
)
def test_to_wgs84_geographic_rejects_out_of_range(x: float, y: float) -> None:
    with pytest.raises(CrsError):
        to_wgs84(x, y, 4326)
    with pytest.raises(CrsError):
        to_wgs84(x, y, 4490)


def test_to_wgs84_rejects_non_numeric_and_non_finite_inputs() -> None:
    for bad in (float("nan"), float("inf"), float("-inf"), True, False, "500000", None, [], {}):
        with pytest.raises(CrsError):
            to_wgs84(bad, 3318785.0, 32650)
        with pytest.raises(CrsError):
            to_wgs84(500000, bad, 32650)
        with pytest.raises(CrsError):
            from_wgs84(bad, 30.0, 32650)
        with pytest.raises(CrsError):
            from_wgs84(117.0, bad, 32650)


# ---------------------------------------------------------------------------
# Web 墨卡托 EPSG:3857
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("x", "y", "lng", "lat"), _REF_WEB_MERCATOR)
def test_to_wgs84_web_mercator_reference(x: float, y: float, lng: float, lat: float) -> None:
    got_lng, got_lat = to_wgs84(x, y, 3857)
    assert abs(got_lng - lng) <= _ANGLE_TOL
    assert abs(got_lat - lat) <= _ANGLE_TOL
    # 正向：参考点由 PROJ 给出，保留 6 位小数（误差 < 1e-6 m）。
    got_x, got_y = from_wgs84(lng, lat, 3857)
    assert abs(got_x - x) <= 1e-4
    assert abs(got_y - y) <= 1e-4


def test_to_wgs84_web_mercator_exact_bounds_and_overflow_guard() -> None:
    half = math.pi * 6378137.0
    assert to_wgs84(half, 0.0, 3857) == (180.0, 0.0)
    assert to_wgs84(-half, 0.0, 3857) == (-180.0, 0.0)
    lng, lat = to_wgs84(half, half, "EPSG:3857")
    assert lng == 180.0
    assert abs(lat - 85.0511287798066) <= 1e-10
    # 超出定义域（经度 > 180° 或 |y| > πR）必须拒绝，而非返回 360° 或溢出。
    for x, y in (
        (half + 1.0, 0.0),
        (-half - 1.0, 0.0),
        (0.0, half + 1.0),
        (0.0, -half - 1.0),
        (half * 2.0, half * 2.0),
        (0.0, 1e9),
        (1e300, 1e300),
    ):
        with pytest.raises(CrsError):
            to_wgs84(x, y, 3857)


def test_from_wgs84_web_mercator_rejects_poles() -> None:
    for lat in (90.0, -90.0):
        with pytest.raises(CrsError):
            from_wgs84(0.0, lat, 3857)
    # 靠近极点的有限坐标仍可转换。
    x, y = from_wgs84(0.0, 89.0, 3857)
    assert x == 0.0
    assert y > 3.0e7


# ---------------------------------------------------------------------------
# WGS84 UTM
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("srid", "x", "y", "lng", "lat"), _REF_UTM)
def test_to_wgs84_utm_reference(srid: int, x: float, y: float, lng: float, lat: float) -> None:
    got_lng, got_lat = to_wgs84(x, y, srid)
    assert abs(got_lng - lng) <= _ANGLE_TOL
    assert abs(got_lat - lat) <= _ANGLE_TOL


@pytest.mark.parametrize(("srid", "x", "y", "lng", "lat"), _REF_UTM)
def test_from_wgs84_utm_reference(srid: int, x: float, y: float, lng: float, lat: float) -> None:
    got_x, got_y = from_wgs84(lng, lat, srid)
    assert abs(got_x - x) <= _FORWARD_TOL
    assert abs(got_y - y) <= _FORWARD_TOL


def test_utm_all_zones_central_meridian_and_hemispheres() -> None:
    for srid in sorted(UTM_SRIDS):
        expected_cm = _expected_utm_central_meridian(srid)
        north = srid <= 32660
        northing = 0.0 if north else 10_000_000.0
        lng, lat = to_wgs84(500000.0, northing, srid)
        assert abs(lng - expected_cm) <= 1e-12
        assert abs(lat) <= 1e-12
        # 中央经线以东 100 km → 经度增大；赤道附近向北为正。
        east_lng, _ = to_wgs84(600000.0, northing, srid)
        assert east_lng > expected_cm
        _, north_lat = to_wgs84(500000.0, northing + 100_000.0, srid)
        assert north_lat > 0.0
        # 南半球带在赤道处北坐标为 10,000,000 m，北半球带为 0。
        assert from_wgs84(expected_cm, 0.0, srid)[1] == pytest.approx(northing, abs=1e-6)
        # 北半球带在赤道处 y=0；y=1,000,000 位于北半球。
        if north:
            assert to_wgs84(500000.0, 1_000_000.0, srid)[1] > 8.0
        else:
            assert to_wgs84(500000.0, 9_000_000.0, srid)[1] < -8.0


def test_utm_zones_cover_expected_longitudes() -> None:
    # zone 1 中央经线 -177°，zone 60 中央经线 +177°，中间按 6° 递增。
    assert to_wgs84(500000.0, 0.0, 32601)[0] == pytest.approx(-177.0, abs=1e-12)
    assert to_wgs84(500000.0, 0.0, 32630)[0] == pytest.approx(-3.0, abs=1e-12)
    assert to_wgs84(500000.0, 0.0, 32631)[0] == pytest.approx(3.0, abs=1e-12)
    assert to_wgs84(500000.0, 0.0, 32660)[0] == pytest.approx(177.0, abs=1e-12)
    # 南半球同 zone 中央经线相同，但假北坐标为 10,000,000 m。
    for zone in (1, 30, 60):
        assert to_wgs84(500000.0, 10_000_000.0, 32700 + zone)[0] == pytest.approx(
            to_wgs84(500000.0, 0.0, 32600 + zone)[0], abs=1e-12
        )


# ---------------------------------------------------------------------------
# CGCS2000 高斯-克吕格
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("srid", "x", "y", "lng", "lat"), _REF_CGCS2000_GK)
def test_to_wgs84_cgcs2000_gk_reference(
    srid: int, x: float, y: float, lng: float, lat: float
) -> None:
    got_lng, got_lat = to_wgs84(x, y, srid)
    assert abs(got_lng - lng) <= _ANGLE_TOL
    assert abs(got_lat - lat) <= _ANGLE_TOL


@pytest.mark.parametrize(("srid", "x", "y", "lng", "lat"), _REF_CGCS2000_GK)
def test_from_wgs84_cgcs2000_gk_reference(
    srid: int, x: float, y: float, lng: float, lat: float
) -> None:
    got_x, got_y = from_wgs84(lng, lat, srid)
    assert abs(got_x - x) <= _FORWARD_TOL
    assert abs(got_y - y) <= _FORWARD_TOL


def test_cgcs2000_gk_all_zones_central_meridian_and_false_easting() -> None:
    for srid in sorted(CGCS2000_GK_SRIDS):
        cm, false_easting = _expected_gk(srid)
        lng, lat = to_wgs84(false_easting, 0.0, srid)
        assert abs(lng - cm) <= 1e-12, srid
        assert abs(lat) <= 1e-12, srid
        # 正算：中央经线与赤道交点的东坐标必须等于该带假东坐标。
        got_x, got_y = from_wgs84(cm, 0.0, srid)
        assert abs(got_x - false_easting) <= 1e-6, srid
        assert abs(got_y) <= 1e-6, srid
        # 东坐标增加 → 经度增大。
        east_lng, _ = to_wgs84(false_easting + 100_000.0, 0.0, srid)
        assert east_lng > cm, srid
        # 北坐标增加 → 纬度增大。
        _, north_lat = to_wgs84(false_easting, 1_000_000.0, srid)
        assert north_lat > 8.0, srid


def test_cgcs2000_gk_zone_number_prefix_and_cm_variants() -> None:
    # 6 度带：zone 13..23 的带号前缀；CM 变体 75E..135E。
    assert to_wgs84(13_500_000.0, 2_212_366.254103, 4491) == pytest.approx((75.0, 20.0), abs=1e-9)
    assert to_wgs84(23_500_000.0, 2_766_054.169063, 4501) == pytest.approx((135.0, 25.0), abs=1e-9)
    assert to_wgs84(500_000.0, 2_212_366.254103, 4502) == pytest.approx((75.0, 20.0), abs=1e-9)
    assert to_wgs84(500_000.0, 2_766_054.169063, 4512) == pytest.approx((135.0, 25.0), abs=1e-9)
    # 3 度带：zone 25..45 的带号前缀；CM 变体 75E..135E。
    assert to_wgs84(25_500_000.0, 2_212_366.254103, 4513) == pytest.approx((75.0, 20.0), abs=1e-9)
    assert to_wgs84(45_500_000.0, 2_766_054.169063, 4533) == pytest.approx((135.0, 25.0), abs=1e-9)
    assert to_wgs84(500_000.0, 2_212_366.254103, 4534) == pytest.approx((75.0, 20.0), abs=1e-9)
    assert to_wgs84(500_000.0, 2_766_054.169063, 4554) == pytest.approx((135.0, 25.0), abs=1e-9)
    # 各段中央经线映射：4509=117E、4527=zone39 CM117E、4548=CM117E。
    for srid, fe in ((4509, 500_000.0), (4527, 39_500_000.0), (4548, 500_000.0)):
        assert to_wgs84(fe, 0.0, srid) == pytest.approx((117.0, 0.0), abs=1e-12)
    # 4509 与 4548 的 CM 和参数相同（仅带号语义不同），坐标一致。
    assert from_wgs84(116.391, 39.907, 4509) == pytest.approx(
        from_wgs84(116.391, 39.907, 4548), abs=1e-9
    )
    # 4527 带号前缀比 4548 多 39_000_000 m。
    x_zone, y_zone = from_wgs84(116.391, 39.907, 4527)
    x_cm, y_cm = from_wgs84(116.391, 39.907, 4548)
    assert x_zone - x_cm == pytest.approx(39_000_000.0, abs=1e-6)
    assert y_zone == pytest.approx(y_cm, abs=1e-6)


def test_grs80_vs_wgs84_ellipsoid_is_honoured() -> None:
    # 同一 CM=117°、k0=1 下，GRS80（CGCS2000 GK）与 WGS84 的北坐标差约 1e-4 m；
    # 用 PROJ 参考值 + 5e-5 m 阈值可识别是否误用了 WGS84 椭球。
    x, y = from_wgs84(116.391, 39.907, 4548)
    assert abs(x - 447_924.483204) <= _FORWARD_TOL
    assert abs(y - 4_419_380.447628) <= _FORWARD_TOL
    # UTM 32650 与 GK 4548 的中央经线同为 117°E，但 k0（0.9996 vs 1）与椭球不同：
    # UTM 北坐标明显更小，东坐标更靠近 500000（高斯-克吕格为 k0=1 真实距离）。
    utm_x, utm_y = from_wgs84(116.391, 39.907, 32650)
    assert y - utm_y > 1_000.0
    assert utm_x > x

    # 独立用原始椭球常量复算赤道到 30°N 的子午弧长，与 4548 的北坐标比较；
    # 若误用 WGS84 椭球，误差将与 GRS80/WGS84 子午弧差同量级。

    def meridional_arc(flattening: float, lat_deg: float) -> float:
        e2 = flattening * (2.0 - flattening)
        phi = math.radians(lat_deg)
        return WGS84_A * (
            (1.0 - e2 / 4.0 - 3.0 * e2**2 / 64.0 - 5.0 * e2**3 / 256.0) * phi
            - (3.0 * e2 / 8.0 + 3.0 * e2**2 / 32.0 + 45.0 * e2**3 / 1024.0) * math.sin(2 * phi)
            + (15.0 * e2**2 / 256.0 + 45.0 * e2**3 / 1024.0) * math.sin(4 * phi)
            - (35.0 * e2**3 / 3072.0) * math.sin(6 * phi)
        )

    delta = meridional_arc(WGS84_F, 30.0) - meridional_arc(GRS80_F, 30.0)
    assert 5e-5 < delta < 2e-3  # 约 0.1 mm 量级，确认两者并非同一椭球
    # 4548 在 (117, 30) 的北坐标（k0=1）应与 GRS80 子午弧一致（截断级数误差 < 3e-5 m）；
    # 若误用 WGS84 椭球，结果会偏离 GRS80 弧长 delta（> 5e-5 m 阈值）。
    _, y30 = from_wgs84(117.0, 30.0, 4548)
    assert abs(y30 - meridional_arc(GRS80_F, 30.0)) < 5e-5
    assert abs(y30 - meridional_arc(WGS84_F, 30.0)) > 5e-5


# ---------------------------------------------------------------------------
# 往返与错误处理
# ---------------------------------------------------------------------------
def _round_trip_points(srid: int) -> list[tuple[float, float]]:
    if 32601 <= srid <= 32760:
        cm = _expected_utm_central_meridian(srid)
        lat = 20.0 if srid <= 32660 else -20.0
        return [(cm, lat), (cm - 2.5, 35.0), (cm + 2.5, -35.0), (cm + 1.2, 60.0), (cm - 1.2, 5.0)]
    cm, _ = _expected_gk(srid)
    half_width = 2.5 if srid <= 4512 else 1.2
    return [
        (cm, 30.0),
        (cm - half_width, 22.0),
        (cm + half_width, 42.0),
        (cm - 0.4, 50.0),
        (cm + 0.7, 5.0),
    ]


def test_round_trip_all_projected_srids() -> None:
    for srid in sorted(UTM_SRIDS | CGCS2000_GK_SRIDS):
        for lon, lat in _round_trip_points(srid):
            x, y = from_wgs84(lon, lat, srid)
            got_lon, got_lat = to_wgs84(x, y, srid)
            assert abs(got_lon - lon) <= 1e-9, (srid, lon, lat)
            assert abs(got_lat - lat) <= 1e-9, (srid, lon, lat)
            # 再次正算回到相同平面坐标，确保往返闭合。
            x2, y2 = from_wgs84(got_lon, got_lat, srid)
            assert abs(x2 - x) <= 1e-6, (srid, lon, lat)
            assert abs(y2 - y) <= 1e-6, (srid, lon, lat)


def test_round_trip_web_mercator_and_geographic() -> None:
    for lon, lat in ((116.391, 39.907), (-73.9857, 40.7484), (0.0, 0.0), (179.9, -85.0)):
        x, y = from_wgs84(lon, lat, 3857)
        got_lon, got_lat = to_wgs84(x, y, 3857)
        assert abs(got_lon - lon) <= 1e-9
        assert abs(got_lat - lat) <= 1e-9
    for srid in sorted(GEOGRAPHIC_SRIDS):
        assert to_wgs84(116.391, 39.907, srid) == (116.391, 39.907)


@pytest.mark.parametrize(
    "srid",
    [2000, 3858, 4327, 4555, 4600, 32600, 32661, 32700, 32761, 9999, 123456],
)
def test_to_wgs84_and_from_wgs84_reject_unknown_srid(srid: int) -> None:
    with pytest.raises(CrsError, match="不支持"):
        to_wgs84(500000.0, 3_000_000.0, srid)
    with pytest.raises(CrsError, match="不支持"):
        from_wgs84(116.0, 39.0, srid)
    with pytest.raises(CrsError, match="不支持"):
        to_wgs84(500000.0, 3_000_000.0, f"EPSG:{srid}")


def test_unknown_srid_error_mentions_code_and_supported_families() -> None:
    with pytest.raises(CrsError) as exc_info:
        to_wgs84(500000.0, 3_000_000.0, "EPSG:9999")
    message = str(exc_info.value)
    assert "EPSG:9999" in message
    assert "4326" in message
    assert "3857" in message
    assert "32601" in message
    assert "4491" in message


@pytest.mark.parametrize(
    ("x", "y", "srid"),
    [
        # 3857 越界
        (20_040_000.0, 0.0, 3857),
        (0.0, 20_040_000.0, 3857),
        (0.0, 1e12, 3857),
        # UTM 东坐标/北坐标越界（超出横轴墨卡托反算定义域）
        (1e12, 0.0, 32650),
        (-1e12, 0.0, 32650),
        (500000.0, 1e12, 32650),
        (500000.0, -1e12, 32650),
        (500000.0, 20_000_000.0, 32650),
        (500000.0, -15_000_000.0, 32750),
        # CGCS2000 GK（带号前缀被错误省略/多写也会落到越界或错误位置）
        (1e12, 0.0, 4548),
        (500000.0, 1e12, 4548),
        (1e12, 0.0, 4498),
        (1e12, 1e12, 4491),
        (float("nan"), 0.0, 4548),
        (500000.0, float("inf"), 32650),
    ],
)
def test_to_wgs84_rejects_out_of_domain_projected_coordinates(
    x: float, y: float, srid: int
) -> None:
    with pytest.raises(CrsError):
        to_wgs84(x, y, srid)


def test_zone_prefixed_easting_requires_the_matching_srid() -> None:
    # 4498 的东坐标带 20 带前缀；若误按 4509（FE=500000）解析会得到错误经度，
    # 而按 4548（3 度带 CM117）同样不匹配，均应拒绝而非返回错误位置。
    x, y = from_wgs84(116.391, 39.907, 4498)
    assert x > 20_000_000.0
    with pytest.raises(CrsError):
        to_wgs84(x, y, 4509)
    with pytest.raises(CrsError):
        to_wgs84(x, y, 4548)
    # 反之，把不带前缀的 447924 m 当作 4498 的带号前缀坐标同样应拒绝。
    with pytest.raises(CrsError):
        to_wgs84(x - 20_000_000.0, y, 4498)
    assert to_wgs84(x, y, 4498) == pytest.approx((116.391, 39.907), abs=1e-9)


# ---------------------------------------------------------------------------
# Local ENU
# ---------------------------------------------------------------------------
def test_enu_properties_readonly_and_repr() -> None:
    projector = EnuProjector(116.391, 39.907, 50.0)
    assert (projector.origin_lng, projector.origin_lat, projector.origin_alt) == (
        116.391,
        39.907,
        50.0,
    )
    assert "116.391" in repr(projector)
    with pytest.raises(AttributeError):
        projector.origin_lng = 0.0  # type: ignore[misc]


def test_enu_origin_projects_to_zero_and_altitude_maps_to_up() -> None:
    for origin in ((116.391, 39.907, 50.0), (-73.9857, 40.7484, 0.0), (0.0, 0.0, 0.0)):
        projector = EnuProjector(*origin)
        east, north, up = projector.project(*origin)
        assert abs(east) <= 1e-9
        assert abs(north) <= 1e-9
        assert abs(up) <= 1e-9
        # 同一经纬度、不同高程：严格沿 Up 轴移动。
        east, north, up = projector.project(origin[0], origin[1], origin[2] + 123.5)
        assert abs(east) <= 1e-7
        assert abs(north) <= 1e-7
        assert abs(up - 123.5) <= 1e-9
        # 反投影回到原点。
        lng, lat, alt = projector.unproject(0.0, 0.0, 0.0)
        assert lng == pytest.approx(origin[0], abs=1e-12)
        assert lat == pytest.approx(origin[1], abs=1e-12)
        assert alt == pytest.approx(origin[2], abs=1e-9)


def test_enu_origin_alt_defaults_to_zero() -> None:
    projector = EnuProjector(116.391, 39.907)
    assert projector.origin_alt == 0.0
    assert projector.project(116.391, 39.907) == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)
    assert projector.unproject(0.0, 0.0)[2] == pytest.approx(0.0, abs=1e-9)


def test_enu_east_north_directions_and_metric_scale() -> None:
    origin_lng, origin_lat, origin_alt = 116.391, 39.907, 50.0
    projector = EnuProjector(origin_lng, origin_lat, origin_alt)
    e2 = WGS84_F * (2.0 - WGS84_F)
    phi = math.radians(origin_lat)
    prime_vertical = WGS84_A / math.sqrt(1.0 - e2 * math.sin(phi) ** 2)
    meridional_radius = WGS84_A * (1.0 - e2) / (1.0 - e2 * math.sin(phi) ** 2) ** 1.5

    # 向东 0.001°：东向位移为主，量级符合 (N+h)cosφ·Δλ；北/天仅含二阶弦切项。
    delta_lon = 0.001
    east, north, up = projector.project(origin_lng + delta_lon, origin_lat, origin_alt)
    expected_east = (prime_vertical + origin_alt) * math.cos(phi) * math.radians(delta_lon)
    assert east == pytest.approx(expected_east, abs=1e-6)
    assert east > 85.0
    assert abs(north) < 0.01
    assert abs(up) < 0.01

    # 向北 0.001°：北向位移为主，量级符合子午弧长 M·Δφ，且向下弯曲（up 略负）。
    delta_lat = 0.001
    east, north, up = projector.project(origin_lng, origin_lat + delta_lat, origin_alt)
    expected_north = meridional_radius * math.radians(delta_lat)
    assert north == pytest.approx(expected_north, abs=0.01)
    assert north > 110.0
    assert abs(east) < 1e-6
    assert -0.01 < up < 0.0

    # 东向 1000 m、北向 1000 m、上向 100 m 的逆投影方向正确。
    lng_e, lat_e, alt_e = projector.unproject(1000.0, 0.0, 0.0)
    assert lng_e > origin_lng
    assert abs(lat_e - origin_lat) < 1e-4
    assert abs(alt_e - origin_alt) < 1.0
    lng_n, lat_n, alt_n = projector.unproject(0.0, 1000.0, 0.0)
    assert lat_n > origin_lat
    assert abs(lng_n - origin_lng) < 1e-9
    assert abs(alt_n - origin_alt) < 1.0
    lng_u, lat_u, alt_u = projector.unproject(0.0, 0.0, 100.0)
    assert lng_u == pytest.approx(origin_lng, abs=1e-12)
    assert lat_u == pytest.approx(origin_lat, abs=1e-12)
    assert alt_u == pytest.approx(origin_alt + 100.0, abs=1e-6)


@pytest.mark.parametrize(
    ("origin_lng", "origin_lat", "origin_alt", "point_lng", "point_lat", "point_alt"),
    [
        (116.391, 39.907, 50.0, 116.415, 39.932, 320.0),
        (116.391, 39.907, 50.0, 116.367, 39.881, -150.0),
        (-73.9857, 40.7484, 10.0, -74.0060, 40.7128, 0.0),
        (151.2093, -33.8688, 5.0, 151.25, -33.82, 210.0),
        (0.0, 0.0, 0.0, 0.05, -0.04, 1000.0),
        (10.0, 89.0, 100.0, 12.0, 89.2, 150.0),
        (-179.99, -16.5, 0.0, 179.97, -16.48, 30.0),
    ],
)
def test_enu_project_unproject_round_trip(
    origin_lng: float,
    origin_lat: float,
    origin_alt: float,
    point_lng: float,
    point_lat: float,
    point_alt: float,
) -> None:
    projector = EnuProjector(origin_lng, origin_lat, origin_alt)
    east, north, up = projector.project(point_lng, point_lat, point_alt)
    assert all(math.isfinite(value) for value in (east, north, up))
    lng, lat, alt = projector.unproject(east, north, up)
    assert abs(lng - point_lng) <= 1e-9
    assert abs(lat - point_lat) <= 1e-9
    assert abs(alt - point_alt) <= 1e-6
    # 往返后 ENU 坐标也保持一致。
    east2, north2, up2 = projector.project(lng, lat, alt)
    assert abs(east2 - east) <= 1e-6
    assert abs(north2 - north) <= 1e-6
    assert abs(up2 - up) <= 1e-6


def test_enu_large_offsets_are_metric_and_unproject_back() -> None:
    projector = EnuProjector(116.391, 39.907, 50.0)
    for east, north, up in ((5000.0, 0.0, 0.0), (0.0, 5000.0, 0.0), (3000.0, -4000.0, 800.0)):
        lng, lat, alt = projector.unproject(east, north, up)
        got_east, got_north, got_up = projector.project(lng, lat, alt)
        assert abs(got_east - east) <= 1e-6
        assert abs(got_north - north) <= 1e-6
        assert abs(got_up - up) <= 1e-6
    # 5 km 东向对应经度增量约 0.058°（北纬 40° 处 1° ≈ 85.3 km）。
    lng_e, lat_e, _ = projector.unproject(5000.0, 0.0, 0.0)
    assert 0.05 < lng_e - 116.391 < 0.07
    assert abs(lat_e - 39.907) < 0.01


@pytest.mark.parametrize(
    ("lng", "lat", "alt"),
    [
        (181.0, 39.0, 0.0),
        (-181.0, 39.0, 0.0),
        (116.0, 91.0, 0.0),
        (116.0, -91.0, 0.0),
        (float("nan"), 39.0, 0.0),
        (116.0, float("inf"), 0.0),
        (116.0, 39.0, float("-inf")),
        (True, 39.0, 0.0),
        ("116.0", 39.0, 0.0),
        (116.0, "39.0", 0.0),
        (116.0, 39.0, None),
    ],
)
def test_enu_project_rejects_invalid_inputs(lng: object, lat: object, alt: object) -> None:
    projector = EnuProjector(116.391, 39.907, 50.0)
    with pytest.raises(CrsError):
        projector.project(lng, lat, alt)


@pytest.mark.parametrize(
    ("lng", "lat", "alt"),
    [
        (181.0, 39.0, 0.0),
        (-181.0, 39.0, 0.0),
        (116.0, 91.0, 0.0),
        (116.0, -91.0, 0.0),
        (float("nan"), 39.0, 0.0),
        (116.0, float("nan"), 0.0),
        (116.0, 39.0, float("inf")),
        (True, 39.0, 0.0),
        (None, 39.0, 0.0),
        (116.0, 39.0, "50"),
    ],
)
def test_enu_constructor_rejects_invalid_origin(lng: object, lat: object, alt: object) -> None:
    with pytest.raises(CrsError):
        EnuProjector(lng, lat, alt)


def test_enu_constructor_accepts_origin_boundaries() -> None:
    for lng, lat in ((180.0, 0.0), (-180.0, 0.0), (0.0, 90.0), (0.0, -90.0)):
        projector = EnuProjector(lng, lat, 0.0)
        east, north, up = projector.project(lng, lat, 0.0)
        assert abs(east) <= 1e-9
        assert abs(north) <= 1e-9
        assert abs(up) <= 1e-9


def test_enu_round_trip_at_pole() -> None:
    projector = EnuProjector(0.0, 90.0, 0.0)
    lng, lat, alt = projector.unproject(100.0, -200.0, 50.0)
    east, north, up = projector.project(lng, lat, alt)
    assert east == pytest.approx(100.0, abs=1e-6)
    assert north == pytest.approx(-200.0, abs=1e-6)
    assert up == pytest.approx(50.0, abs=1e-6)


def test_enu_unproject_rejects_invalid_inputs() -> None:
    projector = EnuProjector(116.391, 39.907, 50.0)
    for bad in (float("nan"), float("inf"), float("-inf"), True, "100", None):
        with pytest.raises(CrsError):
            projector.unproject(bad, 0.0, 0.0)
        with pytest.raises(CrsError):
            projector.unproject(0.0, bad, 0.0)
        with pytest.raises(CrsError):
            projector.unproject(0.0, 0.0, bad)


# ---------------------------------------------------------------------------
# enu_bbox_to_wgs84
# ---------------------------------------------------------------------------
def test_enu_bbox_matches_unprojected_corners() -> None:
    projector = EnuProjector(116.391, 39.907, 50.0)
    args = (-500.0, 800.0, -300.0, 450.0, -120.0, 260.0)
    west, south, east, north = enu_bbox_to_wgs84(projector, *args)
    e_min, e_max, n_min, n_max, u_min, u_max = args
    corners = [
        projector.unproject(e, n, u)
        for e in (e_min, e_max)
        for n in (n_min, n_max)
        for u in (u_min, u_max)
    ]
    assert west == pytest.approx(min(c[0] for c in corners), abs=1e-12)
    assert east == pytest.approx(max(c[0] for c in corners), abs=1e-12)
    assert south == pytest.approx(min(c[1] for c in corners), abs=1e-12)
    assert north == pytest.approx(max(c[1] for c in corners), abs=1e-12)
    assert -180.0 <= west < 116.391 < east <= 180.0
    assert -90.0 <= south < 39.907 < north <= 90.0
    assert west < east
    assert south < north
    # 东/北/上三个轴的正方向分别使包围盒向东/北/上扩张。
    west0, south0, east0, north0 = enu_bbox_to_wgs84(projector, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    assert west0 == pytest.approx(116.391, abs=1e-9)
    assert east0 == pytest.approx(116.391, abs=1e-9)
    assert south0 == pytest.approx(39.907, abs=1e-9)
    assert north0 == pytest.approx(39.907, abs=1e-9)


def test_enu_bbox_crossing_antimeridian_is_contiguous() -> None:
    projector = EnuProjector(179.9999, 10.0, 0.0)
    west, south, east, north = enu_bbox_to_wgs84(
        projector, -1000.0, 1000.0, -1000.0, 1000.0, 0.0, 0.0
    )
    assert west > 179.0
    assert east < -179.0
    assert west > east  # 跨 ±180° 的环绕区间
    assert south < 10.0 < north


def test_enu_bbox_rejects_invalid_arguments() -> None:
    projector = EnuProjector(116.391, 39.907, 50.0)
    with pytest.raises(CrsError):
        enu_bbox_to_wgs84("not-a-projector", -1.0, 1.0, -1.0, 1.0, 0.0, 1.0)  # type: ignore[arg-type]
    with pytest.raises(CrsError):
        enu_bbox_to_wgs84(projector, 10.0, -10.0, -1.0, 1.0, 0.0, 1.0)
    with pytest.raises(CrsError):
        enu_bbox_to_wgs84(projector, -1.0, 1.0, 10.0, -10.0, 0.0, 1.0)
    with pytest.raises(CrsError):
        enu_bbox_to_wgs84(projector, -1.0, 1.0, -1.0, 1.0, 10.0, -10.0)
    for bad in (float("nan"), float("inf"), "1", None, True):
        with pytest.raises(CrsError):
            enu_bbox_to_wgs84(projector, bad, 1.0, -1.0, 1.0, 0.0, 1.0)  # type: ignore[arg-type]
