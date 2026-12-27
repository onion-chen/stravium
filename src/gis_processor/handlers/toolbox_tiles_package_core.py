"""瓦片打包纯逻辑：散列瓦片目录 / MBTiles 读取、格式转换与目录/ZIP/MBTiles 输出。

术语与约定
==========

- 内部统一以 **XYZ**（Slippy Map，y=0 在北）坐标 ``(z, x, y_xyz)`` 暂存瓦片；
  输入若按 TMS（y=0 在南）编号，读取时先翻转为 XYZ 再合并去重。
- ``tileScheme`` 是**输出** y 编号规则：``directory`` / ``zip`` 直接以
  ``{z}/{x}/{y}.{ext}`` 写出，``mbtiles`` 的 ``tiles.tile_row`` 也按该规则编号，
  并在 ``metadata`` 表写入 ``scheme`` 行。
- 标准 MBTiles 1.3 规范默认 ``tile_row`` 为 TMS（y 自南向北，y_tms = 2^z-1-y_xyz），
  且规范本身未定义 ``scheme`` 元数据键。本算子保持 ``tileScheme`` 参数语义一致：
  默认 ``tileScheme=xyz`` 时 MBTiles 内按 XYZ 编号并写入 ``scheme=xyz``，同时输出
  warning 提醒非 scheme-aware 的读取器；如需要严格符合 MBTiles 默认约定，请显式传
  ``tileScheme=tms``。
- 输入方向的判定：散列目录 / ZIP 解包目录默认 ``xyz``，可由所在目录链上的
  ``metadata.json``（``scheme`` / ``tileScheme`` / ``tile_scheme``）覆盖；MBTiles
  默认 ``tms``，可由 ``metadata`` 表的 ``scheme`` 覆盖；参数 ``inputScheme``
  （别名 ``sourceScheme``）优先级最高，显式覆盖全部输入。
- 图片仅支持 ``png`` / ``jpg``（``jpeg`` 归一化为 ``jpg``） / ``webp``；``imageFormat``
  可取 ``keep`` / ``png`` / ``webp`` / ``jpg``。``keep`` 保留原编码与字节；转换由
  Pillow 完成，转 ``jpg`` 时透明通道以白色背景合成。MBTiles 只能声明单一格式：
  ``imageFormat=keep`` 且输入混合了多种图片格式时明确报错，请指定目标格式。
- 多输入按顺序处理，相同 ``(z, x_xyz, y_xyz)`` 由后者覆盖前者并记录 warning。
- 本模块不访问对象存储/数据库（MBTiles 为本地 SQLite 文件）、不启动子进程、
  不访问网络。
"""

from __future__ import annotations

import io
import math
import os
import re
import shutil
import sqlite3
import zipfile
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError
from gis_processor.handlers.toolbox_tiles_common import (
    SUPPORTED_IMAGE_FORMATS,
    detect_image_format,
    is_missing_param,
    lookup_param,
    normalize_image_ext,
    read_bounded_json,
    tree_stats,
    write_json_file,
)

MIN_ZOOM = 0
MAX_ZOOM = 22
METADATA_JSON = "metadata.json"
METADATA_MAX_BYTES = 1024 * 1024
MBTILES_FILE = "tiles.mbtiles"
ZIP_FILE = "tiles.zip"
DEFAULT_LAYER_NAME = "tiles"

_OUTPUT_FORMATS = ("mbtiles", "directory", "zip")
_IMAGE_FORMATS = ("keep", "png", "webp", "jpg")
_SCHEME_ALIASES = {"xyz": "xyz", "slippy": "xyz", "osm": "xyz", "tms": "tms"}
_TILE_PATH_RE = re.compile(
    r"^(?P<prefix>(?:.*/)?)(?P<z>\d+)/(?P<x>\d+)/(?P<y>\d+)\.(?P<ext>[A-Za-z0-9]+)$"
)
_SQLITE_MAGIC = b"SQLite format 3\x00"


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PackageOptions:
    """``toolbox_tiles_package`` 的已校验参数。"""

    output_format: str = "mbtiles"
    tile_scheme: str = "xyz"
    image_format: str = "keep"
    min_zoom: int | None = None
    max_zoom: int | None = None
    input_scheme: str | None = None


def _parse_zoom(raw: Any, *, label: str) -> int | None:
    """解析可省略的缩放级别（整数、整数值浮点或纯整数字符串；空值返回 None）。"""

    if is_missing_param(raw):
        return None
    message = f"{label} 必须是 {MIN_ZOOM}–{MAX_ZOOM} 的整数，收到 {raw!r}"
    if isinstance(raw, bool):
        raise HandlerError(message)
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, float) and raw.is_integer():
        value = int(raw)
    elif isinstance(raw, str) and re.fullmatch(r"[+-]?\d+", raw.strip()):
        value = int(raw.strip())
    else:
        raise HandlerError(message)
    if not MIN_ZOOM <= value <= MAX_ZOOM:
        raise HandlerError(f"{label} 必须在 {MIN_ZOOM}–{MAX_ZOOM} 之间，收到 {value}")
    return value


