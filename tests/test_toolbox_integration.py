"""v1.12 数据工坊集成辅助测试（不依赖 PostgreSQL/S3/Docker）。

覆盖 ``scripts/e2e_toolbox.py`` 中可离线验证的部分：任务目录/注册映射、输入数据生成器
（GeoJSON/OBJ/GLB+b3dm/LAS/ZIP/MBTiles）与校验辅助函数。真实端到端执行由
``scripts/e2e_toolbox.py`` 在本地联调环境完成（见 README 11.4）。
"""

from __future__ import annotations

import importlib.util
import json
import math
import sqlite3
import struct
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "e2e_toolbox.py"

ALL_JOB_TYPES = {
    "toolbox_imagery_tiles",
    "toolbox_imagery_mosaic",
    "toolbox_imagery_clip",
    "toolbox_imagery_nodata",
    "toolbox_terrain_tiles",
    "toolbox_terrain_mosaic",
    "toolbox_dem_contour",
    "toolbox_vector_tiles",
    "toolbox_vector_simplify",
    "toolbox_reproject",
    "toolbox_format_convert",
    "toolbox_white_model_3dtiles",
    "toolbox_model_to_3dtiles",
    "toolbox_model_convert",
    "toolbox_pointcloud_3dtiles",
    "toolbox_osgb_3dtiles",
    "toolbox_3dtiles_transform",
    "toolbox_3dtiles_merge",
    "toolbox_3dtiles_compress",
    "toolbox_tiles_package",
}
ENV = {
    "S3_MODELS_BUCKET": "gis-models",
    "S3_TERRAIN_BUCKET": "gis-terrain",
    "S3_COG_BUCKET": "gis-cog",
}


