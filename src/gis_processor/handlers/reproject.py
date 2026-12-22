"""``reproject`` 算子：把矢量/影像数据集重投影到目标 EPSG 坐标系并回写派生目标数据集。

- 矢量：源表 ``gis_data.layer_{sourceId}`` 只读导出为 EPSG:4326 GeoJSON，再用
  ``ogr2ogr -t_srs EPSG:{targetSrid}`` 导入目标表 ``gis_data.layer_{targetId}``
  （``-nlt GEOMETRY``、GIST 空间索引）；随后把目标表回读为 EPSG:4326 GeoJSON，
  以 WGS84 范围回写 ``bbox``（``gis_datasets.bbox`` 约定），并读取目标表元数据。
- 影像：优先下载源 ``cog/...`` 产物，失败或缺失时回退 ``raw_key``（仅接受受支持
  的栅格扩展名）；用 ``gdalwarp -t_srs EPSG:{targetSrid}`` 重投影，再
  ``gdal_translate -of COG`` 生成 COG，上传 ``gis-cog`` 的 ``cog/{targetId}.tif``。
- 安全约束：所有 GDAL/OGR 调用都是 ``ctx.run_gdal`` 启动的独立子进程（参数为
  ``list[str]``，不经 shell），PostgreSQL 口令只经 ``PGPASSWORD`` 环境变量传递，
  表名只来自整数 ID 的 :func:`spatial_table_name` 白名单；源数据集与源表只读。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import (
    HandlerError,
    JobContext,
    JobHandler,
    TaskCanceledError,
)
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.handlers.gdal_utils import (
    BBox,
    load_gdal_json,
    summarize_raster,
    summarize_vector,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import (
    Dataset,
    DatasetUpdate,
    VectorTableMetadata,
    spatial_table_name,
    validate_spatial_table_name,
)
from gis_processor.storage.s3_client import build_cog_key, safe_suffix_from_key

_LOGGER = get_logger(__name__)

DEFAULT_TARGET_SRID = 4490
MIN_TARGET_SRID = 2000
MAX_TARGET_SRID = 100000
SUPPORTED_KINDS: tuple[str, ...] = ("vector", "imagery")

# 源 raw_key 允许的栅格扩展名（与影像切片算子一致；明确拒绝 .zip/.vrt 等）。
_RASTER_SUFFIXES = frozenset(
    {".tif", ".tiff", ".img", ".jp2", ".j2k", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
)
# GDAL PostgreSQL 驱动默认 FID 列名与几何列名，不属于业务属性字段。
_SYSTEM_COLUMNS = frozenset({"ogc_fid", "geom"})
# COG 生成参数（与 build_cog 保持一致）：DEFLATE 压缩、平均重采样、自动金字塔。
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


@dataclass(frozen=True, slots=True)
class ReprojectParams:
    """已校验的 ``reproject`` 任务参数。

    ``targetDatasetId`` 与 ``ctx.dataset.id`` / ``ctx.job.dataset_id`` 的一致性、
    源/目标数据集类别与存在性由 :class:`ReprojectHandler` 进一步校验。
    """

    source_dataset_id: int
    target_dataset_id: int
    target_srid: int


def _positive_int_param(params: Mapping[str, Any], name: str) -> int:
    """严格读取正整数数据集 ID（拒绝 bool、浮点、字符串与缺省值）。"""

    value = params.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HandlerError(f"reproject 参数 {name} 必须是正整数数据集 ID")
    return int(value)


def _require_target_srid(value: Any) -> int:
    """校验 ``targetSrid`` 为 ``[2000, 100000]`` 范围内的严格整数。"""

    if isinstance(value, bool) or not isinstance(value, int):
        raise HandlerError(
            "reproject 参数 targetSrid 必须是整数 EPSG 代码（不接受字符串、浮点数或布尔值）"
        )
    if value < MIN_TARGET_SRID or value > MAX_TARGET_SRID:
        raise HandlerError(
            f"reproject 参数 targetSrid 必须在 [{MIN_TARGET_SRID}, {MAX_TARGET_SRID}] "
            f"范围内，收到 {value}"
        )
    return int(value)


def _target_srid_param(params: Mapping[str, Any]) -> int:
    """读取 ``targetSrid``：缺省或 null 使用默认值 4490，其余严格校验。"""

    value = params.get("targetSrid")
    if value is None:
        return DEFAULT_TARGET_SRID
    return _require_target_srid(value)


def parse_reproject_params(params: Any) -> ReprojectParams:
    """严格校验 ``reproject`` 参数；未知字段与 ``outputName`` 被忽略。"""

    if not isinstance(params, Mapping):
        raise HandlerError("reproject 任务参数 params_json 必须是 JSON 对象")
    return ReprojectParams(
        source_dataset_id=_positive_int_param(params, "sourceDatasetId"),
        target_dataset_id=_positive_int_param(params, "targetDatasetId"),
        target_srid=_target_srid_param(params),
    )


def _valid_wgs84_bbox(value: Any) -> BBox | None:
    """校验 ``[west, south, east, north]`` 是否为合法 WGS84 范围；非法返回 ``None``。"""

    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    numbers: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        number = float(item)
        if not math.isfinite(number):
            return None
        numbers.append(number)
    west, south, east, north = numbers
    if west > east or south > north:
        return None
    if west < -180.0 or east > 180.0 or south < -90.0 or north > 90.0:
        return None
    return (west, south, east, north)


def _short_error(exc: BaseException, limit: int = 300) -> str:
    """把异常文本压缩为适合写入 warnings / 日志的单行摘要。"""

    text = " ".join(str(exc).split()) or type(exc).__name__
    return text if len(text) <= limit else f"{text[:limit]}..."


def _require_non_empty_file(path: Path, *, what: str) -> None:
    if not path.is_file() or path.stat().st_size <= 0:
        raise HandlerError(f"{what}失败：未生成有效的本地文件 {path.name}")


def _business_fields(table_meta: VectorTableMetadata) -> list[dict[str, Any]]:
    """过滤 PostGIS 系统列（``ogc_fid`` / ``geom``），只保留业务属性字段。"""

    fields: list[dict[str, Any]] = []
    for field in getattr(table_meta, "fields", ()) or ():
        if not isinstance(field, Mapping):
            continue
        if str(field.get("name", "")).lower() in _SYSTEM_COLUMNS:
            continue
        fields.append(dict(field))
    return fields


def build_vector_export_command(*, source_table: str, conninfo: str, output: Path) -> list[str]:
    """构造把白名单 PostGIS 表只读导出为 EPSG:4326 GeoJSON 的 ``ogr2ogr`` 命令。"""

    validate_spatial_table_name(source_table)
    return [
        "ogr2ogr",
        "-f",
        "GeoJSON",
        "-t_srs",
        "EPSG:4326",
        str(output),
        conninfo,
        "-sql",
        f"SELECT * FROM {source_table}",
    ]


def build_vector_import_command(
    *,
    conninfo: str,
    target_table: str,
    target_srid: int,
    source_geojson: Path,
) -> list[str]:
    """构造把 4326 GeoJSON 重投影并导入目标表 ``gis_data.layer_{id}`` 的 ``ogr2ogr`` 命令。"""

    validate_spatial_table_name(target_table)
    srid = _require_target_srid(target_srid)
    # ``-nlt GEOMETRY`` 让目标列使用通用 geometry 类型：重投影可能改变几何子类型
    # （如 Polygon/MultiPolygon 互换），带 typmod 的列会拒绝写入。
    return [
        "ogr2ogr",
        "-f",
        "PostgreSQL",
        "-t_srs",
        f"EPSG:{srid}",
        "-nlt",
        "GEOMETRY",
        "-nln",
        target_table,
        "-lco",
        "GEOMETRY_NAME=geom",
        "-lco",
        "SPATIAL_INDEX=GIST",
        "-overwrite",
        conninfo,
        str(source_geojson),
    ]


def build_imagery_warp_command(*, source: Path, output: Path, target_srid: int) -> list[str]:
    """构造 ``gdalwarp`` 重投影命令：输出带瓦片与 DEFLATE 压缩的 GeoTIFF。"""

    srid = _require_target_srid(target_srid)
    return [
        "gdalwarp",
        "-overwrite",
        "-t_srs",
        f"EPSG:{srid}",
        "-of",
        "GTiff",
        "-co",
        "TILED=YES",
        "-co",
        "COMPRESS=DEFLATE",
        str(source),
        str(output),
    ]


def build_cog_translate_command(*, source: Path, output: Path) -> list[str]:
    """构造 ``gdal_translate -of COG`` 命令（COG 选项与 ``build_cog`` 一致）。"""

    return [
        "gdal_translate",
        "-of",
        "COG",
        *_COG_CREATE_OPTIONS,
        str(source),
        str(output),
    ]


class ReprojectHandler(JobHandler):
    """坐标系重投影算子（``reproject``，重型队列）：支持矢量与影像数据集。

    任务由控制面预创建同类别派生目标数据集（``job.dataset_id = targetDatasetId``）；
    源数据集 ID 与目标 SRID 位于 ``params_json``。源数据集只读。
    """

    job_type = "reproject"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """校验参数/数据集后按类别路由到矢量或影像重投影。"""

        ctx.check_cancelled()
        spec = parse_reproject_params(ctx.job.params_json)
        if spec.target_dataset_id != ctx.dataset.id or spec.target_dataset_id != ctx.job.dataset_id:
            raise HandlerError(
                "targetDatasetId 必须与任务关联的派生目标数据集一致："
                f"params={spec.target_dataset_id}, dataset={ctx.dataset.id}, "
                f"job={ctx.job.dataset_id}"
            )
        if spec.source_dataset_id == spec.target_dataset_id:
            raise HandlerError(
                "sourceDatasetId 不能与 targetDatasetId 相同：重投影源数据集只读，"
                "目标必须为控制面预创建的派生数据集"
            )
        source = self._load_source(ctx, spec.source_dataset_id)
        source_kind = resolve_asset_kind(source)
        target_kind = resolve_asset_kind(ctx.dataset)
        self._validate_kinds(
            source_kind,
            target_kind,
            source_id=spec.source_dataset_id,
        )
        ctx.report_progress(5)
        ctx.check_cancelled()
        if source_kind == "vector":
            return self._reproject_vector(ctx, spec, source)
        return self._reproject_imagery(ctx, spec, source)

    # ------------------------------------------------------------------
    # 公共校验
    # ------------------------------------------------------------------
    @staticmethod
    def _load_source(ctx: JobContext, source_id: int) -> Dataset:
        try:
            source = ctx.repository.get_dataset(source_id)
        except Exception as exc:
            raise HandlerError(f"读取源数据集 {source_id} 失败: {exc}") from exc
        if source is None:
            raise HandlerError(f"源数据集 {source_id} 不存在")
        return source

    @staticmethod
    def _validate_kinds(source_kind: str, target_kind: str, *, source_id: int) -> None:
        if source_kind not in SUPPORTED_KINDS:
            raise HandlerError(
                f"重投影仅支持 vector 或 imagery 数据集，源数据集 {source_id} "
                f"的类别为 {source_kind!r}"
            )
        if target_kind not in SUPPORTED_KINDS:
            raise HandlerError(
                f"重投影目标数据集必须为 vector 或 imagery 类别，当前为 {target_kind!r}"
            )
        if target_kind != source_kind:
            raise HandlerError(
                "重投影目标数据集类别必须与源数据集一致："
                f"源为 {source_kind!r}，目标为 {target_kind!r}"
            )

    # ------------------------------------------------------------------
    # 矢量重投影
    # ------------------------------------------------------------------
    def _reproject_vector(
        self, ctx: JobContext, spec: ReprojectParams, source: Dataset
    ) -> DatasetUpdate:
        target_id = ctx.dataset.id
        source_table = spatial_table_name(spec.source_dataset_id)
        target_table = spatial_table_name(target_id)
        validate_spatial_table_name(source_table)
        validate_spatial_table_name(target_table)

        try:
            table_exists = bool(ctx.repository.vector_table_exists(source_table))
        except Exception as exc:
            raise HandlerError(f"检查 PostGIS 源表 {source_table} 失败: {exc}") from exc
        if not table_exists:
            raise HandlerError(
                f"sourceDatasetId 指定的源矢量表 {source_table} 不存在，无法执行重投影"
            )
        ctx.report_progress(10)
        ctx.check_cancelled()

        conninfo = ctx.postgres_ogr_conninfo()
        pg_env = ctx.postgres_env()
        source_geojson = ctx.scratch_dir / "source_wgs84.geojson"
        source_geojson.unlink(missing_ok=True)
        try:
            ctx.run_gdal(
                build_vector_export_command(
                    source_table=source_table,
                    conninfo=conninfo,
                    output=source_geojson,
                ),
                extra_env=pg_env,
            )
        except TaskCanceledError:
            raise
        except HandlerError as exc:
            raise HandlerError(f"从 PostGIS 只读导出源矢量表 {source_table} 失败: {exc}") from exc
        ctx.check_cancelled()
        _require_non_empty_file(source_geojson, what="从 PostGIS 导出源矢量")
        ctx.report_progress(35)

        try:
            ctx.run_gdal(
                build_vector_import_command(
                    conninfo=conninfo,
                    target_table=target_table,
                    target_srid=spec.target_srid,
                    source_geojson=source_geojson,
                ),
                extra_env=pg_env,
            )
        except TaskCanceledError:
            raise
        except HandlerError as exc:
            raise HandlerError(f"ogr2ogr 重投影导入目标表 {target_table} 失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(70)

        table_meta = self._read_table_metadata(ctx, target_table)
        fields = _business_fields(table_meta)
        warnings: list[str] = []
        bbox_wgs84, target_meta = self._resolve_vector_wgs84_bbox(
            ctx,
            target_table=target_table,
            target_srid=spec.target_srid,
            conninfo=conninfo,
            pg_env=pg_env,
            table_meta=table_meta,
            source=source,
            warnings=warnings,
        )
        ctx.check_cancelled()
        ctx.report_progress(92)

        meta: dict[str, Any] = {
            "kind": "vector",
            "generator": "reproject",
            "reprojected": True,
            "sourceDatasetId": spec.source_dataset_id,
            "targetDatasetId": target_id,
            "sourceSrid": source.srid,
            "targetSrid": spec.target_srid,
            "featureCount": int(table_meta.feature_count),
            "fields": fields,
            "sourceTable": source_table,
            "targetTable": target_table,
        }
        geometry_type = target_meta.get("geometryType")
        if not isinstance(geometry_type, str) or not geometry_type:
            source_meta = source.meta_json if isinstance(source.meta_json, Mapping) else {}
            fallback_geometry_type = source_meta.get("geometryType")
            if isinstance(fallback_geometry_type, str) and fallback_geometry_type:
                geometry_type = fallback_geometry_type
        if isinstance(geometry_type, str) and geometry_type:
            meta["geometryType"] = geometry_type
        if bbox_wgs84 is not None:
            meta["bboxWgs84"] = list(bbox_wgs84)
        if warnings:
            meta["warnings"] = list(dict.fromkeys(warnings))
        _LOGGER.info(
            "reproject.vector_completed",
            sourceDatasetId=spec.source_dataset_id,
            targetDatasetId=target_id,
            sourceTable=source_table,
            targetTable=target_table,
            targetSrid=spec.target_srid,
            featureCount=int(table_meta.feature_count),
            fieldCount=len(fields),
            bboxWgs84=list(bbox_wgs84) if bbox_wgs84 is not None else None,
        )
        return DatasetUpdate(
            status="ready",
            table_name=target_table,
            srid=spec.target_srid,
            bbox=bbox_wgs84,
            meta_json=meta,
        )

    @staticmethod
    def _read_table_metadata(ctx: JobContext, table_name: str) -> VectorTableMetadata:
        try:
            return ctx.repository.get_vector_table_metadata(table_name)
        except Exception as exc:
            raise HandlerError(f"读取 PostGIS 空间表 {table_name} 元数据失败: {exc}") from exc

    @staticmethod
    def _resolve_vector_wgs84_bbox(
        ctx: JobContext,
        *,
        target_table: str,
        target_srid: int,
        conninfo: str,
        pg_env: Mapping[str, str],
        table_meta: VectorTableMetadata,
        source: Dataset,
        warnings: list[str],
    ) -> tuple[BBox | None, dict[str, Any]]:
        """回读目标表的 WGS84 范围（``gis_datasets.bbox`` 约定始终为 WGS84）。

        首选把目标表只读导出为 EPSG:4326 GeoJSON 后用 ``ogrinfo`` 读取 extent；
        回读失败时仅在能确定是 WGS84 的前提下回退（目标 SRID=4326 的表元数据
        bbox，或源数据集 bbox），并记录 warning。
        """

        probe = ctx.scratch_dir / "target_wgs84.geojson"
        probe.unlink(missing_ok=True)
        summary_meta: dict[str, Any] = {}
        try:
            ctx.run_gdal(
                build_vector_export_command(
                    source_table=target_table,
                    conninfo=conninfo,
                    output=probe,
                ),
                extra_env=pg_env,
            )
            ctx.check_cancelled()
            if not probe.is_file() or probe.stat().st_size <= 0:
                warnings.append("回读目标表 WGS84 范围失败：未生成有效的临时 GeoJSON")
            else:
                info_result = ctx.run_gdal(["ogrinfo", "-json", "-so", "-al", str(probe)])
                ctx.check_cancelled()
                info = load_gdal_json(info_result.stdout, tool="ogrinfo")
                summary = summarize_vector(info)
                summary_meta = dict(summary.meta)
                bbox = _valid_wgs84_bbox(summary.source_extent)
                if bbox is not None:
                    return bbox, summary_meta
                warnings.append("回读目标表 WGS84 范围失败：extent 为空或超出 WGS84 合法范围")
        except TaskCanceledError:
            raise
        except Exception as exc:
            warnings.append(f"回读目标表 WGS84 范围失败: {_short_error(exc)}")
            _LOGGER.warning(
                "reproject.vector_bbox_probe_failed",
                targetTable=target_table,
                error=_short_error(exc),
            )

        # 回退 1：目标 SRID 就是 4326 时，仓库读取的表 extent 即为 WGS84。
        if target_srid == 4326:
            table_bbox = _valid_wgs84_bbox(table_meta.bbox)
            if table_bbox is not None:
                warnings.append("已回退到目标表元数据 bbox（目标 SRID=4326，WGS84）")
                return table_bbox, summary_meta
        # 回退 2：源数据集 bbox 按 gis_datasets 约定为 WGS84，重投影不改变地理范围。
        source_bbox = _valid_wgs84_bbox(source.bbox)
        if source_bbox is not None:
            warnings.append("已回退到源数据集 bbox（WGS84）")
            return source_bbox, summary_meta
        warnings.append("无法确定目标矢量表的 WGS84 范围，bbox 留空")
        return None, summary_meta

    # ------------------------------------------------------------------
    # 影像重投影
    # ------------------------------------------------------------------
    def _reproject_imagery(
        self, ctx: JobContext, spec: ReprojectParams, source: Dataset
    ) -> DatasetUpdate:
        target_id = ctx.dataset.id
        warnings: list[str] = []
        source_path, source_key, source_from = self._prepare_imagery_source(
            ctx, spec, source, warnings
        )
        ctx.check_cancelled()
        _require_non_empty_file(source_path, what="下载源影像")
        ctx.report_progress(20)

        warped_path = ctx.scratch_dir / "warped.tif"
        warped_path.unlink(missing_ok=True)
        try:
            ctx.run_gdal(
                build_imagery_warp_command(
                    source=source_path,
                    output=warped_path,
                    target_srid=spec.target_srid,
                )
            )
        except TaskCanceledError:
            raise
        except HandlerError as exc:
            raise HandlerError(
                f"gdalwarp 重投影影像到 EPSG:{spec.target_srid} 失败: {exc}"
            ) from exc
        ctx.check_cancelled()
        _require_non_empty_file(warped_path, what="gdalwarp 重投影影像")
        ctx.report_progress(55)

        cog_key = build_cog_key(target_id)
        cog_path = ctx.output_dir / "cog" / f"{target_id}.tif"
        cog_path.parent.mkdir(parents=True, exist_ok=True)
        cog_path.unlink(missing_ok=True)
        ctx.report_progress(65)
        ctx.check_cancelled()
        try:
            ctx.run_gdal(build_cog_translate_command(source=warped_path, output=cog_path))
        except TaskCanceledError:
            raise
        except HandlerError as exc:
            raise HandlerError(f"gdal_translate 生成 COG 失败: {exc}") from exc
        ctx.check_cancelled()
        _require_non_empty_file(cog_path, what="gdal_translate 生成 COG")
        ctx.report_progress(78)

        # 以最终落盘的 COG 为准读取元数据，确保入库信息与上传产物一致。
        final_info = self._read_gdalinfo(ctx, cog_path)
        final_summary = summarize_raster(final_info)
        self._assert_cog_layout(final_info)
        ctx.check_cancelled()
        if final_summary.srid is None:
            warnings.append(f"无法从最终 COG 识别坐标系，按目标 EPSG:{spec.target_srid} 回写 srid")
        elif final_summary.srid != spec.target_srid:
            raise HandlerError(
                f"重投影后的 COG 坐标系不是目标 EPSG:{spec.target_srid}"
                f"（实际 SRID={final_summary.srid!r}）"
            )
        ctx.report_progress(86)

        bbox = _valid_wgs84_bbox(final_summary.bbox)
        if bbox is None:
            fallback_bbox = _valid_wgs84_bbox(source.bbox)
            if fallback_bbox is not None:
                bbox = fallback_bbox
                warnings.append("无法从最终 COG 读取 WGS84 范围，已回退到源数据集 bbox（WGS84）")
            else:
                warnings.append("无法确定重投影后影像的 WGS84 范围，bbox 留空")

        ctx.check_cancelled()
        try:
            uploaded_key = ctx.storage.upload_cog(cog_key, cog_path, dataset_id=target_id)
        except TaskCanceledError:
            raise
        except Exception as exc:
            raise HandlerError(f"上传 COG 到 gis-cog 失败: {exc}") from exc
        if uploaded_key != cog_key:
            raise HandlerError(
                f"上传返回的 Key 与契约不一致: 期望 {cog_key!r}，实际 {uploaded_key!r}"
            )
        ctx.check_cancelled()
        ctx.report_progress(95)

        meta: dict[str, Any] = dict(final_summary.meta)
        meta.update(
            {
                "kind": "imagery",
                "generator": "reproject",
                "reprojected": True,
                "sourceDatasetId": spec.source_dataset_id,
                "targetDatasetId": target_id,
                "sourceSrid": source.srid,
                "targetSrid": spec.target_srid,
                "cogKey": cog_key,
                "artifactKey": cog_key,
                "sourceKey": source_key,
                "sourceFrom": source_from,
            }
        )
        if bbox is not None:
            meta["bboxWgs84"] = list(bbox)
        if warnings:
            meta["warnings"] = list(dict.fromkeys(warnings))
        _LOGGER.info(
            "reproject.imagery_completed",
            sourceDatasetId=spec.source_dataset_id,
            targetDatasetId=target_id,
            targetSrid=spec.target_srid,
            sourceFrom=source_from,
            cogKey=cog_key,
            width=final_summary.meta.get("width"),
            height=final_summary.meta.get("height"),
            bandCount=final_summary.meta.get("bandCount"),
            bboxWgs84=list(bbox) if bbox is not None else None,
            bytes=cog_path.stat().st_size,
        )
        return DatasetUpdate(
            status="ready",
            cog_key=cog_key,
            artifact_key=cog_key,
            srid=spec.target_srid,
            bbox=bbox,
            meta_json=meta,
        )

    def _prepare_imagery_source(
        self,
        ctx: JobContext,
        spec: ReprojectParams,
        source: Dataset,
        warnings: list[str],
    ) -> tuple[Path, str, str]:
        """下载影像源：优先 ``cog/`` 产物，失败/缺失时回退 ``raw_key``（记录 warning）。"""

        artifact = source.artifact_key
        if isinstance(artifact, str) and artifact.startswith("cog/"):
            try:
                suffix = safe_suffix_from_key(artifact) or ".tif"
                destination = ctx.input_dir / f"source_cog{suffix}"
                destination.unlink(missing_ok=True)
                ctx.report_progress(8)
                downloaded = ctx.storage.download_cog(artifact, destination)
                path = Path(downloaded)
                if not path.is_file() or path.stat().st_size <= 0:
                    raise HandlerError(f"从 gis-cog 下载的 COG 对象为空: {artifact}")
                ctx.check_cancelled()
                return path, artifact, "cog"
            except TaskCanceledError:
                raise
            except Exception as exc:
                warnings.append(
                    f"读取 gis-cog artifact_key 失败，回退 gis-raw: {_short_error(exc)}"
                )
                _LOGGER.warning(
                    "reproject.cog_fallback",
                    sourceDatasetId=spec.source_dataset_id,
                    error=_short_error(exc),
                )
        elif isinstance(artifact, str) and artifact.strip():
            warnings.append(
                f"源数据集 artifact_key 不是 cog/ 产物（{artifact!r}），回退 gis-raw 原始影像"
            )
        else:
            warnings.append("源数据集缺少 cog/ artifact_key，回退 gis-raw 原始影像")

        raw_key = source.raw_key
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise HandlerError("源影像数据集缺少可用 artifact_key 与 raw_key，无法读取影像")
        try:
            suffix = safe_suffix_from_key(raw_key)
        except ValueError as exc:
            raise HandlerError(f"非法的源影像 raw_key: {exc}") from exc
        if suffix not in _RASTER_SUFFIXES:
            supported = " / ".join(sorted(_RASTER_SUFFIXES))
            raise HandlerError(
                f"源影像 raw_key 格式不受支持: {suffix or '<无扩展名>'}（仅支持 {supported}）"
            )
        destination = ctx.input_dir / f"source_raw{suffix}"
        destination.unlink(missing_ok=True)
        ctx.report_progress(12)
        try:
            downloaded = ctx.storage.download_raw(raw_key, destination)
        except TaskCanceledError:
            raise
        except Exception as exc:
            raise HandlerError(f"从 gis-raw 下载源影像失败: {exc}") from exc
        ctx.check_cancelled()
        return Path(downloaded), raw_key, "raw"

    @staticmethod
    def _read_gdalinfo(ctx: JobContext, path: Path) -> dict[str, Any]:
        result = ctx.run_gdal(["gdalinfo", "-json", str(path)])
        return load_gdal_json(result.stdout, tool="gdalinfo")

    @staticmethod
    def _assert_cog_layout(info: dict[str, Any]) -> None:
        """校验最终文件确为 COG 布局（GDAL COG 驱动在 IMAGE_STRUCTURE 写入 LAYOUT）。"""

        layout: Any = None
        metadata = info.get("metadata")
        if isinstance(metadata, dict):
            image_structure = metadata.get("IMAGE_STRUCTURE")
            if isinstance(image_structure, dict):
                layout = image_structure.get("LAYOUT")
        if isinstance(layout, str) and layout.upper() == "COG":
            return
        raise HandlerError(
            f"生成的 GeoTIFF 未通过 COG 布局校验（IMAGE_STRUCTURE.LAYOUT={layout!r}）"
        )


__all__ = [
    "DEFAULT_TARGET_SRID",
    "MAX_TARGET_SRID",
    "MIN_TARGET_SRID",
    "ReprojectHandler",
    "ReprojectParams",
    "build_cog_translate_command",
    "build_imagery_warp_command",
    "build_vector_export_command",
    "build_vector_import_command",
    "parse_reproject_params",
]