def _parse_scheme(raw: Any, *, label: str) -> str | None:
    if is_missing_param(raw):
        return None
    if not isinstance(raw, str):
        raise HandlerError(f"{label} 必须是字符串 xyz/tms，收到 {raw!r}")
    token = raw.strip().lower()
    if token not in _SCHEME_ALIASES:
        raise HandlerError(f"{label} 仅支持 xyz / tms，收到 {raw!r}")
    return _SCHEME_ALIASES[token]


def parse_package_params(params: Mapping[str, Any]) -> PackageOptions:
    """校验并归一化 ``toolbox_tiles_package`` 参数。

    兼容 camelCase 与 snake_case 别名、数值/布尔字符串；缺失或空白字符串取默认值，
    未知键忽略。
    """

    if not isinstance(params, Mapping):
        raise HandlerError("任务参数必须是 JSON 对象")

    raw_output = lookup_param(params, "outputFormat")
    if is_missing_param(raw_output):
        raw_output = "mbtiles"
    if not isinstance(raw_output, str) or raw_output.strip().lower() not in _OUTPUT_FORMATS:
        raise HandlerError(f"outputFormat 仅支持 mbtiles / directory / zip，收到 {raw_output!r}")
    output_format = raw_output.strip().lower()

    raw_scheme = lookup_param(params, "tileScheme")
    if is_missing_param(raw_scheme):
        raw_scheme = "xyz"
    if not isinstance(raw_scheme, str) or raw_scheme.strip().lower() not in ("xyz", "tms"):
        raise HandlerError(f"tileScheme 仅支持 xyz / tms，收到 {raw_scheme!r}")
    tile_scheme = raw_scheme.strip().lower()

    raw_image = lookup_param(params, "imageFormat")
    if is_missing_param(raw_image):
        raw_image = "keep"
    if not isinstance(raw_image, str):
        raise HandlerError(f"imageFormat 仅支持 keep / png / webp / jpg，收到 {raw_image!r}")
    image_token = raw_image.strip().lower().lstrip(".")
    image_format = "jpg" if image_token == "jpeg" else image_token
    if image_format not in _IMAGE_FORMATS:
        raise HandlerError(f"imageFormat 仅支持 keep / png / webp / jpg，收到 {raw_image!r}")

    min_zoom = _parse_zoom(lookup_param(params, "minZoom"), label="minZoom")
    max_zoom = _parse_zoom(lookup_param(params, "maxZoom"), label="maxZoom")
    if min_zoom is not None and max_zoom is not None and min_zoom > max_zoom:
        raise HandlerError(f"minZoom={min_zoom} 不能大于 maxZoom={max_zoom}")

    input_scheme: str | None = None
    for key in ("inputScheme", "sourceScheme"):
        raw_input = lookup_param(params, key)
        if is_missing_param(raw_input):
            continue
        input_scheme = _parse_scheme(raw_input, label=key)
        if input_scheme is not None:
            break

    return PackageOptions(
        output_format=output_format,
        tile_scheme=tile_scheme,
        image_format=image_format,
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        input_scheme=input_scheme,
    )


# ---------------------------------------------------------------------------
# 瓦片坐标与 WGS84 范围
# ---------------------------------------------------------------------------


def validate_tile_coords(z: Any, x: Any, y: Any, *, source: str) -> tuple[int, int, int]:
    """校验瓦片行列号：z∈[0,22]、x/y∈[0, 2^z-1]；返回 ``(z, x, y)`` 整数。"""

    for name, value in (("z", z), ("x", x), ("y", y)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise HandlerError(f"瓦片坐标非法（{name} 必须是整数）: {source}")
    if not MIN_ZOOM <= z <= MAX_ZOOM:
        raise HandlerError(f"瓦片缩放级别 z={z} 越界（仅支持 {MIN_ZOOM}–{MAX_ZOOM}）: {source}")
    limit = (1 << z) - 1
    if not (0 <= x <= limit and 0 <= y <= limit):
        raise HandlerError(f"瓦片行列号越界（z={z} 时 x/y 必须在 0–{limit}）: {source}")
    return z, x, y


def tile_wgs84_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """XYZ 瓦片 ``(z, x, y)`` 的 WGS84 包围盒 ``(west, south, east, north)``。"""

    count = float(1 << z)
    west = x / count * 360.0 - 180.0
    east = (x + 1) / count * 360.0 - 180.0
    north = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y / count))))
    south = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * (y + 1) / count))))
    return west, south, east, north


def bounds_from_tiles(tiles: Sequence[Any]) -> tuple[float, float, float, float]:
    """按 XYZ 瓦片集合反算 WGS84 并集包围盒；``tiles`` 元素需有 ``z/x/y`` 属性。"""

    west = 180.0
    south = 90.0
    east = -180.0
    north = -90.0
    for tile in tiles:
        tile_west, tile_south, tile_east, tile_north = tile_wgs84_bounds(
            int(tile.z), int(tile.x), int(tile.y)
        )
        west = min(west, tile_west)
        south = min(south, tile_south)
        east = max(east, tile_east)
        north = max(north, tile_north)
    if west > east or south > north:  # pragma: no cover - 空集合由调用方拦截
        raise HandlerError("瓦片集合为空，无法计算 WGS84 范围")
    return west, south, east, north


