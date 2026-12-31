"""``build_geology_model`` 的校验、层位建模与产物编码核心。

本模块不访问数据库 / 对象存储，也不启动子进程：输入为 :class:`RawTables`
（``geology_input`` 解析的规范字段表）与 :class:`GeologyParams`，输出为一份
完整的内存产物（manifest / boreholes / GLB / surfaces.bin）及回写摘要。

处理流程
========

1. **强质检**：解析孔口表与分层表、主键唯一、外键完整、孔内层序严格唯一、
   跨孔同层位名称 / 岩性一致、深度满足 ``0 <= top_depth < bottom_depth <=
   total_depth`` 且相邻层不重叠；缺芯（孔口、层间、孔底）只产生 Warning。
   至少 3 个非共线钻孔，否则拒绝建模。
2. **坐标归一**：所有孔口按显式 ``params_json.srid`` 转为 WGS84；质心（经纬度
   与孔口高程均值）作为 ``origin``。局部 ENU 采用切平面近似：东 / 北由
   WGS84 椭球面投影到 origin 切平面（米），Up = 高程 - ``origin.alt``。
   glTF 局部坐标遵循 ``+X=East, +Y=Up, -Z=North``。
3. **全局层序**：每孔内按 ``layer_seq`` 建立相邻层位先后约束，再作拓扑排序；
   跨孔顺序冲突（出现环）时拒绝。缺失地层通过共享界面插值自然尖灭。
4. **界面插值**：为每个孔推导 ``n+1`` 个地层层序界面（顶面、层间界面、底面）
   的高程，再用 ``kriging``（默认）/``rbf``/``idw`` 在规则网格上插值；随后
   逐格网自上而下执行 ``B[k] = min(B[k], B[k-1])``，从数学上杜绝顶底面穿插，
   缺失地层在对应钻孔处厚度严格为零。所有界面在每个钻孔均参与插值。
5. **产物**：``manifest.json``、``boreholes.json``、``model.glb``、
   ``strata/{index}_{stratumCode}.glb``、``surfaces.bin``。

``surfaces.bin`` 布局（写入 manifest 的 ``surfaces`` 与 ``grid`` 元数据）
-----------------------------------------------------------------------

- 小端 Float32，无文件头，C 行优先（row-major）；
- 形状 ``[stratumCount, 2, gridSize, gridSize]``；
- 维度 0：按全局层序的地层（与 ``manifest.strata[]`` 顺序一致）；
- 维度 1：``[top, bottom]``，均为**绝对高程**（米）；
- 维度 2：行，自北向南（row 0 为最北）；
- 维度 3：列，自西向东（col 0 为最西）。

精度说明：模型几何使用 Local ENU 切平面（不引入大坐标抖动）；在数十公里
范围内与严格 ECEF ENU 的平面偏差可忽略。所有垂直钻孔的顶底使用同一水平
位置，层位仅沿 Up 方向变化。
"""

from __future__ import annotations

import heapq
import itertools
import json
import math
from array import array
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from gis_processor.handlers.geology_crs import (
    CrsError,
    EnuProjector,
    is_supported_srid,
    parse_srid,
    to_wgs84,
)
from gis_processor.handlers.geology_input import RawTables
from gis_processor.handlers.geology_interp import (
    DEFAULT_BUFFER_RATIO,
    DEFAULT_GRID_SIZE,
    DEFAULT_INTERPOLATION,
    GeologyInterpError,
    build_grid,
    interpolate_field,
)
from gis_processor.handlers.geology_mesh import (
    GeologyMeshError,
    StratumMesh,
    build_mesh,
    default_color,
    encode_glb,
    stratum_path,
)

KIND = "geology_model"
GENERATOR = "build_geology_model"
SCHEMA_VERSION = "1.0"

ALLOWED_INTERPOLATIONS: tuple[str, ...] = ("kriging", "rbf", "idw")
ALLOWED_HOLE_TYPES: frozenset[str] = frozenset({"geotechnical", "hydro", "exploration", "other"})

# 与控制面 GisJobServiceImpl.prepareBuildGeologyModelJob 的 gridSize=10..500 /
# bufferRatio=0..1 保持一致（worker 侧下限放宽到 2，便于小范围/测试网格）。
_MAX_GRID_SIZE = 500
_MAX_BUFFER_RATIO = 1.0
_DEPTH_EPS = 1e-9


class GeologyError(ValueError):
    """地质数据校验或建模失败（Handler 转为中文 ``HandlerError``）。"""


# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GeologyParams:
    """``build_geology_model`` 已校验的建模参数。"""

    srid: int
    interpolation: str = DEFAULT_INTERPOLATION
    grid_size: int = DEFAULT_GRID_SIZE
    buffer_ratio: float = DEFAULT_BUFFER_RATIO
    scheme_id: Any = None

    def parameters_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "srid": self.srid,
            "interpolation": self.interpolation,
            "gridSize": self.grid_size,
            "bufferRatio": self.buffer_ratio,
        }
        if self.scheme_id is not None:
            result["schemeId"] = self.scheme_id
        return result


def _first_present(mapping: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return None


def _parse_interpolation(value: Any) -> str:
    if value is None:
        return DEFAULT_INTERPOLATION
    if not isinstance(value, str) or not value.strip():
        raise GeologyError(
            f"参数 interpolation 必须是 {' / '.join(ALLOWED_INTERPOLATIONS)} 之一，收到 {value!r}"
        )
    normalized = value.strip().lower().replace("-", "_")
    aliases = {
        "ordinary_kriging": "kriging",
        "ordinarykriging": "kriging",
        "thin_plate_spline": "rbf",
        "thinplatespline": "rbf",
        "tps": "rbf",
        "inverse_distance_weighting": "idw",
        "inverse_distance": "idw",
    }
    normalized = aliases.get(normalized, normalized)
    if normalized not in ALLOWED_INTERPOLATIONS:
        raise GeologyError(
            f"参数 interpolation 仅支持 {' / '.join(ALLOWED_INTERPOLATIONS)}，收到 {value!r}"
        )
    return normalized


def _parse_grid_size(value: Any) -> int:
    if value is None:
        return DEFAULT_GRID_SIZE
    if isinstance(value, bool) or not isinstance(value, int):
        raise GeologyError(f"参数 gridSize 必须是 2..{_MAX_GRID_SIZE} 的整数，收到 {value!r}")
    if not 2 <= value <= _MAX_GRID_SIZE:
        raise GeologyError(f"参数 gridSize={value} 超出允许范围 2..{_MAX_GRID_SIZE}")
    return int(value)


def _parse_buffer_ratio(value: Any) -> float:
    if value is None:
        return DEFAULT_BUFFER_RATIO
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GeologyError(f"参数 bufferRatio 必须是 0..{_MAX_BUFFER_RATIO} 的数值，收到 {value!r}")
    ratio = float(value)
    if not math.isfinite(ratio):
        raise GeologyError("参数 bufferRatio 必须是有限数值")
    if ratio < 0.0 or ratio > _MAX_BUFFER_RATIO:
        raise GeologyError(f"参数 bufferRatio={ratio:g} 超出允许范围 0..{_MAX_BUFFER_RATIO:g}")
    return ratio


def parse_geology_params(params: Any) -> GeologyParams:
    """解析 ``params_json``；``srid`` 必须显式提供，其余参数有默认值。"""

    mapping: Mapping[str, Any] = params if isinstance(params, Mapping) else {}
    raw_srid = _first_present(mapping, "srid", "sourceSrid", "source_srid")
    if raw_srid is None:
        raise GeologyError("缺少必需的 params_json.srid（源坐标系 EPSG 编号）")
    try:
        srid = parse_srid(raw_srid)
    except CrsError as exc:
        raise GeologyError(str(exc)) from exc
    if not is_supported_srid(srid):
        raise GeologyError(
            f"不支持的源坐标系 EPSG:{srid}；支持 EPSG:4326/4490/3857、"
            "WGS84 UTM 326xx/327xx 与 CGCS2000 高斯-克吕格 4491–4554"
        )
    interpolation = _parse_interpolation(
        _first_present(mapping, "interpolation", "method", "interpolationMethod")
    )
    grid_size = _parse_grid_size(_first_present(mapping, "gridSize", "grid_size"))
    buffer_ratio = _parse_buffer_ratio(_first_present(mapping, "bufferRatio", "buffer_ratio"))
    return GeologyParams(
        srid=srid,
        interpolation=interpolation,
        grid_size=grid_size,
        buffer_ratio=buffer_ratio,
        scheme_id=_first_present(mapping, "schemeId", "scheme_id"),
    )


# ---------------------------------------------------------------------------
# 原始表解析
# ---------------------------------------------------------------------------


def _text(row: Mapping[str, Any], key: str) -> str | None:
    value = row.get(key)
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value).strip()
    return text or None


