"""算子公共工具：下载 ``gis-raw`` 原始对象、安全解包并定位 GDAL 可读的本地文件。"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from gis_processor.handlers.base import HandlerError, JobContext
from gis_processor.logging_setup import get_logger
from gis_processor.models import Dataset
from gis_processor.security.archive import ArchiveError, safe_extract_zip
from gis_processor.storage.s3_client import safe_suffix_from_key

_LOGGER = get_logger(__name__)

VectorKind = Literal["vector", "raster"]

VECTOR_SUFFIXES: tuple[str, ...] = (".shp", ".gpkg", ".geojson")
RASTER_SUFFIXES: tuple[str, ...] = (
    ".tif",
    ".tiff",
    ".img",
    ".vrt",
    ".jp2",
    ".nc",
    ".hdf",
    ".h5",
    ".grd",
    ".dem",
    ".asc",
    ".hgt",
)


@dataclass(frozen=True, slots=True)
class PreparedInput:
    """准备好的 GDAL 输入：``path`` 始终位于任务临时目录内。"""

    path: Path
    root: Path
    was_archive: bool


def _is_ignored(relative: Path) -> bool:
    """忽略隐藏文件与 macOS 资源叉目录（``__MACOSX``）。"""

    return any(part == "__MACOSX" or part.startswith(".") for part in relative.parts)


def _find_by_priority(root: Path, suffixes: tuple[str, ...], *, kind: str) -> Path | None:
    candidates: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if _is_ignored(relative):
            continue
        if path.suffix.lower() in suffixes:
            candidates.append(path)
    if not candidates:
        return None
    for suffix in suffixes:
        matched = sorted(p for p in candidates if p.suffix.lower() == suffix)
        if matched:
            if len(matched) > 1:
                _LOGGER.warning(
                    f"{kind}.multiple_candidates",
                    selected=str(matched[0].relative_to(root)),
                    count=len(matched),
                )
            return matched[0]
    return None


def locate_vector_source(root: Path) -> Path:
    """在已解包目录中按 ``.shp`` > ``.gpkg`` > ``.geojson`` 优先级定位矢量源文件。"""

    found = _find_by_priority(root, VECTOR_SUFFIXES, kind="vector")
    if found is None:
        raise HandlerError("未在输入或压缩包中找到 .shp / .gpkg / .geojson 矢量文件")
    return found


def locate_raster_source(root: Path) -> Path:
    """在已解包目录中定位常见栅格文件（GeoTIFF 优先）。"""

    found = _find_by_priority(root, RASTER_SUFFIXES, kind="raster")
    if found is None:
        raise HandlerError("未在输入或压缩包中找到受支持的栅格文件（如 .tif/.tiff）")
    return found


def explicit_data_type(data_type: str | None) -> VectorKind | None:
    """把 ``gis_datasets.data_type`` 规范为受控类型；未知值返回 ``None``。"""

    if data_type in ("vector", "raster"):
        return data_type  # type: ignore[return-value]
    return None


def resolve_asset_kind(dataset: Dataset) -> str:
    """解析数据集的资产类别。

    优先使用统一资产目录的 ``category``；旧契约只有 ``data_type`` 时映射为
    ``vector`` / ``imagery``；统一资产目录支持 ``vector`` / ``imagery`` /
    ``terrain`` / ``model_3d`` / ``three_model`` / ``gravity_field`` /
    ``geology``；均缺失时返回 ``unknown``。
    """

    category = (dataset.category or "").strip().lower()
    if category in (
        "vector",
        "imagery",
        "terrain",
        "model_3d",
        "three_model",
        "gravity_field",
        "geology",
    ):
        return category
    data_type = (dataset.data_type or "").strip().lower()
    if data_type == "vector":
        return "vector"
    if data_type in ("raster", "imagery"):
        return "imagery"
    if data_type in ("terrain", "model_3d"):
        return data_type
    if data_type == "geology":
        return "geology"
    return category or data_type or "unknown"


def kind_from_local_path(path: Path) -> VectorKind:
    """按本地文件名扩展名推断类型（仅用于 ``probe`` 缺失 data_type 的兜底路径）。"""

    return "raster" if path.suffix.lower() in RASTER_SUFFIXES else "vector"


def prepare_source(
    ctx: JobContext,
    *,
    data_type: VectorKind | None,
) -> PreparedInput:
    """下载 ``dataset.raw_key``，必要时安全解压并定位 GDAL 输入文件。

    进度约定：下载开始 8%，下载完成 15%，解压完成 30%，定位完成 35%。
    """

    raw_key = ctx.dataset.raw_key
    if not isinstance(raw_key, str) or not raw_key.strip():
        raise HandlerError("数据集缺少 raw_key，无法读取原始文件")
    try:
        suffix = safe_suffix_from_key(raw_key)
    except ValueError as exc:
        raise HandlerError(f"非法的原始对象 Key: {exc}") from exc

    ctx.check_cancelled()
    ctx.report_progress(8)
    destination = ctx.input_dir / f"source{suffix}"
    try:
        downloaded = ctx.storage.download_raw(raw_key, destination)
    except Exception as exc:
        if isinstance(exc, HandlerError):
            raise
        raise HandlerError(f"从 gis-raw 下载原始对象失败: {exc}") from exc
    ctx.check_cancelled()
    ctx.report_progress(15)
    source = Path(downloaded)

    known_suffixes = VECTOR_SUFFIXES + RASTER_SUFFIXES
    is_archive = suffix == ".zip" or (suffix not in known_suffixes and zipfile.is_zipfile(source))
    if not is_archive:
        ctx.report_progress(35)
        return PreparedInput(path=source, root=ctx.input_dir, was_archive=False)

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
        raise HandlerError(f"ZIP 安全解包失败: {exc}") from exc
    ctx.check_cancelled()
    if extraction.file_count == 0:
        raise HandlerError("ZIP 归档为空，未找到任何可用文件")
    ctx.report_progress(30)
    if data_type == "raster":
        located = locate_raster_source(extract_dir)
    elif data_type == "vector":
        located = locate_vector_source(extract_dir)
    else:
        # 未声明 data_type 的压缩包：先按矢量定位，失败再按栅格定位。
        try:
            located = locate_vector_source(extract_dir)
        except HandlerError:
            located = locate_raster_source(extract_dir)
    ctx.report_progress(35)
    return PreparedInput(path=located, root=extract_dir, was_archive=True)


__all__ = [
    "RASTER_SUFFIXES",
    "VECTOR_SUFFIXES",
    "PreparedInput",
    "VectorKind",
    "explicit_data_type",
    "kind_from_local_path",
    "locate_raster_source",
    "locate_vector_source",
    "prepare_source",
]