# ---------------------------------------------------------------------------
# 输入扫描：散列瓦片目录
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RawTile:
    """一个待归一化的源瓦片（``y`` 为源方案的原始编号）。"""

    z: int
    x: int
    y: int
    ext: str
    source: str
    path: Path | None = None
    data: bytes | None = None

    def load(self) -> bytes:
        """读取瓦片字节（目录输入按需读文件，MBTiles 输入直接返回内存数据）。"""

        if self.data is not None:
            return self.data
        if self.path is None:  # pragma: no cover - 构造约束
            raise HandlerError(f"瓦片 {self.source} 缺少数据来源")
        try:
            return self.path.read_bytes()
        except OSError as exc:
            raise HandlerError(f"读取瓦片文件失败（{self.source}）: {exc}") from exc


@dataclass(slots=True)
class DirectoryScan:
    """一次散列瓦片目录扫描结果。"""

    tile_root: Path
    tiles: list[RawTile]
    declared_scheme: str | None
    ignored_files: int = 0


def _hidden_or_macosx(parts: Sequence[str]) -> bool:
    return any(part == "__MACOSX" or part.startswith(".") for part in parts)


def _find_metadata_in_ancestors(tile_root: Path, input_root: Path) -> Path | None:
    """从瓦片根目录向上（含 ``input_root``）查找最近的 ``metadata.json``。"""

    current = tile_root.resolve()
    root = input_root.resolve()
    while True:
        candidate = current / METADATA_JSON
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
        if current == root or current.parent == current:
            return None
        if not current.is_relative_to(root):
            return None
        current = current.parent


def _read_declared_scheme(meta_path: Path) -> str | None:
    payload = read_bounded_json(meta_path, max_bytes=METADATA_MAX_BYTES, label=METADATA_JSON)
    if not isinstance(payload, Mapping):
        raise HandlerError(f"{METADATA_JSON}（{meta_path.name}）顶层必须是 JSON 对象")
    for key in ("scheme", "tileScheme", "tile_scheme"):
        if key in payload and payload[key] is not None:
            return _parse_scheme(payload[key], label=f"{METADATA_JSON} 的 {key}")
    return None


def scan_directory_tiles(root: Path) -> DirectoryScan:
    """扫描瓦片目录，识别唯一瓦片根目录与形如 ``{z}/{x}/{y}.{ext}`` 的瓦片。"""

    candidate_root = Path(root)
    if candidate_root.is_symlink():
        raise HandlerError(f"瓦片输入目录不允许符号链接: {candidate_root.name}")
    if not candidate_root.is_dir():
        raise HandlerError(f"瓦片输入目录不存在: {candidate_root.name}")
    base = candidate_root.resolve()
    matches: list[tuple[Path, str, re.Match[str]]] = []
    ignored = 0
    for current, dir_names, file_names in os.walk(base, followlinks=False):
        current_path = Path(current)
        dir_names.sort()
        file_names.sort()
        kept_dirs: list[str] = []
        for name in dir_names:
            child = current_path / name
            if child.is_symlink():
                raise HandlerError(
                    f"瓦片输入目录内不允许符号链接目录: {child.relative_to(base).as_posix()}"
                )
            if _hidden_or_macosx((name,)):
                continue
            kept_dirs.append(name)
        dir_names[:] = kept_dirs
        for name in file_names:
            path = current_path / name
            relative = path.relative_to(base).as_posix()
            if _hidden_or_macosx(relative.split("/")):
                continue
            if path.is_symlink():
                raise HandlerError(f"瓦片输入目录内不允许符号链接文件: {relative}")
            if not path.is_file():
                continue
            match = _TILE_PATH_RE.match(relative)
            if match is None:
                ignored += 1
                continue
            matches.append((path, relative, match))

    if not matches:
        raise HandlerError("未在输入目录中找到形如 {z}/{x}/{y}.{png|jpg|webp} 的瓦片文件")
    prefixes = sorted({match.group("prefix") for _, _, match in matches})
    if len(prefixes) > 1:
        described = ", ".join(repr(prefix.rstrip("/") or "<根目录>") for prefix in prefixes)
        raise HandlerError(f"输入目录内存在多个瓦片根目录，无法确定打包范围：{described}")
    prefix = prefixes[0]
    tile_root = base / prefix if prefix else base

    tiles: list[RawTile] = []
    for path, relative, match in matches:
        raw_ext = match.group("ext")
        ext = normalize_image_ext(raw_ext)
        if ext is None:
            raise HandlerError(
                f"不支持的瓦片图片格式 .{raw_ext.lower()}（仅支持 png/jpg/webp）：{relative}"
            )
        z = int(match.group("z"))
        x = int(match.group("x"))
        y = int(match.group("y"))
        validate_tile_coords(z, x, y, source=relative)
        tiles.append(RawTile(z=z, x=x, y=y, ext=ext, source=relative, path=path))
    tiles.sort(key=lambda item: (item.z, item.x, item.y, item.ext, item.source))

    declared: str | None = None
    meta_path = _find_metadata_in_ancestors(tile_root, base)
    if meta_path is not None:
        declared = _read_declared_scheme(meta_path)
    return DirectoryScan(
        tile_root=tile_root, tiles=tiles, declared_scheme=declared, ignored_files=ignored
    )


