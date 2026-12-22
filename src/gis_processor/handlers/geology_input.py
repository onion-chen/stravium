"""``build_geology_model`` 钻孔表输入加载：CSV / XLSX / 已安全解压的 ZIP 目录。

本模块只做“读表”：把直接上传的 ``.csv`` / ``.xlsx`` 或 ZIP 安全解压后的目录
规范化为 :class:`RawTables`。**不做**主键唯一、外键完整、深度拓扑、数值范围、
层序或几何共线性校验（这些由核心质检完成），也不做坐标解析与投影。

支持的输入
==========

- 直接 ``.csv``：单表（每行一条分层记录，孔口字段冗余重复）。编码按
  UTF-8 BOM / UTF-8 / GB18030（以及带 BOM 的 UTF-16）探测；分隔符在逗号、制表符、
  分号之间按表头列数与行一致性自动选择；使用标准库 ``csv``，支持引号、转义引号与
  引号内换行。
- 直接 ``.xlsx``：``collar`` + ``strata`` 双 Sheet（Sheet 名去空白、大小写不敏感），
  或按表头分类的双表 / 单表，或单个单表 Sheet。纯标准库解析 OOXML：sharedStrings、
  inlineStr、str、数值、布尔、公式缓存值、稀疏单元格/行、列字母引用、1900/1904
  日期系统与日期样式。
- 目录（ZIP 安全解压根，可含可选的单层顶层包装目录、子目录）：``collar.csv`` +
  ``strata.csv``（文件名大小写不敏感）或 XLSX（按上面规则）。递归扫描并忽略隐藏
  文件/目录、``__MACOSX``、``~$`` 临时文件与符号链接。

规范化约定
==========

- 表头去 BOM/首尾空白后转为 lower_snake：camelCase、PascalCase、空格/连字符/
  点号分隔均可（``holeId`` / ``Hole ID`` / ``HOLE_ID`` → ``hole_id``），大小写不敏感。
  规范化后重复的列直接报错；空列名（含尾部空列）忽略，若其下有数据则给出 Warning。
- 所有单元格值 ``strip`` 并去除 BOM；行内缺失单元格补 ``""``；数据列多于表头报错。
- 未知列按同样规则规范化后保留在行字典中，不丢弃。
- ``single_table`` 模式：``collar_rows`` 与 ``strata_rows`` **均为全部数据行**（每行
  一条分层记录，含完整并集列；不做去重/合并）。孔口字段跨行不一致由核心质检自行
  发现与报错，本模块不重复校验、不产生重复字段 Warning。
- ``two_table`` 模式：``collar_rows`` / ``strata_rows`` 分别来自孔口表与地层表。
- ``survey_date`` 尽力规范为 ``YYYY-MM-DD``：XLSX 日期样式单元格、XLSX 数值序列号
  以及 ``YYYY/M/D``、``YYYYMMDD`` 文本；四位纯数字（如年份）不当作序列号。
- 不校验必填字段的数值/空值，只校验“必填列存在 + 至少一行数据”。

歧义与确定性
============

- 目录中同时存在 ``collar.csv`` 与 ``strata.csv`` 时优先按双表解析；其它文件若也
  构成钻孔表候选则报歧义错误（无法解析的文件忽略并 Warning）。
- 否则按表头分类所有 CSV/XLSX：唯一单表候选、或唯一“孔口表 × 地层表”组合时采用；
  多个候选（多个单表、多个 collar/strata、单表与双表并存等）一律报中文歧义错误，
  不做任意挑选。
- XLSX 工作表命名：并集表头（flat union）默认是单表——即使表名为 ``collar`` /
  ``strata``（常见单表模板可能把唯一 Sheet 命名为 collar）。只有并集表能配到**专用**
  的另一半（纯地层表/纯孔口表，或名为 ``collar``/``strata`` 且含对应必填列的另一张
  表）时，才按 ``collar`` + ``strata`` 命名优先组成双表。多张并集表并存（如
  ``collar`` + ``data``）时，除恰好是命名 ``collar`` + ``strata`` 这一对外，各并集表
  都是独立单表候选并报歧义错误，不会静默丢弃任何 flat 表。
- 错误统一抛 :class:`GeologyInputError`（``ValueError`` 子类），消息为中文并带
  来源文件/工作表/行号/列名等上下文。
"""

from __future__ import annotations

import csv
import io
import math
import os
import posixpath
import re
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree as ET

__all__ = [
    "COLLAR_OPTIONAL_FIELDS",
    "COLLAR_REQUIRED_FIELDS",
    "SINGLE_OPTIONAL_FIELDS",
    "SINGLE_REQUIRED_FIELDS",
    "STRATA_OPTIONAL_FIELDS",
    "STRATA_REQUIRED_FIELDS",
    "GeologyInputError",
    "RawTables",
    "load_tables_from_directory",
    "load_tables_from_file",
]

# ---------------------------------------------------------------------------
# 字段契约
# ---------------------------------------------------------------------------

#: 孔口表必填列（canonical lower_snake）。
COLLAR_REQUIRED_FIELDS: tuple[str, ...] = (
    "hole_id",
    "x",
    "y",
    "elevation",
    "total_depth",
)
#: 孔口表可选列。
COLLAR_OPTIONAL_FIELDS: tuple[str, ...] = (
    "hole_name",
    "hole_type",
    "vertical_datum",
    "survey_date",
    "remarks",
)
#: 地层分层表必填列。
STRATA_REQUIRED_FIELDS: tuple[str, ...] = (
    "hole_id",
    "layer_seq",
    "stratum_code",
    "stratum_name",
    "top_depth",
    "bottom_depth",
)
#: 地层分层表可选列。
STRATA_OPTIONAL_FIELDS: tuple[str, ...] = (
    "lithology_code",
    "geologic_age",
    "genesis",
    "description",
)
#: 单表模式必填列：孔口表与地层表必填列的并集（``hole_id`` 只出现一次）。
SINGLE_REQUIRED_FIELDS: tuple[str, ...] = (
    "hole_id",
    "x",
    "y",
    "elevation",
    "total_depth",
    "layer_seq",
    "stratum_code",
    "stratum_name",
    "top_depth",
    "bottom_depth",
)
#: 单表模式可选列：两表可选列的并集。
SINGLE_OPTIONAL_FIELDS: tuple[str, ...] = (
    "hole_name",
    "hole_type",
    "vertical_datum",
    "survey_date",
    "remarks",
    "lithology_code",
    "geologic_age",
    "genesis",
    "description",
)
#: 直接 CSV 的最大字节数（与 XLSX 限额一起防止误传超大文件耗尽内存）。
_CSV_MAX_BYTES = 128 * 1024 * 1024

#: XLSX（OOXML 压缩包）安全限额。
_XLSX_MAX_MEMBERS = 1024
_XLSX_MAX_TOTAL_BYTES = 256 * 1024 * 1024
_XLSX_MAX_PART_BYTES = 128 * 1024 * 1024
_XLSX_MAX_CELLS = 2_000_000
#: 稀疏行按“列范围”展开后的累计槽位上限，防止大量远列单元格造成内存放大。
_XLSX_MAX_GRID_SLOTS = 4_000_000
_XLSX_MAX_COLUMNS = 16384  # Excel 2007+ 最大列数（XFD）

_CSV_DELIMITERS: tuple[str, ...] = (",", "\t", ";")
_TRUE_TEXT = frozenset({"1", "true", "TRUE"})
_FALSE_TEXT = frozenset({"0", "false", "FALSE"})

