"""Streaming CSV and XLSX data conversions. No spreadsheet application needed."""

import csv
from contextlib import closing
from itertools import chain, repeat

from .core import MAX_PACK_FILES, require

MAX_CELLS = 5_000_000
MAX_ROWS = 1_048_576
MAX_COLUMNS = 16_384


def import_csv(src, out):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    book = Workbook(write_only=True)
    sheet = book.create_sheet()
    with src.open(encoding="utf-8", newline="") as stream:
        for i, values in enumerate(csv.reader(stream)):
            require(i < MAX_ROWS and len(values) <= MAX_COLUMNS, "数据超过 Excel 行列上限")
            row = []
            for value in values:
                require(len(value) <= 32767, "单元格超过 Excel 文字上限")
                cell = WriteOnlyCell(sheet, value=value)
                cell.data_type = "s"
                row.append(cell)
            sheet.append(row)
    book.save(out("xlsx"))
    return "已按文本导入，保留前导零"


def csv_value(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def check_size(rows, columns, remaining):
    require(rows <= MAX_ROWS and columns <= MAX_COLUMNS, "数据超过 Excel 行列上限")
    require(rows * columns <= remaining, "导出范围合计超过 500 万个单元格，请减少工作表或缩小范围。")


def write_sheet(sheet, dest, remaining):
    width = sheet.max_column or 0
    check_size(sheet.max_row or 0, width, remaining)
    # Some producers omit the dimension or leave it at A1. Reading through
    # the actual rows prevents silent truncation in read-only mode.
    sheet.reset_dimensions()
    rows = 0
    with dest.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        for rows, values in enumerate(sheet.values, 1):
            width = max(width, len(values))
            check_size(rows, width, remaining)
            writer.writerow(chain(map(csv_value, values), repeat("", width - len(values))))
        if not rows:
            writer.writerow([])  # A blank CSV still represents one visible worksheet.
    return rows * width


def export_csv(src, selection, out, progress):
    """Select by one-based visible ordinal. Titles never become paths or job notes."""
    from openpyxl import load_workbook

    with closing(load_workbook(src, read_only=True, data_only=True, keep_links=False)) as book:
        sheets = [s for s in book.worksheets if s.sheet_state == "visible"]
        require(sheets, "文件中没有可导出的可见工作表。")
        separate = selection == "all"
        if separate:
            require(len(sheets) <= MAX_PACK_FILES, f"一次最多导出 {MAX_PACK_FILES} 张工作表。")
        else:
            require(type(selection) is int and 1 <= selection <= len(sheets), "请选择有效的可见工作表。")
            sheets = [sheets[selection - 1]]
        remaining = MAX_CELLS
        for i, sheet in enumerate(sheets, 1):
            dest = out("csv", f"-{i:04}") if separate else out("csv")
            remaining -= write_sheet(sheet, dest, remaining)
            progress(25 + 70 * i // len(sheets))
    scope = f"已按可见工作表导出 {len(sheets)} 份 CSV" if separate else f"已导出第 {selection} 张可见工作表"
    return scope + "，公式取缓存值，未缓存的结果为空"
