"""``ingest_terrain_tiles`` 算子：预切片地形瓦片 ZIP 直接入库（heavy 队列）。

流程：校验数据集（``resolve_asset_kind(dataset) == "terrain"``、任务直接绑定同一
数据集、``params_json`` 完全忽略）→ 校验 ``raw_key``（仅接受 ``gis-raw`` 内的相对
``.zip`` Key，拒绝 URL / ``/vsi*`` 虚拟路径 / 首尾空白）→ 下载到任务目录 →
``safe_extract_zip`` 安全解包（Zip Slip、符号链接、压缩炸弹与重复路径均由该函数
拦截）→ 递归扫描非隐藏文件（忽略任一路径段以 ``.`` 开头及 ``__MACOSX``）→ 定位
唯一的 ``layer.json`` 与与之同级的 ``{z}/{x}/{y}.{ext}`` 瓦片（支持根目录或任意
层数的统一顶层目录包裹）→ 校验瓦片格式、坐标范围、非空与 ``layer.json`` 的
``bounds`` / ``format`` / ``encoding`` → 把 ``layer.json`` 原字节与所有瓦片按
规范化后的相对路径复制到 ``output/terrain`` → 通过 ``upload_directory`` 上传到
``gis-terrain`` 的 ``terrain/{datasetId}`` 前缀 → 严格校验上传回执 → 返回
``DatasetUpdate``（不直接写库）。

格式与布局契约
==============

- **Quantized-Mesh**：所有瓦片扩展名必须为 ``.terrain``；字节原样上传（gzip 魔数
  的 ``Content-Encoding: gzip`` 与 MIME 由 ``upload_directory`` 自动设置，本算子
  不解压、不改写）。
- **Terrain-RGB**：所有瓦片扩展名必须为 ``.png`` 或 ``.webp``，同一包内不得混用
  ``.png`` 与 ``.webp``，也不得与 ``.terrain`` 混用；``.jpg/.jpeg/.gif`` 等出现在
  ``{z}/{x}/{y}.{ext}`` 路径中的其他扩展名一律显式报错，不静默忽略或上传。
- 非瓦片形状的额外文件（``README``、HTML、MapML、``*.aux.xml``、根目录预览图等）
  不参与上传；隐藏文件/目录与 ``__MACOSX`` 完全忽略。
- 瓦片 ``z/x/y`` 必须是规范十进制非负整数（不接受前导零）；``0 <= z <= 22`` 且
  ``0 <= x, y < 2**z``，每个瓦片必须大于 0 字节。``minZoom`` / ``maxZoom`` /
  ``tileCount`` / ``tilesPerZoom`` 只由实际文件统计，不信任元数据声明。
- 瓦片必须全部位于 ``layer.json`` 所在目录下（即该根目录下直接有 ``layer.json``），
  缺失、多个候选或瓦片分布在多个目录均报错。保持原始 ``y`` 坐标与 ``scheme``
  （``xyz`` / ``tms``），不做 TMS↔XYZ 翻转。
- ``layer.json`` 必须是 UTF-8 JSON 对象（允许 UTF-8 BOM），大小上限 1 MiB；
  ``bounds`` 必须为 ``[west, south, east, north]`` 四个有限 WGS84 数值且满足
  ``-180 <= west < east <= 180``、``-90 <= south < north <= 90``；原字节原样上传到
  ``terrain/{datasetId}/layer.json``。
- ``format`` 兼容 ``quantized-mesh-1.0`` / ``quantized-mesh`` / ``quantized_mesh``
  与 ``terrain-rgb`` / ``terrain_rgb`` / ``mapbox-terrain-rgb``；若声明与实际瓦片
  矛盾或为未知格式则报错。``encoding`` 仅对 Terrain-RGB 有意义（``mapbox-terrain-rgb``
  / ``terrain-rgb``），与实际矛盾或未知时同样报错。``minzoom`` / ``maxzoom`` /
  ``tiles`` / ``scheme`` 可选：与实际不一致或非法时仅写 ``warnings`` 或忽略，
  不覆盖实际统计值。

产物与回写
==========

- 暂存目录固定为 ``output/terrain``，仅含 ``layer.json`` 与所有合法瓦片（路径规范化
  为 ``{z}/{x}/{y}.{ext}``，扩展名小写）；上传只写 ``settings.s3_terrain_bucket``
  （默认 ``gis-terrain``）的 ``terrain/{datasetId}`` 前缀，绝不写 ``gis-raw``。
- 上传后严格校验 ``bucket`` / ``prefix`` / ``file_count`` / ``total_bytes`` /
  ``uploaded_keys``（恰好等于 ``layer.json`` + 所有瓦片）；任何不一致均失败。
- 返回 ``DatasetUpdate(status="ready", artifact_key="terrain/{id}", srid=4326,
  bbox=bounds, center_lng=(west+east)/2, center_lat=(south+north)/2, meta_json=...)``；
  不写 ``center_alt``，不伪造高程/中心高程等未知信息。``meta_json`` 含
  ``sourceType="pre_tiled_zip"``、``terrainFormat="quantized-mesh"|"terrain-rgb"``、
  ``minZoom``、``maxZoom``、``tileCount``、``kind="terrain_tiles"``、
  ``generator="ingest_terrain_tiles"``、``datasetId``、``tileFormat``、
  ``tilesPerZoom``、``tileUrlTemplate``、``tileScheme``（仅当 ``layer.json`` 声明
  合法时）、``layerJsonKey``、``artifactKey``、``artifactPrefix``、``sourceKey``、
  ``bbox``、``wgs84Bounds``、``fileCount``、``totalBytes`` 及可选 ``warnings``。

进度与取消
==========

``5``（校验后）→ ``15``（下载后）→ ``20``（解包前）→ ``25``（解包后）→
``30``（布局/元数据校验后）→ ``50``（复制落盘后）→ ``70``（落盘完成）→
``85 + int(done * 10 / total)``（上传进度，``85..95``）→ ``96``（上传校验后）；
成功由 Worker/Repository 统一置 ``100``。取消检查覆盖校验后、下载后、解包前后、
扫描/复制逐文件循环、上传前后及 ``96`` 回调之后；``UploadCanceledError`` 与取消
标志统一归一为 ``TaskCanceledError``（``HandlerError`` 子类），取消后绝不返回
``ready``。
"""

