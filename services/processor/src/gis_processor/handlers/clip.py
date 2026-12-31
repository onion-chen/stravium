"""``clip`` 算子：按 bbox 或 GeoJSON 多边形裁剪矢量与栅格（影像/地形）数据集。

- 矢量：源优先取 PostGIS 白名单表 ``gis_data.layer_{source_id}``（导出为 4326
  GeoJSON），否则经 :func:`prepare_source` 下载 ``gis-raw`` 原始矢量并规范化为
  4326 GeoJSON；随后用 ``ogr2ogr -clipsrc`` 裁剪并覆盖写入目标
  ``gis_data.layer_{dataset_id}``。
- 栅格：优先使用已声明的 COG（``artifact_key == cog/{id}.tif``），否则读取
  ``gis-raw`` 原始栅格；经 ``gdalwarp``（bbox 用 ``-te``，GeoJSON 用
  ``-cutline`` + ``-crop_to_cutline``）裁剪并重投影到 EPSG:4326，再生成 COG
  上传 ``gis-cog``（``artifact_key = cog/{id}.tif``）。
- 安全约束：表名只由整数 ID 经 :func:`spatial_table_name` 生成；PostgreSQL 口令
  仅通过 ``PGPASSWORD`` 环境变量传入；GeoJSON 掩膜严格校验体积、深度、坐标范围
  与几何类型，拒绝 URL / 虚拟路径 / 外部引用。
"""

from __future__ import annotations

import itertools
import json
import math
import re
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
from gis_processor.handlers.common import prepare_source, resolve_asset_kind
from gis_processor.handlers.gdal_utils import (
    load_gdal_json,
    summarize_raster,
    summarize_vector,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import (
    DatasetUpdate,
    spatial_table_name,
    validate_spatial_table_name,
)
from gis_processor.storage.s3_client import build_cog_key

_LOGGER = get_logger(__name__)

# GeoJSON 掩膜安全上限：1 MiB 原始字节、24 层嵌套、20 万个坐标点、1000 个要素。
MAX_CLIP_GEOJSON_BYTES = 1024 * 1024
MAX_CLIP_GEOJSON_DEPTH = 24
MAX_CLIP_COORDINATES = 200_000
MAX_CLIP_FEATURES = 1_000
_MAX_POLYGON_RINGS = 10_000

# 允许作为裁剪掩膜的几何类型：只接受面，拒绝点/线/几何集合。
_ALLOWED_GEOMETRY_TYPES = frozenset({"Polygon", "MultiPolygon"})

# 外部引用 / GDAL 虚拟路径 / URL Scheme：出现在 GeoJSON 任何字符串值中都拒绝。
_EXTERNAL_REF_RE = re.compile(
    r"^(?:[a-z][a-z0-9+.-]*://|//|/vsi[a-z0-9_]*/|vsi[a-z0-9_]*/|data:)",
    re.IGNORECASE,
)
# 常见的外部引用字段名（会触发解析器加载远程资源）。
_SENSITIVE_KEYS = frozenset({"$ref", "href", "url", "uri", "src", "external"})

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
# GDAL PostgreSQL 驱动默认 FID 列名与几何列名，不属于业务属性字段。
_SYSTEM_COLUMNS = frozenset({"ogc_fid", "geom"})


@dataclass(frozen=True, slots=True)
class ClipSpec:
    """已校验的裁剪范围：bbox 或规范化后的 GeoJSON 掩膜（EPSG:4326）。"""

    mode: str
    bbox: tuple[float, float, float, float] | None = None
    geojson_path: Path | None = None
    geometry_types: tuple[str, ...] = ()
    feature_count: int = 0
    clip_bbox: tuple[float, float, float, float] | None = None

    def to_meta(self) -> dict[str, Any]:
        """转换为写入 ``meta_json.clip`` 的可序列化摘要。"""

        if self.mode == "bbox":
            return {
                "mode": "bbox",
                "bbox": list(self.bbox) if self.bbox is not None else None,
            }
        payload: dict[str, Any] = {
            "mode": "geojson",
            "geometryTypes": list(self.geometry_types),
            "featureCount": self.feature_count,
        }
        if self.clip_bbox is not None:
            payload["bbox"] = list(self.clip_bbox)
        return payload


def _finite_number(value: Any) -> float | None:
    """把 int/float（排除 bool）转为有限 float；非法或非有限返回 None。"""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _positive_int(value: Any) -> int | None:
    """仅接受正整数（拒绝 bool、浮点与字符串）。"""

    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _validate_bbox(value: Any) -> tuple[float, float, float, float]:
    """校验 ``[minLng, minLat, maxLng, maxLat]``：4 个有限数值、范围合法且 min<max。"""

    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)):
        raise HandlerError("clip 参数 bbox 必须是 4 个数值 [minLng, minLat, maxLng, maxLat]")
    if len(value) != 4:
        raise HandlerError("clip 参数 bbox 必须恰好包含 4 个数值 [minLng, minLat, maxLng, maxLat]")
    numbers: list[float] = []
    for index, item in enumerate(value):
        number = _finite_number(item)
        if number is None:
            raise HandlerError(f"clip 参数 bbox[{index}] 必须是有限数值")
        numbers.append(number)
    min_lng, min_lat, max_lng, max_lat = numbers
    if not (-180.0 <= min_lng <= 180.0 and -180.0 <= max_lng <= 180.0):
        raise HandlerError("clip 参数 bbox 经度必须在 [-180, 180] 范围内")
    if not (-90.0 <= min_lat <= 90.0 and -90.0 <= max_lat <= 90.0):
        raise HandlerError("clip 参数 bbox 纬度必须在 [-90, 90] 范围内")
    if min_lng >= max_lng or min_lat >= max_lat:
        raise HandlerError("clip 参数 bbox 必须满足 minLng < maxLng 且 minLat < maxLat")
    return (min_lng, min_lat, max_lng, max_lat)


