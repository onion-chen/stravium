#!/usr/bin/env python3
"""gis-processor v1.13 data-workshop end-to-end driver (local integration environment).

What it does
------------
1. Generates minimal, self-contained inputs for the 17 active single-purpose
   ``toolbox_*`` operators under ``<dataDir>/inputs/e2e_v20_<runId>/`` (GeoJSON, OBJ,
   GLB/b3dm, LAS, GeoTIFF/DEM, XYZ tiles ZIP/MBTiles, optional OSGB sample).
   Imagery inputs include a second overlapping raster and a black-bordered raster used
   by the multi-input / 4326 / ``nodataColor`` slicing variant.
2. Submits tasks directly into ``gis_core.gis_jobs`` (queue ``heavy``) plus the derived
   ``gis_core.gis_datasets`` row when ``registerAsDataset=true``. This mirrors what
   ``gis-console-server`` writes (dataDir/outputDir/inputPaths/registerAsDataset/
   targetDatasetId), without needing console admin credentials.
3. Polls the jobs until terminal, then verifies:
   - ``result_json`` is non-empty, has the agreed fields and matches ``task-meta.json``;
   - ``<dataDir>/<outputDir>`` exists and its files match ``result_json.files``;
   - when registered: S3 objects/keys/sizes match the product list (``task-meta.json`` excluded),
     the bucket/prefix/artifactKey follow the registration mapping, and the derived dataset is
     ``ready`` with matching artifact_key/bbox/meta_json; when not registered: no dataset row,
     no S3 upload, ``datasetId`` is null;
   - optional failure check: a task that fails marks its derived dataset ``failed``.

It never restarts containers, never writes ``.env`` and never prints DB/S3 secrets.
Run it with the repository virtualenv (``.venv\\Scripts\\python.exe scripts\\e2e_toolbox.py``).
The old Worker must have been replaced by the v1.13 Worker before submitting: the script
aborts unless the running ``gis-processor`` container has the toolbox env and exposes all
17 active toolbox handlers (the 6 legacy composite operators remain registered only for
historical retries; ``toolbox_imagery_mosaic``/``clip``/``nodata`` are no longer active).

``--gen-only`` is fully offline: it only needs the Python venv and the GDAL CLI, never
PostgreSQL, S3 or Docker, and creates ``dataDir`` when it does not exist yet. The
``e2e_v20`` run prefix is kept stable so ``--cleanup``/``--cleanup-only`` still finds
earlier runs.

Examples
--------
    .venv\\Scripts\\python.exe scripts\\e2e_toolbox.py --gen-only
    .venv\\Scripts\\python.exe scripts\\e2e_toolbox.py --gen-only --data-dir work\\e2e_data
    .venv\\Scripts\\python.exe scripts\\e2e_toolbox.py                 # generate + submit + verify
    .venv\\Scripts\\python.exe scripts\\e2e_toolbox.py --only white_model,pointcloud,terrain
    .venv\\Scripts\\python.exe scripts\\e2e_toolbox.py --cleanup       # run, then remove e2e data
    .venv\\Scripts\\python.exe scripts\\e2e_toolbox.py --cleanup-only  # remove previous e2e data
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "console-server" / "data" / "toolbox"
STATE_FILE = REPO_ROOT / "work" / "e2e_toolbox_last.json"
REPORT_DIR = REPO_ROOT / "work"

RUN_PREFIX = "e2e_v20"  # stable prefix: --cleanup/--cleanup-only also match earlier runs
# The 17 active single-purpose toolbox handlers of the v1.13 catalog (6 groups / 17 tools).
# Kept in sync with the console ToolboxCatalog and the Worker's TOOLBOX_ACTIVE_JOB_TYPES;
# the 3 retired imaging tools (mosaic/clip/nodata) are legacy-only and not exercised here.
TOOLBOX_ACTIVE_JOB_TYPES: tuple[str, ...] = (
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
)
TOOLBOX_LEGACY_COUNT = 6  # retired toolbox handlers kept only for retrying historical jobs
MAIN_TOOL_KEYS = [
    "white_model",
    "model_to_3dtiles",
    "model_convert",
    "pointcloud",
    "osgb",
    "transform",
    "merge",
    "compress",
    "tiles_package_zip_dir",
    "imagery_tiles",
    "terrain_tiles",
    "terrain_mosaic",
    "dem_contour",
    "vector_tiles",
    "vector_simplify",
    "reproject_vector",
    "format_convert_vector",
]
EXTRA_TOOL_KEYS = [
    "tiles_package_mb_zip",
    "terrain_rgb",
    "tiles_package_dir_mb",
    "imagery_tiles_multi_4326",
    "dem_contour_geojson",
    "vector_simplify_shp",
    "reproject_raster",
    "format_convert_raster",
]
ALL_TOOLS = MAIN_TOOL_KEYS + EXTRA_TOOL_KEYS
MAIN_TOOLS = set(MAIN_TOOL_KEYS)
# Console output categories (``outputs/<分类>/...``); dataset category is derived from these:
# tiles3d/postprocess -> model_3d, imagery -> imagery, terrain -> terrain, vector -> vector.
OUTPUT_CATEGORIES = {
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
    "toolbox_reproject": "vector",  # spec.output_category overrides for raster inputs
    "toolbox_format_convert": "vector",  # overridden to "imagery" when dataKind=raster
}

REQUIRED_RESULT_KEYS = [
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
]
TASK_META_EXTRA_KEYS = ["schemaVersion", "inputs", "parameters", "coordinateSystem"]
XYZ_TILE_RE = re.compile(r"^\d+/\d+/\d+\.(?:png|webp|jpg|jpeg|pbf|terrain)$", re.IGNORECASE)

# Registration categories follow the console mapping: outputs/<category> -> dataset category.
# tiles3d/postprocess -> model_3d, imagery -> imagery, terrain -> terrain, vector -> vector.
JOB_DEFS: dict[str, dict[str, Any]] = {
    "white_model": {
        "job_type": "toolbox_white_model_3dtiles",
        "category": "model_3d",
        "kind": "models_tileset",
        "register": True,
        "inputs": ["white_model/buildings.geojson"],
        "params": {
            "heightField": "height",
            "baseHeightField": "base",
            "heightScale": 1.0,
            "defaultHeight": 10.0,
            "color": "#E2E8F0",
            "textureMode": "none",
            "lodLevels": 2,
            "keepAttributes": True,
            "draco": False,
        },
    },
    "model_to_3dtiles": {
        "job_type": "toolbox_model_to_3dtiles",
        "category": "model_3d",
        "kind": "models_tileset",
        "register": False,
        "inputs": ["model/box.obj"],
        "params": {
            "lng": 116.395,
            "lat": 39.905,
            "alt": 0.0,
            "heading": 0.0,
            "pitch": 0.0,
            "roll": 0.0,
            "scale": 1.0,
            "upAxis": "Y",
            "draco": False,
            "textureFormat": "original",
            "simplifyRatio": 1.0,
        },
    },
    "model_convert": {
        "job_type": "toolbox_model_convert",
        "category": "model_3d",
        "kind": "toolbox_prefix",
        "register": True,
        "inputs": ["model/box.obj"],
        "params": {
            "targetFormat": "glb",
            "upAxis": "Y",
            "draco": False,
            "scale": 1.0,
        },
    },
    "pointcloud": {
        "job_type": "toolbox_pointcloud_3dtiles",
        "category": "model_3d",
        "kind": "models_tileset",
        "register": True,
        "inputs": ["pointcloud/points.las"],
        "params": {
            "maxPointsPerTile": 1000,
            "colorMode": "rgb",
            "geometricErrorScale": 1.0,
            "draco": False,
            "sourceSrid": 4326,
        },
    },
    "transform": {
        "job_type": "toolbox_3dtiles_transform",
        "category": "model_3d",
        "kind": "models_tileset",
        "register": True,
        "inputs": ["tiles3d/sample_a/tileset.json"],
        "params": {
            "mode": "offset",
            "offsetX": 10.0,
            "offsetY": 20.0,
            "offsetZ": 5.0,
            "heading": 5.0,
            "pitch": 0.0,
            "roll": 0.0,
            "scale": 1.0,
        },
    },
    "merge": {
        "job_type": "toolbox_3dtiles_merge",
        "category": "model_3d",
        "kind": "models_tileset",
        "register": True,
        "inputs": ["tiles3d/sample_a", "tiles3d/sample_b"],
        "params": {"geometricError": 16.0},
    },
    "compress": {
        "job_type": "toolbox_3dtiles_compress",
        "category": "model_3d",
        "kind": "models_tileset",
        "register": True,
        "inputs": ["tiles3d/sample_a"],
        "params": {
            "draco": True,
            "textureFormat": "webp",
            "upgradeTo11": True,
        },
    },
    "tiles_package_zip_dir": {
        "job_type": "toolbox_tiles_package",
        "category": "model_3d",
        "kind": "toolbox_prefix",
        "register": False,
        "inputs": ["tiles_package/tiles_xyz.zip"],
        "params": {"outputFormat": "directory", "tileScheme": "xyz", "imageFormat": "keep"},
    },
    "tiles_package_mb_zip": {
        "job_type": "toolbox_tiles_package",
        "category": "model_3d",
        "kind": "toolbox_prefix",
        "register": True,
        "inputs": ["tiles_package/tiles.mbtiles"],
        "params": {"outputFormat": "zip", "tileScheme": "xyz", "imageFormat": "keep"},
    },
    "imagery_tiles": {
        "job_type": "toolbox_imagery_tiles",
        "category": "imagery",
        "kind": "imagery_tiles",
        "register": True,
        "inputs": ["imagery/beijing_rgb.tif"],
        "params": {
            "minZoom": 0,
            "maxZoom": 2,
            # v1.13 defaults, always filled by the console: Web Mercator tiles, no nearblack.
            "tileSrid": 3857,
            "nodataColor": "",
            "nodataTolerance": 5,
            "format": "png",
            "outputPackage": "directory",
            "resampling": "bilinear",
        },
    },
    "terrain_tiles": {
        "job_type": "toolbox_terrain_tiles",
        "category": "terrain",
        "kind": "terrain_root",
        "register": True,
        "inputs": ["terrain/beijing_dem.tif"],
        "params": {
            "format": "quantized_mesh",
            "minZoom": 0,
            "maxZoom": 2,
            "vertexNormals": True,
            "waterMask": False,
            "outputPackage": "directory",
        },
    },
    "terrain_mosaic": {
        "job_type": "toolbox_terrain_mosaic",
        "category": "terrain",
        "kind": "toolbox_prefix",
        "register": True,
        "inputs": ["terrain/beijing_dem.tif", "terrain/beijing_dem_2.tif"],
        "params": {
            "resampling": "bilinear",
            "nodata": -9999.0,
        },
    },
    "dem_contour": {
        "job_type": "toolbox_dem_contour",
        "category": "vector",
        "kind": "toolbox_prefix",
        "register": True,
        "inputs": ["terrain/beijing_dem.tif"],
        "params": {
            "interval": 10.0,
            "elevationField": "elevation",
            "outputFormat": "gpkg",
        },
    },
    "vector_tiles": {
        "job_type": "toolbox_vector_tiles",
        "category": "vector",
        "kind": "toolbox_prefix",
        "register": True,
        "inputs": ["vector/parcels.geojson"],
        "params": {
            # The 200 m parcels are sub-pixel at z0..2, and GDAL MVT omits tiles without
            # renderable features; z10..12 keeps the MVT output non-empty while staying small.
            "minZoom": 10,
            "maxZoom": 12,
            "outputPackage": "mbtiles",
            "simplify": True,
        },
    },
    "vector_simplify": {
        "job_type": "toolbox_vector_simplify",
        "category": "vector",
        "kind": "toolbox_prefix",
        "register": True,
        "inputs": ["vector/parcels.geojson"],
        "params": {
            "tolerance": 0.0001,
            "preserveTopology": True,
            "outputFormat": "gpkg",
        },
    },
    "reproject_vector": {
        "job_type": "toolbox_reproject",
        "category": "vector",
        "kind": "toolbox_prefix",
        "register": True,
        "inputs": ["vector/parcels.geojson"],
        "params": {
            "targetSrid": 4490,
            "targetCrsName": "CGCS2000 国家大地坐标系 (EPSG:4490)",
            "resampling": "bilinear",
        },
    },
    "format_convert_vector": {
        "job_type": "toolbox_format_convert",
        "category": "vector",
        "kind": "toolbox_prefix",
        "register": True,
        "inputs": ["vector/parcels.geojson"],
        "params": {
            "dataKind": "vector",
            "targetFormat": "kml",
            "encoding": "UTF-8",
        },
    },
}

# 额外变体：同一批单职责工具的不同格式/打包/输入输出类别组合。
EXTRA_JOB_DEFS: dict[str, dict[str, Any]] = {
    "tiles_package_mb_zip": {
        "job_type": "toolbox_tiles_package",
        "category": "model_3d",
        "kind": "toolbox_prefix",
        "register": True,
        "inputs": ["tiles_package/tiles.mbtiles"],
        "params": {"outputFormat": "zip", "tileScheme": "xyz", "imageFormat": "keep"},
    },
    "terrain_rgb": {
        "job_type": "toolbox_terrain_tiles",
        "category": "terrain",
        "kind": "terrain_root",
        "register": False,
        "inputs": ["terrain/beijing_dem.tif"],
        "params": {
            "format": "terrain_rgb",
            "minZoom": 0,
            "maxZoom": 2,
            "vertexNormals": True,
            "waterMask": False,
            "outputPackage": "directory",
        },
    },
    "tiles_package_dir_mb": {
        "job_type": "toolbox_tiles_package",
        "category": "model_3d",
        "kind": "toolbox_prefix",
        "register": False,
        "inputs": ["tiles_package/tiles_xyz"],
        "params": {"outputFormat": "mbtiles", "tileScheme": "xyz", "imageFormat": "keep"},
    },
    # Multi-raster + WGS84 geodetic (4326) XYZ tiles with nearblack transparency: combines
    # ``inputPaths`` (black-bordered + overlapping east raster), ``tileSrid``, ``nodataColor``
    # and ``nodataTolerance`` in one registered job so the derived dataset srid is 4326.
    "imagery_tiles_multi_4326": {
        "job_type": "toolbox_imagery_tiles",
        "category": "imagery",
        "kind": "imagery_tiles",
        "register": True,
        "inputs": ["imagery/beijing_rgb_border.tif", "imagery/beijing_rgb_2.tif"],
        "params": {
            "minZoom": 0,
            "maxZoom": 1,
            "tileSrid": 4326,
            "format": "png",
            "outputPackage": "directory",
            "resampling": "bilinear",
            "nodataColor": "#000000",
            "nodataTolerance": 5,
        },
    },
    "dem_contour_geojson": {
        "job_type": "toolbox_dem_contour",
        "category": "vector",
        "kind": "toolbox_prefix",
        "register": False,
        "inputs": ["terrain/beijing_dem.tif"],
        "params": {
            "interval": 20.0,
            "elevationField": "height",
            "outputFormat": "geojson",
        },
    },
    "vector_simplify_shp": {
        "job_type": "toolbox_vector_simplify",
        "category": "vector",
        "kind": "toolbox_prefix",
        "register": False,
        "inputs": ["vector/parcels.geojson"],
        "params": {
            "tolerance": 0.0001,
            "preserveTopology": False,
            "outputFormat": "shp",
        },
    },
    "reproject_raster": {
        "job_type": "toolbox_reproject",
        "category": "imagery",
        "output_category": "imagery",
        "kind": "cog_tif",
        "register": True,
        "inputs": ["imagery/beijing_rgb.tif"],
        "params": {
            "targetSrid": 3857,
            "targetCrsName": "WGS 84 / Pseudo-Mercator (EPSG:3857)",
            "resampling": "nearest",
        },
    },
    "format_convert_raster": {
        "job_type": "toolbox_format_convert",
        "category": "imagery",
        "output_category": "imagery",
        "kind": "cog_tif",
        "register": True,
        "inputs": ["imagery/beijing_rgb.tif"],
        "params": {
            "dataKind": "raster",
            "targetFormat": "cog",
            "encoding": "UTF-8",
        },
    },
}

OSGB_DEF: dict[str, Any] = {
    "job_type": "toolbox_osgb_3dtiles",
    "category": "model_3d",
    "kind": "models_tileset",
    "register": True,
    "inputs": ["osgb"],
    "params": {
        "lng": 116.395,
        "lat": 39.905,
        "alt": 0.0,
        "sourceSrid": 4490,
        "draco": False,
        "textureFormat": "webp",
        "rebuildTopLod": True,
        "maxConcurrency": 2,
    },
}

FAILURE_DEF: dict[str, Any] = {
    "job_type": "toolbox_white_model_3dtiles",
    "category": "model_3d",
    "kind": "toolbox_prefix",
    "register": True,
    "inputs": ["white_model/buildings.geojson"],
    # heightField is required: omitting it must fail the task and its derived dataset.
    "params": {"textureMode": "none", "lodLevels": 2},
}

# Optional dataset-input mode checks (non-registering; the source datasets are only read):
# - dataset_reproject: existing ready vector dataset 40 (raw_key in gis-raw) -> GPKG (EPSG:4490);
# - dataset_transform: existing ready model_3d dataset 138 (raw ZIP) -> rewritten root transform.
# The verifier checks result_json.inputMode=dataset, task-meta inputs[0].source=dataset and that the
# source dataset row (status/artifact_key/bbox/srid/meta_json/updated_at) is unchanged.
DATASET_JOB_DEFS: dict[str, dict[str, Any]] = {
    "dataset_reproject": {
        "job_type": "toolbox_reproject",
        "category": "vector",
        "kind": "toolbox_prefix",
        "register": False,
        "input_mode": "dataset",
        "source_dataset_id": 40,
        "inputs": [],
        "params": {
            "targetSrid": 4490,
            "resampling": "bilinear",
        },
    },
    "dataset_transform": {
        "job_type": "toolbox_3dtiles_transform",
        "category": "model_3d",
        "kind": "models_tileset",
        "register": False,
        "input_mode": "dataset",
        "source_dataset_id": 138,
        "inputs": [],
        "params": {
            "mode": "offset",
            "offsetX": 5.0,
            "offsetY": 0.0,
            "offsetZ": 0.0,
            "heading": 0.0,
            "pitch": 0.0,
            "roll": 0.0,
            "scale": 1.0,
        },
    },
}


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------
def log(message: str) -> None:
    print(f"[e2e {datetime.now().strftime('%H:%M:%S')}] {message}", flush=True)


def output_category_for(
    job_type: str, params: dict[str, Any], spec: dict[str, Any] | None = None
) -> str:
    """Mirror the console's ``outputs/<分类>/`` allocation for a toolbox job."""
    if spec is not None and isinstance(spec.get("output_category"), str):
        return spec["output_category"]
    if job_type == "toolbox_format_convert" and (
        str(params.get("dataKind", "vector")).lower() == "raster"
    ):
        return "imagery"
    return OUTPUT_CATEGORIES.get(job_type, "vector")


