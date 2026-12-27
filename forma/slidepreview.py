"""Inline preview of a single slide's extracted text, without a renderer."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QComboBox, QPlainTextEdit, QWidget

from .sources import source_key
from .widgets import PreviewReader, box, btn, lbl, row


class SlidePreview(PreviewReader, QWidget):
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
        self.setup_reader(120)
        self.reset()

    def clear_pages(self):
        with QSignalBlocker(self.pages):
            self.pages.clear()
        self.nav.hide()

    def reset(self, *, wait=False):
        self.source = None
        self.options = {}
        self.format = None
        self.cancel_read(wait=wait)
        self.clear_pages()
        self.text.clear()
        self.status.clear()
        self.hide()

    def select(self, item, fmt, options):
        source = source_key(item)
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
        self.request()

    def update_navigation(self):
        index = self.pages.currentIndex()
        self.previous.setEnabled(index > 0)
        self.next.setEnabled(index + 1 < self.pages.count())

    def request(self):
        self.update_navigation()
        self.text.clear()
        self.status.setText("正在读取本页文字…")
        self.request_read(*self.source, view="slide", number=self.number, format=self.format, **self.options)

    def load_error(self, message):
        self.clear_pages()
        super().load_error(message)

    def display(self, result):
        data = result["items"][0]["sample"]
        self.number = data["number"]
        if not self.pages.count():
            with QSignalBlocker(self.pages):
                for number in data["pages"]:
                    self.pages.addItem(f"原稿第 {number} 页", number)
                self.pages.setCurrentIndex(self.pages.findData(self.number))
            self.update_navigation()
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
