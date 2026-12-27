"""数据工坊矢量/栅格/地形单职责算子测试（真实 GDAL 端到端 + 参数校验）。"""

from __future__ import annotations

import json
import threading
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from support import (
    FakeStorage,
    InMemoryRepository,
    make_settings,
    run_gdal_tool,
    write_geojson,
)
from test_toolbox_format_reproject import _layer_srid, _ogrinfo
from test_toolbox_imagery import (
    _gdalinfo,
    _params,
    _write_dem,
    _write_rgb_tif,
)

from gis_processor.handlers.base import GdalRunner, HandlerError, JobContext
from gis_processor.handlers.toolbox_dem_contour import (
    ToolboxDemContourHandler,
    parse_dem_contour_params,
)
from gis_processor.handlers.toolbox_format_reproject import (
    ToolboxFormatConvertHandler,
    ToolboxReprojectHandler,
    build_raster_warp_command,
    parse_format_convert_params,
    parse_reproject_single_params,
)
from gis_processor.handlers.toolbox_terrain_mosaic import (
    ToolboxTerrainMosaicHandler,
    parse_terrain_mosaic_params,
)
from gis_processor.handlers.toolbox_vector_simplify import (
    ToolboxVectorSimplifyHandler,
    build_simplify_command,
    parse_vector_simplify_params,
)
from gis_processor.models import Job

_BBOX = (116.0, 39.0, 117.0, 40.0)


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


def _line_collection(*, zigzag: bool = False) -> dict[str, Any]:
    coordinates = (
        [
            [116.0, 39.0],
            [116.1, 39.05],
            [116.2, 39.0],
            [116.3, 39.05],
            [116.4, 39.0],
        ]
        if zigzag
        else [[116.0, 39.0], [116.4, 39.0]]
    )
    return {
        "type": "FeatureCollection",
        "name": "lines",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "line-a", "value": 7},
                "geometry": {"type": "LineString", "coordinates": coordinates},
            }
        ],
    }


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------


def test_parse_vector_raster_new_params() -> None:
    mosaic = parse_terrain_mosaic_params({})
    assert mosaic.resampling == "bilinear" and mosaic.nodata == -9999.0
    mosaic2 = parse_terrain_mosaic_params({"resampling": "CUBIC", "nodata": "0"})
    assert mosaic2.resampling == "cubic" and mosaic2.nodata == 0.0
    contour = parse_dem_contour_params({})
    assert contour.interval == 50.0
    assert contour.elevation_field == "elevation" and contour.output_format == "gpkg"
    contour2 = parse_dem_contour_params(
        {"interval": "2.5", "elevationField": "height_m", "outputFormat": "SHP"}
    )
    assert contour2.interval == 2.5
    assert contour2.elevation_field == "height_m" and contour2.output_format == "shp"
    simplify = parse_vector_simplify_params({})
    assert simplify.tolerance == 0.0001
    assert simplify.preserve_topology is True and simplify.output_format == "gpkg"
    simplify2 = parse_vector_simplify_params(
        {"tolerance": "2", "preserveTopology": "false", "outputFormat": "geojson"}
    )
    assert simplify2.tolerance == 2.0
    assert simplify2.preserve_topology is False and simplify2.output_format == "geojson"
    reproject = parse_reproject_single_params({})
    assert reproject.target_srid == 4490 and reproject.source_srid is None
    assert reproject.resampling == "bilinear"
    reproject2 = parse_reproject_single_params(
        {"targetSrid": "3857", "sourceSrid": "4326", "resampling": "nearest"}
    )
    assert reproject2.target_srid == 3857 and reproject2.source_srid == 4326
    assert reproject2.resampling == "nearest"
    convert = parse_format_convert_params({})
    assert convert.data_kind == "vector" and convert.target_format == "gpkg"
    assert convert.target_srid is None and convert.encoding == "UTF-8"
    convert2 = parse_format_convert_params(
        {"dataKind": "raster", "targetFormat": "COG", "encoding": "gbk"}
    )
    assert convert2.data_kind == "raster" and convert2.target_format == "cog"
    assert convert2.encoding == "GBK" and convert2.target_srid is None


