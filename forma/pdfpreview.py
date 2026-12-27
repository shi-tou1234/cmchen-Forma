"""Read-only result preview. Render one page at a time in a bounded worker."""

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QDialog, QPushButton, QScrollArea

from .pdfview import Sheet
from .widgets import Worker, box, btn, lbl, open_folder, row, spin


class PDFPreview(QDialog):
    def __init__(self, parent, data):
        super().__init__(parent)
        self.item = data["items"][0]
        self.pw = data["pw"]
        self.setWindowTitle("结果预览  ·  " + Path(self.item["path"]).name)
        self.zoom = 1
        self.worker = None
        self.pending = None
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.load)
        layout = box(self, m=14, g=9)
        self.page = spin(1, self.item["count"], "", 1)
        self.page.setAccessibleName("预览页码")
        self.page.setMinimumWidth(76)
        self.previous = btn("上一页", self.page.stepDown)
        self.next = btn("下一页", self.page.stepUp)
        layout.addWidget(row(self.previous, None, self.page, f"/ {self.item['count']} 页", None, self.next))
        self.sheet = Sheet()
        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignCenter)
        self.scroll.setWidget(self.sheet)
        layout.addWidget(self.scroll, 1)
        self.status = lbl("", "muted", True)
        layout.addWidget(self.status)
        self.fit = btn("适应", lambda: self.scale(0))
        layout.addWidget(
            row(
                btn("−", lambda: self.scale(0.8)),
                self.fit,
                btn("＋", lambda: self.scale(1.25)),
                None,
                btn("打开所在目录", lambda: open_folder(self.item["path"]), "link"),
            )
        )
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        for key, fn in [("PgUp", self.page.stepDown), ("PgDown", self.page.stepUp)]:
            QShortcut(QKeySequence(key), self, activated=fn)
        self.page.valueChanged.connect(self.request)
        self.resize(min(860, parent.window().width()), min(740, parent.window().height() - 26))
        self.display(data)

    def navigation(self):
        self.previous.setEnabled(self.page.value() > 1)
        self.next.setEnabled(self.page.value() < self.page.maximum())

    def request(self):
        self.navigation()
        self.pending = self.page.value() - 1
        self.sheet.hide()
        self.status.setText(f"正在读取第 {self.page.value()} 页…")
        if self.worker:
            self.worker.stop.set()
        self.delay.start(80)

    def load(self):
        if self.worker or self.pending is None:
            return
        job = dict(
            paths=[self.item["path"]],
            mtimes=[self.item["mtime"]],
            target="probe",
            options=dict(view="preview", page=self.pending, pw=self.pw),
        )
        self.pending = None
        self.worker = Worker(job, 60)
        self.worker.finished.connect(self.loaded)
        self.worker.start()

    def loaded(self):
        task, self.worker = self.worker, None
        if not task:
            return
        if self.pending is not None:
            if not self.delay.isActive():
                self.load()
            return
        if task.error:
            self.status.setText(task.error[:160])
            return
        self.display(task.result)

    def display(self, result):
        pm = QPixmap()
        pm.loadFromData(result["previews"]["image"])
        self.sheet.page = pm
        self.sheet.show()
        self.navigation()
        self.redraw()
        self.scroll.verticalScrollBar().setValue(0)
        self.scroll.horizontalScrollBar().setValue(0)
        self.status.setText(f"第 {self.page.value()} 页  ·  Page Up / Page Down 翻页")

    def scale(self, factor):
        self.zoom = max(0.4, min(3, self.zoom * factor)) if factor else 1
        self.redraw()

    def redraw(self):
        self.sheet.display(
            self.sheet.page,
            max(10, int((self.scroll.width() - 18) * self.zoom)),
            max(10, int((self.scroll.height() - 18) * self.zoom)),
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.redraw()

    def done(self, result):
        self.delay.stop()
        if self.worker:
            self.worker.stop.set()
            self.worker.wait()
            self.worker = None
        self.pw = ""
        super().done(result)
