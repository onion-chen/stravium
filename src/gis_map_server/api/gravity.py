"""重力数据只读分发：``/gravity/{slug}/manifest.json`` 与 ``frames/XXXX.*``。

数据从 ``S3_GRAVITY_BUCKET``（默认 ``gis-cog``）的固定前缀
``gravity/{datasetId}/`` 读取；文件名只接受 ``^[0-9]{4}\\.(f32|png|json)$``。
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Request
from starlette.responses import Response

from gis_map_server.api.common import cache_control_for, parse_style_version
from gis_map_server.api.objects import (
    mime_type_for_gravity,
    reject_encoded_object_path,
    stream_object_response,
)
from gis_map_server.errors import BadRequestError, LayerNotFoundError
from gis_map_server.logging_setup import set_endpoint_context, set_layer_context
from gis_map_server.models import LayerRecord

router = APIRouter(prefix="/gravity", tags=["gravity"])

_FRAME_FILENAME_RE = re.compile(r"^[0-9]{4}\.(f32|png|json)$", re.ASCII)


async def _load_gravity_layer(
    container: object, slug: str, version_hint: int | None
) -> LayerRecord:
    """按 slug 读取已发布 gravity_field 图层；版本提示过期时回源刷新。"""

    catalog = container.catalog  # type: ignore[attr-defined]
    layer = await catalog.get_layer(slug, version_hint=version_hint)
    if layer is None or not layer.is_publishable or not layer.is_gravity_field:
        raise LayerNotFoundError("重力数据图层不存在或尚未就绪")
    return layer


def _gravity_prefix(layer: LayerRecord) -> str:
    """重力数据产物的固定桶内前缀，仅由整型 dataset_id 生成。"""

    return f"gravity/{layer.dataset_id}"


async def _serve_gravity_object(
    request: Request, slug: str, *, relative_object_path: str
) -> Response:
    """按 slug 解析图层并从固定重力数据桶流式返回指定对象。"""

    container = request.app.state.container
    settings = container.settings
    version_hint = parse_style_version(request.query_params.get("v"))
    layer = await _load_gravity_layer(container, slug, version_hint)
    set_layer_context(layer.slug)
    key = f"{_gravity_prefix(layer)}/{relative_object_path}"
    return await stream_object_response(
        request,
        container.storage,
        settings.s3_gravity_bucket,
        key,
        content_type_resolver=lambda stored: mime_type_for_gravity(relative_object_path, stored),
        cache_control=cache_control_for(version_hint, layer.style_version),
    )


@router.head(
    "/{slug}/manifest.json",
    name="gravity_manifest_head",
    include_in_schema=False,
    response_class=Response,
)
@router.get(
    "/{slug}/manifest.json",
    name="gravity_manifest",
    summary="读取重力数据 manifest.json（可选 ?v=styleVersion）",
    response_class=Response,
)
async def gravity_manifest(slug: str, request: Request) -> Response:
    """返回 ``gravity/{datasetId}/manifest.json`` 清单。"""

    reject_encoded_object_path(request, "/gravity/")
    set_endpoint_context("gravity_manifest")
    return await _serve_gravity_object(request, slug, relative_object_path="manifest.json")


@router.head(
    "/{slug}/frames/{filename}",
    name="gravity_frame_head",
    include_in_schema=False,
    response_class=Response,
)
@router.get(
    "/{slug}/frames/{filename}",
    name="gravity_frame",
    summary="读取重力数据帧文件（0000.f32 / 0000.png / 0000.json）",
    response_class=Response,
)
async def gravity_frame(slug: str, filename: str, request: Request) -> Response:
    """严格按四位编号文件名读取 ``gravity/{datasetId}/frames/{filename}``。"""

    reject_encoded_object_path(request, "/gravity/")
    set_endpoint_context("gravity_frame")
    if _FRAME_FILENAME_RE.fullmatch(filename) is None:
        raise BadRequestError(
            "重力数据帧文件名必须为 0000.f32 / 0000.png / 0000.json", locator="filename"
        )
    return await _serve_gravity_object(request, slug, relative_object_path=f"frames/{filename}")
