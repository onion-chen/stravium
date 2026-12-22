"""``ingest_three_model`` 算子：Three.js 单体模型直接入库（不转换/不重写模型）。

流程：校验数据集（``category=three_model``、任务直接挂在同一数据集上、无派生
目标）→ 从 ``gis-raw`` 下载 ``ctx.dataset.raw_key``（``.glb/.gltf/.obj/.fbx/
.stl/.ply/.zip``）→ ZIP 经 ``safe_extract_zip`` 防 Zip Slip/压缩炸弹并定位
入口模型 → 纯标准库解析/校验并提取包围盒、网格数、顶点数、三角面数、材质与
动画列表 → 以原始字节把入口模型及其相对资源（``.bin``/贴图/MTL 等）暂存到
``output_dir/three`` → 通过 ``upload_directory`` 上传到 **``gis-models``** 的
``three/{datasetId}/`` 前缀 → 回写**上传源数据集自身**的 ``artifact_key``、
``status="ready"`` 与 ``meta_json``。

任务/数据集契约（控制面 ``GisDatasetServiceImpl.defaultJobTypeForCategory``）：

- 上传 ``three_model`` 资产时控制面直接为该数据集创建 ``ingest_three_model``
  任务，**不创建派生目标**；因此要求 ``ctx.job.dataset_id == ctx.dataset.id``，
  ``params_json`` 不参与计算（可为 ``{}`` 或携带任意额外键，全部忽略）；
- 源对象（``ctx.dataset.raw_key``）只读；上传只写 ``settings.s3_models_bucket``
  （默认 ``gis-models``），Key 恒为 ``three/{datasetId}/{entryFile}`` 及其它
  已暂存的资源文件，绝不写 ``gis-raw`` 或其它桶；
- ``artifact_key`` 为入口模型（ZIP 内为相对解包根目录的 POSIX 路径）对应的
  ``three/{datasetId}/{entryFile}``；资源保留原来的相对路径，供 Three.js 按
  相对 URL 解析 ``.gltf`` 的外部 buffer/贴图、``.obj`` 的 MTL 等。

入口选择（ZIP）：忽略隐藏文件/目录（任一路径段以 ``.`` 开头）与 ``__MACOSX``；
在受支持模型（``.glb/.gltf/.obj/.fbx/.stl/.ply``，大小写不敏感）中优先选择
文件名为 ``model.<ext>`` 的入口（同名时浅层优先，再按 glb→gltf→obj→fbx→
stl→ply 的格式优先级与路径字典序），否则选择最浅层、再按格式优先级与路径
字典序的第一个候选。ZIP 中其余安全普通文件（隐藏/``__MACOSX`` 除外）全部
保留并上传；单个原始文件只上传该文件本身（其外部 MTL/贴图/buffer 不在任务
输入中，``.obj`` 以默认材质解析并告警，``.gltf`` 外部相对 buffer/贴图被拒绝）。

``meta_json`` 字段：

- ``kind="three_model"``、``generator="ingest_three_model"``、``datasetId``；
- ``sourceFormat``（``glb/gltf/obj/fbx/stl/ply``，与 ``.zip`` 封装无关）、
  ``entryFile``（相对上传根目录的 POSIX 路径）、``sourceKey``（原始 raw key）、
  ``artifactKey``（``three/{id}/{entryFile}``）；
- ``fileCount``（实际上传文件数）、``totalBytes``（实际上传字节数）、
  ``fileFormats``（已上传文件去重排序后的扩展名，不含点）；
- ``bbox``：模型**局部三维坐标**的轴对齐包围盒 ``{"min":[x,y,z],"max":[x,y,z]}``；
  ``modelBbox`` 为同一内容的别名。**不写回**数据集 ``bbox``/``center_*``（它们是
  WGS84 地理范围/中心，局部模型坐标不可混用）；数据集原有值保持不变；
- ``boundsSpace="local-3d"``、``upAxis="Y"``（Three.js 约定；模型字节未重写，
  若源为 Z-up 不会自动转换，统计/预览按原始坐标解释）；
- ``vertexCount``、``triangleCount``、``meshCount``、``primitiveCount``、
  ``materialCount``、``materials``（``[{"name":..., "baseColor":[r,g,b,a]}]``）、
  ``materialNames``、``animations``（GLB/GLTF 取 ``animations[].name``；FBX 取
  AnimationStack 名称；其余格式为 ``[]``）；口径详见
  :mod:`gis_processor.handlers.three_model_core`；
- 可选 ``warnings``（仅当存在告警时写入）。

进度：``5``（校验后）→ ``15``（下载后）→ ``20``（ZIP 解包前，仅 ZIP）→
``25``（解包/单文件就绪）→ ``30``（入口定位后）→ ``50``（解析统计后）→
``70``（产物暂存后）→ 上传 ``75 + int(done * 20 / total)``（上限 ``95``）→
``96``（上传校验后）；成功由 Repository 统一置 ``100``。取消检查覆盖校验后、
下载后、解包后、入口定位后、解析后、暂存后与上传前后；解析期间通过
``cancel_check`` 逐批检查。``UploadCanceledError`` 统一转为取消结果
（``ctx.check_cancelled()`` 抛出 ``TaskCanceledError``）或中文 ``HandlerError``。

限制：模型在内存中解析（受原始文件大小与 ZIP 限额约束）；不转换/不压缩/
不切片/不写数据库表；不保留也不改写资源；FBX 仅支持二进制 7000–10000
（7500+ 为 64 位偏移）与 FBX 7.x ASCII；不支持 Draco/meshopt、PLY 点云等
（详见 ``three_model_core``）；任何不支持的输入都显式失败，不写入误导性的
零统计。
"""

