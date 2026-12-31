"""``toolbox_model_to_3dtiles`` 的模型读取、坐标变换与简化辅助模块。

职责（纯函数，无数据库/存储依赖）：

- 读取 OBJ / FBX / GLB / glTF / STL / PLY：GLB/glTF/OBJ 复用
  :mod:`gis_processor.handlers.model_convert_core` 的解析与 ``write_glb``；
  STL/PLY/FBX 在本模块补齐**几何提取**（复用 :mod:`three_model_core` 已验证的
  STL/PLY/FBX 底层解析器，但不修改该模块）；
- 计算 ``root.transform``：列主序 4x4 = ENU→ECEF × R(heading, pitch, roll) × scale。
  glTF 内容为 Y-up（``asset.version=1.1``，无 ``gltfUpAxis``），3D Tiles 运行时按
  约定先做 Y-up→Z-up（``(x, y, z) -> (x, -z, y)``）再应用 ``root.transform``；
- 由模型包围盒角点经完整变换换算 WGS84 经纬度/高程范围；
- 可选的顶点聚类网格简化（``simplifyRatio<1``），作为纯 Python 近似实现；
- 检测源模型是否含纹理引用（当前管线不保留贴图，仅用于给出明确 warning）。

已明确的格式限制：

* STL/PLY 无材质；PLY 顶点颜色/UV 不保留；FBX 仅提取 Geometry 原始网格坐标，
  不应用节点层级/局部变换与动画，材质只按唯一材质基色或默认白色近似；
* glTF/GLB/OBJ 的贴图不保留（输出为几何 + 材质基色）；
* 不支持 Draco/meshopt 压缩源（解析层会报错）。
"""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.model3d import ecef_to_geodetic, enu_to_ecef_transform
from gis_processor.handlers.model_convert_core import (
    Material,
    ModelConvertError,
    ModelGeometry,
    Primitive,
    parse_glb_bytes,
    parse_gltf_text,
    parse_obj_text,
    write_glb,
)
from gis_processor.handlers.three_model_core import (
    _FBX_BINARY_PREFIX,
    _PLY_TYPES,
    _decode_text_fallback,
    _fbx_clean_name,
    _fbx_material_color,
    _fbx_numeric_values,
    _parse_fbx_ascii,
    _parse_fbx_binary,
    _parse_ply_header,
    _ply_check_minimum,
)

#: 输入模型候选扩展名优先级（目录/多文件时优先使用靠前的格式）。
MODEL_SUFFIX_PRIORITY: tuple[str, ...] = (".glb", ".gltf", ".obj", ".fbx", ".stl", ".ply")
SUPPORTED_MODEL_SUFFIXES: frozenset[str] = frozenset(MODEL_SUFFIX_PRIORITY)

Vec3 = tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class ModelBounds:
    """模型在 WGS84 下的范围与中心。"""

    bbox: tuple[float, float, float, float]
    min_height: float
    max_height: float
    center: tuple[float, float, float]
    gltf_bbox_min: Vec3
    gltf_bbox_max: Vec3


@dataclass(frozen=True, slots=True)
class SimplifyReport:
    """一次网格简化的统计与告警。"""

    ratio: float
    original_triangles: int
    target_triangles: int
    triangle_count: int
    vertex_count: int
    applied: bool
    warnings: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _check_cancel(cancel_check: Callable[[], None] | None) -> None:
    if cancel_check is not None:
        cancel_check()


def _normalise(x: float, y: float, z: float) -> Vec3 | None:
    """归一化向量；零向量/非有限返回 None。"""

    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return None
    length = math.sqrt(x * x + y * y + z * z)
    if not math.isfinite(length) or length <= 1e-12:
        return None
    return (x / length, y / length, z / length)


def _face_normal(p0: Vec3, p1: Vec3, p2: Vec3) -> Vec3 | None:
    ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    return _normalise(uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)


def compute_smooth_normals(positions: Sequence[Vec3], indices: Sequence[int]) -> list[Vec3]:
    """按面积加权累加面法线生成平滑顶点法线；退化顶点回退 +Z。"""

    accum: list[list[float]] = [[0.0, 0.0, 0.0] for _ in positions]
    for offset in range(0, len(indices) - 2, 3):
        a = positions[indices[offset]]
        b = positions[indices[offset + 1]]
        c = positions[indices[offset + 2]]
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        if not (math.isfinite(nx) and math.isfinite(ny) and math.isfinite(nz)):
            continue
        for vertex_index in (indices[offset], indices[offset + 1], indices[offset + 2]):
            target = accum[vertex_index]
            target[0] += nx
            target[1] += ny
            target[2] += nz
    normals: list[Vec3] = []
    for target in accum:
        unit = _normalise(target[0], target[1], target[2])
        normals.append(unit if unit is not None else (0.0, 0.0, 1.0))
    return normals


def _read_bytes(path: Path, label: str) -> bytes:
    if path.is_symlink():
        raise ModelConvertError(f"{label} 不允许符号链接")
    if not path.is_file():
        raise ModelConvertError(f"{label} 不存在或不是普通文件")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ModelConvertError(f"读取 {label} 失败: {exc}") from exc


def _decode_utf8(data: bytes, label: str) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ModelConvertError(f"{label} 不是合法的 UTF-8 文本: {exc}") from exc


# ---------------------------------------------------------------------------
# STL（二进制 / ASCII）
# ---------------------------------------------------------------------------


