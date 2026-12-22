"""``ingest_gravity_field`` 算子单元测试：解析、规则网格归一化、manifest 与回写。

默认运行（不需要 PostgreSQL/RabbitMQ/真实对象存储）：使用 ``FakeStorage`` +
``InMemoryRepository`` + 内存构造的 CSV/JSON/GFC/NetCDF 夹具。GeoTIFF 用例使用真实
GDAL（``gdal_settings`` fixture，本机无 GDAL 时自动跳过）；NetCDF-4 用例使用
``netCDF4``（未安装时跳过），CDF-1 夹具完全由测试内的纯标准库写出器生成，因此即使
没有 ``netCDF4`` 也能验证纯 Python classic 解析器。
"""

from __future__ import annotations

import io
import json
import math
import stat
import struct
import threading
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository, make_settings, run_gdal_tool

from gis_processor.handlers import gravity_field_core as core
from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.gravity_field_core import (
    GravityEpoch,
    GravityField,
    GravityFieldError,
)
from gis_processor.handlers.ingest_gravity_field import IngestGravityFieldHandler
from gis_processor.metrics import Metrics
from gis_processor.models import Job, JobMessage
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

# ---------------------------------------------------------------------------
# 通用辅助
# ---------------------------------------------------------------------------


def _write(path: Path, content: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_bytes(content)
    return path


def _f32(data: bytes) -> list[float]:
    assert len(data) % 4 == 0
    return list(struct.unpack(f"<{len(data) // 4}f", data))


def _zip_bytes(files: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode("utf-8")
            archive.writestr(name, content)
    return buffer.getvalue()


def _zip_with_symlink(member: str, target: str = "/etc/passwd") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo(member)
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, target)
    return buffer.getvalue()


def _make_field(
    values: list[float] | list[list[float]],
    *,
    width: int = 2,
    height: int = 2,
    epochs: list[tuple[list[float], str | None, str | None]] | None = None,
    unit: str = "mGal",
    field_type: str = "gravity_anomaly",
    quantity: str = "gravity_anomaly",
    source_format: str = "csv",
) -> GravityField:
    if epochs is None:
        epochs = [(list(values), None, None)]  # type: ignore[arg-type]
    epoch_objects = [
        GravityEpoch(values=core.array("d", values_), time=time, label=label)
        for values_, time, label in epochs
    ]
    return GravityField(
        width=width,
        height=height,
        bbox=(10.0, 40.0, 11.0, 41.0),
        epochs=epoch_objects,
        field_type=field_type,
        quantity=quantity,
        unit=unit,
        source_format=source_format,
        spacing=(1.0, 1.0),
    )


# ---------------------------------------------------------------------------
# 数据集/任务/上下文环境（FakeStorage + InMemoryRepository）
# ---------------------------------------------------------------------------


@dataclass
class _Env:
    settings: Any
    repo: InMemoryRepository
    storage: FakeStorage
    key: str
    dataset_id: int
    raw_path: Path


def _env(
    base: Path,
    raw: str | bytes | None,
    *,
    suffix: str = ".csv",
    raw_key: str | None = None,
    category: str = "gravity_field",
    dataset_id: int = 7,
    settings_overrides: dict[str, Any] | None = None,
    raw_bytes_override: bytes | None = None,
) -> _Env:
    base.mkdir(parents=True, exist_ok=True)
    settings = make_settings(base, **(settings_overrides or {}))
    key = raw_key if raw_key is not None else f"raw/gravity_field/source{suffix}"
    raw_path = base / f"uploaded{suffix}"
    if raw_bytes_override is not None:
        raw_path.write_bytes(raw_bytes_override)
    elif raw is not None:
        _write(raw_path, raw)
    storage = FakeStorage(
        {key: raw_path} if (raw is not None or raw_bytes_override is not None) else {}
    )
    repo = InMemoryRepository()
    repo.add_dataset(dataset_id, category=category, raw_key=key, status="processing")
    return _Env(
        settings=settings,
        repo=repo,
        storage=storage,
        key=key,
        dataset_id=dataset_id,
        raw_path=raw_path,
    )


def _context(
    env: _Env,
    *,
    job_id: int = 1,
    job_dataset_id: int | None = None,
    params: dict[str, Any] | None = None,
    dataset: Any = None,
    cancel_event: threading.Event | None = None,
    progress_callback: Any = None,
) -> tuple[JobContext, list[int]]:
    event = cancel_event or threading.Event()
    job = Job(
        id=job_id,
        dataset_id=env.dataset_id if job_dataset_id is None else job_dataset_id,
        job_type="ingest_gravity_field",
        queue="heavy",
        params_json={} if params is None else params,
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=dataset if dataset is not None else env.repo.dataset_state(env.dataset_id),
        settings=env.settings,
        repository=env.repo,
        storage=env.storage,
        runner=GdalRunner(settings=env.settings, cancel_event=event),
        job_dir=env.settings.work_dir / f"job_{job_id}",
        cancel_event=event,
        progress_callback=progress_callback or progress.append,
    )
    return ctx, progress


def _run(env: _Env, **context_kwargs: Any) -> tuple[Any, JobContext, list[int]]:
    ctx, progress = _context(env, **context_kwargs)
    update = IngestGravityFieldHandler().run(ctx)
    return update, ctx, progress


def _manifest(
    env: _Env, *, dataset_id: int | None = None, bucket: str | None = None
) -> dict[str, Any]:
    ds_id = env.dataset_id if dataset_id is None else dataset_id
    actual_bucket = env.settings.s3_gravity_bucket if bucket is None else bucket
    raw = env.storage.directory_uploads[(actual_bucket, f"gravity/{ds_id}/manifest.json")]
    return json.loads(raw.decode("utf-8"))


def _frame(
    env: _Env, index: int = 0, *, dataset_id: int | None = None, bucket: str | None = None
) -> list[float]:
    ds_id = env.dataset_id if dataset_id is None else dataset_id
    actual_bucket = env.settings.s3_gravity_bucket if bucket is None else bucket
    raw = env.storage.directory_uploads[(actual_bucket, f"gravity/{ds_id}/frames/{index:04d}.f32")]
    return _f32(raw)


def _make_processor(settings: Any, repo: InMemoryRepository, storage: FakeStorage) -> JobProcessor:
    registry = HandlerRegistry()
    registry.register(IngestGravityFieldHandler())
    return JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )


def _run_worker(env: _Env, *, job_id: int = 1, params: dict[str, Any] | None = None) -> JobOutcome:
    env.repo.add_job(
        job_id,
        dataset_id=env.dataset_id,
        job_type="ingest_gravity_field",
        queue="heavy",
        params_json=params or {},
    )
    processor = _make_processor(env.settings, env.repo, env.storage)
    return processor.handle_message(
        JobMessage(
            job_id=job_id,
            dataset_id=env.dataset_id,
            job_type="ingest_gravity_field",
            trace_id="trace-gravity",
        ),
        queue="heavy",
    )


# ---------------------------------------------------------------------------
# manifest / 帧编码 / 网格归一化
# ---------------------------------------------------------------------------


def test_build_artifact_encodes_little_endian_frames_and_manifest() -> None:
    field = _make_field(
        [],
        width=2,
        height=2,
        epochs=[
            ([3.0, 4.0, 1.0, 2.0], "2020-01-01", "2020-01-01"),
            ([5.0, math.nan, 7.0, -2.5], "2020-01-02", "2020-01-02"),
        ],
        unit="mGal",
        field_type="gravity_anomaly",
        quantity="gravity_anomaly",
        source_format="csv",
    )
    bundle = core.build_artifact(field, dataset_id=7, source_key="raw/gravity_field/a.csv")
    assert bundle.artifact_key == "gravity/7/manifest.json"
    assert [frame.file for frame in bundle.frames] == ["frames/0000.f32", "frames/0001.f32"]
    # 小端 float32；行优先；北到南。
    assert bundle.frames[0].data == struct.pack("<4f", 3.0, 4.0, 1.0, 2.0)
    frame1 = _f32(bundle.frames[1].data)
    assert frame1[0] == 5.0 and math.isnan(frame1[1])
    assert frame1[2] == 7.0 and frame1[3] == -2.5
    assert bundle.frames[0].value_range == {"min": 1.0, "max": 4.0}
    assert bundle.frames[1].value_range == {"min": -2.5, "max": 7.0}
    assert bundle.frames[1].valid_count == 3
    manifest = bundle.manifest
    assert manifest["schemaVersion"] == "1.0"
    assert manifest["kind"] == "gravity_field"
    assert manifest["generatedBy"] == "ingest_gravity_field"
    assert manifest["datasetId"] == 7
    assert manifest["sourceKey"] == "raw/gravity_field/a.csv"
    assert manifest["sourceFormat"] == "csv"
    assert manifest["fieldType"] == "gravity_anomaly"
    assert manifest["quantity"] == "gravity_anomaly"
    assert manifest["unit"] == "mGal"
    assert manifest["timeVarying"] is True
    assert manifest["frameCount"] == 2
    assert manifest["framePattern"] == "frames/{index:04d}.f32"
    assert manifest["dataType"] == "float32" and manifest["byteOrder"] == "little"
    assert manifest["rowOrder"] == "north_to_south"
    assert manifest["layout"] == "north_to_south"
    assert manifest["ordering"] == "north_to_south"
    assert manifest["lonOrder"] == "ascending"
    assert manifest["bbox"] == [10.0, 40.0, 11.0, 41.0]
    assert manifest["valueRange"] == {"min": -2.5, "max": 7.0}
    assert manifest["validCount"] == 7
    grid = manifest["grid"]
    assert grid["width"] == 2 and grid["height"] == 2
    assert grid["bbox"] == [10.0, 40.0, 11.0, 41.0]
    assert (grid["lonMin"], grid["lonMax"], grid["latMin"], grid["latMax"]) == (
        10.0,
        11.0,
        40.0,
        41.0,
    )
    assert grid["rowOrder"] == grid["ordering"] == grid["layout"] == "north_to_south"
    assert grid["lonOrder"] == "ascending" and grid["columnOrder"] == "ascending"
    assert grid["rowMajor"] is True
    assert grid["dataType"] == "float32" and grid["byteOrder"] == "little"
    assert grid["frameBytes"] == 16 and grid["regular"] is True
    assert grid["spacing"] == {"lon": 1.0, "lat": 1.0}
    assert manifest["epochs"] == [
        {
            "index": 0,
            "file": "frames/0000.f32",
            "time": "2020-01-01",
            "label": "2020-01-01",
            "valueRange": {"min": 1.0, "max": 4.0},
            "validCount": 4,
            "byteLength": 16,
        },
        {
            "index": 1,
            "file": "frames/0001.f32",
            "time": "2020-01-02",
            "label": "2020-01-02",
            "valueRange": {"min": -2.5, "max": 7.0},
            "validCount": 3,
            "byteLength": 16,
        },
    ]
    assert manifest["artifactKey"] == "gravity/7/manifest.json"
    assert "warnings" not in manifest and "sourceContainer" not in manifest

    meta = core.build_dataset_meta(
        manifest, file_count=3, total_bytes=999, artifact_key="gravity/7/manifest.json"
    )
    assert meta["kind"] == "gravity_field"
    assert meta["generator"] == "ingest_gravity_field"
    assert meta["schemaVersion"] == "1.0"
    assert meta["fieldType"] == "gravity_anomaly" and meta["quantity"] == "gravity_anomaly"
    assert meta["unit"] == "mGal" and meta["timeVarying"] is True
    assert meta["frameCount"] == 2 and meta["validCount"] == 7
    assert meta["artifactKey"] == "gravity/7/manifest.json"
    assert meta["sourceKey"] == "raw/gravity_field/a.csv" and meta["sourceFormat"] == "csv"
    assert meta["fileCount"] == 3 and meta["totalBytes"] == 999
    assert meta["fileFormats"] == ["json", "f32"]
    assert meta["grid"] == grid and meta["bbox"] == manifest["bbox"]
    assert meta["valueRange"] == manifest["valueRange"]
    assert [epoch["file"] for epoch in meta["epochs"]] == [
        "frames/0000.f32",
        "frames/0001.f32",
    ]
    assert "byteLength" not in meta["epochs"][0]


def test_build_artifact_static_single_epoch_defaults_label() -> None:
    field = _make_field([1.0, 2.0, 3.0, 4.0])
    field.epochs[0].label = None
    bundle = core.build_artifact(field, dataset_id=3, source_key="raw/gravity_field/a.csv")
    manifest = bundle.manifest
    assert manifest["timeVarying"] is False
    assert manifest["frameCount"] == 1
    assert manifest["epochs"][0]["time"] is None
    assert manifest["epochs"][0]["label"] == "Static field"
    assert manifest["validCount"] == 4


def test_build_artifact_rejects_all_nan_epoch() -> None:
    field = _make_field([math.nan, math.nan, math.nan, math.nan])
    with pytest.raises(GravityFieldError, match="全部为 NaN"):
        core.build_artifact(field, dataset_id=7, source_key="raw/x.csv")


def test_build_artifact_rejects_float32_overflow_and_invalid_arguments() -> None:
    field = _make_field([1.0, 1e40, 2.0, 3.0])
    with pytest.raises(GravityFieldError, match="float32"):
        core.build_artifact(field, dataset_id=7, source_key="raw/x.csv")
    ok = _make_field([1.0, 2.0, 3.0, 4.0])
    with pytest.raises(GravityFieldError, match="dataset_id"):
        core.build_artifact(ok, dataset_id=0, source_key="raw/x.csv")
    with pytest.raises(GravityFieldError, match="dataset_id"):
        core.build_artifact(ok, dataset_id=True, source_key="raw/x.csv")  # type: ignore[arg-type]
    with pytest.raises(GravityFieldError, match="source_key"):
        core.build_artifact(ok, dataset_id=7, source_key="   ")
    broken = _make_field([1.0, 2.0, 3.0, 4.0], source_format="")
    with pytest.raises(GravityFieldError, match="sourceFormat"):
        core.build_artifact(broken, dataset_id=7, source_key="raw/x.csv")


def test_build_artifact_infinite_values_become_nan_and_excluded_from_range() -> None:
    field = _make_field([1.0, math.inf, -math.inf, 4.0])
    bundle = core.build_artifact(field, dataset_id=7, source_key="raw/x.csv")
    frame = _f32(bundle.frames[0].data)
    assert frame[0] == 1.0 and frame[3] == 4.0
    assert math.isnan(frame[1]) and math.isnan(frame[2])
    assert bundle.manifest["valueRange"] == {"min": 1.0, "max": 4.0}
    assert bundle.manifest["validCount"] == 2


def test_normalise_grid_orders_values_and_validates_axes() -> None:
    # 源：lat 升序 [40, 41, 42]，lon 降序 [12, 11, 10]。
    values = [float(row * 10 + col) for row in range(3) for col in range(3)]
    out, lons, lats, lon_step, lat_step = core.normalise_grid(
        [12.0, 11.0, 10.0], [40.0, 41.0, 42.0], values, width=3, height=3
    )
    assert lons == [10.0, 11.0, 12.0]
    assert lats == [42.0, 41.0, 40.0]
    assert (lon_step, lat_step) == (1.0, 1.0)
    # 北到南第一行（lat=42）应为原第 3 行反转：22,21,20；随后 12,11,10；最后 2,1,0。
    assert list(out) == [22.0, 21.0, 20.0, 12.0, 11.0, 10.0, 2.0, 1.0, 0.0]

    # 已经北到南 + 经度升序：值原样返回。
    same, _, _, _, _ = core.normalise_grid(
        [10.0, 11.0], [41.0, 40.0], [1.0, 2.0, 3.0, 4.0], width=2, height=2
    )
    assert list(same) == [1.0, 2.0, 3.0, 4.0]

    with pytest.raises(GravityFieldError, match="规则网格"):
        core.normalise_grid([10.0, 11.0, 13.0], [40.0, 41.0], [1.0] * 6, width=3, height=2)
    with pytest.raises(GravityFieldError, match="严格单调"):
        core.normalise_grid([10.0, 10.0, 11.0], [40.0, 41.0], [1.0] * 6, width=3, height=2)
    with pytest.raises(GravityFieldError, match="严格单调"):
        core.normalise_grid([10.0, 11.0, 10.0], [40.0, 41.0], [1.0] * 6, width=3, height=2)
    with pytest.raises(GravityFieldError, match="纬度"):
        core.normalise_grid([10.0, 11.0], [40.0, 91.0], [1.0] * 4, width=2, height=2)
    with pytest.raises(GravityFieldError, match="数量"):
        core.normalise_grid([10.0, 11.0], [40.0, 41.0], [1.0] * 3, width=2, height=2)
    with pytest.raises(GravityFieldError, match="宽度"):
        core.normalise_grid([10.0], [40.0, 41.0], [1.0, 2.0], width=1, height=2)
    with pytest.raises(GravityFieldError, match="不一致"):
        core.normalise_grid([10.0, 11.0, 12.0], [40.0, 41.0], [1.0] * 4, width=2, height=2)


def test_resolve_metadata_defaults_and_overrides() -> None:
    assert core.resolve_metadata() == ("mGal", "gravity_anomaly", "gravity_anomaly")
    assert core.resolve_metadata(unit="m/s2", quantity="geoid_height") == (
        "m/s2",
        "geoid_height",
        "geoid_height",
    )
    assert core.resolve_metadata(field_type="Gravity Disturbance") == (
        "mGal",
        "gravity_disturbance",
        "gravity_disturbance",
    )
    assert core.resolve_metadata(unit=" ", quantity="", field_type=None) == (
        "mGal",
        "gravity_anomaly",
        "gravity_anomaly",
    )
    assert core.resolve_metadata(quantity="gravity_anomaly", field_type="free_air") == (
        "mGal",
        "free_air",
        "gravity_anomaly",
    )


