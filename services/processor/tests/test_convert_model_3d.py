"""``convert_model_3d`` 算子单元测试：纯 Python 解析/写出、参数安全、ZIP 安全与回写。

全部用例仅使用标准库 + 内存 Repository/FakeStorage，不需要真实 PostgreSQL、GDAL、
RabbitMQ 或对象存储；测试内独立构造 GLB/GLTF/OBJ/b3dm/tileset 夹具并独立解析产物，
避免“自己写、自己读”掩盖格式错误。
"""

from __future__ import annotations

import base64
import io
import json
import math
import struct
import threading
import zipfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers import build_default_registry
from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.convert_model_3d import ConvertModel3DHandler
from gis_processor.handlers.model3d import enu_to_ecef_transform
from gis_processor.metrics import Metrics
from gis_processor.models import Job, JobMessage
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

SOURCE_BBOX: tuple[float, float, float, float] = (116.4, 39.9, 116.5, 39.98)
SOURCE_CENTER: tuple[float, float, float] = (116.45, 39.94, 12.5)
QUAD_POSITIONS: list[tuple[float, float, float]] = [
    (0.0, 0.0, 0.0),
    (2.0, 0.0, 0.0),
    (2.0, 1.0, 0.0),
    (0.0, 1.0, 0.0),
]
QUAD_NORMALS: list[tuple[float, float, float]] = [(0.0, 0.0, 1.0)] * 4
QUAD_INDICES: list[int] = [0, 1, 2, 0, 2, 3]
QUAD_COLOR: tuple[float, float, float, float] = (0.2, 0.4, 0.6, 1.0)


# ---------------------------------------------------------------------------
# 独立夹具构造器（不依赖被测 core 的写出函数）
# ---------------------------------------------------------------------------


def _make_glb_bytes(payload: dict[str, Any], binary: bytes) -> bytes:
    json_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    json_bytes += b" " * ((-len(json_bytes)) % 4)
    bin_bytes = binary + b"\x00" * ((-len(binary)) % 4)
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<I4s", len(json_bytes), b"JSON")
        + json_bytes
        + struct.pack("<I4s", len(bin_bytes), b"BIN\x00")
        + bin_bytes
    )


def _add_view(
    binary: bytearray, views: list[dict[str, Any]], data: bytes, target: int | None
) -> int:
    while len(binary) % 4 != 0:
        binary.append(0)
    offset = len(binary)
    binary.extend(data)
    view: dict[str, Any] = {"buffer": 0, "byteOffset": offset, "byteLength": len(data)}
    if target is not None:
        view["target"] = target
    views.append(view)
    return len(views) - 1


def _single_primitive_doc(
    positions: list[tuple[float, float, float]],
    *,
    normals: list[tuple[float, float, float]] | None = None,
    indices: list[int] | None = None,
    color: tuple[float, float, float, float] | None = (1.0, 1.0, 1.0, 1.0),
    index_component_type: int = 5123,
    extra: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bytes]:
    binary = bytearray()
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    flat = [float(component) for point in positions for component in point]
    pos_view = _add_view(binary, views, struct.pack(f"<{len(flat)}f", *flat), 34962)
    accessors.append(
        {
            "bufferView": pos_view,
            "componentType": 5126,
            "count": len(positions),
            "type": "VEC3",
            "min": [min(point[axis] for point in positions) for axis in range(3)],
            "max": [max(point[axis] for point in positions) for axis in range(3)],
        }
    )
    attributes: dict[str, int] = {"POSITION": 0}
    if normals is not None:
        flat_normals = [float(component) for point in normals for component in point]
        normal_view = _add_view(
            binary, views, struct.pack(f"<{len(flat_normals)}f", *flat_normals), 34962
        )
        accessors.append(
            {
                "bufferView": normal_view,
                "componentType": 5126,
                "count": len(normals),
                "type": "VEC3",
            }
        )
        attributes["NORMAL"] = len(accessors) - 1
    primitive: dict[str, Any] = {"attributes": attributes, "mode": 4}
    if indices is not None:
        if index_component_type == 5121:
            index_bytes = struct.pack(f"<{len(indices)}B", *indices)
        elif index_component_type == 5123:
            index_bytes = struct.pack(f"<{len(indices)}H", *indices)
        elif index_component_type == 5125:
            index_bytes = struct.pack(f"<{len(indices)}I", *indices)
        else:  # pragma: no cover - 测试夹具参数错误
            raise ValueError(index_component_type)
        index_view = _add_view(binary, views, index_bytes, 34963)
        accessors.append(
            {
                "bufferView": index_view,
                "componentType": index_component_type,
                "count": len(indices),
                "type": "SCALAR",
            }
        )
        primitive["indices"] = len(accessors) - 1
    doc: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [primitive]}],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(binary)}],
    }
    if color is not None:
        doc["materials"] = [{"pbrMetallicRoughness": {"baseColorFactor": list(color)}}]
        primitive["material"] = 0
    if extra:
        doc.update(extra)
    return doc, bytes(binary)


def _glb_bytes(
    positions: list[tuple[float, float, float]] | None = None,
    *,
    normals: list[tuple[float, float, float]] | None = QUAD_NORMALS,
    indices: list[int] | None = QUAD_INDICES,
    color: tuple[float, float, float, float] | None = QUAD_COLOR,
    index_component_type: int = 5123,
    extra: dict[str, Any] | None = None,
) -> bytes:
    doc, binary = _single_primitive_doc(
        QUAD_POSITIONS if positions is None else positions,
        normals=normals,
        indices=indices,
        color=color,
        index_component_type=index_component_type,
        extra=extra,
    )
    return _make_glb_bytes(doc, binary)


def _gltf_bytes(
    doc: dict[str, Any],
    binary: bytes,
    *,
    buffer_uri: str | None = None,
    set_buffers: bool = True,
) -> bytes:
    payload = json.loads(json.dumps(doc))
    if set_buffers:
        if buffer_uri is None:
            buffer_uri = "data:application/octet-stream;base64," + base64.b64encode(binary).decode(
                "ascii"
            )
        payload["buffers"] = [{"byteLength": len(binary), "uri": buffer_uri}]
    return json.dumps(payload).encode("utf-8")


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            # 允许故意写入 "../evil" 等恶意成员名，测试 safe_extract_zip 的拦截。
            archive.writestr(name, data)
    return buffer.getvalue()


def _make_b3dm(glb: bytes) -> bytes:
    feature_table = b'{"BATCH_LENGTH":1}'
    feature_table += b" " * ((-len(feature_table)) % 8)
    batch_table = b"{}"
    while (28 + len(feature_table) + len(batch_table)) % 8 != 0:
        batch_table += b" "
    total = 28 + len(feature_table) + len(batch_table) + len(glb)
    header = struct.pack(
        "<4sIIIIII",
        b"b3dm",
        1,
        total,
        len(feature_table),
        0,
        len(batch_table),
        0,
    )
    return header + feature_table + batch_table + glb


def _tileset_doc(
    contents: str | list[str] = "tiles/0.b3dm",
    *,
    asset_extra: dict[str, Any] | None = None,
    bounding: Any = "default",
    geometric_error: float = 10.0,
) -> dict[str, Any]:
    asset: dict[str, Any] = {"version": "1.0"}
    if asset_extra:
        asset.update(asset_extra)
    region = [
        math.radians(116.45),
        math.radians(39.45),
        math.radians(116.55),
        math.radians(39.55),
        0.0,
        50.0,
    ]
    content_uris = [contents] if isinstance(contents, str) else list(contents)
    root: dict[str, Any] = {"geometricError": 0.0, "refine": "ADD"}
    if bounding == "default":
        root["boundingVolume"] = {"region": region}
    elif bounding is not None:
        root["boundingVolume"] = bounding
    if len(content_uris) == 1:
        root["content"] = {"uri": content_uris[0]}
    else:
        root["children"] = [
            {
                "boundingVolume": {"region": region},
                "geometricError": 0.0,
                "refine": "ADD",
                "content": {"uri": uri},
            }
            for uri in content_uris
        ]
    return {"asset": asset, "geometricError": geometric_error, "root": root}


# ---------------------------------------------------------------------------
# 独立产物解析器
# ---------------------------------------------------------------------------


def _parse_glb(raw: bytes) -> tuple[dict[str, Any], bytes]:
    assert len(raw) >= 12 and len(raw) % 4 == 0
    magic, version, total = struct.unpack_from("<4sII", raw, 0)
    assert magic == b"glTF" and version == 2 and total == len(raw)
    offset = 12
    chunks: dict[bytes, bytes] = {}
    while offset < len(raw):
        chunk_length, chunk_type = struct.unpack_from("<I4s", raw, offset)
        offset += 8
        assert chunk_length % 4 == 0, "GLB chunk 必须 4 字节对齐"
        assert offset + chunk_length <= len(raw)
        chunks[chunk_type] = raw[offset : offset + chunk_length]
        offset += chunk_length
    assert offset == len(raw)
    assert b"JSON" in chunks
    payload = json.loads(chunks[b"JSON"].decode("utf-8"))
    return payload, chunks.get(b"BIN\x00", b"")


def _accessor_values(gltf: dict[str, Any], binary: bytes, accessor_index: int) -> list[Any]:
    accessor = gltf["accessors"][accessor_index]
    view = gltf["bufferViews"][accessor["bufferView"]]
    fmt = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}[
        accessor["componentType"]
    ]
    width = {"SCALAR": 1, "VEC3": 3}[accessor["type"]]
    size = struct.calcsize(fmt) * width
    stride = view.get("byteStride") or size
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    values: list[Any] = []
    for index in range(accessor["count"]):
        components = struct.unpack_from(f"<{width}{fmt}", binary, start + index * stride)
        values.append(components[0] if width == 1 else tuple(float(v) for v in components))
    return values


def _primitive_data(gltf: dict[str, Any], binary: bytes) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for mesh in gltf["meshes"]:
        for primitive in mesh["primitives"]:
            attributes = primitive["attributes"]
            indices = (
                _accessor_values(gltf, binary, primitive["indices"])
                if "indices" in primitive
                else list(range(gltf["accessors"][attributes["POSITION"]]["count"]))
            )
            result.append(
                {
                    "mode": primitive.get("mode", 4),
                    "material": primitive.get("material"),
                    "positions": _accessor_values(gltf, binary, attributes["POSITION"]),
                    "normals": _accessor_values(gltf, binary, attributes["NORMAL"])
                    if "NORMAL" in attributes
                    else None,
                    "indices": indices,
                }
            )
    return result


def _flat_positions(positions: list[Any]) -> list[float]:
    return [float(component) for point in positions for component in point]


