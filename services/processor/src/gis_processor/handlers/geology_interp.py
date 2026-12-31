"""``build_geology_model`` 的规则网格与插值核心。

本模块只做纯数值计算，不访问对象存储、不启动外部进程；唯一第三方依赖为 ``numpy``。
所有校验失败统一抛出 :class:`GeologyInterpError`（``ValueError`` 子类，消息为中文）。

规则网格约定
============

- 网格为规则矩形网格，``width`` 列 × ``height`` 行，默认 ``width == height == grid_size``。
- 第 0 行对应最北侧（``max_north``），行号向下递增（``north_to_south``）；
  第 0 列对应最西侧（``min_east``），列号向右递增（``west_to_east``）。
- ``build_grid`` 对每个轴独立按 ``buffer_ratio * 轴跨度`` 向两侧外扩：
  ``min_east = min(eastings) - pad_x``、``max_east = max(eastings) + pad_x``，
  北向同理。因此外扩后样本点始终落在网格范围内。
- ``GridSpec.spacing`` 返回 ``(east_step, north_step)``（先列后行，与数组 ``[row][col]``
  的 ``col -> east``、``row -> north`` 对应）；``to_manifest()["spacing"]`` 为便于消费的
  自描述字典 ``{"east": east_step, "north": north_step}``，与 ``gravity_field_core``
  的 ``{"lon": ..., "lat": ...}`` 风格保持一致。

插值方法
========

- ``kriging``（默认）：普通克里金（ordinary kriging），自动选取指数协方差
  ``C(h) = exp(-h / a)``。坐标先按网格跨度归一化到约 ``[0, 1]``，避免大数值东坐标/北坐标
  带来的病态；相关长度 ``a`` 由样本最近邻距离中位数自动确定并限制在 ``[0.15, 1.0]``。
  增广克里金矩阵只求逆一次并缓存，网格按块向量化求值。
- ``rbf``：薄板样条（thin-plate spline）``phi(r) = r^2 * ln(r)`` + 一次仿射多项式
  ``1, x, y``，带极小岭正则；样本共线（仿射设计矩阵秩不足）或求解不稳定时自动回退 IDW。
- ``idw``：反距离加权，幂次 2，样本点处精确取值。

三种方法对单样本均返回常数场；出现完全重合的样本坐标时先按坐标归并、值取平均。
``kriging``/``rbf`` 在增广线性系统不稳定、岭正则升级后仍无法稳定求解或预测出现非有限值时，
同样回退到 IDW，保证输出始终为有限 float64 数组。

取消语义
========

``cancel_check`` 周期性调用（开始、每个网格块、结束前）。它可以是“已取消则抛异常”的
回调（如 ``JobContext.check_cancelled``），也可以是返回真值的谓词（如
``cancel_event.is_set``）；后者返回真值时本模块抛出 :class:`TaskCanceledError`。
"""

from __future__ import annotations

import math
import operator
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from gis_processor.handlers.base import TaskCanceledError

DEFAULT_GRID_SIZE = 100
DEFAULT_BUFFER_RATIO = 0.1
DEFAULT_INTERPOLATION = "kriging"
SUPPORTED_INTERPOLATIONS: tuple[str, ...] = ("kriging", "rbf", "idw")

_MIN_GRID_SIZE = 2
_MAX_GRID_SIZE = 512
_MAX_BUFFER_RATIO = 5.0
_MAX_GRID_DIM = 4096

# 归一化坐标下的“同一位置”判定阈值（约等于网格跨度的 1e-9）。
_EXACT_DISTANCE_SQ = 1e-18
# 薄板样条共线判定：仿射设计矩阵最小奇异值相对阈值（归一化坐标）。
_COLLINEAR_TOL = 1e-8
# 单块距离矩阵预算（约 32 MB，float64）。
_CHUNK_POINT_BUDGET = 4_000_000
_CHUNK_POINT_MAX = 4096
_CHUNK_POINT_MIN = 256


class GeologyInterpError(ValueError):
    """地质网格/插值参数或输入数据非法。"""


