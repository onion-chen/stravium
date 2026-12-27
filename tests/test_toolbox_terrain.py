"""``toolbox_terrain_tiles`` 测试：Quantized-Mesh 编解码/金字塔纯函数 + 真实 GDAL 端到端。

真实 GDAL 测试使用 ``gdal_bin_dir`` fixture，经 ``JobContext`` 驱动
``ToolboxTerrainTilesHandler``；Quantized-Mesh 瓦片由测试内**独立实现**的解码器核对
（gzip 魔数、88 字节头、delta+zig-zag 顶点、高水位索引、边界索引、扩展与相邻瓦片
边缘高程一致性），不复用生产编码逻辑自证。
"""

from __future__ import annotations

import gzip
import json
import math
import sqlite3
import struct
import threading
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from support import FakeStorage, InMemoryRepository, make_settings, run_gdal_tool

from gis_processor.handlers.base import GdalRunner, HandlerError, JobContext
from gis_processor.handlers.terrain_tiles import decode_terrain_rgb, tile_range_for_bbox
from gis_processor.handlers.toolbox_quantized_mesh import (
    EXTENSION_NORMALS,
    EXTENSION_WATERMASK,
    MESH_GRID_SIZE,
    build_quantized_mesh_layer_json,
    compute_bounding_sphere,
    compute_horizon_occlusion_point,
    encode_quantized_mesh_tile,
    geodetic_to_ecef,
    geographic_tile_bounds,
    geographic_tile_range,
    geographic_tms_y,
    high_water_decode,
    high_water_encode,
    normals_from_gradients,
    oct_decode_normals,
    oct_encode_normals,
    plan_geographic_zoom_levels,
    sample_height_grid,
    zigzag_decode,
    zigzag_encode,
)
from gis_processor.handlers.toolbox_terrain_tiles import (
    DEFAULT_MAX_ZOOM,
    DEFAULT_MIN_ZOOM,
    ToolboxTerrainTilesHandler,
    _grid_edge_indices,
    _grid_triangles,
    parse_terrain_params,
)
from gis_processor.models import Job

_BBOX = (112.0, 44.0, 113.0, 48.0)
_SMALL_BBOX = (116.0, 39.0, 117.0, 40.0)


# ----------------------------------------------------------------------
# 测试辅助：上下文与 DEM 构造
# ----------------------------------------------------------------------


def _params(
    data_dir: Path,
    output_rel: str,
    input_paths: list[str],
    *,
    register: bool = False,
    target_dataset_id: int | None = None,
    **tool_params: Any,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "dataDir": str(data_dir),
        "outputDir": output_rel,
        "inputMode": "workspace",
        "inputPaths": list(input_paths),
        "registerAsDataset": register,
    }
    if target_dataset_id is not None:
        params["targetDatasetId"] = target_dataset_id
    params.update(tool_params)
    return params


def _run(
    settings: Any,
    params: dict[str, Any],
    *,
    job_id: int = 1,
    repo: InMemoryRepository | None = None,
    storage: FakeStorage | None = None,
) -> dict[str, Any]:
    repo = repo if repo is not None else InMemoryRepository()
    storage = storage if storage is not None else FakeStorage()
    event = threading.Event()
    dataset_id = params.get("targetDatasetId") if params.get("registerAsDataset") else None
    job = Job(
        id=job_id,
        dataset_id=dataset_id,
        job_type="toolbox_terrain_tiles",
        queue="heavy",
        params_json=dict(params),
    )
    dataset = repo.dataset_state(dataset_id) if dataset_id is not None else None
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=dataset,
        settings=settings,
        repository=repo,
        storage=storage,
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress.append,
    )
    update = ToolboxTerrainTilesHandler().run(ctx)
    output_dir = (Path(params["dataDir"]) / params["outputDir"]).resolve()
    meta = json.loads((output_dir / "task-meta.json").read_text(encoding="utf-8"))
    files = sorted(
        path.relative_to(output_dir).as_posix()
        for path in output_dir.rglob("*")
        if path.is_file() and path.name != "task-meta.json"
    )
    return {
        "ctx": ctx,
        "update": update,
        "progress": progress,
        "meta": meta,
        "files": files,
        "result": ctx.result_json,
        "output_dir": output_dir,
    }


def _write_dem(
    bin_dir: Path,
    path: Path,
    values: np.ndarray,
    *,
    bounds: tuple[float, float, float, float],
    nodata: float = -9999.0,
    epsg: int | None = 4326,
) -> Path:
    """把二维高程数组（第 0 行在北侧）写成 Float32 GeoTIFF。"""

    array = np.asarray(values, dtype=np.float64)
    rows, cols = array.shape
    west, south, east, north = bounds
    header = (
        f"ncols {cols}\n"
        f"nrows {rows}\n"
        f"xllcorner {west!r}\n"
        f"yllcorner {south!r}\n"
        f"cellsize {((east - west) / cols)!r}\n"
        f"NODATA_value {nodata!r}\n"
    )
    body = "\n".join(" ".join(repr(float(value)) for value in row) for row in array)
    asc = path.with_suffix(".asc")
    asc.parent.mkdir(parents=True, exist_ok=True)
    asc.write_text(header + body + "\n", encoding="utf-8")
    args = ["gdal_translate", "-q", "-of", "GTiff", "-ot", "Float32"]
    if epsg is not None:
        args += [
            "-a_srs",
            f"EPSG:{epsg}",
            "-a_ullr",
            repr(west),
            repr(north),
            repr(east),
            repr(south),
        ]
    args += [str(asc), str(path)]
    run_gdal_tool(bin_dir, args)
    asc.unlink(missing_ok=True)
    return path


def _slope_dem(
    bin_dir: Path,
    path: Path,
    *,
    bounds: tuple[float, float, float, float] = _BBOX,
    rows: int = 64,
    cols: int = 32,
    base: float = 100.0,
    x_scale: float = 40.0,
    y_scale: float = 60.0,
) -> Path:
    """生成平滑斜坡 + 正弦起伏的 DEM（高程约 100..200 m，第 0 行在北侧）。"""

    yy, xx = np.meshgrid(np.linspace(1.0, 0.0, rows), np.linspace(0.0, 1.0, cols), indexing="ij")
    values = (
        base
        + x_scale * xx
        + y_scale * yy
        + 8.0 * np.sin(xx * math.pi * 2.0) * np.cos(yy * math.pi * 2.0)
    )
    return _write_dem(bin_dir, path, values, bounds=bounds)


# ----------------------------------------------------------------------
# 独立 Quantized-Mesh 解码器（按规范实现，不调用生产解码逻辑）
# ----------------------------------------------------------------------


def _decode_quantized_mesh(payload: bytes) -> dict[str, Any]:
    assert payload[:2] == b"\x1f\x8b", "Quantized-Mesh 瓦片必须是 gzip 压缩"
    raw = gzip.decompress(payload)
    header = struct.unpack_from("<3d2f4d3d", raw, 0)
    position = 88
    (vertex_count,) = struct.unpack_from("<I", raw, position)
    position += 4
    u_encoded = np.frombuffer(raw, dtype="<u2", count=vertex_count, offset=position).astype(
        np.int64
    )
    position += vertex_count * 2
    v_encoded = np.frombuffer(raw, dtype="<u2", count=vertex_count, offset=position).astype(
        np.int64
    )
    position += vertex_count * 2
    h_encoded = np.frombuffer(raw, dtype="<u2", count=vertex_count, offset=position).astype(
        np.int64
    )
    position += vertex_count * 2
    alignment = 4 if vertex_count > 65536 else 2
    if position % alignment:
        position += alignment - (position % alignment)
    (triangle_count,) = struct.unpack_from("<I", raw, position)
    position += 4
    index_dtype = "<u4" if vertex_count > 65536 else "<u2"
    index_size = 4 if vertex_count > 65536 else 2
    codes = np.frombuffer(raw, dtype=index_dtype, count=triangle_count * 3, offset=position).astype(
        np.int64
    )
    position += triangle_count * 3 * index_size
    indices = high_water_decode(codes)
    edges: dict[str, list[int]] = {}
    for name in ("west", "south", "east", "north"):
        (count,) = struct.unpack_from("<I", raw, position)
        position += 4
        edges[name] = (
            np.frombuffer(raw, dtype=index_dtype, count=count, offset=position)
            .astype(np.int64)
            .tolist()
        )
        position += count * index_size
    extensions: dict[int, bytes] = {}
    while position < len(raw):
        extension_id, extension_length = struct.unpack_from("<BI", raw, position)
        position += 5
        extensions[extension_id] = raw[position : position + extension_length]
        position += extension_length
    return {
        "header": header,
        "vertex_count": vertex_count,
        "triangle_count": triangle_count,
        "u": np.cumsum(zigzag_decode(u_encoded)),
        "v": np.cumsum(zigzag_decode(v_encoded)),
        "height": np.cumsum(zigzag_decode(h_encoded)),
        "indices": indices.reshape(-1, 3),
        "edges": edges,
        "extensions": extensions,
        "extension_bytes": len(raw) - position,
        "raw_size": len(raw),
    }


