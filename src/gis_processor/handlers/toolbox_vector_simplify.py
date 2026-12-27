"""``toolbox_vector_simplify``：按容差简化单份矢量数据并保留属性。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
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
from gis_processor.handlers.toolbox_params import parse_bool, parse_choice, parse_float
from gis_processor.handlers.toolbox_vector_common import (
    WGS84_SRID,
    LayerInfo,
    VectorInfo,
    inspect_vector,
    sanitize_layer_name,
    sanitize_name,
    transform_extent_to_wgs84,
    union_bboxes,
    write_deterministic_zip,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

SIMPLIFY_INPUT_SUFFIXES: tuple[str, ...] = (".shp", ".gpkg", ".geojson", ".json")
OUTPUT_FORMATS: tuple[str, ...] = ("gpkg", "geojson", "shp")
_OUTPUT_DRIVERS = {
    "gpkg": "GPKG",
    "geojson": "GeoJSON",
    "shp": "ESRI Shapefile",
}
_OUTPUT_EXTENSIONS = {"gpkg": ".gpkg", "geojson": ".geojson", "shp": ".shp"}
_SHP_SIDECARS = (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx")
_OGR_GEOMETRY_TYPES: dict[str, str] = {
    "Point": "POINT",
    "LineString": "LINESTRING",
    "Polygon": "POLYGON",
    "MultiPoint": "MULTIPOINT",
    "MultiLineString": "MULTILINESTRING",
    "MultiPolygon": "MULTIPOLYGON",
    "GeometryCollection": "GEOMETRYCOLLECTION",
    "CircularString": "CIRCULARSTRING",
    "CompoundCurve": "COMPOUNDCURVE",
    "CurvePolygon": "CURVEPOLYGON",
    "MultiCurve": "MULTICURVE",
    "MultiSurface": "MULTISURFACE",
}
_LAYER_NAME_SAFE_RE = re.compile(r"[^A-Za-z0-9_.\-\u4e00-\u9fa5]+")


@dataclass(frozen=True, slots=True)
class VectorSimplifyParams:
    tolerance: float
    preserve_topology: bool
    output_format: str


@dataclass(frozen=True, slots=True)
class SimplifyLayerPlan:
    source_layer: LayerInfo
    output_name: str
    output_layer_name: str
    append: bool


@dataclass(frozen=True, slots=True)
class SimplifyOutputPlan:
    output_name: str
    layers: tuple[SimplifyLayerPlan, ...]


def parse_vector_simplify_params(params: Any) -> VectorSimplifyParams:
    if not isinstance(params, Mapping):
        raise HandlerError("toolbox_vector_simplify 参数必须是 JSON 对象")
    tolerance = parse_float(params, "tolerance", 0.0001, minimum=0.0, exclusive_minimum=True)
    assert tolerance is not None
    return VectorSimplifyParams(
        tolerance=tolerance,
        preserve_topology=parse_bool(params, "preserveTopology", True),
        output_format=parse_choice(params, "outputFormat", "gpkg", OUTPUT_FORMATS),
    )


def _safe_layer_name(raw: str, *, fallback: str) -> str:
    candidate = _LAYER_NAME_SAFE_RE.sub("_", raw.strip()).strip("._")
    return candidate[:80] or fallback


def plan_simplify_outputs(
    source: Path, info: VectorInfo, output_format: str
) -> list[SimplifyOutputPlan]:
    """规划输出文件与图层：GPKG 合并保留多层；GeoJSON/SHP 逐层拆分。"""

    spatial = list(info.spatial_layers)
    if not spatial:
        raise HandlerError("输入矢量数据不含带几何的图层，无法简化")
    base = sanitize_name(source.stem, fallback="vector")
    if output_format == "gpkg":
        layers = tuple(
            SimplifyLayerPlan(
                source_layer=layer,
                output_name=f"{base}.gpkg",
                output_layer_name=layer.name,
                append=index > 0,
            )
            for index, layer in enumerate(spatial)
        )
        return [SimplifyOutputPlan(output_name=f"{base}.gpkg", layers=layers)]

    extension = _OUTPUT_EXTENSIONS[output_format]
    used: set[str] = set()
    plans: list[SimplifyOutputPlan] = []
    for layer in spatial:
        if len(spatial) == 1:
            stem = base
        else:
            layer_part = _safe_layer_name(
                sanitize_layer_name(layer.name, fallback="layer", max_length=40),
                fallback="layer",
            )
            stem = f"{base}__{layer_part}"
        candidate = stem
        index = 2
        while candidate.lower() in used:
            candidate = f"{stem}_{index}"
            index += 1
        used.add(candidate.lower())
        output_name = f"{candidate}{extension}"
        plans.append(
            SimplifyOutputPlan(
                output_name=output_name,
                layers=(
                    SimplifyLayerPlan(
                        source_layer=layer,
                        output_name=output_name,
                        output_layer_name=candidate,
                        append=False,
                    ),
                ),
            )
        )
    return plans


def build_simplify_command(
    *,
    source: Path,
    plan: SimplifyLayerPlan,
    output_path: Path,
    driver: str,
    tolerance: float,
    preserve_topology: bool,
) -> list[str]:
    """构造 ``ogr2ogr`` 简化命令；保留拓扑时用 SQLite GEOS 函数。"""

    command = ["ogr2ogr", "-f", driver]
    if plan.append:
        command += ["-update", "-append"]
    command += [str(output_path), str(source)]
    layer = plan.source_layer
    if preserve_topology:
        geometry_column = layer.geometry_field or "geometry"
        escaped_layer = layer.name.replace('"', '""')
        sql = (
            f"SELECT ST_SimplifyPreserveTopology({geometry_column}, {float(tolerance)!r}) "
            f'AS geometry, * FROM "{escaped_layer}"'
        )
        command += ["-dialect", "SQLITE", "-sql", sql, "-nln", plan.output_layer_name]
    else:
        command += [
            "-simplify",
            repr(float(tolerance)),
            "-nln",
            plan.output_layer_name,
        ]
    geometry_type = _OGR_GEOMETRY_TYPES.get(layer.geometry_type or "")
    if geometry_type is not None:
        command += ["-nlt", geometry_type]
    if driver == "ESRI Shapefile":
        command += ["-lco", "ENCODING=UTF-8"]
    return command


def _remove_output(tb: Any, output_name: str) -> None:
    target = tb.output_dir / output_name
    candidates = [target]
    if target.suffix.lower() == ".shp":
        candidates += [target.with_suffix(suffix) for suffix in _SHP_SIDECARS]
    for path in candidates:
        if path.is_file():
            path.unlink()


def _layer_srid(layers: Sequence[LayerInfo], fallback: int | None) -> int | None:
    known = {layer.srid for layer in layers if layer.srid is not None}
    if len(known) == 1:
        return next(iter(known))
    return fallback


class ToolboxVectorSimplifyHandler(JobHandler):
    """矢量抽稀简化（``toolbox_vector_simplify``，重型队列）。"""

    job_type = "toolbox_vector_simplify"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        params = parse_vector_simplify_params(ctx.job.params_json)
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(4)
        roots = expand_toolbox_inputs(ctx, tb)
        sources = find_toolbox_files(roots, SIMPLIFY_INPUT_SUFFIXES)
        if not sources:
            raise HandlerError(
                "未在输入路径中找到矢量文件（支持 .shp/.gpkg/.geojson/.json）；"
                "请检查 inputPaths 是否包含矢量文件、目录或包含矢量的 ZIP"
            )
        if len(sources) != 1:
            raise HandlerError(
                f"toolbox_vector_simplify 仅支持单个矢量文件输入，当前找到 {len(sources)} 个；"
                "请分别提交或先合并为一个 GeoPackage"
            )
        source = sources[0]
        info = inspect_vector(ctx, source)
        if not info.spatial_layers:
            raise HandlerError("输入矢量数据不含带几何的图层，无法简化")
        warnings: list[str] = (
            [
                f"输入 {source.name} 含 "
                f"{len(info.layers) - len(info.spatial_layers)} 个无几何图层，已跳过"
            ]
            if len(info.layers) > len(info.spatial_layers)
            else []
        )
        ctx.report_progress(12)

        output_plans = plan_simplify_outputs(source, info, params.output_format)
        driver = _OUTPUT_DRIVERS[params.output_format]
        for plan in output_plans:
            _remove_output(tb, plan.output_name)
        ctx.check_cancelled()

        outputs: list[dict[str, Any]] = []
        output_bboxes: list[BBox | None] = []
        resolved_srids: set[int] = set()
        input_feature_count = sum(layer.feature_count or 0 for layer in info.spatial_layers)
        output_feature_count = 0
        shp_files: list[str] = []
        logical_outputs: list[str] = []
        total_layers = sum(len(plan.layers) for plan in output_plans)
        layer_index = 0

        for output_plan in output_plans:
            output_path = tb.output_dir / output_plan.output_name
            for layer_plan in output_plan.layers:
                ctx.check_cancelled()
                command = build_simplify_command(
                    source=source,
                    plan=layer_plan,
                    output_path=output_path,
                    driver=driver,
                    tolerance=params.tolerance,
                    preserve_topology=params.preserve_topology,
                )
                try:
                    ctx.run_gdal(command)
                except TaskCanceledError:
                    raise
                except HandlerError as exc:
                    raise HandlerError(
                        f"简化图层 {layer_plan.source_layer.name} 失败: {exc}"
                    ) from exc
                layer_index += 1
                ctx.report_progress(20 + int(45 * layer_index / max(1, total_layers)))
            if not output_path.is_file() or output_path.stat().st_size <= 0:
                raise HandlerError(f"简化未生成有效输出文件: {output_plan.output_name}")

            try:
                out_info = inspect_vector(ctx, output_path)
            except HandlerError as exc:
                raise HandlerError(f"无法解析简化结果 {output_plan.output_name}: {exc}") from exc
            out_spatial = list(out_info.spatial_layers)
            if not out_spatial:
                raise HandlerError(f"简化结果不含带几何图层: {output_plan.output_name}")
            out_features = sum(layer.feature_count or 0 for layer in out_spatial)
            output_feature_count += out_features
            expected_features = (
                sum(layer.source_layer.feature_count or 0 for layer in output_plan.layers)
                if output_plan.layers
                else 0
            )
            if expected_features and out_features != expected_features:
                warnings.append(
                    f"输出 {output_plan.output_name} 要素数 {out_features} 与输入图层合计 "
                    f"{expected_features} 不一致"
                )
            fallback_srid = next(
                (
                    layer.source_layer.srid
                    for layer in output_plan.layers
                    if layer.source_layer.srid is not None
                ),
                None,
            )
            actual_srid = _layer_srid(out_spatial, fallback_srid)
            if actual_srid is not None:
                resolved_srids.add(actual_srid)
            layer_bboxes: list[BBox | None] = []
            layer_entries: list[dict[str, Any]] = []
            for layer in out_spatial:
                layer_srid = layer.srid if layer.srid is not None else actual_srid
                if layer.extent is not None and layer_srid is not None:
                    try:
                        layer_bboxes.append(
                            transform_extent_to_wgs84(ctx, layer.extent, layer_srid)
                        )
                    except HandlerError as exc:
                        warnings.append(f"图层 {layer.name} 范围换算失败: {exc}")
                layer_entries.append(
                    {
                        "name": layer.name,
                        "featureCount": layer.feature_count,
                        "srid": layer.srid,
                        "geometryType": layer.geometry_type,
                    }
                )
            output_bboxes.extend(layer_bboxes)
            size_bytes = 0
            if params.output_format == "shp":
                for suffix in _SHP_SIDECARS:
                    companion = output_path.with_suffix(suffix)
                    if companion.is_file() and companion.stat().st_size > 0:
                        shp_files.append(companion.name)
                        size_bytes += companion.stat().st_size
                if not output_path.with_suffix(".prj").is_file():
                    warnings.append(
                        f"Shapefile {output_plan.output_name} 未生成 .prj，坐标系可能未写入"
                    )
            else:
                size_bytes = output_path.stat().st_size
            outputs.append(
                {
                    "path": output_plan.output_name,
                    "format": params.output_format,
                    "srid": actual_srid,
                    "featureCount": out_features,
                    "layerCount": len(out_spatial),
                    "layers": layer_entries,
                    "sizeBytes": size_bytes,
                }
            )
            logical_outputs.append(output_plan.output_name)

        if not logical_outputs:
            raise HandlerError("没有生成任何简化结果")
        primary = logical_outputs[0]
        bundle_name: str | None = None
        if params.output_format == "shp":
            base = sanitize_name(source.stem, fallback="vector")
            bundle_name = f"{base}.zip" if len(output_plans) == 1 else f"{base}_shp.zip"
            write_deterministic_zip(
                tb.output_dir / bundle_name,
                [(name, tb.output_dir / name) for name in sorted(shp_files)],
            )
            primary = bundle_name

        bbox = union_bboxes(output_bboxes)
        if bbox is None:
            warnings.append("无法计算简化结果的 WGS84 范围，本次不回写 bbox")
        sorted_srids = sorted(resolved_srids)
        job_srid = sorted_srids[0] if len(sorted_srids) == 1 else None
        if len(sorted_srids) > 1:
            warnings.append(
                "多个输出图层坐标系不一致（"
                + "、".join(f"EPSG:{item}" for item in sorted_srids)
                + "），srid 记为 null"
            )
        ctx.report_progress(78)
        summary: dict[str, Any] = {
            "operation": "simplify",
            "inputCount": 1,
            "outputCount": len(output_plans),
            "tolerance": params.tolerance,
            "preserveTopology": params.preserve_topology,
            "method": (
                "ST_SimplifyPreserveTopology"
                if params.preserve_topology
                else "OGR -simplify (Douglas-Peucker)"
            ),
            "outputFormat": params.output_format,
            "inputFeatureCount": input_feature_count,
            "featureCount": output_feature_count,
            "outputs": outputs,
            "outputSrids": sorted_srids,
            "bboxSrid": WGS84_SRID if bbox is not None else None,
            "primaryFile": primary,
        }
        if bundle_name is not None:
            summary["bundle"] = bundle_name
        _LOGGER.info(
            "toolbox_vector_simplify.completed",
            jobId=tb.job_id,
            tolerance=params.tolerance,
            preserveTopology=params.preserve_topology,
            outputCount=len(output_plans),
            featureCount=output_feature_count,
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
    "OUTPUT_FORMATS",
    "SIMPLIFY_INPUT_SUFFIXES",
    "SimplifyLayerPlan",
    "SimplifyOutputPlan",
    "ToolboxVectorSimplifyHandler",
    "VectorSimplifyParams",
    "build_simplify_command",
    "parse_vector_simplify_params",
    "plan_simplify_outputs",
]
