"""``build_geology_model`` 单元测试：输入解析、质检、建模产物与 Worker 生命周期。

全部用例均为纯内存依赖（FakeStorage + InMemoryRepository + 本地构造 ZIP/CSV/XLSX），
不需要 PostgreSQL、RabbitMQ、RustFS 或真实 GDAL。
"""

from __future__ import annotations

import csv
import io
import json
import math
import struct
import sys
import threading
import zipfile
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers import build_default_registry
from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.build_geology_model import BuildGeologyModelHandler
from gis_processor.handlers.common import resolve_asset_kind
from gis_processor.handlers.geology_core import (
    GeologyError,
    build_geology_artifacts,
    build_geology_data,
    parse_geology_params,
)
from gis_processor.handlers.geology_crs import to_wgs84
from gis_processor.handlers.geology_input import (
    GeologyInputError,
    load_tables_from_directory,
    load_tables_from_file,
)
from gis_processor.handlers.model_convert_core import parse_glb_bytes
from gis_processor.metrics import Metrics
from gis_processor.models import Dataset, Job, JobMessage, JobType
from gis_processor.storage.s3_client import build_geology_prefix
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

# ---------------------------------------------------------------------------
# 固定测试数据与样本构造
# ---------------------------------------------------------------------------

COLLAR_HEADERS = [
    "hole_id",
    "hole_name",
    "hole_type",
    "x",
    "y",
    "elevation",
    "total_depth",
    "vertical_datum",
    "survey_date",
    "remarks",
]
STRATA_HEADERS = [
    "hole_id",
    "layer_seq",
    "stratum_code",
    "stratum_name",
    "lithology_code",
    "top_depth",
    "bottom_depth",
    "geologic_age",
    "genesis",
    "description",
]

_DEFAULT = object()


def _collars() -> list[dict[str, Any]]:
    offsets = [(0.0, 0.0), (0.01, 0.0), (0.02, 0.0), (0.0, 0.01), (0.01, 0.01), (0.02, 0.01)]
    result: list[dict[str, Any]] = []
    for index, (dlng, dlat) in enumerate(offsets):
        result.append(
            {
                "hole_id": f"ZK{index + 1:02d}",
                "hole_name": f"勘探孔{index + 1:02d}",
                "hole_type": "geotechnical",
                "x": round(116.0 + dlng, 6),
                "y": round(39.0 + dlat, 6),
                "elevation": round(100.0 + index * 1.2 + (index % 2) * 0.4, 3),
                "total_depth": 30.0,
                "vertical_datum": "CGCS2000_1985",
                "survey_date": f"2025-03-{index + 1:02d}",
                "remarks": f"钻孔 {index + 1}",
            }
        )
    return result


def _layers() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for index in range(6):
        hole_id = f"ZK{index + 1:02d}"
        first_bottom = round(3.2 + index * 0.3, 3)
        second_bottom = round(15.0 + index * 0.5, 3)
        result.extend(
            [
                {
                    "hole_id": hole_id,
                    "layer_seq": 1,
                    "stratum_code": "Q4ml",
                    "stratum_name": "素填土",
                    "lithology_code": "fill",
                    "top_depth": 0.0,
                    "bottom_depth": first_bottom,
                    "geologic_age": "Q4",
                    "genesis": "ml",
                    "description": "褐黄色素填土",
                },
                {
                    "hole_id": hole_id,
                    "layer_seq": 2,
                    "stratum_code": "Q3al",
                    "stratum_name": "粉质粘土",
                    "lithology_code": "silty_clay",
                    "top_depth": first_bottom,
                    "bottom_depth": second_bottom,
                    "geologic_age": "Q3",
                    "genesis": "al",
                    "description": "灰褐色粉质粘土",
                },
                {
                    "hole_id": hole_id,
                    "layer_seq": 3,
                    "stratum_code": "N2",
                    "stratum_name": "砂岩",
                    "lithology_code": "sandstone",
                    "top_depth": second_bottom,
                    "bottom_depth": 30.0,
                    "geologic_age": "N2",
                    "genesis": "el",
                    "description": "紫红色砂岩",
                },
            ]
        )
    return result