from __future__ import annotations

import json
import math
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler, TaskCanceledError
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate
from gis_processor.security.archive import ArchiveError, safe_extract_zip
from gis_processor.storage.s3_client import (
    UploadCanceledError,
    build_terrain_prefix,
    safe_suffix_from_key,
)

_LOGGER = get_logger(__name__)

#: 任一路径段形如 ``vsi.../``（GDAL 虚拟文件系统）的 raw key 一律拒绝。
_VSI_KEY_RE = re.compile(r"(?:^|/)vsi[a-z0-9_]*/", re.IGNORECASE)
#: 十进制非负整数（仅 ASCII 数字，不接受符号/空白/前导 ``+``）。
_DIGITS_RE = re.compile(r"^[0-9]+$")
#: 单段扩展名（字母数字，大小写不敏感，落盘时统一小写）。
_EXTENSION_RE = re.compile(r"^[A-Za-z0-9]+$")

_MAX_ZOOM = 22
"""允许的最大瓦片缩放级别。"""

_MAX_LAYER_JSON_BYTES = 1024 * 1024
"""``layer.json`` 文件大小上限（1 MiB）。"""

_ALLOWED_TILE_EXTENSIONS: frozenset[str] = frozenset({".terrain", ".png", ".webp"})
_QUANTIZED_FORMAT_ALIASES: frozenset[str] = frozenset({"quantized-mesh", "quantized-mesh-1.0"})
_TERRAIN_RGB_FORMAT_ALIASES: frozenset[str] = frozenset({"terrain-rgb", "mapbox-terrain-rgb"})
_TERRAIN_RGB_ENCODING_ALIASES: frozenset[str] = frozenset({"mapbox-terrain-rgb", "terrain-rgb"})
_QUANTIZED_ENCODING_ALIASES: frozenset[str] = frozenset({"quantized-mesh", "quantized-mesh-1.0"})


@dataclass(frozen=True, slots=True)
class _TileEntry:
    """一个通过校验的瓦片文件。"""

    relative: str
    path: Path
    zoom: int
    x: int
    y: int
    extension: str
    normalized: str
    size: int


@dataclass(frozen=True, slots=True)
class _TileSet:
    """从实际瓦片文件统计出的格式与缩放信息。"""

    tiles: tuple[_TileEntry, ...]
    terrain_format: str
    tile_format: str
    extension: str
    min_zoom: int
    max_zoom: int
    tiles_per_zoom: dict[int, int]

    @property
    def tile_count(self) -> int:
        """实际瓦片总数。"""

        return len(self.tiles)


@dataclass(frozen=True, slots=True)
class _LayerInfo:
    """通过校验的 ``layer.json`` 元数据。"""

    raw_bytes: bytes
    bounds: tuple[float, float, float, float]
    scheme: str | None
    warnings: tuple[str, ...]


def _short(value: Any, *, limit: int = 80) -> str:
    """把元数据值压缩成有界摘要，避免异常文本带出大段原始文件内容。"""

    text = repr(value)
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _emit_progress(ctx: JobContext, value: int) -> None:
    """上报进度并在回调返回后检查取消（回调可能置位取消标志）。"""

    ctx.report_progress(value)
    ctx.check_cancelled()


