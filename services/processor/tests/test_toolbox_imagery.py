"""``toolbox_imagery_process`` 测试：参数/裁剪面校验 + 真实 GDAL 端到端。

真实 GDAL 测试使用 ``gdal_bin_dir`` fixture，经 ``JobContext`` + ``GdalRunner`` 驱动
``ToolboxImageryProcessHandler``，数据全部位于 ``tmp_path``，不访问数据库、对象存储或网络。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from support import FakeStorage, InMemoryRepository, make_settings, run_gdal_tool

import gis_processor.handlers.toolbox_imagery_process as imagery_module
from gis_processor.handlers.base import GdalRunner, HandlerError, JobContext
from gis_processor.handlers.terrain_tiles import tile_range_for_bbox
from gis_processor.handlers.toolbox_imagery_process import (
    DEFAULT_MAX_ZOOM,
    DEFAULT_MIN_ZOOM,
    ToolboxImageryProcessHandler,
    parse_imagery_params,
    plan_imagery_zooms,
    validate_clip_geojson,
)
from gis_processor.models import Job

_BBOX = (116.0, 39.0, 117.0, 40.0)
_TILE_RE = r"^\d+/\d+/\d+\.(?:png|webp|jpg)$"


# ----------------------------------------------------------------------
# 测试辅助
# ----------------------------------------------------------------------


def _settings(tmp_path: Path, gdal_bin_dir: Path, **overrides: Any) -> Any:
    return make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir, **overrides)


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
        job_type="toolbox_imagery_process",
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
    update = ToolboxImageryProcessHandler().run(ctx)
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


def _write_image_tif(
    bin_dir: Path,
    path: Path,
    image: Image.Image,
    *,
    bounds: tuple[float, float, float, float] | None = _BBOX,
    epsg: int | None = 4326,
    nodata: float | None = None,
    extra_args: list[str] | None = None,
) -> Path:
    """把 Pillow 图像写成带地理参考的 GeoTIFF（``bounds=(west,south,east,north)``）。

    ``bounds=None`` 不写 geoTransform；``epsg=None`` 不写 CRS（可用于构造缺坐标系影像）。
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    png = path.with_suffix(".png")
    image.save(png)
    args = ["gdal_translate", "-q", "-of", "GTiff"]
    if epsg is not None:
        args += ["-a_srs", f"EPSG:{epsg}"]
    if bounds is not None:
        args += [
            "-a_ullr",
            str(bounds[0]),
            str(bounds[3]),
            str(bounds[2]),
            str(bounds[1]),
        ]
    if nodata is not None:
        args += ["-a_nodata", str(nodata)]
    if extra_args:
        args += list(extra_args)
    args += [str(png), str(path)]
    run_gdal_tool(bin_dir, args)
    png.unlink(missing_ok=True)
    return path


def _rgb_array(width: int, height: int, color: tuple[int, int, int]) -> np.ndarray:
    array = np.empty((height, width, 3), dtype=np.uint8)
    array[:] = color
    return array


def _write_rgb_tif(
    bin_dir: Path,
    path: Path,
    *,
    bounds: tuple[float, float, float, float] = _BBOX,
    width: int = 64,
    height: int = 64,
    color: tuple[int, int, int] = (200, 100, 50),
    array: np.ndarray | None = None,
    epsg: int | None = 4326,
    nodata: float | None = None,
    extra_args: list[str] | None = None,
) -> Path:
    if array is None:
        array = _rgb_array(width, height, color)
    image = Image.fromarray(array, "RGB")
    return _write_image_tif(
        bin_dir,
        path,
        image,
        bounds=bounds,
        epsg=epsg,
        nodata=nodata,
        extra_args=extra_args,
    )


def _write_dem(
    bin_dir: Path,
    path: Path,
    values: np.ndarray,
    *,
    bounds: tuple[float, float, float, float] = _BBOX,
    nodata: float = -9999.0,
) -> Path:
    """把二维高程数组写成 EPSG:4326 Float32 GeoTIFF（第 0 行在北侧）。"""

    array = np.asarray(values, dtype=np.float64)
    rows, cols = array.shape
    west, south, east, _north = bounds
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
    path.parent.mkdir(parents=True, exist_ok=True)
    run_gdal_tool(
        bin_dir,
        [
            "gdal_translate",
            "-q",
            "-of",
            "GTiff",
            "-ot",
            "Float32",
            "-a_srs",
            "EPSG:4326",
            str(asc),
            str(path),
        ],
    )
    asc.unlink(missing_ok=True)
    return path


def _gdalinfo(bin_dir: Path, path: Path) -> dict[str, Any]:
    return json.loads(run_gdal_tool(bin_dir, ["gdalinfo", "-json", str(path)]).lstrip("\ufeff"))


def _read_raster_as_image(
    bin_dir: Path, path: Path, tmp_path: Path, name: str = "preview"
) -> Image.Image:
    png = tmp_path / f"{name}.png"
    run_gdal_tool(
        bin_dir, ["gdal_translate", "-q", "-of", "PNG", "-ot", "Byte", str(path), str(png)]
    )
    with Image.open(png) as image:
        image.load()
        return image.copy()


def _tile_files(bbox: tuple[float, float, float, float], zooms: range, ext: str) -> set[str]:
    names: set[str] = set()
    for zoom in zooms:
        for tile_x, tile_y in tile_range_for_bbox(bbox, zoom).iter_tiles():
            names.add(f"{zoom}/{tile_x}/{tile_y}.{ext}")
    return names


def _sqlite_metadata(db_path: Path) -> tuple[dict[str, str], list[tuple[int, int, int, bytes]]]:
    connection = sqlite3.connect(str(db_path))
    try:
        metadata = dict(connection.execute("SELECT name, value FROM metadata").fetchall())
        rows = connection.execute(
            "SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles ORDER BY 1, 2, 3"
        ).fetchall()
    finally:
        connection.close()
    return metadata, rows


# ----------------------------------------------------------------------
# 纯函数：参数解析
# ----------------------------------------------------------------------


