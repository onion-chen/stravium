"""``build_geology_model`` 规则网格与插值核心单元测试（纯 numpy，无外部进程/服务）。

覆盖：默认常量、``parse_interpolation``、``GridSpec`` 坐标序与 manifest、``build_grid``
逐轴缓冲与参数校验、三种插值方法的样本复现/常数场/单样本/双样本/重复坐标、共线回退、
TPS 仿射复现、平滑性与有界性、大坐标稳定性、确定性/顺序无关性、取消回调、非法输入与
10 孔 × 100×100 性能预算。
"""

from __future__ import annotations

import json
import time

import numpy as np
import pytest

from gis_processor.handlers.base import TaskCanceledError
from gis_processor.handlers.geology_interp import (
    DEFAULT_BUFFER_RATIO,
    DEFAULT_GRID_SIZE,
    DEFAULT_INTERPOLATION,
    GeologyInterpError,
    GridSpec,
    build_grid,
    interpolate_field,
    parse_interpolation,
)

METHODS = ("kriging", "rbf", "idw")

# 7 个非共线样本，坐标均为 0..10 整数（落在 11×11 节点网格的格点上），值域 110..200。
_SAMPLE_POINTS: tuple[tuple[float, float, float], ...] = (
    (1.0, 2.0, 120.0),
    (3.0, 8.0, 180.0),
    (5.0, 4.0, 150.0),
    (7.0, 9.0, 200.0),
    (9.0, 1.0, 110.0),
    (2.0, 6.0, 160.0),
    (8.0, 3.0, 130.0),
)
_SAMPLE_XS = [point[0] for point in _SAMPLE_POINTS]
_SAMPLE_YS = [point[1] for point in _SAMPLE_POINTS]
_SAMPLE_VALUES = [point[2] for point in _SAMPLE_POINTS]


def _node(grid: GridSpec, east: float, north: float) -> tuple[int, int]:
    """返回给定 ENU 坐标在网格中的 (row, col)；要求该点恰为网格节点。"""

    east_step, north_step = grid.spacing
    col = round((east - grid.min_east) / east_step)
    row = round((grid.max_north - north) / north_step)
    assert 0 <= row < grid.height
    assert 0 <= col < grid.width
    return row, col


def _node_grid() -> GridSpec:
    """11×11、覆盖 [0, 10] × [0, 10]、步长 1 的节点网格。"""

    return GridSpec(
        width=11,
        height=11,
        min_east=0.0,
        max_east=10.0,
        min_north=0.0,
        max_north=10.0,
        grid_size=11,
    )


class _CancelSignal(RuntimeError):
    """测试用取消信号（模拟 ``JobContext.check_cancelled`` 抛出的异常）。"""


# ---------------------------------------------------------------------------
# 常量与 parse_interpolation
# ---------------------------------------------------------------------------


def test_defaults_and_parse_interpolation() -> None:
    assert DEFAULT_GRID_SIZE == 100
    assert DEFAULT_BUFFER_RATIO == 0.1
    assert DEFAULT_INTERPOLATION == "kriging"
    assert parse_interpolation("kriging") == "kriging"
    assert parse_interpolation("  RBF ") == "rbf"
    assert parse_interpolation("IDW") == "idw"


@pytest.mark.parametrize(
    "value", ["linear", "nearest", "", "   ", "kriging2", None, 1, ["kriging"]]
)
def test_parse_interpolation_rejects_unknown(value: object) -> None:
    with pytest.raises(GeologyInterpError):
        parse_interpolation(value)


# ---------------------------------------------------------------------------
# GridSpec / build_grid
# ---------------------------------------------------------------------------


def test_grid_coords_and_orientation() -> None:
    grid = _node_grid()
    east = grid.east_coords()
    north = grid.north_coords()
    assert east.shape == (grid.width,)
    assert north.shape == (grid.height,)
    assert east.dtype == np.float64
    assert north.dtype == np.float64
    np.testing.assert_allclose(east, np.arange(0.0, 11.0))
    np.testing.assert_allclose(north, np.arange(10.0, -1.0, -1.0))
    east_step, north_step = grid.spacing
    assert east_step == pytest.approx(1.0)
    assert north_step == pytest.approx(1.0)
    assert east[0] == pytest.approx(grid.min_east)
    assert east[-1] == pytest.approx(grid.max_east)
    # 行 0 = 最北（max_north），列 0 = 最西（min_east）。
    assert north[0] == pytest.approx(grid.max_north)
    assert north[-1] == pytest.approx(grid.min_north)


