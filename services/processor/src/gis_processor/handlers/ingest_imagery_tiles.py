"""``ingest_imagery_tiles`` 算子：预切片栅格瓦片 ZIP 的直接入库（heavy 队列）。

输入与校验
==========

- 直接重任务：``ctx.job.dataset_id == ctx.dataset.id``，且
  ``resolve_asset_kind(ctx.dataset) == "imagery"``；``params_json`` 一律忽略。
- ``raw_key`` 必须是 ``gis-raw`` 内以 ``.zip`` 结尾的相对对象 Key（拒绝 URL、
  ``/vsi*`` 虚拟路径、路径穿越/反斜杠/首尾空白等，经 ``safe_suffix_from_key`` 复核）。
- 原始 ZIP 只从 ``gis-raw`` 只读下载，经 ``safe_extract_zip`` 安全解包（防 Zip Slip、
  符号链接、加密/特殊成员、Zip Bomb 与重复路径；``MAX_ZIP_FILES`` /
  ``MAX_EXTRACT_BYTES`` 限额）。

布局与元数据
============

- 瓦片路径必须是 ``{z}/{x}/{y}.{png|webp|jpg}``（扩展名大小写不敏感，上传时统一小写）；
  z 取值 0–22，x/y 必须落在 ``[0, 2**z - 1]`` 内，瓦片文件必须非空。同一压缩包内只允许
  一种瓦片格式。
- 自动兼容「所有瓦片位于同一目录前缀」的布局：根目录、单层/多层顶层包裹目录，或
  ``tiles/{z}/{x}/{y}.ext`` 形式均可；但所有瓦片必须同属一个瓦片根目录。
- 可选读取瓦片根目录或其上层目录中的 ``tilemapresource.xml``（TMS 能力文档，兼容
  GDAL2Tiles 把 WGS84 度写入 ``BoundingBox`` 的既有习惯）与 ``metadata.json``
  （TileJSON 风格的 ``bounds``/``scheme``/``minzoom``/``maxzoom``，或
  ``bbox``/``tileScheme``/``minZoom``/``maxZoom`` 等字段）。两者同时存在时以
  ``metadata.json`` 为准，冲突只记 warning。
- XML 禁止 ``DOCTYPE``/``ENTITY`` 声明并限制读取大小；JSON 同样限制大小。
- 坐标系固定为 EPSG:3857（Web Mercator）：元数据显式声明其他 SRS 的
  ``tilemapresource.xml`` 会被拒绝；bbox 根据数值量级识别 WGS84 度或 Web Mercator
  米（兼容 GDAL2Tiles 的度值写法），统一归一化为 WGS84 后回写。
- 瓦片方向归一化为 XYZ（Slippy Map，y=0 在北）：若元数据声明源包为 TMS（GDAL2Tiles
  默认输出，y=0 在南），上传时执行 ``y_xyz = 2**z - 1 - y_tms`` 翻转，保证
  ``gis-map-server`` 的 ``/tiles/{slug}/{z}/{x}/{y}.{ext}`` 直出无需再感知 TMS。
  ``meta_json.tileScheme`` 记录源包方向（``xyz``/``tms``），``artifactTileScheme``
  固定为归一化后的 ``xyz``。

产物与回写
==========

- 仅把校验通过的瓦片写入 ``output/tiles/{z}/{x}/{y}.{ext}``（XYZ），调用
  ``ctx.storage.upload_directory`` 一次上传到 ``gis-cog`` 桶的 ``tiles/{datasetId}``；
  上传后校验 bucket/prefix/文件数/总字节数/完整 Key 集合。
- 回写同一数据集：``status="ready"``、``artifact_key="tiles/{datasetId}"``、
  ``srid=3857``、``bbox``（优先元数据，缺失时按全部瓦片反算 WGS84 并集）、
  ``meta_json``（``sourceType="pre_tiled_zip"``、``tileFormat``、``tileScheme``、
  ``minZoom``、``maxZoom``、``tileCount`` 等）；不写 ``center_*``。
- 进度：``5``（校验后）→ ``15``（下载后）→ ``20``（解包前）→ ``25``（解包后）→
  ``30``（布局/元数据校验后）→ ``50``（暂存前）→ ``70``（暂存完成）→
  ``75 + int(done*20/total)``（逐文件上传，上限 95）→ ``96``（上传校验后）；
  成功由 Worker/Repository 统一置 ``100``。
"""

from __future__ import annotations

import json
import math
import re
import shutil
import zipfile
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate
from gis_processor.security.archive import ArchiveError, safe_extract_zip
from gis_processor.storage.s3_client import (
    UploadCanceledError,
    build_imagery_tiles_prefix,
    safe_suffix_from_key,
)

_LOGGER = get_logger(__name__)

