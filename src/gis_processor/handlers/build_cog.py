"""``build_cog`` 算子：栅格校正/重投影后生成 Cloud Optimized GeoTIFF 并上传 RustFS。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.common import explicit_data_type, prepare_source
from gis_processor.handlers.gdal_utils import (
    RasterSummary,
    load_gdal_json,
    summarize_raster,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate
from gis_processor.storage.s3_client import build_cog_key

_LOGGER = get_logger(__name__)

# COG 生成参数：DEFLATE 压缩、平均重采样内部金字塔、超过 4GB 自动切 BigTIFF。
_COG_CREATE_OPTIONS: tuple[str, ...] = (
    "-co",
    "COMPRESS=DEFLATE",
    "-co",
    "OVERVIEW_RESAMPLING=AVERAGE",
    "-co",
    "BIGTIFF=IF_SAFER",
    "-co",
    "OVERVIEWS=AUTO",
)


class BuildCogHandler(JobHandler):
    """栅格转 COG 算子（``build_cog``，重型队列）。

    1. 下载 ``raw_key``（支持栅格文件及包含受支持栅格文件的 ``.zip``）；
    2. 若源栅格带坐标系但不是 EPSG:4326（或存在旋转/斜切），先 ``gdalwarp``
       校正到 ``EPSG:4326``、正北朝上；无坐标系的栅格保持原样；
    3. ``gdal_translate -of COG`` 生成带内部金字塔的 COG；
    4. 读取最终 COG 的元数据，上传到 ``gis-cog`` 的 ``cog/{dataset_id}.tif``，
       原子回写 ``cog_key``、``srid``、``bbox``、``meta_json``、``status=ready``。
    """

    job_type = "build_cog"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """执行栅格转 COG 并返回待原子写回的 ``gis_datasets`` 字段。"""

        explicit = explicit_data_type(ctx.dataset.data_type)
        if explicit == "vector":
            raise HandlerError("build_cog 仅支持 data_type=raster 的数据集")

        prepared = prepare_source(ctx, data_type="raster")
        source = prepared.path
        ctx.check_cancelled()

        ctx.report_progress(40)
        source_info = self._read_gdalinfo(ctx, source)
        source_summary = summarize_raster(source_info)
        warp_reason = self._warp_reason(source_info, source_summary)
        current = source
        if warp_reason is not None:
            ctx.report_progress(50)
            ctx.check_cancelled()
            warped = ctx.scratch_dir / "warped.tif"
            warped.parent.mkdir(parents=True, exist_ok=True)
            _LOGGER.info(
                "build_cog.warp_required",
                reason=warp_reason,
                sourceSrid=source_summary.srid,
            )
            ctx.run_gdal(
                [
                    "gdalwarp",
                    "-overwrite",
                    "-t_srs",
                    "EPSG:4326",
                    "-r",
                    "near",
                    "-of",
                    "GTiff",
                    "-co",
                    "TILED=YES",
                    "-co",
                    "COMPRESS=DEFLATE",
                    str(source),
                    str(warped),
                ]
            )
            current = warped
            ctx.report_progress(70)
        else:
            ctx.report_progress(65)
        ctx.check_cancelled()

        cog_path = ctx.output_dir / "cog" / f"{ctx.dataset.id}.tif"
        cog_path.parent.mkdir(parents=True, exist_ok=True)
        ctx.report_progress(72)
        ctx.run_gdal(
            [
                "gdal_translate",
                "-of",
                "COG",
                *_COG_CREATE_OPTIONS,
                str(current),
                str(cog_path),
            ]
        )
        ctx.report_progress(80)
        ctx.check_cancelled()
        if not cog_path.is_file() or cog_path.stat().st_size == 0:
            raise HandlerError("gdal_translate 未生成有效的 COG 文件")

        # 以最终落盘的 COG 为准读取元数据（而非源文件），确保入库信息与产物一致。
        final_info = self._read_gdalinfo(ctx, cog_path)
        final_summary = summarize_raster(final_info)
        self._assert_cog_layout(final_info)
        ctx.report_progress(88)
        ctx.check_cancelled()

        cog_key = build_cog_key(ctx.dataset.id)
        try:
            uploaded_key = ctx.storage.upload_cog(cog_key, cog_path, dataset_id=ctx.dataset.id)
        except Exception as exc:
            raise HandlerError(f"上传 COG 到 gis-cog 失败: {exc}") from exc
        if uploaded_key != cog_key:
            raise HandlerError(
                f"上传返回的 Key 与契约不一致: 期望 {cog_key!r}，实际 {uploaded_key!r}"
            )
        ctx.report_progress(96)
        meta = dict(final_summary.meta)
        meta["reprojected"] = warp_reason is not None
        _LOGGER.info(
            "build_cog.completed",
            cogKey=cog_key,
            srid=final_summary.srid,
            bbox=list(final_summary.bbox) if final_summary.bbox else None,
            reprojected=meta["reprojected"],
            bytes=cog_path.stat().st_size,
        )
        return DatasetUpdate(
            status="ready",
            cog_key=cog_key,
            srid=final_summary.srid,
            bbox=final_summary.bbox,
            meta_json=meta,
        )

    @staticmethod
    def _read_gdalinfo(ctx: JobContext, path: Path) -> dict[str, Any]:
        result = ctx.run_gdal(["gdalinfo", "-json", str(path)])
        return load_gdal_json(result.stdout, tool="gdalinfo")

    @staticmethod
    def _warp_reason(info: dict[str, Any], summary: RasterSummary) -> str | None:
        """判断是否需要 ``gdalwarp``：返回原因文本或 ``None``（无需校正）。"""

        if not summary.has_crs:
            _LOGGER.warning("build_cog.source_without_crs", message="保持原样生成 COG")
            return None
        if summary.srid != 4326:
            return f"source_srid={summary.srid} 需要重投影到 EPSG:4326"
        geo_transform = info.get("geoTransform")
        if isinstance(geo_transform, list) and len(geo_transform) >= 6:
            try:
                values = [float(value) for value in geo_transform[:6]]
            except (TypeError, ValueError):
                values = []
            if values and (abs(values[2]) > 1e-12 or abs(values[4]) > 1e-12):
                return "存在旋转/斜切项，需要校正为正北朝上"
        return None

    @staticmethod
    def _assert_cog_layout(info: dict[str, Any]) -> None:
        """校验最终文件确为 COG 布局（GDAL COG 驱动会在 IMAGE_STRUCTURE 写入 LAYOUT）。"""

        layout: Any = None
        metadata = info.get("metadata")
        if isinstance(metadata, dict):
            image_structure = metadata.get("IMAGE_STRUCTURE")
            if isinstance(image_structure, dict):
                layout = image_structure.get("LAYOUT")
        if isinstance(layout, str) and layout.upper() == "COG":
            return
        # 极少数旧版本/驱动组合可能不写 LAYOUT；若同时缺少 COG 布局标记，则拒绝上传。
        raise HandlerError(
            f"生成的 GeoTIFF 未通过 COG 布局校验（IMAGE_STRUCTURE.LAYOUT={layout!r}）"
        )


__all__ = ["BuildCogHandler"]
