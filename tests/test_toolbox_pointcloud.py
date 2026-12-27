"""``toolbox_pointcloud_3dtiles`` 单测：PLY/LAS/LAZ 读取、pnts 编码、tileset 与 handler。

测试不依赖数据库、对象存储或网络；LAS/LAZ 分支在缺少 laspy/lazrs 时自动跳过。
"""

from __future__ import annotations

import json
import math
import struct
import threading
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.toolbox_pointcloud import (
    DEFAULT_MAX_POINTS_PER_TILE,
    ToolboxPointCloud3DTilesHandler,
    parse_pointcloud_options,
)
from gis_processor.handlers.toolbox_pointcloud_core import (
    PointCloudError,
    build_point_colors,
    encode_pnts,
    load_point_cloud,
    read_point_cloud_file,
    transform_to_local_enu,
    write_pointcloud_tileset,
)
from gis_processor.models import Job

HANDLER = ToolboxPointCloud3DTilesHandler()
JOB_TYPE = "toolbox_pointcloud_3dtiles"


# ----------------------------------------------------------------------
# 样本与解析辅助
# ----------------------------------------------------------------------


def _sample_points(
    n: int = 2400,
    *,
    seed: int = 7,
    projected: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """生成确定性合成点云：经纬度（EPSG:4326）或 CGCS2000 3° 带投影（EPSG:4547）。"""

    rng = np.random.default_rng(seed)
    if projected:
        x = 500000.0 + rng.random(n) * 400.0
        y = 3300000.0 + rng.random(n) * 300.0
        z = 50.0 + rng.random(n) * 20.0
    else:
        x = 114.0 + rng.random(n) * 0.004
        y = 30.0 + rng.random(n) * 0.003
        z = 50.0 + rng.random(n) * 20.0
    colors = rng.integers(0, 256, size=(n, 3), dtype=np.uint8)
    intensity = np.rint(rng.random(n) * 60000.0)
    return np.column_stack((x, y, z)), colors, intensity


def _write_ply_ascii(
    path: Path,
    xyz: np.ndarray,
    colors: np.ndarray | None = None,
    intensity: np.ndarray | None = None,
    *,
    comment: str | None = None,
) -> Path:
    header = ["ply", "format ascii 1.0"]
    if comment:
        header.append(f"comment {comment}")
    header += [
        f"element vertex {len(xyz)}",
        "property double x",
        "property double y",
        "property double z",
    ]
    if colors is not None:
        header += ["property uchar red", "property uchar green", "property uchar blue"]
    if intensity is not None:
        header += ["property float intensity"]
    header.append("end_header")
    rows: list[str] = []
    for index in range(len(xyz)):
        values = [f"{xyz[index, 0]:.10f}", f"{xyz[index, 1]:.10f}", f"{xyz[index, 2]:.10f}"]
        if colors is not None:
            values += [str(int(channel)) for channel in colors[index]]
        if intensity is not None:
            values.append(f"{intensity[index]:.3f}")
        rows.append(" ".join(values))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([*header, *rows]) + "\n", encoding="utf-8")
    return path


def _write_ply_binary(
    path: Path,
    xyz: np.ndarray,
    colors: np.ndarray | None = None,
    intensity: np.ndarray | None = None,
    *,
    big_endian: bool = False,
    with_face: bool = False,
) -> Path:
    endian = ">" if big_endian else "<"
    fmt = "binary_big_endian" if big_endian else "binary_little_endian"
    fields: list[tuple[str, str]] = [
        ("x", f"{endian}f8"),
        ("y", f"{endian}f8"),
        ("z", f"{endian}f8"),
    ]
    header = ["ply", f"format {fmt} 1.0", f"element vertex {len(xyz)}"]
    header += ["property double x", "property double y", "property double z"]
    if colors is not None:
        header += ["property uchar red", "property uchar green", "property uchar blue"]
        fields += [("red", "u1"), ("green", "u1"), ("blue", "u1")]
    if intensity is not None:
        header += ["property float intensity"]
        fields.append(("intensity", f"{endian}f4"))
    if with_face:
        header += ["element face 1", "property list uchar int vertex_indices"]
    header.append("end_header")
    records = np.zeros(len(xyz), dtype=np.dtype(fields))
    records["x"], records["y"], records["z"] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    if colors is not None:
        records["red"], records["green"], records["blue"] = (
            colors[:, 0],
            colors[:, 1],
            colors[:, 2],
        )
    if intensity is not None:
        records["intensity"] = intensity
    payload = records.tobytes()
    if with_face:
        face = struct.pack(f"{endian}B3i", 3, 0, 1, 2)
        payload += face
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("\n".join(header) + "\n").encode("utf-8") + payload)
    return path


def _write_las(
    path: Path,
    xyz: np.ndarray,
    *,
    colors: np.ndarray | None = None,
    intensity: np.ndarray | None = None,
    srid: int | None = 4326,
) -> Path:
    laspy = pytest.importorskip("laspy")
    pyproj = pytest.importorskip("pyproj")
    point_format = 3 if colors is not None else 0
    header = laspy.LasHeader(point_format=point_format, version="1.2")
    geographic = float(np.abs(xyz[:, :2]).max()) <= 180.0
    xy_scale = 1e-9 if geographic else 0.001
    header.scales = [xy_scale, xy_scale, 0.001]
    header.offsets = [float(np.floor(xyz[:, 0].min())), float(np.floor(xyz[:, 1].min())), 0.0]
    if srid is not None:
        header.add_crs(pyproj.CRS.from_epsg(srid))
    las = laspy.LasData(header)
    las.x = xyz[:, 0]
    las.y = xyz[:, 1]
    las.z = xyz[:, 2]
    if colors is not None:
        las.red = colors[:, 0].astype(np.uint16) * 257
        las.green = colors[:, 1].astype(np.uint16) * 257
        las.blue = colors[:, 2].astype(np.uint16) * 257
    if intensity is not None:
        las.intensity = np.clip(np.rint(intensity), 0, 65535).astype(np.uint16)
    path.parent.mkdir(parents=True, exist_ok=True)
    las.write(str(path))
    return path


def _parse_pnts(data: bytes) -> dict[str, Any]:
    """独立解析并严格校验 pnts 头、Feature Table 与对齐。"""

    assert len(data) >= 28
    magic, version, byte_length, ft_json_len, ft_bin_len, bt_json_len, bt_bin_len = (
        struct.unpack_from("<4sIIIIII", data, 0)
    )
    assert magic == b"pnts"
    assert version == 1
    assert byte_length == len(data)
    assert (28 + ft_json_len) % 8 == 0
    assert ft_bin_len % 8 == 0
    assert byte_length % 8 == 0
    assert bt_json_len == 0
    assert bt_bin_len == 0
    assert 28 + ft_json_len + ft_bin_len == len(data)
    raw_json = data[28 : 28 + ft_json_len]
    text = raw_json.decode("utf-8")
    assert text == text.rstrip() + " " * (len(text) - len(text.rstrip()))
    table = json.loads(text)
    binary = data[28 + ft_json_len : 28 + ft_json_len + ft_bin_len]
    count = table["POINTS_LENGTH"]
    position_offset = table["POSITION"]["byteOffset"]
    rgb_offset = table["RGB"]["byteOffset"]
    assert position_offset == 0
    assert rgb_offset >= count * 12
    assert rgb_offset % 8 == 0
    assert rgb_offset + count * 3 <= ft_bin_len
    positions = (
        np.frombuffer(binary, dtype="<f4", count=count * 3, offset=position_offset)
        .reshape(count, 3)
        .astype(np.float64)
    )
    colors = (
        np.frombuffer(binary, dtype=np.uint8, count=count * 3, offset=rgb_offset)
        .reshape(count, 3)
        .copy()
    )
    return {"table": table, "positions": positions, "colors": colors, "count": count}


