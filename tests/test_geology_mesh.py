"""Tests for ``geology_mesh``: closed stratum solids, metric UVs and GLB encoding."""

from __future__ import annotations

import dataclasses
import json
import math
import struct
from collections import Counter
from typing import Any

import pytest

from gis_processor.handlers.geology_mesh import (
    GeologyMeshError,
    StratumMesh,
    StratumSurface,
    build_mesh,
    default_color,
    encode_glb,
    safe_code,
    stratum_path,
)
from gis_processor.handlers.model_convert_core import parse_glb_bytes

Vec3 = tuple[float, float, float]

_BASE_KWARGS: dict[str, Any] = {
    "index": 1,
    "stratum_code": "Q3",
    "stratum_name": "第四系",
    "lithology_code": "sandstone",
    "min_east": 0.0,
    "max_east": 10.0,
    "min_north": 0.0,
    "max_north": 20.0,
    "origin_alt": 100.0,
}


# ---------------------------------------------------------------------------
# Builders / geometry helpers
# ---------------------------------------------------------------------------


def _constant_pair(
    height: int, width: int, top: float, bottom: float
) -> tuple[list[list[float]], list[list[float]]]:
    return (
        [[top] * width for _ in range(height)],
        [[bottom] * width for _ in range(height)],
    )


def _make(
    top: Any,
    bottom: Any,
    **overrides: Any,
) -> StratumMesh:
    kwargs = {**_BASE_KWARGS, "top": top, "bottom": bottom, **overrides}
    return build_mesh(**kwargs)


def _sloped_pair(
    height: int = 4,
    width: int = 5,
    *,
    min_east: float = 0.0,
    max_east: float = 40.0,
    min_north: float = 0.0,
    max_north: float = 30.0,
    base_top: float = 100.0,
) -> tuple[list[list[float]], list[list[float]]]:
    east = [min_east + (max_east - min_east) * (j / (width - 1)) for j in range(width)]
    north = [max_north - (max_north - min_north) * (i / (height - 1)) for i in range(height)]
    top = [
        [base_top + 0.5 * east[j] + 0.25 * north[i] for j in range(width)] for i in range(height)
    ]
    bottom = [
        [base_top - 10.0 + 0.4 * east[j] + 0.1 * north[i] for j in range(width)]
        for i in range(height)
    ]
    return top, bottom


def _cross(a: Vec3, b: Vec3, c: Vec3) -> Vec3:
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    ac = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    return (
        ab[1] * ac[2] - ab[2] * ac[1],
        ab[2] * ac[0] - ab[0] * ac[2],
        ab[0] * ac[1] - ab[1] * ac[0],
    )


def _length(v: Vec3) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _unit(v: Vec3) -> Vec3:
    length = _length(v)
    return (v[0] / length, v[1] / length, v[2] / length)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _triangles(mesh: StratumMesh) -> list[tuple[int, int, int]]:
    indices = mesh.indices
    return [(indices[k], indices[k + 1], indices[k + 2]) for k in range(0, len(indices), 3)]


def _merged_positions(mesh: StratumMesh) -> tuple[list[int], int]:
    """Merge vertices by exact position; return (old->merged map, merged count)."""

    ids: dict[Vec3, int] = {}
    remap: list[int] = []
    for position in mesh.positions:
        if position not in ids:
            ids[position] = len(ids)
        remap.append(ids[position])
    return remap, len(ids)


def _assert_watertight(mesh: StratumMesh, *, expected_merged: int) -> None:
    """Position-merged geometry is a closed oriented 2-manifold (Euler=2)."""

    remap, merged_count = _merged_positions(mesh)
    assert merged_count == expected_merged
    directed: Counter[tuple[int, int]] = Counter()
    used: set[int] = set()
    for a, b, c in _triangles(mesh):
        ra, rb, rc = remap[a], remap[b], remap[c]
        assert len({ra, rb, rc}) == 3, "顶点合并后出现退化三角形"
        area = 0.5 * _length(_cross(mesh.positions[a], mesh.positions[b], mesh.positions[c]))
        assert area > 1e-9, f"三角形面积退化: {area}"
        used.update((ra, rb, rc))
        directed[(ra, rb)] += 1
        directed[(rb, rc)] += 1
        directed[(rc, ra)] += 1
    assert used == set(range(merged_count)), "存在未被任何三角形引用的顶点"
    # 每条有向边恰好一次，且其反向边也恰好一次 => 每条无向边恰被两个三角形反向共享。
    assert len(directed) == 3 * mesh.triangle_count
    for (a, b), count in directed.items():
        assert count == 1, f"有向边 ({a}, {b}) 出现 {count} 次"
        assert directed.get((b, a), 0) == 1, f"边 ({a}, {b}) 缺少反向面"
    edge_count = len(directed) // 2
    assert edge_count * 2 == len(directed)
    assert merged_count - edge_count + mesh.triangle_count == 2, "闭合曲面应满足欧拉示性数 2"


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _f32_vec(values: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(_f32(value) for value in values)


# ---------------------------------------------------------------------------
# GLB helpers
# ---------------------------------------------------------------------------

_COMPONENT_FORMATS = {5126: "f", 5123: "H", 5125: "I", 5121: "B"}
_TYPE_WIDTHS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _split_glb(data: bytes) -> tuple[dict[str, Any], bytes, bytes]:
    """Independently parse the GLB container; return (json document, JSON chunk, BIN chunk)."""

    assert len(data) >= 12
    magic, version, total = struct.unpack_from("<4sII", data, 0)
    assert magic == b"glTF"
    assert version == 2
    assert total == len(data)
    offset = 12
    chunks: list[tuple[bytes, bytes]] = []
    while offset < len(data):
        assert offset + 8 <= len(data)
        length, chunk_type = struct.unpack_from("<I4s", data, offset)
        payload = data[offset + 8 : offset + 8 + length]
        assert len(payload) == length
        chunks.append((chunk_type, payload))
        offset += 8 + length
    assert offset == len(data)
    assert [chunk_type for chunk_type, _ in chunks] == [b"JSON", b"BIN\x00"]
    json_chunk = chunks[0][1]
    bin_chunk = chunks[1][1]
    assert len(json_chunk) % 4 == 0
    assert len(bin_chunk) % 4 == 0
    stripped = json_chunk.rstrip(b" ")
    assert json_chunk[len(stripped) :] == b" " * (len(json_chunk) - len(stripped))
    document = json.loads(stripped.decode("utf-8"))
    assert isinstance(document, dict)
    return document, json_chunk, bin_chunk


def _decode_accessor(document: dict[str, Any], bin_chunk: bytes, accessor_index: int) -> list[Any]:
    accessor = document["accessors"][accessor_index]
    view = document["bufferViews"][accessor["bufferView"]]
    width = _TYPE_WIDTHS[accessor["type"]]
    fmt = _COMPONENT_FORMATS[accessor["componentType"]]
    component_size = struct.calcsize(fmt)
    stride = view.get("byteStride", component_size * width)
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    values: list[Any] = []
    for k in range(accessor["count"]):
        item = struct.unpack_from(f"<{width}{fmt}", bin_chunk, start + k * stride)
        values.append(item[0] if width == 1 else item)
    return values


def _synthetic_mesh(vertex_count: int, indices: tuple[int, ...]) -> StratumMesh:
    return StratumMesh(
        index=7,
        stratum_code="SYN",
        stratum_name="合成",
        safe_code="SYN",
        color=(0.1, 0.2, 0.3),
        positions=tuple((float(k), float(k % 5), -float(k % 7)) for k in range(vertex_count)),
        normals=tuple((0.0, 1.0, 0.0) for _ in range(vertex_count)),
        uvs=tuple((float(k), float(k) * 0.5) for k in range(vertex_count)),
        indices=indices,
        vertex_count=vertex_count,
        triangle_count=len(indices) // 3,
    )


# ---------------------------------------------------------------------------
# safe_code / stratum_path / default_color
# ---------------------------------------------------------------------------


def test_error_type_is_value_error() -> None:
    assert issubclass(GeologyMeshError, ValueError)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Q3", "Q3"),
        ("J2s_1", "J2s_1"),
        ("K1-2", "K1-2"),
        ("泥岩-1", "泥岩-1"),
        ("泥岩", "泥岩"),
        ("Q3/泥岩", "Q3_泥岩"),
        ("K1/泥岩?", "K1_泥岩_"),
        ("A B", "A_B"),
        ("A\\B:C*D", "A_B_C_D"),
        ("a..b", "a.b"),
        ("a  b", "a_b"),
        ("...hidden", "hidden"),
        ("../evil", "_evil"),
        (" .hidden ", "hidden"),
        ("A<B>C|D", "A_B_C_D"),
    ],
)
def test_safe_code_sanitizes_preserving_unicode(raw: str, expected: str) -> None:
    assert safe_code(raw) == expected
    assert safe_code(expected) == expected  # 幂等


