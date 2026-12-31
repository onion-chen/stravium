"""v1.13 数据工坊集成辅助测试（不依赖 PostgreSQL/S3/Docker）。

覆盖 ``scripts/e2e_toolbox.py`` 中可离线验证的部分：17 个现行工具的任务目录/注册映射、
输入数据生成器（GeoJSON/OBJ/GLB+b3dm/LAS/ZIP/MBTiles、多幅栅格与黑边栅格）与校验辅助
函数。依赖真实 GDAL CLI 的生成器用例在缺少 GDAL 时自动跳过。真实端到端执行由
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
# Retired in v1.13: handlers stay registered for historical retries only, not in the catalog.
RETIRED_JOB_TYPES = {
    "toolbox_imagery_mosaic",
    "toolbox_imagery_clip",
    "toolbox_imagery_nodata",
}
RETIRED_TOOL_KEYS = {
    "imagery_mosaic",
    "imagery_clip",
    "imagery_nodata",
    "imagery_mosaic_geotiff",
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
    assert len(e2e.MAIN_TOOLS) == 17
    assert len(e2e.MAIN_TOOL_KEYS) == 17
    assert len(e2e.EXTRA_TOOL_KEYS) == 8
    assert len(e2e.ALL_TOOLS) == 25
    assert e2e.ALL_TOOLS == e2e.MAIN_TOOL_KEYS + e2e.EXTRA_TOOL_KEYS
    assert not (set(e2e.MAIN_TOOL_KEYS) & set(e2e.EXTRA_TOOL_KEYS))
    assert set(e2e.EXTRA_JOB_DEFS) == set(e2e.EXTRA_TOOL_KEYS)
    assert not (RETIRED_TOOL_KEYS & set(e2e.ALL_TOOLS))
    # JOB_DEFS holds every main operator (OSGB is optional) plus the tiles_package_mb_zip extra.
    assert set(e2e.MAIN_TOOL_KEYS) - {"osgb"} <= set(e2e.JOB_DEFS)
    assert set(e2e.JOB_DEFS) - set(e2e.MAIN_TOOL_KEYS) <= set(e2e.EXTRA_TOOL_KEYS)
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
    for key, spec in e2e.EXTRA_JOB_DEFS.items():
        assert key in e2e.EXTRA_TOOL_KEYS, key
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
    assert e2e.OSGB_DEF["job_type"] == "toolbox_osgb_3dtiles"
    assert e2e.FAILURE_DEF["job_type"] == "toolbox_white_model_3dtiles"
    # The 17 active operators are all represented, with OSGB kept optional.
    main_types = {e2e.JOB_DEFS[key]["job_type"] for key in e2e.MAIN_TOOLS if key in e2e.JOB_DEFS}
    assert main_types == ALL_JOB_TYPES - {"toolbox_osgb_3dtiles"}
    covered_types = {
        spec["job_type"]
        for spec in [*e2e.JOB_DEFS.values(), *e2e.EXTRA_JOB_DEFS.values(), e2e.OSGB_DEF]
    }
    assert covered_types == ALL_JOB_TYPES
    retired_in_defs = {
        spec["job_type"]
        for spec in [*e2e.JOB_DEFS.values(), *e2e.EXTRA_JOB_DEFS.values(), e2e.OSGB_DEF]
    } & RETIRED_JOB_TYPES
    assert not retired_in_defs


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
        "toolbox_terrain_tiles": "terrain",
        "toolbox_terrain_mosaic": "terrain",
        "toolbox_dem_contour": "vector",
        "toolbox_vector_tiles": "vector",
        "toolbox_vector_simplify": "vector",
        "toolbox_reproject": "vector",
        "toolbox_format_convert": "vector",
    }
    # v1.13: the output-category table matches exactly the 17 active console tools.
    assert set(e2e.OUTPUT_CATEGORIES) == ALL_JOB_TYPES
    assert len(e2e.OUTPUT_CATEGORIES) == 17
    assert not (RETIRED_JOB_TYPES & set(e2e.OUTPUT_CATEGORIES))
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
        "operation": "custom",
        "maskPath": "{INPUTS_REL}/imagery/mask.geojson",
        "minZoom": 0,
    }
    resolved = e2e.resolve_params(params, "inputs/e2e_v20_demo")
    assert resolved["maskPath"] == "inputs/e2e_v20_demo/imagery/mask.geojson"
    assert resolved["operation"] == "custom" and resolved["minZoom"] == 0
    # The catalog definition must stay reusable across runs.
    assert params["maskPath"] == "{INPUTS_REL}/imagery/mask.geojson"
    # v1.13: imagery_mosaic/clip/nodata are retired; imagery_tiles is the imagery main job and
    # the multi-input/4326/nodataColor coverage lives in the EXTRA_JOB_DEFS variant.
    assert e2e.JOB_DEFS["imagery_tiles"]["kind"] == "imagery_tiles"
    assert e2e.JOB_DEFS["terrain_mosaic"]["kind"] == "toolbox_prefix"
    multi = e2e.EXTRA_JOB_DEFS["imagery_tiles_multi_4326"]
    assert multi["kind"] == "imagery_tiles"
    assert e2e.resolve_params(multi["params"], "inputs/e2e_v20_demo") == multi["params"]
    assert e2e.EXTRA_JOB_DEFS["terrain_rgb"]["kind"] == "terrain_root"
    assert e2e.EXTRA_JOB_DEFS["terrain_rgb"]["register"] is False


def test_imagery_tiles_defs_and_derived_srid(e2e) -> None:
    main = e2e.JOB_DEFS["imagery_tiles"]
    assert main["job_type"] == "toolbox_imagery_tiles"
    assert main["kind"] == "imagery_tiles"
    assert main["register"] is True
    assert main["inputs"] == ["imagery/beijing_rgb.tif"]
    assert main["params"]["minZoom"] == 0 and main["params"]["maxZoom"] == 2
    assert main["params"]["tileSrid"] == 3857
    assert main["params"]["nodataColor"] == ""
    assert main["params"]["nodataTolerance"] == 5

    multi = e2e.EXTRA_JOB_DEFS["imagery_tiles_multi_4326"]
    assert multi["job_type"] == "toolbox_imagery_tiles"
    assert multi["category"] == "imagery"
    assert multi["kind"] == "imagery_tiles"
    assert multi["register"] is True
    assert multi["inputs"] == ["imagery/beijing_rgb_border.tif", "imagery/beijing_rgb_2.tif"]
    assert multi["params"] == {
        "minZoom": 0,
        "maxZoom": 1,
        "tileSrid": 4326,
        "format": "png",
        "outputPackage": "directory",
        "resampling": "bilinear",
        "nodataColor": "#000000",
        "nodataTolerance": 5,
    }
    # The console pre-creates registered derived datasets from tileSrid/targetSrid (else 4326),
    # so the script must mirror that before the Worker writes back result_json.srid.
    assert e2e.derived_dataset_srid(main, main["params"]) == 3857
    assert e2e.derived_dataset_srid(multi, multi["params"]) == 4326
    assert e2e.derived_dataset_srid({"job_type": "toolbox_imagery_tiles"}, {}) == 3857
    reproject = e2e.JOB_DEFS["reproject_vector"]
    assert e2e.derived_dataset_srid(reproject, reproject["params"]) == 4490
    raster_reproject = e2e.EXTRA_JOB_DEFS["reproject_raster"]
    assert e2e.derived_dataset_srid(raster_reproject, raster_reproject["params"]) == 3857
    raster_convert = e2e.EXTRA_JOB_DEFS["format_convert_raster"]
    assert e2e.derived_dataset_srid(raster_convert, raster_convert["params"]) == 4326
    assert e2e.derived_dataset_srid({"job_type": "toolbox_white_model_3dtiles"}, {}) == 4326


def test_worker_preflight_requires_v113_taxonomy(e2e) -> None:
    assert len(e2e.TOOLBOX_ACTIVE_JOB_TYPES) == 17
    assert len(set(e2e.TOOLBOX_ACTIVE_JOB_TYPES)) == 17
    assert set(e2e.TOOLBOX_ACTIVE_JOB_TYPES) == ALL_JOB_TYPES
    script = e2e.worker_probe_script()
    compile(script, "<worker-preflight>", "exec")
    assert "build_default_registry" in script
    assert "TOOLBOX_LEGACY_JOB_TYPES" in script
    assert "len(legacy) == 6" in script
    for job_type in ALL_JOB_TYPES:
        assert job_type in script, job_type
    for retired in RETIRED_JOB_TYPES:
        assert retired not in script, retired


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


def test_generated_imagery_inputs_cover_multi_and_border(
    e2e, gdal_bin_dir: Path, tmp_path: Path
) -> None:
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    from PIL import Image

    e2e.gen_raster_inputs(tmp_path, str(gdal_bin_dir), ENV)
    imagery = tmp_path / "imagery"
    for name in ("beijing_rgb.tif", "beijing_rgb_2.tif", "beijing_rgb_border.tif"):
        path = imagery / name
        assert path.is_file(), name
        assert path.stat().st_size > 0, name
    for scratch in ("_rgb.png", "_rgb_2.png", "_rgb_border.png"):
        assert not (imagery / scratch).exists(), scratch
    # The multi-input/4326 variant needs a pure-black outer frame for nodataColor (#000000).
    with Image.open(imagery / "beijing_rgb_border.tif") as image:
        rgb = image.convert("RGB")
        assert rgb.size == (160, 160)
        for point in ((0, 0), (159, 0), (0, 159), (159, 159), (10, 80), (80, 10)):
            assert rgb.getpixel(point) == (0, 0, 0), point
        assert rgb.getpixel((80, 80)) != (0, 0, 0)
    # beijing_rgb.tif and beijing_rgb_2.tif overlap in longitude (116.395..116.405) so the
    # VRT merge has a real overlap rather than two disjoint rasters.
    assert (tmp_path / "terrain" / "beijing_dem.tif").is_file()
    assert (tmp_path / "terrain" / "beijing_dem_2.tif").is_file()
    assert not (tmp_path / "terrain" / "_dem.vrt").exists()
    assert not (tmp_path / "terrain" / "_dem.raw").exists()


def test_gen_only_runs_offline_and_creates_data_dir(e2e, tmp_path: Path, monkeypatch) -> None:
    data_dir = tmp_path / "work" / "toolbox"
    generated: dict[str, Path] = {}

    def fake_generate_inputs(root: Path, *, gdal_dir: str | None, env: dict[str, str]) -> None:
        assert gdal_dir is None  # no --gdal-bin-dir passed
        assert isinstance(env, dict)
        generated["root"] = root
        root.mkdir(parents=True, exist_ok=True)
        (root / "marker.txt").write_text("ok", encoding="utf-8")

    def fail_connect(_env: dict[str, str]):
        pytest.fail("--gen-only must not connect to PostgreSQL")

    state_file = tmp_path / "e2e_toolbox_last.json"
    monkeypatch.setattr(e2e, "generate_inputs", fake_generate_inputs)
    monkeypatch.setattr(e2e, "connect_db", fail_connect)
    monkeypatch.setattr(e2e, "STATE_FILE", state_file)

    exit_code = e2e.main(["--gen-only", "--data-dir", str(data_dir), "--run-id", "offline"])
    assert exit_code == 0
    assert generated["root"] == data_dir / "inputs" / "e2e_v20_offline"
    assert (generated["root"] / "marker.txt").is_file()
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert state["run_id"] == "offline"
    assert state["data_dir"] == str(data_dir)
    assert state["inputs_rel"] == "inputs/e2e_v20_offline"


@pytest.mark.parametrize("key", ["imagery_mosaic", "imagery_clip", "imagery_nodata"])
def test_retired_imagery_job_keys_are_rejected(e2e, tmp_path: Path, monkeypatch, key: str) -> None:
    monkeypatch.setattr(
        e2e, "generate_inputs", lambda *args, **kwargs: pytest.fail("must not generate inputs")
    )
    monkeypatch.setattr(
        e2e, "connect_db", lambda *args, **kwargs: pytest.fail("must not connect to PostgreSQL")
    )
    with pytest.raises(SystemExit, match="unknown job keys"):
        e2e.main(["--gen-only", "--data-dir", str(tmp_path), "--run-id", "x", "--only", key])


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
