"""``toolbox_dem_contour``：从单幅 DEM 提取等高线矢量。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from gis_processor.handlers.base import (
    HandlerError,
    JobContext,
    JobHandler,
    TaskCanceledError,
)
from gis_processor.handlers.gdal_utils import BBox
from gis_processor.handlers.toolbox_core import (
    expand_toolbox_inputs,
    finalize_toolbox_job,
    find_toolbox_files,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_params import parse_choice, parse_float
from gis_processor.handlers.toolbox_raster_common import probe_raster
from gis_processor.handlers.toolbox_vector_common import (
    WGS84_SRID,
    inspect_vector,
    transform_extent_to_wgs84,
    union_bboxes,
    write_deterministic_zip,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

DEM_SUFFIXES: tuple[str, ...] = (".tif", ".tiff", ".img", ".dem", ".hgt", ".vrt")
OUTPUT_FORMATS: tuple[str, ...] = ("gpkg", "geojson", "shp")
_DRIVERS = {"gpkg": "GPKG", "geojson": "GeoJSON", "shp": "ESRI Shapefile"}
_ELEVATION_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_SHP_SIDECARS = (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx")


@dataclass(frozen=True, slots=True)
class DemContourParams:
    interval: float
    elevation_field: str
    output_format: str


def parse_dem_contour_params(params: Any) -> DemContourParams:
    if not isinstance(params, Mapping):
        raise HandlerError("toolbox_dem_contour 参数必须是 JSON 对象")
    interval = parse_float(params, "interval", 50.0, minimum=0.0, exclusive_minimum=True)
    assert interval is not None  # 默认值非空
    raw_field = params.get("elevationField", params.get("elevation_field", "elevation"))
    if raw_field is None or (isinstance(raw_field, str) and not raw_field.strip()):
        elevation_field = "elevation"
    elif isinstance(raw_field, str):
        elevation_field = raw_field.strip()
    else:
        raise HandlerError("参数 elevationField 必须是字符串")
    if not _ELEVATION_FIELD_RE.fullmatch(elevation_field):
        raise HandlerError(
            "参数 elevationField 必须匹配 ^[A-Za-z_][A-Za-z0-9_]{0,63}$"
            f"（仅字母/下划线开头，后接字母/数字/下划线，最长 64 字符），收到 {raw_field!r}"
        )
    return DemContourParams(
        interval=interval,
        elevation_field=elevation_field,
        output_format=parse_choice(params, "outputFormat", "gpkg", OUTPUT_FORMATS),
    )


def _output_name(output_format: str, elevation_field: str) -> str:
    if output_format == "gpkg":
        return "contours.gpkg"
    if output_format == "geojson":
        return "contours.geojson"
    return "contours.shp"


def _cleanup_target(tb: Any, output_format: str) -> None:
    for suffix in _SHP_SIDECARS if output_format == "shp" else (".gpkg", ".geojson"):
        candidate = tb.output_dir / f"contours{suffix}"
        if candidate.is_file():
            candidate.unlink()
    bundle = tb.output_dir / "contours.zip"
    if bundle.is_file():
        bundle.unlink()


class ToolboxDemContourHandler(JobHandler):
    """DEM 等高线提取（``toolbox_dem_contour``，重型队列）。"""

    job_type = "toolbox_dem_contour"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        params = parse_dem_contour_params(ctx.job.params_json)
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(4)
        roots = expand_toolbox_inputs(ctx, tb)
        dems = find_toolbox_files(roots, DEM_SUFFIXES)
        if not dems:
            raise HandlerError(
                "未在输入路径中找到地形 DEM 文件（支持 .tif/.tiff/.img/.dem/.hgt/.vrt）；"
                "请检查 inputPaths 是否包含 DEM 文件、目录或包含 DEM 的 ZIP"
            )
        if len(dems) != 1:
            raise HandlerError(
                f"toolbox_dem_contour 仅支持单个 DEM 输入，当前找到 {len(dems)} 个；"
                "多幅 DEM 请先使用 toolbox_terrain_mosaic 镶嵌"
            )
        dem = dems[0]
        source_probe = probe_raster(ctx, dem, label="地形 DEM")
        warnings: list[str] = list(source_probe.warnings)
        if source_probe.bbox is None:  # pragma: no cover - probe_raster 已校验
            raise HandlerError("地形 DEM 缺少有效的 WGS84 范围")
        ctx.report_progress(12)

        output_name = _output_name(params.output_format, params.elevation_field)
        output_path = tb.output_dir / output_name
        _cleanup_target(tb, params.output_format)
        command = [
            "gdal_contour",
            "-of",
            _DRIVERS[params.output_format],
            "-a",
            params.elevation_field,
            "-i",
            repr(float(params.interval)),
            "-nln",
            "contours",
        ]
        if params.output_format == "shp":
            command += ["-lco", "ENCODING=UTF-8"]
            if len(params.elevation_field) > 10:
                warnings.append(
                    "Shapefile 属性字段名最多 10 个字符，"
                    f"elevationField={params.elevation_field!r} 可能被驱动截断"
                )
        elif params.output_format == "geojson":
            command += ["-lco", "RFC7946=YES"]
        command += [str(dem), str(output_path)]
        ctx.report_progress(20)
        try:
            ctx.run_gdal(command)
        except TaskCanceledError:
            raise
        except HandlerError as exc:
            raise HandlerError(f"gdal_contour 提取等高线失败: {exc}") from exc
        if not output_path.is_file() or output_path.stat().st_size <= 0:
            raise HandlerError("gdal_contour 未生成有效的等高线文件")
        ctx.report_progress(55)
        ctx.check_cancelled()

        try:
            info = inspect_vector(ctx, output_path)
        except HandlerError as exc:
            raise HandlerError(f"无法解析等高线矢量产物: {exc}") from exc
        spatial_layers = info.spatial_layers
        feature_count = sum(layer.feature_count or 0 for layer in spatial_layers)
        if feature_count == 0:
            raise HandlerError(
                "DEM 未生成任何等高线（高程范围可能小于 interval 或全部为 NoData），"
                "请调整 interval 后重试"
            )
        if any(layer.feature_count is None for layer in spatial_layers):
            warnings.append("部分输出图层的要素数无法确定，已按可读取的要素数统计")

        srids = {layer.srid for layer in spatial_layers if layer.srid is not None}
        actual_srid = next(iter(srids)) if len(srids) == 1 else None
        if actual_srid is None:
            if source_probe.srid is not None and params.output_format != "geojson":
                actual_srid = source_probe.srid
                warnings.append(f"输出未报告确定的 EPSG，按源 DEM 坐标系 EPSG:{actual_srid} 记录")
            else:
                warnings.append("输出未报告确定的 EPSG，srid 记为 null")
        job_srid = actual_srid

        bbox_values: list[BBox | None] = []
        for layer in spatial_layers:
            if layer.extent is None:
                continue
            if params.output_format == "geojson" and layer.srid is None:
                warnings.append(f"图层 {layer.name} 未报告坐标系，无法换算 WGS84 范围")
                continue
            layer_srid = layer.srid if layer.srid is not None else actual_srid
            if layer_srid is None:
                warnings.append(f"图层 {layer.name} 缺少坐标系，无法换算 WGS84 范围")
                continue
            try:
                bbox_values.append(transform_extent_to_wgs84(ctx, layer.extent, layer_srid))
            except HandlerError as exc:
                warnings.append(f"图层 {layer.name} 范围换算失败: {exc}")
        bbox = union_bboxes(bbox_values)
        if bbox is None:
            warnings.append("无法计算等高线产物的 WGS84 范围，本次不回写 bbox")

        primary = output_name
        bundle_name: str | None = None
        if params.output_format == "shp":
            sidecars: list[str] = []
            for suffix in _SHP_SIDECARS:
                candidate = output_path.with_suffix(suffix)
                if candidate.is_file() and candidate.stat().st_size > 0:
                    sidecars.append(candidate.name)
            required = {".shp", ".shx", ".dbf"}
            missing = sorted(
                suffix for suffix in required if not output_path.with_suffix(suffix).is_file()
            )
            if missing:
                raise HandlerError(
                    f"Shapefile 输出不完整（缺少 {', '.join(missing)}）: {output_name}"
                )
            if not output_path.with_suffix(".prj").is_file():
                warnings.append(f"Shapefile {output_name} 未生成 .prj，坐标系可能未写入")
            bundle_name = "contours.zip"
            write_deterministic_zip(
                tb.output_dir / bundle_name,
                [(name, tb.output_dir / name) for name in sorted(sidecars)],
            )
            primary = bundle_name

        ctx.report_progress(78)
        summary: dict[str, Any] = {
            "operation": "contour",
            "inputCount": 1,
            "interval": params.interval,
            "elevationField": params.elevation_field,
            "outputFormat": params.output_format,
            "featureCount": feature_count,
            "layerCount": len(info.layers),
            "layers": [
                {
                    "name": layer.name,
                    "featureCount": layer.feature_count,
                    "srid": layer.srid,
                }
                for layer in info.layers
            ],
            "bboxSrid": WGS84_SRID if bbox is not None else None,
            "primaryFile": primary,
            "sourceSrid": source_probe.srid,
            "srid": job_srid,
            "bbox": list(bbox) if bbox is not None else None,
        }
        if bundle_name is not None:
            summary["bundle"] = bundle_name
        _LOGGER.info(
            "toolbox_dem_contour.completed",
            jobId=tb.job_id,
            interval=params.interval,
            featureCount=feature_count,
            outputFormat=params.output_format,
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bbox,
            srid=job_srid,
            warnings=list(dict.fromkeys(warnings)),
            primary_file=primary,
        )


__all__ = [
    "DEM_SUFFIXES",
    "OUTPUT_FORMATS",
    "DemContourParams",
    "ToolboxDemContourHandler",
    "parse_dem_contour_params",
]
