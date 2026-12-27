"""``toolbox_format_reproject`` 算子：矢量/栅格格式互转与批量坐标系重投影。

- 参数 ``dataKind``（vector/raster）、``targetFormat``、``targetSrid``、可选
  ``sourceSrid`` 与 ``encoding`` 在调用任何外部工具前完成校验；
- 输入支持多个文件/目录/ZIP（ZIP 由 core 安全解包），目录递归扫描并按
  ``REPROJECT_*_SUFFIXES`` 过滤，忽略隐藏项与 ``__MACOSX``；
- 矢量为每个输入（多图层且目标格式仅支持单图层时按图层拆分）各生成一个输出，
  命令为 ``ogr2ogr -f <driver> <out> <src> -t_srs EPSG:{targetSrid}``
  （可选 ``-s_srs``；Shapefile 追加 ``-lco ENCODING=<encoding>``）；
- 栅格用 ``gdalwarp`` 重投影（GeoTIFF → GTiff；IMG → HFA；COG 先临时 GTiff
  再 ``gdal_translate -of COG``），保持波段数、数据类型与 nodata 语义；
- 输出逐一用 ``ogrinfo`` / ``gdalinfo`` 回读校验 CRS、要素数/尺寸，并把矢量范围
  经 ``gdaltransform`` 换算为 WGS84（栅格用 ``wgs84Extent``）求并集写入 core；
- Shapefile 文件集在保留散文件的同时打包为确定性 ``<name>.zip`` 作为
  ``primary_file``；其余格式以第一个逻辑输出文件为主产物，core 会完整上传
  output_dir 目录树。
"""

from __future__ import annotations

import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler, TaskCanceledError
from gis_processor.handlers.gdal_utils import BBox
from gis_processor.handlers.toolbox_core import (
    ToolboxJob,
    expand_toolbox_inputs,
    finalize_toolbox_job,
    resolve_toolbox_job,
)
from gis_processor.handlers.toolbox_params import (
    parse_choice,
    parse_int,
    parse_optional_int,
)
from gis_processor.handlers.toolbox_raster_common import gdal_resampling
from gis_processor.handlers.toolbox_vector_common import (
    REPROJECT_RASTER_SUFFIXES,
    REPROJECT_VECTOR_SUFFIXES,
    WGS84_SRID,
    RasterInfo,
    VectorInfo,
    assert_vrt_is_local,
    derive_base_name,
    discover_files,
    input_format_label,
    inspect_raster,
    inspect_vector,
    reserve_name,
    sanitize_name,
    select_layer_sql,
    short_error,
    transform_extent_to_wgs84,
    union_bboxes,
    write_deterministic_zip,
)
from gis_processor.models import DatasetUpdate

DEFAULT_TARGET_SRID = 4490
MIN_SRID = 2000
MAX_SRID = 100000
DEFAULT_ENCODING = "UTF-8"
DEFAULT_RESAMPLING = "bilinear"
RESAMPLING_CHOICES: tuple[str, ...] = ("nearest", "bilinear", "cubic", "average")
SUPPORTED_ENCODINGS: tuple[str, ...] = (
    "UTF-8",
    "GBK",
    "GB2312",
    "GB18030",
    "BIG5",
    "ISO-8859-1",
)
_ENCODING_ALIASES: dict[str, str] = {
    "utf-8": "UTF-8",
    "utf8": "UTF-8",
    "gbk": "GBK",
    "gb2312": "GB2312",
    "gb18030": "GB18030",
    "big5": "BIG5",
    "iso-8859-1": "ISO-8859-1",
    "latin1": "ISO-8859-1",
    "latin-1": "ISO-8859-1",
}
_ENCODING_TEXT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
_COG_OPTIONS: tuple[str, ...] = (
    "COMPRESS=DEFLATE",
    "OVERVIEWS=AUTO",
    "OVERVIEW_RESAMPLING=AVERAGE",
    "BIGTIFF=IF_SAFER",
)


@dataclass(frozen=True, slots=True)
class TargetFormat:
    """目标格式的驱动与落盘约定。"""

    key: str
    driver: str
    extension: str
    multi_layer: bool
    supports_encoding: bool
    crs_mode: str  # embedded / wgs84 / none


