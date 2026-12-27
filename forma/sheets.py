"""Streaming CSV and XLSX data conversions. No spreadsheet application needed."""

import csv
import io
import zipfile
from collections import Counter
from contextlib import closing, contextmanager
from itertools import chain, islice, repeat

from defusedxml import ElementTree as ET

from .core import MAX_PACK_FILES, binary_kind, check_csv_text, decode_text, detect, require

MAX_CELLS = 5_000_000
MAX_ROWS = 1_048_576
MAX_COLUMNS = 16_384
SEPARATORS = {",": "逗号", ";": "分号", "\t": "制表符"}
CSV_SAMPLE_BYTES = 1024**2


def worksheet_info(src):
    """Read the two small index files after the normal document package checks."""
    manifest = "xl/workbook.xml"
    links = "xl/_rels/workbook.xml.rels"
    try:
        with zipfile.ZipFile(src) as book:
            if any(book.getinfo(key).file_size > 4 * 1024**2 for key in (manifest, links)):
                return {}
            ids = {
                rel.get("Id") for rel in ET.fromstring(book.read(links))
                if rel.get("Type", "").endswith("/worksheet") and rel.get("TargetMode") != "External"
            }
            entries = ET.fromstring(book.read(manifest)).findall("{*}sheets/{*}sheet")
    except (KeyError, ValueError, ET.ParseError, zipfile.BadZipFile):
        # Do not break PDF / ODS conversion when an optional index is unavailable.
        return {}
    visible = []
    hidden = 0
    skip_first = False
    for index, entry in enumerate(entries):
        # Chart sheets also appear in workbook.xml but have no tabular data.
        rel_id = next((v for k, v in entry.items() if k.endswith("}id")), None)
        if not rel_id or rel_id not in ids:
            continue
        if entry.get("state", "visible") != "visible":
            hidden += 1
        else:
            if not visible:
                skip_first = index > 0
            visible.append(entry.get("name", "")[:160])
            if len(visible) > MAX_PACK_FILES:
                return {}
    info = {"worksheets": visible, "hidden_sheets": hidden}
    if skip_first:
        info["skip_first"] = True
    return info


def visible_first(info):
    # A first-sheet-only converter can export a hidden sheet by default.
    # If the first tab cannot be confirmed, select visible data explicitly.
    return bool(info.get("worksheets")) and not info.get("skip_first")


