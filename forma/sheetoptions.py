"""Choose a visible XLSX worksheet without carrying its name into task history."""

from html import escape

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QComboBox, QWidget

from .core import office
from .sheets import visible_first
from .widgets import box, lbl


class SheetOptions(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        layout = box(self, g=7)
        title = lbl("导出工作表", "h2")
        layout.addWidget(title)
        self.picker = QComboBox()
        self.picker.setAccessibleName("选择要导出的可见工作表")
        self.picker.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        title.setBuddy(self.picker)
        layout.addWidget(self.picker)
        self.hint = lbl("", "muted", True)
        layout.addWidget(self.hint)
        self.picker.currentIndexChanged.connect(self.refresh)
        self.scope = ()
        self.hide()

    def set_items(self, items):
        if all(len(i.get("worksheets", [])) == 1 and not i.get("hidden_sheets") for i in items):
            items = []
        scope = tuple((i["path"], i["mtime"]) for i in items)
        if self.scope == scope:
            return
        self.scope = scope
        self.setVisible(bool(items))
        with QSignalBlocker(self.picker):
            self.picker.clear()
            self.picker.setToolTip("")
            self.hint.clear()
            if not items:
                return
            self.hidden_count = sum(i.get("hidden_sheets", 0) for i in items)
            known = all(i.get("worksheets") for i in items)
            self.total = sum(len(i["worksheets"]) for i in items) if known else None
            self.use_default = all(visible_first(item) for item in items)
            if len(items) == 1 and known:
                for i, name in enumerate(items[0]["worksheets"], 1):
                    self.picker.addItem(f"{i}  ·  {name}", i)
            else:
                self.picker.addItem("每个文件的首张可见工作表", 1)
            if not known or self.total > len(items):
                self.picker.addItem("全部可见工作表，分别保存", "all")
        self.refresh()

    def options(self):
        choice = self.picker.currentData()
        if choice is None or (choice == 1 and self.use_default):
            return {}
        return {"csv_sheets": choice}

    def refresh(self):
        self.picker.setToolTip(f"<qt>{escape(self.picker.currentText())}</qt>")
        hints = []
        if self.hidden_count:
            hints.append(f"跳过 {self.hidden_count} 张隐藏表。")
        if self.options() or not office():
            hints.append("公式取缓存值，没有缓存则留空。")
        hints.append("表内隐藏的行和列仍会导出。")
        self.hint.setText("".join(hints))
        self.changed.emit()

    def review(self):
        if self.picker.currentData() == "all":
            count = f"共 {self.total} 份 CSV" if self.total else "每张可见表保存一份 CSV"
            return count + "，每个文件从 0001 编号"
        return f"共 {len(self.scope)} 份 CSV"
