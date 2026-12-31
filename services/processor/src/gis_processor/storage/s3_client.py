"""标准 S3/RustFS 封装、对象 Key 安全校验与目录安全批量上传。

本模块只接受**相对对象 Key**：绝不接受 ``http(s)://`` URL、``/vsicurl/`` 等 GDAL
虚拟路径，也不把 Key 直接交给 GDAL。文件总是先下载到任务临时目录，再以本地路径
传给 GDAL 子进程。

桶职责（与 ``gis-console-server`` / ``gis-map-server`` 对齐）：

- ``gis-raw``：只读原始上传；
- ``gis-cog``：读写影像 COG（``cog/{dataset_id}.tif``）；
- ``gis-terrain``：读写地形瓦片目录（``terrain/{dataset_id}/...``）；
- ``gis-models``：读写 3D Tiles 目录（``models/{dataset_id}/tileset.json`` 及切片）；
- ``gis-styles``：本服务无权访问，任何方法都不会读写该桶。
"""

from __future__ import annotations

import os
import re
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from gis_processor.config import Settings
from gis_processor.logging_setup import get_logger

_LOGGER = get_logger(__name__)

_MAX_KEY_LENGTH = 1024
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_VSI_PREFIX_RE = re.compile(r"^vsi[a-z0-9_]*/", re.IGNORECASE)
_SAFE_SUFFIX_RE = re.compile(r"^\.[a-z0-9]{1,10}$")
_GZIP_MAGIC = b"\x1f\x8b"

# 目录批量上传的 MIME 推断表（与 gis-map-server 的响应 MIME 契约一致）。
CONTENT_TYPES: dict[str, str] = {
    ".json": "application/json",
    ".geojson": "application/geo+json",
    ".terrain": "application/vnd.quantized-mesh",
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".obj": "model/obj",
    ".mtl": "model/mtl",
    ".fbx": "application/octet-stream",
    ".stl": "model/stl",
    ".ply": "application/octet-stream",
    ".f32": "application/octet-stream",
    ".nc": "application/x-netcdf",
    ".nc4": "application/x-netcdf",
    ".gfc": "text/plain; charset=utf-8",
    ".shc": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".b3dm": "application/octet-stream",
    ".i3dm": "application/octet-stream",
    ".pnts": "application/octet-stream",
    ".cmpt": "application/octet-stream",
    ".bin": "application/octet-stream",
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ktx2": "image/ktx2",
    ".txt": "text/plain; charset=utf-8",
    ".xml": "application/xml",
}
_DEFAULT_CONTENT_TYPE = "application/octet-stream"


class StorageError(RuntimeError):
    """对象存储访问失败或对象不符合契约。"""


class UploadCanceledError(StorageError):
    """目录批量上传被取消（任务取消或优雅停机）。"""


@dataclass(frozen=True, slots=True)
class DirectoryUploadResult:
    """一次目录批量上传的结果摘要。"""

    bucket: str
    prefix: str
    file_count: int
    total_bytes: int
    uploaded_keys: tuple[str, ...]


def guess_content_type(filename: str) -> str:
    """按扩展名推断上传对象的 ``Content-Type``；未知类型回退为二进制流。"""

    suffix = PurePosixPath(str(filename)).suffix.lower()
    return CONTENT_TYPES.get(suffix, _DEFAULT_CONTENT_TYPE)


def invalid_object_key_reason(key: Any) -> str | None:
    """返回 Key 非法原因；合法时返回 ``None``。

    合法的业务对象 Key 形如 ``raw/<uuid>.zip``、``cog/88.tif`` 或
    ``models/88/tileset.json``。以下内容一律拒绝：非字符串、空串、首尾空白、
    控制字符、前导 ``/``、反斜杠、``..``、空路径段、``.`` 段、URL Scheme 与
    ``vsi.../`` 虚拟路径前缀。
    """

    if not isinstance(key, str):
        return "Key 必须是字符串"
    if not key:
        return "Key 不能为空"
    if len(key) > _MAX_KEY_LENGTH:
        return f"Key 长度不能超过 {_MAX_KEY_LENGTH}"
    if key != key.strip():
        return "Key 不能包含首尾空白"
    if _CONTROL_CHARS_RE.search(key):
        return "Key 不能包含控制字符"
    if "\\" in key:
        return "Key 不能包含反斜杠"
    if key.startswith("/"):
        return "Key 不能以 / 开头（禁止绝对路径与 GDAL 虚拟路径）"
    if len(key) >= 2 and key[1] == ":" and key[0].isalpha():
        return "Key 不能包含 Windows 盘符（禁止绝对路径）"
    if ".." in key:
        return "Key 不能包含 ..（路径穿越）"
    if _SCHEME_RE.match(key):
        return "Key 不能包含 URL Scheme"
    if _VSI_PREFIX_RE.match(key):
        return "Key 不能使用 GDAL /vsi 虚拟路径"
    parts = key.split("/")
    if any(part in ("", ".") for part in parts):
        return "Key 不能包含空路径段或 . 段"
    return None


