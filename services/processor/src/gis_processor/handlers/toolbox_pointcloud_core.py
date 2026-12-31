"""点云转 3D Tiles 核心实现：读取、坐标变换、pnts 编码与 LOD 瓦片树构建。

流程：
1. 读取 LAS/LAZ（laspy + lazrs）或 PLY（ASCII / 二进制小端 / 二进制大端）；
2. 将源坐标（``sourceSrid``）转换为 EPSG:4326 经纬度，再以点云质心为原点建立
   局部 ENU 坐标系并计算 WGS84 椭球高；
3. 按高程或强度重新着色（``colorMode``），按 XY 中位数递归二分切片，每个节点
   写出一个 ``pnts`` 1.0 瓦片：内部节点保留一部分抽样点用于 LOD，其余点继续
   下传到子节点，每个点只写入一次（``refine=ADD``，全量点在各层叠加后恰好等于
   原始点数）；
4. 生成使用局部 ENU 坐标与根节点 ``transform``（列主序 ENU→ECEF）的
   ``tileset.json``。

本模块只做纯计算与本地落盘，不访问任务基座、对象存储或数据库；所有业务
异常均为 :class:`PointCloudError`（继承 ``HandlerError``），消息为可读中文。
"""

from __future__ import annotations

import json
import math
import re
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np

from gis_processor.handlers.base import HandlerError
from gis_processor.logging_setup import get_logger

_LOGGER = get_logger(__name__)

POINTCLOUD_SUFFIXES: tuple[str, ...] = (".las", ".laz", ".ply")
WGS84_EPSG = 4326
PNTS_MAGIC = b"pnts"
_PNTS_VERSION = 1
_PNTS_HEADER_SIZE = 28
_ALIGNMENT = 8
_MAX_UINT32 = 0xFFFFFFFF
_LAS_CHUNK_SIZE = 1_000_000
_MIN_SOURCE_SRID = 2000
_MAX_SOURCE_SRID = 100000

# 高程色带：深蓝 → 青 → 绿 → 黄 → 红（0..1 归一化位置）。
_ELEVATION_RAMP: tuple[tuple[float, tuple[int, int, int]], ...] = (
    (0.0, (32, 60, 160)),
    (0.25, (0, 190, 255)),
    (0.5, (0, 190, 90)),
    (0.75, (250, 220, 40)),
    (1.0, (215, 40, 30)),
)

_MISSING = object()


class PointCloudError(HandlerError):
    """点云读取、坐标变换或切片失败（消息会作为任务失败原因返回给用户）。"""


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _align8(value: int) -> int:
    """向上取整到 8 字节边界。"""

    return (value + _ALIGNMENT - 1) // _ALIGNMENT * _ALIGNMENT


def _reason(exc: BaseException) -> str:
    """提取简洁的异常原因，避免把超长堆栈写进用户可见消息。"""

    text = str(exc).strip()
    return text[:300] if text else exc.__class__.__name__


def _call_cancel(cancel_check: Callable[[], None] | None) -> None:
    """若调用方提供了取消检查则执行（应由调用方抛出 TaskCanceledError）。"""

    if cancel_check is not None:
        cancel_check()


@dataclass(slots=True)
class PointCloud:
    """合并后的原始点云（源坐标系，未做投影变换）。"""

    xyz: np.ndarray
    colors: np.ndarray | None
    intensity: np.ndarray | None
    source_srid: int | None
    files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class GeoreferencedPoints:
    """完成 WGS84 / 局部 ENU 变换后的点云与根节点变换矩阵。"""

    local_xyz: np.ndarray
    lon: np.ndarray
    lat: np.ndarray
    height: np.ndarray
    anchor_ecef: tuple[float, float, float]
    anchor_lng: float
    anchor_lat: float
    anchor_alt: float
    transform: tuple[float, ...]
    bbox: tuple[float, float, float, float]
    center_lng: float
    center_lat: float
    center_alt: float
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class BuiltTileset:
    """已写入 pnts 瓦片的点云 tileset 构建结果。"""

    tileset: dict[str, Any]
    files: list[str]
    total_bytes: int
    point_count: int
    node_count: int
    leaf_count: int
    content_count: int


# ---------------------------------------------------------------------------
# PLY 读取（ASCII / binary_little_endian / binary_big_endian）
# ---------------------------------------------------------------------------