def _parse_obj(text: str) -> dict[str, list[Any]]:
    vertices: list[tuple[float, float, float]] = []
    normals: list[tuple[float, float, float]] = []
    faces: list[list[tuple[int, int | None]]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        if parts[0] == "v":
            vertices.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif parts[0] == "vn":
            normals.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif parts[0] == "f":
            corners: list[tuple[int, int | None]] = []
            for token in parts[1:]:
                pieces = token.split("/")
                normal_index = int(pieces[2]) if len(pieces) > 2 and pieces[2] else None
                corners.append((int(pieces[0]), normal_index))
            faces.append(corners)
    return {"v": vertices, "vn": normals, "faces": faces}


def _obj_triangle_normal(
    vertices: list[tuple[float, float, float]], face: list[tuple[int, int | None]]
) -> tuple[float, float, float]:
    a = vertices[face[0][0] - 1]
    b = vertices[face[1][0] - 1]
    c = vertices[face[2][0] - 1]
    ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    return (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)


# ---------------------------------------------------------------------------
# 上下文 / 环境辅助
# ---------------------------------------------------------------------------


def _make_env(
    tmp_path: Path,
    *,
    raw_bytes: bytes,
    suffix: str = ".glb",
    raw_key: str | None = None,
    source_kwargs: dict[str, Any] | None = None,
    target_kwargs: dict[str, Any] | None = None,
    settings_overrides: dict[str, Any] | None = None,
) -> tuple[Any, InMemoryRepository, FakeStorage, int, int, str]:
    settings = make_settings(tmp_path, **(settings_overrides or {}))
    repo = InMemoryRepository()
    source_id, target_id = 10, 20
    key = raw_key if raw_key is not None else f"raw/models/source{suffix}"
    upload = tmp_path / "raw-fixtures" / f"source{suffix}"
    upload.parent.mkdir(parents=True, exist_ok=True)
    upload.write_bytes(raw_bytes)
    storage = FakeStorage({key: upload})
    source: dict[str, Any] = {
        "category": "model_3d",
        "raw_key": key,
        "status": "ready",
        "srid": 4326,
        "bbox": SOURCE_BBOX,
        "center_lng": SOURCE_CENTER[0],
        "center_lat": SOURCE_CENTER[1],
        "center_alt": SOURCE_CENTER[2],
    }
    source.update(source_kwargs or {})
    repo.add_dataset(source_id, **source)
    target: dict[str, Any] = {
        "category": "model_3d",
        "raw_key": key,
        "status": "processing",
        "srid": 4326,
    }
    target.update(target_kwargs or {})
    repo.add_dataset(target_id, **target)
    return settings, repo, storage, source_id, target_id, key


def _make_context(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    source_id: int = 10,
    target_id: int = 20,
    params: dict[str, Any] | None = None,
    job_id: int = 1,
    cancel_event: threading.Event | None = None,
    job_dataset_id: int | None = None,
    dataset: Any = None,
    drop: tuple[str, ...] = (),
    progress_callback: Any = None,
) -> tuple[JobContext, list[int]]:
    event = cancel_event or threading.Event()
    job_params: dict[str, Any] = {"sourceDatasetId": source_id, "targetDatasetId": target_id}
    if params:
        job_params.update(params)
    for key in drop:
        job_params.pop(key, None)
    job = Job(
        id=job_id,
        dataset_id=target_id if job_dataset_id is None else job_dataset_id,
        job_type="convert_model_3d",
        queue="heavy",
        params_json=job_params,
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=dataset if dataset is not None else repo.dataset_state(target_id),
        settings=settings,
        repository=repo,
        storage=storage,
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress_callback or progress.append,
    )
    return ctx, progress


def _run(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    params: dict[str, Any] | None = None,
    source_id: int = 10,
    target_id: int = 20,
    **context_kwargs: Any,
) -> tuple[Any, JobContext, list[int]]:
    ctx, progress = _make_context(
        settings,
        repo,
        storage,
        source_id=source_id,
        target_id=target_id,
        params=params,
        **context_kwargs,
    )
    update = ConvertModel3DHandler().run(ctx)
    return update, ctx, progress


def _uploaded(storage: FakeStorage, target_id: int, relative: str) -> bytes:
    return storage.directory_uploads[("gis-models", f"models/{target_id}/{relative}")]


def _assert_monotonic_progress(progress: list[int]) -> None:
    assert progress, "必须上报进度"
    assert progress == sorted(progress), f"进度必须单调不减: {progress}"
    assert progress[0] == 5 and progress[-1] == 96, progress
    assert all(0 <= value <= 100 for value in progress)


# ---------------------------------------------------------------------------
# 注册与参数校验
# ---------------------------------------------------------------------------


def test_default_registry_registers_convert_model_3d() -> None:
    registry = build_default_registry()
    assert "convert_model_3d" in registry.job_types()
    handler = registry.get("convert_model_3d")
    assert isinstance(handler, ConvertModel3DHandler)
    assert handler.job_type == "convert_model_3d"


@pytest.mark.parametrize(
    "params",
    [
        {"targetFormat": "fbx"},
        {"targetFormat": None},
        {"targetFormat": ""},
        {"targetFormat": "   "},
        {"targetFormat": 123},
        {"targetFormat": ["glb"]},
        {"targetFormat": True},
        {"upAxis": "X"},
        {"upAxis": ""},
        {"upAxis": "  "},
        {"upAxis": "up"},
        {"upAxis": 1},
        {"upAxis": ["Z"]},
        {"scale": 0},
        {"scale": -1},
        {"scale": True},
        {"scale": False},
        {"scale": "2"},
        {"scale": "1.0"},
        {"scale": float("nan")},
        {"scale": float("inf")},
        {"scale": float("-inf")},
        {"scale": []},
        {"scale": None},
        {"draco": None},
        {"draco": "true"},
        {"draco": "false"},
        {"draco": 1},
        {"draco": 0},
        {"draco": []},
    ],
)
def test_invalid_param_values_rejected_before_any_io(
    tmp_path: Path, params: dict[str, Any]
) -> None:
    settings, repo, storage, source_id, target_id, _ = _make_env(tmp_path, raw_bytes=_glb_bytes())
    ctx, _ = _make_context(
        settings, repo, storage, source_id=source_id, target_id=target_id, params=params
    )
    with pytest.raises(HandlerError):
        ConvertModel3DHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


def test_draco_true_is_rejected_with_clear_message(tmp_path: Path) -> None:
    settings, repo, storage, source_id, target_id, _ = _make_env(tmp_path, raw_bytes=_glb_bytes())
    ctx, _ = _make_context(
        settings,
        repo,
        storage,
        source_id=source_id,
        target_id=target_id,
        params={"draco": True},
    )
    with pytest.raises(HandlerError) as excinfo:
        ConvertModel3DHandler().run(ctx)
    message = str(excinfo.value)
    assert "draco" in message.lower()
    assert "Draco" in message
    assert "draco=false" in message
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


def test_invalid_ids_missing_params_and_target_mismatch(tmp_path: Path) -> None:
    settings, repo, storage, source_id, target_id, _ = _make_env(tmp_path, raw_bytes=_glb_bytes())

    def expect_error(
        *,
        params: dict[str, Any] | None = None,
        drop: tuple[str, ...] = (),
        job_dataset_id: int | None = None,
        dataset: Any = None,
    ) -> None:
        ctx, _ = _make_context(
            settings,
            repo,
            storage,
            source_id=source_id,
            target_id=target_id,
            params=params,
            drop=drop,
            job_dataset_id=job_dataset_id,
            dataset=dataset,
        )
        with pytest.raises(HandlerError):
            ConvertModel3DHandler().run(ctx)

    expect_error(drop=("sourceDatasetId",))
    expect_error(drop=("targetDatasetId",))
    expect_error(params={"sourceDatasetId": 0})
    expect_error(params={"sourceDatasetId": -1})
    expect_error(params={"sourceDatasetId": "10"})
    expect_error(params={"sourceDatasetId": True})
    expect_error(params={"sourceDatasetId": 999})
    expect_error(params={"targetDatasetId": target_id + 1})
    expect_error(params={"targetDatasetId": "20"})
    expect_error(params={"targetDatasetId": True})
    expect_error(job_dataset_id=target_id + 1)
    target_state = repo.dataset_state(target_id)
    expect_error(dataset=replace(target_state, id=77))
    # target 类别错误
    repo.datasets[target_id].category = "vector"
    expect_error()
    repo.datasets[target_id].category = "model_3d"
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


def test_invalid_source_kind_raw_key_and_missing_source_rejected(tmp_path: Path) -> None:
    base = tmp_path / "base"
    settings, repo, storage, source_id, target_id, _ = _make_env(base, raw_bytes=_glb_bytes())
    ctx, _ = _make_context(settings, repo, storage, source_id=source_id, target_id=target_id)

    original_category = repo.datasets[source_id].category
    original_raw_key = repo.datasets[source_id].raw_key

    def expect_error() -> None:
        ctx, _ = _make_context(settings, repo, storage, source_id=source_id, target_id=target_id)
        with pytest.raises(HandlerError):
            ConvertModel3DHandler().run(ctx)

    # 源类别不是 model_3d
    repo.datasets[source_id].category = "vector"
    expect_error()
    repo.datasets[source_id].category = "imagery"
    expect_error()
    repo.datasets[source_id].category = original_category

    # 源 raw_key 缺失/空白/非法/不支持的扩展名
    for bad_key in (
        None,
        "",
        "   ",
        "../evil.glb",
        "raw/../evil.glb",
        "http://x/y.glb",
        "/abs.glb",
    ):
        repo.datasets[source_id].raw_key = bad_key
        expect_error()
    for bad_key in (
        "raw/models/source.fbx",
        "raw/models/source.ply",
        "raw/models/source.stl",
        "raw/models/source.obj.zip.bak",
        "raw/models/model_3d",
    ):
        repo.datasets[source_id].raw_key = bad_key
        expect_error()
    repo.datasets[source_id].raw_key = original_raw_key

    # 源数据集不存在（Repository 返回 None / 抛错）
    ctx, _ = _make_context(settings, repo, storage, source_id=999, target_id=target_id)
    with pytest.raises(HandlerError, match=r"不存在"):
        ConvertModel3DHandler().run(ctx)

    original_getter = repo.get_dataset

    def failing_getter(dataset_id: int) -> Any:
        if dataset_id == source_id:
            raise RuntimeError("db down")
        return original_getter(dataset_id)

    repo.get_dataset = failing_getter  # type: ignore[method-assign]
    expect_error()
    repo.get_dataset = original_getter  # type: ignore[method-assign]

    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


def test_invalid_params_json_mapping_rejected(tmp_path: Path) -> None:
    settings, repo, storage, source_id, target_id, _ = _make_env(tmp_path, raw_bytes=_glb_bytes())
    ctx, _ = _make_context(settings, repo, storage, source_id=source_id, target_id=target_id)
    ctx.job = Job(
        id=1,
        dataset_id=target_id,
        job_type="convert_model_3d",
        queue="heavy",
        params_json=["not", "a", "mapping"],  # type: ignore[arg-type]
    )
    with pytest.raises(HandlerError):
        ConvertModel3DHandler().run(ctx)
    assert storage.download_requests == []


# ---------------------------------------------------------------------------
# GLB 源 → 各目标格式
# ---------------------------------------------------------------------------


def test_glb_to_glb_roundtrip_and_target_writeback(tmp_path: Path) -> None:
    raw = _glb_bytes()
    settings, repo, storage, source_id, target_id, raw_key = _make_env(tmp_path, raw_bytes=raw)
    update, ctx, progress = _run(settings, repo, storage)
    artifact = f"models/{target_id}/model.glb"
    assert update.status == "ready"
    assert update.artifact_key == artifact
    assert update.bbox == SOURCE_BBOX
    assert (update.center_lng, update.center_lat, update.center_alt) == pytest.approx(SOURCE_CENTER)
    meta = update.meta_json or {}
    assert meta["kind"] == "model_3d"
    assert meta["generator"] == "convert_model_3d"
    assert meta["sourceDatasetId"] == source_id
    assert meta["targetDatasetId"] == target_id
    assert meta["sourceFormat"] == "glb"
    assert meta["targetFormat"] == "glb"
    assert meta["upAxis"] == "Y"
    assert meta["sourceUpAxis"] == "Y"
    assert meta["axisRotated"] is False
    assert meta["scale"] == 1.0
    assert meta["draco"] is False
    assert meta["vertexCount"] == 4
    assert meta["triangleCount"] == 2
    assert meta["meshCount"] == 1
    assert meta["primitiveCount"] == 1
    assert meta["materialCount"] == 1
    assert meta["fileCount"] == 1
    assert meta["fileFormats"] == ["glb"]
    assert meta["artifactKey"] == artifact
    assert "warnings" not in meta
    assert "tileCount" not in meta

    assert len(storage.directory_upload_calls) == 1
    call = storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-models"
    assert call["prefix"] == f"models/{target_id}"
    assert call["keys"] == [artifact]
    uploaded = _uploaded(storage, target_id, "model.glb")
    assert len(uploaded) == meta["totalBytes"]
    assert len(uploaded) == (ctx.output_dir / "convert" / "model.glb").stat().st_size

    gltf, binary = _parse_glb(uploaded)
    assert gltf["asset"]["version"] == "2.0"
    assert gltf["scene"] == 0 and gltf["scenes"][0]["nodes"] == [0]
    assert gltf["nodes"][0]["mesh"] == 0
    primitive = gltf["meshes"][0]["primitives"][0]
    assert primitive["mode"] == 4
    data = _primitive_data(gltf, binary)[0]
    assert _flat_positions(data["positions"]) == pytest.approx(
        _flat_positions(QUAD_POSITIONS), abs=1e-6
    )
    assert data["indices"] == QUAD_INDICES
    for normal in data["normals"]:
        assert normal == pytest.approx((0.0, 0.0, 1.0), abs=1e-6)
    position_accessor = gltf["accessors"][primitive["attributes"]["POSITION"]]
    assert position_accessor["min"] == pytest.approx([0.0, 0.0, 0.0])
    assert position_accessor["max"] == pytest.approx([2.0, 1.0, 0.0])
    material = gltf["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"]
    assert material == pytest.approx([0.2, 0.4, 0.6, 1.0], abs=1e-6)

    # 源数据集只读，目标 raw_key 保持源 Key。
    source_state = repo.dataset_state(source_id)
    assert source_state.status == "ready"
    assert source_state.artifact_key is None
    assert source_state.meta_json == {}
    assert source_state.bbox == SOURCE_BBOX
    assert repo.dataset_state(target_id).raw_key == raw_key
    assert storage.download_requests == [raw_key]
    _assert_monotonic_progress(progress)
    for expected in (5, 15, 25, 30, 35, 58, 64, 68, 70, 75, 95, 96):
        assert expected in progress, (expected, progress)


def test_glb_to_gltf_is_self_contained_data_uri(tmp_path: Path) -> None:
    raw = _glb_bytes()
    settings, repo, storage, _source_id, target_id, _ = _make_env(tmp_path, raw_bytes=raw)
    update, _, _ = _run(settings, repo, storage, params={"targetFormat": " GLTF "})
    artifact = f"models/{target_id}/model.gltf"
    assert update.artifact_key == artifact
    meta = update.meta_json or {}
    assert meta["targetFormat"] == "gltf"
    assert meta["sourceFormat"] == "glb"
    assert meta["fileFormats"] == ["gltf"]
    assert meta["fileCount"] == 1
    assert meta["upAxis"] == "Y"
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert meta["primitiveCount"] == 1 and meta["materialCount"] == 1 and meta["meshCount"] == 1
    call = storage.directory_upload_calls[0]
    assert call["keys"] == [artifact]
    text = _uploaded(storage, target_id, "model.gltf").decode("utf-8")
    gltf = json.loads(text)
    assert gltf["asset"]["version"] == "2.0"
    assert len(gltf["buffers"]) == 1
    buffer_entry = gltf["buffers"][0]
    uri = buffer_entry["uri"]
    assert uri.startswith("data:application/octet-stream;base64,")
    binary = base64.b64decode(uri.split(",", 1)[1], validate=True)
    assert len(binary) == buffer_entry["byteLength"]
    data = _primitive_data(gltf, binary)[0]
    assert _flat_positions(data["positions"]) == pytest.approx(
        _flat_positions(QUAD_POSITIONS), abs=1e-6
    )
    assert data["indices"] == QUAD_INDICES
    assert gltf["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"] == pytest.approx(
        list(QUAD_COLOR), abs=1e-6
    )
    # 自包含：上传目录只有 model.gltf，没有外部 .bin。
    assert sorted(
        path.name
        for path in (Path(storage.directory_upload_calls[0]["local_dir"])).rglob("*")
        if path.is_file()
    ) == ["model.gltf"]


def test_glb_to_obj_geometry_and_winding(tmp_path: Path) -> None:
    raw = _glb_bytes()
    settings, repo, storage, _source_id, target_id, _ = _make_env(tmp_path, raw_bytes=raw)
    update, _, _ = _run(settings, repo, storage, params={"targetFormat": "obj"})
    artifact = f"models/{target_id}/model.obj"
    assert update.artifact_key == artifact
    meta = update.meta_json or {}
    assert meta["targetFormat"] == "obj"
    assert meta["fileFormats"] == ["obj"]
    assert meta["fileCount"] == 1
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert any("OBJ" in warning for warning in meta.get("warnings", []))
    text = _uploaded(storage, target_id, "model.obj").decode("utf-8")
    parsed = _parse_obj(text)
    assert len(parsed["v"]) == meta["vertexCount"] == 4
    assert len(parsed["vn"]) == 4
    assert len(parsed["faces"]) == meta["triangleCount"] == 2
    assert _flat_positions(parsed["v"]) == pytest.approx(_flat_positions(QUAD_POSITIONS))
    for face in parsed["faces"]:
        assert len(face) == 3
        assert all(1 <= corner[0] <= 4 and 1 <= corner[1] <= 4 for corner in face)
        normal = _obj_triangle_normal(parsed["v"], face)
        assert normal[2] > 0.0, "保持逆时针/正面朝 +Z 绕序"
        for _, normal_index in face:
            assert parsed["vn"][normal_index - 1] == pytest.approx((0.0, 0.0, 1.0), abs=1e-6)
    assert parsed["faces"][0] == [(1, 1), (2, 2), (3, 3)]
    assert parsed["faces"][1] == [(1, 1), (3, 3), (4, 4)]
    assert "mtllib" not in text


def test_glb_to_3dtiles_single_model_tileset(tmp_path: Path) -> None:
    raw = _glb_bytes()
    settings, repo, storage, _source_id, target_id, _ = _make_env(tmp_path, raw_bytes=raw)
    update, _, progress = _run(settings, repo, storage, params={"targetFormat": "3DTILES"})
    artifact = f"models/{target_id}/tileset.json"
    assert update.artifact_key == artifact
    assert update.bbox == SOURCE_BBOX
    assert (update.center_lng, update.center_lat, update.center_alt) == pytest.approx(SOURCE_CENTER)
    meta = update.meta_json or {}
    assert meta["targetFormat"] == "3dtiles"
    assert meta["upAxis"] == "Y"
    assert meta["artifactKey"] == artifact and meta["tilesetKey"] == artifact
    assert meta["tileCount"] == 1
    assert meta["assetVersion"] == "1.1"
    assert meta["geometricError"] == 0.0
    assert meta["packagingMode"] == "single_model"
    assert meta["fileCount"] == 2
    assert meta["fileFormats"] == ["glb"]
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert "copy" not in meta

    call = storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-models"
    assert call["prefix"] == f"models/{target_id}"
    assert sorted(call["keys"]) == sorted([f"models/{target_id}/model.glb", artifact])
    tileset = json.loads(_uploaded(storage, target_id, "tileset.json").decode("utf-8"))
    assert tileset["asset"] == {"version": "1.1"}
    assert tileset["geometricError"] == 0.0
    root = tileset["root"]
    assert root["content"] == {"uri": "model.glb"}
    assert "children" not in root
    assert root["transform"] == pytest.approx(
        enu_to_ecef_transform(SOURCE_CENTER[0], SOURCE_CENTER[1], SOURCE_CENTER[2])
    )
    assert root["boundingVolume"]["region"] == pytest.approx(
        [
            math.radians(SOURCE_BBOX[0]),
            math.radians(SOURCE_BBOX[1]),
            math.radians(SOURCE_BBOX[2]),
            math.radians(SOURCE_BBOX[3]),
            SOURCE_CENTER[2] - 100.0,
            SOURCE_CENTER[2] + 100.0,
        ]
    )
    gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    data = _primitive_data(gltf, binary)[0]
    assert _flat_positions(data["positions"]) == pytest.approx(
        _flat_positions(QUAD_POSITIONS), abs=1e-6
    )
    _assert_monotonic_progress(progress)


# ---------------------------------------------------------------------------
# 缩放与上轴旋转
# ---------------------------------------------------------------------------


ROT_POSITIONS: list[tuple[float, float, float]] = [
    (1.0, 2.0, 3.0),
    (0.0, 0.0, 0.0),
    (0.0, 1.0, 0.0),
]
ROT_NORMALS: list[tuple[float, float, float]] = [
    (0.0, 0.0, 1.0),
    (0.0, 1.0, 0.0),
    (1.0, 0.0, 0.0),
]


def test_glb_scale_and_up_axis_to_glb(tmp_path: Path) -> None:
    raw = _glb_bytes(ROT_POSITIONS, normals=ROT_NORMALS, indices=[0, 1, 2])
    settings, repo, storage, _source_id, target_id, _ = _make_env(tmp_path, raw_bytes=raw)
    update, _, _ = _run(settings, repo, storage, params={"scale": 2.0, "upAxis": " z "})
    meta = update.meta_json or {}
    assert meta["upAxis"] == "Z"
    assert meta["sourceUpAxis"] == "Y"
    assert meta["axisRotated"] is True
    assert meta["scale"] == 2.0
    assert meta["vertexCount"] == 3 and meta["triangleCount"] == 1
    gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    data = _primitive_data(gltf, binary)[0]
    # Y-up -> Z-up: (x, y, z) -> (x, -z, y)；再乘 scale=2。
    assert _flat_positions(data["positions"]) == pytest.approx(
        [2.0, -6.0, 4.0, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0], abs=1e-5
    )
    assert _flat_positions(data["normals"]) == pytest.approx(
        [0.0, -1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0], abs=1e-5
    )
    # 绕序/朝向保持一致：旋转+均匀缩放后的三角法线与旋转后的法线同向。
    p0, p1, p2 = data["positions"]
    ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
    vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    cross = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
    assert cross[0] > 0 and cross[1] > 0 and abs(cross[2]) < 1e-5
    # 定位/bbox 不因几何缩放或旋转而改变。
    assert update.bbox == SOURCE_BBOX
    assert update.center_lng == pytest.approx(SOURCE_CENTER[0])


def test_glb_scale_and_up_axis_to_obj(tmp_path: Path) -> None:
    raw = _glb_bytes(ROT_POSITIONS, normals=ROT_NORMALS, indices=[0, 1, 2])
    settings, repo, storage, _source_id, target_id, _ = _make_env(tmp_path, raw_bytes=raw)
    _run(settings, repo, storage, params={"targetFormat": "obj", "scale": 2, "upAxis": "Z"})
    parsed = _parse_obj(_uploaded(storage, target_id, "model.obj").decode("utf-8"))
    assert _flat_positions(parsed["v"]) == pytest.approx(
        [2.0, -6.0, 4.0, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0], abs=1e-5
    )
    assert _flat_positions(parsed["vn"]) == pytest.approx(
        [0.0, -1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0], abs=1e-5
    )
    normal = _obj_triangle_normal(parsed["v"], parsed["faces"][0])
    assert normal[0] > 0 and normal[1] > 0 and abs(normal[2]) < 1e-5


def test_glb_scale_and_up_axis_to_3dtiles(tmp_path: Path) -> None:
    raw = _glb_bytes(ROT_POSITIONS, normals=ROT_NORMALS, indices=[0, 1, 2])
    settings, repo, storage, _source_id, target_id, _ = _make_env(tmp_path, raw_bytes=raw)
    update, _, _ = _run(
        settings,
        repo,
        storage,
        params={"targetFormat": "3dtiles", "scale": 2.0, "upAxis": "Z"},
    )
    meta = update.meta_json or {}
    assert meta["upAxis"] == "Z" and meta["sourceUpAxis"] == "Y"
    assert meta["axisRotated"] is True
    tileset = json.loads(_uploaded(storage, target_id, "tileset.json").decode("utf-8"))
    assert tileset["asset"]["version"] == "1.1"
    assert tileset["asset"]["gltfUpAxis"] == "Z"
    assert tileset["root"]["content"] == {"uri": "model.glb"}
    gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    assert _flat_positions(_primitive_data(gltf, binary)[0]["positions"]) == pytest.approx(
        [2.0, -6.0, 4.0, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0], abs=1e-5
    )


def test_glb_scale_only_does_not_rotate(tmp_path: Path) -> None:
    raw = _glb_bytes(ROT_POSITIONS, normals=ROT_NORMALS, indices=[0, 1, 2])
    settings, repo, storage, _source_id, target_id, _ = _make_env(tmp_path, raw_bytes=raw)
    update, _, _ = _run(settings, repo, storage, params={"scale": 0.5})
    meta = update.meta_json or {}
    assert meta["upAxis"] == "Y" and meta["axisRotated"] is False and meta["scale"] == 0.5
    gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    assert _flat_positions(_primitive_data(gltf, binary)[0]["positions"]) == pytest.approx(
        [0.5, 1.0, 1.5, 0.0, 0.0, 0.0, 0.0, 0.5, 0.0], abs=1e-6
    )


# ---------------------------------------------------------------------------
# OBJ 源
# ---------------------------------------------------------------------------


def test_obj_input_fan_negative_indices_and_explicit_normals(tmp_path: Path) -> None:
    obj_text = "\n".join(
        [
            "# pentagon with v/vt/vn, negative indices and a non-planar fan",
            "v 0 0 0",
            "v 2 0 0",
            "v 2.5 1 0",
            "v 1 2 0",
            "v -0.5 1 0",
            "vt 0 0",
            "vt 1 0",
            "vt 1 1",
            "vt 0.5 1.5",
            "vt 0 1",
            "vn 0 0 1",
            "f -5/1/1 -4/2/1 -3/3/1 -2/4/1 -1/5/1",
        ]
    )
    base = tmp_path / "explicit"
    settings, repo, storage, _source_id, target_id, _ = _make_env(
        base, raw_bytes=obj_text.encode("utf-8"), suffix=".obj"
    )
    update, _, _ = _run(settings, repo, storage)
    meta = update.meta_json or {}
    assert meta["sourceFormat"] == "obj" and meta["targetFormat"] == "glb"
    # 5 边形扇形三角化为 3 个三角形；同一 (v, vn) 复用时保持 5 个共享顶点。
    assert meta["vertexCount"] == 5
    assert meta["triangleCount"] == 3
    assert meta["materialCount"] == 1
    assert meta["upAxis"] == "Y"
    gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    data = _primitive_data(gltf, binary)[0]
    assert data["indices"] == [0, 1, 2, 0, 2, 3, 0, 3, 4]
    assert _flat_positions(data["positions"]) == pytest.approx(
        [0, 0, 0, 2, 0, 0, 2.5, 1, 0, 1, 2, 0, -0.5, 1, 0]
    )
    assert _flat_positions(data["normals"]) == pytest.approx([0.0, 0.0, 1.0] * 5, abs=1e-6)

    # 无显式法线的四边形：共享 4 个顶点、2 个三角形、自动计算法线。
    quad_obj = "v 0 0 0\nv 2 0 0\nv 2 1 0\nv 0 1 0\nf 1 2 3 4\n"
    base2 = tmp_path / "plain"
    settings2, repo2, storage2, _, target2, _ = _make_env(
        base2, raw_bytes=quad_obj.encode("utf-8"), suffix=".obj"
    )
    update2, _, _ = _run(settings2, repo2, storage2)
    meta2 = update2.meta_json or {}
    assert meta2["vertexCount"] == 4 and meta2["triangleCount"] == 2
    gltf2, binary2 = _parse_glb(_uploaded(storage2, target2, "model.glb"))
    data2 = _primitive_data(gltf2, binary2)[0]
    assert data2["indices"] == [0, 1, 2, 0, 2, 3]
    assert _flat_positions(data2["normals"]) == pytest.approx([0.0, 0.0, 1.0] * 4, abs=1e-6)


def test_obj_in_zip_parses_mtl_kd_and_groups_by_material(tmp_path: Path) -> None:
    obj_text = "\n".join(
        [
            "mtllib mat.mtl",
            "o two_materials",
            "v 0 0 0",
            "v 2 0 0",
            "v 2 1 0",
            "v 0 1 0",
            "vn 0 0 1",
            "usemtl red",
            "f 1//1 2//1 3//1",
            "usemtl blue",
            "f 1//1 3//1 4//1",
        ]
    )
    mtl_text = "newmtl red\nKd 1 0 0\nnewmtl blue\nKd 0 0.5 1\n"
    archive = _zip_bytes(
        {"model.obj": obj_text.encode("utf-8"), "mat.mtl": mtl_text.encode("utf-8")}
    )
    settings, repo, storage, _source_id, target_id, _ = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update, _, _ = _run(settings, repo, storage)
    meta = update.meta_json or {}
    assert meta["sourceFormat"] == "obj"
    assert meta["triangleCount"] == 2
    assert meta["primitiveCount"] == 2
    assert meta["materialCount"] == 2
    assert meta["vertexCount"] == 6
    assert "warnings" not in meta
    gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    primitives = _primitive_data(gltf, binary)
    assert len(primitives) == 2
    colors = [
        tuple(gltf["materials"][item["material"]]["pbrMetallicRoughness"]["baseColorFactor"])
        for item in primitives
    ]
    assert colors[0] == pytest.approx((1.0, 0.0, 0.0, 1.0), abs=1e-6)
    assert colors[1] == pytest.approx((0.0, 0.5, 1.0, 1.0), abs=1e-6)
    assert [item["indices"] for item in primitives] == [[0, 1, 2], [0, 1, 2]]
    all_positions = [point for item in primitives for point in item["positions"]]
    assert _flat_positions(all_positions) == pytest.approx(
        [0, 0, 0, 2, 0, 0, 2, 1, 0, 0, 0, 0, 2, 1, 0, 0, 1, 0]
    )


def test_obj_raw_with_mtllib_uses_default_material_and_warns(tmp_path: Path) -> None:
    obj_text = "mtllib missing.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nusemtl unknown\nf 1 2 3\n"
    settings, repo, storage, _source_id, target_id, _ = _make_env(
        tmp_path, raw_bytes=obj_text.encode("utf-8"), suffix=".obj"
    )
    update, _, _ = _run(settings, repo, storage)
    meta = update.meta_json or {}
    assert meta["vertexCount"] == 3 and meta["triangleCount"] == 1
    warnings = meta.get("warnings", [])
    assert any("MTL" in warning or "材质" in warning for warning in warnings), warnings
    gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    data = _primitive_data(gltf, binary)[0]
    color = gltf["materials"][data["material"]]["pbrMetallicRoughness"]["baseColorFactor"]
    assert color == pytest.approx([1.0, 1.0, 1.0, 1.0])


@pytest.mark.parametrize(
    "obj_text",
    [
        "v 0 0 0\nv 1 0 0\nv 0 1 0\n",  # 没有面
        "f 1 2 3\n",  # 没有顶点
        "v 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n",  # v 少分量
        "v a b c\nv 1 0 0\nv 0 1 0\nf 1 2 3\n",  # 非数值
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2\n",  # 面少于 3 个顶点
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 9\n",  # 正向越界
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nf -1 -2 -9\n",  # 负向越界
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 0 1 2\n",  # 索引 0 非法
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3/1/9\n",  # 法线索引越界
        "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1/1/1/1 2 3\n",  # 索引段过多
        "vt 0 0\nvn 0 0\nf 1\n",  # vn 少分量
    ],
)
def test_malformed_obj_and_mtl_rejected(tmp_path: Path, obj_text: str) -> None:
    settings, repo, storage, _source_id, _target_id, _ = _make_env(
        tmp_path, raw_bytes=obj_text.encode("utf-8"), suffix=".obj"
    )
    with pytest.raises(HandlerError):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []


def test_obj_zip_mtllib_path_traversal_rejected(tmp_path: Path) -> None:
    obj_text = "mtllib ../outside.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
    archive = _zip_bytes(
        {"model.obj": obj_text.encode("utf-8"), "outside.mtl": b"newmtl x\nKd 1 0 0\n"}
    )
    settings, repo, storage, _source_id, _target_id, _ = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    with pytest.raises(HandlerError, match=r"mtllib|解包|穿越|越出"):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []


# ---------------------------------------------------------------------------
# GLTF 源
# ---------------------------------------------------------------------------


def test_gltf_input_data_uri_and_relative_buffers_in_zip(tmp_path: Path) -> None:
    doc, binary = _single_primitive_doc(
        QUAD_POSITIONS, normals=QUAD_NORMALS, indices=QUAD_INDICES, color=QUAD_COLOR
    )
    # 1) 单文件 .gltf：buffer 为 data URI
    raw_gltf = _gltf_bytes(doc, binary)
    base1 = tmp_path / "data-uri"
    settings, repo, storage, _source_id, target_id, _ = _make_env(
        base1, raw_bytes=raw_gltf, suffix=".gltf"
    )
    update, _, _ = _run(settings, repo, storage)
    meta = update.meta_json or {}
    assert meta["sourceFormat"] == "gltf"
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    gltf, binary_out = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    assert _flat_positions(_primitive_data(gltf, binary_out)[0]["positions"]) == pytest.approx(
        _flat_positions(QUAD_POSITIONS)
    )

    # 2) ZIP 内 .gltf + 相对 mesh.bin + 存在的相对贴图（贴图被忽略但不报错）
    doc_with_image = json.loads(json.dumps(doc))
    doc_with_image["images"] = [{"uri": "./textures/skin.png"}]
    archive = _zip_bytes(
        {
            "scene/model.gltf": _gltf_bytes(doc_with_image, binary, buffer_uri="./mesh.bin"),
            "scene/mesh.bin": binary,
            "scene/textures/skin.png": b"\x89PNG\r\n\x1a\n",
        }
    )
    base2 = tmp_path / "zip-relative"
    settings2, repo2, storage2, _, _target2, _ = _make_env(
        base2, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update2, _, _ = _run(settings2, repo2, storage2)
    meta2 = update2.meta_json or {}
    assert meta2["sourceFormat"] == "gltf"
    assert meta2["vertexCount"] == 4 and meta2["triangleCount"] == 2
    assert not any("贴图" in warning for warning in meta2.get("warnings", []))


def test_gltf_zip_relative_buffer_traversal_and_missing_rejected(tmp_path: Path) -> None:
    doc, binary = _single_primitive_doc(QUAD_POSITIONS, normals=QUAD_NORMALS)
    cases = [
        (
            "../outside.bin",
            {
                "model.gltf": _gltf_bytes(doc, binary, buffer_uri="../outside.bin"),
                "outside.bin": binary,
            },
        ),
        (
            "sub/../../outside.bin",
            {"model.gltf": _gltf_bytes(doc, binary, buffer_uri="sub/../../outside.bin")},
        ),
        ("/abs/mesh.bin", {"model.gltf": _gltf_bytes(doc, binary, buffer_uri="/abs/mesh.bin")}),
        (
            "http://evil.example/mesh.bin",
            {"model.gltf": _gltf_bytes(doc, binary, buffer_uri="http://evil.example/mesh.bin")},
        ),
        (
            "file:///C:/secret.bin",
            {"model.gltf": _gltf_bytes(doc, binary, buffer_uri="file:///C:/secret.bin")},
        ),
        ("missing.bin", {"model.gltf": _gltf_bytes(doc, binary, buffer_uri="missing.bin")}),
    ]
    for index, (name, files) in enumerate(cases):
        base = tmp_path / f"case-{index}"
        archive = _zip_bytes(files)
        settings, repo, storage, _, _, _ = _make_env(
            base, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
        )
        with pytest.raises(HandlerError):
            _run(settings, repo, storage)
        assert storage.directory_upload_calls == [], name


def test_gltf_raw_single_rejects_relative_buffers_and_images(tmp_path: Path) -> None:
    doc, binary = _single_primitive_doc(QUAD_POSITIONS, normals=QUAD_NORMALS)
    # 单 .gltf 没有解包根目录：相对 buffer 文件即使名字普通也拒绝。
    base = tmp_path / "relative"
    settings, repo, storage, _, _, _ = _make_env(
        base,
        raw_bytes=_gltf_bytes(doc, binary, buffer_uri="mesh.bin"),
        suffix=".gltf",
    )
    with pytest.raises(HandlerError, match=r"data:|外部|相对"):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize(
    "bad_uri",
    [
        "http://evil.example/mesh.bin",
        "https://evil.example/mesh.bin",
        "file:///etc/passwd",
        "../outside.bin",
        "a/../../outside.bin",
        "/etc/passwd",
        "..\\outside.bin",
        "mesh.bin?x=1",
        "mesh.bin#frag",
    ],
)
def test_gltf_external_absolute_and_traversal_buffer_uris_rejected(
    tmp_path: Path, bad_uri: str
) -> None:
    doc, binary = _single_primitive_doc(QUAD_POSITIONS, normals=QUAD_NORMALS)
    raw = _gltf_bytes(doc, binary, buffer_uri=bad_uri)
    settings, repo, storage, _, _, _ = _make_env(tmp_path, raw_bytes=raw, suffix=".gltf")
    with pytest.raises(HandlerError):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize(
    "bad_uri",
    [
        "http://evil.example/tex.png",
        "https://evil.example/tex.png",
        "file:///etc/passwd",
        "../outside.png",
        "/abs/tex.png",
        "textures/../../outside.png",
        "..\\tex.png",
    ],
)
def test_gltf_external_absolute_and_traversal_image_uris_rejected(
    tmp_path: Path, bad_uri: str
) -> None:
    doc, binary = _single_primitive_doc(QUAD_POSITIONS, normals=QUAD_NORMALS)
    doc["images"] = [{"uri": bad_uri}]
    raw = _gltf_bytes(doc, binary)
    settings, repo, storage, _, _, _ = _make_env(tmp_path, raw_bytes=raw, suffix=".gltf")
    with pytest.raises(HandlerError):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []


def test_gltf_node_trs_and_matrix_transforms(tmp_path: Path) -> None:
    positions = [(1.0, 0.0, 0.0), (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
    normals = [(0.0, 0.0, 1.0)] * 3
    doc, binary = _single_primitive_doc(positions, normals=normals, indices=[0, 1, 2], color=None)
    # 子节点：scale 2 -> 绕 Z 轴旋转 90° -> 平移 (1,2,3)；父节点再平移 (0,10,0)。
    doc["nodes"] = [
        {"children": [1], "translation": [0.0, 10.0, 0.0]},
        {
            "mesh": 0,
            "translation": [1.0, 2.0, 3.0],
            "rotation": [0.0, 0.0, math.sin(math.pi / 4), math.cos(math.pi / 4)],
            "scale": [2.0, 2.0, 2.0],
        },
    ]
    doc["scenes"] = [{"nodes": [0]}]
    doc["scene"] = 0
    raw = _make_glb_bytes(doc, binary)
    base1 = tmp_path / "trs"
    settings, repo, storage, _, target_id, _ = _make_env(base1, raw_bytes=raw)
    update, _, _ = _run(settings, repo, storage)
    meta = update.meta_json or {}
    assert meta["vertexCount"] == 3 and meta["triangleCount"] == 1
    gltf, binary_out = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    data = _primitive_data(gltf, binary_out)[0]
    assert _flat_positions(data["positions"]) == pytest.approx(
        [1.0, 14.0, 3.0, 1.0, 12.0, 3.0, -1.0, 12.0, 3.0], abs=1e-5
    )
    assert _flat_positions(data["normals"]) == pytest.approx([0.0, 0.0, 1.0] * 3, abs=1e-5)

    # matrix（列主序）：diag(2,1,1) + 平移 (5,0,0)
    doc2, binary2 = _single_primitive_doc(positions, normals=normals, indices=[0, 1, 2], color=None)
    doc2["nodes"] = [
        {
            "mesh": 0,
            "matrix": [
                2.0,
                0.0,
                0.0,
                0.0,
                0.0,
                1.0,
                0.0,
                0.0,
                0.0,
                0.0,
                1.0,
                0.0,
                5.0,
                0.0,
                0.0,
                1.0,
            ],
        }
    ]
    doc2["scenes"] = [{"nodes": [0]}]
    doc2["scene"] = 0
    raw2 = _make_glb_bytes(doc2, binary2)
    base2 = tmp_path / "matrix"
    settings2, repo2, storage2, _, target2, _ = _make_env(base2, raw_bytes=raw2)
    _run(settings2, repo2, storage2)
    gltf2, binary_out2 = _parse_glb(_uploaded(storage2, target2, "model.glb"))
    data2 = _primitive_data(gltf2, binary_out2)[0]
    assert _flat_positions(data2["positions"]) == pytest.approx(
        [7.0, 0.0, 0.0, 5.0, 0.0, 0.0, 5.0, 1.0, 0.0], abs=1e-5
    )
    assert _flat_positions(data2["normals"]) == pytest.approx([0.0, 0.0, 1.0] * 3, abs=1e-5)


def test_gltf_byte_stride_normalized_normals_and_byte_indices(tmp_path: Path) -> None:
    positions = [(1.0, 2.0, 3.0), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]
    raw_binary = bytearray()
    for x, y, z in positions:
        # 每个顶点 24 字节：3f 位置 + 3h 归一化法线(0,0,32767) + 6 字节填充。
        raw_binary += struct.pack("<3f3h6x", x, y, z, 0, 0, 32767)
    raw_binary += struct.pack("<3B", 0, 1, 2)
    binary = bytes(raw_binary)
    doc: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1}, "indices": 2, "mode": 4}]}
        ],
        "accessors": [
            {"bufferView": 0, "byteOffset": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
            {
                "bufferView": 0,
                "byteOffset": 12,
                "componentType": 5122,
                "normalized": True,
                "count": 3,
                "type": "VEC3",
            },
            {"bufferView": 1, "componentType": 5121, "count": 3, "type": "SCALAR"},
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 72, "byteStride": 24, "target": 34962},
            {"buffer": 0, "byteOffset": 72, "byteLength": 3, "target": 34963},
        ],
        "buffers": [{"byteLength": len(binary)}],
    }
    raw = _gltf_bytes(doc, binary)
    base = tmp_path
    settings, repo, storage, _, target_id, _ = _make_env(base, raw_bytes=raw, suffix=".gltf")
    update, _, _ = _run(settings, repo, storage)
    meta = update.meta_json or {}
    assert meta["vertexCount"] == 3 and meta["triangleCount"] == 1
    gltf, binary_out = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    data = _primitive_data(gltf, binary_out)[0]
    assert _flat_positions(data["positions"]) == pytest.approx(
        [1.0, 2.0, 3.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    )
    assert data["indices"] == [0, 1, 2]
    assert _flat_positions(data["normals"]) == pytest.approx([0.0, 0.0, 1.0] * 3, abs=1e-6)
    # 16 位/32 位索引也能被解析。
    for component_type in (5121, 5123, 5125):
        raw2 = _glb_bytes(
            QUAD_POSITIONS,
            normals=QUAD_NORMALS,
            indices=QUAD_INDICES,
            index_component_type=component_type,
        )
        sub = tmp_path / f"idx-{component_type}"
        settings2, repo2, storage2, _, _target2, _ = _make_env(sub, raw_bytes=raw2)
        update2, _, _ = _run(settings2, repo2, storage2)
        assert update2.meta_json["triangleCount"] == 2


def test_gltf_multiple_primitives_materials_and_non_indexed(tmp_path: Path) -> None:
    binary = bytearray()
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    quad = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]
    tri = [(5.0, 0.0, 0.0), (6.0, 0.0, 0.0), (5.0, 1.0, 0.0)]
    flat_quad = [component for point in quad for component in point]
    view = _add_view(binary, views, struct.pack("<12f", *flat_quad), 34962)
    accessors.append({"bufferView": view, "componentType": 5126, "count": 4, "type": "VEC3"})
    index_view = _add_view(binary, views, struct.pack("<6H", 0, 1, 2, 0, 2, 3), 34963)
    accessors.append(
        {"bufferView": index_view, "componentType": 5123, "count": 6, "type": "SCALAR"}
    )
    flat_tri = [component for point in tri for component in point]
    tri_view = _add_view(binary, views, struct.pack("<9f", *flat_tri), 34962)
    accessors.append({"bufferView": tri_view, "componentType": 5126, "count": 3, "type": "VEC3"})
    doc: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {"attributes": {"POSITION": 0}, "indices": 1, "material": 0, "mode": 4},
                    {"attributes": {"POSITION": 2}, "material": 1, "mode": 4},
                ]
            }
        ],
        "materials": [
            {"name": "red", "pbrMetallicRoughness": {"baseColorFactor": [1.0, 0.0, 0.0, 1.0]}},
            {"name": "blue", "pbrMetallicRoughness": {"baseColorFactor": [0.0, 0.0, 1.0, 1.0]}},
        ],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(binary)}],
    }
    raw = _gltf_bytes(doc, bytes(binary))
    base = tmp_path / "gltf"
    settings, repo, storage, _, target_id, _ = _make_env(base, raw_bytes=raw, suffix=".gltf")
    update, _, _ = _run(settings, repo, storage)
    meta = update.meta_json or {}
    assert meta["vertexCount"] == 7
    assert meta["triangleCount"] == 3
    assert meta["meshCount"] == 1
    assert meta["primitiveCount"] == 2
    assert meta["materialCount"] == 2
    gltf, binary_out = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    primitives = _primitive_data(gltf, binary_out)
    assert len(primitives) == 2
    assert [len(item["positions"]) for item in primitives] == [4, 3]
    assert [item["indices"] for item in primitives] == [[0, 1, 2, 0, 2, 3], [0, 1, 2]]
    colors = [
        tuple(gltf["materials"][item["material"]]["pbrMetallicRoughness"]["baseColorFactor"])
        for item in primitives
    ]
    assert colors[0] == pytest.approx((1.0, 0.0, 0.0, 1.0), abs=1e-6)
    assert colors[1] == pytest.approx((0.0, 0.0, 1.0, 1.0), abs=1e-6)
    # 两个图元都缺失 NORMAL，按各自三角形计算法线。
    assert _flat_positions(primitives[0]["normals"]) == pytest.approx([0.0, 0.0, 1.0] * 4, abs=1e-6)
    assert _flat_positions(primitives[1]["normals"]) == pytest.approx([0.0, 0.0, 1.0] * 3, abs=1e-6)

    # 同一源转 OBJ：合并顶点/法线，第二图元面索引整体偏移 4。
    sub = tmp_path / "obj"
    settings2, repo2, storage2, _, target2, _ = _make_env(sub, raw_bytes=raw, suffix=".gltf")
    update2, _, _ = _run(settings2, repo2, storage2, params={"targetFormat": "obj"})
    meta2 = update2.meta_json or {}
    assert meta2["vertexCount"] == 7 and meta2["triangleCount"] == 3
    parsed = _parse_obj(_uploaded(storage2, target2, "model.obj").decode("utf-8"))
    assert len(parsed["v"]) == 7 and len(parsed["vn"]) == 7
    assert len(parsed["faces"]) == 3
    assert parsed["faces"][2] == [(5, 5), (6, 6), (7, 7)]