def parse_interpolation(value: object) -> str:
    """规范化插值方法名（去空白、转小写），非法值抛出 :class:`GeologyInterpError`。"""

    if not isinstance(value, str):
        raise GeologyInterpError(f"插值方法必须为字符串，收到 {type(value).__name__}: {value!r}")
    normalized = value.strip().lower()
    if normalized not in SUPPORTED_INTERPOLATIONS:
        options = "、".join(SUPPORTED_INTERPOLATIONS)
        raise GeologyInterpError(f"不支持的插值方法 {value!r}；可选: {options}")
    return normalized


def _coerce_int(value: object, label: str) -> int:
    if isinstance(value, bool):
        raise GeologyInterpError(f"{label} 必须为整数，不能为布尔值")
    try:
        result = operator.index(value)  # type: ignore[arg-type]
    except TypeError as exc:
        raise GeologyInterpError(f"{label} 必须为整数，收到 {value!r}") from exc
    return int(result)


def _coerce_finite_float(value: object, label: str) -> float:
    if isinstance(value, (bool, str, bytes, bytearray)):
        raise GeologyInterpError(f"{label} 必须为有限数值，收到 {value!r}")
    try:
        result = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise GeologyInterpError(f"{label} 必须为有限数值，收到 {value!r}") from exc
    if not math.isfinite(result):
        raise GeologyInterpError(f"{label} 必须为有限数值，收到 {value!r}")
    return result


def _as_finite_1d(values: object, label: str) -> np.ndarray:
    """把输入转成一维 float64 数组，并拒绝字符串、多维、空值与 NaN/Inf。"""

    if isinstance(values, (str, bytes, bytearray)):
        raise GeologyInterpError(f"{label} 必须为一维数值序列，不能是字符串")
    try:
        array = np.asarray(values, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise GeologyInterpError(f"{label} 必须为一维数值序列") from exc
    if array.ndim != 1:
        raise GeologyInterpError(
            f"{label} 必须为一维数值序列，实际维度为 {array.ndim}（shape={array.shape}）"
        )
    if array.size and not np.isfinite(array).all():
        bad_index = int(np.flatnonzero(~np.isfinite(array))[0])
        raise GeologyInterpError(f"{label} 第 {bad_index} 个值不是有限数值: {array[bad_index]!r}")
    return array


@dataclass(frozen=True, slots=True)
class GridSpec:
    """规则网格描述：行自北向南、列自西向东，坐标为米制（Local ENU）或原始投影坐标。"""

    width: int
    height: int
    min_east: float
    max_east: float
    min_north: float
    max_north: float
    grid_size: int

    def __post_init__(self) -> None:
        width = _coerce_int(self.width, "width")
        height = _coerce_int(self.height, "height")
        grid_size = _coerce_int(self.grid_size, "grid_size")
        if not _MIN_GRID_SIZE <= width <= _MAX_GRID_DIM:
            raise GeologyInterpError(
                f"网格列数 width 必须在 {_MIN_GRID_SIZE}..{_MAX_GRID_DIM} 之间，收到 {width}"
            )
        if not _MIN_GRID_SIZE <= height <= _MAX_GRID_DIM:
            raise GeologyInterpError(
                f"网格行数 height 必须在 {_MIN_GRID_SIZE}..{_MAX_GRID_DIM} 之间，收到 {height}"
            )
        if not _MIN_GRID_SIZE <= grid_size <= _MAX_GRID_SIZE:
            raise GeologyInterpError(
                f"网格分辨率 grid_size 必须在 {_MIN_GRID_SIZE}..{_MAX_GRID_SIZE} 之间，"
                f"收到 {grid_size}"
            )
        min_east = _coerce_finite_float(self.min_east, "min_east")
        max_east = _coerce_finite_float(self.max_east, "max_east")
        min_north = _coerce_finite_float(self.min_north, "min_north")
        max_north = _coerce_finite_float(self.max_north, "max_north")
        if max_east <= min_east:
            raise GeologyInterpError(
                f"东向范围退化：要求 max_east > min_east，收到 [{min_east}, {max_east}]"
            )
        if max_north <= min_north:
            raise GeologyInterpError(
                f"北向范围退化：要求 max_north > min_north，收到 [{min_north}, {max_north}]"
            )
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "height", height)
        object.__setattr__(self, "grid_size", grid_size)
        object.__setattr__(self, "min_east", min_east)
        object.__setattr__(self, "max_east", max_east)
        object.__setattr__(self, "min_north", min_north)
        object.__setattr__(self, "max_north", max_north)

    def east_coords(self) -> np.ndarray:
        """列方向东坐标，自西向东递增（长度 ``width``）。"""

        return np.linspace(self.min_east, self.max_east, self.width, dtype=np.float64)

    def north_coords(self) -> np.ndarray:
        """行方向北坐标，自北向南递减（长度 ``height``，第 0 行为 ``max_north``）。"""

        return np.linspace(self.max_north, self.min_north, self.height, dtype=np.float64)

    @property
    def spacing(self) -> tuple[float, float]:
        """网格步长 ``(east_step, north_step)``：列为东向步长，行为北向步长。"""

        east_step = (self.max_east - self.min_east) / (self.width - 1)
        north_step = (self.max_north - self.min_north) / (self.height - 1)
        return float(east_step), float(north_step)

    def to_manifest(self) -> dict[str, Any]:
        """返回可 JSON 序列化的网格元数据（键名按接口契约使用 camelCase）。"""

        east_step, north_step = self.spacing
        return {
            "width": self.width,
            "height": self.height,
            "gridSize": self.grid_size,
            "minEast": self.min_east,
            "maxEast": self.max_east,
            "minNorth": self.min_north,
            "maxNorth": self.max_north,
            "spacing": {"east": east_step, "north": north_step},
            "rowOrder": "north_to_south",
            "columnOrder": "west_to_east",
        }