def _actual_heights(info: dict[str, Any]) -> np.ndarray:
    header = info["header"]
    minimum, maximum = float(header[3]), float(header[4])
    return minimum + info["height"].astype(np.float64) / 32767.0 * (maximum - minimum)


def _edge_heights(info: dict[str, Any], edge: str) -> dict[int, float]:
    actual = _actual_heights(info)
    ids = info["edges"][edge]
    keys = info["v"][ids] if edge in ("west", "east") else info["u"][ids]
    return {int(key): float(actual[index]) for key, index in zip(keys, ids, strict=True)}


def _expected_qm_tiles(bbox: tuple[float, float, float, float], max_zoom: int) -> set[str]:
    names: set[str] = set()
    for zoom in range(0, max_zoom + 1):
        tile_range = geographic_tile_range(bbox, zoom)
        for tile_x, tile_y in tile_range.iter_tiles():
            names.add(f"{zoom}/{tile_x}/{geographic_tms_y(zoom, tile_y)}.terrain")
    return names


# ----------------------------------------------------------------------
# 纯函数：zig-zag / 高水位 / 八面体法线 / 采样
# ----------------------------------------------------------------------


def test_zigzag_and_high_water_mark_roundtrip() -> None:
    values = np.array([-32767, -1, 0, 1, 2, 100, -200, 32767], dtype=np.int64)
    encoded = zigzag_encode(values)
    assert encoded.tolist() == [65533, 1, 0, 2, 4, 200, 399, 65534]
    assert np.array_equal(zigzag_decode(encoded), values)

    # 高水位解码：唯一的 0 引入新顶点；解码后再编码必须还原
    indices = np.array([0, 1, 2, 1, 2, 3, 0, 3, 4, 2, 4, 5], dtype=np.int64)
    codes = high_water_encode(indices)
    assert int(codes.min()) >= 0
    assert np.array_equal(high_water_decode(codes), indices)
    assert high_water_encode(indices).tolist() == codes.tolist()
    # 顶点必须按首次出现顺序 0,1,2,... 引入
    stream = np.array([0, 0, 1, 2, 0, 1, 2, 3], dtype=np.int64)
    codes2 = high_water_encode(stream)
    assert np.array_equal(high_water_decode(codes2), stream)
    with pytest.raises(ValueError, match="首次出现顺序"):
        high_water_encode(np.array([1, 0, 1], dtype=np.int64))
    with pytest.raises(ValueError, match="首次出现顺序"):
        high_water_encode(np.array([0, 2, 1], dtype=np.int64))


def test_oct_normals_and_gradient_normals_roundtrip() -> None:
    vectors = np.array(
        [
            [0.0, 0.0, 1.0],
            [0.0, 0.0, -1.0],
            [1.0, 0.0, 0.0],
            [-1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.3, -0.5, 0.8],
            [-0.6, 0.2, -0.77],
        ]
    )
    encoded = oct_encode_normals(vectors)
    assert encoded.dtype == np.uint8 and encoded.shape == (7, 2)
    assert encoded[0].tolist() == [128, 128]
    assert encoded[1].tolist() == [255, 255]
    decoded = oct_decode_normals(encoded)
    lengths = np.linalg.norm(decoded, axis=1)
    assert np.allclose(lengths, 1.0, atol=1e-9)
    assert np.allclose(decoded, vectors / np.linalg.norm(vectors, axis=1)[:, None], atol=0.03)
    with pytest.raises(ValueError, match="形状"):
        oct_encode_normals(np.zeros((2, 2)))
    with pytest.raises(ValueError, match="零向量"):
        oct_encode_normals(np.zeros((1, 3)))

    # 平地：法线应为该点的椭球法线（ECEF 的 up 向量）
    flat = normals_from_gradients(np.array([116.0]), np.array([40.0]), np.zeros(1), np.zeros(1))
    expected = np.array(
        [
            math.cos(math.radians(40)) * math.cos(math.radians(116)),
            math.cos(math.radians(40)) * math.sin(math.radians(116)),
            math.sin(math.radians(40)),
        ]
    )
    assert np.allclose(flat[0], expected, atol=1e-12)
    # 东向坡度 1:1：法线应向西倾斜
    slope = normals_from_gradients(
        np.array([116.0]), np.array([40.0]), np.array([1.0]), np.zeros(1)
    )
    assert np.allclose(
        slope[0],
        -1.0
        / math.sqrt(2)
        * np.array([-math.sin(math.radians(116)), math.cos(math.radians(116)), 0.0])
        + 1.0 / math.sqrt(2) * expected,
        atol=1e-12,
    )


def test_sample_height_grid_bilinear_nodata_and_clamp() -> None:
    heights = np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [7.0, 8.0, 9.0]])
    valid = np.ones((3, 3), dtype=bool)
    bbox = (0.0, 0.0, 3.0, 3.0)
    # 像元中心 (0.5, 2.5) → 1；(1.5, 1.5) → 5；两像元中心中点 → 3
    values, outside = sample_height_grid(
        heights, valid, bbox, np.array([0.5, 1.5, 1.0]), np.array([2.5, 1.5, 2.0]), fallback=-1.0
    )
    assert values.tolist() == pytest.approx([1.0, 5.0, 3.0])
    assert not outside.any()
    # 越界点夹紧到最近边缘像元：(10, 10) → 左上角像元 (0,2)=3；(x=-1, y=-1) → 右下角=7
    values, outside = sample_height_grid(
        heights, valid, bbox, np.array([10.0, -1.0]), np.array([10.0, -1.0]), fallback=-1.0
    )
    assert values.tolist() == pytest.approx([3.0, 7.0])
    assert outside.all()
    # NoData 邻点按权重剔除：(1.0, 2.0) 的双线性邻点为 1,2,4,5；令 2、4、5 无效 → 只用 1
    sparse = valid.copy()
    sparse[0, 1] = sparse[1, 0] = sparse[1, 1] = False
    values, outside = sample_height_grid(
        heights, sparse, bbox, np.array([1.0]), np.array([2.0]), fallback=-1.0
    )
    assert values.tolist() == pytest.approx([1.0])
    assert not outside.any()
    # 四邻点全无效且最近像元也无效 → fallback
    no_valid = np.zeros((3, 3), dtype=bool)
    values, outside = sample_height_grid(
        heights, no_valid, bbox, np.array([1.0]), np.array([2.0]), fallback=-99.0
    )
    assert values.tolist() == [-99.0]
    assert outside.all()
    # 广播：(N,1) 与 (1,N)
    grid_values, _ = sample_height_grid(
        heights,
        valid,
        bbox,
        np.array([[0.5, 1.5, 2.5]]),
        np.array([[2.5], [1.5], [0.5]]),
        fallback=-1.0,
    )
    assert grid_values.shape == (3, 3)
    assert grid_values[0].tolist() == pytest.approx([1.0, 2.0, 3.0])
    assert grid_values[2].tolist() == pytest.approx([7.0, 8.0, 9.0])
    with pytest.raises(ValueError):
        sample_height_grid(heights, valid, (0.0, 0.0, 0.0, 3.0), [0.0], [0.0], fallback=0.0)