def import_csv(src, out):
    """The canonical input from prepare_csv has already passed the Excel limits."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    book = Workbook(write_only=True)
    sheet = book.create_sheet()
    with src.open(encoding="utf-8", newline="") as stream:
        for values in csv.reader(stream):
            row = []
            for value in values:
                cell = WriteOnlyCell(sheet, value=value)
                cell.data_type = "s"
                row.append(cell)
            sheet.append(row)
    book.save(out("xlsx"))
    return "已按文本导入，保留前导零和公式原文"


def csv_value(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def check_size(rows, columns, remaining):
    require(rows <= MAX_ROWS and columns <= MAX_COLUMNS, "数据超过 Excel 行列上限")
    require(rows * columns <= remaining, "导出范围合计超过 500 万个单元格，请减少工作表或缩小范围。")


def worksheet_rows(sheet, remaining=None):
    width = sheet.max_column or 0
    if remaining is not None:
        check_size(sheet.max_row or 0, width, remaining)
    # Some producers omit the dimension or leave it at A1. Reading through
    # the actual rows prevents silent truncation in read-only mode.
    sheet.reset_dimensions()
    for n, values in enumerate(sheet.values, 1):
        width = max(width, len(values))
        if remaining is not None:
            check_size(n, width, remaining)
        yield n * width, chain(map(csv_value, values), repeat("", width - len(values)))


def write_sheet(sheet, dest, remaining):
    cells = 0
    with dest.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        for cells, values in worksheet_rows(sheet, remaining):
            writer.writerow(values)
        if not stream.tell():
            writer.writerow([])  # A blank CSV still represents one visible worksheet.
    return cells


@contextmanager
def open_sheets(src):
    from openpyxl import load_workbook

    with src.open("rb") as stream, closing(
        load_workbook(stream, read_only=True, data_only=True, keep_links=False)
    ) as book:
        sheets = [s for s in book.worksheets if s.sheet_state == "visible"]
        require(sheets, "文件中没有可导出的可见工作表。")
        yield sheets


def selected_sheet(sheets, number):
    require(type(number) is int and 1 <= number <= len(sheets), "请选择有效的可见工作表。")
    return sheets[number - 1]


def sample_rows(rows):
    """Keep only a small, plain-text table in the worker response."""
    sample = dict(rows=[], more_rows=False, more_columns=False, shortened=False)
    for i, values in enumerate(rows):
        if i == 100:
            sample["more_rows"] = True
            break
        row = []
        for j, value in enumerate(values):
            if j == 26:
                sample["more_columns"] = True
                break
            text = "" if value is None else str(value)
            if len(text) > 160:
                text = text[:159] + "…"
                sample["shortened"] = True
            row.append(text)
        sample["rows"].append(row)
    return sample


def preview_sheet(src, number):
    with open_sheets(src) as sheets:
        sheet = selected_sheet(sheets, number)
        data = sample_rows(values for _, values in worksheet_rows(sheet))
        return dict(data, title=sheet.title[:160], number=number, count=len(sheets))


def guess_delimiter(text):
    """Score whole records, including quoted newlines. Prefer comma on a tie."""
    sample = text[:8192]

    def score(delimiter):
        widths = []
        with io.StringIO(sample, newline="") as stream:
            rows = csv.reader(stream, delimiter=delimiter, strict=True)
            try:
                widths.extend(len(row) for row in islice(rows, 40) if row)
            except csv.Error:
                # The sample may end inside a quoted value.
                pass
        counts = Counter(n for n in widths if n > 1)
        if not counts:
            return 0, False, 0
        matches = max(counts.values())
        return matches / len(widths), counts[widths[0]] == matches, matches

    return max(SEPARATORS, key=score)


def csv_delimiter(text, delimiter):
    if delimiter is None:
        return guess_delimiter(text)
    require(isinstance(delimiter, str) and delimiter in SEPARATORS, "请选择逗号、分号或制表符作为分隔符。")
    return delimiter


def csv_rows(text, delimiter):
    """Use identical quoting, line ending and whitespace rules in preview and import."""
    with io.StringIO(text, newline="") as stream:
        yield from csv.reader(stream, delimiter=delimiter, strict=True)


def prepare_csv(text, dest, delimiter, *, literal=False):
    """Normalise input for the downstream converter before publishing anything."""
    delimiter = csv_delimiter(text, delimiter)
    with dest.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        try:
            for number, values in enumerate(csv_rows(text, delimiter), 1):
                if literal:
                    # Check the full input before starting the write-only workbook.
                    require(number <= MAX_ROWS and len(values) <= MAX_COLUMNS, "数据超过 Excel 行列上限")
                    require(all(len(v) <= 32767 for v in values), "单元格超过 Excel 文字上限")
                    writer.writerow(values)
                    continue
                # Calc can interpret leading operators. Protect them in its temporary CSV.
                writer.writerow(
                    "'" + s
                    if s.lstrip().startswith(("=", "+", "@", "-"))
                    and not s.strip().lstrip("-").replace(".", "", 1).isdigit()
                    else s
                    for s in values
                )
        except csv.Error:
            raise ValueError("CSV 无法分列，请检查分隔符、引号和字段长度。") from None


def read_csv_result(path, delimiter=None):
    """Check only the prefix of an exported file. Never open markup as a document."""
    valid = not binary_kind(path) if path.suffix.lower() == ".csv" else detect(path) == "csv"
    require(valid, "此文件已不是 CSV，请检查所在目录。")
    with path.open("rb") as stream:
        data = stream.read(CSV_SAMPLE_BYTES + 1)
    partial = len(data) > CSV_SAMPLE_BYTES
    text = decode_text(data[:CSV_SAMPLE_BYTES], partial=partial)
    check_csv_text(text)
    return preview_csv(text, delimiter, partial=partial)


def preview_csv(text, delimiter=None, *, partial=False):
    """Read only the first records. Never evaluate formulas or modify the CSV."""
    delimiter = csv_delimiter(text, delimiter)
    data = dict(delimiter=delimiter, text=text[:30_000], more_text=partial or len(text) > 30_000)
    if partial:
        # Never present an unterminated final field as a value on disk.
        end = max(text.rfind("\n"), text.rfind("\r")) + 1
        if not end:
            return dict(data, sample_error="首行超过 1 MiB，仅显示原文。")
        text = text[:end]
    try:
        data["sample"] = sample_rows(csv_rows(text, delimiter))
        if partial and not data["sample"]["more_rows"]:
            data["sample"]["partial"] = True
    except csv.Error:
        data["sample_error"] = "无法按当前分隔符拆成表格，请查看原文或换一个分隔符。"
    return data


def export_csv(src, selection, out, progress):
    """Select by one-based visible ordinal. Titles never become paths or job notes."""
    with open_sheets(src) as sheets:
        separate = selection == "all"
        if separate:
            require(len(sheets) <= MAX_PACK_FILES, f"一次最多导出 {MAX_PACK_FILES} 张工作表。")
        else:
            sheets = [selected_sheet(sheets, selection)]
        remaining = MAX_CELLS
        for i, sheet in enumerate(sheets, 1):
            dest = out("csv", f"-{i:04}") if separate else out("csv")
            remaining -= write_sheet(sheet, dest, remaining)
            progress(25 + 70 * i // len(sheets))
    scope = f"已按可见工作表导出 {len(sheets)} 份 CSV" if separate else f"已导出第 {selection} 张可见工作表"
    return scope + "，公式取缓存值，未缓存的结果为空"
