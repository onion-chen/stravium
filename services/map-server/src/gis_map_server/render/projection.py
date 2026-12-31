"""Web Mercator 投影换算与 WMS 1.3.0 BBOX 轴序解析。

本模块只依赖 Python 标准库，供路由层与地图渲染层直接调用：

* 瓦片坐标校验、XYZ 瓦片边界框与分辨率换算（EPSG:3857）；
* WMS 1.3.0 BBOX 解析：EPSG:4326 按“纬度在前、经度在后”的轴序输入，模块内部统一
  输出 ``BBox(minx=最小经度, miny=最小纬度, maxx=最大经度, maxy=最大纬度)``；
* 经纬度（EPSG:4326）与 Web Mercator（EPSG:3857）的球面互转。

设计约定：

* 非法输入一律抛出 :class:`ProjectionError` 的对应子类，不返回哨兵值、不静默纠错；
* ``bool`` 虽然是 ``int`` 的子类，但在瓦片坐标与缩放级别中一律视为非法整数；
* WMS BBOX 的边界值允许 ``1e-6`` 的浮点容差，容差内的值会夹回合法边界，超出容差
  则视为越界。
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Final

__all__ = [
    "GLOBAL_MAX_ZOOM",
    "TILE_SIZE",
    "WEB_MERCATOR_HALF_WORLD",
    "BBox",
    "InvalidBBoxError",
    "ProjectionError",
    "TileOutOfRangeError",
    "UnsupportedCRSError",
    "lonlat_to_mercator",
    "mercator_to_lonlat",
    "normalize_crs",
    "parse_wms_bbox",
    "parse_wms_bbox_for_feature_info",
    "tile_resolution",
    "validate_tile_coords",
    "xyz_to_bbox",
]

# Web Mercator 在 x、y 方向上的半轴长度（米），即 EPSG:3857 的坐标边界。
WEB_MERCATOR_HALF_WORLD: Final[float] = 20037508.342789244
# 单个瓦片在像素坐标系中的边长。
TILE_SIZE: Final[int] = 256
# 全局允许的最大瓦片缩放级别。
GLOBAL_MAX_ZOOM: Final[int] = 20

# WGS84 长半轴 / Web Mercator 球面半径（米）。
_EARTH_RADIUS: Final[float] = 6378137.0
# Web Mercator 可表示的纬度极值 atan(sinh(pi))，约 85.05112878 度。
_MAX_MERCATOR_LAT: Final[float] = 85.0511287798066
# WMS BBOX 边界允许的浮点容差；超出容差即视为越界，容差内的值夹回边界。
_BBOX_TOLERANCE: Final[float] = 1e-6
_SUPPORTED_CRS: Final[frozenset[str]] = frozenset({"EPSG:3857", "EPSG:4326"})
# WMS 数值的 ASCII 十进制写法：允许正负号、小数与科学计数法，拒绝 NaN/Inf、下划线等。
_NUMBER_RE: Final[re.Pattern[str]] = re.compile(
    r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII
)


class ProjectionError(ValueError):
    """投影、瓦片坐标或 BBOX 参数非法的基类异常。"""


class TileOutOfRangeError(ProjectionError):
    """瓦片缩放级别、x/y 坐标或图层缩放范围非法时抛出。"""


class UnsupportedCRSError(ProjectionError):
    """坐标系不是受支持的 EPSG:3857 或 EPSG:4326 时抛出。"""


class InvalidBBoxError(ProjectionError):
    """WMS BBOX 字符串格式错误、数值非法、越界、退化或反转时抛出。"""


@dataclass(frozen=True, slots=True)
class BBox:
    """轴对齐的矩形边界框，字段统一按 ``(minx, miny, maxx, maxy)`` 排列。

    这是一个不可变的值对象：``xyz_to_bbox`` 与 ``parse_wms_bbox`` 负责保证其有效
    （有限值、``minx < maxx``、``miny < maxy``、位于对应坐标系范围内），直接构造时
    由调用方自行保证。
    """

    minx: float
    miny: float
    maxx: float
    maxy: float

    @property
    def width(self) -> float:
        """返回 x 方向跨度 ``maxx - minx``。"""
        return self.maxx - self.minx

    @property
    def height(self) -> float:
        """返回 y 方向跨度 ``maxy - miny``。"""
        return self.maxy - self.miny

    @property
    def center(self) -> tuple[float, float]:
        """返回矩形中心点 ``((minx + maxx) / 2, (miny + maxy) / 2)``。"""
        return ((self.minx + self.maxx) / 2.0, (self.miny + self.maxy) / 2.0)

    def as_tuple(self) -> tuple[float, float, float, float]:
        """按 ``(minx, miny, maxx, maxy)`` 返回四元组。"""
        return (self.minx, self.miny, self.maxx, self.maxy)


def _describe(value: object) -> str:
    """返回适合放进异常消息的值描述，避免对极端大整数做超长十进制转换。"""
    if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > 128:
        return f"<大整数，bit_length={value.bit_length()}>"
    return repr(value)


def _validate_zoom_bounds(min_zoom: int, max_zoom: int) -> None:
    """校验图层缩放范围配置本身合法：两个整数均在 [0, GLOBAL_MAX_ZOOM] 内且不反转。"""
    for label, value in (("min_zoom", min_zoom), ("max_zoom", max_zoom)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TileOutOfRangeError(
                f"{label} 必须为整数，实际为 {_describe(value)}（{type(value).__name__}）"
            )
        if not 0 <= value <= GLOBAL_MAX_ZOOM:
            raise TileOutOfRangeError(
                f"{label} 必须在 [0, {GLOBAL_MAX_ZOOM}] 内，实际为 {_describe(value)}"
            )
    if min_zoom > max_zoom:
        raise TileOutOfRangeError(
            f"min_zoom 不能大于 max_zoom：min_zoom={min_zoom}, max_zoom={max_zoom}"
        )


def _validate_global_zoom(z: int) -> None:
    """校验缩放级别 z 是 [0, GLOBAL_MAX_ZOOM] 内的整数（拒绝 bool 与浮点数）。"""
    if isinstance(z, bool) or not isinstance(z, int):
        raise TileOutOfRangeError(
            f"瓦片缩放级别 z 必须为整数，实际为 {_describe(z)}（{type(z).__name__}）"
        )
    if not 0 <= z <= GLOBAL_MAX_ZOOM:
        raise TileOutOfRangeError(
            f"瓦片缩放级别 z={_describe(z)} 越界：允许范围 [0, {GLOBAL_MAX_ZOOM}]"
        )


def validate_tile_coords(
    z: int,
    x: int,
    y: int,
    *,
    min_zoom: int = 0,
    max_zoom: int = GLOBAL_MAX_ZOOM,
) -> None:
    """校验 XYZ 瓦片坐标 ``(z, x, y)`` 是否合法，合法时返回 ``None``。

    校验规则：

    * ``min_zoom`` 与 ``max_zoom`` 自身必须是 [0, GLOBAL_MAX_ZOOM] 内的整数，且
      ``min_zoom <= max_zoom``；
    * ``z`` 必须是 [0, GLOBAL_MAX_ZOOM] 与 [min_zoom, max_zoom] 交集中的整数；
    * ``x``、``y`` 必须是 [0, 2**z - 1] 内的整数。

    ``bool`` 虽继承自 ``int``，但一律按非法整数处理；浮点数（即使数学上是整数）也
    非法。任何不满足上述条件的情况（含非法图层范围配置）都抛
    :class:`TileOutOfRangeError`，消息中给出出错的字段、实际值与允许范围。
    """
    _validate_zoom_bounds(min_zoom, max_zoom)
    _validate_global_zoom(z)
    if z < min_zoom or z > max_zoom:
        raise TileOutOfRangeError(
            f"瓦片缩放级别 z={z} 不在当前图层允许范围 [{min_zoom}, {max_zoom}] 内"
        )
    # z 已被限制在 [0, 20]，此处位运算不会产生巨大整数；x/y 仅做比较，不参与移位。
    limit = 1 << z
    for axis, value in (("x", x), ("y", y)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TileOutOfRangeError(
                f"瓦片坐标 {axis} 必须为整数，实际为 {_describe(value)}（{type(value).__name__}）"
            )
        if not 0 <= value < limit:
            raise TileOutOfRangeError(
                f"瓦片坐标 {axis}={_describe(value)} 越界：z={z} 时允许范围 [0, {limit - 1}]"
            )


def xyz_to_bbox(z: int, x: int, y: int) -> BBox:
    """把 XYZ 瓦片坐标换算为 Web Mercator（EPSG:3857）边界框，单位为米。

    瓦片网格以左上角 ``(-HALF_WORLD, +HALF_WORLD)`` 为原点，x 向东递增、y 向南递增；
    z 级共有 ``2**z × 2**z`` 个瓦片，单个跨度 ``span = 2 * HALF_WORLD / 2**z``，其中
    ``HALF_WORLD = WEB_MERCATOR_HALF_WORLD``。z=0 的唯一边界框精确覆盖
    ``[-HALF_WORLD, -HALF_WORLD, HALF_WORLD, HALF_WORLD]``。

    四条边都取自同一条网格线公式（``-HALF_WORLD + k * span`` 或
    ``HALF_WORLD - k * span``）：相邻瓦片共享的边由同一个整数 k 算出，浮点结果逐位
    相同，因此左右、上下瓦片可以精确拼接，不漏缝也不重叠。代价是单个瓦片的
    ``width``/``height`` 相对 ``span`` 可能有至多几个 ulp 的舍入误差（z≤20 时远小于
    1e-6 米）。

    参数先交给 :func:`validate_tile_coords` 校验，非法时抛 :class:`TileOutOfRangeError`。
    """
    validate_tile_coords(z, x, y)
    world = 2.0 * WEB_MERCATOR_HALF_WORLD
    span = world / (1 << z)
    minx = -WEB_MERCATOR_HALF_WORLD + x * span
    maxx = -WEB_MERCATOR_HALF_WORLD + (x + 1) * span
    maxy = WEB_MERCATOR_HALF_WORLD - y * span
    miny = WEB_MERCATOR_HALF_WORLD - (y + 1) * span
    return BBox(minx=minx, miny=miny, maxx=maxx, maxy=maxy)


def tile_resolution(z: int) -> float:
    """返回 z 级 Web Mercator 瓦片的地面分辨率，单位米/像素。

    公式为 ``(2 * WEB_MERCATOR_HALF_WORLD) / (TILE_SIZE * 2**z)``；z=0 时约为
    156543.033928 米/像素，z 每增加一级分辨率减半。z 必须是
    [0, GLOBAL_MAX_ZOOM] 内的整数（不接受 bool 或浮点数），否则抛
    :class:`TileOutOfRangeError`。
    """
    _validate_global_zoom(z)
    return (2.0 * WEB_MERCATOR_HALF_WORLD) / (TILE_SIZE * (1 << z))


def normalize_crs(raw: str) -> str:
    """规范化 WMS 的 CRS 字符串，仅接受 EPSG:3857 与 EPSG:4326。

    比较时忽略首尾空白与大小写（例如 ``" epsg:4326 "`` → ``"EPSG:4326"``），并返回
    规范大写形式。其他任何值（包括 ``None`` 等非字符串、空串、``EPSG:900913``、
    ``CRS:84``、带多余空格的 ``"EPSG: 4326"``）都抛 :class:`UnsupportedCRSError`。
    """
    if not isinstance(raw, str):
        raise UnsupportedCRSError(f"不支持的 CRS：{_describe(raw)}，仅支持 EPSG:3857 与 EPSG:4326")
    normalized = raw.strip().upper()
    if normalized not in _SUPPORTED_CRS:
        raise UnsupportedCRSError(f"不支持的 CRS：{raw!r}，仅支持 EPSG:3857 与 EPSG:4326")
    return normalized


def _parse_bbox_values(raw: str) -> tuple[float, float, float, float]:
    """把 BBOX 原始字符串解析成 4 个有限浮点数，保持输入顺序。"""
    if not isinstance(raw, str):
        raise InvalidBBoxError(f"BBOX 必须为逗号分隔的字符串，实际为 {_describe(raw)}")
    tokens = [token.strip() for token in raw.split(",")]
    if len(tokens) != 4:
        raise InvalidBBoxError(
            f"BBOX 必须恰好包含 4 个以逗号分隔的数值，实际得到 {len(tokens)} 项：{raw!r}"
        )
    values: list[float] = []
    for index, token in enumerate(tokens, start=1):
        if not token or _NUMBER_RE.fullmatch(token) is None:
            raise InvalidBBoxError(
                f"BBOX 第 {index} 项不是合法的有限数值：{token!r}（BBOX={raw!r}）"
            )
        try:
            value = float(token)
        except (ValueError, OverflowError) as exc:
            raise InvalidBBoxError(
                f"BBOX 第 {index} 项无法解析为浮点数：{token!r}（BBOX={raw!r}）"
            ) from exc
        if not math.isfinite(value):
            raise InvalidBBoxError(
                f"BBOX 第 {index} 项必须为有限浮点数（不允许 NaN/Inf）：{token!r}"
            )
        values.append(value)
    return values[0], values[1], values[2], values[3]


def _clamp_to_range(value: float, minimum: float, maximum: float, label: str) -> float:
    """校验数值在 [minimum, maximum] 的容差范围内，并夹回该闭区间。"""
    if value < minimum - _BBOX_TOLERANCE or value > maximum + _BBOX_TOLERANCE:
        raise InvalidBBoxError(f"{label} 的值 {value!r} 超出允许范围 [{minimum}, {maximum}]")
    return min(max(value, minimum), maximum)


def parse_wms_bbox(raw: str, crs: str) -> BBox:
    """解析 WMS 1.3.0 的 BBOX 参数，并统一为内部 ``(minx, miny, maxx, maxy)`` 轴序。

    WMS 1.3.0 按 CRS 的官方轴序解释 BBOX：

    * ``EPSG:4326``：输入顺序是 ``(miny, minx, maxy, maxx)``，即纬度在前、经度在后
      （例如全球范围写成 ``"-90,-180,90,180"``，而不是常见的经度在前）；
    * ``EPSG:3857``：输入顺序是 ``(minx, miny, maxx, maxy)``。

    返回的 :class:`BBox` 始终以 x/经度在前、y/纬度在后，即 ``minx``/``maxx`` 是经度
    或墨卡托 x，``miny``/``maxy`` 是纬度或墨卡托 y。

    ``raw`` 必须恰好是 4 个逗号分隔的有限十进制数：允许各项首尾空白、正负号、
    小数与科学计数法；拒绝 NaN、Inf、空值、缺项、多项、非数字、下划线等写法。

    校验与归一化规则：

    * 先规范化 ``crs``，只接受 ``EPSG:3857``/``EPSG:4326``，否则抛
      :class:`UnsupportedCRSError`（即使 ``raw`` 同时非法，也先报 CRS 错误）；
    * EPSG:4326 的经度 ∈ [-180, 180]、纬度 ∈ [-90, 90]；EPSG:3857 的 x、y ∈
      [-HALF_WORLD, HALF_WORLD]；边界允许 ``1e-6`` 的浮点容差，容差内的值夹回
      边界，超出容差抛 :class:`InvalidBBoxError`；
    * 夹回边界后必须满足 ``minx < maxx`` 且 ``miny < maxy``；相等（退化）或反转
      （最小值大于最大值）均抛 :class:`InvalidBBoxError`。

    所有 BBOX 格式、数值、范围与顺序错误统一抛 :class:`InvalidBBoxError`；它是
    :class:`ProjectionError` 与 ``ValueError`` 的子类。
    """
    normalized_crs = normalize_crs(crs)
    first, second, third, fourth = _parse_bbox_values(raw)

    if normalized_crs == "EPSG:4326":
        # WMS 1.3.0 的 EPSG:4326 轴序：纬度在前、经度在后。
        minx, miny, maxx, maxy = second, first, fourth, third
        minx = _clamp_to_range(minx, -180.0, 180.0, "经度 minx")
        maxx = _clamp_to_range(maxx, -180.0, 180.0, "经度 maxx")
        miny = _clamp_to_range(miny, -90.0, 90.0, "纬度 miny")
        maxy = _clamp_to_range(maxy, -90.0, 90.0, "纬度 maxy")
    else:  # EPSG:3857：x/y 顺序与内部轴序一致。
        half = WEB_MERCATOR_HALF_WORLD
        minx, miny, maxx, maxy = first, second, third, fourth
        minx = _clamp_to_range(minx, -half, half, "x minx")
        maxx = _clamp_to_range(maxx, -half, half, "x maxx")
        miny = _clamp_to_range(miny, -half, half, "y miny")
        maxy = _clamp_to_range(maxy, -half, half, "y maxy")

    # 先夹回再判序，确保返回的 BBox 不会退化（例如两端都略超界、夹回后相等）。
    if not minx < maxx:
        raise InvalidBBoxError(
            f"BBOX 的 x/经度方向无效：要求 minx < maxx，实际 minx={minx!r}, maxx={maxx!r}"
        )
    if not miny < maxy:
        raise InvalidBBoxError(
            f"BBOX 的 y/纬度方向无效：要求 miny < maxy，实际 miny={miny!r}, maxy={maxy!r}"
        )
    return BBox(minx=minx, miny=miny, maxx=maxx, maxy=maxy)


def parse_wms_bbox_for_feature_info(raw: str, crs: str) -> BBox:
    """解析 GetFeatureInfo 的 BBOX（WMS 1.3.0 轴序），允许 EPSG:4326 超出常规经纬度范围。

    与严格版 :func:`parse_wms_bbox` 的差异：

    * ``EPSG:3857`` 仍完全复用严格校验（范围、容差、轴序不变）；
    * ``EPSG:4326`` 输入仍为 ``(lat_min, lon_min, lat_max, lon_max)``，但不再把
      经度限制在 [-180, 180] 或纬度限制在 [-90, 90]，仅校验数值有限、四个值、
      非退化/非反转。跨世界平铺的 BBOX（如 ``-383.5..383.5``）因此可通过；
      调用方按请求像素算出目标点后，将经度环绕归一化到 [-180, 180]，并在目标
      纬度超出 [-90, 90] 时返回空结果；严格 GetMap 不经过本函数。

    非法数值、数量、CRS、退化或反转仍分别抛 :class:`InvalidBBoxError` /
    :class:`UnsupportedCRSError`。
    """

    normalized_crs = normalize_crs(crs)
    if normalized_crs != "EPSG:4326":
        return parse_wms_bbox(raw, normalized_crs)
    first, second, third, fourth = _parse_bbox_values(raw)
    # 与 1.3.0 相同：输入为 (lat_min, lon_min, lat_max, lon_max)。
    minx, miny, maxx, maxy = second, first, fourth, third
    if not minx < maxx:
        raise InvalidBBoxError(
            f"BBOX 的 x/经度方向无效：要求 minx < maxx，实际 minx={minx!r}, maxx={maxx!r}"
        )
    if not miny < maxy:
        raise InvalidBBoxError(
            f"BBOX 的 y/纬度方向无效：要求 miny < maxy，实际 miny={miny!r}, maxy={maxy!r}"
        )
    return BBox(minx=minx, miny=miny, maxx=maxx, maxy=maxy)


def _coerce_finite(value: object, label: str) -> float:
    """把输入转成有限浮点数；bool、非数值、NaN/Inf 以及溢出的大整数均拒绝。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProjectionError(
            f"{label} 必须为有限数值，实际为 {_describe(value)}（{type(value).__name__}）"
        )
    try:
        result = float(value)
    except OverflowError as exc:
        raise ProjectionError(f"{label} 超出可表示的浮点范围：{_describe(value)}") from exc
    if not math.isfinite(result):
        raise ProjectionError(
            f"{label} 必须为有限数值（不允许 NaN/Inf），实际为 {_describe(value)}"
        )
    return result