#: Excel 内置数字格式中可判定为日期/时间格式的编号。
_BUILTIN_FORMAT_KINDS: dict[int, str] = {
    **{fmt_id: "date" for fmt_id in (14, 15, 16, 17, 22, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36)},
    **{fmt_id: "time" for fmt_id in (18, 19, 20, 21, 45, 46, 47)},
    **{fmt_id: "date" for fmt_id in range(50, 59)},
}

_CAMEL_ACRONYM_RE = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
_CAMEL_WORD_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_NON_WORD_RE = re.compile(r"[^\w]+", re.UNICODE)
_MULTI_UNDERSCORE_RE = re.compile(r"_+")
_CELL_REF_RE = re.compile(r"^([A-Za-z]{1,3})(\d+)$")
_EXCEL_SERIAL_TEXT_RE = re.compile(r"^\d+(?:\.\d+)?$")
_ISO_DATE_TEXT_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T].*)?$")
_COMPACT_DATE_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


class GeologyInputError(ValueError):
    """钻孔输入表无法读取、结构非法或存在歧义时抛出的中文错误。"""


@dataclass(frozen=True, slots=True)
class RawTables:
    """规范化后的原始钻孔表；字段均为去空白后的字符串，不保证数值合法。"""

    collar_rows: tuple[dict[str, str], ...]
    strata_rows: tuple[dict[str, str], ...]
    mode: Literal["two_table", "single_table"]
    source_format: str
    source_files: tuple[str, ...]
    source_container: str
    sheet_names: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# 通用小工具：清洗、表头规范化、日期与序列号
# ---------------------------------------------------------------------------


def _clean_value(value: str | None) -> str:
    """去除 BOM 与首尾空白；``None`` 视为空串。"""

    if value is None:
        return ""
    return value.replace("\ufeff", "").strip()


def _normalise_header(raw: str) -> str:
    """把原始表头规范为 lower_snake；空/仅符号的表头返回空串。"""

    text = _clean_value(raw)
    if not text:
        return ""
    text = _CAMEL_ACRONYM_RE.sub("_", text)
    text = _CAMEL_WORD_RE.sub("_", text)
    text = text.lower()
    text = _NON_WORD_RE.sub("_", text)
    return _MULTI_UNDERSCORE_RE.sub("_", text).strip("_")


def _excel_serial_to_datetime(serial: float, *, is_1904: bool) -> datetime | None:
    """把 Excel 日期序列号转为 ``datetime``；非法/越界返回 ``None``。"""

    if not math.isfinite(serial) or serial < 0 or serial > 2958465.999999:
        return None
    days = math.floor(serial)
    fraction = serial - days
    if not is_1904 and days == 60:
        # 1900 日期系统虚构的 1900-02-29，无法用 datetime 表示，保持原值。
        return None
    base = datetime(1904, 1, 1) if is_1904 else datetime(1899, 12, 30)
    if not is_1904 and days < 60:
        base = datetime(1899, 12, 31)
    seconds = round(fraction * 86400)
    if seconds >= 86400:
        days += 1
        seconds -= 86400
    try:
        return base + timedelta(days=days, seconds=seconds)
    except OverflowError:
        return None


def _format_excel_serial(serial: float, *, is_1904: bool, time_only: bool) -> str | None:
    """把 Excel 序列号格式化为 ``YYYY-MM-DD`` 或 ``HH:MM:SS``。"""

    moment = _excel_serial_to_datetime(serial, is_1904=is_1904)
    if moment is None:
        return None
    return moment.strftime("%H:%M:%S") if time_only else moment.strftime("%Y-%m-%d")


def _normalise_survey_date(value: str, *, is_1904: bool = False) -> str:
    """对 ``survey_date`` 做尽力而为的日期规范化，失败时原样返回。"""

    text = value.strip()
    if not text:
        return ""
    if _EXCEL_SERIAL_TEXT_RE.match(text):
        serial = float(text)
        # 四位整数更可能是年份（如 "2024"），不当作序列号；现代日期序列号通常为 5 位。
        if 1000.0 <= serial <= 2958465.0 and not 1900.0 <= serial <= 2200.0:
            formatted = _format_excel_serial(serial, is_1904=is_1904, time_only=False)
            if formatted is not None:
                return formatted
        # 不在序列号范围内的纯数字继续尝试紧凑日期（如 "20240105"）。
    match = _ISO_DATE_TEXT_RE.match(text)
    if match is not None:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
        except ValueError:
            return text
    match = _COMPACT_DATE_RE.match(text)
    if match is not None:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
        except ValueError:
            return text
    return text


# ---------------------------------------------------------------------------
# 内部表结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Table:
    """一张已规范化的二维表（表头 + 数据行 + 行号）。"""

    source: str
    file_name: str
    header_row_no: int
    columns: tuple[str, ...]
    rows: tuple[dict[str, str], ...]
    row_numbers: tuple[int, ...]
    sheet_name: str | None = None
    warnings: tuple[str, ...] = ()

    def has_all(self, required: Sequence[str]) -> bool:
        columns = set(self.columns)
        return all(field in columns for field in required)

    def missing(self, required: Sequence[str]) -> tuple[str, ...]:
        columns = set(self.columns)
        return tuple(field for field in required if field not in columns)

    def kind(self) -> str:
        """按表头判断：single / collar / strata / unknown（single 优先）。"""

        if self.has_all(SINGLE_REQUIRED_FIELDS):
            return "single"
        if self.has_all(COLLAR_REQUIRED_FIELDS):
            return "collar"
        if self.has_all(STRATA_REQUIRED_FIELDS):
            return "strata"
        return "unknown"


def _missing_summary(table: _Table) -> str:
    """为“表头不符合规范”的表生成缺失列说明（中文）。"""

    parts: list[str] = []
    for label, required in (
        ("单表", SINGLE_REQUIRED_FIELDS),
        ("孔口表", COLLAR_REQUIRED_FIELDS),
        ("地层表", STRATA_REQUIRED_FIELDS),
    ):
        missing = table.missing(required)
        if missing:
            parts.append(f"按{label}缺少 {', '.join(missing)}")
        else:
            parts.append(f"按{label}字段完整")
    return "；".join(parts)


def _build_table(
    *,
    source: str,
    file_name: str,
    header_row_no: int,
    header_cells: Sequence[str],
    data_rows: Sequence[tuple[int, Sequence[str]]],
    sheet_name: str | None = None,
    date1904: bool = False,
) -> _Table:
    """校验表头/行宽并把原始网格规范化为 :class:`_Table`。"""

    canonical: list[str | None] = []
    first_index: dict[str, int] = {}
    duplicate_indices: dict[str, list[int]] = {}
    for index, raw in enumerate(header_cells):
        name = _normalise_header(raw)
        if not name:
            canonical.append(None)
            continue
        if name in first_index:
            duplicate_indices.setdefault(name, [first_index[name]]).append(index)
        else:
            first_index[name] = index
        canonical.append(name)
    if not first_index:
        raise GeologyInputError(f"{source} 表头为空，未找到有效列名")
    if duplicate_indices:
        details = "；".join(
            f"{name}（第 {', '.join(str(index + 1) for index in indices)} 列）"
            for name, indices in duplicate_indices.items()
        )
        raise GeologyInputError(f"{source} 表头存在重复列（规范化后）: {details}")
    while canonical and canonical[-1] is None:
        canonical.pop()
    width = len(canonical)
    blank_columns = [index for index, name in enumerate(canonical) if name is None]

    local_warnings: list[str] = []
    rows: list[dict[str, str]] = []
    row_numbers: list[int] = []
    blank_columns_warned = False
    for row_no, cells in data_rows:
        cleaned = [_clean_value(cell) for cell in cells]
        if any(cleaned[width:]):
            last_column = max(index for index, value in enumerate(cleaned) if value) + 1
            raise GeologyInputError(
                f"{source} 第 {row_no} 行有 {last_column} 列数据，超过表头的 {width} 列"
            )
        if not any(cleaned[:width]):
            continue
        if (
            blank_columns
            and not blank_columns_warned
            and any(cleaned[index] for index in blank_columns)
        ):
            columns_text = ", ".join(str(index + 1) for index in blank_columns)
            local_warnings.append(
                f"{source} 表头存在空列名（第 {columns_text} 列），已忽略这些列的数据"
            )
            blank_columns_warned = True
        row: dict[str, str] = {}
        for index, name in enumerate(canonical):
            if name is None:
                continue
            row[name] = cleaned[index] if index < len(cleaned) else ""
        if "survey_date" in row:
            row["survey_date"] = _normalise_survey_date(row["survey_date"], is_1904=date1904)
        rows.append(row)
        row_numbers.append(row_no)

    if not rows:
        raise GeologyInputError(f"{source} 只有表头，没有数据行")
    return _Table(
        source=source,
        file_name=file_name,
        header_row_no=header_row_no,
        columns=tuple(first_index.keys()),
        rows=tuple(rows),
        row_numbers=tuple(row_numbers),
        sheet_name=sheet_name,
        warnings=tuple(local_warnings),
    )


