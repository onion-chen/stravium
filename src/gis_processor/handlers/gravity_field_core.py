"""``ingest_gravity_field`` 的纯实现核心：格式解析、规则网格归一化与清单构建。

本模块不访问对象存储、不启动子进程（GeoTIFF 解析由调用方注入 ``run_gdal`` 回调），
所有函数只依赖标准库；``netCDF4`` 仅在解析 HDF5/NetCDF-4 时按需导入。

支持的输入与语义
================

- **NetCDF classic（CDF-1 / CDF-2 / CDF-5，纯 Python 解析）**：``parse_netcdf`` 先读
  魔数；``CDF\\x01/\\x02/\\x05`` 一律走内置解析器（即使环境装有 ``netCDF4`` 也不改变
  行为，避免截断/畸形文件被宽松读取掩盖），``\\x89HDF`` 走可选 ``netCDF4`` 路径，
  未安装时给出明确的中文 ``GravityFieldError``。
  读取根组全部变量；按名称/``standard_name``/``units`` 识别一维经纬度坐标变量（也支持
  可分离的二维 ``lat(lat,lon)``/``lon(lat,lon)`` 规则坐标），按名称优先级选择数据变量
  （``gravity_anomaly`` > ``gravity`` > ``anomaly`` > ``geoid`` > ``height`` > ``field``
  > ``value`` > ``data`` > ``disturbance`` > ``undulation`` > 其它），多个候选时选分数
  最高者（同分取文件顺序第一个）并写 warning；维度布局支持 ``(lat,lon)``、
  ``(time,lat,lon)``、``(time,lev,lat,lon)`` 及任意轴顺序（lat/lon 轴由维度名定位）；
  除 time 外的额外维度一律取索引 0 并写 warning；time 维度（按名称或 unlimited 维度
  识别）逐索引生成历元。应用 ``_FillValue`` / ``missing_value`` / 默认 float 填充值、
  ``scale_factor`` / ``add_offset``（先按 ``valid_range``/``valid_min``/``valid_max``
  屏蔽再缩放）与 NaN；时间变量按 ``units="<unit> since <ref>"`` 转为 ISO-8601 字符串，
  非标准日历或缺失单位时保留数值字符串 / ``None``。经典解析器不支持 STREAMING 记录数、
  不读取子组。
- **NetCDF-4 / HDF5（``.nc4`` 或 HDF5 魔数的 ``.nc``）**：需要可选依赖 ``netCDF4``
  （``netCDF4>=1.7``）。读取根组，利用 netCDF4 的自动 mask/scale；失败或缺失时抛出
  说明性错误，不崩溃。``.nc4`` 扩展名不影响魔数判定。
- **GeoTIFF（``.tif/.tiff``，需 GDAL）**：``gdalinfo -json`` 校验地理配准（必须有
  ``geoTransform`` 与 CRS，否则报错）；EPSG:4326 且北向上、无旋转的源用
  ``gdal_translate -of ENVI -ot Float32 -co INTERLEAVE=BSQ`` 无损取原始值，其它情况
  ``gdalwarp -t_srs EPSG:4326 -of ENVI -ot Float32 -co INTERLEAVE=BSQ -r bilinear``
  重投影/重采样；ENVI BSQ 原始小端 float32 按波段读取，**每个波段一个历元**，
  ``timeVarying = bandCount > 1``；波段描述若为 ISO 日期则作为 ``time``，否则作为
  ``label``。掩膜所有源/输出 ``noDataValue`` 与 NaN/Inf；bbox 取输出栅格
  ``wgs84Extent``（像素边缘范围）。不保留波段比例/偏移等额外元数据。
- **球谐系数 ``.gfc`` / ``.shc``**：ICGEM 风格文本，头部键值直到 ``end_of_head``
  （或首个数据行），静态系数行 ``gfc`` / ``model`` / ``shc`` 或裸 ``l m C S``；
  ``gfct`` / ``trnd`` / ``acos`` / ``asin`` 行仅校验后忽略并写 warning（**不合成时变
  球谐场**）。支持 ``norm`` 为 ``fully_normalized``（默认）/``unnormalized`` /
  ``schmidt_semi_normalized``（自动换算到完全归一化）。默认合成 181×91 全球 2° 网格
  （经度 -180..180、纬度 90..-90，均为格点坐标），在球面 r=R 处按标准重力异常公式
  ``Δg = GM/R² · Σ_{l=2..L} (l-1) · Σ_m (C̄_lm cos mλ + S̄_lm sin mλ) · P̄_lm(sin φ)``
  计算并乘 ``1e5`` 转为 mGal；``l=0/1`` 项忽略。默认 ``GM=3.986004415e14``、
  ``R=6378136.3``，头部缺失时使用默认值并写 warning；最大阶数上限 120（超出截断并写
  warning）。``max_degree < 2``、无静态系数、``l>max_degree``、重复/非有限系数等均报错。
  单位 ``mGal``、``fieldType=quantity="gravity_anomaly"``、静态单历元。
- **CSV**：支持两种规则网格形态：
  (a) 长表 ``lon,lat,value``（可选 ``time``/``epoch`` 列、可选 ``z``/``depth`` 层，
  取最接近 0 的层）；(b) 矩阵形态：首行 ``lat\\lon,lon1,lon2,...``，首列纬度，单元格为
  值（空/``nan``/``NA``/``null`` → NaN）。支持 ``#``/``%`` 注释元数据
  （``unit``/``quantity``/``fieldType``/``time``/``label``，形如 ``# unit: mGal``）、
  带引号字段、``;``/Tab 分隔、无表头的 3 列长表。经/纬度必须严格单调且等间距；重复点
  报错；缺失组合/单元格填 NaN 并写 warning；多历元按 time 首次出现顺序输出。
- **JSON**：支持 (1) ``{grid:{width,height,bbox|lon,lat,...}, epochs:[{time,label,values|data}]}``
  （也允许顶层 ``values`` 单历元、顶层 ``width``/``height``/``bbox``）；(2)
  ``{lon:[...],lat:[...],values:[...]}``；(3) ``{variables:{lon:...,lat:...,time:...,
  gravity:...}}``；(4) 记录列表或 ``{records|points|rows:[{lon,lat,value,time?,...}]}``。
  ``values`` 可为扁平 ``width*height`` 或嵌套 ``[height][width]``；``grid`` 可用
  ``bbox=[minLon,minLat,maxLon,maxLat]`` 或 ``lonMin/lonMax/latMin/latMax``；支持
  ``rowOrder``/``ordering``/``layout``（``north_to_south`` 默认、``south_to_north``）
  与 ``lonOrder``/``columnOrder``（``ascending`` 默认、``descending``）翻转输入。
  也可用 ``lon``/``lat`` 数组（须规则）代替 bbox；长度/结构不符报错。``null`` → NaN。
- **ZIP**：安全解包后按格式优先级 ``.nc/.nc4`` > ``.tif/.tiff`` > ``.gfc/.shc`` >
  ``.csv`` > ``.json`` 选定数据格式（不同格式并存时低优先级文件被忽略并写 warning）；
  非 CSV/JSON 格式要求该优先级组恰好一个数据文件（多个则报"不明确"）；CSV/JSON 可含
  多个数据文件（按自然序排序，每个文件作为一个或多个历元，要求网格/单位/物理量一致；
  文件名主干为 ISO 日期时用作缺省 ``time``）。名为 ``metadata``/``meta``/``manifest``/
  ``info``/``index`` 的 ``.json`` 作为可选元数据（``unit``/``quantity``/``fieldType``/
  ``time``/``label``），仅在数据文件未显式给出对应元数据时生效；数据文件自身元数据优先。

统一输出
========

- 帧：``frames/{index:04d}.f32``，小端 IEEE-754 float32，行优先（经度变化最快），
  行按纬度从北到南，列按经度升序；长度 ``width*height*4``。非有限值输出 NaN；全部为
  NaN 的历元报错；值域按 float32 舍入后的有限值统计。
- ``bbox`` 一律 ``[minLon, minLat, maxLon, maxLat]``；除 GeoTIFF 为像素边缘范围外，
  其余格式为坐标数组的最小/最大值（格点范围）。
- ``manifest.json``（``schemaVersion="1.0"``）字段：``schemaVersion``、``kind``、
  ``datasetId``、``generatedBy``、``sourceKey``、``sourceFormat``、可选
  ``sourceContainer``/``sourceFile``、``fieldType``、``quantity``、``unit``、
  ``timeVarying``、``frameCount``、``framePattern``、``dataType``、``byteOrder``、
  ``rowOrder``、``ordering``、``layout``、``lonOrder``、``rowMajor``、``bbox``、
  ``valueRange:{min,max}``、``validCount``、``grid``、``epochs[]``（``index``、``file``、
  ``time``、``label``、``valueRange``、``validCount``、``byteLength``）、可选
  ``metadata`` 与 ``warnings``。``grid`` 含 ``width``、``height``、``bbox``、
  ``lonMin/lonMax/latMin/latMax``、``rowOrder``/``ordering``/``layout``、
  ``lonOrder``/``columnOrder``、``dataType``、``byteOrder``、``frameBytes``、
  ``regular:true``、``spacing:{lon,lat}``。``timeVarying`` 严格等于
  ``len(epochs) > 1``。不生成预览 PNG（渲染端直接消费 ``.f32``）。
- 所有失败抛 :class:`GravityFieldError`（中文消息；它同时是 ``HandlerError`` 的子类，
  算子层会再补充上下文前缀）。
"""

from __future__ import annotations

import csv
import json
import math
import mmap
import os
import re
import shutil
import struct
import sys
import tempfile
from array import array
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError

SCHEMA_VERSION = "1.0"
GENERATOR = "ingest_gravity_field"
KIND = "gravity_field"
DEFAULT_FIELD_TYPE = "gravity_anomaly"
DEFAULT_QUANTITY = "gravity_anomaly"
DEFAULT_UNIT = "mGal"
DEFAULT_STATIC_LABEL = "Static field"

SUPPORTED_SUFFIXES: tuple[str, ...] = (
    ".nc",
    ".nc4",
    ".tif",
    ".tiff",
    ".gfc",
    ".shc",
    ".csv",
    ".json",
    ".zip",
)
DATA_SUFFIXES: tuple[str, ...] = tuple(s for s in SUPPORTED_SUFFIXES if s != ".zip")

#: ZIP 内数据格式优先级（与 ``docs/TASKS.md`` 一致）。
ZIP_FORMAT_PRIORITY: tuple[tuple[str, ...], ...] = (
    (".nc", ".nc4"),
    (".tif", ".tiff"),
    (".gfc", ".shc"),
    (".csv",),
    (".json",),
)
#: 作为可选元数据而非历元数据的 JSON 文件名（不含扩展名，大小写不敏感）。
ZIP_METADATA_JSON_STEMS: frozenset[str] = frozenset(
    {"metadata", "meta", "manifest", "info", "index"}
)

#: float32 最大有限值（IEEE-754 单精度）。
_F32_MAX = 3.4028234663852886e38
#: 经/纬度合法范围（经度允许 0..360 等常见约定，不做环绕归一化）。
_LON_LIMIT = 360.0
_LAT_LIMIT = 90.0


class GravityFieldError(HandlerError):
    """重力场数据非法或无法解析；消息为面向用户的中文说明。

    继承 :class:`HandlerError`，因此直接调用核心解析器（如 ``parse_netcdf``）时抛出的
    错误同样是算子层可识别的 ``HandlerError``；算子层会再补充中文上下文前缀。
    """


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class GravityEpoch:
    """一个历元的规则网格值（行优先、北到南、经度升序），长度 ``width*height``。"""

    values: array
    time: str | None = None
    label: str | None = None


@dataclass(slots=True)
class GravityField:
    """解析后的重力场（标准化之前的中间表示）。"""

    width: int
    height: int
    bbox: tuple[float, float, float, float]
    epochs: list[GravityEpoch]
    field_type: str = DEFAULT_FIELD_TYPE
    quantity: str = DEFAULT_QUANTITY
    unit: str = DEFAULT_UNIT
    source_format: str = ""
    spacing: tuple[float, float] | None = None
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    source_file: str | None = None
    source_container: str | None = None
    #: 数据源显式给出的元数据字段（"unit"/"field_type"/"quantity"）；ZIP 可选元数据只补齐缺省值。
    explicit: set[str] = field(default_factory=set)


@dataclass(slots=True)
class FrameSummary:
    """单帧编码结果与统计。"""

    index: int
    file: str
    time: str | None
    label: str
    data: bytes
    value_range: dict[str, float]
    valid_count: int
    byte_length: int


@dataclass(slots=True)
class ArtifactBundle:
    """待落盘/上传的完整产物：manifest + 各帧字节。"""

    manifest: dict[str, Any]
    frames: list[FrameSummary]
    artifact_key: str


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


def _check_cancel(cancel_check: Callable[[], None] | None) -> None:
    if cancel_check is not None:
        cancel_check()


def _first_text(value: Any) -> str | None:
    """从属性值（可能为标量/数组/字节）提取首个非空文本。"""

    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        for item in value:
            text = _first_text(item)
            if text is not None:
                return text
        return None
    if isinstance(value, (bytes, bytearray, memoryview)):
        text = bytes(value).decode("utf-8", "replace").replace("\x00", "").strip()
        return text or None
    if isinstance(value, str):
        text = value.replace("\x00", "").strip()
        return text or None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return str(value)
    return None


def _normalise_identifier(value: Any) -> str | None:
    """把 ``quantity``/``fieldType`` 规整为小写下划线标识符。"""

    text = _first_text(value)
    if text is None:
        return None
    normalised = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return normalised or None


def resolve_metadata(
    *, unit: Any = None, quantity: Any = None, field_type: Any = None
) -> tuple[str, str, str]:
    """统一单位/物理量/场类型：返回 ``(unit, fieldType, quantity)``。

    仅显式给出 ``quantity`` 或 ``fieldType`` 之一时二者取相同值；都缺失时回退
    ``gravity_anomaly`` / ``mGal``。
    """

    unit_text = _first_text(unit) or DEFAULT_UNIT
    quantity_id = _normalise_identifier(quantity)
    field_id = _normalise_identifier(field_type)
    if quantity_id is None and field_id is None:
        quantity_id = field_id = DEFAULT_FIELD_TYPE
    elif quantity_id is None:
        quantity_id = field_id
    elif field_id is None:
        field_id = quantity_id
    assert quantity_id is not None and field_id is not None
    return unit_text, field_id, quantity_id


def _parse_numeric(value: Any, *, what: str, allow_missing: bool = False) -> float:
    """解析数值；``allow_missing`` 时空白/NaN/NA/null 返回 NaN。"""

    if value is None:
        if allow_missing:
            return math.nan
        raise GravityFieldError(f"{what}不能为空")
    if isinstance(value, bool):
        raise GravityFieldError(f"{what}不能是布尔值")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if allow_missing and text.lower() in {
            "",
            "nan",
            "na",
            "n/a",
            "null",
            "none",
            "nil",
            "-",
            "--",
        }:
            return math.nan
        try:
            return float(text)
        except ValueError as exc:
            raise GravityFieldError(f"{what}不是有效数值: {value!r}") from exc
    raise GravityFieldError(f"{what}不是有效数值: {value!r}")


def _parse_float_list(
    raw: Any,
    *,
    what: str,
    allow_missing: bool = True,
    cancel_check: Callable[[], None] | None = None,
) -> array:
    """把 JSON/嵌套列表转为 float64 ``array``；``null``/缺失字符串 → NaN。"""

    if not isinstance(raw, (list, tuple)):
        raise GravityFieldError(f"{what}必须是数值数组")
    out = array("d")
    for index, item in enumerate(raw):
        if index % 4096 == 0:
            _check_cancel(cancel_check)
        out.append(_parse_numeric(item, what=f"{what}[{index}]", allow_missing=allow_missing))
    return out


def _validate_axis(
    values: Sequence[float], *, name: str, limit: float
) -> tuple[list[float], float]:
    """校验坐标轴：有限、范围内、严格单调、等间距；返回 (列表, 间距绝对值)。"""

    vals = [float(value) for value in values]
    if len(vals) < 2:
        raise GravityFieldError(f"{name}至少需要 2 个网格点，当前为 {len(vals)}")
    if any(not math.isfinite(value) for value in vals):
        raise GravityFieldError(f"{name}包含非有限值（NaN/Inf）")
    if any(value < -limit or value > limit for value in vals):
        raise GravityFieldError(f"{name}超出有效范围 [-{limit:g}, {limit:g}]")
    diffs = [vals[index + 1] - vals[index] for index in range(len(vals) - 1)]
    ascending = all(diff > 0 for diff in diffs)
    descending = all(diff < 0 for diff in diffs)
    if not (ascending or descending):
        raise GravityFieldError(f"{name}必须严格单调（不能重复或来回变化）")
    step = (vals[-1] - vals[0]) / (len(vals) - 1)
    tolerance = max(1e-7, abs(step) * 1e-3)
    for diff in diffs:
        if abs(diff - step) > tolerance:
            raise GravityFieldError(
                f"{name}不是规则网格：相邻间距不一致（期望约 {step:.6g}，实际 {diff:.6g}）"
            )
    return vals, abs(step)


def normalise_grid(
    lons: Sequence[float],
    lats: Sequence[float],
    values: Iterable[float],
    *,
    width: int,
    height: int,
) -> tuple[array, list[float], list[float], float, float]:
    """校验规则经纬度网格并把值重排为北到南行、经度升序。

    返回 ``(values, lons, lats, lon_step, lat_step)``；``lons`` 升序、``lats`` 降序。
    """

    if isinstance(width, bool) or not isinstance(width, int) or width < 2:
        raise GravityFieldError(f"网格宽度必须是 >=2 的整数，当前为 {width!r}")
    if isinstance(height, bool) or not isinstance(height, int) or height < 2:
        raise GravityFieldError(f"网格高度必须是 >=2 的整数，当前为 {height!r}")
    if len(lons) != width or len(lats) != height:
        raise GravityFieldError(
            f"坐标长度与网格尺寸不一致：width={width} vs {len(lons)}，"
            f"height={height} vs {len(lats)}"
        )
    lon_vals, lon_step = _validate_axis(lons, name="经度", limit=_LON_LIMIT)
    lat_vals, lat_step = _validate_axis(lats, name="纬度", limit=_LAT_LIMIT)
    raw = array("d", (float(value) for value in values))
    if len(raw) != width * height:
        raise GravityFieldError(f"网格值数量 {len(raw)} 与 width*height={width * height} 不一致")
    lon_ascending = lon_vals[0] < lon_vals[-1]
    lat_descending = lat_vals[0] > lat_vals[-1]
    if lon_ascending and lat_descending:
        return raw, lon_vals, lat_vals, lon_step, lat_step
    row_order = list(range(height)) if lat_descending else list(range(height - 1, -1, -1))
    out = array("d")
    for row_index in row_order:
        row = raw[row_index * width : (row_index + 1) * width]
        if not lon_ascending:
            row = row[::-1]
        out.extend(row)
    new_lons = lon_vals if lon_ascending else lon_vals[::-1]
    new_lats = lat_vals if lat_descending else lat_vals[::-1]
    return out, new_lons, new_lats, lon_step, lat_step


def _bbox_from_axes(
    lons: Sequence[float], lats: Sequence[float]
) -> tuple[float, float, float, float]:
    bbox = (float(lons[0]), float(lats[-1]), float(lons[-1]), float(lats[0]))
    if bbox[0] > bbox[2] or bbox[1] > bbox[3]:
        raise GravityFieldError("网格范围非法：minLon > maxLon 或 minLat > maxLat")
    return bbox