def _glb_raw_mutations() -> list[tuple[str, bytes]]:
    raw = _glb_bytes()
    return [
        ("bad-magic", b"NOPE" + raw[4:]),
        ("bad-version", raw[:4] + struct.pack("<I", 1) + raw[8:]),
        ("bad-length", raw[:8] + struct.pack("<I", len(raw) + 8) + raw[12:]),
        ("truncated", raw[:-8]),
        ("too-short", raw[:8]),
        ("garbage", b"not a glb at all"),
    ]


@pytest.mark.parametrize(("name", "raw"), _glb_raw_mutations())
def test_malformed_glb_rejected_before_upload(tmp_path: Path, name: str, raw: bytes) -> None:
    settings, repo, storage, _, _, _ = _make_env(tmp_path / name, raw_bytes=raw)
    with pytest.raises(HandlerError):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []


def _malformed_gltf_cases() -> list[tuple[str, bytes]]:
    doc, binary = _single_primitive_doc(QUAD_POSITIONS, normals=QUAD_NORMALS)
    cases: list[tuple[str, bytes]] = []
    bad_version = json.loads(json.dumps(doc))
    bad_version["asset"]["version"] = "1.0"
    cases.append(("version-1", _gltf_bytes(bad_version, binary)))
    missing_version = json.loads(json.dumps(doc))
    missing_version["asset"] = {}
    cases.append(("missing-version", _gltf_bytes(missing_version, binary)))
    cases.append(("invalid-json", b"{not json"))
    cases.append(("top-level-array", b"[]"))
    # 声明的 buffer 长度大于实际 data URI 数据
    short_doc = json.loads(json.dumps(doc))
    cases.append(
        (
            "short-buffer",
            json.dumps(
                {
                    **short_doc,
                    "buffers": [
                        {
                            "byteLength": len(binary) + 16,
                            "uri": "data:application/octet-stream;base64,"
                            + base64.b64encode(binary).decode("ascii"),
                        }
                    ],
                }
            ).encode("utf-8"),
        )
    )
    # 缺少 buffers（accessor 无数据）
    no_buffer = json.loads(json.dumps(doc))
    no_buffer.pop("buffers")
    cases.append(("missing-buffer", json.dumps(no_buffer).encode("utf-8")))
    # accessor 越界（count 过大）
    big_count = json.loads(json.dumps(doc))
    big_count["accessors"][0]["count"] = 500
    cases.append(("accessor-count-oob", _gltf_bytes(big_count, binary)))
    # accessor 指向不存在的 bufferView
    bad_view = json.loads(json.dumps(doc))
    bad_view["accessors"][0]["bufferView"] = 99
    cases.append(("accessor-view-oob", _gltf_bytes(bad_view, binary)))
    # 索引越界
    doc_bad_index, bin_bad_index = _single_primitive_doc(
        QUAD_POSITIONS, normals=QUAD_NORMALS, indices=[0, 1, 2, 0, 2, 99]
    )
    cases.append(("index-oob", _gltf_bytes(doc_bad_index, bin_bad_index)))
    # indices 数量不是 3 的倍数
    doc_bad_tri, bin_bad_tri = _single_primitive_doc(
        QUAD_POSITIONS, normals=QUAD_NORMALS, indices=[0, 1, 2, 0]
    )
    cases.append(("index-count", _gltf_bytes(doc_bad_tri, bin_bad_tri)))
    # 缺少 POSITION 属性
    no_pos = json.loads(json.dumps(doc))
    no_pos["meshes"][0]["primitives"][0]["attributes"] = {}
    cases.append(("missing-position", _gltf_bytes(no_pos, binary)))
    # 参考不存在的材质
    bad_material = json.loads(json.dumps(doc))
    bad_material["meshes"][0]["primitives"][0]["material"] = 5
    cases.append(("bad-material", _gltf_bytes(bad_material, binary)))
    # sparse accessor 不支持
    sparse = json.loads(json.dumps(doc))
    sparse["accessors"][0]["sparse"] = {
        "count": 1,
        "indices": {"bufferView": 0, "componentType": 5123},
        "values": {"bufferView": 0},
    }
    cases.append(("sparse", _gltf_bytes(sparse, binary)))
    return cases