# ---------------------------------------------------------------------------
# 球谐系数 .gfc / .shc
# ---------------------------------------------------------------------------

GFC_GM = 3.986004415e14
GFC_RADIUS = 6_378_136.3
GFC_C20 = -4.84165143790815e-4
GFC_SCALE = GFC_GM / (GFC_RADIUS * GFC_RADIUS) * 1e5


def _gfc_text(
    coefficients: list[tuple[int, int, float, float]],
    *,
    max_degree: int | None = None,
    norm: str | None = "fully_normalized",
    gm: float | None = GFC_GM,
    radius: float | None = GFC_RADIUS,
    modelname: str = "TEST-MODEL",
    product_type: str = "gravity_field",
    dynamic_lines: list[str] | None = None,
    extra_header: list[str] | None = None,
    keyword: str = "gfc",
    header: bool = True,
) -> str:
    if max_degree is None:
        max_degree = max((degree for degree, _, _, _ in coefficients), default=0)
    lines: list[str] = []
    if header:
        lines += [
            "begin_of_head ========================================",
            f"modelname {modelname}",
            f"product_type {product_type}",
        ]
        if gm is not None:
            lines.append(f"earth_gravity_constant {gm!r}")
        if radius is not None:
            lines.append(f"radius {radius!r}")
        lines.append(f"max_degree {max_degree}")
        if norm is not None:
            lines.append(f"norm {norm}")
        lines += list(extra_header or [])
        lines.append("end_of_head ==========================================")
    lines += [
        f"{keyword} {degree} {order} {c_value:.16e} {s_value:.16e}"
        for degree, order, c_value, s_value in coefficients
    ]
    lines += list(dynamic_lines or [])
    return "\n".join(lines) + "\n"


def _gfc_field(tmp_path: Path, text: str, **kwargs: Any) -> GravityField:
    path = _write(tmp_path / "model.gfc", text)
    return core.parse_spherical_harmonics(path, **kwargs)


def test_gfc_c20_only_matches_analytic_gravity_anomaly(tmp_path: Path) -> None:
    field = _gfc_field(tmp_path, _gfc_text([(0, 0, 1.0, 0.0), (2, 0, GFC_C20, 0.0)]))
    assert field.width == 181 and field.height == 91
    assert field.bbox == (-180.0, -90.0, 180.0, 90.0)
    assert field.spacing == (2.0, 2.0)
    assert (field.unit, field.field_type, field.quantity) == (
        "mGal",
        "gravity_anomaly",
        "gravity_anomaly",
    )
    assert field.source_format == "gfc"
    assert len(field.epochs) == 1
    epoch = field.epochs[0]
    assert epoch.time is None and epoch.label == "TEST-MODEL"
    values = epoch.values
    assert len(values) == 181 * 91
    assert all(math.isfinite(value) for value in values)
    scale = GFC_SCALE
    # P̄20(sinφ) = sqrt(5)/2 * (3 sin²φ - 1)：极点 sqrt(5)，赤道 -sqrt(5)/2。
    assert values[0] == pytest.approx(scale * GFC_C20 * math.sqrt(5.0), rel=1e-12)
    assert values[45 * 181 + 90] == pytest.approx(
        scale * GFC_C20 * (-math.sqrt(5.0) / 2.0), rel=1e-12
    )
    assert values[-1] == pytest.approx(scale * GFC_C20 * math.sqrt(5.0), rel=1e-12)
    # 纯 C20 与经度无关；关于赤道对称。
    for column in (0, 1, 45, 90, 180):
        assert values[45 * 181 + column] == pytest.approx(values[45 * 181], rel=1e-12)
    for row in range(91):
        assert values[row * 181] == pytest.approx(values[(90 - row) * 181], rel=1e-12)
    assert field.metadata["maxDegree"] == 2
    assert field.metadata["synthesisedDegree"] == 2
    assert field.metadata["norm"] == "fully_normalized"
    assert field.metadata["gm"] == GFC_GM and field.metadata["radius"] == GFC_RADIUS
    assert field.warnings == []

    bundle = core.build_artifact(field, dataset_id=5, source_key="raw/gravity_field/model.gfc")
    assert bundle.manifest["timeVarying"] is False
    assert bundle.manifest["frameCount"] == 1
    assert bundle.manifest["unit"] == "mGal"
    assert len(bundle.frames[0].data) == 181 * 91 * 4
    frame = _f32(bundle.frames[0].data)
    assert frame[0] == pytest.approx(values[0], rel=1e-6)
    assert bundle.manifest["valueRange"]["min"] == pytest.approx(
        scale * GFC_C20 * math.sqrt(5.0), rel=1e-6
    )
    assert bundle.manifest["valueRange"]["max"] == pytest.approx(
        scale * GFC_C20 * (-math.sqrt(5.0) / 2.0), rel=1e-6
    )


def test_gfc_longitude_terms_symmetry_and_amplitude(tmp_path: Path) -> None:
    c21 = 1.0e-6
    s21 = 2.0e-6
    c_field = _gfc_field(tmp_path / "c21", _gfc_text([(2, 1, c21, 0.0)]))
    s_field = _gfc_field(tmp_path / "s21", _gfc_text([(2, 1, 0.0, s21)]))
    c_values = c_field.epochs[0].values
    s_values = s_field.epochs[0].values
    # 赤道（row=45）P̄21(0)=0，仅 C21/S21 时整行为 0。
    assert all(value == pytest.approx(0.0, abs=1e-12) for value in c_values[45 * 181 : 46 * 181])
    # C21 项 ∝ cosλ（偶对称），S21 项 ∝ sinλ（奇对称）。
    row = 44 * 181  # lat = +2°（row 0 为 +90°，row 45 为赤道）
    for column in range(1, 91):
        left = c_values[row + 90 - column]
        right = c_values[row + 90 + column]
        assert left == pytest.approx(right, rel=1e-10)
        assert s_values[row + 90 - column] == pytest.approx(-s_values[row + 90 + column], rel=1e-10)
    # 解析值：P̄21(sinφ) = sqrt(15) sinφ cosφ，λ=0 时 C21 项 = sqrt(15) sinφ cosφ。
    lat2 = math.radians(2.0)
    expected = GFC_SCALE * c21 * math.sqrt(15.0) * math.sin(lat2) * math.cos(lat2)
    assert c_values[row + 90] == pytest.approx(expected, rel=1e-10)
    # S21 在 λ=90°（经度列 135 即 lon=90°）达到最大值。
    assert s_values[row + 135] == pytest.approx(
        GFC_SCALE * s21 * math.sqrt(15.0) * math.sin(lat2) * math.cos(lat2), rel=1e-10
    )


def test_gfc_custom_gm_and_radius_scale_values(tmp_path: Path) -> None:
    base = _gfc_field(tmp_path / "base", _gfc_text([(2, 0, GFC_C20, 0.0)]))
    double_gm = _gfc_field(tmp_path / "gm", _gfc_text([(2, 0, GFC_C20, 0.0)], gm=GFC_GM * 2.0))
    double_radius = _gfc_field(
        tmp_path / "r", _gfc_text([(2, 0, GFC_C20, 0.0)], radius=GFC_RADIUS * 2.0)
    )
    for a, b, c in zip(
        base.epochs[0].values,
        double_gm.epochs[0].values,
        double_radius.epochs[0].values,
        strict=True,
    ):
        assert b == pytest.approx(2.0 * a, rel=1e-12)
        assert c == pytest.approx(a / 4.0, rel=1e-12)


def test_gfc_norm_conversions_match_fully_normalized(tmp_path: Path) -> None:
    c20, c21, s21 = GFC_C20, 1.0e-6, 2.0e-6
    full = _gfc_field(
        tmp_path / "full",
        _gfc_text([(2, 0, c20, 0.0), (2, 1, c21, s21), (2, 2, 3.0e-7, -4.0e-7)]),
    )
    unnorm = _gfc_field(
        tmp_path / "unnorm",
        _gfc_text(
            [
                (2, 0, c20 / math.sqrt(5.0), 0.0),
                (2, 1, c21 / math.sqrt(5.0 / 3.0), s21 / math.sqrt(5.0 / 3.0)),
                (2, 2, 3.0e-7 / math.sqrt(10.0 / 24.0), -4.0e-7 / math.sqrt(10.0 / 24.0)),
            ],
            norm="unnormalized",
        ),
    )
    schmidt = _gfc_field(
        tmp_path / "schmidt",
        _gfc_text(
            [
                (2, 0, c20 / math.sqrt(5.0), 0.0),
                (2, 1, c21 / math.sqrt(5.0), s21 / math.sqrt(5.0)),
                (2, 2, 3.0e-7 / math.sqrt(5.0), -4.0e-7 / math.sqrt(5.0)),
            ],
            norm="schmidt_semi_normalized",
        ),
    )
    for other in (unnorm, schmidt):
        assert other.metadata["norm"] != "fully_normalized"
        assert other.warnings and "归一化" in other.warnings[0]
        for a, b in zip(full.epochs[0].values, other.epochs[0].values, strict=True):
            assert b == pytest.approx(a, rel=1e-10, abs=1e-12)


def test_gfc_degree_cap_truncates_high_degrees_and_warns(tmp_path: Path) -> None:
    c20 = GFC_C20
    c40 = 1.0e-7
    capped = _gfc_field(
        tmp_path / "capped",
        _gfc_text([(2, 0, c20, 0.0), (4, 0, c40, 0.0)], max_degree=4),
        max_degree_cap=2,
    )
    reference = _gfc_field(tmp_path / "ref", _gfc_text([(2, 0, c20, 0.0)], max_degree=4))
    assert capped.metadata["synthesisedDegree"] == 2
    assert capped.metadata["maxDegree"] == 4
    assert any("截断" in warning and "2" in warning for warning in capped.warnings)
    for a, b in zip(capped.epochs[0].values, reference.epochs[0].values, strict=True):
        assert a == pytest.approx(b, rel=1e-12)
    # 默认上限 120：130 阶被截断到 120 并 warning。
    big = _gfc_field(
        tmp_path / "big",
        _gfc_text([(2, 0, c20, 0.0), (130, 0, 1.0e-12, 0.0)], max_degree=130),
    )
    assert big.metadata["synthesisedDegree"] == 120
    assert any("120" in warning and "截断" in warning for warning in big.warnings)


def test_gfc_ignores_dynamic_lines_with_warning(tmp_path: Path) -> None:
    static = _gfc_field(tmp_path / "static", _gfc_text([(2, 0, GFC_C20, 0.0)]))
    mixed = _gfc_field(
        tmp_path / "mixed",
        _gfc_text(
            [(2, 0, GFC_C20, 0.0)],
            dynamic_lines=[
                "gfct 2 1 1.0e-9 0.0 0.0 0.0 2002.0 2020.0",
                "trnd 2 0 1.0e-11 0.0 0.0 0.0",
                "acos 2 1 1.0e-9 0.0 1.0 0.0 2005.0",
            ],
        ),
    )
    assert any("已忽略 3 条" in warning for warning in mixed.warnings)
    for a, b in zip(static.epochs[0].values, mixed.epochs[0].values, strict=True):
        assert a == pytest.approx(b, rel=1e-12)
    only_dynamic = _write(
        tmp_path / "only_dynamic.gfc",
        _gfc_text([], max_degree=4, dynamic_lines=["gfct 2 0 1.0e-9 0.0 0.0 0.0"]),
    )
    with pytest.raises(GravityFieldError, match="静态"):
        core.parse_spherical_harmonics(only_dynamic)


def test_gfc_shc_model_keyword_and_bare_numeric_lines(tmp_path: Path) -> None:
    coefficients = [(0, 0, 1.0, 0.0), (2, 0, GFC_C20, 0.0), (2, 1, 1.0e-6, 2.0e-6)]
    reference = _gfc_field(tmp_path / "ref", _gfc_text(coefficients))
    shc = _gfc_field(
        tmp_path / "model.shc",
        _gfc_text(coefficients, keyword="model"),
        source_format="shc",
    )
    assert shc.source_format == "shc"
    for a, b in zip(reference.epochs[0].values, shc.epochs[0].values, strict=True):
        assert a == pytest.approx(b, rel=1e-12)
    bare = _gfc_field(
        tmp_path / "bare.gfc",
        _gfc_text(coefficients, header=False, keyword=""),
    )
    # header=False 时每行形如 " 2 0 c s"；首字符为空格，解析器仍应识别为数据行。
    for a, b in zip(reference.epochs[0].values, bare.epochs[0].values, strict=True):
        assert a == pytest.approx(b, rel=1e-12)


def test_gfc_missing_gm_radius_warns_and_uses_defaults(tmp_path: Path) -> None:
    field = _gfc_field(
        tmp_path / "defaults",
        _gfc_text([(2, 0, GFC_C20, 0.0)], gm=None, radius=None),
    )
    assert field.metadata["gm"] == GFC_GM and field.metadata["radius"] == GFC_RADIUS
    joined = " ".join(field.warnings)
    assert "默认 GM" in joined and "默认 R" in joined


@pytest.mark.parametrize(
    ("label", "text", "pattern"),
    [
        (
            "l_lt_m",
            _gfc_text([(2, 0, GFC_C20, 0.0)]) + "gfc 2 3 1.0e-6 0.0\n",
            "非法",
        ),
        (
            "duplicate",
            _gfc_text([(2, 0, GFC_C20, 0.0)]) + "gfc 2 0 1.0e-6 0.0\n",
            "重复",
        ),
        (
            "l_gt_max_degree",
            _gfc_text([(2, 0, GFC_C20, 0.0), (4, 0, 1.0e-7, 0.0)], max_degree=2),
            "max_degree",
        ),
        (
            "max_degree_zero",
            _gfc_text([(2, 0, GFC_C20, 0.0)], max_degree=0),
            "max_degree",
        ),
        (
            "max_degree_one",
            _gfc_text([(1, 0, 1.0e-9, 0.0)], max_degree=1),
            "不足 2 阶",
        ),
        (
            "only_degree_one",
            _gfc_text([(1, 0, 1.0e-9, 0.0)], max_degree=2),
            "不足 2 阶",
        ),
        (
            "bad_norm",
            _gfc_text([(2, 0, GFC_C20, 0.0)], norm="mystery"),
            "归一化",
        ),
        (
            "nan_coefficient",
            _gfc_text([(2, 0, GFC_C20, 0.0)]) + "gfc 2 1 nan 0.0\n",
            "有限数值",
        ),
        (
            "bad_keyword",
            _gfc_text([(2, 0, GFC_C20, 0.0)]) + "bogus 2 1 1.0e-6 0.0\n",
            "无法识别",
        ),
        (
            "short_line",
            _gfc_text([(2, 0, GFC_C20, 0.0)]) + "gfc 2 1 1.0e-6\n",
            "字段不足",
        ),
        (
            "bad_gm",
            _gfc_text([(2, 0, GFC_C20, 0.0)], gm=-1.0),
            "GM",
        ),
        (
            "bad_radius",
            _gfc_text([(2, 0, GFC_C20, 0.0)], radius=0.0),
            "半径",
        ),
        (
            "no_coefficients",
            "begin_of_head =====\nmodelname X\nmax_degree 4\nend_of_head =====\n",
            "未找到任何球谐系数",
        ),
    ],
)
def test_gfc_malformed_documents_rejected(
    tmp_path: Path, label: str, text: str, pattern: str
) -> None:
    path = _write(tmp_path / f"{label}.gfc", text)
    with pytest.raises(GravityFieldError, match=pattern):
        core.parse_spherical_harmonics(path)


def test_gfc_empty_binary_and_truncated_documents_rejected(tmp_path: Path) -> None:
    empty = _write(tmp_path / "empty.gfc", "")
    with pytest.raises(GravityFieldError, match="为空"):
        core.parse_spherical_harmonics(empty)
    binary = _write(tmp_path / "binary.gfc", b"gfc\x00\x00\x00\x01\x02")
    with pytest.raises(GravityFieldError, match="二进制"):
        core.parse_spherical_harmonics(binary)
    # 只有 begin_of_head、没有 end_of_head / 数据行：无静态系数。
    truncated = _write(tmp_path / "truncated.gfc", "begin_of_head =====\nmodelname X\n")
    with pytest.raises(GravityFieldError):
        core.parse_spherical_harmonics(truncated)


def test_gfc_product_type_warning_and_cancellation(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "topo.gfc",
        _gfc_text([(2, 0, GFC_C20, 0.0)], product_type="topography"),
    )
    field = core.parse_spherical_harmonics(path)
    assert any("product_type" in warning for warning in field.warnings)

    calls: list[int] = []

    def cancel_after_two() -> None:
        calls.append(1)
        if len(calls) >= 2:
            raise TaskCanceledError("stop")

    with pytest.raises(TaskCanceledError):
        core.parse_spherical_harmonics(path, cancel_check=cancel_after_two)
    assert len(calls) == 2


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

CSV_LONG = "lon,lat,value\n13,40,1\n12,40,2\n11,40,3\n13,41,4\n12,41,5\n11,41,6\n"
CSV_LONG_TWO_EPOCHS = (
    "lon,lat,value,time\n"
    "13,40,1,2020-01-01\n12,40,2,2020-01-01\n11,40,3,2020-01-01\n"
    "13,41,4,2020-01-01\n12,41,,2020-01-01\n11,41,6,2020-01-01\n"
    "13,40,10,2020-01-02\n12,40,20,2020-01-02\n11,40,30,2020-01-02\n"
    "13,41,40,2020-01-02\n12,41,50,2020-01-02\n11,41,60,2020-01-02\n"
)


