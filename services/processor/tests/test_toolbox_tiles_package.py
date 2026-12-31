"""``toolbox_tiles_package`` 单元与集成测试。

覆盖：参数校验；瓦片坐标/bbox；散列目录扫描与错误；XYZ↔TMS 归一化、多输入覆盖与
缩放过滤；PNG/JPG/WEBP 魔数与 Pillow 格式转换；目录/ZIP/MBTiles 输出与互转；MBTiles
metadata/scheme 语义（默认 xyz 写入并在 metadata 标注，读取时可被 scheme 覆盖）；
确定性 ZIP；配额；handler 端到端（task-meta/result_json/bbox/srid）与错误信息。
"""

from __future__ import annotations

import io
import json
import sqlite3
import struct
import sys
import threading
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers.base import GdalRunner, HandlerError, JobContext
from gis_processor.handlers.toolbox_tiles_common import detect_image_format
from gis_processor.handlers.toolbox_tiles_package import ToolboxTilesPackageHandler
from gis_processor.handlers.toolbox_tiles_package_core import (
    MBTILES_FILE,
    METADATA_JSON,
    ZIP_FILE,
    build_package,
    collect_tiles,
    convert_tile_bytes,
    inspect_mbtiles,
    iter_mbtiles_tiles,
    parse_package_params,
    scan_directory_tiles,
    tile_wgs84_bounds,
    validate_tile_coords,
)
from gis_processor.models import Job

# ---------------------------------------------------------------------------
# 测试工具
# ---------------------------------------------------------------------------


def _png(
    width: int = 2, height: int = 2, color: tuple[int, int, int, int] = (200, 40, 40, 255)
) -> bytes:
    """纯 zlib 生成的最小合法 RGBA PNG（不依赖 Pillow）。"""

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + bytes(color) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


PNG_RED = _png(color=(200, 40, 40, 255))
PNG_GREEN = _png(color=(40, 200, 40, 255))
PNG_BLUE = _png(color=(40, 40, 200, 255))

_META_DDL = "CREATE TABLE metadata (name TEXT, value TEXT)"
_TILES_DDL = (
    "CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB)"
)
_INSERT_TILE_SQL = (
    "INSERT INTO tiles (zoom_level, tile_column, tile_row, tile_data) VALUES (?, ?, ?, ?)"
)


@pytest.fixture
def pil() -> Any:
    """Pillow Image 模块；未安装时跳过依赖它的用例。"""

    pytest.importorskip("PIL")
    from PIL import Image

    return Image


def _encode(
    Image: Any,
    fmt: str,
    color: tuple[int, ...] = (200, 40, 40, 255),
    *,
    mode: str = "RGBA",
    size: tuple[int, int] = (4, 4),
) -> bytes:
    buffer = io.BytesIO()
    Image.new(mode, size, color).save(buffer, format=fmt)
    return buffer.getvalue()


