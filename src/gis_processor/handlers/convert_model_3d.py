"""``convert_model_3d`` 算子：三维模型格式转换（GLB / GLTF / OBJ / 3D Tiles）。

流程：严格校验参数与源/目标数据集 → 从 ``gis-raw`` 只读下载源模型（ZIP 经
``safe_extract_zip`` 防 Zip Slip/压缩炸弹）→ 检查源类型（3D Tiles 包、b3dm/glb/gltf
瓦片或独立 GLB/GLTF/OBJ）→ 纯 Python 解析并应用上轴/缩放 → 写出目标产物到
``output_dir/convert`` → 通过 ``upload_directory`` 上传到 **``gis-models``** 的
``models/{targetDatasetId}/`` 前缀 → 回写**派生目标数据集**（``ctx.dataset`` /
``ctx.job.dataset_id``）的 ``artifact_key``、``bbox``、``center_*``、``meta_json`` 与
``status="ready"``；源模型数据集只读，不做任何修改。

任务/数据集契约（控制面 ``GisJobServiceImpl.prepareConvertModel3dJob`` 已预创建）：

- ``gis_jobs.dataset_id`` 与 ``ctx.dataset`` 是派生目标 ``model_3d`` 数据集；
- ``params_json`` 已注入 ``sourceDatasetId`` / ``targetDatasetId``，并给出默认
  ``targetFormat="glb"``、``scale=1.0``、``draco=false``（``outputName`` 仅控制面
  用于命名派生数据集，Worker 忽略）；
- 源模型原始对象位于 ``gis-raw``，Key 取 ``ctx.repository.get_dataset(sourceId).raw_key``
  （控制面创建派生目标时也复制了该 ``raw_key``，但 Worker 以源数据集记录为准）；
- 产物只写 ``gis-models``，绝不写 ``gis-raw`` 或其它桶。

参数（``params_json``；未知键忽略）：

- ``sourceDatasetId`` / ``targetDatasetId``：正整数；后者必须同时等于
  ``ctx.dataset.id`` 与 ``ctx.job.dataset_id``；
- ``targetFormat``：``glb`` | ``gltf`` | ``obj`` | ``3dtiles``，默认 ``glb``；
  去首尾空白、大小写不敏感；
- ``upAxis``：可选 ``Y`` | ``Z``（去空白、大小写不敏感），表示**输出上轴**；
  缺省为 ``Y``。独立 GLB/GLTF/OBJ 源视为 Y-up；3D Tiles 包取
  ``asset.gltfUpAxis``（缺省 Y）。Y-up → Z-up：``(x,y,z)->(x,-z,y)``；
  Z-up → Y-up：``(x,y,z)->(x,z,-y)``（位置与法线同转）。目标 ``3dtiles`` 且目标上轴
  为 Z 时，内容 ``model.glb`` 为 Z-up 且 ``tileset.json`` 写
  ``asset.gltfUpAxis="Z"``；为 Y 时内容 Y-up 且省略该字段（默认 Y）；
- ``scale``：有限数值且 ``> 0``（默认 ``1.0``；拒绝 bool/字符串/NaN/Inf/``<=0``），
  在节点变换之后均匀缩放位置；
- ``draco``：布尔值，默认 ``false``；``true`` 会被明确拒绝（当前镜像/环境没有
  Draco 编码器，不静默忽略）；
- 所有非法参数在读取源对象之前抛出 ``HandlerError``（中文消息）。

产物（固定文件名，全部位于上传根目录 ``output_dir/convert`` 下）：

- ``glb`` → ``model.glb``，``artifact_key = models/{targetId}/model.glb``；
- ``gltf`` → ``model.gltf``（buffer 内嵌为 ``data:application/octet-stream;base64,...``，
  自包含），``artifact_key = models/{targetId}/model.gltf``；
- ``obj`` → ``model.obj``（``v``/``vn``/``f`` 三角面、1 起始索引、不含 MTL/贴图），
  ``artifact_key = models/{targetId}/model.obj``；
- ``3dtiles`` → ``tileset.json``（3D Tiles 1.1 单模型封装，含 ``root.transform``/
  ``region``，``content.uri="model.glb"``）+ ``model.glb``；
  ``artifact_key = models/{targetId}/tileset.json``。若源本身是 3D Tiles ZIP 包且
  ``scale==1``、``upAxis`` 缺省或 ``Y``、源 ``asset.gltfUpAxis=="Y"``，则走**复制
  路径**：原样上传包根目录（``tileset.json`` 所在目录）全部普通文件，不重写 tileset。

定位回写（``bbox`` / ``center_*``）：

- 优先采用源数据集有效 ``bbox`` / ``center_lng``/``center_lat``/``center_alt``；
  center 缺失时由 bbox 中心推导经纬度，``center_alt`` 取源值或 ``0.0``；
- 单模型 ``3dtiles`` 输出：源无有效 bbox 时用默认范围 ``[-0.01,-0.01,0.01,0.01]``
  与中心 ``0/0/0``（与 ``package_3dtiles`` 一致）；
- ``3dtiles`` 复制路径：优先用 tileset ``root.boundingVolume`` 解析出的范围/中心
  （并附 warnings），不可用时回退源数据集值；
- 其它格式：源无有效范围/中心时 ``bbox``/``center_*`` 留空（不写回）。

``meta_json`` 记录 ``kind="model_3d"``、``generator="convert_model_3d"``、源/目标 ID、
``sourceFormat``/``targetFormat``、``upAxis``/``sourceUpAxis``/``axisRotated``、``scale``、
``draco:false``、实际输出 ``vertexCount``/``triangleCount``/``meshCount``/
``primitiveCount``/``materialCount``、``fileCount``/``totalBytes``/``fileFormats``、
``artifactKey``（3D Tiles 另有 ``tilesetKey``、``tileCount``、``assetVersion``、
``geometricError``、``packagingMode``；复制路径 ``copy:true``）、``sourceTileCount``
（3D Tiles 源）以及有时的 ``warnings`` 列表。``fileFormats`` 沿用 ``package_3dtiles``
口径：GLB/GLTF/OBJ 输出为模型格式 ``["glb"]``/``["gltf"]``/``["obj"]``，单模型
``3dtiles`` 为 ``["glb"]``（``fileCount`` 仍计 ``tileset.json`` 共 2 个文件），复制路径
沿用包检查结果（如 ``["b3dm","json"]``）。

进度：``5``（参数/数据集校验后）→ ``15``（下载后）→ ``20``（ZIP 解包前，仅 ZIP）→
``25``（解包/独立文件就绪）→ ``30``（源检查完成）→ ``35``/``38..54``/``58``（解析）→
``64``（旋转/缩放后）→ ``68``（写出序列化后）→ ``70``（产物落盘）→ 上传
``75 + int(done * 20 / total)``（上限 ``95``）→ ``96``（上传校验后）；成功由 Repository
统一置 ``100``。取消检查覆盖参数后、下载后、解包后、检查后、解析逐图元/逐瓦片/逐
OBJ 行、旋转/缩放/序列化、复制逐文件、上传逐文件与上传校验后。

限制：纹理/UV/顶点色/蒙皮/变形目标/动画不保留；仅支持索引三角图元（``mode=4``），
非三角图元/三角形条带拒绝；Draco/meshopt 压缩源拒绝；无 Draco 压缩输出；OBJ 无
MTL/贴图输出；``.pnts``/``.i3dm`` 等非三角网格 3D Tiles 内容忽略（有可转换内容时）
或失败；3D Tiles 包的 ``root.transform``/层级变换在提取几何时不应用（复制路径原样
保留包内容）；大模型全部在内存中解析/序列化，受进程内存与 ZIP 限额约束。
"""

