"""``toolbox_pointcloud_3dtiles`` 算子：LAS/LAZ/PLY 点云切片为 3D Tiles（pnts 1.0）。

输入仅支持 ``inputMode=workspace``：工作目录内的 ``.las`` / ``.laz`` / ``.ply``
文件、目录（递归查找）或 ZIP（由工具箱基座安全解包）。处理步骤：

1. 读取点云（laspy + lazrs 读 LAS/LAZ，内置解析器读 ASCII/二进制 PLY）；
2. 源坐标统一转换到 EPSG:4326，再建立以点云质心为原点的局部 ENU 坐标系；
3. 按 ``colorMode`` 生成 RGB（``rgb`` / ``elevation`` / ``intensity``）；
4. 按 XY 中位数二分切片，写出 ``tiles/*.pnts`` 与 ``tileset.json``；
5. 通过 ``finalize_toolbox_job`` 写 ``task-meta.json``、回写摘要并按需注册数据集。

``draco=true`` 当前无法实现（不静默降级），直接给出可读中文错误。
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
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
    parse_source_srid,
)
from gis_processor.handlers.toolbox_pointcloud_core import (
    POINTCLOUD_SUFFIXES,
    WGS84_EPSG,
    PointCloudError,
    build_point_colors,
    load_point_cloud,
    transform_to_local_enu,
    write_pointcloud_tileset,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate

_LOGGER = get_logger(__name__)

DEFAULT_MAX_POINTS_PER_TILE = 60000
MIN_MAX_POINTS_PER_TILE = 1000
MAX_MAX_POINTS_PER_TILE = 500000
COLOR_MODES: tuple[str, ...] = ("rgb", "elevation", "intensity")
DEFAULT_COLOR_MODE = "rgb"
DEFAULT_GEOMETRIC_ERROR_SCALE = 1.0
TILESET_FILE_NAME = "tileset.json"
TILES_DIR_NAME = "tiles"
_TASK_META_FILE_NAME = "task-meta.json"
_INPUT_NAME_PREVIEW = 100


@dataclass(frozen=True, slots=True)
class PointCloudOptions:
    """校验后的点云算子参数。"""

    max_points_per_tile: int
    color_mode: str
    geometric_error_scale: float
    draco: bool
    source_srid: int | None


def parse_pointcloud_options(tool_params: Mapping[str, Any]) -> PointCloudOptions:
    """解析并校验算子专属参数；非法值抛出可读中文 ``HandlerError``。"""

    max_points = parse_int(
        tool_params,
        "maxPointsPerTile",
        DEFAULT_MAX_POINTS_PER_TILE,
        minimum=MIN_MAX_POINTS_PER_TILE,
        maximum=MAX_MAX_POINTS_PER_TILE,
    )
    color_mode = parse_choice(tool_params, "colorMode", DEFAULT_COLOR_MODE, COLOR_MODES)
    scale = parse_float(
        tool_params,
        "geometricErrorScale",
        DEFAULT_GEOMETRIC_ERROR_SCALE,
        minimum=0.0,
        exclusive_minimum=True,
    )
    if scale is None:  # pragma: no cover - 默认值非 None，仅用于类型收窄
        raise HandlerError("参数 geometricErrorScale 必须是大于 0 的有限数值")
    draco = parse_bool(tool_params, "draco", False)
    source_srid = parse_source_srid(tool_params)
    return PointCloudOptions(
        max_points_per_tile=max_points,
        color_mode=color_mode,
        geometric_error_scale=scale,
        draco=draco,
        source_srid=source_srid,
    )


def _remove_previous_outputs(output_dir: Path) -> None:
    """清理上次尝试遗留的本算子产物（仅 tiles/、tileset.json、task-meta.json）。"""

    tiles_dir = output_dir / TILES_DIR_NAME
    if tiles_dir.is_symlink():
        raise HandlerError("输出目录内的 tiles 是符号链接，拒绝覆盖")
    if tiles_dir.exists():
        try:
            shutil.rmtree(tiles_dir)
        except OSError as exc:
            raise HandlerError(f"清理旧的 tiles 目录失败: {exc}") from exc
    for name in (TILESET_FILE_NAME, _TASK_META_FILE_NAME):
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
        _LOGGER.warning("toolbox.pointcloud.cleanup_failed", jobId=tb.job_id, error=str(exc)[:200])


class ToolboxPointCloud3DTilesHandler(JobHandler):
    """点云（LAS/LAZ/PLY）转 3D Tiles（pnts）算子。"""

    job_type = "toolbox_pointcloud_3dtiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """执行点云切片并返回 ``finalize_toolbox_job`` 的注册/更新结果。"""

        tb = resolve_toolbox_job(ctx)
        options = parse_pointcloud_options(tb.tool_params)
        if tb.input_mode != "workspace":
            raise HandlerError(
                "toolbox_pointcloud_3dtiles 仅支持 inputMode=workspace"
                "（输入来自数据工作目录）；如需转换数据集文件，请先导出到工作目录"
            )
        if options.draco:
            raise HandlerError(
                "当前点云切片实现无法编码 Draco 压缩（pnts 输出未压缩的 POSITION/RGB）；"
                "请设置 draco=false 后重试，或在生成 3D Tiles 后再执行压缩"
            )

        ctx.report_progress(5)
        roots = expand_toolbox_inputs(ctx, tb)
        ctx.report_progress(10)
        files = find_toolbox_files(roots, POINTCLOUD_SUFFIXES)
        if not files:
            raise HandlerError(
                "未在输入路径中找到点云文件（仅支持 .las/.laz/.ply；"
                "目录会递归查找，ZIP 会先安全解包）"
            )
        _LOGGER.info(
            "toolbox.pointcloud.inputs_found",
            jobId=tb.job_id,
            fileCount=len(files),
            names=[path.name for path in files[:_INPUT_NAME_PREVIEW]],
        )
        ctx.report_progress(15)
        ctx.check_cancelled()

        output_dir = tb.output_dir
        _remove_previous_outputs(output_dir)
        try:
            cloud = load_point_cloud(
                files,
                source_srid=options.source_srid,
                cancel_check=ctx.check_cancelled,
            )
            if cloud.source_srid is None:  # pragma: no cover - load_point_cloud 必返回整数
                raise HandlerError("无法确定点云源坐标系")
            ctx.report_progress(30)
            georef = transform_to_local_enu(
                cloud.xyz,
                cloud.source_srid,
                cancel_check=ctx.check_cancelled,
            )
            ctx.report_progress(45)
            warnings = [*cloud.warnings, *georef.warnings]
            colors = build_point_colors(
                color_mode=options.color_mode,
                rgb=cloud.colors,
                intensity=cloud.intensity,
                height=georef.height,
                cancel_check=ctx.check_cancelled,
            )
            ctx.report_progress(55)
            ctx.check_cancelled()

            def on_tile_progress(percent: int) -> None:
                ctx.report_progress(55 + int(max(0, min(100, percent)) * 0.27))

            built = write_pointcloud_tileset(
                georef.local_xyz,
                colors,
                transform=georef.transform,
                max_points_per_tile=options.max_points_per_tile,
                geometric_error_scale=options.geometric_error_scale,
                output_dir=output_dir,
                cancel_check=ctx.check_cancelled,
                progress=on_tile_progress,
            )
            ctx.report_progress(83)
            tileset_path = output_dir / TILESET_FILE_NAME
            try:
                tileset_path.write_text(
                    json.dumps(built.tileset, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            except OSError as exc:
                raise HandlerError(f"写入 tileset.json 失败: {exc}") from exc
            ctx.report_progress(85)
            ctx.check_cancelled()
        except PointCloudError as exc:
            _best_effort_cleanup(output_dir, tb)
            raise HandlerError(f"点云转 3D Tiles 失败: {exc}") from exc
        except BaseException:
            _best_effort_cleanup(output_dir, tb)
            raise

        warnings = list(dict.fromkeys(warnings))
        input_names = [path.name for path in files[:_INPUT_NAME_PREVIEW]]
        summary: dict[str, Any] = {
            "format": "3dtiles",
            "contentFormat": "pnts",
            "tilesetPath": TILESET_FILE_NAME,
            "pointCount": built.point_count,
            "tileCount": built.content_count,
            "contentCount": built.content_count,
            "nodeCount": built.node_count,
            "leafTileCount": built.leaf_count,
            "internalTileCount": built.node_count - built.leaf_count,
            "maxPointsPerTile": options.max_points_per_tile,
            "colorMode": options.color_mode,
            "geometricErrorScale": options.geometric_error_scale,
            "geometricError": built.tileset["geometricError"],
            "draco": False,
            "sourceSrid": cloud.source_srid,
            "outputSrid": WGS84_EPSG,
            "heightReference": "source-z-as-ellipsoidal",
            "inputFileCount": len(files),
            "inputFiles": input_names,
            "anchor": {
                "lng": georef.anchor_lng,
                "lat": georef.anchor_lat,
                "alt": georef.anchor_alt,
            },
            "anchorEcef": list(georef.anchor_ecef),
            "tilesBytes": built.total_bytes,
        }
        _LOGGER.info(
            "toolbox.pointcloud.finished",
            jobId=tb.job_id,
            pointCount=built.point_count,
            tileCount=built.content_count,
            leafCount=built.leaf_count,
        )
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=georef.bbox,
            srid=WGS84_EPSG,
            center=(georef.center_lng, georef.center_lat, georef.center_alt),
            warnings=warnings,
            primary_file=TILESET_FILE_NAME,
        )


__all__ = [
    "COLOR_MODES",
    "DEFAULT_MAX_POINTS_PER_TILE",
    "PointCloudOptions",
    "ToolboxPointCloud3DTilesHandler",
    "parse_pointcloud_options",
]
