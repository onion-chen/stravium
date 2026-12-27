"""数据工坊单职责影像算子测试：参数校验 + 真实 GDAL 端到端。

覆盖 ``toolbox_imagery_tiles``、``toolbox_imagery_mosaic``、``toolbox_imagery_clip`` 与
``toolbox_imagery_nodata``；旧复合算子回归仍在 ``test_toolbox_imagery.py``。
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


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------


def test_parse_new_imagery_params_defaults_and_aliases() -> None:
    assert parse_imagery_tile_params({}) == ImageryTileParams(0, 16, "png", "directory", "bilinear")
    tile = parse_imagery_tile_params(
        {
            "minZoom": "1",
            "maxZoom": "4",
            "format": "JPEG",
            "outputPackage": "ZIP",
            "resampling": "CUBIC",
        }
    )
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


@pytest.mark.parametrize(
    ("parser", "raw", "keyword"),
    [
        (parse_imagery_tile_params, {"minZoom": 6, "maxZoom": 5}, "不能大于"),
        (parse_imagery_tile_params, {"maxZoom": 23}, "maxZoom"),
        (parse_imagery_tile_params, {"format": "geotiff"}, "format"),
        (parse_imagery_tile_params, {"outputPackage": "file"}, "outputPackage"),
        (parse_imagery_tile_params, {"resampling": "lanczos"}, "resampling"),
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
