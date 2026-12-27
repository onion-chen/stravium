"""``toolbox_vector_tiles`` 算子测试。

覆盖三类：
1. 参数解析、命令构造、命名、确定性 ZIP、瓦片目录校验、MBTiles TMS→XYZ 转换等纯逻辑；
2. 使用真实 GDAL MVT 驱动的端到端切片（本机缺少 MVT 写能力时自动 skip）；
3. 输入/参数校验、路径安全、取消与注册数据集收尾。

真实 GDAL 由 ``gdal_bin_dir`` fixture 定位，对象存储与数据库使用内存替身。
"""

from __future__ import annotations

import gzip
import json
import math
import sqlite3
import threading
import zipfile
from pathlib import Path
from typing import Any

import pytest
from support import (
    SAMPLE_GEOJSON_3857,
    SAMPLE_GEOJSON_4326,
    FakeStorage,
    InMemoryRepository,
    create_shapefile_zip,
    make_settings,
    run_gdal_tool,
    write_geojson,
)

from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.toolbox_core import find_toolbox_files
from gis_processor.handlers.toolbox_vector_common import (
    collect_tiles,
    merge_geojsonseq_files,
    sanitize_layer_name,
    sanitize_name,
    select_layer_sql,
    transform_extent_to_wgs84,
    union_bboxes,
    write_deterministic_zip,
)
from gis_processor.handlers.toolbox_vector_tiles import (
    SIMPLIFICATION_FACTOR,
    MbTilesStats,
    ToolboxVectorTilesHandler,
    VectorTilesParams,
    build_mvt_command,
    build_part_command,
    convert_mbtiles_to_xyz,
    enrich_directory_metadata,
    extract_vector_layer_ids,
    parse_vector_tiles_params,
    verify_mbtiles_xyz,
)
from gis_processor.models import Job

_JOB_TYPE = "toolbox_vector_tiles"


# ----------------------------------------------------------------------
# 测试辅助
# ----------------------------------------------------------------------
def _workspace(tmp_path: Path, name: str = "workspace") -> tuple[Path, Path]:
    data_dir = tmp_path / name
    inputs = data_dir / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    return data_dir, inputs


def _base_params(
    data_dir: Path,
    input_paths: list[str],
    *,
    output_dir: str = "outputs/vector/run1",
    **tool_params: Any,
) -> dict[str, Any]:
    return {
        "dataDir": str(data_dir),
        "outputDir": output_dir,
        "inputMode": "workspace",
        "inputPaths": input_paths,
        "registerAsDataset": False,
        **tool_params,
    }


def _make_ctx(
    settings: Any,
    *,
    params: Any,
    runner: Any = None,
    job_type: str = _JOB_TYPE,
    job_id: int = 1,
    dataset: Any = None,
    repo: Any = None,
    storage: Any = None,
    cancel_event: threading.Event | None = None,
) -> tuple[JobContext, list[int]]:
    cancel = cancel_event if cancel_event is not None else threading.Event()
    resolved_runner = (
        runner if runner is not None else GdalRunner(settings=settings, cancel_event=cancel)
    )
    job = Job(
        id=job_id,
        dataset_id=None,
        job_type=job_type,
        queue="heavy",
        params_json=params,
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=dataset,
        settings=settings,
        repository=repo if repo is not None else InMemoryRepository(),
        storage=storage if storage is not None else FakeStorage(),
        runner=resolved_runner,
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=cancel,
        progress_callback=progress.append,
    )
    return ctx, progress


class _ExplodingRunner:
    """任何 GDAL 调用都会失败，用于断言“校验先于外部调用”。"""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, args: Any, **_: Any) -> Any:
        self.calls.append(list(args))
        raise AssertionError(f"不应调用 GDAL: {args!r}")


class _RecordingRunner:
    """委托真实 GdalRunner 并记录调用参数。"""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[list[str]] = []

    def run(self, args: Any, **kwargs: Any) -> Any:
        self.calls.append(list(args))
        return self.inner.run(args, **kwargs)


class _CancelingRunner:
    """触发取消信号后再委托真实 runner，验证取消异常不会被包装成普通 HandlerError。"""

    def __init__(self, inner: Any, cancel_event: threading.Event) -> None:
        self.inner = inner
        self.cancel_event = cancel_event

    def run(self, args: Any, **kwargs: Any) -> Any:
        self.cancel_event.set()
        return self.inner.run(args, **kwargs)


class _FailingRunner:
    """模拟 gdaltransform 不可用：抛出 HandlerError 供降级路径捕获。"""

    def run(self, args: Any, **_: Any) -> Any:
        raise HandlerError(f"模拟外部工具失败: {args[0]}")


def _require_mvt(gdal_bin_dir: Path) -> None:
    """本机 GDAL 缺少 MVT 写能力时跳过端到端测试。"""

    try:
        formats = run_gdal_tool(gdal_bin_dir, ["ogrinfo", "--formats"])
    except RuntimeError as exc:  # pragma: no cover - 环境相关
        pytest.skip(f"无法执行 ogrinfo: {exc}")
    if "MVT" not in formats:
        pytest.skip("本机 GDAL 缺少 MVT 驱动，跳过端到端切片测试")
    try:
        details = run_gdal_tool(gdal_bin_dir, ["ogrinfo", "--format", "MVT"])
    except RuntimeError as exc:  # pragma: no cover - 环境相关
        pytest.skip(f"无法读取 MVT 驱动能力: {exc}")
    if "Create()" not in details:
        pytest.skip("本机 GDAL MVT 驱动不支持写入（需要 SQLite + GEOS），跳过端到端切片测试")


def _polygon_feature_collection(name: str = "parcels") -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "name": name,
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "A", "val": 1},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [116.0, 39.5],
                            [116.5, 39.5],
                            [116.5, 40.0],
                            [116.0, 40.0],
                            [116.0, 39.5],
                        ]
                    ],
                },
            },
            {
                "type": "Feature",
                "properties": {"name": "B", "val": 2},
                "geometry": {"type": "Point", "coordinates": [117.0, 40.0]},
            },
        ],
    }


def _dense_polygon_feature_collection(vertex_count: int = 600) -> dict[str, Any]:
    """构造边界带锯齿的密顶点多边形，用于验证 simplify 开关确实影响瓦片体积。"""

    ring: list[list[float]] = []
    for index in range(vertex_count):
        x = 116.0 + index * 0.0012
        y = 40.0 + math.sin(index / 9.0) * 0.15
        ring.append([round(x, 5), round(y, 5)])
    ring.extend([[116.0 + vertex_count * 0.0012, 39.8], [116.0, 39.8], [116.0, 40.0]])
    return {
        "type": "FeatureCollection",
        "name": "dense",
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "dense"},
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            }
        ],
    }


def _write_tile_tree(root: Path, tiles: dict[str, bytes], *, metadata: bool = True) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for relative, data in tiles.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    if metadata:
        (root / "metadata.json").write_text("{}", encoding="utf-8")


def _tile_relative_paths(root: Path) -> list[str]:
    return sorted(
        path.relative_to(root).as_posix() for path in root.rglob("*.pbf") if path.is_file()
    )


