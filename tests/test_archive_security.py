"""安全 ZIP 解压测试：Zip Slip、符号链接、文件数与解压炸弹限额。"""

from __future__ import annotations

import stat
import struct
import zipfile
from pathlib import Path

import pytest

from gis_processor.security.archive import ArchiveError, safe_extract_zip


def _zip_with(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return path


def test_extract_valid_zip_with_nested_directories(tmp_path: Path) -> None:
    archive = _zip_with(
        tmp_path / "data.zip",
        {
            "cities.shp": b"shp-data",
            "cities.dbf": b"dbf-data",
            "nested/dir/readme.txt": b"hello world",
        },
    )
    target = tmp_path / "out"
    result = safe_extract_zip(archive, target, max_files=10, max_bytes=1024)

    assert result.file_count == 3
    assert result.total_bytes == len(b"shp-data") + len(b"dbf-data") + len(b"hello world")
    assert (target / "nested" / "dir" / "readme.txt").read_bytes() == b"hello world"
    assert all(path.is_relative_to(target.resolve()) for path in result.files)


@pytest.mark.parametrize(
    "member",
    [
        "../evil.txt",
        "a/../../evil.txt",
        "../../evil.txt",
        "/tmp/evil.txt",
        "/etc/passwd",
        "C:/evil.txt",
        "..\\evil.txt",
        "a\\..\\..\\evil.txt",
        "a/./b.txt",
        "./a.txt",
        "a//b.txt",
    ],
)
def test_rejects_zip_slip_and_ambiguous_paths(tmp_path: Path, member: str) -> None:
    archive = _zip_with(tmp_path / "evil.zip", {member: b"pwned"})
    target = tmp_path / "out"

    with pytest.raises(ArchiveError):
        safe_extract_zip(archive, target, max_files=10, max_bytes=1024)

    assert not (tmp_path / "evil.txt").exists()
    assert not (target.parent / "evil.txt").exists()
    assert not any(path.is_file() for path in target.rglob("*")) if target.exists() else True


def test_rejects_windows_drive_absolute_member(tmp_path: Path) -> None:
    archive = _zip_with(tmp_path / "drive.zip", {"D:\\data\\x.txt": b"x"})
    with pytest.raises(ArchiveError, match=r"反斜杠|盘符"):
        safe_extract_zip(archive, tmp_path / "out", max_files=10, max_bytes=1024)


@pytest.mark.parametrize(
    "member",
    [
        "collar.csv ",
        "dir./collar.csv",
        "NUL",
        "con.txt",
        "COM1",
        "a/aux",
        "a:b.txt",
    ],
)
def test_rejects_windows_ambiguous_or_reserved_member_names(tmp_path: Path, member: str) -> None:
    archive = _zip_with(tmp_path / "ambiguous.zip", {member: b"data"})
    target = tmp_path / "out"
    with pytest.raises(ArchiveError, match=r"Windows|冒号|保留设备名"):
        safe_extract_zip(archive, target, max_files=10, max_bytes=1024)
    assert not any(path.is_file() for path in target.rglob("*")) if target.exists() else True


def test_rejects_symlink_member(tmp_path: Path) -> None:
    archive = tmp_path / "link.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        info = zipfile.ZipInfo("link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(ArchiveError, match="符号链接"):
        safe_extract_zip(archive, tmp_path / "out", max_files=10, max_bytes=1024)


def test_rejects_duplicate_members(tmp_path: Path) -> None:
    archive = tmp_path / "dup.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("a.txt", b"one")
        zf.writestr("a.txt", b"two")
    with pytest.raises(ArchiveError, match="重复"):
        safe_extract_zip(archive, tmp_path / "out", max_files=10, max_bytes=1024)


def test_rejects_too_many_files(tmp_path: Path) -> None:
    archive = _zip_with(
        tmp_path / "many.zip",
        {"a.txt": b"a", "b.txt": b"b", "c.txt": b"c"},
    )
    with pytest.raises(ArchiveError, match="MAX_ZIP_FILES"):
        safe_extract_zip(archive, tmp_path / "out", max_files=2, max_bytes=1024)
    assert not (tmp_path / "out").exists() or not any((tmp_path / "out").iterdir())


def test_rejects_compression_bomb_by_declared_size(tmp_path: Path) -> None:
    # 1MB 的零字节内容压缩后只有约 1KB，声明解压大小即应被拒绝。
    archive = _zip_with(tmp_path / "bomb.zip", {"bomb.bin": b"\x00" * (1024 * 1024)})
    with pytest.raises(ArchiveError, match="MAX_EXTRACT_BYTES"):
        safe_extract_zip(
            archive,
            tmp_path / "out",
            max_files=10,
            max_bytes=64 * 1024,
        )
    assert not (tmp_path / "out" / "bomb.bin").exists()


def test_rejects_total_declared_size_over_limit(tmp_path: Path) -> None:
    archive = _zip_with(
        tmp_path / "mixed.zip",
        {"small.txt": b"ok", "large.bin": b"x" * 2000},
    )
    with pytest.raises(ArchiveError, match="MAX_EXTRACT_BYTES"):
        safe_extract_zip(archive, tmp_path / "out", max_files=10, max_bytes=1000)
    assert not (tmp_path / "out" / "large.bin").exists()


def test_rejects_zip_with_lying_size_headers_without_writing_past_limit(
    tmp_path: Path,
) -> None:
    """伪造头部“解压后大小”的 ZIP：无论由实际字节限额还是 zipfile 完整性校验拒绝，都不能落盘。"""

    archive = _zip_with(
        tmp_path / "lying.zip",
        {"bomb.bin": bytes(range(256)) * 800},  # 约 200KB 不可压缩内容
    )
    raw = bytearray(archive.read_bytes())
    central = raw.index(b"PK\x01\x02")
    local = raw.index(b"PK\x03\x04")
    # 把中央目录与本地头的 uncompressed size 伪造成 10 字节，绕过声明大小预检。
    raw[central + 24 : central + 28] = struct.pack("<I", 10)
    raw[local + 22 : local + 26] = struct.pack("<I", 10)
    archive.write_bytes(raw)

    with zipfile.ZipFile(archive) as zf:
        assert zf.infolist()[0].file_size == 10
    with pytest.raises(ArchiveError):
        safe_extract_zip(archive, tmp_path / "out", max_files=10, max_bytes=1000)
    target = tmp_path / "out" / "bomb.bin"
    assert not target.exists() or target.stat().st_size <= 1000


def test_empty_zip_is_reported_as_empty(tmp_path: Path) -> None:
    archive = tmp_path / "empty.zip"
    with zipfile.ZipFile(archive, "w"):
        pass
    result = safe_extract_zip(archive, tmp_path / "out", max_files=10, max_bytes=1024)
    assert result.file_count == 0
    assert result.total_bytes == 0
    assert result.files == ()


def test_rejects_invalid_archive_and_missing_file(tmp_path: Path) -> None:
    not_zip = tmp_path / "fake.zip"
    not_zip.write_bytes(b"this is not a zip archive")
    with pytest.raises(ArchiveError, match="无法打开 ZIP 归档"):
        safe_extract_zip(not_zip, tmp_path / "out", max_files=10, max_bytes=1024)
    with pytest.raises(ArchiveError, match="不存在"):
        safe_extract_zip(tmp_path / "missing.zip", tmp_path / "out", max_files=10, max_bytes=1024)


def test_invalid_limits_raise_value_error(tmp_path: Path) -> None:
    archive = _zip_with(tmp_path / "a.zip", {"a.txt": b"a"})
    with pytest.raises(ValueError):
        safe_extract_zip(archive, tmp_path / "out", max_files=0, max_bytes=10)
    with pytest.raises(ValueError):
        safe_extract_zip(archive, tmp_path / "out", max_files=10, max_bytes=0)
