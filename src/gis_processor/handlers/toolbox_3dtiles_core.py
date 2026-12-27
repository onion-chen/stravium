"""后处理算子纯逻辑：3D Tiles 根变换、合并与 1.1 升级（Python 兜底实现）。

``toolbox_3dtiles_transform`` 与 ``toolbox_3dtiles_process`` 共用本模块。所有函数
只操作任务工作目录内的本地文件，不访问对象存储/数据库，也不启动子进程；
``compress`` 等需要 Node 工具链的能力由 handler 负责调度，本模块不涉及。

矩阵与坐标约定
==============

- 3D Tiles ``transform`` 为列主序 16 浮点 4x4 矩阵，对列向量作用；平移在第
  12/13/14 个元素。
- 局部 ENU 坐标系：+X 东、+Y 北、+Z 上；绝对定位基矩阵采用
  ``model3d.enu_to_ecef_transform(lng, lat, alt)``（ECEF，米）。
- 局部变换 ``M = T(offset) * Rz(heading) * Rx(pitch) * Ry(roll) * S(scale)``：
  先缩放、再依次绕局部 +Y（roll/翻滚）、+X（pitch/俯仰）、+Z（heading/航向）
  右手旋转，最后按父系（锚点 ENU 或已有根矩阵的父系）平移 ``offsetX/Y/Z``。
  角度单位均为度。
- ``mode=absolute``：忽略已有 ``root.transform``，``root.transform = base * M``；
  ``base`` 在给出 ``lng/lat`` 时为 ENU→ECEF 矩阵，否则为单位阵。
- ``mode=offset``：``root.transform = E * M``（``E`` 为已有根矩阵，缺失按单位阵）。
  若同时给出 ``lng/lat/alt``，先把 ``E`` 的平移列清零再以 ENU→ECEF 矩阵左乘
  （即"重新锚定到指定经纬高、保留原旋转缩放"），然后右乘 ``M``；根矩阵缺失时
  等价于以该 ENU 矩阵为基矩阵。
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError
from gis_processor.handlers.model3d import (
    ecef_to_geodetic,
    enu_to_ecef_transform,
    locate_root_tileset,
    parse_bounding_volume,
    validate_tileset_document,
)
from gis_processor.handlers.toolbox_tiles_common import (
    coerce_finite_float,
    compose_local_matrix,
    copy_package_tree,
    is_finite_number,
    is_missing_param,
    lookup_param,
    mat4_identity,
    mat4_multiply,
    mat4_scale_factor,
    mat4_transform_point,
    parse_matrix16,
    read_bounded_json,
    tree_stats,
    write_json_file,
)

MAX_TILESET_BYTES = 32 * 1024 * 1024
TILESET_NAME = "tileset.json"
DEFAULT_ASSET_VERSION = "1.0"
_DEFAULT_REGION_MARGIN_DEG = 0.001
_DEFAULT_HEIGHT_MARGIN_M = 100.0
_LEGACY_EXTENSIONS = ("3DTILES_content_gltf", "3DTILES_implicit_tiling")
_LEGACY_CONTENT_SUFFIXES = (".b3dm", ".i3dm", ".pnts", ".cmpt")


# ---------------------------------------------------------------------------
# 输入包定位与 tileset 读取
# ---------------------------------------------------------------------------


def resolve_package_source(path: Path) -> tuple[Path, Path]:
    """定位一个输入对应的 ``(包根目录, tileset 入口文件)``。

    - 目录：按 ``model3d.locate_root_tileset`` 找最浅层唯一 ``tileset.json``，
      包根目录即该文件所在目录（兼容 ZIP 解包后的单层/多层包裹目录）。
    - ``.json`` 文件：视为 tileset 入口（文件名可不为 ``tileset.json``），
      包根目录为其所在目录。
    - 其它文件/符号链接/不存在路径均报错。
    """

    candidate = Path(path)
    if candidate.is_symlink():
        raise HandlerError(f"3D Tiles 输入不允许符号链接: {candidate.name}")
    if candidate.is_dir():
        entry = locate_root_tileset(candidate)
        return entry.parent.resolve(), entry.resolve()
    if candidate.is_file():
        if candidate.suffix.lower() != ".json":
            raise HandlerError(
                f"3D Tiles 输入仅支持 .json 入口、目录或 ZIP 包，收到 {candidate.name!r}"
            )
        return candidate.parent.resolve(), candidate.resolve()
    raise HandlerError(f"3D Tiles 输入路径不存在: {candidate.name}")


def load_tileset_payload(entry: Path) -> dict[str, Any]:
    """受限读取 tileset JSON 并确认顶层为对象。"""

    payload = read_bounded_json(
        entry, max_bytes=MAX_TILESET_BYTES, label=f"{entry.name}（tileset）"
    )
    if not isinstance(payload, dict):
        raise HandlerError(f"{entry.name} 顶层必须是 JSON 对象")
    return payload


def _ensure_asset(payload: dict[str, Any]) -> list[str]:
    warnings: list[str] = []
    asset = payload.get("asset")
    if asset is None:
        payload["asset"] = {"version": DEFAULT_ASSET_VERSION}
        warnings.append(f"tileset 缺少 asset，已补为 version={DEFAULT_ASSET_VERSION}")
    elif not isinstance(asset, Mapping):
        raise HandlerError("tileset.json 的 asset 必须是对象")
    else:
        version = asset.get("version")
        if not isinstance(version, str) or not version.strip():
            asset["version"] = DEFAULT_ASSET_VERSION
            warnings.append(f"tileset 的 asset.version 缺失，已补为 {DEFAULT_ASSET_VERSION}")
    return warnings


# ---------------------------------------------------------------------------
# 根变换参数、矩阵与 tileset 改写
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TransformParams:
    """``toolbox_3dtiles_transform`` 的已校验参数。"""

    mode: str
    lng: float | None
    lat: float | None
    alt: float
    offset: tuple[float, float, float]
    heading: float
    pitch: float
    roll: float
    scale: float


def _finite_param(params: Mapping[str, Any], key: str, default: float) -> float:
    """读取数值参数（camelCase/snake_case、数值字符串兼容；缺失或空串取默认值）。"""

    raw = lookup_param(params, key)
    if is_missing_param(raw):
        return float(default)
    return coerce_finite_float(raw, label=key)


def parse_transform_params(params: Mapping[str, Any]) -> TransformParams:
    """校验 ``toolbox_3dtiles_transform`` 参数并返回 :class:`TransformParams`。

    兼容 camelCase 主键与 snake_case 别名（``offsetX``/``offset_x`` 等）及数值/布尔
    字符串写法；未知键忽略。
    """

    if not isinstance(params, Mapping):
        raise HandlerError("任务参数必须是 JSON 对象")
    raw_mode = lookup_param(params, "mode")
    if is_missing_param(raw_mode):
        raw_mode = "offset"
    if not isinstance(raw_mode, str) or raw_mode.strip().lower() not in ("offset", "absolute"):
        raise HandlerError(f"mode 仅支持 offset / absolute，收到 {raw_mode!r}")
    mode = raw_mode.strip().lower()

    lng_raw = lookup_param(params, "lng")
    lat_raw = lookup_param(params, "lat")
    lng_missing = is_missing_param(lng_raw)
    lat_missing = is_missing_param(lat_raw)
    if lng_missing != lat_missing:
        raise HandlerError("lng 与 lat 必须同时提供或同时省略")
    alt_raw = lookup_param(params, "alt")
    if lng_missing:
        if not is_missing_param(alt_raw):
            raise HandlerError("alt 只能与 lng/lat 一起提供")
        lng: float | None = None
        lat: float | None = None
        alt = 0.0
    else:
        lng = coerce_finite_float(lng_raw, label="lng")
        lat = coerce_finite_float(lat_raw, label="lat")
        if not -180.0 <= lng <= 180.0:
            raise HandlerError(f"lng 超出 [-180, 180]: {lng}")
        if not -90.0 <= lat <= 90.0:
            raise HandlerError(f"lat 超出 [-90, 90]: {lat}")
        alt = 0.0 if is_missing_param(alt_raw) else coerce_finite_float(alt_raw, label="alt")

    offset = (
        _finite_param(params, "offsetX", 0.0),
        _finite_param(params, "offsetY", 0.0),
        _finite_param(params, "offsetZ", 0.0),
    )
    heading = _finite_param(params, "heading", 0.0)
    pitch = _finite_param(params, "pitch", 0.0)
    roll = _finite_param(params, "roll", 0.0)
    scale = _finite_param(params, "scale", 1.0)
    if scale <= 0.0:
        raise HandlerError(f"scale 必须大于 0，收到 {scale}")
    return TransformParams(
        mode=mode,
        lng=lng,
        lat=lat,
        alt=alt,
        offset=offset,
        heading=heading,
        pitch=pitch,
        roll=roll,
        scale=scale,
    )


def compute_root_transform(params: TransformParams, existing: Any) -> list[float]:
    """按 :class:`TransformParams` 与已有 ``root.transform`` 计算新根矩阵。"""

    local = compose_local_matrix(
        offset=params.offset,
        heading=params.heading,
        pitch=params.pitch,
        roll=params.roll,
        scale=params.scale,
    )
    enu: list[float] | None = None
    if params.lng is not None and params.lat is not None:
        enu = enu_to_ecef_transform(params.lng, params.lat, params.alt)

    if params.mode == "absolute":
        base = enu if enu is not None else mat4_identity()
        return mat4_multiply(base, local)

    current = mat4_identity() if existing is None else parse_matrix16(existing)
    if enu is not None:
        # 重新锚定：保留原旋转/缩放部分，平移替换为指定经纬高的 ENU→ECEF 平移。
        rebased = list(current)
        rebased[12] = 0.0
        rebased[13] = 0.0
        rebased[14] = 0.0
        current = mat4_multiply(enu, rebased)
    return mat4_multiply(current, local)


def _default_root(params: TransformParams) -> tuple[dict[str, Any], list[str]]:
    lng = params.lng if params.lng is not None else 0.0
    lat = params.lat if params.lat is not None else 0.0
    alt = params.alt if params.lng is not None else 0.0
    margin = _DEFAULT_REGION_MARGIN_DEG
    west = max(-180.0, lng - margin)
    east = min(180.0, lng + margin)
    south = max(-90.0, lat - margin)
    north = min(90.0, lat + margin)
    region = [
        math.radians(west),
        math.radians(south),
        math.radians(east),
        math.radians(north),
        alt - _DEFAULT_HEIGHT_MARGIN_M,
        alt + _DEFAULT_HEIGHT_MARGIN_M,
    ]
    root: dict[str, Any] = {
        "boundingVolume": {"region": region},
        "geometricError": 0.0,
    }
    return root, ["tileset.json 缺少 root（或 root 为空），已按定位参数（缺省 0,0,0）生成空根节点"]


def transform_tileset_payload(
    payload: Mapping[str, Any], params: TransformParams
) -> tuple[dict[str, Any], list[str]]:
    """返回改写 ``root.transform`` 后的 tileset 副本与 warnings。

    - 保留 ``asset``（缺失补 ``version=1.0``）及其它顶层字段。
    - root 缺失时按定位参数补一个空根节点（region 为锚点附近 ±0.001°、高度
      ±100 m），便于对仅含 ``asset`` 的占位 tileset 做绝对定位。
    - 校验结构/内容 URI（仅允许包内相对路径）；随后写入新矩阵并再次校验。
    """

    result = copy.deepcopy(dict(payload))
    warnings = _ensure_asset(result)
    root = result.get("root")
    if root is None:
        root, extra = _default_root(params)
        result["root"] = root
        warnings.extend(extra)
    elif not isinstance(root, Mapping):
        raise HandlerError("tileset.json 的 root 必须是对象")
    existing = root.get("transform")
    matrix = compute_root_transform(params, existing)
    root["transform"] = matrix
    validate_tileset_document(result)
    return result, warnings


# ---------------------------------------------------------------------------
# 包围体解析与高度范围
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BoundsExtent:
    """从根节点解析出的 WGS84 bbox 与近似高度范围（米）。"""

    bbox: tuple[float, float, float, float]
    min_height: float
    max_height: float


def _sequence_of_numbers(value: Any, length: int) -> list[float] | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != length:
        return None
    numbers: list[float] = []
    for item in value:
        if not is_finite_number(item):
            return None
        numbers.append(float(item))
    return numbers


def describe_root_bounds(
    root: Mapping[str, Any],
) -> tuple[BoundsExtent | None, list[str]]:
    """解析根节点 ``boundingVolume``（应用 ``root.transform``）为 bbox 与高度范围。

    复用 ``model3d.parse_bounding_volume`` 的 WGS84 bbox 换算；高度范围按
    region 直接取值、sphere 取中心高程 ± 半径×缩放、box 取 8 个变换后角点。
    """

    info = parse_bounding_volume(root)
    warnings = list(info.warnings)
    if info.bbox is None:
        return None, warnings
    bounding = root.get("boundingVolume")
    if not isinstance(bounding, Mapping):
        return None, warnings
    raw_transform = root.get("transform")
    try:
        matrix = mat4_identity() if raw_transform is None else parse_matrix16(raw_transform)
    except HandlerError as exc:
        warnings.append(f"root.transform 无法解析：{exc}")
        return None, warnings

    min_height: float | None = None
    max_height: float | None = None
    if "region" in bounding:
        region = _sequence_of_numbers(bounding.get("region"), 6)
        if region is not None:
            min_height, max_height = region[4], region[5]
    elif "sphere" in bounding:
        sphere = _sequence_of_numbers(bounding.get("sphere"), 4)
        if sphere is not None and info.center_alt is not None:
            radius = sphere[3] * mat4_scale_factor(matrix)
            if radius < 0.0:
                radius = -radius
            min_height = info.center_alt - radius
            max_height = info.center_alt + radius
    elif "box" in bounding:
        box = _sequence_of_numbers(bounding.get("box"), 12)
        if box is not None:
            heights: list[float] = []
            cx, cy, cz = box[0], box[1], box[2]
            axes = (box[3:6], box[6:9], box[9:12])
            for sx in (-1.0, 1.0):
                for sy in (-1.0, 1.0):
                    for sz in (-1.0, 1.0):
                        px = cx + sx * axes[0][0] + sy * axes[1][0] + sz * axes[2][0]
                        py = cy + sx * axes[0][1] + sy * axes[1][1] + sz * axes[2][1]
                        pz = cz + sx * axes[0][2] + sy * axes[1][2] + sz * axes[2][2]
                        wx, wy, wz = mat4_transform_point(matrix, px, py, pz)
                        geo = ecef_to_geodetic(wx, wy, wz)
                        if geo is not None:
                            heights.append(geo[2])
            if heights:
                min_height, max_height = min(heights), max(heights)

    if min_height is None or max_height is None:
        if info.center_alt is None:
            warnings.append("无法估算 root.boundingVolume 的高度范围")
            return None, warnings
        min_height = max_height = info.center_alt
    return BoundsExtent(bbox=info.bbox, min_height=min_height, max_height=max_height), warnings


# ---------------------------------------------------------------------------
# 公共参数/输出工具
# ---------------------------------------------------------------------------


def parse_geometric_error(params: Mapping[str, Any]) -> float | None:
    """解析可选 ``geometricError``（必须为大于 0 的有限数值；兼容 snake_case）。"""

    raw = lookup_param(params, "geometricError")
    if is_missing_param(raw):
        return None
    message = f"geometricError 必须是大于 0 的有限数值，收到 {raw!r}"
    if isinstance(raw, str):
        try:
            value = float(raw.strip())
        except ValueError as exc:
            raise HandlerError(message) from exc
    elif isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise HandlerError(message)
    else:
        value = float(raw)
    if not math.isfinite(value) or value <= 0.0:
        raise HandlerError(message)
    return value


def patch_geometric_error(payload: dict[str, Any], value: float) -> None:
    """覆盖输出 tileset 的根 ``geometricError``（存在顶层字段时一并同步）。"""

    root = payload.get("root")
    if not isinstance(root, Mapping):
        raise HandlerError("处理结果缺少 root 对象，无法设置 geometricError")
    root["geometricError"] = float(value)
    if "geometricError" in payload:
        payload["geometricError"] = float(value)


def inspect_tileset_output(
    output_dir: Path, *, geometric_error: float | None = None
) -> tuple[dict[str, Any], BoundsExtent | None, list[str]]:
    """校验输出目录中的 ``tileset.json``，按需覆盖 ``geometricError`` 并解析 bbox。"""

    entry = output_dir / TILESET_NAME
    if entry.is_symlink():
        raise HandlerError("输出 tileset.json 不允许符号链接")
    payload = load_tileset_payload(entry)
    validate_tileset_document(payload)
    if geometric_error is not None:
        patch_geometric_error(payload, geometric_error)
        write_json_file(entry, payload)
    root = payload.get("root")
    if not isinstance(root, Mapping):
        raise HandlerError("输出 tileset.json 缺少 root 对象")
    extent, warnings = describe_root_bounds(root)
    return payload, extent, warnings


def _ensure_empty_output_dir(output_dir: Path, *, action: str) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        existing = next(output_dir.iterdir(), None)
    except OSError as exc:
        raise HandlerError(f"检查 {action} 输出目录失败: {exc}") from exc
    if existing is not None:
        raise HandlerError(f"{action} 输出目录必须为空，但已存在 {existing.name}")


# ---------------------------------------------------------------------------
# merge（Python 基础实现）
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class MergeResult:
    """一次多包合并的结果摘要。"""

    asset_version: str
    geometric_error: float
    input_count: int
    child_count: int
    file_count: int
    total_bytes: int
    bbox: tuple[float, float, float, float] | None
    min_height: float | None
    max_height: float | None
    warnings: list[str] = field(default_factory=list)
    extensions_used: list[str] = field(default_factory=list)
    extensions_required: list[str] = field(default_factory=list)


def _version_key(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for token in version.split("."):
        match = re.match(r"\s*(\d+)", token)
        parts.append(int(match.group(1)) if match else 0)
    return tuple(parts) or (0,)


def _payload_geometric_error(payload: Mapping[str, Any]) -> float:
    root = payload.get("root")
    raw = payload.get("geometricError")
    if raw is None and isinstance(root, Mapping):
        raw = root.get("geometricError")
    if raw is None:
        return 0.0
    if not is_finite_number(raw) or float(raw) < 0.0:
        raise HandlerError(f"tileset 的 geometricError 必须是非负有限数值，收到 {raw!r}")
    return float(raw)


def _prefix_tile_uris(tile: Any, prefix: str) -> None:
    """把输入根 tile 树内的内容/子树 URI 前缀化（输入包整体搬到 ``prefix`` 下）。"""

    if not isinstance(tile, dict):
        return
    content = tile.get("content")
    if isinstance(content, dict):
        for key in ("uri", "url"):
            value = content.get(key)
            if isinstance(value, str) and value:
                content[key] = f"{prefix}{value}"
    implicit = tile.get("implicitTiling")
    if isinstance(implicit, dict):
        subtrees = implicit.get("subtrees")
        if isinstance(subtrees, dict):
            uri = subtrees.get("uri")
            if isinstance(uri, str) and uri:
                subtrees["uri"] = f"{prefix}{uri}"
    children = tile.get("children")
    if isinstance(children, list):
        for child in children:
            _prefix_tile_uris(child, prefix)


def _collect_extensions(payload: Mapping[str, Any], key: str) -> list[str]:
    raw = payload.get(key)
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, str) and item]


def _asset_version(payload: Mapping[str, Any]) -> str | None:
    asset = payload.get("asset")
    if isinstance(asset, Mapping):
        version = asset.get("version")
        if isinstance(version, str) and version.strip():
            return version.strip()
    return None


def merge_packages(
    sources: Sequence[Path],
    output_dir: Path,
    *,
    max_files: int | None = None,
    max_bytes: int | None = None,
    geometric_error: float | None = None,
) -> MergeResult:
    """把多个 3D Tiles 包合并为单入口 ``tileset.json``（Python 基础实现）。

    布局：每个输入包完整复制到 ``output_dir/input_{序号:03d}/``；合并入口的
    ``root`` 为 ``refine=ADD`` 的容器节点，``children`` 为各输入的根 tile（深拷贝，
    内容/隐式瓦片子树的相对 URI 加 ``input_xxx/`` 前缀，保留各自 ``transform``）。
    根 ``boundingVolume`` 取各输入根包围体换算 WGS84 后的并集 region；根
    ``geometricError`` 取各输入根误差最大值（可用参数覆盖）。

    限制：仅改写根 tileset 的 tile 树；输入若通过外部 tileset 引用更深层
    tileset，其相对 URI 前缀化后仍可解析，但外部文件自身保持原版本。
    """

    if not sources:
        raise HandlerError("merge 至少需要一个输入 3D Tiles 包")
    _ensure_empty_output_dir(output_dir, action="merge")

    prepared: list[tuple[Path, Path, dict[str, Any], str | None]] = []
    for raw in sources:
        package_root, entry = resolve_package_source(Path(raw))
        payload = load_tileset_payload(entry)
        validate_tileset_document(payload)
        prepared.append((package_root, entry, payload, _asset_version(payload)))

    warnings: list[str] = []
    children: list[dict[str, Any]] = []
    extents: list[BoundsExtent] = []
    versions: list[str] = []
    root_errors: list[float] = []
    used: list[str] = []
    required: list[str] = []
    total_files = 0
    total_bytes = 0

    for index, (package_root, entry, payload, version) in enumerate(prepared):
        prefix = f"input_{index:03d}/"
        target = output_dir / f"input_{index:03d}"
        exclude = [entry] if entry.name != TILESET_NAME else []
        budget_files = None if max_files is None else max_files - total_files - 1
        if budget_files is not None and budget_files < 0:
            raise HandlerError(f"merge 输出文件数超过上限 {max_files}")
        budget_bytes = None if max_bytes is None else max_bytes - total_bytes
        if budget_bytes is not None and budget_bytes < 0:
            raise HandlerError(f"merge 输出总大小超过上限 {max_bytes} 字节")
        try:
            copied = copy_package_tree(
                package_root,
                target,
                exclude=exclude,
                max_files=budget_files,
                max_bytes=budget_bytes,
                label=f"merge 输入 #{index + 1}",
            )
        except HandlerError as exc:
            raise HandlerError(f"复制第 {index + 1} 个输入 3D Tiles 包失败: {exc}") from exc
        total_files += copied.file_count
        total_bytes += copied.total_bytes

        root = copy.deepcopy(payload["root"])
        _prefix_tile_uris(root, prefix)
        error = _payload_geometric_error(payload)
        root["geometricError"] = error
        root_errors.append(error)
        extent, ext_warnings = describe_root_bounds(root)
        if extent is None:
            raise HandlerError(
                f"第 {index + 1} 个输入的 root.boundingVolume 无法解析为 WGS84 包围体，"
                "无法计算合并后的根包围体"
            )
        warnings.extend(f"输入 #{index + 1}: {item}" for item in ext_warnings)
        extents.append(extent)
        children.append(root)
        if version is not None:
            versions.append(version)
        for item in _collect_extensions(payload, "extensionsUsed"):
            if item not in used:
                used.append(item)
        for item in _collect_extensions(payload, "extensionsRequired"):
            if item not in required:
                required.append(item)

    merged_version = max(versions, key=_version_key) if versions else DEFAULT_ASSET_VERSION
    merged_error = (
        float(geometric_error) if geometric_error is not None else max(root_errors, default=0.0)
    )
    west = min(item.bbox[0] for item in extents)
    south = min(item.bbox[1] for item in extents)
    east = max(item.bbox[2] for item in extents)
    north = max(item.bbox[3] for item in extents)
    min_height = min(item.min_height for item in extents)
    max_height = max(item.max_height for item in extents)
    region = [
        math.radians(west),
        math.radians(south),
        math.radians(east),
        math.radians(north),
        min_height,
        max_height,
    ]
    merged: dict[str, Any] = {
        "asset": {"version": merged_version},
        "geometricError": merged_error,
        "root": {
            "boundingVolume": {"region": region},
            "geometricError": merged_error,
            "refine": "ADD",
            "children": children,
        },
    }
    if used:
        merged["extensionsUsed"] = sorted(used)
    if required:
        merged["extensionsRequired"] = sorted(required)
    try:
        validate_tileset_document(merged)
    except HandlerError as exc:
        raise HandlerError(f"合并结果未通过 3D Tiles 结构校验: {exc}") from exc

    entry_path = output_dir / TILESET_NAME
    write_json_file(entry_path, merged)
    total_files += 1
    total_bytes += entry_path.stat().st_size
    if max_files is not None and total_files > max_files:
        raise HandlerError(f"merge 输出文件数 {total_files} 超过上限 {max_files}")
    if max_bytes is not None and total_bytes > max_bytes:
        raise HandlerError(f"merge 输出总大小 {total_bytes} 字节超过上限 {max_bytes}")

    if merged_version != "1.1" and any(item != merged_version for item in versions):
        warnings.append(
            f"合并输入版本不一致（{', '.join(sorted(set(versions)))}），输出采用最高版本 "
            f"asset.version={merged_version}"
        )
    return MergeResult(
        asset_version=merged_version,
        geometric_error=merged_error,
        input_count=len(prepared),
        child_count=len(children),
        file_count=total_files,
        total_bytes=total_bytes,
        bbox=(west, south, east, north),
        min_height=min_height,
        max_height=max_height,
        warnings=warnings,
        extensions_used=sorted(used),
        extensions_required=sorted(required),
    )


# ---------------------------------------------------------------------------
# upgrade_1_1（Python 基础实现）
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class UpgradeResult:
    """一次 1.1 升级的结果摘要。"""

    previous_version: str | None
    asset_version: str
    geometric_error: float
    file_count: int
    total_bytes: int
    bbox: tuple[float, float, float, float] | None
    warnings: list[str] = field(default_factory=list)
    url_renamed: int = 0
    url_removed: int = 0
    legacy_content_count: int = 0
    external_tileset_count: int = 0
    removed_extensions: list[str] = field(default_factory=list)


def _upgrade_tile(tile: Any, stats: dict[str, Any], warnings: list[str]) -> None:
    if not isinstance(tile, dict):
        return
    content = tile.get("content")
    if isinstance(content, dict):
        if "url" in content:
            url = content.pop("url")
            if "uri" in content:
                if content.get("uri") != url:
                    warnings.append(
                        "content.url 与 content.uri 同时存在且不一致，已保留 content.uri"
                    )
                stats["urlRemoved"] += 1
            else:
                content["uri"] = url
                stats["urlRenamed"] += 1
        uri = content.get("uri")
        if isinstance(uri, str):
            lower = uri.lower().split("?", 1)[0].split("#", 1)[0]
            if lower.endswith(_LEGACY_CONTENT_SUFFIXES):
                stats["legacyContent"] += 1
            if lower.endswith(".json"):
                stats["externalTilesets"] += 1
    children = tile.get("children")
    if isinstance(children, list):
        for child in children:
            _upgrade_tile(child, stats, warnings)


def _strip_legacy_extensions(payload: dict[str, Any], stats: dict[str, Any]) -> None:
    removed: set[str] = set()
    for key in ("extensionsUsed", "extensionsRequired"):
        raw = payload.get(key)
        if not isinstance(raw, list):
            continue
        kept: list[Any] = []
        for item in raw:
            if isinstance(item, str) and item in _LEGACY_EXTENSIONS:
                removed.add(item)
            else:
                kept.append(item)
        if kept:
            payload[key] = kept
        else:
            payload.pop(key, None)
    stats["removedExtensions"] = sorted(removed)


def upgrade_payload_to_1_1(
    payload: Mapping[str, Any], *, geometric_error: float | None = None
) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
    """把 1.0 风格的 tileset 对象升级为 1.1 基础形态。

    - ``asset.version`` 设为 ``1.1``；
    - 所有 ``content.url`` 改名为 ``content.uri``（同时存在时保留 uri 并记 warning）；
    - 从 ``extensionsUsed`` / ``extensionsRequired`` 移除已并入 1.1 核心的
      ``3DTILES_content_gltf`` 与 ``3DTILES_implicit_tiling``；
    - 旧版 ``.b3dm/.i3dm/.pnts/.cmpt`` 内容与外部 tileset 引用不转换，记 warning
      提醒需用 ``3d-tiles-tools upgrade`` 完成完整升级。
    """

    result = copy.deepcopy(dict(payload))
    raw_asset = payload.get("asset")
    raw_version = raw_asset.get("version") if isinstance(raw_asset, Mapping) else None
    previous_version = raw_version if isinstance(raw_version, str) and raw_version.strip() else None
    warnings = _ensure_asset(result)
    asset = result["asset"]
    assert isinstance(asset, dict)  # _ensure_asset 已保证
    asset["version"] = "1.1"
    root_obj = result.get("root")
    if not isinstance(root_obj, dict):
        raise HandlerError("tileset.json 缺少 root 对象，无法升级到 1.1")
    stats: dict[str, Any] = {
        "urlRenamed": 0,
        "urlRemoved": 0,
        "legacyContent": 0,
        "externalTilesets": 0,
        "removedExtensions": [],
    }
    _upgrade_tile(root_obj, stats, warnings)
    _strip_legacy_extensions(result, stats)
    if geometric_error is not None:
        patch_geometric_error(result, geometric_error)
    if stats["legacyContent"]:
        warnings.append(
            f"存在 {stats['legacyContent']} 处旧版 b3dm/i3dm/pnts/cmpt 内容引用，"
            "Python 基础升级未将其转换为 glb；完整升级请使用 3d-tiles-tools upgrade"
        )
    if stats["externalTilesets"]:
        warnings.append(
            f"存在 {stats['externalTilesets']} 处外部 tileset 引用（*.json），"
            "Python 基础升级不会改写嵌套 tileset，仅升级根 tileset.json"
        )
    validate_tileset_document(result)
    stats["previousVersion"] = previous_version
    return result, warnings, stats


def upgrade_package(
    source: Path,
    output_dir: Path,
    *,
    max_files: int | None = None,
    max_bytes: int | None = None,
    geometric_error: float | None = None,
) -> UpgradeResult:
    """把一个 3D Tiles 包基础升级到 1.1 并写出到 ``output_dir``。"""

    package_root, entry = resolve_package_source(Path(source))
    payload = load_tileset_payload(entry)
    validate_tileset_document(payload)
    upgraded, warnings, stats = upgrade_payload_to_1_1(payload, geometric_error=geometric_error)
    _ensure_empty_output_dir(output_dir, action="upgrade_1_1")
    exclude = [entry] if entry.name != TILESET_NAME else []
    copy_package_tree(
        package_root,
        output_dir,
        exclude=exclude,
        max_files=max_files,
        max_bytes=max_bytes,
        label="upgrade_1_1 输出",
    )
    entry_path = output_dir / TILESET_NAME
    write_json_file(entry_path, upgraded)
    file_count, total_bytes = tree_stats(output_dir, label="upgrade_1_1 输出")
    if max_files is not None and file_count > max_files:
        raise HandlerError(f"upgrade_1_1 输出文件数 {file_count} 超过上限 {max_files}")
    if max_bytes is not None and total_bytes > max_bytes:
        raise HandlerError(f"upgrade_1_1 输出总大小 {total_bytes} 字节超过上限 {max_bytes}")
    root = upgraded.get("root")
    extent, ext_warnings = describe_root_bounds(root if isinstance(root, Mapping) else {})
    warnings.extend(ext_warnings)
    root_ge = root.get("geometricError") if isinstance(root, Mapping) else None
    return UpgradeResult(
        previous_version=stats["previousVersion"],
        asset_version="1.1",
        geometric_error=float(root_ge) if is_finite_number(root_ge) else 0.0,
        file_count=file_count,
        total_bytes=total_bytes,
        bbox=extent.bbox if extent is not None else None,
        warnings=warnings,
        url_renamed=int(stats["urlRenamed"]),
        url_removed=int(stats["urlRemoved"]),
        legacy_content_count=int(stats["legacyContent"]),
        external_tileset_count=int(stats["externalTilesets"]),
        removed_extensions=list(stats["removedExtensions"]),
    )


__all__ = [
    "DEFAULT_ASSET_VERSION",
    "MAX_TILESET_BYTES",
    "TILESET_NAME",
    "BoundsExtent",
    "MergeResult",
    "TransformParams",
    "UpgradeResult",
    "compute_root_transform",
    "describe_root_bounds",
    "inspect_tileset_output",
    "load_tileset_payload",
    "merge_packages",
    "parse_geometric_error",
    "parse_transform_params",
    "patch_geometric_error",
    "resolve_package_source",
    "transform_tileset_payload",
    "upgrade_package",
    "upgrade_payload_to_1_1",
]
