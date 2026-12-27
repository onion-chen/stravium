"""``toolbox_format_reproject`` 算子测试。

覆盖：
1. 参数白名单/范围校验、输出规划与去重、ogr2ogr/gdalwarp/COG 命令构造（纯逻辑）；
2. 真实 GDAL 端到端：批量矢量重投影、多图层 GPKG、Shapefile 编码与确定性 ZIP、
   GeoJSON/KML/DXF 输出、栅格 GeoTIFF/COG/HFA、本地 VRT 与 ZIP 输入；
3. 输入缺失 CRS 时要求 sourceSrid、DXF 输入、恶意 VRT 拒绝、路径穿越、取消传播、
   COG 注册为数据集（core 映射 ``cog/{id}.tif``）与批量产物上传。

真实 GDAL 由 ``gdal_bin_dir`` fixture 定位；本机缺少对应驱动时端到端用例 skip。
"""

from __future__ import annotations

import json
import re
import threading
import zipfile
from pathlib import Path
from typing import Any

import pytest
from support import (
    SAMPLE_GEOJSON_4326,
    FakeStorage,
    InMemoryRepository,
    create_geotiff,
    make_settings,
    run_gdal_tool,
    write_geojson,
)

from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.toolbox_format_reproject import (
    RASTER_TARGET_FORMATS,
    VECTOR_TARGET_FORMATS,
    RasterPlan,
    ReprojectToolParams,
    ToolboxFormatReprojectHandler,
    VectorPlan,
    build_cog_translate_command,
    build_raster_warp_command,
    build_vector_command,
    effective_encoding,
    parse_encoding,
    parse_reproject_tool_params,
    plan_raster_outputs,
    plan_vector_outputs,
)
from gis_processor.handlers.toolbox_vector_common import LayerInfo, VectorInfo
from gis_processor.models import Job

_JOB_TYPE = "toolbox_format_reproject"


# ----------------------------------------------------------------------
# 测试辅助
# ----------------------------------------------------------------------
def _workspace(tmp_path: Path, name: str = "workspace") -> tuple[Path, Path]:
    data_dir = tmp_path / name
    inputs = data_dir / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    return data_dir, inputs


def _base_params(
    data_dir: Path,
    input_paths: list[str],
    *,
    output_dir: str = "outputs/vector/run1",
    **tool_params: Any,
) -> dict[str, Any]:
    return {
        "dataDir": str(data_dir),
        "outputDir": output_dir,
        "inputMode": "workspace",
        "inputPaths": input_paths,
        "registerAsDataset": False,
        **tool_params,
    }


def _make_ctx(
    settings: Any,
    *,
    params: Any,
    runner: Any = None,
    job_id: int = 1,
    repo: Any = None,
    storage: Any = None,
    cancel_event: threading.Event | None = None,
) -> tuple[JobContext, list[int]]:
    cancel = cancel_event if cancel_event is not None else threading.Event()
    resolved_runner = (
        runner if runner is not None else GdalRunner(settings=settings, cancel_event=cancel)
    )
    job = Job(
        id=job_id,
        dataset_id=None,
        job_type=_JOB_TYPE,
        queue="heavy",
        params_json=params,
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=None,
        settings=settings,
        repository=repo if repo is not None else InMemoryRepository(),
        storage=storage if storage is not None else FakeStorage(),
        runner=resolved_runner,
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=cancel,
        progress_callback=progress.append,
    )
    return ctx, progress


class _ExplodingRunner:
    """任何 GDAL 调用都会失败，用于断言“校验先于外部调用”。"""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, args: Any, **_: Any) -> Any:
        self.calls.append(list(args))
        raise AssertionError(f"不应调用 GDAL: {args!r}")


class _RecordingRunner:
    """委托真实 GdalRunner 并记录调用参数。"""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[list[str]] = []

    def run(self, args: Any, **kwargs: Any) -> Any:
        self.calls.append(list(args))
        return self.inner.run(args, **kwargs)


class _CancelingRunner:
    """触发取消信号后再委托真实 runner，验证取消异常不会被包装成普通 HandlerError。"""

    def __init__(self, inner: Any, cancel_event: threading.Event) -> None:
        self.inner = inner
        self.cancel_event = cancel_event

    def run(self, args: Any, **kwargs: Any) -> Any:
        self.cancel_event.set()
        return self.inner.run(args, **kwargs)


def _require_format(gdal_bin_dir: Path, tool: str, short_name: str) -> None:
    try:
        listing = run_gdal_tool(gdal_bin_dir, [tool, "--formats"])
    except RuntimeError as exc:  # pragma: no cover - 环境相关
        pytest.skip(f"无法执行 {tool} --formats: {exc}")
    if not re.search(rf"^\s*{re.escape(short_name)}\s+-", listing, re.MULTILINE):
        pytest.skip(f"本机 GDAL 缺少 {short_name} 驱动，跳过相关端到端测试")


def _gdalinfo(gdal_bin_dir: Path, path: Path) -> dict[str, Any]:
    raw = run_gdal_tool(gdal_bin_dir, ["gdalinfo", "-json", str(path)])
    return json.loads(raw.lstrip("\ufeff"))


def _ogrinfo(gdal_bin_dir: Path, path: Path, *, features: bool = False) -> dict[str, Any]:
    args = ["ogrinfo", "-json", "-al"]
    if features:
        args.append("-features")
    args.append(str(path))
    raw = run_gdal_tool(gdal_bin_dir, args)
    return json.loads(raw.lstrip("\ufeff"))


def _layer_srid(layer: dict[str, Any]) -> int | None:
    geometry_fields = layer.get("geometryFields") or [{}]
    crs = geometry_fields[0].get("coordinateSystem") or layer.get("coordinateSystem") or {}
    ident = (crs.get("projjson") or {}).get("id") or {}
    if str(ident.get("authority", "")).upper() == "EPSG" and isinstance(ident.get("code"), int):
        return ident["code"]
    return None


def _polygon_feature_collection(name: str = "parcels") -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "name": name,
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "A", "val": 1},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [116.0, 39.5],
                            [116.5, 39.5],
                            [116.5, 40.0],
                            [116.0, 40.0],
                            [116.0, 39.5],
                        ]
                    ],
                },
            },
            {
                "type": "Feature",
                "properties": {"name": "B", "val": 2},
                "geometry": {"type": "Point", "coordinates": [117.0, 40.0]},
            },
        ],
    }


def _cjk_feature_collection() -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "name": "cjk",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "甲地块", "area": 1.5},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [116.0, 39.5],
                            [116.5, 39.5],
                            [116.5, 40.0],
                            [116.0, 40.0],
                            [116.0, 39.5],
                        ]
                    ],
                },
            }
        ],
    }


def _point_feature_collection(name: str, x: float, y: float, **properties: Any) -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "name": name,
        "features": [
            {
                "type": "Feature",
                "properties": properties,
                "geometry": {"type": "Point", "coordinates": [x, y]},
            }
        ],
    }


def _run_handler(
    settings: Any,
    *,
    params: dict[str, Any],
    runner: Any = None,
    job_id: int = 1,
    repo: Any = None,
    storage: Any = None,
    cancel_event: threading.Event | None = None,
) -> tuple[Any, JobContext, list[int], Path]:
    ctx, progress = _make_ctx(
        settings,
        params=params,
        runner=runner,
        job_id=job_id,
        repo=repo,
        storage=storage,
        cancel_event=cancel_event,
    )
    update = ToolboxFormatReprojectHandler().run(ctx)
    output_dir = Path(params["dataDir"]) / params["outputDir"]
    return update, ctx, progress, output_dir


