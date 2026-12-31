"""``build_geology_model`` 的地层封闭实体网格与 GLB 编码器（纯标准库实现）。

职责
----
- 把规则栅格高程场（顶面 ``top`` / 底面 ``bottom``，绝对高程，``[row][col]``，
  row 0 为最北、col 0 为最西）构建为单个地层的**封闭实体**三角网格：
  顶面 + 底面 + 北/东/南/西四面侧壁。
- 输出 glTF 2.0 本地坐标 ``+X=East, +Y=Up, -Z=North``（米），
  ``y = 绝对高程 - origin_alt``，消除大坐标抖动。
- 编码为 GLB（glTF 2.0 二进制）：每个地层一个具名节点
  ``{index}_{safe_code}``、一个网格、一个材质；几何数据写入单个 BIN chunk。
  输出可被 :func:`gis_processor.handlers.model_convert_core.parse_glb_bytes` 解析。

约定与实现要点
--------------
- **拓扑**：顶面/底面各自为行主序规则三角网；侧面按周界（西北角起，北→东→南→西）
  展开。顶/底与侧面在接缝处使用独立顶点（便于顶面/底面平滑法线与侧面硬边法线），
  但坐标逐位相同；按位置合并后每条无向边恰好被两个三角形反向共享（水密闭合）。
- **退化处理**：若某站位顶底重合（厚度为 0，尖灭），不生成该处的退化侧面三角形；
  相邻站位仍非退化时只生成有效的那个三角形，合并后仍保持闭合。
- **法线**：顶面由高程场梯度解析计算，``+Y`` 分量恒正；底面 ``-Y`` 分量恒负；
  侧面为水平向外的单位法线（北 ``-Z``、东 ``+X``、南 ``+Z``、西 ``-X``）。
- **UV（米制，世界尺度一致）**：
  顶面/底面 ``(east, north)``；侧面 ``(s, absolute_elevation)``，其中 ``s`` 为自
  西北角起沿周界累计的平面距离（米）。因此 UV 数值即真实米数，便于贴图平铺。
- **尺寸**：100x100 网格约 2.08 万顶点 / 4.0 万三角形，索引自动选用
  ``UNSIGNED_SHORT``（最大索引 <= 65535）或 ``UNSIGNED_INT``。
"""

from __future__ import annotations

import hashlib
import json
import math
import operator
import re
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "GeologyMeshError",
    "StratumMesh",
    "StratumSurface",
    "build_mesh",
    "default_color",
    "encode_glb",
    "safe_code",
    "stratum_path",
]

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

_MAX_SAFE_CODE_LENGTH = 64
_DEFAULT_SAFE_CODE = "stratum"
#: 允许的顶底微小反向误差（米）；超出该容差即视为穿插并报错，容差内的反向视为相等（clamp）。
_THICKNESS_TOL = 1e-6


def _float32_spacing(value: float) -> float:
    """返回 ``float32`` 在 ``value`` 量级上的一个 ULP。"""

    magnitude = abs(float(value))
    if not math.isfinite(magnitude):
        return 0.0
    if magnitude == 0.0:
        return 1.1920928955078125e-7
    return math.ldexp(1.0, math.frexp(magnitude)[1] - 24)


_UNSAFE_CODE_RE = re.compile(r"[^\w.\-]", re.UNICODE)
_MULTI_DOT_RE = re.compile(r"\.{2,}")
_MULTI_UNDERSCORE_RE = re.compile(r"_{2,}")

_GLB_MAGIC = b"glTF"
_GLB_VERSION = 2
_GLB_JSON_CHUNK = b"JSON"
_GLB_BIN_CHUNK = b"BIN\x00"

_COMPONENT_FLOAT = 5126
_COMPONENT_UNSIGNED_SHORT = 5123
_COMPONENT_UNSIGNED_INT = 5125
_TARGET_ARRAY_BUFFER = 34962
_TARGET_ELEMENT_ARRAY_BUFFER = 34963
_MODE_TRIANGLES = 4
_UINT16_MAX = 0xFFFF
_UINT32_MAX = 0xFFFFFFFF


class GeologyMeshError(ValueError):
    """地层实体网格输入非法或 GLB 编码失败时抛出。"""


# ---------------------------------------------------------------------------
# 配色
# ---------------------------------------------------------------------------

#: 未匹配到岩性时的确定性调色板（地质图常见色系，RGB 0..1）。
_PALETTE: tuple[tuple[float, float, float], ...] = (
    (0.91, 0.80, 0.55),  # 砂岩黄
    (0.72, 0.68, 0.60),  # 泥岩灰褐
    (0.55, 0.66, 0.58),  # 页岩灰绿
    (0.62, 0.78, 0.86),  # 灰岩蓝
    (0.78, 0.84, 0.88),  # 白云岩浅灰蓝
    (0.84, 0.62, 0.56),  # 花岗岩肉红
    (0.42, 0.44, 0.48),  # 玄武岩深灰
    (0.28, 0.27, 0.26),  # 煤层近黑
    (0.87, 0.66, 0.42),  # 砾岩橙褐
    (0.80, 0.74, 0.48),  # 粉砂岩土黄
    (0.63, 0.73, 0.45),  # 泥灰岩/其它灰绿
    (0.70, 0.55, 0.75),  # 变质岩紫
)

