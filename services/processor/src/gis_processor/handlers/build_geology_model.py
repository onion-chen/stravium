"""``build_geology_model`` 算子：钻孔三维地质建模（heavy 队列）。

输入
====

- 直接重任务：``ctx.job.dataset_id == ctx.dataset.id``，且
  ``resolve_asset_kind(ctx.dataset) == "geology"``；``raw_key`` 位于只读
  ``gis-raw``，仅接受相对对象 Key（拒绝 URL / ``/vsi*`` / 绝对路径 / ``..``）。
- 原始格式：双表 ZIP（``collar.csv`` + ``strata.csv``）、双 Sheet XLSX 或规范
  单表 CSV / XLSX；ZIP 一律经 :func:`safe_extract_zip` 防 Zip Slip / 符号链接 /
  Zip Bomb 后解到任务目录。
- ``params_json``：``srid`` 必填（显式源坐标系）；``interpolation`` 可选
  ``kriging``（默认）/``rbf``/``idw``；``gridSize`` 默认 100（2..500）；
  ``bufferRatio`` 默认 0.1（0..1，各轴外扩比例）。

产物
====

仅上传到 ``ctx.settings.s3_models_bucket``（默认 ``gis-models``）的
``geology/{datasetId}/`` 前缀，目录内包含：

- ``manifest.json``：``origin``、WGS84 / ENU / glTF 包围盒、高程范围、有序
  ``strata[]``（``index``、``stratumCode``、``stratumName``、``lithologyCode``、
  ``glbPath``、厚度与顶底高程统计、顶点/三角面数）、建模参数、网格与
  ``surfaces.bin`` 元数据、Warning 列表；
- ``boreholes.json``：标准化钻孔（WGS84 + ENU + glTF 坐标、分层明细、
  ``survey: []``、``dip: -90``）；
- ``model.glb``：按地层具名节点整合的封闭 Mesh 总模型；
- ``strata/{index}_{stratumCode}.glb``：逐层独立封闭实体（顶底面 ENU 投影
  UV、侧面 ``(周长 s, 高程 y)`` 米制 UV）；
- ``surfaces.bin``：Float32 规则二维高程矩阵
  ``[stratum][top|bottom][row][col]``（小端，行北→南，列西→东，绝对高程）。

回写：``artifact_key="geology/{datasetId}"``、``srid=4326``、WGS84 ``bbox``、
``center_lng/lat/alt``（地理锚点 origin）、``meta_json`` 与 ``status="ready"``。

进度：``5``（校验后）→ ``15``（下载后）→ ``20/25``（ZIP 解包前后）→ ``35``（表
解析后）→ ``50``（质检/坐标归一后）→ ``70``（产物暂存后）→ ``75..95``（上传
进度）→ ``96``（上传校验后）；成功由 Repository 统一置 ``100``。取消检查覆盖
校验、下载、解包、解析、插值（核心回调）、逐文件落盘与上传前后。
"""

