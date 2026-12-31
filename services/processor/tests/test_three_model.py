"""``ingest_three_model`` 单元测试：纯标准库解析、安全校验、回写与 Worker 管线。

全部用例只依赖标准库 + 内存 Repository/FakeStorage，不需要 PostgreSQL、GDAL、
RabbitMQ 或真实对象存储。测试内独立构造 GLB/GLTF/OBJ/STL/PLY/FBX（ASCII 与
二进制）夹具，不调用被测的 ``three_model_core`` 解析器，避免“自己写、自己读”。
"""

from __future__ import annotations

import base64
import io
import json
import stat
import struct
import threading
import zipfile
import zlib
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.ingest_three_model import IngestThreeModelHandler
from gis_processor.metrics import Metrics
from gis_processor.models import Job, JobMessage
from gis_processor.storage.s3_client import (
    DirectoryUploadResult,
    StorageError,
    UploadCanceledError,
)
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

DATASET_ID = 42
SOURCE_BBOX: tuple[float, float, float, float] = (116.4, 39.9, 116.5, 39.98)
SOURCE_CENTER: tuple[float, float, float] = (116.45, 39.94, 12.5)
FPX = 1e-6


# ---------------------------------------------------------------------------
# 独立夹具构造器：GLB / GLTF / OBJ / STL / PLY / FBX / ZIP
# ---------------------------------------------------------------------------

QUAD_POSITIONS: list[tuple[float, float, float]] = [
    (0.0, 0.0, 0.0),
    (2.0, 0.0, 0.0),
    (2.0, 1.0, 0.0),
    (0.0, 1.0, 0.0),
]
QUAD_INDICES: list[int] = [0, 1, 2, 0, 2, 3]
QUAD_COLOR: tuple[float, float, float, float] = (0.2, 0.4, 0.6, 1.0)


def _glb_doc(
    *,
    positions: list[tuple[float, float, float]] | None = None,
    extra: dict[str, Any] | None = None,
    second_mesh: bool = False,
    nodes: list[dict[str, Any]] | None = None,
    mode: int = 4,
) -> tuple[dict[str, Any], bytes]:
    pts = QUAD_POSITIONS if positions is None else positions
    binary = bytearray()
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []

    def add_view(data: bytes) -> int:
        while len(binary) % 4 != 0:
            binary.append(0)
        offset = len(binary)
        binary.extend(data)
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(data)})
        return len(views) - 1

    flat = [float(component) for point in pts for component in point]
    position_view = add_view(struct.pack(f"<{len(flat)}f", *flat))
    accessors.append(
        {
            "bufferView": position_view,
            "componentType": 5126,
            "count": len(pts),
            "type": "VEC3",
        }
    )
    index_view = add_view(struct.pack(f"<{len(QUAD_INDICES)}H", *QUAD_INDICES))
    accessors.append(
        {
            "bufferView": index_view,
            "componentType": 5123,
            "count": len(QUAD_INDICES),
            "type": "SCALAR",
        }
    )
    primitive: dict[str, Any] = {
        "attributes": {"POSITION": 0},
        "indices": 1,
        "material": 0,
    }
    if mode != 4:
        primitive["mode"] = mode
    meshes: list[dict[str, Any]] = [{"primitives": [dict(primitive)]}]
    mesh_nodes: list[dict[str, Any]] = [{"mesh": 0}]
    if second_mesh:
        meshes.append({"primitives": [dict(primitive)]})
        mesh_nodes.append({"mesh": 1})
    if nodes is not None:
        mesh_nodes = nodes
    doc: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(mesh_nodes)))}],
        "nodes": mesh_nodes,
        "meshes": meshes,
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(binary)}],
        "materials": [
            {
                "name": "Body",
                "pbrMetallicRoughness": {"baseColorFactor": list(QUAD_COLOR)},
            }
        ],
    }
    if extra:
        doc.update(extra)
    return doc, bytes(binary)


def _make_glb(doc: dict[str, Any], binary: bytes) -> bytes:
    json_bytes = json.dumps(doc, separators=(",", ":")).encode("utf-8")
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


ANIMATION_EXTRA: dict[str, Any] = {"animations": [{"name": "Spin", "channels": [], "samplers": []}]}


def _glb_bytes(**kwargs: Any) -> bytes:
    doc, binary = _glb_doc(**kwargs)
    return _make_glb(doc, binary)


def _gltf_document(
    *, buffer_uri: str | None = None, image_uri: str | None = None, extra: dict[str, Any]
) -> tuple[dict[str, Any], bytes]:
    doc, binary = _glb_doc(extra=extra)
    payload = json.loads(json.dumps(doc))
    if buffer_uri is None:
        buffer_uri = "data:application/octet-stream;base64," + base64.b64encode(binary).decode(
            "ascii"
        )
    payload["buffers"] = [{"byteLength": len(binary), "uri": buffer_uri}]
    if image_uri is not None:
        payload["images"] = [{"uri": image_uri}]
    return payload, binary


def _gltf_bytes(
    *, buffer_uri: str | None = None, image_uri: str | None = None, extra: Any = None
) -> tuple[bytes, bytes]:
    payload, binary = _gltf_document(
        buffer_uri=buffer_uri, image_uri=image_uri, extra={} if extra is None else extra
    )
    return json.dumps(payload, separators=(",", ":")).encode("utf-8"), binary


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _zip_with_symlink(link_name: str, target: str, files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        info = zipfile.ZipInfo(link_name)
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, target)
    return buffer.getvalue()


def _obj_text(*, mtllib: str | None = None, material: str | None = "Frame") -> str:
    lines = ["# ingest_three_model fixture"]
    if mtllib is not None:
        lines.append(f"mtllib {mtllib}")
    lines += [
        "v 0 0 0",
        "v 2 0 0",
        "v 2 1 0",
        "v 0 1 0",
        "vt 0 0",
        "vt 1 0",
        "vt 1 1",
        "vt 0 1",
    ]
    if material is not None:
        lines.append(f"usemtl {material}")
    lines += ["f 1/1 2/2 3/3", "f 1/1 3/3 4/4"]
    return "\n".join(lines) + "\n"


def _mtl_text() -> str:
    return "newmtl Frame\nKa 0.1 0.1 0.1\nKd 0.8 0.2 0.1\n"


_STL_TRIANGLES: list[tuple[tuple[float, float, float], ...]] = [
    ((0.0, 0.0, 0.0), (2.0, 0.0, 0.0), (2.0, 1.0, 0.0)),
    ((0.0, 0.0, 0.0), (2.0, 1.0, 0.0), (0.0, 1.0, 0.0)),
]


def _ascii_stl(
    triangles: list[tuple[tuple[float, float, float], ...]] | None = None,
) -> bytes:
    tris = _STL_TRIANGLES if triangles is None else triangles
    lines = ["solid quad"]
    for triangle in tris:
        lines += ["  facet normal 0 0 1", "    outer loop"]
        for point in triangle:
            lines.append(f"      vertex {point[0]} {point[1]} {point[2]}")
        lines += ["    endloop", "  endfacet"]
    lines.append("endsolid quad")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _binary_stl(
    triangles: list[tuple[tuple[float, float, float], ...]] | None = None,
    *,
    header: bytes = b"binary stl fixture",
) -> bytes:
    tris = _STL_TRIANGLES if triangles is None else triangles
    output = bytearray(header[:80].ljust(80, b" "))
    output += struct.pack("<I", len(tris))
    for triangle in tris:
        flat = [component for point in triangle for component in point]
        output += struct.pack("<12fH", 0.0, 0.0, 1.0, *flat, 0)
    return bytes(output)


_PLY_VERTICES: list[tuple[float, float, float]] = [
    (0.0, 0.0, 0.0),
    (2.0, 0.0, 0.0),
    (2.0, 1.0, 0.0),
    (0.0, 1.0, 0.0),
    (1.0, 0.5, 3.0),
]
_PLY_FACES: list[list[int]] = [[0, 1, 2], [0, 2, 3, 4]]


def _ascii_ply() -> bytes:
    lines = [
        "ply",
        "format ascii 1.0",
        "comment ingest_three_model fixture",
        f"element vertex {len(_PLY_VERTICES)}",
        "property float x",
        "property float y",
        "property float z",
        "property float nx",
        "property float ny",
        "property float nz",
        "property uchar red",
        "property uchar green",
        "property uchar blue",
        f"element face {len(_PLY_FACES)}",
        "property list uchar int vertex_indices",
        "end_header",
    ]
    for x, y, z in _PLY_VERTICES:
        lines.append(f"{x} {y} {z} 0 0 1 200 100 50")
    for face in _PLY_FACES:
        lines.append(f"{len(face)} " + " ".join(str(index) for index in face))
    return ("\n".join(lines) + "\n").encode("utf-8")