_DIRECT_JOB_ERROR = (
    "ingest_imagery_tiles 是直接重任务，要求 job.dataset_id 与 dataset.id 一致："
    "job.dataset_id={job}, dataset.id={dataset}"
)
_VSI_PATH_RE = re.compile(r"(?:^|/)vsi[a-z0-9_]+/", re.IGNORECASE)
#: 任意 ``{z}/{x}/{y}.{ext}`` 形状的成员（prefix 为瓦片根目录相对路径，可空）。
_TILE_LIKE_RE = re.compile(
    r"^(?P<prefix>(?:.*/)?)(?P<z>[0-9]+)/(?P<x>[0-9]+)/(?P<y>[0-9]+)\.(?P<ext>[A-Za-z0-9]+)$"
)
_TILE_FORMATS = ("png", "webp", "jpg")
_TILE_FORMAT_SET = frozenset(_TILE_FORMATS)
_FORMAT_ALIASES = {"png": "png", "webp": "webp", "jpg": "jpg", "jpeg": "jpg"}
_SCHEME_ALIASES = {
    "xyz": "xyz",
    "osm": "xyz",
    "slippy": "xyz",
    "google": "xyz",
    "tms": "tms",
}
_MIN_ZOOM = 0
_MAX_ZOOM = 22
_METADATA_MAX_BYTES = 1024 * 1024
_METADATA_JSON = "metadata.json"
_METADATA_XML = "tilemapresource.xml"
_WEB_MERCATOR_HALF_WORLD = 20037508.342789244
_EPSG_3857_ALIASES = frozenset({3857, 900913})
_EPSG_WGS84_ALIASES = frozenset({4326, 4490, 4258})
_SRS_EPSG_RE = re.compile(r"EPSG[:\s]*(\d+)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _SourceTile:
    """一个通过合法性校验的源瓦片文件。"""

    path: Path
    relative: str
    z: int
    x: int
    y: int
    ext: str
    size: int


@dataclass(slots=True)
class _DeclaredMeta:
    """从可选元数据文件解析出的声明信息（只作为提示/bbox 来源，不覆盖实际瓦片）。"""

    tile_format: str | None = None
    tile_scheme: str | None = None
    bbox: tuple[float, float, float, float] | None = None
    bbox_source: str | None = None
    tile_size: int | None = None
    min_zoom: int | None = None
    max_zoom: int | None = None
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 输入校验与元数据解析
# ---------------------------------------------------------------------------


def _validate_input(ctx: JobContext) -> tuple[str, str]:
    """校验任务/数据集/raw_key 并返回 ``(raw_key, suffix)``（不产生任何 IO）。"""

    if ctx.job.dataset_id != ctx.dataset.id:
        raise HandlerError(_DIRECT_JOB_ERROR.format(job=ctx.job.dataset_id, dataset=ctx.dataset.id))
    kind = resolve_asset_kind(ctx.dataset)
    if kind != "imagery":
        current = ctx.dataset.category or ctx.dataset.data_type or kind
        raise HandlerError(f"ingest_imagery_tiles 仅支持 imagery 类别的数据集，当前为 {current!r}")
    raw_key = ctx.dataset.raw_key
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise HandlerError("栅格数据集缺少 raw_key，无法读取原始文件")
    if raw_key != raw_key.strip():
        raise HandlerError("栅格数据集的 raw_key 不能包含首尾空白")
    if "://" in raw_key:
        raise HandlerError("raw_key 不能包含 URL（仅接受 gis-raw 内的相对对象 Key）")
    if _VSI_PATH_RE.search(raw_key):
        raise HandlerError("raw_key 不能使用 GDAL /vsi 虚拟路径")
    try:
        suffix = safe_suffix_from_key(raw_key)
    except ValueError as exc:
        raise HandlerError(f"栅格数据集 raw_key 非法: {exc}") from exc
    if suffix != ".zip":
        raise HandlerError(
            f"ingest_imagery_tiles 仅支持 .zip 预切片栅格瓦片包，收到 {suffix or '<无扩展名>'}"
        )
    return raw_key, suffix


def _iter_archive_files(extract_root: Path) -> list[Path]:
    """列出非隐藏的普通文件（忽略 ``__MACOSX`` 与任一点号开头路径段）。"""

    files: list[Path] = []
    for path in extract_root.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(extract_root)
        if any(part == "__MACOSX" or part.startswith(".") for part in relative.parts):
            continue
        files.append(path)
    files.sort(key=lambda item: item.relative_to(extract_root).as_posix())
    return files


def _read_metadata_bytes(path: Path) -> bytes:
    """受限读取元数据文件；超过上限直接报错，避免恶意大文件占满内存。"""

    try:
        size = path.stat().st_size
    except OSError as exc:
        raise HandlerError(f"读取元数据文件 {path.name} 失败: {exc}") from exc
    if size > _METADATA_MAX_BYTES:
        raise HandlerError(f"元数据文件 {path.name} 超过大小上限 {_METADATA_MAX_BYTES} 字节")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise HandlerError(f"读取元数据文件 {path.name} 失败: {exc}") from exc


def _parse_epsg(raw: object) -> int | None:
    """从数字或 ``EPSG:xxxx`` / WKT 文本中提取 EPSG 代码；无法识别返回 ``None``。"""

    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if isinstance(raw, float):
        return int(raw) if raw.is_integer() and raw > 0 else None
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    match = _SRS_EPSG_RE.search(text)
    if match is not None:
        return int(match.group(1))
    lower = text.lower()
    if "pseudo-mercator" in lower or "mercator_auxiliary_sphere" in lower:
        return 3857
    if "wgs 84" in lower or "wgs84" in lower:
        return 4326
    if re.fullmatch(r"\d+", text):
        return int(text)
    return None


def _normalize_scheme(raw: object, *, label: str) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise HandlerError(f"{label} 的 tileScheme 必须为字符串")
    token = raw.strip().lower()
    if not token:
        return None
    if token not in _SCHEME_ALIASES:
        raise HandlerError(f"{label} 声明了不支持的 tileScheme={raw!r}（仅支持 xyz / tms）")
    return _SCHEME_ALIASES[token]


def _check_metadata_srid(raw: object, *, label: str) -> None:
    """校验 ``tilemapresource.xml`` 的 SRS：仅接受 Web Mercator 或空值。"""

    if raw is None:
        return
    text = str(raw).strip()
    if not text:
        return
    code = _parse_epsg(text)
    if code in _EPSG_3857_ALIASES:
        return
    if code in _EPSG_WGS84_ALIASES:
        raise HandlerError(
            f"{label} 的 SRS={text!r} 为 WGS84 地理坐标；预切片栅格仅支持 EPSG:3857 "
            "Web Mercator 瓦片"
        )
    if code is None:
        lower = text.lower()
        if "3857" in lower or "900913" in lower or "pseudo-mercator" in lower:
            return
        raise HandlerError(f"{label} 的 SRS={text!r} 无法识别，仅支持 EPSG:3857 Web Mercator")
    raise HandlerError(
        f"{label} 的 SRS={text!r}（EPSG:{code}）不受支持；预切片栅格仅支持 EPSG:3857"
    )


def _looks_like_mercator(values: tuple[float, float, float, float]) -> bool:
    """按数值量级判断 bbox 是 Web Mercator 米还是 WGS84 度。

    GDAL2Tiles 的 ``tilemapresource.xml`` 会在 ``SRS=EPSG:3857`` 时仍把
    ``BoundingBox``/``Origin`` 写成 WGS84 度，因此不能只凭 SRS 判定单位。
    """

    minx, miny, maxx, maxy = values
    return abs(minx) > 180.0 or abs(maxx) > 180.0 or abs(miny) > 90.0 or abs(maxy) > 90.0


def _validate_wgs84_bbox(
    values: tuple[float, float, float, float], *, label: str
) -> tuple[float, float, float, float]:
    minx, miny, maxx, maxy = values
    if minx > maxx or miny > maxy:
        raise HandlerError(
            f"{label} 的 bbox 非法（应满足 minx<=maxx 且 miny<=maxy）: {list(values)}"
        )
    if minx < -180.0 - 1e-6 or maxx > 180.0 + 1e-6:
        raise HandlerError(f"{label} 的经度范围超出 [-180, 180]: {list(values)}")
    if miny < -90.0 - 1e-6 or maxy > 90.0 + 1e-6:
        raise HandlerError(f"{label} 的纬度范围超出 [-90, 90]: {list(values)}")
    return (
        max(-180.0, minx),
        max(-90.0, miny),
        min(180.0, maxx),
        min(90.0, maxy),
    )


def _mercator_to_wgs84_bbox(
    values: tuple[float, float, float, float], *, label: str
) -> tuple[float, float, float, float]:
    minx, miny, maxx, maxy = values
    limit = _WEB_MERCATOR_HALF_WORLD * (1.0 + 1e-9)
    if minx < -limit or maxx > limit or miny < -limit or maxy > limit:
        raise HandlerError(f"{label} 的 bbox 超出 Web Mercator 范围: {list(values)}")
    if minx > maxx or miny > maxy:
        raise HandlerError(
            f"{label} 的 bbox 非法（应满足 minx<=maxx 且 miny<=maxy）: {list(values)}"
        )

    def to_lon(x: float) -> float:
        return x / _WEB_MERCATOR_HALF_WORLD * 180.0

    def to_lat(y: float) -> float:
        return math.degrees(math.atan(math.sinh(y / 6378137.0)))

    return _validate_wgs84_bbox(
        (to_lon(minx), to_lat(miny), to_lon(maxx), to_lat(maxy)), label=label
    )


def _bbox_from_declared(
    values: tuple[float, float, float, float], *, label: str
) -> tuple[float, float, float, float]:
    """把元数据声明的 bbox 归一化为 WGS84（自动识别度/米两种写法）。"""

    if _looks_like_mercator(values):
        return _mercator_to_wgs84_bbox(values, label=label)
    return _validate_wgs84_bbox(values, label=label)


def _parse_bbox_json(
    raw: object, *, label: str, wgs84_only: bool = False
) -> tuple[float, float, float, float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise HandlerError(f"{label} 的 bbox/bounds 必须是 4 个数值 [minx, miny, maxx, maxy]")
    numbers: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise HandlerError(f"{label} 的 bbox/bounds 只能包含数值")
        number = float(item)
        if not math.isfinite(number):
            raise HandlerError(f"{label} 的 bbox/bounds 不能包含 NaN/Inf")
        numbers.append(number)
    values = (numbers[0], numbers[1], numbers[2], numbers[3])
    if wgs84_only:
        return _validate_wgs84_bbox(values, label=label)
    return _bbox_from_declared(values, label=label)


def _parse_optional_zoom(
    meta: Mapping[str, object], keys: tuple[str, ...], *, label: str
) -> int | None:
    raw = _first_present(meta, keys)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise HandlerError(f"{label} 的缩放级别必须为非负整数，收到 {raw!r}")
    if raw < _MIN_ZOOM or raw > _MAX_ZOOM:
        raise HandlerError(f"{label} 的缩放级别超出 [{_MIN_ZOOM}, {_MAX_ZOOM}]: {raw}")
    return raw


def _parse_optional_tile_size(
    meta: Mapping[str, object], keys: tuple[str, ...], *, label: str
) -> int | None:
    raw = _first_present(meta, keys)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0 or raw > 4096:
        raise HandlerError(f"{label} 的 tileSize 非法: {raw!r}")
    return raw


def _first_present(meta: Mapping[str, object], keys: tuple[str, ...]) -> object:
    for key in keys:
        if key in meta and meta[key] is not None:
            return meta[key]
    return None


def _parse_metadata_json(path: Path) -> _DeclaredMeta:
    """解析可选的 ``metadata.json``（TileJSON / 自定义字段兼容）。"""

    label = _METADATA_JSON
    raw = _read_metadata_bytes(path)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HandlerError(f"{label} 不是合法 UTF-8 文本: {exc}") from exc
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise HandlerError(f"{label} 不是合法 JSON: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise HandlerError(f"{label} 顶级内容必须是 JSON 对象")
    meta = _DeclaredMeta(warnings=[])

    scheme_raw = _first_present(payload, ("tileScheme", "tile_scheme", "scheme"))
    meta.tile_scheme = _normalize_scheme(scheme_raw, label=label)

    format_raw = _first_present(payload, ("tileFormat", "tile_format", "format"))
    if format_raw is not None:
        token = str(format_raw).strip().lower().lstrip(".")
        if token in _FORMAT_ALIASES:
            meta.tile_format = _FORMAT_ALIASES[token]
        else:
            meta.warnings.append(f"{label} 的 tileFormat={format_raw!r} 无法识别，已忽略")

    min_zoom = _parse_optional_zoom(payload, ("minZoom", "min_zoom", "minzoom"), label=label)
    max_zoom = _parse_optional_zoom(payload, ("maxZoom", "max_zoom", "maxzoom"), label=label)
    if min_zoom is not None and max_zoom is not None and min_zoom > max_zoom:
        raise HandlerError(f"{label} 的 minZoom={min_zoom} 大于 maxZoom={max_zoom}")
    meta.min_zoom = min_zoom
    meta.max_zoom = max_zoom
    meta.tile_size = _parse_optional_tile_size(payload, ("tileSize", "tile_size"), label=label)

    # TileJSON 的 bounds 与 wgs84Bounds 明确为 WGS84；自定义 bbox 兼容度/米两种写法。
    explicit_wgs84 = _first_present(payload, ("wgs84Bounds", "wgs84_bounds"))
    bounds = _first_present(payload, ("bounds",))
    bbox = _first_present(payload, ("bbox",))
    if explicit_wgs84 is not None:
        meta.bbox = _parse_bbox_json(explicit_wgs84, label=label, wgs84_only=True)
        meta.bbox_source = label
    elif bounds is not None:
        meta.bbox = _parse_bbox_json(bounds, label=label, wgs84_only=True)
        meta.bbox_source = label
    elif bbox is not None:
        meta.bbox = _parse_bbox_json(bbox, label=label)
        meta.bbox_source = label
    return meta


def _xml_local_name(tag: object) -> str:
    text = str(tag)
    return text.rsplit("}", 1)[-1].lower()


def _xml_child(parent: ET.Element, name: str) -> ET.Element | None:
    for child in parent:
        if _xml_local_name(child.tag) == name.lower():
            return child
    return None


def _xml_float_attr(element: ET.Element, name: str) -> float | None:
    raw = element.attrib.get(name)
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise HandlerError(f"{_METADATA_XML} 的 {name}={raw!r} 不是合法数值") from exc
    if not math.isfinite(value):
        raise HandlerError(f"{_METADATA_XML} 的 {name} 必须是有限数值")
    return value


def _scheme_from_origin(
    origin: tuple[float, float] | None,
    bbox: tuple[float, float, float, float] | None,
    service: str | None,
) -> str:
    """推断 ``tilemapresource.xml`` 的瓦片方向：优先 Origin，其次 tilemapservice。"""

    if origin is not None and bbox is not None:
        origin_y = origin[1]
        span = max(bbox[3] - bbox[1], abs(bbox[1]), abs(bbox[3]), 1.0)
        tolerance = max(1e-9, span * 1e-6)
        if abs(origin_y - bbox[1]) <= tolerance:
            return "tms"
        if abs(origin_y - bbox[3]) <= tolerance:
            return "xyz"
    if service:
        lower = service.lower()
        if "tms" in lower:
            return "tms"
        return "xyz"
    # tilemapresource.xml 本身是 TMS 能力文档；无任何线索时按 TMS 处理。
    return "tms"


def _parse_tilemapresource(path: Path) -> _DeclaredMeta:
    """解析可选的 ``tilemapresource.xml``（GDAL2Tiles / MapProxy / TileCache 风格）。"""

    label = _METADATA_XML
    raw = _read_metadata_bytes(path)
    upper = raw.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise HandlerError(f"{label} 不允许包含 DOCTYPE/ENTITY 声明")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise HandlerError(f"{label} 解析失败: {exc}") from exc
    if _xml_local_name(root.tag) != "tilemap":
        raise HandlerError(f"{label} 根元素必须为 TileMap")

    srs_element = _xml_child(root, "srs")
    if srs_element is not None and (srs_element.text or "").strip():
        _check_metadata_srid(srs_element.text, label=label)

    bbox_element = _xml_child(root, "boundingbox")
    raw_bbox: tuple[float, float, float, float] | None = None
    bbox: tuple[float, float, float, float] | None = None
    if bbox_element is not None:
        parts = [_xml_float_attr(bbox_element, name) for name in ("minx", "miny", "maxx", "maxy")]
        if any(part is None for part in parts):
            raise HandlerError(
                f"{label} 的 BoundingBox 必须同时提供 minx/miny/maxx/maxy 四个数值属性"
            )
        raw_bbox = (parts[0], parts[1], parts[2], parts[3])  # type: ignore[assignment]
        bbox = _bbox_from_declared(raw_bbox, label=label)

    origin: tuple[float, float] | None = None
    origin_element = _xml_child(root, "origin")
    if origin_element is not None:
        origin_x = _xml_float_attr(origin_element, "x")
        origin_y = _xml_float_attr(origin_element, "y")
        if origin_x is not None and origin_y is not None:
            origin = (origin_x, origin_y)

    service = root.attrib.get("tilemapservice")
    # Origin 与原始 BoundingBox 必须使用同一套单位比较，不能用已换算成 WGS84 的 bbox。
    meta = _DeclaredMeta(
        tile_scheme=_scheme_from_origin(origin, raw_bbox, service),
        bbox=bbox,
        bbox_source=label if bbox is not None else None,
        warnings=[],
    )

    format_element = _xml_child(root, "tileformat")
    if format_element is not None:
        extension = format_element.attrib.get("extension")
        if extension is None:
            mime = format_element.attrib.get("mime-type", "")
            if "/" in mime:
                extension = mime.rsplit("/", 1)[-1]
        if extension:
            token = extension.strip().lower().lstrip(".")
            if token in _FORMAT_ALIASES:
                meta.tile_format = _FORMAT_ALIASES[token]
            else:
                meta.warnings.append(f"{label} 的 TileFormat extension={extension!r} 无法识别")
        width_raw = format_element.attrib.get("width")
        height_raw = format_element.attrib.get("height")
        if width_raw is not None and height_raw is not None:
            try:
                width = int(width_raw)
                height = int(height_raw)
            except (TypeError, ValueError):
                meta.warnings.append(f"{label} 的 TileFormat 宽高不是合法整数，已忽略")
            else:
                if width == height and width > 0:
                    meta.tile_size = width
                else:
                    meta.warnings.append(
                        f"{label} 的 TileFormat 宽高不一致（{width}x{height}），已忽略"
                    )

    tile_sets = _xml_child(root, "tilesets")
    if tile_sets is not None:
        orders: list[int] = []
        for item in tile_sets:
            if _xml_local_name(item.tag) != "tileset":
                continue
            raw_order = item.attrib.get("order")
            if raw_order is None:
                continue
            try:
                order = int(raw_order)
            except (TypeError, ValueError):
                continue
            if _MIN_ZOOM <= order <= _MAX_ZOOM:
                orders.append(order)
        if orders:
            meta.min_zoom = min(orders)
            meta.max_zoom = max(orders)
    return meta


def _merge_declared_meta(base: _DeclaredMeta | None, override: _DeclaredMeta) -> _DeclaredMeta:
    """合并 XML 与 JSON 声明：JSON 字段优先，冲突只记 warning。"""

    if base is None:
        return override
    merged = _DeclaredMeta(
        tile_format=override.tile_format or base.tile_format,
        tile_scheme=override.tile_scheme or base.tile_scheme,
        bbox=override.bbox or base.bbox,
        bbox_source=override.bbox_source if override.bbox is not None else base.bbox_source,
        tile_size=override.tile_size or base.tile_size,
        min_zoom=override.min_zoom if override.min_zoom is not None else base.min_zoom,
        max_zoom=override.max_zoom if override.max_zoom is not None else base.max_zoom,
        warnings=list(base.warnings) + list(override.warnings),
    )
    if (
        base.tile_scheme is not None
        and override.tile_scheme is not None
        and base.tile_scheme != override.tile_scheme
    ):
        merged.warnings.append(
            "metadata.json 与 tilemapresource.xml 的 tileScheme 不一致，采用 metadata.json"
        )
    if (
        base.bbox is not None
        and override.bbox is not None
        and any(abs(a - b) > 1e-6 for a, b in zip(base.bbox, override.bbox, strict=True))
    ):
        merged.warnings.append(
            "metadata.json 与 tilemapresource.xml 的 bbox 不一致，采用 metadata.json"
        )
    return merged


def _find_metadata_file(
    files: list[Path], tile_root: Path, extract_root: Path, name: str
) -> Path | None:
    """从瓦片根目录逐级向上查找同名元数据文件（最近者优先）。"""

    current = tile_root
    while True:
        matches = sorted(
            path for path in files if path.parent == current and path.name.lower() == name
        )
        if matches:
            return matches[0]
        if current == extract_root:
            return None
        parent = current.parent
        if parent == current or not parent.is_relative_to(extract_root):
            return None
        current = parent


def _load_declared_meta(files: list[Path], tile_root: Path, extract_root: Path) -> _DeclaredMeta:
    xml_path = _find_metadata_file(files, tile_root, extract_root, _METADATA_XML)
    json_path = _find_metadata_file(files, tile_root, extract_root, _METADATA_JSON)
    meta: _DeclaredMeta | None = None
    if xml_path is not None:
        meta = _parse_tilemapresource(xml_path)
    if json_path is not None:
        meta = _merge_declared_meta(meta, _parse_metadata_json(json_path))
    return meta or _DeclaredMeta()


# ---------------------------------------------------------------------------
# 瓦片布局与 bbox
# ---------------------------------------------------------------------------


def _collect_tiles(extract_root: Path, files: list[Path]) -> tuple[Path, list[_SourceTile]]:
    """定位唯一瓦片根目录并校验所有 ``{z}/{x}/{y}.{ext}`` 成员。"""

    candidates: list[tuple[Path, str, re.Match[str]]] = []
    for path in files:
        relative = path.relative_to(extract_root).as_posix()
        match = _TILE_LIKE_RE.match(relative)
        if match is not None:
            candidates.append((path, relative, match))
    if not candidates:
        raise HandlerError("ZIP 内未找到形如 {z}/{x}/{y}.{png|webp|jpg} 的预切片瓦片文件")
    prefixes = sorted({match.group("prefix") for _, _, match in candidates})
    if len(prefixes) > 1:
        described = ", ".join(repr(prefix.rstrip("/") or "<根目录>") for prefix in prefixes)
        raise HandlerError(f"ZIP 内存在多个瓦片目录，无法确定预切片根目录：{described}")
    prefix = prefixes[0]
    tile_root = extract_root / prefix if prefix else extract_root

    tiles: list[_SourceTile] = []
    seen: dict[tuple[int, int, int, str], str] = {}
    formats: set[str] = set()
    for path, relative, match in candidates:
        raw_ext = match.group("ext").lower()
        if raw_ext not in _TILE_FORMAT_SET:
            raise HandlerError(f"不支持的瓦片格式 .{raw_ext}（仅支持 png/webp/jpg）：{relative}")
        z = int(match.group("z"))
        x = int(match.group("x"))
        y = int(match.group("y"))
        if not _MIN_ZOOM <= z <= _MAX_ZOOM:
            raise HandlerError(f"瓦片缩放级别越界（仅支持 {_MIN_ZOOM}–{_MAX_ZOOM}）：{relative}")
        max_index = (1 << z) - 1
        if not (0 <= x <= max_index and 0 <= y <= max_index):
            raise HandlerError(f"瓦片行列号越界（z={z} 时 x/y 必须位于 0–{max_index}）：{relative}")
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise HandlerError(f"读取瓦片文件 {relative!r} 大小失败: {exc}") from exc
        if size <= 0:
            raise HandlerError(f"瓦片文件为空（0 字节）：{relative}")
        key = (z, x, y, raw_ext)
        if key in seen:
            raise HandlerError(
                f"ZIP 内存在归一化后重复的瓦片路径 {z}/{x}/{y}.{raw_ext}："
                f"{seen[key]!r} 与 {relative!r}"
            )
        seen[key] = relative
        formats.add(raw_ext)
        tiles.append(
            _SourceTile(
                path=path,
                relative=relative,
                z=z,
                x=x,
                y=y,
                ext=raw_ext,
                size=size,
            )
        )
    if len(formats) != 1:
        listed = ", ".join(sorted(formats))
        raise HandlerError(
            f"同一压缩包内只能包含一种瓦片格式（png/webp/jpg 之一），实际包含: {listed}"
        )
    tiles.sort(key=lambda item: (item.z, item.x, item.y, item.ext))
    return tile_root, tiles


def _tile_wgs84_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """XYZ 瓦片 ``(z,x,y)`` 的 WGS84 包围盒 ``(west, south, east, north)``。"""

    count = float(1 << z)
    west = x / count * 360.0 - 180.0
    east = (x + 1) / count * 360.0 - 180.0
    north = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * y / count))))
    south = math.degrees(math.atan(math.sinh(math.pi * (1.0 - 2.0 * (y + 1) / count))))
    return west, south, east, north