def resolve_params(params: dict[str, Any], inputs_rel: str) -> dict[str, Any]:
    """Resolve the ``{INPUTS_REL}`` placeholder used by dataDir-relative tool params."""
    resolved: dict[str, Any] = {}
    for key, value in params.items():
        if isinstance(value, str) and "{INPUTS_REL}" in value:
            resolved[key] = value.replace("{INPUTS_REL}", inputs_rel)
        else:
            resolved[key] = value
    return resolved


def derived_dataset_srid(spec: dict[str, Any], params: dict[str, Any]) -> int:
    """Mirror the srid the console pre-creates the derived dataset with.

    ``ToolboxServiceImpl`` starts from 4326 and overrides it when a reproject job carries an
    integer ``targetSrid`` or an imagery-tiles job carries an integer ``tileSrid`` (the console
    fills ``tileSrid=3857`` first, so the main imagery job is pre-created with 3857 as well).
    """
    job_type = spec.get("job_type")
    if job_type == "toolbox_imagery_tiles":
        value = params.get("tileSrid", 3857)
    elif job_type == "toolbox_reproject":
        value = params.get("targetSrid", 4326)
    else:
        return 4326
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 4326


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def rect(lon: float, lat: float, width: float, height: float) -> list[list[float]]:
    """Counter-clockwise rectangle ring (closed) in WGS84 degrees."""
    return [
        [lon, lat],
        [lon + width, lat],
        [lon + width, lat + height],
        [lon, lat + height],
        [lon, lat],
    ]


def find_gdal_tool(name: str, explicit_dir: str | None, env: dict[str, str]) -> str:
    candidates: list[Path] = []
    for raw in (explicit_dir, env.get("GDAL_BIN_DIR", "")):
        if raw:
            candidates.append(Path(raw))
    for directory in candidates:
        for filename in (f"{name}.exe", name):
            candidate = directory / filename
            if candidate.is_file():
                return str(candidate)
    found = shutil.which(name)
    if found:
        return found
    raise RuntimeError(
        f"GDAL tool {name!r} was not found. Pass --gdal-bin-dir or set GDAL_BIN_DIR."
    )


def run_cmd(args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    if check and completed.returncode != 0:
        raise RuntimeError(
            f"command failed ({completed.returncode}): {' '.join(args)}\n"
            f"stdout: {completed.stdout[-1500:]}\nstderr: {completed.stderr[-1500:]}"
        )
    return completed


# ---------------------------------------------------------------------------
# input generators
# ---------------------------------------------------------------------------
AREA = {"w": 116.385, "s": 39.900, "e": 116.405, "n": 39.915}


def gen_vector_inputs(root: Path) -> None:
    buildings = {
        "type": "FeatureCollection",
        "name": "e2e_v20_buildings",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "B1", "height": 12.5, "base": 0.0, "floors": 4},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [rect(116.3905, 39.9055, 0.0009, 0.0007)],
                },
            },
            {
                "type": "Feature",
                "properties": {"name": "B2", "height": 30.0, "base": 0.0, "floors": 10},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [rect(116.3918, 39.9058, 0.0010, 0.0008)],
                },
            },
            {
                "type": "Feature",
                "properties": {"name": "B3", "height": 18.0, "base": 4.0, "floors": 6},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [rect(116.3932, 39.9054, 0.0008, 0.0007)],
                },
            },
        ],
    }
    write_json(root / "white_model" / "buildings.geojson", buildings)

    parcels = {
        "type": "FeatureCollection",
        "name": "e2e_v20_parcels",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": [
            {
                "type": "Feature",
                "properties": {"name": "东城地块", "kind": "residential", "code": "P1"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [rect(116.3902, 39.9068, 0.0022, 0.0016)],
                },
            },
            {
                "type": "Feature",
                "properties": {"name": "西城地块", "kind": "commercial", "code": "P2"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [rect(116.3930, 39.9070, 0.0018, 0.0012)],
                },
            },
            {
                "type": "Feature",
                "properties": {"name": "朝阳地块", "kind": "park", "code": "P3"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [rect(116.3955, 39.9050, 0.0025, 0.0018)],
                },
            },
        ],
    }
    write_json(root / "vector" / "parcels.geojson", parcels)


def cube_geometry() -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    vertices = [
        (-10.0, 0.0, -10.0),
        (10.0, 0.0, -10.0),
        (10.0, 0.0, 10.0),
        (-10.0, 0.0, 10.0),
        (-10.0, 20.0, -10.0),
        (10.0, 20.0, -10.0),
        (10.0, 20.0, 10.0),
        (-10.0, 20.0, 10.0),
    ]
    faces_1 = [
        (1, 2, 3),
        (1, 3, 4),  # bottom (-Y)
        (5, 8, 7),
        (5, 7, 6),  # top (+Y)
        (4, 3, 7),
        (4, 7, 8),  # front (+Z)
        (2, 1, 5),
        (2, 5, 6),  # back (-Z)
        (3, 2, 6),
        (3, 6, 7),  # right (+X)
        (1, 4, 8),
        (1, 8, 5),  # left (-X)
    ]
    faces = [(a - 1, b - 1, c - 1) for a, b, c in faces_1]
    return vertices, faces


def gen_obj(path: Path) -> None:
    vertices, faces = cube_geometry()
    lines = ["# e2e_v20 cube (metres, Y-up)", "o e2e_box"]
    lines += [f"v {x:.3f} {y:.3f} {z:.3f}" for x, y, z in vertices]
    lines += ["s off"]
    # OBJ face indices are 1-based; cube_geometry() stays 0-based for the GLB/GLTF writer.
    lines += [f"f {a + 1} {b + 1} {c + 1}" for a, b, c in faces]
    write_text(path, "\n".join(lines) + "\n")