class _CoordState:
    """累计坐标数量、范围并限制总量，防止超大掩膜拖垮子进程。"""

    __slots__ = ("count", "maxx", "maxy", "minx", "miny")

    def __init__(self) -> None:
        self.count = 0
        self.minx = math.inf
        self.miny = math.inf
        self.maxx = -math.inf
        self.maxy = -math.inf

    def add(self, lng: float, lat: float) -> None:
        self.count += 1
        if self.count > MAX_CLIP_COORDINATES:
            raise HandlerError(f"geojson 坐标点数量超过上限 {MAX_CLIP_COORDINATES}")
        self.minx = min(self.minx, lng)
        self.miny = min(self.miny, lat)
        self.maxx = max(self.maxx, lng)
        self.maxy = max(self.maxy, lat)

    @property
    def bbox(self) -> tuple[float, float, float, float] | None:
        if self.count == 0:
            return None
        return (self.minx, self.miny, self.maxx, self.maxy)


def _scan_external_refs(node: Any, depth: int = 0, *, top_level: bool = True) -> None:
    """递归扫描 GeoJSON：限制嵌套深度并拒绝 URL、虚拟路径与外部引用字段。"""

    if depth > MAX_CLIP_GEOJSON_DEPTH:
        raise HandlerError(f"geojson 嵌套层级超过上限 {MAX_CLIP_GEOJSON_DEPTH}")
    if isinstance(node, str):
        text = node.strip()
        if text and _EXTERNAL_REF_RE.match(text):
            raise HandlerError("geojson 不允许包含 URL、GDAL 虚拟路径或外部引用")
        return
    if isinstance(node, Mapping):
        for key, item in node.items():
            name = key if isinstance(key, str) else str(key)
            # 顶层 ``crs`` 仅作遗留元数据，规范化输出会丢弃，不参与外部引用判断。
            if top_level and name == "crs":
                continue
            if name.lower() in _SENSITIVE_KEYS:
                raise HandlerError(f"geojson 不允许包含外部引用字段: {name}")
            _scan_external_refs(item, depth + 1, top_level=False)
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            _scan_external_refs(item, depth + 1, top_level=False)


def _validate_position(value: Any, state: _CoordState, *, path: str) -> list[float]:
    """校验单个 GeoJSON 坐标位置：2-4 个有限数值，经纬度在 WGS84 合法范围内。"""

    if not isinstance(value, (list, tuple)) or not 2 <= len(value) <= 4:
        raise HandlerError(f"geojson 坐标位置非法（{path} 需为 2-4 个数值的数组）")
    numbers = [_finite_number(item) for item in value]
    if any(number is None for number in numbers):
        raise HandlerError(f"geojson 坐标必须是有限数值（{path}）")
    lng = numbers[0]
    lat = numbers[1]
    assert lng is not None and lat is not None
    if not -180.0 <= lng <= 180.0:
        raise HandlerError(f"geojson 经度越界（{path}: {lng} 不在 [-180, 180]）")
    if not -90.0 <= lat <= 90.0:
        raise HandlerError(f"geojson 纬度越界（{path}: {lat} 不在 [-90, 90]）")
    state.add(lng, lat)
    return [float(number) for number in numbers if number is not None]


