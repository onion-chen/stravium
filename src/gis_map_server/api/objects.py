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
    "GEOLOGY_TEXTURE_SUFFIXES",
    "mime_type_for_3d_tiles",
    "mime_type_for_geology_model",
    "mime_type_for_geology_texture",
    "mime_type_for_gravity",
    "mime_type_for_terrain",
    "mime_type_for_three_model",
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

# Three.js 单体模型及其伴随材质/贴图资源（/models 分发）。
_THREE_MODEL_MIME_TYPES: dict[str, str] = {
    ".json": "application/json; charset=utf-8",
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".obj": "model/obj",
    ".mtl": "model/mtl",
    ".fbx": "application/octet-stream",
    ".stl": "model/stl",
    ".ply": "model/ply",
    ".bin": "application/octet-stream",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".ktx2": "image/ktx2",
    ".tga": "image/x-tga",
    ".dds": "image/vnd-ms.dds",
}

# 重力数据帧与清单（.f32 为小端 Float32Array 原始字节）。
_GRAVITY_MIME_TYPES: dict[str, str] = {
    ".json": "application/json; charset=utf-8",
    ".f32": "application/octet-stream",
    ".png": "image/png",
}

# 地质模型产物（manifest.json / boreholes.json / model.glb / strata/*.glb / surfaces.bin）。
_GEOLOGY_MODEL_MIME_TYPES: dict[str, str] = {
    ".json": "application/json; charset=utf-8",
    ".glb": "model/gltf-binary",
    ".gltf": "model/gltf+json",
    ".bin": "application/octet-stream",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

# 地质贴图素材（gis-styles/geology-textures/）：只允许浏览器端可安全解码的图片类型。
_GEOLOGY_TEXTURE_MIME_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
}
GEOLOGY_TEXTURE_SUFFIXES = frozenset(_GEOLOGY_TEXTURE_MIME_TYPES)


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


def mime_type_for_three_model(path: str, stored: StoredObject) -> str:
    """按 Three.js 模型/材质/贴图扩展名返回 MIME；未知类型回退对象元数据。"""

    known = _THREE_MODEL_MIME_TYPES.get(_suffix(path))
    if known is not None:
        return known
    if stored.content_type and stored.content_type.strip():
        return stored.content_type.strip()
    return "application/octet-stream"


def mime_type_for_gravity(path: str, stored: StoredObject) -> str:
    """按重力数据资源扩展名返回 MIME；未知类型回退对象元数据或 octet-stream。"""

    known = _GRAVITY_MIME_TYPES.get(_suffix(path))
    if known is not None:
        return known
    if stored.content_type and stored.content_type.strip():
        return stored.content_type.strip()
    return "application/octet-stream"


def mime_type_for_geology_model(path: str, stored: StoredObject) -> str:
    """按地质模型产物扩展名返回 MIME；未知扩展名回退对象元数据或 octet-stream。"""

    known = _GEOLOGY_MODEL_MIME_TYPES.get(_suffix(path))
    if known is not None:
        return known
    if stored.content_type and stored.content_type.strip():
        return stored.content_type.strip()
    return "application/octet-stream"


def mime_type_for_geology_texture(path: str, stored: StoredObject) -> str:
    """按地质贴图扩展名返回 MIME；未知扩展名回退对象元数据或 octet-stream。"""

    known = _GEOLOGY_TEXTURE_MIME_TYPES.get(_suffix(path))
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


def _iter_stored_range(
    stored: StoredObject,
    *,
    start: int,
    length: int,
    chunk_size: int = _STREAM_CHUNK_SIZE,
) -> Iterator[bytes]:
    """跳过 ``start`` 字节后最多输出 ``length`` 字节，并确保关闭底层流。"""

    try:
        remaining_skip = start
        while remaining_skip > 0:
            chunk = stored.body.read(min(chunk_size, remaining_skip))
            if not chunk:
                return
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise UpstreamServiceError("对象存储返回了非二进制响应体")
            remaining_skip -= len(chunk)
        remaining = length
        while remaining > 0:
            chunk = stored.body.read(min(chunk_size, remaining))
            if not chunk:
                break
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise UpstreamServiceError("对象存储返回了非二进制响应体")
            payload = bytes(chunk)
            yield payload
            remaining -= len(payload)
    finally:
        stored.close()


