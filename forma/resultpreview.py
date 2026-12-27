"""One active, cancellable read for a result preview dialog."""

from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QDialog, QPushButton, QScrollArea

from .pdfview import Sheet
from .widgets import PreviewReader, focus_input


class PreviewDialog(PreviewReader, QDialog):
    def __init__(self, parent, series):
        super().__init__(parent)
        self.series = series
        self.mtimes = {}
        self.setup_reader(80)

    def setup_navigation(self, position, *, file_keys=False):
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
        self.request_read(self.path, self.mtimes.get(self.path), view="preview", **self.preview_options())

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
        self.mtimes[self.path] = result["items"][0]["mtime"]
        pm = QPixmap()
        pm.loadFromData(result["previews"]["image"])
        self.sheet.display(pm)
        self.sheet.show()
        self.scroll.verticalScrollBar().setValue(0)
        self.scroll.horizontalScrollBar().setValue(0)
        return pm