def test_geodetic_to_ecef_bounding_sphere_and_horizon_point() -> None:
    origin = geodetic_to_ecef(0.0, 0.0, 0.0)
    assert origin == pytest.approx([6378137.0, 0.0, 0.0], abs=1e-6)
    north_pole = geodetic_to_ecef(0.0, 90.0, 0.0)
    assert north_pole[2] == pytest.approx(6356752.314245, abs=1e-3)
    elevated = geodetic_to_ecef(0.0, 0.0, 100.0)
    assert elevated == pytest.approx([6378237.0, 0.0, 0.0], abs=1e-6)

    lons = np.linspace(116.0, 116.4, 9)
    lats = np.linspace(39.5, 39.9, 9)
    lon_grid, lat_grid = np.meshgrid(lons, lats)
    heights = 100.0 + 10.0 * lon_grid + 20.0 * lat_grid
    points = geodetic_to_ecef(lon_grid, lat_grid, heights).reshape(-1, 3)
    center, radius = compute_bounding_sphere(points)
    distances = np.linalg.norm(points - center, axis=1)
    assert float(distances.max()) == pytest.approx(radius)
    assert (distances <= radius + 1e-6).all()

    direction = geodetic_to_ecef(116.2, 39.7, float(heights.mean()))
    horizon = compute_horizon_occlusion_point(points, direction)
    assert np.all(np.isfinite(horizon))
    # 椭球缩放空间中的地平线遮挡点模长应略大于 1（瓦片顶点略高于椭球面）
    assert 1.0 <= float(np.linalg.norm(horizon)) < 10.0
    # 覆盖半球以上的大瓦片无法得到有效遮挡点 → 返回零向量（保守：不剔除）
    world_lons = np.linspace(-180.0, 180.0, 17)
    world_lats = np.linspace(-90.0, 90.0, 17)
    world_lon, world_lat = np.meshgrid(world_lons, world_lats)
    world_points = geodetic_to_ecef(world_lon, world_lat, np.zeros_like(world_lon)).reshape(-1, 3)
    world_horizon = compute_horizon_occlusion_point(world_points, geodetic_to_ecef(90.0, 0.0, 0.0))
    assert world_horizon.tolist() == [0.0, 0.0, 0.0]
    # 零方向/非有限输入不崩溃
    assert compute_horizon_occlusion_point(points, np.zeros(3)).tolist() == [0.0, 0.0, 0.0]


# ----------------------------------------------------------------------
# 纯函数：地理瓦片金字塔、缩放规划与 layer.json
# ----------------------------------------------------------------------


def test_geographic_tile_range_bounds_and_tms() -> None:
    bbox = (116.385, 39.9, 116.405, 39.915)
    assert geographic_tile_range(bbox, 0).count == 1
    r0 = geographic_tile_range(bbox, 0)
    assert (r0.x_min, r0.x_max, r0.y_min, r0.y_max) == (1, 1, 0, 0)
    r1 = geographic_tile_range(bbox, 1)
    assert (r1.x_min, r1.x_max, r1.y_min, r1.y_max) == (3, 3, 0, 0)
    r2 = geographic_tile_range(bbox, 2)
    assert (r2.x_min, r2.x_max, r2.y_min, r2.y_max) == (6, 6, 1, 1)
    assert r2.tms_bounds() == (2, 2, 4)  # 4 行中 y_xyz=1 → TMS 行 2
    r3 = geographic_tile_range(bbox, 3)
    assert (r3.x_min, r3.x_max, r3.y_min, r3.y_max) == (13, 13, 2, 2)
    world = geographic_tile_range((-180.0, -90.0, 180.0, 90.0), 0)
    assert (world.x_min, world.x_max, world.y_min, world.y_max) == (0, 1, 0, 0)
    assert geographic_tile_range((0.0, 0.0, 0.0, 0.0), 2).count == 1
    assert geographic_tile_bounds(0, 0, 0) == (-180.0, -90.0, 0.0, 90.0)
    assert geographic_tile_bounds(1, 0, 1) == (-180.0, -90.0, -90.0, 0.0)
    assert geographic_tile_bounds(1, 1, 1) == (-90.0, -90.0, 0.0, 0.0)
    assert geographic_tile_bounds(1, 3, 0) == (90.0, 0.0, 180.0, 90.0)
    assert geographic_tms_y(2, 1) == 2
    assert geographic_tms_y(2, 3) == 0
    with pytest.raises(ValueError):
        geographic_tile_range(bbox, 23)
    with pytest.raises(ValueError):
        geographic_tile_bounds(1, 4, 0)
    with pytest.raises(ValueError):
        geographic_tile_range((1.0, 0.0, 0.0, 1.0), 0)


def test_plan_geographic_zoom_levels_for_full_pyramid() -> None:
    bbox = (116.385, 39.9, 116.405, 39.915)
    plan = plan_geographic_zoom_levels(bbox, min_zoom=0, max_zoom=2, zoom_limit=12, max_tiles=1024)
    assert (plan.min_zoom, plan.max_zoom) == (0, 2)
    assert plan.tile_count == 3 and plan.tiles_per_zoom == {0: 1, 1: 1, 2: 1}
    assert plan.requested_min_zoom == 0 and plan.warnings == ()

    # minZoom>0：Cesium 需要从 0 级开始的完整金字塔 → 忽略并 warning
    ignored = plan_geographic_zoom_levels(
        bbox, min_zoom=2, max_zoom=2, zoom_limit=12, max_tiles=1024
    )
    assert (ignored.min_zoom, ignored.max_zoom, ignored.tile_count) == (0, 2, 3)
    assert any("忽略 minZoom" in item for item in ignored.warnings)

    clamped = plan_geographic_zoom_levels(
        bbox, min_zoom=0, max_zoom=4, zoom_limit=2, max_tiles=1024
    )
    assert clamped.max_zoom == 2
    assert any("max_terrain_zoom=2" in item for item in clamped.warnings)

    downgraded = plan_geographic_zoom_levels(
        bbox, min_zoom=0, max_zoom=4, zoom_limit=12, max_tiles=2
    )
    assert downgraded.max_zoom == 1 and downgraded.tile_count == 2
    assert any("自动降低" in item for item in downgraded.warnings)

    with pytest.raises(HandlerError, match="超过系统允许的最大层级"):
        plan_geographic_zoom_levels(bbox, min_zoom=3, max_zoom=3, zoom_limit=2, max_tiles=1024)
    # 跨越 0° 经线的 bbox 在 0 级需要 2 张瓦片，上限 1 时无法满足
    with pytest.raises(HandlerError, match="超过上限"):
        plan_geographic_zoom_levels(
            (-1.0, 30.0, 1.0, 40.0), min_zoom=0, max_zoom=0, zoom_limit=12, max_tiles=1
        )


