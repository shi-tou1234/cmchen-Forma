"""Explicit, selection-scoped choices for additional slide content."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from .motion import Check
from .sources import source_key
from .widgets import box, lbl


class SlideOptions(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.scope = None
        layout = box(self, g=4)
        layout.addWidget(lbl("PPTX 按原页码提取文本框和表格，跳过图片。", "muted", True))
        self.notes = Check("包含演讲者备注")
        self.hidden = Check("包含隐藏页")
        self.notes.setToolTip("把备注区的文字附在对应页后。分享前请检查内部提示。")
        self.hidden.setToolTip("保留隐藏页的原页码并标记。若同时选择备注，也会提取隐藏页的备注。")
        for field in (self.notes, self.hidden):
            field.setMinimumHeight(30)
            field.toggled.connect(lambda _: self.changed.emit())
            layout.addWidget(field)
        self.hide()

    def set_scope(self, items, target):
        scope = None
        if target in ("txt", "md") and any(item["kind"] == "pptx" for item in items):
            scope = target, tuple(map(source_key, items))
        if self.scope != scope:
            self.scope = scope
            self.notes.setChecked(False)
            self.hidden.setChecked(False)
        self.setVisible(bool(scope))

    def options(self):
        opts = {}
        if self.scope and self.notes.isChecked():
            opts["speaker_notes"] = True
        if self.scope and self.hidden.isChecked():
            opts["hidden_slides"] = True
        return opts

    def summary(self):
        if not self.scope:
            return ""
        content = []
        if self.notes.isChecked():
            content.append("演讲者备注")
        if self.hidden.isChecked():
            content.append("隐藏页")
        return "PPTX 含" + "、".join(content) if content else "PPTX 仅提取放映页正文"
