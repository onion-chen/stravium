"""工具箱矢量算子公共工具：输入探测、WGS84 范围换算、命名、确定性 ZIP 与 GeoJSONSeq 合并。

本模块只做纯数据/文件层处理，所有 GDAL/OGR 调用均由算子通过 ``ctx.run_gdal``
以独立子进程触发；模块内不接受或拼接任何 ``/vsi*`` 虚拟路径。
"""

from __future__ import annotations

import json
import math
import re
import shutil
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, TaskCanceledError
from gis_processor.handlers.gdal_utils import (
    BBox,
    bbox_from_extent,
    extract_epsg,
    load_gdal_json,
    summarize_raster,
)
from gis_processor.handlers.toolbox_core import ToolboxJob, find_toolbox_files

WGS84_SRID = 4326

# 矢量切片输入（单个输入项，可为文件、目录或 ZIP；shapefile sidecar 由 .shp 隐式携带）。
VECTOR_TILE_SUFFIXES: tuple[str, ...] = (".shp", ".gpkg", ".geojson", ".json")
# 格式互转/重投影输入。
REPROJECT_VECTOR_SUFFIXES: tuple[str, ...] = (".shp", ".gpkg", ".geojson", ".json", ".kml", ".dxf")
REPROJECT_RASTER_SUFFIXES: tuple[str, ...] = (
    ".tif",
    ".tiff",
    ".img",
    ".jp2",
    ".vrt",
    ".dem",
    ".hgt",
)

_FORMAT_LABELS: dict[str, str] = {
    ".shp": "shapefile",
    ".gpkg": "gpkg",
    ".geojson": "geojson",
    ".json": "geojson",
    ".kml": "kml",
    ".dxf": "dxf",
    ".tif": "geotiff",
    ".tiff": "geotiff",
    ".img": "img",
    ".jp2": "jp2",
    ".vrt": "vrt",
    ".zip": "zip",
}
_DATA_SUFFIXES: frozenset[str] = frozenset(_FORMAT_LABELS)

# 文件名/图层名清洗：只移除路径分隔符、控制字符与 Windows 非法字符，保留中文等可读字符。
_ILLEGAL_NAME_RE = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]+')
_WHITESPACE_RE = re.compile(r"\s+")
_LAYER_INVALID_RE = re.compile(r"[^\w.\-]+", re.UNICODE)
_WINDOWS_RESERVED: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

_GEOMETRY_TYPES: frozenset[str] = frozenset(
    {
        "Point",
        "MultiPoint",
        "LineString",
        "MultiLineString",
        "Polygon",
        "MultiPolygon",
        "GeometryCollection",
    }
)
_FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)

_SOURCE_FILENAME_RE = re.compile(
    r"<SourceFilename\b[^>]*>(.*?)</SourceFilename>", re.IGNORECASE | re.DOTALL
)
_VSI_VALUE_RE = re.compile(r"vsi[a-z0-9_]+", re.IGNORECASE)


def short_error(exc: BaseException, *, limit: int = 300) -> str:
    """把异常压缩为适合写入中文错误信息/告警的单行摘要。"""

    text = " ".join(str(exc).split()) or type(exc).__name__
    return text if len(text) <= limit else f"{text[:limit]}…"


# ----------------------------------------------------------------------
# bbox 工具
# ----------------------------------------------------------------------
def validate_bbox(
    west: float, south: float, east: float, north: float, *, wgs84: bool = False
) -> BBox | None:
    """校验 bbox 数值有限且顺序合法；``wgs84=True`` 时同时要求经纬度范围。"""

    if not all(math.isfinite(value) for value in (west, south, east, north)):
        return None
    if west > east or south > north:
        return None
    if wgs84 and (west < -180.0 or east > 180.0 or south < -90.0 or north > 90.0):
        return None
    return (west, south, east, north)


def parse_bounds(text: Any) -> BBox | None:
    """解析 MBTiles/MVT 元数据里的 ``west,south,east,north`` 字符串。"""

    if not isinstance(text, str):
        return None
    parts = [item.strip() for item in text.split(",")]
    if len(parts) != 4:
        return None
    try:
        west, south, east, north = (float(item) for item in parts)
    except ValueError:
        return None
    return validate_bbox(west, south, east, north, wgs84=True)