#: 岩性代码/名称（小写）到颜色的精确映射；短代码只做精确匹配，避免误命中。
_LITHOLOGY_COLORS: dict[str, tuple[float, float, float]] = {
    # 砂岩类
    "sandstone": (0.93, 0.82, 0.55),
    "sand": (0.93, 0.82, 0.55),
    "ss": (0.93, 0.82, 0.55),
    "sst": (0.93, 0.82, 0.55),
    "砂岩": (0.93, 0.82, 0.55),
    # 泥岩类
    "mudstone": (0.68, 0.60, 0.50),
    "mud": (0.68, 0.60, 0.50),
    "ms": (0.68, 0.60, 0.50),
    "泥岩": (0.68, 0.60, 0.50),
    # 页岩类
    "shale": (0.52, 0.62, 0.55),
    "sh": (0.52, 0.62, 0.55),
    "页岩": (0.52, 0.62, 0.55),
    # 粉砂岩
    "siltstone": (0.82, 0.74, 0.52),
    "silt": (0.82, 0.74, 0.52),
    "粉砂岩": (0.82, 0.74, 0.52),
    # 灰岩类
    "limestone": (0.56, 0.74, 0.86),
    "lime": (0.56, 0.74, 0.86),
    "ls": (0.56, 0.74, 0.86),
    "lst": (0.56, 0.74, 0.86),
    "灰岩": (0.56, 0.74, 0.86),
    "石灰岩": (0.56, 0.74, 0.86),
    # 白云岩
    "dolomite": (0.80, 0.85, 0.90),
    "dol": (0.80, 0.85, 0.90),
    "白云岩": (0.80, 0.85, 0.90),
    # 砾岩
    "conglomerate": (0.86, 0.64, 0.42),
    "congl": (0.86, 0.64, 0.42),
    "cg": (0.86, 0.64, 0.42),
    "cgl": (0.86, 0.64, 0.42),
    "砾岩": (0.86, 0.64, 0.42),
    # 岩浆岩
    "granite": (0.85, 0.62, 0.56),
    "gran": (0.85, 0.62, 0.56),
    "gr": (0.85, 0.62, 0.56),
    "花岗岩": (0.85, 0.62, 0.56),
    "basalt": (0.40, 0.42, 0.46),
    "bas": (0.40, 0.42, 0.46),
    "ba": (0.40, 0.42, 0.46),
    "玄武岩": (0.40, 0.42, 0.46),
    "andesite": (0.72, 0.56, 0.50),
    "安山岩": (0.72, 0.56, 0.50),
    "rhyolite": (0.86, 0.72, 0.62),
    "流纹岩": (0.86, 0.72, 0.62),
    "tuff": (0.76, 0.72, 0.58),
    "凝灰岩": (0.76, 0.72, 0.58),
    # 变质岩
    "gneiss": (0.62, 0.52, 0.66),
    "gn": (0.62, 0.52, 0.66),
    "片麻岩": (0.62, 0.52, 0.66),
    "schist": (0.58, 0.56, 0.68),
    "片岩": (0.58, 0.56, 0.68),
    "marble": (0.86, 0.84, 0.80),
    "大理岩": (0.86, 0.84, 0.80),
    "quartzite": (0.88, 0.80, 0.78),
    "石英岩": (0.88, 0.80, 0.78),
    "slate": (0.46, 0.52, 0.56),
    "板岩": (0.46, 0.52, 0.56),
    "phyllite": (0.56, 0.60, 0.56),
    "千枚岩": (0.56, 0.60, 0.56),
    # 可燃有机岩 / 蒸发岩 / 其它
    "coal": (0.24, 0.23, 0.22),
    "co": (0.24, 0.23, 0.22),
    "c": (0.24, 0.23, 0.22),
    "煤": (0.24, 0.23, 0.22),
    "煤层": (0.24, 0.23, 0.22),
    "peat": (0.40, 0.33, 0.24),
    "泥炭": (0.40, 0.33, 0.24),
    "gypsum": (0.90, 0.88, 0.80),
    "石膏": (0.90, 0.88, 0.80),
    "salt": (0.92, 0.90, 0.86),
    "halite": (0.92, 0.90, 0.86),
    "岩盐": (0.92, 0.90, 0.86),
    "盐岩": (0.92, 0.90, 0.86),
    "clay": (0.62, 0.55, 0.44),
    "粘土": (0.62, 0.55, 0.44),
    "黏土": (0.62, 0.55, 0.44),
    # V8 设计契约中的常见岩性代码（与标准配色方案保持相近色系）。
    "fill": (0.784, 0.663, 0.494),
    "素填土": (0.784, 0.663, 0.494),
    "silty_clay": (0.72, 0.64, 0.50),
    "粉质粘土": (0.72, 0.64, 0.50),
    "gravel": (0.80, 0.72, 0.55),
    "砾石": (0.80, 0.72, 0.55),
}

#: 子串匹配用的较长关键词（长度 >= 4 的英文词或非 ASCII 中文词），按长度降序。
_LITHOLOGY_WORDS: tuple[tuple[str, tuple[float, float, float]], ...] = tuple(
    sorted(
        (
            (key, value)
            for key, value in _LITHOLOGY_COLORS.items()
            if len(key) >= 4 or not key.isascii()
        ),
        key=lambda item: (-len(item[0]), item[0]),
    )
)


# ---------------------------------------------------------------------------
# 代号清洗 / 路径 / 默认配色
# ---------------------------------------------------------------------------


def safe_code(code: object) -> str:
    """把地层代号清洗为可安全用于文件名/节点名片段的字符串。

    - 保留 Unicode 文字字符（含中文）、数字、下划线、点与连字符；其余字符替换为 ``_``。
    - 连续点折叠为单个点、连续下划线折叠为单个下划线；去掉开头/结尾的点。
    - 空串或纯符号（如 ``".."``、``"../"``）回退为 ``"stratum"``。
    - 长度上限 64 个字符；返回值永不为空、不以点开头、不含路径分隔符。
    """

    if code is None:
        text = ""
    elif isinstance(code, str):
        text = code.strip()
    else:
        text = str(code).strip()
    cleaned = _UNSAFE_CODE_RE.sub("_", text)
    cleaned = _MULTI_DOT_RE.sub(".", cleaned)
    cleaned = _MULTI_UNDERSCORE_RE.sub("_", cleaned)
    cleaned = cleaned.lstrip(".")
    cleaned = cleaned.rstrip(". ")
    if len(cleaned) > _MAX_SAFE_CODE_LENGTH:
        cleaned = cleaned[:_MAX_SAFE_CODE_LENGTH].rstrip("._")
    if not cleaned or cleaned in {".", ".."}:
        return _DEFAULT_SAFE_CODE
    return cleaned