def _walk_nodes(node: dict[str, Any], depth: int = 1):
    yield node, depth
    for child in node.get("children", []):
        yield from _walk_nodes(child, depth + 1)


def _load_tileset(output_dir: Path) -> dict[str, Any]:
    return json.loads((output_dir / "tileset.json").read_text(encoding="utf-8"))


def _content_points(output_dir: Path, root: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """收集 tileset 中所有节点的 pnts 内容（内部节点抽样 + 叶节点）。"""

    positions: list[np.ndarray] = []
    colors: list[np.ndarray] = []
    for node, _depth in _walk_nodes(root):
        content = node.get("content")
        if content is None:
            continue
        parsed = _parse_pnts((output_dir / content["uri"]).read_bytes())
        positions.append(parsed["positions"])
        colors.append(parsed["colors"])
    return np.concatenate(positions), np.concatenate(colors)


def _leaf_count_sum(output_dir: Path, root: dict[str, Any]) -> int:
    """叶节点 pnts 点数之和。"""

    total = 0
    for node, _depth in _walk_nodes(root):
        if node.get("children"):
            continue
        total += _parse_pnts((output_dir / node["content"]["uri"]).read_bytes())["count"]
    return total


def _enu_to_lonlat(local: np.ndarray, transform: list[float]) -> np.ndarray:
    """按列主序根 transform 把局部 ENU 坐标还原为 WGS84 经纬度/椭球高。"""

    pyproj = pytest.importorskip("pyproj")
    col_x = np.asarray(transform[0:3])
    col_y = np.asarray(transform[4:7])
    col_z = np.asarray(transform[8:11])
    origin = np.asarray(transform[12:15])
    ecef = local[:, 0:1] * col_x + local[:, 1:2] * col_y + local[:, 2:3] * col_z + origin
    transformer = pyproj.Transformer.from_crs("EPSG:4978", "EPSG:4979", always_xy=True)
    lon, lat, height = transformer.transform(ecef[:, 0], ecef[:, 1], ecef[:, 2])
    return np.column_stack((lon, lat, height))


def _sorted_rows(values: np.ndarray) -> np.ndarray:
    keys = tuple(values[:, index] for index in range(values.shape[1] - 1, -1, -1))
    order = np.lexsort(keys)
    return values[order]


def _expected_lonlat(xyz: np.ndarray, srid: int) -> np.ndarray:
    pyproj = pytest.importorskip("pyproj")
    transformer = pyproj.Transformer.from_crs(f"EPSG:{srid}", "EPSG:4326", always_xy=True)
    lon, lat = transformer.transform(xyz[:, 0], xyz[:, 1])
    return np.column_stack((np.asarray(lon), np.asarray(lat), xyz[:, 2]))


# ----------------------------------------------------------------------
# 任务上下文
# ----------------------------------------------------------------------


def _params(data_dir: Path, input_paths: list[str], **extra: Any) -> dict[str, Any]:
    (data_dir / "outputs" / "tiles3d").mkdir(parents=True, exist_ok=True)
    params: dict[str, Any] = {
        "dataDir": str(data_dir),
        "outputDir": "outputs/tiles3d/pointcloud_job",
        "inputMode": "workspace",
        "inputPaths": list(input_paths),
        "registerAsDataset": False,
    }
    params.update(extra)
    return params


def _make_ctx(
    tmp_path: Path,
    params: dict[str, Any],
    *,
    repository: Any = None,
    storage: Any = None,
    cancel_event: threading.Event | None = None,
    on_progress: Any = None,
) -> tuple[JobContext, list[int], threading.Event]:
    settings = make_settings(tmp_path)
    event = cancel_event or threading.Event()
    progress: list[int] = []

    def report(value: int) -> None:
        progress.append(value)
        if on_progress is not None:
            on_progress(value)

    job = Job(
        id=1,
        dataset_id=None,
        job_type=JOB_TYPE,
        queue="heavy",
        params_json=dict(params),
    )
    ctx = JobContext(
        job=job,
        dataset=None,
        settings=settings,
        repository=repository if repository is not None else InMemoryRepository(),
        storage=storage if storage is not None else FakeStorage(),
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=tmp_path / "job",
        cancel_event=event,
        progress_callback=report,
    )
    return ctx, progress, event


def _output_dir(tmp_path: Path) -> Path:
    return tmp_path / "data" / "outputs" / "tiles3d" / "pointcloud_job"


def _assert_output_clean(tmp_path: Path) -> None:
    output_dir = _output_dir(tmp_path)
    assert not (output_dir / "tileset.json").exists()
    assert not (output_dir / "tiles").exists()
    assert not (output_dir / "task-meta.json").exists()


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------


def test_pointcloud_options_defaults() -> None:
    options = parse_pointcloud_options({})
    assert options.max_points_per_tile == DEFAULT_MAX_POINTS_PER_TILE == 60000
    assert options.color_mode == "rgb"
    assert options.geometric_error_scale == 1.0
    assert options.draco is False
    assert options.source_srid is None


def test_pointcloud_options_accept_aliases_and_string_values() -> None:
    options = parse_pointcloud_options(
        {
            "max_points_per_tile": "2000",
            "color_mode": "ELEVATION",
            "geometricErrorScale": "2.5",
            "draco": "true",
            "source_srid": 4547,
        }
    )
    assert options.max_points_per_tile == 2000
    assert options.color_mode == "elevation"
    assert options.geometric_error_scale == 2.5
    assert options.draco is True
    assert options.source_srid == 4547
    # 空字符串视为未提供（表单常见写法）
    assert parse_pointcloud_options({"maxPointsPerTile": ""}).max_points_per_tile == 60000
    assert parse_pointcloud_options({"sourceSrid": ""}).source_srid is None


@pytest.mark.parametrize(
    ("raw", "needle"),
    [
        ({"maxPointsPerTile": 999}, "maxPointsPerTile"),
        ({"maxPointsPerTile": 500001}, "maxPointsPerTile"),
        ({"maxPointsPerTile": "abc"}, "maxPointsPerTile"),
        ({"colorMode": "rainbow"}, "colorMode"),
        ({"geometricErrorScale": 0}, "geometricErrorScale"),
        ({"geometricErrorScale": -1}, "geometricErrorScale"),
        ({"geometricErrorScale": "nan"}, "geometricErrorScale"),
        ({"draco": "maybe"}, "draco"),
        ({"sourceSrid": 1999}, "sourceSrid"),
        ({"sourceSrid": 100001}, "sourceSrid"),
        ({"sourceSrid": "abc"}, "sourceSrid"),
        ({"sourceSrid": True}, "sourceSrid"),
    ],
)
def test_pointcloud_options_reject_invalid_values(raw: dict[str, Any], needle: str) -> None:
    with pytest.raises(HandlerError) as excinfo:
        parse_pointcloud_options(raw)
    assert needle in str(excinfo.value)


# ----------------------------------------------------------------------
# PLY 读取
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("layout", "comment"),
    [
        ("ascii", "crs: EPSG:4326"),
        ("binary_little_endian", None),
        ("binary_big_endian", None),
    ],
)
def test_ply_readers_roundtrip(tmp_path: Path, layout: str, comment: str | None) -> None:
    xyz, colors, intensity = _sample_points(300, seed=3)
    path = tmp_path / "cloud.ply"
    if layout == "ascii":
        _write_ply_ascii(path, xyz, colors, intensity, comment=comment)
    else:
        _write_ply_binary(path, xyz, colors, intensity, big_endian=layout == "binary_big_endian")
    cloud = read_point_cloud_file(path)
    assert cloud.xyz.shape == (300, 3)
    assert cloud.xyz == pytest.approx(xyz, rel=0.0, abs=1e-8)
    assert cloud.colors is not None
    assert np.array_equal(cloud.colors, colors)
    assert cloud.intensity is not None
    assert cloud.intensity == pytest.approx(intensity, rel=0.0, abs=1e-3)
    if comment:
        assert cloud.source_srid == 4326
        assert any("PLY 头部注释" in item for item in cloud.warnings)
    else:
        assert cloud.source_srid is None