def _validate_ring(value: Any, state: _CoordState, *, path: str) -> list[list[float]]:
    """校验线性环：至少 4 个位置且首尾闭合（RFC 7946）。"""

    if not isinstance(value, (list, tuple)) or len(value) < 4:
        raise HandlerError(f"geojson 多边形环至少需要 4 个坐标点（{path}）")
    ring = [
        _validate_position(item, state, path=f"{path}[{index}]") for index, item in enumerate(value)
    ]
    if ring[0][0] != ring[-1][0] or ring[0][1] != ring[-1][1]:
        raise HandlerError(f"geojson 多边形环未闭合（{path} 首尾坐标必须一致）")
    area = 0.0
    for first, second in itertools.pairwise(ring):
        area += first[0] * second[1] - second[0] * first[1]
    if abs(area) * 0.5 <= 0.0:
        raise HandlerError(f"geojson 多边形环面积为 0，属于退化几何（{path}）")
    return ring


def _validate_polygon_coords(
    value: Any, state: _CoordState, *, path: str
) -> list[list[list[float]]]:
    """校验 Polygon 坐标：一个或多个线性环（第一个为外环）。"""

    if not isinstance(value, (list, tuple)) or not value:
        raise HandlerError(f"geojson Polygon 至少需要一个线性环（{path}）")
    if len(value) > _MAX_POLYGON_RINGS:
        raise HandlerError(f"geojson Polygon 线性环数量超过上限 {_MAX_POLYGON_RINGS}")
    return [
        _validate_ring(ring, state, path=f"{path}[{index}]") for index, ring in enumerate(value)
    ]


def _validate_multipolygon_coords(
    value: Any, state: _CoordState, *, path: str
) -> list[list[list[list[float]]]]:
    """校验 MultiPolygon 坐标：一个或多个 Polygon 坐标数组。"""

    if not isinstance(value, (list, tuple)) or not value:
        raise HandlerError(f"geojson MultiPolygon 至少需要一个多边形（{path}）")
    return [
        _validate_polygon_coords(polygon, state, path=f"{path}[{index}]")
        for index, polygon in enumerate(value)
    ]


def _normalise_geometry(geometry: Any, state: _CoordState, *, path: str) -> dict[str, Any]:
    """校验 Polygon / MultiPolygon 几何并返回仅含 type/coordinates 的副本。"""

    if not isinstance(geometry, Mapping):
        raise HandlerError(f"geojson {path} 必须是几何对象")
    geometry_type = geometry.get("type")
    if geometry_type not in _ALLOWED_GEOMETRY_TYPES:
        raise HandlerError(
            f"geojson {path} 仅支持 Polygon 或 MultiPolygon 几何，收到 {geometry_type!r}"
        )
    coordinates = geometry.get("coordinates")
    if geometry_type == "Polygon":
        normalised = _validate_polygon_coords(coordinates, state, path=f"{path}.coordinates")
    else:
        normalised = _validate_multipolygon_coords(coordinates, state, path=f"{path}.coordinates")
    return {"type": geometry_type, "coordinates": normalised}


def _normalise_feature(feature: Any, state: _CoordState, *, index: int) -> dict[str, Any]:
    """校验 Feature 结构并丢弃属性，只保留规范化后的面几何。"""

    path = f"features[{index}]"
    if not isinstance(feature, Mapping) or feature.get("type") != "Feature":
        raise HandlerError(f"geojson {path} 必须是 type=Feature 的对象")
    properties = feature.get("properties")
    if properties is not None and not isinstance(properties, Mapping):
        raise HandlerError(f"geojson {path}.properties 必须是对象或 null")
    geometry = feature.get("geometry")
    if not isinstance(geometry, Mapping):
        raise HandlerError(f"geojson {path} 缺少 Polygon/MultiPolygon 几何")
    return {
        "type": "Feature",
        "properties": {},
        "geometry": _normalise_geometry(geometry, state, path=f"{path}.geometry"),
    }