def _binary_ply(
    endian: str = "<",
    *,
    vertices: list[tuple[float, float, float]] | None = None,
    faces: list[list[int]] | None = None,
) -> bytes:
    verts = _PLY_VERTICES if vertices is None else vertices
    polygons = _PLY_FACES if faces is None else faces
    fmt = "binary_little_endian" if endian == "<" else "binary_big_endian"
    header = [
        "ply",
        f"format {fmt} 1.0",
        f"element vertex {len(verts)}",
        "property float x",
        "property float y",
        "property float z",
        "property uchar red",
        "property uchar green",
        "property uchar blue",
        f"element face {len(polygons)}",
        "property list uchar int vertex_indices",
        "end_header",
    ]
    body = bytearray()
    for x, y, z in verts:
        body += struct.pack(endian + "3f3B", x, y, z, 200, 100, 50)
    for face in polygons:
        body += struct.pack(endian + "B", len(face))
        body += struct.pack(endian + f"{len(face)}i", *face)
    return ("\n".join(header) + "\n").encode("ascii") + bytes(body)


def _ascii_fbx(
    *,
    version: int = 7400,
    material_defs: tuple[tuple[str, tuple[float, float, float]], ...] = (
        ("Frame", (0.8, 0.2, 0.1)),
    ),
    stacks: tuple[str, ...] = ("Take 001",),
    with_geometry: bool = True,
) -> bytes:
    lines = [
        "; FBX 7.4.0 project file",
        "FBXHeaderExtension:  {",
        f"    FBXVersion: {version}",
        '    Creator: "ingest_three_model fixture"',
        "}",
        "Objects:  {",
    ]
    if with_geometry:
        lines += [
            '    Geometry: 1001, "Geometry::Cube", "Mesh" {',
            "        Vertices: *12 {",
            "            a: 0,0,0,2,0,0,2,1,0,0,1,0",
            "        }",
            "        PolygonVertexIndex: *6 {",
            "            a: 0,1,-3,0,2,-4",
            "        }",
            "        GeometryVersion: 124",
            "    }",
            '    Model: 2001, "Model::Cube", "Mesh" {',
            "        Version: 232",
            "    }",
        ]
    for index, (name, color) in enumerate(material_defs):
        lines += [
            f'    Material: {3000 + index}, "Material::{name}", "" {{',
            "        Version: 102",
            "        Properties70:  {",
            f'            P: "DiffuseColor", "Color", "", "A",{color[0]},{color[1]},{color[2]}',
            "        }",
            "    }",
        ]
    for index, name in enumerate(stacks):
        lines += [
            f'    AnimationStack: {4000 + index}, "AnimStack::{name}", "" {{',
            "        Properties70:  {",
            '            P: "LocalStart", "KTime", "Time", "",0',
            "        }",
            "    }",
        ]
    lines += ["}", "Connections:  {", "}", ""]
    return "\n".join(lines).encode("utf-8")


_FBX_BINARY_MAGIC = b"Kaydara FBX Binary  \x00\x1a\x00"


def _fbx_bin_prop(kind: str, value: Any, *, compress_arrays: bool) -> bytes:
    if kind == "I":
        return b"I" + struct.pack("<i", value)
    if kind == "L":
        return b"L" + struct.pack("<q", value)
    if kind == "D":
        return b"D" + struct.pack("<d", value)
    if kind == "S":
        raw = value.encode("utf-8")
        return b"S" + struct.pack("<I", len(raw)) + raw
    if kind in ("d", "i"):
        if kind == "d":
            raw = struct.pack(f"<{len(value)}d", *value)
        else:
            raw = struct.pack(f"<{len(value)}i", *value)
        if compress_arrays:
            payload = zlib.compress(raw)
            encoding = 1
        else:
            payload = raw
            encoding = 0
        return (
            kind.encode("ascii") + struct.pack("<III", len(value), encoding, len(payload)) + payload
        )
    raise ValueError(kind)


def _fbx_bin_node(
    name: str,
    props: list[tuple[str, Any]],
    children: list[tuple[str, list[tuple[str, Any]], list[Any]]],
    *,
    start: int,
    version: int,
    compress_arrays: bool,
) -> tuple[bytes, int]:
    is64 = version >= 7500
    header_size = 25 if is64 else 13
    name_bytes = name.encode("ascii")
    prop_bytes = b"".join(
        _fbx_bin_prop(kind, value, compress_arrays=compress_arrays) for kind, value in props
    )
    child_start = start + header_size + len(name_bytes) + len(prop_bytes)
    cursor = child_start
    child_chunks: list[bytes] = []
    for child_name, child_props, child_children in children:
        chunk, cursor = _fbx_bin_node(
            child_name,
            child_props,
            child_children,
            start=cursor,
            version=version,
            compress_arrays=compress_arrays,
        )
        child_chunks.append(chunk)
    if children:
        end_offset = cursor + header_size
        body = b"".join(child_chunks) + b"\x00" * header_size
    else:
        end_offset = child_start
        body = b""
    if is64:
        header = struct.pack("<QQQ", end_offset, len(props), len(prop_bytes))
    else:
        header = struct.pack("<III", end_offset, len(props), len(prop_bytes))
    return header + bytes([len(name_bytes)]) + name_bytes + prop_bytes + body, end_offset


def _binary_fbx(
    *,
    version: int = 7400,
    compress_arrays: bool = False,
    material_defs: tuple[tuple[str, tuple[float, float, float]], ...] = (
        ("Frame", (0.8, 0.2, 0.1)),
    ),
    stacks: tuple[str, ...] = ("Take 001",),
    with_geometry: bool = True,
    vertices: list[float] | None = None,
    polygon_indices: list[int] | None = None,
) -> bytes:
    verts = (
        [0.0, 0.0, 0.0, 2.0, 0.0, 0.0, 2.0, 1.0, 0.0, 0.0, 1.0, 0.0]
        if vertices is None
        else list(vertices)
    )
    indices = [0, 1, -3, 0, 2, -4] if polygon_indices is None else list(polygon_indices)
    objects: list[tuple[str, list[tuple[str, Any]], list[Any]]] = []
    if with_geometry:
        objects.append(
            (
                "Geometry",
                [("L", 1001), ("S", "Cube\x00\x01Geometry"), ("S", "Mesh")],
                [
                    ("Vertices", [("d", verts)], []),
                    ("PolygonVertexIndex", [("i", indices)], []),
                    ("GeometryVersion", [("I", 124)], []),
                ],
            )
        )
        objects.append(
            (
                "Model",
                [("L", 2001), ("S", "Cube\x00\x01Model"), ("S", "Mesh")],
                [("Version", [("I", 232)], [])],
            )
        )
    for index, (name, color) in enumerate(material_defs):
        objects.append(
            (
                "Material",
                [
                    ("L", 3000 + index),
                    ("S", f"{name}\x00\x01Material"),
                    ("S", ""),
                ],
                [
                    ("Version", [("I", 102)], []),
                    (
                        "Properties70",
                        [],
                        [
                            (
                                "P",
                                [
                                    ("S", "DiffuseColor"),
                                    ("S", "Color"),
                                    ("S", ""),
                                    ("S", "A"),
                                    ("D", color[0]),
                                    ("D", color[1]),
                                    ("D", color[2]),
                                ],
                                [],
                            )
                        ],
                    ),
                ],
            )
        )
    for index, name in enumerate(stacks):
        objects.append(
            (
                "AnimationStack",
                [
                    ("L", 4000 + index),
                    ("S", f"{name}\x00\x01AnimStack"),
                    ("S", ""),
                ],
                [
                    (
                        "Properties70",
                        [],
                        [
                            (
                                "P",
                                [
                                    ("S", "LocalStart"),
                                    ("S", "KTime"),
                                    ("S", "Time"),
                                    ("S", ""),
                                    ("L", 0),
                                ],
                                [],
                            )
                        ],
                    )
                ],
            )
        )
    top = [
        (
            "FBXHeaderExtension",
            [],
            [
                ("FBXHeaderVersion", [("I", 1003)], []),
                ("FBXVersion", [("I", version)], []),
                ("Creator", [("S", "ingest_three_model fixture")], []),
            ],
        ),
        ("Objects", [], objects),
        ("Connections", [], []),
    ]
    output = bytearray(_FBX_BINARY_MAGIC) + bytearray(struct.pack("<I", version))
    cursor = len(output)
    for name, props, children in top:
        chunk, cursor = _fbx_bin_node(
            name,
            props,
            children,
            start=cursor,
            version=version,
            compress_arrays=compress_arrays,
        )
        output += chunk
    output += b"\x00" * (25 if version >= 7500 else 13)
    output += b"FBX footer fixture\x00\x00"[:16]
    return bytes(output)


# ---------------------------------------------------------------------------
# 环境 / 上下文 / 断言辅助
# ---------------------------------------------------------------------------


