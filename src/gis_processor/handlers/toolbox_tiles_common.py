"""toolbox 后处理共享工具：列主序 4x4 矩阵、3D Tiles 包安全文件操作与图片格式判定。

被 ``toolbox_3dtiles_transform``、``toolbox_3dtiles_process``、``toolbox_tiles_package``
及其纯逻辑模块复用。本模块不访问对象存储、数据库或网络，也不启动子进程，便于用
纯单元测试覆盖矩阵数学、包复制边界与图片魔数校验。
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError

# ---------------------------------------------------------------------------
# 参数读取（camelCase 主键 + snake_case 兼容，数值/布尔字符串容错）
# ---------------------------------------------------------------------------

MISSING_PARAM: Any = object()
_SNAKE_BOUNDARY_RE = re.compile(r"(?<!^)(?=[A-Z])")


def lookup_param(params: Mapping[str, Any], key: str) -> Any:
    """按 camelCase ``key`` 或其 snake_case 别名取值；均缺失时返回 ``MISSING_PARAM``。"""

    if key in params:
        return params[key]
    alias = _SNAKE_BOUNDARY_RE.sub("_", key).lower()
    if alias in params:
        return params[alias]
    return MISSING_PARAM


def is_missing_param(raw: Any) -> bool:
    """``None``、纯空白字符串与哨兵均视为未提供（表单空串表示不修改）。"""

    if raw is MISSING_PARAM or raw is None:
        return True
    return isinstance(raw, str) and not raw.strip()


def coerce_finite_float(raw: Any, *, label: str) -> float:
    """把数值或数值字符串解析为有限浮点；bool/NaN/Inf/其它类型一律拒绝。"""

    if isinstance(raw, bool):
        raise HandlerError(f"{label} 必须是有限数值，收到 {raw!r}")
    if isinstance(raw, (int, float)):
        value = float(raw)
    elif isinstance(raw, str):
        try:
            value = float(raw.strip())
        except ValueError as exc:
            raise HandlerError(f"{label} 必须是有限数值，收到 {raw!r}") from exc
    else:
        raise HandlerError(f"{label} 必须是有限数值，收到 {raw!r}")
    if not math.isfinite(value):
        raise HandlerError(f"{label} 必须是有限数值，收到 {raw!r}")
    return value


def read_bool_param(
    params: Mapping[str, Any], key: str, default: bool, *, label: str | None = None
) -> bool:
    """解析布尔参数：接受 bool、0/1 与 true/false/yes/no/on/off 字符串。"""

    name = label or key
    raw = lookup_param(params, key)
    if is_missing_param(raw):
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        token = raw.strip().lower()
        if token in ("true", "1", "yes", "on"):
            return True
        if token in ("false", "0", "no", "off"):
            return False
    raise HandlerError(f"{name} 必须是布尔值 true/false，收到 {raw!r}")


# ---------------------------------------------------------------------------
# 列主序 4x4 矩阵（与 3D Tiles ``transform`` 的存储顺序一致）
# ---------------------------------------------------------------------------


def parse_matrix16(value: Any, *, label: str = "root.transform") -> list[float]:
    """校验并解析 16 个有限数值（列主序 4x4 矩阵）。"""

    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)) or len(value) != 16:
        raise HandlerError(f"{label} 必须是 16 个有限数值组成的数组")
    result: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise HandlerError(f"{label} 只能包含数值，收到 {item!r}")
        number = float(item)
        if not math.isfinite(number):
            raise HandlerError(f"{label} 不能包含 NaN/Inf")
        result.append(number)
    return result


def mat4_identity() -> list[float]:
    """单位矩阵（列主序）。"""

    return [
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


def mat4_multiply(a: Sequence[float], b: Sequence[float]) -> list[float]:
    """列主序矩阵乘法 ``a * b``：对列向量 ``p`` 有 ``(a*b)*p = a*(b*p)``。"""

    out = [0.0] * 16
    for col in range(4):
        for row in range(4):
            out[col * 4 + row] = sum(a[k * 4 + row] * b[col * 4 + k] for k in range(4))
    return out


def mat4_transform_point(
    matrix: Sequence[float], x: float, y: float, z: float
) -> tuple[float, float, float]:
    """以列主序矩阵变换三维点（含平移，按齐次坐标 w=1）。"""

    return (
        matrix[0] * x + matrix[4] * y + matrix[8] * z + matrix[12],
        matrix[1] * x + matrix[5] * y + matrix[9] * z + matrix[13],
        matrix[2] * x + matrix[6] * y + matrix[10] * z + matrix[14],
    )


def mat4_scale_factor(matrix: Sequence[float]) -> float:
    """取 3x3 线性部分的最大列范数，作为非均匀缩放的等效尺度。"""

    return max(
        math.sqrt(matrix[c * 4] ** 2 + matrix[c * 4 + 1] ** 2 + matrix[c * 4 + 2] ** 2)
        for c in range(3)
    )


def mat4_translation(x: float, y: float, z: float) -> list[float]:
    """平移矩阵（平移量位于列主序第 12/13/14 个元素）。"""

    return [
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
        float(x),
        float(y),
        float(z),
        1.0,
    ]


def mat4_scale(scale: float) -> list[float]:
    """各向同性缩放矩阵。"""

    value = float(scale)
    return [
        value,
        0.0,
        0.0,
        0.0,
        0.0,
        value,
        0.0,
        0.0,
        0.0,
        0.0,
        value,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    ]


def mat4_rotation_z(degrees: float) -> list[float]:
    """绕局部 +Z（ENU 上方向）旋转 ``heading``：正角把 +X（东）转向 +Y（北）。"""

    rad = math.radians(degrees)
    cos, sin = math.cos(rad), math.sin(rad)
    return [
        cos,
        sin,
        0.0,
        0.0,
        -sin,
        cos,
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


def mat4_rotation_x(degrees: float) -> list[float]:
    """绕局部 +X（ENU 东方向）旋转 ``pitch``：正角把 +Y（北）转向 +Z（上）。"""

    rad = math.radians(degrees)
    cos, sin = math.cos(rad), math.sin(rad)
    return [
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        cos,
        sin,
        0.0,
        0.0,
        -sin,
        cos,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    ]


def mat4_rotation_y(degrees: float) -> list[float]:
    """绕局部 +Y（ENU 北方向）旋转 ``roll``：正角把 +Z（上）转向 +X（东）。"""

    rad = math.radians(degrees)
    cos, sin = math.cos(rad), math.sin(rad)
    return [
        cos,
        0.0,
        -sin,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        sin,
        0.0,
        cos,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    ]


def compose_local_matrix(
    *,
    offset: tuple[float, float, float],
    heading: float,
    pitch: float,
    roll: float,
    scale: float,
) -> list[float]:
    """组合局部变换 ``M = T(offset) * Rz(heading) * Rx(pitch) * Ry(roll) * S(scale)``。

    - 平移位于最外层（父坐标系/锚点 ENU 系的东、北、上，单位米），不受旋转缩放影响。
    - 旋转顺序：先 ``roll``（绕 +Y 北），再 ``pitch``（绕 +X 东），最后 ``heading``
      （绕 +Z 上）；均为右手系，角度制。
    - 缩放为各向同性，先于旋转作用于模型坐标。
    """

    rotation = mat4_multiply(
        mat4_rotation_z(heading),
        mat4_multiply(mat4_rotation_x(pitch), mat4_rotation_y(roll)),
    )
    scaled = mat4_multiply(rotation, mat4_scale(scale))
    return mat4_multiply(mat4_translation(*offset), scaled)


# ---------------------------------------------------------------------------
# 图片格式判定（瓦片打包与转换共用）
# ---------------------------------------------------------------------------

_IMAGE_EXT_ALIASES: dict[str, str] = {
    "png": "png",
    "jpg": "jpg",
    "jpeg": "jpg",
    "webp": "webp",
}
SUPPORTED_IMAGE_FORMATS: tuple[str, ...] = ("png", "jpg", "webp")


def normalize_image_ext(ext: str) -> str | None:
    """归一化图片扩展名：``jpeg`` → ``jpg``；不支持时返回 ``None``。"""

    token = str(ext).strip().lower().lstrip(".")
    return _IMAGE_EXT_ALIASES.get(token)


def detect_image_format(data: bytes) -> str | None:
    """按魔数识别 ``png`` / ``jpg`` / ``webp``；无法识别返回 ``None``。"""

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


# ---------------------------------------------------------------------------
# 受限 JSON 读写
# ---------------------------------------------------------------------------


def read_bounded_json(path: Path, *, max_bytes: int, label: str) -> Any:
    """读取不超过 ``max_bytes`` 的 UTF-8 JSON 文件；错误信息带中文标签。"""

    if not path.is_file() or path.is_symlink():
        raise HandlerError(f"{label} 不存在或不是普通文件: {path.name}")
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise HandlerError(f"读取 {label} 失败: {exc}") from exc
    if size > max_bytes:
        raise HandlerError(f"{label} 过大（{size} 字节，超过上限 {max_bytes}）")
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise HandlerError(f"{label} 不是合法 UTF-8 文本: {exc}") from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise HandlerError(f"{label} 不是合法 JSON: {exc}") from exc


def write_json_file(path: Path, payload: Any) -> None:
    """以 UTF-8（保留中文、2 空格缩进、末尾换行）写出 JSON 文件。"""

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
    except (OSError, ValueError) as exc:
        raise HandlerError(f"写入 JSON 文件 {path.name} 失败: {exc}") from exc


# ---------------------------------------------------------------------------
# 包目录安全复制（防符号链接/越界/超限）
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PackageCopyResult:
    """一次包目录安全复制的结果。"""

    file_count: int
    total_bytes: int
    files: tuple[str, ...]


def _is_within(path: Path, root: Path) -> bool:
    try:
        return path.is_relative_to(root)
    except ValueError:  # pragma: no cover - Windows 跨盘符
        return False


def copy_package_tree(
    source_root: Path,
    destination_root: Path,
    *,
    exclude: Sequence[Path] = (),
    max_files: int | None = None,
    max_bytes: int | None = None,
    label: str = "3D Tiles 包",
) -> PackageCopyResult:
    """把 ``source_root`` 下全部普通文件按相对路径复制到 ``destination_root``。

    - 拒绝源树内任何符号链接（含目录链接）；拒绝解析后越出源根的文件。
    - 支持 ``destination_root`` 位于源树内（递归时跳过目标目录）。
    - 复制前按 ``max_files`` / ``max_bytes`` 限额拦截，复制后校验文件大小一致。
    - ``exclude`` 为不参与复制的绝对/相对源路径（例如非 ``tileset.json`` 命名的入口）。
    """

    try:
        source = source_root.resolve(strict=True)
    except OSError as exc:
        raise HandlerError(f"{label} 源目录不存在: {source_root.name}") from exc
    if not source.is_dir():
        raise HandlerError(f"{label} 源路径不是目录: {source_root.name}")
    destination = destination_root
    destination.mkdir(parents=True, exist_ok=True)
    destination_resolved = destination.resolve()
    if destination_resolved == source:
        raise HandlerError(f"{label} 输出目录不能与输入目录相同: {source.name}")
    excluded = {Path(item).resolve() for item in exclude}

    files: list[str] = []
    total_bytes = 0
    for current, dir_names, file_names in os.walk(source, followlinks=False):
        current_path = Path(current)
        dir_names.sort()
        file_names.sort()
        kept_dirs: list[str] = []
        for name in dir_names:
            child = current_path / name
            if child.is_symlink():
                raise HandlerError(
                    f"{label} 内不允许符号链接目录: {child.relative_to(source).as_posix()}"
                )
            resolved = child.resolve()
            if not _is_within(resolved, source):
                raise HandlerError(
                    f"{label} 目录越出包根目录: {child.relative_to(source).as_posix()}"
                )
            if resolved == destination_resolved or _is_within(resolved, destination_resolved):
                # 输出目录位于输入目录内部时避免递归复制自身。
                continue
            kept_dirs.append(name)
        dir_names[:] = kept_dirs
        for name in file_names:
            path = current_path / name
            relative = path.relative_to(source)
            if path.is_symlink():
                raise HandlerError(f"{label} 内不允许符号链接文件: {relative.as_posix()}")
            if not path.is_file():
                continue
            resolved = path.resolve()
            if not _is_within(resolved, source):
                raise HandlerError(f"{label} 文件越出包根目录: {relative.as_posix()}")
            if resolved in excluded:
                continue
            if _is_within(resolved, destination_resolved):
                continue
            try:
                size = path.stat().st_size
            except OSError as exc:
                raise HandlerError(f"读取 {label} 文件 {relative.as_posix()} 失败: {exc}") from exc
            next_count = len(files) + 1
            if max_files is not None and next_count > max_files:
                raise HandlerError(f"{label} 文件数超过上限 {max_files}（跳过超大包）")
            next_bytes = total_bytes + size
            if max_bytes is not None and next_bytes > max_bytes:
                raise HandlerError(f"{label} 总大小超过上限 {max_bytes} 字节（跳过超大包）")
            target = destination / relative
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
                copied_size = target.stat().st_size
            except OSError as exc:
                raise HandlerError(f"复制 {label} 文件 {relative.as_posix()} 失败: {exc}") from exc
            if copied_size != size:
                raise HandlerError(f"复制 {label} 文件 {relative.as_posix()} 后大小不一致")
            files.append(relative.as_posix())
            total_bytes = next_bytes
    return PackageCopyResult(
        file_count=len(files),
        total_bytes=total_bytes,
        files=tuple(files),
    )


def tree_stats(root: Path, *, label: str = "输出目录") -> tuple[int, int]:
    """统计目录内普通文件数与字节数；发现符号链接或越界路径直接报错。"""

    try:
        base = root.resolve(strict=True)
    except OSError as exc:
        raise HandlerError(f"{label} 不存在: {root.name}") from exc
    if not base.is_dir():
        raise HandlerError(f"{label} 不是目录: {root.name}")
    count = 0
    total = 0
    for current, dir_names, file_names in os.walk(base, followlinks=False):
        current_path = Path(current)
        dir_names.sort()
        file_names.sort()
        for name in dir_names:
            child = current_path / name
            if child.is_symlink():
                raise HandlerError(f"{label} 内不允许符号链接目录: {child.name}")
        for name in file_names:
            path = current_path / name
            if path.is_symlink():
                raise HandlerError(f"{label} 内不允许符号链接文件: {path.name}")
            if not path.is_file():
                continue
            if not _is_within(path.resolve(), base):
                raise HandlerError(f"{label} 内文件越出根目录: {path.name}")
            try:
                total += path.stat().st_size
            except OSError as exc:
                raise HandlerError(f"读取 {label} 文件 {path.name} 失败: {exc}") from exc
            count += 1
    return count, total


def is_finite_number(value: Any) -> bool:
    """判断是否为非 bool 的有限数值。"""

    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


__all__ = [
    "MISSING_PARAM",
    "SUPPORTED_IMAGE_FORMATS",
    "PackageCopyResult",
    "coerce_finite_float",
    "compose_local_matrix",
    "copy_package_tree",
    "detect_image_format",
    "is_finite_number",
    "is_missing_param",
    "lookup_param",
    "mat4_identity",
    "mat4_multiply",
    "mat4_rotation_x",
    "mat4_rotation_y",
    "mat4_rotation_z",
    "mat4_scale",
    "mat4_scale_factor",
    "mat4_transform_point",
    "mat4_translation",
    "normalize_image_ext",
    "parse_matrix16",
    "read_bool_param",
    "read_bounded_json",
    "tree_stats",
    "write_json_file",
]