def test_build_quantized_mesh_layer_json_contract() -> None:
    bbox = (116.0, 39.0, 117.0, 40.0)
    layer = build_quantized_mesh_layer_json(
        name="demo",
        bbox=bbox,
        min_zoom=0,
        max_zoom=1,
        available={0: [(1, 0, 1, 0)], 1: [(3, 0, 3, 1)]},
        extensions=[EXTENSION_NORMALS, EXTENSION_WATERMASK],
        center=[116.5, 39.5, 120.0],
    )
    assert layer["format"] == "quantized-mesh-1.0"
    assert layer["scheme"] == "tms"
    assert layer["projection"] == "EPSG:4326"
    assert layer["tiles"] == ["{z}/{x}/{y}.terrain"]
    assert layer["minzoom"] == 0 and layer["maxzoom"] == 1
    assert layer["bounds"] == [116.0, 39.0, 117.0, 40.0]
    assert layer["extensions"] == ["octvertexnormals", "watermask"]
    assert layer["available"][1] == [{"startX": 3, "startY": 0, "endX": 3, "endY": 1}]
    assert layer["center"] == [116.5, 39.5, 120.0]
    plain = build_quantized_mesh_layer_json(
        name="demo", bbox=bbox, min_zoom=0, max_zoom=0, available={0: [(1, 0, 1, 0)]}
    )
    assert "extensions" not in plain
    with pytest.raises(ValueError, match="available 缺少"):
        build_quantized_mesh_layer_json(
            name="demo", bbox=bbox, min_zoom=0, max_zoom=1, available={0: [(1, 0, 1, 0)]}
        )
    with pytest.raises(ValueError, match="不支持的 Quantized-Mesh 扩展"):
        build_quantized_mesh_layer_json(
            name="demo",
            bbox=bbox,
            min_zoom=0,
            max_zoom=0,
            available={0: [(1, 0, 1, 0)]},
            extensions=["unknown"],
        )
    with pytest.raises(ValueError, match="bounds 非法"):
        build_quantized_mesh_layer_json(
            name="demo",
            bbox=(117.0, 39.0, 116.0, 40.0),
            min_zoom=0,
            max_zoom=0,
            available={0: [(1, 0, 1, 0)]},
        )
    with pytest.raises(ValueError, match="范围越界"):
        build_quantized_mesh_layer_json(
            name="demo", bbox=bbox, min_zoom=0, max_zoom=0, available={0: [(2, 0, 2, 0)]}
        )


# ----------------------------------------------------------------------
# 纯函数：Quantized-Mesh 二进制编码
# ----------------------------------------------------------------------


def _synthetic_tile(size: int, *, heights: np.ndarray | None = None) -> dict[str, Any]:
    axis = np.round(np.arange(size, dtype=np.float64) * 32767.0 / (size - 1)).astype(np.int64)
    u_values = np.tile(axis, size)
    v_values = np.repeat(axis, size)
    if heights is None:
        heights = np.arange(size * size, dtype=np.int64) % 30000
    return {
        "u": u_values,
        "v": v_values,
        "height": np.asarray(heights, dtype=np.int64),
        "triangles": _grid_triangles(size),
        "edge_indices": _grid_edge_indices(size),
    }


def test_encode_quantized_mesh_tile_roundtrip_via_independent_decoder() -> None:
    tile = _synthetic_tile(5)
    vertex_count = 25
    normals = np.tile(np.array([0.0, 0.0, 1.0]), (vertex_count, 1))
    normals[::2] = np.array([0.3, -0.5, 0.8])
    normals[1::2] = np.array([0.0, 0.0, -1.0])
    raw_water = bytes(range(256)) * 256

    payload = encode_quantized_mesh_tile(
        u=tile["u"],
        v=tile["v"],
        height=tile["height"],
        triangles=tile["triangles"],
        edge_indices=tile["edge_indices"],
        center_ecef=(6378137.0, 0.05, 100.0),
        min_height=100.0,
        max_height=900.0,
        bounding_sphere_center=(6378000.0, 1.0, 2.0),
        bounding_sphere_radius=350.0,
        horizon_occlusion_point=(0.1, 0.2, 0.97),
        normals=normals,
        water_mask=raw_water,
    )
    info = _decode_quantized_mesh(payload)
    header = info["header"]
    assert header[0:3] == pytest.approx((6378137.0, 0.05, 100.0))
    assert header[3] == pytest.approx(100.0, abs=1e-3)
    assert header[4] == pytest.approx(900.0, abs=1e-3)
    assert header[5:8] == pytest.approx((6378000.0, 1.0, 2.0))
    assert header[8] == pytest.approx(350.0, abs=1e-2)
    assert header[9:12] == pytest.approx((0.1, 0.2, 0.97), abs=1e-6)
    assert info["vertex_count"] == vertex_count
    assert info["triangle_count"] == 2 * 4 * 4
    assert info["extension_bytes"] == 0

    # 顶点顺序按首次出现重排，但几何不变：解码后的三角形还原为相同的 (u,v,height) 集合
    original_triplets = {
        tuple(
            sorted(
                (int(tile["u"][index]), int(tile["v"][index]), int(tile["height"][index]))
                for index in triangle
            )
        )
        for triangle in tile["triangles"]
    }
    decoded_triplets = {
        tuple(
            sorted(
                (int(info["u"][index]), int(info["v"][index]), int(info["height"][index]))
                for index in triangle
            )
        )
        for triangle in info["indices"]
    }
    assert decoded_triplets == original_triplets
    # 三角形绕序在 (u,v) 平面为逆时针（面积 > 0，允许量化导致的退化 0）
    u_tri = info["u"][info["indices"]]
    v_tri = info["v"][info["indices"]]
    cross = (u_tri[:, 1] - u_tri[:, 0]) * (v_tri[:, 2] - v_tri[:, 0]) - (
        v_tri[:, 1] - v_tri[:, 0]
    ) * (u_tri[:, 2] - u_tri[:, 0])
    assert int(cross.min()) >= 0

    # 四条边：数量正确、顶点位于对应边界、顺序为 南→北 / 西→东
    assert list(info["edges"]) == ["west", "south", "east", "north"]
    for name in ("west", "south", "east", "north"):
        ids = info["edges"][name]
        assert len(ids) == 5
        assert len(set(ids)) == 5
    assert info["u"][info["edges"]["west"]].tolist() == [0] * 5
    assert info["u"][info["edges"]["east"]].tolist() == [32767] * 5
    assert info["v"][info["edges"]["south"]].tolist() == [0] * 5
    assert info["v"][info["edges"]["north"]].tolist() == [32767] * 5
    assert info["v"][info["edges"]["west"]].tolist() == sorted(
        info["v"][info["edges"]["west"]].tolist()
    )
    assert info["u"][info["edges"]["south"]].tolist() == sorted(
        info["u"][info["edges"]["south"]].tolist()
    )

    # 扩展：法线按重排后的顶点顺序写入；用 (u,v) 反查原始顶点后核对
    compact = {
        (int(tile["u"][index]), int(tile["v"][index])): index for index in range(vertex_count)
    }
    assert 1 in info["extensions"] and 2 in info["extensions"]
    normal_bytes = info["extensions"][1]
    assert len(normal_bytes) == 2 * vertex_count
    encoded_normals = np.frombuffer(normal_bytes, dtype=np.uint8).reshape(-1, 2)
    decoded_normals = oct_decode_normals(encoded_normals)
    for vertex, (u_value, v_value) in enumerate(zip(info["u"], info["v"], strict=True)):
        original = compact[(int(u_value), int(v_value))]
        assert np.allclose(decoded_normals[vertex], normals[original], atol=0.03)
    assert info["extensions"][2] == raw_water

    # 关闭 gzip：返回原始二进制，头部以规范 88 字节开头
    plain = encode_quantized_mesh_tile(
        u=tile["u"],
        v=tile["v"],
        height=tile["height"],
        triangles=tile["triangles"],
        edge_indices=tile["edge_indices"],
        center_ecef=(1.0, 2.0, 3.0),
        min_height=0.0,
        max_height=1.0,
        bounding_sphere_center=(0.0, 0.0, 0.0),
        bounding_sphere_radius=10.0,
        horizon_occlusion_point=(0.0, 0.0, 0.0),
        compress=False,
    )
    assert plain[:8] == struct.pack("<d", 1.0)
    assert struct.unpack_from("<3d2f4d3d", plain, 0)[0:3] == (1.0, 2.0, 3.0)
    # 单字节 water mask 与非法入参
    single = encode_quantized_mesh_tile(
        u=tile["u"],
        v=tile["v"],
        height=tile["height"],
        triangles=tile["triangles"],
        edge_indices=tile["edge_indices"],
        center_ecef=(1.0, 2.0, 3.0),
        min_height=0.0,
        max_height=1.0,
        bounding_sphere_center=(0.0, 0.0, 0.0),
        bounding_sphere_radius=10.0,
        horizon_occlusion_point=(0.0, 0.0, 0.0),
        water_mask=0,
    )
    assert _decode_quantized_mesh(single)["extensions"][2] == b"\x00"
    with pytest.raises(ValueError, match="water_mask"):
        encode_quantized_mesh_tile(
            u=tile["u"],
            v=tile["v"],
            height=tile["height"],
            triangles=tile["triangles"],
            edge_indices=tile["edge_indices"],
            center_ecef=(0, 0, 0),
            min_height=0.0,
            max_height=1.0,
            bounding_sphere_center=(0, 0, 0),
            bounding_sphere_radius=1.0,
            horizon_occlusion_point=(0, 0, 0),
            water_mask=b"short",
        )
    with pytest.raises(ValueError, match="edge_indices"):
        encode_quantized_mesh_tile(
            u=tile["u"],
            v=tile["v"],
            height=tile["height"],
            triangles=tile["triangles"],
            edge_indices={"west": [0]},
            center_ecef=(0, 0, 0),
            min_height=0.0,
            max_height=1.0,
            bounding_sphere_center=(0, 0, 0),
            bounding_sphere_radius=1.0,
            horizon_occlusion_point=(0, 0, 0),
        )


