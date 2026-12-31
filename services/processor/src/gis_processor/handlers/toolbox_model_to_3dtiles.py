"""``toolbox_model_to_3dtiles`` 算子：OBJ/FBX/GLB/glTF/STL/PLY 模型转 3D Tiles。

流程：参数白名单校验 → 定位工作目录/数据集输入中的模型（单文件、目录递归、ZIP
由基座安全解包）→ 解析为三角网格（GLB/glTF/OBJ 复用 ``model_convert_core``；
STL/PLY/FBX 由 ``toolbox_model_io`` 补齐几何提取）→ 按 ``upAxis`` 统一为 glTF
Y-up → 可选 ``simplifyRatio`` 顶点聚类降面 → 写出 ``model.glb`` 与 3D Tiles 1.1
``tileset.json``（``root.transform`` 应用 lng/lat/alt/heading/pitch/roll/scale）
→ 通过 :func:`finalize_toolbox_job` 写 ``task-meta.json``、回写摘要并按需注册
``model_3d`` 数据集。

参数支持与已明确限制（不静默忽略关键参数）：

* ``lng``/``lat``/``alt``/``heading``/``pitch``/``roll``/``scale``/``upAxis``
  全部生效；``lng``/``lat`` 省略时依次回退源数据集中心/范围中心/``(0, 0)``；
* ``simplifyRatio`` 0.05..1.0 生效（纯 Python 顶点聚类近似；未达标时写 warnings）；
* ``textureFormat=webp|ktx2`` 与 ``draco=true`` 当前无编码器，明确中文报错；
* ``textureFormat=original`` 不转换纹理格式，但当前管线仅输出几何 + 材质基色，
  源含贴图时写 warnings（``model.glb`` 不携带贴图）。
"""

from __future__ import annotations