# ---------------------------------------------------------------------------
# CSV 解析
# ---------------------------------------------------------------------------


def _decode_csv(raw: bytes, source: str) -> str:
    """按 UTF-8 BOM / UTF-16 BOM / UTF-8 / GB18030 顺序解码 CSV 字节。"""

    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise GeologyInputError(
                f"{source} 带有 UTF-8 BOM，但内容不是合法 UTF-8: {exc}"
            ) from exc
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise GeologyInputError(f"{source} 的 UTF-16 编码无法解析: {exc}") from exc
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("gb18030")
        except UnicodeDecodeError as exc:
            raise GeologyInputError(f"{source} 编码无法识别（已尝试 UTF-8 与 GB18030）") from exc


def _detect_delimiter(text: str) -> str:
    """在逗号/制表符/分号中选出最可能的 CSV 分隔符（表头列数优先）。"""

    sample = text[:65536]
    best_delimiter = ","
    best_score = (0, 0)
    for delimiter in _CSV_DELIMITERS:
        rows: list[list[str]] = []
        try:
            for row in csv.reader(io.StringIO(sample, newline=""), delimiter=delimiter):
                if any(_clean_value(cell) for cell in row):
                    rows.append(row)
                if len(rows) >= 20:
                    break
        except csv.Error:
            continue
        if not rows:
            continue
        width = len(rows[0])
        consistent = sum(1 for row in rows[1:] if len(row) == width)
        score = (width if width > 1 else 0, consistent)
        if score > best_score:
            best_score = score
            best_delimiter = delimiter
    return best_delimiter


def _parse_csv_grid(text: str, source: str) -> tuple[int, list[str], list[tuple[int, list[str]]]]:
    """把 CSV 文本解析为 ``(表头行号, 表头单元格, [(行号, 单元格), ...])``。"""

    delimiter = _detect_delimiter(text)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    rows: list[tuple[int, list[str]]] = []
    try:
        for raw_row in reader:
            if any(_clean_value(cell) for cell in raw_row):
                rows.append((reader.line_num, raw_row))
    except csv.Error as exc:
        raise GeologyInputError(f"{source} 解析失败（第 {reader.line_num} 行附近）: {exc}") from exc
    if not rows:
        raise GeologyInputError(f"{source} 为空或仅包含空行，未找到表头行")
    header_row_no, header_cells = rows[0]
    return header_row_no, header_cells, rows[1:]


def _table_from_csv_path(path: Path, file_name: str) -> _Table:
    """读取一个 CSV 文件并构建 :class:`_Table`（不做角色/必填列校验）。"""

    source = f"CSV 文件 {file_name!r}"
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise GeologyInputError(f"无法读取 {source}：{exc}") from exc
    if size > _CSV_MAX_BYTES:
        raise GeologyInputError(
            f"{source} 过大（{size} 字节，超过上限 {_CSV_MAX_BYTES // (1024 * 1024)} MiB）"
        )
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise GeologyInputError(f"无法读取 {source}：{exc}") from exc
    text = _decode_csv(raw, source)
    if not text.strip():
        raise GeologyInputError(f"{source} 为空，未找到表头行")
    if "\x00" in text:
        raise GeologyInputError(f"{source} 包含 NUL 字符（疑似无 BOM 的 UTF-16 编码），无法解析")
    header_row_no, header_cells, data_rows = _parse_csv_grid(text, source)
    return _build_table(
        source=source,
        file_name=file_name,
        header_row_no=header_row_no,
        header_cells=header_cells,
        data_rows=data_rows,
    )


# ---------------------------------------------------------------------------
# XLSX（OOXML）解析：纯标准库 zipfile + ElementTree
# ---------------------------------------------------------------------------


def _local_name(tag: str) -> str:
    """去掉 ``{namespace}`` 前缀，兼容 transitional / strict OOXML。"""

    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element if _local_name(child.tag) == name]


def _first_child(element: ET.Element, name: str) -> ET.Element | None:
    for child in element:
        if _local_name(child.tag) == name:
            return child
    return None


def _attr_local(element: ET.Element, name: str) -> str | None:
    for key, value in element.attrib.items():
        if key == name or _local_name(key) == name:
            return value
    return None


def _parse_xml_root(data: bytes, *, source: str, part: str) -> ET.Element:
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise GeologyInputError(f"XLSX 文件 {source!r} 的 {part} 包含不支持的 DTD/实体声明")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise GeologyInputError(f"XLSX 文件 {source!r} 的 {part} 不是合法 XML: {exc}") from exc


class _XlsxPackage:
    """带大小/成员数/加密限制的 OOXML 只读压缩包封装。"""

    def __init__(self, path: Path, source: str) -> None:
        self._source = source
        try:
            self._zf = zipfile.ZipFile(path, "r")
        except (zipfile.BadZipFile, OSError, ValueError) as exc:
            raise GeologyInputError(
                f"XLSX 文件 {source!r} 不是有效的 OOXML 压缩包（无法打开）: {exc}"
            ) from exc
        try:
            infos = self._zf.infolist()
            if len(infos) > _XLSX_MAX_MEMBERS:
                raise GeologyInputError(
                    f"XLSX 文件 {source!r} 内部文件数量超过上限 {_XLSX_MAX_MEMBERS}"
                )
            declared = sum(max(0, int(info.file_size)) for info in infos)
            if declared > _XLSX_MAX_TOTAL_BYTES:
                raise GeologyInputError(
                    f"XLSX 文件 {source!r} 声明解压总大小超过上限 "
                    f"{_XLSX_MAX_TOTAL_BYTES // (1024 * 1024)} MiB"
                )
            self._infos: dict[str, zipfile.ZipInfo] = {}
            for info in infos:
                if info.is_dir():
                    continue
                key = info.filename.replace("\\", "/")
                while key.startswith("./"):
                    key = key[2:]
                self._infos[key] = info
        except BaseException:
            self._zf.close()
            raise

    def __enter__(self) -> _XlsxPackage:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._zf.close()

    def has(self, name: str) -> bool:
        return name in self._infos

    def read(self, name: str) -> bytes | None:
        """读取部件字节；不存在返回 ``None``；超限/加密/损坏抛中文错误。"""

        info = self._infos.get(name)
        if info is None:
            return None
        if info.flag_bits & 0x1:
            raise GeologyInputError(
                f"XLSX 文件 {self._source!r} 中的部件 {name!r} 已加密，无法解析"
            )
        if int(info.file_size) > _XLSX_MAX_PART_BYTES:
            raise GeologyInputError(
                f"XLSX 文件 {self._source!r} 中的部件 {name!r} 过大（超过上限 "
                f"{_XLSX_MAX_PART_BYTES // (1024 * 1024)} MiB）"
            )
        try:
            with self._zf.open(info, "r") as handle:
                data = handle.read(_XLSX_MAX_PART_BYTES + 1)
        except (
            zipfile.BadZipFile,
            RuntimeError,
            NotImplementedError,
            OSError,
            EOFError,
            ValueError,
            zlib.error,
        ) as exc:
            raise GeologyInputError(
                f"XLSX 文件 {self._source!r} 的部件 {name!r} 读取失败: {exc}"
            ) from exc
        if len(data) > _XLSX_MAX_PART_BYTES:
            raise GeologyInputError(
                f"XLSX 文件 {self._source!r} 中的部件 {name!r} 解压后超过上限 "
                f"{_XLSX_MAX_PART_BYTES // (1024 * 1024)} MiB"
            )
        return data