def lonlat_to_mercator(lon: float, lat: float) -> tuple[float, float]:
    """把 WGS84 经纬度（度）换算成 Web Mercator 平面坐标 ``(x, y)``（米）。

    使用标准球面 Web Mercator（EPSG:3857）公式，球面半径 ``R = 6378137`` 米::

        x = R * radians(lon)
        y = R * ln(tan(pi / 4 + radians(lat) / 2))

    输入契约：

    * ``lon`` 必须是 [-180, 180] 内的有限数值，``lat`` 必须是 [-90, 90] 内的有限
      数值（int 或 float，bool 不算数值）；越界、NaN/Inf、非数值均抛
      :class:`ProjectionError`；
    * 纬度落在墨卡托极限（``atan(sinh(pi)) ≈ 85.0511287798066°``，即常说的
      ±85.05112878°）之外但在 [-90, 90] 内时，会被夹到该极限，因此 ``lat=±90``
      合法并映射到 ``y=±WEB_MERCATOR_HALF_WORLD``，不会发散为无穷大；
    * 输出保证位于 ``[-WEB_MERCATOR_HALF_WORLD, WEB_MERCATOR_HALF_WORLD]`` 内。

    对满足 ``|lat| <= 85.0511287798066`` 的合法输入，与 :func:`mercator_to_lonlat`
    互为逆变换，误差在浮点精度内（约 1e-9 度）；``lat=0`` 时 y 显式取 0，避免
    ``tan(pi/4)`` 的舍入带来约 1e-9 米的漂移。
    """
    lon_value = _coerce_finite(lon, "经度 lon")
    lat_value = _coerce_finite(lat, "纬度 lat")
    if not -180.0 <= lon_value <= 180.0:
        raise ProjectionError(f"经度 lon 必须在 [-180, 180] 内，实际为 {lon_value!r}")
    if not -90.0 <= lat_value <= 90.0:
        raise ProjectionError(f"纬度 lat 必须在 [-90, 90] 内，实际为 {lat_value!r}")

    clamped_lat = max(-_MAX_MERCATOR_LAT, min(_MAX_MERCATOR_LAT, lat_value))
    x = _EARTH_RADIUS * math.radians(lon_value)
    if clamped_lat == 0.0:
        y = 0.0
    else:
        y = _EARTH_RADIUS * math.log(math.tan(math.pi / 4.0 + math.radians(clamped_lat) / 2.0))
    half = WEB_MERCATOR_HALF_WORLD
    return (min(max(x, -half), half), min(max(y, -half), half))


