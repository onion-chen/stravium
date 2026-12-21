"""``clip`` 与 ``buffer`` 算子单元测试（不依赖外部 PostGIS / RustFS / RabbitMQ）。

- 参数校验：bbox / GeoJSON 白名单与大小、深度、外部引用限制；buffer 距离/单位/分段。
- 栅格裁剪：使用真实 GDAL 生成源 GeoTIFF 并验证 raw / COG 两种来源、bbox 与
  GeoJSON 掩膜、地形类别输出与最终上传字节确为 COG（``gdalinfo LAYOUT=COG``）。
- 矢量裁剪与 buffer：使用内存 Repository + 假 GDAL runner 捕捉命令参数、校验
  ``PGPASSWORD`` 只出现在子进程环境、SQL 表名仅来自白名单，并覆盖回退与错误路径。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import (
    SAMPLE_GEOJSON_3857,
    SAMPLE_GEOJSON_4326,
    FakeStorage,
    InMemoryRepository,
    create_geotiff,
    make_settings,
    run_gdal_tool,
    write_geojson,
)

from gis_processor.handlers.base import (
    CommandResult,
    GdalCommandError,
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.buffer import (
    DEFAULT_BUFFER_SEGMENTS,
    MAX_BUFFER_DISTANCE_METERS,
    BufferHandler,
    build_buffer_import_command,
    parse_buffer_params,
)
from gis_processor.handlers.clip import (
    MAX_CLIP_GEOJSON_BYTES,
    ClipHandler,
    build_postgis_export_command,
    build_raster_warp_command,
    build_vector_clip_import_command,
    parse_clip_params,
)
from gis_processor.handlers.ingest_vector import build_ogr2ogr_command
from gis_processor.metrics import Metrics
from gis_processor.models import (
    Job,
    JobMessage,
    VectorTableMetadata,
    spatial_table_name,
)
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

# ----------------------------------------------------------------------
# 测试辅助
# ----------------------------------------------------------------------


def _square_polygon(minx: float, miny: float, maxx: float, maxy: float) -> dict[str, Any]:
    """返回闭合的逆时针方形 Polygon 几何（WGS84 经纬度）。"""

    return {
        "type": "Polygon",
        "coordinates": [
            [
                [minx, miny],
                [maxx, miny],
                [maxx, maxy],
                [minx, maxy],
                [minx, miny],
            ]
        ],
    }


def _feature(geometry: dict[str, Any], properties: dict[str, Any] | None = None) -> dict[str, Any]:
    """包装一个 GeoJSON Feature。"""

    return {
        "type": "Feature",
        "properties": properties if properties is not None else {},
        "geometry": geometry,
    }


def _business_metadata(
    *,
    feature_count: int = 2,
    bbox: tuple[float, float, float, float] | None = (100.0, 30.0, 105.0, 35.0),
) -> VectorTableMetadata:
    """模拟 PostGIS 表元数据：包含业务字段与待过滤的系统列 ``ogc_fid`` / ``geom``。"""

    return VectorTableMetadata(
        feature_count=feature_count,
        fields=(
            {"name": "name", "type": "text", "nullable": True},
            {"name": "pop", "type": "integer", "nullable": True},
            {"name": "ogc_fid", "type": "integer", "nullable": False},
            {"name": "geom", "type": "geometry", "nullable": True},
        ),
        bbox=bbox,
    )


def _make_ctx(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    dataset_id: int = 1,
    job_id: int = 1,
    job_type: str = "clip",
    params: Any = None,
    runner: Any = None,
    cancel_event: threading.Event | None = None,
) -> tuple[JobContext, list[int]]:
    """直接构造 ``JobContext``，便于注入假 runner 并观察进度回调。"""

    dataset = repo.dataset_state(dataset_id)
    cancel = cancel_event if cancel_event is not None else threading.Event()
    resolved_runner = (
        runner if runner is not None else GdalRunner(settings=settings, cancel_event=cancel)
    )
    job = Job(
        id=job_id,
        dataset_id=dataset_id,
        job_type=job_type,
        queue="heavy",
        params_json=dict(params or {}),
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=dataset,
        settings=settings,
        repository=repo,
        storage=storage,
        runner=resolved_runner,
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=cancel,
        progress_callback=progress.append,
    )
    return ctx, progress


def _run_through_worker(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    handler: Any,
    *,
    job_id: int = 1,
    dataset_id: int = 1,
) -> JobOutcome:
    """经由真实 ``JobProcessor`` 执行算子（验证原子回写、进度与临时目录清理）。"""

    registry = HandlerRegistry()
    registry.register(handler)
    metrics = Metrics(registry=CollectorRegistry())
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=metrics,
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )
    job = repo.job_state(job_id)
    return processor.handle_message(
        JobMessage(
            job_id=job_id,
            dataset_id=dataset_id,
            job_type=job.job_type,
            trace_id="trace-clip-buffer",
        ),
        queue=job.queue,
    )


def _uploaded_gdalinfo(
    bin_dir: Path, data: bytes, tmp_path: Path, *, name: str = "uploaded-cog.tif"
) -> dict[str, Any]:
    """把上传字节落盘后用真实 ``gdalinfo -json`` 独立验证产物。"""

    path = tmp_path / name
    path.write_bytes(data)
    raw = run_gdal_tool(bin_dir, ["gdalinfo", "-json", str(path)])
    return json.loads(raw.lstrip("\ufeff"))


def _is_float_token(token: str) -> bool:
    try:
        float(token)
    except ValueError:
        return False
    return True


class FakeGdalRunner:
    """假 GDAL runner：记录命令/环境并模拟 ogrinfo、GeoJSON 规范化与 PostGIS 导入。

    不启动任何子进程，也不连接数据库；PostGIS 导入步骤会把目标表登记到
    ``InMemoryRepository.vector_tables/vector_metadata``，以便后续 buffer/元数据读取。
    """

    def __init__(
        self,
        repo: InMemoryRepository,
        *,
        layer_name: str = "cities",
        geometry_type: str = "Point",
        target_metadata: dict[str, VectorTableMetadata] | None = None,
        fail_on: Any = None,
        after_import: Any = None,
    ) -> None:
        self.repo = repo
        self.layer_name = layer_name
        self.geometry_type = geometry_type
        self.target_metadata = dict(target_metadata or {})
        self.fail_on = fail_on
        self.after_import = after_import
        self.calls: list[dict[str, Any]] = []
        self.imported_tables: list[str] = []
        self.geojson_outputs: list[Path] = []
        self.clip_file_at_import: str | None = None

    def run(
        self,
        args: Any,
        *,
        extra_env: Any = None,
        input_text: str | None = None,
        timeout: float | None = None,
        cwd: Any = None,
        check: bool = True,
    ) -> CommandResult:
        """记录命令并按工具类型模拟成功输出；未预期命令直接让测试失败。"""

        del input_text, timeout, check
        command = [str(item) for item in args]
        self.calls.append({"args": command, "extra_env": dict(extra_env or {}), "cwd": cwd})
        if self.fail_on is not None:
            error = self.fail_on(command, len(self.calls) - 1)
            if error is not None:
                raise error
        tool = command[0]
        if tool == "ogrinfo":
            payload = {
                "layers": [
                    {
                        "name": self.layer_name,
                        "featureCount": 3,
                        "fields": [{"name": "name", "type": "String"}],
                        "geometryFields": [
                            {
                                "type": self.geometry_type,
                                "coordinateSystem": {"wkt": 'GEOGCS["WGS 84",ID["EPSG",4326]]'},
                            }
                        ],
                    }
                ]
            }
            return self._result(command, stdout=json.dumps(payload))
        if tool == "ogr2ogr":
            fmt_index = command.index("-f") if "-f" in command else -1
            fmt = command[fmt_index + 1] if 0 <= fmt_index < len(command) - 1 else ""
            if fmt == "GeoJSON":
                output = Path(command[command.index("EPSG:4326") + 1])
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(
                    json.dumps({"type": "FeatureCollection", "features": []}),
                    encoding="utf-8",
                )
                self.geojson_outputs.append(output)
                return self._result(command)
            if fmt == "PostgreSQL":
                self._capture_clip(command)
                target = command[command.index("-nln") + 1]
                self.imported_tables.append(target)
                self.repo.vector_tables.add(target)
                if target in self.target_metadata:
                    self.repo.vector_metadata[target] = self.target_metadata[target]
                if self.after_import is not None:
                    self.after_import()
                return self._result(command)
        raise AssertionError(f"FakeGdalRunner 未预期的命令: {command}")

    def _capture_clip(self, command: list[str]) -> None:
        """在 PostGIS 导入发生时快照 ``-clipsrc`` 掩膜文件内容。"""

        if "-clipsrc" not in command:
            return
        index = command.index("-clipsrc")
        tokens = command[index + 1 : index + 5]
        is_bbox = len(tokens) == 4 and all(_is_float_token(token) for token in tokens)
        if is_bbox:
            return
        clip_path = Path(command[index + 1])
        if clip_path.is_file():
            self.clip_file_at_import = clip_path.read_text(encoding="utf-8")

    @staticmethod
    def _result(command: list[str], *, stdout: str = "") -> CommandResult:
        return CommandResult(
            tool=command[0],
            args=tuple(command),
            returncode=0,
            stdout=stdout,
            stderr="",
            duration_seconds=0.01,
        )


class RealProbeFakeImportRunner:
    """混合 runner：ogrinfo / GeoJSON 规范化走真实 GDAL，PostgreSQL 导入由内存 Repository 模拟。

    用于验证真实 GDAL 能读取下载后的 raw 矢量、探测首图层名并规范化到 EPSG:4326，
    同时避免单元测试依赖真实 PostGIS。
    """

    def __init__(
        self,
        real_runner: GdalRunner,
        repo: InMemoryRepository,
        *,
        target_metadata: dict[str, VectorTableMetadata],
    ) -> None:
        self.real_runner = real_runner
        self.repo = repo
        self.target_metadata = dict(target_metadata)
        self.calls: list[dict[str, Any]] = []

    def run(self, args: Any, **kwargs: Any) -> CommandResult:
        """记录命令；仅拦截 ``ogr2ogr -f PostgreSQL``，其余交给真实 GDAL runner。"""

        command = [str(item) for item in args]
        self.calls.append({"args": command, "extra_env": dict(kwargs.get("extra_env") or {})})
        fmt_index = command.index("-f") if "-f" in command else -1
        fmt = command[fmt_index + 1] if 0 <= fmt_index < len(command) - 1 else ""
        if command[0] == "ogr2ogr" and fmt == "PostgreSQL":
            target = command[command.index("-nln") + 1]
            self.repo.vector_tables.add(target)
            if target in self.target_metadata:
                self.repo.vector_metadata[target] = self.target_metadata[target]
            return CommandResult(
                tool="ogr2ogr",
                args=tuple(command),
                returncode=0,
                stdout="",
                stderr="",
                duration_seconds=0.01,
            )
        return self.real_runner.run(args, **kwargs)


# ----------------------------------------------------------------------
# clip 参数校验：bbox / GeoJSON 掩膜
# ----------------------------------------------------------------------


def test_parse_clip_params_accepts_bbox_and_edges(tmp_path: Path) -> None:
    """合法 bbox（含边界值）解析为 ClipSpec，且 bbox 模式不写 clip.geojson。"""

    scratch = tmp_path / "scratch"
    spec = parse_clip_params({"bbox": [116, 38, 118, 40]}, scratch)
    assert spec.mode == "bbox"
    assert spec.bbox == (116.0, 38.0, 118.0, 40.0)
    assert spec.geojson_path is None
    assert spec.to_meta() == {"mode": "bbox", "bbox": [116.0, 38.0, 118.0, 40.0]}
    assert not (scratch / "clip.geojson").exists()

    edge = parse_clip_params({"bbox": [-180, -90, 180, 90]}, scratch)
    assert edge.bbox == (-180.0, -90.0, 180.0, 90.0)


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"bbox": None},
        {"geojson": None},
        {"bbox": None, "geojson": None},
        {"bbox": [116, 38, 118, 40], "geojson": _square_polygon(116, 38, 118, 40)},
    ],
)
def test_parse_clip_params_rejects_missing_or_both_inputs(
    tmp_path: Path, params: dict[str, Any]
) -> None:
    """bbox 与 geojson 必须二选一：都缺失或同时提供均应报错。"""

    with pytest.raises(HandlerError):
        parse_clip_params(params, tmp_path / "scratch")


@pytest.mark.parametrize(
    "bbox",
    [
        "116,38,118,40",
        "https://evil.example/clip.bbox",
        "raw/clip.json",
        [116, 38, 118],
        [116, 38, 118, 40, 41],
        [116, "38", 118, 40],
        [True, 38, 118, 40],
        [float("nan"), 38, 118, 40],
        [116, 38, float("inf"), 40],
        [116, 38, 118, float("-inf")],
        [-181, 0, 10, 10],
        [0, 0, 181, 10],
        [0, -91, 10, 10],
        [0, 0, 10, 91],
        [10, 0, 10, 10],
        [0, 20, 10, 20],
        [10, 10, 0, 20],
        [0, 20, 10, 10],
        {"minx": 1, "miny": 2, "maxx": 3, "maxy": 4},
        [10**400, 0, 11, 1],
    ],
)
def test_parse_clip_params_rejects_invalid_bbox(tmp_path: Path, bbox: Any) -> None:
    """非法 bbox（字符串/URL/数量错误/非有限/越界/min>=max）必须抛出 HandlerError。"""

    with pytest.raises(HandlerError):
        parse_clip_params({"bbox": bbox}, tmp_path / "scratch")


def test_parse_clip_params_normalises_polygon_and_writes_clip_file(tmp_path: Path) -> None:
    """顶层 Polygon 被规范化为仅含面几何的 FeatureCollection 并写入 clip.geojson。"""

    scratch = tmp_path / "scratch"
    params = {
        "geojson": {
            "type": "Polygon",
            "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::4326"}},
            "coordinates": [
                [[100, 30], [102, 30], [102, 32], [100, 32], [100, 30]],
                [[100.5, 30.5], [101, 30.5], [101, 31], [100.5, 30.5]],
            ],
            "name": "mask",
        }
    }
    spec = parse_clip_params(params, scratch)
    assert spec.mode == "geojson"
    assert spec.geojson_path == scratch / "clip.geojson"
    assert spec.geometry_types == ("Polygon",)
    assert spec.feature_count == 1
    assert spec.clip_bbox == (100.0, 30.0, 102.0, 32.0)

    document = json.loads((scratch / "clip.geojson").read_text(encoding="utf-8"))
    assert document["type"] == "FeatureCollection"
    assert len(document["features"]) == 1
    feature = document["features"][0]
    assert feature["type"] == "Feature"
    assert feature["properties"] == {}
    geometry = feature["geometry"]
    assert geometry["type"] == "Polygon"
    assert len(geometry["coordinates"]) == 2
    assert geometry["coordinates"][0][0] == [100.0, 30.0]
    assert geometry["coordinates"][0][-1] == [100.0, 30.0]
    assert "crs" not in document and "name" not in document
    assert spec.to_meta() == {
        "mode": "geojson",
        "geometryTypes": ["Polygon"],
        "featureCount": 1,
        "bbox": [100.0, 30.0, 102.0, 32.0],
    }


def test_parse_clip_params_accepts_feature_collection_and_multi_polygon_string(
    tmp_path: Path,
) -> None:
    """FeatureCollection（含 MultiPolygon）、Feature 与 JSON 字符串输入均受支持。"""

    scratch = tmp_path / "scratch"
    collection = {
        "type": "FeatureCollection",
        "features": [
            _feature(_square_polygon(100, 30, 101, 31), {"kind": "a"}),
            _feature(
                {
                    "type": "MultiPolygon",
                    "coordinates": [
                        [
                            [
                                [103, 33],
                                [105, 33],
                                [105, 35],
                                [103, 35],
                                [103, 33],
                            ]
                        ],
                        [
                            [
                                [104, 34],
                                [104.2, 34],
                                [104.2, 34.2],
                                [104, 34],
                            ]
                        ],
                    ],
                },
                {"kind": "b"},
            ),
        ],
    }
    spec = parse_clip_params({"geojson": collection}, scratch)
    assert spec.feature_count == 2
    assert spec.geometry_types == ("MultiPolygon", "Polygon")
    assert spec.clip_bbox == (100.0, 30.0, 105.0, 35.0)
    document = json.loads((scratch / "clip.geojson").read_text(encoding="utf-8"))
    assert len(document["features"]) == 2
    assert all(feature["properties"] == {} for feature in document["features"])
    assert document["features"][1]["geometry"]["type"] == "MultiPolygon"

    feature = _feature(_square_polygon(100, 30, 101, 31))
    as_string = json.dumps({"geojson": feature})
    string_params = json.loads(as_string)
    feature_spec = parse_clip_params(string_params, tmp_path / "scratch2")
    assert feature_spec.feature_count == 1
    assert feature_spec.geometry_types == ("Polygon",)
    assert feature_spec.clip_bbox == (100.0, 30.0, 101.0, 31.0)

    # 顶层 MultiPolygon 几何同样直接接受
    multi = {
        "type": "MultiPolygon",
        "coordinates": [_square_polygon(100, 30, 101, 31)["coordinates"]],
    }
    multi_spec = parse_clip_params({"geojson": multi}, tmp_path / "scratch3")
    assert multi_spec.geometry_types == ("MultiPolygon",)


@pytest.mark.parametrize(
    "geojson",
    [
        {"type": "Point", "coordinates": [116, 39]},
        {"type": "LineString", "coordinates": [[116, 39], [117, 40]]},
        {"type": "MultiLineString", "coordinates": [[[116, 39], [117, 40]]]},
        {
            "type": "GeometryCollection",
            "geometries": [_square_polygon(100, 30, 101, 31)],
        },
        {"type": "Feature", "properties": {}, "geometry": None},
        {
            "type": "Feature",
            "properties": {},
            "geometry": {"type": "Point", "coordinates": [116, 39]},
        },
        {
            "type": "Feature",
            "properties": "not-an-object",
            "geometry": _square_polygon(100, 30, 101, 31),
        },
        {"type": "FeatureCollection", "features": []},
        {"type": "FeatureCollection", "features": "nope"},
        {"type": "FeatureCollection", "features": [_square_polygon(100, 30, 101, 31)]},
        {
            "type": "FeatureCollection",
            "features": [
                _feature(_square_polygon(100, 30, 101, 31)),
                _feature({"type": "Point", "coordinates": [116, 39]}),
            ],
        },
        {"type": "Polygon", "coordinates": []},
        {"type": "Polygon", "coordinates": [[[100, 30], [101, 30], [101, 31]]]},
        {"type": "Polygon", "coordinates": [[[100, 30], [101, 30], [101, 31], [100, 31]]]},
        {"type": "Polygon", "coordinates": [[[100, 30], [181, 30], [101, 31], [100, 30]]]},
        {"type": "Polygon", "coordinates": [[[100, 30], [101, -91], [101, 31], [100, 30]]]},
        {"type": "Polygon", "coordinates": [[[100, 30], ["101", 30], [101, 31], [100, 30]]]},
        {"type": "Polygon", "coordinates": [[[100, 30], [101, 30, "z"], [101, 31], [100, 30]]]},
        {"type": "Polygon", "coordinates": [[[100, 30], [float("nan"), 30], [101, 31], [100, 30]]]},
        {"type": "Polygon", "coordinates": [[[100, 30], [101, 30], [float("inf"), 31], [100, 30]]]},
        {
            "type": "Polygon",
            "coordinates": [[[100, 30], [100, 30], [100, 30], [100, 30], [100, 30]]],
            "bad": {"x": 1, "y": 2},
        },
        {"type": "MultiPolygon", "coordinates": []},
        {"type": "MultiPolygon", "coordinates": [[[[100, 30], [101, 30], [100, 30]]]]},
        {"type": "FeatureCollection", "features": None},
        None,
        123,
        ["Polygon"],
        "{not valid json",
        "null",
        "[1, 2, 3]",
        '"Polygon"',
    ],
)
def test_parse_clip_params_rejects_invalid_geojson(tmp_path: Path, geojson: Any) -> None:
    """非法 GeoJSON 结构、几何类型、坐标与 JSON 文本一律抛 HandlerError 且不写掩膜。"""

    scratch = tmp_path / "scratch"
    with pytest.raises(HandlerError):
        parse_clip_params({"geojson": geojson}, scratch)
    assert not (scratch / "clip.geojson").exists()


@pytest.mark.parametrize(
    "geojson",
    [
        "https://evil.example/clip.geojson",
        "http://evil.example/clip.geojson",
        "file:///etc/passwd",
        "/vsicurl/http://evil.example/clip.geojson",
        "vsis3/gis-raw/clip.geojson",
        {"$ref": "https://evil.example/clip.geojson"},
        {
            "type": "Feature",
            "properties": {"url": "https://evil.example/a"},
            "geometry": _square_polygon(100, 30, 101, 31),
        },
        {
            "type": "Feature",
            "properties": {"src": "/vsicurl/http://evil.example/a"},
            "geometry": _square_polygon(100, 30, 101, 31),
        },
        {
            "type": "Feature",
            "properties": {"note": "http://evil.example/a"},
            "geometry": _square_polygon(100, 30, 101, 31),
        },
        {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"href": "clip.geojson"},
                    "geometry": _square_polygon(100, 30, 101, 31),
                }
            ],
        },
    ],
)
def test_parse_clip_params_rejects_urls_and_external_references(
    tmp_path: Path, geojson: Any
) -> None:
    """GeoJSON 中的 URL、GDAL 虚拟路径、外部引用字段一律拒绝。"""

    with pytest.raises(HandlerError, match=r"URL|外部引用|虚拟路径"):
        parse_clip_params({"geojson": geojson}, tmp_path / "scratch")


def test_parse_clip_params_rejects_oversized_and_deeply_nested_geojson(
    tmp_path: Path,
) -> None:
    """GeoJSON 超过 1 MiB 体积上限或嵌套层级过深时必须拒绝。"""

    scratch = tmp_path / "scratch"
    tiny_geometry = _square_polygon(100, 30, 101, 31)
    huge_dict = {
        "type": "Polygon",
        "coordinates": tiny_geometry["coordinates"],
        "pad": "a" * (MAX_CLIP_GEOJSON_BYTES + 16),
    }
    with pytest.raises(HandlerError, match="大小上限"):
        parse_clip_params({"geojson": huge_dict}, scratch)
    huge_string = json.dumps(huge_dict)
    assert len(huge_string.encode("utf-8")) > MAX_CLIP_GEOJSON_BYTES
    with pytest.raises(HandlerError, match="大小上限"):
        parse_clip_params({"geojson": huge_string}, scratch)

    nested: Any = [100, 30]
    for _ in range(40):
        nested = [nested]
    with pytest.raises(HandlerError, match=r"嵌套|结构|坐标"):
        parse_clip_params({"geojson": {"type": "Polygon", "coordinates": nested}}, scratch)
    assert not (scratch / "clip.geojson").exists()


def test_clip_handler_rejects_invalid_params_before_storage_access(tmp_path: Path) -> None:
    """Handler 入口先校验参数：非法参数不得触发任何对象存储或 GDAL 调用。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    runner = FakeGdalRunner(repo)
    bad_params = [
        {},
        {"bbox": [100, 30, 105, 35], "geojson": _square_polygon(100, 30, 105, 35)},
        {"geojson": {"type": "Point", "coordinates": [116.0, 39.0]}},
        {"bbox": "https://evil.example/clip.geojson"},
    ]
    for params in bad_params:
        storage = FakeStorage()
        ctx, _ = _make_ctx(settings, repo, storage, params=params, runner=runner)
        with pytest.raises(HandlerError):
            ClipHandler().run(ctx)
        assert storage.download_requests == []
        assert storage.cog_download_requests == []
    assert runner.calls == []