def _required_text(row: Mapping[str, Any], key: str, where: str) -> str:
    value = _text(row, key)
    if value is None:
        raise GeologyError(f"{where}缺少必填字段 {key}")
    return value


def _number(value: Any, *, where: str, key: str) -> float:
    if value is None:
        raise GeologyError(f"{where}缺少必填数值字段 {key}")
    if isinstance(value, bool):
        raise GeologyError(f"{where}字段 {key} 不是合法数值: {value!r}")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise GeologyError(f"{where}缺少必填数值字段 {key}")
        try:
            number = float(text)
        except ValueError as exc:
            raise GeologyError(f"{where}字段 {key} 不是合法数值: {value!r}") from exc
    elif isinstance(value, (int, float)):
        number = float(value)
    else:
        raise GeologyError(f"{where}字段 {key} 不是合法数值: {value!r}")
    if not math.isfinite(number):
        raise GeologyError(f"{where}字段 {key} 不能是 NaN/Infinity")
    return number


def _integer(value: Any, *, where: str, key: str) -> int:
    if value is None:
        raise GeologyError(f"{where}缺少必填整数字段 {key}")
    if isinstance(value, bool):
        raise GeologyError(f"{where}字段 {key} 不是合法整数: {value!r}")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise GeologyError(f"{where}缺少必填整数字段 {key}")
        try:
            number = float(text)
        except ValueError as exc:
            raise GeologyError(f"{where}字段 {key} 不是合法整数: {value!r}") from exc
    elif isinstance(value, (int, float)):
        number = float(value)
    else:
        raise GeologyError(f"{where}字段 {key} 不是合法整数: {value!r}")
    if not math.isfinite(number) or not number.is_integer():
        raise GeologyError(f"{where}字段 {key} 必须是整数，收到 {value!r}")
    return int(number)


@dataclass(frozen=True, slots=True)
class StrataLayer:
    """一层标准化分层记录（深度自孔口向下为正）。"""

    hole_id: str
    layer_seq: int
    stratum_code: str
    stratum_name: str
    lithology_code: str | None
    top_depth: float
    bottom_depth: float
    geologic_age: str | None = None
    genesis: str | None = None
    description: str | None = None


@dataclass(frozen=True, slots=True)
class _CollarFields:
    hole_id: str
    hole_name: str | None
    hole_type: str | None
    x: float
    y: float
    elevation: float
    total_depth: float
    vertical_datum: str | None
    survey_date: str | None
    remarks: str | None


def _parse_collar_row(row: Mapping[str, Any], where: str) -> _CollarFields:
    hole_id = _required_text(row, "hole_id", where)
    hole_type_raw = _text(row, "hole_type")
    hole_type: str | None = None
    if hole_type_raw is not None:
        hole_type = hole_type_raw.lower()
        if hole_type not in ALLOWED_HOLE_TYPES:
            allowed = " / ".join(sorted(ALLOWED_HOLE_TYPES))
            raise GeologyError(
                f"{where}（钻孔 {hole_id}）hole_type={hole_type_raw!r} 非法，仅支持 {allowed}"
            )
    survey_date = _text(row, "survey_date")
    if survey_date is not None:
        survey_date = _normalise_date(survey_date, where=where, hole_id=hole_id)
    return _CollarFields(
        hole_id=hole_id,
        hole_name=_text(row, "hole_name"),
        hole_type=hole_type,
        x=_number(row.get("x"), where=where, key="x"),
        y=_number(row.get("y"), where=where, key="y"),
        elevation=_number(row.get("elevation"), where=where, key="elevation"),
        total_depth=_number(row.get("total_depth"), where=where, key="total_depth"),
        vertical_datum=_text(row, "vertical_datum"),
        survey_date=survey_date,
        remarks=_text(row, "remarks"),
    )


def _normalise_date(value: str, *, where: str, hole_id: str) -> str:
    """接受 ISO ``YYYY-MM-DD``，并宽容转换 ``YYYY/M/D`` 等常见写法。"""

    text = value.strip()
    try:
        if len(text) >= 10 and text[4] in "-/" and text[7] in "-/":
            year, month, day = (int(part) for part in text[:10].replace("/", "-").split("-"))
        else:
            parts = text.replace("/", "-").split("-")
            if len(parts) != 3:
                raise ValueError
            year, month, day = (int(part) for part in parts)
        return date(year, month, day).isoformat()
    except (TypeError, ValueError) as exc:
        raise GeologyError(
            f"{where}（钻孔 {hole_id}）survey_date={value!r} 不是合法日期（应为 YYYY-MM-DD）"
        ) from exc


def _parse_layer_row(row: Mapping[str, Any], where: str) -> StrataLayer:
    hole_id = _required_text(row, "hole_id", where)
    layer_seq = _integer(row.get("layer_seq"), where=where, key="layer_seq")
    if layer_seq <= 0:
        raise GeologyError(f"{where}（钻孔 {hole_id}）layer_seq 必须为正整数，收到 {layer_seq}")
    stratum_code = _required_text(row, "stratum_code", where)
    stratum_name = _required_text(row, "stratum_name", where)
    top_depth = _number(row.get("top_depth"), where=where, key="top_depth")
    bottom_depth = _number(row.get("bottom_depth"), where=where, key="bottom_depth")
    return StrataLayer(
        hole_id=hole_id,
        layer_seq=layer_seq,
        stratum_code=stratum_code,
        stratum_name=stratum_name,
        lithology_code=_text(row, "lithology_code"),
        top_depth=top_depth,
        bottom_depth=bottom_depth,
        geologic_age=_text(row, "geologic_age"),
        genesis=_text(row, "genesis"),
        description=_text(row, "description"),
    )


