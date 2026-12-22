"""``package_3dtiles`` 算子：校验 3D Tiles ZIP 或封装单个 .glb/.gltf 并写入 gis-models。"""

from __future__ import annotations

import json
import shutil
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.handlers.model3d import (
    BoundingInfo,
    LocationParams,
    build_single_model_tileset,
    fallback_location,
    inspect_tileset_package,
    parse_location_params,
    validate_single_model_file,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate
from gis_processor.security.archive import ArchiveError, safe_extract_zip
from gis_processor.storage.s3_client import (
    UploadCanceledError,
    build_model_prefix,
    build_model_tileset_key,
    safe_suffix_from_key,
)

_LOGGER = get_logger(__name__)


def download_model_source(ctx: JobContext) -> tuple[Path, str | None, bool]:
    """下载 model_3d 原始文件；返回 (本地路径或解包目录, 原始扩展名, 是否已解包)。"""

    raw_key = ctx.dataset.raw_key
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise HandlerError("数据集缺少 raw_key，无法读取原始 3D 模型")
    try:
        suffix = safe_suffix_from_key(raw_key)
    except ValueError as exc:
        raise HandlerError(f"非法的原始对象 Key: {exc}") from exc
    ctx.check_cancelled()
    ctx.report_progress(8)
    destination = ctx.input_dir / f"source{suffix or '.bin'}"
    try:
        downloaded = ctx.storage.download_raw(raw_key, destination)
    except Exception as exc:
        if isinstance(exc, HandlerError):
            raise
        raise HandlerError(f"从 gis-raw 下载原始 3D 模型失败: {exc}") from exc
    source = Path(downloaded)
    ctx.check_cancelled()
    ctx.report_progress(15)

    is_archive = suffix == ".zip" or (
        suffix not in (".glb", ".gltf", ".zip") and zipfile.is_zipfile(source)
    )
    if not is_archive:
        if suffix not in (".glb", ".gltf"):
            raise HandlerError(
                "package_3dtiles 仅支持 .zip 3D Tiles 包、单 .glb 或单 .gltf；"
                f"收到 {suffix or '<无扩展名>'}"
            )
        return source, suffix, False

    extract_dir = ctx.input_dir / "extracted"
    ctx.report_progress(20)
    try:
        extraction = safe_extract_zip(
            source,
            extract_dir,
            max_files=ctx.settings.max_zip_files,
            max_bytes=ctx.settings.max_extract_bytes,
        )
    except ArchiveError as exc:
        raise HandlerError(f"3D Tiles ZIP 安全解包失败: {exc}") from exc
    ctx.check_cancelled()
    if extraction.file_count == 0:
        raise HandlerError("3D Tiles ZIP 归档为空")
    ctx.report_progress(30)
    return extract_dir, suffix, True


def _resolve_package_bounds(
    bounding: BoundingInfo,
    location: LocationParams,
) -> tuple[BoundingInfo, list[str]]:
    """优先采用 tileset 包围体；无法解析时回退到 params_json 定位。"""

    warnings = [*bounding.warnings]
    if (
        bounding.bbox is not None
        and bounding.center_lng is not None
        and bounding.center_lat is not None
    ):
        return bounding, warnings
    fallback = fallback_location(location)
    if fallback.bbox is not None:
        warnings.append("tileset 包围体不可用或不完整，已回退到 params_json 定位参数")
    warnings.extend(fallback.warnings)
    return fallback, warnings


def _geometric_error_param(params: Mapping[str, Any] | None) -> float:
    if not isinstance(params, Mapping):
        return 0.0
    raw = params.get("geometricError", params.get("geometric_error"))
    if raw is None:
        return 0.0
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise HandlerError("geometricError 必须是有限非负数")
    value = float(raw)
    if value != value or value in (float("inf"), float("-inf")) or value < 0:
        raise HandlerError("geometricError 必须是有限非负数")
    return value


class Package3DTilesHandler(JobHandler):
    """校验并打包 3D Tiles：ZIP 原样上传，单模型生成含 transform 的 tileset.json。"""

    job_type = "package_3dtiles"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        """执行 3D Tiles 打包并回写 artifact_key、bbox、center_* 与 meta_json。"""

        if resolve_asset_kind(ctx.dataset) != "model_3d":
            current = ctx.dataset.category or ctx.dataset.data_type
            raise HandlerError(f"package_3dtiles 仅支持 model_3d 类别，当前为 {current!r}")
        raw_obj = ctx.job.params_json if isinstance(ctx.job.params_json, Mapping) else {}
        location = parse_location_params(raw_obj)
        source, suffix, is_archive = download_model_source(ctx)
        prefix = build_model_prefix(ctx.dataset.id)

        if is_archive:
            inspection = inspect_tileset_package(source)
            ctx.check_cancelled()
            ctx.report_progress(42)
            bounding, warnings = _resolve_package_bounds(inspection.summary.bounding, location)
            upload_root = inspection.root_dir
            tile_count = inspection.summary.tile_count
            total_bytes = inspection.total_bytes
            file_formats = list(inspection.file_formats)
            model_file_count = inspection.model_file_count
            geometric_error = inspection.summary.geometric_error
            asset_version = inspection.summary.asset_version
            packaging_mode = "zip"
        else:
            assert source is not None and suffix in (".glb", ".gltf")
            model_format, model_version = validate_single_model_file(source)
            geometric_error = _geometric_error_param(raw_obj)
            lng = location.lng
            lat = location.lat
            alt = location.alt if location.alt is not None else 0.0
            if location.bbox is not None:
                bounds = location.bbox
                west, south, east, north = bounds
                if lng is None or lat is None:
                    lng = (west + east) / 2.0
                    lat = (south + north) / 2.0
            elif lng is not None and lat is not None:
                padding = 0.01
                bounds = (
                    max(-180.0, lng - padding),
                    max(-90.0, lat - padding),
                    min(180.0, lng + padding),
                    min(90.0, lat + padding),
                )
            else:
                lng, lat, alt = 0.0, 0.0, 0.0
                bounds = (-0.01, -0.01, 0.01, 0.01)
                _LOGGER.info("package3d.default_location_used", dataset_id=ctx.dataset.id)
            assert lng is not None and lat is not None
            model_filename = f"model{'.glb' if model_format == 'glb' else '.gltf'}"
            upload_root = ctx.output_dir / "models"
            upload_root.mkdir(parents=True, exist_ok=True)
            model_target = upload_root / model_filename
            try:
                shutil.copyfile(source, model_target)
            except OSError as exc:
                raise HandlerError(f"复制模型文件失败: {exc}") from exc
            tileset = build_single_model_tileset(
                model_filename=model_filename,
                lng=lng,
                lat=lat,
                alt=alt,
                bounds=bounds,
                geometric_error=geometric_error,
            )
            try:
                (upload_root / "tileset.json").write_text(
                    json.dumps(tileset, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
            except OSError as exc:
                raise HandlerError(f"写入 tileset.json 失败: {exc}") from exc
            ctx.check_cancelled()
            ctx.report_progress(42)
            bounding = BoundingInfo(
                bbox=bounds,
                center_lng=lng,
                center_lat=lat,
                center_alt=alt,
                method="params_bbox"
                if location.bbox is not None
                else ("params_lnglat" if location.lng is not None else "default_origin"),
                warnings=(),
            )
            warnings = []
            tile_count = 1
            file_formats = [model_format]
            model_file_count = 1
            asset_version = model_version
            total_bytes = (model_target.stat().st_size) + (
                (upload_root / "tileset.json").stat().st_size
            )
            packaging_mode = f"single_{model_format}"

        ctx.check_cancelled()
        ctx.report_progress(50)

        def upload_progress(done: int, total: int) -> None:
            if total <= 0:
                return
            ctx.report_progress(min(94, 50 + int(done * 44 / total)))

        bucket = ctx.settings.s3_models_bucket
        try:
            upload = ctx.storage.upload_directory(
                bucket,
                prefix,
                upload_root,
                progress_callback=upload_progress,
                cancel_check=ctx.cancel_event.is_set,
            )
        except UploadCanceledError as exc:
            ctx.check_cancelled()
            raise HandlerError(f"3D Tiles 上传被取消: {exc}") from exc
        except Exception as exc:
            if isinstance(exc, HandlerError):
                raise
            raise HandlerError(f"上传 3D Tiles 到 gis-models 失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(96)

        meta: dict[str, Any] = {
            "kind": "model_3d",
            "modelFormat": "3dtiles",
            "packagingMode": packaging_mode,
            "tileCount": tile_count,
            "modelFileCount": model_file_count,
            "fileFormats": file_formats,
            "totalBytes": total_bytes,
            "fileCount": upload.file_count,
            "geometricError": geometric_error,
            "assetVersion": asset_version,
            "tilesetKey": build_model_tileset_key(ctx.dataset.id),
        }
        if bounding.method is not None:
            meta["boundingMethod"] = bounding.method
        if warnings:
            meta["warnings"] = list(dict.fromkeys(warnings))

        return DatasetUpdate(
            status="ready",
            artifact_key=build_model_tileset_key(ctx.dataset.id),
            bbox=bounding.bbox,
            center_lng=bounding.center_lng,
            center_lat=bounding.center_lat,
            center_alt=bounding.center_alt,
            meta_json=meta,
        )


__all__ = ["Package3DTilesHandler", "download_model_source"]