def stratum_path(index: int, stratum_code: str) -> str:
    """返回单地层 GLB 的相对路径 ``strata/{index}_{safe_code}.glb``。"""

    idx = _positive_index(index, "index")
    return f"strata/{idx}_{safe_code(stratum_code)}.glb"


def default_color(
    index: int, stratum_code: str, lithology_code: str | None = None
) -> tuple[float, float, float]:
    """返回确定性的地层 RGB 颜色（各分量 0..1）。

    - 若 ``lithology_code`` 命中内置岩性代码/名称（大小写不敏感，支持中英文与常见缩写，
      也支持包含关系如 ``"中粒砂岩"``），返回该岩性的地质图常用色。
    - 否则按 ``index``、``stratum_code`` 与 ``lithology_code`` 的 SHA-256 稳定散列到
      内置调色板；同一输入跨进程、跨平台结果一致（不使用 Python 随机化 ``hash``）。
    """

    idx = _int_like(index, "index")
    code = "" if stratum_code is None else str(stratum_code)
    lith = "" if lithology_code is None else str(lithology_code).strip().lower()
    if lith:
        matched = _LITHOLOGY_COLORS.get(lith)
        if matched is not None:
            return matched
        for needle, value in _LITHOLOGY_WORDS:
            if needle in lith:
                return value
    digest = hashlib.sha256(f"{idx}|{code}|{lith}".encode()).digest()
    slot = int.from_bytes(digest[:8], "big") % len(_PALETTE)
    return _PALETTE[slot]


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StratumSurface:
    """单个地层的顶/底高程场输入。

    ``top`` / ``bottom`` 为绝对高程（米），``[row][col]`` 规则二维数组；row 0 为最北、
    col 0 为最西。``color`` 为可选 RGB（0..1），省略时由 :func:`default_color` 决定。
    """

    index: int
    stratum_code: str
    stratum_name: str
    lithology_code: str | None
    top: Sequence[Sequence[float]]
    bottom: Sequence[Sequence[float]]
    color: tuple[float, float, float] | None = None


@dataclass(frozen=True, slots=True)
class StratumMesh:
    """构建完成的地层实体网格（不可变；坐标/法线/UV/索引均为元组）。

    - ``positions`` / ``normals``：``(x, y, z)``，glTF 本地坐标（+X=East, +Y=Up,
      -Z=North，米）；``y = 绝对高程 - origin_alt``。
    - ``uvs``：米制 UV；顶/底面 ``(east, north)``，侧面 ``(周长距离 s, 绝对高程)``。
    - ``indices``：三角形索引（每 3 个一组，CCW 朝外）。
    """

    index: int
    stratum_code: str
    stratum_name: str
    safe_code: str
    color: tuple[float, float, float]
    positions: tuple[tuple[float, float, float], ...]
    normals: tuple[tuple[float, float, float], ...]
    uvs: tuple[tuple[float, float], ...]
    indices: tuple[int, ...]
    vertex_count: int
    triangle_count: int

    @property
    def file_name(self) -> str:
        """单地层 GLB 文件名：``{index}_{safe_code}.glb``。"""

        return f"{self.index}_{self.safe_code}.glb"

    @property
    def node_name(self) -> str:
        """GLB 节点/网格名：``{index}_{safe_code}``。"""

        return f"{self.index}_{self.safe_code}"

    @property
    def path(self) -> str:
        """单地层 GLB 相对路径：``strata/{index}_{safe_code}.glb``。"""

        return f"strata/{self.file_name}"


# ---------------------------------------------------------------------------
# 校验辅助
# ---------------------------------------------------------------------------


def _int_like(value: object, what: str) -> int:
    if isinstance(value, bool):
        raise GeologyMeshError(f"{what} 必须是整数，收到布尔值")
    try:
        return operator.index(value)  # type: ignore[arg-type]
    except TypeError as exc:
        raise GeologyMeshError(f"{what} 必须是整数: {value!r}") from exc


def _positive_index(value: object, what: str) -> int:
    result = _int_like(value, what)
    if result < 1:
        raise GeologyMeshError(f"{what} 必须是 >= 1 的正整数（1-based）: {value!r}")
    return result


def _finite_float(value: object, what: str) -> float:
    if isinstance(value, (bool, str, bytes, bytearray)):
        raise GeologyMeshError(f"{what} 必须是有限数值: {value!r}")
    try:
        result = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise GeologyMeshError(f"{what} 必须是有限数值: {value!r}") from exc
    if not math.isfinite(result):
        raise GeologyMeshError(f"{what} 必须是有限数值: {value!r}")
    return result


def _validate_color(value: object, what: str) -> tuple[float, float, float]:
    if isinstance(value, (str, bytes, bytearray)):
        raise GeologyMeshError(f"{what} 必须是 3 个 [0, 1] 数值")
    try:
        items = list(value)  # type: ignore[arg-type]
    except TypeError as exc:
        raise GeologyMeshError(f"{what} 必须是 3 个 [0, 1] 数值") from exc
    if len(items) != 3:
        raise GeologyMeshError(f"{what} 必须恰好包含 3 个分量，收到 {len(items)} 个")
    channels: list[float] = []
    for position, item in enumerate(items):
        channel = _finite_float(item, f"{what}[{position}]")
        if channel < 0.0 or channel > 1.0:
            raise GeologyMeshError(f"{what}[{position}]={channel!r} 超出 [0, 1] 范围")
        channels.append(channel)
    return (channels[0], channels[1], channels[2])