def _make_two_layer_gpkg(gdal_bin_dir: Path, directory: Path) -> Path:
    first = write_geojson(
        directory / "first_src.geojson",
        _point_feature_collection("parcels", 116.1, 39.6, code="P1"),
    )
    second = write_geojson(
        directory / "second_src.geojson",
        {
            "type": "FeatureCollection",
            "name": "zones",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"zone": 3},
                    "geometry": {"type": "Point", "coordinates": [116.3, 39.8]},
                },
                {
                    "type": "Feature",
                    "properties": {"zone": 4},
                    "geometry": {"type": "Point", "coordinates": [116.4, 39.9]},
                },
            ],
        },
    )
    gpkg = directory / "multi.gpkg"
    run_gdal_tool(gdal_bin_dir, ["ogr2ogr", "-f", "GPKG", str(gpkg), str(first), "-nln", "parcels"])
    run_gdal_tool(
        gdal_bin_dir, ["ogr2ogr", "-f", "GPKG", "-update", str(gpkg), str(second), "-nln", "zones"]
    )
    return gpkg


def _layer(
    name: str, *, has_geometry: bool = True, count: int | None = 1, srid: int | None = 4326
) -> LayerInfo:
    return LayerInfo(
        name=name,
        feature_count=count,
        has_geometry=has_geometry,
        extent=None,
        has_crs=srid is not None,
        srid=srid,
    )


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------
def test_parse_params_defaults() -> None:
    assert parse_reproject_tool_params({}) == ReprojectToolParams(
        data_kind="vector",
        target_format="gpkg",
        target_srid=4490,
        source_srid=None,
        encoding="UTF-8",
    )
    raster = parse_reproject_tool_params({"dataKind": "raster"})
    assert raster.data_kind == "raster" and raster.target_format == "geotiff"
    assert raster.target_srid == 4490 and raster.source_srid is None


def test_parse_params_coerces_strings_and_normalises_enums() -> None:
    params = parse_reproject_tool_params(
        {
            "dataKind": " RASTER ",
            "targetFormat": "COG",
            "targetSrid": "3857",
            "sourceSrid": "4326",
            "encoding": " gbk ",
        }
    )
    assert params == ReprojectToolParams(
        data_kind="raster",
        target_format="cog",
        target_srid=3857,
        source_srid=4326,
        encoding="GBK",
    )
    vector = parse_reproject_tool_params({"targetFormat": "SHP", "encoding": "utf8"})
    assert vector.target_format == "shp"
    assert vector.encoding == "UTF-8"
    defaults = parse_reproject_tool_params(
        {"targetSrid": None, "sourceSrid": "", "encoding": "  ", "targetFormat": "  "}
    )
    assert defaults.target_srid == 4490 and defaults.source_srid is None
    assert defaults.target_format == "gpkg" and defaults.encoding == "UTF-8"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, "UTF-8"),
        ("", "UTF-8"),
        (" utf-8 ", "UTF-8"),
        ("utf8", "UTF-8"),
        ("UTF-8", "UTF-8"),
        ("GBK", "GBK"),
        ("gb2312", "GB2312"),
        ("GB18030", "GB18030"),
        ("big5", "BIG5"),
        ("latin1", "ISO-8859-1"),
        ("ISO-8859-1", "ISO-8859-1"),
    ],
)
def test_parse_encoding_whitelist_accepts(raw: Any, expected: str) -> None:
    assert parse_encoding(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "foo",
        "UTF-16",
        "UTF-8; rm -rf /",
        "GBK X",
        "../../etc/passwd",
        "A" * 40,
        123,
        ["UTF-8"],
        "gbk with space",
    ],
)
def test_parse_encoding_whitelist_rejects(raw: Any) -> None:
    with pytest.raises(HandlerError) as excinfo:
        parse_encoding(raw)
    assert "encoding" in str(excinfo.value)


@pytest.mark.parametrize(
    ("raw", "keyword"),
    [
        ({"dataKind": "tiles"}, "dataKind"),
        ({"dataKind": 1}, "dataKind"),
        ({"targetFormat": "geotiff"}, "targetFormat"),  # dataKind 默认 vector
        ({"dataKind": "raster", "targetFormat": "shp"}, "targetFormat"),
        ({"targetFormat": "geojson2"}, "targetFormat"),
        ({"targetFormat": 1}, "targetFormat"),
        ({"dataKind": "raster", "targetFormat": "cog", "targetSrid": 1999}, "targetSrid"),
        ({"targetSrid": 100001}, "targetSrid"),
        ({"targetSrid": True}, "targetSrid"),
        ({"targetSrid": "abc"}, "targetSrid"),
        ({"targetSrid": 2000.5}, "targetSrid"),
        ({"sourceSrid": 1999}, "sourceSrid"),
        ({"sourceSrid": 100001}, "sourceSrid"),
        ({"sourceSrid": "abc"}, "sourceSrid"),
        ({"sourceSrid": True}, "sourceSrid"),
        ({"encoding": "not-an-encoding"}, "encoding"),
    ],
)
def test_parse_params_rejects_invalid_values(raw: dict[str, Any], keyword: str) -> None:
    with pytest.raises(HandlerError) as excinfo:
        parse_reproject_tool_params(raw)
    assert keyword in str(excinfo.value)


def test_parse_params_rejects_non_mapping() -> None:
    with pytest.raises(HandlerError):
        parse_reproject_tool_params("dataKind=vector")  # type: ignore[arg-type]


def test_effective_encoding_by_target_format() -> None:
    assert effective_encoding(VECTOR_TARGET_FORMATS["shp"], "GBK") == "GBK"
    assert effective_encoding(VECTOR_TARGET_FORMATS["shp"], "UTF-8") == "UTF-8"
    assert effective_encoding(VECTOR_TARGET_FORMATS["gpkg"], "GBK") == "UTF-8"
    assert effective_encoding(VECTOR_TARGET_FORMATS["geojson"], "GBK") == "UTF-8"
    assert effective_encoding(VECTOR_TARGET_FORMATS["kml"], "GBK") == "UTF-8"
    assert effective_encoding(VECTOR_TARGET_FORMATS["dxf"], "GBK") == "driver-default"


# ----------------------------------------------------------------------
# 输出规划与命令构造
# ----------------------------------------------------------------------
def test_plan_vector_outputs_dedupes_stems() -> None:
    target = VECTOR_TARGET_FORMATS["geojson"]
    sources = [Path("inputs/a.geojson"), Path("inputs/sub/a.json"), Path("inputs/b.json")]
    infos = [
        VectorInfo("GeoJSON", (_layer("a"),)),
        VectorInfo("GeoJSON", (_layer("a"),)),
        VectorInfo("GeoJSON", (_layer("b"),)),
    ]
    plans, warnings = plan_vector_outputs(sources, infos, target)
    assert [plan.output_name for plan in plans] == ["a.geojson", "a_2.geojson", "b.geojson"]
    assert [plan.layer_name for plan in plans] == ["a", "a", "b"]
    assert warnings == []


def test_plan_vector_outputs_splits_multilayer_for_single_layer_targets() -> None:
    multi_info = VectorInfo(
        "GPKG",
        (
            _layer("parcels", count=1),
            _layer("zones", count=2),
            _layer("attrs", has_geometry=False, count=5),
        ),
    )
    sources = [Path("inputs/multi.gpkg")]
    shp_plans, warnings = plan_vector_outputs(sources, [multi_info], VECTOR_TARGET_FORMATS["shp"])
    assert [plan.output_name for plan in shp_plans] == [
        "multi__parcels.shp",
        "multi__zones.shp",
    ]
    assert [plan.layer_name for plan in shp_plans] == ["parcels", "zones"]
    assert warnings == []

    gpkg_plans, _ = plan_vector_outputs(sources, [multi_info], VECTOR_TARGET_FORMATS["gpkg"])
    assert [(plan.output_name, plan.layer_name) for plan in gpkg_plans] == [("multi.gpkg", None)]

    only_attrs = VectorInfo("GPKG", (_layer("attrs", has_geometry=False),))
    skip_plans, skip_warnings = plan_vector_outputs(
        [Path("inputs/attrs.gpkg")], [only_attrs], VECTOR_TARGET_FORMATS["geojson"]
    )
    assert skip_plans == []
    assert any("不含带几何的图层" in item for item in skip_warnings)
    keep_plans, keep_warnings = plan_vector_outputs(
        [Path("inputs/attrs.gpkg")], [only_attrs], VECTOR_TARGET_FORMATS["gpkg"]
    )
    assert len(keep_plans) == 1
    assert any("继续尝试转换" in item for item in keep_warnings)