@pytest.mark.parametrize(
    "raw", ["", "   ", ".", "..", "...", "/", "\\", "../..", "../../etc/passwd", "\x00\x01"]
)
def test_safe_code_never_empty_or_traversal(raw: str) -> None:
    result = safe_code(raw)
    assert result
    assert result not in {".", ".."}
    assert not result.startswith(".")
    assert "/" not in result and "\\" not in result
    assert ".." not in result
    assert safe_code(result) == result


def test_safe_code_bounded_length() -> None:
    result = safe_code("x" * 500)
    assert len(result) == 64
    assert result == "x" * 64
    assert safe_code("长" * 100) == "长" * 64
    assert 0 < len(safe_code("a." * 80)) <= 64


def test_stratum_path_format_and_validation() -> None:
    assert stratum_path(3, "Q3") == "strata/3_Q3.glb"
    assert stratum_path(1, "../泥岩") == "strata/1__泥岩.glb"
    assert stratum_path(12, "K1/泥岩?") == "strata/12_K1_泥岩_.glb"
    for bad in (0, -1, True, 1.5, "1", None):
        with pytest.raises(GeologyMeshError):
            stratum_path(bad, "Q3")  # type: ignore[arg-type]


def test_default_color_lithology_mapping_and_determinism() -> None:
    sandstone = default_color(1, "Q3", "sandstone")
    assert sandstone == (0.93, 0.82, 0.55)
    # 同一岩性：大小写、空白、缩写、中文/包含关系 -> 同色；与序号/地层代号无关。
    for alias in ("SandStone", " sandstone ", "sst", "SS", "砂岩", "中粒砂岩", "细砂岩"):
        assert default_color(9, "J2s", alias) == sandstone
    basalt = default_color(1, "Q3", "Basalt")
    assert basalt == (0.40, 0.42, 0.46)
    assert basalt != sandstone
    # "gneiss" 含有 "ss" 子串，但不应误判为砂岩。
    assert default_color(1, "Q3", "gneiss") == (0.62, 0.52, 0.66)
    assert default_color(1, "Q3", "gneiss") != sandstone
    assert default_color(1, "Q3", "granite") != default_color(1, "Q3", "basalt")
    assert default_color(1, "Q3", "泥质灰岩") == default_color(1, "Q3", "limestone")
    # 确定性：重复调用一致。
    assert default_color(4, "J2s", None) == default_color(4, "J2s", None)
    assert default_color(4, "J2s", "") == default_color(4, "J2s", None)


def test_default_color_palette_range_and_variation() -> None:
    colors = set()
    for index in range(1, 31):
        for code in ("Q3", "J2s", "K1", "泥岩"):
            for lith in (None, "", "unknown-rock", "XYZ"):
                color = default_color(index, code, lith)
                assert len(color) == 3
                assert all(isinstance(channel, float) for channel in color)
                assert all(0.0 <= channel <= 1.0 for channel in color)
                colors.add(color)
    assert len(colors) >= 6
    # 同代号不同序号通常取到不同调色板项；未知岩性回退散列。
    fallback = {default_color(index, "J2s", None) for index in range(1, 21)}
    assert len(fallback) >= 5
    assert default_color(1, "J2s", "unknown-A") == default_color(1, "J2s", "unknown-A")
    for lith in ("unknown-A", "unknown-B"):
        unknown_color = default_color(1, "J2s", lith)
        assert len(unknown_color) == 3
        assert all(0.0 <= channel <= 1.0 for channel in unknown_color)


# ---------------------------------------------------------------------------
# build_mesh: flat 2x2 exact layout
# ---------------------------------------------------------------------------


def test_build_mesh_flat_square_counts_bounds_normals_and_uvs() -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    mesh = _make(top, bottom, color=(0.25, 0.5, 0.75), lithology_code=None)

    assert isinstance(mesh, StratumMesh)
    assert mesh.index == 1
    assert mesh.stratum_code == "Q3"
    assert mesh.stratum_name == "第四系"
    assert mesh.safe_code == "Q3"
    assert mesh.color == (0.25, 0.5, 0.75)
    assert mesh.file_name == "1_Q3.glb"
    assert mesh.node_name == "1_Q3"
    assert mesh.path == "strata/1_Q3.glb"
    assert stratum_path(mesh.index, mesh.stratum_code) == mesh.path

    # 顶 4 + 底 4 + 侧面 2*(2+2+2+2) = 24 顶点；顶 2 + 底 2 + 侧面 4 墙*2 = 12 三角形。
    assert mesh.vertex_count == 24
    assert mesh.triangle_count == 12
    assert len(mesh.positions) == len(mesh.normals) == len(mesh.uvs) == 24
    assert len(mesh.indices) == 36
    assert mesh.positions[0] == (0.0, 10.0, -20.0)
    assert mesh.positions[1] == (10.0, 10.0, -20.0)
    assert mesh.positions[2] == (0.0, 10.0, 0.0)
    assert mesh.positions[3] == (10.0, 10.0, 0.0)
    assert mesh.positions[4] == (0.0, 0.0, -20.0)
    assert mesh.positions[5] == (10.0, 0.0, -20.0)
    assert mesh.positions[6] == (0.0, 0.0, 0.0)
    assert mesh.positions[7] == (10.0, 0.0, 0.0)

    xs = [p[0] for p in mesh.positions]
    ys = [p[1] for p in mesh.positions]
    zs = [p[2] for p in mesh.positions]
    assert (min(xs), max(xs)) == (0.0, 10.0)
    assert (min(ys), max(ys)) == (0.0, 10.0)  # 110-100 .. 100-100
    assert (min(zs), max(zs)) == (-20.0, 0.0)  # -max_north .. -min_north

    # 顶面法线 +Y，底面 -Y，单位长。
    assert all(n == (0.0, 1.0, 0.0) for n in mesh.normals[:4])
    assert all(n == (0.0, -1.0, 0.0) for n in mesh.normals[4:8])
    for normal in mesh.normals:
        assert math.isclose(_length(normal), 1.0, abs_tol=1e-12)

    # 顶/底 UV 为 ENU 米制 (east, north)。
    assert list(mesh.uvs[:4]) == [(0.0, 20.0), (10.0, 20.0), (0.0, 0.0), (10.0, 0.0)]
    assert list(mesh.uvs[4:8]) == [(0.0, 20.0), (10.0, 20.0), (0.0, 0.0), (10.0, 0.0)]