def format_bounds(bbox: BBox) -> str:
    """把 WGS84 bbox 格式化为 MBTiles/MVT 元数据约定的字符串。"""

    west, south, east, north = bbox
    return f"{west:.7f},{south:.7f},{east:.7f},{north:.7f}"


def union_bboxes(values: Iterable[BBox | None]) -> BBox | None:
    """求若干 WGS84 bbox 的并集；无有效输入时返回 ``None``。"""

    west = south = east = north = None
    for bbox in values:
        if bbox is None:
            continue
        if west is None:
            west, south, east, north = bbox
            continue
        west = min(west, bbox[0])
        south = min(south, bbox[1])
        east = max(east, bbox[2])
        north = max(north, bbox[3])
    if west is None or south is None or east is None or north is None:
        return None
    return validate_bbox(west, south, east, north, wgs84=True)


def transform_extent_to_wgs84(
    ctx: JobContext, extent: BBox | None, srid: int | None
) -> BBox | None:
    """把某坐标系下的矩形范围换算为 WGS84 bbox。

    通过 ``gdaltransform -s_srs EPSG:{srid} -t_srs EPSG:4326`` 对 3×3 采样点
    （四角、四边中点、中心）做坐标变换后取外包矩形；失败返回 ``None``。
    """

    if extent is None or srid is None:
        return None
    if srid == WGS84_SRID:
        return validate_bbox(*extent, wgs84=True)
    minx, miny, maxx, maxy = extent
    lines: list[str] = []
    for row in range(3):
        for column in range(3):
            x = minx + (maxx - minx) * column / 2.0
            y = miny + (maxy - miny) * row / 2.0
            lines.append(f"{x!r} {y!r}")
    try:
        result = ctx.run_gdal(
            ["gdaltransform", "-s_srs", f"EPSG:{srid}", "-t_srs", "EPSG:4326"],
            input_text="\n".join(lines) + "\n",
        )
    except TaskCanceledError:
        raise
    except HandlerError:
        return None
    longitudes: list[float] = []
    latitudes: list[float] = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        try:
            lon, lat = float(parts[0]), float(parts[1])
        except ValueError:
            continue
        if math.isfinite(lon) and math.isfinite(lat):
            longitudes.append(lon)
            latitudes.append(lat)
    if len(longitudes) < 4:
        return None
    return validate_bbox(
        min(longitudes), min(latitudes), max(longitudes), max(latitudes), wgs84=True
    )


# ----------------------------------------------------------------------
# 命名与输出
# ----------------------------------------------------------------------
def sanitize_name(raw: Any, *, fallback: str = "toolbox", max_length: int = 60) -> str:
    """把输入名清洗为可读且跨平台安全的文件名主干（保留中文等 Unicode 字符）。"""

    text = _ILLEGAL_NAME_RE.sub("_", str(raw or ""))
    text = _WHITESPACE_RE.sub("_", text).strip(" ._")
    if len(text) > max_length:
        text = text[:max_length].rstrip(" ._")
    if not text or text in {".", ".."}:
        return fallback
    if text.split(".")[0].upper() in _WINDOWS_RESERVED:
        text = f"_{text}"
    return text


def sanitize_layer_name(raw: Any, *, fallback: str = "vector", max_length: int = 60) -> str:
    """清洗 MVT 图层名（允许 Unicode 字母数字、下划线、点与连字符）。"""

    text = _LAYER_INVALID_RE.sub("_", str(raw or "")).strip("._-")
    if len(text) > max_length:
        text = text[:max_length].rstrip("._-")
    return text or fallback


def reserve_name(stem: str, used: set[str]) -> str:
    """为输出文件主干去重：冲突时依次追加 ``_2``、``_3``…（大小写不敏感）。"""

    candidate = stem
    index = 2
    while candidate.lower() in used:
        candidate = f"{stem}_{index}"
        index += 1
    used.add(candidate.lower())
    return candidate