def test_plan_vector_outputs_sanitises_layer_part_in_name() -> None:
    info = VectorInfo("GPKG", (_layer("zones/main", count=1), _layer("地块", count=1)))
    plans, _ = plan_vector_outputs(
        [Path("inputs/区划 2026.gpkg")], [info], VECTOR_TARGET_FORMATS["geojson"]
    )
    assert [plan.output_name for plan in plans] == [
        "区划_2026__zones_main.geojson",
        "区划_2026__地块.geojson",
    ]


def test_plan_raster_outputs_dedupes_and_uses_target_extension() -> None:
    sources = [Path("inputs/dem.tif"), Path("inputs/sub/dem.tif"), Path("inputs/other.tiff")]
    cog = plan_raster_outputs(sources, RASTER_TARGET_FORMATS["cog"])
    assert [plan.output_name for plan in cog] == ["dem.tif", "dem_2.tif", "other.tif"]
    assert all(isinstance(plan, RasterPlan) for plan in cog)
    img = plan_raster_outputs(sources, RASTER_TARGET_FORMATS["img"])
    assert [plan.output_name for plan in img] == ["dem.img", "dem_2.img", "other.img"]


def test_build_vector_command_for_shapefile_with_encoding_and_source_srid() -> None:
    plan = VectorPlan(Path("C:/data/parcels.geojson"), "parcels", "parcels.shp")
    output = Path("C:/out/parcels.shp")
    command = build_vector_command(
        plan=plan,
        target=VECTOR_TARGET_FORMATS["shp"],
        output_path=output,
        target_srid=4490,
        source_srid=4326,
        encoding="GBK",
    )
    assert command[:3] == ["ogr2ogr", "-f", "ESRI Shapefile"]
    assert command[3] == str(output) and command[4] == str(plan.source)
    assert command[command.index("-t_srs") + 1] == "EPSG:4490"
    assert command[command.index("-s_srs") + 1] == "EPSG:4326"
    assert command[command.index("-sql") + 1] == 'SELECT * FROM "parcels"'
    assert command[command.index("-nln") + 1] == "parcels"
    assert command[command.index("-lco") + 1] == "ENCODING=GBK"
    assert "-oo" not in command
    assert not any("/vsi" in item.lower() for item in command)


def test_build_vector_command_multi_layer_and_driver_specific_options() -> None:
    multi_plan = VectorPlan(Path("C:/data/multi.gpkg"), None, "multi.gpkg")
    kml_output = Path("C:/out/multi.kml")
    command = build_vector_command(
        plan=multi_plan,
        target=VECTOR_TARGET_FORMATS["kml"],
        output_path=kml_output,
        target_srid=4326,
        source_srid=None,
        encoding="GBK",
    )
    assert command[:3] == ["ogr2ogr", "-f", "KML"]
    assert command[3] == str(kml_output)
    assert "-sql" not in command and "-nln" not in command and "-s_srs" not in command
    assert "-lco" not in command, "KML 不支持属性编码 lco"
    assert command[command.index("-t_srs") + 1] == "EPSG:4326"

    dxf_source_plan = VectorPlan(Path("C:/data/plan.dxf"), "plan", "plan.gpkg")
    dxf_command = build_vector_command(
        plan=dxf_source_plan,
        target=VECTOR_TARGET_FORMATS["gpkg"],
        output_path=Path("C:/out/plan.gpkg"),
        target_srid=3857,
        source_srid=4326,
        encoding="UTF-8",
    )
    assert dxf_command[dxf_command.index("-oo") + 1] == "CLOSED_LINE_AS_POLYGON=YES"
    assert "-lco" not in dxf_command

    dxf_target = build_vector_command(
        plan=VectorPlan(Path("C:/data/a.geojson"), "a", "a.dxf"),
        target=VECTOR_TARGET_FORMATS["dxf"],
        output_path=Path("C:/out/a.dxf"),
        target_srid=3857,
        source_srid=None,
        encoding="GBK",
    )
    assert dxf_target[:3] == ["ogr2ogr", "-f", "DXF"]
    assert "-lco" not in dxf_target


def test_build_raster_warp_and_cog_commands() -> None:
    source = Path("C:/data/dem.tif")
    output = Path("C:/out/dem.tif")
    command = build_raster_warp_command(
        source=source,
        output=output,
        output_format="GTiff",
        target_srid=3857,
        source_srid=4326,
        create_options=("TILED=YES", "COMPRESS=DEFLATE"),
    )
    assert command[0] == "gdalwarp"
    assert command[1] == "-overwrite"
    assert command[command.index("-t_srs") + 1] == "EPSG:3857"
    assert command[command.index("-of") + 1] == "GTiff"
    assert command[command.index("-s_srs") + 1] == "EPSG:4326"
    assert command[-2:] == [str(source), str(output)], "gdalwarp 源在前、目标在后"
    assert [command[index + 1] for index, item in enumerate(command) if item == "-co"] == [
        "TILED=YES",
        "COMPRESS=DEFLATE",
    ]
    assert not any("/vsi" in item.lower() for item in command)

    hfa = build_raster_warp_command(
        source=source,
        output=Path("C:/out/dem.img"),
        output_format="HFA",
        target_srid=4490,
        source_srid=None,
    )
    assert hfa[hfa.index("-of") + 1] == "HFA"
    assert "-s_srs" not in hfa and "-co" not in hfa

    cog_source = Path("C:/scratch/cog_000.tif")
    cog_output = Path("C:/out/dem.tif")
    cog = build_cog_translate_command(source=cog_source, output=cog_output)
    assert cog[0] == "gdal_translate"
    assert cog[1:3] == ["-of", "COG"]
    options = [cog[index + 1] for index, item in enumerate(cog) if item == "-co"]
    assert "COMPRESS=DEFLATE" in options and "OVERVIEWS=AUTO" in options
    assert cog[-2:] == [str(cog_source), str(cog_output)]


# ----------------------------------------------------------------------
# 端到端：矢量
# ----------------------------------------------------------------------
def test_batch_vector_to_gpkg_reprojects_dedupes_and_reports(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "GPKG")
    _require_format(gdal_bin_dir, "ogrinfo", "GeoJSON")
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "a.geojson", _polygon_feature_collection("a"))
    write_geojson(inputs / "b.geojson", _point_feature_collection("b", 118.0, 41.0, label="P"))
    write_geojson(inputs / "sub" / "a.json", _point_feature_collection("dup", 119.0, 42.0))
    write_geojson(inputs / ".hidden.geojson", _polygon_feature_collection("hidden"))
    write_geojson(inputs / "__MACOSX" / "ghost.geojson", _polygon_feature_collection("ghost"))
    params = _base_params(
        data_dir, ["inputs"], dataKind="vector", targetFormat="gpkg", targetSrid=3857
    )
    update, ctx, progress, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    assert update.status is None
    assert sorted(path.name for path in output_dir.iterdir()) == [
        "a.gpkg",
        "a_2.gpkg",
        "b.gpkg",
        "task-meta.json",
    ]
    expected_features = {"a.gpkg": 2, "a_2.gpkg": 1, "b.gpkg": 1}
    expected_fields = {"a.gpkg": {"name", "val"}, "a_2.gpkg": set(), "b.gpkg": {"label"}}
    for filename, feature_count in expected_features.items():
        info = _ogrinfo(gdal_bin_dir, output_dir / filename)
        assert len(info["layers"]) == 1
        assert info["layers"][0]["featureCount"] == feature_count
        assert _layer_srid(info["layers"][0]) == 3857
        fields = {field["name"] for field in info["layers"][0]["fields"]}
        assert fields == expected_fields[filename]

    summary = result["summary"]
    assert summary["dataKind"] == "vector"
    assert summary["targetFormat"] == "gpkg"
    assert summary["sourceSrid"] is None
    assert summary["targetSrid"] == 3857
    assert summary["encoding"] == "UTF-8"
    assert summary["effectiveEncoding"] == "UTF-8"
    assert summary["inputCount"] == 3 and summary["outputCount"] == 3
    assert summary["featureCount"] == 4
    assert summary["inputFormat"] == ["geojson"]
    assert summary["outputSrids"] == [3857]
    assert summary["bboxSrid"] == 4326
    assert summary["primaryFile"] == "a.gpkg"
    assert [item["path"] for item in summary["outputs"]] == ["a.gpkg", "b.gpkg", "a_2.gpkg"]
    assert all(item["srid"] == 3857 and item["sridStored"] for item in summary["outputs"])
    for key in ("files", "bbox", "srid", "warnings"):
        assert key not in summary
    assert result["srid"] == 3857
    assert result["bbox"] == pytest.approx([116.0, 39.5, 119.0, 42.0], abs=1e-4)
    assert result["warnings"] == []
    assert [item["path"] for item in result["files"]] == ["a.gpkg", "a_2.gpkg", "b.gpkg"]
    assert max(progress) <= 99 and 5 in progress

    task_meta = json.loads((output_dir / "task-meta.json").read_text(encoding="utf-8"))
    assert task_meta["srid"] == 3857
    assert task_meta["coordinateSystem"] == {"srid": 3857, "bboxSrid": 4326}
    assert task_meta["parameters"] == {
        "dataKind": "vector",
        "targetFormat": "gpkg",
        "targetSrid": 3857,
    }
    assert task_meta["bbox"] == result["bbox"]
    assert task_meta["inputs"] == [{"source": "workspace", "path": "inputs", "kind": "directory"}]