def _build_mbtiles(
    path: Path,
    *,
    metadata: dict[str, str],
    tiles: list[tuple[int, int, int, bytes]],
) -> Path:
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            "CREATE TABLE metadata (name text, value text);"
            "CREATE TABLE tiles (zoom_level integer, tile_column integer, "
            "tile_row integer, tile_data blob);"
            "CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row);"
        )
        connection.executemany(
            "INSERT INTO metadata (name, value) VALUES (?, ?)", sorted(metadata.items())
        )
        connection.executemany(
            "INSERT INTO tiles (zoom_level, tile_column, tile_row, tile_data) VALUES (?, ?, ?, ?)",
            tiles,
        )
        connection.commit()
    finally:
        connection.close()
    return path


def _mbtiles_metadata(path: Path) -> dict[str, str]:
    connection = sqlite3.connect(path)
    try:
        return {
            str(name): str(value)
            for name, value in connection.execute("SELECT name, value FROM metadata")
        }
    finally:
        connection.close()


def _mbtiles_tiles(path: Path) -> list[tuple[int, int, int, bytes]]:
    connection = sqlite3.connect(path)
    try:
        return [
            (int(zoom), int(column), int(row), bytes(data))
            for zoom, column, row, data in connection.execute(
                "SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles "
                "ORDER BY zoom_level, tile_column, tile_row"
            )
        ]
    finally:
        connection.close()


def _run_handler(
    settings: Any,
    *,
    params: dict[str, Any],
    runner: Any = None,
    repo: Any = None,
    storage: Any = None,
    cancel_event: threading.Event | None = None,
    job_type: str = _JOB_TYPE,
    job_id: int = 1,
) -> tuple[Any, JobContext, list[int]]:
    ctx, progress = _make_ctx(
        settings,
        params=params,
        runner=runner,
        job_type=job_type,
        job_id=job_id,
        repo=repo,
        storage=storage,
        cancel_event=cancel_event,
    )
    update = ToolboxVectorTilesHandler().run(ctx)
    return update, ctx, progress


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------
def test_parse_params_defaults() -> None:
    params = parse_vector_tiles_params({})
    assert params == VectorTilesParams(
        min_zoom=0, max_zoom=14, output_package="mbtiles", simplify=True
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            {"minZoom": 2, "maxZoom": 8, "outputPackage": "zip", "simplify": False},
            (2, 8, "zip", False),
        ),
        ({"minZoom": "3", "maxZoom": 9.0, "outputPackage": "DIRECTORY"}, (3, 9, "directory", True)),
        ({"minZoom": " 0 ", "maxZoom": "20", "simplify": "false"}, (0, 20, "mbtiles", False)),
        ({"simplify": 0, "outputPackage": " MBTiles "}, (0, 14, "mbtiles", False)),
        ({"simplify": "yes", "outputPackage": "Zip"}, (0, 14, "zip", True)),
        ({"minZoom": None, "maxZoom": "", "outputPackage": "  "}, (0, 14, "mbtiles", True)),
    ],
)
def test_parse_params_coerces_numbers_and_booleans(
    raw: dict[str, Any], expected: tuple[Any, ...]
) -> None:
    params = parse_vector_tiles_params(raw)
    assert (
        params.min_zoom,
        params.max_zoom,
        params.output_package,
        params.simplify,
    ) == expected


@pytest.mark.parametrize(
    ("raw", "keyword"),
    [
        ({"minZoom": 5, "maxZoom": 4}, "minZoom"),
        ({"minZoom": 21}, "minZoom"),
        ({"minZoom": -1}, "minZoom"),
        ({"maxZoom": 21}, "maxZoom"),
        ({"maxZoom": -2}, "maxZoom"),
        ({"minZoom": True}, "minZoom"),
        ({"minZoom": 1.5}, "minZoom"),
        ({"minZoom": "abc"}, "minZoom"),
        ({"maxZoom": "1e2"}, "maxZoom"),
        ({"outputPackage": "pmtiles"}, "outputPackage"),
        ({"outputPackage": 1}, "outputPackage"),
        ({"simplify": "maybe"}, "simplify"),
        ({"simplify": 2}, "simplify"),
    ],
)
def test_parse_params_rejects_invalid_values(raw: dict[str, Any], keyword: str) -> None:
    with pytest.raises(HandlerError) as excinfo:
        parse_vector_tiles_params(raw)
    assert keyword in str(excinfo.value)


def test_parse_params_rejects_non_mapping() -> None:
    with pytest.raises(HandlerError):
        parse_vector_tiles_params(["minZoom", 0])  # type: ignore[arg-type]


# ----------------------------------------------------------------------
# 命令构造
# ----------------------------------------------------------------------
def test_build_mvt_command_encodes_zoom_package_and_simplify(tmp_path: Path) -> None:
    merged = tmp_path / "layer.geojsonl"
    directory_params = parse_vector_tiles_params(
        {"minZoom": 1, "maxZoom": 5, "outputPackage": "directory", "simplify": True}
    )
    command = build_mvt_command(
        source=merged,
        target=tmp_path / "tiles",
        params=directory_params,
        name="parcels",
        compress=False,
    )
    assert command[:4] == ["ogr2ogr", "-f", "MVT", str(tmp_path / "tiles")]
    assert command[4] == str(merged)
    assert "MINZOOM=1" in command and "MAXZOOM=5" in command
    assert "FORMAT=DIRECTORY" in command
    assert "COMPRESS=NO" in command
    assert f"SIMPLIFICATION={SIMPLIFICATION_FACTOR}" in command
    assert "NAME=parcels" in command
    assert "TILE_EXTENSION=pbf" in command
    assert not any("/vsi" in item.lower() for item in command)

    mbtiles_params = parse_vector_tiles_params(
        {"minZoom": 0, "maxZoom": 2, "outputPackage": "mbtiles", "simplify": False}
    )
    mbtiles_command = build_mvt_command(
        source=merged,
        target=tmp_path / "tiles.mbtiles",
        params=mbtiles_params,
        name="parcels",
        compress=True,
    )
    assert "FORMAT=MBTILES" in mbtiles_command
    assert "COMPRESS=YES" in mbtiles_command
    assert "SIMPLIFICATION=0" in mbtiles_command
    assert "TILE_EXTENSION=pbf" not in mbtiles_command


def test_build_part_command_handles_missing_crs_and_layer_selection(tmp_path: Path) -> None:
    source = tmp_path / "cities.shp"
    output = tmp_path / "part.geojsonl"
    command = build_part_command(
        source=source, output=output, layer_name='a"b', source_has_crs=False
    )
    assert command[:5] == ["ogr2ogr", "-f", "GeoJSONSeq", str(output), str(source)]
    assert command[command.index("-t_srs") + 1] == "EPSG:4326"
    assert command[command.index("-s_srs") + 1] == "EPSG:4326"
    assert command[command.index("-sql") + 1] == 'SELECT * FROM "a""b"'

    command_with_crs = build_part_command(
        source=source, output=output, layer_name=None, source_has_crs=True
    )
    assert "-s_srs" not in command_with_crs
    assert "-sql" not in command_with_crs