from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.handlers.geology_core import (
    GeologyError,
    build_geology_artifacts,
    build_geology_data,
    parse_geology_params,
)
from gis_processor.handlers.geology_input import (
    GeologyInputError,
    load_tables_from_directory,
    load_tables_from_file,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate
from gis_processor.security.archive import ArchiveError, safe_extract_zip
from gis_processor.storage.s3_client import (
    UploadCanceledError,
    build_geology_prefix,
    safe_suffix_from_key,
    validate_object_key,
)

_LOGGER = get_logger(__name__)

#: 任何路径段形如 vsi.../（GDAL 虚拟文件系统）的 raw key 一律拒绝。
_VSI_PATH_RE = re.compile(r"(?:^|/)vsi[a-z0-9_]+/", re.IGNORECASE)
#: Windows 盘符绝对路径 / 冒号路径（如 ``C:/raw/a.zip``、``C:raw/a.zip``）。
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_SUPPORTED_SUFFIXES: tuple[str, ...] = (".zip", ".csv", ".xlsx")


def _validate_dataset(ctx: JobContext) -> None:
    """校验直接重任务契约与数据集类别（不产生任何 IO）。"""

    if ctx.job.dataset_id != ctx.dataset.id:
        raise HandlerError(
            "build_geology_model 只处理任务直接关联的上传数据集（无派生目标）："
            f"job.dataset_id={ctx.job.dataset_id}, dataset.id={ctx.dataset.id}"
        )
    kind = resolve_asset_kind(ctx.dataset)
    if kind != "geology":
        current = ctx.dataset.category or ctx.dataset.data_type or kind
        raise HandlerError(f"build_geology_model 仅支持 geology 类别的数据集，当前为 {current!r}")


def _resolve_raw_key(ctx: JobContext) -> tuple[str, str]:
    """校验 raw_key 并返回 ``(raw_key, suffix)``。"""

    raw_key = ctx.dataset.raw_key
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise HandlerError("地质数据集缺少 raw_key，无法从 gis-raw 读取钻孔文件")
    if raw_key != raw_key.strip():
        raise HandlerError("地质数据集的 raw_key 不能包含首尾空白")
    if "://" in raw_key:
        raise HandlerError("raw_key 不能包含 URL（仅接受 gis-raw 内的相对对象 Key）")
    if _WINDOWS_DRIVE_RE.match(raw_key) or ":" in raw_key:
        raise HandlerError("raw_key 不能是 Windows 盘符绝对路径或包含冒号（必须为相对对象 Key）")
    if _VSI_PATH_RE.search(raw_key):
        raise HandlerError(f"raw_key 不能使用 GDAL /vsi 虚拟路径: {raw_key!r}")
    try:
        suffix = safe_suffix_from_key(raw_key)
    except ValueError as exc:
        raise HandlerError(f"地质数据集 raw_key 非法: {exc}") from exc
    if suffix not in _SUPPORTED_SUFFIXES:
        supported = "/".join(_SUPPORTED_SUFFIXES)
        raise HandlerError(
            f"build_geology_model 仅支持 {supported} 原始钻孔数据，收到 {suffix or '<无扩展名>'}"
        )
    return raw_key, suffix


def _read_tables(ctx: JobContext, source_path: Path, suffix: str, raw_key: str) -> Any:
    """安全解包（ZIP）并加载规范原始表。"""

    if suffix == ".zip":
        ctx.report_progress(20)
        if not zipfile.is_zipfile(source_path):
            raise HandlerError("原始文件扩展名为 .zip，但不是合法的 ZIP 归档（文件可能损坏）")
        extract_root = ctx.input_dir / "extracted"
        try:
            extraction = safe_extract_zip(
                source_path,
                extract_root,
                max_files=ctx.settings.max_zip_files,
                max_bytes=ctx.settings.max_extract_bytes,
            )
        except ArchiveError as exc:
            raise HandlerError(f"钻孔 ZIP 安全解包失败: {exc}") from exc
        except (OSError, ValueError) as exc:
            raise HandlerError(f"钻孔 ZIP 安全解包失败: {exc}") from exc
        ctx.check_cancelled()
        if extraction.file_count == 0:
            raise HandlerError("钻孔 ZIP 归档为空，未找到任何文件")
        ctx.report_progress(25)
        try:
            return load_tables_from_directory(extract_root)
        except GeologyInputError as exc:
            raise HandlerError(f"解析钻孔 ZIP 数据失败: {exc}") from exc
        except Exception as exc:
            raise HandlerError(f"解析钻孔 ZIP 数据失败: {type(exc).__name__}: {exc}") from exc

    try:
        return load_tables_from_file(source_path, label=Path(raw_key).name)
    except GeologyInputError as exc:
        raise HandlerError(f"解析钻孔数据失败: {exc}") from exc
    except Exception as exc:
        raise HandlerError(f"解析钻孔数据失败: {type(exc).__name__}: {exc}") from exc


class BuildGeologyModelHandler(JobHandler):
    """钻孔三维地质建模：解析质检 → WGS84/ENU → 插值构建 → GLB/矩阵产物上传。"""

    job_type = "build_geology_model"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        ctx.check_cancelled()
        _validate_dataset(ctx)
        raw_key, suffix = _resolve_raw_key(ctx)
        try:
            params = parse_geology_params(ctx.job.params_json)
        except GeologyError as exc:
            raise HandlerError(f"建模参数非法: {exc}") from exc
        ctx.report_progress(5)

        # ---- 下载原始数据（gis-raw 只读） -------------------------------------
        destination = ctx.input_dir / f"source{suffix}"
        try:
            downloaded = ctx.storage.download_raw(raw_key, destination)
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"从 gis-raw 下载钻孔原始数据失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(15)
        source_path = Path(downloaded)
        if source_path.is_symlink():
            raise HandlerError("下载得到的钻孔原始文件不允许符号链接")
        if not source_path.is_file():
            raise HandlerError(f"下载钻孔数据后未找到本地文件: {source_path.name}")

        # ---- 解析原始表（ZIP 安全解包） ---------------------------------------
        raw_tables = _read_tables(ctx, source_path, suffix, raw_key)
        ctx.check_cancelled()
        ctx.report_progress(35)

        # ---- 强质检 + 坐标归一 + 全局层序 -------------------------------------
        try:
            data = build_geology_data(raw_tables, params)
        except HandlerError:
            raise
        except GeologyError as exc:
            raise HandlerError(f"钻孔数据质检/建模失败: {exc}") from exc
        except Exception as exc:
            raise HandlerError(f"钻孔数据质检/建模失败: {type(exc).__name__}: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(50)

        # ---- 插值、Mesh、manifest/boreholes/surfaces 全部在内存构建 ----------
        try:
            artifact = build_geology_artifacts(
                data,
                params,
                dataset_id=ctx.dataset.id,
                raw_key=raw_key,
                dataset_name=ctx.dataset.name,
                cancel_check=ctx.check_cancelled,
            )
        except HandlerError:
            raise
        except GeologyError as exc:
            raise HandlerError(f"生成地质模型产物失败: {exc}") from exc
        except Exception as exc:
            raise HandlerError(f"生成地质模型产物失败: {type(exc).__name__}: {exc}") from exc
        ctx.check_cancelled()

        # ---- 写入 staging（output/geology） -----------------------------------
        upload_root = ctx.output_dir / "geology"
        try:
            if upload_root.exists():
                shutil.rmtree(upload_root)
            upload_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HandlerError(f"创建地质模型暂存目录失败: {exc}") from exc
        upload_root_resolved = upload_root.resolve()
        for relative in sorted(artifact.files):
            ctx.check_cancelled()
            try:
                validate_object_key(relative)
            except ValueError as exc:
                raise HandlerError(f"产物相对路径非法: {relative!r}（{exc}）") from exc
            target = (upload_root / relative).resolve()
            if target == upload_root_resolved or not target.is_relative_to(upload_root_resolved):
                raise HandlerError(f"产物路径越出暂存目录: {relative!r}")
            payload = artifact.files[relative]
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
            except OSError as exc:
                raise HandlerError(f"写入地质模型产物 {relative!r} 失败: {exc}") from exc
            if target.stat().st_size != len(payload):
                raise HandlerError(f"写入产物 {relative!r} 大小不一致，可能磁盘写入异常")
        ctx.check_cancelled()
        ctx.report_progress(70)

        # ---- 上传到 gis-models：geology/{datasetId}/ ----------------------------
        bucket = ctx.settings.s3_models_bucket
        prefix = build_geology_prefix(ctx.dataset.id)
        expected_keys = {f"{prefix}/{relative}" for relative in artifact.files}
        expected_bytes = sum(len(payload) for payload in artifact.files.values())
        if artifact.artifact_key != prefix:
            raise HandlerError(
                f"内部错误：产物 artifact_key {artifact.artifact_key!r} 与契约 {prefix!r} 不一致"
            )

        def upload_progress(done: int, total: int) -> None:
            if total <= 0:
                return
            ctx.report_progress(min(95, 75 + int(done * 20 / total)))

        ctx.report_progress(75)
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
            raise HandlerError(f"地质模型产物上传被取消: {exc}") from exc
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"上传地质模型产物到 {bucket} 失败: {exc}") from exc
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
                "地质模型产物上传结果校验失败："
                f"bucket={upload.bucket!r}（期望 {bucket!r}），"
                f"prefix={upload.prefix!r}（期望 {prefix!r}），"
                f"files={upload.file_count}/{len(expected_keys)}，"
                f"keys_ok={uploaded_keys == expected_keys}，"
                f"bytes={upload.total_bytes}/{expected_bytes}"
            )
        ctx.report_progress(96)
        ctx.check_cancelled()

        # ---- 回写同一数据集 ----------------------------------------------------
        meta = dict(artifact.meta)
        meta.update(
            {
                "fileCount": upload.file_count,
                "totalBytes": upload.total_bytes,
                "artifactKey": prefix,
                "manifestKey": f"{prefix}/manifest.json",
            }
        )
        _LOGGER.info(
            "build_geology_model.completed",
            dataset_id=ctx.dataset.id,
            job_id=ctx.job.id,
            source_srid=params.srid,
            interpolation=params.interpolation,
            grid_size=params.grid_size,
            buffer_ratio=params.buffer_ratio,
            borehole_count=len(data.boreholes),
            stratum_count=len(data.strata),
            warning_count=len(data.warnings),
            bucket=bucket,
            prefix=prefix,
            file_count=upload.file_count,
            total_bytes=upload.total_bytes,
        )
        return DatasetUpdate(
            status="ready",
            artifact_key=artifact.artifact_key,
            srid=4326,
            bbox=artifact.bbox,
            center_lng=artifact.center_lng,
            center_lat=artifact.center_lat,
            center_alt=artifact.center_alt,
            meta_json=meta,
        )


__all__ = ["BuildGeologyModelHandler"]
