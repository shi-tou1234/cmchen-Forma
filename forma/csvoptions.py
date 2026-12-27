"""CSV import choices scoped to the selected files and output format."""

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QComboBox, QWidget

from . import core
from .motion import Check
from .sheets import SEPARATORS
from .sources import source_key
from .widgets import box, lbl


class CSVOptions(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.scope = None
        layout = box(self, g=6)
        label = lbl("CSV 分隔符", "h2")
        layout.addWidget(label)
        self.separator = QComboBox()
        self.separator.setAccessibleName("CSV 导入分隔符")
        self.separator.addItem("自动识别")
        for delimiter, name in SEPARATORS.items():
            self.separator.addItem(name, delimiter)
        self.separator.currentIndexChanged.connect(self.refresh)
        label.setBuddy(self.separator)
        layout.addWidget(self.separator)
        self.auto = Check("用 Calc 识别数字和日期")
        self.auto.setMinimumHeight(30)
        self.auto.toggled.connect(self.refresh)
        layout.addWidget(self.auto)
        self.hint = lbl("", "muted", True)
        layout.addWidget(self.hint)
        self.hide()

    def set_scope(self, items, target):
        scope = None
        if target in ("xlsx", "xls", "ods", "pdf") and any(i["kind"] == "csv" for i in items):
            scope = target, tuple(map(source_key, items))
        if scope == self.scope:
            return
        self.scope = scope
        # Let Check update its mark. Only notify the parent after both controls reset.
        with QSignalBlocker(self):
            self.auto.setChecked(False)
            self.separator.setCurrentIndex(0)
            self.separator.setItemText(0, "逐份自动识别" if len(items) > 1 else "自动识别")
        self.auto.setVisible(bool(scope and target == "xlsx" and core.office()))
        self.setVisible(bool(scope))
        self.refresh()

    def options(self):
        opts = {}
        if self.scope and self.separator.currentData():
            opts["csv_delimiter"] = self.separator.currentData()
        if self.scope and self.auto.isChecked() and not self.auto.isHidden():
            opts["csv_auto_types"] = True
        return opts

    def refresh(self, *_):
        if not self.scope:
            self.hint.clear()
            return
        if self.scope[0] == "xlsx" and not self.auto.isChecked():
            self.hint.setText("按文本写入单元格，保留前导零、日期和公式原文。")
        else:
            self.hint.setText("Calc 可能去掉编号的前导零，或改变长数字和日期的显示。")
        self.changed.emit()

    def review(self):
        delimiter = self.separator.currentData()
        rule = f"按{SEPARATORS[delimiter]}分列" if delimiter else "自动分列"
        method = "按文本写入" if self.scope[0] == "xlsx" and not self.auto.isChecked() else "Calc 识别"
        return f"CSV {rule} · {method}"