def _validate_bbox(raw: Any, *, what: str = "bbox") -> tuple[float, float, float, float]:
    """校验 ``[minLon, minLat, maxLon, maxLat]``（也接受 ``{west,south,east,north}``）。"""

    if isinstance(raw, Mapping):
        west = _first_mapping_value(raw, ("west", "minLon", "minlon", "minLon", "xmin"))
        south = _first_mapping_value(raw, ("south", "minLat", "minlat", "ymin"))
        east = _first_mapping_value(raw, ("east", "maxLon", "maxlon", "xmax"))
        north = _first_mapping_value(raw, ("north", "maxLat", "maxlat", "ymax"))
        raw = [west, south, east, north]
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise GravityFieldError(f"{what} 必须是 [minLon, minLat, maxLon, maxLat] 四个数值")
    numbers: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise GravityFieldError(f"{what} 必须全部为数值")
        number = float(item)
        if not math.isfinite(number):
            raise GravityFieldError(f"{what} 不能包含 NaN/Inf")
        numbers.append(number)
    west, south, east, north = numbers
    if west > east or south > north:
        raise GravityFieldError(f"{what} 必须满足 minLon<=maxLon 且 minLat<=maxLat")
    if west < -_LON_LIMIT or east > _LON_LIMIT:
        raise GravityFieldError(f"{what} 的经度超出 [-{_LON_LIMIT:g}, {_LON_LIMIT:g}]")
    if south < -_LAT_LIMIT or north > _LAT_LIMIT:
        raise GravityFieldError(f"{what} 的纬度超出 [-{_LAT_LIMIT:g}, {_LAT_LIMIT:g}]")
    return west, south, east, north


def _first_mapping_value(mapping: Mapping[str, Any], keys: Sequence[str]) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _axis_from_bbox(
    bbox: tuple[float, float, float, float], *, width: int, height: int
) -> tuple[list[float], list[float]]:
    """由 bbox 与尺寸生成格点坐标（经度升序、纬度降序，端点包含）。"""

    west, south, east, north = bbox
    lons = [west + (east - west) * index / (width - 1) for index in range(width)]
    lats = [north - (north - south) * index / (height - 1) for index in range(height)]
    return lons, lats


def _encode_frames(
    gravity: GravityField, *, cancel_check: Callable[[], None] | None = None
) -> tuple[list[FrameSummary], dict[str, float], int]:
    """把各历元值编码为小端 float32 帧并统计值域。"""

    width, height = gravity.width, gravity.height
    if not gravity.epochs:
        raise GravityFieldError("重力场不包含任何历元")
    frames: list[FrameSummary] = []
    global_min = math.inf
    global_max = -math.inf
    total_valid = 0
    for index, epoch in enumerate(gravity.epochs):
        _check_cancel(cancel_check)
        raw = epoch.values
        if len(raw) != width * height:
            raise GravityFieldError(
                f"第 {index + 1} 个历元的数值数量 {len(raw)} 与网格 {width}x{height} 不一致"
            )
        encoded = array("f")
        epoch_min = math.inf
        epoch_max = -math.inf
        valid_count = 0
        for value in raw:
            number = float(value)
            if not math.isfinite(number):
                encoded.append(math.nan)
                continue
            if abs(number) > _F32_MAX:
                raise GravityFieldError(
                    f"第 {index + 1} 个历元包含超出 float32 表示范围的数值: {number!r}"
                )
            encoded.append(number)
            rounded = encoded[-1]
            if not math.isfinite(rounded):
                raise GravityFieldError(
                    f"第 {index + 1} 个历元包含无法以 float32 表示的数值: {number!r}"
                )
            if rounded < epoch_min:
                epoch_min = rounded
            if rounded > epoch_max:
                epoch_max = rounded
            valid_count += 1
        if valid_count == 0:
            raise GravityFieldError(f"第 {index + 1} 个历元全部为 NaN/无效值，无法生成重力场帧")
        if sys.byteorder != "little":
            encoded.byteswap()
        data = encoded.tobytes()
        if len(data) != width * height * 4:
            raise GravityFieldError("内部错误：float32 帧长度与网格尺寸不一致")
        label = (epoch.label or epoch.time or "").strip()
        if not label:
            label = DEFAULT_STATIC_LABEL if len(gravity.epochs) == 1 else f"Epoch {index}"
        frame = FrameSummary(
            index=index,
            file=f"frames/{index:04d}.f32",
            time=epoch.time,
            label=label,
            data=data,
            value_range={"min": epoch_min, "max": epoch_max},
            valid_count=valid_count,
            byte_length=len(data),
        )
        frames.append(frame)
        global_min = min(global_min, epoch_min)
        global_max = max(global_max, epoch_max)
        total_valid += valid_count
    return frames, {"min": global_min, "max": global_max}, total_valid


def _manifest_grid(gravity: GravityField, *, frame_bytes: int) -> dict[str, Any]:
    west, south, east, north = gravity.bbox
    if gravity.spacing is not None:
        lon_step, lat_step = gravity.spacing
    else:
        lon_step = (east - west) / (gravity.width - 1)
        lat_step = (north - south) / (gravity.height - 1)
    return {
        "width": gravity.width,
        "height": gravity.height,
        "bbox": [west, south, east, north],
        "lonMin": west,
        "lonMax": east,
        "latMin": south,
        "latMax": north,
        "rowOrder": "north_to_south",
        "ordering": "north_to_south",
        "layout": "north_to_south",
        "lonOrder": "ascending",
        "columnOrder": "ascending",
        "rowMajor": True,
        "dataType": "float32",
        "byteOrder": "little",
        "frameBytes": frame_bytes,
        "regular": True,
        "spacing": {"lon": float(lon_step), "lat": float(lat_step)},
    }


def _build_manifest(
    gravity: GravityField,
    frames: list[FrameSummary],
    value_range: dict[str, float],
    valid_count: int,
    *,
    dataset_id: int,
    source_key: str,
) -> dict[str, Any]:
    west, south, east, north = gravity.bbox
    frame_bytes = gravity.width * gravity.height * 4
    grid = _manifest_grid(gravity, frame_bytes=frame_bytes)
    prefix = f"gravity/{dataset_id}"
    manifest: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": KIND,
        "datasetId": dataset_id,
        "generatedBy": GENERATOR,
        "sourceKey": source_key,
        "sourceFormat": gravity.source_format,
        "fieldType": gravity.field_type,
        "quantity": gravity.quantity,
        "unit": gravity.unit,
        "timeVarying": len(frames) > 1,
        "frameCount": len(frames),
        "framePattern": "frames/{index:04d}.f32",
        "dataType": "float32",
        "byteOrder": "little",
        "rowOrder": "north_to_south",
        "ordering": "north_to_south",
        "layout": "north_to_south",
        "lonOrder": "ascending",
        "columnOrder": "ascending",
        "rowMajor": True,
        "grid": grid,
        "bbox": [west, south, east, north],
        "valueRange": {"min": value_range["min"], "max": value_range["max"]},
        "validCount": valid_count,
        "epochs": [
            {
                "index": frame.index,
                "file": frame.file,
                "time": frame.time,
                "label": frame.label,
                "valueRange": dict(frame.value_range),
                "validCount": frame.valid_count,
                "byteLength": frame.byte_length,
            }
            for frame in frames
        ],
    }
    if gravity.source_container is not None:
        manifest["sourceContainer"] = gravity.source_container
    if gravity.source_file is not None:
        manifest["sourceFile"] = gravity.source_file
    if gravity.metadata:
        manifest["metadata"] = dict(gravity.metadata)
    if gravity.warnings:
        manifest["warnings"] = list(dict.fromkeys(gravity.warnings))
    manifest["artifactKey"] = f"{prefix}/manifest.json"
    return manifest


def build_artifact(
    gravity: GravityField,
    *,
    dataset_id: int,
    source_key: str,
    cancel_check: Callable[[], None] | None = None,
) -> ArtifactBundle:
    """校验/编码重力场并生成 manifest 与帧字节（不落盘、不上传）。"""

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise GravityFieldError("dataset_id 必须是正整数")
    if not isinstance(source_key, str) or not source_key.strip():
        raise GravityFieldError("source_key 不能为空")
    if not gravity.source_format:
        raise GravityFieldError("内部错误：缺少 sourceFormat")
    frames, value_range, valid_count = _encode_frames(gravity, cancel_check=cancel_check)
    manifest = _build_manifest(
        gravity,
        frames,
        value_range,
        valid_count,
        dataset_id=dataset_id,
        source_key=source_key,
    )
    return ArtifactBundle(
        manifest=manifest,
        frames=frames,
        artifact_key=f"gravity/{dataset_id}/manifest.json",
    )


def build_dataset_meta(
    manifest: Mapping[str, Any],
    *,
    file_count: int,
    total_bytes: int,
    artifact_key: str | None = None,
) -> dict[str, Any]:
    """从 manifest 派生写入 ``gis_datasets.meta_json`` 的摘要。"""

    epochs = manifest.get("epochs") or []
    compact_epochs = [
        {
            "index": epoch.get("index"),
            "file": epoch.get("file"),
            "time": epoch.get("time"),
            "label": epoch.get("label"),
            "valueRange": epoch.get("valueRange"),
            "validCount": epoch.get("validCount"),
        }
        for epoch in epochs
        if isinstance(epoch, Mapping)
    ]
    key = artifact_key or manifest.get("artifactKey") or ""
    meta: dict[str, Any] = {
        "kind": KIND,
        "generator": GENERATOR,
        "schemaVersion": manifest.get("schemaVersion", SCHEMA_VERSION),
        "datasetId": manifest.get("datasetId"),
        "fieldType": manifest.get("fieldType", DEFAULT_FIELD_TYPE),
        "quantity": manifest.get("quantity", DEFAULT_QUANTITY),
        "unit": manifest.get("unit", DEFAULT_UNIT),
        "timeVarying": bool(manifest.get("timeVarying")),
        "frameCount": manifest.get("frameCount", len(compact_epochs)),
        "framePattern": manifest.get("framePattern", "frames/{index:04d}.f32"),
        "dataType": "float32",
        "byteOrder": "little",
        "rowOrder": "north_to_south",
        "ordering": "north_to_south",
        "layout": "north_to_south",
        "lonOrder": "ascending",
        "columnOrder": "ascending",
        "rowMajor": True,
        "grid": manifest.get("grid"),
        "bbox": manifest.get("bbox"),
        "valueRange": manifest.get("valueRange"),
        "validCount": manifest.get("validCount"),
        "epochs": compact_epochs,
        "artifactKey": key,
        "sourceKey": manifest.get("sourceKey"),
        "sourceFormat": manifest.get("sourceFormat"),
        "fileCount": file_count,
        "totalBytes": total_bytes,
        "fileFormats": ["json", "f32"],
    }
    for optional in ("sourceContainer", "sourceFile", "metadata"):
        if optional in manifest:
            meta[optional] = manifest[optional]
    if manifest.get("warnings"):
        meta["warnings"] = list(manifest["warnings"])
    return meta


# ---------------------------------------------------------------------------
# 球谐系数（.gfc / .shc）解析与合成
# ---------------------------------------------------------------------------

GFC_DEFAULT_WIDTH = 181
GFC_DEFAULT_HEIGHT = 91
GFC_MAX_DEGREE_CAP = 120
GFC_DEFAULT_GM = 3.986004415e14
GFC_DEFAULT_RADIUS = 6_378_136.3

_GFC_STATIC_KEYWORDS = frozenset({"gfc", "model", "shc"})
_GFC_IGNORED_KEYWORDS = frozenset({"gfct", "trnd", "acos", "asin"})
_GFC_GM_KEYS = (
    "earth_gravity_constant",
    "gm",
    "mu",
    "gravity_constant",
    "geocentric_grav_const",
)
_GFC_RADIUS_KEYS = ("radius", "r0", "earth_radius", "reference_radius", "a")
_GFC_MAX_DEGREE_KEYS = ("max_degree", "maxdegree", "lmax", "max_degree_of_expansion")
_GFC_NORM_KEYS = ("norm", "normalization", "normalisation")
_GFC_MODEL_KEYS = ("modelname", "model_name", "name", "model")
_GFC_PRODUCT_KEYS = ("product_type", "producttype", "product")
_GFC_TIDE_KEYS = ("tide_system", "tidesystem")


def _read_text_file(path: Path, *, what: str) -> str:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise GravityFieldError(f"读取{what}文件失败: {exc}") from exc
    if not raw:
        raise GravityFieldError(f"{what}文件为空")
    if b"\x00" in raw[:4096]:
        raise GravityFieldError(f"{what}文件包含二进制内容，不是有效的文本格式")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _is_int_token(token: str) -> bool:
    text = token.strip()
    if not text:
        return False
    try:
        int(text)
        return True
    except ValueError:
        return False


def _gfc_header_key(line: str) -> tuple[str, str]:
    """把头部行拆成 (规范化 key, value)；支持 ``key value``、``key = value``。"""

    if "=" in line:
        key, _, value = line.partition("=")
    else:
        parts = line.split(None, 1)
        key = parts[0]
        value = parts[1] if len(parts) > 1 else ""
    normalised = re.sub(r"[^a-z0-9]+", "_", key.strip().lower()).strip("_")
    return normalised, value.strip()


def _looks_like_gfc_data(line: str) -> bool:
    tokens = line.split()
    if not tokens:
        return False
    first = tokens[0].lower()
    if first in _GFC_STATIC_KEYWORDS or first in _GFC_IGNORED_KEYWORDS:
        return len(tokens) >= 5 and _is_int_token(tokens[1]) and _is_int_token(tokens[2])
    return len(tokens) >= 4 and _is_int_token(tokens[0]) and _is_int_token(tokens[1])


def _parse_gfc_int(token: str, *, line_no: int, what: str) -> int:
    try:
        return int(token)
    except ValueError:
        try:
            number = float(token)
        except ValueError as exc:
            raise GravityFieldError(f"球谐系数第 {line_no} 行的{what}不是整数: {token!r}") from exc
        if not math.isfinite(number) or not number.is_integer():
            raise GravityFieldError(f"球谐系数第 {line_no} 行的{what}不是整数: {token!r}") from None
        return int(number)


def _parse_gfc_float(token: str, *, line_no: int, what: str) -> float:
    try:
        number = float(token)
    except ValueError as exc:
        raise GravityFieldError(f"球谐系数第 {line_no} 行的{what}不是有效数值: {token!r}") from exc
    if not math.isfinite(number):
        raise GravityFieldError(f"球谐系数第 {line_no} 行的{what}不是有限数值: {token!r}")
    return number


def _normalise_norm_mode(raw: str | None) -> tuple[str, str]:
    """返回 (规范模式, 展示名)：``full`` / ``unnormalized`` / ``schmidt``。"""

    if raw is None or not raw.strip():
        return "full", "fully_normalized"
    text = re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")
    if text in {
        "fully_normalized",
        "fully_normalised",
        "normalized",
        "normalised",
    } or text.startswith("fully_normalized"):
        return "full", "fully_normalized"
    if text in {"unnormalized", "unnormalised", "unnorm"} or text.startswith("unnormalized"):
        return "unnormalized", "unnormalized"
    if text in {
        "schmidt",
        "schmidt_semi_normalized",
        "schmidt_semi_normalised",
        "semi_normalized",
    } or text.startswith("schmidt"):
        return "schmidt", "schmidt_semi_normalized"
    raise GravityFieldError(f"不支持的球谐归一化方式 norm={raw!r}（仅支持 fully_normalized）")


def _norm_factor(mode: str, degree: int, order: int) -> float:
    """把非完全归一化系数换算为完全归一化系数的乘数。"""

    if mode == "full":
        return 1.0
    if mode == "schmidt":
        return math.sqrt(2.0 * degree + 1.0)
    # unnormalized: C̄_lm = C_lm * sqrt((2-δ_m0)(2l+1)(l-m)!/(l+m)!)
    factor = (1.0 if order == 0 else 2.0) * (2.0 * degree + 1.0)
    factor *= math.exp(math.lgamma(degree - order + 1.0) - math.lgamma(degree + order + 1.0))
    return math.sqrt(factor)


def _synthesise_gfc(
    coefficients: Mapping[tuple[int, int], tuple[float, float]],
    *,
    max_degree: int,
    gm: float,
    radius: float,
    width: int,
    height: int,
    cancel_check: Callable[[], None] | None = None,
) -> array:
    """在球面 r=R 合成重力异常（mGal），返回北到南、经度升序的规则网格值。"""

    degree_limit = max_degree
    c_matrix = [[0.0] * (degree + 1) for degree in range(degree_limit + 1)]
    s_matrix = [[0.0] * (degree + 1) for degree in range(degree_limit + 1)]
    for (degree, order), (c_value, s_value) in coefficients.items():
        if degree <= degree_limit:
            c_matrix[degree][order] = c_value
            s_matrix[degree][order] = s_value

    # 完全归一化缔合勒让德函数的稳定递推系数（无 Condon-Shortley 相位）。
    a_coeff: list[list[float]] = [[0.0] * (degree + 1) for degree in range(degree_limit + 1)]
    b_coeff: list[list[float]] = [[0.0] * (degree + 1) for degree in range(degree_limit + 1)]
    diag_coeff = [0.0] * (degree_limit + 1)
    for degree in range(1, degree_limit + 1):
        diag_coeff[degree] = math.sqrt((2.0 * degree + 1.0) / (2.0 * degree))
        for order in range(degree):
            a_coeff[degree][order] = math.sqrt(
                (2.0 * degree - 1.0) * (2.0 * degree + 1.0) / ((degree - order) * (degree + order))
            )
            if degree >= 2 and order <= degree - 2:
                b_coeff[degree][order] = math.sqrt(
                    (2.0 * degree + 1.0)
                    * (degree + order - 1.0)
                    * (degree - order - 1.0)
                    / ((2.0 * degree - 3.0) * (degree - order) * (degree + order))
                )

    lat_step = 180.0 / (height - 1)
    lon_step = 360.0 / (width - 1)
    surface_scale = gm / (radius * radius) * 1e5  # m/s^2 -> mGal
    values = array("d")
    for row in range(height):
        _check_cancel(cancel_check)
        latitude = 90.0 - row * lat_step
        phi = math.radians(latitude)
        x = math.sin(phi)
        cos_phi = math.cos(phi)
        p = [[0.0] * (degree + 1) for degree in range(degree_limit + 1)]
        p[0][0] = 1.0
        if degree_limit >= 1:
            p[1][0] = math.sqrt(3.0) * x
            p[1][1] = math.sqrt(3.0) * cos_phi
        for degree in range(2, degree_limit + 1):
            current = p[degree]
            previous = p[degree - 1]
            previous2 = p[degree - 2]
            current[degree] = diag_coeff[degree] * cos_phi * previous[degree - 1]
            a_row = a_coeff[degree]
            b_row = b_coeff[degree]
            for order in range(degree):
                term = a_row[order] * x * previous[order]
                if order <= degree - 2:
                    term -= b_row[order] * previous2[order]
                current[order] = term
        # 按阶数聚合：(l-1) * C_lm * P_lm、S 同理；之后对经度只做 O(L) 三角求和。
        a_sum = [0.0] * (degree_limit + 1)
        b_sum = [0.0] * (degree_limit + 1)
        for degree in range(2, degree_limit + 1):
            weight = float(degree - 1)
            c_row = c_matrix[degree]
            s_row = s_matrix[degree]
            p_row = p[degree]
            for order in range(degree + 1):
                legendre = p_row[order]
                if legendre == 0.0:
                    continue
                a_sum[order] += weight * c_row[order] * legendre
                b_sum[order] += weight * s_row[order] * legendre
        for column in range(width):
            if column % 32 == 0:
                _check_cancel(cancel_check)
            lam = math.radians(-180.0 + column * lon_step)
            cos_lam = math.cos(lam)
            sin_lam = math.sin(lam)
            cos_m = 1.0
            sin_m = 0.0
            total = a_sum[0]
            for order in range(1, degree_limit + 1):
                next_cos = cos_m * cos_lam - sin_m * sin_lam
                sin_m = sin_m * cos_lam + cos_m * sin_lam
                cos_m = next_cos
                total += a_sum[order] * cos_m + b_sum[order] * sin_m
            values.append(surface_scale * total)
    return values