def test_clip_handler_honors_pre_canceled_event(tmp_path: Path) -> None:
    """任务已取消时在执行任何下载或 GDAL 命令前抛出 TaskCanceledError。"""

    settings = make_settings(tmp_path)
    cancel = threading.Event()
    cancel.set()

    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/source.tif")
    raw = tmp_path / "dummy.tif"
    raw.write_bytes(b"not-used")
    storage = FakeStorage({"raw/source.tif": raw})
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        params={"bbox": [116, 38, 118, 40]},
        cancel_event=cancel,
    )
    with pytest.raises(TaskCanceledError):
        ClipHandler().run(ctx)
    assert storage.download_requests == []

    repo2 = InMemoryRepository()
    repo2.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    repo2.vector_tables.add("gis_data.layer_1")
    runner = FakeGdalRunner(repo2)
    ctx2, _ = _make_ctx(
        settings,
        repo2,
        FakeStorage(),
        params={"bbox": [100, 30, 105, 35]},
        runner=runner,
        cancel_event=cancel,
    )
    with pytest.raises(TaskCanceledError):
        ClipHandler().run(ctx2)
    assert runner.calls == []


# ----------------------------------------------------------------------
# clip 命令构造（纯函数）
# ----------------------------------------------------------------------


def test_clip_command_builders_encode_safe_gdal_arguments(tmp_path: Path) -> None:
    """bbox/GeoJSON 两种模式的 gdalwarp 与 ogr2ogr 导入参数正确且表名受白名单约束。"""

    bbox_spec = parse_clip_params({"bbox": [100, 30, 105, 35]}, tmp_path / "scratch-bbox")
    polygon_spec = parse_clip_params(
        {"geojson": _square_polygon(100, 30, 105, 35)}, tmp_path / "scratch-poly"
    )

    source = tmp_path / "source.tif"
    output = tmp_path / "clipped.tif"
    warp_bbox = build_raster_warp_command(bbox_spec, source=source, output=output)
    assert warp_bbox[0] == "gdalwarp"
    assert warp_bbox[warp_bbox.index("-t_srs") + 1] == "EPSG:4326"
    te_index = warp_bbox.index("-te")
    assert [float(value) for value in warp_bbox[te_index + 1 : te_index + 5]] == [
        100.0,
        30.0,
        105.0,
        35.0,
    ]
    assert "-cutline" not in warp_bbox
    assert warp_bbox[-2:] == [str(source), str(output)]
    assert "-overwrite" in warp_bbox

    warp_polygon = build_raster_warp_command(polygon_spec, source=source, output=output)
    assert warp_polygon[warp_polygon.index("-cutline") + 1] == str(
        tmp_path / "scratch-poly" / "clip.geojson"
    )
    assert "-crop_to_cutline" in warp_polygon
    assert "-dstalpha" in warp_polygon
    assert "-te" not in warp_polygon

    conninfo = "PG:host='127.0.0.1' dbname='unit-test'"
    source_geojson = tmp_path / "source.geojson"
    import_bbox = build_vector_clip_import_command(
        bbox_spec, conninfo=conninfo, dataset_id=7, source_geojson=source_geojson
    )
    assert import_bbox[:3] == ["ogr2ogr", "-f", "PostgreSQL"]
    assert import_bbox[import_bbox.index("-nln") + 1] == "gis_data.layer_7"
    assert import_bbox[import_bbox.index("-t_srs") + 1] == "EPSG:4326"
    # 通用 geometry 列：裁剪可能改变具体几何子类型（如 Polygon -> MultiPolygon）。
    assert import_bbox[import_bbox.index("-nlt") + 1] == "GEOMETRY"
    lco_values = [import_bbox[i + 1] for i, token in enumerate(import_bbox) if token == "-lco"]
    assert lco_values == ["GEOMETRY_NAME=geom", "SPATIAL_INDEX=GIST"]
    assert "-overwrite" in import_bbox
    clip_index = import_bbox.index("-clipsrc")
    assert [float(value) for value in import_bbox[clip_index + 1 : clip_index + 5]] == [
        100.0,
        30.0,
        105.0,
        35.0,
    ]
    assert import_bbox[-2:] == [conninfo, str(source_geojson)]

    import_polygon = build_vector_clip_import_command(
        polygon_spec, conninfo=conninfo, dataset_id=8, source_geojson=source_geojson
    )
    assert import_polygon[import_polygon.index("-nln") + 1] == "gis_data.layer_8"
    assert import_polygon[import_polygon.index("-clipsrc") + 1] == str(
        tmp_path / "scratch-poly" / "clip.geojson"
    )

    export = build_postgis_export_command(
        source_table="gis_data.layer_9", conninfo=conninfo, output=source_geojson
    )
    assert export == [
        "ogr2ogr",
        "-f",
        "GeoJSON",
        "-t_srs",
        "EPSG:4326",
        str(source_geojson),
        conninfo,
        "-sql",
        "SELECT * FROM gis_data.layer_9",
    ]
    for malicious_table in (
        "gis_data.layer_9; DROP TABLE gis_data.layer_9",
        "gis_core.gis_datasets",
        "gis_data.layer_0",
        "gis_data.layer_9 --",
    ):
        with pytest.raises(ValueError, match="表名"):
            build_postgis_export_command(
                source_table=malicious_table, conninfo=conninfo, output=source_geojson
            )