VECTOR_TARGET_FORMATS: dict[str, TargetFormat] = {
    "shp": TargetFormat("shp", "ESRI Shapefile", ".shp", False, True, "embedded"),
    "geojson": TargetFormat("geojson", "GeoJSON", ".geojson", False, False, "embedded"),
    "gpkg": TargetFormat("gpkg", "GPKG", ".gpkg", True, False, "embedded"),
    "kml": TargetFormat("kml", "KML", ".kml", True, False, "wgs84"),
    "dxf": TargetFormat("dxf", "DXF", ".dxf", False, False, "none"),
}
RASTER_TARGET_FORMATS: dict[str, TargetFormat] = {
    "geotiff": TargetFormat("geotiff", "GTiff", ".tif", False, False, "embedded"),
    "cog": TargetFormat("cog", "COG", ".tif", False, False, "embedded"),
    "img": TargetFormat("img", "HFA", ".img", False, False, "embedded"),
}
VECTOR_FORMAT_CHOICES: tuple[str, ...] = tuple(VECTOR_TARGET_FORMATS)
RASTER_FORMAT_CHOICES: tuple[str, ...] = tuple(RASTER_TARGET_FORMATS)


@dataclass(frozen=True, slots=True)
class ReprojectToolParams:
    """已校验的 ``toolbox_format_reproject`` 参数。"""

    data_kind: str
    target_format: str
    target_srid: int | None
    source_srid: int | None
    encoding: str
    resampling: str = DEFAULT_RESAMPLING
    target_crs_name: str | None = None


def parse_encoding(raw: Any) -> str:
    """校验属性编码白名单（大小写不敏感，返回规范值）；空值回退到 UTF-8。"""

    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return DEFAULT_ENCODING
    if not isinstance(raw, str):
        raise HandlerError(f"参数 encoding 必须是字符串编码名，收到 {raw!r}")
    text = raw.strip()
    if not _ENCODING_TEXT_RE.fullmatch(text):
        raise HandlerError(f"参数 encoding 含非法字符或长度超限: {raw!r}")
    canonical = _ENCODING_ALIASES.get(text.lower())
    if canonical is None:
        raise HandlerError(
            "参数 encoding 仅支持 " + " / ".join(SUPPORTED_ENCODINGS) + f"，收到 {raw!r}"
        )
    return canonical


def parse_reproject_tool_params(params: Mapping[str, Any]) -> ReprojectToolParams:
    """严格校验格式互转/重投影参数（未知字段忽略）。"""

    if not isinstance(params, Mapping):
        raise HandlerError("toolbox_format_reproject 参数必须是 JSON 对象")
    data_kind = parse_choice(params, "dataKind", "vector", ("vector", "raster"))
    if data_kind == "vector":
        target_format = parse_choice(params, "targetFormat", "gpkg", VECTOR_FORMAT_CHOICES)
    else:
        target_format = parse_choice(params, "targetFormat", "geotiff", RASTER_FORMAT_CHOICES)
    target_srid = parse_int(
        params, "targetSrid", DEFAULT_TARGET_SRID, minimum=MIN_SRID, maximum=MAX_SRID
    )
    source_srid = parse_optional_int(params, "sourceSrid", minimum=MIN_SRID, maximum=MAX_SRID)
    encoding = parse_encoding(params.get("encoding"))
    return ReprojectToolParams(
        data_kind=data_kind,
        target_format=target_format,
        target_srid=target_srid,
        source_srid=source_srid,
        encoding=encoding,
    )


def _optional_crs_name(params: Mapping[str, Any]) -> str | None:
    raw = params.get("targetCrsName", params.get("target_crs_name"))
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise HandlerError("参数 targetCrsName 必须是字符串")
    text = raw.strip()
    return text or None


def parse_reproject_single_params(params: Any) -> ReprojectToolParams:
    """解析单职责 ``toolbox_reproject`` 参数；数据类型与输出格式稍后按输入判定。"""

    if not isinstance(params, Mapping):
        raise HandlerError("toolbox_reproject 参数必须是 JSON 对象")
    return ReprojectToolParams(
        data_kind="",
        target_format="",
        target_srid=parse_int(
            params,
            "targetSrid",
            DEFAULT_TARGET_SRID,
            minimum=MIN_SRID,
            maximum=MAX_SRID,
        ),
        source_srid=parse_optional_int(params, "sourceSrid", minimum=MIN_SRID, maximum=MAX_SRID),
        encoding=DEFAULT_ENCODING,
        resampling=parse_choice(params, "resampling", DEFAULT_RESAMPLING, RESAMPLING_CHOICES),
        target_crs_name=_optional_crs_name(params),
    )


def parse_format_convert_params(params: Any) -> ReprojectToolParams:
    """解析单职责 ``toolbox_format_convert`` 参数（仅格式转换，不做重投影）。"""

    if not isinstance(params, Mapping):
        raise HandlerError("toolbox_format_convert 参数必须是 JSON 对象")
    data_kind = parse_choice(params, "dataKind", "vector", ("vector", "raster"))
    if data_kind == "vector":
        target_format = parse_choice(params, "targetFormat", "gpkg", VECTOR_FORMAT_CHOICES)
    else:
        target_format = parse_choice(params, "targetFormat", "geotiff", RASTER_FORMAT_CHOICES)
    return ReprojectToolParams(
        data_kind=data_kind,
        target_format=target_format,
        target_srid=None,
        source_srid=None,
        encoding=parse_encoding(params.get("encoding")),
        resampling=DEFAULT_RESAMPLING,
    )