def build_grid(
    eastings: Sequence[float] | np.ndarray,
    northings: Sequence[float] | np.ndarray,
    *,
    grid_size: int = DEFAULT_GRID_SIZE,
    buffer_ratio: float = DEFAULT_BUFFER_RATIO,
) -> GridSpec:
    """根据样本点范围构建正方形规则网格（每轴独立按比例外扩）。

    - ``grid_size`` 必须为 2..512 的整数，``buffer_ratio`` 必须为 0..5 的有限数值。
    - 样本坐标必须有限、等长、非空，且两个轴向的跨度均大于 0。
    - 外扩量：``pad_x = buffer_ratio * (max_east - min_east)``，北向同理；网格
      ``width = height = grid_size``。
    """

    size = _coerce_int(grid_size, "grid_size")
    if not _MIN_GRID_SIZE <= size <= _MAX_GRID_SIZE:
        raise GeologyInterpError(
            f"网格分辨率 grid_size 必须在 {_MIN_GRID_SIZE}..{_MAX_GRID_SIZE} 之间，收到 {size}"
        )
    if isinstance(buffer_ratio, (bool, str, bytes, bytearray)):
        raise GeologyInterpError(f"缓冲比例 buffer_ratio 必须为有限数值，收到 {buffer_ratio!r}")
    try:
        ratio = float(buffer_ratio)
    except (TypeError, ValueError) as exc:
        raise GeologyInterpError(
            f"缓冲比例 buffer_ratio 必须为有限数值，收到 {buffer_ratio!r}"
        ) from exc
    if not math.isfinite(ratio):
        raise GeologyInterpError(f"缓冲比例 buffer_ratio 必须为有限数值，收到 {buffer_ratio!r}")
    if not 0.0 <= ratio <= _MAX_BUFFER_RATIO:
        raise GeologyInterpError(
            f"缓冲比例 buffer_ratio 必须在 0..{_MAX_BUFFER_RATIO:g} 之间，收到 {ratio!r}"
        )

    east = _as_finite_1d(eastings, "eastings")
    north = _as_finite_1d(northings, "northings")
    if east.size != north.size:
        raise GeologyInterpError(
            f"eastings 与 northings 长度不一致: northings={north.size}, eastings={east.size}"
        )
    if east.size == 0:
        raise GeologyInterpError("至少需要一个样本点才能构建网格")

    min_east = float(east.min())
    max_east = float(east.max())
    min_north = float(north.min())
    max_north = float(north.max())
    east_extent = max_east - min_east
    north_extent = max_north - min_north
    if not east_extent > 0.0 or not north_extent > 0.0:
        raise GeologyInterpError(
            "样本范围退化：eastings 与 northings 的跨度都必须大于 0，"
            f"实际 east 跨度={east_extent!r}、north 跨度={north_extent!r}"
        )
    pad_east = ratio * east_extent
    pad_north = ratio * north_extent
    return GridSpec(
        width=size,
        height=size,
        min_east=min_east - pad_east,
        max_east=max_east + pad_east,
        min_north=min_north - pad_north,
        max_north=max_north + pad_north,
        grid_size=size,
    )


