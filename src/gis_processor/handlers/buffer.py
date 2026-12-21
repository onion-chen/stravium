"""``buffer`` 算子：对矢量数据集执行以米为单位的测地缓冲区分析。

- 仅支持 ``vector`` 类别；非矢量数据集直接抛出 :class:`HandlerError`。
- 参数校验：``distanceMeters``（兼容 ``distance_meters`` 与 ``distance`` + ``unit``），
  必须是正的有限数值且不超过安全上限 100000 米；``segments`` 可选，默认 8，
  必须为 1-64 的整数。
- 表准备：目标表 ``gis_data.layer_{dataset_id}`` 已存在时直接原地缓冲；否则先从
  ``gis-raw`` 下载/安全解包原始矢量并复用 ``ingest_vector`` 的 ``ogr2ogr`` 导入逻辑
  建表，再调用 :meth:`Repository.buffer_vector_table` 执行参数化 PostGIS
  ``ST_Buffer(geom::geography, %s)::geometry``。
- 回写：``table_name`` / ``srid=4326`` / ``bbox`` / ``meta_json`` / ``status=ready``，
  不修改 ``artifact_key``。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from gis_processor.handlers.base import (
    HandlerError,
    JobContext,
    JobHandler,
    TaskCanceledError,
)
from gis_processor.handlers.common import prepare_source, resolve_asset_kind
from gis_processor.handlers.gdal_utils import load_gdal_json, summarize_vector
from gis_processor.handlers.ingest_vector import build_ogr2ogr_command
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate, spatial_table_name

_LOGGER = get_logger(__name__)

# 缓冲区距离安全上限（米）与圆弧分段数默认值/合法范围。
MAX_BUFFER_DISTANCE_METERS = 100_000.0
DEFAULT_BUFFER_SEGMENTS = 8
MIN_BUFFER_SEGMENTS = 1
MAX_BUFFER_SEGMENTS = 64
# ``distance`` 别名 + ``unit`` 时允许的明确米制单位（大小写不敏感）。
_METRE_UNITS = frozenset({"meters", "meter", "m", "米"})
# GDAL PostgreSQL 驱动默认 FID 列名与几何列名，不属于业务属性字段。
_SYSTEM_COLUMNS = frozenset({"ogc_fid", "geom"})


def _as_finite_float(value: Any) -> float | None:
    """把 int/float（排除 bool）转为有限 float；非法或非有限返回 None。"""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _parse_distance(value: Any, *, name: str) -> float:
    """校验单个缓冲距离参数：正的有限数值且不超过安全上限。"""

    number = _as_finite_float(value)
    if number is None:
        raise HandlerError(f"buffer 参数 {name} 必须是有限数值（单位：米）")
    if number <= 0.0:
        raise HandlerError(f"buffer 参数 {name} 必须大于 0 米")
    if number > MAX_BUFFER_DISTANCE_METERS:
        raise HandlerError(f"buffer 参数 {name} 超过安全上限 {MAX_BUFFER_DISTANCE_METERS:g} 米")
    return float(number)


def _parse_segments(value: Any) -> int:
    """校验可选的圆弧分段数 ``segments``：整数 1-64，默认 8。"""

    if value is None:
        return DEFAULT_BUFFER_SEGMENTS
    if isinstance(value, bool) or not isinstance(value, int):
        raise HandlerError("buffer 参数 segments 必须是 1-64 的整数")
    if not MIN_BUFFER_SEGMENTS <= value <= MAX_BUFFER_SEGMENTS:
        raise HandlerError(
            f"buffer 参数 segments 必须在 {MIN_BUFFER_SEGMENTS}-{MAX_BUFFER_SEGMENTS} 之间"
        )
    return int(value)


def parse_buffer_params(params: Any) -> tuple[float, int]:
    """校验 ``buffer`` 任务参数并返回 ``(distance_meters, segments)``。

    支持三种距离写法（互斥）：

    - ``distanceMeters``；
    - ``distance_meters``（可同时提供，但必须与 ``distanceMeters`` 一致）；
    - ``distance`` + ``unit``（``unit`` 若提供必须是明确米制：meters/meter/m/米）。
    """

    if not isinstance(params, Mapping):
        raise HandlerError("任务参数 params_json 必须是 JSON 对象")

    unit_given = "unit" in params and params.get("unit") is not None
    if unit_given:
        unit = params.get("unit")
        if not isinstance(unit, str) or unit.strip().lower() not in _METRE_UNITS:
            raise HandlerError(
                f"buffer 参数 unit 仅支持米制单位（meters/meter/m/米），收到 {unit!r}"
            )

    camel = params.get("distanceMeters")
    snake = params.get("distance_meters")
    plain = params.get("distance")

    metres_values: list[tuple[str, float]] = []
    if camel is not None:
        metres_values.append(("distanceMeters", _parse_distance(camel, name="distanceMeters")))
    if snake is not None:
        metres_values.append(("distance_meters", _parse_distance(snake, name="distance_meters")))
    if metres_values and plain is not None:
        raise HandlerError(
            "buffer 参数不能同时使用 distanceMeters/distance_meters 与 distance(+unit)"
        )
    if len(metres_values) == 2 and metres_values[0][1] != metres_values[1][1]:
        raise HandlerError("buffer 参数 distanceMeters 与 distance_meters 不一致")

    if metres_values:
        distance = metres_values[0][1]
    elif plain is not None:
        distance = _parse_distance(plain, name="distance")
    else:
        raise HandlerError(
            "buffer 参数缺少距离：请提供 distanceMeters（或 distance_meters / distance+unit）"
        )
    segments = _parse_segments(params.get("segments"))
    return distance, segments


def build_buffer_import_command(
    *, conninfo: str, dataset_id: int, source: Any, layer_name: str
) -> list[str]:
    """构造 buffer 建表用的 ``ogr2ogr`` 命令：与 ingest_vector 一致并强制通用几何类型。

    ``ST_Buffer`` 会把点/线变为面，列类型可能随源几何变化；``-nlt GEOMETRY`` 让
    PostGIS 目标列使用通用 ``geometry`` 类型，避免带 typmod 的列拒绝写回。
    """

    base = build_ogr2ogr_command(
        conninfo=conninfo,
        dataset_id=dataset_id,
        source=source,
        layer_name=layer_name,
    )
    # 在 ``-t_srs EPSG:4326`` 之后插入 ``-nlt GEOMETRY``（其余参数与 ingest_vector 完全一致）。
    insert_at = base.index("EPSG:4326") + 1
    return [*base[:insert_at], "-nlt", "GEOMETRY", *base[insert_at:]]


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


class BufferHandler(JobHandler):
    """矢量缓冲区算子（``buffer``，重型队列）：仅支持 vector 数据集。"""

    job_type = "buffer"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """校验参数、准备矢量表、执行原地缓冲并返回待原子写回的数据集字段。"""

        ctx.check_cancelled()
        distance, segments = parse_buffer_params(ctx.job.params_json)
        kind = resolve_asset_kind(ctx.dataset)
        if kind != "vector":
            raise HandlerError(f"buffer 仅支持矢量（vector）数据集，当前类别为 {kind!r}")
        target_table = spatial_table_name(ctx.dataset.id)
        ctx.report_progress(5)
        ctx.check_cancelled()

        try:
            table_exists = bool(ctx.repository.vector_table_exists(target_table))
        except Exception as exc:
            raise HandlerError(f"检查 PostGIS 目标表 {target_table} 失败: {exc}") from exc

        if table_exists:
            ctx.report_progress(30)
        else:
            self._import_vector_table(ctx, target_table)
            try:
                created = bool(ctx.repository.vector_table_exists(target_table))
            except Exception as exc:
                raise HandlerError(f"导入后检查 PostGIS 目标表 {target_table} 失败: {exc}") from exc
            if not created:
                raise HandlerError(f"矢量表 {target_table} 导入后仍不存在，无法执行 buffer")
        ctx.check_cancelled()

        ctx.report_progress(55)
        try:
            ctx.repository.buffer_vector_table(
                target_table,
                distance_meters=distance,
                segments=segments,
            )
        except TaskCanceledError:
            raise
        except Exception as exc:
            raise HandlerError(
                f"对 PostGIS 表 {target_table} 执行 ST_Buffer 缓冲区分析失败: {exc}"
            ) from exc
        ctx.check_cancelled()
        ctx.report_progress(85)

        try:
            table_meta = ctx.repository.get_vector_table_metadata(target_table)
        except Exception as exc:
            raise HandlerError(f"读取 PostGIS 空间表 {target_table} 元数据失败: {exc}") from exc

        fields = _business_fields(table_meta)
        meta: dict[str, Any] = {
            "kind": "vector",
            "featureCount": int(table_meta.feature_count),
            "fields": fields,
            "buffer": {
                "distanceMeters": float(distance),
                "segments": int(segments),
            },
        }
        _LOGGER.info(
            "buffer.completed",
            tableName=target_table,
            distanceMeters=float(distance),
            segments=int(segments),
            importedFromRaw=not table_exists,
            featureCount=table_meta.feature_count,
            fieldCount=len(fields),
            bbox=list(table_meta.bbox) if table_meta.bbox else None,
        )
        ctx.report_progress(94)
        return DatasetUpdate(
            status="ready",
            table_name=target_table,
            srid=4326,
            bbox=table_meta.bbox,
            meta_json=meta,
        )

    def _import_vector_table(self, ctx: JobContext, target_table: str) -> None:
        """目标表不存在时，从 ``gis-raw`` 下载原始矢量并复刻 ``ingest_vector`` 导入。"""

        raw_key = ctx.dataset.raw_key
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise HandlerError("矢量表不存在且数据集缺少 raw_key，无法导入原始矢量后执行 buffer")

        prepared = prepare_source(ctx, data_type="vector")
        source = prepared.path
        ctx.check_cancelled()
        ctx.report_progress(38)
        info_result = ctx.run_gdal(["ogrinfo", "-json", "-so", "-al", str(source)])
        ctx.check_cancelled()
        info = load_gdal_json(info_result.stdout, tool="ogrinfo")
        summary = summarize_vector(info)
        layer_name = summary.meta.get("layerName")
        if not isinstance(layer_name, str) or not layer_name.strip():
            raise HandlerError("无法确定矢量源的首个图层名称，无法建表执行 buffer")
        if layer_name.startswith("-"):
            raise HandlerError("矢量图层名以 '-' 开头，拒绝作为命令行参数传递")
        layer_count = summary.meta.get("layerCount")
        if isinstance(layer_count, int) and layer_count > 1:
            _LOGGER.warning(
                "buffer.multiple_layers_first_only",
                layerCount=layer_count,
                selectedLayer=layer_name,
            )
        ctx.report_progress(42)
        ctx.check_cancelled()
        command = build_buffer_import_command(
            conninfo=ctx.postgres_ogr_conninfo(),
            dataset_id=ctx.dataset.id,
            source=source,
            layer_name=layer_name,
        )
        ctx.run_gdal(command, extra_env=ctx.postgres_env())
        ctx.check_cancelled()
        ctx.report_progress(50)
        _LOGGER.info(
            "buffer.table_imported",
            tableName=target_table,
            sourceLayer=layer_name,
        )


__all__ = [
    "DEFAULT_BUFFER_SEGMENTS",
    "MAX_BUFFER_DISTANCE_METERS",
    "MAX_BUFFER_SEGMENTS",
    "MIN_BUFFER_SEGMENTS",
    "BufferHandler",
    "build_buffer_import_command",
    "parse_buffer_params",
]