def effective_encoding(target: TargetFormat, encoding: str) -> str:
    """返回目标格式实际生效的属性编码（Shapefile 支持自定义，其余固定 UTF-8/驱动默认）。"""

    if target.supports_encoding:
        return encoding
    if target.key in ("geojson", "gpkg", "kml"):
        return "UTF-8"
    return "driver-default"


@dataclass(frozen=True, slots=True)
class VectorPlan:
    """一个矢量输出计划：来源、可选单图层选择与输出相对路径。"""

    source: Path
    layer_name: str | None
    output_name: str


@dataclass(frozen=True, slots=True)
class RasterPlan:
    """一个栅格输出计划。"""

    source: Path
    output_name: str


def plan_vector_outputs(
    sources: Sequence[Path], infos: Sequence[VectorInfo], target: TargetFormat
) -> tuple[list[VectorPlan], list[str]]:
    """规划矢量输出文件名：冲突去重；单图层目标对多图层输入按图层拆分。"""

    used: set[str] = set()
    plans: list[VectorPlan] = []
    warnings: list[str] = []
    for source, info in zip(sources, infos, strict=True):
        spatial = info.spatial_layers
        if target.multi_layer:
            stem = reserve_name(sanitize_name(source.stem, fallback="vector"), used)
            if not spatial:
                warnings.append(f"输入 {source.name} 不含带几何的图层，继续尝试转换")
            plans.append(
                VectorPlan(source=source, layer_name=None, output_name=f"{stem}{target.extension}")
            )
            continue
        if not spatial:
            warnings.append(f"输入 {source.name} 不含带几何的图层，已跳过")
            continue
        for layer in spatial:
            if len(spatial) == 1:
                out_stem = reserve_name(sanitize_name(source.stem, fallback="vector"), used)
            else:
                layer_part = sanitize_name(layer.name, fallback="layer", max_length=32)
                out_stem = reserve_name(
                    f"{sanitize_name(source.stem, fallback='vector')}__{layer_part}", used
                )
            plans.append(
                VectorPlan(
                    source=source,
                    layer_name=layer.name,
                    output_name=f"{out_stem}{target.extension}",
                )
            )
    return plans, warnings


def plan_raster_outputs(sources: Sequence[Path], target: TargetFormat) -> list[RasterPlan]:
    """规划栅格输出文件名（输入主干去重）。"""

    used: set[str] = set()
    plans: list[RasterPlan] = []
    for source in sources:
        stem = reserve_name(sanitize_name(source.stem, fallback="raster"), used)
        plans.append(RasterPlan(source=source, output_name=f"{stem}{target.extension}"))
    return plans


def build_vector_command(
    *,
    plan: VectorPlan,
    target: TargetFormat,
    output_path: Path,
    target_srid: int | None,
    source_srid: int | None,
    encoding: str,
) -> list[str]:
    """构造矢量格式转换/重投影的 ``ogr2ogr`` 命令。"""

    command = ["ogr2ogr", "-f", target.driver, str(output_path), str(plan.source)]
    if target_srid is not None:
        command += ["-t_srs", f"EPSG:{target_srid}"]
    if source_srid is not None:
        command += ["-s_srs", f"EPSG:{source_srid}"]
    if plan.layer_name is not None:
        command += ["-sql", select_layer_sql(plan.layer_name), "-nln", output_path.stem]
    if target.supports_encoding:
        command += ["-lco", f"ENCODING={encoding}"]
    if plan.source.suffix.lower() == ".dxf" and target.key != "dxf":
        command += ["-oo", "CLOSED_LINE_AS_POLYGON=YES"]
    return command


def build_raster_warp_command(
    *,
    source: Path,
    output: Path,
    output_format: str,
    target_srid: int | None,
    source_srid: int | None,
    create_options: Sequence[str] = (),
    resampling: str | None = None,
) -> list[str]:
    """构造 ``gdalwarp`` 重投影命令（参数顺序：源在前、目标在后）。"""

    command = ["gdalwarp", "-overwrite"]
    if target_srid is not None:
        command += ["-t_srs", f"EPSG:{target_srid}"]
    command += ["-of", output_format]
    if source_srid is not None:
        command += ["-s_srs", f"EPSG:{source_srid}"]
    if resampling is not None:
        command += ["-r", resampling]
    for option in create_options:
        command += ["-co", option]
    command += [str(source), str(output)]
    return command


def build_cog_translate_command(*, source: Path, output: Path) -> list[str]:
    """构造 ``gdal_translate -of COG`` 命令（在 gdalwarp 生成临时 GTiff 之后）。"""

    command = ["gdal_translate", "-of", "COG"]
    for option in _COG_OPTIONS:
        command += ["-co", option]
    command += [str(source), str(output)]
    return command