def validate_object_key(key: Any) -> str:
    """校验并返回相对对象 Key，非法时抛出 ``ValueError``。"""

    reason = invalid_object_key_reason(key)
    if reason is not None:
        raise ValueError(f"非法对象 Key: {reason}")
    return key


def safe_suffix_from_key(key: str) -> str:
    """从合法 Key 末尾提取受控的小写扩展名；无安全扩展名时返回空串。"""

    validate_object_key(key)
    suffix = PurePosixPath(key).suffix.lower()
    if _SAFE_SUFFIX_RE.fullmatch(suffix):
        return suffix
    return ""


def build_cog_key(dataset_id: int) -> str:
    """按契约生成成品 COG 的 Key：``cog/{dataset_id}.tif``。"""

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise ValueError("dataset_id 必须是正整数")
    return f"cog/{dataset_id}.tif"


def build_imagery_tiles_prefix(dataset_id: int) -> str:
    """按契约生成影像 XYZ 瓦片目录前缀：``tiles/{dataset_id}``（不带尾部斜杠）。"""

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise ValueError("dataset_id 必须是正整数")
    return f"tiles/{dataset_id}"


def build_terrain_prefix(dataset_id: int) -> str:
    """按契约生成地形瓦片目录前缀：``terrain/{dataset_id}``（不带尾部斜杠）。"""

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise ValueError("dataset_id 必须是正整数")
    return f"terrain/{dataset_id}"


def build_model_prefix(dataset_id: int) -> str:
    """按契约生成 3D Tiles 目录前缀：``models/{dataset_id}``（不带尾部斜杠）。"""

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise ValueError("dataset_id 必须是正整数")
    return f"models/{dataset_id}"


def build_model_tileset_key(dataset_id: int) -> str:
    """按契约生成 3D Tiles 入口 Key：``models/{dataset_id}/tileset.json``。"""

    return f"{build_model_prefix(dataset_id)}/tileset.json"


def build_three_prefix(dataset_id: int) -> str:
    """Three.js 单体模型产物前缀：``three/{dataset_id}``（不带尾部斜杠）。"""

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise ValueError("dataset_id 必须是正整数")
    return f"three/{dataset_id}"


def build_gravity_prefix(dataset_id: int) -> str:
    """重力场产物前缀：``gravity/{dataset_id}``（不带尾部斜杠）。"""

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise ValueError("dataset_id 必须是正整数")
    return f"gravity/{dataset_id}"


def build_geology_prefix(dataset_id: int) -> str:
    """钻孔地质模型产物前缀：``geology/{dataset_id}``（不带尾部斜杠）。"""

    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise ValueError("dataset_id 必须是正整数")
    return f"geology/{dataset_id}"


def validate_cog_key(key: str, dataset_id: int) -> str:
    """校验成品 Key 与数据集 ID 精确匹配 ``cog/{dataset_id}.tif``。"""

    validate_object_key(key)
    expected = build_cog_key(dataset_id)
    if key != expected:
        raise ValueError(f"COG Key 必须为 {expected!r}，收到 {key!r}")
    return key


def _validate_prefix(prefix: Any) -> str:
    """校验并规范化目录前缀（允许单个尾部斜杠，但禁止前导斜杠与穿越）。"""

    if not isinstance(prefix, str):
        raise ValueError("目录前缀必须是字符串")
    normalized = prefix.rstrip("/")
    if not normalized:
        raise ValueError("目录前缀不能为空")
    validate_object_key(normalized)
    return normalized