@pytest.mark.parametrize(("name", "raw"), _malformed_gltf_cases())
def test_malformed_gltf_rejected_before_upload(tmp_path: Path, name: str, raw: bytes) -> None:
    settings, repo, storage, _, _, _ = _make_env(tmp_path / name, raw_bytes=raw, suffix=".gltf")
    with pytest.raises(HandlerError):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []


def test_gltf_draco_and_non_triangle_mode_rejected(tmp_path: Path) -> None:
    doc, binary = _single_primitive_doc(QUAD_POSITIONS, normals=QUAD_NORMALS)
    # 源使用 Draco 压缩扩展
    draco = json.loads(json.dumps(doc))
    draco["extensionsRequired"] = ["KHR_draco_mesh_compression"]
    base1 = tmp_path / "draco"
    settings, repo, storage, _, _, _ = _make_env(
        base1, raw_bytes=_gltf_bytes(draco, binary), suffix=".gltf"
    )
    with pytest.raises(HandlerError, match=r"Draco|draco"):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []

    # 非三角形图元（mode=5 triangle strip / mode=1 lines）
    for mode in (1, 5, 6, 0):
        mode_doc = json.loads(json.dumps(doc))
        mode_doc["meshes"][0]["primitives"][0]["mode"] = mode
        base = tmp_path / f"mode-{mode}"
        settings2, repo2, storage2, _, _, _ = _make_env(
            base, raw_bytes=_gltf_bytes(mode_doc, binary), suffix=".gltf"
        )
        with pytest.raises(HandlerError, match=r"mode|TRIANGLES"):
            _run(settings2, repo2, storage2)
        assert storage2.directory_upload_calls == []