# ---------------------------------------------------------------------------
# 输入扫描：MBTiles
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MbtilesInfo:
    """MBTiles 元数据与瓦片统计。"""

    path: Path
    format: str | None
    scheme: str | None
    metadata: dict[str, str]
    tile_count: int
    total_bytes: int
    warnings: tuple[str, ...]


def _connect_readonly(path: Path) -> sqlite3.Connection:
    try:
        uri = f"{path.resolve().as_uri()}?mode=ro"
        return sqlite3.connect(uri, uri=True)
    except (sqlite3.Error, ValueError, OSError) as exc:
        raise HandlerError(f"打开 MBTiles 失败（{path.name}）: {exc}") from exc


def _normalize_mbtiles_format(raw: str | None) -> str | None:
    if raw is None:
        return None
    token = raw.strip().lower().lstrip(".")
    if not token:
        return None
    if token == "jpeg":
        return "jpg"
    if token not in SUPPORTED_IMAGE_FORMATS:
        raise HandlerError(f"仅支持栅格 MBTiles（format=png/jpg/webp），收到 format={raw!r}")
    return token


def inspect_mbtiles(
    path: Path, *, max_tiles: int | None = None, max_bytes: int | None = None
) -> MbtilesInfo:
    """校验 MBTiles 文件（SQLite 头、metadata/tiles 表、format 与配额）。"""

    if path.is_symlink():
        raise HandlerError(f"MBTiles 输入不允许符号链接: {path.name}")
    if not path.is_file():
        raise HandlerError(f"MBTiles 输入不存在或不是文件: {path.name}")
    try:
        with path.open("rb") as handle:
            header = handle.read(len(_SQLITE_MAGIC))
    except OSError as exc:
        raise HandlerError(f"读取 MBTiles 文件头失败（{path.name}）: {exc}") from exc
    if header != _SQLITE_MAGIC:
        raise HandlerError(
            f"不是合法的 MBTiles（缺少 SQLite 文件头）: {path.name}；"
            "散列瓦片请以目录或 ZIP 形式输入"
        )

    warnings: list[str] = []
    connection = _connect_readonly(path)
    try:
        metadata: dict[str, str] = {}
        try:
            rows = connection.execute("SELECT name, value FROM metadata").fetchall()
        except sqlite3.Error:
            rows = []
        for name, value in rows:
            if isinstance(name, str):
                metadata[name] = "" if value is None else str(value)
        tile_format = _normalize_mbtiles_format(metadata.get("format"))

        declared_scheme: str | None = None
        raw_scheme = (
            metadata.get("scheme") or metadata.get("tileScheme") or metadata.get("tile_scheme")
        )
        if raw_scheme is not None and str(raw_scheme).strip():
            token = str(raw_scheme).strip().lower()
            if token in _SCHEME_ALIASES:
                declared_scheme = _SCHEME_ALIASES[token]
            else:
                warnings.append(
                    f"MBTiles metadata 的 scheme={raw_scheme!r} 无法识别，已按默认 tms 处理"
                )
        try:
            row = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(LENGTH(tile_data)), 0) FROM tiles"
            ).fetchone()
        except sqlite3.Error as exc:
            raise HandlerError(f"不是合法的 MBTiles（缺少 tiles 表或结构不符）: {exc}") from exc
        tile_count = int(row[0]) if row is not None else 0
        total_bytes = int(row[1]) if row is not None else 0
    except HandlerError:
        raise
    except sqlite3.Error as exc:
        raise HandlerError(f"读取 MBTiles 失败（{path.name}）: {exc}") from exc
    finally:
        connection.close()

    if tile_count <= 0:
        raise HandlerError(f"MBTiles 内没有瓦片（tiles 表为空）: {path.name}")
    if max_tiles is not None and tile_count > max_tiles:
        raise HandlerError(f"MBTiles 瓦片数 {tile_count} 超过上限 {max_tiles}: {path.name}")
    if max_bytes is not None and total_bytes > max_bytes:
        raise HandlerError(
            f"MBTiles 瓦片总大小 {total_bytes} 字节超过上限 {max_bytes}: {path.name}"
        )
    return MbtilesInfo(
        path=path,
        format=tile_format,
        scheme=declared_scheme,
        metadata=metadata,
        tile_count=tile_count,
        total_bytes=total_bytes,
        warnings=tuple(warnings),
    )


def iter_mbtiles_tiles(info: MbtilesInfo) -> Iterator[RawTile]:
    """按 ``(z, x, y)`` 顺序迭代 MBTiles 瓦片，校验坐标、非空与图片魔数。"""

    connection = _connect_readonly(info.path)
    try:
        cursor = connection.execute(
            "SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles "
            "ORDER BY zoom_level, tile_column, tile_row"
        )
        for zoom, column, row, data in cursor:
            label = f"{info.path.name} z={zoom} x={column} y={row}"
            z, x, y = validate_tile_coords(zoom, column, row, source=label)
            if data is None:
                raise HandlerError(f"MBTiles 瓦片数据为空: {label}")
            raw = bytes(data)
            if not raw:
                raise HandlerError(f"MBTiles 瓦片数据为空（0 字节）: {label}")
            detected = detect_image_format(raw)
            if detected is None:
                raise HandlerError(f"MBTiles 瓦片内容不是可识别的 png/jpg/webp 图片: {label}")
            if info.format is not None and detected != info.format:
                raise HandlerError(
                    f"MBTiles 瓦片内容格式（{detected}）与 metadata.format="
                    f"{info.format} 不一致: {label}"
                )
            yield RawTile(
                z=z,
                x=x,
                y=y,
                ext=detected,
                source=label,
                data=raw,
            )
    except HandlerError:
        raise
    except sqlite3.Error as exc:
        raise HandlerError(f"读取 MBTiles 瓦片失败（{info.path.name}）: {exc}") from exc
    finally:
        connection.close()