_PLY_TYPE_TO_NUMPY: dict[str, str] = {
    "char": "i1",
    "int8": "i1",
    "int8_t": "i1",
    "uchar": "u1",
    "uint8": "u1",
    "uint8_t": "u1",
    "short": "i2",
    "int16": "i2",
    "int16_t": "i2",
    "ushort": "u2",
    "uint16": "u2",
    "uint16_t": "u2",
    "int": "i4",
    "int32": "i4",
    "int32_t": "i4",
    "uint": "u4",
    "uint32": "u4",
    "uint32_t": "u4",
    "float": "f4",
    "float32": "f4",
    "float32_t": "f4",
    "double": "f8",
    "float64": "f8",
    "float64_t": "f8",
}
_PLY_FORMATS = ("ascii", "binary_little_endian", "binary_big_endian")
_PLY_LINE_LIMIT = 4096
_PLY_HEADER_LIMIT = 1024 * 1024
_PLY_COLOR_TRIPLETS: tuple[tuple[str, str, str], ...] = (
    ("red", "green", "blue"),
    ("r", "g", "b"),
    ("diffuse_red", "diffuse_green", "diffuse_blue"),
)
_PLY_INTENSITY_NAMES: tuple[str, ...] = ("intensity", "scalar_intensity", "scalarintensity")
_EPSG_RE = re.compile(r"EPSG\s*[:_-]?\s*(\d{4,6})", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _PlyProperty:
    """PLY 属性声明；``is_list`` 时 ``count_dtype``/``item_dtype`` 有效。"""

    name: str
    dtype: str
    is_list: bool = False
    count_dtype: str | None = None
    item_dtype: str | None = None


@dataclass(slots=True)
class _PlyElement:
    """PLY 元素声明（如 vertex、face）。"""

    name: str
    count: int
    properties: list[_PlyProperty] = field(default_factory=list)


def _read_ply_header(handle: BinaryIO, label: str) -> tuple[str, list[_PlyElement], list[str]]:
    """读取并解析 PLY 文本头部，返回 (格式, 元素列表, 注释列表)。"""

    first = handle.readline(_PLY_LINE_LIMIT)
    if first.startswith(b"\xef\xbb\xbf"):
        first = first[3:]
    if first.strip() != b"ply":
        raise PointCloudError(f"{label} 不是合法的 PLY 文件（首行必须为 'ply'）")
    total = len(first)
    lines: list[str] = []
    while True:
        raw = handle.readline(_PLY_LINE_LIMIT)
        if not raw:
            raise PointCloudError(f"{label} 的 PLY 头部缺少 end_header（文件可能被截断）")
        total += len(raw)
        if total > _PLY_HEADER_LIMIT:
            raise PointCloudError(f"{label} 的 PLY 头部超过 1 MiB 上限")
        text = raw.decode("utf-8", errors="replace").strip()
        if text == "end_header":
            break
        if text:
            lines.append(text)

    fmt: str | None = None
    elements: list[_PlyElement] = []
    comments: list[str] = []
    for text in lines:
        parts = text.split()
        keyword = parts[0]
        if keyword == "comment":
            comments.append(" ".join(parts[1:]))
            continue
        if keyword == "obj_info":
            continue
        if keyword == "format":
            if fmt is not None:
                raise PointCloudError(f"{label} 的 PLY 头部重复声明 format")
            if len(parts) != 3 or parts[1] not in _PLY_FORMATS:
                raise PointCloudError(f"{label} 的 PLY format 声明非法: {text[:80]!r}")
            if parts[2] != "1.0":
                raise PointCloudError(f"{label} 的 PLY 版本 {parts[2]!r} 不受支持（仅支持 1.0）")
            fmt = parts[1]
            continue
        if keyword == "element":
            if len(parts) != 3:
                raise PointCloudError(f"{label} 的 PLY element 声明非法: {text[:80]!r}")
            try:
                count = int(parts[2])
            except ValueError as exc:
                raise PointCloudError(
                    f"{label} 的 PLY 元素 {parts[1]!r} 数量非法: {parts[2]!r}"
                ) from exc
            if count < 0:
                raise PointCloudError(f"{label} 的 PLY 元素 {parts[1]!r} 数量不能为负: {count}")
            if any(element.name == parts[1] for element in elements):
                raise PointCloudError(f"{label} 的 PLY 重复声明 element {parts[1]!r}")
            elements.append(_PlyElement(name=parts[1], count=count))
            continue
        if keyword == "property":
            if not elements:
                raise PointCloudError(f"{label} 的 PLY property 出现在 element 之前")
            current = elements[-1]
            if len(parts) >= 2 and parts[1] == "list":
                if len(parts) != 5:
                    raise PointCloudError(f"{label} 的 PLY list 属性声明非法: {text[:80]!r}")
                count_type, item_type, prop_name = parts[2], parts[3], parts[4]
                if count_type not in _PLY_TYPE_TO_NUMPY or item_type not in _PLY_TYPE_TO_NUMPY:
                    raise PointCloudError(f"{label} 的 PLY 属性 {prop_name!r} 使用了不支持的类型")
                if _PLY_TYPE_TO_NUMPY[count_type].startswith("f"):
                    raise PointCloudError(
                        f"{label} 的 PLY list 属性 {prop_name!r} 的计数类型必须是整数"
                    )
                if any(prop.name == prop_name for prop in current.properties):
                    raise PointCloudError(
                        f"{label} 的 PLY element {current.name!r} 重复声明属性 {prop_name!r}"
                    )
                current.properties.append(
                    _PlyProperty(
                        name=prop_name,
                        dtype="",
                        is_list=True,
                        count_dtype=count_type,
                        item_dtype=item_type,
                    )
                )
            else:
                if len(parts) != 3:
                    raise PointCloudError(f"{label} 的 PLY 标量属性声明非法: {text[:80]!r}")
                prop_type, prop_name = parts[1], parts[2]
                if prop_type not in _PLY_TYPE_TO_NUMPY:
                    raise PointCloudError(
                        f"{label} 的 PLY 属性 {prop_name!r} 使用了不支持的类型 {prop_type!r}"
                    )
                if any(prop.name == prop_name for prop in current.properties):
                    raise PointCloudError(
                        f"{label} 的 PLY element {current.name!r} 重复声明属性 {prop_name!r}"
                    )
                current.properties.append(
                    _PlyProperty(name=prop_name, dtype=_PLY_TYPE_TO_NUMPY[prop_type])
                )
            continue
        raise PointCloudError(f"{label} 的 PLY 头部包含无法识别的内容: {text[:80]!r}")

    if fmt is None:
        raise PointCloudError(f"{label} 的 PLY 头部缺少 format 声明")
    if not any(element.name == "vertex" for element in elements):
        raise PointCloudError(f"{label} 的 PLY 缺少 vertex 元素")
    return fmt, elements, comments


def _read_ply_ascii_vertex(
    handle: BinaryIO,
    preceding: Sequence[_PlyElement],
    vertex: _PlyElement,
    label: str,
    cancel_check: Callable[[], None] | None,
) -> np.ndarray:
    """跳过 vertex 之前的元素行并解析 vertex 的数值矩阵（每行一条记录）。"""

    for element in preceding:
        for _ in range(element.count):
            if not handle.readline():
                raise PointCloudError(f"{label} 的 PLY ASCII 数据不足（文件可能被截断）")
    width = len(vertex.properties)
    rows: list[str] = []
    while len(rows) < vertex.count:
        line = handle.readline()
        if not line:
            raise PointCloudError(
                f"{label} 的 PLY ASCII 顶点数据不足：期望 {vertex.count} 行，实际 {len(rows)} 行"
            )
        text = line.decode("utf-8", errors="replace").strip()
        if text:
            rows.append(text)
        if cancel_check is not None and len(rows) % 200_000 == 0:
            cancel_check()
    values = np.fromstring(" ".join(rows), sep=" ", dtype=np.float64)
    expected = vertex.count * width
    if values.size != expected:
        raise PointCloudError(
            f"{label} 的 PLY ASCII 顶点数值个数不符：期望 {expected} 个，实际 {values.size} 个"
        )
    return values.reshape(vertex.count, width)


def _ply_channel_to_uint8(values: np.ndarray, label: str, name: str) -> np.ndarray:
    """把 PLY 颜色通道规整到 0..255（兼容 uchar/ushort/float）。"""

    if values.dtype.kind == "f":
        floats = np.asarray(values, dtype=np.float64)
        if not np.isfinite(floats).all():
            raise PointCloudError(f"{label} 的 PLY 颜色属性 {name!r} 包含 NaN/Inf")
        if floats.size and float(floats.min()) >= 0.0 and float(floats.max()) <= 1.0:
            floats = floats * 255.0
    elif values.dtype.kind in {"u", "i"}:
        info = np.iinfo(values.dtype)
        floats = np.asarray(values, dtype=np.float64)
        if info.max > 255:
            floats = floats * (255.0 / info.max)
    else:
        raise PointCloudError(f"{label} 的 PLY 颜色属性 {name!r} 类型不受支持")
    return np.clip(np.rint(floats), 0.0, 255.0).astype(np.uint8)


def _ply_extract_colors(
    raw_columns: Mapping[str, np.ndarray],
    label: str,
) -> np.ndarray | None:
    """按 red/green/blue（及常见别名）提取 RGB，缺失时返回 None。"""

    names = set(raw_columns)
    for triplet in _PLY_COLOR_TRIPLETS:
        if all(name in names for name in triplet):
            channels = [_ply_channel_to_uint8(raw_columns[name], label, name) for name in triplet]
            return np.stack(channels, axis=1)
    return None


def _ply_extract_intensity(
    columns: Mapping[str, np.ndarray],
    label: str,
) -> np.ndarray | None:
    """提取强度列并转换为 float64；不存在时返回 None。"""

    for name in _PLY_INTENSITY_NAMES:
        values = columns.get(name)
        if values is None:
            continue
        if not np.isfinite(values).all():
            raise PointCloudError(f"{label} 的 PLY 强度属性 {name!r} 包含 NaN/Inf")
        return values
    return None


def _ply_comment_srid(comments: Sequence[str]) -> tuple[int | None, str | None]:
    """从注释中尽力推断 EPSG（如 ``comment crs: EPSG:4547``），不保证存在。"""

    for comment in comments:
        match = _EPSG_RE.search(comment)
        if not match:
            continue
        code = int(match.group(1))
        if _MIN_SOURCE_SRID <= code <= _MAX_SOURCE_SRID:
            return code, f"已从 PLY 头部注释推断坐标系 EPSG:{code}"
    return None, None


def _read_ply(path: Path, cancel_check: Callable[[], None] | None = None) -> PointCloud:
    """读取 PLY 点云（仅需要 vertex 元素；face 等其他元素忽略）。"""

    label = path.name
    _call_cancel(cancel_check)
    try:
        with path.open("rb") as handle:
            fmt, elements, comments = _read_ply_header(handle, label)
            vertex_index = next(
                index for index, element in enumerate(elements) if element.name == "vertex"
            )
            vertex = elements[vertex_index]
            if vertex.count <= 0:
                raise PointCloudError(f"{label} 的 PLY vertex 数量为 0，点云为空")
            for element in elements[:vertex_index]:
                if any(prop.is_list for prop in element.properties):
                    raise PointCloudError(
                        f"{label} 的 PLY 在 vertex 之前包含不定长 list 属性，暂不支持该布局"
                    )
            for prop in vertex.properties:
                if prop.is_list:
                    raise PointCloudError(
                        f"{label} 的 PLY vertex 含有 list 属性 {prop.name!r}，"
                        "点云顶点只支持标量属性"
                    )
            lower_names = [prop.name.lower() for prop in vertex.properties]
            for axis in ("x", "y", "z"):
                if axis not in lower_names:
                    raise PointCloudError(f"{label} 的 PLY vertex 缺少 {axis!r} 属性")
            if fmt == "ascii":
                matrix = _read_ply_ascii_vertex(
                    handle, elements[:vertex_index], vertex, label, cancel_check
                )
                raw_columns: dict[str, np.ndarray] = {
                    name: matrix[:, index] for index, name in enumerate(lower_names)
                }
            else:
                endian = "<" if fmt == "binary_little_endian" else ">"
                skipped = 0
                for element in elements[:vertex_index]:
                    skipped += element.count * sum(
                        np.dtype(endian + (prop.dtype or "u1")).itemsize
                        for prop in element.properties
                    )
                dtype = np.dtype(
                    [
                        (f"c{index}", endian + prop.dtype)
                        for index, prop in enumerate(vertex.properties)
                    ]
                )
                expected = vertex.count * dtype.itemsize
                try:
                    if skipped:
                        handle.seek(skipped, 1)
                    raw = handle.read(expected)
                except (OverflowError, MemoryError, ValueError, OSError) as exc:
                    raise PointCloudError(
                        f"{label} 的 PLY 顶点数量或数据量异常（文件可能损坏）: {_reason(exc)}"
                    ) from exc
                if len(raw) != expected:
                    raise PointCloudError(
                        f"{label} 的 PLY 顶点数据不足（文件可能被截断）："
                        f"需要 {expected} 字节，实际 {len(raw)} 字节"
                    )
                records = np.frombuffer(raw, dtype=dtype, count=vertex.count)
                raw_columns = {name: records[f"c{index}"] for index, name in enumerate(lower_names)}
    except PointCloudError:
        raise
    except OSError as exc:
        raise PointCloudError(f"读取 PLY 文件 {label} 失败: {_reason(exc)}") from exc

    _call_cancel(cancel_check)
    xyz = np.column_stack(
        [
            np.asarray(raw_columns["x"], dtype=np.float64),
            np.asarray(raw_columns["y"], dtype=np.float64),
            np.asarray(raw_columns["z"], dtype=np.float64),
        ]
    )
    if not np.isfinite(xyz).all():
        raise PointCloudError(f"{label} 的 PLY 顶点包含 NaN/Inf 坐标")
    colors = _ply_extract_colors(raw_columns, label)
    intensity = _ply_extract_intensity(
        {name: np.asarray(raw_columns[name], dtype=np.float64) for name in lower_names}, label
    )
    inferred_srid, srid_warning = _ply_comment_srid(comments)
    warnings = [srid_warning] if srid_warning else []
    return PointCloud(
        xyz=xyz,
        colors=colors,
        intensity=intensity,
        source_srid=inferred_srid,
        files=[label],
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# LAS / LAZ 读取（laspy + lazrs）
# ---------------------------------------------------------------------------


def _las_color_to_uint8(values: np.ndarray) -> np.ndarray:
    """LAS 颜色为 16 位（0..65535），线性缩放到 8 位。"""

    scaled = np.asarray(values, dtype=np.float64) / 257.0
    return np.clip(np.rint(scaled), 0.0, 255.0).astype(np.uint8)


def _las_crs_epsg(header: Any) -> int | None:
    """从 LAS 文件头 CRS/VLR 解析 EPSG；无法确定时返回 None。"""

    try:
        crs = header.parse_crs()
    except Exception:
        return None
    if crs is None:
        return None
    for confidence in (None, 25):
        try:
            epsg = crs.to_epsg() if confidence is None else crs.to_epsg(min_confidence=confidence)
        except Exception:
            continue
        if epsg:
            return int(epsg)
    return None


def _read_las(path: Path, cancel_check: Callable[[], None] | None = None) -> PointCloud:
    """流式读取 LAS/LAZ（分块读取并逐块检查取消），合并为点云数组。"""

    label = path.name
    suffix = path.suffix.lower()
    try:
        import laspy
    except ImportError as exc:
        raise PointCloudError("缺少 laspy 依赖，无法读取 LAS/LAZ 点云") from exc
    if suffix == ".laz":
        try:
            import lazrs  # noqa: F401
        except ImportError as exc:
            raise PointCloudError(
                f"读取 LAZ 文件 {label} 需要 lazrs 后端，请安装 laspy[lazrs]"
            ) from exc
    _call_cancel(cancel_check)
    try:
        reader = laspy.open(str(path))
    except Exception as exc:
        raise PointCloudError(f"无法打开 LAS/LAZ 文件 {label}: {_reason(exc)}") from exc

    try:
        with reader:
            header = reader.header
            declared = int(header.point_count)
            if declared <= 0:
                raise PointCloudError(f"{label} 点云为空（文件头点数为 0）")
            dimensions = {str(name).lower() for name in header.point_format.dimension_names}
            has_rgb = {"red", "green", "blue"} <= dimensions
            has_intensity = "intensity" in dimensions
            inferred_srid = _las_crs_epsg(header)
            xs: list[np.ndarray] = []
            ys: list[np.ndarray] = []
            zs: list[np.ndarray] = []
            reds: list[np.ndarray] = []
            greens: list[np.ndarray] = []
            blues: list[np.ndarray] = []
            intensities: list[np.ndarray] = []
            collected = 0
            for chunk in reader.chunk_iterator(_LAS_CHUNK_SIZE):
                _call_cancel(cancel_check)
                xs.append(np.asarray(chunk.x, dtype=np.float64))
                ys.append(np.asarray(chunk.y, dtype=np.float64))
                zs.append(np.asarray(chunk.z, dtype=np.float64))
                if has_rgb:
                    reds.append(np.asarray(chunk.red, dtype=np.float64))
                    greens.append(np.asarray(chunk.green, dtype=np.float64))
                    blues.append(np.asarray(chunk.blue, dtype=np.float64))
                if has_intensity:
                    intensities.append(np.asarray(chunk.intensity, dtype=np.float64))
                collected += len(chunk)
    except HandlerError:
        # 含 TaskCanceledError：取消必须原样向上抛出，不能被包装成普通读取失败
        raise
    except Exception as exc:
        raise PointCloudError(f"读取 LAS/LAZ 文件 {label} 失败: {_reason(exc)}") from exc

    if collected == 0 or not xs:
        raise PointCloudError(f"{label} 未读取到任何点")
    xyz = np.column_stack(
        (
            np.concatenate(xs),
            np.concatenate(ys),
            np.concatenate(zs),
        )
    )
    if not np.isfinite(xyz).all():
        raise PointCloudError(f"{label} 的点坐标包含 NaN/Inf")
    colors: np.ndarray | None = None
    if has_rgb and reds:
        colors = np.column_stack(
            (
                _las_color_to_uint8(np.concatenate(reds)),
                _las_color_to_uint8(np.concatenate(greens)),
                _las_color_to_uint8(np.concatenate(blues)),
            )
        )
    intensity: np.ndarray | None = None
    if has_intensity and intensities:
        intensity = np.concatenate(intensities)
    warnings: list[str] = []
    if collected != declared:
        warnings.append(
            f"{label} 实际读取点数 {collected} 与文件头声明的 {declared} 不一致（文件可能不完整）"
        )
    return PointCloud(
        xyz=xyz,
        colors=colors,
        intensity=intensity,
        source_srid=inferred_srid,
        files=[label],
        warnings=warnings,
    )


def read_point_cloud_file(
    path: Path,
    *,
    cancel_check: Callable[[], None] | None = None,
) -> PointCloud:
    """按扩展名读取单个 LAS/LAZ/PLY 文件。"""

    suffix = path.suffix.lower()
    if suffix in {".las", ".laz"}:
        return _read_las(path, cancel_check)
    if suffix == ".ply":
        return _read_ply(path, cancel_check)
    raise PointCloudError(f"不支持的点云文件 {path.name}（仅支持 .las/.laz/.ply）")


def _join_optional_arrays(
    arrays: Sequence[np.ndarray | None],
    *,
    warning: str,
    warnings: list[str],
) -> np.ndarray | None:
    """合并可选属性数组：全部存在才合并，部分缺失时忽略并记录告警。"""

    present = [array for array in arrays if array is not None]
    if not present:
        return None
    if len(present) != len(arrays):
        warnings.append(warning)
        return None
    return np.concatenate(present, axis=0)


def load_point_cloud(
    paths: Sequence[Path],
    *,
    source_srid: int | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> PointCloud:
    """读取并合并多个点云文件，确定统一源坐标系。

    未显式提供 ``source_srid`` 时优先采用 LAS 文件头 CRS（或 PLY 注释中的 EPSG）；
    无法推断或互相冲突时分别按默认 EPSG:4326（带告警）或报错处理。
    """

    if not paths:
        raise PointCloudError("未找到可处理的点云文件（仅支持 .las/.laz/.ply）")
    if source_srid is not None and not (_MIN_SOURCE_SRID <= source_srid <= _MAX_SOURCE_SRID):
        raise PointCloudError(
            f"sourceSrid 必须在 {_MIN_SOURCE_SRID}..{_MAX_SOURCE_SRID} 之间，收到 {source_srid}"
        )
    prepared: list[Path] = []
    for raw_path in paths:
        path = Path(raw_path)
        if not path.is_file():
            raise PointCloudError(f"点云文件不存在: {path.name}")
        if path.suffix.lower() not in POINTCLOUD_SUFFIXES:
            raise PointCloudError(f"不支持的点云文件 {path.name}（仅支持 .las/.laz/.ply）")
        prepared.append(path)

    clouds: list[PointCloud] = []
    for path in prepared:
        _call_cancel(cancel_check)
        clouds.append(read_point_cloud_file(path, cancel_check=cancel_check))

    warnings: list[str] = []
    for cloud in clouds:
        warnings.extend(cloud.warnings)
    inferred = {cloud.source_srid for cloud in clouds if cloud.source_srid is not None}
    if source_srid is not None:
        resolved = source_srid
        if inferred and inferred != {source_srid}:
            codes = "、".join(f"EPSG:{code}" for code in sorted(inferred))
            warnings.append(f"已使用参数 sourceSrid={source_srid} 覆盖文件头推断的坐标系 {codes}")
    elif len(inferred) > 1:
        codes = "、".join(f"EPSG:{code}" for code in sorted(inferred))
        raise PointCloudError(
            f"多个输入文件的坐标系不一致（{codes}），请通过 sourceSrid 指定统一坐标系"
        )
    elif len(inferred) == 1:
        resolved = next(iter(inferred))
    else:
        resolved = WGS84_EPSG
        warnings.append(
            "未能从输入文件推断坐标系，已按 EPSG:4326 处理；若为投影坐标请显式提供 sourceSrid"
        )

    missing_crs = [cloud.files[0] for cloud in clouds if cloud.source_srid is None]
    if missing_crs and source_srid is None and inferred:
        warnings.append(
            f"{'、'.join(missing_crs)} 不含坐标系信息，已按同批次的 EPSG:{resolved} 处理"
        )

    xyz = np.concatenate([cloud.xyz for cloud in clouds], axis=0)
    if xyz.shape[0] == 0:
        raise PointCloudError("点云为空（0 个点）")
    colors = _join_optional_arrays(
        [cloud.colors for cloud in clouds],
        warning="部分输入缺少 RGB 颜色信息，已忽略全部颜色",
        warnings=warnings,
    )
    intensity = _join_optional_arrays(
        [cloud.intensity for cloud in clouds],
        warning="部分输入缺少强度信息，已忽略全部强度",
        warnings=warnings,
    )
    return PointCloud(
        xyz=xyz,
        colors=colors,
        intensity=intensity,
        source_srid=resolved,
        files=[cloud.files[0] for cloud in clouds],
        warnings=list(dict.fromkeys(warnings)),
    )


# ---------------------------------------------------------------------------
# 坐标转换：源 CRS → EPSG:4326 → ECEF → 局部 ENU
# ---------------------------------------------------------------------------


def _wgs84_ecef(lon: np.ndarray, lat: np.ndarray, height: np.ndarray) -> np.ndarray:
    """WGS84 经纬度（度）+ 椭球高（米）转 ECEF（米）。"""

    a = 6378137.0
    f = 1.0 / 298.257223563
    e2 = f * (2.0 - f)
    lon_r = np.radians(lon)
    lat_r = np.radians(lat)
    sin_lat = np.sin(lat_r)
    cos_lat = np.cos(lat_r)
    prime_vertical = a / np.sqrt(1.0 - e2 * sin_lat * sin_lat)
    x = (prime_vertical + height) * cos_lat * np.cos(lon_r)
    y = (prime_vertical + height) * cos_lat * np.sin(lon_r)
    z = (prime_vertical * (1.0 - e2) + height) * sin_lat
    return np.column_stack((x, y, z))


def _load_pyproj() -> Any:
    """延迟导入 pyproj，缺失时给出可读错误。"""

    try:
        import pyproj
    except ImportError as exc:  # pragma: no cover - 依赖已固定安装
        raise PointCloudError("缺少 pyproj 依赖，无法进行坐标系转换") from exc
    return pyproj


def transform_to_local_enu(
    xyz: np.ndarray,
    source_srid: int,
    *,
    cancel_check: Callable[[], None] | None = None,
) -> GeoreferencedPoints:
    """把源坐标系下的点云转换到 WGS84 与以质心为原点的局部 ENU 坐标系。

    返回的 ``transform`` 为 16 元素列主序矩阵（前三列为 ENU 基向量，第四列为
    锚点 ECEF），与 ``tileset.json`` 根节点 ``transform`` 及 OSGB 转换器一致。
    """

    if not (_MIN_SOURCE_SRID <= source_srid <= _MAX_SOURCE_SRID):
        raise PointCloudError(
            f"sourceSrid 必须在 {_MIN_SOURCE_SRID}..{_MAX_SOURCE_SRID} 之间，收到 {source_srid}"
        )
    points = np.asarray(xyz, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3 or points.shape[0] == 0:
        raise PointCloudError("点云坐标数组形状非法（应为 N×3 且 N>0）")
    if not np.isfinite(points).all():
        raise PointCloudError("点云坐标包含 NaN/Inf")
    pyproj = _load_pyproj()
    _call_cancel(cancel_check)
    try:
        source_crs = pyproj.CRS.from_epsg(source_srid)
    except Exception as exc:
        raise PointCloudError(f"无法识别源坐标系 EPSG:{source_srid}: {_reason(exc)}") from exc

    try:
        if source_crs.is_geocentric:
            transformer = pyproj.Transformer.from_crs(source_crs, "EPSG:4979", always_xy=True)
            lon, lat, height = transformer.transform(points[:, 0], points[:, 1], points[:, 2])
        else:
            transformer = pyproj.Transformer.from_crs(source_crs, "EPSG:4326", always_xy=True)
            lon, lat = transformer.transform(points[:, 0], points[:, 1])
            height = points[:, 2]
    except Exception as exc:
        raise PointCloudError(
            f"坐标系转换 EPSG:{source_srid} -> EPSG:4326 失败: {_reason(exc)}"
        ) from exc
    _call_cancel(cancel_check)
    lon = np.asarray(lon, dtype=np.float64)
    lat = np.asarray(lat, dtype=np.float64)
    height = np.asarray(height, dtype=np.float64)
    if not (np.isfinite(lon).all() and np.isfinite(lat).all() and np.isfinite(height).all()):
        raise PointCloudError(
            f"坐标转换 EPSG:{source_srid} -> EPSG:4326 产生了无效值，"
            "请确认 sourceSrid 与点云坐标一致"
        )
    if (
        float(lon.min()) < -180.000001
        or float(lon.max()) > 180.000001
        or float(lat.min()) < -90.000001
        or float(lat.max()) > 90.000001
    ):
        raise PointCloudError(
            f"坐标转换 EPSG:{source_srid} -> EPSG:4326 结果超出经纬度范围，"
            "请确认 sourceSrid 是否正确"
        )
    lon = np.clip(lon, -180.0, 180.0)
    lat = np.clip(lat, -90.0, 90.0)

    ecef = _wgs84_ecef(lon, lat, height)
    anchor = ecef.mean(axis=0)
    anchor_lng, anchor_lat, anchor_alt = pyproj.Transformer.from_crs(
        "EPSG:4978", "EPSG:4979", always_xy=True
    ).transform(float(anchor[0]), float(anchor[1]), float(anchor[2]))
    anchor_lng = float(anchor_lng)
    anchor_lat = float(anchor_lat)
    anchor_alt = float(anchor_alt)
    if not (math.isfinite(anchor_lng) and math.isfinite(anchor_lat) and math.isfinite(anchor_alt)):
        raise PointCloudError("无法确定点云的局部 ENU 原点（坐标转换结果无效）")

    lon0 = math.radians(anchor_lng)
    lat0 = math.radians(anchor_lat)
    east = np.array([-math.sin(lon0), math.cos(lon0), 0.0], dtype=np.float64)
    north = np.array(
        [
            -math.sin(lat0) * math.cos(lon0),
            -math.sin(lat0) * math.sin(lon0),
            math.cos(lat0),
        ],
        dtype=np.float64,
    )
    up = np.array(
        [
            math.cos(lat0) * math.cos(lon0),
            math.cos(lat0) * math.sin(lon0),
            math.sin(lat0),
        ],
        dtype=np.float64,
    )
    basis = np.vstack((east, north, up))
    local = (ecef - anchor) @ basis.T
    if not np.isfinite(local).all():
        raise PointCloudError("局部 ENU 坐标包含无效值（NaN/Inf）")

    transform = (
        float(east[0]),
        float(east[1]),
        float(east[2]),
        0.0,
        float(north[0]),
        float(north[1]),
        float(north[2]),
        0.0,
        float(up[0]),
        float(up[1]),
        float(up[2]),
        0.0,
        float(anchor[0]),
        float(anchor[1]),
        float(anchor[2]),
        1.0,
    )
    bbox = (float(lon.min()), float(lat.min()), float(lon.max()), float(lat.max()))
    warnings: list[str] = []
    extent = local.max(axis=0) - local.min(axis=0)
    max_extent = float(extent.max())
    if max_extent > 100_000.0:
        warnings.append(
            f"点云局部范围约 {max_extent / 1000.0:.0f} km，局部 ENU 与 float32 坐标精度可能下降"
        )
    if bbox[2] - bbox[0] > 180.0:
        warnings.append("点云经度跨越 180° 经线，WGS84 bbox 可能不准确")
    return GeoreferencedPoints(
        local_xyz=np.ascontiguousarray(local, dtype=np.float64),
        lon=lon,
        lat=lat,
        height=height,
        anchor_ecef=(float(anchor[0]), float(anchor[1]), float(anchor[2])),
        anchor_lng=anchor_lng,
        anchor_lat=anchor_lat,
        anchor_alt=anchor_alt,
        transform=transform,
        bbox=bbox,
        center_lng=(bbox[0] + bbox[2]) / 2.0,
        center_lat=(bbox[1] + bbox[3]) / 2.0,
        center_alt=anchor_alt,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# 颜色
# ---------------------------------------------------------------------------


def _normalize_values(values: np.ndarray, *, label: str) -> np.ndarray:
    """把数值线性归一化到 0..1；常量值统一映射为 0.5。"""

    data = np.asarray(values, dtype=np.float64)
    if data.size == 0:
        raise PointCloudError(f"{label} 数据为空，无法着色")
    if not np.isfinite(data).all():
        raise PointCloudError(f"{label} 数据包含 NaN/Inf，无法着色")
    low = float(data.min())
    high = float(data.max())
    if high - low <= 0.0:
        return np.full(data.shape, 0.5, dtype=np.float64)
    return np.clip((data - low) / (high - low), 0.0, 1.0)


def _elevation_ramp(t: np.ndarray) -> np.ndarray:
    """按 0..1 归一化高程查色带，返回 uint8 RGB。"""

    stop_positions = np.array([stop[0] for stop in _ELEVATION_RAMP], dtype=np.float64)
    channels = [
        np.interp(
            t,
            stop_positions,
            np.array([stop[1][channel] for stop in _ELEVATION_RAMP], dtype=np.float64),
        )
        for channel in range(3)
    ]
    return np.clip(np.rint(np.column_stack(channels)), 0.0, 255.0).astype(np.uint8)


def build_point_colors(
    *,
    color_mode: str,
    rgb: np.ndarray | None,
    intensity: np.ndarray | None,
    height: np.ndarray,
    cancel_check: Callable[[], None] | None = None,
) -> np.ndarray:
    """按 ``colorMode`` 生成每个点的 uint8 RGB。

    - ``rgb``：使用点云自带颜色，缺失时报错；
    - ``elevation``：按 WGS84 椭球高（米）做蓝→青→绿→黄→红渐变；
    - ``intensity``：按强度最小/最大值归一化后映射为灰度，缺失时报错。
    """

    _call_cancel(cancel_check)
    heights = np.asarray(height, dtype=np.float64)
    if heights.ndim != 1 or heights.size == 0:
        raise PointCloudError("高程数组为空，无法着色")
    count = int(heights.shape[0])
    if color_mode == "rgb":
        if rgb is None:
            raise PointCloudError(
                "点云不包含 RGB 颜色信息，无法使用 colorMode=rgb；请改用 elevation 或 intensity"
            )
        colors = np.ascontiguousarray(rgb, dtype=np.uint8)
        if colors.shape != (count, 3):
            raise PointCloudError("RGB 颜色数组形状与点数不一致")
        return colors
    if color_mode == "elevation":
        normalized = _normalize_values(heights, label="高程")
        return _elevation_ramp(normalized)
    if color_mode == "intensity":
        if intensity is None:
            raise PointCloudError(
                "点云不包含强度（intensity）信息，无法使用 colorMode=intensity；"
                "请改用 rgb 或 elevation"
            )
        values = np.asarray(intensity, dtype=np.float64)
        if values.shape != (count,):
            raise PointCloudError("强度数组形状与点数不一致")
        normalized = _normalize_values(values, label="强度")
        gray = np.clip(np.rint(normalized * 255.0), 0.0, 255.0).astype(np.uint8)
        return np.ascontiguousarray(np.repeat(gray[:, None], 3, axis=1))
    raise PointCloudError(
        f"不支持的 colorMode: {color_mode!r}（仅支持 rgb / elevation / intensity）"
    )


# ---------------------------------------------------------------------------
# pnts 1.0 编码
# ---------------------------------------------------------------------------


def encode_pnts(local_xyz: np.ndarray, colors: np.ndarray) -> bytes:
    """把局部 ENU 坐标与 RGB 编码为 3D Tiles 1.0 ``pnts`` 二进制。

    - 28 字节头（magic ``pnts``、version=1、byteLength、FT JSON/BIN 长度、BT 长度 0）；
    - Feature Table JSON 以空格补齐，使 ``28 + JSON 长度`` 为 8 的倍数；
    - Feature Table Binary 含 POSITION（float32×3）与 8 字节对齐的 RGB（uint8×3），
      尾部以 0x00 补齐到 8 字节；所有长度字段均包含补齐字节。
    """

    positions = np.ascontiguousarray(local_xyz, dtype="<f4")
    rgba = np.ascontiguousarray(colors, dtype=np.uint8)
    if positions.ndim != 2 or positions.shape[1] != 3:
        raise PointCloudError("pnts 编码输入坐标形状非法（应为 N×3）")
    count = int(positions.shape[0])
    if count <= 0:
        raise PointCloudError("无法编码空点云瓦片（0 个点）")
    if rgba.shape != (count, 3):
        raise PointCloudError("pnts 编码输入颜色形状非法（应为 N×3 uint8）")
    if not np.isfinite(positions).all():
        raise PointCloudError("点云坐标包含 NaN/Inf，无法编码 pnts")
    if count > _MAX_UINT32:
        raise PointCloudError(f"单个 pnts 瓦片点数过多: {count}")

    position_bytes = positions.tobytes(order="C")
    rgb_offset = _align8(count * 12)
    rgb_bytes = rgba.tobytes(order="C")
    binary = position_bytes + b"\x00" * (rgb_offset - len(position_bytes)) + rgb_bytes
    binary += b"\x00" * (_align8(len(binary)) - len(binary))

    feature_table: dict[str, Any] = {
        "POINTS_LENGTH": count,
        "POSITION": {"byteOffset": 0},
        "RGB": {"byteOffset": rgb_offset},
    }
    json_bytes = json.dumps(feature_table, separators=(",", ":")).encode("utf-8")
    json_padding = _align8(_PNTS_HEADER_SIZE + len(json_bytes)) - (
        _PNTS_HEADER_SIZE + len(json_bytes)
    )
    json_bytes += b" " * json_padding

    byte_length = _PNTS_HEADER_SIZE + len(json_bytes) + len(binary)
    if byte_length > _MAX_UINT32:
        raise PointCloudError(f"pnts 瓦片超过 4 GiB 上限（{byte_length} 字节）")
    header = struct.pack(
        "<4sIIIIII",
        PNTS_MAGIC,
        _PNTS_VERSION,
        byte_length,
        len(json_bytes),
        len(binary),
        0,
        0,
    )
    return header + json_bytes + binary


# ---------------------------------------------------------------------------
# 瓦片树构建与落盘
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _TileNode:
    """内存中的瓦片树节点（构建完成后转换为 tileset JSON）。"""

    node_id: int
    count: int
    minimum: tuple[float, float, float]
    maximum: tuple[float, float, float]
    geometric_error: float
    content: str | None
    children: list[_TileNode] = field(default_factory=list)


def _box_from_bounds(
    minimum: tuple[float, float, float],
    maximum: tuple[float, float, float],
) -> list[float]:
    """轴对齐包围盒 → 3D Tiles oriented bounding box（12 个浮点数）。"""

    center = [(minimum[axis] + maximum[axis]) / 2.0 for axis in range(3)]
    half = [(maximum[axis] - minimum[axis]) / 2.0 for axis in range(3)]
    return [
        center[0],
        center[1],
        center[2],
        half[0],
        0.0,
        0.0,
        0.0,
        half[1],
        0.0,
        0.0,
        0.0,
        half[2],
    ]


def _node_to_json(node: _TileNode) -> dict[str, Any]:
    """递归把内存节点转换为 3D Tiles 节点 JSON。"""

    payload: dict[str, Any] = {
        "boundingVolume": {"box": _box_from_bounds(node.minimum, node.maximum)},
        "geometricError": float(node.geometric_error),
        "refine": "ADD",
    }
    if node.content is not None:
        payload["content"] = {"uri": node.content}
    if node.children:
        payload["children"] = [_node_to_json(child) for child in node.children]
    return payload


def _write_tile_file(path: Path, data: bytes) -> None:
    """写出单个 pnts 文件，失败时转换为可读中文错误。"""

    try:
        path.write_bytes(data)
    except OSError as exc:
        raise PointCloudError(f"写入点云瓦片 {path.name} 失败: {_reason(exc)}") from exc


def write_pointcloud_tileset(
    local_xyz: np.ndarray,
    colors: np.ndarray,
    *,
    transform: Sequence[float],
    max_points_per_tile: int,
    geometric_error_scale: float,
    output_dir: Path,
    cancel_check: Callable[[], None] | None = None,
    progress: Callable[[int], None] | None = None,
) -> BuiltTileset:
    """按 XY 中位数递归二分切片并写出 ``tiles/*.pnts`` 与 tileset 字典。

    - 节点点数大于 ``max_points_per_tile`` 时沿 X/Y 跨度较大的轴按中位数二分为
      两个子节点，直到叶节点点数不超过上限；
    - 每个点只写入一个 pnts：内部节点均匀抽样保留
      ``min(max_points, node_count // 2, node_count - 2)`` 个点用于粗级 LOD，
      其余点全部下传给子节点；叶节点包含下传后的全部点。因此所有节点
      ``POINTS_LENGTH`` 之和恰好等于输入点数，且单瓦片点数不超过上限；
    - ``refine=ADD``：渲染子节点时保留父节点抽样点，逐层细化后即为全量点云；
    - 内部节点 ``geometricError = max(scale × 最大跨度 × 0.5, 子节点最大误差 × 2)``，
      叶节点为 0，保证父节点误差严格大于子节点；
    - 根节点带 16 元素列主序 ``transform``（局部 ENU → ECEF）；
    - 包围体始终覆盖节点子树内的全部点（而不是只覆盖本节点抽样的点）。

    ``progress`` 接收 0..100 的构建进度（按节点数估算），供 handler 映射到任务进度。
    """

    points = np.ascontiguousarray(local_xyz, dtype=np.float64)
    rgba = np.ascontiguousarray(colors, dtype=np.uint8)
    if points.ndim != 2 or points.shape[1] != 3 or points.shape[0] == 0:
        raise PointCloudError("点云坐标数组形状非法（应为 N×3 且 N>0）")
    count = int(points.shape[0])
    if rgba.shape != (count, 3):
        raise PointCloudError("点云颜色数组形状与点数不一致")
    if not np.isfinite(points).all():
        raise PointCloudError("点云局部坐标包含 NaN/Inf")
    matrix = [float(value) for value in transform]
    if len(matrix) != 16 or not all(math.isfinite(value) for value in matrix):
        raise PointCloudError("tileset 根节点 transform 必须是 16 个有限数值")
    if isinstance(max_points_per_tile, bool) or int(max_points_per_tile) < 1:
        raise PointCloudError("maxPointsPerTile 必须是正整数")
    max_points = int(max_points_per_tile)
    scale = float(geometric_error_scale)
    if not math.isfinite(scale) or scale <= 0.0:
        raise PointCloudError("geometricErrorScale 必须是大于 0 的有限数值")

    root_dir = Path(output_dir)
    tiles_dir = root_dir / "tiles"
    try:
        tiles_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise PointCloudError(f"创建点云瓦片目录失败: {_reason(exc)}") from exc

    files: list[str] = []
    total_bytes = 0
    node_counter = 0
    leaf_count = 0
    content_counter = 0
    estimated_nodes = max(1, 2 * math.ceil(count / max_points) - 1)

    def build(indices: np.ndarray, depth: int) -> _TileNode:
        nonlocal node_counter, total_bytes, leaf_count, content_counter
        _call_cancel(cancel_check)
        if depth > 128:
            raise PointCloudError("点云切片递归层级过深（内部错误）")
        node_id = node_counter
        node_counter += 1
        node_count = int(indices.size)
        positions = points[indices]
        minimum_arr = positions.min(axis=0)
        maximum_arr = positions.max(axis=0)
        extent = maximum_arr - minimum_arr

        kept_indices: np.ndarray | None = None
        children: list[_TileNode] = []
        if node_count <= max_points:
            kept_indices = indices
        else:
            # 内部节点保留一部分均匀抽样点，其余点全部下传；至少留 2 个点给子节点
            keep_count = min(max_points, node_count // 2, node_count - 2)
            if keep_count > 0:
                slots = np.linspace(0, node_count - 1, keep_count, dtype=np.int64)
                keep_mask = np.zeros(node_count, dtype=bool)
                keep_mask[slots] = True
                kept_indices = indices[keep_mask]
                rest_indices = indices[~keep_mask]
            else:
                rest_indices = indices
            axis = 0 if float(extent[0]) >= float(extent[1]) else 1
            rest_count = int(rest_indices.size)
            rest_positions = points[rest_indices]
            mid = rest_count // 2
            order = np.argpartition(rest_positions[:, axis], mid)
            left_indices = rest_indices[order[:mid]]
            right_indices = rest_indices[order[mid:]]
            del rest_positions
            del positions
            children.append(build(left_indices, depth + 1))
            children.append(build(right_indices, depth + 1))

        content_uri: str | None = None
        if kept_indices is not None and kept_indices.size > 0:
            tile_bytes = encode_pnts(points[kept_indices], rgba[kept_indices])
            content_uri = f"tiles/{node_id}.pnts"
            _write_tile_file(tiles_dir / f"{node_id}.pnts", tile_bytes)
            files.append(content_uri)
            total_bytes += len(tile_bytes)
            content_counter += 1

        if children:
            child_max = max(child.geometric_error for child in children)
            geometric_error = max(
                scale * float(extent.max()) * 0.5,
                child_max * 2.0,
            )
        else:
            leaf_count += 1
            geometric_error = 0.0
        if progress is not None:
            progress(min(99, node_counter * 100 // estimated_nodes))
        return _TileNode(
            node_id=node_id,
            count=node_count,
            minimum=(float(minimum_arr[0]), float(minimum_arr[1]), float(minimum_arr[2])),
            maximum=(float(maximum_arr[0]), float(maximum_arr[1]), float(maximum_arr[2])),
            geometric_error=float(geometric_error),
            content=content_uri,
            children=children,
        )

    root = build(np.arange(count, dtype=np.int64), 0)
    root_payload = _node_to_json(root)
    root_payload["transform"] = matrix
    tileset: dict[str, Any] = {
        "asset": {
            "version": "1.0",
            "generator": "gis-processor toolbox_pointcloud_3dtiles",
        },
        "geometricError": float(root.geometric_error),
        "root": root_payload,
    }
    if progress is not None:
        progress(100)
    _LOGGER.info(
        "pointcloud.tileset_built",
        point_count=count,
        node_count=node_counter,
        content_count=content_counter,
        leaf_count=leaf_count,
        max_points_per_tile=max_points,
        total_bytes=total_bytes,
    )
    return BuiltTileset(
        tileset=tileset,
        files=files,
        total_bytes=total_bytes,
        point_count=count,
        node_count=node_counter,
        leaf_count=leaf_count,
        content_count=content_counter,
    )


__all__ = [
    "POINTCLOUD_SUFFIXES",
    "WGS84_EPSG",
    "BuiltTileset",
    "GeoreferencedPoints",
    "PointCloud",
    "PointCloudError",
    "build_point_colors",
    "encode_pnts",
    "load_point_cloud",
    "read_point_cloud_file",
    "transform_to_local_enu",
    "write_pointcloud_tileset",
]