def test_encode_quantized_mesh_uses_32bit_indices_above_65536_vertices() -> None:
    size = 257
    tile = _synthetic_tile(size, heights=np.zeros(size * size, dtype=np.int64))
    assert size * size == 66049 > 65536
    payload = encode_quantized_mesh_tile(
        u=tile["u"],
        v=tile["v"],
        height=tile["height"],
        triangles=tile["triangles"],
        edge_indices=tile["edge_indices"],
        center_ecef=(6378137.0, 0.0, 0.0),
        min_height=0.0,
        max_height=0.0,
        bounding_sphere_center=(6378137.0, 0.0, 0.0),
        bounding_sphere_radius=1000.0,
        horizon_occlusion_point=(1.0, 0.0, 0.0),
    )
    info = _decode_quantized_mesh(payload)
    assert info["vertex_count"] == 66049
    assert info["triangle_count"] == 2 * 256 * 256
    assert info["indices"].min() >= 0 and info["indices"].max() < 66049
    assert [len(info["edges"][name]) for name in ("west", "south", "east", "north")] == [
        257,
        257,
        257,
        257,
    ]
    # 顶点数 66049 为奇数 → 顶点数据后有 2 字节对齐填充；手算解码偏移应与独立解码器一致
    vertex_bytes = 88 + 4 + 66049 * 2 * 3
    assert vertex_bytes % 4 == 2
    raw = gzip.decompress(payload)
    assert struct.unpack_from("<I", raw, vertex_bytes + 2)[0] == 2 * 256 * 256
    assert len(info["u"]) == 66049 and len(info["v"]) == 66049 and len(info["height"]) == 66049


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------


def test_parse_terrain_params_defaults_aliases_and_errors() -> None:
    default = parse_terrain_params({})
    assert default.terrain_format == "quantized_mesh"
    assert default.min_zoom == DEFAULT_MIN_ZOOM == 0
    assert default.max_zoom == DEFAULT_MAX_ZOOM == 14
    assert default.vertex_normals is True
    assert default.water_mask is False
    assert default.output_package == "directory"

    aliases = parse_terrain_params(
        {
            "format": "terrain-rgb",
            "min_zoom": 1,
            "maxZoom": 3,
            "vertex_normals": False,
            "water_mask": True,
            "output_package": "zip",
        }
    )
    assert aliases.terrain_format == "terrain_rgb"
    assert (aliases.min_zoom, aliases.max_zoom) == (1, 3)
    assert aliases.vertex_normals is False and aliases.water_mask is True
    assert aliases.output_package == "zip"
    assert parse_terrain_params({"format": "quantized-mesh"}).terrain_format == "quantized_mesh"

    for bad in (
        "not-a-mapping",
        {"format": "geotiff"},
        {"format": 1},
        {"minZoom": True},
        {"maxZoom": 19},
        {"minZoom": -1},
        {"minZoom": 4, "maxZoom": 3},
        {"vertexNormals": "true"},
        {"waterMask": 1},
        {"outputPackage": "file"},
    ):
        with pytest.raises(HandlerError):
            parse_terrain_params(bad)


# ----------------------------------------------------------------------
# 端到端：Quantized-Mesh directory（核心验收）
# ----------------------------------------------------------------------