# ---------------------------------------------------------------------------
# ZIP：独立模型、Zip Slip、空包/无支持内容
# ---------------------------------------------------------------------------


def test_zip_standalone_glb_prefers_model_glb(tmp_path: Path) -> None:
    other = _glb_bytes(
        [(9.0, 9.0, 9.0), (10.0, 9.0, 9.0), (9.0, 10.0, 9.0)],
        normals=[(0.0, 1.0, 0.0)] * 3,
        indices=[0, 1, 2],
        color=(1.0, 0.0, 0.0, 1.0),
    )
    archive = _zip_bytes(
        {
            "aaa/other.glb": other,
            "nested/pkg/model.glb": _glb_bytes(),
            "README.txt": b"not a model",
        }
    )
    settings, repo, storage, _, target_id, _ = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update, _, _ = _run(settings, repo, storage)
    meta = update.meta_json or {}
    assert meta["sourceFormat"] == "glb"
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    assert _flat_positions(_primitive_data(gltf, binary)[0]["positions"]) == pytest.approx(
        _flat_positions(QUAD_POSITIONS)
    )
    assert update.bbox == SOURCE_BBOX


def test_zip_without_supported_model_rejected(tmp_path: Path) -> None:
    archive = _zip_bytes({"README.txt": b"hi", "data/points.pnts": b"pnts", "mesh.xyz": b"x"})
    settings, repo, storage, _, _, _ = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    with pytest.raises(HandlerError, match=r"未找到|不支持"):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize("member", ["../evil.glb", "..\\evil.glb", "/abs/evil.glb", "C:/evil.glb"])
