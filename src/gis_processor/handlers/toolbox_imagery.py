"""数据工坊影像单职责算子：切片、镶嵌、裁剪与去黑边。

控制面 v1.11 将原复合算子 ``toolbox_imagery_process`` 拆分为：

* ``toolbox_imagery_tiles``：单幅影像切 XYZ 瓦片（directory / zip / mbtiles）；
* ``toolbox_imagery_mosaic``：多幅影像镶嵌为 GeoTIFF 或 COG；
* ``toolbox_imagery_clip``：按 GeoJSON 范围裁剪为 GeoTIFF 或 COG；
* ``toolbox_imagery_nodata``：清除与边界连通的指定颜色黑边，可选生成 Alpha。

旧复合算子仍保留在 :mod:`toolbox_imagery_process` 以兼容历史任务重试；切片与
单图处理的核心 GDAL 流程在该模块中复用，本模块只补充单职责参数与输出约定。
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.toolbox_core import (
    ToolboxJob,
    expand_toolbox_inputs,
    finalize_toolbox_job,
    find_toolbox_files,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_imagery_process import (
    MAX_INPUT_RASTERS,
    RASTER_SUFFIXES,
    ImageryParams,
    ToolboxImageryProcessHandler,
    _write_clip_mask,
)
from gis_processor.handlers.toolbox_params import (
    parse_bool,
    parse_choice,
    parse_float,
    parse_int,
)
from gis_processor.handlers.toolbox_raster_common import (
    GDAL_ENV,
    build_mosaic,
    gdal_resampling,
    probe_raster,
    translate_geotiff_options,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

RESAMPLINGS: tuple[str, ...] = ("nearest", "bilinear", "cubic", "average")
TILE_FORMATS: tuple[str, ...] = ("png", "webp", "jpg")
TILE_PACKAGES: tuple[str, ...] = ("directory", "mbtiles", "zip")
RASTER_OUTPUT_FORMATS: tuple[str, ...] = ("geotiff", "cog")
_FORMAT_ALIASES = {"jpeg": "jpg", "tif": "geotiff", "tiff": "geotiff"}
_RESAMPLING_ALIASES = {"near": "nearest"}
_COG_OPTIONS: tuple[str, ...] = (
    "COMPRESS=DEFLATE",
    "OVERVIEWS=AUTO",
    "OVERVIEW_RESAMPLING=AVERAGE",
    "BIGTIFF=IF_SAFER",
)


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ImageryTileParams:
    min_zoom: int
    max_zoom: int
    image_format: str
    output_package: str
    resampling: str


@dataclass(frozen=True, slots=True)
class ImageryMosaicParams:
    output_format: str
    resampling: str
    nodata: float | None


@dataclass(frozen=True, slots=True)
class ImageryClipParams:
    clip_geojson_path: str
    output_format: str
    crop_to_cutline: bool


@dataclass(frozen=True, slots=True)
class ImageryNodataParams:
    nodata_value: int
    tolerance: int
    output_format: str
    add_alpha: bool


def _require_mapping(raw: Any, *, tool: str) -> Mapping[str, Any]:
    if not isinstance(raw, Mapping):
        raise HandlerError(f"{tool} 参数必须是 JSON 对象")
    return raw


def parse_imagery_tile_params(params: Any) -> ImageryTileParams:
    raw = _require_mapping(params, tool="toolbox_imagery_tiles")
    min_zoom = parse_int(raw, "minZoom", 0, minimum=0, maximum=22)
    max_zoom = parse_int(raw, "maxZoom", 16, minimum=0, maximum=22)
    if min_zoom > max_zoom:
        raise HandlerError(f"参数非法: minZoom={min_zoom} 不能大于 maxZoom={max_zoom}")
    return ImageryTileParams(
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        image_format=parse_choice(raw, "format", "png", TILE_FORMATS, aliases=_FORMAT_ALIASES),
        output_package=parse_choice(raw, "outputPackage", "directory", TILE_PACKAGES),
        resampling=parse_choice(
            raw, "resampling", "bilinear", RESAMPLINGS, aliases=_RESAMPLING_ALIASES
        ),
    )


def parse_imagery_mosaic_params(params: Any) -> ImageryMosaicParams:
    raw = _require_mapping(params, tool="toolbox_imagery_mosaic")
    return ImageryMosaicParams(
        output_format=parse_choice(
            raw, "outputFormat", "geotiff", RASTER_OUTPUT_FORMATS, aliases=_FORMAT_ALIASES
        ),
        resampling=parse_choice(
            raw, "resampling", "bilinear", RESAMPLINGS, aliases=_RESAMPLING_ALIASES
        ),
        nodata=parse_float(raw, "nodata", None),
    )


def parse_imagery_clip_params(params: Any) -> ImageryClipParams:
    raw = _require_mapping(params, tool="toolbox_imagery_clip")
    clip_raw = raw.get("clipGeoJsonPath", raw.get("clip_geojson_path"))
    if not isinstance(clip_raw, str) or not clip_raw.strip():
        raise HandlerError("请指定用于裁剪的范围文件 clipGeoJsonPath")
    return ImageryClipParams(
        clip_geojson_path=clip_raw.strip(),
        output_format=parse_choice(
            raw, "outputFormat", "geotiff", RASTER_OUTPUT_FORMATS, aliases=_FORMAT_ALIASES
        ),
        crop_to_cutline=parse_bool(raw, "cropToCutline", True),
    )


def parse_imagery_nodata_params(params: Any) -> ImageryNodataParams:
    raw = _require_mapping(params, tool="toolbox_imagery_nodata")
    return ImageryNodataParams(
        nodata_value=parse_int(raw, "nodataValue", 0, minimum=0, maximum=255),
        tolerance=parse_int(raw, "tolerance", 5, minimum=0, maximum=50),
        output_format=parse_choice(
            raw, "outputFormat", "geotiff", RASTER_OUTPUT_FORMATS, aliases=_FORMAT_ALIASES
        ),
        add_alpha=parse_bool(raw, "addAlpha", True),
    )


# ----------------------------------------------------------------------
# 公共执行辅助
# ----------------------------------------------------------------------


def _raw_params(ctx: JobContext) -> Mapping[str, Any]:
    raw = ctx.job.params_json
    if not isinstance(raw, Mapping):
        raise HandlerError("params_json 必须是 JSON 对象")
    return raw


def _prepare_rasters(ctx: JobContext, tb: ToolboxJob, *, single: bool, label: str) -> list[Path]:
    roots = expand_toolbox_inputs(ctx, tb)
    files = find_toolbox_files(roots, RASTER_SUFFIXES)
    if not files:
        raise HandlerError(
            f"未在输入路径中找到{label}栅格文件（支持 .tif/.tiff/.img/.jp2/.vrt）；"
            "请检查 inputPaths 是否包含栅格文件、目录或包含栅格的 ZIP"
        )
    if len(files) > MAX_INPUT_RASTERS:
        raise HandlerError(
            f"输入栅格数量 {len(files)} 超过上限 {MAX_INPUT_RASTERS}，请拆分任务后重试"
        )
    if single and len(files) != 1:
        raise HandlerError(
            f"{label}仅支持单个栅格输入，当前找到 {len(files)} 个；"
            "多幅影像请使用 toolbox_imagery_mosaic"
        )
    return files


def _write_cog(ctx: JobContext, source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    command = ["gdal_translate", "-of", "COG"]
    for option in _COG_OPTIONS:
        command += ["-co", option]
    command += [str(source), str(target)]
    ctx.run_gdal(command, extra_env=GDAL_ENV)
    if not target.is_file() or target.stat().st_size <= 0:
        raise HandlerError(f"生成 COG 失败：未写出有效文件 {target.name}")


def _copy_or_cog(ctx: JobContext, source: Path, target: Path, output_format: str) -> None:
    if output_format == "cog":
        _write_cog(ctx, source, target)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def _summary_base(
    *,
    operation: str,
    probe: Any,
    source_probe: Any,
    input_count: int,
    output_format: str,
    primary: str,
) -> dict[str, Any]:
    return {
        "operation": operation,
        "inputCount": input_count,
        "format": "geotiff",
        "outputFormat": output_format,
        "fileCount": 1,
        "srid": probe.srid if probe.srid is not None else source_probe.srid,
        "sourceSrid": source_probe.srid,
        "bbox": [float(value) for value in probe.bbox] if probe.bbox is not None else None,
        "width": probe.width,
        "height": probe.height,
        "bandCount": probe.band_count,
        "dataType": probe.data_type,
        "georeferenced": True,
        "primaryFile": primary,
    }


# ----------------------------------------------------------------------
# 切片
# ----------------------------------------------------------------------


class ToolboxImageryTilesHandler(JobHandler):
    """单幅影像切片（``toolbox_imagery_tiles``）。"""

    job_type = "toolbox_imagery_tiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        params = parse_imagery_tile_params(_raw_params(ctx))
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(4)
        files = _prepare_rasters(ctx, tb, single=True, label="影像切片")
        warnings: list[str] = []
        legacy = ImageryParams(
            operation="tile",
            min_zoom=params.min_zoom,
            max_zoom=params.max_zoom,
            image_format=params.image_format,
            output_package=params.output_package,
            resampling=params.resampling,
            clip_geojson_path=None,
            black_value=0,
            black_tolerance=0,
        )
        return ToolboxImageryProcessHandler()._run_tile(ctx, tb, legacy, files, warnings)


# ----------------------------------------------------------------------
# 镶嵌
# ----------------------------------------------------------------------


class ToolboxImageryMosaicHandler(JobHandler):
    """多幅影像镶嵌为 GeoTIFF/COG（``toolbox_imagery_mosaic``）。"""

    job_type = "toolbox_imagery_mosaic"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        params = parse_imagery_mosaic_params(_raw_params(ctx))
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(4)
        files = _prepare_rasters(ctx, tb, single=False, label="影像镶嵌")
        warnings: list[str] = []
        source_probe = probe_raster(ctx, files[0], label="影像栅格")
        warnings.extend(source_probe.warnings)
        ctx.report_progress(12)

        work_dir = ctx.scratch_dir / "imagery_mosaic"
        if work_dir.exists():
            shutil.rmtree(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        raw_tif = work_dir / "mosaic.tif"
        probe = build_mosaic(
            ctx,
            files,
            raw_tif,
            resampling=params.resampling,
            nodata=params.nodata,
            label="影像栅格",
            warnings=warnings,
        )
        ctx.report_progress(60)
        ctx.check_cancelled()
        output_name = "mosaic.tif"
        target = tb.output_dir / output_name
        _copy_or_cog(ctx, raw_tif, target, params.output_format)
        if params.output_format == "cog":
            probe = probe_raster(ctx, target, label="COG 镶嵌结果")
            warnings.extend(probe.warnings)
        if probe.bbox is None:  # pragma: no cover - probe_raster 已校验
            raise HandlerError("镶嵌结果缺少有效的 WGS84 范围")
        summary = _summary_base(
            operation="mosaic",
            probe=probe,
            source_probe=source_probe,
            input_count=len(files),
            output_format=params.output_format,
            primary=output_name,
        )
        summary.update(
            {
                "resampling": params.resampling,
                "nodata": params.nodata,
                "mosaicked": len(files) > 1,
                "mosaicSourceCount": len(files),
                "georeferenced": True,
            }
        )
        if params.output_format == "cog":
            summary["cog"] = True
        ctx.report_progress(84)
        _LOGGER.info(
            "toolbox_imagery.mosaic_completed",
            jobId=tb.job_id,
            inputCount=len(files),
            outputFormat=params.output_format,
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
            primary_file=output_name,
        )


# ----------------------------------------------------------------------
# 裁剪
# ----------------------------------------------------------------------


class ToolboxImageryClipHandler(JobHandler):
    """按 GeoJSON 范围裁剪单幅影像为 GeoTIFF/COG（``toolbox_imagery_clip``）。"""

    job_type = "toolbox_imagery_clip"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        params = parse_imagery_clip_params(_raw_params(ctx))
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(4)
        files = _prepare_rasters(ctx, tb, single=True, label="影像裁剪")
        warnings: list[str] = []
        source = files[0]
        source_probe = probe_raster(ctx, source, label="影像栅格")
        warnings.extend(source_probe.warnings)
        ctx.report_progress(12)

        work_dir = ctx.scratch_dir / "imagery_clip"
        if work_dir.exists():
            shutil.rmtree(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        clip_info = _write_clip_mask(ctx, tb, params.clip_geojson_path, work_dir)
        ctx.report_progress(25)
        ctx.check_cancelled()
        raw_tif = work_dir / "clip.tif"
        command = [
            "gdalwarp",
            "-overwrite",
            "-cutline",
            str(clip_info.path),
            *(["-crop_to_cutline"] if params.crop_to_cutline else []),
            "-r",
            gdal_resampling("bilinear"),
            "-of",
            "GTiff",
            "-dstalpha",
            *translate_geotiff_options(),
            str(source),
            str(raw_tif),
        ]
        ctx.run_gdal(command, extra_env=GDAL_ENV)
        if not raw_tif.is_file() or raw_tif.stat().st_size <= 0:
            raise HandlerError("裁剪结果为空：裁剪 GeoJSON 可能与输入栅格没有交集，或裁剪面无效")
        probe = probe_raster(ctx, raw_tif, label="裁剪结果栅格")
        warnings.extend(probe.warnings)
        if params.crop_to_cutline:
            warnings.append("裁剪结果通过 Alpha 通道标记裁剪面外部区域（不透明区域位于多边形内）")
        else:
            warnings.append("cropToCutline=false：输出保留输入栅格范围，仅用裁剪面掩膜标记外部区域")
        if probe.bbox is None:  # pragma: no cover - probe_raster 已校验
            raise HandlerError("裁剪结果缺少有效的 WGS84 范围")
        ctx.report_progress(60)
        ctx.check_cancelled()
        output_name = "clip.tif"
        target = tb.output_dir / output_name
        _copy_or_cog(ctx, raw_tif, target, params.output_format)
        if params.output_format == "cog":
            probe = probe_raster(ctx, target, label="COG 裁剪结果")
            warnings.extend(probe.warnings)
        summary = _summary_base(
            operation="clip",
            probe=probe,
            source_probe=source_probe,
            input_count=1,
            output_format=params.output_format,
            primary=output_name,
        )
        summary.update(
            {
                "resampling": "bilinear",
                "clipGeoJsonPath": params.clip_geojson_path,
                "clipFeatureCount": clip_info.feature_count,
                "clipGeometryTypes": list(clip_info.geometry_types),
                "clipVertexCount": clip_info.vertex_count,
                "cropToCutline": params.crop_to_cutline,
            }
        )
        if params.output_format == "cog":
            summary["cog"] = True
        ctx.report_progress(84)
        _LOGGER.info(
            "toolbox_imagery.clip_completed",
            jobId=tb.job_id,
            features=clip_info.feature_count,
            outputFormat=params.output_format,
            cropToCutline=params.crop_to_cutline,
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=probe.bbox,
            srid=summary["srid"],
            warnings=list(dict.fromkeys(warnings)),
            primary_file=output_name,
        )


# ----------------------------------------------------------------------
# 去黑边
# ----------------------------------------------------------------------


class ToolboxImageryNodataHandler(JobHandler):
    """清除边界连通的目标色黑边（``toolbox_imagery_nodata``）。"""

    job_type = "toolbox_imagery_nodata"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        params = parse_imagery_nodata_params(_raw_params(ctx))
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(4)
        files = _prepare_rasters(ctx, tb, single=True, label="影像去黑边")
        warnings: list[str] = []
        source = files[0]
        source_probe = probe_raster(ctx, source, label="影像栅格")
        warnings.extend(source_probe.warnings)
        if source_probe.data_type != "Byte" or source_probe.band_count not in (3, 4):
            raise HandlerError(
                "toolbox_imagery_nodata 仅支持 8-bit RGB/RGBA 影像"
                "（Byte 类型、3 或 4 个波段），"
                f"当前为 {source_probe.data_type} 类型、{source_probe.band_count} 个波段；"
                "其他类型请先转换为 8-bit RGB 影像"
            )
        ctx.report_progress(12)

        work_dir = ctx.scratch_dir / "imagery_nodata"
        if work_dir.exists():
            shutil.rmtree(work_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        raw_tif = work_dir / "nodata.tif"
        command = [
            "nearblack",
            "-of",
            "GTiff",
            "-nb",
            "0",
            "-near",
            str(params.tolerance),
            "-color",
            f"{params.nodata_value},{params.nodata_value},{params.nodata_value}",
        ]
        if params.add_alpha:
            command.append("-setalpha")
        command += [
            *translate_geotiff_options(),
            "-o",
            str(raw_tif),
            str(source),
        ]
        ctx.run_gdal(command, extra_env=GDAL_ENV)
        if not raw_tif.is_file() or raw_tif.stat().st_size <= 0:
            raise HandlerError("去黑边处理（nearblack）未生成有效结果")
        probe = probe_raster(ctx, raw_tif, label="去黑边结果栅格")
        warnings.extend(probe.warnings)
        if probe.bbox is None:  # pragma: no cover - probe_raster 已校验
            raise HandlerError("去黑边结果缺少有效的 WGS84 范围")
        ctx.report_progress(50)
        ctx.check_cancelled()

        preview_png = work_dir / "nodata_preview.png"
        source_png = work_dir / "nodata_source.png"
        ctx.run_gdal(
            [
                "gdal_translate",
                "-q",
                "-of",
                "PNG",
                "-ot",
                "Byte",
                str(raw_tif),
                str(preview_png),
            ],
            extra_env=GDAL_ENV,
        )
        ctx.run_gdal(
            [
                "gdal_translate",
                "-q",
                "-of",
                "PNG",
                "-ot",
                "Byte",
                str(source),
                str(source_png),
            ],
            extra_env=GDAL_ENV,
        )
        try:
            with Image.open(preview_png) as preview, Image.open(source_png) as source_image:
                output_rgba = preview.convert("RGBA")
                source_rgba = source_image.convert("RGBA")
                output_array = np.asarray(output_rgba, dtype=np.uint8)
                source_array = np.asarray(source_rgba, dtype=np.uint8)
                total_pixels = int(output_array.shape[0] * output_array.shape[1])
                if params.add_alpha:
                    output_transparent = int(np.count_nonzero(output_array[..., 3] == 0))
                    existing_transparent = int(np.count_nonzero(source_array[..., 3] == 0))
                    cleaned_pixels = max(0, output_transparent - existing_transparent)
                    transparent_pixels = output_transparent
                else:
                    output_black = np.all(output_array[..., :3] == 0, axis=2)
                    source_black = np.all(source_array[..., :3] == 0, axis=2)
                    cleaned_pixels = int(np.count_nonzero(output_black & ~source_black))
                    transparent_pixels = 0
                    existing_transparent = int(np.count_nonzero(source_array[..., 3] == 0))
        except OSError as exc:
            raise HandlerError(f"无法统计去黑边结果: {exc}") from exc

        if cleaned_pixels <= 0:
            warnings.append(
                f"未检测到与边界连通的近似目标色像素（nodataValue={params.nodata_value}，"
                f"tolerance={params.tolerance}），未清理任何像素"
            )
        alpha_band = probe.has_alpha
        if params.add_alpha:
            warnings.append(
                "去黑边仅清理与影像边界连通的近似目标色像素（nearblack -setalpha -nb 0），"
                "内部同色区域保持不变；输出包含 Alpha 通道（透明像素 Alpha=0）"
            )
        else:
            warnings.append(
                "addAlpha=false：不新增透明通道；nearblack 仅把边界连通的近似目标色像素规范为黑色"
            )
        ctx.report_progress(70)
        output_name = "nodata.tif"
        target = tb.output_dir / output_name
        ctx.check_cancelled()
        _copy_or_cog(ctx, raw_tif, target, params.output_format)
        if params.output_format == "cog":
            probe = probe_raster(ctx, target, label="COG 去黑边结果")
            warnings.extend(probe.warnings)
            alpha_band = probe.has_alpha
        summary = _summary_base(
            operation="nodata",
            probe=probe,
            source_probe=source_probe,
            input_count=1,
            output_format=params.output_format,
            primary=output_name,
        )
        summary.update(
            {
                "nodataValue": params.nodata_value,
                "tolerance": params.tolerance,
                "addAlpha": params.add_alpha,
                "alphaBand": alpha_band,
                "alphaBandAdded": bool(params.add_alpha and not source_probe.has_alpha),
                "cleanedPixels": cleaned_pixels,
                "transparentPixels": transparent_pixels,
                "existingTransparentPixels": existing_transparent,
                "totalPixels": total_pixels,
                "cleanedRatio": round(cleaned_pixels / max(1, total_pixels), 6),
                "cleanedSource": source.name,
                "cleanedAlgorithm": "nearblack-border-connected",
            }
        )
        if params.output_format == "cog":
            summary["cog"] = True
        ctx.report_progress(84)
        _LOGGER.info(
            "toolbox_imagery.nodata_completed",
            jobId=tb.job_id,
            nodataValue=params.nodata_value,
            tolerance=params.tolerance,
            addAlpha=params.add_alpha,
            cleanedPixels=cleaned_pixels,
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=probe.bbox,
            srid=summary["srid"],
            warnings=list(dict.fromkeys(warnings)),
            primary_file=output_name,
        )


__all__ = [
    "ImageryClipParams",
    "ImageryMosaicParams",
    "ImageryNodataParams",
    "ImageryTileParams",
    "ToolboxImageryClipHandler",
    "ToolboxImageryMosaicHandler",
    "ToolboxImageryNodataHandler",
    "ToolboxImageryTilesHandler",
    "parse_imagery_clip_params",
    "parse_imagery_mosaic_params",
    "parse_imagery_nodata_params",
    "parse_imagery_tile_params",
]