def _make_env(
    tmp_path: Path,
    *,
    raw_bytes: bytes,
    suffix: str = ".glb",
    raw_key: str | None = None,
    dataset_kwargs: dict[str, Any] | None = None,
    settings_overrides: dict[str, Any] | None = None,
    category: str = "three_model",
) -> tuple[Any, InMemoryRepository, FakeStorage, str]:
    settings = make_settings(tmp_path, **(settings_overrides or {}))
    repo = InMemoryRepository()
    key = raw_key if raw_key is not None else f"raw/three_model/source{suffix}"
    fixture_name = Path(key).name or f"source{suffix}"
    fixture = tmp_path / "raw-fixtures" / fixture_name
    fixture.parent.mkdir(parents=True, exist_ok=True)
    fixture.write_bytes(raw_bytes)
    storage = FakeStorage({key: fixture})
    dataset: dict[str, Any] = {
        "category": category,
        "raw_key": key,
        "status": "processing",
        "srid": 4326,
        "bbox": SOURCE_BBOX,
        "center_lng": SOURCE_CENTER[0],
        "center_lat": SOURCE_CENTER[1],
        "center_alt": SOURCE_CENTER[2],
    }
    dataset.update(dataset_kwargs or {})
    repo.add_dataset(DATASET_ID, **dataset)
    return settings, repo, storage, key


def _make_context(
    settings: Any,
    repo: InMemoryRepository,
    storage: Any,
    *,
    params: dict[str, Any] | None = None,
    dataset_id: int = DATASET_ID,
    job_dataset_id: int | None = None,
    job_id: int = 1,
    cancel_event: threading.Event | None = None,
    progress_callback: Any = None,
) -> tuple[JobContext, list[int]]:
    event = cancel_event or threading.Event()
    job = Job(
        id=job_id,
        dataset_id=dataset_id if job_dataset_id is None else job_dataset_id,
        job_type="ingest_three_model",
        queue="heavy",
        params_json=dict(params or {}),
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=repo.dataset_state(dataset_id),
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
    storage: Any,
    *,
    params: dict[str, Any] | None = None,
    dataset_id: int = DATASET_ID,
    **context_kwargs: Any,
) -> tuple[Any, JobContext, list[int]]:
    ctx, progress = _make_context(
        settings, repo, storage, params=params, dataset_id=dataset_id, **context_kwargs
    )
    update = IngestThreeModelHandler().run(ctx)
    return update, ctx, progress


def _assert_progress(progress: list[int]) -> None:
    assert progress, "必须上报进度"
    assert progress == sorted(progress), f"进度必须单调不减: {progress}"
    assert progress[0] == 5 and progress[-1] == 96, progress
    assert all(0 <= value <= 100 for value in progress)


def _uploaded(storage: FakeStorage, relative: str, dataset_id: int = DATASET_ID) -> bytes:
    return storage.directory_uploads[("gis-models", f"three/{dataset_id}/{relative}")]


def _assert_only_models_uploads(
    storage: FakeStorage, expected: dict[str, bytes], dataset_id: int = DATASET_ID
) -> None:
    prefix = f"three/{dataset_id}"
    expected_keys = {f"{prefix}/{relative}" for relative in expected}
    actual = {
        key: data
        for (bucket, key), data in storage.directory_uploads.items()
        if bucket == "gis-models"
    }
    assert set(actual) == expected_keys
    for relative, data in expected.items():
        assert actual[f"{prefix}/{relative}"] == data
    assert all(bucket == "gis-models" for bucket, _ in storage.directory_uploads)
    assert storage.upload_requests == []
    assert storage.directory_upload_calls, "必须调用 upload_directory"
    call = storage.directory_upload_calls[-1]
    assert call["bucket"] == "gis-models"
    assert call["prefix"] == prefix
    assert sorted(call["keys"]) == sorted(expected_keys)


def _assert_dataset_geo_untouched(repo: InMemoryRepository) -> None:
    dataset = repo.dataset_state(DATASET_ID)
    assert dataset.bbox == SOURCE_BBOX
    assert (dataset.center_lng, dataset.center_lat, dataset.center_alt) == pytest.approx(
        SOURCE_CENTER
    )


def _assert_clean_success(
    tmp_path: Path,
    *,
    raw_bytes: bytes,
    suffix: str = ".glb",
    raw_key: str | None = None,
    expected_upload: dict[str, bytes],
    source_format: str,
    entry_file: str | None = None,
    dataset_kwargs: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> tuple[Any, InMemoryRepository, FakeStorage, JobContext, list[int], str]:
    settings, repo, storage, key = _make_env(
        tmp_path,
        raw_bytes=raw_bytes,
        suffix=suffix,
        raw_key=raw_key,
        dataset_kwargs=dataset_kwargs,
    )
    update, ctx, progress = _run(settings, repo, storage, params=params)
    entry = Path(key).name if entry_file is None and suffix != ".zip" else entry_file
    assert entry is not None
    artifact_key = f"three/{DATASET_ID}/{entry}"
    assert update.status == "ready"
    assert update.artifact_key == artifact_key
    assert update.bbox is None and update.center_lng is None
    assert update.center_lat is None and update.center_alt is None
    meta = update.meta_json
    assert meta["kind"] == "three_model"
    assert meta["generator"] == "ingest_three_model"
    assert meta["datasetId"] == DATASET_ID
    assert meta["sourceFormat"] == source_format
    assert meta["modelFormat"] == source_format
    assert meta["entryFile"] == entry
    assert meta["sourceKey"] == key
    assert meta["artifactKey"] == artifact_key
    assert meta["fileCount"] == len(expected_upload)
    assert meta["totalBytes"] == sum(len(item) for item in expected_upload.values())
    assert meta["fileFormats"] == sorted(
        {
            Path(relative).suffix.lower().lstrip(".")
            for relative in expected_upload
            if Path(relative).suffix
        }
    )
    assert meta["upAxis"] == "Y"
    assert meta["boundsSpace"] == "local-3d"
    assert set(meta["bbox"]) == {"min", "max"}
    assert meta["modelBbox"] == meta["bbox"]
    assert "animations" in meta and isinstance(meta["animations"], list)
    assert "materials" in meta and isinstance(meta["materials"], list)
    assert meta["materialCount"] == len(meta["materials"])
    assert meta["materialNames"] == [item["name"] for item in meta["materials"]]
    assert meta["meshCount"] >= 1 and meta["vertexCount"] > 0 and meta["triangleCount"] > 0
    _assert_progress(progress)
    _assert_only_models_uploads(storage, expected_upload)
    assert entry in expected_upload
    if suffix != ".zip":
        assert _uploaded(storage, entry) == raw_bytes
    _assert_dataset_geo_untouched(repo)
    # 任务目录内的模型文件原样保留，且原始 raw 对象未被写回。
    assert storage.download_requests == [key]
    raw_file = Path(key).name
    assert (tmp_path / "raw-fixtures" / raw_file).read_bytes() == raw_bytes
    return update, repo, storage, ctx, progress, key


# ---------------------------------------------------------------------------
# 契约与成功路径
# ---------------------------------------------------------------------------


def test_handler_job_type_and_manual_registration() -> None:
    handler = IngestThreeModelHandler()
    assert handler.job_type == "ingest_three_model"
    registry = HandlerRegistry()
    registry.register(handler)
    assert registry.get("ingest_three_model") is handler


def test_single_glb_success_meta_upload_and_writeback(tmp_path: Path) -> None:
    raw = _glb_bytes(extra={**ANIMATION_EXTRA, "animations": [{"name": "Spin"}]})
    update, repo, storage, ctx, progress, key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".glb",
        expected_upload={"source.glb": raw},
        source_format="glb",
        dataset_kwargs={"meta_json": {"origin": "existing-meta"}},
        params={"sourceDatasetId": 999, "targetDatasetId": 888, "unknown": {"x": 1}},
    )
    meta = update.meta_json
    # 直接调用 Handler 只返回增量 update；已有 meta 由 Repository 合并保留（见 Worker 用例）。
    assert "origin" not in meta
    assert repo.dataset_state(DATASET_ID).meta_json == {"origin": "existing-meta"}
    assert meta["fileFormats"] == ["glb"]
    assert meta["fileCount"] == 1 and meta["totalBytes"] == len(raw)
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 0.0]}
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert meta["meshCount"] == 1 and meta["primitiveCount"] == 1
    assert meta["materialCount"] == 1
    assert meta["materialNames"] == ["Body"]
    assert meta["materials"][0]["name"] == "Body"
    assert meta["materials"][0]["baseColor"] == pytest.approx(list(QUAD_COLOR))
    assert meta["animations"] == ["Spin"]
    assert "warnings" not in meta
    # 原始 GLB 字节原样上传（不重写、不重新编码）。
    assert storage.directory_uploads[("gis-models", update.artifact_key)] == raw
    # 只写 gis-models；raw 对象只读取、未修改。
    assert set(storage.directory_uploads) == {("gis-models", update.artifact_key)}
    # 直接调用 Handler 只返回 DatasetUpdate；落库/只读校验由 Repository 在 Worker 中完成。
    assert repo.dataset_state(DATASET_ID).raw_key == key
    assert repo.dataset_state(DATASET_ID).status == "processing"
    assert repo.dataset_state(DATASET_ID).artifact_key is None
    assert progress == [5, 15, 25, 30, 50, 70, 75, 95, 96]
    # 暂存目录位于 output/three，文件名沿用原始 basename。
    assert (ctx.output_dir / "three" / "source.glb").read_bytes() == raw