def build_glb_cube() -> bytes:
    vertices, faces = cube_geometry()
    positions = b"".join(struct.pack("<3f", *vertex) for vertex in vertices)
    indices = b"".join(struct.pack("<H", index) for face in faces for index in face)
    bin_chunk = positions + indices
    while len(bin_chunk) % 4:
        bin_chunk += b"\x00"
    xs = [v[0] for v in vertices]
    ys = [v[1] for v in vertices]
    zs = [v[2] for v in vertices]
    gltf = {
        "asset": {"version": "2.0", "generator": "gis-processor-e2e"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "e2e_box"}],
        "materials": [
            {
                "name": "e2e_material",
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.82, 0.86, 0.92, 1.0],
                    "metallicFactor": 0.0,
                    "roughnessFactor": 0.9,
                },
            }
        ],
        "meshes": [
            {
                "name": "e2e_box",
                "primitives": [
                    {"attributes": {"POSITION": 0}, "indices": 1, "material": 0, "mode": 4}
                ],
            }
        ],
        "buffers": [{"byteLength": len(bin_chunk)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(positions), "target": 34962},
            {
                "buffer": 0,
                "byteOffset": len(positions),
                "byteLength": len(indices),
                "target": 34963,
            },
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(vertices),
                "type": "VEC3",
                "min": [min(xs), min(ys), min(zs)],
                "max": [max(xs), max(ys), max(zs)],
            },
            {
                "bufferView": 1,
                "componentType": 5123,
                "count": len(indices) // 2,
                "type": "SCALAR",
            },
        ],
    }
    json_chunk = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(json_chunk) % 4:
        json_chunk += b" "
    total = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    glb = struct.pack("<4sII", b"glTF", 2, total)
    glb += struct.pack("<I4s", len(json_chunk), b"JSON") + json_chunk
    glb += struct.pack("<I4s", len(bin_chunk), b"BIN\x00") + bin_chunk
    return glb


def build_b3dm_cube() -> bytes:
    glb = build_glb_cube()
    feature_table = b'{"BATCH_LENGTH":0}'
    while (28 + len(feature_table)) % 8:
        feature_table += b" "
    total = 28 + len(feature_table) + len(glb)
    while total % 8:
        total += 1
    header = struct.pack("<4sIIIIII", b"b3dm", 1, total, len(feature_table), 0, 0, 0)
    payload = header + feature_table + glb
    if len(payload) < total:
        payload += b"\x00" * (total - len(payload))
    return payload


def gen_tiles3d_samples(root: Path) -> None:
    b3dm = build_b3dm_cube()
    regions = {
        "sample_a": (116.390, 39.900, 116.400, 39.910),
        "sample_b": (116.400, 39.900, 116.410, 39.910),
    }
    for name, (west, south, east, north) in regions.items():
        directory = root / "tiles3d" / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "tile.b3dm").write_bytes(b3dm)
        tileset = {
            "asset": {"version": "1.0", "generator": "gis-processor-e2e"},
            "geometricError": 32.0,
            "root": {
                "boundingVolume": {
                    "region": [
                        math.radians(west),
                        math.radians(south),
                        math.radians(east),
                        math.radians(north),
                        0.0,
                        100.0,
                    ]
                },
                "geometricError": 8.0,
                "refine": "REPLACE",
                "content": {"uri": "tile.b3dm"},
            },
        }
        write_json(directory / "tileset.json", tileset)


def gen_las(path: Path) -> None:
    import laspy
    import numpy as np

    rng = np.random.default_rng(20261227)
    count = 3000
    lon = 116.390 + rng.random(count) * 0.010
    lat = 39.902 + rng.random(count) * 0.008
    alt = 30.0 + 18.0 * np.sin((lon - 116.390) * 420.0) + 6.0 * np.cos((lat - 39.902) * 520.0)
    header = laspy.LasHeader(point_format=3, version="1.2")
    header.scales = np.array([1e-7, 1e-7, 0.01])
    header.offsets = np.array([116.39, 39.90, 0.0])
    las = laspy.LasData(header)
    las.x = lon
    las.y = lat
    las.z = alt
    las.red = rng.integers(0, 65535, count, dtype=np.uint16)
    las.green = rng.integers(0, 65535, count, dtype=np.uint16)
    las.blue = rng.integers(0, 65535, count, dtype=np.uint16)
    path.parent.mkdir(parents=True, exist_ok=True)
    las.write(str(path))


def make_png_bytes(color: tuple[int, int, int], size: int = 256) -> bytes:
    from io import BytesIO

    from PIL import Image, ImageDraw

    image = Image.new("RGB", (size, size), color)
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, size - 1, size - 1], outline=(20, 20, 20), width=4)
    draw.text((12, 12), f"{color}", fill=(255, 255, 255))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def gen_tiles_package_inputs(root: Path) -> None:
    base = root / "tiles_package"
    tiles_dir = base / "tiles_xyz"
    colors = {
        (0, 0, 0): (180, 60, 60),
        (1, 0, 0): (60, 150, 90),
        (1, 0, 1): (60, 100, 180),
        (1, 1, 0): (190, 160, 60),
        (1, 1, 1): (130, 80, 170),
    }
    tile_bytes: dict[tuple[int, int, int], bytes] = {}
    for (z, x, y), color in colors.items():
        data = make_png_bytes(color)
        tile_bytes[(z, x, y)] = data
        target = tiles_dir / str(z) / str(x) / f"{y}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    zip_path = base / "tiles_xyz.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for (z, x, y), data in sorted(tile_bytes.items()):
            archive.writestr(f"{z}/{x}/{y}.png", data)

    # MBTiles stores rows in TMS (y flipped); include the full y set at each zoom so either
    # convention yields a complete tile pyramid.
    mb_path = base / "tiles.mbtiles"
    if mb_path.exists():
        mb_path.unlink()
    connection = sqlite3.connect(mb_path)
    try:
        connection.executescript(
            """
            CREATE TABLE metadata (name TEXT, value TEXT);
            CREATE TABLE tiles (
                zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, tile_data BLOB
            );
            CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row);
            """
        )
        metadata = {
            "name": "e2e_v20_tiles",
            "format": "png",
            "bounds": "-180.0,-85.05112878,180.0,85.05112878",
            "center": "0,0,1",
            "minzoom": "0",
            "maxzoom": "1",
            "type": "baselayer",
            "version": "1.1",
            "description": "gis-processor e2e tiles",
            "scheme": "tms",
        }
        connection.executemany(
            "INSERT INTO metadata(name, value) VALUES (?, ?)", list(metadata.items())
        )
        for (z, x, y), data in sorted(tile_bytes.items()):
            tms_y = (2**z - 1) - y
            connection.execute(
                "INSERT INTO tiles(zoom_level, tile_column, tile_row, tile_data) VALUES (?,?,?,?)",
                (z, x, tms_y, data),
            )
        connection.commit()
    finally:
        connection.close()


def _make_imagery_png(path: Path, *, variant: int) -> None:
    from PIL import Image

    width = height = 160
    image = Image.new("RGB", (width, height))
    pixels = image.load()
    for row in range(height):
        for col in range(width):
            if variant == 1:
                pixels[col, row] = (
                    40 + int(180 * col / width),
                    90 + int(140 * row / height),
                    60 + int(120 * ((col + row) % 64) / 64),
                )
            else:
                pixels[col, row] = (
                    60 + int(120 * col / width),
                    40 + int(170 * row / height),
                    120 + int(100 * ((col * 2 + row) % 80) / 80),
                )
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")