# ----------------------------------------------------------------------
# clip 栅格：真实 GDAL 端到端
# ----------------------------------------------------------------------


def test_clip_raster_bbox_from_raw_geotiff_produces_cog(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    """raw GeoTIFF 经 bbox 裁剪、重投影 4326 并生成 COG 上传 gis-cog。"""

    source = create_geotiff(
        gdal_bin_dir,
        tmp_path / "source.tif",
        width=64,
        height=64,
        bounds=(116.0, 40.0, 118.0, 38.0),
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/source.tif")
    repo.add_job(
        1,
        dataset_id=1,
        job_type="clip",
        queue="heavy",
        params_json={"bbox": [116.5, 38.5, 117.5, 39.5]},
    )
    storage = FakeStorage({"raw/source.tif": source})

    outcome = _run_through_worker(gdal_settings, repo, storage, ClipHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.cog_key == "cog/1.tif"
    assert dataset.artifact_key == "cog/1.tif"
    assert dataset.srid == 4326
    assert dataset.bbox == pytest.approx((116.5, 38.5, 117.5, 39.5), abs=1e-6)
    meta = dataset.meta_json
    assert meta["kind"] == "raster"
    assert meta["clippedFrom"] == "raw"
    assert meta["clip"] == {"mode": "bbox", "bbox": [116.5, 38.5, 117.5, 39.5]}
    assert meta["width"] == 32 and meta["height"] == 32
    assert meta["bandCount"] == 1
    assert storage.download_requests == ["raw/source.tif"]
    assert storage.cog_download_requests == []
    assert list(storage.uploaded) == ["cog/1.tif"]
    assert repo.job_state(1).progress == 100
    assert not (gdal_settings.work_dir / "job_1").exists()

    info = _uploaded_gdalinfo(gdal_bin_dir, storage.uploaded["cog/1.tif"], tmp_path)
    assert info["driverShortName"] == "GTiff"
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"
    assert info["stac"]["proj:epsg"] == 4326
    assert info["size"] == [32, 32]


def test_clip_raster_geojson_polygon_uses_cutline_and_cog(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    """GeoJSON 面掩膜经 ``-cutline -crop_to_cutline -dstalpha`` 裁剪并输出 COG。"""

    source = create_geotiff(
        gdal_bin_dir,
        tmp_path / "source.tif",
        width=64,
        height=64,
        bounds=(116.0, 40.0, 118.0, 38.0),
    )
    polygon = _square_polygon(116.5, 38.5, 117.5, 39.5)
    repo = InMemoryRepository()
    repo.add_dataset(1, category="imagery", raw_key="raw/source.tif")
    repo.add_job(
        1,
        dataset_id=1,
        job_type="clip",
        queue="heavy",
        params_json={"geojson": polygon},
    )
    storage = FakeStorage({"raw/source.tif": source})

    outcome = _run_through_worker(gdal_settings, repo, storage, ClipHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.status == "ready"
    assert dataset.cog_key == "cog/1.tif"
    assert dataset.srid == 4326
    meta = dataset.meta_json
    assert meta["kind"] == "raster"
    assert meta["clippedFrom"] == "raw"
    assert meta["clip"]["mode"] == "geojson"
    assert meta["clip"]["geometryTypes"] == ["Polygon"]
    assert meta["clip"]["featureCount"] == 1
    assert meta["clip"]["bbox"] == pytest.approx([116.5, 38.5, 117.5, 39.5], abs=1e-9)
    # 源为单波段 Byte，-dstalpha 追加 alpha 波段。
    assert meta["bandCount"] >= 2
    minx, miny, maxx, maxy = dataset.bbox
    assert minx >= 116.5 - 1e-6 and miny >= 38.5 - 1e-6
    assert maxx <= 117.5 + 1e-6 and maxy <= 39.5 + 1e-6
    assert maxx > minx and maxy > miny

    info = _uploaded_gdalinfo(
        gdal_bin_dir, storage.uploaded["cog/1.tif"], tmp_path, name="uploaded-geo-cog.tif"
    )
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"
    assert info["stac"]["proj:epsg"] == 4326
    assert info["size"] == [meta["width"], meta["height"]]
    assert storage.cog_download_requests == []


def test_clip_raster_prefers_declared_cog_and_falls_back_to_raw(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    """已声明 artifact_key=cog/{id}.tif 时优先下载 COG；COG 缺失时自动回退 raw。"""

    raw = create_geotiff(
        gdal_bin_dir,
        tmp_path / "raw.tif",
        width=64,
        height=64,
        bounds=(116.0, 40.0, 118.0, 38.0),
    )
    derived = create_geotiff(
        gdal_bin_dir,
        tmp_path / "derived.tif",
        width=64,
        height=64,
        bounds=(116.2, 39.8, 117.8, 38.2),
    )
    bbox = [116.5, 38.5, 117.5, 39.5]

    repo_cog = InMemoryRepository()
    repo_cog.add_dataset(1, data_type="raster", raw_key="raw/source.tif", cog_key="cog/1.tif")
    repo_cog.add_job(
        1,
        dataset_id=1,
        job_type="clip",
        queue="heavy",
        params_json={"bbox": bbox},
    )
    storage_cog = FakeStorage({"raw/source.tif": raw})
    storage_cog.cog_files["cog/1.tif"] = derived
    outcome = _run_through_worker(gdal_settings, repo_cog, storage_cog, ClipHandler())
    assert outcome == JobOutcome.SUCCEEDED
    dataset_cog = repo_cog.dataset_state(1)
    assert dataset_cog.meta_json["clippedFrom"] == "cog"
    assert dataset_cog.cog_key == "cog/1.tif"
    assert dataset_cog.bbox == pytest.approx((116.5, 38.5, 117.5, 39.5), abs=1e-6)
    assert storage_cog.cog_download_requests == ["cog/1.tif"]
    assert storage_cog.download_requests == []

    repo_fallback = InMemoryRepository()
    repo_fallback.add_dataset(1, data_type="raster", raw_key="raw/source.tif", cog_key="cog/1.tif")
    repo_fallback.add_job(
        2,
        dataset_id=1,
        job_type="clip",
        queue="heavy",
        params_json={"bbox": bbox},
    )
    storage_fallback = FakeStorage({"raw/source.tif": raw})  # 故意不提供 cog/1.tif
    outcome = _run_through_worker(
        gdal_settings, repo_fallback, storage_fallback, ClipHandler(), job_id=2
    )
    assert outcome == JobOutcome.SUCCEEDED
    dataset_fallback = repo_fallback.dataset_state(1)
    assert dataset_fallback.meta_json["clippedFrom"] == "raw"
    assert storage_fallback.cog_download_requests == ["cog/1.tif"]
    assert storage_fallback.download_requests == ["raw/source.tif"]


def test_clip_raster_forced_source_modes(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    """source/source_mode 可强制指定 raw 或 cog，忽略默认优先级。"""

    raw = create_geotiff(
        gdal_bin_dir,
        tmp_path / "raw.tif",
        width=64,
        height=64,
        bounds=(116.0, 40.0, 118.0, 38.0),
    )
    derived = create_geotiff(
        gdal_bin_dir,
        tmp_path / "derived.tif",
        width=64,
        height=64,
        bounds=(116.2, 39.8, 117.8, 38.2),
    )
    bbox = [116.5, 38.5, 117.5, 39.5]

    # 强制 raw：即使已有 COG 也不访问 gis-cog
    repo_raw = InMemoryRepository()
    repo_raw.add_dataset(1, data_type="raster", raw_key="raw/source.tif", cog_key="cog/1.tif")
    repo_raw.add_job(
        1,
        dataset_id=1,
        job_type="clip",
        queue="heavy",
        params_json={"bbox": bbox, "source": "raw"},
    )
    storage_raw = FakeStorage({"raw/source.tif": raw})
    storage_raw.cog_files["cog/1.tif"] = derived
    outcome = _run_through_worker(gdal_settings, repo_raw, storage_raw, ClipHandler())
    assert outcome == JobOutcome.SUCCEEDED
    assert repo_raw.dataset_state(1).meta_json["clippedFrom"] == "raw"
    assert storage_raw.download_requests == ["raw/source.tif"]
    assert storage_raw.cog_download_requests == []

    # 强制 cog（source_mode 别名）：未声明 artifact_key 时也按 cog/{id}.tif 读取
    repo_cog = InMemoryRepository()
    repo_cog.add_dataset(1, data_type="raster", raw_key="raw/source.tif")
    repo_cog.add_job(
        2,
        dataset_id=1,
        job_type="clip",
        queue="heavy",
        params_json={"bbox": bbox, "source_mode": "cog"},
    )
    storage_cog = FakeStorage({"raw/source.tif": raw})
    storage_cog.cog_files["cog/1.tif"] = derived
    outcome = _run_through_worker(gdal_settings, repo_cog, storage_cog, ClipHandler(), job_id=2)
    assert outcome == JobOutcome.SUCCEEDED
    assert repo_cog.dataset_state(1).meta_json["clippedFrom"] == "cog"
    assert storage_cog.cog_download_requests == ["cog/1.tif"]
    assert storage_cog.download_requests == []


def test_clip_raster_source_errors(tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path) -> None:
    """强制 cog 缺失不回退 raw；非法 source 参数与全部来源失败都应明确报错。"""

    raw = create_geotiff(
        gdal_bin_dir,
        tmp_path / "raw.tif",
        width=32,
        height=32,
        bounds=(116.0, 40.0, 118.0, 38.0),
    )
    params_bbox = {"bbox": [116.5, 38.5, 117.5, 39.5]}

    # 强制 cog 但 gis-cog 无对象：不回退 raw
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="raster", raw_key="raw/source.tif")
    storage = FakeStorage({"raw/source.tif": raw})
    ctx, _ = _make_ctx(
        gdal_settings,
        repo,
        storage,
        params={**params_bbox, "source": "cog"},
    )
    with pytest.raises(HandlerError, match=r"gis-cog|下载栅格源失败"):
        ClipHandler().run(ctx)
    assert storage.cog_download_requests == ["cog/1.tif"]
    assert storage.download_requests == []

    # 非法 source 值 / source 与 source_mode 冲突：不得触发下载
    for bad_source in (
        {**params_bbox, "source": "s3"},
        {**params_bbox, "source": "auto"},
        {**params_bbox, "source": 1},
        {**params_bbox, "source": "raw", "source_mode": "cog"},
    ):
        repo_bad = InMemoryRepository()
        repo_bad.add_dataset(1, data_type="raster", raw_key="raw/source.tif")
        storage_bad = FakeStorage({"raw/source.tif": raw})
        ctx_bad, _ = _make_ctx(gdal_settings, repo_bad, storage_bad, params=bad_source)
        with pytest.raises(HandlerError):
            ClipHandler().run(ctx_bad)
        assert storage_bad.download_requests == []
        assert storage_bad.cog_download_requests == []

    # 声明了 COG 但 COG 与 raw 均不可用：错误信息同时包含两个来源
    repo_empty = InMemoryRepository()
    repo_empty.add_dataset(1, data_type="raster", raw_key="raw/source.tif", cog_key="cog/1.tif")
    ctx_empty, _ = _make_ctx(
        gdal_settings,
        repo_empty,
        FakeStorage(),
        params=params_bbox,
    )
    with pytest.raises(HandlerError, match=r"cog.*raw|raw.*cog") as excinfo:
        ClipHandler().run(ctx_empty)
    assert "cog/1.tif" in str(excinfo.value)


def test_clip_raster_terrain_dataset_outputs_cog(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    """terrain 数据集裁剪同样输出 COG 到 gis-cog，artifact_key 回写为 cog/{id}.tif。"""

    dem = create_geotiff(
        gdal_bin_dir,
        tmp_path / "dem.tif",
        width=32,
        height=32,
        bounds=(116.0, 40.0, 118.0, 38.0),
    )
    repo = InMemoryRepository()
    repo.add_dataset(3, category="terrain", raw_key="raw/dem.tif")
    repo.add_job(
        1,
        dataset_id=3,
        job_type="clip",
        queue="heavy",
        params_json={"bbox": [116.5, 38.5, 117.5, 39.5]},
    )
    storage = FakeStorage({"raw/dem.tif": dem})

    outcome = _run_through_worker(
        gdal_settings, repo, storage, ClipHandler(), job_id=1, dataset_id=3
    )

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(3)
    assert dataset.status == "ready"
    assert dataset.cog_key == "cog/3.tif"
    assert dataset.bbox == pytest.approx((116.5, 38.5, 117.5, 39.5), abs=1e-6)
    assert dataset.meta_json["clippedFrom"] == "raw"
    assert dataset.meta_json["clip"]["mode"] == "bbox"
    assert "cog/3.tif" in storage.uploaded
    assert "cog/1.tif" not in storage.uploaded


def test_clip_raster_reprojects_3857_source_to_4326_bbox(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    """EPSG:3857 源栅格经 bbox 裁剪并重投影为 4326 COG，范围与 WGS84 bbox 对齐。"""

    source_4326 = create_geotiff(
        gdal_bin_dir,
        tmp_path / "source4326.tif",
        width=64,
        height=64,
        bounds=(116.0, 40.0, 118.0, 38.0),
    )
    source_3857 = tmp_path / "source3857.tif"
    run_gdal_tool(
        gdal_bin_dir,
        ["gdalwarp", "-overwrite", "-t_srs", "EPSG:3857", str(source_4326), str(source_3857)],
    )
    repo = InMemoryRepository()
    repo.add_dataset(1, category="imagery", raw_key="raw/source3857.tif")
    repo.add_job(
        1,
        dataset_id=1,
        job_type="clip",
        queue="heavy",
        params_json={"bbox": [116.5, 38.5, 117.5, 39.5]},
    )
    storage = FakeStorage({"raw/source3857.tif": source_3857})

    outcome = _run_through_worker(gdal_settings, repo, storage, ClipHandler())

    assert outcome == JobOutcome.SUCCEEDED
    dataset = repo.dataset_state(1)
    assert dataset.srid == 4326
    assert dataset.cog_key == "cog/1.tif"
    assert dataset.bbox == pytest.approx((116.5, 38.5, 117.5, 39.5), abs=1e-5)
    assert dataset.meta_json["clippedFrom"] == "raw"
    assert dataset.meta_json["clip"] == {"mode": "bbox", "bbox": [116.5, 38.5, 117.5, 39.5]}
    info = _uploaded_gdalinfo(
        gdal_bin_dir, storage.uploaded["cog/1.tif"], tmp_path, name="uploaded-3857-cog.tif"
    )
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"
    assert info["stac"]["proj:epsg"] == 4326


@pytest.mark.parametrize(
    ("category", "data_type"),
    [("model_3d", "model_3d"), ("mystery", "mystery")],
)
def test_clip_rejects_unsupported_dataset_categories(
    tmp_path: Path, category: str, data_type: str
) -> None:
    """model_3d 与未知类别在访问存储/启动 GDAL 前直接报错。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type=data_type, category=category, raw_key="raw/model.bin")
    storage = FakeStorage()
    runner = FakeGdalRunner(repo)
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        params={"bbox": [116, 38, 118, 40]},
        runner=runner,
    )
    with pytest.raises(HandlerError):
        ClipHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.cog_download_requests == []
    assert runner.calls == []


# ----------------------------------------------------------------------
# clip 矢量：假 GDAL runner + 内存 Repository
# ----------------------------------------------------------------------


def test_clip_vector_bbox_from_raw_builds_clipped_table(tmp_path: Path) -> None:
    """无 PostGIS 表时从 raw 下载并规范化，再以 ``-clipsrc xmin ymin xmax ymax`` 导入目标表。"""

    settings = make_settings(tmp_path)
    raw = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    target = spatial_table_name(1)
    target_meta = _business_metadata(feature_count=2, bbox=(100.0, 30.0, 105.0, 35.0))
    runner = FakeGdalRunner(
        repo,
        layer_name="cities",
        geometry_type="Point",
        target_metadata={target: target_meta},
    )
    storage = FakeStorage({"raw/cities.geojson": raw})
    ctx, progress = _make_ctx(
        settings,
        repo,
        storage,
        params={"bbox": [100, 30, 105, 35]},
        runner=runner,
    )

    update = ClipHandler().run(ctx)

    assert storage.download_requests == ["raw/cities.geojson"]
    assert storage.cog_download_requests == []
    assert len(runner.calls) == 3

    ogrinfo_cmd = runner.calls[0]["args"]
    assert ogrinfo_cmd[:2] == ["ogrinfo", "-json"]
    assert "-so" in ogrinfo_cmd and "-al" in ogrinfo_cmd
    assert ogrinfo_cmd[-1] == str(ctx.input_dir / "source.geojson")
    assert runner.calls[0]["extra_env"] == {}

    normalize_cmd = runner.calls[1]["args"]
    assert normalize_cmd[:6] == [
        "ogr2ogr",
        "-f",
        "GeoJSON",
        "-t_srs",
        "EPSG:4326",
        str(ctx.scratch_dir / "source.geojson"),
    ]
    assert normalize_cmd[-2:] == [str(ctx.input_dir / "source.geojson"), "cities"]
    assert runner.calls[1]["extra_env"] == {}

    import_cmd = runner.calls[2]["args"]
    assert import_cmd[:3] == ["ogr2ogr", "-f", "PostgreSQL"]
    assert import_cmd[import_cmd.index("-t_srs") + 1] == "EPSG:4326"
    assert import_cmd[import_cmd.index("-nln") + 1] == "gis_data.layer_1"
    lco_values = [import_cmd[i + 1] for i, token in enumerate(import_cmd) if token == "-lco"]
    assert lco_values == ["GEOMETRY_NAME=geom", "SPATIAL_INDEX=GIST"]
    assert "-overwrite" in import_cmd
    clip_index = import_cmd.index("-clipsrc")
    assert [float(v) for v in import_cmd[clip_index + 1 : clip_index + 5]] == [
        100.0,
        30.0,
        105.0,
        35.0,
    ]
    assert import_cmd[-2] == ctx.postgres_ogr_conninfo()
    assert import_cmd[-1] == str(ctx.scratch_dir / "source.geojson")
    assert "unit-secret" not in " ".join(import_cmd)
    assert "password" not in " ".join(import_cmd).lower()
    assert runner.calls[2]["extra_env"] == {"PGPASSWORD": "unit-secret"}
    # bbox 模式不生成 clip.geojson 掩膜
    assert not (ctx.scratch_dir / "clip.geojson").exists()

    assert update.status == "ready"
    assert update.table_name == target
    assert update.srid == 4326
    assert update.bbox == target_meta.bbox
    assert update.cog_key is None and update.artifact_key is None
    meta = update.meta_json
    assert meta["kind"] == "vector"
    assert meta["featureCount"] == 2
    assert meta["fields"] == [
        {"name": "name", "type": "text", "nullable": True},
        {"name": "pop", "type": "integer", "nullable": True},
    ]
    assert meta["geometryType"] == "Point"
    assert meta["clip"] == {"mode": "bbox", "bbox": [100.0, 30.0, 105.0, 35.0]}
    assert meta["clipSource"] == "raw"
    assert progress and max(progress) >= 90
    assert progress == sorted(progress)


def test_clip_vector_real_gdal_normalises_3857_raw_to_4326(
    tmp_path: Path, gdal_settings: Any
) -> None:
    """真实 GDAL 读取 raw 3857 GeoJSON、探测首图层并规范化为 4326 GeoJSON 后交给裁剪导入。"""

    raw = write_geojson(tmp_path / "cities3857.geojson", SAMPLE_GEOJSON_3857)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities3857.geojson")
    target = spatial_table_name(1)
    target_meta = _business_metadata(feature_count=2, bbox=(100.0, 30.0, 105.0, 35.0))
    real_runner = GdalRunner(settings=gdal_settings)
    runner = RealProbeFakeImportRunner(real_runner, repo, target_metadata={target: target_meta})
    storage = FakeStorage({"raw/cities3857.geojson": raw})
    ctx, _ = _make_ctx(
        gdal_settings,
        repo,
        storage,
        params={"bbox": [99, 29, 106, 36]},
        runner=runner,
    )

    update = ClipHandler().run(ctx)

    assert [call["args"][0] for call in runner.calls] == ["ogrinfo", "ogr2ogr", "ogr2ogr"]
    normalize_cmd = runner.calls[1]["args"]
    assert normalize_cmd[:6] == [
        "ogr2ogr",
        "-f",
        "GeoJSON",
        "-t_srs",
        "EPSG:4326",
        str(ctx.scratch_dir / "source.geojson"),
    ]
    assert normalize_cmd[-2:] == [str(ctx.input_dir / "source.geojson"), "cities"]

    normalized = json.loads((ctx.scratch_dir / "source.geojson").read_text(encoding="utf-8"))
    coords = [feature["geometry"]["coordinates"] for feature in normalized["features"]]
    assert coords[0] == pytest.approx([100.0, 30.0], abs=1e-3)
    assert coords[1] == pytest.approx([105.0, 35.0], abs=1e-3)

    import_cmd = runner.calls[2]["args"]
    clip_index = import_cmd.index("-clipsrc")
    assert [float(v) for v in import_cmd[clip_index + 1 : clip_index + 5]] == [
        99.0,
        29.0,
        106.0,
        36.0,
    ]
    assert import_cmd[import_cmd.index("-nln") + 1] == target
    assert "unit-secret" not in " ".join(import_cmd)
    assert runner.calls[2]["extra_env"] == {"PGPASSWORD": "unit-secret"}
    assert update.table_name == target
    assert update.meta_json["geometryType"] == "Point"
    assert update.meta_json["clipSource"] == "raw"


def test_clip_vector_geojson_from_postgis_source_with_source_dataset_id(
    tmp_path: Path,
) -> None:
    """指定 sourceDatasetId 时从该白名单 PostGIS 表导出，再用 clip.geojson 裁剪写入目标表。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(3, data_type="vector", raw_key="raw/ignored.geojson")
    repo.vector_tables.add("gis_data.layer_7")
    target = spatial_table_name(3)
    target_meta = _business_metadata(feature_count=1, bbox=(100.0, 30.0, 102.0, 32.0))
    runner = FakeGdalRunner(repo, layer_name="layer_7", target_metadata={target: target_meta})
    storage = FakeStorage()  # 不提供任何 raw：PostGIS 源路径不应下载 raw
    ctx, progress = _make_ctx(
        settings,
        repo,
        storage,
        dataset_id=3,
        params={
            "geojson": _square_polygon(100, 30, 102, 32),
            "sourceDatasetId": 7,
        },
        runner=runner,
    )

    update = ClipHandler().run(ctx)

    assert storage.download_requests == []
    assert len(runner.calls) == 2

    export_cmd = runner.calls[0]["args"]
    assert export_cmd == [
        "ogr2ogr",
        "-f",
        "GeoJSON",
        "-t_srs",
        "EPSG:4326",
        str(ctx.scratch_dir / "source.geojson"),
        ctx.postgres_ogr_conninfo(),
        "-sql",
        "SELECT * FROM gis_data.layer_7",
    ]
    assert "unit-secret" not in " ".join(export_cmd)
    assert runner.calls[0]["extra_env"] == {"PGPASSWORD": "unit-secret"}

    clip_path = ctx.scratch_dir / "clip.geojson"
    assert clip_path.is_file()
    clip_text = clip_path.read_text(encoding="utf-8")
    clip_document = json.loads(clip_text)
    assert clip_document["type"] == "FeatureCollection"
    assert len(clip_document["features"]) == 1
    assert clip_document["features"][0]["properties"] == {}
    assert clip_document["features"][0]["geometry"]["type"] == "Polygon"

    import_cmd = runner.calls[1]["args"]
    assert import_cmd[:3] == ["ogr2ogr", "-f", "PostgreSQL"]
    assert import_cmd[import_cmd.index("-nln") + 1] == "gis_data.layer_3"
    assert import_cmd[import_cmd.index("-t_srs") + 1] == "EPSG:4326"
    assert import_cmd[import_cmd.index("-clipsrc") + 1] == str(clip_path)
    assert import_cmd[-2] == ctx.postgres_ogr_conninfo()
    assert import_cmd[-1] == str(ctx.scratch_dir / "source.geojson")
    assert "unit-secret" not in " ".join(import_cmd)
    assert runner.calls[1]["extra_env"] == {"PGPASSWORD": "unit-secret"}
    # 导入时 clip.geojson 已完整落盘且内容与最终一致
    assert runner.clip_file_at_import == clip_text
    assert runner.imported_tables == [target]
    assert repo.vector_tables == {"gis_data.layer_7", target}

    assert update.status == "ready"
    assert update.table_name == target
    assert update.srid == 4326
    assert update.bbox == target_meta.bbox
    assert update.cog_key is None and update.artifact_key is None
    meta = update.meta_json
    assert meta["kind"] == "vector"
    assert meta["featureCount"] == 1
    assert [field["name"] for field in meta["fields"]] == ["name", "pop"]
    assert meta["clip"]["mode"] == "geojson"
    assert meta["clip"]["geometryTypes"] == ["Polygon"]
    assert meta["clip"]["featureCount"] == 1
    assert meta["clip"]["bbox"] == pytest.approx([100.0, 30.0, 102.0, 32.0])
    assert meta["clipSource"] == "postgis"
    assert "geometryType" not in meta
    assert progress and max(progress) >= 90


def test_clip_vector_uses_own_existing_table_and_snake_case_alias(tmp_path: Path) -> None:
    """未指定源 ID 时默认导出 ``gis_data.layer_{当前 dataset_id}``；兼容 source_dataset_id 别名。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(4, data_type="vector", raw_key="raw/ignored.geojson")
    target = spatial_table_name(4)
    repo.vector_tables.add(target)
    target_meta = _business_metadata(feature_count=1, bbox=(100.0, 30.0, 101.0, 31.0))
    runner = FakeGdalRunner(repo, target_metadata={target: target_meta})
    storage = FakeStorage()  # 表已存在时不得下载 raw
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        dataset_id=4,
        params={"bbox": [100, 30, 105, 35], "source_dataset_id": 4},
        runner=runner,
    )

    update = ClipHandler().run(ctx)

    assert storage.download_requests == []
    assert len(runner.calls) == 2
    assert runner.calls[0]["args"][-1] == "SELECT * FROM gis_data.layer_4"
    assert runner.calls[0]["args"][runner.calls[0]["args"].index("-t_srs") + 1] == "EPSG:4326"
    assert runner.calls[1]["args"][runner.calls[1]["args"].index("-nln") + 1] == "gis_data.layer_4"
    assert update.table_name == target
    assert update.meta_json["clipSource"] == "postgis"
    assert update.meta_json["clip"]["mode"] == "bbox"


def test_clip_vector_source_dataset_id_validation_blocks_user_sql(tmp_path: Path) -> None:
    """sourceDatasetId 只接受正整数；任何注入字符串在构造 SQL 前即被拒绝。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    raw = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)
    runner = FakeGdalRunner(repo)
    bad_values: list[Any] = [
        "7; DROP TABLE gis_data.layer_7",
        "7",
        0,
        -3,
        True,
        1.5,
        "",
        [7],
        {"id": 7},
        "SELECT * FROM gis_data.layer_7",
    ]
    for bad_value in bad_values:
        storage = FakeStorage({"raw/cities.geojson": raw})
        ctx, _ = _make_ctx(
            settings,
            repo,
            storage,
            params={"bbox": [100, 30, 105, 35], "sourceDatasetId": bad_value},
            runner=runner,
        )
        with pytest.raises(HandlerError, match="sourceDatasetId"):
            ClipHandler().run(ctx)
        assert storage.download_requests == []
    assert runner.calls == []

    # 两个别名同时出现且不一致时拒绝
    storage_conflict = FakeStorage({"raw/cities.geojson": raw})
    ctx_conflict, _ = _make_ctx(
        settings,
        repo,
        storage_conflict,
        params={"bbox": [100, 30, 105, 35], "sourceDatasetId": 7, "source_dataset_id": 8},
        runner=runner,
    )
    with pytest.raises(HandlerError, match="不一致"):
        ClipHandler().run(ctx_conflict)
    assert runner.calls == []
    assert storage_conflict.download_requests == []


def test_clip_vector_missing_explicit_source_table_fails_without_raw_fallback(
    tmp_path: Path,
) -> None:
    """显式指定 sourceDatasetId 但表不存在时直接报错，不回退到当前数据集的 raw。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    raw = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)
    storage = FakeStorage({"raw/cities.geojson": raw})
    runner = FakeGdalRunner(repo)
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        params={"bbox": [100, 30, 105, 35], "sourceDatasetId": 7},
        runner=runner,
    )
    with pytest.raises(HandlerError, match=r"gis_data\.layer_7.*不存在|不存在.*gis_data\.layer_7"):
        ClipHandler().run(ctx)
    assert storage.download_requests == []
    assert runner.calls == []


def test_clip_vector_raw_fallback_requires_available_raw(tmp_path: Path) -> None:
    """无表且 raw 对象缺失或 raw_key 为空时报错，不启动 ogrinfo。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/missing.geojson")
    storage = FakeStorage()
    runner = FakeGdalRunner(repo)
    ctx, _ = _make_ctx(settings, repo, storage, params={"bbox": [100, 30, 105, 35]}, runner=runner)
    with pytest.raises(HandlerError):
        ClipHandler().run(ctx)
    assert storage.download_requests == ["raw/missing.geojson"]
    assert runner.calls == []

    repo2 = InMemoryRepository()
    repo2.add_dataset(1, data_type="vector", raw_key="raw/missing.geojson")
    repo2.datasets[1].raw_key = None  # type: ignore[assignment]
    runner2 = FakeGdalRunner(repo2)
    ctx2, _ = _make_ctx(
        settings, repo2, FakeStorage(), params={"bbox": [100, 30, 105, 35]}, runner=runner2
    )
    with pytest.raises(HandlerError, match="raw_key"):
        ClipHandler().run(ctx2)
    assert runner2.calls == []


def test_clip_vector_rejects_option_like_layer_name(tmp_path: Path) -> None:
    """raw 回退路径中首图层名以 '-' 开头时拒绝作为 ogr2ogr 参数传递。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    raw = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)
    storage = FakeStorage({"raw/cities.geojson": raw})
    runner = FakeGdalRunner(repo, layer_name="-evil")
    ctx, _ = _make_ctx(settings, repo, storage, params={"bbox": [100, 30, 105, 35]}, runner=runner)
    with pytest.raises(HandlerError, match="图层名"):
        ClipHandler().run(ctx)
    assert len(runner.calls) == 1
    assert runner.calls[0]["args"][0] == "ogrinfo"
    assert repo.vector_tables == set()


def test_clip_vector_postgis_import_failure_propagates(tmp_path: Path) -> None:
    """PostGIS 导入子进程失败时抛出 HandlerError，且不会伪造成功回写。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/ignored.geojson")
    repo.vector_tables.add("gis_data.layer_1")

    def fail_import(command: list[str], index: int) -> Exception | None:
        del index
        fmt_index = command.index("-f") if "-f" in command else -1
        if fmt_index >= 0 and command[fmt_index + 1] == "PostgreSQL":
            return GdalCommandError(
                tool="ogr2ogr", returncode=1, stderr="ERROR: permission denied for table"
            )
        return None

    runner = FakeGdalRunner(
        repo,
        fail_on=fail_import,
        target_metadata={"gis_data.layer_1": _business_metadata()},
    )
    ctx, _ = _make_ctx(
        settings, repo, FakeStorage(), params={"bbox": [100, 30, 105, 35]}, runner=runner
    )
    with pytest.raises(HandlerError, match="ogr2ogr"):
        ClipHandler().run(ctx)
    assert len(runner.calls) == 2
    # 导入失败时不会写入/覆盖元数据表记录
    assert repo.vector_metadata == {}


# ----------------------------------------------------------------------
# buffer 参数校验
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"distanceMeters": 500}, (500.0, DEFAULT_BUFFER_SEGMENTS)),
        ({"distance_meters": 1000.5, "segments": 16}, (1000.5, 16)),
        ({"distance": 200, "unit": "meters"}, (200.0, 8)),
        ({"distance": 200, "unit": "meter"}, (200.0, 8)),
        ({"distance": 200, "unit": "M"}, (200.0, 8)),
        ({"distance": 200, "unit": "米"}, (200.0, 8)),
        ({"distance": 200}, (200.0, 8)),
        ({"distanceMeters": 100000, "segments": 1}, (100000.0, 1)),
        ({"distanceMeters": 0.5, "segments": 64}, (0.5, 64)),
        ({"distanceMeters": 500, "distance_meters": 500}, (500.0, 8)),
        ({"distanceMeters": 500, "unit": "meters", "segments": None}, (500.0, 8)),
    ],
)
def test_parse_buffer_params_accepts_aliases_units_and_boundaries(
    params: dict[str, Any], expected: tuple[float, int]
) -> None:
    """距离别名（camel/snake/distance+unit）与 segments 边界值均被正确解析。"""

    assert parse_buffer_params(params) == expected
    assert DEFAULT_BUFFER_SEGMENTS == 8
    assert MAX_BUFFER_DISTANCE_METERS == 100000.0


@pytest.mark.parametrize(
    "params",
    [
        None,
        [],
        "distance=100",
        {},
        {"unit": "meters"},
        {"distance": 100, "unit": "kilometers"},
        {"distance": 100, "unit": "km"},
        {"distance": 100, "unit": "feet"},
        {"distance": 100, "unit": "degrees"},
        {"distance": 100, "unit": ""},
        {"distance": 100, "unit": 3},
        {"distance": 100, "unit": ["meters"]},
        {"distanceMeters": 100, "unit": "kilometers"},
        {"distanceMeters": 0},
        {"distance_meters": -5},
        {"distanceMeters": -0.1},
        {"distanceMeters": 100000.001},
        {"distanceMeters": 100001},
        {"distanceMeters": float("nan")},
        {"distanceMeters": float("inf")},
        {"distance_meters": float("-inf")},
        {"distanceMeters": "100"},
        {"distanceMeters": True},
        {"distanceMeters": None, "distance": None},
        {"distance": "abc", "unit": "meters"},
        {"distance": True, "unit": "meters"},
        {"distanceMeters": 500, "distance_meters": 600},
        {"distanceMeters": 500, "distance": 500, "unit": "meters"},
        {"distance": 500, "distance_meters": 500},
        {"distanceMeters": 100, "segments": 0},
        {"distanceMeters": 100, "segments": 65},
        {"distanceMeters": 100, "segments": -1},
        {"distanceMeters": 100, "segments": 1.5},
        {"distanceMeters": 100, "segments": "8"},
        {"distanceMeters": 100, "segments": True},
        {"distanceMeters": 100, "segments": [8]},
    ],
)
def test_parse_buffer_params_rejects_invalid_values(params: Any) -> None:
    """非数值/非正/超上限距离、未知单位与非法 segments 一律抛 HandlerError。"""

    with pytest.raises(HandlerError):
        parse_buffer_params(params)


def test_buffer_invalid_params_rejected_before_repository_access(tmp_path: Path) -> None:
    """Handler 入口先校验 buffer 参数：非法参数不得触碰 Repository 或启动 GDAL。"""

    settings = make_settings(tmp_path)
    target = spatial_table_name(1)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    repo.vector_tables.add(target)
    repo.vector_metadata[target] = _business_metadata()
    runner = FakeGdalRunner(repo)
    for params in (
        {},
        {"distanceMeters": 0},
        {"distance": 10, "unit": "km"},
        {"distanceMeters": 10, "segments": 65},
        {"distanceMeters": 10, "segments": "8"},
    ):
        ctx, _ = _make_ctx(
            settings, repo, FakeStorage(), job_type="buffer", params=params, runner=runner
        )
        with pytest.raises(HandlerError):
            BufferHandler().run(ctx)
    assert repo.buffer_calls == []
    assert runner.calls == []


def test_build_buffer_import_command_reuses_ingest_flags_with_generic_geometry() -> None:
    """buffer 建表命令与 ingest_vector 一致，仅额外强制 ``-nlt GEOMETRY`` 以容纳类型变化。"""

    conninfo = "PG:host='127.0.0.1' dbname='unit-test'"
    source = Path("cities.geojson")
    command = build_buffer_import_command(
        conninfo=conninfo, dataset_id=5, source=source, layer_name="cities"
    )
    base = build_ogr2ogr_command(
        conninfo=conninfo, dataset_id=5, source=source, layer_name="cities"
    )
    assert command == [*base[:5], "-nlt", "GEOMETRY", *base[5:]]
    assert command[command.index("-nlt") + 1] == "GEOMETRY"
    assert command[command.index("-nln") + 1] == "gis_data.layer_5"
    assert command[command.index("-f") + 1] == "PostgreSQL"
    assert command[-3:] == [conninfo, str(source), "cities"]
    lco_values = [command[i + 1] for i, token in enumerate(command) if token == "-lco"]
    assert lco_values == ["GEOMETRY_NAME=geom", "SPATIAL_INDEX=GIST"]


# ----------------------------------------------------------------------
# buffer 执行路径
# ----------------------------------------------------------------------


def test_buffer_existing_table_calls_repository_and_updates_dataset(
    tmp_path: Path, gdal_settings: Any
) -> None:
    """目标表已存在时直接调用 Repository.buffer_vector_table 并回写元数据（不下载 raw）。"""

    target = spatial_table_name(2)
    metadata = _business_metadata(feature_count=3, bbox=(99.0, 29.0, 106.0, 36.0))
    repo = InMemoryRepository()
    repo.add_dataset(2, data_type="vector", raw_key="raw/cities.geojson")
    repo.vector_tables.add(target)
    repo.vector_metadata[target] = metadata
    repo.add_job(
        2,
        dataset_id=2,
        job_type="buffer",
        queue="heavy",
        params_json={"distance": 500, "unit": "meters", "segments": 12},
    )
    storage = FakeStorage()  # 表已存在时不应再下载 raw

    outcome = _run_through_worker(
        gdal_settings, repo, storage, BufferHandler(), job_id=2, dataset_id=2
    )

    assert outcome == JobOutcome.SUCCEEDED
    assert repo.buffer_calls == [(target, 500.0, 12)]
    assert storage.download_requests == []
    assert storage.uploaded == {}
    dataset = repo.dataset_state(2)
    assert dataset.status == "ready"
    assert dataset.table_name == target
    assert dataset.srid == 4326
    assert dataset.bbox == (99.0, 29.0, 106.0, 36.0)
    assert dataset.cog_key is None and dataset.artifact_key is None
    assert dataset.meta_json == {
        "kind": "vector",
        "featureCount": 3,
        "fields": [
            {"name": "name", "type": "text", "nullable": True},
            {"name": "pop", "type": "integer", "nullable": True},
        ],
        "buffer": {"distanceMeters": 500.0, "segments": 12},
    }
    assert repo.job_state(2).progress == 100
    assert not (gdal_settings.work_dir / "job_2").exists()


def test_buffer_absent_table_imports_raw_then_buffers(tmp_path: Path) -> None:
    """目标表不存在时复用 ingest_vector 的 ogr2ogr 命令从 raw 建表，再执行 buffer。"""

    settings = make_settings(tmp_path)
    raw = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)
    repo = InMemoryRepository()
    repo.add_dataset(4, data_type="vector", raw_key="raw/cities.geojson")
    target = spatial_table_name(4)
    metadata = _business_metadata(feature_count=3, bbox=(99.5, 29.5, 105.5, 35.5))
    runner = FakeGdalRunner(
        repo,
        layer_name="cities",
        geometry_type="Point",
        target_metadata={target: metadata},
    )
    storage = FakeStorage({"raw/cities.geojson": raw})
    ctx, progress = _make_ctx(
        settings,
        repo,
        storage,
        dataset_id=4,
        job_type="buffer",
        params={"distance": 250, "unit": "meters", "segments": 6},
        runner=runner,
    )

    update = BufferHandler().run(ctx)

    assert repo.vector_tables == {target}
    assert storage.download_requests == ["raw/cities.geojson"]
    assert len(runner.calls) == 2

    ogrinfo_cmd = runner.calls[0]["args"]
    assert ogrinfo_cmd[0] == "ogrinfo"
    assert ogrinfo_cmd[-1] == str(ctx.input_dir / "source.geojson")
    assert runner.calls[0]["extra_env"] == {}

    import_cmd = runner.calls[1]["args"]
    expected = build_buffer_import_command(
        conninfo=ctx.postgres_ogr_conninfo(),
        dataset_id=4,
        source=ctx.input_dir / "source.geojson",
        layer_name="cities",
    )
    assert import_cmd == expected
    assert import_cmd[import_cmd.index("-nlt") + 1] == "GEOMETRY"
    assert import_cmd[import_cmd.index("-nln") + 1] == target
    assert "-overwrite" in import_cmd
    assert "unit-secret" not in " ".join(import_cmd)
    assert runner.calls[1]["extra_env"] == {"PGPASSWORD": "unit-secret"}

    # 导入完成后才执行 buffer
    assert runner.imported_tables == [target]
    assert repo.buffer_calls == [(target, 250.0, 6)]

    assert update.status == "ready"
    assert update.table_name == target
    assert update.srid == 4326
    assert update.bbox == metadata.bbox
    assert update.cog_key is None and update.artifact_key is None
    meta = update.meta_json
    assert meta["kind"] == "vector"
    assert meta["featureCount"] == 3
    assert [field["name"] for field in meta["fields"]] == ["name", "pop"]
    assert meta["buffer"] == {"distanceMeters": 250.0, "segments": 6}
    assert progress and max(progress) >= 90
    assert progress == sorted(progress)


def test_buffer_real_gdal_probes_raw_then_imports_and_buffers(
    tmp_path: Path, gdal_settings: Any
) -> None:
    """真实 ``ogrinfo`` 探测 raw 首图层名，随后以与 ingest_vector 一致的参数导入并 buffer。"""

    raw = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    target = spatial_table_name(1)
    metadata = _business_metadata(feature_count=2, bbox=(99.0, 29.0, 106.0, 36.0))
    real_runner = GdalRunner(settings=gdal_settings)
    runner = RealProbeFakeImportRunner(real_runner, repo, target_metadata={target: metadata})
    storage = FakeStorage({"raw/cities.geojson": raw})
    ctx, _ = _make_ctx(
        gdal_settings,
        repo,
        storage,
        job_type="buffer",
        params={"distanceMeters": 500, "segments": 8},
        runner=runner,
    )

    update = BufferHandler().run(ctx)

    assert [call["args"][0] for call in runner.calls] == ["ogrinfo", "ogr2ogr"]
    assert runner.calls[0]["args"][:2] == ["ogrinfo", "-json"]
    assert runner.calls[0]["args"][-1] == str(ctx.input_dir / "source.geojson")
    import_cmd = runner.calls[1]["args"]
    expected = build_buffer_import_command(
        conninfo=ctx.postgres_ogr_conninfo(),
        dataset_id=1,
        source=ctx.input_dir / "source.geojson",
        layer_name="cities",
    )
    assert import_cmd == expected
    assert import_cmd[import_cmd.index("-nlt") + 1] == "GEOMETRY"
    assert import_cmd[import_cmd.index("-nln") + 1] == target
    assert "unit-secret" not in " ".join(import_cmd)
    assert runner.calls[1]["extra_env"] == {"PGPASSWORD": "unit-secret"}
    assert repo.buffer_calls == [(target, 500.0, 8)]
    assert update.table_name == target
    assert update.bbox == metadata.bbox
    assert update.meta_json["buffer"] == {"distanceMeters": 500.0, "segments": 8}


def test_buffer_import_failure_stops_before_buffer_and_rejects_option_layer(
    tmp_path: Path,
) -> None:
    """建表导入失败或图层名以 '-' 开头时报错，且绝不调用 buffer_vector_table。"""

    settings = make_settings(tmp_path)
    raw = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)

    def fail_import(command: list[str], index: int) -> Exception | None:
        del index
        if command[0] == "ogr2ogr":
            return GdalCommandError(tool="ogr2ogr", returncode=1, stderr="ERROR: relation exists")
        return None

    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    runner = FakeGdalRunner(
        repo,
        fail_on=fail_import,
        target_metadata={"gis_data.layer_1": _business_metadata()},
    )
    storage = FakeStorage({"raw/cities.geojson": raw})
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        job_type="buffer",
        params={"distanceMeters": 100},
        runner=runner,
    )
    with pytest.raises(HandlerError, match="ogr2ogr"):
        BufferHandler().run(ctx)
    assert len(runner.calls) == 2
    assert repo.buffer_calls == []

    repo2 = InMemoryRepository()
    repo2.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    runner2 = FakeGdalRunner(repo2, layer_name="-evil")
    ctx2, _ = _make_ctx(
        settings,
        repo2,
        FakeStorage({"raw/cities.geojson": raw}),
        job_type="buffer",
        params={"distanceMeters": 100},
        runner=runner2,
    )
    with pytest.raises(HandlerError, match="图层名"):
        BufferHandler().run(ctx2)
    assert len(runner2.calls) == 1
    assert repo2.buffer_calls == []
    assert repo2.vector_tables == set()