def test_build_mesh_flat_side_walls_normals_and_perimeter_uvs() -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    mesh = _make(top, bottom, color=(0.25, 0.5, 0.75), lithology_code=None)
    sides = mesh.positions[8:]

    # 北墙：NW -> NE，s=0..10，外法线 -Z（北）。
    north = sides[0:4]
    assert list(north) == [
        (0.0, 10.0, -20.0),
        (0.0, 0.0, -20.0),
        (10.0, 10.0, -20.0),
        (10.0, 0.0, -20.0),
    ]
    assert list(mesh.normals[8:12]) == [(0.0, 0.0, -1.0)] * 4
    assert list(mesh.uvs[8:12]) == [(0.0, 110.0), (0.0, 100.0), (10.0, 110.0), (10.0, 100.0)]

    # 东墙：NE -> SE，s=10..30，外法线 +X（东）。
    east = sides[4:8]
    assert list(east) == [
        (10.0, 10.0, -20.0),
        (10.0, 0.0, -20.0),
        (10.0, 10.0, 0.0),
        (10.0, 0.0, 0.0),
    ]
    assert list(mesh.normals[12:16]) == [(1.0, 0.0, 0.0)] * 4
    assert list(mesh.uvs[12:16]) == [(10.0, 110.0), (10.0, 100.0), (30.0, 110.0), (30.0, 100.0)]

    # 南墙：SE -> SW，s=30..40，外法线 +Z（南）。
    south = sides[8:12]
    assert list(south) == [
        (10.0, 10.0, 0.0),
        (10.0, 0.0, 0.0),
        (0.0, 10.0, 0.0),
        (0.0, 0.0, 0.0),
    ]
    assert list(mesh.normals[16:20]) == [(0.0, 0.0, 1.0)] * 4
    assert list(mesh.uvs[16:20]) == [(30.0, 110.0), (30.0, 100.0), (40.0, 110.0), (40.0, 100.0)]

    # 西墙：SW -> NW，s=40..60，外法线 -X（西）。
    west = sides[12:16]
    assert list(west) == [
        (0.0, 10.0, 0.0),
        (0.0, 0.0, 0.0),
        (0.0, 10.0, -20.0),
        (0.0, 0.0, -20.0),
    ]
    assert list(mesh.normals[20:24]) == [(-1.0, 0.0, 0.0)] * 4
    assert list(mesh.uvs[20:24]) == [(40.0, 110.0), (40.0, 100.0), (60.0, 110.0), (60.0, 100.0)]

    # 周界总长 = 2*(10+20) = 60 m；侧面 v 为绝对高程（非局部 y）。
    assert max(u for u, _ in mesh.uvs[8:]) == 60.0
    assert {v for _, v in mesh.uvs[8:]} == {100.0, 110.0}


# ---------------------------------------------------------------------------
# build_mesh: sloped grid, analytic normals, winding, seams
# ---------------------------------------------------------------------------


def _sloped_mesh() -> tuple[StratumMesh, list[list[float]], list[list[float]]]:
    top, bottom = _sloped_pair(4, 5)
    mesh = _make(
        top,
        bottom,
        index=2,
        stratum_code="J2s",
        stratum_name="砂岩",
        lithology_code="sandstone",
        min_east=0.0,
        max_east=40.0,
        min_north=0.0,
        max_north=30.0,
        origin_alt=80.0,
    )
    return mesh, top, bottom


def test_build_mesh_sloped_normals_analytic() -> None:
    mesh, _top, _bottom = _sloped_mesh()
    height, width = 4, 5
    top_count = height * width
    # top = 100 + 0.5*east + 0.25*north -> gx=0.5, gn=0.25 -> normal ∝ (-0.5, 1, 0.25)
    expected_top = _unit((-0.5, 1.0, 0.25))
    # bottom = 90 + 0.4*east + 0.1*north = 90 + 0.4*x - 0.1*z -> 向下法线 ∝ (0.4, -1, -0.1)
    expected_bottom = _unit((0.4, -1.0, -0.1))
    for normal in mesh.normals[:top_count]:
        assert normal == pytest.approx(expected_top, abs=1e-12)
        assert normal[1] > 0.0
    for normal in mesh.normals[top_count : 2 * top_count]:
        assert normal == pytest.approx(expected_bottom, abs=1e-12)
        assert normal[1] < 0.0
    for normal in mesh.normals:
        assert math.isclose(_length(normal), 1.0, abs_tol=1e-12)
        assert all(math.isfinite(component) for component in normal)


def test_build_mesh_curved_normals_are_orthogonal_to_surface_tangents() -> None:
    height, width = 4, 5
    min_east, max_east, min_north, max_north = 0.0, 40.0, 0.0, 30.0
    east = [min_east + (max_east - min_east) * (j / (width - 1)) for j in range(width)]
    north = [max_north - (max_north - min_north) * (i / (height - 1)) for i in range(height)]
    top = [
        [
            100.0 + 0.002 * east[j] ** 2 + 0.001 * north[i] ** 2 + 0.0005 * east[j] * north[i]
            for j in range(width)
        ]
        for i in range(height)
    ]
    bottom = [
        [value - (3.0 + 0.0005 * east[j] * east[j]) for j, value in enumerate(row)] for row in top
    ]
    mesh = _make(
        top,
        bottom,
        index=2,
        stratum_code="J2s",
        stratum_name="砂岩",
        min_east=min_east,
        max_east=max_east,
        min_north=min_north,
        max_north=max_north,
        origin_alt=80.0,
    )
    top_offset = height * width
    for i in range(1, height - 1):
        for j in range(1, width - 1):
            index = i * width + j
            # 顶面切向量：dP/de 与 dP/dnorth（z=-north）。
            tangent_east = (east[j + 1] - east[j - 1], top[i][j + 1] - top[i][j - 1], 0.0)
            tangent_north = (
                0.0,
                top[i - 1][j] - top[i + 1][j],
                -(north[i - 1] - north[i + 1]),
            )
            normal = mesh.normals[index]
            assert normal[1] > 0.0
            assert abs(_dot(normal, tangent_east)) / _length(tangent_east) < 1e-12
            assert abs(_dot(normal, tangent_north)) / _length(tangent_north) < 1e-12

            bottom_normal = mesh.normals[top_offset + index]
            assert bottom_normal[1] < 0.0
            bottom_east = (
                east[j + 1] - east[j - 1],
                bottom[i][j + 1] - bottom[i][j - 1],
                0.0,
            )
            bottom_north = (
                0.0,
                bottom[i - 1][j] - bottom[i + 1][j],
                -(north[i - 1] - north[i + 1]),
            )
            assert abs(_dot(bottom_normal, bottom_east)) / _length(bottom_east) < 1e-12
            assert abs(_dot(bottom_normal, bottom_north)) / _length(bottom_north) < 1e-12