def _make_imagery_border_png(path: Path, *, border: int = 24) -> None:
    """RGB imagery with a solid black outer frame (exercises ``nodataColor``/nearblack)."""
    from PIL import Image

    width = height = 160
    image = Image.new("RGB", (width, height), (0, 0, 0))
    pixels = image.load()
    for row in range(border, height - border):
        for col in range(border, width - border):
            pixels[col, row] = (
                40 + int(180 * col / width),
                90 + int(140 * row / height),
                60 + int(120 * ((col + row) % 64) / 64),
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")


def gen_raster_inputs(root: Path, gdal_dir: str | None, env: dict[str, str]) -> None:
    import numpy as np

    imagery = root / "imagery"
    terrain = root / "terrain"
    imagery.mkdir(parents=True, exist_ok=True)
    terrain.mkdir(parents=True, exist_ok=True)
    gdal_translate = find_gdal_tool("gdal_translate", gdal_dir, env)

    _make_imagery_png(imagery / "_rgb.png", variant=1)
    _make_imagery_png(imagery / "_rgb_2.png", variant=2)
    _make_imagery_border_png(imagery / "_rgb_border.png")
    run_cmd(
        [
            gdal_translate,
            "-q",
            "-of",
            "GTiff",
            "-a_srs",
            "EPSG:4326",
            "-a_ullr",
            str(AREA["w"]),
            str(AREA["n"]),
            str(AREA["e"]),
            str(AREA["s"]),
            "-co",
            "COMPRESS=DEFLATE",
            "-co",
            "TILED=YES",
            str(imagery / "_rgb.png"),
            str(imagery / "beijing_rgb.tif"),
        ]
    )
    run_cmd(
        [
            gdal_translate,
            "-q",
            "-of",
            "GTiff",
            "-a_srs",
            "EPSG:4326",
            "-a_ullr",
            "116.395",
            str(AREA["n"]),
            "116.415",
            str(AREA["s"]),
            "-co",
            "COMPRESS=DEFLATE",
            "-co",
            "TILED=YES",
            str(imagery / "_rgb_2.png"),
            str(imagery / "beijing_rgb_2.tif"),
        ]
    )
    run_cmd(
        [
            gdal_translate,
            "-q",
            "-of",
            "GTiff",
            "-a_srs",
            "EPSG:4326",
            "-a_ullr",
            str(AREA["w"]),
            str(AREA["n"]),
            str(AREA["e"]),
            str(AREA["s"]),
            "-co",
            "COMPRESS=DEFLATE",
            "-co",
            "TILED=YES",
            str(imagery / "_rgb_border.png"),
            str(imagery / "beijing_rgb_border.tif"),
        ]
    )
    (imagery / "_rgb.png").unlink(missing_ok=True)
    (imagery / "_rgb_2.png").unlink(missing_ok=True)
    (imagery / "_rgb_border.png").unlink(missing_ok=True)

    # DEM: Float32 raw grid wrapped by a VRT, then translated to GeoTIFF.
    nx = ny = 65
    west, south, east, north = AREA["w"], AREA["s"], AREA["e"], AREA["n"]
    xs = np.linspace(0.0, 1.0, nx)
    ys = np.linspace(0.0, 1.0, ny)
    grid_x, grid_y = np.meshgrid(xs, ys)
    elevation = (
        80.0
        + 45.0 * grid_x
        + 20.0 * grid_y
        + 18.0 * np.sin(grid_x * math.pi * 2.5) * np.cos(grid_y * math.pi * 2.0)
        + 8.0 * np.sin((grid_x + grid_y) * math.pi * 4.0)
    ).astype("<f4")
    raw_path = terrain / "_dem.raw"
    raw_path.write_bytes(elevation.tobytes(order="C"))
    pixel_w = (east - west) / nx
    pixel_h = (south - north) / ny
    vrt = f"""<VRTDataset rasterXSize="{nx}" rasterYSize="{ny}">
  <SRS>EPSG:4326</SRS>
  <GeoTransform>{west}, {pixel_w:.12f}, 0, {north}, 0, {pixel_h:.12f}</GeoTransform>
  <VRTRasterBand dataType="Float32" band="1" subClass="VRTRawRasterBand">
    <NoDataValue>-9999</NoDataValue>
    <SourceFilename relativeToVRT="1">_dem.raw</SourceFilename>
    <ImageOffset>0</ImageOffset>
    <PixelOffset>4</PixelOffset>
    <LineOffset>{nx * 4}</LineOffset>
    <ByteOrder>LSB</ByteOrder>
  </VRTRasterBand>
</VRTDataset>
"""
    vrt_path = terrain / "_dem.vrt"
    write_text(vrt_path, vrt)
    run_cmd(
        [
            gdal_translate,
            "-q",
            "-of",
            "GTiff",
            "-co",
            "COMPRESS=DEFLATE",
            str(vrt_path),
            str(terrain / "beijing_dem.tif"),
        ]
    )
    run_cmd(
        [
            gdal_translate,
            "-q",
            "-of",
            "GTiff",
            "-projwin",
            "116.397",
            "39.914",
            "116.405",
            "39.902",
            str(terrain / "beijing_dem.tif"),
            str(terrain / "beijing_dem_2.tif"),
        ]
    )
    vrt_path.unlink(missing_ok=True)
    raw_path.unlink(missing_ok=True)


def generate_inputs(root: Path, *, gdal_dir: str | None, env: dict[str, str]) -> None:
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    gen_vector_inputs(root)
    gen_obj(root / "model" / "box.obj")
    gen_tiles3d_samples(root)
    gen_las(root / "pointcloud" / "points.las")
    gen_tiles_package_inputs(root)
    gen_raster_inputs(root, gdal_dir, env)
    log(f"inputs generated under {root}")


# ---------------------------------------------------------------------------
# database / S3 access
# ---------------------------------------------------------------------------
def connect_db(env: dict[str, str]):
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover - depends on local venv
        raise SystemExit(
            "psycopg is required; run with the repository virtualenv: .venv\\Scripts\\python.exe"
        ) from exc
    return psycopg.connect(
        host=env.get("DB_HOST", "127.0.0.1"),
        port=int(env.get("DB_PORT", "5432")),
        dbname=env.get("DB_NAME", "gis_console"),
        user=env.get("DB_USER", "postgres"),
        password=env.get("DB_PASSWORD", ""),
        connect_timeout=5,
        row_factory=dict_row,
    )


def build_s3(env: dict[str, str]):
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:  # pragma: no cover
        raise SystemExit(
            "boto3 is required for S3 verification; run with the repository virtualenv"
        ) from exc
    return boto3.client(
        "s3",
        endpoint_url=env.get("S3_ENDPOINT_URL", "http://127.0.0.1:9000"),
        aws_access_key_id=env.get("S3_ACCESS_KEY", ""),
        aws_secret_access_key=env.get("S3_SECRET_KEY", ""),
        region_name=env.get("S3_REGION", "us-east-1"),
        config=Config(
            s3={"addressing_style": "path"},
            connect_timeout=5,
            read_timeout=60,
            retries={"max_attempts": 2},
        ),
    )


def list_s3_keys(client, bucket: str, prefix: str) -> dict[str, int]:
    keys: dict[str, int] = {}
    token: str | None = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        response = client.list_objects_v2(**kwargs)
        for item in response.get("Contents", []):
            keys[item["Key"]] = int(item["Size"])
        if not response.get("IsTruncated"):
            break
        token = response.get("NextContinuationToken")
    return keys


def worker_probe_script() -> str:
    """Python snippet proving the Worker exposes the v1.13 toolbox taxonomy.

    It requires the Worker's active list to equal the 17-tool catalog, all of them to be
    registered, and exactly 6 legacy handlers to remain registered for historical retries.
    """
    required = sorted(TOOLBOX_ACTIVE_JOB_TYPES)
    return (
        "from gis_processor.handlers import build_default_registry; "
        "from gis_processor.handlers.toolbox_core import TOOLBOX_ACTIVE_JOB_TYPES as active, "
        "TOOLBOX_LEGACY_JOB_TYPES as legacy; "
        "types=set(build_default_registry().job_types()); "
        f"required={required!r}; "
        "ok=(set(active) == set(required) and set(required) <= types "
        f"and len(legacy) == {TOOLBOX_LEGACY_COUNT}); "
        "raise SystemExit(0 if ok else 1)"
    )


def worker_is_v20() -> tuple[bool, str]:
    """Check the running gis-processor container exposes the 17-tool v1.13 toolbox.

    The function name is kept for backward compatibility with external callers; ``v20`` is
    the historical script/run-name prefix, not the toolbox generation.
    """
    try:
        completed = run_cmd(
            [
                "docker",
                "inspect",
                "gis-processor",
                "--format",
                "{{range .Config.Env}}{{println .}}{{end}}",
            ],
            check=False,
        )
    except FileNotFoundError:
        return False, "docker is not available"
    if completed.returncode != 0:
        return False, "container 'gis-processor' was not found"
    env_text = completed.stdout
    if "TOOLBOX_DATA_DIR=" not in env_text:
        return False, "container 'gis-processor' has no TOOLBOX_DATA_DIR (old Worker still running)"
    if "TOOLBOX_NODE_MODULES=" not in env_text:
        return False, "container 'gis-processor' has no TOOLBOX_NODE_MODULES"
    probe = run_cmd(
        ["docker", "exec", "gis-processor", "python", "-c", worker_probe_script()],
        check=False,
    )
    if probe.returncode != 0:
        return (
            False,
            "container 'gis-processor' does not expose the v1.13 toolbox taxonomy "
            f"(17 active / {TOOLBOX_LEGACY_COUNT} legacy handlers; old Worker still running)",
        )
    return True, "v1.13 toolbox env present"


def bucket_settings(env: dict[str, str]) -> dict[str, str]:
    return {
        "model_3d": env.get("S3_MODELS_BUCKET", "gis-models"),
        "terrain": env.get("S3_TERRAIN_BUCKET", "gis-terrain"),
        "imagery": env.get("S3_COG_BUCKET", "gis-cog"),
        "vector": env.get("S3_COG_BUCKET", "gis-cog"),
    }


def expected_registration(
    spec: dict[str, Any], target_id: int, result: dict[str, Any], env: dict[str, str]
) -> dict[str, Any]:
    """Return expected bucket/prefix/artifact semantics from the contract mapping."""
    buckets = bucket_settings(env)
    category = spec["category"]
    kind = spec["kind"]
    files = result.get("files") or []
    rel_paths = [item["path"] for item in files]
    if kind == "models_tileset":
        prefix = f"models/{target_id}"
        return {
            "bucket": buckets["model_3d"],
            "prefix": prefix,
            "artifact_key": f"{prefix}/tileset.json",
            "artifact_mode": "exact",
        }
    if kind == "terrain_root":
        prefix = f"terrain/{target_id}"
        return {
            "bucket": buckets["terrain"],
            "prefix": prefix,
            "artifact_key": prefix,
            "artifact_mode": "prefix",
        }
    if kind == "imagery_tiles":
        prefix = f"tiles/{target_id}"
        return {
            "bucket": buckets["imagery"],
            "prefix": prefix,
            "artifact_key": prefix,
            "artifact_mode": "prefix",
        }
    if kind == "cog_tif":
        return {
            "bucket": buckets["imagery"],
            "prefix": f"cog/{target_id}",
            "artifact_key": f"cog/{target_id}.tif",
            "artifact_mode": "exact",
        }
    prefix = f"toolbox/{target_id}"
    if len(rel_paths) == 1:
        artifact = f"{prefix}/{rel_paths[0]}"
        mode = "exact"
    else:
        artifact = prefix
        mode = "prefix_or_member"
    return {
        "bucket": buckets[category],
        "prefix": prefix,
        "artifact_key": artifact,
        "artifact_mode": mode,
    }


# ---------------------------------------------------------------------------
# submit / poll
# ---------------------------------------------------------------------------
@dataclass
class SubmittedJob:
    spec_key: str
    spec: dict[str, Any]
    task_name: str
    output_dir: str
    input_paths: list[str]
    resolved_params: dict[str, Any] = field(default_factory=dict)
    input_mode: str = "workspace"
    source_dataset_id: int | None = None
    source_snapshot: dict[str, Any] | None = None
    job_id: int | None = None
    target_dataset_id: int | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def submit_job(
    conn,
    *,
    spec: dict[str, Any],
    key: str,
    run_id: str,
    data_dir: Path,
    inputs_rel: str,
    task_name_override: str | None = None,
    register_override: bool | None = None,
) -> SubmittedJob:
    from psycopg.types.json import Jsonb

    task_name = task_name_override or f"{RUN_PREFIX}_{key}"
    category = spec["category"]
    output_category = output_category_for(spec["job_type"], spec["params"], spec)
    output_dir = f"outputs/{output_category}/{RUN_PREFIX}_{run_id}_{key}"
    input_mode = str(spec.get("input_mode", "workspace")).lower()
    source_id: int | None = None
    input_paths: list[str] = []
    if input_mode == "dataset":
        raw_source = spec.get("source_dataset_id")
        if isinstance(raw_source, bool) or not isinstance(raw_source, int) or raw_source <= 0:
            raise SystemExit(f"{key}: dataset input requires a positive source_dataset_id")
        source_id = raw_source
    elif input_mode == "workspace":
        input_paths = [f"{inputs_rel}/{item}" for item in spec["inputs"]]
    else:
        raise SystemExit(f"{key}: unsupported input_mode {input_mode!r}")
    resolved_params = resolve_params(spec["params"], inputs_rel)
    register = bool(spec["register"]) if register_override is None else register_override
    submitted = SubmittedJob(
        spec_key=key,
        spec=spec,
        task_name=task_name,
        output_dir=output_dir,
        input_paths=input_paths,
        resolved_params=resolved_params,
        input_mode=input_mode,
        source_dataset_id=source_id,
    )
    if source_id is not None:
        source = conn.execute(
            """
            SELECT id, name, category, status, raw_key, artifact_key, bbox, srid,
                   meta_json, updated_at
            FROM gis_core.gis_datasets WHERE id = %s
            """,
            (source_id,),
        ).fetchone()
        if source is None:
            raise SystemExit(f"{key}: source dataset {source_id} does not exist")
        if source["status"] != "ready":
            raise SystemExit(
                f"{key}: source dataset {source_id} is not ready (status={source['status']!r})"
            )
        submitted.source_snapshot = {
            "id": source["id"],
            "name": source["name"],
            "category": source["category"],
            "status": source["status"],
            "raw_key": source["raw_key"],
            "artifact_key": source["artifact_key"],
            "bbox": source["bbox"],
            "srid": source["srid"],
            "meta_json": source["meta_json"],
            "updated_at": source["updated_at"],
        }
        log(
            f"dataset input for {key}: source_dataset={source_id} "
            f"category={source['category']} raw_key={source['raw_key']}"
        )
    target_id: int | None = None
    if register:
        derived_srid = derived_dataset_srid(spec, resolved_params)
        row = conn.execute(
            """
            INSERT INTO gis_core.gis_datasets
                (tenant_id, name, category, raw_key, srid, status, meta_json)
            VALUES (0, %s, %s, %s, %s, 'processing', '{}'::jsonb)
            RETURNING id
            """,
            (task_name, category, f"toolbox/{output_dir}", derived_srid),
        ).fetchone()
        target_id = int(row["id"])
    params: dict[str, Any] = dict(resolved_params)
    params.update(
        {
            "dataDir": str(data_dir),
            "outputDir": output_dir,
            "inputMode": input_mode,
            "inputPaths": input_paths,
            "registerAsDataset": register,
        }
    )
    if source_id is not None:
        params["sourceDatasetId"] = source_id
    if target_id is not None:
        params["targetDatasetId"] = target_id
    row = conn.execute(
        """
        INSERT INTO gis_core.gis_jobs
            (tenant_id, dataset_id, job_type, queue, params_json, status, progress,
             retry_count, task_name, output_dir, trace_id, result_json)
        VALUES (0, %s, %s, 'heavy', %s, 'pending', 0, 0, %s, %s, %s, '{}'::jsonb)
        RETURNING id
        """,
        (
            target_id if target_id is not None else source_id,
            spec["job_type"],
            Jsonb(params),
            task_name,
            output_dir,
            str(uuid.uuid4()),
        ),
    ).fetchone()
    conn.commit()
    submitted.job_id = int(row["id"])
    submitted.target_dataset_id = target_id
    log(
        f"submitted {key}: job={submitted.job_id} target_dataset={target_id} "
        f"register={register} outputDir={output_dir}"
    )
    return submitted


def fetch_jobs(conn, job_ids: list[int]) -> dict[int, dict[str, Any]]:
    if not job_ids:
        return {}
    rows = conn.execute(
        """
        SELECT id, dataset_id, job_type, queue, status, progress, worker_id,
               error_message, retry_count, task_name, output_dir, params_json,
               result_json, started_at, finished_at, created_at, updated_at
        FROM gis_core.gis_jobs
        WHERE id = ANY(%s)
        """,
        (job_ids,),
    ).fetchall()
    return {int(row["id"]): row for row in rows}


def poll_jobs(
    conn, submitted: list[SubmittedJob], *, timeout_seconds: int, poll_seconds: float = 2.0
) -> dict[int, dict[str, Any]]:
    pending = {job.job_id: job.spec_key for job in submitted if job.job_id is not None}
    last_state: dict[int, tuple[str, int]] = {}
    terminal: dict[int, dict[str, Any]] = {}
    deadline = time.monotonic() + timeout_seconds
    while pending:
        rows = fetch_jobs(conn, list(pending))
        now = time.monotonic()
        for job_id, key in list(pending.items()):
            row = rows.get(job_id)
            if row is None:
                continue
            state = (str(row["status"]), int(row["progress"] or 0))
            if last_state.get(job_id) != state:
                last_state[job_id] = state
                log(f"job {job_id} ({key}) status={state[0]} progress={state[1]}")
            if row["status"] in ("succeeded", "failed", "canceled"):
                terminal[job_id] = row
                pending.pop(job_id)
        if not pending:
            break
        if now >= deadline:
            for job_id, key in pending.items():
                log(f"TIMEOUT waiting for job {job_id} ({key}); still {last_state.get(job_id)}")
            break
        time.sleep(poll_seconds)
    return terminal


# ---------------------------------------------------------------------------
# verification
# ---------------------------------------------------------------------------
def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate_bbox(value: Any, *, label: str, errors: list[str]) -> None:
    if value is None:
        return
    if not isinstance(value, list) or len(value) != 4 or not all(is_number(v) for v in value):
        errors.append(f"{label}: bbox must be null or [west,south,east,north], got {value!r}")
        return
    west, south, east, north = (float(v) for v in value)
    if not (-180.0 <= west < east <= 180.0):
        errors.append(f"{label}: bbox longitude range invalid: {value!r}")
    if not (-90.0 <= south < north <= 90.0):
        errors.append(f"{label}: bbox latitude range invalid: {value!r}")


def collect_output_files(output_dir: Path, errors: list[str]) -> dict[str, int]:
    files: dict[str, int] = {}
    root = output_dir.resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for dirname in dirnames:
            if (current / dirname).is_symlink():
                errors.append(f"output contains symlink directory: {dirname}")
        for filename in filenames:
            path = current / filename
            if path.is_symlink():
                errors.append(f"output contains symlink file: {filename}")
                continue
            relative = path.relative_to(root).as_posix()
            if relative == "task-meta.json":
                continue
            files[relative] = path.stat().st_size
    return files


def verify_job(
    *,
    spec_key: str,
    spec: dict[str, Any],
    job_row: dict[str, Any],
    submitted: SubmittedJob,
    conn,
    s3,
    env: dict[str, str],
    data_dir: Path,
) -> tuple[list[str], list[str], dict[str, Any]]:
    errors: list[str] = []
    warnings: list[str] = []
    evidence: dict[str, Any] = {
        "key": spec_key,
        "job_id": job_row["id"],
        "job_type": job_row["job_type"],
        "status": job_row["status"],
        "target_dataset_id": submitted.target_dataset_id,
        "output_dir": submitted.output_dir,
    }
    if job_row["status"] != "succeeded":
        errors.append(
            f"job {job_row['id']} ended with status={job_row['status']}: "
            f"{job_row.get('error_message')}"
        )
        return errors, warnings, evidence

    result = job_row.get("result_json")
    if not isinstance(result, dict) or not result:
        errors.append("result_json is empty or not a JSON object")
        return errors, warnings, evidence
    evidence["result_json"] = result
    evidence["registered"] = bool(submitted.target_dataset_id)

    # ---------------- result_json schema ----------------
    for key in REQUIRED_RESULT_KEYS:
        if key not in result:
            errors.append(f"result_json missing required key: {key}")
    if result.get("success") is not True:
        errors.append(f"result_json.success must be true, got {result.get('success')!r}")
    if result.get("jobId") != job_row["id"]:
        errors.append(f"result_json.jobId={result.get('jobId')!r} != job id {job_row['id']}")
    if result.get("toolType") != spec["job_type"]:
        errors.append(f"result_json.toolType={result.get('toolType')!r} != {spec['job_type']}")
    if result.get("taskName") != submitted.task_name:
        errors.append(
            f"result_json.taskName={result.get('taskName')!r} != task_name {submitted.task_name!r}"
        )
    if result.get("outputDir") != submitted.output_dir:
        errors.append(
            f"result_json.outputDir={result.get('outputDir')!r} != {submitted.output_dir!r}"
        )
    expected_input_mode = submitted.input_mode
    if result.get("inputMode") != expected_input_mode:
        errors.append(
            f"result_json.inputMode={result.get('inputMode')!r} != {expected_input_mode!r}"
        )
    if result.get("taskMeta") != "task-meta.json":
        errors.append(f"result_json.taskMeta={result.get('taskMeta')!r} != 'task-meta.json'")
    registered = bool(result.get("registered"))
    if registered != bool(submitted.target_dataset_id):
        errors.append(
            f"result_json.registered={registered} but targetDatasetId={submitted.target_dataset_id}"
        )
    srid = result.get("srid")
    if srid is not None and (isinstance(srid, bool) or not isinstance(srid, int) or srid <= 0):
        errors.append(f"result_json.srid must be a positive integer or null, got {srid!r}")
    if srid is None:
        warnings.append("result_json.srid is null")
    validate_bbox(result.get("bbox"), label="result_json", errors=errors)
    if result.get("bbox") is None:
        warnings.append("result_json.bbox is null")
    duration_ms = result.get("durationMs")
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or duration_ms < 0:
        errors.append(f"result_json.durationMs must be a non-negative integer, got {duration_ms!r}")
    generated_at = result.get("generatedAt")
    if not isinstance(generated_at, str) or "T" not in generated_at:
        errors.append(f"result_json.generatedAt is not an ISO timestamp: {generated_at!r}")
    else:
        try:
            datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
        except ValueError:
            errors.append(f"result_json.generatedAt cannot be parsed: {generated_at!r}")
    if not isinstance(result.get("summary"), dict):
        errors.append("result_json.summary must be an object")
    warnings_value = result.get("warnings")
    if not isinstance(warnings_value, list) or any(
        not isinstance(item, str) for item in warnings_value
    ):
        errors.append("result_json.warnings must be a list of strings")

    files_value = result.get("files")
    listed_files: dict[str, int] = {}
    if not isinstance(files_value, list) or not files_value:
        errors.append("result_json.files must be a non-empty list")
    else:
        for index, item in enumerate(files_value):
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("path"), str)
                or isinstance(item.get("size"), bool)
                or not isinstance(item.get("size"), int)
                or item["size"] < 0
            ):
                errors.append(f"result_json.files[{index}] must be {{path: str, size: int}}")
                continue
            rel = item["path"]
            if (
                rel.startswith("/")
                or "\\" in rel
                or ".." in rel.split("/")
                or rel == "task-meta.json"
            ):
                errors.append(
                    f"result_json.files[{index}].path is not a valid product path: {rel!r}"
                )
                continue
            if rel in listed_files:
                errors.append(f"result_json.files contains duplicate path: {rel}")
            listed_files[rel] = item["size"]
        if [item.get("path") for item in files_value if isinstance(item, dict)] != sorted(
            listed_files
        ):
            errors.append("result_json.files is not sorted by path")
    if result.get("fileCount") != len(files_value or []):
        errors.append(
            f"result_json.fileCount={result.get('fileCount')!r} != {len(files_value or [])}"
        )
    total_bytes = sum(listed_files.values())
    if result.get("totalBytes") != total_bytes:
        errors.append(f"result_json.totalBytes={result.get('totalBytes')!r} != {total_bytes}")

    # ---------------- output directory & task-meta.json ----------------
    output_dir = data_dir / submitted.output_dir
    evidence["output_path"] = str(output_dir)
    try:
        output_dir.resolve().relative_to(data_dir.resolve())
    except ValueError:
        errors.append(f"outputDir escapes dataDir: {submitted.output_dir}")
    if not output_dir.is_dir():
        errors.append(f"output directory does not exist: {output_dir}")
        return errors, warnings, evidence
    output_category = output_category_for(spec["job_type"], spec["params"], spec)
    if not submitted.output_dir.startswith(f"outputs/{output_category}/{RUN_PREFIX}_"):
        errors.append(
            f"outputDir does not follow outputs/{output_category}/{RUN_PREFIX}_*: "
            f"{submitted.output_dir}"
        )
    actual_files = collect_output_files(output_dir, errors)
    if actual_files != listed_files:
        missing = sorted(set(listed_files) - set(actual_files))
        extra = sorted(set(actual_files) - set(listed_files))
        size_diff = sorted(
            k for k in set(listed_files) & set(actual_files) if listed_files[k] != actual_files[k]
        )
        errors.append(
            f"files on disk differ from result_json.files: missing={missing[:5]} "
            f"extra={extra[:5]} size_diff={size_diff[:5]}"
        )
    meta_path = output_dir / "task-meta.json"
    if not meta_path.is_file():
        errors.append("task-meta.json was not written under outputDir")
        return errors, warnings, evidence
    try:
        task_meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        errors.append(f"task-meta.json is not valid JSON: {exc}")
        return errors, warnings, evidence
    evidence["task_meta"] = task_meta
    if not isinstance(task_meta, dict):
        errors.append("task-meta.json must be a JSON object")
        return errors, warnings, evidence
    for key in TASK_META_EXTRA_KEYS:
        if key not in task_meta:
            errors.append(f"task-meta.json missing required key: {key}")
    for key, value in result.items():
        if key not in task_meta:
            errors.append(f"task-meta.json missing result_json key: {key}")
        elif task_meta[key] != value:
            errors.append(f"task-meta.json[{key!r}] differs from result_json[{key!r}]")
    inputs_value = task_meta.get("inputs")
    if not isinstance(inputs_value, list) or not inputs_value:
        errors.append("task-meta.json.inputs must be a non-empty list")
    elif submitted.input_mode == "dataset":
        if len(inputs_value) != 1 or not isinstance(inputs_value[0], dict):
            errors.append("dataset-mode task-meta.json.inputs must contain one dataset record")
        else:
            first = inputs_value[0]
            if first.get("source") != "dataset":
                errors.append("task-meta.json.inputs[0].source must be 'dataset'")
            if first.get("datasetId") != submitted.source_dataset_id:
                errors.append(
                    f"task-meta.json.inputs[0].datasetId={first.get('datasetId')!r} "
                    f"!= sourceDatasetId={submitted.source_dataset_id!r}"
                )
            for key in ("name", "category", "rawKey", "artifactKey"):
                if key not in first:
                    errors.append(f"task-meta.json.inputs[0] missing key: {key}")
    else:
        recorded = [item.get("path") for item in inputs_value if isinstance(item, dict)]
        if recorded != submitted.input_paths:
            errors.append(
                f"task-meta.json.inputs paths {recorded} != inputPaths {submitted.input_paths}"
            )
        for index, item in enumerate(inputs_value):
            if not isinstance(item, dict) or item.get("source") != "workspace":
                errors.append(f"task-meta.json.inputs[{index}] must have source='workspace'")
    if not isinstance(task_meta.get("parameters"), dict):
        errors.append("task-meta.json.parameters must be an object")
    else:
        expected_params = submitted.resolved_params or spec["params"]
        for key, value in expected_params.items():
            if task_meta["parameters"].get(key) != value:
                errors.append(
                    f"task-meta.json.parameters[{key!r}]={task_meta['parameters'].get(key)!r} "
                    f"!= {value!r}"
                )
    coordinate_system = task_meta.get("coordinateSystem")
    if not isinstance(coordinate_system, dict):
        errors.append("task-meta.json.coordinateSystem must be an object")
    else:
        if coordinate_system.get("srid") != srid:
            errors.append(
                f"task-meta.json.coordinateSystem.srid={coordinate_system.get('srid')!r} "
                f"!= result_json.srid={srid!r}"
            )
        if result.get("bbox") is not None and coordinate_system.get("bboxSrid") != 4326:
            errors.append(
                "task-meta.json.coordinateSystem.bboxSrid must be 4326 when bbox is present"
            )
    if not isinstance(task_meta.get("schemaVersion"), str) or not task_meta.get("schemaVersion"):
        errors.append("task-meta.json.schemaVersion must be a non-empty string")

    # ---------------- output shape per operator ----------------
    rel_paths = sorted(listed_files)
    if spec["kind"] == "models_tileset":
        if "tileset.json" not in rel_paths:
            errors.append("3D Tiles output must contain tileset.json at its root")
        else:
            try:
                tileset = json.loads((output_dir / "tileset.json").read_text(encoding="utf-8"))
                version = str((tileset.get("asset") or {}).get("version", ""))
                evidence["tileset_version"] = version
                if version not in ("1.0", "1.1"):
                    errors.append(f"tileset.json asset.version must be 1.0 or 1.1, got {version!r}")
                if "root" not in tileset:
                    errors.append("tileset.json has no root")
            except (OSError, ValueError) as exc:
                errors.append(f"tileset.json is invalid: {exc}")
    elif spec["kind"] == "terrain_root":
        if "layer.json" not in rel_paths:
            errors.append("terrain output must contain layer.json at its root")
        else:
            try:
                layer = json.loads((output_dir / "layer.json").read_text(encoding="utf-8"))
                evidence["layer_json"] = {
                    "format": layer.get("format"),
                    "minzoom": layer.get("minzoom"),
                    "maxzoom": layer.get("maxzoom"),
                    "tiles": len(layer.get("tiles") or []),
                }
                if not isinstance(layer.get("bounds"), list) or len(layer["bounds"]) != 4:
                    errors.append("layer.json.bounds must be [west,south,east,north]")
            except (OSError, ValueError) as exc:
                errors.append(f"layer.json is invalid: {exc}")
        if not any("/" in path for path in rel_paths):
            errors.append("terrain output contains no tile files")
    elif spec["kind"] == "imagery_tiles":
        non_tiles = [path for path in rel_paths if not XYZ_TILE_RE.match(path)]
        if non_tiles:
            errors.append(f"imagery tile output contains non-tile root files: {non_tiles[:5]}")
        if len(rel_paths) < 2:
            errors.append("imagery tile output has fewer than 2 tiles")
        evidence["tile_count"] = len(rel_paths)
        # v1.13 slicing contract: result_json.tileSrid mirrors the request (default 3857),
        # top-level srid equals it, and the summary records the image/nodata parameters.
        expected_tile_srid = spec["params"].get("tileSrid", 3857)
        if result.get("tileSrid") != expected_tile_srid:
            errors.append(
                f"result_json.tileSrid={result.get('tileSrid')!r} != {expected_tile_srid!r}"
            )
        if srid != expected_tile_srid:
            errors.append(f"result_json.srid={srid!r} != expected tileSrid {expected_tile_srid!r}")
        summary = result.get("summary") if isinstance(result.get("summary"), dict) else {}
        expected_nodata_color = spec["params"].get("nodataColor", "")
        expected_input_count = len(submitted.input_paths)
        for key, expected_value in (
            ("tileSrid", expected_tile_srid),
            ("inputCount", expected_input_count),
            ("nodataColor", expected_nodata_color),
            ("nodataTolerance", spec["params"].get("nodataTolerance", 5)),
        ):
            if summary.get(key) != expected_value:
                errors.append(
                    f"result_json.summary[{key!r}]={summary.get(key)!r} != {expected_value!r}"
                )
        if summary.get("merged") is not (expected_input_count > 1):
            errors.append(
                f"result_json.summary.merged={summary.get('merged')!r} is wrong for "
                f"{expected_input_count} input(s)"
            )
        if summary.get("nodataApplied") is not bool(expected_nodata_color):
            errors.append(
                f"result_json.summary.nodataApplied={summary.get('nodataApplied')!r} is wrong "
                f"for nodataColor={expected_nodata_color!r}"
            )
        if not isinstance(summary.get("projection"), str) or not summary["projection"]:
            errors.append("result_json.summary.projection must be a non-empty string")
        evidence["imagery_tiles"] = {
            "tile_srid": expected_tile_srid,
            "input_count": expected_input_count,
            "merged": expected_input_count > 1,
            "nodata_color": expected_nodata_color,
        }
    elif spec["kind"] == "cog_tif":
        if len(rel_paths) != 1 or not rel_paths[0].lower().endswith((".tif", ".tiff")):
            errors.append(f"raster reproject output must be a single .tif, got {rel_paths[:5]}")
        else:
            evidence["tif_bytes"] = listed_files[rel_paths[0]]
    elif spec["kind"] == "toolbox_prefix":
        if not rel_paths:
            errors.append("toolbox output is empty")
        evidence["product_files"] = rel_paths[:8]

    # ---------------- dataset input: source dataset must stay untouched ----------------
    if submitted.input_mode == "dataset":
        snapshot = submitted.source_snapshot
        if snapshot is None:
            errors.append("dataset-mode job has no source dataset snapshot")
        else:
            current = conn.execute(
                """
                SELECT id, name, category, status, raw_key, artifact_key, bbox, srid,
                       meta_json, updated_at
                FROM gis_core.gis_datasets WHERE id = %s
                """,
                (submitted.source_dataset_id,),
            ).fetchone()
            if current is None:
                errors.append(f"source dataset {submitted.source_dataset_id} disappeared")
            else:
                changed = [key for key in snapshot if current.get(key) != snapshot[key]]
                if changed:
                    errors.append(
                        f"source dataset {submitted.source_dataset_id} was modified: {changed}"
                    )
                evidence["source_dataset"] = {
                    "id": submitted.source_dataset_id,
                    "status": current["status"],
                    "artifact_key": current["artifact_key"],
                    "raw_key": current["raw_key"],
                    "unchanged": not changed,
                }

    # ---------------- registration / S3 / derived dataset ----------------
    target_id = submitted.target_dataset_id
    if not submitted.target_dataset_id:
        if result.get("datasetId") is not None or result.get("artifactKey") is not None:
            errors.append("non-registered task must have datasetId/artifactKey = null")
        if result.get("bucket") is not None or result.get("prefix") is not None:
            errors.append("non-registered task must not report bucket/prefix")
        dataset_rows = conn.execute(
            "SELECT id FROM gis_core.gis_datasets WHERE raw_key = %s",
            (f"toolbox/{submitted.output_dir}",),
        ).fetchall()
        if dataset_rows:
            errors.append(f"non-registered task unexpectedly has dataset rows: {dataset_rows}")
        evidence["registration"] = None
        return errors, warnings, evidence

    if result.get("datasetId") != target_id:
        errors.append(
            f"result_json.datasetId={result.get('datasetId')!r} != targetDatasetId={target_id}"
        )
    expected = expected_registration(spec, target_id, result, env)
    evidence["expected_registration"] = expected
    if result.get("bucket") != expected["bucket"]:
        errors.append(f"bucket={result.get('bucket')!r} != expected {expected['bucket']!r}")
    if result.get("prefix") != expected["prefix"]:
        errors.append(f"prefix={result.get('prefix')!r} != expected {expected['prefix']!r}")
    artifact = result.get("artifactKey")
    mode = expected["artifact_mode"]
    if mode == "exact":
        if artifact != expected["artifact_key"]:
            errors.append(f"artifactKey={artifact!r} != expected {expected['artifact_key']!r}")
    elif mode == "prefix":
        if artifact != expected["prefix"]:
            errors.append(f"artifactKey={artifact!r} != expected prefix {expected['prefix']!r}")
    else:  # prefix_or_member
        allowed = {expected["prefix"]} | {f"{expected['prefix']}/{path}" for path in rel_paths}
        if artifact not in allowed:
            errors.append(
                f"artifactKey={artifact!r} is neither the prefix nor a product member: "
                f"{sorted(allowed)[:5]}"
            )

    bucket = expected["bucket"]
    prefix = expected["prefix"]
    s3_keys: dict[str, int] = {}
    try:
        # The single-GeoTIFF branch uploads to ``cog/{id}.tif`` (no child path under the prefix),
        # every other branch uploads directory members under ``{prefix}/``.
        list_prefix = prefix if spec["kind"] == "cog_tif" else prefix + "/"
        s3_keys = list_s3_keys(s3, bucket, list_prefix)
    except Exception as exc:
        errors.append(f"S3 list failed for {bucket}/{prefix}/: {type(exc).__name__}: {exc}")
    if spec["kind"] == "cog_tif" and len(rel_paths) == 1:
        expected_keys = {expected["artifact_key"]: listed_files[rel_paths[0]]}
    else:
        expected_keys = {f"{prefix}/{path}": size for path, size in listed_files.items()}
    if s3 and s3_keys != expected_keys:
        missing = sorted(set(expected_keys) - set(s3_keys))
        extra = sorted(set(s3_keys) - set(expected_keys))
        size_diff = sorted(
            k for k in set(expected_keys) & set(s3_keys) if expected_keys[k] != s3_keys[k]
        )
        errors.append(
            f"S3 objects under {bucket}/{list_prefix} differ: missing={missing[:5]} "
            f"extra={extra[:5]} size_diff={size_diff[:5]}"
        )
    if s3 and any(key.endswith("task-meta.json") for key in s3_keys):
        errors.append("task-meta.json must not be uploaded to S3")
    if s3 and artifact:
        if artifact == prefix:
            if not s3_keys:
                errors.append(f"artifactKey prefix {artifact!r} matches no uploaded objects")
        elif artifact not in s3_keys:
            errors.append(f"artifactKey {artifact!r} is missing in S3 bucket {bucket}")
    evidence["s3"] = {"bucket": bucket, "prefix": prefix, "object_count": len(s3_keys)}

    dataset = conn.execute(
        "SELECT * FROM gis_core.gis_datasets WHERE id = %s", (target_id,)
    ).fetchone()
    if dataset is None:
        errors.append(f"derived dataset {target_id} does not exist")
        return errors, warnings, evidence
    evidence["dataset"] = {
        "id": dataset["id"],
        "name": dataset["name"],
        "category": dataset["category"],
        "status": dataset["status"],
        "artifact_key": dataset["artifact_key"],
        "srid": dataset["srid"],
        "bbox": dataset["bbox"],
        "raw_key": dataset["raw_key"],
    }
    if dataset["status"] != "ready":
        errors.append(f"derived dataset {target_id} status={dataset['status']!r}, expected 'ready'")
    if dataset["category"] != spec["category"]:
        errors.append(f"derived dataset category={dataset['category']!r} != {spec['category']!r}")
    if dataset["artifact_key"] != artifact:
        errors.append(
            f"dataset.artifact_key={dataset['artifact_key']!r} != result artifactKey={artifact!r}"
        )
    if dataset["raw_key"] != f"toolbox/{submitted.output_dir}":
        errors.append(f"dataset.raw_key={dataset['raw_key']!r} is unexpected")
    if dataset["srid"] != srid:
        errors.append(f"dataset.srid={dataset['srid']!r} != result_json.srid={srid!r}")
    expected_bbox = result.get("bbox")
    if expected_bbox is not None:
        actual_bbox = dataset["bbox"]
        if (
            actual_bbox is None
            or len(actual_bbox) != 4
            or any(
                abs(float(a) - float(b)) > 1e-7
                for a, b in zip(actual_bbox, expected_bbox, strict=True)
            )
        ):
            errors.append(f"dataset.bbox={actual_bbox!r} != result_json.bbox={expected_bbox!r}")
    meta = dataset.get("meta_json") or {}
    expected_meta = {
        "kind": "toolbox",
        "generator": spec["job_type"],
        "toolboxTool": spec["job_type"],
        "outputDir": submitted.output_dir,
        "artifactKey": artifact,
        "artifactBucket": bucket,
        "artifactPrefix": prefix,
        "fileCount": result.get("fileCount"),
        "totalBytes": result.get("totalBytes"),
        "srid": srid,
        "bbox": expected_bbox,
        "taskMeta": f"{submitted.output_dir}/task-meta.json",
        "taskMetaFile": "task-meta.json",
    }
    for key, value in expected_meta.items():
        if meta.get(key) != value:
            errors.append(f"dataset.meta_json[{key!r}]={meta.get(key)!r} != {value!r}")
    if not isinstance(meta.get("summary"), dict):
        errors.append("dataset.meta_json.summary must be an object")
    if not isinstance(meta.get("warnings"), list):
        errors.append("dataset.meta_json.warnings must be a list")
    return errors, warnings, evidence