def test_buffer_absent_table_without_raw_fails_clearly(tmp_path: Path) -> None:
    """既无表又无可用的 raw 对象 / raw_key 为空时给出明确 HandlerError。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/missing.geojson")
    runner = FakeGdalRunner(repo)
    storage = FakeStorage()
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        job_type="buffer",
        params={"distanceMeters": 100},
        runner=runner,
    )
    with pytest.raises(HandlerError):
        BufferHandler().run(ctx)
    assert runner.calls == []
    assert repo.buffer_calls == []
    assert storage.download_requests == ["raw/missing.geojson"]

    repo2 = InMemoryRepository()
    repo2.add_dataset(1, data_type="vector", raw_key="raw/missing.geojson")
    repo2.datasets[1].raw_key = ""
    runner2 = FakeGdalRunner(repo2)
    ctx2, _ = _make_ctx(
        settings,
        repo2,
        FakeStorage(),
        job_type="buffer",
        params={"distanceMeters": 100},
        runner=runner2,
    )
    with pytest.raises(HandlerError, match="raw_key"):
        BufferHandler().run(ctx2)
    assert runner2.calls == []
    assert repo2.buffer_calls == []


@pytest.mark.parametrize(
    ("category", "data_type"),
    [("imagery", "raster"), ("terrain", "raster"), ("model_3d", "model_3d")],
)
def test_buffer_rejects_non_vector_categories(
    tmp_path: Path, category: str, data_type: str
) -> None:
    """buffer 仅支持 vector 数据集；影像/地形/三维类别均被拒绝。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type=data_type, category=category, raw_key="raw/source.bin")
    runner = FakeGdalRunner(repo)
    storage = FakeStorage()
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        job_type="buffer",
        params={"distanceMeters": 100},
        runner=runner,
    )
    with pytest.raises(HandlerError, match="仅支持矢量"):
        BufferHandler().run(ctx)
    assert runner.calls == []
    assert storage.download_requests == []
    assert repo.buffer_calls == []


