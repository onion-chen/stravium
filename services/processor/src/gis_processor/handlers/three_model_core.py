"""``ingest_three_model`` 的纯标准库模型检查工具。

本模块只读取并校验模型文件、统计几何信息，**不修改也不重写模型字节**：

- GLB/GLTF/OBJ 复用 :mod:`gis_processor.handlers.model_convert_core` 的解析器
  （应用 glTF 节点变换、按材质拆分图元、校验外部资源与压缩扩展）；
- FBX（ASCII 与二进制 7000–10000，含 7500+ 的 64 位偏移）、STL（ASCII/二进制）
  与 PLY（ASCII/二进制小端/大端）由本模块内的解析器处理。

统计口径（写入 ``meta_json``）：

- ``sourceFormat``：入口模型的实际格式（``glb``/``gltf``/``obj``/``fbx``/
  ``stl``/``ply``），与原始扩展名（含 ``.zip``）无关；
- ``bbox``：模型**局部三维坐标**下的轴对齐包围盒 ``{"min":[x,y,z],"max":[x,y,z]}``
  （不涉及地理坐标/投影）。GLB/GLTF 取场景节点变换后的世界坐标（仍在模型
  局部三维空间），OBJ 取顶点坐标，FBX 取控制点（Vertices）坐标，STL/PLY 取
  顶点坐标；不应用 FBX Model/Deformer 层变换；
- ``vertexCount``：GLB/GLTF 为图元顶点数（按需拆分后的渲染顶点数）；OBJ 为按
  材质/法线/纹理坐标拆分后的顶点数；FBX 为控制点（Vertices）数量；STL 为
  顶点记录数（``3 × 三角面数``，不合并重复坐标）；PLY 为 ``vertex`` 元素声明
  的顶点数；
- ``triangleCount``：三角面数；多边形按扇形三角化（FBX 的
  ``PolygonVertexIndex`` 与 PLY 的 ``face`` 列表按 ``n-2`` 计数）；
- ``meshCount``：GLB/GLTF 为场景中实际引用的 mesh 实例数；OBJ/FBX/STL/PLY
  为网格/几何数量（OBJ、STL 恒为 1；FBX 为同时含 Vertices 与
  PolygonVertexIndex 的 Geometry 数）；
- ``primitiveCount``：GLB/GLTF/OBJ 为解析出的图元（材质分组）数；FBX 等于
  meshCount；STL/PLY 为 1；
- ``materialCount`` / ``materials``：GLB/GLTF 为文档 ``materials`` 数组（名称
  与 ``pbrMetallicRoughness.baseColorFactor``，缺省白色）；OBJ 为实际使用的
  **具名**材质（``usemtl``；无名默认材质不计入，MTL 仅在 ZIP 内或 data 可用时
  解析）；FBX 为 Material 对象（``DiffuseColor`` 可读时作为 baseColor）；
  STL/PLY 无材质，恒为 ``0`` / ``[]``；
- ``animations``：GLB/GLTF 为 ``animations[].name``（缺省 ``animation_{i}``）；
  FBX 为 AnimationStack 名称（去掉 ``AnimStack::`` 类前缀与二进制
  ``\\x00\\x01Class`` 后缀）；其余格式为 ``[]``。

限制：不支持 GLB/GLTF 的 Draco/meshopt、sparse accessor、非三角图元；glTF 外部
资源仅允许相对路径且位于 ZIP 解包根目录内的文件（单个原始 ``.gltf`` 只能使用
内嵌 ``data:`` URI；外部贴图缺失仅产生告警）；FBX 不解析几何缓存（缓存替换只
按原始 Geometry 统计）且仅支持 7000–10000 版本的二进制与 FBX 7.x ASCII；PLY
不支持无面点云与压缩扩展；大模型全部在内存中解析，受原始文件/ZIP 限额约束。
"""

from __future__ import annotations

import json
import math
import re
import struct
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gis_processor.handlers.model_convert_core import (
    ModelConvertError,
    ModelGeometry,
    parse_glb_bytes,
    parse_gltf_text,
    parse_obj_text,
)

#: 除 ZIP 打包外，可直接作为入口模型的受支持扩展名（按入口优先级排序）。
THREE_MODEL_FORMATS: tuple[str, ...] = ("glb", "gltf", "obj", "fbx", "stl", "ply")
#: ``ingest_three_model`` 接受的原始对象扩展名（含 ZIP 归档）。
THREE_RAW_SUFFIXES: tuple[str, ...] = (
    ".glb",
    ".gltf",
    ".obj",
    ".fbx",
    ".stl",
    ".ply",
    ".zip",
)


class ThreeModelError(RuntimeError):
    """模型解析/校验/统计失败（由 Handler 转为中文 ``HandlerError``）。"""


@dataclass(frozen=True, slots=True)
class MaterialInfo:
    """材质摘要：名称 + 归一化 RGBA 基色（0–1）。"""

    name: str
    base_color: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0)


@dataclass(frozen=True, slots=True)
class ModelStats:
    """一次模型检查得到的统计结果（字段口径见模块 docstring）。"""

    source_format: str
    bbox_min: tuple[float, float, float]
    bbox_max: tuple[float, float, float]
    vertex_count: int
    triangle_count: int
    mesh_count: int
    primitive_count: int
    material_count: int
    materials: tuple[MaterialInfo, ...]
    animations: tuple[str, ...]
    warnings: tuple[str, ...] = ()


def _check_cancel(cancel_check: Callable[[], None] | None) -> None:
    if cancel_check is not None:
        cancel_check()


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else float(value)


