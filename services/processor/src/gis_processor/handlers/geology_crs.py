"""钻孔地质建模的坐标系解析与 Local ENU 换算（纯标准库，不依赖 pyproj/GDAL）。

坐标约定：
- 投影坐标 ``x`` 为东坐标（Easting）、``y`` 为北坐标（Northing），单位米；
- 地理坐标 ``x`` 为经度（Lng，度）、``y`` 为纬度（Lat，度）；
- :func:`to_wgs84` 输出 ``(lng, lat)``（WGS84 经纬度，度）；
- :class:`EnuProjector` 保持真实 ENU（东、北、天，单位米）；glTF 的
  ``+X=East, +Y=Up, -Z=North`` 映射由网格构建层完成。

支持的坐标系：
- 地理坐标系：EPSG:4326 / 4490 / 4610 / 4214 / 4269 / 4258。经纬度直通，不应用
  基准面 Helmert 转换（CGCS2000/ETRS89/NAD83 与 WGS84 差异在厘米至米级；
  4214/4610 未提供转换参数时同样按经纬度直通）。
- Web 墨卡托：EPSG:3857（球半径 6378137 m，范围 ±πR）。
- WGS84 UTM：EPSG:32601-32660（北半球）、EPSG:32701-32760（南半球），
  ``k0=0.9996``、FE=500000、FN=0/10000000，中央经线 ``6*zone-183``。
- CGCS2000 高斯-克吕格（GRS80 椭球，``k0=1``，FN=0）：
  * 4491-4501：6 度带 zone 13-23，FE=``zone*1e6+500000``，CM=``6*zone-3``；
  * 4502-4512：6 度带 CM=``75+6*(srid-4502)``，FE=500000；
  * 4513-4533：3 度带 zone 25-45，FE=``zone*1e6+500000``，CM=``3*zone``；
  * 4534-4554：3 度带 CM=``75+3*(srid-4534)``，FE=500000。

横轴墨卡托采用 Krueger/Karney 6 阶跨带级数（与 GeographicLib 相同的
``alpha``/``beta`` 系数），在 UTM 3 度带与 CGCS2000 3/6 度带范围内正反算
精度优于毫米级。
"""

from __future__ import annotations

import math
import numbers
import re
from dataclasses import dataclass

__all__ = [
    "CGCS2000_GK_SRIDS",
    "GEOGRAPHIC_SRIDS",
    "GRS80_A",
    "GRS80_F",
    "SUPPORTED_SRIDS",
    "UTM_SRIDS",
    "WGS84_A",
    "WGS84_F",
    "CrsError",
    "EnuProjector",
    "enu_bbox_to_wgs84",
    "from_wgs84",
    "is_supported_srid",
    "parse_srid",
    "to_wgs84",
]

# 参考椭球（EPSG 定义）。
WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)
WGS84_B = WGS84_A * (1.0 - WGS84_F)
GRS80_A = 6378137.0
GRS80_F = 1.0 / 298.257222101
GRS80_E2 = GRS80_F * (2.0 - GRS80_F)

GEOGRAPHIC_SRIDS: frozenset[int] = frozenset({4326, 4490, 4610, 4214, 4269, 4258})
WEB_MERCATOR_SRID = 3857
UTM_SRIDS: frozenset[int] = frozenset(range(32601, 32661)) | frozenset(range(32701, 32761))
CGCS2000_GK_SRIDS: frozenset[int] = frozenset(range(4491, 4555))
SUPPORTED_SRIDS: frozenset[int] = (
    GEOGRAPHIC_SRIDS | {WEB_MERCATOR_SRID} | UTM_SRIDS | CGCS2000_GK_SRIDS
)

_WEB_MERCATOR_RADIUS = 6378137.0
_WEB_MERCATOR_HALF_WORLD = math.pi * _WEB_MERCATOR_RADIUS  # 20037508.342789244 m

# 横轴墨卡托级数仅对有效带内坐标有意义；该上限远大于极点对应的 |xi|≈π/2，
# 用于拦截明显越界的投影坐标，避免周期级数把超大 northing 折叠回合法纬度。
_MAX_TM_ABS_XI = 2.0
_MAX_TM_ABS_ETA = 2.0

# 经纬度换算结果的边界容差（浮点舍入量级）。
_ANGLE_EPS = 1e-9
# Web 墨卡托定义域容差（米）。
_MERCATOR_EPS = 1e-6