def test_csv_long_static_normalises_grid_order(tmp_path: Path) -> None:
    path = _write(tmp_path / "grid.csv", CSV_LONG)
    field = core.parse_csv(path)
    assert (field.width, field.height) == (3, 2)
    assert field.bbox == (11.0, 40.0, 13.0, 41.0)
    assert field.spacing == (1.0, 1.0)
    assert (field.unit, field.field_type, field.quantity) == (
        "mGal",
        "gravity_anomaly",
        "gravity_anomaly",
    )
    assert field.source_format == "csv"
    assert len(field.epochs) == 1
    assert field.epochs[0].time is None and field.epochs[0].label == "Static field"
    # 北到南（lat=41 行在前）、经度升序：lat41 -> lon11,12,13 = 6,5,4；lat40 -> 3,2,1。
    assert list(field.epochs[0].values) == [6.0, 5.0, 4.0, 3.0, 2.0, 1.0]
    bundle = core.build_artifact(field, dataset_id=7, source_key="raw/gravity_field/grid.csv")
    assert bundle.manifest["timeVarying"] is False
    assert bundle.manifest["valueRange"] == {"min": 1.0, "max": 6.0}
    assert _f32(bundle.frames[0].data) == [6.0, 5.0, 4.0, 3.0, 2.0, 1.0]


def test_csv_long_multi_epoch_missing_cell_and_time_column(tmp_path: Path) -> None:
    path = _write(tmp_path / "epochs.csv", CSV_LONG_TWO_EPOCHS)
    field = core.parse_csv(path)
    assert len(field.epochs) == 2
    assert [epoch.time for epoch in field.epochs] == ["2020-01-01", "2020-01-02"]
    assert [epoch.label for epoch in field.epochs] == ["2020-01-01", "2020-01-02"]
    first = list(field.epochs[0].values)
    assert first[1] != first[1]  # NaN（lat=41, lon=12 缺失）
    assert [value for value in first if not math.isnan(value)] == [6.0, 4.0, 3.0, 2.0, 1.0]
    assert any("缺少 1 个网格点" in warning for warning in field.warnings)
    assert list(field.epochs[1].values) == [60.0, 50.0, 40.0, 30.0, 20.0, 10.0]
    bundle = core.build_artifact(field, dataset_id=7, source_key="raw/gravity_field/epochs.csv")
    assert bundle.manifest["timeVarying"] is True
    assert bundle.manifest["frameCount"] == 2
    assert bundle.manifest["epochs"][1]["time"] == "2020-01-02"
    assert bundle.manifest["validCount"] == 11
    assert bundle.frames[0].valid_count == 5
    assert bundle.frames[0].value_range == {"min": 1.0, "max": 6.0}


def test_csv_metadata_comments_override_unit_quantity_time_and_label(tmp_path: Path) -> None:
    text = (
        "# unit: m/s2\n"
        "# quantity: geoid_height\n"
        "# time: 2020-05-01\n"
        "# label: May field\n"
        "% ignored free-form comment\n"
        "lon,lat,value\n10,40,1\n11,40,2\n10,41,3\n11,41,4\n"
    )
    field = core.parse_csv(_write(tmp_path / "meta.csv", text))
    assert field.unit == "m/s2"
    assert field.field_type == "geoid_height" and field.quantity == "geoid_height"
    assert field.epochs[0].time == "2020-05-01"
    assert field.epochs[0].label == "May field"
    assert field.bbox == (10.0, 40.0, 11.0, 41.0)


def test_csv_headerless_three_columns(tmp_path: Path) -> None:
    text = "10,40,1\n11,40,2\n10,41,3\n11,41,4\n"
    field = core.parse_csv(_write(tmp_path / "headerless.csv", text))
    assert (field.width, field.height) == (2, 2)
    assert list(field.epochs[0].values) == [3.0, 4.0, 1.0, 2.0]


def test_csv_matrix_form_with_blank_cell(tmp_path: Path) -> None:
    text = "# unit: mGal\nlat\\lon,13,12,11\n40,1,2,3\n41,4,,6\n"
    field = core.parse_csv(_write(tmp_path / "matrix.csv", text))
    assert (field.width, field.height) == (3, 2)
    assert field.bbox == (11.0, 40.0, 13.0, 41.0)
    values = list(field.epochs[0].values)
    assert values[0] == 6.0 and values[3] == 3.0 and math.isnan(values[1])
    assert any("缺失单元格" in warning for warning in field.warnings)
    assert field.metadata["layout"] == "matrix"


def test_csv_matrix_semicolon_delimiter_and_quoted_values(tmp_path: Path) -> None:
    text = 'lat\\lon;10;11\n40;"1.5";"2.5"\n41;"3.5";"4.5"\n'
    field = core.parse_csv(_write(tmp_path / "semi.csv", text))
    assert list(field.epochs[0].values) == [3.5, 4.5, 1.5, 2.5]
    assert field.bbox == (10.0, 40.0, 11.0, 41.0)


def test_csv_depth_column_selects_surface_layer(tmp_path: Path) -> None:
    text = (
        "lon,lat,depth,value\n"
        "10,40,0,1\n11,40,0,2\n10,41,0,3\n11,41,0,4\n"
        "10,40,100,100\n11,40,100,200\n10,41,100,300\n11,41,100,400\n"
    )
    field = core.parse_csv(_write(tmp_path / "depth.csv", text))
    assert list(field.epochs[0].values) == [3.0, 4.0, 1.0, 2.0]
    assert any("深度层" in warning and "depth='0'" in warning for warning in field.warnings)


def test_csv_z_column_is_value_when_no_value_column(tmp_path: Path) -> None:
    text = "lon,lat,z\n10,40,1\n11,40,2\n10,41,3\n11,41,4\n"
    field = core.parse_csv(_write(tmp_path / "z.csv", text))
    assert list(field.epochs[0].values) == [3.0, 4.0, 1.0, 2.0]
    assert field.warnings == []


def test_csv_long_with_extra_uncertainty_column_prefers_named_value(tmp_path: Path) -> None:
    text = "lon,lat,value,sigma\n10,40,1,0.1\n11,40,2,0.2\n10,41,3,0.3\n11,41,4,0.4\n"
    field = core.parse_csv(_write(tmp_path / "sigma.csv", text))
    assert list(field.epochs[0].values) == [3.0, 4.0, 1.0, 2.0]


def test_csv_long_with_unrecognised_value_column_and_extra_column_rejected(
    tmp_path: Path,
) -> None:
    text = "lon,lat,foo,bar\n10,40,1,2\n11,40,3,4\n10,41,5,6\n11,41,7,8\n"
    with pytest.raises(GravityFieldError, match="数值列"):
        core.parse_csv(_write(tmp_path / "ambig.csv", text))


def test_csv_irregular_and_duplicate_grids_rejected(tmp_path: Path) -> None:
    irregular = _write(
        tmp_path / "irregular.csv",
        "lon,lat,value\n10,40,1\n11,40,2\n13,40,3\n10,41,4\n11,41,5\n13,41,6\n",
    )
    with pytest.raises(GravityFieldError, match="规则网格"):
        core.parse_csv(irregular)
    duplicate = _write(
        tmp_path / "duplicate.csv",
        "lon,lat,value\n10,40,1\n10,40,2\n11,40,3\n10,41,4\n11,41,5\n",
    )
    with pytest.raises(GravityFieldError, match="重复"):
        core.parse_csv(duplicate)
    # 同一点不同时间允许（不同历元）。
    multi = _write(
        tmp_path / "multi.csv",
        "lon,lat,value,time\n10,40,1,a\n11,40,2,a\n10,41,3,a\n11,41,4,a\n"
        "10,40,5,b\n11,40,6,b\n10,41,7,b\n11,41,8,b\n",
    )
    field = core.parse_csv(multi)
    assert [epoch.time for epoch in field.epochs] == ["a", "b"]


def test_csv_all_nan_and_invalid_values_rejected(tmp_path: Path) -> None:
    all_nan = _write(
        tmp_path / "nan.csv", "lon,lat,value\n10,40,\n11,40,nan\n10,41,NA\n11,41,null\n"
    )
    with pytest.raises(GravityFieldError, match="全部为 NaN"):
        core.parse_csv(all_nan)
    bad = _write(tmp_path / "bad.csv", "lon,lat,value\n10,40,1\n11,40,oops\n10,41,3\n11,41,4\n")
    with pytest.raises(GravityFieldError, match="有效数值"):
        core.parse_csv(bad)
    out_of_range = _write(
        tmp_path / "range.csv", "lon,lat,value\n10,40,1\n11,40,2\n10,91,3\n11,41,4\n"
    )
    with pytest.raises(GravityFieldError, match="纬度"):
        core.parse_csv(out_of_range)


def test_csv_structural_errors(tmp_path: Path) -> None:
    with pytest.raises(GravityFieldError, match="为空"):
        core.parse_csv(_write(tmp_path / "empty.csv", ""))
    with pytest.raises(GravityFieldError, match="仅包含注释"):
        core.parse_csv(_write(tmp_path / "comments.csv", "# unit: mGal\n# nothing\n"))
    with pytest.raises(GravityFieldError, match="经度或纬度"):
        core.parse_csv(_write(tmp_path / "nocoord.csv", "x,value\n10,1\n11,2\n"))
    with pytest.raises(GravityFieldError, match="列"):
        core.parse_csv(_write(tmp_path / "ragged.csv", "lon,lat,value\n10,40,1\n11,40\n10,41,3\n"))
    with pytest.raises(GravityFieldError, match="表头"):
        core.parse_csv(
            _write(
                tmp_path / "dupcols.csv",
                "lon,lat,value,value\n10,40,1,2\n11,40,3,4\n10,41,5,6\n11,41,7,8\n",
            )
        )
    with pytest.raises(GravityFieldError, match="3 列"):
        core.parse_csv(_write(tmp_path / "fourcol.csv", "10,40,1,2\n11,40,3,4\n"))
    with pytest.raises(GravityFieldError, match="经度"):
        core.parse_csv(_write(tmp_path / "badlon.csv", "lon,lat,value\n10,40,1\nx,40,2\n10,41,3\n"))
    with pytest.raises(GravityFieldError, match="列"):
        core.parse_csv(_write(tmp_path / "matrix_ragged.csv", "lat\\lon,10,11\n40,1,2\n41,3\n"))


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------


def _json_file(tmp_path: Path, name: str, payload: Any) -> Path:
    return _write(tmp_path / name, json.dumps(payload))


def test_json_grid_epochs_bbox_row_order_and_nested_values(tmp_path: Path) -> None:
    payload = {
        "grid": {"width": 3, "height": 2, "bbox": [10, 40, 12, 41], "rowOrder": "south_to_north"},
        "epochs": [
            {"time": "2020-01-01", "values": [1, 2, 3, 4, 5, 6]},
            {"time": "2021-01-01", "label": "Second", "data": [[10, 20, 30], [40, 50, 60]]},
        ],
        "unit": "m/s2",
        "quantity": "gravity_disturbance",
    }
    field = core.parse_json(_json_file(tmp_path, "grid.json", payload))
    assert (field.width, field.height) == (3, 2)
    assert field.bbox == (10.0, 40.0, 12.0, 41.0)
    assert field.spacing == (1.0, 1.0)
    assert (field.unit, field.field_type, field.quantity) == (
        "m/s2",
        "gravity_disturbance",
        "gravity_disturbance",
    )
    assert [epoch.time for epoch in field.epochs] == ["2020-01-01", "2021-01-01"]
    assert [epoch.label for epoch in field.epochs] == ["2020-01-01", "Second"]
    # south_to_north 输入：第一行是 lat=40（南），需翻转到北到南。
    assert list(field.epochs[0].values) == [4.0, 5.0, 6.0, 1.0, 2.0, 3.0]
    assert list(field.epochs[1].values) == [40.0, 50.0, 60.0, 10.0, 20.0, 30.0]
    assert field.source_format == "json"
    bundle = core.build_artifact(field, dataset_id=7, source_key="raw/gravity_field/grid.json")
    assert bundle.manifest["timeVarying"] is True
    assert bundle.manifest["valueRange"] == {"min": 1.0, "max": 60.0}
    assert _f32(bundle.frames[1].data)[:3] == [40.0, 50.0, 60.0]


def test_json_grid_lon_order_descending_and_lon_lat_arrays(tmp_path: Path) -> None:
    payload = {
        "grid": {
            "width": 3,
            "height": 2,
            "bbox": [10, 40, 12, 41],
            "lonOrder": "descending",
            "rowOrder": "north_to_south",
        },
        "values": [1, 2, 3, 4, 5, 6],
    }
    field = core.parse_json(_json_file(tmp_path, "lon_desc.json", payload))
    # 输入列经度 [12, 11, 10]，翻转后 lat=41 行 -> lon 10,11,12 = 3,2,1；lat=40 行 -> 6,5,4。
    assert list(field.epochs[0].values) == [3.0, 2.0, 1.0, 6.0, 5.0, 4.0]
    assert field.epochs[0].label == "Static field"

    arrays = {
        "grid": {"lon": [12.0, 11.0, 10.0], "lat": [40.0, 41.0]},
        "values": [[1, 2, 3], [4, 5, 6]],
        "time": "2020-06-01",
        "label": "June",
    }
    field = core.parse_json(_json_file(tmp_path, "arrays_grid.json", arrays))
    assert field.bbox == (10.0, 40.0, 12.0, 41.0)
    # 输入 lat 升序、lon 降序：翻转后北到南（lat=41 行在前）、经度升序。
    assert list(field.epochs[0].values) == [6.0, 5.0, 4.0, 3.0, 2.0, 1.0]
    assert field.epochs[0].time == "2020-06-01" and field.epochs[0].label == "June"


def test_json_top_level_lon_lat_values_with_nested_transposed_shape(tmp_path: Path) -> None:
    # values 为 [width][height] 时（2x2 方阵有歧义，用 3x2 验证转置识别）。
    payload = {"lon": [10.0, 11.0, 12.0], "lat": [40.0, 41.0], "values": [[1, 2], [3, 4], [5, 6]]}
    field = core.parse_json(_json_file(tmp_path, "arrays.json", payload))
    assert (field.width, field.height) == (3, 2)
    # 转置后：lat=41 行 [5,6]? 原始 values[lon][lat]：lat=41 -> [2,4,6]；lat=40 -> [1,3,5]。
    assert list(field.epochs[0].values) == [2.0, 4.0, 6.0, 1.0, 3.0, 5.0]
    assert field.metadata["layout"] == "arrays"


def test_json_variables_form_with_time(tmp_path: Path) -> None:
    payload = {
        "variables": {
            "lon": [10, 11],
            "lat": [40, 41],
            "time": ["2020-01-01", "2020-01-02"],
            "gravity": [1, 2, 3, 4, 5, 6, 7, 8],
        },
        "unit": "mGal",
        "quantity": "gravity_anomaly",
    }
    field = core.parse_json(_json_file(tmp_path, "vars.json", payload))
    assert [epoch.time for epoch in field.epochs] == ["2020-01-01", "2020-01-02"]
    assert list(field.epochs[0].values) == [3.0, 4.0, 1.0, 2.0]
    assert list(field.epochs[1].values) == [7.0, 8.0, 5.0, 6.0]
    assert field.metadata["layout"] == "variables"
    nested = {
        "variables": {
            "longitude": [10, 11],
            "latitude": [40, 41],
            "epoch": ["a", "b"],
            "anomaly": [[1, 2, 3, 4], [[5, 6], [7, 8]]],
        }
    }
    # 第一个历元扁平 4 个值，第二个历元为 [height][width] 嵌套；两者都应被接受。
    field = core.parse_json(_json_file(tmp_path, "vars_nested.json", nested))
    assert list(field.epochs[0].values) == [3.0, 4.0, 1.0, 2.0]
    assert list(field.epochs[1].values) == [7.0, 8.0, 5.0, 6.0]
    # 时间变量长度与数值长度不一致 → 报错。
    broken = {
        "variables": {
            "lon": [10, 11],
            "lat": [40, 41],
            "time": ["a", "b", "c"],
            "gravity": [1, 2, 3, 4],
        }
    }
    with pytest.raises(GravityFieldError, match="不一致"):
        core.parse_json(_json_file(tmp_path, "vars_broken.json", broken))


def test_json_records_forms(tmp_path: Path) -> None:
    records = [
        {"lon": 10, "lat": 40, "value": 1, "time": "t0"},
        {"lon": 11, "lat": 40, "value": 2, "time": "t0"},
        {"lon": 10, "lat": 41, "value": 3, "time": "t0"},
        {"lon": 11, "lat": 41, "value": 4, "time": "t0"},
        {"lon": 10, "lat": 40, "value": 5, "time": "t1"},
        {"lon": 11, "lat": 40, "value": 6, "time": "t1"},
        {"lon": 10, "lat": 41, "value": 7, "time": "t1"},
        {"lon": 11, "lat": 41, "value": 8, "time": "t1"},
    ]
    field = core.parse_json(_json_file(tmp_path, "records_list.json", records))
    assert [epoch.time for epoch in field.epochs] == ["t0", "t1"]
    assert list(field.epochs[0].values) == [3.0, 4.0, 1.0, 2.0]
    assert list(field.epochs[1].values) == [7.0, 8.0, 5.0, 6.0]
    wrapped = {"records": records, "unit": "m/s2", "quantity": "gravity_anomaly"}
    field = core.parse_json(_json_file(tmp_path, "records_obj.json", wrapped))
    assert field.unit == "m/s2"
    assert field.metadata["layout"] == "long"
    assert not any("多个深度层" in warning for warning in field.warnings)
    points = {"points": [dict(item, depth=0) for item in records], "unit": "mGal"}
    field = core.parse_json(_json_file(tmp_path, "points.json", points))
    assert len(field.epochs) == 2
    rows = {"rows": records}
    assert len(core.parse_json(_json_file(tmp_path, "rows.json", rows)).epochs) == 2


