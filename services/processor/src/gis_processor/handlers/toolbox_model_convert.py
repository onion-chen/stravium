"""``toolbox_model_convert`` 算子：三维模型格式转换（GLB / glTF / OBJ）。

输入为单个 workspace / dataset 模型（单文件、目录或 ZIP，由基座安全解包），支持
OBJ / FBX / GLB / glTF / STL / PLY；输出写入任务 ``outputDir`` 的单个固定文件
``model.<ext>``（``targetFormat`` = glb / gltf / obj）。

处理流程：用 :func:`toolbox_model_io.load_model_file` 解析为 ``ModelGeometry``
（GLB/glTF/OBJ 复用 ``model_convert_core``，STL/PLY/FBX 复用 ``toolbox_model_io``）
→ 按 ``upAxis``（源模型向上轴，Y/Z，大小写不敏感）把位置与法线旋转到 glTF 标准
Y-up → 按 ``scale``（>0）均匀缩放 → 写出：

- ``glb``：自包含二进制 glTF 2.0（保留三角网格、法线、材质基色）；
- ``gltf``：自包含 JSON，buffer 以 base64 data URI 内嵌（单文件，无外部资源）；
- ``obj``：``v``/``vn``/``f``（保留几何与法线；当前写出不支持 MTL，材质基色丢失）。

明确限制（不静默忽略）：

- ``draco=true``：运行环境未集成 Draco 编码器，解析阶段直接中文报错；
- 贴图/纹理不参与转换：OBJ/FBX/STL/PLY 以及含图像引用的 GLB/glTF 均在
  ``warnings`` 中说明贴图丢失；
- 目标为 OBJ 且输入含非默认材质基色时，在 ``warnings`` 中说明材质基色未写出。

输出目录只允许写 ``tb.output_dir``；结果经 :func:`finalize_toolbox_job` 写
``task-meta.json`` / ``result_json`` 并按需注册 ``model_3d`` 数据集。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler, TaskCanceledError
from gis_processor.handlers.model_convert_core import (
    ModelConvertError,
    ModelGeometry,
    rotate_up_axis,
    scale_geometry,
    write_glb,
    write_gltf,
    write_obj,
)
from gis_processor.handlers.three_model_core import ThreeModelError
from gis_processor.handlers.toolbox_core import (
    expand_toolbox_inputs,
    finalize_toolbox_job,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_model_io import (
    load_model_file,
    source_has_textures,
)
from gis_processor.handlers.toolbox_model_to_3dtiles import locate_model_candidates
from gis_processor.handlers.toolbox_params import parse_bool, parse_choice, parse_float
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

TARGET_FORMATS: tuple[str, ...] = ("glb", "gltf", "obj")
UP_AXES: tuple[str, ...] = ("y", "z")
OUTPUT_UP_AXIS = "Y"
TARGET_FILE_NAMES: dict[str, str] = {
    "glb": "model.glb",
    "gltf": "model.gltf",
    "obj": "model.obj",
}
#: 这些源格式的贴图/材质能力有限，转换时明确提示贴图丢失。
_TEXTURE_LIMITED_SOURCE_FORMATS: frozenset[str] = frozenset({"obj", "fbx", "stl", "ply"})
_TASK_META_NAME = "task-meta.json"


@dataclass(frozen=True, slots=True)
class ModelConvertOptions:
    """校验后的模型格式转换参数（缺省值已填充）。"""

    target_format: str
    up_axis: str
    scale: float
    draco: bool


def parse_model_convert_options(tool_params: Mapping[str, Any]) -> ModelConvertOptions:
    """校验 ``targetFormat`` / ``upAxis`` / ``draco`` / ``scale``。

    兼容 camelCase 与 snake_case、大小写与数值/布尔字符串；``draco=true`` 因当前
    无编码器而在解析阶段直接拒绝，避免生成名不副实的输出。
    """

    if not isinstance(tool_params, Mapping):
        raise HandlerError("任务参数必须是 JSON 对象")
    target_format = parse_choice(tool_params, "targetFormat", "glb", TARGET_FORMATS)
    up_axis = parse_choice(tool_params, "upAxis", "Y", UP_AXES).upper()
    draco = parse_bool(tool_params, "draco", False)
    scale = parse_float(tool_params, "scale", 1.0, minimum=0.0, exclusive_minimum=True)
    if scale is None:  # pragma: no cover - 默认值非 None，仅用于类型收窄
        raise HandlerError("参数 scale 必须是大于 0 的有限数值")
    if draco:
        raise HandlerError(
            "draco=true 当前不可用：运行环境未集成 Draco 压缩编码器，无法输出 "
            "KHR_draco_mesh_compression；请设置 draco=false 后重试"
        )
    return ModelConvertOptions(
        target_format=target_format,
        up_axis=up_axis,
        scale=scale,
        draco=False,
    )


def _resource_root(roots: Sequence[Path], chosen: Path) -> Path:
    """外部相对资源（OBJ/MTL、glTF buffer/贴图）允许访问的根目录。"""

    resolved = chosen.resolve()
    for root in roots:
        candidate = Path(root).resolve()
        if candidate == resolved:
            return candidate.parent
        if candidate.is_dir() and resolved.is_relative_to(candidate):
            return candidate
    return resolved.parent


def _remove_previous_outputs(output_dir: Path) -> None:
    """清理上次尝试遗留的模型产物（固定文件名与 task-meta.json）。"""

    for name in (*TARGET_FILE_NAMES.values(), _TASK_META_NAME):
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


def _best_effort_cleanup(output_dir: Path) -> None:
    """失败/取消时尽力清理半成品，避免残留产物被误认为有效结果。"""

    try:
        _remove_previous_outputs(output_dir)
    except Exception as exc:  # pragma: no cover - 清理失败只记录，不覆盖原始错误
        _LOGGER.warning(
            "toolbox.model_convert.cleanup_failed",
            error=str(exc)[:200],
        )


def _serialize_model(geometry: ModelGeometry, target_format: str) -> tuple[str, bytes]:
    """写出目标格式的单个文件内容，返回 ``(文件名, 字节)``。"""

    if target_format == "glb":
        return TARGET_FILE_NAMES["glb"], write_glb(geometry)
    if target_format == "gltf":
        return TARGET_FILE_NAMES["gltf"], write_gltf(geometry)
    if target_format == "obj":
        return TARGET_FILE_NAMES["obj"], write_obj(geometry)
    raise HandlerError(f"不支持的 targetFormat: {target_format!r}")


def _write_output_file(output_dir: Path, name: str, data: bytes) -> Path:
    """把模型产物写入输出目录固定文件名；拒绝符号链接并校验写入大小。"""

    target = output_dir / name
    if target.is_symlink():
        raise HandlerError(f"输出目录内的 {name} 是符号链接，拒绝覆盖")
    try:
        target.write_bytes(data)
        written = target.stat().st_size
    except OSError as exc:
        raise HandlerError(f"写入模型产物 {name} 失败: {exc}") from exc
    if written != len(data):
        raise HandlerError(f"写入模型产物 {name} 后大小不一致（期望 {len(data)}，实际 {written}）")
    return target


def _has_non_default_material(geometry: ModelGeometry) -> bool:
    """是否存在非默认（非纯白）材质基色，用于 OBJ 写出丢失材质的告警。"""

    default_color = (1.0, 1.0, 1.0, 1.0)
    for primitive in geometry.primitives:
        base_color = tuple(float(value) for value in primitive.material.base_color)
        if len(base_color) != 4 or any(
            abs(base_color[index] - default_color[index]) > 1e-6 for index in range(4)
        ):
            return True
    return False


class ToolboxModelConvertHandler(JobHandler):
    """三维模型格式转换算子（OBJ/FBX/GLB/glTF/STL/PLY → GLB/glTF/OBJ）。"""

    job_type = "toolbox_model_convert"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        ctx.check_cancelled()
        tb = resolve_toolbox_job(ctx)
        options = parse_model_convert_options(tb.tool_params)
        if len(tb.inputs) != 1:
            raise HandlerError(
                "toolbox_model_convert 仅支持单个模型输入（inputPaths 只能包含 1 项，"
                "模型可放在目录或 ZIP 中）"
            )
        ctx.report_progress(5)
        roots = expand_toolbox_inputs(ctx, tb)
        if len(roots) != 1:
            raise HandlerError("toolbox_model_convert 仅支持单个模型输入")
        candidates = locate_model_candidates(roots)
        if not candidates:
            raise HandlerError(
                "未在输入中找到可转换的模型文件（仅支持 .glb/.gltf/.obj/.fbx/.stl/.ply；"
                "目录会递归查找，ZIP 会先安全解包）"
            )
        chosen = candidates[0]
        warnings: list[str] = []
        if len(candidates) > 1:
            ignored = [item.name for item in candidates if item != chosen]
            warnings.append(
                f"发现 {len(candidates)} 个候选模型文件，已使用 {chosen.name}"
                f"（忽略: {', '.join(ignored[:5])}{' 等' if len(ignored) > 5 else ''}）"
            )
        source_format = chosen.suffix.lower().lstrip(".")
        allowed_root = _resource_root(roots, chosen)
        ctx.report_progress(15)
        ctx.check_cancelled()

        output_dir = tb.output_dir
        _remove_previous_outputs(output_dir)
        model_warnings: list[str] = []
        textures_present = False
        material_preserved = options.target_format in ("glb", "gltf")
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
            original_vertex_count = geometry.vertex_count
            original_triangle_count = geometry.triangle_count
            ctx.report_progress(35)
            ctx.check_cancelled()
            axis_rotated = rotate_up_axis(geometry, source_up=options.up_axis, target_up="Y")
            scale_geometry(geometry, options.scale)
            geometry.validate()
            ctx.report_progress(55)
            ctx.check_cancelled()
            output_name, payload = _serialize_model(geometry, options.target_format)
            ctx.report_progress(70)
            ctx.check_cancelled()
            _write_output_file(output_dir, output_name, payload)
            ctx.report_progress(85)
            ctx.check_cancelled()
        except TaskCanceledError:
            _best_effort_cleanup(output_dir)
            raise
        except HandlerError:
            _best_effort_cleanup(output_dir)
            raise
        except (ModelConvertError, ThreeModelError) as exc:
            _best_effort_cleanup(output_dir)
            raise HandlerError(f"模型转换失败: {exc}") from exc
        except BaseException:
            _best_effort_cleanup(output_dir)
            raise

        textures_present = source_has_textures(chosen)
        if textures_present:
            warnings.append(
                f"源模型包含贴图/纹理引用；当前转换仅保留几何、法线与材质基色，"
                f"贴图不会写入输出（{source_format.upper()} 贴图丢失）"
            )
        elif source_format in _TEXTURE_LIMITED_SOURCE_FORMATS:
            warnings.append(
                f"源格式 {source_format.upper()} 的贴图不参与转换（贴图丢失）；"
                "输出仅保留几何、法线与材质基色"
            )
        if options.target_format == "obj" and _has_non_default_material(geometry):
            warnings.append(
                "目标格式 OBJ 仅写出几何与法线，材质基色未写入（当前 OBJ 写出不支持 MTL）"
            )
        warnings.extend(model_warnings)
        dataset_srid = 4326 if tb.source_dataset is None else tb.source_dataset.srid
        warnings = list(dict.fromkeys(warnings))

        summary: dict[str, Any] = {
            "format": options.target_format,
            "targetFormat": options.target_format,
            "modelPath": output_name,
            "modelFile": output_name,
            "sourceFile": chosen.name,
            "sourceFormat": source_format,
            "sourceUpAxis": options.up_axis,
            "upAxis": OUTPUT_UP_AXIS,
            "axisRotated": axis_rotated,
            "scale": options.scale,
            "draco": False,
            "texturesPresent": bool(textures_present),
            "texturesPreserved": False,
            "materialBaseColorPreserved": material_preserved,
            "vertexCount": geometry.vertex_count,
            "triangleCount": geometry.triangle_count,
            "meshCount": geometry.mesh_count,
            "primitiveCount": len(geometry.primitives),
            "materialCount": geometry.material_count,
            "originalVertexCount": original_vertex_count,
            "originalTriangleCount": original_triangle_count,
            "modelBytes": len(payload),
            "inputCandidateCount": len(candidates),
            "georeferenced": False,
            "srid": dataset_srid,
        }
        meta: dict[str, Any] = {
            "modelFormat": options.target_format,
            "sourceFormat": source_format,
            "sourceFile": chosen.name,
            "sourceUpAxis": options.up_axis,
            "upAxis": OUTPUT_UP_AXIS,
            "axisRotated": axis_rotated,
            "scale": options.scale,
            "draco": False,
            "texturesPresent": bool(textures_present),
            "texturesPreserved": False,
            "materialBaseColorPreserved": material_preserved,
            "vertexCount": geometry.vertex_count,
            "triangleCount": geometry.triangle_count,
            "originalTriangleCount": original_triangle_count,
        }
        _LOGGER.info(
            "toolbox.model_convert.finished",
            jobId=tb.job_id,
            sourceFormat=source_format,
            targetFormat=options.target_format,
            vertexCount=geometry.vertex_count,
            triangleCount=geometry.triangle_count,
            axisRotated=axis_rotated,
            scale=options.scale,
            modelBytes=len(payload),
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            srid=dataset_srid,
            warnings=warnings,
            primary_file=output_name,
            meta=meta,
        )


__all__ = [
    "OUTPUT_UP_AXIS",
    "TARGET_FILE_NAMES",
    "TARGET_FORMATS",
    "UP_AXES",
    "ModelConvertOptions",
    "ToolboxModelConvertHandler",
    "parse_model_convert_options",
]