def parse_spherical_harmonics(
    path: Path | str,
    *,
    source_format: str | None = None,
    width: int = GFC_DEFAULT_WIDTH,
    height: int = GFC_DEFAULT_HEIGHT,
    max_degree_cap: int = GFC_MAX_DEGREE_CAP,
    cancel_check: Callable[[], None] | None = None,
) -> GravityField:
    """解析 ICGEM ``.gfc`` / ``.shc`` 并合成静态全球重力异常规则网格。"""

    if isinstance(width, bool) or not isinstance(width, int) or width < 2:
        raise GravityFieldError(f"球谐合成网格宽度必须是 >=2 的整数，当前为 {width!r}")
    if isinstance(height, bool) or not isinstance(height, int) or height < 2:
        raise GravityFieldError(f"球谐合成网格高度必须是 >=2 的整数，当前为 {height!r}")
    if (
        isinstance(max_degree_cap, bool)
        or not isinstance(max_degree_cap, int)
        or max_degree_cap < 2
    ):
        raise GravityFieldError("球谐合成最大阶数上限必须是 >=2 的整数")
    text = _read_text_file(Path(path), what="球谐系数")
    header: dict[str, str] = {}
    static_coefficients: dict[tuple[int, int], tuple[float, float]] = {}
    ignored_counts: dict[str, int] = {}
    max_static_degree = -1
    line_no = 0
    data_started = False
    for raw_line in text.splitlines():
        line_no += 1
        line = raw_line.strip()
        if not line or line.startswith(("#", "%", "!")):
            continue
        lowered = line.lower()
        if not data_started:
            if lowered.startswith("begin_of_head"):
                continue
            if lowered.startswith("end_of_head"):
                data_started = True
                continue
            if not _looks_like_gfc_data(line):
                key, value = _gfc_header_key(line)
                if key:
                    header.setdefault(key, value)
                continue
            data_started = True
        _check_cancel(cancel_check)
        tokens = line.split()
        keyword = tokens[0].lower()
        if keyword in {"begin_of_head", "end_of_head"}:
            continue
        if keyword in _GFC_STATIC_KEYWORDS or (
            keyword not in _GFC_IGNORED_KEYWORDS and _is_int_token(tokens[0])
        ):
            if keyword not in _GFC_STATIC_KEYWORDS:
                tokens = ["gfc", *tokens]
            if len(tokens) < 5:
                raise GravityFieldError(
                    f"球谐系数第 {line_no} 行字段不足（需要 l m C S）: {line[:80]!r}"
                )
            degree = _parse_gfc_int(tokens[1], line_no=line_no, what="阶数 l")
            order = _parse_gfc_int(tokens[2], line_no=line_no, what="次数 m")
            if degree < 0 or order < 0 or order > degree:
                raise GravityFieldError(
                    f"球谐系数第 {line_no} 行的 (l,m)=({degree},{order}) 非法（需 0<=m<=l）"
                )
            c_value = _parse_gfc_float(tokens[3], line_no=line_no, what="C 系数")
            s_value = _parse_gfc_float(tokens[4], line_no=line_no, what="S 系数")
            if degree > max_static_degree:
                max_static_degree = degree
            if degree <= max_degree_cap:
                key = (degree, order)
                if key in static_coefficients:
                    raise GravityFieldError(
                        f"球谐系数第 {line_no} 行重复定义 (l,m)=({degree},{order})"
                    )
                static_coefficients[key] = (c_value, s_value)
            continue
        if keyword in _GFC_IGNORED_KEYWORDS:
            if len(tokens) < 5:
                raise GravityFieldError(
                    f"球谐系数第 {line_no} 行的 {keyword} 行字段不足: {line[:80]!r}"
                )
            degree = _parse_gfc_int(tokens[1], line_no=line_no, what="阶数 l")
            order = _parse_gfc_int(tokens[2], line_no=line_no, what="次数 m")
            if degree < 0 or order < 0 or order > degree:
                raise GravityFieldError(
                    f"球谐系数第 {line_no} 行的 (l,m)=({degree},{order}) 非法（需 0<=m<=l）"
                )
            _parse_gfc_float(tokens[3], line_no=line_no, what="C 系数")
            _parse_gfc_float(tokens[4], line_no=line_no, what="S 系数")
            ignored_counts[keyword] = ignored_counts.get(keyword, 0) + 1
            continue
        raise GravityFieldError(f"无法识别的球谐系数行（第 {line_no} 行）: {line[:80]!r}")

    if not static_coefficients:
        if ignored_counts:
            raise GravityFieldError(
                "未找到静态球谐系数（gfc/model 行）：文件只包含 gfct/trnd/acos/asin 时变/趋势/"
                "周期项，当前算子仅支持静态系数合成"
            )
        raise GravityFieldError("未找到任何球谐系数（gfc/model 行）")

    header_max_degree: int | None = None
    for key in _GFC_MAX_DEGREE_KEYS:
        if header.get(key):
            try:
                header_max_degree = int(header[key].split()[0])
            except (ValueError, IndexError) as exc:
                raise GravityFieldError(f"球谐系数头部 max_degree 非法: {header[key]!r}") from exc
            break
    if header_max_degree is not None and header_max_degree < 0:
        raise GravityFieldError(f"球谐系数头部 max_degree 不能为负数: {header_max_degree}")
    if header_max_degree is not None and max_static_degree > header_max_degree:
        raise GravityFieldError(
            f"球谐系数实际最高阶数 {max_static_degree} 超过头部声明的 max_degree="
            f"{header_max_degree}"
        )
    if header_max_degree is not None and header_max_degree < 2:
        raise GravityFieldError(
            f"球谐系数头部 max_degree={header_max_degree} 不足 2 阶，无法合成重力异常"
        )
    if max_static_degree < 2:
        raise GravityFieldError(
            f"静态球谐系数最高阶数 {max_static_degree} 不足 2 阶，无法合成重力异常"
        )

    warnings: list[str] = []
    gm = GFC_DEFAULT_GM
    radius = GFC_DEFAULT_RADIUS
    gm_found = False
    radius_found = False
    for key in _GFC_GM_KEYS:
        if header.get(key):
            try:
                gm = float(header[key].split()[0])
            except (ValueError, IndexError) as exc:
                raise GravityFieldError(f"球谐系数头部 GM 非法: {header[key]!r}") from exc
            if not math.isfinite(gm) or gm <= 0:
                raise GravityFieldError(f"球谐系数头部 GM 必须是正的有限数值: {gm!r}")
            gm_found = True
            break
    for key in _GFC_RADIUS_KEYS:
        if header.get(key):
            try:
                radius = float(header[key].split()[0])
            except (ValueError, IndexError) as exc:
                raise GravityFieldError(f"球谐系数头部半径非法: {header[key]!r}") from exc
            if not math.isfinite(radius) or radius <= 0:
                raise GravityFieldError(f"球谐系数头部半径必须是正的有限数值: {radius!r}")
            radius_found = True
            break
    if not gm_found:
        warnings.append(
            f"球谐系数头部缺少 earth_gravity_constant/gm，使用默认 GM={GFC_DEFAULT_GM:g} m^3/s^2"
        )
    if not radius_found:
        warnings.append(f"球谐系数头部缺少 radius/r0，使用默认 R={GFC_DEFAULT_RADIUS:g} m")

    norm_raw = next((header[key] for key in _GFC_NORM_KEYS if header.get(key)), None)
    norm_mode, norm_display = _normalise_norm_mode(norm_raw)
    if norm_mode != "full":
        warnings.append(f"球谐系数 norm={norm_raw!r}，已换算为完全归一化系数后合成")

    model_name = next((header[key] for key in _GFC_MODEL_KEYS if header.get(key)), None)
    product_type = next((header[key] for key in _GFC_PRODUCT_KEYS if header.get(key)), None)
    tide_system = next((header[key] for key in _GFC_TIDE_KEYS if header.get(key)), None)

    effective_degree = min(max_static_degree, header_max_degree or max_static_degree)
    synthesised_degree = min(effective_degree, max_degree_cap)
    if synthesised_degree < 2:
        raise GravityFieldError("球谐系数可用阶数不足 2 阶，无法合成重力异常")
    if max_static_degree > max_degree_cap:
        warnings.append(
            f"球谐系数最高阶数 {max_static_degree} 超过合成上限 {max_degree_cap}，"
            f"已截断至 {synthesised_degree} 阶"
        )
    if ignored_counts:
        ignored_total = sum(ignored_counts.values())
        detail = "、".join(f"{key}={count}" for key, count in sorted(ignored_counts.items()))
        warnings.append(
            f"已忽略 {ignored_total} 条时变/趋势/周期系数行（{detail}）；"
            "当前仅使用静态 gfc/model 系数合成单历元静态场"
        )
    if product_type and "gravity" not in product_type.lower():
        warnings.append(
            f"球谐系数 product_type={product_type!r} 非 gravity_field，仍按重力异常公式合成"
        )

    converted: dict[tuple[int, int], tuple[float, float]] = {}
    for (degree, order), (c_value, s_value) in static_coefficients.items():
        if degree > synthesised_degree:
            continue
        factor = _norm_factor(norm_mode, degree, order)
        converted[(degree, order)] = (c_value * factor, s_value * factor)

    values = _synthesise_gfc(
        converted,
        max_degree=synthesised_degree,
        gm=gm,
        radius=radius,
        width=width,
        height=height,
        cancel_check=cancel_check,
    )
    _check_cancel(cancel_check)
    lons, lats = _axis_from_bbox((-180.0, -90.0, 180.0, 90.0), width=width, height=height)
    bbox = _bbox_from_axes(lons, lats)
    label = model_name or DEFAULT_STATIC_LABEL
    metadata: dict[str, Any] = {
        "modelName": model_name,
        "productType": product_type,
        "maxDegree": header_max_degree if header_max_degree is not None else max_static_degree,
        "synthesisedDegree": synthesised_degree,
        "norm": norm_display,
        "gm": gm,
        "radius": radius,
        "tideSystem": tide_system,
        "height": 0.0,
        "gridWidth": width,
        "gridHeight": height,
        "quantity": DEFAULT_QUANTITY,
        "unit": DEFAULT_UNIT,
        "formula": (
            "delta_g = GM/R^2 * sum_{l=2..L} (l-1) * sum_m "
            "(C_lm cos(m*lambda) + S_lm sin(m*lambda)) * P_lm(sin(phi)); mGal = 1e5 * m/s^2"
        ),
    }
    metadata = {key: value for key, value in metadata.items() if value is not None}
    return GravityField(
        width=width,
        height=height,
        bbox=bbox,
        epochs=[GravityEpoch(values=values, time=None, label=label)],
        field_type=DEFAULT_FIELD_TYPE,
        quantity=DEFAULT_QUANTITY,
        unit=DEFAULT_UNIT,
        source_format=source_format or "gfc",
        spacing=(360.0 / (width - 1), 180.0 / (height - 1)),
        warnings=warnings,
        metadata=metadata,
    )


# ---------------------------------------------------------------------------
# NetCDF（classic CDF-1/2/5 纯 Python 解析 + 可选 netCDF4 路径）
# ---------------------------------------------------------------------------

_NC_CLASSIC_MAGICS: dict[bytes, int] = {b"CDF\x01": 1, b"CDF\x02": 2, b"CDF\x05": 5}
_HDF5_MAGIC = b"\x89HDF\r\n\x1a\n"
#: nc_type -> struct 格式（大端）；NC_CHAR 单独按字节解码。
_NC_TYPE_FORMATS: dict[int, str] = {
    1: "b",
    2: "c",
    3: "h",
    4: "i",
    5: "f",
    6: "d",
    7: "B",
    8: "H",
    9: "I",
    10: "q",
    11: "Q",
}
_NC_TYPE_SIZES: dict[int, int] = {
    1: 1,
    2: 1,
    3: 2,
    4: 4,
    5: 4,
    6: 8,
    7: 1,
    8: 2,
    9: 4,
    10: 8,
    11: 8,
}
_NC_DEFAULT_FLOAT_FILL = 9.969209968386869e36
#: 单个变量允许的最大元素数（防止畸形文件导致内存爆炸）。
_NC_MAX_VARIABLE_VALUES = 100_000_000
_NC_MAX_ATTRIBUTE_VALUES = 100_000_000
_NC_MAX_LIST_COUNT = 1_000_000

_LON_ALIASES: tuple[str, ...] = (
    "lon",
    "longitude",
    "long",
    "lons",
    "x",
    "nav_lon",
    "lon_1",
    "lon0",
    "lon_rho",
    "lonc",
    "longitude_deg",
)
_LAT_ALIASES: tuple[str, ...] = (
    "lat",
    "latitude",
    "lats",
    "y",
    "nav_lat",
    "lat_1",
    "lat0",
    "lat_rho",
    "latc",
    "latitude_deg",
)
_TIME_ALIASES: tuple[str, ...] = (
    "time",
    "t",
    "times",
    "epoch",
    "date",
    "datetime",
    "timestamp",
    "valid_time",
    "time_step",
    "step",
)
#: 数据变量名称优先级（越靠前越优先）。
_DATA_NAME_PREFERENCES: tuple[str, ...] = (
    "gravity_anomaly",
    "gravity",
    "anomaly",
    "geoid",
    "height",
    "field",
    "value",
    "data",
    "disturbance",
    "undulation",
    "bouguer",
    "free_air",
    "isostatic",
    "grav",
)
_AUX_VARIABLE_SUFFIXES: tuple[str, ...] = (
    "_bnds",
    "_bounds",
    "_bound",
    "_err",
    "_error",
    "_std",
    "_sigma",
    "_count",
    "_mask",
    "_weight",
    "_weights",
    "_area",
    "_crs",
    "_uncertainty",
    "_unc",
    "_fill",
)


@dataclass(slots=True)
class NcVariable:
    """NetCDF 变量（数据已按行优先扁平化；char 变量按字符列表保存）。"""

    name: str
    dims: tuple[str, ...]
    attrs: dict[str, Any]
    data: array | list[Any]
    kind: str = "numeric"  # numeric | char | string
    nc_type: int | None = None


@dataclass(slots=True)
class NcDataset:
    """解析后的 NetCDF 根组视图。"""

    dims: list[tuple[str, int]]
    variables: dict[str, NcVariable]
    attrs: dict[str, Any]
    unlimited_dim: str | None
    auto_scaled: bool
    driver: str


def _ensure_finite_epochs(gravity: GravityField) -> None:
    """保证每个历元至少有一个有限值（全部 NaN 视为解析失败）。"""

    if not gravity.epochs:
        raise GravityFieldError("重力场不包含任何历元")
    for index, epoch in enumerate(gravity.epochs):
        if len(epoch.values) != gravity.width * gravity.height:
            raise GravityFieldError(
                f"第 {index + 1} 个历元的数值数量 {len(epoch.values)} 与网格 "
                f"{gravity.width}x{gravity.height} 不一致"
            )
        if not any(math.isfinite(float(value)) for value in epoch.values):
            raise GravityFieldError(f"第 {index + 1} 个历元全部为 NaN/无效值，无法生成重力场帧")


class _CdfReader:
    """顺序读取 NetCDF classic 头部的大端二进制读取器（CDF-1/2/5）。"""

    __slots__ = ("_buffer", "_pos", "_size", "version")

    def __init__(self, buffer: Any, version: int) -> None:
        self._buffer = buffer
        self._size = len(buffer)
        self._pos = 4
        self.version = version

    def _require(self, count: int, *, what: str = "NetCDF 文件头") -> None:
        if count < 0 or self._pos + count > self._size:
            raise GravityFieldError(f"{what}不完整（文件可能被截断或损坏）")

    def u32(self) -> int:
        self._require(4)
        value = struct.unpack_from(">I", self._buffer, self._pos)[0]
        self._pos += 4
        return int(value)

    def u64(self) -> int:
        self._require(8)
        value = struct.unpack_from(">Q", self._buffer, self._pos)[0]
        self._pos += 8
        return int(value)

    def nonneg(self) -> int:
        """CDF-5 的 NON_NEG 为 8 字节，CDF-1/2 为 4 字节。"""

        return self.u64() if self.version == 5 else self.u32()

    def offset(self) -> int:
        """CDF-2 起 OFFSET（变量 begin）为 8 字节。"""

        return self.u64() if self.version in (2, 5) else self.u32()

    def raw(self, count: int) -> bytes:
        self._require(count, what="NetCDF 数据")
        data = bytes(self._buffer[self._pos : self._pos + count])
        self._pos += count
        return data

    def skip(self, count: int) -> None:
        self._require(count)
        self._pos += count

    def name(self) -> str:
        length = self.nonneg()
        if length > _NC_MAX_LIST_COUNT:
            raise GravityFieldError(f"NetCDF 名称长度异常: {length}")
        raw = self.raw(length)
        self.skip((-length) % 4)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("latin-1")

    @property
    def position(self) -> int:
        return self._pos


def _cdf_decode_values(nc_type: int, count: int, raw: bytes, *, context: str) -> Any:
    """把大端原始字节解码为 Python 值：char → str，数值 → 标量或列表。"""

    if nc_type == 2:
        return raw.decode("utf-8", "replace").rstrip("\x00")
    fmt = _NC_TYPE_FORMATS.get(nc_type)
    if fmt is None:
        raise GravityFieldError(f"NetCDF {context}使用了不支持的 nc_type={nc_type}")
    if count == 0:
        return []
    try:
        values = struct.unpack(f">{count}{fmt}", raw)
    except struct.error as exc:
        raise GravityFieldError(f"NetCDF {context}数据长度与声明不符（文件可能被截断）") from exc
    if count == 1:
        return values[0]
    return list(values)


def _cdf_read_attribute_list(reader: _CdfReader) -> dict[str, Any]:
    tag = reader.u32()
    if tag == 0:
        # CDF-5 的 ABSENT = 4 字节 tag + 8 字节 NON_NEG 0；CDF-1/2 为 4+4。
        zero = reader.nonneg()
        if zero != 0:
            raise GravityFieldError("NetCDF 文件头损坏：ABSENT 属性列表标记非法")
        return {}
    if tag != 12:
        raise GravityFieldError(f"NetCDF 文件头损坏：期望属性列表标记 12，实际 {tag}")
    count = reader.nonneg()
    if count > _NC_MAX_LIST_COUNT:
        raise GravityFieldError(f"NetCDF 属性数量异常: {count}")
    attrs: dict[str, Any] = {}
    for _ in range(count):
        name = reader.name()
        nc_type = reader.u32()
        if nc_type not in _NC_TYPE_SIZES:
            raise GravityFieldError(f"NetCDF 属性 {name!r} 的类型 {nc_type} 不受支持")
        elements = reader.nonneg()
        if elements > _NC_MAX_ATTRIBUTE_VALUES:
            raise GravityFieldError(f"NetCDF 属性 {name!r} 元素数量异常: {elements}")
        size = elements * _NC_TYPE_SIZES[nc_type]
        raw = reader.raw(size)
        reader.skip((-size) % 4)
        attrs[name] = _cdf_decode_values(nc_type, elements, raw, context=f"属性 {name!r} ")
    return attrs


def _cdf_read_metadata(
    reader: _CdfReader,
) -> tuple[int, list[tuple[str, int]], dict[str, Any], list[dict[str, Any]]]:
    """读取 classic 文件头：返回 numrecs、维度、全局属性与变量元数据。"""

    numrecs = reader.nonneg()
    streaming = 0xFFFFFFFFFFFFFFFF if reader.version == 5 else 0xFFFFFFFF
    if numrecs == streaming:
        raise GravityFieldError(
            "NetCDF 文件使用 STREAMING 记录数（未定长写入），当前解析器不支持；请重写为定长文件"
        )
    dim_count = reader.u32()
    if dim_count == 0:
        zero = reader.nonneg()
        if zero != 0:
            raise GravityFieldError("NetCDF 文件头损坏：ABSENT 维度列表标记非法")
        dim_count = 0
    elif dim_count != 10:
        raise GravityFieldError(f"NetCDF 文件头损坏：期望维度列表标记 10，实际 {dim_count}")
    else:
        dim_count = reader.nonneg()
    if dim_count > _NC_MAX_LIST_COUNT:
        raise GravityFieldError(f"NetCDF 维度数量异常: {dim_count}")
    dims: list[tuple[str, int]] = []
    for _ in range(dim_count):
        name = reader.name()
        length = reader.nonneg()
        dims.append((name, length))
    attrs = _cdf_read_attribute_list(reader)
    var_tag = reader.u32()
    if var_tag == 0:
        zero = reader.nonneg()
        if zero != 0:
            raise GravityFieldError("NetCDF 文件头损坏：ABSENT 变量列表标记非法")
        var_count = 0
    elif var_tag != 11:
        raise GravityFieldError(f"NetCDF 文件头损坏：期望变量列表标记 11，实际 {var_tag}")
    else:
        var_count = reader.nonneg()
    if var_count > _NC_MAX_LIST_COUNT:
        raise GravityFieldError(f"NetCDF 变量数量异常: {var_count}")
    variables: list[dict[str, Any]] = []
    for _ in range(var_count):
        name = reader.name()
        ndims = reader.nonneg()
        if ndims > 1024:
            raise GravityFieldError(f"NetCDF 变量 {name!r} 维度数量异常: {ndims}")
        dimids = [reader.nonneg() for _ in range(ndims)]
        vattrs = _cdf_read_attribute_list(reader)
        nc_type = reader.u32()
        if nc_type not in _NC_TYPE_SIZES:
            raise GravityFieldError(f"NetCDF 变量 {name!r} 使用了不支持的类型 {nc_type}")
        vsize = reader.nonneg()
        begin = reader.offset()
        variables.append(
            {
                "name": name,
                "dimids": dimids,
                "attrs": vattrs,
                "nc_type": nc_type,
                "vsize": vsize,
                "begin": begin,
            }
        )
    return numrecs, dims, attrs, variables


