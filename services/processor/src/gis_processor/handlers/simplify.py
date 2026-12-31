"""``simplify`` 算子：基于 PostGIS 对矢量表做抽稀简化并写入派生目标表。

- 仅支持 ``vector`` 源数据集与 ``vector`` 目标数据集；源表
  ``gis_data.layer_{sourceDatasetId}`` 只读，目标表
  ``gis_data.layer_{targetDatasetId}`` 由 :meth:`Repository.simplify_vector_table`
  创建/重建并建立 GIST 索引（``ST_SimplifyPreserveTopology`` / ``ST_Simplify``）。
- 参数严格校验：``sourceDatasetId`` / ``targetDatasetId`` 为正整数且目标必须与
  任务关联的派生数据集一致；``tolerance`` 为正的有限数值（默认 ``0.0001`` 度）；
  ``preserveTopology`` 为布尔值（默认 ``True``）；``outputName`` 由控制面处理，
  本算子忽略。
- 目标表固定按 EPSG:4326 记录：回写 ``table_name`` / ``srid=4326`` / ``bbox`` /
  ``meta_json`` 与 ``status=ready``；源表、源数据集均不修改。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from gis_processor.handlers.base import (
    HandlerError,
    JobContext,
    JobHandler,
    TaskCanceledError,
)
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate, spatial_table_name, validate_spatial_table_name

_LOGGER = get_logger(__name__)

# 默认抽稀容差（WGS84 度）与目标表的固定 SRID。
DEFAULT_SIMPLIFY_TOLERANCE = 0.0001
SIMPLIFY_TABLE_SRID = 4326
# 与 PostGIS Repository 使用的简化函数名保持一致。
METHOD_PRESERVE_TOPOLOGY = "ST_SimplifyPreserveTopology"
METHOD_SIMPLIFY = "ST_Simplify"
# GDAL PostgreSQL 驱动默认 FID 列名与几何列名，不属于业务属性字段。
_SYSTEM_COLUMNS = frozenset({"ogc_fid", "geom"})
_TOLERANCE_ERROR = "simplify 参数 tolerance 必须是大于 0 的有限数值（WGS84 度）"
_PRESERVE_TOPOLOGY_ERROR = "simplify 参数 preserveTopology 必须是布尔值 true 或 false"


@dataclass(frozen=True, slots=True)
class SimplifySpec:
    """已校验的 ``simplify`` 参数。"""

    source_dataset_id: int
    target_dataset_id: int
    tolerance: float = DEFAULT_SIMPLIFY_TOLERANCE
    preserve_topology: bool = True


def _positive_int(value: Any, *, name: str) -> int:
    """仅接受正整数（拒绝 bool、浮点、字符串与 <=0）。"""

    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HandlerError(f"simplify 参数 {name} 必须是正整数数据集 ID")
    return int(value)


def _parse_tolerance(value: Any) -> float:
    """校验 ``tolerance``：严格 int/float（非 bool）、有限且 > 0。"""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HandlerError(_TOLERANCE_ERROR)
    try:
        number = float(value)
    except (OverflowError, ValueError):
        # 超大整数无法转为有限 float。
        raise HandlerError(_TOLERANCE_ERROR) from None
    if not math.isfinite(number):
        raise HandlerError(_TOLERANCE_ERROR)
    if number <= 0.0:
        raise HandlerError(_TOLERANCE_ERROR)
    return number


def _parse_preserve_topology(value: Any) -> bool:
    """校验 ``preserveTopology``：只接受真正的 bool（拒绝 0/1、字符串、None）。"""

    if not isinstance(value, bool):
        raise HandlerError(_PRESERVE_TOPOLOGY_ERROR)
    return value


def parse_simplify_params(params: Any) -> SimplifySpec:
    """严格校验 ``simplify`` 任务参数并返回 :class:`SimplifySpec`。

    ``sourceDatasetId`` / ``targetDatasetId`` 必填；``tolerance`` 缺省为
    ``0.0001``，``preserveTopology`` 缺省为 ``True``；``outputName`` 等额外字段
    不参与运算，直接忽略。显式传入 ``None`` 视为非法值而非缺省。
    """

    if not isinstance(params, Mapping):
        raise HandlerError("任务参数 params_json 必须是 JSON 对象")
    source_raw = params.get("sourceDatasetId")
    target_raw = params.get("targetDatasetId")
    if source_raw is None:
        raise HandlerError("simplify 参数缺少 sourceDatasetId（正整数数据集 ID）")
    if target_raw is None:
        raise HandlerError("simplify 参数缺少 targetDatasetId（正整数数据集 ID）")
    source_id = _positive_int(source_raw, name="sourceDatasetId")
    target_id = _positive_int(target_raw, name="targetDatasetId")
    tolerance = (
        DEFAULT_SIMPLIFY_TOLERANCE
        if "tolerance" not in params
        else _parse_tolerance(params["tolerance"])
    )
    preserve_topology = (
        True
        if "preserveTopology" not in params
        else _parse_preserve_topology(params["preserveTopology"])
    )
    return SimplifySpec(
        source_dataset_id=source_id,
        target_dataset_id=target_id,
        tolerance=float(tolerance),
        preserve_topology=preserve_topology,
    )


def _business_fields(table_meta: Any) -> list[dict[str, Any]]:
    """过滤 PostGIS 系统列（``ogc_fid`` / ``geom``），只保留业务属性字段。"""

    fields: list[dict[str, Any]] = []
    for field in getattr(table_meta, "fields", ()) or ():
        if not isinstance(field, Mapping):
            continue
        if str(field.get("name", "")).lower() in _SYSTEM_COLUMNS:
            continue
        fields.append(dict(field))
    return fields


def _coerce_bbox(value: Any) -> tuple[float, float, float, float] | None:
    """把目标表元数据 bbox 规范为 4 个有限浮点数；缺失或非法返回 ``None``。"""

    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    numbers: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            return None
        try:
            number = float(item)
        except (OverflowError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        numbers.append(number)
    minx, miny, maxx, maxy = numbers
    if minx > maxx or miny > maxy:
        return None
    return (minx, miny, maxx, maxy)


def _bbox_in_wgs84_range(bbox: tuple[float, float, float, float]) -> bool:
    """确认 bbox 落在 WGS84 经纬度合法范围内。"""

    minx, miny, maxx, maxy = bbox
    return (
        -180.0 <= minx <= 180.0
        and -180.0 <= maxx <= 180.0
        and -90.0 <= miny <= 90.0
        and -90.0 <= maxy <= 90.0
    )


def _read_target_metadata(ctx: JobContext, target_table: str) -> Any:
    try:
        return ctx.repository.get_vector_table_metadata(target_table)
    except TaskCanceledError:
        raise
    except Exception as exc:
        raise HandlerError(f"读取 PostGIS 目标表 {target_table} 元数据失败: {exc}") from exc


class SimplifyHandler(JobHandler):
    """矢量抽稀算子（``simplify``，重型队列）：仅支持 vector 源/目标数据集。"""

    job_type = "simplify"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """校验参数与数据集后调用 Repository 抽稀，并返回待原子写回的目标字段。"""

        ctx.check_cancelled()
        spec = parse_simplify_params(ctx.job.params_json)
        source_id = spec.source_dataset_id
        target_id = spec.target_dataset_id
        tolerance = spec.tolerance
        preserve_topology = spec.preserve_topology

        if target_id != ctx.dataset.id or target_id != ctx.job.dataset_id:
            raise HandlerError(
                "targetDatasetId 必须与任务关联的派生数据集一致："
                f"params={target_id}, dataset={ctx.dataset.id}, job={ctx.job.dataset_id}"
            )
        target_kind = resolve_asset_kind(ctx.dataset)
        if target_kind != "vector":
            raise HandlerError(f"simplify 仅支持 vector 数据集，目标数据集类别为 {target_kind!r}")
        if source_id == target_id:
            raise HandlerError(
                "simplify 的 sourceDatasetId 与 targetDatasetId 不能相同（源表必须只读）"
            )
        # 先确认 Repository 具备抽稀能力，避免旧版实现走到一半才失败。
        simplify_fn = self._resolve_simplify_method(ctx)
        ctx.report_progress(5)

        source_dataset = self._load_source_dataset(ctx, source_id)
        source_kind = resolve_asset_kind(source_dataset)
        if source_kind != "vector":
            raise HandlerError(
                f"simplify 仅支持 vector 数据集，源数据集 {source_id} 类别为 {source_kind!r}"
            )
        ctx.check_cancelled()

        try:
            source_table = spatial_table_name(source_id)
            target_table = spatial_table_name(ctx.dataset.id)
            validate_spatial_table_name(source_table)
            validate_spatial_table_name(target_table)
        except ValueError as exc:
            raise HandlerError(f"simplify 空间表名不合法: {exc}") from exc
        if source_table == target_table:
            raise HandlerError("simplify 源表与目标表不能相同，源表必须保持只读")
        ctx.report_progress(20)

        self._ensure_source_table_exists(ctx, source_id, source_table)
        ctx.check_cancelled()
        ctx.report_progress(40)
        ctx.check_cancelled()

        try:
            simplify_fn(
                source_table,
                target_table,
                tolerance=tolerance,
                preserve_topology=preserve_topology,
            )
        except TaskCanceledError:
            raise
        except NotImplementedError as exc:
            raise HandlerError(
                "当前 Repository 的 simplify_vector_table 尚未实现，无法执行矢量抽稀"
            ) from exc
        except Exception as exc:
            raise HandlerError(
                f"对 PostGIS 源表 {source_table} 执行矢量抽稀并写入目标表 "
                f"{target_table} 失败: {exc}"
            ) from exc
        ctx.check_cancelled()
        ctx.report_progress(75)

        table_meta = _read_target_metadata(ctx, target_table)
        ctx.check_cancelled()
        ctx.report_progress(90)

        fields = _business_fields(table_meta)
        feature_count = int(getattr(table_meta, "feature_count", 0) or 0)
        raw_bbox = getattr(table_meta, "bbox", None)
        bbox = _coerce_bbox(raw_bbox)
        method = METHOD_PRESERVE_TOPOLOGY if preserve_topology else METHOD_SIMPLIFY
        warnings: list[str] = []
        if bbox is None:
            if raw_bbox is not None:
                warnings.append("目标表元数据 bbox 不是 4 个有限数值，无法确认 WGS84 范围")
            else:
                warnings.append("目标表没有要素或无法计算范围，bboxWgs84 为空")
        elif not _bbox_in_wgs84_range(bbox):
            warnings.append("目标表 bbox 超出 WGS84 经纬度范围，源表可能不是 EPSG:4326")
        source_srid = getattr(source_dataset, "srid", None)
        if (
            isinstance(source_srid, int)
            and not isinstance(source_srid, bool)
            and source_srid != SIMPLIFY_TABLE_SRID
        ):
            warnings.append(
                f"源数据集声明 SRID={source_srid}，simplify 按 EPSG:4326 记录目标范围，"
                "请确认源表实际坐标系"
            )

        meta: dict[str, Any] = {
            "kind": "vector",
            "generator": "simplify",
            "sourceDatasetId": source_id,
            "targetDatasetId": target_id,
            "sourceTable": source_table,
            "targetTable": target_table,
            "tolerance": tolerance,
            "preserveTopology": preserve_topology,
            "method": method,
            "featureCount": feature_count,
            "fields": fields,
            "bboxWgs84": list(bbox) if bbox is not None else None,
        }
        if warnings:
            meta["warnings"] = warnings

        _LOGGER.info(
            "simplify.completed",
            sourceDatasetId=source_id,
            targetDatasetId=target_id,
            sourceTable=source_table,
            targetTable=target_table,
            tolerance=tolerance,
            preserveTopology=preserve_topology,
            method=method,
            featureCount=feature_count,
            fieldCount=len(fields),
            bboxWgs84=list(bbox) if bbox is not None else None,
            warningCount=len(warnings),
        )
        ctx.report_progress(95)
        return DatasetUpdate(
            status="ready",
            table_name=target_table,
            srid=SIMPLIFY_TABLE_SRID,
            bbox=bbox,
            meta_json=meta,
        )

    @staticmethod
    def _load_source_dataset(ctx: JobContext, source_id: int) -> Any:
        """按 ``sourceDatasetId`` 通过 Repository 查询源数据集；不存在则报错。"""

        getter = getattr(ctx.repository, "get_dataset", None)
        if not callable(getter):
            raise HandlerError(
                "当前 Repository 未实现 get_dataset，无法校验 sourceDatasetId 对应的源数据集"
            )
        try:
            source_dataset = getter(source_id)
        except TaskCanceledError:
            raise
        except Exception as exc:
            raise HandlerError(f"读取源数据集 {source_id} 失败: {exc}") from exc
        if source_dataset is None:
            raise HandlerError(f"sourceDatasetId={source_id} 对应的源数据集不存在")
        return source_dataset

    @staticmethod
    def _resolve_simplify_method(ctx: JobContext) -> Any:
        """取得 Repository 抽稀方法；旧版 Repository 缺失时给出明确错误。"""

        simplify_fn = getattr(ctx.repository, "simplify_vector_table", None)
        if not callable(simplify_fn):
            raise HandlerError(
                "当前 Repository 未实现 simplify_vector_table，无法执行矢量抽稀"
                "（请使用支持 simplify 的 Repository 实现）"
            )
        return simplify_fn

    @staticmethod
    def _ensure_source_table_exists(ctx: JobContext, source_id: int, source_table: str) -> None:
        """变更前尽量通过 Repository 校验源表存在；旧版无该方法时交由抽稀方法校验。"""

        checker = getattr(ctx.repository, "vector_table_exists", None)
        if not callable(checker):
            return
        try:
            exists = bool(checker(source_table))
        except TaskCanceledError:
            raise
        except Exception as exc:
            raise HandlerError(f"检查 PostGIS 源表 {source_table} 失败: {exc}") from exc
        if not exists:
            raise HandlerError(
                f"sourceDatasetId={source_id} 对应的源表 {source_table} 不存在，无法执行 simplify"
            )


__all__ = [
    "DEFAULT_SIMPLIFY_TOLERANCE",
    "METHOD_PRESERVE_TOPOLOGY",
    "METHOD_SIMPLIFY",
    "SIMPLIFY_TABLE_SRID",
    "SimplifyHandler",
    "SimplifySpec",
    "parse_simplify_params",
]