def _verify_bundle_zip(zip_path: Path, expected_entries: Sequence[str]) -> None:
    """校验确定性产物 ZIP：条目集合、安全相对路径与固定时间戳。"""

    try:
        with zipfile.ZipFile(zip_path) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(set(names)):
                raise HandlerError("ZIP 包包含重复条目")
            if sorted(names) != sorted(expected_entries):
                raise HandlerError("ZIP 包条目与预期不一致")
            for info in infos:
                if (
                    info.is_dir()
                    or info.filename.startswith("/")
                    or "\\" in info.filename
                    or ".." in info.filename.split("/")
                ):
                    raise HandlerError(f"ZIP 包包含非法条目路径: {info.filename!r}")
                if info.date_time != (1980, 1, 1, 0, 0, 0):
                    raise HandlerError("ZIP 包时间戳不固定，非确定性输出")
    except zipfile.BadZipFile as exc:
        raise HandlerError(f"ZIP 包损坏: {short_error(exc)}") from exc


def _layer_srid(layers: Sequence[Any]) -> int | None:
    """从输出图层的 SRID 列表推导单一实际 SRID（不一致或未知时返回 ``None``）。"""

    known = {layer.srid for layer in layers if getattr(layer, "srid", None) is not None}
    if len(known) == 1:
        return next(iter(known))
    return None