def _cdf_read_data(
    buffer: Any,
    file_size: int,
    *,
    name: str,
    shape: list[int],
    is_record: bool,
    nc_type: int,
    begin: int,
    numrecs: int,
    record_stride: int,
    cancel_check: Callable[[], None] | None,
) -> Any:
    """按已解析的元数据读取变量数据（大端 → Python 值/字符）。"""

    if any(length < 0 for length in shape):
        raise GravityFieldError(f"NetCDF 变量 {name!r} 的维度长度非法")
    count = 1
    for length in shape:
        count *= length
    if count > _NC_MAX_VARIABLE_VALUES:
        raise GravityFieldError(
            f"NetCDF 变量 {name!r} 元素数量 {count} 超过解析上限 {_NC_MAX_VARIABLE_VALUES}"
        )
    itemsize = _NC_TYPE_SIZES[nc_type]
    fmt = _NC_TYPE_FORMATS[nc_type]
    if is_record:
        per_record = 1
        for length in shape[1:]:
            per_record *= length
        slab_bytes = per_record * itemsize
        if numrecs <= 0 or per_record == 0:
            return [] if nc_type == 2 else array("d")
        last_end = begin + (numrecs - 1) * record_stride + slab_bytes
        if last_end > file_size:
            raise GravityFieldError(
                f"NetCDF 变量 {name!r} 数据越界（需要 {last_end} 字节，文件仅 {file_size} 字节，"
                "可能被截断）"
            )
        if nc_type == 2:
            chars: list[str] = []
            for record in range(numrecs):
                if record % 256 == 0:
                    _check_cancel(cancel_check)
                offset = begin + record * record_stride
                chars.extend(bytes(buffer[offset : offset + slab_bytes]).decode("utf-8", "replace"))
            return chars
        result = array("d")
        for record in range(numrecs):
            if record % 256 == 0:
                _check_cancel(cancel_check)
            offset = begin + record * record_stride
            raw = bytes(buffer[offset : offset + slab_bytes])
            try:
                values = struct.unpack(f">{per_record}{fmt}", raw)
            except struct.error as exc:
                raise GravityFieldError(
                    f"NetCDF 变量 {name!r} 记录数据长度不符（文件可能被截断）"
                ) from exc
            result.extend(float(value) for value in values)
        return result
    total_bytes = count * itemsize
    if begin + total_bytes > file_size:
        raise GravityFieldError(
            f"NetCDF 变量 {name!r} 数据越界（需要 {begin + total_bytes} 字节，文件仅 "
            f"{file_size} 字节，可能被截断）"
        )
    if count == 0:
        return [] if nc_type == 2 else array("d")
    _check_cancel(cancel_check)
    raw = bytes(buffer[begin : begin + total_bytes])
    if nc_type == 2:
        return list(raw.decode("utf-8", "replace"))
    try:
        values = struct.unpack(f">{count}{fmt}", raw)
    except struct.error as exc:
        raise GravityFieldError(
            f"NetCDF 变量 {name!r} 数据长度与声明不符（文件可能被截断）"
        ) from exc
    return array("d", (float(value) for value in values))


def _read_classic_dataset(
    path: Path, *, cancel_check: Callable[[], None] | None = None
) -> NcDataset:
    """用纯 Python 解析 CDF-1/2/5 文件（含记录变量）。"""

    try:
        handle = open(path, "rb")  # noqa: SIM115 - 需要与 mmap 配合并显式关闭
    except OSError as exc:
        raise GravityFieldError(f"读取 NetCDF 文件失败: {exc}") from exc
    with handle:
        try:
            size = os.fstat(handle.fileno()).st_size
        except OSError as exc:
            raise GravityFieldError(f"读取 NetCDF 文件失败: {exc}") from exc
        if size < 4:
            raise GravityFieldError("NetCDF 文件过小，缺少魔数")
        try:
            buffer = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        except (OSError, ValueError) as exc:
            raise GravityFieldError(f"无法映射 NetCDF 文件: {exc}") from exc
        try:
            magic = bytes(buffer[:4])
            version = _NC_CLASSIC_MAGICS.get(magic)
            if version is None:
                raise GravityFieldError("不是 NetCDF classic 文件（魔数不匹配）")
            reader = _CdfReader(buffer, version)
            numrecs, dims, attrs, var_metas = _cdf_read_metadata(reader)
            header_end = reader.position
            if header_end > size:
                raise GravityFieldError("NetCDF 文件头越界（文件可能被截断）")
            dim_lengths = [length for _, length in dims]
            record_dim_id = next(
                (index for index, (_, length) in enumerate(dims) if length == 0), None
            )
            for meta in var_metas:
                for dimid in meta["dimids"]:
                    if dimid >= len(dims):
                        raise GravityFieldError(
                            f"NetCDF 变量 {meta['name']!r} 引用了不存在的维度 id={dimid}"
                        )
                meta["is_record"] = bool(meta["dimids"]) and meta["dimids"][0] == record_dim_id
            record_vars = [meta for meta in var_metas if meta["is_record"]]
            record_stride = 0
            for meta in record_vars:
                per_record = 1
                for dimid in meta["dimids"][1:]:
                    per_record *= dim_lengths[dimid]
                itemsize = _NC_TYPE_SIZES[meta["nc_type"]]
                record_stride += ((per_record * itemsize + 3) // 4) * 4
            if len(record_vars) == 1 and _NC_TYPE_SIZES[record_vars[0]["nc_type"]] in (1, 2):
                # 规范特例：仅一个 byte/char/short 记录变量时记录之间不补齐 4 字节。
                only = record_vars[0]
                per_record = 1
                for dimid in only["dimids"][1:]:
                    per_record *= dim_lengths[dimid]
                record_stride = per_record * _NC_TYPE_SIZES[only["nc_type"]]
            variables: dict[str, NcVariable] = {}
            for meta in var_metas:
                _check_cancel(cancel_check)
                shape = [
                    numrecs if dimid == record_dim_id and meta["is_record"] else dim_lengths[dimid]
                    for dimid in meta["dimids"]
                ]
                if meta["is_record"]:
                    shape[0] = numrecs
                data = _cdf_read_data(
                    buffer,
                    size,
                    name=meta["name"],
                    shape=shape,
                    is_record=meta["is_record"],
                    nc_type=meta["nc_type"],
                    begin=meta["begin"],
                    numrecs=numrecs,
                    record_stride=record_stride,
                    cancel_check=cancel_check,
                )
                variables[meta["name"]] = NcVariable(
                    name=meta["name"],
                    dims=tuple(dims[dimid][0] for dimid in meta["dimids"]),
                    attrs=meta["attrs"],
                    data=data,
                    kind="char" if meta["nc_type"] == 2 else "numeric",
                    nc_type=meta["nc_type"],
                )
            unlimited_dim = dims[record_dim_id][0] if record_dim_id is not None else None
            effective_dims = [
                (name, numrecs if length == 0 and name == unlimited_dim else length)
                for name, length in dims
            ]
            return NcDataset(
                dims=effective_dims,
                variables=variables,
                attrs=attrs,
                unlimited_dim=unlimited_dim,
                auto_scaled=False,
                driver="netcdf-classic",
            )
        except GravityFieldError:
            raise
        except (struct.error, IndexError, OverflowError, MemoryError, ValueError) as exc:
            raise GravityFieldError(f"NetCDF 文件损坏或结构非法: {exc}") from exc
        finally:
            buffer.close()


def _import_netcdf4() -> Any | None:
    """按需导入可选依赖 netCDF4；不可用时返回 None。"""

    try:
        import netCDF4  # type: ignore[import-not-found]
    except Exception:
        return None
    return netCDF4


def _to_python_attr(value: Any) -> Any:
    """把 netCDF4/numpy 属性值转为可 JSON 序列化的 Python 值。"""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace").rstrip("\x00")
    if hasattr(value, "tolist"):
        try:
            return _to_python_attr(value.tolist())
        except Exception:
            pass
    if hasattr(value, "item"):
        try:
            return _to_python_attr(value.item())
        except Exception:
            pass
    if isinstance(value, (list, tuple)):
        return [_to_python_attr(item) for item in value]
    return str(value)


def _read_nc4_variable(var: Any) -> NcVariable:
    name = str(getattr(var, "name", "?"))
    dims = tuple(str(dim) for dim in getattr(var, "dimensions", ()))
    attrs = {str(attr): _to_python_attr(var.getncattr(attr)) for attr in var.ncattrs()}
    try:
        raw = var[:]
    except Exception as exc:
        raise GravityFieldError(f"读取 NetCDF 变量 {name!r} 失败: {exc}") from exc
    dtype = getattr(raw, "dtype", None)
    kind = getattr(dtype, "kind", None)
    if kind in ("S", "U"):
        if hasattr(raw, "filled"):
            raw = raw.filled(b"\x00" if kind == "S" else "")
        if kind == "S":
            raw_bytes = raw.tobytes() if hasattr(raw, "tobytes") else bytes(raw)
            text = raw_bytes.decode("utf-8", "replace")
        else:
            if hasattr(raw, "ravel"):
                raw = raw.ravel()
            values = raw.tolist() if hasattr(raw, "tolist") else list(raw)
            text = "".join(str(item) for item in values)
        return NcVariable(name=name, dims=dims, attrs=attrs, data=list(text), kind="char")
    if kind == "O":
        values = raw.tolist() if hasattr(raw, "tolist") else list(raw)
        if not isinstance(values, list):
            values = [values]
        strings: list[str] = []
        for item in values:
            if isinstance(item, bytes):
                item = item.decode("utf-8", "replace")
            strings.append(str(item).rstrip("\x00"))
        return NcVariable(name=name, dims=dims, attrs=attrs, data=strings, kind="string")
    # 数值类型：netCDF4 默认 auto mask/scale，缺失值已被掩膜。
    if hasattr(raw, "mask"):
        if hasattr(raw, "astype"):
            raw = raw.astype("d")
        with suppress(Exception):
            raw = raw.filled(math.nan)
    if hasattr(raw, "ravel"):
        raw = raw.ravel()
    values = raw.tolist() if hasattr(raw, "tolist") else raw
    if not isinstance(values, list):
        values = [values]
    data = array("d")
    for item in values:
        try:
            data.append(float(item))
        except (TypeError, ValueError):
            data.append(math.nan)
    return NcVariable(name=name, dims=dims, attrs=attrs, data=data, kind="numeric")


def _read_netcdf4_dataset(
    path: Path, *, cancel_check: Callable[[], None] | None = None
) -> NcDataset:
    nc = _import_netcdf4()
    if nc is None:
        raise GravityFieldError(
            "当前运行环境未安装 netCDF4，无法解析 HDF5/NetCDF-4 文件；请安装 "
            "netCDF4（>=1.7）或将数据转换为 NetCDF classic（CDF-1/2/5）"
        )
    try:
        dataset = nc.Dataset(str(path), "r")
    except Exception as exc:
        raise GravityFieldError(f"无法以 NetCDF-4/HDF5 打开文件: {exc}") from exc
    try:
        dims = [(str(name), len(dim)) for name, dim in dataset.dimensions.items()]
        unlimited_dim = next(
            (str(name) for name, dim in dataset.dimensions.items() if dim.isunlimited()),
            None,
        )
        attrs = {str(attr): _to_python_attr(dataset.getncattr(attr)) for attr in dataset.ncattrs()}
        variables: dict[str, NcVariable] = {}
        for name, var in dataset.variables.items():
            _check_cancel(cancel_check)
            variables[str(name)] = _read_nc4_variable(var)
        return NcDataset(
            dims=dims,
            variables=variables,
            attrs=attrs,
            unlimited_dim=unlimited_dim,
            auto_scaled=True,
            driver="netcdf4",
        )
    finally:
        with suppress(Exception):
            dataset.close()


def _attr_float(attrs: Mapping[str, Any], key: str, default: float, *, var_name: str) -> float:
    if key not in attrs:
        return default
    raw = attrs[key]
    if isinstance(raw, (list, tuple)):
        if not raw:
            return default
        raw = raw[0]
    if isinstance(raw, bool) or raw is None:
        raise GravityFieldError(f"NetCDF 变量 {var_name!r} 的 {key} 属性非法: {attrs[key]!r}")
    try:
        number = float(raw)
    except (TypeError, ValueError) as exc:
        raise GravityFieldError(
            f"NetCDF 变量 {var_name!r} 的 {key} 属性不是数值: {attrs[key]!r}"
        ) from exc
    if not math.isfinite(number):
        raise GravityFieldError(f"NetCDF 变量 {var_name!r} 的 {key} 属性不是有限数值")
    return number


def _attr_float_list(attrs: Mapping[str, Any], key: str, *, var_name: str) -> list[float] | None:
    if key not in attrs:
        return None
    raw = attrs[key]
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    numbers: list[float] = []
    for item in items:
        if isinstance(item, bool) or item is None:
            raise GravityFieldError(f"NetCDF 变量 {var_name!r} 的 {key} 属性非法")
        try:
            number = float(item)
        except (TypeError, ValueError) as exc:
            raise GravityFieldError(
                f"NetCDF 变量 {var_name!r} 的 {key} 属性不是数值: {item!r}"
            ) from exc
        numbers.append(number)
    return numbers


def _prepare_classic_values(raw: Iterable[float], var: NcVariable) -> array:
    """对 classic 变量应用填充值/缺失值/有效范围/scale_factor/add_offset。"""

    attrs = var.attrs
    fill_values: list[float] = []
    explicit_fill = False
    for key in ("_FillValue", "missing_value"):
        values = _attr_float_list(attrs, key, var_name=var.name)
        if values:
            fill_values.extend(values)
            explicit_fill = True
    if not explicit_fill and var.nc_type in (5, 6):
        fill_values.append(_NC_DEFAULT_FLOAT_FILL)
    valid_min: float | None = None
    valid_max: float | None = None
    valid_range = _attr_float_list(attrs, "valid_range", var_name=var.name)
    if valid_range is not None:
        if len(valid_range) != 2:
            raise GravityFieldError(
                f"NetCDF 变量 {var.name!r} 的 valid_range 属性必须包含 2 个数值"
            )
        valid_min, valid_max = valid_range[0], valid_range[1]
    raw_min = _attr_float_list(attrs, "valid_min", var_name=var.name)
    raw_max = _attr_float_list(attrs, "valid_max", var_name=var.name)
    if raw_min:
        if len(raw_min) != 1:
            raise GravityFieldError(f"NetCDF 变量 {var.name!r} 的 valid_min 必须是标量")
        valid_min = raw_min[0] if valid_min is None else max(valid_min, raw_min[0])
    if raw_max:
        if len(raw_max) != 1:
            raise GravityFieldError(f"NetCDF 变量 {var.name!r} 的 valid_max 必须是标量")
        valid_max = raw_max[0] if valid_max is None else min(valid_max, raw_max[0])
    scale = _attr_float(attrs, "scale_factor", 1.0, var_name=var.name)
    offset = _attr_float(attrs, "add_offset", 0.0, var_name=var.name)

    def is_fill(number: float) -> bool:
        for fill in fill_values:
            if abs(fill) >= 9.9e36:
                if abs(number) >= 9.9e36:
                    return True
                continue
            if number == fill or abs(number - fill) <= 1e-6 * max(1.0, abs(fill)):
                return True
        return False

    out = array("d")
    for value in raw:
        number = float(value)
        if not math.isfinite(number) or is_fill(number):
            out.append(math.nan)
            continue
        if valid_min is not None and number < valid_min:
            out.append(math.nan)
            continue
        if valid_max is not None and number > valid_max:
            out.append(math.nan)
            continue
        physical = number * scale + offset
        out.append(physical if math.isfinite(physical) else math.nan)
    return out


def _dim_kind(name: str) -> str | None:
    lowered = name.strip().lower()
    if lowered in _LON_ALIASES:
        return "lon"
    if lowered in _LAT_ALIASES:
        return "lat"
    return None


def _coord_score(var: NcVariable, kind: str) -> int | None:
    if var.kind != "numeric" or len(var.dims) not in (1, 2):
        return None
    aliases = _LON_ALIASES if kind == "lon" else _LAT_ALIASES
    name = var.name.strip().lower()
    units = (_first_text(var.attrs.get("units")) or "").lower()
    standard_name = (_first_text(var.attrs.get("standard_name")) or "").lower()
    axis = (_first_text(var.attrs.get("axis")) or "").lower()
    # x/y 若带投影单位（米等）则不是经纬度坐标。
    if name in ("x", "y") and units and "degree" not in units:
        return None
    if name in aliases:
        return aliases.index(name)
    expected_standard = (
        {"longitude", "grid_longitude", "projection_x_coordinate"}
        if kind == "lon"
        else {"latitude", "grid_latitude", "projection_y_coordinate"}
    )
    if standard_name in expected_standard and "projection" not in standard_name:
        return 40
    if kind == "lon" and "degrees_east" in units.replace(" ", ""):
        return 50
    if kind == "lat" and "degrees_north" in units.replace(" ", ""):
        return 50
    if axis == ("x" if kind == "lon" else "y"):
        return 60
    if len(var.dims) == 1 and _dim_kind(var.dims[0]) == kind:
        return 70
    return None


def _close_enough(left: float, right: float) -> bool:
    return abs(left - right) <= 1e-5 * max(1.0, abs(left), abs(right))


def _coord_radians_to_degrees(values: list[float], attrs: Mapping[str, Any]) -> list[float]:
    units = (_first_text(attrs.get("units")) or "").lower()
    if "radian" in units:
        return [math.degrees(value) for value in values]
    return values


def _extract_coordinate(
    var: NcVariable, dim_lengths: Mapping[str, int], kind: str
) -> tuple[list[float], str]:
    """返回 (坐标值列表, 该坐标对应的维度名)；支持 1D 或可分离 2D 坐标。"""

    try:
        shape = [dim_lengths[dim] for dim in var.dims]
    except KeyError as exc:
        raise GravityFieldError(f"坐标变量 {var.name!r} 引用了不存在的维度") from exc
    if len(shape) == 1:
        values = [float(value) for value in var.data]
        if len(values) != shape[0]:
            raise GravityFieldError(f"坐标变量 {var.name!r} 的数据长度与维度不一致")
        return _coord_radians_to_degrees(values, var.attrs), var.dims[0]
    if len(shape) == 2:
        rows, cols = shape
        if len(var.data) != rows * cols:
            raise GravityFieldError(f"二维坐标变量 {var.name!r} 的数据长度与维度不一致")
        first_kind = _dim_kind(var.dims[0])
        second_kind = _dim_kind(var.dims[1])
        rows_are_lat = not (first_kind == "lon" and second_kind == "lat")
        data = var.data

        def reject() -> GravityFieldError:
            return GravityFieldError(
                f"二维坐标变量 {var.name!r} 不可分离为规则经纬度网格；仅支持规则经纬度网格"
            )

        if rows_are_lat:
            # 维度顺序 (lat, lon)：经度只随列变化、纬度只随行变化。
            nlat, nlon = rows, cols
            if kind == "lon":
                values = [float(data[j]) for j in range(nlon)]
                for i in range(1, nlat):
                    for j in range(nlon):
                        if not _close_enough(float(data[i * nlon + j]), values[j]):
                            raise reject()
                return _coord_radians_to_degrees(values, var.attrs), var.dims[1]
            values = [float(data[i * nlon]) for i in range(nlat)]
            for i in range(nlat):
                for j in range(1, nlon):
                    if not _close_enough(float(data[i * nlon + j]), values[i]):
                        raise reject()
            return _coord_radians_to_degrees(values, var.attrs), var.dims[0]
        # 维度顺序 (lon, lat)：经度只随行变化、纬度只随列变化。
        nlon, nlat = rows, cols
        if kind == "lon":
            values = [float(data[i * nlat]) for i in range(nlon)]
            for i in range(nlon):
                for j in range(1, nlat):
                    if not _close_enough(float(data[i * nlat + j]), values[i]):
                        raise reject()
            return _coord_radians_to_degrees(values, var.attrs), var.dims[0]
        values = [float(data[j]) for j in range(nlat)]
        for i in range(1, nlon):
            for j in range(nlat):
                if not _close_enough(float(data[i * nlat + j]), values[j]):
                    raise reject()
        return _coord_radians_to_degrees(values, var.attrs), var.dims[1]
    raise GravityFieldError(f"坐标变量 {var.name!r} 的维度数量 {len(shape)} 不受支持")


def _find_coordinate(
    dataset: NcDataset, dim_lengths: Mapping[str, int], kind: str
) -> tuple[NcVariable, list[float], str] | None:
    scored: list[tuple[int, int, NcVariable]] = []
    for order, var in enumerate(dataset.variables.values()):
        score = _coord_score(var, kind)
        if score is not None:
            scored.append((score, order, var))
    if not scored:
        return None
    scored.sort(key=lambda item: (item[0], item[1]))
    var = scored[0][2]
    values, dim_name = _extract_coordinate(var, dim_lengths, kind)
    return var, values, dim_name


def _data_variable_score(name: str) -> int:
    lowered = name.strip().lower()
    for index, token in enumerate(_DATA_NAME_PREFERENCES):
        if token in lowered:
            return index
    return len(_DATA_NAME_PREFERENCES) + 1


def _is_auxiliary_variable(name: str) -> bool:
    lowered = name.strip().lower()
    if lowered in {"crs", "spatial_ref", "time_bnds", "lat_bnds", "lon_bnds"}:
        return True
    return lowered.endswith(_AUX_VARIABLE_SUFFIXES)


def _select_data_variable(
    dataset: NcDataset,
    *,
    lat_dim: str,
    lon_dim: str,
    coordinate_names: set[str],
) -> NcVariable:
    candidates: list[NcVariable] = []
    for var in dataset.variables.values():
        if var.name in coordinate_names or var.kind != "numeric":
            continue
        if _is_auxiliary_variable(var.name):
            continue
        if len(var.dims) < 2:
            continue
        if var.dims.count(lat_dim) != 1 or var.dims.count(lon_dim) != 1:
            continue
        candidates.append(var)
    if not candidates:
        names = "、".join(dataset.variables) or "<无>"
        raise GravityFieldError(
            "未找到同时包含经纬度维度的数值数据变量（需要 lat/lon 坐标变量或同名维度）；"
            f"现有变量: {names}"
        )
    chosen = min(
        enumerate(candidates),
        key=lambda item: (_data_variable_score(item[1].name), item[0]),
    )[1]
    if len(candidates) > 1:
        names = "、".join(var.name for var in candidates)
        # 选择结果由调用方写入 warnings；这里返回选择结果即可。
        dataset.attrs.setdefault("_gravity_multiple_candidates", names)
    return chosen


def _time_delta(unit: str, number: float) -> timedelta | None:
    normalised = unit.strip().lower()
    try:
        if normalised in {"day", "days", "d"}:
            return timedelta(days=number)
        if normalised in {"hour", "hours", "hr", "hrs", "h"}:
            return timedelta(hours=number)
        if normalised in {"minute", "minutes", "min", "mins"}:
            return timedelta(minutes=number)
        if normalised in {"second", "seconds", "sec", "secs", "s"}:
            return timedelta(seconds=number)
        if normalised in {"millisecond", "milliseconds", "msec", "msecs", "ms"}:
            return timedelta(milliseconds=number)
        if normalised in {"microsecond", "microseconds", "usec", "usecs", "us"}:
            return timedelta(microseconds=number)
        if normalised in {"week", "weeks", "w"}:
            return timedelta(weeks=number)
    except (OverflowError, ValueError):
        return None
    return None


def _parse_reference_datetime(text: str) -> datetime | None:
    value = text.strip().strip('"').strip("'").strip()
    explicit_utc = bool(
        re.search(r"(?:UTC|GMT|UT)$", value, flags=re.IGNORECASE)
    ) or value.endswith("Z")
    value = re.sub(r"\s+(UTC|GMT|UT)$", "", value, flags=re.IGNORECASE).strip()
    value = re.sub(r"\s+([+-]\d{2}:?\d{2})$", r"\1", value)
    candidates = [value]
    if value.endswith("Z"):
        candidates.append(value[:-1] + "+00:00")
    parsed: datetime | None = None
    for candidate in candidates:
        try:
            parsed = datetime.fromisoformat(candidate)
            break
        except ValueError:
            continue
    if parsed is None:
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M",
        ):
            try:
                parsed = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
    if parsed is not None and parsed.tzinfo is None and explicit_utc:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _format_nc_time(value: Any, attrs: Mapping[str, Any]) -> str | None:
    """把 NetCDF 时间值转为 ISO-8601 字符串；无法解析时保留数值/原字符串。"""

    if isinstance(value, str):
        text = value.strip().rstrip("\x00").strip()
        return text or None
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    units = _first_text(attrs.get("units"))
    if units:
        match = re.match(r"^\s*([A-Za-z_]+)\s+since\s+(.+?)\s*$", units)
        if match:
            unit = match.group(1).lower()
            reference = _parse_reference_datetime(match.group(2))
            calendar = (_first_text(attrs.get("calendar")) or "standard").lower()
            supported_calendar = calendar in {
                "standard",
                "gregorian",
                "proleptic_gregorian",
                "julian",
                "",
            }
            if reference is not None and supported_calendar:
                delta = _time_delta(unit, number)
                if delta is not None:
                    try:
                        return (reference + delta).isoformat()
                    except (OverflowError, ValueError):
                        pass
    return f"{number:g}"