@pytest.mark.parametrize("big_endian", [False, True])
def test_ply_ignores_face_list_after_vertex(tmp_path: Path, big_endian: bool) -> None:
    xyz, colors, _intensity = _sample_points(50, seed=4)
    path = _write_ply_binary(
        tmp_path / "with_face.ply", xyz, colors, None, big_endian=big_endian, with_face=True
    )
    cloud = read_point_cloud_file(path)
    assert cloud.xyz.shape == (50, 3)
    assert cloud.colors is not None
    assert np.array_equal(cloud.colors, colors)


def test_ply_ascii_with_face_and_extra_properties(tmp_path: Path) -> None:
    xyz, colors, _intensity = _sample_points(20, seed=5)
    lines = [
        "ply",
        "format ascii 1.0",
        "element vertex 20",
        "property float x",
        "property float y",
        "property float z",
        "property uchar red",
        "property uchar green",
        "property uchar blue",
        "element face 2",
        "property list uchar int vertex_indices",
        "end_header",
    ]
    for index in range(20):
        coordinates = [f"{value:.6f}" for value in xyz[index]]
        channels = [str(int(channel)) for channel in colors[index]]
        lines.append(" ".join([*coordinates, *channels]))
    lines += ["3 0 1 2", "3 2 3 4"]
    path = tmp_path / "face_ascii.ply"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    cloud = read_point_cloud_file(path)
    assert cloud.xyz == pytest.approx(xyz, abs=1e-5)
    assert cloud.colors is not None
    assert np.array_equal(cloud.colors, colors)


def test_ply_16bit_and_float_colors_are_scaled(tmp_path: Path) -> None:
    xyz, _colors, _intensity = _sample_points(4, seed=6)
    path = tmp_path / "colors.ply"
    header = "\n".join(
        [
            "ply",
            "format binary_little_endian 1.0",
            "element vertex 4",
            "property double x",
            "property double y",
            "property double z",
            "property ushort red",
            "property ushort green",
            "property ushort blue",
            "property float intensity",
            "end_header",
        ]
    )
    dtype = np.dtype(
        [
            ("x", "<f8"),
            ("y", "<f8"),
            ("z", "<f8"),
            ("red", "<u2"),
            ("green", "<u2"),
            ("blue", "<u2"),
            ("intensity", "<f4"),
        ]
    )
    records = np.zeros(4, dtype=dtype)
    records["x"], records["y"], records["z"] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    records["red"] = [0, 257, 32768, 65535]
    records["green"] = [65535, 257, 32768, 0]
    records["blue"] = [0, 128, 32768, 65535]
    records["intensity"] = [0.0, 0.25, 0.5, 1.0]
    path.write_bytes(header.encode("utf-8") + b"\n" + records.tobytes())
    cloud = read_point_cloud_file(path)
    assert cloud.colors is not None
    assert cloud.colors[0].tolist() == [0, 255, 0]
    assert cloud.colors[3].tolist() == [255, 0, 255]
    assert cloud.colors[1].tolist() == [1, 1, 0]  # 128/65535*255≈0.5→0；257/65535*255=1
    assert cloud.intensity is not None
    assert cloud.intensity == pytest.approx([0.0, 0.25, 0.5, 1.0])


@pytest.mark.parametrize(
    ("payload", "needle"),
    [
        (b"notply\n", "不是合法的 PLY"),
        (
            b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nend_header\n0\n",
            "缺少 'y'",
        ),
        (
            b"ply\nformat ascii 1.0\nelement vertex 0\nproperty float x\n"
            b"property float y\nproperty float z\nend_header\n",
            "数量为 0",
        ),
        (
            b"ply\nformat ascii 1.0\nelement vertex 2\nproperty float x\n"
            b"property float y\nproperty float z\nend_header\n1 2 3\n",
            "数据不足",
        ),
        (
            b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\n"
            b"property float y\nproperty float z\nend_header\n1 nan 3\n",
            "NaN/Inf",
        ),
        (
            b"ply\nformat binary_middle_endian 1.0\nelement vertex 1\nproperty float x\n"
            b"property float y\nproperty float z\nend_header\n",
            "format 声明非法",
        ),
        (
            b"ply\nformat binary_little_endian 1.0\nelement vertex 2\nproperty float x\n"
            b"property float y\nproperty float z\nend_header\n" + b"\x00" * 12,
            "数据不足",
        ),
        (
            b"ply\nformat ascii 1.0\nelement vertex 1\nproperty list uchar int idx\n"
            b"property float x\nproperty float y\nproperty float z\nend_header\n1 0 1 2 3\n",
            "list 属性",
        ),
        (
            b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\n"
            b"property float y\nproperty float z\nend_header\n1 2\n",
            "数值个数不符",
        ),
    ],
)
def test_ply_rejects_malformed_inputs(payload: bytes, needle: str, tmp_path: Path) -> None:
    path = tmp_path / "bad.ply"
    path.write_bytes(payload)
    with pytest.raises(PointCloudError) as excinfo:
        read_point_cloud_file(path)
    assert needle in str(excinfo.value)


# ----------------------------------------------------------------------
# LAS / LAZ 读取
# ----------------------------------------------------------------------


def test_las_and_laz_roundtrip(tmp_path: Path) -> None:
    pytest.importorskip("laspy")
    pytest.importorskip("lazrs")
    xyz, colors, intensity = _sample_points(120, seed=11)
    las_path = _write_las(
        tmp_path / "cloud.las", xyz, colors=colors, intensity=intensity, srid=4326
    )
    laz_path = _write_las(
        tmp_path / "cloud.laz", xyz, colors=colors, intensity=intensity, srid=4326
    )
    for path in (las_path, laz_path):
        cloud = read_point_cloud_file(path)
        assert cloud.source_srid == 4326
        assert cloud.xyz.shape == (120, 3)
        # 经纬度按 1e-9° 缩放，高程按 0.001 m 量化
        assert cloud.xyz[:, 0:2] == pytest.approx(xyz[:, 0:2], rel=0.0, abs=2e-9)
        assert cloud.xyz[:, 2] == pytest.approx(xyz[:, 2], rel=0.0, abs=6e-4)
        assert cloud.colors is not None
        assert np.array_equal(cloud.colors, colors)
        assert cloud.intensity is not None
        assert cloud.intensity == pytest.approx(np.rint(intensity), rel=0.0, abs=1e-9)
        assert cloud.warnings == []


def test_las_projected_crs_is_transformed(tmp_path: Path) -> None:
    pytest.importorskip("laspy")
    pytest.importorskip("pyproj")
    xyz, colors, intensity = _sample_points(200, seed=12, projected=True)
    path = _write_las(
        tmp_path / "projected.las", xyz, colors=colors, intensity=intensity, srid=4547
    )
    cloud = read_point_cloud_file(path)
    assert cloud.source_srid == 4547
    geo = transform_to_local_enu(cloud.xyz, cloud.source_srid)
    expected = _expected_lonlat(xyz, 4547)
    # LAS 投影坐标按 0.001 m 量化 → 经纬度误差约 1e-8°
    assert geo.lon == pytest.approx(expected[:, 0], rel=0.0, abs=2e-8)
    assert geo.lat == pytest.approx(expected[:, 1], rel=0.0, abs=2e-8)
    assert geo.bbox == pytest.approx(
        (expected[:, 0].min(), expected[:, 1].min(), expected[:, 0].max(), expected[:, 1].max()),
        rel=0.0,
        abs=2e-8,
    )


