"""3D Tiles 包围体解析、package_3dtiles 与 probe(model_3d/terrain) 管线测试。"""

from __future__ import annotations

import json
import math
import struct
import zipfile
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository, run_gdal_tool

from gis_processor.handlers.base import HandlerError, HandlerRegistry
from gis_processor.handlers.model3d import (
    ecef_to_geodetic,
    enu_to_ecef_transform,
    parse_bounding_volume,
    validate_relative_content_uri,
    validate_single_model_file,
    validate_tileset_document,
)
from gis_processor.handlers.package_3dtiles import Package3DTilesHandler
from gis_processor.handlers.probe import ProbeHandler
from gis_processor.metrics import Metrics
from gis_processor.models import JobMessage
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

_REGION_BBOX = (116.0, 39.0, 117.0, 40.0)


def _run_job(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    handler: Any,
    *,
    job_id: int = 1,
    dataset_id: int = 1,
) -> tuple[JobOutcome, Metrics]:
    job = repo.job_state(job_id)
    metrics = Metrics(registry=CollectorRegistry())
    registry = HandlerRegistry()
    registry.register(handler)
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=metrics,
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )
    outcome = processor.handle_message(
        JobMessage(
            job_id=job_id,
            dataset_id=dataset_id,
            job_type=job.job_type,
            trace_id="trace-model3d",
        ),
        queue=job.queue,
    )
    return outcome, metrics


def _glb_bytes(version: int = 2) -> bytes:
    return b"glTF" + struct.pack("<II", version, 12)


