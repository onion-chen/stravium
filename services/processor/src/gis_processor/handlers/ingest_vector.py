"""``ingest_vector`` 算子：矢量统一重投影为 EPSG:4326 并导入 PostGIS。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.common import explicit_data_type, prepare_source
from gis_processor.handlers.gdal_utils import (
    load_gdal_json,
    summarize_vector,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate, spatial_table_name

_LOGGER = get_logger(__name__)

# GDAL PostgreSQL 驱动默认 FID 列名与几何列名，不属于业务属性字段。
_SYSTEM_COLUMNS = frozenset({"ogc_fid", "geom"})


def build_ogr2ogr_command(
    *,
    conninfo: str,
    dataset_id: int,
    source: Path,
    layer_name: str,
) -> list[str]:
    """构造受控的 ``ogr2ogr`` 参数列表。

    ``conninfo`` 为不含密码的 ``PG:`` 连接串；密码只经环境变量 ``PGPASSWORD``
    传入。目标表名由整数 ``dataset_id`` 严格按白名单生成，避免 SQL 注入。
    """

    target_table = spatial_table_name(dataset_id)
    return [
        "ogr2ogr",
        "-f",
        "PostgreSQL",
        "-t_srs",
        "EPSG:4326",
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
        str(source),
        layer_name,
    ]


class IngestVectorHandler(JobHandler):
    """矢量入库算子（``ingest_vector``，可运行于 light 或 heavy 队列）。

    步骤：

    1. 下载 ``raw_key``；``.zip`` 先经安全解压并定位 ``.shp`` / ``.gpkg`` / ``.geojson``；
    2. ``ogr2ogr -f PostgreSQL -t_srs EPSG:4326 -nlt GEOMETRY -nln gis_data.layer_{id}
       -lco GEOMETRY_NAME=geom -lco SPATIAL_INDEX=GIST -overwrite`` 导入
       （``-nlt GEOMETRY`` 兼容混合单/多几何类型，如 Polygon 与 MultiPolygon）；
    3. 从 PostGIS 读取要素数、字段列表与 4326 范围，原子回写数据集元数据。

    目标表名只由 :func:`spatial_table_name` 根据整数 ``dataset_id`` 生成；
    PostgreSQL 密码通过子进程环境变量 ``PGPASSWORD`` 传递，不出现在 argv。
    """

    job_type = "ingest_vector"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """执行矢量入库并返回待原子写回的 ``gis_datasets`` 字段。"""

        explicit = explicit_data_type(ctx.dataset.data_type)
        if explicit == "raster":
            raise HandlerError("ingest_vector 仅支持 data_type=vector 的数据集")

        prepared = prepare_source(ctx, data_type="vector")
        source = prepared.path
        ctx.check_cancelled()

        ctx.report_progress(40)
        info_result = ctx.run_gdal(["ogrinfo", "-json", "-so", "-al", str(source)])
        info = load_gdal_json(info_result.stdout, tool="ogrinfo")
        summary = summarize_vector(info)
        layer_name = summary.meta.get("layerName")
        if not isinstance(layer_name, str) or not layer_name:
            raise HandlerError("无法确定矢量源的首个图层名称")
        if layer_name.startswith("-"):
            raise HandlerError("矢量图层名以 '-' 开头，拒绝作为命令行参数传递")
        layer_count = summary.meta.get("layerCount")
        if isinstance(layer_count, int) and layer_count > 1:
            _LOGGER.warning(
                "ingest.multiple_layers_first_only",
                layerCount=layer_count,
                selectedLayer=layer_name,
            )

        target_table = spatial_table_name(ctx.dataset.id)
        conninfo = ctx.postgres_ogr_conninfo()
        ctx.report_progress(50)
        ctx.check_cancelled()
        ctx.run_gdal(
            build_ogr2ogr_command(
                conninfo=conninfo,
                dataset_id=ctx.dataset.id,
                source=source,
                layer_name=layer_name,
            ),
            extra_env=ctx.postgres_env(),
        )
        ctx.report_progress(85)
        ctx.check_cancelled()

        try:
            table_meta = ctx.repository.get_vector_table_metadata(target_table)
        except Exception as exc:
            raise HandlerError(f"读取 PostGIS 空间表元数据失败: {exc}") from exc

        fields: list[dict[str, Any]] = [
            dict(field) for field in table_meta.fields if field.get("name") not in _SYSTEM_COLUMNS
        ]
        meta: dict[str, Any] = {
            "kind": "vector",
            "driver": summary.meta.get("driver"),
            "layerName": layer_name,
            "featureCount": table_meta.feature_count,
            "geometryType": summary.meta.get("geometryType"),
            "fields": fields,
        }
        ctx.report_progress(95)
        _LOGGER.info(
            "ingest.vector_imported",
            tableName=target_table,
            featureCount=table_meta.feature_count,
            fieldCount=len(fields),
            bbox=list(table_meta.bbox) if table_meta.bbox else None,
        )
        return DatasetUpdate(
            status="ready",
            table_name=target_table,
            srid=4326,
            bbox=table_meta.bbox,
            meta_json=meta,
        )


__all__ = ["IngestVectorHandler", "build_ogr2ogr_command"]
