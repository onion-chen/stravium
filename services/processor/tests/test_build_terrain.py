"""``build_terrain`` 测试：纯函数单测 + 真实 GDAL 管线集成测试。

真实 GDAL 测试使用 ``gdal_bin_dir`` / ``gdal_settings`` fixture 与真实
``BuildTerrainHandler``、``JobProcessor``、``InMemoryRepository``、``FakeStorage``；
DEM 通过 ESRI ASCII Grid 写成文本后经 ``gdal_translate`` 转为真实 Float32 GeoTIFF
（可精确控制恒定/分块高程），不访问任何真实数据库、RustFS 或队列服务。
"""

from __future__ import annotations

import json
import math
import re
import struct
import threading
import time
import zipfile
import zlib
from array import array
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository, create_geotiff, make_settings, run_gdal_tool

from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
)
from gis_processor.handlers.build_terrain import (
    DEFAULT_MAX_ZOOM,
    BuildTerrainHandler,
    build_warp_command,
    estimate_source_resolution,
    inspect_source,
    normalize_terrain_format,
    parse_terrain_params,
    parse_zoom_param,
)
from gis_processor.handlers.terrain_tiles import (
    DEFAULT_TILE_NODATA,
    TILE_SIZE,
    WEB_MERCATOR_HALF_WORLD,
    TileRange,
    build_layer_json,
    compute_elevation_stats,
    compute_valid_bounds,
    decode_terrain_rgb,
    elevation_to_rgb,
    encode_png_rgb,
    fitting_zoom_for_bbox,
    maxzoom_ground_resolution,
    plan_zoom_levels,
    quantize_elevation,
    read_envi_float32,
    render_tile_rgb,
    tile_grid_extent,
    tile_range_for_bbox,
)
from gis_processor.metrics import Metrics
from gis_processor.models import Dataset, Job, JobMessage
from gis_processor.storage.s3_client import StorageError
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

_CONSTANT_BBOX = (116.1, 39.8, 116.3, 39.9)
_CONSTANT_ELEVATION = 123.4
_CONSTANT_CELLSIZE = 0.1 / 12
_WORLD_BBOX = (-180.0, -85.0511287798066, 180.0, 85.0511287798066)


# ----------------------------------------------------------------------
# 测试辅助
# ----------------------------------------------------------------------


def _registry(handler: Any) -> HandlerRegistry:
    registry = HandlerRegistry()
    registry.register(handler)
    return registry


def _run_job(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    handler: Any,
    *,
    job_id: int = 1,
    dataset_id: int = 1,
) -> tuple[JobOutcome, Metrics]:
    job = repo.job_state(job_id)
    metrics = Metrics(registry=CollectorRegistry())
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=_registry(handler),
        metrics=metrics,
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )
    outcome = processor.handle_message(
        JobMessage(
            job_id=job_id,
            dataset_id=dataset_id,
            job_type=job.job_type,
            trace_id="trace-terrain",
        ),
        queue=job.queue,
    )
    return outcome, metrics


def _write_ascii_grid(
    path: Path,
    rows: list[list[float]],
    *,
    xllcorner: float,
    yllcorner: float,
    cellsize: float,
    nodata: float = -9999,
) -> Path:
    """写 ESRI ASCII Grid；``rows[0]`` 为最北一行，``xllcorner``/``yllcorner`` 为左下角。"""

    header = (
        f"ncols {len(rows[0])}\n"
        f"nrows {len(rows)}\n"
        f"xllcorner {xllcorner!r}\n"
        f"yllcorner {yllcorner!r}\n"
        f"cellsize {cellsize!r}\n"
        f"NODATA_value {nodata!r}\n"
    )
    body = "\n".join(" ".join(repr(float(value)) for value in row) for row in rows)
    path.write_text(header + body + "\n", encoding="utf-8")
    return path


def _dem_geotiff(
    bin_dir: Path,
    tmp_path: Path,
    name: str,
    rows: list[list[float]],
    *,
    xllcorner: float,
    yllcorner: float,
    cellsize: float,
) -> Path:
    """用真实 ``gdal_translate`` 把 ASCII Grid 转成带 EPSG:4326 的 Float32 GeoTIFF。"""

    asc = _write_ascii_grid(
        tmp_path / f"{name}.asc",
        rows,
        xllcorner=xllcorner,
        yllcorner=yllcorner,
        cellsize=cellsize,
    )
    tif = tmp_path / f"{name}.tif"
    run_gdal_tool(
        bin_dir,
        [
            "gdal_translate",
            "-of",
            "GTiff",
            "-ot",
            "Float32",
            "-a_srs",
            "EPSG:4326",
            str(asc),
            str(tif),
        ],
    )
    return tif


def _constant_dem(bin_dir: Path, tmp_path: Path, elevation: float = _CONSTANT_ELEVATION) -> Path:
    rows = [[elevation] * 24 for _ in range(12)]
    return _dem_geotiff(
        bin_dir,
        tmp_path,
        "constant",
        rows,
        xllcorner=116.1,
        yllcorner=39.8,
        cellsize=_CONSTANT_CELLSIZE,
    )


def _block_dem(bin_dir: Path, tmp_path: Path) -> Path:
    """2×2 分块 DEM：NW=100、NE=500、SW=1000、SE=1500（块中心远离块边界）。"""

    rows: list[list[float]] = []
    for row_index in range(4):
        if row_index < 2:
            rows.append([100.0] * 4 + [500.0] * 4)
        else:
            rows.append([1000.0] * 4 + [1500.0] * 4)
    return _dem_geotiff(
        bin_dir,
        tmp_path,
        "blocks",
        rows,
        xllcorner=116.1,
        yllcorner=39.8,
        cellsize=0.025,
    )


def _decode_png(data: bytes) -> tuple[int, int, bytes]:
    """独立的最小 PNG 解码器（只接受本实现输出的 8-bit RGB、filter=None）。"""

    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    position = 8
    idat = bytearray()
    width = height = 0
    saw_iend = False
    while position + 8 <= len(data):
        (length,) = struct.unpack(">I", data[position : position + 4])
        tag = data[position + 4 : position + 8]
        payload = data[position + 8 : position + 8 + length]
        (crc,) = struct.unpack(">I", data[position + 8 + length : position + 12 + length])
        assert zlib.crc32(tag + payload) & 0xFFFFFFFF == crc
        if tag == b"IHDR":
            (
                width,
                height,
                bit_depth,
                color_type,
                compression,
                filter_method,
                interlace,
            ) = struct.unpack(">IIBBBBB", payload)
            assert (bit_depth, color_type, compression, filter_method, interlace) == (8, 2, 0, 0, 0)
        elif tag == b"IDAT":
            idat.extend(payload)
        elif tag == b"IEND":
            saw_iend = True
            break
        position += 12 + length
    assert saw_iend
    raw = zlib.decompress(bytes(idat))
    stride = width * 3
    assert len(raw) == (stride + 1) * height
    rgb = bytearray()
    for row in range(height):
        base = row * (stride + 1)
        assert raw[base] == 0  # filter type None
        rgb.extend(raw[base + 1 : base + 1 + stride])
    return width, height, bytes(rgb)


def _decode_rgb_tile(data: bytes) -> bytes:
    width, height, rgb = _decode_png(data)
    assert (width, height) == (TILE_SIZE, TILE_SIZE)
    return rgb


def _rgb_pixel(rgb: bytes, x: int, y: int, *, width: int = TILE_SIZE) -> tuple[int, int, int]:
    index = (y * width + x) * 3
    return (rgb[index], rgb[index + 1], rgb[index + 2])


def _non_black_pixels(rgb: bytes) -> int:
    count = 0
    for index in range(0, len(rgb), 3):
        if rgb[index] or rgb[index + 1] or rgb[index + 2]:
            count += 1
    return count


def _uploaded_png_keys(storage: FakeStorage) -> list[str]:
    return sorted(key for key in storage.uploaded if key.endswith(".png"))


def _lonlat_to_grid_pixel(lon: float, lat: float, tile_range: TileRange) -> tuple[int, int]:
    """按 Web Mercator 与瓦片网格原点，把 WGS84 经纬度映射到 maxZoom 栅格像素索引。"""

    minx, _miny, maxx, maxy = tile_grid_extent(tile_range)
    resolution = (maxx - minx) / (tile_range.columns * TILE_SIZE)
    x = lon * WEB_MERCATOR_HALF_WORLD / 180.0
    y = 6378137.0 * math.log(math.tan(math.pi / 4.0 + math.radians(lat) / 2.0))
    grid_x = math.floor((x - minx) / resolution)
    grid_y = math.floor((maxy - y) / resolution)
    assert 0 <= grid_x < tile_range.columns * TILE_SIZE
    assert 0 <= grid_y < tile_range.rows * TILE_SIZE
    return grid_x, grid_y


def _context(
    tmp_path: Path,
    *,
    params: Any,
    dataset: Dataset,
    storage: FakeStorage | None = None,
    settings: Any | None = None,
) -> tuple[JobContext, FakeStorage]:
    """直接构造 ``JobContext`` 用于不触发真实 GDAL 的参数/类别校验测试。"""

    effective_settings = settings or make_settings(tmp_path)
    store = storage if storage is not None else FakeStorage()
    job = Job(
        id=1,
        dataset_id=dataset.id,
        job_type="build_terrain",
        queue="heavy",
        params_json=params,
    )
    ctx = JobContext(
        job=job,
        dataset=dataset,
        settings=effective_settings,
        repository=None,
        storage=store,
        runner=GdalRunner(settings=effective_settings),
        job_dir=tmp_path / "direct_job",
        cancel_event=threading.Event(),
        progress_callback=lambda _percent: None,
    )
    return ctx, store