# ---------------------------------------------------------------------------
# 合并收集（去重覆盖、过滤、统一切到 XYZ 暂存）
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StagedTile:
    """暂存于 XYZ 规范布局的瓦片（``y`` 恒为 XYZ 编号）。"""

    z: int
    x: int
    y: int
    ext: str
    path: Path
    size: int


@dataclass(slots=True)
class InputSummary:
    """单个输入的收集摘要。"""

    index: int
    kind: str
    source: str
    declaredScheme: str | None
    appliedScheme: str
    tileCount: int
    keptCount: int


@dataclass(slots=True)
class CollectResult:
    """多输入收集与暂存结果。"""

    tiles: list[StagedTile]
    inputs: list[InputSummary]
    warnings: list[str] = field(default_factory=list)
    input_tile_count: int = 0
    filtered_count: int = 0
    override_count: int = 0
    duplicate_samples: list[str] = field(default_factory=list)


def _classify_input(path: Path) -> str:
    if path.is_symlink():
        raise HandlerError(f"瓦片输入不允许符号链接: {path.name}")
    if path.is_dir():
        return "directory"
    if path.is_file():
        if path.suffix.lower() in (".mbtiles", ".sqlite", ".db"):
            return "mbtiles"
        try:
            with path.open("rb") as handle:
                header = handle.read(len(_SQLITE_MAGIC))
        except OSError as exc:
            raise HandlerError(f"读取瓦片输入失败（{path.name}）: {exc}") from exc
        if header == _SQLITE_MAGIC:
            return "mbtiles"
        raise HandlerError(
            f"不支持的瓦片输入 {path.name!r}：仅支持散列瓦片目录、MBTiles（SQLite）或含瓦片的 ZIP"
        )
    raise HandlerError(f"瓦片输入路径不存在: {path.name}")


def _write_staged(staging_dir: Path, z: int, x: int, y: int, ext: str, data: bytes) -> Path:
    target = staging_dir / str(z) / str(x) / f"{y}.{ext}"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    except OSError as exc:
        raise HandlerError(f"暂存瓦片 {z}/{x}/{y}.{ext} 失败: {exc}") from exc
    return target