def test_build_mesh_sloped_winding_faces_outward() -> None:
    mesh, _top, _bottom = _sloped_mesh()
    height, width = 4, 5
    top_triangles = 2 * (height - 1) * (width - 1)
    wall_counts = [
        2 * (width - 1),  # north
        2 * (height - 1),  # east
        2 * (width - 1),  # south
        2 * (height - 1),  # west
    ]
    assert mesh.triangle_count == 2 * top_triangles + sum(wall_counts)
    expected_top = _unit((-0.5, 1.0, 0.25))
    expected_bottom = _unit((0.4, -1.0, -0.1))
    expected_walls = [(0.0, 0.0, -1.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (-1.0, 0.0, 0.0)]
    triangles = _triangles(mesh)
    block = 0
    for k in range(top_triangles):
        a, b, c = triangles[k]
        normal = _unit(_cross(mesh.positions[a], mesh.positions[b], mesh.positions[c]))
        assert normal[1] > 0.0
        assert _dot(normal, expected_top) > 0.999999
    block += top_triangles
    for k in range(block, block + top_triangles):
        a, b, c = triangles[k]
        normal = _unit(_cross(mesh.positions[a], mesh.positions[b], mesh.positions[c]))
        assert normal[1] < 0.0
        assert _dot(normal, expected_bottom) > 0.999999
    block += top_triangles
    for wall_index, count in enumerate(wall_counts):
        wall_normal = expected_walls[wall_index]
        for k in range(block, block + count):
            a, b, c = triangles[k]
            normal = _unit(_cross(mesh.positions[a], mesh.positions[b], mesh.positions[c]))
            assert _dot(normal, wall_normal) > 0.999999
            # 侧壁几何法线水平朝外（无竖向分量）。
            assert abs(normal[1]) < 1e-12
            # 顶点法线也指向外侧（与几何法线同向）。
            for vertex in (a, b, c):
                assert _dot(mesh.normals[vertex], normal) > 0.999999
        block += count
    assert block == mesh.triangle_count


def test_build_mesh_seam_positions_bit_identical() -> None:
    mesh, _top, _bottom = _sloped_mesh()
    height, width = 4, 5
    top_bottom_count = height * width
    top_positions = set(mesh.positions[:top_bottom_count])
    bottom_positions = set(mesh.positions[top_bottom_count : 2 * top_bottom_count])
    assert len(top_positions) == top_bottom_count
    assert len(bottom_positions) == top_bottom_count
    assert top_positions.isdisjoint(bottom_positions)  # 正厚度

    side_positions = mesh.positions[2 * top_bottom_count :]
    stations_per_wall = [width, height, width, height]
    offset = 0
    for stations in stations_per_wall:
        wall_positions = side_positions[offset : offset + 2 * stations]
        assert len(wall_positions) == 2 * stations
        for k in range(stations):
            top_point = wall_positions[2 * k]
            bottom_point = wall_positions[2 * k + 1]
            assert top_point in top_positions, "侧壁顶点坐标与顶面接缝不逐位相等"
            assert bottom_point in bottom_positions, "侧壁底点坐标与底面接缝不逐位相等"
        offset += 2 * stations
    assert offset == len(side_positions)
    # 所有侧面顶点都是顶面或底面的原始位置（逐位同一 tuple）。
    assert all(point in top_positions or point in bottom_positions for point in side_positions)


def test_build_mesh_gltf_axis_mapping_and_local_y() -> None:
    mesh, top, bottom = _sloped_mesh()
    height, width = 4, 5
    origin = 80.0
    east = [0.0, 10.0, 20.0, 30.0, 40.0]
    north = [30.0, 20.0, 10.0, 0.0]
    for i in range(height):
        for j in range(width):
            index = i * width + j
            position = mesh.positions[index]
            assert position == (
                east[j],
                top[i][j] - origin,
                -north[i],
            )
            bottom_position = mesh.positions[height * width + index]
            assert bottom_position == (
                east[j],
                bottom[i][j] - origin,
                -north[i],
            )
            assert bottom_position[1] <= position[1]
            assert mesh.uvs[index] == (east[j], north[i])
            assert mesh.uvs[height * width + index] == (east[j], north[i])


# ---------------------------------------------------------------------------
# build_mesh: watertightness
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("height", "width", "bounds", "origin_alt"),
    [
        (2, 2, (0.0, 10.0, 0.0, 20.0), 100.0),
        (3, 4, (-15.0, 25.0, -10.0, 35.0), 90.0),
        (5, 5, (500000.0, 500080.0, 3000000.0, 3000060.0), 55.0),
        (4, 3, (-30.0, 10.0, -20.0, 40.0), -50.0),
    ],
)
def test_build_mesh_is_closed_watertight_manifold(
    height: int, width: int, bounds: tuple[float, float, float, float], origin_alt: float
) -> None:
    min_east, max_east, min_north, max_north = bounds
    east = [min_east + (max_east - min_east) * (j / (width - 1)) for j in range(width)]
    north = [max_north - (max_north - min_north) * (i / (height - 1)) for i in range(height)]
    top: list[list[float]] = []
    bottom: list[list[float]] = []
    for i in range(height):
        top_row: list[float] = []
        bottom_row: list[float] = []
        for j in range(width):
            thickness = 1.0 + 0.25 * j + 0.1 * i
            top_value = 110.0 + 0.02 * east[j] - 0.03 * north[i]
            top_row.append(top_value)
            bottom_row.append(top_value - thickness)
        top.append(top_row)
        bottom.append(bottom_row)

    mesh = _make(
        top,
        bottom,
        index=1,
        stratum_code="Q3",
        lithology_code="sandstone",
        min_east=min_east,
        max_east=max_east,
        min_north=min_north,
        max_north=max_north,
        origin_alt=origin_alt,
    )
    assert mesh.vertex_count == 2 * height * width + 2 * (2 * width + 2 * height)
    expected_top_triangles = 2 * (height - 1) * (width - 1)
    expected_wall_triangles = 2 * ((width - 1) + (height - 1) + (width - 1) + (height - 1))
    assert mesh.triangle_count == 2 * expected_top_triangles + expected_wall_triangles
    _assert_watertight(mesh, expected_merged=2 * height * width)

    xs = [p[0] for p in mesh.positions]
    ys = [p[1] for p in mesh.positions]
    zs = [p[2] for p in mesh.positions]
    assert min(xs) == pytest.approx(min_east)
    assert max(xs) == pytest.approx(max_east)
    assert min(zs) == pytest.approx(-max_north)
    assert max(zs) == pytest.approx(-min_north)
    assert min(ys) == pytest.approx(min(min(row) for row in bottom) - origin_alt)
    assert max(ys) == pytest.approx(max(max(row) for row in top) - origin_alt)