def _read_height_field(name: str, grid: object) -> list[list[float]]:
    """把高程场规范化为 ``list[list[float]]``，并校验规则矩形且至少 2x2。"""

    if isinstance(grid, (str, bytes, bytearray)):
        raise GeologyMeshError(f"{name} 必须是二维数值数组")
    try:
        rows = list(grid)  # type: ignore[arg-type]
    except TypeError as exc:
        raise GeologyMeshError(f"{name} 必须是二维数值数组") from exc
    if not rows:
        raise GeologyMeshError(f"{name} 不能为空，至少需要 2x2 网格")
    width: int | None = None
    result: list[list[float]] = []
    for row_index, raw_row in enumerate(rows):
        if isinstance(raw_row, (str, bytes, bytearray)):
            raise GeologyMeshError(f"{name} 第 {row_index} 行必须是数值数组")
        try:
            items = list(raw_row)  # type: ignore[arg-type]
        except TypeError as exc:
            raise GeologyMeshError(f"{name} 第 {row_index} 行必须是数值数组") from exc
        if width is None:
            width = len(items)
        elif len(items) != width:
            raise GeologyMeshError(
                f"{name} 第 {row_index} 行有 {len(items)} 列，与首行 {width} 列不一致，"
                "必须为规则矩形栅格"
            )
        result.append(
            [
                _finite_float(item, f"{name}[{row_index}][{column_index}]")
                for column_index, item in enumerate(items)
            ]
        )
    height = len(result)
    assert width is not None
    if height < 2 or width < 2:
        raise GeologyMeshError(f"{name} 尺寸 {height}x{width} 非法，至少需要 2x2 网格")
    return result


def _normalize_height_pair(
    top: list[list[float]], bottom: list[list[float]], *, stratum_label: str
) -> tuple[list[list[float]], list[list[float]]]:
    """校验顶底尺寸一致、底面不高于顶面（容差内 clamp）；返回规范化副本。"""

    height = len(top)
    width = len(top[0])
    if len(bottom) != height or len(bottom[0]) != width:
        raise GeologyMeshError(
            f"{stratum_label} 的 top 尺寸 {height}x{width} 与 bottom 尺寸 "
            f"{len(bottom)}x{len(bottom[0])} 不一致"
        )
    checked_top: list[list[float]] = []
    checked_bottom: list[list[float]] = []
    for i in range(height):
        top_row = top[i]
        bottom_row = bottom[i]
        new_top_row: list[float] = []
        new_bottom_row: list[float] = []
        for j in range(width):
            top_value = top_row[j]
            bottom_value = bottom_row[j]
            if bottom_value > top_value:
                overshoot = bottom_value - top_value
                if overshoot > _THICKNESS_TOL:
                    raise GeologyMeshError(
                        f"{stratum_label} 的 bottom[{i}][{j}]={bottom_value!r} 高于 "
                        f"top[{i}][{j}]={top_value!r}（超出容差 {_THICKNESS_TOL:g} 米，"
                        "地层发生穿插）"
                    )
                bottom_value = top_value
            elif top_value - bottom_value <= max(
                _THICKNESS_TOL,
                2.0 * max(_float32_spacing(top_value), _float32_spacing(bottom_value)),
            ):
                # 亚微米 / float32 不可分辨的伪厚度在编码后会塌缩为重合顶点；
                # 提前归零，避免发出零面积侧壁三角形。
                bottom_value = top_value
            new_top_row.append(top_value)
            new_bottom_row.append(bottom_value)
        checked_top.append(new_top_row)
        checked_bottom.append(new_bottom_row)
    return checked_top, checked_bottom


# ---------------------------------------------------------------------------
# 高程场梯度与法线
# ---------------------------------------------------------------------------


def _height_gradients(
    field: list[list[float]], east: list[float], north: list[float]
) -> tuple[list[list[float]], list[list[float]]]:
    """返回高程场对 east / north 的梯度（边界单侧差分，内部中心差分；单位：米/米）。"""

    height = len(field)
    width = len(field[0])
    grad_east: list[list[float]] = [[0.0] * width for _ in range(height)]
    grad_north: list[list[float]] = [[0.0] * width for _ in range(height)]
    east_step = east[1] - east[0]
    east_span = east[-1] - east[-2]
    north_step = north[0] - north[1]
    north_span = north[-2] - north[-1]
    for i in range(height):
        row = field[i]
        for j in range(width):
            if j == 0:
                grad_east[i][j] = (row[1] - row[0]) / east_step
            elif j == width - 1:
                grad_east[i][j] = (row[-1] - row[-2]) / east_span
            else:
                grad_east[i][j] = (row[j + 1] - row[j - 1]) / (east[j + 1] - east[j - 1])
            if i == 0:
                grad_north[i][j] = (field[0][j] - field[1][j]) / north_step
            elif i == height - 1:
                grad_north[i][j] = (field[-2][j] - field[-1][j]) / north_span
            else:
                grad_north[i][j] = (field[i - 1][j] - field[i + 1][j]) / (
                    north[i - 1] - north[i + 1]
                )
    return grad_east, grad_north


def _unit_normal(x: float, y: float, z: float, *, what: str) -> tuple[float, float, float]:
    length = math.sqrt(x * x + y * y + z * z)
    if not math.isfinite(length) or length <= 1e-12:
        raise GeologyMeshError(f"{what} 法线退化（长度为 0）")
    return (x / length, y / length, z / length)