def collect_tiles(
    inputs: Sequence[Path],
    options: PackageOptions,
    *,
    staging_dir: Path,
    max_tiles: int | None = None,
    max_bytes: int | None = None,
) -> CollectResult:
    """读取全部输入瓦片，校验后统一暂存为 XYZ 布局并合并去重。

    - 缩放过滤（``minZoom``/``maxZoom``）在写入暂存前完成；
    - 相同 ``(z, x, y_xyz)`` 后者覆盖前者，计数并记录样例；
    - 每个瓦片校验非空、扩展名与图片魔数一致。
    """

    if not inputs:
        raise HandlerError("没有可读取的瓦片输入")
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)

    staged: dict[tuple[int, int, int], StagedTile] = {}
    summaries: list[InputSummary] = []
    warnings: list[str] = []
    duplicate_samples: list[str] = []
    override_count = 0
    filtered_count = 0
    input_tile_count = 0
    total_bytes = 0

    for index, input_path in enumerate(inputs):
        path = Path(input_path)
        kind = _classify_input(path)
        label = path.name or str(path)
        declared: str | None = None
        if kind == "directory":
            scan = scan_directory_tiles(path)
            declared = scan.declared_scheme
            detected = declared or "xyz"
            applied = options.input_scheme or detected
            raw_tiles: Iterator[RawTile] = iter(scan.tiles)
        else:
            info = inspect_mbtiles(path)
            declared = info.scheme
            warnings.extend(f"{label}: {item}" for item in info.warnings)
            detected = declared or "tms"
            applied = options.input_scheme or detected
            raw_tiles = iter_mbtiles_tiles(info)

        tile_count = 0
        kept_count = 0
        for raw in raw_tiles:
            tile_count += 1
            input_tile_count += 1
            if options.min_zoom is not None and raw.z < options.min_zoom:
                filtered_count += 1
                continue
            if options.max_zoom is not None and raw.z > options.max_zoom:
                filtered_count += 1
                continue
            data = raw.load()
            if not data:
                raise HandlerError(f"瓦片文件为空（0 字节）: {raw.source}")
            detected_format = detect_image_format(data)
            if detected_format is None:
                raise HandlerError(f"瓦片图片内容无法识别（应为 png/jpg/webp）: {raw.source}")
            if detected_format != raw.ext:
                raise HandlerError(
                    f"瓦片扩展名与实际图片格式不一致（扩展名 .{raw.ext}，实际 {detected_format}）: "
                    f"{raw.source}"
                )
            y_xyz = raw.y if applied == "xyz" else (1 << raw.z) - 1 - raw.y
            key = (raw.z, raw.x, y_xyz)
            previous = staged.get(key)
            if previous is not None:
                override_count += 1
                if len(duplicate_samples) < 8:
                    duplicate_samples.append(f"{raw.z}/{raw.x}/{y_xyz}")
                total_bytes -= previous.size
                if previous.ext != raw.ext and previous.path.exists():
                    try:
                        previous.path.unlink()
                    except OSError as exc:
                        raise HandlerError(f"移除被覆盖瓦片失败: {exc}") from exc
            target = _write_staged(staging_dir, raw.z, raw.x, y_xyz, raw.ext, data)
            tile = StagedTile(z=raw.z, x=raw.x, y=y_xyz, ext=raw.ext, path=target, size=len(data))
            staged[key] = tile
            total_bytes += len(data)
            kept_count += 1
            if max_tiles is not None and len(staged) > max_tiles:
                raise HandlerError(f"瓦片数量超过上限 {max_tiles}")
            if max_bytes is not None and total_bytes > max_bytes:
                raise HandlerError(f"瓦片总大小超过上限 {max_bytes} 字节")

        summaries.append(
            InputSummary(
                index=index,
                kind=kind,
                source=label,
                declaredScheme=declared,
                appliedScheme=applied,
                tileCount=tile_count,
                keptCount=kept_count,
            )
        )

    if override_count:
        samples = "、".join(duplicate_samples)
        warnings.append(
            f"多输入存在 {override_count} 个重复瓦片（z/x/y 相同），已按输入顺序由后者覆盖前者"
            + (f"（示例：{samples}）" if samples else "")
        )
    if not staged:
        hints = []
        if options.min_zoom is not None or options.max_zoom is not None:
            hints.append(
                f"minZoom={options.min_zoom if options.min_zoom is not None else '不限'}、"
                f"maxZoom={options.max_zoom if options.max_zoom is not None else '不限'}"
            )
        detail = f"（缩放过滤：{', '.join(hints)}）" if hints else ""
        raise HandlerError(f"没有可打包的瓦片{detail}；输入瓦片数为 {input_tile_count}，全部被过滤")

    tiles = sorted(staged.values(), key=lambda item: (item.z, item.x, item.y))
    return CollectResult(
        tiles=tiles,
        inputs=summaries,
        warnings=warnings,
        input_tile_count=input_tile_count,
        filtered_count=filtered_count,
        override_count=override_count,
        duplicate_samples=duplicate_samples,
    )


# ---------------------------------------------------------------------------
# 图片处理
# ---------------------------------------------------------------------------


def _has_alpha(image: Any) -> bool:
    return image.mode in ("RGBA", "LA", "PA", "RGBa", "La") or "transparency" in image.info


def convert_tile_bytes(data: bytes, src_ext: str, target_ext: str, *, source: str = "") -> bytes:
    """把瓦片图片字节从 ``src_ext`` 转为 ``target_ext``（png/jpg/webp）。

    同格式直接返回原始字节（不重编码）；转 ``jpg`` 时透明通道合成到白色背景。
    需要 Pillow；解码/编码失败抛出中文 ``HandlerError``。
    """

    if src_ext == target_ext:
        return data
    if target_ext not in SUPPORTED_IMAGE_FORMATS:
        raise HandlerError(f"不支持的图片目标格式: {target_ext!r}")
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - 依赖缺失时的防御
        raise HandlerError(
            "图片格式转换需要 Pillow 依赖（当前环境未安装），无法执行 imageFormat 转换"
        ) from exc

    label = f"（{source}）" if source else ""
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            if target_ext == "jpg":
                if _has_alpha(image):
                    rgba = image.convert("RGBA")
                    flattened = Image.new("RGB", rgba.size, (255, 255, 255))
                    flattened.paste(rgba, mask=rgba.getchannel("A"))
                    output_image = flattened
                else:
                    output_image = image.convert("RGB")
            elif image.mode in ("RGB", "RGBA"):
                output_image = image
            elif _has_alpha(image):
                output_image = image.convert("RGBA")
            else:
                output_image = image.convert("RGB")
            buffer = io.BytesIO()
            if target_ext == "png":
                output_image.save(buffer, format="PNG")
            elif target_ext == "jpg":
                output_image.save(buffer, format="JPEG", quality=90, optimize=True)
            else:
                output_image.save(buffer, format="WEBP", quality=90, method=4)
    except HandlerError:
        raise
    except Exception as exc:  # Pillow 的各类解码/编码异常统一转为中文错误
        raise HandlerError(
            f"瓦片图片解码/转换失败（{src_ext}→{target_ext}）{label}: {exc}"
        ) from exc
    converted = buffer.getvalue()
    if detect_image_format(converted) != target_ext:
        raise HandlerError(f"瓦片图片转换结果不是期望的 {target_ext} 格式{label}")
    return converted


