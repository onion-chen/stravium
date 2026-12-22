"""``contour`` 算子单元测试（默认不依赖 PostGIS / RustFS / RabbitMQ）。

- 参数校验：严格正整数 ID、有限正等高距、字段名白名单与保留字段、Mapping 约束。
- 命令构造：``gdal_contour -a/-i/-f`` 与 ``ogr2ogr`` 导入参数、口令只经环境变量、
  仅允许白名单表名。
- 真实 GDAL：用 AAIGrid 合成随行列变化的高程 DEM 并转 GeoTIFF，真实执行
  ``gdal_contour`` / ``ogrinfo``；仅用内存 Repository 拦截最后一步 PostgreSQL
  导入，验证生成的等高线 GeoJSON、目标表元数据与回写字段。
- 安全与失败路径：ZIP 安全解包（含路径穿越、无 DEM）、不支持/非法 raw_key、
  空等高线结果、gdal/导入失败包装、取消检查与目标字段完整性。
- Worker 往返：经由真实 ``JobProcessor`` 验证原子回写、进度与临时目录清理。
"""

from __future__ import annotations

import json
import threading
import zipfile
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
)
from gis_processor.handlers.contour import (
    CONTOUR_RASTER_SUFFIXES,
    ContourHandler,
    ContourParams,
    build_contour_command,
    build_contour_import_command,
    parse_contour_params,
    resolve_dem_raw_key,
)
from gis_processor.metrics import Metrics
from gis_processor.models import (
    Dataset,
    Job,
    JobMessage,
    VectorTableMetadata,
)
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

SOURCE_ID = 1
TARGET_ID = 2
SOURCE_KEY = "raw/source-dem.tif"
TARGET_KEY = "raw/copied-target-key.tif"
DEM_BBOX = (116.0, 39.0, 117.0, 40.0)

# ----------------------------------------------------------------------
# 测试辅助：DEM / ZIP / 上下文 / 假 runner
# ----------------------------------------------------------------------


def _write_varying_dem(bin_dir: Path, path: Path, *, width: int = 32, height: int = 32) -> Path:
    """用 AAIGrid 文本合成随行列变化的高程（0..~341 米）再转 GeoTIFF（EPSG:4326）。"""

    asc_path = path.with_suffix(".asc")
    header = [
        f"ncols {width}",
        f"nrows {height}",
        "xllcorner 116.0",
        "yllcorner 39.0",
        f"cellsize {1.0 / width:.10f}",
        "NODATA_value -9999",
    ]
    rows = [
        " ".join(f"{col * 8.0 + row * 3.0:.2f}" for col in range(width)) for row in range(height)
    ]
    asc_path.write_text("\n".join(header + rows) + "\n", encoding="ascii")
    run_gdal_tool(
        bin_dir,
        [
            "gdal_translate",
            "-of",
            "GTiff",
            "-a_srs",
            "EPSG:4326",
            str(asc_path),
            str(path),
        ],
    )
    return path


