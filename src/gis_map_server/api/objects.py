"""只读地形/3D Tiles 对象分发辅助：路径校验、MIME 映射与流式响应。

所有资源只来自配置固定的 ``gis-terrain`` / ``gis-models`` 只读桶；请求路径从不用于
选择桶名。响应以流式方式转发（大 ``.b3dm`` / ``.glb`` 不整包缓冲到内存），并在生成器
结束或异常时关闭底层 S3 响应流。
"""

from __future__ import annotations

import posixpath
from collections.abc import Iterator
from io import BytesIO
from typing import Any

from fastapi import Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response, StreamingResponse

from gis_map_server.errors import (
    BadRequestError,
    NotFoundError,
    UpstreamServiceError,
)
from gis_map_server.storage.s3_client import (
    StorageError,
    StorageInvalidKeyError,
    StorageObjectNotFoundError,
    StorageUnavailableError,
    StoredObject,
    validate_relative_object_key,
)

__all__ = [
    "mime_type_for_3d_tiles",
    "mime_type_for_terrain",
    "open_readonly_object",
    "reject_encoded_object_path",
    "stream_object_response",
    "validate_artifact_prefix",
    "validate_object_subpath",
]

_GZIP_MAGIC = b"\x1f\x8b"
_STREAM_CHUNK_SIZE = 64 * 1024

_TERRAIN_MIME_TYPES: dict[str, str] = {
    ".json": "application/json; charset=utf-8",
    ".terrain": "application/vnd.quantized-mesh",
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".bin": "application/octet-stream",
}

_TILES_3D_MIME_TYPES: dict[str, str] = {
    ".json": "application/json; charset=utf-8",
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".b3dm": "application/octet-stream",
    ".i3dm": "application/octet-stream",
    ".pnts": "application/octet-stream",
    ".cmpt": "application/octet-stream",
    ".bin": "application/octet-stream",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ktx2": "image/ktx2",
}


def validate_object_subpath(path: str) -> str:
    """校验已解码的请求子路径是安全相对 Key，并原样返回。

    拒绝空路径、前导 ``/``、``..``、反斜杠、控制字符/NUL、空段/``.`` 段以及任何残留的
    ``%``（阻断 URL 编码/二次编码穿越）。
    """

    if not isinstance(path, str) or not path:
        raise BadRequestError("对象路径不能为空", locator="path")
    if "%" in path:
        raise BadRequestError("对象路径不允许 URL 编码字符", locator="path")
    if path.startswith("/"):
        raise BadRequestError("对象路径必须是相对路径", locator="path")
    if ".." in path:
        raise BadRequestError("对象路径禁止包含 ..", locator="path")
    if "\\" in path:
        raise BadRequestError("对象路径禁止反斜杠", locator="path")
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        raise BadRequestError("对象路径禁止控制字符", locator="path")
    if any(segment in ("", ".") for segment in path.split("/")):
        raise BadRequestError("对象路径包含空段或 . 路径段", locator="path")
    try:
        validate_relative_object_key(path)
    except StorageInvalidKeyError as exc:
        raise BadRequestError("对象路径非法", locator="path") from exc
    return path


def reject_encoded_object_path(request: Request, marker: str) -> None:
    """检查原始请求路径在路由前缀之后不含任何 ``%`` 编码，拒绝编码穿越。

    Starlette/ASGI 已对 path 参数解码一次；这里额外检查 ``raw_path``，因此 ``%2e%2e``、
    ``%2f``、``%5c`` 以及 ``%252e%252e`` 二次编码都无法通过。``marker`` 例如
    ``"/terrain/"`` 或 ``"/3dtiles/"``。
    """

    raw_path = request.scope.get("raw_path")
    if not raw_path:
        return
    raw_text = raw_path.decode("latin-1") if isinstance(raw_path, bytes) else str(raw_path)
    raw_text = raw_text.split("?", 1)[0]
    index = raw_text.lower().find(marker.lower())
    if index < 0:
        return
    remainder = raw_text[index + len(marker) :]
    if "%" in remainder:
        raise BadRequestError("对象路径不允许 URL 编码字符", locator="path")


def validate_artifact_prefix(raw_key: str | None) -> str | None:
    """校验数据库 ``artifact_key`` 可作为安全桶内相对前缀，非法时返回 None。

    允许末尾带 ``/``（规范化为无尾斜杠前缀）；拒绝 ``..``、前导 ``/``、反斜杠、控制字符、
    空段、``/vsi`` 与 URL 编码字符。返回 None 的路由按不可用资源处理为 404。
    """

    if not isinstance(raw_key, str):
        return None
    if not raw_key or raw_key != raw_key.strip() or "%" in raw_key:
        return None
    stripped = raw_key.rstrip("/")
    if not stripped:
        return None
    try:
        return validate_relative_object_key(stripped)
    except StorageInvalidKeyError:
        return None


def _suffix(path: str) -> str:
    """返回小写扩展名（含点），无扩展名时返回空串。"""

    return posixpath.splitext(path.lower())[1]