def test_glb_node_transform_and_mesh_instances_are_counted(tmp_path: Path) -> None:
    doc, binary = _glb_doc(second_mesh=True)
    doc["nodes"] = [
        {"mesh": 0, "translation": [10.0, 0.0, -2.0], "scale": [2.0, 1.0, 1.0]},
        {"mesh": 1},
    ]
    raw = _make_glb(doc, binary)
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        expected_upload={"source.glb": raw},
        source_format="glb",
    )
    meta = update.meta_json
    assert meta["vertexCount"] == 8
    assert meta["triangleCount"] == 4
    assert meta["meshCount"] == 2
    assert meta["primitiveCount"] == 2
    # 节点 0：x 10..14、y 0..1、z -2；节点 1：x 0..2、y 0..1、z 0。
    assert meta["bbox"] == {
        "min": [0.0, 0.0, -2.0],
        "max": [14.0, 1.0, 0.0],
    }


def test_single_gltf_data_uri_embedded(tmp_path: Path) -> None:
    raw, binary = _gltf_bytes(extra=ANIMATION_EXTRA)
    assert b"data:application/octet-stream;base64," in raw
    update, _repo, storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".gltf",
        expected_upload={"source.gltf": raw},
        source_format="gltf",
    )
    meta = update.meta_json
    assert meta["animations"] == ["Spin"]
    assert meta["materialNames"] == ["Body"]
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 0.0]}
    assert meta["fileFormats"] == ["gltf"]
    assert storage.directory_uploads[("gis-models", update.artifact_key)] == raw
    assert len(binary) > 0


def test_gltf_zip_preserves_assets_and_relative_paths(tmp_path: Path) -> None:
    raw_gltf, binary = _gltf_bytes(buffer_uri="data/quad.bin", image_uri="textures/albedo.png")
    archive = _zip_bytes(
        {
            "model.gltf": raw_gltf,
            "data/quad.bin": binary,
            "textures/albedo.png": b"\x89PNG\r\n\x1a\nfake-png",
            "README.txt": b"hello",
        }
    )
    update, _repo, storage, _ctx, progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=archive,
        suffix=".zip",
        expected_upload={
            "model.gltf": raw_gltf,
            "data/quad.bin": binary,
            "textures/albedo.png": b"\x89PNG\r\n\x1a\nfake-png",
            "README.txt": b"hello",
        },
        source_format="gltf",
        entry_file="model.gltf",
    )
    meta = update.meta_json
    assert meta["entryFile"] == "model.gltf"
    assert meta["artifactKey"] == f"three/{DATASET_ID}/model.gltf"
    assert meta["fileCount"] == 4
    assert meta["totalBytes"] == sum(
        len(item)
        for item in (
            raw_gltf,
            binary,
            b"\x89PNG\r\n\x1a\nfake-png",
            b"hello",
        )
    )
    assert meta["fileFormats"] == ["bin", "gltf", "png", "txt"]
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert meta.get("warnings", True)
    assert progress[:7] == [5, 15, 20, 25, 30, 50, 70]
    assert progress[-1] == 96
    # 相对资源保留 ZIP 内原有相对路径（供 three.js 解析）。
    assert ("gis-models", f"three/{DATASET_ID}/data/quad.bin") in storage.directory_uploads
    assert (
        "gis-models",
        f"three/{DATASET_ID}/textures/albedo.png",
    ) in storage.directory_uploads


def test_zip_nested_entry_artifact_key(tmp_path: Path) -> None:
    raw_gltf, binary = _gltf_bytes(buffer_uri="quad.bin")
    archive = _zip_bytes({"assets/models/model.gltf": raw_gltf, "assets/models/quad.bin": binary})
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=archive,
        suffix=".zip",
        expected_upload={
            "assets/models/model.gltf": raw_gltf,
            "assets/models/quad.bin": binary,
        },
        source_format="gltf",
        entry_file="assets/models/model.gltf",
    )
    assert update.artifact_key == f"three/{DATASET_ID}/assets/models/model.gltf"
    assert update.meta_json["artifactKey"] == update.artifact_key


def test_zip_entry_selection_model_name_then_format_priority(tmp_path: Path) -> None:
    glb = _glb_bytes()
    ply = _ascii_ply()
    obj = _obj_text(mtllib=None).encode("utf-8")

    # 无 model.* 时：同为根目录，按 glb > ply > obj 的格式优先级选 glb。
    first = tmp_path / "first"
    archive = _zip_bytes({"z.obj": obj, "scene.ply": ply, "a.glb": glb})
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        first,
        raw_bytes=archive,
        suffix=".zip",
        expected_upload={"z.obj": obj, "scene.ply": ply, "a.glb": glb},
        source_format="glb",
        entry_file="a.glb",
    )
    assert update.meta_json["entryFile"] == "a.glb"

    # 名为 model.* 的入口优先于其它名字（即便位于更深目录）。
    second = tmp_path / "second"
    archive = _zip_bytes({"scene.ply": ply, "nested/model.obj": obj})
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        second,
        raw_bytes=archive,
        suffix=".zip",
        expected_upload={"scene.ply": ply, "nested/model.obj": obj},
        source_format="obj",
        entry_file="nested/model.obj",
    )
    assert update.artifact_key == f"three/{DATASET_ID}/nested/model.obj"


def test_zip_ignores_hidden_and_macosx_entries(tmp_path: Path) -> None:
    glb = _glb_bytes()
    archive = _zip_bytes(
        {
            "__MACOSX/._model.glb": b"not a glb at all",
            "__MACOSX/models/._model.glb": b"junk",
            ".DS_Store": b"junk",
            ".hidden/model.glb": b"junk",
            "models/.secret.glb": b"junk",
            "models/model.glb": glb,
            "models/notes.txt": b"notes",
        }
    )
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=archive,
        suffix=".zip",
        expected_upload={"models/model.glb": glb, "models/notes.txt": b"notes"},
        source_format="glb",
        entry_file="models/model.glb",
    )
    assert update.meta_json["fileCount"] == 2
    assert update.meta_json["fileFormats"] == ["glb", "txt"]


def test_uppercase_raw_suffix_and_basename_preserved(tmp_path: Path) -> None:
    raw = _glb_bytes()
    update, _repo, storage, _ctx, _progress, key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".GLB",
        raw_key="raw/three_model/DRONE.GLB",
        expected_upload={"DRONE.GLB": raw},
        source_format="glb",
    )
    assert key == "raw/three_model/DRONE.GLB"
    assert update.artifact_key == f"three/{DATASET_ID}/DRONE.GLB"
    assert update.meta_json["entryFile"] == "DRONE.GLB"
    assert _uploaded(storage, "DRONE.GLB") == raw


# ---------------------------------------------------------------------------
# OBJ
# ---------------------------------------------------------------------------


def test_obj_single_raw_with_mtllib_warns_and_uses_default_color(tmp_path: Path) -> None:
    raw = _obj_text(mtllib="scene.mtl").encode("utf-8")
    update, _repo, storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".obj",
        expected_upload={"source.obj": raw},
        source_format="obj",
    )
    meta = update.meta_json
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert meta["meshCount"] == 1 and meta["primitiveCount"] == 1
    assert meta["materialCount"] == 1
    assert meta["materialNames"] == ["Frame"]
    # 单文件 raw 没有 MTL 文件，使用默认白色并给出告警。
    assert meta["materials"][0]["baseColor"] == [1.0, 1.0, 1.0, 1.0]
    assert meta["animations"] == []
    assert meta["fileFormats"] == ["obj"]
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 0.0]}
    assert "warnings" in meta and len(meta["warnings"]) >= 1
    assert any("MTL" in warning for warning in meta["warnings"])
    assert storage.directory_uploads[("gis-models", update.artifact_key)] == raw


def test_obj_without_material_directives_has_zero_materials(tmp_path: Path) -> None:
    raw = _obj_text(mtllib=None, material=None).encode("utf-8")
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".obj",
        expected_upload={"source.obj": raw},
        source_format="obj",
    )
    meta = update.meta_json
    assert meta["materialCount"] == 0 and meta["materials"] == []
    assert meta["materialNames"] == []
    assert "warnings" not in meta