# ---------------------------------------------------------------------------
# 输出：目录 / ZIP / MBTiles
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class PackageBuildResult:
    """一次瓦片打包输出结果。"""

    output_format: str
    tile_count: int
    tiles_per_zoom: dict[str, int]
    bounds: tuple[float, float, float, float]
    formats: list[str]
    min_zoom: int
    max_zoom: int
    tile_scheme: str
    image_format: str
    primary_file: str | None
    file_count: int
    total_bytes: int
    content_file_count: int
    warnings: list[str] = field(default_factory=list)


def _mbtiles_metadata(metadata: Mapping[str, Any], *, tile_count: int) -> dict[str, str]:
    bounds = metadata["bounds"]
    bounds_text = ",".join(f"{float(value):.10g}" for value in bounds)
    center_zoom = int(metadata["minZoom"])
    center_lng = (float(bounds[0]) + float(bounds[2])) / 2.0
    center_lat = (float(bounds[1]) + float(bounds[3])) / 2.0
    rows: dict[str, str] = {
        "name": str(metadata["name"]),
        "format": str(metadata["format"]),
        "bounds": bounds_text,
        "center": f"{center_lng:.10g},{center_lat:.10g},{center_zoom}",
        "minzoom": str(metadata["minZoom"]),
        "maxzoom": str(metadata["maxZoom"]),
        "type": str(metadata.get("type", "baselayer")),
        "version": str(metadata.get("version", "1.0")),
        "scheme": str(metadata["scheme"]),
        "generator": str(metadata.get("generator", "toolbox_tiles_package")),
        "tileCount": str(tile_count),
    }
    return rows


def write_mbtiles(
    package_dir: Path,
    *,
    metadata: Mapping[str, Any],
    tile_scheme: str,
    target: Path,
) -> tuple[int, int]:
    """把已按输出方案命名的目录 ``{z}/{x}/{y}.ext`` 写入标准 MBTiles 库。

    ``tiles.tile_row`` 原样保存目录中的 y（即输出 ``tileScheme`` 规则）；
    ``metadata`` 表写入 ``scheme`` 行。返回 ``(瓦片数, 总字节数)``。
    """

    entries: list[tuple[int, int, int, Path]] = []
    for path in sorted(package_dir.rglob("*")):
        if not path.is_file() or path.name == METADATA_JSON:
            continue
        relative = path.relative_to(package_dir).as_posix()
        match = _TILE_PATH_RE.match(relative)
        if match is None:
            continue
        entries.append((int(match.group("z")), int(match.group("x")), int(match.group("y")), path))
    entries.sort(key=lambda item: (item[0], item[1], item[2]))
    if not entries:
        raise HandlerError("没有可写入 MBTiles 的瓦片")

    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    connection = sqlite3.connect(str(target))
    total_bytes = 0
    try:
        with connection:
            connection.execute("CREATE TABLE metadata (name TEXT, value TEXT)")
            connection.execute(
                "CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, "
                "tile_row INTEGER, tile_data BLOB)"
            )
            connection.execute(
                "CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row)"
            )
            rows = _mbtiles_metadata(metadata, tile_count=len(entries))
            connection.executemany(
                "INSERT INTO metadata (name, value) VALUES (?, ?)", list(rows.items())
            )
            for z, x, y, path in entries:
                data = path.read_bytes()
                connection.execute(
                    "INSERT INTO tiles (zoom_level, tile_column, tile_row, tile_data) "
                    "VALUES (?, ?, ?, ?)",
                    (z, x, y, sqlite3.Binary(data)),
                )
                total_bytes += len(data)
    except sqlite3.Error as exc:
        raise HandlerError(f"写入 MBTiles 失败（{target.name}）: {exc}") from exc
    finally:
        connection.close()
    return len(entries), total_bytes