def test_select_layer_sql_escapes_identifier() -> None:
    assert select_layer_sql("地块") == 'SELECT * FROM "地块"'
    assert select_layer_sql('we"ird') == 'SELECT * FROM "we""ird"'


# ----------------------------------------------------------------------
# 纯辅助函数
# ----------------------------------------------------------------------
def test_sanitize_name_and_layer_name_are_readable_and_safe() -> None:
    assert sanitize_name("parcels") == "parcels"
    assert sanitize_name("矢量 图层/2026:v1*?") == "矢量_图层_2026_v1"
    assert sanitize_name("../..") == "toolbox"
    assert sanitize_name("", fallback="fallback") == "fallback"
    assert sanitize_name("CON") == "_CON"
    assert sanitize_name("x" * 200) == "x" * 60
    assert sanitize_name("v1.2") == "v1.2"
    assert sanitize_layer_name("地块") == "地块"
    assert sanitize_layer_name('roads / "main"', fallback="layer") == "roads_main"
    assert sanitize_layer_name("...", fallback="layer") == "layer"


def test_write_deterministic_zip_is_reproducible_and_safe(tmp_path: Path) -> None:
    source_a = tmp_path / "a.txt"
    source_b = tmp_path / "b.txt"
    source_a.write_text("alpha", encoding="utf-8")
    source_b.write_bytes(b"beta" * 1000)
    first = tmp_path / "first.zip"
    second = tmp_path / "second.zip"
    entries = [("z/b.txt", source_b), ("a.txt", source_a)]
    write_deterministic_zip(first, entries)
    write_deterministic_zip(second, list(reversed(entries)))
    assert first.read_bytes() == second.read_bytes()
    with zipfile.ZipFile(first) as archive:
        infos = archive.infolist()
        assert [info.filename for info in infos] == ["a.txt", "z/b.txt"]
        assert all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in infos)
        assert all(not info.is_dir() for info in infos)
        assert archive.read("a.txt") == b"alpha"
        assert archive.read("z/b.txt") == b"beta" * 1000

    for bad_arcname in ("../evil.txt", "/abs.txt", "a\\b.txt", "a/../../b.txt", ""):
        with pytest.raises(HandlerError):
            write_deterministic_zip(tmp_path / "bad.zip", [(bad_arcname, source_a)])
    with pytest.raises(HandlerError):
        write_deterministic_zip(tmp_path / "dup.zip", [("a.txt", source_a), ("a.txt", source_b)])
    with pytest.raises(HandlerError):
        write_deterministic_zip(tmp_path / "missing.zip", [("a.txt", tmp_path / "nope.txt")])


def test_union_bboxes_and_bounds_helpers() -> None:
    assert union_bboxes([]) is None
    assert union_bboxes([None, None]) is None
    assert union_bboxes([(116.0, 39.5, 117.0, 40.0), None, (116.5, 39.0, 118.0, 40.5)]) == (
        116.0,
        39.0,
        118.0,
        40.5,
    )


def test_collect_tiles_accepts_valid_directory(tmp_path: Path) -> None:
    root = tmp_path / "tiles"
    _write_tile_tree(root, {"0/0/0.pbf": b"a", "1/1/0.pbf": b"b", "1/0/1.pbf": b"c"})
    stats = collect_tiles(root, min_zoom=0, max_zoom=2)
    assert stats.tile_count == 3
    assert stats.tiles_per_zoom == {"0": 1, "1": 2}
    assert stats.tile_files == ("0/0/0.pbf", "1/0/1.pbf", "1/1/0.pbf")


@pytest.mark.parametrize(
    ("tiles", "message"),
    [
        ({"0/0/0.pbf": b"a", "3/0/0.pbf": b"b"}, "超出请求范围"),
        ({"1/2/0.pbf": b"a"}, "X 坐标越界"),
        ({"1/0/2.pbf": b"a"}, "Y 坐标越界"),
        ({"0/0/0.pbf": b""}, "为空"),
        ({"0/0/0.mvt": b"a"}, "文件名非法"),
        ({"0/0/0.pbf": b"a", "stray.txt": b"b"}, "非预期文件"),
    ],
)
def test_collect_tiles_rejects_invalid_layout(
    tmp_path: Path, tiles: dict[str, bytes], message: str
) -> None:
    root = tmp_path / "tiles"
    _write_tile_tree(root, tiles)
    with pytest.raises(HandlerError) as excinfo:
        collect_tiles(root, min_zoom=0, max_zoom=2)
    assert message in str(excinfo.value)


def test_collect_tiles_requires_metadata_and_tiles(tmp_path: Path) -> None:
    no_metadata = tmp_path / "no_metadata"
    _write_tile_tree(no_metadata, {"0/0/0.pbf": b"a"}, metadata=False)
    with pytest.raises(HandlerError, match=r"metadata\.json"):
        collect_tiles(no_metadata, min_zoom=0, max_zoom=1)

    empty = tmp_path / "empty"
    _write_tile_tree(empty, {})
    with pytest.raises(HandlerError, match="未生成任何 MVT 瓦片"):
        collect_tiles(empty, min_zoom=0, max_zoom=1)


def test_enrich_directory_metadata_sets_scheme_count_and_compression() -> None:
    params = parse_vector_tiles_params(
        {"minZoom": 2, "maxZoom": 6, "outputPackage": "zip", "simplify": False}
    )
    raw = {
        "name": "tiles",
        "description": "",
        "version": 2,
        "minzoom": 2,
        "maxzoom": 6,
        "type": "overlay",
        "format": "pbf",
        "bounds": "116.0000000,39.5000000,117.0000000,40.0000000",
        "json": json.dumps({"vector_layers": [{"id": "parcels"}]}),
    }
    metadata = enrich_directory_metadata(
        raw,
        name="parcels",
        params=params,
        tile_count=7,
        tile_compression="none",
        bbox=(116.0, 39.5, 117.0, 40.0),
    )
    assert metadata["name"] == "parcels"
    assert metadata["scheme"] == "xyz"
    assert metadata["format"] == "pbf"
    assert metadata["minzoom"] == 2 and metadata["maxzoom"] == 6
    assert metadata["tileCount"] == 7
    assert metadata["tileCompression"] == "none"
    assert metadata["bounds"] == "116.0000000,39.5000000,117.0000000,40.0000000"
    assert metadata["center"] == "116.5000000,39.7500000,2"
    assert metadata["version"] == 2
    assert extract_vector_layer_ids(metadata) == ["parcels"]
    # 原始输入不应被就地修改
    assert "scheme" not in raw and "tileCount" not in raw