def test_multilayer_gpkg_preserves_layers_or_splits_by_layer(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "GPKG")
    _require_format(gdal_bin_dir, "ogrinfo", "ESRI Shapefile")
    data_dir, inputs = _workspace(tmp_path)
    _make_two_layer_gpkg(gdal_bin_dir, inputs)
    for leftover in ("first_src.geojson", "second_src.geojson"):
        (inputs / leftover).unlink()

    # 目标 GPKG：一个输入文件 -> 一个多图层 GPKG
    gpkg_params = _base_params(
        data_dir, ["inputs/multi.gpkg"], dataKind="vector", targetFormat="gpkg"
    )
    _, gpkg_ctx, _, gpkg_out = _run_handler(gdal_settings, params=gpkg_params)
    gpkg_result = gpkg_ctx.result_json
    assert sorted(path.name for path in gpkg_out.iterdir()) == ["multi.gpkg", "task-meta.json"]
    info = _ogrinfo(gdal_bin_dir, gpkg_out / "multi.gpkg")
    assert [layer["name"] for layer in info["layers"]] == ["parcels", "zones"]
    assert [layer["featureCount"] for layer in info["layers"]] == [1, 2]
    assert {_layer_srid(layer) for layer in info["layers"]} == {4490}
    gpkg_summary = gpkg_result["summary"]
    assert gpkg_summary["outputCount"] == 1
    assert gpkg_summary["outputs"][0]["layerCount"] == 2
    assert [layer["featureCount"] for layer in gpkg_summary["outputs"][0]["layers"]] == [1, 2]
    assert gpkg_summary["featureCount"] == 3
    assert gpkg_summary["primaryFile"] == "multi.gpkg"
    assert [item["path"] for item in gpkg_result["files"]] == ["multi.gpkg"]
    assert gpkg_result["srid"] == 4490
    assert gpkg_result["bbox"] == pytest.approx([116.1, 39.6, 116.4, 39.9], abs=1e-4)

    # 目标 Shapefile：单图层格式 -> 每个图层一个 shapefile 文件集，并生成 bundle zip 作为主产物
    shp_params = _base_params(
        data_dir,
        ["inputs/multi.gpkg"],
        output_dir="outputs/vector/run2",
        dataKind="vector",
        targetFormat="shp",
        targetSrid=4490,
    )
    _, shp_ctx, _, shp_out = _run_handler(gdal_settings, params=shp_params, job_id=2)
    shp_result = shp_ctx.result_json
    names = sorted(path.name for path in shp_out.iterdir())
    expected_sidecars = sorted(
        f"multi__{layer}.{suffix}"
        for layer in ("parcels", "zones")
        for suffix in ("cpg", "dbf", "prj", "shp", "shx")
    )
    assert names == sorted([*expected_sidecars, "multi_shp.zip", "task-meta.json"])
    shp_summary = shp_result["summary"]
    assert shp_summary["outputCount"] == 2
    assert [item["path"] for item in shp_summary["outputs"]] == [
        "multi__parcels.shp",
        "multi__zones.shp",
    ]
    assert shp_summary["featureCount"] == 3
    assert shp_summary["primaryFile"] == "multi_shp.zip"
    assert shp_summary["bundle"] == "multi_shp.zip"
    assert shp_summary["outputSrids"] == [4490]
    assert shp_result["srid"] == 4490
    assert shp_result["bbox"] == pytest.approx([116.1, 39.6, 116.4, 39.9], abs=1e-4)
    for layer, expected_count in (("parcels", 1), ("zones", 2)):
        info = _ogrinfo(gdal_bin_dir, shp_out / f"multi__{layer}.shp")
        assert info["layers"][0]["featureCount"] == expected_count
        assert _layer_srid(info["layers"][0]) == 4490
    with zipfile.ZipFile(shp_out / "multi_shp.zip") as archive:
        infos = archive.infolist()
        assert [item.filename for item in infos] == expected_sidecars
        assert all(item.date_time == (1980, 1, 1, 0, 0, 0) for item in infos)
        assert all(not item.is_dir() for item in infos)
        assert archive.read("multi__parcels.shp") == (shp_out / "multi__parcels.shp").read_bytes()


def test_shapefile_output_gbk_encoding_sidecars_and_bundle_zip(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "ESRI Shapefile")
    _require_format(gdal_bin_dir, "ogrinfo", "GeoJSON")
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "cjk.geojson", _cjk_feature_collection())
    params = _base_params(
        data_dir,
        ["inputs/cjk.geojson"],
        dataKind="vector",
        targetFormat="shp",
        targetSrid=4490,
        encoding="GBK",
    )
    _, ctx, _, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    summary = result["summary"]
    sidecar_names = ["cjk.shp", "cjk.shx", "cjk.dbf", "cjk.prj", "cjk.cpg"]
    sorted_sidecars = sorted(sidecar_names)
    assert sorted(path.name for path in output_dir.iterdir()) == sorted(
        [*sidecar_names, "cjk.zip", "task-meta.json"]
    )
    for name in sidecar_names:
        assert (output_dir / name).stat().st_size > 0
    assert (output_dir / "cjk.cpg").read_text(encoding="utf-8").strip() == "GBK"
    dbf_bytes = (output_dir / "cjk.dbf").read_bytes()
    assert "甲地块".encode("gbk") in dbf_bytes
    assert "甲地块".encode() not in dbf_bytes

    info = _ogrinfo(gdal_bin_dir, output_dir / "cjk.shp", features=True)
    layer = info["layers"][0]
    assert layer["featureCount"] == 1
    assert _layer_srid(layer) == 4490
    assert layer["features"][0]["properties"]["name"] == "甲地块"
    assert layer["features"][0]["properties"]["area"] == pytest.approx(1.5)
    assert layer["features"][0]["geometry"]["type"] == "Polygon"

    assert summary["encoding"] == "GBK"
    assert summary["effectiveEncoding"] == "GBK"
    assert summary["outputCount"] == 1
    output = summary["outputs"][0]
    assert output["path"] == "cjk.shp"
    assert output["format"] == "shp"
    assert output["srid"] == 4490 and output["sridStored"] is True
    assert output["featureCount"] == 1 and output["layerCount"] == 1
    assert output["sidecars"] == sidecar_names
    assert summary["outputSrids"] == [4490]
    assert summary["primaryFile"] == "cjk.zip" and summary["bundle"] == "cjk.zip"
    assert result["srid"] == 4490
    assert result["bbox"] == pytest.approx([116.0, 39.5, 116.5, 40.0], abs=1e-4)
    assert result["warnings"] == []
    assert [item["path"] for item in result["files"]] == sorted([*sidecar_names, "cjk.zip"])

    with zipfile.ZipFile(output_dir / "cjk.zip") as archive:
        infos = archive.infolist()
        assert [item.filename for item in infos] == sorted_sidecars
        assert all(item.date_time == (1980, 1, 1, 0, 0, 0) for item in infos)
        assert archive.read("cjk.dbf") == dbf_bytes
        assert archive.read("cjk.shp") == (output_dir / "cjk.shp").read_bytes()

    # 缺省 UTF-8：.cpg=UTF-8、DBF 写入 UTF-8 字节，GDAL 可正确回读中文
    utf8_params = _base_params(
        data_dir,
        ["inputs/cjk.geojson"],
        output_dir="outputs/vector/run2",
        dataKind="vector",
        targetFormat="shp",
        targetSrid=4490,
    )
    _, utf8_ctx, _, utf8_out = _run_handler(gdal_settings, params=utf8_params, job_id=2)
    assert (utf8_out / "cjk.cpg").read_text(encoding="utf-8").strip() == "UTF-8"
    assert "甲地块".encode() in (utf8_out / "cjk.dbf").read_bytes()
    utf8_info = _ogrinfo(gdal_bin_dir, utf8_out / "cjk.shp", features=True)
    assert utf8_info["layers"][0]["features"][0]["properties"]["name"] == "甲地块"
    assert utf8_ctx.result_json["summary"]["effectiveEncoding"] == "UTF-8"
    # SHX 偏移依赖 DBF 日期等不是问题，但 zip 内条目时间戳必须固定
    with zipfile.ZipFile(utf8_out / "cjk.zip") as archive:
        assert all(item.date_time == (1980, 1, 1, 0, 0, 0) for item in archive.infolist())


