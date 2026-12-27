"""Read-only result preview. Render one page at a time in a bounded worker."""

from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QDialog, QLineEdit, QPushButton, QScrollArea

from .pdfview import Sheet
from .widgets import Worker, box, btn, lbl, open_folder, row, spin


class PDFPreview(QDialog):
    def __init__(self, parent, data):
        super().__init__(parent)
        self.item = data["items"][0]
        self.pw = data["pw"]
        self.term = ""
        self.matches = []
        self.setWindowTitle("结果预览  ·  " + Path(self.item["path"]).name)
        self.zoom = 1
        self.worker = None
        self.pending = None
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.load)
        layout = box(self, m=14, g=9)
        self.query = QLineEdit()
        self.query.setMaxLength(160)
        self.query.setClearButtonEnabled(True)
        self.query.setPlaceholderText("查找 PDF 中的文字  ·  Ctrl + F")
        self.query.setAccessibleName("查找 PDF 中的文字")
        self.query.textChanged.connect(self.edit_query)
        self.query.returnPressed.connect(self.find)
        self.find_btn = btn("查找", self.find)
        self.find_btn.setEnabled(False)
        layout.addWidget(row(self.query, self.find_btn))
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
        self.scroll.installEventFilter(self)
        layout.addWidget(self.scroll, 1)
        self.status = lbl("", "muted", True)
        self.previous_match = btn("上一匹配页", lambda: self.jump(-1), "link")
        self.next_match = btn("下一匹配页", lambda: self.jump(1), "link")
        layout.addWidget(row(self.status, None, self.previous_match, self.next_match, g=4))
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
        for key, fn in [
            ("PgUp", self.page.stepDown),
            ("PgDown", self.page.stepUp),
            ("Ctrl+F", self.focus_query),
            ("F3", lambda: self.jump(1)),
            ("Shift+F3", lambda: self.jump(-1)),
        ]:
            QShortcut(QKeySequence(key), self, activated=fn)
        self.page.valueChanged.connect(self.request)
        self.resize(min(860, parent.window().width()), min(740, parent.window().height() - 26))
        self.display(data)

    def focus_query(self):
        self.query.setFocus()
        self.query.selectAll()

    def edit_query(self):
        self.find_btn.setEnabled(bool(self.query.text().strip()))
        if self.term:
            self.term = ""
            self.matches = []
            self.request()

    def find(self):
        query = self.query.text().strip()
        if not query:
            return
        if query == self.term and self.matches:
            return self.jump(1)
        self.term = query
        self.matches = None
        self.request()

    def jump(self, direction):
        if self.matches:
            pages = self.matches if direction > 0 else self.matches[::-1]
            current = self.page.value() - 1
            target = next((n for n in pages if (n - current) * direction > 0), pages[0])
            self.page.setValue(target + 1)

    def navigation(self):
        self.previous.setEnabled(self.page.value() > 1)
        self.next.setEnabled(self.page.value() < self.page.maximum())
        can_jump = bool(self.matches) and (
            len(self.matches) > 1 or self.page.value() - 1 not in self.matches
        )
        self.next_match.setVisible(can_jump)
        self.previous_match.setVisible(can_jump)

    def request(self):
        self.navigation()
        self.pending = self.page.value() - 1
        self.sheet.hide()
        self.status.setText("正在查找…" if self.matches is None else f"正在读取第 {self.page.value()} 页…")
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
            options=dict(
                view="preview", page=self.pending, pw=self.pw, query=self.term, find=self.matches is None
            ),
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
        info = result["items"][0]
        if "matches" in info:
            self.matches = info["matches"]
        with QSignalBlocker(self.page):
            self.page.setValue(info["page"] + 1)
        pm = QPixmap()
        pm.loadFromData(result["previews"]["image"])
        self.sheet.page = pm
        self.sheet.show()
        self.navigation()
        self.redraw()
        self.scroll.verticalScrollBar().setValue(0)
        self.scroll.horizontalScrollBar().setValue(0)
        text = f"第 {self.page.value()} 页  ·  Page Up / Page Down 翻页"
        if self.term and self.matches:
            text = f"匹配 {len(self.matches)} 页"
            if info.get("truncated"):
                text += "，仅标出前 200 处"
        elif self.term:
            text = "未找到匹配文字。扫描件可先导出可搜索 PDF。"
        self.status.setText(text)

    def scale(self, factor):
        self.zoom = max(0.4, min(3, self.zoom * factor)) if factor else 1
        self.redraw()

    def redraw(self):
        self.sheet.display(
            self.sheet.page,
            max(10, int((self.scroll.width() - 18) * self.zoom)),
            max(10, int((self.scroll.height() - 18) * self.zoom)),
        )

    def eventFilter(self, obj, event):
        if obj is self.scroll and event.type() in (QEvent.Resize, QEvent.Show):
            self.redraw()
        return False

    def done(self, result):
        self.delay.stop()
        if self.worker:
            self.worker.stop.set()
            self.worker.wait()
            self.worker = None
        self.pw = ""
        super().done(result)