@dataclass(frozen=True, slots=True)
class _SheetEntry:
    name: str
    state: str
    rel_id: str | None
    sheet_id: str
    ordinal: int


def _read_workbook_entries(package: _XlsxPackage, source: str) -> tuple[list[_SheetEntry], bool]:
    """解析 ``xl/workbook.xml``，返回工作表清单与 1904 日期系统标志。"""

    data = package.read("xl/workbook.xml")
    if data is None:
        raise GeologyInputError(
            f"XLSX 文件 {source!r} 缺少 xl/workbook.xml，不是有效的 Excel 工作簿"
        )
    root = _parse_xml_root(data, source=source, part="xl/workbook.xml")
    date1904 = False
    workbook_pr = _first_child(root, "workbookPr")
    if workbook_pr is not None:
        raw = _attr_local(workbook_pr, "date1904") or ""
        date1904 = raw.strip().lower() in _TRUE_TEXT
    sheets_element = _first_child(root, "sheets")
    entries: list[_SheetEntry] = []
    if sheets_element is not None:
        for ordinal, sheet_element in enumerate(_children(sheets_element, "sheet")):
            name = sheet_element.attrib.get("name") or f"Sheet{ordinal + 1}"
            state = (sheet_element.attrib.get("state") or "visible").strip().lower()
            entries.append(
                _SheetEntry(
                    name=name,
                    state=state,
                    rel_id=_attr_local(sheet_element, "id"),
                    sheet_id=sheet_element.attrib.get("sheetId") or str(ordinal + 1),
                    ordinal=ordinal,
                )
            )
    if not entries:
        raise GeologyInputError(f"XLSX 文件 {source!r} 中没有工作表")
    return entries, date1904


def _resolve_workbook_target(target: str) -> str | None:
    """把 workbook.xml.rels 的 Target 解析为包内 POSIX 路径；越界返回 ``None``。"""

    text = target.strip().replace("\\", "/")
    if not text:
        return None
    if text.startswith("/"):
        path = posixpath.normpath(text.lstrip("/"))
    elif text.startswith("xl/"):
        path = posixpath.normpath(text)
    else:
        path = posixpath.normpath(posixpath.join("xl", text))
    if not path or path == ".." or path.startswith("../") or path.startswith("/"):
        return None
    return path


def _read_workbook_targets(package: _XlsxPackage, source: str) -> dict[str, str]:
    """解析 ``xl/_rels/workbook.xml.rels``，返回 ``rId -> 部件路径``。"""

    data = package.read("xl/_rels/workbook.xml.rels")
    targets: dict[str, str] = {}
    if data is None:
        return targets
    root = _parse_xml_root(data, source=source, part="xl/_rels/workbook.xml.rels")
    for rel in _children(root, "Relationship"):
        rel_id = rel.attrib.get("Id")
        target = rel.attrib.get("Target")
        if not rel_id or not target:
            continue
        if (rel.attrib.get("TargetMode") or "").strip().lower() == "external":
            continue
        resolved = _resolve_workbook_target(target)
        if resolved is not None:
            targets[rel_id] = resolved
    return targets


def _locate_worksheet_part(
    package: _XlsxPackage,
    entry: _SheetEntry,
    targets: dict[str, str],
    source: str,
) -> str:
    """定位工作表 XML 部件：优先关系表，其次按工作表序号/ID 回退。"""

    tried: list[str] = []
    if entry.rel_id:
        target = targets.get(entry.rel_id)
        if target is not None:
            tried.append(target)
            if package.has(target):
                return target
    for fallback in (
        f"xl/worksheets/sheet{entry.ordinal + 1}.xml",
        f"xl/worksheets/sheet{entry.sheet_id}.xml",
    ):
        if fallback in tried:
            continue
        tried.append(fallback)
        if package.has(fallback):
            return fallback
    raise GeologyInputError(
        f"XLSX 文件 {source!r} 中找不到工作表 {entry.name!r} 的数据部件"
        f"（已尝试: {', '.join(tried)}）"
    )


def _rich_text(element: ET.Element) -> str:
    """拼接 sharedStrings ``<si>`` 或 inlineStr ``<is>`` 的富文本，忽略注音。"""

    parts: list[str] = []
    for child in element:
        local = _local_name(child.tag)
        if local == "t":
            parts.append(child.text or "")
        elif local == "r":
            for run_child in child:
                if _local_name(run_child.tag) == "t":
                    parts.append(run_child.text or "")
    return "".join(parts)


def _read_shared_strings(package: _XlsxPackage, source: str) -> list[str]:
    data = package.read("xl/sharedStrings.xml")
    if data is None:
        return []
    root = _parse_xml_root(data, source=source, part="xl/sharedStrings.xml")
    return [_rich_text(si) for si in _children(root, "si")]


def _classify_format_code(format_code: str) -> str | None:
    """判断自定义数字格式是日期、时间还是普通格式（尽力而为）。"""

    text = re.sub(r"\[[^\]]*\]", "", format_code)
    text = re.sub(r'"[^"]*"', "", text)
    text = re.sub(r"\\.", "", text)
    text = re.sub(r"[_*].", "", text)
    text = text.lower()
    if not text or text in {"general", "@"}:
        return None
    if "y" in text or "d" in text:
        return "date"
    if "h" in text or "s" in text:
        return "time"
    if "m" in text:
        return "date"
    return None


def _read_styles(package: _XlsxPackage, source: str) -> tuple[str | None, ...]:
    """返回 ``cellXfs`` 中每个样式的日期类型：``date`` / ``time`` / ``None``。"""

    data = package.read("xl/styles.xml")
    if data is None:
        return ()
    root = _parse_xml_root(data, source=source, part="xl/styles.xml")
    custom_formats: dict[int, str] = {}
    num_fmts = _first_child(root, "numFmts")
    if num_fmts is not None:
        for num_fmt in _children(num_fmts, "numFmt"):
            try:
                fmt_id = int(num_fmt.attrib.get("numFmtId", ""))
            except ValueError:
                continue
            custom_formats[fmt_id] = num_fmt.attrib.get("formatCode", "")
    kinds: list[str | None] = []
    cell_xfs = _first_child(root, "cellXfs")
    if cell_xfs is not None:
        for xf in _children(cell_xfs, "xf"):
            try:
                fmt_id = int(xf.attrib.get("numFmtId", "0"))
            except ValueError:
                fmt_id = 0
            if fmt_id in custom_formats:
                kinds.append(_classify_format_code(custom_formats[fmt_id]))
            else:
                kinds.append(_BUILTIN_FORMAT_KINDS.get(fmt_id))
    return tuple(kinds)


