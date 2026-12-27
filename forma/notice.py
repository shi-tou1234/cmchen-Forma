"""Read a notice in place without interrupting the active page."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPlainTextEdit, QSizePolicy

from .motion import transition


class NoticeDetails(QPlainTextEdit):
    action = "查看原因"

    def __init__(self, page, button, dismiss):
        super().__init__()
        self.page = page
        self.button = button
        self.dismiss = dismiss
        self.reasons = ""
        self.setAccessibleName("未完成原因")
        self.setAccessibleDescription("可滚动查看，按 Esc 收起")
        self.setReadOnly(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.setTabChangesFocus(True)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.document().setDocumentMargin(10)
        self.setFixedHeight(self.fontMetrics().lineSpacing() * 6 + 24)
        self.hide()

    def reset(self, reasons=""):
        if not self.isHidden():
            self._transition(4)
            self.hide()
            self.clear()
        # Avoid laying out a whole batch of errors until the user asks for it.
        self.reasons = reasons

    def _transition(self, dy):
        area = self.page.geometry()
        area.setTop(area.bottom() - self.height() + 1)
        return transition(self.parentWidget(), dy, area)

    def toggle(self):
        if not self.isHidden():
            self.reset(self.reasons)
            self.button.setText(self.action)
            self.button.setFocus()
            if self.dismiss.interval():
                self.dismiss.start()
            return
        self.dismiss.stop()
        layer = self._transition(-4)
        self.setPlainText(self.reasons)
        self.show()
        self.raise_()
        if layer:
            layer.raise_()
        self.button.setText("收起")
        self.setFocus()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.toggle()
        else:
            super().keyPressEvent(event)