def _parse_ascii_stl(
    data: bytes,
    *,
    label: str,
    cancel_check: Callable[[], None] | None,
) -> ModelGeometry:
    text = _decode_text_fallback(data)
    lines = [line.strip() for line in text.splitlines()]
    positions: list[Vec3] = []
    normals: list[Vec3] = []
    indices: list[int] = []
    total = len(lines)
    index = 0
    solid_open = False
    saw_solid = False
    triangle_count = 0

    def number(token: str, line_no: int, what: str) -> float:
        try:
            value = float(token)
        except ValueError as exc:
            raise ModelConvertError(
                f"{label} 的 ASCII STL 第 {line_no} 行 {what} 含非法数值 {token!r}"
            ) from exc
        if not math.isfinite(value):
            raise ModelConvertError(
                f"{label} 的 ASCII STL 第 {line_no} 行 {what} 含非有限数值 {token!r}"
            )
        return value

    def next_line(after_line: int, what: str) -> tuple[int, str]:
        nonlocal index
        while index < total and not lines[index]:
            index += 1
        if index >= total:
            raise ModelConvertError(
                f"{label} 的 ASCII STL 第 {after_line} 行附近缺少 {what}（文件可能被截断）"
            )
        line_no = index + 1
        result = lines[index]
        index += 1
        return line_no, result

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
                raise ModelConvertError(f"{label} 的 ASCII STL 第 {line_no} 行出现嵌套 solid")
            solid_open = True
            saw_solid = True
            continue
        if keyword == "endsolid":
            if not solid_open:
                raise ModelConvertError(
                    f"{label} 的 ASCII STL 第 {line_no} 行 endsolid 前没有 solid"
                )
            solid_open = False
            continue
        if keyword != "facet":
            raise ModelConvertError(f"{label} 的 ASCII STL 第 {line_no} 行无法识别: {raw[:80]!r}")
        if not solid_open:
            raise ModelConvertError(f"{label} 的 ASCII STL 第 {line_no} 行 facet 出现在 solid 之外")
        if len(parts) != 5 or parts[1].lower() != "normal":
            raise ModelConvertError(
                f"{label} 的 ASCII STL 第 {line_no} 行 facet 应为 'facet normal nx ny nz'"
            )
        facet_normal = tuple(number(token, line_no, "facet normal") for token in parts[2:5])
        assert len(facet_normal) == 3
        line_no, raw = next_line(line_no, "outer loop")
        if raw.lower().split() != ["outer", "loop"]:
            raise ModelConvertError(f"{label} 的 ASCII STL 第 {line_no} 行应为 'outer loop'")
        points: list[Vec3] = []
        for _ in range(3):
            line_no, raw = next_line(line_no, "vertex")
            vertex_parts = raw.split()
            if len(vertex_parts) != 4 or vertex_parts[0].lower() != "vertex":
                raise ModelConvertError(f"{label} 的 ASCII STL 第 {line_no} 行应为 'vertex x y z'")
            coords = tuple(number(token, line_no, "vertex") for token in vertex_parts[1:4])
            assert len(coords) == 3
            points.append((coords[0], coords[1], coords[2]))
        line_no, raw = next_line(line_no, "endloop")
        if raw.lower().split() != ["endloop"]:
            raise ModelConvertError(f"{label} 的 ASCII STL 第 {line_no} 行应为 'endloop'")
        line_no, raw = next_line(line_no, "endfacet")
        if raw.lower().split() != ["endfacet"]:
            raise ModelConvertError(f"{label} 的 ASCII STL 第 {line_no} 行应为 'endfacet'")

        p0, p1, p2 = points
        normal = _normalise(facet_normal[0], facet_normal[1], facet_normal[2])
        if normal is None:
            normal = _face_normal(p0, p1, p2) or (0.0, 0.0, 1.0)
        base = len(positions)
        positions.extend((p0, p1, p2))
        normals.extend((normal, normal, normal))
        indices.extend((base, base + 1, base + 2))
        triangle_count += 1
        if triangle_count % 4096 == 0:
            _check_cancel(cancel_check)

    if not saw_solid:
        raise ModelConvertError(f"{label} 不是合法的 STL：既非二进制 STL 也不是 ASCII STL")
    if solid_open:
        raise ModelConvertError(f"{label} 的 ASCII STL 缺少 endsolid（文件可能被截断）")
    if triangle_count == 0:
        raise ModelConvertError(f"{label} 的 ASCII STL 不包含任何 facet（三角面）")
    geometry = ModelGeometry(
        primitives=[Primitive(positions=positions, normals=normals, indices=indices)]
    )
    geometry.validate()
    return geometry


def parse_stl_geometry(
    data: bytes,
    *,
    label: str = "model.stl",
    cancel_check: Callable[[], None] | None = None,
) -> ModelGeometry:
    """从二进制或 ASCII STL 提取三角网格（每面独立顶点，保留面法线）。"""

    if len(data) >= 84:
        triangle_total = struct.unpack_from("<I", data, 80)[0]
        expected = 84 + triangle_total * 50
        if triangle_total > 0 and expected == len(data):
            positions: list[Vec3] = []
            normals: list[Vec3] = []
            indices: list[int] = []
            for index in range(triangle_total):
                if index % 4096 == 0:
                    _check_cancel(cancel_check)
                values = struct.unpack_from("<12fH", data, 84 + index * 50)
                if not all(math.isfinite(float(value)) for value in values[:12]):
                    raise ModelConvertError(f"{label} 的第 {index} 个三角面含非有限数值")
                p0 = (float(values[3]), float(values[4]), float(values[5]))
                p1 = (float(values[6]), float(values[7]), float(values[8]))
                p2 = (float(values[9]), float(values[10]), float(values[11]))
                normal = _normalise(float(values[0]), float(values[1]), float(values[2]))
                if normal is None:
                    normal = _face_normal(p0, p1, p2) or (0.0, 0.0, 1.0)
                base = len(positions)
                positions.extend((p0, p1, p2))
                normals.extend((normal, normal, normal))
                indices.extend((base, base + 1, base + 2))
            geometry = ModelGeometry(
                primitives=[Primitive(positions=positions, normals=normals, indices=indices)]
            )
            geometry.validate()
            return geometry
        if triangle_total == 0 and len(data) == 84:
            raise ModelConvertError(f"{label} 是空的二进制 STL（三角面数为 0）")
    return _parse_ascii_stl(data, label=label, cancel_check=cancel_check)


# ---------------------------------------------------------------------------
# PLY（ASCII / 二进制小端 / 二进制大端）
# ---------------------------------------------------------------------------