class ToolboxFormatReprojectHandler(JobHandler):
    """矢量/栅格格式互转与批量重投影算子（``toolbox_format_reproject``）。"""

    job_type = "toolbox_format_reproject"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        ctx.check_cancelled()
        tb = resolve_toolbox_job(ctx)
        params = parse_reproject_tool_params(tb.tool_params)
        ctx.report_progress(5)
        roots = expand_toolbox_inputs(ctx, tb)
        is_vector = params.data_kind == "vector"
        suffixes = REPROJECT_VECTOR_SUFFIXES if is_vector else REPROJECT_RASTER_SUFFIXES
        sources = discover_files(roots, suffixes)
        if not sources:
            kind_label = "矢量" if is_vector else "栅格"
            allowed = " / ".join(suffixes)
            raise HandlerError(
                f"未找到可转换的{kind_label}文件（支持 {allowed}，可放在目录或 ZIP 中）"
            )
        warnings: list[str] = []
        base_name = derive_base_name(tb)
        work_dir = ctx.scratch_dir / "format_reproject"
        work_dir.mkdir(parents=True, exist_ok=True)
        if is_vector:
            return self._run_vector(
                ctx, tb, params, sources, base_name=base_name, warnings=warnings
            )
        return self._run_raster(ctx, tb, params, sources, base_name=base_name, warnings=warnings)

    # ------------------------------------------------------------------
    # 矢量
    # ------------------------------------------------------------------
    def _run_vector(
        self,
        ctx: JobContext,
        tb: ToolboxJob,
        params: ReprojectToolParams,
        sources: Sequence[Path],
        *,
        base_name: str,
        warnings: list[str],
    ) -> DatasetUpdate:
        target = VECTOR_TARGET_FORMATS[params.target_format]
        reprojecting = params.target_srid is not None
        requires_source_crs = reprojecting or target.key == "kml"
        infos: list[VectorInfo] = []
        for source in sources:
            ctx.check_cancelled()
            info = inspect_vector(ctx, source)
            if params.source_srid is None and requires_source_crs:
                missing = [layer.name for layer in info.spatial_layers if not layer.has_crs]
                if missing:
                    if target.key == "kml" and not reprojecting:
                        raise HandlerError(
                            f"输入文件 {source.name} 缺少坐标系信息，无法转换为 WGS84 的 KML；"
                            "请通过 sourceSrid 指定源坐标系（EPSG 编码）"
                        )
                    raise HandlerError(
                        f"输入文件 {source.name} 缺少坐标系信息，无法重投影；"
                        "请通过 sourceSrid 指定源坐标系（EPSG 编码）"
                    )
            else:
                detected = sorted(
                    {layer.srid for layer in info.spatial_layers if layer.srid is not None}
                )
                if any(srid != params.source_srid for srid in detected):
                    warnings.append(
                        f"已按 sourceSrid=EPSG:{params.source_srid} 解释 {source.name} 的坐标系"
                        f"（忽略其自带 CRS: {', '.join(f'EPSG:{item}' for item in detected)}）"
                    )
            infos.append(info)

        effective = effective_encoding(target, params.encoding)
        if not target.supports_encoding and params.encoding != DEFAULT_ENCODING:
            warnings.append(
                f"目标格式 {params.target_format} 不支持自定义属性编码，"
                f"encoding={params.encoding} 未生效（实际按 {effective} 写出）"
            )
        effective_target_srid = WGS84_SRID if target.key == "kml" else params.target_srid
        if target.key == "kml":
            if params.target_srid is None:
                warnings.append("KML 固定以 WGS84（EPSG:4326）存储，已自动转换到 EPSG:4326")
            elif params.target_srid != WGS84_SRID:
                warnings.append(
                    f"KML 固定以 WGS84（EPSG:4326）存储，targetSrid={params.target_srid} 未生效；"
                    "输出坐标系为 EPSG:4326"
                )
        if target.key == "dxf":
            if params.target_srid is not None:
                warnings.append(
                    "DXF 不保存坐标系定义，也不支持一般业务属性字段；坐标已转换到 "
                    f"EPSG:{params.target_srid}，属性字段丢失（几何保留）"
                )
            else:
                warnings.append(
                    "DXF 不保存坐标系定义，也不支持一般业务属性字段；"
                    "坐标保持源坐标系，属性字段丢失（几何保留）"
                )
        plans, plan_warnings = plan_vector_outputs(sources, infos, target)
        warnings.extend(plan_warnings)
        if not plans:
            raise HandlerError("输入矢量数据不含带几何的图层，没有可转换的内容")
        ctx.report_progress(15)

        outputs: list[dict[str, Any]] = []
        output_bboxes: list[BBox | None] = []
        resolved_srids: set[int] = set()
        total_features = 0
        all_files: list[str] = []
        logical_files: list[str] = []
        info_by_source = dict(zip(sources, infos, strict=True))
        for index, plan in enumerate(plans):
            ctx.check_cancelled()
            output_path = tb.output_dir / plan.output_name
            command = build_vector_command(
                plan=plan,
                target=target,
                output_path=output_path,
                target_srid=effective_target_srid,
                source_srid=params.source_srid,
                encoding=params.encoding,
            )
            try:
                ctx.run_gdal(command)
            except TaskCanceledError:
                raise
            except HandlerError as exc:
                raise HandlerError(
                    f"转换 {plan.source.name} 到 {params.target_format} 失败: {short_error(exc)}"
                ) from exc
            if not output_path.is_file() or output_path.stat().st_size <= 0:
                raise HandlerError(
                    f"转换 {plan.source.name} 未生成有效输出文件: {plan.output_name}"
                )
            sidecars: list[str] = []
            if target.key == "shp":
                required = [".shp", ".shx", ".dbf"]
                missing = [
                    suffix for suffix in required if not output_path.with_suffix(suffix).is_file()
                ]
                if missing:
                    raise HandlerError(
                        f"Shapefile 输出不完整（缺少 {', '.join(missing)}）: {plan.output_name}"
                    )
                if not output_path.with_suffix(".prj").is_file():
                    warnings.append(
                        f"Shapefile {plan.output_name} 未生成 .prj，目标坐标系可能未写入"
                    )
                for suffix in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix", ".sbn", ".sbx"):
                    companion = output_path.with_suffix(suffix)
                    if companion.is_file() and companion.stat().st_size > 0:
                        sidecars.append(companion.name)
                all_files.extend(sidecars)

            out_info = inspect_vector(ctx, output_path)
            actual_srid = (
                WGS84_SRID if target.key == "kml" else _layer_srid(out_info.spatial_layers)
            )
            source_spatial = info_by_source[plan.source].spatial_layers
            source_layer_srid = next(
                (
                    layer.srid
                    for layer in source_spatial
                    if plan.layer_name is None or layer.name == plan.layer_name
                    if layer.srid is not None
                ),
                None,
            )
            resolved_srid = (
                actual_srid
                if actual_srid is not None
                else (
                    effective_target_srid
                    if effective_target_srid is not None
                    else source_layer_srid
                )
            )
            if resolved_srid is not None:
                resolved_srids.add(resolved_srid)

            layer_bboxes: list[BBox | None] = []
            for layer in out_info.spatial_layers:
                if layer.extent is None:
                    continue
                if target.key == "kml":
                    bbox = transform_extent_to_wgs84(ctx, layer.extent, WGS84_SRID)
                elif target.key == "dxf":
                    bbox_crs = (
                        effective_target_srid
                        if effective_target_srid is not None
                        else source_layer_srid
                    )
                    if bbox_crs is None:
                        warnings.append(
                            f"无法确定 DXF 输出 {plan.output_name} 的坐标系，跳过范围换算"
                        )
                        continue
                    bbox = transform_extent_to_wgs84(ctx, layer.extent, bbox_crs)
                else:
                    bbox_crs = resolved_srid if resolved_srid is not None else source_layer_srid
                    if bbox_crs is None:
                        warnings.append(f"无法确定输出 {plan.output_name} 的坐标系，跳过范围换算")
                        continue
                    bbox = transform_extent_to_wgs84(ctx, layer.extent, bbox_crs)
                layer_bboxes.append(bbox)
            output_bbox = union_bboxes(layer_bboxes)
            if output_bbox is not None:
                output_bboxes.append(output_bbox)
            elif out_info.spatial_layers:
                warnings.append(f"无法计算输出 {plan.output_name} 的 WGS84 范围")

            feature_count = sum(layer.feature_count or 0 for layer in out_info.spatial_layers)
            total_features += feature_count
            if feature_count == 0:
                warnings.append(f"输出 {plan.output_name} 不含任何要素")
            size_bytes = (
                sum((tb.output_dir / name).stat().st_size for name in sidecars)
                if sidecars
                else output_path.stat().st_size
            )
            entry: dict[str, Any] = {
                "path": plan.output_name,
                "source": plan.source.name,
                "format": target.key,
                "driver": out_info.driver,
                "srid": resolved_srid,
                "sridStored": actual_srid is not None,
                "featureCount": feature_count,
                "layerCount": len(out_info.layers),
                "layers": [
                    {
                        "name": layer.name,
                        "featureCount": layer.feature_count,
                        "srid": layer.srid,
                    }
                    for layer in out_info.layers
                ],
                "sizeBytes": size_bytes,
            }
            if sidecars:
                entry["sidecars"] = sidecars
            outputs.append(entry)
            logical_files.append(plan.output_name)
            ctx.report_progress(20 + int(40 * (index + 1) / len(plans)))

        primary_file = logical_files[0]
        bundle_name: str | None = None
        if target.key == "shp":
            bundle_name = (
                f"{Path(logical_files[0]).stem}.zip" if len(plans) == 1 else f"{base_name}_shp.zip"
            )
            bundle_path = tb.output_dir / bundle_name
            write_deterministic_zip(
                bundle_path, [(relative, tb.output_dir / relative) for relative in all_files]
            )
            _verify_bundle_zip(bundle_path, all_files)
            primary_file = bundle_name
        ctx.report_progress(75)

        bbox = union_bboxes(output_bboxes)
        sorted_srids = sorted(resolved_srids)
        job_srid = (
            sorted_srids[0]
            if len(sorted_srids) == 1
            else (effective_target_srid if effective_target_srid is not None else None)
        )
        summary: dict[str, Any] = {
            "dataKind": "vector",
            "targetFormat": params.target_format,
            "sourceSrid": params.source_srid,
            "targetSrid": params.target_srid,
            "targetCrsName": params.target_crs_name,
            "reprojected": reprojecting,
            "resampling": params.resampling,
            "encoding": params.encoding,
            "effectiveEncoding": effective,
            "inputCount": len(sources),
            "outputCount": len(plans),
            "featureCount": total_features,
            "outputs": outputs,
            "outputSrids": sorted_srids,
            "bboxSrid": WGS84_SRID,
            "primaryFile": primary_file,
            "inputFormat": sorted({input_format_label(source) for source in sources}),
        }
        if bundle_name is not None:
            summary["bundle"] = bundle_name
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bbox,
            srid=job_srid,
            primary_file=primary_file,
            warnings=warnings,
        )

    # ------------------------------------------------------------------
    # 栅格
    # ------------------------------------------------------------------
    def _run_raster(
        self,
        ctx: JobContext,
        tb: ToolboxJob,
        params: ReprojectToolParams,
        sources: Sequence[Path],
        *,
        base_name: str,
        warnings: list[str],
    ) -> DatasetUpdate:
        target = RASTER_TARGET_FORMATS[params.target_format]
        reprojecting = params.target_srid is not None
        infos: list[RasterInfo] = []
        for source in sources:
            ctx.check_cancelled()
            if source.suffix.lower() == ".vrt":
                assert_vrt_is_local(source)
            info = inspect_raster(ctx, source)
            if reprojecting and params.source_srid is None and not info.has_crs:
                raise HandlerError(
                    f"输入文件 {source.name} 缺少坐标系信息，无法重投影；"
                    "请通过 sourceSrid 指定源坐标系（EPSG 编码）"
                )
            if (
                params.source_srid is not None
                and info.srid is not None
                and info.srid != params.source_srid
            ):
                warnings.append(
                    f"已按 sourceSrid=EPSG:{params.source_srid} 解释 {source.name} 的坐标系"
                    f"（忽略其自带 CRS: EPSG:{info.srid}）"
                )
            infos.append(info)
        if params.encoding != DEFAULT_ENCODING:
            warnings.append(
                f"dataKind=raster 不使用 encoding 参数，已忽略 encoding={params.encoding}"
            )
        plans = plan_raster_outputs(sources, target)
        ctx.report_progress(15)
        work_dir = ctx.scratch_dir / "format_reproject"
        work_dir.mkdir(parents=True, exist_ok=True)

        outputs: list[dict[str, Any]] = []
        output_bboxes: list[BBox | None] = []
        resolved_srids: set[int] = set()
        for index, (plan, source_info) in enumerate(zip(plans, infos, strict=True)):
            ctx.check_cancelled()
            output_path = tb.output_dir / plan.output_name
            warp_resampling = gdal_resampling(params.resampling) if reprojecting else None
            if target.key == "cog":
                intermediate = work_dir / f"cog_{index:03d}.tif"
                warp_command = build_raster_warp_command(
                    source=plan.source,
                    output=intermediate,
                    output_format="GTiff",
                    target_srid=params.target_srid,
                    source_srid=params.source_srid,
                    create_options=("TILED=YES",),
                    resampling=warp_resampling,
                )
                translate_command: list[str] | None = build_cog_translate_command(
                    source=intermediate, output=output_path
                )
            else:
                output_format = "HFA" if target.key == "img" else "GTiff"
                options = ("TILED=YES", "COMPRESS=DEFLATE") if target.key == "geotiff" else ()
                warp_command = build_raster_warp_command(
                    source=plan.source,
                    output=output_path,
                    output_format=output_format,
                    target_srid=params.target_srid,
                    source_srid=params.source_srid,
                    create_options=options,
                    resampling=warp_resampling,
                )
                translate_command = None
            try:
                ctx.run_gdal(warp_command)
                if translate_command is not None:
                    ctx.run_gdal(translate_command)
            except TaskCanceledError:
                raise
            except HandlerError as exc:
                raise HandlerError(
                    f"栅格重投影 {plan.source.name} 到 {params.target_format} 失败: "
                    f"{short_error(exc)}"
                ) from exc
            if not output_path.is_file() or output_path.stat().st_size <= 0:
                raise HandlerError(
                    f"栅格重投影 {plan.source.name} 未生成有效输出文件: {plan.output_name}"
                )
            out_info = inspect_raster(ctx, output_path)
            expected_driver = "HFA" if target.key == "img" else "GTiff"
            if out_info.driver != expected_driver:
                raise HandlerError(
                    f"输出 {plan.output_name} 驱动为 {out_info.driver or '未知'}，"
                    f"预期 {expected_driver}"
                )
            if target.key == "cog" and out_info.layout != "COG":
                warnings.append(
                    f"输出 {plan.output_name} 未报告 COG 布局（LAYOUT={out_info.layout!r}），"
                    "已按 gdal_translate -of COG 生成，请以 gdalinfo 结果为准"
                )
            if (
                params.target_srid is not None
                and out_info.srid is not None
                and out_info.srid != params.target_srid
            ):
                warnings.append(
                    f"输出 {plan.output_name} 实际 SRID={out_info.srid} 与 "
                    f"targetSrid={params.target_srid} 不一致"
                )
            resolved_srid = (
                out_info.srid
                if out_info.srid is not None
                else (params.target_srid if params.target_srid is not None else source_info.srid)
            )
            if resolved_srid is not None:
                resolved_srids.add(resolved_srid)
            if out_info.bbox is not None:
                output_bboxes.append(out_info.bbox)
            else:
                warnings.append(f"无法从 gdalinfo 获取输出 {plan.output_name} 的 WGS84 范围")
            if out_info.band_count != source_info.band_count:
                warnings.append(
                    f"输出 {plan.output_name} 波段数 {out_info.band_count} 与源 "
                    f"{source_info.band_count} 不一致"
                )
            if (
                source_info.data_type is not None
                and out_info.data_type is not None
                and out_info.data_type != source_info.data_type
            ):
                warnings.append(
                    f"输出 {plan.output_name} 数据类型 {out_info.data_type} 与源 "
                    f"{source_info.data_type} 不一致"
                )
            entry = {
                "path": plan.output_name,
                "source": plan.source.name,
                "format": target.key,
                "driver": out_info.driver,
                "srid": resolved_srid,
                "sridStored": out_info.has_crs,
                "width": out_info.width,
                "height": out_info.height,
                "bandCount": out_info.band_count,
                "dataType": out_info.data_type,
                "sizeBytes": output_path.stat().st_size,
            }
            if out_info.layout is not None:
                entry["layout"] = out_info.layout
            if target.key == "cog":
                entry["isCog"] = out_info.layout == "COG"
            outputs.append(entry)
            ctx.report_progress(20 + int(45 * (index + 1) / len(plans)))

        bbox = union_bboxes(output_bboxes)
        sorted_srids = sorted(resolved_srids)
        job_srid = (
            sorted_srids[0]
            if len(sorted_srids) == 1
            else (params.target_srid if params.target_srid is not None else None)
        )
        logical_files = [plan.output_name for plan in plans]
        primary_file = logical_files[0]
        summary: dict[str, Any] = {
            "dataKind": "raster",
            "targetFormat": params.target_format,
            "sourceSrid": params.source_srid,
            "targetSrid": params.target_srid,
            "targetCrsName": params.target_crs_name,
            "reprojected": reprojecting,
            "resampling": params.resampling,
            "encoding": params.encoding,
            "effectiveEncoding": None,
            "inputCount": len(sources),
            "outputCount": len(plans),
            "outputs": outputs,
            "outputSrids": sorted_srids,
            "bboxSrid": WGS84_SRID,
            "primaryFile": primary_file,
            "inputFormat": sorted({input_format_label(source) for source in sources}),
        }
        return finalize_toolbox_job(
            ctx,
            tb,
            summary=summary,
            bbox=bbox,
            srid=job_srid,
            primary_file=primary_file,
            warnings=warnings,
        )