def _column_index_from_ref(ref: str) -> int | None:
    """把 ``AB12`` 这类单元格引用转为 0 起始列号；非法返回 ``None``。"""

    match = _CELL_REF_RE.match(ref.strip())
    if match is None:
        return None
    index = 0
    for char in match.group(1).upper():
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def _cell_value(
    cell_element: ET.Element,
    *,
    row_no: int,
    source: str,
    sheet_name: str,
    shared_strings: list[str],
    styles: tuple[str | None, ...],
    date1904: bool,
) -> str:
    """把一个 ``<c>`` 单元格转为字符串（含日期样式/公式缓存值处理）。"""

    cell_type = (cell_element.attrib.get("t") or "n").strip()
    value_element = _first_child(cell_element, "v")
    value_text = (value_element.text or "") if value_element is not None else None

    if cell_type == "s":
        if value_text is None or not value_text.strip():
            return ""
        try:
            index = int(value_text.strip())
        except ValueError as exc:
            raise GeologyInputError(
                f"XLSX 文件 {source!r} 工作表 {sheet_name!r} 第 {row_no} 行"
                f"共享字符串索引非法: {value_text!r}"
            ) from exc
        if index < 0 or index >= len(shared_strings):
            raise GeologyInputError(
                f"XLSX 文件 {source!r} 工作表 {sheet_name!r} 第 {row_no} 行"
                f"共享字符串索引越界: {index}（共 {len(shared_strings)} 项）"
            )
        return shared_strings[index]
    if cell_type == "inlineStr":
        inline = _first_child(cell_element, "is")
        return _rich_text(inline) if inline is not None else ""
    if cell_type == "str":
        return value_text or ""
    if cell_type == "b":
        raw = (value_text or "").strip()
        if raw in _TRUE_TEXT:
            return "TRUE"
        if raw in _FALSE_TEXT:
            return "FALSE"
        return raw
    if cell_type == "e":
        return (value_text or "").strip()
    if cell_type == "d":
        raw = (value_text or "").strip()
        match = _ISO_DATE_PREFIX_RE.match(raw)
        return match.group(1) if match is not None else raw

    raw = (value_text or "").strip()
    if not raw:
        return ""
    style_kind: str | None = None
    style_attr = cell_element.attrib.get("s")
    if style_attr is not None:
        try:
            style_index = int(style_attr)
        except ValueError:
            style_index = -1
        if 0 <= style_index < len(styles):
            style_kind = styles[style_index]
    if style_kind in {"date", "time"}:
        try:
            serial = float(raw)
        except ValueError:
            return raw
        formatted = _format_excel_serial(serial, is_1904=date1904, time_only=style_kind == "time")
        if formatted is not None:
            return formatted
    return raw


def _parse_worksheet(
    package: _XlsxPackage,
    part: str,
    *,
    source: str,
    sheet_name: str,
    shared_strings: list[str],
    styles: tuple[str | None, ...],
    date1904: bool,
    cell_budget: list[int],
) -> list[tuple[int, list[str]]]:
    """解析工作表为 ``[(行号, 单元格列表), ...]``，仅保留含非空值的行。"""

    data = package.read(part)
    if data is None:
        return []
    root = _parse_xml_root(data, source=source, part=part)
    sheet_data = _first_child(root, "sheetData")
    if sheet_data is None:
        return []
    rows: list[tuple[int, list[str]]] = []
    previous_row = 0
    for row_element in _children(sheet_data, "row"):
        raw_row_no = _attr_local(row_element, "r")
        try:
            row_no = int(raw_row_no) if raw_row_no is not None else previous_row + 1
        except ValueError:
            row_no = previous_row + 1
        if row_no < 1:
            row_no = previous_row + 1
        previous_row = row_no
        values: dict[int, str] = {}
        previous_column = -1
        for cell_element in _children(row_element, "c"):
            cell_budget[0] += 1
            if cell_budget[0] > _XLSX_MAX_CELLS:
                raise GeologyInputError(
                    f"XLSX 文件 {source!r} 的单元格总数超过上限 {_XLSX_MAX_CELLS}"
                )
            ref = cell_element.attrib.get("r")
            if ref:
                column = _column_index_from_ref(ref)
                if column is None:
                    raise GeologyInputError(
                        f"XLSX 文件 {source!r} 工作表 {sheet_name!r} 第 {row_no} 行"
                        f"包含无法识别的单元格引用 {ref!r}"
                    )
                if column >= _XLSX_MAX_COLUMNS:
                    raise GeologyInputError(
                        f"XLSX 文件 {source!r} 工作表 {sheet_name!r} 的单元格引用 {ref!r}"
                        "超出 Excel 列范围"
                    )
                previous_column = column
            else:
                column = previous_column + 1
                previous_column = column
                if column >= _XLSX_MAX_COLUMNS:
                    raise GeologyInputError(
                        f"XLSX 文件 {source!r} 工作表 {sheet_name!r} 第 {row_no} 行的列数"
                        "超出 Excel 列范围"
                    )
            value = _cell_value(
                cell_element,
                row_no=row_no,
                source=source,
                sheet_name=sheet_name,
                shared_strings=shared_strings,
                styles=styles,
                date1904=date1904,
            )
            if value:
                values[column] = value
        if values:
            max_column = max(values)
            cell_budget[1] += max_column + 1
            if cell_budget[1] > _XLSX_MAX_GRID_SLOTS:
                raise GeologyInputError(
                    f"XLSX 文件 {source!r} 工作表 {sheet_name!r} 的有效单元格范围过大"
                    f"（累计槽位超过上限 {_XLSX_MAX_GRID_SLOTS}）"
                )
            rows.append((row_no, [values.get(index, "") for index in range(max_column + 1)]))
    return rows


# ---------------------------------------------------------------------------
# 候选表/歧义选择
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Candidate:
    """一种确定的钻孔表解释（单表或双表），用于统一生成 RawTables 或报歧义。"""

    mode: Literal["two_table", "single_table"]
    source_format: str
    source_container: str
    source_files: tuple[str, ...]
    collar_table: _Table
    strata_table: _Table | None = None
    sheet_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _SheetResult:
    name: str
    table: _Table | None
    error: str | None


@dataclass(frozen=True, slots=True)
class _Scan:
    candidates: tuple[_Candidate, ...]
    warnings: tuple[str, ...]
    problems: tuple[str, ...]


def _candidate_description(candidate: _Candidate) -> str:
    if candidate.mode == "single_table":
        if candidate.sheet_names:
            return f"单表工作表 {candidate.sheet_names[0]!r}（文件 {candidate.source_files[0]!r}）"
        return f"单表 CSV {candidate.source_files[0]!r}"
    if candidate.sheet_names:
        return (
            f"双表工作表 {candidate.sheet_names[0]!r} + {candidate.sheet_names[1]!r}"
            f"（文件 {candidate.source_files[0]!r}）"
        )
    return f"双表 CSV {candidate.source_files[0]!r} + {candidate.source_files[1]!r}"


def _make_single_candidate(
    table: _Table, *, source_format: str, source_container: str
) -> _Candidate:
    sheet_names = (table.sheet_name,) if table.sheet_name is not None else ()
    return _Candidate(
        mode="single_table",
        source_format=source_format,
        source_container=source_container,
        source_files=(table.file_name,),
        collar_table=table,
        sheet_names=sheet_names,
    )