def test_manifest_metadata() -> None:
    grid = GridSpec(
        width=5,
        height=4,
        min_east=80.0,
        max_east=320.0,
        min_north=8.0,
        max_north=32.0,
        grid_size=7,
    )
    manifest = grid.to_manifest()
    assert manifest == {
        "width": 5,
        "height": 4,
        "gridSize": 7,
        "minEast": 80.0,
        "maxEast": 320.0,
        "minNorth": 8.0,
        "maxNorth": 32.0,
        "spacing": {"east": 60.0, "north": 8.0},
        "rowOrder": "north_to_south",
        "columnOrder": "west_to_east",
    }
    # 必须可直接 JSON 序列化（值均为 Python 内建 int/float）。
    assert json.loads(json.dumps(manifest, ensure_ascii=False)) == manifest


def test_build_grid_buffers_each_axis_independently() -> None:
    eastings = [100.0, 150.0, 300.0]
    northings = [10.0, 12.0, 30.0]
    grid = build_grid(eastings, northings, grid_size=6, buffer_ratio=0.2)
    assert (grid.width, grid.height, grid.grid_size) == (6, 6, 6)
    # 东向跨度 200 -> 两侧各 40；北向跨度 20 -> 两侧各 4（逐轴独立，不取公共跨度）。
    assert grid.min_east == pytest.approx(60.0)
    assert grid.max_east == pytest.approx(340.0)
    assert grid.min_north == pytest.approx(6.0)
    assert grid.max_north == pytest.approx(34.0)
    np.testing.assert_allclose(grid.east_coords(), np.linspace(60.0, 340.0, 6))
    np.testing.assert_allclose(grid.north_coords(), np.linspace(34.0, 6.0, 6))
    east_step, north_step = grid.spacing
    assert east_step == pytest.approx(56.0)  # 280 / 5
    assert north_step == pytest.approx(5.6)  # 28 / 5
    manifest = grid.to_manifest()
    assert manifest["spacing"]["east"] == pytest.approx(56.0)
    assert manifest["spacing"]["north"] == pytest.approx(5.6)
    assert manifest["rowOrder"] == "north_to_south"
    assert manifest["columnOrder"] == "west_to_east"


def test_build_grid_defaults_and_boundary_values() -> None:
    eastings = [500000.0, 500320.0]
    northings = [3400000.0, 3400180.0]

    default_grid = build_grid(eastings, northings)
    assert (default_grid.width, default_grid.height, default_grid.grid_size) == (100, 100, 100)
    assert default_grid.min_east == pytest.approx(499968.0)
    assert default_grid.max_east == pytest.approx(500352.0)
    assert default_grid.min_north == pytest.approx(3399982.0)
    assert default_grid.max_north == pytest.approx(3400198.0)
    assert default_grid.to_manifest()["gridSize"] == 100
    # 默认网格应覆盖全部样本点。
    assert default_grid.min_east <= min(eastings) <= default_grid.max_east
    assert default_grid.min_north <= min(northings) <= default_grid.max_north

    # buffer_ratio=0 -> 边界等于样本范围；grid_size=2 为允许的最小分辨率。
    zero = build_grid(eastings, northings, grid_size=2, buffer_ratio=0.0)
    assert (zero.width, zero.height) == (2, 2)
    assert zero.min_east == 500000.0
    assert zero.max_east == 500320.0
    assert zero.min_north == 3400000.0
    assert zero.max_north == 3400180.0
    np.testing.assert_allclose(zero.east_coords(), [500000.0, 500320.0])
    np.testing.assert_allclose(zero.north_coords(), [3400180.0, 3400000.0])

    # 允许上界：grid_size=512、buffer_ratio=5。
    edge = build_grid(eastings, northings, grid_size=512, buffer_ratio=5.0)
    assert edge.grid_size == 512
    assert edge.min_east == pytest.approx(500000.0 - 5.0 * 320.0)
    assert edge.max_east == pytest.approx(500320.0 + 5.0 * 320.0)
    assert edge.min_north == pytest.approx(3400000.0 - 5.0 * 180.0)
    assert edge.max_north == pytest.approx(3400180.0 + 5.0 * 180.0)


