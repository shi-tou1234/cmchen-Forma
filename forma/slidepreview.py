"""Inline preview of a single slide's extracted text, without a renderer."""

from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QComboBox, QPlainTextEdit, QWidget

from .widgets import Worker, box, btn, lbl, row


class SlidePreview(QWidget):
    def __init__(self):
        super().__init__()
        layout = box(self, g=8)
        self.previous = btn("上一页", lambda: self.pages.setCurrentIndex(self.pages.currentIndex() - 1))
        self.next = btn("下一页", lambda: self.pages.setCurrentIndex(self.pages.currentIndex() + 1))
        self.previous.setToolTip("Ctrl + Page Up")
        self.next.setToolTip("Ctrl + Page Down")
        self.pages = QComboBox()
        self.pages.setAccessibleName("按原稿页码查看提取内容，不改变导出范围")
        self.pages.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.pages.currentIndexChanged.connect(self.change_page)
        self.nav = row(self.previous, self.pages, self.next)
        self.nav.layout().setStretch(1, 1)
        layout.addWidget(self.nav)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName("本页提取内容，只读")
        self.text.document().setDocumentMargin(12)
        layout.addWidget(self.text, 1)
        self.status = lbl("", "muted", True)
        layout.addWidget(self.status)
        QShortcut(QKeySequence("Ctrl+PgUp"), self.nav, activated=self.previous.click)
        QShortcut(QKeySequence("Ctrl+PgDown"), self.nav, activated=self.next.click)
        self.worker = None
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self.load)
        self.reset()

    def clear_pages(self):
        with QSignalBlocker(self.pages):
            self.pages.clear()
        self.nav.hide()

    def reset(self):
        self.source = None
        self.options = {}
        self.format = None
        self.delay.stop()
        if self.worker:
            self.worker.stop.set()
        self.clear_pages()
        self.text.clear()
        self.status.clear()
        self.hide()

    def shutdown(self):
        self.reset()
        if self.worker:
            self.worker.wait()
            self.worker = None

    def select(self, item, fmt, options):
        source = (item["path"], item["mtime"])
        if self.source == source and self.format == fmt and self.options == options:
            return
        if self.source != source:
            self.number = 1
        self.source, self.format, self.options = source, fmt, options
        self.clear_pages()
        self.show()
        self.request()

    def change_page(self, index):
        if index < 0:
            return
        self.number = self.pages.itemData(index)
        self.previous.setEnabled(index > 0)
        self.next.setEnabled(index + 1 < self.pages.count())
        self.request()

    def request(self):
        self.text.clear()
        self.status.setText("正在读取本页文字…")
        if self.worker:
            self.worker.stop.set()
        self.delay.start(120)

    def load(self):
        if self.worker or not self.source:
            return
        path, mtime = self.source
        options = dict(view="slide", number=self.number, format=self.format, **self.options)
        job = dict(target="probe", paths=[path], mtimes=[mtime], options=options)
        self.worker = Worker(job, 60)
        self.worker.finished.connect(self.loaded)
        self.worker.start()

    def loaded(self):
        worker, self.worker = self.worker, None
        if not worker:
            return
        if worker.stop.is_set():
            if self.source and not self.delay.isActive():
                self.load()
            return
        if worker.error:
            self.clear_pages()
            self.status.setText(worker.error[:160])
            return
        data = worker.result["items"][0]["sample"]
        self.number = data["number"]
        if not self.pages.count():
            with QSignalBlocker(self.pages):
                for number in data["pages"]:
                    self.pages.addItem(f"原稿第 {number} 页", number)
                self.pages.setCurrentIndex(self.pages.findData(self.number))
        index = self.pages.currentIndex()
        self.previous.setEnabled(index > 0)
        self.next.setEnabled(index + 1 < self.pages.count())
        self.nav.setVisible(self.pages.count() > 1)
        self.text.setPlainText(data["text"])
        note = "Markdown 原文" if self.format == "md" else "纯文字"
        note += f"  ·  将提取 {self.pages.count()} 页"
        if data["hidden_count"]:
            mode = "含" if self.options.get("hidden_slides") else "跳过"
            note += f"  ·  {mode} {data['hidden_count']} 张隐藏页"
        if data["shortened"]:
            note += "。本页只预览前 3 万字符。"
        self.status.setText(note)