def _wall_layout(
    width: int, height: int
) -> tuple[list[tuple[int, int]], list[tuple[int, int, tuple[float, float, float]]]]:
    """返回周界闭合环（含回到西北角）以及四面侧壁的站位切片与水平外法线。

    环顺序：西北角 → 北边向东 → 东边向南 → 南边向西 → 西边向北 → 回到西北角。
    主方向（北/东/南/西）为顺时针俯视，对应外法线 ``-Z / +X / +Z / -X``。
    """

    loop: list[tuple[int, int]] = []
    for j in range(width):
        loop.append((0, j))
    for i in range(1, height):
        loop.append((i, width - 1))
    for j in range(width - 2, -1, -1):
        loop.append((height - 1, j))
    for i in range(height - 2, 0, -1):
        loop.append((i, 0))
    loop.append((0, 0))
    walls: list[tuple[int, int, tuple[float, float, float]]] = [
        (0, width, (0.0, 0.0, -1.0)),
        (width - 1, width - 1 + height, (1.0, 0.0, 0.0)),
        (width + height - 2, width + height - 2 + width, (0.0, 0.0, 1.0)),
        (
            2 * width + height - 3,
            2 * width + height - 3 + height,
            (-1.0, 0.0, 0.0),
        ),
    ]
    return loop, walls


# ---------------------------------------------------------------------------
# 网格构建
# ---------------------------------------------------------------------------


def build_mesh(
    *,
    index: int,
    stratum_code: str,
    stratum_name: str,
    lithology_code: str | None = None,
    top: Sequence[Sequence[float]],
    bottom: Sequence[Sequence[float]],
    min_east: float,
    max_east: float,
    min_north: float,
    max_north: float,
    origin_alt: float,
    color: Sequence[float] | None = None,
) -> StratumMesh:
    """构建单个地层的封闭实体网格（顶面 + 底面 + 四面侧壁）。

    参数
    ----
    index:
        1-based 地层序号（正整数）。
    stratum_code / stratum_name / lithology_code:
        地层代号、名称、可选岩性代码（用于默认配色）。
    top / bottom:
        绝对高程场 ``[row][col]``（米）；row 0 最北、col 0 最西；须为同尺寸规则矩形，
        至少 2x2，全部有限，且每点 ``bottom <= top``（容差 1e-6 米内自动 clamp 到相等）。
        某站位顶底相等（尖灭）时不生成该处退化侧面三角形；若整个地层全零厚度，
        侧面不生成任何三角形（只输出顶、底两层重合薄片），零厚度地层建议由上层剔除。
    min_east / max_east / min_north / max_north:
        平面范围（局部 ENU 米），网格按双线性端点精确内插。
    origin_alt:
        局部坐标原点的高程（米）；``y = 绝对高程 - origin_alt``。
    color:
        可选 RGB（0..1）；省略时用 :func:`default_color`。

    异常
    ----
    :class:`GeologyMeshError`
        参数非法、网格尺寸/数值非法、底面高于顶面等。
    """

    idx = _positive_index(index, "index")
    if not isinstance(stratum_code, str) or not stratum_code.strip():
        raise GeologyMeshError("stratum_code 必须是非空字符串")
    code = stratum_code.strip()
    if not isinstance(stratum_name, str):
        raise GeologyMeshError("stratum_name 必须是字符串")
    name = stratum_name.strip()
    if lithology_code is None:
        lith = None
    elif isinstance(lithology_code, str):
        lith = lithology_code.strip() or None
    else:
        raise GeologyMeshError("lithology_code 必须是字符串或 None")

    top_rows = _read_height_field("top", top)
    bottom_rows = _read_height_field("bottom", bottom)
    label = f"地层 {idx}（{code}）"
    top_rows, bottom_rows = _normalize_height_pair(top_rows, bottom_rows, stratum_label=label)

    origin = _finite_float(origin_alt, "origin_alt")
    west = _finite_float(min_east, "min_east")
    east_max = _finite_float(max_east, "max_east")
    south = _finite_float(min_north, "min_north")
    north_max = _finite_float(max_north, "max_north")
    if east_max <= west:
        raise GeologyMeshError(f"max_east={east_max!r} 必须大于 min_east={west!r}")
    if north_max <= south:
        raise GeologyMeshError(f"max_north={north_max!r} 必须大于 min_north={south!r}")

    safe = safe_code(code)
    if color is None:
        chosen_color = default_color(idx, code, lith)
    else:
        chosen_color = _validate_color(color, "color")

    height = len(top_rows)
    width = len(top_rows[0])

    # 平面坐标：j 自西向东，i 自北向南；端点精确取边界值。
    east_coords = [west + (east_max - west) * (j / (width - 1)) for j in range(width)]
    east_coords[0] = west
    east_coords[-1] = east_max
    north_coords = [north_max - (north_max - south) * (i / (height - 1)) for i in range(height)]
    north_coords[0] = north_max
    north_coords[-1] = south

    # 本地 y 预先计算一次；顶面与侧壁共用同一数值，保证接缝逐位一致。
    top_local = [[top_rows[i][j] - origin for j in range(width)] for i in range(height)]
    bottom_local = [[bottom_rows[i][j] - origin for j in range(width)] for i in range(height)]

    top_gx, top_gn = _height_gradients(top_rows, east_coords, north_coords)
    bottom_gx, bottom_gn = _height_gradients(bottom_rows, east_coords, north_coords)

    positions: list[tuple[float, float, float]] = []
    normals: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    indices: list[int] = []

    # ---- 顶面（+Y 朝外，CCW） ----
    for i in range(height):
        north_value = north_coords[i]
        z_value = -north_value
        local_row = top_local[i]
        for j in range(width):
            positions.append((east_coords[j], local_row[j], z_value))
            normals.append(_unit_normal(-top_gx[i][j], 1.0, top_gn[i][j], what=f"{label} 顶面"))
            uvs.append((east_coords[j], north_value))
    for i in range(height - 1):
        row_base = i * width
        next_row_base = row_base + width
        for j in range(width - 1):
            a = row_base + j
            b = a + 1
            c = next_row_base + j
            d = c + 1
            indices.extend((a, c, b, b, c, d))

    # ---- 底面（-Y 朝外，反向绕序） ----
    bottom_base = len(positions)
    for i in range(height):
        north_value = north_coords[i]
        z_value = -north_value
        local_row = bottom_local[i]
        for j in range(width):
            positions.append((east_coords[j], local_row[j], z_value))
            normals.append(
                _unit_normal(bottom_gx[i][j], -1.0, -bottom_gn[i][j], what=f"{label} 底面")
            )
            uvs.append((east_coords[j], north_value))
    for i in range(height - 1):
        row_base = bottom_base + i * width
        next_row_base = row_base + width
        for j in range(width - 1):
            a = row_base + j
            b = a + 1
            c = next_row_base + j
            d = c + 1
            # 底面使用 NW-SE 对角线（与顶面 NE-SW 相反）：当某四边形
            # 恰有零厚度对角顶点（如仅一个角点保留厚度）时，避免顶/底面
            # 沿同一条零厚度对角线重合造成 4 个三角形共享一条边。
            indices.extend((a, b, d, a, d, c))

    # ---- 四面侧壁 ----
    loop, walls = _wall_layout(width, height)
    perimeter_s = [0.0] * len(loop)
    for k in range(1, len(loop)):
        prev_i, prev_j = loop[k - 1]
        cur_i, cur_j = loop[k]
        plan_distance = math.hypot(
            east_coords[cur_j] - east_coords[prev_j],
            north_coords[cur_i] - north_coords[prev_i],
        )
        perimeter_s[k] = perimeter_s[k - 1] + plan_distance

    for start, end, wall_normal in walls:
        wall_base = len(positions)
        for k in range(start, end):
            i, j = loop[k]
            s_value = perimeter_s[k]
            x_value = east_coords[j]
            z_value = -north_coords[i]
            # 每个站位依次写入顶、底两个顶点；接缝坐标与顶/底面逐位相同。
            positions.append((x_value, top_local[i][j], z_value))
            normals.append(wall_normal)
            uvs.append((s_value, top_rows[i][j]))
            positions.append((x_value, bottom_local[i][j], z_value))
            normals.append(wall_normal)
            uvs.append((s_value, bottom_rows[i][j]))
        station_count = end - start
        for offset in range(station_count - 1):
            t0 = wall_base + 2 * offset
            b0 = t0 + 1
            t1 = t0 + 2
            b1 = t0 + 3
            i0, j0 = loop[start + offset]
            i1, j1 = loop[start + offset + 1]
            thickness0 = top_local[i0][j0] - bottom_local[i0][j0]
            thickness1 = top_local[i1][j1] - bottom_local[i1][j1]
            if thickness0 > 0.0 and thickness1 > 0.0:
                indices.extend((t0, t1, b1, t0, b1, b0))
            elif thickness1 > 0.0:
                # 起点尖灭（T0 == B0）：仅保留有效三角形。
                indices.extend((t0, t1, b1))
            elif thickness0 > 0.0:
                # 终点尖灭（T1 == B1）：仅保留有效三角形。
                indices.extend((t0, b1, b0))
            # 两端均尖灭：跳过整个退化四边形。

    return StratumMesh(
        index=idx,
        stratum_code=code,
        stratum_name=name,
        safe_code=safe,
        color=chosen_color,
        positions=tuple(positions),
        normals=tuple(normals),
        uvs=tuple(uvs),
        indices=tuple(indices),
        vertex_count=len(positions),
        triangle_count=len(indices) // 3,
    )


