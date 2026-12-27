"""One active, cancellable read for a result preview dialog."""

from PySide6.QtCore import QTimer
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QDialog, QPushButton, QScrollArea

from .pdfview import Sheet
from .widgets import Worker, focus_input


class PreviewDialog(QDialog):
    def __init__(self, parent, series):
        super().__init__(parent)
        self.series = series
        self.worker = None
        self.mtimes = {}
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.load)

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
        if self.worker:
            self.worker.stop.set()
        self.delay.start(80)

    def load(self):
        if self.worker:
            return
        job = dict(paths=[self.path], target="probe", options=dict(view="preview", **self.preview_options()))
        if self.path in self.mtimes:
            job["mtimes"] = [self.mtimes[self.path]]
        self.worker = Worker(job, 60)
        self.worker.finished.connect(self.loaded)
        self.worker.start()

    def loaded(self):
        task, self.worker = self.worker, None
        if not task:
            return
        if task.stop.is_set():
            # When the next request's timer expired during cancellation, it
            # left the worker in place. Only the latest selection is needed.
            if not self.delay.isActive():
                self.load()
            return
        if task.error:
            self.load_error(task.error)
            return
        self.display(task.result)

    def load_error(self, message):
        self.status.setText(message[:160])

    def done(self, result):
        self.delay.stop()
        if self.worker:
            self.worker.stop.set()
            self.worker.wait()
            self.worker = None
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