def _bbox_from_tiles(
    tiles: list[_SourceTile], *, source_scheme: str
) -> tuple[float, float, float, float]:
    """按（归一化后的 XYZ）瓦片范围反算 WGS84 bbox 并集。"""

    per_zoom: dict[int, list[int]] = defaultdict(lambda: [1 << 30, -1, 1 << 30, -1])
    for tile in tiles:
        out_y = (1 << tile.z) - 1 - tile.y if source_scheme == "tms" else tile.y
        bounds = per_zoom[tile.z]
        bounds[0] = min(bounds[0], tile.x)
        bounds[1] = max(bounds[1], tile.x)
        bounds[2] = min(bounds[2], out_y)
        bounds[3] = max(bounds[3], out_y)
    west = 180.0
    south = 90.0
    east = -180.0
    north = -90.0
    for z, (min_x, max_x, min_y, max_y) in per_zoom.items():
        tile_west, tile_south, _tile_east, _tile_north = _tile_wgs84_bounds(z, min_x, min_y)
        _west, _south, tile_east, tile_north = _tile_wgs84_bounds(z, max_x, max_y)
        west = min(west, tile_west)
        east = max(east, tile_east)
        south = min(south, tile_south)
        north = max(north, tile_north)
    return (west, south, east, north)


def _validate_declared_against_tiles(
    meta: _DeclaredMeta,
    tiles: list[_SourceTile],
    *,
    actual_format: str,
    min_zoom: int,
    max_zoom: int,
) -> None:
    """元数据仅作提示：与实际瓦片冲突时记 warning，实际瓦片始终优先。"""

    if meta.tile_format is not None and meta.tile_format != actual_format:
        meta.warnings.append(
            f"元数据声明 tileFormat={meta.tile_format!r} 与实际瓦片格式 "
            f"{actual_format!r} 不一致，采用实际瓦片格式"
        )
    if meta.tile_size is not None and meta.tile_size not in (256, 512):
        meta.warnings.append(f"元数据声明 tileSize={meta.tile_size}，非 256/512；按原样记录")
    if meta.min_zoom is not None and meta.min_zoom != min_zoom:
        meta.warnings.append(
            f"元数据声明 minZoom={meta.min_zoom} 与实际最小缩放 {min_zoom} 不一致，采用实际值"
        )
    if meta.max_zoom is not None and meta.max_zoom != max_zoom:
        meta.warnings.append(
            f"元数据声明 maxZoom={meta.max_zoom} 与实际最大缩放 {max_zoom} 不一致，采用实际值"
        )


