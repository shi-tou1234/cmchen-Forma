"""One active, cancellable read for a result preview dialog."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QComboBox, QDialog, QPushButton, QScrollArea, QWidget

from .pdfview import Sheet
from .sources import file_version
from .widgets import Elided, PreviewReader, box, btn, combo, focus_input, lbl, open_folder, row, spin


class PreviewDialog(PreviewReader, QDialog):
    def __init__(self, parent, series):
        super().__init__(parent)
        self.series = series
        self.versions = {}
        self.setup_reader(80)

    def setup_files(self, layout, kind, unit, *, modifier=""):
        """Pictures and CSVs share a filename picker and one-based file number."""
        count = len(self.series)
        self.position = None
        if count == 1:
            name = Path(self.series[0]).name
            self.name = Elided(name)
            self.name.setToolTip(name)
            layout.addWidget(self.name)
            return
        self.files = combo([Path(p).name for p in self.series])
        self.files.setAccessibleName("按文件名切换" + kind)
        self.files.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        layout.addWidget(self.files)
        self.position = spin(1, count, "", 1)
        self.position.setAccessibleName(kind + "序号")
        self.position.setToolTip("Ctrl + G 输入序号，回车跳转")
        self.position.setMinimumWidth(76)
        self.previous = btn("上一" + unit, self.position.stepDown)
        self.next = btn("下一" + unit, self.position.stepUp)
        self.previous.setToolTip(modifier + "Page Up")
        self.next.setToolTip(modifier + "Page Down")
        layout.addWidget(row(self.previous, None, self.position, lbl(f"/ {count} {unit}"), None, self.next))
        self.files.currentIndexChanged.connect(lambda i: self.position.setValue(i + 1))
        self.position.valueChanged.connect(self.change)

    def select_file(self, number):
        self.path = self.series[number - 1]
        name = Path(self.path).name
        self.setWindowTitle("结果预览  ·  " + name)
        if self.position:
            self.files.setCurrentIndex(number - 1)
            self.files.setToolTip(name)
            self.previous.setEnabled(number > 1)
            self.next.setEnabled(number < len(self.series))

    def setup_feedback(self, layout, kind, style="", *, wrap=False):
        self.feedback = QWidget()
        message = box(self.feedback)
        message.addStretch()
        self.problem = lbl("", "h2", wrap)
        self.problem.setAlignment(Qt.AlignCenter)
        message.addWidget(self.problem)
        self.status = lbl("", "muted", True)
        self.add_status(message)
        self.retry = btn("重新读取", self.reload, style)
        gap = " " if kind.isascii() else ""
        self.retry.setToolTip(f"F5 读取原位置当前的{gap}{kind}")
        self.changed_message = f"{kind}{gap}已变更。重新读取将显示原位置的新文件。"
        message.addWidget(self.retry, 0, Qt.AlignCenter)
        message.addStretch()
        layout.addWidget(self.feedback)
        QShortcut(QKeySequence("F5"), self.retry, activated=self.retry.click)

    def add_status(self, layout):
        layout.addWidget(self.status)

    def load_error(self, message):
        super().load_error(self.changed_message if "已变更" in message else message)

    def reload(self):
        # Only a visible, enabled retry may accept a replacement file.
        if self.retry.isVisible() and self.retry.isEnabled():
            self.versions.pop(self.path, None)
            self.reopen()

    def setup_footer(self, position, *controls, file_keys=False):
        self.folder = btn("打开所在目录", lambda: open_folder(self.path), "link")
        self.layout().addWidget(row(*controls, None, self.folder))
        # Return commits the position without clicking a dialog button.
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        if position is not None:
            modifier = "Ctrl+" if file_keys else ""
            QShortcut(QKeySequence(modifier + "PgUp"), self, activated=position.stepDown)
            QShortcut(QKeySequence(modifier + "PgDown"), self, activated=position.stepUp)
            QShortcut(QKeySequence("Ctrl+G"), self, activated=lambda: focus_input(position))
        window = self.parentWidget().window()
        self.resize(min(860, window.width()), min(740, window.height() - 26))

    def schedule(self):
        self.request_read(self.path, self.versions.get(self.path), view="preview", **self.preview_options())

    def remember(self, item):
        # Remember just the version, never the text, cells or image bytes of other files.
        self.versions[self.path] = file_version(item)

    def done(self, result):
        self.cancel_read(wait=True)
        super().done(result)


class ResultPreview(PreviewDialog):
    """Rendered PDF pages and image previews."""

    def __init__(self, parent, series):
        super().__init__(parent, series)
        self.scroll = QScrollArea()
        self.sheet = Sheet(self.scroll)

    def schedule(self):
        self.sheet.hide()
        super().schedule()

    def show_image(self, result):
        self.remember(result["items"][0])
        pm = QPixmap()
        pm.loadFromData(result["previews"]["image"])
        self.sheet.display(pm)
        self.sheet.show()
        self.scroll.verticalScrollBar().setValue(0)
        self.scroll.horizontalScrollBar().setValue(0)
        return pm