class _FailingUploadStorage(FakeStorage):
    """``upload_directory`` 总是抛错的 FakeStorage 子类（测试上传失败重试/清理）。"""

    def __init__(self, raw_files: dict[str, Path], error: Exception) -> None:
        super().__init__(raw_files)
        self.upload_error_to_raise = error
        self.upload_attempts = 0

    def upload_directory(
        self,
        bucket: str,
        prefix: str,
        local_dir: Path | str,
        *,
        progress_callback: Any = None,
        cancel_check: Any = None,
        max_concurrency: int | None = None,
    ) -> Any:
        del progress_callback, cancel_check, max_concurrency
        self.upload_attempts += 1
        raise self.upload_error_to_raise


# ----------------------------------------------------------------------
# 纯函数单测：参数解析
# ----------------------------------------------------------------------


def test_normalize_terrain_format_aliases_and_quantized_mesh_rejected() -> None:
    for value in ("terrain_rgb", "terrain-rgb", "terrainrgb", " Terrain-RGB ", "TERRAINRGB"):
        assert normalize_terrain_format(value) == "terrain_rgb"
    assert normalize_terrain_format(None) == "terrain_rgb"
    for value in ("quantized_mesh", "quantized-mesh", "QuantizedMesh", " QUANTIZED_MESH "):
        with pytest.raises(HandlerError, match="Quantized-Mesh") as excinfo:
            normalize_terrain_format(value)
        assert "terrain_rgb" in str(excinfo.value)
    with pytest.raises(HandlerError, match="terrain_rgb"):
        normalize_terrain_format("mapbox")
    for bad in ("", "   ", 123, ["terrain_rgb"]):
        with pytest.raises(HandlerError, match="format"):
            normalize_terrain_format(bad)


def test_parse_zoom_param_and_parse_terrain_params() -> None:
    assert parse_zoom_param(None, name="maxZoom", default=10) == 10
    assert parse_zoom_param(0, name="minZoom", default=0) == 0
    assert parse_zoom_param(22, name="maxZoom", default=10) == 22
    for bad in (-1, 23, True, False, 2.5, "2", [2]):
        with pytest.raises(HandlerError, match="maxZoom"):
            parse_zoom_param(bad, name="maxZoom", default=10)

    defaults = parse_terrain_params(None)
    assert (defaults.terrain_format, defaults.min_zoom, defaults.max_zoom) == (
        "terrain_rgb",
        0,
        DEFAULT_MAX_ZOOM,
    )
    assert parse_terrain_params(["not", "a", "dict"]) == defaults
    assert parse_terrain_params("ignored") == defaults
    snake = parse_terrain_params(
        {"format": "terrain-rgb", "min_zoom": 2, "max_zoom": 4, "resolution": 30}
    )
    assert (snake.terrain_format, snake.min_zoom, snake.max_zoom) == ("terrain_rgb", 2, 4)
    camel = parse_terrain_params({"minZoom": 1, "maxZoom": 3, "min_zoom": 5, "max_zoom": 9})
    assert (camel.min_zoom, camel.max_zoom) == (1, 3)
    # 显式 None 视为未提供（使用默认值）
    explicit_none = parse_terrain_params({"minZoom": None, "maxZoom": None, "format": None})
    assert (explicit_none.min_zoom, explicit_none.max_zoom) == (0, DEFAULT_MAX_ZOOM)
    with pytest.raises(HandlerError, match="minZoom=3 不能大于 maxZoom=2"):
        parse_terrain_params({"minZoom": 3, "maxZoom": 2})
    with pytest.raises(HandlerError, match="Quantized-Mesh"):
        parse_terrain_params({"format": "quantized_mesh"})


def test_build_warp_command_contract() -> None:
    extent = (12914800.299063, 4813698.293287, 12953936.057545, 4891969.810251)
    command = build_warp_command(
        Path("in.tif"),
        Path("out.tif"),
        extent=extent,
        width=512,
        height=256,
        source_nodata=-9999.0,
    )
    assert command[0] == "gdalwarp"
    assert all(isinstance(item, str) for item in command)

    def value_of(flag: str) -> str:
        return command[command.index(flag) + 1]

    assert value_of("-t_srs") == "EPSG:3857"
    assert value_of("-r") == "bilinear"
    assert value_of("-of") == "GTiff"
    assert value_of("-ot") == "Float32"
    assert value_of("-b") == "1"
    assert value_of("-srcnodata") == "-9999.0"
    assert value_of("-dstnodata") == "-32768.0"
    assert value_of("-ts") == "512"
    assert command[command.index("-ts") + 2] == "256"
    te_index = command.index("-te")
    assert command[te_index + 1 : te_index + 5] == [f"{value:.6f}" for value in extent]
    assert command[-2:] == ["in.tif", "out.tif"]
    assert not any(item.lower().startswith("/vsi") for item in command)

    nan_command = build_warp_command(
        Path("in.tif"),
        Path("out.tif"),
        extent=extent,
        width=16,
        height=16,
        source_nodata=float("nan"),
    )
    assert nan_command[nan_command.index("-srcnodata") + 1] == "nan"

    no_nodata = build_warp_command(
        Path("in.tif"),
        Path("out.tif"),
        extent=extent,
        width=16,
        height=16,
        source_nodata=None,
    )
    assert "-srcnodata" not in no_nodata


# ----------------------------------------------------------------------
# 纯函数单测：源 DEM 探测
# ----------------------------------------------------------------------


def _gdalinfo_4326() -> dict[str, Any]:
    return {
        "size": [24, 12],
        "geoTransform": [116.1, _CONSTANT_CELLSIZE, 0.0, 39.9, 0.0, -_CONSTANT_CELLSIZE],
        "coordinateSystem": {"wkt": 'GEOGCRS["WGS 84",ID["EPSG",4326]]'},
        "stac": {"proj:epsg": 4326, "proj:projjson": {"type": "GeographicCRS"}},
        "wgs84Extent": {
            "type": "Polygon",
            "coordinates": [[[116.1, 39.9], [116.1, 39.8], [116.3, 39.8], [116.3, 39.9]]],
        },
        "bands": [{"band": 1, "type": "Float32", "noDataValue": -9999.0}],
    }


def test_inspect_source_geographic_dem_and_resolution_estimate() -> None:
    probe = inspect_source(_gdalinfo_4326())
    assert probe.srid == 4326
    assert probe.bbox == pytest.approx((116.1, 39.8, 116.3, 39.9), abs=1e-6)
    assert (probe.width, probe.height) == (24, 12)
    assert probe.band_count == 1
    assert probe.data_type == "Float32"
    assert probe.nodata == -9999.0
    assert probe.nodata_is_nan is False
    assert probe.is_geographic is True
    assert probe.warnings == ()

    res_x, res_y = estimate_source_resolution(probe)
    center_lat = 39.85
    assert res_x == pytest.approx(
        _CONSTANT_CELLSIZE * 111320.0 * math.cos(math.radians(center_lat))
    )
    assert res_y == pytest.approx(_CONSTANT_CELLSIZE * 111320.0)


def test_inspect_source_projected_dem_uses_meter_pixel_size() -> None:
    info = _gdalinfo_4326()
    info["geoTransform"] = [12914800.0, 30.0, 0.0, 4891969.0, 0.0, -30.0]
    info["coordinateSystem"] = {"wkt": 'PROJCRS["WGS 84 / Pseudo-Mercator",ID["EPSG",3857]]'}
    info["stac"] = {"proj:epsg": 3857, "proj:projjson": {"type": "ProjectedCRS"}}
    probe = inspect_source(info)
    assert probe.srid == 3857
    assert probe.is_geographic is False
    assert estimate_source_resolution(probe) == (30.0, 30.0)
    assert probe.warnings == ()


def test_inspect_source_rejects_missing_crs_bbox_or_geotransform() -> None:
    info = _gdalinfo_4326()
    del info["coordinateSystem"]
    with pytest.raises(HandlerError, match="CRS"):
        inspect_source(info)

    info = _gdalinfo_4326()
    del info["wgs84Extent"]
    with pytest.raises(HandlerError, match="WGS84"):
        inspect_source(info)

    info = _gdalinfo_4326()
    del info["geoTransform"]
    with pytest.raises(HandlerError, match="geoTransform"):
        inspect_source(info)

    info = _gdalinfo_4326()
    info["geoTransform"] = [116.1, 0.0, 0.0, 39.9, 0.0, 0.0]
    with pytest.raises(HandlerError, match="像元尺寸为 0"):
        inspect_source(info)

    info = _gdalinfo_4326()
    info["size"] = [0, 12]
    with pytest.raises(HandlerError, match="栅格尺寸"):
        inspect_source(info)

    info = _gdalinfo_4326()
    info["bands"] = []
    with pytest.raises(HandlerError, match="波段"):
        inspect_source(info)