def test_buffer_honors_cancel_before_and_after_import(tmp_path: Path) -> None:
    """取消信号在 buffer 前生效：预取消不执行；导入完成后取消也不进入 buffer。"""

    settings = make_settings(tmp_path)
    target = spatial_table_name(1)

    # 预取消：已有表也不得执行 buffer
    repo = InMemoryRepository()
    repo.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    repo.vector_tables.add(target)
    repo.vector_metadata[target] = _business_metadata()
    cancel = threading.Event()
    cancel.set()
    ctx, _ = _make_ctx(
        settings,
        repo,
        FakeStorage(),
        job_type="buffer",
        params={"distanceMeters": 100},
        cancel_event=cancel,
    )
    with pytest.raises(TaskCanceledError):
        BufferHandler().run(ctx)
    assert repo.buffer_calls == []

    # 导入完成后取消：不得进入 buffer_vector_table
    raw = write_geojson(tmp_path / "cities.geojson", SAMPLE_GEOJSON_4326)
    repo2 = InMemoryRepository()
    repo2.add_dataset(1, data_type="vector", raw_key="raw/cities.geojson")
    cancel2 = threading.Event()
    runner = FakeGdalRunner(
        repo2,
        target_metadata={target: _business_metadata()},
        after_import=cancel2.set,
    )
    ctx2, _ = _make_ctx(
        settings,
        repo2,
        FakeStorage({"raw/cities.geojson": raw}),
        job_type="buffer",
        params={"distanceMeters": 100},
        runner=runner,
        cancel_event=cancel2,
    )
    with pytest.raises(TaskCanceledError):
        BufferHandler().run(ctx2)
    assert len(runner.calls) == 2
    assert repo2.buffer_calls == []