# ---------------------------------------------------------------------------
# GLB 编码
# ---------------------------------------------------------------------------


def _add_buffer_view(
    blob: bytearray,
    buffer_views: list[dict[str, Any]],
    data: bytes,
    target: int,
) -> int:
    """向 BIN 追加 4 字节对齐的 bufferView，返回其索引。"""

    padding = (-len(blob)) % 4
    if padding:
        blob.extend(b"\x00" * padding)
    offset = len(blob)
    blob.extend(data)
    buffer_views.append(
        {
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": len(data),
            "target": target,
        }
    )
    return len(buffer_views) - 1


def _validated_mesh(
    mesh: object,
) -> tuple[
    str,
    int,
    tuple[float, float, float],
    list[tuple[float, float, float]],
    list[tuple[float, float, float]],
    list[tuple[float, float]],
    list[int],
]:
    """校验待编码的 ``StratumMesh``，返回规范化字段（法线统一归一化）。"""

    if not isinstance(mesh, StratumMesh):
        raise GeologyMeshError("encode_glb 的 meshes 元素必须为 StratumMesh")
    idx = _positive_index(mesh.index, "StratumMesh.index")
    if not isinstance(mesh.stratum_code, str) or not mesh.stratum_code.strip():
        raise GeologyMeshError("StratumMesh.stratum_code 必须是非空字符串")
    if not isinstance(mesh.stratum_name, str):
        raise GeologyMeshError("StratumMesh.stratum_name 必须是字符串")
    if not isinstance(mesh.safe_code, str) or not mesh.safe_code:
        raise GeologyMeshError("StratumMesh.safe_code 必须是非空字符串")
    if safe_code(mesh.safe_code) != mesh.safe_code:
        raise GeologyMeshError(f"StratumMesh.safe_code 不是合法的清洗结果: {mesh.safe_code!r}")
    node_name = f"{idx}_{mesh.safe_code}"
    color = _validate_color(mesh.color, f"{node_name}.color")

    try:
        raw_positions = list(mesh.positions)
        raw_normals = list(mesh.normals)
        raw_uvs = list(mesh.uvs)
        raw_indices = list(mesh.indices)
    except TypeError as exc:
        raise GeologyMeshError(f"{node_name} 的顶点/索引数据必须是可迭代序列") from exc
    vertex_total = len(raw_positions)
    if vertex_total == 0:
        raise GeologyMeshError(f"{node_name} 不含任何顶点")
    if len(raw_normals) != vertex_total:
        raise GeologyMeshError(
            f"{node_name} 的 NORMAL 数量（{len(raw_normals)}）与 POSITION 数量"
            f"（{vertex_total}）不一致"
        )
    if len(raw_uvs) != vertex_total:
        raise GeologyMeshError(
            f"{node_name} 的 TEXCOORD_0 数量（{len(raw_uvs)}）与 POSITION 数量"
            f"（{vertex_total}）不一致"
        )
    if _int_like(mesh.vertex_count, f"{node_name}.vertex_count") != vertex_total:
        raise GeologyMeshError(
            f"{node_name} 的 vertex_count={mesh.vertex_count!r} 与实际顶点数 {vertex_total} 不一致"
        )
    if len(raw_indices) % 3 != 0:
        raise GeologyMeshError(f"{node_name} 的索引数量 {len(raw_indices)} 不是 3 的倍数")
    triangle_total = len(raw_indices) // 3
    if triangle_total == 0:
        raise GeologyMeshError(f"{node_name} 不含任何三角形")
    if _int_like(mesh.triangle_count, f"{node_name}.triangle_count") != triangle_total:
        raise GeologyMeshError(
            f"{node_name} 的 triangle_count={mesh.triangle_count!r} 与实际三角形数"
            f" {triangle_total} 不一致"
        )

    positions: list[tuple[float, float, float]] = []
    for k, raw in enumerate(raw_positions):
        values = _vector_components(raw, 3, f"{node_name}.positions[{k}]")
        positions.append((values[0], values[1], values[2]))
    normals: list[tuple[float, float, float]] = []
    for k, raw in enumerate(raw_normals):
        values = _vector_components(raw, 3, f"{node_name}.normals[{k}]")
        nx, ny, nz = values
        length = math.sqrt(nx * nx + ny * ny + nz * nz)
        if not math.isfinite(length) or length <= 1e-12:
            raise GeologyMeshError(f"{node_name}.normals[{k}] 是零向量或非有限向量")
        normals.append((nx / length, ny / length, nz / length))
    uvs: list[tuple[float, float]] = []
    for k, raw in enumerate(raw_uvs):
        values = _vector_components(raw, 2, f"{node_name}.uvs[{k}]")
        uvs.append((values[0], values[1]))
    indices: list[int] = []
    for k, raw in enumerate(raw_indices):
        value = _int_like(raw, f"{node_name}.indices[{k}]")
        if value < 0 or value >= vertex_total:
            raise GeologyMeshError(
                f"{node_name}.indices[{k}]={value} 越界（顶点数 {vertex_total}）"
            )
        indices.append(value)
    return node_name, idx, color, positions, normals, uvs, indices