# ---------------------------------------------------------------------------
# 算子实现
# ---------------------------------------------------------------------------


class IngestImageryTilesHandler(JobHandler):
    """预切片栅格瓦片 ZIP 入库：校验/元数据解析/XYZ 归一化后上传 ``gis-cog``。"""

    job_type = "ingest_imagery_tiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        ctx.check_cancelled()
        raw_key, suffix = _validate_input(ctx)
        ctx.report_progress(5)

        # ---- 下载原始 ZIP（只读 gis-raw） ---------------------------------------
        destination = ctx.input_dir / f"source{suffix}"
        try:
            downloaded = ctx.storage.download_raw(raw_key, destination)
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"从 gis-raw 下载预切片栅格 ZIP 失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(15)
        source_path = Path(downloaded)
        if source_path.is_symlink():
            raise HandlerError("下载得到的预切片栅格 ZIP 不允许符号链接")
        if not source_path.is_file():
            raise HandlerError(f"下载预切片栅格 ZIP 后未找到本地文件: {source_path.name}")

        # ---- 安全解包 -----------------------------------------------------------
        ctx.report_progress(20)
        if not zipfile.is_zipfile(source_path):
            raise HandlerError("raw_key 扩展名为 .zip，但文件不是合法的 ZIP 归档（文件可能损坏）")
        extract_root = ctx.input_dir / "extracted"
        try:
            extraction = safe_extract_zip(
                source_path,
                extract_root,
                max_files=ctx.settings.max_zip_files,
                max_bytes=ctx.settings.max_extract_bytes,
            )
        except ArchiveError as exc:
            raise HandlerError(f"预切片栅格 ZIP 安全解包失败: {exc}") from exc
        except (OSError, ValueError) as exc:
            raise HandlerError(f"预切片栅格 ZIP 安全解包失败: {exc}") from exc
        ctx.check_cancelled()
        if extraction.file_count == 0:
            raise HandlerError("预切片栅格 ZIP 归档为空，未找到任何文件")
        ctx.report_progress(25)

        # ---- 定位瓦片根目录、解析可选元数据、校验瓦片 ----------------------------
        files = _iter_archive_files(extract_root)
        tile_root, tiles = _collect_tiles(extract_root, files)
        declared = _load_declared_meta(files, tile_root, extract_root)
        ctx.check_cancelled()
        ctx.report_progress(30)

        tile_format = tiles[0].ext
        source_scheme = declared.tile_scheme or "xyz"
        min_zoom = min(tile.z for tile in tiles)
        max_zoom = max(tile.z for tile in tiles)
        _validate_declared_against_tiles(
            declared,
            tiles,
            actual_format=tile_format,
            min_zoom=min_zoom,
            max_zoom=max_zoom,
        )
        if declared.bbox is not None:
            bbox = declared.bbox
            bbox_source = declared.bbox_source or "metadata"
        else:
            bbox = _bbox_from_tiles(tiles, source_scheme=source_scheme)
            bbox_source = "tiles"
        warnings = list(dict.fromkeys(declared.warnings))
        ctx.check_cancelled()

        # ---- 暂存为规范 XYZ 布局 -------------------------------------------------
        ctx.report_progress(50)
        ctx.check_cancelled()
        staging_dir = ctx.output_dir / "tiles"
        if staging_dir.exists():
            shutil.rmtree(staging_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)
        staging_resolved = staging_dir.resolve()
        expected_keys: dict[str, int] = {}
        tiles_per_zoom: dict[str, int] = defaultdict(int)
        for tile in tiles:
            ctx.check_cancelled()
            out_y = (1 << tile.z) - 1 - tile.y if source_scheme == "tms" else tile.y
            relative = f"{tile.z}/{tile.x}/{out_y}.{tile.ext}"
            target = (staging_dir / relative).resolve()
            if target == staging_resolved or not target.is_relative_to(staging_resolved):
                raise HandlerError(f"瓦片暂存路径越出输出目录: {relative!r}")
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(tile.path, target)
                size = target.stat().st_size
            except OSError as exc:
                raise HandlerError(f"暂存瓦片 {relative!r} 失败: {exc}") from exc
            if size != tile.size:
                raise HandlerError(f"暂存瓦片 {relative!r} 大小不一致，可能磁盘写入异常")
            expected_keys[relative] = size
            tiles_per_zoom[str(tile.z)] += 1
        if len(expected_keys) != len(tiles):
            raise HandlerError("暂存瓦片数量与校验结果不一致（可能存在归一化后重名）")
        staged_bytes = sum(expected_keys.values())
        ctx.check_cancelled()
        ctx.report_progress(70)
        ctx.check_cancelled()

        # ---- 上传到 gis-cog 的 tiles/{datasetId} ---------------------------------
        prefix = build_imagery_tiles_prefix(ctx.dataset.id)
        bucket = ctx.settings.s3_cog_bucket

        def upload_progress(done: int, total: int) -> None:
            if total <= 0:
                return
            ctx.report_progress(min(95, 75 + int(done * 20 / total)))

        try:
            upload = ctx.storage.upload_directory(
                bucket,
                prefix,
                staging_dir,
                progress_callback=upload_progress,
                cancel_check=ctx.cancel_event.is_set,
            )
        except UploadCanceledError as exc:
            ctx.check_cancelled()
            raise HandlerError(f"预切片栅格瓦片上传被取消: {exc}") from exc
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"上传预切片栅格瓦片到桶 {bucket} 失败: {exc}") from exc
        ctx.check_cancelled()

        expected_upload_keys = {f"{prefix}/{relative}" for relative in expected_keys}
        uploaded_keys = set(upload.uploaded_keys)
        if (
            upload.bucket != bucket
            or upload.prefix != prefix
            or upload.file_count != len(expected_keys)
            or upload.total_bytes != staged_bytes
            or uploaded_keys != expected_upload_keys
        ):
            raise HandlerError(
                "预切片栅格上传结果校验失败："
                f"bucket={upload.bucket!r}（期望 {bucket!r}），"
                f"prefix={upload.prefix!r}（期望 {prefix!r}），"
                f"files={upload.file_count}/{len(expected_keys)}，"
                f"bytes={upload.total_bytes}/{staged_bytes}，"
                f"keys_ok={uploaded_keys == expected_upload_keys}"
            )
        ctx.report_progress(96)

        # ---- 回写数据集 ----------------------------------------------------------
        meta: dict[str, object] = {
            "kind": "imagery_tiles",
            "generator": "ingest_imagery_tiles",
            "sourceType": "pre_tiled_zip",
            "tileFormat": tile_format,
            "tileScheme": source_scheme,
            "artifactTileScheme": "xyz",
            "minZoom": min_zoom,
            "maxZoom": max_zoom,
            "tileCount": len(tiles),
            "tilesPerZoom": {key: tiles_per_zoom[key] for key in sorted(tiles_per_zoom, key=int)},
            "tilePathTemplate": f"{prefix}/{{z}}/{{x}}/{{y}}.{tile_format}",
            "tileUrlTemplate": f"{{z}}/{{x}}/{{y}}.{tile_format}",
            "artifactKey": prefix,
            "artifactPrefix": prefix,
            "tilesPrefix": prefix,
            "sourceKey": raw_key,
            "bbox": list(bbox),
            "wgs84Bounds": list(bbox),
            "bboxSource": bbox_source,
            "fileCount": upload.file_count,
            "totalBytes": upload.total_bytes,
        }
        if declared.tile_size is not None:
            meta["tileSize"] = declared.tile_size
        if source_scheme == "tms":
            meta["tmsNormalized"] = True
        if warnings:
            meta["warnings"] = warnings

        _LOGGER.info(
            "ingest_imagery_tiles.completed",
            dataset_id=ctx.dataset.id,
            tile_format=tile_format,
            tile_scheme=source_scheme,
            min_zoom=min_zoom,
            max_zoom=max_zoom,
            tile_count=len(tiles),
            tms_normalized=source_scheme == "tms",
            bbox_source=bbox_source,
            bucket=bucket,
            prefix=prefix,
            file_count=upload.file_count,
            total_bytes=upload.total_bytes,
            warning_count=len(warnings),
        )
        return DatasetUpdate(
            status="ready",
            artifact_key=prefix,
            srid=3857,
            bbox=bbox,
            meta_json=meta,
        )


__all__ = ["IngestImageryTilesHandler"]
