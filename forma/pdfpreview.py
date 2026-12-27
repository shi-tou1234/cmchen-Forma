"""Read-only result preview. Render one page at a time in a bounded worker."""

from bisect import bisect_left, bisect_right
from html import escape
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QTextEdit,
    QWidget,
)

from .resultpreview import ResultPreview
from .widgets import box, btn, combo, focus_input, lbl, open_folder, preview_zoom, row, spin


class PDFPreview(ResultPreview):
    def __init__(self, parent, path, pw, *, series=()):
        super().__init__(parent, series)
        self.path = path
        self.pw = pw
        self.file_pw = ""
        self.term = ""
        self.matches = []
        self.setWindowTitle("结果预览  ·  " + Path(self.path).name)
        layout = box(self, m=14, g=9)
        if series:
            index = next((i for i, p in enumerate(series) if Path(p) == Path(self.path)), 0)
            names = [f"{i} / {len(series)}  ·  {Path(p).name}" for i, p in enumerate(series, 1)]
            self.files = combo(names, index)
            self.files.setAccessibleName("切换拆分文件")
            self.files.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.prev_file = btn("上一份", lambda: self.step_file(-1))
            self.next_file = btn("下一份", lambda: self.step_file(1))
            self.prev_file.setToolTip("Ctrl + Page Up")
            self.next_file.setToolTip("Ctrl + Page Down")
            bar = row(self.prev_file, self.files, self.next_file)
            bar.layout().setStretch(1, 1)
            layout.addWidget(bar)
            self.files.currentIndexChanged.connect(self.change_file)
            QShortcut(QKeySequence("Ctrl+PgUp"), self, activated=lambda: self.step_file(-1))
            QShortcut(QKeySequence("Ctrl+PgDown"), self, activated=lambda: self.step_file(1))
        self.bookmarks = QComboBox()
        self.bookmarks.setAccessibleName("按 PDF 书签跳转")
        self.bookmarks.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.bookmarks.currentIndexChanged.connect(self.jump_bookmark)
        self.bookmark_label = lbl("书签", "muted")
        self.bookmark_label.setBuddy(self.bookmarks)
        self.bookmark_bar = row(self.bookmark_label, self.bookmarks)
        # Let resizeEvent stack the rows before the wide layout clamps the width.
        self.bookmark_bar.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.bookmark_bar.layout().setStretch(1, 1)
        self.set_bookmarks([])
        QShortcut(QKeySequence("Ctrl+B"), self.bookmarks, activated=self.bookmarks.setFocus)
        self.query = QLineEdit()
        self.query.setMaxLength(160)
        self.query.setClearButtonEnabled(True)
        self.query.setPlaceholderText("查找文字  ·  Ctrl + F")
        self.query.setAccessibleName("查找 PDF 中的文字")
        self.query.textChanged.connect(self.edit_query)
        self.query.returnPressed.connect(self.find)
        self.find_btn = btn("查找", self.find)
        self.find_btn.setEnabled(False)
        self.text_btn = btn("查看文字", self.toggle_text, "link")
        self.text_btn.setCheckable(True)
        self.text_btn.setToolTip("对照本页画面核对文字，可选中复制。识别结果可能有误。")
        self.search_bar = row(self.query, self.find_btn, self.text_btn)
        self.tools = box()
        self.tools.addWidget(self.bookmark_bar, 2)
        self.tools.addWidget(self.search_bar, 3)
        layout.addLayout(self.tools)
        self.page = spin(1, 1, "", 1)
        self.page.setAccessibleName("预览页码")
        self.page.setToolTip("Ctrl + G 输入页码，按回车跳转")
        self.page.setMinimumWidth(76)
        self.previous = btn("上一页", self.page.stepDown)
        self.next = btn("下一页", self.page.stepUp)
        self.total = lbl("")
        self.page_bar = row(self.previous, None, self.page, self.total, None, self.next)
        layout.addWidget(self.page_bar)
        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setAccessibleName("本页文字，可选中复制")
        self.transcript.hide()
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.scroll)
        self.splitter.addWidget(self.transcript)
        layout.addWidget(self.splitter, 1)
        self.text_limit = lbl("本页文字只显示前 3 万字符。", "muted", True)
        self.text_limit.hide()
        layout.addWidget(self.text_limit)
        self.feedback = QWidget()
        feedback = box(self.feedback)
        feedback.addStretch()
        self.problem = lbl("", "h2", True)
        self.problem.setAlignment(Qt.AlignCenter)
        feedback.addWidget(self.problem)
        self.status = lbl("", "muted", True)
        self.previous_match = btn("上一匹配页", lambda: self.jump(-1), "link")
        self.next_match = btn("下一匹配页", lambda: self.jump(1), "link")
        search = row(self.status, self.previous_match, self.next_match, g=4)
        search.layout().setStretch(0, 1)
        feedback.addWidget(search)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setAccessibleName("此 PDF 的打开密码")
        self.password.setPlaceholderText("输入打开密码")
        self.password.setMinimumWidth(224)
        feedback.addWidget(self.password, 0, Qt.AlignCenter)
        self.retry = btn("重新读取", self.reload, "primary")
        self.retry.setMinimumWidth(122)
        self.password.textChanged.connect(lambda text: self.retry.setEnabled(bool(text)))
        self.password.returnPressed.connect(self.retry.click)
        self.retry.setToolTip("F5 读取原路径当前的 PDF")
        feedback.addWidget(self.retry, 0, Qt.AlignCenter)
        feedback.addStretch()
        layout.addWidget(self.feedback)
        QShortcut(QKeySequence("F5"), self.retry, activated=self.retry.click)
        self.zoom, self.fit = preview_zoom(self.sheet, "页面")
        folder = btn("打开所在目录", lambda: open_folder(self.path), "link")
        layout.addWidget(row(self.zoom, None, folder))
        for key, fn in [
            ("Ctrl+F", lambda: focus_input(self.query)),
            ("F3", lambda: self.jump(1)),
            ("Shift+F3", lambda: self.jump(-1)),
        ]:
            QShortcut(QKeySequence(key), self, activated=fn)
        self.page.valueChanged.connect(self.request)
        self.setup_navigation(self.page)
        self.set_feedback(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 660
        self.tools.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight)
        direction = Qt.Vertical if compact else Qt.Horizontal
        if self.splitter.orientation() != direction:
            self.splitter.setOrientation(direction)
            self.splitter.setSizes([600, 340])

    def toggle_text(self):
        enabled = self.text_btn.isChecked()
        self.text_btn.setText("收起文字" if enabled else "查看文字")
        self.transcript.setVisible(enabled)
        if enabled:
            self.splitter.setSizes([600, 340])
            self.request()
        else:
            self.clear_text()

    def clear_text(self):
        self.transcript.clear()
        self.transcript.setExtraSelections([])
        self.text_limit.hide()

    def display_text(self, info):
        if not self.text_btn.isChecked():
            return
        self.text_limit.setVisible(bool(info.get("text_truncated")))
        self.transcript.setPlaceholderText(
            "此 PDF 限制复制文字。"
            if info.get("copy_restricted")
            else "本页没有可选文字。扫描件可先导出可搜索 PDF。"
        )
        self.transcript.setPlainText(info.get("text", ""))
        marks = []
        if self.term and info.get("text"):
            doc = self.transcript.document()
            cursor = doc.find(self.term)
            while not cursor.isNull() and len(marks) < 200:
                mark = QTextEdit.ExtraSelection()
                mark.cursor = cursor
                mark.format.setBackground(QColor("#ffdf81"))
                mark.format.setForeground(QColor("#23201a"))
                marks.append(mark)
                cursor = doc.find(self.term, cursor)
        self.transcript.setExtraSelections(marks)
        if marks:
            cursor = marks[0].cursor
            cursor.clearSelection()
            self.transcript.setTextCursor(cursor)

    def step_file(self, delta):
        index = self.files.currentIndex() + delta
        if 0 <= index < len(self.series):
            self.files.setCurrentIndex(index)

    def set_bookmarks(self, entries, truncated=False):
        with QSignalBlocker(self.bookmarks):
            self.bookmarks.clear()
            for level, title, page in entries:
                indent = "　" * min(level - 1, 6)
                self.bookmarks.addItem(f"{indent}{title}  ·  第 {page} 页", page)
            count = f"前 {len(entries)} 条" if truncated else f"共 {len(entries)} 条"
            self.bookmarks.setPlaceholderText(f"{count}  ·  Ctrl + B")
            self.bookmark_label.setText(f"书签 · {count}" if truncated else "书签")
            self.bookmarks.setToolTip("")
            self.bookmarks.setVisible(bool(entries))
            self.bookmark_bar.setVisible(bool(entries))
        self.need_bookmarks = False

    def jump_bookmark(self, index):
        if index >= 0:
            page = self.bookmarks.itemData(index)
            if page == self.page.value():
                self.navigation()
            else:
                self.page.setValue(page)

    def change_file(self, index):
        self.path = self.series[index]
        self.file_pw = ""
        self.setWindowTitle("结果预览  ·  " + Path(self.path).name)
        self.open_file()

    def reload(self):
        # Only an explicit retry may accept replacement contents.
        if not self.failed:
            return
        if not self.password.isHidden():
            self.file_pw = self.password.text()
        self.versions.pop(self.path, None)
        self.open_file()

    def reset_file(self):
        self.clear_text()
        self.sheet.hide()
        self.sheet.page = QPixmap()
        self.matches = []
        self.set_bookmarks([])
        self.need_bookmarks = True
        with QSignalBlocker(self.page):
            self.page.setMaximum(1)
            self.page.setEnabled(False)
        self.total.clear()

    def open_file(self):
        self.reset_file()
        self.set_feedback(False)
        if self.term:
            self.matches = None
        self.total.setText("/ … 页")
        self.request()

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
        if not self.matches:
            return
        current = self.page.value() - 1
        if direction > 0:
            index = bisect_right(self.matches, current) % len(self.matches)
        else:
            index = bisect_left(self.matches, current) - 1
        self.page.setValue(self.matches[index] + 1)

    def navigation(self):
        if self.series:
            index = self.files.currentIndex()
            self.files.setToolTip(self.files.currentText())
            self.prev_file.setEnabled(index > 0)
            self.next_file.setEnabled(index + 1 < len(self.series))
        self.previous.setEnabled(self.page.value() > 1)
        self.next.setEnabled(self.page.value() < self.page.maximum())
        if self.bookmarks.count():
            with QSignalBlocker(self.bookmarks):
                if self.bookmarks.currentData() != self.page.value():
                    self.bookmarks.setCurrentIndex(self.bookmarks.findData(self.page.value()))
            tip = self.bookmarks.placeholderText()
            if title := self.bookmarks.currentText():
                tip = f"<qt>{escape(title)}<br>{tip}</qt>"
            self.bookmarks.setToolTip(tip)
        can_jump = bool(self.matches) and (
            len(self.matches) > 1 or self.page.value() - 1 not in self.matches
        )
        self.next_match.setVisible(can_jump)
        self.previous_match.setVisible(can_jump)

    def request(self):
        if self.failed:
            return
        self.zoom.setEnabled(False)
        self.navigation()
        if self.text_btn.isChecked():
            self.clear_text()
            self.transcript.setPlaceholderText("正在读取本页文字…")
        self.status.setText("正在查找…" if self.matches is None else f"正在读取第 {self.page.value()} 页…")
        self.schedule()

    def preview_options(self):
        return dict(
            pdf_only=True,
            include_bookmarks=self.need_bookmarks,
            include_text=self.text_btn.isChecked(),
            page=self.page.value() - 1,
            pw=self.file_pw or self.pw,
            query=self.term,
            find=self.matches is None,
        )

    def set_feedback(self, failed, *, locked=False):
        self.failed = failed
        self.splitter.setVisible(not failed)
        self.layout().setStretchFactor(self.feedback, int(failed))
        self.problem.setVisible(failed)
        self.password.clear()
        self.password.setVisible(locked)
        self.retry.setVisible(failed)
        self.retry.setEnabled(not locked)
        for bar in (self.search_bar, self.page_bar, self.zoom):
            bar.setVisible(not failed)
            bar.setEnabled(not failed)
        self.find_btn.setEnabled(not failed and bool(self.query.text().strip()))
        self.status.setAlignment(Qt.AlignCenter if failed else Qt.AlignLeft | Qt.AlignVCenter)

    def load_error(self, message):
        self.file_pw = ""
        self.reset_file()
        locked = "PDF 需要正确的打开密码" in message
        self.set_feedback(True, locked=locked)
        if locked:
            self.password.setFocus()
        self.navigation()
        title = f"第 {self.files.currentIndex() + 1} 份" if self.series else "这份 PDF"
        self.problem.setText(title + "暂时无法预览")
        if "已变更" in message:
            message = "PDF 已变更。重新读取将显示原位置的新文件。"
        elif "已移动或不存在" in message:
            message = "PDF 已移动或不存在。移回原位置后可重新读取。"
        elif locked:
            message = "请输入正确的打开密码，按回车重试。"
        super().load_error(message)

    def display(self, result):
        # If the first part was missing, keep the first working password for
        # the series. A different password on a replacement stays local to it.
        if self.series and self.file_pw and not self.pw:
            self.pw, self.file_pw = self.file_pw, ""
        self.zoom.setEnabled(True)
        info = result["items"][0]
        if "bookmarks" in info:
            self.set_bookmarks(info["bookmarks"], info.get("bookmarks_truncated", False))
        if "matches" in info:
            self.matches = info["matches"]
        with QSignalBlocker(self.page):
            self.page.setMaximum(info["count"])
            self.page.setValue(info["page"] + 1)
            self.page.setEnabled(True)
        self.total.setText(f"/ {info['count']} 页")
        self.show_image(result)
        self.display_text(info)
        self.navigation()
        text = "PgUp / PgDn 翻页"
        if self.term and self.matches:
            text = f"匹配 {len(self.matches)} 页"
            if info.get("truncated"):
                text += "，仅标出前 200 处"
        elif self.term:
            text = "未找到匹配文字。扫描件可先导出可搜索 PDF。"
        if info.get("bookmark_error"):
            text += "  ·  书签无法读取"
        self.status.setText(text)

    def done(self, result):
        self.pw = ""
        self.file_pw = ""
        self.password.clear()
        self.set_bookmarks([])
        self.clear_text()
        super().done(result)
