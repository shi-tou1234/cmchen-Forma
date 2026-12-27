"""PDF export controls shared by conversion and the page workspace."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLineEdit, QWidget

from .core import MAX_PAGES, split_ranges
from .errors import error_text
from .motion import Check
from .widgets import box, btn, combo, lbl, row, spin


def searchable_option():
    control = Check("让扫描页可搜索（OCR）")
    control.setToolTip("在本机识别简体中文和英文，保留页面画面。已有可选文字的页面会跳过。")
    return control


def bookmark_option():
    control = Check("保留 PDF 书签")
    control.setToolTip("只保留指向本份页面的书签标题和层级，按新页码定位。不会复制外部链接。")
    return control


class SplitOptions(QWidget):
    changed = Signal()

    def __init__(self, allow_manual=True):
        super().__init__()
        layout = box(self, g=7)
        self.mode = combo(["按固定页数拆分", "在指定页后拆分"])
        self.mode.setAccessibleName("拆分方式")
        self.mode.setVisible(allow_manual)
        layout.addWidget(self.mode)
        self.every = spin(1, MAX_PAGES, " 页", 1)
        self.every.setAccessibleName("每份页数")
        self.every.setKeyboardTracking(True)
        self.fixed = row("每份", self.every)
        layout.addWidget(self.fixed)
        self.after = QLineEdit()
        self.after.setMaxLength(2048)
        self.after.setAccessibleName("拆分位置")
        self.after.setPlaceholderText("在第几页后拆分，如 2,5")
        layout.addWidget(self.after)
        self.chapter_after = ""
        self.hint = lbl("", "muted", True)
        layout.addWidget(self.hint)
        self.summary = lbl("", "muted", True)
        layout.addWidget(self.summary)
        self.adjust = btn("转为手动调整", self.edit_chapters, "link")
        layout.addWidget(self.adjust)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.every.valueChanged.connect(lambda _: self.changed.emit())
        self.after.textChanged.connect(lambda _: self.changed.emit())
        self.mode_changed()

    def mode_changed(self):
        manual = self.mode.currentIndex() == 1
        chapters = self.mode.currentIndex() == 2
        self.after.setVisible(manual)
        self.adjust.setVisible(chapters)
        self.hint.setVisible(manual or chapters)
        if manual:
            self.hint.setText("只计算本次导出的页面，从 1 开始编号。")
        self.fixed.setVisible(not (manual or chapters))
        self.changed.emit()

    def edit_chapters(self):
        self.after.setText(self.chapter_after)
        self.mode.setCurrentIndex(1)
        self.after.setFocus()

    def reset(self):
        self.mode.setCurrentIndex(0)
        if self.mode.count() > 2:
            self.mode.removeItem(2)
        self.chapter_after = ""
        self.every.setValue(1)
        self.after.clear()

    def options(self):
        if self.mode.currentIndex() == 2:
            return {"split_after": self.chapter_after}
        if self.mode.currentIndex() == 1:
            return {"split_after": self.after.text()}
        return {"split_every": self.every.value()}

    def review_batch(self, items):
        counts = [item.get("count") for item in items]
        if any(n is not None and not 1 <= n <= MAX_PAGES for n in counts):
            self.summary.setText("单份 PDF 需包含 1 至 2000 页。")
            return False
        if None in counts:
            self.summary.setText("含加密文件，解锁后按各文件页数分别拆分。")
        elif len(counts) == 1:
            return self.review(counts[0])
        else:
            every = self.every.value()
            parts = sum((n + every - 1) // every for n in counts)
            self.summary.setText(f"{len(counts)} 个文件分别拆分，共 {parts} 份。")
        return True

    def review(self, count, *, chapters=None):
        if chapters is not None and self.mode.count() == 2:
            self.mode.addItem("按一级书签拆分")
        elif chapters is None and self.mode.currentIndex() != 2 and self.mode.count() > 2:
            self.mode.removeItem(2)
        if self.mode.currentIndex() == 2:
            # Keep this mode when the selection loses its last boundary.
            # Falling back to the default would silently save one file per page.
            cuts = [n for n in chapters or () if n > 0]
            self.chapter_after = ",".join(map(str, cuts))
            self.adjust.setEnabled(bool(cuts))
            self.hint.setVisible(bool(cuts))
            if not cuts:
                self.hint.clear()
                self.summary.setText("没有指向本次第 2 页或后续页的一级书签。请调整选页或拆分方式。")
                return False
            pages = "、".join(str(n + 1) for n in cuts[:6])
            prefix = f"前 {cuts[0]} 页单独保存。" if chapters[0] else ""
            self.hint.setText(f"{prefix}从第 {pages}{' 等页' if len(cuts) > 6 else ' 页'}起另存新文件。")
        if self.mode.currentIndex() in (1, 2):
            try:
                groups = split_ranges(count, after=self.options()["split_after"])
            except ValueError as exc:
                self.summary.setText(error_text(exc))
                return False
            sizes = "、".join(str(end - start) for start, end in groups[:6])
            text = f"{count} 页，共 {len(groups)} 份，各份页数为 {sizes}" + ("…" if len(groups) > 6 else "")
        else:
            every = self.every.value()
            parts = (count + every - 1) // every
            text = f"{count} 页，共 {parts} 份"
            if parts > 1 and count % every:
                text += f"，最后一份 {count % every} 页"
        self.summary.setText(text)
        return count > 0