def _validate_input(ctx: JobContext) -> str:
    """校验直接任务/数据集类别/raw_key 并返回 ``raw_key``（不产生任何 IO）。"""

    dataset = ctx.dataset
    if ctx.job.dataset_id != dataset.id:
        raise HandlerError(
            "ingest_terrain_tiles 是直接重任务，要求 job.dataset_id 与 dataset.id 一致："
            f"job.dataset_id={ctx.job.dataset_id}, dataset.id={dataset.id}"
        )
    kind = resolve_asset_kind(dataset)
    if kind != "terrain":
        current = dataset.category or dataset.data_type or kind
        raise HandlerError(f"ingest_terrain_tiles 仅支持 terrain 类别的数据集，当前为 {current!r}")
    raw_key = dataset.raw_key
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise HandlerError("地形瓦片数据集缺少 raw_key，无法读取原始 ZIP 文件")
    if raw_key != raw_key.strip():
        raise HandlerError("地形瓦片数据集的 raw_key 不能包含首尾空白")
    if "://" in raw_key:
        raise HandlerError("raw_key 不能包含 URL（仅接受 gis-raw 内的相对对象 Key）")
    if _VSI_KEY_RE.search(raw_key):
        raise HandlerError(f"数据集 raw_key 非法，禁止使用 GDAL /vsi 虚拟路径: {_short(raw_key)}")
    try:
        suffix = safe_suffix_from_key(raw_key)
    except ValueError as exc:
        raise HandlerError(f"地形瓦片数据集 raw_key 非法: {exc}") from exc
    if suffix != ".zip":
        shown = suffix or "<无扩展名>"
        raise HandlerError(f"ingest_terrain_tiles 仅支持 .zip 预切片地形瓦片包，收到 {shown}")
    return raw_key


def _is_ignored_relative(relative: str) -> bool:
    """隐藏路径段（以 ``.`` 开头）与 ``__MACOSX`` 不参与扫描。"""

    return any(part == "__MACOSX" or part.startswith(".") for part in relative.split("/"))


def _collect_archive_files(
    root: Path,
    *,
    cancel_check: Callable[[], None],
) -> list[tuple[str, Path]]:
    """递归收集解包目录中的非隐藏普通文件（相对 POSIX 路径, 本地路径）。"""

    if root.is_symlink():
        raise HandlerError("解包目录不允许符号链接")
    if not root.is_dir():
        raise HandlerError("解包目录不存在，无法扫描地形瓦片文件")
    resolved_root = root.resolve()
    try:
        paths = sorted(root.rglob("*"), key=lambda item: item.as_posix())
    except OSError as exc:
        raise HandlerError(f"扫描地形瓦片解包目录失败: {exc}") from exc
    collected: list[tuple[str, Path]] = []
    for path in paths:
        cancel_check()
        try:
            relative = PurePosixPath(path.relative_to(root).as_posix()).as_posix()
        except ValueError as exc:  # pragma: no cover - rglob 结果必然位于 root 下
            raise HandlerError(f"解包文件路径越出解包根目录: {path.name}") from exc
        if path.is_symlink():
            raise HandlerError(f"解包目录内不允许符号链接: {relative}")
        if path.is_dir():
            continue
        if _is_ignored_relative(relative):
            continue
        if not path.is_file():
            raise HandlerError(f"解包目录内仅允许普通文件: {relative}")
        try:
            resolved = path.resolve()
        except OSError as exc:
            raise HandlerError(f"解析解包文件路径失败: {relative}（{exc}）") from exc
        if not resolved.is_relative_to(resolved_root):
            raise HandlerError(f"解包文件路径越出解包根目录: {relative}")
        if not relative or relative == ".":
            continue
        collected.append((relative, path))
    return collected


def _locate_layer_json(files: list[tuple[str, Path]]) -> tuple[str, Path, str]:
    """定位唯一的 ``layer.json``；返回 ``(相对路径, 本地路径, 所在目录前缀)``。"""

    candidates = [
        (relative, path) for relative, path in files if PurePosixPath(relative).name == "layer.json"
    ]
    if not candidates:
        raise HandlerError(
            "地形瓦片 ZIP 缺少 layer.json（必须位于瓦片根目录，与 {z}/{x}/{y}.{ext} 瓦片同级）"
        )
    if len(candidates) > 1:
        shown = ", ".join(relative for relative, _ in candidates[:8])
        raise HandlerError(
            f"地形瓦片 ZIP 中存在多个 layer.json 候选（{shown}），无法确定瓦片根目录"
        )
    relative, path = candidates[0]
    parent = PurePosixPath(relative).parent.as_posix()
    layer_dir = "" if parent == "." else parent
    return relative, path, layer_dir


def _split_tile_shape(relative: str) -> tuple[str, str, str] | None:
    """若相对路径形如 ``.../{z}/{x}/{y}.{ext}``，返回 ``(z, x, y)`` 文本；否则 ``None``。"""

    parts = relative.split("/")
    if len(parts) < 3:
        return None
    z_part, x_part, filename = parts[-3], parts[-2], parts[-1]
    if not _DIGITS_RE.fullmatch(z_part) or not _DIGITS_RE.fullmatch(x_part):
        return None
    y_part, dot, extension = filename.rpartition(".")
    if not dot or not y_part or not _EXTENSION_RE.fullmatch(extension):
        return None
    if not _DIGITS_RE.fullmatch(y_part):
        return None
    return (z_part, x_part, y_part)


