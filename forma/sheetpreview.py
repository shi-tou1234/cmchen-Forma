"""Inline, read-only data sample. Browsing never changes the exported sheets."""

from html import escape
from string import ascii_uppercase

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QTableWidget, QTableWidgetItem, QWidget

from .sheets import SEPARATORS
from .sources import source_key
from .widgets import Elided, PreviewReader, box, lbl, row


class SampleGrid(QWidget):
    """Read-only cells shared by worksheet and CSV previews."""

    def __init__(self, name):
        super().__init__()
        layout = box(self, g=7)
        self.table = QTableWidget()
        self.table.setObjectName("sheetSample")
        self.table.setAccessibleName(name)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.currentCellChanged.connect(self.current)
        layout.addWidget(self.table, 1)
        self.value = Elided()
        self.value.setAccessibleName("当前单元格")
        layout.addWidget(self.value)
        self.status = lbl("", "muted", True)
        layout.addWidget(self.status)

    def clear_grid(self):
        self.table.setRowCount(0)
        self.table.setColumnCount(0)
        self.table.hide()
        self.value.clear()
        self.value.setToolTip("")
        self.value.hide()
        self.status.clear()
        self.status.show()

    def show_sample(self, data, *, note, empty):
        rows = data["rows"]
        columns = max(map(len, rows), default=0)
        if not columns:
            if data.get("partial"):
                self.status.setText(note)
            else:
                self.status.setText("前 100 行为空白，后续行未显示。" if data["more_rows"] else empty)
            return
        self.table.setColumnCount(columns)
        self.table.setRowCount(len(rows))
        self.table.setHorizontalHeaderLabels(list(ascii_uppercase[:columns]))
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                self.table.setItem(r, c, QTableWidgetItem(text))
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.resizeColumnsToContents()
        for i in range(columns):
            self.table.setColumnWidth(i, max(64, min(220, self.table.columnWidth(i))))
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setCurrentCell(0, 0)
        self.table.scrollToTop()
        self.table.horizontalScrollBar().setValue(0)
        self.table.show()
        self.value.show()
        limits = []
        if data["more_rows"]:
            limits.append("前 100 行")
        if data["more_columns"]:
            limits.append("A 至 Z 列")
        if data["shortened"]:
            limits.append("每格最多 160 字符")
        if limits and note:
            note += "仅显示" + "、".join(limits) + "。"
        self.status.setText(note or "  ·  ".join(limits))
        self.status.setVisible(bool(note or limits))

    def current(self, r, c):
        if r < 0 or c < 0:
            return
        item = self.table.item(r, c)
        text = item.text() if item else ""
        lines = text.splitlines()
        self.value.setText(f"{ascii_uppercase[c]}{r + 1}  ·  " + (" ↵ ".join(lines) if text else "空白"))
        tip = "<br>".join(map(escape, lines))
        self.value.setToolTip(f"<qt>{tip}</qt>" if tip else "")


class SheetPreview(PreviewReader, SampleGrid):
    def __init__(self):
        super().__init__("工作表数据预览，只读")
        layout = self.layout()
        self.caption = Elided()
        self.caption.setObjectName("h2")
        layout.insertWidget(0, self.caption)
        self.tabs = QComboBox()
        self.tabs.setAccessibleName("预览工作表，不改变导出范围")
        self.tabs.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.tabs.currentIndexChanged.connect(lambda i: self.request(i + 1))
        self.nav = row("仅预览", self.tabs)
        self.nav.layout().setStretch(1, 1)
        layout.insertWidget(1, self.nav)
        self.setup_reader(120)
        self.source = None
        self.hide()

    def clear_data(self):
        self.clear_grid()
        self.caption.clear()
        self.caption.hide()

    def reset(self, *, wait=False):
        self.cancel_read(wait=wait)
        self.source = None
        self.clear_data()
        with QSignalBlocker(self.tabs):
            self.tabs.clear()
        self.hide()

    def select(self, item, choice):
        self.source = source_key(item)
        self.csv_input = item["kind"] == "csv"
        self.table.setAccessibleName("CSV 分列预览，只读" if self.csv_input else "工作表数据预览，只读")
        names = item.get("worksheets", []) if choice == "all" else []
        with QSignalBlocker(self.tabs):
            self.tabs.clear()
            for i, name in enumerate(names, 1):
                self.tabs.addItem(f"{i}  ·  {name}")
        self.nav.setVisible(len(names) > 1)
        self.show()
        self.request(1 if choice == "all" else choice)

    def request(self, choice):
        self.clear_data()
        if self.csv_input:
            self.delimiter = choice
            self.status.setText("正在读取 CSV…")
            self.request_read(*self.source, view="preview", csv_only=True, delimiter=choice)
        else:
            self.status.setText("正在读取工作表…")
            self.request_read(*self.source, view="sheet", sheet=choice)

    def display(self, result):
        info = result["items"][0]
        if self.csv_input:
            return self.show_csv(info)
        data = info["sample"]
        if self.nav.isHidden():
            self.caption.setText(f"{data['number']} / {data['count']}  ·  {data['title']}")
            self.caption.show()
        self.show_sample(data, note="", empty="空白工作表")

    def show_csv(self, item):
        label = SEPARATORS[item["delimiter"]]
        prefix = "自动识别为" if self.delimiter is None else "分隔符 · "
        self.caption.setText(prefix + label)
        self.caption.show()
        if "sample_error" in item:
            self.status.setText(item["sample_error"])
            return
        data = item["sample"]
        note = "分列预览，显示 CSV 原文。"
        if data.get("partial"):
            note += "仅显示前 1 MiB 内的完整记录。"
        self.show_sample(data, note=note, empty="这份 CSV 是空白表。")