def _display_json_error(exc: Exception) -> str:
    if isinstance(exc, json.JSONDecodeError):
        return f"{exc.msg}（line {exc.lineno}, column {exc.colno}）"
    return str(exc) or type(exc).__name__


def _parse_geojson_mask(
    value: Any, scratch_dir: Path
) -> tuple[Path, tuple[str, ...], int, tuple[float, float, float, float]]:
    """解析、校验并规范化 ``geojson`` 掩膜，写出 ``scratch/clip.geojson``。

    返回 ``(clip.geojson 路径, 几何类型列表, 要素数, 掩膜范围)``。
    """

    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise HandlerError("clip 参数 geojson 字符串不能为空")
        if len(text.encode("utf-8")) > MAX_CLIP_GEOJSON_BYTES:
            raise HandlerError(
                f"clip 参数 geojson 超过大小上限 {MAX_CLIP_GEOJSON_BYTES} 字节（1 MiB）"
            )
        if _EXTERNAL_REF_RE.match(text):
            raise HandlerError("clip 参数 geojson 不允许使用 URL 或外部引用，请内联 GeoJSON 内容")
        try:
            document = json.loads(text)
        except (json.JSONDecodeError, RecursionError, ValueError) as exc:
            raise HandlerError(
                f"clip 参数 geojson 不是合法 JSON: {_display_json_error(exc)}"
            ) from exc
    elif isinstance(value, Mapping):
        try:
            encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise HandlerError(
                "clip 参数 geojson 必须是可序列化且不含 NaN/Infinity 的 JSON 对象"
            ) from exc
        if len(encoded.encode("utf-8")) > MAX_CLIP_GEOJSON_BYTES:
            raise HandlerError(
                f"clip 参数 geojson 超过大小上限 {MAX_CLIP_GEOJSON_BYTES} 字节（1 MiB）"
            )
        document = json.loads(encoded)
    else:
        raise HandlerError("clip 参数 geojson 必须是 GeoJSON 对象或 JSON 字符串")

    if not isinstance(document, Mapping):
        raise HandlerError(
            "geojson 顶层必须是 GeoJSON 对象（Polygon/MultiPolygon/Feature/FeatureCollection）"
        )
    _scan_external_refs(document)

    state = _CoordState()
    document_type = document.get("type")
    if document_type in _ALLOWED_GEOMETRY_TYPES:
        geometry = _normalise_geometry(document, state, path="geojson")
        features = [{"type": "Feature", "properties": {}, "geometry": geometry}]
    elif document_type == "Feature":
        features = [_normalise_feature(document, state, index=0)]
    elif document_type == "FeatureCollection":
        raw_features = document.get("features")
        if not isinstance(raw_features, list):
            raise HandlerError("geojson FeatureCollection 缺少 features 数组")
        if not raw_features:
            raise HandlerError("geojson FeatureCollection 不能为空，至少需要一个面要素")
        if len(raw_features) > MAX_CLIP_FEATURES:
            raise HandlerError(f"geojson FeatureCollection 要素数量超过上限 {MAX_CLIP_FEATURES}")
        features = [
            _normalise_feature(feature, state, index=index)
            for index, feature in enumerate(raw_features)
        ]
    else:
        raise HandlerError(
            "geojson 仅支持 Polygon/MultiPolygon 或包含它们的 Feature/FeatureCollection，"
            f"收到 {document_type!r}"
        )

    clip_bbox = state.bbox
    if clip_bbox is None:
        raise HandlerError("geojson 掩膜不包含任何有效坐标")

    geometry_types = tuple(sorted({str(item["geometry"]["type"]) for item in features}))
    target_dir = Path(scratch_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    clip_path = target_dir / "clip.geojson"
    payload = {"type": "FeatureCollection", "features": features}
    try:
        clip_path.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
        )
    except OSError as exc:
        raise HandlerError(f"写入裁剪掩膜 clip.geojson 失败: {exc}") from exc
    return clip_path, geometry_types, len(features), clip_bbox