def test_build_grid_accepts_numpy_and_integer_inputs() -> None:
    eastings = np.array([0, 10, 20], dtype=np.int64)
    northings = np.array([5.0, 15.0, 25.0], dtype=np.float64)
    grid = build_grid(eastings, northings, grid_size=3, buffer_ratio=0.0)
    assert grid.min_east == pytest.approx(0.0)
    assert grid.max_east == pytest.approx(20.0)
    assert grid.min_north == pytest.approx(5.0)
    assert grid.max_north == pytest.approx(25.0)


@pytest.mark.parametrize(
    ("eastings", "northings", "kwargs"),
    [
        ([], [], {}),
        ([0.0, 1.0], [0.0], {}),
        ([0.0, float("nan")], [0.0, 1.0], {}),
        ([0.0, 1.0], [0.0, float("inf")], {}),
        ([1.0, 1.0], [0.0, 1.0], {}),
        ([0.0, 1.0], [2.0, 2.0], {}),
        ([[0.0, 1.0]], [0.0, 1.0], {}),
        ("01", [0.0, 1.0], {}),
        ([0.0, 1.0], [0.0, 1.0], {"grid_size": 1}),
        ([0.0, 1.0], [0.0, 1.0], {"grid_size": 513}),
        ([0.0, 1.0], [0.0, 1.0], {"grid_size": 2.0}),
        ([0.0, 1.0], [0.0, 1.0], {"grid_size": True}),
        ([0.0, 1.0], [0.0, 1.0], {"grid_size": "100"}),
        ([0.0, 1.0], [0.0, 1.0], {"buffer_ratio": -0.01}),
        ([0.0, 1.0], [0.0, 1.0], {"buffer_ratio": 5.01}),
        ([0.0, 1.0], [0.0, 1.0], {"buffer_ratio": float("nan")}),
        ([0.0, 1.0], [0.0, 1.0], {"buffer_ratio": float("inf")}),
        ([0.0, 1.0], [0.0, 1.0], {"buffer_ratio": "0.1"}),
        ([0.0, 1.0], [0.0, 1.0], {"buffer_ratio": True}),
    ],
)
def test_build_grid_rejects_invalid_inputs(
    eastings: object, northings: object, kwargs: dict[str, object]
) -> None:
    with pytest.raises(GeologyInterpError):
        build_grid(eastings, northings, **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "overrides",
    [
        {"width": 1},
        {"height": 1},
        {"width": 100.0},
        {"width": True},
        {"grid_size": 1},
        {"grid_size": 513},
        {"grid_size": 2.5},
        {"min_east": 10.0, "max_east": 10.0},
        {"min_east": 11.0, "max_east": 10.0},
        {"min_north": 20.0, "max_north": 10.0},
        {"min_east": float("nan")},
        {"max_north": float("inf")},
    ],
)
def test_gridspec_rejects_invalid_geometry(overrides: dict[str, object]) -> None:
    params: dict[str, object] = {
        "width": 5,
        "height": 5,
        "min_east": 0.0,
        "max_east": 10.0,
        "min_north": 0.0,
        "max_north": 10.0,
        "grid_size": 5,
    }
    params.update(overrides)
    with pytest.raises(GeologyInterpError):
        GridSpec(**params)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 插值：样本复现、常数场、单/双样本、网格方向
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", METHODS)
def test_sample_reproduction_all_methods(method: str) -> None:
    grid = _node_grid()
    field = interpolate_field(_SAMPLE_XS, _SAMPLE_YS, _SAMPLE_VALUES, grid, method)
    assert isinstance(field, np.ndarray)
    assert field.shape == (grid.height, grid.width)
    assert field.dtype == np.float64
    assert field.flags.c_contiguous
    assert np.isfinite(field).all()
    atol = 1e-9 if method == "idw" else 1e-5
    for east, north, value in _SAMPLE_POINTS:
        row, col = _node(grid, east, north)
        assert field[row, col] == pytest.approx(value, abs=atol)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("constant", [42.5, -17.25])
