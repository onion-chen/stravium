"""配置强校验、Prometheus 指标、内部探针 HTTP 服务与 JSON 日志测试。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest
from prometheus_client import CollectorRegistry
from pydantic import ValidationError

from gis_processor.config import Settings
from gis_processor.logging_setup import (
    bind_job_context,
    clear_job_context,
    configure_logging,
    get_logger,
)
from gis_processor.metrics import Metrics, ProbeServer


def _minimal_kwargs() -> dict[str, Any]:
    return {
        "db_name": "gis_console",
        "db_user": "postgres",
        "db_password": "unit-db-password",
        "s3_endpoint_url": "http://127.0.0.1:9000",
        "s3_access_key": "unit-access",
        "s3_secret_key": "unit-secret",
        "rabbitmq_password": "unit-rabbit-password",
    }


def _settings(**overrides: Any) -> Settings:
    kwargs = _minimal_kwargs()
    kwargs.update(overrides)
    return Settings(_env_file=None, **kwargs)


def test_settings_defaults_and_parsing() -> None:
    settings = _settings()
    assert settings.service_name == "gis-processor"
    assert settings.log_level == "INFO"
    assert settings.queue_backend == "rabbitmq"
    assert settings.worker_queues == ("light", "heavy")
    assert settings.queues == ("light", "heavy")
    assert settings.worker_concurrency == 1
    assert settings.work_dir == Path("work")
    assert settings.max_retries == 3
    assert settings.lease_ttl_seconds == 60.0
    assert settings.heartbeat_interval_seconds == 10.0
    assert settings.graceful_shutdown_seconds == 60.0
    assert settings.metrics_port == 9090
    assert settings.s3_raw_bucket == "gis-raw"
    assert settings.s3_cog_bucket == "gis-cog"
    assert settings.s3_terrain_bucket == "gis-terrain"
    assert settings.s3_models_bucket == "gis-models"
    assert settings.s3_upload_concurrency == 4
    assert settings.max_terrain_zoom == 12
    assert settings.max_terrain_tiles == 1024
    assert settings.s3_path_style is True
    assert settings.rabbitmq_host == "localhost"
    assert settings.rabbitmq_port == 5672
    assert settings.worker_id  # 自动生成的唯一标识


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("light", ("light",)),
        ("heavy", ("heavy",)),
        ("light,heavy", ("light", "heavy")),
        ("heavy, light , heavy", ("heavy", "light")),
        (["light", "heavy", "light"], ("light", "heavy")),
    ],
)
def test_worker_queues_parsing(raw: Any, expected: tuple[str, ...]) -> None:
    settings = _settings(worker_queues=raw, queue_backend="postgres")
    assert settings.worker_queues == expected


@pytest.mark.parametrize("raw", ["", " , ", "default", "light,unknown", "probe", "light;heavy"])
def test_worker_queues_rejects_invalid_values(raw: str) -> None:
    with pytest.raises(ValidationError):
        _settings(worker_queues=raw)


def test_missing_required_secrets_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "DB_PASSWORD",
        "S3_SECRET_KEY",
        "S3_ENDPOINT_URL",
        "S3_ACCESS_KEY",
        "DB_NAME",
        "DB_USER",
    ):
        monkeypatch.delenv(name, raising=False)
    kwargs = _minimal_kwargs()
    del kwargs["db_password"]
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None, **kwargs)
    assert "db_password" in str(exc.value)

    kwargs = _minimal_kwargs()
    del kwargs["s3_secret_key"]
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **kwargs)

    with pytest.raises(ValidationError):
        _settings(db_password="")
    with pytest.raises(ValidationError):
        _settings(s3_secret_key="")


def test_rabbitmq_mode_requires_password_but_postgres_mode_does_not() -> None:
    with pytest.raises(ValidationError, match="RABBITMQ_PASSWORD"):
        _settings(queue_backend="rabbitmq", rabbitmq_password=None)
    with pytest.raises(ValidationError, match="RABBITMQ_PASSWORD"):
        _settings(queue_backend="rabbitmq", rabbitmq_password="")
    pg = _settings(queue_backend="postgres", rabbitmq_password=None)
    assert pg.queue_backend == "postgres"
    rabbit = _settings(queue_backend="rabbitmq", rabbitmq_password="pw")
    assert rabbit.queue_backend == "rabbitmq"


def test_invalid_queue_backend_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _settings(queue_backend="kafka")


def test_cross_field_validation() -> None:
    with pytest.raises(ValidationError, match="LEASE_TTL_SECONDS"):
        _settings(lease_ttl_seconds=5.0, heartbeat_interval_seconds=3.0)
    # 恰好 2 倍合法
    settings = _settings(lease_ttl_seconds=6.0, heartbeat_interval_seconds=3.0)
    assert settings.lease_ttl_seconds == 6.0
    with pytest.raises(ValidationError, match="DB_POOL_MAX_SIZE"):
        _settings(db_pool_min_size=5, db_pool_max_size=2)
    with pytest.raises(ValidationError, match="RABBITMQ_BUSY_RETRY_MAX_SECONDS"):
        _settings(rabbitmq_busy_retry_seconds=2.0, rabbitmq_busy_retry_max_seconds=1.0)
    with pytest.raises(ValidationError):
        _settings(s3_endpoint_url="ftp://example.com")
    with pytest.raises(ValidationError):
        _settings(s3_endpoint_url="127.0.0.1:9000")
    with pytest.raises(ValidationError):
        _settings(log_level="VERBOSE")
    with pytest.raises(ValidationError):
        _settings(worker_concurrency=0)


def test_log_level_and_endpoint_normalisation() -> None:
    settings = _settings(log_level="debug", s3_endpoint_url="http://127.0.0.1:9000///")
    assert settings.log_level == "DEBUG"
    assert settings.s3_endpoint_url == "http://127.0.0.1:9000"
    assert _settings(worker_id="  custom-worker  ").worker_id == "custom-worker"
    assert _settings(worker_id="   ").worker_id


def test_model_copy_safe_never_contains_secrets() -> None:
    settings = _settings(
        db_password="db-pw-DO-NOT-LEAK",
        s3_secret_key="s3-pw-DO-NOT-LEAK",
        rabbitmq_password="mq-pw-DO-NOT-LEAK",
        s3_access_key="access-key-visible",
    )
    summary = settings.model_copy_safe()
    rendered = json.dumps(summary, ensure_ascii=False)
    assert "DO-NOT-LEAK" not in rendered
    assert "access-key-visible" not in rendered
    assert summary["queueBackend"] == "rabbitmq"
    assert summary["workerQueues"] == ["light", "heavy"]
    assert summary["workerConcurrency"] == 1
    assert summary["s3TerrainBucket"] == "gis-terrain"
    assert summary["s3ModelsBucket"] == "gis-models"
    assert summary["service"] == settings.service_name


# ----------------------------------------------------------------------
# Prometheus 指标与内部探针服务
# ----------------------------------------------------------------------


def test_metrics_recording_and_rendering() -> None:
    metrics = Metrics(registry=CollectorRegistry())
    metrics.job_started("light")
    metrics.job_started("light")
    metrics.job_started("heavy")
    metrics.job_finished("light")
    metrics.record_outcome("probe", "succeeded")
    metrics.record_outcome("build_cog", "failed")
    metrics.record_outcome("probe", "succeeded")
    metrics.observe_duration("probe", 1.5)

    text = metrics.render().decode("utf-8")
    assert "gis_jobs_total" in text
    assert 'gis_jobs_total{job_type="probe",status="succeeded"} 2.0' in text
    assert 'gis_jobs_total{job_type="build_cog",status="failed"} 1.0' in text
    assert 'gis_jobs_in_progress{queue="light"} 1.0' in text
    assert 'gis_jobs_in_progress{queue="heavy"} 1.0' in text
    assert 'gis_job_duration_seconds_count{job_type="probe"} 1.0' in text
    assert 'gis_job_duration_seconds_sum{job_type="probe"} 1.5' in text


def _http_get(url: str) -> tuple[int, dict[str, str], bytes]:
    try:
        with urllib.request.urlopen(url, timeout=3.0) as response:
            return response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def _http_request(url: str, method: str) -> tuple[int, bytes]:
    request = urllib.request.Request(
        url, method=method, data=b"{}" if method in ("POST", "PUT", "PATCH") else None
    )
    try:
        with urllib.request.urlopen(request, timeout=3.0) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_probe_server_only_exposes_health_readiness_and_metrics() -> None:
    metrics = Metrics(registry=CollectorRegistry())
    metrics.record_outcome("probe", "succeeded")
    state = {"ready": False}
    server = ProbeServer(
        host="127.0.0.1",
        port=0,
        metrics=metrics,
        is_ready=lambda: state["ready"],
    )
    with server:
        base = f"http://127.0.0.1:{server.bound_port}"
        status, _, body = _http_get(f"{base}/healthz")
        assert status == 200
        assert json.loads(body) == {"status": "ok"}

        # 依赖未就绪 / 停机阶段：503
        status, _, body = _http_get(f"{base}/readyz")
        assert status == 503
        assert json.loads(body)["status"] == "not_ready"
        state["ready"] = True
        status, _, body = _http_get(f"{base}/readyz")
        assert status == 200
        assert json.loads(body) == {"status": "ready"}

        status, headers, body = _http_get(f"{base}/metrics")
        assert status == 200
        text = body.decode("utf-8")
        assert "gis_jobs_total" in text
        assert "gis_job_duration_seconds" in text
        assert "gis_jobs_in_progress" in text
        assert "text/plain" in headers.get("Content-Type", "")

        # 不存在任何业务 API，未知路径 404；写操作 405。
        for path in ("/", "/api/v1/jobs", "/jobs", "/debug", "/readyz/extra"):
            status, _, _ = _http_get(f"{base}{path}")
            assert status == 404, path
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            status, _ = _http_request(f"{base}/metrics", method)
            assert status == 405, method

    # 停止后端口不再接受连接
    with pytest.raises(OSError):
        _http_get(f"{base}/healthz")


# ----------------------------------------------------------------------
# structlog JSON 日志
# ----------------------------------------------------------------------


def test_json_logs_include_required_fields_and_job_context(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("service-under-test", "INFO")
    try:
        logger = get_logger("test")
        logger.info("service.boot", answer=42)
        bind_job_context(trace_id="trace-abc", job_id=1024, queue="light")
        logger.info("job.hello", progress=50)
        clear_job_context("service-under-test")
        logger.info("job.after_clear")
    finally:
        configure_logging("gis-processor", "INFO")

    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) >= 3
    records = [json.loads(line) for line in lines[:3]]
    first = records[0]
    assert first["event"] == "service.boot"
    assert first["service"] == "service-under-test"
    assert first["traceId"] == "-"
    assert first["jobId"] is None
    assert first["answer"] == 42
    assert "timestamp" in first and "level" in first

    second = records[1]
    assert second["event"] == "job.hello"
    assert second["service"] == "service-under-test"
    assert second["traceId"] == "trace-abc"
    assert second["jobId"] == 1024
    assert second["queue"] == "light"
    assert second["progress"] == 50

    third = records[2]
    assert third["event"] == "job.after_clear"
    assert third["traceId"] == "-"
    assert third["jobId"] is None
