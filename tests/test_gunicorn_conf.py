"""Gunicorn 启动配置的纯函数测试：CFS 配额到 Worker 数量的换算。"""

from __future__ import annotations

from gis_map_server.gunicorn_conf import _default_workers, _quota_cpus


def test_quota_cpus_rounds_up_and_handles_unlimited_or_invalid_values():
    assert _quota_cpus("200000", "100000") == 2
    assert _quota_cpus("250000", "100000") == 3
    assert _quota_cpus("50000", "100000") == 1
    assert _quota_cpus("150000", "100000") == 2
    assert _quota_cpus("max", "100000") is None
    assert _quota_cpus("-1", "100000") is None
    assert _quota_cpus("0", "100000") is None
    assert _quota_cpus("bad", "100000") is None
    assert _quota_cpus(None, "100000") is None
    assert _quota_cpus("100000", "0") is None


def test_default_workers_is_positive_and_respects_env_override_shape():
    assert _default_workers() >= 1
    import gis_map_server.gunicorn_conf as conf

    assert conf.workers >= 1
    assert conf.worker_class == "uvicorn_worker.UvicornWorker"
    assert conf.preload_app is False
    assert conf.timeout >= 30
    assert conf.max_requests >= 1
