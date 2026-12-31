"""``toolbox_osgb_3dtiles`` 算子：OSGB 倾斜摄影转 3D Tiles（3D Tiles 1.0 / b3dm）。

转换由独立 Node 子进程执行 ``tools/toolbox-node/osgb_convert.mjs``（封装
``@haot/osgb-converter@0.2.2``，要求 Node 24.12–24.x），超时/取消由工具箱基座
强制终止进程树。Python 侧负责：

- 从输入（工作目录或数据集，支持 ZIP 安全解包）定位唯一的 ``metadata.xml``
  及其所在数据集根目录，并预校验 ``<SRS>`` / ``<SRSOrigin>``；
- 按转换器实际能力校验 ``sourceSrid``（仅 CGCS2000 EPSG:4480/4490/4491–4554）：
  metadata.xml 已声明 SRS 时以 metadata 为准，``sourceSrid`` 不一致会显式降级并
  写 warnings；metadata 缺少 SRS 时按 ``sourceSrid`` 注入 ``<SRS>``；
- 对转换器不支持的参数做**显式降级并写 warnings**（不静默忽略）：
  ``textureFormat`` 仅能输出 GLB 内嵌 PNG（webp/ktx2 降级为 original）、
  ``rebuildTopLod`` 始终按 PagedLOD 重建、``maxConcurrency`` 以单实例串行执行；
  ``draco=true`` 直接报错；
- 可选 ``lng``/``lat``/``alt`` 定位覆盖：改写输出 ``tileset.json`` 根节点
  ``transform`` 的平移列（保持原 ENU 朝向），等价于把数据集原点搬到指定位置；
- 由输出 ``tileset.json`` 的根包围体与 ``transform`` 计算 WGS84 ``bbox``；
- 通过 ``finalize_toolbox_job`` 写 ``task-meta.json``、回写摘要并按需注册数据集。
"""

from __future__ import annotations

