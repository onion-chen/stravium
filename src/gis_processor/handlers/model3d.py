"""3D Tiles / glTF 纯解析工具：结构校验、外链与穿越拦截、包围体中心点计算。

本模块不执行任何 GDAL 或外部命令，也不访问网络；供 ``package_3dtiles`` 打包算子与
``probe`` 的 ``model_3d`` 分支共用，便于用纯单元测试覆盖包围体转换等边界。
"""

from __future__ import annotations

import json
import math
import re
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from gis_processor.handlers.base import HandlerError

WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)

_MAX_TILES = 100_000
_MAX_TILE_DEPTH = 64
_MAX_TILESET_BYTES = 32 * 1024 * 1024
_MAX_GLTF_BYTES = 32 * 1024 * 1024
_URI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")

# 计入“模型/瓦片内容文件”的扩展名；tileset.json、外部 .bin 与纹理不计入模型文件数。
MODEL_CONTENT_SUFFIXES = frozenset({".glb", ".gltf", ".b3dm", ".i3dm", ".pnts", ".cmpt"})
SUPPORTED_MODEL_SUFFIXES = frozenset({".glb", ".gltf"})


@dataclass(frozen=True, slots=True)
class BoundingInfo:
    """从 ``root.boundingVolume`` 解析出的 WGS84 范围与定位中心。"""

    bbox: tuple[float, float, float, float] | None = None
    center_lng: float | None = None
    center_lat: float | None = None
    center_alt: float | None = None
    method: str | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TilesetSummary:
    """``tileset.json`` 的结构校验与摘要信息。"""

    asset_version: str | None
    geometric_error: float
    tile_count: int
    content_uris: tuple[str, ...]
    bounding: BoundingInfo


@dataclass(frozen=True, slots=True)
class LocationParams:
    """``params_json`` 中可选的定位参数（lng/lat/alt 或 bbox）。"""

    lng: float | None = None
    lat: float | None = None
    alt: float | None = None
    bbox: tuple[float, float, float, float] | None = None


@dataclass(frozen=True, slots=True)
class ModelPackageInspection:
    """一个已解包 3D Tiles 目录的检查结果。"""

    root_dir: Path
    tileset_path: Path
    summary: TilesetSummary
    files: tuple[Path, ...]
    file_formats: tuple[str, ...]
    model_file_count: int
    total_bytes: int