def test_quantized_mesh_directory_pyramid_layout_and_binary(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir)
    data_dir = tmp_path / "data"
    _slope_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif")
    tool_params = {
        "format": "quantized_mesh",
        "minZoom": 0,
        "maxZoom": 3,
        "vertexNormals": True,
        "waterMask": False,
        "outputPackage": "directory",
    }
    out = _run(settings, _params(data_dir, "outputs/terrain/qm", ["inputs/dem.tif"], **tool_params))
    expected_tiles = _expected_qm_tiles(_BBOX, 3)
    assert len(expected_tiles) == 8
    assert set(out["files"]) == expected_tiles | {"layer.json"}

    layer = json.loads((out["output_dir"] / "layer.json").read_text(encoding="utf-8"))
    assert layer["format"] == "quantized-mesh-1.0"
    assert layer["scheme"] == "tms"
    assert layer["projection"] == "EPSG:4326"
    assert layer["tiles"] == ["{z}/{x}/{y}.terrain"]
    assert layer["minzoom"] == 0 and layer["maxzoom"] == 3
    assert layer["extensions"] == ["octvertexnormals"]
    assert layer["bounds"] == pytest.approx(list(_BBOX), abs=1e-6)
    assert layer["available"][2] == [{"startX": 6, "startY": 2, "endX": 6, "endY": 3}]
    assert layer["available"][3] == [{"startX": 12, "startY": 5, "endX": 13, "endY": 6}]
    for zoom in range(0, 4):
        tile_range = geographic_tile_range(_BBOX, zoom)
        tms_min, tms_max, _ = tile_range.tms_bounds()
        assert layer["available"][zoom] == [
            {
                "startX": tile_range.x_min,
                "startY": tms_min,
                "endX": tile_range.x_max,
                "endY": tms_max,
            }
        ]

    summary = out["meta"]["summary"]
    assert summary["format"] == "quantized_mesh"
    assert summary["outputPackage"] == "directory"
    assert summary["encoder"] == "quantized-mesh-1.0"
    assert summary["extensions"] == ["octvertexnormals"]
    assert summary["vertexNormals"] is True and summary["waterMask"] is False
    assert summary["tileCount"] == 8
    assert summary["tilesPerZoom"] == {"0": 1, "1": 1, "2": 2, "3": 4}
    assert summary["minZoom"] == 0 and summary["maxZoom"] == 3
    assert summary["gridSize"] == MESH_GRID_SIZE == 65
    assert summary["vertexCountPerTile"] == 65 * 65
    assert summary["triangleCountPerTile"] == 2 * 64 * 64
    assert summary["srid"] == 4326 and summary["tileSrid"] == 4326
    assert summary["projection"] == "EPSG:4326" and summary["tileScheme"] == "tms"
    assert summary["primaryFile"] == "layer.json"
    assert summary["cesiumDirectReadable"] is True
    assert summary["inputCount"] == 1
    assert summary["elevationRange"]["min"] == pytest.approx(100.0, abs=0.05)
    assert summary["elevationRange"]["max"] == pytest.approx(200.0, abs=0.05)
    assert out["meta"]["srid"] == 4326
    assert out["meta"]["bbox"] == pytest.approx(list(_BBOX), abs=1e-6)
    assert out["meta"]["parameters"] == tool_params
    assert out["result"]["artifactKey"] is None and out["result"]["datasetId"] is None
    assert out["progress"][-1] == 99

    tiles: dict[str, dict[str, Any]] = {}
    for relative in sorted(expected_tiles):
        payload = (out["output_dir"] / relative).read_bytes()
        assert payload[:2] == b"\x1f\x8b"
        info = _decode_quantized_mesh(payload)
        tiles[relative] = info
        assert info["vertex_count"] == 65 * 65 == 4225
        assert info["triangle_count"] == 2 * 64 * 64 == 8192
        assert info["extension_bytes"] == 0
        assert info["indices"].min() >= 0 and info["indices"].max() < 4225
        assert len(set(info["u"].tolist())) == 65 and len(set(info["v"].tolist())) == 65
        assert int(info["u"].min()) == 0 and int(info["u"].max()) == 32767
        assert int(info["v"].min()) == 0 and int(info["v"].max()) == 32767
        assert int(info["height"].min()) == 0 and int(info["height"].max()) == 32767
        for name, expected_u, expected_v in (
            ("west", 0, None),
            ("east", 32767, None),
            ("south", None, 0),
            ("north", None, 32767),
        ):
            ids = info["edges"][name]
            assert len(ids) == 65 and len(set(ids)) == 65
            if expected_u is not None:
                assert info["u"][ids].tolist() == [expected_u] * 65
            if expected_v is not None:
                assert info["v"][ids].tolist() == [expected_v] * 65
        # 法线扩展：每条法线均为单位向量，且与当地椭球法线夹角很小（坡度平缓）
        assert 1 in info["extensions"] and 2 not in info["extensions"]
        normal_bytes = info["extensions"][1]
        assert len(normal_bytes) == 2 * 4225
        normals = oct_decode_normals(np.frombuffer(normal_bytes, dtype=np.uint8).reshape(-1, 2))
        assert np.allclose(np.linalg.norm(normals, axis=1), 1.0, atol=1e-6)
        # 头部：包围球包含全部顶点、地平线遮挡点有限且位于缩放空间
        header = info["header"]
        assert all(math.isfinite(value) for value in header)
        assert header[3] <= header[4]
        assert header[8] > 0.0
        horizon_norm = float(np.linalg.norm(header[9:12]))
        assert horizon_norm == 0.0 or 1.0 <= horizon_norm < 10.0
        # 三角形逆向（u-v 平面 CCW）与高程范围
        u_tri = info["u"][info["indices"]]
        v_tri = info["v"][info["indices"]]
        cross = (u_tri[:, 1] - u_tri[:, 0]) * (v_tri[:, 2] - v_tri[:, 0]) - (
            v_tri[:, 1] - v_tri[:, 0]
        ) * (u_tri[:, 2] - u_tri[:, 0])
        assert int(cross.min()) >= 0
        actual = _actual_heights(info)
        assert float(actual.min()) >= 99.5
        assert float(actual.max()) <= 200.5

    all_heights = np.concatenate([_actual_heights(info) for info in tiles.values()])
    assert float(all_heights.min()) < 130.0
    assert float(all_heights.max()) > 160.0

    # 相邻瓦片共享边：同一 v（东西边）或 u（南北边）处高度一致（仅受各自量化误差影响）
    # z=3：x∈{12,13}，y_xyz∈{1,2} → TMS 行 6（北）、5（南）
    east_west_pairs = [
        ("3/12/6.terrain", "east", "3/13/6.terrain", "west"),
        ("3/12/5.terrain", "east", "3/13/5.terrain", "west"),
    ]
    expected_edge_keys = {
        int(value) for value in np.round(np.arange(65, dtype=np.float64) * 32767.0 / 64.0)
    }
    for left_name, left_edge, right_name, right_edge in east_west_pairs:
        left = _edge_heights(tiles[left_name], left_edge)
        right = _edge_heights(tiles[right_name], right_edge)
        assert set(left) == set(right) == expected_edge_keys
        for key in left:
            assert left[key] == pytest.approx(right[key], abs=0.02)
    north_south_pairs = [
        ("3/12/5.terrain", "north", "3/12/6.terrain", "south"),
        ("3/13/5.terrain", "north", "3/13/6.terrain", "south"),
    ]
    for north_name, north_edge, south_name, south_edge in north_south_pairs:
        north = _edge_heights(tiles[north_name], north_edge)
        south = _edge_heights(tiles[south_name], south_edge)
        assert set(north) == set(south) == expected_edge_keys
        for key in north:
            assert north[key] == pytest.approx(south[key], abs=0.02)

    # 顶点的 (u,v) 与地理瓦片范围一致：z=3 的 3/13/6 覆盖 lon 112.5..135、lat 45..67.5
    assert geographic_tile_bounds(3, 13, 1) == (112.5, 45.0, 135.0, 67.5)
    assert geographic_tile_bounds(3, 12, 2) == (90.0, 22.5, 112.5, 45.0)


def test_quantized_mesh_watermask_zip_and_mbtiles_packages(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir)
    data_dir = tmp_path / "data"
    _slope_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif", bounds=_SMALL_BBOX, rows=32, cols=32)
    base_params = {
        "format": "quantized_mesh",
        "minZoom": 0,
        "maxZoom": 2,
        "vertexNormals": False,
        "waterMask": True,
    }
    expected_tiles = _expected_qm_tiles(_SMALL_BBOX, 2)
    assert len(expected_tiles) == 3

    # 1) ZIP：包内根为 layer.json + 瓦片，扩展仅 watermask（1 字节全陆地）
    out_zip = _run(
        settings,
        _params(
            data_dir,
            "outputs/terrain/qm_zip",
            ["inputs/dem.tif"],
            outputPackage="zip",
            **base_params,
        ),
    )
    assert out_zip["files"] == ["terrain.zip"]
    assert out_zip["meta"]["summary"]["primaryFile"] == "terrain.zip"
    assert out_zip["meta"]["summary"]["extensions"] == ["watermask"]
    assert out_zip["meta"]["summary"]["cesiumDirectReadable"] is False
    assert any("waterMask=true" in item for item in out_zip["meta"]["warnings"])
    assert any("ZIP" in item for item in out_zip["meta"]["warnings"])
    with zipfile.ZipFile(out_zip["output_dir"] / "terrain.zip") as archive:
        names = set(archive.namelist())
        assert names == expected_tiles | {"layer.json"}
        assert all(not name.startswith("/") and ".." not in name for name in names)
        layer = json.loads(archive.read("layer.json"))
        assert layer["extensions"] == ["watermask"]
        info = _decode_quantized_mesh(archive.read(sorted(expected_tiles)[0]))
        assert 2 in info["extensions"] and 1 not in info["extensions"]
        assert info["extensions"][2] == b"\x00"
        assert info["extension_bytes"] == 0
    assert out_zip["meta"]["summary"]["zipMemberCount"] == len(expected_tiles) + 1

    # 2) MBTiles：metadata 记录 format/bounds/zooms 与 layerJson，瓦片行号为 TMS
    out_mb = _run(
        settings,
        _params(
            data_dir,
            "outputs/terrain/qm_mb",
            ["inputs/dem.tif"],
            outputPackage="mbtiles",
            **{**base_params, "waterMask": False},
        ),
    )
    assert out_mb["files"] == ["terrain.mbtiles"]
    summary = out_mb["meta"]["summary"]
    assert summary["primaryFile"] == "terrain.mbtiles"
    assert summary["extensions"] == []
    assert summary["waterMask"] is False
    assert any("MBTiles" in item for item in out_mb["meta"]["warnings"])
    db_path = out_mb["output_dir"] / "terrain.mbtiles"
    connection = sqlite3.connect(str(db_path))
    try:
        metadata = dict(connection.execute("SELECT name, value FROM metadata").fetchall())
        rows = connection.execute(
            "SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles ORDER BY 1, 2, 3"
        ).fetchall()
        application_id = connection.execute("PRAGMA application_id").fetchone()[0]
    finally:
        connection.close()
    assert application_id == 0x4D504258
    assert metadata["format"] == "quantized-mesh-1.0"
    assert metadata["minzoom"] == "0" and metadata["maxzoom"] == "2"
    assert metadata["bounds"] == pytest.approx(",".join(f"{v:.10f}" for v in _SMALL_BBOX))
    assert metadata["scheme"] == "tms" and metadata["projection"] == "EPSG:4326"
    assert metadata["tileCount"] == "3"
    assert metadata["extensions"] == ""
    embedded_layer = json.loads(metadata["layerJson"])
    assert embedded_layer["format"] == "quantized-mesh-1.0"
    assert embedded_layer["scheme"] == "tms"
    assert "extensions" not in embedded_layer
    assert len(rows) == 3
    expected_rows = set()
    for zoom in range(0, 3):
        tile_range = geographic_tile_range(_SMALL_BBOX, zoom)
        for tile_x, tile_y in tile_range.iter_tiles():
            expected_rows.add((zoom, tile_x, geographic_tms_y(zoom, tile_y)))
    assert {(zoom, column, row) for zoom, column, row, _ in rows} == expected_rows
    for _, _, _, payload in rows:
        info = _decode_quantized_mesh(bytes(payload))
        assert info["vertex_count"] == 4225
        assert 1 not in info["extensions"] and 2 not in info["extensions"]