class ToolboxReprojectHandler(ToolboxFormatReprojectHandler):
    """单职责坐标系重投影（``toolbox_reproject``）。

    ``targetSrid`` 必填/默认 4490；矢量统一输出 GeoPackage，栅格统一输出 GeoTIFF；
    输入可为矢量或栅格之一（由实际文件后缀判别），不混合处理。
    """

    job_type = "toolbox_reproject"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        ctx.check_cancelled()
        params = parse_reproject_single_params(ctx.job.params_json)
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(5)
        roots = expand_toolbox_inputs(ctx, tb)
        vector_sources = discover_files(roots, REPROJECT_VECTOR_SUFFIXES)
        raster_sources = discover_files(roots, REPROJECT_RASTER_SUFFIXES)
        if vector_sources and raster_sources:
            raise HandlerError(
                "toolbox_reproject 一次只能重投影一类数据，当前输入同时包含矢量与栅格文件；"
                "请拆分任务后分别提交"
            )
        if not vector_sources and not raster_sources:
            raise HandlerError(
                "未找到可重投影的矢量或栅格文件（矢量支持 "
                + " / ".join(REPROJECT_VECTOR_SUFFIXES)
                + "；栅格支持 "
                + " / ".join(REPROJECT_RASTER_SUFFIXES)
                + "）"
            )
        base_name = derive_base_name(tb)
        warnings: list[str] = []
        if vector_sources:
            resolved_params = replace(params, data_kind="vector", target_format="gpkg")
            return self._run_vector(
                ctx,
                tb,
                resolved_params,
                vector_sources,
                base_name=base_name,
                warnings=warnings,
            )
        resolved_params = replace(params, data_kind="raster", target_format="geotiff")
        return self._run_raster(
            ctx,
            tb,
            resolved_params,
            raster_sources,
            base_name=base_name,
            warnings=warnings,
        )