@pytest.fixture(scope="session")
def varying_dem(gdal_bin_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """会话级合成 DEM：高程随行列变化，interval=50 可稳定生成多条等高线。"""

    root = tmp_path_factory.mktemp("contour-varying-dem")
    return _write_varying_dem(gdal_bin_dir, root / "dem.tif")


def _write_zip(path: Path, entries: dict[str, Path | bytes]) -> Path:
    """把文件/字节写成 ZIP；成员名原样保留（可用于构造非法成员名）。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            if isinstance(content, bytes):
                archive.writestr(name, content)
            else:
                archive.write(content, arcname=name)
    return path


def _valid_params(
    *,
    source_id: int = SOURCE_ID,
    target_id: int = TARGET_ID,
    **overrides: Any,
) -> dict[str, Any]:
    return {
        "sourceDatasetId": source_id,
        "targetDatasetId": target_id,
        **overrides,
    }


def _add_datasets(
    repo: InMemoryRepository,
    *,
    source_category: str = "terrain",
    target_category: str = "vector",
    source_raw_key: str = SOURCE_KEY,
    target_raw_key: str = TARGET_KEY,
    source_cog_key: str = "terrain/1",
) -> None:
    """登记源 terrain（带 raw_key 与 terrain artifact）与派生目标 vector 数据集。"""

    repo.add_dataset(
        SOURCE_ID,
        category=source_category,
        raw_key=source_raw_key,
        status="ready",
        srid=4326,
        bbox=DEM_BBOX,
        cog_key=source_cog_key,
        meta_json={"kind": "terrain", "source": "unit-test"},
    )
    repo.add_dataset(
        TARGET_ID,
        category=target_category,
        raw_key=target_raw_key,
        status="processing",
        meta_json={"kind": "vector", "target": "unit-test"},
    )


def _make_ctx(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    job_id: int = 1,
    target_id: int = TARGET_ID,
    job_dataset_id: int | None = None,
    params: Any = None,
    runner: Any = None,
    cancel_event: threading.Event | None = None,
) -> tuple[JobContext, list[int]]:
    """直接构造 ``JobContext``：可注入假 runner、观察进度回调。"""

    dataset = repo.dataset_state(target_id)
    cancel = cancel_event if cancel_event is not None else threading.Event()
    if params is None:
        params = _valid_params(target_id=target_id)
    resolved_runner = (
        runner if runner is not None else GdalRunner(settings=settings, cancel_event=cancel)
    )
    job = Job(
        id=job_id,
        dataset_id=target_id if job_dataset_id is None else job_dataset_id,
        job_type="contour",
        queue="heavy",
        params_json=params,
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


class NoGdalRunner:
    """断言不被调用的 runner：任何 GDAL 调用都会让测试立即失败。"""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, args: Any, **kwargs: Any) -> CommandResult:
        del kwargs
        self.calls.append([str(item) for item in args])
        raise AssertionError(f"不应执行 GDAL 命令: {args}")


class RealContourImportRunner:
    """真实 GDAL 执行 gdal_contour/ogrinfo；仅拦截 PostgreSQL 导入并登记内存表元数据。

    这样既验证真实 ``gdal_contour`` 在合成 DEM 上生成的 GeoJSON，又无需真实 PostGIS；
    导入命令被完整记录，便于断言 ``-select`` / ``LAUNDER=NO`` / 口令环境变量等契约。
    """

    def __init__(
        self,
        real_runner: GdalRunner,
        repo: InMemoryRepository,
        *,
        bbox: tuple[float, float, float, float] = DEM_BBOX,
        include_elevation: bool = True,
        contour_error: Exception | None = None,
        import_error: Exception | None = None,
        after_contour: Any = None,
    ) -> None:
        self.real_runner = real_runner
        self.repo = repo
        self.bbox = bbox
        self.include_elevation = include_elevation
        self.contour_error = contour_error
        self.import_error = import_error
        self.after_contour = after_contour
        self.calls: list[dict[str, Any]] = []
        self.contours_at_import: bytes | None = None
        self.features: list[dict[str, Any]] = []
        self.import_extra_env: dict[str, str] | None = None
        self.imported_tables: list[str] = []

    def run(self, args: Any, **kwargs: Any) -> CommandResult:
        command = [str(item) for item in args]
        self.calls.append({"args": command, "extra_env": dict(kwargs.get("extra_env") or {})})
        tool = command[0]
        if tool == "gdal_contour" and self.contour_error is not None:
            raise self.contour_error
        if self._is_postgres_import(command):
            if self.import_error is not None:
                raise self.import_error
            self._register_target(command)
            return CommandResult(
                tool="ogr2ogr",
                args=tuple(command),
                returncode=0,
                stdout="",
                stderr="",
                duration_seconds=0.01,
            )
        result = self.real_runner.run(args, **kwargs)
        if tool == "gdal_contour" and self.after_contour is not None:
            self.after_contour()
        return result

    @staticmethod
    def _is_postgres_import(command: list[str]) -> bool:
        if command[0] != "ogr2ogr" or "-f" not in command:
            return False
        return command[command.index("-f") + 1] == "PostgreSQL"

    def _register_target(self, command: list[str]) -> None:
        """按导入命令构造与真实 PostGIS 表语义一致的内存元数据。"""

        target = command[command.index("-nln") + 1]
        contours_path = Path(command[-1])
        data = contours_path.read_bytes()
        self.contours_at_import = data
        self.import_extra_env = self.calls[-1]["extra_env"]
        # 产物为保留原始 DEM CRS 的 GeoPackage；用真实 ogr2ogr 读回 GeoJSON
        # 以检查要素/属性（直接 json.loads 二进制 .gpkg 会失败）。
        export_path = contours_path.with_name(f"{contours_path.stem}_export.geojson")
        self.real_runner.run(
            ["ogr2ogr", "-f", "GeoJSON", "-overwrite", str(export_path), str(contours_path)]
        )
        document = json.loads(export_path.read_text(encoding="utf-8"))
        self.features = list(document["features"])
        feature_count = len(self.features)
        selected = command[command.index("-select") + 1] if "-select" in command else None
        fields: list[dict[str, Any]] = [{"name": "ogc_fid", "type": "integer", "nullable": False}]
        if selected is not None and self.include_elevation:
            fields.append({"name": selected, "type": "double precision", "nullable": True})
        fields.append({"name": "geom", "type": "USER-DEFINED", "nullable": True})
        self.repo.vector_tables.add(target)
        self.repo.vector_metadata[target] = VectorTableMetadata(
            feature_count=feature_count,
            fields=tuple(fields),
            bbox=self.bbox,
        )
        self.imported_tables.append(target)

    def tool_names(self) -> list[str]:
        return [call["args"][0] for call in self.calls]


class _ImportInterceptingContourHandler(ContourHandler):
    """Worker 往返测试用：在真实 JobProcessor 创建的 runner 外再包一层导入拦截。"""

    def __init__(self, repo: InMemoryRepository, **kwargs: Any) -> None:
        self.repo = repo
        self.kwargs = kwargs

    def run(self, ctx: JobContext) -> Any:
        ctx.runner = RealContourImportRunner(ctx.runner, self.repo, **self.kwargs)
        return super().run(ctx)


def _run_through_worker(
    settings: Any,
    repo: InMemoryRepository,
    storage: FakeStorage,
    *,
    job_id: int = 1,
    target_id: int = TARGET_ID,
    handler: Any = None,
) -> JobOutcome:
    """经由真实 ``JobProcessor`` 执行算子（验证原子回写、进度与临时目录清理）。"""

    registry = HandlerRegistry()
    registry.register(handler if handler is not None else ContourHandler())
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )
    job = repo.job_state(job_id)
    return processor.handle_message(
        JobMessage(
            job_id=job_id,
            dataset_id=target_id,
            job_type=job.job_type,
            trace_id="trace-contour",
        ),
        queue=job.queue,
    )


# ----------------------------------------------------------------------
# 参数校验
# ----------------------------------------------------------------------


def test_parse_contour_params_defaults_and_valid_values() -> None:
    """缺省值、int 等高距、字段去空白与 outputName 忽略均符合控制面契约。"""

    parsed = parse_contour_params(
        {
            "sourceDatasetId": 60,
            "targetDatasetId": 61,
            "outputName": "区域 DEM 地形（等高线）",
        }
    )
    assert parsed == ContourParams(
        source_dataset_id=60,
        target_dataset_id=61,
        interval=50.0,
        elevation_field="elevation",
    )
    assert isinstance(parsed.interval, float)

    overridden = parse_contour_params(
        {
            "sourceDatasetId": 7,
            "targetDatasetId": 8,
            "interval": 25,
            "elevationField": "  Height_1  ",
            "outputName": 123,
        }
    )
    assert overridden == ContourParams(
        source_dataset_id=7,
        target_dataset_id=8,
        interval=25.0,
        elevation_field="Height_1",
    )
    assert isinstance(overridden.interval, float)

    explicit_none = parse_contour_params(
        {
            "sourceDatasetId": 1,
            "targetDatasetId": 2,
            "interval": None,
            "elevationField": None,
        }
    )
    assert explicit_none == ContourParams(1, 2, 50.0, "elevation")

    for interval in (50, 50.0, 0.25, 1e-06, 123456.789):
        value = parse_contour_params(
            {"sourceDatasetId": 1, "targetDatasetId": 2, "interval": interval}
        ).interval
        assert value == float(interval)
        assert isinstance(value, float)

    for field in ("elevation", "_Elev_09", "a" * 64):
        parsed_field = parse_contour_params(
            {"sourceDatasetId": 1, "targetDatasetId": 2, "elevationField": field}
        ).elevation_field
        assert parsed_field == field


@pytest.mark.parametrize(
    "params",
    [
        None,
        [],
        "contour",
        5,
        5.0,
        True,
        ["sourceDatasetId", 1],
        {"targetDatasetId": 2},
        {"sourceDatasetId": 1},
    ],
)
def test_parse_contour_params_rejects_non_mapping_and_missing_ids(params: Any) -> None:
    """非 JSON 对象、缺少 sourceDatasetId/targetDatasetId 一律抛 HandlerError。"""

    with pytest.raises(HandlerError, match="contour"):
        parse_contour_params(params)


@pytest.mark.parametrize(
    ("source_id", "target_id"),
    [
        (0, 2),
        (-1, 2),
        (True, 2),
        ("1", 2),
        (1.0, 2),
        (None, 2),
        (1, 0),
        (1, -5),
        (1, True),
        (1, "2"),
        (1, 2.0),
        (1, None),
        (2, 2),
    ],
)
def test_parse_contour_params_rejects_invalid_ids(source_id: Any, target_id: Any) -> None:
    """ID 必须为正整数（拒绝 bool/浮点/字符串/非正数），且源与目标不能相同。"""

    with pytest.raises(HandlerError, match=r"正整数|不能相同"):
        parse_contour_params({"sourceDatasetId": source_id, "targetDatasetId": target_id})


@pytest.mark.parametrize(
    "interval",
    [
        "50",
        "50.0",
        "",
        True,
        False,
        0,
        0.0,
        -1,
        -0.25,
        float("nan"),
        float("inf"),
        float("-inf"),
        [50],
        {"value": 50},
        1 + 2j,
        10**400,
    ],
)
def test_parse_contour_params_rejects_invalid_interval(interval: Any) -> None:
    """等高距严格为有限的 int/float 且 > 0：字符串/bool/NaN/Inf/非正数均拒绝。"""

    with pytest.raises(HandlerError, match="interval"):
        parse_contour_params({"sourceDatasetId": 1, "targetDatasetId": 2, "interval": interval})


@pytest.mark.parametrize(
    "field",
    [
        "",
        "   ",
        "\t\n",
        123,
        1.5,
        True,
        [],
        {},
        "-elevation",
        "1elevation",
        "elev ation",
        "elevation-field",
        "elevation.field",
        "elevation;DROP TABLE",
        "elevation\nvalue",
        "élevation",
        "a" * 65,
        "id",
        "ID",
        "Id",
        "ogc_fid",
        "OGC_FID",
        "geom",
        "GEOM",
    ],
)
def test_parse_contour_params_rejects_invalid_elevation_field(field: Any) -> None:
    """字段名必须为字符串、匹配白名单且不使用保留字段（id/ogc_fid/geom）。"""

    with pytest.raises(HandlerError, match="elevationField"):
        parse_contour_params({"sourceDatasetId": 1, "targetDatasetId": 2, "elevationField": field})


@pytest.mark.parametrize(
    ("raw_key", "suffix"),
    [
        ("raw/dem.tif", ".tif"),
        ("raw/dem.tiff", ".tiff"),
        ("raw/dem.img", ".img"),
        ("raw/dem.jp2", ".jp2"),
        ("raw/dem.j2k", ".j2k"),
        ("raw/dem.vrt", ".vrt"),
        ("raw/DEM.TIF", ".tif"),
        ("raw/dem.zip", ".zip"),
    ],
)
def test_resolve_dem_raw_key_accepts_supported_dem_types(raw_key: str, suffix: str) -> None:
    """常见栅格扩展名（含 .j2k）与 .zip 均可作为源 DEM 的 raw_key。"""

    assert resolve_dem_raw_key(Dataset(id=1, raw_key=raw_key)) == (raw_key, suffix)
    assert suffix == ".zip" or suffix in CONTOUR_RASTER_SUFFIXES


# ----------------------------------------------------------------------
# 命令构造（纯函数）
# ----------------------------------------------------------------------


def test_contour_command_builder_produces_safe_argv(tmp_path: Path) -> None:
    """gdal_contour 参数固定为 -a 字段 -i 等高距 -of GPKG；非法值在构造期拒绝。"""

    source = tmp_path / "source dem.tif"
    output = tmp_path / "contours.gpkg"
    command = build_contour_command(
        source=source,
        output=output,
        interval=50,
        elevation_field="Height_1",
    )
    assert command == [
        "gdal_contour",
        "-a",
        "Height_1",
        "-i",
        "50.0",
        "-of",
        "GPKG",
        str(source),
        str(output),
    ]
    fractional = build_contour_command(
        source=source,
        output=output,
        interval=0.25,
        elevation_field="elevation",
    )
    assert fractional[fractional.index("-i") + 1] == "0.25"
    assert fractional[fractional.index("-a") + 1] == "elevation"

    for bad_interval in (0, -1, float("nan"), float("inf"), True, "50"):
        with pytest.raises(HandlerError, match="interval"):
            build_contour_command(
                source=source,
                output=output,
                interval=bad_interval,
                elevation_field="elevation",
            )
    for bad_field in ("bad field", "-x", "1x", "x;drop", "geom", "ID"):
        with pytest.raises(HandlerError, match="elevationField"):
            build_contour_command(
                source=source,
                output=output,
                interval=50.0,
                elevation_field=bad_field,
            )


def test_contour_import_command_builder_uses_whitelist_and_env_password(tmp_path: Path) -> None:
    """导入命令：4326、通用 geometry、白名单表名、仅高程字段、LAUNDER=NO、口令不入 argv。"""

    conninfo = "PG:host='127.0.0.1' port='5432' dbname='unit-test' user='unit' sslmode='prefer'"
    contours = tmp_path / "contours.geojson"
    command = build_contour_import_command(
        conninfo=conninfo,
        target_dataset_id=42,
        contours=contours,
        elevation_field="Height_1",
    )
    assert command[:3] == ["ogr2ogr", "-f", "PostgreSQL"]
    assert command[command.index("-t_srs") + 1] == "EPSG:4326"
    assert command[command.index("-nlt") + 1] == "GEOMETRY"
    assert command[command.index("-nln") + 1] == "gis_data.layer_42"
    assert command[command.index("-select") + 1] == "Height_1"
    lco_values = [command[i + 1] for i, token in enumerate(command) if token == "-lco"]
    assert lco_values == [
        "GEOMETRY_NAME=geom",
        "SPATIAL_INDEX=GIST",
        "LAUNDER=NO",
    ]
    assert "-overwrite" in command
    assert command[-2:] == [conninfo, str(contours)]
    assert "unit-secret" not in " ".join(command)
    assert "password" not in " ".join(command).lower()

    for bad_field in ("bad field", "geom", "id", "ogc_fid", "-elev"):
        with pytest.raises(HandlerError, match="elevationField"):
            build_contour_import_command(
                conninfo=conninfo,
                target_dataset_id=42,
                contours=contours,
                elevation_field=bad_field,
            )
    for bad_id in (0, -1, True, "42"):
        with pytest.raises(ValueError, match="dataset_id"):
            build_contour_import_command(
                conninfo=conninfo,
                target_dataset_id=bad_id,
                contours=contours,
                elevation_field="elevation",
            )


# ----------------------------------------------------------------------
# 校验先于下载 / GDAL / 入库
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"sourceDatasetId": 1},
        {"targetDatasetId": 2},
        {"sourceDatasetId": 1, "targetDatasetId": 2, "interval": "50"},
        {"sourceDatasetId": 1, "targetDatasetId": 2, "interval": 0},
        {"sourceDatasetId": 1, "targetDatasetId": 2, "interval": float("nan")},
        {"sourceDatasetId": 1, "targetDatasetId": 2, "elevationField": "bad field"},
        {"sourceDatasetId": 1, "targetDatasetId": 2, "elevationField": "geom"},
        {"sourceDatasetId": 2, "targetDatasetId": 2},
        {"sourceDatasetId": "1", "targetDatasetId": 2},
        [],
        "contour",
    ],
)
def test_handler_rejects_invalid_params_before_storage_and_gdal(
    tmp_path: Path, params: Any
) -> None:
    """非法 params 必须在任何对象存储访问、GDAL 调用或目标表写入之前失败。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    _add_datasets(repo)
    storage = FakeStorage()
    runner = NoGdalRunner()
    ctx, progress = _make_ctx(settings, repo, storage, params=params, runner=runner)

    with pytest.raises(HandlerError, match="contour"):
        ContourHandler().run(ctx)

    assert storage.download_requests == []
    assert storage.cog_download_requests == []
    assert runner.calls == []
    assert repo.vector_tables == set()
    assert repo.vector_metadata == {}
    assert progress == []


def test_handler_rejects_target_mismatch_wrong_kinds_and_missing_source(tmp_path: Path) -> None:
    """目标 ID 不一致、源/目标类别不符、源数据集缺失均在下载前报错。"""

    settings = make_settings(tmp_path)
    storage = FakeStorage()
    runner = NoGdalRunner()

    def run_and_expect_error(repo: InMemoryRepository, **ctx_kwargs: Any) -> None:
        ctx, progress = _make_ctx(settings, repo, storage, runner=runner, **ctx_kwargs)
        with pytest.raises(HandlerError):
            ContourHandler().run(ctx)
        assert progress == []

    # targetDatasetId 与当前上下文数据集不一致
    repo = InMemoryRepository()
    _add_datasets(repo)
    run_and_expect_error(repo, params=_valid_params(target_id=999))
    repo = InMemoryRepository()
    _add_datasets(repo)
    run_and_expect_error(repo, job_dataset_id=999)

    # 目标类别必须是 vector（不是 terrain/imagery/model_3d）
    for target_category in ("terrain", "imagery", "model_3d"):
        repo = InMemoryRepository()
        _add_datasets(repo, target_category=target_category)
        run_and_expect_error(repo)

    # 源类别必须是 terrain
    for source_category in ("vector", "imagery", "model_3d"):
        repo = InMemoryRepository()
        _add_datasets(repo, source_category=source_category)
        run_and_expect_error(repo)

    # 源数据集不存在
    repo = InMemoryRepository()
    _add_datasets(repo)
    repo.datasets.pop(SOURCE_ID)
    run_and_expect_error(repo)

    assert storage.download_requests == []
    assert storage.cog_download_requests == []
    assert runner.calls == []


@pytest.mark.parametrize(
    "raw_key",
    [
        None,
        "",
        "   ",
        "/vsicurl/http://evil.example/dem.tif",
        "vsis3/gis-raw/dem.tif",
        "https://evil.example/dem.tif",
        "raw/../dem.tif",
        "raw\\dem.tif",
        "raw/dem.shp",
        "raw/dem.geojson",
        "raw/dem.tar",
        "raw/dem.tar.gz",
        "raw/dem.7z",
        "raw/dem.txt",
        "raw/dem",
    ],
)
def test_handler_rejects_missing_unsafe_or_unsupported_source_key(
    tmp_path: Path, raw_key: Any
) -> None:
    """源 raw_key 缺失、URL/vsi/穿越或非栅格/非 ZIP 类型必须在下载前失败（不回退 artifact）。"""

    settings = make_settings(tmp_path)
    repo = InMemoryRepository()
    _add_datasets(repo)
    repo.datasets[SOURCE_ID].raw_key = raw_key
    storage = FakeStorage()
    runner = NoGdalRunner()
    ctx, progress = _make_ctx(settings, repo, storage, runner=runner)

    with pytest.raises(HandlerError) as excinfo:
        ContourHandler().run(ctx)

    message = str(excinfo.value)
    assert "DEM" in message or "raw_key" in message
    assert "contour" in message
    assert storage.download_requests == []
    assert storage.cog_download_requests == []
    assert runner.calls == []
    assert repo.vector_tables == set()
    assert progress == []


# ----------------------------------------------------------------------
# 真实 GDAL：合成 DEM → 等高线 → 假导入（内存表）
# ----------------------------------------------------------------------


def test_contour_handler_real_gdal_extracts_contours_and_imports_target(
    tmp_path: Path, gdal_settings: Any, varying_dem: Path
) -> None:
    """真实 gdal_contour/ogrinfo + 拦截导入：验证 GeoJSON、目标表约定、元数据与源只读。"""

    repo = InMemoryRepository()
    _add_datasets(repo)
    source_before = repo.dataset_state(SOURCE_ID)
    storage = FakeStorage({SOURCE_KEY: varying_dem})
    runner = RealContourImportRunner(GdalRunner(settings=gdal_settings), repo, bbox=DEM_BBOX)
    ctx, progress = _make_ctx(gdal_settings, repo, storage, runner=runner)

    update = ContourHandler().run(ctx)

    # 1) 命令序列与源下载：只从 gis-raw 取源 raw_key，不碰目标 raw_key / terrain artifact
    assert runner.tool_names() == ["gdal_contour", "ogrinfo", "ogr2ogr"]
    assert storage.download_requests == [SOURCE_KEY]
    assert storage.cog_download_requests == []
    assert storage.uploaded == {}
    assert (ctx.input_dir / "source.tif").is_file()

    contour_command = runner.calls[0]["args"]
    assert contour_command[:7] == [
        "gdal_contour",
        "-a",
        "elevation",
        "-i",
        "50.0",
        "-of",
        "GPKG",
    ]
    assert contour_command[-2:] == [
        str(ctx.input_dir / "source.tif"),
        str(ctx.scratch_dir / "contours.gpkg"),
    ]
    assert runner.calls[0]["extra_env"] == {}
    assert runner.calls[1]["args"] == [
        "ogrinfo",
        "-json",
        "-so",
        "-al",
        str(ctx.scratch_dir / "contours.gpkg"),
    ]
    assert runner.calls[1]["extra_env"] == {}

    # 2) 真实 gdal_contour 输出：非空等高线、50 的整数倍高程、LineString、范围正确
    assert runner.contours_at_import is not None
    features = runner.features
    assert features
    assert len(features) >= 5
    elevations = sorted({float(feature["properties"]["elevation"]) for feature in features})
    assert len(elevations) >= 5
    assert all(abs(value / 50.0 - round(value / 50.0)) < 1e-9 for value in elevations)
    assert all(feature["geometry"]["type"] == "LineString" for feature in features)
    coordinate_count = 0
    for feature in features:
        for x, y in feature["geometry"]["coordinates"]:
            coordinate_count += 1
            assert 116.0 - 1e-9 <= x <= 117.0 + 1e-9
            assert 39.0 - 1e-9 <= y <= 40.0 + 1e-9
    assert coordinate_count > 0

    # 3) 导入命令：白名单目标表、4326、GEOMETRY、仅高程字段、GIST、口令经环境变量
    import_command = runner.calls[2]["args"]
    assert import_command[:3] == ["ogr2ogr", "-f", "PostgreSQL"]
    assert import_command[import_command.index("-t_srs") + 1] == "EPSG:4326"
    assert import_command[import_command.index("-nlt") + 1] == "GEOMETRY"
    assert import_command[import_command.index("-nln") + 1] == "gis_data.layer_2"
    assert import_command[import_command.index("-select") + 1] == "elevation"
    lco_values = [
        import_command[i + 1] for i, token in enumerate(import_command) if token == "-lco"
    ]
    assert lco_values == [
        "GEOMETRY_NAME=geom",
        "SPATIAL_INDEX=GIST",
        "LAUNDER=NO",
    ]
    assert "-overwrite" in import_command
    assert import_command[-2:] == [
        ctx.postgres_ogr_conninfo(),
        str(ctx.scratch_dir / "contours.gpkg"),
    ]
    assert "unit-secret" not in " ".join(import_command)
    assert runner.calls[2]["extra_env"] == {"PGPASSWORD": "unit-secret"}
    assert runner.import_extra_env == {"PGPASSWORD": "unit-secret"}
    assert runner.imported_tables == ["gis_data.layer_2"]

    # 4) DatasetUpdate 与 meta
    table_meta = repo.vector_metadata["gis_data.layer_2"]
    assert update.status == "ready"
    assert update.table_name == "gis_data.layer_2"
    assert update.srid == 4326
    assert update.bbox == DEM_BBOX
    assert update.artifact_key is None and update.cog_key is None
    meta = update.meta_json
    assert meta["kind"] == "vector"
    assert meta["generator"] == "contour"
    assert meta["sourceDatasetId"] == SOURCE_ID
    assert meta["targetDatasetId"] == TARGET_ID
    assert meta["sourceKey"] == SOURCE_KEY
    assert meta["sourceFrom"] == "raw"
    assert meta["interval"] == 50.0
    assert isinstance(meta["interval"], float)
    assert meta["elevationField"] == "elevation"
    assert meta["featureCount"] == len(features) == table_meta.feature_count
    assert meta["fields"] == [{"name": "elevation", "type": "double precision", "nullable": True}]
    assert meta["bboxWgs84"] == list(DEM_BBOX)
    assert meta["geometryType"] == "LineString"
    assert "sourceTable" not in meta

    # 5) 源数据集只读；只有目标白名单表被写入；进度严格为约定序列
    assert repo.dataset_state(SOURCE_ID) == source_before
    assert repo.dataset_state(TARGET_ID).status == "processing"
    assert repo.vector_tables == {"gis_data.layer_2"}
    assert progress == [5, 15, 30, 50, 75, 85, 94]


def test_contour_handler_preserves_custom_elevation_field_and_interval(
    tmp_path: Path, gdal_settings: Any, varying_dem: Path
) -> None:
    """自定义 elevationField（混合大小写）与 interval 原样落库，只保留该业务字段。"""

    repo = InMemoryRepository()
    _add_datasets(repo)
    storage = FakeStorage({SOURCE_KEY: varying_dem})
    runner = RealContourImportRunner(GdalRunner(settings=gdal_settings), repo, bbox=DEM_BBOX)
    ctx, _ = _make_ctx(
        gdal_settings,
        repo,
        storage,
        runner=runner,
        params=_valid_params(interval=75, elevationField=" MyElev_1 "),
    )

    update = ContourHandler().run(ctx)

    contour_command = runner.calls[0]["args"]
    assert contour_command[contour_command.index("-a") + 1] == "MyElev_1"
    assert contour_command[contour_command.index("-i") + 1] == "75.0"
    assert runner.contours_at_import is not None
    features = runner.features
    assert features
    elevations = {float(feature["properties"]["MyElev_1"]) for feature in features}
    assert len(elevations) >= 3
    assert all(abs(value / 75.0 - round(value / 75.0)) < 1e-9 for value in elevations)
    assert all("MyElev_1" in feature["properties"] for feature in features)

    import_command = runner.calls[2]["args"]
    assert import_command[import_command.index("-select") + 1] == "MyElev_1"
    assert import_command[import_command.index("-nln") + 1] == "gis_data.layer_2"
    assert update.meta_json["elevationField"] == "MyElev_1"
    assert update.meta_json["interval"] == 75.0
    assert update.meta_json["fields"] == [
        {"name": "MyElev_1", "type": "double precision", "nullable": True}
    ]
    assert update.meta_json["geometryType"] == "LineString"


def test_contour_handler_empty_contours_raise_clear_error_without_import(
    tmp_path: Path, gdal_settings: Any, gdal_bin_dir: Path
) -> None:
    """常量 DEM 无等高线：gdal_contour 输出空 FeatureCollection 时明确失败且不导入空表。"""

    flat_dem = create_geotiff(
        gdal_bin_dir,
        tmp_path / "flat.tif",
        width=16,
        height=16,
        bounds=(116.0, 40.0, 117.0, 39.0),
    )
    repo = InMemoryRepository()
    _add_datasets(repo)
    storage = FakeStorage({SOURCE_KEY: flat_dem})
    runner = RealContourImportRunner(GdalRunner(settings=gdal_settings), repo, bbox=DEM_BBOX)
    ctx, progress = _make_ctx(gdal_settings, repo, storage, runner=runner)

    with pytest.raises(HandlerError, match="未生成任何等高线"):
        ContourHandler().run(ctx)

    assert runner.tool_names() == ["gdal_contour", "ogrinfo"]
    assert runner.imported_tables == []
    assert repo.vector_tables == set()
    assert repo.vector_metadata == {}
    assert repo.dataset_state(TARGET_ID).status == "processing"
    assert storage.download_requests == [SOURCE_KEY]
    assert progress == [5, 15, 30]


def test_contour_handler_extracts_dem_from_zip_archive(
    tmp_path: Path, gdal_settings: Any, varying_dem: Path
) -> None:
    """源 raw_key 为 .zip 时安全解包并定位嵌套 DEM，再执行真实等高线提取。"""

    archive = _write_zip(
        tmp_path / "dem-bundle.zip",
        {"bundle/nested/dem.tif": varying_dem, "bundle/readme.txt": b"not a raster"},
    )
    repo = InMemoryRepository()
    _add_datasets(repo, source_raw_key="raw/dem-bundle.zip", target_raw_key="raw/dem-bundle.zip")
    storage = FakeStorage({"raw/dem-bundle.zip": archive})
    runner = RealContourImportRunner(GdalRunner(settings=gdal_settings), repo, bbox=DEM_BBOX)
    ctx, progress = _make_ctx(gdal_settings, repo, storage, runner=runner)

    update = ContourHandler().run(ctx)

    assert runner.tool_names() == ["gdal_contour", "ogrinfo", "ogr2ogr"]
    contour_command = runner.calls[0]["args"]
    extracted_source = Path(contour_command[-2])
    assert extracted_source.is_file()
    assert extracted_source.is_relative_to(ctx.input_dir / "extracted")
    assert extracted_source.name == "dem.tif"
    assert update.status == "ready"
    assert update.table_name == "gis_data.layer_2"
    assert update.meta_json["sourceKey"] == "raw/dem-bundle.zip"
    assert update.meta_json["sourceFrom"] == "raw"
    assert update.meta_json["elevationField"] == "elevation"
    assert update.meta_json["featureCount"] >= 5
    assert update.meta_json["geometryType"] == "LineString"
    assert storage.download_requests == ["raw/dem-bundle.zip"]
    assert storage.cog_download_requests == []
    assert repo.vector_tables == {"gis_data.layer_2"}
    assert progress == [5, 15, 30, 50, 75, 85, 94]


def test_contour_handler_rejects_zip_without_dem_and_unsafe_zip_members(
    tmp_path: Path, gdal_settings: Any, varying_dem: Path
) -> None:
    """无栅格的 ZIP 与含路径穿越成员的 ZIP 均在 GDAL 执行前失败，且不写出解压目录之外。"""

    settings = gdal_settings

    no_dem = _write_zip(tmp_path / "no-dem.zip", {"notes/readme.txt": b"nothing here"})
    repo = InMemoryRepository()
    _add_datasets(repo, source_raw_key="raw/no-dem.zip")
    storage = FakeStorage({"raw/no-dem.zip": no_dem})
    runner = RealContourImportRunner(GdalRunner(settings=settings), repo)
    ctx, progress = _make_ctx(settings, repo, storage, runner=runner)

    with pytest.raises(HandlerError, match="未找到受支持的 DEM 栅格"):
        ContourHandler().run(ctx)
    assert runner.calls == []
    assert repo.vector_tables == set()
    assert progress == [5, 15]

    traversal = tmp_path / "traversal.zip"
    with zipfile.ZipFile(traversal, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("../escape.tif", varying_dem.read_bytes())
    repo2 = InMemoryRepository()
    _add_datasets(repo2, source_raw_key="raw/traversal.zip")
    storage2 = FakeStorage({"raw/traversal.zip": traversal})
    runner2 = RealContourImportRunner(GdalRunner(settings=settings), repo2)
    ctx2, progress2 = _make_ctx(settings, repo2, storage2, runner=runner2)

    with pytest.raises(HandlerError, match=r"ZIP|压缩包"):
        ContourHandler().run(ctx2)
    assert runner2.calls == []
    assert repo2.vector_tables == set()
    assert progress2 == [5, 15]
    assert not (ctx2.input_dir / "escape.tif").exists()
    assert not (ctx2.input_dir.parent / "escape.tif").exists()
    assert not (ctx2.input_dir.parent.parent / "escape.tif").exists()


def test_contour_handler_wraps_gdal_and_import_errors(
    tmp_path: Path, gdal_settings: Any, varying_dem: Path
) -> None:
    """gdal_contour 与 ogr2ogr 失败都包装为带上下文的 HandlerError，且不登记目标表。"""

    # gdal_contour 非零退出
    repo = InMemoryRepository()
    _add_datasets(repo)
    storage = FakeStorage({SOURCE_KEY: varying_dem})
    contour_error = GdalCommandError(
        tool="gdal_contour", returncode=1, stderr="synthetic contour failure"
    )
    runner = RealContourImportRunner(
        GdalRunner(settings=gdal_settings), repo, contour_error=contour_error
    )
    ctx, progress = _make_ctx(gdal_settings, repo, storage, runner=runner)
    with pytest.raises(HandlerError, match="gdal_contour 提取等高线失败") as excinfo:
        ContourHandler().run(ctx)
    assert "synthetic contour failure" in str(excinfo.value)
    assert runner.imported_tables == []
    assert repo.vector_tables == set()
    assert progress == [5, 15, 30]

    # 导入到 PostGIS 失败
    repo2 = InMemoryRepository()
    _add_datasets(repo2)
    storage2 = FakeStorage({SOURCE_KEY: varying_dem})
    import_error = GdalCommandError(tool="ogr2ogr", returncode=1, stderr="synthetic import failure")
    runner2 = RealContourImportRunner(
        GdalRunner(settings=gdal_settings), repo2, import_error=import_error
    )
    ctx2, progress2 = _make_ctx(gdal_settings, repo2, storage2, runner=runner2)
    with pytest.raises(
        HandlerError, match=r"导入等高线到 PostGIS 目标表 gis_data\.layer_2 失败"
    ) as info:
        ContourHandler().run(ctx2)
    assert "synthetic import failure" in str(info.value)
    assert runner2.imported_tables == []
    assert repo2.vector_tables == set()
    assert repo2.vector_metadata == {}
    assert progress2 == [5, 15, 30, 50]


def test_contour_handler_cancellation_paths(
    tmp_path: Path, gdal_settings: Any, varying_dem: Path
) -> None:
    """预取消、等高线生成后取消、runner 抛出取消异常三种路径都及时中止且不导入。"""

    settings = gdal_settings

    # 预取消：不访问存储、不执行 GDAL、不上报进度
    repo = InMemoryRepository()
    _add_datasets(repo)
    cancel = threading.Event()
    cancel.set()
    storage = FakeStorage({SOURCE_KEY: varying_dem})
    runner = NoGdalRunner()
    ctx, progress = _make_ctx(settings, repo, storage, runner=runner, cancel_event=cancel)
    with pytest.raises(TaskCanceledError):
        ContourHandler().run(ctx)
    assert storage.download_requests == []
    assert runner.calls == []
    assert progress == []

    # gdal_contour 成功后取消：不得继续 ogrinfo 或导入
    repo2 = InMemoryRepository()
    _add_datasets(repo2)
    cancel2 = threading.Event()
    storage2 = FakeStorage({SOURCE_KEY: varying_dem})
    runner2 = RealContourImportRunner(
        GdalRunner(settings=settings, cancel_event=cancel2),
        repo2,
        after_contour=cancel2.set,
    )
    ctx2, progress2 = _make_ctx(settings, repo2, storage2, runner=runner2, cancel_event=cancel2)
    with pytest.raises(TaskCanceledError):
        ContourHandler().run(ctx2)
    assert runner2.tool_names() == ["gdal_contour"]
    assert runner2.imported_tables == []
    assert repo2.vector_tables == set()
    assert progress2 == [5, 15, 30]

    # runner 内部抛出取消异常：必须原样传播，不被包装成普通 HandlerError
    repo3 = InMemoryRepository()
    _add_datasets(repo3)
    storage3 = FakeStorage({SOURCE_KEY: varying_dem})
    runner3 = RealContourImportRunner(
        GdalRunner(settings=settings),
        repo3,
        contour_error=TaskCanceledError("gdal_contour 被取消"),
    )
    ctx3, _ = _make_ctx(settings, repo3, storage3, runner=runner3)
    with pytest.raises(TaskCanceledError):
        ContourHandler().run(ctx3)
    assert runner3.imported_tables == []
    assert repo3.vector_tables == set()


def test_contour_handler_rejects_target_metadata_without_elevation_field(
    tmp_path: Path, gdal_settings: Any, varying_dem: Path
) -> None:
    """导入后目标表缺少请求的高程字段时必须报错（字段名完整性校验）。"""

    repo = InMemoryRepository()
    _add_datasets(repo)
    storage = FakeStorage({SOURCE_KEY: varying_dem})
    runner = RealContourImportRunner(
        GdalRunner(settings=gdal_settings), repo, include_elevation=False
    )
    ctx, progress = _make_ctx(gdal_settings, repo, storage, runner=runner)

    with pytest.raises(HandlerError, match="缺少高程字段 'elevation'"):
        ContourHandler().run(ctx)

    assert runner.imported_tables == ["gis_data.layer_2"]
    assert progress == [5, 15, 30, 50, 75]


# ----------------------------------------------------------------------
# Worker 往返（原子回写）
# ----------------------------------------------------------------------


def test_contour_handler_runs_through_worker_and_writes_ready_target(
    tmp_path: Path, gdal_settings: Any, varying_dem: Path
) -> None:
    """经真实 JobProcessor 执行：目标回写 ready/table/bbox/meta，源只读，任务目录被清理。"""

    settings = gdal_settings
    repo = InMemoryRepository()
    _add_datasets(repo)
    source_before = repo.dataset_state(SOURCE_ID)
    storage = FakeStorage({SOURCE_KEY: varying_dem})
    repo.add_job(
        1,
        dataset_id=TARGET_ID,
        job_type="contour",
        queue="heavy",
        params_json=_valid_params(),
    )
    handler = _ImportInterceptingContourHandler(repo, bbox=DEM_BBOX)

    outcome = _run_through_worker(settings, repo, storage, handler=handler)

    assert outcome == JobOutcome.SUCCEEDED
    target = repo.dataset_state(TARGET_ID)
    table_meta = repo.vector_metadata["gis_data.layer_2"]
    assert target.status == "ready"
    assert target.table_name == "gis_data.layer_2"
    assert target.srid == 4326
    assert target.bbox == DEM_BBOX
    assert target.artifact_key is None
    assert target.meta_json["kind"] == "vector"
    assert target.meta_json["generator"] == "contour"
    assert target.meta_json["sourceDatasetId"] == SOURCE_ID
    assert target.meta_json["targetDatasetId"] == TARGET_ID
    assert target.meta_json["featureCount"] == table_meta.feature_count
    assert target.meta_json["bboxWgs84"] == list(DEM_BBOX)
    assert target.meta_json["fields"] == [
        {"name": "elevation", "type": "double precision", "nullable": True}
    ]
    assert repo.dataset_state(SOURCE_ID) == source_before
    assert repo.vector_tables == {"gis_data.layer_2"}
    job = repo.job_state(1)
    assert job.status == "succeeded"
    assert job.progress == 100
    assert storage.download_requests == [SOURCE_KEY]
    assert storage.cog_download_requests == []
    assert storage.uploaded == {}
    assert not (settings.work_dir / "job_1").exists()
