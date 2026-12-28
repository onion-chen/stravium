"""数据工坊单职责影像算子测试：参数校验 + 真实 GDAL 端到端。

覆盖 ``toolbox_imagery_tiles``（多输入 VRT 合并、4326 geodetic 切片、``nodataColor``
边界透明化）以及已废弃但保留历史重试能力的 ``toolbox_imagery_mosaic`` /
``toolbox_imagery_clip`` / ``toolbox_imagery_nodata``；旧复合算子回归仍在
``test_toolbox_imagery.py``。
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from support import FakeStorage, InMemoryRepository, make_settings
from test_toolbox_imagery import (
    _gdalinfo,
    _params,
    _read_raster_as_image,
    _write_dem,
    _write_rgb_tif,
)

import gis_processor.handlers.toolbox_imagery_process as imagery_module
from gis_processor.handlers.base import GdalRunner, HandlerError, JobContext
from gis_processor.handlers.toolbox_imagery import (
    ImageryClipParams,
    ImageryMosaicParams,
    ImageryNodataParams,
    ImageryTileParams,
    ToolboxImageryClipHandler,
    ToolboxImageryMosaicHandler,
    ToolboxImageryNodataHandler,
    ToolboxImageryTilesHandler,
    parse_imagery_clip_params,
    parse_imagery_mosaic_params,
    parse_imagery_nodata_params,
    parse_imagery_tile_params,
)
from gis_processor.models import Job

_BBOX = (116.0, 39.0, 117.0, 40.0)
# EPSG:4547（CGCS2000 / 3-degree Gauss-Kruger CM 114E）投影坐标范围（约 114.0E, 27.1N）。
_PROJECTED_4547_BOUNDS = (500000.0, 3000000.0, 532000.0, 3032000.0)
_TILE_RE = re.compile(r"^\d+/\d+/\d+\.(?:png|webp|jpg)$")


def _settings(tmp_path: Path, gdal_bin_dir: Path) -> Any:
    return make_settings(tmp_path, gdal_bin_dir=gdal_bin_dir)


def _run(
    handler: Any,
    job_type: str,
    settings: Any,
    params: dict[str, Any],
    *,
    job_id: int = 1,
) -> dict[str, Any]:
    repo = InMemoryRepository()
    storage = FakeStorage()
    event = threading.Event()
    job = Job(
        id=job_id,
        dataset_id=None,
        job_type=job_type,
        queue="heavy",
        params_json=dict(params),
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=None,
        settings=settings,
        repository=repo,
        storage=storage,
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress.append,
    )
    update = handler.run(ctx)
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
        "meta": meta,
        "result": ctx.result_json,
        "files": files,
        "output_dir": output_dir,
        "progress": progress,
    }


def _write_polygon(path: Path, ring: list[list[float]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "clip"},
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _tile_rgba(path: Path) -> np.ndarray:
    """读取瓦片为 ``HxWx4`` 的 RGBA 数组（PNG/WebP 保留 Alpha）。"""

    with Image.open(path) as image:
        return np.asarray(image.convert("RGBA"), dtype=np.uint8)


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------


def test_parse_new_imagery_params_defaults_and_aliases() -> None:
    assert parse_imagery_tile_params({}) == ImageryTileParams(
        min_zoom=0,
        max_zoom=16,
        image_format="png",
        output_package="directory",
        resampling="bilinear",
        tile_srid=3857,
        nodata_color="",
        nodata_tolerance=5,
    )
    tile = parse_imagery_tile_params(
        {
            "minZoom": "1",
            "maxZoom": "4",
            "format": "JPEG",
            "outputPackage": "ZIP",
            "resampling": "CUBIC",
        }
    )
    # 新字段带默认值：只传原有 5 个字段的构造结果仍应与解析结果相等。
    assert tile == ImageryTileParams(1, 4, "jpg", "zip", "cubic")
    assert parse_imagery_mosaic_params({}) == ImageryMosaicParams("geotiff", "bilinear", None)
    mosaic = parse_imagery_mosaic_params(
        {"outputFormat": "COG", "resampling": "average", "nodata": "-1.5"}
    )
    assert mosaic == ImageryMosaicParams("cog", "average", -1.5)
    clip = parse_imagery_clip_params({"clipGeoJsonPath": "inputs/clip.geojson"})
    assert clip == ImageryClipParams("inputs/clip.geojson", "geotiff", True)
    clip2 = parse_imagery_clip_params(
        {
            "clipGeoJsonPath": "inputs/clip.geojson",
            "outputFormat": "cog",
            "cropToCutline": "false",
        }
    )
    assert clip2 == ImageryClipParams("inputs/clip.geojson", "cog", False)
    nodata = parse_imagery_nodata_params({})
    assert nodata == ImageryNodataParams(0, 5, "geotiff", True)
    nodata2 = parse_imagery_nodata_params(
        {"nodataValue": "12", "tolerance": "0", "outputFormat": "cog", "addAlpha": "false"}
    )
    assert nodata2 == ImageryNodataParams(12, 0, "cog", False)


def test_parse_imagery_tile_params_accepts_v113_fields() -> None:
    assert parse_imagery_tile_params({"tileSrid": 4326}).tile_srid == 4326
    assert parse_imagery_tile_params({"tileSrid": "4326"}).tile_srid == 4326
    assert parse_imagery_tile_params({"tileSrid": "EPSG:4326"}).tile_srid == 4326
    assert parse_imagery_tile_params({"tileSrid": 3857}).tile_srid == 3857
    assert parse_imagery_tile_params({"tileSrid": "EPSG:3857"}).tile_srid == 3857

    white = parse_imagery_tile_params({"nodataColor": "#ffffff", "nodataTolerance": "12"})
    assert white.nodata_color == "#FFFFFF"
    assert white.nodata_tolerance == 12
    mixed = parse_imagery_tile_params({"nodataColor": "#aBcD01"})
    assert (mixed.nodata_color, mixed.nodata_tolerance) == ("#ABCD01", 5)
    for blank in ("", "   "):
        disabled = parse_imagery_tile_params({"nodataColor": blank})
        assert (disabled.nodata_color, disabled.nodata_tolerance) == ("", 5)
    assert parse_imagery_tile_params({"nodataTolerance": 0}).nodata_tolerance == 0
    assert parse_imagery_tile_params({"nodataTolerance": 50}).nodata_tolerance == 50

    snake = parse_imagery_tile_params(
        {"tile_srid": "EPSG:4326", "nodata_color": "#abcdef", "nodata_tolerance": "7"}
    )
    assert snake.tile_srid == 4326
    assert snake.nodata_color == "#ABCDEF"
    assert snake.nodata_tolerance == 7


def test_parse_imagery_tile_params_accepts_source_srid() -> None:
    assert parse_imagery_tile_params({}).source_srid is None
    assert parse_imagery_tile_params({"sourceSrid": None}).source_srid is None
    for blank in ("", "   "):
        assert parse_imagery_tile_params({"sourceSrid": blank}).source_srid is None
    assert parse_imagery_tile_params({"sourceSrid": 4547}).source_srid == 4547
    assert parse_imagery_tile_params({"sourceSrid": "4547"}).source_srid == 4547
    assert parse_imagery_tile_params({"sourceSrid": "EPSG:4547"}).source_srid == 4547
    assert parse_imagery_tile_params({"sourceSrid": "epsg: 4547"}).source_srid == 4547
    assert parse_imagery_tile_params({"source_srid": 2000}).source_srid == 2000
    assert parse_imagery_tile_params({"source_srid": 100000}).source_srid == 100000


@pytest.mark.parametrize(
    ("parser", "raw", "keyword"),
    [
        (parse_imagery_tile_params, {"minZoom": 6, "maxZoom": 5}, "不能大于"),
        (parse_imagery_tile_params, {"maxZoom": 23}, "maxZoom"),
        (parse_imagery_tile_params, {"format": "geotiff"}, "format"),
        (parse_imagery_tile_params, {"outputPackage": "file"}, "outputPackage"),
        (parse_imagery_tile_params, {"resampling": "lanczos"}, "resampling"),
        (parse_imagery_tile_params, {"tileSrid": 4490}, "tileSrid"),
        (parse_imagery_tile_params, {"tileSrid": "EPSG:4490"}, "tileSrid"),
        (parse_imagery_tile_params, {"tileSrid": "abc"}, "tileSrid"),
        (parse_imagery_tile_params, {"tileSrid": True}, "tileSrid"),
        (parse_imagery_tile_params, {"tileSrid": 0}, "tileSrid"),
        (parse_imagery_tile_params, {"nodataColor": "black"}, "nodataColor"),
        (parse_imagery_tile_params, {"nodataColor": "#000"}, "nodataColor"),
        (parse_imagery_tile_params, {"nodataColor": "#GGGGGG"}, "nodataColor"),
        (parse_imagery_tile_params, {"nodataColor": "#1234567"}, "nodataColor"),
        (parse_imagery_tile_params, {"nodataColor": 123}, "nodataColor"),
        (parse_imagery_tile_params, {"nodataTolerance": -1}, "nodataTolerance"),
        (parse_imagery_tile_params, {"nodataTolerance": 51}, "nodataTolerance"),
        (parse_imagery_tile_params, {"nodataTolerance": "x"}, "nodataTolerance"),
        (parse_imagery_tile_params, {"nodataTolerance": True}, "nodataTolerance"),
        (parse_imagery_tile_params, {"sourceSrid": 1999}, "sourceSrid"),
        (parse_imagery_tile_params, {"sourceSrid": 100001}, "sourceSrid"),
        (parse_imagery_tile_params, {"sourceSrid": "abc"}, "sourceSrid"),
        (parse_imagery_tile_params, {"sourceSrid": "EPSG:abc"}, "sourceSrid"),
        (parse_imagery_tile_params, {"sourceSrid": True}, "sourceSrid"),
        (parse_imagery_tile_params, {"sourceSrid": 4547.5}, "sourceSrid"),
        (parse_imagery_mosaic_params, {"outputFormat": "png"}, "outputFormat"),
        (parse_imagery_mosaic_params, {"nodata": "nan"}, "nodata"),
        (parse_imagery_clip_params, {}, "clipGeoJsonPath"),
        (parse_imagery_clip_params, {"clipGeoJsonPath": "  "}, "clipGeoJsonPath"),
        (parse_imagery_nodata_params, {"nodataValue": 256}, "nodataValue"),
        (parse_imagery_nodata_params, {"tolerance": 51}, "tolerance"),
        (parse_imagery_nodata_params, {"addAlpha": "maybe"}, "addAlpha"),
    ],
)
def test_parse_new_imagery_params_rejects_invalid(
    parser: Any, raw: dict[str, Any], keyword: str
) -> None:
    with pytest.raises(HandlerError, match=keyword):
        parser(raw)


@pytest.mark.parametrize("parser", [parse_imagery_tile_params])
def test_parse_new_imagery_params_requires_mapping(parser: Any) -> None:
    with pytest.raises(HandlerError, match="JSON 对象"):
        parser([("minZoom", 0)])  # type: ignore[arg-type]


# ----------------------------------------------------------------------
# 切片
# ----------------------------------------------------------------------


def test_imagery_tiles_directory_uses_new_tool_identity(
    gdal_bin_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imagery_module, "resolve_optional_tool", lambda ctx, name: None)
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(210, 120, 60))
    params = _params(
        data_dir,
        "outputs/imagery/tiles_dir",
        ["inputs/rgb.tif"],
        minZoom=1,
        maxZoom=1,
        format="png",
        outputPackage="directory",
    )
    result = _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    assert result["meta"]["toolType"] == "toolbox_imagery_tiles"
    summary = result["result"]["summary"]
    assert summary["operation"] == "tile"
    assert summary["outputPackage"] == "directory"
    assert summary["minZoom"] == 1 and summary["maxZoom"] == 1
    assert summary["engine"] == "gdalwarp"
    tile_files = [name for name in result["files"] if _TILE_RE.match(name)]
    assert tile_files and len(tile_files) == summary["tileCount"]
    assert "metadata.json" not in result["files"]
    assert result["result"]["srid"] == 3857
    assert summary["tileSrid"] == 3857
    assert summary["projection"] == "EPSG:3857"
    assert summary["merged"] is False
    assert summary["inputCount"] == 1
    assert summary["nodataApplied"] is False
    assert summary["nodataColor"] == ""
    assert summary["nodataTolerance"] == 5
    assert summary["sourceSrid"] == 4326
    assert summary["sourceCrsDetected"] is True
    assert summary["sourceSridOverridden"] is False
    assert result["result"]["tileSrid"] == 3857
    assert result["meta"]["tileSrid"] == 3857


def test_imagery_tiles_mbtiles_metadata_uses_new_generator(
    gdal_bin_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imagery_module, "resolve_optional_tool", lambda ctx, name: None)
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(210, 120, 60))
    params = _params(
        data_dir,
        "outputs/imagery/tiles_mb",
        ["inputs/rgb.tif"],
        minZoom=0,
        maxZoom=0,
        format="webp",
        outputPackage="mbtiles",
    )
    result = _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    assert result["files"] == ["tiles.mbtiles"]
    connection = sqlite3.connect(result["output_dir"] / "tiles.mbtiles")
    try:
        metadata = dict(connection.execute("SELECT name, value FROM metadata").fetchall())
    finally:
        connection.close()
    assert metadata["generator"] == "toolbox_imagery_tiles"
    assert "toolbox_imagery_tiles" in metadata["description"]
    assert metadata["scheme"] == "tms"
    assert result["result"]["summary"]["primaryFile"] == "tiles.mbtiles"


def test_imagery_tiles_merges_multiple_inputs_before_slicing(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "left.tif",
        bounds=(116.0, 39.0, 116.5, 40.0),
        color=(210, 120, 60),
    )
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "right.tif",
        bounds=(116.5, 39.0, 117.0, 40.0),
        color=(80, 160, 220),
    )
    params = _params(
        data_dir,
        "outputs/imagery/tiles_multi",
        ["inputs/left.tif", "inputs/right.tif"],
        minZoom=9,
        maxZoom=9,
        format="png",
        outputPackage="directory",
    )
    result = _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    summary = result["result"]["summary"]
    assert summary["inputCount"] == 2
    assert summary["merged"] is True
    assert summary["tileSrid"] == 3857
    assert summary["projection"] == "EPSG:3857"
    assert summary["nodataApplied"] is False
    assert result["result"]["tileSrid"] == 3857
    assert result["result"]["srid"] == 3857
    assert result["result"]["bbox"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=1e-6)
    assert result["meta"]["tileSrid"] == 3857

    # 并集 bbox (116..117, 39..40) 在 Web Mercator z=9 覆盖 x 420..422、y 193..195。
    expected_tiles = {
        f"9/{tile_x}/{tile_y}.png" for tile_x in range(420, 423) for tile_y in range(193, 196)
    }
    tile_files = {name for name in result["files"] if _TILE_RE.match(name)}
    assert tile_files == expected_tiles
    assert len(tile_files) == summary["tileCount"] == 9
    assert summary["tilesPerZoom"] == {"9": 9}
    assert summary["minZoom"] == 9 and summary["maxZoom"] == 9

    left = np.array([210, 120, 60], dtype=np.int16)
    right = np.array([80, 160, 220], dtype=np.int16)
    seen_left = seen_right = False
    opaque_columns: set[int] = set()
    for name in sorted(expected_tiles):
        _, x_text, _ = name.split("/")
        with Image.open(result["output_dir"] / name) as image:
            tile = np.asarray(image.convert("RGBA"), dtype=np.int16)
        opaque = tile[..., 3] >= 250
        if not opaque.any():
            continue
        opaque_columns.add(int(x_text))
        rgb = tile[..., :3][opaque]
        seen_left = seen_left or bool((np.abs(rgb - left) <= 8).all(axis=1).any())
        seen_right = seen_right or bool((np.abs(rgb - right) <= 8).all(axis=1).any())
    assert seen_left, "合并切片结果应保留左侧影像颜色 (210, 120, 60)"
    assert seen_right, "合并切片结果应保留右侧影像颜色 (80, 160, 220)"
    assert {421, 422} <= opaque_columns


def test_imagery_tiles_missing_crs_without_source_srid_is_rejected(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "nocrs.tif",
        bounds=_PROJECTED_4547_BOUNDS,
        epsg=None,
    )
    params = _params(
        data_dir,
        "outputs/imagery/tiles_nocrs",
        ["inputs/nocrs.tif"],
        minZoom=6,
        maxZoom=6,
    )
    with pytest.raises(HandlerError, match="缺少 CRS") as excinfo:
        _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    assert "sourceSrid" in str(excinfo.value)


def test_imagery_tiles_missing_geotransform_is_rejected_even_with_source_srid(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "nogt.tif",
        bounds=None,
        epsg=None,
    )
    params = _params(
        data_dir,
        "outputs/imagery/tiles_nogt",
        ["inputs/nogt.tif"],
        minZoom=6,
        maxZoom=6,
        sourceSrid=4547,
    )
    with pytest.raises(HandlerError, match="地理配准") as excinfo:
        _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    assert "geoTransform" in str(excinfo.value)


@pytest.mark.parametrize("tile_srid", [3857, 4326])
def test_imagery_tiles_missing_crs_uses_source_srid(
    gdal_bin_dir: Path,
    tmp_path: Path,
    tile_srid: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(imagery_module, "resolve_optional_tool", lambda ctx, name: None)
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    source = _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "nocrs_4547.tif",
        bounds=_PROJECTED_4547_BOUNDS,
        epsg=None,
        color=(210, 120, 60),
    )
    original_bytes = source.read_bytes()
    params = _params(
        data_dir,
        f"outputs/imagery/tiles_source_srid_{tile_srid}",
        ["inputs/nocrs_4547.tif"],
        minZoom=6,
        maxZoom=6,
        format="png",
        outputPackage="directory",
        tileSrid=tile_srid,
        sourceSrid=4547,
    )
    result = _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    summary = result["result"]["summary"]
    assert summary["sourceSrid"] == 4547
    assert summary["sourceCrsDetected"] is False
    assert summary["sourceSridOverridden"] is True
    assert summary["tileSrid"] == tile_srid
    assert summary["projection"] == f"EPSG:{tile_srid}"
    assert result["result"]["tileSrid"] == tile_srid
    assert result["result"]["srid"] == tile_srid
    tile_files = [name for name in result["files"] if _TILE_RE.match(name)]
    assert tile_files and len(tile_files) == summary["tileCount"]
    warnings = result["result"]["warnings"]
    assert any("缺少 CRS" in item and "4547" in item for item in warnings), warnings
    # 源文件不得被改写（仅在 scratch 下生成临时 VRT）。
    assert source.read_bytes() == original_bytes
    bbox = result["result"]["bbox"]
    assert 113.5 < bbox[0] < bbox[2] < 114.5
    assert 26.0 < bbox[1] < bbox[3] < 28.0


def test_imagery_tiles_source_srid_overrides_detected_crs(
    gdal_bin_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imagery_module, "resolve_optional_tool", lambda ctx, name: None)
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "wrong_crs.tif",
        bounds=_PROJECTED_4547_BOUNDS,
        epsg=4326,
    )
    params = _params(
        data_dir,
        "outputs/imagery/tiles_override_source_srid",
        ["inputs/wrong_crs.tif"],
        minZoom=6,
        maxZoom=6,
        format="png",
        outputPackage="directory",
        tileSrid=3857,
        sourceSrid=4547,
    )
    result = _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    summary = result["result"]["summary"]
    assert summary["sourceSrid"] == 4547
    assert summary["sourceCrsDetected"] is True
    assert summary["sourceSridOverridden"] is True
    warnings = result["result"]["warnings"]
    assert any("EPSG:4326" in item and "4547" in item for item in warnings), warnings
    bbox = result["result"]["bbox"]
    assert 113.5 < bbox[0] < bbox[2] < 114.5
    assert 26.0 < bbox[1] < bbox[3] < 28.0


def test_imagery_tiles_source_srid_mbtiles_metadata_consistent(
    gdal_bin_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imagery_module, "resolve_optional_tool", lambda ctx, name: None)
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "nocrs_4547.tif",
        bounds=_PROJECTED_4547_BOUNDS,
        epsg=None,
    )
    params = _params(
        data_dir,
        "outputs/imagery/tiles_source_srid_mb",
        ["inputs/nocrs_4547.tif"],
        minZoom=6,
        maxZoom=6,
        format="png",
        outputPackage="mbtiles",
        tileSrid=4326,
        sourceSrid="EPSG:4547",
    )
    result = _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    summary = result["result"]["summary"]
    connection = sqlite3.connect(result["output_dir"] / "tiles.mbtiles")
    try:
        metadata = dict(connection.execute("SELECT name, value FROM metadata").fetchall())
    finally:
        connection.close()
    assert summary["sourceSrid"] == 4547
    assert metadata["sourceSrid"] == str(summary["sourceSrid"]) == "4547"
    assert metadata["sourceCrsDetected"] == "false"
    assert metadata["sourceSridOverridden"] == "true"


def test_imagery_tiles_multi_input_partial_missing_crs_with_source_srid(
    gdal_bin_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(imagery_module, "resolve_optional_tool", lambda ctx, name: None)
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    left_color = (210, 120, 60)
    right_color = (80, 160, 220)
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "left.tif",
        bounds=(500000.0, 3000000.0, 516000.0, 3032000.0),
        epsg=4547,
        color=left_color,
    )
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "right.tif",
        bounds=(516000.0, 3000000.0, 532000.0, 3032000.0),
        epsg=None,
        color=right_color,
    )
    params = _params(
        data_dir,
        "outputs/imagery/tiles_multi_source_srid",
        ["inputs/left.tif", "inputs/right.tif"],
        minZoom=8,
        maxZoom=8,
        format="png",
        outputPackage="directory",
        tileSrid=4326,
        sourceSrid=4547,
    )
    result = _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    summary = result["result"]["summary"]
    assert summary["inputCount"] == 2
    assert summary["merged"] is True
    assert summary["sourceSrid"] == 4547
    assert summary["sourceCrsDetected"] is False
    assert summary["sourceSridOverridden"] is True
    warnings = result["result"]["warnings"]
    assert any("right.tif" in item and "补齐" in item for item in warnings), warnings
    assert not any("left.tif" in item and "补齐" in item for item in warnings), warnings
    tile_files = [name for name in result["files"] if _TILE_RE.match(name)]
    assert tile_files and len(tile_files) == summary["tileCount"]
    left = np.array(left_color, dtype=np.int16)
    right = np.array(right_color, dtype=np.int16)
    seen_left = seen_right = False
    for name in tile_files:
        with Image.open(result["output_dir"] / name) as image:
            tile = np.asarray(image.convert("RGBA"), dtype=np.int16)
        opaque = tile[..., 3] >= 250
        if not opaque.any():
            continue
        rgb = tile[..., :3][opaque]
        seen_left = seen_left or bool((np.abs(rgb - left) <= 16).all(axis=1).any())
        seen_right = seen_right or bool((np.abs(rgb - right) <= 16).all(axis=1).any())
    assert seen_left and seen_right


def test_imagery_tiles_geodetic_4326_uses_two_columns_per_zoom(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    quadrants = np.empty((64, 64, 3), dtype=np.uint8)
    quadrants[:32, :32] = (240, 40, 40)  # 西北
    quadrants[:32, 32:] = (40, 200, 40)  # 东北
    quadrants[32:, :32] = (40, 40, 220)  # 西南
    quadrants[32:, 32:] = (240, 200, 40)  # 东南
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "world.tif",
        bounds=(-179.0, -89.0, 179.0, 89.0),
        array=quadrants,
    )
    params = _params(
        data_dir,
        "outputs/imagery/tiles_4326",
        ["inputs/world.tif"],
        minZoom=2,
        maxZoom=2,
        format="png",
        outputPackage="directory",
        tileSrid=4326,
    )
    result = _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    # geodetic：z=2 为 2^(2+1)=8 列 × 2^2=4 行，y=0 在最北；每块跨度 180/2^2=45°。
    expected_tiles = {f"2/{tile_x}/{tile_y}.png" for tile_x in range(8) for tile_y in range(4)}
    tile_files = {name for name in result["files"] if _TILE_RE.match(name)}
    assert tile_files == expected_tiles
    summary = result["result"]["summary"]
    assert summary["tileCount"] == 32
    assert summary["tilesPerZoom"] == {"2": 32}
    assert summary["minZoom"] == 2 and summary["maxZoom"] == 2
    assert summary["projection"] == "EPSG:4326"
    assert summary["tileSrid"] == 4326
    assert summary["merged"] is False
    assert summary["inputCount"] == 1
    assert result["result"]["tileSrid"] == 4326
    assert result["result"]["srid"] == 4326
    assert result["result"]["bbox"] == pytest.approx([-179.0, -89.0, 179.0, 89.0], abs=1e-6)
    assert result["meta"]["tileSrid"] == 4326

    # 用四象限配色验证 geodetic 的行列方向：x 向东递增、y=0 在北。
    centers = {
        "2/3/1.png": (240, 40, 40),  # 西北
        "2/4/1.png": (40, 200, 40),  # 东北
        "2/3/2.png": (40, 40, 220),  # 西南
        "2/4/2.png": (240, 200, 40),  # 东南
    }
    for name, expected_rgb in centers.items():
        rgba = _tile_rgba(result["output_dir"] / name).astype(np.int16)
        center = rgba[128, 128]
        assert center[3] == 255, name
        assert np.abs(center[:3] - np.array(expected_rgb)).max() <= 4, name


def test_imagery_tiles_nodata_color_clears_border_only(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    array = _black_border_array()
    # 影像内部放一块不与边界连通的纯黑区域（避开源中心与边界）：nearblack 只应清理
    # 边界连通像素。
    array[11:15, 11:15, :] = 0
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "border.tif",
        bounds=(0.0, 0.0, 180.0, 90.0),
        array=array,
    )
    params = _params(
        data_dir,
        "outputs/imagery/tiles_nodata",
        ["inputs/border.tif"],
        minZoom=0,
        maxZoom=0,
        format="png",
        outputPackage="directory",
        tileSrid=4326,
        nodataColor="#000000",
        nodataTolerance=5,
    )
    result = _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    # geodetic z=0 为 2 列×1 行；bbox (0..180, 0..90) 只落在东侧 0/1/0。
    assert result["files"] == ["0/1/0.png"]
    summary = result["result"]["summary"]
    assert summary["tileSrid"] == 4326
    assert summary["projection"] == "EPSG:4326"
    assert summary["merged"] is False
    assert summary["inputCount"] == 1
    assert summary["nodataApplied"] is True
    assert summary["nodataColor"] == "#000000"
    assert summary["nodataTolerance"] == 5
    assert result["result"]["tileSrid"] == 4326
    assert result["result"]["srid"] == 4326

    rgba = _tile_rgba(result["output_dir"] / "0/1/0.png")
    assert rgba.shape == (256, 256, 4)
    # 与源左/上边框连通的近黑像素转为透明（角点与左上内缩点）。
    assert rgba[0, 0, 3] == 0
    assert rgba[3, 3, 3] == 0
    # 源范围（lat 0..90）之外的瓦片下半部分同样透明。
    assert rgba[200, 128, 3] == 0
    # 源中心 (200, 100, 50) 保持不透明且 RGB 不变。
    assert rgba[64, 128, 3] == 255
    assert tuple(int(value) for value in rgba[64, 128, :3]) == (200, 100, 50)
    # 内部同色黑块不透明、颜色不变，证明只清理边界连通区域。
    assert rgba[96, 192, 3] == 255
    assert tuple(int(value) for value in rgba[96, 192, :3]) == (0, 0, 0)


def test_imagery_tiles_nodata_color_jpg_flattens_to_black_with_warning(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "border.tif",
        bounds=(0.0, 0.0, 180.0, 90.0),
        array=_black_border_array(),
    )
    params = _params(
        data_dir,
        "outputs/imagery/tiles_nodata_jpg",
        ["inputs/border.tif"],
        minZoom=0,
        maxZoom=0,
        format="jpg",
        outputPackage="directory",
        tileSrid=4326,
        nodataColor="#000000",
        nodataTolerance=5,
    )
    result = _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)
    assert result["files"] == ["0/1/0.jpg"]
    summary = result["result"]["summary"]
    assert summary["nodataApplied"] is True
    assert summary["nodataColor"] == "#000000"
    assert summary["nodataTolerance"] == 5
    warnings = result["result"]["warnings"]
    assert any(
        ("透明" in item or "黑底" in item or "黑色背景" in item)
        and ("jpg" in item.lower() or "jpeg" in item.lower())
        for item in warnings
    ), warnings

    with Image.open(result["output_dir"] / "0/1/0.jpg") as image:
        rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    assert rgb.shape == (256, 256, 3)
    # 透明区域在 JPG 中合成到黑色背景；源内部保持原色。
    assert rgb[0, 0].max() <= 40
    center = rgb[64, 128]
    assert abs(int(center[0]) - 200) <= 25
    assert abs(int(center[1]) - 100) <= 25
    assert abs(int(center[2]) - 50) <= 25


@pytest.mark.parametrize(
    ("override", "keyword"),
    [
        ({"tileSrid": 4490}, "tileSrid"),
        ({"nodataColor": "black"}, "nodataColor"),
        ({"nodataTolerance": 51}, "nodataTolerance"),
    ],
)
def test_imagery_tiles_handler_rejects_invalid_v113_params(
    gdal_bin_dir: Path,
    tmp_path: Path,
    override: dict[str, Any],
    keyword: str,
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif")
    params = _params(
        data_dir,
        "outputs/imagery/tiles_invalid",
        ["inputs/rgb.tif"],
        **override,
    )
    with pytest.raises(HandlerError, match=keyword):
        _run(ToolboxImageryTilesHandler(), "toolbox_imagery_tiles", settings, params)


# ----------------------------------------------------------------------
# 镶嵌
# ----------------------------------------------------------------------


def test_imagery_mosaic_cog_merges_two_rasters(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "left.tif",
        bounds=(116.0, 39.0, 116.5, 40.0),
        color=(210, 120, 60),
    )
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "right.tif",
        bounds=(116.5, 39.0, 117.0, 40.0),
        color=(80, 160, 220),
    )
    params = _params(
        data_dir,
        "outputs/imagery/mosaic_cog",
        ["inputs/left.tif", "inputs/right.tif"],
        outputFormat="cog",
        resampling="bilinear",
        nodata=0,
    )
    result = _run(ToolboxImageryMosaicHandler(), "toolbox_imagery_mosaic", settings, params)
    assert result["files"] == ["mosaic.tif"]
    summary = result["result"]["summary"]
    assert summary["operation"] == "mosaic"
    assert summary["outputFormat"] == "cog"
    assert summary["inputCount"] == 2 and summary["mosaicked"] is True
    assert summary["nodata"] == 0
    assert summary["width"] == 128 and summary["height"] == 64
    assert result["result"]["bbox"] == pytest.approx(list(_BBOX), abs=1e-6)
    assert result["result"]["srid"] == 4326
    info = _gdalinfo(gdal_bin_dir, result["output_dir"] / "mosaic.tif")
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"
    assert info["bands"][0]["noDataValue"] == 0


# ----------------------------------------------------------------------
# 裁剪
# ----------------------------------------------------------------------


def test_imagery_clip_geotiff_crops_to_polygon_and_keeps_alpha(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(210, 120, 60))
    _write_polygon(
        data_dir / "inputs" / "clip.geojson",
        [
            [116.2, 39.2],
            [116.8, 39.2],
            [116.2, 39.8],
            [116.2, 39.2],
        ],
    )
    params = _params(
        data_dir,
        "outputs/imagery/clip_geotiff",
        ["inputs/rgb.tif"],
        clipGeoJsonPath="inputs/clip.geojson",
        outputFormat="geotiff",
    )
    result = _run(ToolboxImageryClipHandler(), "toolbox_imagery_clip", settings, params)
    assert result["files"] == ["clip.tif"]
    summary = result["result"]["summary"]
    assert summary["operation"] == "clip"
    assert summary["cropToCutline"] is True
    assert summary["clipFeatureCount"] == 1
    assert result["result"]["bbox"] == pytest.approx([116.2, 39.2, 116.8, 39.8], abs=0.01)
    assert any("Alpha" in item for item in result["result"]["warnings"])
    image = _read_raster_as_image(gdal_bin_dir, result["output_dir"] / "clip.tif", tmp_path, "clip")
    rgba = image.convert("RGBA")
    # 三角形右上角位于裁剪面之外；左下方区域位于裁剪面内。
    assert rgba.getpixel((rgba.width - 1, 0))[3] == 0
    assert rgba.getpixel((1, rgba.height - 2))[3] == 255


def test_imagery_clip_cog_can_keep_full_extent(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(210, 120, 60))
    _write_polygon(
        data_dir / "inputs" / "clip.geojson",
        [
            [116.2, 39.2],
            [116.8, 39.2],
            [116.2, 39.8],
            [116.2, 39.2],
        ],
    )
    params = _params(
        data_dir,
        "outputs/imagery/clip_cog",
        ["inputs/rgb.tif"],
        clipGeoJsonPath="inputs/clip.geojson",
        outputFormat="cog",
        cropToCutline=False,
    )
    result = _run(ToolboxImageryClipHandler(), "toolbox_imagery_clip", settings, params)
    summary = result["result"]["summary"]
    assert summary["outputFormat"] == "cog" and summary["cropToCutline"] is False
    assert result["result"]["bbox"] == pytest.approx(list(_BBOX), abs=1e-6)
    info = _gdalinfo(gdal_bin_dir, result["output_dir"] / "clip.tif")
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"


def test_imagery_clip_rejects_unsafe_clip_path(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif")
    params = _params(
        data_dir,
        "outputs/imagery/clip_unsafe",
        ["inputs/rgb.tif"],
        clipGeoJsonPath="../outside.geojson",
    )
    with pytest.raises(HandlerError, match=r"上级跳转|不能为空|不存在"):
        _run(ToolboxImageryClipHandler(), "toolbox_imagery_clip", settings, params)


# ----------------------------------------------------------------------
# 去黑边
# ----------------------------------------------------------------------


def _black_border_array() -> np.ndarray:
    array = np.full((16, 16, 3), (200, 100, 50), dtype=np.uint8)
    array[0, :, :] = 5
    array[:, 0, :] = 0
    array[1, 1, :] = 3
    return array


def test_imagery_nodata_add_alpha_clears_border(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "border.tif",
        array=_black_border_array(),
    )
    params = _params(
        data_dir,
        "outputs/imagery/nodata_alpha",
        ["inputs/border.tif"],
        nodataValue=0,
        tolerance=5,
        outputFormat="geotiff",
        addAlpha=True,
    )
    result = _run(ToolboxImageryNodataHandler(), "toolbox_imagery_nodata", settings, params)
    assert result["files"] == ["nodata.tif"]
    summary = result["result"]["summary"]
    assert summary["alphaBand"] is True and summary["alphaBandAdded"] is True
    assert summary["cleanedPixels"] > 0
    assert summary["nodataValue"] == 0 and summary["tolerance"] == 5
    image = _read_raster_as_image(
        gdal_bin_dir, result["output_dir"] / "nodata.tif", tmp_path, "nodata_alpha"
    ).convert("RGBA")
    assert image.getpixel((0, 0))[3] == 0
    assert image.getpixel((8, 8))[3] == 255
    assert image.getpixel((8, 8))[:3] == (200, 100, 50)


def test_imagery_nodata_without_alpha_normalises_border_to_black(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(
        gdal_bin_dir,
        data_dir / "inputs" / "border.tif",
        array=_black_border_array(),
    )
    params = _params(
        data_dir,
        "outputs/imagery/nodata_rgb",
        ["inputs/border.tif"],
        nodataValue=0,
        tolerance=5,
        outputFormat="geotiff",
        addAlpha=False,
    )
    result = _run(ToolboxImageryNodataHandler(), "toolbox_imagery_nodata", settings, params)
    summary = result["result"]["summary"]
    assert summary["addAlpha"] is False
    assert summary["alphaBand"] is False and summary["alphaBandAdded"] is False
    assert summary["cleanedPixels"] > 0
    assert any("addAlpha=false" in item for item in result["result"]["warnings"])
    image = _read_raster_as_image(
        gdal_bin_dir, result["output_dir"] / "nodata.tif", tmp_path, "nodata_rgb"
    )
    assert image.mode == "RGB"
    assert image.getpixel((0, 0)) == (0, 0, 0)
    assert image.getpixel((8, 8)) == (200, 100, 50)


def test_imagery_nodata_rejects_non_byte_or_non_rgb(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    array = np.full((8, 8), 100, dtype=np.uint16)
    _write_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif", array.astype(float))
    params = _params(
        data_dir,
        "outputs/imagery/nodata_invalid",
        ["inputs/dem.tif"],
        nodataValue=0,
        tolerance=5,
    )
    with pytest.raises(HandlerError, match="8-bit RGB/RGBA"):
        _run(ToolboxImageryNodataHandler(), "toolbox_imagery_nodata", settings, params)


def test_imagery_mosaic_rejects_invalid_nodata_for_output_type(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(10, 20, 30))
    params = _params(
        data_dir,
        "outputs/imagery/mosaic_bad_nodata",
        ["inputs/rgb.tif"],
        outputFormat="geotiff",
        nodata=-9999,
    )
    with pytest.raises(HandlerError, match="超出输出数据类型 Byte"):
        _run(ToolboxImageryMosaicHandler(), "toolbox_imagery_mosaic", settings, params)