def _make_xlsx_pair_candidate(collar: _Table, strata: _Table, *, container: str) -> _Candidate:
    return _Candidate(
        mode="two_table",
        source_format="zip_xlsx_two_sheet" if container == "zip" else "xlsx_two_sheet",
        source_container=container,
        source_files=(collar.file_name,),
        collar_table=collar,
        strata_table=strata,
        sheet_names=(collar.sheet_name or "", strata.sheet_name or ""),
    )


def _name_key(name: str) -> str:
    return name.strip().casefold()


def _is_dedicated_collar(result: _SheetResult) -> bool:
    """能否作为“专用孔口表”与并集 ``strata`` 表配对：纯孔口表头，或名为 collar 且含必填列。"""

    table = result.table
    if table is None:
        return False
    if table.kind() == "collar":
        return True
    return _name_key(result.name) == "collar" and table.has_all(COLLAR_REQUIRED_FIELDS)


def _is_dedicated_strata(result: _SheetResult) -> bool:
    """能否作为“专用地层表”与并集 ``collar`` 表配对：纯地层表头，或名为 strata 且含必填列。"""

    table = result.table
    if table is None:
        return False
    if table.kind() == "strata":
        return True
    return _name_key(result.name) == "strata" and table.has_all(STRATA_REQUIRED_FIELDS)


def _assign_sheet_roles(sheet_results: Sequence[_SheetResult]) -> list[str]:
    """为每个工作表分配角色（``single`` / ``collar`` / ``strata`` / ``unknown`` / ``invalid``）。

    - 纯孔口字段 → ``collar``；纯地层字段 → ``strata``；并集字段（flat union）默认单表。
    - 名为 ``collar`` 的并集表只有在存在可配对的专用地层表时才按命名优先当作
      ``collar``；名为 ``strata`` 的并集表只有在存在可配对的专用孔口表时才当作
      ``strata``。
    - 因此单表模板的唯一并集 Sheet 即使名为 ``collar`` / ``strata`` 仍是单表；
      ``collar`` + ``strata`` 两张并集表仍按命名双表配对；而 ``collar`` + ``data``
      两张并集表会各自成为单表候选，由上层报歧义，不会静默丢弃任何一张。
    """

    roles: list[str] = []
    for result in sheet_results:
        table = result.table
        if table is None:
            roles.append("invalid")
            continue
        kind = table.kind()
        name_key = _name_key(result.name)
        if kind != "single":
            roles.append(kind)
            continue
        if name_key == "collar":
            has_strata_partner = any(
                _is_dedicated_strata(other) for other in sheet_results if other is not result
            )
            roles.append("collar" if has_strata_partner else "single")
        elif name_key == "strata":
            has_collar_partner = any(
                _is_dedicated_collar(other) for other in sheet_results if other is not result
            )
            roles.append("strata" if has_collar_partner else "single")
        else:
            roles.append("single")
    return roles


def _scan_xlsx(path: Path, display: str, *, container: str) -> _Scan:
    """解析一个 XLSX 文件并返回其中的候选表（不在此处报歧义）。"""

    prefix = "zip_" if container == "zip" else ""
    warnings: list[str] = []
    problems: list[str] = []
    candidates: list[_Candidate] = []
    with _XlsxPackage(path, display) as package:
        entries, date1904 = _read_workbook_entries(package, display)
        targets = _read_workbook_targets(package, display)
        shared_strings = _read_shared_strings(package, display)
        styles = _read_styles(package, display)
        # [已读 <c> 数量, 已展开的列槽位数量]
        cell_budget = [0, 0]
        hidden_names: list[str] = []
        sheet_results: list[_SheetResult] = []
        for entry in entries:
            if entry.state in {"hidden", "veryhidden"}:
                hidden_names.append(entry.name)
                continue
            part = _locate_worksheet_part(package, entry, targets, display)
            parsed_rows = _parse_worksheet(
                package,
                part,
                source=display,
                sheet_name=entry.name,
                shared_strings=shared_strings,
                styles=styles,
                date1904=date1904,
                cell_budget=cell_budget,
            )
            if not parsed_rows:
                continue
            header_row_no, header_cells = parsed_rows[0]
            data_rows = parsed_rows[1:]
            source = f"工作表 {entry.name!r}"
            try:
                table = _build_table(
                    source=source,
                    file_name=display,
                    header_row_no=header_row_no,
                    header_cells=header_cells,
                    data_rows=data_rows,
                    sheet_name=entry.name,
                    date1904=date1904,
                )
                error = None
            except GeologyInputError as exc:
                table = None
                error = str(exc)
            sheet_results.append(_SheetResult(name=entry.name, table=table, error=error))

    # 角色分配：并集表默认单表；仅当能配到专用另一半时才按 collar/strata 命名配对。
    # 多张并集表并存时各自成为单表候选 → 上层按候选歧义处理，不会静默丢弃 flat 表。
    roles = _assign_sheet_roles(sheet_results)

    for name in hidden_names:
        warnings.append(f"已忽略隐藏工作表 {name!r}")
        problems.append(f"隐藏工作表 {name!r} 已忽略")
    singles: list[_Table] = []
    collars: list[_Table] = []
    stratas: list[_Table] = []
    for result, role in zip(sheet_results, roles, strict=True):
        if role == "single" and result.table is not None:
            singles.append(result.table)
        elif role == "collar" and result.table is not None:
            collars.append(result.table)
            missing = result.table.missing(SINGLE_REQUIRED_FIELDS)
            reason = f"工作表 {result.name!r} 可作为孔口表，但缺少配对的 strata 地层表"
            if missing:
                reason += f"（按单表缺少 {', '.join(missing)}）"
            problems.append(reason)
        elif role == "strata" and result.table is not None:
            stratas.append(result.table)
            missing = result.table.missing(SINGLE_REQUIRED_FIELDS)
            reason = f"工作表 {result.name!r} 可作为地层表，但缺少配对的 collar 孔口表"
            if missing:
                reason += f"（按单表缺少 {', '.join(missing)}）"
            problems.append(reason)
        elif role == "unknown" and result.table is not None:
            warnings.append(f"已忽略工作表 {result.name!r}：表头不符合钻孔表规范")
            problems.append(
                f"工作表 {result.name!r} 表头不符合规范（{_missing_summary(result.table)}）"
            )
        else:
            warnings.append(f"已忽略工作表 {result.name!r}：{result.error}")
            problems.append(result.error or f"工作表 {result.name!r} 无法解析")

    for table in singles:
        candidates.append(
            _make_single_candidate(
                table,
                source_format=f"{prefix}xlsx_single_sheet",
                source_container=container,
            )
        )
    for collar in collars:
        for strata in stratas:
            candidates.append(_make_xlsx_pair_candidate(collar, strata, container=container))

    if candidates:
        # 只有单表候选时，未配对的孔口/地层 Sheet 不参与建模；给出 Warning 说明被忽略。
        if collars and not stratas:
            for table in collars:
                warnings.append(
                    f"已忽略工作表 {table.sheet_name!r}：仅包含孔口表字段，缺少配对的地层表"
                )
        if stratas and not collars:
            for table in stratas:
                warnings.append(
                    f"已忽略工作表 {table.sheet_name!r}：仅包含地层表字段，缺少配对的孔口表"
                )

    if not sheet_results:
        if hidden_names:
            problems.append("所有可见工作表为空，隐藏工作表已忽略")
        else:
            problems.append("工作簿中没有非空工作表")
    return _Scan(
        candidates=tuple(candidates),
        warnings=tuple(warnings),
        problems=tuple(problems),
    )