def test_obj_zip_with_mtl_parses_material_and_uploads_assets(tmp_path: Path) -> None:
    raw = _obj_text(mtllib="scene.mtl", material="Frame").encode("utf-8")
    mtl = _mtl_text().encode("utf-8")
    texture = b"\x89PNG\r\n\x1a\nfake-png"
    archive = _zip_bytes(
        {
            "models/quad.obj": raw,
            "models/scene.mtl": mtl,
            "models/textures/frame.png": texture,
        }
    )
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=archive,
        suffix=".zip",
        expected_upload={
            "models/quad.obj": raw,
            "models/scene.mtl": mtl,
            "models/textures/frame.png": texture,
        },
        source_format="obj",
        entry_file="models/quad.obj",
    )
    meta = update.meta_json
    assert meta["materialCount"] == 1
    assert meta["materialNames"] == ["Frame"]
    assert meta["materials"][0]["baseColor"] == pytest.approx([0.8, 0.2, 0.1, 1.0])
    assert meta["fileFormats"] == ["mtl", "obj", "png"]
    assert "warnings" not in meta


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"v 0 0 0\nv 1 0 0\n",
        b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\nf 1 2 99\n",
        b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2\n",
        b"v 0 0 nan\nv 1 0 0\nv 0 1 0\nf 1 2 3\n",
        b"\xff\xfe\x00\x81garbage",
    ],
)
def test_malformed_obj_rejected_before_upload(tmp_path: Path, raw: bytes) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=raw, suffix=".obj")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解析 OBJ 模型失败"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    assert storage.download_requests == ["raw/three_model/source.obj"]


# ---------------------------------------------------------------------------
# GLB / GLTF 失败路径
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"glTF",
        b"not a glb file at all",
        _glb_bytes()[:-1],
        b"XXXX" + _glb_bytes()[4:],
    ],
)
def test_malformed_glb_rejected_before_upload(tmp_path: Path, raw: bytes) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=raw, suffix=".glb")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解析 GLB 模型失败"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


def test_glb_with_draco_required_extension_rejected(tmp_path: Path) -> None:
    raw = _glb_bytes(
        extra={"extensionsRequired": ["KHR_draco_mesh_compression"]},
    )
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=raw, suffix=".glb")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="KHR_draco_mesh_compression"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


def test_glb_with_non_triangle_primitive_rejected(tmp_path: Path) -> None:
    raw = _glb_bytes(mode=1)
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=raw, suffix=".glb")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解析 GLB 模型失败"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_uploads == {}


@pytest.mark.parametrize(
    "raw",
    [
        b"{not json",
        b"[]",
        json.dumps({"asset": {"version": "1.0"}}).encode("utf-8"),
    ],
)
def test_malformed_gltf_rejected_before_upload(tmp_path: Path, raw: bytes) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=raw, suffix=".gltf")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解析 GLTF 模型失败"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


@pytest.mark.parametrize(
    ("buffer_uri", "image_uri", "needle"),
    [
        ("quad.bin", None, "仅支持 data"),
        ("http://example.com/quad.bin", None, "外部"),
        ("/abs/quad.bin", None, "绝对路径"),
        ("../evil.bin", None, "穿越"),
        (None, "textures/albedo.png", "仅支持 data"),
        (None, "http://example.com/a.png", "外部"),
        (None, "../a.png", "穿越"),
    ],
)
def test_single_raw_gltf_external_resources_rejected(
    tmp_path: Path, buffer_uri: str | None, image_uri: str | None, needle: str
) -> None:
    raw, _binary = _gltf_bytes(buffer_uri=buffer_uri, image_uri=image_uri)
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=raw, suffix=".gltf")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解析 GLTF 模型失败") as excinfo:
        IngestThreeModelHandler().run(ctx)
    assert needle in str(excinfo.value)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


@pytest.mark.parametrize(
    ("buffer_uri", "extra_files"),
    [
        ("../evil.bin", {"evil.bin": b"\x00" * 16}),
        ("/etc/passwd", {}),
        ("missing.bin", {}),
        ("textures/../../evil.bin", {"evil.bin": b"\x00" * 16}),
    ],
)
def test_zip_gltf_buffer_traversal_missing_rejected(
    tmp_path: Path, buffer_uri: str, extra_files: dict[str, bytes]
) -> None:
    raw_gltf, _binary = _gltf_bytes(buffer_uri=buffer_uri)
    files = {"model.gltf": raw_gltf, **extra_files}
    archive = _zip_bytes(files)
    settings, repo, storage, _key = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/three_model/model.zip"
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解析 GLTF 模型失败"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    assert not (tmp_path / "evil.bin").exists()


# ---------------------------------------------------------------------------
# STL
# ---------------------------------------------------------------------------


def test_ascii_stl_success(tmp_path: Path) -> None:
    raw = _ascii_stl()
    update, _repo, storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".stl",
        expected_upload={"source.stl": raw},
        source_format="stl",
    )
    meta = update.meta_json
    assert meta["vertexCount"] == 6 and meta["triangleCount"] == 2
    assert meta["meshCount"] == 1 and meta["primitiveCount"] == 1
    assert meta["materialCount"] == 0 and meta["materials"] == []
    assert meta["materialNames"] == [] and meta["animations"] == []
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 0.0]}
    assert meta["fileFormats"] == ["stl"]
    assert "warnings" not in meta
    assert storage.directory_uploads[("gis-models", update.artifact_key)] == raw


def test_binary_stl_success_even_when_header_starts_with_solid(tmp_path: Path) -> None:
    raw = _binary_stl(header=b"solid binary STL with misleading header")
    assert raw.startswith(b"solid")
    update, _repo, storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".stl",
        expected_upload={"source.stl": raw},
        source_format="stl",
    )
    meta = update.meta_json
    assert meta["vertexCount"] == 6 and meta["triangleCount"] == 2
    assert meta["meshCount"] == 1 and meta["materialCount"] == 0
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 0.0]}
    assert storage.directory_uploads[("gis-models", update.artifact_key)] == raw


def _stl_malformed_cases() -> list[bytes]:
    ascii_raw = _ascii_stl()
    binary_raw = _binary_stl()
    return [
        b"",
        b"garbage that is neither stl",
        binary_raw[:-1],
        binary_raw + b"\x00" * 50,
        b"\x00" * 80 + struct.pack("<I", 0),
        ascii_raw.replace(b"endsolid quad", b""),
        ascii_raw.replace(b"vertex 2.0 0.0 0.0", b"vertex 2.0 0.0"),
        ascii_raw.replace(b"facet normal 0 0 1", b"facet normal 0 0 1 9", 1),
        ascii_raw.replace(b"endfacet", b"endfacet extra junk", 1),
        ascii_raw.replace(b"vertex 0.0 0.0 0.0", b"vertex nan 0.0 0.0", 1),
        ascii_raw.replace(b"outer loop", b"outer loops", 1),
    ]


@pytest.mark.parametrize("raw", _stl_malformed_cases())
def test_malformed_stl_rejected_before_upload(tmp_path: Path, raw: bytes) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=raw, suffix=".stl")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解析 STL 模型失败"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


# ---------------------------------------------------------------------------
# PLY
# ---------------------------------------------------------------------------


def test_ascii_ply_success_with_extra_properties_and_quad_face(tmp_path: Path) -> None:
    raw = _ascii_ply()
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".ply",
        expected_upload={"source.ply": raw},
        source_format="ply",
    )
    meta = update.meta_json
    assert meta["vertexCount"] == 5 and meta["triangleCount"] == 3
    assert meta["meshCount"] == 1 and meta["primitiveCount"] == 1
    assert meta["materialCount"] == 0 and meta["materials"] == []
    assert meta["animations"] == []
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 3.0]}
    assert meta["fileFormats"] == ["ply"]
    assert "warnings" not in meta


@pytest.mark.parametrize("endian", ["<", ">"])
def test_binary_ply_little_and_big_endian_success(tmp_path: Path, endian: str) -> None:
    raw = _binary_ply(endian)
    update, _repo, storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".ply",
        expected_upload={"source.ply": raw},
        source_format="ply",
    )
    meta = update.meta_json
    assert meta["vertexCount"] == 5 and meta["triangleCount"] == 3
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 3.0]}
    assert meta["meshCount"] == 1 and meta["materialCount"] == 0
    assert storage.directory_uploads[("gis-models", update.artifact_key)] == raw


def _ply_malformed_cases() -> list[bytes]:
    ascii_raw = _ascii_ply()
    binary_raw = _binary_ply("<")
    point_cloud = (
        b"ply\nformat ascii 1.0\nelement vertex 1\n"
        b"property float x\nproperty float y\nproperty float z\nend_header\n0 0 0\n"
    )
    return [
        b"",
        b"not a ply file",
        ascii_raw.replace(b"end_header", b"bogus_header"),
        ascii_raw.replace(b"format ascii 1.0", b"format binary_middle_endian 1.0"),
        ascii_raw.replace(b"format ascii 1.0", b"format ascii 2.0"),
        ascii_raw.replace(b"property float z\n", b"", 1),
        ascii_raw.replace(b"3 0 1 2", b"3 0 1 9", 1),
        ascii_raw.replace(b"3 0 1 2", b"2 0 1", 1),
        ascii_raw.replace(b"0.0 0.0 0.0 0 0 1", b"nan 0.0 0.0 0 0 1", 1),
        ascii_raw + b"1 2 3\n",
        point_cloud,
        binary_raw[:-3],
        binary_raw + b"\x00",
    ]