def test_geojson_output_non_4326_keeps_crs(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "GeoJSON")
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "cities.geojson", SAMPLE_GEOJSON_4326)
    params = _base_params(
        data_dir,
        ["inputs/cities.geojson"],
        dataKind="vector",
        targetFormat="geojson",
        targetSrid=3857,
    )
    _, ctx, _, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    assert sorted(path.name for path in output_dir.iterdir()) == [
        "cities.geojson",
        "task-meta.json",
    ]
    text = (output_dir / "cities.geojson").read_text(encoding="utf-8")
    assert "EPSG::3857" in text or 'EPSG",3857' in text
    info = _ogrinfo(gdal_bin_dir, output_dir / "cities.geojson")
    assert _layer_srid(info["layers"][0]) == 3857
    assert info["layers"][0]["featureCount"] == 2
    summary = result["summary"]
    assert summary["targetFormat"] == "geojson"
    assert summary["outputs"][0]["path"] == "cities.geojson"
    assert summary["outputs"][0]["srid"] == 3857
    assert summary["outputSrids"] == [3857]
    assert summary["primaryFile"] == "cities.geojson"
    assert result["srid"] == 3857
    assert result["bbox"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=1e-4)
    assert result["warnings"] == []


def test_kml_output_is_wgs84_with_warning(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "KML")
    _require_format(gdal_bin_dir, "ogrinfo", "GeoJSON")
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "cjk.geojson", _cjk_feature_collection())
    params = _base_params(
        data_dir,
        ["inputs/cjk.geojson"],
        dataKind="vector",
        targetFormat="kml",
        targetSrid=3857,
    )
    _, ctx, _, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    summary = result["summary"]
    assert sorted(path.name for path in output_dir.iterdir()) == ["cjk.kml", "task-meta.json"]
    kml_text = (output_dir / "cjk.kml").read_text(encoding="utf-8")
    assert "116" in kml_text and "12913060" not in kml_text, "KML 输出必须仍是经纬度坐标"
    info = _ogrinfo(gdal_bin_dir, output_dir / "cjk.kml")
    assert info["layers"][0]["featureCount"] == 1
    assert _layer_srid(info["layers"][0]) == 4326
    assert any("KML 固定以 WGS84" in item for item in result["warnings"])
    assert summary["targetSrid"] == 3857
    assert summary["outputs"][0]["srid"] == 4326
    assert summary["outputs"][0]["sridStored"] is True
    assert summary["outputSrids"] == [4326]
    assert summary["primaryFile"] == "cjk.kml"
    assert result["srid"] == 4326
    assert result["bbox"] == pytest.approx([116.0, 39.5, 116.5, 40.0], abs=1e-4)


def test_dxf_output_has_no_crs_and_warns(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "DXF")
    _require_format(gdal_bin_dir, "ogrinfo", "GeoJSON")
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "cjk.geojson", _cjk_feature_collection())
    params = _base_params(
        data_dir,
        ["inputs/cjk.geojson"],
        dataKind="vector",
        targetFormat="dxf",
        targetSrid=3857,
    )
    _, ctx, _, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    summary = result["summary"]
    assert sorted(path.name for path in output_dir.iterdir()) == ["cjk.dxf", "task-meta.json"]
    info = _ogrinfo(gdal_bin_dir, output_dir / "cjk.dxf")
    layer = info["layers"][0]
    assert layer["featureCount"] == 1
    assert _layer_srid(layer) is None
    extent = layer["geometryFields"][0]["extent"]
    assert extent[0] == pytest.approx(12913060.93, abs=5.0)
    assert extent[2] == pytest.approx(12968720.68, abs=5.0)
    assert any("DXF 不保存坐标系" in item for item in result["warnings"])
    assert any("属性字段丢失" in item for item in result["warnings"])
    output = summary["outputs"][0]
    assert output["format"] == "dxf" and output["driver"] == "DXF"
    assert output["srid"] == 3857 and output["sridStored"] is False
    assert summary["outputSrids"] == [3857]
    assert summary["primaryFile"] == "cjk.dxf"
    assert result["srid"] == 3857
    assert result["bbox"] == pytest.approx([116.0, 39.5, 116.5, 40.0], abs=1e-2)


def test_dxf_input_requires_source_srid_and_closed_lines_become_polygons(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "DXF")
    _require_format(gdal_bin_dir, "ogrinfo", "GPKG")
    _require_format(gdal_bin_dir, "ogrinfo", "GeoJSON")
    data_dir, inputs = _workspace(tmp_path)
    source = write_geojson(inputs / "src.geojson", _cjk_feature_collection())
    dxf = inputs / "plan.dxf"
    run_gdal_tool(gdal_bin_dir, ["ogr2ogr", "-f", "DXF", str(dxf), str(source)])
    source.unlink()
    params = _base_params(
        data_dir, ["inputs/plan.dxf"], dataKind="vector", targetFormat="gpkg", targetSrid=3857
    )
    ctx, _ = _make_ctx(gdal_settings, params=params)
    with pytest.raises(HandlerError) as excinfo:
        ToolboxFormatReprojectHandler().run(ctx)
    assert "缺少坐标系" in str(excinfo.value)
    assert "sourceSrid" in str(excinfo.value)

    recording = _RecordingRunner(GdalRunner(settings=gdal_settings))
    override_params = _base_params(
        data_dir,
        ["inputs/plan.dxf"],
        output_dir="outputs/vector/run2",
        dataKind="vector",
        targetFormat="gpkg",
        targetSrid=3857,
        sourceSrid=4326,
    )
    _, ok_ctx, _, output_dir = _run_handler(
        gdal_settings, params=override_params, runner=recording, job_id=2
    )
    result = ok_ctx.result_json
    info = _ogrinfo(gdal_bin_dir, output_dir / "plan.gpkg", features=True)
    layer = info["layers"][0]
    assert layer["features"][0]["geometry"]["type"] == "Polygon"
    assert layer["featureCount"] == 1
    assert _layer_srid(layer) == 3857
    ogr_calls = [call for call in recording.calls if call[:3] == ["ogr2ogr", "-f", "GPKG"]]
    assert len(ogr_calls) == 1
    command = ogr_calls[0]
    assert command[command.index("-s_srs") + 1] == "EPSG:4326"
    assert command[command.index("-oo") + 1] == "CLOSED_LINE_AS_POLYGON=YES"
    assert result["summary"]["sourceSrid"] == 4326
    assert result["bbox"] == pytest.approx([116.0, 39.5, 116.5, 40.0], abs=1e-2)
    assert result["warnings"] == []