@pytest.mark.parametrize(
    ("parser", "raw", "keyword"),
    [
        (parse_terrain_mosaic_params, {"resampling": "lanczos"}, "resampling"),
        (parse_terrain_mosaic_params, {"nodata": "nan"}, "nodata"),
        (parse_dem_contour_params, {"interval": 0}, "interval"),
        (parse_dem_contour_params, {"interval": -1}, "interval"),
        (parse_dem_contour_params, {"elevationField": "bad field"}, "elevationField"),
        (parse_dem_contour_params, {"elevationField": "1abc"}, "elevationField"),
        (parse_dem_contour_params, {"outputFormat": "kml"}, "outputFormat"),
        (parse_vector_simplify_params, {"tolerance": 0}, "tolerance"),
        (parse_vector_simplify_params, {"preserveTopology": "maybe"}, "preserveTopology"),
        (parse_vector_simplify_params, {"outputFormat": "kml"}, "outputFormat"),
        (parse_reproject_single_params, {"targetSrid": 1999}, "targetSrid"),
        (parse_reproject_single_params, {"sourceSrid": 100001}, "sourceSrid"),
        (parse_reproject_single_params, {"resampling": "lanczos"}, "resampling"),
        (
            parse_format_convert_params,
            {"dataKind": "vector", "targetFormat": "cog"},
            "targetFormat",
        ),
        (
            parse_format_convert_params,
            {"dataKind": "raster", "targetFormat": "shp"},
            "targetFormat",
        ),
        (parse_format_convert_params, {"dataKind": "terrain"}, "dataKind"),
    ],
)
def test_parse_vector_raster_new_params_reject_invalid(
    parser: Any, raw: dict[str, Any], keyword: str
) -> None:
    with pytest.raises(HandlerError, match=keyword):
        parser(raw)


def test_command_builders_support_format_only_and_resampling() -> None:
    warp = build_raster_warp_command(
        source=Path("in.tif"),
        output=Path("out.tif"),
        output_format="GTiff",
        target_srid=None,
        source_srid=None,
        create_options=("TILED=YES",),
    )
    assert "-t_srs" not in warp and "-r" not in warp
    assert warp[:3] == ["gdalwarp", "-overwrite", "-of"]
    reproject = build_raster_warp_command(
        source=Path("in.tif"),
        output=Path("out.tif"),
        output_format="GTiff",
        target_srid=3857,
        source_srid=4326,
        resampling="near",
    )
    assert reproject[reproject.index("-t_srs") + 1] == "EPSG:3857"
    assert reproject[reproject.index("-r") + 1] == "near"
    # 简化命令：保留拓扑走 SQLite 方言，非保留拓扑走 ogr2ogr -simplify。
    from gis_processor.handlers.toolbox_vector_common import LayerInfo
    from gis_processor.handlers.toolbox_vector_simplify import SimplifyLayerPlan

    layer = LayerInfo(
        name="parcels",
        feature_count=1,
        has_geometry=True,
        extent=None,
        has_crs=True,
        srid=4326,
        geometry_field="geom",
        geometry_type="Polygon",
    )
    plan = SimplifyLayerPlan(layer, "out.gpkg", "parcels", False)
    topo = build_simplify_command(
        source=Path("in.gpkg"),
        plan=plan,
        output_path=Path("out.gpkg"),
        driver="GPKG",
        tolerance=0.5,
        preserve_topology=True,
    )
    assert topo[topo.index("-dialect") + 1] == "SQLITE"
    assert "ST_SimplifyPreserveTopology(geom, 0.5)" in topo[topo.index("-sql") + 1]
    assert topo[topo.index("-nlt") + 1] == "POLYGON"
    simple = build_simplify_command(
        source=Path("in.gpkg"),
        plan=plan,
        output_path=Path("out.gpkg"),
        driver="GPKG",
        tolerance=0.5,
        preserve_topology=False,
    )
    assert "-dialect" not in simple
    assert simple[simple.index("-simplify") + 1] == "0.5"


