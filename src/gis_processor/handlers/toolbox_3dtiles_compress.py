"""``toolbox_3dtiles_compress`` 算子：3D Tiles 几何/纹理压缩与可选 1.1 升级。

输入为单个 workspace / dataset 3D Tiles 包（目录、``tileset.json`` 或 ZIP），输出
写入任务 ``outputDir``（根 ``tileset.json`` + 资源），并在完成后**只**
:func:`finalize_toolbox_job` 一次。

参数：

- ``draco``（默认 ``true``）：是否做 Draco 几何压缩；
- ``textureFormat``：``webp``（默认）/ ``original`` / ``ktx2``；
- ``upgradeTo11``（默认 ``false``）：压缩前是否先把输入升级到 3D Tiles 1.1。

压缩路径（复用 ``toolbox_3dtiles_process`` 已验证的实现）：

- ``textureFormat=original``：要求 ``draco=true``；调用 3d-tiles-tools ``pipeline``
  的 ``optimizeGlb/optimizeB3dm/optimizeI3dm``（gltf-pipeline Draco）。若输入仍为
  1.0/``content.url`` 风格，会先升级到 scratch 中间目录再压缩；
- ``textureFormat=webp``：调用仓库自有 ``tiles_tools.mjs compress``（@gltf-transform
  做 Draco（可选）+ WebP 纹理转换，写入 ``EXT_texture_webp``）；仅作用于 ``.glb``
  瓦片内容，其它内容原样保留并写 warning；
- ``textureFormat=ktx2``：当前无 KTX2 编码器/CLI，解析阶段直接中文报错；
- ``draco=false`` 且 ``textureFormat=original``：没有任何可执行压缩，解析阶段报错；
- ``upgradeTo11=true``：先对输入执行 ``upgrade --targetVersion 1.1`` 到任务
  scratch 目录（Node 3d-tiles-tools 优先；Node 不可用时回退 Python
  ``toolbox_3dtiles_core.upgrade_package``），再对升级结果执行压缩。这样旧
  ``b3dm/i3dm/pnts`` 内容可被转换为 GLB 后由 WebP 路径处理。升级结果只作为中间
  产物，不单独 finalize，也不写入 ``tb.output_dir``。

限制与错误：

- 压缩没有 Python 兜底：Node 24 工具链不可用时明确抛出中文错误；Node 可执行但
  命令失败（非零退出/日志 ERROR）直接报错，不静默回退；
- 输出经 ``inspect_tileset_output`` 校验、输出文件数/总字节上限检查，并换算
  WGS84 bbox 写回结果；``srid=4326``、``primary_file="tileset.json"``。

进度：8（展开输入后）→ 20/30（输入暂存/前置升级后）→ 55（压缩后）→ 75（输出
校验）→ 85（统计完成），收尾由 ``finalize_toolbox_job`` 负责。
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import (
    GdalTimeoutError,
    HandlerError,
    JobContext,
    JobHandler,
    TaskCanceledError,
)
from gis_processor.handlers.model3d import validate_tileset_document
from gis_processor.handlers.toolbox_3dtiles_core import (
    TILESET_NAME,
    inspect_tileset_output,
    load_tileset_payload,
    resolve_package_source,
    upgrade_package,
)
from gis_processor.handlers.toolbox_3dtiles_process import (
    ProcessParams,
    Toolbox3DTilesProcessHandler,
    _asset_version,
    _check_output_limits,
    _empty_existing_dir,
    _require_tileset_json,
    _root_geometric_error,
    _run_cli,
    _tail,
)
from gis_processor.handlers.toolbox_core import (
    expand_toolbox_inputs,
    finalize_toolbox_job,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_node import ToolboxNodeUnavailableError
from gis_processor.handlers.toolbox_params import parse_bool, parse_choice
from gis_processor.handlers.toolbox_tiles_common import copy_package_tree
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

TEXTURE_FORMATS: tuple[str, ...] = ("original", "webp", "ktx2")
_WGS84_SRID = 4326


@dataclass(frozen=True, slots=True)
class CompressOptions:
    """校验后的 ``toolbox_3dtiles_compress`` 参数。"""

    draco: bool
    texture_format: str
    upgrade_to11: bool


def parse_compress_params(tool_params: Mapping[str, Any]) -> CompressOptions:
    """校验 ``draco`` / ``textureFormat`` / ``upgradeTo11``，并提前拒绝不可执行组合。"""

    if not isinstance(tool_params, Mapping):
        raise HandlerError("任务参数必须是 JSON 对象")
    draco = parse_bool(tool_params, "draco", True)
    texture_format = parse_choice(tool_params, "textureFormat", "webp", TEXTURE_FORMATS)
    upgrade_to11 = parse_bool(tool_params, "upgradeTo11", False)
    if texture_format == "ktx2":
        raise HandlerError(
            "toolbox_3dtiles_compress 的 textureFormat=ktx2 当前不可用：3d-tiles-tools 0.5.4 "
            "未提供 KTX2 纹理压缩 CLI，仓库也未集成 Basis 编码器；"
            "请改用 textureFormat=webp 或 original"
        )
    if not draco and texture_format == "original":
        raise HandlerError(
            "textureFormat=original 且 draco=false 时没有任何可执行压缩："
            "请设置 draco=true，或改用 textureFormat=webp"
        )
    return CompressOptions(
        draco=draco,
        texture_format=texture_format,
        upgrade_to11=upgrade_to11,
    )


def _adapt_compression_warning(message: str) -> str:
    """把旧 ``action=upgrade_1_1`` 提示改写为新算子的 ``upgradeTo11=true`` 提示。"""

    return message.replace(
        "（如需压缩请先执行 action=upgrade_1_1）",
        "（如需压缩请设置 upgradeTo11=true 后重新执行）",
    )


def _stage_canonical_input(
    ctx: JobContext,
    package_root: Path,
    entry: Path,
    *,
    max_files: int,
    max_bytes: int,
) -> tuple[Path, Path]:
    """入口文件不叫 tileset.json 时，先复制到 scratch 并规范命名（保持相对布局）。"""

    stage_dir = ctx.scratch_dir / "compress_stage"
    _empty_existing_dir(stage_dir)
    try:
        copy_package_tree(
            package_root,
            stage_dir,
            exclude=[entry],
            max_files=max_files,
            max_bytes=max_bytes,
            label="compress 输入暂存",
        )
        shutil.copyfile(entry, stage_dir / TILESET_NAME)
    except OSError as exc:
        raise HandlerError(f"暂存 compress 输入失败: {exc}") from exc
    return stage_dir, stage_dir / TILESET_NAME


def _upgrade_to_1_1(
    ctx: JobContext,
    package_root: Path,
    entry: Path,
    upgrade_dir: Path,
    *,
    max_files: int,
    max_bytes: int,
    warnings: list[str],
) -> str:
    """把输入升级到 1.1 到 ``upgrade_dir``；Node 优先，Node 不可用时 Python 兜底。"""

    input_arg = str(package_root if entry.name == TILESET_NAME else entry)
    tool_used: str
    try:
        _run_cli(
            ctx,
            "upgrade（upgradeTo11 前置升级）",
            [
                "upgrade",
                "-i",
                input_arg,
                "-o",
                str(upgrade_dir),
                "-f",
                "--targetVersion",
                "1.1",
            ],
        )
        _require_tileset_json(upgrade_dir, action="upgradeTo11 前置升级")
        tool_used = "3d-tiles-tools upgrade --targetVersion 1.1"
    except ToolboxNodeUnavailableError as exc:
        warnings.append(
            "3d-tiles-tools 不可用（"
            f"{_tail(str(exc), 220)}），upgradeTo11 前置升级已改用 Python 基础 1.1 升级实现"
        )
        try:
            result = upgrade_package(
                package_root if entry.name == TILESET_NAME else entry,
                upgrade_dir,
                max_files=max_files,
                max_bytes=max_bytes,
            )
        except HandlerError as exc:
            raise HandlerError(f"Python 基础 1.1 升级失败: {exc}") from exc
        warnings.extend(result.warnings)
        tool_used = "python-fallback"
    ctx.check_cancelled()
    try:
        payload, _extent, ext_warnings = inspect_tileset_output(upgrade_dir)
    except HandlerError as exc:
        raise HandlerError(f"upgradeTo11 前置升级结果校验失败: {exc}") from exc
    warnings.extend(ext_warnings)
    version = _asset_version(payload)
    if version != "1.1":
        raise HandlerError(
            f"upgradeTo11=true 要求前置升级结果为 asset.version=1.1，实际为 {version!r}；已中止压缩"
        )
    warnings.append(
        f"已按 upgradeTo11=true 先将输入升级到 1.1（工具: {tool_used}），再对升级结果执行压缩"
    )
    return tool_used


class Toolbox3DTilesCompressHandler(JobHandler):
    """3D Tiles 压缩优化算子（Draco / WebP，可选先升级到 1.1）。"""

    job_type = "toolbox_3dtiles_compress"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        ctx.check_cancelled()
        tb = resolve_toolbox_job(ctx)
        options = parse_compress_params(tb.tool_params)
        if len(tb.inputs) != 1:
            raise HandlerError(
                "toolbox_3dtiles_compress 仅支持单个 3D Tiles 输入包（inputPaths 只能包含 1 项）；"
                "多个包请先执行 toolbox_3dtiles_merge 合并"
            )
        ctx.report_progress(8)
        roots = expand_toolbox_inputs(ctx, tb)
        if len(roots) != 1:
            raise HandlerError("toolbox_3dtiles_compress 仅支持单个 3D Tiles 输入包")
        source = Path(roots[0])
        package_root, entry = resolve_package_source(source)
        try:
            input_payload = load_tileset_payload(entry)
            validate_tileset_document(input_payload)
        except HandlerError as exc:
            raise HandlerError(f"输入 tileset 校验失败: {exc}") from exc
        input_version = _asset_version(input_payload)
        ctx.check_cancelled()

        output_dir: Path = tb.output_dir
        max_files = int(ctx.settings.toolbox_max_output_files)
        max_bytes = int(ctx.settings.toolbox_max_output_bytes)
        warnings: list[str] = []
        upgrade_tool: str | None = None
        work_input = package_root
        work_entry = entry

        if options.upgrade_to11:
            upgrade_dir = ctx.scratch_dir / "compress_upgrade_to_11"
            _empty_existing_dir(upgrade_dir)
            upgrade_tool = _upgrade_to_1_1(
                ctx,
                package_root,
                entry,
                upgrade_dir,
                max_files=max_files,
                max_bytes=max_bytes,
                warnings=warnings,
            )
            work_input, work_entry = upgrade_dir, upgrade_dir / TILESET_NAME
            ctx.report_progress(30)
        elif entry.name != TILESET_NAME:
            work_input, work_entry = _stage_canonical_input(
                ctx,
                package_root,
                entry,
                max_files=max_files,
                max_bytes=max_bytes,
            )
            ctx.report_progress(20)
        else:
            ctx.report_progress(20)

        # 复用旧算子的两条压缩实现（入参/输出目录均显式传入，升级中间产物在 scratch）。
        legacy = Toolbox3DTilesProcessHandler()
        process_params = ProcessParams(
            action="compress",
            draco=options.draco,
            texture_format=options.texture_format,
            geometric_error=None,
        )
        compression_warnings: list[str] = []
        try:
            if options.texture_format == "original":
                summary_extra = legacy._compress_with_gltf_pipeline(
                    ctx,
                    process_params,
                    work_input,
                    work_entry,
                    output_dir,
                    compression_warnings,
                )
            else:
                try:
                    summary_extra = legacy._compress_with_gltf_transform(
                        ctx, process_params, work_input, output_dir, compression_warnings
                    )
                except HandlerError as exc:
                    if "未发现可压缩的 GLB 瓦片内容" in str(exc):
                        raise HandlerError(
                            "未发现可压缩的 GLB 瓦片内容：textureFormat=webp 的压缩仅作用于 "
                            ".glb 内容（.b3dm/.i3dm/.pnts 需先转换为 GLB）；"
                            "旧格式包请设置 upgradeTo11=true 后重试"
                        ) from exc
                    raise
        except ToolboxNodeUnavailableError as exc:
            raise HandlerError(
                "3D Tiles 压缩需要 Node 24 工具链（3d-tiles-tools / @gltf-transform），"
                f"但当前不可用: {_tail(str(exc), 300)}"
            ) from exc
        except (TaskCanceledError, GdalTimeoutError):
            raise
        ctx.check_cancelled()
        warnings.extend(_adapt_compression_warning(item) for item in compression_warnings)
        ctx.report_progress(55)

        _require_tileset_json(output_dir, action="compress")
        payload, extent, ext_warnings = inspect_tileset_output(output_dir)
        warnings.extend(ext_warnings)
        summary_tiles = validate_tileset_document(payload)
        file_count, total_bytes = _check_output_limits(ctx, output_dir)
        ctx.report_progress(75)
        bbox = extent.bbox if extent is not None else None
        if bbox is None:
            warnings.append("无法从输出 root.boundingVolume 解析 WGS84 包围盒，本次不回写 bbox")

        auto_pre_upgraded = bool(summary_extra.get("preUpgraded"))
        pre_upgraded = options.upgrade_to11 or auto_pre_upgraded
        if upgrade_tool is None and auto_pre_upgraded:
            upgrade_tool = "3d-tiles-tools upgrade --targetVersion 1.1（自动前置）"
        summary: dict[str, Any] = {
            "action": "compress",
            "inputCount": 1,
            "inputNames": [source.name],
            "inputAssetVersion": input_version,
            "assetVersion": summary_tiles.asset_version or _asset_version(payload),
            "geometricError": _root_geometric_error(payload),
            "draco": options.draco,
            "textureFormat": options.texture_format,
            "upgradeTo11": options.upgrade_to11,
            "preUpgraded": pre_upgraded,
            "autoPreUpgraded": auto_pre_upgraded,
            "upgradeTool": upgrade_tool,
            "tileCount": summary_tiles.tile_count,
            "bbox": list(bbox) if bbox is not None else None,
            "output": {
                "fileCount": file_count,
                "totalBytes": total_bytes,
                "tileCount": summary_tiles.tile_count,
            },
            **summary_extra,
        }
        # summary_extra 里的 preUpgraded 仅表示旧实现自动前置升级；这里统一为总口径。
        summary["preUpgraded"] = pre_upgraded
        summary["upgradeTool"] = upgrade_tool
        _LOGGER.info(
            "toolbox.3dtiles_compress.completed",
            jobId=tb.job_id,
            textureFormat=options.texture_format,
            draco=options.draco,
            upgradeTo11=options.upgrade_to11,
            preUpgraded=pre_upgraded,
            tileCount=summary_tiles.tile_count,
            fileCount=file_count,
            totalBytes=total_bytes,
        )
        ctx.report_progress(85)
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bbox,
            srid=_WGS84_SRID,
            warnings=list(dict.fromkeys(warnings)),
            primary_file=TILESET_NAME,
        )


__all__ = [
    "TEXTURE_FORMATS",
    "CompressOptions",
    "Toolbox3DTilesCompressHandler",
    "parse_compress_params",
]