def _is_gzip_file(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(2) == _GZIP_MAGIC
    except OSError:
        return False


class S3Storage:
    """面向 ``gis-raw`` / ``gis-cog`` / ``gis-terrain`` / ``gis-models`` 的 S3 封装。

    只使用标准 S3 API；通过 ``s3_endpoint_url``、``s3_path_style`` 等环境变量
    在 RustFS、Ceph RGW、OSS 与 AWS S3 之间切换。实例可在多线程中共享。
    ``gis-styles`` 不在任何读写路径中。
    """

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self._settings = settings
        self._raw_bucket = settings.s3_raw_bucket
        self._cog_bucket = settings.s3_cog_bucket
        self._terrain_bucket = settings.s3_terrain_bucket
        self._models_bucket = settings.s3_models_bucket
        self._gravity_bucket = settings.s3_gravity_bucket
        self._closed = False
        self._close_lock = threading.Lock()
        if client is not None:
            self._client = client
            return
        addressing_style = "path" if settings.s3_path_style else "virtual"
        config = Config(
            signature_version="s3v4",
            s3={"addressing_style": addressing_style},
            connect_timeout=settings.s3_connect_timeout_seconds,
            read_timeout=settings.s3_read_timeout_seconds,
            retries={"max_attempts": settings.s3_max_attempts, "mode": "standard"},
            max_pool_connections=max(10, settings.worker_concurrency * 2),
        )
        self._client = boto3.session.Session().client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
            config=config,
        )

    @property
    def raw_bucket(self) -> str:
        """原始上传文件所在桶（只读）。"""

        return self._raw_bucket

    @property
    def cog_bucket(self) -> str:
        """成品 COG 所在桶（读写）。"""

        return self._cog_bucket

    @property
    def terrain_bucket(self) -> str:
        """地形瓦片所在桶（读写）。"""

        return self._terrain_bucket

    @property
    def models_bucket(self) -> str:
        """3D Tiles 所在桶（读写）。"""

        return self._models_bucket

    @property
    def gravity_bucket(self) -> str:
        """重力场/时变场产物所在桶（默认 ``gis-cog``，读写）。"""

        return self._gravity_bucket

    def _managed_buckets(self) -> tuple[str, ...]:
        """本服务负责确保存在的桶（不包含 ``gis-styles``；重力桶默认与 COG 相同）。"""

        ordered = (
            self._raw_bucket,
            self._cog_bucket,
            self._terrain_bucket,
            self._models_bucket,
            self._gravity_bucket,
        )
        return tuple(dict.fromkeys(ordered))

    def _writable_buckets(self) -> frozenset[str]:
        return frozenset(
            {self._cog_bucket, self._terrain_bucket, self._models_bucket, self._gravity_bucket}
        )

    def _bucket_exists(self, bucket: str) -> bool:
        try:
            self._client.head_bucket(Bucket=bucket)
            return True
        except ClientError as exc:
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if status == 404 or code in {"404", "NoSuchBucket", "NotFound"}:
                return False
            raise StorageError(self._describe_client_error("检查桶", bucket, exc)) from exc
        except BotoCoreError as exc:
            raise StorageError(f"检查桶 {bucket} 失败: {exc}") from exc

    def _create_bucket(self, bucket: str) -> None:
        kwargs: dict[str, Any] = {"Bucket": bucket}
        if self._settings.s3_region and self._settings.s3_region != "us-east-1":
            kwargs["CreateBucketConfiguration"] = {"LocationConstraint": self._settings.s3_region}
        try:
            self._client.create_bucket(**kwargs)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                return
            raise StorageError(self._describe_client_error("创建桶", bucket, exc)) from exc
        except BotoCoreError as exc:
            raise StorageError(f"创建桶 {bucket} 失败: {exc}") from exc

    def ensure_buckets(self) -> None:
        """确保 ``gis-raw`` / ``gis-cog`` / ``gis-terrain`` / ``gis-models`` 存在。

        刻意不检查或创建 ``gis-styles``：本服务对 Mapnik 样式桶无任何权限。
        """

        for bucket in self._managed_buckets():
            if not self._bucket_exists(bucket):
                self._create_bucket(bucket)
                _LOGGER.info("storage.bucket_created", bucket=bucket)

    def _download_object(
        self,
        bucket: str,
        key: str,
        destination: Path | str,
        *,
        label: str,
    ) -> Path:
        safe_key = validate_object_key(key)
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._client.download_file(bucket, safe_key, str(target))
        except ClientError as exc:
            raise StorageError(self._describe_client_error(f"下载{label}", safe_key, exc)) from exc
        except (BotoCoreError, OSError) as exc:
            raise StorageError(f"下载{label} {safe_key!r} 失败: {exc}") from exc
        if not target.is_file():
            raise StorageError(f"下载{label} {safe_key!r} 后未找到本地文件")
        _LOGGER.info(
            "storage.object_downloaded",
            bucket=bucket,
            key=safe_key,
            label=label,
            bytes=target.stat().st_size,
        )
        return target

    def download_raw(self, key: str, destination: Path | str) -> Path:
        """把 ``gis-raw`` 中的合法 Key 下载到任务临时目录。

        Key 先通过 :func:`validate_object_key` 校验，且只作为 S3 SDK 参数使用，
        不会拼接进任何 GDAL 命令或本地路径。
        """

        safe_key = validate_object_key(key)
        return self._download_object(self._raw_bucket, safe_key, destination, label="原始对象")

    def download_cog(self, key: str, destination: Path | str) -> Path:
        """把 ``gis-cog`` 中的合法 Key 下载到任务临时目录（用于裁剪已有 COG）。"""

        safe_key = validate_object_key(key)
        if not safe_key.startswith("cog/"):
            raise ValueError("COG Key 必须位于 cog/ 前缀下")
        return self._download_object(self._cog_bucket, safe_key, destination, label="COG 对象")

    def _validate_read_bucket(self, bucket: str) -> str:
        """只允许读取 gis-raw 与受管产物桶，绝不访问 gis-styles 或任意桶。"""

        if bucket != self._raw_bucket and bucket not in self._writable_buckets():
            raise StorageError(f"不允许读取桶 {bucket!r}（仅允许 gis-raw 与受管产物桶）")
        return bucket

    def download_object(
        self,
        bucket: str,
        key: str,
        destination: Path | str,
        *,
        label: str = "对象",
    ) -> Path:
        """从受管桶下载单个合法对象（供工具箱 dataset 输入回退制品时使用）。"""

        self._validate_read_bucket(bucket)
        safe_key = validate_object_key(key)
        return self._download_object(bucket, safe_key, destination, label=label)

    def download_prefix(
        self,
        bucket: str,
        prefix: str,
        destination_dir: Path | str,
        *,
        label: str = "对象目录",
        max_files: int = 100_000,
    ) -> list[Path]:
        """把受管桶内某前缀下的全部普通对象下载到本地目录（保持相对路径）。

        用于工具箱 ``inputMode=dataset`` 读取 3D Tiles/瓦片目录等制品；前缀与每个
        相对 Key 都经 :func:`validate_object_key` 校验，拒绝越界相对路径。
        """

        self._validate_read_bucket(bucket)
        safe_prefix = validate_object_key(prefix.strip().rstrip("/"))
        if isinstance(max_files, bool) or not isinstance(max_files, int) or max_files < 1:
            raise ValueError("max_files 必须是正整数")
        dest_root = Path(destination_dir)
        dest_root.mkdir(parents=True, exist_ok=True)
        dest_root_resolved = dest_root.resolve()
        paginator = self._client.get_paginator("list_objects_v2")
        downloaded: list[Path] = []
        try:
            pages = paginator.paginate(Bucket=bucket, Prefix=f"{safe_prefix}/")
            for page in pages:
                for item in page.get("Contents", []) or []:
                    key = str(item.get("Key") or "")
                    if not key or key.endswith("/"):
                        continue
                    if not key.startswith(f"{safe_prefix}/"):
                        continue
                    relative = key[len(safe_prefix) + 1 :]
                    if not relative:
                        continue
                    try:
                        validate_object_key(relative)
                    except ValueError as exc:
                        raise StorageError(f"对象相对路径非法: {relative!r}") from exc
                    target = (dest_root / relative).resolve()
                    if not target.is_relative_to(dest_root_resolved):
                        raise StorageError(f"对象 Key 越出下载目录根: {key!r}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    self._download_object(bucket, key, target, label=label)
                    downloaded.append(target)
                    if len(downloaded) > max_files:
                        raise StorageError(f"前缀 {safe_prefix!r} 下对象数量超过上限 {max_files}")
        except StorageError:
            raise
        except ClientError as exc:
            raise StorageError(
                self._describe_client_error("列举对象前缀", f"{bucket}/{safe_prefix}", exc)
            ) from exc
        except BotoCoreError as exc:
            raise StorageError(f"列举对象前缀 {safe_prefix!r} 失败: {exc}") from exc
        if not downloaded:
            raise StorageError(f"桶 {bucket!r} 的前缀 {safe_prefix!r} 下没有可下载对象")
        downloaded.sort(key=lambda path: path.as_posix())
        return downloaded

    def upload_cog(
        self,
        key: str,
        source: Path | str,
        *,
        dataset_id: int,
    ) -> str:
        """上传成品 COG 至 ``gis-cog``；Key 必须精确为 ``cog/{dataset_id}.tif``。"""

        safe_key = validate_cog_key(key, dataset_id)
        file_path = Path(source)
        if not file_path.is_file():
            raise StorageError(f"待上传的 COG 文件不存在: {file_path.name}")
        try:
            self._client.upload_file(
                str(file_path),
                self._cog_bucket,
                safe_key,
                ExtraArgs={"ContentType": "image/tiff"},
            )
        except ClientError as exc:
            raise StorageError(self._describe_client_error("上传 COG", safe_key, exc)) from exc
        except (BotoCoreError, OSError) as exc:
            raise StorageError(f"上传 COG {safe_key!r} 失败: {exc}") from exc
        _LOGGER.info(
            "storage.cog_uploaded",
            bucket=self._cog_bucket,
            key=safe_key,
            bytes=file_path.stat().st_size,
        )
        return safe_key

    def _collect_directory_files(self, local_dir: Path | str) -> list[tuple[Path, str, int]]:
        """收集目录内普通文件并校验符号链接/路径穿越；返回 (路径, 相对 POSIX 路径, 大小)。"""

        root = Path(local_dir)
        if not root.exists() or not root.is_dir():
            raise StorageError(f"待上传目录不存在或不是目录: {root.name or root}")
        root_resolved = root.resolve()
        files: list[tuple[Path, str, int]] = []
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            current = Path(dirpath)
            if current.is_symlink():
                raise StorageError(f"待上传目录内不允许符号链接目录: {current.name}")
            for dirname in dirnames:
                child_dir = current / dirname
                if child_dir.is_symlink():
                    raise StorageError(f"待上传目录内不允许符号链接目录: {dirname}")
            for filename in filenames:
                file_path = current / filename
                if file_path.is_symlink():
                    raise StorageError(f"待上传目录内不允许符号链接文件: {filename}")
                if not file_path.is_file():
                    raise StorageError(f"待上传目录内仅允许普通文件: {filename}")
                resolved = file_path.resolve()
                if not resolved.is_relative_to(root_resolved):
                    raise StorageError(f"待上传文件路径越出目录根: {filename}")
                relative = file_path.relative_to(root).as_posix()
                try:
                    validate_object_key(relative)
                except ValueError as exc:
                    raise StorageError(f"待上传文件相对路径非法: {exc}") from exc
                files.append((file_path, relative, file_path.stat().st_size))
        if not files:
            raise StorageError("待上传目录为空，没有任何可上传文件")
        files.sort(key=lambda item: item[1])
        return files

    def upload_directory(
        self,
        bucket: str,
        prefix: str,
        local_dir: Path | str,
        *,
        progress_callback: Callable[[int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        max_concurrency: int | None = None,
    ) -> DirectoryUploadResult:
        """把本地目录安全批量上传到指定桶的 ``prefix/`` 下。

        - ``bucket`` 仅允许 ``gis-cog`` / ``gis-terrain`` / ``gis-models``；拒绝 ``gis-raw``；
        - ``prefix`` 与每个对象 Key 都经严格相对 Key 校验（无前导 ``/``、无 ``..``、
          无反斜杠、无 URL Scheme、无 ``/vsi*``）；
        - 拒绝符号链接文件/目录，并确认解析后的真实路径仍在目录根内；
        - 按扩展名设置 ``Content-Type``；对 gzip 魔数的 ``.terrain`` 额外设置
          ``Content-Encoding: gzip``；
        - ``progress_callback(completed_files, total_files)`` 按完成数单调调用（含 0 起始）；
        - ``cancel_check()`` 返回 True 时抛出 :class:`UploadCanceledError`，取消未开始的任务。
        """

        if bucket not in self._writable_buckets():
            raise ValueError(f"不允许向桶 {bucket!r} 写入（仅允许写入 COG/terrain/models 桶）")
        normalized_prefix = _validate_prefix(prefix)
        files = self._collect_directory_files(local_dir)
        total = len(files)
        total_bytes = sum(size for _, _, size in files)
        concurrency = (
            self._settings.s3_upload_concurrency if max_concurrency is None else max_concurrency
        )
        if isinstance(concurrency, bool) or not isinstance(concurrency, int) or concurrency < 1:
            raise ValueError("max_concurrency 必须是正整数")

        def check_cancel() -> None:
            if cancel_check is not None and cancel_check():
                raise UploadCanceledError("目录批量上传已取消")

        check_cancel()
        if progress_callback is not None:
            progress_callback(0, total)

        completed = 0
        progress_lock = threading.Lock()

        def upload_one(item: tuple[Path, str, int]) -> str:
            nonlocal completed
            file_path, relative, _ = item
            check_cancel()
            key = f"{normalized_prefix}/{relative}"
            validate_object_key(key)
            extra_args: dict[str, str] = {"ContentType": guess_content_type(relative)}
            if relative.lower().endswith(".terrain") and _is_gzip_file(file_path):
                extra_args["ContentEncoding"] = "gzip"
            try:
                self._client.upload_file(str(file_path), bucket, key, ExtraArgs=extra_args)
            except ClientError as exc:
                raise StorageError(self._describe_client_error("上传目录对象", key, exc)) from exc
            except (BotoCoreError, OSError) as exc:
                raise StorageError(f"上传目录对象 {key!r} 失败: {exc}") from exc
            with progress_lock:
                completed += 1
                done = completed
                if progress_callback is not None:
                    progress_callback(done, total)
            return key

        uploaded_keys: list[str] = []
        executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="gis-s3-upload")
        try:
            futures = [executor.submit(upload_one, item) for item in files]
            try:
                for future in as_completed(futures):
                    uploaded_keys.append(future.result())
            except BaseException:
                for future in futures:
                    future.cancel()
                raise
        finally:
            executor.shutdown(wait=True, cancel_futures=True)

        _LOGGER.info(
            "storage.directory_uploaded",
            bucket=bucket,
            prefix=normalized_prefix,
            files=total,
            bytes=total_bytes,
        )
        return DirectoryUploadResult(
            bucket=bucket,
            prefix=normalized_prefix,
            file_count=total,
            total_bytes=total_bytes,
            uploaded_keys=tuple(sorted(uploaded_keys)),
        )

    def bucket_health(self) -> None:
        """就绪检查：确认本服务负责的 4 个桶均可访问。"""

        for bucket in self._managed_buckets():
            if not self._bucket_exists(bucket):
                raise StorageError(f"桶 {bucket} 不存在")

    def close(self) -> None:
        """关闭底层 HTTP 连接池，重复调用安全。"""

        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        close = getattr(self._client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # pragma: no cover - 关闭阶段不应抛出
                _LOGGER.debug("storage.close_failed", exc_info=True)

    def __enter__(self) -> S3Storage:
        """支持 ``with S3Storage(settings) as storage:`` 自动关闭连接池。"""

        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _describe_client_error(self, action: str, target: str, exc: ClientError) -> str:
        error = exc.response.get("Error", {}) if isinstance(exc.response, dict) else {}
        code = error.get("Code", "Unknown") if isinstance(error, dict) else "Unknown"
        message = error.get("Message", "") if isinstance(error, dict) else ""
        # 只输出错误码与简短消息，绝不回显访问密钥或签名。
        suffix = f": {str(message)[:200]}" if message else ""
        return f"{action} {target!r} 失败（{code}）{suffix}"
