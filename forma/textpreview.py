"""Review a saved text, Markdown or HTML file without rendering it."""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import QComboBox, QLineEdit, QPlainTextEdit, QTextEdit, QWidget

from .resultpreview import PreviewDialog
from .textreader import PART_SIZE
from .widgets import Elided, box, btn, combo, focus_input, lbl, open_folder, row, spin


class TextPreview(PreviewDialog):
    def __init__(self, parent, series):
        super().__init__(parent, series)
        layout = box(self, m=14, g=9)
        self.match = None
        self.requested = {}
        self.summary = ""
        self.shifted = False
        self.files = None
        if len(series) > 1:
            self.files = combo([f"{i} / {len(series)}  ·  {Path(p).name}" for i, p in enumerate(series, 1)])
            self.files.setAccessibleName("按文件名切换文本")
            self.files.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.files.currentIndexChanged.connect(self.change)
            layout.addWidget(self.files)
        else:
            name = Path(series[0]).name
            caption = Elided(name)
            caption.setObjectName("h2")
            caption.setToolTip(name)
            layout.addWidget(caption)
        self.query = QLineEdit()
        self.query.setAccessibleName("查找全文")
        self.query.setPlaceholderText("查找全文  ·  Ctrl + F")
        self.query.setMaxLength(160)
        self.query.setClearButtonEnabled(True)
        self.previous_match = btn("上一处", lambda: self.find(True))
        self.next_match = btn("查找", lambda: self.find(False))
        self.previous_match.setToolTip("Shift + F3")
        self.next_match.setToolTip("回车或 F3")
        self.query.textChanged.connect(self.edit_query)
        self.query.returnPressed.connect(self.next_match.click)
        self.search = row(self.query, self.previous_match, self.next_match)
        self.search.layout().setStretch(0, 1)
        layout.addWidget(self.search)

        self.part = spin(1, 1, "", 1)
        self.part.setMinimumWidth(76)
        self.part.setAccessibleName("文本段号")
        self.part.setToolTip("Ctrl + G 输入段号，按回车跳转")
        self.previous = btn("上一段", self.part.stepDown)
        self.next = btn("下一段", self.part.stepUp)
        self.previous.setToolTip("Ctrl + Page Up")
        self.next.setToolTip("Ctrl + Page Down")
        self.total = lbl("")
        self.part_bar = row(self.previous, None, self.part, self.total, None, self.next)
        self.part.valueChanged.connect(lambda _: self.request())
        layout.addWidget(self.part_bar)

        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setTabChangesFocus(True)
        self.body.setAccessibleName("文本原文，只读")
        self.body.document().setDocumentMargin(12)
        layout.addWidget(self.body, 1)
        self.feedback = QWidget()
        message = box(self.feedback)
        message.addStretch()
        self.problem = lbl("暂时无法预览这份文本", "h2", True)
        self.problem.setAlignment(Qt.AlignCenter)
        message.addWidget(self.problem)
        self.status = lbl("", "muted", True)
        message.addWidget(self.status)
        self.retry = btn("重新读取", self.reload, "primary")
        self.retry.setToolTip("F5 读取原位置当前的文本")
        message.addWidget(self.retry, 0, Qt.AlignCenter)
        message.addStretch()
        layout.addWidget(self.feedback)
        self.folder = btn("打开所在目录", lambda: open_folder(self.path), "link")
        layout.addWidget(row(None, self.folder))
        QShortcut(QKeySequence("Ctrl+F"), self.query, activated=lambda: focus_input(self.query))
        QShortcut(QKeySequence("F3"), self.next_match, activated=self.next_match.click)
        QShortcut(QKeySequence("Shift+F3"), self.previous_match, activated=self.previous_match.click)
        QShortcut(QKeySequence("F5"), self.retry, activated=self.retry.click)
        self.setup_navigation(self.part, file_keys=True)
        self.change(0)

    def change(self, index):
        self.path = self.series[index]
        name = Path(self.path).name
        self.setWindowTitle("结果预览  ·  " + name)
        if self.files:
            self.files.setToolTip(name)
        with QSignalBlocker(self.query):
            self.query.clear()
        self.navigation(1, 1)
        self.request()

    def navigation(self, part, total):
        with QSignalBlocker(self.part):
            self.part.setMaximum(total)
            self.part.setValue(part)
        self.total.setText(f"/ {total} 段")
        self.part_bar.setVisible(total > 1)
        self.previous.setEnabled(part > 1)
        self.next.setEnabled(part < total)

    def edit_query(self):
        self.match = None
        self.body.setExtraSelections([])
        self.status.setText(self.summary)
        # A pending search belongs to the previous query. A cross-part hit
        # may also have shifted the window away from its normal start.
        if self.shifted or self.requested.get("query") and (self.delay.isActive() or self.worker):
            self.request()
        else:
            self.search_buttons()

    def search_buttons(self, *, finding=False):
        # A repeat before the new offset arrives would restart from the part boundary.
        enabled = bool(self.query.text()) and not finding
        self.previous_match.setEnabled(enabled)
        self.next_match.setEnabled(enabled)
        continuing = finding and "offset" in self.requested
        self.next_match.setText("下一处" if self.match or continuing else "查找")

    def find(self, backward):
        query = self.query.text()
        if not query:
            return
        options = dict(query=query, backward=backward)
        if self.match:
            options["offset"] = self.match[0 if backward else 1]
        self.request(**options)

    def request(self, **options):
        self.requested = dict(text_only=True, part=self.part.value(), **options)
        self.match = None
        self.shifted = False
        self.body.clear()
        self.body.setExtraSelections([])
        self.search_buttons(finding=bool(options))
        self.previous.setEnabled(self.part.value() > 1)
        self.next.setEnabled(self.part.value() < self.part.maximum())
        self.set_feedback(False)
        self.summary = "正在查找全文…" if options else "正在读取文字…"
        self.status.setText(self.summary)
        self.schedule()

    def preview_options(self):
        return self.requested

    def set_feedback(self, failed):
        self.body.setVisible(not failed)
        self.search.setVisible(not failed)
        self.problem.setVisible(failed)
        self.retry.setVisible(failed)
        self.layout().setStretchFactor(self.feedback, int(failed))
        self.status.setAlignment(Qt.AlignCenter if failed else Qt.AlignLeft)

    def load_error(self, message):
        self.navigation(1, 1)
        self.set_feedback(True)
        if "已变更" in message:
            message = "文本已变更。重新读取将显示原位置的新文件。"
        super().load_error(message)

    def reload(self):
        self.mtimes.pop(self.path, None)
        self.change(self.files.currentIndex() if self.files else 0)

    def display(self, result):
        item = result["items"][0]
        self.mtimes[self.path] = item["mtime"]
        self.navigation(item["part"], item["parts"])
        self.body.setPlainText(item["text"])
        self.body.verticalScrollBar().setValue(0)
        self.match = item["match"]
        start = item["start"]
        self.shifted = start != (item["part"] - 1) * PART_SIZE
        self.summary = f"共 {item['length']:,} 个字符"
        if item["parts"] > 1:
            self.summary = f"第 {start + 1:,} 至 {start + len(item['text']):,} 个字符  ·  " + self.summary
        note = self.summary
        if self.match:
            self.mark(item["text"], self.match[0] - start, self.match[1] - start)
            note = f"匹配第 {item['line']:,} 行"
            if item["wrapped"]:
                note += "  ·  已从末尾继续" if self.requested["backward"] else "  ·  已从开头继续"
        elif self.requested.get("query"):
            note = "全文未找到匹配文字。"
        self.status.setText(note)
        self.search_buttons()

    def mark(self, text, begin, end):
        # Qt cursor positions use UTF-16 code units, including for emoji.
        mark = QTextEdit.ExtraSelection()
        cursor = self.body.textCursor()
        cursor.setPosition(len(text[:begin].encode("utf-16-le")) // 2)
        cursor.setPosition(len(text[:end].encode("utf-16-le")) // 2, QTextCursor.KeepAnchor)
        mark.cursor = cursor
        mark.format.setBackground(QColor("#ffdf81"))
        mark.format.setForeground(QColor("#23201a"))
        self.body.setExtraSelections([mark])
        cursor.clearSelection()
        self.body.setTextCursor(cursor)
        self.body.centerCursor()

    def done(self, result):
        self.requested = {}
        self.shifted = False
        self.match = None
        with QSignalBlocker(self.query):
            self.query.clear()
        self.body.clear()
        self.body.setExtraSelections([])
        super().done(result)