def _write_zip(path: Path, members: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def _region_tileset(
    *,
    extra_children: list[dict[str, Any]] | None = None,
    region: tuple[float, float, float, float] = _REGION_BBOX,
    heights: tuple[float, float] = (50.0, 150.0),
    asset_version: str = "1.1",
) -> dict[str, Any]:
    west, south, east, north = region
    return {
        "asset": {"version": asset_version},
        "geometricError": 128.0,
        "root": {
            "boundingVolume": {
                "region": [
                    math.radians(west),
                    math.radians(south),
                    math.radians(east),
                    math.radians(north),
                    heights[0],
                    heights[1],
                ]
            },
            "geometricError": 64.0,
            "refine": "ADD",
            "content": {"uri": "root.b3dm"},
            "children": extra_children or [],
        },
    }


def _add_model_dataset(
    repo: InMemoryRepository,
    raw_key: str,
    *,
    params: dict[str, Any] | None = None,
    job_type: str = "package_3dtiles",
    category: str = "model_3d",
    dataset_id: int = 1,
) -> None:
    repo.add_dataset(dataset_id, category=category, raw_key=raw_key)
    repo.add_job(
        1,
        dataset_id=dataset_id,
        job_type=job_type,
        queue="heavy" if job_type != "probe" else "light",
        params_json=params or {},
    )


# ----------------------------------------------------------------------
# 纯函数：包围体、URI 与单模型校验
# ----------------------------------------------------------------------
def test_region_bounding_volume_yields_wgs84_bbox_and_center() -> None:
    summary = validate_tileset_document(_region_tileset(heights=(100.0, 200.0)))
    bounding = summary.bounding
    assert bounding.method == "region"
    assert bounding.bbox == pytest.approx(_REGION_BBOX)
    assert bounding.center_lng == pytest.approx(116.5)
    assert bounding.center_lat == pytest.approx(39.5)
    assert bounding.center_alt == pytest.approx(150.0)
    assert summary.tile_count == 1
    assert summary.content_uris == ("root.b3dm",)
    assert summary.asset_version == "1.1"
    assert summary.geometric_error == 128.0


def test_region_ignores_transform_for_wgs84_bounds() -> None:
    payload = _region_tileset()
    payload["root"]["transform"] = enu_to_ecef_transform(116.5, 39.5, 100.0)
    bounding = parse_bounding_volume(payload["root"])
    assert bounding.bbox == pytest.approx(_REGION_BBOX)
    assert bounding.method == "region"


def test_ecef_sphere_bounding_volume_converts_to_wgs84() -> None:
    lng, lat, alt = 116.4, 39.9, 50.0
    transform = enu_to_ecef_transform(lng, lat, alt)
    x, y, z = transform[12], transform[13], transform[14]
    root = {"boundingVolume": {"sphere": [x, y, z, 100.0]}}
    bounding = parse_bounding_volume(root)
    assert bounding.method == "sphere"
    assert bounding.center_lng == pytest.approx(lng, abs=1e-6)
    assert bounding.center_lat == pytest.approx(lat, abs=1e-6)
    assert bounding.center_alt == pytest.approx(alt, abs=1e-3)
    assert bounding.bbox is not None
    assert bounding.bbox[0] < lng < bounding.bbox[2]
    assert bounding.bbox[1] < lat < bounding.bbox[3]
    assert bounding.warnings


def test_local_box_with_enu_transform_converts_to_wgs84() -> None:
    lng, lat, alt = 116.4, 39.9, 50.0
    matrix = enu_to_ecef_transform(lng, lat, alt)
    root = {
        "transform": matrix,
        "boundingVolume": {"box": [0, 0, 0, 120, 0, 0, 0, 80, 0, 0, 0, 40]},
    }
    bounding = parse_bounding_volume(root)
    assert bounding.method == "box"
    assert bounding.center_lng == pytest.approx(lng, abs=1e-5)
    assert bounding.center_lat == pytest.approx(lat, abs=1e-5)
    assert bounding.center_alt == pytest.approx(alt, abs=1e-2)
    assert bounding.bbox is not None
    assert bounding.bbox[0] < lng < bounding.bbox[2]
    assert bounding.bbox[1] < lat < bounding.bbox[3]


def test_ecef_to_geodetic_roundtrip() -> None:
    matrix = enu_to_ecef_transform(121.5, 31.2, 12.0)
    geodetic = ecef_to_geodetic(matrix[12], matrix[13], matrix[14])
    assert geodetic is not None
    lat, lon, alt = geodetic
    assert (lon, lat, alt) == pytest.approx((121.5, 31.2, 12.0), abs=1e-5)
    assert ecef_to_geodetic(0.0, 0.0, 0.0) is None


@pytest.mark.parametrize(
    "root",
    [
        {},
        {"boundingVolume": {"region": [0, 0, 1, 1, 10, 0]}},
        {"boundingVolume": {"sphere": [0, 0, 0, 10]}},
        {"transform": [1, 2, 3], "boundingVolume": {"region": [0, 0, 1, 1, 0, 10]}},
    ],
)
def test_unparseable_bounding_volume_returns_warnings(root: dict[str, Any]) -> None:
    bounding = parse_bounding_volume(root)
    assert bounding.bbox is None
    assert bounding.warnings


@pytest.mark.parametrize(
    "uri",
    [
        "https://evil.example/tile.b3dm",
        "http://127.0.0.1/x",
        "file:///etc/passwd",
        "data:text/plain,hello",
        "javascript:alert(1)",
        "/etc/passwd",
        "//evil.example/x.b3dm",
        "../secret.b3dm",
        "tiles/../../secret.b3dm",
        "tiles/%2e%2e/%2e%2e/secret.b3dm",
        "tiles\\..\\secret.b3dm",
        "tiles/a?x=1",
        "tiles/a#frag",
        "",
        None,
    ],
)
def test_dangerous_content_uri_is_rejected(uri: Any) -> None:
    with pytest.raises(HandlerError):
        validate_relative_content_uri(uri)


@pytest.mark.parametrize("uri", ["root.b3dm", "tiles/0/0/0.b3dm", "textures/tex.png", "model.glb"])
def test_safe_relative_content_uri_is_accepted(uri: str) -> None:
    assert validate_relative_content_uri(uri) == uri


def test_tileset_external_uri_rejected_anywhere_in_tree() -> None:
    payload = _region_tileset(
        extra_children=[
            {
                "boundingVolume": {"box": [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]},
                "geometricError": 0.0,
                "content": {"uri": "https://evil.example/steal.b3dm"},
            }
        ]
    )
    with pytest.raises(HandlerError, match="外部 URL"):
        validate_tileset_document(payload)


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {},
        {"root": []},
        {"root": {"children": "not-a-list"}},
        {"root": {"children": [42]}},
        {"root": {"content": "bad"}},
        {"root": {"boundingVolume": {"region": [0, 0, 1, 1, 0, 10]}}, "geometricError": -1},
    ],
)
def test_invalid_tileset_structure_rejected(payload: Any) -> None:
    with pytest.raises(HandlerError):
        validate_tileset_document(payload)


