"""Three.js 单体模型只读分发：``/models/{path:path}``。

控制面 ``three_model`` 图层的数据集 ``artifact_key`` 指向主模型（如
``three/{datasetId}/model.glb``），其同目录下的材质、``.bin`` 缓冲与贴图通过同一路径
前缀读取。对象只来自固定的 ``gis-models`` 只读桶；支持 ``?v=`` 版本缓存、HEAD、
ETag 与单段 HTTP Range（供 Three.js 大模型按需加载）。
"""

from __future__ import annotations

import posixpath
from typing import Any

from fastapi import APIRouter, Request
from starlette.responses import Response

from gis_map_server.api.common import cache_control_for, parse_style_version
from gis_map_server.api.objects import (
    mime_type_for_three_model,
    reject_encoded_object_path,
    stream_object_response,
    validate_artifact_prefix,
    validate_object_subpath,
)
from gis_map_server.errors import LayerNotFoundError
from gis_map_server.logging_setup import set_endpoint_context, set_layer_context
from gis_map_server.models import LayerRecord

router = APIRouter(prefix="/models", tags=["models"])

_MODEL_FILE_SUFFIXES = (".glb", ".gltf", ".obj", ".fbx", ".stl", ".ply", ".mtl")


def _artifact_key_for_layer(layer: LayerRecord) -> str | None:
    """取图层的安全 artifact_key；缺失时回退控制面约定的 ``{slug}/model.glb``。"""

    raw = layer.artifact_key
    if raw is not None and str(raw).strip():
        return validate_artifact_prefix(raw)
    return validate_artifact_prefix(f"{layer.slug}/model.glb")


def _artifact_match(layer: LayerRecord, path: str) -> tuple[bool, int] | None:
    """返回 ``(是否精确命中主模型, 目录前缀长度)``；不属于该模型目录返回 None。"""

    artifact = _artifact_key_for_layer(layer)
    if artifact is None:
        return None
    if path == artifact:
        return True, len(artifact)
    basename = posixpath.basename(artifact)
    if basename.lower().endswith(_MODEL_FILE_SUFFIXES):
        directory = posixpath.dirname(artifact)
        if directory and path.startswith(f"{directory}/"):
            return False, len(directory)
        return None
    if path.startswith(f"{artifact}/"):
        return False, len(artifact)
    return None


async def _select_three_model_layer(
    container: Any, path: str, version_hint: int | None
) -> LayerRecord:
    """从已发布图层缓存按 artifact 归属选择 Three.js 模型图层。"""

    catalog = container.catalog
    layers = await catalog.list_layers()
    candidates: list[tuple[bool, int, LayerRecord]] = []
    for layer in layers:
        if not layer.is_three_model or not layer.is_publishable:
            continue
        match = _artifact_match(layer, path)
        if match is not None:
            candidates.append((match[0], match[1], layer))
    if not candidates:
        raise LayerNotFoundError("Three.js 模型图层不存在或尚未就绪")
    candidates.sort(key=lambda item: (item[0], item[1], item[2].id), reverse=True)
    selected = candidates[0][2]
    if version_hint is not None and selected.style_version != version_hint:
        refreshed = await catalog.get_layer(selected.slug, version_hint=version_hint)
        if refreshed is None or not refreshed.is_publishable or not refreshed.is_three_model:
            raise LayerNotFoundError("Three.js 模型图层不存在或尚未就绪")
        if _artifact_match(refreshed, path) is None:
            raise LayerNotFoundError("Three.js 模型图层不存在或尚未就绪")
        selected = refreshed
    return selected


@router.head(
    "/{path:path}",
    name="three_model_asset_head",
    include_in_schema=False,
    response_class=Response,
)
@router.get(
    "/{path:path}",
    name="three_model_asset",
    summary="读取 Three.js 单体模型及其材质/贴图资源（支持 Range）",
    response_class=Response,
)
async def three_model_asset(path: str, request: Request) -> Response:
    """校验路径和图层归属后，从固定的 ``gis-models`` 桶流式返回 Three.js 模型资源。"""

    reject_encoded_object_path(request, "/models/")
    set_endpoint_context("three_model_asset")
    relative_path = validate_object_subpath(path)
    container = request.app.state.container
    settings = container.settings
    version_hint = parse_style_version(request.query_params.get("v"))
    layer = await _select_three_model_layer(container, relative_path, version_hint)
    set_layer_context(layer.slug)
    return await stream_object_response(
        request,
        container.storage,
        settings.s3_models_bucket,
        relative_path,
        content_type_resolver=lambda stored: mime_type_for_three_model(relative_path, stored),
        cache_control=cache_control_for(version_hint, layer.style_version),
        allow_range=True,
    )
