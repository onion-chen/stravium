"""3D Tiles 只读分发：``/3dtiles/{path:path}``（tileset.json 与伴随切片资源）。"""

from __future__ import annotations

import posixpath
from typing import Any

from fastapi import APIRouter, Request
from starlette.responses import Response

from gis_map_server.api.common import cache_control_for, parse_style_version
from gis_map_server.api.objects import (
    mime_type_for_3d_tiles,
    reject_encoded_object_path,
    stream_object_response,
    validate_artifact_prefix,
    validate_object_subpath,
)
from gis_map_server.errors import LayerNotFoundError
from gis_map_server.logging_setup import set_endpoint_context, set_layer_context
from gis_map_server.models import LayerRecord

router = APIRouter(prefix="/3dtiles", tags=["3dtiles"])


def _artifact_match(layer: LayerRecord, path: str) -> tuple[bool, int] | None:
    """返回 ``(是否精确命中 artifact_key, 匹配前缀长度)``；不归属当前路径返回 None。

    数据集 ``artifact_key`` 通常是 ``models/{dataset_id}/tileset.json``：请求精确等于该
    Key 时命中主资源；请求位于其所在目录前缀 ``models/{dataset_id}/`` 下时命中同级切片
    资源。也兼容 artifact_key 直接作为目录前缀（末尾带 ``/``）的形式。
    """

    artifact_key = validate_artifact_prefix(layer.artifact_key)
    if artifact_key is None:
        return None
    if path == artifact_key:
        return True, len(artifact_key)
    if artifact_key.lower().endswith(".json"):
        directory = posixpath.dirname(artifact_key)
        if directory and path.startswith(f"{directory}/"):
            return False, len(directory)
        return None
    if path.startswith(f"{artifact_key}/"):
        return False, len(artifact_key)
    return None


async def _select_3dtiles_layer(container: Any, path: str, version_hint: int | None) -> LayerRecord:
    """从可发布图层缓存中按 artifact 目录归属选层；版本提示不一致时回源刷新。"""

    catalog = container.catalog
    layers = await catalog.list_layers()
    candidates: list[tuple[bool, int, LayerRecord]] = []
    for layer in layers:
        if not layer.is_model_3d or not layer.is_publishable:
            continue
        match = _artifact_match(layer, path)
        if match is not None:
            candidates.append((match[0], match[1], layer))
    if not candidates:
        raise LayerNotFoundError("3D Tiles 图层不存在或尚未就绪")
    candidates.sort(key=lambda item: (item[0], item[1], item[2].id), reverse=True)
    selected = candidates[0][2]
    if version_hint is not None and selected.style_version != version_hint:
        refreshed = await catalog.get_layer(selected.slug, version_hint=version_hint)
        if refreshed is None or not refreshed.is_publishable or not refreshed.is_model_3d:
            raise LayerNotFoundError("3D Tiles 图层不存在或尚未就绪")
        if _artifact_match(refreshed, path) is None:
            raise LayerNotFoundError("3D Tiles 图层不存在或尚未就绪")
        selected = refreshed
    return selected


@router.head(
    "/{path:path}",
    name="tiles3d_asset_head",
    include_in_schema=False,
    response_class=Response,
)
@router.get(
    "/{path:path}",
    name="tiles3d_asset",
    summary="读取 3D Tiles tileset.json 及同目录切片资源",
    response_class=Response,
)
async def tiles3d_asset(path: str, request: Request) -> Response:
    """校验路径和图层归属后，从固定的 ``gis-models`` 桶流式返回资源。"""

    reject_encoded_object_path(request, "/3dtiles/")
    set_endpoint_context("tiles3d_asset")
    relative_path = validate_object_subpath(path)
    container = request.app.state.container
    settings = container.settings
    version_hint = parse_style_version(request.query_params.get("v"))
    layer = await _select_3dtiles_layer(container, relative_path, version_hint)
    set_layer_context(layer.slug)
    return await stream_object_response(
        request,
        container.storage,
        settings.s3_models_bucket,
        relative_path,
        content_type_resolver=lambda stored: mime_type_for_3d_tiles(relative_path, stored),
        cache_control=cache_control_for(version_hint, layer.style_version),
        allow_not_modified=True,
    )