@pytest.mark.parametrize("raw", _ply_malformed_cases())
def test_malformed_ply_rejected_before_upload(tmp_path: Path, raw: bytes) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=raw, suffix=".ply")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解析 PLY 模型失败"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


def test_ply_binary_face_index_out_of_range_rejected(tmp_path: Path) -> None:
    raw = _binary_ply("<", faces=[[0, 1, 99]])
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=raw, suffix=".ply")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="越界顶点索引"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_uploads == {}


# ---------------------------------------------------------------------------
# FBX（ASCII + 二进制）
# ---------------------------------------------------------------------------


def _assert_fbx_meta(meta: dict[str, Any]) -> None:
    assert meta["sourceFormat"] == "fbx"
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert meta["meshCount"] == 1 and meta["primitiveCount"] == 1
    assert meta["materialCount"] == 1
    assert meta["materialNames"] == ["Frame"]
    assert meta["materials"][0]["name"] == "Frame"
    assert meta["materials"][0]["baseColor"] == pytest.approx([0.8, 0.2, 0.1, 1.0])
    assert meta["animations"] == ["Take 001"]
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 0.0]}
    assert meta["fileFormats"] == ["fbx"]


def test_ascii_fbx_success(tmp_path: Path) -> None:
    raw = _ascii_fbx()
    update, _repo, storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".fbx",
        expected_upload={"source.fbx": raw},
        source_format="fbx",
    )
    _assert_fbx_meta(update.meta_json)
    assert "warnings" not in update.meta_json
    assert storage.directory_uploads[("gis-models", update.artifact_key)] == raw


def test_ascii_fbx_multiple_materials_and_animation_stacks(tmp_path: Path) -> None:
    raw = _ascii_fbx(
        material_defs=(
            ("Frame", (0.8, 0.2, 0.1)),
            ("Glass", (0.1, 0.9, 1.0)),
        ),
        stacks=("Take 001", "Idle"),
    )
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".fbx",
        expected_upload={"source.fbx": raw},
        source_format="fbx",
    )
    meta = update.meta_json
    assert meta["materialCount"] == 2
    assert meta["materialNames"] == ["Frame", "Glass"]
    assert meta["materials"][1]["baseColor"] == pytest.approx([0.1, 0.9, 1.0, 1.0])
    assert meta["animations"] == ["Take 001", "Idle"]


@pytest.mark.parametrize(
    ("version", "compress_arrays"),
    [(7400, False), (7400, True), (7500, False), (7500, True)],
)
def test_binary_fbx_success_versions_and_array_encodings(
    tmp_path: Path, version: int, compress_arrays: bool
) -> None:
    raw = _binary_fbx(version=version, compress_arrays=compress_arrays)
    assert raw.startswith(_FBX_BINARY_MAGIC)
    update, _repo, storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".fbx",
        expected_upload={"source.fbx": raw},
        source_format="fbx",
    )
    _assert_fbx_meta(update.meta_json)
    assert "warnings" not in update.meta_json
    assert storage.directory_uploads[("gis-models", update.artifact_key)] == raw


def test_binary_fbx_quad_polygon_and_no_material_or_animation(tmp_path: Path) -> None:
    raw = _binary_fbx(
        polygon_indices=[0, 1, 2, -4],
        material_defs=(),
        stacks=(),
    )
    update, _repo, _storage, _ctx, _progress, _key = _assert_clean_success(
        tmp_path,
        raw_bytes=raw,
        suffix=".fbx",
        expected_upload={"source.fbx": raw},
        source_format="fbx",
    )
    meta = update.meta_json
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert meta["materialCount"] == 0 and meta["materials"] == []
    assert meta["animations"] == []
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 0.0]}


def _fbx_malformed_cases() -> list[bytes]:
    ascii_raw = _ascii_fbx()
    binary_raw = _binary_fbx()
    corrupt = bytearray(binary_raw)
    struct.pack_into("<I", corrupt, 27, len(binary_raw) + 500)
    return [
        b"",
        b"definitely not an fbx file",
        ascii_raw[: ascii_raw.find(b"PolygonVertexIndex")],
        _ascii_fbx(version=6000),
        _ascii_fbx(with_geometry=False),
        b"Kaydara FBX Binary  \x00\x1a\x01" + struct.pack("<I", 7400) + b"\x00" * 64,
        _FBX_BINARY_MAGIC + struct.pack("<I", 6100) + b"\x00" * 64,
        binary_raw[:-20],
        bytes(corrupt),
    ]


@pytest.mark.parametrize("raw", _fbx_malformed_cases())
def test_malformed_fbx_rejected_before_upload(tmp_path: Path, raw: bytes) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=raw, suffix=".fbx")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解析 FBX 模型失败"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


def test_binary_fbx_corrupt_array_encoding_rejected(tmp_path: Path) -> None:
    raw = bytearray(_binary_fbx())
    # 第一个 Geometry 的 Vertices 数组编码字段位于二进制流中部；直接扫描 'd' 数组头。
    position = raw.find(b"Vertices")
    assert position > 0
    array_header = position + len(b"Vertices")
    # 节点名后紧跟属性：类型 'd'(0x64)，随后 length/encoding/compressedLength。
    assert raw[array_header] == ord("d")
    struct.pack_into("<I", raw, array_header + 5, 7)
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=bytes(raw), suffix=".fbx")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解析 FBX 模型失败") as excinfo:
        IngestThreeModelHandler().run(ctx)
    assert "不支持的数组编码" in str(excinfo.value)
    assert storage.directory_uploads == {}


# ---------------------------------------------------------------------------
# ZIP 安全 / 限额 / 空归档
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "archive_bytes",
    [
        _zip_bytes({"../evil.glb": _glb_bytes()}),
        _zip_bytes({"a/../../evil.glb": _glb_bytes()}),
        _zip_bytes({"/abs/evil.glb": _glb_bytes()}),
        _zip_bytes({"C:/evil.glb": _glb_bytes()}),
    ],
)
def test_zip_slip_absolute_and_windows_drive_members_rejected(
    tmp_path: Path, archive_bytes: bytes
) -> None:
    settings, repo, storage, _key = _make_env(
        tmp_path, raw_bytes=archive_bytes, suffix=".zip", raw_key="raw/three_model/bad.zip"
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解包失败"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    assert not (tmp_path / "evil.glb").exists()
    assert not (tmp_path.parent / "evil.glb").exists()


def test_zip_symlink_member_rejected(tmp_path: Path) -> None:
    archive = _zip_with_symlink(
        "models/model.glb", "/etc/passwd", {"models/real.glb": _glb_bytes()}
    )
    settings, repo, storage, _key = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/three_model/link.zip"
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="解包失败") as excinfo:
        IngestThreeModelHandler().run(ctx)
    assert "符号链接" in str(excinfo.value)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    assert not (ctx.input_dir / "extracted" / "models" / "model.glb").exists()


def test_zip_empty_and_no_supported_model_rejected(tmp_path: Path) -> None:
    for name, archive, needle in (
        ("empty", _zip_bytes({}), "归档为空"),
        (
            "readme",
            _zip_bytes({"README.md": b"hello", "data/config.json": b"{}"}),
            "未找到受支持的模型文件",
        ),
        (
            "hidden-only",
            _zip_bytes({".hidden.glb": _glb_bytes(), "__MACOSX/junk.glb": b"junk"}),
            "可上传的普通文件",
        ),
    ):
        base = tmp_path / name
        settings, repo, storage, _key = _make_env(
            base, raw_bytes=archive, suffix=".zip", raw_key=f"raw/three_model/{name}.zip"
        )
        ctx, _progress = _make_context(settings, repo, storage)
        with pytest.raises(HandlerError, match=needle):
            IngestThreeModelHandler().run(ctx)
        assert storage.directory_upload_calls == []
        assert storage.directory_uploads == {}


def test_zip_file_count_limit_enforced(tmp_path: Path) -> None:
    archive = _zip_bytes({"model.glb": _glb_bytes(), "extra.txt": b"x"})
    settings, repo, storage, _key = _make_env(
        tmp_path,
        raw_bytes=archive,
        suffix=".zip",
        raw_key="raw/three_model/many.zip",
        settings_overrides={"max_zip_files": 1},
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="MAX_ZIP_FILES=1"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


def test_zip_extract_byte_limit_enforced(tmp_path: Path) -> None:
    glb = _glb_bytes()
    archive = _zip_bytes({"model.glb": glb})
    settings, repo, storage, _key = _make_env(
        tmp_path,
        raw_bytes=archive,
        suffix=".zip",
        raw_key="raw/three_model/bomb.zip",
        settings_overrides={"max_extract_bytes": 16},
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="MAX_EXTRACT_BYTES=16"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    assert not list((ctx.input_dir / "extracted").glob("**/*.glb"))


def test_zip_suffix_requires_real_zip_and_nonzip_does_not_sniff(tmp_path: Path) -> None:
    glb = _glb_bytes()
    # .zip 但内容不是 ZIP -> 明确拒绝。
    first = tmp_path / "fake-zip"
    settings, repo, storage, _key = _make_env(
        first, raw_bytes=glb, suffix=".zip", raw_key="raw/three_model/fake.zip"
    )
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="不是合法的 ZIP"):
        IngestThreeModelHandler().run(ctx)
    assert storage.directory_upload_calls == []

    # .glb 但内容是 ZIP：不做魔数嗅探，按 GLB 解析失败。
    second = tmp_path / "zip-as-glb"
    settings2, repo2, storage2, _key2 = _make_env(
        second,
        raw_bytes=_zip_bytes({"model.glb": glb}),
        suffix=".glb",
        raw_key="raw/three_model/zip-as-glb.glb",
    )
    ctx2, _progress2 = _make_context(settings2, repo2, storage2)
    with pytest.raises(HandlerError, match="解析 GLB 模型失败"):
        IngestThreeModelHandler().run(ctx2)
    assert storage2.directory_upload_calls == []
    assert storage2.directory_uploads == {}


# ---------------------------------------------------------------------------
# 数据集 / raw_key 校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("category", ["vector", "imagery", "terrain", "gravity_field"])
def test_wrong_dataset_category_rejected_before_io(tmp_path: Path, category: str) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_glb_bytes(), category=category)
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="three_model"):
        IngestThreeModelHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