def test_inspect_source_warns_for_multiband_and_handles_nan_nodata() -> None:
    info = _gdalinfo_4326()
    info["bands"] = [
        {"band": 1, "type": "Float32", "noDataValue": -9999.0},
        {"band": 2, "type": "Float32"},
        {"band": 3, "type": "Byte"},
    ]
    probe = inspect_source(info)
    assert probe.band_count == 3
    assert probe.data_type == "Float32"
    assert any("3 个波段" in message and "第 1 波段" in message for message in probe.warnings)

    info = _gdalinfo_4326()
    info["bands"] = [{"band": 1, "type": "Float32", "noDataValue": float("nan")}]
    nan_probe = inspect_source(info)
    assert nan_probe.nodata is not None and math.isnan(nan_probe.nodata)
    assert nan_probe.nodata_is_nan is True
    assert nan_probe.warnings == ()

    info = _gdalinfo_4326()
    info["bands"] = [{"band": 1, "type": "Float32", "noDataValue": "not-a-number"}]
    odd_probe = inspect_source(info)
    assert odd_probe.nodata is None
    assert any("NoData" in message for message in odd_probe.warnings)

    info = _gdalinfo_4326()
    info["stac"] = {"proj:projjson": {"type": "GeographicCRS"}}
    info["coordinateSystem"] = {"wkt": 'GEOGCRS["Custom geographic"]'}
    no_srid = inspect_source(info)
    assert no_srid.srid is None
    assert no_srid.is_geographic is True
    assert any("EPSG" in message for message in no_srid.warnings)


# ----------------------------------------------------------------------
# 纯函数单测：瓦片范围、缩放规划、编码与统计
# ----------------------------------------------------------------------


def test_tile_range_and_grid_extent() -> None:
    world = tile_range_for_bbox(_WORLD_BBOX, 2)
    assert (world.x_min, world.x_max, world.y_min, world.y_max) == (0, 3, 0, 3)
    assert (world.columns, world.rows, world.count) == (4, 4, 16)
    assert list(world.iter_tiles())[:3] == [(0, 0), (1, 0), (2, 0)]

    # 恰好落在一个瓦片边界上的 bbox 不应多算相邻瓦片
    corner = tile_range_for_bbox((-180.0, 0.0, 0.0, 85.0511287798066), 1)
    assert (corner.x_min, corner.x_max, corner.y_min, corner.y_max) == (0, 0, 0, 0)

    bbox = _CONSTANT_BBOX
    for zoom in range(0, 11):
        single = tile_range_for_bbox(bbox, zoom)
        assert single.count == 1, f"zoom={zoom}"
    at_z10 = tile_range_for_bbox(bbox, 10)
    assert (at_z10.x_min, at_z10.x_max, at_z10.y_min, at_z10.y_max) == (842, 842, 388, 388)
    at_z8 = tile_range_for_bbox(bbox, 8)
    assert (at_z8.x_min, at_z8.x_max, at_z8.y_min, at_z8.y_max) == (210, 210, 97, 97)

    wider = tile_range_for_bbox((116.0, 39.8, 116.2, 40.0), 10)
    assert (wider.x_min, wider.x_max, wider.y_min, wider.y_max) == (841, 842, 387, 388)
    assert wider.count == 4

    half = WEB_MERCATOR_HALF_WORLD
    assert tile_grid_extent(TileRange(1, 0, 0, 0, 0)) == pytest.approx((-half, 0.0, 0.0, half))
    assert tile_grid_extent(TileRange(1, 1, 1, 1, 1)) == pytest.approx((0.0, -half, half, 0.0))
    span = 2.0 * half / 1024
    assert tile_grid_extent(at_z10) == pytest.approx(
        (-half + 842 * span, half - 389 * span, -half + 843 * span, half - 388 * span)
    )

    for invalid in (
        (1.0, 2.0, 0.0, 1.0),
        (float("nan"), 39.0, 117.0, 40.0),
        (116.0, 39.0, 117.0),
    ):
        with pytest.raises(ValueError):
            tile_range_for_bbox(invalid, 1)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        tile_range_for_bbox(bbox, -1)


def test_fitting_zoom_for_bbox_ensures_minimum_footprint_pixels() -> None:
    # 0.2°×0.1° 的 DEM：z9 时短边约 36 像素（≥32），z8 时约 18 像素（<32）
    assert fitting_zoom_for_bbox(_CONSTANT_BBOX) == 9
    # 1°×1° 的 DEM：z6 时短边约 45 像素
    assert fitting_zoom_for_bbox((116.0, 39.0, 117.0, 40.0)) == 6
    # 全球范围在 z0 已远超 32 像素
    assert fitting_zoom_for_bbox(_WORLD_BBOX) == 0
    assert fitting_zoom_for_bbox(_CONSTANT_BBOX, min_pixels=1.0) == 4
    assert fitting_zoom_for_bbox(_CONSTANT_BBOX, max_zoom=5) == 5
    with pytest.raises(ValueError):
        fitting_zoom_for_bbox((117.0, 39.0, 116.0, 40.0))
    with pytest.raises(ValueError):
        fitting_zoom_for_bbox(_CONSTANT_BBOX, min_pixels=0)
    with pytest.raises(ValueError):
        fitting_zoom_for_bbox(_CONSTANT_BBOX, max_zoom=31)


def test_plan_zoom_levels_clamps_reduces_and_rejects() -> None:
    plan = plan_zoom_levels(_WORLD_BBOX, min_zoom=0, max_zoom=3, zoom_limit=12, max_tiles=1024)
    assert (plan.min_zoom, plan.max_zoom, plan.tile_count) == (0, 3, 85)
    assert plan.tiles_per_zoom == {0: 1, 1: 4, 2: 16, 3: 64}
    assert plan.warnings == ()

    # 总瓦片数超限：3→2（21>20）→1（5≤20）
    reduced = plan_zoom_levels(_WORLD_BBOX, min_zoom=0, max_zoom=3, zoom_limit=12, max_tiles=20)
    assert (reduced.min_zoom, reduced.max_zoom, reduced.tile_count) == (0, 1, 5)
    assert reduced.tiles_per_zoom == {0: 1, 1: 4}
    assert len(reduced.warnings) == 1
    assert "max_terrain_tiles=20" in reduced.warnings[0]
    assert "自动降低" in reduced.warnings[0]
    assert "maxZoom 由 3 自动降低为 1" in reduced.warnings[0]

    # max_terrain_zoom 钳制
    clamped = plan_zoom_levels(_WORLD_BBOX, min_zoom=0, max_zoom=4, zoom_limit=1, max_tiles=1024)
    assert (clamped.max_zoom, clamped.tile_count) == (1, 5)
    assert len(clamped.warnings) == 1
    assert "max_terrain_zoom=1" in clamped.warnings[0] and "钳制" in clamped.warnings[0]

    # 同时触发钳制与降级
    both = plan_zoom_levels(_WORLD_BBOX, min_zoom=0, max_zoom=4, zoom_limit=1, max_tiles=2)
    assert (both.max_zoom, both.tile_count) == (0, 1)
    assert both.tiles_per_zoom == {0: 1}
    assert len(both.warnings) == 2
    assert "max_terrain_zoom=1" in both.warnings[0]
    assert "max_terrain_tiles=2" in both.warnings[1]

    # 降到 minZoom 仍超出瓦片上限
    with pytest.raises(HandlerError, match="max_terrain_tiles=10"):
        plan_zoom_levels(_WORLD_BBOX, min_zoom=2, max_zoom=2, zoom_limit=2, max_tiles=10)
    # minZoom 本身超过系统最大层级
    with pytest.raises(HandlerError, match="max_terrain_zoom=1"):
        plan_zoom_levels(_WORLD_BBOX, min_zoom=2, max_zoom=5, zoom_limit=1, max_tiles=1024)
    # 入参校验
    with pytest.raises(ValueError):
        plan_zoom_levels(_WORLD_BBOX, min_zoom=3, max_zoom=2, zoom_limit=12, max_tiles=10)
    with pytest.raises(ValueError):
        plan_zoom_levels(_WORLD_BBOX, min_zoom=0, max_zoom=23, zoom_limit=12, max_tiles=10)
    with pytest.raises(ValueError):
        plan_zoom_levels(_WORLD_BBOX, min_zoom=0, max_zoom=1, zoom_limit=12, max_tiles=0)