def test_validate_single_model_file(tmp_path: Path) -> None:
    good_glb = tmp_path / "model.glb"
    good_glb.write_bytes(_glb_bytes())
    assert validate_single_model_file(good_glb) == ("glb", "2.0")

    bad_magic = tmp_path / "bad.glb"
    bad_magic.write_bytes(b"nope" + struct.pack("<II", 2, 12))
    with pytest.raises(HandlerError, match="魔数"):
        validate_single_model_file(bad_magic)

    bad_version = tmp_path / "v1.glb"
    bad_version.write_bytes(_glb_bytes(version=1))
    with pytest.raises(HandlerError, match="版本"):
        validate_single_model_file(bad_version)

    good_gltf = tmp_path / "model.gltf"
    good_gltf.write_text(json.dumps({"asset": {"version": "2.0"}}), encoding="utf-8")
    assert validate_single_model_file(good_gltf) == ("gltf", "2.0")

    relative_gltf = tmp_path / "relative.gltf"
    relative_gltf.write_text(
        json.dumps(
            {
                "asset": {"version": "2.0"},
                "buffers": [{"uri": "model.bin", "byteLength": 4}],
            }
        ),
        encoding="utf-8",
    )
    assert validate_single_model_file(relative_gltf) == ("gltf", "2.0")

    external_gltf = tmp_path / "external.gltf"
    external_gltf.write_text(
        json.dumps(
            {
                "asset": {"version": "2.0"},
                "buffers": [{"uri": "https://evil.example/model.bin", "byteLength": 4}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(HandlerError, match="资源 URI"):
        validate_single_model_file(external_gltf)


# ----------------------------------------------------------------------
# package_3dtiles
# ----------------------------------------------------------------------
def test_package_single_glb_generates_transform_tileset_and_uploads(
    tmp_path: Path, gdal_settings: Any
) -> None:
    raw = tmp_path / "raw-model.glb"
    raw.write_bytes(_glb_bytes() + b"payload")
    storage = FakeStorage(raw_files={"raw/model.glb": raw})
    repo = InMemoryRepository()
    _add_model_dataset(
        repo,
        "raw/model.glb",
        params={"lng": 116.4, "lat": 39.9, "alt": 50.0},
    )

    outcome, _ = _run_job(gdal_settings, repo, storage, Package3DTilesHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.artifact_key == "models/1/tileset.json"
    assert dataset.center_lng == pytest.approx(116.4)
    assert dataset.center_lat == pytest.approx(39.9)
    assert dataset.center_alt == pytest.approx(50.0)
    assert dataset.bbox is not None
    assert dataset.bbox[0] < 116.4 < dataset.bbox[2]
    assert dataset.bbox[1] < 39.9 < dataset.bbox[3]
    assert dataset.meta_json["kind"] == "model_3d"
    assert dataset.meta_json["packagingMode"] == "single_glb"
    assert dataset.meta_json["tileCount"] == 1
    assert dataset.meta_json["modelFileCount"] == 1
    assert "glb" in dataset.meta_json["fileFormats"]
    assert dataset.meta_json["totalBytes"] == len(raw.read_bytes()) + len(
        storage.uploaded["models/1/tileset.json"]
    )

    call = storage.directory_upload_calls[-1]
    assert call["bucket"] == gdal_settings.s3_models_bucket
    assert call["prefix"] == "models/1"
    assert set(storage.uploaded) >= {"models/1/tileset.json", "models/1/model.glb"}
    assert storage.uploaded["models/1/model.glb"] == raw.read_bytes()

    tileset = json.loads(storage.uploaded["models/1/tileset.json"])
    assert tileset["asset"]["version"] == "1.1"
    root = tileset["root"]
    assert root["content"]["uri"] == "model.glb"
    assert len(root["transform"]) == 16
    assert len(root["boundingVolume"]["region"]) == 6
    assert root["transform"][12:15] == pytest.approx(
        enu_to_ecef_transform(116.4, 39.9, 50.0)[12:15]
    )


def test_package_single_glb_without_params_uses_default_origin(
    tmp_path: Path, gdal_settings: Any
) -> None:
    raw = tmp_path / "model.glb"
    raw.write_bytes(_glb_bytes())
    storage = FakeStorage(raw_files={"raw/model.glb": raw})
    repo = InMemoryRepository()
    _add_model_dataset(repo, "raw/model.glb")

    outcome, _ = _run_job(gdal_settings, repo, storage, Package3DTilesHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.center_lng == pytest.approx(0.0)
    assert dataset.center_lat == pytest.approx(0.0)
    assert dataset.center_alt == pytest.approx(0.0)
    assert dataset.bbox == pytest.approx((-0.01, -0.01, 0.01, 0.01))


def test_package_zip_tileset_preserves_package_and_region(
    tmp_path: Path, gdal_settings: Any
) -> None:
    tileset = _region_tileset(
        extra_children=[
            {
                "boundingVolume": {
                    "region": [
                        math.radians(116.0),
                        math.radians(39.0),
                        math.radians(116.5),
                        math.radians(39.5),
                        50.0,
                        100.0,
                    ]
                },
                "geometricError": 0.0,
                "content": {"uri": "tiles/0/0/0.b3dm"},
            }
        ]
    )
    archive = _write_zip(
        tmp_path / "model.zip",
        {
            "wrapper/tileset.json": json.dumps(tileset).encode("utf-8"),
            "wrapper/root.b3dm": b"root-content",
            "wrapper/tiles/0/0/0.b3dm": b"tile-content",
            "outside/ignored.txt": b"ignored",
        },
    )
    storage = FakeStorage(raw_files={"raw/model.zip": archive})
    repo = InMemoryRepository()
    _add_model_dataset(repo, "raw/model.zip")

    outcome, _ = _run_job(gdal_settings, repo, storage, Package3DTilesHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.artifact_key == "models/1/tileset.json"
    assert dataset.bbox == pytest.approx(_REGION_BBOX)
    assert dataset.center_lng == pytest.approx(116.5)
    assert dataset.center_lat == pytest.approx(39.5)
    assert dataset.center_alt == pytest.approx(100.0)
    assert dataset.meta_json["tileCount"] == 2
    assert dataset.meta_json["modelFileCount"] == 2
    assert set(dataset.meta_json["fileFormats"]) >= {"json", "b3dm"}
    assert dataset.meta_json["assetVersion"] == "1.1"
    assert dataset.meta_json["geometricError"] == 128.0
    assert dataset.meta_json["totalBytes"] == (
        len(tileset_json := json.dumps(tileset).encode("utf-8"))
        + len(b"root-content")
        + len(b"tile-content")
    )
    call = storage.directory_upload_calls[-1]
    assert call["bucket"] == gdal_settings.s3_models_bucket
    assert call["prefix"] == "models/1"
    assert set(call["keys"]) == {
        "models/1/tileset.json",
        "models/1/root.b3dm",
        "models/1/tiles/0/0/0.b3dm",
    }
    assert storage.uploaded["models/1/tileset.json"] == tileset_json
    assert storage.uploaded["models/1/tiles/0/0/0.b3dm"] == b"tile-content"
    assert "models/1/outside/ignored.txt" not in storage.uploaded


def test_package_zip_rejects_external_content_uri_before_upload(
    tmp_path: Path, gdal_settings: Any
) -> None:
    tileset = _region_tileset()
    tileset["root"]["content"]["uri"] = "https://evil.example/steal.b3dm"
    archive = _write_zip(
        tmp_path / "evil.zip",
        {"tileset.json": json.dumps(tileset).encode("utf-8")},
    )
    storage = FakeStorage(raw_files={"raw/evil.zip": archive})
    repo = InMemoryRepository()
    _add_model_dataset(repo, "raw/evil.zip")

    outcome, _ = _run_job(gdal_settings, repo, storage, Package3DTilesHandler())

    assert outcome == JobOutcome.RETRY
    job = repo.job_state(1)
    assert job.error_message is not None and "外部 URL" in job.error_message
    assert storage.uploaded == {}
    assert storage.directory_upload_calls == []
    assert repo.dataset_state(1).artifact_key is None


def test_package_zip_without_tileset_or_with_multiple_roots_fails(
    tmp_path: Path, gdal_settings: Any
) -> None:
    cases = {
        "no-tileset": {"model.glb": _glb_bytes()},
        "multiple-roots": {
            "a/tileset.json": json.dumps(_region_tileset()).encode("utf-8"),
            "b/tileset.json": json.dumps(_region_tileset()).encode("utf-8"),
        },
    }
    for name, members in cases.items():
        archive = _write_zip(tmp_path / f"{name}.zip", members)
        storage = FakeStorage(raw_files={f"raw/{name}.zip": archive})
        repo = InMemoryRepository()
        repo.add_dataset(1, category="model_3d", raw_key=f"raw/{name}.zip")
        repo.add_job(1, dataset_id=1, job_type="package_3dtiles", queue="heavy")
        outcome, _ = _run_job(gdal_settings, repo, storage, Package3DTilesHandler())
        assert outcome == JobOutcome.RETRY, name
        job = repo.job_state(1)
        assert job.error_message is not None
        assert "tileset.json" in job.error_message
        assert storage.uploaded == {}


def test_package_zip_rejects_zip_slip(tmp_path: Path, gdal_settings: Any) -> None:
    archive = _write_zip(
        tmp_path / "slip.zip",
        {
            "tileset.json": json.dumps(_region_tileset()).encode("utf-8"),
            "../escape.txt": b"evil",
        },
    )
    storage = FakeStorage(raw_files={"raw/slip.zip": archive})
    repo = InMemoryRepository()
    _add_model_dataset(repo, "raw/slip.zip")

    outcome, _ = _run_job(gdal_settings, repo, storage, Package3DTilesHandler())

    assert outcome == JobOutcome.RETRY
    assert not (tmp_path / "escape.txt").exists()
    assert storage.uploaded == {}


def test_package_zip_falls_back_to_params_location(tmp_path: Path, gdal_settings: Any) -> None:
    tileset = _region_tileset()
    tileset["root"]["boundingVolume"] = {"region": [1, 2, 3]}
    archive = _write_zip(
        tmp_path / "fallback.zip",
        {
            "tileset.json": json.dumps(tileset).encode("utf-8"),
            "root.b3dm": b"content",
        },
    )
    storage = FakeStorage(raw_files={"raw/fallback.zip": archive})
    repo = InMemoryRepository()
    _add_model_dataset(
        repo,
        "raw/fallback.zip",
        params={"lng": 120.5, "lat": 30.2, "alt": 15.0},
    )

    outcome, _ = _run_job(gdal_settings, repo, storage, Package3DTilesHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.center_lng == pytest.approx(120.5)
    assert dataset.center_lat == pytest.approx(30.2)
    assert dataset.center_alt == pytest.approx(15.0)
    assert dataset.bbox is not None
    assert dataset.meta_json["warnings"]
    assert dataset.meta_json["boundingMethod"] == "params_lnglat"


def test_package_rejects_non_model_dataset(tmp_path: Path, gdal_settings: Any) -> None:
    archive = _write_zip(
        tmp_path / "model.zip",
        {"tileset.json": json.dumps(_region_tileset()).encode("utf-8")},
    )
    storage = FakeStorage(raw_files={"raw/model.zip": archive})
    repo = InMemoryRepository()
    _add_model_dataset(repo, "raw/model.zip", category="imagery")

    outcome, _ = _run_job(gdal_settings, repo, storage, Package3DTilesHandler())

    assert outcome == JobOutcome.RETRY
    job = repo.job_state(1)
    assert job.error_message is not None and "model_3d" in job.error_message
    assert storage.uploaded == {}


# ----------------------------------------------------------------------
# probe(model_3d)
# ----------------------------------------------------------------------
def test_probe_model_zip_extracts_tileset_and_center(tmp_path: Path, gdal_settings: Any) -> None:
    tileset = _region_tileset(
        extra_children=[
            {
                "boundingVolume": {"box": [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]},
                "geometricError": 0.0,
                "content": {"uri": "tiles/0/0/0.b3dm"},
            }
        ]
    )
    archive = _write_zip(
        tmp_path / "model.zip",
        {
            "pkg/tileset.json": json.dumps(tileset).encode("utf-8"),
            "pkg/root.b3dm": b"r",
            "pkg/tiles/0/0/0.b3dm": b"t",
        },
    )
    storage = FakeStorage(raw_files={"raw/model.zip": archive})
    repo = InMemoryRepository()
    _add_model_dataset(repo, "raw/model.zip", job_type="probe")

    outcome, _ = _run_job(gdal_settings, repo, storage, ProbeHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.artifact_key is None
    assert dataset.bbox == pytest.approx(_REGION_BBOX)
    assert dataset.center_lng == pytest.approx(116.5)
    assert dataset.center_lat == pytest.approx(39.5)
    assert dataset.center_alt == pytest.approx(100.0)
    meta = dataset.meta_json
    assert meta["kind"] == "model_3d"
    assert meta["hasTileset"] is True
    assert meta["tilesetPath"] == "pkg/tileset.json"
    assert meta["assetVersion"] == "1.1"
    assert meta["tileCount"] == 2
    assert meta["modelFileCount"] == 2
    assert set(meta["fileFormats"]) >= {"json", "b3dm"}
    assert meta["totalBytes"] == (len(json.dumps(tileset).encode("utf-8")) + 1 + 1)
    assert meta["boundingMethod"] == "region"
    assert meta["hasLocation"] is True


def test_probe_model_zip_without_tileset_reports_no_tileset(
    tmp_path: Path, gdal_settings: Any
) -> None:
    archive = _write_zip(
        tmp_path / "loose.zip",
        {"models/a.glb": _glb_bytes(), "models/b.glb": _glb_bytes()},
    )
    storage = FakeStorage(raw_files={"raw/loose.zip": archive})
    repo = InMemoryRepository()
    _add_model_dataset(repo, "raw/loose.zip", job_type="probe")

    outcome, _ = _run_job(gdal_settings, repo, storage, ProbeHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.meta_json["hasTileset"] is False
    assert dataset.meta_json["modelFileCount"] == 2
    assert dataset.meta_json["hasLocation"] is False
    assert dataset.meta_json["warnings"]
    assert dataset.center_lng is None


def test_probe_single_glb_uses_params_location_or_none(tmp_path: Path, gdal_settings: Any) -> None:
    raw = tmp_path / "model.glb"
    raw.write_bytes(_glb_bytes())
    storage = FakeStorage(raw_files={"raw/model.glb": raw})

    repo = InMemoryRepository()
    _add_model_dataset(
        repo,
        "raw/model.glb",
        job_type="probe",
        params={"lng": 121.5, "lat": 31.2, "alt": 8.0},
    )
    outcome, _ = _run_job(gdal_settings, repo, storage, ProbeHandler())
    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.meta_json["hasTileset"] is False
    assert dataset.meta_json["modelFileCount"] == 1
    assert dataset.meta_json["fileFormats"] == ["glb"]
    assert dataset.center_lng == pytest.approx(121.5)
    assert dataset.center_lat == pytest.approx(31.2)
    assert dataset.center_alt == pytest.approx(8.0)
    assert dataset.bbox is not None

    repo2 = InMemoryRepository()
    _add_model_dataset(repo2, "raw/model.glb", job_type="probe")
    outcome2, _ = _run_job(gdal_settings, repo2, storage, ProbeHandler())
    assert outcome2 == JobOutcome.SUCCEEDED
    dataset2 = repo2.dataset_state(1)
    assert dataset2.center_lng is None
    assert dataset2.center_lat is None
    assert dataset2.meta_json["hasLocation"] is False
    assert dataset2.meta_json["warnings"]


# ----------------------------------------------------------------------
# probe(terrain)
# ----------------------------------------------------------------------
def test_probe_terrain_reports_elevation_stats_and_center(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    dem = tmp_path / "dem.tif"
    run_gdal_tool(
        gdal_bin_dir,
        [
            "gdal_create",
            "-of",
            "GTiff",
            "-outsize",
            "16",
            "16",
            "-bands",
            "1",
            "-ot",
            "Int16",
            "-burn",
            "350",
            "-a_srs",
            "EPSG:4326",
            "-a_ullr",
            "116",
            "40",
            "117",
            "39",
            str(dem),
        ],
    )
    storage = FakeStorage(raw_files={"raw/dem.tif": dem})
    repo = InMemoryRepository()
    _add_model_dataset(repo, "raw/dem.tif", job_type="probe", category="terrain")

    outcome, _ = _run_job(gdal_settings, repo, storage, ProbeHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.srid == 4326
    assert dataset.bbox == pytest.approx(_REGION_BBOX)
    assert dataset.center_lng == pytest.approx(116.5)
    assert dataset.center_lat == pytest.approx(39.5)
    assert dataset.center_alt == pytest.approx(350.0)
    meta = dataset.meta_json
    assert meta["kind"] == "terrain"
    assert meta["bandCount"] == 1
    assert meta["dataType"] == "Int16"
    assert meta["minElevation"] == pytest.approx(350.0)
    assert meta["maxElevation"] == pytest.approx(350.0)
    assert meta["meanElevation"] == pytest.approx(350.0)
    assert meta["resolution"] is not None and meta["resolution"] > 0
    assert meta["resolutionUnit"] == "meters"
    assert "noData" in meta


def test_probe_terrain_without_crs_fails_clearly(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    dem = tmp_path / "dem-no-crs.tif"
    run_gdal_tool(
        gdal_bin_dir,
        [
            "gdal_create",
            "-of",
            "GTiff",
            "-outsize",
            "8",
            "8",
            "-bands",
            "1",
            "-ot",
            "Int16",
            "-burn",
            "10",
            str(dem),
        ],
    )
    storage = FakeStorage(raw_files={"raw/dem.tif": dem})
    repo = InMemoryRepository()
    _add_model_dataset(repo, "raw/dem.tif", job_type="probe", category="terrain")

    outcome, _ = _run_job(gdal_settings, repo, storage, ProbeHandler())

    assert outcome == JobOutcome.RETRY
    job = repo.job_state(1)
    assert job.error_message is not None and "坐标系" in job.error_message
    assert repo.dataset_state(1).status == "processing"