def test_build_mesh_pinch_out_column_skips_degenerate_wall_triangles() -> None:
    top, bottom = _sloped_pair(4, 5)
    base = _make(
        top,
        bottom,
        index=2,
        stratum_code="J2s",
        stratum_name="砂岩",
        min_east=0.0,
        max_east=40.0,
        min_north=0.0,
        max_north=30.0,
        origin_alt=80.0,
    )
    height, width = 4, 5
    # 最西一列完全尖灭（top == bottom）：西墙整体退化，北/南墙各有一个四边形退化为三角形。
    pinched_bottom = [row[:] for row in bottom]
    for i in range(height):
        pinched_bottom[i][0] = top[i][0]
    pinched = _make(
        top,
        pinched_bottom,
        index=2,
        stratum_code="J2s",
        stratum_name="砂岩",
        min_east=0.0,
        max_east=40.0,
        min_north=0.0,
        max_north=30.0,
        origin_alt=80.0,
    )
    # 跳过：西墙 3 个四边形*2 + 北墙第 1 个四边形 1 + 南墙最后 1 个四边形 1 = 8 个三角形。
    assert base.triangle_count - pinched.triangle_count == 8
    assert pinched.vertex_count == base.vertex_count  # 顶点仍按站位分配，但不产生退化三角形
    _assert_watertight(pinched, expected_merged=2 * height * width - height)
    for a, b, c in _triangles(pinched):
        area = 0.5 * _length(
            _cross(pinched.positions[a], pinched.positions[b], pinched.positions[c])
        )
        assert area > 1e-9


def test_build_mesh_pinch_out_single_corner_stays_watertight() -> None:
    top, bottom = _sloped_pair(4, 5)
    height, width = 4, 5
    kwargs = {
        "index": 2,
        "stratum_code": "J2s",
        "stratum_name": "砂岩",
        "min_east": 0.0,
        "max_east": 40.0,
        "min_north": 0.0,
        "max_north": 30.0,
        "origin_alt": 80.0,
    }
    base = _make(top, bottom, **kwargs)
    corner_bottom = [row[:] for row in bottom]
    corner_bottom[0][0] = top[0][0]  # 仅西北角尖灭
    corner = _make(top, corner_bottom, **kwargs)
    # 西北角相邻的北墙首四边形与西墙末四边形各少 1 个退化三角形。
    assert base.triangle_count - corner.triangle_count == 2
    _assert_watertight(corner, expected_merged=2 * height * width - 1)


def test_build_mesh_wholly_zero_thickness_emits_only_top_and_bottom() -> None:
    top, _ = _sloped_pair(4, 5)
    bottom = [row[:] for row in top]
    mesh = _make(
        top,
        bottom,
        index=2,
        stratum_code="J2s",
        stratum_name="砂岩",
        min_east=0.0,
        max_east=40.0,
        min_north=0.0,
        max_north=30.0,
        origin_alt=80.0,
    )
    height, width = 4, 5
    # 顶 + 底：各 2*(H-1)*(W-1) 个三角形；侧面四边形全部退化 -> 不生成。
    assert mesh.triangle_count == 4 * (height - 1) * (width - 1)
    for a, b, c in _triangles(mesh):
        area = 0.5 * _length(_cross(mesh.positions[a], mesh.positions[b], mesh.positions[c]))
        assert area > 1e-9
    top_normals = mesh.normals[: height * width]
    bottom_normals = mesh.normals[height * width : 2 * height * width]
    assert all(normal[1] > 0.0 for normal in top_normals)
    assert all(normal[1] < 0.0 for normal in bottom_normals)


# ---------------------------------------------------------------------------
# build_mesh: tolerance, colors, validation
# ---------------------------------------------------------------------------


def test_build_mesh_bottom_slightly_above_top_within_tolerance_is_clamped() -> None:
    top = [[110.0, 110.0], [110.0, 110.0]]
    bottom_within = [[110.0 + 5e-7, 100.0], [100.0, 100.0]]
    bottom_exact = [[110.0, 100.0], [100.0, 100.0]]
    clamped = _make(top, bottom_within, index=1, stratum_code="Q3", lithology_code=None)
    exact = _make(top, bottom_exact, index=1, stratum_code="Q3", lithology_code=None)
    assert clamped.positions == exact.positions
    assert clamped.normals == exact.normals
    assert clamped.uvs == exact.uvs
    assert clamped.indices == exact.indices
    # 该点顶底重合（局部 y 相同），且不产生退化三角形。
    assert clamped.positions[0] == clamped.positions[4]
    _assert_watertight(clamped, expected_merged=8 - 1)

    with pytest.raises(GeologyMeshError, match="穿插"):
        _make(top, [[110.0 + 2e-6, 100.0], [100.0, 100.0]])


def test_build_mesh_color_default_and_override() -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    default_mesh = _make(top, bottom, index=3, stratum_code="K1/泥岩?", lithology_code="mudstone")
    assert default_mesh.color == default_color(3, "K1/泥岩?", "mudstone")
    assert default_mesh.color == (0.68, 0.60, 0.50)
    assert default_mesh.safe_code == "K1_泥岩_"
    assert default_mesh.stratum_code == "K1/泥岩?"
    assert default_mesh.node_name == "3_K1_泥岩_"
    assert default_mesh.file_name == "3_K1_泥岩_.glb"

    custom = _make(top, bottom, color=[0.2, 0.4, 0.6], lithology_code=None)
    assert custom.color == (0.2, 0.4, 0.6)
    fallback = _make(top, bottom, lithology_code=None)
    assert fallback.color == default_color(1, "Q3", None)
    # lithology_code 可省略（默认 None）。
    optional_kwargs = {k: v for k, v in _BASE_KWARGS.items() if k != "lithology_code"}
    no_lithology = build_mesh(**optional_kwargs, top=top, bottom=bottom)
    assert no_lithology.color == default_color(1, "Q3", None)
    assert no_lithology.positions == fallback.positions


@pytest.mark.parametrize(
    "overrides",
    [
        # 网格形状/尺寸
        {"top": [[1.0, 2.0], [3.0]]},
        {"top": [[1.0, 2.0, 3.0], [1.0, 2.0, 3.0]]},
        {"top": [[1.0], [2.0]]},
        {"top": []},
        {"top": [[]]},
        {"bottom": []},
        {"bottom": [[1.0, 2.0], [3.0]]},
        {"bottom": [[1.0, 2.0, 3.0], [1.0, 2.0, 3.0]]},
        {
            "top": [[110.0, 100.0], [100.0, 100.0]],
            "bottom": [[100.0, 100.0], [100.0, 100.0], [100.0, 100.0]],
        },
        {
            "top": [[110.0, 110.0], [110.0, 110.0]],
            "bottom": [[100.0, 100.0, 100.0], [100.0, 100.0, 100.0]],
        },
        {"top": "abcd", "bottom": "abcd"},
        {"top": None},
        # 非有限 / 非数值
        {"top": [[110.0, float("nan")], [110.0, 110.0]]},
        {"top": [[110.0, float("inf")], [110.0, 110.0]]},
        {"bottom": [[100.0, float("-inf")], [100.0, 100.0]]},
        {"origin_alt": float("nan")},
        {"min_east": float("nan")},
        {"min_east": "0"},
        {"top": [[110.0, True], [110.0, 110.0]]},
        {"top": [[110.0, "110"], [110.0, 110.0]]},
        # 平面范围
        {"max_east": 0.0},
        {"max_east": -10.0, "min_east": 0.0},
        {"max_north": 0.0},
        {"max_north": -20.0, "min_north": 0.0},
        {"max_east": float("inf")},
        {"min_north": float("-inf")},
        # 序号 / 文本 / 岩性
        {"index": 0},
        {"index": -1},
        {"index": True},
        {"index": 1.5},
        {"index": "1"},
        {"stratum_code": ""},
        {"stratum_code": "   "},
        {"stratum_code": None},
        {"stratum_code": 7},
        {"stratum_name": None},
        {"stratum_name": 5},
        {"lithology_code": 7},
        # 颜色
        {"color": (1.0, 0.0)},
        {"color": (1.0, 0.0, 0.0, 0.0)},
        {"color": (-0.01, 0.0, 0.0)},
        {"color": (0.0, 1.01, 0.0)},
        {"color": (0.0, float("nan"), 0.0)},
        {"color": "red"},
        # 穿插
        {"top": [[110.0, 110.0], [110.0, 110.0]], "bottom": [[100.0, 111.0], [100.0, 100.0]]},
        {
            "top": [[110.0, 110.0], [110.0, 110.0]],
            "bottom": [[100.0, 100.0], [100.0, 110.0 + 1e-3]],
        },
    ],
)
def test_build_mesh_rejects_invalid_inputs(overrides: dict[str, Any]) -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    kwargs: dict[str, Any] = {**_BASE_KWARGS, "top": top, "bottom": bottom, **overrides}
    with pytest.raises(GeologyMeshError):
        build_mesh(**kwargs)