def test_json_single_epoch_top_level_width_height_bbox(tmp_path: Path) -> None:
    payload = {
        "width": 3,
        "height": 2,
        "bbox": [10, 40, 12, 41],
        "values": [1, 2, 3, 4, 5, 6],
        "unit": "mGal",
    }
    field = core.parse_json(_json_file(tmp_path, "single.json", payload))
    assert (field.width, field.height) == (3, 2)
    assert field.bbox == (10.0, 40.0, 12.0, 41.0)
    assert field.epochs[0].time is None and field.epochs[0].label == "Static field"
    assert list(field.epochs[0].values) == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    bundle = core.build_artifact(field, dataset_id=7, source_key="raw/gravity_field/single.json")
    assert bundle.manifest["timeVarying"] is False


def test_json_null_values_become_nan_and_excluded_from_range(tmp_path: Path) -> None:
    payload = {
        "lon": [10, 11],
        "lat": [40, 41],
        "values": [1, None, 3, 4],
    }
    field = core.parse_json(_json_file(tmp_path, "nulls.json", payload))
    values = list(field.epochs[0].values)
    assert math.isnan(values[3])
    assert [value for value in values if not math.isnan(value)] == [3.0, 4.0, 1.0]
    bundle = core.build_artifact(field, dataset_id=7, source_key="raw/gravity_field/nulls.json")
    assert bundle.manifest["valueRange"] == {"min": 1.0, "max": 4.0}
    assert bundle.manifest["validCount"] == 3


@pytest.mark.parametrize(
    ("label", "payload", "pattern"),
    [
        ("missing_bbox", {"width": 2, "height": 2, "values": [1, 2, 3, 4]}, "bbox|范围"),
        (
            "bad_row_order",
            {
                "grid": {"width": 2, "height": 2, "bbox": [10, 40, 11, 41], "rowOrder": "diagonal"},
                "values": [1, 2, 3, 4],
            },
            "rowOrder",
        ),
        (
            "bad_lon_order",
            {
                "grid": {"width": 2, "height": 2, "bbox": [10, 40, 11, 41], "lonOrder": "sideways"},
                "values": [1, 2, 3, 4],
            },
            "lonOrder",
        ),
        (
            "wrong_length",
            {"grid": {"width": 2, "height": 2, "bbox": [10, 40, 11, 41]}, "values": [1, 2, 3]},
            "不一致",
        ),
        (
            "bad_nested_shape",
            {
                "grid": {"width": 2, "height": 2, "bbox": [10, 40, 11, 41]},
                "values": [[1, 2, 3], [4, 5, 6]],
            },
            "嵌套形状",
        ),
        (
            "empty_epochs",
            {"grid": {"width": 2, "height": 2, "bbox": [10, 40, 11, 41]}, "epochs": []},
            "非空数组",
        ),
        (
            "epoch_missing_values",
            {
                "grid": {"width": 2, "height": 2, "bbox": [10, 40, 11, 41]},
                "epochs": [{"time": "t"}],
            },
            "values/data",
        ),
        (
            "mixed_types",
            {"lon": [10, 11], "lat": [40, 41], "values": [1, [2], 3, 4]},
            "混用",
        ),
        (
            "wrong_lon_length",
            {"grid": {"lon": [10, 11, 12], "lat": [40, 41], "width": 2}, "values": [1, 2, 3, 4]},
            "不一致",
        ),
        (
            "variables_ambiguous_value",
            {
                "variables": {
                    "lon": [10, 11],
                    "lat": [40, 41],
                    "sigma": [1, 2, 3, 4],
                    "count": [1, 1, 1, 1],
                }
            },
            "数值变量",
        ),
        (
            "unknown_shape",
            {"foo": "bar"},
            "无法识别",
        ),
    ],
)
def test_json_invalid_structures_rejected(
    tmp_path: Path, label: str, payload: Any, pattern: str
) -> None:
    with pytest.raises(GravityFieldError, match=pattern):
        core.parse_json(_json_file(tmp_path, f"{label}.json", payload))


def test_json_malformed_text_and_unknown_values(tmp_path: Path) -> None:
    broken = _write(tmp_path / "broken.json", "{not json")
    with pytest.raises(GravityFieldError, match="JSON 解析失败"):
        core.parse_json(broken)
    empty = _write(tmp_path / "empty.json", "")
    with pytest.raises(GravityFieldError, match="为空"):
        core.parse_json(empty)
    scalar = _write(tmp_path / "scalar.json", "42")
    with pytest.raises(GravityFieldError, match="顶层"):
        core.parse_json(scalar)
    bad_value = _json_file(
        tmp_path,
        "bad_value.json",
        {"lon": [10, 11], "lat": [40, 41], "values": [1, "oops", 3, 4]},
    )
    with pytest.raises(GravityFieldError, match="有效数值"):
        core.parse_json(bad_value)
    bad_records = _json_file(tmp_path, "bad_records.json", [{"lon": 10, "lat": 40}])
    with pytest.raises(GravityFieldError, match="数值列"):
        core.parse_json(bad_records)


# ---------------------------------------------------------------------------
# 手写 CDF-1 夹具（纯标准库；不依赖 netCDF4）
# ---------------------------------------------------------------------------

_NC1_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}
_NC1_FMT = {1: "b", 3: "h", 4: "i", 5: "f", 6: "d"}


def _pad4(data: bytes) -> bytes:
    return data + b"\x00" * ((-len(data)) % 4)


def _nc1_name(name: str) -> bytes:
    raw = name.encode("utf-8")
    return struct.pack(">I", len(raw)) + _pad4(raw)


def _nc1_attr(name: str, nc_type: int, value: Any) -> bytes:
    if nc_type == 2:
        raw = value.encode("utf-8") if isinstance(value, str) else bytes(value)
        count = len(raw)
        payload = raw
    else:
        items = list(value) if isinstance(value, (list, tuple)) else [value]
        count = len(items)
        payload = struct.pack(f">{count}{_NC1_FMT[nc_type]}", *items)
    return _nc1_name(name) + struct.pack(">II", nc_type, count) + _pad4(payload)


def _nc1_attrs(attrs: list[tuple[str, int, Any]] | None) -> bytes:
    attrs = list(attrs or [])
    if not attrs:
        return struct.pack(">II", 0, 0)
    return struct.pack(">II", 12, len(attrs)) + b"".join(_nc1_attr(*attr) for attr in attrs)


def _cdf1_bytes(
    *,
    dims: list[tuple[str, int]],
    variables: list[dict[str, Any]],
    gattrs: list[tuple[str, int, Any]] | None = None,
    numrecs: int = 0,
) -> bytes:
    """构造最小 CDF-1 文件（纯标准库）：支持记录变量（最多一个 unlimited 维度）。"""

    dim_names = [name for name, _ in dims]
    dim_lengths = dict(dims)
    dim_ids = {name: index for index, name in enumerate(dim_names)}
    record_dim = next((name for name, length in dims if length == 0), None)
    prepared: list[dict[str, Any]] = []
    for spec in variables:
        vdims = tuple(spec["dims"])
        nc_type = int(spec.get("type", 5))
        itemsize = _NC1_SIZE[nc_type]
        is_record = bool(vdims) and vdims[0] == record_dim
        if is_record:
            per_record_count = 1
            for dim in vdims[1:]:
                per_record_count *= dim_lengths[dim]
            per_record_bytes = per_record_count * itemsize
            expected = numrecs * per_record_count
        else:
            per_record_count = 0
            per_record_bytes = 0
            expected = 1
            for dim in vdims:
                expected *= dim_lengths[dim]
        values = spec["values"]
        if nc_type == 2:
            raw = values.encode("utf-8") if isinstance(values, str) else bytes(values)
            assert len(raw) == expected
        else:
            assert len(values) == expected, (spec["name"], len(values), expected)
            raw = struct.pack(f">{expected}{_NC1_FMT[nc_type]}", *values)
        prepared.append(
            {
                "name": spec["name"],
                "dims": vdims,
                "type": nc_type,
                "attrs": spec.get("attrs"),
                "raw": raw,
                "is_record": is_record,
                "per_record_bytes": per_record_bytes,
            }
        )

    def build_header(offsets: dict[str, int], vsizes: dict[str, int]) -> bytes:
        out = b"CDF\x01" + struct.pack(">I", numrecs)
        out += struct.pack(">II", 10, len(dims))
        for name, length in dims:
            out += _nc1_name(name) + struct.pack(">I", length)
        out += _nc1_attrs(gattrs)
        out += struct.pack(">II", 11, len(prepared))
        for item in prepared:
            out += _nc1_name(item["name"])
            out += struct.pack(">I", len(item["dims"]))
            out += b"".join(struct.pack(">I", dim_ids[dim]) for dim in item["dims"])
            out += _nc1_attrs(item["attrs"])
            out += struct.pack(">III", item["type"], vsizes[item["name"]], offsets[item["name"]])
        return out

    placeholder = {item["name"]: 0 for item in prepared}
    header_len = len(build_header(placeholder, placeholder))
    offsets: dict[str, int] = {}
    vsizes: dict[str, int] = {}
    chunks: list[bytes] = []
    cursor = header_len
    for item in prepared:
        if item["is_record"]:
            continue
        padded = _pad4(item["raw"])
        offsets[item["name"]] = cursor
        vsizes[item["name"]] = len(padded)
        chunks.append(padded)
        cursor += len(padded)
    record_items = [item for item in prepared if item["is_record"]]
    if record_items:
        record_cursor = cursor
        for item in record_items:
            offsets[item["name"]] = record_cursor
            vsizes[item["name"]] = len(_pad4(b"\x00" * item["per_record_bytes"]))
            record_cursor += vsizes[item["name"]]
        for record_index in range(numrecs):
            for item in record_items:
                size = item["per_record_bytes"]
                slab = item["raw"][record_index * size : (record_index + 1) * size]
                chunks.append(_pad4(slab))
    header = build_header(offsets, vsizes)
    assert len(header) == header_len
    return header + b"".join(chunks)


def _cdf1_field(
    lons: list[float],
    lats: list[float],
    *,
    values: list[float] | None = None,
    epochs: list[list[float]] | None = None,
    time_values: list[float] | None = None,
    time_units: str | None = "days since 2020-01-01 00:00:00",
    time_attrs: list[tuple[str, int, Any]] | None = None,
    data_attrs: list[tuple[str, int, Any]] | None = None,
    gattrs: list[tuple[str, int, Any]] | None = None,
    data_name: str = "gravity_anomaly",
    data_type: int = 5,
) -> bytes:
    """构造 ``lat/lon`` 坐标 + 静态 2D 或 time 记录变量的 CDF-1 文件。"""

    height, width = len(lats), len(lons)
    if epochs is not None:
        if time_values is None:
            time_values = [float(index) for index in range(len(epochs))]
        assert len(time_values) == len(epochs)
        dims = [("time", 0), ("lat", height), ("lon", width)]
        attrs = list(time_attrs or [])
        if time_units is not None:
            attrs.insert(0, ("units", 2, time_units))
        variables: list[dict[str, Any]] = [
            {"name": "time", "dims": ("time",), "type": 6, "values": time_values, "attrs": attrs},
            {"name": "lat", "dims": ("lat",), "type": 6, "values": lats},
            {"name": "lon", "dims": ("lon",), "type": 6, "values": lons},
            {
                "name": data_name,
                "dims": ("time", "lat", "lon"),
                "type": data_type,
                "values": [float(value) for epoch in epochs for value in epoch],
                "attrs": data_attrs,
            },
        ]
        return _cdf1_bytes(dims=dims, variables=variables, gattrs=gattrs, numrecs=len(epochs))
    dims = [("lat", height), ("lon", width)]
    variables = [
        {"name": "lat", "dims": ("lat",), "type": 6, "values": lats},
        {"name": "lon", "dims": ("lon",), "type": 6, "values": lons},
        {
            "name": data_name,
            "dims": ("lat", "lon"),
            "type": data_type,
            "values": [float(value) for value in (values or [])],
            "attrs": data_attrs,
        },
    ]
    return _cdf1_bytes(dims=dims, variables=variables, gattrs=gattrs)


def _cdf1_field_file(tmp_path: Path, name: str, **kwargs: Any) -> Path:
    return _write(tmp_path / name, _cdf1_field(**kwargs))


# ---------------------------------------------------------------------------
# NetCDF classic（纯 Python CDF-1 夹具）
# ---------------------------------------------------------------------------


def test_netcdf_classic_static_normalises_grid_and_builds_frames(tmp_path: Path) -> None:
    lons = [13.0, 12.0, 11.0, 10.0]  # 降序
    lats = [40.0, 41.0, 42.0]  # 升序
    values = [float(row * 10 + column) for row in range(3) for column in range(4)]
    path = _cdf1_field_file(tmp_path, "static.nc", lons=lons, lats=lats, values=values)
    field = core.parse_netcdf(path)
    assert (field.width, field.height) == (4, 3)
    assert field.bbox == (10.0, 40.0, 13.0, 42.0)
    assert field.spacing == (1.0, 1.0)
    assert field.source_format == "netcdf"
    assert (field.unit, field.field_type, field.quantity) == (
        "mGal",
        "gravity_anomaly",
        "gravity_anomaly",
    )
    assert len(field.epochs) == 1
    assert field.epochs[0].time is None and field.epochs[0].label == "Static field"
    assert field.warnings == []
    # lat=42 行（原第 3 行）经度反转：23,22,21,20；lat=41：13,12,11,10；lat=40：3,2,1,0。
    assert list(field.epochs[0].values) == [
        23.0,
        22.0,
        21.0,
        20.0,
        13.0,
        12.0,
        11.0,
        10.0,
        3.0,
        2.0,
        1.0,
        0.0,
    ]
    bundle = core.build_artifact(field, dataset_id=7, source_key="raw/gravity_field/static.nc")
    assert bundle.manifest["timeVarying"] is False
    assert bundle.manifest["valueRange"] == {"min": 0.0, "max": 23.0}
    assert bundle.frames[0].data == struct.pack(
        "<12f", 23.0, 22.0, 21.0, 20.0, 13.0, 12.0, 11.0, 10.0, 3.0, 2.0, 1.0, 0.0
    )
    assert field.metadata["driver"] == "netcdf-classic"
    assert field.metadata["variable"] == "gravity_anomaly"


def test_netcdf_classic_time_varying_record_variable_and_time_units(tmp_path: Path) -> None:
    lons = [10.0, 11.0, 12.0]
    lats = [42.0, 41.0]
    epoch0 = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
    epoch1 = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
    path = _cdf1_field_file(
        tmp_path,
        "time.nc",
        lons=lons,
        lats=lats,
        epochs=[epoch0, epoch1],
        time_values=[0.0, 1.5],
        time_units="days since 2020-01-01 00:00:00",
    )
    field = core.parse_netcdf(path)
    assert len(field.epochs) == 2
    assert [epoch.time for epoch in field.epochs] == [
        "2020-01-01T00:00:00",
        "2020-01-02T12:00:00",
    ]
    assert [epoch.label for epoch in field.epochs] == [epoch.time for epoch in field.epochs]
    assert list(field.epochs[0].values) == epoch0
    assert list(field.epochs[1].values) == epoch1
    assert field.metadata["timeDimension"] == "time"
    assert field.metadata["timeUnits"] == "days since 2020-01-01 00:00:00"
    bundle = core.build_artifact(field, dataset_id=7, source_key="raw/gravity_field/time.nc")
    assert bundle.manifest["timeVarying"] is True
    assert bundle.manifest["frameCount"] == 2
    assert [epoch["time"] for epoch in bundle.manifest["epochs"]] == [
        "2020-01-01T00:00:00",
        "2020-01-02T12:00:00",
    ]
    assert _f32(bundle.frames[1].data) == epoch1
    assert bundle.manifest["valueRange"] == {"min": 0.0, "max": 15.0}


def test_netcdf_classic_scale_offset_fill_and_valid_range(tmp_path: Path) -> None:
    attrs = [
        ("_FillValue", 5, [-9999.0]),
        ("scale_factor", 5, [0.5]),
        ("add_offset", 5, [10.0]),
        ("valid_range", 5, [0.0, 100.0]),
    ]
    path = _cdf1_field_file(
        tmp_path,
        "scaled.nc",
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
        values=[1.0, -9999.0, 200.0, 4.0],
        data_attrs=attrs,
    )
    field = core.parse_netcdf(path)
    values = list(field.epochs[0].values)
    assert values[0] == pytest.approx(10.5)  # 1*0.5+10
    assert math.isnan(values[1])  # _FillValue
    assert math.isnan(values[2])  # 超出 valid_range（按 packed 值判断）
    assert values[3] == pytest.approx(12.0)  # 4*0.5+10


def test_netcdf_classic_missing_value_and_default_float_fill(tmp_path: Path) -> None:
    with_missing = _cdf1_field_file(
        tmp_path,
        "missing.nc",
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
        values=[-7777.0, 1.0, 2.0, 3.0],
        data_attrs=[("missing_value", 5, [-7777.0])],
    )
    field = core.parse_netcdf(with_missing)
    values = list(field.epochs[0].values)
    assert math.isnan(values[0]) and values[1:] == [1.0, 2.0, 3.0]
    default_fill = _cdf1_field_file(
        tmp_path,
        "defaultfill.nc",
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
        values=[9.969209968386869e36, 1.0, 2.0, 3.0],
    )
    field = core.parse_netcdf(default_fill)
    values = list(field.epochs[0].values)
    assert math.isnan(values[0]) and values[1:] == [1.0, 2.0, 3.0]