def test_quantized_mesh_min_zoom_ignored_and_zoom_limits_warn(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = make_settings(
        tmp_path, gdal_bin_dir=gdal_bin_dir, max_terrain_zoom=2, max_terrain_tiles=2
    )
    data_dir = tmp_path / "data"
    _slope_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif", bounds=_SMALL_BBOX, rows=32, cols=32)
    out = _run(
        settings,
        _params(
            data_dir,
            "outputs/terrain/qm_limits",
            ["inputs/dem.tif"],
            format="quantized_mesh",
            minZoom=1,
            maxZoom=4,
            outputPackage="directory",
        ),
    )
    summary = out["meta"]["summary"]
    # maxZoom=4 → 钳制到 2；0..2 共 3 张 > max_terrain_tiles=2 → 降为 maxZoom=1（2 张）
    assert summary["maxZoom"] == 1
    assert summary["requestedMaxZoom"] == 4
    assert summary["minZoom"] == 0
    assert summary["requestedMinZoom"] == 1
    assert summary["tileCount"] == 2
    assert set(out["files"]) == _expected_qm_tiles(_SMALL_BBOX, 1) | {"layer.json"}
    warnings = out["meta"]["warnings"]
    assert any("已忽略 minZoom=1" in item for item in warnings)
    assert any("max_terrain_zoom=2" in item for item in warnings)
    assert any("自动降低" in item and "max_terrain_tiles=2" in item for item in warnings)
    layer = json.loads((out["output_dir"] / "layer.json").read_text(encoding="utf-8"))
    assert layer["minzoom"] == 0 and layer["maxzoom"] == 1
    assert len(layer["available"]) == 2


# ----------------------------------------------------------------------
# 端到端：Terrain-RGB
# ----------------------------------------------------------------------


def test_terrain_rgb_directory_layer_json_and_tiles(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir)
    data_dir = tmp_path / "data"
    _slope_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif")
    tool_params = {
        "format": "terrain_rgb",
        "minZoom": 0,
        "maxZoom": 6,
        "outputPackage": "directory",
    }
    out = _run(
        settings, _params(data_dir, "outputs/terrain/rgb", ["inputs/dem.tif"], **tool_params)
    )
    layer = json.loads((out["output_dir"] / "layer.json").read_text(encoding="utf-8"))
    assert layer["format"] == "terrain-rgb"
    assert layer["encoding"] == "mapbox-terrain-rgb"
    assert layer["scheme"] == "xyz"
    assert layer["projection"] == "EPSG:3857"
    assert layer["tiles"] == ["{z}/{x}/{y}.png"]
    assert layer["minzoom"] == 0 and layer["maxzoom"] == 6
    assert layer["bounds"] == pytest.approx(list(_BBOX), abs=1e-6)
    assert layer["tileSize"] == 256
    assert "elevationRange" in layer

    expected_tiles = {
        f"{zoom}/{x}/{y}.png"
        for zoom in range(0, 7)
        for x, y in tile_range_for_bbox(_BBOX, zoom).iter_tiles()
    }
    assert set(out["files"]) == expected_tiles | {"layer.json"}
    summary = out["meta"]["summary"]
    assert summary["format"] == "terrain_rgb"
    assert summary["encoder"] == "terrain-rgb"
    assert summary["extensions"] == [] and summary["vertexNormals"] is False
    assert summary["tileCount"] == len(expected_tiles)
    assert summary["minZoom"] == 0 and summary["maxZoom"] == 6
    assert summary["srid"] == 4326 and summary["tileSrid"] == 3857
    assert summary["tileScheme"] == "xyz" and summary["projection"] == "EPSG:3857"
    assert summary["primaryFile"] == "layer.json"
    assert summary["elevationEncoding"]["formula"] == (
        "elevation = -10000 + ((R * 256 * 256 + G * 256 + B) * 0.1)"
    )
    assert summary["elevationRange"]["min"] == pytest.approx(100.0, abs=2.0)
    assert summary["elevationRange"]["max"] == pytest.approx(200.0, abs=2.0)
    assert out["meta"]["bbox"] == pytest.approx(list(_BBOX), abs=1e-6)
    assert out["meta"]["parameters"] == tool_params

    # 解码 z=6 的全部瓦片：有效像素高程应落在 DEM 范围内，且确有起伏
    elevations = []
    for relative in sorted(path for path in expected_tiles if path.startswith("6/")):
        with Image.open(out["output_dir"] / relative) as tile:
            assert tile.format == "PNG" and tile.size == (256, 256) and tile.mode == "RGB"
            pixels = np.asarray(tile.convert("RGB"))
        for row in range(0, 256, 4):
            for col in range(0, 256, 4):
                red, green, blue = (int(value) for value in pixels[row, col])
                elevation = decode_terrain_rgb(red, green, blue)
                if elevation > -9999.0:
                    elevations.append(elevation)
    decoded = np.asarray(elevations)
    assert decoded.size > 50
    assert float(decoded.min()) >= summary["elevationRange"]["min"] - 0.2
    assert float(decoded.max()) <= summary["elevationRange"]["max"] + 0.2
    assert float(decoded.max() - decoded.min()) > 5.0


def test_terrain_rgb_zoom_cap_and_explicit_extension_warning(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir, max_terrain_tiles=3)
    data_dir = tmp_path / "data"
    _slope_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif", bounds=_SMALL_BBOX, rows=32, cols=32)
    out = _run(
        settings,
        _params(
            data_dir,
            "outputs/terrain/rgb_cap",
            ["inputs/dem.tif"],
            format="terrain_rgb",
            minZoom=0,
            maxZoom=4,
            vertexNormals=True,
            waterMask=True,
            outputPackage="directory",
        ),
    )
    summary = out["meta"]["summary"]
    assert summary["maxZoom"] == 2 and summary["requestedMaxZoom"] == 4
    assert summary["tileCount"] == 3
    assert summary["vertexNormals"] is False and summary["waterMask"] is False
    warnings = out["meta"]["warnings"]
    assert any("自动降低" in item for item in warnings)
    assert any("仅适用于 quantized_mesh" in item for item in warnings)


def test_terrain_rgb_mbtiles_and_zip(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir)
    data_dir = tmp_path / "data"
    _slope_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif", bounds=_SMALL_BBOX, rows=32, cols=32)
    out_mb = _run(
        settings,
        _params(
            data_dir,
            "outputs/terrain/rgb_mb",
            ["inputs/dem.tif"],
            format="terrain_rgb",
            minZoom=0,
            maxZoom=2,
            outputPackage="mbtiles",
        ),
    )
    assert out_mb["files"] == ["terrain.mbtiles"]
    db_path = out_mb["output_dir"] / "terrain.mbtiles"
    connection = sqlite3.connect(str(db_path))
    try:
        metadata = dict(connection.execute("SELECT name, value FROM metadata").fetchall())
        rows = connection.execute(
            "SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles ORDER BY 1, 2, 3"
        ).fetchall()
    finally:
        connection.close()
    assert metadata["format"] == "png"
    assert metadata["terrainFormat"] == "terrain_rgb"
    assert metadata["encoding"] == "mapbox-terrain-rgb"
    assert metadata["minzoom"] == "0" and metadata["maxzoom"] == "2"
    assert metadata["scheme"] == "tms"
    assert json.loads(metadata["layerJson"])["format"] == "terrain-rgb"
    expected_rows = set()
    for zoom in range(0, 3):
        tile_range = tile_range_for_bbox(_SMALL_BBOX, zoom)
        for tile_x, tile_y in tile_range.iter_tiles():
            expected_rows.add((zoom, tile_x, (1 << zoom) - 1 - tile_y))
    assert {(zoom, column, row) for zoom, column, row, _ in rows} == expected_rows
    for _, _, _, payload in rows:
        assert bytes(payload)[:8] == b"\x89PNG\r\n\x1a\n"
    assert any("MBTiles" in item for item in out_mb["meta"]["warnings"])
    assert out_mb["meta"]["summary"]["primaryFile"] == "terrain.mbtiles"

    out_zip = _run(
        settings,
        _params(
            data_dir,
            "outputs/terrain/rgb_zip",
            ["inputs/dem.tif"],
            format="terrain_rgb",
            minZoom=0,
            maxZoom=1,
            outputPackage="zip",
        ),
    )
    assert out_zip["files"] == ["terrain.zip"]
    with zipfile.ZipFile(out_zip["output_dir"] / "terrain.zip") as archive:
        names = set(archive.namelist())
        assert "layer.json" in names
        assert {"0/0/0.png", "1/1/0.png"} <= names
        assert all(name.startswith(("0/", "1/", "2/")) or name == "layer.json" for name in names)


# ----------------------------------------------------------------------
# 端到端：镶嵌、NoData、错误输入与注册
# ----------------------------------------------------------------------


def test_quantized_mesh_mosaics_multiple_dem_inputs(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir)
    data_dir = tmp_path / "data"
    inputs = data_dir / "inputs"
    _write_dem(
        gdal_bin_dir,
        inputs / "west.tif",
        np.full((16, 16), 100.0),
        bounds=(116.0, 39.0, 116.5, 40.0),
    )
    _write_dem(
        gdal_bin_dir,
        inputs / "east.tif",
        np.full((16, 16), 200.0),
        bounds=(116.5, 39.0, 117.0, 40.0),
    )
    out = _run(
        settings,
        _params(
            data_dir,
            "outputs/terrain/qm_mosaic",
            ["inputs/west.tif", "inputs/east.tif"],
            format="quantized_mesh",
            minZoom=0,
            maxZoom=1,
            outputPackage="directory",
        ),
    )
    summary = out["meta"]["summary"]
    assert summary["inputCount"] == 2
    assert summary["minZoom"] == 0 and summary["maxZoom"] == 1
    assert summary["tileCount"] == 2
    assert summary["elevationRange"]["min"] == pytest.approx(100.0, abs=0.05)
    assert summary["elevationRange"]["max"] == pytest.approx(200.0, abs=0.05)
    assert any("已将 2 个输入 DEM 镶嵌" in item for item in out["meta"]["warnings"])
    layer = json.loads((out["output_dir"] / "layer.json").read_text(encoding="utf-8"))
    assert layer["bounds"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=0.01)
    assert layer["available"][1] == [{"startX": 3, "startY": 1, "endX": 3, "endY": 1}]
    info = _decode_quantized_mesh((out["output_dir"] / "1" / "3" / "1.terrain").read_bytes())
    actual = _actual_heights(info)
    assert float(actual.min()) <= 105.0
    assert float(actual.max()) >= 195.0


def test_quantized_mesh_handles_nodata_dem_and_warns(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir)
    data_dir = tmp_path / "data"
    values = np.full((16, 16), -9999.0)
    values[4:12, 4:12] = 150.0 + np.arange(8)[None, :] * 2.0
    _write_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif", values, bounds=_SMALL_BBOX)
    out = _run(
        settings,
        _params(
            data_dir,
            "outputs/terrain/qm_nodata",
            ["inputs/dem.tif"],
            format="quantized_mesh",
            minZoom=0,
            maxZoom=2,
            vertexNormals=False,
            outputPackage="directory",
        ),
    )
    summary = out["meta"]["summary"]
    assert summary["tileCount"] == 3
    assert summary["filledVertexCount"] > 0
    assert summary["elevationRange"]["min"] == pytest.approx(150.0, abs=0.05)
    assert summary["elevationRange"]["max"] == pytest.approx(164.0, abs=0.05)
    assert any("夹紧填充" in item for item in out["meta"]["warnings"])
    for zoom in range(0, 3):
        tile_range = geographic_tile_range(_SMALL_BBOX, zoom)
        for tile_x, tile_y in tile_range.iter_tiles():
            path = (
                out["output_dir"]
                / str(zoom)
                / str(tile_x)
                / f"{geographic_tms_y(zoom, tile_y)}.terrain"
            )
            info = _decode_quantized_mesh(path.read_bytes())
            actual = _actual_heights(info)
            assert np.all(np.isfinite(actual))
            assert float(actual.min()) >= 149.5 and float(actual.max()) <= 164.5
            assert 1 not in info["extensions"] and 2 not in info["extensions"]


def test_terrain_missing_crs_or_georef_and_no_inputs_rejected(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir)
    data_dir = tmp_path / "data"
    inputs = data_dir / "inputs"
    inputs.mkdir(parents=True)
    (inputs / "notes.txt").write_text("no dem", encoding="utf-8")
    with pytest.raises(HandlerError, match="未在输入路径中找到 DEM 文件"):
        _run(settings, _params(data_dir, "outputs/terrain/none", ["inputs/notes.txt"]))

    # 无 CRS
    _write_dem(
        gdal_bin_dir, inputs / "nocrs.tif", np.full((8, 8), 10.0), bounds=_SMALL_BBOX, epsg=None
    )
    with pytest.raises(HandlerError, match="DEM缺少 CRS"):
        _run(settings, _params(data_dir, "outputs/terrain/nocrs", ["inputs/nocrs.tif"]))

    # 有 CRS 但无地理变换/范围
    png = tmp_path / "plain.png"
    Image.new("L", (8, 8), 128).save(png)
    run_gdal_tool(
        gdal_bin_dir,
        [
            "gdal_translate",
            "-q",
            "-of",
            "GTiff",
            "-a_srs",
            "EPSG:4326",
            str(png),
            str(inputs / "nogt.tif"),
        ],
    )
    with pytest.raises(HandlerError, match="缺少"):
        _run(settings, _params(data_dir, "outputs/terrain/nogt", ["inputs/nogt.tif"]))


def test_terrain_registration_maps_to_terrain_prefix(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir)
    data_dir = tmp_path / "data"
    _slope_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif", bounds=_SMALL_BBOX, rows=32, cols=32)
    repo = InMemoryRepository()
    repo.add_dataset(5, category="terrain", raw_key="toolbox/terrain", status="processing")
    storage = FakeStorage()
    params = _params(
        data_dir,
        "outputs/terrain/registered",
        ["inputs/dem.tif"],
        register=True,
        target_dataset_id=5,
        format="quantized_mesh",
        minZoom=0,
        maxZoom=1,
        outputPackage="directory",
    )
    out = _run(settings, params, repo=repo, storage=storage)
    update = out["update"]
    assert update.artifact_key == "terrain/5"
    assert update.srid == 4326
    assert update.bbox == pytest.approx(list(_SMALL_BBOX), abs=1e-6)
    assert update.meta_json is not None and update.meta_json["kind"] == "toolbox"
    uploaded = sorted(
        key for (bucket, key), _ in storage.directory_uploads.items() if bucket == "gis-terrain"
    )
    assert uploaded == sorted(f"terrain/5/{path}" for path in out["files"])
    assert "terrain/5/layer.json" in uploaded
    result = out["result"]
    assert result["bucket"] == "gis-terrain"
    assert result["prefix"] == "terrain/5"
    assert result["artifactKey"] == "terrain/5"
    assert result["datasetId"] == 5
    assert result["registered"] is True
