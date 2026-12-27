"""``toolbox_3dtiles_process``：3D Tiles 合并（merge）、二次压缩（compress）与 1.1 升级。

支持 action
===========

- ``merge``（可多输入，按 ``inputPaths`` 顺序）：
  - 首选 3d-tiles-tools ``merge``（Node 24）：输入先完整复制到任务 scratch 下唯一的
    ``input_000/…`` 目录（避免同名输入冲突、兼容任意入口文件名），输出由工具写出
    ``tileset.json``（以外部 tileset 引用各输入，根 ``refine=ADD``，asset.version 通常
    提升为 1.1）。本算子随后校验收敛后的根包围体（box → WGS84 bbox）。
  - Node 不可用（``ToolboxNodeUnavailableError``，未安装/缺模块/找不到脚本）时回退到
    Python 基础实现 ``toolbox_3dtiles_core.merge_packages``：每个输入包复制到
    ``input_XXX/`` 并内联其根 tile 树（URI 前缀化、保留 ``transform``），合并根为
    ``ADD`` 容器节点、region 取各输入 bbox 与高度范围的并集。Node 可执行但命令失败
    （非零退出或日志报错）时不回退，直接抛出带工具输出尾部的清晰中文错误。
- ``upgrade_1_1``（单输入）：首选 3d-tiles-tools ``upgrade --targetVersion 1.1``
  （转换 ``url``→``uri``、移除已入核心的扩展声明、把 PNTS/B3DM/I3DM 升级为 glTF 等）；
  Node 不可用时回退 Python 基础升级（仅改 ``asset.version=1.1``、``content.url``→
  ``content.uri``、去除 ``3DTILES_content_gltf``/``3DTILES_implicit_tiling`` 声明；
  不转换旧 b3dm/i3dm/pnts 与嵌套外部 tileset，并在 warnings 中明确说明）。
- ``compress``（单输入，仅 Node）：
  - ``textureFormat=original``：要求 ``draco=true``，用 3d-tiles-tools ``pipeline`` 的
    ``optimizeGlb``/``optimizeB3dm``/``optimizeI3dm`` 内容阶段调用 gltf-pipeline 做
    Draco 压缩（``KHR_draco_mesh_compression``）；若输入仍是 1.0/``content.url`` 风格，
    先用 ``upgrade --targetVersion 1.1`` 升级到 scratch 中间目录再压缩（输出
    asset.version=1.1，并在 warnings 说明）。
  - ``textureFormat=webp``：调用自有 ``tiles_tools.mjs compress``，对包内 **GLB** 瓦片
    内容用 @gltf-transform（3d-tiles-tools 自带依赖）做 Draco（可选）与 WebP 纹理转换
    （写入 ``EXT_texture_webp``）；当前仅支持 ``.glb`` 内容，``.b3dm/.i3dm/.pnts/.gltf``
    原样保留并记 warning，若没有任何 GLB 则明确报错（可先 upgrade_1_1）。
  - ``textureFormat=ktx2``：当前 3d-tiles-tools 0.5.4 不提供 KTX2 纹理压缩 CLI，直接
    抛出中文错误，不静默忽略。
  - Node 工具不可用时 ``compress`` 没有 Python 兜底，直接报错说明需要 Node 24 工具链。
  - 说明：3d-tiles-tools 0.5.4 CLI 没有独立的 ``compress`` 子命令；本算子映射到其
    实际提供的 ``pipeline``（gltf-pipeline Draco）与仓库自有 ``tiles_tools.mjs``
    （gltf-transform Draco/WebP）。``geometricError``（可选，>0）在输出后覆盖根
    ``geometricError``（存在顶层字段时同步）。
- 公共：所有 Node 调用经 ``run_toolbox_node_entry`` / ``run_toolbox_node`` 独立子进程
  执行（超时强杀、取消强杀由基座负责）。3d-tiles-tools 0.5.4 CLI 在失败时可能仍以
  退出码 0 结束，因此额外检查输出日志中的 ``ERROR`` 行与输出 ``tileset.json`` 是否
  存在/合法，二者任一异常均抛出中文错误。

输入与产物
==========

- 输入来自 ``expand_toolbox_inputs``（``.zip`` 已安全解包为目录）：目录按最浅层唯一
  ``tileset.json`` 定位包根；``.json`` 入口视为 tileset 文件；单个输入包可为多文件
  列表（``inputPaths`` 可多个）；`inputMode=dataset` 时按基座物化的输入处理。
- 输出目录根为 ``tileset.json`` + 原相对布局资源；``primary_file="tileset.json"``，
  ``srid=4326``，bbox 由输出根包围体换算 WGS84。summary 记录 action、tool（node 或
  python-fallback）、输入数量、输出 assetVersion/geometricError/tileCount/fileCount/
  totalBytes/bounds 及各 action 专属统计。
- 进度：8（解析后）→ 25（输入暂存/准备后）→ 55（Node/回退处理完成）→ 75（输出校验
  后）→ 85（统计完成）。
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import (
    GdalCommandError,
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
    merge_packages,
    parse_geometric_error,
    resolve_package_source,
    upgrade_package,
)
from gis_processor.handlers.toolbox_core import (
    expand_toolbox_inputs,
    finalize_toolbox_job,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_node import (
    ToolboxNodeUnavailableError,
    run_toolbox_node,
    run_toolbox_node_entry,
)
from gis_processor.handlers.toolbox_tiles_common import (
    copy_package_tree,
    is_missing_param,
    lookup_param,
    tree_stats,
    write_json_file,
)
from gis_processor.logging_setup import get_logger

_LOGGER = get_logger(__name__)

_WGS84_SRID = 4326
_CLI_ENTRY = "3d-tiles-tools/build/src/cli.mjs"
_TILES_SCRIPT = "tiles_tools.mjs"
_ACTIONS = ("merge", "compress", "upgrade_1_1")
_TEXTURE_FORMATS = ("original", "webp", "ktx2")
_DRACO_COMPRESSION_LEVEL = 7
_NODE_ERROR_RE = re.compile(r"^\s*(?:\[[^\]]*\]\s*)?ERROR\b", re.MULTILINE)
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_RESULT_PREFIX = "TILES_TOOLS_RESULT "
_ERROR_PREFIX = "TILES_TOOLS_ERROR "
_ERROR_TAIL_CHARS = 900


@dataclass(frozen=True, slots=True)
class ProcessParams:
    """``toolbox_3dtiles_process`` 的已校验参数。"""

    action: str
    draco: bool
    texture_format: str
    geometric_error: float | None


def _parse_bool(raw: Any, *, label: str, default: bool) -> bool:
    """兼容 bool、0/1 与 true/false/yes/no/on/off 字符串（空值取默认）。"""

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
    raise HandlerError(f"{label} 必须是布尔值 true/false，收到 {raw!r}")


def parse_process_params(params: Mapping[str, Any]) -> ProcessParams:
    """校验 ``action`` / ``draco`` / ``textureFormat`` / ``geometricError``。"""

    if not isinstance(params, Mapping):
        raise HandlerError("任务参数必须是 JSON 对象")
    raw_action = lookup_param(params, "action")
    if is_missing_param(raw_action):
        raw_action = "compress"
    if not isinstance(raw_action, str) or raw_action.strip().lower() not in _ACTIONS:
        raise HandlerError(f"action 仅支持 merge / compress / upgrade_1_1，收到 {raw_action!r}")
    action = raw_action.strip().lower()

    draco = _parse_bool(lookup_param(params, "draco"), label="draco", default=True)
    raw_texture = lookup_param(params, "textureFormat")
    if is_missing_param(raw_texture):
        raw_texture = "webp"
    if not isinstance(raw_texture, str) or raw_texture.strip().lower() not in _TEXTURE_FORMATS:
        raise HandlerError(f"textureFormat 仅支持 original / webp / ktx2，收到 {raw_texture!r}")
    texture_format = raw_texture.strip().lower()
    geometric_error = parse_geometric_error(params)
    return ProcessParams(
        action=action,
        draco=draco,
        texture_format=texture_format,
        geometric_error=geometric_error,
    )


# ---------------------------------------------------------------------------
# Node 调用与输出校验辅助
# ---------------------------------------------------------------------------


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def _tail(text: str, limit: int = _ERROR_TAIL_CHARS) -> str:
    collapsed = " ".join(_strip_ansi(text).split())
    if len(collapsed) <= limit:
        return collapsed
    return "…" + collapsed[-limit:]


def _run_cli(ctx: JobContext, action: str, args: list[str]) -> Any:
    """执行 3d-tiles-tools CLI；识别退出码 0 但日志报错的伪成功。"""

    command = [*args, "--logLevel", "error"]
    try:
        result = run_toolbox_node_entry(ctx, _CLI_ENTRY, command)
    except ToolboxNodeUnavailableError:
        raise
    except (TaskCanceledError, GdalTimeoutError):
        raise
    except GdalCommandError as exc:
        raise HandlerError(f"3d-tiles-tools {action} 执行失败: {_tail(str(exc))}") from exc
    combined = _strip_ansi(f"{result.stdout or ''}\n{result.stderr or ''}")
    if _NODE_ERROR_RE.search(combined):
        raise HandlerError(
            f"3d-tiles-tools {action} 执行失败（CLI 输出错误日志）: {_tail(combined)}"
        )
    return result


def _require_tileset_json(output_dir: Path, *, action: str) -> None:
    entry = output_dir / TILESET_NAME
    if not entry.is_file() or entry.is_symlink():
        raise HandlerError(
            f"3d-tiles-tools {action} 未生成 tileset.json，输出不完整: {output_dir.name}"
        )


def _check_output_limits(ctx: JobContext, output_dir: Path) -> tuple[int, int]:
    file_count, total_bytes = tree_stats(output_dir, label="3D Tiles 处理输出")
    max_files = int(ctx.settings.toolbox_max_output_files)
    max_bytes = int(ctx.settings.toolbox_max_output_bytes)
    if file_count > max_files:
        raise HandlerError(f"输出文件数 {file_count} 超过上限 {max_files}")
    if total_bytes > max_bytes:
        raise HandlerError(f"输出总大小 {total_bytes} 字节超过上限 {max_bytes}")
    return file_count, total_bytes


def _asset_version(payload: Mapping[str, Any]) -> str | None:
    asset = payload.get("asset")
    if isinstance(asset, Mapping):
        version = asset.get("version")
        if isinstance(version, str) and version.strip():
            return version.strip()
    return None


def _root_geometric_error(payload: Mapping[str, Any]) -> float | None:
    root = payload.get("root")
    if isinstance(root, Mapping):
        value = root.get("geometricError")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def _uses_legacy_content(payload: Mapping[str, Any]) -> bool:
    """tileset 是否为 1.0/``content.url`` 风格（3d-tiles-tools pipeline 需 1.1 uri）。"""

    asset = payload.get("asset")
    version = ""
    if isinstance(asset, Mapping) and isinstance(asset.get("version"), str):
        version = asset["version"].strip()
    if version != "1.1":
        return True
    stack: list[Any] = [payload.get("root")]
    while stack:
        tile = stack.pop()
        if not isinstance(tile, Mapping):
            continue
        content = tile.get("content")
        if isinstance(content, Mapping) and "url" in content:
            return True
        children = tile.get("children")
        if isinstance(children, list):
            stack.extend(children)
    return False


def _empty_existing_dir(path: Path) -> None:
    """清空一个已存在的任务内部目录（仅用于 scratch 中间产物）。"""

    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _is_inside(path: Path, parent: Path) -> bool:
    try:
        return path.resolve().is_relative_to(parent.resolve())
    except (OSError, ValueError):  # pragma: no cover - Windows 跨盘符
        return False


# ---------------------------------------------------------------------------
# 算子
# ---------------------------------------------------------------------------


class Toolbox3DTilesProcessHandler(JobHandler):
    """3D Tiles 合并 / 二次压缩（Draco、WebP）/ 升级 1.1。"""

    job_type = "toolbox_3dtiles_process"

    def run(self, ctx: JobContext) -> Any:
        ctx.check_cancelled()
        tb = resolve_toolbox_job(ctx)
        params = parse_process_params(tb.tool_params)
        roots = expand_toolbox_inputs(ctx, tb)
        if not roots:
            raise HandlerError("toolbox_3dtiles_process 没有可处理的输入")
        ctx.report_progress(8)
        if params.action == "merge":
            return self._run_merge(ctx, tb, params, roots)
        if params.action == "compress":
            return self._run_compress(ctx, tb, params, roots)
        return self._run_upgrade(ctx, tb, params, roots)

    # ---- merge -----------------------------------------------------------

    def _run_merge(self, ctx: JobContext, tb: Any, params: ProcessParams, roots: list[Path]) -> Any:
        output_dir: Path = tb.output_dir
        max_files = int(ctx.settings.toolbox_max_output_files)
        max_bytes = int(ctx.settings.toolbox_max_output_bytes)
        warnings: list[str] = []
        sources = [Path(item) for item in roots]

        # 预校验输入并确定包根/入口（失败给出清晰中文路径）。
        resolved: list[tuple[Path, Path]] = []
        for index, source in enumerate(sources):
            try:
                resolved.append(resolve_package_source(source))
            except HandlerError as exc:
                raise HandlerError(f"第 {index + 1} 个输入无法识别为 3D Tiles 包: {exc}") from exc
        ctx.check_cancelled()

        tool_used = "python-fallback"
        summary_extra: dict[str, Any] = {}
        result_warnings: list[str] = []
        python_result = None
        try:
            # Node merge 按输入目录名写出子目录；统一复制成唯一的 input_XXX 名称。
            stage_root = ctx.scratch_dir / "merge_inputs"
            _empty_existing_dir(stage_root)
            staged: list[Path] = []
            for index, (package_root, entry) in enumerate(resolved):
                target = stage_root / f"input_{index:03d}"
                exclude = [entry] if entry.name != TILESET_NAME else []
                try:
                    copy_package_tree(
                        package_root,
                        target,
                        exclude=exclude,
                        max_files=max_files,
                        max_bytes=max_bytes,
                        label=f"merge 输入 #{index + 1}",
                    )
                except HandlerError as exc:
                    raise HandlerError(f"暂存第 {index + 1} 个输入 3D Tiles 包失败: {exc}") from exc
                if entry.name != TILESET_NAME:
                    # 入口文件不是 tileset.json 时，暂存目录统一命名为 tileset.json 供 Node 识别。
                    shutil.copyfile(entry, target / TILESET_NAME)
                staged.append(target)
            ctx.check_cancelled()
            ctx.report_progress(25)
            args = ["merge"]
            for item in staged:
                args += ["-i", str(item)]
            args += ["-o", str(output_dir), "-f"]
            _run_cli(ctx, "merge", args)
            ctx.check_cancelled()
            _require_tileset_json(output_dir, action="merge")
            tool_used = "3d-tiles-tools merge"
        except ToolboxNodeUnavailableError as exc:
            warnings.append(
                "3d-tiles-tools 不可用（"
                f"{_tail(str(exc), 220)}），已改用 Python 基础合并实现（内联各输入根 tile 树）"
            )
            try:
                python_result = merge_packages(
                    sources,
                    output_dir,
                    max_files=max_files,
                    max_bytes=max_bytes,
                    geometric_error=params.geometric_error,
                )
            except HandlerError as exc:
                raise HandlerError(f"Python 基础合并失败: {exc}") from exc
            ctx.check_cancelled()
            ctx.report_progress(55)
            payload, extent, ext_warnings = inspect_tileset_output(output_dir)
            result_warnings.extend(python_result.warnings)
            summary_extra = {
                "childCount": python_result.child_count,
                "outputAssetVersion": python_result.asset_version,
                "extensionsUsed": python_result.extensions_used,
                "extensionsRequired": python_result.extensions_required,
                "fallback": "merge_packages（内联根 tile 树，URI 前缀 input_XXX/）",
            }
        else:
            ctx.report_progress(55)
            payload, extent, ext_warnings = inspect_tileset_output(
                output_dir, geometric_error=params.geometric_error
            )
        ctx.check_cancelled()

        warnings.extend(result_warnings)
        warnings.extend(ext_warnings)
        summary_tiles = validate_tileset_document(payload)
        file_count, total_bytes = _check_output_limits(ctx, output_dir)
        bbox = extent.bbox if extent is not None else None
        if bbox is None:
            warnings.append("无法从输出 root.boundingVolume 解析 WGS84 包围盒，本次不回写 bbox")
        root = payload.get("root")
        child_count = (
            len(root["children"])
            if isinstance(root, Mapping) and isinstance(root.get("children"), list)
            else 0
        )
        if not summary_extra:
            summary_extra = {"childCount": child_count}
        summary: dict[str, Any] = {
            "action": "merge",
            "tool": tool_used,
            "inputCount": len(sources),
            "inputNames": [item.name for item in sources],
            "geometricErrorOverride": params.geometric_error,
            "assetVersion": summary_tiles.asset_version or _asset_version(payload),
            "geometricError": _root_geometric_error(payload),
            "tileCount": summary_tiles.tile_count,
            "bbox": list(bbox) if bbox is not None else None,
            "output": {
                "fileCount": file_count,
                "totalBytes": total_bytes,
                "tileCount": summary_tiles.tile_count,
            },
            **summary_extra,
        }
        _LOGGER.info(
            "toolbox_3dtiles_process.merge.completed",
            jobId=tb.job_id,
            tool=tool_used,
            inputCount=len(sources),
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

    # ---- upgrade_1_1 -----------------------------------------------------

    def _run_upgrade(
        self, ctx: JobContext, tb: Any, params: ProcessParams, roots: list[Path]
    ) -> Any:
        if len(roots) != 1:
            raise HandlerError(
                "action=upgrade_1_1 仅支持单个 3D Tiles 输入包，"
                f"收到 {len(roots)} 个；请先合并或逐个升级"
            )
        output_dir: Path = tb.output_dir
        max_files = int(ctx.settings.toolbox_max_output_files)
        max_bytes = int(ctx.settings.toolbox_max_output_bytes)
        warnings: list[str] = []
        source = Path(roots[0])
        package_root, entry = resolve_package_source(source)
        try:
            input_payload = load_tileset_payload(entry)
            validate_tileset_document(input_payload)
        except HandlerError as exc:
            raise HandlerError(f"输入 tileset 校验失败: {exc}") from exc
        previous_version = _asset_version(input_payload)
        ctx.check_cancelled()

        node_available = True
        try:
            input_arg = str(package_root if entry.name == TILESET_NAME else entry)
            _run_cli(
                ctx,
                "upgrade_1_1",
                [
                    "upgrade",
                    "-i",
                    input_arg,
                    "-o",
                    str(output_dir),
                    "-f",
                    "--targetVersion",
                    "1.1",
                ],
            )
            _require_tileset_json(output_dir, action="upgrade_1_1")
            tool_used = "3d-tiles-tools upgrade --targetVersion 1.1"
            ctx.report_progress(55)
            payload, extent, ext_warnings = inspect_tileset_output(
                output_dir, geometric_error=params.geometric_error
            )
        except ToolboxNodeUnavailableError as exc:
            node_available = False
            warnings.append(
                f"3d-tiles-tools 不可用（{_tail(str(exc), 220)}），已改用 Python 基础 1.1 升级实现"
            )
        if not node_available:
            try:
                result = upgrade_package(
                    source,
                    output_dir,
                    max_files=max_files,
                    max_bytes=max_bytes,
                    geometric_error=params.geometric_error,
                )
            except HandlerError as exc:
                raise HandlerError(f"Python 基础 1.1 升级失败: {exc}") from exc
            ctx.check_cancelled()
            ctx.report_progress(55)
            payload, extent, ext_warnings = inspect_tileset_output(output_dir)
            warnings.extend(result.warnings)
            tool_used = "python-fallback"
        ctx.check_cancelled()

        warnings.extend(ext_warnings)
        summary_tiles = validate_tileset_document(payload)
        asset_version = summary_tiles.asset_version or _asset_version(payload)
        if asset_version != "1.1":
            raise HandlerError(
                f"升级结果 asset.version 应为 1.1，实际为 {asset_version!r}；输出未通过校验"
            )
        file_count, total_bytes = _check_output_limits(ctx, output_dir)
        bbox = extent.bbox if extent is not None else None
        if bbox is None:
            warnings.append("无法从输出 root.boundingVolume 解析 WGS84 包围盒，本次不回写 bbox")
        summary: dict[str, Any] = {
            "action": "upgrade_1_1",
            "tool": tool_used,
            "inputCount": 1,
            "inputNames": [source.name],
            "previousAssetVersion": previous_version,
            "assetVersion": asset_version,
            "geometricError": _root_geometric_error(payload),
            "geometricErrorOverride": params.geometric_error,
            "tileCount": summary_tiles.tile_count,
            "bbox": list(bbox) if bbox is not None else None,
            "output": {
                "fileCount": file_count,
                "totalBytes": total_bytes,
                "tileCount": summary_tiles.tile_count,
            },
        }
        _LOGGER.info(
            "toolbox_3dtiles_process.upgrade.completed",
            jobId=tb.job_id,
            tool=tool_used,
            previousVersion=previous_version,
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

    # ---- compress --------------------------------------------------------

    def _run_compress(
        self, ctx: JobContext, tb: Any, params: ProcessParams, roots: list[Path]
    ) -> Any:
        if len(roots) != 1:
            raise HandlerError(
                "action=compress 仅支持单个 3D Tiles 输入包，"
                f"收到 {len(roots)} 个；请先 merge 再压缩"
            )
        if params.texture_format == "ktx2":
            raise HandlerError(
                "compress 的 textureFormat=ktx2 当前不可用：3d-tiles-tools 0.5.4 未提供 KTX2 "
                "纹理压缩 CLI，仓库也未集成 Basis 编码器；请改用 textureFormat=webp 或 original"
            )
        if not params.draco and params.texture_format == "original":
            raise HandlerError(
                "action=compress 需要至少一项压缩：draco=true 或 textureFormat=webp；"
                "draco=false 且 textureFormat=original 时无任何可执行压缩"
            )
        output_dir: Path = tb.output_dir
        max_files = int(ctx.settings.toolbox_max_output_files)
        max_bytes = int(ctx.settings.toolbox_max_output_bytes)
        warnings: list[str] = []
        source = Path(roots[0])
        package_root, entry = resolve_package_source(source)
        try:
            input_payload = load_tileset_payload(entry)
            validate_tileset_document(input_payload)
        except HandlerError as exc:
            raise HandlerError(f"输入 tileset 校验失败: {exc}") from exc
        input_version = _asset_version(input_payload)
        ctx.check_cancelled()

        # 入口文件不叫 tileset.json 时先暂存一份规范命名的副本（保持相对布局）。
        work_input = package_root
        work_entry = entry
        if entry.name != TILESET_NAME:
            stage_dir = ctx.scratch_dir / "compress_stage"
            _empty_existing_dir(stage_dir)
            copy_package_tree(
                package_root,
                stage_dir,
                exclude=[entry],
                max_files=max_files,
                max_bytes=max_bytes,
                label="compress 输入暂存",
            )
            if not _is_inside(stage_dir, package_root):  # 暂存目录在 scratch，与输入隔离
                shutil.copyfile(entry, stage_dir / TILESET_NAME)
            work_input = stage_dir
            work_entry = stage_dir / TILESET_NAME
        ctx.report_progress(20)

        try:
            if params.texture_format == "original":
                summary_extra = self._compress_with_gltf_pipeline(
                    ctx, params, work_input, work_entry, output_dir, warnings
                )
            else:
                summary_extra = self._compress_with_gltf_transform(
                    ctx, params, work_input, output_dir, warnings
                )
        except ToolboxNodeUnavailableError as exc:
            raise HandlerError(
                "action=compress 需要 Node 24 工具链（3d-tiles-tools / @gltf-transform），"
                f"但当前不可用: {_tail(str(exc), 300)}"
            ) from exc
        ctx.check_cancelled()
        ctx.report_progress(55)
        _require_tileset_json(output_dir, action="compress")
        payload, extent, ext_warnings = inspect_tileset_output(
            output_dir, geometric_error=params.geometric_error
        )
        warnings.extend(ext_warnings)
        summary_tiles = validate_tileset_document(payload)
        file_count, total_bytes = _check_output_limits(ctx, output_dir)
        bbox = extent.bbox if extent is not None else None
        if bbox is None:
            warnings.append("无法从输出 root.boundingVolume 解析 WGS84 包围盒，本次不回写 bbox")
        summary: dict[str, Any] = {
            "action": "compress",
            "inputCount": 1,
            "inputNames": [source.name],
            "inputAssetVersion": input_version,
            "assetVersion": summary_tiles.asset_version or _asset_version(payload),
            "geometricError": _root_geometric_error(payload),
            "geometricErrorOverride": params.geometric_error,
            "draco": params.draco,
            "textureFormat": params.texture_format,
            "tileCount": summary_tiles.tile_count,
            "bbox": list(bbox) if bbox is not None else None,
            "output": {
                "fileCount": file_count,
                "totalBytes": total_bytes,
                "tileCount": summary_tiles.tile_count,
            },
            **summary_extra,
        }
        _LOGGER.info(
            "toolbox_3dtiles_process.compress.completed",
            jobId=tb.job_id,
            textureFormat=params.texture_format,
            draco=params.draco,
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

    def _compress_with_gltf_pipeline(
        self,
        ctx: JobContext,
        params: ProcessParams,
        work_input: Path,
        work_entry: Path,
        output_dir: Path,
        warnings: list[str],
    ) -> dict[str, Any]:
        """``textureFormat=original``：3d-tiles-tools pipeline 的 gltf-pipeline Draco。"""

        payload = load_tileset_payload(work_entry)
        pipeline_input = work_input
        pre_upgraded = False
        if _uses_legacy_content(payload):
            pre_upgraded = True
            upgraded_dir = ctx.scratch_dir / "compress_upgraded"
            if upgraded_dir.exists():
                shutil.rmtree(upgraded_dir)
            upgraded_dir.mkdir(parents=True, exist_ok=True)
            _run_cli(
                ctx,
                "compress（前置 upgrade_1_1）",
                [
                    "upgrade",
                    "-i",
                    str(work_input),
                    "-o",
                    str(upgraded_dir),
                    "-f",
                    "--targetVersion",
                    "1.1",
                ],
            )
            ctx.check_cancelled()
            _require_tileset_json(upgraded_dir, action="compress 前置 upgrade_1_1")
            pipeline_input = upgraded_dir
            warnings.append(
                "输入为 1.0/content.url 风格；3d-tiles-tools pipeline 仅处理 content.uri，"
                "已先升级到 1.1 再执行 Draco 压缩（输出 asset.version=1.1）"
            )
            ctx.report_progress(35)

        draco_options = {"compressionLevel": _DRACO_COMPRESSION_LEVEL}
        pipeline = {
            "input": str(pipeline_input),
            "output": str(output_dir),
            "tilesetStages": [
                {
                    "name": "compress-draco",
                    "contentStages": [
                        {"name": "optimizeGlb", "options": {"dracoOptions": dict(draco_options)}},
                        {"name": "optimizeB3dm", "options": {"dracoOptions": dict(draco_options)}},
                        {"name": "optimizeI3dm", "options": {"dracoOptions": dict(draco_options)}},
                    ],
                }
            ],
        }
        pipeline_path = ctx.scratch_dir / "compress_pipeline.json"
        write_json_file(pipeline_path, pipeline)
        _run_cli(ctx, "compress（pipeline/Draco）", ["pipeline", "-i", str(pipeline_path)])
        return {
            "tool": (
                "3d-tiles-tools pipeline"
                "（optimizeGlb/optimizeB3dm/optimizeI3dm → gltf-pipeline Draco）"
            ),
            "textureConversion": "none（textureFormat=original）",
            "preUpgraded": pre_upgraded,
            "dracoCompressionLevel": _DRACO_COMPRESSION_LEVEL,
        }

    def _compress_with_gltf_transform(
        self,
        ctx: JobContext,
        params: ProcessParams,
        work_input: Path,
        output_dir: Path,
        warnings: list[str],
    ) -> dict[str, Any]:
        """``textureFormat=webp``：自有 tiles_tools.mjs（gltf-transform Draco + WebP）。"""

        args = [
            "compress",
            "--input",
            str(work_input),
            "--output",
            str(output_dir),
            "--draco",
            "true" if params.draco else "false",
            "--texture-format",
            "webp",
        ]
        try:
            result = run_toolbox_node(ctx, _TILES_SCRIPT, args)
        except ToolboxNodeUnavailableError:
            raise
        except (TaskCanceledError, GdalTimeoutError):
            raise
        except GdalCommandError as exc:
            text = _strip_ansi(str(exc))
            index = text.find(_ERROR_PREFIX)
            if index >= 0:
                detail = " ".join(text[index + len(_ERROR_PREFIX) :].split())
            else:
                detail = _tail(text)
            raise HandlerError(f"3D Tiles 压缩失败（tiles_tools.mjs）: {detail}") from exc
        stats = _parse_compress_stats(result.stdout or "")
        glb_count = int(stats.get("glbCount", 0))
        if glb_count <= 0:
            raise HandlerError(
                "未发现可压缩的 GLB 瓦片内容：textureFormat=webp 的压缩仅作用于 .glb 内容"
                "（.b3dm/.i3dm/.pnts 需先执行 upgrade_1_1 转为 GLB；1.0 旧格式包请先升级）"
            )
        other = int(stats.get("otherContentFiles", 0))
        if other > 0:
            warnings.append(
                f"压缩仅作用于 GLB 内容；{other} 个 b3dm/i3dm/pnts/gltf 内容文件保持原样"
                "（如需压缩请先执行 action=upgrade_1_1）"
            )
        return {
            "tool": "tiles_tools.mjs compress（@gltf-transform draco/textureCompress）",
            "textureConversion": "webp（EXT_texture_webp）",
            "preUpgraded": False,
            "dracoCompressionLevel": None,
            "compression": {
                "glbCount": glb_count,
                "glbCompressed": int(stats.get("glbCompressed", 0)),
                "glbBytesBefore": int(stats.get("glbBytesBefore", 0)),
                "glbBytesAfter": int(stats.get("glbBytesAfter", 0)),
                "otherContentFiles": other,
                "filesCopied": int(stats.get("filesCopied", 0)),
            },
        }


def _parse_compress_stats(stdout: str) -> dict[str, Any]:
    for line in stdout.splitlines():
        text = line.strip()
        if not text.startswith(_RESULT_PREFIX):
            continue
        raw = text[len(_RESULT_PREFIX) :]
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise HandlerError(f"tiles_tools.mjs 返回的压缩统计不是合法 JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise HandlerError("tiles_tools.mjs 返回的压缩统计必须是 JSON 对象")
        return payload
    raise HandlerError("tiles_tools.mjs 未返回压缩统计（缺少 TILES_TOOLS_RESULT），输出不可信")


__all__ = [
    "ProcessParams",
    "Toolbox3DTilesProcessHandler",
    "parse_process_params",
]