def derive_base_name(tb: ToolboxJob) -> str:
    """从输入来源推导可读的输出主干名（zip 取压缩包名，dataset 模式优先数据集名）。"""

    if tb.source_dataset is not None and tb.source_dataset.name:
        return sanitize_name(tb.source_dataset.name, fallback="toolbox")
    raw = ""
    if tb.input_paths:
        raw = tb.input_paths[0]
    elif tb.inputs:
        raw = str(tb.inputs[0])
    candidate = Path(raw)
    name = candidate.name
    if candidate.suffix.lower() in _DATA_SUFFIXES:
        name = candidate.stem
    return sanitize_name(name, fallback="toolbox")


def input_format_label(path: Path) -> str:
    """返回输入文件的格式标签（供 summary.inputFormat 使用）。"""

    return _FORMAT_LABELS.get(path.suffix.lower(), path.suffix.lower().lstrip(".") or "unknown")


def write_json(path: Path, payload: Mapping[str, Any]) -> None:
    """以 UTF-8、缩进 2 写出 JSON（禁止 NaN/Inf），便于人工查看与测试比对。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _normalise_zip_arcname(arcname: str) -> str:
    """校验并规范化 ZIP 条目相对路径（POSIX、禁止绝对路径/``..``/反斜杠）。"""

    text = str(arcname)
    if "\\" in text:
        raise HandlerError(f"ZIP 条目路径不允许包含反斜杠: {arcname!r}")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise HandlerError(f"ZIP 条目不允许为绝对路径: {arcname!r}")
    parts = PurePosixPath(text).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise HandlerError(f"ZIP 条目路径非法: {arcname!r}")
    return "/".join(parts)


def write_deterministic_zip(zip_path: Path, entries: Sequence[tuple[str, Path]]) -> None:
    """写出安全、确定性的 ZIP：条目排序、固定时间戳/权限、DEFLATE。

    ``entries`` 为 ``(arcname, source_path)``；条目路径必须为安全相对 POSIX 路径。
    """

    normalised: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for arcname, source in entries:
        arc = _normalise_zip_arcname(arcname)
        if arc in seen:
            raise HandlerError(f"ZIP 条目重复: {arc}")
        if not source.is_file():
            raise HandlerError(f"待打包文件不存在: {source.name}")
        seen.add(arc)
        normalised.append((arc, source))
    normalised.sort(key=lambda item: item[0])
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
    ) as archive:
        for arc, source in normalised:
            info = zipfile.ZipInfo(arc, date_time=_FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 0
            info.external_attr = 0o644 << 16
            with source.open("rb") as reader, archive.open(info, "w") as writer:
                shutil.copyfileobj(reader, writer, length=1024 * 1024)


# ----------------------------------------------------------------------
# 输入发现与矢量/栅格探测
# ----------------------------------------------------------------------
def discover_files(roots: Sequence[Path], suffixes: Sequence[str]) -> list[Path]:
    """递归定位输入根下的目标文件（忽略隐藏项、``__MACOSX`` 与符号链接）。"""

    return find_toolbox_files(roots, suffixes)


@dataclass(frozen=True, slots=True)
class LayerInfo:
    """一个 OGR 图层的探测结果（范围与坐标均处于图层自身 CRS）。"""

    name: str
    feature_count: int | None
    has_geometry: bool
    extent: BBox | None
    has_crs: bool
    srid: int | None
    geometry_field: str | None = None
    geometry_type: str | None = None


@dataclass(frozen=True, slots=True)
class VectorInfo:
    """一次 ``ogrinfo -json -so -al`` 探测的归一化结果。"""

    driver: str | None
    layers: tuple[LayerInfo, ...]

    @property
    def spatial_layers(self) -> tuple[LayerInfo, ...]:
        return tuple(layer for layer in self.layers if layer.has_geometry)

    @property
    def has_crs(self) -> bool:
        """所有带几何图层是否均带坐标系信息（无几何图层不参与判断）。"""

        spatial = self.spatial_layers
        return all(layer.has_crs for layer in spatial)

    @property
    def srids(self) -> tuple[int | None, ...]:
        return tuple(layer.srid for layer in self.spatial_layers)


def inspect_vector(ctx: JobContext, path: Path) -> VectorInfo:
    """用 ``ogrinfo`` 探测矢量文件：图层、要素数、几何、CRS 与范围。"""

    try:
        result = ctx.run_gdal(["ogrinfo", "-json", "-so", "-al", str(path)])
    except TaskCanceledError:
        raise
    except HandlerError as exc:
        raise HandlerError(f"无法解析矢量文件 {path.name}: {short_error(exc)}") from exc
    data = load_gdal_json(result.stdout, tool="ogrinfo")
    raw_layers = data.get("layers")
    if (
        not isinstance(raw_layers, Sequence)
        or isinstance(raw_layers, (str, bytes))
        or not raw_layers
    ):
        raise HandlerError(f"矢量文件 {path.name} 不含任何图层")
    layers: list[LayerInfo] = []
    for raw in raw_layers:
        if not isinstance(raw, Mapping):
            continue
        name = raw.get("name")
        layer_name = name if isinstance(name, str) and name else "layer"
        raw_geometry_fields = raw.get("geometryFields")
        geometry_field: Mapping[str, Any] | None = None
        if (
            isinstance(raw_geometry_fields, Sequence)
            and not isinstance(raw_geometry_fields, (str, bytes))
            and raw_geometry_fields
            and isinstance(raw_geometry_fields[0], Mapping)
        ):
            geometry_field = raw_geometry_fields[0]
        crs: Mapping[str, Any] | None = None
        if geometry_field is not None and isinstance(
            geometry_field.get("coordinateSystem"), Mapping
        ):
            crs = geometry_field["coordinateSystem"]
        elif isinstance(raw.get("coordinateSystem"), Mapping):
            crs = raw["coordinateSystem"]
        has_crs = bool(crs and (crs.get("wkt") or crs.get("projjson")))
        srid = extract_epsg(crs) if crs is not None else None
        extent: BBox | None = None
        geometry_field_name: str | None = None
        geometry_type: str | None = None
        if geometry_field is not None:
            extent = bbox_from_extent(geometry_field.get("extent"))
            raw_field_name = geometry_field.get("name")
            if isinstance(raw_field_name, str) and raw_field_name.strip():
                geometry_field_name = raw_field_name.strip()
            raw_geometry_type = geometry_field.get("type")
            if isinstance(raw_geometry_type, str) and raw_geometry_type.strip():
                geometry_type = raw_geometry_type.strip()
        feature_count = raw.get("featureCount")
        if (
            isinstance(feature_count, bool)
            or not isinstance(feature_count, int)
            or feature_count < 0
        ):
            feature_count = None
        layers.append(
            LayerInfo(
                name=layer_name,
                feature_count=feature_count,
                has_geometry=geometry_field is not None,
                extent=extent,
                has_crs=has_crs,
                srid=srid,
                geometry_field=geometry_field_name,
                geometry_type=geometry_type,
            )
        )
    if not layers:
        raise HandlerError(f"矢量文件 {path.name} 不含任何有效图层")
    driver = data.get("driverShortName")
    return VectorInfo(driver=driver if isinstance(driver, str) else None, layers=tuple(layers))


@dataclass(frozen=True, slots=True)
class RasterInfo:
    """一次 ``gdalinfo -json`` 探测的归一化结果。"""

    driver: str | None
    srid: int | None
    has_crs: bool
    bbox: BBox | None
    width: int | None
    height: int | None
    band_count: int
    data_type: str | None
    layout: str | None


def _authoritative_raster_epsg(data: Mapping[str, Any]) -> int | None:
    """只从 STAC ``proj:epsg`` 或 PROJJSON 顶层的 EPSG 标识取 SRID。

    部分驱动（如 HFA/Erdas Imagine）写出的 WKT 没有 CRS 级 EPSG 权威代码，末尾的
    ``ID["EPSG",9001]`` 实为长度单位 metre；不能把 WKT 中任意 ID 当作 SRID。
    """

    stac = data.get("stac")
    if isinstance(stac, Mapping):
        raw = stac.get("proj:epsg")
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            return raw
        if isinstance(raw, str) and raw.strip().isdigit():
            return int(raw.strip())
    crs = data.get("coordinateSystem")
    if isinstance(crs, Mapping):
        projjson = crs.get("projjson")
        if isinstance(projjson, Mapping):
            ident = projjson.get("id")
            if isinstance(ident, Mapping) and str(ident.get("authority", "")).upper() == "EPSG":
                code = ident.get("code")
                if isinstance(code, int) and not isinstance(code, bool) and code > 0:
                    return code
                if isinstance(code, str) and code.strip().isdigit():
                    return int(code.strip())
    return None


def inspect_raster(ctx: JobContext, path: Path) -> RasterInfo:
    """用 ``gdalinfo -json`` 探测栅格：SRID、WGS84 bbox、尺寸、波段与 COG 布局。"""

    try:
        result = ctx.run_gdal(["gdalinfo", "-json", str(path)])
    except TaskCanceledError:
        raise
    except HandlerError as exc:
        raise HandlerError(f"无法解析栅格文件 {path.name}: {short_error(exc)}") from exc
    data = load_gdal_json(result.stdout, tool="gdalinfo")
    summary = summarize_raster(data)
    meta = summary.meta
    band_type: str | None = None
    bands = meta.get("bands")
    if isinstance(bands, Sequence) and bands and isinstance(bands[0], Mapping):
        raw_type = bands[0].get("type")
        band_type = raw_type if isinstance(raw_type, str) else None
    layout: str | None = None
    metadata = data.get("metadata")
    if isinstance(metadata, Mapping):
        structure = metadata.get("IMAGE_STRUCTURE")
        if isinstance(structure, Mapping):
            raw_layout = structure.get("LAYOUT")
            layout = raw_layout if isinstance(raw_layout, str) else None
    raw_size = meta.get("width")
    raw_height = meta.get("height")
    return RasterInfo(
        driver=meta.get("driver") if isinstance(meta.get("driver"), str) else None,
        srid=_authoritative_raster_epsg(data),
        has_crs=summary.has_crs,
        bbox=summary.bbox,
        width=raw_size if isinstance(raw_size, int) else None,
        height=raw_height if isinstance(raw_height, int) else None,
        band_count=int(meta.get("bandCount") or 0),
        data_type=band_type,
        layout=layout,
    )


def assert_vrt_is_local(path: Path) -> None:
    """拒绝在 VRT 中引用虚拟路径或远程地址（防止借 VRT 绕过子进程 SSRF 防护）。"""

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise HandlerError(f"读取 VRT 文件 {path.name} 失败: {short_error(exc)}") from exc
    for raw in _SOURCE_FILENAME_RE.findall(text):
        value = raw.strip()
        if not value:
            continue
        if _VSI_VALUE_RE.search(value) or "://" in value:
            raise HandlerError(
                f"输入 VRT 文件 {path.name} 的 SourceFilename 引用了虚拟路径或远程地址，"
                "已拒绝处理（仅允许本地文件）"
            )


def select_layer_sql(layer_name: str) -> str:
    """生成只选取单个图层的 OGRSQL（图层名按 SQL 标识符规则转义双引号）。"""

    escaped = layer_name.replace('"', '""')
    return f'SELECT * FROM "{escaped}"'


# ----------------------------------------------------------------------
# GeoJSONSeq 合并（MVT 输入准备）
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class MergeResult:
    """合并后的要素统计（bbox 为经度/纬度范围，无有效坐标时为 ``None``）。"""

    feature_count: int
    skipped_null: int
    bbox: BBox | None


def _validate_geometry(geometry: Any) -> None:
    if not isinstance(geometry, Mapping):
        raise ValueError("geometry 不是 JSON 对象")
    geometry_type = geometry.get("type")
    if geometry_type not in _GEOMETRY_TYPES:
        raise ValueError(f"不支持的几何类型 {geometry_type!r}")
    if geometry_type == "GeometryCollection":
        children = geometry.get("geometries")
        if not isinstance(children, list):
            raise ValueError("GeometryCollection 缺少 geometries 数组")
        for child in children:
            _validate_geometry(child)
        return
    if not isinstance(geometry.get("coordinates"), list):
        raise ValueError(f"{geometry_type} 缺少 coordinates 数组")


def _iter_positions(node: Any) -> Iterable[tuple[float, float]]:
    """递归遍历 GeoJSON 坐标数组，产出 (lon, lat) 数值对。"""

    if isinstance(node, (list, tuple)):
        if (
            len(node) >= 2
            and not isinstance(node[0], bool)
            and not isinstance(node[1], bool)
            and isinstance(node[0], (int, float))
            and isinstance(node[1], (int, float))
        ):
            yield float(node[0]), float(node[1])
            return
        for child in node:
            yield from _iter_positions(child)


def _iter_geometry_positions(geometry: Mapping[str, Any]) -> Iterable[tuple[float, float]]:
    if geometry.get("type") == "GeometryCollection":
        for child in geometry.get("geometries") or ():
            if isinstance(child, Mapping):
                yield from _iter_geometry_positions(child)
        return
    yield from _iter_positions(geometry.get("coordinates"))


def merge_geojsonseq_files(parts: Sequence[Path], output: Path) -> MergeResult:
    """把多个 GeoJSONSeq 中间文件合并为一个，同时校验几何并统计要素数/WGS84 bbox。

    过滤 -> 空几何要素（计入 ``skipped_null``），其余要素原样（紧凑格式）写出。
    """

    feature_count = 0
    skipped_null = 0
    west = south = east = north = None
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="\n") as target:
        for part in parts:
            if not part.is_file():
                raise HandlerError(f"中间 GeoJSONSeq 文件缺失: {part.name}")
            with part.open("r", encoding="utf-8-sig") as source:
                for line_no, raw_line in enumerate(source, start=1):
                    text = raw_line.strip()
                    if not text:
                        continue
                    try:
                        feature = json.loads(text)
                    except json.JSONDecodeError as exc:
                        raise HandlerError(
                            f"中间文件 {part.name} 第 {line_no} 行不是合法 JSON: {exc.msg}"
                        ) from exc
                    if not isinstance(feature, Mapping) or feature.get("type") != "Feature":
                        raise HandlerError(
                            f"中间文件 {part.name} 第 {line_no} 行不是 GeoJSON Feature"
                        )
                    geometry = feature.get("geometry")
                    if geometry is None:
                        skipped_null += 1
                        continue
                    try:
                        _validate_geometry(geometry)
                    except ValueError as exc:
                        raise HandlerError(
                            f"要素几何非法（{part.name} 第 {line_no} 行）: {exc}"
                        ) from exc
                    for lon, lat in _iter_geometry_positions(geometry):
                        if not (math.isfinite(lon) and math.isfinite(lat)):
                            continue
                        if west is None:
                            west, south, east, north = lon, lat, lon, lat
                        else:
                            west = min(west, lon)
                            south = min(south, lat)
                            east = max(east, lon)
                            north = max(north, lat)
                    target.write(
                        json.dumps(feature, ensure_ascii=False, separators=(",", ":")) + "\n"
                    )
                    feature_count += 1
    bbox: BBox | None = None
    if west is not None and south is not None and east is not None and north is not None:
        bbox = validate_bbox(west, south, east, north, wgs84=True)
    return MergeResult(feature_count=feature_count, skipped_null=skipped_null, bbox=bbox)


# ----------------------------------------------------------------------
# 瓦片目录校验
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class TileStats:
    """GDAL MVT 目录输出的校验结果（``tiles_per_zoom`` 键为字符串缩放级别）。"""

    tiles_per_zoom: dict[str, int]
    tile_count: int
    tile_files: tuple[str, ...]


def collect_tiles(
    tiles_dir: Path, *, min_zoom: int, max_zoom: int, tile_extension: str = ".pbf"
) -> TileStats:
    """严格校验 GDAL MVT DIRECTORY 输出布局 ``{z}/{x}/{y}.pbf``（XYZ）并统计瓦片数。

    要求目录根仅有 ``metadata.json`` 与缩放级别目录，瓦片坐标满足
    ``0 <= x, y < 2^z`` 且缩放级别位于请求范围内；任何意外文件/空瓦片都会报错。
    """

    if not tiles_dir.is_dir():
        raise HandlerError("瓦片输出目录不存在")
    suffix = tile_extension if tile_extension.startswith(".") else f".{tile_extension}"
    tile_name_re = re.compile(rf"^(\d+){re.escape(suffix)}$")
    counts: dict[int, int] = {}
    files: list[str] = []
    metadata_found = False
    for zoom_entry in sorted(tiles_dir.iterdir(), key=lambda item: item.name):
        if zoom_entry.is_symlink():
            raise HandlerError(f"瓦片目录中不允许符号链接: {zoom_entry.name}")
        if zoom_entry.is_file():
            if zoom_entry.name == "metadata.json":
                metadata_found = True
                continue
            raise HandlerError(f"瓦片目录中出现非预期文件: {zoom_entry.name}")
        if not zoom_entry.is_dir() or not zoom_entry.name.isdigit():
            raise HandlerError(f"瓦片目录中出现非预期项: {zoom_entry.name}")
        zoom = int(zoom_entry.name)
        if not min_zoom <= zoom <= max_zoom:
            raise HandlerError(f"瓦片缩放级别 {zoom} 超出请求范围 {min_zoom}..{max_zoom}")
        limit = 1 << zoom
        for x_entry in sorted(zoom_entry.iterdir(), key=lambda item: item.name):
            if x_entry.is_symlink() or not x_entry.is_dir() or not x_entry.name.isdigit():
                raise HandlerError(f"瓦片目录布局非法: {zoom}/{x_entry.name}")
            x_value = int(x_entry.name)
            if not 0 <= x_value < limit:
                raise HandlerError(f"瓦片 X 坐标越界: {zoom}/{x_value}")
            for tile in sorted(x_entry.iterdir(), key=lambda item: item.name):
                if tile.is_symlink() or not tile.is_file():
                    raise HandlerError(f"瓦片目录布局非法: {zoom}/{x_value}/{tile.name}")
                matched = tile_name_re.fullmatch(tile.name)
                if matched is None:
                    raise HandlerError(f"瓦片文件名非法: {zoom}/{x_value}/{tile.name}")
                y_value = int(matched.group(1))
                if not 0 <= y_value < limit:
                    raise HandlerError(f"瓦片 Y 坐标越界: {zoom}/{x_value}/{y_value}")
                if tile.stat().st_size <= 0:
                    raise HandlerError(f"瓦片文件为空: {zoom}/{x_value}/{y_value}")
                files.append(f"{zoom}/{x_value}/{y_value}{suffix}")
                counts[zoom] = counts.get(zoom, 0) + 1
    if not metadata_found:
        raise HandlerError("瓦片目录缺少 metadata.json")
    total = sum(counts.values())
    if total <= 0:
        raise HandlerError("未生成任何 MVT 瓦片（请检查数据范围与缩放级别）")
    return TileStats(
        tiles_per_zoom={str(zoom): counts[zoom] for zoom in sorted(counts)},
        tile_count=total,
        tile_files=tuple(sorted(files)),
    )


__all__ = [
    "REPROJECT_RASTER_SUFFIXES",
    "REPROJECT_VECTOR_SUFFIXES",
    "VECTOR_TILE_SUFFIXES",
    "WGS84_SRID",
    "LayerInfo",
    "MergeResult",
    "RasterInfo",
    "TileStats",
    "VectorInfo",
    "assert_vrt_is_local",
    "collect_tiles",
    "derive_base_name",
    "discover_files",
    "format_bounds",
    "input_format_label",
    "inspect_raster",
    "inspect_vector",
    "merge_geojsonseq_files",
    "parse_bounds",
    "reserve_name",
    "sanitize_layer_name",
    "sanitize_name",
    "select_layer_sql",
    "short_error",
    "transform_extent_to_wgs84",
    "union_bboxes",
    "validate_bbox",
    "write_deterministic_zip",
    "write_json",
]
