"""``extrude_3dtiles`` 算子：矢量面按属性高度挤出为白模 3D Tiles。

流程：参数白名单校验 → 只读导出 ``gis_data.layer_{sourceDatasetId}`` 的
Polygon/MultiPolygon 与业务属性 → 纯 Python 构建 ENU 局部坐标白模（底/顶/侧面）
→ 写入 ``gis-models`` 的 ``models/{targetDatasetId}/tileset.json`` 与 ``.b3dm``
切片 → 回写**派生目标数据集**（``targetDatasetId``）的 artifact_key、bbox、
center_* 与 meta_json。

任务本身由控制面创建：``gis_jobs.dataset_id`` 已是预创建的派生 ``model_3d``
数据集（即 ``targetDatasetId``），而源矢量数据集 ID 在 ``params_json`` 中。
"""

from __future__ import annotations

import json
import math
import re
import shutil
from collections.abc import Iterator, Mapping, Sequence
from decimal import Decimal
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler, TaskCanceledError
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.handlers.extrude_mesh import (
    DEFAULT_MAX_FEATURES_PER_TILE,
    DEFAULT_MAX_TRIANGLES_PER_TILE,
    ExtrudeFeature,
    ExtrusionError,
    build_extrusion_package_streaming,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate, spatial_table_name, validate_spatial_table_name
from gis_processor.storage.s3_client import (
    UploadCanceledError,
    build_model_prefix,
    build_model_tileset_key,
)

_LOGGER = get_logger(__name__)

_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_SYSTEM_PROPERTIES = frozenset({"geom", "ogc_fid"})
_LARGE_DATASET_THRESHOLD = 500
_MAX_FEATURES_PER_TILE_CAP = 2000
_LARGE_MAX_TRIANGLES_PER_TILE = 100_000


def _resolve_tile_limits(feature_count_hint: int) -> tuple[int, int]:
    """根据源表要素数量动态调整分块上限，避免超大规模建筑面产生数万个小切片。"""

    if feature_count_hint <= _LARGE_DATASET_THRESHOLD:
        return (DEFAULT_MAX_FEATURES_PER_TILE, DEFAULT_MAX_TRIANGLES_PER_TILE)
    max_features = max(
        DEFAULT_MAX_FEATURES_PER_TILE,
        min(_MAX_FEATURES_PER_TILE_CAP, math.ceil(feature_count_hint / 256)),
    )
    return (max_features, _LARGE_MAX_TRIANGLES_PER_TILE)


def _positive_int(params: Mapping[str, Any], name: str) -> int:
    value = params.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HandlerError(f"{name} 必须是正整数")
    return int(value)


def _field_name(params: Mapping[str, Any], name: str, *, required: bool) -> str | None:
    value = params.get(name)
    if value is None:
        if required:
            raise HandlerError(f"缺少必填参数 {name}")
        return None
    if not isinstance(value, str):
        raise HandlerError(f"{name} 必须是字符串字段名")
    if not value:
        if required:
            raise HandlerError(f"缺少必填参数 {name}")
        return None
    if not _FIELD_RE.fullmatch(value):
        raise HandlerError(
            f"{name} 字段名非法（仅允许字母/下划线开头、字母数字下划线且长度 1-64）: {value!r}"
        )
    return value


def _numeric_param(
    params: Mapping[str, Any],
    name: str,
    default: float,
    *,
    positive: bool,
    nonnegative: bool,
) -> float:
    value = params.get(name)
    if value is None:
        return float(default)
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise HandlerError(f"{name} 必须是有限数值")
    result = float(value)
    if not math.isfinite(result):
        raise HandlerError(f"{name} 必须是有限数值")
    if positive and result <= 0:
        raise HandlerError(f"{name} 必须 > 0")
    if nonnegative and result < 0:
        raise HandlerError(f"{name} 必须 >= 0")
    return result


def _parse_color(value: Any) -> tuple[str, tuple[float, float, float]]:
    """校验 ``#RGB`` / ``#RRGGBB``，返回规范大写 #RRGGBB 与 0-1 RGB。"""

    if value is None:
        raw = "#E2E8F0"
    elif isinstance(value, str):
        raw = value
    else:
        raise HandlerError("color 必须是 #RGB 或 #RRGGBB 颜色字符串")
    if not _COLOR_RE.fullmatch(raw):
        raise HandlerError(f"color 颜色格式非法（仅支持 #RGB / #RRGGBB）: {raw!r}")
    digits = raw[1:].upper()
    if len(digits) == 3:
        digits = "".join(character * 2 for character in digits)
    red = int(digits[0:2], 16) / 255.0
    green = int(digits[2:4], 16) / 255.0
    blue = int(digits[4:6], 16) / 255.0
    return f"#{digits}", (red, green, blue)


def _coerce_numeric(value: Any) -> float | None:
    """将字段值转为有限的非负数值由调用方判断；非数值/空/NaN 返回 None。"""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return str(value)


def _valid_bbox(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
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


def _geometry_bbox(raw_features: Sequence[Any]) -> tuple[float, float, float, float] | None:
    """从有效 Polygon/MultiPolygon 坐标计算经纬度包围盒（回退用）。"""

    min_lng = math.inf
    min_lat = math.inf
    max_lng = -math.inf
    max_lat = -math.inf
    found = False

    def visit(value: Any) -> None:
        nonlocal min_lng, min_lat, max_lng, max_lat, found
        if not isinstance(value, (list, tuple)) or not value:
            return
        if isinstance(value[0], (int, float)) and not isinstance(value[0], bool):
            if len(value) < 2:
                return
            lng, lat = value[0], value[1]
            if (
                isinstance(lat, (int, float))
                and not isinstance(lat, bool)
                and math.isfinite(float(lng))
                and math.isfinite(float(lat))
                and -90.0 <= float(lat) <= 90.0
            ):
                min_lng = min(min_lng, float(lng))
                max_lng = max(max_lng, float(lng))
                min_lat = min(min_lat, float(lat))
                max_lat = max(max_lat, float(lat))
                found = True
            return
        for item in value:
            visit(item)

    for row in raw_features:
        if not isinstance(row, Mapping):
            continue
        geometry = row.get("geometry")
        if isinstance(geometry, str):
            try:
                geometry = json.loads(geometry)
            except ValueError:
                continue
        if not isinstance(geometry, Mapping):
            continue
        if geometry.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        visit(geometry.get("coordinates"))
    if not found:
        return None
    return (min_lng, min_lat, max_lng, max_lat)


class Extrude3DTilesHandler(JobHandler):
    """矢量面按高度字段挤出为白模 3D Tiles，并回写派生 model_3d 数据集。"""

    job_type = "extrude_3dtiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        params = ctx.job.params_json
        if not isinstance(params, Mapping):
            raise HandlerError("extrude_3dtiles 的 params_json 必须是 JSON 对象")
        target_kind = resolve_asset_kind(ctx.dataset)
        if target_kind != "model_3d":
            current = ctx.dataset.category or ctx.dataset.data_type
            raise HandlerError(
                f"extrude_3dtiles 的目标数据集必须为 model_3d 类别，当前为 {current!r}"
            )

        source_id = _positive_int(params, "sourceDatasetId")
        target_id = _positive_int(params, "targetDatasetId")
        if target_id != ctx.dataset.id or target_id != ctx.job.dataset_id:
            raise HandlerError(
                "targetDatasetId 必须与任务关联的派生数据集一致："
                f"params={target_id}, dataset={ctx.dataset.id}, job={ctx.job.dataset_id}"
            )
        height_field = _field_name(params, "heightField", required=True)
        assert height_field is not None
        base_field = _field_name(params, "baseHeightField", required=False)
        height_scale = _numeric_param(params, "heightScale", 1.0, positive=True, nonnegative=False)
        default_height = _numeric_param(
            params, "defaultHeight", 10.0, positive=False, nonnegative=True
        )
        color_hex, color_rgb = _parse_color(params.get("color"))

        source_table = spatial_table_name(source_id)
        validate_spatial_table_name(source_table)
        ctx.check_cancelled()
        ctx.report_progress(5)

        try:
            metadata = ctx.repository.get_vector_table_metadata(source_table)
        except Exception as exc:
            raise HandlerError(f"源矢量表 {source_table} 不存在或无法读取: {exc}") from exc
        ordered_fields = [
            str(field.get("name"))
            for field in metadata.fields
            if isinstance(field, Mapping) and field.get("name") is not None
        ]
        batch_keys = [name for name in ordered_fields if name.casefold() not in _SYSTEM_PROPERTIES]
        field_names = set(ordered_fields)
        if height_field not in field_names:
            raise HandlerError(f"heightField {height_field!r} 不存在于源矢量表 {source_table}")
        warnings: list[str] = []
        base_available = False
        if base_field is not None:
            if base_field in field_names:
                base_available = True
            else:
                warnings.append(f"baseHeightField {base_field!r} 不存在于源矢量表，已按 0.0 处理")

        source_dataset: Any = None
        getter = getattr(ctx.repository, "get_dataset", None)
        if callable(getter):
            try:
                source_dataset = getter(source_id)
            except Exception:
                source_dataset = None
        if source_dataset is not None:
            source_kind = resolve_asset_kind(source_dataset)
            if source_kind != "vector":
                raise HandlerError(
                    f"sourceDatasetId={source_id} 必须是 vector 数据集，当前为 {source_kind!r}"
                )

        ctx.check_cancelled()
        ctx.report_progress(12)
        source_bbox = _valid_bbox(source_dataset.bbox) if source_dataset is not None else None
        metadata_bbox = _valid_bbox(metadata.bbox)
        bbox_hint = source_bbox or metadata_bbox
        raw_iterable: Any
        if bbox_hint is None:
            try:
                raw_features = ctx.repository.export_vector_features(source_table)
            except Exception as exc:
                raise HandlerError(f"读取源矢量表 {source_table} 要素失败: {exc}") from exc
            if not raw_features:
                raise HandlerError(f"源矢量表 {source_table} 为空，没有可挤出的面要素")
            bbox_hint = _geometry_bbox(raw_features)
            if bbox_hint is None:
                raise HandlerError("无法确定源矢量数据集的包围盒中心（数据集与要素均无有效范围）")
            raw_iterable = raw_features
        else:
            iterator_fn = getattr(ctx.repository, "iter_vector_features", None)
            try:
                if callable(iterator_fn):
                    raw_iterable = iterator_fn(source_table)
                else:
                    raw_iterable = ctx.repository.export_vector_features(source_table)
            except Exception as exc:
                raise HandlerError(f"读取源矢量表 {source_table} 要素失败: {exc}") from exc

        origin_lng = (bbox_hint[0] + bbox_hint[2]) / 2.0
        origin_lat = (bbox_hint[1] + bbox_hint[3]) / 2.0

        raw_count = 0
        valid_polygon_count = 0
        skipped_non_polygon = 0
        fallback_height_count = 0
        fallback_base_count = 0

        def _iter_extrude_features() -> Iterator[ExtrudeFeature]:
            nonlocal raw_count, valid_polygon_count, skipped_non_polygon
            nonlocal fallback_height_count, fallback_base_count
            for row in raw_iterable:
                raw_count += 1
                if raw_count % 64 == 0:
                    ctx.check_cancelled()
                if not isinstance(row, Mapping):
                    skipped_non_polygon += 1
                    continue
                raw_properties = row.get("properties")
                raw_map: dict[str, Any] = (
                    {str(key): value for key, value in raw_properties.items()}
                    if isinstance(raw_properties, Mapping)
                    else {}
                )
                properties = {
                    key: _json_safe(value)
                    for key, value in raw_map.items()
                    if key.casefold() not in _SYSTEM_PROPERTIES
                }
                geometry = row.get("geometry")
                if isinstance(geometry, str):
                    try:
                        geometry = json.loads(geometry)
                    except ValueError:
                        geometry = None
                if not isinstance(geometry, Mapping) or geometry.get("type") not in (
                    "Polygon",
                    "MultiPolygon",
                ):
                    skipped_non_polygon += 1
                    continue
                coordinates = geometry.get("coordinates")
                if geometry.get("type") == "Polygon":
                    polygons: Any = [coordinates]
                else:
                    polygons = coordinates
                if not isinstance(polygons, (list, tuple)) or not polygons:
                    skipped_non_polygon += 1
                    continue

                raw_height = _coerce_numeric(raw_map.get(height_field))
                if raw_height is None or raw_height < 0:
                    raw_height = default_height
                    fallback_height_count += 1
                extrude_height = raw_height * height_scale
                if not math.isfinite(extrude_height):
                    extrude_height = default_height * height_scale
                    fallback_height_count += 1
                base_height = 0.0
                if base_available and base_field is not None:
                    base_value = _coerce_numeric(raw_map.get(base_field))
                    if base_value is None:
                        fallback_base_count += 1
                    else:
                        base_height = base_value
                top_height = base_height + extrude_height
                if not math.isfinite(top_height):
                    base_height = 0.0
                    top_height = default_height * height_scale
                    fallback_base_count += 1
                if not math.isfinite(top_height):
                    raise HandlerError("挤出高度溢出，无法生成白模")
                valid_polygon_count += 1
                yield ExtrudeFeature(
                    properties=properties,
                    polygons=polygons,
                    base_height=base_height,
                    top_height=top_height,
                )

        upload_root = ctx.output_dir / "models"
        try:
            if upload_root.exists():
                shutil.rmtree(upload_root)
            upload_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HandlerError(f"准备白模 3D Tiles 输出目录失败: {exc}") from exc

        feature_count_hint = max(0, int(getattr(metadata, "feature_count", 0) or 0))
        max_features_per_tile, max_triangles_per_tile = _resolve_tile_limits(feature_count_hint)
        last_reported_progress = 15

        def extrusion_progress(done: int, total: int) -> None:
            nonlocal last_reported_progress
            if total <= 0:
                return
            progress = min(77, 15 + int(done * 62 / total))
            if progress > last_reported_progress:
                last_reported_progress = progress
                ctx.report_progress(progress)

        ctx.report_progress(15)
        try:
            result = build_extrusion_package_streaming(
                _iter_extrude_features(),
                output_dir=upload_root,
                origin_lng=origin_lng,
                origin_lat=origin_lat,
                color=color_rgb,
                max_features_per_tile=max_features_per_tile,
                max_triangles_per_tile=max_triangles_per_tile,
                batch_keys=batch_keys,
                total_features_hint=feature_count_hint or None,
                progress_callback=extrusion_progress,
                cancel_check=ctx.check_cancelled,
            )
        except TaskCanceledError:
            raise
        except ExtrusionError as exc:
            if raw_count == 0:
                raise HandlerError(f"源矢量表 {source_table} 为空，没有可挤出的面要素") from exc
            if valid_polygon_count == 0:
                raise HandlerError("源矢量表中没有可挤出的 Polygon/MultiPolygon 要素") from exc
            raise HandlerError(f"白模几何生成失败: {exc}") from exc
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"读取源矢量表 {source_table} 要素失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(78)

        # 回写范围：优先沿用源数据集 bbox（控制面已复制到派生目标数据集）；
        # 缺失时使用源矢量表实际范围/生成网格范围。center 与 origin 对齐。
        bbox = source_bbox or metadata_bbox or result.bbox
        center_lng = (bbox[0] + bbox[2]) / 2.0
        center_lat = (bbox[1] + bbox[3]) / 2.0
        center_alt = (result.min_elevation + result.max_elevation) / 2.0
        prefix = build_model_prefix(target_id)
        tileset_key = build_model_tileset_key(target_id)

        def upload_progress(done: int, total: int) -> None:
            if total <= 0:
                return
            ctx.report_progress(min(96, 78 + int(done * 18 / total)))

        bucket = ctx.settings.s3_models_bucket
        try:
            upload = ctx.storage.upload_directory(
                bucket,
                prefix,
                upload_root,
                progress_callback=upload_progress,
                cancel_check=ctx.cancel_event.is_set,
            )
        except UploadCanceledError as exc:
            ctx.check_cancelled()
            raise HandlerError(f"白模 3D Tiles 上传被取消: {exc}") from exc
        except Exception as exc:
            if isinstance(exc, HandlerError):
                raise
            raise HandlerError(f"上传白模 3D Tiles 到 gis-models 失败: {exc}") from exc
        ctx.check_cancelled()
        if (
            upload.bucket != bucket
            or upload.prefix != prefix
            or upload.file_count != result.file_count
            or tileset_key not in upload.uploaded_keys
        ):
            raise HandlerError(
                "gis-models 上传结果校验失败："
                f"bucket={upload.bucket!r}, prefix={upload.prefix!r}, "
                f"files={upload.file_count}, tileset={tileset_key in upload.uploaded_keys}"
            )
        ctx.report_progress(97)

        all_warnings = list(dict.fromkeys([*warnings, *result.warnings]))
        meta: dict[str, Any] = {
            "kind": "model_3d",
            "generator": "extrude_3dtiles",
            "modelFormat": "3dtiles",
            "extrusion": True,
            "sourceDatasetId": source_id,
            "targetDatasetId": target_id,
            "heightField": height_field,
            "baseHeightField": base_field,
            "heightScale": height_scale,
            "defaultHeight": default_height,
            "color": color_hex,
            "featureCount": result.feature_count,
            "triangleCount": result.triangle_count,
            "vertexCount": result.vertex_count,
            "tileCount": result.tile_count,
            "fileFormats": ["b3dm"],
            "fileCount": upload.file_count,
            "totalBytes": upload.total_bytes,
            "heightMin": result.min_height,
            "heightMax": result.max_height,
            "minHeight": result.min_height,
            "maxHeight": result.max_height,
            "heightRange": [result.min_height, result.max_height],
            "baseHeightMin": result.min_base_height,
            "baseHeightMax": result.max_base_height,
            "elevationMin": result.min_elevation,
            "elevationMax": result.max_elevation,
            "origin": {
                "lng": origin_lng,
                "lat": origin_lat,
                "alt": 0.0,
            },
            "geometricError": result.geometric_error,
            "assetVersion": "1.0",
            "tilesetKey": tileset_key,
            "fallbackHeightCount": fallback_height_count,
            "fallbackBaseCount": fallback_base_count,
            "skippedNonPolygonCount": skipped_non_polygon,
            "skippedInvalidFeatureCount": result.skipped_feature_count,
            "skippedPolygonCount": result.skipped_polygon_count,
            "chunkFeatureCounts": list(result.chunk_feature_counts),
        }
        if all_warnings:
            meta["warnings"] = all_warnings
        _LOGGER.info(
            "extrude.completed",
            source_dataset_id=source_id,
            target_dataset_id=target_id,
            feature_count=result.feature_count,
            triangle_count=result.triangle_count,
            tile_count=result.tile_count,
            total_bytes=result.total_bytes,
        )
        return DatasetUpdate(
            status="ready",
            artifact_key=tileset_key,
            bbox=bbox,
            center_lng=center_lng,
            center_lat=center_lat,
            center_alt=center_alt,
            meta_json=meta,
        )


__all__ = ["Extrude3DTilesHandler"]