_PLY_AXES: tuple[str, ...] = ("x", "y", "z")
_PLY_NORMALS: tuple[str, ...] = ("nx", "ny", "nz")
_PLY_COLOR_NAMES: frozenset[str] = frozenset(
    {
        "red",
        "green",
        "blue",
        "alpha",
        "diffuse_red",
        "diffuse_green",
        "diffuse_blue",
        "r",
        "g",
        "b",
        "a",
    }
)
_PLY_UV_NAMES: frozenset[str] = frozenset(
    {"u", "v", "s", "t", "tx", "ty", "texture_u", "texture_v", "texture_s", "texture_t"}
)


def _ply_extra_attribute_hint(vertex: Any, face: Any) -> bool:
    names = {str(prop.name).lower() for prop in vertex.properties}
    names |= {str(prop.name).lower() for prop in face.properties}
    return bool(names & _PLY_COLOR_NAMES) or bool(names & _PLY_UV_NAMES)


def parse_ply_geometry(
    data: bytes,
    *,
    label: str = "model.ply",
    warnings: list[str] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> ModelGeometry:
    """从 ASCII / 二进制 PLY 提取三角网格（多边形面按扇形三角化）。"""

    sink = warnings if warnings is not None else []
    fmt, elements, body, vertex, face, face_prop = _parse_ply_header(data, label=label)
    ascii_tokens = _ply_check_minimum(fmt, elements, body, label=label)
    vertex_count = vertex.count
    normal_names = set(_PLY_NORMALS)
    normals_present = all(
        any((not prop.is_list) and prop.name == name for prop in vertex.properties)
        for name in _PLY_NORMALS
    )
    positions = [[0.0, 0.0, 0.0] for _ in range(vertex_count)]
    raw_normals = [[0.0, 0.0, 0.0] for _ in range(vertex_count)]
    triangle_indices: list[int] = []
    face_count = 0
    face_prop_name = face_prop.name

    def validate_face(indices: Sequence[int], face_index: int) -> None:
        nonlocal face_count
        if len(indices) < 3:
            raise ModelConvertError(
                f"{label} 的 PLY face[{face_index}] 仅含 {len(indices)} 个顶点（至少需要 3 个）"
            )
        for vertex_index in indices:
            if vertex_index < 0 or vertex_index >= vertex_count:
                raise ModelConvertError(
                    f"{label} 的 PLY face[{face_index}] 含越界顶点索引 {vertex_index}"
                    f"（vertex 数量为 {vertex_count}）"
                )
        for corner in range(1, len(indices) - 1):
            triangle_indices.extend((indices[0], indices[corner], indices[corner + 1]))
        face_count += 1

    if fmt == "ascii":
        tokens = ascii_tokens or []
        position = 0

        def next_token(what: str) -> str:
            nonlocal position
            if position >= len(tokens):
                raise ModelConvertError(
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
                    value = float(token)
                except ValueError as exc:
                    raise ModelConvertError(
                        f"{label} 的 PLY {what} 不是合法数值: {token!r}"
                    ) from exc
                if not math.isfinite(value):
                    raise ModelConvertError(f"{label} 的 PLY {what} 不是有限数值: {token!r}")
                return value
            try:
                return int(token)
            except ValueError as exc:
                raise ModelConvertError(f"{label} 的 PLY {what} 不是合法整数: {token!r}") from exc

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
                        if element.name == "vertex" and (
                            prop.name in _PLY_AXES or prop.name in normal_names
                        ):
                            coords[prop.name] = float(value)
                        continue
                    assert prop.count_type is not None and prop.item_type is not None
                    count = read_ascii(prop.count_type, f"{where} 的列表长度")
                    assert isinstance(count, int)
                    if count < 0:
                        raise ModelConvertError(f"{label} 的 PLY {where} 列表长度为负: {count}")
                    if count > len(tokens) - position:
                        raise ModelConvertError(
                            f"{label} 的 PLY {where} 列表长度 {count} 超出剩余数据"
                        )
                    track_face = element.name == "face" and prop.name == face_prop_name
                    indices: list[int] = []
                    for item_index in range(count):
                        value = read_ascii(prop.item_type, f"{where}[{item_index}]")
                        if track_face:
                            indices.append(int(value))
                    if track_face:
                        validate_face(indices, record_index)
                if element.name == "vertex":
                    positions[record_index] = [coords["x"], coords["y"], coords["z"]]
                    if normals_present:
                        raw_normals[record_index] = [coords["nx"], coords["ny"], coords["nz"]]
        if position != len(tokens):
            raise ModelConvertError(
                f"{label} 的 PLY 数据末尾存在 {len(tokens) - position} 个多余数值"
            )
    else:
        endian = "<" if fmt == "binary_little_endian" else ">"
        cursor = 0
        body_length = len(body)

        def read_binary(prop_type: str, what: str) -> float | int:
            nonlocal cursor
            char, size, is_float = _PLY_TYPES[prop_type]
            if cursor + size > body_length:
                raise ModelConvertError(
                    f"{label} 的 PLY 二进制数据不足：读取 {what} 时已到末尾（文件可能被截断）"
                )
            value = struct.unpack_from(endian + char, body, cursor)[0]
            cursor += size
            return float(value) if is_float else int(value)

        for element in elements:
            for record_index in range(element.count):
                if record_index % 4096 == 0:
                    _check_cancel(cancel_check)
                coords = {}
                for prop in element.properties:
                    where = f"{element.name}[{record_index}].{prop.name}"
                    if not prop.is_list:
                        assert prop.scalar_type is not None
                        value = read_binary(prop.scalar_type, where)
                        if element.name == "vertex" and (
                            prop.name in _PLY_AXES or prop.name in normal_names
                        ):
                            coords[prop.name] = float(value)
                        continue
                    assert prop.count_type is not None and prop.item_type is not None
                    count = read_binary(prop.count_type, f"{where} 的列表长度")
                    assert isinstance(count, int)
                    if count < 0:
                        raise ModelConvertError(f"{label} 的 PLY {where} 列表长度为负: {count}")
                    item_size = _PLY_TYPES[prop.item_type][1]
                    if count * item_size > body_length - cursor:
                        raise ModelConvertError(
                            f"{label} 的 PLY {where} 列表长度 {count} 超出剩余数据"
                        )
                    track_face = element.name == "face" and prop.name == face_prop_name
                    indices = []
                    for item_index in range(count):
                        value = read_binary(prop.item_type, f"{where}[{item_index}]")
                        if track_face:
                            indices.append(int(value))
                    if track_face:
                        validate_face(indices, record_index)
                if element.name == "vertex":
                    positions[record_index] = [coords["x"], coords["y"], coords["z"]]
                    if normals_present:
                        raw_normals[record_index] = [coords["nx"], coords["ny"], coords["nz"]]
        if cursor != body_length:
            raise ModelConvertError(
                f"{label} 的 PLY 二进制数据末尾存在 {body_length - cursor} 个多余字节"
            )

    if face_count == 0 or not triangle_indices:
        raise ModelConvertError(f"{label} 的 PLY 不包含任何三角面")
    position_tuples: list[Vec3] = []
    for index, (x, y, z) in enumerate(positions):
        if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
            raise ModelConvertError(f"{label} 的 PLY vertex[{index}] 含非有限坐标")
        position_tuples.append((x, y, z))
    computed = compute_smooth_normals(position_tuples, triangle_indices)
    normals: list[Vec3] = []
    for index, raw_normal in enumerate(raw_normals):
        if normals_present:
            unit = _normalise(raw_normal[0], raw_normal[1], raw_normal[2])
            normals.append(unit if unit is not None else computed[index])
        else:
            normals.append(computed[index])
    if _ply_extra_attribute_hint(vertex, face):
        sink.append("已忽略 PLY 的顶点颜色/纹理坐标等属性（输出仅保留几何与材质基色）")
    header_blob = data.split(b"end_header", 1)[0]
    if b"TextureFile" in header_blob:
        sink.append("PLY 引用了外部纹理文件 TextureFile，已忽略（输出仅保留几何与材质基色）")
    geometry = ModelGeometry(
        primitives=[
            Primitive(
                positions=position_tuples,
                normals=normals,
                indices=triangle_indices,
            )
        ]
    )
    geometry.validate()
    return geometry


# ---------------------------------------------------------------------------
# FBX（二进制 / ASCII，仅提取 Geometry）
# ---------------------------------------------------------------------------


def parse_fbx_geometry(
    data: bytes,
    *,
    label: str = "model.fbx",
    warnings: list[str] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> ModelGeometry:
    """从 FBX 提取 Geometry 网格（不应用节点层级/局部变换，材质按基色近似）。"""

    sink = warnings if warnings is not None else []
    if data.startswith(_FBX_BINARY_PREFIX):
        nodes = _parse_fbx_binary(data, label=label)
    else:
        nodes = _parse_fbx_ascii(data, label=label)
    objects = next((node for node in nodes if node.name == "Objects"), None)
    if objects is None:
        raise ModelConvertError(f"{label} 缺少 Objects 节点，不是有效的 FBX")

    materials: list[tuple[str, tuple[float, float, float, float]]] = []
    raw_meshes: list[tuple[list[Vec3], list[int]]] = []
    skipped_geometry = 0
    tick = 0
    for node in objects.children:
        tick += 1
        if tick % 64 == 0:
            _check_cancel(cancel_check)
        if node.name == "Material":
            raw_name = node.props[1] if len(node.props) > 1 else None
            name = _fbx_clean_name(raw_name, f"material_{len(materials)}")
            materials.append((name, _fbx_material_color(node)))
            continue
        if node.name != "Geometry":
            continue
        vert_node = next((child for child in node.children if child.name == "Vertices"), None)
        poly_node = next(
            (child for child in node.children if child.name == "PolygonVertexIndex"), None
        )
        if vert_node is None or poly_node is None:
            skipped_geometry += 1
            continue
        raw_vertices = _fbx_numeric_values(vert_node)
        if not raw_vertices:
            raise ModelConvertError(f"{label} 的 Geometry 含空的 Vertices 数组")
        if len(raw_vertices) % 3 != 0:
            raise ModelConvertError(
                f"{label} 的 Geometry Vertices 数量 {len(raw_vertices)} 不是 3 的倍数"
            )
        positions: list[Vec3] = []
        for start in range(0, len(raw_vertices), 3):
            x = float(raw_vertices[start])
            y = float(raw_vertices[start + 1])
            z = float(raw_vertices[start + 2])
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                raise ModelConvertError(f"{label} 的 Geometry Vertices 含非有限坐标")
            positions.append((x, y, z))
            tick += 1
            if tick % 16_384 == 0:
                _check_cancel(cancel_check)
        local_vertices = len(positions)
        raw_indices = _fbx_numeric_values(poly_node)
        if not raw_indices:
            raise ModelConvertError(f"{label} 的 Geometry PolygonVertexIndex 为空，无法构建网格")
        indices: list[int] = []
        corners: list[int] = []
        for item in raw_indices:
            if isinstance(item, float):
                if not item.is_integer():
                    raise ModelConvertError(f"{label} 的 PolygonVertexIndex 含非整数索引 {item!r}")
                index = int(item)
            else:
                index = int(item)
            if index < 0:
                point = -index - 1
                if point >= local_vertices:
                    raise ModelConvertError(f"{label} 的 PolygonVertexIndex 含越界顶点索引 {index}")
                corners.append(point)
                if len(corners) < 3:
                    raise ModelConvertError(
                        f"{label} 的多边形仅含 {len(corners)} 个顶点（至少需要 3 个）"
                    )
                for corner in range(1, len(corners) - 1):
                    indices.extend((corners[0], corners[corner], corners[corner + 1]))
                corners = []
            else:
                if index >= local_vertices:
                    raise ModelConvertError(f"{label} 的 PolygonVertexIndex 含越界顶点索引 {index}")
                corners.append(index)
            tick += 1
            if tick % 16_384 == 0:
                _check_cancel(cancel_check)
        if corners:
            raise ModelConvertError(
                f"{label} 的 PolygonVertexIndex 最后一个多边形未以负索引闭合"
                "（文件可能被截断或已损坏）"
            )
        if not indices:
            raise ModelConvertError(f"{label} 的 Geometry 不包含任何三角面")
        raw_meshes.append((positions, indices))

    if not raw_meshes:
        raise ModelConvertError(
            f"{label} 中未找到包含 Vertices 与 PolygonVertexIndex 的网格 Geometry"
        )
    if skipped_geometry:
        sink.append(
            f"已忽略 {skipped_geometry} 个不含 Vertices/PolygonVertexIndex 的非网格 FBX "
            "Geometry（如 Shape/线框）"
        )
    sink.append(
        "FBX 导入仅提取 Geometry 局部网格坐标：未应用节点层级/局部变换"
        "（Lcl Translation/Rotation/Scaling）、未保留贴图/UV/动画"
    )
    if len(materials) == 1:
        material = Material(base_color=materials[0][1], name=materials[0][0])
        sink.append(f"FBX 材质基色取自唯一材质 {materials[0][0]!r}（未按面映射材质）")
    elif len(materials) > 1:
        material = Material()
        sink.append(f"FBX 含 {len(materials)} 个材质，未按面映射材质，统一使用默认白色基色")
    else:
        material = Material()
    primitives: list[Primitive] = []
    for positions, indices in raw_meshes:
        normals = compute_smooth_normals(positions, indices)
        primitives.append(
            Primitive(
                positions=positions,
                normals=normals,
                indices=indices,
                material=Material(base_color=material.base_color, name=material.name),
            )
        )
    geometry = ModelGeometry(primitives=primitives)
    geometry.validate()
    return geometry


# ---------------------------------------------------------------------------
# 统一模型读取
# ---------------------------------------------------------------------------


def load_model_file(
    path: Path,
    *,
    allowed_root: Path | None,
    base_dir: Path | None,
    label: str | None = None,
    warnings: list[str] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> ModelGeometry:
    """读取受支持的模型文件并返回 ``ModelGeometry``（已应用内部节点变换）。

    ``allowed_root``/``base_dir`` 用于 glTF/OBJ 外部相对资源的安全解析：资源必须
    位于 ``allowed_root`` 内；单个文件输入时 ``allowed_root`` 取其所在目录。
    """

    sink = warnings if warnings is not None else []
    name = label or path.name
    suffix = path.suffix.lower()
    data = _read_bytes(path, name)
    if suffix == ".glb":
        return parse_glb_bytes(
            data,
            label=name,
            allowed_root=allowed_root,
            base_dir=base_dir,
            warnings=sink,
            cancel_check=cancel_check,
        )
    if suffix == ".gltf":
        return parse_gltf_text(
            _decode_utf8(data, name),
            label=name,
            allowed_root=allowed_root,
            base_dir=base_dir,
            warnings=sink,
            cancel_check=cancel_check,
        )
    if suffix == ".obj":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        return parse_obj_text(
            text,
            label=name,
            allowed_root=allowed_root,
            base_dir=base_dir,
            warnings=sink,
            cancel_check=cancel_check,
        )
    if suffix == ".stl":
        return parse_stl_geometry(data, label=name, cancel_check=cancel_check)
    if suffix == ".ply":
        return parse_ply_geometry(data, label=name, warnings=sink, cancel_check=cancel_check)
    if suffix == ".fbx":
        return parse_fbx_geometry(data, label=name, warnings=sink, cancel_check=cancel_check)
    raise ModelConvertError(
        f"不支持的模型文件类型: {suffix or '<无扩展名>'}（仅支持 .glb/.gltf/.obj/.fbx/.stl/.ply）"
    )


# ---------------------------------------------------------------------------
# 变换矩阵：列主序 4x4 = ENU→ECEF × R(heading, pitch, roll) × scale
# ---------------------------------------------------------------------------


def _rot_x(angle: float) -> tuple[float, ...]:
    c, s = math.cos(angle), math.sin(angle)
    return (1.0, 0.0, 0.0, 0.0, c, -s, 0.0, s, c)


def _rot_y(angle: float) -> tuple[float, ...]:
    c, s = math.cos(angle), math.sin(angle)
    return (c, 0.0, s, 0.0, 1.0, 0.0, -s, 0.0, c)


def _rot_z(angle: float) -> tuple[float, ...]:
    c, s = math.cos(angle), math.sin(angle)
    return (c, -s, 0.0, s, c, 0.0, 0.0, 0.0, 1.0)


def _mul3(left: tuple[float, ...], right: tuple[float, ...]) -> tuple[float, ...]:
    """行主序 3x3 矩阵乘法（9 个元素）。"""

    return tuple(
        sum(left[row * 3 + item] * right[item * 3 + column] for item in range(3))
        for row in range(3)
        for column in range(3)
    )


def enu_rotation_matrix(heading: float, pitch: float, roll: float) -> tuple[float, ...]:
    """生成 ENU 局部坐标系下的旋转矩阵（行主序 9 元素），角度单位为度。

    约定（与三维/航测习惯一致）：

    * ``heading``：绕 +Z（Up）旋转，正值从北向东（俯视顺时针）；
    * ``pitch``：绕 +X（East）旋转，正值机头/北向抬高（北→上）；
    * ``roll``：绕 +Y（North）旋转，正值右翼（东）下压（东→下）；
    * 旋转顺序为 ``Rz(-heading) @ Rx(pitch) @ Ry(roll)``（先 roll、再 pitch、后 heading）。
    """

    heading_rad = math.radians(heading)
    pitch_rad = math.radians(pitch)
    roll_rad = math.radians(roll)
    return _mul3(
        _mul3(_rot_z(-heading_rad), _rot_x(pitch_rad)),
        _rot_y(roll_rad),
    )


def mat4_multiply(left: Sequence[float], right: Sequence[float]) -> list[float]:
    """列主序 4x4 矩阵乘法：返回 ``left @ right``（16 个元素）。"""

    result = [0.0] * 16
    for column in range(4):
        for row in range(4):
            result[column * 4 + row] = sum(
                left[item * 4 + row] * right[column * 4 + item] for item in range(4)
            )
    return result


def compose_root_transform(
    lng: float,
    lat: float,
    alt: float = 0.0,
    *,
    heading: float = 0.0,
    pitch: float = 0.0,
    roll: float = 0.0,
    scale: float = 1.0,
) -> list[float]:
    """生成 3D Tiles ``root.transform``（列主序 16 数）。

    glTF 内容为 Y-up；3D Tiles 运行时先按约定把 glTF 转为 Z-up
    （``(x, y, z) -> (x, -z, y)``，即 ENU 的东/北/上），再应用本矩阵。因此矩阵
    线性部分为 ``ENU→ECEF 旋转 @ (R(heading,pitch,roll) × scale)``，平移分量为
    ``(lng, lat, alt)`` 的 ECEF 坐标。``heading=pitch=roll=0`` 且 ``scale=1`` 时与
    :func:`model3d.enu_to_ecef_transform` 完全一致。
    """

    for name, value in (
        ("lng", lng),
        ("lat", lat),
        ("alt", alt),
        ("heading", heading),
        ("pitch", pitch),
        ("roll", roll),
        ("scale", scale),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ModelConvertError(f"{name} 必须是有限数值")
        if not math.isfinite(float(value)):
            raise ModelConvertError(f"{name} 必须是有限数值")
    if not (-180.0 <= lng <= 180.0 and -90.0 <= lat <= 90.0):
        raise ModelConvertError("lng/lat 超出 WGS84 经纬度范围")
    if scale <= 0:
        raise ModelConvertError("scale 必须大于 0")

    base = enu_to_ecef_transform(float(lng), float(lat), float(alt))
    rotation = enu_rotation_matrix(float(heading), float(pitch), float(roll))
    reach = float(scale)
    linear = (
        rotation[0] * reach,
        rotation[3] * reach,
        rotation[6] * reach,
        0.0,
        rotation[1] * reach,
        rotation[4] * reach,
        rotation[7] * reach,
        0.0,
        rotation[2] * reach,
        rotation[5] * reach,
        rotation[8] * reach,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    )
    if rotation == (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0) and reach == 1.0:
        return [float(value) for value in base]
    return mat4_multiply(base, linear)


def apply_transform(matrix: Sequence[float], x: float, y: float, z: float) -> Vec3:
    """对点应用列主序 4x4 变换（含平移）。"""

    return (
        matrix[0] * x + matrix[4] * y + matrix[8] * z + matrix[12],
        matrix[1] * x + matrix[5] * y + matrix[9] * z + matrix[13],
        matrix[2] * x + matrix[6] * y + matrix[10] * z + matrix[14],
    )


def _gltf_point_to_enu(x: float, y: float, z: float) -> Vec3:
    """glTF Y-up→3D Tiles Z-up（ENU 东/北/上）约定：``(x, y, z) -> (x, -z, y)``。"""

    return (x, -z, y)


def compute_geodetic_bounds(
    geometry: ModelGeometry,
    transform: Sequence[float],
) -> ModelBounds:
    """由模型局部 AABB 角点经完整变换换算 WGS84 范围、高程范围与中心。"""

    positions = [point for primitive in geometry.primitives for point in primitive.positions]
    if not positions:
        raise ModelConvertError("模型不包含任何顶点，无法计算空间范围")
    min_x = min(point[0] for point in positions)
    max_x = max(point[0] for point in positions)
    min_y = min(point[1] for point in positions)
    max_y = max(point[1] for point in positions)
    min_z = min(point[2] for point in positions)
    max_z = max(point[2] for point in positions)
    lons: list[float] = []
    lats: list[float] = []
    alts: list[float] = []
    for x in (min_x, max_x):
        for y in (min_y, max_y):
            for z in (min_z, max_z):
                enu = _gltf_point_to_enu(x, y, z)
                ecef = apply_transform(transform, enu[0], enu[1], enu[2])
                geodetic = ecef_to_geodetic(ecef[0], ecef[1], ecef[2])
                if geodetic is None:
                    continue
                lat, lon, alt = geodetic
                lats.append(lat)
                lons.append(lon)
                alts.append(alt)
    if not lons:
        raise ModelConvertError("无法将模型包围盒角点换算为 WGS84 坐标")
    west, east = min(lons), max(lons)
    south, north = min(lats), max(lats)
    min_height, max_height = min(alts), max(alts)
    bbox = (west, south, east, north)
    center = ((west + east) / 2.0, (south + north) / 2.0, (min_height + max_height) / 2.0)
    return ModelBounds(
        bbox=bbox,
        min_height=min_height,
        max_height=max_height,
        center=center,
        gltf_bbox_min=(min_x, min_y, min_z),
        gltf_bbox_max=(max_x, max_y, max_z),
    )


def build_model_tileset(
    model_uri: str,
    *,
    transform: Sequence[float],
    bounds: ModelBounds,
    geometric_error: float = 0.0,
) -> dict[str, Any]:
    """生成 3D Tiles 1.1 单模型封装 ``tileset.json``（Y-up glTF + root.transform）。"""

    if not (math.isfinite(geometric_error) and geometric_error >= 0.0):
        raise ModelConvertError("geometricError 必须是有限非负数")
    west, south, east, north = bounds.bbox
    region = [
        math.radians(west),
        math.radians(south),
        math.radians(east),
        math.radians(north),
        float(bounds.min_height),
        float(bounds.max_height),
    ]
    return {
        "asset": {"version": "1.1", "generator": "gis-processor toolbox_model_to_3dtiles"},
        "geometricError": float(geometric_error),
        "root": {
            "transform": [float(value) for value in transform],
            "boundingVolume": {"region": region},
            "geometricError": 0.0,
            "refine": "ADD",
            "content": {"uri": model_uri},
        },
    }


# ---------------------------------------------------------------------------
# 网格简化（顶点聚类近似）
# ---------------------------------------------------------------------------


def _cluster_primitive(
    primitive: Primitive,
    cell: float,
) -> tuple[list[Vec3], list[Vec3], list[int]]:
    """按均匀体素聚类顶点并重建三角面；返回 (positions, normals, indices)。"""

    positions = primitive.positions
    normals = primitive.normals
    min_x = min(point[0] for point in positions)
    min_y = min(point[1] for point in positions)
    min_z = min(point[2] for point in positions)
    key_to_new: dict[tuple[int, int, int], int] = {}
    remap: list[int] = []
    sums: list[list[float]] = []
    normal_sums: list[list[float]] = []
    counts: list[int] = []
    for index, (x, y, z) in enumerate(positions):
        key = (
            math.floor((x - min_x) / cell),
            math.floor((y - min_y) / cell),
            math.floor((z - min_z) / cell),
        )
        new_index = key_to_new.get(key)
        if new_index is None:
            new_index = len(sums)
            key_to_new[key] = new_index
            sums.append([0.0, 0.0, 0.0])
            normal_sums.append([0.0, 0.0, 0.0])
            counts.append(0)
        remap.append(new_index)
        target = sums[new_index]
        target[0] += x
        target[1] += y
        target[2] += z
        normal = normals[index]
        normal_target = normal_sums[new_index]
        normal_target[0] += normal[0]
        normal_target[1] += normal[1]
        normal_target[2] += normal[2]
        counts[new_index] += 1

    clustered_positions: list[Vec3] = [
        (total[0] / counts[i], total[1] / counts[i], total[2] / counts[i])
        for i, total in enumerate(sums)
    ]
    clustered_normals: list[Vec3 | None] = [
        _normalise(total[0], total[1], total[2]) for total in normal_sums
    ]
    triangles: list[int] = []
    source_indices = primitive.indices
    for offset in range(0, len(source_indices) - 2, 3):
        a = remap[source_indices[offset]]
        b = remap[source_indices[offset + 1]]
        c = remap[source_indices[offset + 2]]
        if a in (b, c) or b == c:
            continue
        face = _face_normal(clustered_positions[a], clustered_positions[b], clustered_positions[c])
        if face is None:
            continue
        triangles.extend((a, b, c))

    smooth = compute_smooth_normals(clustered_positions, triangles) if triangles else []
    resolved_normals: list[Vec3] = []
    for index, normal in enumerate(clustered_normals):
        if normal is not None:
            resolved_normals.append(normal)
        elif index < len(smooth):
            resolved_normals.append(smooth[index])
        else:
            resolved_normals.append((0.0, 0.0, 1.0))
    return clustered_positions, resolved_normals, triangles


def _simplify_primitive(
    primitive: Primitive,
    target: int,
    cancel_check: Callable[[], None] | None,
) -> tuple[Primitive, int, bool]:
    """对单个图元做顶点聚类简化，返回 (新图元, 三角面数, 是否达到目标)。"""

    triangle_total = len(primitive.indices) // 3
    if triangle_total <= 1 or target >= triangle_total:
        return primitive, triangle_total, True
    positions = primitive.positions
    extents = [
        max(point[axis] for point in positions) - min(point[axis] for point in positions)
        for axis in range(3)
    ]
    diagonal = math.sqrt(sum(extent * extent for extent in extents))
    if not math.isfinite(diagonal) or diagonal <= 0.0:
        return primitive, triangle_total, False
    low = diagonal * 1e-6
    high = diagonal * 2.0
    best_ok: tuple[list[Vec3], list[Vec3], list[int]] | None = None
    best_ok_triangles = -1
    best_over: tuple[list[Vec3], list[Vec3], list[int]] | None = None
    best_over_triangles = triangle_total + 1
    for step in range(26):
        if step % 4 == 0:
            _check_cancel(cancel_check)
        cell = math.sqrt(low * high)
        new_positions, new_normals, new_indices = _cluster_primitive(primitive, cell)
        triangles = len(new_indices) // 3
        if triangles == 0:
            high = cell
            continue
        if triangles <= target:
            if triangles > best_ok_triangles:
                best_ok = (new_positions, new_normals, new_indices)
                best_ok_triangles = triangles
            high = cell
        else:
            if triangles < best_over_triangles:
                best_over = (new_positions, new_normals, new_indices)
                best_over_triangles = triangles
            low = cell
    material = Material(base_color=primitive.material.base_color, name=primitive.material.name)
    # 在“不超过目标”和“超过目标但更接近”两个候选里选与目标三角面数最接近者，
    # 避免为满足“<= target”而把模型过度抽稀（如 12 → 4 而目标是 11）。
    chosen: tuple[list[Vec3], list[Vec3], list[int]] | None = None
    chosen_triangles = 0
    met = False
    if best_ok is not None and best_over is not None:
        if target - best_ok_triangles <= best_over_triangles - target:
            chosen, chosen_triangles, met = best_ok, best_ok_triangles, True
        else:
            chosen, chosen_triangles, met = best_over, best_over_triangles, False
    elif best_ok is not None:
        chosen, chosen_triangles, met = best_ok, best_ok_triangles, True
    elif best_over is not None and best_over_triangles < triangle_total:
        chosen, chosen_triangles, met = best_over, best_over_triangles, False
    if chosen is None:
        return primitive, triangle_total, False
    new_positions, new_normals, new_indices = chosen
    return (
        Primitive(
            positions=new_positions,
            normals=new_normals,
            indices=new_indices,
            material=material,
        ),
        chosen_triangles,
        met,
    )


def simplify_geometry(
    geometry: ModelGeometry,
    ratio: float,
    *,
    cancel_check: Callable[[], None] | None = None,
) -> tuple[ModelGeometry, SimplifyReport]:
    """按 ``simplifyRatio`` 做顶点聚类近似简化（仅用于 ``0.05 <= ratio < 1``）。

    说明：这是纯 Python 的近似降面（体素聚类合并顶点 + 丢弃退化面），不是
    QEM 级别的工业简化；当模型过于简单或拓扑受限而无法达到目标比例时，会保留
    可得到的最接近结果并写入 warnings（不假装达到目标）。
    """

    if isinstance(ratio, bool) or not isinstance(ratio, (int, float)):
        raise ModelConvertError("simplifyRatio 必须是数值")
    ratio_value = float(ratio)
    if not (math.isfinite(ratio_value) and 0.05 <= ratio_value <= 1.0):
        raise ModelConvertError("simplifyRatio 必须在 0.05..1.0 之间")
    original_triangles = geometry.triangle_count
    if original_triangles <= 0:
        raise ModelConvertError("模型不包含可简化的三角面")
    if ratio_value >= 1.0:
        return geometry, SimplifyReport(
            ratio=1.0,
            original_triangles=original_triangles,
            target_triangles=original_triangles,
            triangle_count=original_triangles,
            vertex_count=geometry.vertex_count,
            applied=False,
        )
    new_primitives: list[Primitive] = []
    target_total = 0
    achieved_total = 0
    all_met = True
    for primitive in geometry.primitives:
        triangle_total = len(primitive.indices) // 3
        if triangle_total > 1:
            target = min(
                triangle_total - 1,
                max(1, round(triangle_total * ratio_value)),
            )
        else:
            target = triangle_total
        target_total += target
        new_primitive, new_triangles, met = _simplify_primitive(primitive, target, cancel_check)
        new_primitives.append(new_primitive)
        achieved_total += new_triangles
        all_met = all_met and met
    simplified = ModelGeometry(primitives=new_primitives)
    try:
        simplified.validate()
    except ModelConvertError:
        return geometry, SimplifyReport(
            ratio=ratio_value,
            original_triangles=original_triangles,
            target_triangles=target_total,
            triangle_count=original_triangles,
            vertex_count=geometry.vertex_count,
            applied=False,
            warnings=("简化结果未通过几何一致性校验，已保留原始几何",),
        )
    applied = simplified.triangle_count < original_triangles
    warnings: list[str] = []
    if not applied:
        warnings.append(
            f"网格简化未产生有效降面（原始 {original_triangles} 个三角面、目标约 "
            f"{target_total} 个），已保留原始几何"
        )
    elif not all_met:
        warnings.append(
            f"网格简化未完全达到目标比例 simplifyRatio={ratio_value:g}：目标约 "
            f"{target_total} 个三角面、实际 {simplified.triangle_count} 个"
            "（模型过于简单或拓扑受限，采用顶点聚类近似）"
        )
    else:
        warnings.append(
            f"网格简化采用顶点聚类近似实现：{original_triangles} → "
            f"{simplified.triangle_count} 个三角面（目标约 {target_total} 个）"
        )
    return simplified, SimplifyReport(
        ratio=ratio_value,
        original_triangles=original_triangles,
        target_triangles=target_total,
        triangle_count=simplified.triangle_count,
        vertex_count=simplified.vertex_count,
        applied=applied,
        warnings=tuple(warnings),
    )


# ---------------------------------------------------------------------------
# 源纹理引用检测（仅用于告警，不参与转换）
# ---------------------------------------------------------------------------


def _glb_json_payload(data: bytes) -> Mapping[str, Any] | None:
    if len(data) < 20 or data[:4] != b"glTF":
        return None
    try:
        chunk_length, chunk_type = struct.unpack_from("<I4s", data, 12)
        if chunk_type != b"JSON" or 20 + chunk_length > len(data):
            return None
        payload = json.loads(data[20 : 20 + chunk_length].decode("utf-8").rstrip("\x00 \t\r\n"))
    except (struct.error, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    return payload if isinstance(payload, Mapping) else None


def _has_image_or_texture(payload: Mapping[str, Any]) -> bool:
    for key in ("images", "textures"):
        value = payload.get(key)
        if isinstance(value, (list, tuple)) and value:
            return True
    return False


def source_has_textures(path: Path) -> bool:
    """检测源模型是否引用了纹理/图像（当前管线不保留贴图，仅用于明确告警）。"""

    suffix = path.suffix.lower()
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if suffix in (".glb", ".gltf"):
        if suffix == ".glb":
            payload = _glb_json_payload(data)
        else:
            try:
                loaded = json.loads(data.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                return False
            payload = loaded if isinstance(loaded, Mapping) else None
        return payload is not None and _has_image_or_texture(payload)
    if suffix == ".obj":
        text = _decode_text_fallback(data)
        for line in text.splitlines():
            stripped = line.strip()
            lower = stripped.lower()
            if lower.startswith("map_"):
                return True
            if lower.startswith("mtllib "):
                for token in stripped.split()[1:]:
                    try:
                        candidate = (path.parent / token).resolve()
                        if not candidate.is_relative_to(path.parent.resolve()):
                            continue
                        if candidate.is_symlink() or not candidate.is_file():
                            continue
                        mtl_text = candidate.read_text(encoding="utf-8", errors="replace")
                    except (OSError, ValueError):
                        continue
                    if any(
                        entry.strip().lower().startswith("map_") for entry in mtl_text.splitlines()
                    ):
                        return True
        return False
    if suffix == ".fbx":
        return b"Texture" in data or b"Video" in data
    if suffix == ".ply":
        header = data.split(b"end_header", 1)[0]
        return b"TextureFile" in header
    return False


__all__ = [
    "MODEL_SUFFIX_PRIORITY",
    "SUPPORTED_MODEL_SUFFIXES",
    "ModelBounds",
    "SimplifyReport",
    "apply_transform",
    "build_model_tileset",
    "compose_root_transform",
    "compute_geodetic_bounds",
    "compute_smooth_normals",
    "enu_rotation_matrix",
    "load_model_file",
    "mat4_multiply",
    "parse_fbx_geometry",
    "parse_ply_geometry",
    "parse_stl_geometry",
    "simplify_geometry",
    "source_has_textures",
    "write_glb",
]