def mercator_to_lonlat(x: float, y: float) -> tuple[float, float]:
    """把 Web Mercator 平面坐标 ``(x, y)``（米）换算成 WGS84 经纬度（度）。

    使用标准球面 Web Mercator（EPSG:3857）逆变换，球面半径 ``R = 6378137`` 米::

        lon = degrees(x / R)
        lat = degrees(2 * atan(exp(y / R)) - pi / 2)

    输入契约：

    * ``x``、``y`` 必须是 [-WEB_MERCATOR_HALF_WORLD, WEB_MERCATOR_HALF_WORLD] 内的
      有限数值（含端点，int 或 float，bool 不算数值）；越界、NaN/Inf、非数值均抛
      :class:`ProjectionError`；
    * 输出经度保证在 [-180, 180] 内，纬度在 [-90, 90] 内；``y=±HALF_WORLD`` 对应
      约 ±85.05112878°。

    在合法输入范围内与 :func:`lonlat_to_mercator` 互为逆变换（误差约 1e-9 米/度，
    即浮点精度量级）。
    """
    x_value = _coerce_finite(x, "Web Mercator x")
    y_value = _coerce_finite(y, "Web Mercator y")
    half = WEB_MERCATOR_HALF_WORLD
    if not -half <= x_value <= half:
        raise ProjectionError(f"Web Mercator x 必须在 [{-half}, {half}] 内，实际为 {x_value!r}")
    if not -half <= y_value <= half:
        raise ProjectionError(f"Web Mercator y 必须在 [{-half}, {half}] 内，实际为 {y_value!r}")

    lon = math.degrees(x_value / _EARTH_RADIUS)
    lat = math.degrees(2.0 * math.atan(math.exp(y_value / _EARTH_RADIUS)) - math.pi / 2.0)
    return (min(max(lon, -180.0), 180.0), min(max(lat, -90.0), 90.0))