def test_kml_input_converts_without_source_srid(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "KML")
    _require_format(gdal_bin_dir, "ogrinfo", "GPKG")
    data_dir, inputs = _workspace(tmp_path)
    geojson = write_geojson(inputs / "src.geojson", SAMPLE_GEOJSON_4326)
    kml = inputs / "cities.kml"
    run_gdal_tool(gdal_bin_dir, ["ogr2ogr", "-f", "KML", str(kml), str(geojson)])
    (inputs / "src.geojson").unlink()
    params = _base_params(
        data_dir, ["inputs/cities.kml"], dataKind="vector", targetFormat="gpkg", targetSrid=4490
    )
    _, ctx, _, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    info = _ogrinfo(gdal_bin_dir, output_dir / "cities.gpkg")
    assert info["layers"][0]["featureCount"] == 2
    assert _layer_srid(info["layers"][0]) == 4490
    assert result["summary"]["sourceSrid"] is None
    assert result["warnings"] == []
    assert result["bbox"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=1e-4)


def test_missing_crs_vector_requires_source_srid_and_override_warns(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "ESRI Shapefile")
    _require_format(gdal_bin_dir, "ogrinfo", "GPKG")
    data_dir, inputs = _workspace(tmp_path)
    geojson = write_geojson(inputs / "src.geojson", SAMPLE_GEOJSON_4326)
    shapefile = inputs / "cities.shp"
    run_gdal_tool(gdal_bin_dir, ["ogr2ogr", "-f", "ESRI Shapefile", str(shapefile), str(geojson)])
    geojson.unlink()
    (inputs / "cities.prj").unlink()
    assert not (inputs / "cities.prj").exists()

    params = _base_params(
        data_dir, ["inputs/cities.shp"], dataKind="vector", targetFormat="gpkg", targetSrid=3857
    )
    ctx, _ = _make_ctx(gdal_settings, params=params)
    with pytest.raises(HandlerError) as excinfo:
        ToolboxFormatReprojectHandler().run(ctx)
    assert "缺少坐标系" in str(excinfo.value) and "sourceSrid" in str(excinfo.value)

    recording = _RecordingRunner(GdalRunner(settings=gdal_settings))
    override_params = _base_params(
        data_dir,
        ["inputs/cities.shp"],
        output_dir="outputs/vector/run2",
        dataKind="vector",
        targetFormat="gpkg",
        targetSrid=3857,
        sourceSrid=4326,
    )
    _, ok_ctx, _, output_dir = _run_handler(
        gdal_settings, params=override_params, runner=recording, job_id=2
    )
    result = ok_ctx.result_json
    info = _ogrinfo(gdal_bin_dir, output_dir / "cities.gpkg")
    assert info["layers"][0]["featureCount"] == 2
    assert _layer_srid(info["layers"][0]) == 3857
    ogr_calls = [call for call in recording.calls if call[:3] == ["ogr2ogr", "-f", "GPKG"]]
    assert ogr_calls and ogr_calls[0][ogr_calls[0].index("-s_srs") + 1] == "EPSG:4326"
    assert result["summary"]["sourceSrid"] == 4326
    assert result["bbox"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=1e-2)
    assert result["warnings"] == []


def test_source_srid_override_warns_when_source_has_different_crs(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "GPKG")
    _require_format(gdal_bin_dir, "ogrinfo", "GeoJSON")
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "cities.geojson", SAMPLE_GEOJSON_4326)
    params = _base_params(
        data_dir,
        ["inputs/cities.geojson"],
        dataKind="vector",
        targetFormat="gpkg",
        targetSrid=4490,
        sourceSrid=3857,
    )
    _, ctx, _, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    warnings_text = " ".join(result["warnings"])
    assert "已按 sourceSrid=EPSG:3857" in warnings_text
    assert "EPSG:4326" in warnings_text
    assert result["summary"]["sourceSrid"] == 3857
    info = _ogrinfo(gdal_bin_dir, output_dir / "cities.gpkg")
    assert _layer_srid(info["layers"][0]) == 4490
    assert result["bbox"] is not None and result["bbox"][2] < 1.0


def test_encoding_non_shapefile_target_warns_and_effective_encoding_is_utf8(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "GPKG")
    _require_format(gdal_bin_dir, "ogrinfo", "GeoJSON")
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "parcels.geojson", _polygon_feature_collection())
    params = _base_params(
        data_dir,
        ["inputs/parcels.geojson"],
        dataKind="vector",
        targetFormat="gpkg",
        targetSrid=4490,
        encoding="GBK",
    )
    _, ctx, _, _ = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    assert result["summary"]["encoding"] == "GBK"
    assert result["summary"]["effectiveEncoding"] == "UTF-8"
    assert any("不支持自定义属性编码" in item for item in result["warnings"])


# ----------------------------------------------------------------------
# 端到端：栅格
# ----------------------------------------------------------------------
def test_geotiff_reproject_preserves_bands_and_reports_wgs84_bbox(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "gdalinfo", "GTiff")
    data_dir, inputs = _workspace(tmp_path)
    source = create_geotiff(
        gdal_bin_dir,
        inputs / "dem.tif",
        width=24,
        height=16,
        bands=2,
        epsg=4326,
        bounds=(116.0, 40.0, 117.0, 39.0),
    )
    assert source.is_file()
    params = _base_params(
        data_dir,
        ["inputs/dem.tif"],
        output_dir="outputs/imagery/run1",
        dataKind="raster",
        targetFormat="geotiff",
        targetSrid=3857,
    )
    _, ctx, progress, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    assert sorted(path.name for path in output_dir.iterdir()) == ["dem.tif", "task-meta.json"]
    info = _gdalinfo(gdal_bin_dir, output_dir / "dem.tif")
    assert info["driverShortName"] == "GTiff"
    assert info["stac"]["proj:epsg"] == 3857
    assert len(info["bands"]) == 2
    assert info["bands"][0]["type"] == "Byte"
    assert info["wgs84Extent"]["type"] == "Polygon"

    summary = result["summary"]
    assert summary["dataKind"] == "raster"
    assert summary["targetFormat"] == "geotiff"
    assert summary["sourceSrid"] is None and summary["targetSrid"] == 3857
    assert summary["encoding"] == "UTF-8" and summary["effectiveEncoding"] is None
    assert summary["inputCount"] == 1 and summary["outputCount"] == 1
    assert summary["inputFormat"] == ["geotiff"]
    assert summary["outputSrids"] == [3857]
    assert summary["bboxSrid"] == 4326
    assert summary["primaryFile"] == "dem.tif"
    output = summary["outputs"][0]
    assert output["path"] == "dem.tif" and output["format"] == "geotiff"
    assert output["driver"] == "GTiff"
    assert output["srid"] == 3857 and output["sridStored"] is True
    assert output["bandCount"] == 2 and output["dataType"] == "Byte"
    assert output["width"] and output["height"]
    assert "featureCount" not in summary and "featureCount" not in output
    assert result["srid"] == 3857
    assert result["bbox"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=0.05)
    assert result["warnings"] == []
    assert [item["path"] for item in result["files"]] == ["dem.tif"]
    assert max(progress) <= 99
    task_meta = json.loads((output_dir / "task-meta.json").read_text(encoding="utf-8"))
    assert task_meta["parameters"] == {
        "dataKind": "raster",
        "targetFormat": "geotiff",
        "targetSrid": 3857,
    }
    assert task_meta["coordinateSystem"] == {"srid": 3857, "bboxSrid": 4326}


