"""三维模型格式转换的纯 Python 解析/写出库（``convert_model_3d`` 的核心实现）。

本模块不依赖 GDAL、numpy、trimesh、pygltflib 或任何外部命令，只使用标准库，
负责：

- 读取单文件 ``.glb`` / ``.gltf`` / ``.obj``，以及已经由
  :func:`gis_processor.security.archive.safe_extract_zip` 安全解包的 ZIP 目录：
  包内可以是 3D Tiles（``tileset.json`` + ``.b3dm``/``.glb``/``.gltf`` 瓦片）
  或单个独立模型；
- 读取 glTF 2.x（GLB 或 JSON）：缓冲/accessor（含 ``byteStride``、全部组件类型
  与 ``normalized``）、节点层级（``matrix`` 或 TRS）、三角形图元（``mode=4``）、
  多图元/多材质、缺失法线自动计算、无索引几何；**忽略**纹理/UV/颜色属性/蒙皮/
  变形目标；拒绝 Draco/meshopt 压缩、外部 URL、绝对路径与路径穿越 URI；
- 读取 OBJ 文本（``v``/``vt``/``vn``/``f``，正负索引，多边形扇形三角化），
  可选解析同一解包目录内的 ``mtllib``/``usemtl`` 与 ``Kd`` 漫反射颜色；
- 写出 GLB（glTF 2.0 二进制，POSITION/NORMAL/indices，多材质）、自包含 GLTF
  （buffer 为 ``data:application/octet-stream;base64,...``）、纯几何 OBJ
  （``v``/``vn``/``f``，三角面）以及单模型 3D Tiles 1.1 封装（``tileset.json``
  + ``model.glb``）；
- 统一的坐标轴/缩放语义，见下。

坐标轴与缩放语义（与算子契约一致）
----------------------------------

- 源上轴：独立 ``.glb``/``.gltf``/``.obj``（含 ZIP 内独立模型）一律视为 **Y-up**；
  3D Tiles 包取 ``tileset.json`` 的 ``asset.gltfUpAxis``（缺省 ``Y``，仅接受
  ``Y``/``Z``）。DCC 常见的 Z-up OBJ 不做自动猜测，需要时显式传 ``upAxis="Y"``
  仅用于保持/声明输出上轴；坐标轴旋转只依据“源上轴 → 目标上轴”。
- 目标上轴：``glb``/``gltf``/``obj`` 为参数 ``upAxis`` 或默认 ``Y``；
  ``3dtiles`` 非复制路径同样为 ``upAxis`` 或默认 ``Y``，且输出
  ``tileset.json`` 在目标上轴为 ``Z`` 时写入 ``asset.gltfUpAxis="Z"``（Y 时省略，
  默认 Y），从而查看器无需再次旋转；``3dtiles`` 复制路径保持源包不变。
- 旋转：Y-up → Z-up：``(x, y, z) -> (x, -z, y)``；Z-up → Y-up：
  ``(x, y, z) -> (x, z, -y)``；位置与法线同时旋转（均为纯旋转，绕序不变）。
- 缩放：有限且 ``> 0`` 的均匀缩放，在节点变换之后作用于位置；法线只做归一化。
- 3D Tiles 复制路径：目标为 ``3dtiles``、``scale == 1``、``upAxis`` 缺省或
  ``"Y"``、源 ``gltfUpAxis == "Y"`` 时，原样复制包根目录（``tileset.json``
  所在目录）内全部普通文件，不解码几何、不重写 tileset。
- 其余 3D Tiles 源（目标非 ``3dtiles``，或要求缩放/改轴，或源 ``gltfUpAxis``
  非 Y）从包内 ``.b3dm``/``.glb``/``.gltf`` 瓦片内容提取几何后合并转换；
  ``.pnts``/``.i3dm`` 等非三角网格内容在存在可转换内容时忽略并给出 warning，
  否则失败。

计数与元数据口径
----------------

- ``vertexCount`` 为实际写出的顶点总数（各图元 ``POSITION``/``v`` 数量之和；
  OBJ 输入无显式法线时同一 ``v`` 在三角形间共享，带显式法线时按
  ``(v, vn)`` 去重，均为实际输出顶点数）；
- ``triangleCount`` = 索引数 / 3；``meshCount`` 为写出网格数（单模型输出为 1，
  复制路径为 0）；``primitiveCount`` 为图元数（OBJ 输出合并为单图元，但计数仍按
  几何统计）；``materialCount`` 为按 ``(name, baseColorFactor)`` 去重后的材质数；
- ``fileFormats``：GLB/GLTF/OBJ 输出为模型格式 ``["glb"]``/``["gltf"]``/``["obj"]``；
  单模型 3D Tiles 输出沿用 ``package_3dtiles`` 约定记录模型内容格式 ``["glb"]``
  （``tileset.json`` 不计入，``fileCount`` 仍为 2）；复制路径沿用包检查结果
  ``inspect_tileset_package().file_formats``（如 ``["b3dm", "json"]``）。
- 复制路径不解析几何，``vertexCount``/``triangleCount``/``meshCount``/
  ``primitiveCount``/``materialCount`` 均为 0，并记录包检查得到的
  ``tileCount``/``fileFormats``/``assetVersion``/``geometricError``。

安全约束
--------

- 仅接受解包根目录（ZIP 提取目录）内的相对资源：拒绝 URL/协议、绝对路径、
  反斜杠、``..``、控制字符、符号链接与越界解析；单文件 ``.gltf``/``.obj``
  没有同目录资源，只允许 ``data:`` 内嵌缓冲与默认材质。
- OBJ 的 ``mtllib`` 同样只允许位于解包根目录内；单文件 OBJ 忽略之并给出 warning。
- 所有解析失败统一抛出 :class:`ModelConvertError`，由 Handler 转为
  ``HandlerError``；取消回调抛出的异常（如 ``TaskCanceledError``）原样透传。
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import re
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, unquote_to_bytes

from gis_processor.handlers.base import HandlerError
from gis_processor.handlers.model3d import (
    BoundingInfo,
    ModelPackageInspection,
    build_single_model_tileset,
    inspect_tileset_package,
    read_tileset_file,
)

Vec3 = tuple[float, float, float]
Vec4 = tuple[float, float, float, float]

TARGET_FORMATS: tuple[str, ...] = ("glb", "gltf", "obj", "3dtiles")
UP_AXES: tuple[str, ...] = ("Y", "Z")
MODEL_SOURCE_SUFFIXES: tuple[str, ...] = (".glb", ".gltf", ".obj", ".zip")
_TILESET_CONTENT_SUFFIXES: tuple[str, ...] = (".glb", ".gltf", ".b3dm")

_IDENTITY: tuple[float, ...] = (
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
)

_COMPONENT_FORMATS: dict[int, tuple[str, int]] = {
    5120: ("b", 1),  # BYTE
    5121: ("B", 1),  # UNSIGNED_BYTE
    5122: ("h", 2),  # SHORT
    5123: ("H", 2),  # UNSIGNED_SHORT
    5125: ("I", 4),  # UNSIGNED_INT
    5126: ("f", 4),  # FLOAT
}
_TYPE_WIDTHS: dict[str, int] = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}
_UNSIGNED_COMPONENT_TYPES: frozenset[int] = frozenset({5121, 5123, 5125})
_NORMALIZED_DIVISORS: dict[int, float] = {
    5120: 127.0,
    5121: 255.0,
    5122: 32767.0,
    5123: 65535.0,
    5125: 4294967295.0,
}
_DATA_URI_RE = re.compile(r"^data:([^,]*),(.*)$", re.DOTALL | re.IGNORECASE)
_URI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_OBJ_INDEX_RE = re.compile(r"^[+-]?[0-9]+$")
_FORMAT_TOKEN_RE = re.compile(r"^[a-z0-9]+$")
_FLOAT32_MAX = 3.4028234663852886e38
_MAX_NODE_DEPTH = 64
_MAX_NODE_VISITS = 200_000


class ModelConvertError(RuntimeError):
    """模型解析、校验或写出失败（由 Handler 转为 ``HandlerError``）。"""


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Material:
    """PBR 基色材质；纹理/金属度/粗糙度等其它属性不保留。"""

    base_color: Vec4 = (1.0, 1.0, 1.0, 1.0)
    name: str | None = None

    def key(self) -> tuple[str | None, Vec4]:
        return (self.name, self.base_color)


@dataclass(slots=True)
class Primitive:
    """一个带独立材质与索引的三角网格图元。"""

    positions: list[Vec3]
    normals: list[Vec3]
    indices: list[int]
    material: Material = field(default_factory=Material)


@dataclass(slots=True)
class ModelGeometry:
    """转换管线中流动的索引三角网格集合（已应用节点变换）。"""

    primitives: list[Primitive] = field(default_factory=list)

    @property
    def vertex_count(self) -> int:
        return sum(len(item.positions) for item in self.primitives)

    @property
    def triangle_count(self) -> int:
        return sum(len(item.indices) // 3 for item in self.primitives)

    @property
    def material_count(self) -> int:
        return len({item.material.key() for item in self.primitives})

    @property
    def mesh_count(self) -> int:
        return 1 if self.primitives else 0

    def validate(self) -> None:
        """校验几何内部一致性；空几何/越界索引等抛出 ``ModelConvertError``。"""

        if not self.primitives:
            raise ModelConvertError("模型不包含可转换的三角网格几何")
        for number, primitive in enumerate(self.primitives):
            count = len(primitive.positions)
            if count == 0:
                raise ModelConvertError(f"图元 {number} 不包含顶点")
            if len(primitive.normals) != count:
                raise ModelConvertError(f"图元 {number} 的法线数量与顶点数量不一致")
            if not primitive.indices or len(primitive.indices) % 3 != 0:
                raise ModelConvertError(f"图元 {number} 的索引数量不是 3 的倍数")
            for position in primitive.positions:
                if len(position) != 3 or not all(math.isfinite(float(v)) for v in position):
                    raise ModelConvertError(f"图元 {number} 含非有限或维度非法的顶点坐标")
            for normal in primitive.normals:
                if len(normal) != 3 or not all(math.isfinite(float(v)) for v in normal):
                    raise ModelConvertError(f"图元 {number} 含非有限或维度非法的法线")
            for value in primitive.indices:
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ModelConvertError(f"图元 {number} 含非整数索引")
                if value < 0 or value >= count:
                    raise ModelConvertError(f"图元 {number} 含越界顶点索引 {value}")


@dataclass(frozen=True, slots=True)
class TilesetLocation:
    """单模型 3D Tiles 封装的定位信息（WGS84 经纬度、高程与包围盒）。"""

    bbox: tuple[float, float, float, float]
    center_lng: float
    center_lat: float
    center_alt: float


@dataclass(slots=True)
class SourceDescriptor:
    """对已下载/已解包源模型的轻量检查结果（尚不解析几何）。"""

    kind: str  # "glb" | "gltf" | "obj" | "3dtiles"
    is_archive: bool
    source_up_axis: str  # "Y" | "Z"
    model_paths: tuple[Path, ...] = ()
    root_dir: Path | None = None  # ZIP 解包根目录；无则不允许外部相对资源
    base_dir: Path | None = None  # 单模型所在目录（解析相对资源用）
    tileset_inspection: ModelPackageInspection | None = None
    tileset_bounding: BoundingInfo | None = None
    warnings: tuple[str, ...] = ()


@dataclass(slots=True)
class ConversionResult:
    """一次转换的全部产物字节与统计信息。"""

    files: dict[str, bytes]
    entry_file: str
    source_format: str
    target_format: str
    up_axis: str
    source_up_axis: str
    scale: float
    vertex_count: int
    triangle_count: int
    mesh_count: int
    primitive_count: int
    material_count: int
    file_formats: tuple[str, ...]
    tile_count: int | None = None
    asset_version: str | None = None
    geometric_error: float | None = None
    source_tile_count: int | None = None
    copy: bool = False
    model_file_count: int | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(len(data) for data in self.files.values())


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def _check_cancel(cancel_check: Callable[[], None] | None) -> None:
    if cancel_check is not None:
        cancel_check()


def _is_finite_number(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


def _as_number(value: Any, what: str) -> float:
    if not _is_finite_number(value):
        raise ModelConvertError(f"{what} 必须是有限数值")
    return float(value)


def _as_int(
    value: Any, what: str, *, minimum: int | None = None, maximum: int | None = None
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ModelConvertError(f"{what} 必须是整数")
    if minimum is not None and value < minimum:
        raise ModelConvertError(f"{what} 必须 >= {minimum}")
    if maximum is not None and value > maximum:
        raise ModelConvertError(f"{what} 必须 <= {maximum}")
    return value


def _require_mapping(value: Any, what: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ModelConvertError(f"{what} 必须是 JSON 对象")
    return value


def _require_list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, (list, tuple)):
        raise ModelConvertError(f"{what} 必须是数组")
    return list(value)


def _finite_vec(values: Sequence[float], what: str) -> Vec3:
    if len(values) != 3 or not all(math.isfinite(float(v)) for v in values):
        raise ModelConvertError(f"{what} 必须是 3 个有限数值")
    return (float(values[0]), float(values[1]), float(values[2]))


def _unit(values: Sequence[float] | None) -> Vec3 | None:
    """归一化 3 维向量；零长度/非有限返回 ``None``。"""

    if values is None or len(values) != 3:
        return None
    x, y, z = float(values[0]), float(values[1]), float(values[2])
    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        return None
    length = math.sqrt(x * x + y * y + z * z)
    if not math.isfinite(length) or length <= 1e-20:
        return None
    return (x / length, y / length, z / length)


def _clamp_unit(value: float) -> float:
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return value


def _read_bytes(path: Path, label: str) -> bytes:
    if path.is_symlink():
        raise ModelConvertError(f"{label} 不允许符号链接")
    if not path.is_file():
        raise ModelConvertError(f"{label} 不存在或不是普通文件")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ModelConvertError(f"读取 {label} 失败: {exc}") from exc


def _decode_text(data: bytes, label: str) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ModelConvertError(f"{label} 不是合法 UTF-8 文本: {exc}") from exc


def _format_number(value: float) -> str:
    number = float(value)
    if not math.isfinite(number):
        raise ModelConvertError("输出坐标含非有限数值")
    if number == 0.0:
        return "0"
    text = format(number, ".9g")
    return "0" if text == "-0" else text


def _float32(value: float, what: str) -> float:
    """校验可写入 float32 并返回按 float32 舍入后的值。"""

    number = float(value)
    if not math.isfinite(number) or abs(number) > _FLOAT32_MAX:
        raise ModelConvertError(f"{what} 超出 float32 可表示范围: {number!r}")
    try:
        packed = struct.pack("<f", number)
    except (OverflowError, struct.error) as exc:
        raise ModelConvertError(f"{what} 超出 float32 可表示范围: {number!r}") from exc
    result = struct.unpack("<f", packed)[0]
    if not math.isfinite(result):
        raise ModelConvertError(f"{what} 超出 float32 可表示范围: {number!r}")
    return float(result)


# ---------------------------------------------------------------------------
# glTF 2.x / GLB 解析
# ---------------------------------------------------------------------------


def _decode_data_uri(uri: str, what: str) -> bytes:
    match = _DATA_URI_RE.match(uri)
    if match is None:
        raise ModelConvertError(f"{what} 的 data: URI 格式非法")
    meta = match.group(1).lower()
    payload = match.group(2)
    if ";base64" in meta:
        try:
            return base64.b64decode("".join(payload.split()), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ModelConvertError(f"{what} 的 base64 数据非法: {exc}") from exc
    try:
        return unquote_to_bytes(payload)
    except (UnicodeError, ValueError) as exc:
        raise ModelConvertError(f"{what} 的 data: URI 百分号编码非法: {exc}") from exc


def _safe_relative_uri(uri: Any, what: str) -> str:
    """校验相对资源 URI（禁止协议、绝对路径、反斜杠、穿越与特殊字符），返回解码后路径。"""

    if not isinstance(uri, str) or not uri.strip():
        raise ModelConvertError(f"{what} URI 必须是非空字符串")
    if uri != uri.strip() or _CONTROL_CHARS_RE.search(uri):
        raise ModelConvertError(f"{what} URI 含空白或控制字符")
    if "\\" in uri:
        raise ModelConvertError(f"{what} URI 不允许反斜杠")
    if uri.startswith("/") or uri.startswith("//"):
        raise ModelConvertError(f"{what} URI 不允许绝对路径")
    if _URI_SCHEME_RE.match(uri):
        raise ModelConvertError(f"{what} URI 不允许外部 URL 或协议")
    if "?" in uri or "#" in uri:
        raise ModelConvertError(f"{what} URI 不允许查询串或片段")
    decoded = unquote(uri)
    if decoded != uri and (
        "\\" in decoded
        or decoded.startswith("/")
        or _URI_SCHEME_RE.match(decoded)
        or _CONTROL_CHARS_RE.search(decoded)
        or "?" in decoded
        or "#" in decoded
    ):
        raise ModelConvertError(f"{what} URI 编码后非法: {uri!r}")
    for variant in (uri, decoded):
        if ".." in variant:
            raise ModelConvertError(f"{what} URI 含路径穿越: {uri!r}")
    return decoded


def _resolve_resource(
    uri: Any,
    *,
    what: str,
    base_dir: Path | None,
    allowed_root: Path | None,
    must_exist: bool,
) -> Path | None:
    """把相对 URI 解析到解包根目录内的真实文件；越界/外部路径直接拒绝。"""

    decoded = _safe_relative_uri(uri, what)
    if allowed_root is None:
        raise ModelConvertError(
            f"{what} 引用外部相对文件 {uri!r} 不被允许（仅支持 data: URI 内嵌资源；"
            "请使用 .glb 或 ZIP 打包）"
        )
    root = allowed_root.resolve()
    base = root if base_dir is None else base_dir.resolve()
    if not base.is_relative_to(root):
        raise ModelConvertError(f"{what} 基准目录越出解包根目录")
    candidate = (base / decoded).resolve()
    if not candidate.is_relative_to(root) or candidate == root:
        raise ModelConvertError(f"{what} URI 越出解包根目录: {uri!r}")
    if candidate.is_symlink():
        raise ModelConvertError(f"{what} 不允许符号链接资源: {uri!r}")
    if not candidate.is_file():
        if must_exist:
            raise ModelConvertError(f"{what} 引用的文件不存在: {uri!r}")
        return None
    return candidate


def _resolve_buffers(
    payload: Mapping[str, Any],
    *,
    label: str,
    bin_chunk: bytes | None,
    is_glb: bool,
    allowed_root: Path | None,
    base_dir: Path | None,
) -> list[bytes]:
    raw_buffers = payload.get("buffers")
    if raw_buffers is None:
        return []
    entries = _require_list(raw_buffers, f"{label} 的 buffers")
    resolved: list[bytes] = []
    for index, raw_entry in enumerate(entries):
        entry = _require_mapping(raw_entry, f"{label} buffers[{index}]")
        byte_length = _as_int(
            entry.get("byteLength"), f"{label} buffers[{index}].byteLength", minimum=0
        )
        uri = entry.get("uri")
        if uri is None:
            if is_glb and index == 0 and bin_chunk is not None:
                if len(bin_chunk) < byte_length:
                    raise ModelConvertError(
                        f"{label} 的 GLB BIN chunk 长度 {len(bin_chunk)} 小于 "
                        f"buffers[0].byteLength={byte_length}"
                    )
                data = bytes(bin_chunk[:byte_length])
            else:
                raise ModelConvertError(
                    f"{label} buffers[{index}] 缺少 uri 且没有可用的 GLB BIN chunk"
                )
        elif not isinstance(uri, str) or not uri:
            raise ModelConvertError(f"{label} buffers[{index}].uri 必须是非空字符串")
        elif uri[:5].lower() == "data:":
            data = _decode_data_uri(uri, f"{label} buffers[{index}]")
            if len(data) < byte_length:
                raise ModelConvertError(
                    f"{label} buffers[{index}] 声明的 byteLength={byte_length} "
                    f"超过实际数据长度 {len(data)}"
                )
            data = data[:byte_length]
        else:
            if is_glb:
                raise ModelConvertError(
                    f"{label} 的 GLB 不允许外部相对 buffer 路径: {uri!r}"
                    "（仅支持内嵌 BIN 或 data: URI）"
                )
            path = _resolve_resource(
                uri,
                what=f"{label} buffers[{index}]",
                base_dir=base_dir,
                allowed_root=allowed_root,
                must_exist=True,
            )
            assert path is not None
            data = _read_bytes(path, f"{label} buffers[{index}] 文件 {uri!r}")
            if len(data) < byte_length:
                raise ModelConvertError(
                    f"{label} buffers[{index}] 声明的 byteLength={byte_length} "
                    f"超过文件实际大小 {len(data)}"
                )
            data = data[:byte_length]
        resolved.append(data)
    return resolved


def _validate_images(
    payload: Mapping[str, Any],
    *,
    label: str,
    allowed_root: Path | None,
    base_dir: Path | None,
    warnings: list[str],
) -> None:
    """纹理不参与转换，但必须校验 images 的 URI 不含外部链接/绝对路径/穿越。"""

    raw_images = payload.get("images")
    if raw_images is None:
        return
    images = _require_list(raw_images, f"{label} 的 images")
    for index, raw_entry in enumerate(images):
        entry = _require_mapping(raw_entry, f"{label} images[{index}]")
        uri = entry.get("uri")
        if uri is None:
            continue
        if not isinstance(uri, str) or not uri:
            raise ModelConvertError(f"{label} images[{index}].uri 必须是非空字符串")
        if uri[:5].lower() == "data:":
            continue
        path = _resolve_resource(
            uri,
            what=f"{label} images[{index}]",
            base_dir=base_dir,
            allowed_root=allowed_root,
            must_exist=False,
        )
        if path is None:
            warnings.append(f"贴图资源 {uri!r} 不存在，已忽略（纹理不参与格式转换）")


def _validate_buffer_views(
    payload: Mapping[str, Any], buffers: list[bytes], *, label: str
) -> list[dict[str, Any]]:
    raw_views = payload.get("bufferViews")
    if raw_views is None:
        return []
    views: list[dict[str, Any]] = []
    for index, raw_entry in enumerate(_require_list(raw_views, f"{label} 的 bufferViews")):
        entry = _require_mapping(raw_entry, f"{label} bufferViews[{index}]")
        buffer_index = _as_int(
            entry.get("buffer"), f"{label} bufferViews[{index}].buffer", minimum=0
        )
        if buffer_index >= len(buffers):
            raise ModelConvertError(f"{label} bufferViews[{index}] 引用了不存在的 buffer")
        byte_offset = _as_int(
            entry.get("byteOffset", 0), f"{label} bufferViews[{index}].byteOffset", minimum=0
        )
        byte_length = _as_int(
            entry.get("byteLength"), f"{label} bufferViews[{index}].byteLength", minimum=1
        )
        if byte_offset + byte_length > len(buffers[buffer_index]):
            raise ModelConvertError(f"{label} bufferViews[{index}] 超出 buffer 边界")
        stride = entry.get("byteStride")
        if stride is not None:
            stride = _as_int(
                stride, f"{label} bufferViews[{index}].byteStride", minimum=4, maximum=252
            )
            if stride % 4 != 0:
                raise ModelConvertError(f"{label} bufferViews[{index}].byteStride 必须是 4 的倍数")
        views.append(
            {
                "buffer": buffer_index,
                "byteOffset": byte_offset,
                "byteLength": byte_length,
                "byteStride": stride,
            }
        )
    return views


def _accessor_definition(
    payload: Mapping[str, Any], index: Any, *, label: str
) -> Mapping[str, Any]:
    raw_accessors = payload.get("accessors")
    if not isinstance(raw_accessors, (list, tuple)):
        raise ModelConvertError(f"{label} 缺少 accessors 数组")
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(raw_accessors):
        raise ModelConvertError(f"{label} 的 accessor 索引非法: {index!r}")
    return _require_mapping(raw_accessors[index], f"{label} accessors[{index}]")


def _read_accessor(
    payload: Mapping[str, Any],
    index: Any,
    *,
    label: str,
    buffers: list[bytes],
    views: list[dict[str, Any]],
) -> list[Any]:
    """读取 accessor（支持 byteStride、全部组件类型与 normalized），返回标量或元组列表。"""

    definition = _accessor_definition(payload, index, label=label)
    if definition.get("sparse") is not None:
        raise ModelConvertError(f"{label} accessors[{index}] 使用了不支持的 sparse 存储")
    view_index = _as_int(
        definition.get("bufferView"), f"{label} accessors[{index}].bufferView", minimum=0
    )
    if view_index >= len(views):
        raise ModelConvertError(f"{label} accessors[{index}] 引用了不存在的 bufferView")
    view = views[view_index]
    component_type = _as_int(
        definition.get("componentType"), f"{label} accessors[{index}].componentType", minimum=0
    )
    component = _COMPONENT_FORMATS.get(component_type)
    if component is None:
        raise ModelConvertError(
            f"{label} accessors[{index}] 的 componentType 非法: {component_type}"
        )
    fmt, component_size = component
    type_name = definition.get("type")
    width = _TYPE_WIDTHS.get(type_name) if isinstance(type_name, str) else None
    if width is None:
        raise ModelConvertError(f"{label} accessors[{index}] 的 type 非法: {type_name!r}")
    count = _as_int(definition.get("count"), f"{label} accessors[{index}].count", minimum=1)
    accessor_offset = _as_int(
        definition.get("byteOffset", 0), f"{label} accessors[{index}].byteOffset", minimum=0
    )
    normalized = definition.get("normalized", False)
    if not isinstance(normalized, bool):
        raise ModelConvertError(f"{label} accessors[{index}].normalized 必须是布尔值")

    element_size = component_size * width
    stride = view["byteStride"] if view["byteStride"] is not None else element_size
    if stride < element_size:
        raise ModelConvertError(f"{label} accessors[{index}] 的 byteStride 小于元素大小")
    if accessor_offset + element_size > view["byteLength"]:
        raise ModelConvertError(f"{label} accessors[{index}] 超出 bufferView 范围")
    if count > 1 and accessor_offset + (count - 1) * stride + element_size > view["byteLength"]:
        raise ModelConvertError(f"{label} accessors[{index}] 超出 bufferView 范围")

    buffer = buffers[view["buffer"]]
    start = view["byteOffset"] + accessor_offset
    last_end = start + (count - 1) * stride + element_size
    if last_end > len(buffer):
        raise ModelConvertError(f"{label} accessors[{index}] 超出 buffer 边界")

    values: list[Any]
    if stride == element_size:
        flat = struct.unpack_from(f"<{count * width}{fmt}", buffer, start)
        if width == 1:
            values = list(flat)
        else:
            values = [tuple(flat[item * width : (item + 1) * width]) for item in range(count)]
    elif width == 1:
        values = [
            struct.unpack_from(f"<{fmt}", buffer, start + item * stride)[0] for item in range(count)
        ]
    else:
        values = [
            struct.unpack_from(f"<{width}{fmt}", buffer, start + item * stride)
            for item in range(count)
        ]

    if component_type == 5126:
        for value in values:
            items = value if isinstance(value, tuple) else (value,)
            if not all(math.isfinite(float(component_value)) for component_value in items):
                raise ModelConvertError(f"{label} accessors[{index}] 含 NaN/Inf 非有限数值")
    elif normalized:
        divisor = _NORMALIZED_DIVISORS[component_type]
        signed = component_type in (5120, 5122)

        def normalize_component(raw: int) -> float:
            converted = raw / divisor
            return max(-1.0, converted) if signed else converted

        if width == 1:
            values = [normalize_component(int(value)) for value in values]
        else:
            values = [tuple(normalize_component(int(item)) for item in value) for value in values]
    return values


def _parse_materials(payload: Mapping[str, Any], *, label: str) -> list[Material]:
    raw_materials = payload.get("materials")
    if raw_materials is None:
        return []
    materials: list[Material] = []
    for index, raw_entry in enumerate(_require_list(raw_materials, f"{label} 的 materials")):
        entry = _require_mapping(raw_entry, f"{label} materials[{index}]")
        raw_name = entry.get("name")
        name = raw_name if isinstance(raw_name, str) and raw_name else None
        color: list[float] = [1.0, 1.0, 1.0, 1.0]
        pbr = entry.get("pbrMetallicRoughness")
        if pbr is not None:
            pbr_map = _require_mapping(pbr, f"{label} materials[{index}].pbrMetallicRoughness")
            factor = pbr_map.get("baseColorFactor")
            if factor is not None:
                if not isinstance(factor, (list, tuple)) or len(factor) not in (3, 4):
                    raise ModelConvertError(
                        f"{label} materials[{index}].baseColorFactor 必须是 3 或 4 个数值"
                    )
                color = [
                    _clamp_unit(
                        _as_number(item, f"{label} materials[{index}].baseColorFactor[{pos}]")
                    )
                    for pos, item in enumerate(factor)
                ]
                if len(color) == 3:
                    color.append(1.0)
        materials.append(Material(base_color=(color[0], color[1], color[2], color[3]), name=name))
    return materials


def _compute_smooth_normals(positions: Sequence[Vec3], indices: Sequence[int]) -> list[Vec3]:
    """按面积加权累加面法线，得到平滑顶点法线；退化顶点回退为 +Z。"""

    accum: list[list[float]] = [[0.0, 0.0, 0.0] for _ in positions]
    for offset in range(0, len(indices), 3):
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
        unit = _unit(target)
        normals.append(unit if unit is not None else (0.0, 0.0, 1.0))
    return normals


def _read_normals(
    payload: Mapping[str, Any],
    accessor_index: Any,
    *,
    positions: list[Vec3],
    indices: list[int],
    label: str,
    buffers: list[bytes],
    views: list[dict[str, Any]],
) -> list[Vec3]:
    definition = _accessor_definition(payload, accessor_index, label=label)
    if definition.get("type") != "VEC3":
        raise ModelConvertError(f"{label} 的 NORMAL accessor 类型必须为 VEC3")
    raw_normals = _read_accessor(payload, accessor_index, label=label, buffers=buffers, views=views)
    if len(raw_normals) != len(positions):
        raise ModelConvertError(
            f"{label} 的 NORMAL 数量（{len(raw_normals)}）"
            f"与 POSITION 数量（{len(positions)}）不一致"
        )
    normals: list[Vec3] = []
    needs_compute: list[int] = []
    for index, raw in enumerate(raw_normals):
        if not isinstance(raw, (tuple, list)) or len(raw) != 3:
            raise ModelConvertError(f"{label} 的 NORMAL accessor 数据维度非法")
        unit = _unit(raw)
        if unit is None:
            normals.append((0.0, 0.0, 1.0))
            needs_compute.append(index)
        else:
            normals.append(unit)
    if needs_compute:
        computed = _compute_smooth_normals(positions, indices)
        for index in needs_compute:
            normals[index] = computed[index]
    return normals


def _parse_primitive(
    payload: Mapping[str, Any],
    raw_primitive: Any,
    *,
    mesh_index: int,
    primitive_index: int,
    label: str,
    buffers: list[bytes],
    views: list[dict[str, Any]],
    materials: list[Material],
) -> Primitive:
    where = f"{label} meshes[{mesh_index}].primitives[{primitive_index}]"
    primitive = _require_mapping(raw_primitive, where)

    extensions = primitive.get("extensions")
    if isinstance(extensions, Mapping) and "KHR_draco_mesh_compression" in extensions:
        raise ModelConvertError(
            f"{where} 使用 Draco 压缩（KHR_draco_mesh_compression），当前环境未提供 Draco 解码器"
        )
    mode = primitive.get("mode", 4)
    if isinstance(mode, bool) or mode != 4:
        raise ModelConvertError(f"{where} 的 mode={mode!r} 不受支持（仅支持 4=TRIANGLES）")

    attributes = _require_mapping(primitive.get("attributes"), f"{where}.attributes")
    if "POSITION" not in attributes or attributes.get("POSITION") is None:
        raise ModelConvertError(f"{where} 缺少 POSITION 属性")
    position_index = attributes.get("POSITION")
    position_definition = _accessor_definition(payload, position_index, label=label)
    if position_definition.get("type") != "VEC3":
        raise ModelConvertError(f"{where} 的 POSITION accessor 类型必须为 VEC3")
    raw_positions = _read_accessor(
        payload, position_index, label=label, buffers=buffers, views=views
    )
    positions: list[Vec3] = []
    for raw in raw_positions:
        if not isinstance(raw, (tuple, list)) or len(raw) != 3:
            raise ModelConvertError(f"{where} 的 POSITION 数据维度非法")
        positions.append(_finite_vec([float(value) for value in raw], f"{where} 的 POSITION"))
    if not positions:
        raise ModelConvertError(f"{where} 不含任何顶点")

    raw_indices = primitive.get("indices")
    indices: list[int]
    if raw_indices is None:
        if len(positions) % 3 != 0:
            raise ModelConvertError(
                f"{where} 无索引且顶点数 {len(positions)} 不是 3 的倍数，无法组成三角形"
            )
        indices = list(range(len(positions)))
    else:
        index_definition = _accessor_definition(payload, raw_indices, label=label)
        if index_definition.get("type") != "SCALAR":
            raise ModelConvertError(f"{where} 的 indices accessor 类型必须为 SCALAR")
        if index_definition.get("componentType") not in _UNSIGNED_COMPONENT_TYPES:
            raise ModelConvertError(
                f"{where} 的 indices componentType 必须为无符号整数（5121/5123/5125）"
            )
        if index_definition.get("normalized") is True:
            raise ModelConvertError(f"{where} 的 indices 不允许 normalized=true")
        raw_indices_values = _read_accessor(
            payload, raw_indices, label=label, buffers=buffers, views=views
        )
        indices = []
        for value in raw_indices_values:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ModelConvertError(f"{where} 的 indices 含非整数索引")
            indices.append(value)
        if not indices or len(indices) % 3 != 0:
            raise ModelConvertError(f"{where} 的索引数量不是 3 的倍数")
        for value in indices:
            if value < 0 or value >= len(positions):
                raise ModelConvertError(f"{where} 的索引 {value} 越界（顶点数 {len(positions)}）")

    normal_index = attributes.get("NORMAL")
    if normal_index is None:
        normals = _compute_smooth_normals(positions, indices)
    else:
        normals = _read_normals(
            payload,
            normal_index,
            positions=positions,
            indices=indices,
            label=where,
            buffers=buffers,
            views=views,
        )

    material_index = primitive.get("material")
    if material_index is None:
        material = Material()
    else:
        if isinstance(material_index, bool) or not isinstance(material_index, int):
            raise ModelConvertError(f"{where}.material 必须是整数索引")
        if not 0 <= material_index < len(materials):
            raise ModelConvertError(f"{where}.material 引用了不存在的材质 {material_index}")
        material = materials[material_index]
    return Primitive(
        positions=positions,
        normals=normals,
        indices=indices,
        material=Material(base_color=material.base_color, name=material.name),
    )


def _mat4_multiply(left: tuple[float, ...], right: tuple[float, ...]) -> tuple[float, ...]:
    """列主序 4x4 矩阵乘法：返回 ``left @ right``。"""

    result = [0.0] * 16
    for column in range(4):
        for row in range(4):
            result[column * 4 + row] = sum(
                left[item * 4 + row] * right[column * 4 + item] for item in range(4)
            )
    return tuple(result)


def _node_local_matrix(node: Mapping[str, Any], *, where: str) -> tuple[float, ...]:
    raw_matrix = node.get("matrix")
    if raw_matrix is not None:
        if not isinstance(raw_matrix, (list, tuple)) or len(raw_matrix) != 16:
            raise ModelConvertError(f"{where}.matrix 必须是 16 个数值的列主序 4x4 矩阵")
        return tuple(
            _as_number(value, f"{where}.matrix[{pos}]") for pos, value in enumerate(raw_matrix)
        )

    translation = _require_list(node.get("translation", [0.0, 0.0, 0.0]), f"{where}.translation")
    rotation = _require_list(node.get("rotation", [0.0, 0.0, 0.0, 1.0]), f"{where}.rotation")
    scale = _require_list(node.get("scale", [1.0, 1.0, 1.0]), f"{where}.scale")
    if len(translation) != 3:
        raise ModelConvertError(f"{where}.translation 必须是 3 个数值")
    if len(rotation) != 4:
        raise ModelConvertError(f"{where}.rotation 必须是 4 个数值（四元数 xyzw）")
    if len(scale) != 3:
        raise ModelConvertError(f"{where}.scale 必须是 3 个数值")
    tx, ty, tz = (
        _as_number(value, f"{where}.translation[{pos}]") for pos, value in enumerate(translation)
    )
    qx, qy, qz, qw = (
        _as_number(value, f"{where}.rotation[{pos}]") for pos, value in enumerate(rotation)
    )
    sx, sy, sz = (_as_number(value, f"{where}.scale[{pos}]") for pos, value in enumerate(scale))
    norm = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
    if not math.isfinite(norm) or norm <= 1e-12:
        raise ModelConvertError(f"{where}.rotation 不是有效四元数")
    qx, qy, qz, qw = qx / norm, qy / norm, qz / norm, qw / norm
    xx, yy, zz = qx * qx, qy * qy, qz * qz
    xy, xz, yz = qx * qy, qx * qz, qy * qz
    wx, wy, wz = qw * qx, qw * qy, qw * qz
    # 列主序：列为旋转矩阵的列，再乘缩放，最后平移。
    return (
        (1.0 - 2.0 * (yy + zz)) * sx,
        (2.0 * (xy + wz)) * sx,
        (2.0 * (xz - wy)) * sx,
        0.0,
        (2.0 * (xy - wz)) * sy,
        (1.0 - 2.0 * (xx + zz)) * sy,
        (2.0 * (yz + wx)) * sy,
        0.0,
        (2.0 * (xz + wy)) * sz,
        (2.0 * (yz - wx)) * sz,
        (1.0 - 2.0 * (xx + yy)) * sz,
        0.0,
        tx,
        ty,
        tz,
        1.0,
    )


def _upper3(
    matrix: tuple[float, ...],
) -> tuple[float, float, float, float, float, float, float, float, float]:
    """取列主序 4x4 的左上 3x3，按行主序返回 9 个值。"""

    return (
        matrix[0],
        matrix[4],
        matrix[8],
        matrix[1],
        matrix[5],
        matrix[9],
        matrix[2],
        matrix[6],
        matrix[10],
    )


def _normal_matrix(matrix: tuple[float, ...]) -> tuple[tuple[float, float, float], ...]:
    """返回上 3x3 的逆转置（行主序 3x3）；奇异矩阵退回原矩阵。"""

    a, b, c, d, e, f, g, h, i = _upper3(matrix)
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if not math.isfinite(det) or abs(det) < 1e-18:
        return ((a, b, c), (d, e, f), (g, h, i))
    inverse = (
        ((e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det),
        ((f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det),
        ((d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det),
    )
    return (
        (inverse[0][0], inverse[1][0], inverse[2][0]),
        (inverse[0][1], inverse[1][1], inverse[2][1]),
        (inverse[0][2], inverse[1][2], inverse[2][2]),
    )


def _transform_primitive(primitive: Primitive, world: tuple[float, ...]) -> Primitive:
    if world == _IDENTITY:
        return Primitive(
            positions=list(primitive.positions),
            normals=list(primitive.normals),
            indices=list(primitive.indices),
            material=primitive.material,
        )
    m0, m1, m2, _, m4, m5, m6, _, m8, m9, m10, _, m12, m13, m14, _ = world
    positions: list[Vec3] = []
    for x, y, z in primitive.positions:
        nx = m0 * x + m4 * y + m8 * z + m12
        ny = m1 * x + m5 * y + m9 * z + m13
        nz = m2 * x + m6 * y + m10 * z + m14
        if not (math.isfinite(nx) and math.isfinite(ny) and math.isfinite(nz)):
            raise ModelConvertError("节点变换后出现非有限坐标")
        positions.append((nx, ny, nz))
    normal_matrix = _normal_matrix(world)
    normals: list[Vec3] = []
    for x, y, z in primitive.normals:
        tx = normal_matrix[0][0] * x + normal_matrix[0][1] * y + normal_matrix[0][2] * z
        ty = normal_matrix[1][0] * x + normal_matrix[1][1] * y + normal_matrix[1][2] * z
        tz = normal_matrix[2][0] * x + normal_matrix[2][1] * y + normal_matrix[2][2] * z
        unit = _unit((tx, ty, tz))
        normals.append(unit if unit is not None else (0.0, 0.0, 1.0))
    indices = list(primitive.indices)
    a, b, c, d, e, f, g, h, i = _upper3(world)
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if det < 0.0:
        # 镜像变换需要翻转三角形绕序以保持正面朝外。
        for offset in range(0, len(indices), 3):
            indices[offset + 1], indices[offset + 2] = indices[offset + 2], indices[offset + 1]
    return Primitive(
        positions=positions,
        normals=normals,
        indices=indices,
        material=primitive.material,
    )


def _parse_gltf_document(
    payload: Any,
    *,
    label: str,
    bin_chunk: bytes | None,
    is_glb: bool,
    allowed_root: Path | None,
    base_dir: Path | None,
    warnings: list[str],
    cancel_check: Callable[[], None] | None,
) -> ModelGeometry:
    document = _require_mapping(payload, f"{label} 顶层")
    asset = _require_mapping(document.get("asset"), f"{label} 的 asset")
    version = asset.get("version")
    if not isinstance(version, str) or not re.match(r"^2(?:\.\d+)*$", version.strip()):
        raise ModelConvertError(f"{label} 仅支持 glTF 2.x（asset.version={version!r}）")

    required = document.get("extensionsRequired")
    if required is not None:
        for extension in _require_list(required, f"{label} 的 extensionsRequired"):
            if extension in ("KHR_draco_mesh_compression", "EXT_meshopt_compression"):
                raise ModelConvertError(
                    f"{label} 需要扩展 {extension}，当前环境未提供对应解码器，无法读取几何"
                )

    buffers = _resolve_buffers(
        document,
        label=label,
        bin_chunk=bin_chunk,
        is_glb=is_glb,
        allowed_root=allowed_root,
        base_dir=base_dir,
    )
    _validate_images(
        document, label=label, allowed_root=allowed_root, base_dir=base_dir, warnings=warnings
    )
    views = _validate_buffer_views(document, buffers, label=label)
    materials = _parse_materials(document, label=label)

    raw_meshes = document.get("meshes")
    if raw_meshes is None:
        raise ModelConvertError(f"{label} 缺少 meshes，无法提取几何")
    meshes = _require_list(raw_meshes, f"{label} 的 meshes")
    if not meshes:
        raise ModelConvertError(f"{label} 的 meshes 为空，无法提取几何")

    raw_nodes = document.get("nodes")
    nodes: list[Any] = []
    if raw_nodes is not None:
        nodes = _require_list(raw_nodes, f"{label} 的 nodes")

    primitives_out: list[Primitive] = []
    mesh_cache: dict[int, list[Primitive]] = {}
    node_visits = 0

    def local_primitives(mesh_index: Any) -> list[Primitive]:
        if isinstance(mesh_index, bool) or not isinstance(mesh_index, int):
            raise ModelConvertError(f"{label} 的 mesh 索引必须是整数")
        if not 0 <= mesh_index < len(meshes):
            raise ModelConvertError(f"{label} 的 mesh 索引越界: {mesh_index}")
        cached = mesh_cache.get(mesh_index)
        if cached is not None:
            return cached
        mesh = _require_mapping(meshes[mesh_index], f"{label} meshes[{mesh_index}]")
        raw_primitives = _require_list(
            mesh.get("primitives"), f"{label} meshes[{mesh_index}].primitives"
        )
        if not raw_primitives:
            raise ModelConvertError(f"{label} meshes[{mesh_index}] 不含任何图元")
        parsed: list[Primitive] = []
        for primitive_index, raw_primitive in enumerate(raw_primitives):
            _check_cancel(cancel_check)
            parsed.append(
                _parse_primitive(
                    document,
                    raw_primitive,
                    mesh_index=mesh_index,
                    primitive_index=primitive_index,
                    label=label,
                    buffers=buffers,
                    views=views,
                    materials=materials,
                )
            )
        mesh_cache[mesh_index] = parsed
        return parsed

    def add_mesh(mesh_index: Any, world: tuple[float, ...]) -> None:
        for primitive in local_primitives(mesh_index):
            _check_cancel(cancel_check)
            primitives_out.append(_transform_primitive(primitive, world))

    def visit(node_index: Any, parent: tuple[float, ...], depth: int, stack: set[int]) -> None:
        nonlocal node_visits
        _check_cancel(cancel_check)
        if depth > _MAX_NODE_DEPTH:
            raise ModelConvertError(f"{label} 的节点层级超过上限 {_MAX_NODE_DEPTH}")
        if isinstance(node_index, bool) or not isinstance(node_index, int):
            raise ModelConvertError(f"{label} 的节点索引必须是整数")
        if not 0 <= node_index < len(nodes):
            raise ModelConvertError(f"{label} 的节点索引越界: {node_index}")
        if node_index in stack:
            raise ModelConvertError(f"{label} 的节点层级存在循环引用")
        node_visits += 1
        if node_visits > _MAX_NODE_VISITS:
            raise ModelConvertError(f"{label} 的节点实例数量超过上限 {_MAX_NODE_VISITS}")
        node = _require_mapping(nodes[node_index], f"{label} nodes[{node_index}]")
        local = _node_local_matrix(node, where=f"{label} nodes[{node_index}]")
        world = _mat_mul_identity(parent, local)
        stack.add(node_index)
        try:
            mesh_index = node.get("mesh")
            if mesh_index is not None:
                add_mesh(mesh_index, world)
            children = node.get("children", [])
            if children is not None:
                for child in _require_list(children, f"{label} nodes[{node_index}].children"):
                    visit(child, world, depth + 1, stack)
        finally:
            stack.remove(node_index)

    raw_scenes = document.get("scenes")
    scenes: list[Any] | None = None
    if raw_scenes is not None:
        scenes = _require_list(raw_scenes, f"{label} 的 scenes")

    if scenes:
        scene_index = document.get("scene", 0)
        if isinstance(scene_index, bool) or not isinstance(scene_index, int):
            raise ModelConvertError(f"{label} 的 scene 索引必须是整数")
        if not 0 <= scene_index < len(scenes):
            raise ModelConvertError(f"{label} 的 scene 索引越界: {scene_index}")
        scene = _require_mapping(scenes[scene_index], f"{label} scenes[{scene_index}]")
        root_nodes = scene.get("nodes", [])
        for root_index in _require_list(root_nodes, f"{label} scenes[{scene_index}].nodes"):
            visit(root_index, _IDENTITY, 1, set())
    elif nodes:
        referenced: set[int] = set()
        for raw_node in nodes:
            if not isinstance(raw_node, Mapping):
                continue
            raw_children = raw_node.get("children", [])
            if isinstance(raw_children, (list, tuple)):
                for child in raw_children:
                    if isinstance(child, int) and not isinstance(child, bool):
                        referenced.add(child)
        roots = [index for index in range(len(nodes)) if index not in referenced]
        if not roots:
            roots = list(range(len(nodes)))
        for root_index in roots:
            visit(root_index, _IDENTITY, 1, set())
    else:
        for mesh_index in range(len(meshes)):
            add_mesh(mesh_index, _IDENTITY)

    if not primitives_out:
        raise ModelConvertError(f"{label} 未找到可转换的三角网格几何（无 mesh/primitive）")
    return ModelGeometry(primitives=primitives_out)


def _mat_mul_identity(left: tuple[float, ...], right: tuple[float, ...]) -> tuple[float, ...]:
    """父矩阵为单位阵时避免一次 4x4 乘法（保持精确恒等比较）。"""

    if left == _IDENTITY:
        return right
    if right == _IDENTITY:
        return left
    return _mat4_multiply(left, right)


def parse_glb_bytes(
    data: bytes,
    *,
    label: str = "model.glb",
    allowed_root: Path | None = None,
    base_dir: Path | None = None,
    warnings: list[str] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> ModelGeometry:
    """解析 glTF 2.0 GLB 字节流，返回应用节点变换后的 ``ModelGeometry``。"""

    sink = warnings if warnings is not None else []
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ModelConvertError(f"{label} 必须是二进制数据")
    raw = bytes(data)
    if len(raw) < 12:
        raise ModelConvertError(f"{label} 过短（<12 字节），不是合法 GLB")
    magic, version, total_length = struct.unpack_from("<4sII", raw, 0)
    if magic != b"glTF":
        raise ModelConvertError(f"{label} 的 GLB 魔数非法（应为 glTF）")
    if version != 2:
        raise ModelConvertError(f"{label} 仅支持 glTF 2.0 GLB（检测到版本 {version}）")
    if total_length != len(raw):
        raise ModelConvertError(
            f"{label} 的 GLB 头部 length={total_length} 与实际大小 {len(raw)} 不一致"
        )

    json_chunk: bytes | None = None
    bin_chunk: bytes | None = None
    offset = 12
    chunk_index = 0
    while offset < len(raw):
        if offset + 8 > len(raw):
            raise ModelConvertError(f"{label} 的 GLB chunk 头越界")
        chunk_length, chunk_type = struct.unpack_from("<I4s", raw, offset)
        offset += 8
        if offset + chunk_length > len(raw):
            raise ModelConvertError(f"{label} 的 GLB chunk 数据越界")
        chunk = raw[offset : offset + chunk_length]
        offset += chunk_length
        if chunk_index == 0:
            if chunk_type != b"JSON":
                raise ModelConvertError(f"{label} 的 GLB 首个 chunk 必须是 JSON")
            json_chunk = chunk
        elif chunk_type == b"BIN\x00" and bin_chunk is None:
            bin_chunk = chunk
        chunk_index += 1
    if json_chunk is None:
        raise ModelConvertError(f"{label} 缺少 JSON chunk")
    try:
        payload = json.loads(json_chunk.decode("utf-8").rstrip("\x00 \t\r\n"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModelConvertError(f"{label} 的 JSON chunk 非法: {exc}") from exc
    return _parse_gltf_document(
        payload,
        label=label,
        bin_chunk=bin_chunk,
        is_glb=True,
        allowed_root=allowed_root,
        base_dir=base_dir,
        warnings=sink,
        cancel_check=cancel_check,
    )


def parse_gltf_text(
    text: str,
    *,
    label: str = "model.gltf",
    allowed_root: Path | None = None,
    base_dir: Path | None = None,
    warnings: list[str] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> ModelGeometry:
    """解析 ``.gltf`` JSON 文本（buffer 可为 data URI 或解包根目录内相对文件）。"""

    sink = warnings if warnings is not None else []
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ModelConvertError(f"{label} 不是合法 JSON: {exc}") from exc
    return _parse_gltf_document(
        payload,
        label=label,
        bin_chunk=None,
        is_glb=False,
        allowed_root=allowed_root,
        base_dir=base_dir,
        warnings=sink,
        cancel_check=cancel_check,
    )


# ---------------------------------------------------------------------------
# OBJ / MTL 解析
# ---------------------------------------------------------------------------


def _parse_float_token(token: str, what: str) -> float:
    try:
        value = float(token)
    except ValueError as exc:
        raise ModelConvertError(f"{what} 不是合法数值: {token!r}") from exc
    if not math.isfinite(value):
        raise ModelConvertError(f"{what} 不是有限数值: {token!r}")
    return value


def _resolve_obj_index(token: str, count: int, kind: str, *, label: str, line_no: int) -> int:
    if not _OBJ_INDEX_RE.fullmatch(token):
        raise ModelConvertError(f"{label} 第 {line_no} 行{kind}索引格式非法: {token!r}")
    value = int(token)
    if value == 0:
        raise ModelConvertError(f"{label} 第 {line_no} 行{kind}索引不能为 0")
    resolved = value - 1 if value > 0 else count + value
    if resolved < 0 or resolved >= count:
        raise ModelConvertError(
            f"{label} 第 {line_no} 行{kind}索引越界: {token!r}（当前共 {count} 个）"
        )
    return resolved


def _parse_mtl_text(
    text: str, *, label: str, materials: dict[str, tuple[float, float, float, float]]
) -> None:
    current: str | None = None
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        keyword = parts[0].lower()
        if keyword == "newmtl":
            if len(parts) < 2:
                raise ModelConvertError(f"{label} 第 {line_no} 行 newmtl 缺少材质名")
            current = " ".join(parts[1:])
            materials.setdefault(current, (1.0, 1.0, 1.0, 1.0))
        elif keyword == "kd":
            if current is None:
                continue
            if len(parts) < 4:
                raise ModelConvertError(f"{label} 第 {line_no} 行 Kd 需要 3 个数值")
            red = _clamp_unit(_parse_float_token(parts[1], f"{label} 第 {line_no} 行 Kd"))
            green = _clamp_unit(_parse_float_token(parts[2], f"{label} 第 {line_no} 行 Kd"))
            blue = _clamp_unit(_parse_float_token(parts[3], f"{label} 第 {line_no} 行 Kd"))
            materials[current] = (red, green, blue, 1.0)


def parse_obj_text(
    text: str,
    *,
    label: str = "model.obj",
    allowed_root: Path | None = None,
    base_dir: Path | None = None,
    warnings: list[str] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> ModelGeometry:
    """解析 OBJ 文本，返回按材质分组的索引三角网格。"""

    sink = warnings if warnings is not None else []
    vertices: list[Vec3] = []
    input_normals: list[Vec3] = []
    texcoord_count = 0
    materials: dict[str, tuple[float, float, float, float]] = {}
    triangles: list[
        tuple[str | None, tuple[int, int | None], tuple[int, int | None], tuple[int, int | None]]
    ] = []
    current_material: str | None = None
    mtl_ignored_warned = False
    parsed_mtllibs: set[str] = set()

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        if line_no % 256 == 0:
            _check_cancel(cancel_check)
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        keyword = parts[0].lower()
        where = f"{label} 第 {line_no} 行"
        if keyword == "v":
            if len(parts) < 4:
                raise ModelConvertError(f"{where} 顶点 v 需要 3 个坐标")
            x = _parse_float_token(parts[1], where)
            y = _parse_float_token(parts[2], where)
            z = _parse_float_token(parts[3], where)
            if len(parts) >= 5:
                _parse_float_token(parts[4], where)
            vertices.append((x, y, z))
        elif keyword == "vn":
            if len(parts) < 4:
                raise ModelConvertError(f"{where} 法线 vn 需要 3 个分量")
            x = _parse_float_token(parts[1], where)
            y = _parse_float_token(parts[2], where)
            z = _parse_float_token(parts[3], where)
            input_normals.append((x, y, z))
        elif keyword == "vt":
            if len(parts) < 2:
                raise ModelConvertError(f"{where} 纹理坐标 vt 缺少数值")
            for token in parts[1:4]:
                _parse_float_token(token, where)
            texcoord_count += 1
        elif keyword == "f":
            if len(parts) < 4:
                raise ModelConvertError(f"{where} 面 f 至少需要 3 个顶点")
            corners: list[tuple[int, int | None]] = []
            for token in parts[1:]:
                pieces = token.split("/")
                if not 1 <= len(pieces) <= 3 or pieces[0] == "":
                    raise ModelConvertError(f"{where} 面索引格式非法: {token!r}")
                vertex_index = _resolve_obj_index(
                    pieces[0], len(vertices), "顶点", label=label, line_no=line_no
                )
                if len(pieces) >= 2 and pieces[1] != "":
                    _resolve_obj_index(
                        pieces[1], texcoord_count, "纹理坐标", label=label, line_no=line_no
                    )
                normal_index: int | None = None
                if len(pieces) >= 3 and pieces[2] != "":
                    normal_index = _resolve_obj_index(
                        pieces[2], len(input_normals), "法线", label=label, line_no=line_no
                    )
                corners.append((vertex_index, normal_index))
            for pos in range(1, len(corners) - 1):
                triangles.append((current_material, corners[0], corners[pos], corners[pos + 1]))
        elif keyword == "usemtl":
            if len(parts) < 2:
                raise ModelConvertError(f"{where} usemtl 缺少材质名")
            current_material = " ".join(parts[1:])
        elif keyword == "mtllib":
            if len(parts) < 2:
                raise ModelConvertError(f"{where} mtllib 缺少文件名")
            for token in parts[1:]:
                if allowed_root is None:
                    if not mtl_ignored_warned:
                        sink.append("单文件 OBJ 无法读取外部 MTL 材质库，已使用默认材质")
                        mtl_ignored_warned = True
                    continue
                if token in parsed_mtllibs:
                    continue
                parsed_mtllibs.add(token)
                mtl_path = _resolve_resource(
                    token,
                    what=f"{label} mtllib",
                    base_dir=base_dir,
                    allowed_root=allowed_root,
                    must_exist=False,
                )
                if mtl_path is None:
                    sink.append(f"OBJ 引用的材质库 {token!r} 不存在，已使用默认材质")
                    continue
                mtl_text = _read_bytes(mtl_path, f"{label} mtllib {token!r}").decode(
                    "utf-8-sig", errors="replace"
                )
                _parse_mtl_text(mtl_text, label=f"{token}", materials=materials)
        # 其它 OBJ 指令（o/g/s/vt 之外的曲线/表面/自由形式等）与几何/材质无关，忽略。

    if not triangles:
        raise ModelConvertError(f"{label} 未包含任何可转换的面（f）")

    # 面法线累加：所有面用于显式法线为零时的回退；缺失法线的角点单独累加。
    smooth_all: dict[int, list[float]] = {}
    smooth_missing: dict[int, list[float]] = {}
    for _, first, second, third in triangles:
        p0, p1, p2 = vertices[first[0]], vertices[second[0]], vertices[third[0]]
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        if not (math.isfinite(nx) and math.isfinite(ny) and math.isfinite(nz)):
            continue
        for corner in (first, second, third):
            all_acc = smooth_all.setdefault(corner[0], [0.0, 0.0, 0.0])
            all_acc[0] += nx
            all_acc[1] += ny
            all_acc[2] += nz
            if corner[1] is None:
                missing_acc = smooth_missing.setdefault(corner[0], [0.0, 0.0, 0.0])
                missing_acc[0] += nx
                missing_acc[1] += ny
                missing_acc[2] += nz

    def corner_normal(vertex_index: int, normal_index: int | None) -> Vec3:
        if normal_index is not None:
            unit = _unit(input_normals[normal_index])
            if unit is not None:
                return unit
            return _unit(smooth_all.get(vertex_index, [])) or (0.0, 0.0, 1.0)
        return (
            _unit(smooth_missing.get(vertex_index, []))
            or _unit(smooth_all.get(vertex_index, []))
            or (0.0, 0.0, 1.0)
        )

    used_names: list[str] = []
    for material_name, _, _, _ in triangles:
        if material_name is not None and material_name not in used_names:
            used_names.append(material_name)
    for material_name in used_names:
        if material_name not in materials:
            sink.append(f"OBJ 材质 {material_name!r} 未在 MTL 中定义，已使用默认颜色")

    group_order: list[str | None] = []
    groups: dict[
        str | None,
        list[tuple[tuple[int, int | None], tuple[int, int | None], tuple[int, int | None]]],
    ] = {}
    for material_name, first, second, third in triangles:
        if material_name not in groups:
            groups[material_name] = []
            group_order.append(material_name)
        groups[material_name].append((first, second, third))

    primitives: list[Primitive] = []
    for material_name in group_order:
        local_index: dict[tuple[int, int | None], int] = {}
        positions: list[Vec3] = []
        normals_out: list[Vec3] = []
        indices: list[int] = []
        for first, second, third in groups[material_name]:
            for corner in (first, second, third):
                local = local_index.get(corner)
                if local is None:
                    local = len(positions)
                    local_index[corner] = local
                    positions.append(vertices[corner[0]])
                    normals_out.append(corner_normal(corner[0], corner[1]))
                indices.append(local)
        if material_name is not None and material_name in materials:
            color = materials[material_name]
        else:
            color = (1.0, 1.0, 1.0, 1.0)
        primitives.append(
            Primitive(
                positions=positions,
                normals=normals_out,
                indices=indices,
                material=Material(base_color=color, name=material_name),
            )
        )
    return ModelGeometry(primitives=primitives)


# ---------------------------------------------------------------------------
# 写出：GLB / GLTF / OBJ
# ---------------------------------------------------------------------------


def _normalize_geometry_normals(geometry: ModelGeometry) -> None:
    """写出前确保法线为单位长度且有限（零向量回退 +Z）。"""

    for primitive in geometry.primitives:
        fixed: list[Vec3] = []
        for normal in primitive.normals:
            unit = _unit(normal)
            fixed.append(unit if unit is not None else (0.0, 0.0, 1.0))
        primitive.normals = fixed


def _build_gltf_document(geometry: ModelGeometry) -> tuple[dict[str, Any], bytes]:
    """把几何打包为 glTF 2.0 JSON 文档与未填充的二进制缓冲。"""

    geometry.validate()
    binary = bytearray()
    accessors: list[dict[str, Any]] = []
    buffer_views: list[dict[str, Any]] = []
    materials_json: list[dict[str, Any]] = []
    material_index: dict[tuple[str | None, Vec4], int] = {}
    primitives_json: list[dict[str, Any]] = []

    def add_view(data: bytes, *, target: int) -> int:
        while len(binary) % 4 != 0:
            binary.append(0)
        offset = len(binary)
        binary.extend(data)
        buffer_views.append(
            {
                "buffer": 0,
                "byteOffset": offset,
                "byteLength": len(data),
                "target": target,
            }
        )
        return len(buffer_views) - 1

    for primitive in geometry.primitives:
        positions_f32: list[Vec3] = []
        for x, y, z in primitive.positions:
            positions_f32.append(
                (
                    _float32(x, "顶点 X 坐标"),
                    _float32(y, "顶点 Y 坐标"),
                    _float32(z, "顶点 Z 坐标"),
                )
            )
        normals_f32: list[Vec3] = []
        for x, y, z in primitive.normals:
            unit = _unit((x, y, z)) or (0.0, 0.0, 1.0)
            normals_f32.append(
                (
                    _float32(unit[0], "法线 X 分量"),
                    _float32(unit[1], "法线 Y 分量"),
                    _float32(unit[2], "法线 Z 分量"),
                )
            )
        count = len(positions_f32)
        flat_positions = [component for point in positions_f32 for component in point]
        position_bytes = struct.pack(f"<{count * 3}f", *flat_positions)
        position_view = add_view(position_bytes, target=34962)
        minimum = [min(point[axis] for point in positions_f32) for axis in range(3)]
        maximum = [max(point[axis] for point in positions_f32) for axis in range(3)]
        accessors.append(
            {
                "bufferView": position_view,
                "componentType": 5126,
                "count": count,
                "type": "VEC3",
                "min": minimum,
                "max": maximum,
            }
        )
        position_accessor = len(accessors) - 1

        flat_normals = [component for point in normals_f32 for component in point]
        normal_bytes = struct.pack(f"<{count * 3}f", *flat_normals)
        normal_view = add_view(normal_bytes, target=34962)
        accessors.append(
            {
                "bufferView": normal_view,
                "componentType": 5126,
                "count": count,
                "type": "VEC3",
            }
        )
        normal_accessor = len(accessors) - 1

        indices = primitive.indices
        if max(indices) <= 65535:
            index_bytes = struct.pack(f"<{len(indices)}H", *indices)
            index_component = 5123
        else:
            index_bytes = struct.pack(f"<{len(indices)}I", *indices)
            index_component = 5125
        index_view = add_view(index_bytes, target=34963)
        accessors.append(
            {
                "bufferView": index_view,
                "componentType": index_component,
                "count": len(indices),
                "type": "SCALAR",
            }
        )
        index_accessor = len(accessors) - 1

        material = primitive.material
        color = tuple(_clamp_unit(float(value)) for value in material.base_color)
        key = (material.name, color)  # type: ignore[assignment]
        material_id = material_index.get(key)
        if material_id is None:
            material_id = len(materials_json)
            material_index[key] = material_id
            material_json: dict[str, Any] = {
                "pbrMetallicRoughness": {
                    "baseColorFactor": [color[0], color[1], color[2], color[3]],
                    "metallicFactor": 0.0,
                    "roughnessFactor": 1.0,
                },
                "doubleSided": True,
            }
            if material.name:
                material_json["name"] = material.name
            materials_json.append(material_json)

        primitives_json.append(
            {
                "attributes": {"POSITION": position_accessor, "NORMAL": normal_accessor},
                "indices": index_accessor,
                "material": material_id,
                "mode": 4,
            }
        )

    document: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "gis-processor convert_model_3d"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "model"}],
        "meshes": [{"name": "model", "primitives": primitives_json}],
        "materials": materials_json,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(binary)}],
    }
    return document, bytes(binary)


def write_glb(geometry: ModelGeometry) -> bytes:
    """把几何写为自包含 glTF 2.0 二进制（GLB）。"""

    document, binary = _build_gltf_document(geometry)
    json_bytes = json.dumps(
        document, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    json_bytes += b" " * ((-len(json_bytes)) % 4)
    binary_padded = binary + b"\x00" * ((-len(binary)) % 4)
    total_length = 12 + 8 + len(json_bytes) + 8 + len(binary_padded)
    header = struct.pack("<4sII", b"glTF", 2, total_length)
    json_header = struct.pack("<I4s", len(json_bytes), b"JSON")
    bin_header = struct.pack("<I4s", len(binary_padded), b"BIN\x00")
    return header + json_header + json_bytes + bin_header + binary_padded


def write_gltf(geometry: ModelGeometry) -> bytes:
    """把几何写为自包含 ``.gltf``（buffer 采用 base64 data URI）。"""

    document, binary = _build_gltf_document(geometry)
    encoded = base64.b64encode(binary).decode("ascii")
    document["buffers"] = [
        {
            "byteLength": len(binary),
            "uri": f"data:application/octet-stream;base64,{encoded}",
        }
    ]
    text = json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    return text.encode("utf-8")


def write_obj(geometry: ModelGeometry) -> bytes:
    """把几何写为纯几何 OBJ（``v``/``vn``/``f``，三角面，1 起始全局索引）。"""

    geometry.validate()
    vertex_lines: list[str] = []
    normal_lines: list[str] = []
    face_lines: list[str] = []
    vertex_base = 0
    normal_base = 0
    for primitive in geometry.primitives:
        for x, y, z in primitive.positions:
            vertex_lines.append(f"v {_format_number(x)} {_format_number(y)} {_format_number(z)}")
        for x, y, z in primitive.normals:
            unit = _unit((x, y, z)) or (0.0, 0.0, 1.0)
            normal_lines.append(
                f"vn {_format_number(unit[0])} {_format_number(unit[1])} {_format_number(unit[2])}"
            )
        indices = primitive.indices
        for offset in range(0, len(indices), 3):
            first = indices[offset] + 1 + vertex_base
            second = indices[offset + 1] + 1 + vertex_base
            third = indices[offset + 2] + 1 + vertex_base
            n_first = indices[offset] + 1 + normal_base
            n_second = indices[offset + 1] + 1 + normal_base
            n_third = indices[offset + 2] + 1 + normal_base
            face_lines.append(f"f {first}//{n_first} {second}//{n_second} {third}//{n_third}")
        vertex_base += len(primitive.positions)
        normal_base += len(primitive.normals)
    header = [
        "# generated by gis-processor convert_model_3d",
        f"# vertices: {len(vertex_lines)} normals: {len(normal_lines)} "
        f"triangles: {len(face_lines)}",
    ]
    return ("\n".join([*header, *vertex_lines, *normal_lines, *face_lines]) + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# 坐标轴 / 缩放
# ---------------------------------------------------------------------------


def _rotate_vec(axis_from: str, axis_to: str, x: float, y: float, z: float) -> Vec3:
    if axis_from == axis_to:
        return (x, y, z)
    if axis_from == "Y" and axis_to == "Z":
        return (x, -z, y)
    if axis_from == "Z" and axis_to == "Y":
        return (x, z, -y)
    raise ModelConvertError(f"不支持的坐标轴转换: {axis_from} -> {axis_to}")


def rotate_up_axis(geometry: ModelGeometry, *, source_up: str, target_up: str) -> bool:
    """按契约把位置与法线从 ``source_up`` 旋转到 ``target_up``；返回是否发生旋转。"""

    if source_up not in UP_AXES or target_up not in UP_AXES:
        raise ModelConvertError(f"仅支持 Y/Z 上轴，收到 {source_up!r} -> {target_up!r}")
    if source_up == target_up:
        return False
    for primitive in geometry.primitives:
        primitive.positions = [
            _rotate_vec(source_up, target_up, *point) for point in primitive.positions
        ]
        primitive.normals = [
            _rotate_vec(source_up, target_up, *normal) for normal in primitive.normals
        ]
    return True


def scale_geometry(geometry: ModelGeometry, scale: float) -> None:
    """均匀缩放位置（不改变法线方向）；非有限结果抛出 ``ModelConvertError``。"""

    if scale == 1.0:
        return
    for primitive in geometry.primitives:
        scaled: list[Vec3] = []
        for x, y, z in primitive.positions:
            nx, ny, nz = x * scale, y * scale, z * scale
            if not (math.isfinite(nx) and math.isfinite(ny) and math.isfinite(nz)):
                raise ModelConvertError("缩放后坐标超出有限范围")
            scaled.append((nx, ny, nz))
        primitive.positions = scaled


# ---------------------------------------------------------------------------
# 源检查（ZIP / 3D Tiles / 独立模型）
# ---------------------------------------------------------------------------


def _tileset_up_axis(payload: Mapping[str, Any], *, label: str) -> str:
    asset = payload.get("asset")
    if not isinstance(asset, Mapping):
        return "Y"
    raw = asset.get("gltfUpAxis")
    if raw is None:
        return "Y"
    if not isinstance(raw, str):
        raise ModelConvertError(f"{label} 的 asset.gltfUpAxis 必须是字符串")
    axis = raw.strip().upper()
    if axis not in UP_AXES:
        raise ModelConvertError(f"{label} 的 asset.gltfUpAxis 仅支持 Y 或 Z，收到 {raw!r}")
    return axis


def _ignored_archive_path(relative: PurePosixPath) -> bool:
    return any(part == "__MACOSX" or part.startswith(".") for part in relative.parts)


def _locate_archive_model(root: Path) -> Path | None:
    """在已解包目录中定位独立模型：优先 ``model.glb/gltf/obj``，否则首个排序支持文件。"""

    resolved_root = root.resolve()
    candidates: list[tuple[str, Path]] = []
    for path in resolved_root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if path.suffix.lower() not in (".glb", ".gltf", ".obj"):
            continue
        if not path.resolve().is_relative_to(resolved_root):
            continue
        relative = PurePosixPath(path.relative_to(resolved_root).as_posix())
        if _ignored_archive_path(relative):
            continue
        candidates.append((relative.as_posix(), path))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    for preferred in ("model.glb", "model.gltf", "model.obj"):
        for _, path in candidates:
            if path.name.lower() == preferred:
                return path
    return candidates[0][1]


def inspect_source(
    source_path: Path,
    suffix: str,
    *,
    extract_root: Path | None = None,
) -> SourceDescriptor:
    """检查源模型（不解析几何）：识别 3D Tiles 包/独立模型、源上轴与候选内容。"""

    normalized = suffix.lower()
    path = Path(source_path)
    if normalized == ".zip":
        if extract_root is None:
            raise ModelConvertError("ZIP 源模型缺少解包目录")
        root = extract_root.resolve()
        tileset_candidates = [
            item for item in root.rglob("tileset.json") if item.is_file() and not item.is_symlink()
        ]
        if tileset_candidates:
            try:
                inspection = inspect_tileset_package(root)
                _, payload = read_tileset_file(inspection.tileset_path)
            except HandlerError as exc:
                raise ModelConvertError(str(exc)) from exc
            source_up = _tileset_up_axis(payload, label="tileset.json")
            return SourceDescriptor(
                kind="3dtiles",
                is_archive=True,
                source_up_axis=source_up,
                root_dir=root,
                tileset_inspection=inspection,
                tileset_bounding=inspection.summary.bounding,
            )
        chosen = _locate_archive_model(root)
        if chosen is None:
            raise ModelConvertError(
                "ZIP 内未找到 tileset.json 或受支持的模型文件（.glb/.gltf/.obj）"
            )
        kind = chosen.suffix.lower().lstrip(".")
        return SourceDescriptor(
            kind=kind,
            is_archive=True,
            source_up_axis="Y",
            model_paths=(chosen,),
            root_dir=root,
            base_dir=chosen.parent,
        )
    if normalized in (".glb", ".gltf", ".obj"):
        return SourceDescriptor(
            kind=normalized[1:],
            is_archive=False,
            source_up_axis="Y",
            model_paths=(path,),
            root_dir=None,
            base_dir=path.parent,
        )
    raise ModelConvertError(
        f"不支持的源模型类型: {normalized or '<无扩展名>'}（仅支持 .glb/.gltf/.obj/.zip）"
    )


def _extract_b3dm_glb(data: bytes, *, label: str) -> bytes:
    """从 b3dm（3D Tiles 1.0）中提取内嵌 GLB 字节。"""

    if len(data) < 28:
        raise ModelConvertError(f"{label} 过短（<28 字节），不是合法 b3dm")
    magic, version, byte_length, ft_json, ft_bin, bt_json, bt_bin = struct.unpack_from(
        "<4sIIIIII", data, 0
    )
    if magic != b"b3dm":
        raise ModelConvertError(f"{label} 的 b3dm 魔数非法")
    if version != 1:
        raise ModelConvertError(f"{label} 仅支持 b3dm version=1（检测到版本 {version}）")
    if byte_length != len(data):
        raise ModelConvertError(
            f"{label} 的 b3dm 头部 byteLength={byte_length} 与实际大小 {len(data)} 不一致"
        )
    offset = 28 + ft_json + ft_bin + bt_json + bt_bin
    if offset > len(data):
        raise ModelConvertError(f"{label} 的 b3dm 特征/批次表长度越界")
    candidates = [offset]
    aligned_offset = offset + ((-offset) % 8)
    if aligned_offset != offset:
        candidates.append(aligned_offset)
    glb: bytes | None = None
    for candidate in candidates:
        if candidate + 12 <= len(data) and data[candidate : candidate + 4] == b"glTF":
            declared = struct.unpack_from("<I", data, candidate + 8)[0]
            if declared < 12 or candidate + declared > len(data):
                raise ModelConvertError(f"{label} 内嵌 GLB 声明长度非法: {declared}")
            glb = data[candidate : candidate + declared]
            break
    if glb is None:
        if offset < len(data) and data[offset : offset + 1] == b"{":
            raise ModelConvertError(
                f"{label} 内嵌的是 JSON glTF，当前仅支持 b3dm 内嵌 GLB（二进制 glTF）"
            )
        raise ModelConvertError(f"{label} 的 b3dm 内未找到内嵌 GLB")
    return glb


def _load_single_model(
    path: Path,
    *,
    root_dir: Path | None,
    base_dir: Path | None,
    label: str,
    warnings: list[str],
    cancel_check: Callable[[], None] | None = None,
) -> ModelGeometry:
    suffix = path.suffix.lower()
    if suffix == ".glb":
        data = _read_bytes(path, label)
        return parse_glb_bytes(
            data,
            label=label,
            allowed_root=root_dir,
            base_dir=base_dir or path.parent,
            warnings=warnings,
            cancel_check=cancel_check,
        )
    if suffix == ".gltf":
        text = _decode_text(_read_bytes(path, label), label)
        return parse_gltf_text(
            text,
            label=label,
            allowed_root=root_dir,
            base_dir=base_dir or path.parent,
            warnings=warnings,
            cancel_check=cancel_check,
        )
    if suffix == ".obj":
        text = _decode_text(_read_bytes(path, label), label)
        return parse_obj_text(
            text,
            label=label,
            allowed_root=root_dir,
            base_dir=base_dir or path.parent,
            warnings=warnings,
            cancel_check=cancel_check,
        )
    raise ModelConvertError(f"不支持的模型文件类型: {suffix or '<无扩展名>'}（{label}）")


def _load_geometry(
    descriptor: SourceDescriptor,
    *,
    warnings: list[str],
    cancel_check: Callable[[], None] | None,
    progress: Callable[[int], None] | None,
) -> ModelGeometry:
    """解析源几何；3D Tiles 源会合并全部可解析瓦片图元。"""

    _check_cancel(cancel_check)
    if progress is not None:
        progress(35)
    _check_cancel(cancel_check)
    if descriptor.kind == "3dtiles":
        inspection = descriptor.tileset_inspection
        if inspection is None:
            raise ModelConvertError("3D Tiles 源缺少包检查结果")
        root_dir = inspection.root_dir.resolve()
        allowed_root = (
            descriptor.root_dir.resolve() if descriptor.root_dir is not None else root_dir
        )
        supported: list[tuple[str, Path, str]] = []
        unsupported: list[str] = []
        for uri in inspection.summary.content_uris:
            _check_cancel(cancel_check)
            candidate = (root_dir / uri).resolve()
            if not candidate.is_relative_to(root_dir):
                raise ModelConvertError(f"3D Tiles 内容 URI 越出包根目录: {uri!r}")
            if candidate.is_symlink():
                raise ModelConvertError(f"3D Tiles 内容不允许符号链接: {uri!r}")
            if not candidate.is_file():
                raise ModelConvertError(f"3D Tiles 瓦片内容文件不存在: {uri!r}")
            suffix = candidate.suffix.lower()
            if suffix in _TILESET_CONTENT_SUFFIXES:
                supported.append((uri, candidate, suffix))
            else:
                unsupported.append(uri)
        if not supported:
            if unsupported:
                raise ModelConvertError(
                    "3D Tiles 包仅包含不支持的瓦片内容（如 .pnts/.i3dm），无法提取三角网格几何: "
                    + ", ".join(unsupported[:5])
                )
            raise ModelConvertError("3D Tiles 包没有任何 content.uri 瓦片内容可转换")
        for uri in unsupported:
            warnings.append(f"已忽略不支持的 3D Tiles 瓦片内容: {uri}")
        primitives: list[Primitive] = []
        total = len(supported)
        for index, (uri, content_path, suffix) in enumerate(supported):
            _check_cancel(cancel_check)
            if progress is not None:
                progress(38 + int(index * 16 / total))
            if suffix == ".glb":
                data = _read_bytes(content_path, uri)
                parsed = parse_glb_bytes(
                    data,
                    label=uri,
                    allowed_root=allowed_root,
                    base_dir=content_path.parent,
                    warnings=warnings,
                    cancel_check=cancel_check,
                )
            elif suffix == ".gltf":
                text = _decode_text(_read_bytes(content_path, uri), uri)
                parsed = parse_gltf_text(
                    text,
                    label=uri,
                    allowed_root=allowed_root,
                    base_dir=content_path.parent,
                    warnings=warnings,
                    cancel_check=cancel_check,
                )
            else:
                glb = _extract_b3dm_glb(_read_bytes(content_path, uri), label=uri)
                parsed = parse_glb_bytes(
                    glb,
                    label=f"{uri}（内嵌 GLB）",
                    allowed_root=allowed_root,
                    base_dir=content_path.parent,
                    warnings=warnings,
                    cancel_check=cancel_check,
                )
            primitives.extend(parsed.primitives)
        if not primitives:
            raise ModelConvertError("3D Tiles 包内未解析出任何三角网格几何")
        geometry = ModelGeometry(primitives=primitives)
        _check_cancel(cancel_check)
        if progress is not None:
            progress(58)
        return geometry
    if not descriptor.model_paths:
        raise ModelConvertError("未找到可转换的模型文件")
    model_path = descriptor.model_paths[0]
    geometry = _load_single_model(
        model_path,
        root_dir=descriptor.root_dir,
        base_dir=descriptor.base_dir,
        label=model_path.name,
        warnings=warnings,
        cancel_check=cancel_check,
    )
    _check_cancel(cancel_check)
    if progress is not None:
        progress(58)
    return geometry


# ---------------------------------------------------------------------------
# 高层转换入口
# ---------------------------------------------------------------------------


def should_copy_package(
    descriptor: SourceDescriptor,
    *,
    target_format: str,
    up_axis: str | None,
    scale: float,
) -> bool:
    """是否走 3D Tiles 原样复制路径（不重写 tileset、不解码几何）。"""

    return (
        descriptor.kind == "3dtiles"
        and target_format == "3dtiles"
        and scale == 1.0
        and (up_axis is None or up_axis == "Y")
        and descriptor.source_up_axis == "Y"
    )


def _file_formats_from_files(files: Mapping[str, bytes]) -> tuple[str, ...]:
    formats: set[str] = set()
    for name in files:
        suffix = PurePosixPath(name).suffix.lower().lstrip(".")
        if suffix:
            formats.add(suffix)
    return tuple(sorted(formats))


def _copy_package_result(
    descriptor: SourceDescriptor,
    *,
    warnings: list[str],
    cancel_check: Callable[[], None] | None,
    progress: Callable[[int], None] | None,
) -> ConversionResult:
    inspection = descriptor.tileset_inspection
    if inspection is None:
        raise ModelConvertError("3D Tiles 源缺少包检查结果")
    root = inspection.root_dir.resolve()
    files: dict[str, bytes] = {}
    for source_file in sorted(inspection.files, key=lambda item: item.as_posix()):
        _check_cancel(cancel_check)
        if source_file.is_symlink():
            raise ModelConvertError(f"3D Tiles 包内不允许符号链接: {source_file.name}")
        resolved = source_file.resolve()
        if not resolved.is_relative_to(root):
            raise ModelConvertError(f"3D Tiles 包内文件越出包根目录: {source_file.name}")
        try:
            relative = resolved.relative_to(root).as_posix()
        except ValueError as exc:  # pragma: no cover - 上面已校验
            raise ModelConvertError(f"3D Tiles 包内文件路径非法: {source_file.name}") from exc
        pure = PurePosixPath(relative)
        if (
            not relative
            or relative.startswith("/")
            or "\\" in relative
            or ".." in pure.parts
            or any(part in ("", ".") for part in relative.split("/"))
        ):
            raise ModelConvertError(f"3D Tiles 包内文件路径非法: {relative!r}")
        files[relative] = _read_bytes(resolved, relative)
    if "tileset.json" not in files:
        raise ModelConvertError("3D Tiles 包根目录缺少 tileset.json")
    _check_cancel(cancel_check)
    if progress is not None:
        progress(60)
    package_warnings = [*descriptor.warnings, *inspection.summary.bounding.warnings]
    all_warnings = list(dict.fromkeys([*warnings, *package_warnings]))
    formats = tuple(inspection.file_formats) or _file_formats_from_files(files)
    return ConversionResult(
        files=files,
        entry_file="tileset.json",
        source_format="3dtiles",
        target_format="3dtiles",
        up_axis="Y",
        source_up_axis="Y",
        scale=1.0,
        vertex_count=0,
        triangle_count=0,
        mesh_count=0,
        primitive_count=0,
        material_count=0,
        file_formats=formats,
        tile_count=inspection.summary.tile_count,
        asset_version=inspection.summary.asset_version,
        geometric_error=inspection.summary.geometric_error,
        source_tile_count=inspection.summary.tile_count,
        copy=True,
        model_file_count=inspection.model_file_count,
        warnings=all_warnings,
    )


def build_outputs(
    descriptor: SourceDescriptor,
    *,
    target_format: str,
    up_axis: str | None,
    scale: float,
    location: TilesetLocation | None = None,
    cancel_check: Callable[[], None] | None = None,
    progress: Callable[[int], None] | None = None,
) -> ConversionResult:
    """按目标格式转换源模型，返回产物字节、计数与警告（不触碰文件系统/对象存储）。"""

    if target_format not in TARGET_FORMATS:
        raise ModelConvertError(
            f"targetFormat 仅支持 glb / gltf / obj / 3dtiles，收到 {target_format!r}"
        )
    if up_axis is not None and up_axis not in UP_AXES:
        raise ModelConvertError(f"upAxis 仅支持 Y 或 Z，收到 {up_axis!r}")
    if not _is_finite_number(scale) or float(scale) <= 0.0:
        raise ModelConvertError("scale 必须是 > 0 的有限数值")
    scale = float(scale)
    desired_up = up_axis or "Y"
    warnings: list[str] = []

    if should_copy_package(descriptor, target_format=target_format, up_axis=up_axis, scale=scale):
        return _copy_package_result(
            descriptor, warnings=warnings, cancel_check=cancel_check, progress=progress
        )

    geometry = _load_geometry(
        descriptor, warnings=warnings, cancel_check=cancel_check, progress=progress
    )
    source_tile_count: int | None = None
    if descriptor.kind == "3dtiles" and descriptor.tileset_inspection is not None:
        source_tile_count = descriptor.tileset_inspection.summary.tile_count
    _check_cancel(cancel_check)
    rotate_up_axis(geometry, source_up=descriptor.source_up_axis, target_up=desired_up)
    scale_geometry(geometry, scale)
    _normalize_geometry_normals(geometry)
    _check_cancel(cancel_check)
    if progress is not None:
        progress(64)

    tile_count: int | None = None
    asset_version: str | None = None
    geometric_error: float | None = None
    files: dict[str, bytes]
    if target_format == "glb":
        files = {"model.glb": write_glb(geometry)}
        entry_file = "model.glb"
    elif target_format == "gltf":
        files = {"model.gltf": write_gltf(geometry)}
        entry_file = "model.gltf"
    elif target_format == "obj":
        files = {"model.obj": write_obj(geometry)}
        entry_file = "model.obj"
        warnings.append("OBJ 输出仅包含几何（v/vn/f），不导出材质与贴图")
    else:
        if location is None:
            raise ModelConvertError("生成单模型 3D Tiles 缺少定位信息")
        tileset = build_single_model_tileset(
            model_filename="model.glb",
            lng=location.center_lng,
            lat=location.center_lat,
            alt=location.center_alt,
            bounds=location.bbox,
            geometric_error=0.0,
        )
        if desired_up == "Z":
            tileset["asset"]["gltfUpAxis"] = "Z"
        tileset_bytes = (
            json.dumps(tileset, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        ).encode("utf-8")
        files = {"model.glb": write_glb(geometry), "tileset.json": tileset_bytes}
        entry_file = "tileset.json"
        tile_count = 1
        asset_version = "1.1"
        geometric_error = 0.0

    _check_cancel(cancel_check)
    if progress is not None:
        progress(68)
    return ConversionResult(
        files=files,
        entry_file=entry_file,
        source_format=descriptor.kind,
        target_format=target_format,
        up_axis=desired_up,
        source_up_axis=descriptor.source_up_axis,
        scale=scale,
        vertex_count=geometry.vertex_count,
        triangle_count=geometry.triangle_count,
        mesh_count=geometry.mesh_count,
        primitive_count=len(geometry.primitives),
        material_count=geometry.material_count,
        file_formats=("glb",) if target_format == "3dtiles" else _file_formats_from_files(files),
        tile_count=tile_count,
        asset_version=asset_version,
        geometric_error=geometric_error,
        source_tile_count=source_tile_count,
        copy=False,
        warnings=list(dict.fromkeys(warnings)),
    )


__all__ = [
    "MODEL_SOURCE_SUFFIXES",
    "TARGET_FORMATS",
    "UP_AXES",
    "ConversionResult",
    "Material",
    "ModelConvertError",
    "ModelGeometry",
    "Primitive",
    "SourceDescriptor",
    "TilesetLocation",
    "build_outputs",
    "inspect_source",
    "parse_glb_bytes",
    "parse_gltf_text",
    "parse_obj_text",
    "rotate_up_axis",
    "scale_geometry",
    "should_copy_package",
    "write_glb",
    "write_gltf",
    "write_obj",
]