def test_build_mesh_error_messages_are_descriptive() -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    with pytest.raises(GeologyMeshError, match="2x2"):
        _make([[110.0, 110.0, 110.0]], [[100.0, 100.0, 100.0]])
    with pytest.raises(GeologyMeshError, match="矩形"):
        _make([[110.0, 110.0], [110.0]], bottom)
    with pytest.raises(GeologyMeshError, match="穿插"):
        _make(top, [[100.0, 120.0], [100.0, 100.0]])
    with pytest.raises(GeologyMeshError, match="有限数值"):
        _make([[110.0, float("nan")], [110.0, 110.0]], bottom)
    with pytest.raises(GeologyMeshError, match="正整数"):
        _make(top, bottom, index=0)
    with pytest.raises(GeologyMeshError, match="非空字符串"):
        _make(top, bottom, stratum_code="  ")


def test_stratum_surface_dataclass() -> None:
    surface = StratumSurface(
        index=1,
        stratum_code="Q3",
        stratum_name="第四系",
        lithology_code=None,
        top=[[110.0, 110.0], [110.0, 110.0]],
        bottom=[[100.0, 100.0], [100.0, 100.0]],
    )
    assert surface.index == 1
    assert surface.lithology_code is None
    assert surface.color is None
    assert surface.top[0][0] == 110.0
    with pytest.raises(dataclasses.FrozenInstanceError):
        surface.index = 2  # type: ignore[misc]
    with_color = dataclasses.replace(surface, color=(0.1, 0.2, 0.3))
    assert with_color.color == (0.1, 0.2, 0.3)


def test_stratum_mesh_is_frozen() -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    mesh = _make(top, bottom)
    with pytest.raises(dataclasses.FrozenInstanceError):
        mesh.index = 9  # type: ignore[misc]
    assert isinstance(mesh.positions, tuple)
    assert isinstance(mesh.normals, tuple)
    assert isinstance(mesh.uvs, tuple)
    assert isinstance(mesh.indices, tuple)


# ---------------------------------------------------------------------------
# encode_glb: container / structure
# ---------------------------------------------------------------------------


def test_encode_glb_container_alignment_and_structure() -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    mesh = _make(top, bottom, color=(0.25, 0.5, 0.75))
    glb = encode_glb([mesh])

    assert isinstance(glb, bytes)
    assert glb[:4] == b"glTF"
    document, json_chunk, bin_chunk = _split_glb(glb)
    assert len(glb) % 4 == 0

    assert document["asset"] == {
        "version": "2.0",
        "generator": "gis-processor build_geology_model",
    }
    assert document["scene"] == 0
    assert document["scenes"] == [{"name": "geology_model", "nodes": [0]}]
    assert len(document["nodes"]) == 1
    node = document["nodes"][0]
    assert node["name"] == "1_Q3"
    assert node["mesh"] == 0
    assert node["extras"] == {"stratumCode": "Q3", "stratumName": "第四系", "index": 1}

    assert len(document["meshes"]) == 1
    mesh_def = document["meshes"][0]
    assert len(mesh_def["primitives"]) == 1
    primitive = mesh_def["primitives"][0]
    assert primitive["mode"] == 4
    assert primitive["material"] == 0
    assert set(primitive["attributes"]) == {"POSITION", "NORMAL", "TEXCOORD_0"}
    assert primitive["indices"] is not None

    assert len(document["materials"]) == 1
    material = document["materials"][0]
    pbr = material["pbrMetallicRoughness"]
    assert pbr["baseColorFactor"] == [0.25, 0.5, 0.75, 1.0]
    assert material["doubleSided"] is True
    assert pbr["metallicFactor"] == 0.0
    assert 0.0 <= pbr["roughnessFactor"] <= 1.0

    # buffers / bufferViews 对齐与 target。
    assert document["buffers"] == [{"byteLength": len(bin_chunk)}]
    assert document["buffers"][0]["byteLength"] <= len(bin_chunk)
    views = document["bufferViews"]
    assert len(views) == 4
    assert [view["target"] for view in views] == [34962, 34962, 34962, 34963]
    for view in views:
        assert view["buffer"] == 0
        assert view["byteOffset"] % 4 == 0
        assert view["byteLength"] >= 1
        assert view["byteOffset"] + view["byteLength"] <= len(bin_chunk)
    used_end = max(view["byteOffset"] + view["byteLength"] for view in views)
    assert used_end <= len(bin_chunk)
    assert set(bin_chunk[used_end:]) <= {0}  # 仅零填充

    # accessors：POSITION(带 min/max) / NORMAL / TEXCOORD_0 / indices。
    accessors = document["accessors"]
    assert len(accessors) == 4
    position_acc, normal_acc, uv_acc, index_acc = accessors
    assert position_acc == {
        "bufferView": 0,
        "componentType": 5126,
        "count": mesh.vertex_count,
        "type": "VEC3",
        "min": [0.0, 0.0, -20.0],
        "max": [10.0, 10.0, 0.0],
    }
    assert normal_acc["componentType"] == 5126
    assert normal_acc["type"] == "VEC3"
    assert normal_acc["count"] == mesh.vertex_count
    assert uv_acc["componentType"] == 5126
    assert uv_acc["type"] == "VEC2"
    assert uv_acc["count"] == mesh.vertex_count
    assert index_acc["componentType"] == 5123
    assert index_acc["type"] == "SCALAR"
    assert index_acc["count"] == len(mesh.indices)
    # JSON 尾部仅空格，BIN 尾部仅零。
    assert json_chunk == json_chunk.rstrip(b" ") + b" " * (
        len(json_chunk) - len(json_chunk.rstrip(b" "))
    )


