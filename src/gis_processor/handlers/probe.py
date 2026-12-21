"""``probe`` 算子：探测原始矢量/栅格/地形/三维模型并回写元数据与定位中心。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.common import (
    kind_from_local_path,
    prepare_source,
    resolve_asset_kind,
)
from gis_processor.handlers.gdal_utils import (
    BBox,
    load_gdal_json,
    summarize_raster,
    summarize_vector,
)
from gis_processor.handlers.model3d import (
    fallback_location,
    parse_location_params,
    read_tileset_file,
    validate_single_model_file,
)
from gis_processor.handlers.package_3dtiles import download_model_source
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


class ProbeHandler(JobHandler):
    """元数据探测算子（``probe``，轻量队列）。

    - 矢量：``ogrinfo -json -so -al`` 提取源 SRID、字段、要素数与源范围；非 4326
      时重投影到 EPSG:4326 再读取 WGS84 bbox。
    - 影像栅格：``gdalinfo -json`` 提取 SRID、``wgs84Extent``、波段信息。
    - 地形（``category=terrain``）：``gdalinfo -json -stats`` 提取高程统计
      （min/max/mean）、分辨率、NoData、波段与 WGS84 bbox，并写入 ``center_*``。
    - 三维模型（``category=model_3d``）：安全解包 ZIP，校验并解析唯一顶层
      ``tileset.json``，统计模型文件数/总大小/格式，尽量解析
      ``root.boundingVolume``（region/sphere/box + transform）得到 bbox 与
      ``center_*``；单 ``.glb``/``.gltf`` 校验魔数/版本并支持 params 定位回退。
    """

    job_type = "probe"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """按资产类别执行探测并返回待原子写回的 ``gis_datasets`` 字段。"""

        kind = resolve_asset_kind(ctx.dataset)
        if kind == "terrain":
            prepared = prepare_source(ctx, data_type="raster")
            return self._probe_terrain(ctx, prepared.path)
        if kind == "model_3d":
            return self._probe_model(ctx)
        if kind == "vector":
            prepared = prepare_source(ctx, data_type="vector")
            return self._probe_vector(ctx, prepared.path)
        if kind == "imagery":
            prepared = prepare_source(ctx, data_type="raster")
            return self._probe_raster(ctx, prepared.path)
        # 旧契约 data_type 缺失/未知时按扩展名兜底。
        prepared = prepare_source(ctx, data_type=None)
        inferred = kind_from_local_path(prepared.path)
        ctx.check_cancelled()
        if inferred == "raster":
            return self._probe_raster(ctx, prepared.path)
        return self._probe_vector(ctx, prepared.path)

    # ------------------------------------------------------------------
    # 影像 / 矢量（既有能力）
    # ------------------------------------------------------------------
    def _probe_raster(self, ctx: JobContext, path: Path) -> DatasetUpdate:
        ctx.report_progress(45)
        result = ctx.run_gdal(["gdalinfo", "-json", str(path)])
        ctx.report_progress(75)
        summary = summarize_raster(load_gdal_json(result.stdout, tool="gdalinfo"))
        ctx.check_cancelled()
        ctx.report_progress(95)
        _LOGGER.info(
            "probe.raster_summarized",
            srid=summary.srid,
            bbox=list(summary.bbox) if summary.bbox else None,
            bandCount=summary.meta.get("bandCount"),
        )
        return DatasetUpdate(
            status="ready",
            srid=summary.srid,
            bbox=summary.bbox,
            meta_json=summary.meta,
        )

    def _probe_vector(self, ctx: JobContext, path: Path) -> DatasetUpdate:
        ctx.report_progress(45)
        result = ctx.run_gdal(["ogrinfo", "-json", "-so", "-al", str(path)])
        ctx.report_progress(65)
        summary = summarize_vector(load_gdal_json(result.stdout, tool="ogrinfo"))
        bbox: BBox | None = None
        meta = dict(summary.meta)
        if summary.has_crs and summary.srid == 4326:
            bbox = summary.source_extent
        elif summary.has_crs:
            ctx.report_progress(75)
            bbox, feature_count = self._reprojected_bbox(ctx, path, summary.meta)
            if meta.get("featureCount") is None and feature_count is not None:
                meta["featureCount"] = feature_count
        ctx.check_cancelled()
        ctx.report_progress(95)
        _LOGGER.info(
            "probe.vector_summarized",
            srid=summary.srid,
            bbox=list(bbox) if bbox else None,
            featureCount=meta.get("featureCount"),
        )
        return DatasetUpdate(
            status="ready",
            srid=summary.srid,
            bbox=bbox,
            meta_json=meta,
        )

    # ------------------------------------------------------------------
    # 地形
    # ------------------------------------------------------------------
    def _probe_terrain(self, ctx: JobContext, path: Path) -> DatasetUpdate:
        """探测 DEM：高程极值/均值、分辨率、NoData、SRID、bbox 与中心点。"""

        ctx.report_progress(42)
        result = ctx.run_gdal(["gdalinfo", "-json", "-stats", str(path)])
        ctx.report_progress(70)
        data = load_gdal_json(result.stdout, tool="gdalinfo")
        summary = summarize_raster(data)
        if not summary.has_crs or summary.srid is None:
            raise HandlerError("地形 DEM 缺少坐标系（CRS/EPSG），无法探测地形元数据")
        if summary.bbox is None:
            raise HandlerError("地形 DEM 缺少可用的 WGS84 范围，无法探测地形元数据")
        raw_bands = data.get("bands")
        if not isinstance(raw_bands, list) or not raw_bands:
            raise HandlerError("地形 DEM 未包含任何高程波段")
        band0 = raw_bands[0] if isinstance(raw_bands[0], dict) else {}
        band_type = str(band0.get("type") or "Unknown")
        min_elev = _finite_number(band0.get("minimum"))
        max_elev = _finite_number(band0.get("maximum"))
        mean_elev = _finite_number(band0.get("mean"))
        if min_elev is None or max_elev is None or mean_elev is None:
            raise HandlerError(
                "无法从 DEM 读取有效高程统计（可能全部为 NoData 或驱动不支持 -stats）"
            )
        if min_elev > max_elev:
            min_elev, max_elev = max_elev, min_elev

        resolution, pixel_size = self._resolution_metadata(data, summary.bbox, band_type)
        bbox = summary.bbox
        center_lng = (bbox[0] + bbox[2]) / 2.0
        center_lat = (bbox[1] + bbox[3]) / 2.0
        center_alt = mean_elev
        nodata = band0.get("noDataValue")

        meta = dict(summary.meta)
        meta.update(
            {
                "kind": "terrain",
                "bandCount": len(raw_bands),
                "dataType": band_type,
                "noData": nodata,
                "noDataValue": nodata,
                "minElevation": min_elev,
                "maxElevation": max_elev,
                "meanElevation": mean_elev,
                "resolution": resolution,
                "resolutionUnit": "meters",
                "pixelSize": list(pixel_size) if pixel_size is not None else None,
                "sourceSrid": summary.srid,
            }
        )
        ctx.check_cancelled()
        ctx.report_progress(95)
        _LOGGER.info(
            "probe.terrain_summarized",
            srid=summary.srid,
            bbox=list(bbox),
            minElevation=min_elev,
            maxElevation=max_elev,
            meanElevation=mean_elev,
            resolution=resolution,
        )
        return DatasetUpdate(
            status="ready",
            srid=summary.srid,
            bbox=bbox,
            center_lng=center_lng,
            center_lat=center_lat,
            center_alt=center_alt,
            meta_json=meta,
        )

    @staticmethod
    def _resolution_metadata(
        data: dict[str, Any],
        bbox: BBox,
        band_type: str,
    ) -> tuple[float | None, tuple[float, float] | None]:
        """计算近似地面分辨率（米/像素）与原始像元大小。"""

        del band_type
        geo_transform = data.get("geoTransform")
        if not isinstance(geo_transform, list) or len(geo_transform) < 6:
            return None, None
        xres = _finite_number(geo_transform[1])
        yres = _finite_number(geo_transform[5])
        if xres is None or yres is None or xres == 0 or yres == 0:
            return None, None
        xres, yres = abs(xres), abs(yres)
        crs = data.get("coordinateSystem")
        wkt = str(crs.get("wkt") or "") if isinstance(crs, dict) else ""
        upper_wkt = wkt.upper()
        geographic = "GEOGCRS" in upper_wkt or "GEOGCS" in upper_wkt
        center_lat = (bbox[1] + bbox[3]) / 2.0
        if geographic:
            x_meters = xres * 111_320.0 * max(0.01, math.cos(math.radians(center_lat)))
            y_meters = yres * 110_540.0
            resolution = (x_meters + y_meters) / 2.0
        else:
            # 投影坐标系默认按米制处理（覆盖 EPSG:3857 等常用地形 DEM）。
            resolution = (xres + yres) / 2.0
        return round(resolution, 6), (xres, yres)

    # ------------------------------------------------------------------
    # 三维模型
    # ------------------------------------------------------------------
    def _probe_model(self, ctx: JobContext) -> DatasetUpdate:
        """探测 3D Tiles ZIP 或单 .glb/.gltf。"""

        params = ctx.job.params_json if isinstance(ctx.job.params_json, dict) else {}
        location = parse_location_params(params)
        source, _source_suffix, is_archive = download_model_source(ctx)
        ctx.report_progress(45)
        warnings: list[str] = []
        meta: dict[str, Any] = {"kind": "model_3d"}
        has_tileset = False
        bounding = None
        if is_archive:
            from gis_processor.handlers.model3d import collect_package_files, locate_root_tileset

            _files, formats, model_count, total_bytes = collect_package_files(source)
            candidates = sorted(
                path
                for path in source.rglob("tileset.json")
                if path.is_file() and not path.is_symlink()
            )
            meta.update(
                {
                    "modelFileCount": model_count,
                    "fileFormats": list(formats),
                    "totalBytes": total_bytes,
                }
            )
            if candidates:
                tileset_path = locate_root_tileset(source)
                summary, _ = read_tileset_file(tileset_path)
                has_tileset = True
                bounding = summary.bounding
                meta.update(
                    {
                        "hasTileset": True,
                        "tilesetPath": tileset_path.relative_to(source).as_posix(),
                        "assetVersion": summary.asset_version,
                        "tileCount": summary.tile_count,
                        "geometricError": summary.geometric_error,
                    }
                )
                warnings.extend(summary.bounding.warnings)
            else:
                meta["hasTileset"] = False
                warnings.append("压缩包内未找到 tileset.json")
        else:
            assert source is not None
            model_format, model_version = validate_single_model_file(source)
            meta.update(
                {
                    "hasTileset": False,
                    "modelFileCount": 1,
                    "fileFormats": [model_format],
                    "totalBytes": source.stat().st_size,
                    "assetVersion": model_version,
                }
            )
            warnings.append(
                "单模型文件不含 tileset.json；如需定位请提供 params.lng/lat/alt 或 bbox"
            )
            bounding = None

        center_lng = center_lat = center_alt = None
        bbox: BBox | None = None
        if bounding is not None and bounding.bbox is not None and bounding.center_lng is not None:
            bbox = bounding.bbox
            center_lng = bounding.center_lng
            center_lat = bounding.center_lat
            center_alt = bounding.center_alt
            if bounding.method is not None:
                meta["boundingMethod"] = bounding.method
            warnings.extend(bounding.warnings)
        else:
            fallback = fallback_location(location)
            if fallback.bbox is not None:
                bbox = fallback.bbox
                center_lng = fallback.center_lng
                center_lat = fallback.center_lat
                center_alt = fallback.center_alt
                meta["boundingMethod"] = fallback.method
                if has_tileset:
                    warnings.append("tileset 包围体不可用，已回退到 params_json 定位参数")
            else:
                warnings.extend(fallback.warnings)
        # 去重并保持稳定顺序
        deduped = list(dict.fromkeys(item for item in warnings if item))
        if deduped:
            meta["warnings"] = deduped
        meta["hasLocation"] = center_lng is not None and center_lat is not None
        ctx.check_cancelled()
        ctx.report_progress(95)
        _LOGGER.info(
            "probe.model_summarized",
            hasTileset=has_tileset,
            modelFileCount=meta.get("modelFileCount"),
            totalBytes=meta.get("totalBytes"),
            centerLng=center_lng,
            centerLat=center_lat,
            centerAlt=center_alt,
        )
        return DatasetUpdate(
            status="ready",
            bbox=bbox,
            center_lng=center_lng,
            center_lat=center_lat,
            center_alt=center_alt,
            meta_json=meta,
        )

    @staticmethod
    def _reprojected_bbox(
        ctx: JobContext,
        path: Path,
        source_meta: dict,
    ) -> tuple[BBox | None, int | None]:
        """把源图层重投影到 EPSG:4326 的临时 GeoJSON，读取其 WGS84 范围。"""

        reprojected = ctx.scratch_dir / "probe" / "wgs84.geojson"
        reprojected.parent.mkdir(parents=True, exist_ok=True)
        args = [
            "ogr2ogr",
            "-f",
            "GeoJSON",
            "-t_srs",
            "EPSG:4326",
            str(reprojected),
            str(path),
        ]
        layer_name = source_meta.get("layerName")
        # 仅复制当前探测的首个图层；异常图层名以 '-' 开头时不追加，避免被当成选项。
        if isinstance(layer_name, str) and layer_name and not layer_name.startswith("-"):
            args.append(layer_name)
        ctx.run_gdal(args)
        info = ctx.run_gdal(["ogrinfo", "-json", "-so", "-al", str(reprojected)])
        target = summarize_vector(load_gdal_json(info.stdout, tool="ogrinfo"))
        # 若源没有坐标系则不应走到这里；防御性校验目标为 4326。
        if target.srid not in (4326, None):
            _LOGGER.warning("probe.unexpected_target_srid", srid=target.srid)
        feature_count = target.meta.get("featureCount")
        return target.source_extent, feature_count if isinstance(feature_count, int) else None


__all__ = ["ProbeHandler"]
