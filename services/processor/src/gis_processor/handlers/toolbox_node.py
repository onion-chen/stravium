"""工具箱 Node.js 辅助工具定位与受控子进程执行。

工具箱中的 OSGB 转换与 3D Tiles 后处理复用开源 Node 工具
（``@haot/osgb-converter``、``3d-tiles-tools``）。这些工具只通过本模块以
``list[str]`` argv 方式启动独立子进程，绝不经过 shell；执行过程持续检查取消
信号与任务超时，并在退出或终止时回收整个进程组。

脚本与依赖目录约定（按顺序探测）：

1. ``Settings.toolbox_node_modules``（同时以该目录的父目录为脚本目录）；
2. 环境变量 ``TOOLBOX_NODE_MODULES``（同上）；
3. 仓库 ``tools/toolbox-node/node_modules``；
4. 镜像内 ``/opt/toolbox-node/node_modules``；
5. 镜像内 ``/app/tools/toolbox-node/node_modules``。

Node 可执行文件优先取 ``Settings.toolbox_node_bin``，其次环境变量
``TOOLBOX_NODE_BIN``，最后回退到 ``PATH`` 中的 ``node``。
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from gis_processor.handlers.base import (
    CommandResult,
    GdalCommandError,
    GdalTimeoutError,
    HandlerError,
    JobContext,
    TaskCanceledError,
)
from gis_processor.logging_setup import get_logger

_LOGGER = get_logger(__name__)
_VSI_PATH_RE = re.compile(r"^/?vsi[a-z0-9_]+/", re.IGNORECASE)
_ERROR_TAIL_CHARS = 4000


class ToolboxNodeUnavailableError(HandlerError):
    """当前运行环境缺少 Node.js、工具箱脚本或 npm 依赖。"""


@dataclass(frozen=True, slots=True)
class ToolboxNodeRuntime:
    """一次 Node 调用所需的运行时路径。"""

    node: Path
    tools_dir: Path
    modules_dir: Path


def _candidate_tool_dirs(settings: Any) -> list[tuple[Path, Path]]:
    explicit = getattr(settings, "toolbox_node_modules", None)
    if explicit is not None:
        modules = Path(explicit).expanduser().resolve()
        return [(modules.parent, modules)]
    env_value = os.environ.get("TOOLBOX_NODE_MODULES", "").strip()
    if env_value:
        modules = Path(env_value).expanduser().resolve()
        return [(modules.parent, modules)]
    repo_tools = Path(__file__).resolve().parents[3] / "tools" / "toolbox-node"
    return [
        (repo_tools, repo_tools / "node_modules"),
        (Path("/opt/toolbox-node"), Path("/opt/toolbox-node/node_modules")),
        (Path("/app/tools/toolbox-node"), Path("/app/tools/toolbox-node/node_modules")),
    ]


def _resolve_node_binary(settings: Any) -> Path:
    configured = getattr(settings, "toolbox_node_bin", None)
    candidates: list[Path] = []
    if configured is not None:
        candidates.append(Path(configured).expanduser())
    env_value = os.environ.get("TOOLBOX_NODE_BIN", "").strip()
    if env_value:
        candidates.append(Path(env_value).expanduser())
    for candidate in list(candidates):
        if candidate.is_dir():
            candidates.append(candidate / ("node.exe" if os.name == "nt" else "node"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    if candidates:
        raise ToolboxNodeUnavailableError(f"配置的 Node 可执行文件不存在: {candidates[0]}")
    which = shutil.which("node") or (shutil.which("node.exe") if os.name == "nt" else None)
    if not which:
        raise ToolboxNodeUnavailableError(
            "当前运行环境找不到 Node.js；请安装 Node 24 并设置 TOOLBOX_NODE_BIN"
        )
    return Path(which).resolve()


def resolve_toolbox_node(ctx: JobContext) -> ToolboxNodeRuntime:
    """定位 Node 可执行文件、工具箱脚本目录与 npm 依赖目录。"""

    node = _resolve_node_binary(ctx.settings)
    tried: list[str] = []
    for tools_dir, modules_dir in _candidate_tool_dirs(ctx.settings):
        tried.append(str(tools_dir))
        if tools_dir.is_dir() and modules_dir.is_dir():
            return ToolboxNodeRuntime(
                node=node,
                tools_dir=tools_dir.resolve(),
                modules_dir=modules_dir.resolve(),
            )
    raise ToolboxNodeUnavailableError(
        "未找到工具箱 Node 依赖目录（node_modules）；已检查: " + "、".join(tried)
    )


def _resolve_script(base: Path, relative: str, *, label: str) -> Path:
    if not isinstance(relative, str) or not relative.strip():
        raise HandlerError(f"{label} 不能为空")
    pure = PurePosixPath(relative.strip())
    if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        raise HandlerError(f"{label} 必须是工具目录内的相对路径: {relative!r}")
    candidate = (base / pure).resolve()
    base_resolved = base.resolve()
    if not candidate.is_relative_to(base_resolved):
        raise HandlerError(f"{label} 越出工具目录: {relative!r}")
    if not candidate.is_file():
        raise ToolboxNodeUnavailableError(f"找不到工具箱 Node 脚本: {relative}")
    return candidate


def _terminate(proc: subprocess.Popen[str]) -> None:
    """终止子进程及其进程组/进程树，重复调用安全。"""

    if proc.poll() is not None:
        return
    if os.name == "nt":
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        if proc.poll() is None:
            with suppress(OSError):
                proc.kill()
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except ProcessLookupError:
        return
    except OSError:
        with suppress(OSError):
            proc.terminate()
        return
    try:
        proc.wait(timeout=2.0)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, OSError):
        with suppress(OSError):
            proc.kill()


def _communicate_after_kill(proc: subprocess.Popen[str]) -> tuple[str, str]:
    try:
        stdout, stderr = proc.communicate(timeout=5.0)
    except subprocess.TimeoutExpired:
        with suppress(OSError):
            proc.kill()
        try:
            stdout, stderr = proc.communicate(timeout=5.0)
        except subprocess.TimeoutExpired:
            stdout, stderr = "", ""
    return stdout or "", stderr or ""


def _run_node(
    ctx: JobContext,
    runtime: ToolboxNodeRuntime,
    script: Path,
    args: Sequence[str],
    *,
    timeout: float | None,
    extra_env: Mapping[str, str] | None,
) -> CommandResult:
    if not all(isinstance(item, str) for item in args):
        raise ValueError("Node 工具参数必须是 str 列表")
    for item in args:
        if _VSI_PATH_RE.match(item):
            raise HandlerError(f"禁止向外部工具传入虚拟路径参数（SSRF 防护）: {item!r}")
    effective_timeout = (
        float(ctx.settings.task_timeout_seconds) if timeout is None else float(timeout)
    )
    if effective_timeout <= 0:
        raise ValueError("timeout 必须大于 0")
    ctx.check_cancelled()

    env = dict(os.environ)
    env["TOOLBOX_NODE_MODULES"] = str(runtime.modules_dir)
    env["TOOLBOX_NODE_DIR"] = str(runtime.tools_dir)
    if extra_env:
        env.update({str(key): str(value) for key, value in extra_env.items()})

    command = [str(runtime.node), str(script), *args]
    ctx.job_dir.mkdir(parents=True, exist_ok=True)
    popen_kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "stdin": subprocess.DEVNULL,
        "env": env,
        "cwd": str(ctx.job_dir),
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        ) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        popen_kwargs["start_new_session"] = True

    tool_label = f"node:{script.name}"
    _LOGGER.debug(
        "toolbox.node_command_start",
        tool=tool_label,
        args=list(args),
        timeoutSeconds=effective_timeout,
    )
    start = time.monotonic()
    try:
        proc = subprocess.Popen(command, **popen_kwargs)
    except OSError as exc:
        raise ToolboxNodeUnavailableError(f"启动 Node 工具失败: {exc}") from exc

    deadline = start + effective_timeout
    stdout = ""
    stderr = ""
    timed_out = False
    canceled = False
    try:
        while True:
            if ctx.cancel_event.is_set():
                canceled = True
                _terminate(proc)
                stdout, stderr = _communicate_after_kill(proc)
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                _terminate(proc)
                stdout, stderr = _communicate_after_kill(proc)
                break
            wait_slice = min(ctx.settings.gdal_command_poll_seconds, remaining)
            try:
                stdout, stderr = proc.communicate(timeout=max(0.01, wait_slice))
                break
            except subprocess.TimeoutExpired:
                continue
    except BaseException:
        _terminate(proc)
        _communicate_after_kill(proc)
        raise

    duration = time.monotonic() - start
    returncode = proc.returncode if proc.returncode is not None else -1
    result = CommandResult(
        tool=tool_label,
        args=tuple(args),
        returncode=returncode,
        stdout=stdout or "",
        stderr=stderr or "",
        duration_seconds=duration,
    )
    if canceled:
        _LOGGER.info("toolbox.node_command_canceled", tool=tool_label)
        raise TaskCanceledError(f"Node 工具 {script.name} 被取消")
    if timed_out:
        _LOGGER.warning(
            "toolbox.node_command_timeout",
            tool=tool_label,
            timeoutSeconds=effective_timeout,
        )
        raise GdalTimeoutError(f"Node 工具 {script.name} 执行超过 {effective_timeout:g}s")
    if returncode != 0:
        tail = (result.stderr or result.stdout or "").strip()[-_ERROR_TAIL_CHARS:]
        _LOGGER.warning(
            "toolbox.node_command_failed",
            tool=tool_label,
            returncode=returncode,
            durationSeconds=round(duration, 3),
        )
        message = f"Node 工具 {script.name} 执行失败（exit={returncode}）"
        if tail:
            message = f"{message}: {tail}"
        raise GdalCommandError(tool=tool_label, returncode=returncode, stderr=message)
    _LOGGER.info(
        "toolbox.node_command_finished",
        tool=tool_label,
        returncode=returncode,
        durationSeconds=round(duration, 3),
    )
    return result


def run_toolbox_node(
    ctx: JobContext,
    script_name: str,
    args: Sequence[str],
    *,
    timeout: float | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> CommandResult:
    """执行 ``tools/toolbox-node/<script_name>``（Node ESM 包装脚本）。"""

    runtime = resolve_toolbox_node(ctx)
    script = _resolve_script(runtime.tools_dir, script_name, label="Node 工具脚本")
    return _run_node(ctx, runtime, script, args, timeout=timeout, extra_env=extra_env)


def run_toolbox_node_entry(
    ctx: JobContext,
    entry_relative: str,
    args: Sequence[str],
    *,
    timeout: float | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> CommandResult:
    """执行 ``node_modules/<entry_relative>``（如 3d-tiles-tools CLI 入口）。"""

    runtime = resolve_toolbox_node(ctx)
    entry = _resolve_script(runtime.modules_dir, entry_relative, label="Node 工具入口")
    return _run_node(ctx, runtime, entry, args, timeout=timeout, extra_env=extra_env)


__all__ = [
    "ToolboxNodeRuntime",
    "ToolboxNodeUnavailableError",
    "resolve_toolbox_node",
    "run_toolbox_node",
    "run_toolbox_node_entry",
]