def test_cog_output_and_registration_maps_to_cog_key(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "gdalinfo", "GTiff")
    _require_format(gdal_bin_dir, "gdalinfo", "COG")
    data_dir, inputs = _workspace(tmp_path)
    create_geotiff(gdal_bin_dir, inputs / "dem.tif", width=24, height=16)
    repo = InMemoryRepository()
    repo.add_dataset(5, category="imagery", status="processing")
    storage = FakeStorage()
    params = _base_params(
        data_dir,
        ["inputs/dem.tif"],
        output_dir="outputs/imagery/run1",
        dataKind="raster",
        targetFormat="cog",
        targetSrid=3857,
        registerAsDataset=True,
        targetDatasetId=5,
    )
    update, ctx, progress, output_dir = _run_handler(
        gdal_settings, params=params, repo=repo, storage=storage
    )
    result = ctx.result_json
    # COG 产物恰为 1 个根级 .tif（外加 task-meta.json），由 core 映射到 cog/{id}.tif
    assert sorted(path.name for path in output_dir.iterdir()) == ["dem.tif", "task-meta.json"]
    info = _gdalinfo(gdal_bin_dir, output_dir / "dem.tif")
    assert info["driverShortName"] == "GTiff"
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"
    assert info["stac"]["proj:epsg"] == 3857
    summary = result["summary"]
    assert summary["targetFormat"] == "cog"
    assert summary["outputs"][0]["isCog"] is True
    assert summary["outputs"][0]["layout"] == "COG"
    assert summary["outputs"][0]["srid"] == 3857
    assert summary["primaryFile"] == "dem.tif"
    assert update.status == "ready"
    assert update.artifact_key == "cog/5.tif"
    assert update.srid == 3857
    assert result["registered"] is True and result["datasetId"] == 5
    assert result["artifactKey"] == "cog/5.tif"
    assert "cog/5.tif" in storage.uploaded
    assert storage.uploaded["cog/5.tif"] == (output_dir / "dem.tif").read_bytes()
    assert update.meta_json is not None
    assert update.meta_json["summary"]["targetFormat"] == "cog"
    assert max(progress) == 99


def test_img_output_uses_hfa_and_reports_target_srid(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "gdalinfo", "HFA")
    _require_format(gdal_bin_dir, "gdalinfo", "GTiff")
    data_dir, inputs = _workspace(tmp_path)
    create_geotiff(gdal_bin_dir, inputs / "dem.tif", width=16, height=12)
    params = _base_params(
        data_dir,
        ["inputs/dem.tif"],
        output_dir="outputs/imagery/run1",
        dataKind="raster",
        targetFormat="img",
        targetSrid=4490,
    )
    _, ctx, _, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    assert (output_dir / "dem.img").is_file()
    info = _gdalinfo(gdal_bin_dir, output_dir / "dem.img")
    assert info["driverShortName"] == "HFA"
    assert info["coordinateSystem"]["wkt"]
    assert info["wgs84Extent"]["type"] == "Polygon"
    summary = result["summary"]
    output = summary["outputs"][0]
    assert output["format"] == "img" and output["driver"] == "HFA"
    assert output["srid"] == 4490
    assert output["sridStored"] is True
    assert summary["outputSrids"] == [4490]
    assert result["srid"] == 4490
    # HFA 不保存 EPSG 权威代码（WKT 中的 9001 是长度单位），不应误报 SRID 不一致
    assert result["warnings"] == []
    assert result["bbox"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=0.05)


def test_raster_batch_with_local_vrt_and_dedupe(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "gdalinfo", "GTiff")
    data_dir, inputs = _workspace(tmp_path)
    create_geotiff(gdal_bin_dir, inputs / "d1.tif", width=16, height=12)
    create_geotiff(
        gdal_bin_dir,
        inputs / "sub" / "d1.tif",
        width=16,
        height=12,
        bounds=(118.0, 42.0, 119.0, 41.0),
    )
    run_gdal_tool(
        gdal_bin_dir,
        ["gdal_translate", "-of", "VRT", str(inputs / "d1.tif"), str(inputs / "v.vrt")],
    )
    vrt_text = (inputs / "v.vrt").read_text(encoding="utf-8")
    assert "d1.tif" in vrt_text

    params = _base_params(
        data_dir,
        ["inputs"],
        output_dir="outputs/imagery/run1",
        dataKind="raster",
        targetFormat="geotiff",
        targetSrid=3857,
    )
    _, ctx, _, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    assert sorted(path.name for path in output_dir.iterdir()) == [
        "d1.tif",
        "d1_2.tif",
        "task-meta.json",
        "v.tif",
    ]
    summary = result["summary"]
    assert summary["inputCount"] == 3 and summary["outputCount"] == 3
    assert summary["inputFormat"] == ["geotiff", "vrt"]
    assert [item["path"] for item in summary["outputs"]] == ["d1.tif", "v.tif", "d1_2.tif"]
    assert summary["primaryFile"] == "d1.tif"
    assert summary["outputSrids"] == [3857]
    for filename in ("d1.tif", "d1_2.tif", "v.tif"):
        info = _gdalinfo(gdal_bin_dir, output_dir / filename)
        assert info["driverShortName"] == "GTiff"
        assert info["stac"]["proj:epsg"] == 3857
    assert result["bbox"] == pytest.approx([116.0, 39.0, 119.0, 42.0], abs=0.05)
    assert result["warnings"] == []


def test_raster_zip_input_is_extracted_and_converted(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "gdalinfo", "GTiff")
    data_dir, inputs = _workspace(tmp_path)
    source = create_geotiff(gdal_bin_dir, inputs / "raw_dem.tif", width=16, height=12)
    archive_path = inputs / "dem.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(source, arcname="nested/dem.tif")
    source.unlink()
    params = _base_params(
        data_dir,
        ["inputs/dem.zip"],
        output_dir="outputs/imagery/run1",
        dataKind="raster",
        targetFormat="geotiff",
        targetSrid=4490,
    )
    _, ctx, _, output_dir = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    assert sorted(path.name for path in output_dir.iterdir()) == ["dem.tif", "task-meta.json"]
    assert _gdalinfo(gdal_bin_dir, output_dir / "dem.tif")["stac"]["proj:epsg"] == 4490
    assert result["summary"]["inputFormat"] == ["geotiff"]
    assert result["srid"] == 4490
    assert result["bbox"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=0.05)