def test_v7_model_3d_category_accepted_and_model_format_recorded(tmp_path: Path) -> None:
    """V7 将 three_model 合并进 model_3d：独立模型按 model_3d 类别应可入库。"""

    settings, repo, storage, _key = _make_env(
        tmp_path,
        raw_bytes=_glb_bytes(),
        raw_key="raw/model_3d/source.glb",
        category="model_3d",
    )
    update, _ctx, _progress = _run(settings, repo, storage)
    assert update.status == "ready"
    assert repo.dataset_state(DATASET_ID).category == "model_3d"
    assert update.artifact_key == f"three/{DATASET_ID}/source.glb"
    assert update.meta_json["sourceFormat"] == "glb"
    assert update.meta_json["modelFormat"] == "glb"
    assert storage.directory_uploads[("gis-models", update.artifact_key)] == _glb_bytes()


def test_job_dataset_mismatch_rejected_before_io(tmp_path: Path) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_glb_bytes())
    ctx, _progress = _make_context(settings, repo, storage, job_dataset_id=DATASET_ID + 1)
    with pytest.raises(HandlerError, match=r"job\.dataset_id"):
        IngestThreeModelHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize("raw_value", ["", "   ", None])
def test_missing_raw_key_rejected_before_io(tmp_path: Path, raw_value: Any) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_glb_bytes())
    repo.datasets[DATASET_ID].raw_key = raw_value
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="raw_key"):
        IngestThreeModelHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize(
    ("raw_key", "needle"),
    [
        ("../evil.glb", "raw_key 非法"),
        ("raw/three_model/../../evil.glb", "raw_key 非法"),
        ("raw\\three_model\\evil.glb", "raw_key 非法"),
        ("/vsi/foo.glb", "raw_key 非法"),
        ("vsi_curl/model.glb", "raw_key 非法"),
        ("raw/vsi_curl/model.glb", "vsi"),
        ("raw/three_model/model.exe", "仅支持"),
        ("raw/three_model/model", "仅支持"),
        ("raw/three_model/model.tar.gz", "仅支持"),
        ("raw/three_model/model.tif", "仅支持"),
    ],
)
def test_unsafe_or_unsupported_raw_key_rejected_before_download(
    tmp_path: Path, raw_key: str, needle: str
) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_glb_bytes(), raw_key=raw_key)
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError) as excinfo:
        IngestThreeModelHandler().run(ctx)
    assert needle in str(excinfo.value)
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []


# ---------------------------------------------------------------------------
# 存储错误 / 上传校验 / 取消
# ---------------------------------------------------------------------------


def test_download_failure_is_wrapped_as_handler_error(tmp_path: Path) -> None:
    settings, repo, storage, _key = _make_env(tmp_path, raw_bytes=_glb_bytes())
    storage.download_error = StorageError("raw 对象暂时不可用")
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="下载原始模型失败") as excinfo:
        IngestThreeModelHandler().run(ctx)
    assert "raw 对象暂时不可用" in str(excinfo.value)
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


class _MutatingStorage(FakeStorage):
    """在真实上传后篡改返回结果，验证 Handler 对上传回执的严格校验。"""

    def __init__(self, raw_files: dict[str, Path], mutate: Any) -> None:
        super().__init__(raw_files)
        self._mutate = mutate

    def upload_directory(self, *args: Any, **kwargs: Any) -> DirectoryUploadResult:
        result = super().upload_directory(*args, **kwargs)
        return self._mutate(result)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda result: replace(result, bucket="gis-raw"),
        lambda result: replace(result, prefix=f"models/{DATASET_ID}"),
        lambda result: replace(result, file_count=result.file_count + 1),
        lambda result: replace(result, total_bytes=result.total_bytes + 1),
        lambda result: replace(result, uploaded_keys=()),
        lambda result: replace(
            result, uploaded_keys=(*result.uploaded_keys, f"three/{DATASET_ID}/extra.bin")
        ),
        lambda result: replace(result, uploaded_keys=tuple(result.uploaded_keys[:-1])),
    ],
)
def test_upload_result_verification_rejects_mismatch(tmp_path: Path, mutation: Any) -> None:
    raw = _glb_bytes()
    settings, repo, base_storage, _key = _make_env(tmp_path, raw_bytes=raw)
    storage = _MutatingStorage(base_storage.raw_files, mutation)
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match="上传结果校验失败"):
        IngestThreeModelHandler().run(ctx)
    # 即使回执被篡改，数据集也不能被误标为 ready。
    assert repo.dataset_state(DATASET_ID).status == "processing"


class _RaisingUploadStorage(FakeStorage):
    def __init__(self, raw_files: dict[str, Path], error: BaseException) -> None:
        super().__init__(raw_files)
        self._error = error

    def upload_directory(self, *args: Any, **kwargs: Any) -> DirectoryUploadResult:
        raise self._error


@pytest.mark.parametrize(
    ("error", "needle"),
    [
        (StorageError("S3 暂时不可用"), "上传 Three.js 模型产物到 gis-models 失败"),
        (RuntimeError("连接被重置"), "上传 Three.js 模型产物到 gis-models 失败"),
        (UploadCanceledError("上传被存储层取消"), "上传被取消"),
    ],
)
def test_upload_exceptions_are_wrapped_as_chinese_handler_error(
    tmp_path: Path, error: BaseException, needle: str
) -> None:
    raw = _glb_bytes()
    settings, repo, base_storage, _key = _make_env(tmp_path, raw_bytes=raw)
    storage = _RaisingUploadStorage(base_storage.raw_files, error)
    ctx, _progress = _make_context(settings, repo, storage)
    with pytest.raises(HandlerError, match=needle):
        IngestThreeModelHandler().run(ctx)
    assert repo.dataset_state(DATASET_ID).status == "processing"


def test_cancellation_before_download_and_after_entry_located(tmp_path: Path) -> None:
    raw = _glb_bytes()
    # 1) 开始前已取消：不下载、不上传、无进度。
    first = tmp_path / "pre"
    settings, repo, storage, _key = _make_env(first, raw_bytes=raw)
    event = threading.Event()
    event.set()
    ctx, progress = _make_context(settings, repo, storage, cancel_event=event)
    with pytest.raises(TaskCanceledError):
        IngestThreeModelHandler().run(ctx)
    assert progress == []
    assert storage.download_requests == []
    assert storage.directory_upload_calls == []

    # 2) 入口定位后的进度回调触发取消：下载完成，但解析/上传前即中止。
    second = tmp_path / "mid"
    settings2, repo2, storage2, key2 = _make_env(second, raw_bytes=raw)
    event2 = threading.Event()
    seen: list[int] = []

    def cancel_at_30(value: int) -> None:
        seen.append(value)
        if value >= 30:
            event2.set()

    ctx2, _progress2 = _make_context(
        settings2,
        repo2,
        storage2,
        cancel_event=event2,
        progress_callback=cancel_at_30,
    )
    with pytest.raises(TaskCanceledError):
        IngestThreeModelHandler().run(ctx2)
    assert seen == [5, 15, 25, 30]
    assert storage2.download_requests == [key2]
    assert storage2.directory_upload_calls == []
    assert storage2.directory_uploads == {}