def _time_candidates(dataset: NcDataset, dim_name: str, count: int) -> list[NcVariable]:
    candidates: list[NcVariable] = []
    for var in dataset.variables.values():
        if not var.dims or var.dims[0] != dim_name:
            continue
        if (len(var.dims) == 1 and var.kind in {"numeric", "string"}) or (
            len(var.dims) == 2 and var.kind == "char"
        ):
            candidates.append(var)
    if not candidates:
        return []
    candidates.sort(
        key=lambda var: (
            0 if var.name.strip().lower() in _TIME_ALIASES else (1 if var.name == dim_name else 2),
            list(dataset.variables).index(var.name),
        )
    )
    return candidates


def _extract_time_strings(dataset: NcDataset, dim_name: str, count: int) -> list[str | None] | None:
    dim_lengths = dict(dataset.dims)
    for var in _time_candidates(dataset, dim_name, count):
        shape = [dim_lengths[dim] for dim in var.dims]
        if not shape or shape[0] != count:
            continue
        if var.kind == "numeric":
            values = list(var.data)
            if len(values) != count:
                continue
            return [_format_nc_time(value, var.attrs) for value in values]
        if var.kind == "string":
            values = list(var.data)
            if len(values) != count:
                continue
            return [str(value).strip() or None for value in values]
        if var.kind == "char" and len(shape) == 2:
            row_length = shape[1]
            chars = list(var.data)
            if len(chars) != count * row_length:
                continue
            result: list[str | None] = []
            for index in range(count):
                text = "".join(chars[index * row_length : (index + 1) * row_length])
                text = text.replace("\x00", "").strip()
                result.append(text or None)
            return result
    return None


def _build_netcdf_field(
    dataset: NcDataset, *, cancel_check: Callable[[], None] | None = None
) -> GravityField:
    """从 NcDataset 选择变量/坐标/历元，归一化网格并生成 GravityField。"""

    warnings: list[str] = []
    dim_lengths: dict[str, int] = {}
    for name, length in dataset.dims:
        if name in dim_lengths:
            raise GravityFieldError(f"NetCDF 维度名重复: {name!r}")
        dim_lengths[name] = length

    lon_found = _find_coordinate(dataset, dim_lengths, "lon")
    lat_found = _find_coordinate(dataset, dim_lengths, "lat")
    if lon_found is None:
        raise GravityFieldError(
            "未找到经度坐标变量（支持 lon/longitude/long/x 等名称，或 standard_name/"
            "units=degrees_east）；无法确定规则经纬度网格"
        )
    if lat_found is None:
        raise GravityFieldError(
            "未找到纬度坐标变量（支持 lat/latitude/y 等名称，或 standard_name/"
            "units=degrees_north）；无法确定规则经纬度网格"
        )
    lon_var, lon_values, lon_dim = lon_found
    lat_var, lat_values, lat_dim = lat_found
    if lon_dim == lat_dim:
        raise GravityFieldError(f"经度与纬度共用同一维度 {lon_dim!r}，无法构成二维规则网格")
    if len(lon_values) < 2 or len(lat_values) < 2:
        raise GravityFieldError(
            f"经纬度网格至少需要 2x2 个点，当前为 {len(lon_values)}x{len(lat_values)}"
        )
    width = len(lon_values)
    height = len(lat_values)

    data_var = _select_data_variable(
        dataset,
        lat_dim=lat_dim,
        lon_dim=lon_dim,
        coordinate_names={lon_var.name, lat_var.name},
    )
    multiple_candidates = dataset.attrs.get("_gravity_multiple_candidates")
    if isinstance(multiple_candidates, str) and multiple_candidates:
        warnings.append(
            f"NetCDF 中存在多个候选数据变量（{multiple_candidates}），"
            f"已按名称优先级/文件顺序选择 {data_var.name!r}"
        )
    if len(data_var.data) != _shape_product(data_var, dim_lengths):
        raise GravityFieldError(
            f"数据变量 {data_var.name!r} 的数据长度与维度形状不一致（文件可能被截断）"
        )

    dims = list(data_var.dims)
    shape = [dim_lengths[dim] for dim in dims]
    lat_axis = dims.index(lat_dim)
    lon_axis = dims.index(lon_dim)
    extra_axes = [index for index in range(len(dims)) if index not in (lat_axis, lon_axis)]

    time_axis: int | None = None
    for axis in extra_axes:
        if dims[axis].strip().lower() in _TIME_ALIASES or dims[axis] == dataset.unlimited_dim:
            time_axis = axis
            break
    if time_axis is None:
        for axis in extra_axes:
            if _time_candidates(dataset, dims[axis], shape[axis]):
                time_axis = axis
                break
    other_extra_axes = [axis for axis in extra_axes if axis != time_axis]
    for axis in other_extra_axes:
        warnings.append(
            f"数据变量 {data_var.name!r} 含额外维度 {dims[axis]!r}（长度 {shape[axis]}），"
            "已取第一个索引 0 的切片"
        )
    if time_axis is not None and shape[time_axis] == 0:
        raise GravityFieldError(f"时间维度 {dims[time_axis]!r} 长度为 0，没有可输出的历元")
    epoch_count = shape[time_axis] if time_axis is not None else 1

    time_strings: list[str | None] | None = None
    time_attrs: dict[str, Any] = {}
    if time_axis is not None:
        time_strings = _extract_time_strings(dataset, dims[time_axis], epoch_count)
        for var in _time_candidates(dataset, dims[time_axis], epoch_count):
            time_attrs = dict(var.attrs)
            break

    strides = [1] * len(shape)
    for axis in range(len(shape) - 2, -1, -1):
        strides[axis] = strides[axis + 1] * shape[axis + 1]
    data = data_var.data
    raw_epochs: list[array] = []
    for epoch_index in range(epoch_count):
        _check_cancel(cancel_check)
        base = 0
        if time_axis is not None:
            base += epoch_index * strides[time_axis]
        raw = array("d")
        for row in range(height):
            row_base = base + row * strides[lat_axis]
            for column in range(width):
                offset = row_base + column * strides[lon_axis]
                raw.append(float(data[offset]))
        if not dataset.auto_scaled:
            raw = _prepare_classic_values(raw, data_var)
        raw_epochs.append(raw)

    lons = lon_values
    lats = lat_values
    epochs: list[GravityEpoch] = []
    bbox: tuple[float, float, float, float] | None = None
    spacing: tuple[float, float] | None = None
    for epoch_index, raw in enumerate(raw_epochs):
        normalised, new_lons, new_lats, lon_step, lat_step = normalise_grid(
            lons, lats, raw, width=width, height=height
        )
        if bbox is None:
            bbox = _bbox_from_axes(new_lons, new_lats)
            spacing = (lon_step, lat_step)
        time_value = (
            time_strings[epoch_index]
            if time_strings is not None and epoch_index < len(time_strings)
            else None
        )
        if time_axis is not None:
            label = time_value or f"Epoch {epoch_index}"
        else:
            label = DEFAULT_STATIC_LABEL
        epochs.append(GravityEpoch(values=normalised, time=time_value, label=label))

    assert bbox is not None and spacing is not None

    # 元数据：变量属性优先，其次全局属性。
    def first_attr(keys: Sequence[str], *, var_first: bool = True) -> Any:
        sources: list[Mapping[str, Any]] = (
            [data_var.attrs, dataset.attrs] if var_first else [dataset.attrs, data_var.attrs]
        )
        for source in sources:
            for key in keys:
                if key in source and _first_text(source[key]) is not None:
                    return source[key]
        return None

    unit_raw = first_attr(("units",))
    quantity_raw = first_attr(("quantity", "field_type", "fieldtype", "fieldType"))
    field_type_raw = first_attr(("field_type", "fieldtype", "fieldType", "quantity"))
    unit, field_type, quantity = resolve_metadata(
        unit=unit_raw, quantity=quantity_raw, field_type=field_type_raw
    )
    explicit: set[str] = set()
    if unit_raw is not None:
        explicit.add("unit")
    if quantity_raw is not None:
        explicit.add("quantity")
    if field_type_raw is not None:
        explicit.add("field_type")
    metadata: dict[str, Any] = {
        "driver": dataset.driver,
        "variable": data_var.name,
        "dimensions": list(data_var.dims),
        "title": _first_text(dataset.attrs.get("title")),
        "source": _first_text(dataset.attrs.get("source")),
        "institution": _first_text(dataset.attrs.get("institution")),
        "references": _first_text(dataset.attrs.get("references")),
        "conventions": _first_text(dataset.attrs.get("Conventions")),
        "standardName": _first_text(data_var.attrs.get("standard_name")),
        "longName": _first_text(data_var.attrs.get("long_name")),
        "timeUnits": _first_text(time_attrs.get("units")) if time_attrs else None,
        "calendar": _first_text(time_attrs.get("calendar")) if time_attrs else None,
        "timeDimension": dims[time_axis] if time_axis is not None else None,
        "epochCount": epoch_count,
    }
    metadata = {key: value for key, value in metadata.items() if value is not None}
    gravity = GravityField(
        width=width,
        height=height,
        bbox=bbox,
        epochs=epochs,
        field_type=field_type,
        quantity=quantity,
        unit=unit,
        source_format="netcdf4" if dataset.driver == "netcdf4" else "netcdf",
        spacing=spacing,
        warnings=warnings,
        metadata=metadata,
        explicit=explicit,
    )
    _ensure_finite_epochs(gravity)
    return gravity


def _shape_product(var: NcVariable, dim_lengths: Mapping[str, int]) -> int:
    product = 1
    for dim in var.dims:
        if dim not in dim_lengths:
            return -1
        product *= dim_lengths[dim]
    return product


def parse_netcdf(
    path: Path | str, *, cancel_check: Callable[[], None] | None = None
) -> GravityField:
    """解析 ``.nc``/``.nc4``（按魔数选择纯 classic 解析器或可选 netCDF4）。"""

    source = Path(path)
    try:
        with open(source, "rb") as handle:
            magic = handle.read(8)
    except OSError as exc:
        raise GravityFieldError(f"读取 NetCDF 文件失败: {exc}") from exc
    if not magic:
        raise GravityFieldError("NetCDF 文件为空")
    if magic[:4] in _NC_CLASSIC_MAGICS:
        # CDF-1/2/5 一律由内置纯 Python 解析器处理（不因 netCDF4 可导入而改变行为，
        # 避免截断/畸形文件被 netCDF4 的宽松读取掩盖）；解析失败直接报错。
        dataset = _read_classic_dataset(source, cancel_check=cancel_check)
        return _build_netcdf_field(dataset, cancel_check=cancel_check)
    if magic[:8] == _HDF5_MAGIC:
        if _import_netcdf4() is None:
            raise GravityFieldError(
                "该文件为 HDF5/NetCDF-4 格式（.nc4），当前运行环境未安装 netCDF4，无法解析；"
                "请安装 netCDF4（>=1.7）或将数据转换为 NetCDF classic（CDF-1/2/5）"
            )
        dataset = _read_netcdf4_dataset(source, cancel_check=cancel_check)
        return _build_netcdf_field(dataset, cancel_check=cancel_check)
    raise GravityFieldError("不是有效的 NetCDF 文件：魔数既不是 CDF-1/2/5 也不是 HDF5（.nc4）")


def parse_netcdf_classic(
    path: Path | str, *, cancel_check: Callable[[], None] | None = None
) -> GravityField:
    """强制使用纯 Python classic 解析器（用于测试与无 netCDF4 环境）。"""

    dataset = _read_classic_dataset(Path(path), cancel_check=cancel_check)
    return _build_netcdf_field(dataset, cancel_check=cancel_check)


# ---------------------------------------------------------------------------
# 规则网格 CSV（长表 / 矩阵）与共享的"长表记录"构建
# ---------------------------------------------------------------------------

_LON_COLUMN_ALIASES: tuple[str, ...] = (
    "lon",
    "lng",
    "long",
    "longitude",
    "x",
    "lon_deg",
    "longitude_deg",
)
_LAT_COLUMN_ALIASES: tuple[str, ...] = (
    "lat",
    "latitude",
    "y",
    "lat_deg",
    "latitude_deg",
)
_VALUE_COLUMN_ALIASES: tuple[str, ...] = (
    "value",
    "val",
    "gravity",
    "gravity_anomaly",
    "gravity_anomaly_mgal",
    "anomaly",
    "geoid",
    "geoid_height",
    "height",
    "field",
    "data",
    "measurement",
    "residual",
    "g",
)
_TIME_COLUMN_ALIASES: tuple[str, ...] = (
    "time",
    "epoch",
    "date",
    "datetime",
    "timestamp",
    "t",
)
_DEPTH_COLUMN_ALIASES: tuple[str, ...] = (
    "z",
    "depth",
    "level",
    "lev",
    "altitude",
    "layer",
    "pressure",
)


def _normalise_column_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text).strip().lower()).strip("_")


def _pick_column(keys: Iterable[str], aliases: Sequence[str]) -> str | None:
    key_list = list(keys)
    for alias in aliases:
        if alias in key_list:
            return alias
    return None