def _parse_tables(raw: RawTables) -> tuple[list[_CollarFields], list[StrataLayer]]:
    """把规范原始行解析为孔口与分层记录；单表时合并重复孔口字段。"""

    if raw.mode == "single_table":
        collar_by_id: dict[str, _CollarFields] = {}
        collar_order: list[str] = []
        layers: list[StrataLayer] = []
        for index, row in enumerate(raw.collar_rows):
            where = f"单表第 {index + 2} 行"
            collar = _parse_collar_row(row, where)
            layer = _parse_layer_row(row, where)
            existing = collar_by_id.get(collar.hole_id)
            if existing is None:
                collar_by_id[collar.hole_id] = collar
                collar_order.append(collar.hole_id)
            else:
                collar_by_id[collar.hole_id] = _merge_flat_collar(existing, collar, where=where)
            layers.append(layer)
        return [collar_by_id[hole_id] for hole_id in collar_order], layers

    collars: list[_CollarFields] = []
    for index, row in enumerate(raw.collar_rows):
        collars.append(_parse_collar_row(row, f"孔口表第 {index + 2} 行"))
    layers = [
        _parse_layer_row(row, f"分层表第 {index + 2} 行")
        for index, row in enumerate(raw.strata_rows)
    ]
    return collars, layers


def _merge_flat_collar(
    existing: _CollarFields, current: _CollarFields, *, where: str
) -> _CollarFields:
    """单表重复携带的孔口字段：必填项必须一致，可选项补全或保持一致。"""

    for field_name in ("x", "y", "elevation", "total_depth"):
        left = getattr(existing, field_name)
        right = getattr(current, field_name)
        if not math.isclose(left, right, rel_tol=0.0, abs_tol=1e-9):
            raise GeologyError(
                f"{where}（钻孔 {existing.hole_id}）重复的孔口字段 {field_name} 不一致："
                f"{left!r} != {right!r}"
            )
    merged: dict[str, Any] = {}
    for field_name in ("hole_name", "hole_type", "vertical_datum", "survey_date", "remarks"):
        left = getattr(existing, field_name)
        right = getattr(current, field_name)
        if left is not None and right is not None and left != right:
            raise GeologyError(
                f"{where}（钻孔 {existing.hole_id}）重复的孔口字段 {field_name} 不一致："
                f"{left!r} != {right!r}"
            )
        merged[field_name] = left if left is not None else right
    return _CollarFields(
        hole_id=existing.hole_id,
        x=existing.x,
        y=existing.y,
        elevation=existing.elevation,
        total_depth=existing.total_depth,
        **merged,
    )


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Origin:
    """地理锚点（WGS84 经纬度 + 高程均值，米）。"""

    lng: float
    lat: float
    alt: float

    def to_dict(self) -> dict[str, float]:
        return {"lng": self.lng, "lat": self.lat, "alt": self.alt}


@dataclass(frozen=True, slots=True)
class StratumDefinition:
    """按全局层序排列的地层定义（``index`` 从 1 开始）。"""

    index: int
    stratum_code: str
    stratum_name: str
    lithology_code: str | None = None


@dataclass(frozen=True, slots=True)
class BoreholeRecord:
    """质检通过并完成 WGS84 / Local ENU 归一化的钻孔。"""

    hole_id: str
    hole_name: str | None
    hole_type: str | None
    x: float
    y: float
    elevation: float
    total_depth: float
    vertical_datum: str | None
    survey_date: str | None
    remarks: str | None
    lng: float
    lat: float
    east: float
    north: float
    up: float
    layers: tuple[StrataLayer, ...]
    boundary_depths: tuple[float, ...]
    survey: tuple[Any, ...] = ()


@dataclass(frozen=True, slots=True)
class GeologyData:
    """归一化后的建模输入（无 IO 依赖）。"""

    boreholes: tuple[BoreholeRecord, ...]
    strata: tuple[StratumDefinition, ...]
    origin: Origin
    srid: int
    raw: RawTables
    warnings: tuple[str, ...] = ()
    layer_colors: dict[int, tuple[float, float, float]] = field(default_factory=dict)


def _convex_hull(points: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """Andrew 单调链凸包（逆时针）；用于非共线校验。"""

    unique = sorted(set(points))
    if len(unique) <= 1:
        return unique

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for point in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0.0:
            lower.pop()
        lower.append(point)
    upper: list[tuple[float, float]] = []
    for point in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0.0:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]


def _check_non_collinear(points: Sequence[tuple[float, float]], *, label: str = "钻孔坐标") -> None:
    if len(points) < 3:
        raise GeologyError("至少需要 3 个非共线钻孔才能构建立体地质模型")
    # 先平移到质心附近再求凸包，避免投影坐标（数十万 / 数百万米）相减时损失精度。
    center_x = sum(point[0] for point in points) / len(points)
    center_y = sum(point[1] for point in points) / len(points)
    centered = [(point[0] - center_x, point[1] - center_y) for point in points]
    hull = _convex_hull(centered)
    if len(hull) < 3:
        raise GeologyError(f"至少需要 3 个非共线钻孔（当前{label}共线或重合）")
    area = 0.0
    for index, (x1, y1) in enumerate(hull):
        x2, y2 = hull[(index + 1) % len(hull)]
        area += x1 * y2 - x2 * y1
    area = abs(area) * 0.5
    xs = [point[0] for point in centered]
    ys = [point[1] for point in centered]
    span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    if area <= 1e-10 * span * span:
        raise GeologyError(f"至少需要 3 个非共线钻孔（当前{label}共线或近似共线）")


def _resolve_global_order(
    collars: Sequence[_CollarFields],
    layers_by_hole: Mapping[str, list[StrataLayer]],
) -> tuple[list[StratumDefinition], dict[str, tuple[float, ...]]]:
    """拓扑排序求全局层序，并为每孔推导 n+1 个界面深度。"""

    total_depth_by_hole = {collar.hole_id: collar.total_depth for collar in collars}
    name_by_code: dict[str, str] = {}
    lithology_by_code: dict[str, str | None] = {}
    norm_top_samples: dict[str, list[float]] = defaultdict(list)
    top_samples: dict[str, list[float]] = defaultdict(list)
    seq_samples: dict[str, list[int]] = defaultdict(list)
    edges: dict[str, set[str]] = defaultdict(set)
    indegree: dict[str, int] = defaultdict(int)
    all_codes: set[str] = set()

    for hole_id, layers in layers_by_hole.items():
        if not layers:
            # 无分层记录的钻孔不参与界面/厚度采样；其 WGS84 / ENU 信息仍保留在
            # boreholes.json 中，由调用方以 Warning 提示。
            continue
        total_depth = total_depth_by_hole[hole_id]
        for layer in layers:
            code = layer.stratum_code
            all_codes.add(code)
            previous_name = name_by_code.get(code)
            if previous_name is not None and previous_name != layer.stratum_name:
                raise GeologyError(
                    f"地层代号 {code!r} 跨孔名称不一致："
                    f"{previous_name!r} != {layer.stratum_name!r}（钻孔 {hole_id}）"
                )
            name_by_code[code] = layer.stratum_name
            previous_lith = lithology_by_code.get(code)
            if layer.lithology_code is not None:
                if previous_lith is not None and previous_lith != layer.lithology_code:
                    raise GeologyError(
                        f"地层代号 {code!r} 跨孔 lithology_code 不一致："
                        f"{previous_lith!r} != {layer.lithology_code!r}（钻孔 {hole_id}）"
                    )
                lithology_by_code[code] = layer.lithology_code
            else:
                lithology_by_code.setdefault(code, None)
            norm_top_samples[code].append(layer.top_depth / total_depth)
            top_samples[code].append(layer.top_depth)
            seq_samples[code].append(layer.layer_seq)

        codes = [layer.stratum_code for layer in layers]
        for upper, lower in itertools.pairwise(codes):
            if lower not in edges[upper]:
                edges[upper].add(lower)
                indegree[lower] += 1
            edges.setdefault(lower, set())

    for code in all_codes:
        edges.setdefault(code, set())
        indegree.setdefault(code, 0)

    def priority(code: str) -> tuple[float, float, int, str]:
        norm_tops = norm_top_samples.get(code) or [1.0]
        tops = top_samples.get(code) or [math.inf]
        seqs = seq_samples.get(code) or [10**9]
        return (
            sum(norm_tops) / len(norm_tops),
            sum(tops) / len(tops),
            min(seqs),
            code,
        )

    ready: list[tuple[tuple[float, float, int, str], str]] = []
    for code, degree in indegree.items():
        if degree == 0:
            heapq.heappush(ready, (priority(code), code))
    ordered_codes: list[str] = []
    while ready:
        _, code = heapq.heappop(ready)
        ordered_codes.append(code)
        for lower in sorted(edges[code]):
            indegree[lower] -= 1
            if indegree[lower] == 0:
                heapq.heappush(ready, (priority(lower), lower))
    if len(ordered_codes) != len(all_codes):
        remaining = sorted(code for code in all_codes if code not in set(ordered_codes))
        raise GeologyError(
            "跨孔地层顺序存在冲突（layer_seq 先后关系形成环），无法确定全局层序；"
            f"涉及地层: {', '.join(remaining)}"
        )

    strata = [
        StratumDefinition(
            index=index + 1,
            stratum_code=code,
            stratum_name=name_by_code[code],
            lithology_code=lithology_by_code.get(code),
        )
        for index, code in enumerate(ordered_codes)
    ]
    boundaries: dict[str, tuple[float, ...]] = {}
    for hole_id, layers in layers_by_hole.items():
        if not layers:
            continue
        boundaries[hole_id] = _hole_boundary_depths(
            hole_id, layers, ordered_codes, total_depth_by_hole[hole_id]
        )
    return strata, boundaries


