"""Read a notice in place without interrupting the active page."""

from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QPlainTextEdit

from .motion import transition


def report_import(page, errors, duplicates=()):
    """A skipped duplicate must not hide a failed read, or vice versa."""
    if not duplicates:
        if errors:
            title = errors[0] if len(errors) == 1 else f"{len(errors)} 个文件未能打开"
            page.host.message(title, details="\n".join(errors))
        return

    def include():
        page.loaded({"items": duplicates}, allow_duplicates=True)
        report_import(page, errors)

    title = f"已跳过 {len(duplicates)} 个重复文件"
    details = ""
    if errors:
        title = f"未打开{len(errors)} · 重复{len(duplicates)}"
        skipped = [f"{Path(item['path']).name} · 重复文件，已跳过" for item in duplicates]
        details = "\n".join([*errors, *skipped])
    page.host.message(title, "仍然添加", include, details=details)
    if errors:
        tip = f"只添加跳过的 {len(duplicates)} 个重复文件"
        page.host.notice_extra.setToolTip(tip)
        page.host.notice_extra.setAccessibleDescription(tip)


class NoticeDetails(QPlainTextEdit):
    action = "查看原因"

    def __init__(self, host):
        super().__init__(host.stack.parentWidget())
        self.host = host
        self.button = host.notice_action
        self.dismiss = host.dismiss
        self.reasons = ""
        self.setObjectName("noticeDetails")
        self.setAccessibleName("未完成原因")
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

    def reset(self, reasons=""):
        if not self.isHidden():
            transition(self.parentWidget(), 4, self.geometry())
            self.hide()
            self.clear()
        # Avoid laying out a whole batch of errors until the user asks for it.
        self.reasons = reasons

    def toggle(self):
        if not self.isHidden():
            self.reset(self.reasons)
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