def _is_number_text(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return math.isfinite(float(value))
    if isinstance(value, str):
        try:
            return math.isfinite(float(value.strip()))
        except ValueError:
            return False
    return False


def _parse_meta_comment(line: str, meta: dict[str, Any]) -> None:
    """解析 ``# unit: mGal`` / ``# quantity=gravity_anomaly`` 形式的元数据注释。"""

    text = line.lstrip("#%").strip()
    if not text:
        return
    key: str
    value: str
    if ":" in text:
        key, _, value = text.partition(":")
    elif "=" in text:
        key, _, value = text.partition("=")
    else:
        parts = text.split(None, 1)
        if len(parts) < 2:
            return
        key, value = parts[0], parts[1]
    normalised = _normalise_column_name(key)
    value = value.strip().strip('"').strip("'").strip()
    if not value:
        return
    if normalised in {"unit", "units"}:
        meta["unit"] = value
    elif normalised == "quantity":
        meta["quantity"] = value
    elif normalised in {"fieldtype", "field_type"}:
        meta["field_type"] = value
    elif normalised in {"time", "epoch"}:
        meta["time"] = value
    elif normalised == "label":
        meta["label"] = value


def _read_csv_rows(path: Path) -> tuple[list[list[str]], dict[str, Any]]:
    text = _read_text_file(path, what="CSV")
    meta: dict[str, Any] = {}
    data_lines: list[str] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith(("#", "%")):
            _parse_meta_comment(stripped, meta)
            continue
        data_lines.append(raw_line)
    if not data_lines:
        raise GravityFieldError("CSV 文件为空或仅包含注释，未找到任何数据行")
    first_line = data_lines[0]
    counts = {delimiter: first_line.count(delimiter) for delimiter in (",", ";", "\t")}
    best = max(counts, key=lambda delimiter: counts[delimiter])
    delimiter = best if counts[best] > 0 else ","
    try:
        raw_rows = list(csv.reader(data_lines, delimiter=delimiter))
    except csv.Error as exc:
        raise GravityFieldError(f"CSV 解析失败: {exc}") from exc
    rows = [row for row in raw_rows if any(cell.strip() for cell in row)]
    if not rows:
        raise GravityFieldError("CSV 文件为空或仅包含注释，未找到任何数据行")
    return rows, meta


def _looks_like_matrix(header: list[str], second_row: list[str]) -> bool:
    if len(header) < 3 or len(second_row) != len(header):
        return False
    if _is_number_text(header[0]):
        return False
    if not all(_is_number_text(cell) for cell in header[1:]):
        return False
    return _is_number_text(second_row[0])


def _meta_unit_field_quantity(meta: Mapping[str, Any]) -> tuple[str, str, str]:
    return resolve_metadata(
        unit=meta.get("unit"),
        quantity=meta.get("quantity"),
        field_type=meta.get("field_type"),
    )


def _explicit_metadata(meta: Mapping[str, Any]) -> set[str]:
    """记录长表/JSON/GeoTIFF 元数据中显式给出的字段（供 ZIP metadata 合并判断优先级）。"""

    explicit: set[str] = set()
    if _first_text(meta.get("unit")) is not None:
        explicit.add("unit")
    if _first_text(meta.get("quantity")) is not None:
        explicit.add("quantity")
    if _first_text(meta.get("field_type")) is not None:
        explicit.add("field_type")
    return explicit


def _parse_csv_matrix(
    rows: list[list[str]],
    meta: Mapping[str, Any],
    *,
    source_format: str,
    cancel_check: Callable[[], None] | None,
) -> GravityField:
    header = [cell.strip() for cell in rows[0]]
    width = len(header) - 1
    lons: list[float] = []
    for column in range(width):
        lons.append(
            _parse_numeric(
                header[column + 1],
                what=f"CSV 矩阵表头第 {column + 2} 列的经度",
                allow_missing=False,
            )
        )
    lats: list[float] = []
    flat = array("d")
    missing = 0
    for row_index, row in enumerate(rows[1:], start=2):
        if len(row) != len(header):
            raise GravityFieldError(
                f"CSV 矩阵第 {row_index} 行有 {len(row)} 列，期望 {len(header)} 列"
            )
        _check_cancel(cancel_check)
        lats.append(
            _parse_numeric(row[0], what=f"CSV 矩阵第 {row_index} 行的纬度", allow_missing=False)
        )
        for column in range(1, len(header)):
            value = _parse_numeric(
                row[column],
                what=f"CSV 矩阵第 {row_index} 行第 {column + 1} 列",
                allow_missing=True,
            )
            if math.isnan(value):
                missing += 1
            flat.append(value)
    height = len(lats)
    normalised, new_lons, new_lats, lon_step, lat_step = normalise_grid(
        lons, lats, flat, width=width, height=height
    )
    warnings: list[str] = []
    if missing:
        warnings.append(f"CSV 矩阵包含 {missing} 个空/缺失单元格，已以 NaN 填充")
    unit, field_type, quantity = _meta_unit_field_quantity(meta)
    time_value = _first_text(meta.get("time"))
    label = _first_text(meta.get("label")) or time_value or DEFAULT_STATIC_LABEL
    gravity = GravityField(
        width=width,
        height=height,
        bbox=_bbox_from_axes(new_lons, new_lats),
        epochs=[GravityEpoch(values=normalised, time=time_value, label=label)],
        field_type=field_type,
        quantity=quantity,
        unit=unit,
        source_format=source_format,
        spacing=(lon_step, lat_step),
        warnings=warnings,
        metadata={"layout": "matrix", "rows": height, "columns": width},
        explicit=_explicit_metadata(meta),
    )
    _ensure_finite_epochs(gravity)
    return gravity


def _normalise_record(raw: Mapping[str, Any], *, what: str) -> dict[str, Any]:
    record: dict[str, Any] = {}
    for key, value in raw.items():
        normalised = _normalise_column_name(str(key))
        if not normalised:
            continue
        if normalised in record:
            raise GravityFieldError(f"{what}存在重复列名: {key!r}")
        record[normalised] = value
    return record


def _build_long_field(
    records: list[dict[str, Any]],
    meta: Mapping[str, Any],
    *,
    source_format: str,
    source_label: str,
    cancel_check: Callable[[], None] | None,
) -> GravityField:
    """从 ``lon,lat,value[,time][,depth]`` 长表记录构建规则网格（CSV/JSON 共用）。"""

    if not records:
        raise GravityFieldError(f"{source_label} 未包含任何数据记录")
    all_keys: list[str] = []
    seen_keys: set[str] = set()
    for record in records:
        for key in record:
            if key not in seen_keys:
                seen_keys.add(key)
                all_keys.append(key)
    lon_key = _pick_column(all_keys, _LON_COLUMN_ALIASES)
    lat_key = _pick_column(all_keys, _LAT_COLUMN_ALIASES)
    if lon_key is None or lat_key is None:
        raise GravityFieldError(
            f"{source_label} 长表缺少经度或纬度列（支持 lon/longitude/x 与 lat/latitude/y）；"
            f"现有列: {', '.join(all_keys) or '<无>'}"
        )
    value_key = _pick_column(all_keys, _VALUE_COLUMN_ALIASES)
    time_key = _pick_column(all_keys, _TIME_COLUMN_ALIASES)
    depth_key = _pick_column(all_keys, _DEPTH_COLUMN_ALIASES)
    special = {lon_key, lat_key, time_key, depth_key}
    if value_key is None:
        if depth_key is not None:
            # 常见写法 lon,lat,z：z 即物理量，不是深度层。
            value_key, depth_key = depth_key, None
        else:
            extra = [key for key in all_keys if key not in special and key]
            preferred = [
                key
                for key in extra
                if any(token in key for token in (*_DATA_NAME_PREFERENCES, "mgal"))
            ]
            if len(preferred) == 1:
                value_key = preferred[0]
            elif len(extra) == 1:
                value_key = extra[0]
            else:
                raise GravityFieldError(
                    f"{source_label} 长表未找到数值列（支持 value/gravity/anomaly/geoid/field 等，"
                    f"或除经纬度/时间/深度外的唯一列）；现有列: {', '.join(all_keys) or '<无>'}"
                )
    if value_key is None:
        raise GravityFieldError(f"{source_label} 长表未找到数值列")
    if depth_key is not None and depth_key in {lon_key, lat_key, value_key}:
        depth_key = None

    selected_records = records
    warnings: list[str] = []
    if depth_key is not None:
        depth_raw = [record.get(depth_key) for record in records]
        numeric_depths: list[float] = []
        all_numeric = True
        for item in depth_raw:
            try:
                numeric_depths.append(_parse_numeric(item, what="深度", allow_missing=False))
            except GravityFieldError:
                all_numeric = False
                break
        if all_numeric and numeric_depths:
            unique_depths = sorted(set(numeric_depths))
            chosen_number = min(unique_depths, key=lambda value: (abs(value), value))
            selected_records = [
                record
                for record, depth in zip(records, numeric_depths, strict=True)
                if depth == chosen_number
            ]
            chosen_label = f"{chosen_number:g}"
            multiple_depths = len(unique_depths) > 1
        else:
            unique_text: list[str] = []
            for item in depth_raw:
                text = _first_text(item)
                if text is not None and text not in unique_text:
                    unique_text.append(text)
            chosen_label = unique_text[0] if unique_text else ""
            selected_records = [
                record
                for record in records
                if (_first_text(record.get(depth_key)) or "") == chosen_label
            ]
            multiple_depths = len(unique_text) > 1
        if multiple_depths:
            warnings.append(
                f"{source_label} 长表包含多个深度层，已选择最接近地表的层 depth={chosen_label!r}"
            )
        if not selected_records:
            raise GravityFieldError(f"{source_label} 长表按深度层筛选后没有数据记录")

    groups: dict[str | None, dict[tuple[float, float], float]] = {}
    group_order: list[str | None] = []
    lon_set: set[float] = set()
    lat_set: set[float] = set()
    seen_points: set[tuple[str | None, float, float]] = set()
    row_numbers: dict[tuple[str | None, float, float], int] = {}
    for index, record in enumerate(selected_records):
        _check_cancel(cancel_check)
        lon = _parse_numeric(
            record.get(lon_key),
            what=f"{source_label} 第 {index + 1} 条记录的经度",
            allow_missing=False,
        )
        lat = _parse_numeric(
            record.get(lat_key),
            what=f"{source_label} 第 {index + 1} 条记录的纬度",
            allow_missing=False,
        )
        if not math.isfinite(lon) or not math.isfinite(lat):
            raise GravityFieldError(f"{source_label} 第 {index + 1} 条记录的经纬度不是有限数值")
        if abs(lon) > _LON_LIMIT:
            raise GravityFieldError(
                f"{source_label} 第 {index + 1} 条记录的经度 {lon!r} 超出 "
                f"[-{_LON_LIMIT:g}, {_LON_LIMIT:g}]"
            )
        if abs(lat) > _LAT_LIMIT:
            raise GravityFieldError(
                f"{source_label} 第 {index + 1} 条记录的纬度 {lat!r} 超出 "
                f"[-{_LAT_LIMIT:g}, {_LAT_LIMIT:g}]"
            )
        value = _parse_numeric(
            record.get(value_key),
            what=f"{source_label} 第 {index + 1} 条记录的数值",
            allow_missing=True,
        )
        time_value = _first_text(record.get(time_key)) if time_key is not None else None
        point_key = (time_value, lon, lat)
        if point_key in seen_points:
            raise GravityFieldError(
                f"{source_label} 第 {index + 1} 条记录与第 {row_numbers[point_key]} 条记录的"
                f"网格点重复（lon={lon:g}, lat={lat:g}, time={time_value!r}）"
            )
        seen_points.add(point_key)
        row_numbers[point_key] = index + 1
        lon_set.add(lon)
        lat_set.add(lat)
        if time_value not in groups:
            groups[time_value] = {}
            group_order.append(time_value)
        groups[time_value][(lon, lat)] = value

    lons = sorted(lon_set)
    lats = sorted(lat_set)
    width = len(lons)
    height = len(lats)
    lon_index = {value: index for index, value in enumerate(lons)}
    lat_index = {value: index for index, value in enumerate(lats)}
    expected_cells = width * height
    epochs: list[GravityEpoch] = []
    bbox: tuple[float, float, float, float] | None = None
    spacing: tuple[float, float] | None = None
    for epoch_index, time_value in enumerate(group_order):
        _check_cancel(cancel_check)
        raw = array("d", [math.nan] * expected_cells)
        for (lon, lat), value in groups[time_value].items():
            raw[lat_index[lat] * width + lon_index[lon]] = value
        missing_cells = sum(1 for value in raw if math.isnan(value))
        if missing_cells:
            warnings.append(
                f"{source_label} 第 {epoch_index + 1} 个历元缺少 {missing_cells} 个网格点，"
                "已以 NaN 填充"
            )
        normalised, new_lons, new_lats, lon_step, lat_step = normalise_grid(
            lons, lats, raw, width=width, height=height
        )
        if bbox is None:
            bbox = _bbox_from_axes(new_lons, new_lats)
            spacing = (lon_step, lat_step)
        if time_key is not None:
            label = time_value or f"Epoch {epoch_index}"
        else:
            label = (
                _first_text(meta.get("label"))
                or _first_text(meta.get("time"))
                or DEFAULT_STATIC_LABEL
            )
        epochs.append(GravityEpoch(values=normalised, time=time_value, label=label))

    assert bbox is not None and spacing is not None
    unit, field_type, quantity = _meta_unit_field_quantity(meta)
    if time_key is None:
        static_time = _first_text(meta.get("time"))
        if static_time is not None:
            epochs[0].time = static_time
            if not _first_text(meta.get("label")):
                epochs[0].label = static_time
    gravity = GravityField(
        width=width,
        height=height,
        bbox=bbox,
        epochs=epochs,
        field_type=field_type,
        quantity=quantity,
        unit=unit,
        source_format=source_format,
        spacing=spacing,
        warnings=warnings,
        metadata={"layout": "long", "records": len(selected_records)},
        explicit=_explicit_metadata(meta),
    )
    _ensure_finite_epochs(gravity)
    return gravity


def parse_csv(
    path: Path | str,
    *,
    source_format: str = "csv",
    cancel_check: Callable[[], None] | None = None,
) -> GravityField:
    """解析规则网格 CSV（长表 ``lon,lat,value`` 或矩阵形态）。"""

    rows, meta = _read_csv_rows(Path(path))
    header = [cell.strip() for cell in rows[0]]
    if len(rows) >= 2 and _looks_like_matrix(header, rows[1]):
        return _parse_csv_matrix(rows, meta, source_format=source_format, cancel_check=cancel_check)
    has_header = any(
        (not _is_number_text(cell))
        or _normalise_column_name(cell) in _LON_COLUMN_ALIASES
        or _normalise_column_name(cell) in _LAT_COLUMN_ALIASES
        for cell in header
    )
    if has_header:
        columns = [_normalise_column_name(cell) for cell in header]
        if any(not column for column in columns):
            raise GravityFieldError("CSV 表头包含空列名")
        if len(set(columns)) != len(columns):
            raise GravityFieldError(f"CSV 表头存在重复列名: {', '.join(header)}")
        records: list[dict[str, Any]] = []
        for row_index, row in enumerate(rows[1:], start=2):
            if len(row) != len(columns):
                raise GravityFieldError(
                    f"CSV 第 {row_index} 行有 {len(row)} 列，与表头的 {len(columns)} 列不一致"
                )
            records.append(dict(zip(columns, row, strict=True)))
    else:
        if len(header) != 3:
            raise GravityFieldError("CSV 缺少表头时仅支持 3 列 lon,lat,value；请补充表头")
        columns = ["lon", "lat", "value"]
        records = []
        for row in rows:
            if len(row) != 3:
                raise GravityFieldError(
                    f"CSV 第 {len(records) + 1} 行有 {len(row)} 列，期望 3 列（lon,lat,value）"
                )
            records.append(dict(zip(columns, row, strict=True)))
    return _build_long_field(
        records,
        meta,
        source_format=source_format,
        source_label="CSV",
        cancel_check=cancel_check,
    )


# ---------------------------------------------------------------------------
# JSON（结构化 grid+epochs、lon/lat+values、variables、records）
# ---------------------------------------------------------------------------


def _json_meta(payload: Mapping[str, Any]) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    unit = _first_text(_first_mapping_value(payload, ("unit", "units")))
    if unit is not None:
        meta["unit"] = unit
    quantity = _first_text(_first_mapping_value(payload, ("quantity",)))
    if quantity is not None:
        meta["quantity"] = quantity
    field_type = _first_text(
        _first_mapping_value(payload, ("fieldType", "field_type", "fieldtype"))
    )
    if field_type is not None:
        meta["field_type"] = field_type
    time_value = _first_text(_first_mapping_value(payload, ("time", "epoch")))
    if time_value is not None:
        meta["time"] = time_value
    label = _first_text(payload.get("label"))
    if label is not None:
        meta["label"] = label
    return meta


def _parse_row_order(raw: Any) -> str:
    """返回 ``north_to_south`` 或 ``south_to_north``。"""

    if raw is None:
        return "north_to_south"
    if not isinstance(raw, str):
        raise GravityFieldError(f"rowOrder 必须是字符串，收到 {raw!r}")
    text = re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")
    if text in {
        "north_to_south",
        "north_to_south_row",
        "north2south",
        "n2s",
        "descending",
        "desc",
        "lat_descending",
        "north_south",
    }:
        return "north_to_south"
    if text in {
        "south_to_north",
        "south_to_north_row",
        "south2north",
        "s2n",
        "ascending",
        "asc",
        "lat_ascending",
        "south_north",
    }:
        return "south_to_north"
    raise GravityFieldError(
        f"rowOrder 仅支持 north_to_south / south_to_north（或 ordering/layout 别名），收到 {raw!r}"
    )


def _parse_lon_order(raw: Any) -> str:
    """返回 ``ascending`` 或 ``descending``。"""

    if raw is None:
        return "ascending"
    if not isinstance(raw, str):
        raise GravityFieldError(f"lonOrder 必须是字符串，收到 {raw!r}")
    text = re.sub(r"[^a-z0-9]+", "_", raw.strip().lower()).strip("_")
    if text in {"ascending", "asc", "west_to_east", "w2e", "lon_ascending", "east"}:
        return "ascending"
    if text in {"descending", "desc", "east_to_west", "e2w", "lon_descending", "west"}:
        return "descending"
    raise GravityFieldError(
        f"lonOrder 仅支持 ascending / descending（或 columnOrder 别名），收到 {raw!r}"
    )


def _json_float_list(raw: Any, *, what: str, allow_missing: bool) -> list[float]:
    if not isinstance(raw, (list, tuple)):
        raise GravityFieldError(f"{what}必须是数值数组")
    result: list[float] = []
    for index, item in enumerate(raw):
        result.append(_parse_numeric(item, what=f"{what}[{index}]", allow_missing=allow_missing))
    return result


def _json_int(raw: Any, *, what: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise GravityFieldError(f"{what} 必须是整数，收到 {raw!r}")
    return int(raw)


def _flatten_json_values(
    raw: Any,
    *,
    width: int,
    height: int,
    what: str,
    cancel_check: Callable[[], None] | None,
) -> array:
    """把扁平或嵌套（``[height][width]``，可识别转置）的 JSON 值转为 float 数组。"""

    if not isinstance(raw, (list, tuple)):
        raise GravityFieldError(f"{what}必须是数值数组")
    if not raw:
        raise GravityFieldError(f"{what}不能为空数组")
    if isinstance(raw[0], (list, tuple)):
        if not all(isinstance(row, (list, tuple)) for row in raw):
            raise GravityFieldError(f"{what}的嵌套数组结构不一致（混用数组与标量）")
        rows = [list(row) for row in raw]
        if len(rows) == height and all(len(row) == width for row in rows):
            flat: list[Any] = [item for row in rows for item in row]
        elif len(rows) == width and width != height and all(len(row) == height for row in rows):
            flat = [rows[column][row] for row in range(height) for column in range(width)]
        else:
            raise GravityFieldError(
                f"{what}的嵌套形状与网格 {width}x{height} 不一致（期望 [height][width]）"
            )
        return _parse_float_list(flat, what=what, cancel_check=cancel_check)
    if any(isinstance(item, (list, tuple)) for item in raw):
        raise GravityFieldError(f"{what}混用了扁平数值与嵌套数组")
    if len(raw) != width * height:
        raise GravityFieldError(
            f"{what}的数量 {len(raw)} 与网格 width*height={width * height} 不一致"
        )
    return _parse_float_list(raw, what=what, cancel_check=cancel_check)


def _json_grid_axes(
    grid: Mapping[str, Any],
    payload: Mapping[str, Any],
    *,
    row_order: str,
    lon_order: str,
) -> tuple[list[float], list[float], int, int]:
    """从 grid 对象解析 (lons, lats, width, height)，坐标顺序为数据源顺序。"""

    width_raw = grid.get("width", payload.get("width"))
    height_raw = grid.get("height", payload.get("height"))
    lon_raw = _first_mapping_value(grid, ("lon", "lons", "longitude", "longitudes"))
    lat_raw = _first_mapping_value(grid, ("lat", "lats", "latitude", "latitudes"))
    if lon_raw is not None or lat_raw is not None:
        if lon_raw is None or lat_raw is None:
            raise GravityFieldError("grid 中 lon/lat 坐标数组必须同时提供")
        lons = _json_float_list(lon_raw, what="grid.lon", allow_missing=False)
        lats = _json_float_list(lat_raw, what="grid.lat", allow_missing=False)
        if width_raw is not None and _json_int(width_raw, what="width") != len(lons):
            raise GravityFieldError(f"grid.width={width_raw} 与经度数组长度 {len(lons)} 不一致")
        if height_raw is not None and _json_int(height_raw, what="height") != len(lats):
            raise GravityFieldError(f"grid.height={height_raw} 与纬度数组长度 {len(lats)} 不一致")
        if len(lons) < 2 or len(lats) < 2:
            raise GravityFieldError("经纬度网格至少需要 2x2 个点")
        return lons, lats, len(lons), len(lats)
    if width_raw is None or height_raw is None:
        raise GravityFieldError(
            "grid 缺少 width/height（或 lon/lat 坐标数组），无法确定规则网格尺寸"
        )
    width = _json_int(width_raw, what="grid.width")
    height = _json_int(height_raw, what="grid.height")
    if width < 2 or height < 2:
        raise GravityFieldError(f"网格尺寸必须 >=2x2，当前为 {width}x{height}")
    bbox_raw = _first_mapping_value(grid, ("bbox", "extent"))
    if bbox_raw is None:
        bbox_raw = _first_mapping_value(payload, ("bbox", "extent"))
    if bbox_raw is not None:
        bbox = _validate_bbox(bbox_raw, what="grid.bbox")
    else:
        west = _first_mapping_value(grid, ("lonMin", "minLon", "minlon", "west"))
        east = _first_mapping_value(grid, ("lonMax", "maxLon", "maxlon", "east"))
        south = _first_mapping_value(grid, ("latMin", "minLat", "minlat", "south"))
        north = _first_mapping_value(grid, ("latMax", "maxLat", "maxlat", "north"))
        bbox = _validate_bbox([west, south, east, north], what="grid 经纬度范围")
    lons, lats = _axis_from_bbox(bbox, width=width, height=height)
    if row_order == "south_to_north":
        lats = lats[::-1]
    if lon_order == "descending":
        lons = lons[::-1]
    return lons, lats, width, height


def _parse_json_structured(
    payload: Mapping[str, Any],
    *,
    source_format: str,
    cancel_check: Callable[[], None] | None,
) -> GravityField:
    meta = _json_meta(payload)
    grid_raw = payload.get("grid")
    if grid_raw is None:
        grid_raw = {
            key: payload[key]
            for key in (
                "width",
                "height",
                "bbox",
                "extent",
                "lon",
                "lons",
                "longitude",
                "lat",
                "lats",
                "latitude",
                "lonMin",
                "lonMax",
                "latMin",
                "latMax",
                "rowOrder",
                "ordering",
                "layout",
                "lonOrder",
                "columnOrder",
            )
            if key in payload
        }
    if not isinstance(grid_raw, Mapping):
        raise GravityFieldError("JSON 的 grid 字段必须是对象")
    row_raw = _first_mapping_value(
        grid_raw, ("rowOrder", "row_order", "ordering", "layout", "latOrder")
    )
    if row_raw is None:
        row_raw = _first_mapping_value(payload, ("rowOrder", "row_order", "ordering", "layout"))
    lon_raw_order = _first_mapping_value(
        grid_raw, ("lonOrder", "lon_order", "columnOrder", "column_order", "colOrder")
    )
    if lon_raw_order is None:
        lon_raw_order = _first_mapping_value(
            payload, ("lonOrder", "lon_order", "columnOrder", "column_order")
        )
    row_order = _parse_row_order(row_raw)
    lon_order = _parse_lon_order(lon_raw_order)
    lons, lats, width, height = _json_grid_axes(
        grid_raw, payload, row_order=row_order, lon_order=lon_order
    )

    epoch_specs: list[tuple[Any, str | None, str | None]] = []
    if "epochs" in payload:
        raw_epochs = payload["epochs"]
        if not isinstance(raw_epochs, list) or not raw_epochs:
            raise GravityFieldError("JSON 的 epochs 必须是非空数组")
        for index, raw_epoch in enumerate(raw_epochs):
            if not isinstance(raw_epoch, Mapping):
                raise GravityFieldError(f"JSON 第 {index + 1} 个历元必须是对象")
            raw_values = _first_mapping_value(raw_epoch, ("values", "data", "frame"))
            if raw_values is None:
                raise GravityFieldError(f"JSON 第 {index + 1} 个历元缺少 values/data 数组")
            epoch_time = _first_text(_first_mapping_value(raw_epoch, ("time", "epoch")))
            epoch_label = _first_text(raw_epoch.get("label"))
            epoch_specs.append((raw_values, epoch_time, epoch_label))
    else:
        raw_values = _first_mapping_value(payload, ("values", "data", "frame"))
        if raw_values is None:
            raise GravityFieldError("JSON 缺少 epochs 或顶层 values/data 数组")
        epoch_specs.append((raw_values, meta.get("time"), meta.get("label")))

    epochs: list[GravityEpoch] = []
    bbox: tuple[float, float, float, float] | None = None
    spacing: tuple[float, float] | None = None
    for index, (raw_values, epoch_time, epoch_label) in enumerate(epoch_specs):
        _check_cancel(cancel_check)
        flat = _flatten_json_values(
            raw_values,
            width=width,
            height=height,
            what=f"JSON 第 {index + 1} 个历元的 values",
            cancel_check=cancel_check,
        )
        normalised, new_lons, new_lats, lon_step, lat_step = normalise_grid(
            lons, lats, flat, width=width, height=height
        )
        if bbox is None:
            bbox = _bbox_from_axes(new_lons, new_lats)
            spacing = (lon_step, lat_step)
        multi = len(epoch_specs) > 1 or "epochs" in payload
        if multi:
            label = epoch_label or epoch_time or f"Epoch {index}"
        else:
            label = epoch_label or epoch_time or DEFAULT_STATIC_LABEL
        epochs.append(GravityEpoch(values=normalised, time=epoch_time, label=label))

    assert bbox is not None and spacing is not None
    unit, field_type, quantity = _meta_unit_field_quantity(meta)
    metadata: dict[str, Any] = {
        "layout": "grid",
        "epochs": len(epochs),
        "title": _first_text(payload.get("title")),
        "description": _first_text(payload.get("description")),
        "source": _first_text(payload.get("source")),
    }
    metadata = {key: value for key, value in metadata.items() if value is not None}
    gravity = GravityField(
        width=width,
        height=height,
        bbox=bbox,
        epochs=epochs,
        field_type=field_type,
        quantity=quantity,
        unit=unit,
        source_format=source_format,
        spacing=spacing,
        metadata=metadata,
        explicit=_explicit_metadata(meta),
    )
    _ensure_finite_epochs(gravity)
    return gravity


def _parse_json_arrays(
    payload: Mapping[str, Any],
    *,
    source_format: str,
    cancel_check: Callable[[], None] | None,
) -> GravityField:
    meta = _json_meta(payload)
    lons_raw = _first_mapping_value(payload, ("lon", "lons", "longitude", "longitudes"))
    lats_raw = _first_mapping_value(payload, ("lat", "lats", "latitude", "latitudes"))
    values_raw = _first_mapping_value(payload, ("values", "data", "frame", "field", "gravity"))
    if lons_raw is None or lats_raw is None:
        raise GravityFieldError("JSON 数组形态需要同时提供 lon 与 lat 数组")
    if values_raw is None:
        raise GravityFieldError("JSON 数组形态需要提供 values/data 数组")
    lons = _json_float_list(lons_raw, what="lon", allow_missing=False)
    lats = _json_float_list(lats_raw, what="lat", allow_missing=False)
    width, height = len(lons), len(lats)
    if width < 2 or height < 2:
        raise GravityFieldError("经纬度网格至少需要 2x2 个点")
    flat = _flatten_json_values(
        values_raw,
        width=width,
        height=height,
        what="JSON values",
        cancel_check=cancel_check,
    )
    normalised, new_lons, new_lats, lon_step, lat_step = normalise_grid(
        lons, lats, flat, width=width, height=height
    )
    time_value = meta.get("time")
    label = meta.get("label") or time_value or DEFAULT_STATIC_LABEL
    unit, field_type, quantity = _meta_unit_field_quantity(meta)
    gravity = GravityField(
        width=width,
        height=height,
        bbox=_bbox_from_axes(new_lons, new_lats),
        epochs=[GravityEpoch(values=normalised, time=time_value, label=label)],
        field_type=field_type,
        quantity=quantity,
        unit=unit,
        source_format=source_format,
        spacing=(lon_step, lat_step),
        metadata={"layout": "arrays"},
        explicit=_explicit_metadata(meta),
    )
    _ensure_finite_epochs(gravity)
    return gravity


def _parse_json_variables(
    payload: Mapping[str, Any],
    *,
    source_format: str,
    cancel_check: Callable[[], None] | None,
) -> GravityField:
    meta = _json_meta(payload)
    raw_variables = payload.get("variables")
    if not isinstance(raw_variables, Mapping) or not raw_variables:
        raise GravityFieldError("JSON 的 variables 必须是非空对象")
    variables = {
        _normalise_column_name(str(key)): value
        for key, value in raw_variables.items()
        if _normalise_column_name(str(key))
    }
    keys = list(variables)
    lon_key = _pick_column(keys, _LON_COLUMN_ALIASES)
    lat_key = _pick_column(keys, _LAT_COLUMN_ALIASES)
    if lon_key is None or lat_key is None:
        raise GravityFieldError(
            "JSON variables 缺少经度或纬度变量（支持 lon/longitude/x 与 lat/latitude/y）"
        )
    time_key = _pick_column(keys, _TIME_COLUMN_ALIASES)
    value_key = _pick_column(keys, _VALUE_COLUMN_ALIASES)
    special = {lon_key, lat_key, time_key}
    if value_key is None:
        extra = [key for key in keys if key not in special]
        preferred = [
            key for key in extra if any(token in key for token in (*_DATA_NAME_PREFERENCES, "mgal"))
        ]
        if len(preferred) == 1:
            value_key = preferred[0]
        elif len(extra) == 1:
            value_key = extra[0]
        else:
            raise GravityFieldError(
                "JSON variables 未找到数值变量（支持 value/gravity/anomaly/geoid 等，"
                f"或除经纬度/时间外的唯一变量）；现有变量: {', '.join(keys)}"
            )
    if value_key is None:
        raise GravityFieldError("JSON variables 未找到数值变量")
    lons = _json_float_list(variables[lon_key], what="variables.lon", allow_missing=False)
    lats = _json_float_list(variables[lat_key], what="variables.lat", allow_missing=False)
    width, height = len(lons), len(lats)
    if width < 2 or height < 2:
        raise GravityFieldError("经纬度网格至少需要 2x2 个点")
    raw_data = variables[value_key]
    if not isinstance(raw_data, (list, tuple)):
        raise GravityFieldError("JSON variables 的数值变量必须是数组")
    times: list[str | None] | None = None
    if time_key is not None:
        raw_times = variables[time_key]
        if not isinstance(raw_times, (list, tuple)) or not raw_times:
            raise GravityFieldError("JSON variables 的时间变量必须是非空数组")
        times = [_first_text(item) for item in raw_times]
    epoch_values: list[array] = []
    if times is None:
        epoch_values.append(
            _flatten_json_values(
                raw_data,
                width=width,
                height=height,
                what="JSON variables 数值",
                cancel_check=cancel_check,
            )
        )
    else:
        time_count = len(times)
        if len(raw_data) == time_count and all(
            isinstance(item, (list, tuple)) for item in raw_data
        ):
            for index, item in enumerate(raw_data):
                epoch_values.append(
                    _flatten_json_values(
                        item,
                        width=width,
                        height=height,
                        what=f"JSON variables 第 {index + 1} 个历元",
                        cancel_check=cancel_check,
                    )
                )
        elif len(raw_data) == time_count * width * height and not any(
            isinstance(item, (list, tuple)) for item in raw_data
        ):
            for index in range(time_count):
                chunk = list(raw_data[index * width * height : (index + 1) * width * height])
                epoch_values.append(
                    _parse_float_list(
                        chunk,
                        what=f"JSON variables 第 {index + 1} 个历元",
                        cancel_check=cancel_check,
                    )
                )
        else:
            raise GravityFieldError(
                f"JSON variables 的数值数组长度 {len(raw_data)} 与时间长度 {time_count}、"
                f"网格 {width}x{height} 不一致"
            )
    epochs: list[GravityEpoch] = []
    bbox: tuple[float, float, float, float] | None = None
    spacing: tuple[float, float] | None = None
    for index, flat in enumerate(epoch_values):
        _check_cancel(cancel_check)
        normalised, new_lons, new_lats, lon_step, lat_step = normalise_grid(
            lons, lats, flat, width=width, height=height
        )
        if bbox is None:
            bbox = _bbox_from_axes(new_lons, new_lats)
            spacing = (lon_step, lat_step)
        time_value = times[index] if times is not None else None
        if times is not None:
            label = time_value or f"Epoch {index}"
        else:
            label = meta.get("label") or meta.get("time") or DEFAULT_STATIC_LABEL
        epochs.append(GravityEpoch(values=normalised, time=time_value, label=label))
    assert bbox is not None and spacing is not None
    unit, field_type, quantity = _meta_unit_field_quantity(meta)
    gravity = GravityField(
        width=width,
        height=height,
        bbox=bbox,
        epochs=epochs,
        field_type=field_type,
        quantity=quantity,
        unit=unit,
        source_format=source_format,
        spacing=spacing,
        metadata={"layout": "variables"},
        explicit=_explicit_metadata(meta),
    )
    _ensure_finite_epochs(gravity)
    return gravity


def parse_json(
    path: Path | str,
    *,
    source_format: str = "json",
    cancel_check: Callable[[], None] | None = None,
) -> GravityField:
    """解析规则网格 JSON（grid+epochs、lon/lat+values、variables、records）。"""

    text = _read_text_file(Path(path), what="JSON")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GravityFieldError(
            f"JSON 解析失败: {exc.msg}（第 {exc.lineno} 行第 {exc.colno} 列）"
        ) from exc
    if isinstance(payload, list):
        records = _records_from_list(payload, what="JSON 记录")
        return _build_long_field(
            records,
            {},
            source_format=source_format,
            source_label="JSON",
            cancel_check=cancel_check,
        )
    if not isinstance(payload, dict):
        raise GravityFieldError("JSON 顶层必须是对象或记录数组")
    meta = _json_meta(payload)
    if "epochs" in payload or "grid" in payload:
        return _parse_json_structured(
            payload, source_format=source_format, cancel_check=cancel_check
        )
    if "variables" in payload:
        return _parse_json_variables(
            payload, source_format=source_format, cancel_check=cancel_check
        )
    for records_key in ("records", "points", "rows"):
        raw_records = payload.get(records_key)
        if isinstance(raw_records, list):
            records = _records_from_list(raw_records, what=f"JSON {records_key}")
            return _build_long_field(
                records,
                meta,
                source_format=source_format,
                source_label="JSON",
                cancel_check=cancel_check,
            )
    if any(key in payload for key in ("lon", "lons", "longitude")) and any(
        key in payload for key in ("lat", "lats", "latitude")
    ):
        return _parse_json_arrays(payload, source_format=source_format, cancel_check=cancel_check)
    if any(key in payload for key in ("values", "data", "frame")):
        return _parse_json_structured(
            payload, source_format=source_format, cancel_check=cancel_check
        )
    raise GravityFieldError(
        "无法识别的 JSON 结构：支持 grid+epochs、lon/lat+values、variables、records/points/rows"
    )


def _records_from_list(items: list[Any], *, what: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise GravityFieldError(f"{what}第 {index + 1} 项必须是对象（含 lon/lat/value 字段）")
        records.append(_normalise_record(item, what=f"{what}第 {index + 1} 项"))
    return records


# ---------------------------------------------------------------------------
# ZIP 目录：按格式优先级定位数据文件、合并多历元 CSV/JSON、可选 metadata.json
# ---------------------------------------------------------------------------

_ZIP_GROUP_LABELS: dict[tuple[str, ...], str] = {
    (".nc", ".nc4"): "NetCDF",
    (".tif", ".tiff"): "GeoTIFF",
    (".gfc", ".shc"): "球谐系数",
    (".csv",): "CSV",
    (".json",): "JSON",
}
_ISO_STEM_RE = re.compile(
    r"(?<!\d)(\d{4})[-_](\d{2})[-_](\d{2})"
    r"(?:[T _-](\d{2})[:._-]?(\d{2})(?:[:._-]?(\d{2}))?)?(?!\d)"
)


def _natural_sort_key(path: Path, root: Path) -> list[tuple[int, Any]]:
    relative = path.relative_to(root).as_posix().lower()
    return [
        (0, int(part)) if part.isdigit() else (1, part)
        for part in re.split(r"(\d+)", relative)
        if part
    ]


def _time_from_filename_stem(stem: str) -> str | None:
    match = _ISO_STEM_RE.search(stem)
    if match is None:
        return None
    year, month, day, hour, minute, second = match.groups()
    try:
        parsed = datetime(
            int(year),
            int(month),
            int(day),
            int(hour or 0),
            int(minute or 0),
            int(second or 0),
        )
    except ValueError:
        return None
    return parsed.isoformat()


def _zip_is_ignored(relative: Path) -> bool:
    return any(part == "__MACOSX" or part.startswith(".") for part in relative.parts)


def _zip_metadata(path: Path) -> dict[str, Any]:
    text = _read_text_file(path, what="压缩包元数据 JSON")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GravityFieldError(
            f"压缩包元数据 JSON（{path.name}）解析失败: {exc.msg}（第 {exc.lineno} 行）"
        ) from exc
    if not isinstance(payload, dict):
        raise GravityFieldError(f"压缩包元数据 JSON（{path.name}）顶层必须是对象")
    return _json_meta(payload)


def _merge_zip_fields(
    parsed: list[tuple[Path, GravityField]],
    *,
    root: Path,
    zip_meta: Mapping[str, Any],
    ignored_warnings: list[str],
    cancel_check: Callable[[], None] | None,
) -> GravityField:
    if not parsed:
        raise GravityFieldError("压缩包内未找到可解析的重力场数据文件")
    first_path, first = parsed[0]
    warnings: list[str] = list(ignored_warnings)
    multi_file = len(parsed) > 1
    for path, other in parsed[1:]:
        _check_cancel(cancel_check)
        if other.width != first.width or other.height != first.height:
            raise GravityFieldError(
                "压缩包内多个历元文件的网格尺寸不一致："
                f"{first_path.name} 为 {first.width}x{first.height}，"
                f"{path.name} 为 {other.width}x{other.height}"
            )
        if any(
            abs(a - b) > 1e-6 * max(1.0, abs(a), abs(b))
            for a, b in zip(first.bbox, other.bbox, strict=True)
        ):
            raise GravityFieldError(
                "压缩包内多个历元文件的网格范围不一致："
                f"{first_path.name} 为 {list(first.bbox)}，{path.name} 为 {list(other.bbox)}"
            )
        if (
            first.spacing is not None
            and other.spacing is not None
            and any(
                abs(a - b) > 1e-6 * max(1.0, abs(a), abs(b))
                for a, b in zip(first.spacing, other.spacing, strict=True)
            )
        ):
            raise GravityFieldError(
                f"压缩包内多个历元文件的网格间距不一致：{first_path.name} 与 {path.name}"
            )

    def merged_meta_value(pairs: list[tuple[str, bool]], default: str, label: str) -> str:
        unique = {value for value, _ in pairs}
        if len(unique) == 1:
            return next(iter(unique))
        non_default = {value for value in unique if value != default}
        explicit_default = any(value == default and is_explicit for value, is_explicit in pairs)
        if len(non_default) == 1 and not explicit_default:
            return next(iter(non_default))
        raise GravityFieldError(f"压缩包内多个历元文件的{label}不一致: {', '.join(sorted(unique))}")

    explicit: set[str] = set()
    for _, item in parsed:
        explicit |= item.explicit
    unit = merged_meta_value(
        [(item.unit, "unit" in item.explicit) for _, item in parsed], DEFAULT_UNIT, "单位"
    )
    field_type = merged_meta_value(
        [(item.field_type, bool(item.explicit & {"field_type", "quantity"})) for _, item in parsed],
        DEFAULT_FIELD_TYPE,
        "fieldType",
    )
    quantity = merged_meta_value(
        [(item.quantity, bool(item.explicit & {"field_type", "quantity"})) for _, item in parsed],
        DEFAULT_QUANTITY,
        "物理量 quantity",
    )
    spacing = first.spacing
    metadata: dict[str, Any] = dict(first.metadata)
    epochs: list[GravityEpoch] = []
    label_was_default: list[bool] = []
    for path, item in parsed:
        _check_cancel(cancel_check)
        stem_time = _time_from_filename_stem(path.stem)
        file_epoch_count = len(item.epochs)
        for index, epoch in enumerate(item.epochs):
            original_label = epoch.label
            label_was_default.append(not original_label or original_label == DEFAULT_STATIC_LABEL)
            time_value = epoch.time
            label = epoch.label
            if time_value is None and stem_time is not None and file_epoch_count == 1:
                time_value = stem_time
                label = stem_time
            elif time_value is None and multi_file:
                label = path.stem if file_epoch_count == 1 else f"{path.stem} [{index}]"
            if time_value is not None and (not label or label == DEFAULT_STATIC_LABEL):
                label = time_value
            epochs.append(GravityEpoch(values=epoch.values, time=time_value, label=label))

    # 可选 metadata.json：只补齐数据文件未显式提供的字段；冲突时保留数据文件值并写 warning。
    if "unit" in zip_meta:
        meta_unit = _first_text(zip_meta["unit"])
        if meta_unit is not None:
            if "unit" in explicit:
                if meta_unit != unit:
                    warnings.append(
                        f"压缩包元数据 unit={meta_unit!r} 与数据文件单位 {unit!r} 不一致，"
                        "已保留数据文件值"
                    )
            else:
                unit = meta_unit
    meta_quantity = _normalise_identifier(zip_meta.get("quantity"))
    meta_field_type = _normalise_identifier(zip_meta.get("field_type"))
    if meta_quantity is not None or meta_field_type is not None:
        target_field = meta_field_type or meta_quantity
        target_quantity = meta_quantity or meta_field_type
        assert target_field is not None and target_quantity is not None
        if explicit & {"field_type", "quantity"}:
            if (field_type, quantity) != (target_field, target_quantity):
                warnings.append(
                    f"压缩包元数据 fieldType/quantity={target_field!r}/{target_quantity!r} "
                    f"与数据文件 {field_type!r}/{quantity!r} 不一致，已保留数据文件值"
                )
        else:
            field_type, quantity = target_field, target_quantity
    meta_time = _first_text(zip_meta.get("time"))
    meta_label = _first_text(zip_meta.get("label"))
    if meta_time is not None:
        if len(epochs) == 1 and epochs[0].time is None:
            epochs[0].time = meta_time
            if label_was_default[0]:
                epochs[0].label = meta_time
        elif len(epochs) == 1:
            if epochs[0].time != meta_time:
                warnings.append(
                    f"压缩包元数据 time={meta_time!r} 与数据文件时间 {epochs[0].time!r} 不一致，"
                    "已保留数据文件值"
                )
        else:
            warnings.append("压缩包元数据 time 仅适用于单历元数据，多历元数据已忽略该字段")
    if meta_label is not None and len(epochs) == 1 and label_was_default[0]:
        epochs[0].label = meta_label

    if multi_file:
        metadata["zipFiles"] = [path.relative_to(root).as_posix() for path, _ in parsed]
        source_file = None
    else:
        source_file = first_path.relative_to(root).as_posix()
    warnings = list(dict.fromkeys(warnings))
    gravity = GravityField(
        width=first.width,
        height=first.height,
        bbox=first.bbox,
        epochs=epochs,
        field_type=field_type,
        quantity=quantity,
        unit=unit,
        source_format=first.source_format,
        spacing=spacing,
        warnings=warnings,
        metadata=metadata,
        source_file=source_file,
        source_container="zip",
        explicit=explicit,
    )
    _ensure_finite_epochs(gravity)
    return gravity


def load_zip_field(
    root: Path | str,
    *,
    parse_file: Callable[[Path], GravityField],
    cancel_check: Callable[[], None] | None = None,
) -> GravityField:
    """在已安全解包的目录中定位数据文件、调用 ``parse_file`` 并合并为重力场。

    ``parse_file(path)`` 由调用方提供（可注入 GDAL 上下文）；本函数只负责选择与合并。
    """

    base = Path(root)
    if not base.is_dir():
        raise GravityFieldError("ZIP 解包目录不存在")
    files: list[Path] = []
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        if _zip_is_ignored(path.relative_to(base)):
            continue
        files.append(path)
    if not files:
        raise GravityFieldError("压缩包为空，未找到任何文件")
    files.sort(key=lambda item: _natural_sort_key(item, base))

    chosen_group: tuple[str, ...] | None = None
    chosen_files: list[Path] = []
    for group in ZIP_FORMAT_PRIORITY:
        candidates = [path for path in files if path.suffix.lower() in group]
        if candidates:
            chosen_group = group
            chosen_files = candidates
            break
    if chosen_group is None:
        raise GravityFieldError(
            "压缩包内未找到受支持的重力场数据文件（支持 .nc/.nc4/.tif/.tiff/.gfc/.shc/.csv/.json）"
        )
    group_label = _ZIP_GROUP_LABELS[chosen_group]

    metadata_files = [
        path
        for path in files
        if path.suffix.lower() == ".json" and path.stem.lower() in ZIP_METADATA_JSON_STEMS
    ]
    if chosen_group == (".json",):
        data_files = [path for path in chosen_files if path not in metadata_files]
    else:
        data_files = list(chosen_files)
    if not data_files:
        raise GravityFieldError("压缩包内仅有元数据 JSON，未找到重力场数据文件")

    ignored_warnings: list[str] = []
    ignored = [
        path.relative_to(base).as_posix()
        for path in files
        if path not in data_files
        and path not in metadata_files
        and path.suffix.lower() in DATA_SUFFIXES
    ]
    if ignored:
        ignored_warnings.append(
            f"压缩包内存在多种数据格式，已按优先级选择 {group_label}，忽略: {', '.join(ignored)}"
        )
    other_files = [
        path.relative_to(base).as_posix()
        for path in files
        if path not in data_files
        and path not in metadata_files
        and path.suffix.lower() not in DATA_SUFFIXES
    ]
    if other_files:
        ignored_warnings.append(f"压缩包内存在非数据文件，已忽略: {', '.join(other_files)}")

    zip_meta: dict[str, Any] = {}
    for meta_path in sorted(metadata_files, key=lambda item: _natural_sort_key(item, base)):
        zip_meta.update(_zip_metadata(meta_path))

    if chosen_group not in {(".csv",), (".json",)} and len(data_files) != 1:
        names = ", ".join(path.relative_to(base).as_posix() for path in data_files)
        raise GravityFieldError(
            f"压缩包内存在多个 {group_label} 数据文件，无法确定主数据源: {names}；"
            "请只保留一个数据文件（CSV/JSON 可用多个文件表示多历元）"
        )

    parsed: list[tuple[Path, GravityField]] = []
    for path in data_files:
        _check_cancel(cancel_check)
        # 解析失败（GravityFieldError）、取消（TaskCanceledError）与 GDAL 错误（HandlerError）
        # 均原样向上抛出，由算子层统一包装/透传。
        field = parse_file(path)
        parsed.append((path, field))
    return _merge_zip_fields(
        parsed,
        root=base,
        zip_meta=zip_meta,
        ignored_warnings=ignored_warnings,
        cancel_check=cancel_check,
    )


# ---------------------------------------------------------------------------
# GeoTIFF（通过注入的 GDAL 回调读取；每个波段一个历元）
# ---------------------------------------------------------------------------

_TIFF_DEFAULT_RAW_NAME = "gravity_field.bin"


def _iso_from_text(text: str | None) -> str | None:
    if not text:
        return None
    value = text.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?", value):
        return None
    value = value.replace(" ", "T")
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return None
    return value


def _read_envi_byte_order(raw_path: Path) -> int:
    """读取 ENVI ``.hdr`` 的 ``byte order``（0=小端，1=大端）；缺省 0。"""

    header_path = raw_path.with_suffix(".hdr")
    try:
        text = header_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip().lower() == "byte order":
            try:
                return 1 if int(value.strip()) == 1 else 0
            except ValueError:
                return 0
    return 0


def _collect_tiff_metadata(info: Mapping[str, Any]) -> dict[str, str]:
    """从 gdalinfo 的 metadata 域中提取可选的 unit/quantity/fieldType。"""

    found: dict[str, str] = {}
    raw_metadata = info.get("metadata")
    if not isinstance(raw_metadata, Mapping):
        return found
    for domain in raw_metadata.values():
        if not isinstance(domain, Mapping):
            continue
        for key, value in domain.items():
            normalised = _normalise_column_name(str(key))
            text = _first_text(value)
            if text is None:
                continue
            if normalised in {"unit", "units", "gravity_unit"}:
                found.setdefault("unit", text)
            elif normalised in {"quantity", "physical_quantity"}:
                found.setdefault("quantity", text)
            elif normalised in {"fieldtype", "field_type", "gravity_field_type"}:
                found.setdefault("field_type", text)
    return found


def _mask_tiff_values(values: Iterable[float], nodata_values: Sequence[float]) -> array:
    out = array("d")
    for value in values:
        number = float(value)
        if not math.isfinite(number):
            out.append(math.nan)
            continue
        masked = False
        for nodata in nodata_values:
            if not math.isfinite(nodata):
                continue
            if number == nodata or abs(number - nodata) <= 1e-6 * max(1.0, abs(nodata)):
                masked = True
                break
        out.append(math.nan if masked else number)
    return out


def parse_geotiff(
    path: Path | str,
    *,
    scratch_dir: Path | str,
    run_gdal: Callable[[Sequence[str]], Any],
    cancel_check: Callable[[], None] | None = None,
) -> GravityField:
    """用 GDAL 读取 GeoTIFF（必要时重投影到 EPSG:4326），每个波段生成一个历元。"""

    from gis_processor.handlers.gdal_utils import (
        bbox_from_corners,
        bbox_from_geojson_geometry,
        extract_epsg,
        load_gdal_json,
    )

    source = Path(path)
    if not source.is_file():
        raise GravityFieldError(f"GeoTIFF 文件不存在: {source.name}")
    scratch = Path(scratch_dir)
    scratch.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="gravity_tiff_", dir=str(scratch)))
    try:
        # run_gdal 抛出的取消（TaskCanceledError）与 GDAL 错误（HandlerError）原样向上传递；
        # load_gdal_json 的 JSON 结构错误同样是 HandlerError，由算子层统一处理。
        source_info = load_gdal_json(
            run_gdal(["gdalinfo", "-json", str(source.resolve())]).stdout,
            tool="gdalinfo",
        )
        raw_size = source_info.get("size")
        if (
            not isinstance(raw_size, (list, tuple))
            or len(raw_size) < 2
            or any(isinstance(item, bool) or not isinstance(item, int) for item in raw_size[:2])
        ):
            raise GravityFieldError("无法从 gdalinfo 读取 GeoTIFF 尺寸")
        width, height = int(raw_size[0]), int(raw_size[1])
        if width < 2 or height < 2:
            raise GravityFieldError(
                f"GeoTIFF 栅格尺寸 {width}x{height} 过小（至少需要 2x2 个格点）"
            )
        bands = source_info.get("bands")
        if not isinstance(bands, list) or not bands:
            raise GravityFieldError("GeoTIFF 不包含任何波段")
        band_count = len(bands)
        geo_transform = source_info.get("geoTransform")
        if (
            not isinstance(geo_transform, (list, tuple))
            or len(geo_transform) != 6
            or any(
                isinstance(item, bool)
                or not isinstance(item, (int, float))
                or not math.isfinite(float(item))
                for item in geo_transform
            )
        ):
            raise GravityFieldError("GeoTIFF 缺少地理配准（geoTransform）；无法确定规则经纬度网格")
        gt = [float(item) for item in geo_transform]
        coordinate_system = source_info.get("coordinateSystem")
        has_crs = isinstance(coordinate_system, Mapping) and bool(
            coordinate_system.get("wkt") or coordinate_system.get("projjson")
        )
        if not has_crs:
            raise GravityFieldError(
                "GeoTIFF 缺少坐标系（未地理配准），无法确定 WGS84 经纬度范围；"
                "请为栅格写入 EPSG:4326 或其它 CRS 后重试"
            )
        source_srid = extract_epsg(
            coordinate_system if isinstance(coordinate_system, Mapping) else None
        )
        already_4326 = source_srid == 4326
        # geoTransform = [originX, pixelWidth, rowRotation, originY, columnRotation, pixelHeight]
        north_up_4326 = (
            already_4326 and abs(gt[2]) <= 1e-12 and abs(gt[4]) <= 1e-12 and gt[1] > 0 and gt[5] < 0
        )

        source_nodata: list[float] = []
        for band in bands:
            if not isinstance(band, Mapping):
                continue
            nodata = band.get("noDataValue")
            if isinstance(nodata, (int, float)) and not isinstance(nodata, bool):
                source_nodata.append(float(nodata))

        raw_path = work / _TIFF_DEFAULT_RAW_NAME
        _check_cancel(cancel_check)
        if north_up_4326:
            args: list[str] = [
                "gdal_translate",
                "-q",
                "-of",
                "ENVI",
                "-ot",
                "Float32",
                "-co",
                "INTERLEAVE=BSQ",
                str(source.resolve()),
                str(raw_path),
            ]
        else:
            args = [
                "gdalwarp",
                "-q",
                "-overwrite",
                "-t_srs",
                "EPSG:4326",
                "-of",
                "ENVI",
                "-ot",
                "Float32",
                "-co",
                "INTERLEAVE=BSQ",
                "-r",
                "bilinear",
                str(source.resolve()),
                str(raw_path),
            ]
        # GDAL 子进程错误/取消原样透传（不包装成 GravityFieldError，避免丢失取消类型）。
        run_gdal(args)
        _check_cancel(cancel_check)
        if not raw_path.is_file():
            raise GravityFieldError("GDAL 未生成 ENVI 原始数据文件，无法读取 GeoTIFF 数值")
        out_info = load_gdal_json(
            run_gdal(["gdalinfo", "-json", str(raw_path.resolve())]).stdout,
            tool="gdalinfo",
        )
        out_size = out_info.get("size")
        out_bands = out_info.get("bands")
        if (
            not isinstance(out_size, (list, tuple))
            or len(out_size) < 2
            or any(isinstance(item, bool) or not isinstance(item, int) for item in out_size[:2])
        ):
            raise GravityFieldError("无法从 gdalinfo 读取转换后栅格尺寸")
        out_width, out_height = int(out_size[0]), int(out_size[1])
        if not isinstance(out_bands, list) or len(out_bands) != band_count:
            raise GravityFieldError("GDAL 输出栅格波段数与源 GeoTIFF 不一致，无法确定历元数量")
        out_gt_raw = out_info.get("geoTransform")
        if (
            not isinstance(out_gt_raw, (list, tuple))
            or len(out_gt_raw) != 6
            or any(
                isinstance(item, bool)
                or not isinstance(item, (int, float))
                or not math.isfinite(float(item))
                for item in out_gt_raw
            )
        ):
            raise GravityFieldError("GDAL 输出的栅格缺少有效 geoTransform")
        out_gt = [float(item) for item in out_gt_raw]
        if not (
            abs(out_gt[2]) <= 1e-9 and abs(out_gt[4]) <= 1e-9 and out_gt[1] > 0 and out_gt[5] < 0
        ):
            raise GravityFieldError("GDAL 输出的栅格不是北向上、经度升序的规则网格，无法写入标准帧")
        out_crs = out_info.get("coordinateSystem")
        out_srid = extract_epsg(out_crs if isinstance(out_crs, Mapping) else None)
        bbox: tuple[float, float, float, float] | None = bbox_from_geojson_geometry(
            out_info.get("wgs84Extent")
            if isinstance(out_info.get("wgs84Extent"), Mapping)
            else None
        )
        if bbox is None and out_srid in (None, 4326):
            bbox = bbox_from_corners(
                out_info.get("cornerCoordinates")
                if isinstance(out_info.get("cornerCoordinates"), Mapping)
                else None
            )
        if bbox is None:
            raise GravityFieldError("无法从 GeoTIFF 计算 WGS84 经纬度范围")
        bbox = _validate_bbox(bbox, what="GeoTIFF 的 WGS84 范围")

        out_nodata: list[float] = []
        for band in out_bands:
            if not isinstance(band, Mapping):
                continue
            nodata = band.get("noDataValue")
            if isinstance(nodata, (int, float)) and not isinstance(nodata, bool):
                out_nodata.append(float(nodata))
        nodata_values = list(dict.fromkeys([*source_nodata, *out_nodata]))

        try:
            raw_bytes = raw_path.read_bytes()
        except OSError as exc:
            raise GravityFieldError(f"读取 ENVI 原始数据失败: {exc}") from exc
        expected_bytes = out_width * out_height * band_count * 4
        if len(raw_bytes) != expected_bytes:
            raise GravityFieldError(
                f"ENVI 原始数据长度 {len(raw_bytes)} 与栅格 {out_width}x{out_height}x{band_count} "
                f"波段不一致（期望 {expected_bytes} 字节）"
            )
        file_byte_order = _read_envi_byte_order(raw_path)
        values = array("f")
        values.frombytes(raw_bytes)
        host_little = sys.byteorder == "little"
        if (file_byte_order == 0) != host_little:
            values.byteswap()

        descriptions: list[str] = []
        for index, band in enumerate(out_bands):
            description = ""
            if isinstance(band, Mapping):
                description = _first_text(band.get("description")) or ""
            if not description or re.fullmatch(r"Band\s*\d+", description):
                description = f"Band {index + 1}"
            descriptions.append(description)

        plane = out_width * out_height
        epochs: list[GravityEpoch] = []
        for band_index in range(band_count):
            _check_cancel(cancel_check)
            band_values = _mask_tiff_values(
                values[band_index * plane : (band_index + 1) * plane], nodata_values
            )
            description = descriptions[band_index]
            iso_time = _iso_from_text(description)
            epochs.append(
                GravityEpoch(
                    values=band_values,
                    time=iso_time,
                    label=iso_time or description,
                )
            )
        tiff_meta = _collect_tiff_metadata(source_info)
        if not tiff_meta:
            tiff_meta = _collect_tiff_metadata(out_info)
        unit, field_type, quantity = resolve_metadata(
            unit=tiff_meta.get("unit"),
            quantity=tiff_meta.get("quantity"),
            field_type=tiff_meta.get("field_type"),
        )
        metadata: dict[str, Any] = {
            "driver": _first_text(source_info.get("driverShortName")) or "GTiff",
            "bandCount": band_count,
            "sourceSrid": source_srid,
            "warpedToWgs84": not north_up_4326,
            "resampling": None if north_up_4326 else "bilinear",
            "bandLabels": descriptions,
        }
        metadata = {key: value for key, value in metadata.items() if value is not None}
        gravity = GravityField(
            width=out_width,
            height=out_height,
            bbox=bbox,
            epochs=epochs,
            field_type=field_type,
            quantity=quantity,
            unit=unit,
            source_format="geotiff",
            spacing=(out_gt[1], abs(out_gt[5])),
            warnings=[],
            metadata=metadata,
            explicit=_explicit_metadata(tiff_meta),
        )
        _ensure_finite_epochs(gravity)
        return gravity
    finally:
        shutil.rmtree(work, ignore_errors=True)


__all__ = [
    "DATA_SUFFIXES",
    "DEFAULT_FIELD_TYPE",
    "DEFAULT_QUANTITY",
    "DEFAULT_UNIT",
    "GENERATOR",
    "GFC_DEFAULT_HEIGHT",
    "GFC_DEFAULT_WIDTH",
    "GFC_MAX_DEGREE_CAP",
    "SCHEMA_VERSION",
    "SUPPORTED_SUFFIXES",
    "ZIP_FORMAT_PRIORITY",
    "ZIP_METADATA_JSON_STEMS",
    "ArtifactBundle",
    "FrameSummary",
    "GravityEpoch",
    "GravityField",
    "GravityFieldError",
    "NcDataset",
    "NcVariable",
    "build_artifact",
    "build_dataset_meta",
    "load_zip_field",
    "normalise_grid",
    "parse_csv",
    "parse_geotiff",
    "parse_json",
    "parse_netcdf",
    "parse_netcdf_classic",
    "parse_spherical_harmonics",
    "resolve_metadata",
]
