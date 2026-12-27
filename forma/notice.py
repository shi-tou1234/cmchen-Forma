"""Read a notice in place without interrupting the active page."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QPlainTextEdit

from .motion import transition


class NoticeDetails(QPlainTextEdit):
    def __init__(self, host):
        super().__init__(host.stack.parentWidget())
        self.host = host
        self.button = host.notice_action
        self.dismiss = host.dismiss
        self.reasons = ""
        self.setObjectName("noticeDetails")
        self.setAccessibleName("处理详情")
        self.setAccessibleDescription("可滚动查看，按 Esc 收起")
        self.setReadOnly(True)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.setTabChangesFocus(True)
        # Keep padding outside the scrolling document so a page ends on a full line.
        self.document().setDocumentMargin(0)
        self.hide()
        host.stack.installEventFilter(self)
        host.notice_label.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.ContentsRectChange, QEvent.FontChange):
            if obj is self.host.stack and not self.isHidden():
                self.place()
            elif obj is self.host.notice_label:
                self.sync_action()
        return super().eventFilter(obj, event)

    def sync_action(self):
        if not self.reasons or not self.isHidden():
            return
        label = self.host.notice_label
        # Measure the summary with the space it would get without the link.
        width = label.width()
        if not self.button.isHidden():
            width += self.button.width() + self.host.notice.layout().spacing()
        self.button.setVisible(
            self.reasons != label.text() or label.fontMetrics().horizontalAdvance(label.text()) > width
        )

    def place(self):
        page = self.host.stack
        area = page.contentsRect().translated(page.pos())
        lines = 6 if "\n" in self.reasons else 3
        margins = self.contentsMargins()
        height = self.fontMetrics().lineSpacing() * lines + margins.top() + margins.bottom()
        height = min(area.height(), height)
        area.setTop(area.bottom() - height + 1)
        self.setGeometry(area)

    def reset(self, reasons="", action=None):
        if not self.isHidden():
            transition(self.parentWidget(), 4, self.geometry())
            self.hide()
            self.clear()
        # Avoid laying out a whole batch of errors until the user asks for it.
        self.reasons = reasons
        self.action = action or "查看原因"

    def toggle(self):
        if not self.isHidden():
            self.reset(self.reasons, self.action)
            self.button.setText(self.action)
            self.sync_action()
            (self.host.notice_close if self.button.isHidden() else self.button).setFocus()
            if self.dismiss.interval():
                self.dismiss.start()
            return
        self.dismiss.stop()
        self.place()
        layer = transition(self.parentWidget(), -4, self.geometry())
        self.show()
        # The viewport takes its real width on show. Laying out while hidden
        # can leave a stale document width and an unnecessary scrollbar.
        self.setPlainText(self.reasons)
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