def test_zip_path_traversal_and_absolute_members_rejected(tmp_path: Path, member: str) -> None:
    archive = _zip_bytes({member: _glb_bytes(), "model.glb": _glb_bytes()})
    settings, repo, storage, _, _, _ = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    with pytest.raises(HandlerError, match=r"解包|ZIP"):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []
    job_dir = settings.work_dir / "job_1"
    assert not (job_dir / "input" / "evil.glb").exists()
    assert not (job_dir / "evil.glb").exists()
    assert not (tmp_path / "evil.glb").exists()


def test_zip_empty_archive_rejected(tmp_path: Path) -> None:
    archive = _zip_bytes({})
    settings, repo, storage, _, _, _ = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    with pytest.raises(HandlerError, match=r"为空|解包"):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []


# ---------------------------------------------------------------------------
# 3D Tiles 源：复制路径 / 提取转换 / 内容规则
# ---------------------------------------------------------------------------


def _tileset_zip(
    *,
    wrapper: str = "pkg/",
    asset_extra: dict[str, Any] | None = None,
    contents: str | list[str] = "tiles/0.b3dm",
    bounding: Any = "default",
    geometric_error: float = 10.0,
    files: dict[str, bytes] | None = None,
    tileset_override: dict[str, Any] | None = None,
) -> tuple[bytes, dict[str, bytes]]:
    tileset = (
        tileset_override
        if tileset_override is not None
        else _tileset_doc(
            contents,
            asset_extra=asset_extra,
            bounding=bounding,
            geometric_error=geometric_error,
        )
    )
    payload: dict[str, bytes] = {
        f"{wrapper}tileset.json": json.dumps(tileset).encode("utf-8"),
    }
    if files:
        payload.update({f"{wrapper}{name}": data for name, data in files.items()})
    return _zip_bytes(payload), payload


def test_3dtiles_zip_copy_path_preserves_package(tmp_path: Path) -> None:
    embedded = _glb_bytes()
    b3dm = _make_b3dm(embedded)
    archive, payload = _tileset_zip(files={"tiles/0.b3dm": b3dm}, contents="tiles/0.b3dm")
    settings, repo, storage, _source_id, target_id, _ = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update, _, progress = _run(settings, repo, storage, params={"targetFormat": "3dtiles"})
    artifact = f"models/{target_id}/tileset.json"
    assert update.artifact_key == artifact
    # 复制路径优先采用 tileset region 解析出的范围/中心。
    assert update.bbox == pytest.approx((116.45, 39.45, 116.55, 39.55))
    assert (update.center_lng, update.center_lat, update.center_alt) == pytest.approx(
        (116.5, 39.5, 25.0)
    )
    meta = update.meta_json or {}
    assert meta["sourceFormat"] == "3dtiles"
    assert meta["targetFormat"] == "3dtiles"
    assert meta["upAxis"] == "Y" and meta["sourceUpAxis"] == "Y"
    assert meta["axisRotated"] is False
    assert meta["scale"] == 1.0
    assert meta["copy"] is True
    assert meta["packagingMode"] == "package_copy"
    assert meta["tileCount"] == 1
    assert meta["sourceTileCount"] == 1
    assert meta["fileFormats"] == ["b3dm", "json"]
    assert meta["fileCount"] == 2
    assert meta["totalBytes"] == len(b3dm) + len(payload["pkg/tileset.json"])
    assert meta["artifactKey"] == artifact and meta["tilesetKey"] == artifact
    assert meta["assetVersion"] == "1.0"
    assert meta["geometricError"] == 10.0
    assert meta["modelFileCount"] == 1
    assert meta["vertexCount"] == 0 and meta["triangleCount"] == 0
    assert meta["meshCount"] == 0 and meta["primitiveCount"] == 0 and meta["materialCount"] == 0

    call = storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-models"
    assert call["prefix"] == f"models/{target_id}"
    assert sorted(call["keys"]) == sorted(
        [f"models/{target_id}/tileset.json", f"models/{target_id}/tiles/0.b3dm"]
    )
    # 包内文件逐字节保持不变（wrapper 目录不作为上传路径的一部分）。
    assert _uploaded(storage, target_id, "tileset.json") == payload["pkg/tileset.json"]
    assert _uploaded(storage, target_id, "tiles/0.b3dm") == b3dm
    _assert_monotonic_progress(progress)
    assert 60 in progress and 35 not in progress


def test_3dtiles_zip_to_glb_extracts_b3dm_geometry(tmp_path: Path) -> None:
    embedded = _glb_bytes()
    b3dm = _make_b3dm(embedded)
    archive, _ = _tileset_zip(files={"tiles/0.b3dm": b3dm}, contents="tiles/0.b3dm")
    settings, repo, storage, _source_id, target_id, _ = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update, _, progress = _run(settings, repo, storage)
    artifact = f"models/{target_id}/model.glb"
    assert update.artifact_key == artifact
    # 非 3dtiles 目标优先沿用源数据集 bbox/center。
    assert update.bbox == SOURCE_BBOX
    assert (update.center_lng, update.center_lat, update.center_alt) == pytest.approx(SOURCE_CENTER)
    meta = update.meta_json or {}
    assert meta["sourceFormat"] == "3dtiles"
    assert meta["targetFormat"] == "glb"
    assert meta["upAxis"] == "Y" and meta["sourceUpAxis"] == "Y"
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert meta["meshCount"] == 1 and meta["primitiveCount"] == 1 and meta["materialCount"] == 1
    assert meta["fileFormats"] == ["glb"]
    assert meta["sourceTileCount"] == 1
    assert "tileCount" not in meta and "copy" not in meta
    gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    data = _primitive_data(gltf, binary)[0]
    assert _flat_positions(data["positions"]) == pytest.approx(
        _flat_positions(QUAD_POSITIONS), abs=1e-6
    )
    color = gltf["materials"][data["material"]]["pbrMetallicRoughness"]["baseColorFactor"]
    assert color == pytest.approx(list(QUAD_COLOR), abs=1e-6)
    _assert_monotonic_progress(progress)
    assert 35 in progress and 38 in progress and 58 in progress