def test_cancellation_before_and_during_upload(tmp_path: Path) -> None:
    raw = _glb_bytes()
    # 1) 进度 70（暂存完成）时取消：不调用 upload_directory。
    first = tmp_path / "before-upload"
    settings, repo, storage, _key = _make_env(first, raw_bytes=raw)
    event = threading.Event()
    seen: list[int] = []

    def cancel_at_70(value: int) -> None:
        seen.append(value)
        if value >= 70:
            event.set()

    ctx, _progress = _make_context(
        settings, repo, storage, cancel_event=event, progress_callback=cancel_at_70
    )
    with pytest.raises(TaskCanceledError):
        IngestThreeModelHandler().run(ctx)
    assert 70 in seen
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}

    # 2) 上传回调（进度 75）时取消：FakeStorage 抛出 UploadCanceledError -> TaskCanceledError。
    second = tmp_path / "during-upload"
    settings2, repo2, storage2, _key2 = _make_env(second, raw_bytes=raw)
    event2 = threading.Event()
    seen2: list[int] = []

    def cancel_at_75(value: int) -> None:
        seen2.append(value)
        if value >= 75:
            event2.set()

    ctx2, _progress2 = _make_context(
        settings2, repo2, storage2, cancel_event=event2, progress_callback=cancel_at_75
    )
    with pytest.raises(TaskCanceledError):
        IngestThreeModelHandler().run(ctx2)
    assert 75 in seen2
    assert storage2.directory_upload_calls == []
    assert storage2.directory_uploads == {}
    assert repo2.dataset_state(DATASET_ID).status == "processing"


def test_zip_cancel_after_extraction_stops_before_parse(tmp_path: Path) -> None:
    archive = _zip_bytes({"model.glb": _glb_bytes(), "notes.txt": b"x"})
    settings, repo, storage, _key = _make_env(
        tmp_path, raw_bytes=archive, suffix=".zip", raw_key="raw/three_model/a.zip"
    )
    event = threading.Event()
    seen: list[int] = []

    def cancel_at_25(value: int) -> None:
        seen.append(value)
        if value >= 25:
            event.set()

    ctx, _progress = _make_context(
        settings, repo, storage, cancel_event=event, progress_callback=cancel_at_25
    )
    with pytest.raises(TaskCanceledError):
        IngestThreeModelHandler().run(ctx)
    assert 25 in seen
    assert storage.download_requests == ["raw/three_model/a.zip"]
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}


# ---------------------------------------------------------------------------
# Worker / JobProcessor 端到端
# ---------------------------------------------------------------------------


def _make_processor(settings: Any, repo: InMemoryRepository, storage: Any) -> JobProcessor:
    registry = HandlerRegistry()
    registry.register(IngestThreeModelHandler())
    return JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )


def test_worker_pipeline_success_updates_same_dataset_and_cleans_job_dir(
    tmp_path: Path,
) -> None:
    raw = _glb_bytes(extra=ANIMATION_EXTRA)
    settings, repo, storage, key = _make_env(
        tmp_path,
        raw_bytes=raw,
        raw_key="raw/three_model/drone.glb",
        dataset_kwargs={"meta_json": {"origin": "upload"}},
    )
    job = repo.add_job(
        1,
        dataset_id=DATASET_ID,
        job_type="ingest_three_model",
        queue="heavy",
        params_json={},
    )
    assert job.queue == "heavy"
    processor = _make_processor(settings, repo, storage)
    outcome = processor.handle_message(
        JobMessage(
            job_id=1,
            dataset_id=DATASET_ID,
            job_type="ingest_three_model",
            trace_id="trace-three",
        ),
        queue="heavy",
    )
    assert outcome == JobOutcome.SUCCEEDED
    state = repo.job_state(1)
    assert state.status == "succeeded" and state.progress == 100
    assert state.started_at is not None and state.finished_at is not None
    assert state.error_message is None

    assert list(repo.datasets) == [DATASET_ID], "直接任务不得创建派生数据集"
    dataset = repo.dataset_state(DATASET_ID)
    assert dataset.id == DATASET_ID
    assert dataset.category == "three_model"
    assert dataset.status == "ready"
    assert dataset.artifact_key == f"three/{DATASET_ID}/drone.glb"
    assert dataset.raw_key == key
    assert dataset.bbox == SOURCE_BBOX
    assert (dataset.center_lng, dataset.center_lat, dataset.center_alt) == pytest.approx(
        SOURCE_CENTER
    )
    meta = dataset.meta_json
    assert meta["origin"] == "upload"
    assert meta["kind"] == "three_model" and meta["generator"] == "ingest_three_model"
    assert meta["sourceKey"] == key
    assert meta["artifactKey"] == dataset.artifact_key
    assert meta["sourceFormat"] == "glb"
    assert meta["entryFile"] == "drone.glb"
    assert meta["animations"] == ["Spin"]
    assert meta["vertexCount"] == 4 and meta["triangleCount"] == 2
    assert meta["fileCount"] == 1 and meta["totalBytes"] == len(raw)
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 0.0]}
    assert set(storage.directory_uploads) == {("gis-models", dataset.artifact_key)}
    assert storage.directory_uploads[("gis-models", dataset.artifact_key)] == raw
    # Worker 的 finally 清理任务目录（含 input 下载物与 output/three 暂存）。
    assert not (settings.work_dir / "job_1").exists()


def test_worker_cleans_job_dir_on_parse_failure(tmp_path: Path) -> None:
    settings, repo, storage, _key = _make_env(
        tmp_path,
        raw_bytes=b"this is definitely not a valid glb",
        raw_key="raw/three_model/broken.glb",
        settings_overrides={"max_retries": 1},
    )
    repo.add_job(
        1,
        dataset_id=DATASET_ID,
        job_type="ingest_three_model",
        queue="heavy",
        params_json={},
    )
    processor = _make_processor(settings, repo, storage)
    outcome = processor.handle_message(
        JobMessage(job_id=1, dataset_id=DATASET_ID, job_type="ingest_three_model"),
        queue="heavy",
    )
    assert outcome == JobOutcome.FAILED
    state = repo.job_state(1)
    assert state.status == "failed"
    assert state.error_message is not None
    assert "HandlerError" in state.error_message
    assert "GLB" in state.error_message
    assert repo.dataset_state(DATASET_ID).status == "failed"
    assert repo.dataset_state(DATASET_ID).artifact_key is None
    assert storage.directory_upload_calls == []
    assert storage.directory_uploads == {}
    assert not (settings.work_dir / "job_1").exists()


def test_worker_cleans_job_dir_on_zip_extraction_failure(tmp_path: Path) -> None:
    archive = _zip_bytes({"../evil.glb": _glb_bytes()})
    settings, repo, storage, _key = _make_env(
        tmp_path,
        raw_bytes=archive,
        suffix=".zip",
        raw_key="raw/three_model/evil.zip",
        settings_overrides={"max_retries": 1},
    )
    repo.add_job(
        1,
        dataset_id=DATASET_ID,
        job_type="ingest_three_model",
        queue="heavy",
        params_json={},
    )
    processor = _make_processor(settings, repo, storage)
    outcome = processor.handle_message(
        JobMessage(job_id=1, dataset_id=DATASET_ID, job_type="ingest_three_model"),
        queue="heavy",
    )
    assert outcome == JobOutcome.FAILED
    assert "解包" in (repo.job_state(1).error_message or "")
    assert not (settings.work_dir / "job_1").exists()
    assert not (tmp_path / "evil.glb").exists()
    assert storage.directory_upload_calls == []


def test_worker_pipeline_for_zip_keeps_raw_dataset_row_and_assets(tmp_path: Path) -> None:
    raw_gltf, binary = _gltf_bytes(buffer_uri="quad.bin")
    archive = _zip_bytes({"bundle/model.gltf": raw_gltf, "bundle/quad.bin": binary})
    settings, repo, storage, key = _make_env(
        tmp_path,
        raw_bytes=archive,
        suffix=".zip",
        raw_key="raw/three_model/bundle.zip",
        dataset_kwargs={"bbox": None, "center_lng": None, "center_lat": None, "center_alt": None},
    )
    repo.add_job(
        7,
        dataset_id=DATASET_ID,
        job_type="ingest_three_model",
        queue="heavy",
        params_json={"any": "ignored"},
    )
    processor = _make_processor(settings, repo, storage)
    outcome = processor.handle_message(
        JobMessage(job_id=7, dataset_id=DATASET_ID, job_type="ingest_three_model"),
        queue="heavy",
    )
    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(DATASET_ID)
    assert dataset.id == DATASET_ID and dataset.raw_key == key
    assert dataset.status == "ready"
    assert dataset.artifact_key == f"three/{DATASET_ID}/bundle/model.gltf"
    # 局部三维 bbox 只进入 meta；数据集地理 bbox 保持原值（此处为空）。
    assert dataset.bbox is None
    assert dataset.center_lng is None and dataset.center_lat is None
    assert dataset.center_alt is None
    meta = dataset.meta_json
    assert meta["bbox"] == {"min": [0.0, 0.0, 0.0], "max": [2.0, 1.0, 0.0]}
    assert meta["fileCount"] == 2
    assert meta["entryFile"] == "bundle/model.gltf"
    uploaded = {
        key_: value
        for (bucket, key_), value in storage.directory_uploads.items()
        if bucket == "gis-models"
    }
    assert uploaded == {
        f"three/{DATASET_ID}/bundle/model.gltf": raw_gltf,
        f"three/{DATASET_ID}/bundle/quad.bin": binary,
    }
    assert not (settings.work_dir / "job_7").exists()