def parse_clip_params(params: Any, scratch_dir: Path) -> ClipSpec:
    """校验 ``clip`` 任务参数并返回 :class:`ClipSpec`。

    ``bbox`` 与 ``geojson`` 必须二选一；GeoJSON 掩膜会被规范化并写入
    ``scratch_dir / "clip.geojson"``（WGS84 / EPSG:4326）。
    """

    if not isinstance(params, Mapping):
        raise HandlerError("任务参数 params_json 必须是 JSON 对象")
    raw_bbox = params.get("bbox")
    raw_geojson = params.get("geojson")
    has_bbox = raw_bbox is not None
    has_geojson = raw_geojson is not None
    if has_bbox and has_geojson:
        raise HandlerError("clip 参数 bbox 与 geojson 不能同时提供，只能二选一")
    if not has_bbox and not has_geojson:
        raise HandlerError("clip 参数必须提供 bbox 或 geojson 之一")
    if has_bbox:
        bbox = _validate_bbox(raw_bbox)
        return ClipSpec(mode="bbox", bbox=bbox)
    clip_path, geometry_types, feature_count, clip_bbox = _parse_geojson_mask(
        raw_geojson, scratch_dir
    )
    return ClipSpec(
        mode="geojson",
        geojson_path=clip_path,
        geometry_types=geometry_types,
        feature_count=feature_count,
        clip_bbox=clip_bbox,
    )


def build_postgis_export_command(*, source_table: str, conninfo: str, output: Path) -> list[str]:
    """构造把白名单 PostGIS 矢量表导出为 EPSG:4326 GeoJSON 的 ``ogr2ogr`` 命令。

    ``-sql`` 中只允许出现 :func:`validate_spatial_table_name` 校验通过的表名。
    """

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


def build_vector_clip_import_command(
    clip: ClipSpec,
    *,
    conninfo: str,
    dataset_id: int,
    source_geojson: Path,
) -> list[str]:
    """构造把规范化 4326 GeoJSON 裁剪后导入 PostGIS 目标表的 ``ogr2ogr`` 命令。"""

    target_table = spatial_table_name(dataset_id)
    # ``-nlt GEOMETRY`` 让 PostGIS 目标列使用通用 geometry 类型：裁剪可能把单个
    # Polygon 拆成 MultiPolygon（或改变面/线的具体子类型），带 typmod 的列会拒绝写入。
    command = [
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
    ]
    if clip.mode == "bbox":
        if clip.bbox is None:
            raise HandlerError("bbox 裁剪缺少范围参数")
        command += ["-clipsrc", *(str(float(value)) for value in clip.bbox)]
    elif clip.mode == "geojson":
        if clip.geojson_path is None:
            raise HandlerError("geojson 裁剪缺少 clip.geojson 掩膜文件")
        command += ["-clipsrc", str(clip.geojson_path)]
    else:
        raise HandlerError(f"不支持的裁剪模式: {clip.mode!r}")
    command += [conninfo, str(source_geojson)]
    return command


def build_raster_warp_command(clip: ClipSpec, *, source: Path, output: Path) -> list[str]:
    """构造 ``gdalwarp`` 裁剪命令：输出 EPSG:4326 GeoTIFF，bbox 用 ``-te``。"""

    command = ["gdalwarp", "-overwrite", "-t_srs", "EPSG:4326"]
    if clip.mode == "bbox":
        if clip.bbox is None:
            raise HandlerError("bbox 裁剪缺少范围参数")
        command += ["-te", *(str(float(value)) for value in clip.bbox)]
    elif clip.mode == "geojson":
        if clip.geojson_path is None:
            raise HandlerError("geojson 裁剪缺少 clip.geojson 掩膜文件")
        command += [
            "-cutline",
            str(clip.geojson_path),
            "-crop_to_cutline",
            "-dstalpha",
        ]
    else:
        raise HandlerError(f"不支持的裁剪模式: {clip.mode!r}")
    command += [
        "-of",
        "GTiff",
        "-co",
        "TILED=YES",
        "-co",
        "COMPRESS=DEFLATE",
        str(source),
        str(output),
    ]
    return command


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


def _read_table_metadata(ctx: JobContext, table_name: str) -> Any:
    try:
        return ctx.repository.get_vector_table_metadata(table_name)
    except Exception as exc:
        raise HandlerError(f"读取 PostGIS 空间表 {table_name} 元数据失败: {exc}") from exc


def _require_output(path: Path, *, what: str) -> None:
    if not path.is_file() or path.stat().st_size == 0:
        raise HandlerError(f"{what}失败：未生成有效的本地文件 {path.name}")


