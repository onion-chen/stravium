"""数据处理工具箱算子公共基座。

``toolbox_*`` 任务把数据工作目录（``dataDir``）与相对输出目录（``outputDir``）
放在 ``params_json`` 中，统一约定：

* 所有输入路径与输出目录规范化后必须位于 ``dataDir`` 内，拒绝 ``..``、绝对路径、
  反斜杠、控制字符、``/vsi*`` 虚拟路径与符号链接；
* 实际输出写入 ``<dataDir>/<outputDir>/``，完成后写出 ``task-meta.json``，并把
  对齐的产物摘要通过 :meth:`JobContext.set_result` 交给 Worker 写入
  ``gis_core.gis_jobs.result_json``；
* ``registerAsDataset=true`` 时把产物上传到按数据集类别确定的桶/前缀，返回
  ``DatasetUpdate`` 由 Repository 原子地把派生目标数据集置为 ``ready``；
* 输入来源支持 ``workspace``（直接读取工作目录内的文件/目录/ZIP）与 ``dataset``
  （由本模块按 ``sourceDatasetId`` 下载原始对象或制品到任务临时目录）。

本模块不访问 ``public`` / ``gis_core.gis_outbox`` / ``gis_core.gis_layers`` 与
``gis-styles`` 桶，也不修改源数据集。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext
from gis_processor.logging_setup import get_logger
from gis_processor.models import Dataset, DatasetUpdate
from gis_processor.security.archive import ArchiveError, safe_extract_zip
from gis_processor.storage.s3_client import (
    UploadCanceledError,
    safe_suffix_from_key,
    validate_object_key,
)

_LOGGER = get_logger(__name__)

# 控制面 ToolboxCatalog 的 17 个现行单职责工具（6 组）；顺序与控制面目录一致。
TOOLBOX_ACTIVE_JOB_TYPES: tuple[str, ...] = (
    "toolbox_imagery_tiles",
    "toolbox_terrain_tiles",
    "toolbox_terrain_mosaic",
    "toolbox_dem_contour",
    "toolbox_vector_tiles",
    "toolbox_vector_simplify",
    "toolbox_reproject",
    "toolbox_format_convert",
    "toolbox_white_model_3dtiles",
    "toolbox_model_to_3dtiles",
    "toolbox_model_convert",
    "toolbox_pointcloud_3dtiles",
    "toolbox_osgb_3dtiles",
    "toolbox_3dtiles_transform",
    "toolbox_3dtiles_merge",
    "toolbox_3dtiles_compress",
    "toolbox_tiles_package",
)

# 6 个已废弃兼容算子（仅历史任务重试）：控制面不再允许新提交，但 Worker 必须可执行。
TOOLBOX_LEGACY_JOB_TYPES: tuple[str, ...] = (
    "toolbox_imagery_process",
    "toolbox_imagery_mosaic",
    "toolbox_imagery_clip",
    "toolbox_imagery_nodata",
    "toolbox_3dtiles_process",
    "toolbox_format_reproject",
)

TOOLBOX_JOB_TYPES: tuple[str, ...] = TOOLBOX_ACTIVE_JOB_TYPES + TOOLBOX_LEGACY_JOB_TYPES

ENVELOPE_KEYS: frozenset[str] = frozenset(
    {
        "dataDir",
        "outputDir",
        "inputMode",
        "inputPaths",
        "registerAsDataset",
        "sourceDatasetId",
        "targetDatasetId",
    }
)

_VSI_RE = re.compile(r"(?:^|[/\\])vsi[a-z0-9_]+(?:/|$)", re.IGNORECASE)
_ILLEGAL_SEGMENT_RE = re.compile(r'[\x00-\x1f\x7f<>:"|?*]')
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_FILE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".json",
        ".glb",
        ".gltf",
        ".obj",
        ".fbx",
        ".stl",
        ".ply",
        ".zip",
        ".geojson",
        ".gpkg",
        ".nc",
        ".tif",
        ".tiff",
        ".img",
        ".jp2",
        ".mbtiles",
        ".terrain",
        ".pbf",
        ".png",
        ".webp",
        ".jpg",
        ".jpeg",
        ".kml",
        ".dxf",
    }
)


@dataclass(frozen=True, slots=True)
class ToolboxJob:
    """一次工具箱任务解析后的工作目录/输入/注册上下文。"""

    job_id: int
    tool_type: str
    task_name: str | None
    data_dir: Path
    output_dir: Path
    output_dir_rel: str
    input_mode: str
    input_paths: tuple[str, ...]
    inputs: tuple[Path, ...]
    source_dataset: Dataset | None
    target_dataset: Dataset | None
    register_as_dataset: bool
    params: dict[str, Any]
    tool_params: dict[str, Any]
    input_records: tuple[dict[str, Any], ...] = ()
    started_monotonic: float = 0.0
    started_wall: str = ""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _short_error(exc: BaseException, limit: int = 400) -> str:
    text = " ".join(str(exc).split())
    return text if len(text) <= limit else text[:limit] + "…"


def _normalise_relative(raw: Any, *, label: str) -> str:
    """规范化用户提供的相对路径并拒绝越权/非法形式。"""

    if not isinstance(raw, str):
        raise HandlerError(f"{label} 必须是字符串")
    text = raw.strip()
    if not text:
        raise HandlerError(f"{label} 不能为空")
    if "\x00" in text or _VSI_RE.search(text) or "/vsi" in text.lower():
        raise HandlerError(f"{label} 不允许使用虚拟路径（/vsi* 等）")
    if "\\" in text:
        raise HandlerError(f"{label} 必须使用 POSIX 相对路径（不允许反斜杠）")
    if text.startswith("/") or _DRIVE_RE.match(text):
        raise HandlerError(f"{label} 必须是相对于数据工作目录的路径，不支持绝对路径")
    if _ILLEGAL_SEGMENT_RE.search(text):
        raise HandlerError(f"{label} 包含非法字符")
    segments: list[str] = []
    for segment in text.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            raise HandlerError(f"{label} 不允许包含上级跳转符号 (..)")
        if _ILLEGAL_SEGMENT_RE.search(segment):
            raise HandlerError(f"{label} 包含不支持的特殊字符")
        segments.append(segment)
    if not segments:
        raise HandlerError(f"{label} 不能为空")
    return "/".join(segments)


def _reject_symlink_components(root: Path, rel: str, *, label: str) -> None:
    current = root
    for part in rel.split("/"):
        current = current / part
        if current.is_symlink():
            raise HandlerError(f"{label} 不允许经过符号链接: {rel}")


def _resolve_under(root: Path, rel: str, *, label: str, must_exist: bool) -> Path:
    """把已规范化的相对路径解析到 root 内并校验符号链接/越界。"""

    root_resolved = root.resolve()
    _reject_symlink_components(root_resolved, rel, label=label)
    candidate = (root_resolved / PurePosixPath(rel)).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise HandlerError(f"{label} 必须位于数据工作目录内: {rel}")
    if must_exist and not candidate.exists():
        raise HandlerError(f"{label} 不存在: {rel}")
    return candidate


def _resolve_data_dir(ctx: JobContext, raw: Any) -> Path:
    settings = ctx.settings
    if raw is not None and not isinstance(raw, str):
        raise HandlerError("dataDir 必须是字符串")
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise HandlerError("dataDir 不能为空")
        if "\x00" in text or _VSI_RE.search(text) or "/vsi" in text.lower():
            raise HandlerError("dataDir 包含非法虚拟路径")
        if any(part == ".." for part in text.replace("\\", "/").split("/")):
            raise HandlerError("dataDir 不允许包含上级跳转符号 (..)")
        raw_candidate = Path(text).expanduser()
    else:
        raw_candidate = None

    configured = getattr(settings, "toolbox_data_dir", None)
    if configured is not None:
        data_dir = Path(configured).expanduser().resolve()
        if raw_candidate is not None:
            _LOGGER.debug(
                "toolbox.data_dir_mapped",
                requested=str(raw_candidate),
                local=str(data_dir),
            )
    else:
        if raw_candidate is None:
            raise HandlerError("params_json 缺少 dataDir")
        if not raw_candidate.is_absolute():
            raise HandlerError("dataDir 必须是绝对路径")
        data_dir = raw_candidate.resolve()
    if not data_dir.is_dir():
        raise HandlerError(f"数据工作目录不存在或不是文件夹: {data_dir.name or data_dir}")
    if data_dir.parent == data_dir:
        raise HandlerError("不能使用磁盘根目录作为数据工作目录")
    return data_dir


def _optional_positive_int(value: Any, *, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HandlerError(f"{label} 必须是正整数")
    return int(value)


def _parse_bool(value: Any, *, label: str, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise HandlerError(f"{label} 必须是布尔值 true/false")
    return value


def _dataset_bucket(settings: Any, category: str) -> str:
    if category == "terrain":
        return settings.s3_terrain_bucket
    if category in ("model_3d", "geology"):
        return settings.s3_models_bucket
    if category == "gravity_field":
        return settings.s3_gravity_bucket
    return settings.s3_cog_bucket


def _artifact_bucket(settings: Any, artifact: str, category: str) -> str:
    if artifact.startswith(("tiles/", "cog/", "gravity/")):
        return settings.s3_cog_bucket
    if artifact.startswith("terrain/"):
        return settings.s3_terrain_bucket
    if artifact.startswith(("models/", "three/", "geology/")):
        return settings.s3_models_bucket
    return _dataset_bucket(settings, category)


def _safe_local_name(raw: str) -> str:
    cleaned = raw.strip().replace("/", "_").replace("\\", "_")
    cleaned = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fa5]+", "_", cleaned)
    cleaned = cleaned.strip("._")
    return cleaned[:120] or "object"


def _download_dataset_artifact(
    ctx: JobContext,
    dataset: Dataset,
    artifact: str,
    root: Path,
) -> list[Path]:
    category = (dataset.category or dataset.data_type or "").lower()
    bucket = _artifact_bucket(ctx.settings, artifact, category)
    lower = artifact.lower()
    directory_prefix = artifact.startswith(("models/", "three/", "geology/"))
    if directory_prefix and not artifact.endswith("/"):
        last = artifact.rsplit("/", 1)[-1]
        prefix = artifact.rsplit("/", 1)[0] if "." in last else artifact
        dest_dir = root / _safe_local_name(prefix)
        ctx.storage.download_prefix(bucket, prefix, dest_dir)
        return [dest_dir]
    if lower.endswith(tuple(_FILE_EXTENSIONS)):
        dest = root / _safe_local_name(artifact.rsplit("/", 1)[-1])
        ctx.storage.download_object(bucket, artifact, dest, label="数据集制品")
        return [dest]
    dest_dir = root / _safe_local_name(artifact)
    ctx.storage.download_prefix(bucket, artifact, dest_dir)
    return [dest_dir]


def _materialize_dataset_inputs(ctx: JobContext, dataset: Dataset, root: Path) -> list[Path]:
    """把 dataset 输入（raw_key 优先，制品/表导出兜底）下载到任务临时目录。"""

    root.mkdir(parents=True, exist_ok=True)
    attempts: list[str] = []
    raw_key = dataset.raw_key
    if isinstance(raw_key, str) and raw_key.strip():
        try:
            suffix = safe_suffix_from_key(raw_key)
            destination = ctx.input_dir / f"dataset_{dataset.id}" / f"raw{suffix}"
            downloaded = ctx.storage.download_raw(raw_key, destination)
            path = Path(downloaded)
            if not path.is_file():
                raise HandlerError("下载后未找到原始文件")
            _LOGGER.info(
                "toolbox.dataset_input_downloaded",
                datasetId=dataset.id,
                source="raw",
                key=raw_key,
            )
            return [path]
        except Exception as exc:
            attempts.append(f"原始对象下载失败: {_short_error(exc)}")
            _LOGGER.warning(
                "toolbox.dataset_raw_download_failed",
                datasetId=dataset.id,
                error=_short_error(exc),
            )
    artifact = dataset.artifact_key
    if isinstance(artifact, str) and artifact.strip():
        try:
            validate_object_key(artifact)
            paths = _download_dataset_artifact(ctx, dataset, artifact, root)
            _LOGGER.info(
                "toolbox.dataset_input_downloaded",
                datasetId=dataset.id,
                source="artifact",
                key=artifact,
            )
            return paths
        except Exception as exc:
            attempts.append(f"制品下载失败: {_short_error(exc)}")
            _LOGGER.warning(
                "toolbox.dataset_artifact_download_failed",
                datasetId=dataset.id,
                error=_short_error(exc),
            )
    table_name = getattr(dataset, "table_name", None)
    category = (dataset.category or dataset.data_type or "").lower()
    if isinstance(table_name, str) and table_name and category == "vector":
        try:
            features = ctx.repository.export_vector_features(table_name)
            collection = {
                "type": "FeatureCollection",
                "name": dataset.name or f"dataset_{dataset.id}",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": item.get("geometry"),
                        "properties": item.get("properties") or {},
                    }
                    for item in features
                    if isinstance(item, Mapping)
                ],
            }
            destination = root / "export.geojson"
            destination.write_text(
                json.dumps(collection, ensure_ascii=False, allow_nan=False),
                encoding="utf-8",
            )
            _LOGGER.info(
                "toolbox.dataset_input_exported", datasetId=dataset.id, features=len(features)
            )
            return [destination]
        except Exception as exc:
            attempts.append(f"空间表导出失败: {_short_error(exc)}")
    detail = "；".join(attempts) if attempts else "数据集缺少可用的 raw_key/artifact_key/table_name"
    raise HandlerError(f"无法准备数据集 {dataset.id} 的输入: {detail}")


def resolve_toolbox_job(ctx: JobContext) -> ToolboxJob:
    """解析并校验工具箱任务参数、数据工作目录、输入与注册目标。"""

    job = ctx.job
    if not str(job.job_type).startswith("toolbox_"):
        raise HandlerError(f"算子 {job.job_type!r} 不是工具箱任务")
    ctx.check_cancelled()
    params = job.params_json
    if not isinstance(params, Mapping):
        raise HandlerError("params_json 必须是 JSON 对象")
    params_dict = dict(params)

    data_dir = _resolve_data_dir(ctx, params_dict.get("dataDir"))
    output_rel = _normalise_relative(params_dict.get("outputDir"), label="outputDir")
    root_guard = _resolve_under(data_dir, output_rel, label="outputDir", must_exist=False)
    if root_guard == data_dir.resolve():
        raise HandlerError("outputDir 不能是数据工作目录本身")
    if root_guard.exists() and not root_guard.is_dir():
        raise HandlerError("outputDir 已存在但不是文件夹")
    try:
        root_guard.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HandlerError(f"创建输出目录失败: {_short_error(exc)}") from exc
    output_dir = _resolve_under(data_dir, output_rel, label="outputDir", must_exist=True)
    if not output_dir.is_dir():
        raise HandlerError("outputDir 不是文件夹")

    input_mode_raw = params_dict.get("inputMode")
    if not isinstance(input_mode_raw, str):
        raise HandlerError("inputMode 必须是 workspace 或 dataset")
    input_mode = input_mode_raw.strip().lower()
    if input_mode not in ("workspace", "dataset"):
        raise HandlerError("inputMode 必须是 workspace 或 dataset")

    register = _parse_bool(
        params_dict.get("registerAsDataset"), label="registerAsDataset", default=False
    )
    source_id = _optional_positive_int(params_dict.get("sourceDatasetId"), label="sourceDatasetId")
    target_id = _optional_positive_int(params_dict.get("targetDatasetId"), label="targetDatasetId")

    source_dataset: Dataset | None = None
    target_dataset: Dataset | None = None
    input_paths: tuple[str, ...] = ()
    inputs: list[Path] = []
    records: list[dict[str, Any]] = []

    if input_mode == "workspace":
        raw_inputs = params_dict.get("inputPaths")
        if not isinstance(raw_inputs, (list, tuple)) or not raw_inputs:
            raise HandlerError("inputPaths 必须是非空路径列表")
        if len(raw_inputs) > 256:
            raise HandlerError("inputPaths 数量过多（最多 256 个）")
        relative_paths: list[str] = []
        for index, item in enumerate(raw_inputs):
            rel = _normalise_relative(item, label=f"inputPaths[{index}]")
            resolved = _resolve_under(data_dir, rel, label=f"inputPaths[{index}]", must_exist=True)
            relative_paths.append(rel)
            inputs.append(resolved)
            records.append(
                {
                    "source": "workspace",
                    "path": rel,
                    "kind": "directory" if resolved.is_dir() else "file",
                }
            )
        input_paths = tuple(relative_paths)
        if register and target_id is None:
            raise HandlerError("registerAsDataset=true 时必须提供 targetDatasetId")
    else:
        if source_id is None:
            raise HandlerError("inputMode=dataset 时必须提供 sourceDatasetId")
        source_dataset = ctx.repository.get_dataset(source_id)
        if source_dataset is None:
            raise HandlerError(f"源数据集不存在: {source_id}")
        if source_dataset.status not in (None, "ready"):
            raise HandlerError(f"源数据集尚未就绪（status={source_dataset.status}）")
        try:
            inputs = _materialize_dataset_inputs(
                ctx, source_dataset, ctx.input_dir / f"dataset_{source_id}"
            )
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"准备源数据集输入失败: {_short_error(exc)}") from exc
        records.append(
            {
                "source": "dataset",
                "datasetId": source_dataset.id,
                "name": source_dataset.name,
                "category": source_dataset.category,
                "rawKey": source_dataset.raw_key,
                "artifactKey": source_dataset.artifact_key,
            }
        )
        if register and target_id is None:
            raise HandlerError("registerAsDataset=true 时必须提供 targetDatasetId")

    if register:
        assert target_id is not None  # 上方分支已校验
        if source_id is not None and target_id == source_id:
            raise HandlerError("targetDatasetId 不能与 sourceDatasetId 相同")
        target_dataset = ctx.repository.get_dataset(target_id)
        if target_dataset is None:
            raise HandlerError(f"目标数据集不存在: {target_id}")
    else:
        # 不注册时忽略 targetDatasetId（兼容重试/历史任务），且绝不回写源数据集。
        target_dataset = None
        target_id = None
        if params_dict.get("targetDatasetId") is not None:
            _LOGGER.warning(
                "toolbox.target_dataset_ignored",
                jobId=job.id,
                reason="registerAsDataset=false",
            )

    tool_params = {key: value for key, value in params_dict.items() if key not in ENVELOPE_KEYS}
    ctx.check_cancelled()
    return ToolboxJob(
        job_id=job.id,
        tool_type=str(job.job_type),
        task_name=getattr(job, "task_name", None),
        data_dir=data_dir.resolve(),
        output_dir=output_dir,
        output_dir_rel=output_rel,
        input_mode=input_mode,
        input_paths=input_paths,
        inputs=tuple(inputs),
        source_dataset=source_dataset,
        target_dataset=target_dataset,
        register_as_dataset=register,
        params=params_dict,
        tool_params=tool_params,
        input_records=tuple(records),
        started_monotonic=time.monotonic(),
        started_wall=_now_iso(),
    )


def expand_toolbox_inputs(ctx: JobContext, tb: ToolboxJob) -> list[Path]:
    """展开输入：目录/普通文件原样返回，ZIP 经安全解包后返回解包根目录。"""

    expanded: list[Path] = []
    extracted_root = ctx.input_dir / "extracted"
    for index, raw_path in enumerate(tb.inputs):
        ctx.check_cancelled()
        path = Path(raw_path)
        if path.is_symlink():
            raise HandlerError(f"输入不允许为符号链接: {path.name}")
        if path.is_dir():
            expanded.append(path)
            continue
        if not path.is_file():
            raise HandlerError(f"输入不存在或不是普通文件/文件夹: {path.name}")
        is_zip = path.suffix.lower() == ".zip" or zipfile.is_zipfile(path)
        if not is_zip:
            expanded.append(path)
            continue
        target = extracted_root / f"input_{index}"
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        try:
            extraction = safe_extract_zip(
                path,
                target,
                max_files=ctx.settings.max_zip_files,
                max_bytes=ctx.settings.max_extract_bytes,
            )
        except ArchiveError as exc:
            raise HandlerError(f"ZIP 安全解包失败: {exc}") from exc
        if extraction.file_count == 0:
            raise HandlerError("ZIP 归档为空，未找到任何可用文件")
        _LOGGER.info(
            "toolbox.input_extracted",
            jobId=tb.job_id,
            name=path.name,
            files=extraction.file_count,
        )
        expanded.append(target)
    ctx.check_cancelled()
    return expanded


def _is_ignored_relative(relative: Path) -> bool:
    return any(part == "__MACOSX" or part.startswith(".") for part in relative.parts)


def find_toolbox_files(
    roots: Sequence[Path],
    suffixes: Sequence[str],
    *,
    prefer_name: str | None = None,
) -> list[Path]:
    """在输入根下递归定位指定后缀的普通文件（忽略隐藏项与符号链接）。"""

    normalized = tuple(
        suffix.lower() if suffix.startswith(".") else f".{suffix.lower()}" for suffix in suffixes
    )
    suffix_index = {suffix: index for index, suffix in enumerate(normalized)}

    def _collect(root: Path) -> list[tuple[Path, Path]]:
        if root.is_symlink():
            return []
        if root.is_file():
            return [(root, Path(root.name))]
        if not root.is_dir():
            return []
        found: list[tuple[Path, Path]] = []
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            current = Path(dirpath)
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name != "__MACOSX"
                and not name.startswith(".")
                and not (current / name).is_symlink()
            )
            for filename in sorted(filenames):
                file_path = current / filename
                if file_path.is_symlink() or not file_path.is_file():
                    continue
                relative = file_path.relative_to(root)
                if _is_ignored_relative(relative):
                    continue
                found.append((file_path, relative))
        return found

    candidates: list[tuple[int, int, int, str, Path]] = []
    for root_index, root in enumerate(roots):
        for file_path, relative in _collect(Path(root)):
            suffix = file_path.suffix.lower()
            if suffix not in suffix_index:
                continue
            preferred = 0
            if prefer_name is not None and file_path.name.lower() == prefer_name.lower():
                preferred = 0
            else:
                preferred = 1 if prefer_name is not None else 0
            candidates.append(
                (
                    preferred,
                    len(relative.parts),
                    suffix_index[suffix],
                    f"{root_index}:{relative.as_posix().lower()}",
                    file_path,
                )
            )
    candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    seen: set[Path] = set()
    result: list[Path] = []
    for *_, path in candidates:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        result.append(path)
    return result


def safe_param_path(tb: ToolboxJob, raw: Any, *, label: str) -> Path:
    """校验并解析工具箱参数中的 dataDir 相对路径（如 ``clipGeoJsonPath``）。"""

    rel = _normalise_relative(raw, label=label)
    resolved = _resolve_under(tb.data_dir, rel, label=label, must_exist=True)
    if resolved.is_symlink():
        raise HandlerError(f"{label} 不允许为符号链接")
    return resolved


def _jsonable(value: Any, *, path: str = "value") -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise HandlerError(f"结果字段 {path} 不能是 NaN/Inf")
        return value
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item, path=f"{path}.{key}") for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item, path=f"{path}[{index}]") for index, item in enumerate(value)]
    item_attr = getattr(value, "item", None)
    if callable(item_attr):
        try:
            return _jsonable(item_attr(), path=path)
        except Exception:  # pragma: no cover - 非常规对象
            pass
    raise HandlerError(f"结果字段 {path} 无法序列化为 JSON（{type(value).__name__}）")


def _normalise_bbox(value: Any) -> tuple[float, float, float, float] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise HandlerError("bbox 必须是 [west, south, east, north] 四个数值")
    numbers: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise HandlerError("bbox 只能包含有限数值")
        number = float(item)
        if number != number or number in (float("inf"), float("-inf")):
            raise HandlerError("bbox 只能包含有限数值")
        numbers.append(number)
    west, south, east, north = numbers
    if west > east or south > north:
        raise HandlerError("bbox 必须满足 west <= east 且 south <= north")
    if west < -180.0 or east > 180.0 or south < -90.0 or north > 90.0:
        raise HandlerError("bbox 必须是 WGS84 经纬度范围 [-180,-90,180,90]")
    return west, south, east, north


def _normalise_center(value: Any) -> tuple[float, float, float] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise HandlerError("center 必须是 [lng, lat, alt] 三个数值")
    numbers: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise HandlerError("center 只能包含有限数值")
        number = float(item)
        if number != number or number in (float("inf"), float("-inf")):
            raise HandlerError("center 只能包含有限数值")
        numbers.append(number)
    lng, lat, alt = numbers
    if not (-180.0 <= lng <= 180.0 and -90.0 <= lat <= 90.0):
        raise HandlerError("center 的经纬度超出 WGS84 范围")
    return lng, lat, alt


def _collect_output_files(ctx: JobContext, output_dir: Path) -> list[dict[str, Any]]:
    root = output_dir.resolve()
    files: list[dict[str, Any]] = []
    total_bytes = 0
    max_files = int(getattr(ctx.settings, "toolbox_max_output_files", 100_000))
    max_bytes = int(getattr(ctx.settings, "toolbox_max_output_bytes", 50 * 1024 * 1024 * 1024))
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for dirname in list(dirnames):
            child = current / dirname
            if child.is_symlink():
                raise HandlerError(f"输出目录内不允许符号链接目录: {dirname}")
        for filename in filenames:
            path = current / filename
            if path.is_symlink():
                raise HandlerError(f"输出目录内不允许符号链接文件: {filename}")
            if not path.is_file():
                raise HandlerError(f"输出目录内仅允许普通文件: {filename}")
            relative = path.relative_to(root).as_posix()
            if relative == "task-meta.json":
                continue
            try:
                _normalise_relative(relative, label="产物路径")
            except HandlerError as exc:
                raise HandlerError(f"产物相对路径非法: {relative!r}") from exc
            size = path.stat().st_size
            files.append({"path": relative, "size": size})
            total_bytes += size
            if len(files) > max_files:
                raise HandlerError(f"产物文件数量超过上限 TOOLBOX_MAX_OUTPUT_FILES={max_files}")
            if total_bytes > max_bytes:
                raise HandlerError(f"产物总大小超过上限 TOOLBOX_MAX_OUTPUT_BYTES={max_bytes}")
    files.sort(key=lambda item: item["path"])
    return files


def _has_root_xyz_tiles(files: Sequence[str]) -> bool:
    pattern = re.compile(r"^\d+/\d+/\d+\.(?:png|webp|jpg|jpeg|pbf|terrain)$", re.IGNORECASE)
    return any(pattern.match(relative) for relative in files)


def _plan_registration(
    ctx: JobContext,
    target: Dataset,
    files: Sequence[dict[str, Any]],
    primary_file: str | None,
) -> tuple[str, str, str, str]:
    """返回 ``(bucket, prefix, artifact_key, upload_mode)``。"""

    settings = ctx.settings
    target_id = target.id
    category = (target.category or target.data_type or "").lower()
    rel_paths = [item["path"] for item in files]
    root_files = {relative for relative in rel_paths if "/" not in relative}
    if primary_file is not None:
        normalised = _normalise_relative(primary_file, label="primary_file")
        if normalised not in rel_paths:
            raise HandlerError(f"primary_file 不在产物文件清单中: {primary_file!r}")
        primary_file = normalised
    if not rel_paths:
        raise HandlerError("输出目录为空，无法注册为数据集")

    if category == "model_3d" and "tileset.json" in root_files:
        prefix = f"models/{target_id}"
        return (
            settings.s3_models_bucket,
            prefix,
            f"{prefix}/tileset.json",
            "directory",
        )
    if category == "terrain" and "layer.json" in root_files:
        prefix = f"terrain/{target_id}"
        return settings.s3_terrain_bucket, prefix, prefix, "directory"
    if category == "imagery" and _has_root_xyz_tiles(rel_paths):
        prefix = f"tiles/{target_id}"
        return settings.s3_cog_bucket, prefix, prefix, "directory"
    if (
        category == "imagery"
        and len(rel_paths) == 1
        and rel_paths[0].lower().endswith((".tif", ".tiff"))
    ):
        return (
            settings.s3_cog_bucket,
            f"cog/{target_id}",
            f"cog/{target_id}.tif",
            "cog",
        )
    bucket = _dataset_bucket(settings, category)
    prefix = f"toolbox/{target_id}"
    if primary_file is not None:
        artifact = f"{prefix}/{primary_file}"
    elif len(rel_paths) == 1:
        artifact = f"{prefix}/{rel_paths[0]}"
    else:
        artifact = prefix
    return bucket, prefix, artifact, "directory"


def _upload_registered_output(
    ctx: JobContext,
    tb: ToolboxJob,
    target: Dataset,
    output_dir: Path,
    files: Sequence[dict[str, Any]],
    primary_file: str | None,
) -> tuple[str, str, str]:
    bucket, prefix, artifact_key, mode = _plan_registration(ctx, target, files, primary_file)
    expected_keys = {f"{prefix}/{item['path']}" for item in files}
    expected_bytes = sum(int(item["size"]) for item in files)
    ctx.check_cancelled()
    ctx.report_progress(90)
    try:
        if mode == "cog":
            source = output_dir / files[0]["path"]
            uploaded_key = ctx.storage.upload_cog(artifact_key, source, dataset_id=target.id)
            if uploaded_key != artifact_key:
                raise HandlerError(
                    f"对象存储上传回执异常：期望 {artifact_key}，实际 {uploaded_key}"
                )
            ctx.report_progress(98)
            return bucket, prefix, artifact_key

        def on_upload(completed: int, total: int) -> None:
            if total <= 0:
                return
            ctx.report_progress(min(98, 92 + int(completed * 6 / total)))

        result = ctx.storage.upload_directory(
            bucket,
            prefix,
            output_dir,
            progress_callback=on_upload,
            cancel_check=ctx.cancel_event.is_set,
        )
    except UploadCanceledError as exc:
        raise HandlerError(f"产物上传被取消: {exc}") from exc
    except HandlerError:
        raise
    except Exception as exc:
        raise HandlerError(f"产物上传对象存储失败: {_short_error(exc)}") from exc
    if result.bucket != bucket or result.prefix != prefix:
        raise HandlerError(
            f"对象存储上传回执 bucket/prefix 不一致: {result.bucket}/{result.prefix}"
        )
    if result.file_count != len(files) or result.total_bytes != expected_bytes:
        raise HandlerError(
            "对象存储上传回执文件数/字节数不一致: "
            f"期望 {len(files)} 个/{expected_bytes} 字节，"
            f"实际 {result.file_count} 个/{result.total_bytes} 字节"
        )
    if set(result.uploaded_keys) != expected_keys:
        missing = sorted(expected_keys - set(result.uploaded_keys))
        extra = sorted(set(result.uploaded_keys) - expected_keys)
        raise HandlerError(f"对象存储上传对象集合不一致（缺失 {missing[:3]}，多余 {extra[:3]}）")
    return bucket, prefix, artifact_key


def finalize_toolbox_job(
    ctx: JobContext,
    tb: ToolboxJob,
    *,
    summary: Mapping[str, Any] | None = None,
    bbox: Sequence[float] | None = None,
    srid: int | None = None,
    center: Sequence[float] | None = None,
    warnings: Sequence[str] = (),
    primary_file: str | None = None,
    parameters: Mapping[str, Any] | None = None,
    meta: Mapping[str, Any] | None = None,
    result_extra: Mapping[str, Any] | None = None,
) -> DatasetUpdate:
    """写出 ``task-meta.json``、结果摘要，并按需上传注册目标数据集。

    ``result_extra`` 为可选的结果附加字段（如 ``toolbox_imagery_tiles`` 回写
    ``tileSrid``），会合并进 ``result_json`` 与 ``task-meta.json`` 保持两者一致。
    """

    ctx.check_cancelled()
    output_dir = tb.output_dir
    if not output_dir.is_dir():
        raise HandlerError("算子未创建输出目录")
    files = _collect_output_files(ctx, output_dir)
    if not files:
        raise HandlerError("任务未产生任何产物文件")
    bbox_value = _normalise_bbox(bbox)
    center_value = _normalise_center(center)
    if srid is not None and (isinstance(srid, bool) or not isinstance(srid, int) or srid <= 0):
        raise HandlerError("srid 必须是正整数")
    summary_value = _jsonable(dict(summary) if summary is not None else {}, path="summary")
    parameters_value = _jsonable(
        dict(parameters) if parameters is not None else dict(tb.tool_params),
        path="parameters",
    )
    warning_list = [str(item) for item in warnings if str(item).strip()]
    inputs_value = _jsonable([dict(item) for item in tb.input_records], path="inputs")
    meta_extra = _jsonable(dict(meta) if meta is not None else {}, path="meta")
    if result_extra is not None and not isinstance(result_extra, Mapping):
        raise HandlerError("result_extra 必须是 JSON 对象")
    result_extra_value = _jsonable(
        dict(result_extra) if result_extra is not None else {}, path="resultExtra"
    )

    generated_at = _now_iso()
    duration_ms = max(0, int((time.monotonic() - tb.started_monotonic) * 1000))
    total_bytes = sum(int(item["size"]) for item in files)
    target = tb.target_dataset if tb.register_as_dataset else None
    bucket: str | None = None
    prefix: str | None = None
    artifact_key: str | None = None
    if tb.register_as_dataset:
        if target is None:
            raise HandlerError("registerAsDataset=true 但缺少目标数据集")
        bucket, prefix, artifact_key = _upload_registered_output(
            ctx, tb, target, output_dir, files, primary_file
        )
    else:
        ctx.report_progress(92)

    dataset_id_value = target.id if target is not None else None
    base_result: dict[str, Any] = {
        "success": True,
        "schemaVersion": "1.0",
        "jobId": tb.job_id,
        "toolType": tb.tool_type,
        "taskName": tb.task_name,
        "outputDir": tb.output_dir_rel,
        "generatedAt": generated_at,
        "durationMs": duration_ms,
        "inputMode": tb.input_mode,
        "srid": srid,
        "bbox": list(bbox_value) if bbox_value is not None else None,
        "files": files,
        "fileCount": len(files),
        "totalBytes": total_bytes,
        "taskMeta": "task-meta.json",
        "registered": bool(tb.register_as_dataset),
        "datasetId": dataset_id_value,
        "artifactKey": artifact_key,
        "bucket": bucket,
        "prefix": prefix,
        "summary": summary_value,
        "warnings": warning_list,
    }
    base_result.update(result_extra_value)
    task_meta = {
        **base_result,
        "inputs": inputs_value,
        "parameters": parameters_value,
        "coordinateSystem": {
            "srid": srid,
            "bboxSrid": 4326 if bbox_value is not None else None,
        },
    }
    for name, payload in (("task-meta.json", task_meta), ("result_json", base_result)):
        try:
            json.dumps(payload, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise HandlerError(f"{name} 无法序列化为 JSON: {exc}") from exc
    try:
        (output_dir / "task-meta.json").write_text(
            json.dumps(task_meta, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        raise HandlerError(f"写出 task-meta.json 失败: {_short_error(exc)}") from exc
    ctx.set_result(base_result)
    ctx.report_progress(99)
    _LOGGER.info(
        "toolbox.finalized",
        jobId=tb.job_id,
        toolType=tb.tool_type,
        fileCount=len(files),
        totalBytes=total_bytes,
        registered=bool(tb.register_as_dataset),
        artifactKey=artifact_key,
        durationMs=duration_ms,
    )

    if target is None:
        return DatasetUpdate()
    dataset_meta: dict[str, Any] = {
        **meta_extra,
        "kind": "toolbox",
        "generator": tb.tool_type,
        "toolboxTool": tb.tool_type,
        "outputDir": tb.output_dir_rel,
        "artifactKey": artifact_key,
        "artifactBucket": bucket,
        "artifactPrefix": prefix,
        "fileCount": len(files),
        "totalBytes": total_bytes,
        "srid": srid,
        "bbox": list(bbox_value) if bbox_value is not None else None,
        "summary": summary_value,
        "warnings": warning_list,
        "taskMeta": f"{tb.output_dir_rel}/task-meta.json",
        "taskMetaFile": "task-meta.json",
    }
    update = DatasetUpdate(
        status="ready",
        artifact_key=artifact_key,
        srid=srid,
        bbox=bbox_value,
        meta_json=dataset_meta,
    )
    if center_value is not None:
        update.center_lng = center_value[0]
        update.center_lat = center_value[1]
        update.center_alt = center_value[2]
    return update


__all__ = [
    "ENVELOPE_KEYS",
    "TOOLBOX_ACTIVE_JOB_TYPES",
    "TOOLBOX_JOB_TYPES",
    "TOOLBOX_LEGACY_JOB_TYPES",
    "ToolboxJob",
    "expand_toolbox_inputs",
    "finalize_toolbox_job",
    "find_toolbox_files",
    "resolve_toolbox_job",
    "safe_param_path",
]
