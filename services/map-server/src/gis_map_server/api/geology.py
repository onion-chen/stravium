"""地质模型产物只读分发：``/geology/{layerId}/{path:path}``。

控制面 ``geology_model`` 图层的产物位于固定 ``gis-models`` 桶的
``geology/{datasetId}/`` 前缀下（``manifest.json``、``boreholes.json``、
``model.glb``、``strata/*.glb``、``surfaces.bin`` 等）。路由按数字
``gis_layers.id`` 定位已发布图层（**不接受图层 slug，传 slug 返回 400**），对象前缀
只由该图层记录的整型 ``dataset_id`` 生成，请求路径不参与数据集选择；支持
``?v={styleVersion}`` 版本缓存刷新、HEAD、ETag 条件请求与 CORS（CORS 由应用全局
中间件提供）。响应透传对象 ETag，GET/HEAD 携带匹配的 ``If-None-Match``（含弱比较、
逗号列表与 ``*``）时返回无正文 304，并保留 ETag/Cache-Control/CORS 头。
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Request
from starlette.responses import Response

from gis_map_server.api.common import cache_control_for, parse_style_version
from gis_map_server.api.objects import (
    mime_type_for_geology_model,
    stream_object_response,
    validate_object_subpath,
)
from gis_map_server.errors import BadRequestError, LayerNotFoundError
from gis_map_server.logging_setup import set_endpoint_context, set_layer_context
from gis_map_server.models import LayerRecord

router = APIRouter(prefix="/geology", tags=["geology"])

# gis_layers.id 为 BIGSERIAL：仅接受规范的十进制正整数（不接受 0、前导零、符号或小数）。
_LAYER_ID_RE = re.compile(r"^[1-9][0-9]{0,18}$", re.ASCII)
_MAX_LAYER_ID = 2**63 - 1
_LAYER_NOT_READY_MESSAGE = "地质模型图层不存在或尚未就绪"


def _reject_encoded_request_path(request: Request) -> None:
    """拒绝原始请求路径中的任何 ``%`` 编码（含静态路由前缀被编码的情形）。"""

    raw_path = request.scope.get("raw_path")
    if not raw_path:
        return
    raw_text = raw_path.decode("latin-1") if isinstance(raw_path, bytes) else str(raw_path)
    if "%" in raw_text.split("?", 1)[0]:
        raise BadRequestError("对象路径不允许 URL 编码字符", locator="path")


def _parse_layer_id(raw: str) -> int:
    """严格解析路径 ``layerId`` 为规范正整数；非法时返回 400。"""

    if _LAYER_ID_RE.fullmatch(raw) is None or int(raw) > _MAX_LAYER_ID:
        raise BadRequestError("layerId 必须为正整数图层 ID", locator="layerId")
    return int(raw)


def _matching_geology_layer(layers: list[LayerRecord], layer_id: int) -> LayerRecord | None:
    """在已发布图层中按数字 ID 选择 geology_model 图层。"""

    for layer in layers:
        if layer.is_publishable and layer.is_geology_model and layer.id == layer_id:
            return layer
    return None


async def _select_geology_layer(
    container: Any, layer_id: int, version_hint: int | None
) -> LayerRecord:
    """按数字图层 ID 选层；``?v=`` 与缓存版本不一致时回源刷新并再次校验归属。"""

    catalog = container.catalog
    selected = _matching_geology_layer(await catalog.list_layers(), layer_id)
    if selected is None:
        raise LayerNotFoundError(_LAYER_NOT_READY_MESSAGE)
    if version_hint is not None and selected.style_version != version_hint:
        refreshed = await catalog.get_layer(selected.slug, version_hint=version_hint)
        if (
            refreshed is None
            or not refreshed.is_publishable
            or not refreshed.is_geology_model
            or refreshed.id != layer_id
        ):
            raise LayerNotFoundError(_LAYER_NOT_READY_MESSAGE)
        selected = refreshed
    return selected


def _geology_object_key(layer: LayerRecord, relative_path: str) -> str:
    """仅由整型 ``dataset_id`` 与已校验相对路径生成桶内 Key。

    ``dataset_id`` 非法（非正整数/布尔/字符串）时按图层不可用处理，绝不把任意值
    拼入对象 Key，也绝不跨到其他数据集或 ``gis-raw`` 桶。
    """

    dataset_id = layer.dataset_id
    if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id <= 0:
        raise LayerNotFoundError(_LAYER_NOT_READY_MESSAGE)
    return f"geology/{dataset_id}/{relative_path}"


def _validate_relative_path(path: str) -> str:
    """校验已解码相对路径，并拒绝拼接图层前缀后形成 ``/vsi`` 的路径开头。

    共享的 :func:`validate_object_subpath` 只检查相对路径自身的 ``/vsi`` 子串；
    相对路径以 ``vsi``/``vsis3`` 开头时，拼入 ``geology/{datasetId}/`` 后才会出现
    ``/vsi``。这里在访问目录/存储前按最终对象 Key 的语义补充拒绝。
    """

    relative_path = validate_object_subpath(path)
    if "/vsi" in f"/{relative_path}".lower():
        raise BadRequestError("对象路径禁止 /vsi 虚拟文件系统路径", locator="path")
    return relative_path


@router.head(
    "/{layerId}/{path:path}",
    name="geology_model_asset_head",
    include_in_schema=False,
    response_class=Response,
)
@router.get(
    "/{layerId}/{path:path}",
    name="geology_model_asset",
    summary="读取地质模型产物（manifest/boreholes/glb/bin 等，支持 ?v=styleVersion）",
    response_class=Response,
)
async def geology_model_asset(layerId: str, path: str, request: Request) -> Response:
    """校验路径与图层归属后，从固定的 ``gis-models`` 桶流式返回地质模型资源。"""

    _reject_encoded_request_path(request)
    set_endpoint_context("geology_model_asset")
    layer_id = _parse_layer_id(layerId)
    relative_path = _validate_relative_path(path)
    container = request.app.state.container
    settings = container.settings
    version_hint = parse_style_version(request.query_params.get("v"))
    layer = await _select_geology_layer(container, layer_id, version_hint)
    key = _geology_object_key(layer, relative_path)
    set_layer_context(layer.slug)
    return await stream_object_response(
        request,
        container.storage,
        settings.s3_models_bucket,
        key,
        content_type_resolver=lambda stored: mime_type_for_geology_model(relative_path, stored),
        cache_control=cache_control_for(version_hint, layer.style_version),
        allow_not_modified=True,
    )