def test_constant_field_is_reproduced(method: str, constant: float) -> None:
    grid = _node_grid()
    values = np.full(len(_SAMPLE_XS), constant, dtype=np.float64)
    field = interpolate_field(_SAMPLE_XS, _SAMPLE_YS, values, grid, method)
    assert field.shape == (grid.height, grid.width)
    assert field.dtype == np.float64
    assert np.isfinite(field).all()
    np.testing.assert_allclose(field, constant, atol=1e-6, rtol=0.0)


@pytest.mark.parametrize("method", METHODS)
def test_single_sample_returns_exact_constant(method: str) -> None:
    grid = _node_grid()
    field = interpolate_field([4.25], [7.5], [123.75], grid, method)
    assert field.shape == (grid.height, grid.width)
    assert field.dtype == np.float64
    assert np.all(field == 123.75)


@pytest.mark.parametrize("method", METHODS)
def test_two_samples_all_methods(method: str) -> None:
    grid = _node_grid()
    field = interpolate_field([0.0, 10.0], [0.0, 10.0], [10.0, 50.0], grid, method)
    assert field.shape == (grid.height, grid.width)
    assert np.isfinite(field).all()
    assert field[_node(grid, 0.0, 0.0)] == pytest.approx(10.0, abs=1e-5)
    assert field[_node(grid, 10.0, 10.0)] == pytest.approx(50.0, abs=1e-5)


def test_rbf_two_samples_falls_back_to_idw() -> None:
    # 2 个样本无法确定 TPS 的仿射多项式 -> 回退 IDW。
    grid = _node_grid()
    idw_field = interpolate_field([0.0, 10.0], [0.0, 10.0], [10.0, 50.0], grid, "idw")
    rbf_field = interpolate_field([0.0, 10.0], [0.0, 10.0], [10.0, 50.0], grid, "rbf")
    np.testing.assert_array_equal(rbf_field, idw_field)
    assert rbf_field[_node(grid, 0.0, 0.0)] == 10.0
    assert rbf_field[_node(grid, 10.0, 10.0)] == 50.0


def test_grid_row0_is_north_and_col0_is_west() -> None:
    grid = GridSpec(
        width=3,
        height=3,
        min_east=0.0,
        max_east=2.0,
        min_north=0.0,
        max_north=2.0,
        grid_size=3,
    )
    # 四角样本，value = 10 * north + east。
    xs = [0.0, 2.0, 0.0, 2.0]
    ys = [0.0, 0.0, 2.0, 2.0]
    values = [0.0, 2.0, 20.0, 22.0]
    field = interpolate_field(xs, ys, values, grid, "idw")
    # 西北角（east=0, north=2）必须是 row=0、col=0。
    assert field[0, 0] == pytest.approx(20.0)
    assert field[0, 2] == pytest.approx(22.0)
    assert field[2, 0] == pytest.approx(0.0)
    assert field[2, 2] == pytest.approx(2.0)
    # 北侧（第 0 行）值更大、西侧（第 0 列）值更小。
    assert field[0].mean() > field[-1].mean()
    assert field[:, 0].mean() < field[:, -1].mean()


def test_rectangular_grid_spec_is_supported() -> None:
    # 契约中 build_grid 产出正方形网格，但 GridSpec 允许独立 width/height（后续扩展）。
    grid = GridSpec(
        width=5,
        height=3,
        min_east=0.0,
        max_east=4.0,
        min_north=0.0,
        max_north=2.0,
        grid_size=5,
    )
    xs = [0.0, 4.0, 0.0, 4.0]
    ys = [0.0, 0.0, 2.0, 2.0]
    values = [0.0, 4.0, 20.0, 24.0]
    field = interpolate_field(xs, ys, values, grid, "idw")
    assert field.shape == (3, 5)
    assert grid.spacing == pytest.approx((1.0, 1.0))
    assert field[0, 0] == pytest.approx(20.0)
    assert field[0, 4] == pytest.approx(24.0)
    assert field[2, 0] == pytest.approx(0.0)
    assert field[2, 4] == pytest.approx(4.0)
    assert field[0].mean() > field[-1].mean()
    assert field[:, 0].mean() < field[:, -1].mean()