def _display_dir(relative_dir: str) -> str:
    return relative_dir or "<根目录>"


def _scan_tiles(
    files: list[tuple[str, Path]],
    *,
    layer_dir: str,
    layer_relative: str,
    cancel_check: Callable[[], None],
) -> _TileSet:
    """扫描并严格校验全部瓦片路径、扩展名、坐标范围、大小与格式一致性。"""

    shaped: list[tuple[str, Path, str, str, str, str]] = []
    for relative, path in files:
        cancel_check()
        if relative == layer_relative:
            continue
        parts = _split_tile_shape(relative)
        if parts is None:
            continue
        z_part, x_part, y_part = parts
        root = "/".join(relative.split("/")[:-3])
        shaped.append((relative, path, root, z_part, x_part, y_part))
    if not shaped:
        raise HandlerError(
            "地形瓦片 ZIP 中未找到任何 {z}/{x}/{y}.{ext} 瓦片文件（至少需要一个合法瓦片）"
        )
    roots = sorted({item[2] for item in shaped})
    if roots != [layer_dir]:
        raise HandlerError(
            "所有瓦片文件必须位于同一目录且与 layer.json 同级："
            f"layer.json 位于 {_display_dir(layer_dir)}，"
            f"瓦片位于 {', '.join(_display_dir(root) for root in roots)}"
        )

    entries: list[_TileEntry] = []
    normalized_seen: dict[str, str] = {}
    for relative, path, _root, z_part, x_part, y_part in sorted(shaped, key=lambda item: item[0]):
        cancel_check()
        for label, part in (("z", z_part), ("x", x_part), ("y", y_part)):
            if len(part) > 1 and part.startswith("0"):
                raise HandlerError(
                    f"瓦片路径非法 {relative!r}：{label} 坐标不允许前导零（必须为规范十进制整数）"
                )
        zoom, x, y = int(z_part), int(x_part), int(y_part)
        if zoom > _MAX_ZOOM:
            raise HandlerError(f"瓦片 {relative!r} 的缩放级别 z={zoom} 超出允许范围 0..{_MAX_ZOOM}")
        limit = 1 << zoom
        if x >= limit or y >= limit:
            raise HandlerError(
                f"瓦片 {relative!r} 的 x/y 坐标超出允许范围 0..{limit - 1}（z={zoom}）"
            )
        raw_extension = relative.rpartition(".")[2]
        extension = "." + raw_extension.lower()
        if extension not in _ALLOWED_TILE_EXTENSIONS:
            raise HandlerError(
                f"不支持的瓦片扩展名 {extension!r}（瓦片 {relative!r}）："
                "仅支持 Quantized-Mesh 的 .terrain 或 Terrain-RGB 的 .png/.webp"
            )
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise HandlerError(f"读取瓦片文件 {relative!r} 失败: {exc}") from exc
        if size <= 0:
            raise HandlerError(f"瓦片文件 {relative!r} 为空（0 字节），不允许入库")
        normalized = f"{zoom}/{x}/{y}{extension}"
        duplicate = normalized_seen.get(normalized)
        if duplicate is not None:
            raise HandlerError(
                f"瓦片路径归一化后重复：{duplicate!r} 与 {relative!r} 均对应 {normalized!r}"
            )
        normalized_seen[normalized] = relative
        entries.append(
            _TileEntry(
                relative=relative,
                path=path,
                zoom=zoom,
                x=x,
                y=y,
                extension=extension,
                normalized=normalized,
                size=size,
            )
        )

    extensions = {entry.extension for entry in entries}
    if ".terrain" in extensions and extensions - {".terrain"}:
        raise HandlerError(
            "同一地形瓦片包中不允许混用 Quantized-Mesh（.terrain）与 Terrain-RGB（.png/.webp）瓦片"
        )
    if ".png" in extensions and ".webp" in extensions:
        raise HandlerError("同一 Terrain-RGB 地形瓦片包中不允许混用 .png 与 .webp 瓦片")
    tile_extension = next(iter(extensions))
    tile_format = tile_extension.lstrip(".")
    terrain_format = "quantized-mesh" if tile_format == "terrain" else "terrain-rgb"
    entries.sort(key=lambda item: (item.zoom, item.x, item.y, item.normalized))
    tiles_per_zoom: dict[int, int] = {}
    for entry in entries:
        tiles_per_zoom[entry.zoom] = tiles_per_zoom.get(entry.zoom, 0) + 1
    zooms = sorted(tiles_per_zoom)
    return _TileSet(
        tiles=tuple(entries),
        terrain_format=terrain_format,
        tile_format=tile_format,
        extension=tile_extension,
        min_zoom=zooms[0],
        max_zoom=zooms[-1],
        tiles_per_zoom=tiles_per_zoom,
    )