import json
import math
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.toolbox_core import (
    ToolboxJob,
    expand_toolbox_inputs,
    finalize_toolbox_job,
    find_toolbox_files,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_node import run_toolbox_node
from gis_processor.handlers.toolbox_params import (
    parse_bool,
    parse_choice,
    parse_float,
    parse_int,
    parse_source_srid,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

OSGB_SCRIPT_NAME = "osgb_convert.mjs"
TILESET_FILE_NAME = "tileset.json"
TILES_DIR_NAME = "tiles"
_TASK_META_FILE_NAME = "task-meta.json"
METADATA_FILE_NAME = "metadata.xml"
METADATA_MAX_BYTES = 1024 * 1024

#: ``@haot/osgb-converter`` 支持的 CGCS2000 坐标系集合。
CGCS2000_EPSG: frozenset[int] = frozenset({4480, 4490, *range(4491, 4555)})
SUPPORTED_SRS_TEXT = "CGCS2000 EPSG:4480、4490、4491–4554"

TEXTURE_FORMATS: tuple[str, ...] = ("original", "webp", "ktx2")
DEFAULT_TEXTURE_FORMAT = "webp"
DEFAULT_REBUILD_TOP_LOD = True
DEFAULT_MAX_CONCURRENCY = 4
MIN_MAX_CONCURRENCY = 1
MAX_MAX_CONCURRENCY = 16
WGS84_EPSG = 4326
TARGET_EPSG = 4479

_OSGB_DANGEROUS_XML_RE = re.compile(r"<!DOCTYPE|<!ENTITY", re.IGNORECASE)
_SRS_ELEMENT_RE = re.compile(r"<SRS>\s*([^<]*?)\s*</SRS>", re.DOTALL)
_SRS_EPSG_RE = re.compile(r"EPSG:(\d+)")
_SRS_ORIGIN_RE = re.compile(r"<SRSOrigin>\s*([^<]+?)\s*</SRSOrigin>", re.DOTALL)


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OsgbOptions:
    """校验后的 OSGB 算子参数。"""

    lng: float | None
    lat: float | None
    alt: float | None
    source_srid: int | None
    draco: bool
    texture_format: str
    rebuild_top_lod: bool
    max_concurrency: int


def parse_osgb_options(tool_params: Mapping[str, Any]) -> OsgbOptions:
    """解析并校验算子专属参数；非法组合给出可读中文错误。"""

    lng = parse_float(tool_params, "lng", None, minimum=-180.0, maximum=180.0)
    lat = parse_float(tool_params, "lat", None, minimum=-90.0, maximum=90.0)
    alt = parse_float(tool_params, "alt", None)
    if (lng is None) != (lat is None):
        raise HandlerError("定位参数 lng 与 lat 必须同时提供（alt 可选）")
    if alt is not None and lng is None:
        raise HandlerError("提供 alt 时必须同时提供 lng 与 lat")
    source_srid = parse_source_srid(tool_params)
    draco = parse_bool(tool_params, "draco", False)
    texture_format = parse_choice(
        tool_params, "textureFormat", DEFAULT_TEXTURE_FORMAT, TEXTURE_FORMATS
    )
    rebuild_top_lod = parse_bool(tool_params, "rebuildTopLod", DEFAULT_REBUILD_TOP_LOD)
    max_concurrency = parse_int(
        tool_params,
        "maxConcurrency",
        DEFAULT_MAX_CONCURRENCY,
        minimum=MIN_MAX_CONCURRENCY,
        maximum=MAX_MAX_CONCURRENCY,
    )
    return OsgbOptions(
        lng=lng,
        lat=lat,
        alt=alt,
        source_srid=source_srid,
        draco=draco,
        texture_format=texture_format,
        rebuild_top_lod=rebuild_top_lod,
        max_concurrency=max_concurrency,
    )


def option_degradations(options: OsgbOptions) -> tuple[list[str], dict[str, Any]]:
    """返回 (告警列表, 降级明细)：转换器不支持的选项显式降级并记录原因。"""

    warnings: list[str] = []
    degraded: dict[str, Any] = {}
    if options.texture_format != "original":
        warnings.append(
            f"textureFormat={options.texture_format} 无法由当前 OSGB 转换器实现"
            "（输出固定为 GLB 内嵌 PNG 纹理），已降级为 original（PNG）；"
            "如需 WebP/KTX2 请在转换后另行处理纹理"
        )
        degraded["textureFormat"] = {
            "requested": options.texture_format,
            "effective": "original",
            "reason": "@haot/osgb-converter 0.2.2 仅输出 GLB 内嵌 PNG 纹理",
        }
    if not options.rebuild_top_lod:
        warnings.append(
            "rebuildTopLod=false 无法由当前 OSGB 转换器关闭（始终按 OSGB PagedLOD "
            "引用重建瓦片树），已按 true 执行"
        )
        degraded["rebuildTopLod"] = {
            "requested": False,
            "effective": True,
            "reason": "转换器固定按 PagedLOD 引用递归生成 tileset 层级",
        }
    if options.max_concurrency > 1:
        warnings.append(
            f"maxConcurrency={options.max_concurrency} 已按 1 执行：转换器为单 WASM "
            "实例、串行处理一个数据集；并行度由任务调度层控制"
        )
        degraded["maxConcurrency"] = {
            "requested": options.max_concurrency,
            "effective": 1,
            "reason": "转换器单实例串行执行，单个 OSGB 数据集无法拆分并行",
        }
    return warnings, degraded


# ---------------------------------------------------------------------------
# metadata.xml 解析与数据集定位
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OsgbMetadata:
    """``metadata.xml`` 中与转换相关的最小信息。"""

    srs_code: int | None
    srs_raw: str | None
    origin: tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class OsgbSourcePlan:
    """源坐标系处理方案：``inject_srs`` 非空时表示 metadata 缺少 SRS，需注入。"""

    declared_srid: int
    inject_srs: int | None
    warnings: tuple[str, ...] = ()
    degraded: dict[str, Any] = field(default_factory=dict)


def parse_osgb_metadata_text(text: str) -> OsgbMetadata:
    """解析 metadata.xml 文本（与转换器一致的正则口径，并做安全预检）。"""

    if _OSGB_DANGEROUS_XML_RE.search(text):
        raise HandlerError("metadata.xml 包含 DOCTYPE/ENTITY 声明，出于安全原因拒绝处理")
    srs_raw: str | None = None
    srs_code: int | None = None
    srs_match = _SRS_ELEMENT_RE.search(text)
    if srs_match:
        srs_raw = srs_match.group(1).strip()
        epsg_match = _SRS_EPSG_RE.fullmatch(srs_raw)
        if epsg_match:
            srs_code = int(epsg_match.group(1))
    origin_match = _SRS_ORIGIN_RE.search(text)
    if origin_match is None:
        raise HandlerError("metadata.xml 缺少 <SRSOrigin>（应为 经度,纬度,高程 三个数值）")
    raw_parts = [item.strip() for item in origin_match.group(1).split(",")]
    if len(raw_parts) != 3:
        raise HandlerError("metadata.xml 的 <SRSOrigin> 必须是三个数值（经度,纬度,高程）")
    try:
        origin_values = [float(item) for item in raw_parts]
    except ValueError as exc:
        raise HandlerError("metadata.xml 的 <SRSOrigin> 包含非数值内容") from exc
    if not all(math.isfinite(value) for value in origin_values):
        raise HandlerError("metadata.xml 的 <SRSOrigin> 必须是三个有限数值")
    return OsgbMetadata(
        srs_code=srs_code,
        srs_raw=srs_raw,
        origin=(origin_values[0], origin_values[1], origin_values[2]),
    )


def inspect_osgb_metadata(path: Path) -> OsgbMetadata:
    """读取并解析 ``metadata.xml``（限制 1 MiB，兼容 UTF-8/UTF-16 BOM）。"""

    try:
        with path.open("rb") as handle:
            raw = handle.read(METADATA_MAX_BYTES + 1)
    except OSError as exc:
        raise HandlerError(f"读取 metadata.xml 失败: {exc}") from exc
    if len(raw) > METADATA_MAX_BYTES:
        raise HandlerError(f"metadata.xml 超过 {METADATA_MAX_BYTES} 字节上限")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", errors="replace")
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    return parse_osgb_metadata_text(text)


def resolve_osgb_dataset(roots: Sequence[Path]) -> tuple[Path, OsgbMetadata]:
    """在输入根下定位唯一的 metadata.xml，返回 (数据集根目录, 元数据)。"""

    xml_files = find_toolbox_files(roots, [".xml"], prefer_name=METADATA_FILE_NAME)
    candidates = [path for path in xml_files if path.name.lower() == METADATA_FILE_NAME]
    if not candidates:
        raise HandlerError(
            "未在输入路径中找到 metadata.xml（OSGB 数据集根目录必须包含 metadata.xml；"
            "ZIP 会先安全解包；请将 inputPaths 指向数据集根目录或其上级目录）"
        )
    if len(candidates) > 1:
        shown = "、".join(str(path.parent.name or path.parent) for path in candidates[:5])
        raise HandlerError(
            f"找到多个 metadata.xml（位于 {shown}），无法确定数据集根目录；"
            "请将 inputPaths 精确指向单个 OSGB 数据集目录"
        )
    metadata_path = candidates[0]
    dataset_root = metadata_path.parent
    osgb_files = find_toolbox_files([dataset_root], [".osgb"])
    if not osgb_files:
        raise HandlerError(f"数据集目录 {dataset_root.name} 中未找到 .osgb 文件，无法转换")
    return dataset_root, inspect_osgb_metadata(metadata_path)


def plan_osgb_source(metadata: OsgbMetadata, source_srid: int | None) -> OsgbSourcePlan:
    """校验 metadata SRS 与 sourceSrid 的一致性，决定是否注入 ``<SRS>``。"""

    if metadata.srs_raw:
        if metadata.srs_code is None:
            raise HandlerError(
                f"metadata.xml 的 <SRS> 内容 {metadata.srs_raw!r} 无法识别；"
                f"仅支持 {SUPPORTED_SRS_TEXT}"
            )
        declared = metadata.srs_code
        if declared not in CGCS2000_EPSG:
            raise HandlerError(
                f"metadata.xml 声明的 EPSG:{declared} 不受支持"
                f"（OSGB 转换器仅支持 {SUPPORTED_SRS_TEXT}）；"
                "请确认源数据坐标系或改用匹配的 OSGB 数据"
            )
        if source_srid is not None and source_srid != declared:
            return OsgbSourcePlan(
                declared_srid=declared,
                inject_srs=None,
                warnings=(
                    f"参数 sourceSrid=EPSG:{source_srid} 与 metadata.xml 声明的 "
                    f"EPSG:{declared} 不一致；OSGB 转换器仅按 metadata.xml 的 "
                    "SRS/SRSOrigin 定位、无法重投影，已按 metadata 声明的 "
                    f"EPSG:{declared} 执行",
                ),
                degraded={
                    "sourceSrid": {
                        "requested": source_srid,
                        "effective": declared,
                        "reason": "metadata.xml 的 SRS 是 OSGB 转换器唯一地理参考，无法重投影",
                    }
                },
            )
        return OsgbSourcePlan(declared_srid=declared, inject_srs=None)

    if source_srid is None:
        raise HandlerError(
            "metadata.xml 缺少 <SRS>（CGCS2000 EPSG 编码）且未提供 sourceSrid；"
            f"请提供 sourceSrid（{SUPPORTED_SRS_TEXT}）后重试"
        )
    if source_srid not in CGCS2000_EPSG:
        raise HandlerError(
            f"sourceSrid=EPSG:{source_srid} 不受支持（OSGB 转换器仅支持 {SUPPORTED_SRS_TEXT}）"
        )
    return OsgbSourcePlan(
        declared_srid=source_srid,
        inject_srs=source_srid,
        warnings=(
            f"metadata.xml 缺少可用的 <SRS>，已按参数 sourceSrid=EPSG:{source_srid} "
            "注入 <SRS> 后转换",
        ),
    )


# ---------------------------------------------------------------------------
# 输出 tileset 校验、定位覆盖与 WGS84 包围体
# ---------------------------------------------------------------------------


def _load_pyproj() -> Any:
    try:
        import pyproj
    except ImportError as exc:  # pragma: no cover - 依赖已固定安装
        raise HandlerError("缺少 pyproj 依赖，无法计算 OSGB 转换结果的 WGS84 范围") from exc
    return pyproj


def ecef_from_geographic(lng: float, lat: float, alt: float) -> tuple[float, float, float]:
    """CGCS2000 经纬度 + 椭球高 → EPSG:4479 地心坐标（CGCS2000 椭球）。"""

    pyproj = _load_pyproj()
    try:
        x, y, z = pyproj.Transformer.from_crs("EPSG:4490", "EPSG:4479", always_xy=True).transform(
            float(lng), float(lat), float(alt)
        )
        values = (float(x), float(y), float(z))
        if all(math.isfinite(value) for value in values):
            return values
    except Exception:
        pass
    # 解析兜底：CGCS2000 椭球与 WGS84 几乎一致（a 相同，扁率差约 1e-9）
    a = 6378137.0
    flattening = 1.0 / 298.257222101
    e2 = flattening * (2.0 - flattening)
    lon_r = math.radians(lng)
    lat_r = math.radians(lat)
    sin_lat = math.sin(lat_r)
    cos_lat = math.cos(lat_r)
    prime_vertical = a / math.sqrt(1.0 - e2 * sin_lat * sin_lat)
    return (
        (prime_vertical + alt) * cos_lat * math.cos(lon_r),
        (prime_vertical + alt) * cos_lat * math.sin(lon_r),
        (prime_vertical * (1.0 - e2) + alt) * sin_lat,
    )


def ecef_to_geographic(
    ecef: Sequence[Sequence[float]],
) -> tuple[list[float], list[float], list[float]]:
    """EPSG:4479 地心坐标 → WGS84 经纬度（EPSG:4979，度/米）。"""

    if not ecef:
        raise HandlerError("包围体角点为空，无法计算 WGS84 范围")
    xs = [float(point[0]) for point in ecef]
    ys = [float(point[1]) for point in ecef]
    zs = [float(point[2]) for point in ecef]
    pyproj = _load_pyproj()
    lon: Any = None
    lat: Any = None
    alt: Any = None
    try:
        transformer = pyproj.Transformer.from_crs("EPSG:4479", "EPSG:4979", always_xy=True)
        lon, lat, alt = transformer.transform(xs, ys, zs)
    except Exception:
        try:
            transformer = pyproj.Transformer.from_crs("EPSG:4978", "EPSG:4979", always_xy=True)
            lon, lat, alt = transformer.transform(xs, ys, zs)
        except Exception as exc:
            raise HandlerError(f"地心坐标转 WGS84 失败: {exc}") from exc
    lon_values = [float(value) for value in lon]
    lat_values = [float(value) for value in lat]
    alt_values = [float(value) for value in alt]
    if not all(math.isfinite(value) for value in (*lon_values, *lat_values, *alt_values)):
        raise HandlerError("地心坐标转 WGS84 产生了无效值，tileset 包围体可能已损坏")
    return lon_values, lat_values, alt_values


def _numeric_list(raw: Any, *, length: int, label: str) -> list[float]:
    """校验定长有限数值列表（拒绝 bool 与 NaN/Inf）。"""

    if not isinstance(raw, (list, tuple)) or len(raw) != length:
        raise HandlerError(f"{label} 必须是 {length} 个数值")
    values: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise HandlerError(f"{label} 只能包含有限数值")
        number = float(item)
        if not math.isfinite(number):
            raise HandlerError(f"{label} 只能包含有限数值")
        values.append(number)
    return values


def _root_transform(root: Mapping[str, Any], *, required: bool = False) -> list[float] | None:
    """读取根节点 transform（16 个列主序浮点）；缺省且非必需时返回 None。"""

    raw = root.get("transform")
    if raw is None:
        if required:
            raise HandlerError(
                "输出 tileset.json 根节点缺少 transform，无法应用 lng/lat/alt 定位覆盖"
            )
        return None
    return _numeric_list(raw, length=16, label="根节点 transform")


@dataclass(frozen=True, slots=True)
class TilesetBounds:
    """由根节点包围体计算得到的 WGS84 范围与锚点。"""

    bbox: tuple[float, float, float, float]
    center_lng: float
    center_lat: float
    center_alt: float
    anchor_ecef: tuple[float, float, float]
    anchor_lng: float
    anchor_lat: float
    anchor_alt: float
    warnings: tuple[str, ...] = ()


def compute_tileset_bounds(tileset: Mapping[str, Any]) -> TilesetBounds:
    """由 ``root.boundingVolume.box`` 与 ``root.transform`` 计算 WGS84 包围体。

    ``box`` 为局部坐标（与根节点 transform 同一坐标系，即 Z-up 局部系），
    ``transform`` 为 16 元素列主序 ENU→ECEF 矩阵（缺失时按单位矩阵处理）。
    """

    root = tileset.get("root")
    if not isinstance(root, Mapping):
        raise HandlerError("输出 tileset.json 缺少 root 节点")
    volume = root.get("boundingVolume")
    box_raw = volume.get("box") if isinstance(volume, Mapping) else None
    box = _numeric_list(box_raw, length=12, label="根节点 boundingVolume.box")
    transform = _root_transform(root)
    warnings: list[str] = []
    if transform is None:
        transform = [
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
        ]
        warnings.append("tileset 根节点缺少 transform，已按单位矩阵（局部坐标即 ECEF）计算包围体")

    center = box[0:3]
    axis_x = box[3:6]
    axis_y = box[6:9]
    axis_z = box[9:12]
    col_x = transform[0:3]
    col_y = transform[4:7]
    col_z = transform[8:11]
    origin = transform[12:15]
    corners: list[list[float]] = []
    for sign_x in (-1.0, 1.0):
        for sign_y in (-1.0, 1.0):
            for sign_z in (-1.0, 1.0):
                local = [
                    center[index]
                    + sign_x * axis_x[index]
                    + sign_y * axis_y[index]
                    + sign_z * axis_z[index]
                    for index in range(3)
                ]
                corners.append(
                    [
                        local[0] * col_x[axis]
                        + local[1] * col_y[axis]
                        + local[2] * col_z[axis]
                        + origin[axis]
                        for axis in range(3)
                    ]
                )
    lon_values, lat_values, alt_values = ecef_to_geographic(corners)
    if not all(-180.0 <= value <= 180.0 for value in lon_values) or not all(
        -90.0 <= value <= 90.0 for value in lat_values
    ):
        raise HandlerError("tileset 包围体转换后的经纬度超出 WGS84 范围，包围体可能已损坏")
    bbox = (
        min(lon_values),
        min(lat_values),
        max(lon_values),
        max(lat_values),
    )
    if bbox[2] - bbox[0] > 180.0:
        warnings.append("tileset 经度跨度超过 180°，可能跨越 180° 经线导致 bbox 不准确")
    anchor_lon, anchor_lat, anchor_alt = ecef_to_geographic([origin])
    return TilesetBounds(
        bbox=bbox,
        center_lng=(bbox[0] + bbox[2]) / 2.0,
        center_lat=(bbox[1] + bbox[3]) / 2.0,
        center_alt=sum(alt_values) / len(alt_values),
        anchor_ecef=(origin[0], origin[1], origin[2]),
        anchor_lng=anchor_lon[0],
        anchor_lat=anchor_lat[0],
        anchor_alt=anchor_alt[0],
        warnings=tuple(warnings),
    )


def apply_origin_override(
    tileset: dict[str, Any],
    *,
    lng: float,
    lat: float,
    alt: float,
) -> dict[str, Any]:
    """把根节点 transform 的平移列替换为 (lng, lat, alt) 的 ECEF 坐标。

    只改平移、不改 ENU 旋转基，等价于整体平移数据集到指定原点；返回覆盖信息。
    """

    root = tileset.get("root")
    if not isinstance(root, dict):
        raise HandlerError("输出 tileset.json 缺少 root 节点，无法应用定位覆盖")
    transform = _root_transform(root, required=True)
    assert transform is not None  # required=True 时必不为 None
    ecef = ecef_from_geographic(lng, lat, alt)
    transform[12], transform[13], transform[14] = ecef
    root["transform"] = transform
    return {
        "method": "root-transform-translation",
        "lng": float(lng),
        "lat": float(lat),
        "alt": float(alt),
        "ecef": [ecef[0], ecef[1], ecef[2]],
    }


def metadata_anchor_altitude(metadata: OsgbMetadata, srid: int) -> float:
    """计算 metadata SRSOrigin 对应点的椭球高（用于未提供 alt 时沿用原高程）。"""

    pyproj = _load_pyproj()
    try:
        _, _, height = pyproj.Transformer.from_crs(
            f"EPSG:{srid}", "EPSG:4979", always_xy=True
        ).transform(metadata.origin[0], metadata.origin[1], metadata.origin[2])
        value = float(height)
        if math.isfinite(value):
            return value
    except Exception:
        pass
    return float(metadata.origin[2])


@dataclass(frozen=True, slots=True)
class TilesetStats:
    """tileset 树结构统计。"""

    node_count: int
    content_count: int
    leaf_count: int
    max_depth: int
    uris: tuple[str, ...]


def inspect_tileset_structure(tileset: Mapping[str, Any]) -> TilesetStats:
    """遍历 tileset 树，统计节点/内容数量并收集所有 content.uri。"""

    root = tileset.get("root")
    if not isinstance(root, Mapping):
        raise HandlerError("输出 tileset.json 缺少 root 节点")
    stack: list[tuple[Any, int]] = [(root, 1)]
    node_count = 0
    content_count = 0
    leaf_count = 0
    max_depth = 0
    uris: list[str] = []
    while stack:
        node, depth = stack.pop()
        if not isinstance(node, Mapping):
            raise HandlerError("tileset.json 的 children 中存在非对象节点")
        node_count += 1
        max_depth = max(max_depth, depth)
        content = node.get("content")
        if content is not None:
            if not isinstance(content, Mapping):
                raise HandlerError("tileset.json 节点的 content 必须是对象")
            uri = content.get("uri")
            if not isinstance(uri, str) or not uri.strip():
                raise HandlerError("tileset.json 节点的 content.uri 必须是非空字符串")
            uris.append(uri)
            content_count += 1
        children = node.get("children")
        if children is None:
            leaf_count += 1
            continue
        if not isinstance(children, list):
            raise HandlerError("tileset.json 节点的 children 必须是数组")
        stack.extend((child, depth + 1) for child in reversed(children))
    return TilesetStats(
        node_count=node_count,
        content_count=content_count,
        leaf_count=leaf_count,
        max_depth=max_depth,
        uris=tuple(uris),
    )


def verify_content_files(uris: Sequence[str], output_dir: Path) -> None:
    """校验 tileset 引用的内容 URI 为安全的相对路径且对应文件存在。"""

    root = output_dir.resolve()
    for uri in uris:
        if (
            uri.startswith("/")
            or "\\" in uri
            or ":" in uri
            or "://" in uri
            or any(part in ("", ".", "..") for part in uri.split("/"))
        ):
            raise HandlerError(f"tileset.json 包含非法内容 URI: {uri!r}")
        decoded = unquote(uri)
        if "\\" in decoded or any(part in ("", ".", "..") for part in decoded.split("/")):
            raise HandlerError(f"tileset.json 的内容 URI 解码后非法: {uri!r}")
        candidate = (root / Path(*decoded.split("/"))).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            raise HandlerError(f"tileset.json 引用的瓦片文件不存在: {uri}")


def _parse_node_summary(stdout: str) -> dict[str, Any]:
    """解析 Node 包装器 stdout 最后一行 JSON 摘要并校验必要字段。"""

    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    if not lines:
        raise HandlerError("OSGB 转换器未返回结果摘要（stdout 为空）")
    line = lines[-1]
    try:
        payload = json.loads(line)
    except ValueError as exc:
        raise HandlerError(f"OSGB 转换器结果摘要不是合法 JSON: {line[:200]!r}") from exc
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise HandlerError("OSGB 转换器结果摘要缺少 ok=true")
    if payload.get("tilesetPath") != TILESET_FILE_NAME:
        raise HandlerError(f"OSGB 转换器返回了非预期的 tilesetPath: {payload.get('tilesetPath')!r}")
    return payload


def _safe_non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _remove_previous_outputs(output_dir: Path) -> None:
    """清理上次尝试遗留的本算子产物（仅 tiles/、tileset.json、task-meta.json）。"""

    tiles_dir = output_dir / TILES_DIR_NAME
    if tiles_dir.is_symlink():
        raise HandlerError("输出目录内的 tiles 是符号链接，拒绝覆盖")
    if tiles_dir.exists():
        try:
            shutil.rmtree(tiles_dir)
        except OSError as exc:
            raise HandlerError(f"清理旧的 tiles 目录失败: {exc}") from exc
    for name in (TILESET_FILE_NAME, _TASK_META_FILE_NAME):
        target = output_dir / name
        if target.is_symlink():
            raise HandlerError(f"输出目录内的 {name} 是符号链接，拒绝覆盖")
        if target.exists():
            if not target.is_file():
                raise HandlerError(f"输出目录内的 {name} 不是普通文件，无法覆盖")
            try:
                target.unlink()
            except OSError as exc:
                raise HandlerError(f"清理旧的 {name} 失败: {exc}") from exc


def _best_effort_cleanup(output_dir: Path, tb: ToolboxJob) -> None:
    try:
        _remove_previous_outputs(output_dir)
    except Exception as exc:  # pragma: no cover - 清理失败只记录，不覆盖原始错误
        _LOGGER.warning("toolbox.osgb.cleanup_failed", jobId=tb.job_id, error=str(exc)[:200])


def _count_output_files(output_dir: Path) -> tuple[int, int]:
    """统计输出目录内当前普通文件数与 b3dm 数（用于摘要，不含 task-meta.json）。"""

    file_count = 0
    b3dm_count = 0
    for path in output_dir.rglob("*"):
        if not path.is_file() or path.name == _TASK_META_FILE_NAME:
            continue
        file_count += 1
        if path.suffix.lower() == ".b3dm":
            b3dm_count += 1
    return file_count, b3dm_count


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------


class ToolboxOsgb3DTilesHandler(JobHandler):
    """OSGB 倾斜摄影转 3D Tiles（b3dm）算子。"""

    job_type = "toolbox_osgb_3dtiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """执行 OSGB 转换、校验产物并返回注册/更新结果。"""

        tb = resolve_toolbox_job(ctx)
        options = parse_osgb_options(tb.tool_params)
        if options.draco:
            raise HandlerError(
                "当前 OSGB 转换链无法生成 Draco 压缩（@haot/osgb-converter 固定输出 "
                "b3dm 内嵌未压缩 GLB）；请设置 draco=false 后重试，"
                "或在转换完成后使用 toolbox_3dtiles_process 的 compress 能力"
            )
        warnings, degraded = option_degradations(options)

        ctx.report_progress(8)
        roots = expand_toolbox_inputs(ctx, tb)
        ctx.report_progress(12)
        dataset_root, metadata = resolve_osgb_dataset(roots)
        plan = plan_osgb_source(metadata, options.source_srid)
        warnings.extend(plan.warnings)
        degraded.update(plan.degraded)
        expected_srs = f"EPSG:{plan.declared_srid}"
        _LOGGER.info(
            "toolbox.osgb.dataset_resolved",
            jobId=tb.job_id,
            datasetRoot=dataset_root.name,
            declaredSrs=expected_srs,
            injectSrs=plan.inject_srs,
        )

        output_dir = tb.output_dir
        _remove_previous_outputs(output_dir)
        args = ["--input", str(dataset_root), "--output", str(output_dir)]
        if plan.inject_srs is not None:
            args.extend(["--inject-srs", str(plan.inject_srs)])
        ctx.check_cancelled()
        ctx.report_progress(20)

        try:
            node_result = run_toolbox_node(ctx, OSGB_SCRIPT_NAME, args)
            ctx.report_progress(65)
            node_summary = _parse_node_summary(node_result.stdout)
            georeference = node_summary.get("georeference")
            node_srs = georeference.get("sourceCrs") if isinstance(georeference, Mapping) else None
            if isinstance(node_srs, str) and node_srs.strip().upper() != expected_srs.upper():
                raise HandlerError(
                    f"OSGB 转换器返回的坐标系 {node_srs} 与 metadata/参数确定的 "
                    f"{expected_srs} 不一致"
                )

            tileset_path = output_dir / TILESET_FILE_NAME
            if tileset_path.is_symlink() or not tileset_path.is_file():
                raise HandlerError("OSGB 转换器未生成 tileset.json")
            try:
                tileset = json.loads(tileset_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise HandlerError(f"读取输出 tileset.json 失败: {exc}") from exc
            if not isinstance(tileset, dict):
                raise HandlerError("输出 tileset.json 顶层必须是 JSON 对象")
            root = tileset.get("root")
            if not isinstance(root, dict):
                raise HandlerError("输出 tileset.json 缺少 root 对象节点")

            override_info: dict[str, Any] | None = None
            if options.lng is not None and options.lat is not None:
                alt_value = options.alt
                alt_source = "param"
                if alt_value is None:
                    alt_value = metadata_anchor_altitude(metadata, plan.declared_srid)
                    alt_source = "metadata-anchor"
                    warnings.append(
                        f"未提供 alt，已沿用原数据原点椭球高 {alt_value:.3f} m 作为覆盖后的高程"
                    )
                override_info = apply_origin_override(
                    tileset, lng=options.lng, lat=options.lat, alt=alt_value
                )
                override_info["altSource"] = alt_source
                try:
                    tileset_path.write_text(
                        json.dumps(tileset, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
                except OSError as exc:
                    raise HandlerError(f"写入覆盖定位后的 tileset.json 失败: {exc}") from exc
                _LOGGER.info(
                    "toolbox.osgb.origin_overridden",
                    jobId=tb.job_id,
                    lng=options.lng,
                    lat=options.lat,
                    alt=alt_value,
                )

            bounds = compute_tileset_bounds(tileset)
            warnings.extend(bounds.warnings)
            stats = inspect_tileset_structure(tileset)
            verify_content_files(stats.uris, output_dir)
            output_file_count, b3dm_count = _count_output_files(output_dir)
            asset = tileset.get("asset")
            asset_version = (
                str(asset.get("version"))
                if isinstance(asset, Mapping) and asset.get("version")
                else None
            )

            summary: dict[str, Any] = {
                "format": "3dtiles",
                "contentFormat": "b3dm",
                "tilesetPath": TILESET_FILE_NAME,
                "assetVersion": asset_version,
                "tileCount": stats.content_count,
                "nodeCount": stats.node_count,
                "leafTileCount": stats.leaf_count,
                "maxDepth": stats.max_depth,
                "b3dmCount": b3dm_count,
                "outputFileCount": output_file_count,
                "resources": _safe_non_negative_int(node_summary.get("resources")),
                "geometries": _safe_non_negative_int(node_summary.get("geometries")),
                "vertices": _safe_non_negative_int(node_summary.get("vertices")),
                "convertedBytes": _safe_non_negative_int(node_summary.get("outputBytes")),
                "sourceCrs": expected_srs,
                "targetCrs": f"EPSG:{TARGET_EPSG}",
                "heightReference": "assumed-ellipsoidal",
                "anchor": {
                    "lng": bounds.anchor_lng,
                    "lat": bounds.anchor_lat,
                    "alt": bounds.anchor_alt,
                },
                "anchorEcef": list(bounds.anchor_ecef),
                "originOverride": override_info,
                "draco": False,
                "textureFormat": "original",
                "rebuildTopLod": True,
                "maxConcurrency": 1,
                "requested": {
                    "draco": options.draco,
                    "textureFormat": options.texture_format,
                    "rebuildTopLod": options.rebuild_top_lod,
                    "maxConcurrency": options.max_concurrency,
                    "lng": options.lng,
                    "lat": options.lat,
                    "alt": options.alt,
                    "sourceSrid": options.source_srid,
                },
                "degraded": degraded,
                "metadata": {
                    "metadataFile": METADATA_FILE_NAME,
                    "declaredSrs": expected_srs,
                    "srsInjected": plan.inject_srs is not None,
                    "srsOrigin": list(metadata.origin),
                },
            }
            ctx.report_progress(84)
            ctx.check_cancelled()
            return finalize_toolbox_job(
                ctx,
                tb,
                summary=summary,
                bbox=bounds.bbox,
                srid=WGS84_EPSG,
                center=(bounds.center_lng, bounds.center_lat, bounds.center_alt),
                warnings=list(dict.fromkeys(warnings)),
                primary_file=TILESET_FILE_NAME,
            )
        except BaseException:
            _best_effort_cleanup(output_dir, tb)
            raise


__all__ = [
    "CGCS2000_EPSG",
    "DEFAULT_MAX_CONCURRENCY",
    "DEFAULT_TEXTURE_FORMAT",
    "OSGB_SCRIPT_NAME",
    "TEXTURE_FORMATS",
    "OsgbMetadata",
    "OsgbOptions",
    "OsgbSourcePlan",
    "TilesetBounds",
    "TilesetStats",
    "ToolboxOsgb3DTilesHandler",
    "apply_origin_override",
    "compute_tileset_bounds",
    "ecef_from_geographic",
    "ecef_to_geographic",
    "inspect_osgb_metadata",
    "inspect_tileset_structure",
    "metadata_anchor_altitude",
    "option_degradations",
    "parse_osgb_metadata_text",
    "parse_osgb_options",
    "plan_osgb_source",
    "resolve_osgb_dataset",
    "verify_content_files",
]