@pytest.mark.parametrize("method", METHODS)
def test_duplicate_sample_coordinates_average_values(method: str) -> None:
    grid = _node_grid()
    xs = [0.0, 0.0, 10.0, 10.0, 5.0]
    ys = [0.0, 0.0, 0.0, 10.0, 5.0]
    values = [10.0, 20.0, 30.0, 40.0, 25.0]
    field = interpolate_field(xs, ys, values, grid, method)
    assert field.shape == (grid.height, grid.width)
    assert np.isfinite(field).all()
    atol = 1e-9 if method == "idw" else 1e-5
    # (0, 0) 的两个重合样本合并为均值 15。
    assert field[_node(grid, 0.0, 0.0)] == pytest.approx(15.0, abs=atol)
    assert field[_node(grid, 10.0, 0.0)] == pytest.approx(30.0, abs=atol)
    assert field[_node(grid, 10.0, 10.0)] == pytest.approx(40.0, abs=atol)
    assert field[_node(grid, 5.0, 5.0)] == pytest.approx(25.0, abs=atol)


# ---------------------------------------------------------------------------
# 共线回退、TPS 精度、平滑性与数值稳健性
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("xs", "ys", "values"),
    [
        # 对角共线
        ([0.0, 1.0, 2.0, 3.0, 4.0], [0.0, 1.0, 2.0, 3.0, 4.0], [10.0, 20.0, 30.0, 40.0, 50.0]),
        # 水平共线（北坐标恒定）
        ([1.0, 3.0, 5.0, 7.0, 9.0], [5.0, 5.0, 5.0, 5.0, 5.0], [8.0, 6.0, 4.0, 2.0, 0.0]),
        # 垂直共线（东坐标恒定）
        ([4.0, 4.0, 4.0, 4.0], [1.0, 3.0, 5.0, 9.0], [1.0, 3.0, 7.0, 9.0]),
    ],
)
def test_collinear_points_are_handled_gracefully(
    xs: list[float], ys: list[float], values: list[float]
) -> None:
    grid = GridSpec(
        width=21,
        height=21,
        min_east=0.0,
        max_east=10.0,
        min_north=0.0,
        max_north=10.0,
        grid_size=21,
    )
    fields = {method: interpolate_field(xs, ys, values, grid, method) for method in METHODS}
    for method, field in fields.items():
        assert field.shape == (21, 21), method
        assert field.dtype == np.float64, method
        assert np.isfinite(field).all(), method

    # RBF 在共线样本上必须优雅回退到 IDW（结果逐元素一致）。
    np.testing.assert_array_equal(fields["rbf"], fields["idw"])
    # 共线样本点均为网格节点：两种精确方法应复现样本值；克里金在共线数据上仍可正常求解。
    for east, north, value in zip(xs, ys, values, strict=True):
        row, col = _node(grid, east, north)
        assert fields["idw"][row, col] == pytest.approx(value, abs=1e-9)
        assert fields["rbf"][row, col] == pytest.approx(value, abs=1e-9)
        assert fields["kriging"][row, col] == pytest.approx(value, abs=1e-5)


def test_rbf_reproduces_affine_surface() -> None:
    # 薄板样条含一次仿射多项式：对平面数据应在整个网格上精确复现。
    grid = _node_grid()
    xs = np.array([0.0, 0.0, 10.0, 10.0, 5.0, 2.0])
    ys = np.array([0.0, 10.0, 0.0, 10.0, 5.0, 8.0])
    values = 100.0 + 2.0 * xs + 3.0 * ys
    field = interpolate_field(xs, ys, values, grid, "rbf")
    expected = 100.0 + 2.0 * grid.east_coords()[None, :] + 3.0 * grid.north_coords()[:, None]
    np.testing.assert_allclose(field, expected, atol=1e-6, rtol=0.0)


