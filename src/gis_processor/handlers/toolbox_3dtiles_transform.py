"""``toolbox_3dtiles_transform``：改写 3D Tiles 包根节点变换矩阵（ENU 定位/旋转/缩放）。

输入与输出
==========

- 输入（单个）：workspace 内的 3D Tiles 包入口 ``.json``、包目录，或含包的 ``.zip``
  （由 ``expand_toolbox_inputs`` 安全解包后传入解包根目录）。目录/解包目录按
  ``model3d.locate_root_tileset`` 定位最浅层唯一 ``tileset.json``，以其所在目录为
  包根目录；``.json`` 入口文件名可不为 ``tileset.json``，包根目录为其父目录。
- 输出：把整个包根目录（除入口若改名）按相对路径安全复制到 ``outputDir``，
  入口统一写出为 ``tileset.json``；保留 ``asset`` 等顶层字段，仅改写
  ``root.transform``。包内资源（.glb/.b3dm/.gltf/.bin/贴图等）原样保留。
- 安全：拒绝符号链接、越界解析、超过 ``toolbox_max_output_files`` /
  ``toolbox_max_output_bytes`` 的文件数/字节数；tileset 结构、tile ``children``
  与全部 ``content.uri``/``url`` 经 ``model3d.validate_tileset_document`` 校验，
  仅允许包内相对路径（拒绝 URL、绝对路径、``..``、查询串等）。

变换语义（矩阵列主序 16 浮点，平移在元素 12/13/14；局部 ENU：+X 东 / +Y 北 / +Z 上）
====================================================================================

局部矩阵 ``M = T(offsetX/Y/Z) * Rz(heading) * Rx(pitch) * Ry(roll) * S(scale)``：

- 缩放 ``scale``（>0，默认 1）先作用于模型坐标；
- 旋转均为右手系、角度制：``roll`` 绕局部 +Y（北），``pitch`` 绕局部 +X（东），
  ``heading`` 绕局部 +Z（上）；即先 roll、再 pitch、最后 heading；
- ``offsetX/Y/Z``（米，默认 0）作用于父系（绝对模式的锚点 ENU，或 offset 模式的
  已有根矩阵父系），不受旋转/缩放影响。

模式：

- ``mode=absolute``：忽略已有 ``root.transform``，``root.transform = base * M``；
  给出 ``lng/lat[/alt]`` 时 ``base = enu_to_ecef_transform(lng, lat, alt)``（alt 默认
  0，ECEF 米），否则 ``base`` 为单位阵（纯局部矩阵）。
- ``mode=offset``（默认）：``root.transform = E * M``，``E`` 为已有根矩阵（缺失按
  单位阵），即 ``M`` 作用在模型已有局部系中。
- ``offset`` 且给出 ``lng/lat[/alt]``：先把 ``E`` 的平移列清零（保留旋转/缩放），
  再以 ENU→ECEF 矩阵左乘获得新锚点，最后右乘 ``M``；``E`` 缺失时即
  ``ENU(lng,lat,alt) * M``。即"重新锚定到指定经纬高后再施加局部变换"。

参数校验：``lng`` 与 ``lat`` 必须同时提供或同时省略，``lng∈[-180,180]``、
``lat∈[-90,90]``，``alt`` 仅能与 ``lng/lat`` 同用；所有数值必须有限（拒绝 bool/
字符串/NaN/Inf）；``scale>0``。``root`` 缺失（或为空）时按定位参数（缺省 0,0,0）
生成空根节点（锚点 ±0.001°、高度 ±100 m 的 region），并写 warning。

bbox 与回写
===========

- 输出 ``root.transform`` 写入后，用 ``model3d.parse_bounding_volume`` 语义重新解析
  输出根包围体：region 不受变换影响；box/sphere 按新矩阵换算 WGS84 bbox。无法解析
  时 bbox 为 ``None`` 并记 warning。
- ``primary_file="tileset.json"``，``srid=4326``（bbox 与 3D Tiles 地理定位均为 WGS84）。
- summary 记录 ``mode``、最终 ``matrix``、矩阵约定、定位参数、偏移/旋转/缩放、
  ``assetVersion``、``tileCount``、输出文件数/字节数、``bounds`` 等。
- 进度：10（参数/输入解析后）→ 35（tileset 已改写）→ 70（资源复制完成）→ 85（写出
  tileset 并计算 bbox 后），成功由 finalize 推进到 99/100。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.model3d import validate_tileset_document
from gis_processor.handlers.toolbox_3dtiles_core import (
    TILESET_NAME,
    describe_root_bounds,
    load_tileset_payload,
    parse_transform_params,
    resolve_package_source,
    transform_tileset_payload,
)
from gis_processor.handlers.toolbox_core import (
    expand_toolbox_inputs,
    finalize_toolbox_job,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_tiles_common import (
    copy_package_tree,
    tree_stats,
    write_json_file,
)
from gis_processor.logging_setup import get_logger

_LOGGER = get_logger(__name__)
_WGS84_SRID = 4326


class Toolbox3DTilesTransformHandler(JobHandler):
    """修改 3D Tiles 根节点 ``transform``：offset/absolute、ENU 定位、旋转与缩放。"""

    job_type = "toolbox_3dtiles_transform"

    def run(self, ctx: JobContext) -> Any:
        ctx.check_cancelled()
        tb = resolve_toolbox_job(ctx)
        params = parse_transform_params(tb.tool_params)
        max_files = int(ctx.settings.toolbox_max_output_files)
        max_bytes = int(ctx.settings.toolbox_max_output_bytes)

        roots = expand_toolbox_inputs(ctx, tb)
        if not roots:
            raise HandlerError("toolbox_3dtiles_transform 没有可处理的输入")
        if len(roots) != 1:
            raise HandlerError(
                f"toolbox_3dtiles_transform 仅支持单个 3D Tiles 输入包，收到 {len(roots)} 个；"
                "如需合并多个包请使用 toolbox_3dtiles_process（action=merge）"
            )
        ctx.report_progress(10)

        source = Path(roots[0])
        package_root, entry = resolve_package_source(source)
        payload = load_tileset_payload(entry)
        transformed, warnings = transform_tileset_payload(payload, params)
        ctx.check_cancelled()
        ctx.report_progress(35)

        output_dir = tb.output_dir
        exclude = [entry] if entry.name != TILESET_NAME else []
        try:
            copied = copy_package_tree(
                package_root,
                output_dir,
                exclude=exclude,
                max_files=max_files - 1,
                max_bytes=max_bytes,
                label="3D Tiles 变换输出",
            )
        except HandlerError as exc:
            raise HandlerError(f"复制 3D Tiles 包资源失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(70)

        entry_path = output_dir / TILESET_NAME
        write_json_file(entry_path, transformed)
        file_count, total_bytes = tree_stats(output_dir, label="3D Tiles 变换输出")
        if file_count > max_files:
            raise HandlerError(f"输出文件数 {file_count} 超过上限 {max_files}")
        if total_bytes > max_bytes:
            raise HandlerError(f"输出总大小 {total_bytes} 字节超过上限 {max_bytes}")

        root = transformed["root"]
        extent, extent_warnings = describe_root_bounds(root)
        warnings.extend(extent_warnings)
        bbox = extent.bbox if extent is not None else None
        if bbox is None:
            warnings.append(
                "无法从输出 root.boundingVolume 解析 WGS84 包围盒（region/box/sphere 缺失或无效），"
                "本次不回写 bbox"
            )
        summary_tiles = validate_tileset_document(transformed)
        matrix = root["transform"]
        anchor: dict[str, float] | None = None
        if params.lng is not None and params.lat is not None:
            anchor = {"lng": params.lng, "lat": params.lat, "alt": params.alt}
        summary: dict[str, Any] = {
            "mode": params.mode,
            "matrix": list(matrix),
            "matrixOrder": "column-major 4x4 (translation at indices 12,13,14)",
            "matrixFormula": "T(offset) * Rz(heading) * Rx(pitch) * Ry(roll) * S(scale)",
            "anchor": anchor,
            "anchorApplied": anchor is not None,
            "reanchored": params.mode == "offset" and anchor is not None,
            "offset": {
                "x": params.offset[0],
                "y": params.offset[1],
                "z": params.offset[2],
            },
            "rotationDegrees": {
                "heading": params.heading,
                "pitch": params.pitch,
                "roll": params.roll,
            },
            "rotationAxes": "roll:+Y(north), pitch:+X(east), heading:+Z(up); right-handed",
            "scale": params.scale,
            "assetVersion": summary_tiles.asset_version,
            "tileCount": summary_tiles.tile_count,
            "entryFile": TILESET_NAME,
            "sourceEntryFile": entry.name,
            "bbox": list(bbox) if bbox is not None else None,
            "output": {
                "fileCount": file_count,
                "totalBytes": total_bytes,
                "copiedFileCount": copied.file_count,
                "copiedBytes": copied.total_bytes,
            },
        }
        _LOGGER.info(
            "toolbox_3dtiles_transform.completed",
            jobId=tb.job_id,
            mode=params.mode,
            tileCount=summary_tiles.tile_count,
            fileCount=file_count,
            totalBytes=total_bytes,
            hasAnchor=anchor is not None,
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


__all__ = ["Toolbox3DTilesTransformHandler"]