def _ambiguous_error(scope: str, candidates: Sequence[_Candidate]) -> GeologyInputError:
    listing = "；".join(
        f"{index + 1}) {_candidate_description(candidate)}"
        for index, candidate in enumerate(candidates)
    )
    return GeologyInputError(
        f"{scope}中存在多个可解析的钻孔表候选，无法确定使用哪一个：{listing}。"
        "请仅保留一个单表或一对 collar/strata 表格后重试"
    )


def _no_candidate_error(scope: str, problems: Sequence[str]) -> GeologyInputError:
    details = "；".join(problems)
    if details:
        return GeologyInputError(f"{scope}中未找到符合规范的钻孔表：{details}")
    return GeologyInputError(
        f"{scope}中未找到符合规范的钻孔表（文件为空、工作表为空或缺少有效表头）"
    )


# ---------------------------------------------------------------------------
# RawTables 组装（survey_date 已在建表时处理；single_table 两路行均为全部数据行）
# ---------------------------------------------------------------------------


def _merge_warnings(*groups: Sequence[str]) -> tuple[str, ...]:
    merged: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for warning in group:
            if warning not in seen:
                seen.add(warning)
                merged.append(warning)
    return tuple(merged)


def _to_raw_tables(candidate: _Candidate, *, extra_warnings: Sequence[str] = ()) -> RawTables:
    if candidate.mode == "single_table":
        # 单表模式下两路行完全相同：每行一条分层记录，携带完整并集列；不做去重/合并，
        # 孔口字段的重复与一致性由核心质检处理。
        table = candidate.collar_table
        warnings = _merge_warnings(table.warnings, extra_warnings)
        return RawTables(
            collar_rows=table.rows,
            strata_rows=table.rows,
            mode="single_table",
            source_format=candidate.source_format,
            source_files=candidate.source_files,
            source_container=candidate.source_container,
            sheet_names=candidate.sheet_names,
            warnings=warnings,
        )
    collar_table = candidate.collar_table
    strata_table = candidate.strata_table
    if strata_table is None:  # pragma: no cover - 内部不变量
        raise GeologyInputError("内部错误：双表候选缺少地层表")
    warnings = _merge_warnings(collar_table.warnings, strata_table.warnings, extra_warnings)
    return RawTables(
        collar_rows=collar_table.rows,
        strata_rows=strata_table.rows,
        mode="two_table",
        source_format=candidate.source_format,
        source_files=candidate.source_files,
        source_container=candidate.source_container,
        sheet_names=candidate.sheet_names,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# 目录（ZIP 安全解压根）扫描与加载
# ---------------------------------------------------------------------------


def _ignored_entry_name(name: str) -> bool:
    """隐藏文件/目录、``__MACOSX`` 与 ``~$`` 临时文件一律忽略。"""

    if not name:
        return True
    if name.startswith("."):
        return True
    if name.casefold() == "__macosx":
        return True
    return name.startswith("~$")


def _discover_files(root: Path) -> tuple[list[tuple[Path, str]], list[str]]:
    """递归发现 ``.csv`` / ``.xlsx`` 文件，返回 ``[(绝对/相对路径, POSIX 相对名)]``。"""

    found: list[tuple[Path, str]] = []
    warnings: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            if _ignored_entry_name(dirname):
                continue
            candidate_dir = Path(dirpath) / dirname
            if candidate_dir.is_symlink():
                warnings.append(
                    f"已忽略符号链接目录 {candidate_dir.relative_to(root).as_posix()!r}"
                )
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs
        for filename in sorted(filenames):
            if _ignored_entry_name(filename):
                continue
            path = Path(dirpath) / filename
            if path.suffix.casefold() not in {".csv", ".xlsx"}:
                continue
            if path.is_symlink():
                warnings.append(f"已忽略符号链接文件 {path.relative_to(root).as_posix()!r}")
                continue
            found.append((path, path.relative_to(root).as_posix()))
    return found, warnings


def _load_directory_named_pair(
    files: Sequence[tuple[Path, str]],
    named_collars: Sequence[tuple[Path, str]],
    named_stratas: Sequence[tuple[Path, str]],
    walk_warnings: Sequence[str],
) -> RawTables:
    """目录同时含 ``collar.csv`` 与 ``strata.csv``：优先双表，其它候选一律报歧义。"""

    if len(named_collars) > 1:
        names = ", ".join(rel for _, rel in named_collars)
        raise GeologyInputError(f"ZIP 中存在多个 collar.csv 候选，无法确定使用哪一个：{names}")
    if len(named_stratas) > 1:
        names = ", ".join(rel for _, rel in named_stratas)
        raise GeologyInputError(f"ZIP 中存在多个 strata.csv 候选，无法确定使用哪一个：{names}")
    collar_path, collar_rel = named_collars[0]
    strata_path, strata_rel = named_stratas[0]
    collar_table = _table_from_csv_path(collar_path, collar_rel)
    strata_table = _table_from_csv_path(strata_path, strata_rel)
    missing_collar = collar_table.missing(COLLAR_REQUIRED_FIELDS)
    if missing_collar:
        raise GeologyInputError(
            f"CSV 文件 {collar_rel!r} 缺少孔口表必填列: {', '.join(missing_collar)}"
        )
    missing_strata = strata_table.missing(STRATA_REQUIRED_FIELDS)
    if missing_strata:
        raise GeologyInputError(
            f"CSV 文件 {strata_rel!r} 缺少地层表必填列: {', '.join(missing_strata)}"
        )
    pair = _Candidate(
        mode="two_table",
        source_format="zip_csv_two_table",
        source_container="zip",
        source_files=(collar_rel, strata_rel),
        collar_table=collar_table,
        strata_table=strata_table,
    )
    warnings = list(walk_warnings)
    extras: list[str] = []
    used = {collar_rel, strata_rel}
    for path, rel in files:
        if rel in used:
            continue
        if path.suffix.casefold() == ".csv":
            try:
                table = _table_from_csv_path(path, rel)
            except GeologyInputError as exc:
                warnings.append(f"已忽略无法解析的 CSV 文件 {rel!r}：{exc}")
                continue
            kind = table.kind()
            if kind == "single":
                extras.append(f"单表 CSV {rel!r}")
            elif kind == "collar":
                extras.append(f"孔口表 CSV {rel!r}")
            elif kind == "strata":
                extras.append(f"地层表 CSV {rel!r}")
            else:
                warnings.append(f"已忽略文件 {rel!r}：表头不符合钻孔表规范")
        else:
            try:
                scan = _scan_xlsx(path, rel, container="zip")
            except GeologyInputError as exc:
                warnings.append(f"已忽略无法解析的 XLSX 文件 {rel!r}：{exc}")
                continue
            if scan.candidates:
                extras.extend(_candidate_description(candidate) for candidate in scan.candidates)
            else:
                warnings.append(f"已忽略 XLSX 文件 {rel!r}：未找到符合规范的钻孔表")
    if extras:
        listing = f"1) 双表 CSV {collar_rel!r} + {strata_rel!r}；" + "；".join(
            f"{index + 2}) {text}" for index, text in enumerate(extras)
        )
        raise GeologyInputError(
            "ZIP 解压目录中同时存在 collar.csv/strata.csv 双表与其它钻孔表候选，"
            f"无法确定使用哪一个：{listing}。请仅保留一种钻孔表格式后重试"
        )
    return _to_raw_tables(pair, extra_warnings=warnings)


def _load_directory_auto(
    csv_files: Sequence[tuple[Path, str]],
    xlsx_files: Sequence[tuple[Path, str]],
    walk_warnings: Sequence[str],
) -> RawTables:
    """目录无成对命名 CSV：按表头分类所有 CSV/XLSX 并做确定性选择。"""

    warnings = list(walk_warnings)
    problems: list[str] = []
    candidates: list[_Candidate] = []
    collar_tables: list[_Table] = []
    strata_tables: list[_Table] = []
    for path, rel in csv_files:
        try:
            table = _table_from_csv_path(path, rel)
        except GeologyInputError as exc:
            problems.append(f"{rel}：{exc}")
            warnings.append(f"已忽略无法解析的 CSV 文件 {rel!r}：{exc}")
            continue
        kind = table.kind()
        if kind == "single":
            candidates.append(
                _make_single_candidate(
                    table, source_format="zip_csv_single_table", source_container="zip"
                )
            )
        elif kind == "collar":
            collar_tables.append(table)
        elif kind == "strata":
            strata_tables.append(table)
        else:
            problems.append(f"CSV 文件 {rel!r} 表头不符合钻孔表规范（{_missing_summary(table)}）")
            warnings.append(f"已忽略文件 {rel!r}：表头不符合钻孔表规范")
    for path, rel in xlsx_files:
        try:
            scan = _scan_xlsx(path, rel, container="zip")
        except GeologyInputError as exc:
            problems.append(f"{rel}：{exc}")
            warnings.append(f"已忽略无法解析的 XLSX 文件 {rel!r}：{exc}")
            continue
        candidates.extend(scan.candidates)
        warnings.extend(scan.warnings)
        if not scan.candidates:
            if scan.problems:
                problems.extend(f"{rel}：{problem}" for problem in scan.problems)
            else:
                problems.append(f"{rel}：未找到符合规范的钻孔表")
            warnings.append(f"已忽略 XLSX 文件 {rel!r}：未找到符合规范的钻孔表")
    for collar_table in collar_tables:
        for strata_table in strata_tables:
            candidates.append(
                _Candidate(
                    mode="two_table",
                    source_format="zip_csv_two_table",
                    source_container="zip",
                    source_files=(collar_table.file_name, strata_table.file_name),
                    collar_table=collar_table,
                    strata_table=strata_table,
                )
            )
    if candidates:
        # 单表候选获胜时，未配对的孔口/地层 CSV 不参与建模；给出 Warning 说明被忽略。
        if len(candidates) == 1 and collar_tables and not strata_tables:
            for table in collar_tables:
                warnings.append(f"已忽略孔口表候选 {table.file_name!r}：缺少配对的地层表 CSV")
        if len(candidates) == 1 and strata_tables and not collar_tables:
            for table in strata_tables:
                warnings.append(f"已忽略地层表候选 {table.file_name!r}：缺少配对的孔口表 CSV")
    if len(candidates) == 1:
        return _to_raw_tables(candidates[0], extra_warnings=warnings)
    if candidates:
        raise _ambiguous_error("ZIP 解压目录", candidates)
    if collar_tables and not strata_tables:
        names = ", ".join(table.file_name for table in collar_tables)
        problems.append(
            f"找到孔口表候选（{names}），但缺少包含必填列 "
            f"{', '.join(STRATA_REQUIRED_FIELDS)} 的配对地层表 CSV"
        )
    elif strata_tables and not collar_tables:
        names = ", ".join(table.file_name for table in strata_tables)
        problems.append(
            f"找到地层表候选（{names}），但缺少包含必填列 "
            f"{', '.join(COLLAR_REQUIRED_FIELDS)} 的配对孔口表 CSV"
        )
    raise _no_candidate_error("ZIP 解压目录", problems)


# ---------------------------------------------------------------------------
# 公开加载入口
# ---------------------------------------------------------------------------


def _display_name(path: Path, label: str | None) -> str:
    text = label.strip() if isinstance(label, str) else ""
    return (text or path.name).replace("\\", "/")


def _load_direct_csv(path: Path, display: str) -> RawTables:
    table = _table_from_csv_path(path, display)
    missing = table.missing(SINGLE_REQUIRED_FIELDS)
    if missing:
        raise GeologyInputError(f"CSV 文件 {display!r} 缺少单表必填列: {', '.join(missing)}")
    candidate = _make_single_candidate(
        table, source_format="csv_single_table", source_container="csv"
    )
    return _to_raw_tables(candidate)


def _load_direct_xlsx(path: Path, display: str) -> RawTables:
    scan = _scan_xlsx(path, display, container="xlsx")
    if not scan.candidates:
        raise _no_candidate_error(f"XLSX 文件 {display!r} ", scan.problems)
    if len(scan.candidates) > 1:
        raise _ambiguous_error(f"XLSX 文件 {display!r} ", scan.candidates)
    return _to_raw_tables(scan.candidates[0], extra_warnings=scan.warnings)


def load_tables_from_file(path: Path, *, label: str | None = None) -> RawTables:
    """加载直接上传的 ``.csv`` 或 ``.xlsx`` 钻孔表（不支持 ZIP；ZIP 请先安全解压）。

    ``label`` 非空时用作 ``source_files`` 与错误消息中的文件名，默认取 ``path.name``。
    """

    file_path = Path(path)
    display = _display_name(file_path, label)
    if not file_path.exists():
        raise GeologyInputError(f"钻孔表文件不存在: {display!r}")
    if not file_path.is_file():
        raise GeologyInputError(f"钻孔表路径不是普通文件: {display!r}")
    suffix = file_path.suffix.casefold()
    if suffix not in {".csv", ".xlsx"}:
        shown = file_path.suffix or "（无扩展名）"
        raise GeologyInputError(
            f"不支持的钻孔表文件类型 {shown!r}（{display!r}）："
            "直接加载仅支持 .csv 与 .xlsx；ZIP 请先安全解压后按目录加载"
        )
    if suffix == ".csv":
        return _load_direct_csv(file_path, display)
    return _load_direct_xlsx(file_path, display)


def load_tables_from_directory(root: Path) -> RawTables:
    """加载 ZIP 安全解压后的目录（可含单层顶层包装目录/子目录）。

    目录内的相对路径（POSIX 形式）记入 ``source_files``；隐藏文件/目录、
    ``__MACOSX``、``~$`` 临时文件与符号链接均被忽略。多个候选时抛中文歧义错误。
    """

    root_path = Path(root)
    if not root_path.exists():
        raise GeologyInputError(f"ZIP 解压目录不存在: {root_path}")
    if not root_path.is_dir():
        raise GeologyInputError(f"ZIP 解压路径不是目录: {root_path}")
    files, walk_warnings = _discover_files(root_path)
    if not files:
        raise GeologyInputError(
            "ZIP 解压目录中未找到 CSV 或 XLSX 表格文件"
            "（已忽略隐藏文件、隐藏目录、__MACOSX 与 ~$ 临时文件）"
        )
    csv_files = [(path, rel) for path, rel in files if path.suffix.casefold() == ".csv"]
    xlsx_files = [(path, rel) for path, rel in files if path.suffix.casefold() == ".xlsx"]
    named_collars = [(path, rel) for path, rel in csv_files if path.name.casefold() == "collar.csv"]
    named_stratas = [(path, rel) for path, rel in csv_files if path.name.casefold() == "strata.csv"]
    if named_collars and named_stratas:
        return _load_directory_named_pair(files, named_collars, named_stratas, walk_warnings)
    return _load_directory_auto(csv_files, xlsx_files, walk_warnings)