def test_netcdf_classic_all_fill_rejected(tmp_path: Path) -> None:
    path = _cdf1_field_file(
        tmp_path,
        "allfill.nc",
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
        values=[-9999.0, -9999.0, -9999.0, -9999.0],
        data_attrs=[("_FillValue", 5, [-9999.0])],
    )
    with pytest.raises(GravityFieldError, match="全部为 NaN"):
        core.parse_netcdf(path)


def test_netcdf_classic_time_units_utc_and_fallback(tmp_path: Path) -> None:
    utc = _cdf1_field_file(
        tmp_path,
        "utc.nc",
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
        epochs=[[1.0, 2.0, 3.0, 4.0], [5.0, 6.0, 7.0, 8.0]],
        time_values=[0.0, 6.0],
        time_units="hours since 2020-01-01 00:00:00 UTC",
    )
    field = core.parse_netcdf(utc)
    assert [epoch.time for epoch in field.epochs] == [
        "2020-01-01T00:00:00+00:00",
        "2020-01-01T06:00:00+00:00",
    ]
    # 无 units：保留数值字符串；非标准日历：同样回退为数值字符串。
    no_units = _cdf1_field_file(
        tmp_path,
        "nounits.nc",
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
        epochs=[[1.0, 2.0, 3.0, 4.0], [5.0, 6.0, 7.0, 8.0]],
        time_values=[0.0, 1.5],
        time_units=None,
    )
    field = core.parse_netcdf(no_units)
    assert [epoch.time for epoch in field.epochs] == ["0", "1.5"]
    nonstandard = _cdf1_field_file(
        tmp_path,
        "cal.nc",
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
        epochs=[[1.0, 2.0, 3.0, 4.0], [5.0, 6.0, 7.0, 8.0]],
        time_values=[0.0, 1.0],
        time_attrs=[("calendar", 2, "360_day")],
    )
    field = core.parse_netcdf(nonstandard)
    assert [epoch.time for epoch in field.epochs] == ["0", "1"]
    assert field.metadata["calendar"] == "360_day"


def test_netcdf_classic_malformed_and_truncated_files(tmp_path: Path) -> None:
    valid = _cdf1_field(lons=[10.0, 11.0], lats=[41.0, 40.0], values=[1.0, 2.0, 3.0, 4.0])
    truncated = _write(tmp_path / "truncated.nc", valid[:-4])
    with pytest.raises(GravityFieldError, match=r"截断|越界|不完整|损坏"):
        core.parse_netcdf(truncated)
    header_truncated = _write(tmp_path / "header_truncated.nc", valid[:10])
    with pytest.raises(GravityFieldError, match=r"截断|越界|不完整|损坏"):
        core.parse_netcdf(header_truncated)
    garbage = _write(tmp_path / "garbage.nc", b"not a netcdf file at all")
    with pytest.raises(GravityFieldError, match="不是有效的 NetCDF"):
        core.parse_netcdf(garbage)
    empty = _write(tmp_path / "empty.nc", b"")
    with pytest.raises(GravityFieldError, match="为空"):
        core.parse_netcdf(empty)
    streaming = bytearray(valid)
    streaming[4:8] = b"\xff\xff\xff\xff"
    with pytest.raises(GravityFieldError, match="STREAMING"):
        core.parse_netcdf(_write(tmp_path / "streaming.nc", bytes(streaming)))


def test_netcdf_classic_missing_coordinates_or_data(tmp_path: Path) -> None:
    no_data = _cdf1_bytes(
        dims=[("lat", 2), ("lon", 2)],
        variables=[
            {"name": "lat", "dims": ("lat",), "type": 6, "values": [41.0, 40.0]},
            {"name": "lon", "dims": ("lon",), "type": 6, "values": [10.0, 11.0]},
        ],
    )
    with pytest.raises(GravityFieldError, match="未找到同时包含经纬度"):
        core.parse_netcdf(_write(tmp_path / "nodata.nc", no_data))
    no_coords = _cdf1_bytes(
        dims=[("lat", 2), ("lon", 2)],
        variables=[
            {
                "name": "gravity",
                "dims": ("lat", "lon"),
                "type": 5,
                "values": [1.0, 2.0, 3.0, 4.0],
            }
        ],
    )
    with pytest.raises(GravityFieldError, match="经度坐标变量"):
        core.parse_netcdf(_write(tmp_path / "nocoords.nc", no_coords))
    no_lat = _cdf1_bytes(
        dims=[("lat", 2), ("lon", 2)],
        variables=[
            {"name": "lon", "dims": ("lon",), "type": 6, "values": [10.0, 11.0]},
            {
                "name": "gravity",
                "dims": ("lat", "lon"),
                "type": 5,
                "values": [1.0, 2.0, 3.0, 4.0],
            },
        ],
    )
    with pytest.raises(GravityFieldError, match="纬度坐标变量"):
        core.parse_netcdf(_write(tmp_path / "nolat.nc", no_lat))


def test_netcdf_classic_variable_selection_prefers_gravity_and_warns(tmp_path: Path) -> None:
    dims = [("lat", 2), ("lon", 2)]
    variables = [
        {"name": "lat", "dims": ("lat",), "type": 6, "values": [41.0, 40.0]},
        {"name": "lon", "dims": ("lon",), "type": 6, "values": [10.0, 11.0]},
        {"name": "gravity", "dims": ("lat", "lon"), "type": 5, "values": [10, 11, 12, 13]},
        {
            "name": "gravity_anomaly",
            "dims": ("lat", "lon"),
            "type": 5,
            "values": [1.0, 2.0, 3.0, 4.0],
        },
        {"name": "geoid_height", "dims": ("lat", "lon"), "type": 5, "values": [100, 101, 102, 103]},
        {"name": "gravity_error", "dims": ("lat", "lon"), "type": 5, "values": [9, 9, 9, 9]},
    ]
    path = _write(
        tmp_path / "candidates.nc",
        _cdf1_bytes(dims=dims, variables=variables, gattrs=[("title", 2, "multi")]),
    )
    field = core.parse_netcdf(path)
    assert list(field.epochs[0].values) == [1.0, 2.0, 3.0, 4.0]
    assert field.metadata["variable"] == "gravity_anomaly"
    assert field.metadata["title"] == "multi"
    joined = " ".join(field.warnings)
    assert "多个候选数据变量" in joined
    assert "gravity_anomaly" in joined and "gravity_error" not in joined

    # 无可识别名称时按文件顺序选择第一个并 warning。
    dims2 = [("lat", 2), ("lon", 2)]
    variables2 = [
        {"name": "lat", "dims": ("lat",), "type": 6, "values": [41.0, 40.0]},
        {"name": "lon", "dims": ("lon",), "type": 6, "values": [10.0, 11.0]},
        {"name": "zeta", "dims": ("lat", "lon"), "type": 5, "values": [7.0, 7.0, 7.0, 7.0]},
        {"name": "eta", "dims": ("lat", "lon"), "type": 5, "values": [8.0, 8.0, 8.0, 8.0]},
    ]
    field2 = core.parse_netcdf(
        _write(tmp_path / "ambiguous.nc", _cdf1_bytes(dims=dims2, variables=variables2))
    )
    assert field2.metadata["variable"] == "zeta"
    assert list(field2.epochs[0].values) == [7.0, 7.0, 7.0, 7.0]
    assert any("多个候选数据变量" in warning for warning in field2.warnings)


def test_netcdf_classic_4d_takes_first_extra_index_and_warns(tmp_path: Path) -> None:
    dims = [("time", 0), ("lev", 2), ("lat", 2), ("lon", 2)]
    variables = [
        {"name": "time", "dims": ("time",), "type": 6, "values": [0.0, 1.0]},
        {"name": "lat", "dims": ("lat",), "type": 6, "values": [41.0, 40.0]},
        {"name": "lon", "dims": ("lon",), "type": 6, "values": [10.0, 11.0]},
        {
            "name": "gravity_anomaly",
            "dims": ("time", "lev", "lat", "lon"),
            "type": 5,
            "values": [
                1.0,
                2.0,
                3.0,
                4.0,
                101.0,
                102.0,
                103.0,
                104.0,
                5.0,
                6.0,
                7.0,
                8.0,
                105.0,
                106.0,
                107.0,
                108.0,
            ],
        },
    ]
    path = _write(tmp_path / "fourd.nc", _cdf1_bytes(dims=dims, variables=variables, numrecs=2))
    field = core.parse_netcdf(path)
    assert len(field.epochs) == 2
    assert list(field.epochs[0].values) == [1.0, 2.0, 3.0, 4.0]
    assert list(field.epochs[1].values) == [5.0, 6.0, 7.0, 8.0]
    assert [epoch.time for epoch in field.epochs] == ["0", "1"]
    assert any("lev" in warning and "第一个索引 0" in warning for warning in field.warnings)


def test_netcdf_classic_cancellation_propagates(tmp_path: Path) -> None:
    path = _cdf1_field_file(
        tmp_path,
        "cancel.nc",
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
        epochs=[[1.0, 2.0, 3.0, 4.0], [5.0, 6.0, 7.0, 8.0]],
        time_values=[0.0, 1.0],
    )
    calls: list[int] = []

    def cancel_soon() -> None:
        calls.append(1)
        if len(calls) >= 3:
            raise TaskCanceledError("stop")

    with pytest.raises(TaskCanceledError):
        core.parse_netcdf(path, cancel_check=cancel_soon)
    assert len(calls) == 3


# ---------------------------------------------------------------------------
# NetCDF-4 / CDF-2 / CDF-5（可选 netCDF4 依赖）
# ---------------------------------------------------------------------------


def _nc4_dataset(
    path: Path,
    *,
    fmt: str,
    lons: list[float],
    lats: list[float],
    epochs: list[list[float]],
    times: list[float],
    data_name: str = "gravity_anomaly",
    attrs: dict[str, Any] | None = None,
    time_units: str = "days since 2020-01-01 00:00:00",
    compressed: bool = False,
) -> Path:
    """用 netCDF4 生成测试数据（CDF-1/2/5 或 NetCDF-4/HDF5）。"""

    netcdf4 = pytest.importorskip("netCDF4")
    import numpy as np

    dataset = netcdf4.Dataset(path, "w", format=fmt)
    try:
        dataset.createDimension("time", None)
        dataset.createDimension("lat", len(lats))
        dataset.createDimension("lon", len(lons))
        dataset.title = "gravity test"
        variable = dataset.createVariable(
            data_name,
            "f4",
            ("time", "lat", "lon"),
            fill_value=np.float32(-9999.0),
            zlib=compressed,
        )
        variable.units = "mGal"
        for key, value in (attrs or {}).items():
            setattr(variable, key, value)
        time_var = dataset.createVariable("time", "f8", ("time",))
        time_var.units = time_units
        lat_var = dataset.createVariable("lat", "f8", ("lat",))
        lon_var = dataset.createVariable("lon", "f8", ("lon",))
        lat_var[:] = lats
        lon_var[:] = lons
        time_var[:] = times
        for index, values in enumerate(epochs):
            variable[index] = np.asarray(values, dtype="f4").reshape(len(lats), len(lons))
    finally:
        dataset.close()
    return path


def _assert_fields_equal(left: GravityField, right: GravityField) -> None:
    assert (left.width, left.height) == (right.width, right.height)
    assert left.bbox == pytest.approx(right.bbox)
    assert len(left.epochs) == len(right.epochs)
    for a, b in zip(left.epochs, right.epochs, strict=True):
        assert a.time == b.time
        for x, y in zip(a.values, b.values, strict=True):
            if math.isnan(x):
                assert math.isnan(y)
            else:
                assert y == pytest.approx(x, rel=1e-6, abs=1e-6)
    assert (left.unit, left.field_type, left.quantity) == (
        right.unit,
        right.field_type,
        right.quantity,
    )


@pytest.mark.parametrize(
    "fmt",
    ["NETCDF3_CLASSIC", "NETCDF3_64BIT_OFFSET", "NETCDF3_64BIT_DATA"],
)
def test_netcdf_classic_formats_cross_checked_against_netcdf4(tmp_path: Path, fmt: str) -> None:
    lons = [10.0, 11.0, 12.0, 13.0]
    lats = [42.0, 41.0, 40.0]  # 北到南
    epoch0 = [float(value) for value in range(12)]
    epoch1 = [float(value + 100) for value in range(12)]
    path = _nc4_dataset(
        tmp_path / f"{fmt}.nc",
        fmt=fmt,
        lons=lons,
        lats=lats,
        epochs=[epoch0, epoch1],
        times=[0.0, 1.0],
        attrs={"quantity": "gravity_anomaly"},
    )
    pure = core.parse_netcdf_classic(path)
    reference = core._build_netcdf_field(core._read_netcdf4_dataset(path))
    _assert_fields_equal(pure, reference)
    assert pure.source_format == "netcdf"
    assert [epoch.time for epoch in pure.epochs] == [
        "2020-01-01T00:00:00",
        "2020-01-02T00:00:00",
    ]
    assert list(pure.epochs[0].values) == epoch0
    # parse_netcdf 对 classic 魔数走纯解析器（不依赖 netCDF4 的 auto scale）。
    direct = core.parse_netcdf(path)
    _assert_fields_equal(direct, reference)


def test_netcdf_nc4_hdf5_parsed_with_netcdf4(tmp_path: Path) -> None:
    lons = [13.0, 12.0, 11.0, 10.0]  # 经度降序
    lats = [40.0, 41.0, 42.0]  # 纬度升序
    epoch0 = [float(value) for value in range(12)]
    epoch1 = [float(value + 50) for value in range(12)]
    path = _nc4_dataset(
        tmp_path / "field.nc4",
        fmt="NETCDF4",
        lons=lons,
        lats=lats,
        epochs=[epoch0, epoch1],
        times=[0.0, 2.0],
        compressed=True,
    )
    field = core.parse_netcdf(path)
    assert field.source_format == "netcdf4"
    assert (field.width, field.height) == (4, 3)
    assert field.bbox == (10.0, 40.0, 13.0, 42.0)
    assert [epoch.time for epoch in field.epochs] == [
        "2020-01-01T00:00:00",
        "2020-01-03T00:00:00",
    ]
    # 北到南（lat=42 行在前）、经度升序：lat42 -> lon10..13 = 11,10,9,8；lat41 -> 7,6,5,4；
    # lat40 -> 3,2,1,0（源数据按 lat [40,41,42] × lon [13,12,11,10] 写入）。
    assert list(field.epochs[0].values) == [
        11.0,
        10.0,
        9.0,
        8.0,
        7.0,
        6.0,
        5.0,
        4.0,
        3.0,
        2.0,
        1.0,
        0.0,
    ]
    assert next(iter(field.epochs[1].values)) == 61.0
    assert field.metadata["driver"] == "netcdf4"
    bundle = core.build_artifact(field, dataset_id=7, source_key="raw/gravity_field/field.nc4")
    assert bundle.manifest["timeVarying"] is True
    assert bundle.manifest["frameCount"] == 2


def test_netcdf4_classic_model_and_extension_magic_dispatch(tmp_path: Path) -> None:
    lons = [10.0, 11.0]
    lats = [41.0, 40.0]
    epochs = [[1.0, 2.0, 3.0, 4.0], [5.0, 6.0, 7.0, 8.0]]
    nc4_classic = _nc4_dataset(
        tmp_path / "classic_model.nc4",
        fmt="NETCDF4_CLASSIC",
        lons=lons,
        lats=lats,
        epochs=epochs,
        times=[0.0, 1.0],
    )
    field = core.parse_netcdf(nc4_classic)
    assert field.source_format == "netcdf4"
    assert list(field.epochs[0].values) == [1.0, 2.0, 3.0, 4.0]
    # CDF-1 内容 + .nc4 扩展名：按魔数走纯 classic 解析器。
    cdf1 = _cdf1_field(lons=lons, lats=lats, epochs=epochs, time_values=[0.0, 1.0])
    disguised = _write(tmp_path / "actually_classic.nc4", cdf1)
    field = core.parse_netcdf(disguised)
    assert field.source_format == "netcdf"
    assert list(field.epochs[0].values) == [1.0, 2.0, 3.0, 4.0]
    # NetCDF-4/HDF5 内容 + .nc 扩展名：按魔数走 netCDF4 路径。
    hdf5 = _nc4_dataset(
        tmp_path / "actually_nc4.nc",
        fmt="NETCDF4",
        lons=lons,
        lats=lats,
        epochs=epochs,
        times=[0.0, 1.0],
    )
    field = core.parse_netcdf(hdf5)
    assert field.source_format == "netcdf4"


def test_netcdf4_unlimited_dimension_with_non_time_name(tmp_path: Path) -> None:
    netcdf4 = pytest.importorskip("netCDF4")
    import numpy as np

    path = tmp_path / "record.nc"
    dataset = netcdf4.Dataset(path, "w", format="NETCDF3_CLASSIC")
    try:
        dataset.createDimension("record", None)
        dataset.createDimension("lat", 2)
        dataset.createDimension("lon", 2)
        data = dataset.createVariable("field", "f4", ("record", "lat", "lon"))
        time_var = dataset.createVariable("time", "f8", ("record",))
        time_var.units = "days since 2021-01-01"
        dataset.createVariable("lat", "f8", ("lat",))[:] = [41.0, 40.0]
        dataset.createVariable("lon", "f8", ("lon",))[:] = [10.0, 11.0]
        data[0] = np.asarray([1, 2, 3, 4], dtype="f4").reshape(2, 2)
        data[1] = np.asarray([5, 6, 7, 8], dtype="f4").reshape(2, 2)
        time_var[:] = [0.0, 1.0]
    finally:
        dataset.close()
    field = core.parse_netcdf(path)
    assert [epoch.time for epoch in field.epochs] == [
        "2021-01-01T00:00:00",
        "2021-01-02T00:00:00",
    ]
    assert list(field.epochs[0].values) == [1.0, 2.0, 3.0, 4.0]
    assert list(field.epochs[1].values) == [5.0, 6.0, 7.0, 8.0]