def test_convert_mbtiles_to_xyz_flips_tms_rows_and_keeps_gzip(tmp_path: Path) -> None:
    compressed = gzip.compress(b"mvt-bytes")
    gzip_other = gzip.compress(b"other-mvt")
    source = _build_mbtiles(
        tmp_path / "gdal.mbtiles",
        metadata={
            "name": "gdal",
            "format": "pbf",
            "scheme": "tms",
            "version": "2",
            "minzoom": "0",
            "maxzoom": "2",
            "type": "overlay",
            "description": "",
            "bounds": "116.0,39.5,117.0,40.0",
            "center": "116.5,39.75,0",
            "json": json.dumps({"vector_layers": [{"id": "parcels"}]}),
        },
        tiles=[
            (0, 0, 0, compressed),  # z=0: TMS 0 == XYZ 0
            (1, 1, 1, compressed),  # z=1: TMS 1 -> XYZ 0
            (2, 3, 2, gzip_other),  # z=2: TMS 2 -> XYZ 1
            (2, 2, 1, compressed),  # z=2: TMS 1 -> XYZ 2
        ],
    )
    destination = tmp_path / "out" / "parcels.mbtiles"
    stats = convert_mbtiles_to_xyz(
        source=source,
        destination=destination,
        name="parcels",
        min_zoom=0,
        max_zoom=2,
    )
    assert isinstance(stats, MbTilesStats)
    assert stats.tile_count == 4
    assert stats.tiles_per_zoom == {"0": 1, "1": 1, "2": 2}
    assert stats.tile_compression == "gzip"
    assert stats.bounds == (116.0, 39.5, 117.0, 40.0)
    rows = {(zoom, column, row): data for zoom, column, row, data in _mbtiles_tiles(destination)}
    assert set(rows) == {(0, 0, 0), (1, 1, 0), (2, 3, 1), (2, 2, 2)}
    assert gzip.decompress(rows[(0, 0, 0)]) == b"mvt-bytes"
    assert rows[(2, 3, 1)] == gzip_other  # 瓦片字节原样保存（不改写 gzip 内容）
    metadata = _mbtiles_metadata(destination)
    assert metadata["name"] == "parcels"
    assert metadata["scheme"] == "xyz"
    assert metadata["format"] == "pbf"
    assert metadata["minzoom"] == "0"
    assert metadata["maxzoom"] == "2"
    assert metadata["bounds"] == "116.0000000,39.5000000,117.0000000,40.0000000"
    assert json.loads(metadata["json"])["vector_layers"][0]["id"] == "parcels"
    assert not list(destination.parent.glob("*-journal"))


def test_convert_mbtiles_uses_fallback_bbox_and_handles_missing_bounds(tmp_path: Path) -> None:
    source = _build_mbtiles(
        tmp_path / "gdal.mbtiles",
        metadata={
            "name": "gdal",
            "format": "pbf",
            "scheme": "tms",
            "version": "2",
            "minzoom": "0",
            "maxzoom": "0",
            "type": "overlay",
            "json": json.dumps({"vector_layers": [{"id": "x"}]}),
        },
        tiles=[(0, 0, 0, gzip.compress(b"x"))],
    )
    destination = tmp_path / "out.mbtiles"
    stats = convert_mbtiles_to_xyz(
        source=source,
        destination=destination,
        name="fallback",
        min_zoom=0,
        max_zoom=0,
        fallback_bbox=(100.0, 20.0, 101.0, 21.0),
    )
    assert stats.bounds == (100.0, 20.0, 101.0, 21.0)
    assert stats.metadata["bounds"] == "100.0000000,20.0000000,101.0000000,21.0000000"


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda meta, tiles: meta.update({"scheme": "tms"}), "scheme"),
        (lambda meta, tiles: meta.pop("bounds"), "缺少字段"),
        (lambda meta, tiles: meta.update({"format": "png"}), "format"),
        (lambda meta, tiles: meta.update({"minzoom": "1"}), "minzoom"),
        (lambda meta, tiles: tiles.append((2, 0, 4, b"x")), "坐标越界"),
        (lambda meta, tiles: tiles.append((1, 0, 0, b"")), "空瓦片"),
        (lambda meta, tiles: tiles.append((1, 0, 1, b"plain")), "压缩格式不一致"),
    ],
)
def test_verify_mbtiles_xyz_rejects_invalid_files(
    tmp_path: Path, mutate: Any, message: str
) -> None:
    metadata: dict[str, str] = {
        "name": "tiles",
        "format": "pbf",
        "scheme": "xyz",
        "version": "2",
        "minzoom": "0",
        "maxzoom": "1",
        "type": "overlay",
        "bounds": "116.0,39.5,117.0,40.0",
        "json": "{}",
    }
    tiles: list[tuple[int, int, int, bytes]] = [(0, 0, 0, gzip.compress(b"a"))]
    mutate(metadata, tiles)
    path = _build_mbtiles(tmp_path / "bad.mbtiles", metadata=metadata, tiles=tiles)
    with pytest.raises(HandlerError) as excinfo:
        verify_mbtiles_xyz(path, min_zoom=0, max_zoom=1)
    assert message in str(excinfo.value)