def mime_type_for_terrain(path: str, stored: StoredObject) -> str:
    """按扩展名返回地形资源 MIME；未知扩展名优先保留对象存储 Content-Type。"""

    known = _TERRAIN_MIME_TYPES.get(_suffix(path))
    if known is not None:
        return known
    if stored.content_type and stored.content_type.strip():
        return stored.content_type.strip()
    return "application/octet-stream"


def mime_type_for_3d_tiles(path: str, stored: StoredObject) -> str:
    """按 3D Tiles 资源扩展名返回 MIME；未知扩展名回退对象元数据或 octet-stream。"""

    known = _TILES_3D_MIME_TYPES.get(_suffix(path))
    if known is not None:
        return known
    if stored.content_type and stored.content_type.strip():
        return stored.content_type.strip()
    return "application/octet-stream"


async def open_readonly_object(storage: Any, bucket: str, key: str) -> StoredObject:
    """在工作线程打开固定只读桶中的对象，并把存储异常映射为应用异常。"""

    if storage is None:
        raise UpstreamServiceError("对象存储不可用")
    try:
        return await run_in_threadpool(storage.open_object, bucket, key)
    except StorageInvalidKeyError as exc:
        raise BadRequestError("对象 Key 非法", locator="path") from exc
    except StorageObjectNotFoundError as exc:
        raise NotFoundError("对象不存在") from exc
    except (StorageUnavailableError, StorageError, OSError, TimeoutError) as exc:
        raise UpstreamServiceError("对象存储暂时不可用") from exc


def _ensure_readable(stored: StoredObject) -> None:
    """把内存 bytes 响应体适配为可读流，并确认响应体具备 ``read`` 方法。"""

    if isinstance(stored.body, (bytes, bytearray, memoryview)):
        stored.body = BytesIO(bytes(stored.body))
    if not callable(getattr(stored.body, "read", None)):
        raise UpstreamServiceError("对象存储响应体不可读取")


def _iter_stored(
    stored: StoredObject, *, prefix: bytes = b"", chunk_size: int = _STREAM_CHUNK_SIZE
) -> Iterator[bytes]:
    """顺序读取对象流，先输出已用于魔数探测的前缀，最后确保关闭连接。"""

    try:
        if prefix:
            yield prefix
        while True:
            chunk = stored.body.read(chunk_size)
            if not chunk:
                break
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise UpstreamServiceError("对象存储返回了非二进制响应体")
            yield bytes(chunk)
    finally:
        stored.close()


async def stream_object_response(
    request: Request,
    storage: Any,
    bucket: str,
    key: str,
    *,
    content_type_resolver: Any,
    cache_control: str,
    detect_gzip: bool = False,
) -> Response:
    """打开只读对象并返回流式 GET/空正文 HEAD 响应。

    ``content_type_resolver(stored)`` 生成 MIME；``detect_gzip=True`` 用于 ``.terrain``：
    若 S3 元数据已是 gzip，或读取开头两字节为 gzip 魔数，则透传 ``Content-Encoding: gzip``。
    对象不存在映射为 404，存储不可用映射为 503，响应头统一带 ETag/Content-Length/nosniff。
    """

    stored = await open_readonly_object(storage, bucket, key)
    owns_stream = True
    try:
        _ensure_readable(stored)
        content_type = str(content_type_resolver(stored) or "application/octet-stream")
        headers: dict[str, str] = {
            "Content-Type": content_type,
            "Cache-Control": cache_control,
            "X-Content-Type-Options": "nosniff",
        }
        if stored.content_length is not None:
            headers["Content-Length"] = str(stored.content_length)
        if stored.etag:
            headers["ETag"] = str(stored.etag)
        if not detect_gzip and stored.content_encoding:
            encoding = stored.content_encoding.strip()
            if encoding and encoding.lower() != "identity":
                headers["Content-Encoding"] = encoding

        prefix = b""
        if detect_gzip:
            encoding = (stored.content_encoding or "").strip().lower()
            gzip_encoded = encoding == "gzip"
            if not gzip_encoded:
                try:
                    peeked = await run_in_threadpool(stored.body.read, len(_GZIP_MAGIC))
                except Exception as exc:
                    raise UpstreamServiceError("对象存储读取失败") from exc
                if not isinstance(peeked, (bytes, bytearray, memoryview)):
                    raise UpstreamServiceError("对象存储返回了非二进制响应体")
                prefix = bytes(peeked)
                gzip_encoded = prefix.startswith(_GZIP_MAGIC)
            if gzip_encoded:
                headers["Content-Encoding"] = "gzip"

        if request.method.upper() == "HEAD":
            stored.close()
            owns_stream = False
            return Response(content=b"", status_code=200, headers=headers)

        response = StreamingResponse(
            _iter_stored(stored, prefix=prefix), status_code=200, headers=headers
        )
        owns_stream = False
        return response
    finally:
        if owns_stream:
            stored.close()
