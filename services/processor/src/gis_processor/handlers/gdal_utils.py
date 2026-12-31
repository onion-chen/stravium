"""GDAL/OGR JSON 输出的解析与元数据归一化工具。

这里的函数均为纯函数，便于脱离真实 GDAL 做边界测试；真实管线测试则验证
它们与 ``gdalinfo -json`` / ``ogrinfo -json -so -al`` 输出的一致性。
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from gis_processor.handlers.base import HandlerError

BBox = tuple[float, float, float, float]

_EPSG_WKT_RE = re.compile(r'ID\s*\[\s*"EPSG"\s*,\s*"?(\d+)"?\s*\]', re.IGNORECASE)


def load_gdal_json(stdout: str, *, tool: str) -> dict[str, Any]:
    """解析 GDAL 命令行工具输出的 JSON 文本（容忍 UTF-8 BOM 与首尾空白）。"""

    text = (stdout or "").lstrip("\ufeff").strip()
    if not text:
        raise HandlerError(f"{tool} 未输出 JSON 内容")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HandlerError(f"无法解析 {tool} 的 JSON 输出: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise HandlerError(f"{tool} 的 JSON 输出顶层不是对象")
    return data


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def _epsg_from_projjson(node: Any) -> int | None:
    """从 PROJJSON 中提取 EPSG 代码（优先顶层 id，其次复合 CRS 的 components）。"""

    if not isinstance(node, Mapping):
        return None
    ident = node.get("id")
    if isinstance(ident, Mapping) and str(ident.get("authority", "")).upper() == "EPSG":
        code = _as_int(ident.get("code"))
        if code is not None and code > 0:
            return code
    components = node.get("components")
    if isinstance(components, Sequence) and not isinstance(components, (str, bytes)):
        for component in components:
            found = _epsg_from_projjson(component)
            if found is not None:
                return found
    return None


def extract_epsg(crs: Mapping[str, Any] | None) -> int | None:
    """从 ``coordinateSystem`` 对象（wkt + projjson）中提取 EPSG 代码。"""

    if not isinstance(crs, Mapping):
        return None
    code = _epsg_from_projjson(crs.get("projjson"))
    if code is not None:
        return code
    wkt = crs.get("wkt")
    if isinstance(wkt, str):
        matches = _EPSG_WKT_RE.findall(wkt)
        if matches:
            try:
                value = int(matches[-1])
            except ValueError:
                return None
            return value if value > 0 else None
    return None


def _iter_lonlat(node: Any) -> Iterator[tuple[float, float]]:
    """递归遍历 GeoJSON 几何坐标，产出 (x, y) 数值对。"""

    if isinstance(node, Sequence) and not isinstance(node, (str, bytes)):
        if len(node) >= 2:
            x = _as_float(node[0])
            y = _as_float(node[1])
            if x is not None and y is not None:
                yield (x, y)
                return
        for child in node:
            yield from _iter_lonlat(child)


def bbox_from_geojson_geometry(geometry: Mapping[str, Any] | None) -> BBox | None:
    """从 GDAL 的 ``wgs84Extent`` GeoJSON 几何中计算 ``[minx, miny, maxx, maxy]``。"""

    if not isinstance(geometry, Mapping):
        return None
    coords = list(_iter_lonlat(geometry.get("coordinates")))
    if not coords:
        return None
    xs = [pair[0] for pair in coords]
    ys = [pair[1] for pair in coords]
    return _validated_bbox(min(xs), min(ys), max(xs), max(ys))


def bbox_from_corners(corners: Mapping[str, Any] | None) -> BBox | None:
    """从 gdalinfo 的 ``cornerCoordinates`` 中计算范围（仅用于明确为 EPSG:4326 的栅格）。"""

    if not isinstance(corners, Mapping):
        return None
    points: list[tuple[float, float]] = []
    for key in ("upperLeft", "upperRight", "lowerLeft", "lowerRight", "center"):
        pair = corners.get(key)
        if isinstance(pair, Sequence) and not isinstance(pair, (str, bytes)) and len(pair) >= 2:
            x = _as_float(pair[0])
            y = _as_float(pair[1])
            if x is not None and y is not None:
                points.append((x, y))
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return _validated_bbox(min(xs), min(ys), max(xs), max(ys))


def bbox_from_extent(extent: Any) -> BBox | None:
    """解析 ogrinfo 的 ``extent`` 数组（4 个数值）。"""

    if not isinstance(extent, Sequence) or isinstance(extent, (str, bytes)):
        return None
    if len(extent) != 4:
        return None
    values = [_as_float(value) for value in extent]
    if any(value is None for value in values):
        return None
    minx, miny, maxx, maxy = (float(v) for v in values)  # type: ignore[arg-type]
    return _validated_bbox(minx, miny, maxx, maxy)


def _validated_bbox(minx: float, miny: float, maxx: float, maxy: float) -> BBox | None:
    if not all(math.isfinite(v) for v in (minx, miny, maxx, maxy)):
        return None
    if minx > maxx or miny > maxy:
        return None
    return (minx, miny, maxx, maxy)


@dataclass(frozen=True, slots=True)
class RasterSummary:
    """一次栅格探测的归一化结果。"""

    srid: int | None
    bbox: BBox | None
    has_crs: bool
    meta: dict[str, Any]


@dataclass(frozen=True, slots=True)
class VectorSummary:
    """一次矢量探测的归一化结果（``bbox`` 字段待转 WGS84 后补充）。"""

    srid: int | None
    source_extent: BBox | None
    has_crs: bool
    meta: dict[str, Any]


def _normalise_fields(raw_fields: Any) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    if not isinstance(raw_fields, Sequence) or isinstance(raw_fields, (str, bytes)):
        return fields
    for raw in raw_fields:
        if not isinstance(raw, Mapping):
            continue
        name = raw.get("name")
        if not isinstance(name, str) or not name:
            continue
        entry: dict[str, Any] = {
            "name": name,
            "type": str(raw.get("type") or "Unknown"),
            "nullable": bool(raw.get("nullable", True)),
        }
        subtype = raw.get("subType")
        if subtype not in (None, ""):
            entry["subType"] = str(subtype)
        fields.append(entry)
    return fields


def summarize_raster(data: Mapping[str, Any]) -> RasterSummary:
    """从 ``gdalinfo -json`` 输出提取 SRID、WGS84 bbox 与波段元数据。"""

    crs = data.get("coordinateSystem")
    has_crs = isinstance(crs, Mapping) and bool(crs.get("wkt") or crs.get("projjson"))
    stac = data.get("stac") if isinstance(data.get("stac"), Mapping) else {}
    srid: int | None = None
    if isinstance(stac, Mapping):
        proj_epsg = _as_int(stac.get("proj:epsg"))
        if proj_epsg is not None and proj_epsg > 0:
            srid = proj_epsg
    if srid is None:
        srid = extract_epsg(crs if isinstance(crs, Mapping) else None)

    wgs84_extent = data.get("wgs84Extent")
    bbox = bbox_from_geojson_geometry(wgs84_extent if isinstance(wgs84_extent, Mapping) else None)
    if bbox is None and srid == 4326:
        bbox = bbox_from_corners(
            data.get("cornerCoordinates")
            if isinstance(data.get("cornerCoordinates"), Mapping)
            else None
        )

    raw_size = data.get("size")
    width = height = None
    if (
        isinstance(raw_size, Sequence)
        and not isinstance(raw_size, (str, bytes))
        and len(raw_size) >= 2
    ):
        width = _as_int(raw_size[0])
        height = _as_int(raw_size[1])

    bands: list[dict[str, Any]] = []
    raw_bands = data.get("bands")
    if isinstance(raw_bands, Sequence) and not isinstance(raw_bands, (str, bytes)):
        for position, raw in enumerate(raw_bands, start=1):
            if not isinstance(raw, Mapping):
                continue
            block = raw.get("block")
            block_size: list[int] | None = None
            if isinstance(block, Sequence) and not isinstance(block, (str, bytes)):
                parsed_block = [_as_int(v) for v in block[:2]]
                if len(parsed_block) == 2 and all(v is not None for v in parsed_block):
                    block_size = [int(v) for v in parsed_block if v is not None]
            band_entry: dict[str, Any] = {
                "index": _as_int(raw.get("band")) or position,
                "type": str(raw.get("type") or "Unknown"),
                "colorInterpretation": raw.get("colorInterpretation"),
                "blockSize": block_size,
            }
            nodata = raw.get("noDataValue")
            if nodata is not None:
                band_entry["noDataValue"] = nodata
            overviews = raw.get("overviews")
            if isinstance(overviews, Sequence) and not isinstance(overviews, (str, bytes)):
                band_entry["overviews"] = [
                    list(_as_int(size) for size in item.get("size", []))
                    for item in overviews
                    if isinstance(item, Mapping) and isinstance(item.get("size"), Sequence)
                ]
            band_meta = raw.get("metadata")
            if isinstance(band_meta, Mapping) and band_meta:
                band_entry["metadata"] = {
                    str(domain): {str(k): str(v) for k, v in values.items()}
                    for domain, values in band_meta.items()
                    if isinstance(values, Mapping)
                }
            bands.append(band_entry)

    meta: dict[str, Any] = {
        "kind": "raster",
        "driver": data.get("driverShortName"),
        "width": width,
        "height": height,
        "bandCount": len(bands),
        "bands": bands,
    }
    return RasterSummary(srid=srid, bbox=bbox, has_crs=has_crs, meta=meta)


def _first_layer(data: Mapping[str, Any], *, tool: str) -> Mapping[str, Any]:
    layers = data.get("layers")
    if not isinstance(layers, Sequence) or isinstance(layers, (str, bytes)) or not layers:
        raise HandlerError(f"{tool} 未返回任何图层")
    first = layers[0]
    if not isinstance(first, Mapping):
        raise HandlerError(f"{tool} 返回的图层结构非法")
    return first


def summarize_vector(data: Mapping[str, Any]) -> VectorSummary:
    """从 ``ogrinfo -json -so -al`` 输出提取源 SRID、源范围与字段元数据。"""

    layer = _first_layer(data, tool="ogrinfo")
    geometry_fields = layer.get("geometryFields")
    geometry_field: Mapping[str, Any] | None = None
    if (
        isinstance(geometry_fields, Sequence)
        and not isinstance(geometry_fields, (str, bytes))
        and geometry_fields
        and isinstance(geometry_fields[0], Mapping)
    ):
        geometry_field = geometry_fields[0]
    crs: Mapping[str, Any] | None = None
    if geometry_field is not None and isinstance(geometry_field.get("coordinateSystem"), Mapping):
        crs = geometry_field["coordinateSystem"]
    elif isinstance(layer.get("coordinateSystem"), Mapping):
        crs = layer["coordinateSystem"]
    has_crs = bool(crs and (crs.get("wkt") or crs.get("projjson")))
    srid = extract_epsg(crs)
    source_extent = bbox_from_extent(
        geometry_field.get("extent") if geometry_field is not None else None
    )

    feature_count = _as_int(layer.get("featureCount"))
    if feature_count is not None and feature_count < 0:
        feature_count = None
    geometry_type = geometry_field.get("type") if geometry_field is not None else None
    layer_name = layer.get("name")
    meta: dict[str, Any] = {
        "kind": "vector",
        "driver": data.get("driverShortName"),
        "layerName": layer_name if isinstance(layer_name, str) else None,
        "featureCount": feature_count,
        "geometryType": geometry_type if isinstance(geometry_type, str) else None,
        "fields": _normalise_fields(layer.get("fields")),
    }
    layers = data.get("layers")
    if isinstance(layers, Sequence) and not isinstance(layers, (str, bytes)):
        meta["layerCount"] = len(layers)
    return VectorSummary(
        srid=srid,
        source_extent=source_extent,
        has_crs=has_crs,
        meta=meta,
    )


__all__ = [
    "BBox",
    "RasterSummary",
    "VectorSummary",
    "bbox_from_corners",
    "bbox_from_extent",
    "bbox_from_geojson_geometry",
    "extract_epsg",
    "load_gdal_json",
    "summarize_raster",
    "summarize_vector",
]