def write_deterministic_zip(source_dir: Path, zip_path: Path) -> tuple[int, int]:
    """把目录内容以确定性顺序/固定时间戳写入 ZIP；返回 ``(文件数, ZIP 字节数)``。"""

    files = sorted(
        path.relative_to(source_dir).as_posix()
        for path in source_dir.rglob("*")
        if path.is_file() and not path.is_symlink()
    )
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for relative in files:
                info = zipfile.ZipInfo(relative, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                info.create_system = 0
                archive.writestr(info, (source_dir / relative).read_bytes())
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        raise HandlerError(f"写入瓦片 ZIP 失败（{zip_path.name}）: {exc}") from exc
    size = zip_path.stat().st_size
    return len(files), size


def build_package(
    tiles: Sequence[StagedTile],
    options: PackageOptions,
    output_dir: Path,
    *,
    scratch_dir: Path,
    max_files: int | None = None,
    max_bytes: int | None = None,
) -> PackageBuildResult:
    """把暂存瓦片按参数转换格式/编号并输出为目录、ZIP 或 MBTiles。"""

    if not tiles:
        raise HandlerError("没有可打包的瓦片")
    if max_files is not None and len(tiles) > max_files:
        raise HandlerError(f"瓦片数量 {len(tiles)} 超过输出文件数上限 {max_files}")

    formats = sorted(
        {tile.ext if options.image_format == "keep" else options.image_format for tile in tiles}
    )
    if options.output_format == "mbtiles" and len(formats) > 1:
        raise HandlerError(
            "MBTiles 只能声明单一瓦片格式；imageFormat=keep 时检测到多种源格式 "
            f"({', '.join(formats)})，请指定 imageFormat=png/webp/jpg"
        )

    warnings: list[str] = []
    output_dir.mkdir(parents=True, exist_ok=True)
    if options.output_format == "directory":
        package_dir = output_dir
    else:
        package_dir = scratch_dir / "tiles_package"
        if package_dir.exists():
            shutil.rmtree(package_dir)
        package_dir.mkdir(parents=True, exist_ok=True)

    tiles_per_zoom: dict[str, int] = defaultdict(int)
    for tile in tiles:
        target_ext = tile.ext if options.image_format == "keep" else options.image_format
        try:
            data = tile.path.read_bytes()
        except OSError as exc:
            raise HandlerError(f"读取暂存瓦片 {tile.z}/{tile.x}/{tile.y} 失败: {exc}") from exc
        if target_ext != tile.ext:
            data = convert_tile_bytes(
                data, tile.ext, target_ext, source=f"{tile.z}/{tile.x}/{tile.y}.{tile.ext}"
            )
        out_y = tile.y if options.tile_scheme == "xyz" else (1 << tile.z) - 1 - tile.y
        target = package_dir / str(tile.z) / str(tile.x) / f"{out_y}.{target_ext}"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        except OSError as exc:
            raise HandlerError(
                f"写出瓦片 {tile.z}/{tile.x}/{out_y}.{target_ext} 失败: {exc}"
            ) from exc
        tiles_per_zoom[str(tile.z)] += 1

    bounds = bounds_from_tiles(tiles)
    min_zoom = min(tile.z for tile in tiles)
    max_zoom = max(tile.z for tile in tiles)
    ordered_per_zoom = {key: tiles_per_zoom[key] for key in sorted(tiles_per_zoom, key=int)}
    metadata: dict[str, Any] = {
        "name": DEFAULT_LAYER_NAME,
        "generator": "toolbox_tiles_package",
        "version": "1.0",
        "format": formats[0] if len(formats) == 1 else "mixed",
        "formats": formats,
        "scheme": options.tile_scheme,
        "tileScheme": options.tile_scheme,
        "minZoom": min_zoom,
        "maxZoom": max_zoom,
        "tileCount": len(tiles),
        "tilesPerZoom": ordered_per_zoom,
        "bounds": list(bounds),
        "bbox": list(bounds),
        "type": "baselayer",
    }
    write_json_file(package_dir / METADATA_JSON, metadata)

    primary_file: str | None = None
    if options.output_format == "directory":
        primary_file = None
    elif options.output_format == "zip":
        primary_file = ZIP_FILE
        zip_path = output_dir / ZIP_FILE
        if zip_path.exists():
            zip_path.unlink()
        write_deterministic_zip(package_dir, zip_path)
    else:
        primary_file = MBTILES_FILE
        write_mbtiles(
            package_dir,
            metadata=metadata,
            tile_scheme=options.tile_scheme,
            target=output_dir / MBTILES_FILE,
        )
        if options.tile_scheme == "xyz":
            warnings.append(
                "MBTiles 规范默认 TMS（tile_row 自南向北）；本次按 tileScheme=xyz 写入 y 自北向南，"
                "并在 metadata 表写入 scheme=xyz；不读取 scheme 的通用 MBTiles 客户端可能上下颠倒，"
                "如需严格符合 MBTiles 默认约定请使用 tileScheme=tms"
            )

    try:
        file_count, total_bytes = tree_stats(output_dir, label="瓦片打包输出")
    except HandlerError:
        raise
    if max_files is not None and file_count > max_files:
        raise HandlerError(f"输出文件数 {file_count} 超过上限 {max_files}")
    if max_bytes is not None and total_bytes > max_bytes:
        raise HandlerError(f"输出总大小 {total_bytes} 字节超过上限 {max_bytes}")

    return PackageBuildResult(
        output_format=options.output_format,
        tile_count=len(tiles),
        tiles_per_zoom=ordered_per_zoom,
        bounds=bounds,
        formats=formats,
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        tile_scheme=options.tile_scheme,
        image_format=options.image_format,
        primary_file=primary_file,
        file_count=file_count,
        total_bytes=total_bytes,
        content_file_count=len(tiles) + 1,
        warnings=warnings,
    )


__all__ = [
    "DEFAULT_LAYER_NAME",
    "MAX_ZOOM",
    "MBTILES_FILE",
    "METADATA_JSON",
    "MIN_ZOOM",
    "ZIP_FILE",
    "CollectResult",
    "DirectoryScan",
    "InputSummary",
    "MbtilesInfo",
    "PackageBuildResult",
    "PackageOptions",
    "RawTile",
    "StagedTile",
    "bounds_from_tiles",
    "build_package",
    "collect_tiles",
    "convert_tile_bytes",
    "inspect_mbtiles",
    "iter_mbtiles_tiles",
    "parse_package_params",
    "scan_directory_tiles",
    "tile_wgs84_bounds",
    "validate_tile_coords",
    "write_deterministic_zip",
    "write_mbtiles",
]