def _parse_bounds(value: Any) -> tuple[float, float, float, float]:
    """校验 ``layer.json.bounds`` 为合法的 WGS84 ``[west, south, east, north]``。"""

    if not isinstance(value, list) or len(value) != 4:
        raise HandlerError("layer.json 的 bounds 必须是 4 个有限数值 [west, south, east, north]")
    numbers: list[float] = []
    for index, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise HandlerError(
                f"layer.json 的 bounds[{index}] 必须是数值，实际为 {_short(item, limit=40)}"
            )
        number = float(item)
        if not math.isfinite(number):
            raise HandlerError("layer.json 的 bounds 不能包含 NaN/Inf 等非有限数值")
        numbers.append(number)
    west, south, east, north = numbers
    if not (-180.0 <= west <= 180.0 and -180.0 <= east <= 180.0):
        raise HandlerError(f"layer.json 的 bounds 经度越界（允许 -180..180）: {numbers!r}")
    if not (-90.0 <= south <= 90.0 and -90.0 <= north <= 90.0):
        raise HandlerError(f"layer.json 的 bounds 纬度越界（允许 -90..90）: {numbers!r}")
    if not (west < east and south < north):
        raise HandlerError(
            f"layer.json 的 bounds 顺序非法（要求 west < east 且 south < north）: {numbers!r}"
        )
    return (west, south, east, north)


def _declared_terrain_format(doc: dict[str, Any]) -> str | None:
    """解析可选的 ``layer.json.format``；未声明返回 ``None``，未知/非法则报错。"""

    if "format" not in doc or doc["format"] is None:
        return None
    value = doc["format"]
    if not isinstance(value, str) or not value.strip():
        raise HandlerError("layer.json 的 format 必须是非空字符串")
    key = value.strip().lower().replace("_", "-")
    if key in _QUANTIZED_FORMAT_ALIASES:
        return "quantized-mesh"
    if key in _TERRAIN_RGB_FORMAT_ALIASES:
        return "terrain-rgb"
    raise HandlerError(
        f"layer.json 的 format={_short(value)} 不受支持：仅支持 quantized-mesh / "
        "quantized-mesh-1.0 / quantized_mesh 或 terrain-rgb / terrain_rgb / mapbox-terrain-rgb"
    )


def _validate_encoding(
    doc: dict[str, Any],
    *,
    terrain_format: str,
    tile_format: str,
) -> None:
    """校验可选的 ``layer.json.encoding`` 与已判定的实际地形格式不矛盾。"""

    if "encoding" not in doc or doc["encoding"] is None:
        return
    value = doc["encoding"]
    if not isinstance(value, str) or not value.strip():
        raise HandlerError("layer.json 的 encoding 必须是非空字符串")
    key = value.strip().lower().replace("_", "-")
    if terrain_format == "terrain-rgb":
        if key in _TERRAIN_RGB_ENCODING_ALIASES:
            return
        if "quantized" in key:
            raise HandlerError(
                f"layer.json 的 encoding={_short(value)} 与实际的 Terrain-RGB 瓦片格式"
                f"（.{tile_format}）矛盾"
            )
        raise HandlerError(
            f"layer.json 的 encoding={_short(value)} 不受支持："
            "Terrain-RGB 仅支持 mapbox-terrain-rgb / terrain-rgb"
        )
    if key in _QUANTIZED_ENCODING_ALIASES:
        return
    if "terrain-rgb" in key or key == "rgb":
        raise HandlerError(
            f"layer.json 的 encoding={_short(value)} 与实际的 Quantized-Mesh 瓦片格式"
            "（.terrain）矛盾"
        )
    raise HandlerError(
        f"layer.json 的 encoding={_short(value)} 不受支持："
        "Quantized-Mesh 仅支持省略 encoding 或声明 quantized-mesh"
    )


def _parse_scheme(doc: dict[str, Any], warnings: list[str]) -> str | None:
    """解析可选的 ``scheme``（仅 ``xyz`` / ``tms``）；非法值只告警不阻断。"""

    if "scheme" not in doc or doc["scheme"] is None:
        return None
    value = doc["scheme"]
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("xyz", "tms"):
            return normalized
    warnings.append(
        f"layer.json 的 scheme={_short(value)} 非法或不受支持（仅支持 xyz/tms），已忽略"
    )
    return None


def _warn_declared_zoom(
    doc: dict[str, Any],
    key: str,
    *,
    actual: int,
    warnings: list[str],
) -> None:
    """``minzoom`` / ``maxzoom`` 可选：仅与实际比较并告警，绝不覆盖实际值。"""

    if key not in doc or doc[key] is None:
        return
    value = doc[key]
    if isinstance(value, bool) or not isinstance(value, int):
        warnings.append(f"layer.json 的 {key}={_short(value)} 不是整数，已忽略（实际为 {actual}）")
        return
    if value != actual:
        warnings.append(
            f"layer.json 的 {key}={value} 与实际不一致（实际为 {actual}），已按实际瓦片为准"
        )