def _csv_text(headers: list[str], rows: list[dict[str, Any]]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=headers, extrasaction="ignore", restval="")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def _zip_bytes(files: dict[str, str | bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode("utf-8")
            archive.writestr(name, content)
    return buffer.getvalue()


def _zip_tables(
    collars: list[dict[str, Any]],
    layers: list[dict[str, Any]],
    *,
    wrapper: str = "",
) -> bytes:
    prefix = f"{wrapper}/" if wrapper else ""
    return _zip_bytes(
        {
            f"{prefix}collar.csv": _csv_text(COLLAR_HEADERS, collars),
            f"{prefix}strata.csv": _csv_text(STRATA_HEADERS, layers),
        }
    )


def _flat_rows(collars: list[dict[str, Any]], layers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    collars_by_id = {collar["hole_id"]: collar for collar in collars}
    merged: list[dict[str, Any]] = []
    for layer in layers:
        row = dict(collars_by_id[layer["hole_id"]])
        row.update(layer)
        merged.append(row)
    return merged


def _flat_csv(collars: list[dict[str, Any]], layers: list[dict[str, Any]]) -> str:
    headers = COLLAR_HEADERS + [name for name in STRATA_HEADERS if name != "hole_id"]
    return _csv_text(headers, _flat_rows(collars, layers))


def _col_letter(number: int) -> str:
    letters = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _cell_xml(ref: str, value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{ref}"><v>{value}</v></c>'
    return (
        f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>'
    )


def _sheet_xml(headers: list[str], rows: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    all_rows: list[list[Any]] = [[row.get(header) for header in headers] for row in rows]
    for row_index, values in enumerate([headers, *all_rows], start=1):
        cells = "".join(
            _cell_xml(f"{_col_letter(column)}{row_index}", value)
            for column, value in enumerate(values, start=1)
        )
        lines.append(f'<row r="{row_index}">{cells}</row>')
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(lines)}</sheetData></worksheet>"
    )


def _xlsx_bytes(sheets: list[tuple[str, list[str], list[dict[str, Any]]]]) -> bytes:
    """最小 OOXML 写出器（inlineStr + 数字），不依赖 openpyxl。"""

    files: dict[str, bytes] = {}
    content_types = [
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
    ]
    workbook_sheets: list[str] = []
    workbook_rels: list[str] = []
    for index, (name, headers, rows) in enumerate(sheets, start=1):
        content_types.append(
            f'<Override PartName="/xl/worksheets/sheet{index}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
        files[f"xl/worksheets/sheet{index}.xml"] = _sheet_xml(headers, rows).encode()
        workbook_sheets.append(
            f'<sheet name="{escape(name)}" sheetId="{index}" r:id="rId{index}"/>'
        )
        workbook_rels.append(
            f'<Relationship Id="rId{index}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{index}.xml"/>'
        )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        f"{''.join(content_types)}</Types>"
    )
    files["[Content_Types].xml"] = bytes(content_types_xml, "utf-8")
    files["_rels/.rels"] = bytes(
        (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" '
            'Target="xl/workbook.xml"/>'
            "</Relationships>"
        ),
        "utf-8",
    )
    files["xl/workbook.xml"] = bytes(
        (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{''.join(workbook_sheets)}</sheets></workbook>"
        ),
        "utf-8",
    )
    files["xl/_rels/workbook.xml.rels"] = bytes(
        (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(workbook_rels)}</Relationships>"
        ),
        "utf-8",
    )
    return _zip_bytes(files)


@dataclass
class _Env:
    settings: Any
    repo: InMemoryRepository
    storage: FakeStorage
    dataset_id: int
    job_id: int
    job_dataset_id: int
    key: str
    raw_path: Path


_DEFAULT_PARAMS: dict[str, Any] = {
    "srid": 4326,
    "gridSize": 12,
    "bufferRatio": 0.1,
    "interpolation": "idw",
}


def _env(
    tmp_path: Path,
    raw: bytes | str | None = None,
    *,
    suffix: str = ".zip",
    raw_key: str | None = None,
    params: Any = _DEFAULT,
    dataset_id: int = 101,
    job_id: int = 1,
    category: str = "geology",
    job_dataset_id: int | None = None,
    settings_overrides: dict[str, Any] | None = None,
) -> _Env:
    tmp_path.mkdir(parents=True, exist_ok=True)
    settings = make_settings(tmp_path, **(settings_overrides or {}))
    key = raw_key if raw_key is not None else f"raw/geology/source{suffix}"
    raw_path = tmp_path / f"uploaded{suffix or '.bin'}"
    if raw is None:
        raw = _zip_tables(_collars(), _layers())
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    raw_path.write_bytes(raw)
    storage = FakeStorage({key: raw_path})
    repo = InMemoryRepository()
    repo.add_dataset(
        dataset_id,
        category=category,
        raw_key=key,
        status="processing",
    )
    effective_params = _DEFAULT_PARAMS if params is _DEFAULT else params
    repo.add_job(
        job_id,
        dataset_id=dataset_id if job_dataset_id is None else job_dataset_id,
        job_type="build_geology_model",
        queue="heavy",
        params_json=effective_params,
    )
    return _Env(
        settings=settings,
        repo=repo,
        storage=storage,
        dataset_id=dataset_id,
        job_id=job_id,
        job_dataset_id=dataset_id if job_dataset_id is None else job_dataset_id,
        key=key,
        raw_path=raw_path,
    )


def _make_processor(settings: Any, repo: InMemoryRepository, storage: FakeStorage) -> JobProcessor:
    from gis_processor.handlers.base import HandlerRegistry

    registry = HandlerRegistry()
    registry.register(BuildGeologyModelHandler())
    return JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )


def _run_worker(env: _Env) -> JobOutcome:
    processor = _make_processor(env.settings, env.repo, env.storage)
    return processor.handle_message(
        JobMessage(
            job_id=env.job_id,
            dataset_id=env.job_dataset_id,
            job_type="build_geology_model",
            trace_id="trace-geology",
        ),
        queue="heavy",
    )


def _make_context(
    env: _Env,
    *,
    cancel_event: threading.Event | None = None,
    progress: list[int] | None = None,
    job_dataset_id: int | None = None,
) -> JobContext:
    event = cancel_event or threading.Event()
    job = env.repo.job_state(env.job_id)
    if job_dataset_id is not None:
        job = Job(
            id=job.id,
            dataset_id=job_dataset_id,
            job_type=job.job_type,
            queue=job.queue,
            params_json=dict(job.params_json),
        )
    return JobContext(
        job=job,
        dataset=env.repo.dataset_state(env.dataset_id),
        settings=env.settings,
        repository=env.repo,
        storage=env.storage,
        runner=GdalRunner(settings=env.settings, cancel_event=event),
        job_dir=env.settings.work_dir / f"job_{job.id}",
        cancel_event=event,
        progress_callback=progress.append if progress is not None else (lambda _: None),
    )


def _run_direct(
    env: _Env,
    *,
    cancel_event: threading.Event | None = None,
    progress: list[int] | None = None,
    job_dataset_id: int | None = None,
) -> Any:
    ctx = _make_context(
        env,
        cancel_event=cancel_event,
        progress=progress,
        job_dataset_id=job_dataset_id,
    )
    return BuildGeologyModelHandler().run(ctx)


def _run_error(env: _Env, **kwargs: Any) -> str:
    with pytest.raises(HandlerError) as exc_info:
        _run_direct(env, **kwargs)
    return str(exc_info.value)


def _uploaded(env: _Env) -> dict[str, bytes]:
    prefix = f"geology/{env.dataset_id}/"
    return {
        key[len(prefix) :]: payload
        for (bucket, key), payload in env.storage.directory_uploads.items()
        if bucket == env.settings.s3_models_bucket and key.startswith(prefix)
    }


def _glb_json(data: bytes) -> dict[str, Any]:
    magic, version, total = struct.unpack_from("<4sII", data, 0)
    assert magic == b"glTF" and version == 2 and total == len(data)
    json_length, chunk_type = struct.unpack_from("<I4s", data, 12)
    assert chunk_type == b"JSON"
    return json.loads(data[20 : 20 + json_length].decode("utf-8"))


def _surface_values(payload: bytes) -> list[float]:
    count = len(payload) // 4
    values = list(struct.unpack(f"<{count}f", payload))
    if sys.byteorder != "little":  # pragma: no cover - 仅非小端平台
        swapped = array("f", values)
        swapped.byteswap()
        values = list(swapped)
    return values


def _surface_at(
    values: list[float],
    *,
    strata_count: int,
    grid: int,
    stratum: int,
    top: bool,
    row: int,
    col: int,
) -> float:
    index = (((stratum * 2 + (0 if top else 1)) * grid + row) * grid) + col
    return values[index]


def _assert_watertight_primitive(primitive: Any) -> None:
    """按位置合并顶点后，每条无向边必须恰好被两个反向三角形共享。"""

    from collections import Counter

    keyed: dict[tuple[float, float, float], int] = {}
    merged_indices: list[int] = []
    for position in primitive.positions:
        key = (float(position[0]), float(position[1]), float(position[2]))
        if key not in keyed:
            keyed[key] = len(keyed)
        merged_indices.append(keyed[key])
    edges: Counter[tuple[int, int]] = Counter()
    face_count = 0
    for offset in range(0, len(primitive.indices), 3):
        a = merged_indices[primitive.indices[offset]]
        b = merged_indices[primitive.indices[offset + 1]]
        c = merged_indices[primitive.indices[offset + 2]]
        assert a != b and b != c and a != c, "存在零面积退化三角形"
        face_count += 1
        for left, right in ((a, b), (b, c), (c, a)):
            edges[(min(left, right), max(left, right))] += 1
    assert edges, "网格没有任何三角形"
    assert all(count == 2 for count in edges.values()), (
        f"存在非流形边: {[(edge, count) for edge, count in edges.items() if count != 2][:5]}"
    )
    assert len(keyed) - len(edges) + face_count == 2, "封闭实体应为欧拉示性数 2 的球面拓扑"


# ---------------------------------------------------------------------------
# 注册 / 参数 / 基础契约
# ---------------------------------------------------------------------------


def test_default_registry_has_build_geology_model_and_job_type() -> None:
    registry = build_default_registry()
    handler = registry.get("build_geology_model")
    assert isinstance(handler, BuildGeologyModelHandler)
    assert handler.job_type == "build_geology_model"
    assert JobType.BUILD_GEOLOGY_MODEL.value == "build_geology_model"
    assert "build_geology_model" in registry.job_types()
    assert build_geology_prefix(101) == "geology/101"
    assert resolve_asset_kind(Dataset(id=1, category="geology")) == "geology"


def test_parse_geology_params_defaults_and_overrides() -> None:
    defaults = parse_geology_params({"srid": 4326})
    assert defaults.srid == 4326
    assert defaults.interpolation == "kriging"
    assert defaults.grid_size == 100
    assert defaults.buffer_ratio == 0.1

    custom = parse_geology_params(
        {"srid": "EPSG:4547", "interpolation": "RBF", "gridSize": 64, "bufferRatio": 0}
    )
    assert custom.srid == 4547
    assert custom.interpolation == "rbf"
    assert custom.grid_size == 64
    assert custom.buffer_ratio == 0.0
    assert custom.parameters_dict() == {
        "srid": 4547,
        "interpolation": "rbf",
        "gridSize": 64,
        "bufferRatio": 0.0,
    }

    with pytest.raises(GeologyError, match="srid"):
        parse_geology_params({})
    for bad in ({"srid": 4326, "interpolation": "nearest"}, {"srid": 4326, "gridSize": 1}):
        with pytest.raises(GeologyError):
            parse_geology_params(bad)
    for bad_ratio in (-0.1, 99, "0.2", True):
        with pytest.raises(GeologyError, match="bufferRatio"):
            parse_geology_params({"srid": 4326, "bufferRatio": bad_ratio})


# ---------------------------------------------------------------------------
# 端到端成功路径
# ---------------------------------------------------------------------------


def test_worker_builds_complete_geology_artifact_and_updates_dataset(tmp_path: Path) -> None:
    env = _env(tmp_path)
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED

    dataset = env.repo.dataset_state(env.dataset_id)
    assert dataset.status == "ready"
    assert dataset.artifact_key == "geology/101"
    assert dataset.srid == 4326
    assert dataset.raw_key == env.key

    meta = dataset.meta_json
    assert meta["kind"] == "geology_model"
    assert meta["generator"] == "build_geology_model"
    assert meta["boreholeCount"] == 6
    assert meta["stratumCount"] == 3
    assert meta["interpolation"] == "idw"
    assert meta["parameters"]["gridSize"] == 12
    assert meta["parameters"]["bufferRatio"] == 0.1
    assert meta["warnings"] == []
    assert meta["artifactKey"] == "geology/101"
    assert meta["manifestKey"] == "geology/101/manifest.json"
    assert meta["fileCount"] == 7
    assert meta["totalBytes"] > 0

    # 只写 gis-models 的 geology/{datasetId}/ 前缀，且 raw 桶未被写。
    calls = env.storage.directory_upload_calls
    assert len(calls) == 1
    assert calls[0]["bucket"] == env.settings.s3_models_bucket == "gis-models"
    assert calls[0]["prefix"] == "geology/101"
    assert env.storage.cog_files == {}
    assert env.storage.uploaded and all(
        key.startswith("geology/101/") for key in env.storage.uploaded
    )

    files = _uploaded(env)
    expected_files = {
        "manifest.json",
        "boreholes.json",
        "model.glb",
        "surfaces.bin",
        "strata/1_Q4ml.glb",
        "strata/2_Q3al.glb",
        "strata/3_N2.glb",
    }
    assert set(files) == expected_files
    assert meta["files"] == sorted(expected_files)
    assert meta["totalBytes"] == sum(len(value) for value in files.values())
    assert not (env.settings.work_dir / "job_1").exists()

    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    assert manifest["kind"] == "geology_model"
    assert manifest["schemaVersion"] == "1.0"
    assert manifest["sourceFormat"] == "zip_csv_two_table"
    assert manifest["sourceSrid"] == 4326
    assert manifest["srid"] == 4326
    assert manifest["boreholeCount"] == 6
    assert manifest["stratumCount"] == 3
    assert [entry["stratumCode"] for entry in manifest["strata"]] == ["Q4ml", "Q3al", "N2"]
    assert [entry["index"] for entry in manifest["strata"]] == [1, 2, 3]
    assert [entry["glbPath"] for entry in manifest["strata"]] == [
        "strata/1_Q4ml.glb",
        "strata/2_Q3al.glb",
        "strata/3_N2.glb",
    ]
    for entry in manifest["strata"]:
        assert entry["stratumName"]
        assert entry["averageThickness"] > 0
        assert entry["thickness"]["min"] >= 0
        top_stats = entry["topElevationStats"]
        bottom_stats = entry["bottomElevationStats"]
        assert top_stats["min"] >= bottom_stats["min"]
        assert top_stats["max"] >= bottom_stats["max"]
        assert entry["topElevation"] == top_stats
        assert entry["bottomElevation"] == bottom_stats
        assert entry["vertexCount"] > 0 and entry["triangleCount"] > 0
        assert files[entry["glbPath"]][:4] == b"glTF"
    assert manifest["model"]["glbPath"] == "model.glb"
    assert manifest["model"]["nodeCount"] == 3
    assert manifest["model"]["vertexCount"] == sum(
        entry["vertexCount"] for entry in manifest["strata"]
    )

    # 地理锚点 = 钻孔质心；bbox 为模型 WGS84 范围（包含所有孔口）。
    collars = _collars()
    origin = manifest["origin"]
    assert origin["lng"] == pytest.approx(sum(c["x"] for c in collars) / 6, abs=1e-9)
    assert origin["lat"] == pytest.approx(sum(c["y"] for c in collars) / 6, abs=1e-9)
    assert origin["alt"] == pytest.approx(sum(c["elevation"] for c in collars) / 6, abs=1e-9)
    assert dataset.center_lng == pytest.approx(origin["lng"])
    assert dataset.center_lat == pytest.approx(origin["lat"])
    assert dataset.center_alt == pytest.approx(origin["alt"])
    west, south, east, north = dataset.bbox
    assert west < min(c["x"] for c in collars) < max(c["x"] for c in collars) < east
    assert south < min(c["y"] for c in collars) < max(c["y"] for c in collars) < north
    assert manifest["bbox"] == pytest.approx(list(dataset.bbox))
    assert manifest["boreholeBbox"] == pytest.approx(
        [
            min(c["x"] for c in collars),
            min(c["y"] for c in collars),
            max(c["x"] for c in collars),
            max(c["y"] for c in collars),
        ]
    )
    assert manifest["enuBbox"]["min"][0] < 0 < manifest["enuBbox"]["max"][0]
    assert manifest["gltfBbox"]["min"][0] == pytest.approx(manifest["enuBbox"]["min"][0])
    assert manifest["gltfBbox"]["min"][2] == pytest.approx(-manifest["enuBbox"]["max"][1])
    assert manifest["bboxWgs84"] == manifest["bbox"]
    assert manifest["params"] == manifest["parameters"]
    # 供前端 Cesium / Three 直接使用的 glTF Y-up ENU 包围盒（-Z=North）。
    bbox_enu = manifest["bboxEnu"]
    assert bbox_enu["minX"] == pytest.approx(manifest["enuBbox"]["minEast"])
    assert bbox_enu["maxX"] == pytest.approx(manifest["enuBbox"]["maxEast"])
    assert bbox_enu["minY"] == pytest.approx(manifest["enuBbox"]["minUp"])
    assert bbox_enu["maxY"] == pytest.approx(manifest["enuBbox"]["maxUp"])
    assert bbox_enu["minZ"] == pytest.approx(-manifest["enuBbox"]["maxNorth"])
    assert bbox_enu["maxZ"] == pytest.approx(-manifest["enuBbox"]["minNorth"])
    assert {entry["holeCount"] for entry in manifest["strata"]} == {6}

    # surfaces.bin：Float32 [stratum][top|bottom][row][col]
    surfaces = manifest["surfaces"]
    assert surfaces["file"] == "surfaces.bin"
    assert surfaces["dtype"] == "float32"
    assert surfaces["byteOrder"] == "little"
    assert surfaces["shape"] == [3, 2, 12, 12]
    assert surfaces["surfaceOrder"] == ["top", "bottom"]
    assert surfaces["rowOrder"] == "north_to_south"
    assert manifest["grid"]["gridSize"] == 12
    assert manifest["grid"]["width"] == manifest["grid"]["height"] == 12
    assert len(files["surfaces.bin"]) == 3 * 2 * 12 * 12 * 4
    values = _surface_values(files["surfaces.bin"])
    assert all(math.isfinite(value) for value in values)
    for stratum in range(3):
        for row in range(12):
            for col in range(12):
                top_value = _surface_at(
                    values, strata_count=3, grid=12, stratum=stratum, top=True, row=row, col=col
                )
                bottom_value = _surface_at(
                    values, strata_count=3, grid=12, stratum=stratum, top=False, row=row, col=col
                )
                assert top_value >= bottom_value - 1e-5
    assert min(values) == pytest.approx(manifest["elevationRange"]["min"], abs=1e-4)
    assert max(values) == pytest.approx(manifest["elevationRange"]["max"], abs=1e-4)

    # boreholes.json
    boreholes = json.loads(files["boreholes.json"].decode("utf-8"))
    assert boreholes["boreholeCount"] == 6
    assert boreholes["origin"] == manifest["origin"]
    assert [item["holeId"] for item in boreholes["boreholes"]] == [
        f"ZK{index:02d}" for index in range(1, 7)
    ]
    for item in boreholes["boreholes"]:
        assert item["survey"] == []
        assert item["dip"] == -90.0
        assert len(item["layers"]) == 3
        assert item["lng"] == pytest.approx(item["wgs84"]["lng"])
        assert item["east"] == pytest.approx(item["local"]["x"])
        assert item["up"] == pytest.approx(item["local"]["y"])
        assert item["local"]["z"] == pytest.approx(-item["north"])
        assert item["enu"]["east"] == pytest.approx(item["east"])
        for layer in item["layers"]:
            assert layer["topDepth"] == layer["top_depth"]
            assert layer["bottomDepth"] == layer["bottom_depth"]
            assert layer["topElevation"] == pytest.approx(item["elevation"] - layer["top_depth"])
            assert layer["thickness"] == pytest.approx(layer["bottom_depth"] - layer["top_depth"])
            assert layer["thickness"] > 0
    first = boreholes["boreholes"][0]
    assert first["holeId"] == "ZK01"
    assert first["lng"] == pytest.approx(116.0, abs=1e-9)
    assert first["lat"] == pytest.approx(39.0, abs=1e-9)
    assert first["elevation"] == pytest.approx(100.0)
    assert first["layers"][0]["stratumCode"] == "Q4ml"
    assert first["layers"][0]["lithologyCode"] == "fill"

    # GLB：总模型含 3 个具名节点；单层 GLB 各含 1 个节点；可被既有解析器解析。
    model_json = _glb_json(files["model.glb"])
    assert [node["name"] for node in model_json["nodes"]] == ["1_Q4ml", "2_Q3al", "3_N2"]
    assert [mesh["name"] for mesh in model_json["meshes"]] == ["1_Q4ml", "2_Q3al", "3_N2"]
    assert len(model_json["scenes"][0]["nodes"]) == 3
    assert len(model_json["materials"]) == 3
    for node in model_json["nodes"]:
        assert node["extras"]["stratumCode"]
    primitive_attrs = model_json["meshes"][0]["primitives"][0]["attributes"]
    assert {"POSITION", "NORMAL", "TEXCOORD_0"} <= set(primitive_attrs)

    model_geometry = parse_glb_bytes(files["model.glb"], label="model.glb")
    assert len(model_geometry.primitives) == 3
    assert (
        sum(len(primitive.indices) for primitive in model_geometry.primitives)
        == sum(entry["triangleCount"] for entry in manifest["strata"]) * 3
    )
    model_positions = [
        position for primitive in model_geometry.primitives for position in primitive.positions
    ]
    assert min(position[0] for position in model_positions) == pytest.approx(
        manifest["enuBbox"]["minEast"], abs=1e-3
    )
    assert max(position[0] for position in model_positions) == pytest.approx(
        manifest["enuBbox"]["maxEast"], abs=1e-3
    )
    assert min(position[1] for position in model_positions) == pytest.approx(
        manifest["enuBbox"]["minUp"], abs=1e-3
    )
    assert max(position[1] for position in model_positions) == pytest.approx(
        manifest["enuBbox"]["maxUp"], abs=1e-3
    )
    assert min(position[2] for position in model_positions) == pytest.approx(
        -manifest["enuBbox"]["maxNorth"], abs=1e-3
    )
    assert max(position[2] for position in model_positions) == pytest.approx(
        -manifest["enuBbox"]["minNorth"], abs=1e-3
    )
    for entry in manifest["strata"]:
        payload = files[entry["glbPath"]]
        single_json = _glb_json(payload)
        assert len(single_json["nodes"]) == 1
        assert single_json["nodes"][0]["name"] == entry["glbPath"].rsplit("/", 1)[1][:-4]
        geometry = parse_glb_bytes(payload, label=entry["glbPath"])
        assert len(geometry.primitives) == 1
        primitive = geometry.primitives[0]
        assert len(primitive.positions) == entry["vertexCount"]
        assert len(primitive.indices) == entry["triangleCount"] * 3
        # glTF 局部坐标 +X=East, +Y=Up, -Z=North：网格范围与网格元数据一致。
        xs = [position[0] for position in primitive.positions]
        ys = [position[1] for position in primitive.positions]
        zs = [position[2] for position in primitive.positions]
        assert min(xs) == pytest.approx(manifest["enuBbox"]["minEast"], abs=1e-3)
        assert max(xs) == pytest.approx(manifest["enuBbox"]["maxEast"], abs=1e-3)
        assert min(ys) == pytest.approx(
            entry["bottomElevationStats"]["min"] - manifest["origin"]["alt"], abs=1e-3
        )
        assert max(ys) == pytest.approx(
            entry["topElevationStats"]["max"] - manifest["origin"]["alt"], abs=1e-3
        )
        assert min(zs) == pytest.approx(-manifest["enuBbox"]["maxNorth"], abs=1e-3)
        assert max(zs) == pytest.approx(-manifest["enuBbox"]["minNorth"], abs=1e-3)


@pytest.mark.parametrize("method", ["kriging", "rbf", "idw"])
def test_all_interpolation_methods_produce_monotone_finite_surfaces(
    tmp_path: Path, method: str
) -> None:
    env = _env(tmp_path, params={"srid": 4326, "gridSize": 10, "interpolation": method})
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    dataset = env.repo.dataset_state(env.dataset_id)
    assert dataset.meta_json["interpolation"] == method
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    assert manifest["parameters"]["interpolation"] == method
    assert manifest["surfaces"]["shape"] == [3, 2, 10, 10]
    values = _surface_values(files["surfaces.bin"])
    assert all(math.isfinite(value) for value in values)
    for stratum in range(3):
        for row in range(10):
            for col in range(10):
                top_value = _surface_at(
                    values, strata_count=3, grid=10, stratum=stratum, top=True, row=row, col=col
                )
                bottom_value = _surface_at(
                    values, strata_count=3, grid=10, stratum=stratum, top=False, row=row, col=col
                )
                assert top_value >= bottom_value - 1e-5
    # 连续地层的顶底在交界处严格衔接（由界面法保证）。
    for row in range(10):
        for col in range(10):
            assert _surface_at(
                values, strata_count=3, grid=10, stratum=0, top=False, row=row, col=col
            ) == pytest.approx(
                _surface_at(values, strata_count=3, grid=10, stratum=1, top=True, row=row, col=col),
                abs=1e-5,
            )
            assert _surface_at(
                values, strata_count=3, grid=10, stratum=1, top=False, row=row, col=col
            ) == pytest.approx(
                _surface_at(values, strata_count=3, grid=10, stratum=2, top=True, row=row, col=col),
                abs=1e-5,
            )


def test_default_grid_size_is_100_and_completes(tmp_path: Path) -> None:
    env = _env(tmp_path, params={"srid": 4326, "interpolation": "idw"})
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    assert manifest["parameters"]["gridSize"] == 100
    assert manifest["parameters"]["bufferRatio"] == 0.1
    assert manifest["surfaces"]["shape"] == [3, 2, 100, 100]
    assert len(files["surfaces.bin"]) == 3 * 2 * 100 * 100 * 4
    assert manifest["grid"]["width"] == manifest["grid"]["height"] == 100


def test_projected_srid_missing_layer_pinches_to_zero_thickness(tmp_path: Path) -> None:
    # 四个角点 + EPSG:32650；gridSize=2/bufferRatio=0 时网格节点精确落在孔口。
    corners = [
        ("ZK01", 500000.0, 4316000.0),
        ("ZK02", 500500.0, 4316000.0),
        ("ZK03", 500000.0, 4316500.0),
        ("ZK04", 500500.0, 4316500.0),
    ]
    collars = [
        {
            "hole_id": hole_id,
            "hole_name": "",
            "hole_type": "",
            "x": x,
            "y": y,
            "elevation": 100.0 + offset,
            "total_depth": 20.0,
            "vertical_datum": "",
            "survey_date": "",
            "remarks": "",
        }
        for offset, (hole_id, x, y) in enumerate(corners)
    ]
    layers: list[dict[str, Any]] = []
    for hole_id, _x, _y in corners:
        layers.append(
            {
                "hole_id": hole_id,
                "layer_seq": 1,
                "stratum_code": "Q4ml",
                "stratum_name": "素填土",
                "lithology_code": "fill",
                "top_depth": 0.0,
                "bottom_depth": 4.0,
                "geologic_age": "",
                "genesis": "",
                "description": "",
            }
        )
        if hole_id != "ZK02":
            layers.append(
                {
                    "hole_id": hole_id,
                    "layer_seq": 2,
                    "stratum_code": "Q3al",
                    "stratum_name": "粉质粘土",
                    "lithology_code": "clay",
                    "top_depth": 4.0,
                    "bottom_depth": 12.0,
                    "geologic_age": "",
                    "genesis": "",
                    "description": "",
                }
            )
            next_seq, next_top = 3, 12.0
        else:
            next_seq, next_top = 2, 4.0
        layers.append(
            {
                "hole_id": hole_id,
                "layer_seq": next_seq,
                "stratum_code": "N2",
                "stratum_name": "砂岩",
                "lithology_code": "sandstone",
                "top_depth": next_top,
                "bottom_depth": 20.0,
                "geologic_age": "",
                "genesis": "",
                "description": "",
            }
        )

    env = _env(
        tmp_path,
        _zip_tables(collars, layers),
        params={"srid": 32650, "gridSize": 2, "bufferRatio": 0.0, "interpolation": "idw"},
    )
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    dataset = env.repo.dataset_state(env.dataset_id)
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    assert manifest["sourceSrid"] == 32650
    assert [entry["stratumCode"] for entry in manifest["strata"]] == ["Q4ml", "Q3al", "N2"]

    # origin 应为四孔 WGS84 经纬度均值（与源投影均值不同，需先逐孔反算）。
    wgs = [to_wgs84(x, y, 32650) for _, x, y in corners]
    assert manifest["origin"]["lng"] == pytest.approx(sum(p[0] for p in wgs) / 4, abs=1e-9)
    assert manifest["origin"]["lat"] == pytest.approx(sum(p[1] for p in wgs) / 4, abs=1e-9)
    assert manifest["origin"]["alt"] == pytest.approx(101.5, abs=1e-9)
    assert dataset.srid == 4326
    assert dataset.bbox[0] < manifest["origin"]["lng"] < dataset.bbox[2]
    assert dataset.bbox[1] < manifest["origin"]["lat"] < dataset.bbox[3]

    boreholes = json.loads(files["boreholes.json"].decode("utf-8"))
    for item in boreholes["boreholes"]:
        expected_x = next(x for h, x, _ in corners if h == item["holeId"])
        expected_y = next(y for h, _, y in corners if h == item["holeId"])
        assert item["x"] == expected_x and item["y"] == expected_y
        assert item["sourceSrid"] == 32650
    # ZK02（东侧、南侧角点）缺 Q3al：界面 1 与 2 深度相等 → 零厚度。
    zk02 = next(item for item in boreholes["boreholes"] if item["holeId"] == "ZK02")
    assert zk02["boundaryDepths"] == pytest.approx([0.0, 4.0, 4.0, 20.0])

    # 网格节点对应四角：row 0 = 北（ZK03/ZK04），row 1 = 南（ZK01/ZK02）；
    # col 0 = 西（ZK01/ZK03），col 1 = 东（ZK02/ZK04）。
    values = _surface_values(files["surfaces.bin"])
    grid = 2
    # 缺失的 Q3al（stratum=1）在 ZK02 角点（row=1,col=1）顶底重合。
    q3_top_at_zk02 = _surface_at(
        values, strata_count=3, grid=grid, stratum=1, top=True, row=1, col=1
    )
    q3_bottom_at_zk02 = _surface_at(
        values, strata_count=3, grid=grid, stratum=1, top=False, row=1, col=1
    )
    assert q3_top_at_zk02 == pytest.approx(q3_bottom_at_zk02, abs=1e-4)
    # 其余三个角点 Q3al 厚度应为 8 m（实测 4..12）。
    for row in range(2):
        for col in range(2):
            if (row, col) == (1, 1):
                continue
            top_value = _surface_at(
                values, strata_count=3, grid=grid, stratum=1, top=True, row=row, col=col
            )
            bottom_value = _surface_at(
                values, strata_count=3, grid=grid, stratum=1, top=False, row=row, col=col
            )
            assert top_value - bottom_value == pytest.approx(8.0, abs=1e-4)
    # 不做穿插，且交界连续。
    for stratum in range(3):
        for row in range(2):
            for col in range(2):
                top_value = _surface_at(
                    values,
                    strata_count=3,
                    grid=grid,
                    stratum=stratum,
                    top=True,
                    row=row,
                    col=col,
                )
                bottom_value = _surface_at(
                    values,
                    strata_count=3,
                    grid=grid,
                    stratum=stratum,
                    top=False,
                    row=row,
                    col=col,
                )
                assert top_value >= bottom_value - 1e-4


def test_every_hole_uses_same_horizontal_position_for_all_depths(tmp_path: Path) -> None:
    env = _env(tmp_path)
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    files = _uploaded(env)
    boreholes = json.loads(files["boreholes.json"].decode("utf-8"))
    for item in boreholes["boreholes"]:
        # 垂直孔：顶底、各层共用孔口 east/north；local.z=-north。
        assert item["local"]["x"] == pytest.approx(item["east"])
        assert item["local"]["z"] == pytest.approx(-item["north"])
        for layer in item["layers"]:
            assert layer["topElevation"] - item["elevation"] == pytest.approx(-layer["topDepth"])
            assert layer["bottomElevation"] - item["elevation"] == pytest.approx(
                -layer["bottomDepth"]
            )


def test_missing_top_middle_and_bottom_layers_pinch_at_corner_controls(tmp_path: Path) -> None:
    # 四个角点分别缺失 Q4ml（ZK01）、Q3al（ZK02）、N2（ZK03），ZK04 完整；
    # gridSize=2/bufferRatio=0 时角点即网格节点，可精确检查尖灭厚度为 0。
    corners = [
        ("ZK01", 116.0, 39.0),
        ("ZK02", 116.02, 39.0),
        ("ZK03", 116.0, 39.02),
        ("ZK04", 116.02, 39.02),
    ]
    collars = [
        {
            "hole_id": hole_id,
            "elevation": 100.0,
            "total_depth": 20.0,
            "x": lng,
            "y": lat,
            "hole_name": "",
            "hole_type": "",
            "vertical_datum": "",
            "survey_date": "",
            "remarks": "",
        }
        for hole_id, lng, lat in corners
    ]
    intervals = {
        "Q4ml": (0.0, 4.0),
        "Q3al": (4.0, 12.0),
        "N2": (12.0, 20.0),
    }
    missing = {"ZK01": "Q4ml", "ZK02": "Q3al", "ZK03": "N2", "ZK04": None}
    layers: list[dict[str, Any]] = []
    for hole_id, _lng, _lat in corners:
        seq = 1
        for code, (top, bottom) in intervals.items():
            if missing[hole_id] == code:
                continue
            layers.append(
                {
                    "hole_id": hole_id,
                    "layer_seq": seq,
                    "stratum_code": code,
                    "stratum_name": "素填土" if code == "Q4ml" else "地层",
                    "lithology_code": "",
                    "top_depth": top,
                    "bottom_depth": bottom,
                    "geologic_age": "",
                    "genesis": "",
                    "description": "",
                }
            )
            seq += 1
    # 让 N2 的跨孔名称一致（避免与 Q4ml 同名冲突）。
    for layer in layers:
        layer["stratum_name"] = {"Q4ml": "素填土", "Q3al": "粉质粘土", "N2": "砂岩"}[
            layer["stratum_code"]
        ]

    env = _env(
        tmp_path,
        _zip_tables(collars, layers),
        params={"srid": 4326, "gridSize": 2, "bufferRatio": 0.0, "interpolation": "idw"},
    )
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    files = _uploaded(env)
    values = _surface_values(files["surfaces.bin"])
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    assert [entry["minThickness"] for entry in manifest["strata"]] == [0.0, 0.0, 0.0]
    # 角点映射：row 0 北（ZK03/ZK04）、row 1 南（ZK01/ZK02）；
    # col 0 西（ZK01/ZK03）、col 1 东（ZK02/ZK04）。
    corner_cell = {"ZK01": (1, 0), "ZK02": (1, 1), "ZK03": (0, 0), "ZK04": (0, 1)}
    # 连续模型约定：缺失层在孔处厚度为零，其下伏层的顶面贴合上覆层底（缺芯间隙
    # 被下伏层吸收），因此 ZK02 的 N2 由 12–20 m 上延为 4–20 m（厚 16 m）。
    expected_thickness = {
        "ZK01": {"Q4ml": 0.0, "Q3al": 8.0, "N2": 8.0},
        "ZK02": {"Q4ml": 4.0, "Q3al": 0.0, "N2": 16.0},
        "ZK03": {"Q4ml": 4.0, "Q3al": 8.0, "N2": 0.0},
        "ZK04": {"Q4ml": 4.0, "Q3al": 8.0, "N2": 8.0},
    }
    for hole_id, thicknesses in expected_thickness.items():
        row, col = corner_cell[hole_id]
        for stratum_index, code in enumerate(["Q4ml", "Q3al", "N2"]):
            top_value = _surface_at(
                values,
                strata_count=3,
                grid=2,
                stratum=stratum_index,
                top=True,
                row=row,
                col=col,
            )
            bottom_value = _surface_at(
                values,
                strata_count=3,
                grid=2,
                stratum=stratum_index,
                top=False,
                row=row,
                col=col,
            )
            assert top_value - bottom_value == pytest.approx(thicknesses[code], abs=1e-4)
    # 任意节点、任意层不穿插，且相邻层顶底严格连续。
    for row in range(2):
        for col in range(2):
            for stratum_index in range(3):
                top_value = _surface_at(
                    values,
                    strata_count=3,
                    grid=2,
                    stratum=stratum_index,
                    top=True,
                    row=row,
                    col=col,
                )
                bottom_value = _surface_at(
                    values,
                    strata_count=3,
                    grid=2,
                    stratum=stratum_index,
                    top=False,
                    row=row,
                    col=col,
                )
                assert top_value >= bottom_value - 1e-4
                if stratum_index < 2:
                    next_top = _surface_at(
                        values,
                        strata_count=3,
                        grid=2,
                        stratum=stratum_index + 1,
                        top=True,
                        row=row,
                        col=col,
                    )
                    assert bottom_value == pytest.approx(next_top, abs=1e-5)
    # 尖灭处 GLB 必须是闭合流形：不能因亚微米级伪厚度残留零面积侧壁三角形。
    for entry in manifest["strata"]:
        primitive = parse_glb_bytes(files[entry["glbPath"]], label=entry["glbPath"]).primitives[0]
        _assert_watertight_primitive(primitive)
    combined = parse_glb_bytes(files["model.glb"], label="model.glb")
    for primitive in combined.primitives:
        _assert_watertight_primitive(primitive)


@pytest.mark.parametrize("only_hole", ["ZK01", "ZK02", "ZK03", "ZK04"])
def test_stratum_present_at_only_one_corner_is_watertight(tmp_path: Path, only_hole: str) -> None:
    """仅一个角点保留厚度的地层（其余三角尖灭）必须仍是闭合 2-流形。"""

    corners = [
        ("ZK01", 116.0, 39.0),
        ("ZK02", 116.02, 39.0),
        ("ZK03", 116.0, 39.02),
        ("ZK04", 116.02, 39.02),
    ]
    collars = [
        {
            "hole_id": hole_id,
            "elevation": 100.0,
            "total_depth": 20.0,
            "x": x,
            "y": y,
            "hole_name": "",
            "hole_type": "",
            "vertical_datum": "",
            "survey_date": "",
            "remarks": "",
        }
        for hole_id, x, y in corners
    ]
    layers: list[dict[str, Any]] = []
    for hole_id, _x, _y in corners:
        seq = 1
        layers.append(
            {
                "hole_id": hole_id,
                "layer_seq": seq,
                "stratum_code": "A",
                "stratum_name": "A层",
                "lithology_code": "",
                "top_depth": 0.0,
                "bottom_depth": 4.0,
                "geologic_age": "",
                "genesis": "",
                "description": "",
            }
        )
        seq += 1
        if hole_id == only_hole:
            layers.append(
                {
                    "hole_id": hole_id,
                    "layer_seq": seq,
                    "stratum_code": "B",
                    "stratum_name": "B层",
                    "lithology_code": "",
                    "top_depth": 4.0,
                    "bottom_depth": 12.0,
                    "geologic_age": "",
                    "genesis": "",
                    "description": "",
                }
            )
            seq += 1
        layers.append(
            {
                "hole_id": hole_id,
                "layer_seq": seq,
                "stratum_code": "C",
                "stratum_name": "C层",
                "lithology_code": "",
                "top_depth": 12.0,
                "bottom_depth": 20.0,
                "geologic_age": "",
                "genesis": "",
                "description": "",
            }
        )
    env = _env(
        tmp_path,
        _zip_tables(collars, layers),
        params={"srid": 4326, "gridSize": 2, "bufferRatio": 0.0, "interpolation": "idw"},
    )
    assert _run_worker(env) == JobOutcome.SUCCEEDED
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    b_entry = next(entry for entry in manifest["strata"] if entry["stratumCode"] == "B")
    assert b_entry["minThickness"] == 0.0
    primitive = parse_glb_bytes(files[b_entry["glbPath"]], label="B.glb").primitives[0]
    assert len(primitive.indices) // 3 == 6  # 四面体式楔体
    _assert_watertight_primitive(primitive)


def test_rbf_large_pinch_plateau_stays_watertight(tmp_path: Path) -> None:
    """RBF 过一个角点形成大面积零厚度平台时，GLB 仍须为闭合 2-流形（无 4-shared 边）。"""

    corners = [
        ("ZK01", 116.0, 39.0),
        ("ZK02", 116.02, 39.0),
        ("ZK03", 116.0, 39.02),
        ("ZK04", 116.02, 39.02),
    ]
    collars = [
        {
            "hole_id": hole_id,
            "elevation": 100.0,
            "total_depth": 20.0,
            "x": x,
            "y": y,
            "hole_name": "",
            "hole_type": "",
            "vertical_datum": "",
            "survey_date": "",
            "remarks": "",
        }
        for hole_id, x, y in corners
    ]
    layers: list[dict[str, Any]] = []
    for hole_id, _x, _y in corners:
        seq = 1
        layers.append(
            {
                "hole_id": hole_id,
                "layer_seq": seq,
                "stratum_code": "A",
                "stratum_name": "A层",
                "lithology_code": "",
                "top_depth": 0.0,
                "bottom_depth": 4.0,
                "geologic_age": "",
                "genesis": "",
                "description": "",
            }
        )
        seq += 1
        if hole_id == "ZK03":
            layers.append(
                {
                    "hole_id": hole_id,
                    "layer_seq": seq,
                    "stratum_code": "B",
                    "stratum_name": "B层",
                    "lithology_code": "",
                    "top_depth": 4.0,
                    "bottom_depth": 12.0,
                    "geologic_age": "",
                    "genesis": "",
                    "description": "",
                }
            )
            seq += 1
        layers.append(
            {
                "hole_id": hole_id,
                "layer_seq": seq,
                "stratum_code": "C",
                "stratum_name": "C层",
                "lithology_code": "",
                "top_depth": 12.0,
                "bottom_depth": 20.0,
                "geologic_age": "",
                "genesis": "",
                "description": "",
            }
        )
    env = _env(
        tmp_path,
        _zip_tables(collars, layers),
        params={"srid": 4326, "gridSize": 40, "bufferRatio": 0.1, "interpolation": "rbf"},
    )
    assert _run_worker(env) == JobOutcome.SUCCEEDED
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    b_entry = next(entry for entry in manifest["strata"] if entry["stratumCode"] == "B")
    # 尖灭近似：B 层仅在一个孔附近较厚，其余大面积接近零（保留 float32 可分辨薄层）。
    assert b_entry["averageThickness"] < 5.0
    assert b_entry["minThickness"] < 0.01
    primitive = parse_glb_bytes(files[b_entry["glbPath"]], label="B.glb").primitives[0]
    _assert_watertight_primitive(primitive)


def test_missing_layer_at_interior_hole_keeps_watertight_thin_floor(tmp_path: Path) -> None:
    """内部孔缺层时用 0.1 mm 级极薄层避免点接触奇点，同时保持视觉/统计尖灭。"""

    holes = [
        ("ZK01", 116.0, 39.0),
        ("ZK02", 116.02, 39.0),
        ("ZK03", 116.0, 39.02),
        ("ZK04", 116.02, 39.02),
        ("ZK05", 116.01, 39.01),
    ]
    collars = [
        {
            "hole_id": hole_id,
            "elevation": 100.0,
            "total_depth": 20.0,
            "x": x,
            "y": y,
            "hole_name": "",
            "hole_type": "",
            "vertical_datum": "",
            "survey_date": "",
            "remarks": "",
        }
        for hole_id, x, y in holes
    ]
    layers: list[dict[str, Any]] = []
    for hole_id, _x, _y in holes:
        seq = 1
        layers.append(
            {
                "hole_id": hole_id,
                "layer_seq": seq,
                "stratum_code": "A",
                "stratum_name": "A层",
                "lithology_code": "",
                "top_depth": 0.0,
                "bottom_depth": 4.0,
                "geologic_age": "",
                "genesis": "",
                "description": "",
            }
        )
        seq += 1
        if hole_id != "ZK05":
            layers.append(
                {
                    "hole_id": hole_id,
                    "layer_seq": seq,
                    "stratum_code": "B",
                    "stratum_name": "B层",
                    "lithology_code": "",
                    "top_depth": 4.0,
                    "bottom_depth": 12.0,
                    "geologic_age": "",
                    "genesis": "",
                    "description": "",
                }
            )
            seq += 1
        layers.append(
            {
                "hole_id": hole_id,
                "layer_seq": seq,
                "stratum_code": "C",
                "stratum_name": "C层",
                "lithology_code": "",
                "top_depth": 12.0,
                "bottom_depth": 20.0,
                "geologic_age": "",
                "genesis": "",
                "description": "",
            }
        )
    env = _env(
        tmp_path,
        _zip_tables(collars, layers),
        params={"srid": 4326, "gridSize": 5, "bufferRatio": 0.0, "interpolation": "idw"},
    )
    assert _run_worker(env) == JobOutcome.SUCCEEDED
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    b_entry = next(entry for entry in manifest["strata"] if entry["stratumCode"] == "B")
    assert 0.0 < b_entry["minThickness"] < 0.01
    primitive = parse_glb_bytes(files[b_entry["glbPath"]], label="B.glb").primitives[0]
    _assert_watertight_primitive(primitive)


def test_unsafe_stratum_code_is_sanitized_in_artifact_paths(tmp_path: Path) -> None:
    collars = _collars()
    layers = _layers()
    for layer in layers:
        if layer["stratum_code"] == "Q4ml":
            layer["stratum_code"] = "../../Q4/evil"
    env = _env(tmp_path, _zip_tables(collars, layers))
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    files = _uploaded(env)
    assert all(".." not in name and not name.startswith("/") for name in files)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    glb_path = manifest["strata"][0]["glbPath"]
    assert glb_path.startswith("strata/1_") and glb_path.endswith(".glb")
    assert glb_path in files
    assert "evil" in glb_path
    assert not (env.settings.work_dir / "job_1" / "output" / "Q4").exists()


# ---------------------------------------------------------------------------
# 输入形态：单表 CSV / 双 Sheet XLSX / 顶层目录包裹
# ---------------------------------------------------------------------------


def test_single_table_csv_with_bom_and_camel_case_headers(tmp_path: Path) -> None:
    csv_text = _flat_csv(_collars(), _layers()).replace("hole_id", "holeId", 1)
    env = _env(tmp_path, "\ufeff" + csv_text, suffix=".csv")
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    dataset = env.repo.dataset_state(env.dataset_id)
    assert dataset.meta_json["sourceFormat"] == "csv_single_table"
    assert dataset.meta_json["boreholeCount"] == 6
    files = _uploaded(env)
    assert set(files) >= {"manifest.json", "boreholes.json", "model.glb", "surfaces.bin"}


def test_two_sheet_xlsx_direct_input(tmp_path: Path) -> None:
    payload = _xlsx_bytes(
        [
            ("collar", COLLAR_HEADERS, _collars()),
            ("strata", STRATA_HEADERS, _layers()),
        ]
    )
    env = _env(tmp_path, payload, suffix=".xlsx")
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    dataset = env.repo.dataset_state(env.dataset_id)
    assert dataset.meta_json["sourceFormat"] == "xlsx_two_sheet"
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    assert manifest["strata"][0]["stratumName"] == "素填土"
    assert manifest["boreholeCount"] == 6


def test_zip_with_single_top_level_wrapper_and_xlsx(tmp_path: Path) -> None:
    payload = _xlsx_bytes(
        [
            ("collar", COLLAR_HEADERS, _collars()),
            ("strata", STRATA_HEADERS, _layers()),
        ]
    )
    env = _env(
        tmp_path,
        _zip_bytes({"survey_pkg/input.xlsx": payload, "survey_pkg/readme.txt": "说明"}),
        suffix=".zip",
    )
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    dataset = env.repo.dataset_state(env.dataset_id)
    assert dataset.meta_json["sourceFormat"] == "zip_xlsx_two_sheet"
    assert dataset.meta_json["sourceContainer"] == "zip"


def test_zip_two_table_with_wrapper_directory(tmp_path: Path) -> None:
    env = _env(tmp_path, _zip_tables(_collars(), _layers(), wrapper="pkg"), suffix=".zip")
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    dataset = env.repo.dataset_state(env.dataset_id)
    assert dataset.meta_json["sourceFormat"] == "zip_csv_two_table"


# ---------------------------------------------------------------------------
# 质检：主键 / 外键 / 深度拓扑 / 共线性 / 一致性
# ---------------------------------------------------------------------------


def _mutated_error(
    tmp_path: Path,
    collars: list[dict[str, Any]],
    layers: list[dict[str, Any]],
    **env_kwargs: Any,
) -> str:
    env = _env(tmp_path, _zip_tables(collars, layers), **env_kwargs)
    return _run_error(env)


def test_rejects_duplicate_collar_hole_id(tmp_path: Path) -> None:
    collars = _collars()
    duplicate = dict(collars[0])
    duplicate["x"] = 116.5
    collars.append(duplicate)
    message = _mutated_error(tmp_path, collars, _layers())
    assert "hole_id" in message and "重复" in message


def test_rejects_orphan_strata_foreign_key(tmp_path: Path) -> None:
    layers = _layers()
    layers[0]["hole_id"] = "ZK99"
    message = _mutated_error(tmp_path, _collars(), layers)
    assert "外键" in message or "不存在" in message
    assert "ZK99" in message


def test_hole_without_layers_warns_and_is_excluded_from_interpolation(tmp_path: Path) -> None:
    layers = [layer for layer in _layers() if layer["hole_id"] != "ZK06"]
    env = _env(tmp_path, _zip_tables(_collars(), layers))
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    dataset = env.repo.dataset_state(env.dataset_id)
    warnings = dataset.meta_json["warnings"]
    assert any("ZK06" in item and "分层记录" in item for item in warnings)
    assert dataset.meta_json["boreholeCount"] == 6
    assert dataset.meta_json["modeledBoreholeCount"] == 5
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    assert manifest["modeledBoreholeCount"] == 5
    assert manifest["warnings"] == warnings
    boreholes = json.loads(files["boreholes.json"].decode("utf-8"))
    assert boreholes["boreholeCount"] == 6
    zk06 = next(item for item in boreholes["boreholes"] if item["holeId"] == "ZK06")
    assert zk06["layers"] == []
    assert zk06["boundaryDepths"] == []
    # 其余 5 孔仍足以建模；网格只覆盖参与插值的钻孔范围。
    assert manifest["surfaces"]["shape"] == [3, 2, 12, 12]
    assert manifest["strata"][0]["holeCount"] == 5
    assert {entry["holeCount"] for entry in manifest["strata"]} == {5}


def test_rejects_overlapping_layers(tmp_path: Path) -> None:
    layers = _layers()
    layers[1]["top_depth"] = 2.0  # Q4ml bottom ~3.2
    message = _mutated_error(tmp_path, _collars(), layers)
    assert "重叠" in message


def test_rejects_depth_out_of_range_and_invalid_order(tmp_path: Path) -> None:
    layers = _layers()
    layers[2]["bottom_depth"] = 31.0  # total_depth=30
    message = _mutated_error(tmp_path, _collars(), layers)
    assert "total_depth" in message

    layers = _layers()
    layers[1]["bottom_depth"] = layers[1]["top_depth"]
    message = _mutated_error(tmp_path, _collars(), layers)
    assert "top_depth" in message and "bottom_depth" in message

    layers = _layers()
    layers[0]["top_depth"] = -0.5
    message = _mutated_error(tmp_path, _collars(), layers)
    assert "top_depth" in message and "0" in message


def test_rejects_duplicate_layer_seq_and_duplicate_stratum_code(tmp_path: Path) -> None:
    layers = _layers()
    layers[1]["layer_seq"] = 1
    message = _mutated_error(tmp_path, _collars(), layers)
    assert "layer_seq" in message and "重复" in message

    layers = _layers()
    layers[1]["stratum_code"] = "Q4ml"
    layers[1]["stratum_name"] = "素填土"
    message = _mutated_error(tmp_path, _collars(), layers)
    assert "stratum_code" in message and "重复" in message


def test_rejects_inconsistent_stratum_name_across_holes(tmp_path: Path) -> None:
    layers = _layers()
    layers[1]["stratum_name"] = "淤泥质粘土"
    message = _mutated_error(tmp_path, _collars(), layers)
    assert "Q3al" in message and "不一致" in message


def test_rejects_fewer_than_three_holes(tmp_path: Path) -> None:
    collars = _collars()[:2]
    layers = [layer for layer in _layers() if layer["hole_id"] in {"ZK01", "ZK02"}]
    message = _mutated_error(tmp_path, collars, layers)
    assert "3 个" in message and "非共线" in message


def test_rejects_collinear_boreholes(tmp_path: Path) -> None:
    collars = _collars()[:4]
    for collar in collars:
        collar["y"] = 39.0
    layers = [layer for layer in _layers() if layer["hole_id"] in {c["hole_id"] for c in collars}]
    message = _mutated_error(tmp_path, collars, layers)
    assert "非共线" in message


def test_rejects_invalid_hole_type(tmp_path: Path) -> None:
    collars = _collars()
    collars[0]["hole_type"] = "unknown_type"
    message = _mutated_error(tmp_path, collars, _layers())
    assert "hole_type" in message


def test_rejects_inconsistent_repeated_collar_fields_in_single_table(tmp_path: Path) -> None:
    rows = _flat_rows(_collars(), _layers())
    for row in rows:
        if row["hole_id"] == "ZK01" and row["layer_seq"] == 2:
            row["elevation"] = 123.4
    csv_text = _csv_text(
        COLLAR_HEADERS + [name for name in STRATA_HEADERS if name != "hole_id"], rows
    )
    env = _env(tmp_path, csv_text, suffix=".csv")
    message = _run_error(env)
    assert "孔口字段" in message and "elevation" in message


# ---------------------------------------------------------------------------
# 参数 / 任务 / raw_key 校验
# ---------------------------------------------------------------------------


def test_requires_explicit_srid(tmp_path: Path) -> None:
    env = _env(tmp_path, params={"gridSize": 8})
    message = _run_error(env)
    assert "srid" in message
    assert env.storage.download_requests == []


def test_rejects_unsupported_srid_before_download(tmp_path: Path) -> None:
    env = _env(tmp_path, params={"srid": 32699, "gridSize": 8})
    message = _run_error(env)
    assert "不支持" in message and "32699" in message
    assert env.storage.download_requests == []


def test_rejects_bad_params_before_download(tmp_path: Path) -> None:
    cases = [
        ({"srid": 4326, "interpolation": "nearest"}, "interpolation"),
        ({"srid": 4326, "gridSize": 1}, "gridSize"),
        ({"srid": 4326, "gridSize": True}, "gridSize"),
        ({"srid": 4326, "bufferRatio": -0.2}, "bufferRatio"),
        ({"srid": 4326, "bufferRatio": "big"}, "bufferRatio"),
    ]
    for params, keyword in cases:
        env = _env(tmp_path / keyword, params=params)
        message = _run_error(env)
        assert keyword in message
        assert env.storage.download_requests == []


def test_rejects_wrong_category_and_non_direct_job(tmp_path: Path) -> None:
    env = _env(tmp_path / "wrong-category", category="vector")
    assert "geology" in _run_error(env)

    env = _env(tmp_path / "mismatch", job_dataset_id=999)
    message = _run_error(env, job_dataset_id=999)
    assert "dataset_id" in message


def test_rejects_vsi_url_and_unsupported_raw_key(tmp_path: Path) -> None:
    env = _env(tmp_path / "vsi", raw_key="raw/vsicurl/geology.zip")
    message = _run_error(env)
    assert "vsi" in message.lower() or "虚拟路径" in message

    env = _env(tmp_path / "url", raw_key="https://example.com/geology.zip")
    message = _run_error(env)
    assert "URL" in message or "相对" in message

    env = _env(tmp_path / "drive", raw_key="C:/raw/geology.zip")
    message = _run_error(env)
    assert "盘符" in message or "冒号" in message or "相对" in message
    assert env.storage.download_requests == []

    env = _env(tmp_path / "suffix", raw=None, suffix=".txt")
    message = _run_error(env)
    assert "仅支持" in message


def test_rejects_malformed_zip_and_zip_slip(tmp_path: Path) -> None:
    env = _env(tmp_path / "bad-zip", b"not a zip", suffix=".zip")
    assert "ZIP" in _run_error(env)

    payload = _zip_bytes({"../evil.csv": _flat_csv(_collars(), _layers())})
    env = _env(tmp_path / "slip", payload, suffix=".zip")
    message = _run_error(env)
    assert "安全解包" in message
    assert not (tmp_path / "evil.csv").exists()
    assert env.storage.directory_upload_calls == []


# ---------------------------------------------------------------------------
# 缺芯 Warning（不阻断建模）
# ---------------------------------------------------------------------------


def test_gap_warnings_are_reported_but_do_not_block_modeling(tmp_path: Path) -> None:
    layers = _layers()
    # ZK01：首层顶 1 m、层间缺芯 2..4 m、孔底缺芯 28..30 m。
    layers[0]["top_depth"] = 1.0
    layers[1]["top_depth"] = 4.0
    layers[2]["bottom_depth"] = 28.0
    env = _env(tmp_path, _zip_tables(_collars(), layers))
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED

    dataset = env.repo.dataset_state(env.dataset_id)
    meta = dataset.meta_json
    warnings = meta["warnings"]
    assert isinstance(warnings, list) and warnings
    assert any("ZK01" in item and "孔口" in item and "缺芯" in item for item in warnings)
    assert any("ZK01" in item and "第 1 层底" in item and "缺芯" in item for item in warnings)
    assert any("ZK01" in item and "底部缺芯" in item for item in warnings)
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    assert manifest["warnings"] == warnings
    boreholes = json.loads(files["boreholes.json"].decode("utf-8"))
    assert boreholes["warnings"] == warnings
    # 非缺芯钻孔不产生误报。
    assert not any("ZK02" in item for item in warnings)


def test_no_warning_key_still_present_for_clean_data(tmp_path: Path) -> None:
    env = _env(tmp_path)
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    dataset = env.repo.dataset_state(env.dataset_id)
    assert dataset.meta_json["warnings"] == []
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    assert manifest["warnings"] == []


def test_scheme_id_is_preserved_in_metadata(tmp_path: Path) -> None:
    params = {
        "srid": 4326,
        "gridSize": 10,
        "interpolation": "idw",
        "schemeId": 7,
    }
    env = _env(tmp_path, params=params)
    outcome = _run_worker(env)
    assert outcome == JobOutcome.SUCCEEDED
    dataset = env.repo.dataset_state(env.dataset_id)
    assert dataset.meta_json["schemeId"] == 7
    assert dataset.meta_json["params"]["schemeId"] == 7
    files = _uploaded(env)
    manifest = json.loads(files["manifest.json"].decode("utf-8"))
    assert manifest["schemeId"] == 7
    assert manifest["params"]["schemeId"] == 7
    assert manifest["name"] == "dataset"


# ---------------------------------------------------------------------------
# 取消 / 进度 / 失败清理
# ---------------------------------------------------------------------------


def test_cancel_before_start_prevents_download_and_upload(tmp_path: Path) -> None:
    env = _env(tmp_path)
    event = threading.Event()
    event.set()
    with pytest.raises(TaskCanceledError):
        _run_direct(env, cancel_event=event)
    assert env.storage.download_requests == []
    assert env.storage.directory_upload_calls == []


def test_cancel_during_interpolation_stops_before_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gis_processor.handlers.geology_core as core

    env = _env(tmp_path)
    event = threading.Event()
    original = core.interpolate_field
    calls: list[int] = []

    def cancel_after_first(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        event.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(core, "interpolate_field", cancel_after_first)
    with pytest.raises(TaskCanceledError):
        _run_direct(env, cancel_event=event)
    assert len(calls) == 1
    assert env.storage.directory_upload_calls == []


def test_progress_is_monotonic_and_reaches_upload_milestones(tmp_path: Path) -> None:
    env = _env(tmp_path)
    progress: list[int] = []
    update = _run_direct(env, progress=progress)
    assert update.status == "ready"
    assert progress[0] == 5
    assert 15 in progress and 20 in progress and 25 in progress
    assert 35 in progress and 50 in progress and 70 in progress and 96 in progress
    assert progress == sorted(progress)
    assert progress[-1] == 96
    assert 75 in progress and 95 in progress
    assert set(progress) >= {5, 15, 20, 25, 35, 50, 70, 75, 95, 96}


def test_worker_failure_marks_dataset_failed_and_cleans_job_dir(tmp_path: Path) -> None:
    layers = _layers()
    layers[1]["top_depth"] = 2.0  # overlap -> HandlerError
    env = _env(
        tmp_path,
        _zip_tables(_collars(), layers),
        settings_overrides={"max_retries": 1},
    )
    outcome = _run_worker(env)
    assert outcome == JobOutcome.FAILED
    job = env.repo.job_state(env.job_id)
    assert job.status == "failed"
    assert "地质" in (job.error_message or "") or "重叠" in (job.error_message or "")
    assert env.repo.dataset_state(env.dataset_id).status == "failed"
    assert env.storage.directory_upload_calls == []
    assert not (env.settings.work_dir / "job_1").exists()


# ---------------------------------------------------------------------------
# 核心函数级测试（不经过 Handler）：边界与乱序输入
# ---------------------------------------------------------------------------


def test_core_normalizes_layers_and_boundaries_without_handler(tmp_path: Path) -> None:
    # 行顺序打乱 + 缺中间层：应通过拓扑排序恢复 Q4ml -> Q3al -> N2。
    collars = _collars()[:4]
    layers = [layer for layer in _layers() if layer["hole_id"] in {"ZK01", "ZK02", "ZK03", "ZK04"}]
    # ZK02 缺 Q3al，且 N2 上移贴合 Q4ml 底。
    layers = [
        layer
        for layer in layers
        if not (layer["hole_id"] == "ZK02" and layer["stratum_code"] == "Q3al")
    ]
    for layer in layers:
        if layer["hole_id"] == "ZK02" and layer["stratum_code"] == "N2":
            layer["top_depth"] = next(
                item["bottom_depth"]
                for item in _layers()
                if item["hole_id"] == "ZK02" and item["stratum_code"] == "Q4ml"
            )
            layer["layer_seq"] = 2
    rows: list[dict[str, Any]] = []
    for layer in reversed(layers):
        row = next(collar for collar in collars if collar["hole_id"] == layer["hole_id"])
        rows.append({**row, **layer})
    csv_text = _csv_text(
        COLLAR_HEADERS + [name for name in STRATA_HEADERS if name != "hole_id"], rows
    )
    raw = load_tables_from_file(_write(tmp_path / "single.csv", csv_text), label="single.csv")
    assert raw.mode == "single_table"
    params = parse_geology_params(
        {"srid": 4326, "gridSize": 6, "bufferRatio": 0.0, "interpolation": "idw"}
    )
    data = build_geology_data(raw, params)
    assert [stratum.stratum_code for stratum in data.strata] == ["Q4ml", "Q3al", "N2"]
    zk02 = next(hole for hole in data.boreholes if hole.hole_id == "ZK02")
    assert zk02.boundary_depths[1] == pytest.approx(zk02.boundary_depths[2])
    artifact = build_geology_artifacts(data, params, dataset_id=77, raw_key="raw/test.csv")
    assert artifact.artifact_key == "geology/77"
    assert artifact.bbox[0] < artifact.center_lng < artifact.bbox[2]
    assert set(artifact.files) == {
        "manifest.json",
        "boreholes.json",
        "model.glb",
        "surfaces.bin",
        "strata/1_Q4ml.glb",
        "strata/2_Q3al.glb",
        "strata/3_N2.glb",
    }


def _write(path: Path, content: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_bytes(content)
    return path


def test_input_module_errors_are_exposed_as_handler_errors(tmp_path: Path) -> None:
    env = _env(tmp_path, "hole_id,x,y\na,1,2\n", suffix=".csv")
    message = _run_error(env)
    assert "解析钻孔数据失败" in message
    assert "elevation" in message or "total_depth" in message


def test_geology_input_helpers_direct(tmp_path: Path) -> None:
    # 直接验证公共 loader 的返回值契约，防止 Handler 之外被复用时漂移。
    zip_path = _write(tmp_path / "pkg.zip", _zip_tables(_collars(), _layers()))
    root = tmp_path / "extract"
    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(root)
    raw = load_tables_from_directory(root)
    assert raw.mode == "two_table"
    assert raw.source_format == "zip_csv_two_table"
    assert len(raw.collar_rows) == 6 and len(raw.strata_rows) == 18
    assert raw.collar_rows[0]["hole_id"] == "ZK01"
    with pytest.raises(GeologyInputError):
        load_tables_from_file(_write(tmp_path / "empty.csv", ""))