def _hole_boundary_depths(
    hole_id: str,
    layers: Sequence[StrataLayer],
    ordered_codes: Sequence[str],
    total_depth: float,
) -> tuple[float, ...]:
    """为单个钻孔推导界面深度（米，自孔口向下）。

    - 完整孔：界面即相邻层顶 / 底深度，与实测一致；
    - 缺失地层块：界面与上覆最近实测层底（顶部缺失时为下伏首层顶）重合，厚度为零；
    - 缺芯间隙：忽略间隙，下伏分层上移贴合上覆层底（仍输出 Warning）。
    """

    count = len(ordered_codes)
    by_code = {layer.stratum_code: layer for layer in layers}
    present = [index for index, code in enumerate(ordered_codes) if code in by_code]
    if not present:
        raise GeologyError(f"钻孔 {hole_id} 缺少任何地层分层记录")
    depths: list[float | None] = [None] * (count + 1)

    first = present[0]
    first_top = by_code[ordered_codes[first]].top_depth
    for index in range(0, first + 1):
        depths[index] = first_top

    for position, upper_index in enumerate(present):
        upper = by_code[ordered_codes[upper_index]]
        if position + 1 < len(present):
            lower_index = present[position + 1]
            for boundary_index in range(upper_index + 1, lower_index + 1):
                depths[boundary_index] = upper.bottom_depth
        else:
            for boundary_index in range(upper_index + 1, count + 1):
                depths[boundary_index] = upper.bottom_depth

    if any(value is None for value in depths):
        raise GeologyError(f"钻孔 {hole_id} 的界面深度推导失败（内部错误）")
    result = [float(value) for value in depths]  # type: ignore[arg-type]
    for index in range(count):
        if result[index] > result[index + 1] + _DEPTH_EPS:
            raise GeologyError(
                f"钻孔 {hole_id} 的层序与深度不一致：界面 {index} 深度 {result[index]:g} m "
                f"大于下一界面 {result[index + 1]:g} m"
            )
    if result[0] < -_DEPTH_EPS or result[-1] > total_depth + 1e-6:
        raise GeologyError(
            f"钻孔 {hole_id} 的层序界面深度超出 [0, total_depth={total_depth:g}] 范围"
        )
    return tuple(result)


