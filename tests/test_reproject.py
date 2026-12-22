"""``reproject`` 算子单元测试（不依赖外部 PostGIS / RustFS / RabbitMQ）。

- 参数校验：数据集 ID、目标一致性、源/目标类别、``targetSrid`` 类型与范围；
  所有校验失败都发生在下载/子进程之前。
- 矢量路径：内存 Repository + 假 OGR runner 捕捉 ``ogr2ogr`` 参数（``-t_srs
  EPSG:{targetSrid}``、目标白名单表、``PGPASSWORD`` 仅走环境变量），并验证
  WGS84 bbox 回读、回退 warning、取消与导入失败。
- 影像路径：真实本地 GDAL（``gdalwarp`` + ``gdal_translate -of COG``）验证 COG
  布局、目标 SRID、波段/nodata 保留、上传 Key、WGS84 bbox 与源只读；含
  COG 优先/失败回退 raw、raw 扩展名拒绝与取消。
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import (
    FakeStorage,
    InMemoryRepository,
    create_geotiff,
    make_settings,
    run_gdal_tool,
)

from gis_processor.handlers.base import (
    CommandResult,
    GdalCommandError,
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    TaskCanceledError,
    build_ogr_postgres_conninfo,
)
from gis_processor.handlers.reproject import (
    DEFAULT_TARGET_SRID,
    MAX_TARGET_SRID,
    MIN_TARGET_SRID,
    ReprojectHandler,
    ReprojectParams,
    build_cog_translate_command,
    build_imagery_warp_command,
    build_vector_export_command,
    build_vector_import_command,
    parse_reproject_params,
)
from gis_processor.metrics import Metrics
from gis_processor.models import (
    Job,
    JobMessage,
    VectorTableMetadata,
    spatial_table_name,
)
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

_SOURCE_ID = 10
_TARGET_ID = 20
_SOURCE_TABLE = spatial_table_name(_SOURCE_ID)
_TARGET_TABLE = spatial_table_name(_TARGET_ID)
_SOURCE_BBOX = (116.0, 39.0, 118.0, 40.0)
# 目标 SRID=3857 时 PostGIS 表元数据里的投影坐标范围（非 WGS84）。
_PROJECTED_BBOX = (12913060.9, 4721671.6, 13136376.6, 4865942.3)
_RAW_KEY = "raw/imagery/source.tif"
_COG_KEY = "cog/10.tif"
_TARGET_COG_KEY = "cog/20.tif"
_RASTER_BOUNDS = (116.0, 40.0, 118.0, 39.0)  # (minx, maxy, maxx, miny)

_TARGET_FIELDS: tuple[dict[str, Any], ...] = (
    {"name": "name", "type": "text", "nullable": True},
    {"name": "pop", "type": "integer", "nullable": True},
    {"name": "ogc_fid", "type": "integer", "nullable": False},
    {"name": "geom", "type": "USER-DEFINED", "nullable": True},
)

# ----------------------------------------------------------------------
# 测试辅助
# ----------------------------------------------------------------------


def _target_metadata(
    *,
    bbox: tuple[float, float, float, float] | None = _PROJECTED_BBOX,
    feature_count: int = 2,
) -> VectorTableMetadata:
    """模拟目标表元数据：含业务字段与待过滤的系统列 ``ogc_fid`` / ``geom``。"""

    return VectorTableMetadata(feature_count=feature_count, fields=_TARGET_FIELDS, bbox=bbox)


def _vector_params(**overrides: Any) -> dict[str, Any]:
    params: dict[str, Any] = {
        "sourceDatasetId": _SOURCE_ID,
        "targetDatasetId": _TARGET_ID,
        "targetSrid": 3857,
    }
    params.update(overrides)
    return params


def _imagery_params(**overrides: Any) -> dict[str, Any]:
    params: dict[str, Any] = {
        "sourceDatasetId": _SOURCE_ID,
        "targetDatasetId": _TARGET_ID,
        "targetSrid": 3857,
    }
    params.update(overrides)
    return params


def _setup_vector(
    *,
    source_bbox: tuple[float, float, float, float] | None = _SOURCE_BBOX,
    source_srid: int | None = 4326,
    source_category: str = "vector",
    target_category: str = "vector",
    with_source_table: bool = True,
) -> tuple[InMemoryRepository, FakeStorage]:
    repo = InMemoryRepository()
    storage = FakeStorage()
    repo.add_dataset(
        _SOURCE_ID,
        category=source_category,
        status="ready",
        srid=source_srid,
        bbox=source_bbox,
    )
    repo.add_dataset(
        _TARGET_ID,
        category=target_category,
        status="processing",
        srid=4490,
        bbox=source_bbox,
    )
    if with_source_table:
        repo.vector_tables.add(_SOURCE_TABLE)
        repo.vector_metadata[_SOURCE_TABLE] = VectorTableMetadata(
            feature_count=2,
            fields=_TARGET_FIELDS[:2],
            bbox=source_bbox,
        )
    return repo, storage


def _setup_imagery(
    *,
    raw_key: str | None = _RAW_KEY,
    cog_key: str | None = None,
    source_bbox: tuple[float, float, float, float] | None = _SOURCE_BBOX,
    source_srid: int | None = 4326,
    source_category: str = "imagery",
    target_category: str = "imagery",
) -> tuple[InMemoryRepository, FakeStorage]:
    repo = InMemoryRepository()
    storage = FakeStorage()
    repo.add_dataset(
        _SOURCE_ID,
        category=source_category,
        raw_key=raw_key,
        cog_key=cog_key,
        status="ready",
        srid=source_srid,
        bbox=source_bbox,
    )
    repo.add_dataset(
        _TARGET_ID,
        category=target_category,
        raw_key=raw_key,
        status="processing",
        srid=4490,
        bbox=source_bbox,
    )
    if raw_key is None:
        # ``add_dataset`` 会为缺失的 raw_key 填默认值；这里显式恢复为缺失状态。
        repo.datasets[_SOURCE_ID].raw_key = None
        repo.datasets[_TARGET_ID].raw_key = None
    return repo, storage


def _make_ctx(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    dataset_id: int = _TARGET_ID,
    job_id: int = 1,
    job_dataset_id: int | None = None,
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
        dataset_id=dataset_id if job_dataset_id is None else job_dataset_id,
        job_type="reproject",
        queue="heavy",
        params_json={} if params is None else params,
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


def _run_reproject_worker(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    job_id: int = 1,
    target_id: int = _TARGET_ID,
    params: dict[str, Any] | None = None,
) -> JobOutcome:
    """经由真实 ``JobProcessor`` 执行（验证原子回写、进度与临时目录清理）。"""

    repo.add_job(
        job_id,
        dataset_id=target_id,
        job_type="reproject",
        queue="heavy",
        params_json=_imagery_params() if params is None else dict(params),
    )
    registry = HandlerRegistry()
    registry.register(ReprojectHandler())
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )
    return processor.handle_message(
        JobMessage(
            job_id=job_id,
            dataset_id=target_id,
            job_type="reproject",
            trace_id="trace-reproject",
        ),
        queue="heavy",
    )


class FakeVectorRunner:
    """假 OGR runner：记录命令并模拟 PostGIS 只读导出、重投影导入与回读。"""

    def __init__(
        self,
        repo: InMemoryRepository,
        *,
        target_metadata: VectorTableMetadata | None = None,
        target_extent: tuple[float, float, float, float] | None = _SOURCE_BBOX,
        fail_target_export: bool = False,
        fail_import: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.repo = repo
        self.target_metadata = target_metadata or _target_metadata()
        self.target_extent = target_extent
        self.fail_target_export = fail_target_export
        self.fail_import = fail_import
        self.cancel_event = cancel_event
        self.calls: list[dict[str, Any]] = []
        self.exported_tables: list[str] = []
        self.imported_tables: list[str] = []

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
        tool = command[0]
        if tool == "ogr2ogr":
            return self._run_ogr2ogr(command)
        if tool == "ogrinfo":
            return self._run_ogrinfo(command)
        raise AssertionError(f"FakeVectorRunner 未预期的命令: {command}")

    def _run_ogr2ogr(self, command: list[str]) -> CommandResult:
        fmt = command[command.index("-f") + 1]
        if fmt == "GeoJSON":
            sql = command[command.index("-sql") + 1]
            table = sql.rsplit(" ", 1)[-1]
            output = Path(command[command.index("EPSG:4326") + 1])
            self.exported_tables.append(table)
            if table == _TARGET_TABLE and self.fail_target_export:
                raise GdalCommandError(
                    tool="ogr2ogr", returncode=1, stderr="simulated target export failure"
                )
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(
                json.dumps({"type": "FeatureCollection", "features": []}), encoding="utf-8"
            )
            return self._result(command)
        if fmt == "PostgreSQL":
            if self.fail_import:
                raise GdalCommandError(
                    tool="ogr2ogr", returncode=1, stderr="simulated import failure"
                )
            target = command[command.index("-nln") + 1]
            self.imported_tables.append(target)
            self.repo.vector_tables.add(target)
            self.repo.vector_metadata[target] = self.target_metadata
            if self.cancel_event is not None:
                self.cancel_event.set()
            return self._result(command)
        raise AssertionError(f"FakeVectorRunner 未预期的 ogr2ogr 格式: {fmt}")

    def _run_ogrinfo(self, command: list[str]) -> CommandResult:
        geometry_field: dict[str, Any] = {
            "type": "Point",
            "coordinateSystem": {"wkt": 'GEOGCRS["WGS 84",ID["EPSG",4326]]'},
        }
        if self.target_extent is not None:
            geometry_field["extent"] = list(self.target_extent)
        payload = {
            "layers": [
                {
                    "name": "layer",
                    "featureCount": self.target_metadata.feature_count,
                    "fields": [
                        {"name": field["name"], "type": "String"}
                        for field in self.target_metadata.fields
                    ],
                    "geometryFields": [geometry_field],
                }
            ]
        }
        return self._result(command, stdout=json.dumps(payload))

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


class _ForbiddenRunner:
    """若被调用即让测试失败：用于断言校验失败发生在任何 GDAL 子进程之前。"""

    def run(self, args: Any, **kwargs: Any) -> CommandResult:
        raise AssertionError(f"校验失败时不应调用 GDAL: {list(args)!r}")


class _CancelAfterWarpRunner:
    """包装真实 runner：``gdalwarp`` 成功返回后立即触发取消信号。"""

    def __init__(self, inner: Any, event: threading.Event) -> None:
        self.inner = inner
        self.event = event
        self.calls: list[list[str]] = []

    def run(self, args: Any, **kwargs: Any) -> CommandResult:
        result = self.inner.run(args, **kwargs)
        command = [str(item) for item in args]
        self.calls.append(command)
        if command[0] == "gdalwarp":
            self.event.set()
        return result


def _fake_runner_factory(runner: Any) -> Any:
    """为 ``monkeypatch`` 构造替换 ``worker.GdalRunner`` 的工厂函数。"""

    def factory(**kwargs: Any) -> Any:
        del kwargs
        return runner

    return factory


def _assert_rejected_without_work(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    params: Any,
    match: str,
    dataset_id: int = _TARGET_ID,
    job_dataset_id: int | None = None,
) -> None:
    """断言 HandlerError（中文）且未发生任何下载、上传或 GDAL 调用。"""

    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        dataset_id=dataset_id,
        job_dataset_id=job_dataset_id,
        params=params,
        runner=_ForbiddenRunner(),
    )
    with pytest.raises(HandlerError, match=match) as excinfo:
        ReprojectHandler().run(ctx)
    assert re.search(r"[\u4e00-\u9fff]", str(excinfo.value))
    assert storage.download_requests == []
    assert storage.cog_download_requests == []
    assert storage.uploaded == {}
    assert storage.upload_requests == []


def _make_source_tif(
    settings: Any,
    tmp_path: Path,
    *,
    bands: int = 3,
    width: int = 32,
    height: int = 32,
    name: str = "source_imagery.tif",
    with_nodata: bool = False,
) -> Path:
    """用真实 ``gdal_create`` 生成 4326 源 GeoTIFF；可选附加 nodata=0。"""

    plain = create_geotiff(
        settings.gdal_bin_dir,
        tmp_path / name,
        width=width,
        height=height,
        bands=bands,
        epsg=4326,
        bounds=_RASTER_BOUNDS,
    )
    if not with_nodata:
        return plain
    nodata_path = tmp_path / f"nodata_{name}"
    run_gdal_tool(
        settings.gdal_bin_dir,
        [
            "gdal_translate",
            "-a_nodata",
            "0",
            "-co",
            "COMPRESS=DEFLATE",
            str(plain),
            str(nodata_path),
        ],
    )
    return nodata_path


def _gdalinfo(bin_dir: Path, path: Path) -> dict[str, Any]:
    raw = run_gdal_tool(bin_dir, ["gdalinfo", "-json", str(path)])
    return json.loads(raw.lstrip("\ufeff"))


def _uploaded_gdalinfo(
    bin_dir: Path, data: bytes, tmp_path: Path, *, name: str = "uploaded-cog.tif"
) -> dict[str, Any]:
    """把上传字节落盘后用真实 ``gdalinfo -json`` 独立验证产物。"""

    path = tmp_path / name
    path.write_bytes(data)
    return _gdalinfo(bin_dir, path)


# ----------------------------------------------------------------------
# 参数解析
# ----------------------------------------------------------------------


def test_parse_reproject_params_accepts_defaults_bounds_and_ignores_extra_keys() -> None:
    assert DEFAULT_TARGET_SRID == 4490
    assert (MIN_TARGET_SRID, MAX_TARGET_SRID) == (2000, 100000)

    parsed = parse_reproject_params({"sourceDatasetId": 10, "targetDatasetId": 20})
    assert parsed == ReprojectParams(10, 20, 4490)

    for srid in (2000, 4490, 100000):
        assert (
            parse_reproject_params(
                {"sourceDatasetId": 1, "targetDatasetId": 2, "targetSrid": srid}
            ).target_srid
            == srid
        )

    # targetSrid=null 视同缺省；outputName 与未知字段被忽略。
    parsed = parse_reproject_params(
        {
            "sourceDatasetId": 7,
            "targetDatasetId": 8,
            "targetSrid": None,
            "outputName": "任意输出名称",
            "unexpected": {"nested": [1, 2, 3]},
        }
    )
    assert parsed == ReprojectParams(7, 8, 4490)


_INVALID_PARAMS: list[Any] = [
    None,
    [],
    ["sourceDatasetId", 10],
    "not-an-object",
    42,
    {},
    {"sourceDatasetId": 10},
    {"targetDatasetId": 20},
    {"sourceDatasetId": 0, "targetDatasetId": 20},
    {"sourceDatasetId": -1, "targetDatasetId": 20},
    {"sourceDatasetId": True, "targetDatasetId": 20},
    {"sourceDatasetId": "10", "targetDatasetId": 20},
    {"sourceDatasetId": 10.0, "targetDatasetId": 20},
    {"sourceDatasetId": 10, "targetDatasetId": 0},
    {"sourceDatasetId": 10, "targetDatasetId": -3},
    {"sourceDatasetId": 10, "targetDatasetId": True},
    {"sourceDatasetId": 10, "targetDatasetId": "20"},
    {"sourceDatasetId": 10, "targetDatasetId": 20.0},
    {"sourceDatasetId": 10, "targetDatasetId": 20, "targetSrid": 1999},
    {"sourceDatasetId": 10, "targetDatasetId": 20, "targetSrid": 100001},
    {"sourceDatasetId": 10, "targetDatasetId": 20, "targetSrid": -4490},
    {"sourceDatasetId": 10, "targetDatasetId": 20, "targetSrid": 0},
    {"sourceDatasetId": 10, "targetDatasetId": 20, "targetSrid": "4490"},
    {"sourceDatasetId": 10, "targetDatasetId": 20, "targetSrid": 4490.0},
    {"sourceDatasetId": 10, "targetDatasetId": 20, "targetSrid": True},
    {"sourceDatasetId": 10, "targetDatasetId": 20, "targetSrid": []},
    {"sourceDatasetId": 10, "targetDatasetId": 20, "targetSrid": {}},
]


@pytest.mark.parametrize("params", _INVALID_PARAMS)
def test_parse_reproject_params_rejects_invalid_values(params: Any) -> None:
    with pytest.raises(HandlerError) as excinfo:
        parse_reproject_params(params)
    assert re.search(r"[\u4e00-\u9fff]", str(excinfo.value))


def test_handler_declares_job_type_and_registers_manually() -> None:
    handler = ReprojectHandler()
    assert handler.job_type == "reproject"
    registry = HandlerRegistry()
    registry.register(handler)
    assert registry.get("reproject") is handler


# ----------------------------------------------------------------------
# Handler 级校验（必须在下载 / GDAL 之前失败）
# ----------------------------------------------------------------------


def test_handler_rejects_target_mismatch_and_job_dataset_mismatch(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo, storage = _setup_vector()

    # targetDatasetId 与 ctx.dataset.id 不一致
    _assert_rejected_without_work(
        settings, repo, storage, params=_vector_params(targetDatasetId=21), match="targetDatasetId"
    )
    # targetDatasetId 与 ctx.dataset.id 一致但 job.dataset_id 不一致
    _assert_rejected_without_work(
        settings,
        repo,
        storage,
        params=_vector_params(),
        job_dataset_id=21,
        match="targetDatasetId",
    )


def test_handler_rejects_missing_source_unsupported_kinds_and_self_target(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)

    # 源数据集不存在
    repo, storage = _setup_vector()
    repo.datasets.pop(_SOURCE_ID)
    _assert_rejected_without_work(settings, repo, storage, params=_vector_params(), match="不存在")

    # 源类别不受支持：terrain / model_3d
    for category in ("terrain", "model_3d"):
        repo, storage = _setup_vector(source_category=category, target_category=category)
        _assert_rejected_without_work(
            settings, repo, storage, params=_vector_params(), match="vector 或 imagery"
        )

    # 目标类别与源不一致
    repo, storage = _setup_vector(target_category="imagery")
    _assert_rejected_without_work(settings, repo, storage, params=_vector_params(), match="一致")

    # 目标类别未知
    repo, storage = _setup_vector()
    repo.datasets[_TARGET_ID].category = "custom"
    repo.datasets[_TARGET_ID].data_type = "custom"
    _assert_rejected_without_work(
        settings, repo, storage, params=_vector_params(), match="目标数据集必须为 vector 或 imagery"
    )

    # sourceDatasetId 与 targetDatasetId 相同（禁止覆盖只读源）
    repo, storage = _setup_vector()
    _assert_rejected_without_work(
        settings,
        repo,
        storage,
        params=_vector_params(sourceDatasetId=_TARGET_ID),
        match="不能与 targetDatasetId 相同",
    )


def test_invalid_params_and_kinds_rejected_before_any_storage_or_gdal_access(
    gdal_settings: Any, tmp_path: Path
) -> None:
    settings = gdal_settings
    repo, storage = _setup_imagery()
    storage.raw_files[_RAW_KEY] = _make_source_tif(settings, tmp_path)

    _assert_rejected_without_work(
        settings, repo, storage, params=_imagery_params(targetSrid=1999), match="targetSrid"
    )
    _assert_rejected_without_work(
        settings, repo, storage, params=_imagery_params(targetSrid=100001), match="targetSrid"
    )
    _assert_rejected_without_work(
        settings, repo, storage, params=_imagery_params(targetSrid="3857"), match="targetSrid"
    )
    _assert_rejected_without_work(
        settings, repo, storage, params=_imagery_params(targetSrid=True), match="targetSrid"
    )
    _assert_rejected_without_work(
        settings, repo, storage, params=_imagery_params(targetDatasetId=21), match="targetDatasetId"
    )
    _assert_rejected_without_work(
        settings,
        repo,
        storage,
        params={"sourceDatasetId": _SOURCE_ID},
        match="targetDatasetId",
    )


# ----------------------------------------------------------------------
# 矢量重投影（假 runner，无需 PostGIS）
# ----------------------------------------------------------------------


def test_vector_reproject_worker_writes_target_table_srid_and_wgs84_bbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = make_settings(tmp_path)
    repo, storage = _setup_vector()
    runner = FakeVectorRunner(repo, target_metadata=_target_metadata(bbox=_PROJECTED_BBOX))
    monkeypatch.setattr("gis_processor.worker.GdalRunner", _fake_runner_factory(runner))

    params = _vector_params(outputName="被忽略的输出名", unexpected="ignored")
    source_before = repo.dataset_state(_SOURCE_ID)
    source_meta_before = repo.vector_metadata[_SOURCE_TABLE]
    outcome = _run_reproject_worker(settings, repo, storage, params=params)
    assert outcome == JobOutcome.SUCCEEDED

    target = repo.dataset_state(_TARGET_ID)
    assert target.status == "ready"
    assert target.table_name == _TARGET_TABLE
    assert target.srid == 3857
    # 即使目标表元数据 bbox 是 3857 投影坐标，回写的 bbox 仍必须是 WGS84。
    assert target.bbox == pytest.approx(_SOURCE_BBOX)
    assert target.cog_key is None
    meta = target.meta_json
    assert meta["kind"] == "vector"
    assert meta["generator"] == "reproject"
    assert meta["reprojected"] is True
    assert meta["sourceDatasetId"] == _SOURCE_ID
    assert meta["targetDatasetId"] == _TARGET_ID
    assert meta["sourceSrid"] == 4326
    assert meta["targetSrid"] == 3857
    assert meta["featureCount"] == 2
    assert [field["name"] for field in meta["fields"]] == ["name", "pop"]
    assert meta["sourceTable"] == _SOURCE_TABLE
    assert meta["targetTable"] == _TARGET_TABLE
    assert meta["geometryType"] == "Point"
    assert meta["bboxWgs84"] == pytest.approx(list(_SOURCE_BBOX))
    assert "warnings" not in meta

    conninfo = build_ogr_postgres_conninfo(settings)
    assert conninfo.startswith("PG:") and "unit-secret" not in conninfo
    # ---- 命令断言：导出源（只读）→ 导入目标（-t_srs 目标 SRID）→ 回读目标 ----
    export_calls = [
        call for call in runner.calls if call["args"][0] == "ogr2ogr" and "GeoJSON" in call["args"]
    ]
    assert len(export_calls) == 2
    source_export, target_probe = export_calls
    assert source_export["args"][:5] == ["ogr2ogr", "-f", "GeoJSON", "-t_srs", "EPSG:4326"]
    assert source_export["args"][5] == str(
        settings.work_dir / "job_1" / "scratch" / "source_wgs84.geojson"
    )
    assert source_export["args"][6] == conninfo
    assert source_export["args"][7:] == ["-sql", f"SELECT * FROM {_SOURCE_TABLE}"]
    assert source_export["extra_env"] == {"PGPASSWORD": "unit-secret"}
    assert target_probe["args"][6] == conninfo
    assert target_probe["args"][7:] == ["-sql", f"SELECT * FROM {_TARGET_TABLE}"]
    assert target_probe["extra_env"] == {"PGPASSWORD": "unit-secret"}

    import_calls = [
        call
        for call in runner.calls
        if call["args"][0] == "ogr2ogr" and "PostgreSQL" in call["args"]
    ]
    assert len(import_calls) == 1
    import_args = import_calls[0]["args"]
    assert import_args[:7] == [
        "ogr2ogr",
        "-f",
        "PostgreSQL",
        "-t_srs",
        "EPSG:3857",
        "-nlt",
        "GEOMETRY",
    ]
    assert import_args[7:14] == [
        "-nln",
        _TARGET_TABLE,
        "-lco",
        "GEOMETRY_NAME=geom",
        "-lco",
        "SPATIAL_INDEX=GIST",
        "-overwrite",
    ]
    assert import_args[14] == conninfo
    assert import_args[15] == str(settings.work_dir / "job_1" / "scratch" / "source_wgs84.geojson")
    assert import_calls[0]["extra_env"] == {"PGPASSWORD": "unit-secret"}
    # 源表只出现在只读导出 SQL 中，绝不作为导入目标；目标表绝不被导出为源。
    assert _SOURCE_TABLE not in import_args
    assert _TARGET_TABLE not in source_export["args"]
    # 回读目标表的 ogrinfo 不连接 PostGIS、不携带口令环境变量。
    ogrinfo_calls = [call for call in runner.calls if call["args"][0] == "ogrinfo"]
    assert len(ogrinfo_calls) == 1
    assert ogrinfo_calls[0]["args"] == [
        "ogrinfo",
        "-json",
        "-so",
        "-al",
        str(settings.work_dir / "job_1" / "scratch" / "target_wgs84.geojson"),
    ]
    assert ogrinfo_calls[0]["extra_env"] == {}
    # 任何参数都不得是 /vsi 虚拟路径；所有 PG 命令口令仅经环境变量。
    for call in runner.calls:
        assert all(not arg.lower().startswith("/vsi") for arg in call["args"])
        if "PG:" in call["args"]:
            assert call["extra_env"] == {"PGPASSWORD": "unit-secret"}
            assert "onion" not in " ".join(call["args"]) and "unit-secret" not in " ".join(
                call["args"]
            )

    # ---- 源数据集 / 源表元数据未被修改；没有 raw 下载或上传 ----
    assert repo.dataset_state(_SOURCE_ID) == source_before
    assert repo.vector_metadata[_SOURCE_TABLE] == source_meta_before
    assert storage.download_requests == []
    assert storage.cog_download_requests == []
    assert storage.uploaded == {}
    assert storage.upload_requests == []

    # ---- Worker 生命周期 ----
    job_state = repo.job_state(1)
    assert job_state.status == "succeeded" and job_state.progress == 100
    assert job_state.started_at is not None and job_state.finished_at is not None
    assert not (settings.work_dir / "job_1").exists()


def test_vector_reproject_defaults_to_epsg_4490(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo, storage = _setup_vector()
    runner = FakeVectorRunner(
        repo,
        target_metadata=_target_metadata(bbox=(116.0, 39.0, 118.0, 40.0)),
        target_extent=(116.0, 39.0, 118.0, 40.0),
    )
    ctx, progress = _make_ctx(
        settings,
        repo,
        storage,
        params={"sourceDatasetId": _SOURCE_ID, "targetDatasetId": _TARGET_ID},
        runner=runner,
    )
    update = ReprojectHandler().run(ctx)

    assert update.status == "ready"
    assert update.table_name == _TARGET_TABLE
    assert update.srid == 4490
    assert update.bbox == pytest.approx(_SOURCE_BBOX)
    meta = update.meta_json or {}
    assert meta["sourceSrid"] == 4326
    assert meta["targetSrid"] == 4490
    import_args = next(call["args"] for call in runner.calls if "PostgreSQL" in call["args"])
    assert import_args[import_args.index("-t_srs") + 1] == "EPSG:4490"
    assert import_args[import_args.index("-nln") + 1] == _TARGET_TABLE
    assert progress == sorted(progress)
    assert min(progress) >= 0 and max(progress) <= 100
    assert progress[-1] >= 90


def test_vector_reproject_falls_back_to_source_bbox_with_warning(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo, storage = _setup_vector()
    runner = FakeVectorRunner(
        repo,
        target_metadata=_target_metadata(bbox=_PROJECTED_BBOX),
        fail_target_export=True,
    )
    ctx, _ = _make_ctx(settings, repo, storage, params=_vector_params(), runner=runner)
    update = ReprojectHandler().run(ctx)

    assert update.status == "ready"
    assert update.srid == 3857
    assert update.bbox == pytest.approx(_SOURCE_BBOX)
    meta = update.meta_json or {}
    assert meta["bboxWgs84"] == pytest.approx(list(_SOURCE_BBOX))
    warnings = meta["warnings"]
    assert any("回读目标表 WGS84 范围失败" in warning for warning in warnings)
    assert any("回退到源数据集 bbox" in warning for warning in warnings)
    assert _TARGET_TABLE in runner.imported_tables
    # 回读失败只影响 bbox 探测，导入仍成功完成。
    assert runner.exported_tables == [_SOURCE_TABLE, _TARGET_TABLE]


def test_vector_reproject_falls_back_to_target_table_bbox_when_target_is_4326(
    tmp_path: Path,
) -> None:
    settings = make_settings(tmp_path)
    repo, storage = _setup_vector()
    table_bbox = (116.2, 39.1, 117.8, 39.9)
    runner = FakeVectorRunner(
        repo,
        target_metadata=_target_metadata(bbox=table_bbox),
        target_extent=None,
    )
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        params=_vector_params(targetSrid=4326),
        runner=runner,
    )
    update = ReprojectHandler().run(ctx)

    assert update.srid == 4326
    assert update.bbox == pytest.approx(table_bbox)
    meta = update.meta_json or {}
    assert meta["bboxWgs84"] == pytest.approx(list(table_bbox))
    assert any("目标表元数据 bbox" in warning for warning in meta["warnings"])


def test_vector_reproject_leaves_bbox_empty_when_no_wgs84_fallback(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo, storage = _setup_vector(source_bbox=None)
    runner = FakeVectorRunner(
        repo,
        target_metadata=_target_metadata(bbox=None),
        target_extent=None,
    )
    ctx, _ = _make_ctx(settings, repo, storage, params=_vector_params(), runner=runner)
    update = ReprojectHandler().run(ctx)

    assert update.status == "ready"
    assert update.srid == 3857
    assert update.bbox is None
    meta = update.meta_json or {}
    assert "bboxWgs84" not in meta
    assert any("无法确定" in warning for warning in meta["warnings"])


def test_vector_reproject_rejects_missing_source_table_before_gdal(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo, storage = _setup_vector(with_source_table=False)
    runner = FakeVectorRunner(repo, target_metadata=_target_metadata())
    ctx, _ = _make_ctx(settings, repo, storage, params=_vector_params(), runner=runner)

    with pytest.raises(HandlerError, match=_SOURCE_TABLE) as excinfo:
        ReprojectHandler().run(ctx)
    assert "不存在" in str(excinfo.value)
    assert runner.calls == []
    assert storage.download_requests == []
    assert storage.uploaded == {}


def test_vector_reproject_import_failure_raises_handler_error(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    repo, storage = _setup_vector()
    runner = FakeVectorRunner(repo, target_metadata=_target_metadata(), fail_import=True)
    ctx, _ = _make_ctx(settings, repo, storage, params=_vector_params(), runner=runner)

    with pytest.raises(HandlerError, match=_TARGET_TABLE) as excinfo:
        ReprojectHandler().run(ctx)
    assert "simulated import failure" in str(excinfo.value)
    assert _TARGET_TABLE not in repo.vector_tables
    assert storage.uploaded == {}


def test_vector_reproject_honors_cancellation_before_and_during_import(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)

    # 任务开始前已取消
    repo, storage = _setup_vector()
    event = threading.Event()
    event.set()
    ctx, _ = _make_ctx(settings, repo, storage, params=_vector_params(), cancel_event=event)
    with pytest.raises(TaskCanceledError):
        ReprojectHandler().run(ctx)
    assert storage.download_requests == []

    # 导入目标表后收到取消信号：必须在读取元数据 / 回写前中止
    repo, storage = _setup_vector()
    event = threading.Event()
    runner = FakeVectorRunner(repo, target_metadata=_target_metadata(), cancel_event=event)
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        params=_vector_params(),
        runner=runner,
        cancel_event=event,
    )
    with pytest.raises(TaskCanceledError):
        ReprojectHandler().run(ctx)
    assert runner.imported_tables == [_TARGET_TABLE]
    assert storage.uploaded == {}


def test_command_builders_use_list_args_and_validate_inputs(tmp_path: Path) -> None:
    conninfo = "PG:host='127.0.0.1' dbname='unit-test'"
    source = tmp_path / "source.geojson"

    export = build_vector_export_command(
        source_table=_SOURCE_TABLE, conninfo=conninfo, output=source
    )
    assert export == [
        "ogr2ogr",
        "-f",
        "GeoJSON",
        "-t_srs",
        "EPSG:4326",
        str(source),
        conninfo,
        "-sql",
        f"SELECT * FROM {_SOURCE_TABLE}",
    ]
    assert all(isinstance(item, str) for item in export)

    imp = build_vector_import_command(
        conninfo=conninfo,
        target_table=_TARGET_TABLE,
        target_srid=3857,
        source_geojson=source,
    )
    assert imp[imp.index("-t_srs") + 1] == "EPSG:3857"
    assert imp[imp.index("-nln") + 1] == _TARGET_TABLE
    assert imp[-1] == str(source)
    assert imp[-2] == conninfo

    with pytest.raises(ValueError):
        build_vector_export_command(
            source_table="gis_data.layer_1; DROP TABLE gis_data.layer_2",
            conninfo=conninfo,
            output=source,
        )
    with pytest.raises(ValueError):
        build_vector_import_command(
            conninfo=conninfo,
            target_table="public.evil",
            target_srid=3857,
            source_geojson=source,
        )
    with pytest.raises(HandlerError):
        build_vector_import_command(
            conninfo=conninfo,
            target_table=_TARGET_TABLE,
            target_srid=1999,
            source_geojson=source,
        )

    warp = build_imagery_warp_command(
        source=tmp_path / "in.tif", output=tmp_path / "warped.tif", target_srid=3857
    )
    assert warp[:5] == ["gdalwarp", "-overwrite", "-t_srs", "EPSG:3857", "-of"]
    assert "EPSG:4326" not in warp
    assert warp[-2:] == [str(tmp_path / "in.tif"), str(tmp_path / "warped.tif")]
    with pytest.raises(HandlerError):
        build_imagery_warp_command(
            source=tmp_path / "in.tif", output=tmp_path / "out.tif", target_srid=True
        )

    cog = build_cog_translate_command(source=tmp_path / "warped.tif", output=tmp_path / "out.tif")
    assert cog[:3] == ["gdal_translate", "-of", "COG"]
    assert "-co" in cog
    assert "COMPRESS=DEFLATE" in cog
    assert "OVERVIEWS=AUTO" in cog


# ----------------------------------------------------------------------
# 影像重投影（真实本地 GDAL + FakeStorage）
# ----------------------------------------------------------------------


def test_imagery_reproject_raw_to_3857_generates_cog_and_metadata(
    gdal_settings: Any, tmp_path: Path
) -> None:
    settings = gdal_settings
    repo, storage = _setup_imagery()
    source = _make_source_tif(settings, tmp_path, bands=3, with_nodata=True)
    source_bytes = source.read_bytes()
    storage.raw_files[_RAW_KEY] = source
    source_before = repo.dataset_state(_SOURCE_ID)
    ctx, progress = _make_ctx(settings, repo, storage, params=_imagery_params())

    update = ReprojectHandler().run(ctx)

    assert update.status == "ready"
    assert update.cog_key == _TARGET_COG_KEY
    assert update.artifact_key == _TARGET_COG_KEY
    assert update.srid == 3857
    assert update.table_name is None
    assert update.bbox is not None
    west, south, east, north = update.bbox
    # 4326 → 3857 的像素边界会带来轻微取整偏差，WGS84 范围仍应接近源范围。
    assert west == pytest.approx(116.0, abs=0.05)
    assert south == pytest.approx(39.0, abs=0.05)
    assert east == pytest.approx(118.0, abs=0.05)
    assert north == pytest.approx(40.0, abs=0.05)

    meta = update.meta_json or {}
    assert meta["kind"] == "imagery"
    assert meta["generator"] == "reproject"
    assert meta["reprojected"] is True
    assert meta["sourceDatasetId"] == _SOURCE_ID
    assert meta["targetDatasetId"] == _TARGET_ID
    assert meta["sourceSrid"] == 4326
    assert meta["targetSrid"] == 3857
    assert meta["cogKey"] == _TARGET_COG_KEY
    assert meta["artifactKey"] == _TARGET_COG_KEY
    assert meta["sourceKey"] == _RAW_KEY
    assert meta["sourceFrom"] == "raw"
    assert meta["driver"] == "GTiff"
    assert meta["bandCount"] == 3
    assert len(meta["bands"]) == 3
    assert all(band.get("noDataValue") == 0 for band in meta["bands"])
    assert isinstance(meta["width"], int) and meta["width"] > 0
    assert isinstance(meta["height"], int) and meta["height"] > 0
    assert meta["bboxWgs84"] == pytest.approx(list(update.bbox))
    # 源数据没有 cog/ 产物，回退 gis-raw 时必须记录 warning。
    assert meta["warnings"] and any("gis-raw" in warning for warning in meta["warnings"])

    # 只上传到目标 Key；未读取 COG、未写 raw。
    assert set(storage.uploaded) == {_TARGET_COG_KEY}
    assert storage.upload_requests == [(_TARGET_COG_KEY, len(storage.uploaded[_TARGET_COG_KEY]))]
    assert storage.download_requests == [_RAW_KEY]
    assert storage.cog_download_requests == []
    assert _TARGET_COG_KEY not in storage.raw_files

    # 独立 gdalinfo 验证上传字节确为 COG、坐标系正确、波段/nodata 保留。
    info = _uploaded_gdalinfo(settings.gdal_bin_dir, storage.uploaded[_TARGET_COG_KEY], tmp_path)
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"
    assert info["stac"]["proj:epsg"] == 3857
    assert len(info["bands"]) == 3
    assert all(band.get("noDataValue") == 0 for band in info["bands"])
    assert info["size"] == [meta["width"], meta["height"]]

    # 源文件与源数据集只读。
    assert source.read_bytes() == source_bytes
    assert repo.dataset_state(_SOURCE_ID) == source_before
    assert not (settings.work_dir / "job_1" / "output" / "cog" / "10.tif").exists()

    assert progress == sorted(progress)
    assert min(progress) >= 0 and max(progress) <= 100
    assert progress[-1] >= 90


def test_imagery_reproject_through_worker_defaults_to_4490(
    gdal_settings: Any, tmp_path: Path
) -> None:
    settings = gdal_settings
    repo, storage = _setup_imagery()
    storage.raw_files[_RAW_KEY] = _make_source_tif(settings, tmp_path, bands=1)
    outcome = _run_reproject_worker(
        settings,
        repo,
        storage,
        params={"sourceDatasetId": _SOURCE_ID, "targetDatasetId": _TARGET_ID},
    )
    assert outcome == JobOutcome.SUCCEEDED

    target = repo.dataset_state(_TARGET_ID)
    assert target.status == "ready"
    assert target.srid == 4490
    assert target.artifact_key == _TARGET_COG_KEY
    assert target.bbox is not None
    assert target.bbox[0] == pytest.approx(116.0, abs=0.05)
    assert target.bbox[1] == pytest.approx(39.0, abs=0.05)
    assert target.bbox[2] == pytest.approx(118.0, abs=0.05)
    assert target.bbox[3] == pytest.approx(40.0, abs=0.05)
    meta = target.meta_json
    assert meta["kind"] == "imagery" and meta["generator"] == "reproject"
    assert meta["sourceSrid"] == 4326 and meta["targetSrid"] == 4490
    assert meta["bandCount"] == 1 and meta["cogKey"] == _TARGET_COG_KEY
    assert meta["sourceFrom"] == "raw" and meta["sourceKey"] == _RAW_KEY
    assert meta["reprojected"] is True

    info = _uploaded_gdalinfo(settings.gdal_bin_dir, storage.uploaded[_TARGET_COG_KEY], tmp_path)
    assert info["metadata"]["IMAGE_STRUCTURE"]["LAYOUT"] == "COG"
    assert info["stac"]["proj:epsg"] == 4490

    source = repo.dataset_state(_SOURCE_ID)
    assert source.status == "ready" and source.srid == 4326 and source.artifact_key is None
    job_state = repo.job_state(1)
    assert job_state.status == "succeeded" and job_state.progress == 100
    assert not (settings.work_dir / "job_1").exists()


def test_imagery_reproject_prefers_source_cog(gdal_settings: Any, tmp_path: Path) -> None:
    settings = gdal_settings
    repo, storage = _setup_imagery(cog_key=_COG_KEY)
    source = _make_source_tif(settings, tmp_path, bands=1)
    storage.cog_files[_COG_KEY] = source
    # 即使 raw 也可读，也不应回退读取 raw。
    storage.raw_files[_RAW_KEY] = source
    ctx, _ = _make_ctx(settings, repo, storage, params=_imagery_params())

    update = ReprojectHandler().run(ctx)

    meta = update.meta_json or {}
    assert meta["sourceFrom"] == "cog"
    assert meta["sourceKey"] == _COG_KEY
    assert "warnings" not in meta
    assert storage.cog_download_requests == [_COG_KEY]
    assert storage.download_requests == []
    assert set(storage.uploaded) == {_TARGET_COG_KEY}
    assert repo.dataset_state(_SOURCE_ID).artifact_key == _COG_KEY


def test_imagery_reproject_cog_failure_falls_back_to_raw_with_warning(
    gdal_settings: Any, tmp_path: Path
) -> None:
    settings = gdal_settings
    repo, storage = _setup_imagery(cog_key=_COG_KEY)
    storage.raw_files[_RAW_KEY] = _make_source_tif(settings, tmp_path, bands=1)
    ctx, _ = _make_ctx(settings, repo, storage, params=_imagery_params())

    update = ReprojectHandler().run(ctx)

    meta = update.meta_json or {}
    assert meta["sourceFrom"] == "raw"
    assert meta["sourceKey"] == _RAW_KEY
    assert meta["warnings"] and any("gis-cog" in warning for warning in meta["warnings"])
    assert storage.cog_download_requests == [_COG_KEY]
    assert storage.download_requests == [_RAW_KEY]
    assert set(storage.uploaded) == {_TARGET_COG_KEY}
    # 源数据集仍声明原 cog/ 产物，未被修改。
    source = repo.dataset_state(_SOURCE_ID)
    assert source.artifact_key == _COG_KEY


@pytest.mark.parametrize(
    ("raw_key", "cog_key", "match"),
    [
        (None, None, "raw_key"),
        ("raw/imagery/source.zip", None, "不受支持"),
        ("raw/imagery/source.vrt", None, "不受支持"),
        ("raw/imagery/source.glb", None, "不受支持"),
        ("raw/imagery/source", None, "不受支持"),
        ("../evil.tif", None, "raw_key"),
        ("/vsi/foo.tif", None, "raw_key"),
        ("raw/imagery/source.zip", _COG_KEY, "不受支持"),
    ],
)
def test_imagery_reproject_rejects_missing_unsafe_or_unsupported_raw(
    gdal_settings: Any,
    tmp_path: Path,
    raw_key: str | None,
    cog_key: str | None,
    match: str,
) -> None:
    settings = gdal_settings
    repo, storage = _setup_imagery(raw_key=raw_key, cog_key=cog_key)
    ctx, _ = _make_ctx(settings, repo, storage, params=_imagery_params())

    with pytest.raises(HandlerError, match=match):
        ReprojectHandler().run(ctx)

    # 非法 raw 在下载前即被拒绝；zip/vrt 永远不会被下载或解包。
    assert storage.download_requests == []
    assert storage.uploaded == {}
    assert storage.upload_requests == []
    if cog_key is not None:
        assert storage.cog_download_requests == [cog_key]


def test_imagery_reproject_upload_failure_is_reported(gdal_settings: Any, tmp_path: Path) -> None:
    settings = gdal_settings
    repo, storage = _setup_imagery()
    storage.raw_files[_RAW_KEY] = _make_source_tif(settings, tmp_path, bands=1)
    storage.upload_error = RuntimeError("simulated upload outage")
    ctx, _ = _make_ctx(settings, repo, storage, params=_imagery_params())

    with pytest.raises(HandlerError, match="上传 COG 到 gis-cog 失败") as excinfo:
        ReprojectHandler().run(ctx)
    assert "simulated upload outage" in str(excinfo.value)
    assert storage.uploaded == {}


def test_imagery_reproject_honors_pre_canceled_event(gdal_settings: Any, tmp_path: Path) -> None:
    settings = gdal_settings
    repo, storage = _setup_imagery()
    storage.raw_files[_RAW_KEY] = _make_source_tif(settings, tmp_path, bands=1)
    event = threading.Event()
    event.set()
    ctx, _ = _make_ctx(settings, repo, storage, params=_imagery_params(), cancel_event=event)

    with pytest.raises(TaskCanceledError):
        ReprojectHandler().run(ctx)
    assert storage.download_requests == []
    assert storage.uploaded == {}


def test_imagery_reproject_stops_after_warp_when_canceled(
    gdal_settings: Any, tmp_path: Path
) -> None:
    settings = gdal_settings
    repo, storage = _setup_imagery()
    storage.raw_files[_RAW_KEY] = _make_source_tif(settings, tmp_path, bands=1)
    event = threading.Event()
    inner = GdalRunner(settings=settings, cancel_event=event)
    wrapper = _CancelAfterWarpRunner(inner, event)
    ctx, _ = _make_ctx(
        settings,
        repo,
        storage,
        params=_imagery_params(),
        runner=wrapper,
        cancel_event=event,
    )

    with pytest.raises(TaskCanceledError):
        ReprojectHandler().run(ctx)
    # 取消发生在 gdalwarp 完成后、生成/上传 COG 之前。
    assert [command[0] for command in wrapper.calls] == ["gdalwarp"]
    assert storage.uploaded == {}
    assert storage.upload_requests == []
    assert repo.dataset_state(_TARGET_ID).status == "processing"