def _write_tree(root: Path, files: dict[str, bytes | str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
    return root


def _zip_file(path: Path, members: dict[str, bytes | str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return path


def _zip_members(zip_path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(zip_path, "r") as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _make_ctx(
    settings: Any,
    *,
    params: dict[str, Any],
    job_id: int = 1,
) -> tuple[JobContext, list[int]]:
    repo = InMemoryRepository()
    storage = FakeStorage()
    event = threading.Event()
    job = Job(
        id=job_id,
        dataset_id=None,
        job_type="toolbox_tiles_package",
        queue="heavy",
        params_json=dict(params),
        task_name="tiles-package-test",
        output_dir=params.get("outputDir"),
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=None,
        settings=settings,
        repository=repo,
        storage=storage,
        runner=GdalRunner(settings=settings, cancel_event=event),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress.append,
    )
    return ctx, progress


def _params(
    data_dir: Path,
    input_paths: list[str],
    output_rel: str = "outputs/tiles/pkg_1",
    **tool: Any,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "dataDir": str(data_dir),
        "outputDir": output_rel,
        "inputMode": "workspace",
        "inputPaths": list(input_paths),
        "registerAsDataset": False,
    }
    params.update(tool)
    return params


def _run_handler(
    tmp_path: Path,
    data_dir: Path,
    input_paths: list[str],
    *,
    output_rel: str = "outputs/tiles/pkg_1",
    job_id: int = 1,
    settings: Any | None = None,
    **tool: Any,
) -> tuple[JobContext, list[int], Path]:
    settings = settings or make_settings(tmp_path)
    ctx, progress = _make_ctx(
        settings,
        params=_params(data_dir, input_paths, output_rel, **tool),
        job_id=job_id,
    )
    ToolboxTilesPackageHandler().run(ctx)
    return ctx, progress, data_dir / output_rel


# ===========================================================================
# 1. 参数 / 坐标 / 扫描
# ===========================================================================


def test_parse_package_params_defaults_and_validation() -> None:
    options = parse_package_params({})
    assert options.output_format == "mbtiles"
    assert options.tile_scheme == "xyz"
    assert options.image_format == "keep"
    assert options.min_zoom is None and options.max_zoom is None
    assert options.input_scheme is None

    custom = parse_package_params(
        {
            "outputFormat": "ZIP",
            "tileScheme": "TMS",
            "imageFormat": "jpeg",
            "minZoom": 2,
            "maxZoom": 4,
            "sourceScheme": "tms",
        }
    )
    assert custom.output_format == "zip"
    assert custom.tile_scheme == "tms"
    assert custom.image_format == "jpg"
    assert custom.min_zoom == 2 and custom.max_zoom == 4
    assert custom.input_scheme == "tms"
    assert parse_package_params({"inputScheme": "xyz", "sourceScheme": "tms"}).input_scheme == "xyz"

    # snake_case 别名、数值/整数字符串与空白值容错。
    alias = parse_package_params(
        {
            "output_format": "zip",
            "tile_scheme": "tms",
            "image_format": "webp",
            "min_zoom": "2",
            "max_zoom": 4.0,
            "input_scheme": "xyz",
        }
    )
    assert alias == parse_package_params(
        {
            "outputFormat": "zip",
            "tileScheme": "tms",
            "imageFormat": "webp",
            "minZoom": 2,
            "maxZoom": 4,
            "inputScheme": "xyz",
        }
    )
    blank = parse_package_params(
        {"outputFormat": " ", "tileScheme": "", "imageFormat": None, "minZoom": " "}
    )
    assert blank.output_format == "mbtiles" and blank.tile_scheme == "xyz"
    assert blank.image_format == "keep" and blank.min_zoom is None

    for raw, fragment in [
        ({"outputFormat": "mvt"}, "outputFormat 仅支持"),
        ({"tileScheme": "wmts"}, "tileScheme 仅支持"),
        ({"imageFormat": "gif"}, "imageFormat 仅支持"),
        ({"imageFormat": 1}, "imageFormat 仅支持"),
        ({"inputScheme": "google"}, "inputScheme 仅支持"),
        ({"minZoom": -1}, "minZoom 必须在"),
        ({"minZoom": 23}, "minZoom 必须在"),
        ({"maxZoom": "abc"}, "maxZoom 必须是"),
        ({"maxZoom": 2.5}, "maxZoom 必须是"),
        ({"maxZoom": True}, "maxZoom 必须是"),
        ({"minZoom": 5, "maxZoom": 4}, "minZoom=5 不能大于 maxZoom=4"),
    ]:
        with pytest.raises(HandlerError, match=fragment):
            parse_package_params(raw)


def test_validate_tile_coords_and_wgs84_bounds() -> None:
    assert validate_tile_coords(0, 0, 0, source="s") == (0, 0, 0)
    assert validate_tile_coords(2, 3, 3, source="s") == (2, 3, 3)
    for bad in [(23, 0, 0), (1, 2, 0), (1, 0, 2), (-1, 0, 0), (1, "1", 0), (True, 0, 0)]:
        with pytest.raises(HandlerError):
            validate_tile_coords(*bad, source="bad")

    world = tile_wgs84_bounds(0, 0, 0)
    assert world == pytest.approx((-180.0, -85.0511287798066, 180.0, 85.0511287798066))
    # z=2, x=1, y=1：经度 [-90, 0]，纬度 [0, 66.51326044311186]。
    tile = tile_wgs84_bounds(2, 1, 1)
    assert tile[0] == pytest.approx(-90.0)
    assert tile[2] == pytest.approx(0.0)
    assert tile[1] == pytest.approx(0.0)
    assert tile[3] == pytest.approx(66.51326044311186)
    assert tile_wgs84_bounds(2, 1, 2)[1] == pytest.approx(-66.51326044311186)


def test_scan_directory_tiles_layouts_and_metadata(tmp_path: Path) -> None:
    root = _write_tree(
        tmp_path / "pkg",
        {
            "tiles/2/1/1.png": PNG_RED,
            "tiles/2/1/2.jpeg": PNG_GREEN,
            "tiles/README.txt": "readme",
            "tiles/.hidden/2/1/3.png": PNG_BLUE,
            "tiles/__MACOSX/tiles/2/1/4.png": PNG_BLUE,
            METADATA_JSON: json.dumps({"scheme": "tms", "name": "x"}),
        },
    )
    scan = scan_directory_tiles(root)
    assert scan.tile_root == (root / "tiles").resolve()
    assert scan.declared_scheme == "tms"
    assert [(tile.z, tile.x, tile.y, tile.ext) for tile in scan.tiles] == [
        (2, 1, 1, "png"),
        (2, 1, 2, "jpg"),
    ]
    assert scan.ignored_files >= 1

    # 根目录包裹的单层目录：metadata 位于上层。
    wrapped = _write_tree(
        tmp_path / "wrapped",
        {
            "bundle/2/1/1.png": PNG_RED,
            METADATA_JSON: json.dumps({"tileScheme": "tms"}),
        },
    )
    scan_wrapped = scan_directory_tiles(wrapped)
    assert scan_wrapped.declared_scheme == "tms"
    assert len(scan_wrapped.tiles) == 1

    # 多个瓦片根目录 → 歧义报错。
    multi_root = _write_tree(
        tmp_path / "multi_root",
        {"a/2/1/1.png": PNG_RED, "b/2/1/2.png": PNG_GREEN},
    )
    with pytest.raises(HandlerError, match="多个瓦片根目录"):
        scan_directory_tiles(multi_root)

    # 不支持的扩展名。
    bad_ext = _write_tree(tmp_path / "bad_ext", {"2/1/1.gif": b"GIF89a"})
    with pytest.raises(HandlerError, match=r"不支持的瓦片图片格式 \.gif"):
        scan_directory_tiles(bad_ext)

    # 坐标越界（z=1 时 x 最大为 1）。
    bad_coord = _write_tree(tmp_path / "bad_coord", {"1/2/0.png": PNG_RED})
    with pytest.raises(HandlerError, match="行列号越界"):
        scan_directory_tiles(bad_coord)

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(HandlerError, match="未在输入目录中找到"):
        scan_directory_tiles(empty)

    # metadata.json 的 scheme 非法 → 明确报错。
    bad_meta = _write_tree(
        tmp_path / "bad_meta",
        {"2/1/1.png": PNG_RED, METADATA_JSON: json.dumps({"scheme": "wmts"})},
    )
    with pytest.raises(HandlerError, match="scheme 仅支持 xyz / tms"):
        scan_directory_tiles(bad_meta)


# ===========================================================================
# 2. 图片转换
# ===========================================================================


def test_convert_tile_bytes_same_format_noop_and_errors(pil: Any) -> None:
    assert convert_tile_bytes(PNG_RED, "png", "png") == PNG_RED
    with pytest.raises(HandlerError, match="不支持的图片目标格式"):
        convert_tile_bytes(PNG_RED, "png", "gif")
    with pytest.raises(HandlerError, match="解码/转换失败"):
        convert_tile_bytes(b"not-an-image", "png", "webp", source="2/1/1.png")
    with pytest.raises(HandlerError, match=r"2/1/1\.png"):
        convert_tile_bytes(b"\x89PNG\r\n\x1a\ngarbage", "png", "jpg", source="2/1/1.png")


def test_convert_tile_bytes_png_jpg_webp_roundtrip(pil: Any) -> None:
    from PIL import Image

    jpg = convert_tile_bytes(PNG_RED, "png", "jpg")
    assert detect_image_format(jpg) == "jpg"
    with Image.open(io.BytesIO(jpg)) as image:
        assert image.format == "JPEG" and image.mode == "RGB" and image.size == (2, 2)

    webp = convert_tile_bytes(PNG_RED, "png", "webp")
    assert detect_image_format(webp) == "webp"
    with Image.open(io.BytesIO(webp)) as image:
        assert image.format == "WEBP" and image.size == (2, 2)

    png = convert_tile_bytes(jpg, "jpg", "png")
    assert detect_image_format(png) == "png"
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == "PNG" and image.mode == "RGB"

    # 半透明 PNG 转 jpg：alpha 合成到白色背景。
    transparent = _png(color=(0, 0, 0, 0))
    flattened = convert_tile_bytes(transparent, "png", "jpg")
    with Image.open(io.BytesIO(flattened)) as image:
        pixel = image.convert("RGB").getpixel((0, 0))
    assert all(channel >= 250 for channel in pixel)

    # 源 jpg → webp。
    source_jpg = _encode(Image, "JPEG", (10, 120, 220), mode="RGB")
    result_webp = convert_tile_bytes(source_jpg, "jpg", "webp")
    assert detect_image_format(result_webp) == "webp"


def test_convert_tile_bytes_requires_pillow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "PIL", None)
    with pytest.raises(HandlerError, match="Pillow"):
        convert_tile_bytes(PNG_RED, "png", "webp")


# ===========================================================================
# 3. 合并收集（scheme 翻转、覆盖、过滤、校验）
# ===========================================================================


def test_collect_tiles_flips_tms_merges_override_and_filters(tmp_path: Path) -> None:
    dir_xyz = _write_tree(tmp_path / "xyz", {"2/1/1.png": PNG_RED})
    # TMS 输入：文件 y=2 对应 XYZ y=1（2^2-1-2=1），与上者的 (2,1,1) 冲突并由后者覆盖。
    dir_tms = _write_tree(
        tmp_path / "tms",
        {"2/1/2.png": PNG_GREEN, METADATA_JSON: json.dumps({"scheme": "tms"})},
    )
    options = parse_package_params({"outputFormat": "directory"})
    staging = tmp_path / "stage_1"
    result = collect_tiles([dir_xyz, dir_tms], options, staging_dir=staging)
    assert [(tile.z, tile.x, tile.y, tile.ext) for tile in result.tiles] == [(2, 1, 1, "png")]
    assert result.tiles[0].path.read_bytes() == PNG_GREEN
    assert result.tiles[0].path == staging / "2" / "1" / "1.png"
    assert result.override_count == 1
    assert result.duplicate_samples == ["2/1/1"]
    assert result.input_tile_count == 2 and result.filtered_count == 0
    assert any("1 个重复瓦片" in item and "后者覆盖前者" in item for item in result.warnings)
    assert [
        (item.kind, item.declaredScheme, item.appliedScheme, item.tileCount, item.keptCount)
        for item in result.inputs
    ] == [
        ("directory", None, "xyz", 1, 1),
        ("directory", "tms", "tms", 1, 1),
    ]

    # inputScheme 显式覆盖：xyz 目录按 tms 解释 → y=1 翻转为 y=2。
    override = collect_tiles(
        [dir_xyz],
        parse_package_params({"outputFormat": "directory", "inputScheme": "tms"}),
        staging_dir=tmp_path / "stage_2",
    )
    assert [(tile.z, tile.x, tile.y) for tile in override.tiles] == [(2, 1, 2)]
    assert override.inputs[0].appliedScheme == "tms"
    assert override.inputs[0].declaredScheme is None

    # 缩放过滤。
    mixed = _write_tree(
        tmp_path / "mixed",
        {"1/0/0.png": PNG_RED, "2/1/1.png": PNG_RED, "3/1/1.png": PNG_BLUE},
    )
    filtered = collect_tiles(
        [mixed],
        parse_package_params({"outputFormat": "zip", "minZoom": 2, "maxZoom": 2}),
        staging_dir=tmp_path / "stage_3",
    )
    assert [(tile.z, tile.x, tile.y) for tile in filtered.tiles] == [(2, 1, 1)]
    assert filtered.input_tile_count == 3 and filtered.filtered_count == 2
    assert filtered.inputs[0].tileCount == 3 and filtered.inputs[0].keptCount == 1


def test_collect_tiles_validation_errors(tmp_path: Path) -> None:
    options = parse_package_params({"outputFormat": "directory"})

    with pytest.raises(HandlerError, match="瓦片图片内容无法识别"):
        collect_tiles(
            [_write_tree(tmp_path / "bad_magic", {"2/1/1.png": b"not-an-image"})],
            options,
            staging_dir=tmp_path / "s1",
        )
    with pytest.raises(HandlerError, match="扩展名与实际图片格式不一致"):
        collect_tiles(
            [_write_tree(tmp_path / "mismatch", {"2/1/1.jpg": PNG_RED})],
            options,
            staging_dir=tmp_path / "s2",
        )
    with pytest.raises(HandlerError, match="瓦片文件为空"):
        collect_tiles(
            [_write_tree(tmp_path / "empty_tile", {"2/1/1.png": b""})],
            options,
            staging_dir=tmp_path / "s3",
        )
    with pytest.raises(HandlerError, match="没有可打包的瓦片"):
        collect_tiles(
            [_write_tree(tmp_path / "z1", {"1/0/0.png": PNG_RED})],
            parse_package_params({"minZoom": 3}),
            staging_dir=tmp_path / "s4",
        )
    with pytest.raises(HandlerError, match="没有可读取的瓦片输入"):
        collect_tiles([], options, staging_dir=tmp_path / "s5")
    other = tmp_path / "note.txt"
    other.write_text("hello", encoding="utf-8")
    with pytest.raises(HandlerError, match="不支持的瓦片输入"):
        collect_tiles([other], options, staging_dir=tmp_path / "s6")


# ===========================================================================
# 4. 目录 / ZIP 输出与确定性
# ===========================================================================


def test_build_directory_zip_deterministic_and_tms(tmp_path: Path) -> None:
    source = _write_tree(tmp_path / "src", {"2/1/1.png": PNG_RED, "2/1/2.png": PNG_GREEN})
    options = parse_package_params({"outputFormat": "directory", "tileScheme": "xyz"})
    collected = collect_tiles([source], options, staging_dir=tmp_path / "stage")

    out_dir = tmp_path / "out_dir"
    result = build_package(collected.tiles, options, out_dir, scratch_dir=tmp_path / "scratch_a")
    assert result.output_format == "directory"
    assert result.primary_file is None
    assert result.tile_count == 2
    assert result.tiles_per_zoom == {"2": 2}
    assert result.formats == ["png"]
    assert (result.min_zoom, result.max_zoom) == (2, 2)
    assert result.bounds == pytest.approx((-90.0, -66.51326044311186, 0.0, 66.51326044311186))
    assert result.tile_scheme == "xyz" and result.image_format == "keep"
    assert result.file_count == 3 and result.content_file_count == 3
    assert result.total_bytes == sum(p.stat().st_size for p in out_dir.rglob("*") if p.is_file())
    assert result.warnings == []
    assert (out_dir / "2" / "1" / "1.png").read_bytes() == PNG_RED
    assert (out_dir / "2" / "1" / "2.png").read_bytes() == PNG_GREEN
    metadata = json.loads((out_dir / METADATA_JSON).read_text(encoding="utf-8"))
    assert metadata["scheme"] == "xyz" and metadata["tileScheme"] == "xyz"
    assert metadata["tileCount"] == 2
    assert metadata["tilesPerZoom"] == {"2": 2}
    assert metadata["bounds"] == pytest.approx(list(result.bounds))
    assert metadata["bbox"] == pytest.approx(list(result.bounds))
    assert metadata["minZoom"] == 2 and metadata["maxZoom"] == 2
    assert metadata["format"] == "png" and metadata["formats"] == ["png"]
    assert metadata["name"] == "tiles" and metadata["type"] == "baselayer"
    assert metadata["generator"] == "toolbox_tiles_package"

    # ZIP：确定性（两次不同目录构建字节一致）、成员排序、固定时间戳。
    zip_options = parse_package_params({"outputFormat": "zip"})
    out_zip_a = tmp_path / "out_zip_a"
    out_zip_b = tmp_path / "out_zip_b"
    result_a = build_package(
        collected.tiles, zip_options, out_zip_a, scratch_dir=tmp_path / "scratch_b"
    )
    build_package(collected.tiles, zip_options, out_zip_b, scratch_dir=tmp_path / "scratch_c")
    assert result_a.primary_file == ZIP_FILE and result_a.output_format == "zip"
    assert result_a.file_count == 1 and result_a.content_file_count == 3
    assert (out_zip_a / ZIP_FILE).read_bytes() == (out_zip_b / ZIP_FILE).read_bytes()
    assert result_a.total_bytes == (out_zip_a / ZIP_FILE).stat().st_size
    with zipfile.ZipFile(out_zip_a / ZIP_FILE, "r") as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        assert names == sorted(names) == ["2/1/1.png", "2/1/2.png", METADATA_JSON]
        assert all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in infos)
        assert archive.read("2/1/1.png") == PNG_RED
        assert archive.read("2/1/2.png") == PNG_GREEN
        zip_metadata = json.loads(archive.read(METADATA_JSON).decode("utf-8"))
    assert zip_metadata == metadata

    # TMS 输出：y 翻转写盘，bbox 仍按 XYZ 地理范围。
    tms_options = parse_package_params({"outputFormat": "directory", "tileScheme": "tms"})
    out_tms = tmp_path / "out_tms"
    result_tms = build_package(
        collected.tiles, tms_options, out_tms, scratch_dir=tmp_path / "scratch_d"
    )
    assert result_tms.tile_scheme == "tms"
    assert result_tms.bounds == pytest.approx(result.bounds)
    # canonical (2,1,1) → out y=2；canonical (2,1,2) → out y=1。
    assert (out_tms / "2" / "1" / "2.png").read_bytes() == PNG_RED
    assert (out_tms / "2" / "1" / "1.png").read_bytes() == PNG_GREEN
    assert not (out_tms / "2" / "1" / "3.png").exists()
    tms_metadata = json.loads((out_tms / METADATA_JSON).read_text(encoding="utf-8"))
    assert tms_metadata["scheme"] == "tms" and tms_metadata["tileScheme"] == "tms"


def test_build_package_image_conversion_and_mixed_formats(tmp_path: Path, pil: Any) -> None:
    from PIL import Image

    source = _write_tree(tmp_path / "src", {"2/1/1.png": PNG_RED, "2/1/2.png": PNG_GREEN})
    options = parse_package_params(
        {"outputFormat": "mbtiles", "tileScheme": "tms", "imageFormat": "webp"}
    )
    collected = collect_tiles([source], options, staging_dir=tmp_path / "stage")

    # 目录：转 webp，扩展名与内容一致，元数据 format=webp。
    out_dir = tmp_path / "out_webp_dir"
    dir_result = build_package(
        collected.tiles,
        parse_package_params({"outputFormat": "directory", "imageFormat": "webp"}),
        out_dir,
        scratch_dir=tmp_path / "scratch",
    )
    assert dir_result.formats == ["webp"]
    webp_a = (out_dir / "2" / "1" / "1.webp").read_bytes()
    assert detect_image_format(webp_a) == "webp"
    with Image.open(io.BytesIO(webp_a)) as image:
        assert image.format == "WEBP"
    assert not (out_dir / "2" / "1" / "1.png").exists()
    metadata = json.loads((out_dir / METADATA_JSON).read_text(encoding="utf-8"))
    assert metadata["format"] == "webp" and metadata["formats"] == ["webp"]

    # MBTiles：tile_row 按 TMS 翻转，tile_data 为 webp。
    out_mb = tmp_path / "out_webp_mb"
    mb_result = build_package(collected.tiles, options, out_mb, scratch_dir=tmp_path / "scratch2")
    assert mb_result.primary_file == MBTILES_FILE and mb_result.formats == ["webp"]
    db_path = out_mb / MBTILES_FILE
    info = inspect_mbtiles(db_path)
    assert info.format == "webp" and info.scheme == "tms"
    assert info.metadata["minzoom"] == "2" and info.metadata["maxzoom"] == "2"
    assert info.metadata["type"] == "baselayer" and info.metadata["version"] == "1.0"
    assert info.metadata["name"] == "tiles"
    assert info.metadata["bounds"] == "-90,-66.51326044,0,66.51326044"
    connection = sqlite3.connect(str(db_path))
    try:
        rows = connection.execute(
            "SELECT zoom_level, tile_column, tile_row, tile_data FROM tiles ORDER BY tile_row"
        ).fetchall()
        indexes = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='tiles'"
        ).fetchall()
        metadata_rows = dict(connection.execute("SELECT name, value FROM metadata").fetchall())
    finally:
        connection.close()
    # canonical (2,1,2) → TMS row 1（绿）；canonical (2,1,1) → TMS row 2（红）。
    assert [(row[0], row[1], row[2]) for row in rows] == [(2, 1, 1), (2, 1, 2)]
    assert detect_image_format(bytes(rows[0][3])) == "webp"
    assert detect_image_format(bytes(rows[1][3])) == "webp"
    assert indexes, "tiles 表应存在唯一索引"
    assert metadata_rows["scheme"] == "tms" and metadata_rows["format"] == "webp"
    read_tiles = list(iter_mbtiles_tiles(info))
    assert [(t.z, t.x, t.y, t.ext) for t in read_tiles] == [
        (2, 1, 1, "webp"),
        (2, 1, 2, "webp"),
    ]

    # 混合格式 + keep：目录允许，MBTiles 明确报错。
    mixed_source = _write_tree(
        tmp_path / "mixed",
        {
            "2/1/1.png": PNG_RED,
            "2/1/2.jpg": _encode(Image, "JPEG", (10, 20, 30), mode="RGB"),
        },
    )
    mixed_collected = collect_tiles(
        [mixed_source],
        parse_package_params({"outputFormat": "directory"}),
        staging_dir=tmp_path / "stage_mixed",
    )
    mixed_dir = tmp_path / "out_mixed"
    mixed_result = build_package(
        mixed_collected.tiles,
        parse_package_params({"outputFormat": "directory"}),
        mixed_dir,
        scratch_dir=tmp_path / "scratch_mixed",
    )
    assert mixed_result.formats == ["jpg", "png"]
    mixed_meta = json.loads((mixed_dir / METADATA_JSON).read_text(encoding="utf-8"))
    assert mixed_meta["format"] == "mixed" and mixed_meta["formats"] == ["jpg", "png"]
    assert detect_image_format((mixed_dir / "2" / "1" / "2.jpg").read_bytes()) == "jpg"

    with pytest.raises(HandlerError, match="单一瓦片格式"):
        build_package(
            mixed_collected.tiles,
            parse_package_params({"outputFormat": "mbtiles"}),
            tmp_path / "out_mixed_mb",
            scratch_dir=tmp_path / "scratch_mixed_mb",
        )

    # 指定 imageFormat=png：jpg → png 转换，MBTiles 可输出单一 png。
    converted_mb = tmp_path / "out_png_mb"
    png_result = build_package(
        mixed_collected.tiles,
        parse_package_params({"outputFormat": "mbtiles", "imageFormat": "png"}),
        converted_mb,
        scratch_dir=tmp_path / "scratch_png_mb",
    )
    assert png_result.formats == ["png"]
    info_png = inspect_mbtiles(converted_mb / MBTILES_FILE)
    assert info_png.format == "png"
    assert all(tile.ext == "png" for tile in iter_mbtiles_tiles(info_png))


def test_build_package_limits_and_empty(tmp_path: Path) -> None:
    source = _write_tree(tmp_path / "src", {"2/1/1.png": PNG_RED, "2/1/2.png": PNG_GREEN})
    options = parse_package_params({"outputFormat": "directory"})
    collected = collect_tiles([source], options, staging_dir=tmp_path / "stage")
    with pytest.raises(HandlerError, match="超过输出文件数上限 1"):
        build_package(
            collected.tiles, options, tmp_path / "o1", scratch_dir=tmp_path / "s1", max_files=1
        )
    with pytest.raises(HandlerError, match="超过上限"):
        build_package(
            collected.tiles, options, tmp_path / "o2", scratch_dir=tmp_path / "s2", max_bytes=10
        )
    with pytest.raises(HandlerError, match="没有可打包的瓦片"):
        build_package([], options, tmp_path / "o3", scratch_dir=tmp_path / "s3")
    # 收集阶段限额。
    with pytest.raises(HandlerError, match="瓦片数量超过上限 1"):
        collect_tiles([source], options, staging_dir=tmp_path / "stage2", max_tiles=1)
    with pytest.raises(HandlerError, match="瓦片总大小超过上限"):
        collect_tiles([source], options, staging_dir=tmp_path / "stage3", max_bytes=10)


# ===========================================================================
# 5. MBTiles：读写、scheme 检测、错误
# ===========================================================================


def test_mbtiles_roundtrip_and_scheme_detection(tmp_path: Path) -> None:
    source = _write_tree(tmp_path / "src", {"2/1/1.png": PNG_RED, "2/1/2.png": PNG_GREEN})

    # 输出 TMS：写库按 TMS 翻转；读回默认按 TMS 解释 → 还原为原始 XYZ 坐标。
    tms_build = build_package(
        collect_tiles(
            [source],
            parse_package_params({"outputFormat": "mbtiles", "tileScheme": "tms"}),
            staging_dir=tmp_path / "stage_tms",
        ).tiles,
        parse_package_params({"outputFormat": "mbtiles", "tileScheme": "tms"}),
        tmp_path / "out_tms",
        scratch_dir=tmp_path / "scratch_tms",
    )
    assert tms_build.primary_file == MBTILES_FILE and tms_build.total_bytes > 0
    tms_db = tmp_path / "out_tms" / MBTILES_FILE
    info = inspect_mbtiles(tms_db)
    assert (info.format, info.scheme, info.tile_count) == ("png", "tms", 2)
    rows = (
        sqlite3.connect(str(tms_db))
        .execute("SELECT tile_row, tile_data FROM tiles ORDER BY tile_row")
        .fetchall()
    )
    assert [row[0] for row in rows] == [1, 2]
    assert bytes(rows[0][1]) == PNG_GREEN and bytes(rows[1][1]) == PNG_RED

    roundtrip_options = parse_package_params({"outputFormat": "directory", "tileScheme": "xyz"})
    collected = collect_tiles([tms_db], roundtrip_options, staging_dir=tmp_path / "stage_rt")
    assert [(t.z, t.x, t.y) for t in collected.tiles] == [(2, 1, 1), (2, 1, 2)]
    assert collected.inputs[0].kind == "mbtiles"
    assert collected.inputs[0].declaredScheme == "tms"
    assert collected.inputs[0].appliedScheme == "tms"
    out_dir = tmp_path / "out_rt"
    build_package(collected.tiles, roundtrip_options, out_dir, scratch_dir=tmp_path / "scratch_rt")
    assert (out_dir / "2" / "1" / "1.png").read_bytes() == PNG_RED
    assert (out_dir / "2" / "1" / "2.png").read_bytes() == PNG_GREEN

    # 默认 tileScheme=xyz 写 MBTiles：y 原样写入 + metadata.scheme=xyz + warning；
    # 再读回时依据 scheme 元数据按 XYZ 解释（不翻转）。
    xyz_options = parse_package_params({"outputFormat": "mbtiles"})
    xyz_build = build_package(
        collect_tiles([source], xyz_options, staging_dir=tmp_path / "stage_xyz").tiles,
        xyz_options,
        tmp_path / "out_xyz",
        scratch_dir=tmp_path / "scratch_xyz",
    )
    assert xyz_build.tile_scheme == "xyz"
    assert any(
        "MBTiles 规范默认 TMS" in item and "scheme=xyz" in item for item in xyz_build.warnings
    )
    xyz_db = tmp_path / "out_xyz" / MBTILES_FILE
    xyz_info = inspect_mbtiles(xyz_db)
    assert xyz_info.scheme == "xyz"
    xyz_rows = (
        sqlite3.connect(str(xyz_db))
        .execute("SELECT tile_row, tile_data FROM tiles ORDER BY tile_row")
        .fetchall()
    )
    assert [row[0] for row in xyz_rows] == [1, 2]
    assert bytes(xyz_rows[0][1]) == PNG_RED and bytes(xyz_rows[1][1]) == PNG_GREEN
    back = collect_tiles(
        [xyz_db],
        parse_package_params({"outputFormat": "directory", "tileScheme": "xyz"}),
        staging_dir=tmp_path / "stage_back",
    )
    assert [(t.z, t.x, t.y) for t in back.tiles] == [(2, 1, 1), (2, 1, 2)]
    assert back.inputs[0].appliedScheme == "xyz" and back.inputs[0].declaredScheme == "xyz"

    # 删除 scheme 元数据后按标准 MBTiles 默认 TMS 解释（y 会被翻转）。
    connection = sqlite3.connect(str(xyz_db))
    try:
        with connection:
            connection.execute("DELETE FROM metadata WHERE name IN ('scheme', 'tileScheme')")
    finally:
        connection.close()
    legacy_info = inspect_mbtiles(xyz_db)
    assert legacy_info.scheme is None
    legacy = collect_tiles(
        [xyz_db],
        parse_package_params({"outputFormat": "directory"}),
        staging_dir=tmp_path / "stage_legacy",
    )
    assert legacy.inputs[0].appliedScheme == "tms"
    # 库中 y=1（红）按 TMS 读为 y_xyz=2；y=2（绿）读为 y_xyz=1。
    assert [(t.z, t.x, t.y) for t in legacy.tiles] == [(2, 1, 1), (2, 1, 2)]
    assert legacy.tiles[0].path.read_bytes() == PNG_GREEN
    assert legacy.tiles[1].path.read_bytes() == PNG_RED


def _sqlite_db(
    path: Path, statements: list[str], rows: list[tuple[Any, ...]] | None = None
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    try:
        with connection:
            for statement in statements:
                connection.execute(statement)
            for row in rows or []:
                connection.execute(
                    _INSERT_TILE_SQL,
                    row,
                )
    finally:
        connection.close()
    return path


def test_inspect_mbtiles_errors_and_missing_metadata(tmp_path: Path) -> None:
    not_sqlite = tmp_path / "fake.mbtiles"
    not_sqlite.write_bytes(b"not a sqlite database")
    with pytest.raises(HandlerError, match="SQLite 文件头"):
        inspect_mbtiles(not_sqlite)

    no_tiles = _sqlite_db(
        tmp_path / "no_tiles.mbtiles",
        [_META_DDL, "CREATE TABLE other (x INTEGER)"],
    )
    with pytest.raises(HandlerError, match="缺少 tiles 表"):
        inspect_mbtiles(no_tiles)

    empty_tiles = _sqlite_db(
        tmp_path / "empty_tiles.mbtiles",
        [
            _META_DDL,
            _TILES_DDL,
        ],
    )
    with pytest.raises(HandlerError, match="没有瓦片"):
        inspect_mbtiles(empty_tiles)

    pbf = _sqlite_db(
        tmp_path / "vector.mbtiles",
        [
            _META_DDL,
            _TILES_DDL,
            "INSERT INTO metadata VALUES ('format', 'pbf')",
        ],
        [(0, 0, 0, b"pbf-bytes")],
    )
    with pytest.raises(HandlerError, match="仅支持栅格 MBTiles"):
        inspect_mbtiles(pbf)

    # 缺少 metadata 表：format 由魔数推断，scheme 为 None（默认 tms）。
    no_meta = _sqlite_db(
        tmp_path / "no_meta.mbtiles",
        [_TILES_DDL],
        [(2, 1, 1, PNG_RED)],
    )
    info = inspect_mbtiles(no_meta)
    assert info.format is None and info.scheme is None and info.metadata == {}
    read = list(iter_mbtiles_tiles(info))
    assert [(t.z, t.x, t.y, t.ext) for t in read] == [(2, 1, 1, "png")]
    # 默认按 tms 解释：y=1 → y_xyz = 2^2-1-1 = 2。
    collected = collect_tiles(
        [no_meta],
        parse_package_params({"outputFormat": "directory"}),
        staging_dir=tmp_path / "stage_no_meta",
    )
    assert [(t.z, t.x, t.y) for t in collected.tiles] == [(2, 1, 2)]
    assert collected.inputs[0].appliedScheme == "tms"

    # format 声明与数据不符。
    mismatch = _sqlite_db(
        tmp_path / "mismatch.mbtiles",
        [
            _META_DDL,
            _TILES_DDL,
            "INSERT INTO metadata VALUES ('format', 'webp')",
        ],
        [(2, 1, 1, PNG_RED)],
    )
    with pytest.raises(HandlerError, match=r"与 metadata\.format=webp 不一致"):
        list(iter_mbtiles_tiles(inspect_mbtiles(mismatch)))

    # 坐标越界。
    out_of_range = _sqlite_db(
        tmp_path / "bad_coords.mbtiles",
        [
            _META_DDL,
            _TILES_DDL,
            "INSERT INTO metadata VALUES ('format', 'png')",
        ],
        [(2, 5, 0, PNG_RED)],
    )
    with pytest.raises(HandlerError, match="行列号越界"):
        list(iter_mbtiles_tiles(inspect_mbtiles(out_of_range)))

    # 未知 scheme 值：warning + 默认 tms。
    weird = _sqlite_db(
        tmp_path / "weird_scheme.mbtiles",
        [
            _META_DDL,
            _TILES_DDL,
            "INSERT INTO metadata VALUES ('format', 'png')",
            "INSERT INTO metadata VALUES ('scheme', 'quadkey')",
        ],
        [(2, 1, 1, PNG_RED)],
    )
    info = inspect_mbtiles(weird)
    assert info.scheme is None
    assert any("scheme='quadkey'" in item for item in info.warnings)
    collected = collect_tiles(
        [weird],
        parse_package_params({"outputFormat": "directory"}),
        staging_dir=tmp_path / "stage_weird",
    )
    assert collected.inputs[0].appliedScheme == "tms"
    assert any("无法识别" in item for item in collected.warnings)


# ===========================================================================
# 6. handler 端到端
# ===========================================================================


def test_handler_directory_to_mbtiles_default_xyz_and_taskmeta(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_tree(data_dir / "inputs" / "xyz", {"2/1/1.png": PNG_RED, "2/1/2.png": PNG_GREEN})

    ctx, progress, out = _run_handler(tmp_path, data_dir, ["inputs/xyz"], outputFormat="mbtiles")
    payload = ctx.result_json
    assert payload["success"] is True and payload["toolType"] == "toolbox_tiles_package"
    assert payload["srid"] == 3857
    expected_bounds = [-90.0, -66.51326044311186, 0.0, 66.51326044311186]
    assert payload["bbox"] == pytest.approx(expected_bounds)
    summary = payload["summary"]
    assert summary["outputFormat"] == "mbtiles"
    assert summary["tileCount"] == 2
    assert summary["tilesPerZoom"] == {"2": 2}
    assert summary["bounds"] == pytest.approx(expected_bounds)
    assert summary["bbox"] == pytest.approx(expected_bounds)
    assert summary["minZoom"] == 2 and summary["maxZoom"] == 2
    assert summary["tileScheme"] == "xyz"
    assert summary["imageFormat"] == "keep"
    assert summary["imageFormats"] == ["png"]
    assert summary["primaryFile"] == MBTILES_FILE
    assert summary["inputCount"] == 1 and summary["inputTileCount"] == 2
    assert summary["filteredTileCount"] == 0 and summary["overrideTileCount"] == 0
    assert summary["inputSchemes"] == [
        {
            "index": 0,
            "kind": "directory",
            "source": "xyz",
            "declaredScheme": None,
            "appliedScheme": "xyz",
            "tileCount": 2,
            "keptCount": 2,
        }
    ]
    assert summary["mbtilesScheme"] == {
        "written": "xyz",
        "metadataScheme": "xyz",
        "standardDefault": "tms",
        "note": (
            "tile_row 按 tileScheme 写出并在 metadata.scheme 标注；"
            "标准 MBTiles 默认 TMS，tileScheme=xyz 时需读取 scheme 元数据"
        ),
    }
    assert any("MBTiles 规范默认 TMS" in item for item in payload["warnings"])
    assert payload["files"] == [{"path": MBTILES_FILE, "size": (out / MBTILES_FILE).stat().st_size}]
    assert (out / "task-meta.json").is_file()
    meta = json.loads((out / "task-meta.json").read_text(encoding="utf-8"))
    assert meta["coordinateSystem"] == {"srid": 3857, "bboxSrid": 4326}
    assert meta["parameters"]["outputFormat"] == "mbtiles"
    assert meta["bbox"] == pytest.approx(expected_bounds)

    info = inspect_mbtiles(out / MBTILES_FILE)
    assert (info.format, info.scheme, info.tile_count) == ("png", "xyz", 2)
    rows = (
        sqlite3.connect(str(out / MBTILES_FILE))
        .execute("SELECT tile_column, tile_row, tile_data FROM tiles ORDER BY tile_row")
        .fetchall()
    )
    # 默认 xyz：tile_row 不翻转（1=红，2=绿）。
    assert [(row[0], row[1]) for row in rows] == [(1, 1), (1, 2)]
    assert bytes(rows[0][2]) == PNG_RED and bytes(rows[1][2]) == PNG_GREEN
    assert max(progress) <= 100

    # 显式 tileScheme=tms：y 翻转写入，metadata.scheme=tms，不再有 MBTiles 默认约定 warning。
    ctx2, _, out2 = _run_handler(
        tmp_path,
        data_dir,
        ["inputs/xyz"],
        output_rel="outputs/tiles/pkg_2",
        job_id=2,
        tileScheme="tms",
    )
    summary2 = ctx2.result_json["summary"]
    assert summary2["tileScheme"] == "tms"
    assert summary2["mbtilesScheme"]["written"] == "tms"
    assert not any("MBTiles 规范默认 TMS" in item for item in ctx2.result_json["warnings"])
    rows2 = (
        sqlite3.connect(str(out2 / MBTILES_FILE))
        .execute("SELECT tile_row, tile_data FROM tiles ORDER BY tile_row")
        .fetchall()
    )
    assert [(row[0]) for row in rows2] == [1, 2]
    assert bytes(rows2[0][1]) == PNG_GREEN and bytes(rows2[1][1]) == PNG_RED
    assert inspect_mbtiles(out2 / MBTILES_FILE).scheme == "tms"


def test_handler_zip_to_zip_filter_and_webp(tmp_path: Path, pil: Any) -> None:
    from PIL import Image

    data_dir = tmp_path / "data"
    jpg = _encode(Image, "JPEG", (12, 34, 56), mode="RGB")
    _zip_file(
        data_dir / "inputs" / "tiles.zip",
        {
            "2/1/1.png": PNG_RED,
            "2/1/2.jpg": jpg,
            "1/0/0.png": PNG_BLUE,
            "README.txt": "not a tile",
        },
    )
    ctx, progress, out = _run_handler(
        tmp_path,
        data_dir,
        ["inputs/tiles.zip"],
        outputFormat="zip",
        tileScheme="tms",
        imageFormat="webp",
        minZoom=2,
        maxZoom=2,
    )
    zip_path = out / ZIP_FILE
    assert zip_path.is_file()
    assert not (out / MBTILES_FILE).exists()
    assert not (out / "2").exists()
    members = _zip_members(zip_path)
    assert sorted(members) == ["2/1/1.webp", "2/1/2.webp", METADATA_JSON]
    assert detect_image_format(members["2/1/1.webp"]) == "webp"
    assert detect_image_format(members["2/1/2.webp"]) == "webp"
    metadata = json.loads(members[METADATA_JSON].decode("utf-8"))
    assert metadata["scheme"] == "tms" and metadata["tileScheme"] == "tms"
    assert metadata["tileCount"] == 2 and metadata["tilesPerZoom"] == {"2": 2}
    assert metadata["minZoom"] == 2 and metadata["maxZoom"] == 2
    assert metadata["format"] == "webp" and metadata["formats"] == ["webp"]
    expected_bounds = [-90.0, -66.51326044311186, 0.0, 66.51326044311186]
    assert metadata["bounds"] == pytest.approx(expected_bounds)

    payload = ctx.result_json
    assert payload["bbox"] == pytest.approx(expected_bounds)
    summary = payload["summary"]
    assert summary["outputFormat"] == "zip"
    assert summary["primaryFile"] == ZIP_FILE
    assert summary["tileCount"] == 2
    assert summary["imageFormat"] == "webp" and summary["imageFormats"] == ["webp"]
    assert summary["tileScheme"] == "tms"
    assert summary["inputTileCount"] == 3 and summary["filteredTileCount"] == 1
    assert summary["minZoomFilter"] == 2 and summary["maxZoomFilter"] == 2
    assert summary["inputSchemes"][0]["kind"] == "directory"
    assert summary["inputSchemes"][0]["declaredScheme"] is None
    assert summary["inputSchemes"][0]["appliedScheme"] == "xyz"
    assert summary["inputSchemes"][0]["tileCount"] == 3
    assert summary["inputSchemes"][0]["keptCount"] == 2
    assert summary["output"]["fileCount"] == 1
    assert payload["files"] == [{"path": ZIP_FILE, "size": zip_path.stat().st_size}]
    assert max(progress) <= 100


def test_handler_directory_to_directory_multi_input_override(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    _write_tree(data_dir / "inputs" / "a", {"2/1/1.png": PNG_RED})
    # 输入 b 声明 TMS：文件 y=2 → canonical y=1，与 a 的 (2,1,1) 冲突并覆盖。
    _write_tree(
        data_dir / "inputs" / "b",
        {"2/1/2.png": PNG_GREEN, METADATA_JSON: json.dumps({"scheme": "tms"})},
    )
    ctx, _, out = _run_handler(
        tmp_path, data_dir, ["inputs/a", "inputs/b"], outputFormat="directory"
    )
    assert (out / "2" / "1" / "1.png").read_bytes() == PNG_GREEN
    assert not (out / "2" / "1" / "2.png").exists()
    metadata = json.loads((out / METADATA_JSON).read_text(encoding="utf-8"))
    assert metadata["scheme"] == "xyz" and metadata["tileCount"] == 1
    assert metadata["bounds"] == pytest.approx([-90.0, 0.0, 0.0, 66.51326044311186])

    payload = ctx.result_json
    assert payload["bbox"] == pytest.approx([-90.0, 0.0, 0.0, 66.51326044311186])
    summary = payload["summary"]
    assert summary["outputFormat"] == "directory"
    assert summary["primaryFile"] is None
    assert summary["tileCount"] == 1
    assert summary["inputCount"] == 2 and summary["overrideTileCount"] == 1
    assert summary["inputTileCount"] == 2
    assert [item["appliedScheme"] for item in summary["inputSchemes"]] == ["xyz", "tms"]
    assert summary["inputSchemes"][1]["declaredScheme"] == "tms"
    assert any("重复瓦片" in item and "后者覆盖前者" in item for item in payload["warnings"])
    assert {item["path"] for item in payload["files"]} == {METADATA_JSON, "2/1/1.png"}
    assert (out / "task-meta.json").is_file()


def test_handler_mbtiles_input_to_directory(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    source = _write_tree(
        data_dir / "inputs" / "src", {"2/1/1.png": PNG_RED, "2/1/2.png": PNG_GREEN}
    )
    # 先用核心逻辑在 workspace 生成一个 TMS 编号的 MBTiles 作为输入。
    build_dir = tmp_path / "build"
    options = parse_package_params({"outputFormat": "mbtiles", "tileScheme": "tms"})
    collected = collect_tiles([source], options, staging_dir=build_dir / "stage")
    build_package(collected.tiles, options, build_dir / "out", scratch_dir=build_dir / "scratch")
    build_dir.joinpath("out", MBTILES_FILE).replace(data_dir / "inputs" / "source.mbtiles")

    ctx, _, out = _run_handler(
        tmp_path, data_dir, ["inputs/source.mbtiles"], outputFormat="directory", tileScheme="xyz"
    )
    assert (out / "2" / "1" / "1.png").read_bytes() == PNG_RED
    assert (out / "2" / "1" / "2.png").read_bytes() == PNG_GREEN
    metadata = json.loads((out / METADATA_JSON).read_text(encoding="utf-8"))
    assert metadata["scheme"] == "xyz" and metadata["format"] == "png"
    summary = ctx.result_json["summary"]
    assert summary["inputSchemes"] == [
        {
            "index": 0,
            "kind": "mbtiles",
            "source": "source.mbtiles",
            "declaredScheme": "tms",
            "appliedScheme": "tms",
            "tileCount": 2,
            "keptCount": 2,
        }
    ]
    assert ctx.result_json["bbox"] == pytest.approx(
        [-90.0, -66.51326044311186, 0.0, 66.51326044311186]
    )
    assert ctx.result_json["srid"] == 3857


def test_handler_image_conversion_failure_and_mixed_mbtiles(tmp_path: Path, pil: Any) -> None:
    from PIL import Image

    data_dir = tmp_path / "data"
    # PNG 魔数合法但内容损坏：keep 模式可通过魔数校验，转 webp 时解码失败 → 中文错误。
    _write_tree(
        data_dir / "inputs" / "corrupt", {"2/1/1.png": b"\x89PNG\r\n\x1a\n" + b"broken-body"}
    )
    with pytest.raises(HandlerError, match="解码/转换失败"):
        _run_handler(
            tmp_path,
            data_dir,
            ["inputs/corrupt"],
            output_rel="outputs/tiles/pkg_2",
            job_id=2,
            imageFormat="webp",
            outputFormat="zip",
        )
    assert not (data_dir / "outputs" / "tiles" / "pkg_2" / ZIP_FILE).exists()

    # 混合格式 + keep 输出 MBTiles → 明确报错。
    _write_tree(
        data_dir / "inputs" / "mixed",
        {
            "2/1/1.png": PNG_RED,
            "2/1/2.jpg": _encode(Image, "JPEG", (1, 2, 3), mode="RGB"),
        },
    )
    with pytest.raises(HandlerError, match="单一瓦片格式"):
        _run_handler(
            tmp_path,
            data_dir,
            ["inputs/mixed"],
            output_rel="outputs/tiles/pkg_3",
            job_id=3,
            outputFormat="mbtiles",
        )


def test_handler_validation_errors_and_limits(tmp_path: Path, pil: Any) -> None:
    from PIL import Image

    data_dir = tmp_path / "data"
    _write_tree(data_dir / "inputs" / "bad_magic", {"2/1/1.png": b"garbage"})
    with pytest.raises(HandlerError, match="瓦片图片内容无法识别"):
        _run_handler(tmp_path, data_dir, ["inputs/bad_magic"], output_rel="outputs/tiles/e1")

    _write_tree(data_dir / "inputs" / "bad_ext", {"2/1/1.gif": b"GIF89a"})
    with pytest.raises(HandlerError, match=r"不支持的瓦片图片格式 \.gif"):
        _run_handler(tmp_path, data_dir, ["inputs/bad_ext"], output_rel="outputs/tiles/e2")

    _write_tree(data_dir / "inputs" / "mismatch", {"2/1/1.jpg": PNG_RED})
    with pytest.raises(HandlerError, match="扩展名与实际图片格式不一致"):
        _run_handler(tmp_path, data_dir, ["inputs/mismatch"], output_rel="outputs/tiles/e3")

    _write_tree(data_dir / "inputs" / "two_tiles", {"2/1/1.png": PNG_RED, "2/1/2.png": PNG_GREEN})
    tight = make_settings(tmp_path, toolbox_max_output_files=1, toolbox_max_output_bytes=10**9)
    with pytest.raises(HandlerError, match="瓦片数量超过上限 1"):
        _run_handler(
            tmp_path,
            data_dir,
            ["inputs/two_tiles"],
            output_rel="outputs/tiles/e4",
            settings=tight,
        )
    tiny = make_settings(tmp_path, toolbox_max_output_bytes=10)
    with pytest.raises(HandlerError, match="超过上限"):
        _run_handler(
            tmp_path,
            data_dir,
            ["inputs/two_tiles"],
            output_rel="outputs/tiles/e5",
            settings=tiny,
        )

    # jpg 输入 → png 输出（Pillow 转换），zip 输出。
    _write_tree(
        data_dir / "inputs" / "jpg_only",
        {"2/1/1.jpg": _encode(Image, "JPEG", (9, 8, 7), mode="RGB")},
    )
    ctx, _, out = _run_handler(
        tmp_path,
        data_dir,
        ["inputs/jpg_only"],
        output_rel="outputs/tiles/ok1",
        job_id=10,
        outputFormat="zip",
        imageFormat="png",
    )
    del ctx
    members = _zip_members(out / ZIP_FILE)
    assert detect_image_format(members["2/1/1.png"]) == "png"
    metadata = json.loads(members[METADATA_JSON].decode("utf-8"))
    assert metadata["format"] == "png"


def test_handler_missing_pillow_reports_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    _write_tree(data_dir / "inputs" / "png", {"2/1/1.png": PNG_RED})
    monkeypatch.setitem(sys.modules, "PIL", None)
    with pytest.raises(HandlerError, match="Pillow"):
        _run_handler(
            tmp_path,
            data_dir,
            ["inputs/png"],
            outputFormat="zip",
            imageFormat="webp",
        )
    out = data_dir / "outputs" / "tiles" / "pkg_1"
    assert not (out / ZIP_FILE).exists()