class ToolboxFormatConvertHandler(ToolboxFormatReprojectHandler):
    """单职责数据格式转换（``toolbox_format_convert``，不做重投影）。"""

    job_type = "toolbox_format_convert"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        ctx.check_cancelled()
        params = parse_format_convert_params(ctx.job.params_json)
        tb = resolve_toolbox_job(ctx)
        ctx.report_progress(5)
        roots = expand_toolbox_inputs(ctx, tb)
        is_vector = params.data_kind == "vector"
        suffixes = REPROJECT_VECTOR_SUFFIXES if is_vector else REPROJECT_RASTER_SUFFIXES
        sources = discover_files(roots, suffixes)
        if not sources:
            kind_label = "矢量" if is_vector else "栅格"
            raise HandlerError(
                f"未找到可转换的{kind_label}文件（支持 {' / '.join(suffixes)}，"
                "可放在目录或 ZIP 中）"
            )
        base_name = derive_base_name(tb)
        warnings: list[str] = []
        if is_vector:
            return self._run_vector(
                ctx, tb, params, sources, base_name=base_name, warnings=warnings
            )
        return self._run_raster(ctx, tb, params, sources, base_name=base_name, warnings=warnings)


__all__ = [
    "RASTER_FORMAT_CHOICES",
    "RASTER_TARGET_FORMATS",
    "VECTOR_FORMAT_CHOICES",
    "VECTOR_TARGET_FORMATS",
    "RasterPlan",
    "ReprojectToolParams",
    "TargetFormat",
    "ToolboxFormatConvertHandler",
    "ToolboxFormatReprojectHandler",
    "ToolboxReprojectHandler",
    "VectorPlan",
    "build_cog_translate_command",
    "build_raster_warp_command",
    "build_vector_command",
    "effective_encoding",
    "parse_encoding",
    "parse_format_convert_params",
    "parse_reproject_single_params",
    "parse_reproject_tool_params",
    "plan_raster_outputs",
    "plan_vector_outputs",
]
