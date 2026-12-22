"""``geology_input`` 单元测试：CSV / XLSX / ZIP 目录加载（夹具全部由标准库生成）。

不依赖 openpyxl/pandas：XLSX 夹具由测试内 ``zipfile`` + 手写 OOXML 生成，覆盖共享字符串、
富文本、inlineStr、数值、布尔、公式缓存值、日期样式、1904 日期系统、稀疏单元格/行与
关系表；ZIP 夹具经仓库 ``safe_extract_zip`` 安全解压后交给 ``load_tables_from_directory``。
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import FrozenInstanceError, dataclass
from datetime import date
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

import pytest

from gis_processor.handlers.geology_input import (
    COLLAR_OPTIONAL_FIELDS,
    COLLAR_REQUIRED_FIELDS,
    SINGLE_OPTIONAL_FIELDS,
    SINGLE_REQUIRED_FIELDS,
    STRATA_OPTIONAL_FIELDS,
    STRATA_REQUIRED_FIELDS,
    GeologyInputError,
    RawTables,
    load_tables_from_directory,
    load_tables_from_file,
)
from gis_processor.security.archive import safe_extract_zip

# ---------------------------------------------------------------------------
# CSV 字段常量与通用辅助
# ---------------------------------------------------------------------------

COLLAR_HEADERS = ["hole_id", "x", "y", "elevation", "total_depth"]
STRATA_HEADERS = [
    "hole_id",
    "layer_seq",
    "stratum_code",
    "stratum_name",
    "top_depth",
    "bottom_depth",
]
SINGLE_HEADERS = [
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
]

COLLAR_ROWS = [
    ["ZK01", "500000.5", "3300000.25", "120.5", "30"],
    ["ZK02", "500100.0", "3300100.0", "118.0", "25"],
]
STRATA_ROWS = [
    ["ZK01", "1", "Q4ml", "素填土", "0", "5"],
    ["ZK01", "2", "Q3al", "粉质粘土", "5", "18"],
    ["ZK01", "3", "K1s", "砂岩", "18", "30"],
    ["ZK02", "1", "Q4ml", "素填土", "0", "4.5"],
    ["ZK02", "2", "Q3al", "粉质粘土", "4.5", "25"],
]

SINGLE_ROWS = [
    ["ZK01", "500000.5", "3300000.25", "120.5", "30", "1", "Q4ml", "素填土", "0", "5"],
    ["ZK01", "500000.5", "3300000.25", "120.5", "30", "2", "Q3al", "粉质粘土", "5", "18"],
    ["ZK01", "500000.5", "3300000.25", "120.5", "30", "3", "K1s", "砂岩", "18", "30"],
    ["ZK02", "500100.0", "3300100.0", "118.0", "25", "1", "Q4ml", "素填土", "0", "4.5"],
    ["ZK02", "500100.0", "3300100.0", "118.0", "25", "2", "Q3al", "粉质粘土", "4.5", "25"],
]


def _write(path: Path, content: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    # 以字节写出，避免 Windows 文本模式把引号内换行从 \n 翻译成 \r\n。
    path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
    return path


def _csv_text(
    headers: list[str],
    rows: list[list[object]],
    *,
    delimiter: str = ",",
    lineterminator: str = "\n",
) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter, lineterminator=lineterminator)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue()


def _unzip(base: Path, members: dict[str, str | bytes], *, name: str = "input.zip") -> Path:
    """用真实 ZIP 写入夹具，再经仓库 ``safe_extract_zip`` 解压到 ``base/extracted``。"""

    base.mkdir(parents=True, exist_ok=True)
    zip_path = base / name
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for member, content in members.items():
            archive.writestr(
                member, content.encode("utf-8") if isinstance(content, str) else content
            )
    extract_dir = base / "extracted"
    safe_extract_zip(zip_path, extract_dir, max_files=128, max_bytes=16 * 1024 * 1024)
    return extract_dir


def _excel_serial(day: date) -> int:
    """1900 日期系统（含虚构 1900-02-29）下 >= 1900-03-01 的日期序列号。"""

    return (day - date(1899, 12, 30)).days


def _excel_serial_1904(day: date) -> int:
    return (day - date(1904, 1, 1)).days


# ---------------------------------------------------------------------------
# 纯标准库 XLSX 夹具生成器
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StyledNumber:
    """数值单元格 + ``cellXfs`` 样式下标（1=内置日期 14、2=自定义日期 164、3=时间 21）。"""

    value: int | float
    style: int = 2


@dataclass(frozen=True)
class InlineCell:
    text: str


@dataclass(frozen=True)
class RichCell:
    """共享字符串富文本（多个 ``<r><t>`` run）。"""

    parts: tuple[str, ...]


@dataclass(frozen=True)
class FormulaCell:
    formula: str
    cached: object = None
    result_type: str = "n"  # "n" | "str" | "b"


@dataclass(frozen=True)
class RawNumberCell:
    """原样写入 ``<v>`` 的数字文本（保留科学计数法等原始表示）。"""

    text: str


@dataclass(frozen=True)
class IsoDateCell:
    text: str


@dataclass
class SheetSpec:
    name: str
    rows: list[Any]
    hidden: bool = False


_COL_RE = re.compile(r"([A-Za-z]{1,3})(\d+)")
_WORKSHEET_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
)
_SHARED_STRINGS_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings"
)


def _col_letter(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _ref_col_index(ref: str) -> int:
    match = _COL_RE.fullmatch(ref)
    assert match is not None, ref
    index = 0
    for char in match.group(1).upper():
        index = index * 26 + (ord(char) - ord("A") + 1)
    return index - 1


def _xml_escape(text: str) -> str:
    return escape(text)


_STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<numFmts count="3">'
    '<numFmt numFmtId="164" formatCode="yyyy-mm-dd"/>'
    '<numFmt numFmtId="165" formatCode="yyyy&quot;年&quot;m&quot;月&quot;d&quot;日&quot;"/>'
    '<numFmt numFmtId="166" formatCode="0.00"/>'
    "</numFmts>"
    '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
    '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
    '<borders count="1"><border/></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="6">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="21" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    '<xf numFmtId="166" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
    "</cellXfs>"
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
    "</styleSheet>"
)


def _formula_cell_xml(ref: str, value: FormulaCell) -> str:
    type_attr = ""
    cached_text: str | None = None
    if isinstance(value.cached, bool):
        type_attr = ' t="b"'
        cached_text = "1" if value.cached else "0"
    elif value.cached is not None:
        if value.result_type == "str":
            type_attr = ' t="str"'
        cached_text = str(value.cached)
    elif value.result_type == "str":
        type_attr = ' t="str"'
    cached_xml = f"<v>{_xml_escape(cached_text)}</v>" if cached_text is not None else ""
    return f'<c r="{ref}"{type_attr}><f>{_xml_escape(value.formula)}</f>{cached_xml}</c>'


def _cell_xml(
    ref: str, value: object, *, shared_index: dict[object, int], shared_strings: bool
) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return f'<c r="{ref}" t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, str):
        if shared_strings:
            return f'<c r="{ref}" t="s"><v>{shared_index[value]}</v></c>'
        return (
            f'<c r="{ref}" t="inlineStr"><is>'
            f'<t xml:space="preserve">{_xml_escape(value)}</t></is></c>'
        )
    if isinstance(value, RichCell):
        if shared_strings:
            return f'<c r="{ref}" t="s"><v>{shared_index[value]}</v></c>'
        runs = "".join(
            f'<r><t xml:space="preserve">{_xml_escape(part)}</t></r>' for part in value.parts
        )
        return f'<c r="{ref}" t="inlineStr"><is>{runs}</is></c>'
    if isinstance(value, InlineCell):
        return (
            f'<c r="{ref}" t="inlineStr"><is>'
            f'<t xml:space="preserve">{_xml_escape(value.text)}</t></is></c>'
        )
    if isinstance(value, RawNumberCell):
        return f'<c r="{ref}"><v>{_xml_escape(value.text)}</v></c>'
    if isinstance(value, StyledNumber):
        return f'<c r="{ref}" s="{value.style}"><v>{value.value}</v></c>'
    if isinstance(value, FormulaCell):
        return _formula_cell_xml(ref, value)
    if isinstance(value, IsoDateCell):
        return f'<c r="{ref}" t="d"><v>{_xml_escape(value.text)}</v></c>'
    if isinstance(value, (int, float)):
        return f'<c r="{ref}"><v>{value}</v></c>'
    raise TypeError(f"unsupported test cell value: {value!r}")


def _rows_xml(rows: list[Any], *, shared_index: dict[object, int], shared_strings: bool) -> str:
    parsed: list[tuple[int, list[tuple[str, object]]]] = []
    for index, row in enumerate(rows):
        if isinstance(row, dict):
            row_numbers: set[int] = set()
            cells: list[tuple[str, object]] = []
            for ref, value in row.items():
                match = _COL_RE.fullmatch(ref)
                if match is None:
                    raise ValueError(f"非法单元格引用: {ref}")
                row_numbers.add(int(match.group(2)))
                cells.append((ref, value))
            if len(row_numbers) != 1:
                raise ValueError("同一 dict 行的单元格引用必须属于同一行")
            cells.sort(key=lambda item: _ref_col_index(item[0]))
            parsed.append((row_numbers.pop(), cells))
        else:
            row_no = index + 1
            cells = [
                (f"{_col_letter(column)}{row_no}", value)
                for column, value in enumerate(row)
                if value is not None
            ]
            parsed.append((row_no, cells))
    parts: list[str] = []
    for row_no, cells in parsed:
        body = "".join(
            _cell_xml(ref, value, shared_index=shared_index, shared_strings=shared_strings)
            for ref, value in cells
        )
        parts.append(f'<row r="{row_no}">{body}</row>')
    return "".join(parts)


def _build_xlsx(
    path: Path,
    sheets: list[SheetSpec],
    *,
    shared_strings: bool = True,
    date1904: bool = False,
    sheet_rels: bool = True,
) -> Path:
    """生成一个纯标准库构造的 OOXML 工作簿（足够 Excel 与本解析器读取）。"""

    shared_values: list[object] = []
    shared_index: dict[object, int] = {}
    if shared_strings:
        for sheet in sheets:
            for row in sheet.rows:
                values = row.values() if isinstance(row, dict) else row
                for value in values:
                    if isinstance(value, (str, RichCell)) and value not in shared_index:
                        shared_index[value] = len(shared_values)
                        shared_values.append(value)

    worksheet_parts: dict[str, str] = {}
    for ordinal, sheet in enumerate(sheets, start=1):
        rows_xml = _rows_xml(sheet.rows, shared_index=shared_index, shared_strings=shared_strings)
        worksheet_parts[f"xl/worksheets/sheet{ordinal}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<sheetData>{rows_xml}</sheetData>"
            "</worksheet>"
        )

    sheet_tags: list[str] = []
    for ordinal, sheet in enumerate(sheets, start=1):
        state_attr = ' state="hidden"' if sheet.hidden else ""
        rel_attr = f' r:id="rId{ordinal}"' if sheet_rels else ""
        sheet_tags.append(
            f'<sheet name={quoteattr(sheet.name)} sheetId="{ordinal}"{state_attr}{rel_attr}/>'
        )
    workbook_pr = '<workbookPr date1904="1"/>' if date1904 else ""
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"{workbook_pr}<sheets>{''.join(sheet_tags)}</sheets>"
        "</workbook>"
    )

    package_parts: dict[str, bytes] = {
        "xl/workbook.xml": workbook_xml.encode("utf-8"),
        "xl/styles.xml": _STYLES_XML.encode("utf-8"),
    }
    package_parts.update(
        {part: content.encode("utf-8") for part, content in worksheet_parts.items()}
    )

    override_tags = [
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    for ordinal in range(1, len(sheets) + 1):
        override_tags.append(
            f'<Override PartName="/xl/worksheets/sheet{ordinal}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    if shared_strings and shared_values:
        sst_items: list[str] = []
        for value in shared_values:
            if isinstance(value, RichCell):
                runs = "".join(
                    f'<r><t xml:space="preserve">{_xml_escape(part)}</t></r>'
                    for part in value.parts
                )
                sst_items.append(f"<si>{runs}</si>")
            else:
                sst_items.append(f'<si><t xml:space="preserve">{_xml_escape(str(value))}</t></si>')
        count = len(shared_values)
        package_parts["xl/sharedStrings.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            f'count="{count}" uniqueCount="{count}">{"".join(sst_items)}</sst>'
        ).encode()
        override_tags.append(
            '<Override PartName="/xl/sharedStrings.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
        )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f"{''.join(override_tags)}"
        "</Types>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    package_parts["[Content_Types].xml"] = content_types.encode("utf-8")
    package_parts["_rels/.rels"] = root_rels.encode("utf-8")

    if sheet_rels:
        rel_tags: list[str] = []
        for ordinal in range(1, len(sheets) + 1):
            rel_tags.append(
                f'<Relationship Id="rId{ordinal}" Type="{_WORKSHEET_REL_TYPE}" '
                f'Target="worksheets/sheet{ordinal}.xml"/>'
            )
        rel_tags.append(
            '<Relationship Id="rIdStyle" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
            'Target="styles.xml"/>'
        )
        if shared_strings and shared_values:
            rel_tags.append(
                f'<Relationship Id="rIdShared" Type="{_SHARED_STRINGS_REL_TYPE}" '
                'Target="sharedStrings.xml"/>'
            )
        package_parts["xl/_rels/workbook.xml.rels"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(rel_tags)}</Relationships>"
        ).encode()

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for part_name, content in package_parts.items():
            archive.writestr(part_name, content)
    return path


# ---------------------------------------------------------------------------
# 常量与简单契约
# ---------------------------------------------------------------------------


def test_canonical_field_constants_match_contract() -> None:
    assert COLLAR_REQUIRED_FIELDS == ("hole_id", "x", "y", "elevation", "total_depth")
    assert STRATA_REQUIRED_FIELDS == (
        "hole_id",
        "layer_seq",
        "stratum_code",
        "stratum_name",
        "top_depth",
        "bottom_depth",
    )
    assert COLLAR_OPTIONAL_FIELDS == (
        "hole_name",
        "hole_type",
        "vertical_datum",
        "survey_date",
        "remarks",
    )
    assert STRATA_OPTIONAL_FIELDS == (
        "lithology_code",
        "geologic_age",
        "genesis",
        "description",
    )
    assert SINGLE_REQUIRED_FIELDS == (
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
    assert SINGLE_OPTIONAL_FIELDS == (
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
    assert issubclass(GeologyInputError, ValueError)


def test_raw_tables_is_frozen_dataclass_with_defaults(tmp_path: Path) -> None:
    path = _write(tmp_path / "data.csv", _csv_text(SINGLE_HEADERS, SINGLE_ROWS))
    tables = load_tables_from_file(path)
    assert isinstance(tables, RawTables)
    assert tables.mode == "single_table"
    assert tables.sheet_names == ()
    assert tables.warnings == ()
    with pytest.raises(FrozenInstanceError):
        tables.mode = "two_table"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# CSV 解析
# ---------------------------------------------------------------------------


def test_single_csv_normal_normalises_values_and_dates(tmp_path: Path) -> None:
    headers = [*SINGLE_HEADERS, "hole_name", "survey_date", "remarks"]
    rows = [
        [*SINGLE_ROWS[0], " 一号孔 ", "2024/1/5", " 备注一 "],
        [*SINGLE_ROWS[1], "一号孔", "2024.01.06", ""],
        [*SINGLE_ROWS[3], "二号孔", "20240107", "备注二"],
    ]
    path = _write(tmp_path / "single.csv", _csv_text(headers, rows))

    tables = load_tables_from_file(path)

    assert tables.mode == "single_table"
    assert tables.source_format == "csv_single_table"
    assert tables.source_container == "csv"
    assert tables.source_files == ("single.csv",)
    assert tables.sheet_names == ()
    assert tables.warnings == ()
    # 单表：collar_rows 与 strata_rows 都是全部数据行（每行一层，含完整并集列）。
    assert len(tables.collar_rows) == 3
    assert tables.collar_rows == tables.strata_rows
    first = tables.collar_rows[0]
    assert first["hole_name"] == "一号孔"
    assert first["remarks"] == "备注一"
    assert first["survey_date"] == "2024-01-05"
    assert first["stratum_name"] == "素填土"
    assert tables.collar_rows[1]["survey_date"] == "2024-01-06"
    assert tables.collar_rows[2]["survey_date"] == "2024-01-07"
    assert set(first) == set(headers)


def test_single_csv_gb18030_encoded(tmp_path: Path) -> None:
    headers = [*SINGLE_HEADERS, "lithology_code", "description", "remarks"]
    rows = [
        [*SINGLE_ROWS[0], "fill", "松散，稍湿", "人工填土"],
        [*SINGLE_ROWS[1], "clay", "可塑，含铁锰质", "粉质粘土"],
    ]
    text = _csv_text(headers, rows)
    raw = text.encode("gb18030")
    path = _write(tmp_path / "gbk.csv", raw)

    tables = load_tables_from_file(path)

    assert tables.mode == "single_table"
    assert tables.collar_rows[0]["stratum_name"] == "素填土"
    assert tables.collar_rows[0]["description"] == "松散，稍湿"
    assert tables.collar_rows[1]["remarks"] == "粉质粘土"
    assert tables.source_files == ("gbk.csv",)


def test_single_csv_utf8_bom_and_camel_case_headers(tmp_path: Path) -> None:
    headers = [
        " holeId ",
        " X ",
        "Y",
        "Elevation",
        "totalDepth",
        "LayerSeq",
        "stratumCode",
        "stratumName",
        "topDepth",
        "bottomDepth",
        "holeName",
        "HoleType",
        "verticalDatum",
        "surveyDate",
        "Remarks",
        "lithologyCode",
        "GeologicAge",
        "genesis",
        "Description",
    ]
    row = [
        "ZK01",
        "500000.5",
        "3300000.25",
        "120.5",
        "30",
        "1",
        "Q4ml",
        "素填土",
        "0",
        "5",
        "一号孔",
        "geotechnical",
        "CGCS2000_1985",
        "2024-01-15",
        "备注",
        "fill",
        "Q4",
        "ml",
        "人工填土",
    ]
    path = _write(tmp_path / "bom.csv", b"\xef\xbb\xbf" + _csv_text(headers, [row]).encode("utf-8"))

    tables = load_tables_from_file(path)

    assert tables.warnings == ()
    assert len(tables.collar_rows) == 1
    expected_keys = {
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
        "hole_name",
        "hole_type",
        "vertical_datum",
        "survey_date",
        "remarks",
        "lithology_code",
        "geologic_age",
        "genesis",
        "description",
    }
    assert set(tables.collar_rows[0]) == expected_keys
    assert tables.collar_rows[0]["hole_id"] == "ZK01"
    assert tables.collar_rows[0]["vertical_datum"] == "CGCS2000_1985"
    assert tables.collar_rows[0]["geologic_age"] == "Q4"


def test_csv_semicolon_delimiter_with_quoted_comma_and_newline(tmp_path: Path) -> None:
    headers = [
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
        "description",
    ]
    rows = [
        [
            "ZK01",
            "500000",
            "3300000",
            "100",
            "20",
            "1",
            "Q4ml",
            "素填土, 含砾",
            "0",
            "5",
            '第一行\n第二行 "引号"',
        ],
        ["ZK01", "500000", "3300000", "100", "20", "2", "Q3al", "粉质粘土", "5", "20", ""],
    ]
    path = _write(tmp_path / "semicolon.csv", _csv_text(headers, rows, delimiter=";"))

    tables = load_tables_from_file(path)

    assert len(tables.collar_rows) == 2
    assert tables.collar_rows[0]["stratum_name"] == "素填土, 含砾"
    assert tables.collar_rows[0]["description"] == '第一行\n第二行 "引号"'
    assert tables.collar_rows[1]["description"] == ""


def test_csv_tab_delimiter(tmp_path: Path) -> None:
    headers = [*SINGLE_HEADERS, "remarks"]
    row = [*SINGLE_ROWS[0], "备注\t带制表符"]
    path = _write(tmp_path / "tabs.csv", _csv_text(headers, [row], delimiter="\t"))

    tables = load_tables_from_file(path)

    assert len(tables.collar_rows) == 1
    assert tables.collar_rows[0]["remarks"] == "备注\t带制表符"
    assert tables.collar_rows[0]["total_depth"] == "30"


def test_csv_crlf_record_endings(tmp_path: Path) -> None:
    text = _csv_text(SINGLE_HEADERS, SINGLE_ROWS[:2], lineterminator="\r\n")
    path = _write(tmp_path / "crlf.csv", text.encode("utf-8"))

    tables = load_tables_from_file(path)

    assert len(tables.collar_rows) == 2
    assert tables.collar_rows[0]["stratum_name"] == "素填土"
    assert tables.collar_rows[1]["stratum_name"] == "粉质粘土"
    assert all("\r" not in value for row in tables.collar_rows for value in row.values())


def test_csv_utf16_bom_supported(tmp_path: Path) -> None:
    text = _csv_text(SINGLE_HEADERS, SINGLE_ROWS[:1])
    path = _write(tmp_path / "utf16.csv", b"\xff\xfe" + text.encode("utf-16-le"))

    tables = load_tables_from_file(path)

    assert len(tables.collar_rows) == 1
    assert tables.collar_rows[0]["stratum_name"] == "素填土"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"", "为空"),
        (b"   \n\n\t\n", "为空"),
        ("\ufeff".encode() + b"  \n", "为空"),
    ],
)
def test_csv_empty_or_whitespace_only(tmp_path: Path, content: bytes, expected: str) -> None:
    path = _write(tmp_path / "empty.csv", content)
    with pytest.raises(GeologyInputError, match=expected):
        load_tables_from_file(path)


def test_csv_header_only_raises(tmp_path: Path) -> None:
    path = _write(tmp_path / "header_only.csv", _csv_text(SINGLE_HEADERS, []))
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)
    message = str(excinfo.value)
    assert "只有表头" in message
    assert "没有数据行" in message


def test_csv_missing_required_columns(tmp_path: Path) -> None:
    headers = [field for field in SINGLE_HEADERS if field not in {"total_depth", "bottom_depth"}]
    rows = [["ZK01", "500000", "3300000", "100", "1", "Q4ml", "素填土", "0"]]
    path = _write(tmp_path / "missing.csv", _csv_text(headers, rows))

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "missing.csv" in message
    assert "缺少单表必填列" in message
    assert "total_depth" in message
    assert "bottom_depth" in message


def test_direct_csv_is_single_table_only(tmp_path: Path) -> None:
    # 直接 .csv 只按单表解析：即便表头是合法的孔口表，也报“缺少单表必填列”而非双表。
    path = _write(tmp_path / "collar_only.csv", _csv_text(COLLAR_HEADERS, COLLAR_ROWS))
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)
    message = str(excinfo.value)
    assert "缺少单表必填列" in message
    assert "layer_seq" in message
    assert "stratum_code" in message


def test_csv_duplicate_canonical_headers_rejected(tmp_path: Path) -> None:
    headers = ["holeId", "HOLE_ID", *SINGLE_HEADERS[1:]]
    rows = [["ZK01", "other", *SINGLE_ROWS[0][1:]]]
    path = _write(tmp_path / "duplicate.csv", _csv_text(headers, rows))

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "重复列" in message
    assert "hole_id" in message
    assert "第 1, 2 列" in message


def test_csv_duplicate_unknown_headers_also_rejected(tmp_path: Path) -> None:
    headers = [*SINGLE_HEADERS, "projectName", "project_name"]
    rows = [[*SINGLE_ROWS[0], "A", "B"]]
    path = _write(tmp_path / "duplicate_unknown.csv", _csv_text(headers, rows))
    with pytest.raises(GeologyInputError, match="重复列"):
        load_tables_from_file(path)


def test_csv_extra_columns_error_and_trailing_comma_tolerated(tmp_path: Path) -> None:
    # 表头尾部多一个逗号（空列）且数据行尾部也有空列：应被忽略而不是报错。
    text = _csv_text(SINGLE_HEADERS, SINGLE_ROWS[:1])
    header_line, row_line = text.splitlines()
    trailing_ok = f"{header_line},\n{row_line},\n"
    good_path = _write(tmp_path / "trailing.csv", trailing_ok)
    tables = load_tables_from_file(good_path)
    assert len(tables.collar_rows) == 1
    assert tables.warnings == ()

    # 数据行比表头多出非空列：报错并带行号。
    bad_path = _write(tmp_path / "too_many.csv", f"{header_line}\n{row_line},多余值\n")
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(bad_path)
    message = str(excinfo.value)
    assert "超过表头" in message
    assert "第 2 行" in message
    assert "11 列" in message


def test_csv_short_rows_unknown_columns_preserved(tmp_path: Path) -> None:
    headers = [*SINGLE_HEADERS, "remarks", "projectName"]
    rows = [
        [*SINGLE_ROWS[0], "有备注", "项目A"],
        [*SINGLE_ROWS[1]],
        [*SINGLE_ROWS[2], "只有备注"],
    ]
    path = _write(tmp_path / "short.csv", _csv_text(headers, rows))

    tables = load_tables_from_file(path)

    assert len(tables.collar_rows) == 3
    assert tables.collar_rows[0]["remarks"] == "有备注"
    assert tables.collar_rows[0]["project_name"] == "项目A"
    assert tables.collar_rows[1]["remarks"] == ""
    assert tables.collar_rows[1]["project_name"] == ""
    assert tables.collar_rows[2]["remarks"] == "只有备注"
    assert tables.collar_rows[2]["project_name"] == ""


def test_csv_blank_header_column_ignored_with_warning(tmp_path: Path) -> None:
    headers = [
        "hole_id",
        "",
        "x",
        "y",
        "elevation",
        "total_depth",
        "layer_seq",
        "stratum_code",
        "stratum_name",
        "top_depth",
        "bottom_depth",
    ]
    rows = [
        ["ZK01", "废弃列", "500000", "3300000", "100", "20", "1", "Q4ml", "素填土", "0", "20"],
    ]
    path = _write(tmp_path / "blank_header.csv", _csv_text(headers, rows))

    tables = load_tables_from_file(path)

    assert len(tables.collar_rows) == 1
    assert "" not in tables.collar_rows[0]
    assert tables.collar_rows[0]["x"] == "500000"
    assert len(tables.warnings) == 1
    warning = tables.warnings[0]
    assert "空列名" in warning
    assert "第 2 列" in warning


def test_csv_single_table_no_dedupe_and_no_consistency_warnings(tmp_path: Path) -> None:
    headers = [*SINGLE_HEADERS, "remarks"]
    rows = [
        [*SINGLE_ROWS[0], "首行"],
        [*SINGLE_ROWS[1], "次行"],
        # 同一 hole_id 的 elevation 与其他行不一致：核心负责报错，本模块只透传且不告警。
        ["ZK01", "500000.5", "3300000.25", "999.0", "30", "3", "K1s", "砂岩", "18", "30", "末行"],
    ]
    path = _write(tmp_path / "repeat.csv", _csv_text(headers, rows))

    tables = load_tables_from_file(path)

    assert len(tables.collar_rows) == 3
    assert tables.collar_rows == tables.strata_rows
    assert [row["elevation"] for row in tables.collar_rows] == ["120.5", "120.5", "999.0"]
    assert [row["remarks"] for row in tables.collar_rows] == ["首行", "次行", "末行"]
    assert tables.warnings == ()


def test_csv_blank_hole_id_rows_are_not_merged_or_dropped(tmp_path: Path) -> None:
    rows = [
        [*SINGLE_ROWS[0]],
        ["", "500000", "3300000", "100", "20", "1", "Q4ml", "素填土", "0", "10"],
        ["", "500000", "3300000", "100", "20", "2", "Q3al", "粉质粘土", "10", "20"],
    ]
    path = _write(tmp_path / "blank_ids.csv", _csv_text(SINGLE_HEADERS, rows))

    tables = load_tables_from_file(path)

    assert len(tables.collar_rows) == 3
    assert tables.collar_rows[1]["hole_id"] == ""
    assert tables.collar_rows[2]["hole_id"] == ""


def test_csv_survey_date_variants(tmp_path: Path) -> None:
    headers = [*SINGLE_HEADERS, "survey_date"]
    values = [
        "2024-01-15",
        "2024/1/5",
        "2024.2.3",
        "20240105",
        "45292",
        "45292.0",
        "2024",
        "not-a-date",
    ]
    rows = [[*SINGLE_ROWS[0], value] for value in values]
    path = _write(tmp_path / "dates.csv", _csv_text(headers, rows))

    tables = load_tables_from_file(path)

    assert [row["survey_date"] for row in tables.collar_rows] == [
        "2024-01-15",
        "2024-01-05",
        "2024-02-03",
        "2024-01-05",
        "2024-01-01",
        "2024-01-01",
        "2024",
        "not-a-date",
    ]


def test_csv_invalid_encoding_raises_descriptive_error(tmp_path: Path) -> None:
    # 0xFF 0xFF 既不是合法 UTF-8，也不是合法 GB18030。
    path = _write(tmp_path / "bad_encoding.csv", b"hole_id,x,y\xff\xff\n")
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)
    message = str(excinfo.value)
    assert "bad_encoding.csv" in message
    assert "编码无法识别" in message
    assert "UTF-8" in message
    assert "GB18030" in message


# ---------------------------------------------------------------------------
# 直接 XLSX 解析
# ---------------------------------------------------------------------------


def test_xlsx_two_sheet_named_with_dates_sparse_formula_inline(tmp_path: Path) -> None:
    collar_rows = [
        [
            "\ufeffholeId",
            "holeName",
            "x",
            "y",
            "elevation",
            " totalDepth ",
            "surveyDate",
            "remarks",
        ],
        [],  # 前导空行：表头实际位于第 2 行（稀疏行号）
        ["ZK01", "一号孔", 500000.5, 3300000.25, 120.5, 30, StyledNumber(45306, 2), "完整"],
        {
            "A4": "ZK02",
            # B4 缺失（hole_name 为空）；C4/D4 为数值；G4 使用内置日期样式 14。
            "C4": 500100.0,
            "D4": 3300100.0,
            "E4": 118.0,
            "F4": 25,
            "G4": StyledNumber(45307, 1),
        },
        [
            "ZK03",
            InlineCell("三号孔"),
            500200.0,
            3300200.0,
            RawNumberCell("1.19E+02"),
            FormulaCell("=ROUND(E5-90,1)", 22.5),
            "20240117",
            FormulaCell('="公式"&"备注"', "公式备注", "str"),
        ],
    ]
    strata_rows = [
        [
            "holeId",
            "layerSeq",
            "stratumCode",
            "stratumName",
            "lithologyCode",
            "topDepth",
            "bottomDepth",
            "geologicAge",
            "description",
        ],
        ["ZK01", 1, "Q4ml", "素填土", "fill", 0, 5, "Q4", "松散"],
        ["ZK01", 2, "Q3al", RichCell(("粉质", "粘土")), "clay", 5, 18, "Q3", "灰色\n可塑"],
        ["ZK02", 1, "Q4ml", "素填土", "fill", 0, 4.5, "Q4", "松散"],
        ["ZK03", 1, "K1s", "砂岩", "sandstone", 0, 22.5, "K1", "中风化"],
    ]
    path = _build_xlsx(
        tmp_path / "钻孔数据.xlsx",
        [
            SheetSpec(" Collar ", collar_rows),
            SheetSpec("STRATA", strata_rows),
        ],
    )

    tables = load_tables_from_file(path)

    assert tables.mode == "two_table"
    assert tables.source_format == "xlsx_two_sheet"
    assert tables.source_container == "xlsx"
    assert tables.source_files == ("钻孔数据.xlsx",)
    assert tables.sheet_names == (" Collar ", "STRATA")
    assert tables.warnings == ()
    assert len(tables.collar_rows) == 3
    assert len(tables.strata_rows) == 4

    first = tables.collar_rows[0]
    assert first == {
        "hole_id": "ZK01",
        "hole_name": "一号孔",
        "x": "500000.5",
        "y": "3300000.25",
        "elevation": "120.5",
        "total_depth": "30",
        "survey_date": "2024-01-15",
        "remarks": "完整",
    }
    second = tables.collar_rows[1]
    assert second["hole_id"] == "ZK02"
    assert second["hole_name"] == ""
    assert second["remarks"] == ""
    assert float(second["x"]) == 500100.0
    assert second["survey_date"] == "2024-01-16"
    third = tables.collar_rows[2]
    assert third["hole_id"] == "ZK03"
    assert third["hole_name"] == "三号孔"
    assert third["elevation"] == "1.19E+02"
    assert third["total_depth"] == "22.5"
    assert third["survey_date"] == "2024-01-17"
    assert third["remarks"] == "公式备注"

    assert tables.strata_rows[1]["stratum_name"] == "粉质粘土"
    assert tables.strata_rows[1]["description"] == "灰色\n可塑"
    assert tables.strata_rows[3]["stratum_name"] == "砂岩"
    assert tables.strata_rows[3]["layer_seq"] == "1"


def test_xlsx_two_sheets_classified_by_headers_when_names_unrelated(tmp_path: Path) -> None:
    # 工作簿顺序是“分层”在前、“孔口”在后；仍应按角色输出 collar → strata。
    path = _build_xlsx(
        tmp_path / "classified.xlsx",
        [
            SheetSpec("分层", [STRATA_HEADERS, *STRATA_ROWS[:2]]),
            SheetSpec("孔口", [COLLAR_HEADERS, *COLLAR_ROWS]),
        ],
    )

    tables = load_tables_from_file(path)

    assert tables.mode == "two_table"
    assert tables.source_format == "xlsx_two_sheet"
    assert tables.sheet_names == ("孔口", "分层")
    assert len(tables.collar_rows) == 2
    assert len(tables.strata_rows) == 2
    assert tables.warnings == ()


@pytest.mark.parametrize("sheet_name", ["collar", " Collar ", "strata", "STRATA"])
def test_xlsx_single_sheet_flat_union_regardless_of_collar_strata_name(
    tmp_path: Path, sheet_name: str
) -> None:
    # 回归：单表模板的唯一 Sheet 可能叫 collar/strata；并集表头必须仍识别为单表。
    path = _build_xlsx(
        tmp_path / "flat_named.xlsx",
        [SheetSpec(sheet_name, [SINGLE_HEADERS, *SINGLE_ROWS[:2]])],
    )

    tables = load_tables_from_file(path)

    assert tables.mode == "single_table"
    assert tables.source_format == "xlsx_single_sheet"
    assert tables.sheet_names == (sheet_name,)
    assert tables.collar_rows == tables.strata_rows
    assert len(tables.collar_rows) == 2
    assert tables.collar_rows[0]["hole_id"] == "ZK01"
    assert tables.collar_rows[0]["stratum_name"] == "素填土"
    assert tables.warnings == ()


def test_xlsx_single_usable_named_collar_with_instruction_and_empty_sheets(
    tmp_path: Path,
) -> None:
    # 只有一张“可用”Sheet（名为 collar 的 flat union）；说明表与空 strata 表不算可用表。
    path = _build_xlsx(
        tmp_path / "flat_with_notes.xlsx",
        [
            SheetSpec("collar", [SINGLE_HEADERS, *SINGLE_ROWS[:2]]),
            SheetSpec("说明", [["填写说明"], ["本表为单表扁平格式"]]),
            SheetSpec("strata", []),
        ],
    )

    tables = load_tables_from_file(path)

    assert tables.mode == "single_table"
    assert tables.source_format == "xlsx_single_sheet"
    assert tables.sheet_names == ("collar",)
    assert any("已忽略工作表 '说明'" in warning for warning in tables.warnings)
    assert len(tables.collar_rows) == 2


def test_xlsx_multi_sheet_named_pair_priority_with_union_headers(tmp_path: Path) -> None:
    # 多 Sheet 时保留 collar/strata 名称配对优先：两张都是并集表头也按命名双表解析，
    # 不能把名为 collar 的并集表误判成单表。
    path = _build_xlsx(
        tmp_path / "pair_union.xlsx",
        [
            SheetSpec("collar", [SINGLE_HEADERS, *SINGLE_ROWS[:2]]),
            SheetSpec("strata", [SINGLE_HEADERS, *SINGLE_ROWS[3:5]]),
        ],
    )

    tables = load_tables_from_file(path)

    assert tables.mode == "two_table"
    assert tables.source_format == "xlsx_two_sheet"
    assert tables.sheet_names == ("collar", "strata")
    assert len(tables.collar_rows) == 2
    assert len(tables.strata_rows) == 2
    assert tables.collar_rows[0]["hole_id"] == "ZK01"
    assert tables.strata_rows[0]["hole_id"] == "ZK02"
    assert tables.warnings == ()


def test_xlsx_multi_sheet_named_pair_priority_union_collar_with_strata_only(
    tmp_path: Path,
) -> None:
    # 名为 collar 的并集表头 Sheet + 名为 strata 的纯地层 Sheet：仍按双表配对，
    # 不被“并集表头优先单表”的分类抢走。
    path = _build_xlsx(
        tmp_path / "union_collar_pair.xlsx",
        [
            SheetSpec("collar", [SINGLE_HEADERS, *SINGLE_ROWS[:2]]),
            SheetSpec("strata", [STRATA_HEADERS, *STRATA_ROWS[:2]]),
        ],
    )

    tables = load_tables_from_file(path)

    assert tables.mode == "two_table"
    assert tables.source_format == "xlsx_two_sheet"
    assert tables.sheet_names == ("collar", "strata")
    assert len(tables.collar_rows) == 2
    assert len(tables.strata_rows) == 2
    assert tables.collar_rows[0]["x"] == "500000.5"
    assert tables.strata_rows[0]["stratum_name"] == "素填土"
    assert tables.warnings == ()


@pytest.mark.parametrize("first_name", ["collar", "strata"])
def test_xlsx_multi_sheet_two_flat_union_tables_is_ambiguous(
    tmp_path: Path, first_name: str
) -> None:
    # 回归：两张并集表（名为 collar/strata 的一张 + data）不是命名 collar+strata 配对时，
    # 每张 flat 表都是独立的单表候选 → 必须报歧义，不能静默选用 data 而丢掉另一张。
    zk09_rows = [
        ["ZK09", "500900.0", "3300900.0", "100.0", "20.0", "1", "Q4ml", "素填土", "0", "20"],
    ]
    path = _build_xlsx(
        tmp_path / "two_flat.xlsx",
        [
            SheetSpec(first_name, [SINGLE_HEADERS, *SINGLE_ROWS[:3]]),  # ZK01-ZK03
            SheetSpec("data", [SINGLE_HEADERS, *zk09_rows]),  # ZK09
            SheetSpec("说明", [["填写说明"], ["本表仅作说明"]]),
        ],
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "多个可解析的钻孔表候选" in message
    assert "无法确定使用哪一个" in message
    assert f"单表工作表 {first_name!r}" in message
    assert "单表工作表 'data'" in message
    # 不得退化为只选 data（ZK09）而丢掉名为 collar/strata 的 flat 表（ZK01-ZK03）。
    assert "ZK09" not in message


def test_xlsx_multi_sheet_three_flat_union_sheets_is_ambiguous(tmp_path: Path) -> None:
    # collar + strata + data 三张并集表：命名 pair 之外还多出一张 flat 表 → 歧义。
    path = _build_xlsx(
        tmp_path / "three_flat.xlsx",
        [
            SheetSpec("collar", [SINGLE_HEADERS, *SINGLE_ROWS[:2]]),
            SheetSpec("strata", [SINGLE_HEADERS, *SINGLE_ROWS[3:5]]),
            SheetSpec("data", [SINGLE_HEADERS, *SINGLE_ROWS[:1]]),
        ],
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "多个可解析的钻孔表候选" in message
    assert "data" in message
    assert "collar" in message
    assert "strata" in message


@pytest.mark.parametrize(
    ("sheet_name", "headers", "rows", "expected"),
    [
        ("collar", COLLAR_HEADERS, COLLAR_ROWS, "缺少配对的 strata 地层表"),
        ("strata", STRATA_HEADERS, STRATA_ROWS[:2], "缺少配对的 collar 孔口表"),
    ],
)
def test_xlsx_single_sheet_named_role_but_not_flat_still_needs_pair(
    tmp_path: Path,
    sheet_name: str,
    headers: list[str],
    rows: list[list[str]],
    expected: str,
) -> None:
    # 单张可用 Sheet 但表头不是并集（仅孔口或仅地层字段）：不能硬当单表，应报告缺配对。
    path = _build_xlsx(
        tmp_path / f"only_{sheet_name}.xlsx", [SheetSpec(sheet_name, [headers, *rows])]
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "未找到符合规范的钻孔表" in message
    assert expected in message
    assert f"工作表 {sheet_name!r}" in message
    assert "按单表缺少" in message


def test_xlsx_single_sheet_direct_bool_time_iso_date_and_raw_number(tmp_path: Path) -> None:
    headers = [
        *SINGLE_HEADERS,
        "surveyDate",
        "remarks",
        "locked",
        "sampleTime",
        "ratio",
    ]
    rows = [
        headers,
        [
            "ZK01",
            500000.5,
            3300000.25,
            120.5,
            FormulaCell("=E2-90", 30.5),
            1,
            "Q4ml",
            "素填土",
            0,
            5,
            IsoDateCell("2024-01-18T00:00:00Z"),
            "ISO 日期",
            True,
            StyledNumber(0.75, 3),
            StyledNumber(3.14159, 5),
        ],
        [
            "ZK01",
            500000.5,
            3300000.25,
            120.5,
            RawNumberCell("1.205E+02"),
            2,
            "Q3al",
            "粉质粘土",
            5,
            18,
            StyledNumber(45306, 4),
            "中文日期样式",
            False,
            StyledNumber(0.5, 3),
            StyledNumber(2.5, 5),
        ],
    ]
    path = _build_xlsx(tmp_path / "single.xlsx", [SheetSpec("钻孔数据", rows)])

    tables = load_tables_from_file(path)

    assert tables.mode == "single_table"
    assert tables.source_format == "xlsx_single_sheet"
    assert tables.source_container == "xlsx"
    assert tables.source_files == ("single.xlsx",)
    assert tables.sheet_names == ("钻孔数据",)
    assert tables.warnings == ()
    assert len(tables.collar_rows) == 2
    assert tables.collar_rows == tables.strata_rows
    first, second = tables.collar_rows
    assert first["total_depth"] == "30.5"  # 公式缓存数值
    assert first["survey_date"] == "2024-01-18"  # t="d" ISO 日期
    assert first["locked"] == "TRUE"
    assert first["sample_time"] == "18:00:00"  # 内置时间样式 21
    assert first["ratio"] == "3.14159"  # 非日期数字格式保持原值
    assert second["elevation"] == "120.5"
    assert second["total_depth"] == "1.205E+02"  # 原样保留科学计数法
    assert second["survey_date"] == "2024-01-15"  # 中文日期样式 yyyy"年"m"月"d"日"
    assert second["locked"] == "FALSE"
    assert second["sample_time"] == "12:00:00"
    assert second["remarks"] == "中文日期样式"


def test_xlsx_single_sheet_with_unknown_and_hidden_sheets_warns(tmp_path: Path) -> None:
    path = _build_xlsx(
        tmp_path / "mixed.xlsx",
        [
            SheetSpec("Sheet1", [SINGLE_HEADERS, *SINGLE_ROWS[:2]]),
            SheetSpec("说明", [["填写说明"], ["请按模板填写"]]),
            SheetSpec("隐藏数据", [SINGLE_HEADERS, *SINGLE_ROWS[:1]], hidden=True),
        ],
    )

    tables = load_tables_from_file(path)

    assert tables.mode == "single_table"
    assert tables.source_format == "xlsx_single_sheet"
    assert tables.sheet_names == ("Sheet1",)
    assert len(tables.collar_rows) == 2
    joined = "；".join(tables.warnings)
    assert "已忽略工作表 '说明'" in joined
    assert "已忽略隐藏工作表 '隐藏数据'" in joined


def test_xlsx_single_sheet_with_unpaired_collar_sheet_warns(tmp_path: Path) -> None:
    # 只有单表候选完整；单独的 collar Sheet 缺少配对 strata，应被忽略并给出 Warning。
    path = _build_xlsx(
        tmp_path / "partial.xlsx",
        [
            SheetSpec("data", [SINGLE_HEADERS, *SINGLE_ROWS[:1]]),
            SheetSpec("collar", [COLLAR_HEADERS, *COLLAR_ROWS]),
        ],
    )

    tables = load_tables_from_file(path)

    assert tables.mode == "single_table"
    assert tables.source_format == "xlsx_single_sheet"
    assert tables.sheet_names == ("data",)
    assert any("仅包含孔口表字段" in warning for warning in tables.warnings)
    assert any("'collar'" in warning for warning in tables.warnings)


def test_xlsx_shared_strings_disabled_uses_inline_strings(tmp_path: Path) -> None:
    collar_rows = [
        [*COLLAR_HEADERS, "remarks"],
        ["ZK01", 500000, 3300000, 100, 20, "内联备注"],
        ["ZK02", 500100, 3300100, 101, 25, RichCell(("富文本", "备注"))],
    ]
    strata_rows = [STRATA_HEADERS, *STRATA_ROWS[:2]]
    path = _build_xlsx(
        tmp_path / "inline.xlsx",
        [SheetSpec("collar", collar_rows), SheetSpec("strata", strata_rows)],
        shared_strings=False,
    )

    tables = load_tables_from_file(path)

    assert tables.mode == "two_table"
    assert tables.collar_rows[0]["remarks"] == "内联备注"
    assert tables.collar_rows[1]["remarks"] == "富文本备注"
    assert tables.strata_rows[0]["stratum_name"] == "素填土"


def test_xlsx_without_workbook_rels_falls_back_to_sheet_parts(tmp_path: Path) -> None:
    path = _build_xlsx(
        tmp_path / "no_rels.xlsx",
        [
            SheetSpec("collar", [COLLAR_HEADERS, *COLLAR_ROWS]),
            SheetSpec("strata", [STRATA_HEADERS, *STRATA_ROWS[:2]]),
        ],
        sheet_rels=False,
    )

    tables = load_tables_from_file(path)

    assert tables.mode == "two_table"
    assert tables.sheet_names == ("collar", "strata")
    assert len(tables.collar_rows) == 2


def test_xlsx_date1904_system(tmp_path: Path) -> None:
    serial = _excel_serial_1904(date(2024, 1, 15))
    headers = [*SINGLE_HEADERS, "surveyDate"]
    rows = [
        headers,
        [*SINGLE_ROWS[0], serial],  # 普通数值序列号（1904 系统）
        [*SINGLE_ROWS[1], StyledNumber(serial, 2)],  # 日期样式 + 1904 系统
    ]
    path = _build_xlsx(tmp_path / "date1904.xlsx", [SheetSpec("数据", rows)], date1904=True)

    tables = load_tables_from_file(path)

    assert [row["survey_date"] for row in tables.collar_rows] == ["2024-01-15", "2024-01-15"]


def test_xlsx_ambiguous_two_single_sheets(tmp_path: Path) -> None:
    path = _build_xlsx(
        tmp_path / "two_single.xlsx",
        [
            SheetSpec("表A", [SINGLE_HEADERS, *SINGLE_ROWS[:1]]),
            SheetSpec("表B", [SINGLE_HEADERS, *SINGLE_ROWS[3:4]]),
        ],
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "多个可解析的钻孔表候选" in message
    assert "表A" in message
    assert "表B" in message
    assert "无法确定使用哪一个" in message
    assert "请仅保留" in message


def test_xlsx_ambiguous_two_collars_and_one_strata(tmp_path: Path) -> None:
    path = _build_xlsx(
        tmp_path / "two_collars.xlsx",
        [
            SheetSpec("collarA", [COLLAR_HEADERS, *COLLAR_ROWS[:1]]),
            SheetSpec("collarB", [COLLAR_HEADERS, *COLLAR_ROWS[1:2]]),
            SheetSpec("strata", [STRATA_HEADERS, *STRATA_ROWS[:2]]),
        ],
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "多个可解析的钻孔表候选" in message
    assert "collarA" in message
    assert "collarB" in message
    assert message.count("strata") >= 2


def test_xlsx_two_sheet_pair_plus_extra_single_sheet_is_ambiguous(tmp_path: Path) -> None:
    path = _build_xlsx(
        tmp_path / "mixed_candidates.xlsx",
        [
            SheetSpec("collar", [COLLAR_HEADERS, *COLLAR_ROWS]),
            SheetSpec("strata", [STRATA_HEADERS, *STRATA_ROWS[:2]]),
            SheetSpec("data", [SINGLE_HEADERS, *SINGLE_ROWS[:1]]),
        ],
    )

    with pytest.raises(GeologyInputError, match="多个可解析的钻孔表候选") as excinfo:
        load_tables_from_file(path)
    assert "data" in str(excinfo.value)


def test_xlsx_named_collar_missing_required_column(tmp_path: Path) -> None:
    bad_collar = [
        "hole_id",
        "y",
        "elevation",
        "total_depth",
    ]
    path = _build_xlsx(
        tmp_path / "bad_collar.xlsx",
        [
            SheetSpec("collar", [bad_collar, ["ZK01", "3300000", "100", "20"]]),
            SheetSpec("strata", [STRATA_HEADERS, *STRATA_ROWS[:2]]),
        ],
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "未找到符合规范的钻孔表" in message
    assert "按孔口表缺少 x" in message
    assert "缺少配对的" in message  # collar 不完整，strata 单独存在


def test_xlsx_single_sheet_missing_required_column(tmp_path: Path) -> None:
    headers = [field for field in SINGLE_HEADERS if field != "bottom_depth"]
    rows = [
        headers,
        ["ZK01", "500000", "3300000", "100", "20", "1", "Q4ml", "素填土", "0"],
    ]
    path = _build_xlsx(tmp_path / "missing_col.xlsx", [SheetSpec("data", rows)])

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "missing_col.xlsx" in message
    assert "bottom_depth" in message
    assert "按单表缺少 bottom_depth" in message


def test_xlsx_duplicate_header_in_sheet(tmp_path: Path) -> None:
    headers = ["holeId", "hole_id", *SINGLE_HEADERS[1:]]
    rows = [headers, ["ZK01", "other", *SINGLE_ROWS[0][1:]]]
    path = _build_xlsx(tmp_path / "dup.xlsx", [SheetSpec("data", rows)])

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "重复列" in message
    assert "hole_id" in message


def test_xlsx_header_only_sheet_reports_no_data_rows(tmp_path: Path) -> None:
    path = _build_xlsx(tmp_path / "header_only.xlsx", [SheetSpec("collar", [COLLAR_HEADERS])])

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "只有表头" in message
    assert "没有数据行" in message


def test_xlsx_empty_workbook(tmp_path: Path) -> None:
    path = _build_xlsx(tmp_path / "empty.xlsx", [SheetSpec("Sheet1", [])])

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "empty.xlsx" in message
    assert "没有非空工作表" in message


def test_xlsx_sparse_row_number_in_extra_column_error(tmp_path: Path) -> None:
    headers = list(SINGLE_HEADERS)
    overlong = {
        **{f"{_col_letter(index)}5": value for index, value in enumerate(SINGLE_ROWS[0])},
        "L5": "多余值",
    }
    row3 = {f"{_col_letter(index)}3": value for index, value in enumerate(SINGLE_ROWS[3])}
    rows: list[Any] = [headers, row3, overlong]
    path = _build_xlsx(tmp_path / "sparse_extra.xlsx", [SheetSpec("data", rows)])

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "第 5 行" in message
    assert "超过表头" in message
    assert "12 列" in message


def test_xlsx_sparse_far_columns_limited(tmp_path: Path) -> None:
    # 每行仅一个远列（XFD）单元格：XML 很小但按列范围展开会放大内存，必须被限额拦截。
    headers = list(SINGLE_HEADERS)
    rows: list[Any] = [headers]
    rows.extend({f"XFD{row_no}": "x"} for row_no in range(2, 302))
    path = _build_xlsx(tmp_path / "far_columns.xlsx", [SheetSpec("data", rows)])

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)

    message = str(excinfo.value)
    assert "far_columns.xlsx" in message
    assert "有效单元格范围过大" in message


def test_xlsx_corrupt_zip_raises_descriptive_error(tmp_path: Path) -> None:
    path = _write(tmp_path / "broken.xlsx", b"not a zip at all")
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)
    message = str(excinfo.value)
    assert "broken.xlsx" in message
    assert "OOXML" in message


# ---------------------------------------------------------------------------
# ZIP 解压目录加载
# ---------------------------------------------------------------------------


def test_zip_two_table_nested_with_wrapper_and_ignored_entries(tmp_path: Path) -> None:
    collar_text = "\ufeff" + _csv_text(
        ["holeId", "x", "y", "elevation", "totalDepth"],
        [
            ["ZK01", "500000.5", "3300000.25", "120.5", "30"],
            ["ZK02", "500100.0", "3300100.0", "118.0", "25"],
        ],
    )
    strata_text = _csv_text(
        ["hole_id", "layer_seq", "stratum_code", "stratum_name", "top_depth", "bottom_depth"],
        STRATA_ROWS,
    )
    root = _unzip(
        tmp_path / "nested",
        {
            "package/data/collar.csv": collar_text,
            "package/data/STRATA.CSV": strata_text,
            "package/readme.txt": "说明文件",
            "package/__MACOSX/._collar.csv": b"\x00\x01garbage",
            "package/.hidden/collar.csv": "hole_id,x,y\nHACK,1,2\n",
            ".DS_Store": b"junk",
            "package/~$lock.xlsx": b"not an xlsx",
        },
    )

    tables = load_tables_from_directory(root)

    assert tables.mode == "two_table"
    assert tables.source_format == "zip_csv_two_table"
    assert tables.source_container == "zip"
    assert tables.source_files == ("package/data/collar.csv", "package/data/STRATA.CSV")
    assert tables.sheet_names == ()
    assert tables.warnings == ()
    assert len(tables.collar_rows) == 2
    assert len(tables.strata_rows) == 5
    assert tables.collar_rows[0]["hole_id"] == "ZK01"
    assert tables.strata_rows[0]["stratum_name"] == "素填土"
    assert tables.strata_rows[-1]["bottom_depth"] == "25"


def test_zip_single_csv_in_wrapper(tmp_path: Path) -> None:
    root = _unzip(
        tmp_path / "single_csv",
        {
            "outer/geology.csv": _csv_text(SINGLE_HEADERS, SINGLE_ROWS),
            "outer/notes.txt": "ignored",
            "outer/.git/config": "ignored",
        },
    )

    tables = load_tables_from_directory(root)

    assert tables.mode == "single_table"
    assert tables.source_format == "zip_csv_single_table"
    assert tables.source_container == "zip"
    assert tables.source_files == ("outer/geology.csv",)
    assert len(tables.collar_rows) == 5
    assert tables.collar_rows == tables.strata_rows
    assert tables.warnings == ()


def test_zip_xlsx_two_sheet_and_single_sheet(tmp_path: Path) -> None:
    pair_root = _unzip(
        tmp_path / "pair_xlsx",
        {
            "wrapper/book.xlsx": _build_xlsx(
                tmp_path / "pair_src.xlsx",
                [
                    SheetSpec("collar", [COLLAR_HEADERS, *COLLAR_ROWS]),
                    SheetSpec("strata", [STRATA_HEADERS, *STRATA_ROWS[:2]]),
                ],
            ).read_bytes(),
            "wrapper/readme.md": "说明",
        },
    )
    pair_tables = load_tables_from_directory(pair_root)
    assert pair_tables.mode == "two_table"
    assert pair_tables.source_format == "zip_xlsx_two_sheet"
    assert pair_tables.source_container == "zip"
    assert pair_tables.source_files == ("wrapper/book.xlsx",)
    assert pair_tables.sheet_names == ("collar", "strata")
    assert len(pair_tables.collar_rows) == 2

    single_root = _unzip(
        tmp_path / "single_xlsx",
        {
            "data.xlsx": _build_xlsx(
                tmp_path / "single_src.xlsx",
                [SheetSpec("全部数据", [SINGLE_HEADERS, *SINGLE_ROWS[:2]])],
            ).read_bytes()
        },
    )
    single_tables = load_tables_from_directory(single_root)
    assert single_tables.mode == "single_table"
    assert single_tables.source_format == "zip_xlsx_single_sheet"
    assert single_tables.source_container == "zip"
    assert single_tables.source_files == ("data.xlsx",)
    assert single_tables.sheet_names == ("全部数据",)


def test_zip_xlsx_single_sheet_named_collar_flat_union_is_single_table(tmp_path: Path) -> None:
    # 回归：ZIP 内单表 XLSX 的唯一 Sheet 名为 collar 时，也应按并集表头识别为单表。
    root = _unzip(
        tmp_path / "zip_flat_collar",
        {
            "templates/collar.xlsx": _build_xlsx(
                tmp_path / "flat_collar_src.xlsx",
                [SheetSpec("collar", [SINGLE_HEADERS, *SINGLE_ROWS[:2]])],
            ).read_bytes()
        },
    )

    tables = load_tables_from_directory(root)

    assert tables.mode == "single_table"
    assert tables.source_format == "zip_xlsx_single_sheet"
    assert tables.source_container == "zip"
    assert tables.source_files == ("templates/collar.xlsx",)
    assert tables.sheet_names == ("collar",)
    assert len(tables.collar_rows) == 2
    assert tables.warnings == ()


def test_zip_xlsx_two_flat_union_sheets_is_ambiguous(tmp_path: Path) -> None:
    # 回归：ZIP 内 XLSX 含 collar + data 两张并集表 → 目录加载同样报歧义而非只选 data。
    root = _unzip(
        tmp_path / "zip_two_flat",
        {
            "book.xlsx": _build_xlsx(
                tmp_path / "two_flat_src.xlsx",
                [
                    SheetSpec("collar", [SINGLE_HEADERS, *SINGLE_ROWS[:3]]),
                    SheetSpec("data", [SINGLE_HEADERS, *SINGLE_ROWS[3:4]]),
                ],
            ).read_bytes()
        },
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(root)

    message = str(excinfo.value)
    assert "ZIP 解压目录中存在多个可解析的钻孔表候选" in message
    assert "单表工作表 'collar'" in message
    assert "单表工作表 'data'" in message


def test_zip_collar_csv_named_single_table_is_auto_classified(tmp_path: Path) -> None:
    # 只有 collar.csv（含并集字段）而无 strata.csv：按表头应识别为单表而不是报缺配对。
    root = _unzip(
        tmp_path / "collar_single",
        {"collar.csv": _csv_text(SINGLE_HEADERS, SINGLE_ROWS[:2])},
    )

    tables = load_tables_from_directory(root)

    assert tables.mode == "single_table"
    assert tables.source_format == "zip_csv_single_table"
    assert tables.source_files == ("collar.csv",)
    assert len(tables.collar_rows) == 2


def test_zip_named_pair_missing_required_columns_reports_table(tmp_path: Path) -> None:
    bad_collar = ["hole_id", "y", "elevation", "total_depth"]
    root = _unzip(
        tmp_path / "pair_bad_collar",
        {
            "collar.csv": _csv_text(bad_collar, [["ZK01", "3300000", "100", "20"]]),
            "strata.csv": _csv_text(STRATA_HEADERS, STRATA_ROWS[:1]),
        },
    )
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(root)
    message = str(excinfo.value)
    assert "缺少孔口表必填列: x" in message
    assert "collar.csv" in message

    bad_strata = ["hole_id", "layer_seq", "stratum_code", "stratum_name", "top_depth"]
    root2 = _unzip(
        tmp_path / "pair_bad_strata",
        {
            "collar.csv": _csv_text(COLLAR_HEADERS, COLLAR_ROWS),
            "strata.csv": _csv_text(bad_strata, [["ZK01", "1", "Q4ml", "素填土", "0"]]),
        },
    )
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(root2)
    message = str(excinfo.value)
    assert "缺少地层表必填列: bottom_depth" in message
    assert "strata.csv" in message


def test_zip_single_csv_with_unpaired_collar_csv_warns(tmp_path: Path) -> None:
    # 单表 CSV 完整；未配对的 collar.csv 不构成第二个完整候选，被忽略并 Warning。
    root = _unzip(
        tmp_path / "single_plus_partial",
        {
            "data.csv": _csv_text(SINGLE_HEADERS, SINGLE_ROWS[:2]),
            "collar.csv": _csv_text(COLLAR_HEADERS, COLLAR_ROWS),
        },
    )

    tables = load_tables_from_directory(root)

    assert tables.mode == "single_table"
    assert tables.source_format == "zip_csv_single_table"
    assert tables.source_files == ("data.csv",)
    assert any("已忽略孔口表候选 'collar.csv'" in warning for warning in tables.warnings)


def test_zip_named_pair_plus_extra_single_csv_is_ambiguous(tmp_path: Path) -> None:
    root = _unzip(
        tmp_path / "pair_plus_single",
        {
            "collar.csv": _csv_text(COLLAR_HEADERS, COLLAR_ROWS),
            "strata.csv": _csv_text(STRATA_HEADERS, STRATA_ROWS),
            "data.csv": _csv_text(SINGLE_HEADERS, SINGLE_ROWS[:1]),
        },
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(root)

    message = str(excinfo.value)
    assert "同时存在" in message
    assert "data.csv" in message
    assert "collar.csv" in message
    assert "无法确定使用哪一个" in message


def test_zip_multiple_named_collar_csv_is_ambiguous(tmp_path: Path) -> None:
    root = _unzip(
        tmp_path / "two_collars",
        {
            "a/collar.csv": _csv_text(COLLAR_HEADERS, COLLAR_ROWS),
            "b/COLLAR.CSV": _csv_text(COLLAR_HEADERS, COLLAR_ROWS),
            "strata.csv": _csv_text(STRATA_HEADERS, STRATA_ROWS),
        },
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(root)

    message = str(excinfo.value)
    assert "多个 collar.csv 候选" in message
    assert "a/collar.csv" in message
    assert "b/COLLAR.CSV" in message


def test_zip_multiple_single_csv_is_ambiguous(tmp_path: Path) -> None:
    root = _unzip(
        tmp_path / "two_singles",
        {
            "a.csv": _csv_text(SINGLE_HEADERS, SINGLE_ROWS[:1]),
            "b.csv": _csv_text(SINGLE_HEADERS, SINGLE_ROWS[3:4]),
        },
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(root)

    message = str(excinfo.value)
    assert "多个可解析的钻孔表候选" in message
    assert "a.csv" in message
    assert "b.csv" in message
    assert "无法确定使用哪一个" in message


def test_zip_multiple_collar_tables_and_one_strata_is_ambiguous(tmp_path: Path) -> None:
    root = _unzip(
        tmp_path / "two_collars_by_header",
        {
            "a.csv": _csv_text(COLLAR_HEADERS, COLLAR_ROWS),
            "b.csv": _csv_text(COLLAR_HEADERS, COLLAR_ROWS),
            "layers.csv": _csv_text(STRATA_HEADERS, STRATA_ROWS),
        },
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(root)

    message = str(excinfo.value)
    assert "多个可解析的钻孔表候选" in message
    assert "a.csv" in message
    assert "b.csv" in message
    assert message.count("layers.csv") >= 2


def test_zip_two_xlsx_candidates_is_ambiguous(tmp_path: Path) -> None:
    root = _unzip(
        tmp_path / "two_xlsx",
        {
            "one.xlsx": _build_xlsx(
                tmp_path / "one.xlsx",
                [SheetSpec("data", [SINGLE_HEADERS, *SINGLE_ROWS[:1]])],
            ).read_bytes(),
            "two.xlsx": _build_xlsx(
                tmp_path / "two.xlsx",
                [SheetSpec("data", [SINGLE_HEADERS, *SINGLE_ROWS[3:4]])],
            ).read_bytes(),
        },
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(root)

    message = str(excinfo.value)
    assert "多个可解析的钻孔表候选" in message
    assert "one.xlsx" in message
    assert "two.xlsx" in message


def test_zip_missing_counterpart_reports_partial_candidate(tmp_path: Path) -> None:
    collar_root = _unzip(
        tmp_path / "only_collar",
        {"collar.csv": _csv_text(COLLAR_HEADERS, COLLAR_ROWS)},
    )
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(collar_root)
    message = str(excinfo.value)
    assert "找到孔口表候选" in message
    assert "collar.csv" in message
    assert "配对地层表 CSV" in message

    strata_root = _unzip(
        tmp_path / "only_strata",
        {"strata.csv": _csv_text(STRATA_HEADERS, STRATA_ROWS)},
    )
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(strata_root)
    message = str(excinfo.value)
    assert "找到地层表候选" in message
    assert "strata.csv" in message
    assert "配对孔口表 CSV" in message


def test_zip_ignored_entries_only_reports_no_tables(tmp_path: Path) -> None:
    root = _unzip(
        tmp_path / "junk",
        {
            "readme.txt": "说明",
            ".hidden/data.csv": _csv_text(SINGLE_HEADERS, SINGLE_ROWS[:1]),
            "__MACOSX/._collar.csv": "junk",
            "~$lock.xlsx": "junk",
            "empty/": "",
        },
    )

    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_directory(root)

    message = str(excinfo.value)
    assert "未找到 CSV 或 XLSX 表格文件" in message
    assert "__MACOSX" in message


def test_zip_named_pair_with_corrupt_extra_files_warns_but_succeeds(tmp_path: Path) -> None:
    root = _unzip(
        tmp_path / "pair_with_junk",
        {
            "pkg/collar.csv": _csv_text(COLLAR_HEADERS, COLLAR_ROWS),
            "pkg/strata.csv": _csv_text(STRATA_HEADERS, STRATA_ROWS),
            "pkg/broken.xlsx": b"this is not an xlsx",
            "pkg/extra.csv": _csv_text(["foo", "bar"], [["1", "2"]]),
        },
    )

    tables = load_tables_from_directory(root)

    assert tables.mode == "two_table"
    assert tables.source_format == "zip_csv_two_table"
    assert tables.source_files == ("pkg/collar.csv", "pkg/strata.csv")
    joined = "；".join(tables.warnings)
    assert "已忽略无法解析的 XLSX 文件 'pkg/broken.xlsx'" in joined
    assert "已忽略文件 'pkg/extra.csv'" in joined


def test_zip_single_xlsx_with_unrelated_csv_warns_but_succeeds(tmp_path: Path) -> None:
    root = _unzip(
        tmp_path / "xlsx_plus_csv",
        {
            "book.xlsx": _build_xlsx(
                tmp_path / "book_src.xlsx",
                [SheetSpec("data", [SINGLE_HEADERS, *SINGLE_ROWS[:2]])],
            ).read_bytes(),
            "notes.csv": _csv_text(["说明", "值"], [["a", "b"]]),
        },
    )

    tables = load_tables_from_directory(root)

    assert tables.mode == "single_table"
    assert tables.source_format == "zip_xlsx_single_sheet"
    assert tables.source_files == ("book.xlsx",)
    assert any("notes.csv" in warning for warning in tables.warnings)
    assert len(tables.collar_rows) == 2


def test_zip_without_named_pair_but_two_csv_pair_by_header(tmp_path: Path) -> None:
    root = _unzip(
        tmp_path / "renamed_pair",
        {
            "data/holes.csv": _csv_text(COLLAR_HEADERS, COLLAR_ROWS),
            "data/layers.csv": _csv_text(STRATA_HEADERS, STRATA_ROWS[:2]),
        },
    )

    tables = load_tables_from_directory(root)

    assert tables.mode == "two_table"
    assert tables.source_format == "zip_csv_two_table"
    assert tables.source_files == ("data/holes.csv", "data/layers.csv")
    assert len(tables.collar_rows) == 2
    assert len(tables.strata_rows) == 2


# ---------------------------------------------------------------------------
# 直接文件入口的路径/扩展名/标签与目录错误
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("suffix", [".zip", ".txt", ".xls", ""])
def test_direct_loader_rejects_unsupported_suffix(tmp_path: Path, suffix: str) -> None:
    path = _write(tmp_path / f"data{suffix}", b"anything")
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(path)
    message = str(excinfo.value)
    assert "不支持的钻孔表文件类型" in message
    assert ".csv" in message
    assert ".xlsx" in message
    assert "ZIP" in message


def test_direct_loader_rejects_real_zip_archive(tmp_path: Path) -> None:
    zip_path = tmp_path / "archive.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("collar.csv", _csv_text(COLLAR_HEADERS, COLLAR_ROWS))
    with pytest.raises(GeologyInputError, match="不支持的钻孔表文件类型"):
        load_tables_from_file(zip_path)


def test_missing_file_and_directory_errors(tmp_path: Path) -> None:
    missing_file = tmp_path / "nope.csv"
    with pytest.raises(GeologyInputError, match="钻孔表文件不存在"):
        load_tables_from_file(missing_file)

    directory = tmp_path / "adir"
    directory.mkdir()
    with pytest.raises(GeologyInputError, match="不是普通文件"):
        load_tables_from_file(directory)

    missing_dir = tmp_path / "missing-dir"
    with pytest.raises(GeologyInputError, match="ZIP 解压目录不存在"):
        load_tables_from_directory(missing_dir)

    not_a_dir = _write(tmp_path / "plain.csv", "hole_id\n")
    with pytest.raises(GeologyInputError, match="不是目录"):
        load_tables_from_directory(not_a_dir)


def test_label_overrides_source_name_and_error_context(tmp_path: Path) -> None:
    good_rows = [*SINGLE_ROWS[0]]
    good_path = _write(tmp_path / "tmp_random.csv", _csv_text(SINGLE_HEADERS, [good_rows]))
    tables = load_tables_from_file(good_path, label="原始/钻孔表.csv")
    assert tables.source_files == ("原始/钻孔表.csv",)
    assert tables.collar_rows[0]["hole_id"] == "ZK01"

    bad_path = _write(tmp_path / "tmp_random2.csv", "hole_id,x\nZK01,1\n")
    with pytest.raises(GeologyInputError) as excinfo:
        load_tables_from_file(bad_path, label="上传目录/坏表.csv")
    message = str(excinfo.value)
    assert "上传目录/坏表.csv" in message
    assert "tmp_random2.csv" not in message
    assert "缺少单表必填列" in message


def test_direct_xlsx_uppercase_extension_supported(tmp_path: Path) -> None:
    path = _build_xlsx(
        tmp_path / "DATA.XLSX",
        [SheetSpec("data", [SINGLE_HEADERS, *SINGLE_ROWS[:1]])],
    )
    tables = load_tables_from_file(path)
    assert tables.source_format == "xlsx_single_sheet"
    assert tables.source_files == ("DATA.XLSX",)


def test_csv_uppercase_extension_supported(tmp_path: Path) -> None:
    path = _write(tmp_path / "DATA.CSV", _csv_text(SINGLE_HEADERS, SINGLE_ROWS[:1]))
    tables = load_tables_from_file(path)
    assert tables.source_format == "csv_single_table"
    assert tables.source_files == ("DATA.CSV",)