def verify_failure(
    *,
    job_row: dict[str, Any],
    target_id: int,
    conn,
    data_dir: Path,
    output_dir: str,
) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    evidence: dict[str, Any] = {
        "job_id": job_row["id"],
        "status": job_row["status"],
        "error_message": job_row.get("error_message"),
        "target_dataset_id": target_id,
        "output_dir": output_dir,
    }
    if job_row["status"] != "failed":
        errors.append(f"failure check expected status=failed, got {job_row['status']!r}")
    if not job_row.get("error_message"):
        errors.append("failure check expected a non-empty error_message")
    dataset = conn.execute(
        "SELECT * FROM gis_core.gis_datasets WHERE id = %s", (target_id,)
    ).fetchone()
    if dataset is None:
        errors.append(f"failure check derived dataset {target_id} missing")
        return errors, evidence
    evidence["dataset"] = {
        "id": dataset["id"],
        "status": dataset["status"],
        "artifact_key": dataset["artifact_key"],
        "meta_json": dataset.get("meta_json"),
    }
    if dataset["status"] != "failed":
        errors.append(f"failure check expected dataset status=failed, got {dataset['status']!r}")
    meta = dataset.get("meta_json") or {}
    error_text = str(meta.get("toolboxError") or "")
    if not error_text.strip():
        errors.append(
            "failure check expected dataset.meta_json.toolboxError to record the failure reason"
        )
    result = job_row.get("result_json")
    if isinstance(result, dict) and result:
        # fail_job writes a failure summary ({success:false,error,toolType,jobId}) once retries are
        # exhausted; during retries result_json is untouched. A successful summary is never valid.
        if result.get("success") is not False:
            errors.append(
                f"failed job result_json.success must be false, got {result.get('success')!r}"
            )
        if result.get("jobId") != job_row["id"] or result.get("toolType") != job_row["job_type"]:
            errors.append("failed job result_json must carry the jobId/toolType of the failed job")
        if not str(result.get("error") or "").strip():
            errors.append("failed job result_json.error must be non-empty")
    local_output = data_dir / output_dir
    if local_output.exists() and any(local_output.iterdir()):
        evidence["local_output_leftovers"] = [p.name for p in sorted(local_output.iterdir())[:10]]
    return errors, evidence