def test_parse_params_defaults_and_aliases() -> None:
    default = parse_imagery_params({})
    assert default.operation == "tile"
    assert default.min_zoom == DEFAULT_MIN_ZOOM == 0
    assert default.max_zoom == DEFAULT_MAX_ZOOM == 16
    assert default.image_format == "png"
    assert default.output_package == "directory"
    assert default.resampling == "bilinear"
    assert default.clip_geojson_path is None

    aliases = parse_imagery_params(
        {
            "operation": "mosaic",
            "min_zoom": 1,
            "maxZoom": 4,
            "format": "tiff",
            "output_package": "file",
            "resampling": "nearest",
        }
    )
    assert aliases.operation == "mosaic"
    assert (aliases.min_zoom, aliases.max_zoom) == (1, 4)
    assert aliases.image_format == "geotiff"
    assert aliases.output_package == "file"
    assert aliases.resampling == "nearest"

    clean = parse_imagery_params(
        {
            "operation": "nodata-clean",
            "format": "jpeg",
            "outputPackage": "zip",
            "blackValue": 10,
            "blackTolerance": 5,
        }
    )
    assert clean.operation == "nodata_clean"
    assert clean.image_format == "jpg"
    assert (clean.black_value, clean.black_tolerance) == (10, 5)


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ("not-a-mapping", "JSON 对象"),
        ({"operation": "merge"}, "operation"),
        ({"minZoom": "1"}, "minZoom"),
        ({"minZoom": True}, "minZoom"),
        ({"minZoom": -1}, "minZoom"),
        ({"maxZoom": 23}, "maxZoom"),
        ({"minZoom": 5, "maxZoom": 4}, "不能大于"),
        ({"format": "bmp"}, "format"),
        ({"outputPackage": "tar"}, "outputPackage"),
        ({"resampling": "lanczos"}, "resampling"),
        ({"operation": "tile", "format": "geotiff"}, "格式|geotiff"),
        ({"operation": "tile", "outputPackage": "file"}, "file"),
        ({"operation": "mosaic", "outputPackage": "mbtiles"}, "mbtiles"),
        ({"operation": "clip"}, "clipGeoJsonPath"),
        ({"operation": "clip", "clipGeoJsonPath": ""}, "clipGeoJsonPath"),
        ({"operation": "clip", "clipGeoJsonPath": 123}, "clipGeoJsonPath"),
        ({"operation": "nodata_clean", "blackValue": 300}, "blackValue"),
        ({"operation": "nodata_clean", "blackTolerance": -1}, "blackTolerance"),
    ],
)
def test_parse_params_rejects_invalid_values(params: Any, message: str) -> None:
    with pytest.raises(HandlerError, match=message):
        parse_imagery_params(params)


# ----------------------------------------------------------------------
# 纯函数：缩放规划
# ----------------------------------------------------------------------


def test_plan_imagery_zooms_counts_and_cap() -> None:
    plan = plan_imagery_zooms(_BBOX, min_zoom=0, max_zoom=3, max_tiles=100)
    assert plan.min_zoom == 0 and plan.max_zoom == 3
    assert plan.tile_count == 4
    assert plan.tiles_per_zoom == {0: 1, 1: 1, 2: 1, 3: 1}
    assert plan.warnings == ()

    capped = plan_imagery_zooms(_BBOX, min_zoom=0, max_zoom=3, max_tiles=2)
    assert capped.max_zoom == 1
    assert capped.tile_count == 2
    assert capped.tiles_per_zoom == {0: 1, 1: 1}
    assert any("自动降低" in item and "maxZoom" in item for item in capped.warnings)

    with pytest.raises(HandlerError, match="超过上限"):
        plan_imagery_zooms((-10.0, 30.0, 20.0, 40.0), min_zoom=3, max_zoom=3, max_tiles=1)
    with pytest.raises(ValueError):
        plan_imagery_zooms(_BBOX, min_zoom=2, max_zoom=1, max_tiles=10)
    with pytest.raises(ValueError):
        plan_imagery_zooms(_BBOX, min_zoom=0, max_zoom=1, max_tiles=0)


# ----------------------------------------------------------------------
# 纯函数：裁剪 GeoJSON 校验
# ----------------------------------------------------------------------


def _feature(geometry: dict[str, Any]) -> dict[str, Any]:
    return {"type": "Feature", "properties": {"id": 1}, "geometry": geometry}


def _square(west: float, south: float, east: float, north: float) -> list[list[float]]:
    return [[west, south], [east, south], [east, north], [west, north], [west, south]]


