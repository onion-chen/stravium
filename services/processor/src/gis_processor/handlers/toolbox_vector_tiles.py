"""``toolbox_vector_tiles`` 算子：把矢量数据切片为 Mapbox Vector Tiles（MVT）。

处理链（全部 GDAL/OGR 调用均经 ``ctx.run_gdal`` 独立子进程执行）：

1. 解析并校验参数、展开输入（ZIP 由 core 安全解包）、递归发现矢量文件
   （``.shp/.gpkg/.geojson/.json``，忽略隐藏项与 ``__MACOSX``）；
2. 逐个图层用 ``ogr2ogr -f GeoJSONSeq -t_srs EPSG:4326`` 统一到 WGS84，
   缺少 CRS 的输入按 EPSG:4326 处理并告警；多文件/多图层在合并阶段转为
   单个 GeoJSONSeq（校验几何、跳过空几何）并生成单一 MVT 图层；
3. ``ogr2ogr -f MVT`` 生成瓦片（``MINZOOM/MAXZOOM/COMPRESS/SIMPLIFICATION``）；
   ``simplify=true`` 时使用 ``SIMPLIFICATION=1.0``，``false`` 时显式置 0；
4. 按 ``outputPackage`` 打包：
   - ``directory``：输出根目录 ``{z}/{x}/{y}.pbf`` + ``metadata.json``（XYZ，未压缩 PBF）；
   - ``zip``：确定性 ZIP（同上内容，``metadata.json`` 在根）；
   - ``mbtiles``：把 GDAL 输出的 TMS 布局转换为 XYZ（``tile_row = 2^z - 1 - y``），
     metadata 写 ``scheme=xyz``、``format=pbf``，gzip PBF 原样保存；
5. 回读校验布局、XYZ 坐标范围、元数据与瓦片数量后交由 core 收尾。
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler, TaskCanceledError
from gis_processor.handlers.gdal_utils import BBox
from gis_processor.handlers.toolbox_core import (
    expand_toolbox_inputs,
    finalize_toolbox_job,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_params import parse_bool, parse_choice, parse_int
from gis_processor.handlers.toolbox_vector_common import (
    VECTOR_TILE_SUFFIXES,
    MergeResult,
    TileStats,
    collect_tiles,
    derive_base_name,
    discover_files,
    format_bounds,
    input_format_label,
    inspect_vector,
    merge_geojsonseq_files,
    parse_bounds,
    sanitize_layer_name,
    select_layer_sql,
    short_error,
    write_deterministic_zip,
    write_json,
)
from gis_processor.models import DatasetUpdate

MIN_ZOOM = 0
MAX_ZOOM = 20
DEFAULT_MIN_ZOOM = 0
DEFAULT_MAX_ZOOM = 14
OUTPUT_PACKAGES: tuple[str, ...] = ("mbtiles", "directory", "zip")
DEFAULT_OUTPUT_PACKAGE = "mbtiles"
SIMPLIFICATION_FACTOR = 1.0
_TILE_NAME_RE = re.compile(r"^(\d+)/(\d+)/(\d+)\.pbf$")
_MBTILES_SCHEMA = (
    "CREATE TABLE metadata (name text, value text);"
    "CREATE TABLE tiles (zoom_level integer, tile_column integer, tile_row integer, "
    "tile_data blob);"
    "CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row);"
)


@dataclass(frozen=True, slots=True)
class VectorTilesParams:
    """已校验的 ``toolbox_vector_tiles`` 参数。"""

    min_zoom: int
    max_zoom: int
    output_package: str
    simplify: bool


def parse_vector_tiles_params(params: Mapping[str, Any]) -> VectorTilesParams:
    """校验参数：zoom 闭区间 0..20 且 min<=max，枚举严格，布尔宽容解析。"""

    if not isinstance(params, Mapping):
        raise HandlerError("toolbox_vector_tiles 参数必须是 JSON 对象")
    min_zoom = parse_int(params, "minZoom", DEFAULT_MIN_ZOOM, minimum=MIN_ZOOM, maximum=MAX_ZOOM)
    max_zoom = parse_int(params, "maxZoom", DEFAULT_MAX_ZOOM, minimum=MIN_ZOOM, maximum=MAX_ZOOM)
    if min_zoom > max_zoom:
        raise HandlerError(
            f"参数 minZoom 不能大于 maxZoom（收到 minZoom={min_zoom}, maxZoom={max_zoom}）"
        )
    output_package = parse_choice(params, "outputPackage", DEFAULT_OUTPUT_PACKAGE, OUTPUT_PACKAGES)
    simplify = parse_bool(params, "simplify", True)
    return VectorTilesParams(
        min_zoom=min_zoom,
        max_zoom=max_zoom,
        output_package=output_package,
        simplify=simplify,
    )


def build_part_command(
    *, source: Path, output: Path, layer_name: str | None, source_has_crs: bool
) -> list[str]:
    """构造把单个图层规范化为 EPSG:4326 GeoJSONSeq 的 ``ogr2ogr`` 命令。"""

    command = [
        "ogr2ogr",
        "-f",
        "GeoJSONSeq",
        str(output),
        str(source),
        "-t_srs",
        "EPSG:4326",
    ]
    if not source_has_crs:
        # 输入缺少 CRS 时按 WGS84 解释（与 MVT 驱动默认假设一致），并在 warnings 中说明。
        command += ["-s_srs", "EPSG:4326"]
    if layer_name is not None:
        command += ["-sql", select_layer_sql(layer_name)]
    return command


def build_mvt_command(
    *,
    source: Path,
    target: Path,
    params: VectorTilesParams,
    name: str,
    compress: bool,
) -> list[str]:
    """构造 GDAL MVT 切片命令（目录或 MBTiles 原始输出）。"""

    command = [
        "ogr2ogr",
        "-f",
        "MVT",
        str(target),
        str(source),
        "-dsco",
        f"MINZOOM={params.min_zoom}",
        "-dsco",
        f"MAXZOOM={params.max_zoom}",
        "-dsco",
        "FORMAT=MBTILES" if compress else "FORMAT=DIRECTORY",
        "-dsco",
        f"COMPRESS={'YES' if compress else 'NO'}",
        "-dsco",
        f"SIMPLIFICATION={SIMPLIFICATION_FACTOR if params.simplify else 0}",
        "-dsco",
        f"NAME={name}",
        "-dsco",
        "DESCRIPTION=gis-processor toolbox_vector_tiles",
    ]
    if not compress:
        command += ["-dsco", "TILE_EXTENSION=pbf"]
    return command


def _read_json_object(path: Path, *, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise HandlerError(f"{label}不存在: {path.name}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HandlerError(f"无法解析 {label}: {short_error(exc)}") from exc
    if not isinstance(data, dict):
        raise HandlerError(f"{label}顶层不是 JSON 对象")
    return data


def extract_vector_layer_ids(metadata: Mapping[str, Any]) -> list[str]:
    """从 MVT/MBTiles 元数据的 ``json`` 字段提取 ``vector_layers`` 图层 id。"""

    raw = metadata.get("json")
    if not isinstance(raw, str):
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, Mapping):
        return []
    layers = parsed.get("vector_layers")
    if not isinstance(layers, list):
        return []
    return [
        str(layer.get("id"))
        for layer in layers
        if isinstance(layer, Mapping) and isinstance(layer.get("id"), str)
    ]


def enrich_directory_metadata(
    raw_metadata: Mapping[str, Any],
    *,
    name: str,
    params: VectorTilesParams,
    tile_count: int,
    tile_compression: str,
    bbox: BBox,
) -> dict[str, Any]:
    """在 GDAL 生成的 ``metadata.json`` 基础上补全 XYZ、tileCount 与压缩说明。"""

    metadata = dict(raw_metadata)
    metadata["name"] = name
    metadata["description"] = metadata.get("description") or (
        "Generated by gis-processor toolbox_vector_tiles"
    )
    metadata["version"] = metadata.get("version", 2)
    metadata["minzoom"] = params.min_zoom
    metadata["maxzoom"] = params.max_zoom
    metadata["type"] = metadata.get("type") or "overlay"
    metadata["format"] = "pbf"
    metadata["scheme"] = "xyz"
    metadata["bounds"] = format_bounds(bbox)
    if not metadata.get("center"):
        west, south, east, north = bbox
        metadata["center"] = f"{(west + east) / 2:.7f},{(south + north) / 2:.7f},{params.min_zoom}"
    metadata["tileCount"] = tile_count
    metadata["tileCompression"] = tile_compression
    return metadata


@dataclass(frozen=True, slots=True)
class MbTilesStats:
    """MBTiles（已转换为 XYZ）的校验结果。"""

    metadata: dict[str, str]
    tile_count: int
    tiles_per_zoom: dict[str, int]
    tile_compression: str
    bounds: BBox | None


def _read_mbtiles_metadata(connection: sqlite3.Connection) -> dict[str, str]:
    rows = connection.execute("SELECT name, value FROM metadata").fetchall()
    metadata: dict[str, str] = {}
    for raw_name, raw_value in rows:
        if raw_name is None:
            continue
        metadata[str(raw_name)] = "" if raw_value is None else str(raw_value)
    return metadata


def _gzip_prefix(prefix: Any) -> bool:
    return isinstance(prefix, (bytes, bytearray, memoryview)) and bytes(prefix[:2]) == b"\x1f\x8b"


def convert_mbtiles_to_xyz(
    *,
    source: Path,
    destination: Path,
    name: str,
    min_zoom: int,
    max_zoom: int,
    fallback_bbox: BBox | None = None,
) -> MbTilesStats:
    """把 GDAL MVT 输出的 TMS MBTiles 转为 XYZ 布局并重建标准元数据。

    - ``tile_row`` 由 TMS 转为 ``2^z - 1 - y``（XYZ），``metadata.scheme`` 写 ``xyz``；
    - gzip 压缩的 PBF 原样写入（不改写 ``tile_data``），并校验压缩格式一致性；
    - 写完后调用 :func:`verify_mbtiles_xyz` 回读校验并返回统计。
    """

    if not source.is_file() or source.stat().st_size <= 0:
        raise HandlerError("GDAL 未生成有效的 MVT MBTiles 文件")
    if destination.exists():
        destination.unlink()
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_conn = sqlite3.connect(str(source))
    destination_conn: sqlite3.Connection | None = None
    counts: dict[int, int] = {}
    gzip_tiles = 0
    total = 0
    try:
        try:
            source_metadata = _read_mbtiles_metadata(source_conn)
        except sqlite3.Error as exc:
            raise HandlerError(f"GDAL 输出的 MBTiles 元数据不可读: {short_error(exc)}") from exc
        source_scheme = (source_metadata.get("scheme") or "tms").strip().lower()
        if source_scheme not in ("tms", "xyz"):
            raise HandlerError(f"GDAL 输出的 MBTiles scheme 非法: {source_scheme!r}")
        flip_to_xyz = source_scheme == "tms"
        bounds = parse_bounds(source_metadata.get("bounds")) or fallback_bbox
        if bounds is None:
            raise HandlerError("无法确定瓦片数据的 WGS84 范围（MBTiles bounds 缺失）")
        metadata = dict(source_metadata)
        metadata["name"] = name
        metadata["format"] = "pbf"
        metadata["scheme"] = "xyz"
        metadata["version"] = metadata.get("version") or "2"
        metadata["minzoom"] = str(min_zoom)
        metadata["maxzoom"] = str(max_zoom)
        metadata["type"] = metadata.get("type") or "overlay"
        metadata["bounds"] = format_bounds(bounds)
        metadata.setdefault("description", "")
        if not metadata.get("center"):
            west, south, east, north = bounds
            metadata["center"] = f"{(west + east) / 2:.7f},{(south + north) / 2:.7f},{min_zoom}"
        destination_conn = sqlite3.connect(str(destination))
        try:
            destination_conn.execute("PRAGMA journal_mode=DELETE")
            destination_conn.executescript(_MBTILES_SCHEMA)
            destination_conn.executemany(
                "INSERT INTO metadata (name, value) VALUES (?, ?)", sorted(metadata.items())
            )
            cursor = source_conn.execute(
                "SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles "
                "ORDER BY zoom_level, tile_column, tile_row"
            )
            pending: list[tuple[int, int, int, bytes]] = []
            for zoom, column, row, data in cursor:
                if any(
                    isinstance(value, bool) or not isinstance(value, int)
                    for value in (zoom, column, row)
                ):
                    raise HandlerError("GDAL 输出 MBTiles 的瓦片坐标不是整数")
                if not 0 <= zoom <= 30:
                    raise HandlerError(f"瓦片缩放级别越界: {zoom}")
                limit = 1 << zoom
                if not 0 <= column < limit:
                    raise HandlerError(f"瓦片 X 坐标越界: {zoom}/{column}")
                xyz_row = limit - 1 - row if flip_to_xyz else row
                if not 0 <= xyz_row < limit:
                    raise HandlerError(f"瓦片 TMS 行号越界: {zoom}/{column}/{row}")
                blob = bytes(data) if data is not None else b""
                if not blob:
                    raise HandlerError(f"GDAL 输出 MBTiles 含空瓦片: {zoom}/{column}/{row}")
                if _gzip_prefix(blob):
                    gzip_tiles += 1
                pending.append((zoom, column, xyz_row, blob))
                counts[zoom] = counts.get(zoom, 0) + 1
                total += 1
                if len(pending) >= 500:
                    destination_conn.executemany(
                        "INSERT INTO tiles (zoom_level, tile_column, tile_row, tile_data) "
                        "VALUES (?, ?, ?, ?)",
                        pending,
                    )
                    pending.clear()
            if pending:
                destination_conn.executemany(
                    "INSERT INTO tiles (zoom_level, tile_column, tile_row, tile_data) "
                    "VALUES (?, ?, ?, ?)",
                    pending,
                )
            destination_conn.commit()
        except sqlite3.Error as exc:
            raise HandlerError(f"转换 MBTiles 为 XYZ 布局失败: {short_error(exc)}") from exc
        if total <= 0:
            raise HandlerError("未生成任何 MVT 瓦片（请检查数据范围与缩放级别）")
        if gzip_tiles not in (0, total):
            raise HandlerError("GDAL 输出的 MBTiles 瓦片压缩格式不一致（gzip 与未压缩混合）")
    except HandlerError:
        if destination_conn is not None:
            destination_conn.close()
            destination_conn = None
        source_conn.close()
        destination.unlink(missing_ok=True)
        raise
    finally:
        source_conn.close()
        if destination_conn is not None:
            destination_conn.close()
    return verify_mbtiles_xyz(destination, expected_name=name, min_zoom=min_zoom, max_zoom=max_zoom)


def verify_mbtiles_xyz(
    path: Path,
    *,
    expected_name: str | None = None,
    min_zoom: int | None = None,
    max_zoom: int | None = None,
) -> MbTilesStats:
    """回读 MBTiles：校验标准元数据、XYZ 坐标范围与 gzip 压缩一致性。"""

    if not path.is_file() or path.stat().st_size <= 0:
        raise HandlerError(f"MBTiles 文件不存在或为空: {path.name}")
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(str(path))
        metadata = _read_mbtiles_metadata(connection)
        required = ("name", "format", "bounds", "minzoom", "maxzoom", "type", "version", "scheme")
        missing = [key for key in required if not metadata.get(key)]
        if missing:
            raise HandlerError(f"MBTiles 元数据缺少字段: {', '.join(missing)}")
        if metadata["scheme"].strip().lower() != "xyz":
            raise HandlerError(f"MBTiles metadata.scheme 必须为 xyz，实际为 {metadata['scheme']!r}")
        if metadata["format"].strip().lower() != "pbf":
            raise HandlerError(f"MBTiles metadata.format 必须为 pbf，实际为 {metadata['format']!r}")
        bounds = parse_bounds(metadata["bounds"])
        if bounds is None:
            raise HandlerError("MBTiles metadata.bounds 不是合法 WGS84 范围")
        if expected_name is not None and metadata["name"] != expected_name:
            raise HandlerError(
                f"MBTiles metadata.name 与预期不一致: 预期 {expected_name!r}，"
                f"实际 {metadata['name']!r}"
            )
        try:
            declared_min = int(metadata["minzoom"])
            declared_max = int(metadata["maxzoom"])
        except ValueError as exc:
            raise HandlerError("MBTiles metadata.minzoom/maxzoom 不是整数") from exc
        if min_zoom is not None and declared_min != min_zoom:
            raise HandlerError(
                f"MBTiles metadata.minzoom={declared_min} 与请求 minZoom={min_zoom} 不一致"
            )
        if max_zoom is not None and declared_max != max_zoom:
            raise HandlerError(
                f"MBTiles metadata.maxzoom={declared_max} 与请求 maxZoom={max_zoom} 不一致"
            )
        rows = connection.execute(
            "SELECT zoom_level, tile_column, tile_row, length(tile_data), "
            "substr(tile_data, 1, 2) FROM tiles"
        ).fetchall()
    except sqlite3.Error as exc:
        raise HandlerError(f"读取 MBTiles 失败: {short_error(exc)}") from exc
    finally:
        if connection is not None:
            connection.close()
    counts: dict[int, int] = {}
    gzip_tiles = 0
    total = 0
    for zoom, column, row, length, prefix in rows:
        if any(
            isinstance(value, bool) or not isinstance(value, int)
            for value in (zoom, column, row, length)
        ):
            raise HandlerError("MBTiles 瓦片坐标/长度不是整数")
        if not 0 <= zoom <= 30:
            raise HandlerError(f"MBTiles 瓦片缩放级别越界: {zoom}")
        limit = 1 << zoom
        if not 0 <= column < limit or not 0 <= row < limit:
            raise HandlerError(f"MBTiles 瓦片 XYZ 坐标越界: {zoom}/{column}/{row}")
        if length <= 0:
            raise HandlerError(f"MBTiles 含空瓦片: {zoom}/{column}/{row}")
        if min_zoom is not None and zoom < min_zoom:
            raise HandlerError(f"MBTiles 瓦片缩放级别 {zoom} 小于 minZoom={min_zoom}")
        if max_zoom is not None and zoom > max_zoom:
            raise HandlerError(f"MBTiles 瓦片缩放级别 {zoom} 大于 maxZoom={max_zoom}")
        if _gzip_prefix(prefix):
            gzip_tiles += 1
        counts[zoom] = counts.get(zoom, 0) + 1
        total += 1
    if total <= 0:
        raise HandlerError("MBTiles 未包含任何瓦片")
    if gzip_tiles == total:
        compression = "gzip"
    elif gzip_tiles == 0:
        compression = "none"
    else:
        raise HandlerError("MBTiles 瓦片压缩格式不一致（gzip 与未压缩混合）")
    return MbTilesStats(
        metadata=metadata,
        tile_count=total,
        tiles_per_zoom={str(zoom): counts[zoom] for zoom in sorted(counts)},
        tile_compression=compression,
        bounds=bounds,
    )


def verify_zip_package(
    zip_path: Path, *, params: VectorTilesParams, layer_id: str
) -> dict[str, Any]:
    """回读确定性 ZIP：校验条目安全、metadata.json 与瓦片布局/数量一致。"""

    if not zip_path.is_file() or zip_path.stat().st_size <= 0:
        raise HandlerError("ZIP 瓦片包不存在或为空")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise HandlerError("ZIP 瓦片包含重复条目")
            metadata: dict[str, Any] | None = None
            tile_count = 0
            counts: dict[str, int] = {}
            for name in names:
                if name == "metadata.json":
                    if metadata is not None:
                        raise HandlerError("ZIP 瓦片包含多个 metadata.json")
                    try:
                        raw = json.loads(archive.read(name).decode("utf-8-sig"))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise HandlerError(
                            f"ZIP 内 metadata.json 无法解析: {short_error(exc)}"
                        ) from exc
                    if not isinstance(raw, dict):
                        raise HandlerError("ZIP 内 metadata.json 顶层不是 JSON 对象")
                    metadata = raw
                    continue
                if (
                    name.startswith("/")
                    or "\\" in name
                    or ".." in name.split("/")
                    or name.endswith("/")
                ):
                    raise HandlerError(f"ZIP 瓦片包含非法条目路径: {name!r}")
                matched = _TILE_NAME_RE.fullmatch(name)
                if matched is None:
                    raise HandlerError(f"ZIP 瓦片包含非预期条目: {name}")
                zoom, column, row = (int(part) for part in matched.groups())
                limit = 1 << zoom
                if not params.min_zoom <= zoom <= params.max_zoom:
                    raise HandlerError(f"ZIP 内瓦片缩放级别越界: {name}")
                if not 0 <= column < limit or not 0 <= row < limit:
                    raise HandlerError(f"ZIP 内瓦片 XYZ 坐标越界: {name}")
                if archive.getinfo(name).file_size <= 0:
                    raise HandlerError(f"ZIP 内瓦片为空: {name}")
                counts[str(zoom)] = counts.get(str(zoom), 0) + 1
                tile_count += 1
    except zipfile.BadZipFile as exc:
        raise HandlerError(f"ZIP 瓦片包损坏: {short_error(exc)}") from exc
    if metadata is None:
        raise HandlerError("ZIP 瓦片包缺少 metadata.json")
    if metadata.get("scheme") != "xyz" or metadata.get("format") != "pbf":
        raise HandlerError("ZIP 内 metadata.json 的 scheme/format 非法（应为 xyz/pbf）")
    if metadata.get("tileCount") != tile_count:
        raise HandlerError(
            f"ZIP 内 metadata.tileCount={metadata.get('tileCount')} "
            f"与实际瓦片数 {tile_count} 不一致"
        )
    if metadata.get("minzoom") != params.min_zoom or metadata.get("maxzoom") != params.max_zoom:
        raise HandlerError("ZIP 内 metadata.json 的 minzoom/maxzoom 与请求参数不一致")
    if parse_bounds(metadata.get("bounds")) is None:
        raise HandlerError("ZIP 内 metadata.json 的 bounds 不是合法 WGS84 范围")
    if layer_id not in extract_vector_layer_ids(metadata):
        raise HandlerError(f"ZIP 内 MVT 元数据缺少预期图层 {layer_id!r}")
    return metadata


def verify_directory_package(
    output_dir: Path, *, params: VectorTilesParams, layer_id: str
) -> TileStats:
    """回读目录型产物：校验布局、metadata.json 与 tileCount 一致性。"""

    metadata = _read_json_object(output_dir / "metadata.json", label="metadata.json")
    stats = collect_tiles(output_dir, min_zoom=params.min_zoom, max_zoom=params.max_zoom)
    if metadata.get("scheme") != "xyz" or metadata.get("format") != "pbf":
        raise HandlerError("metadata.json 的 scheme/format 非法（应为 xyz/pbf）")
    if metadata.get("tileCount") != stats.tile_count:
        raise HandlerError(
            f"metadata.json 的 tileCount={metadata.get('tileCount')} 与实际瓦片数 "
            f"{stats.tile_count} 不一致"
        )
    if metadata.get("minzoom") != params.min_zoom or metadata.get("maxzoom") != params.max_zoom:
        raise HandlerError("metadata.json 的 minzoom/maxzoom 与请求参数不一致")
    if parse_bounds(metadata.get("bounds")) is None:
        raise HandlerError("metadata.json 的 bounds 不是合法 WGS84 范围")
    if layer_id not in extract_vector_layer_ids(metadata):
        raise HandlerError(f"MVT 元数据缺少预期图层 {layer_id!r}")
    return stats


class ToolboxVectorTilesHandler(JobHandler):
    """矢量切片 MVT 生成算子（``toolbox_vector_tiles``）。"""

    job_type = "toolbox_vector_tiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        ctx.check_cancelled()
        tb = resolve_toolbox_job(ctx)
        params = parse_vector_tiles_params(tb.tool_params)
        if len(tb.inputs) > 1:
            raise HandlerError(
                "toolbox_vector_tiles 仅支持单个输入项（文件、目录或 ZIP）；"
                "如需合并多个文件，请放入同一目录或压缩包后上传"
            )
        ctx.report_progress(5)
        roots = expand_toolbox_inputs(ctx, tb)
        sources = discover_files(roots, VECTOR_TILE_SUFFIXES)
        if not sources:
            raise HandlerError(
                "未找到可切片的矢量文件（支持 .shp / .gpkg / .geojson / .json，"
                "可放在目录或 ZIP 中）"
            )
        base_name = derive_base_name(tb)
        warnings: list[str] = []
        work_dir = ctx.scratch_dir / "vector_tiles"
        work_dir.mkdir(parents=True, exist_ok=True)

        # 1) 探测输入图层，决定合并后 MVT 图层名。
        selections: list[tuple[Path, str, bool, bool]] = []
        layer_names: list[str] = []
        no_crs_sources: list[str] = []
        skipped_layers: list[str] = []
        for source in sources:
            ctx.check_cancelled()
            info = inspect_vector(ctx, source)
            multi_layer = len(info.layers) > 1
            for layer in info.layers:
                if not layer.has_geometry:
                    skipped_layers.append(f"{source.name}:{layer.name}")
                    continue
                selections.append((source, layer.name, layer.has_crs, multi_layer))
                layer_names.append(layer.name)
                if not layer.has_crs and source.name not in no_crs_sources:
                    no_crs_sources.append(source.name)
        if not selections:
            raise HandlerError("输入矢量数据不包含任何带几何的图层，无法生成 MVT 瓦片")
        for source_name in no_crs_sources:
            warnings.append(f"输入 {source_name} 缺少坐标系信息，已按 EPSG:4326 处理")
        if skipped_layers:
            suffix = " 等" if len(skipped_layers) > 5 else ""
            warnings.append("已跳过不含几何的图层: " + ", ".join(skipped_layers[:5]) + suffix)
        ctx.report_progress(15)
        if len(set(layer_names)) == 1:
            layer_id = sanitize_layer_name(layer_names[0], fallback=base_name)
        else:
            layer_id = sanitize_layer_name(base_name, fallback="vector")

        # 2) 统一转 EPSG:4326 GeoJSONSeq，再合并为单一图层。
        parts: list[Path] = []
        for index, (source, layer_name, has_crs, use_sql) in enumerate(selections):
            ctx.check_cancelled()
            part = work_dir / f"part_{index:03d}.geojsonl"
            command = build_part_command(
                source=source,
                output=part,
                layer_name=layer_name if use_sql else None,
                source_has_crs=has_crs,
            )
            try:
                ctx.run_gdal(command)
            except TaskCanceledError:
                raise
            except HandlerError as exc:
                raise HandlerError(
                    f"准备矢量输入 {source.name}（图层 {layer_name}）失败: {short_error(exc)}"
                ) from exc
            if not part.is_file():
                raise HandlerError(f"准备矢量输入 {source.name} 失败：未生成中间 GeoJSONSeq")
            parts.append(part)
        ctx.report_progress(25)
        merged_path = work_dir / f"{layer_id}.geojsonl"
        merged: MergeResult = merge_geojsonseq_files(parts, merged_path)
        if merged.skipped_null:
            warnings.append(f"已跳过 {merged.skipped_null} 个空几何要素")
        if merged.feature_count <= 0:
            raise HandlerError("输入矢量数据没有可切片的几何要素，无法生成 MVT 瓦片")
        ctx.report_progress(35)

        # 3) GDAL MVT 切片。
        compress = params.output_package == "mbtiles"
        raw_target = work_dir / ("tiles.mbtiles" if compress else "tiles")
        if raw_target.is_dir():
            shutil.rmtree(raw_target, ignore_errors=True)
        elif raw_target.exists():
            raw_target.unlink()
        command = build_mvt_command(
            source=merged_path,
            target=raw_target,
            params=params,
            name=base_name,
            compress=compress,
        )
        try:
            ctx.run_gdal(command)
        except TaskCanceledError:
            raise
        except HandlerError as exc:
            raise HandlerError(f"GDAL MVT 切片失败: {short_error(exc)}") from exc
        ctx.report_progress(55)

        # 4) 按 outputPackage 打包并回读校验。
        extra_summary: dict[str, Any] = {}
        if params.output_package == "mbtiles":
            destination = tb.output_dir / f"{base_name}.mbtiles"
            mbtiles_stats = convert_mbtiles_to_xyz(
                source=raw_target,
                destination=destination,
                name=base_name,
                min_zoom=params.min_zoom,
                max_zoom=params.max_zoom,
                fallback_bbox=merged.bbox,
            )
            primary_file = destination.name
            tile_count = mbtiles_stats.tile_count
            tiles_per_zoom = mbtiles_stats.tiles_per_zoom
            tile_compression = mbtiles_stats.tile_compression
            bbox = mbtiles_stats.bounds
            extra_summary["mbtilesSourceScheme"] = "tms"
            source_layer_ids = extract_vector_layer_ids(mbtiles_stats.metadata)
            if layer_id not in source_layer_ids:
                raise HandlerError(
                    f"MVT 元数据缺少预期图层 {layer_id!r}（实际图层: {source_layer_ids}）"
                )
            if tile_compression == "none":
                warnings.append("MBTiles 瓦片未经 gzip 压缩（GDAL 未按预期压缩），已原样保存")
        else:
            raw_metadata = _read_json_object(
                raw_target / "metadata.json", label="MVT metadata.json"
            )
            tile_stats = collect_tiles(
                raw_target, min_zoom=params.min_zoom, max_zoom=params.max_zoom
            )
            bbox = parse_bounds(raw_metadata.get("bounds")) or merged.bbox
            if bbox is None:
                raise HandlerError("无法确定瓦片数据的 WGS84 范围（MVT 元数据缺少 bounds）")
            metadata = enrich_directory_metadata(
                raw_metadata,
                name=base_name,
                params=params,
                tile_count=tile_stats.tile_count,
                tile_compression="none",
                bbox=bbox,
            )
            final_metadata_path = work_dir / "metadata.final.json"
            write_json(final_metadata_path, metadata)
            tile_count = tile_stats.tile_count
            tiles_per_zoom = tile_stats.tiles_per_zoom
            tile_compression = "none"
            primary_file = (
                "metadata.json" if params.output_package == "directory" else f"{base_name}.zip"
            )
            if params.output_package == "directory":
                shutil.copytree(raw_target, tb.output_dir, dirs_exist_ok=True)
                write_json(tb.output_dir / "metadata.json", metadata)
                verified = verify_directory_package(tb.output_dir, params=params, layer_id=layer_id)
                tile_count = verified.tile_count
                tiles_per_zoom = verified.tiles_per_zoom
            else:
                zip_path = tb.output_dir / f"{base_name}.zip"
                entries = [("metadata.json", final_metadata_path)] + [
                    (tile, raw_target / tile) for tile in tile_stats.tile_files
                ]
                write_deterministic_zip(zip_path, entries)
                verified_metadata = verify_zip_package(zip_path, params=params, layer_id=layer_id)
                bbox = parse_bounds(verified_metadata.get("bounds")) or bbox
                tile_count = int(verified_metadata["tileCount"])
        ctx.report_progress(80)

        summary: dict[str, Any] = {
            "tileCount": tile_count,
            "tilesPerZoom": tiles_per_zoom,
            "minZoom": params.min_zoom,
            "maxZoom": params.max_zoom,
            "format": "pbf",
            "outputPackage": params.output_package,
            "simplify": params.simplify,
            "simplificationFactor": SIMPLIFICATION_FACTOR if params.simplify else 0.0,
            "tileScheme": "xyz",
            "tileCompression": tile_compression,
            "layerName": layer_id,
            "featureCount": merged.feature_count,
            "skippedNullGeometry": merged.skipped_null,
            "inputFormat": sorted({input_format_label(source) for source in sources}),
            "sourceFileCount": len(sources),
            "dataSrid": 4326,
            "primaryFile": primary_file,
            **extra_summary,
        }
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bbox,
            srid=4326,
            primary_file=primary_file,
            warnings=warnings,
        )


__all__ = [
    "MbTilesStats",
    "ToolboxVectorTilesHandler",
    "VectorTilesParams",
    "build_mvt_command",
    "build_part_command",
    "convert_mbtiles_to_xyz",
    "enrich_directory_metadata",
    "extract_vector_layer_ids",
    "parse_vector_tiles_params",
    "verify_directory_package",
    "verify_mbtiles_xyz",
    "verify_zip_package",
]
