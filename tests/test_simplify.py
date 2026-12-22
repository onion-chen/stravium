"""``simplify`` 算子单元测试（不依赖外部 PostGIS / RustFS / RabbitMQ / GDAL）。

- 参数校验：``sourceDatasetId`` / ``targetDatasetId`` 正整数、``tolerance`` 严格
  有限正数（默认 0.0001）、``preserveTopology`` 严格 bool（默认 True）、
  ``outputName`` 忽略、``params`` 必须为 Mapping。
- Handler 成功路径：通过内存 Repository 记录 ``simplify_vector_table`` 调用，
  验证目标元数据回读（featureCount / 字段过滤 / bbox）、``ST_Simplify`` 与
  ``ST_SimplifyPreserveTopology`` 方法名、源表与源数据集只读、进度与日志。
- 失败与取消：目标不一致、非 vector 数据集、源数据集/源表缺失、Repository
  异常包装为 ``HandlerError``、旧 Repository 能力缺失、变更前后取消检查。
- Worker 流水线：真实 ``JobProcessor`` 原子回写目标数据集并清理任务临时目录。
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from support import FakeStorage, InMemoryRepository, make_settings

from gis_processor.handlers.base import (
    GdalRunner,
    HandlerError,
    HandlerRegistry,
    JobContext,
    TaskCanceledError,
)
from gis_processor.handlers.simplify import (
    DEFAULT_SIMPLIFY_TOLERANCE,
    METHOD_PRESERVE_TOPOLOGY,
    METHOD_SIMPLIFY,
    SIMPLIFY_TABLE_SRID,
    SimplifyHandler,
    SimplifySpec,
    parse_simplify_params,
)
from gis_processor.metrics import Metrics
from gis_processor.models import Job, JobMessage, VectorTableMetadata, spatial_table_name
from gis_processor.worker import JobOutcome, JobProcessor, ShutdownController

SOURCE_ID = 1
TARGET_ID = 2
SOURCE_TABLE = spatial_table_name(SOURCE_ID)
TARGET_TABLE = spatial_table_name(TARGET_ID)
TARGET_BBOX = (100.25, 30.25, 104.75, 34.75)
# 这些类别都必须被 simplify 拒绝（仅接受 vector）。
NON_VECTOR_CATEGORIES = ["imagery", "terrain", "model_3d", "three_model", "gravity_field"]
_UNSET = object()


# ----------------------------------------------------------------------
# 测试辅助
# ----------------------------------------------------------------------


def _metadata(
    *,
    feature_count: int = 4,
    bbox: tuple[float, float, float, float] | None = (100.0, 30.0, 105.0, 35.0),
    extra_field: bool = False,
) -> VectorTableMetadata:
    """构造表元数据，默认包含系统列 ``ogc_fid`` / ``geom`` 以便验证过滤。"""

    fields: list[dict[str, Any]] = [
        {"name": "name", "type": "text", "nullable": True},
        {"name": "pop", "type": "integer", "nullable": True},
    ]
    if extra_field:
        fields.append({"name": "area", "type": "double precision", "nullable": True})
    fields.extend(
        [
            {"name": "ogc_fid", "type": "integer", "nullable": False},
            {"name": "geom", "type": "geometry", "nullable": True},
        ]
    )
    return VectorTableMetadata(feature_count=feature_count, fields=tuple(fields), bbox=bbox)


def _target_business_fields() -> list[dict[str, Any]]:
    """目标表元数据过滤系统列后的业务字段（与 ``_metadata(extra_field=True)`` 对应）。"""

    return [
        {"name": "name", "type": "text", "nullable": True},
        {"name": "pop", "type": "integer", "nullable": True},
        {"name": "area", "type": "double precision", "nullable": True},
    ]


def _populate_repo(
    repo: InMemoryRepository,
    *,
    source_category: str = "vector",
    target_category: str = "vector",
    source_status: str = "ready",
    target_status: str = "processing",
    source_srid: int | None = 4326,
    register_source_table: bool = True,
    register_source_metadata: bool = True,
    register_target_metadata: bool = True,
    source_metadata: VectorTableMetadata | None = None,
    target_metadata: VectorTableMetadata | None = None,
) -> InMemoryRepository:
    """准备源/目标数据集、源表与表元数据（目标表本身尚不存在）。"""

    if source_metadata is None:
        source_metadata = _metadata(feature_count=12, bbox=(99.0, 29.0, 106.0, 36.0))
    if target_metadata is None:
        target_metadata = _metadata(feature_count=4, bbox=TARGET_BBOX, extra_field=True)
    repo.add_dataset(
        SOURCE_ID,
        category=source_category,
        status=source_status,
        srid=source_srid,
        table_name=SOURCE_TABLE if register_source_table else None,
    )
    repo.add_dataset(
        TARGET_ID,
        category=target_category,
        status=target_status,
        raw_key="raw/source.geojson",
    )
    if register_source_table:
        repo.vector_tables.add(SOURCE_TABLE)
    if register_source_metadata:
        repo.vector_metadata[SOURCE_TABLE] = source_metadata
    if register_target_metadata:
        repo.vector_metadata[TARGET_TABLE] = target_metadata
    return repo


def _build_repo(repo: InMemoryRepository | None = None, **kwargs: Any) -> InMemoryRepository:
    """新建（或填充传入的）内存 Repository。"""

    return _populate_repo(repo if repo is not None else InMemoryRepository(), **kwargs)


def _default_params(**overrides: Any) -> dict[str, Any]:
    """合法的最小参数集，可覆盖任意字段。"""

    params: dict[str, Any] = {
        "sourceDatasetId": SOURCE_ID,
        "targetDatasetId": TARGET_ID,
    }
    params.update(overrides)
    return params


def _make_ctx(
    settings: Any,
    repo: Any,
    storage: FakeStorage | None = None,
    *,
    params: Any = _UNSET,
    dataset_id: int = TARGET_ID,
    job_dataset_id: int | None = None,
    job_id: int = 1,
    cancel_event: threading.Event | None = None,
) -> tuple[JobContext, list[int]]:
    """直接构造 ``JobContext``（任务关联派生目标数据集），并收集进度回调。"""

    dataset = repo.dataset_state(dataset_id)
    cancel = cancel_event if cancel_event is not None else threading.Event()
    job = Job(
        id=job_id,
        dataset_id=dataset_id if job_dataset_id is None else job_dataset_id,
        job_type="simplify",
        queue="heavy",
        params_json={} if params is _UNSET else params,
    )
    progress: list[int] = []
    ctx = JobContext(
        job=job,
        dataset=dataset,
        settings=settings,
        repository=repo,
        storage=storage if storage is not None else FakeStorage(),
        runner=GdalRunner(settings=settings, cancel_event=cancel),
        job_dir=settings.work_dir / f"job_{job_id}",
        cancel_event=cancel,
        progress_callback=progress.append,
    )
    return ctx, progress


class _RecordingRepo(InMemoryRepository):
    """记录目标表元数据读取时机，供失败/取消路径断言“未发生后继动作”。"""

    def __init__(self) -> None:
        super().__init__()
        self.metadata_calls: list[str] = []

    def get_vector_table_metadata(self, table_name: str) -> VectorTableMetadata:
        self.metadata_calls.append(table_name)
        return super().get_vector_table_metadata(table_name)


class _CancelOnTableCheckRepo(_RecordingRepo):
    """源表存在性检查后触发取消信号，用于验证变更前取消检查。"""

    def __init__(self, cancel_event: threading.Event) -> None:
        super().__init__()
        self.cancel_event = cancel_event

    def vector_table_exists(self, table_name: str) -> bool:
        exists = super().vector_table_exists(table_name)
        self.cancel_event.set()
        return exists


class _CancelDuringSimplifyRepo(_RecordingRepo):
    """Repository 抽稀返回后触发取消信号，用于验证变更后取消检查。"""

    def __init__(self, cancel_event: threading.Event) -> None:
        super().__init__()
        self.cancel_event = cancel_event

    def simplify_vector_table(
        self,
        source_table: str,
        target_table: str,
        *,
        tolerance: float,
        preserve_topology: bool = True,
    ) -> None:
        super().simplify_vector_table(
            source_table,
            target_table,
            tolerance=tolerance,
            preserve_topology=preserve_topology,
        )
        self.cancel_event.set()


class _FailingSimplifyRepo(_RecordingRepo):
    """``simplify_vector_table`` 注入异常，验证错误被包装为 HandlerError。"""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    def simplify_vector_table(
        self,
        source_table: str,
        target_table: str,
        *,
        tolerance: float,
        preserve_topology: bool = True,
    ) -> None:
        raise self.error


class _FailingExistsRepo(_RecordingRepo):
    """``vector_table_exists`` 抛出异常，验证检查失败即中止且不变更。"""

    def vector_table_exists(self, table_name: str) -> bool:
        raise RuntimeError("模拟数据库连接中断")


class _NotImplementedSimplifyRepo(_RecordingRepo):
    """``simplify_vector_table`` 仅为占位实现时，给出明确的“尚未实现”错误。"""

    def simplify_vector_table(
        self,
        source_table: str,
        target_table: str,
        *,
        tolerance: float,
        preserve_topology: bool = True,
    ) -> None:
        raise NotImplementedError


class _FailingSourceLookupRepo(_RecordingRepo):
    """``get_dataset`` 抛出异常，验证源数据集读取失败被包装。"""

    def get_dataset(self, dataset_id: int) -> Any:
        raise RuntimeError("模拟读取数据集失败")


class _FailingMetadataRepo(_RecordingRepo):
    """目标表元数据读取失败，验证变更后错误被包装为 HandlerError。"""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error

    def get_vector_table_metadata(self, table_name: str) -> VectorTableMetadata:
        self.metadata_calls.append(table_name)
        raise self.error


class _AttributeFilteringRepo:
    """隐藏指定属性，模拟缺少可选能力的旧版 Repository。"""

    def __init__(self, inner: InMemoryRepository, *hidden: str) -> None:
        self._inner = inner
        self._hidden = set(hidden)

    def __getattr__(self, name: str) -> Any:
        if name in self._hidden:
            raise AttributeError(name)
        return getattr(self._inner, name)


# ----------------------------------------------------------------------
# 参数解析（纯函数）
# ----------------------------------------------------------------------


def test_parse_simplify_params_defaults() -> None:
    """仅提供源/目标 ID 时，tolerance 默认 0.0001、preserveTopology 默认 True。"""

    spec = parse_simplify_params({"sourceDatasetId": 1, "targetDatasetId": 2})

    assert spec == SimplifySpec(
        source_dataset_id=1,
        target_dataset_id=2,
        tolerance=DEFAULT_SIMPLIFY_TOLERANCE,
        preserve_topology=True,
    )
    assert spec.tolerance == 0.0001
    assert isinstance(spec.tolerance, float)
    assert spec.preserve_topology is True


def test_parse_simplify_params_custom_values_and_ignores_output_name() -> None:
    """自定义容差/拓扑开关被接受；outputName 等额外字段被忽略。"""

    spec = parse_simplify_params(
        {
            "sourceDatasetId": 7,
            "targetDatasetId": 8,
            "tolerance": 0.5,
            "preserveTopology": False,
            "outputName": "城市建筑矢量（抽稀）",
            "unexpected": {"ignored": True},
        }
    )

    assert spec == SimplifySpec(
        source_dataset_id=7,
        target_dataset_id=8,
        tolerance=0.5,
        preserve_topology=False,
    )

    integer_tolerance = parse_simplify_params(
        {"sourceDatasetId": 7, "targetDatasetId": 8, "tolerance": 3}
    )
    assert integer_tolerance.tolerance == 3.0
    assert isinstance(integer_tolerance.tolerance, float)
    # outputName 即使不是合法字符串也不影响参数解析（本算子不消费该字段）。
    junk_output_name = parse_simplify_params(
        {"sourceDatasetId": 7, "targetDatasetId": 8, "outputName": ["unused", 1]}
    )
    assert junk_output_name == SimplifySpec(7, 8, DEFAULT_SIMPLIFY_TOLERANCE, True)


@pytest.mark.parametrize(
    "params",
    [None, [], ["sourceDatasetId", 1], "sourceDatasetId=1", 1, 1.5, True, ("a", "b")],
)
def test_parse_simplify_params_rejects_non_mapping(params: Any) -> None:
    """params 必须是 JSON 对象（Mapping），其余类型一律 HandlerError。"""

    with pytest.raises(HandlerError, match="JSON 对象"):
        parse_simplify_params(params)


@pytest.mark.parametrize(
    "params",
    [{}, {"sourceDatasetId": 1}, {"targetDatasetId": 2}, {"sourceDatasetId": None}],
)
def test_parse_simplify_params_rejects_missing_ids(params: dict[str, Any]) -> None:
    """sourceDatasetId 与 targetDatasetId 均必填。"""

    with pytest.raises(HandlerError, match=r"sourceDatasetId|targetDatasetId"):
        parse_simplify_params(params)


@pytest.mark.parametrize("field", ["sourceDatasetId", "targetDatasetId"])
@pytest.mark.parametrize(
    "value",
    [None, True, False, 0, -1, -100, 1.0, 2.5, "1", "", [], {}, [1], {"id": 1}],
)
def test_parse_simplify_params_rejects_invalid_ids(field: str, value: Any) -> None:
    """数据集 ID 必须严格为正整数：拒绝 bool、浮点、字符串、<=0 与容器。"""

    params: dict[str, Any] = {"sourceDatasetId": SOURCE_ID, "targetDatasetId": TARGET_ID}
    params[field] = value
    with pytest.raises(HandlerError, match=field):
        parse_simplify_params(params)


@pytest.mark.parametrize(
    "tolerance",
    [
        None,
        True,
        False,
        "0.001",
        "1e-4",
        "",
        [],
        {},
        [0.001],
        0,
        0.0,
        -0.0001,
        -1,
        -1.5,
        float("nan"),
        float("inf"),
        float("-inf"),
        10**400,
    ],
)
def test_parse_simplify_params_rejects_invalid_tolerance(tolerance: Any) -> None:
    """tolerance 必须为有限正数：拒绝字符串、bool、None、NaN/Inf、<=0 与超大整数。"""

    with pytest.raises(HandlerError, match="tolerance"):
        parse_simplify_params(
            {
                "sourceDatasetId": SOURCE_ID,
                "targetDatasetId": TARGET_ID,
                "tolerance": tolerance,
            }
        )


@pytest.mark.parametrize(
    "tolerance",
    [0.0001, 0.5, 1, 3, 1e-09, 1e-06, 123.456],
)
def test_parse_simplify_params_accepts_real_positive_tolerance(tolerance: Any) -> None:
    """合法有限正数（含 int 与极小正 float）被规范为 float。"""

    spec = parse_simplify_params(
        {
            "sourceDatasetId": SOURCE_ID,
            "targetDatasetId": TARGET_ID,
            "tolerance": tolerance,
        }
    )
    assert spec.tolerance == float(tolerance)
    assert isinstance(spec.tolerance, float)
    assert spec.tolerance > 0.0


@pytest.mark.parametrize(
    "preserve_topology",
    [None, 1, 0, "true", "false", "True", "1", 1.0, 0.0, [], {}, [True]],
)
def test_parse_simplify_params_rejects_non_bool_preserve_topology(
    preserve_topology: Any,
) -> None:
    """preserveTopology 只接受真正的 bool：拒绝 0/1、字符串、None 等。"""

    with pytest.raises(HandlerError, match="preserveTopology"):
        parse_simplify_params(
            {
                "sourceDatasetId": SOURCE_ID,
                "targetDatasetId": TARGET_ID,
                "preserveTopology": preserve_topology,
            }
        )


# ----------------------------------------------------------------------
# Handler 成功路径：默认容差 / ST_SimplifyPreserveTopology
# ----------------------------------------------------------------------


def test_simplify_handler_defaults_success_preserves_source_and_uses_target_metadata(
    tmp_path: Path,
) -> None:
    """默认参数走 ST_SimplifyPreserveTopology，回读目标元数据且源表/源数据集保持不变。"""

    settings = make_settings(tmp_path)
    repo = _build_repo()
    storage = FakeStorage()
    repo.vector_features[SOURCE_TABLE] = [
        {
            "geometry": {"type": "Point", "coordinates": [100.0, 30.0]},
            "properties": {"name": "Alpha", "pop": 10},
        }
    ]
    source_metadata_before = repo.vector_metadata[SOURCE_TABLE]
    source_dataset_before = repo.dataset_state(SOURCE_ID)
    source_features_before = [dict(item) for item in repo.vector_features[SOURCE_TABLE]]
    target_metadata_before = repo.vector_metadata[TARGET_TABLE]
    ctx, progress = _make_ctx(
        settings,
        repo,
        storage,
        params=_default_params(outputName="城市建筑矢量（抽稀）"),
    )

    update = SimplifyHandler().run(ctx)

    assert update.status == "ready"
    assert update.table_name == TARGET_TABLE
    assert update.srid == SIMPLIFY_TABLE_SRID == 4326
    assert update.bbox == TARGET_BBOX
    assert update.cog_key is None
    assert update.artifact_key is None
    assert update.meta_json is not None
    assert update.meta_json == {
        "kind": "vector",
        "generator": "simplify",
        "sourceDatasetId": SOURCE_ID,
        "targetDatasetId": TARGET_ID,
        "sourceTable": SOURCE_TABLE,
        "targetTable": TARGET_TABLE,
        "tolerance": DEFAULT_SIMPLIFY_TOLERANCE,
        "preserveTopology": True,
        "method": METHOD_PRESERVE_TOPOLOGY,
        "featureCount": 4,
        "fields": _target_business_fields(),
        "bboxWgs84": list(TARGET_BBOX),
    }
    # 目标 featureCount / bbox 来自目标表元数据，而不是源表（12 个要素、更大范围）。
    assert update.meta_json["featureCount"] == 4
    assert "warnings" not in update.meta_json

    assert repo.simplify_calls == [
        {
            "source_table": SOURCE_TABLE,
            "target_table": TARGET_TABLE,
            "tolerance": 0.0001,
            "preserve_topology": True,
        }
    ]
    assert repo.vector_tables == {SOURCE_TABLE, TARGET_TABLE}
    assert progress == [5, 20, 40, 75, 90, 95]
    assert progress == sorted(progress)

    # 源表、源元数据、源数据集、源要素均未被修改；目标元数据也未被覆盖。
    assert repo.vector_metadata[SOURCE_TABLE] is source_metadata_before
    assert repo.vector_metadata[TARGET_TABLE] is target_metadata_before
    assert repo.dataset_state(SOURCE_ID) == source_dataset_before
    assert repo.vector_features[SOURCE_TABLE] == source_features_before
    assert repo.dataset_state(TARGET_ID).status == "processing"

    # 纯 PostGIS 路径：不读写对象存储，不启动 GDAL。
    assert storage.download_requests == []
    assert storage.cog_download_requests == []
    assert storage.uploaded == {}
    assert storage.directory_upload_calls == []


@pytest.mark.parametrize(
    ("tolerance", "preserve_topology", "expected_tolerance", "expected_method"),
    [
        (0.5, False, 0.5, METHOD_SIMPLIFY),
        (2, False, 2.0, METHOD_SIMPLIFY),
        (0.01, True, 0.01, METHOD_PRESERVE_TOPOLOGY),
        (3, True, 3.0, METHOD_PRESERVE_TOPOLOGY),
    ],
)
def test_simplify_handler_custom_tolerance_and_topology(
    tmp_path: Path,
    tolerance: Any,
    preserve_topology: bool,
    expected_tolerance: float,
    expected_method: str,
) -> None:
    """preserveTopology=False 使用 ST_Simplify；容差/开关原样传给 Repository 并回写 meta。"""

    settings = make_settings(tmp_path)
    repo = _build_repo()
    ctx, progress = _make_ctx(
        settings,
        repo,
        params=_default_params(tolerance=tolerance, preserveTopology=preserve_topology),
    )

    update = SimplifyHandler().run(ctx)

    meta = update.meta_json
    assert meta["tolerance"] == expected_tolerance
    assert isinstance(meta["tolerance"], float)
    assert meta["preserveTopology"] is preserve_topology
    assert meta["method"] == expected_method
    assert repo.simplify_calls == [
        {
            "source_table": SOURCE_TABLE,
            "target_table": TARGET_TABLE,
            "tolerance": expected_tolerance,
            "preserve_topology": preserve_topology,
        }
    ]
    assert progress == [5, 20, 40, 75, 90, 95]


def test_simplify_handler_ignores_output_name(tmp_path: Path) -> None:
    """outputName 不参与目标表定位或 meta 构造：任意值均被忽略。"""

    settings = make_settings(tmp_path)
    repo = _build_repo()
    ctx, _ = _make_ctx(
        settings,
        repo,
        params=_default_params(outputName=["not", "a", "string"], otherHint="ignored"),
    )

    update = SimplifyHandler().run(ctx)

    assert update.status == "ready"
    assert update.table_name == TARGET_TABLE
    assert update.meta_json is not None
    assert "outputName" not in update.meta_json
    assert "otherHint" not in update.meta_json
    assert repo.simplify_calls[0]["target_table"] == TARGET_TABLE


def test_simplify_handler_empty_target_reports_bbox_warning(tmp_path: Path) -> None:
    """目标表为空（bbox 为 None）时仍成功并记录 warnings / bboxWgs84=None。"""

    settings = make_settings(tmp_path)
    empty_metadata = VectorTableMetadata(
        feature_count=0,
        fields=(
            {"name": "name", "type": "text", "nullable": True},
            {"name": "ogc_fid", "type": "integer", "nullable": False},
            {"name": "geom", "type": "geometry", "nullable": True},
        ),
        bbox=None,
    )
    repo = _build_repo(target_metadata=empty_metadata)
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    update = SimplifyHandler().run(ctx)

    assert update.status == "ready"
    assert update.table_name == TARGET_TABLE
    assert update.srid == 4326
    assert update.bbox is None
    meta = update.meta_json
    assert meta["featureCount"] == 0
    assert meta["fields"] == [{"name": "name", "type": "text", "nullable": True}]
    assert meta["bboxWgs84"] is None
    warnings = meta.get("warnings")
    assert isinstance(warnings, list) and len(warnings) == 1
    assert "bbox" in warnings[0] or "范围" in warnings[0]
    assert progress == [5, 20, 40, 75, 90, 95]


@pytest.mark.parametrize(
    "raw_bbox",
    [
        (100.0, 30.0, 99.0, 35.0),
        (100.0, 30.0, 105.0),
        (100.0, 30.0, float("nan"), 35.0),
        (100.0, 30.0, float("inf"), 35.0),
        "100,30,105,35",
    ],
)
def test_simplify_handler_invalid_target_bbox_reports_warning(
    tmp_path: Path, raw_bbox: Any
) -> None:
    """目标 bbox 缺失/非法（长度、NaN/Inf、min>max）时不写入非法范围，仅记录 warning。"""

    settings = make_settings(tmp_path)
    bad_metadata = VectorTableMetadata(
        feature_count=2,
        fields=(
            {"name": "name", "type": "text", "nullable": True},
            {"name": "geom", "type": "geometry", "nullable": True},
        ),
        bbox=raw_bbox,
    )
    repo = _build_repo(target_metadata=bad_metadata)
    ctx, _ = _make_ctx(settings, repo, params=_default_params())

    update = SimplifyHandler().run(ctx)

    assert update.status == "ready"
    assert update.bbox is None
    assert update.meta_json["bboxWgs84"] is None
    warnings = update.meta_json.get("warnings")
    assert isinstance(warnings, list) and warnings
    assert any("bbox" in item or "范围" in item for item in warnings)


def test_simplify_handler_warns_for_non_4326_source_but_reports_4326(
    tmp_path: Path,
) -> None:
    """源数据集声明非 4326 时按约定仍回写 srid=4326/目标 bbox，并通过 warnings 提示确认。"""

    settings = make_settings(tmp_path)
    repo = _build_repo(source_srid=4490)
    ctx, _ = _make_ctx(settings, repo, params=_default_params())

    update = SimplifyHandler().run(ctx)

    assert update.status == "ready"
    assert update.srid == 4326
    assert update.bbox == TARGET_BBOX
    assert update.meta_json["bboxWgs84"] == list(TARGET_BBOX)
    warnings = update.meta_json["warnings"]
    assert any("4490" in item for item in warnings)


def test_simplify_handler_warns_for_out_of_range_bbox_but_uses_metadata_values(
    tmp_path: Path,
) -> None:
    """bbox 超出 WGS84 范围时保留元数据值但记录 warning，提示确认源表坐标系。"""

    settings = make_settings(tmp_path)
    projected_bbox = (11131949.08, 3503549.13, 11688546.53, 4163881.14)
    repo = _build_repo(target_metadata=_metadata(feature_count=2, bbox=projected_bbox))
    ctx, _ = _make_ctx(settings, repo, params=_default_params())

    update = SimplifyHandler().run(ctx)

    assert update.status == "ready"
    assert update.bbox == projected_bbox
    assert update.meta_json["bboxWgs84"] == list(projected_bbox)
    warnings = update.meta_json["warnings"]
    assert any("WGS84" in item for item in warnings)


def test_simplify_handler_logs_completed_event(tmp_path: Path) -> None:
    """成功完成时通过 structlog 记录 ``simplify.completed`` 事件及关键字段。"""

    from structlog.testing import capture_logs

    settings = make_settings(tmp_path)
    repo = _build_repo()
    ctx, _ = _make_ctx(settings, repo, params=_default_params())

    with capture_logs() as logs:
        update = SimplifyHandler().run(ctx)

    assert update.status == "ready"
    events = [entry for entry in logs if entry.get("event") == "simplify.completed"]
    assert len(events) == 1
    event = events[0]
    assert event["sourceDatasetId"] == SOURCE_ID
    assert event["targetDatasetId"] == TARGET_ID
    assert event["sourceTable"] == SOURCE_TABLE
    assert event["targetTable"] == TARGET_TABLE
    assert event["tolerance"] == DEFAULT_SIMPLIFY_TOLERANCE
    assert event["preserveTopology"] is True
    assert event["method"] == METHOD_PRESERVE_TOPOLOGY
    assert event["featureCount"] == 4
    assert event["fieldCount"] == 3
    assert event["bboxWgs84"] == list(TARGET_BBOX)


# ----------------------------------------------------------------------
# Handler 参数 / 数据集 / 表校验（均在变更前失败）
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        {},
        None,
        ["not", "an", "object"],
        "sourceDatasetId=1",
        {"sourceDatasetId": "1", "targetDatasetId": TARGET_ID},
        {"sourceDatasetId": SOURCE_ID, "targetDatasetId": 0},
        {"sourceDatasetId": True, "targetDatasetId": TARGET_ID},
        _default_params(tolerance="0.001"),
        _default_params(tolerance=0),
        _default_params(tolerance=float("nan")),
        _default_params(tolerance=float("inf")),
        _default_params(preserveTopology="true"),
        _default_params(preserveTopology=1),
    ],
)
def test_simplify_handler_rejects_invalid_params_before_repository_side_effects(
    tmp_path: Path, params: Any
) -> None:
    """Handler 入口严格校验参数：非法参数不读元数据、不改表、不上报进度。"""

    settings = make_settings(tmp_path)
    repo = _RecordingRepo()
    _populate_repo(repo)
    source_metadata_before = repo.vector_metadata[SOURCE_TABLE]
    ctx, progress = _make_ctx(settings, repo, params=params)

    with pytest.raises(HandlerError):
        SimplifyHandler().run(ctx)

    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == []
    assert TARGET_TABLE not in repo.vector_tables
    assert repo.vector_metadata[SOURCE_TABLE] is source_metadata_before
    assert repo.dataset_state(TARGET_ID).status == "processing"


@pytest.mark.parametrize(
    ("params", "job_dataset_id"),
    [
        (_default_params(targetDatasetId=3), None),
        (_default_params(), 3),
    ],
)
def test_simplify_handler_rejects_target_mismatch(
    tmp_path: Path, params: dict[str, Any], job_dataset_id: int | None
) -> None:
    """targetDatasetId 必须同时等于任务数据集 ID 与 job.dataset_id。"""

    settings = make_settings(tmp_path)
    repo = _build_repo()
    ctx, progress = _make_ctx(settings, repo, params=params, job_dataset_id=job_dataset_id)

    with pytest.raises(HandlerError, match="targetDatasetId"):
        SimplifyHandler().run(ctx)

    assert repo.simplify_calls == []
    assert progress == []
    assert TARGET_TABLE not in repo.vector_tables


def test_simplify_handler_rejects_same_source_and_target(tmp_path: Path) -> None:
    """sourceDatasetId 与 targetDatasetId 相同会破坏源表只读约束，必须拒绝。"""

    settings = make_settings(tmp_path)
    repo = _build_repo()
    ctx, progress = _make_ctx(settings, repo, params=_default_params(sourceDatasetId=TARGET_ID))

    with pytest.raises(HandlerError, match="不能相同"):
        SimplifyHandler().run(ctx)

    assert repo.simplify_calls == []
    assert progress == []
    assert TARGET_TABLE not in repo.vector_tables


def test_simplify_handler_rejects_missing_source_dataset(tmp_path: Path) -> None:
    """sourceDatasetId 指向的数据集不存在时，不进入表检查/抽稀。"""

    settings = make_settings(tmp_path)
    repo = _RecordingRepo()
    _populate_repo(repo)
    del repo.datasets[SOURCE_ID]
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match=r"源数据集.*不存在|不存在"):
        SimplifyHandler().run(ctx)

    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == [5]
    assert TARGET_TABLE not in repo.vector_tables


@pytest.mark.parametrize("category", NON_VECTOR_CATEGORIES)
def test_simplify_handler_rejects_non_vector_source(tmp_path: Path, category: str) -> None:
    """源数据集仅支持 vector：imagery/terrain/model_3d/three/gravity 等一律拒绝。"""

    settings = make_settings(tmp_path)
    repo = _RecordingRepo()
    _populate_repo(repo, source_category=category)
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match=r"仅支持 vector|类别"):
        SimplifyHandler().run(ctx)

    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == [5]
    assert TARGET_TABLE not in repo.vector_tables


@pytest.mark.parametrize("category", NON_VECTOR_CATEGORIES)
def test_simplify_handler_rejects_non_vector_target(tmp_path: Path, category: str) -> None:
    """目标数据集同样仅支持 vector；非矢量目标在读取源表前即拒绝。"""

    settings = make_settings(tmp_path)
    repo = _RecordingRepo()
    _populate_repo(repo, target_category=category)
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match=r"仅支持 vector|类别"):
        SimplifyHandler().run(ctx)

    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == []
    assert TARGET_TABLE not in repo.vector_tables
    assert repo.dataset_state(TARGET_ID).status == "processing"


def test_simplify_handler_rejects_missing_source_table_before_mutation(
    tmp_path: Path,
) -> None:
    """源数据集存在但源表不存在时，在调用 Repository 抽稀前报错。"""

    settings = make_settings(tmp_path)
    repo = _RecordingRepo()
    _populate_repo(repo, register_source_table=False, register_source_metadata=False)
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match=r"源表.*不存在|不存在"):
        SimplifyHandler().run(ctx)

    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert TARGET_TABLE not in repo.vector_tables
    assert progress == [5, 20]


# ----------------------------------------------------------------------
# Repository 能力缺失 / 异常传播
# ----------------------------------------------------------------------


@pytest.mark.parametrize("error", [RuntimeError("模拟数据库故障"), ValueError("模拟参数错误")])
def test_simplify_handler_wraps_repository_simplify_errors(
    tmp_path: Path, error: Exception
) -> None:
    """Repository 抽稀异常必须包装为 HandlerError（保留 cause 与原始信息），不再读元数据。"""

    settings = make_settings(tmp_path)
    repo = _FailingSimplifyRepo(error)
    _populate_repo(repo)
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match=r"执行矢量抽稀.*失败") as excinfo:
        SimplifyHandler().run(ctx)

    assert not isinstance(excinfo.value, TaskCanceledError)
    assert str(error) in str(excinfo.value)
    assert excinfo.value.__cause__ is error
    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == [5, 20, 40]
    assert TARGET_TABLE not in repo.vector_tables
    assert repo.dataset_state(TARGET_ID).status == "processing"


def test_simplify_handler_rejects_repository_without_simplify_method(tmp_path: Path) -> None:
    """旧版 Repository 没有 simplify_vector_table 时给出明确 HandlerError，不触发变异。"""

    settings = make_settings(tmp_path)
    inner = _build_repo()
    # 同时隐藏 get_dataset：即便旧实现没有数据集查询能力，也应优先明确报告缺抽稀方法。
    repo = _AttributeFilteringRepo(inner, "simplify_vector_table", "get_dataset")
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match="simplify_vector_table"):
        SimplifyHandler().run(ctx)

    assert inner.simplify_calls == []
    assert progress == []
    assert TARGET_TABLE not in inner.vector_tables


def test_simplify_handler_skips_existence_check_when_repository_lacks_it(
    tmp_path: Path,
) -> None:
    """旧版 Repository 无 vector_table_exists 时优雅跳过预检，由抽稀方法自身校验源表。"""

    settings = make_settings(tmp_path)
    inner = _build_repo()
    repo = _AttributeFilteringRepo(inner, "vector_table_exists")
    ctx, progress = _make_ctx(
        settings, repo, params=_default_params(tolerance=0.01, preserveTopology=False)
    )

    update = SimplifyHandler().run(ctx)

    assert update.status == "ready"
    assert update.table_name == TARGET_TABLE
    assert update.meta_json["method"] == METHOD_SIMPLIFY
    assert inner.simplify_calls == [
        {
            "source_table": SOURCE_TABLE,
            "target_table": TARGET_TABLE,
            "tolerance": 0.01,
            "preserve_topology": False,
        }
    ]
    assert progress == [5, 20, 40, 75, 90, 95]


def test_simplify_handler_reports_unimplemented_repository_method(tmp_path: Path) -> None:
    """simplify_vector_table 存在但抛出 NotImplementedError 时给出明确的中文 HandlerError。"""

    settings = make_settings(tmp_path)
    repo = _NotImplementedSimplifyRepo()
    _populate_repo(repo)
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match="尚未实现") as excinfo:
        SimplifyHandler().run(ctx)

    assert "simplify_vector_table" in str(excinfo.value)
    assert not isinstance(excinfo.value, TaskCanceledError)
    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == [5, 20, 40]
    assert TARGET_TABLE not in repo.vector_tables


def test_simplify_handler_rejects_repository_without_get_dataset(tmp_path: Path) -> None:
    """Repository 无 get_dataset 时无法验证源数据集存在性：明确报错且不抽稀。"""

    settings = make_settings(tmp_path)
    inner = _build_repo()
    repo = _AttributeFilteringRepo(inner, "get_dataset")
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match="get_dataset"):
        SimplifyHandler().run(ctx)

    assert inner.simplify_calls == []
    assert progress == [5]
    assert TARGET_TABLE not in inner.vector_tables


def test_simplify_handler_wraps_source_table_check_errors(tmp_path: Path) -> None:
    """vector_table_exists 抛出异常时包装为 HandlerError 并中止，不执行抽稀。"""

    settings = make_settings(tmp_path)
    repo = _FailingExistsRepo()
    _populate_repo(repo)
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match=r"检查.*失败") as excinfo:
        SimplifyHandler().run(ctx)

    assert "模拟数据库连接中断" in str(excinfo.value)
    assert isinstance(excinfo.value.__cause__, RuntimeError)
    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == [5, 20]
    assert TARGET_TABLE not in repo.vector_tables


def test_simplify_handler_wraps_source_dataset_lookup_errors(tmp_path: Path) -> None:
    """get_dataset 抛出异常时包装为 HandlerError，不进入表检查/抽稀。"""

    settings = make_settings(tmp_path)
    repo = _FailingSourceLookupRepo()
    _populate_repo(repo)
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match="读取源数据集") as excinfo:
        SimplifyHandler().run(ctx)

    assert "模拟读取数据集失败" in str(excinfo.value)
    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == [5]
    assert TARGET_TABLE not in repo.vector_tables


def test_simplify_handler_wraps_target_metadata_errors(tmp_path: Path) -> None:
    """抽稀成功后目标元数据读取失败时包装为 HandlerError，不返回半成品更新。"""

    settings = make_settings(tmp_path)
    error = RuntimeError("模拟元数据故障")
    repo = _FailingMetadataRepo(error)
    _populate_repo(repo)
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(HandlerError, match=r"读取 PostGIS 目标表.*元数据失败") as excinfo:
        SimplifyHandler().run(ctx)

    assert "模拟元数据故障" in str(excinfo.value)
    assert excinfo.value.__cause__ is error
    assert len(repo.simplify_calls) == 1
    assert repo.metadata_calls == [TARGET_TABLE]
    assert progress == [5, 20, 40, 75]
    assert repo.dataset_state(TARGET_ID).status == "processing"


def test_simplify_handler_propagates_repository_cancellation(tmp_path: Path) -> None:
    """Repository 抽稀期间抛出 TaskCanceledError 时原样传播，不包装为普通失败。"""

    settings = make_settings(tmp_path)
    error = TaskCanceledError("模拟抽稀过程中任务被取消")
    repo = _FailingSimplifyRepo(error)
    _populate_repo(repo)
    ctx, progress = _make_ctx(settings, repo, params=_default_params())

    with pytest.raises(TaskCanceledError, match="模拟抽稀过程中任务被取消"):
        SimplifyHandler().run(ctx)

    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == [5, 20, 40]
    assert TARGET_TABLE not in repo.vector_tables


# ----------------------------------------------------------------------
# 取消边界
# ----------------------------------------------------------------------


def test_simplify_handler_honors_pre_canceled_event(tmp_path: Path) -> None:
    """任务已取消时不解析参数、不读表、不抽稀、不上报进度。"""

    settings = make_settings(tmp_path)
    cancel = threading.Event()
    cancel.set()
    repo = _RecordingRepo()
    _populate_repo(repo)
    ctx, progress = _make_ctx(settings, repo, params=_default_params(), cancel_event=cancel)

    with pytest.raises(TaskCanceledError):
        SimplifyHandler().run(ctx)

    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == []
    assert TARGET_TABLE not in repo.vector_tables


def test_simplify_handler_cancels_after_table_check_before_mutation(tmp_path: Path) -> None:
    """源表检查后、调用抽稀前命中取消：不得发生任何表/元数据变更。"""

    settings = make_settings(tmp_path)
    cancel = threading.Event()
    repo = _CancelOnTableCheckRepo(cancel)
    _populate_repo(repo)
    ctx, progress = _make_ctx(settings, repo, params=_default_params(), cancel_event=cancel)

    with pytest.raises(TaskCanceledError):
        SimplifyHandler().run(ctx)

    assert repo.simplify_calls == []
    assert repo.metadata_calls == []
    assert progress == [5, 20]
    assert TARGET_TABLE not in repo.vector_tables
    assert repo.dataset_state(TARGET_ID).status == "processing"


def test_simplify_handler_checks_cancel_after_mutation(tmp_path: Path) -> None:
    """抽稀返回后立即检查取消：不得继续读目标元数据或返回 ready 更新。"""

    settings = make_settings(tmp_path)
    cancel = threading.Event()
    repo = _CancelDuringSimplifyRepo(cancel)
    _populate_repo(repo)
    ctx, progress = _make_ctx(settings, repo, params=_default_params(), cancel_event=cancel)

    with pytest.raises(TaskCanceledError):
        SimplifyHandler().run(ctx)

    assert len(repo.simplify_calls) == 1
    assert TARGET_TABLE in repo.vector_tables
    assert repo.metadata_calls == []
    assert progress == [5, 20, 40]
    assert repo.dataset_state(TARGET_ID).status == "processing"


# ----------------------------------------------------------------------
# Worker 流水线（真实 JobProcessor）
# ----------------------------------------------------------------------


def test_simplify_worker_pipeline_updates_target_and_cleans_job_dir(
    tmp_path: Path,
) -> None:
    """经由真实 JobProcessor 执行：目标数据集原子回写 ready、进度 100、work_dir 清理。"""

    settings = make_settings(tmp_path)
    repo = _build_repo(target_status="processing")
    repo.add_job(
        1,
        dataset_id=TARGET_ID,
        job_type="simplify",
        queue="heavy",
        params_json=_default_params(tolerance=0.01, preserveTopology=False),
    )
    storage = FakeStorage()
    registry = HandlerRegistry()
    registry.register(SimplifyHandler())
    processor = JobProcessor(
        settings=settings,
        repository=repo,
        storage=storage,
        registry=registry,
        metrics=Metrics(registry=CollectorRegistry()),
        shutdown=ShutdownController(settings.graceful_shutdown_seconds),
    )
    job = repo.job_state(1)

    outcome = processor.handle_message(
        JobMessage(
            job_id=1,
            dataset_id=TARGET_ID,
            job_type=job.job_type,
            trace_id="trace-simplify",
        ),
        queue=job.queue,
    )

    assert outcome == JobOutcome.SUCCEEDED
    assert repo.job_state(1).progress == 100
    assert repo.job_state(1).status == "succeeded"
    assert repo.simplify_calls == [
        {
            "source_table": SOURCE_TABLE,
            "target_table": TARGET_TABLE,
            "tolerance": 0.01,
            "preserve_topology": False,
        }
    ]

    target = repo.dataset_state(TARGET_ID)
    assert target.status == "ready"
    assert target.table_name == TARGET_TABLE
    assert target.srid == 4326
    assert target.bbox == TARGET_BBOX
    meta = target.meta_json
    assert meta["kind"] == "vector"
    assert meta["generator"] == "simplify"
    assert meta["sourceDatasetId"] == SOURCE_ID
    assert meta["targetDatasetId"] == TARGET_ID
    assert meta["sourceTable"] == SOURCE_TABLE
    assert meta["targetTable"] == TARGET_TABLE
    assert meta["tolerance"] == 0.01
    assert meta["preserveTopology"] is False
    assert meta["method"] == METHOD_SIMPLIFY
    assert meta["featureCount"] == 4
    assert meta["fields"] == _target_business_fields()
    assert meta["bboxWgs84"] == list(TARGET_BBOX)
    assert "warnings" not in meta

    # 源数据集保持 ready 且指向源表，未被本次任务改动。
    source = repo.dataset_state(SOURCE_ID)
    assert source.status == "ready"
    assert source.table_name == SOURCE_TABLE
    assert source.meta_json == {}

    # 任务临时目录（input/scratch/output）随任务结束被清理。
    assert not (settings.work_dir / "job_1").exists()
    assert storage.download_requests == []
    assert storage.uploaded == {}