class ClipHandler(JobHandler):
    """裁剪算子（``clip``，重型队列）：支持矢量与栅格（影像/地形）数据集。"""

    job_type = "clip"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """校验参数并按数据集类别路由到矢量或栅格裁剪。"""

        ctx.check_cancelled()
        params = ctx.job.params_json
        clip = parse_clip_params(params, ctx.scratch_dir)
        kind = resolve_asset_kind(ctx.dataset)
        ctx.report_progress(5)
        ctx.check_cancelled()
        if kind == "vector":
            return self._clip_vector(ctx, clip, params)
        if kind in ("imagery", "terrain"):
            return self._clip_raster(ctx, clip, params)
        if kind == "model_3d":
            raise HandlerError("clip 不支持 model_3d 数据集，仅支持矢量与栅格（影像/地形）")
        raise HandlerError(f"clip 不支持的数据集类别: {kind!r}")

    # ------------------------------------------------------------------
    # 矢量裁剪
    # ------------------------------------------------------------------
    def _clip_vector(self, ctx: JobContext, clip: ClipSpec, params: Any) -> DatasetUpdate:
        target_table = spatial_table_name(ctx.dataset.id)
        source_id = self._resolve_source_dataset_id(ctx.dataset.id, params)
        source_table = spatial_table_name(source_id)
        validate_spatial_table_name(source_table)
        ctx.check_cancelled()

        source_geojson = ctx.scratch_dir / "source.geojson"
        source_geojson.unlink(missing_ok=True)
        conninfo = ctx.postgres_ogr_conninfo()
        pg_env = ctx.postgres_env()

        try:
            table_exists = bool(ctx.repository.vector_table_exists(source_table))
        except Exception as exc:
            raise HandlerError(f"检查 PostGIS 源表 {source_table} 失败: {exc}") from exc
        ctx.check_cancelled()

        summary_meta: dict[str, Any] = {}
        if source_id != ctx.dataset.id and not table_exists:
            raise HandlerError(
                f"sourceDatasetId 指定的源表 {source_table} 不存在，无法执行矢量裁剪"
            )

        if table_exists:
            source_origin = "postgis"
            ctx.report_progress(20)
            ctx.check_cancelled()
            export_command = build_postgis_export_command(
                source_table=source_table,
                conninfo=conninfo,
                output=source_geojson,
            )
            ctx.run_gdal(export_command, extra_env=pg_env)
            ctx.check_cancelled()
            _require_output(source_geojson, what="从 PostGIS 导出矢量源")
            ctx.report_progress(45)
        else:
            source_origin = "raw"
            prepared = prepare_source(ctx, data_type="vector")
            raw_source = prepared.path
            ctx.check_cancelled()
            ctx.report_progress(38)
            info_result = ctx.run_gdal(["ogrinfo", "-json", "-so", "-al", str(raw_source)])
            info = load_gdal_json(info_result.stdout, tool="ogrinfo")
            summary = summarize_vector(info)
            layer_name = summary.meta.get("layerName")
            if not isinstance(layer_name, str) or not layer_name.strip():
                raise HandlerError("无法确定矢量源的首个图层名称")
            if layer_name.startswith("-"):
                raise HandlerError("矢量图层名以 '-' 开头，拒绝作为命令行参数传递")
            layer_count = summary.meta.get("layerCount")
            if isinstance(layer_count, int) and layer_count > 1:
                _LOGGER.warning(
                    "clip.multiple_layers_first_only",
                    layerCount=layer_count,
                    selectedLayer=layer_name,
                )
            summary_meta = dict(summary.meta)
            ctx.check_cancelled()
            ctx.report_progress(42)
            normalize_command = [
                "ogr2ogr",
                "-f",
                "GeoJSON",
                "-t_srs",
                "EPSG:4326",
                str(source_geojson),
                str(raw_source),
                layer_name,
            ]
            ctx.run_gdal(normalize_command)
            ctx.check_cancelled()
            _require_output(source_geojson, what="将矢量源规范化为 EPSG:4326 GeoJSON")
            ctx.report_progress(50)

        ctx.check_cancelled()
        import_command = build_vector_clip_import_command(
            clip,
            conninfo=conninfo,
            dataset_id=ctx.dataset.id,
            source_geojson=source_geojson,
        )
        ctx.report_progress(58)
        ctx.check_cancelled()
        ctx.run_gdal(import_command, extra_env=pg_env)
        ctx.check_cancelled()
        ctx.report_progress(86)

        table_meta = _read_table_metadata(ctx, target_table)
        fields = _business_fields(table_meta)
        meta: dict[str, Any] = {
            "kind": "vector",
            "featureCount": int(table_meta.feature_count),
            "fields": fields,
            "clip": clip.to_meta(),
            "clipSource": source_origin,
        }
        geometry_type = summary_meta.get("geometryType")
        if isinstance(geometry_type, str) and geometry_type:
            meta["geometryType"] = geometry_type
        _LOGGER.info(
            "clip.vector_completed",
            targetTable=target_table,
            sourceOrigin=source_origin,
            clipMode=clip.mode,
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

    @staticmethod
    def _resolve_source_dataset_id(current_id: int, params: Any) -> int:
        """解析可选 ``sourceDatasetId`` / ``source_dataset_id``（正整数，缺省当前数据集）。"""

        resolved: int | None = None
        if isinstance(params, Mapping):
            for key in ("sourceDatasetId", "source_dataset_id"):
                value = params.get(key)
                if value is None:
                    continue
                parsed = _positive_int(value)
                if parsed is None:
                    raise HandlerError(f"clip 参数 {key} 必须是正整数数据集 ID")
                if resolved is not None and resolved != parsed:
                    raise HandlerError("sourceDatasetId 与 source_dataset_id 不一致")
                resolved = parsed
        return resolved if resolved is not None else current_id

    # ------------------------------------------------------------------
    # 栅格裁剪（影像 / 地形）
    # ------------------------------------------------------------------
    def _clip_raster(self, ctx: JobContext, clip: ClipSpec, params: Any) -> DatasetUpdate:
        source_path, used_source = self._prepare_raster_source(ctx, params)
        ctx.check_cancelled()
        ctx.report_progress(45)

        clipped_path = ctx.scratch_dir / "clipped.tif"
        clipped_path.unlink(missing_ok=True)
        warp_command = build_raster_warp_command(clip, source=source_path, output=clipped_path)
        ctx.run_gdal(warp_command)
        ctx.check_cancelled()
        ctx.report_progress(65)
        _require_output(clipped_path, what="gdalwarp 裁剪栅格")

        cog_key = build_cog_key(ctx.dataset.id)
        cog_path = ctx.output_dir / "cog" / f"{ctx.dataset.id}.tif"
        cog_path.parent.mkdir(parents=True, exist_ok=True)
        cog_path.unlink(missing_ok=True)
        ctx.report_progress(72)
        ctx.check_cancelled()
        ctx.run_gdal(
            [
                "gdal_translate",
                "-of",
                "COG",
                *_COG_CREATE_OPTIONS,
                str(clipped_path),
                str(cog_path),
            ]
        )
        ctx.check_cancelled()
        ctx.report_progress(80)
        _require_output(cog_path, what="gdal_translate 生成 COG")

        final_info = self._read_gdalinfo(ctx, cog_path)
        final_summary = summarize_raster(final_info)
        self._assert_cog_layout(final_info)
        if final_summary.srid != 4326:
            raise HandlerError(
                f"裁剪后的 COG 坐标系不是 EPSG:4326（实际 SRID={final_summary.srid!r}）"
            )
        if final_summary.bbox is None:
            raise HandlerError("无法从裁剪后的 COG 读取有效的 WGS84 范围")
        ctx.check_cancelled()
        ctx.report_progress(88)

        try:
            uploaded_key = ctx.storage.upload_cog(cog_key, cog_path, dataset_id=ctx.dataset.id)
        except TaskCanceledError:
            raise
        except Exception as exc:
            raise HandlerError(f"上传 COG 到 gis-cog 失败: {exc}") from exc
        if uploaded_key != cog_key:
            raise HandlerError(
                f"上传返回的 Key 与契约不一致: 期望 {cog_key!r}，实际 {uploaded_key!r}"
            )
        ctx.report_progress(96)

        meta = dict(final_summary.meta)
        meta["clip"] = clip.to_meta()
        meta["clippedFrom"] = used_source
        _LOGGER.info(
            "clip.raster_completed",
            cogKey=cog_key,
            clippedFrom=used_source,
            clipMode=clip.mode,
            srid=final_summary.srid,
            bbox=list(final_summary.bbox) if final_summary.bbox else None,
            width=final_summary.meta.get("width"),
            height=final_summary.meta.get("height"),
            bytes=cog_path.stat().st_size,
        )
        return DatasetUpdate(
            status="ready",
            artifact_key=cog_key,
            srid=4326,
            bbox=final_summary.bbox,
            meta_json=meta,
        )

    def _prepare_raster_source(self, ctx: JobContext, params: Any) -> tuple[Path, str]:
        """按 ``source`` / ``source_mode`` 与数据状态选择并下载栅格源。

        默认（auto）：若数据集 ``artifact_key == cog/{id}.tif``，优先从 ``gis-cog``
        下载该 COG，失败时回退 ``gis-raw``；否则只从 ``gis-raw`` 读取原始栅格。
        显式 ``source=raw`` / ``source=cog`` 时只使用指定来源，不做回退。
        """

        candidates, explicit = self._raster_source_candidates(ctx, params)
        cog_key = build_cog_key(ctx.dataset.id)
        errors: list[str] = []
        for index, mode in enumerate(candidates):
            ctx.check_cancelled()
            try:
                source_path = self._fetch_raster_source(ctx, mode, cog_key=cog_key)
            except TaskCanceledError:
                raise
            except Exception as exc:
                message = str(exc) or type(exc).__name__
                errors.append(f"{mode}: {message}")
                if index + 1 < len(candidates):
                    _LOGGER.warning(
                        "clip.raster_source_fallback",
                        failedSource=mode,
                        nextSource=candidates[index + 1],
                        error=message[:300],
                    )
                    continue
                break
            if index > 0:
                _LOGGER.warning(
                    "clip.raster_source_fallback_used",
                    failedSource=candidates[0],
                    usedSource=mode,
                )
            return source_path, mode
        label = f"强制 source={candidates[0]}" if explicit else "自动选择"
        raise HandlerError(f"下载栅格源失败（{label}）: {'; '.join(errors)}")

    @staticmethod
    def _raster_source_candidates(ctx: JobContext, params: Any) -> tuple[list[str], bool]:
        """解析来源参数并返回候选顺序 (候选列表, 是否显式强制)。"""

        requested_values: list[str] = []
        if isinstance(params, Mapping):
            for key in ("source", "source_mode"):
                if key not in params or params[key] is None:
                    continue
                raw_value = params[key]
                if not isinstance(raw_value, str) or raw_value.strip().lower() not in {
                    "raw",
                    "cog",
                }:
                    raise HandlerError(f'clip 参数 {key} 仅支持 "raw" 或 "cog"，收到 {raw_value!r}')
                requested_values.append(raw_value.strip().lower())
        if len(set(requested_values)) > 1:
            raise HandlerError("clip 参数 source 与 source_mode 不一致")
        requested = requested_values[0] if requested_values else "auto"
        if requested == "raw":
            return ["raw"], True
        if requested == "cog":
            return ["cog"], True
        cog_key = build_cog_key(ctx.dataset.id)
        cog_declared = ctx.dataset.artifact_key == cog_key
        if cog_declared:
            return ["cog", "raw"], False
        return ["raw"], False

    @staticmethod
    def _fetch_raster_source(ctx: JobContext, mode: str, *, cog_key: str) -> Path:
        """下载单个候选栅格源到任务临时目录并校验文件非空。"""

        if mode == "cog":
            ctx.report_progress(15)
            destination = ctx.input_dir / "source_cog.tif"
            destination.unlink(missing_ok=True)
            try:
                downloaded = ctx.storage.download_cog(cog_key, destination)
            except TaskCanceledError:
                raise
            except Exception as exc:
                raise HandlerError(f"从 gis-cog 下载 COG 源对象 {cog_key} 失败: {exc}") from exc
            ctx.check_cancelled()
            source = Path(downloaded)
            if not source.is_file() or source.stat().st_size == 0:
                raise HandlerError(f"从 gis-cog 下载的 COG 源对象为空: {cog_key}")
            ctx.report_progress(35)
            return source
        prepared = prepare_source(ctx, data_type="raster")
        ctx.check_cancelled()
        source = prepared.path
        if not source.is_file() or source.stat().st_size == 0:
            raise HandlerError("从 gis-raw 下载的栅格源文件为空")
        return source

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
    "MAX_CLIP_COORDINATES",
    "MAX_CLIP_FEATURES",
    "MAX_CLIP_GEOJSON_BYTES",
    "MAX_CLIP_GEOJSON_DEPTH",
    "ClipHandler",
    "ClipSpec",
    "build_postgis_export_command",
    "build_raster_warp_command",
    "build_vector_clip_import_command",
    "parse_clip_params",
]