def test_validate_clip_geojson_accepts_feature_collection_and_closes_ring() -> None:
    data = {
        "type": "FeatureCollection",
        "features": [
            _feature(
                {
                    "type": "Polygon",
                    "coordinates": [[[116.2, 39.2], [116.8, 39.2], [116.8, 39.8], [116.2, 39.8]]],
                }
            )
        ],
    }
    features, geometry_types, vertex_count = validate_clip_geojson(data)
    assert geometry_types == ("Polygon",)
    assert len(features) == 1
    ring = features[0]["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1]
    assert len(ring) == 5
    assert vertex_count == 5

    multi = {
        "type": "MultiPolygon",
        "coordinates": [
            [_square(0, 0, 1, 1)],
            [_square(2, 2, 3, 3)],
        ],
    }
    features, geometry_types, _ = validate_clip_geojson(multi)
    assert features[0]["geometry"]["type"] == "MultiPolygon"
    assert geometry_types == ("MultiPolygon",)

    feature = _feature({"type": "Polygon", "coordinates": [_square(0, 0, 1, 1)]})
    features, geometry_types, _ = validate_clip_geojson(feature)
    assert len(features) == 1 and geometry_types == ("Polygon",)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "JSON 对象"),
        ({"type": "Point", "coordinates": [116, 39]}, "FeatureCollection"),
        ({"type": "FeatureCollection", "features": []}, "features 必须是非空数组"),
        ({"type": "FeatureCollection", "features": [{"type": "Point"}]}, "必须是 GeoJSON Feature"),
        (
            _feature({"type": "LineString", "coordinates": [[0, 0], [1, 1]]}),
            "仅支持 Polygon / MultiPolygon",
        ),
        (
            _feature({"type": "GeometryCollection", "geometries": []}),
            "仅支持 Polygon / MultiPolygon",
        ),
        ({"type": "Feature", "properties": {}}, "geometry 必须是对象"),
        (_feature({"type": "Polygon", "coordinates": []}), "坐标不能为空"),
        (
            _feature({"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1]]]}),
            "至少需要 4 个坐标点",
        ),
        (
            _feature({"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, "x"], [0, 0]]]}),
            "坐标必须是数值",
        ),
        (
            _feature({"type": "Polygon", "coordinates": [[[0, 0], [200, 0], [1, 1], [0, 0]]]}),
            "超出 WGS84",
        ),
        (
            _feature(
                {"type": "Polygon", "coordinates": [[[0, 0], [float("nan"), 0], [1, 1], [0, 0]]]}
            ),
            "非有限数值",
        ),
        ({"type": "MultiPolygon", "coordinates": []}, "坐标不能为空"),
    ],
)
def test_validate_clip_geojson_rejects_invalid_geometry(payload: Any, message: str) -> None:
    with pytest.raises(HandlerError, match=message):
        validate_clip_geojson(payload)


# ----------------------------------------------------------------------
# 端到端：tile
# ----------------------------------------------------------------------


@pytest.fixture
def force_gdalwarp(monkeypatch: pytest.MonkeyPatch) -> None:
    """强制走逐瓦片 gdalwarp 回退，保证瓦片集合/引擎断言与运行环境无关。"""

    monkeypatch.setattr(imagery_module, "resolve_optional_tool", lambda ctx, name: None)


def test_tile_directory_xyz_layout_and_task_meta(
    gdal_bin_dir: Path, tmp_path: Path, force_gdalwarp: None
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(210, 120, 60))
    output_rel = "outputs/imagery/tile_dir"
    tool_params = {
        "operation": "tile",
        "minZoom": 0,
        "maxZoom": 2,
        "format": "png",
        "outputPackage": "directory",
        "resampling": "bilinear",
    }
    out = _run(settings, _params(data_dir, output_rel, ["inputs/rgb.tif"], **tool_params))
    expected_tiles = _tile_files(_BBOX, range(0, 3), "png")
    assert set(out["files"]) == expected_tiles
    # 目录瓦片输出根不得包含 metadata.json / README 等非瓦片文件
    assert all(path.endswith(".png") for path in out["files"])
    summary = out["meta"]["summary"]
    assert summary["operation"] == "tile"
    assert summary["inputCount"] == 1
    assert summary["format"] == "png" and summary["outputFormat"] == "png"
    assert summary["tileCount"] == 3
    assert summary["tilesPerZoom"] == {"0": 1, "1": 1, "2": 1}
    assert summary["minZoom"] == 0 and summary["maxZoom"] == 2
    assert summary["engine"] == "gdalwarp"
    assert summary["usedGdal2tiles"] is False
    assert summary["srid"] == 3857
    assert summary["tileScheme"] == "xyz"
    assert summary["primaryFile"] is None
    # task-meta / result_json 对齐；parameters 为提交的工具参数原始副本
    meta = out["meta"]
    assert meta["srid"] == 3857
    assert meta["bbox"] == pytest.approx(list(_BBOX), abs=1e-6)
    assert meta["taskMeta"] == "task-meta.json"
    assert meta["fileCount"] == 3
    assert out["result"]["summary"]["tileCount"] == 3
    assert out["result"]["files"] == meta["files"]
    assert meta["parameters"] == tool_params
    assert meta["coordinateSystem"] == {"srid": 3857, "bboxSrid": 4326}
    assert out["progress"][-1] == 99
    assert out["update"].artifact_key is None and out["update"].srid is None
    # 瓦片是 256×256 RGBA PNG，数据区不透明、无数据区透明
    tile_path = out["output_dir"] / "2" / "3" / "1.png"
    with Image.open(tile_path) as tile:
        assert tile.format == "PNG"
        assert tile.size == (256, 256)
        alpha = tile.convert("RGBA").getchannel("A")
        histogram = alpha.histogram()
        assert histogram[0] > 0  # 存在透明像元
        assert sum(histogram[1:]) > 0  # 存在不透明像元


def test_tile_tiny_raster_generates_all_planned_tiles(
    gdal_bin_dir: Path, tmp_path: Path, force_gdalwarp: None
) -> None:
    """数据范围小于单个瓦片像元时仍按规划生成完整瓦片（回退逐瓦片 gdalwarp）。"""

    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    tiny_bbox = (116.385, 39.9, 116.405, 39.915)
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "tiny.tif",
        bounds=tiny_bbox,
        width=16,
        height=16,
        color=(40, 160, 90),
    )
    tool_params = {
        "operation": "tile",
        "minZoom": 0,
        "maxZoom": 2,
        "format": "jpg",
        "outputPackage": "directory",
    }
    out = _run(
        settings, _params(data_dir, "outputs/imagery/tiny", ["inputs/tiny.tif"], **tool_params)
    )
    expected = _tile_files(tiny_bbox, range(0, 3), "jpg")
    assert set(out["files"]) == expected
    assert out["meta"]["summary"]["tileCount"] == len(expected)
    with Image.open(out["output_dir"] / "2" / "3" / "1.jpg") as tile:
        assert tile.format == "JPEG" and tile.size == (256, 256) and tile.mode == "RGB"


def test_tile_gdal2tiles_gaps_are_filled_by_gdalwarp(
    gdal_bin_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模拟容器内 gdal2tiles：小范围数据在低缩放级别输出 0 张或少张瓦片时自动补齐。"""

    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    tiny_bbox = (116.385, 39.9, 116.405, 39.915)
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "tiny.tif",
        bounds=tiny_bbox,
        width=16,
        height=16,
        color=(40, 160, 90),
    )
    monkeypatch.setattr(imagery_module, "resolve_optional_tool", lambda ctx, name: "gdal2tiles")
    common = {
        "operation": "tile",
        "minZoom": 0,
        "maxZoom": 2,
        "format": "png",
        "outputPackage": "directory",
    }
    expected = _tile_files(tiny_bbox, range(0, 3), "png")

    # 1) gdal2tiles 输出 0 张瓦片（GDAL 3.10.2 的真实行为）→ 全部由逐瓦片 gdalwarp 补齐
    monkeypatch.setattr(imagery_module, "_generate_tiles_gdal2tiles", lambda *a, **k: {})
    out_empty = _run(
        settings, _params(data_dir, "outputs/imagery/t2t_empty", ["inputs/tiny.tif"], **common)
    )
    assert set(out_empty["files"]) == expected
    summary = out_empty["meta"]["summary"]
    assert summary["engine"] == "gdalwarp"
    assert summary["usedGdal2tiles"] is False
    assert summary["gdal2tilesAvailable"] is True
    assert summary["gdal2tilesTileCount"] == 0
    assert summary["fallbackTileCount"] == 3
    assert any("gdal2tiles 未生成任何瓦片" in item for item in out_empty["meta"]["warnings"])
    for path in out_empty["files"]:
        assert (out_empty["output_dir"] / path).stat().st_size > 0

    # 2) gdal2tiles 只写出 z=2 的瓦片 → z0/z1 由 gdalwarp 补齐，已有 z=2 瓦片原样保留
    def _fake_partial(*args: Any, **kwargs: Any) -> dict[int, int]:
        tile_root = kwargs["tile_root"]
        target = tile_root / "2" / "3" / "1.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"fake-gdal2tiles-tile")
        return {2: 1}

    monkeypatch.setattr(imagery_module, "_generate_tiles_gdal2tiles", _fake_partial)
    out_partial = _run(
        settings,
        _params(data_dir, "outputs/imagery/t2t_partial", ["inputs/tiny.tif"], **common),
        job_id=2,
    )
    assert set(out_partial["files"]) == expected
    summary2 = out_partial["meta"]["summary"]
    assert summary2["engine"] == "gdal2tiles+gdalwarp"
    assert summary2["usedGdal2tiles"] is True
    assert summary2["gdal2tilesTileCount"] == 1
    assert summary2["fallbackTileCount"] == 2
    assert any("仅生成 1 张瓦片" in item for item in out_partial["meta"]["warnings"])
    assert (out_partial["output_dir"] / "2" / "3" / "1.png").read_bytes() == b"fake-gdal2tiles-tile"
    for path in ("0/0/0.png", "1/1/0.png"):
        with Image.open(out_partial["output_dir"] / path) as tile:
            assert tile.size == (256, 256)


def test_tile_zip_webp_package(gdal_bin_dir: Path, tmp_path: Path, force_gdalwarp: None) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(10, 20, 30))
    tool_params = {
        "operation": "tile",
        "minZoom": 0,
        "maxZoom": 2,
        "format": "webp",
        "outputPackage": "zip",
    }
    out = _run(
        settings, _params(data_dir, "outputs/imagery/tile_zip", ["inputs/rgb.tif"], **tool_params)
    )
    assert out["files"] == ["tiles.zip"]
    assert out["meta"]["summary"]["primaryFile"] == "tiles.zip"
    assert out["meta"]["summary"]["usedGdal2tiles"] is False
    expected = _tile_files(_BBOX, range(0, 3), "webp")
    with zipfile.ZipFile(out["output_dir"] / "tiles.zip") as archive:
        names = set(archive.namelist())
        assert names == expected
        assert all(not name.startswith("/") and ".." not in name for name in names)
        payload = archive.read("2/3/1.webp")
    assert payload[:4] == b"RIFF" and payload[8:12] == b"WEBP"
    assert out["meta"]["summary"]["zipMemberCount"] == len(expected)


def test_tile_mbtiles_jpg_schema_and_tms_rows(
    gdal_bin_dir: Path, tmp_path: Path, force_gdalwarp: None
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(90, 40, 200))
    tool_params = {
        "operation": "tile",
        "minZoom": 0,
        "maxZoom": 2,
        "format": "jpg",
        "outputPackage": "mbtiles",
    }
    out = _run(
        settings, _params(data_dir, "outputs/imagery/tile_mb", ["inputs/rgb.tif"], **tool_params)
    )
    assert out["files"] == ["tiles.mbtiles"]
    summary = out["meta"]["summary"]
    assert summary["primaryFile"] == "tiles.mbtiles"
    assert summary["tileCount"] == 3
    assert any("MBTiles" in item for item in out["meta"]["warnings"])
    db_path = out["output_dir"] / "tiles.mbtiles"
    metadata, rows = _sqlite_metadata(db_path)
    assert metadata["format"] == "jpg"
    assert metadata["minzoom"] == "0" and metadata["maxzoom"] == "2"
    assert metadata["type"] == "baselayer"
    assert metadata["tileCount"] == "3"
    assert metadata["scheme"] == "tms"
    assert metadata["bounds"] == pytest.approx(",".join(f"{value:.10f}" for value in _BBOX))
    assert json.loads(metadata["tilesPerZoom"]) == {"0": 1, "1": 1, "2": 1}
    expected_rows: set[tuple[int, int, int]] = set()
    for zoom in range(0, 3):
        for tile_x, tile_y in tile_range_for_bbox(_BBOX, zoom).iter_tiles():
            expected_rows.add((zoom, tile_x, (1 << zoom) - 1 - tile_y))
    assert {(zoom, column, row) for zoom, column, row, _ in rows} == expected_rows
    for _, _, _, payload in rows:
        assert payload[:2] == b"\xff\xd8"
    with Image.open(__import__("io").BytesIO(rows[-1][3])) as tile:
        assert tile.format == "JPEG" and tile.size == (256, 256)
    connection = sqlite3.connect(str(db_path))
    try:
        application_id = connection.execute("PRAGMA application_id").fetchone()[0]
        indexes = {row[1] for row in connection.execute("PRAGMA index_list(tiles)")}
    finally:
        connection.close()
    assert application_id == 0x4D504258
    assert "tile_index" in indexes
    assert out["meta"]["parameters"] == tool_params


def test_tile_zoom_cap_downgrade_and_registration(
    gdal_bin_dir: Path, tmp_path: Path, force_gdalwarp: None
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir, max_terrain_tiles=2)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(1, 2, 3))
    repo = InMemoryRepository()
    repo.add_dataset(7, category="imagery", raw_key="toolbox/out", status="processing")
    storage = FakeStorage()
    tool_params = {
        "operation": "tile",
        "minZoom": 0,
        "maxZoom": 2,
        "format": "png",
        "outputPackage": "directory",
    }
    params = _params(
        data_dir,
        "outputs/imagery/capped",
        ["inputs/rgb.tif"],
        register=True,
        target_dataset_id=7,
        **tool_params,
    )
    out = _run(settings, params, repo=repo, storage=storage)
    summary = out["meta"]["summary"]
    assert summary["maxZoom"] == 1
    assert summary["requestedMaxZoom"] == 2
    assert summary["tileCount"] == 2
    assert set(out["files"]) == {path for path in out["files"] if path.startswith(("0/", "1/"))}
    assert len(out["files"]) == 2
    assert any(
        "自动降低" in item and "max_terrain_tiles=2" in item for item in out["meta"]["warnings"]
    )
    # 注册：imagery 根瓦片映射到 gis-cog tiles/{targetDatasetId}
    update = out["update"]
    assert update.artifact_key == "tiles/7"
    assert update.srid == 3857
    assert update.bbox == pytest.approx(_BBOX, abs=1e-6)
    uploaded_keys = sorted(
        key for (bucket, key), _ in storage.directory_uploads.items() if bucket == "gis-cog"
    )
    assert uploaded_keys == sorted(f"tiles/7/{path}" for path in out["files"])
    assert out["result"]["bucket"] == "gis-cog"
    assert out["result"]["prefix"] == "tiles/7"
    assert out["result"]["registered"] is True
    assert out["result"]["datasetId"] == 7
    assert out["result"]["artifactKey"] == "tiles/7"


def test_tile_rgba_source_keeps_transparency(
    gdal_bin_dir: Path, tmp_path: Path, force_gdalwarp: None
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    array = np.zeros((64, 64, 4), dtype=np.uint8)
    array[..., 0] = 200
    array[..., 1] = 80
    array[..., 2] = 40
    array[:, :, 3] = 255
    array[:8, :, 3] = 0  # 北侧透明条带
    source = data_dir / "inputs" / "rgba.tif"
    _write_image_tif(gdal_bin_dir, source, Image.fromarray(array, "RGBA"))
    out = _run(
        settings,
        _params(
            data_dir,
            "outputs/imagery/rgba",
            ["inputs/rgba.tif"],
            operation="tile",
            minZoom=2,
            maxZoom=2,
            format="png",
            outputPackage="directory",
        ),
    )
    assert set(out["files"]) == _tile_files(_BBOX, range(2, 3), "png")
    assert out["meta"]["summary"]["tileCount"] == 1
    with Image.open(out["output_dir"] / "2" / "3" / "1.png") as tile:
        assert tile.mode == "RGBA"
        assert tile.getchannel("A").histogram()[0] > 0


# ----------------------------------------------------------------------
# 端到端：mosaic
# ----------------------------------------------------------------------


def test_mosaic_geotiff_heterogeneous_crs_and_compression(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    inputs = data_dir / "inputs"
    _write_rgb_tif(
        gdal_bin_dir,
        inputs / "left.tif",
        bounds=(116.0, 39.0, 117.0, 40.0),
        width=128,
        height=128,
        color=(200, 50, 50),
    )
    right_4326 = _write_rgb_tif(
        gdal_bin_dir,
        inputs / "right_4326.tif",
        bounds=(117.0, 39.0, 118.0, 40.0),
        width=128,
        height=128,
        color=(50, 200, 50),
    )
    right_3857 = inputs / "right_3857.tif"
    run_gdal_tool(
        gdal_bin_dir,
        ["gdalwarp", "-q", "-overwrite", "-t_srs", "EPSG:3857", str(right_4326), str(right_3857)],
    )
    tool_params = {"operation": "mosaic", "format": "geotiff", "outputPackage": "file"}
    out = _run(
        settings,
        _params(
            data_dir,
            "outputs/imagery/mosaic",
            ["inputs/left.tif", "inputs/right_3857.tif"],
            **tool_params,
        ),
    )
    assert out["files"] == ["mosaic.tif"]
    mosaic_path = out["output_dir"] / "mosaic.tif"
    info = _gdalinfo(gdal_bin_dir, mosaic_path)
    assert info["size"][0] == pytest.approx(256, abs=2)
    assert info["size"][1] >= 128
    assert info["bands"][0]["type"] == "Byte"
    assert info["metadata"]["IMAGE_STRUCTURE"]["COMPRESSION"] == "DEFLATE"
    assert info["bands"][0]["block"][0] == 256  # TILED=YES
    assert "4326" in info["coordinateSystem"]["wkt"]
    summary = out["meta"]["summary"]
    assert summary["operation"] == "mosaic"
    assert summary["inputCount"] == 2
    assert summary["mosaicSourceCount"] == 2
    assert summary["mosaicked"] is True
    assert summary["format"] == "geotiff"
    assert summary["srid"] == 4326
    assert summary["georeferenced"] is True
    assert summary["primaryFile"] == "mosaic.tif"
    assert any("CRS 不一致" in item for item in out["meta"]["warnings"])
    image = _read_raster_as_image(gdal_bin_dir, mosaic_path, tmp_path, "mosaic_geo")
    geo_transform = info["geoTransform"]

    def _pixel_at(lon: float, lat: float) -> tuple[int, int]:
        column = round((lon - geo_transform[0]) / geo_transform[1])
        row = round((lat - geo_transform[3]) / geo_transform[5])
        return (min(max(column, 0), image.width - 1), min(max(row, 0), image.height - 1))

    assert image.getpixel(_pixel_at(116.5, 39.5)) == pytest.approx((200, 50, 50), abs=3)
    assert image.getpixel(_pixel_at(117.5, 39.5)) == pytest.approx((50, 200, 50), abs=3)


def test_mosaic_png_single_image_and_zip(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    inputs = data_dir / "inputs"
    _write_rgb_tif(
        gdal_bin_dir, inputs / "a.tif", bounds=(116.0, 39.0, 117.0, 40.0), color=(200, 10, 10)
    )
    _write_rgb_tif(
        gdal_bin_dir, inputs / "b.tif", bounds=(117.0, 39.0, 118.0, 40.0), color=(10, 200, 10)
    )
    out = _run(
        settings,
        _params(
            data_dir,
            "outputs/imagery/mosaic_png",
            ["inputs/a.tif", "inputs/b.tif"],
            operation="mosaic",
            format="png",
            outputPackage="directory",
        ),
    )
    assert out["files"] == ["mosaic.png"]
    assert out["meta"]["summary"]["georeferenced"] is False
    assert any("不内嵌 CRS" in item for item in out["meta"]["warnings"])
    image = _read_raster_as_image(
        gdal_bin_dir, out["output_dir"] / "mosaic.png", tmp_path, "mosaic_png"
    )
    assert image.width == pytest.approx(128, abs=2)
    assert image.getpixel((5, 32)) == pytest.approx((200, 10, 10), abs=2)
    assert image.getpixel((image.width - 5, 32)) == pytest.approx((10, 200, 10), abs=2)

    # zip 包：包内为同名单图
    out_zip = _run(
        settings,
        _params(
            data_dir,
            "outputs/imagery/mosaic_zip",
            ["inputs/a.tif", "inputs/b.tif"],
            operation="mosaic",
            format="geotiff",
            outputPackage="zip",
        ),
    )
    assert out_zip["files"] == ["mosaic.zip"]
    with zipfile.ZipFile(out_zip["output_dir"] / "mosaic.zip") as archive:
        assert archive.namelist() == ["mosaic.tif"]


def test_mosaic_unifies_nodata_and_data_types(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    inputs = data_dir / "inputs"
    # 源 1：Byte，NoData=0（全黑）
    _write_rgb_tif(
        gdal_bin_dir,
        inputs / "nodata.tif",
        bounds=(116.0, 39.0, 117.0, 40.0),
        color=(0, 0, 0),
        nodata=0,
    )
    # 源 2：UInt16（100,200,50），与源 1 类型不一致
    _write_rgb_tif(
        gdal_bin_dir,
        inputs / "uint16.tif",
        bounds=(117.0, 39.0, 118.0, 40.0),
        color=(100, 200, 50),
        extra_args=["-ot", "UInt16"],
    )
    out = _run(
        settings,
        _params(
            data_dir,
            "outputs/imagery/mosaic_nodata",
            ["inputs/nodata.tif", "inputs/uint16.tif"],
            operation="mosaic",
            format="geotiff",
            outputPackage="file",
        ),
    )
    mosaic_path = out["output_dir"] / "mosaic.tif"
    info = _gdalinfo(gdal_bin_dir, mosaic_path)
    assert info["bands"][0]["type"] == "Int32"
    assert info["bands"][0]["noDataValue"] == 0
    summary = out["meta"]["summary"]
    assert summary["dataType"] == "Int32"
    assert any("数据类型不一致" in item and "Int32" in item for item in out["meta"]["warnings"])
    image = _read_raster_as_image(gdal_bin_dir, mosaic_path, tmp_path, "mosaic_nodata")
    assert image.getpixel((5, 32)) == pytest.approx((0, 0, 0), abs=1)
    assert image.getpixel((image.width - 5, 32)) == pytest.approx((100, 200, 50), abs=1)


# ----------------------------------------------------------------------
# 端到端：clip
# ----------------------------------------------------------------------


_TRIANGLE_CLIP = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "triangle"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[116.2, 39.2], [116.8, 39.2], [116.2, 39.8], [116.2, 39.2]]],
            },
        }
    ],
}


def test_clip_geotiff_preserves_crs_alpha_and_bbox(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(190, 60, 30))
    clip_path = data_dir / "inputs" / "clip.geojson"
    clip_path.write_text(json.dumps(_TRIANGLE_CLIP), encoding="utf-8")
    tool_params = {
        "operation": "clip",
        "clipGeoJsonPath": "inputs/clip.geojson",
        "format": "geotiff",
        "outputPackage": "file",
        "resampling": "nearest",
    }
    out = _run(
        settings, _params(data_dir, "outputs/imagery/clip_tif", ["inputs/rgb.tif"], **tool_params)
    )
    assert out["files"] == ["clip.tif"]
    clip_tif = out["output_dir"] / "clip.tif"
    info = _gdalinfo(gdal_bin_dir, clip_tif)
    assert [band["colorInterpretation"] for band in info["bands"]] == [
        "Red",
        "Green",
        "Blue",
        "Alpha",
    ]
    extent = info["wgs84Extent"]["coordinates"][0]
    xs = [point[0] for point in extent]
    ys = [point[1] for point in extent]
    assert min(xs) == pytest.approx(116.2, abs=0.02)
    assert max(xs) == pytest.approx(116.8, abs=0.02)
    assert min(ys) == pytest.approx(39.2, abs=0.02)
    assert max(ys) == pytest.approx(39.8, abs=0.02)
    image = _read_raster_as_image(gdal_bin_dir, clip_tif, tmp_path, "clip_tif")
    rgba = image.convert("RGBA")
    assert rgba.width >= 4 and rgba.height >= 4
    # 三角形顶点在左下/右下/左上；右上角位于裁剪面之外 → 透明
    assert rgba.getpixel((rgba.width - 1, 0))[3] == 0
    # 裁剪面内部（左下区域）→ 不透明且保留原色
    opaque = [
        rgba.getpixel((x, y))
        for y in range(rgba.height)
        for x in range(rgba.width)
        if rgba.getpixel((x, y))[3] == 255
    ]
    assert opaque
    assert opaque[0][3] == 255
    assert tuple(opaque[0][:3]) == pytest.approx((190, 60, 30), abs=2)
    alpha_hist = rgba.getchannel("A").histogram()
    assert alpha_hist[0] > 0 and sum(alpha_hist[1:]) > 0
    summary = out["meta"]["summary"]
    assert summary["operation"] == "clip"
    assert summary["clipFeatureCount"] == 1
    assert summary["clipGeometryTypes"] == ["Polygon"]
    assert summary["clipGeoJsonPath"] == "inputs/clip.geojson"
    assert summary["srid"] == 4326
    assert summary["georeferenced"] is True
    assert summary["primaryFile"] == "clip.tif"
    assert out["meta"]["bbox"][0] == pytest.approx(116.2, abs=0.02)
    assert out["meta"]["bbox"][2] == pytest.approx(116.8, abs=0.02)
    assert any("Alpha" in item for item in out["meta"]["warnings"])


def test_clip_png_and_jpg_conversion(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(30, 120, 210))
    (data_dir / "inputs" / "clip.geojson").write_text(json.dumps(_TRIANGLE_CLIP), encoding="utf-8")
    common = {
        "operation": "clip",
        "clipGeoJsonPath": "inputs/clip.geojson",
        "outputPackage": "directory",
        "resampling": "nearest",
    }
    out_png = _run(
        settings,
        _params(data_dir, "outputs/imagery/clip_png", ["inputs/rgb.tif"], format="png", **common),
    )
    assert out_png["files"] == ["clip.png"]
    assert any("不内嵌 CRS" in item for item in out_png["meta"]["warnings"])
    with Image.open(out_png["output_dir"] / "clip.png") as image:
        rgba = image.convert("RGBA")
        assert rgba.getpixel((rgba.width - 1, 0))[3] == 0
        assert any(
            rgba.getpixel((x, y))[3] == 255 for y in range(rgba.height) for x in range(rgba.width)
        )

    out_jpg = _run(
        settings,
        _params(data_dir, "outputs/imagery/clip_jpg", ["inputs/rgb.tif"], format="jpg", **common),
    )
    assert out_jpg["files"] == ["clip.jpg"]
    assert any("JPG 不支持透明通道" in item for item in out_jpg["meta"]["warnings"])
    with Image.open(out_jpg["output_dir"] / "clip.jpg") as image:
        assert image.mode == "RGB"
        assert image.getpixel((image.width - 1, 0)) == pytest.approx((0, 0, 0), abs=6)


@pytest.mark.parametrize(
    ("clip_value", "message"),
    [
        ("../outside.geojson", "上级跳转|不允许"),
        ("/etc/passwd", "绝对路径|相对于"),
        ("inputs/vsicurl/http://evil/x.geojson", "虚拟路径"),
        ("inputs/missing.geojson", "不存在"),
        ("inputs\\clip.geojson", "反斜杠"),
    ],
)
def test_clip_rejects_unsafe_clip_paths(
    gdal_bin_dir: Path,
    tmp_path: Path,
    clip_value: str,
    message: str,
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(1, 2, 3))
    (tmp_path / "outside.geojson").write_text(json.dumps(_TRIANGLE_CLIP), encoding="utf-8")
    params = _params(
        data_dir,
        "outputs/imagery/clip_bad_path",
        ["inputs/rgb.tif"],
        operation="clip",
        clipGeoJsonPath=clip_value,
        format="png",
    )
    with pytest.raises(HandlerError, match=message):
        _run(settings, params)


def test_clip_rejects_invalid_or_oversized_geojson(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(1, 2, 3))
    clip_path = data_dir / "inputs" / "clip.geojson"

    def _run_clip() -> Any:
        return _run(
            settings,
            _params(
                data_dir,
                "outputs/imagery/clip_invalid",
                ["inputs/rgb.tif"],
                operation="clip",
                clipGeoJsonPath="inputs/clip.geojson",
                format="png",
            ),
        )

    clip_path.write_text("{not json", encoding="utf-8")
    with pytest.raises(HandlerError, match="不是合法 JSON"):
        _run_clip()

    clip_path.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {},
                        "geometry": {"type": "LineString", "coordinates": [[0, 0], [1, 1]]},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(HandlerError, match="仅支持 Polygon / MultiPolygon"):
        _run_clip()

    clip_path.write_text(" " * (16 * 1024 * 1024 + 1), encoding="utf-8")
    with pytest.raises(HandlerError, match="过大"):
        _run_clip()

    clip_path.unlink()
    with pytest.raises(HandlerError, match="不存在"):
        _run_clip()


# ----------------------------------------------------------------------
# 端到端：nodata_clean
# ----------------------------------------------------------------------


def _border_image() -> tuple[Image.Image, int]:
    array = np.zeros((32, 32, 3), dtype=np.uint8)
    array[2:30, 2:30] = (150, 80, 40)
    array[16, 16] = (0, 0, 0)  # 内部孤立黑色像元不应被清理
    return Image.fromarray(array, "RGB"), 32 * 32 - 28 * 28


def test_nodata_clean_geotiff_only_removes_border_connected_black(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    image, expected_cleaned = _border_image()
    _write_image_tif(gdal_bin_dir, data_dir / "inputs" / "border.tif", image)
    tool_params = {"operation": "nodata_clean", "format": "geotiff", "outputPackage": "file"}
    out = _run(
        settings, _params(data_dir, "outputs/imagery/clean", ["inputs/border.tif"], **tool_params)
    )
    assert out["files"] == ["nodata_clean.tif"]
    clean_path = out["output_dir"] / "nodata_clean.tif"
    info = _gdalinfo(gdal_bin_dir, clean_path)
    assert info["size"] == [32, 32]
    assert [band["colorInterpretation"] for band in info["bands"]] == [
        "Red",
        "Green",
        "Blue",
        "Alpha",
    ]
    wkt = info["coordinateSystem"]["wkt"]
    assert "4326" in wkt
    extent = info["wgs84Extent"]["coordinates"][0]
    assert [min(p[0] for p in extent), min(p[1] for p in extent)] == pytest.approx(
        [_BBOX[0], _BBOX[1]], abs=1e-6
    )
    rgba = _read_raster_as_image(gdal_bin_dir, clean_path, tmp_path, "clean_tif").convert("RGBA")
    assert rgba.getpixel((0, 0))[3] == 0
    assert rgba.getpixel((1, 29))[3] == 0
    assert rgba.getpixel((2, 2)) == (150, 80, 40, 255)
    assert rgba.getpixel((16, 16)) == (0, 0, 0, 255)  # 内部孤立黑点保持不透明
    summary = out["meta"]["summary"]
    assert summary["operation"] == "nodata_clean"
    assert summary["cleanedPixels"] == expected_cleaned
    assert summary["transparentPixels"] == expected_cleaned
    assert summary["totalPixels"] == 32 * 32
    assert summary["blackValue"] == 0 and summary["blackTolerance"] == 0
    assert summary["alphaBandAdded"] is True
    assert summary["georeferenced"] is True
    assert any("nearblack" in item for item in out["meta"]["warnings"])
    assert out["meta"]["parameters"] == tool_params


def test_nodata_clean_png_webp_jpg_outputs(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    image, expected_cleaned = _border_image()
    source = _write_image_tif(gdal_bin_dir, data_dir / "inputs" / "border.tif", image)
    for fmt in ("png", "webp", "jpg"):
        out = _run(
            settings,
            _params(
                data_dir,
                f"outputs/imagery/clean_{fmt}",
                ["inputs/border.tif"],
                operation="nodata_clean",
                format=fmt,
                outputPackage="directory",
            ),
        )
        assert out["files"] == [f"nodata_clean.{fmt}"]
        assert out["meta"]["summary"]["cleanedPixels"] == expected_cleaned
        assert any("不内嵌 CRS" in item for item in out["meta"]["warnings"])
        with Image.open(out["output_dir"] / f"nodata_clean.{fmt}") as result:
            converted = result.convert("RGBA")
            assert converted.getpixel((0, 0)) is not None
            assert converted.getpixel((3, 3))[3] == 255
            if fmt == "jpg":
                assert result.mode == "RGB"
                # JPEG 有损且透明区按黑色合成；边界处允许少量色度扩散
                assert max(converted.getpixel((0, 0))[:3]) <= 32
                assert any("JPG 不支持透明通道" in item for item in out["meta"]["warnings"])
            else:
                assert converted.getpixel((0, 0))[3] == 0
                assert converted.getpixel((8, 8))[:3] == pytest.approx(
                    (150, 80, 40), abs=8 if fmt != "png" else 1
                )
    assert source.is_file()


def test_nodata_clean_rejects_non_byte_or_non_rgb(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif", np.full((8, 8), 10.0))
    with pytest.raises(HandlerError, match="仅支持 8-bit RGB/RGBA"):
        _run(
            settings,
            _params(
                data_dir,
                "outputs/imagery/clean_bad",
                ["inputs/dem.tif"],
                operation="nodata_clean",
                format="geotiff",
            ),
        )
    gray = Image.fromarray(np.full((8, 8), 100, dtype=np.uint8), "L")
    _write_image_tif(gdal_bin_dir, data_dir / "inputs" / "gray.tif", gray)
    with pytest.raises(HandlerError, match="仅支持 8-bit RGB/RGBA"):
        _run(
            settings,
            _params(
                data_dir,
                "outputs/imagery/clean_gray",
                ["inputs/gray.tif"],
                operation="nodata_clean",
                format="geotiff",
            ),
        )


# ----------------------------------------------------------------------
# 输入/参数错误
# ----------------------------------------------------------------------


def test_no_raster_inputs_and_multiple_inputs_for_single_operation(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    (data_dir / "inputs").mkdir(parents=True)
    (data_dir / "inputs" / "notes.txt").write_text("no raster", encoding="utf-8")
    with pytest.raises(HandlerError, match="未在输入路径中找到影像栅格文件"):
        _run(
            settings,
            _params(data_dir, "outputs/imagery/empty", ["inputs/notes.txt"], operation="tile"),
        )

    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "a.tif", color=(1, 2, 3))
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "b.tif", color=(4, 5, 6))
    with pytest.raises(HandlerError, match="仅支持单个栅格输入"):
        _run(
            settings,
            _params(
                data_dir,
                "outputs/imagery/multi",
                ["inputs/a.tif", "inputs/b.tif"],
                operation="tile",
                format="png",
            ),
        )
    # 目录输入会递归找到多个栅格，同样拒绝
    with pytest.raises(HandlerError, match="仅支持单个栅格输入"):
        _run(
            settings,
            _params(
                data_dir,
                "outputs/imagery/multi_dir",
                ["inputs"],
                operation="clip",
                clipGeoJsonPath="inputs/missing.geojson",
            ),
        )


def test_unreadable_or_ungeoreferenced_raster_is_rejected(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    inputs = data_dir / "inputs"
    inputs.mkdir(parents=True)
    (inputs / "broken.tif").write_text("not a raster", encoding="utf-8")
    with pytest.raises(HandlerError, match="无法读取影像栅格"):
        _run(
            settings,
            _params(data_dir, "outputs/imagery/broken", ["inputs/broken.tif"], operation="tile"),
        )

    _write_image_tif(
        gdal_bin_dir, inputs / "nocrs.tif", Image.new("RGB", (8, 8)), bounds=None, epsg=None
    )
    with pytest.raises(HandlerError, match="缺少 CRS"):
        _run(
            settings,
            _params(data_dir, "outputs/imagery/nocrs", ["inputs/nocrs.tif"], operation="tile"),
        )

    # 无地理变换的 GeoTIFF（有 CRS 但无 bbox/geotransform）
    run_gdal_tool(
        gdal_bin_dir,
        [
            "gdal_translate",
            "-q",
            "-of",
            "GTiff",
            "-a_srs",
            "EPSG:4326",
            str(inputs / "nocrs.tif"),
            str(inputs / "nogt.tif"),
        ],
    )
    with pytest.raises(HandlerError, match=r"缺少有效的 WGS84 范围|缺少有效的地理变换"):
        _run(
            settings,
            _params(data_dir, "outputs/imagery/nogt", ["inputs/nogt.tif"], operation="tile"),
        )


def test_zip_input_is_safely_extracted(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    source = _write_rgb_tif(
        gdal_bin_dir, tmp_path / "zip_src" / "nested" / "rgb.tif", color=(70, 140, 210)
    )
    archive_path = data_dir / "inputs" / "bundle.zip"
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(source, arcname="nested/rgb.tif")
    out = _run(
        settings,
        _params(
            data_dir,
            "outputs/imagery/zip_in",
            ["inputs/bundle.zip"],
            operation="tile",
            minZoom=2,
            maxZoom=2,
            format="png",
        ),
    )
    assert set(out["files"]) == _tile_files(_BBOX, range(2, 3), "png")
    assert out["meta"]["summary"]["inputCount"] == 1