def _check_cancel(cancel_check: Callable[[], object] | None) -> None:
    """调用取消回调：抛异常式回调直接透传；返回真值的谓词式回调转成 TaskCanceledError。"""

    if cancel_check is None:
        return
    if cancel_check():
        raise TaskCanceledError("地质插值任务已取消")


def _validate_cancel_check(cancel_check: object) -> Callable[[], object] | None:
    if cancel_check is None:
        return None
    if not callable(cancel_check):
        raise GeologyInterpError(
            f"cancel_check 必须为可调用对象或 None，收到 {type(cancel_check).__name__}"
        )
    return cancel_check


def _deduplicate_samples(
    sx: np.ndarray, sy: np.ndarray, values: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """合并归一化坐标完全重合的样本（值取算术平均），并按坐标字典序稳定排序。"""

    if sx.size <= 1:
        return sx, sy, values
    coordinates = np.column_stack((sx, sy))
    unique_coordinates, inverse = np.unique(coordinates, axis=0, return_inverse=True)
    if unique_coordinates.shape[0] == coordinates.shape[0]:
        # unique 已按字典序排序：对相同输入顺序完全确定，且与样本排列顺序无关。
        ordered_values = np.empty_like(values)
        ordered_values[inverse] = values
        return (
            np.ascontiguousarray(unique_coordinates[:, 0]),
            np.ascontiguousarray(unique_coordinates[:, 1]),
            np.ascontiguousarray(ordered_values),
        )
    counts = np.bincount(inverse)
    sums = np.bincount(inverse, weights=values)
    merged = (sums / counts).astype(np.float64, copy=False)
    return (
        np.ascontiguousarray(unique_coordinates[:, 0]),
        np.ascontiguousarray(unique_coordinates[:, 1]),
        np.ascontiguousarray(merged),
    )


def _tps_kernel(squared_distance: np.ndarray) -> np.ndarray:
    """薄板样条核 ``phi(r) = r^2 * ln(r) = 0.5 * r^2 * ln(r^2)``，``r=0`` 时为 0。"""

    kernel = np.zeros_like(squared_distance, dtype=np.float64)
    positive = squared_distance > 0.0
    kernel[positive] = 0.5 * squared_distance[positive] * np.log(squared_distance[positive])
    return kernel


def _sample_tolerance(values: np.ndarray) -> float:
    """样本点复现误差容限：相对值域 1e-5 再加相对量级 1e-7。"""

    value_span = float(values.max() - values.min())
    magnitude = max(1.0, float(np.max(np.abs(values))))
    return 1e-5 * value_span + 1e-7 * magnitude


def _auto_correlation_length(sx: np.ndarray, sy: np.ndarray) -> float:
    """由样本最近邻距离中位数自动确定指数协方差相关长度（归一化坐标）。"""

    sample_count = sx.size
    if sample_count < 2:
        return 0.35
    dx = sx[:, None] - sx[None, :]
    dy = sy[:, None] - sy[None, :]
    distances = np.sqrt(dx * dx + dy * dy)
    np.fill_diagonal(distances, np.inf)
    nearest = distances.min(axis=1)
    nearest = nearest[np.isfinite(nearest) & (nearest > 0.0)]
    if nearest.size == 0:
        return 0.35
    median_nearest = float(np.median(nearest))
    if not math.isfinite(median_nearest) or median_nearest <= 0.0:
        return 0.35
    return float(min(1.0, max(0.15, 2.0 * median_nearest)))


def _make_idw_predictor(
    sx: np.ndarray, sy: np.ndarray, values: np.ndarray
) -> Callable[[np.ndarray, np.ndarray], np.ndarray]:
    """反距离加权（幂次 2）预测器；精确命中样本坐标时直接取该处样本值（重复点取均值）。"""

    def predict(px: np.ndarray, py: np.ndarray) -> np.ndarray:
        dx = px[:, None] - sx[None, :]
        dy = py[:, None] - sy[None, :]
        squared = dx * dx + dy * dy
        exact = squared <= _EXACT_DISTANCE_SQ
        if exact.any():
            safe = np.where(exact, 1.0, squared)
            weights = np.where(exact, 0.0, 1.0 / safe)
            denominator = weights.sum(axis=1)
            prediction = np.zeros(px.size, dtype=np.float64)
            nonzero = denominator > 0.0
            prediction[nonzero] = (weights[nonzero] @ values) / denominator[nonzero]
            hit = exact.any(axis=1)
            if hit.any():
                hit_exact = exact[hit]
                prediction[hit] = (hit_exact @ values) / hit_exact.sum(axis=1)
            return prediction
        weights = 1.0 / squared
        return (weights @ values) / weights.sum(axis=1)

    return predict


def _fit_ordinary_kriging(
    sx: np.ndarray, sy: np.ndarray, values: np.ndarray
) -> tuple[np.ndarray, float] | None:
    """拟合普通克里金增广系统，返回缓存的逆矩阵与相关长度；不稳定时返回 None。"""

    sample_count = sx.size
    if sample_count < 2:
        return None
    dx = sx[:, None] - sx[None, :]
    dy = sy[:, None] - sy[None, :]
    distances = np.sqrt(dx * dx + dy * dy)
    correlation = _auto_correlation_length(sx, sy)
    covariance = np.exp(-distances / correlation)
    system = np.empty((sample_count + 1, sample_count + 1), dtype=np.float64)
    system[:sample_count, :sample_count] = covariance
    system[:sample_count, sample_count] = 1.0
    system[sample_count, :sample_count] = 1.0
    system[sample_count, sample_count] = 0.0
    identity = np.eye(sample_count + 1, dtype=np.float64)
    tolerance = _sample_tolerance(values)
    sample_rhs = np.empty((sample_count, sample_count + 1), dtype=np.float64)
    sample_rhs[:, :sample_count] = covariance
    sample_rhs[:, sample_count] = 1.0
    diagonal = np.arange(sample_count)

    # 逐步升级岭正则：既可吸收重复/近重合点带来的病态，也避免过度偏离样本值。
    for ridge in (1e-10, 1e-8, 1e-6, 1e-4, 1e-2):
        regularized = system.copy()
        regularized[diagonal, diagonal] += ridge
        try:
            inverse = np.linalg.solve(regularized, identity)
        except np.linalg.LinAlgError:
            continue
        if not np.isfinite(inverse).all():
            continue
        residual = regularized @ inverse - identity
        if not np.isfinite(residual).all() or float(np.max(np.abs(residual))) > 1e-5:
            continue
        sample_weights = sample_rhs @ inverse.T
        sample_prediction = sample_weights[:, :sample_count] @ values
        if not np.isfinite(sample_prediction).all():
            continue
        if float(np.max(np.abs(sample_prediction - values))) > tolerance:
            continue
        return inverse, correlation
    return None


def _make_kriging_predictor(
    sx: np.ndarray,
    sy: np.ndarray,
    values: np.ndarray,
    inverse: np.ndarray,
    correlation: float,
) -> Callable[[np.ndarray, np.ndarray], np.ndarray]:
    sample_count = sx.size

    def predict(px: np.ndarray, py: np.ndarray) -> np.ndarray:
        dx = px[:, None] - sx[None, :]
        dy = py[:, None] - sy[None, :]
        rhs = np.empty((px.size, sample_count + 1), dtype=np.float64)
        rhs[:, :sample_count] = np.exp(-np.sqrt(dx * dx + dy * dy) / correlation)
        rhs[:, sample_count] = 1.0
        weights = rhs @ inverse.T
        return weights[:, :sample_count] @ values

    return predict


def _fit_thin_plate_spline(sx: np.ndarray, sy: np.ndarray, values: np.ndarray) -> np.ndarray | None:
    """拟合薄板样条 + 一次仿射多项式；样本共线或系统不稳定时返回 None（回退 IDW）。"""

    sample_count = sx.size
    if sample_count < 3:
        return None
    design = np.column_stack((np.ones(sample_count, dtype=np.float64), sx, sy))
    singular_values = np.linalg.svd(design, compute_uv=False)
    if not np.isfinite(singular_values).all():
        return None
    if float(singular_values[-1]) <= _COLLINEAR_TOL * max(1.0, float(singular_values[0])):
        return None

    dx = sx[:, None] - sx[None, :]
    dy = sy[:, None] - sy[None, :]
    kernel = _tps_kernel(dx * dx + dy * dy)
    kernel_scale = float(np.max(np.abs(kernel)))
    if not math.isfinite(kernel_scale) or kernel_scale <= 0.0:
        kernel_scale = 1.0
    base = np.zeros((sample_count + 3, sample_count + 3), dtype=np.float64)
    base[:sample_count, :sample_count] = kernel
    base[:sample_count, sample_count:] = design
    base[sample_count:, :sample_count] = design.T
    rhs = np.zeros(sample_count + 3, dtype=np.float64)
    rhs[:sample_count] = values
    tolerance = _sample_tolerance(values)
    diagonal = np.arange(sample_count)

    for factor in (1e-10, 1e-8, 1e-6, 1e-4, 1e-2, 1.0):
        system = base.copy()
        system[diagonal, diagonal] += factor * kernel_scale
        try:
            coefficients = np.linalg.solve(system, rhs)
        except np.linalg.LinAlgError:
            continue
        if not np.isfinite(coefficients).all():
            continue
        residual = system @ coefficients - rhs
        if not np.isfinite(residual).all():
            continue
        if float(np.max(np.abs(residual))) > 1e-6 * max(1.0, float(np.max(np.abs(rhs)))):
            continue
        fitted = kernel @ coefficients[:sample_count] + design @ coefficients[sample_count:]
        if not np.isfinite(fitted).all():
            continue
        if float(np.max(np.abs(fitted - values))) > tolerance:
            continue
        return coefficients
    return None


def _make_tps_predictor(
    sx: np.ndarray, sy: np.ndarray, coefficients: np.ndarray
) -> Callable[[np.ndarray, np.ndarray], np.ndarray]:
    sample_count = sx.size
    weights = coefficients[:sample_count]
    affine = coefficients[sample_count:]

    def predict(px: np.ndarray, py: np.ndarray) -> np.ndarray:
        dx = px[:, None] - sx[None, :]
        dy = py[:, None] - sy[None, :]
        kernel = _tps_kernel(dx * dx + dy * dy)
        return kernel @ weights + affine[0] + affine[1] * px + affine[2] * py

    return predict


def _chunk_point_budget(sample_count: int) -> int:
    budget = _CHUNK_POINT_BUDGET // max(sample_count, 1)
    return int(min(_CHUNK_POINT_MAX, max(_CHUNK_POINT_MIN, budget)))


def _evaluate_field(
    predictor: Callable[[np.ndarray, np.ndarray], np.ndarray],
    grid_x: np.ndarray,
    grid_y: np.ndarray,
    height: int,
    width: int,
    sample_count: int,
    cancel_check: Callable[[], object] | None,
) -> np.ndarray | None:
    """按行分块向量化求值；出现非有限预测值时返回 None 以便调用方回退。"""

    output = np.empty((height, width), dtype=np.float64)
    points_per_chunk = _chunk_point_budget(sample_count)
    rows_per_chunk = max(1, points_per_chunk // width)
    row = 0
    while row < height:
        _check_cancel(cancel_check)
        stop = min(height, row + rows_per_chunk)
        chunk_rows = stop - row
        px = np.tile(grid_x, chunk_rows)
        py = np.repeat(grid_y[row:stop], width)
        prediction = predictor(px, py)
        if prediction.shape != (px.size,) or not np.isfinite(prediction).all():
            return None
        output[row:stop, :] = prediction.reshape(chunk_rows, width)
        row = stop
    _check_cancel(cancel_check)
    return output


def interpolate_field(
    xs: Sequence[float] | np.ndarray,
    ys: Sequence[float] | np.ndarray,
    values: Sequence[float] | np.ndarray,
    grid: GridSpec,
    method: str = DEFAULT_INTERPOLATION,
    *,
    cancel_check: Callable[[], object] | None = None,
) -> np.ndarray:
    """把离散样本值插值为规则网格场，返回 ``shape == (grid.height, grid.width)`` 的 float64 数组。

    - 行 0 为最北行（``max_north``），列 0 为最西列（``min_east``）；与
      :meth:`GridSpec.north_coords` / :meth:`GridSpec.east_coords` 一致。
    - ``method`` 支持 ``kriging``（默认）、``rbf``、``idw``（大小写与首尾空白不敏感）。
    - 至少 1 个样本；样本坐标与值必须有限且等长。单样本返回常数场。
    - 完全重合的样本坐标先合并（值取平均），避免 TPS/克里金矩阵奇异。
    - 坐标按网格跨度归一化后求解，故大数值投影坐标不会导致线性系统病态。
    - 所有输出均为有限 float64；任何线性系统不稳定都会回退到 IDW 或升级岭正则。
    """

    method_key = parse_interpolation(method)
    if not isinstance(grid, GridSpec):
        raise GeologyInterpError(f"grid 必须为 GridSpec 实例，收到 {type(grid).__name__}")
    x_array = _as_finite_1d(xs, "xs")
    y_array = _as_finite_1d(ys, "ys")
    value_array = _as_finite_1d(values, "values")
    if not (x_array.size == y_array.size == value_array.size):
        raise GeologyInterpError(
            f"xs/ys/values 长度不一致: xs={x_array.size}, ys={y_array.size}, "
            f"values={value_array.size}"
        )
    if x_array.size == 0:
        raise GeologyInterpError("至少需要一个样本点才能插值")
    checker = _validate_cancel_check(cancel_check)
    _check_cancel(checker)

    span_east = grid.max_east - grid.min_east
    span_north = grid.max_north - grid.min_north
    sx_raw = (x_array - grid.min_east) / span_east
    sy_raw = (y_array - grid.min_north) / span_north
    sx, sy, sample_values = _deduplicate_samples(sx_raw, sy_raw, value_array)
    sample_count = int(sx.size)

    grid_x = (grid.east_coords() - grid.min_east) / span_east
    grid_y = (grid.north_coords() - grid.min_north) / span_north

    if sample_count == 1:
        field = np.full((grid.height, grid.width), float(sample_values[0]), dtype=np.float64)
        _check_cancel(checker)
        return field

    idw_predictor: Callable[[np.ndarray, np.ndarray], np.ndarray] | None = None

    def idw() -> Callable[[np.ndarray, np.ndarray], np.ndarray]:
        nonlocal idw_predictor
        if idw_predictor is None:
            idw_predictor = _make_idw_predictor(sx, sy, sample_values)
        return idw_predictor

    predictor: Callable[[np.ndarray, np.ndarray], np.ndarray]
    if method_key == "idw":
        predictor = idw()
    elif method_key == "rbf":
        coefficients = _fit_thin_plate_spline(sx, sy, sample_values)
        predictor = _make_tps_predictor(sx, sy, coefficients) if coefficients is not None else idw()
    else:
        fitted_kriging = _fit_ordinary_kriging(sx, sy, sample_values)
        predictor = (
            _make_kriging_predictor(sx, sy, sample_values, fitted_kriging[0], fitted_kriging[1])
            if fitted_kriging is not None
            else idw()
        )

    field = _evaluate_field(
        predictor, grid_x, grid_y, grid.height, grid.width, sample_count, checker
    )
    if field is None:
        # 数值异常（极端病态数据）：统一回退 IDW，保证有限输出且样本点精确。
        field = _evaluate_field(
            idw(), grid_x, grid_y, grid.height, grid.width, sample_count, checker
        )
    if field is None:
        raise GeologyInterpError("插值计算产生了非有限值，无法生成有效网格场")
    return field
