"""地形服务：``/terrain/{slug}/layer.json`` 与只读地形子资源（.terrain / PNG / WebP）。"""

from __future__ import annotations

import posixpath

from fastapi import APIRouter, Request
from starlette.responses import Response

from gis_map_server.api.common import cache_control_for, parse_style_version
from gis_map_server.api.objects import (
    mime_type_for_terrain,
    reject_encoded_object_path,
    stream_object_response,
    validate_artifact_prefix,
    validate_object_subpath,
)
from gis_map_server.errors import LayerNotFoundError, NotFoundError
from gis_map_server.logging_setup import set_endpoint_context, set_layer_context
from gis_map_server.storage.s3_client import StorageInvalidKeyError, validate_relative_object_key

router = APIRouter(prefix="/terrain", tags=["terrain"])


async def _serve_terrain_object(request: Request, slug: str, relative_path: str) -> Response:
    """按 slug 解析地形图层并从固定 ``gis-terrain`` 桶流式读取对象。"""

    container = request.app.state.container
    settings = container.settings
    set_endpoint_context("terrain_layer_json" if relative_path == "layer.json" else "terrain_asset")
    set_layer_context(slug)
    version_hint = parse_style_version(request.query_params.get("v"))
    layer = await container.catalog.get_layer(slug, version_hint=version_hint)
    if layer is None or not layer.is_publishable or not layer.is_terrain:
        raise LayerNotFoundError("地形图层不存在或尚未就绪")

    prefix = validate_artifact_prefix(layer.artifact_key)
    if prefix is None:
        raise NotFoundError("地形资源路径不可用")
    subpath = validate_object_subpath(relative_path)
    object_key = f"{prefix}/{subpath}"
    try:
        normalized = validate_relative_object_key(object_key)
    except StorageInvalidKeyError as exc:
        raise NotFoundError("地形资源路径不可用") from exc
    if posixpath.normpath(normalized) != normalized or not normalized.startswith(f"{prefix}/"):
        raise NotFoundError("地形资源路径越界")

    cache_control = cache_control_for(version_hint, layer.style_version)
    return await stream_object_response(
        request,
        container.storage,
        settings.s3_terrain_bucket,
        normalized,
        content_type_resolver=lambda stored: mime_type_for_terrain(subpath, stored),
        cache_control=cache_control,
        detect_gzip=subpath.lower().endswith(".terrain"),
    )


@router.head(
    "/{slug}/layer.json",
    name="terrain_layer_json_head",
    include_in_schema=False,
    response_class=Response,
)
@router.get(
    "/{slug}/layer.json",
    name="terrain_layer_json",
    summary="读取地形图层 layer.json（可选 ?v=styleVersion）",
    response_class=Response,
)
async def terrain_layer_json(slug: str, request: Request) -> Response:
    """返回指定地形图层的 ``{artifact_key}/layer.json`` 元数据。"""

    reject_encoded_object_path(request, "/terrain/")
    return await _serve_terrain_object(request, slug, "layer.json")


@router.head(
    "/{slug}/{path:path}",
    name="terrain_asset_head",
    include_in_schema=False,
    response_class=Response,
)
@router.get(
    "/{slug}/{path:path}",
    name="terrain_asset",
    summary="读取地形子资源（.terrain / Terrain-RGB PNG / WebP）",
    response_class=Response,
)
async def terrain_asset(slug: str, path: str, request: Request) -> Response:
    """规范化并返回地形图层 artifact 前缀下的切片或其它相对资源。"""

    reject_encoded_object_path(request, "/terrain/")
    relative_path = validate_object_subpath(path)
    return await _serve_terrain_object(request, slug, relative_path)