def build_geology_data(raw: RawTables, params: GeologyParams) -> GeologyData:
    """执行全部强制质检、坐标归一化与层序推导。"""

    if not raw.collar_rows:
        raise GeologyError("孔口表没有数据行")
    if not raw.strata_rows:
        raise GeologyError("分层表没有数据行")
    collars, layers = _parse_tables(raw)

    # ---- 主键唯一 / 外键完整 -------------------------------------------------
    collar_by_id: dict[str, _CollarFields] = {}
    for collar in collars:
        if collar.hole_id in collar_by_id:
            raise GeologyError(f"孔口表 hole_id 重复（主键不唯一）: {collar.hole_id!r}")
        if collar.total_depth <= 0:
            raise GeologyError(
                f"钻孔 {collar.hole_id} 的 total_depth 必须大于 0，收到 {collar.total_depth:g}"
            )
        collar_by_id[collar.hole_id] = collar

    layers_by_hole: dict[str, list[StrataLayer]] = {hole_id: [] for hole_id in collar_by_id}
    for layer in layers:
        if layer.hole_id not in collar_by_id:
            raise GeologyError(
                f"分层表引用了孔口表中不存在的钻孔（外键不完整）: hole_id={layer.hole_id!r}"
            )
        layers_by_hole[layer.hole_id].append(layer)
    warnings: list[str] = list(dict.fromkeys(raw.warnings))
    if params.srid in (4214, 4610):
        warnings.append(
            f"源坐标系 EPSG:{params.srid} 按经纬度直通 WGS84，未提供/应用基准面转换参数；"
            "跨基准面绝对位置可能存在数十米系统差，请在控制面确认 CRS 选用"
        )
    missing_layers = [hole_id for hole_id, items in layers_by_hole.items() if not items]
    if len(missing_layers) == len(layers_by_hole):
        raise GeologyError("所有钻孔均缺少分层记录，无法建模")
    for hole_id in missing_layers:
        warnings.append(f"钻孔 {hole_id} 无任何地层分层记录（已从层位插值采样中排除，不阻断建模）")

    # ---- 孔内层序与深度拓扑 --------------------------------------------------
    for hole_id, hole_layers in layers_by_hole.items():
        if not hole_layers:
            continue
        hole_layers.sort(key=lambda item: item.layer_seq)
        seen_seq: set[int] = set()
        seen_code: set[str] = set()
        for layer in hole_layers:
            if layer.layer_seq in seen_seq:
                raise GeologyError(
                    f"钻孔 {hole_id} 的 layer_seq 重复: {layer.layer_seq}（孔内层序必须唯一递增）"
                )
            seen_seq.add(layer.layer_seq)
            if layer.stratum_code in seen_code:
                raise GeologyError(
                    f"钻孔 {hole_id} 内 stratum_code 重复: {layer.stratum_code!r}"
                    "（同一层位只能出现一次；如需细分请使用不同代号）"
                )
            seen_code.add(layer.stratum_code)

        total_depth = collar_by_id[hole_id].total_depth
        previous: StrataLayer | None = None
        for layer in hole_layers:
            if layer.top_depth < -_DEPTH_EPS:
                raise GeologyError(
                    f"钻孔 {hole_id} 第 {layer.layer_seq} 层 "
                    f"top_depth={layer.top_depth:g} 不能小于 0"
                )
            if layer.bottom_depth <= layer.top_depth:
                raise GeologyError(
                    f"钻孔 {hole_id} 第 {layer.layer_seq} 层深度非法："
                    f"top_depth={layer.top_depth:g} 必须小于 bottom_depth={layer.bottom_depth:g}"
                )
            if layer.bottom_depth > total_depth + _DEPTH_EPS:
                raise GeologyError(
                    f"钻孔 {hole_id} 第 {layer.layer_seq} 层 bottom_depth={layer.bottom_depth:g} "
                    f"超过 total_depth={total_depth:g}"
                )
            if previous is not None:
                if previous.bottom_depth > layer.top_depth + _DEPTH_EPS:
                    raise GeologyError(
                        f"钻孔 {hole_id} 分层重叠：第 {previous.layer_seq} 层底 "
                        f"{previous.bottom_depth:g} m > 第 {layer.layer_seq} 层顶 "
                        f"{layer.top_depth:g} m"
                    )
                if previous.bottom_depth < layer.top_depth - _DEPTH_EPS:
                    gap = layer.top_depth - previous.bottom_depth
                    warnings.append(
                        f"钻孔 {hole_id} 第 {previous.layer_seq} 层底 {previous.bottom_depth:g} m "
                        f"与第 {layer.layer_seq} 层顶 {layer.top_depth:g} m 之间存在缺芯 "
                        f"{gap:.3f} m（已平滑处理，不阻断建模）"
                    )
            previous = layer

        first = hole_layers[0]
        if first.top_depth > _DEPTH_EPS:
            warnings.append(
                f"钻孔 {hole_id} 孔口至首层顶（0–{first.top_depth:g} m）存在缺芯 "
                f"{first.top_depth:.3f} m（不阻断建模）"
            )
        last = hole_layers[-1]
        if last.bottom_depth < total_depth - _DEPTH_EPS:
            gap = total_depth - last.bottom_depth
            warnings.append(
                f"钻孔 {hole_id} 最后层底 {last.bottom_depth:g} m 至终孔 {total_depth:g} m "
                f"存在底部缺芯 {gap:.3f} m（不阻断建模）"
            )

    # ---- 全局层序 -----------------------------------------------------------
    strata, boundaries = _resolve_global_order(collars, layers_by_hole)

    # ---- 坐标转换 + origin --------------------------------------------------
    transformed: list[tuple[_CollarFields, float, float]] = []
    for collar in collars:
        try:
            lng, lat = to_wgs84(collar.x, collar.y, params.srid)
        except CrsError as exc:
            raise GeologyError(
                f"钻孔 {collar.hole_id} 坐标转换失败（srid={params.srid}）: {exc}"
            ) from exc
        if not (math.isfinite(lng) and math.isfinite(lat)):
            raise GeologyError(f"钻孔 {collar.hole_id} 转换后的 WGS84 坐标为非有限值")
        transformed.append((collar, lng, lat))
    origin = Origin(
        lng=sum(item[1] for item in transformed) / len(transformed),
        lat=sum(item[2] for item in transformed) / len(transformed),
        alt=sum(item[0].elevation for item in transformed) / len(transformed),
    )
    projector = EnuProjector(origin.lng, origin.lat, origin.alt)

    records: list[BoreholeRecord] = []
    enu_points: list[tuple[float, float]] = []
    modeled_source_points: list[tuple[float, float]] = []
    for collar, lng, lat in transformed:
        # 水平坐标在 origin 高程的切平面上计算；Up 取相对 origin.alt 的米制高程差，
        # 使垂直钻孔各深度共用同一水平位置，并与 unproject(east, north, 0) 互逆。
        east, north, _ = projector.project(lng, lat, origin.alt)
        up = collar.elevation - origin.alt
        if not all(math.isfinite(value) for value in (east, north, up)):
            raise GeologyError(f"钻孔 {collar.hole_id} 的 Local ENU 坐标为非有限值")
        if layers_by_hole[collar.hole_id]:
            enu_points.append((east, north))
            modeled_source_points.append((collar.x, collar.y))
        records.append(
            BoreholeRecord(
                hole_id=collar.hole_id,
                hole_name=collar.hole_name,
                hole_type=collar.hole_type,
                x=collar.x,
                y=collar.y,
                elevation=collar.elevation,
                total_depth=collar.total_depth,
                vertical_datum=collar.vertical_datum,
                survey_date=collar.survey_date,
                remarks=collar.remarks,
                lng=lng,
                lat=lat,
                east=east,
                north=north,
                up=up,
                layers=tuple(layers_by_hole[collar.hole_id]),
                boundary_depths=boundaries.get(collar.hole_id, ()),
                survey=(),
            )
        )
    # 同时在源坐标系与 Local ENU 中校验：避免 4326 等经纬度下沿纬线的三个点因
    # 切平面曲率被误判为非共线，也避免投影坐标下的共线点漏检。
    _check_non_collinear(modeled_source_points, label="源坐标系钻孔坐标")
    _check_non_collinear(enu_points, label=" Local ENU 钻孔坐标")

    layer_colors = {
        stratum.index: default_color(stratum.index, stratum.stratum_code, stratum.lithology_code)
        for stratum in strata
    }
    return GeologyData(
        boreholes=tuple(records),
        strata=tuple(strata),
        origin=origin,
        srid=params.srid,
        raw=raw,
        warnings=tuple(dict.fromkeys(warnings)),
        layer_colors=layer_colors,
    )


# ---------------------------------------------------------------------------
# 产物构建
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GeologyArtifact:
    """一份完整的内存产物与回写摘要。"""

    files: dict[str, bytes]
    manifest: dict[str, Any]
    boreholes: dict[str, Any]
    meta: dict[str, Any]
    bbox: tuple[float, float, float, float]
    center_lng: float
    center_lat: float
    center_alt: float
    artifact_key: str
    warnings: tuple[str, ...]


def _json_bytes(payload: Mapping[str, Any]) -> bytes:
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    return text.encode("utf-8")


def _rgb_to_hex(color: Sequence[float]) -> str:
    channels = [max(0, min(255, round(float(value) * 255.0))) for value in color[:3]]
    return "#{:02X}{:02X}{:02X}".format(*channels)


def _elevation_stats(field_values: Sequence[Sequence[float]]) -> dict[str, float]:
    flat = [float(value) for row in field_values for value in row]
    if not flat:
        raise GeologyError("高程矩阵为空，无法统计")
    return {"min": min(flat), "max": max(flat), "mean": sum(flat) / len(flat)}


def _thickness_field(
    top: Sequence[Sequence[float]], bottom: Sequence[Sequence[float]]
) -> list[list[float]]:
    return [
        [
            float(top_value) - float(bottom_value)
            for top_value, bottom_value in zip(top_row, bot_row, strict=True)
        ]
        for top_row, bot_row in zip(top, bottom, strict=True)
    ]


def _encode_surfaces(
    top_surfaces: Sequence[Sequence[Sequence[float]]],
    bottom_surfaces: Sequence[Sequence[Sequence[float]]],
) -> bytes:
    """编码小端 Float32 的 ``[stratum][top|bottom][row][col]``。"""

    chunks: list[bytes] = []
    for top, bottom in zip(top_surfaces, bottom_surfaces, strict=True):
        for field_values in (top, bottom):
            flat = array("f", (float(value) for row in field_values for value in row))
            if array("h", [1]).tobytes() != b"\x01\x00":
                flat.byteswap()
            chunks.append(flat.tobytes())
    return b"".join(chunks)


def _float32_spacing(value: float) -> float:
    """返回 ``float32`` 在 ``value`` 量级上的一个 ULP（用于尖灭厚度归零）。"""

    magnitude = abs(float(value))
    if not math.isfinite(magnitude):
        return 0.0
    if magnitude == 0.0:
        return 1.1920928955078125e-7
    return math.ldexp(1.0, math.frexp(magnitude)[1] - 24)