_SRID_TEXT_RE = re.compile(r"^(?:epsg\s*:\s*)?(\d+)$", re.IGNORECASE)


class CrsError(ValueError):
    """坐标系解析、投影反算或 ENU 换算失败（参数非法或超出支持范围）。"""


def _finite_float(value: object, name: str) -> float:
    """把数值转为有限 float；拒绝 bool、字符串、None、NaN 与 ±inf。"""

    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise CrsError(f"{name} 必须是有限数值，收到 {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise CrsError(f"{name} 必须是有限数值，收到 {value!r}")
    return number


def parse_srid(value: object) -> int:
    """解析 EPSG 代码为正整数。

    接受 ``int``（含 numpy 整数）、整数值的有限浮点数（如 ``4326.0``）以及
    字符串 ``"4326"`` / ``"EPSG:4326"`` / ``"epsg: 4547"``。拒绝 bool、非有限值、
    非正数、非整数、空串与一切垃圾输入；只做格式校验，不判断是否受支持。
    """

    if isinstance(value, bool):
        raise CrsError(f"SRID 不能是布尔值: {value!r}")
    if isinstance(value, numbers.Integral):
        srid = int(value)
    elif isinstance(value, numbers.Real):
        number = float(value)
        if not math.isfinite(number):
            raise CrsError(f"SRID 必须是有限正整数，收到 {value!r}")
        if not number.is_integer():
            raise CrsError(f"SRID 必须是整数，收到 {value!r}")
        srid = int(number)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise CrsError("SRID 不能为空字符串")
        match = _SRID_TEXT_RE.match(text)
        if match is None:
            raise CrsError(f"SRID 格式非法（应形如 4326 / EPSG:4326）: {value!r}")
        try:
            srid = int(match.group(1))
        except ValueError as exc:  # 超长数字串触发 int 位数限制
            raise CrsError(f"SRID 数值非法: {value!r}") from exc
    else:
        raise CrsError(f"SRID 必须是整数或字符串（如 EPSG:4326），收到 {value!r}")
    if srid <= 0:
        raise CrsError(f"SRID 必须为正整数，收到 {value!r}")
    return srid


def is_supported_srid(value: object) -> bool:
    """判断给定值能否解析为受支持的 EPSG 代码；非法或不受支持均返回 False。"""

    try:
        srid = parse_srid(value)
    except CrsError:
        return False
    return srid in SUPPORTED_SRIDS


# ---------------------------------------------------------------------------
# 横轴墨卡托：Krueger/Karney 6 阶跨带级数
# ---------------------------------------------------------------------------
def _build_tm_series(flattening: float) -> tuple[float, tuple[float, ...], tuple[float, ...]]:
    """按第三扁率 n 展开的 6 阶正算（alpha）与反算（beta）系数。"""

    n = flattening / (2.0 - flattening)
    n2 = n * n
    n3 = n2 * n
    n4 = n2 * n2
    n5 = n4 * n
    n6 = n3 * n3
    rectifying_radius = (1.0 + n2 / 4.0 + n4 / 64.0 + n6 / 256.0) / (1.0 + n)
    alpha = (
        n / 2.0
        - 2.0 * n2 / 3.0
        + 5.0 * n3 / 16.0
        + 41.0 * n4 / 180.0
        - 127.0 * n5 / 288.0
        + 7891.0 * n6 / 37800.0,
        13.0 * n2 / 48.0
        - 3.0 * n3 / 5.0
        + 557.0 * n4 / 1440.0
        + 281.0 * n5 / 630.0
        - 1983433.0 * n6 / 1935360.0,
        61.0 * n3 / 240.0 - 103.0 * n4 / 140.0 + 15061.0 * n5 / 26880.0 + 167603.0 * n6 / 181440.0,
        49561.0 * n4 / 161280.0 - 179.0 * n5 / 168.0 + 6601661.0 * n6 / 7257600.0,
        34729.0 * n5 / 80640.0 - 3418889.0 * n6 / 1995840.0,
        212378941.0 * n6 / 319334400.0,
    )
    beta = (
        n / 2.0
        - 2.0 * n2 / 3.0
        + 37.0 * n3 / 96.0
        - n4 / 360.0
        - 81.0 * n5 / 512.0
        + 96199.0 * n6 / 604800.0,
        n2 / 48.0
        + n3 / 15.0
        - 437.0 * n4 / 1440.0
        + 46.0 * n5 / 105.0
        - 1118711.0 * n6 / 3870720.0,
        17.0 * n3 / 480.0 - 37.0 * n4 / 840.0 - 209.0 * n5 / 4480.0 + 5569.0 * n6 / 90720.0,
        4397.0 * n4 / 161280.0 - 11.0 * n5 / 504.0 - 830251.0 * n6 / 7257600.0,
        4583.0 * n5 / 161280.0 - 108847.0 * n6 / 3991680.0,
        20648693.0 * n6 / 638668800.0,
    )
    return rectifying_radius, alpha, beta


_TM_SERIES: dict[float, tuple[float, tuple[float, ...], tuple[float, ...]]] = {
    WGS84_F: _build_tm_series(WGS84_F),
    GRS80_F: _build_tm_series(GRS80_F),
}


@dataclass(frozen=True, slots=True)
class _TmSpec:
    """单个横轴墨卡托投影的参数组（UTM 或 CGCS2000 高斯-克吕格）。"""

    a: float
    f: float
    lon0: float
    k0: float
    false_easting: float
    false_northing: float


def _tm_spec(srid: int) -> _TmSpec | None:
    """返回投影坐标系对应的横轴墨卡托参数；非 UTM/CGCS2000 GK 返回 None。"""

    if 32601 <= srid <= 32660:
        zone = srid - 32600
        return _TmSpec(WGS84_A, WGS84_F, 6.0 * zone - 183.0, 0.9996, 500000.0, 0.0)
    if 32701 <= srid <= 32760:
        zone = srid - 32700
        return _TmSpec(WGS84_A, WGS84_F, 6.0 * zone - 183.0, 0.9996, 500000.0, 10_000_000.0)
    if 4491 <= srid <= 4501:
        zone = srid - 4491 + 13
        return _TmSpec(GRS80_A, GRS80_F, 6.0 * zone - 3.0, 1.0, zone * 1_000_000.0 + 500000.0, 0.0)
    if 4502 <= srid <= 4512:
        return _TmSpec(GRS80_A, GRS80_F, 75.0 + 6.0 * (srid - 4502), 1.0, 500000.0, 0.0)
    if 4513 <= srid <= 4533:
        zone = srid - 4513 + 25
        return _TmSpec(GRS80_A, GRS80_F, 3.0 * zone, 1.0, zone * 1_000_000.0 + 500000.0, 0.0)
    if 4534 <= srid <= 4554:
        return _TmSpec(GRS80_A, GRS80_F, 75.0 + 3.0 * (srid - 4534), 1.0, 500000.0, 0.0)
    return None


def _tm_forward(lon: float, lat: float, spec: _TmSpec) -> tuple[float, float]:
    """经纬度（度）→ 横轴墨卡托平面坐标（米）。"""

    rectifying, alpha, _ = _TM_SERIES[spec.f]
    e2 = spec.f * (2.0 - spec.f)
    e = math.sqrt(e2)
    phi = math.radians(lat)
    lam = math.radians(lon)
    lam0 = math.radians(spec.lon0)
    dlam = (lam - lam0 + math.pi) % (2.0 * math.pi) - math.pi

    tau = math.tan(phi)
    tau1 = math.hypot(1.0, tau)
    sigma = math.sinh(e * math.atanh(e * tau / tau1))
    taup = tau * math.hypot(1.0, sigma) - sigma * tau1

    cos_dlam = math.cos(dlam)
    xi_p = math.atan2(taup, cos_dlam)
    eta_p = math.asinh(math.sin(dlam) / math.hypot(taup, cos_dlam))

    xi = xi_p
    eta = eta_p
    for j, coeff in enumerate(alpha, start=1):
        two_j = 2.0 * j
        xi += coeff * math.sin(two_j * xi_p) * math.cosh(two_j * eta_p)
        eta += coeff * math.cos(two_j * xi_p) * math.sinh(two_j * eta_p)

    scale = spec.k0 * spec.a * rectifying
    return spec.false_easting + scale * eta, spec.false_northing + scale * xi


def _tm_inverse(easting: float, northing: float, spec: _TmSpec) -> tuple[float, float]:
    """横轴墨卡托平面坐标（米）→ 经纬度（度）；越界坐标抛 :class:`CrsError`。"""

    rectifying, _, beta = _TM_SERIES[spec.f]
    e2 = spec.f * (2.0 - spec.f)
    e = math.sqrt(e2)
    scale = spec.k0 * spec.a * rectifying
    eta = (easting - spec.false_easting) / scale
    xi = (northing - spec.false_northing) / scale
    if not (math.isfinite(eta) and math.isfinite(xi)):
        raise CrsError("投影坐标数值非法或过大，无法反算经纬度")
    if abs(xi) > _MAX_TM_ABS_XI or abs(eta) > _MAX_TM_ABS_ETA:
        raise CrsError(
            f"投影坐标超出横轴墨卡托反算有效范围: x={easting!r}, y={northing!r} "
            f"(EPSG 中央经线 {spec.lon0:g}°E，请检查带号前缀/假东坐标是否匹配)"
        )

    xi_p = xi
    eta_p = eta
    for j, coeff in enumerate(beta, start=1):
        two_j = 2.0 * j
        xi_p -= coeff * math.sin(two_j * xi) * math.cosh(two_j * eta)
        eta_p -= coeff * math.cos(two_j * xi) * math.sinh(two_j * eta)

    sinh_eta = math.sinh(eta_p)
    cos_xi = math.cos(xi_p)
    sin_xi = math.sin(xi_p)
    denominator = math.hypot(sinh_eta, cos_xi)
    if denominator == 0.0:
        raise CrsError("投影坐标反算退化（极点奇异），无法确定经纬度")
    taup = sin_xi / denominator
    delta_lon = math.atan2(sinh_eta, cos_xi)

    # 由共形纬度反解大地纬度：tau = tan(phi)，Newton 迭代（GeographicLib 同款）。
    e2m = 1.0 - e2
    tau = taup / e2m
    for _ in range(12):
        tau1 = math.hypot(1.0, tau)
        sigma = math.sinh(e * math.atanh(e * tau / tau1))
        taupa = math.hypot(1.0, sigma) * tau - sigma * tau1
        dtau = (taup - taupa) * (1.0 + e2m * tau * tau) / (e2m * tau1 * math.hypot(1.0, taupa))
        tau += dtau
        if abs(dtau) <= 1e-15 * max(1.0, abs(tau)):
            break

    lat = math.degrees(math.atan(tau))
    lon = math.degrees(math.radians(spec.lon0) + delta_lon)
    return _normalize_lon(lon), lat


# ---------------------------------------------------------------------------
# 对外坐标转换
# ---------------------------------------------------------------------------
def _normalize_lon(lon: float) -> float:
    """把经度规约到 [-180, 180]；恰好 +180 保留为 +180。"""

    wrapped = (lon + 180.0) % 360.0 - 180.0
    if wrapped == -180.0 and lon > 0.0:
        return 180.0
    return wrapped


def _check_lon_lat(lon: float, lat: float) -> None:
    if not (math.isfinite(lon) and math.isfinite(lat)):
        raise CrsError("经纬度换算结果非有限")
    if lon < -180.0 - _ANGLE_EPS or lon > 180.0 + _ANGLE_EPS:
        raise CrsError(f"经度超出有效范围 [-180, 180]: {lon!r}")
    if lat < -90.0 - _ANGLE_EPS or lat > 90.0 + _ANGLE_EPS:
        raise CrsError(f"纬度超出有效范围 [-90, 90]: {lat!r}")


def _web_mercator_to_wgs84(x: float, y: float) -> tuple[float, float]:
    if abs(x) > _WEB_MERCATOR_HALF_WORLD + _MERCATOR_EPS:
        raise CrsError(f"EPSG:3857 东坐标超出有效范围 [±{_WEB_MERCATOR_HALF_WORLD:.6f}]: {x!r}")
    if abs(y) > _WEB_MERCATOR_HALF_WORLD + _MERCATOR_EPS:
        raise CrsError(f"EPSG:3857 北坐标超出有效范围 [±{_WEB_MERCATOR_HALF_WORLD:.6f}]: {y!r}")
    lon = math.degrees(x / _WEB_MERCATOR_RADIUS)
    lat = math.degrees(2.0 * math.atan(math.exp(y / _WEB_MERCATOR_RADIUS)) - math.pi / 2.0)
    _check_lon_lat(lon, lat)
    return max(-180.0, min(180.0, lon)), max(-90.0, min(90.0, lat))


def _web_mercator_from_wgs84(lon: float, lat: float) -> tuple[float, float]:
    _check_lon_lat(lon, lat)
    if abs(lat) >= 90.0:
        raise CrsError("EPSG:3857 无法表示极点（纬度 ±90°）")
    x = _WEB_MERCATOR_RADIUS * math.radians(lon)
    y = _WEB_MERCATOR_RADIUS * math.log(math.tan(math.pi / 4.0 + math.radians(lat) / 2.0))
    return x, y


def _ensure_supported(srid: int) -> None:
    raise CrsError(
        f"不支持的 EPSG 坐标系: EPSG:{srid}；支持 EPSG:4326/4490/4610/4214/4269/4258、"
        "EPSG:3857、WGS84 UTM 32601-32660/32701-32760、CGCS2000 高斯-克吕格 4491-4554"
    )


def to_wgs84(x: object, y: object, srid: object) -> tuple[float, float]:
    """把源坐标系下的 ``(x, y)`` 转为 WGS84 ``(lng, lat)``（度）。

    ``x`` 为东坐标/经度，``y`` 为北坐标/纬度。未知 EPSG、非有限输入、地理坐标
    越界、投影坐标反算结果越界或明显超出投影定义域时抛 :class:`CrsError`。
    """

    easting = _finite_float(x, "x")
    northing = _finite_float(y, "y")
    code = parse_srid(srid)

    if code in GEOGRAPHIC_SRIDS:
        _check_lon_lat(easting, northing)
        return max(-180.0, min(180.0, easting)), max(-90.0, min(90.0, northing))

    if code == WEB_MERCATOR_SRID:
        return _web_mercator_to_wgs84(easting, northing)

    spec = _tm_spec(code)
    if spec is None:
        _ensure_supported(code)
        raise AssertionError("unreachable")  # pragma: no cover

    try:
        lon, lat = _tm_inverse(easting, northing, spec)
    except (OverflowError, ValueError, ZeroDivisionError) as exc:
        if isinstance(exc, CrsError):
            raise
        raise CrsError(
            f"EPSG:{code} 投影坐标反算失败（x={easting!r}, y={northing!r}）: {exc}"
        ) from exc
    lon = _normalize_lon(lon)
    if lon < -180.0 - _ANGLE_EPS or lon > 180.0 + _ANGLE_EPS:
        raise CrsError(f"EPSG:{code} 反算经度超出有效范围 [-180, 180]: {lon!r}")
    if lat < -90.0 - _ANGLE_EPS or lat > 90.0 + _ANGLE_EPS:
        raise CrsError(f"EPSG:{code} 反算纬度超出有效范围 [-90, 90]: {lat!r}")
    lon = max(-180.0, min(180.0, lon))
    lat = max(-90.0, min(90.0, lat))
    return lon, lat


def from_wgs84(lng: object, lat: object, srid: object) -> tuple[float, float]:
    """把 WGS84 ``(lng, lat)``（度）转为目标坐标系 ``(x, y)``。

    与 :func:`to_wgs84` 互逆，供数据导出与往返校验使用；不支持的 EPSG、非有限
    输入或越界经纬度抛 :class:`CrsError`。
    """

    lon = _finite_float(lng, "lng")
    latitude = _finite_float(lat, "lat")
    _check_lon_lat(lon, latitude)
    lon = max(-180.0, min(180.0, lon))
    latitude = max(-90.0, min(90.0, latitude))
    code = parse_srid(srid)

    if code in GEOGRAPHIC_SRIDS:
        return lon, latitude

    if code == WEB_MERCATOR_SRID:
        return _web_mercator_from_wgs84(lon, latitude)

    spec = _tm_spec(code)
    if spec is None:
        _ensure_supported(code)
        raise AssertionError("unreachable")  # pragma: no cover

    return _tm_forward(lon, latitude, spec)


# ---------------------------------------------------------------------------
# ECEF / Local ENU
# ---------------------------------------------------------------------------
def _geodetic_to_ecef(lng: float, lat: float, alt: float) -> tuple[float, float, float]:
    """WGS84 大地经纬度 + 椭球高 → ECEF（米）。"""

    lat_rad = math.radians(lat)
    lon_rad = math.radians(lng)
    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    sin_lon = math.sin(lon_rad)
    cos_lon = math.cos(lon_rad)
    prime_vertical = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    x = (prime_vertical + alt) * cos_lat * cos_lon
    y = (prime_vertical + alt) * cos_lat * sin_lon
    z = (prime_vertical * (1.0 - WGS84_E2) + alt) * sin_lat
    return x, y, z


def _ecef_to_geodetic(x: float, y: float, z: float) -> tuple[float, float, float]:
    """ECEF（米）→ WGS84 ``(lng, lat, alt)``（度/度/米）；迭代至机器精度。"""

    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        raise CrsError("ECEF 坐标非有限，无法换算为经纬度")
    p = math.hypot(x, y)
    if p < 1e-9:
        if abs(z) < 1e-9:
            raise CrsError("ECEF 坐标位于地心，无法确定经纬度")
        lat_deg = math.copysign(90.0, z)
        alt = abs(z) - WGS84_B
        return 0.0, lat_deg, alt

    lon_rad = math.atan2(y, x)
    lat_rad = math.atan2(z, p * (1.0 - WGS84_E2))
    for _ in range(15):
        sin_lat = math.sin(lat_rad)
        prime_vertical = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
        lat_next = math.atan2(z + WGS84_E2 * prime_vertical * sin_lat, p)
        if abs(lat_next - lat_rad) < 1e-15:
            lat_rad = lat_next
            break
        lat_rad = lat_next

    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    alt = p * cos_lat + z * sin_lat - WGS84_A * math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    lng_deg = math.degrees(lon_rad)
    lat_deg = math.degrees(lat_rad)
    if not (math.isfinite(lng_deg) and math.isfinite(lat_deg) and math.isfinite(alt)):
        raise CrsError("ECEF 换算经纬度得到非有限结果")
    return lng_deg, lat_deg, alt


class EnuProjector:
    """以给定 WGS84 地理锚点为原点的 Local ENU 投影器（单位米）。

    ``project(lng, lat, alt)`` 把 WGS84 大地坐标经 ECEF 换算为相对锚点的
    ``(east, north, up)``；``unproject(east, north, up)`` 为严格逆变换。
    glTF 场景的 ``+X=East, +Y=Up, -Z=North`` 由上层按 ``(east, up, -north)``
    映射，本类不改变 ENU 语义。
    """

    __slots__ = (
        "_origin_alt",
        "_origin_ecef",
        "_origin_lat",
        "_origin_lng",
        "_rot_east",
        "_rot_north",
        "_rot_up",
    )

    def __init__(
        self,
        origin_lng: object,
        origin_lat: object,
        origin_alt: object = 0.0,
    ) -> None:
        lng = _finite_float(origin_lng, "origin_lng")
        lat = _finite_float(origin_lat, "origin_lat")
        alt = _finite_float(origin_alt, "origin_alt")
        if lng < -180.0 or lng > 180.0:
            raise CrsError(f"ENU 原点经度超出有效范围 [-180, 180]: {origin_lng!r}")
        if lat < -90.0 or lat > 90.0:
            raise CrsError(f"ENU 原点纬度超出有效范围 [-90, 90]: {origin_lat!r}")

        lat_rad = math.radians(lat)
        lon_rad = math.radians(lng)
        sin_lat = math.sin(lat_rad)
        cos_lat = math.cos(lat_rad)
        sin_lon = math.sin(lon_rad)
        cos_lon = math.cos(lon_rad)

        self._origin_lng = lng
        self._origin_lat = lat
        self._origin_alt = alt
        self._origin_ecef = _geodetic_to_ecef(lng, lat, alt)
        # 行向量：ECEF 差向量在 E/N/U 三轴上的投影（与 model3d 的定位矩阵一致）。
        self._rot_east = (-sin_lon, cos_lon, 0.0)
        self._rot_north = (-sin_lat * cos_lon, -sin_lat * sin_lon, cos_lat)
        self._rot_up = (cos_lat * cos_lon, cos_lat * sin_lon, sin_lat)

    @property
    def origin_lng(self) -> float:
        return self._origin_lng

    @property
    def origin_lat(self) -> float:
        return self._origin_lat

    @property
    def origin_alt(self) -> float:
        return self._origin_alt

    def __repr__(self) -> str:
        return (
            f"EnuProjector(origin_lng={self._origin_lng!r}, "
            f"origin_lat={self._origin_lat!r}, origin_alt={self._origin_alt!r})"
        )

    def project(self, lng: object, lat: object, alt: object = 0.0) -> tuple[float, float, float]:
        """WGS84 ``(lng, lat, alt)`` → 相对锚点的 ``(east, north, up)``（米）。"""

        lon = _finite_float(lng, "lng")
        latitude = _finite_float(lat, "lat")
        altitude = _finite_float(alt, "alt")
        if lon < -180.0 or lon > 180.0:
            raise CrsError(f"经度超出有效范围 [-180, 180]: {lng!r}")
        if latitude < -90.0 or latitude > 90.0:
            raise CrsError(f"纬度超出有效范围 [-90, 90]: {lat!r}")

        x, y, z = _geodetic_to_ecef(lon, latitude, altitude)
        dx = x - self._origin_ecef[0]
        dy = y - self._origin_ecef[1]
        dz = z - self._origin_ecef[2]
        east = self._rot_east[0] * dx + self._rot_east[1] * dy + self._rot_east[2] * dz
        north = self._rot_north[0] * dx + self._rot_north[1] * dy + self._rot_north[2] * dz
        up = self._rot_up[0] * dx + self._rot_up[1] * dy + self._rot_up[2] * dz
        if not (math.isfinite(east) and math.isfinite(north) and math.isfinite(up)):
            raise CrsError("ENU 投影结果非有限（输入数值过大）")
        return east, north, up

    def unproject(
        self, east: object, north: object, up: object = 0.0
    ) -> tuple[float, float, float]:
        """相对锚点的 ``(east, north, up)``（米）→ WGS84 ``(lng, lat, alt)``。"""

        e = _finite_float(east, "east")
        n = _finite_float(north, "north")
        u = _finite_float(up, "up")
        ox, oy, oz = self._origin_ecef
        re = self._rot_east
        rn = self._rot_north
        ru = self._rot_up
        x = ox + e * re[0] + n * rn[0] + u * ru[0]
        y = oy + e * re[1] + n * rn[1] + u * ru[1]
        z = oz + e * re[2] + n * rn[2] + u * ru[2]
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            raise CrsError("ENU 反投影结果非有限（ENU 坐标数值过大）")
        lng, lat, alt = _ecef_to_geodetic(x, y, z)
        if lng < -180.0 or lng > 180.0 or lat < -90.0 or lat > 90.0:
            raise CrsError("ENU 反投影得到的经纬度超出有效范围")
        return lng, lat, alt


def enu_bbox_to_wgs84(
    projector: EnuProjector,
    min_east: object,
    max_east: object,
    min_north: object,
    max_north: object,
    min_up: object,
    max_up: object,
) -> tuple[float, float, float, float]:
    """把 Local ENU 包围盒换算为 WGS84 ``(west, south, east, north)``。

    将 8 个角点反投影后取经纬度极值；适用于场地级小范围（忽略大范围经纬线
    弯曲）。若包围盒跨越 ±180° 经线，按投影器原点经度展开后再规约，返回
    ``west > east`` 的环绕区间。参数非法或逆投影失败抛 :class:`CrsError`。
    """

    if not isinstance(projector, EnuProjector):
        raise CrsError("enu_bbox_to_wgs84 的 projector 必须是 EnuProjector 实例")
    e_min = _finite_float(min_east, "min_east")
    e_max = _finite_float(max_east, "max_east")
    n_min = _finite_float(min_north, "min_north")
    n_max = _finite_float(max_north, "max_north")
    u_min = _finite_float(min_up, "min_up")
    u_max = _finite_float(max_up, "max_up")
    if e_min > e_max:
        raise CrsError("ENU 包围盒非法: min_east 不能大于 max_east")
    if n_min > n_max:
        raise CrsError("ENU 包围盒非法: min_north 不能大于 max_north")
    if u_min > u_max:
        raise CrsError("ENU 包围盒非法: min_up 不能大于 max_up")

    lngs: list[float] = []
    lats: list[float] = []
    for east in (e_min, e_max):
        for north in (n_min, n_max):
            for up in (u_min, u_max):
                lng, lat, _ = projector.unproject(east, north, up)
                lngs.append(lng)
                lats.append(lat)

    origin_lng = projector.origin_lng
    unwrapped = [origin_lng + ((lng - origin_lng + 180.0) % 360.0 - 180.0) for lng in lngs]
    west = _normalize_lon(min(unwrapped))
    east = _normalize_lon(max(unwrapped))
    return west, min(lats), east, max(lats)
