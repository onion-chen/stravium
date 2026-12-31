"""算子抽象、注册表、任务上下文与 GDAL 子进程执行封装。

所有 GDAL/OGR 命令行都通过 :class:`GdalRunner` 以 ``list[str]`` 方式启动独立
子进程，绝不使用 ``shell=True``；执行过程持续检查取消信号与超时上限，并在
退出或终止时回收整个进程组。
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from gis_processor.config import Settings
from gis_processor.logging_setup import get_logger
from gis_processor.models import Dataset, DatasetUpdate, Job

_LOGGER = get_logger(__name__)
_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
# 任何 GDAL 参数（含本地文件名）只要形如 /vsi.../ 或 vsi.../ 即视为虚拟路径并拒绝。
# 本服务只允许把已下载到任务目录内的本地文件路径交给 GDAL，从入口杜绝 SSRF。
_VSI_PATH_RE = re.compile(r"^/?vsi[a-z0-9_]+/", re.IGNORECASE)
_ERROR_TAIL_CHARS = 4000


class HandlerError(RuntimeError):
    """算子执行失败的基类（消息会被截断后写入 gis_jobs.error_message）。"""


class TaskCanceledError(HandlerError):
    """任务收到取消信号（外部取消、租约丢失或优雅停机超时）。"""


class GdalNotFoundError(HandlerError):
    """找不到所需的 GDAL 可执行文件。"""


class UnknownJobTypeError(HandlerError):
    """JobHandler 注册表中不存在对应 job_type 的算子。"""


class GdalTimeoutError(HandlerError):
    """GDAL 子进程超过 TASK_TIMEOUT_SECONDS 限制。"""


class GdalCommandError(HandlerError):
    """GDAL 子进程以非零状态退出。"""

    def __init__(
        self,
        *,
        tool: str,
        returncode: int,
        stderr: str = "",
    ) -> None:
        self.tool = tool
        self.returncode = returncode
        self.stderr = stderr
        tail = (stderr or "").strip()[-_ERROR_TAIL_CHARS:]
        message = f"{tool} 执行失败（exit={returncode}）"
        if tail:
            message = f"{message}: {tail}"
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class CommandResult:
    """一次 GDAL 子进程执行的完整结果。"""

    tool: str
    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    duration_seconds: float


def _quote_libpq_value(value: str) -> str:
    """按 libpq conninfo 规则引用单个值。"""

    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def build_ogr_postgres_conninfo(settings: Settings) -> str:
    """构造供 ogr2ogr 使用的 PostgreSQL 连接串（不包含密码）。

    密码只通过子进程环境变量 ``PGPASSWORD`` 传递，避免出现在 argv 与日志中。
    """

    pairs = [
        ("host", settings.db_host),
        ("port", str(settings.db_port)),
        ("dbname", settings.db_name),
        ("user", settings.db_user),
        ("sslmode", settings.db_sslmode),
        ("connect_timeout", str(max(1, int(settings.db_connect_timeout_seconds)))),
    ]
    conninfo = " ".join(f"{key}={_quote_libpq_value(value)}" for key, value in pairs)
    return f"PG:{conninfo}"


class GdalRunner:
    """在受控子进程中执行 GDAL/OGR 命令。"""

    def __init__(
        self,
        *,
        settings: Settings,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self._settings = settings
        self._cancel_event = cancel_event or threading.Event()

    def _resolve_tool(self, tool: str) -> str:
        if not _TOOL_NAME_RE.fullmatch(tool):
            raise ValueError(f"非法 GDAL 工具名: {tool!r}")
        bin_dir = self._settings.gdal_bin_dir
        if bin_dir is not None:
            filename = tool
            if os.name == "nt" and not filename.lower().endswith(".exe"):
                filename = f"{filename}.exe"
            candidate = bin_dir / filename
            if candidate.is_file():
                return str(candidate)
            raise GdalNotFoundError(f"在 GDAL_BIN_DIR={bin_dir} 下找不到 {filename}")
        resolved = shutil.which(tool)
        if not resolved:
            raise GdalNotFoundError(
                f"PATH 中找不到 {tool}；请确认镜像已安装 GDAL 或设置 GDAL_BIN_DIR"
            )
        return resolved

    def _build_env(self, extra_env: Mapping[str, str] | None = None) -> dict[str, str]:
        env = dict(os.environ)
        if self._settings.gdal_cache_max_mb is not None:
            env["GDAL_CACHEMAX"] = str(self._settings.gdal_cache_max_mb)
        if self._settings.gdal_num_threads is not None:
            env["GDAL_NUM_THREADS"] = str(self._settings.gdal_num_threads)
        if extra_env:
            env.update({str(key): str(value) for key, value in extra_env.items()})
        return env

    def _redact_args(self, args: Sequence[str]) -> list[str]:
        return ["PG:<redacted>" if item.startswith("PG:") else item for item in args]

    def run(
        self,
        args: Sequence[str],
        *,
        extra_env: Mapping[str, str] | None = None,
        input_text: str | None = None,
        timeout: float | None = None,
        cwd: Path | str | None = None,
        check: bool = True,
    ) -> CommandResult:
        """执行 GDAL 命令并强制施加超时与取消检查。

        ``args`` 的第一项是工具名（如 ``gdalinfo``），后续参数原样作为 argv
        传给子进程。命令不经过 shell，因此文件名中的空格、引号等不会被解释。
        """

        if not args or not all(isinstance(item, str) for item in args):
            raise ValueError("命令参数必须是非空 list[str]")
        for item in args[1:]:
            if _VSI_PATH_RE.match(item):
                raise HandlerError(f"禁止向 GDAL 传入虚拟路径参数（SSRF 防护）: {item!r}")
        tool = args[0]
        executable = self._resolve_tool(tool)
        command = [executable, *args[1:]]
        effective_timeout = (
            float(self._settings.task_timeout_seconds) if timeout is None else float(timeout)
        )
        if effective_timeout <= 0:
            raise ValueError("timeout 必须大于 0")
        if self._cancel_event.is_set():
            raise TaskCanceledError(f"任务已取消，未启动 {tool}")

        env = self._build_env(extra_env)
        work_cwd = Path(cwd) if cwd is not None else self._settings.work_dir
        work_cwd.mkdir(parents=True, exist_ok=True)
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "stdin": subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            "env": env,
            "cwd": str(work_cwd),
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

        _LOGGER.debug(
            "gdal.command_start",
            tool=tool,
            args=self._redact_args(args[1:]),
            timeoutSeconds=effective_timeout,
        )
        start = time.monotonic()
        try:
            proc = subprocess.Popen(command, **popen_kwargs)
        except FileNotFoundError as exc:
            raise GdalNotFoundError(f"找不到 GDAL 可执行文件: {tool}") from exc
        except OSError as exc:
            raise HandlerError(f"启动 {tool} 失败: {exc}") from exc

        # 将 stdin 内容一次性写入后关闭，随后用 communicate() 轮询以避免管道死锁。
        if input_text is not None and proc.stdin is not None:
            try:
                proc.stdin.write(input_text)
            except (BrokenPipeError, OSError):
                pass
            finally:
                with suppress(OSError):
                    proc.stdin.close()
                proc.stdin = None  # type: ignore[assignment]

        deadline = start + effective_timeout
        stdout = ""
        stderr = ""
        timed_out = False
        canceled = False
        try:
            while True:
                if self._cancel_event.is_set():
                    canceled = True
                    self._terminate(proc)
                    stdout, stderr = self._communicate_after_kill(proc)
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    self._terminate(proc)
                    stdout, stderr = self._communicate_after_kill(proc)
                    break
                wait_slice = min(self._settings.gdal_command_poll_seconds, remaining)
                try:
                    stdout, stderr = proc.communicate(timeout=max(0.01, wait_slice))
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            # 任何未预期异常（含 KeyboardInterrupt）都必须先清理子进程。
            self._terminate(proc)
            self._communicate_after_kill(proc)
            raise

        duration = time.monotonic() - start
        returncode = proc.returncode if proc.returncode is not None else -1
        result = CommandResult(
            tool=tool,
            args=tuple(args),
            returncode=returncode,
            stdout=stdout or "",
            stderr=stderr or "",
            duration_seconds=duration,
        )
        if canceled:
            _LOGGER.info("gdal.command_canceled", tool=tool, durationSeconds=round(duration, 3))
            raise TaskCanceledError(f"{tool} 被取消")
        if timed_out:
            _LOGGER.warning(
                "gdal.command_timeout",
                tool=tool,
                timeoutSeconds=effective_timeout,
                durationSeconds=round(duration, 3),
            )
            raise GdalTimeoutError(f"{tool} 执行超过 TASK_TIMEOUT_SECONDS={effective_timeout:g}s")
        if check and returncode != 0:
            _LOGGER.warning(
                "gdal.command_failed",
                tool=tool,
                returncode=returncode,
                durationSeconds=round(duration, 3),
            )
            raise GdalCommandError(tool=tool, returncode=returncode, stderr=result.stderr)
        _LOGGER.info(
            "gdal.command_finished",
            tool=tool,
            returncode=returncode,
            durationSeconds=round(duration, 3),
        )
        return result

    @staticmethod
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
            try:
                proc.terminate()
            except OSError:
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

    @staticmethod
    def _communicate_after_kill(proc: subprocess.Popen[str]) -> tuple[str, str]:
        """回收被终止的子进程并尽力读出已有输出。"""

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


@dataclass(slots=True)
class JobContext:
    """传给 JobHandler 的受控执行上下文。

    算子只通过该对象访问任务目录、对象存储、Repository 与 GDAL 子进程，
    不应自行创建子进程或使用 shell。
    """

    job: Job
    dataset: Dataset | None
    settings: Settings
    repository: Any
    storage: Any
    runner: GdalRunner
    job_dir: Path
    cancel_event: threading.Event
    progress_callback: Callable[[int], None]
    result_json: dict[str, Any] = field(default_factory=dict)
    _logger: Any = field(default=None, repr=False)

    def __post_init__(self) -> None:
        for directory in (self.input_dir, self.scratch_dir, self.output_dir):
            directory.mkdir(parents=True, exist_ok=True)
        if self._logger is None:
            self._logger = get_logger(self.__class__.__name__)

    @property
    def input_dir(self) -> Path:
        """下载输入与解压归档的目录。"""

        return self.job_dir / "input"

    @property
    def scratch_dir(self) -> Path:
        """中间产物目录（随任务结束一并删除）。"""

        return self.job_dir / "scratch"

    @property
    def output_dir(self) -> Path:
        """最终产物上传前的落盘目录。"""

        return self.job_dir / "output"

    def report_progress(self, percent: int) -> None:
        """上报当前尝试的整数进度（0-100），由 Worker 负责节流与持久化。"""

        self.progress_callback(int(percent))

    def check_cancelled(self) -> None:
        """若任务已被取消/失去租约/停机超时，抛出 TaskCanceledError。"""

        if self.cancel_event.is_set():
            raise TaskCanceledError("任务取消信号已触发")

    def set_result(self, result: Mapping[str, Any]) -> None:
        """记录算子产物摘要（工具箱任务由 Worker 回写 ``gis_jobs.result_json``）。"""

        if not isinstance(result, Mapping):
            raise HandlerError("result_json 必须是 JSON 对象")
        self.result_json = dict(result)

    def run_gdal(
        self,
        args: Sequence[str],
        *,
        extra_env: Mapping[str, str] | None = None,
        input_text: str | None = None,
        timeout: float | None = None,
    ) -> CommandResult:
        """在独立子进程中执行 GDAL 命令，自动绑定当前任务目录与取消信号。"""

        self.check_cancelled()
        return self.runner.run(
            args,
            extra_env=extra_env,
            input_text=input_text,
            timeout=timeout,
            cwd=self.job_dir,
        )

    def postgres_env(self) -> dict[str, str]:
        """返回 ogr2ogr 连接 PostgreSQL 所需的子进程环境（密码不经 argv）。"""

        return {"PGPASSWORD": self.settings.db_password.get_secret_value()}

    def postgres_ogr_conninfo(self) -> str:
        """返回供 ogr2ogr 使用的 ``PG:`` 连接串（无密码）。"""

        return build_ogr_postgres_conninfo(self.settings)


class JobHandler(ABC):
    """异步地理处理算子基类。"""

    job_type: ClassVar[str]

    @abstractmethod
    def run(self, ctx: JobContext) -> DatasetUpdate:
        """执行任务并返回需原子写回的 gis_datasets 字段；失败时抛出异常。"""


class HandlerRegistry:
    """job_type -> JobHandler 的插件注册表。"""

    def __init__(self, handlers: Iterable[JobHandler] | None = None) -> None:
        self._handlers: dict[str, JobHandler] = {}
        for handler in handlers or ():
            self.register(handler)

    def register(self, handler: JobHandler) -> None:
        """注册算子；job_type 必须非空且不可重复注册。"""

        job_type = getattr(handler, "job_type", "")
        if not isinstance(job_type, str) or not job_type.strip():
            raise ValueError("JobHandler.job_type 必须是非空字符串")
        if job_type in self._handlers:
            raise ValueError(f"job_type 重复注册: {job_type}")
        self._handlers[job_type] = handler

    def get(self, job_type: str) -> JobHandler:
        """获取算子；未注册时抛出 UnknownJobTypeError。"""

        try:
            return self._handlers[job_type]
        except KeyError as exc:
            raise UnknownJobTypeError(f"未注册的 job_type: {job_type}") from exc

    def job_types(self) -> tuple[str, ...]:
        """返回已注册的 job_type 列表。"""

        return tuple(self._handlers)