# ----------------------------------------------------------------------
# 地形镶嵌
# ----------------------------------------------------------------------


def test_terrain_mosaic_merges_two_dems(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    left = np.full((32, 16), 10.0, dtype=np.float32)
    right = np.full((32, 16), 20.0, dtype=np.float32)
    _write_dem(
        gdal_bin_dir,
        data_dir / "inputs" / "left.tif",
        left,
        bounds=(116.0, 39.0, 116.5, 40.0),
    )
    _write_dem(
        gdal_bin_dir,
        data_dir / "inputs" / "right.tif",
        right,
        bounds=(116.5, 39.0, 117.0, 40.0),
    )
    params = _params(
        data_dir,
        "outputs/terrain/mosaic",
        ["inputs/left.tif", "inputs/right.tif"],
        resampling="bilinear",
        nodata=-9999,
    )
    result = _run(ToolboxTerrainMosaicHandler(), "toolbox_terrain_mosaic", settings, params)
    assert result["files"] == ["terrain_mosaic.tif"]
    summary = result["result"]["summary"]
    assert summary["operation"] == "mosaic"
    assert summary["inputCount"] == 2 and summary["mosaicked"] is True
    assert summary["nodata"] == -9999.0
    assert summary["width"] == 32 and summary["height"] == 32
    assert result["result"]["bbox"] == pytest.approx(list(_BBOX), abs=1e-6)
    assert result["result"]["srid"] == 4326
    info = _gdalinfo(gdal_bin_dir, result["output_dir"] / "terrain_mosaic.tif")
    assert info["bands"][0]["noDataValue"] == -9999.0


# ----------------------------------------------------------------------
# DEM 等高线
# ----------------------------------------------------------------------


def _write_contour_dem(gdal_bin_dir: Path, path: Path) -> Path:
    values = np.linspace(0.0, 100.0, 32 * 32, dtype=np.float32).reshape(32, 32)
    return _write_dem(gdal_bin_dir, path, values, bounds=_BBOX)


def test_dem_contour_gpkg_and_flat_dem_error(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_contour_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif")
    params = _params(
        data_dir,
        "outputs/vector/contours_gpkg",
        ["inputs/dem.tif"],
        interval=25,
        elevationField="height_m",
        outputFormat="gpkg",
    )
    result = _run(ToolboxDemContourHandler(), "toolbox_dem_contour", settings, params)
    assert result["files"] == ["contours.gpkg"]
    summary = result["result"]["summary"]
    assert summary["operation"] == "contour"
    assert summary["interval"] == 25.0 and summary["elevationField"] == "height_m"
    assert summary["outputFormat"] == "gpkg"
    assert summary["featureCount"] > 0
    assert result["result"]["srid"] == 4326
    bbox = result["result"]["bbox"]
    assert bbox[0] >= _BBOX[0] - 1e-3 and bbox[2] <= _BBOX[2] + 1e-3
    assert bbox[1] >= _BBOX[1] - 1e-3 and bbox[3] <= _BBOX[3] + 1e-3
    assert bbox[3] - bbox[1] > 0.5 and bbox[2] - bbox[0] > 0.8
    info = _ogrinfo(gdal_bin_dir, result["output_dir"] / "contours.gpkg")
    assert info["layers"][0]["featureCount"] == summary["featureCount"]
    assert _layer_srid(info["layers"][0]) == 4326
    field_names = {field["name"] for field in info["layers"][0]["fields"]}
    assert "height_m" in field_names

    flat = np.full((16, 16), 5.0, dtype=np.float32)
    _write_dem(gdal_bin_dir, data_dir / "inputs" / "flat.tif", flat, bounds=_BBOX)
    flat_params = _params(
        data_dir,
        "outputs/vector/contours_flat",
        ["inputs/flat.tif"],
        interval=50,
    )
    with pytest.raises(HandlerError, match="未生成任何等高线"):
        _run(ToolboxDemContourHandler(), "toolbox_dem_contour", settings, flat_params)


def test_dem_contour_geojson_and_shapefile_bundle(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_contour_dem(gdal_bin_dir, data_dir / "inputs" / "dem.tif")
    geo_params = _params(
        data_dir,
        "outputs/vector/contours_geojson",
        ["inputs/dem.tif"],
        outputFormat="geojson",
    )
    geo = _run(ToolboxDemContourHandler(), "toolbox_dem_contour", settings, geo_params)
    assert geo["files"] == ["contours.geojson"]
    assert geo["result"]["srid"] == 4326
    geo_info = _ogrinfo(gdal_bin_dir, geo["output_dir"] / "contours.geojson")
    assert geo_info["layers"][0]["featureCount"] > 0
    assert _layer_srid(geo_info["layers"][0]) == 4326

    shp_params = _params(
        data_dir,
        "outputs/vector/contours_shp",
        ["inputs/dem.tif"],
        outputFormat="shp",
    )
    shp = _run(ToolboxDemContourHandler(), "toolbox_dem_contour", settings, shp_params)
    assert "contours.shp" in shp["files"] and "contours.zip" in shp["files"]
    assert shp["result"]["summary"]["primaryFile"] == "contours.zip"
    with zipfile.ZipFile(shp["output_dir"] / "contours.zip") as archive:
        names = archive.namelist()
    for suffix in (".shp", ".shx", ".dbf"):
        assert f"contours{suffix}" in names
    shp_info = _ogrinfo(gdal_bin_dir, shp["output_dir"] / "contours.shp")
    assert shp_info["layers"][0]["featureCount"] > 0
    assert _layer_srid(shp_info["layers"][0]) == 4326


# ----------------------------------------------------------------------
# 矢量抽稀
# ----------------------------------------------------------------------


def _line_coordinates(info: dict[str, Any], layer_index: int = 0) -> list[list[float]]:
    feature = info["layers"][layer_index]["features"][0]
    return feature["geometry"]["coordinates"]


@pytest.mark.parametrize("preserve_topology", [True, False])
def test_vector_simplify_gpkg_preserves_attributes(
    gdal_bin_dir: Path, tmp_path: Path, preserve_topology: bool
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    write_geojson(data_dir / "inputs" / "line.geojson", _line_collection(zigzag=True))
    params = _params(
        data_dir,
        f"outputs/vector/simplify_{preserve_topology}",
        ["inputs/line.geojson"],
        tolerance=0.2,
        preserveTopology=preserve_topology,
        outputFormat="gpkg",
    )
    result = _run(ToolboxVectorSimplifyHandler(), "toolbox_vector_simplify", settings, params)
    assert result["files"] == ["line.gpkg"]
    summary = result["result"]["summary"]
    assert summary["featureCount"] == 1
    assert summary["tolerance"] == 0.2
    assert summary["preserveTopology"] is preserve_topology
    assert result["result"]["srid"] == 4326
    info = _ogrinfo(gdal_bin_dir, result["output_dir"] / "line.gpkg", features=True)
    layer = info["layers"][0]
    assert layer["featureCount"] == 1
    coordinates = _line_coordinates(info)
    assert len(coordinates) < 5
    properties = layer["features"][0]["properties"]
    assert properties["name"] == "line-a" and properties["value"] == 7
    assert _layer_srid(layer) == 4326
    assert result["result"]["bbox"] == pytest.approx([116.0, 39.0, 116.4, 39.0], abs=0.02)


def test_vector_simplify_shapefile_bundle_and_geojson(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    write_geojson(data_dir / "inputs" / "line.geojson", _line_collection(zigzag=True))
    shp_params = _params(
        data_dir,
        "outputs/vector/simplify_shp",
        ["inputs/line.geojson"],
        outputFormat="shp",
        tolerance=0.2,
    )
    shp = _run(ToolboxVectorSimplifyHandler(), "toolbox_vector_simplify", settings, shp_params)
    assert "line.shp" in shp["files"] and "line.zip" in shp["files"]
    assert shp["result"]["summary"]["primaryFile"] == "line.zip"
    with zipfile.ZipFile(shp["output_dir"] / "line.zip") as archive:
        names = archive.namelist()
    for suffix in (".shp", ".shx", ".dbf", ".prj"):
        assert f"line{suffix}" in names
    shp_info = _ogrinfo(gdal_bin_dir, shp["output_dir"] / "line.shp", features=True)
    assert _layer_srid(shp_info["layers"][0]) == 4326
    assert len(_line_coordinates(shp_info)) < 5

    geo_params = _params(
        data_dir,
        "outputs/vector/simplify_geojson",
        ["inputs/line.geojson"],
        outputFormat="geojson",
        tolerance=0.2,
    )
    geo = _run(ToolboxVectorSimplifyHandler(), "toolbox_vector_simplify", settings, geo_params)
    assert geo["files"] == ["line.geojson"]
    geo_info = _ogrinfo(gdal_bin_dir, geo["output_dir"] / "line.geojson", features=True)
    assert _layer_srid(geo_info["layers"][0]) == 4326
    assert len(_line_coordinates(geo_info)) < 5


def test_vector_simplify_gpkg_multilayer_preserved(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    inputs = data_dir / "inputs"
    write_geojson(inputs / "line.geojson", _line_collection(zigzag=True))
    polygon = {
        "type": "FeatureCollection",
        "name": "parcels",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "poly-a"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [116.0, 39.0],
                            [116.4, 39.0],
                            [116.4, 39.2],
                            [116.0, 39.2],
                            [116.0, 39.0],
                        ]
                    ],
                },
            }
        ],
    }
    write_geojson(inputs / "parcels.geojson", polygon)
    multi = inputs / "multi.gpkg"
    run_gdal_tool(
        gdal_bin_dir,
        ["ogr2ogr", "-f", "GPKG", str(multi), str(inputs / "line.geojson"), "-nln", "lines"],
    )
    run_gdal_tool(
        gdal_bin_dir,
        [
            "ogr2ogr",
            "-f",
            "GPKG",
            "-update",
            "-append",
            str(multi),
            str(inputs / "parcels.geojson"),
            "-nln",
            "parcels",
        ],
    )
    (inputs / "line.geojson").unlink()
    (inputs / "parcels.geojson").unlink()
    params = _params(
        data_dir,
        "outputs/vector/simplify_multi",
        ["inputs/multi.gpkg"],
        outputFormat="gpkg",
        tolerance=0.05,
    )
    result = _run(ToolboxVectorSimplifyHandler(), "toolbox_vector_simplify", settings, params)
    assert result["files"] == ["multi.gpkg"]
    info = _ogrinfo(gdal_bin_dir, result["output_dir"] / "multi.gpkg")
    assert sorted(layer["name"] for layer in info["layers"]) == ["lines", "parcels"]
    assert all(layer["featureCount"] == 1 for layer in info["layers"])


def test_vector_simplify_rejects_zero_tolerance(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    write_geojson(data_dir / "inputs" / "line.geojson", _line_collection())
    params = _params(data_dir, "outputs/vector/simplify_bad", ["inputs/line.geojson"], tolerance=0)
    with pytest.raises(HandlerError, match="tolerance"):
        _run(ToolboxVectorSimplifyHandler(), "toolbox_vector_simplify", settings, params)


# ----------------------------------------------------------------------
# 重投影 / 格式转换
# ----------------------------------------------------------------------


def test_reproject_vector_and_remainder_dataset_categories(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    write_geojson(data_dir / "inputs" / "line.geojson", _line_collection())
    params = _params(
        data_dir,
        "outputs/vector/reproject",
        ["inputs/line.geojson"],
        targetSrid=3857,
        targetCrsName="WGS 84 / Pseudo-Mercator",
    )
    result = _run(ToolboxReprojectHandler(), "toolbox_reproject", settings, params)
    assert result["files"] == ["line.gpkg"]
    summary = result["result"]["summary"]
    assert summary["targetSrid"] == 3857
    assert summary["targetCrsName"] == "WGS 84 / Pseudo-Mercator"
    assert summary["reprojected"] is True
    assert summary["targetFormat"] == "gpkg"
    assert summary["resampling"] == "bilinear"
    assert result["result"]["srid"] == 3857
    assert result["result"]["bbox"] == pytest.approx([116.0, 39.0, 116.4, 39.0], abs=1e-2)
    info = _ogrinfo(gdal_bin_dir, result["output_dir"] / "line.gpkg", features=True)
    assert _layer_srid(info["layers"][0]) == 3857
    assert info["layers"][0]["featureCount"] == 1


def test_reproject_raster_uses_resampling_and_reports_srid(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(100, 150, 200))
    params = _params(
        data_dir,
        "outputs/imagery/reproject",
        ["inputs/rgb.tif"],
        targetSrid=3857,
        resampling="nearest",
    )
    result = _run(ToolboxReprojectHandler(), "toolbox_reproject", settings, params)
    assert result["files"] == ["rgb.tif"]
    summary = result["result"]["summary"]
    assert summary["dataKind"] == "raster"
    assert summary["targetFormat"] == "geotiff"
    assert summary["targetSrid"] == 3857 and summary["reprojected"] is True
    assert summary["resampling"] == "nearest"
    assert result["result"]["srid"] == 3857
    info = _gdalinfo(gdal_bin_dir, result["output_dir"] / "rgb.tif")
    assert info["stac"]["proj:epsg"] == 3857


def test_reproject_rejects_mixed_vector_and_raster(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    write_geojson(data_dir / "inputs" / "line.geojson", _line_collection())
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif")
    params = _params(
        data_dir,
        "outputs/vector/reproject_mixed",
        ["inputs"],
        targetSrid=3857,
    )
    with pytest.raises(HandlerError, match="同时包含矢量与栅格"):
        _run(ToolboxReprojectHandler(), "toolbox_reproject", settings, params)


def test_format_convert_vector_to_kml_without_reprojecting_srid_param(
    gdal_bin_dir: Path, tmp_path: Path
) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    write_geojson(data_dir / "inputs" / "line.geojson", _line_collection())
    params = _params(
        data_dir,
        "outputs/vector/convert_kml",
        ["inputs/line.geojson"],
        dataKind="vector",
        targetFormat="kml",
    )
    result = _run(ToolboxFormatConvertHandler(), "toolbox_format_convert", settings, params)
    assert result["files"] == ["line.kml"]
    summary = result["result"]["summary"]
    assert summary["targetFormat"] == "kml"
    assert summary["targetSrid"] is None and summary["reprojected"] is False
    assert result["result"]["srid"] == 4326
    assert any("KML 固定以 WGS84" in item for item in result["result"]["warnings"])
    info = _ogrinfo(gdal_bin_dir, result["output_dir"] / "line.kml")
    assert _layer_srid(info["layers"][0]) == 4326


def test_format_convert_raster_to_cog_keeps_source_srid(gdal_bin_dir: Path, tmp_path: Path) -> None:
    settings = _settings(tmp_path, gdal_bin_dir)
    data_dir = tmp_path / "data"
    _write_rgb_tif(gdal_bin_dir, data_dir / "inputs" / "rgb.tif", color=(100, 150, 200))
    params = _params(
        data_dir,
        "outputs/imagery/convert_cog",
        ["inputs/rgb.tif"],
        dataKind="raster",
        targetFormat="cog",
        encoding="GBK",
    )
    result = _run(ToolboxFormatConvertHandler(), "toolbox_format_convert", settings, params)
    assert result["files"] == ["rgb.tif"]
    summary = result["result"]["summary"]
    assert summary["dataKind"] == "raster"
    assert summary["targetFormat"] == "cog"
    assert summary["targetSrid"] is None and summary["reprojected"] is False
    assert result["result"]["srid"] == 4326
    assert any("encoding" in item for item in result["result"]["warnings"])
    info = _gdalinfo(gdal_bin_dir, result["output_dir"] / "rgb.tif")
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"
    assert info["stac"]["proj:epsg"] == 4326
