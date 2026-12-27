"""``toolbox_white_model_3dtiles`` 算子：矢量面按高度字段拉伸生成 3D Tiles 白模。

流程：解析并校验工具参数 → 定位工作目录/数据集输入中的矢量面（``.gpkg`` /
``.geojson`` / ``.shp`` / ``.json``，目录递归查找、ZIP 由基座安全解包）→ 用
``ogr2ogr`` 把 Shapefile/GeoPackage 转为 EPSG:4326 GeoJSON（独立子进程，不传
``/vsi*`` 虚拟路径）→ 解析高度字段并拉伸 → 生成 ``tileset.json`` 与
``tiles/*.b3dm`` → 通过 :func:`finalize_toolbox_job` 写 ``task-meta.json``、
回写摘要并按需注册 ``model_3d`` 数据集。

参数支持与限制（不静默忽略关键参数）：

* ``heightField``（必填）/ ``baseHeightField`` / ``heightScale`` / ``defaultHeight`` /
  ``color`` / ``keepAttributes`` 全部生效；
* ``lodLevels`` 1..4 生效：1 为平铺瓦片，2..4 使用近似 LOD（上层为要素外接矩形
  包围盒代理瓦片，最细层为原始轮廓与属性，写 warnings 并在 summary 记录实际层级）；
* ``textureMode=facade`` 与 ``draco=true`` 当前无法生成，直接给出中文错误而非降级。
"""

from __future__ import annotations