def test_3dtiles_zip_gltf_up_axis_z_and_conversion_outputs(tmp_path: Path) -> None:
    z_positions = [(1.0, 2.0, 3.0), (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
    z_normals = [(0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)]
    z_glb = _glb_bytes(z_positions, normals=z_normals, indices=[0, 1, 2], color=None)
    archive, _ = _tileset_zip(
        asset_extra={"gltfUpAxis": "Z"},
        contents="tiles/model.glb",
        files={"tiles/model.glb": z_glb},
    )

    # 1) 目标 glb、缺省 upAxis（Y）：源 Z-up 几何旋转为 Y-up。
    base1 = tmp_path / "to-glb-default"
    settings, repo, storage, _, target_id, _ = _make_env(
        base1, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update, _, _ = _run(settings, repo, storage)
    meta = update.meta_json or {}
    assert meta["sourceUpAxis"] == "Z" and meta["upAxis"] == "Y"
    assert meta["axisRotated"] is True
    assert meta["vertexCount"] == 3 and meta["triangleCount"] == 1
    gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
    data = _primitive_data(gltf, binary)[0]
    # Z-up -> Y-up: (x, y, z) -> (x, z, -y)
    assert _flat_positions(data["positions"]) == pytest.approx(
        [1.0, 3.0, -2.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0], abs=1e-5
    )
    assert _flat_positions(data["normals"]) == pytest.approx(
        [0.0, 1.0, 0.0, 0.0, 0.0, -1.0, 1.0, 0.0, 0.0], abs=1e-5
    )

    # 2) 目标 glb、upAxis="Z"：保持 Z-up 坐标不变。
    base2 = tmp_path / "to-glb-z"
    settings2, repo2, storage2, _, target2, _ = _make_env(
        base2, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update2, _, _ = _run(settings2, repo2, storage2, params={"upAxis": "Z"})
    meta2 = update2.meta_json or {}
    assert meta2["upAxis"] == "Z" and meta2["axisRotated"] is False
    gltf2, binary2 = _parse_glb(_uploaded(storage2, target2, "model.glb"))
    data2 = _primitive_data(gltf2, binary2)[0]
    assert _flat_positions(data2["positions"]) == pytest.approx(
        [1.0, 2.0, 3.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0], abs=1e-5
    )

    # 3) 目标 3dtiles、upAxis="Z"、scale=2：非复制路径 -> 单模型 tileset + Z-up model.glb。
    base3 = tmp_path / "to-tiles-z"
    settings3, repo3, storage3, _, target3, _ = _make_env(
        base3, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update3, _, progress3 = _run(
        settings3,
        repo3,
        storage3,
        params={"targetFormat": "3dtiles", "upAxis": "Z", "scale": 2.0},
    )
    meta3 = update3.meta_json or {}
    assert meta3["upAxis"] == "Z" and meta3["sourceUpAxis"] == "Z"
    assert meta3["axisRotated"] is False and meta3["scale"] == 2.0
    assert meta3["targetFormat"] == "3dtiles" and meta3["sourceFormat"] == "3dtiles"
    assert meta3["tileCount"] == 1 and meta3["packagingMode"] == "single_model"
    assert meta3["assetVersion"] == "1.1"
    assert "copy" not in meta3
    assert meta3["fileFormats"] == ["glb"] and meta3["fileCount"] == 2
    assert update3.bbox == SOURCE_BBOX
    assert (update3.center_lng, update3.center_lat, update3.center_alt) == pytest.approx(
        SOURCE_CENTER
    )
    tileset3 = json.loads(_uploaded(storage3, target3, "tileset.json").decode("utf-8"))
    assert tileset3["asset"] == {"version": "1.1", "gltfUpAxis": "Z"}
    assert tileset3["root"]["content"] == {"uri": "model.glb"}
    gltf3, binary3 = _parse_glb(_uploaded(storage3, target3, "model.glb"))
    data3 = _primitive_data(gltf3, binary3)[0]
    assert _flat_positions(data3["positions"]) == pytest.approx(
        [2.0, 4.0, 6.0, 0.0, 0.0, 0.0, 0.0, 2.0, 0.0], abs=1e-5
    )
    _assert_monotonic_progress(progress3)

    # 4) 目标 3dtiles、缺省 upAxis：源 Z-up 被转换为 Y-up，tileset 省略 gltfUpAxis。
    base4 = tmp_path / "to-tiles-default"
    settings4, repo4, storage4, _, target4, _ = _make_env(
        base4, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update4, _, _ = _run(settings4, repo4, storage4, params={"targetFormat": "3dtiles"})
    meta4 = update4.meta_json or {}
    assert meta4["upAxis"] == "Y" and meta4["axisRotated"] is True
    assert "copy" not in meta4
    tileset4 = json.loads(_uploaded(storage4, target4, "tileset.json").decode("utf-8"))
    assert tileset4["asset"] == {"version": "1.1"}
    assert "gltfUpAxis" not in tileset4["asset"]
    gltf4, binary4 = _parse_glb(_uploaded(storage4, target4, "model.glb"))
    data4 = _primitive_data(gltf4, binary4)[0]
    assert _flat_positions(data4["positions"]) == pytest.approx(
        [1.0, 3.0, -2.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0], abs=1e-5
    )


def test_3dtiles_package_content_rules(tmp_path: Path) -> None:
    glb = _glb_bytes()
    _make_b3dm(glb)

    # (a) 仅 .pnts：无法提取三角网格 -> 失败。
    archive_pnts, _ = _tileset_zip(files={"tiles/0.pnts": b"pnts"}, contents="tiles/0.pnts")
    settings, repo, storage, _, _, _ = _make_env(
        tmp_path / "pnts-only",
        raw_bytes=archive_pnts,
        suffix=".zip",
        raw_key="raw/models/source.zip",
    )
    with pytest.raises(HandlerError, match=r"pnts|不支持|三角网格"):
        _run(settings, repo, storage)
    assert storage.directory_upload_calls == []

    # (b) .pnts + .glb：忽略 pnts 并告警，转换 glb。
    archive_mixed, _ = _tileset_zip(
        files={"tiles/0.pnts": b"pnts", "tiles/1.glb": glb},
        contents=["tiles/0.pnts", "tiles/1.glb"],
    )
    settings2, repo2, storage2, _, target2, _ = _make_env(
        tmp_path / "mixed", raw_bytes=archive_mixed, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update2, _, _ = _run(settings2, repo2, storage2)
    meta2 = update2.meta_json or {}
    assert meta2["vertexCount"] == 4 and meta2["triangleCount"] == 2
    assert any("pnts" in warning for warning in meta2.get("warnings", [])), meta2.get("warnings")
    assert meta2["sourceTileCount"] == 3
    gltf2, binary2 = _parse_glb(_uploaded(storage2, target2, "model.glb"))
    assert _flat_positions(_primitive_data(gltf2, binary2)[0]["positions"]) == pytest.approx(
        _flat_positions(QUAD_POSITIONS), abs=1e-6
    )

    # (c) 瓦片内容文件缺失：失败。
    archive_missing, _ = _tileset_zip(contents="tiles/missing.glb")
    settings3, repo3, storage3, _, _, _ = _make_env(
        tmp_path / "missing",
        raw_bytes=archive_missing,
        suffix=".zip",
        raw_key="raw/models/source.zip",
    )
    with pytest.raises(HandlerError, match=r"不存在"):
        _run(settings3, repo3, storage3)
    assert storage3.directory_upload_calls == []

    # (d) tileset 内容 URI 为外部 URL：检查阶段即拒绝。
    bad_tileset = _tileset_doc("http://evil.example/tile.glb")
    archive_bad_uri, _ = _tileset_zip(tileset_override=bad_tileset)
    settings4, repo4, storage4, _, _, _ = _make_env(
        tmp_path / "bad-uri",
        raw_bytes=archive_bad_uri,
        suffix=".zip",
        raw_key="raw/models/source.zip",
    )
    with pytest.raises(HandlerError):
        _run(settings4, repo4, storage4)
    assert storage4.directory_upload_calls == []

    # (e) 损坏的 tileset.json：检查阶段拒绝。
    archive_bad_json, _ = _tileset_zip(
        tileset_override={"asset": {"version": "1.0"}, "root": {"content": {"uri": "tiles/0.b3dm"}}}
    )
    settings5, repo5, storage5, _, _, _ = _make_env(
        tmp_path / "bad-tileset",
        raw_bytes=archive_bad_json,
        suffix=".zip",
        raw_key="raw/models/source.zip",
    )
    with pytest.raises(HandlerError):
        _run(settings5, repo5, storage5)
    assert storage5.directory_upload_calls == []

    # (f) 3D Tiles 内 .gltf 瓦片 + 相对 buffer：允许位于解包根目录内。
    doc, binary = _single_primitive_doc(QUAD_POSITIONS, normals=QUAD_NORMALS, indices=QUAD_INDICES)
    gltf_tile = _gltf_bytes(doc, binary, buffer_uri="mesh.bin")
    archive_gltf, _ = _tileset_zip(
        contents="tiles/model.gltf",
        files={"tiles/model.gltf": gltf_tile, "tiles/mesh.bin": binary},
    )
    settings6, repo6, storage6, _, target6, _ = _make_env(
        tmp_path / "gltf-tile",
        raw_bytes=archive_gltf,
        suffix=".zip",
        raw_key="raw/models/source.zip",
    )
    update6, _, _ = _run(settings6, repo6, storage6)
    assert update6.meta_json["vertexCount"] == 4 and update6.meta_json["triangleCount"] == 2
    gltf6, binary6 = _parse_glb(_uploaded(storage6, target6, "model.glb"))
    assert _flat_positions(_primitive_data(gltf6, binary6)[0]["positions"]) == pytest.approx(
        _flat_positions(QUAD_POSITIONS), abs=1e-6
    )

    # (g) 3D Tiles 内 .gltf 瓦片引用越界 buffer：拒绝。
    bad_gltf = _gltf_bytes(doc, binary, buffer_uri="../../escape.bin")
    archive_bad_gltf, _ = _tileset_zip(
        contents="tiles/model.gltf",
        files={"tiles/model.gltf": bad_gltf, "tiles/mesh.bin": binary},
    )
    settings7, repo7, storage7, _, _, _ = _make_env(
        tmp_path / "gltf-tile-bad",
        raw_bytes=archive_bad_gltf,
        suffix=".zip",
        raw_key="raw/models/source.zip",
    )
    with pytest.raises(HandlerError):
        _run(settings7, repo7, storage7)
    assert storage7.directory_upload_calls == []


def test_3dtiles_copy_path_requires_exact_conditions(tmp_path: Path) -> None:
    b3dm = _make_b3dm(_glb_bytes())
    archive, _ = _tileset_zip(files={"tiles/0.b3dm": b3dm}, contents="tiles/0.b3dm")
    # 显式 upAxis="Y" 且 scale==1 仍满足复制条件：包内容原样保留。
    base_y = tmp_path / "upAxis-y"
    settings_y, repo_y, storage_y, _, target_y, _ = _make_env(
        base_y, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update_y, _, _ = _run(
        settings_y,
        repo_y,
        storage_y,
        params={"targetFormat": "3dtiles", "upAxis": "Y"},
    )
    meta_y = update_y.meta_json or {}
    assert meta_y["copy"] is True and meta_y["packagingMode"] == "package_copy"
    assert _uploaded(storage_y, target_y, "tiles/0.b3dm") == b3dm
    assert meta_y["upAxis"] == "Y"

    cases = [
        ("upAxis-z", {"targetFormat": "3dtiles", "upAxis": "Z"}, "Z"),
        ("scale-2", {"targetFormat": "3dtiles", "scale": 2.0}, "Y"),
    ]
    for name, params, _expected_axis in cases:
        base = tmp_path / name
        settings, repo, storage, _, target_id, _ = _make_env(
            base, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
        )
        update, _, _ = _run(settings, repo, storage, params=params)
        meta = update.meta_json or {}
        assert "copy" not in meta, name
        assert meta["packagingMode"] == "single_model", name
        assert meta["targetFormat"] == "3dtiles"
        assert meta["tileCount"] == 1
        assert meta["sourceFormat"] == "3dtiles"
        assert sorted(
            [
                f"models/{target_id}/model.glb",
                f"models/{target_id}/tileset.json",
            ]
        ) == sorted(storage.directory_upload_calls[0]["keys"]), name
        tileset = json.loads(_uploaded(storage, target_id, "tileset.json").decode("utf-8"))
        assert tileset["asset"]["version"] == "1.1", name
        if name == "upAxis-z":
            assert tileset["asset"]["gltfUpAxis"] == "Z"
            assert meta["upAxis"] == "Z"
            gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
            assert _flat_positions(_primitive_data(gltf, binary)[0]["positions"]) == pytest.approx(
                [0.0, 0.0, 0.0, 2.0, 0.0, 0.0, 2.0, 0.0, 1.0, 0.0, 0.0, 1.0], abs=1e-5
            )
        elif name == "scale-2":
            assert "gltfUpAxis" not in tileset["asset"]
            gltf, binary = _parse_glb(_uploaded(storage, target_id, "model.glb"))
            assert _flat_positions(_primitive_data(gltf, binary)[0]["positions"]) == pytest.approx(
                [0.0, 0.0, 0.0, 4.0, 0.0, 0.0, 4.0, 2.0, 0.0, 0.0, 2.0, 0.0], abs=1e-5
            )


# ---------------------------------------------------------------------------
# 定位/回写边界
# ---------------------------------------------------------------------------


def test_geo_writeback_variants_for_single_models(tmp_path: Path) -> None:
    glb = _glb_bytes()
    # 1) 无 bbox、无 center：glb 输出留空。
    settings, repo, storage, _, _, _ = _make_env(
        tmp_path / "none",
        raw_bytes=glb,
        source_kwargs={"bbox": None, "center_lng": None, "center_lat": None, "center_alt": None},
    )
    update, _, _ = _run(settings, repo, storage)
    assert update.bbox is None
    assert update.center_lng is None and update.center_lat is None and update.center_alt is None

    # 2) 无 bbox、有 center：保留 center，bbox 留空。
    settings, repo, storage, _, _, _ = _make_env(
        tmp_path / "center-only",
        raw_bytes=glb,
        source_kwargs={
            "bbox": None,
            "center_lng": 117.25,
            "center_lat": 39.5,
            "center_alt": None,
        },
    )
    update, _, _ = _run(settings, repo, storage)
    assert update.bbox is None
    assert (update.center_lng, update.center_lat, update.center_alt) == pytest.approx(
        (117.25, 39.5, 0.0)
    )

    # 3) 有 bbox、无 center：中心取 bbox 中心，alt=0。
    settings, repo, storage, _, _, _ = _make_env(
        tmp_path / "bbox-only",
        raw_bytes=glb,
        source_kwargs={"center_lng": None, "center_lat": None, "center_alt": None},
    )
    update, _, _ = _run(settings, repo, storage)
    assert update.bbox == SOURCE_BBOX
    assert (update.center_lng, update.center_lat, update.center_alt) == pytest.approx(
        ((SOURCE_BBOX[0] + SOURCE_BBOX[2]) / 2, (SOURCE_BBOX[1] + SOURCE_BBOX[3]) / 2, 0.0)
    )

    # 4) 有 bbox、有 center、alt 缺失：alt=0。
    settings, repo, storage, _, _, _ = _make_env(
        tmp_path / "no-alt",
        raw_bytes=glb,
        source_kwargs={"center_alt": None},
    )
    update, _, _ = _run(settings, repo, storage)
    assert update.bbox == SOURCE_BBOX
    assert (update.center_lng, update.center_lat, update.center_alt) == pytest.approx(
        (SOURCE_CENTER[0], SOURCE_CENTER[1], 0.0)
    )

    # 5) 非法 bbox（min>max）：视为缺失；center 也缺失时留空。
    settings, repo, storage, _, _, _ = _make_env(
        tmp_path / "bad-bbox",
        raw_bytes=glb,
        source_kwargs={
            "bbox": (117.0, 39.0, 116.0, 40.0),
            "center_lng": None,
            "center_lat": None,
            "center_alt": None,
        },
    )
    update, _, _ = _run(settings, repo, storage)
    assert update.bbox is None and update.center_lng is None and update.center_lat is None

    # 6) bbox 越出经纬度范围：视为缺失。
    settings, repo, storage, _, _, _ = _make_env(
        tmp_path / "out-of-range",
        raw_bytes=glb,
        source_kwargs={
            "bbox": (170.0, 10.0, 190.0, 20.0),
            "center_lng": None,
            "center_lat": None,
            "center_alt": None,
        },
    )
    update, _, _ = _run(settings, repo, storage)
    assert update.bbox is None


def test_3dtiles_single_model_default_location_and_bbox_center_fallback(tmp_path: Path) -> None:
    glb = _glb_bytes()
    # 无 bbox/center：默认范围 [-0.01,-0.01,0.01,0.01] 与中心 0/0/0。
    settings, repo, storage, _, target_id, _ = _make_env(
        tmp_path / "default",
        raw_bytes=glb,
        source_kwargs={"bbox": None, "center_lng": None, "center_lat": None, "center_alt": None},
    )
    update, _, _ = _run(settings, repo, storage, params={"targetFormat": "3dtiles"})
    assert update.bbox == (-0.01, -0.01, 0.01, 0.01)
    assert (update.center_lng, update.center_lat, update.center_alt) == pytest.approx(
        (0.0, 0.0, 0.0)
    )
    tileset = json.loads(_uploaded(storage, target_id, "tileset.json").decode("utf-8"))
    root = tileset["root"]
    assert root["transform"] == pytest.approx(enu_to_ecef_transform(0.0, 0.0, 0.0))
    assert root["boundingVolume"]["region"] == pytest.approx(
        [
            math.radians(-0.01),
            math.radians(-0.01),
            math.radians(0.01),
            math.radians(0.01),
            -100.0,
            100.0,
        ]
    )

    # 无 bbox 但有 center：按契约仍使用默认范围与 0/0/0（与 package_3dtiles 一致）。
    settings2, repo2, storage2, _, _target2, _ = _make_env(
        tmp_path / "bbox-missing-center-present",
        raw_bytes=glb,
        source_kwargs={"bbox": None, "center_lng": 117.0, "center_lat": 39.0, "center_alt": 5.0},
    )
    update2, _, _ = _run(settings2, repo2, storage2, params={"targetFormat": "3dtiles"})
    assert update2.bbox == (-0.01, -0.01, 0.01, 0.01)
    assert (update2.center_lng, update2.center_lat, update2.center_alt) == pytest.approx(
        (0.0, 0.0, 0.0)
    )

    # 有 bbox、无 center：中心取 bbox 中心，alt=0。
    settings3, repo3, storage3, _, target3, _ = _make_env(
        tmp_path / "bbox-only",
        raw_bytes=glb,
        source_kwargs={"center_lng": None, "center_lat": None, "center_alt": None},
    )
    update3, _, _ = _run(settings3, repo3, storage3, params={"targetFormat": "3dtiles"})
    assert update3.bbox == SOURCE_BBOX
    expected = ((SOURCE_BBOX[0] + SOURCE_BBOX[2]) / 2, (SOURCE_BBOX[1] + SOURCE_BBOX[3]) / 2, 0.0)
    assert (update3.center_lng, update3.center_lat, update3.center_alt) == pytest.approx(expected)
    tileset3 = json.loads(_uploaded(storage3, target3, "tileset.json").decode("utf-8"))
    assert tileset3["root"]["transform"] == pytest.approx(enu_to_ecef_transform(*expected))
    assert tileset3["root"]["boundingVolume"]["region"][4:6] == pytest.approx([-100.0, 100.0])


def test_3dtiles_copy_path_falls_back_to_source_and_warns_without_bounding(
    tmp_path: Path,
) -> None:
    b3dm = _make_b3dm(_glb_bytes())
    archive, payload = _tileset_zip(
        files={"tiles/0.b3dm": b3dm}, contents="tiles/0.b3dm", bounding=None
    )
    settings, repo, storage, _, target_id, _ = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/models/source.zip"
    )
    update, _, _ = _run(settings, repo, storage, params={"targetFormat": "3dtiles"})
    meta = update.meta_json or {}
    assert meta["copy"] is True
    assert update.bbox == SOURCE_BBOX
    assert (update.center_lng, update.center_lat, update.center_alt) == pytest.approx(SOURCE_CENTER)
    assert any("boundingVolume" in warning for warning in meta.get("warnings", []))
    # 复制内容仍与源包逐字节一致（包内没有 boundingVolume 也被保留）。
    assert _uploaded(storage, target_id, "tileset.json") == payload["pkg/tileset.json"]

    # 源也没有 bbox/center 且 tileset 无包围体：回写字段留空，不臆造位置。
    archive2, _ = _tileset_zip(files={"tiles/0.b3dm": b3dm}, contents="tiles/0.b3dm", bounding=None)
    settings2, repo2, storage2, _, _, _ = _make_env(
        tmp_path / "nothing",
        raw_bytes=archive2,
        suffix=".zip",
        raw_key="raw/models/source.zip",
        source_kwargs={"bbox": None, "center_lng": None, "center_lat": None, "center_alt": None},
    )
    update2, _, _ = _run(settings2, repo2, storage2, params={"targetFormat": "3dtiles"})
    assert update2.bbox is None
    assert update2.center_lng is None and update2.center_lat is None and update2.center_alt is None
    assert update2.meta_json["copy"] is True


# ---------------------------------------------------------------------------
# Worker / JobProcessor 端到端、清理与取消
# ---------------------------------------------------------------------------


def _make_processor(settings: Any, repo: InMemoryRepository, storage: FakeStorage) -> JobProcessor:
    registry = HandlerRegistry()
    registry.register(ConvertModel3DHandler())
    return JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )


def test_worker_pipeline_success_updates_target_and_cleans_job_dir(tmp_path: Path) -> None:
    raw = _glb_bytes()
    settings, repo, storage, source_id, target_id, raw_key = _make_env(tmp_path, raw_bytes=raw)
    params = {
        "sourceDatasetId": source_id,
        "targetDatasetId": target_id,
        "targetFormat": "gltf",
        "upAxis": "Z",
        "scale": 1.5,
        "draco": False,
        "outputName": "转换目标",
    }
    job = repo.add_job(
        1,
        dataset_id=target_id,
        job_type="convert_model_3d",
        queue="heavy",
        params_json=params,
    )
    assert job.queue == "heavy"
    processor = _make_processor(settings, repo, storage)
    outcome = processor.handle_message(
        JobMessage(
            job_id=1,
            dataset_id=target_id,
            job_type="convert_model_3d",
            trace_id="trace-convert",
        ),
        queue="heavy",
    )
    assert outcome == JobOutcome.SUCCEEDED
    state = repo.job_state(1)
    assert state.status == "succeeded" and state.progress == 100
    assert state.started_at is not None and state.finished_at is not None
    assert state.error_message is None

    target = repo.dataset_state(target_id)
    assert target.status == "ready"
    assert target.artifact_key == f"models/{target_id}/model.gltf"
    assert target.bbox == SOURCE_BBOX
    assert (target.center_lng, target.center_lat, target.center_alt) == pytest.approx(SOURCE_CENTER)
    meta = target.meta_json
    assert meta["kind"] == "model_3d" and meta["generator"] == "convert_model_3d"
    assert meta["sourceDatasetId"] == source_id and meta["targetDatasetId"] == target_id
    assert meta["sourceFormat"] == "glb" and meta["targetFormat"] == "gltf"
    assert meta["upAxis"] == "Z" and meta["sourceUpAxis"] == "Y"
    assert meta["axisRotated"] is True and meta["scale"] == 1.5
    assert meta["draco"] is False
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert meta["fileCount"] == 1 and meta["fileFormats"] == ["gltf"]
    assert meta["artifactKey"] == f"models/{target_id}/model.gltf"
    assert meta["totalBytes"] == len(storage.directory_uploads[("gis-models", target.artifact_key)])
    assert target.raw_key == raw_key

    # 源数据集保持只读不变。
    source = repo.dataset_state(source_id)
    assert source.status == "ready"
    assert source.artifact_key is None
    assert source.meta_json == {}
    assert source.bbox == SOURCE_BBOX
    assert source.raw_key == raw_key

    # 产物：Y-up -> Z-up 后再乘 1.5。
    uploaded = storage.directory_uploads[("gis-models", target.artifact_key)]
    gltf = json.loads(uploaded.decode("utf-8"))
    binary = base64.b64decode(gltf["buffers"][0]["uri"].split(",", 1)[1], validate=True)
    positions = _positions_from(gltf, binary)
    assert positions == pytest.approx(
        [0.0, 0.0, 0.0, 3.0, 0.0, 0.0, 3.0, 0.0, 1.5, 0.0, 0.0, 1.5], abs=1e-5
    )
    # Worker 的 finally 清理任务目录（含 output/convert）。
    assert not (settings.work_dir / "job_1").exists()


def _positions_from(gltf: dict[str, Any], binary: bytes) -> list[float]:
    primitive = gltf["meshes"][0]["primitives"][0]
    return _flat_positions(_accessor_values(gltf, binary, primitive["attributes"]["POSITION"]))


def test_worker_cleans_job_dir_on_parse_failure(tmp_path: Path) -> None:
    settings, repo, storage, source_id, target_id, _ = _make_env(
        tmp_path,
        raw_bytes=b"this is not a valid glb file",
        settings_overrides={"max_retries": 1},
    )
    repo.add_job(
        1,
        dataset_id=target_id,
        job_type="convert_model_3d",
        queue="heavy",
        params_json={"sourceDatasetId": source_id, "targetDatasetId": target_id},
    )
    processor = _make_processor(settings, repo, storage)
    outcome = processor.handle_message(
        JobMessage(job_id=1, dataset_id=target_id, job_type="convert_model_3d"),
        queue="heavy",
    )
    assert outcome == JobOutcome.FAILED
    state = repo.job_state(1)
    assert state.status == "failed"
    assert state.error_message is not None
    assert "HandlerError" in state.error_message
    assert "模型转换失败" in state.error_message or "GLB" in state.error_message
    assert repo.dataset_state(target_id).status == "failed"
    assert storage.directory_upload_calls == []
    # 失败后 Worker finally 必须清理 job_dir（input 下载物、scratch、output 等）。
    assert not (settings.work_dir / "job_1").exists()


def test_worker_cleans_job_dir_on_zip_extraction_failure(tmp_path: Path) -> None:
    archive = _zip_bytes({"../evil.glb": _glb_bytes()})
    settings, repo, storage, source_id, target_id, _ = _make_env(
        tmp_path,
        raw_bytes=archive,
        suffix=".zip",
        raw_key="raw/models/source.zip",
        settings_overrides={"max_retries": 1},
    )
    repo.add_job(
        1,
        dataset_id=target_id,
        job_type="convert_model_3d",
        queue="heavy",
        params_json={"sourceDatasetId": source_id, "targetDatasetId": target_id},
    )
    processor = _make_processor(settings, repo, storage)
    outcome = processor.handle_message(
        JobMessage(job_id=1, dataset_id=target_id, job_type="convert_model_3d"),
        queue="heavy",
    )
    assert outcome == JobOutcome.FAILED
    assert "解包" in (repo.job_state(1).error_message or "")
    assert not (settings.work_dir / "job_1").exists()
    assert not (tmp_path / "evil.glb").exists()
    assert storage.directory_upload_calls == []


def test_handler_cancellation_before_download_and_mid_parse(tmp_path: Path) -> None:
    glb = _glb_bytes()
    # 1) 取消信号在开始前已置位：不下载、不上传。
    base1 = tmp_path / "pre-canceled"
    settings, repo, storage, source_id, target_id, _ = _make_env(base1, raw_bytes=glb)
    event = threading.Event()
    event.set()
    ctx, _ = _make_context(
        settings, repo, storage, source_id=source_id, target_id=target_id, cancel_event=event
    )
    with pytest.raises(TaskCanceledError):
        ConvertModel3DHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []

    # 2) 解析阶段（进度 35 的上报回调里）触发取消：TaskCanceledError 透传，不上传。
    base2 = tmp_path / "mid-parse"
    settings2, repo2, storage2, source_id2, target_id2, raw_key2 = _make_env(base2, raw_bytes=glb)
    event2 = threading.Event()
    seen: list[int] = []

    def cancel_at_35(value: int) -> None:
        seen.append(value)
        if value >= 35:
            event2.set()

    ctx2, _ = _make_context(
        settings2,
        repo2,
        storage2,
        source_id=source_id2,
        target_id=target_id2,
        cancel_event=event2,
        progress_callback=cancel_at_35,
    )
    with pytest.raises(TaskCanceledError):
        ConvertModel3DHandler().run(ctx2)
    assert storage2.download_requests == [raw_key2]
    assert 35 in seen
    assert storage2.directory_upload_calls == []
    assert storage2.directory_uploads == {}


def test_handler_cancellation_during_upload_raises_task_canceled(tmp_path: Path) -> None:
    settings, repo, storage, source_id, target_id, _ = _make_env(tmp_path, raw_bytes=_glb_bytes())
    event = threading.Event()
    seen: list[int] = []

    def cancel_at_upload(value: int) -> None:
        seen.append(value)
        if value >= 75:
            event.set()

    ctx, _ = _make_context(
        settings,
        repo,
        storage,
        source_id=source_id,
        target_id=target_id,
        params={"targetFormat": "3dtiles"},
        cancel_event=event,
        progress_callback=cancel_at_upload,
    )
    with pytest.raises(TaskCanceledError):
        ConvertModel3DHandler().run(ctx)
    assert 75 in seen
    # 上传被取消：FakeStorage 未完成任何对象上传，也未记录成功的目录上传调用。
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