def test_las_without_crs_defaults_to_4326_with_warning(tmp_path: Path) -> None:
    pytest.importorskip("laspy")
    xyz, _colors, intensity = _sample_points(30, seed=13)
    path = _write_las(tmp_path / "nocrs.las", xyz, colors=None, intensity=intensity, srid=None)
    cloud = read_point_cloud_file(path)
    assert cloud.source_srid is None
    assert cloud.colors is None
    loaded = load_point_cloud([path])
    assert loaded.source_srid == 4326
    assert any("未能从输入文件推断坐标系" in item for item in loaded.warnings)


def test_las_bad_file_error(tmp_path: Path) -> None:
    pytest.importorskip("laspy")
    path = tmp_path / "broken.las"
    path.write_bytes(b"definitely not a las file")
    with pytest.raises(PointCloudError) as excinfo:
        read_point_cloud_file(path)
    assert "无法打开 LAS/LAZ 文件" in str(excinfo.value)
    assert "broken.las" in str(excinfo.value)


def test_las_cancel_during_chunk_read_propagates(tmp_path: Path) -> None:
    pytest.importorskip("laspy")
    xyz, colors, intensity = _sample_points(40, seed=14)
    path = _write_las(tmp_path / "cancel.las", xyz, colors=colors, intensity=intensity, srid=4326)
    calls = {"count": 0}

    def cancel() -> None:
        calls["count"] += 1
        if calls["count"] >= 3:
            raise TaskCanceledError("测试取消")

    with pytest.raises(TaskCanceledError):
        load_point_cloud([path], cancel_check=cancel)
    assert calls["count"] == 3


def test_laz_requires_lazrs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    pytest.importorskip("laspy")
    import builtins

    real_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "lazrs":
            raise ImportError("no lazrs")
        return real_import(name, *args, **kwargs)

    path = tmp_path / "fake.laz"
    path.write_bytes(b"LASF")
    monkeypatch.delitem(__import__("sys").modules, "lazrs", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(PointCloudError) as excinfo:
        read_point_cloud_file(path)
    assert "lazrs" in str(excinfo.value)


# ----------------------------------------------------------------------
# 多文件合并与坐标系推断
# ----------------------------------------------------------------------


def test_load_merges_files_and_infers_crs(tmp_path: Path) -> None:
    xyz_a, colors_a, intensity_a = _sample_points(40, seed=21)
    xyz_b, colors_b, intensity_b = _sample_points(25, seed=22)
    path_a = _write_ply_ascii(tmp_path / "a.ply", xyz_a, colors_a, intensity_a, comment="EPSG:4326")
    path_b = _write_ply_binary(tmp_path / "b.ply", xyz_b, colors_b, intensity_b)
    loaded = load_point_cloud([path_a, path_b])
    assert loaded.source_srid == 4326
    assert loaded.xyz.shape == (65, 3)
    assert loaded.colors is not None
    assert loaded.intensity is not None
    assert any("不含坐标系信息" in item for item in loaded.warnings)
    # 覆盖 sourceSrid 时给出明确告警
    overridden = load_point_cloud([path_a], source_srid=4547)
    assert overridden.source_srid == 4547
    assert any("覆盖文件头推断的坐标系" in item for item in overridden.warnings)


def test_load_partial_color_and_intensity_are_ignored_with_warning(tmp_path: Path) -> None:
    xyz_a, colors_a, intensity_a = _sample_points(10, seed=23)
    xyz_b, _colors_b, _intensity_b = _sample_points(5, seed=24)
    path_a = _write_ply_ascii(
        tmp_path / "full.ply", xyz_a, colors_a, intensity_a, comment="EPSG:4326"
    )
    path_b = _write_ply_ascii(tmp_path / "plain.ply", xyz_b, None, None, comment="EPSG:4326")
    loaded = load_point_cloud([path_a, path_b])
    assert loaded.colors is None
    assert loaded.intensity is None
    assert any("缺少 RGB 颜色信息" in item for item in loaded.warnings)
    assert any("缺少强度信息" in item for item in loaded.warnings)


def test_load_conflicting_crs_requires_source_srid(tmp_path: Path) -> None:
    pytest.importorskip("laspy")
    xyz_a, _, intensity_a = _sample_points(10, seed=25)
    xyz_b, _, intensity_b = _sample_points(10, seed=26, projected=True)
    path_a = _write_las(tmp_path / "a.las", xyz_a, colors=None, intensity=intensity_a, srid=4326)
    path_b = _write_las(tmp_path / "b.las", xyz_b, colors=None, intensity=intensity_b, srid=4547)
    with pytest.raises(PointCloudError) as excinfo:
        load_point_cloud([path_a, path_b])
    assert "不一致" in str(excinfo.value)
    loaded = load_point_cloud([path_a, path_b], source_srid=4547)
    assert loaded.source_srid == 4547
    assert any("覆盖文件头推断的坐标系" in item for item in loaded.warnings)


def test_load_rejects_missing_and_unsupported_files(tmp_path: Path) -> None:
    with pytest.raises(PointCloudError) as excinfo:
        load_point_cloud([])
    assert "未找到可处理的点云文件" in str(excinfo.value)
    with pytest.raises(PointCloudError) as excinfo:
        load_point_cloud([tmp_path / "missing.las"])
    assert "不存在" in str(excinfo.value)
    text = tmp_path / "clouds.txt"
    text.write_text("x y z", encoding="utf-8")
    with pytest.raises(PointCloudError) as excinfo:
        load_point_cloud([text])
    assert "不支持的点云文件" in str(excinfo.value)
    with pytest.raises(PointCloudError):
        load_point_cloud([text], source_srid=100)


# ----------------------------------------------------------------------
# 坐标变换
# ----------------------------------------------------------------------


def test_transform_is_orthonormal_and_roundtrips(tmp_path: Path) -> None:
    pytest.importorskip("pyproj")
    xyz, _colors, _intensity = _sample_points(150, seed=31)
    geo = transform_to_local_enu(xyz, 4326)
    matrix = np.asarray(geo.transform, dtype=np.float64).reshape(4, 4, order="F")
    rotation = matrix[:3, :3]
    assert np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-12)
    assert np.allclose(matrix[3, :], [0.0, 0.0, 0.0, 1.0], atol=0.0)
    assert matrix[:3, 3] == pytest.approx(geo.anchor_ecef, abs=1e-9)
    restored = _enu_to_lonlat(geo.local_xyz, list(geo.transform))
    assert restored[:, 0] == pytest.approx(xyz[:, 0], rel=0.0, abs=1e-9)
    assert restored[:, 1] == pytest.approx(xyz[:, 1], rel=0.0, abs=1e-9)
    assert restored[:, 2] == pytest.approx(xyz[:, 2], rel=0.0, abs=1e-4)
    assert geo.bbox == pytest.approx(
        (xyz[:, 0].min(), xyz[:, 1].min(), xyz[:, 0].max(), xyz[:, 1].max()),
        rel=0.0,
        abs=1e-12,
    )
    assert geo.center_lng == pytest.approx((xyz[:, 0].min() + xyz[:, 0].max()) / 2)
    assert geo.center_lat == pytest.approx((xyz[:, 1].min() + xyz[:, 1].max()) / 2)
    assert geo.anchor_alt == pytest.approx(float(xyz[:, 2].mean()), abs=0.01)