def _vector_components(raw: object, width: int, what: str) -> tuple[float, ...]:
    if isinstance(raw, (str, bytes, bytearray)):
        raise GeologyMeshError(f"{what} 必须是 {width} 个有限数值")
    try:
        items = list(raw)  # type: ignore[arg-type]
    except TypeError as exc:
        raise GeologyMeshError(f"{what} 必须是 {width} 个有限数值") from exc
    if len(items) != width:
        raise GeologyMeshError(f"{what} 必须包含 {width} 个数值，收到 {len(items)} 个")
    return tuple(_finite_float(item, f"{what}[{position}]") for position, item in enumerate(items))


def _pack_float_triples(values: list[tuple[float, ...]]) -> tuple[bytes, list[float], list[float]]:
    """把定长浮点向量打包为 float32 小端字节；返回 (bytes, 每分量最小值, 每分量最大值)。"""

    width = len(values[0])
    flat = [component for vector in values for component in vector]
    try:
        packed = struct.pack(f"<{len(flat)}f", *flat)
    except (OverflowError, struct.error) as exc:
        raise GeologyMeshError("网格坐标/法线/UV 超出 float32 可表示范围") from exc
    rounded = struct.unpack(f"<{len(flat)}f", packed)
    mins = [min(rounded[offset::width]) for offset in range(width)]
    maxs = [max(rounded[offset::width]) for offset in range(width)]
    return packed, mins, maxs


