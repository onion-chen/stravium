"""``toolbox_3dtiles_merge`` 算子：多个 3D Tiles 包合并为单入口 ``tileset.json``。

只负责参数校验与单职责入口；实际合并管线直接复用
:class:`~gis_processor.handlers.toolbox_3dtiles_process.Toolbox3DTilesProcessHandler`
的 ``merge`` 实现，保持与历史 ``toolbox_3dtiles_process action=merge`` 完全一致的
行为：

- 首选 3d-tiles-tools ``merge``（Node 24）：输入先复制到任务 scratch 下的
  ``input_000/…``，由工具写出以外部 tileset 引用各输入的根 ``tileset.json``；
- Node 不可用（未安装/缺模块/找不到脚本）时回退到 Python 基础实现
  ``toolbox_3dtiles_core.merge_packages``（内联各输入根 tile 树、URI 前缀化）；
  Node 可执行但命令失败时不回退，直接抛出清晰中文错误；
- 合并后校验输出 tileset、输出文件数/字节上限，并按输出根包围体换算 WGS84
  bbox 写回 ``result_json`` / ``task-meta.json``；``primary_file="tileset.json"``、
  ``srid=4326``。

参数与限制：

- ``geometricError``（camelCase 或 ``geometric_error``）必须为 >0 的有限数值，
  缺省/空串取 **16.0**；合并完成后覆盖输出根 ``geometricError``（存在顶层字段时
  同步），并写入 summary 的 ``geometricErrorOverride``；
- 仅支持 ``inputMode=workspace``（``inputPaths`` 一个或多个，单输入也可执行），
  不接受 dataset 输入；多个输入按 ``inputPaths`` 顺序合并。

进度：8（展开输入后）→ 25（暂存/准备后）→ 55（合并完成）→ 85（输出校验与统计
完成），收尾由复用管线中的 ``finalize_toolbox_job`` 负责。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.toolbox_3dtiles_core import parse_geometric_error
from gis_processor.handlers.toolbox_3dtiles_process import (
    ProcessParams,
    Toolbox3DTilesProcessHandler,
)
from gis_processor.handlers.toolbox_core import (
    expand_toolbox_inputs,
    resolve_toolbox_job,
)
from gis_processor.models import DatasetUpdate

#: 契约默认值：未显式提供 geometricError 时覆盖为 16.0。
DEFAULT_GEOMETRIC_ERROR = 16.0


@dataclass(frozen=True, slots=True)
class MergeOptions:
    """校验后的 ``toolbox_3dtiles_merge`` 参数。"""

    geometric_error: float


def parse_merge_params(tool_params: Mapping[str, Any]) -> MergeOptions:
    """校验 ``geometricError``（>0 的有限数值），缺省/空串取 16.0。"""

    if not isinstance(tool_params, Mapping):
        raise HandlerError("任务参数必须是 JSON 对象")
    geometric_error = parse_geometric_error(tool_params)
    return MergeOptions(
        geometric_error=DEFAULT_GEOMETRIC_ERROR if geometric_error is None else geometric_error
    )


class Toolbox3DTilesMergeHandler(JobHandler):
    """3D Tiles 合并算子（工具箱单职责版本，复用旧 process 的 merge 管线）。"""

    job_type = "toolbox_3dtiles_merge"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        ctx.check_cancelled()
        tb = resolve_toolbox_job(ctx)
        if tb.input_mode != "workspace":
            raise HandlerError(
                "toolbox_3dtiles_merge 仅支持 workspace 输入（请通过 inputPaths 传入 3D Tiles "
                "包目录或 tileset.json）"
            )
        options = parse_merge_params(tb.tool_params)
        roots = expand_toolbox_inputs(ctx, tb)
        if not roots:
            raise HandlerError("toolbox_3dtiles_merge 没有可处理的输入")
        ctx.report_progress(8)
        # 复用旧算子的 merge 实现：默认 geometricError=16.0 由本算子补齐后传入，
        # 其余流程（Node 优先、Python 回退、校验、summary、finalize）完全一致。
        params = ProcessParams(
            action="merge",
            draco=True,
            texture_format="webp",
            geometric_error=options.geometric_error,
        )
        return Toolbox3DTilesProcessHandler()._run_merge(ctx, tb, params, roots)


__all__ = [
    "DEFAULT_GEOMETRIC_ERROR",
    "MergeOptions",
    "Toolbox3DTilesMergeHandler",
    "parse_merge_params",
]