def test_encode_glb_accessors_match_mesh_and_texcoords_are_written() -> None:
    mesh, _top, _bottom = _sloped_mesh()
    glb = encode_glb([mesh])
    document, _json_chunk, bin_chunk = _split_glb(glb)
    primitive = document["meshes"][0]["primitives"][0]
    attributes = primitive["attributes"]
    positions = _decode_accessor(document, bin_chunk, attributes["POSITION"])
    normals = _decode_accessor(document, bin_chunk, attributes["NORMAL"])
    uvs = _decode_accessor(document, bin_chunk, attributes["TEXCOORD_0"])
    indices = _decode_accessor(document, bin_chunk, primitive["indices"])

    assert positions == [_f32_vec(p) for p in mesh.positions]
    assert uvs == [_f32_vec(uv) for uv in mesh.uvs]
    assert indices == list(mesh.indices)
    assert len(normals) == mesh.vertex_count
    for got, expected in zip(normals, mesh.normals, strict=True):
        assert got == pytest.approx(expected, abs=1e-6)
        assert math.isclose(_length(got), 1.0, abs_tol=1e-6)

    position_acc = document["accessors"][attributes["POSITION"]]
    for axis in range(3):
        assert position_acc["min"][axis] == min(position[axis] for position in positions)
        assert position_acc["max"][axis] == max(position[axis] for position in positions)

    # 编码后的 UV 仍为米制：顶/底面 (east, north)，侧面 (s, 绝对高程)。
    top_count = 4 * 5
    top_uvs = [tuple(uv) for uv in uvs[:top_count]]
    assert top_uvs[0] == pytest.approx((0.0, 30.0))
    assert top_uvs[4] == pytest.approx((40.0, 30.0))
    assert top_uvs[19] == pytest.approx((40.0, 0.0))
    side_uvs = [tuple(uv) for uv in uvs[2 * top_count :]]
    # 北墙起步 s=0，v 为绝对高程（约 100..120），不是局部 y（约 20..40）。
    assert side_uvs[0] == pytest.approx((0.0, 100.0 + 0.25 * 30.0))
    assert side_uvs[-1][0] == pytest.approx(2 * (40.0 + 30.0))
    assert max(v for _, v in side_uvs) > 100.0


def test_encode_glb_roundtrips_through_parse_glb_bytes() -> None:
    mesh, _top, _bottom = _sloped_mesh()
    glb = encode_glb([mesh])
    geometry = parse_glb_bytes(glb)
    assert len(geometry.primitives) == 1
    primitive = geometry.primitives[0]
    assert list(primitive.positions) == [_f32_vec(p) for p in mesh.positions]
    assert list(primitive.indices) == list(mesh.indices)
    assert primitive.material.base_color == pytest.approx(
        (mesh.color[0], mesh.color[1], mesh.color[2], 1.0), abs=1e-9
    )
    for got, expected in zip(primitive.normals, mesh.normals, strict=True):
        assert got == pytest.approx(expected, abs=1e-6)
    # 解析器按键名/节点读取，得到三角形数一致。
    assert len(primitive.indices) == 3 * mesh.triangle_count


def test_encode_glb_combined_model_has_named_node_per_stratum() -> None:
    top1, bottom1 = _constant_pair(2, 2, 110.0, 100.0)
    top2, bottom2 = _constant_pair(2, 2, 100.0, 90.0)
    top3, bottom3 = _constant_pair(2, 2, 90.0, 80.0)
    first = _make(
        top1,
        bottom1,
        index=1,
        stratum_code="Q3",
        stratum_name="第四系",
        lithology_code="sandstone",
        color=(0.9, 0.8, 0.5),
    )
    second = _make(
        top2,
        bottom2,
        index=2,
        stratum_code="K1/泥岩?",
        stratum_name="泥岩",
        lithology_code="mudstone",
    )
    third = _make(
        top3,
        bottom3,
        index=3,
        stratum_code="J2s",
        stratum_name="砂岩",
        lithology_code="sandstone",
        color=(0.7, 0.6, 0.4),
    )
    meshes = [first, second, third]
    glb = encode_glb(meshes, generator="custom-generator/1.0")
    document, _json_chunk, bin_chunk = _split_glb(glb)
    assert document["asset"]["generator"] == "custom-generator/1.0"

    expected_names = ["1_Q3", "2_K1_泥岩_", "3_J2s"]
    assert [node["name"] for node in document["nodes"]] == expected_names
    assert [node["mesh"] for node in document["nodes"]] == [0, 1, 2]
    assert [node["extras"] for node in document["nodes"]] == [
        {"stratumCode": "Q3", "stratumName": "第四系", "index": 1},
        {"stratumCode": "K1/泥岩?", "stratumName": "泥岩", "index": 2},
        {"stratumCode": "J2s", "stratumName": "砂岩", "index": 3},
    ]
    assert document["scenes"] == [{"name": "geology_model", "nodes": [0, 1, 2]}]
    assert [mesh_def["name"] for mesh_def in document["meshes"]] == expected_names
    assert [mesh_def["primitives"][0]["material"] for mesh_def in document["meshes"]] == [0, 1, 2]
    assert len(document["materials"]) == 3
    assert len(document["accessors"]) == 12
    assert len(document["bufferViews"]) == 12
    for index, material in enumerate(document["materials"]):
        assert material["doubleSided"] is True
        factor = material["pbrMetallicRoughness"]["baseColorFactor"]
        assert factor == [*meshes[index].color, 1.0]
        assert material["extras"]["index"] == index + 1

    geometry = parse_glb_bytes(glb)
    assert len(geometry.primitives) == 3
    for index, primitive in enumerate(geometry.primitives):
        mesh = meshes[index]
        assert list(primitive.positions) == [_f32_vec(p) for p in mesh.positions]
        assert list(primitive.indices) == list(mesh.indices)
        assert len(primitive.positions) == mesh.vertex_count
        assert primitive.material.base_color[:3] == pytest.approx(mesh.color, abs=1e-9)
        # 每个地层的局部 y 区间不同，确认几何未串层。
        ys = [position[1] for position in primitive.positions]
        assert min(ys) == pytest.approx(min(p[1] for p in mesh.positions))
        assert max(ys) == pytest.approx(max(p[1] for p in mesh.positions))

    # 合并 GLB 的 BIN 数据包含三个图元各自的 TEXCOORD_0 访问器。
    for mesh_def in document["meshes"]:
        primitive = mesh_def["primitives"][0]
        uv_accessor = primitive["attributes"]["TEXCOORD_0"]
        assert document["accessors"][uv_accessor]["type"] == "VEC2"
        assert len(_decode_accessor(document, bin_chunk, uv_accessor)) > 0


def test_encode_glb_single_stratum_matches_standalone_file_name() -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    mesh = _make(top, bottom, index=4, stratum_code="泥岩/1")
    glb = encode_glb([mesh])
    document, _json_chunk, _bin_chunk = _split_glb(glb)
    assert [node["name"] for node in document["nodes"]] == [mesh.node_name]
    assert mesh.node_name == "4_泥岩_1"
    assert mesh.file_name == "4_泥岩_1.glb"
    assert mesh.path == "strata/4_泥岩_1.glb"
    assert len(document["materials"]) == 1
    geometry = parse_glb_bytes(glb)
    assert len(geometry.primitives) == 1


def test_encode_glb_switches_uint16_to_uint32_index_component() -> None:
    # 最大索引 65535 -> uint16（顶点数 65536）。
    mesh16 = _synthetic_mesh(65536, (0, 1, 65535))
    doc16, _json16, bin16 = _split_glb(encode_glb([mesh16]))
    index_acc16 = doc16["accessors"][doc16["meshes"][0]["primitives"][0]["indices"]]
    assert index_acc16["componentType"] == 5123
    assert _decode_accessor(doc16, bin16, doc16["meshes"][0]["primitives"][0]["indices"]) == [
        0,
        1,
        65535,
    ]
    geometry16 = parse_glb_bytes(encode_glb([mesh16]))
    assert list(geometry16.primitives[0].indices) == [0, 1, 65535]

    # 最大索引 65536 -> uint32（顶点数 65537）。
    mesh32 = _synthetic_mesh(65537, (0, 1, 65536))
    glb32 = encode_glb([mesh32])
    doc32, _json32, bin32 = _split_glb(glb32)
    index_acc32 = doc32["accessors"][doc32["meshes"][0]["primitives"][0]["indices"]]
    assert index_acc32["componentType"] == 5125
    assert _decode_accessor(doc32, bin32, doc32["meshes"][0]["primitives"][0]["indices"]) == [
        0,
        1,
        65536,
    ]
    geometry32 = parse_glb_bytes(glb32)
    assert list(geometry32.primitives[0].indices) == [0, 1, 65536]
    assert len(geometry32.primitives[0].positions) == 65537


