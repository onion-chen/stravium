#!/usr/bin/env python3
"""本地常驻服务监督器：运行 Gunicorn，并在 ``src`` 代码变更后自动重启。

仅用于本机联调/开发容器（生产由容器编排的 restartPolicy/滚动更新负责）。容器内
``/app/src`` 通过只读 bind mount 挂载宿主机源码，本进程轮询源码文件 mtime/size，
检测到变化后优雅停止旧 Gunicorn Master（及其 Uvicorn Worker）并启动新进程；
Gunicorn 异常退出时按退避策略拉起。PID 1（或 tini 之后的首个应用进程）收到
SIGTERM/SIGINT 时转发给 Gunicorn 并等待其优雅退出。
"""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("gis_map_server.dev_supervisor")

SOURCE_ROOT = Path(os.environ.get("DEV_WATCH_DIR", "/app/src")).expanduser()
APP_DIR = Path(os.environ.get("DEV_APP_DIR", "/app")).expanduser()
POLL_INTERVAL_S = max(0.1, float(os.environ.get("DEV_WATCH_POLL_INTERVAL_S", "1.0")))
DEBOUNCE_S = max(0.0, float(os.environ.get("DEV_WATCH_DEBOUNCE_S", "0.4")))
SHUTDOWN_TIMEOUT_S = max(1.0, float(os.environ.get("DEV_SHUTDOWN_TIMEOUT_S", "30")))
RESTART_DELAY_S = max(0.2, float(os.environ.get("DEV_RESTART_DELAY_S", "1.0")))
MAX_RESTART_DELAY_S = max(RESTART_DELAY_S, float(os.environ.get("DEV_MAX_RESTART_DELAY_S", "10")))
STABLE_UPTIME_S = max(1.0, float(os.environ.get("DEV_STABLE_UPTIME_S", "20")))


def configure_logging() -> None:
    logging.basicConfig(
        level=os.environ.get("DEV_SUPERVISOR_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s [supervisor] %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
        force=True,
    )


def snapshot_sources(root: Path) -> dict[str, tuple[int, int]]:
    """返回源码树中 Python 文件的 ``相对路径 -> (mtime_ns, size)`` 快照。"""

    snapshot: dict[str, tuple[int, int]] = {}
    if not root.is_dir():
        return snapshot
    for path in root.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        try:
            key = str(path.relative_to(root))
        except ValueError:  # pragma: no cover - rglob 结果理论上都在 root 内
            continue
        snapshot[key] = (stat.st_mtime_ns, stat.st_size)
    return snapshot


def describe_changes(
    previous: dict[str, tuple[int, int]], current: dict[str, tuple[int, int]]
) -> str:
    """生成变更文件摘要（新增/修改/删除），用于重启日志。"""

    changed: list[str] = []
    for name in sorted(set(previous) | set(current)):
        if name not in previous:
            changed.append(f"+{name}")
        elif name not in current:
            changed.append(f"-{name}")
        elif previous[name] != current[name]:
            changed.append(f"~{name}")
    return ", ".join(changed[:8]) + (" ..." if len(changed) > 8 else "")


def gunicorn_command() -> list[str]:
    """优先使用 PATH 中的 gunicorn，否则以当前 Python 解释器运行 gunicorn 模块。"""

    entrypoint = shutil.which("gunicorn")
    args = ["--config", "python:gis_map_server.gunicorn_conf", "gis_map_server.main:app"]
    if entrypoint:
        return [entrypoint, *args]
    return [sys.executable, "-m", "gunicorn", *args]


def start_gunicorn() -> subprocess.Popen[Any]:
    """启动新的 Gunicorn Master；继承容器环境变量（PG_READ_*/S3_* 等）。"""

    command = gunicorn_command()
    logger.info("starting gunicorn: %s (cwd=%s, watch=%s)", " ".join(command), APP_DIR, SOURCE_ROOT)
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")
    return subprocess.Popen(command, cwd=str(APP_DIR), env=env)


def stop_gunicorn(
    child: subprocess.Popen[Any] | None, *, timeout_s: float = SHUTDOWN_TIMEOUT_S
) -> None:
    """向 Gunicorn Master 发送 SIGTERM 并等待退出；超时后强制终止。"""

    if child is None or child.poll() is not None:
        return
    logger.info("stopping gunicorn pid=%s", child.pid)
    try:
        child.terminate()
    except OSError:
        return
    try:
        child.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        logger.warning("gunicorn pid=%s did not exit in %.0fs; killing", child.pid, timeout_s)
        try:
            child.kill()
            child.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            logger.exception("failed to kill gunicorn pid=%s", child.pid)


def sleep_interruptible(seconds: float, stop_requested: Any) -> None:
    """可被停止信号提前打断的短暂等待。"""

    deadline = time.monotonic() + seconds
    while not stop_requested() and time.monotonic() < deadline:
        time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))


def main() -> int:
    configure_logging()
    stop_requested = False

    def _request_stop(signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        if not stop_requested:
            logger.info(
                "received signal %s; will gracefully stop gunicorn", signal.Signals(signum).name
            )
        stop_requested = True

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)

    if not SOURCE_ROOT.is_dir():
        logger.warning("source watch directory does not exist: %s", SOURCE_ROOT)
    snapshot = snapshot_sources(SOURCE_ROOT)
    logger.info(
        "watching %d Python files under %s (poll=%.2fs, debounce=%.2fs)",
        len(snapshot),
        SOURCE_ROOT,
        POLL_INTERVAL_S,
        DEBOUNCE_S,
    )

    child: subprocess.Popen[Any] | None = None
    backoff = RESTART_DELAY_S
    started_at = 0.0

    def is_stopping() -> bool:
        return stop_requested

    try:
        while not stop_requested:
            if child is None or child.poll() is not None:
                if child is not None:
                    exit_code = child.returncode
                    uptime = time.monotonic() - started_at
                    logger.warning(
                        "gunicorn exited unexpectedly (code=%s, uptime=%.1fs)", exit_code, uptime
                    )
                    child = None
                    if uptime >= STABLE_UPTIME_S:
                        backoff = RESTART_DELAY_S
                    sleep_interruptible(backoff, is_stopping)
                    backoff = min(backoff * 2, MAX_RESTART_DELAY_S)
                    if stop_requested:
                        break
                child = start_gunicorn()
                started_at = time.monotonic()
                snapshot = snapshot_sources(SOURCE_ROOT)

            sleep_interruptible(POLL_INTERVAL_S, is_stopping)
            if stop_requested:
                break
            if child.poll() is not None:
                continue

            current = snapshot_sources(SOURCE_ROOT)
            if current == snapshot:
                continue

            # 编辑/保存/代码生成可能连续写多个文件；短暂防抖后以最终快照为准。
            sleep_interruptible(DEBOUNCE_S, is_stopping)
            if stop_requested:
                break
            current = snapshot_sources(SOURCE_ROOT)
            changes = describe_changes(snapshot, current)
            snapshot = current
            logger.info(
                "source change detected: %s; restarting gunicorn", changes or "(snapshot changed)"
            )
            stop_gunicorn(child)
            child = None
            backoff = RESTART_DELAY_S
    finally:
        stop_gunicorn(child)
        logger.info("supervisor stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