from __future__ import annotations

import math
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from gis_processor.handlers.base import HandlerError, JobContext, JobHandler
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.handlers.model_convert_core import (
    MODEL_SOURCE_SUFFIXES,
    TARGET_FORMATS,
    UP_AXES,
    ConversionResult,
    ModelConvertError,
    SourceDescriptor,
    TilesetLocation,
    build_outputs,
    inspect_source,
    should_copy_package,
)
from gis_processor.logging_setup import get_logger
from gis_processor.models import Dataset, DatasetUpdate
from gis_processor.security.archive import ArchiveError, safe_extract_zip
from gis_processor.storage.s3_client import (
    UploadCanceledError,
    build_model_prefix,
    safe_suffix_from_key,
)

_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class _ResolvedGeo:
    """回写到目标数据集的定位信息；``location`` 仅生成单模型 3D Tiles 时使用。"""

    bbox: tuple[float, float, float, float] | None
    center_lng: float | None
    center_lat: float | None
    center_alt: float | None
    location: TilesetLocation | None


def _positive_int(params: Mapping[str, Any], name: str) -> int:
    value = params.get(name)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HandlerError(f"{name} 必须是正整数")
    return int(value)


def _parse_target_format(value: Any) -> str:
    if not isinstance(value, str):
        raise HandlerError("targetFormat 必须是字符串（glb / gltf / obj / 3dtiles）")
    normalized = value.strip().lower()
    if normalized not in TARGET_FORMATS:
        raise HandlerError(f"targetFormat 仅支持 glb / gltf / obj / 3dtiles，收到 {value!r}")
    return normalized