def _warn_declared_tiles(doc: dict[str, Any], tile_extension: str, warnings: list[str]) -> None:
    """``tiles`` 模板可选：若声明的瓦片扩展名与实际不一致则仅告警。"""

    if "tiles" not in doc or doc["tiles"] is None:
        return
    raw = doc["tiles"]
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        warnings.append("layer.json 的 tiles 不是字符串数组，已忽略")
        return
    declared_extensions: set[str] = set()
    for template in raw:
        candidate = template.split("?", 1)[0].split("#", 1)[0]
        match = re.search(r"\.([A-Za-z0-9]+)$", candidate)
        if match:
            declared_extensions.add("." + match.group(1).lower())
    if declared_extensions and declared_extensions != {tile_extension}:
        shown = ", ".join(sorted(declared_extensions))
        warnings.append(
            f"layer.json 的 tiles 声明的瓦片扩展名 {shown} 与实际 {tile_extension} 不一致，已忽略"
        )


def _load_layer_json(
    path: Path,
    *,
    relative: str,
    terrain_format: str,
    tile_format: str,
    min_zoom: int,
    max_zoom: int,
    cancel_check: Callable[[], None],
) -> _LayerInfo:
    """读取并校验 ``layer.json``（大小上限、UTF-8 JSON 对象、bounds 与格式声明）。"""

    cancel_check()
    try:
        declared_size = path.stat().st_size
    except OSError as exc:
        raise HandlerError(f"读取 layer.json 元数据失败: {exc}") from exc
    if declared_size > _MAX_LAYER_JSON_BYTES:
        raise HandlerError(
            f"layer.json 过大（{declared_size} 字节，上限 {_MAX_LAYER_JSON_BYTES} 字节 = 1 MiB）: "
            f"{relative!r}"
        )
    if declared_size <= 0:
        raise HandlerError(f"layer.json 为空（0 字节）: {relative!r}")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise HandlerError(f"读取 layer.json 失败: {exc}") from exc
    if len(raw) > _MAX_LAYER_JSON_BYTES:
        raise HandlerError(
            f"layer.json 过大（{len(raw)} 字节，上限 {_MAX_LAYER_JSON_BYTES} 字节 = 1 MiB）: "
            f"{relative!r}"
        )
    cancel_check()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HandlerError(
            f"layer.json 不是合法的 UTF-8 文本（字节偏移 {exc.start} 处解码失败）"
        ) from exc
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HandlerError(
            f"layer.json 不是合法的 JSON：{exc.msg}（第 {exc.lineno} 行第 {exc.colno} 列）"
        ) from exc
    except RecursionError as exc:
        raise HandlerError("layer.json 嵌套层级过深，无法解析") from exc
    if not isinstance(doc, dict):
        raise HandlerError("layer.json 顶层必须是 JSON 对象")
    bounds = _parse_bounds(doc.get("bounds"))
    declared_format = _declared_terrain_format(doc)
    if declared_format is not None and declared_format != terrain_format:
        raise HandlerError(
            f"layer.json 的 format 声明（{_short(doc.get('format'))}）与实际瓦片格式"
            f"（{terrain_format}，.{tile_format}）矛盾"
        )
    _validate_encoding(doc, terrain_format=terrain_format, tile_format=tile_format)
    warnings: list[str] = []
    scheme = _parse_scheme(doc, warnings)
    _warn_declared_zoom(doc, "minzoom", actual=min_zoom, warnings=warnings)
    _warn_declared_zoom(doc, "maxzoom", actual=max_zoom, warnings=warnings)
    _warn_declared_tiles(doc, f".{tile_format}", warnings)
    return _LayerInfo(
        raw_bytes=raw,
        bounds=bounds,
        scheme=scheme,
        warnings=tuple(warnings),
    )