def test_merge_geojsonseq_files_filters_null_geometry_and_computes_bbox(tmp_path: Path) -> None:
    first = tmp_path / "part_0.geojsonl"
    first.write_text(
        "\n".join(
            json.dumps(item)
            for item in (
                {
                    "type": "Feature",
                    "properties": {"a": 1},
                    "geometry": {"type": "Point", "coordinates": [116.0, 39.5]},
                },
                {
                    "type": "Feature",
                    "properties": {"a": 2},
                    "geometry": None,
                },
            )
        )
        + "\n",
        encoding="utf-8",
    )
    second = tmp_path / "part_1.geojsonl"
    second.write_text(
        json.dumps(
            {
                "type": "Feature",
                "properties": {"b": "x"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[117.0, 40.0], [117.5, 40.0], [117.5, 40.5], [117.0, 40.0]]],
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    output = tmp_path / "merged.geojsonl"
    result = merge_geojsonseq_files([first, second], output)
    assert result.feature_count == 2
    assert result.skipped_null == 1
    assert result.bbox == (116.0, 39.5, 117.5, 40.5)
    lines = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert [item["properties"] for item in lines] == [{"a": 1}, {"b": "x"}]
    assert all(item["geometry"] is not None for item in lines)


def test_merge_geojsonseq_rejects_broken_geometry_and_bad_json(tmp_path: Path) -> None:
    broken = tmp_path / "broken.geojsonl"
    broken.write_text(
        json.dumps(
            {
                "type": "Feature",
                "properties": {},
                "geometry": {"type": "Polygon", "coordinates": "not-a-list"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(HandlerError, match="几何"):
        merge_geojsonseq_files([broken], tmp_path / "out1.geojsonl")

    bad_json = tmp_path / "bad.geojsonl"
    bad_json.write_text("{not json}\n", encoding="utf-8")
    with pytest.raises(HandlerError, match="不是合法 JSON"):
        merge_geojsonseq_files([bad_json], tmp_path / "out2.geojsonl")

    not_feature = tmp_path / "other.geojsonl"
    not_feature.write_text(
        json.dumps({"type": "Point", "coordinates": [1, 2]}) + "\n", encoding="utf-8"
    )
    with pytest.raises(HandlerError, match="不是 GeoJSON Feature"):
        merge_geojsonseq_files([not_feature], tmp_path / "out3.geojsonl")


def test_transform_extent_uses_gdaltransform_and_rejects_missing_srid(tmp_path: Path) -> None:
    """WGS84 范围换算：4326 直接通过；3857 走 gdaltransform；无 SRID 返回 None。"""

    settings = make_settings(tmp_path)
    ctx, _ = _make_ctx(settings, params={}, job_type=_JOB_TYPE)
    assert transform_extent_to_wgs84(ctx, (116.0, 39.5, 117.0, 40.0), 4326) == (
        116.0,
        39.5,
        117.0,
        40.0,
    )
    assert transform_extent_to_wgs84(ctx, (116.0, 39.5, 117.0, 40.0), None) is None
    # 外部工具失败时优雅降级为 None（不抛出）
    failing = _FailingRunner()
    ctx_bad, _ = _make_ctx(settings, params={}, runner=failing, job_type=_JOB_TYPE)
    assert (
        transform_extent_to_wgs84(ctx_bad, (12913060.9, 4742250.0, 12968720.7, 4865942.3), 3857)
        is None
    )


# ----------------------------------------------------------------------
# 端到端：真实 GDAL MVT
# ----------------------------------------------------------------------
def test_mbtiles_package_is_xyz_and_metadata_complete(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "parcels.geojson", _polygon_feature_collection())
    params = _base_params(
        data_dir,
        ["inputs/parcels.geojson"],
        minZoom=0,
        maxZoom=3,
        outputPackage="mbtiles",
        simplify=True,
    )
    update, ctx, progress = _run_handler(gdal_settings, params=params)
    output_dir = data_dir / "outputs/vector/run1"
    result = ctx.result_json
    assert update.status is None  # 未注册数据集时 DatasetUpdate 为空
    assert sorted(path.name for path in output_dir.iterdir()) == [
        "parcels.mbtiles",
        "task-meta.json",
    ]

    # MBTiles 结构：标准 metadata + tiles；scheme=xyz；tile_row 已由 TMS 翻转
    metadata = _mbtiles_metadata(output_dir / "parcels.mbtiles")
    assert metadata["name"] == "parcels"
    assert metadata["format"] == "pbf"
    assert metadata["scheme"] == "xyz"
    assert metadata["minzoom"] == "0" and metadata["maxzoom"] == "3"
    assert metadata["type"] == "overlay" and metadata["version"] == "2"
    assert metadata["bounds"] == "116.0000000,39.5000000,117.0000000,40.0000000"
    assert extract_vector_layer_ids(metadata) == ["parcels"]
    tiles = _mbtiles_tiles(output_dir / "parcels.mbtiles")
    assert {(z, x, y) for z, x, y, _ in tiles} == {
        (0, 0, 0),
        (1, 1, 0),
        (2, 3, 1),
        (3, 6, 3),
    }
    # z=3 时 7-3=4 才是 TMS 行号；出现 3 说明已转为 XYZ
    assert (3, 6, 3) in {(z, x, y) for z, x, y, _ in tiles}
    assert (3, 6, 4) not in {(z, x, y) for z, x, y, _ in tiles}
    for _, _, _, data in tiles:
        assert data[:2] == b"\x1f\x8b"
        assert len(gzip.decompress(data)) > 0

    summary = result["summary"]
    assert summary["tileCount"] == 4
    assert summary["tilesPerZoom"] == {"0": 1, "1": 1, "2": 1, "3": 1}
    assert summary["minZoom"] == 0 and summary["maxZoom"] == 3
    assert summary["format"] == "pbf"
    assert summary["outputPackage"] == "mbtiles"
    assert summary["simplify"] is True
    assert summary["simplificationFactor"] == SIMPLIFICATION_FACTOR
    assert summary["tileScheme"] == "xyz"
    assert summary["tileCompression"] == "gzip"
    assert summary["mbtilesSourceScheme"] == "tms"
    assert summary["layerName"] == "parcels"
    assert summary["featureCount"] == 2
    assert summary["dataSrid"] == 4326
    assert summary["inputFormat"] == ["geojson"]
    assert summary["primaryFile"] == "parcels.mbtiles"
    assert "srid" not in summary and "bbox" not in summary and "files" not in summary
    assert result["srid"] == 4326
    assert result["bbox"] == pytest.approx([116.0, 39.5, 117.0, 40.0], abs=1e-6)
    assert result["warnings"] == []
    assert [item["path"] for item in result["files"]] == ["parcels.mbtiles"]
    assert progress == sorted(progress) and max(progress) <= 99
    assert 5 in progress and 80 in progress

    # task-meta.json 与 result_json 字段对齐
    task_meta = json.loads((output_dir / "task-meta.json").read_text(encoding="utf-8"))
    assert task_meta["jobId"] == 1
    assert task_meta["toolType"] == _JOB_TYPE
    assert task_meta["outputDir"] == "outputs/vector/run1"
    assert task_meta["srid"] == 4326
    assert task_meta["bbox"] == result["bbox"]
    assert task_meta["summary"] == summary
    assert task_meta["coordinateSystem"] == {"srid": 4326, "bboxSrid": 4326}
    assert task_meta["parameters"]["minZoom"] == 0
    assert task_meta["inputs"][0]["path"] == "inputs/parcels.geojson"


def test_directory_package_layout_metadata_and_primary(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "parcels.geojson", _polygon_feature_collection())
    params = _base_params(
        data_dir,
        ["inputs/parcels.geojson"],
        minZoom=0,
        maxZoom=3,
        outputPackage="directory",
        simplify=True,
    )
    _, ctx, _ = _run_handler(gdal_settings, params=params)
    output_dir = data_dir / "outputs/vector/run1"
    result = ctx.result_json
    tile_paths = _tile_relative_paths(output_dir)
    assert tile_paths == ["0/0/0.pbf", "1/1/0.pbf", "2/3/1.pbf", "3/6/3.pbf"]
    assert (output_dir / "metadata.json").is_file()
    assert not list(output_dir.glob("*.mbtiles")) and not list(output_dir.glob("*.zip"))

    metadata = json.loads((output_dir / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["name"] == "parcels"
    assert metadata["scheme"] == "xyz"
    assert metadata["format"] == "pbf"
    assert metadata["minzoom"] == 0 and metadata["maxzoom"] == 3
    assert metadata["tileCount"] == 4
    assert metadata["tileCompression"] == "none"
    assert metadata["type"] == "overlay"
    assert metadata["bounds"] == "116.0000000,39.5000000,117.0000000,40.0000000"
    assert metadata["center"] == "116.5000000,39.7500000,0"
    assert extract_vector_layer_ids(metadata) == ["parcels"]
    layer = json.loads(metadata["json"])["vector_layers"][0]
    assert layer["minzoom"] == 0 and layer["maxzoom"] == 3
    assert set(layer["fields"]) == {"name", "val"}
    for relative in tile_paths:
        data = (output_dir / relative).read_bytes()
        assert data and data[:2] != b"\x1f\x8b", "目录/ ZIP 瓦片应为未压缩 PBF，便于直接静态服务"
        assert data[0] != 0

    summary = result["summary"]
    assert summary["outputPackage"] == "directory"
    assert summary["tileCount"] == 4
    assert summary["tilesPerZoom"] == {"0": 1, "1": 1, "2": 1, "3": 1}
    assert summary["tileCompression"] == "none"
    assert summary["primaryFile"] == "metadata.json"
    assert "mbtilesSourceScheme" not in summary
    paths = [item["path"] for item in result["files"]]
    assert paths == ["0/0/0.pbf", "1/1/0.pbf", "2/3/1.pbf", "3/6/3.pbf", "metadata.json"]
    assert all(not path.startswith("task-meta") for path in paths)


def test_zip_package_is_deterministic_safe_and_xyz(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "parcels.geojson", _polygon_feature_collection())
    first_params = _base_params(
        data_dir,
        ["inputs/parcels.geojson"],
        output_dir="outputs/vector/run1",
        minZoom=0,
        maxZoom=3,
        outputPackage="zip",
    )
    _, first_ctx, _ = _run_handler(gdal_settings, params=first_params)
    first_dir = data_dir / "outputs/vector/run1"
    assert sorted(path.name for path in first_dir.iterdir()) == ["parcels.zip", "task-meta.json"]

    second_params = _base_params(
        data_dir,
        ["inputs/parcels.geojson"],
        output_dir="outputs/vector/run2",
        minZoom=0,
        maxZoom=3,
        outputPackage="zip",
    )
    _, second_ctx, _ = _run_handler(gdal_settings, params=second_params, job_id=2)
    second_dir = data_dir / "outputs/vector/run2"
    assert (first_dir / "parcels.zip").read_bytes() == (second_dir / "parcels.zip").read_bytes()

    with zipfile.ZipFile(first_dir / "parcels.zip") as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        assert names == sorted(names)
        assert all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in infos)
        assert all(not info.is_dir() for info in infos)
        assert names == [
            "0/0/0.pbf",
            "1/1/0.pbf",
            "2/3/1.pbf",
            "3/6/3.pbf",
            "metadata.json",
        ]
        metadata = json.loads(archive.read("metadata.json").decode("utf-8"))
        assert metadata["scheme"] == "xyz" and metadata["format"] == "pbf"
        assert metadata["tileCount"] == 4
        assert metadata["minzoom"] == 0 and metadata["maxzoom"] == 3
        assert metadata["tileCompression"] == "none"
        assert archive.read("3/6/3.pbf")[:2] != b"\x1f\x8b"

    result = first_ctx.result_json
    assert result["summary"]["outputPackage"] == "zip"
    assert result["summary"]["primaryFile"] == "parcels.zip"
    assert result["summary"]["tileCount"] == 4
    assert result["summary"]["tileCompression"] == "none"
    assert [item["path"] for item in result["files"]] == ["parcels.zip"]
    assert second_ctx.result_json["summary"]["tileCount"] == 4


def test_simplify_true_reduces_tiles_versus_false(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "dense.geojson", _dense_polygon_feature_collection())

    sizes: dict[bool, int] = {}
    for index, simplify in enumerate((True, False), start=1):
        params = _base_params(
            data_dir,
            ["inputs/dense.geojson"],
            output_dir=f"outputs/vector/dense_{index}",
            minZoom=8,
            maxZoom=10,
            outputPackage="directory",
            simplify=simplify,
        )
        _, ctx, _ = _run_handler(gdal_settings, params=params, job_id=index)
        output_dir = data_dir / f"outputs/vector/dense_{index}"
        sizes[simplify] = sum(path.stat().st_size for path in output_dir.rglob("*.pbf"))
        summary = ctx.result_json["summary"]
        assert summary["simplify"] is simplify
        assert summary["simplificationFactor"] == (SIMPLIFICATION_FACTOR if simplify else 0.0)
        assert summary["tileCount"] > 0
    assert sizes[False] > 0
    assert sizes[True] < sizes[False], (
        f"simplify=true 的瓦片总字节数应更小: true={sizes[True]}, false={sizes[False]}"
    )


def test_single_zoom_and_zero_zoom_packages(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "parcels.geojson", _polygon_feature_collection())

    # minZoom == maxZoom == 2：只生成 z=2
    params = _base_params(
        data_dir,
        ["inputs/parcels.geojson"],
        output_dir="outputs/vector/z2",
        minZoom=2,
        maxZoom=2,
        outputPackage="directory",
    )
    _, z2_ctx, _ = _run_handler(gdal_settings, params=params)
    z2_out = data_dir / "outputs/vector/z2"
    z2_summary = z2_ctx.result_json["summary"]
    assert z2_summary["minZoom"] == 2 and z2_summary["maxZoom"] == 2
    assert set(z2_summary["tilesPerZoom"]) == {"2"}
    assert all(path.startswith("2/") for path in _tile_relative_paths(z2_out))
    z2_metadata = json.loads((z2_out / "metadata.json").read_text(encoding="utf-8"))
    assert z2_metadata["minzoom"] == 2 and z2_metadata["maxzoom"] == 2
    assert z2_metadata["tileCount"] == z2_summary["tileCount"]

    # maxZoom == 0：仅世界瓦片 0/0/0
    zero_params = _base_params(
        data_dir,
        ["inputs/parcels.geojson"],
        output_dir="outputs/vector/z0",
        minZoom=0,
        maxZoom=0,
        outputPackage="mbtiles",
    )
    _, z0_ctx, _ = _run_handler(gdal_settings, params=zero_params, job_id=2)
    z0_out = data_dir / "outputs/vector/z0"
    z0_summary = z0_ctx.result_json["summary"]
    assert z0_summary["tileCount"] == 1
    assert z0_summary["tilesPerZoom"] == {"0": 1}
    z0_tiles = _mbtiles_tiles(z0_out / "parcels.mbtiles")
    assert [(z, x, y) for z, x, y, _ in z0_tiles] == [(0, 0, 0)]
    assert z0_ctx.result_json["srid"] == 4326


def test_multi_file_directory_merges_into_single_layer_and_ignores_hidden(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    mixed = inputs / "mixed"
    write_geojson(
        mixed / "a.geojson",
        {
            "type": "FeatureCollection",
            "name": "layer_a",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"alpha": "a1"},
                    "geometry": {"type": "Point", "coordinates": [116.2, 39.7]},
                },
                {
                    "type": "Feature",
                    "properties": {"alpha": "a2"},
                    "geometry": None,
                },
            ],
        },
    )
    write_geojson(
        mixed / "sub" / "b.geojson",
        {
            "type": "FeatureCollection",
            "name": "layer_b",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"beta": 7},
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[116.1, 39.6], [116.4, 39.9]],
                    },
                },
                {
                    "type": "Feature",
                    "properties": {"beta": 8},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [116.0, 39.5],
                                [116.2, 39.5],
                                [116.2, 39.7],
                                [116.0, 39.5],
                            ]
                        ],
                    },
                },
            ],
        },
    )
    write_geojson(mixed / ".hidden.geojson", _polygon_feature_collection())
    write_geojson(mixed / "__MACOSX" / "ghost.geojson", _polygon_feature_collection())
    (mixed / "notes.txt").write_text("ignored", encoding="utf-8")

    params = _base_params(
        data_dir,
        ["inputs/mixed"],
        minZoom=0,
        maxZoom=2,
        outputPackage="directory",
    )
    _, ctx, _ = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    output_dir = data_dir / "outputs/vector/run1"
    metadata = json.loads((output_dir / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["name"] == "mixed"
    layers = json.loads(metadata["json"])["vector_layers"]
    assert [layer["id"] for layer in layers] == ["mixed"]
    assert set(layers[0]["fields"]) == {"alpha", "beta"}
    tilestats = json.loads(metadata["json"])["tilestats"]["layers"]
    assert [item["layer"] for item in tilestats] == ["mixed"]
    assert tilestats[0]["count"] == 3
    summary = result["summary"]
    assert summary["layerName"] == "mixed"
    assert summary["featureCount"] == 3
    assert summary["skippedNullGeometry"] == 1
    assert summary["sourceFileCount"] == 2
    assert summary["inputFormat"] == ["geojson"]
    assert any("空几何" in item for item in result["warnings"])
    assert result["bbox"] == pytest.approx([116.0, 39.5, 116.4, 39.9], abs=1e-6)


def test_zip_input_shapefile_sidecars_and_wrong_crs(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    geojson = write_geojson(inputs / "src.geojson", SAMPLE_GEOJSON_4326)
    create_shapefile_zip(gdal_bin_dir, geojson, inputs / "cities.zip")

    params = _base_params(
        data_dir,
        ["inputs/cities.zip"],
        minZoom=0,
        maxZoom=2,
        outputPackage="mbtiles",
    )
    _, ctx, _ = _run_handler(gdal_settings, params=params)
    summary = ctx.result_json["summary"]
    output_dir = data_dir / "outputs/vector/run1"
    assert (output_dir / "cities.mbtiles").is_file()
    assert summary["layerName"] == "cities"
    assert summary["featureCount"] == 2
    assert summary["inputFormat"] == ["shapefile"]
    assert ctx.result_json["bbox"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=1e-6)
    tiles = _mbtiles_tiles(output_dir / "cities.mbtiles")
    assert (0, 0, 0) in {(z, x, y) for z, x, y, _ in tiles}
    # 经度 116/117、纬度 39/40 的点在 z=2 时位于 x=3，XYZ y=1（TMS 行号应为 2）
    assert (2, 3, 1) in {(z, x, y) for z, x, y, _ in tiles}
    assert (2, 3, 2) not in {(z, x, y) for z, x, y, _ in tiles}


def test_reprojects_3857_input_before_tiling(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "cities3857.geojson", SAMPLE_GEOJSON_3857)
    params = _base_params(
        data_dir,
        ["inputs/cities3857.geojson"],
        minZoom=0,
        maxZoom=3,
        outputPackage="directory",
    )
    _, ctx, _ = _run_handler(gdal_settings, params=params)
    result = ctx.result_json
    # SAMPLE_GEOJSON_3857 对应 WGS84 的 (100,30) 与 (105,35)
    assert result["bbox"] == pytest.approx([100.0, 30.0, 105.0, 35.0], abs=1e-2)
    assert result["summary"]["featureCount"] == 2
    assert result["summary"]["layerName"] == "cities"
    assert _tile_relative_paths(data_dir / "outputs/vector/run1")


def test_missing_crs_shapefile_is_assumed_4326_with_warning(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    geojson = write_geojson(inputs / "src.geojson", SAMPLE_GEOJSON_4326)
    shapefile = inputs / "cities.shp"
    run_gdal_tool(gdal_bin_dir, ["ogr2ogr", "-f", "ESRI Shapefile", str(shapefile), str(geojson)])
    prj = shapefile.with_suffix(".prj")
    if prj.exists():
        prj.unlink()
    assert not prj.exists()

    recording = _RecordingRunner(GdalRunner(settings=gdal_settings))
    params = _base_params(
        data_dir,
        ["inputs/cities.shp"],
        minZoom=0,
        maxZoom=2,
        outputPackage="directory",
    )
    _, ctx, _ = _run_handler(gdal_settings, params=params, runner=recording)
    result = ctx.result_json
    assert any("缺少坐标系" in item and "EPSG:4326" in item for item in result["warnings"])
    assert result["bbox"] == pytest.approx([116.0, 39.0, 117.0, 40.0], abs=1e-6)
    part_commands = [
        call for call in recording.calls if call[:3] == ["ogr2ogr", "-f", "GeoJSONSeq"]
    ]
    assert len(part_commands) == 1
    command = part_commands[0]
    assert command[command.index("-s_srs") + 1] == "EPSG:4326"
    assert command[command.index("-t_srs") + 1] == "EPSG:4326"
    mvt_commands = [call for call in recording.calls if call[:3] == ["ogr2ogr", "-f", "MVT"]]
    assert len(mvt_commands) == 1
    assert "SIMPLIFICATION=1.0" in mvt_commands[0]


def test_multi_layer_gpkg_merges_all_layers_into_one_mvt_layer(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    first = write_geojson(
        inputs / "first.geojson",
        {
            "type": "FeatureCollection",
            "name": "parcels",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"code": "P1"},
                    "geometry": {"type": "Point", "coordinates": [116.1, 39.6]},
                }
            ],
        },
    )
    second = write_geojson(
        inputs / "second.geojson",
        {
            "type": "FeatureCollection",
            "name": "zones",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"zone": 3},
                    "geometry": {"type": "Point", "coordinates": [116.3, 39.8]},
                },
                {
                    "type": "Feature",
                    "properties": {"zone": 4},
                    "geometry": {"type": "Point", "coordinates": [116.4, 39.9]},
                },
            ],
        },
    )
    gpkg = inputs / "multi.gpkg"
    run_gdal_tool(gdal_bin_dir, ["ogr2ogr", "-f", "GPKG", str(gpkg), str(first), "-nln", "parcels"])
    run_gdal_tool(
        gdal_bin_dir, ["ogr2ogr", "-f", "GPKG", "-update", str(gpkg), str(second), "-nln", "zones"]
    )
    recording = _RecordingRunner(GdalRunner(settings=gdal_settings))
    params = _base_params(
        data_dir,
        ["inputs/multi.gpkg"],
        minZoom=0,
        maxZoom=2,
        outputPackage="directory",
    )
    _, ctx, _ = _run_handler(gdal_settings, params=params, runner=recording)
    result = ctx.result_json
    metadata = json.loads(
        (data_dir / "outputs/vector/run1" / "metadata.json").read_text(encoding="utf-8")
    )
    layers = json.loads(metadata["json"])["vector_layers"]
    assert [layer["id"] for layer in layers] == ["multi"]
    assert set(layers[0]["fields"]) == {"code", "zone"}
    tilestats = json.loads(metadata["json"])["tilestats"]["layers"]
    assert [item["layer"] for item in tilestats] == ["multi"]
    assert tilestats[0]["count"] == 3
    assert result["summary"]["featureCount"] == 3
    assert result["summary"]["layerName"] == "multi"
    part_commands = [
        call for call in recording.calls if call[:3] == ["ogr2ogr", "-f", "GeoJSONSeq"]
    ]
    assert len(part_commands) == 2
    sqls = [call[call.index("-sql") + 1] for call in part_commands]
    assert sqls == ['SELECT * FROM "parcels"', 'SELECT * FROM "zones"']
    assert result["bbox"] == pytest.approx([116.1, 39.6, 116.4, 39.9], abs=1e-6)