def test_netcdf4_axes_in_nonstandard_order(tmp_path: Path) -> None:
    netcdf4 = pytest.importorskip("netCDF4")

    path = tmp_path / "transposed.nc"
    dataset = netcdf4.Dataset(path, "w", format="NETCDF4")
    try:
        dataset.createDimension("time", 2)
        dataset.createDimension("lat", 2)
        dataset.createDimension("lon", 2)
        data = dataset.createVariable("gravity_anomaly", "f4", ("lat", "lon", "time"))
        dataset.createVariable("lat", "f8", ("lat",))[:] = [41.0, 40.0]
        dataset.createVariable("lon", "f8", ("lon",))[:] = [10.0, 11.0]
        time_var = dataset.createVariable("time", "f8", ("time",))
        time_var.units = "days since 2020-01-01"
        time_var[:] = [0.0, 1.0]
        # data[lat, lon, time]：epoch0 全为 1，epoch1 全为 2。
        for lat in range(2):
            for lon in range(2):
                data[lat, lon, 0] = 1.0
                data[lat, lon, 1] = 2.0
    finally:
        dataset.close()
    field = core.parse_netcdf(path)
    assert [epoch.time for epoch in field.epochs] == [
        "2020-01-01T00:00:00",
        "2020-01-02T00:00:00",
    ]
    assert list(field.epochs[0].values) == [1.0, 1.0, 1.0, 1.0]
    assert list(field.epochs[1].values) == [2.0, 2.0, 2.0, 2.0]


def test_netcdf_2d_separable_coordinates(tmp_path: Path) -> None:
    netcdf4 = pytest.importorskip("netCDF4")
    import numpy as np

    path = tmp_path / "curvilinear.nc"
    dataset = netcdf4.Dataset(path, "w", format="NETCDF3_CLASSIC")
    try:
        dataset.createDimension("lat", 2)
        dataset.createDimension("lon", 3)
        lon_grid = np.tile(np.asarray([10.0, 11.0, 12.0]), (2, 1))
        lat_grid = np.tile(np.asarray([[41.0], [40.0]]), (1, 3))
        dataset.createVariable("lon", "f8", ("lat", "lon"))[:] = lon_grid
        dataset.createVariable("lat", "f8", ("lat", "lon"))[:] = lat_grid
        data = dataset.createVariable("gravity_anomaly", "f4", ("lat", "lon"))
        data[:] = np.asarray([1, 2, 3, 4, 5, 6], dtype="f4").reshape(2, 3)
    finally:
        dataset.close()
    field = core.parse_netcdf(path)
    assert (field.width, field.height) == (3, 2)
    assert field.bbox == (10.0, 40.0, 12.0, 41.0)
    assert list(field.epochs[0].values) == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]

    # 不可分离的二维坐标（随经度变化）应被明确拒绝。
    bad_path = tmp_path / "non_separable.nc"
    bad = netcdf4.Dataset(bad_path, "w", format="NETCDF3_CLASSIC")
    try:
        bad.createDimension("lat", 2)
        bad.createDimension("lon", 3)
        bad_lon = np.asarray([[10.0, 11.0, 12.0], [10.5, 11.5, 12.5]])
        bad.createVariable("lon", "f8", ("lat", "lon"))[:] = bad_lon
        bad.createVariable("lat", "f8", ("lat", "lon"))[:] = np.tile(
            np.asarray([[41.0], [40.0]]), (1, 3)
        )
        bad.createVariable("gravity_anomaly", "f4", ("lat", "lon"))[:] = np.zeros(
            (2, 3), dtype="f4"
        )
    finally:
        bad.close()
    with pytest.raises(GravityFieldError, match="不可分离"):
        core.parse_netcdf(bad_path)


def test_netcdf_hdf5_magic_without_netcdf4_gives_clear_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hdf5_magic = b"\x89HDF\r\n\x1a\n" + b"\x00" * 128
    path = _write(tmp_path / "field.nc4", hdf5_magic)
    monkeypatch.setattr(core, "_import_netcdf4", lambda: None)
    with pytest.raises(GravityFieldError) as excinfo:
        core.parse_netcdf(path)
    message = str(excinfo.value)
    assert "netCDF4" in message and "HDF5" in message
    assert "CDF-1/2/5" in message
    # .nc 扩展名但 HDF5 魔数同样给出该错误。
    disguised = _write(tmp_path / "field.nc", hdf5_magic)
    with pytest.raises(GravityFieldError, match="netCDF4"):
        core.parse_netcdf(disguised)
    # 非 HDF5、非 CDF 的随机内容：魔数错误，不尝试 netCDF4。
    with pytest.raises(GravityFieldError, match="魔数"):
        core.parse_netcdf(_write(tmp_path / "random.nc", b"\x00" * 64))


# ---------------------------------------------------------------------------
# ZIP：格式优先级、可选 metadata.json、多历元合并与安全
# ---------------------------------------------------------------------------

ZIP_CSV_A = "lon,lat,value\n10,40,1\n11,40,2\n10,41,3\n11,41,4\n"
ZIP_CSV_B = "lon,lat,value\n10,40,5\n11,40,6\n10,41,7\n11,41,8\n"


def _zip_env(base: Path, files: dict[str, str | bytes], **kwargs: Any) -> _Env:
    return _env(base, _zip_bytes(files), suffix=".zip", **kwargs)


def test_zip_single_csv_with_optional_metadata_json(tmp_path: Path) -> None:
    env = _zip_env(
        tmp_path,
        {
            "data.csv": ZIP_CSV_A,
            "metadata.json": json.dumps(
                {
                    "unit": "m/s2",
                    "quantity": "geoid_height",
                    "time": "2020-05-01",
                    "label": "May",
                }
            ),
        },
    )
    update, _, progress = _run(env)
    assert update.status == "ready"
    manifest = _manifest(env)
    assert manifest["sourceFormat"] == "csv"
    assert manifest["sourceContainer"] == "zip"
    assert manifest["sourceFile"] == "data.csv"
    assert manifest["unit"] == "m/s2"
    assert manifest["fieldType"] == manifest["quantity"] == "geoid_height"
    assert manifest["timeVarying"] is False
    assert manifest["epochs"][0]["time"] == "2020-05-01"
    assert manifest["epochs"][0]["label"] == "May"
    assert _frame(env) == [3.0, 4.0, 1.0, 2.0]
    assert "zipFiles" not in manifest.get("metadata", {})
    assert "warnings" not in manifest
    assert progress[0] == 5 and progress[-1] == 96
    assert progress == sorted(progress)


def test_zip_multiple_csv_epochs_natural_order_and_filename_times(tmp_path: Path) -> None:
    env = _zip_env(
        tmp_path / "iso",
        {
            "2020-01-02.csv": ZIP_CSV_B,
            "2020-01-01.csv": ZIP_CSV_A,
            "2020-01-03.csv": ZIP_CSV_A.replace("1\n", "9\n", 1),
        },
    )
    update, _, progress = _run(env)
    assert update.status == "ready"
    manifest = _manifest(env)
    assert manifest["timeVarying"] is True
    assert manifest["frameCount"] == 3
    assert [epoch["file"] for epoch in manifest["epochs"]] == [
        "frames/0000.f32",
        "frames/0001.f32",
        "frames/0002.f32",
    ]
    assert [epoch["time"] for epoch in manifest["epochs"]] == [
        "2020-01-01T00:00:00",
        "2020-01-02T00:00:00",
        "2020-01-03T00:00:00",
    ]
    assert manifest["epochs"][0]["label"] == "2020-01-01T00:00:00"
    assert manifest["metadata"]["zipFiles"] == [
        "2020-01-01.csv",
        "2020-01-02.csv",
        "2020-01-03.csv",
    ]
    assert _frame(env, 0) == [3.0, 4.0, 1.0, 2.0]
    assert _frame(env, 1) == [7.0, 8.0, 5.0, 6.0]
    assert _frame(env, 2) == [3.0, 4.0, 9.0, 2.0]
    assert progress[0] == 5 and progress[-1] == 96 and progress == sorted(progress)
    assert {5, 15, 20, 25, 30, 50, 70, 85, 96}.issubset(set(progress))

    # 文件名不含日期：按自然序合并，label 取文件主干（epoch_2 排在 epoch_10 之前）。
    env2 = _zip_env(
        tmp_path / "epochs",
        {
            "epoch_10.csv": ZIP_CSV_B,
            "epoch_2.csv": ZIP_CSV_B,
            "epoch_1.csv": ZIP_CSV_A,
        },
    )
    _run(env2)
    manifest2 = _manifest(env2)
    assert [epoch["label"] for epoch in manifest2["epochs"]] == [
        "epoch_1",
        "epoch_2",
        "epoch_10",
    ]
    assert [epoch["time"] for epoch in manifest2["epochs"]] == [None, None, None]
    assert manifest2["timeVarying"] is True
    assert _frame(env2, 0) == [3.0, 4.0, 1.0, 2.0]
    assert _frame(env2, 1) == [7.0, 8.0, 5.0, 6.0]


def test_zip_single_file_with_iso_name_sets_time(tmp_path: Path) -> None:
    env = _zip_env(tmp_path, {"2021-06-30.csv": ZIP_CSV_A})
    _run(env)
    manifest = _manifest(env)
    assert manifest["timeVarying"] is False
    assert manifest["epochs"][0]["time"] == "2021-06-30T00:00:00"
    assert manifest["epochs"][0]["label"] == "2021-06-30T00:00:00"
    assert manifest["sourceFile"] == "2021-06-30.csv"


def test_zip_nested_directories_ignored_hidden_and_macosx(tmp_path: Path) -> None:
    env = _zip_env(
        tmp_path,
        {
            "sub/epoch_2.csv": ZIP_CSV_B,
            "sub/epoch_1.csv": ZIP_CSV_A,
            ".hidden.csv": ZIP_CSV_A,
            "__MACOSX/sub/._epoch_1.csv": b"junk",
            "readme.txt": "not data",
        },
    )
    update, _, _ = _run(env)
    assert update.status == "ready"
    manifest = _manifest(env)
    assert manifest["metadata"]["zipFiles"] == ["sub/epoch_1.csv", "sub/epoch_2.csv"]
    assert manifest["timeVarying"] is True
    assert any("readme.txt" in warning for warning in manifest["warnings"])
    assert _frame(env, 0) == [3.0, 4.0, 1.0, 2.0]
    assert _frame(env, 1) == [7.0, 8.0, 5.0, 6.0]


def test_zip_metadata_conflicts_keep_data_values_and_warn(tmp_path: Path) -> None:
    csv = "# unit: mGal\n# quantity: gravity_anomaly\n" + ZIP_CSV_A
    env = _zip_env(
        tmp_path,
        {
            "data.csv": csv,
            "metadata.json": json.dumps({"unit": "m/s2", "fieldType": "geoid_height"}),
        },
    )
    _run(env)
    manifest = _manifest(env)
    assert manifest["unit"] == "mGal"
    assert manifest["fieldType"] == "gravity_anomaly"
    joined = " ".join(manifest["warnings"])
    assert "不一致" in joined and "unit" in joined and "fieldType" in joined

    # metadata.time 只对单历元生效；多历元数据忽略并 warning。
    env2 = _zip_env(
        tmp_path / "multi",
        {
            "a.csv": ZIP_CSV_A,
            "b.csv": ZIP_CSV_B,
            "metadata.json": json.dumps({"time": "2020-01-01", "unit": "m/s2"}),
        },
    )
    _run(env2)
    manifest2 = _manifest(env2)
    assert manifest2["unit"] == "m/s2"
    assert [epoch["time"] for epoch in manifest2["epochs"]] == [None, None]
    assert any("仅适用于单历元" in warning for warning in manifest2["warnings"])


def test_zip_priority_and_lower_priority_files_ignored(tmp_path: Path) -> None:
    # .nc 优先于 .csv；.csv 优先于 .json（非 metadata 名）。
    cdf1 = _cdf1_field(lons=[10.0, 11.0], lats=[41.0, 40.0], values=[1.0, 2.0, 3.0, 4.0])
    env = _zip_env(
        tmp_path / "nc",
        {"field.nc": cdf1, "ignored.csv": ZIP_CSV_A, "readme.txt": "x"},
    )
    _run(env)
    manifest = _manifest(env)
    assert manifest["sourceFormat"] == "netcdf"
    assert manifest["sourceFile"] == "field.nc"
    joined = " ".join(manifest["warnings"])
    assert "ignored.csv" in joined and "readme.txt" in joined
    assert _frame(env) == [1.0, 2.0, 3.0, 4.0]

    env2 = _zip_env(
        tmp_path / "csv",
        {"data.csv": ZIP_CSV_A, "extra.json": json.dumps({"foo": 1})},
    )
    _run(env2)
    manifest2 = _manifest(env2)
    assert manifest2["sourceFormat"] == "csv"
    assert any("extra.json" in warning for warning in manifest2["warnings"])


def test_zip_with_cdf1_and_metadata_json(tmp_path: Path) -> None:
    cdf1 = _cdf1_field(
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
        epochs=[[1.0, 2.0, 3.0, 4.0], [5.0, 6.0, 7.0, 8.0]],
        time_values=[0.0, 1.0],
    )
    env = _zip_env(
        tmp_path,
        {"data/field.nc": cdf1, "metadata.json": json.dumps({"unit": "m/s2"})},
    )
    _run(env)
    manifest = _manifest(env)
    assert manifest["sourceFormat"] == "netcdf"
    assert manifest["sourceContainer"] == "zip"
    assert manifest["sourceFile"] == "data/field.nc"
    assert manifest["unit"] == "m/s2"
    assert manifest["timeVarying"] is True
    assert _frame(env, 0) == [1.0, 2.0, 3.0, 4.0]
    assert _frame(env, 1) == [5.0, 6.0, 7.0, 8.0]


def test_zip_with_gfc_model(tmp_path: Path) -> None:
    gfc = _gfc_text([(2, 0, GFC_C20, 0.0)], modelname="ZIP-MODEL")
    env = _zip_env(
        tmp_path,
        {"models/gravity.gfc": gfc, "metadata.json": json.dumps({"unit": "m/s2"})},
    )
    update, _, _ = _run(env)
    assert update.status == "ready"
    manifest = _manifest(env)
    assert manifest["sourceFormat"] == "gfc"
    assert manifest["sourceFile"] == "models/gravity.gfc"
    assert manifest["unit"] == "m/s2"
    assert manifest["timeVarying"] is False
    assert manifest["frameCount"] == 1
    assert manifest["grid"]["width"] == 181 and manifest["grid"]["height"] == 91
    assert manifest["epochs"][0]["label"] == "ZIP-MODEL"
    assert manifest["epochs"][0]["time"] is None


def test_zip_with_shc_model(tmp_path: Path) -> None:
    shc = _gfc_text([(2, 0, GFC_C20, 0.0)], keyword="model")
    env = _zip_env(tmp_path, {"model.shc": shc})
    _run(env)
    manifest = _manifest(env)
    assert manifest["sourceFormat"] == "shc"
    assert manifest["sourceFile"] == "model.shc"
    assert manifest["timeVarying"] is False


@pytest.mark.parametrize(
    ("label", "files", "pattern"),
    [
        ("empty", {}, "为空"),
        ("unsupported_only", {"a.txt": "x", "b.bin": b"y"}, "未找到受支持"),
        ("metadata_only", {"metadata.json": "{}"}, "仅有元数据"),
        ("ambiguous_netcdf", {"a.nc": b"x", "b.nc": b"y"}, "多个 NetCDF"),
        ("ambiguous_geotiff", {"a.tif": b"x", "b.tiff": b"y"}, "多个 GeoTIFF"),
        ("ambiguous_gfc", {"a.gfc": "x", "b.shc": "y"}, "多个 球谐系数"),
    ],
)
def test_zip_selection_errors(
    tmp_path: Path, label: str, files: dict[str, str | bytes], pattern: str
) -> None:
    env = _zip_env(tmp_path, files)
    ctx, _ = _context(env)
    with pytest.raises(HandlerError, match=pattern):
        IngestGravityFieldHandler().run(ctx)
    assert env.storage.directory_upload_calls == []
    assert env.storage.directory_uploads == {}


def test_zip_grid_and_metadata_mismatch_between_epoch_files_rejected(tmp_path: Path) -> None:
    different_grid = "lon,lat,value\n10,40,1\n11,40,2\n12,40,3\n10,41,4\n11,41,5\n12,41,6\n"
    env = _zip_env(tmp_path / "grid", {"a.csv": ZIP_CSV_A, "b.csv": different_grid})
    with pytest.raises(HandlerError, match="网格尺寸不一致"):
        _run(env)
    assert env.storage.directory_upload_calls == []

    env2 = _zip_env(
        tmp_path / "unit",
        {
            "a.csv": "# unit: mGal\n" + ZIP_CSV_A,
            "b.csv": "# unit: m/s2\n" + ZIP_CSV_B,
        },
    )
    with pytest.raises(HandlerError, match="单位不一致"):
        _run(env2)
    assert env2.storage.directory_upload_calls == []

    env3 = _zip_env(
        tmp_path / "quantity",
        {
            "a.csv": "# quantity: gravity_disturbance\n" + ZIP_CSV_A,
            "b.csv": "# quantity: geoid_height\n" + ZIP_CSV_B,
        },
    )
    with pytest.raises(HandlerError, match=r"fieldType|物理量"):
        _run(env3)
    assert env3.storage.directory_upload_calls == []