def verify_osgb_toolchain() -> list[str]:
    """Best-effort wrapper/runtime check when no real OSGB sample is available."""
    errors: list[str] = []
    checks = [
        ["docker", "exec", "gis-processor", "node", "--version"],
        [
            "docker",
            "exec",
            "gis-processor",
            "sh",
            "-c",
            "test -d /opt/toolbox-node/node_modules/@haot/osgb-converter",
        ],
        [
            "docker",
            "exec",
            "gis-processor",
            "node",
            "--check",
            "/opt/toolbox-node/osgb_convert.mjs",
        ],
    ]
    for command in checks:
        completed = run_cmd(command, check=False)
        if completed.returncode != 0:
            errors.append(
                f"OSGB toolchain check failed ({' '.join(command[3:])}): "
                f"{completed.stderr.strip()[-300:]}"
            )
    return errors


# ---------------------------------------------------------------------------
# cleanup
# ---------------------------------------------------------------------------
def cleanup_e2e(conn, s3, env: dict[str, str], data_dir: Path) -> dict[str, Any]:
    report: dict[str, Any] = {
        "jobs": 0,
        "datasets": 0,
        "s3_objects": 0,
        "local_dirs": 0,
        "errors": [],
    }
    jobs = conn.execute(
        """
        SELECT id, dataset_id, task_name, output_dir, params_json, result_json, job_type
        FROM gis_core.gis_jobs
        WHERE job_type LIKE 'toolbox_%%' AND task_name LIKE 'e2e_v20%%'
        ORDER BY id
        """
    ).fetchall()
    if not jobs:
        log("cleanup: no e2e_v20 toolbox jobs found")
    dataset_ids: set[int] = set()
    output_dirs: set[str] = set()
    # (bucket, prefix) -> extra single-object keys outside ``prefix/`` (e.g. cog/{id}.tif).
    s3_targets: dict[tuple[str, str], set[str]] = {}
    for job in jobs:
        params = job.get("params_json") or {}
        result = job.get("result_json") or {}
        if isinstance(params, dict):
            target = params.get("targetDatasetId")
            if isinstance(target, int) and not isinstance(target, bool) and target > 0:
                dataset_ids.add(target)
        if job.get("output_dir"):
            output_dirs.add(job["output_dir"])
        if isinstance(result, dict) and result.get("bucket") and result.get("prefix"):
            target = (str(result["bucket"]), str(result["prefix"]))
            extras = s3_targets.setdefault(target, set())
            artifact = result.get("artifactKey")
            if (
                isinstance(artifact, str)
                and artifact
                and artifact != target[1]
                and not artifact.startswith(target[1] + "/")
            ):
                extras.add(artifact)
    # Only delete S3 prefixes belonging to datasets created by this e2e suite.
    if dataset_ids:
        rows = conn.execute(
            "SELECT id, name, category FROM gis_core.gis_datasets "
            "WHERE id = ANY(%s) AND name LIKE 'e2e_v20%%'",
            (sorted(dataset_ids),),
        ).fetchall()
        safe_dataset_ids = {int(row["id"]) for row in rows}
        dataset_ids = safe_dataset_ids
        if not dataset_ids:
            dataset_ids = set()
    else:
        safe_dataset_ids = set()
    allowed_prefix = re.compile(r"^(?:models|terrain|tiles|cog|toolbox)/\d+(?:/.*)?$")
    are_s3_ready = s3 is not None
    if are_s3_ready:
        for (bucket, prefix), extra_keys in sorted(s3_targets.items()):
            dataset_id = None
            match = re.match(r"^(?:models|terrain|tiles|cog|toolbox)/(\d+)", prefix)
            if match:
                dataset_id = int(match.group(1))
            if dataset_id not in safe_dataset_ids:
                report["errors"].append(
                    f"skip S3 cleanup for {bucket}/{prefix}: dataset not in e2e set"
                )
                continue
            if not allowed_prefix.match(prefix):
                report["errors"].append(f"skip S3 cleanup for unexpected prefix: {prefix!r}")
                continue
            try:
                keys = set(list_s3_keys(s3, bucket, prefix + "/").keys())
                # Single-object branches (e.g. upload_cog -> cog/{id}.tif) live outside prefix/.
                for key in sorted(extra_keys):
                    same_dataset_object = dataset_id is not None and (
                        key == f"cog/{dataset_id}.tif"
                        or key.startswith(
                            (
                                f"toolbox/{dataset_id}/",
                                f"models/{dataset_id}/",
                                f"terrain/{dataset_id}/",
                                f"tiles/{dataset_id}/",
                            )
                        )
                    )
                    if same_dataset_object:
                        keys.add(key)
                    else:
                        report["errors"].append(
                            f"skip S3 cleanup for unexpected object key: {bucket}/{key}"
                        )
                ordered_keys = sorted(keys)
                if not ordered_keys:
                    continue
                for start in range(0, len(ordered_keys), 500):
                    chunk = ordered_keys[start : start + 500]
                    response = s3.delete_objects(
                        Bucket=bucket,
                        Delete={
                            "Objects": [{"Key": key} for key in chunk],
                            "Quiet": True,
                        },
                    )
                    report["errors"].extend(
                        f"S3 delete error: {item}" for item in (response.get("Errors") or [])
                    )
                    # Quiet mode does not return a Deleted list; count what we asked to delete.
                    report["s3_objects"] += len(chunk)
                log(f"cleanup: deleted {len(ordered_keys)} S3 objects for {bucket}/{prefix}")
            except Exception as exc:
                report["errors"].append(f"S3 cleanup failed for {bucket}/{prefix}: {exc}")
    # Database rows: delete only the explicitly matched e2e jobs and derived datasets.
    if jobs:
        conn.execute(
            "DELETE FROM gis_core.gis_jobs WHERE id = ANY(%s)",
            ([int(job["id"]) for job in jobs],),
        )
        report["jobs"] = len(jobs)
    if safe_dataset_ids:
        conn.execute(
            "DELETE FROM gis_core.gis_datasets WHERE id = ANY(%s) AND name LIKE 'e2e_v20%%'",
            (sorted(safe_dataset_ids),),
        )
        report["datasets"] = len(safe_dataset_ids)
    conn.commit()
    # Local directories: only within dataDir/inputs and dataDir/outputs, matching e2e prefix.
    data_root = data_dir.resolve()
    removed: set[Path] = set()
    for job_dir in output_dirs:
        candidate = (data_dir / job_dir).resolve()
        try:
            candidate.relative_to(data_root)
        except ValueError:
            report["errors"].append(f"skip local cleanup outside dataDir: {job_dir}")
            continue
        if not candidate.name.startswith(f"{RUN_PREFIX}_"):
            report["errors"].append(f"skip local cleanup with unexpected name: {candidate.name}")
            continue
        if candidate.parent.name != "outputs" and candidate.parent.parent.name != "outputs":
            report["errors"].append(f"skip local cleanup outside outputs/: {candidate}")
            continue
        removed.add(candidate)
    inputs_root = data_dir / "inputs"
    if inputs_root.is_dir():
        for child in inputs_root.iterdir():
            if child.is_dir() and child.name.startswith(f"{RUN_PREFIX}_"):
                removed.add(child.resolve())
    for target in sorted(removed):
        try:
            target.relative_to(data_root)
        except ValueError:
            continue
        if target.exists():
            shutil.rmtree(target)
            report["local_dirs"] += 1
            log(f"cleanup: removed {target}")
    return report


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="gis-processor v1.13 data-workshop E2E driver")
    parser.add_argument(
        "--data-dir",
        default=os.environ.get("E2E_DATA_DIR", ""),
        help="console dataDir (host absolute path)",
    )
    parser.add_argument("--run-id", default="", help="run id suffix (default: UTC timestamp)")
    parser.add_argument(
        "--only", default="", help="comma separated job keys (default: all main + extras)"
    )
    parser.add_argument(
        "--extra", default="", help="extra job keys to add, e.g. reproject_raster,terrain_rgb"
    )
    parser.add_argument(
        "--osgb-sample",
        default="",
        help="host directory containing a real OSGB dataset (metadata.xml at its root)",
    )
    parser.add_argument(
        "--gdal-bin-dir",
        default="",
        help="directory containing gdal_translate (defaults to .env GDAL_BIN_DIR)",
    )
    parser.add_argument(
        "--gen-only",
        action="store_true",
        help="only generate inputs (offline: no PostgreSQL/S3/Docker; creates dataDir if needed)",
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="remove this run's jobs/datasets/S3 objects/local dirs after verification",
    )
    parser.add_argument(
        "--cleanup-only", action="store_true", help="only clean previous e2e_v20 data"
    )
    parser.add_argument(
        "--with-failure-check",
        action="store_true",
        help="also submit one deliberately failing registered task",
    )
    parser.add_argument("--skip-osgb-toolchain-check", action="store_true")
    parser.add_argument(
        "--allow-busy", action="store_true", help="submit even when pending/running jobs exist"
    )
    parser.add_argument("--force", action="store_true", help="skip the running-Worker check")
    parser.add_argument(
        "--no-s3-verify", action="store_true", help="skip S3 object verification (not recommended)"
    )
    parser.add_argument(
        "--timeout", type=int, default=1500, help="overall polling timeout in seconds"
    )
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(argv)
    env = read_env_file(REPO_ROOT / ".env")
    repo_data_dir = DEFAULT_DATA_DIR
    data_dir_text = args.data_dir.strip() or os.environ.get("E2E_DATA_DIR", "").strip()
    data_dir = Path(data_dir_text) if data_dir_text else repo_data_dir
    if not data_dir.is_absolute():
        # On Windows an absolute host path is required; allow POSIX dev environments too.
        data_dir = data_dir.resolve()
    run_id = args.run_id.strip() or datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    inputs_rel = f"inputs/{RUN_PREFIX}_{run_id}"

    def resolve_selection() -> tuple[list[str], dict[str, dict[str, Any]]]:
        selected = [item.strip() for item in args.only.split(",") if item.strip()]
        if not selected:
            selected = list(ALL_TOOLS)
        extras = [item.strip() for item in args.extra.split(",") if item.strip()]
        for key in extras:
            if key not in selected:
                selected.append(key)
        defs: dict[str, dict[str, Any]] = {**JOB_DEFS, **EXTRA_JOB_DEFS, **DATASET_JOB_DEFS}
        unknown = [key for key in selected if key not in defs and key != "osgb"]
        if unknown:
            raise SystemExit(f"unknown job keys: {unknown}")
        return selected, defs

    def prepare_inputs(*, create_data_dir: bool) -> tuple[Path, bool]:
        """Generate workspace inputs (+ optional OSGB sample) without touching DB/S3/Docker."""
        if create_data_dir:
            data_dir.mkdir(parents=True, exist_ok=True)
        elif not data_dir.is_dir():
            raise SystemExit(f"dataDir does not exist: {data_dir}")
        inputs_dir = data_dir / inputs_rel
        generate_inputs(inputs_dir, gdal_dir=args.gdal_bin_dir.strip() or None, env=env)
        osgb_available = False
        if args.osgb_sample:
            sample = Path(args.osgb_sample).expanduser().resolve()
            if not (sample / "metadata.xml").is_file():
                raise SystemExit(f"--osgb-sample must contain metadata.xml at its root: {sample}")
            shutil.copytree(sample, inputs_dir / "osgb", dirs_exist_ok=True)
            osgb_available = True
            log(f"OSGB sample copied from {sample}")
        return inputs_dir, osgb_available

    conn = None
    s3 = None
    try:
        if args.gen_only:
            # --gen-only is fully offline: validate keys, generate inputs and record the state
            # file without connecting to PostgreSQL/S3 or probing Docker.
            resolve_selection()
            inputs_dir, _ = prepare_inputs(create_data_dir=True)
            log(f"gen-only finished; inputs under {inputs_dir}; run_id={run_id}")
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            write_json(
                STATE_FILE,
                {
                    "run_id": run_id,
                    "data_dir": str(data_dir),
                    "inputs_rel": inputs_rel,
                    "generated_at": datetime.now(UTC).isoformat(),
                },
            )
            return 0

        conn = connect_db(env)
        # If no explicit dataDir was given, prefer the console toolbox settings row when present.
        if not data_dir_text:
            try:
                row = conn.execute(
                    "SELECT data_dir FROM gis_core.gis_toolbox_settings WHERE tenant_id = 0"
                ).fetchone()
            except Exception:
                row = None
            if row and row.get("data_dir"):
                data_dir = Path(row["data_dir"])

        if args.cleanup_only:
            if not args.no_s3_verify:
                try:
                    s3 = build_s3(env)
                except SystemExit as exc:
                    log(f"WARN: {exc}")
            report = cleanup_e2e(conn, s3, env, data_dir)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 1 if report["errors"] else 0

        if not data_dir.is_dir():
            raise SystemExit(f"dataDir does not exist: {data_dir}")

        # ---------------- generate inputs ----------------
        selected, defs = resolve_selection()
        inputs_dir, osgb_available = prepare_inputs(create_data_dir=False)

        # ---------------- preflight ----------------
        if not args.force:
            ok, detail = worker_is_v20()
            if not ok:
                raise SystemExit(
                    f"REFUSING to submit: {detail}. Cut over to the v1.13 Worker first "
                    "(scripts/dev_worker_container.ps1 -Action cutover) or pass --force."
                )
        busy = conn.execute(
            "SELECT id, job_type, status FROM gis_core.gis_jobs "
            "WHERE status IN ('pending','running') ORDER BY id LIMIT 10"
        ).fetchall()
        if busy and not args.allow_busy:
            raise SystemExit(
                "REFUSING to submit while other jobs are pending/running "
                "(they would run before ours): "
                f"{[(row['id'], row['job_type'], row['status']) for row in busy]}. "
                "Wait or pass --allow-busy."
            )

        # ---------------- submit ----------------
        submitted: list[SubmittedJob] = []
        skipped: list[dict[str, str]] = []
        if "osgb" in selected:
            if osgb_available:
                osgb_def = {**OSGB_DEF, "inputs": ["osgb"]}
                submitted.append(
                    submit_job(
                        conn,
                        spec=osgb_def,
                        key="osgb",
                        run_id=run_id,
                        data_dir=data_dir,
                        inputs_rel=inputs_rel,
                    )
                )
            else:
                skipped.append(
                    {
                        "key": "osgb",
                        "reason": (
                            "no real OSGB sample provided "
                            "(pass --osgb-sample <dir with metadata.xml>); "
                            "wrapper/runtime checked separately"
                        ),
                    }
                )
        for key in selected:
            if key == "osgb":
                continue
            submitted.append(
                submit_job(
                    conn,
                    spec=defs[key],
                    key=key,
                    run_id=run_id,
                    data_dir=data_dir,
                    inputs_rel=inputs_rel,
                )
            )

        failure_job: SubmittedJob | None = None
        if args.with_failure_check:
            failure_job = submit_job(
                conn,
                spec=FAILURE_DEF,
                key="failure_white_model",
                run_id=run_id,
                data_dir=data_dir,
                inputs_rel=inputs_rel,
                task_name_override=f"{RUN_PREFIX}_failure",
            )

        all_submitted = [*submitted, *([failure_job] if failure_job else [])]
        state_payload = {
            "run_id": run_id,
            "data_dir": str(data_dir),
            "inputs_rel": inputs_rel,
            "submitted_at": datetime.now(UTC).isoformat(),
            "jobs": [
                {
                    "key": item.spec_key,
                    "job_id": item.job_id,
                    "target_dataset_id": item.target_dataset_id,
                    "task_name": item.task_name,
                    "output_dir": item.output_dir,
                }
                for item in all_submitted
            ],
            "skipped": skipped,
        }
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        write_json(STATE_FILE, state_payload)
        log(f"submitted {len(all_submitted)} jobs; polling up to {args.timeout}s ...")

        terminal = poll_jobs(
            conn, all_submitted, timeout_seconds=args.timeout, poll_seconds=args.poll_seconds
        )

        # ---------------- verify ----------------
        if not args.no_s3_verify:
            try:
                s3 = build_s3(env)
            except SystemExit as exc:
                log(f"WARN: S3 verification disabled: {exc}")
        else:
            log("WARN: S3 verification skipped by --no-s3-verify")

        osgb_toolchain_errors: list[str] = []
        if not osgb_available and not args.skip_osgb_toolchain_check and "osgb" in skipped:
            try:
                osgb_toolchain_errors = verify_osgb_toolchain()
            except Exception as exc:
                osgb_toolchain_errors = [f"OSGB toolchain check failed: {exc}"]

        report: dict[str, Any] = {
            "run_id": run_id,
            "data_dir": str(data_dir),
            "started_verification_at": datetime.now(UTC).isoformat(),
            "jobs": [],
            "skipped": skipped,
            "osgb_toolchain_errors": osgb_toolchain_errors,
            "cleanup": None,
        }
        failed = 0
        for item in submitted:
            row = terminal.get(item.job_id or -1)  # type: ignore[arg-type]
            if row is None:
                row = fetch_jobs(conn, [item.job_id]).get(item.job_id) if item.job_id else None
            if row is None:
                errors = [f"job {item.job_id} not found after polling (timeout or deleted)"]
                warnings: list[str] = []
                evidence: dict[str, Any] = {"key": item.spec_key, "job_id": item.job_id}
            else:
                try:
                    errors, warnings, evidence = verify_job(
                        spec_key=item.spec_key,
                        spec=item.spec,
                        job_row=row,
                        submitted=item,
                        conn=conn,
                        s3=s3,
                        env=env,
                        data_dir=data_dir,
                    )
                except Exception as exc:
                    errors = [f"verification crashed: {type(exc).__name__}: {exc}"]
                    warnings = []
                    evidence = {"key": item.spec_key, "job_id": item.job_id}
            job_report = {
                "key": item.spec_key,
                "job_type": item.spec["job_type"],
                "main": item.spec_key in MAIN_TOOLS,
                "registered": bool(item.target_dataset_id),
                "job_id": item.job_id,
                "target_dataset_id": item.target_dataset_id,
                "output_dir": item.output_dir,
                "status": evidence.get("status"),
                "errors": errors,
                "warnings": warnings,
                "evidence": evidence,
            }
            report["jobs"].append(job_report)
            if errors:
                failed += 1
                log(f"FAIL {item.spec_key} (job {item.job_id}): {errors[0]}")
                for error in errors[1:4]:
                    log(f"     - {error}")
            else:
                warn_text = f" warnings={len(warnings)}" if warnings else ""
                log(f"PASS {item.spec_key} (job {item.job_id}){warn_text}")

        failure_report: dict[str, Any] | None = None
        if failure_job is not None and failure_job.job_id is not None:
            row = terminal.get(failure_job.job_id) or fetch_jobs(conn, [failure_job.job_id]).get(
                failure_job.job_id
            )
            if row is None:
                failure_errors = ["failure-check job did not reach a terminal state"]
                failure_evidence = {"job_id": failure_job.job_id}
            else:
                failure_errors, failure_evidence = verify_failure(
                    job_row=row,
                    target_id=failure_job.target_dataset_id or 0,
                    conn=conn,
                    data_dir=data_dir,
                    output_dir=failure_job.output_dir,
                )
            failure_report = {
                "key": "failure_white_model",
                "job_id": failure_job.job_id,
                "target_dataset_id": failure_job.target_dataset_id,
                "errors": failure_errors,
                "evidence": failure_evidence,
            }
            if failure_errors:
                failed += 1
                log(f"FAIL failure-check: {failure_errors[0]}")
            else:
                log(f"PASS failure-check (job {failure_job.job_id}: dataset failed as expected)")
        report["failure_check"] = failure_report

        if osgb_toolchain_errors:
            # The skipped OSGB task still needs a working Node/wrapper toolchain for future runs.
            failed += 1

        # Main-operator coverage summary
        executed_main = {item["key"] for item in report["jobs"] if item["main"]}
        missing_main = sorted(MAIN_TOOLS - executed_main - {"osgb"})
        jobs_failed = sum(1 for item in report["jobs"] if item["errors"])
        report["summary"] = {
            "jobs_total": len(report["jobs"]),
            "jobs_passed": len(report["jobs"]) - jobs_failed,
            "jobs_failed": jobs_failed,
            "main_executed": sorted(executed_main),
            "main_missing": missing_main,
            "osgb_skipped": any(item["key"] == "osgb" for item in skipped),
            "osgb_toolchain_failed": bool(osgb_toolchain_errors),
            "failure_check_failed": bool(failure_report and failure_report["errors"]),
            "main_complete": not missing_main
            and not any(item["key"] == "osgb" for item in skipped),
        }
        report["finished_at"] = datetime.now(UTC).isoformat()
        report_path = REPORT_DIR / f"e2e_toolbox_report_{run_id}.json"
        write_json(report_path, report)
        log(f"report written to {report_path}")

        if args.cleanup:
            cleanup_report = cleanup_e2e(conn, s3, env, data_dir)
            report["cleanup"] = cleanup_report
            write_json(report_path, report)
            log(f"cleanup: {json.dumps(cleanup_report, ensure_ascii=False)}")
            if cleanup_report["errors"]:
                failed += 1

        # ---------------- console summary ----------------
        print("\n=== E2E SUMMARY ===")
        print(f"run_id={run_id} data_dir={data_dir}")
        print(f"jobs: {report['summary']['jobs_passed']}/{report['summary']['jobs_total']} passed")
        if skipped:
            print("skipped: " + ", ".join(f"{item['key']} ({item['reason']})" for item in skipped))
        if osgb_toolchain_errors:
            print("OSGB toolchain check errors: " + "; ".join(osgb_toolchain_errors))
        for item in report["jobs"]:
            if item["errors"]:
                print(
                    f"  FAILED {item['key']} job={item['job_id']} "
                    f"dataset={item['target_dataset_id']}"
                )
                for error in item["errors"]:
                    print(f"    - {error}")
            elif item["warnings"]:
                print(
                    f"  WARN   {item['key']} job={item['job_id']}: " + "; ".join(item["warnings"])
                )
            else:
                print(
                    f"  PASS   {item['key']} job={item['job_id']} "
                    f"dataset={item['target_dataset_id']}"
                )
        if report["failure_check"]:
            state = "PASS" if not report["failure_check"]["errors"] else "FAIL"
            print(f"  {state}   failure-check job={report['failure_check']['job_id']}")
        if report["summary"]["main_missing"]:
            print("main operators not executed: " + ", ".join(report["summary"]["main_missing"]))
        return 1 if failed else 0
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