def _model_bbox_wgs84(
    projector: EnuProjector,
    min_east: float,
    max_east: float,
    min_north: float,
    max_north: float,
) -> tuple[float, float, float, float]:
    corners = [
        (min_east, min_north),
        (min_east, max_north),
        (max_east, min_north),
        (max_east, max_north),
    ]
    lngs: list[float] = []
    lats: list[float] = []
    for east, north in corners:
        lng, lat, _ = projector.unproject(east, north, 0.0)
        lngs.append(lng)
        lats.append(lat)
    return (min(lngs), min(lats), max(lngs), max(lats))


def _stratum_manifest_entry(
    stratum: StratumDefinition,
    mesh: StratumMesh,
    top: Sequence[Sequence[float]],
    bottom: Sequence[Sequence[float]],
    *,
    hole_count: int,
) -> dict[str, Any]:
    top_stats = _elevation_stats(top)
    bottom_stats = _elevation_stats(bottom)
    thickness_stats = _elevation_stats(_thickness_field(top, bottom))
    color_hex = _rgb_to_hex(mesh.color)
    return {
        "index": stratum.index,
        "stratumCode": stratum.stratum_code,
        "stratumName": stratum.stratum_name,
        "lithologyCode": stratum.lithology_code,
        "glbPath": stratum_path(stratum.index, stratum.stratum_code),
        "color": color_hex,
        "averageThickness": thickness_stats["mean"],
        "minThickness": thickness_stats["min"],
        "maxThickness": thickness_stats["max"],
        "average_top_elevation": top_stats["mean"],
        "average_bottom_elevation": bottom_stats["mean"],
        "minElevation": bottom_stats["min"],
        "maxElevation": top_stats["max"],
        "holeCount": hole_count,
        "boreholeCount": hole_count,
        "occurrenceCount": hole_count,
        "thickness": {
            "min": thickness_stats["min"],
            "max": thickness_stats["max"],
            "mean": thickness_stats["mean"],
            "average": thickness_stats["mean"],
        },
        "topElevation": {
            "min": top_stats["min"],
            "max": top_stats["max"],
            "mean": top_stats["mean"],
        },
        "bottomElevation": {
            "min": bottom_stats["min"],
            "max": bottom_stats["max"],
            "mean": bottom_stats["mean"],
        },
        "topElevationStats": {
            "min": top_stats["min"],
            "max": top_stats["max"],
            "mean": top_stats["mean"],
        },
        "bottomElevationStats": {
            "min": bottom_stats["min"],
            "max": bottom_stats["max"],
            "mean": bottom_stats["mean"],
        },
        "topElevationRange": [top_stats["min"], top_stats["max"]],
        "bottomElevationRange": [bottom_stats["min"], bottom_stats["max"]],
        "topElevationMin": top_stats["min"],
        "topElevationMax": top_stats["max"],
        "topElevationMean": top_stats["mean"],
        "bottomElevationMin": bottom_stats["min"],
        "bottomElevationMax": bottom_stats["max"],
        "bottomElevationMean": bottom_stats["mean"],
        "vertexCount": int(mesh.vertex_count),
        "triangleCount": int(mesh.triangle_count),
    }


def _layer_payload(
    layer: StrataLayer,
    collar: BoreholeRecord,
    origin_alt: float,
    *,
    index: int,
    color: str,
) -> dict[str, Any]:
    top_elevation = collar.elevation - layer.top_depth
    bottom_elevation = collar.elevation - layer.bottom_depth
    return {
        "layerSeq": layer.layer_seq,
        "layer_seq": layer.layer_seq,
        "stratumCode": layer.stratum_code,
        "stratum_code": layer.stratum_code,
        "stratumName": layer.stratum_name,
        "stratum_name": layer.stratum_name,
        "lithologyCode": layer.lithology_code,
        "lithology_code": layer.lithology_code,
        "topDepth": layer.top_depth,
        "top_depth": layer.top_depth,
        "bottomDepth": layer.bottom_depth,
        "bottom_depth": layer.bottom_depth,
        "topElevation": top_elevation,
        "top_elevation": top_elevation,
        "bottomElevation": bottom_elevation,
        "bottom_elevation": bottom_elevation,
        "thickness": layer.bottom_depth - layer.top_depth,
        "topLocalY": top_elevation - origin_alt,
        "bottomLocalY": bottom_elevation - origin_alt,
        "geologicAge": layer.geologic_age,
        "geologic_age": layer.geologic_age,
        "genesis": layer.genesis,
        "description": layer.description,
        "stratumIndex": index,
        "color": color,
    }


def _borehole_payload(
    collar: BoreholeRecord,
    data: GeologyData,
    color_by_code: Mapping[str, str],
) -> dict[str, Any]:
    index_by_code = {stratum.stratum_code: stratum.index for stratum in data.strata}
    local = {"x": collar.east, "y": collar.up, "z": -collar.north}
    layers = [
        _layer_payload(
            layer,
            collar,
            data.origin.alt,
            index=index_by_code[layer.stratum_code],
            color=color_by_code.get(layer.stratum_code, "#CCCCCC"),
        )
        for layer in collar.layers
    ]
    return {
        "holeId": collar.hole_id,
        "hole_id": collar.hole_id,
        "holeName": collar.hole_name,
        "hole_name": collar.hole_name,
        "holeType": collar.hole_type,
        "hole_type": collar.hole_type,
        "x": collar.x,
        "y": collar.y,
        "sourceX": collar.x,
        "sourceY": collar.y,
        "sourceSrid": data.srid,
        "elevation": collar.elevation,
        "totalDepth": collar.total_depth,
        "total_depth": collar.total_depth,
        "verticalDatum": collar.vertical_datum,
        "vertical_datum": collar.vertical_datum,
        "surveyDate": collar.survey_date,
        "survey_date": collar.survey_date,
        "remarks": collar.remarks,
        "lng": collar.lng,
        "lat": collar.lat,
        "alt": collar.elevation,
        "wgs84": {"lng": collar.lng, "lat": collar.lat, "alt": collar.elevation},
        "east": collar.east,
        "north": collar.north,
        "up": collar.up,
        "enu": {"east": collar.east, "north": collar.north, "up": collar.up},
        "local": local,
        "gltf": dict(local),
        "dip": -90.0,
        "survey": list(collar.survey),
        "boundaryDepths": list(collar.boundary_depths),
        "layers": layers,
        "strata": layers,
    }


