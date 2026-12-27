"""Inspect published CSV files without running a spreadsheet application."""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QComboBox, QPlainTextEdit, QWidget

from .resultpreview import PreviewDialog
from .sheetpreview import SampleGrid
from .widgets import Elided, box, btn, combo, lbl, open_folder, row, spin

SEPARATORS = {",": "逗号", ";": "分号", "\t": "制表符"}


class CSVPreview(PreviewDialog):
    def __init__(self, parent, series):
        super().__init__(parent, series)
        layout = box(self, m=14, g=9)
        self.choices = {}
        self.position = None
        if len(series) > 1:
            self.files = combo([Path(path).name for path in series])
            self.files.setAccessibleName("按文件名切换 CSV")
            self.files.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            layout.addWidget(self.files)
            self.position = spin(1, len(series), "", 1)
            self.position.setAccessibleName("CSV 文件序号")
            self.position.setToolTip("Ctrl + G 输入序号，回车跳转")
            self.position.setMinimumWidth(76)
            self.previous = btn("上一份", self.position.stepDown)
            self.next = btn("下一份", self.position.stepUp)
            self.previous.setToolTip("Ctrl + Page Up")
            self.next.setToolTip("Ctrl + Page Down")
            layout.addWidget(row(self.previous, None, self.position, lbl(f"/ {len(series)} 份"), None, self.next))
            self.files.currentIndexChanged.connect(lambda i: self.position.setValue(i + 1))
            self.position.valueChanged.connect(self.change)
        else:
            name = Path(series[0]).name
            caption = Elided(name)
            caption.setToolTip(name)
            layout.addWidget(caption)
        self.separator = QComboBox()
        self.separator.setAccessibleName("预览分隔符")
        self.separator.addItem("自动")
        for delimiter, label in SEPARATORS.items():
            self.separator.addItem(label, delimiter)
        self.separator.currentIndexChanged.connect(self.choose)
        self.toggle = btn("查看原文", self.toggle_raw, "link")
        self.toggle.setCheckable(True)
        self.controls = row("分隔符", self.separator, self.toggle)
        self.controls.layout().setStretch(1, 1)
        layout.addWidget(self.controls)
        self.grid = SampleGrid("CSV 数据预览，只读")
        layout.addWidget(self.grid, 1)
        self.raw = QPlainTextEdit()
        self.raw.setReadOnly(True)
        self.raw.setAccessibleName("CSV 原文，只读")
        self.raw.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.raw.document().setDocumentMargin(10)
        layout.addWidget(self.raw, 1)
        self.feedback = QWidget()
        message = box(self.feedback)
        message.addStretch()
        self.problem = lbl("", "h2")
        self.problem.setAlignment(Qt.AlignCenter)
        message.addWidget(self.problem)
        self.status = lbl("", "muted", True)
        message.addWidget(self.status)
        self.retry = btn("重新读取", self.reload)
        self.retry.setToolTip("F5 读取原路径当前的 CSV")
        message.addWidget(self.retry, 0, Qt.AlignCenter)
        message.addStretch()
        layout.addWidget(self.feedback)
        self.folder = btn("打开所在目录", lambda: open_folder(self.path), "link")
        layout.addWidget(row(None, self.folder))
        QShortcut(QKeySequence("F5"), self.retry, activated=self.retry.click)
        self.setup_navigation(self.position, file_keys=True)
        self.change(1)

    def change(self, number):
        self.path = self.series[number - 1]
        name = Path(self.path).name
        self.setWindowTitle("结果预览  ·  " + name)
        if self.position:
            self.files.setCurrentIndex(number - 1)
            self.files.setToolTip(name)
            self.previous.setEnabled(number > 1)
            self.next.setEnabled(number < len(self.series))
        with QSignalBlocker(self.separator):
            self.separator.setCurrentIndex(self.choices.get(self.path, 0))
        self.request()

    def choose(self, index):
        self.choices[self.path] = index
        self.request()

    def request(self):
        self.grid.clear_grid()
        self.grid.hide()
        self.raw.clear()
        self.raw.hide()
        self.layout().setStretchFactor(self.feedback, 1)
        self.problem.hide()
        self.retry.hide()
        self.toggle.setEnabled(False)
        self.toggle.hide()
        self.controls.show()
        self.separator.setItemText(0, "自动")
        self.status.setText("正在读取 CSV…")
        self.status.setAlignment(Qt.AlignCenter)
        self.feedback.show()
        self.schedule()

    def preview_options(self):
        return dict(csv_only=True, delimiter=self.separator.currentData())

    def load_error(self, message):
        self.controls.hide()
        label = f"第 {self.position.value()} 份" if self.position else "CSV "
        self.problem.setText(label + "暂时无法预览")
        self.problem.show()
        if "已变更" in message:
            message = "CSV 已变更。重新读取将显示原位置的新文件。"
        super().load_error(message)
        self.retry.show()

    def reload(self):
        self.mtimes.pop(self.path, None)
        self.request()

    def display(self, result):
        item = result["items"][0]
        self.mtimes[self.path] = item["mtime"]
        if not self.separator.currentIndex():
            self.separator.setItemText(0, "自动 · " + SEPARATORS[item["delimiter"]])
        self.raw.setPlainText(item["text"])
        note = item.get("sample_error", "只读原文。")
        if item["more_text"]:
            note += "仅显示前 3 万字符。"
        self.layout().setStretchFactor(self.feedback, 0)
        self.status.setAlignment(Qt.AlignLeft)
        self.status.setText(note)
        if "sample" in item:
            sample = item["sample"]
            rows = sample["rows"]
            note = "只读预览。"
            if sample.get("partial"):
                note += f"仅显示前 1 MiB 内的 {len(rows)} 行，后续内容未显示。"
            elif not sample["more_rows"] and not sample["more_columns"]:
                note += f"共 {len(rows)} 行，最多 {max(map(len, rows), default=0)} 列。"
            self.grid.show_sample(sample, note=note, empty="这份 CSV 是空白表。")
            self.toggle.setEnabled(True)
            self.toggle.show()
        self.toggle_raw()

    def toggle_raw(self):
        raw = self.toggle.isChecked() or not self.toggle.isEnabled()
        self.toggle.setText("查看表格" if raw else "查看原文")
        self.raw.setVisible(raw)
        self.feedback.setVisible(raw)
        self.grid.setVisible(not raw)