def test_zip_security_zip_slip_symlink_and_invalid_archive(tmp_path: Path) -> None:
    # Zip Slip：成员路径越出解包目录。
    env = _zip_env(tmp_path / "slip", {"../evil.csv": ZIP_CSV_A})
    with pytest.raises(HandlerError, match="安全解包失败"):
        _run(env)
    assert not (env.settings.work_dir / "evil.csv").exists()
    assert not (tmp_path / "evil.csv").exists()
    assert env.storage.directory_upload_calls == []

    # 符号链接成员：拒绝解压。
    env2 = _env(tmp_path / "symlink", _zip_with_symlink("link.csv"), suffix=".zip")
    with pytest.raises(HandlerError, match="安全解包失败"):
        _run(env2)
    assert env2.storage.directory_upload_calls == []

    # 非 ZIP 内容但扩展名为 .zip。
    env3 = _env(tmp_path / "badzip", b"this is not a zip archive", suffix=".zip")
    with pytest.raises(HandlerError, match="安全解包失败"):
        _run(env3)
    assert env3.storage.directory_upload_calls == []

    # 空 ZIP（仅目录条目 / 无文件）。
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("empty/", b"")
    env4 = _env(tmp_path / "emptyzip", buffer.getvalue(), suffix=".zip")
    with pytest.raises(HandlerError, match="为空"):
        _run(env4)
    assert env4.storage.directory_upload_calls == []


# ---------------------------------------------------------------------------
# Handler 集成：成功路径、桶/Key 校验、参数忽略
# ---------------------------------------------------------------------------


def test_handler_success_csv_writes_manifest_frames_and_update(tmp_path: Path) -> None:
    env = _env(tmp_path, CSV_LONG)
    update, _, progress = _run(env)
    assert update.status == "ready"
    assert update.artifact_key == "gravity/7/manifest.json"
    assert update.bbox == (11.0, 40.0, 13.0, 41.0)
    assert update.srid == 4326
    assert update.center_lng is None and update.center_lat is None and update.center_alt is None
    assert update.meta_json is not None
    meta = update.meta_json
    assert meta["kind"] == "gravity_field"
    assert meta["generator"] == "ingest_gravity_field"
    assert meta["schemaVersion"] == "1.0"
    assert meta["fieldType"] == meta["quantity"] == "gravity_anomaly"
    assert meta["unit"] == "mGal"
    assert meta["timeVarying"] is False
    assert meta["frameCount"] == 1
    assert meta["framePattern"] == "frames/{index:04d}.f32"
    assert meta["artifactKey"] == "gravity/7/manifest.json"
    assert meta["sourceKey"] == env.key
    assert meta["sourceFormat"] == "csv"
    assert meta["fileCount"] == 2
    assert meta["fileFormats"] == ["json", "f32"]
    assert meta["grid"]["width"] == 3 and meta["grid"]["height"] == 2
    assert meta["bbox"] == [11.0, 40.0, 13.0, 41.0]
    assert meta["valueRange"] == {"min": 1.0, "max": 6.0}
    assert meta["validCount"] == 6
    assert [epoch["file"] for epoch in meta["epochs"]] == ["frames/0000.f32"]
    assert meta["epochs"][0]["time"] is None
    assert meta["epochs"][0]["label"] == "Static field"
    assert meta["totalBytes"] == sum(
        len(value) for (bucket, _), value in env.storage.directory_uploads.items()
    )

    # 只写重力桶的 gravity/{id}/ 前缀，Key 集合精确。
    assert set(env.storage.directory_uploads) == {
        ("gis-cog", "gravity/7/manifest.json"),
        ("gis-cog", "gravity/7/frames/0000.f32"),
    }
    assert len(env.storage.directory_upload_calls) == 1
    call = env.storage.directory_upload_calls[0]
    assert call["bucket"] == "gis-cog" and call["prefix"] == "gravity/7"
    assert env.storage.download_requests == [env.key]
    assert all(bucket == "gis-cog" for bucket, _ in env.storage.directory_uploads)

    manifest = _manifest(env)
    assert manifest["schemaVersion"] == "1.0"
    assert manifest["datasetId"] == 7
    assert manifest["sourceKey"] == env.key
    assert manifest["generatedBy"] == "ingest_gravity_field"
    assert manifest["grid"]["width"] == 3 and manifest["grid"]["height"] == 2
    assert manifest["epochs"][0]["file"] == "frames/0000.f32"
    assert manifest["epochs"][0]["byteLength"] == 24
    assert _frame(env) == [6.0, 5.0, 4.0, 3.0, 2.0, 1.0]
    assert env.storage.directory_uploads[("gis-cog", "gravity/7/frames/0000.f32")] == (
        struct.pack("<6f", 6.0, 5.0, 4.0, 3.0, 2.0, 1.0)
    )
    assert progress[0] == 5 and progress[-1] == 96
    assert progress == sorted(progress)
    assert {5, 15, 30, 50, 70, 85, 96}.issubset(set(progress))


def test_handler_custom_gravity_bucket_used(tmp_path: Path) -> None:
    env = _env(tmp_path, CSV_LONG, settings_overrides={"s3_gravity_bucket": "gis-gravity"})
    update, _, _ = _run(env)
    assert update.artifact_key == "gravity/7/manifest.json"
    assert set(env.storage.directory_uploads) == {
        ("gis-gravity", "gravity/7/manifest.json"),
        ("gis-gravity", "gravity/7/frames/0000.f32"),
    }
    assert env.storage.directory_upload_calls[0]["bucket"] == "gis-gravity"
    manifest = _manifest(env, bucket="gis-gravity")
    assert manifest["datasetId"] == 7
    assert _frame(env, bucket="gis-gravity") == [6.0, 5.0, 4.0, 3.0, 2.0, 1.0]
    # 默认 gis-cog 未被触碰。
    assert not any(bucket == "gis-cog" for bucket, _ in env.storage.directory_uploads)


def test_handler_ignores_params_and_tolerates_empty_params(tmp_path: Path) -> None:
    for index, params in enumerate(
        [
            {},
            {"foo": "bar", "targetFormat": "nonsense", "draco": True},
            {"sourceDatasetId": "not-an-int", "targetDatasetId": 999, "unknown": [1, 2, 3]},
        ]
    ):
        env = _env(tmp_path / f"params{index}", CSV_LONG)
        update, _, _ = _run(env, params=params)
        assert update.status == "ready"
        assert update.artifact_key == "gravity/7/manifest.json"
        assert _manifest(env)["sourceFormat"] == "csv"
        assert _frame(env) == [6.0, 5.0, 4.0, 3.0, 2.0, 1.0]


def test_handler_custom_source_format_netcdf_and_gfc_manifest(tmp_path: Path) -> None:
    cdf1 = _cdf1_field(
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
        epochs=[[1.0, 2.0, 3.0, 4.0], [5.0, 6.0, 7.0, 8.0]],
        time_values=[0.0, 1.0],
    )
    env = _env(tmp_path / "nc", cdf1, suffix=".nc")
    update, _, _ = _run(env)
    assert update.status == "ready"
    manifest = _manifest(env)
    assert manifest["sourceFormat"] == "netcdf"
    assert manifest["timeVarying"] is True
    assert manifest["frameCount"] == 2
    assert manifest["epochs"][0]["time"] == "2020-01-01T00:00:00"
    assert update.meta_json["sourceFormat"] == "netcdf"
    assert update.meta_json["timeVarying"] is True
    assert _frame(env, 1) == [5.0, 6.0, 7.0, 8.0]

    env2 = _env(
        tmp_path / "gfc",
        _gfc_text([(2, 0, GFC_C20, 0.0)], modelname="HANDLER-MODEL"),
        suffix=".gfc",
    )
    update2, _, _ = _run(env2)
    manifest2 = _manifest(env2)
    assert manifest2["sourceFormat"] == "gfc"
    assert manifest2["unit"] == "mGal"
    assert manifest2["fieldType"] == manifest2["quantity"] == "gravity_anomaly"
    assert manifest2["timeVarying"] is False
    assert manifest2["grid"]["width"] == 181 and manifest2["grid"]["height"] == 91
    assert manifest2["bbox"] == [-180.0, -90.0, 180.0, 90.0]
    assert manifest2["epochs"][0]["label"] == "HANDLER-MODEL"
    assert manifest2["valueRange"]["min"] == pytest.approx(
        GFC_SCALE * GFC_C20 * math.sqrt(5.0), rel=1e-6
    )
    assert update2.meta_json["metadata"]["synthesisedDegree"] == 2
    assert update2.bbox == (-180.0, -90.0, 180.0, 90.0)


# ---------------------------------------------------------------------------
# Handler 校验与失败路径
# ---------------------------------------------------------------------------


def _assert_no_io(env: _Env) -> None:
    assert env.storage.download_requests == []
    assert env.storage.directory_upload_calls == []
    assert env.storage.directory_uploads == {}


def test_handler_rejects_job_dataset_mismatch_and_wrong_category(tmp_path: Path) -> None:
    env = _env(tmp_path / "mismatch", CSV_LONG)
    with pytest.raises(HandlerError, match=r"job\.dataset_id"):
        _run(env, job_dataset_id=99)
    _assert_no_io(env)

    env2 = _env(tmp_path / "imagery", CSV_LONG, category="imagery")
    with pytest.raises(HandlerError, match="gravity_field"):
        _run(env2)
    _assert_no_io(env2)

    # 任务绑定的是别的数据集（即使类别正确）也拒绝。
    env3 = _env(tmp_path / "other", CSV_LONG)
    env3.repo.add_dataset(8, category="gravity_field", raw_key=env3.key)
    with pytest.raises(HandlerError, match=r"job\.dataset_id"):
        _run(env3, job_dataset_id=8)
    _assert_no_io(env3)


@pytest.mark.parametrize(
    ("label", "raw_key", "pattern"),
    [
        ("missing", "", "缺少 raw_key"),
        ("whitespace", "   ", "缺少 raw_key"),
        ("url", "http://example.com/a.nc", "URL"),
        ("leading_vsi", "/vsicurl/http://example.com/a.nc", "URL|/vsi"),
        ("vsi_segment", "raw/gravity/vsicurl/a.nc", "/vsi"),
        ("vsi_prefix", "vsicurl/a.nc", "/vsi"),
        ("traversal", "raw/../evil.csv", "非法"),
        ("backslash", "raw\\gravity\\a.csv", "非法"),
        ("dot_segment", "raw/./a.csv", "非法"),
        ("empty_segment", "raw//a.csv", "非法"),
        ("absolute", "/raw/gravity/a.csv", "非法"),
        ("unsupported_txt", "raw/gravity/a.txt", "仅支持"),
        ("unsupported_tar_gz", "raw/gravity/a.tar.gz", "仅支持"),
        ("no_extension", "raw/gravity/noext", "仅支持"),
        ("unsafe_double_ext", "raw/gravity/a.nc.exe", "仅支持"),
    ],
)
def test_handler_rejects_missing_or_unsafe_raw_keys(
    tmp_path: Path, label: str, raw_key: str, pattern: str
) -> None:
    env = _env(tmp_path / label, CSV_LONG)
    dataset = replace(env.repo.dataset_state(env.dataset_id), raw_key=raw_key)
    ctx, _ = _context(env, dataset=dataset)
    with pytest.raises(HandlerError, match=pattern):
        IngestGravityFieldHandler().run(ctx)
    _assert_no_io(env)


def test_handler_download_and_upload_failures_are_wrapped(tmp_path: Path) -> None:
    env = _env(tmp_path / "download", CSV_LONG)
    env.storage.download_error = RuntimeError("download boom")
    with pytest.raises(HandlerError) as excinfo:
        _run(env)
    assert "下载重力场原始文件失败" in str(excinfo.value)
    assert "download boom" in str(excinfo.value)
    assert env.storage.directory_upload_calls == []

    env2 = _env(tmp_path / "upload", CSV_LONG)

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("upload boom")

    env2.storage.upload_directory = boom  # type: ignore[method-assign]
    with pytest.raises(HandlerError) as excinfo2:
        _run(env2)
    assert "上传重力场产物" in str(excinfo2.value)
    assert "upload boom" in str(excinfo2.value)


def test_handler_upload_result_validation_failures(tmp_path: Path) -> None:
    from gis_processor.storage.s3_client import DirectoryUploadResult

    def mutate(result: DirectoryUploadResult, variant: str) -> DirectoryUploadResult:
        if variant == "bucket":
            return replace(result, bucket="gis-raw")
        if variant == "prefix":
            return replace(result, prefix="gravity/999")
        if variant == "file_count":
            return replace(result, file_count=result.file_count + 1)
        if variant == "keys":
            return replace(result, uploaded_keys=result.uploaded_keys[:-1])
        return replace(result, total_bytes=result.total_bytes + 1)

    for variant in ("bucket", "prefix", "file_count", "keys", "total_bytes"):
        env = _env(tmp_path / variant, CSV_LONG)
        original = env.storage.upload_directory

        def broken(
            *args: Any, _original: Any = original, _variant: str = variant, **kwargs: Any
        ) -> DirectoryUploadResult:
            return mutate(_original(*args, **kwargs), _variant)

        env.storage.upload_directory = broken  # type: ignore[method-assign]
        with pytest.raises(HandlerError, match="上传结果校验失败"):
            _run(env)


# ---------------------------------------------------------------------------
# 取消
# ---------------------------------------------------------------------------


def test_handler_cancellation_before_download_and_mid_parse(tmp_path: Path) -> None:
    env = _env(tmp_path / "pre", CSV_LONG)
    event = threading.Event()
    event.set()
    ctx, _ = _context(env, cancel_event=event)
    with pytest.raises(TaskCanceledError):
        IngestGravityFieldHandler().run(ctx)
    _assert_no_io(env)

    env2 = _env(tmp_path / "parse", CSV_LONG)
    event2 = threading.Event()
    seen: list[int] = []

    def cancel_at_30(value: int) -> None:
        seen.append(value)
        if value >= 30:
            event2.set()

    ctx2, _ = _context(env2, cancel_event=event2, progress_callback=cancel_at_30)
    with pytest.raises(TaskCanceledError):
        IngestGravityFieldHandler().run(ctx2)
    assert 30 in seen
    assert env2.storage.download_requests == [env2.key]
    assert env2.storage.directory_upload_calls == []
    assert env2.storage.directory_uploads == {}


def test_handler_cancellation_during_zip_extraction(tmp_path: Path) -> None:
    env = _zip_env(tmp_path, {"data.csv": ZIP_CSV_A})
    event = threading.Event()
    seen: list[int] = []

    def cancel_at_20(value: int) -> None:
        seen.append(value)
        if value >= 20:
            event.set()

    ctx, _ = _context(env, cancel_event=event, progress_callback=cancel_at_20)
    with pytest.raises(TaskCanceledError):
        IngestGravityFieldHandler().run(ctx)
    assert 20 in seen
    assert env.storage.download_requests == [env.key]
    assert env.storage.directory_upload_calls == []
    assert env.storage.directory_uploads == {}


def test_handler_cancellation_during_upload_raises_task_canceled(tmp_path: Path) -> None:
    env = _env(tmp_path, CSV_LONG)
    event = threading.Event()
    seen: list[int] = []

    def cancel_at_85(value: int) -> None:
        seen.append(value)
        if value >= 85:
            event.set()

    ctx, _ = _context(env, cancel_event=event, progress_callback=cancel_at_85)
    with pytest.raises(TaskCanceledError):
        IngestGravityFieldHandler().run(ctx)
    assert 85 in seen
    assert env.storage.download_requests == [env.key]
    # FakeStorage 在取消时未完成任何对象上传，也不记录成功的目录上传调用。
    assert env.storage.directory_upload_calls == []
    assert env.storage.directory_uploads == {}


# ---------------------------------------------------------------------------
# Worker / JobProcessor 端到端
# ---------------------------------------------------------------------------


def test_worker_pipeline_success_updates_dataset_and_cleans_job_dir(tmp_path: Path) -> None:
    env = _env(tmp_path, CSV_LONG)
    outcome = _run_worker(env, params={"ignored": True})
    assert outcome == JobOutcome.SUCCEEDED
    state = env.repo.job_state(1)
    assert state.status == "succeeded" and state.progress == 100
    assert state.started_at is not None and state.finished_at is not None
    assert state.error_message is None

    dataset = env.repo.dataset_state(env.dataset_id)
    assert dataset.status == "ready"
    assert dataset.artifact_key == "gravity/7/manifest.json"
    assert dataset.bbox == (11.0, 40.0, 13.0, 41.0)
    assert dataset.srid == 4326
    assert dataset.raw_key == env.key
    meta = dataset.meta_json
    assert meta["kind"] == "gravity_field"
    assert meta["generator"] == "ingest_gravity_field"
    assert meta["schemaVersion"] == "1.0"
    assert meta["artifactKey"] == "gravity/7/manifest.json"
    assert meta["fieldType"] == meta["quantity"] == "gravity_anomaly"
    assert meta["unit"] == "mGal"
    assert meta["timeVarying"] is False
    assert meta["frameCount"] == 1
    assert meta["grid"]["width"] == 3 and meta["grid"]["height"] == 2
    assert meta["bbox"] == [11.0, 40.0, 13.0, 41.0]
    assert meta["valueRange"] == {"min": 1.0, "max": 6.0}
    assert meta["epochs"][0]["file"] == "frames/0000.f32"
    assert meta["fileCount"] == 2
    assert meta["totalBytes"] == len(
        env.storage.directory_uploads[("gis-cog", "gravity/7/manifest.json")]
    ) + len(env.storage.directory_uploads[("gis-cog", "gravity/7/frames/0000.f32")])
    assert env.storage.directory_uploads[("gis-cog", "gravity/7/frames/0000.f32")] == (
        struct.pack("<6f", 6.0, 5.0, 4.0, 3.0, 2.0, 1.0)
    )
    # Worker 的 finally 清理任务目录（input/scratch/output 全部）。
    assert not (env.settings.work_dir / "job_1").exists()