def encode_glb(
    meshes: Sequence[StratumMesh], *, generator: str = "gis-processor build_geology_model"
) -> bytes:
    """把一个或多个 :class:`StratumMesh` 编码为 glTF 2.0 GLB 字节。

    - 每个 mesh 生成一个具名节点 ``{index}_{safe_code}``（``extras`` 含
      ``stratumCode`` / ``stratumName`` / ``index``）、一个网格与一个 PBR 材质
      （``baseColorFactor``、``doubleSided: true``）。
    - 所有几何写入单个 BIN chunk：每个图元含 ``POSITION``（带 min/max）、
      ``NORMAL``、``TEXCOORD_0`` 与 ``indices``（最大索引 <= 65535 用 uint16，
      否则用 uint32）；bufferView 按 4 字节对齐并标注 ``target``。
    - JSON chunk 以空格补齐到 4 字节边界，BIN chunk 以零补齐；头部总长度与 chunk
      长度严格一致。输出可直接交给
      :func:`gis_processor.handlers.model_convert_core.parse_glb_bytes`。

    单地层独立 GLB 与多地层合并 ``model.glb`` 使用同一编码器（传入单元素/多元素列表）。
    """

    if not isinstance(generator, str) or not generator.strip():
        raise GeologyMeshError("generator 必须是非空字符串")
    if isinstance(meshes, (str, bytes, bytearray)):
        raise GeologyMeshError("meshes 必须是 StratumMesh 序列")
    try:
        mesh_list = list(meshes)
    except TypeError as exc:
        raise GeologyMeshError("meshes 必须是 StratumMesh 序列") from exc
    if not mesh_list:
        raise GeologyMeshError("encode_glb 至少需要一个地层网格")

    blob = bytearray()
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    mesh_defs: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = []
    seen_node_names: set[str] = set()

    for mesh_index, raw_mesh in enumerate(mesh_list):
        node_name, stratum_index, color, positions, normals, uvs, indices = _validated_mesh(
            raw_mesh
        )
        if node_name in seen_node_names:
            raise GeologyMeshError(f"节点名重复: {node_name!r}，每个地层必须唯一")
        seen_node_names.add(node_name)
        mesh: StratumMesh = raw_mesh  # type: ignore[assignment]

        vertex_total = len(positions)
        position_bytes, position_min, position_max = _pack_float_triples(positions)
        position_view = _add_buffer_view(blob, buffer_views, position_bytes, _TARGET_ARRAY_BUFFER)
        position_accessor = len(accessors)
        accessors.append(
            {
                "bufferView": position_view,
                "componentType": _COMPONENT_FLOAT,
                "count": vertex_total,
                "type": "VEC3",
                "min": position_min,
                "max": position_max,
            }
        )

        normal_bytes, _, _ = _pack_float_triples(normals)
        normal_view = _add_buffer_view(blob, buffer_views, normal_bytes, _TARGET_ARRAY_BUFFER)
        normal_accessor = len(accessors)
        accessors.append(
            {
                "bufferView": normal_view,
                "componentType": _COMPONENT_FLOAT,
                "count": vertex_total,
                "type": "VEC3",
            }
        )

        uv_bytes, _, _ = _pack_float_triples(uvs)
        uv_view = _add_buffer_view(blob, buffer_views, uv_bytes, _TARGET_ARRAY_BUFFER)
        uv_accessor = len(accessors)
        accessors.append(
            {
                "bufferView": uv_view,
                "componentType": _COMPONENT_FLOAT,
                "count": vertex_total,
                "type": "VEC2",
            }
        )

        max_index = max(indices)
        if max_index <= _UINT16_MAX:
            index_bytes = struct.pack(f"<{len(indices)}H", *indices)
            index_component = _COMPONENT_UNSIGNED_SHORT
        elif max_index <= _UINT32_MAX:
            index_bytes = struct.pack(f"<{len(indices)}I", *indices)
            index_component = _COMPONENT_UNSIGNED_INT
        else:
            raise GeologyMeshError(f"{node_name} 的索引 {max_index} 超出 uint32 范围")
        index_view = _add_buffer_view(blob, buffer_views, index_bytes, _TARGET_ELEMENT_ARRAY_BUFFER)
        index_accessor = len(accessors)
        accessors.append(
            {
                "bufferView": index_view,
                "componentType": index_component,
                "count": len(indices),
                "type": "SCALAR",
            }
        )

        extras = {
            "stratumCode": mesh.stratum_code,
            "stratumName": mesh.stratum_name,
            "index": stratum_index,
        }
        mesh_defs.append(
            {
                "name": node_name,
                "extras": extras,
                "primitives": [
                    {
                        "attributes": {
                            "POSITION": position_accessor,
                            "NORMAL": normal_accessor,
                            "TEXCOORD_0": uv_accessor,
                        },
                        "indices": index_accessor,
                        "material": mesh_index,
                        "mode": _MODE_TRIANGLES,
                    }
                ],
            }
        )
        materials.append(
            {
                "name": mesh.stratum_name or node_name,
                "pbrMetallicRoughness": {
                    "baseColorFactor": [color[0], color[1], color[2], 1.0],
                    "metallicFactor": 0.0,
                    "roughnessFactor": 0.9,
                },
                "doubleSided": True,
                "extras": extras,
            }
        )
        nodes.append({"name": node_name, "mesh": mesh_index, "extras": extras})

    # BIN chunk 补齐到 4 字节边界（零填充）。
    bin_padding = (-len(blob)) % 4
    if bin_padding:
        blob.extend(b"\x00" * bin_padding)
    bin_chunk = bytes(blob)

    document: dict[str, Any] = {
        "asset": {"version": "2.0", "generator": generator},
        "scene": 0,
        "scenes": [{"name": "geology_model", "nodes": list(range(len(mesh_list)))}],
        "nodes": nodes,
        "meshes": mesh_defs,
        "materials": materials,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(bin_chunk)}],
    }
    try:
        json_bytes = json.dumps(
            document,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise GeologyMeshError(f"GLB JSON 序列化失败: {exc}") from exc
    json_padding = (-len(json_bytes)) % 4
    json_chunk = json_bytes + b" " * json_padding
    total_length = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    if total_length > 0xFFFFFFFF:
        raise GeologyMeshError("GLB 总长度超出 4 GiB 上限")
    header = struct.pack("<4sII", _GLB_MAGIC, _GLB_VERSION, total_length)
    json_header = struct.pack("<I4s", len(json_chunk), _GLB_JSON_CHUNK)
    bin_header = struct.pack("<I4s", len(bin_chunk), _GLB_BIN_CHUNK)
    return header + json_header + json_chunk + bin_header + bin_chunk