def _parse_up_axis(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise HandlerError("upAxis 仅支持 Y 或 Z")
    normalized = value.strip().upper()
    if normalized not in UP_AXES:
        raise HandlerError(f"upAxis 仅支持 Y 或 Z，收到 {value!r}")
    return normalized


def _parse_scale(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise HandlerError("scale 必须是 > 0 的有限数值（不接受布尔、字符串或 null）")
    result = float(value)
    if not math.isfinite(result):
        raise HandlerError("scale 必须是有限数值")
    if result <= 0.0:
        raise HandlerError("scale 必须 > 0")
    return result


def _parse_draco(value: Any) -> bool:
    if not isinstance(value, bool):
        raise HandlerError("draco 必须是布尔值 true/false")
    return value


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _valid_bbox(value: Any) -> tuple[float, float, float, float] | None:
    """校验源数据集/包围体 bbox：4 个有限数值、经纬度范围内且 min<=max。"""

    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    numbers: list[float] = []
    for item in value:
        number = _finite(item)
        if number is None:
            return None
        numbers.append(number)
    west, south, east, north = numbers
    if west > east or south > north:
        return None
    if west < -180.0 or east > 180.0 or south < -90.0 or north > 90.0:
        return None
    return (west, south, east, north)


def _valid_center(source: Dataset) -> tuple[float, float, float] | None:
    """读取源数据集中心点；经纬度缺失/非法时返回 ``None``，高度缺省为 ``0.0``。"""

    lng = _finite(source.center_lng)
    lat = _finite(source.center_lat)
    if lng is None or lat is None:
        return None
    if not (-180.0 <= lng <= 180.0 and -90.0 <= lat <= 90.0):
        return None
    alt = _finite(source.center_alt)
    return (lng, lat, 0.0 if alt is None else alt)


def _resolve_geo(
    source: Dataset,
    descriptor: SourceDescriptor,
    *,
    target_format: str,
    copy: bool,
) -> _ResolvedGeo:
    """按算子契约解析输出定位与回写字段（见模块 docstring）。"""

    source_bbox = _valid_bbox(source.bbox)
    source_center = _valid_center(source)
    source_alt = _finite(source.center_alt)

    if target_format == "3dtiles" and copy:
        bounding = descriptor.tileset_bounding
        bbox = _valid_bbox(bounding.bbox) if bounding is not None else None
        if bbox is None:
            bbox = source_bbox
        lng: float | None = None
        lat: float | None = None
        alt: float | None = None
        if bounding is not None:
            b_center_lng = _finite(bounding.center_lng)
            b_center_lat = _finite(bounding.center_lat)
            if (
                b_center_lng is not None
                and b_center_lat is not None
                and -180.0 <= b_center_lng <= 180.0
                and -90.0 <= b_center_lat <= 90.0
            ):
                lng, lat = b_center_lng, b_center_lat
                b_alt = _finite(bounding.center_alt)
                fallback_alt = source_alt if source_alt is not None else 0.0
                alt = b_alt if b_alt is not None else fallback_alt
        if lng is None or lat is None:
            if source_center is not None:
                lng, lat, alt = source_center
            elif bbox is not None:
                lng = (bbox[0] + bbox[2]) / 2.0
                lat = (bbox[1] + bbox[3]) / 2.0
                alt = source_alt if source_alt is not None else 0.0
        return _ResolvedGeo(
            bbox=bbox, center_lng=lng, center_lat=lat, center_alt=alt, location=None
        )

    if target_format == "3dtiles":
        if source_bbox is None:
            bbox = (-0.01, -0.01, 0.01, 0.01)
            lng, lat, alt = 0.0, 0.0, 0.0
        else:
            bbox = source_bbox
            if source_center is not None:
                lng, lat, alt = source_center
            else:
                lng = (bbox[0] + bbox[2]) / 2.0
                lat = (bbox[1] + bbox[3]) / 2.0
                alt = source_alt if source_alt is not None else 0.0
        location = TilesetLocation(bbox=bbox, center_lng=lng, center_lat=lat, center_alt=alt)
        return _ResolvedGeo(
            bbox=bbox, center_lng=lng, center_lat=lat, center_alt=alt, location=location
        )

    bbox = source_bbox
    if source_center is not None:
        lng, lat, alt = source_center
    elif bbox is not None:
        lng = (bbox[0] + bbox[2]) / 2.0
        lat = (bbox[1] + bbox[3]) / 2.0
        alt = source_alt if source_alt is not None else 0.0
    else:
        lng, lat, alt = None, None, None
    return _ResolvedGeo(bbox=bbox, center_lng=lng, center_lat=lat, center_alt=alt, location=None)


def _safe_output_path(root: Path, root_resolved: Path, relative: Any) -> Path:
    """校验内部产物相对路径（固定文件名/包内相对路径）并解析到上传根目录内。"""

    if (
        not isinstance(relative, str)
        or not relative
        or "\\" in relative
        or relative.startswith("/")
    ):
        raise HandlerError(f"内部产物路径非法: {relative!r}")
    pieces = relative.split("/")
    if any(piece in ("", ".", "..") for piece in pieces):
        raise HandlerError(f"内部产物路径非法: {relative!r}")
    pure = PurePosixPath(relative)
    if pure.is_absolute():
        raise HandlerError(f"内部产物路径非法: {relative!r}")
    target = (root / Path(*pure.parts)).resolve()
    if not target.is_relative_to(root_resolved) or target == root_resolved:
        raise HandlerError(f"内部产物路径越界: {relative!r}")
    return target


def _build_meta(
    result: ConversionResult,
    *,
    file_count: int,
    total_bytes: int,
    artifact_key: str,
    source_id: int,
    target_id: int,
) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "kind": "model_3d",
        "generator": "convert_model_3d",
        "modelFormat": result.target_format,
        "sourceDatasetId": source_id,
        "targetDatasetId": target_id,
        "sourceFormat": result.source_format,
        "targetFormat": result.target_format,
        "upAxis": result.up_axis,
        "sourceUpAxis": result.source_up_axis,
        "axisRotated": result.up_axis != result.source_up_axis,
        "scale": result.scale,
        "draco": False,
        "vertexCount": result.vertex_count,
        "triangleCount": result.triangle_count,
        "meshCount": result.mesh_count,
        "primitiveCount": result.primitive_count,
        "materialCount": result.material_count,
        "fileCount": file_count,
        "totalBytes": total_bytes,
        "fileFormats": list(result.file_formats),
        "artifactKey": artifact_key,
    }
    if result.target_format == "3dtiles":
        meta["tilesetKey"] = artifact_key
        meta["tileCount"] = result.tile_count
        meta["packagingMode"] = "package_copy" if result.copy else "single_model"
        if result.asset_version is not None:
            meta["assetVersion"] = result.asset_version
        if result.geometric_error is not None:
            meta["geometricError"] = result.geometric_error
    if result.copy:
        meta["copy"] = True
        if result.model_file_count is not None:
            meta["modelFileCount"] = result.model_file_count
    if result.source_tile_count is not None:
        meta["sourceTileCount"] = result.source_tile_count
    if result.warnings:
        meta["warnings"] = list(result.warnings)
    return meta


class ConvertModel3DHandler(JobHandler):
    """三维模型格式转换算子：读取 ``gis-raw`` 源模型，写出 GLB/GLTF/OBJ/3D Tiles。"""

    job_type = "convert_model_3d"

    def run(self, ctx: JobContext) -> DatasetUpdate:
        params = ctx.job.params_json
        if not isinstance(params, Mapping):
            raise HandlerError("convert_model_3d 的 params_json 必须是 JSON 对象")

        target_kind = resolve_asset_kind(ctx.dataset)
        if target_kind != "model_3d":
            current = ctx.dataset.category or ctx.dataset.data_type
            raise HandlerError(
                f"convert_model_3d 的目标数据集必须为 model_3d 类别，当前为 {current!r}"
            )

        source_id = _positive_int(params, "sourceDatasetId")
        target_id = _positive_int(params, "targetDatasetId")
        if target_id != ctx.dataset.id or target_id != ctx.job.dataset_id:
            raise HandlerError(
                "targetDatasetId 必须与任务关联的派生目标数据集一致："
                f"params={target_id}, dataset={ctx.dataset.id}, job={ctx.job.dataset_id}"
            )
        target_format = (
            _parse_target_format(params["targetFormat"]) if "targetFormat" in params else "glb"
        )
        up_axis = _parse_up_axis(params.get("upAxis"))
        scale = _parse_scale(params["scale"]) if "scale" in params else 1.0
        draco = _parse_draco(params["draco"]) if "draco" in params else False
        if draco:
            raise HandlerError(
                "draco=true 不受支持：当前运行环境未提供 Draco 压缩编码器（无 Draco 工具/绑定），"
                "无法生成 KHR_draco_mesh_compression；请使用 draco=false"
            )

        getter = getattr(ctx.repository, "get_dataset", None)
        if not callable(getter):
            raise HandlerError("当前 Repository 不支持 get_dataset，无法读取源模型数据集")
        try:
            source = getter(source_id)
        except Exception as exc:
            raise HandlerError(f"读取源模型数据集 sourceDatasetId={source_id} 失败: {exc}") from exc
        if source is None:
            raise HandlerError(f"源模型数据集 sourceDatasetId={source_id} 不存在")
        source_kind = resolve_asset_kind(source)
        if source_kind != "model_3d":
            raise HandlerError(
                f"sourceDatasetId={source_id} 必须为 model_3d 类别，当前为 {source_kind!r}"
            )
        raw_key = source.raw_key
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise HandlerError(
                f"源模型数据集 sourceDatasetId={source_id} 缺少 raw_key，无法读取原始模型"
            )
        try:
            suffix = safe_suffix_from_key(raw_key)
        except ValueError as exc:
            raise HandlerError(f"源模型 raw_key 非法: {exc}") from exc
        if suffix not in MODEL_SOURCE_SUFFIXES:
            raise HandlerError(
                "convert_model_3d 仅支持 .glb/.gltf/.obj/.zip 源模型，"
                f"收到 {suffix or '<无扩展名>'}"
            )

        ctx.check_cancelled()
        ctx.report_progress(5)

        destination = ctx.input_dir / f"source{suffix}"
        try:
            downloaded = ctx.storage.download_raw(raw_key, destination)
        except Exception as exc:
            if isinstance(exc, HandlerError):
                raise
            raise HandlerError(f"从 gis-raw 下载源模型失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(15)
        source_path = Path(downloaded)
        if not source_path.is_file():
            raise HandlerError(f"下载源模型后未找到本地文件: {source_path.name}")

        extract_root: Path | None = None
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
                raise HandlerError(f"源模型 ZIP 安全解包失败: {exc}") from exc
            ctx.check_cancelled()
            if extraction.file_count == 0:
                raise HandlerError("源模型 ZIP 归档为空，未找到任何文件")
        ctx.report_progress(25)

        try:
            descriptor = inspect_source(source_path, suffix, extract_root=extract_root)
        except HandlerError:
            raise
        except ModelConvertError as exc:
            raise HandlerError(f"检查源模型失败: {exc}") from exc
        except Exception as exc:
            raise HandlerError(f"检查源模型失败: {type(exc).__name__}: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(30)

        copy_package = should_copy_package(
            descriptor, target_format=target_format, up_axis=up_axis, scale=scale
        )
        geo = _resolve_geo(source, descriptor, target_format=target_format, copy=copy_package)
        if target_format == "3dtiles" and not copy_package and geo.location is None:
            raise HandlerError("生成单模型 3D Tiles 缺少定位信息")

        try:
            result = build_outputs(
                descriptor,
                target_format=target_format,
                up_axis=up_axis,
                scale=scale,
                location=geo.location,
                cancel_check=ctx.check_cancelled,
                progress=ctx.report_progress,
            )
        except ModelConvertError as exc:
            raise HandlerError(f"模型转换失败: {exc}") from exc
        except HandlerError:
            raise
        except Exception as exc:
            raise HandlerError(f"模型转换失败: {type(exc).__name__}: {exc}") from exc
        ctx.check_cancelled()

        upload_root = ctx.output_dir / "convert"
        if upload_root.exists():
            shutil.rmtree(upload_root)
        upload_root.mkdir(parents=True, exist_ok=True)
        root_resolved = upload_root.resolve()
        prefix = build_model_prefix(target_id)
        artifact_key = f"{prefix}/{result.entry_file}"
        try:
            for relative, data in result.files.items():
                target_path = _safe_output_path(upload_root, root_resolved, relative)
                target_path.parent.mkdir(parents=True, exist_ok=True)
                target_path.write_bytes(data)
        except HandlerError:
            raise
        except OSError as exc:
            raise HandlerError(f"写入模型转换产物失败: {exc}") from exc
        ctx.check_cancelled()
        ctx.report_progress(70)

        def upload_progress(done: int, total: int) -> None:
            if total <= 0:
                return
            ctx.report_progress(min(95, 75 + int(done * 20 / total)))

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
            raise HandlerError(f"模型转换产物上传被取消: {exc}") from exc
        except Exception as exc:
            if isinstance(exc, HandlerError):
                raise
            raise HandlerError(f"上传模型转换产物到 gis-models 失败: {exc}") from exc
        ctx.check_cancelled()

        uploaded_keys = set(upload.uploaded_keys)
        expected_keys = {f"{prefix}/{relative}" for relative in result.files}
        if (
            upload.bucket != bucket
            or upload.prefix != prefix
            or upload.file_count != len(result.files)
            or artifact_key not in uploaded_keys
            or not expected_keys.issubset(uploaded_keys)
        ):
            raise HandlerError(
                "gis-models 上传结果校验失败："
                f"bucket={upload.bucket!r}, prefix={upload.prefix!r}, "
                f"files={upload.file_count}/{len(result.files)}, "
                f"entry={artifact_key in uploaded_keys}"
            )
        ctx.report_progress(96)

        meta = _build_meta(
            result,
            file_count=upload.file_count,
            total_bytes=upload.total_bytes,
            artifact_key=artifact_key,
            source_id=source_id,
            target_id=target_id,
        )
        _LOGGER.info(
            "convert_model_3d.completed",
            source_dataset_id=source_id,
            target_dataset_id=target_id,
            source_format=result.source_format,
            target_format=result.target_format,
            up_axis=result.up_axis,
            scale=result.scale,
            vertex_count=result.vertex_count,
            triangle_count=result.triangle_count,
            file_count=upload.file_count,
            total_bytes=upload.total_bytes,
        )
        return DatasetUpdate(
            status="ready",
            artifact_key=artifact_key,
            bbox=geo.bbox,
            center_lng=geo.center_lng,
            center_lat=geo.center_lat,
            center_alt=geo.center_alt,
            meta_json=meta,
        )


__all__ = ["ConvertModel3DHandler"]