@pytest.fixture(scope="module")
def e2e():
    assert SCRIPT.is_file(), f"missing e2e script: {SCRIPT}"
    spec = importlib.util.spec_from_file_location("e2e_toolbox", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolves annotations through sys.modules during exec_module.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _files(*paths: str) -> dict[str, object]:
    return {"files": [{"path": path, "size": 10} for path in paths]}


# ---------------------------------------------------------------------------
# job catalog / registrations
# ---------------------------------------------------------------------------
def test_job_catalog_matches_console_tool_types(e2e) -> None:
    assert len(e2e.MAIN_TOOLS) == 20
    for key, spec in e2e.JOB_DEFS.items():
        assert spec["job_type"] in ALL_JOB_TYPES, key
        assert spec["kind"] in {
            "models_tileset",
            "terrain_root",
            "imagery_tiles",
            "cog_tif",
            "toolbox_prefix",
        }
        assert spec["inputs"], key
        assert spec["category"] in {"model_3d", "imagery", "terrain", "vector"}
    for spec in e2e.EXTRA_JOB_DEFS.values():
        assert spec["job_type"] in ALL_JOB_TYPES
    assert e2e.OSGB_DEF["job_type"] == "toolbox_osgb_3dtiles"
    assert e2e.FAILURE_DEF["job_type"] == "toolbox_white_model_3dtiles"
    # The 20 main operators are all represented, with OSGB kept optional.
    main_types = {e2e.JOB_DEFS[key]["job_type"] for key in e2e.MAIN_TOOLS if key in e2e.JOB_DEFS}
    assert main_types == ALL_JOB_TYPES - {"toolbox_osgb_3dtiles"}


def test_console_output_category_mapping(e2e) -> None:
    output_categories = {
        "toolbox_white_model_3dtiles": "tiles3d",
        "toolbox_model_to_3dtiles": "tiles3d",
        "toolbox_model_convert": "tiles3d",
        "toolbox_pointcloud_3dtiles": "tiles3d",
        "toolbox_osgb_3dtiles": "tiles3d",
        "toolbox_3dtiles_transform": "postprocess",
        "toolbox_3dtiles_merge": "postprocess",
        "toolbox_3dtiles_compress": "postprocess",
        "toolbox_tiles_package": "postprocess",
        "toolbox_imagery_tiles": "imagery",
        "toolbox_imagery_mosaic": "imagery",
        "toolbox_imagery_clip": "imagery",
        "toolbox_imagery_nodata": "imagery",
        "toolbox_terrain_tiles": "terrain",
        "toolbox_terrain_mosaic": "terrain",
        "toolbox_dem_contour": "vector",
        "toolbox_vector_tiles": "vector",
        "toolbox_vector_simplify": "vector",
        "toolbox_reproject": "vector",
        "toolbox_format_convert": "vector",
    }
    dataset_category = {
        "tiles3d": "model_3d",
        "postprocess": "model_3d",
        "imagery": "imagery",
        "terrain": "terrain",
        "vector": "vector",
    }
    for spec in [
        *e2e.JOB_DEFS.values(),
        *e2e.EXTRA_JOB_DEFS.values(),
        *e2e.DATASET_JOB_DEFS.values(),
        e2e.OSGB_DEF,
        e2e.FAILURE_DEF,
    ]:
        output_category = e2e.output_category_for(spec["job_type"], spec["params"], spec)
        expected_output = output_categories[spec["job_type"]]
        if "output_category" in spec:
            expected_output = spec["output_category"]
        elif (
            spec["job_type"] == "toolbox_format_convert"
            and spec["params"].get("dataKind") == "raster"
        ):
            expected_output = "imagery"
        assert output_category == expected_output, spec["job_type"]
        assert dataset_category[output_category] == spec["category"], spec["job_type"]
    # format_convert/reproject switch both the output folder and the registered dataset category.
    raster_params = e2e.EXTRA_JOB_DEFS["format_convert_raster"]["params"]
    assert e2e.output_category_for("toolbox_format_convert", raster_params) == "imagery"
    assert e2e.EXTRA_JOB_DEFS["format_convert_raster"]["category"] == "imagery"
    reproject_raster = e2e.EXTRA_JOB_DEFS["reproject_raster"]
    assert (
        e2e.output_category_for(
            reproject_raster["job_type"], reproject_raster["params"], reproject_raster
        )
        == "imagery"
    )


def test_registration_mapping_branches(e2e) -> None:
    env = ENV
    models = e2e.expected_registration(
        {"category": "model_3d", "kind": "models_tileset"},
        5,
        _files("tileset.json", "tiles/0.b3dm"),
        env,
    )
    assert models == {
        "bucket": "gis-models",
        "prefix": "models/5",
        "artifact_key": "models/5/tileset.json",
        "artifact_mode": "exact",
    }
    terrain = e2e.expected_registration(
        {"category": "terrain", "kind": "terrain_root"},
        6,
        _files("layer.json", "0/0/0.terrain"),
        env,
    )
    assert terrain["bucket"] == "gis-terrain"
    assert terrain["prefix"] == "terrain/6"
    assert terrain["artifact_key"] == "terrain/6"
    assert terrain["artifact_mode"] == "prefix"
    imagery = e2e.expected_registration(
        {"category": "imagery", "kind": "imagery_tiles"}, 7, _files("0/0/0.png", "1/0/0.png"), env
    )
    assert imagery["bucket"] == "gis-cog"
    assert imagery["prefix"] == "tiles/7"
    assert imagery["artifact_key"] == "tiles/7"
    assert imagery["artifact_mode"] == "prefix"
    cog = e2e.expected_registration(
        {"category": "imagery", "kind": "cog_tif"}, 8, _files("output.tif"), env
    )
    assert cog == {
        "bucket": "gis-cog",
        "prefix": "cog/8",
        "artifact_key": "cog/8.tif",
        "artifact_mode": "exact",
    }
    single = e2e.expected_registration(
        {"category": "model_3d", "kind": "toolbox_prefix"},
        9,
        _files("tiles.mbtiles"),
        env,
    )
    assert single == {
        "bucket": "gis-models",
        "prefix": "toolbox/9",
        "artifact_key": "toolbox/9/tiles.mbtiles",
        "artifact_mode": "exact",
    }
    multi = e2e.expected_registration(
        {"category": "vector", "kind": "toolbox_prefix"},
        10,
        _files("metadata.json", "0/0/0.pbf"),
        env,
    )
    assert multi["bucket"] == "gis-cog"
    assert multi["prefix"] == "toolbox/10"
    assert multi["artifact_mode"] == "prefix_or_member"
    assert multi["artifact_key"] == "toolbox/10"


def test_bucket_settings_overrides_and_defaults(e2e) -> None:
    assert e2e.bucket_settings({}) == {
        "model_3d": "gis-models",
        "terrain": "gis-terrain",
        "imagery": "gis-cog",
        "vector": "gis-cog",
    }
    assert e2e.bucket_settings({"S3_MODELS_BUCKET": "m", "S3_COG_BUCKET": "c"})["model_3d"] == "m"
    assert e2e.bucket_settings({"S3_COG_BUCKET": "c"})["vector"] == "c"


def test_resolve_params_replaces_inputs_rel(e2e) -> None:
    params = {
        "operation": "clip",
        "clipGeoJsonPath": "{INPUTS_REL}/imagery/clip.geojson",
        "minZoom": 0,
    }
    resolved = e2e.resolve_params(params, "inputs/e2e_v20_demo")
    assert resolved["clipGeoJsonPath"] == "inputs/e2e_v20_demo/imagery/clip.geojson"
    assert resolved["operation"] == "clip" and resolved["minZoom"] == 0
    # The catalog definition must stay reusable across runs.
    assert params["clipGeoJsonPath"] == "{INPUTS_REL}/imagery/clip.geojson"
    assert e2e.JOB_DEFS["imagery_clip"]["kind"] == "cog_tif"
    assert e2e.JOB_DEFS["imagery_mosaic"]["kind"] == "cog_tif"
    assert e2e.EXTRA_JOB_DEFS["terrain_rgb"]["kind"] == "terrain_root"
    assert e2e.EXTRA_JOB_DEFS["terrain_rgb"]["register"] is False


def test_dataset_mode_job_defs(e2e) -> None:
    assert set(e2e.DATASET_JOB_DEFS) == {"dataset_reproject", "dataset_transform"}
    for spec in e2e.DATASET_JOB_DEFS.values():
        assert spec["input_mode"] == "dataset"
        assert spec["register"] is False
        assert isinstance(spec["source_dataset_id"], int) and spec["source_dataset_id"] > 0
        assert spec["inputs"] == []
        assert spec["job_type"] in ALL_JOB_TYPES
    # Dataset-mode checks are opt-in extras and never part of the default workspace suite.
    assert not (set(e2e.DATASET_JOB_DEFS) & set(e2e.ALL_TOOLS))
    assert e2e.DATASET_JOB_DEFS["dataset_reproject"]["params"]["targetSrid"] == 4490
    assert e2e.DATASET_JOB_DEFS["dataset_transform"]["params"]["mode"] == "offset"


# ---------------------------------------------------------------------------
# generated fixtures
# ---------------------------------------------------------------------------
def test_glb_and_b3dm_are_well_formed(e2e) -> None:
    glb = e2e.build_glb_cube()
    magic, version, total = struct.unpack_from("<4sII", glb, 0)
    assert magic == b"glTF"
    assert version == 2
    assert total == len(glb)
    json_len, json_type = struct.unpack_from("<I4s", glb, 12)
    assert json_type == b"JSON"
    payload = json.loads(glb[20 : 20 + json_len].decode("utf-8"))
    assert payload["asset"]["version"] == "2.0"
    assert payload["buffers"][0]["byteLength"] == len(glb) - (20 + json_len) - 8
    bin_len, bin_type = struct.unpack_from("<I4s", glb, 20 + json_len)
    assert bin_type == b"BIN\x00"
    assert bin_len == payload["buffers"][0]["byteLength"]
    assert payload["accessors"][0]["count"] == 8
    assert payload["accessors"][1]["count"] == 36

    b3dm = e2e.build_b3dm_cube()
    b_magic, b_version, b_total, ft_json, ft_bin, bt_json, bt_bin = struct.unpack_from(
        "<4sIIIIII", b3dm, 0
    )
    assert b_magic == b"b3dm"
    assert b_version == 1
    assert b_total == len(b3dm)
    assert ft_json > 0 and ft_bin == 0 and bt_json == 0 and bt_bin == 0
    assert (28 + ft_json) % 8 == 0
    assert b3dm[28 + ft_json : 28 + ft_json + 4] == b"glTF"
    assert len(b3dm) % 8 == 0


def test_obj_cube_geometry(e2e, tmp_path: Path) -> None:
    vertices, faces = e2e.cube_geometry()
    assert len(vertices) == 8
    assert len(faces) == 12
    for face in faces:
        assert len(face) == 3
        assert all(0 <= index < 8 for index in face)
    target = tmp_path / "box.obj"
    e2e.gen_obj(target)
    lines = target.read_text(encoding="utf-8").splitlines()
    assert sum(line.startswith("v ") for line in lines) == 8
    assert sum(line.startswith("f ") for line in lines) == 12
    assert "o e2e_box" in lines
    # OBJ face indices are 1-based; the GLB writer keeps using the 0-based cube_geometry() faces.
    face_indices = [
        [int(token) for token in line.split()[1:4]] for line in lines if line.startswith("f ")
    ]
    assert all(len(face) == 3 for face in face_indices)
    assert all(1 <= index <= 8 for face in face_indices for index in face)
    assert face_indices[0] == [1, 2, 3]
    assert min(index for face in faces for index in face) == 0


def test_vector_and_tiles_inputs(e2e, tmp_path: Path) -> None:
    e2e.gen_vector_inputs(tmp_path)
    buildings = json.loads((tmp_path / "white_model" / "buildings.geojson").read_text("utf-8"))
    assert buildings["type"] == "FeatureCollection"
    heights = [item["properties"]["height"] for item in buildings["features"]]
    assert len(heights) >= 2 and all(value > 0 for value in heights)
    for feature in buildings["features"]:
        ring = feature["geometry"]["coordinates"][0]
        assert ring[0] == ring[-1] and len(ring) >= 4
    parcels = json.loads((tmp_path / "vector" / "parcels.geojson").read_text("utf-8"))
    assert all(feature["properties"]["name"] for feature in parcels["features"])

    e2e.gen_tiles3d_samples(tmp_path)
    for name in ("sample_a", "sample_b"):
        directory = tmp_path / "tiles3d" / name
        tileset = json.loads((directory / "tileset.json").read_text("utf-8"))
        assert tileset["asset"]["version"] == "1.0"
        region = tileset["root"]["boundingVolume"]["region"]
        west, south, east, north = region[:4]
        assert -math.pi <= west < east <= math.pi
        assert -math.pi / 2 <= south < north <= math.pi / 2
        assert tileset["root"]["content"]["uri"] == "tile.b3dm"
        assert (directory / "tile.b3dm").read_bytes()[:4] == b"b3dm"


def test_tiles_package_inputs_roundtrip(e2e, tmp_path: Path) -> None:
    e2e.gen_tiles_package_inputs(tmp_path)
    base = tmp_path / "tiles_package"
    with zipfile.ZipFile(base / "tiles_xyz.zip") as archive:
        names = sorted(archive.namelist())
    assert names == [
        "0/0/0.png",
        "1/0/0.png",
        "1/0/1.png",
        "1/1/0.png",
        "1/1/1.png",
    ]
    for name in names:
        assert (base / "tiles_xyz" / name).is_file()

    connection = sqlite3.connect(base / "tiles.mbtiles")
    try:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {"metadata", "tiles"} <= tables
        metadata = dict(connection.execute("SELECT name, value FROM metadata").fetchall())
        assert metadata["format"] == "png"
        assert metadata["scheme"] == "tms"
        assert connection.execute("SELECT count(*) FROM tiles").fetchone()[0] == 5
        rows = connection.execute(
            "SELECT zoom_level, tile_column, tile_row FROM tiles "
            "WHERE zoom_level = 1 ORDER BY tile_row"
        ).fetchall()
        assert sorted(row[2] for row in rows) == [0, 0, 1, 1]
    finally:
        connection.close()


def test_las_input(e2e, tmp_path: Path) -> None:
    laspy = pytest.importorskip("laspy")
    target = tmp_path / "points.las"
    e2e.gen_las(target)
    cloud = laspy.read(target)
    assert len(cloud.points) == 3000
    assert cloud.header.point_format.id == 3
    assert float(cloud.x.min()) >= 116.38 and float(cloud.x.max()) <= 116.41
    assert float(cloud.y.min()) >= 39.89 and float(cloud.y.max()) <= 39.92
    assert float(cloud.z.max()) > float(cloud.z.min())
    assert hasattr(cloud, "red") and hasattr(cloud, "blue")


# ---------------------------------------------------------------------------
# verification helpers
# ---------------------------------------------------------------------------
def test_validate_bbox(e2e) -> None:
    errors: list[str] = []
    e2e.validate_bbox(None, label="x", errors=errors)
    assert errors == []
    e2e.validate_bbox([116.3, 39.8, 116.5, 39.95], label="x", errors=errors)
    assert errors == []
    e2e.validate_bbox([117.0, 39.8, 116.3, 39.95], label="x", errors=errors)
    assert errors and "longitude" in errors[0]
    errors.clear()
    e2e.validate_bbox([116.3, 40.0, 116.5, 39.9], label="x", errors=errors)
    assert errors and "latitude" in errors[0]
    errors.clear()
    e2e.validate_bbox("116,39,117,40", label="x", errors=errors)
    assert errors


def test_collect_output_files_excludes_task_meta(e2e, tmp_path: Path) -> None:
    output = tmp_path / "outputs" / "tiles3d" / "e2e_v19_run_key"
    (output / "tiles").mkdir(parents=True)
    (output / "tileset.json").write_text("{}", encoding="utf-8")
    (output / "tiles" / "0.b3dm").write_bytes(b"b3dm")
    (output / "task-meta.json").write_text("{}", encoding="utf-8")
    errors: list[str] = []
    files = e2e.collect_output_files(output, errors)
    assert errors == []
    assert files == {"tiles/0.b3dm": 4, "tileset.json": 2}


def test_read_env_file_parsing(e2e, tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "# comment",
                "DB_HOST=127.0.0.1",
                "DB_PASSWORD='p@ss=word'",
                'S3_SECRET_KEY="quoted"',
                "EMPTY=",
                "NO_EQUALS_LINE",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    values = e2e.read_env_file(env_file)
    assert values["DB_HOST"] == "127.0.0.1"
    assert values["DB_PASSWORD"] == "p@ss=word"
    assert values["S3_SECRET_KEY"] == "quoted"
    assert values["EMPTY"] == ""
    assert "NO_EQUALS_LINE" not in values
    assert e2e.read_env_file(tmp_path / "missing.env") == {}


def test_result_key_contract_constants(e2e) -> None:
    required = set(e2e.REQUIRED_RESULT_KEYS)
    # Fields agreed with the controller/lead for result_json and mirrored in task-meta.json.
    assert {
        "success",
        "toolType",
        "jobId",
        "taskName",
        "outputDir",
        "generatedAt",
        "durationMs",
        "inputMode",
        "srid",
        "bbox",
        "files",
        "fileCount",
        "totalBytes",
        "taskMeta",
        "registered",
        "datasetId",
        "artifactKey",
        "bucket",
        "prefix",
        "summary",
        "warnings",
    } <= required
    assert set(e2e.TASK_META_EXTRA_KEYS) == {
        "schemaVersion",
        "inputs",
        "parameters",
        "coordinateSystem",
    }
