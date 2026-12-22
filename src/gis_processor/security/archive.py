"""安全的 ZIP 解压工具（防 Zip Slip、符号链接逃逸与压缩炸弹）。

解压前完成“声明层面”的校验（路径、文件数、声明解压大小），解压过程中再按
实际写出的字节数二次限流，防止恶意归档伪造 ``file_size`` 头部。
"""

from __future__ import annotations

import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_CHUNK_SIZE = 64 * 1024
# ZIP 通用标志位：bit 0 表示传统加密。
_ZIP_FLAG_ENCRYPTED = 0x1
# UNIX 文件类型位（external_attr 高 16 位）。
_UNIX_MODE_MASK = 0xFFFF
_UNIX_FILE_TYPE_MASK = 0o170000
_UNIX_REGULAR_FILE = 0o100000
#: Windows 保留设备名（不区分大小写；含扩展名形式如 ``CON.txt`` 同样会被 Win32 截断）。
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{index}" for index in range(1, 10)}
    | {f"LPT{index}" for index in range(1, 10)}
)


class ArchiveError(RuntimeError):
    """归档非法、超出安全限额或解压失败。"""


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    """一次成功解压的结果摘要。"""

    files: tuple[Path, ...]
    file_count: int
    total_bytes: int


def _unsafe_name_reason(name: str) -> str | None:
    """检查 ZIP 成员名是否可能造成路径穿越；安全时返回 ``None``。"""

    if not name:
        return "成员名为空"
    if "\x00" in name:
        return "成员名包含 NUL 字符"
    if "\\" in name:
        return "成员名包含反斜杠（跨平台路径分隔符混淆）"
    if name.startswith("/"):
        return "成员名为绝对路径"
    if len(name) >= 2 and name[1] == ":" and name[0].isalpha():
        return "成员名包含 Windows 盘符"
    if ":" in name:
        return "成员名包含冒号（Windows 备用数据流 / 路径歧义）"
    pure = PurePosixPath(name)
    if pure.is_absolute() or ".." in pure.parts:
        return "成员名包含路径穿越片段"
    if any(part in ("", ".") for part in name.split("/")):
        return "成员名包含空路径段或 '.' 片段"
    for part in name.split("/"):
        # Windows 会静默剥离路径段末尾的空格/点，可能导致不同 ZIP 成员写到同一
        # 磁盘文件；直接拒绝以消除跨平台歧义。
        if part != part.rstrip(" ."):
            return "成员名路径段以空格或点结尾（Windows 路径歧义）"
        device_stem = part.split(".", 1)[0].upper().rstrip(" ")
        if device_stem in _WINDOWS_RESERVED_NAMES:
            return f"成员名使用 Windows 保留设备名: {part!r}"
    return None


def safe_extract_zip(
    zip_path: Path | str,
    extract_dir: Path | str,
    *,
    max_files: int,
    max_bytes: int,
) -> ExtractionResult:
    """将 ZIP 安全解压到 ``extract_dir``。

    安全约束：

    - 逐条解析成员目标路径，并强制 ``target.resolve().is_relative_to(root)``；
    - 拒绝绝对路径、盘符、反斜杠、``..``、符号链接/特殊文件与重复目标；
    - 文件总数不得超过 ``max_files``；
    - 声明解压总大小与实际写出总字节数均不得超过 ``max_bytes``。

    失败时抛出 :class:`ArchiveError`；调用方仍应在 ``finally`` 中清理任务目录。
    """

    if max_files < 1 or max_bytes < 1:
        raise ValueError("max_files 与 max_bytes 必须为正整数")

    archive = Path(zip_path)
    if not archive.is_file():
        raise ArchiveError(f"ZIP 文件不存在: {archive.name}")

    root = Path(extract_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)

    try:
        zf = zipfile.ZipFile(archive, "r")
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise ArchiveError(f"无法打开 ZIP 归档: {exc}") from exc

    with zf:
        infos = zf.infolist()
        file_entries: list[tuple[zipfile.ZipInfo, Path]] = []
        declared_bytes = 0
        seen: set[Path] = set()

        for info in infos:
            name = info.filename
            # 目录条目无需落盘；但仍校验其名称，避免后续误用。
            is_directory = name.endswith("/")
            reason = _unsafe_name_reason(name.rstrip("/") if is_directory else name)
            if is_directory:
                if reason is not None:
                    raise ArchiveError(f"非法 ZIP 目录条目 {name!r}: {reason}")
                continue
            if reason is not None:
                raise ArchiveError(f"非法 ZIP 成员 {name!r}: {reason}")

            unix_mode = (info.external_attr >> 16) & _UNIX_MODE_MASK
            file_type = unix_mode & _UNIX_FILE_TYPE_MASK
            if stat.S_ISLNK(unix_mode):
                raise ArchiveError(f"拒绝解压符号链接成员: {name!r}")
            if file_type not in (0, _UNIX_REGULAR_FILE):
                raise ArchiveError(f"拒绝解压非常规文件成员: {name!r}")
            if info.flag_bits & _ZIP_FLAG_ENCRYPTED:
                raise ArchiveError(f"不支持解压加密成员: {name!r}")

            target = (root / name).resolve()
            if target == root or not target.is_relative_to(root):
                raise ArchiveError(f"ZIP 成员路径越出解压目录: {name!r}")
            if target in seen:
                raise ArchiveError(f"ZIP 中存在重复目标路径: {name!r}")
            seen.add(target)

            file_entries.append((info, target))
            if len(file_entries) > max_files:
                raise ArchiveError(f"ZIP 文件数超过上限 MAX_ZIP_FILES={max_files}")
            declared_bytes += max(0, int(info.file_size))
            if declared_bytes > max_bytes:
                raise ArchiveError(f"ZIP 声明解压大小超过上限 MAX_EXTRACT_BYTES={max_bytes}")

        written_total = 0
        extracted: list[Path] = []
        try:
            for info, target in file_entries:
                target.parent.mkdir(parents=True, exist_ok=True)
                # 目录创建后再次确认父目录仍在解压根目录内。
                if not target.parent.resolve().is_relative_to(root):
                    raise ArchiveError(f"ZIP 成员父目录越出解压目录: {info.filename!r}")
                try:
                    source = zf.open(info, "r")
                except (RuntimeError, NotImplementedError, zipfile.BadZipFile, OSError) as exc:
                    raise ArchiveError(f"无法读取 ZIP 成员 {info.filename!r}: {exc}") from exc
                with source, target.open("wb") as sink:
                    while True:
                        chunk = source.read(_CHUNK_SIZE)
                        if not chunk:
                            break
                        written_total += len(chunk)
                        if written_total > max_bytes:
                            raise ArchiveError(
                                f"ZIP 实际解压字节数超过上限 MAX_EXTRACT_BYTES={max_bytes}"
                            )
                        sink.write(chunk)
                extracted.append(target)
        except ArchiveError:
            raise
        except (zipfile.BadZipFile, OSError, ValueError, RuntimeError) as exc:
            raise ArchiveError(f"ZIP 解压失败: {exc}") from exc

    return ExtractionResult(
        files=tuple(extracted),
        file_count=len(extracted),
        total_bytes=written_total,
    )