def build_geology_artifacts(
    data: GeologyData,
    params: GeologyParams,
    *,
    dataset_id: int,
    raw_key: str,
    dataset_name: str | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> GeologyArtifact:
    """完成插值、实体网格与全部产物编码（不上传、不落盘）。"""

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise GeologyError("dataset_id 必须是正整数")
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise GeologyError("raw_key 不能为空")
    if not data.strata:
        raise GeologyError("缺少地层定义，无法建模")
    modeled_boreholes = [hole for hole in data.boreholes if hole.layers]
    if not modeled_boreholes:
        raise GeologyError("没有包含分层记录的钻孔，无法建模")

    eastings = [hole.east for hole in modeled_boreholes]
    northings = [hole.north for hole in modeled_boreholes]
    try:
        grid = build_grid(
            eastings,
            northings,
            grid_size=params.grid_size,
            buffer_ratio=params.buffer_ratio,
        )
    except GeologyInterpError as exc:
        raise GeologyError(f"构建规则网格失败: {exc}") from exc

    boundary_count = len(data.strata) + 1
    boundary_values: list[list[float]] = []
    for boundary_index in range(boundary_count):
        boundary_values.append(
            [hole.elevation - hole.boundary_depths[boundary_index] for hole in modeled_boreholes]
        )

    raw_fields: list[list[list[float]]] = []
    for values in boundary_values:
        if cancel_check is not None:
            cancel_check()
        try:
            field_values = interpolate_field(
                eastings,
                northings,
                values,
                grid,
                params.interpolation,
                cancel_check=cancel_check,
            )
        except GeologyInterpError as exc:
            raise GeologyError(f"层位界面插值失败（{params.interpolation}）: {exc}") from exc
        raw_fields.append(field_values.tolist())

    # 逐格网自上而下约束界面高程：B[k] <= B[k-1]，严格杜绝顶底面穿插。
    clamped: list[list[list[float]]] = [
        [[0.0] * grid.width for _ in range(grid.height)] for _ in range(boundary_count)
    ]
    for row_index in range(grid.height):
        for column_index in range(grid.width):
            previous = float(raw_fields[0][row_index][column_index])
            if not math.isfinite(previous):
                raise GeologyError("层位插值产生了非有限高程")
            clamped[0][row_index][column_index] = previous
            for boundary_index in range(1, boundary_count):
                value = float(raw_fields[boundary_index][row_index][column_index])
                if not math.isfinite(value):
                    raise GeologyError("层位插值产生了非有限高程")
                if value > previous:
                    value = previous
                clamped[boundary_index][row_index][column_index] = value
                previous = value

    # 尖灭处插值常留下亚微米级的伪正厚度；float32 编码后会退化为重合顶底面，
    # 从而产生零面积侧壁三角形与非流形边。四角可在顶底重合时保持严格零厚度
    # （单角/多角尖灭仍构成闭合流形）；其余节点保留 >= float32 可分辨的极小
    # 正厚度（0.1 mm 量级），既视觉/统计上等价于尖灭，又避免顶底面在内部或
    # 边界非角点大面积重合导致非流形边。
    for boundary_index in range(len(data.strata)):
        upper = clamped[boundary_index]
        lower = clamped[boundary_index + 1]
        for row_index in range(grid.height):
            upper_row = upper[row_index]
            lower_row = lower[row_index]
            for column_index in range(grid.width):
                top_value = upper_row[column_index]
                bottom_value = lower_row[column_index]
                thickness = top_value - bottom_value
                ulp = max(_float32_spacing(top_value), _float32_spacing(bottom_value))
                is_corner = row_index in (0, grid.height - 1) and column_index in (
                    0,
                    grid.width - 1,
                )
                if is_corner and thickness <= 2.0 * ulp:
                    lower_row[column_index] = top_value
                    continue
                floor = max(1e-4, 8.0 * ulp)
                if thickness < floor:
                    lower_row[column_index] = top_value - floor

    # 极端退化：若某层在所有格网上均为零厚度（例如 gridSize=2 且仅内部钻孔
    # 有该层），仍给出极薄实体而非两张完全重合的顶底薄片，保证 GLB 封闭。
    for boundary_index in range(len(data.strata)):
        upper = clamped[boundary_index]
        lower = clamped[boundary_index + 1]
        if (
            max(
                upper[row_index][column_index] - lower[row_index][column_index]
                for row_index in range(grid.height)
                for column_index in range(grid.width)
            )
            > 0.0
        ):
            continue
        for row_index in range(grid.height):
            for column_index in range(grid.width):
                top_value = upper[row_index][column_index]
                ulp = max(
                    _float32_spacing(top_value),
                    _float32_spacing(lower[row_index][column_index]),
                )
                lower[row_index][column_index] = top_value - max(1e-4, 8.0 * ulp)

    top_surfaces = clamped[:-1]
    bottom_surfaces = clamped[1:]
    all_elevations = [value for field_values in clamped for row in field_values for value in row]
    elevation_min = min(all_elevations)
    elevation_max = max(all_elevations)

    # ---- 逐层实体网格 + 单层 / 总模型 GLB --------------------------------
    meshes: list[StratumMesh] = []
    for index, stratum in enumerate(data.strata):
        if cancel_check is not None:
            cancel_check()
        try:
            mesh = build_mesh(
                index=stratum.index,
                stratum_code=stratum.stratum_code,
                stratum_name=stratum.stratum_name,
                lithology_code=stratum.lithology_code,
                top=top_surfaces[index],
                bottom=bottom_surfaces[index],
                min_east=grid.min_east,
                max_east=grid.max_east,
                min_north=grid.min_north,
                max_north=grid.max_north,
                origin_alt=data.origin.alt,
                color=data.layer_colors.get(stratum.index),
            )
        except GeologyMeshError as exc:
            raise GeologyError(f"构建地层 {stratum.stratum_code!r} 网格失败: {exc}") from exc
        meshes.append(mesh)

    try:
        model_glb = encode_glb(meshes)
        strata_glbs = {
            stratum_path(mesh.index, mesh.stratum_code): encode_glb([mesh]) for mesh in meshes
        }
    except GeologyMeshError as exc:
        raise GeologyError(f"编码 GLB 失败: {exc}") from exc

    surfaces_bytes = _encode_surfaces(top_surfaces, bottom_surfaces)
    expected_surface_bytes = len(data.strata) * 2 * grid.height * grid.width * 4
    if len(surfaces_bytes) != expected_surface_bytes:
        raise GeologyError(
            f"surfaces.bin 长度校验失败：{len(surfaces_bytes)} != {expected_surface_bytes}"
        )

    projector = EnuProjector(data.origin.lng, data.origin.lat, data.origin.alt)
    model_bbox = _model_bbox_wgs84(
        projector, grid.min_east, grid.max_east, grid.min_north, grid.max_north
    )
    borehole_bbox = (
        min(hole.lng for hole in data.boreholes),
        min(hole.lat for hole in data.boreholes),
        max(hole.lng for hole in data.boreholes),
        max(hole.lat for hole in data.boreholes),
    )

    color_by_code = {
        stratum.stratum_code: _rgb_to_hex(data.layer_colors[stratum.index])
        for stratum in data.strata
    }
    boreholes_payload = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": "geology_boreholes",
        "generator": GENERATOR,
        "datasetId": dataset_id,
        "sourceKey": raw_key,
        "sourceFormat": data.raw.source_format,
        "sourceSrid": data.srid,
        "srid": 4326,
        "origin": data.origin.to_dict(),
        "coordinateSystem": {
            "wgs84": "EPSG:4326",
            "local": "Local ENU (meters)",
            "gltf": {"upAxis": "Y", "x": "East", "y": "Up", "z": "-North"},
        },
        "boreholeCount": len(data.boreholes),
        "modeledBoreholeCount": len(modeled_boreholes),
        "boreholes": [_borehole_payload(hole, data, color_by_code) for hole in data.boreholes],
        "warnings": list(data.warnings),
    }

    strata_entries = [
        _stratum_manifest_entry(
            data.strata[index],
            meshes[index],
            top_surfaces[index],
            bottom_surfaces[index],
            hole_count=sum(
                1
                for hole in modeled_boreholes
                if any(
                    layer.stratum_code == data.strata[index].stratum_code for layer in hole.layers
                )
            ),
        )
        for index in range(len(data.strata))
    ]
    grid_manifest = grid.to_manifest()
    grid_manifest.update(
        {
            "shape": [grid.height, grid.width],
            "rowMajor": True,
            "elevationDatum": "absolute",
            "northAxis": "row 0 is north-most; rows increase southward",
            "eastAxis": "column 0 is west-most; columns increase eastward",
        }
    )
    surfaces_meta = {
        "file": "surfaces.bin",
        "dtype": "float32",
        "byteOrder": "little",
        "rowMajor": True,
        "layout": "[stratum][surface][row][col]",
        "stratumAxis": 0,
        "surfaceAxis": 1,
        "surfaceOrder": ["top", "bottom"],
        "shape": [len(data.strata), 2, grid.height, grid.width],
        "stratumCount": len(data.strata),
        "gridSize": grid.grid_size,
        "rowOrder": "north_to_south",
        "columnOrder": "west_to_east",
        "elevationDatum": "absolute",
        "byteLength": len(surfaces_bytes),
        "totalBytes": len(surfaces_bytes),
    }
    enu_bbox = {
        "axes": ["east", "north", "up"],
        "min": [grid.min_east, grid.min_north, elevation_min - data.origin.alt],
        "max": [grid.max_east, grid.max_north, elevation_max - data.origin.alt],
        "minEast": grid.min_east,
        "maxEast": grid.max_east,
        "minNorth": grid.min_north,
        "maxNorth": grid.max_north,
        "minUp": elevation_min - data.origin.alt,
        "maxUp": elevation_max - data.origin.alt,
    }
    gltf_bbox = {
        "axes": ["x", "y", "z"],
        "min": [grid.min_east, elevation_min - data.origin.alt, -grid.max_north],
        "max": [grid.max_east, elevation_max - data.origin.alt, -grid.min_north],
        "minX": grid.min_east,
        "maxX": grid.max_east,
        "minY": elevation_min - data.origin.alt,
        "maxY": elevation_max - data.origin.alt,
        "minZ": -grid.max_north,
        "maxZ": -grid.min_north,
    }
    parameters = params.parameters_dict()
    warnings_list = list(data.warnings)

    manifest: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "kind": KIND,
        "generator": GENERATOR,
        "generatedBy": GENERATOR,
        "datasetId": dataset_id,
        "name": dataset_name or f"geology-{dataset_id}",
        "sourceKey": raw_key,
        "sourceFormat": data.raw.source_format,
        "sourceContainer": data.raw.source_container,
        "sourceFiles": list(data.raw.source_files),
        "sourceSrid": data.srid,
        "srid": 4326,
        "artifactKey": f"geology/{dataset_id}",
        "manifestKey": f"geology/{dataset_id}/manifest.json",
        "origin": data.origin.to_dict(),
        "bbox": list(model_bbox),
        "bboxWgs84": list(model_bbox),
        "bboxEnu": gltf_bbox,
        "boreholeBbox": list(borehole_bbox),
        "enuBbox": enu_bbox,
        "gltfBbox": gltf_bbox,
        "localBbox": gltf_bbox,
        "elevationRange": {"min": elevation_min, "max": elevation_max},
        "boreholeCount": len(data.boreholes),
        "holeCount": len(data.boreholes),
        "modeledBoreholeCount": len(modeled_boreholes),
        "stratumCount": len(data.strata),
        "strataCount": len(data.strata),
        "layerCount": len(data.strata),
        "indexBase": 1,
        "coordinateSystem": {
            "geographic": "EPSG:4326",
            "local": "Local ENU (meters)",
            "gltf": {"upAxis": "Y", "x": "East", "y": "Up", "z": "-North"},
            "source": f"EPSG:{data.srid}",
        },
        "parameters": parameters,
        "params": parameters,
        "interpolation": params.interpolation,
        "interpolationMethod": params.interpolation,
        "model": {
            "glbPath": "model.glb",
            "nodeCount": len(meshes),
            "vertexCount": sum(int(mesh.vertex_count) for mesh in meshes),
            "triangleCount": sum(int(mesh.triangle_count) for mesh in meshes),
        },
        "strata": strata_entries,
        "grid": grid_manifest,
        "surfaces": surfaces_meta,
        "files": {
            "manifest": "manifest.json",
            "boreholes": "boreholes.json",
            "model": "model.glb",
            "surfaces": "surfaces.bin",
            "strataDirectory": "strata",
        },
        "manifestFile": "manifest.json",
        "boreholesFile": "boreholes.json",
        "modelGlb": "model.glb",
        "surfacesFile": "surfaces.bin",
        "warnings": warnings_list,
    }
    if params.scheme_id is not None:
        manifest["schemeId"] = params.scheme_id

    files: dict[str, bytes] = {
        "manifest.json": _json_bytes(manifest),
        "boreholes.json": _json_bytes(boreholes_payload),
        "model.glb": model_glb,
        "surfaces.bin": surfaces_bytes,
    }
    files.update(strata_glbs)

    strata_summary = [
        {
            "index": entry["index"],
            "stratumCode": entry["stratumCode"],
            "stratumName": entry["stratumName"],
            "lithologyCode": entry["lithologyCode"],
            "glbPath": entry["glbPath"],
            "averageThickness": entry["averageThickness"],
            "color": entry["color"],
        }
        for entry in strata_entries
    ]
    meta: dict[str, Any] = {
        "kind": KIND,
        "generator": GENERATOR,
        "schemaVersion": SCHEMA_VERSION,
        "datasetId": dataset_id,
        "name": dataset_name or f"geology-{dataset_id}",
        "sourceKey": raw_key,
        "sourceFormat": data.raw.source_format,
        "sourceContainer": data.raw.source_container,
        "artifactKey": f"geology/{dataset_id}",
        "manifestKey": f"geology/{dataset_id}/manifest.json",
        "boreholeCount": len(data.boreholes),
        "holeCount": len(data.boreholes),
        "modeledBoreholeCount": len(modeled_boreholes),
        "stratumCount": len(data.strata),
        "strataCount": len(data.strata),
        "layerCount": len(data.strata),
        "srid": 4326,
        "sourceSrid": data.srid,
        "interpolation": params.interpolation,
        "interpolationMethod": params.interpolation,
        "parameters": parameters,
        "params": parameters,
        "gridSize": params.grid_size,
        "bufferRatio": params.buffer_ratio,
        "origin": data.origin.to_dict(),
        "bbox": list(model_bbox),
        "boreholeBbox": list(borehole_bbox),
        "elevationRange": {"min": elevation_min, "max": elevation_max},
        "enuBbox": enu_bbox,
        "grid": grid_manifest,
        "surfaces": surfaces_meta,
        "model": manifest["model"],
        "strata": strata_summary,
        "warnings": warnings_list,
        "boreholesFile": "boreholes.json",
        "modelGlb": "model.glb",
        "manifestFile": "manifest.json",
        "surfacesFile": "surfaces.bin",
        "fileCount": len(files),
        "totalBytes": sum(len(value) for value in files.values()),
        "files": sorted(files),
    }
    if params.scheme_id is not None:
        meta["schemeId"] = params.scheme_id
    return GeologyArtifact(
        files=files,
        manifest=manifest,
        boreholes=boreholes_payload,
        meta=meta,
        bbox=model_bbox,
        center_lng=data.origin.lng,
        center_lat=data.origin.lat,
        center_alt=data.origin.alt,
        artifact_key=f"geology/{dataset_id}",
        warnings=data.warnings,
    )


__all__ = [
    "ALLOWED_INTERPOLATIONS",
    "GENERATOR",
    "KIND",
    "SCHEMA_VERSION",
    "BoreholeRecord",
    "GeologyArtifact",
    "GeologyData",
    "GeologyError",
    "GeologyParams",
    "Origin",
    "StrataLayer",
    "StratumDefinition",
    "build_geology_artifacts",
    "build_geology_data",
    "parse_geology_params",
]