def test_encode_glb_pads_bin_chunk_to_four_byte_boundary() -> None:
    # 单个三角形（3 个索引 = 6 字节）需要 2 字节零填充到 4 字节边界。
    mesh = _synthetic_mesh(3, (0, 1, 2))
    glb = encode_glb([mesh])
    document, _json_chunk, bin_chunk = _split_glb(glb)
    assert len(bin_chunk) % 4 == 0
    views = document["bufferViews"]
    for view in views:
        assert view["byteOffset"] % 4 == 0
    index_view = views[
        document["accessors"][document["meshes"][0]["primitives"][0]["indices"]]["bufferView"]
    ]
    assert index_view["byteLength"] == 6
    assert index_view["byteOffset"] + 6 <= len(bin_chunk)
    assert document["buffers"][0]["byteLength"] == len(bin_chunk)
    # 索引视图之后仅允许零填充。
    assert set(bin_chunk[index_view["byteOffset"] + 6 :]) <= {0}


def test_encode_glb_handles_100x100_grid_scale() -> None:
    height = width = 100
    east = [500000.0 + 10.0 * j for j in range(width)]
    north = [3000000.0 + 10.0 * i for i in range(height)]
    top = [[120.0 + 0.01 * east[j] - 0.02 * north[i] for j in range(width)] for i in range(height)]
    bottom = [[value - (5.0 + 0.001 * j) for j, value in enumerate(row)] for row in top]
    mesh = _make(
        top,
        bottom,
        index=1,
        stratum_code="Q3",
        lithology_code="sandstone",
        min_east=500000.0,
        max_east=500990.0,
        min_north=3000000.0,
        max_north=3000990.0,
        origin_alt=100.0,
    )
    expected_vertices = 2 * height * width + 2 * (2 * width + 2 * height)
    assert mesh.vertex_count == expected_vertices == 20800
    expected_triangles = 4 * (height - 1) * (width - 1) + 4 * 2 * (width - 1)
    assert mesh.triangle_count == expected_triangles == 39996

    glb = encode_glb([mesh])
    document, _json_chunk, _bin_chunk = _split_glb(glb)
    primitive = document["meshes"][0]["primitives"][0]
    assert document["accessors"][primitive["indices"]]["componentType"] == 5123
    assert document["accessors"][primitive["attributes"]["POSITION"]]["count"] == 20800
    geometry = parse_glb_bytes(glb)
    assert len(geometry.primitives) == 1
    parsed = geometry.primitives[0]
    assert len(parsed.positions) == 20800
    assert len(parsed.normals) == 20800
    assert len(parsed.indices) == 3 * 39996
    assert list(parsed.indices[:6]) == list(mesh.indices[:6])
    assert parsed.positions[0] == pytest.approx(_f32_vec(mesh.positions[0]))
    xs = [p[0] for p in parsed.positions]
    assert min(xs) == pytest.approx(500000.0, abs=1e-3)
    assert max(xs) == pytest.approx(500990.0, abs=1e-3)


# ---------------------------------------------------------------------------
# encode_glb: rejection of invalid / tampered meshes
# ---------------------------------------------------------------------------


def test_encode_glb_rejects_empty_or_wrong_input() -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    mesh = _make(top, bottom)
    with pytest.raises(GeologyMeshError):
        encode_glb([])
    with pytest.raises(GeologyMeshError):
        encode_glb([object()])  # type: ignore[list-item]
    with pytest.raises(GeologyMeshError):
        encode_glb([mesh], generator="   ")
    with pytest.raises(GeologyMeshError):
        encode_glb("not-a-mesh-list")  # type: ignore[arg-type]
    with pytest.raises(GeologyMeshError):
        encode_glb(["abc"])  # type: ignore[list-item]


def test_encode_glb_rejects_tampered_mesh_fields() -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    mesh = _make(top, bottom)
    bad_meshes = [
        dataclasses.replace(mesh, positions=mesh.positions[:-1]),
        dataclasses.replace(mesh, normals=mesh.normals[:-1]),
        dataclasses.replace(mesh, uvs=mesh.uvs[:-1]),
        dataclasses.replace(mesh, vertex_count=mesh.vertex_count + 1),
        dataclasses.replace(mesh, triangle_count=mesh.triangle_count + 1),
        dataclasses.replace(mesh, indices=mesh.indices[:-1]),
        dataclasses.replace(mesh, indices=(0, 1, mesh.vertex_count, *mesh.indices[3:])),
        dataclasses.replace(mesh, indices=(-1, 1, 2, *mesh.indices[3:])),
        dataclasses.replace(mesh, indices=(True, 1, 2, *mesh.indices[3:])),
        dataclasses.replace(mesh, normals=((0.0, 0.0, 0.0), *mesh.normals[1:])),
        dataclasses.replace(mesh, normals=((float("nan"), 0.0, 1.0), *mesh.normals[1:])),
        dataclasses.replace(mesh, positions=((float("inf"), 0.0, 0.0), *mesh.positions[1:])),
        dataclasses.replace(mesh, positions=((1e39, 0.0, 0.0), *mesh.positions[1:])),
        dataclasses.replace(mesh, uvs=((float("nan"), 0.0), *mesh.uvs[1:])),
        dataclasses.replace(mesh, positions=((0.0, 0.0), *mesh.positions[1:])),
        dataclasses.replace(mesh, normals=((0.0, 1.0), *mesh.normals[1:])),
        dataclasses.replace(mesh, uvs=((0.0, 0.0, 0.0), *mesh.uvs[1:])),
        dataclasses.replace(mesh, color=(1.2, 0.0, 0.0)),
        dataclasses.replace(mesh, color=(0.1, 0.2)),
        dataclasses.replace(mesh, safe_code="bad code"),
        dataclasses.replace(mesh, safe_code=""),
        dataclasses.replace(mesh, safe_code="../evil"),
        dataclasses.replace(mesh, stratum_code=""),
        dataclasses.replace(mesh, stratum_name=None),  # type: ignore[arg-type]
        dataclasses.replace(mesh, index=0),
        dataclasses.replace(mesh, index=True),
        dataclasses.replace(mesh, index=1.0),  # type: ignore[arg-type]
    ]
    for bad in bad_meshes:
        with pytest.raises(GeologyMeshError):
            encode_glb([bad])


def test_encode_glb_rejects_duplicate_node_names() -> None:
    top, bottom = _constant_pair(2, 2, 110.0, 100.0)
    first = _make(top, bottom, index=1, stratum_code="A/B")
    second = _make(top, bottom, index=1, stratum_code="A:B")
    assert first.safe_code == second.safe_code == "A_B"
    with pytest.raises(GeologyMeshError, match="重复"):
        encode_glb([first, second])
    # 不同序号即使清洗结果相同也可区分节点名。
    third = _make(top, bottom, index=2, stratum_code="A/B")
    geometry = parse_glb_bytes(encode_glb([first, third]))
    assert len(geometry.primitives) == 2