def _parse_byte_range(raw: str, total_length: int) -> tuple[int, int] | None:
    """解析单一 ``Range: bytes=...`` 请求；无法满足或格式非法时返回 None。"""

    if not raw or len(raw) > 128 or total_length <= 0:
        return None
    unit, separator, spec = raw.partition("=")
    if separator != "=" or unit.strip().lower() != "bytes":
        return None
    spec = spec.strip()
    if "," in spec or "-" not in spec:
        return None
    start_text, end_text = (part.strip() for part in spec.split("-", 1))
    if not start_text and not end_text:
        return None
    if start_text and not (start_text.isascii() and start_text.isdigit()):
        return None
    if end_text and not (end_text.isascii() and end_text.isdigit()):
        return None
    if not start_text:
        suffix_length = int(end_text)
        if suffix_length <= 0:
            return None
        return max(0, total_length - suffix_length), total_length - 1
    start = int(start_text)
    end = total_length - 1 if not end_text else int(end_text)
    if start >= total_length or end < start:
        return None
    return start, min(end, total_length - 1)


def _etag_matches(if_none_match: str | None, etag: str | None) -> bool:
    """实现 ``If-None-Match`` 的基础弱比较，支持逗号列表与通配符。"""

    if not if_none_match or not etag:
        return False
    normalized_etag = etag.strip()
    if normalized_etag.startswith("W/"):
        normalized_etag = normalized_etag[2:].strip()
    for raw_token in if_none_match.split(","):
        token = raw_token.strip()
        if token == "*":
            return True
        if token.startswith("W/"):
            token = token[2:].strip()
        if token == normalized_etag:
            return True
    return False


async def stream_object_response(
    request: Request,
    storage: Any,
    bucket: str,
    key: str,
    *,
    content_type_resolver: Any,
    cache_control: str,
    detect_gzip: bool = False,
    allow_range: bool = False,
    allow_not_modified: bool = False,
) -> Response:
    """打开只读对象并返回流式 GET/空正文 HEAD 响应。

    ``content_type_resolver(stored)`` 生成 MIME；``detect_gzip=True`` 用于 ``.terrain``：
    若 S3 元数据已是 gzip，或读取开头两字节为 gzip 魔数，则透传 ``Content-Encoding: gzip``。
    对象不存在映射为 404，存储不可用映射为 503，响应头统一带 ETag/Content-Length/nosniff。
    ``allow_not_modified=True`` 时对匹配 ``If-None-Match`` 的 GET/HEAD 返回 304（无正文），
    用于与既有瓦片端点的条件缓存语义保持一致。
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
        if allow_range:
            headers["Accept-Ranges"] = "bytes"
        if not detect_gzip and stored.content_encoding:
            encoding = stored.content_encoding.strip()
            if encoding and encoding.lower() != "identity":
                headers["Content-Encoding"] = encoding

        if (
            allow_not_modified
            and request.method.upper() in {"GET", "HEAD"}
            and _etag_matches(request.headers.get("if-none-match"), stored.etag)
        ):
            not_modified_headers = {
                key: value for key, value in headers.items() if key in {"Cache-Control", "ETag"}
            }
            stored.close()
            owns_stream = False
            return Response(status_code=304, headers=not_modified_headers)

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

        range_header = request.headers.get("range") if allow_range else None
        total_length = stored.content_length
        if range_header is not None and total_length is None:
            # 极少数未返回 Content-Length 的对象：为满足 Range/Content-Range 才整包读入。
            try:
                payload = await run_in_threadpool(stored.body.read)
            except Exception as exc:
                raise UpstreamServiceError("对象存储读取失败") from exc
            if not isinstance(payload, (bytes, bytearray, memoryview)):
                raise UpstreamServiceError("对象存储返回了非二进制响应体")
            materialized = bytes(payload)
            stored.body = BytesIO(materialized)
            total_length = len(materialized)

        range_bounds: tuple[int, int] | None = None
        if range_header is not None:
            total = total_length if total_length is not None else 0
            range_bounds = _parse_byte_range(range_header, total)
            if range_bounds is None:
                headers["Content-Range"] = f"bytes */{total}"
                headers["Content-Length"] = "0"
                stored.close()
                owns_stream = False
                return Response(content=b"", status_code=416, headers=headers)
            start, end = range_bounds
            range_length = end - start + 1
            headers["Content-Range"] = f"bytes {start}-{end}/{total}"
            headers["Content-Length"] = str(range_length)

        if request.method.upper() == "HEAD":
            stored.close()
            owns_stream = False
            return Response(
                content=b"", status_code=206 if range_bounds is not None else 200, headers=headers
            )
        if range_bounds is not None:
            start, end = range_bounds
            response = StreamingResponse(
                _iter_stored_range(stored, start=start, length=end - start + 1),
                status_code=206,
                headers=headers,
            )
            owns_stream = False
            return response

        response = StreamingResponse(
            _iter_stored(stored, prefix=prefix), status_code=200, headers=headers
        )
        owns_stream = False
        return response
    finally:
        if owns_stream:
            stored.close()