def test_kriging_and_rbf_are_smooth_and_bounded() -> None:
    xs = np.array([0.0, 3.0, 7.0, 10.0, 1.0, 9.0, 5.0, 2.5, 7.5])
    ys = np.array([0.0, 0.5, 1.0, 0.0, 6.0, 7.0, 5.0, 9.0, 8.5])
    values = 100.0 + 8.0 * np.sin(xs / 3.0) + 3.0 * np.cos(ys / 2.0) + 0.4 * xs
    grid = GridSpec(
        width=21,
        height=21,
        min_east=0.0,
        max_east=10.0,
        min_north=0.0,
        max_north=10.0,
        grid_size=21,
    )
    value_span = float(values.max() - values.min())
    for method in ("kriging", "rbf"):
        field = interpolate_field(xs, ys, values, grid, method)
        assert np.isfinite(field).all(), method
        # 非平凡曲面。
        assert float(field.max() - field.min()) > 0.1 * value_span, method
        # 相邻网格节点的高差受控（无跳变/尖刺）。
        adjacent = max(
            float(np.abs(np.diff(field, axis=0)).max()),
            float(np.abs(np.diff(field, axis=1)).max()),
        )
        assert adjacent < 0.25 * value_span, f"{method} 相邻高差 {adjacent}"
        # 不出现严重过冲。
        assert float(field.min()) > float(values.min()) - 0.5 * value_span, method
        assert float(field.max()) < float(values.max()) + 0.5 * value_span, method


def test_large_projected_coordinates_are_stable() -> None:
    # UTM 量级坐标 + 小范围：归一化后求解，样本点处仍能高精度复现。
    east_offsets = np.array([0.0, 80.0, 320.0, 40.0, 240.0, 160.0])
    north_offsets = np.array([0.0, 120.0, 40.0, 200.0, 280.0, 360.0])
    xs = 500000.0 + east_offsets
    ys = 3400000.0 + north_offsets
    values = 100.0 + 2.0 * east_offsets / 100.0 + 3.0 * north_offsets / 100.0
    grid = GridSpec(
        width=11,
        height=11,
        min_east=500000.0,
        max_east=500400.0,
        min_north=3400000.0,
        max_north=3400400.0,
        grid_size=11,
    )
    idw_field = interpolate_field(xs, ys, values, grid, "idw")
    for east, north, value in zip(xs, ys, values, strict=True):
        row, col = _node(grid, float(east), float(north))
        assert idw_field[row, col] == pytest.approx(float(value), abs=1e-9)
    for method in ("kriging", "rbf"):
        field = interpolate_field(xs, ys, values, grid, method)
        assert np.isfinite(field).all(), method
        assert float(field.std()) > 0.0, method
        for east, north, value in zip(xs, ys, values, strict=True):
            row, col = _node(grid, float(east), float(north))
            assert field[row, col] == pytest.approx(float(value), abs=1e-4)


@pytest.mark.parametrize("method", METHODS)
def test_clustered_and_near_duplicate_samples_stay_finite(method: str) -> None:
    grid = _node_grid()
    xs = [5.0, 5.0 + 1e-9, 5.0, 5.0, 0.0, 10.0]
    ys = [5.0, 5.0, 5.0 + 1e-9, 5.0, 0.0, 10.0]
    values = [100.0, 101.0, 102.0, 103.0, 90.0, 120.0]
    field = interpolate_field(xs, ys, values, grid, method)
    assert field.shape == (grid.height, grid.width)
    assert field.dtype == np.float64
    assert np.isfinite(field).all()


# ---------------------------------------------------------------------------
# 确定性、顺序无关性、输入不变性
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", METHODS)
def test_deterministic_and_order_invariant(method: str) -> None:
    grid = _node_grid()
    first = interpolate_field(_SAMPLE_XS, _SAMPLE_YS, _SAMPLE_VALUES, grid, method)
    second = interpolate_field(_SAMPLE_XS, _SAMPLE_YS, _SAMPLE_VALUES, grid, method)
    assert np.array_equal(first, second)

    permutation = [3, 0, 6, 1, 5, 2, 4]
    shuffled = interpolate_field(
        [_SAMPLE_XS[i] for i in permutation],
        [_SAMPLE_YS[i] for i in permutation],
        [_SAMPLE_VALUES[i] for i in permutation],
        grid,
        method,
    )
    np.testing.assert_allclose(shuffled, first, atol=1e-10, rtol=0.0)