import json
import math
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler, TaskCanceledError
from gis_processor.handlers.model3d import validate_tileset_document
from gis_processor.handlers.model_convert_core import (
    ModelConvertError,
    rotate_up_axis,
    write_glb,
)
from gis_processor.handlers.three_model_core import ThreeModelError
from gis_processor.handlers.toolbox_core import (
    ToolboxJob,
    expand_toolbox_inputs,
    finalize_toolbox_job,
    find_toolbox_files,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_model_io import (
    MODEL_SUFFIX_PRIORITY,
    SimplifyReport,
    build_model_tileset,
    compose_root_transform,
    compute_geodetic_bounds,
    load_model_file,
    simplify_geometry,
    source_has_textures,
)
from gis_processor.handlers.toolbox_params import parse_bool, parse_choice, parse_float
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

TEXTURE_FORMATS: tuple[str, ...] = ("original", "webp", "ktx2")
UP_AXES: tuple[str, ...] = ("y", "z")
TILESET_FILE_NAME = "tileset.json"
MODEL_FILE_NAME = "model.glb"
_TASK_META_FILE_NAME = "task-meta.json"
_TILES_DIR_NAME = "tiles"
_MODEL_PRIORITY = {suffix: index for index, suffix in enumerate(MODEL_SUFFIX_PRIORITY)}
_KNOWN_OUTPUT_NAMES: tuple[str, ...] = (TILESET_FILE_NAME, MODEL_FILE_NAME, _TASK_META_FILE_NAME)


@dataclass(frozen=True, slots=True)
class ModelToTilesOptions:
    """校验后的模型转 3D Tiles 参数（缺省值已填充）。"""

    lng: float | None
    lat: float | None
    alt: float | None
    heading: float
    pitch: float
    roll: float
    scale: float
    up_axis: str
    draco: bool
    texture_format: str
    simplify_ratio: float


def parse_model_to_tiles_options(tool_params: Mapping[str, Any]) -> ModelToTilesOptions:
    """解析并校验模型转 3D Tiles 参数；非法值抛出可读中文 ``HandlerError``。"""

    lng = parse_float(tool_params, "lng", None, minimum=-180.0, maximum=180.0)
    lat = parse_float(tool_params, "lat", None, minimum=-90.0, maximum=90.0)
    if (lng is None) != (lat is None):
        raise HandlerError("lng 与 lat 必须同时提供或同时省略")
    alt = parse_float(tool_params, "alt", None)
    heading = parse_float(tool_params, "heading", 0.0)
    pitch = parse_float(tool_params, "pitch", 0.0)
    roll = parse_float(tool_params, "roll", 0.0)
    scale = parse_float(tool_params, "scale", 1.0, minimum=0.0, exclusive_minimum=True)
    if scale is None:  # pragma: no cover - 默认值非 None，仅用于类型收窄
        raise HandlerError("参数 scale 必须是大于 0 的有限数值")
    up_axis = parse_choice(tool_params, "upAxis", "Y", UP_AXES).upper()
    draco = parse_bool(tool_params, "draco", False)
    texture_format = parse_choice(tool_params, "textureFormat", "original", TEXTURE_FORMATS)
    simplify_ratio = parse_float(tool_params, "simplifyRatio", 1.0, minimum=0.05, maximum=1.0)
    if simplify_ratio is None:  # pragma: no cover
        raise HandlerError("参数 simplifyRatio 必须在 0.05..1.0 之间")
    return ModelToTilesOptions(
        lng=lng,
        lat=lat,
        alt=alt,
        heading=0.0 if heading is None else heading,
        pitch=0.0 if pitch is None else pitch,
        roll=0.0 if roll is None else roll,
        scale=scale,
        up_axis=up_axis,
        draco=draco,
        texture_format=texture_format,
        simplify_ratio=simplify_ratio,
    )


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _valid_bbox(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    numbers: list[float] = []
    for item in value:
        number = _finite(item)
        if number is None:
            return None
        numbers.append(number)
    west, south, east, north = numbers
    if west > east or south > north:
        return None
    if west < -180.0 or east > 180.0 or south < -90.0 or north > 90.0:
        return None
    return (west, south, east, north)


def resolve_model_location(
    tb: ToolboxJob, options: ModelToTilesOptions, warnings: list[str]
) -> tuple[float, float, float, str]:
    """解析模型锚点 (lng, lat, alt) 与来源；缺少 lng/lat 时给出明确回退。"""

    if options.lng is not None and options.lat is not None:
        alt = 0.0 if options.alt is None else float(options.alt)
        return float(options.lng), float(options.lat), alt, "params"
    source = tb.source_dataset
    center_lng = _finite(source.center_lng) if source is not None else None
    center_lat = _finite(source.center_lat) if source is not None else None
    center_alt = _finite(source.center_alt) if source is not None else None
    fallback_alt = center_alt if center_alt is not None else 0.0
    alt = fallback_alt if options.alt is None else float(options.alt)
    if (
        center_lng is not None
        and center_lat is not None
        and -180.0 <= center_lng <= 180.0
        and -90.0 <= center_lat <= 90.0
    ):
        return center_lng, center_lat, alt, "sourceDataset"
    source_bbox = _valid_bbox(source.bbox) if source is not None else None
    if source_bbox is not None:
        lng = (source_bbox[0] + source_bbox[2]) / 2.0
        lat = (source_bbox[1] + source_bbox[3]) / 2.0
        return lng, lat, alt, "sourceDataset"
    default_alt = 0.0 if options.alt is None else float(options.alt)
    warnings.append(
        "未提供 lng/lat，且无法从源数据集解析定位；模型默认放置于经度 0、纬度 0"
        "（可设置 lng/lat 参数指定位置）"
    )
    return 0.0, 0.0, default_alt, "default"


# ---------------------------------------------------------------------------
# 输入定位、输出清理与写盘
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


def locate_model_candidates(roots: Sequence[Path]) -> list[Path]:
    """定位模型候选文件，按扩展名优先级（glb > gltf > obj > fbx > stl > ply）排序。"""

    found = find_toolbox_files(roots, list(MODEL_SUFFIX_PRIORITY))

    def sort_key(path: Path) -> tuple[int, int, str, str]:
        depth = len(path.resolve().relative_to(_root_for(roots, path)).parts)
        return (
            _MODEL_PRIORITY.get(path.suffix.lower(), 99),
            depth,
            path.name.lower(),
            path.as_posix().lower(),
        )

    return sorted(found, key=sort_key)


def _resource_root(roots: Sequence[Path], chosen: Path) -> Path:
    """外部相对资源允许访问的根目录：目录输入取该目录，单文件输入取其所在目录。"""

    resolved = chosen.resolve()
    for root in roots:
        candidate = Path(root).resolve()
        if candidate == resolved:
            return candidate.parent
        if candidate.is_dir() and resolved.is_relative_to(candidate):
            return candidate
    return resolved.parent


def _remove_previous_outputs(output_dir: Path) -> None:
    """清理上次尝试遗留的 3D Tiles 产物（tiles/、tileset.json、model.glb、task-meta）。"""

    tiles_dir = output_dir / _TILES_DIR_NAME
    if tiles_dir.is_symlink():
        raise HandlerError("输出目录内的 tiles 是符号链接，拒绝覆盖")
    if tiles_dir.exists():
        if not tiles_dir.is_dir():
            raise HandlerError("输出目录内的 tiles 不是文件夹，无法覆盖")
        try:
            shutil.rmtree(tiles_dir)
        except OSError as exc:
            raise HandlerError(f"清理旧的 tiles 目录失败: {exc}") from exc
    for name in _KNOWN_OUTPUT_NAMES:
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
    """失败/取消时尽力清理半成品，避免残留产物被误认为有效结果。"""

    try:
        _remove_previous_outputs(output_dir)
    except Exception as exc:  # pragma: no cover - 清理失败只记录，不覆盖原始错误
        _LOGGER.warning(
            "toolbox.model_to_3dtiles.cleanup_failed",
            jobId=tb.job_id,
            error=str(exc)[:200],
        )


def _write_output_files(output_dir: Path, files: Mapping[str, bytes]) -> None:
    """把固定名称的内存产物写入输出目录（拒绝符号链接与越界路径）。"""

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
        raise HandlerError(f"写入模型 3D Tiles 产物失败: {exc}") from exc


class ToolboxModelTo3DTilesHandler(JobHandler):
    """通用三维模型（OBJ/FBX/GLB/glTF/STL/PLY）转 3D Tiles 算子（工具箱 v1.9）。"""

    job_type = "toolbox_model_to_3dtiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """执行模型转换并返回 ``finalize_toolbox_job`` 的注册/更新结果。"""

        tb = resolve_toolbox_job(ctx)
        options = parse_model_to_tiles_options(tb.tool_params)
        if options.draco:
            raise HandlerError(
                "当前模型转 3D Tiles 实现无法编码 Draco 压缩（输出未压缩 model.glb）；"
                "请设置 draco=false 后重试，或生成 3D Tiles 后再执行压缩"
            )
        if options.texture_format in ("webp", "ktx2"):
            raise HandlerError(
                "当前实现不具备纹理转码能力（未接入 WebP/KTX2 编码器），"
                f"不支持 textureFormat={options.texture_format}；"
                "请设置 textureFormat=original 后重试"
            )

        ctx.report_progress(5)
        warnings: list[str] = []
        lng, lat, alt, location_source = resolve_model_location(tb, options, warnings)
        roots = expand_toolbox_inputs(ctx, tb)
        candidates = locate_model_candidates(roots)
        if not candidates:
            raise HandlerError(
                "未在输入路径中找到模型文件（仅支持 .glb/.gltf/.obj/.fbx/.stl/.ply；"
                "目录会递归查找，ZIP 会先安全解包）"
            )
        chosen = candidates[0]
        if len(candidates) > 1:
            ignored = [item.name for item in candidates if item != chosen]
            warnings.append(
                f"发现 {len(candidates)} 个候选模型文件，已使用 {chosen.name}"
                f"（忽略: {', '.join(ignored[:5])}{' 等' if len(ignored) > 5 else ''}）"
            )
        _LOGGER.info(
            "toolbox.model_to_3dtiles.inputs_found",
            jobId=tb.job_id,
            fileCount=len(candidates),
            chosen=chosen.name,
            sourceFormat=chosen.suffix.lower().lstrip("."),
        )
        allowed_root = _resource_root(roots, chosen)
        ctx.report_progress(15)
        ctx.check_cancelled()

        output_dir = tb.output_dir
        _remove_previous_outputs(output_dir)
        model_warnings: list[str] = []
        simplify_report: SimplifyReport | None = None
        textures_present = False
        try:
            geometry = load_model_file(
                chosen,
                allowed_root=allowed_root,
                base_dir=chosen.parent,
                label=chosen.name,
                warnings=model_warnings,
                cancel_check=ctx.check_cancelled,
            )
            geometry.validate()
            original_triangle_count = geometry.triangle_count
            original_vertex_count = geometry.vertex_count
            ctx.report_progress(35)
            ctx.check_cancelled()
            axis_rotated = rotate_up_axis(geometry, source_up=options.up_axis, target_up="Y")
            ctx.report_progress(45)
            ctx.check_cancelled()
            if options.simplify_ratio < 1.0:
                geometry, simplify_report = simplify_geometry(
                    geometry,
                    options.simplify_ratio,
                    cancel_check=ctx.check_cancelled,
                )
                geometry.validate()
                ctx.report_progress(55)
                ctx.check_cancelled()
            textures_present = source_has_textures(chosen)
            transform = compose_root_transform(
                lng,
                lat,
                alt,
                heading=options.heading,
                pitch=options.pitch,
                roll=options.roll,
                scale=options.scale,
            )
            bounds = compute_geodetic_bounds(geometry, transform)
            tileset = build_model_tileset(
                MODEL_FILE_NAME,
                transform=transform,
                bounds=bounds,
                geometric_error=0.0,
            )
            try:
                tileset_summary = validate_tileset_document(tileset)
            except HandlerError as exc:
                raise HandlerError(f"生成的 tileset.json 未通过结构校验: {exc}") from exc
            if tileset_summary.content_uris != (MODEL_FILE_NAME,):
                raise HandlerError("生成的 tileset.json content.uri 与 model.glb 不一致")
            ctx.report_progress(65)
            ctx.check_cancelled()
            glb = write_glb(geometry)
            tileset_bytes = (
                json.dumps(tileset, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
            ).encode("utf-8")
            ctx.report_progress(78)
            ctx.check_cancelled()
            _write_output_files(
                output_dir,
                {TILESET_FILE_NAME: tileset_bytes, MODEL_FILE_NAME: glb},
            )
            ctx.report_progress(85)
            ctx.check_cancelled()
        except TaskCanceledError:
            _best_effort_cleanup(output_dir, tb)
            raise
        except HandlerError:
            _best_effort_cleanup(output_dir, tb)
            raise
        except (ModelConvertError, ThreeModelError) as exc:
            _best_effort_cleanup(output_dir, tb)
            raise HandlerError(f"模型转 3D Tiles 失败: {exc}") from exc
        except BaseException:
            _best_effort_cleanup(output_dir, tb)
            raise

        if textures_present:
            warnings.append(
                "源模型包含纹理/图像引用；当前转换仅输出几何与材质基色（model.glb 不携带贴图），"
                "textureFormat=original 仅表示不做纹理格式转换"
            )
        warnings.extend(model_warnings)
        if simplify_report is not None:
            warnings.extend(simplify_report.warnings)
        warnings = list(dict.fromkeys(warnings))

        bbox = [float(value) for value in bounds.bbox]
        center = (
            float(bounds.center[0]),
            float(bounds.center[1]),
            float(bounds.center[2]),
        )
        anchor = {"lng": lng, "lat": lat, "alt": alt}
        summary: dict[str, Any] = {
            "format": "3dtiles",
            "contentFormat": "glb",
            "tilesetPath": TILESET_FILE_NAME,
            "tilesetVersion": "1.1",
            "modelPath": MODEL_FILE_NAME,
            "gltfUpAxis": "Y",
            "sourceFile": chosen.name,
            "sourceFormat": chosen.suffix.lower().lstrip("."),
            "sourceUpAxis": options.up_axis,
            "upAxis": "Y",
            "axisRotated": axis_rotated,
            "scale": options.scale,
            "heading": options.heading,
            "pitch": options.pitch,
            "roll": options.roll,
            "anchor": anchor,
            "locationSource": location_source,
            "bbox": bbox,
            "bboxSrid": 4326,
            "heightRange": [bounds.min_height, bounds.max_height],
            "geometricError": 0.0,
            "vertexCount": geometry.vertex_count,
            "triangleCount": geometry.triangle_count,
            "meshCount": geometry.mesh_count,
            "primitiveCount": len(geometry.primitives),
            "materialCount": geometry.material_count,
            "originalVertexCount": original_vertex_count,
            "originalTriangleCount": original_triangle_count,
            "targetTriangleCount": (
                simplify_report.target_triangles
                if simplify_report is not None
                else original_triangle_count
            ),
            "simplifyRatio": options.simplify_ratio,
            "simplifyApplied": bool(simplify_report.applied) if simplify_report else False,
            "draco": False,
            "textureFormat": "original",
            "texturesPresent": bool(textures_present),
            "texturesPreserved": False,
            "modelBytes": len(glb),
            "inputCandidateCount": len(candidates),
            "coordinateSystem": {
                "srid": 4326,
                "input": "local-ENU-meters",
                "output": "WGS84",
                "tileset": "3D Tiles 1.1",
                "gltfUpAxis": "Y",
                "rootTransform": "ENU-to-ECEF @ R(heading,pitch,roll) * scale",
            },
            "rotationConvention": {
                "heading": "绕 +Z(Up)，正值从北向东（俯视顺时针）",
                "pitch": "绕 +X(East)，正值北向抬高",
                "roll": "绕 +Y(North)，正值右翼(东)下压",
                "order": "Rz(-heading) @ Rx(pitch) @ Ry(roll)",
            },
        }
        meta: dict[str, Any] = {
            "modelFormat": "3dtiles",
            "contentFormat": "glb",
            "tilesetVersion": "1.1",
            "gltfUpAxis": "Y",
            "sourceFormat": chosen.suffix.lower().lstrip("."),
            "sourceFile": chosen.name,
            "sourceUpAxis": options.up_axis,
            "upAxis": "Y",
            "axisRotated": axis_rotated,
            "scale": options.scale,
            "heading": options.heading,
            "pitch": options.pitch,
            "roll": options.roll,
            "anchor": anchor,
            "locationSource": location_source,
            "bbox": bbox,
            "heightRange": [bounds.min_height, bounds.max_height],
            "vertexCount": geometry.vertex_count,
            "triangleCount": geometry.triangle_count,
            "originalTriangleCount": original_triangle_count,
            "simplifyRatio": options.simplify_ratio,
            "simplifyApplied": bool(simplify_report.applied) if simplify_report else False,
            "draco": False,
            "textureFormat": "original",
            "texturesPresent": bool(textures_present),
            "texturesPreserved": False,
        }
        _LOGGER.info(
            "toolbox.model_to_3dtiles.finished",
            jobId=tb.job_id,
            sourceFormat=summary["sourceFormat"],
            vertexCount=geometry.vertex_count,
            triangleCount=geometry.triangle_count,
            axisRotated=axis_rotated,
            simplifyApplied=summary["simplifyApplied"],
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bounds.bbox,
            srid=4326,
            center=center,
            warnings=warnings,
            primary_file=TILESET_FILE_NAME,
            meta=meta,
        )


__all__ = [
    "MODEL_FILE_NAME",
    "TEXTURE_FORMATS",
    "TILESET_FILE_NAME",
    "ModelToTilesOptions",
    "ToolboxModelTo3DTilesHandler",
    "locate_model_candidates",
    "parse_model_to_tiles_options",
    "resolve_model_location",
]