def test_transform_accepts_geocentric_source(tmp_path: Path) -> None:
    pyproj = pytest.importorskip("pyproj")
    xyz, _colors, _intensity = _sample_points(60, seed=32)
    to_ecef = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:4978", always_xy=True)
    ex, ey, ez = to_ecef.transform(xyz[:, 0], xyz[:, 1], xyz[:, 2])
    geocentric = np.column_stack((ex, ey, ez))
    geo = transform_to_local_enu(geocentric, 4978)
    assert geo.bbox == pytest.approx(
        (xyz[:, 0].min(), xyz[:, 1].min(), xyz[:, 0].max(), xyz[:, 1].max()),
        rel=0.0,
        abs=1e-7,
    )
    restored = _enu_to_lonlat(geo.local_xyz, list(geo.transform))
    assert restored[:, 0] == pytest.approx(xyz[:, 0], rel=0.0, abs=1e-8)
    assert restored[:, 1] == pytest.approx(xyz[:, 1], rel=0.0, abs=1e-8)


def test_transform_rejects_invalid_srid_and_coordinates() -> None:
    xyz = np.array([[114.0, 30.0, 10.0], [114.001, 30.001, 12.0]])
    with pytest.raises(PointCloudError) as excinfo:
        transform_to_local_enu(xyz, 999999)
    assert "sourceSrid" in str(excinfo.value)
    with pytest.raises(PointCloudError) as excinfo:
        transform_to_local_enu(xyz, 99999)
    assert "无法识别源坐标系" in str(excinfo.value)
    with pytest.raises(PointCloudError) as excinfo:
        transform_to_local_enu(np.array([[114.0, np.nan, 10.0]]), 4326)
    assert "NaN/Inf" in str(excinfo.value)
    with pytest.raises(PointCloudError) as excinfo:
        transform_to_local_enu(np.zeros((0, 3)), 4326)
    assert "形状非法" in str(excinfo.value)


# ----------------------------------------------------------------------
# 颜色
# ----------------------------------------------------------------------


def test_build_point_colors_modes() -> None:
    height = np.array([0.0, 5.0, 10.0])
    rgb = np.array([[1, 2, 3], [4, 5, 6], [7, 8, 9]], dtype=np.uint8)
    intensity = np.array([100.0, 200.0, 300.0])
    out = build_point_colors(color_mode="rgb", rgb=rgb, intensity=intensity, height=height)
    assert np.array_equal(out, rgb)

    elevation = build_point_colors(color_mode="elevation", rgb=None, intensity=None, height=height)
    assert elevation.shape == (3, 3)
    assert elevation.dtype == np.uint8
    assert tuple(int(value) for value in elevation[0]) == (32, 60, 160)
    assert tuple(int(value) for value in elevation[1]) == (0, 190, 90)
    assert tuple(int(value) for value in elevation[2]) == (215, 40, 30)

    gray = build_point_colors(color_mode="intensity", rgb=None, intensity=intensity, height=height)
    assert np.array_equal(gray[:, 0], gray[:, 1])
    assert np.array_equal(gray[:, 1], gray[:, 2])
    assert int(gray[0, 0]) == 0
    assert int(gray[1, 0]) == 128
    assert int(gray[2, 0]) == 255

    constant = build_point_colors(
        color_mode="elevation", rgb=None, intensity=None, height=np.full(3, 7.5)
    )
    assert np.array_equal(constant, np.tile(np.array([0, 190, 90], dtype=np.uint8), (3, 1)))


def test_build_point_colors_missing_attributes() -> None:
    height = np.array([0.0, 5.0, 10.0])
    with pytest.raises(PointCloudError) as excinfo:
        build_point_colors(color_mode="rgb", rgb=None, intensity=None, height=height)
    assert "RGB" in str(excinfo.value)
    with pytest.raises(PointCloudError) as excinfo:
        build_point_colors(color_mode="intensity", rgb=None, intensity=None, height=height)
    assert "强度" in str(excinfo.value)
    with pytest.raises(PointCloudError) as excinfo:
        build_point_colors(
            color_mode="intensity",
            rgb=None,
            intensity=np.array([1.0, np.nan]),
            height=height,
        )
    assert "形状" in str(excinfo.value)
    with pytest.raises(PointCloudError) as excinfo:
        build_point_colors(color_mode="rainbow", rgb=None, intensity=None, height=height)
    assert "不支持" in str(excinfo.value)
    with pytest.raises(PointCloudError) as excinfo:
        build_point_colors(
            color_mode="elevation",
            rgb=None,
            intensity=None,
            height=np.array([np.nan, 1.0, 2.0]),
        )
    assert "高程" in str(excinfo.value)


# ----------------------------------------------------------------------
# pnts 编码
# ----------------------------------------------------------------------


def test_encode_pnts_layout_and_padding() -> None:
    local = np.array([[0.5, -1.25, 3.0], [1.0, 2.0, -4.5], [10.0, 20.0, 30.0]], dtype=np.float64)
    colors = np.array([[255, 0, 1], [0, 128, 255], [9, 8, 7]], dtype=np.uint8)
    data = encode_pnts(local, colors)
    parsed = _parse_pnts(data)
    assert parsed["count"] == 3
    assert parsed["positions"].dtype == np.float64
    assert np.allclose(parsed["positions"], local.astype(np.float32).astype(np.float64))
    assert np.array_equal(parsed["colors"], colors)
    assert parsed["table"]["RGB"]["byteOffset"] == 40  # 3*12=36 → 对齐到 40
    assert len(data) % 8 == 0


def test_encode_pnts_single_point_and_errors() -> None:
    data = encode_pnts(np.array([[1.0, 2.0, 3.0]]), np.array([[1, 2, 3]], dtype=np.uint8))
    parsed = _parse_pnts(data)
    assert parsed["count"] == 1
    assert parsed["positions"][0].tolist() == [1.0, 2.0, 3.0]
    with pytest.raises(PointCloudError):
        encode_pnts(np.zeros((0, 3)), np.zeros((0, 3), dtype=np.uint8))
    with pytest.raises(PointCloudError):
        encode_pnts(np.array([[1.0, np.nan, 3.0]]), np.zeros((1, 3), dtype=np.uint8))
    with pytest.raises(PointCloudError):
        encode_pnts(np.zeros((2, 3)), np.zeros((3, 3), dtype=np.uint8))
    with pytest.raises(PointCloudError):
        encode_pnts(np.zeros((2, 2)), np.zeros((2, 3), dtype=np.uint8))


# ----------------------------------------------------------------------
# 瓦片树构建
# ----------------------------------------------------------------------


def _build_sample(
    tmp_path: Path,
    n: int = 5000,
    *,
    max_points: int = 1000,
    scale: float = 1.0,
    name: str = "out",
) -> tuple[Any, Any, Any, Path, list[int]]:
    xyz, _colors, _intensity = _sample_points(n, seed=41)
    geo = transform_to_local_enu(xyz, 4326)
    rs = np.random.default_rng(42)
    colors = rs.integers(0, 256, size=(n, 3), dtype=np.uint8)
    output_dir = tmp_path / name
    progress: list[int] = []
    built = write_pointcloud_tileset(
        geo.local_xyz,
        colors,
        transform=geo.transform,
        max_points_per_tile=max_points,
        geometric_error_scale=scale,
        output_dir=output_dir,
        progress=progress.append,
    )
    return built, geo, colors, output_dir, progress