def test_default_method_is_kriging_and_aliases_normalize() -> None:
    grid = _node_grid()
    default_field = interpolate_field(_SAMPLE_XS, _SAMPLE_YS, _SAMPLE_VALUES, grid)
    kriging_field = interpolate_field(_SAMPLE_XS, _SAMPLE_YS, _SAMPLE_VALUES, grid, "kriging")
    np.testing.assert_array_equal(default_field, kriging_field)
    for alias, canonical in (("KRIGING", "kriging"), (" Rbf ", "rbf"), ("IDW", "idw")):
        np.testing.assert_array_equal(
            interpolate_field(_SAMPLE_XS, _SAMPLE_YS, _SAMPLE_VALUES, grid, alias),
            interpolate_field(_SAMPLE_XS, _SAMPLE_YS, _SAMPLE_VALUES, grid, canonical),
        )


@pytest.mark.parametrize("method", METHODS)
def test_numpy_inputs_are_not_mutated(method: str) -> None:
    grid = _node_grid()
    xs = np.array(_SAMPLE_XS, dtype=np.float64)
    ys = np.array(_SAMPLE_YS, dtype=np.float64)
    values = np.array(_SAMPLE_VALUES, dtype=np.float64)
    xs_before = xs.copy()
    ys_before = ys.copy()
    values_before = values.copy()
    field = interpolate_field(xs, ys, values, grid, method)
    assert field.shape == (grid.height, grid.width)
    np.testing.assert_array_equal(xs, xs_before)
    np.testing.assert_array_equal(ys, ys_before)
    np.testing.assert_array_equal(values, values_before)


# ---------------------------------------------------------------------------
# 取消回调
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", METHODS)
def test_cancel_check_raise_style_propagates(method: str) -> None:
    grid = build_grid(
        [0.0, 100.0, 200.0, 50.0],
        [0.0, 100.0, 50.0, 200.0],
        grid_size=64,
        buffer_ratio=0.1,
    )
    calls = 0

    def cancel_check() -> None:
        nonlocal calls
        calls += 1
        if calls >= 2:
            raise _CancelSignal("cancelled")

    with pytest.raises(_CancelSignal):
        interpolate_field(
            [0.0, 100.0, 200.0, 50.0],
            [0.0, 100.0, 50.0, 200.0],
            [10.0, 20.0, 30.0, 40.0],
            grid,
            method,
            cancel_check=cancel_check,
        )
    assert calls == 2


def test_cancel_check_raised_mid_evaluation() -> None:
    rng = np.random.default_rng(3)
    xs = rng.uniform(0.0, 1000.0, 10)
    ys = rng.uniform(0.0, 800.0, 10)
    values = rng.uniform(50.0, 150.0, 10)
    grid = build_grid(xs, ys, grid_size=100)
    calls = 0

    def cancel_check() -> None:
        nonlocal calls
        calls += 1
        if calls >= 3:
            raise _CancelSignal("mid-run")

    with pytest.raises(_CancelSignal):
        interpolate_field(xs, ys, values, grid, "kriging", cancel_check=cancel_check)
    # 起始 1 次 + 已计算第 1 个网格块后进入第 2 块时触发；证明分块期间周期性检查。
    assert calls == 3


def test_cancel_check_predicate_truthy_raises_task_canceled() -> None:
    grid = _node_grid()
    calls = 0

    def cancel_check() -> bool:
        nonlocal calls
        calls += 1
        return calls >= 2

    with pytest.raises(TaskCanceledError):
        interpolate_field(
            _SAMPLE_XS,
            _SAMPLE_YS,
            _SAMPLE_VALUES,
            grid,
            "idw",
            cancel_check=cancel_check,
        )
    assert calls == 2


