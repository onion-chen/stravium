"""``toolbox_terrain_mosaic``：多幅 DEM 镶嵌为连续 GeoTIFF。"""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.toolbox_core import (
    expand_toolbox_inputs,
    finalize_toolbox_job,
    find_toolbox_files,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_params import parse_choice, parse_float
from gis_processor.handlers.toolbox_raster_common import (
    build_mosaic,
    probe_raster,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

TERRAIN_SUFFIXES: tuple[str, ...] = (".tif", ".tiff", ".img", ".dem", ".hgt", ".vrt")
RESAMPLINGS: tuple[str, ...] = ("nearest", "bilinear", "cubic", "average")
MAX_INPUT_DEMS = 256
OUTPUT_NAME = "terrain_mosaic.tif"


@dataclass(frozen=True, slots=True)
class TerrainMosaicParams:
    resampling: str
    nodata: float


def parse_terrain_mosaic_params(params: Any) -> TerrainMosaicParams:
    if not isinstance(params, Mapping):
        raise HandlerError("toolbox_terrain_mosaic 参数必须是 JSON 对象")
    nodata = parse_float(params, "nodata", -9999.0)
    if nodata is None:  # pragma: no cover - default 非空
        nodata = -9999.0
    return TerrainMosaicParams(
        resampling=parse_choice(params, "resampling", "bilinear", RESAMPLINGS),
        nodata=nodata,
    )


class ToolboxTerrainMosaicHandler(JobHandler):
    """地形镶嵌（``toolbox_terrain_mosaic``，重型队列）。"""

    job_type = "toolbox_terrain_mosaic"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        raw = ctx.job.params_json
        params = parse_terrain_mosaic_params(raw)
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(4)
        roots = expand_toolbox_inputs(ctx, tb)
        sources = find_toolbox_files(roots, TERRAIN_SUFFIXES)
        if not sources:
            raise HandlerError(
                "未在输入路径中找到地形 DEM 文件（支持 .tif/.tiff/.img/.dem/.hgt/.vrt）；"
                "请检查 inputPaths 是否包含 DEM 文件、目录或包含 DEM 的 ZIP"
            )
        if len(sources) > MAX_INPUT_DEMS:
            raise HandlerError(
                f"输入 DEM 数量 {len(sources)} 超过上限 {MAX_INPUT_DEMS}，请拆分任务后重试"
            )
        warnings: list[str] = []
        source_probe = probe_raster(ctx, sources[0], label="地形 DEM")
        warnings.extend(source_probe.warnings)
        ctx.report_progress(12)

        work_dir = ctx.scratch_dir / "terrain_mosaic"
        if work_dir.exists():
            shutil.rmtree(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        target = tb.output_dir / OUTPUT_NAME
        probe = build_mosaic(
            ctx,
            sources,
            target,
            resampling=params.resampling,
            nodata=params.nodata,
            label="地形 DEM",
            warnings=warnings,
        )
        warnings.extend(probe.warnings)
        if probe.bbox is None:  # pragma: no cover - probe_raster 已校验
            raise HandlerError("地形镶嵌结果缺少有效的 WGS84 范围")
        ctx.check_cancelled()
        summary: dict[str, Any] = {
            "operation": "mosaic",
            "inputCount": len(sources),
            "mosaicked": len(sources) > 1,
            "mosaicSourceCount": len(sources),
            "outputFormat": "geotiff",
            "fileCount": 1,
            "resampling": params.resampling,
            "nodata": params.nodata,
            "srid": probe.srid if probe.srid is not None else source_probe.srid,
            "sourceSrid": source_probe.srid,
            "bbox": [float(value) for value in probe.bbox],
            "width": probe.width,
            "height": probe.height,
            "bandCount": probe.band_count,
            "dataType": probe.data_type,
            "georeferenced": True,
            "primaryFile": OUTPUT_NAME,
        }
        ctx.report_progress(84)
        _LOGGER.info(
            "toolbox_terrain_mosaic.completed",
            jobId=tb.job_id,
            inputCount=len(sources),
            width=probe.width,
            height=probe.height,
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=probe.bbox,
            srid=summary["srid"],
            warnings=list(dict.fromkeys(warnings)),
            primary_file=OUTPUT_NAME,
        )


__all__ = [
    "OUTPUT_NAME",
    "RESAMPLINGS",
    "TERRAIN_SUFFIXES",
    "TerrainMosaicParams",
    "ToolboxTerrainMosaicHandler",
    "parse_terrain_mosaic_params",
]