def test_write_tileset_structure_and_lod(tmp_path: Path) -> None:
    pytest.importorskip("pyproj")
    built, geo, colors, output_dir, progress = _build_sample(
        tmp_path, n=10000, max_points=1000, name="lod"
    )
    tileset = built.tileset
    assert tileset["asset"]["version"] == "1.0"
    root = tileset["root"]
    assert len(root["transform"]) == 16
    assert root["transform"] == pytest.approx(list(geo.transform), abs=1e-12)
    assert root["geometricError"] == pytest.approx(tileset["geometricError"])
    assert (output_dir / "tileset.json").exists() is False  # tileset JSON 由 handler 写入

    # 节点计数：10000 点 / 1000 → 15 个节点、8 个叶节点、深度 4
    nodes = list(_walk_nodes(root))
    assert built.point_count == 10000
    assert built.node_count == 15
    assert built.leaf_count == 8
    assert built.content_count == 15
    assert len(nodes) == 15
    assert max(depth for _node, depth in nodes) == 4
    assert all(node["refine"] == "ADD" for node, _depth in nodes)

    # 每个节点都有 pnts 且不超过上限；内部节点误差严格大于子节点，叶节点误差为 0
    counts: dict[str, int] = {}
    for node, _depth in nodes:
        uri = node["content"]["uri"]
        parsed = _parse_pnts((output_dir / uri).read_bytes())
        counts[uri] = parsed["count"]
        assert 0 < parsed["count"] <= 1000
        if node.get("children"):
            assert node["geometricError"] > 0
            for child in node["children"]:
                assert node["geometricError"] > child["geometricError"]
        else:
            assert node["geometricError"] == 0
    assert root.get("children") and len(root["children"]) == 2
    assert len(counts) == 15
    assert sum(counts.values()) == 10000  # 每个点只写入一个 pnts，不重复不遗漏

    # 全部 pnts 的坐标/颜色多重集恰好等于输入点云
    all_positions, all_colors = _content_points(output_dir, root)
    assert all_positions.shape == (10000, 3)
    assert _sorted_rows(all_positions) == pytest.approx(
        _sorted_rows(np.asarray(geo.local_xyz, dtype=np.float32).astype(np.float64)),
        rel=0.0,
        abs=1e-3,
    )
    assert np.array_equal(_sorted_rows(all_colors), _sorted_rows(colors))

    # 叶节点只持有下传后的剩余点；内部节点按规则抽样
    assert _leaf_count_sum(output_dir, root) == 3500

    def subtree_total(node: dict[str, Any]) -> int:
        own = counts.get(node["content"]["uri"], 0) if "content" in node else 0
        return own + sum(subtree_total(child) for child in node.get("children", []))

    def check_sampling(node: dict[str, Any]) -> None:
        total = subtree_total(node)
        own = counts.get(node["content"]["uri"], 0) if "content" in node else 0
        children = node.get("children", [])
        if total <= 1000:
            assert own == total
            assert not children
            return
        assert own == min(1000, total // 2, total - 2)
        assert len(children) == 2
        assert sum(subtree_total(child) for child in children) == total - own
        for child in children:
            check_sampling(child)

    check_sampling(root)
    assert counts[root["content"]["uri"]] == 1000

    # 每个节点的包围体覆盖其子树全部点；根包围体与局部坐标范围一致
    def check_boxes(node: dict[str, Any]) -> np.ndarray:
        parts: list[np.ndarray] = []
        if "content" in node:
            parts.append(
                _parse_pnts((output_dir / node["content"]["uri"]).read_bytes())["positions"]
            )
        for child in node.get("children", []):
            parts.append(check_boxes(child))
        subtree_points = np.concatenate(parts)
        box = node["boundingVolume"]["box"]
        center = np.array(box[0:3])
        half = np.array(box[3:12]).reshape(3, 3)
        assert np.allclose(half, np.diag(np.diag(half)))
        coords = (subtree_points - center) @ np.linalg.inv(half)
        assert np.all(np.abs(coords) <= 1.0005), "节点包围体未覆盖其子树全部点"
        return subtree_points

    checked_points = check_boxes(root)
    assert checked_points.shape == (10000, 3)
    root_box = root["boundingVolume"]["box"]
    expected_min = geo.local_xyz.min(axis=0)
    expected_max = geo.local_xyz.max(axis=0)
    assert np.array(root_box[0:3]) == pytest.approx((expected_min + expected_max) / 2, abs=1e-3)
    assert np.diag(np.array(root_box[3:12]).reshape(3, 3)) == pytest.approx(
        (expected_max - expected_min) / 2, abs=1e-3
    )

    assert progress[-1] == 100
    assert progress == sorted(progress)


def test_write_tileset_geometric_error_scale(tmp_path: Path) -> None:
    built_one, _geo, _colors, _out, _progress = _build_sample(
        tmp_path, n=2500, max_points=1000, scale=1.0, name="scale_one"
    )
    built_two, _geo2, _colors2, _out2, _progress2 = _build_sample(
        tmp_path, n=2500, max_points=1000, scale=2.5, name="scale_two"
    )
    root_one = built_one.tileset["root"]
    root_two = built_two.tileset["root"]
    assert built_one.leaf_count == 2
    assert built_one.content_count == 3
    assert root_two["geometricError"] == pytest.approx(root_one["geometricError"] * 2.5)
    for node_one, node_two in zip(_walk_nodes(root_one), _walk_nodes(root_two), strict=True):
        assert node_two[0]["geometricError"] == pytest.approx(
            node_one[0]["geometricError"] * 2.5, rel=1e-9, abs=1e-9
        )


def test_write_tileset_single_leaf(tmp_path: Path) -> None:
    built, _geo, _colors, output_dir, _progress = _build_sample(
        tmp_path, n=300, max_points=1000, name="single"
    )
    root = built.tileset["root"]
    assert built.node_count == 1
    assert built.leaf_count == 1
    assert "children" not in root
    assert root["geometricError"] == 0
    assert built.tileset["geometricError"] == 0
    parsed = _parse_pnts((output_dir / root["content"]["uri"]).read_bytes())
    assert parsed["count"] == 300


def test_write_tileset_rejects_bad_arguments_and_cancels(tmp_path: Path) -> None:
    local = np.zeros((10, 3))
    colors = np.zeros((10, 3), dtype=np.uint8)
    transform = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    common = {
        "transform": transform,
        "max_points_per_tile": 1000,
        "geometric_error_scale": 1.0,
        "output_dir": tmp_path / "bad",
    }
    with pytest.raises(PointCloudError):
        write_pointcloud_tileset(local, colors, **{**common, "max_points_per_tile": 0})
    with pytest.raises(PointCloudError):
        write_pointcloud_tileset(local, colors, **{**common, "geometric_error_scale": 0.0})
    with pytest.raises(PointCloudError):
        write_pointcloud_tileset(local, colors, **{**common, "transform": transform[:15]})
    with pytest.raises(PointCloudError):
        write_pointcloud_tileset(local, colors[:5], **common)

    calls = {"count": 0}

    def cancel() -> None:
        calls["count"] += 1
        if calls["count"] > 1:
            raise TaskCanceledError("测试取消")

    big_local = np.zeros((2500, 3))
    big_colors = np.zeros((2500, 3), dtype=np.uint8)
    with pytest.raises(TaskCanceledError):
        write_pointcloud_tileset(big_local, big_colors, **common, cancel_check=cancel)


# ----------------------------------------------------------------------
# Handler：正常路径
# ----------------------------------------------------------------------


def test_handler_end_to_end_ply_projected(tmp_path: Path) -> None:
    pytest.importorskip("pyproj")
    data_dir = tmp_path / "data"
    xyz, colors, intensity = _sample_points(2500, seed=51, projected=True)
    source = _write_ply_binary(
        data_dir / "inputs" / "clouds" / "nested" / "cloud.ply", xyz, colors, intensity
    )
    params = _params(
        data_dir,
        ["inputs/clouds"],
        maxPointsPerTile=1000,
        colorMode="rgb",
        geometricErrorScale=1.25,
        draco=False,
        sourceSrid=4547,
    )
    ctx, progress, _event = _make_ctx(tmp_path, params)
    update = HANDLER.run(ctx)
    assert update.artifact_key is None
    output_dir = _output_dir(tmp_path)
    assert (output_dir / "tileset.json").is_file()
    assert (output_dir / "task-meta.json").is_file()
    assert output_dir.joinpath("tiles").is_dir()
    assert source.exists()

    result = ctx.result_json
    assert result["success"] is True
    assert result["toolType"] == JOB_TYPE
    assert result["srid"] == 4326
    assert result["registered"] is False
    summary = result["summary"]
    assert summary["pointCount"] == 2500
    assert summary["tileCount"] == 3
    assert summary["contentCount"] == 3
    assert summary["nodeCount"] == 3
    assert summary["leafTileCount"] == 2
    assert summary["internalTileCount"] == 1
    assert summary["contentFormat"] == "pnts"
    assert summary["colorMode"] == "rgb"
    assert summary["maxPointsPerTile"] == 1000
    assert summary["geometricErrorScale"] == 1.25
    assert summary["sourceSrid"] == 4547
    assert summary["outputSrid"] == 4326
    assert summary["draco"] is False
    assert summary["inputFileCount"] == 1
    assert summary["inputFiles"] == ["cloud.ply"]
    assert len(summary["anchorEcef"]) == 3
    assert all(math.isfinite(value) for value in summary["anchorEcef"])

    expected = _expected_lonlat(xyz, 4547)
    expected_bbox = [
        float(expected[:, 0].min()),
        float(expected[:, 1].min()),
        float(expected[:, 0].max()),
        float(expected[:, 1].max()),
    ]
    assert result["bbox"] == pytest.approx(expected_bbox, rel=0.0, abs=1e-6)
    assert summary["anchor"]["lng"] == pytest.approx(float(expected[:, 0].mean()), abs=1e-4)
    assert summary["anchor"]["lat"] == pytest.approx(float(expected[:, 1].mean()), abs=1e-4)

    # 文件清单与磁盘一致
    files = {item["path"]: item["size"] for item in result["files"]}
    assert set(files) == {"tileset.json", *(f"tiles/{index}.pnts" for index in range(3))}
    assert result["fileCount"] == 4
    assert result["totalBytes"] == sum(files.values())
    for relative, size in files.items():
        assert (output_dir / relative).stat().st_size == size
    task_meta = json.loads((output_dir / "task-meta.json").read_text(encoding="utf-8"))
    assert task_meta["parameters"]["maxPointsPerTile"] == 1000
    assert "dataDir" not in task_meta["parameters"]
    assert task_meta["inputs"][0]["path"] == "inputs/clouds"
    assert task_meta["coordinateSystem"] == {"srid": 4326, "bboxSrid": 4326}
    assert task_meta["summary"]["pointCount"] == 2500

    # tileset 内容与坐标还原
    tileset = _load_tileset(output_dir)
    root = tileset["root"]
    content_positions, content_colors = _content_points(output_dir, root)
    assert content_positions.shape == (2500, 3)
    restored = _enu_to_lonlat(content_positions, root["transform"])
    assert _sorted_rows(restored[:, :2]) == pytest.approx(
        _sorted_rows(expected[:, :2]), rel=0.0, abs=1e-6
    )
    assert np.array_equal(_sorted_rows(content_colors), _sorted_rows(colors))

    # 进度：handler 阶段 ≤ 85，finalize 阶段最多 99，整体单调
    assert progress == sorted(progress)
    assert progress[-1] == 99
    assert max(value for value in progress if value < 90) <= 85
    assert 99 in progress


def test_handler_intensity_color_mode(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xyz, _colors, intensity = _sample_points(600, seed=52)
    _write_ply_ascii(data_dir / "inputs" / "points.ply", xyz, None, intensity, comment="EPSG:4326")
    params = _params(
        data_dir,
        ["inputs/points.ply"],
        maxPointsPerTile=1000,
        colorMode="intensity",
        geometricErrorScale=1.0,
    )
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    HANDLER.run(ctx)
    output_dir = _output_dir(tmp_path)
    root = _load_tileset(output_dir)["root"]
    _positions, leaf_colors = _content_points(output_dir, root)
    assert np.array_equal(leaf_colors[:, 0], leaf_colors[:, 1])
    assert np.array_equal(leaf_colors[:, 1], leaf_colors[:, 2])
    assert int(leaf_colors[:, 0].min()) == 0
    assert int(leaf_colors[:, 0].max()) == 255
    summary = ctx.result_json["summary"]
    assert summary["colorMode"] == "intensity"
    assert summary["pointCount"] == 600


def test_handler_register_as_dataset_uploads_to_models(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xyz, colors, _intensity = _sample_points(300, seed=67)
    _write_ply_ascii(data_dir / "inputs" / "a.ply", xyz, colors, None, comment="EPSG:4326")
    repository = InMemoryRepository()
    repository.add_dataset(5, data_type="model_3d", category="model_3d", status="processing")
    storage = FakeStorage()
    params = _params(
        data_dir,
        ["inputs/a.ply"],
        registerAsDataset=True,
        targetDatasetId=5,
    )
    ctx, _progress, _event = _make_ctx(tmp_path, params, repository=repository, storage=storage)
    update = HANDLER.run(ctx)
    assert update.status == "ready"
    assert update.artifact_key == "models/5/tileset.json"
    assert update.bbox is not None and len(update.bbox) == 4
    assert update.meta_json is not None
    assert update.meta_json["toolboxTool"] == JOB_TYPE
    assert update.meta_json["outputDir"] == "outputs/tiles3d/pointcloud_job"
    result = ctx.result_json
    assert result["registered"] is True
    assert result["datasetId"] == 5
    assert result["artifactKey"] == "models/5/tileset.json"
    uploaded = set(storage.directory_uploads)
    assert ("gis-models", "models/5/tileset.json") in uploaded
    assert ("gis-models", "models/5/tiles/0.pnts") in uploaded
    assert all("task-meta.json" not in key for _bucket, key in uploaded)


def test_handler_elevation_color_mode_and_warnings(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xyz, colors, _intensity = _sample_points(300, seed=53)
    # 不写 CRS 注释且不传 sourceSrid → 默认 4326 并产生告警
    _write_ply_binary(data_dir / "inputs" / "points.ply", xyz, colors, None)
    params = _params(
        data_dir,
        ["inputs/points.ply"],
        maxPointsPerTile=1000,
        colorMode="elevation",
    )
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    HANDLER.run(ctx)
    result = ctx.result_json
    assert any("未能从输入文件推断坐标系" in item for item in result["warnings"])
    assert result["summary"]["sourceSrid"] == 4326
    output_dir = _output_dir(tmp_path)
    root = _load_tileset(output_dir)["root"]
    _positions, leaf_colors = _content_points(output_dir, root)
    assert not np.array_equal(_sorted_rows(leaf_colors), _sorted_rows(colors))


def test_handler_zip_input_and_merge(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xyz_a, colors_a, intensity_a = _sample_points(400, seed=54)
    xyz_b, colors_b, intensity_b = _sample_points(300, seed=55)
    first = _write_ply_ascii(
        tmp_path / "src" / "first.ply", xyz_a, colors_a, intensity_a, comment="EPSG:4326"
    )
    second = _write_ply_binary(tmp_path / "src" / "second.ply", xyz_b, colors_b, intensity_b)
    (data_dir / "inputs").mkdir(parents=True, exist_ok=True)
    archive = data_dir / "inputs" / "clouds.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(first, arcname="dataset/first.ply")
        zf.write(second, arcname="dataset/nested/second.ply")
    params = _params(
        data_dir,
        ["inputs/clouds.zip"],
        maxPointsPerTile=1000,
        colorMode="rgb",
        geometricErrorScale=1.0,
    )
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    HANDLER.run(ctx)
    result = ctx.result_json
    assert result["summary"]["pointCount"] == 700
    assert result["summary"]["inputFileCount"] == 2
    assert any("不含坐标系信息" in item for item in result["warnings"])
    assert result["fileCount"] == 2  # tileset.json + 1 个 pnts（700 点 ≤ 单瓦片上限）
    assert result["summary"]["tileCount"] == 1
    output_dir = _output_dir(tmp_path)
    root = _load_tileset(output_dir)["root"]
    content_positions, content_colors = _content_points(output_dir, root)
    assert content_positions.shape == (700, 3)
    assert np.array_equal(
        _sorted_rows(content_colors), _sorted_rows(np.concatenate((colors_a, colors_b)))
    )


# ----------------------------------------------------------------------
# Handler：错误、取消与清理
# ----------------------------------------------------------------------


def test_handler_draco_true_is_rejected(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xyz, colors, _ = _sample_points(50, seed=61)
    _write_ply_ascii(data_dir / "inputs" / "a.ply", xyz, colors, None, comment="EPSG:4326")
    params = _params(data_dir, ["inputs/a.ply"], draco=True)
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    with pytest.raises(HandlerError) as excinfo:
        HANDLER.run(ctx)
    message = str(excinfo.value)
    assert "Draco" in message
    assert "draco=false" in message
    _assert_output_clean(tmp_path)


def test_handler_missing_rgb_and_intensity_error(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xyz, _colors, _intensity = _sample_points(80, seed=62)
    _write_ply_ascii(data_dir / "inputs" / "plain.ply", xyz, None, None, comment="EPSG:4326")
    for extra, needle in (
        ({"colorMode": "rgb"}, "RGB"),
        ({"colorMode": "intensity"}, "强度"),
    ):
        params = _params(data_dir, ["inputs/plain.ply"], **extra)
        ctx, _progress, _event = _make_ctx(tmp_path, params)
        with pytest.raises(HandlerError) as excinfo:
            HANDLER.run(ctx)
        assert needle in str(excinfo.value)
        _assert_output_clean(tmp_path)


def test_handler_missing_inputs(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    (data_dir / "inputs" / "empty").mkdir(parents=True, exist_ok=True)
    (data_dir / "inputs" / "notes.txt").write_text("no point cloud here", encoding="utf-8")
    for input_paths in (["inputs/empty"], ["inputs/notes.txt"]):
        params = _params(data_dir, input_paths)
        ctx, _progress, _event = _make_ctx(tmp_path, params)
        with pytest.raises(HandlerError) as excinfo:
            HANDLER.run(ctx)
        assert "未在输入路径中找到点云文件" in str(excinfo.value)
        _assert_output_clean(tmp_path)

    params = _params(data_dir, ["inputs/does-not-exist"])
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    with pytest.raises(HandlerError) as excinfo:
        HANDLER.run(ctx)
    assert "不存在" in str(excinfo.value)


@pytest.mark.parametrize(
    ("extra", "needle"),
    [
        ({"maxPointsPerTile": 999}, "maxPointsPerTile"),
        ({"maxPointsPerTile": 500001}, "maxPointsPerTile"),
        ({"colorMode": "rainbow"}, "colorMode"),
        ({"geometricErrorScale": 0}, "geometricErrorScale"),
        ({"draco": "maybe"}, "draco"),
        ({"sourceSrid": 1999}, "sourceSrid"),
    ],
)
def test_handler_invalid_parameters_do_not_write_outputs(
    tmp_path: Path, extra: dict[str, Any], needle: str
) -> None:
    data_dir = tmp_path / "data"
    xyz, colors, _ = _sample_points(50, seed=63)
    _write_ply_ascii(data_dir / "inputs" / "a.ply", xyz, colors, None, comment="EPSG:4326")
    params = _params(data_dir, ["inputs/a.ply"], **extra)
    ctx, _progress, _event = _make_ctx(tmp_path, params)
    with pytest.raises(HandlerError) as excinfo:
        HANDLER.run(ctx)
    assert needle in str(excinfo.value)
    _assert_output_clean(tmp_path)


def test_handler_dataset_mode_is_rejected(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    (data_dir / "outputs" / "tiles3d").mkdir(parents=True, exist_ok=True)
    xyz, colors, _ = _sample_points(40, seed=64)
    raw = _write_ply_ascii(tmp_path / "raw" / "source.ply", xyz, colors, None, comment="EPSG:4326")
    repository = InMemoryRepository()
    repository.add_dataset(
        7,
        data_type="model_3d",
        category="model_3d",
        raw_key="raw/7.ply",
        status="ready",
    )
    storage = FakeStorage({"raw/7.ply": raw})
    params = {
        "dataDir": str(data_dir),
        "outputDir": "outputs/tiles3d/pointcloud_job",
        "inputMode": "dataset",
        "sourceDatasetId": 7,
        "registerAsDataset": False,
    }
    ctx, _progress, _event = _make_ctx(tmp_path, params, repository=repository, storage=storage)
    with pytest.raises(HandlerError) as excinfo:
        HANDLER.run(ctx)
    assert "仅支持 inputMode=workspace" in str(excinfo.value)
    _assert_output_clean(tmp_path)


def test_handler_cancel_before_start_and_during_tiling(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xyz, colors, _ = _sample_points(2500, seed=65)
    _write_ply_ascii(data_dir / "inputs" / "a.ply", xyz, colors, None, comment="EPSG:4326")

    event = threading.Event()
    event.set()
    ctx, _progress, _event = _make_ctx(
        tmp_path, _params(data_dir, ["inputs/a.ply"]), cancel_event=event
    )
    with pytest.raises(TaskCanceledError):
        HANDLER.run(ctx)
    _assert_output_clean(tmp_path)

    event = threading.Event()

    def on_progress(value: int) -> None:
        if value >= 55:
            event.set()

    params = _params(data_dir, ["inputs/a.ply"], maxPointsPerTile=1000)
    ctx, progress, _event = _make_ctx(tmp_path, params, cancel_event=event, on_progress=on_progress)
    with pytest.raises(TaskCanceledError):
        HANDLER.run(ctx)
    assert max(progress) < 99
    _assert_output_clean(tmp_path)


def test_handler_cleans_stale_outputs_before_run(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    xyz, colors, _ = _sample_points(60, seed=66)
    _write_ply_ascii(data_dir / "inputs" / "a.ply", xyz, colors, None, comment="EPSG:4326")
    output_dir = _output_dir(tmp_path)
    (output_dir / "tiles").mkdir(parents=True, exist_ok=True)
    stale = output_dir / "tiles" / "stale.pnts"
    stale.write_bytes(b"stale")
    (output_dir / "tileset.json").write_text("{}", encoding="utf-8")
    (output_dir / "task-meta.json").write_text("{}", encoding="utf-8")
    ctx, _progress, _event = _make_ctx(tmp_path, _params(data_dir, ["inputs/a.ply"]))
    HANDLER.run(ctx)
    assert not stale.exists()
    files = {item["path"] for item in ctx.result_json["files"]}
    assert "tileset.json" in files
    assert "tiles/stale.pnts" not in files
    assert all(relative.startswith(("tiles/", "tileset.json")) for relative in files)