from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.handlers.three_model_core import (
    THREE_MODEL_FORMATS,
    THREE_RAW_SUFFIXES,
    ModelStats,
    ThreeModelError,
    inspect_model_file,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import DatasetUpdate
from gis_processor.security.archive import ArchiveError, safe_extract_zip
from gis_processor.storage.s3_client import (
    UploadCanceledError,
    build_three_prefix,
    safe_suffix_from_key,
    validate_object_key,
)

_LOGGER = get_logger(__name__)

#: 任何路径段形如 vsi.../（GDAL 虚拟文件系统）的 raw key 一律拒绝。
_VSI_KEY_RE = re.compile(r"(?:^|/)vsi[a-z0-9_]+/", re.IGNORECASE)
#: ZIP 内入口候选的格式优先级（越小越优先）。
_ENTRY_FORMAT_PRIORITY: dict[str, int] = {
    fmt: index for index, fmt in enumerate(THREE_MODEL_FORMATS)
}


def _ensure_dataset(ctx: JobContext) -> None:
    """校验数据集类别与直接任务契约（不读取任何输入）。"""

    dataset = ctx.dataset
    category = (dataset.category or "").strip().lower()
    kind = resolve_asset_kind(dataset)
    # V7 把 three_model 合并进 model_3d（控制面按 rawKey 后缀自动分流到本算子）；
    # 同时兼容旧 three_model 行/测试数据，以及 data_type 归一化为 model_3d 的情况。
    if category not in ("model_3d", "three_model") and kind not in ("model_3d", "three_model"):
        current = dataset.category or dataset.data_type or "unknown"
        raise HandlerError(
            "ingest_three_model 仅支持 model_3d（V7 统一类别，兼容旧 three_model）"
            f"数据集，当前为 {current!r}"
        )
    if ctx.job.dataset_id != dataset.id:
        raise HandlerError(
            "ingest_three_model 只处理任务直接关联的上传数据集（无派生目标）："
            f"job.dataset_id={ctx.job.dataset_id}, dataset.id={dataset.id}"
        )


def _resolve_raw_key(ctx: JobContext) -> str:
    raw_key = ctx.dataset.raw_key
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise HandlerError("数据集缺少 raw_key，无法从 gis-raw 读取原始模型文件")
    if _VSI_KEY_RE.search(raw_key):
        raise HandlerError(f"数据集 raw_key 非法，禁止使用 GDAL /vsi 虚拟路径: {raw_key!r}")
    try:
        suffix = safe_suffix_from_key(raw_key)
    except ValueError as exc:
        raise HandlerError(f"数据集 raw_key 非法: {exc}") from exc
    if suffix not in THREE_RAW_SUFFIXES:
        shown = suffix or "<无扩展名>"
        raise HandlerError(
            f"ingest_three_model 仅支持 .glb/.gltf/.obj/.fbx/.stl/.ply/.zip 原始模型，收到 {shown}"
        )
    return raw_key


def _ignored_relative(relative: str) -> bool:
    """隐藏文件/目录（任一路径段以 ``.`` 开头）与 ``__MACOSX`` 不参与入口选择/上传。"""

    return any(part == "__MACOSX" or part.startswith(".") for part in relative.split("/"))


def _collect_archive_files(root: Path) -> list[tuple[str, Path]]:
    """收集解包根目录下的安全普通文件；拒绝符号链接/越界路径。"""

    if root.is_symlink():
        raise HandlerError("解包目录不允许符号链接")
    resolved_root = root.resolve()
    collected: list[tuple[str, Path]] = []
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):
        if path.is_symlink():
            raise HandlerError(f"解包目录内不允许符号链接: {path.relative_to(root).as_posix()}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise HandlerError(f"解包目录内仅允许普通文件: {path.relative_to(root).as_posix()}")
        resolved = path.resolve()
        if not resolved.is_relative_to(resolved_root):
            raise HandlerError(f"解包文件路径越出解包根目录: {path.relative_to(root).as_posix()}")
        relative = PurePosixPath(path.relative_to(root).as_posix()).as_posix()
        if not relative or relative == ".":
            continue
        if _ignored_relative(relative):
            continue
        collected.append((relative, path))
    return collected


def _select_archive_entry(files: list[tuple[str, Path]]) -> str | None:
    """按模块 docstring 的规则选取入口模型（确定性排序）。"""

    candidates: list[tuple[tuple[int, int, int, str], str]] = []
    for relative, _ in files:
        pure = PurePosixPath(relative)
        fmt = pure.suffix.lower().lstrip(".")
        if fmt not in _ENTRY_FORMAT_PRIORITY:
            continue
        depth = len(pure.parts) - 1
        name_priority = 0 if pure.stem.lower() == "model" else 1
        key = (name_priority, depth, _ENTRY_FORMAT_PRIORITY[fmt], relative)
        candidates.append((key, relative))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def _format_materials(stats: ModelStats) -> tuple[list[dict[str, Any]], list[str]]:
    materials = [
        {"name": item.name, "baseColor": [float(value) for value in item.base_color]}
        for item in stats.materials
    ]
    return materials, [item.name for item in stats.materials]


def _file_formats(relatives: list[str]) -> list[str]:
    return sorted(
        {
            PurePosixPath(relative).suffix.lower().lstrip(".")
            for relative in relatives
            if PurePosixPath(relative).suffix
        }
    )


def _stage_files(
    ctx: JobContext,
    staging_dir: Path,
    items: list[tuple[str, Path]],
    *,
    source_root: Path | None,
) -> dict[str, int]:
    """把待上传文件按相对路径复制到暂存目录；返回 ``相对路径 -> 字节数``。"""

    try:
        if staging_dir.exists():
            shutil.rmtree(staging_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HandlerError(f"创建 Three.js 模型暂存目录失败: {exc}") from exc
    staging_resolved = staging_dir.resolve()
    resolved_source_root = source_root.resolve() if source_root is not None else None
    staged: dict[str, int] = {}
    for relative, source in items:
        ctx.check_cancelled()
        try:
            validate_object_key(relative)
        except ValueError as exc:
            raise HandlerError(f"模型文件相对路径不能作为对象 Key: {relative!r}（{exc}）") from exc
        if source.is_symlink():
            raise HandlerError(f"待上传模型文件不允许符号链接: {relative!r}")
        if not source.is_file():
            raise HandlerError(f"待上传模型文件不存在或不是普通文件: {relative!r}")
        if resolved_source_root is not None:
            resolved_source = source.resolve()
            if not resolved_source.is_relative_to(resolved_source_root):
                raise HandlerError(f"待上传模型文件路径越出解包根目录: {relative!r}")
        target = (staging_dir / PurePosixPath(relative)).resolve()
        if target == staging_resolved or not target.is_relative_to(staging_resolved):
            raise HandlerError(f"待上传模型文件路径越出暂存目录: {relative!r}")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            size = target.stat().st_size
        except OSError as exc:
            raise HandlerError(f"暂存模型文件 {relative!r} 失败: {exc}") from exc
        if size != source.stat().st_size:
            raise HandlerError(f"暂存模型文件 {relative!r} 大小不一致，可能磁盘写入异常")
        staged[relative] = size
    if not staged:
        raise HandlerError("没有可上传的模型文件")
    return staged


class IngestThreeModelHandler(JobHandler):
    """Three.js 单体模型入库：校验/解包/统计后将原始模型及资源上传到 ``gis-models``。"""

    job_type = "ingest_three_model"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        _ensure_dataset(ctx)
        raw_key = _resolve_raw_key(ctx)
        try:
            suffix = safe_suffix_from_key(raw_key)
        except ValueError as exc:  # pragma: no cover - _resolve_raw_key 已校验
            raise HandlerError(f"数据集 raw_key 非法: {exc}") from exc
        dataset_id = ctx.dataset.id

        ctx.check_cancelled()
        ctx.report_progress(5)

        destination = ctx.input_dir / f"source{suffix}"
        try:
            downloaded = ctx.storage.download_raw(raw_key, destination)
        except Exception as exc:
            if isinstance(exc, HandlerError):
                raise
            raise HandlerError(f"从 gis-raw 下载原始模型失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(15)
        source_path = Path(downloaded)
        if source_path.is_symlink():
            raise HandlerError("下载得到的模型文件不允许符号链接")
        if not source_path.is_file():
            raise HandlerError(f"下载模型后未找到本地文件: {source_path.name}")

        entry_relative: str
        entry_path: Path
        allowed_root: Path | None = None
        base_dir: Path | None = None
        upload_items: list[tuple[str, Path]]
        check_source_root: Path | None = None

        if suffix == ".zip":
            ctx.report_progress(20)
            if not zipfile.is_zipfile(source_path):
                raise HandlerError(
                    "原始模型扩展名为 .zip，但文件不是合法的 ZIP 归档（文件可能损坏）"
                )
            extract_root = ctx.input_dir / "extracted"
            try:
                extraction = safe_extract_zip(
                    source_path,
                    extract_root,
                    max_files=ctx.settings.max_zip_files,
                    max_bytes=ctx.settings.max_extract_bytes,
                )
            except ArchiveError as exc:
                raise HandlerError(f"模型 ZIP 安全解包失败: {exc}") from exc
            except (OSError, ValueError) as exc:
                raise HandlerError(f"模型 ZIP 安全解包失败: {exc}") from exc
            ctx.check_cancelled()
            if extraction.file_count == 0:
                raise HandlerError("模型 ZIP 归档为空，未找到任何文件")
            ctx.report_progress(25)
            files = _collect_archive_files(extract_root)
            if not files:
                raise HandlerError("模型 ZIP 归档中没有可上传的普通文件（仅含隐藏/__MACOSX 条目）")
            selected = _select_archive_entry(files)
            if selected is None:
                supported = "/".join(f".{fmt}" for fmt in THREE_MODEL_FORMATS)
                raise HandlerError(f"模型 ZIP 内未找到受支持的模型文件（{supported}）")
            entry_relative = selected
            entry_path = extract_root / PurePosixPath(entry_relative)
            allowed_root = extract_root.resolve()
            base_dir = entry_path.parent.resolve()
            upload_items = files
            check_source_root = extract_root
        else:
            entry_relative = PurePosixPath(raw_key).name
            entry_path = source_path
            upload_items = [(entry_relative, source_path)]
            ctx.report_progress(25)

        ctx.check_cancelled()
        ctx.report_progress(30)
        ctx.check_cancelled()

        source_format = PurePosixPath(entry_relative).suffix.lower().lstrip(".")
        try:
            stats = inspect_model_file(
                entry_path,
                source_format,
                label=entry_relative,
                allowed_root=allowed_root,
                base_dir=base_dir,
                cancel_check=ctx.check_cancelled,
            )
        except HandlerError:
            raise
        except ThreeModelError as exc:
            raise HandlerError(f"解析 {source_format.upper()} 模型失败: {exc}") from exc
        except Exception as exc:
            raise HandlerError(
                f"解析 {source_format.upper()} 模型失败: {type(exc).__name__}: {exc}"
            ) from exc
        ctx.check_cancelled()
        ctx.report_progress(50)
        ctx.check_cancelled()

        staging_dir = ctx.output_dir / "three"
        staged = _stage_files(ctx, staging_dir, upload_items, source_root=check_source_root)
        if entry_relative not in staged:
            raise HandlerError(f"入口模型未进入暂存目录: {entry_relative!r}")
        staged_bytes = sum(staged.values())
        ctx.check_cancelled()
        ctx.report_progress(70)
        ctx.check_cancelled()

        prefix = build_three_prefix(dataset_id)
        bucket = ctx.settings.s3_models_bucket
        artifact_key = f"{prefix}/{entry_relative}"
        try:
            validate_object_key(artifact_key)
        except ValueError as exc:  # pragma: no cover - 入口相对路径已校验
            raise HandlerError(f"入口模型 artifact_key 非法: {exc}") from exc
        if not artifact_key.startswith(f"three/{dataset_id}/") or artifact_key.endswith("/"):
            raise HandlerError(f"入口模型 artifact_key 不在 three/{dataset_id}/ 前缀下")

        def upload_progress(done: int, total: int) -> None:
            if total <= 0:
                return
            ctx.report_progress(min(95, 75 + int(done * 20 / total)))

        try:
            upload = ctx.storage.upload_directory(
                bucket,
                prefix,
                staging_dir,
                progress_callback=upload_progress,
                cancel_check=ctx.cancel_event.is_set,
            )
        except UploadCanceledError as exc:
            ctx.check_cancelled()
            raise HandlerError(f"Three.js 模型产物上传被取消: {exc}") from exc
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"上传 Three.js 模型产物到 gis-models 失败: {exc}") from exc
        ctx.check_cancelled()

        expected_keys = {f"{prefix}/{relative}" for relative in staged}
        uploaded_keys = set(upload.uploaded_keys)
        if (
            upload.bucket != bucket
            or upload.prefix != prefix
            or upload.file_count != len(staged)
            or upload.total_bytes != staged_bytes
            or uploaded_keys != expected_keys
            or artifact_key not in uploaded_keys
        ):
            raise HandlerError(
                "gis-models 上传结果校验失败："
                f"bucket={upload.bucket!r}, prefix={upload.prefix!r}, "
                f"files={upload.file_count}/{len(staged)}, "
                f"bytes={upload.total_bytes}/{staged_bytes}, "
                f"keysMatch={uploaded_keys == expected_keys}, "
                f"entry={artifact_key in uploaded_keys}"
            )
        ctx.report_progress(96)
        ctx.check_cancelled()

        materials, material_names = _format_materials(stats)
        bbox: dict[str, list[float]] = {
            "min": [float(value) for value in stats.bbox_min],
            "max": [float(value) for value in stats.bbox_max],
        }
        meta: dict[str, Any] = {
            "kind": "three_model",
            "generator": "ingest_three_model",
            "datasetId": dataset_id,
            "sourceFormat": stats.source_format,
            "modelFormat": stats.source_format,
            "entryFile": entry_relative,
            "sourceKey": raw_key,
            "artifactKey": artifact_key,
            "fileCount": upload.file_count,
            "totalBytes": upload.total_bytes,
            "fileFormats": _file_formats(list(staged)),
            "bbox": bbox,
            "modelBbox": {"min": list(bbox["min"]), "max": list(bbox["max"])},
            "boundsSpace": "local-3d",
            "upAxis": "Y",
            "vertexCount": stats.vertex_count,
            "triangleCount": stats.triangle_count,
            "meshCount": stats.mesh_count,
            "primitiveCount": stats.primitive_count,
            "materialCount": stats.material_count,
            "materials": materials,
            "materialNames": material_names,
            "animations": list(stats.animations),
        }
        if stats.warnings:
            meta["warnings"] = list(stats.warnings)

        _LOGGER.info(
            "ingest_three_model.completed",
            dataset_id=dataset_id,
            job_id=ctx.job.id,
            source_format=stats.source_format,
            entry_file=entry_relative,
            file_count=upload.file_count,
            total_bytes=upload.total_bytes,
            vertex_count=stats.vertex_count,
            triangle_count=stats.triangle_count,
            mesh_count=stats.mesh_count,
            material_count=stats.material_count,
            animation_count=len(stats.animations),
        )
        return DatasetUpdate(
            status="ready",
            artifact_key=artifact_key,
            meta_json=meta,
        )


__all__ = ["IngestThreeModelHandler"]