@pytest.mark.parametrize("method", METHODS)
def test_cancel_check_false_completes_and_is_called_repeatedly(method: str) -> None:
    grid = _node_grid()
    calls = 0

    def cancel_check() -> bool:
        nonlocal calls
        calls += 1
        return False

    field = interpolate_field(
        _SAMPLE_XS,
        _SAMPLE_YS,
        _SAMPLE_VALUES,
        grid,
        method,
        cancel_check=cancel_check,
    )
    assert field.shape == (grid.height, grid.width)
    assert np.isfinite(field).all()
    assert calls >= 2


def test_cancel_check_called_for_single_sample() -> None:
    grid = _node_grid()
    calls = 0

    def cancel_check() -> bool:
        nonlocal calls
        calls += 1
        return False

    field = interpolate_field([1.0], [2.0], [3.0], grid, "kriging", cancel_check=cancel_check)
    assert field.shape == (grid.height, grid.width)
    assert calls >= 2


# ---------------------------------------------------------------------------
# 非法输入
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("xs", "ys", "values", "method"),
    [
        ([], [], [], "kriging"),
        ([0.0, 1.0], [0.0], [1.0, 2.0], "kriging"),
        ([0.0, 1.0], [0.0, 1.0], [1.0], "idw"),
        ([0.0, float("nan")], [0.0, 1.0], [1.0, 2.0], "kriging"),
        ([0.0, 1.0], [0.0, float("inf")], [1.0, 2.0], "rbf"),
        ([0.0, 1.0], [0.0, 1.0], [1.0, float("-inf")], "idw"),
        ([[0.0, 1.0]], [0.0, 1.0], [1.0, 2.0], "kriging"),
        ("01", [0.0, 1.0], [1.0, 2.0], "kriging"),
        ([0.0, 1.0], "01", [1.0, 2.0], "kriging"),
        ([0.0, 1.0], [0.0, 1.0], ["a", "b"], "kriging"),
        ([None, 1.0], [0.0, 1.0], [1.0, 2.0], "kriging"),
        ([0.0, 1.0], [0.0, 1.0], [1.0, 2.0], "nearest"),
        ([0.0, 1.0], [0.0, 1.0], [1.0, 2.0], ""),
        ([0.0, 1.0], [0.0, 1.0], [1.0, 2.0], None),
    ],
)
def test_interpolate_field_rejects_invalid_inputs(
    xs: object, ys: object, values: object, method: object
) -> None:
    with pytest.raises(GeologyInterpError):
        interpolate_field(xs, ys, values, _node_grid(), method)  # type: ignore[arg-type]


def test_interpolate_field_rejects_bad_grid_and_cancel_check() -> None:
    grid = _node_grid()
    with pytest.raises(GeologyInterpError):
        interpolate_field([0.0, 1.0], [0.0, 1.0], [1.0, 2.0], "not-a-grid")  # type: ignore[arg-type]
    with pytest.raises(GeologyInterpError):
        interpolate_field(
            [0.0, 1.0],
            [0.0, 1.0],
            [1.0, 2.0],
            grid,
            cancel_check=123,  # type: ignore[arg-type]
        )

    # 单一样本但取消回调立即抛异常：取消优先于提前返回。
    def cancel_immediately() -> None:
        raise _CancelSignal("early")

    with pytest.raises(_CancelSignal):
        interpolate_field(
            [1.0],
            [2.0],
            [3.0],
            grid,
            cancel_check=cancel_immediately,
        )


# ---------------------------------------------------------------------------
# 性能预算
# ---------------------------------------------------------------------------


def test_performance_10_samples_100x100() -> None:
    rng = np.random.default_rng(20261223)
    xs = rng.uniform(0.0, 1000.0, 10)
    ys = rng.uniform(0.0, 800.0, 10)
    values = rng.uniform(50.0, 150.0, 10)
    grid = build_grid(xs, ys)
    assert (grid.width, grid.height) == (100, 100)
    for method in METHODS:
        start = time.perf_counter()
        field = interpolate_field(xs, ys, values, grid, method)
        elapsed = time.perf_counter() - start
        assert field.shape == (100, 100), method
        assert np.isfinite(field).all(), method
        assert elapsed < 1.0, f"{method} 插值耗时 {elapsed:.3f}s，超过 1s 预算"