def _stage_terrain(
    ctx: JobContext,
    staging_dir: Path,
    *,
    layer_bytes: bytes,
    tiles: tuple[_TileEntry, ...],
) -> dict[str, int]:
    """把 ``layer.json`` 与全部瓦片按规范相对路径复制到暂存目录；返回相对路径->字节数。"""

    try:
        if staging_dir.exists():
            shutil.rmtree(staging_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HandlerError(f"创建地形瓦片暂存目录失败: {exc}") from exc
    try:
        staging_resolved = staging_dir.resolve()
    except OSError as exc:
        raise HandlerError(f"解析地形瓦片暂存目录失败: {exc}") from exc
    staged: dict[str, int] = {}
    try:
        layer_target = staging_dir / "layer.json"
        layer_target.write_bytes(layer_bytes)
        layered_size = layer_target.stat().st_size
    except OSError as exc:
        raise HandlerError(f"写入 layer.json 到暂存目录失败: {exc}") from exc
    if layered_size != len(layer_bytes):
        raise HandlerError(
            f"layer.json 暂存大小不一致（源 {len(layer_bytes)} 字节，落盘 {layered_size} 字节）"
        )
    staged["layer.json"] = layered_size

    for tile in tiles:
        ctx.check_cancelled()
        target = staging_dir.joinpath(*PurePosixPath(tile.normalized).parts)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            resolved_target = target.resolve()
            if resolved_target == staging_resolved or not resolved_target.is_relative_to(
                staging_resolved
            ):
                raise HandlerError(f"瓦片暂存路径越出暂存目录: {tile.normalized!r}")
            if tile.path.is_symlink():
                raise HandlerError(f"待上传瓦片不允许符号链接: {tile.relative!r}")
            if not tile.path.is_file():
                raise HandlerError(f"待上传瓦片不存在或不是普通文件: {tile.relative!r}")
            shutil.copyfile(tile.path, target)
            copied_size = target.stat().st_size
        except HandlerError:
            raise
        except OSError as exc:
            raise HandlerError(f"复制瓦片 {tile.normalized!r} 到暂存目录失败: {exc}") from exc
        if copied_size != tile.size:
            raise HandlerError(
                f"瓦片 {tile.normalized!r} 暂存大小不一致"
                f"（源 {tile.size} 字节，落盘 {copied_size} 字节）"
            )
        staged[tile.normalized] = copied_size

    try:
        actual_files = sorted(
            path.relative_to(staging_dir).as_posix()
            for path in staging_dir.rglob("*")
            if not path.is_dir()
        )
    except OSError as exc:
        raise HandlerError(f"检查地形瓦片暂存目录失败: {exc}") from exc
    if actual_files != sorted(staged):
        raise HandlerError("地形瓦片暂存目录内容与预期不一致（可能残留或缺失文件）")
    return staged


def _verify_upload(
    upload: Any,
    *,
    bucket: str,
    prefix: str,
    expected_keys: set[str],
    expected_bytes: int,
) -> None:
    """严格校验目录上传回执；任何字段不一致均抛出中文 ``HandlerError``。"""

    uploaded_keys = list(upload.uploaded_keys)
    uploaded_set = set(uploaded_keys)
    problems: list[str] = []
    if upload.bucket != bucket:
        problems.append(f"bucket={upload.bucket!r}（期望 {bucket!r}）")
    if upload.prefix != prefix:
        problems.append(f"prefix={upload.prefix!r}（期望 {prefix!r}）")
    if upload.file_count != len(expected_keys):
        problems.append(f"file_count={upload.file_count}（期望 {len(expected_keys)}）")
    if upload.total_bytes != expected_bytes:
        problems.append(f"total_bytes={upload.total_bytes}（期望 {expected_bytes}）")
    if uploaded_set != expected_keys or len(uploaded_keys) != len(expected_keys):
        missing = len(expected_keys - uploaded_set)
        unexpected = len(uploaded_set - expected_keys)
        duplicated = len(uploaded_keys) - len(uploaded_set)
        problems.append(
            f"uploaded_keys 不一致（缺失 {missing} 个、多余 {unexpected} 个、重复 {duplicated} 个）"
        )
    if problems:
        raise HandlerError("地形瓦片上传结果校验失败：" + "；".join(problems))


class IngestTerrainTilesHandler(JobHandler):
    """预切片地形瓦片 ZIP 入库算子：校验后上传到 ``gis-terrain`` 并回写 ``DatasetUpdate``。"""

    job_type = "ingest_terrain_tiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        raw_key = _validate_input(ctx)
        ctx.check_cancelled()
        _emit_progress(ctx, 5)

        # ---- 下载原始 ZIP（只读 gis-raw） --------------------------------------
        destination = ctx.input_dir / "source.zip"
        try:
            downloaded = ctx.storage.download_raw(raw_key, destination)
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"从 gis-raw 下载地形瓦片 ZIP 失败: {exc}") from exc
        ctx.check_cancelled()
        _emit_progress(ctx, 15)
        source = Path(downloaded)
        if source.is_symlink():
            raise HandlerError("下载得到的地形瓦片 ZIP 不允许符号链接")
        if not source.is_file():
            raise HandlerError(f"下载地形瓦片 ZIP 后未找到本地文件: {source.name}")

        # ---- 安全解包（Zip Slip / 符号链接 / Zip Bomb / 重复路径由库拦截） --------
        _emit_progress(ctx, 20)
        extract_root = ctx.input_dir / "extracted"
        try:
            extraction = safe_extract_zip(
                source,
                extract_root,
                max_files=ctx.settings.max_zip_files,
                max_bytes=ctx.settings.max_extract_bytes,
            )
        except ArchiveError as exc:
            raise HandlerError(f"地形瓦片 ZIP 安全解包失败: {exc}") from exc
        except (OSError, ValueError) as exc:
            raise HandlerError(f"地形瓦片 ZIP 安全解包失败: {exc}") from exc
        ctx.check_cancelled()
        if extraction.file_count == 0:
            raise HandlerError("地形瓦片 ZIP 归档为空，未找到任何文件")
        _emit_progress(ctx, 25)

        # ---- 扫描布局、瓦片与 layer.json（不信任元数据声明） ---------------------
        files = _collect_archive_files(extract_root, cancel_check=ctx.check_cancelled)
        layer_relative, layer_path, layer_dir = _locate_layer_json(files)
        tile_set = _scan_tiles(
            files,
            layer_dir=layer_dir,
            layer_relative=layer_relative,
            cancel_check=ctx.check_cancelled,
        )
        layer = _load_layer_json(
            layer_path,
            relative=layer_relative,
            terrain_format=tile_set.terrain_format,
            tile_format=tile_set.tile_format,
            min_zoom=tile_set.min_zoom,
            max_zoom=tile_set.max_zoom,
            cancel_check=ctx.check_cancelled,
        )
        ctx.check_cancelled()
        _emit_progress(ctx, 30)

        # ---- 落盘到 output/terrain（原字节、规范化相对路径） --------------------
        dataset_id = ctx.dataset.id
        try:
            prefix = build_terrain_prefix(dataset_id)
        except ValueError as exc:
            raise HandlerError(f"数据集 ID 非法，无法生成地形瓦片前缀: {exc}") from exc
        bucket = ctx.settings.s3_terrain_bucket
        staging_dir = ctx.output_dir / "terrain"
        staged = _stage_terrain(
            ctx,
            staging_dir,
            layer_bytes=layer.raw_bytes,
            tiles=tile_set.tiles,
        )
        ctx.check_cancelled()
        _emit_progress(ctx, 50)

        layer_json_key = f"{prefix}/layer.json"
        expected_keys = {f"{prefix}/{relative}" for relative in staged}
        if layer_json_key not in expected_keys:  # pragma: no cover - 暂存必然包含 layer.json
            raise HandlerError("内部错误：地形瓦片暂存目录缺少 layer.json")
        expected_bytes = sum(staged.values())
        _emit_progress(ctx, 70)

        # ---- 上传到 gis-terrain 并严格校验回执 ----------------------------------
        def upload_progress(done: int, total: int) -> None:
            if total <= 0:
                return
            ctx.report_progress(max(85, min(95, 85 + int(done * 10 / total))))

        ctx.check_cancelled()
        try:
            upload = ctx.storage.upload_directory(
                bucket,
                prefix,
                staging_dir,
                progress_callback=upload_progress,
                cancel_check=ctx.cancel_event.is_set,
            )
        except TaskCanceledError:
            raise
        except UploadCanceledError as exc:
            ctx.check_cancelled()
            raise TaskCanceledError(f"地形瓦片上传被取消: {exc}") from exc
        except HandlerError:
            raise
        except Exception as exc:
            ctx.check_cancelled()
            raise HandlerError(f"上传地形瓦片到 {bucket} 失败: {exc}") from exc
        ctx.check_cancelled()
        _verify_upload(
            upload,
            bucket=bucket,
            prefix=prefix,
            expected_keys=expected_keys,
            expected_bytes=expected_bytes,
        )
        _emit_progress(ctx, 96)

        # ---- 回写 DatasetUpdate（直接返回，不写库） ------------------------------
        bounds = layer.bounds
        west, south, east, north = bounds
        tiles_per_zoom = {
            str(zoom): count for zoom, count in sorted(tile_set.tiles_per_zoom.items())
        }
        meta: dict[str, Any] = {
            "kind": "terrain_tiles",
            "generator": "ingest_terrain_tiles",
            "datasetId": dataset_id,
            "sourceType": "pre_tiled_zip",
            "sourceKey": raw_key,
            "terrainFormat": tile_set.terrain_format,
            "tileFormat": tile_set.tile_format,
            "minZoom": tile_set.min_zoom,
            "maxZoom": tile_set.max_zoom,
            "tileCount": tile_set.tile_count,
            "tilesPerZoom": tiles_per_zoom,
            "tileUrlTemplate": f"{{z}}/{{x}}/{{y}}.{tile_set.tile_format}",
            "layerJsonKey": layer_json_key,
            "artifactKey": prefix,
            "artifactPrefix": prefix,
            "bbox": [west, south, east, north],
            "wgs84Bounds": [west, south, east, north],
            "fileCount": upload.file_count,
            "totalBytes": upload.total_bytes,
        }
        if layer.scheme is not None:
            meta["tileScheme"] = layer.scheme
        if layer.warnings:
            meta["warnings"] = list(layer.warnings)

        _LOGGER.info(
            "ingest_terrain_tiles.completed",
            dataset_id=dataset_id,
            job_id=ctx.job.id,
            terrain_format=tile_set.terrain_format,
            tile_format=tile_set.tile_format,
            min_zoom=tile_set.min_zoom,
            max_zoom=tile_set.max_zoom,
            tile_count=tile_set.tile_count,
            file_count=upload.file_count,
            total_bytes=upload.total_bytes,
            bucket=bucket,
            prefix=prefix,
            warning_count=len(layer.warnings),
        )
        return DatasetUpdate(
            status="ready",
            artifact_key=prefix,
            srid=4326,
            bbox=bounds,
            center_lng=(west + east) / 2.0,
            center_lat=(south + north) / 2.0,
            meta_json=meta,
        )


__all__ = ["IngestTerrainTilesHandler"]