def test_raster_missing_crs_requires_source_srid(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    """VRT 带仿射变换但无 CRS：未提供 sourceSrid 时在 gdalwarp 前报错，提供后可正常重投影。"""

    _require_format(gdal_bin_dir, "gdalinfo", "GTiff")
    _require_format(gdal_bin_dir, "gdalinfo", "VRT")
    data_dir, inputs = _workspace(tmp_path)
    base = create_geotiff(
        gdal_bin_dir, tmp_path / "base" / "base.tif", width=16, height=12, bands=1
    )
    vrt = inputs / "raw.vrt"
    run_gdal_tool(gdal_bin_dir, ["gdal_translate", "-of", "VRT", str(base), str(vrt)])
    text = vrt.read_text(encoding="utf-8")
    stripped = re.sub(r"<SRS\b[^>]*>.*?</SRS>\s*", "", text, flags=re.DOTALL)
    assert stripped != text
    vrt.write_text(stripped, encoding="utf-8")
    info = _gdalinfo(gdal_bin_dir, vrt)
    assert not (info.get("coordinateSystem") or {}).get("wkt")
    assert info.get("geoTransform")
    params = _base_params(
        data_dir,
        ["inputs/raw.vrt"],
        output_dir="outputs/imagery/run1",
        dataKind="raster",
        targetFormat="geotiff",
        targetSrid=3857,
    )
    ctx, _ = _make_ctx(gdal_settings, params=params)
    with pytest.raises(HandlerError) as excinfo:
        ToolboxFormatReprojectHandler().run(ctx)
    assert "缺少坐标系" in str(excinfo.value) and "sourceSrid" in str(excinfo.value)

    recording = _RecordingRunner(GdalRunner(settings=gdal_settings))
    override_params = _base_params(
        data_dir,
        ["inputs/raw.vrt"],
        output_dir="outputs/imagery/run2",
        dataKind="raster",
        targetFormat="geotiff",
        targetSrid=3857,
        sourceSrid=4326,
    )
    _, ok_ctx, _, output_dir = _run_handler(
        gdal_settings, params=override_params, runner=recording, job_id=2
    )
    result = ok_ctx.result_json
    assert _gdalinfo(gdal_bin_dir, output_dir / "raw.tif")["stac"]["proj:epsg"] == 3857
    warp_calls = [call for call in recording.calls if call and call[0] == "gdalwarp"]
    assert len(warp_calls) == 1
    assert warp_calls[0][warp_calls[0].index("-s_srs") + 1] == "EPSG:4326"
    assert result["summary"]["sourceSrid"] == 4326
    assert result["bbox"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=0.05)
    assert result["warnings"] == []


def test_raster_encoding_parameter_is_ignored_with_warning(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "gdalinfo", "GTiff")
    data_dir, inputs = _workspace(tmp_path)
    create_geotiff(gdal_bin_dir, inputs / "dem.tif", width=12, height=8)
    params = _base_params(
        data_dir,
        ["inputs/dem.tif"],
        output_dir="outputs/imagery/run1",
        dataKind="raster",
        targetFormat="geotiff",
        targetSrid=3857,
        encoding="GBK",
    )
    _, ctx, _, _ = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    assert result["summary"]["effectiveEncoding"] is None
    assert any("不使用 encoding 参数" in item for item in result["warnings"])


def test_register_vector_batch_uploads_all_outputs(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "GPKG")
    _require_format(gdal_bin_dir, "ogrinfo", "GeoJSON")
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "a.geojson", _polygon_feature_collection("a"))
    write_geojson(inputs / "b.geojson", _point_feature_collection("b", 118.0, 41.0))
    repo = InMemoryRepository()
    repo.add_dataset(7, category="vector", status="processing")
    storage = FakeStorage()
    params = _base_params(
        data_dir,
        ["inputs"],
        dataKind="vector",
        targetFormat="gpkg",
        targetSrid=3857,
        registerAsDataset=True,
        targetDatasetId=7,
    )
    update, ctx, _, output_dir = _run_handler(
        gdal_settings, params=params, repo=repo, storage=storage
    )
    result = ctx.result_json
    assert update.status == "ready"
    assert update.artifact_key == "toolbox/7/a.gpkg"
    assert result["artifactKey"] == "toolbox/7/a.gpkg"
    assert storage.directory_upload_calls
    call = storage.directory_upload_calls[0]
    assert call["prefix"] == "toolbox/7"
    assert call["keys"] == ["toolbox/7/a.gpkg", "toolbox/7/b.gpkg"]
    assert (output_dir / "a.gpkg").is_file() and (output_dir / "b.gpkg").is_file()
    assert (output_dir / "task-meta.json").is_file()


# ----------------------------------------------------------------------
# 校验、安全与取消
# ----------------------------------------------------------------------
def test_invalid_params_fail_before_any_gdal_call(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "a.geojson", _polygon_feature_collection())
    exploding = _ExplodingRunner()
    invalid_combinations = [
        {"dataKind": "tiles"},
        {"dataKind": "vector", "targetFormat": "geotiff"},
        {"dataKind": "raster", "targetFormat": "shp"},
        {"dataKind": "raster", "targetFormat": "cog", "targetSrid": 1999},
        {"targetSrid": 100001},
        {"sourceSrid": 1},
        {"encoding": "UTF-8;rm -rf /"},
    ]
    for tool_params in invalid_combinations:
        params = _base_params(data_dir, ["inputs/a.geojson"], **tool_params)
        ctx, _ = _make_ctx(settings, params=params, runner=exploding)
        with pytest.raises(HandlerError):
            ToolboxFormatReprojectHandler().run(ctx)
    assert exploding.calls == []


def test_input_path_traversal_rejected_before_gdal(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    data_dir, _ = _workspace(tmp_path)
    write_geojson(tmp_path / "outside.geojson", _polygon_feature_collection())
    exploding = _ExplodingRunner()
    params = _base_params(data_dir, ["../outside.geojson"], dataKind="vector", targetFormat="gpkg")
    ctx, _ = _make_ctx(settings, params=params, runner=exploding)
    with pytest.raises(HandlerError) as excinfo:
        ToolboxFormatReprojectHandler().run(ctx)
    assert "inputPaths" in str(excinfo.value) or "上级跳转" in str(excinfo.value)
    assert exploding.calls == []


def test_empty_input_directory_raises(tmp_path: Path, gdal_settings: Any) -> None:
    data_dir, inputs = _workspace(tmp_path)
    (inputs / "empty").mkdir()
    (inputs / "empty" / "readme.txt").write_text("nothing", encoding="utf-8")
    for data_kind, keyword in (
        ("vector", "未找到可转换的矢量文件"),
        ("raster", "未找到可转换的栅格文件"),
    ):
        params = _base_params(data_dir, ["inputs/empty"], dataKind=data_kind)
        ctx, _ = _make_ctx(gdal_settings, params=params)
        with pytest.raises(HandlerError, match=keyword):
            ToolboxFormatReprojectHandler().run(ctx)


@pytest.mark.parametrize(
    "source_value",
    ["/vsicurl/https://example.invalid/dem.tif", "https://example.invalid/dem.tif"],
)
def test_vrt_with_virtual_or_remote_source_is_rejected_before_gdal(
    tmp_path: Path, source_value: str
) -> None:
    settings = make_settings(tmp_path)
    data_dir, inputs = _workspace(tmp_path)
    vrt = inputs / "evil.vrt"
    vrt.write_text(
        "\n".join(
            [
                '<VRTDataset rasterXSize="10" rasterYSize="10">',
                '  <VRTRasterBand dataType="Byte" band="1">',
                "    <SimpleSource>",
                f'      <SourceFilename relativeToVRT="0">{source_value}</SourceFilename>',
                "      <SourceBand>1</SourceBand>",
                "    </SimpleSource>",
                "  </VRTRasterBand>",
                "</VRTDataset>",
            ]
        ),
        encoding="utf-8",
    )
    exploding = _ExplodingRunner()
    params = _base_params(
        data_dir, ["inputs/evil.vrt"], dataKind="raster", targetFormat="geotiff", targetSrid=3857
    )
    ctx, _ = _make_ctx(settings, params=params, runner=exploding)
    with pytest.raises(HandlerError) as excinfo:
        ToolboxFormatReprojectHandler().run(ctx)
    message = str(excinfo.value)
    assert "虚拟路径" in message or "远程地址" in message
    assert exploding.calls == [], "VRT 安全校验必须先于任何 GDAL 调用"


def test_local_vrt_with_relative_source_is_allowed(tmp_path: Path) -> None:
    from gis_processor.handlers.toolbox_vector_common import assert_vrt_is_local

    vrt = tmp_path / "local.vrt"
    vrt.write_text(
        '<VRTDataset rasterXSize="2" rasterYSize="2">'
        '<VRTRasterBand dataType="Byte" band="1"><SimpleSource>'
        '<SourceFilename relativeToVRT="1">dem.tif</SourceFilename>'
        "</SimpleSource></VRTRasterBand></VRTDataset>",
        encoding="utf-8",
    )
    assert_vrt_is_local(vrt)  # 不抛出即通过


def test_canceled_job_raises_task_canceled(tmp_path: Path, gdal_settings: Any) -> None:
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "a.geojson", _polygon_feature_collection())
    params = _base_params(data_dir, ["inputs/a.geojson"], dataKind="vector", targetFormat="gpkg")
    cancel = threading.Event()
    cancel.set()
    ctx, _ = _make_ctx(gdal_settings, params=params, cancel_event=cancel)
    with pytest.raises(TaskCanceledError):
        ToolboxFormatReprojectHandler().run(ctx)


def test_cancel_during_gdal_call_propagates_task_canceled(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_format(gdal_bin_dir, "ogrinfo", "GeoJSON")
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "a.geojson", _polygon_feature_collection())
    cancel = threading.Event()
    runner = _CancelingRunner(GdalRunner(settings=gdal_settings, cancel_event=cancel), cancel)
    params = _base_params(data_dir, ["inputs/a.geojson"], dataKind="vector", targetFormat="gpkg")
    ctx, _ = _make_ctx(gdal_settings, params=params, runner=runner, cancel_event=cancel)
    with pytest.raises(TaskCanceledError):
        ToolboxFormatReprojectHandler().run(ctx)