def _is_number(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


def _number_list(value: Any, expected: int, field: str) -> list[float]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ValueError(f"{field} 必须是 {expected} 个数值的数组")
    if len(value) != expected or not all(_is_number(item) for item in value):
        raise ValueError(f"{field} 必须是 {expected} 个有限数值")
    return [float(item) for item in value]


def validate_relative_content_uri(uri: Any) -> str:
    """校验 3D Tiles ``content.uri`` 只能是包内相对路径。

    拒绝：非字符串、空串、超长、控制字符、反斜杠、绝对路径、URL Scheme（含
    ``http(s)://``、``data:``、``javascript:``）、``//host``、``..``/``.`` 路径段
    （含 ``%2e%2e``、``%2f`` 等百分号编码变体）、查询串与片段。
    """

    if not isinstance(uri, str) or not uri.strip():
        raise HandlerError("3D Tiles content.uri 必须是非空字符串")
    if len(uri) > 2048:
        raise HandlerError("3D Tiles content.uri 过长（>2048）")
    if uri != uri.strip() or _CONTROL_CHARS_RE.search(uri):
        raise HandlerError(f"3D Tiles content.uri 含空白或控制字符: {uri!r}")
    if "\\" in uri:
        raise HandlerError(f"3D Tiles content.uri 不允许反斜杠: {uri!r}")
    if uri.startswith("/") or uri.startswith("//"):
        raise HandlerError(f"3D Tiles content.uri 不允许绝对路径: {uri!r}")
    if _URI_SCHEME_RE.match(uri):
        raise HandlerError(f"3D Tiles content.uri 不允许外部 URL 或协议: {uri!r}")
    if "?" in uri or "#" in uri:
        raise HandlerError(f"3D Tiles content.uri 不允许查询串或片段: {uri!r}")
    decoded = unquote(uri)
    # 解码后仍需满足相同限制，防止 %2e%2e%2f 等绕过。
    if decoded != uri and (
        "\\" in decoded or decoded.startswith("/") or _URI_SCHEME_RE.match(decoded)
    ):
        raise HandlerError(f"3D Tiles content.uri 编码后非法: {uri!r}")
    for variant in (uri, decoded):
        if ".." in variant:
            raise HandlerError(f"3D Tiles content.uri 含路径穿越: {uri!r}")
        parts = variant.split("/")
        if any(part in ("", ".") for part in parts):
            raise HandlerError(f"3D Tiles content.uri 含空路径段或 '.' 段: {uri!r}")
    return uri


def _matrix4(value: Any) -> list[float] | None:
    """解析 3D Tiles 列主序 4x4 变换；缺失返回 None，非法抛 ValueError。"""

    if value is None:
        return None
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 16:
        raise ValueError("transform 必须是 16 个数值的列主序 4x4 矩阵")
    if not all(_is_number(item) for item in value):
        raise ValueError("transform 包含非有限数值")
    return [float(item) for item in value]


def _apply_point(
    matrix: list[float] | None, x: float, y: float, z: float
) -> tuple[float, float, float]:
    if matrix is None:
        return x, y, z
    return (
        matrix[0] * x + matrix[4] * y + matrix[8] * z + matrix[12],
        matrix[1] * x + matrix[5] * y + matrix[9] * z + matrix[13],
        matrix[2] * x + matrix[6] * y + matrix[10] * z + matrix[14],
    )


def _apply_vector(
    matrix: list[float] | None, x: float, y: float, z: float
) -> tuple[float, float, float]:
    if matrix is None:
        return x, y, z
    return (
        matrix[0] * x + matrix[4] * y + matrix[8] * z,
        matrix[1] * x + matrix[5] * y + matrix[9] * z,
        matrix[2] * x + matrix[6] * y + matrix[10] * z,
    )


def _matrix_scale(matrix: list[float] | None) -> float:
    """变换矩阵线性部分的最大列范数（用于近似缩放包围球半径）。"""

    if matrix is None:
        return 1.0
    scales = []
    for offset in (0, 4, 8):
        column = matrix[offset : offset + 3]
        scales.append(math.sqrt(sum(component * component for component in column)))
    return max(scales) if scales else 1.0


def ecef_to_geodetic(x: float, y: float, z: float) -> tuple[float, float, float] | None:
    """ECEF（EPSG:4978，米）转 WGS84 ``(lat_deg, lon_deg, alt_m)``；退化点返回 None。"""

    p = math.hypot(x, y)
    if p < 1e-6 and abs(z) < 1e-6:
        return None
    lon = math.atan2(y, x)
    if p < 1e-6:
        lat = math.copysign(math.pi / 2.0, z)
        alt = abs(z) - WGS84_A * (1.0 - WGS84_F)
        return math.degrees(lat), math.degrees(lon), alt
    lat = math.atan2(z, p * (1.0 - WGS84_E2))
    for _ in range(8):
        sin_lat = math.sin(lat)
        n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
        lat_next = math.atan2(z + WGS84_E2 * n * sin_lat, p)
        if abs(lat_next - lat) < 1e-13:
            lat = lat_next
            break
        lat = lat_next
    sin_lat = math.sin(lat)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    alt = p / math.cos(lat) - n if abs(math.cos(lat)) > 1e-12 else abs(z) - n * (1.0 - WGS84_E2)
    return math.degrees(lat), math.degrees(lon), alt


def enu_to_ecef_transform(lng: float, lat: float, alt: float) -> list[float]:
    """生成列主序 ENU→ECEF 4x4 定位矩阵（用于单模型封装 ``root.transform``）。"""

    lat_rad = math.radians(lat)
    lon_rad = math.radians(lng)
    sin_lat, cos_lat = math.sin(lat_rad), math.cos(lat_rad)
    sin_lon, cos_lon = math.sin(lon_rad), math.cos(lon_rad)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    x = (n + alt) * cos_lat * cos_lon
    y = (n + alt) * cos_lat * sin_lon
    z = (n * (1.0 - WGS84_E2) + alt) * sin_lat
    east = (-sin_lon, cos_lon, 0.0)
    north = (-sin_lat * cos_lon, -sin_lat * sin_lon, cos_lat)
    up = (cos_lat * cos_lon, cos_lat * sin_lon, sin_lat)
    return [
        east[0],
        east[1],
        east[2],
        0.0,
        north[0],
        north[1],
        north[2],
        0.0,
        up[0],
        up[1],
        up[2],
        0.0,
        x,
        y,
        z,
        1.0,
    ]


def _bounding_from_region(region: Any) -> BoundingInfo:
    try:
        west, south, east, north, min_h, max_h = _number_list(region, 6, "region")
    except ValueError as exc:
        return BoundingInfo(warnings=(f"region 无法解析: {exc}",))
    lat_limit = math.pi / 2.0
    if not (-lat_limit <= south <= lat_limit and -lat_limit <= north <= lat_limit):
        return BoundingInfo(warnings=("region 纬度超出 [-π/2, π/2]",))
    if south > north or east < west or min_h > max_h:
        return BoundingInfo(
            warnings=("region 范围无效（south>north、east<west 或 minHeight>maxHeight）",)
        )
    west_deg, south_deg = math.degrees(west), math.degrees(south)
    east_deg, north_deg = math.degrees(east), math.degrees(north)
    if not (-180.0 <= west_deg <= 180.0 and -180.0 <= east_deg <= 180.0):
        return BoundingInfo(warnings=("region 经度超出 [-180, 180] 度",))
    return BoundingInfo(
        bbox=(west_deg, south_deg, east_deg, north_deg),
        center_lng=(west_deg + east_deg) / 2.0,
        center_lat=(south_deg + north_deg) / 2.0,
        center_alt=(min_h + max_h) / 2.0,
        method="region",
    )


def _bounding_from_sphere(sphere: Any, matrix: list[float] | None) -> BoundingInfo:
    try:
        cx, cy, cz, radius = _number_list(sphere, 4, "sphere")
    except ValueError as exc:
        return BoundingInfo(warnings=(f"sphere 无法解析: {exc}",))
    if radius < 0:
        return BoundingInfo(warnings=("sphere 半径不能为负",))
    world_radius = radius * _matrix_scale(matrix)
    tx, ty, tz = _apply_point(matrix, cx, cy, cz)
    geodetic = ecef_to_geodetic(tx, ty, tz)
    if geodetic is None:
        return BoundingInfo(
            warnings=("sphere 中心位于地心或变换后不在 WGS84 附近，无法换算经纬度",)
        )
    lat, lon, alt = geodetic
    lat_delta = math.degrees(world_radius / WGS84_A)
    cos_lat = math.cos(math.radians(lat))
    if world_radius >= WGS84_A * math.pi:
        lon_delta = 180.0
        lat_delta = 90.0
    elif abs(cos_lat) < 1e-6:
        lon_delta = 180.0
    else:
        lon_delta = math.degrees(world_radius / (WGS84_A * abs(cos_lat)))
    bbox = (
        max(-180.0, lon - lon_delta),
        max(-90.0, lat - lat_delta),
        min(180.0, lon + lon_delta),
        min(90.0, lat + lat_delta),
    )
    return BoundingInfo(
        bbox=bbox,
        center_lng=lon,
        center_lat=lat,
        center_alt=alt,
        method="sphere",
        warnings=("sphere 包围球按等效球近似换算为 WGS84 bbox",),
    )


def _bounding_from_box(box: Any, matrix: list[float] | None) -> BoundingInfo:
    try:
        values = _number_list(box, 12, "box")
    except ValueError as exc:
        return BoundingInfo(warnings=(f"box 无法解析: {exc}",))
    cx, cy, cz = values[0:3]
    half_axes = (values[3:6], values[6:9], values[9:12])
    center = _apply_point(matrix, cx, cy, cz)
    center_geo = ecef_to_geodetic(*center)
    if center_geo is None:
        return BoundingInfo(warnings=("box 中心位于地心或变换后不在 WGS84 附近，无法换算经纬度",))
    transformed_axes = [_apply_vector(matrix, *axis) for axis in half_axes]
    lons: list[float] = []
    lats: list[float] = []
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                point = list(center)
                for sign, axis in zip((sx, sy, sz), transformed_axes, strict=True):
                    point[0] += sign * axis[0]
                    point[1] += sign * axis[1]
                    point[2] += sign * axis[2]
                geo = ecef_to_geodetic(point[0], point[1], point[2])
                if geo is None:
                    return BoundingInfo(warnings=("box 角点无法换算为 WGS84 经纬度",))
                lats.append(geo[0])
                lons.append(geo[1])
    bbox = (min(lons), min(lats), max(lons), max(lats))
    return BoundingInfo(
        bbox=bbox,
        center_lng=center_geo[1],
        center_lat=center_geo[0],
        center_alt=center_geo[2],
        method="box",
        warnings=("box 包围盒按 8 个角点近似换算为 WGS84 bbox",),
    )


def parse_bounding_volume(root: Mapping[str, Any]) -> BoundingInfo:
    """解析 ``root.boundingVolume``（region/sphere/box + 可选 transform）。

    无法解析时返回带 ``warnings`` 的空结果，由调用方决定回退到参数定位或留空。
    """

    raw_matrix = root.get("transform")
    try:
        matrix = _matrix4(raw_matrix)
    except ValueError as exc:
        return BoundingInfo(warnings=(f"root.transform 无法解析: {exc}",))
    bounding = root.get("boundingVolume")
    if not isinstance(bounding, Mapping):
        return BoundingInfo(warnings=("root.boundingVolume 缺失或不是对象",))
    if "region" in bounding:
        # region 本身位于 EPSG:4979/WGS84，不应用 root.transform。
        return _bounding_from_region(bounding.get("region"))
    if "sphere" in bounding:
        result = _bounding_from_sphere(bounding.get("sphere"), matrix)
    elif "box" in bounding:
        result = _bounding_from_box(bounding.get("box"), matrix)
    else:
        return BoundingInfo(warnings=("root.boundingVolume 不含 region/sphere/box",))
    if result.bbox is None or result.center_lng is None:
        return result
    return result


def validate_tileset_document(payload: Any) -> TilesetSummary:
    """校验 ``tileset.json`` JSON 对象并返回摘要。

    校验根对象、root、children 结构、tile 数量/深度上限，以及所有
    ``content.uri``/``content.url`` 的相对路径安全性；外部 URL 或路径穿越直接抛
    :class:`HandlerError`。
    """

    if not isinstance(payload, Mapping):
        raise HandlerError("tileset.json 顶层必须是 JSON 对象")
    root = payload.get("root")
    if not isinstance(root, Mapping):
        raise HandlerError("tileset.json 缺少 root 对象")
    asset = payload.get("asset")
    asset_version: str | None = None
    if isinstance(asset, Mapping):
        raw_version = asset.get("version")
        if isinstance(raw_version, str) and raw_version.strip():
            asset_version = raw_version.strip()
    elif asset is not None:
        raise HandlerError("tileset.json 的 asset 必须是对象")

    tile_count = 0
    content_uris: list[str] = []
    stack: list[tuple[Mapping[str, Any], int]] = [(root, 1)]
    while stack:
        tile, depth = stack.pop()
        if depth > _MAX_TILE_DEPTH:
            raise HandlerError(f"tileset.json 层级过深（>{_MAX_TILE_DEPTH}）")
        tile_count += 1
        if tile_count > _MAX_TILES:
            raise HandlerError(f"tileset.json 瓦片节点数超过上限 {_MAX_TILES}")
        if "content" in tile:
            content = tile.get("content")
            if not isinstance(content, Mapping):
                raise HandlerError("tile.content 必须是对象")
            raw_uri = content.get("uri", content.get("url"))
            if raw_uri is not None:
                content_uris.append(validate_relative_content_uri(raw_uri))
        children = tile.get("children")
        if children is not None:
            if not isinstance(children, list):
                raise HandlerError("tile.children 必须是数组")
            for child in children:
                if not isinstance(child, Mapping):
                    raise HandlerError("tile.children 的元素必须是对象")
                stack.append((child, depth + 1))

    geometric_error = 0.0
    raw_error = payload.get("geometricError", root.get("geometricError"))
    if _is_number(raw_error):
        geometric_error = float(raw_error)
        if geometric_error < 0:
            raise HandlerError("geometricError 不能为负数")
    elif raw_error is not None:
        raise HandlerError("geometricError 必须是有限非负数")
    return TilesetSummary(
        asset_version=asset_version,
        geometric_error=geometric_error,
        tile_count=tile_count,
        content_uris=tuple(content_uris),
        bounding=parse_bounding_volume(root),
    )


def locate_root_tileset(extract_root: Path) -> Path:
    """在解包目录中定位唯一顶层 ``tileset.json``。

    允许 ZIP 将内容包在一个顶层目录内；若最浅层存在多个 ``tileset.json`` 则视为
    歧义并拒绝；更深层的外部 tileset 引用不会作为根入口。
    """

    root = extract_root.resolve()
    candidates: list[tuple[int, Path]] = []
    for path in root.rglob("tileset.json"):
        if not path.is_file() or path.is_symlink():
            continue
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise HandlerError("tileset.json 路径越出解包目录")
        candidates.append((len(path.relative_to(root).parts), path))
    if not candidates:
        raise HandlerError("压缩包内未找到 tileset.json")
    min_depth = min(depth for depth, _ in candidates)
    top = sorted(path for depth, path in candidates if depth == min_depth)
    if len(top) > 1:
        raise HandlerError(
            "压缩包内存在多个顶层 tileset.json，无法确定根入口: "
            + ", ".join(str(p.relative_to(root)) for p in top[:5])
        )
    return top[0]


def read_tileset_file(path: Path) -> tuple[TilesetSummary, dict[str, Any]]:
    """读取并校验 ``tileset.json``，返回摘要与原始 JSON 对象。"""

    if not path.is_file() or path.is_symlink():
        raise HandlerError("tileset.json 不存在或不是普通文件")
    size = path.stat().st_size
    if size > _MAX_TILESET_BYTES:
        raise HandlerError(f"tileset.json 过大（>{_MAX_TILESET_BYTES} 字节）")
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HandlerError(f"tileset.json 不是合法 UTF-8 JSON: {exc}") from exc
    summary = validate_tileset_document(payload)
    if not isinstance(payload, dict):  # pragma: no cover - validate 已保证
        raise HandlerError("tileset.json 顶层必须是 JSON 对象")
    return summary, payload


def collect_package_files(root_dir: Path) -> tuple[tuple[Path, ...], tuple[str, ...], int, int]:
    """收集包根目录内全部普通文件；返回 (文件, 格式列表, 模型/瓦片内容文件数, 总字节)。"""

    root = root_dir.resolve()
    files: list[Path] = []
    formats: set[str] = set()
    model_count = 0
    total_bytes = 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise HandlerError(f"3D Tiles 包内不允许符号链接: {path.name}")
        if not path.is_file():
            continue
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise HandlerError(f"3D Tiles 包内文件越出包根目录: {path.name}")
        suffix = path.suffix.lower()
        files.append(path)
        if suffix:
            formats.add(suffix.lstrip("."))
        if suffix in MODEL_CONTENT_SUFFIXES:
            model_count += 1
        total_bytes += path.stat().st_size
    return tuple(files), tuple(sorted(formats)), model_count, total_bytes


def inspect_tileset_package(root_dir: Path) -> ModelPackageInspection:
    """检查已解包 3D Tiles 包：根 tileset、结构、文件清单与体积。"""

    tileset_path = locate_root_tileset(root_dir)
    summary, _ = read_tileset_file(tileset_path)
    package_root = tileset_path.parent
    files, formats, model_count, total_bytes = collect_package_files(package_root)
    return ModelPackageInspection(
        root_dir=package_root,
        tileset_path=tileset_path,
        summary=summary,
        files=files,
        file_formats=formats,
        model_file_count=model_count,
        total_bytes=total_bytes,
    )


def validate_single_model_file(path: Path) -> tuple[str, str | None]:
    """校验单模型文件：``.glb`` 魔数/版本或 ``.gltf`` JSON 结构；返回 (格式, 版本)。"""

    if not path.is_file() or path.is_symlink():
        raise HandlerError("模型文件不存在或不是普通文件")
    suffix = path.suffix.lower()
    if suffix == ".glb":
        try:
            with path.open("rb") as handle:
                header = handle.read(12)
        except OSError as exc:
            raise HandlerError(f"读取 GLB 文件失败: {exc}") from exc
        if len(header) < 8 or header[:4] != b"glTF":
            raise HandlerError("GLB 文件魔数非法（应为 glTF）")
        version = struct.unpack("<I", header[4:8])[0]
        if version != 2:
            raise HandlerError(f"仅支持 glTF 2.0 的 GLB（检测到版本 {version}）")
        return "glb", "2.0"
    if suffix == ".gltf":
        size = path.stat().st_size
        if size > _MAX_GLTF_BYTES:
            raise HandlerError(f".gltf 文件过大（>{_MAX_GLTF_BYTES} 字节）")
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HandlerError(f".gltf 不是合法 JSON: {exc}") from exc
        if not isinstance(payload, Mapping):
            raise HandlerError(".gltf 顶层必须是 JSON 对象")
        asset = payload.get("asset")
        version_text = asset.get("version") if isinstance(asset, Mapping) else None
        if not isinstance(version_text, str) or not version_text.startswith("2"):
            raise HandlerError("仅支持 glTF 2.x 的 .gltf（缺少 asset.version=2.x）")
        for section in ("buffers", "images"):
            entries = payload.get(section)
            if entries is None:
                continue
            if not isinstance(entries, list):
                raise HandlerError(f".gltf 的 {section} 必须是数组")
            for entry in entries:
                if not isinstance(entry, Mapping):
                    raise HandlerError(f".gltf 的 {section} 元素必须是对象")
                uri = entry.get("uri")
                if uri is None:
                    continue
                if not isinstance(uri, str) or not uri:
                    raise HandlerError(f".gltf 的 {section} URI 必须是非空字符串")
                if uri.startswith("data:"):
                    continue
                if (
                    _URI_SCHEME_RE.match(uri)
                    or uri.startswith("/")
                    or "\\" in uri
                    or ".." in uri
                    or _CONTROL_CHARS_RE.search(uri)
                ):
                    raise HandlerError(
                        "单 .gltf 的资源 URI 不允许外部协议、绝对路径、反斜杠或路径穿越；"
                        "请使用内嵌 data: URI 或改用 .glb/ZIP 打包"
                    )
        return "gltf", version_text
    raise HandlerError(f"不支持的单模型文件类型: {suffix or '<无扩展名>'}（仅支持 .glb/.gltf）")


def _pick_number(mapping: Mapping[str, Any], names: tuple[str, ...]) -> float | None:
    for name in names:
        if name in mapping and mapping[name] is not None:
            value = mapping[name]
            if not _is_number(value):
                raise HandlerError(f"定位参数 {name} 必须是有限数值")
            return float(value)
    return None


def parse_location_params(params: Any) -> LocationParams:
    """解析 ``params_json`` 中的定位参数，兼容 camelCase/snake_case 与 ``bbox``。"""

    if params is None:
        return LocationParams()
    if not isinstance(params, Mapping):
        raise HandlerError("params_json 必须是 JSON 对象")
    lng = _pick_number(params, ("lng", "lon", "centerLng", "center_lng"))
    lat = _pick_number(params, ("lat", "centerLat", "center_lat"))
    alt = _pick_number(params, ("alt", "height", "centerAlt", "center_alt"))
    if (lng is None) != (lat is None):
        raise HandlerError("定位参数 lng 与 lat 必须成对提供")
    if lng is not None and not -180.0 <= lng <= 180.0:
        raise HandlerError("定位参数 lng 超出 [-180, 180]")
    if lat is not None and not -90.0 <= lat <= 90.0:
        raise HandlerError("定位参数 lat 超出 [-90, 90]")
    bbox: tuple[float, float, float, float] | None = None
    raw_bbox = params.get("bbox")
    if raw_bbox is not None:
        try:
            minx, miny, maxx, maxy = _number_list(raw_bbox, 4, "bbox")
        except ValueError as exc:
            raise HandlerError(f"定位参数 bbox 非法: {exc}") from exc
        if not (-180.0 <= minx < maxx <= 180.0 and -90.0 <= miny < maxy <= 90.0):
            raise HandlerError("定位参数 bbox 必须满足经度 [-180,180]、纬度 [-90,90] 且 min<max")
        bbox = (minx, miny, maxx, maxy)
    return LocationParams(lng=lng, lat=lat, alt=alt, bbox=bbox)


def fallback_location(
    params: LocationParams,
    *,
    padding_deg: float = 0.01,
) -> BoundingInfo:
    """当 tileset 包围体无法解析时，用参数 bbox 或 lng/lat/alt 构造定位与近似范围。"""

    warnings: list[str] = []
    if params.bbox is not None:
        minx, miny, maxx, maxy = params.bbox
        lng = params.lng if params.lng is not None else (minx + maxx) / 2.0
        lat = params.lat if params.lat is not None else (miny + maxy) / 2.0
        return BoundingInfo(
            bbox=params.bbox,
            center_lng=lng,
            center_lat=lat,
            center_alt=params.alt,
            method="params_bbox",
            warnings=tuple(warnings),
        )
    if params.lng is not None and params.lat is not None:
        lng, lat = params.lng, params.lat
        minx = max(-180.0, min(180.0, lng - padding_deg))
        maxx = max(-180.0, min(180.0, lng + padding_deg))
        miny = max(-90.0, min(90.0, lat - padding_deg))
        maxy = max(-90.0, min(90.0, lat + padding_deg))
        return BoundingInfo(
            bbox=(minx, miny, maxx, maxy),
            center_lng=lng,
            center_lat=lat,
            center_alt=params.alt,
            method="params_lnglat",
            warnings=tuple(warnings),
        )
    return BoundingInfo(
        warnings=("无法从 boundingVolume 或 params_json 解析定位信息，center/bbox 留空",)
    )


def build_single_model_tileset(
    *,
    model_filename: str,
    lng: float,
    lat: float,
    alt: float,
    bounds: tuple[float, float, float, float],
    geometric_error: float = 0.0,
) -> dict[str, Any]:
    """为单 ``.glb``/``.gltf`` 生成 3D Tiles 1.1 封装 ``tileset.json``。

    ``root.transform`` 为 ENU→ECEF 定位矩阵；``boundingVolume.region`` 为
    WGS84 弧度范围（含高程上下界）；``content.uri`` 指向同目录模型文件。
    """

    west, south, east, north = bounds
    half_height = 100.0
    min_height = alt - half_height
    max_height = alt + half_height
    region = [
        math.radians(west),
        math.radians(south),
        math.radians(east),
        math.radians(north),
        min_height,
        max_height,
    ]
    return {
        "asset": {"version": "1.1"},
        "geometricError": float(geometric_error),
        "root": {
            "transform": enu_to_ecef_transform(lng, lat, alt),
            "boundingVolume": {"region": region},
            "geometricError": 0.0,
            "refine": "ADD",
            "content": {"uri": model_filename},
        },
    }


__all__ = [
    "BoundingInfo",
    "LocationParams",
    "ModelPackageInspection",
    "TilesetSummary",
    "build_single_model_tileset",
    "collect_package_files",
    "ecef_to_geodetic",
    "enu_to_ecef_transform",
    "fallback_location",
    "inspect_tileset_package",
    "locate_root_tileset",
    "parse_bounding_volume",
    "parse_location_params",
    "read_tileset_file",
    "validate_relative_content_uri",
    "validate_single_model_file",
    "validate_tileset_document",
]