class _BBox:
    """流式累加三维轴对齐包围盒。"""

    __slots__ = ("_count", "_max", "_min")

    def __init__(self) -> None:
        self._min = [math.inf, math.inf, math.inf]
        self._max = [-math.inf, -math.inf, -math.inf]
        self._count = 0

    def add(self, x: float, y: float, z: float) -> None:
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            raise ThreeModelError("模型包含 NaN/Inf 等非有限顶点坐标")
        if x < self._min[0]:
            self._min[0] = x
        if y < self._min[1]:
            self._min[1] = y
        if z < self._min[2]:
            self._min[2] = z
        if x > self._max[0]:
            self._max[0] = x
        if y > self._max[1]:
            self._max[1] = y
        if z > self._max[2]:
            self._max[2] = z
        self._count += 1

    def result(
        self, what: str = "模型"
    ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        if self._count == 0:
            raise ThreeModelError(f"{what}不包含任何顶点，无法计算包围盒")
        low = tuple(_clean_zero(value) for value in self._min)
        high = tuple(_clean_zero(value) for value in self._max)
        return (low[0], low[1], low[2]), (high[0], high[1], high[2])  # type: ignore[return-value]


def inspect_model_file(
    path: Path | str,
    source_format: str,
    *,
    label: str | None = None,
    allowed_root: Path | None = None,
    base_dir: Path | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> ModelStats:
    """读取并校验一个模型文件，返回统计结果；不修改文件。

    ``allowed_root``/``base_dir`` 仅对 GLB/GLTF/OBJ 有意义：ZIP 解包后传入解包
    根目录与入口所在目录，使相对 buffer/MTL/贴图可解析；单文件原始对象传
    ``None``（外部相对资源一律拒绝，仅接受内嵌 data URI / 单文件内容）。
    """

    model_path = Path(path)
    normalized = str(source_format).strip().lower().lstrip(".")
    if normalized not in THREE_MODEL_FORMATS:
        raise ThreeModelError(f"不支持的模型格式: {source_format!r}")
    shown = label or model_path.name
    if model_path.is_symlink():
        raise ThreeModelError(f"{shown} 不允许符号链接")
    if not model_path.is_file():
        raise ThreeModelError(f"{shown} 不存在或不是普通文件")
    try:
        data = model_path.read_bytes()
    except OSError as exc:
        raise ThreeModelError(f"读取模型文件 {shown} 失败: {exc}") from exc
    warnings: list[str] = []
    if normalized == "glb":
        return _inspect_glb(
            data,
            label=shown,
            allowed_root=allowed_root,
            base_dir=base_dir,
            warnings=warnings,
            cancel_check=cancel_check,
        )
    if normalized == "gltf":
        return _inspect_gltf(
            data,
            label=shown,
            allowed_root=allowed_root,
            base_dir=base_dir,
            warnings=warnings,
            cancel_check=cancel_check,
        )
    if normalized == "obj":
        return _inspect_obj(
            data,
            label=shown,
            allowed_root=allowed_root,
            base_dir=base_dir,
            warnings=warnings,
            cancel_check=cancel_check,
        )
    if normalized == "fbx":
        return _inspect_fbx(data, label=shown, warnings=warnings, cancel_check=cancel_check)
    if normalized == "stl":
        return _inspect_stl(data, label=shown, warnings=warnings, cancel_check=cancel_check)
    return _inspect_ply(data, label=shown, warnings=warnings, cancel_check=cancel_check)


# ---------------------------------------------------------------------------
# GLB / GLTF / OBJ（复用 model_convert_core）
# ---------------------------------------------------------------------------


def _validate_geometry(geometry: ModelGeometry, label: str) -> None:
    try:
        geometry.validate()
    except ModelConvertError as exc:
        raise ThreeModelError(f"{label}: {exc}") from exc


def _geometry_bbox(
    geometry: ModelGeometry,
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    box = _BBox()
    for primitive in geometry.primitives:
        for position in primitive.positions:
            box.add(float(position[0]), float(position[1]), float(position[2]))
    return box.result()


def _gltf_materials(payload: Mapping[str, Any]) -> list[MaterialInfo]:
    raw = payload.get("materials")
    if not isinstance(raw, list):
        return []
    materials: list[MaterialInfo] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, Mapping):
            continue
        raw_name = entry.get("name")
        name = raw_name if isinstance(raw_name, str) and raw_name.strip() else f"material_{index}"
        color = (1.0, 1.0, 1.0, 1.0)
        pbr = entry.get("pbrMetallicRoughness")
        if isinstance(pbr, Mapping):
            factor = pbr.get("baseColorFactor")
            if isinstance(factor, (list, tuple)) and len(factor) in (3, 4):
                numbers: list[float] = []
                for item in factor:
                    if isinstance(item, bool) or not isinstance(item, (int, float)):
                        numbers = []
                        break
                    value = float(item)
                    if not math.isfinite(value):
                        numbers = []
                        break
                    numbers.append(min(1.0, max(0.0, value)))
                if len(numbers) in (3, 4):
                    if len(numbers) == 3:
                        numbers.append(1.0)
                    color = (numbers[0], numbers[1], numbers[2], numbers[3])
        materials.append(MaterialInfo(name=name, base_color=color))
    return materials


def _gltf_animations(payload: Mapping[str, Any], label: str) -> list[str]:
    raw = payload.get("animations")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ThreeModelError(f"{label} 的 animations 必须是数组")
    animations: list[str] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, Mapping):
            raise ThreeModelError(f"{label} 的 animations[{index}] 必须是 JSON 对象")
        raw_name = entry.get("name")
        animations.append(
            raw_name if isinstance(raw_name, str) and raw_name.strip() else f"animation_{index}"
        )
    return animations


def _gltf_mesh_count(payload: Mapping[str, Any]) -> int:
    """统计场景实际引用的 mesh 实例数（无场景/节点时回退为 mesh 定义数）。"""

    raw_meshes = payload.get("meshes")
    mesh_definitions = len(raw_meshes) if isinstance(raw_meshes, list) else 0
    raw_nodes = payload.get("nodes")
    nodes: list[Any] = raw_nodes if isinstance(raw_nodes, list) else []

    def count_instances(roots: Sequence[Any]) -> int:
        count = 0
        stack = list(roots)
        visits = 0
        while stack:
            index = stack.pop()
            visits += 1
            if visits > 200_000:
                break
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(nodes):
                continue
            node = nodes[index]
            if not isinstance(node, Mapping):
                continue
            if node.get("mesh") is not None:
                count += 1
            children = node.get("children", [])
            if isinstance(children, list):
                stack.extend(children)
        return count

    raw_scenes = payload.get("scenes")
    if isinstance(raw_scenes, list) and raw_scenes and nodes:
        scene_index = payload.get("scene", 0)
        if (
            isinstance(scene_index, int)
            and not isinstance(scene_index, bool)
            and 0 <= scene_index < len(raw_scenes)
        ):
            scene = raw_scenes[scene_index]
            if isinstance(scene, Mapping):
                roots = scene.get("nodes", [])
                if isinstance(roots, list):
                    count = count_instances(roots)
                    if count > 0:
                        return count
    elif nodes:
        referenced: set[int] = set()
        for node in nodes:
            if not isinstance(node, Mapping):
                continue
            children = node.get("children", [])
            if isinstance(children, list):
                for child in children:
                    if isinstance(child, int) and not isinstance(child, bool):
                        referenced.add(child)
        roots = [index for index in range(len(nodes)) if index not in referenced]
        if not roots:
            roots = list(range(len(nodes)))
        count = count_instances(roots)
        if count > 0:
            return count
    return mesh_definitions if mesh_definitions > 0 else 1


def _glb_json_payload(data: bytes, label: str) -> dict[str, Any]:
    """从已通过 ``parse_glb_bytes`` 校验的 GLB 中取出 JSON chunk。"""

    offset = 12
    while offset + 8 <= len(data):
        chunk_length, chunk_type = struct.unpack_from("<I4s", data, offset)
        offset += 8
        if chunk_type == b"JSON":
            try:
                payload = json.loads(
                    data[offset : offset + chunk_length].decode("utf-8").rstrip("\x00 \t\r\n")
                )
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ThreeModelError(f"{label} 的 JSON chunk 非法: {exc}") from exc
            if not isinstance(payload, dict):
                raise ThreeModelError(f"{label} 的 JSON chunk 顶层必须是对象")
            return payload
        offset += chunk_length
    raise ThreeModelError(f"{label} 缺少 JSON chunk")


def _stats_from_gltf(
    geometry: ModelGeometry,
    payload: Mapping[str, Any],
    *,
    source_format: str,
    label: str,
    warnings: list[str],
) -> ModelStats:
    _validate_geometry(geometry, label)
    low, high = _geometry_bbox(geometry)
    materials = _gltf_materials(payload)
    animations = _gltf_animations(payload, label)
    return ModelStats(
        source_format=source_format,
        bbox_min=low,
        bbox_max=high,
        vertex_count=geometry.vertex_count,
        triangle_count=geometry.triangle_count,
        mesh_count=_gltf_mesh_count(payload),
        primitive_count=len(geometry.primitives),
        material_count=len(materials),
        materials=tuple(materials),
        animations=tuple(animations),
        warnings=tuple(warnings),
    )


def _inspect_glb(
    data: bytes,
    *,
    label: str,
    allowed_root: Path | None,
    base_dir: Path | None,
    warnings: list[str],
    cancel_check: Callable[[], None] | None,
) -> ModelStats:
    try:
        geometry = parse_glb_bytes(
            data,
            label=label,
            allowed_root=allowed_root,
            base_dir=base_dir,
            warnings=warnings,
            cancel_check=cancel_check,
        )
    except ModelConvertError as exc:
        raise ThreeModelError(str(exc)) from exc
    payload = _glb_json_payload(data, label)
    return _stats_from_gltf(geometry, payload, source_format="glb", label=label, warnings=warnings)


def _decode_model_text(data: bytes, label: str) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ThreeModelError(f"{label} 不是合法 UTF-8 文本: {exc}") from exc


def _inspect_gltf(
    data: bytes,
    *,
    label: str,
    allowed_root: Path | None,
    base_dir: Path | None,
    warnings: list[str],
    cancel_check: Callable[[], None] | None,
) -> ModelStats:
    text = _decode_model_text(data, label)
    try:
        geometry = parse_gltf_text(
            text,
            label=label,
            allowed_root=allowed_root,
            base_dir=base_dir,
            warnings=warnings,
            cancel_check=cancel_check,
        )
    except ModelConvertError as exc:
        raise ThreeModelError(str(exc)) from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:  # pragma: no cover - core 已先校验 JSON
        raise ThreeModelError(f"{label} 不是合法 JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ThreeModelError(f"{label} 顶层必须是 JSON 对象")
    return _stats_from_gltf(geometry, payload, source_format="gltf", label=label, warnings=warnings)


def _inspect_obj(
    data: bytes,
    *,
    label: str,
    allowed_root: Path | None,
    base_dir: Path | None,
    warnings: list[str],
    cancel_check: Callable[[], None] | None,
) -> ModelStats:
    text = _decode_model_text(data, label)
    try:
        geometry = parse_obj_text(
            text,
            label=label,
            allowed_root=allowed_root,
            base_dir=base_dir,
            warnings=warnings,
            cancel_check=cancel_check,
        )
    except ModelConvertError as exc:
        raise ThreeModelError(str(exc)) from exc
    _validate_geometry(geometry, label)
    low, high = _geometry_bbox(geometry)
    materials: list[MaterialInfo] = []
    seen: set[str] = set()
    for primitive in geometry.primitives:
        material = primitive.material
        name = material.name
        if not isinstance(name, str) or not name or name in seen:
            continue
        seen.add(name)
        base_color = material.base_color
        materials.append(
            MaterialInfo(
                name=name,
                base_color=(
                    float(base_color[0]),
                    float(base_color[1]),
                    float(base_color[2]),
                    float(base_color[3]),
                ),
            )
        )
    return ModelStats(
        source_format="obj",
        bbox_min=low,
        bbox_max=high,
        vertex_count=geometry.vertex_count,
        triangle_count=geometry.triangle_count,
        mesh_count=geometry.mesh_count,
        primitive_count=len(geometry.primitives),
        material_count=len(materials),
        materials=tuple(materials),
        animations=(),
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# FBX（ASCII + 二进制 7000–10000）
# ---------------------------------------------------------------------------

_FBX_BINARY_MAGIC = b"Kaydara FBX Binary  \x00\x1a\x00"
# 简化版（非标准）21 字节头，仅在后续 4 字节恰好是受支持版本号时兼容接受。
_FBX_BINARY_MAGIC_SHORT = b"Kaydara FBX Binary  \x00"
_FBX_BINARY_PREFIX = b"Kaydara FBX Binary"
_FBX_MIN_VERSION = 7000
_FBX_MAX_VERSION = 10000
_FBX_MAX_DEPTH = 64
_FBX_MAX_NODES = 500_000
_FBX_MAX_ARRAY_BYTES = 512 * 1024 * 1024
_FBX_MAX_PROPERTIES = 1_000_000
_FBX_CLASS_PREFIXES: tuple[str, ...] = (
    "Geometry::",
    "Model::",
    "Material::",
    "AnimationStack::",
    "AnimStack::",
    "Texture::",
    "Video::",
    "Deformer::",
    "NodeAttribute::",
    "Pose::",
)
_FBX_ARRAY_TYPES: dict[str, tuple[str, int]] = {
    "f": ("f", 4),
    "d": ("d", 8),
    "l": ("q", 8),
    "i": ("i", 4),
    "b": ("B", 1),
}


@dataclass(slots=True)
class _FbxNode:
    name: str
    props: list[Any] = field(default_factory=list)
    children: list[_FbxNode] = field(default_factory=list)


def _fbx_clean_name(value: Any, fallback: str) -> str:
    """规整 FBX 对象名：去掉 ASCII ``Class::`` 前缀与二进制 ``\\x00\\x01Class`` 后缀。"""

    if isinstance(value, str):
        name = value.split("\x00", 1)[0].strip()
        for prefix in _FBX_CLASS_PREFIXES:
            if name.startswith(prefix):
                name = name[len(prefix) :].strip()
                break
        if name:
            return name
    return fallback


class _FbxBinaryReader:
    """FBX 二进制节点流解析器（严格校验边界/截断/版本/数组编码）。"""

    def __init__(self, data: bytes, version: int, label: str, *, start_offset: int = 27) -> None:
        self.data = data
        self.version = version
        self.label = label
        self.start_offset = start_offset
        self.is64 = version >= 7500
        self.header_size = 25 if self.is64 else 13
        self._header_fmt = "<QQQ" if self.is64 else "<III"
        self.node_count = 0

    def fail(self, message: str) -> None:
        raise ThreeModelError(f"{self.label} 的二进制 FBX 非法: {message}")

    def parse(self) -> list[_FbxNode]:
        nodes, _ = self.read_node_list(self.start_offset, len(self.data), 0, top=True)
        return nodes

    def read_node_list(
        self, offset: int, end: int, depth: int, *, top: bool = False
    ) -> tuple[list[_FbxNode], int]:
        nodes: list[_FbxNode] = []
        while True:
            if offset + self.header_size > end:
                self.fail("节点头越出文件边界（文件可能被截断）")
            end_offset, num_props, prop_len = struct.unpack_from(
                self._header_fmt, self.data, offset
            )
            name_len = self.data[offset + self.header_size - 1]
            if end_offset == 0:
                if not top and offset + self.header_size != end:
                    self.fail(
                        f"子节点列表终止位置 {offset + self.header_size} "
                        f"与父节点 endOffset={end} 不一致"
                    )
                return nodes, offset + self.header_size
            if depth > _FBX_MAX_DEPTH:
                self.fail(f"节点嵌套层级超过上限 {_FBX_MAX_DEPTH}")
            self.node_count += 1
            if self.node_count > _FBX_MAX_NODES:
                self.fail(f"节点数量超过上限 {_FBX_MAX_NODES}")
            if name_len == 0:
                self.fail("节点名为空")
            name_start = offset + self.header_size
            props_start = name_start + name_len
            if props_start > end or props_start > end_offset:
                self.fail("节点名越出节点/文件边界")
            if end_offset < props_start or end_offset > end:
                self.fail(f"节点 endOffset={end_offset} 非法")
            props_end = props_start + prop_len
            if props_end > end_offset:
                self.fail("属性列表长度越出节点范围")
            raw_name = self.data[name_start:props_start]
            try:
                name = raw_name.decode("ascii")
            except UnicodeDecodeError:
                name = raw_name.decode("utf-8", errors="replace")
            props = self.read_properties(props_start, props_end, num_props)
            children: list[_FbxNode] = []
            if props_end < end_offset:
                children, cursor = self.read_node_list(props_end, end_offset, depth + 1)
                if cursor != end_offset:
                    self.fail(f"节点 {name!r} 的子节点列表结束于 {cursor}，应为 {end_offset}")
            nodes.append(_FbxNode(name=name, props=props, children=children))
            offset = end_offset

    def read_properties(self, offset: int, end: int, count: int) -> list[Any]:
        if count > _FBX_MAX_PROPERTIES:
            self.fail(f"属性数量超过上限 {_FBX_MAX_PROPERTIES}")
        props: list[Any] = []
        for _ in range(count):
            if offset >= end:
                self.fail("属性数量与属性列表长度不一致（文件可能被截断）")
            value, offset = self.read_property(offset, end)
            props.append(value)
        if offset != end:
            self.fail(f"属性列表解析完成后仍剩余 {end - offset} 字节")
        return props

    def read_property(self, offset: int, end: int) -> tuple[Any, int]:
        data = self.data
        type_byte = data[offset : offset + 1]
        cursor = offset + 1

        def need(size: int) -> None:
            if size < 0 or cursor + size > end:
                self.fail("属性数据越出属性列表/文件边界（文件可能被截断）")

        if type_byte == b"Y":
            need(2)
            return struct.unpack_from("<h", data, cursor)[0], cursor + 2
        if type_byte == b"C":
            need(1)
            return data[cursor] != 0, cursor + 1
        if type_byte == b"I":
            need(4)
            return struct.unpack_from("<i", data, cursor)[0], cursor + 4
        if type_byte == b"F":
            need(4)
            return struct.unpack_from("<f", data, cursor)[0], cursor + 4
        if type_byte == b"D":
            need(8)
            return struct.unpack_from("<d", data, cursor)[0], cursor + 8
        if type_byte == b"L":
            need(8)
            return struct.unpack_from("<q", data, cursor)[0], cursor + 8
        if type_byte == b"S":
            need(4)
            length = struct.unpack_from("<I", data, cursor)[0]
            cursor += 4
            need(length)
            raw = data[cursor : cursor + length]
            cursor += length
            try:
                return raw.decode("utf-8"), cursor
            except UnicodeDecodeError:
                return raw.decode("latin-1"), cursor
        if type_byte == b"R":
            need(4)
            length = struct.unpack_from("<I", data, cursor)[0]
            cursor += 4
            need(length)
            raw = data[cursor : cursor + length]
            return raw, cursor + length
        if type_byte in (b"f", b"d", b"l", b"i", b"b"):
            array_fmt, item_size = _FBX_ARRAY_TYPES[type_byte.decode("ascii")]
            need(12)
            length, encoding, compressed_len = struct.unpack_from("<III", data, cursor)
            cursor += 12
            expected = length * item_size
            if expected > _FBX_MAX_ARRAY_BYTES:
                self.fail(f"数组字节数 {expected} 超过上限 {_FBX_MAX_ARRAY_BYTES}")
            if encoding == 0:
                if compressed_len not in (0, expected):
                    self.fail(f"未压缩数组的字节长度 {compressed_len} 与元素数 {length} 不一致")
                need(expected)
                blob = data[cursor : cursor + expected]
                cursor += expected
            elif encoding == 1:
                need(compressed_len)
                compressed = data[cursor : cursor + compressed_len]
                cursor += compressed_len
                try:
                    decompressor = zlib.decompressobj()
                    blob = decompressor.decompress(compressed, expected + 1)
                    blob += decompressor.flush()
                except zlib.error as exc:
                    self.fail(f"数组 zlib 解压失败: {exc}")
                if len(blob) != expected:
                    self.fail(f"数组解压后字节数 {len(blob)} 与期望 {expected} 不一致")
            else:
                self.fail(f"不支持的数组编码 {encoding}（仅支持 0=原始、1=zlib）")
            try:
                values = struct.unpack(f"<{length}{array_fmt}", blob)
            except struct.error as exc:  # pragma: no cover - 长度已校验
                self.fail(f"数组反序列化失败: {exc}")
            return values, cursor
        shown = type_byte.decode("latin-1", errors="replace") if type_byte else "<EOF>"
        self.fail(f"未知的属性类型 {shown!r}")
        raise AssertionError("unreachable")  # pragma: no cover


def _fbx_numeric_values(node: _FbxNode) -> list[float | int]:
    """读取 ``Vertices``/``PolygonVertexIndex`` 的数值序列（ASCII 子节点 ``a`` 或二进制数组）。"""

    container = next((child for child in node.children if child.name == "a"), node)
    values: list[float | int] = []
    for prop in container.props:
        if isinstance(prop, bool):
            continue
        if isinstance(prop, (int, float)):
            values.append(prop)
        elif isinstance(prop, (tuple, list)):
            for item in prop:
                if isinstance(item, bool) or not isinstance(item, (int, float)):
                    raise ThreeModelError("FBX 数组含非数值元素")
                values.append(item)
    return values


def _fbx_material_color(node: _FbxNode) -> tuple[float, float, float, float]:
    """尽量从 ``Properties70`` 读取 ``DiffuseColor``（R,G,B），缺省白色。"""

    for child in node.children:
        if child.name != "Properties70":
            continue
        for entry in child.children:
            if entry.name != "P" or not entry.props or entry.props[0] != "DiffuseColor":
                continue
            numbers: list[float] = []
            for item in entry.props[1:]:
                if isinstance(item, bool) or not isinstance(item, (int, float)):
                    continue
                value = float(item)
                if math.isfinite(value):
                    numbers.append(value)
            if len(numbers) >= 3:
                red, green, blue = (min(1.0, max(0.0, value)) for value in numbers[-3:])
                return (float(red), float(green), float(blue), 1.0)
    return (1.0, 1.0, 1.0, 1.0)


def _fbx_stats_from_nodes(
    nodes: Sequence[_FbxNode],
    *,
    label: str,
    warnings: list[str],
    cancel_check: Callable[[], None] | None,
) -> ModelStats:
    objects = next((node for node in nodes if node.name == "Objects"), None)
    if objects is None:
        raise ThreeModelError(f"{label} 缺少 Objects 节点，不是有效的 FBX")
    box = _BBox()
    vertex_count = 0
    triangle_count = 0
    mesh_count = 0
    materials: list[MaterialInfo] = []
    animations: list[str] = []
    skipped_geometry = 0
    material_ordinal = 0
    stack_ordinal = 0
    tick = 0
    for node in objects.children:
        tick += 1
        if tick % 64 == 0:
            _check_cancel(cancel_check)
        if node.name == "Geometry":
            vert_node = next((child for child in node.children if child.name == "Vertices"), None)
            poly_node = next(
                (child for child in node.children if child.name == "PolygonVertexIndex"),
                None,
            )
            if vert_node is None and poly_node is None:
                skipped_geometry += 1
                continue
            if vert_node is None or poly_node is None:
                # Shape/线框等非网格 Geometry 没有 PolygonVertexIndex，跳过并告警。
                skipped_geometry += 1
                continue
            raw_vertices = _fbx_numeric_values(vert_node)
            if not raw_vertices:
                raise ThreeModelError(f"{label} 的 Geometry 含空的 Vertices 数组")
            if len(raw_vertices) % 3 != 0:
                raise ThreeModelError(
                    f"{label} 的 Geometry Vertices 数量 {len(raw_vertices)} 不是 3 的倍数"
                )
            floats: list[float] = []
            for item in raw_vertices:
                value = float(item)
                if not math.isfinite(value):
                    raise ThreeModelError(f"{label} 的 Geometry Vertices 含非有限坐标")
                floats.append(value)
            local_vertices = len(floats) // 3
            for start in range(0, len(floats), 3):
                box.add(floats[start], floats[start + 1], floats[start + 2])
                tick += 1
                if tick % 16_384 == 0:
                    _check_cancel(cancel_check)
            raw_indices = _fbx_numeric_values(poly_node)
            if not raw_indices:
                raise ThreeModelError(
                    f"{label} 的 Geometry PolygonVertexIndex 为空，无法统计三角面"
                )
            triangles = 0
            corners = 0
            for item in raw_indices:
                if isinstance(item, float):
                    if not item.is_integer():
                        raise ThreeModelError(
                            f"{label} 的 PolygonVertexIndex 含非整数索引 {item!r}"
                        )
                    index = int(item)
                else:
                    index = int(item)
                if index < 0:
                    point = -index - 1
                    if point >= local_vertices:
                        raise ThreeModelError(
                            f"{label} 的 PolygonVertexIndex 含越界顶点索引 {index}"
                        )
                    corners += 1
                    if corners < 3:
                        raise ThreeModelError(
                            f"{label} 的多边形仅含 {corners} 个顶点（至少需要 3 个）"
                        )
                    triangles += corners - 2
                    corners = 0
                else:
                    if index >= local_vertices:
                        raise ThreeModelError(
                            f"{label} 的 PolygonVertexIndex 含越界顶点索引 {index}"
                        )
                    corners += 1
                tick += 1
                if tick % 16_384 == 0:
                    _check_cancel(cancel_check)
            if corners != 0:
                raise ThreeModelError(
                    f"{label} 的 PolygonVertexIndex 最后一个多边形未以负索引闭合"
                    "（文件可能被截断或已损坏）"
                )
            if triangles <= 0:
                raise ThreeModelError(f"{label} 的 Geometry 不包含任何三角面")
            vertex_count += local_vertices
            triangle_count += triangles
            mesh_count += 1
        elif node.name == "Material":
            raw_name = node.props[1] if len(node.props) > 1 else None
            name = _fbx_clean_name(raw_name, f"material_{material_ordinal}")
            material_ordinal += 1
            materials.append(MaterialInfo(name=name, base_color=_fbx_material_color(node)))
        elif node.name == "AnimationStack":
            raw_name = node.props[1] if len(node.props) > 1 else None
            animations.append(_fbx_clean_name(raw_name, f"animation_{stack_ordinal}"))
            stack_ordinal += 1
    if skipped_geometry:
        warnings.append(
            f"已忽略 {skipped_geometry} 个不含 Vertices/PolygonVertexIndex 的非网格 FBX "
            "Geometry（如 Shape/线框）"
        )
    if mesh_count == 0:
        raise ThreeModelError(
            f"{label} 中未找到包含 Vertices 与 PolygonVertexIndex 的网格 Geometry"
        )
    low, high = box.result()
    return ModelStats(
        source_format="fbx",
        bbox_min=low,
        bbox_max=high,
        vertex_count=vertex_count,
        triangle_count=triangle_count,
        mesh_count=mesh_count,
        primitive_count=mesh_count,
        material_count=len(materials),
        materials=tuple(materials),
        animations=tuple(animations),
        warnings=tuple(warnings),
    )


def _parse_fbx_binary(data: bytes, *, label: str) -> list[_FbxNode]:
    if len(data) < len(_FBX_BINARY_MAGIC_SHORT) + 4:
        raise ThreeModelError(f"{label} 过短，不是合法的二进制 FBX")
    if data.startswith(_FBX_BINARY_MAGIC):
        magic_len = len(_FBX_BINARY_MAGIC)
    elif data.startswith(_FBX_BINARY_MAGIC_SHORT):
        candidate = struct.unpack_from("<I", data, len(_FBX_BINARY_MAGIC_SHORT))[0]
        if not _FBX_MIN_VERSION <= candidate <= _FBX_MAX_VERSION:
            raise ThreeModelError(f"{label} 的二进制 FBX 魔数非法（应为 Kaydara FBX Binary）")
        magic_len = len(_FBX_BINARY_MAGIC_SHORT)
    else:
        raise ThreeModelError(f"{label} 的二进制 FBX 魔数非法（应为 Kaydara FBX Binary）")
    version = struct.unpack_from("<I", data, magic_len)[0]
    if not _FBX_MIN_VERSION <= version <= _FBX_MAX_VERSION:
        raise ThreeModelError(
            f"{label} 的 FBX 二进制版本 {version} 不受支持"
            f"（仅支持 {_FBX_MIN_VERSION}–{_FBX_MAX_VERSION}）"
        )
    return _FbxBinaryReader(data, version, label, start_offset=magic_len + 4).parse()


_FBX_NUMBER_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")
_FBX_WORD_STOPS = frozenset(' \t\r\n\f\v"{}:,;*')


@dataclass(frozen=True, slots=True)
class _AsciiToken:
    kind: str
    value: Any
    line: int


def _lex_fbx_ascii(text: str, label: str) -> list[_AsciiToken]:
    tokens: list[_AsciiToken] = []
    index = 0
    line = 1
    length = len(text)
    while index < length:
        char = text[index]
        if char in "\r\n":
            if char == "\r" and index + 1 < length and text[index + 1] == "\n":
                index += 2
            else:
                index += 1
            if not tokens or tokens[-1].kind != "newline":
                tokens.append(_AsciiToken("newline", None, line))
            line += 1
            continue
        if char in " \t\f\v":
            index += 1
            continue
        if char == ";":
            while index < length and text[index] not in "\r\n":
                index += 1
            continue
        if char == '"':
            start_line = line
            index += 1
            chars: list[str] = []
            closed = False
            while index < length:
                current = text[index]
                if current == '"':
                    index += 1
                    closed = True
                    break
                if current == "\\" and index + 1 < length:
                    nxt = text[index + 1]
                    chars.append({"n": "\n", "r": "\r", "t": "\t"}.get(nxt, nxt))
                    index += 2
                    continue
                if current in "\r\n":
                    break
                chars.append(current)
                index += 1
            if not closed:
                raise ThreeModelError(f"{label} 的 ASCII FBX 第 {start_line} 行字符串未闭合")
            tokens.append(_AsciiToken("string", "".join(chars), start_line))
            continue
        if char in "{}:,":
            tokens.append(_AsciiToken("punct", char, line))
            index += 1
            continue
        if char == "*":
            end = index + 1
            while end < length and text[end].isdigit():
                end += 1
            if end == index + 1:
                raise ThreeModelError(
                    f"{label} 的 ASCII FBX 第 {line} 行存在非法的 '*' 数组长度标记"
                )
            tokens.append(_AsciiToken("star", int(text[index + 1 : end]), line))
            index = end
            continue
        is_number_start = char.isdigit() or (
            char in "+-." and index + 1 < length and text[index + 1].isdigit()
        )
        if is_number_start:
            match = _FBX_NUMBER_RE.match(text, index)
            if match is None:  # pragma: no cover - 正则与判定同步
                raise ThreeModelError(f"{label} 的 ASCII FBX 第 {line} 行存在非法数值")
            raw = match.group(0)
            end = match.end()
            if end < length and text[end] not in _FBX_WORD_STOPS:
                raise ThreeModelError(f"{label} 的 ASCII FBX 第 {line} 行存在非法数值标记 {raw!r}")
            if "." in raw or "e" in raw.lower():
                tokens.append(_AsciiToken("number", float(raw), line))
            else:
                tokens.append(_AsciiToken("number", int(raw), line))
            index = end
            continue
        end = index
        while end < length and text[end] not in _FBX_WORD_STOPS:
            end += 1
        if end == index:
            raise ThreeModelError(f"{label} 的 ASCII FBX 第 {line} 行存在非法字符 {char!r}")
        tokens.append(_AsciiToken("word", text[index:end], line))
        index = end
    tokens.append(_AsciiToken("eof", None, line))
    return tokens


class _FbxAsciiParser:
    def __init__(self, tokens: list[_AsciiToken], label: str) -> None:
        self._tokens = tokens
        self._index = 0
        self._label = label

    def _peek(self) -> _AsciiToken:
        return self._tokens[self._index]

    def _advance(self) -> _AsciiToken:
        token = self._tokens[self._index]
        self._index += 1
        return token

    def _skip_newlines(self) -> None:
        while self._peek().kind == "newline":
            self._index += 1

    def _error(self, token: _AsciiToken, message: str) -> ThreeModelError:
        return ThreeModelError(f"{self._label} 的 ASCII FBX 第 {token.line} 行{message}")

    def parse(self) -> list[_FbxNode]:
        nodes: list[_FbxNode] = []
        while True:
            self._skip_newlines()
            token = self._peek()
            if token.kind == "eof":
                return nodes
            if token.kind == "punct" and token.value == "}":
                raise self._error(token, "存在多余的 '}'")
            nodes.append(self._parse_node())

    def _parse_children(self, parent: str, parent_line: int) -> list[_FbxNode]:
        nodes: list[_FbxNode] = []
        while True:
            self._skip_newlines()
            token = self._peek()
            if token.kind == "eof":
                raise ThreeModelError(
                    f"{self._label} 的 ASCII FBX 节点 {parent!r}（第 {parent_line} 行）"
                    "缺少闭合 '}'（文件可能被截断）"
                )
            if token.kind == "punct" and token.value == "}":
                self._advance()
                return nodes
            if token.kind == "punct" and token.value == "{":
                raise self._error(token, "存在多余的 '{'")
            nodes.append(self._parse_node())

    def _parse_node(self) -> _FbxNode:
        token = self._advance()
        if token.kind != "word":
            raise self._error(token, f"应为节点名，实际为 {token.value!r}")
        name = token.value
        colon = self._advance()
        if not (colon.kind == "punct" and colon.value == ":"):
            raise self._error(colon, f"节点 {name!r} 后缺少 ':'")
        props: list[Any] = []
        children: list[_FbxNode] = []
        after_comma = False
        while True:
            current = self._peek()
            if current.kind == "eof":
                break
            if current.kind == "newline":
                self._advance()
                if after_comma:
                    self._skip_newlines()
                    continue
                saved = self._index
                self._skip_newlines()
                upcoming = self._peek()
                if upcoming.kind == "punct" and upcoming.value == "{":
                    self._advance()
                    children = self._parse_children(name, token.line)
                else:
                    self._index = saved
                break
            if current.kind == "punct":
                if current.value == "{":
                    self._advance()
                    children = self._parse_children(name, token.line)
                    break
                if current.value == ",":
                    self._advance()
                    after_comma = True
                    continue
                if current.value == "}":
                    break
                raise self._error(current, f"节点 {name!r} 的属性列表中出现非法 ':'")
            if current.kind == "star":
                # 星号数组长度标记（如 ``*24``）不是数值数据，保存为不可解析的标记文本。
                props.append(f"*{current.value}")
                after_comma = False
                self._advance()
                continue
            props.append(current.value)
            after_comma = False
            self._advance()
        return _FbxNode(name=name, props=props, children=children)


def _fbx_ascii_version(nodes: Sequence[_FbxNode]) -> int | None:
    for node in nodes:
        if node.name != "FBXHeaderExtension":
            continue
        for child in node.children:
            if child.name != "FBXVersion" or not child.props:
                continue
            value = child.props[0]
            if isinstance(value, int) and not isinstance(value, bool):
                return value
            if isinstance(value, float) and value.is_integer():
                return int(value)
    return None


def _parse_fbx_ascii(data: bytes, *, label: str) -> list[_FbxNode]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    head = text.lstrip("\ufeff \t\r\n")[:4096]
    # ASCII FBX 没有二进制魔数；真实文件通常以 ``; FBX 7.x project file`` 注释或
    # ``FBXHeaderExtension:`` 开头，但也接受省略头部注释、直接以 ``Objects: {``
    # 等节点开头的简化 ASCII FBX。结构/版本/截断由下面的词法与语法解析严格校验。
    if not head or (":" not in head and "{" not in head):
        raise ThreeModelError(f"{label} 不是合法的 ASCII FBX（缺少 FBX 节点结构）")
    tokens = _lex_fbx_ascii(text, label)
    nodes = _FbxAsciiParser(tokens, label).parse()
    if not nodes:
        raise ThreeModelError(f"{label} 不是合法的 ASCII FBX（未解析到任何节点）")
    version = _fbx_ascii_version(nodes)
    if version is not None and not _FBX_MIN_VERSION <= version <= _FBX_MAX_VERSION:
        raise ThreeModelError(
            f"{label} 的 FBX 版本 {version} 不受支持"
            f"（仅支持 {_FBX_MIN_VERSION}–{_FBX_MAX_VERSION} 的 FBX 7.x）"
        )
    return nodes


def _inspect_fbx(
    data: bytes,
    *,
    label: str,
    warnings: list[str],
    cancel_check: Callable[[], None] | None,
) -> ModelStats:
    if data.startswith(_FBX_BINARY_PREFIX):
        nodes = _parse_fbx_binary(data, label=label)
    else:
        nodes = _parse_fbx_ascii(data, label=label)
    return _fbx_stats_from_nodes(
        nodes,
        label=label,
        warnings=warnings,
        cancel_check=cancel_check,
    )


# ---------------------------------------------------------------------------
# STL（二进制 / ASCII）
# ---------------------------------------------------------------------------


def _decode_text_fallback(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _inspect_stl(
    data: bytes,
    *,
    label: str,
    warnings: list[str],
    cancel_check: Callable[[], None] | None,
) -> ModelStats:
    if len(data) >= 84:
        triangle_total = struct.unpack_from("<I", data, 80)[0]
        expected = 84 + triangle_total * 50
        if triangle_total > 0 and expected == len(data):
            box = _BBox()
            for index in range(triangle_total):
                if index % 4096 == 0:
                    _check_cancel(cancel_check)
                values = struct.unpack_from("<12fH", data, 84 + index * 50)
                for offset in (3, 6, 9):
                    box.add(values[offset], values[offset + 1], values[offset + 2])
            low, high = box.result()
            return ModelStats(
                source_format="stl",
                bbox_min=low,
                bbox_max=high,
                vertex_count=triangle_total * 3,
                triangle_count=triangle_total,
                mesh_count=1,
                primitive_count=1,
                material_count=0,
                materials=(),
                animations=(),
                warnings=tuple(warnings),
            )
        if triangle_total == 0 and len(data) == 84:
            raise ThreeModelError(f"{label} 是空的二进制 STL（三角面数为 0）")
    text = _decode_text_fallback(data)
    stripped = text.lstrip("\ufeff \t\r\n").lower()
    if not stripped.startswith("solid"):
        if len(data) >= 84:
            raise ThreeModelError(
                f"{label} 不是合法的 STL：二进制长度与声明的三角面数不一致"
                "（文件可能被截断或有尾部多余数据），且不是 ASCII STL"
            )
        raise ThreeModelError(
            f"{label} 不是合法的 STL：文件过短，既不是二进制 STL 也不是 ASCII STL"
        )
    lines = [line.strip() for line in text.splitlines()]
    triangle_count = 0
    box = _BBox()
    solid_open = False
    facets_in_solid = 0
    index = 0
    total = len(lines)

    def next_line(what: str, line_no: int) -> tuple[int, str]:
        nonlocal index
        while index < total and not lines[index]:
            index += 1
        if index >= total:
            raise ThreeModelError(
                f"{label} 的 ASCII STL 第 {line_no} 行附近缺少 {what}（文件可能被截断）"
            )
        result = index, lines[index]
        index += 1
        return result

    while index < total:
        raw = lines[index]
        line_no = index + 1
        index += 1
        if not raw:
            continue
        parts = raw.split()
        keyword = parts[0].lower()
        if keyword == "solid":
            if solid_open:
                raise ThreeModelError(f"{label} 的 ASCII STL 第 {line_no} 行出现嵌套 solid")
            solid_open = True
            facets_in_solid = 0
            continue
        if keyword == "endsolid":
            if not solid_open:
                raise ThreeModelError(f"{label} 的 ASCII STL 第 {line_no} 行 endsolid 前没有 solid")
            solid_open = False
            continue
        if keyword != "facet":
            raise ThreeModelError(f"{label} 的 ASCII STL 第 {line_no} 行无法识别: {raw[:80]!r}")
        if not solid_open:
            raise ThreeModelError(f"{label} 的 ASCII STL 第 {line_no} 行 facet 出现在 solid 之外")
        if len(parts) != 5 or parts[1].lower() != "normal":
            raise ThreeModelError(
                f"{label} 的 ASCII STL 第 {line_no} 行 facet 应为 'facet normal nx ny nz'"
            )
        for token in parts[2:5]:
            _ascii_stl_number(token, label=label, line_no=line_no, what="facet normal")
        line_no, raw = next_line("outer loop", line_no)
        if raw.lower().split() != ["outer", "loop"]:
            raise ThreeModelError(f"{label} 的 ASCII STL 第 {line_no} 行应为 'outer loop'")
        points: list[tuple[float, float, float]] = []
        for _ in range(3):
            line_no, raw = next_line("vertex", line_no)
            vertex_parts = raw.split()
            if len(vertex_parts) != 4 or vertex_parts[0].lower() != "vertex":
                raise ThreeModelError(f"{label} 的 ASCII STL 第 {line_no} 行应为 'vertex x y z'")
            coordinates = tuple(
                _ascii_stl_number(token, label=label, line_no=line_no, what="vertex")
                for token in vertex_parts[1:4]
            )
            points.append((coordinates[0], coordinates[1], coordinates[2]))
        line_no, raw = next_line("endloop", line_no)
        if raw.lower().split() != ["endloop"]:
            raise ThreeModelError(f"{label} 的 ASCII STL 第 {line_no} 行应为 'endloop'")
        line_no, raw = next_line("endfacet", line_no)
        if raw.lower().split() != ["endfacet"]:
            raise ThreeModelError(f"{label} 的 ASCII STL 第 {line_no} 行应为 'endfacet'")
        for x, y, z in points:
            box.add(x, y, z)
        triangle_count += 1
        facets_in_solid += 1
        if triangle_count % 4096 == 0:
            _check_cancel(cancel_check)
    if solid_open:
        raise ThreeModelError(f"{label} 的 ASCII STL 缺少 endsolid（文件可能被截断）")
    if triangle_count == 0:
        raise ThreeModelError(f"{label} 的 ASCII STL 不包含任何 facet（三角面）")
    low, high = box.result()
    return ModelStats(
        source_format="stl",
        bbox_min=low,
        bbox_max=high,
        vertex_count=triangle_count * 3,
        triangle_count=triangle_count,
        mesh_count=1,
        primitive_count=1,
        material_count=0,
        materials=(),
        animations=(),
        warnings=tuple(warnings),
    )


def _ascii_stl_number(token: str, *, label: str, line_no: int, what: str) -> float:
    try:
        value = float(token)
    except ValueError as exc:
        raise ThreeModelError(
            f"{label} 的 ASCII STL 第 {line_no} 行 {what} 含非法数值 {token!r}"
        ) from exc
    if not math.isfinite(value):
        raise ThreeModelError(f"{label} 的 ASCII STL 第 {line_no} 行 {what} 含非有限数值 {token!r}")
    return value


# ---------------------------------------------------------------------------
# PLY（ASCII / 二进制小端 / 二进制大端）
# ---------------------------------------------------------------------------

# 类型别名 -> (struct 格式字符, 字节数, 是否浮点)
_PLY_TYPES: dict[str, tuple[str, int, bool]] = {
    "char": ("b", 1, False),
    "int8": ("b", 1, False),
    "int8_t": ("b", 1, False),
    "uchar": ("B", 1, False),
    "uint8": ("B", 1, False),
    "uint8_t": ("B", 1, False),
    "short": ("h", 2, False),
    "int16": ("h", 2, False),
    "int16_t": ("h", 2, False),
    "ushort": ("H", 2, False),
    "uint16": ("H", 2, False),
    "uint16_t": ("H", 2, False),
    "int": ("i", 4, False),
    "int32": ("i", 4, False),
    "int32_t": ("i", 4, False),
    "uint": ("I", 4, False),
    "uint32": ("I", 4, False),
    "uint32_t": ("I", 4, False),
    "float": ("f", 4, True),
    "float32": ("f", 4, True),
    "float32_t": ("f", 4, True),
    "double": ("d", 8, True),
    "float64": ("d", 8, True),
    "float64_t": ("d", 8, True),
}
_PLY_FORMATS = ("ascii", "binary_little_endian", "binary_big_endian")
_PLY_FACE_LIST_NAMES = ("vertex_indices", "vertex_index", "vertex_indexes")


@dataclass(frozen=True, slots=True)
class _PlyProperty:
    name: str
    scalar_type: str | None = None
    count_type: str | None = None
    item_type: str | None = None

    @property
    def is_list(self) -> bool:
        return self.scalar_type is None


@dataclass(slots=True)
class _PlyElement:
    name: str
    count: int
    properties: list[_PlyProperty] = field(default_factory=list)


def _parse_ply_header(
    data: bytes, *, label: str
) -> tuple[str, list[_PlyElement], bytes, _PlyElement, _PlyElement, _PlyProperty]:
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if not data.startswith(b"ply"):
        raise ThreeModelError(f"{label} 不是合法的 PLY（缺少 'ply' 魔数）")
    body_offset: int | None = None
    offset = 0
    header_lines: list[bytes] = []
    for raw_line in data.splitlines(keepends=True):
        offset += len(raw_line)
        header_lines.append(raw_line)
        if raw_line.strip() == b"end_header":
            body_offset = offset
            break
    if body_offset is None:
        raise ThreeModelError(f"{label} 的 PLY 头部缺少 end_header（文件可能被截断）")
    if header_lines[0].strip() != b"ply":
        raise ThreeModelError(f"{label} 的 PLY 首行必须为 'ply'")
    fmt: str | None = None
    elements: list[_PlyElement] = []
    current: _PlyElement | None = None
    for raw_line in header_lines[1:]:
        text = raw_line.decode("utf-8", errors="replace").strip()
        if not text or text.startswith("comment") or text.startswith("obj_info"):
            continue
        parts = text.split()
        keyword = parts[0]
        if keyword == "end_header":
            continue
        if keyword == "format":
            if fmt is not None:
                raise ThreeModelError(f"{label} 的 PLY 头部重复声明 format")
            if len(parts) != 3:
                raise ThreeModelError(f"{label} 的 PLY format 行非法: {text!r}")
            if parts[1] not in _PLY_FORMATS:
                raise ThreeModelError(
                    f"{label} 的 PLY 格式 {parts[1]!r} 不受支持"
                    "（仅支持 ascii / binary_little_endian / binary_big_endian）"
                )
            if parts[2] != "1.0":
                raise ThreeModelError(f"{label} 的 PLY 版本 {parts[2]!r} 不受支持（仅支持 1.0）")
            fmt = parts[1]
            continue
        if keyword == "element":
            if len(parts) != 3:
                raise ThreeModelError(f"{label} 的 PLY element 行非法: {text!r}")
            try:
                count = int(parts[2])
            except ValueError as exc:
                raise ThreeModelError(
                    f"{label} 的 PLY element {parts[1]!r} 数量非法: {parts[2]!r}"
                ) from exc
            if count < 0:
                raise ThreeModelError(f"{label} 的 PLY element {parts[1]!r} 数量不能为负: {count}")
            if any(element.name == parts[1] for element in elements):
                raise ThreeModelError(f"{label} 的 PLY 重复声明 element {parts[1]!r}")
            current = _PlyElement(name=parts[1], count=count)
            elements.append(current)
            continue
        if keyword == "property":
            if current is None:
                raise ThreeModelError(f"{label} 的 PLY property 出现在 element 之前")
            if len(parts) >= 2 and parts[1] == "list":
                if len(parts) != 5:
                    raise ThreeModelError(f"{label} 的 PLY list 属性行非法: {text!r}")
                count_type, item_type, prop_name = parts[2], parts[3], parts[4]
                if count_type not in _PLY_TYPES or item_type not in _PLY_TYPES:
                    raise ThreeModelError(f"{label} 的 PLY 属性 {prop_name!r} 使用了不支持的类型")
                if _PLY_TYPES[count_type][2]:
                    raise ThreeModelError(
                        f"{label} 的 PLY list 属性 {prop_name!r} 的计数类型必须是整数"
                    )
                if any(prop.name == prop_name for prop in current.properties):
                    raise ThreeModelError(
                        f"{label} 的 PLY element {current.name!r} 重复声明属性 {prop_name!r}"
                    )
                current.properties.append(
                    _PlyProperty(name=prop_name, count_type=count_type, item_type=item_type)
                )
            else:
                if len(parts) != 3:
                    raise ThreeModelError(f"{label} 的 PLY 标量属性行非法: {text!r}")
                prop_type, prop_name = parts[1], parts[2]
                if prop_type not in _PLY_TYPES:
                    raise ThreeModelError(
                        f"{label} 的 PLY 属性 {prop_name!r} 使用了不支持的类型 {prop_type!r}"
                    )
                if any(prop.name == prop_name for prop in current.properties):
                    raise ThreeModelError(
                        f"{label} 的 PLY element {current.name!r} 重复声明属性 {prop_name!r}"
                    )
                current.properties.append(_PlyProperty(name=prop_name, scalar_type=prop_type))
            continue
        raise ThreeModelError(f"{label} 的 PLY 头部包含无法识别的内容: {text[:80]!r}")
    if fmt is None:
        raise ThreeModelError(f"{label} 的 PLY 头部缺少 format 声明")
    vertex = next((element for element in elements if element.name == "vertex"), None)
    face = next((element for element in elements if element.name == "face"), None)
    if vertex is None:
        raise ThreeModelError(f"{label} 的 PLY 缺少 vertex 元素")
    if face is None:
        raise ThreeModelError(f"{label} 的 PLY 缺少 face 元素，无法统计三角面")
    if vertex.count <= 0:
        raise ThreeModelError(f"{label} 的 PLY vertex 数量为 0，无法统计几何")
    if face.count <= 0:
        raise ThreeModelError(f"{label} 的 PLY face 数量为 0，无法统计三角面")
    for axis in ("x", "y", "z"):
        prop = next((item for item in vertex.properties if item.name == axis), None)
        if prop is None or prop.is_list:
            raise ThreeModelError(
                f"{label} 的 PLY vertex 元素缺少标量属性 {axis!r}，无法计算包围盒"
            )
    face_prop = next(
        (prop for prop in face.properties if prop.is_list and prop.name in _PLY_FACE_LIST_NAMES),
        None,
    )
    if face_prop is None:
        raise ThreeModelError(
            f"{label} 的 PLY face 元素缺少 vertex_indices 列表属性，无法统计三角面"
        )
    assert face_prop.item_type is not None and face_prop.count_type is not None
    if _PLY_TYPES[face_prop.item_type][2]:
        raise ThreeModelError(
            f"{label} 的 PLY face 顶点索引必须是整数类型（收到 {face_prop.item_type}）"
        )
    return fmt, elements, data[body_offset:], vertex, face, face_prop


def _ply_check_minimum(
    fmt: str,
    elements: Sequence[_PlyElement],
    body: bytes,
    *,
    label: str,
) -> list[str] | None:
    """按声明数量估算最小数据量，避免恶意计数导致空转/巨量循环。"""

    if fmt == "ascii":
        try:
            tokens = _decode_text_fallback(body).split()
        except Exception as exc:  # pragma: no cover - 解码兜底
            raise ThreeModelError(f"{label} 的 PLY 数据解码失败: {exc}") from exc
        minimum = 0
        for element in elements:
            per_record = sum(1 for _ in element.properties)
            minimum += element.count * per_record
        if minimum > len(tokens):
            raise ThreeModelError(
                f"{label} 的 PLY 数据不足（文件可能被截断）：按头部声明至少需要 "
                f"{minimum} 个数值，实际仅有 {len(tokens)} 个"
            )
        return tokens
    minimum_bytes = 0
    for element in elements:
        record = 0
        for prop in element.properties:
            prop_type = prop.count_type if prop.is_list else prop.scalar_type
            assert prop_type is not None
            record += _PLY_TYPES[prop_type][1]
        minimum_bytes += element.count * record
    if minimum_bytes > len(body):
        raise ThreeModelError(
            f"{label} 的 PLY 二进制数据不足（文件可能被截断）：按头部声明至少需要 "
            f"{minimum_bytes} 字节，实际仅有 {len(body)} 字节"
        )
    return None


def _inspect_ply(
    data: bytes,
    *,
    label: str,
    warnings: list[str],
    cancel_check: Callable[[], None] | None,
) -> ModelStats:
    fmt, elements, body, vertex, _face, face_prop = _parse_ply_header(data, label=label)
    vertex_count = vertex.count
    ascii_tokens = _ply_check_minimum(fmt, elements, body, label=label)
    box = _BBox()
    triangle_count = 0
    axis_names = {"x", "y", "z"}
    face_prop_name = face_prop.name

    def validate_indices(indices: Sequence[int], face_index: int) -> None:
        nonlocal triangle_count
        if len(indices) < 3:
            raise ThreeModelError(
                f"{label} 的 PLY face[{face_index}] 仅含 {len(indices)} 个顶点（至少需要 3 个）"
            )
        for vertex_index in indices:
            if vertex_index < 0 or vertex_index >= vertex_count:
                raise ThreeModelError(
                    f"{label} 的 PLY face[{face_index}] 含越界顶点索引 {vertex_index}"
                    f"（vertex 数量为 {vertex_count}）"
                )
        triangle_count += len(indices) - 2

    if fmt == "ascii":
        assert ascii_tokens is not None
        tokens = ascii_tokens
        position = 0

        def next_token(what: str) -> str:
            nonlocal position
            if position >= len(tokens):
                raise ThreeModelError(
                    f"{label} 的 PLY 数据不足：读取 {what} 时已到末尾（文件可能被截断）"
                )
            token = tokens[position]
            position += 1
            return token

        def read_ascii(prop_type: str, what: str) -> float | int:
            token = next_token(what)
            _char, _size, is_float = _PLY_TYPES[prop_type]
            if is_float:
                try:
                    return float(token)
                except ValueError as exc:
                    raise ThreeModelError(f"{label} 的 PLY {what} 不是合法数值: {token!r}") from exc
            try:
                return int(token)
            except ValueError as exc:
                raise ThreeModelError(f"{label} 的 PLY {what} 不是合法整数: {token!r}") from exc

        for element in elements:
            for record_index in range(element.count):
                if record_index % 4096 == 0:
                    _check_cancel(cancel_check)
                coords: dict[str, float] = {}
                for prop in element.properties:
                    where = f"{element.name}[{record_index}].{prop.name}"
                    if not prop.is_list:
                        assert prop.scalar_type is not None
                        value = read_ascii(prop.scalar_type, where)
                        if element.name == "vertex" and prop.name in axis_names:
                            coords[prop.name] = float(value)
                        continue
                    assert prop.count_type is not None and prop.item_type is not None
                    count = read_ascii(prop.count_type, f"{where} 的列表长度")
                    assert isinstance(count, int)
                    if count < 0:
                        raise ThreeModelError(f"{label} 的 PLY {where} 列表长度为负: {count}")
                    if count > len(tokens) - position:
                        raise ThreeModelError(
                            f"{label} 的 PLY {where} 列表长度 {count} 超出剩余数据"
                        )
                    track_face = element.name == "face" and prop.name == face_prop_name
                    indices: list[int] = []
                    for item_index in range(count):
                        value = read_ascii(prop.item_type, f"{where}[{item_index}]")
                        if track_face:
                            indices.append(int(value))
                    if track_face:
                        validate_indices(indices, record_index)
                if element.name == "vertex":
                    box.add(coords["x"], coords["y"], coords["z"])
        if position != len(tokens):
            raise ThreeModelError(
                f"{label} 的 PLY 数据末尾存在 {len(tokens) - position} 个多余数值"
            )
        low, high = box.result()
        return ModelStats(
            source_format="ply",
            bbox_min=low,
            bbox_max=high,
            vertex_count=vertex_count,
            triangle_count=triangle_count,
            mesh_count=1,
            primitive_count=1,
            material_count=0,
            materials=(),
            animations=(),
            warnings=tuple(warnings),
        )

    endian = "<" if fmt == "binary_little_endian" else ">"
    cursor = 0
    body_length = len(body)

    def read_binary(prop_type: str, what: str) -> float | int:
        nonlocal cursor
        char, size, is_float = _PLY_TYPES[prop_type]
        if cursor + size > body_length:
            raise ThreeModelError(
                f"{label} 的 PLY 二进制数据不足：读取 {what} 时已到末尾（文件可能被截断）"
            )
        value = struct.unpack_from(endian + char, body, cursor)[0]
        cursor += size
        return float(value) if is_float else int(value)

    for element in elements:
        for record_index in range(element.count):
            if record_index % 4096 == 0:
                _check_cancel(cancel_check)
            coords: dict[str, float] = {}
            for prop in element.properties:
                where = f"{element.name}[{record_index}].{prop.name}"
                if not prop.is_list:
                    assert prop.scalar_type is not None
                    value = read_binary(prop.scalar_type, where)
                    if element.name == "vertex" and prop.name in axis_names:
                        coords[prop.name] = float(value)
                    continue
                assert prop.count_type is not None and prop.item_type is not None
                count = read_binary(prop.count_type, f"{where} 的列表长度")
                assert isinstance(count, int)
                if count < 0:
                    raise ThreeModelError(f"{label} 的 PLY {where} 列表长度为负: {count}")
                item_size = _PLY_TYPES[prop.item_type][1]
                if count * item_size > body_length - cursor:
                    raise ThreeModelError(f"{label} 的 PLY {where} 列表长度 {count} 超出剩余数据")
                track_face = element.name == "face" and prop.name == face_prop_name
                indices: list[int] = []
                for item_index in range(count):
                    value = read_binary(prop.item_type, f"{where}[{item_index}]")
                    if track_face:
                        indices.append(int(value))
                if track_face:
                    validate_indices(indices, record_index)
            if element.name == "vertex":
                box.add(coords["x"], coords["y"], coords["z"])
    if cursor != body_length:
        raise ThreeModelError(
            f"{label} 的 PLY 二进制数据末尾存在 {body_length - cursor} 个多余字节"
        )
    if triangle_count <= 0:
        raise ThreeModelError(f"{label} 的 PLY 不包含任何三角面")
    low, high = box.result()
    return ModelStats(
        source_format="ply",
        bbox_min=low,
        bbox_max=high,
        vertex_count=vertex_count,
        triangle_count=triangle_count,
        mesh_count=1,
        primitive_count=1,
        material_count=0,
        materials=(),
        animations=(),
        warnings=tuple(warnings),
    )


__all__ = [
    "THREE_MODEL_FORMATS",
    "THREE_RAW_SUFFIXES",
    "MaterialInfo",
    "ModelStats",
    "ThreeModelError",
    "inspect_model_file",
]
