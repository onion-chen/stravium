"""``toolbox_tiles_package``：散列瓦片目录 / MBTiles / ZIP 互转、合并与重编号。

输入
====

- ``inputPaths`` 可多个（workspace 路径或 dataset 物化输入）；支持：
  - 散列瓦片目录：``{z}/{x}/{y}.{png|jpg|webp}``，允许统一顶层包裹目录或
    ``tiles/`` 子目录；忽略隐藏文件与 ``__MACOSX``；拒绝符号链接与多瓦片根；
  - 含瓦片 ZIP：由基座 ``expand_toolbox_inputs`` 安全解包（防 Zip Slip/Zip Bomb）
    后按目录处理；
  - MBTiles（SQLite，扩展名 ``.mbtiles`` 或 SQLite 文件头）：只读打开 ``tiles`` 与
    ``metadata`` 表；``format`` 仅接受 png/jpg/webp（别名 jpeg→jpg），瓦片必须非空、
    坐标在范围内且图片魔数与声明一致。
- 输入方向判定：目录/ ZIP 默认 ``xyz``，可由所在目录链上 ``metadata.json`` 的
  ``scheme``/``tileScheme``/``tile_scheme`` 覆盖；MBTiles 默认 ``tms``（MBTiles 规范
  默认 y 自南向北），可由 ``metadata`` 表 ``scheme`` 覆盖；参数 ``inputScheme``
  （别名 ``sourceScheme``，``xyz|tms``）优先级最高，显式覆盖全部输入。
- 每个瓦片校验 z∈[0,22]、x/y∈[0, 2^z-1]、文件非空、图片魔数与扩展名一致；格式仅
  支持 png/jpg/webp（jpeg 归一化为 jpg）。
- 合并：按输入顺序处理，内部统一翻转为 XYZ 后以 ``(z, x, y_xyz)`` 去重，后者覆盖
  前者并记录 warning（含覆盖数量与样例）；``minZoom``/``maxZoom``（0–22，可选）在
  暂存前过滤，全部被过滤时报错。

输出与参数
==========

- ``outputFormat``：``mbtiles``（默认）/ ``directory`` / ``zip``。
- ``tileScheme``：**输出** y 编号规则，``xyz``（默认）/ ``tms``。
  - ``directory``：根目录 ``{z}/{x}/{y}.{ext}`` + ``metadata.json``（scheme、
    tileScheme、tileCount、tilesPerZoom、bounds/bbox、minZoom/maxZoom、format(s) 等）；
  - ``zip``：与目录相同内容（瓦片根 + ``metadata.json``）确定性打包为
    ``tiles.zip``（成员排序、固定时间戳 1980-01-01、deflate）；
  - ``mbtiles``：``tiles.mbtiles``，``tiles(zoom_level, tile_column, tile_row,
    tile_data)`` + 唯一索引，``metadata`` 表含 name/format/bounds/center/minzoom/
    maxzoom/type/version/scheme/generator/tileCount。
  - **MBTiles 方向说明**：标准 MBTiles 1.3 默认 ``tile_row`` 为 TMS，且规范未定义
    ``scheme`` 元数据键。本算子保持 ``tileScheme`` 参数语义一致（对三种输出都是 y
    编号规则）：默认 ``tileScheme=xyz`` 时 MBTiles 的 ``tile_row`` 按 XYZ 编号并写入
    ``metadata.scheme=xyz``，同时输出 warning 提示非 scheme-aware 的客户端可能上下
    颠倒；需要严格符合 MBTiles 默认约定的调用方请显式传 ``tileScheme=tms``。
- ``imageFormat``：``keep``（默认，原编码字节）/ ``png`` / ``webp`` / ``jpg``；
  转换使用 Pillow：仅当目标格式与源格式不同才重编码（jpg 质量 90、webp 质量 90），
  转 jpg 时透明通道合成到白色背景；同格式不重编码。缺 Pillow、解码失败或不支持
  的格式会抛出中文错误。MBTiles 仅能声明单一格式：``keep`` 且源格式混合时明确报错，
  请指定目标格式；目录/ZIP 在 ``keep`` 下允许保留混合格式（metadata.format="mixed"）。
- 输出 bbox：由实际输出瓦片范围按 Web Mercator 反算 WGS84 并集（XYZ 语义），同时
  写入 summary 的 ``bounds``/``bbox`` 与 ``metadata.json``/MBTiles metadata。``srid=3857``
  表示瓦片数据采用 Web Mercator 切片方案；bbox 恒为 WGS84（4326）。
- ``primary_file``：目录输出为 ``None``（由基座按注册规则处理前缀）；MBTiles 为
  ``tiles.mbtiles``；ZIP 为 ``tiles.zip``。
- 配额：输入与输出均受 ``toolbox_max_output_files`` / ``toolbox_max_output_bytes``
  约束（受控的 Z/y/x 整数路径 + scratch 暂存，避免路径穿越）。
- 进度：8（解析后）→ 40（收集/暂存完成）→ 80（写出完成）→ 85（统计完成）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.toolbox_core import (
    expand_toolbox_inputs,
    finalize_toolbox_job,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_tiles_package_core import (
    build_package,
    collect_tiles,
    parse_package_params,
)
from gis_processor.logging_setup import get_logger

_LOGGER = get_logger(__name__)
_WEB_MERCATOR_SRID = 3857


class ToolboxTilesPackageHandler(JobHandler):
    """瓦片目录 / MBTiles / ZIP 互转与合并（XYZ↔TMS、缩放过滤、图片格式转换）。"""

    job_type = "toolbox_tiles_package"

    def run(self, ctx: JobContext) -> Any:
        ctx.check_cancelled()
        tb = resolve_toolbox_job(ctx)
        options = parse_package_params(tb.tool_params)
        roots = expand_toolbox_inputs(ctx, tb)
        if not roots:
            raise HandlerError("toolbox_tiles_package 没有可处理的输入")
        max_files = int(ctx.settings.toolbox_max_output_files)
        max_bytes = int(ctx.settings.toolbox_max_output_bytes)
        ctx.report_progress(8)

        inputs = [Path(item) for item in roots]
        collect = collect_tiles(
            inputs,
            options,
            staging_dir=ctx.scratch_dir / "tiles_xyz",
            max_tiles=max_files,
            max_bytes=max_bytes,
        )
        ctx.check_cancelled()
        ctx.report_progress(40)

        build = build_package(
            collect.tiles,
            options,
            tb.output_dir,
            scratch_dir=ctx.scratch_dir,
            max_files=max_files,
            max_bytes=max_bytes,
        )
        ctx.check_cancelled()
        ctx.report_progress(80)

        warnings = [*collect.warnings, *build.warnings]
        input_schemes = [
            {
                "index": item.index,
                "kind": item.kind,
                "source": item.source,
                "declaredScheme": item.declaredScheme,
                "appliedScheme": item.appliedScheme,
                "tileCount": item.tileCount,
                "keptCount": item.keptCount,
            }
            for item in collect.inputs
        ]
        summary: dict[str, Any] = {
            "outputFormat": build.output_format,
            "tileCount": build.tile_count,
            "tilesPerZoom": build.tiles_per_zoom,
            "bounds": list(build.bounds),
            "bbox": list(build.bounds),
            "minZoom": build.min_zoom,
            "maxZoom": build.max_zoom,
            "tileScheme": build.tile_scheme,
            "imageFormat": build.image_format,
            "imageFormats": build.formats,
            "inputSchemes": input_schemes,
            "inputCount": len(inputs),
            "inputTileCount": collect.input_tile_count,
            "filteredTileCount": collect.filtered_count,
            "overrideTileCount": collect.override_count,
            "minZoomFilter": options.min_zoom,
            "maxZoomFilter": options.max_zoom,
            "inputSchemeOverride": options.input_scheme,
            "primaryFile": build.primary_file,
            "output": {
                "fileCount": build.file_count,
                "totalBytes": build.total_bytes,
                "contentFileCount": build.content_file_count,
            },
        }
        if build.output_format == "mbtiles":
            summary["mbtilesScheme"] = {
                "written": build.tile_scheme,
                "metadataScheme": build.tile_scheme,
                "standardDefault": "tms",
                "note": (
                    "tile_row 按 tileScheme 写出并在 metadata.scheme 标注；"
                    "标准 MBTiles 默认 TMS，tileScheme=xyz 时需读取 scheme 元数据"
                ),
            }
        _LOGGER.info(
            "toolbox_tiles_package.completed",
            jobId=tb.job_id,
            outputFormat=build.output_format,
            tileCount=build.tile_count,
            minZoom=build.min_zoom,
            maxZoom=build.max_zoom,
            tileScheme=build.tile_scheme,
            imageFormat=build.image_format,
            fileCount=build.file_count,
            totalBytes=build.total_bytes,
            duplicateOverrides=collect.override_count,
        )
        ctx.report_progress(85)
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=build.bounds,
            srid=_WEB_MERCATOR_SRID,
            warnings=list(dict.fromkeys(warnings)),
            primary_file=build.primary_file,
        )


__all__ = ["ToolboxTilesPackageHandler"]
