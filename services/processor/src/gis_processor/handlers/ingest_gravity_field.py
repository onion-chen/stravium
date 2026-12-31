"""``ingest_gravity_field`` 算子：上传重力场/时变场数据的直接入库（heavy 队列）。

输入与校验
==========

- 直接重任务：``ctx.job.dataset_id == ctx.dataset.id``，且
  ``resolve_asset_kind(ctx.dataset) == "gravity_field"``；否则抛中文 ``HandlerError``。
- ``raw_key`` 必须非空、为 ``gis-raw`` 内的相对 Key（拒绝 URL、``/vsi*`` 虚拟路径、
  路径穿越/反斜杠/绝对路径等，由 ``safe_suffix_from_key`` 复核），扩展名须为
  ``.nc/.nc4/.tif/.tiff/.gfc/.shc/.csv/.json/.zip``。``params_json`` 一律忽略（``{}`` 或
  任意键均接受），不做参数校验。
- 原始文件只从 ``gis-raw`` 只读下载到任务目录，绝不写入 raw 桶；ZIP 经
  ``safe_extract_zip`` 解包到 ``input/extracted``（``max_zip_files`` /
  ``max_extract_bytes`` 限额；拒绝 Zip Slip、符号链接、加密/特殊成员、空归档）。

解析与产物
==========

- 各格式解析、ZIP 内文件选择/多历元合并、网格归一化与 manifest 构建全部位于
  :mod:`gis_processor.handlers.gravity_field_core`（详见其模块 docstring）；本模块只负责
  校验、下载、解包、调度、落盘、上传与回写。
- 产物写入 ``output/gravity/``：``manifest.json`` + ``frames/{index:04d}.f32``（小端
  float32、行优先、行北到南、经度升序）。帧数据直接由解析结果编码；不生成预览 PNG。
- 上传：只调用 ``ctx.storage.upload_directory`` 一次，桶为
  ``ctx.settings.s3_gravity_bucket``（默认 ``gis-cog``），前缀 ``gravity/{datasetId}``；
  上传后校验 bucket/prefix/文件数/Key 集合/总字节数，任何不一致均失败。
- 回写：``DatasetUpdate(status="ready", artifact_key="gravity/{id}/manifest.json",
  bbox=..., srid=4326, meta_json=...)``；``meta_json`` 含 ``kind="gravity_field"``、
  ``generator="ingest_gravity_field"``、``schemaVersion``、``fieldType``、``quantity``、
  ``unit``、``timeVarying``、``grid``、``valueRange``、``bbox``、``epochs``（紧凑）、
  ``frameCount``、``artifactKey``、``sourceKey``、``sourceFormat``、``fileCount``、
  ``totalBytes``、``fileFormats`` 及可选 ``warnings``/``metadata``。不写 ``center_*``
  （控制面使用 bbox 定位）；``srid`` 固定 4326（经纬度规则网格）。

进度与取消
==========

``5``（校验后）→ ``15``（下载后）→ ``20``（ZIP 解包前，仅 ZIP）→ ``25``（ZIP 解包后，
仅 ZIP）→ ``30``（解析开始前）→ ``50``（解析完成）→ ``70``（帧与 manifest 落盘）→
``85``（上传开始）→ ``85 + int(done*10/total)``（逐文件，上限 95）→ ``96``（上传校验后）；
成功由 Worker/Repository 统一置 ``100``。取消检查覆盖校验后、下载后、解包后、解析前、
解析中（核心循环经 ``ctx.check_cancelled`` 回调）、编码/落盘逐帧、上传前与上传后；
取消统一抛 ``TaskCanceledError``（``HandlerError`` 子类），不会回写成功。

限制：NetCDF classic 由纯 Python 解析（CDF-1/2/5）；HDF5/NetCDF-4 需可选 ``netCDF4``
依赖，缺失时给出明确中文错误；GeoTIFF 需 GDAL（``gdalinfo``/``gdal_translate``/
``gdalwarp``）且要求有地理配准，重投影统一到 EPSG:4326；球谐仅合成静态系数（默认
181×91、最高 120 阶），忽略 ``gfct/trnd/acos/asin`` 行并写 warning。其它细节见核心模块
docstring 与 ``docs/TASKS.md``。
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.handlers.gravity_field_core import (
    SUPPORTED_SUFFIXES,
    GravityField,
    GravityFieldError,
    build_artifact,
    build_dataset_meta,
    load_zip_field,
    parse_csv,
    parse_geotiff,
    parse_json,
    parse_netcdf,
    parse_spherical_harmonics,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate
from gis_processor.security.archive import ArchiveError, safe_extract_zip
from gis_processor.storage.s3_client import (
    UploadCanceledError,
    build_gravity_prefix,
    safe_suffix_from_key,
)

_LOGGER = get_logger(__name__)

#: 任何形如 ``vsi.../`` 的 Key 片段（含 ``raw/vsicurl/...``）都视为虚拟路径并拒绝。
_VSI_PATH_RE = re.compile(r"(?:^|/)vsi[a-z0-9_]+/", re.IGNORECASE)
#: 直接重任务：任务必须绑定上传的数据集本身。
_DIRECT_JOB_ERROR = (
    "ingest_gravity_field 是直接重任务，要求 job.dataset_id 与 dataset.id 一致："
    "job.dataset_id={job}, dataset.id={dataset}"
)


def _validate_input(ctx: JobContext) -> tuple[str, str]:
    """校验任务/数据集/raw_key 并返回 ``(raw_key, suffix)``（不产生任何 IO）。"""

    if ctx.job.dataset_id != ctx.dataset.id:
        raise HandlerError(_DIRECT_JOB_ERROR.format(job=ctx.job.dataset_id, dataset=ctx.dataset.id))
    kind = resolve_asset_kind(ctx.dataset)
    if kind != "gravity_field":
        current = ctx.dataset.category or ctx.dataset.data_type or kind
        raise HandlerError(
            f"ingest_gravity_field 仅支持 gravity_field 类别的数据集，当前为 {current!r}"
        )
    raw_key = ctx.dataset.raw_key
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise HandlerError("重力场数据集缺少 raw_key，无法读取原始文件")
    if raw_key != raw_key.strip():
        raise HandlerError("重力场数据集的 raw_key 不能包含首尾空白")
    if "://" in raw_key:
        raise HandlerError("raw_key 不能包含 URL（仅接受 gis-raw 内的相对对象 Key）")
    if _VSI_PATH_RE.search(raw_key):
        raise HandlerError("raw_key 不能使用 GDAL /vsi 虚拟路径")
    try:
        suffix = safe_suffix_from_key(raw_key)
    except ValueError as exc:
        raise HandlerError(f"重力场数据集 raw_key 非法: {exc}") from exc
    if suffix not in SUPPORTED_SUFFIXES:
        supported = "/".join(SUPPORTED_SUFFIXES)
        raise HandlerError(
            f"ingest_gravity_field 仅支持 {supported} 格式，收到 {suffix or '<无扩展名>'}"
        )
    return raw_key, suffix


def _make_file_parser(ctx: JobContext) -> Callable[[Path], GravityField]:
    """返回按文件后缀调度核心解析器的回调（ZIP 内文件与独立文件共用）。"""

    def parse_file(path: Path) -> GravityField:
        suffix = path.suffix.lower()
        if suffix in (".nc", ".nc4"):
            return parse_netcdf(path, cancel_check=ctx.check_cancelled)
        if suffix in (".tif", ".tiff"):
            return parse_geotiff(
                path,
                scratch_dir=ctx.scratch_dir,
                run_gdal=lambda args: ctx.run_gdal(args),
                cancel_check=ctx.check_cancelled,
            )
        if suffix in (".gfc", ".shc"):
            return parse_spherical_harmonics(
                path, source_format=suffix[1:], cancel_check=ctx.check_cancelled
            )
        if suffix == ".csv":
            return parse_csv(path, cancel_check=ctx.check_cancelled)
        if suffix == ".json":
            return parse_json(path, cancel_check=ctx.check_cancelled)
        raise GravityFieldError(f"不支持的输入格式: {suffix or '<无扩展名>'}")

    return parse_file


def _parse_gravity(parse_call: Callable[[], GravityField]) -> GravityField:
    """执行解析并把 ``GravityFieldError``/未知异常包装为中文 ``HandlerError``。

    ``HandlerError``（含取消 ``TaskCanceledError`` 与 GDAL 错误）原样透传。
    """

    try:
        return parse_call()
    except GravityFieldError as exc:
        raise HandlerError(f"解析重力场数据失败: {exc}") from exc
    except HandlerError:
        raise
    except Exception as exc:
        raise HandlerError(f"解析重力场数据失败: {type(exc).__name__}: {exc}") from exc


class IngestGravityFieldHandler(JobHandler):
    """重力场/时变场入库算子：解析上传数据、输出逐历元 float32 帧与 manifest。"""

    job_type = "ingest_gravity_field"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        ctx.check_cancelled()
        raw_key, suffix = _validate_input(ctx)
        ctx.report_progress(5)

        # ---- 下载原始文件（只读 gis-raw） -------------------------------------
        destination = ctx.input_dir / f"source{suffix}"
        try:
            downloaded = ctx.storage.download_raw(raw_key, destination)
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"从 gis-raw 下载重力场原始文件失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(15)
        source_path = Path(downloaded)
        if not source_path.is_file():
            raise HandlerError(f"下载重力场原始文件后未找到本地文件: {source_path.name}")

        # ---- ZIP 安全解包 / 独立文件定位 ---------------------------------------
        parse_file = _make_file_parser(ctx)
        if suffix == ".zip":
            ctx.report_progress(20)
            extract_root = ctx.input_dir / "extracted"
            try:
                extraction = safe_extract_zip(
                    source_path,
                    extract_root,
                    max_files=ctx.settings.max_zip_files,
                    max_bytes=ctx.settings.max_extract_bytes,
                )
            except ArchiveError as exc:
                raise HandlerError(f"重力场 ZIP 安全解包失败: {exc}") from exc
            ctx.check_cancelled()
            if extraction.file_count == 0:
                raise HandlerError("重力场 ZIP 归档为空，未找到任何文件")
            ctx.report_progress(25)
            ctx.report_progress(30)
            gravity = _parse_gravity(
                lambda: load_zip_field(
                    extract_root,
                    parse_file=parse_file,
                    cancel_check=ctx.check_cancelled,
                ),
            )
        else:
            ctx.report_progress(30)
            gravity = _parse_gravity(lambda: parse_file(source_path))
        ctx.check_cancelled()
        ctx.report_progress(50)

        # ---- 编码帧 + manifest（校验网格/值域/全 NaN） ---------------------------
        try:
            bundle = build_artifact(
                gravity,
                dataset_id=ctx.dataset.id,
                source_key=raw_key,
                cancel_check=ctx.check_cancelled,
            )
        except GravityFieldError as exc:
            raise HandlerError(f"生成重力场产物失败: {exc}") from exc
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"生成重力场产物失败: {type(exc).__name__}: {exc}") from exc
        ctx.check_cancelled()

        # ---- 写入 staging 目录（output/gravity） --------------------------------
        upload_root = ctx.output_dir / "gravity"
        if upload_root.exists():
            shutil.rmtree(upload_root)
        upload_root.mkdir(parents=True, exist_ok=True)
        try:
            (upload_root / "frames").mkdir(parents=True, exist_ok=True)
            for frame in bundle.frames:
                ctx.check_cancelled()
                (upload_root / frame.file).write_bytes(frame.data)
            manifest_text = json.dumps(bundle.manifest, ensure_ascii=False, indent=2) + "\n"
            # 以字节写入，避免 Windows 文本模式的 CRLF 转换改变上传字节数/摘要。
            (upload_root / "manifest.json").write_bytes(manifest_text.encode("utf-8"))
        except HandlerError:
            raise
        except OSError as exc:
            raise HandlerError(f"写入重力场产物到任务目录失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(70)

        prefix = build_gravity_prefix(ctx.dataset.id)
        artifact_key = f"{prefix}/manifest.json"
        if bundle.artifact_key != artifact_key:
            raise HandlerError(
                f"内部错误：产物 Key {bundle.artifact_key!r} 与契约 {artifact_key!r} 不一致"
            )
        expected_keys = {artifact_key} | {f"{prefix}/{frame.file}" for frame in bundle.frames}
        expected_bytes = sum(frame.byte_length for frame in bundle.frames) + len(
            manifest_text.encode("utf-8")
        )
        ctx.report_progress(85)

        # ---- 上传到重力桶（默认 gis-cog）并严格校验 ------------------------------
        bucket = ctx.settings.s3_gravity_bucket

        def upload_progress(done: int, total: int) -> None:
            if total <= 0:
                return
            ctx.report_progress(min(95, 85 + int(done * 10 / total)))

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
            raise HandlerError(f"重力场产物上传被取消: {exc}") from exc
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"上传重力场产物到桶 {bucket} 失败: {exc}") from exc
        ctx.check_cancelled()

        uploaded_keys = set(upload.uploaded_keys)
        if (
            upload.bucket != bucket
            or upload.prefix != prefix
            or upload.file_count != len(expected_keys)
            or uploaded_keys != expected_keys
            or upload.total_bytes != expected_bytes
        ):
            raise HandlerError(
                "重力场产物上传结果校验失败："
                f"bucket={upload.bucket!r}（期望 {bucket!r}），"
                f"prefix={upload.prefix!r}（期望 {prefix!r}），"
                f"files={upload.file_count}/{len(expected_keys)}，"
                f"keys_ok={uploaded_keys == expected_keys}，"
                f"bytes={upload.total_bytes}/{expected_bytes}"
            )
        ctx.report_progress(96)

        # ---- 回写数据集（bbox + meta_json + artifact_key + status=ready） ---------
        meta = build_dataset_meta(
            bundle.manifest,
            file_count=upload.file_count,
            total_bytes=upload.total_bytes,
            artifact_key=artifact_key,
        )
        _LOGGER.info(
            "ingest_gravity_field.completed",
            dataset_id=ctx.dataset.id,
            source_format=gravity.source_format,
            source_container=gravity.source_container,
            width=gravity.width,
            height=gravity.height,
            frame_count=len(bundle.frames),
            time_varying=len(bundle.frames) > 1,
            unit=gravity.unit,
            field_type=gravity.field_type,
            value_min=bundle.manifest["valueRange"]["min"],
            value_max=bundle.manifest["valueRange"]["max"],
            bucket=bucket,
            prefix=prefix,
            file_count=upload.file_count,
            total_bytes=upload.total_bytes,
        )
        return DatasetUpdate(
            status="ready",
            artifact_key=artifact_key,
            srid=4326,
            bbox=gravity.bbox,
            meta_json=meta,
        )


__all__ = ["IngestGravityFieldHandler"]