# ----------------------------------------------------------------------
# 校验、安全与收尾
# ----------------------------------------------------------------------
def test_invalid_params_fail_before_any_gdal_call(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "parcels.geojson", _polygon_feature_collection())
    exploding = _ExplodingRunner()
    for tool_params in (
        {"minZoom": 5, "maxZoom": 4},
        {"minZoom": 21},
        {"maxZoom": -1},
        {"outputPackage": "pmtiles"},
        {"simplify": "maybe"},
    ):
        params = _base_params(data_dir, ["inputs/parcels.geojson"], **tool_params)
        ctx, _ = _make_ctx(settings, params=params, runner=exploding)
        with pytest.raises(HandlerError):
            ToolboxVectorTilesHandler().run(ctx)
    assert exploding.calls == []


def test_input_path_traversal_is_rejected_before_gdal(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    data_dir, _ = _workspace(tmp_path)
    outside = tmp_path / "outside.geojson"
    write_geojson(outside, _polygon_feature_collection())
    exploding = _ExplodingRunner()
    params = _base_params(data_dir, ["../outside.geojson"], minZoom=0, maxZoom=1)
    ctx, _ = _make_ctx(settings, params=params, runner=exploding)
    with pytest.raises(HandlerError) as excinfo:
        ToolboxVectorTilesHandler().run(ctx)
    assert "inputPaths" in str(excinfo.value) or "上级跳转" in str(excinfo.value)
    assert exploding.calls == []


def test_multiple_input_items_are_rejected(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "a.geojson", _polygon_feature_collection())
    write_geojson(inputs / "b.geojson", _polygon_feature_collection())
    params = _base_params(data_dir, ["inputs/a.geojson", "inputs/b.geojson"], minZoom=0, maxZoom=1)
    ctx, _ = _make_ctx(settings, params=params, runner=_ExplodingRunner())
    with pytest.raises(HandlerError, match="仅支持单个输入项"):
        ToolboxVectorTilesHandler().run(ctx)


def test_empty_directory_and_empty_geometry_inputs_raise(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    data_dir, inputs = _workspace(tmp_path)
    (inputs / "empty").mkdir()
    (inputs / "empty" / "notes.txt").write_text("no vector here", encoding="utf-8")
    params = _base_params(data_dir, ["inputs/empty"], minZoom=0, maxZoom=1)
    ctx, _ = _make_ctx(gdal_settings, params=params)
    with pytest.raises(HandlerError, match="未找到可切片的矢量文件"):
        ToolboxVectorTilesHandler().run(ctx)

    _require_mvt(gdal_bin_dir)
    write_geojson(
        inputs / "nulls.geojson",
        {
            "type": "FeatureCollection",
            "name": "nulls",
            "features": [
                {"type": "Feature", "properties": {"name": "x"}, "geometry": None},
                {"type": "Feature", "properties": {"name": "y"}, "geometry": None},
            ],
        },
    )
    params = _base_params(data_dir, ["inputs/nulls.geojson"], minZoom=0, maxZoom=1)
    ctx, _ = _make_ctx(gdal_settings, params=params)
    with pytest.raises(HandlerError, match="没有可切片的几何要素"):
        ToolboxVectorTilesHandler().run(ctx)


def test_canceled_job_raises_task_canceled(tmp_path: Path, gdal_settings: Any) -> None:
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "parcels.geojson", _polygon_feature_collection())
    params = _base_params(data_dir, ["inputs/parcels.geojson"], minZoom=0, maxZoom=1)
    cancel = threading.Event()
    cancel.set()
    ctx, _ = _make_ctx(gdal_settings, params=params, cancel_event=cancel)
    with pytest.raises(TaskCanceledError):
        ToolboxVectorTilesHandler().run(ctx)


def test_cancel_during_gdal_call_propagates_task_canceled(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "parcels.geojson", _polygon_feature_collection())
    cancel = threading.Event()
    runner = _CancelingRunner(GdalRunner(settings=gdal_settings, cancel_event=cancel), cancel)
    params = _base_params(data_dir, ["inputs/parcels.geojson"], minZoom=0, maxZoom=1)
    ctx, _ = _make_ctx(gdal_settings, params=params, runner=runner, cancel_event=cancel)
    with pytest.raises(TaskCanceledError):
        ToolboxVectorTilesHandler().run(ctx)


def test_register_as_dataset_uploads_zip_and_marks_ready(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    _require_mvt(gdal_bin_dir)
    data_dir, inputs = _workspace(tmp_path)
    write_geojson(inputs / "parcels.geojson", _polygon_feature_collection())
    repo = InMemoryRepository()
    repo.add_dataset(2, category="vector", status="processing")
    storage = FakeStorage()
    params = _base_params(
        data_dir,
        ["inputs/parcels.geojson"],
        minZoom=0,
        maxZoom=2,
        outputPackage="zip",
        registerAsDataset=True,
        targetDatasetId=2,
    )
    update, ctx, progress = _run_handler(gdal_settings, params=params, repo=repo, storage=storage)
    output_dir = data_dir / "outputs/vector/run1"
    result = ctx.result_json
    assert update.status == "ready"
    assert update.artifact_key == "toolbox/2/parcels.zip"
    assert update.srid == 4326
    assert update.bbox == pytest.approx((116.0, 39.5, 117.0, 40.0), abs=1e-6)
    assert update.meta_json is not None
    assert update.meta_json["toolboxTool"] == _JOB_TYPE
    assert update.meta_json["artifactKey"] == "toolbox/2/parcels.zip"
    assert update.meta_json["summary"]["outputPackage"] == "zip"
    assert result["registered"] is True and result["datasetId"] == 2
    assert result["artifactKey"] == "toolbox/2/parcels.zip"
    assert storage.directory_upload_calls
    call = storage.directory_upload_calls[0]
    assert call["prefix"] == "toolbox/2"
    assert call["keys"] == ["toolbox/2/parcels.zip"]
    assert (output_dir / "parcels.zip").is_file()
    assert (output_dir / "task-meta.json").is_file()
    assert max(progress) == 99


def test_sources_are_discovered_deterministically(gdal_bin_dir: Path, tmp_path: Path) -> None:
    _require_mvt(gdal_bin_dir)
    root = tmp_path / "inputs"
    (root / "sub").mkdir(parents=True)
    write_geojson(root / "b.geojson", _polygon_feature_collection())
    write_geojson(root / "a.geojson", _polygon_feature_collection())
    write_geojson(root / ".hidden.geojson", _polygon_feature_collection())
    write_geojson(root / "__MACOSX" / "ghost.geojson", _polygon_feature_collection())
    write_geojson(root / "sub" / "c.json", _polygon_feature_collection())
    found = find_toolbox_files([root], [".shp", ".gpkg", ".geojson", ".json"])
    assert [path.relative_to(root).as_posix() for path in found] == [
        "a.geojson",
        "b.geojson",
        "sub/c.json",
    ]