def test_quantize_and_decode_terrain_rgb_roundtrip_and_clamping() -> None:
    for elevation in (0.0, 123.4, -12.3, 1000.25, 8848.86, -500.0, 42.05, 1600000.0):
        rgb = elevation_to_rgb(elevation)
        assert all(0 <= channel <= 255 for channel in rgb)
        encoded = quantize_elevation(elevation)
        assert encoded == rgb[0] * 65536 + rgb[1] * 256 + rgb[2]
        assert decode_terrain_rgb(*rgb) == pytest.approx(elevation, abs=0.051)

    assert elevation_to_rgb(-20000.0) == (0, 0, 0)
    assert elevation_to_rgb(-10000.0) == (0, 0, 0)
    assert decode_terrain_rgb(0, 0, 0) == -10000.0
    assert quantize_elevation(-10000.0) == 0
    assert elevation_to_rgb(2_000_000.0) == (255, 255, 255)
    assert quantize_elevation(2_000_000.0) == 16_777_215
    assert decode_terrain_rgb(255, 255, 255) == pytest.approx(1667721.5)

    for bad in (float("nan"), float("inf"), float("-inf"), True, "12"):
        with pytest.raises(ValueError):
            quantize_elevation(bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        decode_terrain_rgb(256, 0, 0)
    with pytest.raises(ValueError):
        decode_terrain_rgb(-1, 0, 0)
    with pytest.raises(ValueError):
        decode_terrain_rgb(True, 0, 0)  # type: ignore[arg-type]


def test_render_tile_maxzoom_quantizes_and_marks_nodata() -> None:
    values = [
        123.4,
        -500.0,
        -20000.0,
        2_000_000.0,
        DEFAULT_TILE_NODATA,
        float("nan"),
        float("inf"),
        float("-inf"),
        0.0,
        -10000.0,
        42.05,
        42.04,
        5000.0,
        12.34,
        99.99,
        -32768.5,
    ]
    grid = array("f", values)
    rgb = render_tile_rgb(
        grid,
        4,
        4,
        zoom=2,
        max_zoom=2,
        tile_x=0,
        tile_y=0,
        grid_x_min=0,
        grid_y_min=0,
        tile_size=4,
    )
    assert len(rgb) == 4 * 4 * 3
    expected: list[tuple[int, int, int]] = []
    for value in values:
        if value == DEFAULT_TILE_NODATA or not math.isfinite(value):
            expected.append((0, 0, 0))
        else:
            expected.append(elevation_to_rgb(value))
    decoded = [_rgb_pixel(rgb, index % 4, index // 4, width=4) for index in range(16)]
    assert decoded == expected
    # 低于 -10000m 的越界值被钳制为 0 → RGB(0,0,0)；无数据/NaN/Inf 同样为黑
    for index in (2, 4, 5, 6, 7, 9, 15):
        assert decoded[index] == (0, 0, 0)
    assert decoded[12] == elevation_to_rgb(5000.0)
    # 高于约 1667721.5m 的越界值被钳制为 24 位最大值 → RGB(255,255,255)
    assert decoded[3] == (255, 255, 255)
    assert quantize_elevation(2_000_000.0) == 16_777_215
    # 有效像元按 Terrain-RGB 公式精确编码
    assert decoded[0] == elevation_to_rgb(123.4) == (1, 139, 114)
    assert decode_terrain_rgb(*decoded[0]) == pytest.approx(123.4, abs=0.051)
    assert decoded[1] == elevation_to_rgb(-500.0)
    assert decode_terrain_rgb(*decoded[1]) == pytest.approx(-500.0, abs=0.051)
    assert decoded[8] == elevation_to_rgb(0.0)
    assert decoded[10] == elevation_to_rgb(42.05)
    assert decoded[11] == elevation_to_rgb(42.04)
    assert decode_terrain_rgb(*decoded[13]) == pytest.approx(12.34, abs=0.051)
    assert decode_terrain_rgb(*decoded[14]) == pytest.approx(99.99, abs=0.051)

    # 完全落在栅格范围外的瓦片 → 全黑
    blank = render_tile_rgb(
        grid,
        4,
        4,
        zoom=2,
        max_zoom=2,
        tile_x=1,
        tile_y=0,
        grid_x_min=0,
        grid_y_min=0,
        tile_size=4,
    )
    assert blank == bytes(4 * 4 * 3)
    with pytest.raises(ValueError):
        render_tile_rgb(
            grid, 4, 4, zoom=2, max_zoom=2, tile_x=4, tile_y=0, grid_x_min=0, grid_y_min=0
        )
    with pytest.raises(ValueError):
        render_tile_rgb(
            grid, 4, 4, zoom=2, max_zoom=1, tile_x=0, tile_y=0, grid_x_min=0, grid_y_min=0
        )
    with pytest.raises(ValueError):
        render_tile_rgb(
            array("f", [1.0, 2.0]),
            4,
            4,
            zoom=2,
            max_zoom=2,
            tile_x=0,
            tile_y=0,
            grid_x_min=0,
            grid_y_min=0,
        )
    with pytest.raises(ValueError):
        render_tile_rgb(
            grid, 4, 4, zoom=2, max_zoom=2, tile_x=0, tile_y=0, grid_x_min=-1, grid_y_min=0
        )


def test_render_tile_lower_zoom_nearest_sampling() -> None:
    grid = array("f", [100.0 + index * 10.0 for index in range(16)])  # 4x4，覆盖 z2 瓦片 (0,0)

    def pixel(rgb: bytes, x: int, y: int, *, width: int = 4) -> tuple[int, int, int]:
        return _rgb_pixel(rgb, x, y, width=width)

    rgb = render_tile_rgb(
        grid,
        4,
        4,
        zoom=1,
        max_zoom=2,
        tile_x=0,
        tile_y=0,
        grid_x_min=0,
        grid_y_min=0,
        tile_size=4,
    )
    assert pixel(rgb, 0, 0) == elevation_to_rgb(100.0)  # grid[0][0]
    assert pixel(rgb, 1, 0) == elevation_to_rgb(120.0)  # grid[0][2]
    assert pixel(rgb, 0, 1) == elevation_to_rgb(180.0)  # grid[2][0]
    assert pixel(rgb, 1, 1) == elevation_to_rgb(200.0)  # grid[2][2]
    assert pixel(rgb, 2, 0) == (0, 0, 0)
    assert pixel(rgb, 0, 2) == (0, 0, 0)

    # 栅格位于 z2 瓦片 (1,0)（全局像素 x∈[2,4)），z0 目标像素 (0,0) 只覆盖其左半部分：
    # 取样交集中心 grid[0][0]，而不是整块丢失。
    tiny = array("f", [7.0, 8.0, 9.0, 10.0])  # 2x2，覆盖 z2 瓦片 (1,0) 的前两列
    rgb = render_tile_rgb(
        tiny,
        2,
        2,
        zoom=0,
        max_zoom=2,
        tile_x=0,
        tile_y=0,
        grid_x_min=1,
        grid_y_min=0,
        tile_size=2,
    )
    assert pixel(rgb, 0, 0, width=2) == elevation_to_rgb(7.0)
    assert pixel(rgb, 1, 0, width=2) == (0, 0, 0)
    assert pixel(rgb, 0, 1, width=2) == (0, 0, 0)
    assert pixel(rgb, 1, 1, width=2) == (0, 0, 0)

    # 目标瓦片与栅格完全不相交 → 全黑
    blank = render_tile_rgb(
        tiny,
        2,
        2,
        zoom=1,
        max_zoom=2,
        tile_x=1,
        tile_y=0,
        grid_x_min=0,
        grid_y_min=0,
        tile_size=2,
    )
    assert blank == bytes(2 * 2 * 3)


def test_encode_png_rgb_roundtrip_and_validation() -> None:
    pattern = bytes(
        [
            255,
            0,
            0,
            0,
            255,
            0,
            0,
            0,
            255,
            10,
            20,
            30,
            40,
            50,
            60,
            70,
            80,
            90,
        ]
    )
    png = encode_png_rgb(pattern, 3, 2)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height, rgb = _decode_png(png)
    assert (width, height) == (3, 2)
    assert rgb == pattern
    assert _decode_png(encode_png_rgb(bytearray(pattern), 3, 2))[2] == pattern
    # 压缩等级 0 也应产出合法 PNG
    assert _decode_png(encode_png_rgb(pattern, 3, 2, compress_level=0))[2] == pattern
    with pytest.raises(ValueError):
        encode_png_rgb(b"\x00" * 5, 2, 1)
    with pytest.raises(ValueError):
        encode_png_rgb(pattern, 0, 2)
    with pytest.raises(ValueError):
        encode_png_rgb(pattern, 3, 2, compress_level=10)


def test_compute_elevation_stats_excludes_nodata_and_non_finite() -> None:
    data = array(
        "f",
        [
            10.5,
            DEFAULT_TILE_NODATA,
            float("nan"),
            20.5,
            float("inf"),
            -5.0,
            DEFAULT_TILE_NODATA,
            float("-inf"),
        ],
    )
    stats = compute_elevation_stats(data, nodata=DEFAULT_TILE_NODATA)
    assert stats.valid_count == 3
    assert stats.minimum == pytest.approx(-5.0)
    assert stats.maximum == pytest.approx(20.5)
    assert stats.mean == pytest.approx((10.5 + 20.5 - 5.0) / 3.0)

    no_nodata = compute_elevation_stats(array("f", [1.0, float("nan"), 3.0]), nodata=None)
    assert no_nodata.valid_count == 2
    assert no_nodata.mean == pytest.approx(2.0)

    empty = compute_elevation_stats(array("f", [DEFAULT_TILE_NODATA, float("nan")]))
    assert empty.valid_count == 0
    assert empty.minimum is None
    assert empty.maximum is None
    assert empty.mean is None
    assert compute_elevation_stats(array("f")).valid_count == 0

    # 有效像元包围盒（含边界）；全无效时返回 None
    grid = array("f", [DEFAULT_TILE_NODATA] * 16)
    grid[5] = 1.5  # (x=1, y=1)
    grid[10] = 2.5  # (x=2, y=2)
    grid[15] = 3.5  # (x=3, y=3)
    assert compute_valid_bounds(grid, 4, 4, nodata=DEFAULT_TILE_NODATA) == (1, 1, 3, 3)
    assert compute_valid_bounds(array("f", [DEFAULT_TILE_NODATA] * 4), 2, 2) is None
    assert compute_valid_bounds(array("f", [float("nan")] * 4), 2, 2) is None
    assert compute_valid_bounds(array("f", [0.0, float("inf"), -1.0, 2.0]), 2, 2) == (0, 0, 1, 1)
    with pytest.raises(ValueError):
        compute_valid_bounds(grid, 4, 5)


def test_render_tile_low_zoom_prefers_valid_bounds_over_grid_center() -> None:
    # 4×4 工作栅格中仅 (x=2, y=2) 有效；z0 目标像素 (0,0) 的覆盖范围是整个栅格。
    grid = array("f", [DEFAULT_TILE_NODATA] * 16)
    grid[10] = 321.5
    kwargs: dict[str, Any] = {
        "zoom": 0,
        "max_zoom": 2,
        "tile_x": 0,
        "tile_y": 0,
        "grid_x_min": 0,
        "grid_y_min": 0,
        "tile_size": 2,
    }
    # 未提供有效包围盒时：交集中心 (1,1) 及角点/边中点探测均为 NoData → 全黑
    without_bounds = render_tile_rgb(grid, 4, 4, **kwargs)
    assert without_bounds == bytes(2 * 2 * 3)
    # 提供有效包围盒 (2,2,2,2) 后，采样交集中心即该有效像元 → 目标像素 (0,0) 非黑
    with_bounds = render_tile_rgb(grid, 4, 4, valid_bounds=(2, 2, 2, 2), **kwargs)
    assert _rgb_pixel(with_bounds, 0, 0, width=2) == elevation_to_rgb(321.5)
    assert _rgb_pixel(with_bounds, 1, 0, width=2) == (0, 0, 0)
    with pytest.raises(ValueError):
        render_tile_rgb(grid, 4, 4, valid_bounds=(0, 0, 4, 0), **kwargs)
    with pytest.raises(ValueError):
        render_tile_rgb(grid, 4, 4, valid_bounds=(0, 0, 0), **kwargs)  # type: ignore[arg-type]


def test_render_tile_low_zoom_falls_back_to_probes_when_center_is_nodata() -> None:
    # 有效像元仅在角点 (0,0) 与边中点 (3,1)；交集中心 (1,1) 为 NoData 时探测角点。
    grid = array("f", [DEFAULT_TILE_NODATA] * 16)
    grid[0] = 77.7  # (0,0)
    grid[7] = 88.8  # (3,1)
    rgb = render_tile_rgb(
        grid,
        4,
        4,
        zoom=0,
        max_zoom=2,
        tile_x=0,
        tile_y=0,
        grid_x_min=0,
        grid_y_min=0,
        tile_size=2,
    )
    assert _rgb_pixel(rgb, 0, 0, width=2) == elevation_to_rgb(77.7)


def test_read_envi_float32_byte_orders_and_errors(tmp_path: Path) -> None:
    values = [1.5, -2.25, 3.0, 4.5]

    def write_pair(
        root: Path,
        *,
        byte_order: int = 0,
        header_offset: int = 0,
        data_type: int = 4,
        extra_lines: str = "",
    ) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        header = (
            "ENVI\n"
            "description = {\n"
            "  samples = 999\n"
            f"  {root}\n"
            "}\n"
            "samples = 2\n"
            "lines = 2\n"
            "bands = 1\n"
            f"header offset = {header_offset}\n"
            "file type = ENVI Standard\n"
            f"data type = {data_type}\n"
            "interleave = bsq\n"
            f"byte order = {byte_order}\n" + extra_lines
        )
        (root / "dem.hdr").write_text(header, encoding="utf-8")
        prefix = "<" if byte_order == 0 else ">"
        payload = b"\x00" * header_offset + struct.pack(f"{prefix}{len(values)}f", *values)
        raw = root / "dem.bin"
        raw.write_bytes(payload)
        return raw

    for byte_order in (0, 1):
        raw = write_pair(
            tmp_path / f"order{byte_order}",
            byte_order=byte_order,
            header_offset=4,
        )
        data = read_envi_float32(raw, expected_width=2, expected_height=2)
        assert isinstance(data, array)
        assert list(data) == pytest.approx(values)

    raw = write_pair(tmp_path / "bad_type", data_type=2)
    with pytest.raises(HandlerError, match="Float32"):
        read_envi_float32(raw)

    raw = write_pair(tmp_path / "dims")
    with pytest.raises(HandlerError, match="宽度"):
        read_envi_float32(raw, expected_width=3)
    with pytest.raises(HandlerError, match="高度"):
        read_envi_float32(raw, expected_height=3)

    raw = write_pair(tmp_path / "multi_band", extra_lines="bands = 2\n")
    with pytest.raises(HandlerError, match="单波段"):
        read_envi_float32(raw)

    raw = write_pair(tmp_path / "truncated")
    raw.write_bytes(raw.read_bytes()[:10])
    with pytest.raises(HandlerError, match="不完整"):
        read_envi_float32(raw)

    missing = tmp_path / "missing"
    missing.mkdir()
    with pytest.raises(HandlerError, match="头文件"):
        read_envi_float32(missing / "dem.bin")


def test_build_layer_json_fields_and_validation() -> None:
    kwargs: dict[str, Any] = {
        "dataset_id": 7,
        "name": "  demo dem  ",
        "bbox": (116.1, 39.8, 116.3, 39.9),
        "center_lng": 116.2,
        "center_lat": 39.85,
        "center_alt": 775.0,
        "min_zoom": 1,
        "max_zoom": 3,
        "min_elevation": 100.0,
        "max_elevation": 1500.0,
        "mean_elevation": 775.0,
    }
    layer = build_layer_json(**kwargs)
    assert layer["tilejson"] == "3.0.0"
    assert layer["name"] == "demo dem"
    assert layer["scheme"] == "xyz"
    assert layer["format"] == "terrain-rgb"
    assert layer["encoding"] == "mapbox-terrain-rgb"
    options = layer["encodingOptions"]
    assert options["base"] == -10000
    assert options["interval"] == 0.1
    assert options["unit"] == "meters"
    assert "elevation = -10000" in options["formula"]
    assert options["noDataRgb"] == [0, 0, 0]
    assert options["noDataElevation"] == -10000
    assert layer["projection"] == "EPSG:3857"
    assert layer["crs"] == "EPSG:3857"
    assert layer["tiles"] == ["{z}/{x}/{y}.png"]
    assert layer["minzoom"] == 1
    assert layer["maxzoom"] == 3
    assert layer["bounds"] == [116.1, 39.8, 116.3, 39.9]
    assert layer["center"] == [116.2, 39.85, 775.0]
    assert layer["tileSize"] == 256
    assert layer["noDataRgb"] == [0, 0, 0]
    assert layer["elevationRange"] == {
        "min": 100.0,
        "max": 1500.0,
        "mean": 775.0,
        "unit": "meters",
    }
    assert json.loads(json.dumps(layer, allow_nan=False)) == layer

    fallback = build_layer_json(**{**kwargs, "name": None})
    assert fallback["name"] == "terrain-7"
    with pytest.raises(ValueError):
        build_layer_json(**{**kwargs, "dataset_id": 0})
    with pytest.raises(ValueError):
        build_layer_json(**{**kwargs, "min_zoom": 4})
    with pytest.raises(ValueError):
        build_layer_json(**{**kwargs, "center_alt": float("nan")})


# ----------------------------------------------------------------------
# 处理器校验（不触发真实 GDAL / 下载）
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "dataset_kwargs",
    [
        {"category": "imagery", "data_type": "raster"},
        {"category": "vector", "data_type": "vector"},
        {"category": "model_3d", "data_type": "model_3d"},
        {"category": None, "data_type": "raster"},
        {"category": None, "data_type": None},
        {"category": "unexpected", "data_type": "raster"},
    ],
)
def test_handler_rejects_non_terrain_dataset_before_download(
    tmp_path: Path, dataset_kwargs: dict[str, Any]
) -> None:
    dataset = Dataset(id=1, raw_key="raw/dem.tif", **dataset_kwargs)
    ctx, storage = _context(tmp_path, params={"minZoom": 0, "maxZoom": 2}, dataset=dataset)
    with pytest.raises(HandlerError, match="仅支持 category=terrain"):
        BuildTerrainHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize(
    ("params", "match"),
    [
        ({"minZoom": 3, "maxZoom": 2}, "minZoom=3 不能大于 maxZoom=2"),
        ({"minZoom": -1}, "minZoom"),
        ({"minZoom": 23}, "minZoom"),
        ({"maxZoom": 23}, "maxZoom"),
        ({"maxZoom": 2.5}, "maxZoom"),
        ({"maxZoom": True}, "maxZoom"),
        ({"minZoom": "1"}, "minZoom"),
        ({"min_zoom": 4, "max_zoom": 2}, "minZoom=4"),
        ({"format": "quantized_mesh"}, "Quantized-Mesh"),
        ({"format": "quantized-mesh"}, "Quantized-Mesh"),
        ({"format": "QUANTIZEDMESH"}, "Quantized-Mesh"),
        ({"format": "foo"}, "terrain_rgb"),
        ({"format": ""}, "format"),
    ],
)
def test_handler_rejects_invalid_params_before_download(
    tmp_path: Path, params: dict[str, Any], match: str
) -> None:
    dataset = Dataset(id=1, data_type="raster", category="terrain", raw_key="raw/dem.tif")
    ctx, storage = _context(tmp_path, params=params, dataset=dataset)
    with pytest.raises(HandlerError, match=match):
        BuildTerrainHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize(
    "params", [None, ["not", "a", "dict"], "ignored", 42], ids=["none", "list", "str", "int"]
)
def test_handler_tolerates_none_or_non_dict_params(tmp_path: Path, params: Any) -> None:
    dataset = Dataset(id=1, data_type="raster", category="terrain", raw_key="raw/dem.tif")
    ctx, storage = _context(tmp_path, params=params, dataset=dataset)
    # 参数按全部默认值处理并继续到下载阶段；空 FakeStorage 在下载时失败。
    with pytest.raises(HandlerError, match="下载原始对象失败"):
        BuildTerrainHandler().run(ctx)
    assert storage.download_requests == ["raw/dem.tif"]


def test_handler_accepts_terrain_data_type_without_category(tmp_path: Path) -> None:
    dataset = Dataset(id=1, data_type="terrain", raw_key="raw/dem.tif")
    ctx, storage = _context(tmp_path, params=None, dataset=dataset)
    with pytest.raises(HandlerError, match="下载原始对象失败"):
        BuildTerrainHandler().run(ctx)
    assert storage.download_requests == ["raw/dem.tif"]


# ----------------------------------------------------------------------
# 真实 GDAL 管线集成测试
# ----------------------------------------------------------------------


def test_build_terrain_constant_dem_end_to_end(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    source = _constant_dem(gdal_bin_dir, tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, category="terrain", data_type="raster", raw_key="raw/dem.tif")
    repo.add_job(1, dataset_id=1, job_type="build_terrain", queue="heavy")
    storage = FakeStorage({"raw/dem.tif": source})
    started = time.monotonic()

    outcome, _metrics = _run_job(gdal_settings, repo, storage, BuildTerrainHandler())
    elapsed = time.monotonic() - started
    assert outcome == JobOutcome.SUCCEEDED
    assert elapsed < 30.0
    assert storage.download_requests == ["raw/dem.tif"]
    job = repo.job_state(1)
    assert job.status == "succeeded"
    assert job.progress == 100
    assert job.error_message is None
    assert not (gdal_settings.work_dir / "job_1").exists()

    # ---- 数据集回写 ----
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.artifact_key == "terrain/1"
    assert dataset.cog_key == "terrain/1"
    assert dataset.srid == 4326
    assert dataset.bbox == pytest.approx(_CONSTANT_BBOX, abs=1e-6)
    assert dataset.center_lng == pytest.approx(116.2, abs=1e-6)
    assert dataset.center_lat == pytest.approx(39.85, abs=1e-6)
    assert dataset.center_alt == pytest.approx(_CONSTANT_ELEVATION, abs=0.06)

    # ---- meta_json ----
    meta = dataset.meta_json
    assert meta["kind"] == "terrain"
    assert meta["terrainFormat"] == "terrain_rgb"
    assert meta["rasterZoom"] == 10
    assert (meta["rasterWidth"], meta["rasterHeight"]) == (256, 256)
    assert meta["minElevation"] == pytest.approx(_CONSTANT_ELEVATION, abs=0.06)
    assert meta["maxElevation"] == pytest.approx(_CONSTANT_ELEVATION, abs=0.06)
    assert meta["meanElevation"] == pytest.approx(_CONSTANT_ELEVATION, abs=0.06)
    assert meta["elevationUnit"] == "meters"
    assert isinstance(meta["resolution"], (int, float)) and meta["resolution"] > 0
    assert meta["resolutionUnit"] == "meters"
    expected_res_x = _CONSTANT_CELLSIZE * 111320.0 * math.cos(math.radians(39.85))
    expected_res_y = _CONSTANT_CELLSIZE * 111320.0
    assert meta["resolution"] == pytest.approx(round((expected_res_x + expected_res_y) / 2.0, 4))
    assert isinstance(meta["tileResolution"], (int, float)) and meta["tileResolution"] > 0
    assert meta["tileResolutionUnit"] == "meters"
    expected_tile_res = maxzoom_ground_resolution(10) * math.cos(math.radians(39.85))
    assert meta["tileResolution"] == pytest.approx(round(expected_tile_res, 4))
    assert meta["tileSize"] == TILE_SIZE == 256
    assert meta["sourceSrid"] == 4326
    assert meta["sourceWidth"] == 24
    assert meta["sourceHeight"] == 12
    assert meta["dataType"] == "Float32"
    assert meta["noData"] == -9999.0
    assert meta["bandCount"] == 1
    assert meta["selectedBand"] == 1
    assert meta["minZoom"] == 0
    assert meta["maxZoom"] == DEFAULT_MAX_ZOOM == 10
    assert meta["requestedMinZoom"] == 0
    assert meta["requestedMaxZoom"] == 10
    assert meta["tileScheme"] == "xyz"
    assert meta["tileUrlTemplate"] == "{z}/{x}/{y}.png"
    assert meta["layerJsonKey"] == "terrain/1/layer.json"
    assert meta["artifactPrefix"] == "terrain/1"
    assert meta["warnings"] == []
    encoding = meta["elevationEncoding"]
    assert encoding["encoding"] == "mapbox-terrain-rgb"
    assert encoding["base"] == -10000
    assert encoding["interval"] == 0.1
    assert encoding["noDataRgb"] == [0, 0, 0]

    # ---- 上传目录与对象 Key ----
    uploaded_keys = set(storage.uploaded)
    png_keys = _uploaded_png_keys(storage)
    tile_count = meta["tileCount"]
    assert tile_count == 11
    assert len(png_keys) == tile_count
    assert uploaded_keys == set(png_keys) | {"terrain/1/layer.json"}
    assert len(storage.directory_upload_calls) == 1
    call = storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-terrain"
    assert call["prefix"] == "terrain/1"
    assert call["keys"] == sorted(uploaded_keys)
    relative = [key.removeprefix("terrain/1/") for key in call["keys"]]
    assert "layer.json" in relative
    assert all(re.fullmatch(r"(layer\.json|\d+/\d+/\d+\.png)", item) for item in relative)
    # 上传目录只含 layer.json 与瓦片，不含中间栅格/辅助文件
    assert not any(item.endswith((".tif", ".bin", ".hdr", ".aux.xml")) for item in relative)
    assert not any("/" in item for item in relative if not item.endswith(".png"))
    assert storage.uploaded["terrain/1/layer.json"][:1] == b"{"

    # ---- 层级覆盖与瓦片路径 ----
    bbox = dataset.bbox
    assert bbox is not None
    for zoom in range(0, DEFAULT_MAX_ZOOM + 1):
        expected_range = tile_range_for_bbox(bbox, zoom)
        expected_keys = {
            f"terrain/1/{zoom}/{tile_x}/{tile_y}.png"
            for tile_x, tile_y in expected_range.iter_tiles()
        }
        zoom_keys = {key for key in png_keys if key.startswith(f"terrain/1/{zoom}/")}
        assert zoom_keys == expected_keys
    assert {int(key.split("/")[2]) for key in png_keys} == set(range(0, 11))
    z10_range = tile_range_for_bbox(bbox, 10)
    assert (z10_range.x_min, z10_range.x_max, z10_range.y_min, z10_range.y_max) == (
        842,
        842,
        388,
        388,
    )

    # ---- layer.json ----
    layer = json.loads(storage.uploaded["terrain/1/layer.json"].decode("utf-8"))
    assert layer["tilejson"] == "3.0.0"
    assert layer["name"] == repo.dataset_state(1).name == "dataset"
    assert layer["format"] == "terrain-rgb"
    assert layer["encoding"] == "mapbox-terrain-rgb"
    layer_options = layer["encodingOptions"]
    assert layer_options["base"] == -10000
    assert layer_options["interval"] == 0.1
    assert "elevation = -10000" in layer_options["formula"]
    assert layer_options["noDataRgb"] == [0, 0, 0]
    assert layer["scheme"] == "xyz"
    assert layer["tiles"] == ["{z}/{x}/{y}.png"]
    assert layer["projection"] == "EPSG:3857"
    assert layer["minzoom"] == meta["minZoom"] == 0
    assert layer["maxzoom"] == meta["maxZoom"] == 10
    assert layer["bounds"] == pytest.approx(bbox, abs=1e-9)
    assert layer["center"][0] == pytest.approx(dataset.center_lng, abs=1e-9)
    assert layer["center"][1] == pytest.approx(dataset.center_lat, abs=1e-9)
    assert layer["center"][2] == pytest.approx(dataset.center_alt, abs=1e-9)
    assert layer["tileSize"] == 256
    assert layer["elevationRange"]["min"] == pytest.approx(_CONSTANT_ELEVATION, abs=0.06)
    assert layer["elevationRange"]["max"] == pytest.approx(_CONSTANT_ELEVATION, abs=0.06)
    assert layer["elevationRange"]["mean"] == pytest.approx(_CONSTANT_ELEVATION, abs=0.06)

    # ---- PNG 结构 + Terrain-RGB 往返（所有有效像元应解码为常量高程）----
    total_valid = 0
    for zoom in range(0, DEFAULT_MAX_ZOOM + 1):
        zoom_valid = 0
        zoom_keys = sorted(key for key in png_keys if key.startswith(f"terrain/1/{zoom}/"))
        assert zoom_keys
        for key in zoom_keys:
            payload = storage.uploaded[key]
            assert payload[:8] == b"\x89PNG\r\n\x1a\n"
            width, height, rgb = _decode_png(payload)
            assert (width, height) == (256, 256)
            for index in range(0, len(rgb), 3):
                red, green, blue = rgb[index], rgb[index + 1], rgb[index + 2]
                if red == 0 and green == 0 and blue == 0:
                    # NoData / 越界 → RGB(0,0,0)，按约定解码为 -10000 m
                    assert decode_terrain_rgb(red, green, blue) == -10000.0
                    continue
                decoded = decode_terrain_rgb(red, green, blue)
                assert decoded == pytest.approx(_CONSTANT_ELEVATION, abs=0.051), (key, decoded)
                zoom_valid += 1
        assert zoom_valid > 0, f"zoom={zoom} 的瓦片全黑，低缩放级别最近邻采样未采到有效高程"
        total_valid += zoom_valid
    assert total_valid > 5000


def test_build_terrain_varying_dem_roundtrip_and_stats(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    source = _block_dem(gdal_bin_dir, tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, category="terrain", data_type="raster", raw_key="raw/blocks.tif")
    repo.add_job(1, dataset_id=1, job_type="build_terrain", queue="heavy")
    storage = FakeStorage({"raw/blocks.tif": source})

    outcome, _metrics = _run_job(gdal_settings, repo, storage, BuildTerrainHandler())
    assert outcome == JobOutcome.SUCCEEDED
    assert not (gdal_settings.work_dir / "job_1").exists()

    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.artifact_key == "terrain/1"
    assert dataset.bbox == pytest.approx(_CONSTANT_BBOX, abs=1e-6)
    meta = dataset.meta_json
    assert meta["kind"] == "terrain"
    assert meta["minElevation"] == pytest.approx(100.0, abs=0.11)
    assert meta["maxElevation"] == pytest.approx(1500.0, abs=0.11)
    # 均值由重采样栅格的有效像元统计得到：块面积近似相等，边界像元/墨卡托拉伸
    # 带来约 3m 的偏差，期望约为四块高程的算术平均 775m。
    assert meta["meanElevation"] == pytest.approx(775.0, abs=4.0)
    assert dataset.center_alt == pytest.approx(meta["meanElevation"], abs=1e-9)
    assert meta["tileCount"] == 11
    assert meta["maxZoom"] == 10
    assert meta["minZoom"] == 0
    assert meta["rasterZoom"] == 10
    assert meta["warnings"] == []
    assert meta["sourceWidth"] == 8 and meta["sourceHeight"] == 4
    assert meta["dataType"] == "Float32"
    assert meta["noData"] == -9999.0

    layer = json.loads(storage.uploaded["terrain/1/layer.json"])
    assert layer["elevationRange"]["min"] == pytest.approx(100.0, abs=0.11)
    assert layer["elevationRange"]["max"] == pytest.approx(1500.0, abs=0.11)
    assert layer["elevationRange"]["mean"] == pytest.approx(meta["meanElevation"], abs=1e-9)
    assert layer["center"][2] == pytest.approx(dataset.center_alt, abs=1e-9)

    bbox = dataset.bbox
    assert bbox is not None
    tile_bounds = tile_range_for_bbox(bbox, meta["maxZoom"])
    png_keys = _uploaded_png_keys(storage)
    assert len(png_keys) == meta["tileCount"] == 11

    # 解码 maxZoom 瓦片，在四个分块中心验证 Terrain-RGB 往返与地理对齐。
    block_samples = [
        ((116.15, 39.825), 1000.0),  # SW
        ((116.25, 39.825), 1500.0),  # SE
        ((116.15, 39.875), 100.0),  # NW
        ((116.25, 39.875), 500.0),  # NE
    ]
    tile_cache: dict[str, bytes] = {}
    for (lon, lat), expected in block_samples:
        grid_x, grid_y = _lonlat_to_grid_pixel(lon, lat, tile_bounds)
        tile_x = tile_bounds.x_min + grid_x // TILE_SIZE
        tile_y = tile_bounds.y_min + grid_y // TILE_SIZE
        key = f"terrain/1/{meta['maxZoom']}/{tile_x}/{tile_y}.png"
        if key not in tile_cache:
            tile_cache[key] = _decode_rgb_tile(storage.uploaded[key])
        red, green, blue = _rgb_pixel(tile_cache[key], grid_x % TILE_SIZE, grid_y % TILE_SIZE)
        assert (red, green, blue) != (0, 0, 0), (lon, lat, key)
        decoded = decode_terrain_rgb(red, green, blue)
        assert decoded == pytest.approx(expected, abs=0.11), (lon, lat, decoded)

    # 低缩放级别：最近邻采样值必须落在源高程范围内，且每个缩放级别都非全黑。
    for zoom in range(0, meta["maxZoom"]):
        valid = 0
        for key in sorted(key for key in png_keys if key.startswith(f"terrain/1/{zoom}/")):
            rgb = _decode_rgb_tile(storage.uploaded[key])
            for index in range(0, len(rgb), 3):
                red, green, blue = rgb[index], rgb[index + 1], rgb[index + 2]
                if red == 0 and green == 0 and blue == 0:
                    continue
                value = decode_terrain_rgb(red, green, blue)
                assert 100.0 - 0.11 <= value <= 1500.0 + 0.11, (key, value)
                valid += 1
        assert valid > 0, f"zoom={zoom} 的瓦片全黑"


def test_build_terrain_zoom_params_and_zip_dem(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    source = _constant_dem(gdal_bin_dir, tmp_path)
    archive = tmp_path / "dem.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(source, arcname="nested/dem.tif")

    repo = InMemoryRepository()
    repo.add_dataset(1, category="terrain", data_type="raster", raw_key="raw/dem.zip")
    repo.add_job(
        1,
        dataset_id=1,
        job_type="build_terrain",
        queue="heavy",
        params_json={"minZoom": 1, "maxZoom": 2},
    )
    storage = FakeStorage({"raw/dem.zip": archive})

    outcome, _metrics = _run_job(gdal_settings, repo, storage, BuildTerrainHandler())
    assert outcome == JobOutcome.SUCCEEDED
    assert storage.download_requests == ["raw/dem.zip"]
    assert not (gdal_settings.work_dir / "job_1").exists()

    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.artifact_key == "terrain/1"
    assert dataset.bbox == pytest.approx(_CONSTANT_BBOX, abs=1e-6)
    meta = dataset.meta_json
    assert (meta["minZoom"], meta["maxZoom"]) == (1, 2)
    assert meta["requestedMinZoom"] == 1 and meta["requestedMaxZoom"] == 2
    assert meta["tileCount"] == 2
    assert meta["tilesPerZoom"] == {"1": 1, "2": 1}
    assert meta["warnings"] == []

    expected_keys = [
        "terrain/1/1/1/0.png",
        "terrain/1/2/3/1.png",
        "terrain/1/layer.json",
    ]
    assert sorted(storage.uploaded) == expected_keys
    assert storage.directory_upload_calls[0]["keys"] == expected_keys
    assert {int(key.split("/")[2]) for key in _uploaded_png_keys(storage)} == {1, 2}

    layer = json.loads(storage.uploaded["terrain/1/layer.json"])
    assert (layer["minzoom"], layer["maxzoom"]) == (1, 2)
    assert layer["bounds"] == pytest.approx(_CONSTANT_BBOX, abs=1e-6)
    for key in ("terrain/1/1/1/0.png", "terrain/1/2/3/1.png"):
        rgb = _decode_rgb_tile(storage.uploaded[key])
        assert _non_black_pixels(rgb) > 0


def test_build_terrain_clamps_zoom_and_reduces_for_tile_limit(
    tmp_path: Path, gdal_bin_dir: Path
) -> None:
    settings = make_settings(
        tmp_path,
        gdal_bin_dir=gdal_bin_dir,
        max_terrain_zoom=5,
        max_terrain_tiles=3,
    )
    cellsize = 1.0 / 24
    rows = [[250.0] * 24 for _ in range(24)]
    source = _dem_geotiff(
        gdal_bin_dir,
        tmp_path,
        "wide",
        rows,
        xllcorner=116.0,
        yllcorner=39.0,
        cellsize=cellsize,
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, category="terrain", data_type="raster", raw_key="raw/wide.tif")
    repo.add_job(1, dataset_id=1, job_type="build_terrain", queue="heavy")
    storage = FakeStorage({"raw/wide.tif": source})

    outcome, _metrics = _run_job(settings, repo, storage, BuildTerrainHandler())
    assert outcome == JobOutcome.SUCCEEDED
    assert not (settings.work_dir / "job_1").exists()

    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.bbox == pytest.approx((116.0, 39.0, 117.0, 40.0), abs=1e-6)
    assert dataset.center_lng == pytest.approx(116.5, abs=1e-6)
    assert dataset.center_lat == pytest.approx(39.5, abs=1e-6)
    assert dataset.center_alt == pytest.approx(250.0, abs=0.06)
    meta = dataset.meta_json
    assert meta["requestedMinZoom"] == 0
    assert meta["requestedMaxZoom"] == 10
    assert (meta["minZoom"], meta["maxZoom"]) == (0, 2)
    assert meta["tileCount"] == 3
    assert meta["tilesPerZoom"] == {"0": 1, "1": 1, "2": 1}
    warnings = meta["warnings"]
    assert len(warnings) == 2
    assert "max_terrain_zoom=5" in warnings[0] and "钳制" in warnings[0]
    assert "max_terrain_tiles=3" in warnings[1] and "自动降低" in warnings[1]
    assert "maxZoom 由 5 自动降低为 2" in warnings[1]

    expected_keys = [
        "terrain/1/0/0/0.png",
        "terrain/1/1/1/0.png",
        "terrain/1/2/3/1.png",
        "terrain/1/layer.json",
    ]
    assert sorted(storage.uploaded) == expected_keys
    layer = json.loads(storage.uploaded["terrain/1/layer.json"])
    assert (layer["minzoom"], layer["maxzoom"]) == (0, 2)


def test_build_terrain_accepts_projected_dem(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    source_4326 = _constant_dem(gdal_bin_dir, tmp_path)
    source_3857 = tmp_path / "dem_3857.tif"
    run_gdal_tool(
        gdal_bin_dir,
        [
            "gdalwarp",
            "-overwrite",
            "-t_srs",
            "EPSG:3857",
            "-r",
            "bilinear",
            str(source_4326),
            str(source_3857),
        ],
    )
    info = json.loads(
        run_gdal_tool(gdal_bin_dir, ["gdalinfo", "-json", str(source_3857)]).lstrip("\ufeff")
    )
    geo_transform = info["geoTransform"]
    expected_resolution = round((abs(geo_transform[1]) + abs(geo_transform[5])) / 2.0, 4)

    repo = InMemoryRepository()
    repo.add_dataset(1, category="terrain", data_type="raster", raw_key="raw/dem_3857.tif")
    repo.add_job(
        1,
        dataset_id=1,
        job_type="build_terrain",
        queue="heavy",
        params_json={"minZoom": 2, "maxZoom": 2},
    )
    storage = FakeStorage({"raw/dem_3857.tif": source_3857})

    outcome, _metrics = _run_job(gdal_settings, repo, storage, BuildTerrainHandler())
    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.srid == 4326
    assert dataset.bbox == pytest.approx(_CONSTANT_BBOX, abs=5e-3)
    meta = dataset.meta_json
    assert meta["sourceSrid"] == 3857
    assert meta["resolution"] == pytest.approx(expected_resolution, rel=1e-6)
    assert meta["resolutionUnit"] == "meters"
    assert meta["warnings"] == []
    assert (meta["minZoom"], meta["maxZoom"], meta["tileCount"]) == (2, 2, 1)
    assert sorted(storage.uploaded) == ["terrain/1/2/3/1.png", "terrain/1/layer.json"]
    rgb = _decode_rgb_tile(storage.uploaded["terrain/1/2/3/1.png"])
    assert _non_black_pixels(rgb) > 0


def test_build_terrain_rejects_non_terrain_via_job_processor(
    tmp_path: Path, gdal_settings: Any
) -> None:
    repo = InMemoryRepository()
    repo.add_dataset(1, category="imagery", data_type="raster", raw_key="raw/dem.tif")
    repo.add_job(1, dataset_id=1, job_type="build_terrain", queue="heavy")
    storage = FakeStorage()

    outcome, _metrics = _run_job(gdal_settings, repo, storage, BuildTerrainHandler())

    assert outcome == JobOutcome.RETRY
    job = repo.job_state(1)
    assert job.status == "pending"
    assert job.retry_count == 1
    assert job.error_message is not None
    assert "仅支持 category=terrain" in job.error_message
    assert "imagery" in job.error_message
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []
    assert repo.dataset_state(1).status == "processing"
    assert not (gdal_settings.work_dir / "job_1").exists()


def test_build_terrain_quantized_mesh_retries_with_diagnostic_message(
    tmp_path: Path, gdal_settings: Any
) -> None:
    repo = InMemoryRepository()
    repo.add_dataset(1, category="terrain", data_type="raster", raw_key="raw/dem.tif")
    repo.add_job(
        1,
        dataset_id=1,
        job_type="build_terrain",
        queue="heavy",
        params_json={"format": "quantized-mesh"},
    )
    storage = FakeStorage()

    outcome, _metrics = _run_job(gdal_settings, repo, storage, BuildTerrainHandler())

    assert outcome == JobOutcome.RETRY
    job = repo.job_state(1)
    assert job.status == "pending"
    assert job.retry_count == 1
    assert job.error_message is not None
    assert "Quantized-Mesh" in job.error_message
    assert "terrain_rgb" in job.error_message
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []
    dataset = repo.dataset_state(1)
    assert dataset.status == "processing"
    assert dataset.artifact_key is None
    assert not (gdal_settings.work_dir / "job_1").exists()


def test_build_terrain_multiband_dem_uses_first_band_with_warning(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    # 真实双波段 Byte GeoTIFF（无 NoData，像元值均为 0）：应仅使用第 1 波段并记录 warning。
    source = create_geotiff(
        gdal_bin_dir,
        tmp_path / "multi.tif",
        width=32,
        height=16,
        bands=2,
        bounds=(116.1, 39.9, 116.3, 39.8),
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, category="terrain", data_type="raster", raw_key="raw/multi.tif")
    repo.add_job(
        1,
        dataset_id=1,
        job_type="build_terrain",
        queue="heavy",
        params_json={"minZoom": 2, "maxZoom": 2},
    )
    storage = FakeStorage({"raw/multi.tif": source})

    outcome, _metrics = _run_job(gdal_settings, repo, storage, BuildTerrainHandler())
    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    meta = dataset.meta_json
    assert meta["kind"] == "terrain"
    assert meta["bandCount"] == 2
    assert meta["selectedBand"] == 1
    assert meta["dataType"] == "Byte"
    assert meta["noData"] is None
    assert meta["sourceWidth"] == 32 and meta["sourceHeight"] == 16
    assert meta["minElevation"] == pytest.approx(0.0, abs=0.001)
    assert meta["maxElevation"] == pytest.approx(0.0, abs=0.001)
    assert meta["meanElevation"] == pytest.approx(0.0, abs=0.001)
    assert meta["rasterZoom"] >= meta["maxZoom"]
    assert len(meta["warnings"]) == 1
    assert "2 个波段" in meta["warnings"][0] and "第 1 波段" in meta["warnings"][0]
    assert sorted(storage.uploaded) == ["terrain/1/2/3/1.png", "terrain/1/layer.json"]
    layer = json.loads(storage.uploaded["terrain/1/layer.json"])
    assert layer["minzoom"] == 2 and layer["maxzoom"] == 2
    rgb = _decode_rgb_tile(storage.uploaded["terrain/1/2/3/1.png"])
    assert _non_black_pixels(rgb) > 0
    # 0m 编码为 RGB(1,134,160)，解码回 0m（非黑像元均应为 0 高程）
    for index in range(0, len(rgb), 3):
        red, green, blue = rgb[index], rgb[index + 1], rgb[index + 2]
        if red == 0 and green == 0 and blue == 0:
            continue
        assert decode_terrain_rgb(red, green, blue) == pytest.approx(0.0, abs=0.051)


def test_build_terrain_fails_when_min_zoom_alone_exceeds_tile_limit(
    tmp_path: Path, gdal_bin_dir: Path
) -> None:
    settings = make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir, max_terrain_tiles=3)
    cellsize = 1.0 / 24
    rows = [[300.0] * 24 for _ in range(24)]
    source = _dem_geotiff(
        gdal_bin_dir,
        tmp_path,
        "wide2",
        rows,
        xllcorner=116.0,
        yllcorner=39.0,
        cellsize=cellsize,
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, category="terrain", data_type="raster", raw_key="raw/wide2.tif")
    repo.add_job(
        1,
        dataset_id=1,
        job_type="build_terrain",
        queue="heavy",
        params_json={"minZoom": 8, "maxZoom": 8},
    )
    storage = FakeStorage({"raw/wide2.tif": source})

    outcome, _metrics = _run_job(settings, repo, storage, BuildTerrainHandler())

    # z8 覆盖 1°×1° DEM 需 4 张瓦片 > 上限 3，且已无法再降低 maxZoom（minZoom=maxZoom=8）
    assert outcome == JobOutcome.RETRY
    job = repo.job_state(1)
    assert job.status == "pending"
    assert job.retry_count == 1
    assert job.error_message is not None
    assert "max_terrain_tiles=3" in job.error_message
    assert "minZoom=8" in job.error_message
    assert storage.uploaded == {}
    assert storage.directory_upload_calls == []
    dataset = repo.dataset_state(1)
    assert dataset.status == "processing"
    assert dataset.artifact_key is None
    assert dataset.meta_json == {}
    assert not (settings.work_dir / "job_1").exists()


def test_build_terrain_rejects_dem_without_crs(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    source = tmp_path / "nocrs.tif"
    run_gdal_tool(
        gdal_bin_dir,
        [
            "gdal_create",
            "-of",
            "GTiff",
            "-outsize",
            "8",
            "8",
            "-bands",
            "1",
            "-ot",
            "Float32",
            str(source),
        ],
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, category="terrain", data_type="raster", raw_key="raw/nocrs.tif")
    repo.add_job(1, dataset_id=1, job_type="build_terrain", queue="heavy")
    storage = FakeStorage({"raw/nocrs.tif": source})

    outcome, _metrics = _run_job(gdal_settings, repo, storage, BuildTerrainHandler())
    assert outcome == JobOutcome.RETRY
    job = repo.job_state(1)
    assert job.status == "pending"
    assert job.retry_count == 1
    assert job.error_message is not None and "CRS" in job.error_message
    dataset = repo.dataset_state(1)
    assert dataset.status == "processing"
    assert dataset.artifact_key is None
    assert dataset.meta_json == {}
    assert storage.uploaded == {}
    assert storage.directory_upload_calls == []
    assert not (gdal_settings.work_dir / "job_1").exists()


def test_build_terrain_upload_failure_retries_and_cleans_up(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    source = _constant_dem(gdal_bin_dir, tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, category="terrain", data_type="raster", raw_key="raw/dem.tif")
    repo.add_job(
        1,
        dataset_id=1,
        job_type="build_terrain",
        queue="heavy",
        params_json={"minZoom": 0, "maxZoom": 1},
    )
    storage = _FailingUploadStorage({"raw/dem.tif": source}, StorageError("rustfs unavailable"))

    outcome, _metrics = _run_job(gdal_settings, repo, storage, BuildTerrainHandler())
    assert outcome == JobOutcome.RETRY
    assert storage.upload_attempts == 1
    assert storage.uploaded == {}
    assert storage.directory_upload_calls == []
    job = repo.job_state(1)
    assert job.status == "pending"
    assert job.retry_count == 1
    assert job.error_message is not None
    assert "上传地形瓦片" in job.error_message
    assert "gis-terrain" in job.error_message
    dataset = repo.dataset_state(1)
    assert dataset.status == "processing"
    assert dataset.artifact_key is None
    assert dataset.meta_json == {}
    assert not (gdal_settings.work_dir / "job_1").exists()