def test_worker_pipeline_time_varying_zip_success(tmp_path: Path) -> None:
    env = _zip_env(
        tmp_path,
        {
            "epoch_0.csv": ZIP_CSV_A,
            "epoch_1.csv": ZIP_CSV_B,
            "metadata.json": json.dumps({"unit": "m/s2"}),
        },
    )
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    dataset = env.repo.dataset_state(env.dataset_id)
    assert dataset.status == "ready"
    meta = dataset.meta_json
    assert meta["timeVarying"] is True
    assert meta["frameCount"] == 2
    assert meta["unit"] == "m/s2"
    assert meta["sourceContainer"] == "zip"
    assert meta["epochs"][0]["label"] == "epoch_0"
    assert meta["epochs"][1]["label"] == "epoch_1"
    assert meta["artifactKey"] == "gravity/7/manifest.json"
    assert not (env.settings.work_dir / "job_1").exists()


def test_worker_failure_marks_dataset_failed_and_cleans_job_dir(tmp_path: Path) -> None:
    bad = "lon,lat,value\n10,40,1\n11,40,2\n13,40,3\n10,41,4\n11,41,5\n13,41,6\n"
    env = _env(tmp_path, bad, settings_overrides={"max_retries": 1})
    outcome = _run_worker(env)
    assert outcome == JobOutcome.FAILED
    state = env.repo.job_state(1)
    assert state.status == "failed"
    assert state.error_message is not None
    assert "HandlerError" in state.error_message
    assert "解析重力场数据失败" in state.error_message
    assert "规则网格" in state.error_message
    assert env.repo.dataset_state(env.dataset_id).status == "failed"
    assert env.storage.directory_upload_calls == []
    assert env.storage.directory_uploads == {}
    assert not (env.settings.work_dir / "job_1").exists()


def test_worker_zip_slip_failure_no_escape_and_cleanup(tmp_path: Path) -> None:
    env = _zip_env(tmp_path, {"../evil.csv": ZIP_CSV_A}, settings_overrides={"max_retries": 1})
    outcome = _run_worker(env)
    assert outcome == JobOutcome.FAILED
    assert "安全解包失败" in (env.repo.job_state(1).error_message or "")
    assert not (env.settings.work_dir / "evil.csv").exists()
    assert not (tmp_path / "evil.csv").exists()
    assert env.storage.directory_upload_calls == []
    assert env.repo.dataset_state(env.dataset_id).status == "failed"
    assert not (env.settings.work_dir / "job_1").exists()


def test_worker_hdf5_without_netcdf4_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hdf5_magic = b"\x89HDF\r\n\x1a\n" + b"\x00" * 128
    env = _env(tmp_path, hdf5_magic, suffix=".nc4", settings_overrides={"max_retries": 1})
    monkeypatch.setattr(core, "_import_netcdf4", lambda: None)
    outcome = _run_worker(env)
    assert outcome == JobOutcome.FAILED
    message = env.repo.job_state(1).error_message or ""
    assert "HandlerError" in message
    assert "netCDF4" in message and "HDF5" in message
    assert env.storage.directory_upload_calls == []
    assert env.repo.dataset_state(env.dataset_id).status == "failed"
    assert not (env.settings.work_dir / "job_1").exists()


def test_worker_corrupt_netcdf_fails_cleanly(tmp_path: Path) -> None:
    env = _env(
        tmp_path,
        b"CDF\x01" + b"\x00" * 16,
        suffix=".nc",
        settings_overrides={"max_retries": 1},
    )
    outcome = _run_worker(env)
    assert outcome == JobOutcome.FAILED
    message = env.repo.job_state(1).error_message or ""
    assert "解析重力场数据失败" in message
    assert env.storage.directory_upload_calls == []
    assert not (env.settings.work_dir / "job_1").exists()


# ---------------------------------------------------------------------------
# GeoTIFF（真实 GDAL；本机无 GDAL 时由 gdal_bin_dir fixture 自动跳过）
# ---------------------------------------------------------------------------


def _envi_base(
    root: Path,
    name: str,
    bands: list[list[float]],
    *,
    lons: list[float],
    lats: list[float],
    band_names: list[str] | None = None,
) -> Path:
    """写 ENVI BSQ 原始数据 + 头部（含 Geographic Lat/Lon map info）。"""

    root.mkdir(parents=True, exist_ok=True)
    width, height = len(lons), len(lats)
    band_count = len(bands)
    assert band_count >= 1
    assert all(len(band) == width * height for band in bands)
    lines = [
        "ENVI",
        f"samples = {width}",
        f"lines = {height}",
        f"bands = {band_count}",
        "header offset = 0",
        "file type = ENVI Standard",
        "data type = 4",
        "interleave = bsq",
        "byte order = 0",
        (
            "map info = {Geographic Lat/Lon, 1.0, 1.0, "
            f"{lons[0]}, {lats[0]}, {lons[1] - lons[0]}, {lats[0] - lats[1]}, "
            "WGS-84, units=Degrees}"
        ),
    ]
    if band_names:
        lines.append("band names = {" + ", ".join(band_names) + "}")
    lines.append("")
    base = root / name
    base.with_suffix(".hdr").write_text("\n".join(lines), encoding="utf-8")
    flat = [float(value) for band in bands for value in band]
    base.with_suffix(".bin").write_bytes(struct.pack(f"<{len(flat)}f", *flat))
    return base


def _envi_to_tiff(bin_dir: Path, base: Path, tif: Path, *, nodata: float | None = None) -> Path:
    args = [
        "gdal_translate",
        "-q",
        "-of",
        "GTiff",
        "-ot",
        "Float32",
        "-a_srs",
        "EPSG:4326",
    ]
    if nodata is not None:
        args += ["-a_nodata", str(nodata)]
    args += [str(base.with_suffix(".bin")), str(tif)]
    run_gdal_tool(bin_dir, args)
    return tif


def _tiff_env(
    base: Path,
    tif: Path,
    gdal_bin_dir: Path,
    *,
    suffix: str = ".tif",
    raw: bytes | None = None,
) -> _Env:
    return _env(
        base,
        raw if raw is not None else tif.read_bytes(),
        suffix=suffix,
        settings_overrides={"gdal_bin_dir": gdal_bin_dir},
    )


def test_geotiff_multiband_bands_become_epochs_with_band_names(
    tmp_path: Path, gdal_bin_dir: Path
) -> None:
    lons = [10.0, 10.5, 11.0, 11.5]
    lats = [42.0, 41.5, 41.0]
    band0 = [float(row * 10 + column) for row in range(3) for column in range(4)]
    band1 = [value + 100.0 for value in band0]
    band2 = [value + 200.0 for value in band0]
    base = _envi_base(
        tmp_path / "tiff",
        "field",
        [band0, band1, band2],
        lons=lons,
        lats=lats,
        band_names=["2020-01-01", "2021-01-01", "Band C"],
    )
    tif = _envi_to_tiff(gdal_bin_dir, base, tmp_path / "tiff" / "field.tif")
    env = _tiff_env(tmp_path / "env", tif, gdal_bin_dir)
    update, _, progress = _run(env)
    assert update.status == "ready"
    assert update.srid == 4326
    # ENVI map info 以 (lons[0], lats[0]) 为左上角、步长 0.5°：范围 [10,12]×[40.5,42]。
    assert update.bbox == (10.0, 40.5, 12.0, 42.0)
    manifest = _manifest(env)
    assert manifest["sourceFormat"] == "geotiff"
    assert manifest["timeVarying"] is True
    assert manifest["frameCount"] == 3
    assert manifest["unit"] == "mGal"
    assert manifest["fieldType"] == manifest["quantity"] == "gravity_anomaly"
    assert manifest["bbox"] == [10.0, 40.5, 12.0, 42.0]
    assert manifest["grid"]["width"] == 4 and manifest["grid"]["height"] == 3
    assert manifest["grid"]["spacing"] == {"lon": 0.5, "lat": 0.5}
    assert manifest["grid"]["rowOrder"] == "north_to_south"
    assert [epoch["time"] for epoch in manifest["epochs"]] == [
        "2020-01-01",
        "2021-01-01",
        None,
    ]
    assert [epoch["label"] for epoch in manifest["epochs"]] == [
        "2020-01-01",
        "2021-01-01",
        "Band C",
    ]
    assert manifest["valueRange"] == {"min": 0.0, "max": 223.0}
    assert manifest["validCount"] == 36
    # 波段即历元；行保持 GeoTIFF 的北到南、西到东顺序。
    assert _frame(env, 0) == band0
    assert _frame(env, 1) == band1
    assert _frame(env, 2) == band2
    metadata = manifest["metadata"]
    assert metadata["driver"] == "GTiff"
    assert metadata["bandCount"] == 3
    assert metadata["sourceSrid"] == 4326
    assert metadata["warpedToWgs84"] is False
    assert metadata["bandLabels"] == ["2020-01-01", "2021-01-01", "Band C"]
    assert update.meta_json["sourceFormat"] == "geotiff"
    assert update.meta_json["metadata"]["bandCount"] == 3
    assert progress[0] == 5 and progress[-1] == 96 and progress == sorted(progress)


def test_geotiff_single_band_nodata_becomes_nan(tmp_path: Path, gdal_bin_dir: Path) -> None:
    base = _envi_base(
        tmp_path / "tiff",
        "single",
        [[1.0, -9999.0, 3.0, 4.0]],
        lons=[10.0, 11.0],
        lats=[41.0, 40.0],
    )
    tif = _envi_to_tiff(gdal_bin_dir, base, tmp_path / "tiff" / "single.tif", nodata=-9999.0)
    env = _tiff_env(tmp_path / "env", tif, gdal_bin_dir)
    update, _, _ = _run(env)
    assert update.status == "ready"
    manifest = _manifest(env)
    assert manifest["timeVarying"] is False
    assert manifest["frameCount"] == 1
    assert manifest["epochs"][0]["time"] is None
    assert manifest["epochs"][0]["label"] == "Band 1"
    values = _frame(env)
    assert values[0] == 1.0 and values[2] == 3.0 and values[3] == 4.0
    assert math.isnan(values[1])
    assert manifest["valueRange"] == {"min": 1.0, "max": 4.0}
    assert manifest["validCount"] == 3
    assert manifest["epochs"][0]["validCount"] == 3
    # ENVI map info：左上角 (10,41)、像元 1°、2x2 → 范围 [10,12]×[39,41]。
    assert manifest["bbox"] == [10.0, 39.0, 12.0, 41.0]
    assert "warnings" not in manifest


def test_geotiff_projected_source_is_warped_to_4326(tmp_path: Path, gdal_bin_dir: Path) -> None:
    lons = [10.0, 10.5, 11.0, 11.5]
    lats = [42.0, 41.5, 41.0]
    values = [float(row * 10 + column) for row in range(3) for column in range(4)]
    base = _envi_base(tmp_path / "tiff", "source", [values], lons=lons, lats=lats)
    source_4326 = _envi_to_tiff(gdal_bin_dir, base, tmp_path / "tiff" / "source_4326.tif")
    projected = tmp_path / "tiff" / "source_3857.tif"
    run_gdal_tool(
        gdal_bin_dir,
        [
            "gdalwarp",
            "-q",
            "-overwrite",
            "-t_srs",
            "EPSG:3857",
            str(source_4326),
            str(projected),
        ],
    )
    env = _tiff_env(tmp_path / "env", projected, gdal_bin_dir)
    update, _, _ = _run(env)
    assert update.status == "ready"
    manifest = _manifest(env)
    assert manifest["sourceFormat"] == "geotiff"
    assert manifest["timeVarying"] is False
    metadata = manifest["metadata"]
    assert metadata["sourceSrid"] == 3857
    assert metadata["warpedToWgs84"] is True
    assert metadata["resampling"] == "bilinear"
    assert metadata["driver"] == "GTiff"
    bbox = manifest["bbox"]
    assert bbox[0] == pytest.approx(10.0, abs=0.05)
    assert bbox[3] == pytest.approx(42.0, abs=0.05)
    assert 11.9 <= bbox[2] <= 12.8
    assert 40.3 <= bbox[1] <= 40.8
    assert manifest["grid"]["width"] >= 4 and manifest["grid"]["height"] >= 3
    frame = _frame(env)
    assert len(frame) == manifest["grid"]["width"] * manifest["grid"]["height"]
    assert all(math.isfinite(value) for value in frame)
    # 源值域为 [0, 23]（3 行 × 10 + 列）；双线性重采样后仍应落在该范围内。
    assert min(frame) >= -1e-3 and max(frame) <= 23.0 + 1e-3
    assert manifest["valueRange"]["min"] == pytest.approx(min(frame))
    assert manifest["valueRange"]["max"] == pytest.approx(max(frame))
    assert manifest["epochs"][0]["label"] == "Band 1"


def test_geotiff_without_georeference_or_crs_rejected(tmp_path: Path, gdal_bin_dir: Path) -> None:
    no_geo = tmp_path / "nogeo.tif"
    run_gdal_tool(
        gdal_bin_dir,
        [
            "gdal_create",
            "-q",
            "-of",
            "GTiff",
            "-outsize",
            "3",
            "2",
            "-bands",
            "1",
            "-ot",
            "Float32",
            str(no_geo),
        ],
    )
    env = _tiff_env(tmp_path / "nogeo_env", no_geo, gdal_bin_dir)
    with pytest.raises(HandlerError) as excinfo:
        _run(env)
    message = str(excinfo.value)
    assert "geoTransform" in message or "地理配准" in message
    assert env.storage.directory_upload_calls == []

    no_crs = tmp_path / "nocrs.tif"
    run_gdal_tool(
        gdal_bin_dir,
        [
            "gdal_create",
            "-q",
            "-of",
            "GTiff",
            "-outsize",
            "3",
            "2",
            "-bands",
            "1",
            "-ot",
            "Float32",
            "-a_ullr",
            "10",
            "42",
            "12",
            "40",
            str(no_crs),
        ],
    )
    env2 = _tiff_env(tmp_path / "nocrs_env", no_crs, gdal_bin_dir)
    with pytest.raises(HandlerError) as excinfo2:
        _run(env2)
    assert "坐标系" in str(excinfo2.value) or "地理配准" in str(excinfo2.value)
    assert env2.storage.directory_upload_calls == []


def test_geotiff_inside_zip_with_metadata_override(tmp_path: Path, gdal_bin_dir: Path) -> None:
    lons = [10.0, 10.5, 11.0, 11.5]
    lats = [42.0, 41.5, 41.0]
    values = [float(row * 10 + column) for row in range(3) for column in range(4)]
    base = _envi_base(tmp_path / "tiff", "source", [values], lons=lons, lats=lats)
    tif = _envi_to_tiff(gdal_bin_dir, base, tmp_path / "tiff" / "source.tif")
    env = _env(
        tmp_path / "env",
        _zip_bytes(
            {
                "data/field.tif": tif.read_bytes(),
                "metadata.json": json.dumps({"unit": "m/s2", "time": "2020-07-01"}),
            }
        ),
        suffix=".zip",
        settings_overrides={"gdal_bin_dir": gdal_bin_dir},
    )
    update, _, _ = _run(env)
    assert update.status == "ready"
    manifest = _manifest(env)
    assert manifest["sourceFormat"] == "geotiff"
    assert manifest["sourceContainer"] == "zip"
    assert manifest["sourceFile"] == "data/field.tif"
    assert manifest["unit"] == "m/s2"
    assert manifest["timeVarying"] is False
    assert manifest["epochs"][0]["time"] == "2020-07-01"
    # 数据文件自带 label "Band 1" 优先于压缩包元数据 label。
    assert manifest["epochs"][0]["label"] == "Band 1"
    assert _frame(env) == values
    assert manifest["bbox"] == [10.0, 40.5, 12.0, 42.0]


def test_geotiff_garbage_bytes_fail_cleanly(tmp_path: Path, gdal_bin_dir: Path) -> None:
    env = _env(
        tmp_path,
        b"this is definitely not a tiff file",
        suffix=".tif",
        settings_overrides={"gdal_bin_dir": gdal_bin_dir},
    )
    with pytest.raises(HandlerError) as excinfo:
        _run(env)
    assert "失败" in str(excinfo.value) or "gdalinfo" in str(excinfo.value)
    assert env.storage.directory_upload_calls == []
    assert env.storage.directory_uploads == {}


def test_geotiff_cancellation_during_gdal_parse(tmp_path: Path, gdal_bin_dir: Path) -> None:
    lons = [10.0, 11.0]
    lats = [41.0, 40.0]
    base = _envi_base(tmp_path / "tiff", "source", [[1.0, 2.0, 3.0, 4.0]], lons=lons, lats=lats)
    tif = _envi_to_tiff(gdal_bin_dir, base, tmp_path / "tiff" / "source.tif")
    env = _tiff_env(tmp_path / "env", tif, gdal_bin_dir)
    event = threading.Event()
    seen: list[int] = []

    def cancel_at_30(value: int) -> None:
        seen.append(value)
        if value >= 30:
            event.set()

    ctx, _ = _context(env, cancel_event=event, progress_callback=cancel_at_30)
    with pytest.raises(TaskCanceledError):
        IngestGravityFieldHandler().run(ctx)
    assert 30 in seen
    assert env.storage.download_requests == [env.key]
    assert env.storage.directory_upload_calls == []
    assert env.storage.directory_uploads == {}