import math
import re
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler, TaskCanceledError
from gis_processor.handlers.extrude_mesh import ExtrusionError
from gis_processor.handlers.toolbox_core import (
    ToolboxJob,
    expand_toolbox_inputs,
    finalize_toolbox_job,
    find_toolbox_files,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_params import (
    parse_bool,
    parse_choice,
    parse_float,
    parse_int,
)
from gis_processor.handlers.toolbox_white_model_core import (
    VECTOR_SUFFIX_PRIORITY,
    ParsedVector,
    WhiteModelError,
    build_extrude_features,
    build_white_model_package,
    parse_geojson_text,
    vector_bbox,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

DEFAULT_COLOR = "#E2E8F0"
DEFAULT_HEIGHT_SCALE = 1.0
DEFAULT_HEIGHT = 10.0
DEFAULT_LOD_LEVELS = 2
TEXTURE_MODES: tuple[str, ...] = ("none", "facade")
TILESET_FILE_NAME = "tileset.json"
TILES_DIR_NAME = "tiles"
_TASK_META_FILE_NAME = "task-meta.json"
_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_VECTOR_PRIORITY = {suffix: index for index, suffix in enumerate(VECTOR_SUFFIX_PRIORITY)}
_SHAPEFILE_REQUIRED_SIDECARS: tuple[str, ...] = (".shx", ".dbf")


@dataclass(frozen=True, slots=True)
class WhiteModelOptions:
    """校验后的白模算子参数（缺省值已填充）。"""

    height_field: str
    base_height_field: str | None
    height_scale: float
    default_height: float
    color_hex: str
    color_rgb: tuple[float, float, float]
    texture_mode: str
    lod_levels: int
    keep_attributes: bool
    draco: bool


class _CandidateError(RuntimeError):
    """单个候选矢量文件不可用（尝试下一个候选时使用）。"""


def _field_name(params: Mapping[str, Any], name: str, *, required: bool) -> str | None:
    value = params.get(name)
    if value is None:
        if required:
            raise HandlerError(f"缺少必填参数 {name}")
        return None
    if not isinstance(value, str):
        raise HandlerError(f"{name} 必须是字符串字段名")
    if not value.strip():
        if required:
            raise HandlerError(f"缺少必填参数 {name}")
        return None
    if not _FIELD_RE.fullmatch(value):
        raise HandlerError(
            f"{name} 字段名非法（仅允许字母/下划线开头、字母数字下划线且长度 1-64）: {value!r}"
        )
    return value


def _parse_color(value: Any) -> tuple[str, tuple[float, float, float]]:
    """校验 ``#RGB`` / ``#RRGGBB``，返回规范大写 ``#RRGGBB`` 与 0-1 RGB。"""

    if value is None:
        raw = DEFAULT_COLOR
    elif isinstance(value, str):
        raw = value
    else:
        raise HandlerError("color 必须是 #RGB 或 #RRGGBB 颜色字符串")
    if not _COLOR_RE.fullmatch(raw):
        raise HandlerError(f"color 颜色格式非法（仅支持 #RGB / #RRGGBB）: {raw!r}")
    digits = raw[1:].upper()
    if len(digits) == 3:
        digits = "".join(character * 2 for character in digits)
    red = int(digits[0:2], 16) / 255.0
    green = int(digits[2:4], 16) / 255.0
    blue = int(digits[4:6], 16) / 255.0
    return f"#{digits}", (red, green, blue)


def parse_white_model_options(tool_params: Mapping[str, Any]) -> WhiteModelOptions:
    """解析并校验白模算子参数；非法值抛出可读中文 ``HandlerError``。"""

    height_field = _field_name(tool_params, "heightField", required=True)
    assert height_field is not None  # required=True 时不会返回 None
    base_field = _field_name(tool_params, "baseHeightField", required=False)
    height_scale = parse_float(
        tool_params, "heightScale", DEFAULT_HEIGHT_SCALE, minimum=0.0, exclusive_minimum=True
    )
    if height_scale is None:  # pragma: no cover - 默认值非 None，仅用于类型收窄
        raise HandlerError("参数 heightScale 必须是大于 0 的有限数值")
    default_height = parse_float(
        tool_params, "defaultHeight", DEFAULT_HEIGHT, minimum=0.0, exclusive_minimum=True
    )
    if default_height is None:  # pragma: no cover
        raise HandlerError("参数 defaultHeight 必须是大于 0 的有限数值")
    color_hex, color_rgb = _parse_color(tool_params.get("color"))
    texture_mode = parse_choice(tool_params, "textureMode", "none", TEXTURE_MODES)
    lod_levels = parse_int(tool_params, "lodLevels", DEFAULT_LOD_LEVELS, minimum=1, maximum=4)
    keep_attributes = parse_bool(tool_params, "keepAttributes", True)
    draco = parse_bool(tool_params, "draco", False)
    return WhiteModelOptions(
        height_field=height_field,
        base_height_field=base_field,
        height_scale=height_scale,
        default_height=default_height,
        color_hex=color_hex,
        color_rgb=color_rgb,
        texture_mode=texture_mode,
        lod_levels=lod_levels,
        keep_attributes=keep_attributes,
        draco=draco,
    )


# ---------------------------------------------------------------------------
# 输入定位与读取
# ---------------------------------------------------------------------------


def _root_for(roots: Sequence[Path], path: Path) -> Path:
    resolved = path.resolve()
    for root in roots:
        candidate = Path(root).resolve()
        if candidate == resolved:
            return candidate if candidate.is_dir() else candidate.parent
        if candidate.is_dir() and resolved.is_relative_to(candidate):
            return candidate
    return resolved.parent


def locate_vector_candidates(roots: Sequence[Path]) -> list[Path]:
    """定位矢量面候选文件，按扩展名优先级（gpkg > geojson > shp > json）排序。"""

    found = find_toolbox_files(roots, list(VECTOR_SUFFIX_PRIORITY))

    def sort_key(path: Path) -> tuple[int, int, str, str]:
        depth = len(path.resolve().relative_to(_root_for(roots, path)).parts)
        return (
            _VECTOR_PRIORITY.get(path.suffix.lower(), 99),
            depth,
            path.name.lower(),
            path.as_posix().lower(),
        )

    return sorted(found, key=sort_key)


def _shapefile_sidecars(path: Path) -> tuple[list[str], bool]:
    """返回 (缺失的必需 sidecar 扩展名列表, 是否存在 .prj)。"""

    stem = path.stem.lower()
    names: set[str] = set()
    try:
        for sibling in path.parent.iterdir():
            if sibling.is_file() and not sibling.is_symlink():
                names.add(sibling.name.lower())
    except OSError:
        names = set()
    missing = [suffix for suffix in _SHAPEFILE_REQUIRED_SIDECARS if f"{stem}{suffix}" not in names]
    return missing, f"{stem}.prj" in names


def _convert_with_ogr(
    ctx: JobContext,
    source: Path,
    index: int,
    *,
    transform: bool,
) -> str:
    """用 ogr2ogr（独立子进程）把矢量文件转为 EPSG:4326 GeoJSON 并读取文本。"""

    work_dir = ctx.scratch_dir / "vector"
    try:
        work_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise _CandidateError(f"创建临时矢量目录失败: {exc}") from exc
    destination = work_dir / f"converted_{index}.geojson"
    if destination.exists():
        try:
            destination.unlink()
        except OSError as exc:
            raise _CandidateError(f"清理旧的临时转换结果失败: {exc}") from exc
    args: list[str] = [
        "ogr2ogr",
        # GDAL 3.12 的 Arrow 快路径在 GPKG 含名为 ogc_fid 的属性时会报
        # "Cannot find OGR field for Arrow array ogc_fid"；关闭该优化以保证稳定。
        "--config",
        "OGR2OGR_USE_ARROW_API",
        "NO",
        "-f",
        "GeoJSON",
    ]
    if transform:
        args += ["-t_srs", "EPSG:4326"]
    args += ["-lco", "RFC7946=YES", "-nln", "features", str(destination), str(source)]
    try:
        ctx.run_gdal(args)
    except TaskCanceledError:
        raise
    except HandlerError as exc:
        raise _CandidateError(f"ogr2ogr 转换为 WGS84 GeoJSON 失败: {exc}") from exc
    if not destination.is_file() or destination.is_symlink():
        raise _CandidateError("ogr2ogr 未生成转换结果文件")
    try:
        return destination.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise _CandidateError(f"读取 ogr2ogr 转换结果失败: {exc}") from exc


def _read_vector_candidate(
    ctx: JobContext, path: Path, index: int
) -> tuple[ParsedVector, list[str]]:
    """读取单个候选矢量文件；不可用时抛出 ``_CandidateError``。"""

    suffix = path.suffix.lower()
    label = path.name
    warnings: list[str] = []
    if suffix == ".shp":
        missing, has_prj = _shapefile_sidecars(path)
        if missing:
            raise _CandidateError(
                "Shapefile 缺少同目录必需 sidecar 文件: "
                + ", ".join(f"{path.stem}{item}" for item in missing)
            )
        if not has_prj:
            warnings.append(
                f"Shapefile {label} 缺少 .prj 坐标系定义，已按 EPSG:4326 处理（建议补充 .prj）"
            )
        text = _convert_with_ogr(ctx, path, index, transform=has_prj)
    elif suffix == ".gpkg":
        text = _convert_with_ogr(ctx, path, index, transform=True)
    else:
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise _CandidateError(f"读取文件失败: {exc}") from exc
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise _CandidateError(f"不是合法的 UTF-8 文本: {exc}") from exc
    try:
        parsed = parse_geojson_text(text, label=label)
    except WhiteModelError as exc:
        raise _CandidateError(str(exc)) from exc
    return parsed, warnings


def load_first_vector(
    ctx: JobContext, candidates: Sequence[Path], warnings: list[str]
) -> tuple[ParsedVector, Path]:
    """按优先级尝试候选文件，返回首个可用的面要素集合；全部失败抛出 ``HandlerError``。"""

    failures: list[str] = []
    for index, path in enumerate(candidates):
        ctx.check_cancelled()
        try:
            parsed, candidate_warnings = _read_vector_candidate(ctx, path, index)
        except TaskCanceledError:
            raise
        except _CandidateError as exc:
            failures.append(f"{path.name}: {exc}")
            continue
        if not parsed.features:
            failures.append(
                f"{path.name}: 未包含可挤出的 Polygon/MultiPolygon 面要素"
                f"（跳过非面要素 {parsed.skipped_non_polygon} 个、无效面几何 "
                f"{parsed.skipped_invalid_geometry} 个）"
            )
            continue
        if len(candidates) > 1:
            ignored = [item.name for item in candidates if item != path]
            warnings.append(
                f"发现 {len(candidates)} 个候选矢量文件，已使用 {path.name}"
                f"（忽略: {', '.join(ignored[:5])}{' 等' if len(ignored) > 5 else ''}）"
            )
        warnings.extend(candidate_warnings)
        return parsed, path
    detail = "；".join(failures[:5])
    raise HandlerError(f"无法读取有效的矢量面输入（已尝试 {len(candidates)} 个候选文件）: {detail}")


# ---------------------------------------------------------------------------
# 输出清理与写盘
# ---------------------------------------------------------------------------


def _remove_previous_outputs(output_dir: Path) -> None:
    """清理上次尝试遗留的 3D Tiles 产物（tiles/、tileset.json、model.glb、task-meta）。"""

    tiles_dir = output_dir / TILES_DIR_NAME
    if tiles_dir.is_symlink():
        raise HandlerError("输出目录内的 tiles 是符号链接，拒绝覆盖")
    if tiles_dir.exists():
        if not tiles_dir.is_dir():
            raise HandlerError("输出目录内的 tiles 不是文件夹，无法覆盖")
        try:
            shutil.rmtree(tiles_dir)
        except OSError as exc:
            raise HandlerError(f"清理旧的 tiles 目录失败: {exc}") from exc
    for name in (TILESET_FILE_NAME, "model.glb", _TASK_META_FILE_NAME):
        target = output_dir / name
        if target.is_symlink():
            raise HandlerError(f"输出目录内的 {name} 是符号链接，拒绝覆盖")
        if target.exists():
            if not target.is_file():
                raise HandlerError(f"输出目录内的 {name} 不是普通文件，无法覆盖")
            try:
                target.unlink()
            except OSError as exc:
                raise HandlerError(f"清理旧的 {name} 失败: {exc}") from exc


def _best_effort_cleanup(output_dir: Path, tb: ToolboxJob) -> None:
    """失败/取消时尽力清理半成品，避免残留瓦片被误认为有效产物。"""

    try:
        _remove_previous_outputs(output_dir)
    except Exception as exc:  # pragma: no cover - 清理失败只记录，不覆盖原始错误
        _LOGGER.warning("toolbox.white_model.cleanup_failed", jobId=tb.job_id, error=str(exc)[:200])


def _write_package_files(output_dir: Path, files: Mapping[str, bytes]) -> None:
    """把内存产物安全写入输出目录（拒绝绝对路径、``..`` 与越界解析）。"""

    root = output_dir.resolve()
    try:
        for relative, data in files.items():
            if "\\" in relative:
                raise HandlerError(f"内部产物路径非法: {relative!r}")
            pure = PurePosixPath(relative)
            if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
                raise HandlerError(f"内部产物路径非法: {relative!r}")
            target = (root / Path(*pure.parts)).resolve()
            if not target.is_relative_to(root) or target == root:
                raise HandlerError(f"内部产物路径越界: {relative!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    except HandlerError:
        raise
    except OSError as exc:
        raise HandlerError(f"写入白模 3D Tiles 产物失败: {exc}") from exc


class ToolboxWhiteModel3DTilesHandler(JobHandler):
    """矢量面按高度字段挤出为白模 3D Tiles 算子（工具箱 v1.9）。"""

    job_type = "toolbox_white_model_3dtiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """执行白模生成并返回 ``finalize_toolbox_job`` 的注册/更新结果。"""

        tb = resolve_toolbox_job(ctx)
        options = parse_white_model_options(tb.tool_params)
        if options.texture_mode == "facade":
            raise HandlerError(
                "当前白模实现不支持 textureMode=facade 立面纹理贴图（仅输出纯色拉伸白模）；"
                "请设置 textureMode=none 后重试"
            )
        if options.draco:
            raise HandlerError(
                "当前白模实现无法编码 Draco 压缩（b3dm 内嵌未压缩 GLB）；"
                "请设置 draco=false 后重试，或生成 3D Tiles 后再执行压缩"
            )

        ctx.report_progress(5)
        roots = expand_toolbox_inputs(ctx, tb)
        candidates = locate_vector_candidates(roots)
        if not candidates:
            raise HandlerError(
                "未在输入路径中找到矢量面文件（仅支持 .gpkg/.geojson/.shp/.json；"
                "目录会递归查找，ZIP 会先安全解包）"
            )
        ctx.report_progress(10)
        _LOGGER.info(
            "toolbox.white_model.inputs_found",
            jobId=tb.job_id,
            fileCount=len(candidates),
            names=[path.name for path in candidates[:10]],
        )

        warnings: list[str] = []
        parsed, source_path = load_first_vector(ctx, candidates, warnings)
        ctx.report_progress(25)

        raw_bbox = vector_bbox(parsed.features)
        if raw_bbox is None:
            raise HandlerError("无法从输入矢量要素中解析有效的 WGS84 经纬度范围")
        origin_lng = (raw_bbox[0] + raw_bbox[2]) / 2.0
        origin_lat = (raw_bbox[1] + raw_bbox[3]) / 2.0
        if not (math.isfinite(origin_lng) and math.isfinite(origin_lat)):
            raise HandlerError("输入矢量范围非法，无法确定白模局部坐标原点")
        ctx.check_cancelled()

        try:
            outcome = build_extrude_features(
                parsed.features,
                height_field=options.height_field,
                base_field=options.base_height_field,
                height_scale=options.height_scale,
                default_height=options.default_height,
                keep_attributes=options.keep_attributes,
            )
        except WhiteModelError as exc:
            raise HandlerError(f"白模高度字段解析失败: {exc}") from exc
        if not outcome.features:
            raise HandlerError("输入矢量中没有可挤出的 Polygon/MultiPolygon 面要素")

        build_warnings: list[str] = []
        if not outcome.height_field_present:
            build_warnings.append(
                f"heightField {options.height_field!r} 未出现在任何要素属性中，"
                f"全部要素按 defaultHeight={options.default_height:g} 处理"
            )
        if options.base_height_field is not None and not outcome.base_field_present:
            build_warnings.append(
                f"baseHeightField {options.base_height_field!r} 未出现在任何要素属性中，"
                "全部要素底面高程按 0 处理"
            )
        if outcome.fallback_height_count:
            build_warnings.append(
                f"{outcome.fallback_height_count} 个要素缺少有效 heightField 数值，"
                f"已按 defaultHeight={options.default_height:g} 处理"
            )
        if outcome.fallback_base_count:
            build_warnings.append(
                f"{outcome.fallback_base_count} 个要素缺少有效 baseHeightField 数值，"
                "已按底面高程 0 处理"
            )
        if parsed.skipped_non_polygon:
            build_warnings.append(f"已跳过 {parsed.skipped_non_polygon} 个非面要素")
        if parsed.skipped_invalid_geometry:
            build_warnings.append(
                f"已跳过 {parsed.skipped_invalid_geometry} 个坐标非法/结构无效的面要素"
            )
        ctx.report_progress(30)

        output_dir = tb.output_dir
        _remove_previous_outputs(output_dir)
        try:
            package = build_white_model_package(
                outcome.features,
                origin_lng=origin_lng,
                origin_lat=origin_lat,
                color=options.color_rgb,
                lod_levels=options.lod_levels,
                keep_attributes=options.keep_attributes,
                cancel_check=ctx.check_cancelled,
            )
            ctx.report_progress(78)
            ctx.check_cancelled()
            _write_package_files(output_dir, package.files)
            ctx.report_progress(85)
            ctx.check_cancelled()
        except TaskCanceledError:
            _best_effort_cleanup(output_dir, tb)
            raise
        except HandlerError:
            _best_effort_cleanup(output_dir, tb)
            raise
        except (ExtrusionError, WhiteModelError) as exc:
            _best_effort_cleanup(output_dir, tb)
            raise HandlerError(f"白模 3D Tiles 生成失败: {exc}") from exc
        except BaseException:
            _best_effort_cleanup(output_dir, tb)
            raise

        all_warnings = list(dict.fromkeys([*warnings, *build_warnings, *package.warnings]))
        if package.skipped_feature_count:
            all_warnings.append(f"{package.skipped_feature_count} 个要素因几何无效/退化未生成白模")
        if package.skipped_polygon_count:
            all_warnings.append(f"{package.skipped_polygon_count} 个面因几何无效/退化未生成白模")
        all_warnings = list(dict.fromkeys(all_warnings))

        bbox = [float(value) for value in package.bbox]
        center_lng = (bbox[0] + bbox[2]) / 2.0
        center_lat = (bbox[1] + bbox[3]) / 2.0
        center_alt = (package.min_elevation + package.max_elevation) / 2.0
        summary: dict[str, Any] = {
            "format": "3dtiles",
            "contentFormat": "b3dm",
            "tilesetPath": TILESET_FILE_NAME,
            "tilesetVersion": "1.0",
            "gltfUpAxis": "Z",
            "featureCount": package.feature_count,
            "tileCount": package.tile_count,
            "contentCount": package.tile_count,
            "triangleCount": package.triangle_count,
            "vertexCount": package.vertex_count,
            "proxyTriangleCount": package.proxy_triangle_count,
            "proxyVertexCount": package.proxy_vertex_count,
            "chunkFeatureCounts": list(package.chunk_feature_counts),
            "heightField": options.height_field,
            "baseHeightField": options.base_height_field,
            "heightScale": options.height_scale,
            "defaultHeight": options.default_height,
            "color": options.color_hex,
            "textureMode": "none",
            "lodLevels": options.lod_levels,
            "achievedLodLevels": package.achieved_lod_levels,
            "keepAttributes": options.keep_attributes,
            "draco": False,
            "bbox": bbox,
            "bboxSrid": 4326,
            "coordinateSystem": {
                "srid": 4326,
                "input": "WGS84",
                "tileset": "3D Tiles 1.0",
                "gltfUpAxis": "Z",
                "transform": "ENU-to-ECEF",
            },
            "origin": {"lng": origin_lng, "lat": origin_lat, "alt": 0.0},
            "heightRange": [package.min_height, package.max_height],
            "baseHeightRange": [package.min_base_height, package.max_base_height],
            "elevationRange": [package.min_elevation, package.max_elevation],
            "geometricError": package.geometric_error,
            "fallbackHeightCount": outcome.fallback_height_count,
            "fallbackBaseCount": outcome.fallback_base_count,
            "skippedNonPolygonCount": parsed.skipped_non_polygon,
            "skippedInvalidGeometryCount": parsed.skipped_invalid_geometry,
            "skippedFeatureCount": package.skipped_feature_count,
            "skippedPolygonCount": package.skipped_polygon_count,
            "sourceFile": source_path.name,
            "inputCandidateCount": len(candidates),
        }
        meta: dict[str, Any] = {
            "modelFormat": "3dtiles",
            "contentFormat": "b3dm",
            "tilesetVersion": "1.0",
            "gltfUpAxis": "Z",
            "featureCount": package.feature_count,
            "triangleCount": package.triangle_count,
            "vertexCount": package.vertex_count,
            "tileCount": package.tile_count,
            "proxyTriangleCount": package.proxy_triangle_count,
            "lodLevels": options.lod_levels,
            "achievedLodLevels": package.achieved_lod_levels,
            "heightField": options.height_field,
            "baseHeightField": options.base_height_field,
            "heightScale": options.height_scale,
            "defaultHeight": options.default_height,
            "color": options.color_hex,
            "keepAttributes": options.keep_attributes,
            "textureMode": "none",
            "draco": False,
            "origin": {"lng": origin_lng, "lat": origin_lat, "alt": 0.0},
            "bbox": bbox,
            "elevationRange": [package.min_elevation, package.max_elevation],
            "sourceFile": source_path.name,
        }
        _LOGGER.info(
            "toolbox.white_model.finished",
            jobId=tb.job_id,
            featureCount=package.feature_count,
            tileCount=package.tile_count,
            triangleCount=package.triangle_count,
            lodLevels=options.lod_levels,
            achievedLodLevels=package.achieved_lod_levels,
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bbox,
            srid=4326,
            center=(center_lng, center_lat, center_alt),
            warnings=all_warnings,
            primary_file=TILESET_FILE_NAME,
            meta=meta,
        )


__all__ = [
    "DEFAULT_COLOR",
    "DEFAULT_HEIGHT",
    "TEXTURE_MODES",
    "ToolboxWhiteModel3DTilesHandler",
    "WhiteModelOptions",
    "locate_vector_candidates",
    "parse_white_model_options",
]
