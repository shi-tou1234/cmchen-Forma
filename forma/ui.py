"""Forma desktop shell and serial task queue."""

from html import escape
from itertools import islice
import json
import stat
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QRect, QSettings, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QPainter, QPixmap, QShortcut, QStaticText
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QBoxLayout,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from . import __version__, batch
from .core import (
    COMBINED,
    COM_APPS,
    DATA,
    ENGINES,
    IMAGE,
    IMAGE_SUFFIXES,
    LOSSY,
    MAX_PACK_FILES,
    MAX_PAGES,
    MAX_WORKSPACE_PAGES,
    PDF_EXPORTS,
    PDF_INPUTS,
    RASTER,
    TESS,
    WITH_EXIF,
    choices,
    destination,
    has_project_suffix,
    label,
    local,
    office,
    output_stem,
    registered,
    renderer,
    safe_name,
    size,
)
from .csvoptions import CSVOptions
from .editor import Editor
from .errors import OUTPUT_FOLDER, FormaError, error_text
from .slideoptions import SlideOptions
from .slidepreview import SlidePreview
from .motion import TAP, TRAVEL, Check, Counter, Indicator, Progress, Tween, color, transition
from .imports import partition, report_import
from .notice import NoticeDetails
from .pdfoptions import SplitOptions, bookmark_option, searchable_option
from .pdfview import PDFView
from .sheetoptions import SheetOptions
from .sheetpreview import SheetPreview
from .sources import source_checks, source_info, source_key
from .widgets import (
    Elided,
    Location,
    Panes,
    Worker,
    box,
    btn,
    combo,
    fold,
    icon,
    lbl,
    open_folder,
    panel,
    preview,
    preview_csv,
    preview_images,
    preview_text,
    probe,
    row,
    scroll,
    select_rows,
    spin,
    symbol,
    theme,
    warn,
)


class OrderActions(QWidget):
    """Keep keyboard focus and pointer feedback on real buttons as rows scroll."""

    def __init__(self, table):
        super().__init__(table.viewport())
        self.table = table
        self.index = -1
        self.up = btn("↑", lambda: table.reorder(self.index, -1), "order")
        self.down = btn("↓", lambda: table.reorder(self.index, 1), "order")
        layout = box(self, True, g=2)
        for button in (self.up, self.down):
            button.setFixedWidth(29)
            layout.addWidget(button)

    def bind(self, index):
        self.index = index
        name = self.table.item(index, 0).text()
        for button, title, arrow, available in (
            (self.up, "上移", "↑", index > 0),
            (self.down, "下移", "↓", index + 1 < self.table.rowCount()),
        ):
            button.setToolTip(title + " " + name)
            button.setAccessibleName(button.toolTip())
            button.setEnabled(available)
            button.setText(arrow if available else "")

    def recycle(self):
        if self.up.hasFocus() or self.down.hasFocus():
            self.table.setFocus()
        self.hide()
        for button in (self.up, self.down):
            button.setDown(False)
            button.hover = False
            button.level = 0.0
        self.index = -1


class FileCell(QStyledItemDelegate):
    """Draw the flat file rows without resolving a stylesheet for every cell."""

    def __init__(self, table):
        super().__init__(table)
        self.labels = {}

    def paint(self, painter, option, index):
        r = option.rect
        column = index.column()
        selected = option.state & QStyle.State_Selected
        if selected:
            painter.fillRect(r, color("soft"))
            if column == 0:
                painter.fillRect(r.x(), r.y(), 3, r.height(), color("accent"))
        elif option.state & QStyle.State_MouseOver:
            painter.fillRect(r, color("hover"))
        painter.fillRect(r.x(), r.bottom(), r.width(), 1, color("line"))
        if column == 3:
            return
        if column == 0:
            icon = index.data(Qt.DecorationRole)
            if icon:
                icon.paint(painter, r.x() + 11, r.center().y() - 10, 21, 21)
            r = r.adjusted(40, 0, -6, 0)
        else:
            r = r.adjusted(8, 0, -3, 0)
        key = index.data() or "", r.width(), option.font.key()
        label = self.labels.get(key)
        if label is None:
            if len(self.labels) >= 128:
                self.labels.pop(next(iter(self.labels)))
            label = QStaticText(option.fontMetrics.elidedText(key[0], Qt.ElideMiddle, r.width()))
            label.setTextFormat(Qt.PlainText)
            self.labels[key] = label
        painter.setPen(color("accent" if selected else "ink" if column == 0 else "sub"))
        painter.drawStaticText(r.left(), r.top() + (r.height() - option.fontMetrics.height()) // 2, label)


class OrderTable(QTableWidget):
    """Recycle visible action pairs instead of creating widgets while scrolling."""

    def __init__(self, *args):
        super().__init__(*args)
        # Opaque scrolling lets Qt copy existing rows and repaint only the
        # newly exposed strip. Always paint the background, including empty rows.
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent)
        self.setItemDelegate(FileCell(self))
        self.controls = {}
        self.pool = []
        self.reorder = None
        self.verticalScrollBar().valueChanged.connect(self.sync_controls)
        self.verticalScrollBar().rangeChanged.connect(self.sync_controls)
        self.horizontalScrollBar().valueChanged.connect(self.sync_controls)
        self.horizontalHeader().sectionResized.connect(self.sync_controls)
        self.horizontalHeader().geometriesChanged.connect(self.sync_controls)
        self.verticalHeader().sectionResized.connect(self.sync_controls)

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.fillRect(event.rect(), color("paper"))
        painter.end()
        super().paintEvent(event)

    def cellWidget(self, row, column):
        return self.controls.get(row) if column == 3 else super().cellWidget(row, column)

    def sync_controls(self, *_):
        if not self.reorder or self.signalsBlocked():
            return
        viewport = self.viewport()
        if hasattr(viewport, "_outgoing"):
            viewport._outgoing.clear()
        n = self.rowCount()
        first = max(0, self.rowAt(0))
        last = self.rowAt(viewport.height() - 1)
        if last < 0:
            last = min(n - 1, first + viewport.height() // self.verticalHeader().defaultSectionSize() + 1)
        wanted = set() if self.isColumnHidden(3) else set(range(max(0, first - 2), min(n, last + 3)))
        for i in self.controls.keys() - wanted:
            actions = self.controls.pop(i)
            actions.recycle()
            self.pool.append(actions)
        x, width = self.columnViewportPosition(3), self.columnWidth(3)
        for i in sorted(wanted):
            actions = self.controls.get(i)
            if actions is None:
                actions = self.pool.pop() if self.pool else OrderActions(self)
                self.controls[i] = actions
                actions.bind(i)
                previous = self.controls.get(i - 1)
                QWidget.setTabOrder(previous.down if previous else self, actions.up)
                QWidget.setTabOrder(actions.up, actions.down)
            actions.setGeometry(x, self.rowViewportPosition(i), width, self.rowHeight(i))
            actions.show()

    def update_control(self, i):
        if i in self.controls:
            self.controls[i].bind(i)


def table(headers, stretch, cls=QTableWidget):
    w = cls(0, len(headers))
    w.setHorizontalHeaderLabels(headers)
    w.setSelectionBehavior(QAbstractItemView.SelectRows)
    w.setSelectionMode(QAbstractItemView.ExtendedSelection)
    w.setEditTriggers(QAbstractItemView.NoEditTriggers)
    w.setShowGrid(False)
    w.setAlternatingRowColors(False)
    w.verticalHeader().hide()
    w.verticalHeader().setDefaultSectionSize(48)
    for i, width in enumerate(stretch):
        if width:
            w.setColumnWidth(i, width)
        else:
            w.horizontalHeader().setSectionResizeMode(i, QHeaderView.Stretch)
    w.horizontalHeader().setMinimumSectionSize(78)
    w.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    w.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return w


def fill(w, index, values, tips=None):
    if index == w.rowCount():
        w.insertRow(index)
    for col, value in enumerate(values):
        item = w.item(index, col)
        if item is None:
            item = QTableWidgetItem(value)
            w.setItem(index, col, item)
        else:
            item.setText(value)
        item.setToolTip(tips[col] if tips else value)


class Cover(QLabel):
    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.original = QPixmap()
        self.setMinimumHeight(90)

    def show_picture(self, data):
        self.original = QPixmap()
        if data:
            self.original.loadFromData(data)
        self.fit()

    def fit(self):
        if not self.original.isNull():
            self.setPixmap(
                self.original.scaled(
                    self.size().boundedTo(self.original.size()), Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


def multipage_tiff(item):
    return item["kind"] == "tiff" and item.get("animated", False)


def minimum_pages(items):
    # Locked PDFs contribute at least one page until the worker checks the real count.
    return sum(item.get("count") or 1 for item in items)


class Convert(QWidget):
    def __init__(self, host, docs=False):
        super().__init__()
        self.host = host
        self.docs = docs
        self.mode = "doc" if docs else "convert"
        self.items = []
        self.outputs = []
        self.menu_signature = None
        self.display_target = None
        self.last_edit = None
        self.intent = None
        self.awaiting_merge = False
        self.whole_target = None
        self.title = lbl("转换文档" if docs else "文件转换", "title")
        self.add = btn("添加文件", self.add_files, pic="plus")
        self.summary = Counter()
        self.restore = btn("撤销移除", self.restore_files, "link", "undo")
        self.restore.hide()
        layout = box(self, g=14)
        self.header = row(self.title, None, self.restore, self.summary, self.add)
        layout.addWidget(self.header)
        self.empty = host.drop(
            "拖入要转换的文档" if docs else "把文件拖到这里",
            "支持 PDF、Word、Excel、演示文稿和文本文件" if docs else "支持图片、PDF 和办公文档，可批量添加",
            self.mode,
        )
        layout.addWidget(self.empty, 5)
        self.quick = QWidget()
        q = box(self.quick, g=12)
        q.addWidget(lbl("常用操作", "h2"))
        cards = QWidget()
        self.cards = cards
        self.marks = []
        self.subtitles = []
        grid = box(cards, True, g=12)
        actions = (
            [
                ("转成 PDF", "保留文档排版", "pdf", "pdf"),
                ("转成 Word", "支持 PDF 和扫描件", "doc", "docx"),
                ("提取文字", "保存为纯文本", "convert", "txt"),
            ]
            if docs
            else [
                ("压缩图片", "减小文件大小", "image", "compress"),
                ("合并 PDF", "按顺序合成一份", "pdf", "merge"),
                ("文档转 PDF", "支持 Word、表格、演示", "doc", "pdf"),
            ]
        )
        for i, (name, sub, key, action) in enumerate(actions):
            c, inside = panel(16, h=True, g=12, kind="quick")
            fg, bg = [("#147762", "#dbf3e8"), ("#be593c", "#ffebe1"), ("#476cae", "#e5edff")][i]
            self.marks.append(symbol(key, fg, bg, 42))
            inside.addWidget(self.marks[-1])
            details = QWidget()
            d = box(details, g=6)
            d.addStretch()
            d.addWidget(lbl(name, "h2"))
            self.subtitles.append(lbl(sub, "muted", True))
            d.addWidget(self.subtitles[-1])
            d.addStretch()
            inside.addWidget(details, 1)
            arrow = lbl("")
            arrow.setPixmap(icon("chevron", "#8c9fa5").pixmap(16, 16))
            inside.addWidget(arrow)
            c.setMinimumHeight(92)
            c.setCursor(Qt.PointingHandCursor)
            for child in c.findChildren(QWidget):
                child.setAttribute(Qt.WA_TransparentForMouseEvents)
            c.setFocusPolicy(Qt.StrongFocus)
            c.setAccessibleName(name)
            c.activate = lambda a=action: self.quick_open(a)
            grid.addWidget(c, 1)
        q.addWidget(cards)
        layout.addWidget(self.quick)
        self.work = Panes(["文件", "格式与保存"], 650, gap=17)
        mid = QWidget()
        left = box(mid, g=12)
        self.table = table(["文件", "内容", "大小", "顺序"], [0, 96, 78, 76], OrderTable)
        self.table.reorder = self.move
        self.table.verticalHeader().setDefaultSectionSize(57)
        self.table.itemDoubleClicked.connect(lambda item: self.inspect(item.row()))
        self.table.itemSelectionChanged.connect(self.scope_changed)
        self.table.setIconSize(QSize(21, 21))
        self.scope = lbl("", "h2")
        self.allbtn = btn("处理全部", self.table.clearSelection, "link")
        self.clearbtn = btn("清空列表", self.clear, "quiet")
        left.addWidget(row(self.scope, None, self.allbtn, self.clearbtn))
        left.addWidget(self.table, 1)
        self.card, single = panel(19, g=11)
        self.cover = Cover()
        self.file_title = Elided()
        self.file_title.setObjectName("h2")
        self.file_desc = lbl("", "muted")
        self.cover.setCursor(Qt.PointingHandCursor)
        self.cover.mouseReleaseEvent = lambda e: self.inspect(0)
        single.addWidget(self.cover, 1)
        self.sample = SheetPreview()
        single.addWidget(self.sample, 1)
        self.slide_preview = SlidePreview()
        single.addWidget(self.slide_preview, 1)
        single.addWidget(self.file_title)
        single.addWidget(self.file_desc)
        left.addWidget(self.card, 1)
        self.inspectbtn = btn("预览", self.inspect)
        self.sample_btn = btn("查看数据", None)
        self.sample_btn.setCheckable(True)
        self.sample_btn.toggled.connect(self.update_sample)
        self.sample_btn.hide()
        self.sample_routes = {}
        self.active_sample = None
        self.removebtn = btn("移出列表", self.remove, "quiet")
        left.addWidget(row(self.inspectbtn, self.sample_btn, None, self.removebtn))
        self.hint = lbl("", "alert", True)
        self.work.add(mid)
        side, r = panel(15, g=10)
        content = QWidget()
        props = box(content, g=10)
        props.addWidget(lbl("输出格式", "h2"))
        self.target = combo([])
        self.target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target.currentIndexChanged.connect(self.change)
        self.target.activated.connect(self.choose_target)
        props.addWidget(self.target)
        self.msg = lbl("", "muted", True)
        props.addWidget(self.msg)
        self.password = QLineEdit()
        self.password_scope = frozenset()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("输入这份 PDF 的打开密码")
        self.password.setClearButtonEnabled(True)
        props.addWidget(self.password)
        self.slides = SlideOptions()
        self.slides.changed.connect(self.review_options)
        self.slides.changed.connect(self.update_sample)
        self.bind_sample(
            "pptx", ("txt", "md"), "提取内容", self.slide_preview,
            lambda item: self.slide_preview.select(item, self.target.currentData(), self.slides.options()),
            "按原稿页码逐页核对文字。预览不会改变导出范围。",
        )
        props.addWidget(self.slides)
        self.split = SplitOptions(allow_manual=False)
        self.split.changed.connect(self.review_options)
        props.addWidget(self.split)
        self.ocr = combo(["自动识别扫描页中的文字", "只读取能选中的文字", "重新识别每一页"])
        props.addWidget(self.ocr)
        self.sheets = SheetOptions()
        self.sheets.changed.connect(self.review_options)
        self.sheets.changed.connect(self.update_sample)
        self.bind_sample(
            "xlsx", ("csv",), "数据", self.sample,
            lambda item: self.sample.select(item, self.sheets.picker.currentData() or 1),
            "只读预览，公式取缓存值。没有缓存时留空。",
        )
        props.addWidget(self.sheets)
        self.csv_input = CSVOptions()
        self.csv_input.changed.connect(self.review_options)
        self.csv_input.separator.currentIndexChanged.connect(self.update_sample)
        self.bind_sample(
            "csv", ("xlsx", "xls", "ods", "pdf"), "分列", self.sample,
            lambda item: self.sample.select(item, self.csv_input.separator.currentData()),
            "分列预览只显示 CSV 原文，数字和日期识别结果请核对成品。",
        )
        props.addWidget(self.csv_input)
        self.direction = combo(["上下拼接", "左右拼接"])
        props.addWidget(self.direction)
        self.duration = spin(300, 60000, " 毫秒", 20)
        self.frame = row("每张停留", self.duration)
        props.addWidget(self.frame)
        self.kb = spin(0, 999999, " KB")
        self.kb.setSpecialValueText("自动")
        self.limit = row("目标大小（KB）", self.kb)
        props.addWidget(self.limit)
        self.compare_btn = btn("压缩对比", lambda: batch.compare(self), "link")
        props.addWidget(self.compare_btn)
        self.compress = Check("减小 PDF 大小")
        self.compress.toggled.connect(self.change)
        props.addWidget(self.compress)
        self.searchable = searchable_option()
        self.searchable.toggled.connect(self.review_options)
        props.addWidget(self.searchable)
        self.bookmarks = bookmark_option()
        self.bookmarks.toggled.connect(self.review_options)
        props.addWidget(self.bookmarks)
        props.addSpacing(3)
        props.addWidget(lbl("保存到", "h2"))
        self.folder = Location(host)
        props.addWidget(row(self.folder, btn("更改", lambda: host.browse(self.folder), "link")))
        self.name = QLineEdit()
        self.name.setClearButtonEnabled(True)
        props.addWidget(self.name)
        self.rename_btn = btn("批量重命名副本…", lambda: batch.rename(self), "link")
        props.addWidget(self.rename_btn)
        more = QWidget()
        a = box(more)
        self.width = spin()
        self.height = spin()
        for dim in (self.width, self.height):
            dim.setFixedWidth(90)
        for w in [self.width, self.height]:
            w.setSpecialValueText("自动")
        self.dims = row("宽", self.width, "高", self.height)
        a.addWidget(self.dims)
        self.keep = Check("保持原图比例")
        self.keep.setChecked(True)
        a.addWidget(self.keep)
        self.quality = spin(88, 100, " %", 1)
        self.qual = row("画质", self.quality)
        a.addWidget(self.qual)
        self.dpi = spin(144, 600, " dpi", 36)
        self.res = row("清晰度", self.dpi)
        a.addWidget(self.res)
        self.strip = Check("移除拍摄时间、位置等信息")
        self.strip.setChecked(True)
        self.cut = Check("去掉与左上角相同的底色")
        a.addWidget(self.strip)
        a.addWidget(self.cut)
        self.more = more
        self.toggle = fold(props, "更多选项", more)
        self.reset = btn("恢复默认", self.defaults, "link")
        a.addWidget(self.reset)
        props.addStretch()
        self.options = scroll(content)
        r.addWidget(self.options, 1)
        r.addWidget(self.hint)
        self.review = lbl("", "muted", True)
        r.addWidget(self.review)
        self.start = btn("保存", self.submit, "primary")
        r.addWidget(self.start)
        self.work.add(side, 300)
        layout.addWidget(self.work, 1)
        for w in (self.width, self.height, self.quality, self.dpi, self.kb):
            w.valueChanged.connect(self.review_options)
        for w in (self.cut, self.strip, self.keep):
            w.toggled.connect(self.review_options)
        self.work.hide()
        self.add.hide()
        self.undo_key = QShortcut(QKeySequence("Ctrl+Z"), self)
        self.undo_key.setContext(Qt.WidgetWithChildrenShortcut)
        self.undo_key.activated.connect(self.restore_files)
        self.save_key = QShortcut(QKeySequence("Ctrl+S"), self)
        self.save_key.setContext(Qt.WidgetWithChildrenShortcut)
        self.save_key.activated.connect(self.start.click)

    def resizeEvent(self, event):
        small = event.size().width() < 620
        self.summary.setVisible(not small)
        compact = small and event.size().height() < 570
        self.empty.art.setVisible(not compact or event.size().height() >= 500)
        if self.empty.art.property("small") != compact:
            self.empty.art.setProperty("small", compact)
            self.empty.art.setPixmap(
                self.empty.art.original.scaledToHeight(128 if compact else 256, Qt.SmoothTransformation)
            )

        self.quick.layout().setSpacing(7 if small else 12)
        self.cards.layout().setSpacing(7 if small else 12)
        self.table.setColumnHidden(2, event.size().width() < 480 or 650 <= event.size().width() < 730)
        self.table.sync_controls()
        self.cards.layout().setDirection(QBoxLayout.TopToBottom if small else QBoxLayout.LeftToRight)
        for i, sub in enumerate(self.subtitles):
            sub.setVisible(not small)
            card = self.cards.layout().itemAt(i).widget()
            self.marks[i].setFixedSize(34 if small else 42, 34 if small else 42)
            card.setFixedHeight(50 if small else 90)
            inset = 6 if small else 15
            card.layout().setContentsMargins(12 if small else 16, inset, 12, inset)
        super().resizeEvent(event)

    def defaults(self):
        self.slides.set_scope([], None)
        self.password.clear()
        self.name.clear()
        self.width.setValue(0)
        self.height.setValue(0)
        self.quality.setValue(88)
        self.kb.setValue(0)
        self.duration.setValue(300)
        self.keep.setChecked(True)
        self.cut.setChecked(False)
        self.strip.setChecked(True)
        self.compress.setChecked(False)
        self.searchable.setChecked(False)
        self.bookmarks.setChecked(False)
        self.split.reset()
        self.dpi.setValue(144)
        self.ocr.setCurrentIndex(0)
        self.direction.setCurrentIndex(0)
        self.toggle.setChecked(False)
        self.review_options()

    def quick_open(self, action):
        paths = self.host.files("office" if action == "pdf" else action)
        if paths:
            self.host.read_files(self, paths, action)

    def add_files(self):
        if not self.awaiting_merge:
            return self.host.choose(self.mode)
        paths = self.host.files("merge")
        if paths:
            self.host.read_files(self, paths)

    def choose_target(self, *_):
        if self.awaiting_merge:
            self.awaiting_merge = False
            self.change()

    def open(self, paths):
        data = probe(self, paths, cover=True)
        if data:
            self.loaded(data)

    def loaded(self, data, action=None, allow_duplicates=False):
        valid = []
        errors = []
        for item in data["items"]:
            if "error" in item:
                errors.append(Path(item["path"]).name + " · " + item["error"])
            else:
                valid.append(item)
        if not valid:
            return report_import(self, errors)
        kinds = [it["kind"] for it in valid]
        if self.docs and any(k in IMAGE for k in kinds):

            def move_to_home():
                self.host.goto(0)
                self.host.home.loaded(data, action)

            text = (
                "含有图片，是否添加到「文件转换」的现有列表？"
                if self.host.home.items
                else "含有图片，可在「文件转换」中处理。"
            )
            self.host.message(text, "添加到文件转换", move_to_home, timeout=0)
            return
        if len(valid) == 1 and (cover := data.get("previews", {}).get("cover")):
            valid[0] = dict(valid[0], cover=cover)
        duplicates, changes = [], []
        if not allow_duplicates:
            valid, duplicates, changes = partition(self.items, valid)
            if not valid:
                return report_import(self, errors, duplicates, changes)
            kinds = [it["kind"] for it in valid]
        selected = self.indices() if self.items else []
        if not self.items:
            self.work.select(0)
            self.awaiting_merge = action == "merge" and len(valid) == 1 and kinds[0] in PDF_INPUTS
            self.intent = "pdf" if self.awaiting_merge else action
            self.whole_target = None
            self.defaults()
            self.folder.setText(self.host.default())
        elif self.awaiting_merge:
            self.intent = action = "merge"
            self.awaiting_merge = False
        self.items.extend(valid)
        self.last_edit = None
        self.refresh(selected)
        if action == "compress" and not all(k in IMAGE for k in kinds):
            self.host.message("压缩图片需要选择图片。已列出这些文件可用的格式。")
        elif action and action != "compress" and action not in self.outputs and not self.awaiting_merge:
            self.host.message("这些文件无法直接完成此操作，已列出可以保存的格式。")
        report_import(self, errors, duplicates, changes)

    def refresh(self, selected=()):
        if self.host.notice_owner is self:
            self.host.close_notice()
        n = len(self.items)
        if self.work.isHidden() == bool(n):
            transition(self, -6 if n else 6)
        elif n and self.card.isHidden() == (n == 1):
            transition(self.card.parentWidget(), -4)
        self.work.setVisible(n > 0)
        self.add.setVisible(n > 0)
        self.empty.setVisible(n == 0)
        self.quick.setVisible(n == 0)
        self.restore.setVisible(self.last_edit is not None)
        self.summary.setText(
            f"{n} 个文件  ·  " + size(sum(item["bytes"] for item in self.items)) if n else ""
        )
        self.card.setVisible(n == 1)
        self.table.setVisible(n > 1)
        self.table.blockSignals(True)
        self.table.itemDelegate().labels.clear()
        if hasattr(self.table.viewport(), "_outgoing"):
            self.table.viewport()._outgoing.clear()
        if n and n == self.table.rowCount():
            transition(self.card if n == 1 else self.table.viewport(), -4)
        self.table.setRowCount(n)
        sortable = n > 1 and all(it["kind"] in PDF_INPUTS for it in self.items)
        self.table.setColumnHidden(3, not sortable)
        icons = {}
        colors = {"image": "#259177", "pdf": "#cd7156", "doc": "#517aba"}
        aliases = {"jpeg": "jpg", "tif": "tiff", "heif": "heic", "htm": "html", "markdown": "md"}
        for i, item in enumerate(self.items):
            p = Path(item["path"])
            k = item["kind"]
            info = k.upper()
            if item.get("locked"):
                info = "有密码"
            elif k == "tiff" and item.get("count", 0) > MAX_PAGES:
                info = f"超过 {MAX_PAGES} 页"
            elif item.get("count"):
                info = f"{item['count']} 页"
            elif item.get("worksheets"):
                info = f"{len(item['worksheets'])} 张可见工作表"
            elif item.get("dims"):
                info = " × ".join(map(str, item["dims"]))
            suffix = p.suffix[1:].lower()
            expected = aliases.get(suffix, suffix)
            if expected != k and k != "raw":
                info = "实际为 " + k.upper()
            summary = f"{len(item['worksheets'])} 张表" if item.get("worksheets") and expected == k else info
            tip = info if summary != info else k.upper()
            length = size(item["bytes"])
            fill(self.table, i, [p.name, summary, length], [str(p), tip, length])
            key = "image" if k in IMAGE else "pdf" if k == "pdf" else "doc"
            if key not in icons:
                icons[key] = icon(key, colors[key])
            self.table.item(i, 0).setIcon(icons[key])
            if n == 1:
                self.file_title.setText(p.name)
                self.file_title.setToolTip(p.name)
                self.file_desc.setText("   ·   ".join(dict.fromkeys([k.upper(), info, length])))
                self.cover.show_picture(item.get("cover"))
                if self.cover.original.isNull():
                    cover = "lock" if item.get("locked") else key
                    self.cover.setPixmap(icon(cover, colors[key], 74).pixmap(74, 74))
        select_rows(self.table, selected)
        self.table.blockSignals(False)
        self.table.sync_controls()
        for idx in self.table.controls:
            self.table.update_control(idx)
        if not n:
            self.slides.set_scope([], None)
            self.password_scope = frozenset()
            self.password.clear()
            self.sample_btn.setChecked(False)
            self.sample_btn.hide()
            self.sheets.set_items([])
            self.csv_input.set_scope([], None)
            self.target.clear()
            self.menu_signature = None
            return
        self.scope_changed()

    def indices(self):
        return sorted(idx.row() for idx in self.table.selectionModel().selectedRows())

    def current_items(self):
        return [self.items[i] for i in self.indices()] or self.items

    def scope_changed(self):
        if not self.items:
            return
        active = self.current_items()
        kinds = [i["kind"] for i in active]
        previous = self.target.currentData()
        outputs = choices(kinds, self.host.engine)
        self.target.blockSignals(True)
        # Labels depend on the input types and whether the scope is a batch.
        signature = (frozenset(kinds), len(kinds) > 1, tuple(outputs))
        if signature != self.menu_signature:
            self.menu_signature = signature
            self.target.clear()
            for t in outputs:
                self.target.addItem(destination(t, kinds), t)
        self.outputs = outputs
        default = self.intent or (self.whole_target if len(active) == len(self.items) else None) or previous
        if self.intent == "compress" and all(k in IMAGE for k in kinds):
            default = "webp" if any(i.get("alpha") for i in active) else "jpg"
            if any(i.get("animated") and i["kind"] != "tiff" for i in active):
                default = "gif"
            self.quality.setValue(78)
        elif default not in self.outputs:
            if len(kinds) == 1 and kinds[0] == "png" and not active[0].get("alpha"):
                default = "jpg"
            elif len(kinds) == 1 and kinds[0] == "gif":
                default = "gif"
            elif len(active) == 1 and multipage_tiff(active[0]):
                default = "pdf"
            elif kinds == ["pdf"]:
                default = "docx"
        if self.outputs:
            self.target.setCurrentIndex(self.outputs.index(default) if default in self.outputs else 0)
        self.intent = None
        self.target.blockSignals(False)
        self.change(active=active)

    def change(self, *args, active=None):
        if not self.items:
            return
        if active is None:
            active = self.current_items()
        total = len(self.items)
        n = len(active)
        subset = n < total
        t = self.target.currentData()
        self.slides.set_scope(active, t)
        if self.awaiting_merge and t != "pdf":
            self.awaiting_merge = False
        self.add.setText("继续添加" if self.awaiting_merge else "添加文件")
        if not subset:
            self.whole_target = t
        kinds = {i["kind"] for i in active}
        imgs = kinds <= set(IMAGE)
        self.csv_input.set_scope(active, t)
        pdf = kinds == {"pdf"}
        group = t in COMBINED
        pdfout = kinds <= PDF_INPUTS and t in PDF_EXPORTS
        if self.display_target != t:
            transition(self.options.viewport(), -4)
            self.display_target = t
        self.scope.setText(f"已选 {n} 个文件" if subset else "待处理文件")
        self.allbtn.setVisible(subset)
        self.removebtn.setVisible(subset)
        self.clearbtn.setVisible(not subset)
        self.clearbtn.setText("移出文件" if total == 1 else "清空列表")
        has_scan = any(map(multipage_tiff, active))
        arrange = kinds <= PDF_INPUTS and ("pdf" in kinds or t == "merge" or (has_scan and t == "pdf"))
        page_count = minimum_pages(active) if arrange else 0
        self.inspectbtn.setVisible(arrange or n == 1)
        self.inspectbtn.setEnabled(page_count <= MAX_WORKSPACE_PAGES)
        self.password.setPlaceholderText("输入打开密码" if n == 1 else "输入这些 PDF 共用的密码")
        inspect = "编辑第一页" if has_scan else "编辑图片" if imgs else "预览文档"
        self.inspectbtn.setText("整理 PDF 页面" if arrange else inspect)
        self.name.setPlaceholderText("文件名，可留空" if group or n == 1 else "统一命名，可留空")
        # Reordering the same PDFs is safe. A different document or version
        # must not receive the last password, including after undo.
        protected = frozenset(source_key(i) for i in active if i.get("locked"))
        if protected != self.password_scope:
            self.password.clear()
            self.password_scope = protected
        locked = bool(protected)
        self.password.setVisible(locked)
        self.split.setVisible(t == "split")
        self.ocr.setVisible(pdf and t in ("txt", "md", "docx"))
        sheet_data = t == "csv" and kinds == {"xlsx"}
        self.sample_btn.setVisible(self.sample_route() is not None)
        if self.sample_btn.isHidden():
            self.sample_btn.setChecked(False)
        self.sheets.set_items(active if sheet_data else [])
        if not self.sample_btn.isHidden():
            self.update_sample()
        self.frame.setVisible(t == "animate")
        self.direction.setVisible(t == "join")
        self.dims.setVisible(imgs)
        self.keep.setVisible(imgs)
        lossy = t in LOSSY
        self.compress.setVisible(pdfout)
        self.searchable.setVisible(pdfout)
        self.bookmarks.setVisible(pdfout and (locked or any(i.get("has_bookmarks") for i in active)))
        self.qual.setVisible(lossy or (pdfout and self.compress.isChecked()))
        self.res.setVisible(
            (pdfout and (not pdf or self.compress.isChecked())) or (not imgs and t in RASTER)
        )
        self.strip.setVisible(imgs and t in WITH_EXIF)
        self.cut.setVisible(imgs and t in ("png", "webp", "avif", "tiff", "ico", "gif", "join"))
        self.limit.setVisible(imgs and lossy)
        self.compare_btn.setVisible(imgs and lossy)
        self.compare_btn.setText("压缩对比" if n == 1 else "压缩对比 · 第一张")
        self.rename_btn.setVisible(n > 1)
        has = any(not w.isHidden() for w in (self.dims, self.qual, self.res, self.strip))
        self.toggle.setVisible(has)
        self.more.setVisible(has and self.toggle.isChecked())
        if self.awaiting_merge:
            msg = "请再添加至少一份 PDF 或图片。点右上角添加，或直接拖进来。"
        elif not t:
            msg = "请先选择同类文件，或到设置查看哪些功能可用。"
        elif group:
            result = {"join": "一张长图（PNG）", "animate": "一张动图（GIF）", "merge": "一份 PDF"}[t]
            msg = f"按列表顺序合成{result}。用 ↑ ↓ 调整顺序。"
        elif t == "images":
            msg = "只提取文档里的图片。要保存整页，请选「每页转成 PNG 图片」。"
        elif t == "split":
            msg = "每份自动编号。指定在哪几页后拆分，请到「整理 PDF」。"
            if page_count <= MAX_WORKSPACE_PAGES and any(it.get("has_bookmarks") for it in active):
                msg = "每份自动编号。要按一级书签或指定页拆分，请点「整理 PDF 页面」。"
        elif t == "frames" and kinds == {"tiff"}:
            msg = f"将按顺序保存 {minimum_pages(active)} 张 PNG 图片，自动编号。"
        elif t == "frames" or (not imgs and t in RASTER):
            msg = "自动按顺序编号，分别保存。"
        elif t == "docx" and pdf:
            msg = "文字可以编辑，复杂排版可能变化。"
        elif t == "csv" and pdf:
            msg = "适合有边框的表格，暂不支持扫描件。"
        elif sheet_data:
            msg = "隐藏行列仍会导出" if self.sheets.isHidden() else ""
        elif t == "csv":
            msg = "仅导出首张表"
        elif n > 1:
            msg = f"分别保存 {n} 个文件。"
        else:
            msg = ""
        if t in ("pdf", "png", "jpg") and kinds <= set(COM_APPS["ms"]):
            engine = self.host.engine
            has_lo = engine in ("auto", "lo") and bool(office())
            engines = {ENGINES[key] for k in kinds if (key := renderer(k, engine, has_lo=has_lo))}
            msg = "  ·  ".join(filter(None, (msg, " / ".join(sorted(engines)))))
        over_merge = t == "merge" and page_count > MAX_PAGES
        over_file = (pdfout or t == "frames") and any((i.get("count") or 0) > MAX_PAGES for i in active)
        self.start.setEnabled(bool(t) and not (over_merge or over_file))
        if over_merge:
            msg = f"合并后超过 {MAX_PAGES} 页，请减少所选文件或分别保存。"
        elif over_file:
            msg = f"单份文件最多处理 {MAX_PAGES} 页，请先拆小或移出超限文件。"
        else:
            if pdfout and has_scan:
                msg += "多页 TIFF 将保留全部页面。"
            if page_count > MAX_WORKSPACE_PAGES:
                msg += f"整理 PDF 最多 {MAX_WORKSPACE_PAGES} 页，请用转换页直接保存。"
        self.msg.setText(msg)
        self.msg.setVisible(bool(msg))
        warnings = []
        if locked:
            warnings.append(
                "保留原密码。需要去掉密码，可在整理页面时选择。" if t in PDF_EXPORTS else "转换后的文件不再需要密码。"
            )
        if imgs and t in ("jpg", "bmp") and any(i.get("alpha") for i in active):
            warnings.append("透明区域会变白，选 PNG 可保留透明背景。")
        if not pdfout and t != "frames" and has_scan:
            alternative = (
                f"要保留每一页，请选「{destination('frames', kinds)}」。"
                if "frames" in self.outputs else "请单独选择 TIFF 逐页导出。"
            )
            warnings.append("多页 TIFF 只取第一页。" + alternative)
        animations = {i["kind"] for i in active if i.get("animated") and i["kind"] != "tiff"}
        if animations and not (animations == {"gif"} and t in ("frames", "gif")):
            warnings.append("多帧图片只会保留第一帧。")
        self.hint.setText(" ".join(warnings))
        self.hint.setVisible(bool(warnings))
        action = {"merge": "合并", "join": "拼接", "animate": "制作动图"}.get(t, "保存")
        scope = "选中" if subset else "全部"
        if self.awaiting_merge:
            self.start.setText("继续添加文件")
        else:
            self.start.setText(f"{action}（{scope} {n} 个文件）" if total > 1 else "保存副本")
        self.review_options()

    def review_options(self, *_):
        if not self.items:
            return
        if self.target.currentData() == "split":
            self.start.setEnabled(self.split.review_batch(self.current_items()))
        hints = []
        if not self.sheets.isHidden():
            hints.append(self.sheets.review())
        if self.csv_input.scope:
            hints.append(self.csv_input.review())
        if not self.searchable.isHidden() and self.searchable.isChecked():
            hints.append("识别中英文，跳过已有文字的页")
        if not self.bookmarks.isHidden() and self.bookmarks.isChecked():
            hints.append("保留书签")
        if not self.limit.isHidden() and self.kb.value():
            hints.append(f"每张 ≤ {self.kb.value()} KB")
        if not self.dims.isHidden() and (self.width.value() or self.height.value()):
            hints.append(f"{self.width.value() or '自动'} × {self.height.value() or '自动'}")
        if not self.cut.isHidden() and self.cut.isChecked():
            hints.append("去背景")
        if summary := self.slides.summary():
            hints.append(summary)
        if not self.qual.isHidden() and self.quality.value() != 88:
            hints.append(f"画质 {self.quality.value()}%")
        if not self.strip.isHidden() and not self.strip.isChecked():
            hints.append("保留拍摄信息")
        if not self.res.isHidden() and self.dpi.value() != 144:
            hints.append(f"{self.dpi.value()} dpi")
        self.review.setText("  ·  ".join(hints) if hints else "保留原文件，重名自动编号")

    def checkpoint(self, operation):
        selected = self.indices()
        self.last_edit = self.items.copy(), selected, self.whole_target, self.target.currentData()
        self.restore.setText("撤销" + operation)
        return selected

    def clear(self):
        self.checkpoint("移除")
        self.items.clear()
        self.refresh()

    def restore_files(self):
        if self.last_edit is not None:
            self.items, selected, self.whole_target, self.intent = self.last_edit
            self.last_edit = None
            self.refresh(selected)
            if selected and self.table.isVisible():
                self.table.scrollToItem(self.table.item(selected[0], 0))

    def remove(self):
        for i in reversed(self.checkpoint("移除")):
            self.items.pop(i)
        self.refresh()

    def move(self, i, d):
        dest = i + d
        if 0 <= dest < len(self.items):
            selected = self.checkpoint("排序")
            table = self.table
            rect = QRect(0, table.rowViewportPosition(i), table.columnViewportPosition(3), table.rowHeight(i))
            layer = transition(table.viewport(), d * rect.height(), rect, TRAVEL)
            if layer:
                layer.cache_region()
            self.items.insert(dest, self.items.pop(i))
            self.restore.show()
            table.blockSignals(True)
            for col in range(3):
                first = table.takeItem(i, col)
                table.setItem(i, col, table.takeItem(dest, col))
                table.setItem(dest, col, first)
            for idx in (i, dest):
                table.update_control(idx)
            if (i in selected) != (dest in selected):
                select_rows(table, set(selected) ^ {i, dest})
            table.blockSignals(False)
            table.scrollToItem(table.item(dest, 0))

    def bind_sample(self, kind, formats, name, widget, select, tip):
        for target in formats:
            self.sample_routes[kind, target] = (name, widget, select, tip)

    def sample_route(self):
        if len(self.items) == 1:
            return self.sample_routes.get((self.items[0]["kind"], self.target.currentData()))

    def update_sample(self, *_):
        name, widget, select, tip = self.sample_route() or ("数据", None, None, "")
        self.sample_btn.setToolTip(tip)
        show = self.sample_btn.isChecked() and widget is not None
        self.sample_btn.setText(("收起" if show else "查看") + name)
        self.cover.setVisible(not show)
        self.file_desc.setVisible(not show)
        margin = 12 if show else 19
        self.card.layout().setContentsMargins(margin, margin, margin, margin)
        if self.active_sample and (not show or self.active_sample is not widget):
            self.active_sample.reset()
        self.active_sample = widget if show else None
        if show:
            select(self.items[0])

    def inspect(self, index=None):
        active = [self.items[index]] if index is not None else self.current_items()
        if not active:
            return
        item = active[0]
        scan_pdf = multipage_tiff(item) and self.target.currentData() in ("pdf", "merge")
        if len(active) == 1 and item["kind"] in IMAGE and not scan_pdf:
            self.host.import_paths([item["path"]], "image", checks=source_checks(active))
        elif all(it["kind"] in PDF_INPUTS for it in active):
            if minimum_pages(active) > MAX_WORKSPACE_PAGES:
                return self.host.message(f"整理 PDF 最多 {MAX_WORKSPACE_PAGES} 页，请减少所选文件或直接转换。")
            self.host.import_paths(
                [it["path"] for it in active], "pdf", True, self.password.text(), checks=source_checks(active)
            )
        else:
            preview(self, item["path"], source=item)

    def submit(self):
        t = self.target.currentData()
        if not t:
            return
        if self.awaiting_merge:
            return self.add.click()
        if not self.password.isHidden() and not self.password.text():
            self.work.select(1)
            self.password.setFocus()
            self.password.setPlaceholderText("请先输入打开密码")
            return
        opts = self.options_for_save()
        if t == "split":
            opts.update(self.split.options())
        if t == "csv":
            opts.update(self.sheets.options())
        self.submit_items(t, opts)

    def options_for_save(self):
        return dict(
            width=self.width.value() if not self.dims.isHidden() else 0,
            height=self.height.value() if not self.dims.isHidden() else 0,
            quality=self.quality.value() if not self.qual.isHidden() else 88,
            dpi=self.dpi.value() if not self.res.isHidden() else 144,
            kb=self.kb.value() if not self.limit.isHidden() else 0,
            strip=self.strip.isChecked() or self.strip.isHidden(),
            keep=self.keep.isChecked(),
            duration=self.duration.value(),
            vertical=self.direction.currentIndex() == 0,
            cut=self.cut.isChecked() and not self.cut.isHidden(),
            compress=self.compress.isChecked() and not self.compress.isHidden(),
            searchable=self.searchable.isChecked() and not self.searchable.isHidden(),
            bookmarks=self.bookmarks.isChecked() and not self.bookmarks.isHidden(),
            ocr=[1, 0, 2][self.ocr.currentIndex()] if not self.ocr.isHidden() else 0,
            pw=self.password.text() if not self.password.isHidden() else "",
        )

    def submit_items(self, t, opts):
        active = self.current_items()
        groups = [active] if t in COMBINED else ([item] for item in active)
        stem = output_stem(self.name.text(), t)
        folder = self.folder.text()
        numbered = stem and t not in COMBINED and len(active) > 1
        jobs = []
        for idx, group in enumerate(groups, 1):
            item = group[0]
            name = f"{stem}-{idx:03}" if numbered else stem
            if not name:
                name = Path(item["path"]).stem + ("-合成" if len(group) > 1 else "")
            params = opts.copy()
            locked = any(x.get("locked") for x in group)
            if not locked and not any(x.get("has_bookmarks") for x in group):
                params["bookmarks"] = False
            if item["kind"] in COM_APPS["ms"] and t in ("pdf", "png", "jpg"):
                params["engine"] = self.host.engine
            if item["kind"] == "csv":
                params.update(self.csv_input.options())
            if not locked:
                params["pw"] = ""
            if t in PDF_EXPORTS and params["pw"]:
                params["newpw"] = params["pw"]
            if item["kind"] == "pptx" and t in ("txt", "md"):
                params.update(self.slides.options())
            jobs.append(self.host.job(group, t, params, name, folder))
        self.host.enqueue(jobs)


class Tasks(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.rows = []
        self.running = None
        self.worker = None
        layout = box(self, g=14)
        self.summary = Counter()
        self.clearbtn = btn("清除记录", self.clear, "quiet")
        self.undo_btn = btn("恢复记录", self.restore_history, "link", "undo")
        self.undo_key = QShortcut(QKeySequence("Ctrl+Z"), self)
        self.undo_key.setContext(Qt.WidgetWithChildrenShortcut)
        self.undo_key.activated.connect(self.restore_history)
        layout.addWidget(row(lbl("处理记录", "title"), None, self.summary, self.undo_btn, self.clearbtn))
        self.empty, info = panel(14, g=10)
        info.addStretch()
        info.addWidget(symbol("tasks", size=54), 0, Qt.AlignHCenter)
        info.addWidget(lbl("还没有处理记录", "big"), 0, Qt.AlignHCenter)
        info.addWidget(lbl("保存后可在这里预览文件、打开文件夹或打包。", "muted", True), 0, Qt.AlignHCenter)
        info.addSpacing(8)
        info.addWidget(btn("选择文件", lambda: host.choose("convert"), "primary"), 0, Qt.AlignHCenter)
        info.addStretch()
        layout.addWidget(self.empty, 1)
        self.table = table(["文件", "进度", "处理前 → 处理后", "说明"], [0, 112, 174, 0])
        self.table.itemDoubleClicked.connect(lambda _: self.show_result())
        self.icons = {
            state: icon(key, ink)
            for state, key, ink in [
                ("已完成", "done", "#259177"),
                ("失败", "error", "#d47446"),
                ("转换中", "convert", "#4b92ce"),
                ("已取消", "cancel", "#839393"),
                ("等待中", "clock", "#839393"),
            ]
        }
        self.table.itemSelectionChanged.connect(self.selection)
        layout.addWidget(self.table, 1)
        self.progress = Progress()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(7)
        self.progress.valueChanged.connect(lambda _: self.host.queue_status())
        self.progress.hide()
        layout.addWidget(self.progress)
        self.detail = lbl("还没有任务。转换完成后可双击预览或选择多项打包。", "muted", True)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.detail.setMaximumHeight(80)
        self.detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.detail)
        self.cancelbtn = btn("取消", self.cancel)
        self.retrybtn = btn("重试", self.retry)
        self.previewbtn = btn("预览", self.show_result)
        self.folderbtn = btn("打开文件夹", self.folder)
        self.zipbtn = btn("打包为 ZIP", self.pack, "primary")
        self.actions = row(
            self.cancelbtn, self.retrybtn, None, self.previewbtn, self.folderbtn, self.zipbtn, g=5
        )
        layout.addWidget(self.actions)
        self.undo_rows = []
        self.selection()
        try:
            history = json.loads(host.settings.value("history", "[]"))
        except (ValueError, TypeError):
            history = []
        for r in history:
            self.add(r, sync=False)
        if history:
            self.sync_summary()

    def resizeEvent(self, event):
        width = event.size().width()
        self.table.setColumnHidden(3, width < 580)
        self.table.setColumnHidden(2, width < 450)
        self.folderbtn.setText("文件夹" if width < 500 else "打开文件夹")
        self.selection()
        super().resizeEvent(event)

    def persist(self):
        if self.host.settings.value("remember", True, type=bool):
            completed = (r for r in reversed(self.rows) if r["state"] == "已完成")
            records = [
                {k: r[k] for k in ("title", "state", "before", "after", "note", "paths", "split") if k in r}
                for r in islice(completed, 60)
            ]
            records.reverse()
            self.host.settings.setValue("history", json.dumps(records, ensure_ascii=False))
        else:
            self.host.settings.remove("history")

    def clear(self):
        self.undo_rows = [r for r in self.rows if r["state"] not in ("等待中", "转换中")]
        self.rows = [r for r in self.rows if r["state"] in ("等待中", "转换中")]
        self.host.message("已清除记录，文件仍在原处", "撤销", self.restore_history)
        self.rebuild_history()

    def restore_history(self):
        if not self.undo_rows:
            return
        self.rows = self.undo_rows + self.rows
        self.undo_rows = []
        if self.host.notice_fn == self.restore_history:
            self.host.close_notice()
        self.rebuild_history()

    def rebuild_history(self):
        self.table.setRowCount(0)
        for i in range(len(self.rows)):
            self.refresh(i, sync=False)
        self.sync_summary()
        self.persist()

    def selected(self):
        return sorted(i.row() for i in self.table.selectionModel().selectedRows())

    def selection(self):
        selected = [self.rows[i] for i in self.selected() if i < len(self.rows)]
        good = [r for r in selected if r.get("paths")]
        cancel = any(r["state"] in ("转换中", "等待中") for r in selected)
        retry = any(r["state"] in ("失败", "已取消") and r.get("job") for r in selected)
        self.cancelbtn.setEnabled(cancel)
        self.retrybtn.setEnabled(retry)
        self.undo_btn.setVisible(bool(self.undo_rows))
        count = sum(len(r["paths"]) for r in good)
        self.zipbtn.setText(f"打包 {count} 项" if self.width() < 500 else f"打包 {count} 个文件为 ZIP")
        project = count == 1 and has_project_suffix(good[0]["paths"][0])
        self.previewbtn.setText("继续编辑" if project else "预览")
        self.previewbtn.setEnabled(len(good) == 1 and not good[0]["paths"][0].lower().endswith(".zip"))
        self.folderbtn.setEnabled(len(good) == 1)
        self.zipbtn.setEnabled(bool(good))
        for button in (self.cancelbtn, self.retrybtn, self.folderbtn, self.previewbtn, self.zipbtn):
            button.setVisible(button.isEnabled())
        if self.table.isHidden() == bool(self.rows):
            transition(self, -5 if self.rows else 5)
        self.table.setVisible(bool(self.rows))
        self.empty.setVisible(not self.rows)
        stacked = self.width() < 460 and len(selected) > 1 and good and (cancel or retry)
        self.actions.layout().setDirection(QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight)
        self.actions.setVisible(bool(selected))
        self.clearbtn.setVisible(any(r["state"] not in ("等待中", "转换中") for r in self.rows))
        self.summary.setVisible(bool(self.rows) and self.width() >= 480)
        self.detail.setVisible(bool(self.rows))
        self.progress.setVisible(any(r["state"] == "转换中" for r in self.rows))
        if len(selected) > 1:
            detail = f"已选 {len(selected)} 项，已完成 {len(good)} 项。"
            if count:
                detail += f"只打包已完成的 {count} 个文件。"
        elif selected:
            r = selected[0]
            detail = "已选 1 项    " + r["note"][:280]
            if paths := r.get("paths"):
                detail += f"\n{len(paths)} 个文件 · {paths[0]}"
        else:
            detail = "双击已完成任务预览，按 Ctrl 或 Shift 多选后可打包。"
        self.detail.setText(detail)
        self.detail.setToolTip(detail)

    def refresh(self, i, sync=True):
        r = self.rows[i]
        sizes = size(r["before"]) + (" → " + size(r["after"]) if r.get("after") else "")
        if self.table.isVisible() and i < self.table.rowCount():
            rect = self.table.visualItemRect(self.table.item(i, 1))
            if rect.intersects(self.table.viewport().rect()):
                transition(self.table.viewport(), -3, rect)
        fill(self.table, i, [r["title"], r["state"], sizes, r["note"]])
        if r["state"] in self.icons:
            self.table.item(i, 1).setIcon(self.icons[r["state"]])
        if sync:
            self.sync_summary()

    def sync_summary(self):
        active = sum(x["state"] in ("转换中", "等待中") for x in self.rows)
        self.summary.setText((f"正在处理 {active} 项  ·  " if active else "") + f"{len(self.rows)} 条记录")
        nav = self.host.nav[4]
        nav.setText("  处理记录" + (f"  {active}" if active else ""))
        nav.setShortcut("Ctrl+5")
        self.selection()

    def add(self, r, sync=True):
        self.rows.append(r)
        self.refresh(len(self.rows) - 1, sync)

    def next(self):
        if self.running is not None:
            return
        index = next((i for i, r in enumerate(self.rows) if r["state"] == "等待中"), None)
        if index is None:
            return
        r = self.running = self.rows[index]
        r["state"] = "转换中"
        r["note"] = "正在本机处理"
        self.refresh(index)
        self.progress.setValue(0)
        self.host.queue_status()
        self.worker = Worker(r["job"], self.host.timeout.value())
        self.worker.progress.connect(self.progress.setValue)
        self.worker.finished.connect(self.done)
        self.worker.start()

    def done(self):
        r = self.running
        if self.worker.error:
            r["state"] = "已取消" if self.worker.stop.is_set() else "失败"
            r["note"] = self.worker.error
            self.progress.setValue(0)
        else:
            result = self.worker.result
            r.update(
                state="已完成",
                note=result["note"] or time.strftime("%H:%M:%S") + "  ·  已保存",
                paths=result["paths"],
                after=result["bytes"],
            )
            if r["job"]["target"] == "split" and len(result["paths"]) > 1:
                r["split"] = True
            self.progress.setValue(100)
            self.persist()
        self.refresh(self.rows.index(r))
        self.running = None
        self.worker = None
        if r["state"] == "已完成":
            callback = r.pop("saved", None)
            if callback:
                callback()
        self.host.queue_status()
        self.host.completed(r)
        QTimer.singleShot(0, self.next)

    def cancel(self):
        for i in self.selected():
            r = self.rows[i]
            if self.running is r:
                self.worker.stop.set()
            if r["state"] == "等待中":
                r.update(state="已取消", note="未执行")
                self.refresh(i, sync=False)
        self.sync_summary()
        self.host.queue_status()

    def retry(self):
        for i in self.selected():
            r = self.rows[i]
            if r["state"] in ("失败", "已取消") and r.get("job"):
                if "正确的打开密码" in r["note"]:
                    pw, ok = QInputDialog.getText(self, "重试", "PDF 原密码", QLineEdit.Password)
                    if not ok:
                        continue
                    params = r["job"]["options"]
                    if params.get("newpw") and params["newpw"] == params.get("pw"):
                        params["newpw"] = pw
                    params["pw"] = pw
                r.update(state="等待中", note="")
                self.refresh(i, sync=False)
        self.sync_summary()
        self.next()

    def restart(self, record):
        if record in self.rows and record["state"] == "已取消":
            record.update(state="等待中", note="")
            self.refresh(self.rows.index(record))
            self.next()

    def chosen(self):
        return next((self.rows[i] for i in self.selected() if self.rows[i].get("paths")), None)

    def show_result(self):
        from .textreader import text_kind

        r = self.chosen()
        if not r:
            return
        paths = r["paths"]
        path = paths[0]
        if all(p.lower().endswith(".csv") for p in paths):
            return preview_csv(self, paths)
        if all(text_kind(Path(p)) for p in paths):
            return preview_text(self, paths)
        if all(p.lower().endswith(IMAGE_SUFFIXES) for p in paths):
            return preview_images(self, series=paths)
        series = paths if r.get("split") else ()
        if len(paths) > 1 and not series:
            name, ok = QInputDialog.getItem(self, "预览", "选择文件", [Path(p).name for p in paths], 0, False)
            if not ok:
                return
            path = next(p for p in paths if Path(p).name == name)
        if has_project_suffix(path):
            return self.host.import_paths([path], "image", project_only=True)
        if not Path(path).exists() and Path(path).suffix.lower() != ".pdf":
            return warn(self, "文件已移动或不存在")
        preview(self, path, r.get("job", {}).get("options", {}).get("newpw", ""), series=series)

    def folder(self):
        if r := self.chosen():
            open_folder(r["paths"][0])

    def pack(self):
        paths = [p for i in self.selected() for p in self.rows[i].get("paths", [])]
        items = []
        for p in paths:
            try:
                info = Path(p).stat()
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                items.append(source_info(p, info=info))
        if not items:
            return warn(self, "结果文件已不存在")
        if len(items) > MAX_PACK_FILES:
            return self.host.message(f"每个压缩包最多 {MAX_PACK_FILES} 个文件，请分批选择。")
        if len(items) < len(paths) and not self.host.confirm(
            f"{len(paths) - len(items)} 个文件已移动或不存在，只打包剩下的 {len(items)} 个文件吗？"
        ):
            return
        self.host.submit_dialog(items, "pack", {}, "Forma-结果")


class Window(QMainWindow):
    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings or QSettings(QSettings.IniFormat, QSettings.UserScope, "Forma", "Forma")
        self.temp = tempfile.TemporaryDirectory(prefix="forma-editor-", ignore_cleanup_errors=True)
        self.setWindowTitle("Forma  ·  文件处理")
        self.setWindowIcon(QIcon(str(DATA / "forma.svg")))
        self.setAcceptDrops(True)
        self.resize(1160, 760)
        self.setMinimumSize(360, 600)
        root = QWidget()
        self.setCentralWidget(root)
        root.setObjectName("page")
        self.shell = shell = box(root, True, g=0)
        self.rail, menu = panel(m=13, g=7, kind="rail")
        self.rail.setFixedWidth(184)
        shell.addWidget(self.rail)
        self.decor = []
        logo = lbl("")
        logo.setPixmap(self.windowIcon().pixmap(35, 35))
        brand = row(logo, lbl("Forma", "brand"), None, g=11)
        brand.layout().setContentsMargins(10, 0, 0, 0)
        brand.setFixedHeight(68)
        self.decor.extend([brand, lbl("工具", "small")])
        for child in self.decor:
            menu.addWidget(child)
        self.stack = QStackedWidget()
        self.stack.setObjectName("page")
        self.stack.setContentsMargins(24, 23, 24, 23)
        self.nav = []
        self.group = QButtonGroup(self)
        for i, (t, key) in enumerate(
            zip(
                ["文件转换", "编辑图片", "整理 PDF", "转换文档", "处理记录", "设置"],
                ["convert", "image", "pdf", "doc", "tasks", "settings"],
            )
        ):
            if i == 4:
                self.decor.append(lbl("我的文件", "small"))
                self.decor[-1].setFixedHeight(38)
                menu.addWidget(self.decor[-1])
            if i == 5:
                self.spacer = QWidget()
                self.decor.append(self.spacer)
                menu.addWidget(self.spacer, 1)
            b = btn("  " + t, lambda idx=i: self.goto(idx), "nav", key)
            b.setCheckable(True)
            b.setIconSize(QSize(20, 20))
            b.setShortcut("Ctrl+" + str(i + 1))
            b.setAccessibleName(t)
            b.setToolTip(t + "  Ctrl+" + str(i + 1))
            self.group.addButton(b)
            menu.addWidget(b)
            self.nav.append(b)
        mark = lbl("")
        mark.setPixmap(icon("lock").pixmap(16, 16))
        self.decor.append(row(mark, lbl("文件只在本机处理", "muted"), None))
        self.decor[-1].layout().setContentsMargins(10, 0, 0, 0)
        self.decor[-1].setFixedHeight(32)
        menu.addWidget(self.decor[-1])
        self.indicator = Indicator(self.rail)
        self.compact = None
        stage = QWidget()
        content = box(stage, g=0)
        content.addWidget(self.stack, 1)
        self.bar = QWidget()
        footer = QGridLayout(self.bar)
        footer.setContentsMargins(0, 0, 0, 0)
        self.idle = lbl("", "muted")
        self.idle.setAlignment(Qt.AlignCenter)
        footer.addWidget(self.idle, 0, 0)
        self.reader = None
        self.notice, notice = panel(5, True, g=5, kind="notice")
        self.notice_label = Elided()
        self.notice_icon = lbl("")
        self.notice_icon.setFixedSize(18, 18)
        notice.addWidget(self.notice_icon)
        self.notice_action = btn("", self.activate_notice, "link")
        self.notice_fn = None
        self.notice_owner = None
        notice.addWidget(self.notice_label, 1)
        notice.addWidget(self.notice_action)
        self.notice_extra = btn("", self.perform_notice, "link")
        self.notice_extra.hide()
        notice.addWidget(self.notice_extra)
        self.notice_close = btn("关闭", self.close_notice, "quiet")
        notice.addWidget(self.notice_close)
        self.dismiss = QTimer(self)
        self.dismiss.setSingleShot(True)
        self.dismiss.timeout.connect(self.close_notice)
        self.notice.hide()
        self.status, status = panel(5, True, g=7, kind="notice")
        self.status_text = lbl("")
        self.status_text.setMinimumWidth(124)
        self.status_progress = Progress()
        self.status_progress.setMinimumWidth(32)
        self.status_progress.setFixedHeight(6)
        self.status_progress.setTextVisible(False)
        status.addWidget(self.status_text)
        status.addWidget(self.status_progress, 1)
        self.view_tasks = btn("查看进度", lambda: self.goto(4), "link")
        self.stop_task = btn("取消当前任务", self.stop_current, "quiet")
        status.addWidget(self.view_tasks)
        status.addWidget(self.stop_task)
        self.status.hide()
        footer.addWidget(self.status, 0, 0)
        footer.addWidget(self.notice, 0, 0)
        content.addWidget(self.bar)
        self.notice_details = NoticeDetails(self)
        shell.addWidget(stage, 1)
        self.engine = self.settings.value("officeEngine", "auto")
        if self.engine not in ENGINES:
            self.engine = "auto"
        self.home = Convert(self)
        self.editor = Editor(self)
        self.pdf = PDFView(self)
        self.docs = Convert(self, True)
        self.tasks = Tasks(self)
        self.prefs = self.preferences()
        for w in [self.home, self.editor, self.pdf, self.docs, self.tasks, self.prefs]:
            self.stack.addWidget(w)
        self.goto(0)
        self.openkey = QShortcut(QKeySequence("Ctrl+O"), self)
        self.openkey.activated.connect(
            lambda: self.choose(
                ["convert", "image", "pdf", "doc", "convert", "convert"][self.stack.currentIndex()]
            )
        )
        theme(self, self.dark.currentIndex() == 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 890
        if self.compact != compact:
            self.compact = compact
            self.shell.setDirection(QBoxLayout.BottomToTop if compact else QBoxLayout.LeftToRight)
            self.rail.setProperty("compact", compact)
            self.rail.setFixedWidth(184)
            self.rail.setFixedHeight(58)
            if compact:
                self.rail.setMinimumWidth(0)
                self.rail.setMaximumWidth(16777215)
            else:
                self.rail.setMinimumHeight(0)
                self.rail.setMaximumHeight(16777215)
            menu = self.rail.layout()
            menu.setDirection(QBoxLayout.LeftToRight if compact else QBoxLayout.TopToBottom)
            m = 5 if compact else 13
            menu.setContentsMargins(m, m, m, m)
            menu.setSpacing(2 if compact else 7)
            for part in self.decor:
                part.setVisible(not compact)
            for b in self.nav:
                b.compact = compact
                b.style().unpolish(b)
                b.style().polish(b)
                b.updateGeometry()
            self.rail.style().unpolish(self.rail)
            self.rail.style().polish(self.rail)
            self.view_tasks.setText("进度" if compact else "查看进度")
            self.stop_task.setText("取消" if compact else "取消当前任务")
        margin = 10 if compact else 22
        self.stack.setContentsMargins(margin, margin, margin, 4)
        self.bar.setFixedHeight(48)
        self.bar.layout().setContentsMargins(margin, 1, margin, 2)
        self.shell.activate()
        self.rail.layout().activate()
        self.indicator.select(self.nav[self.stack.currentIndex()], False)

    def default(self):
        return self.settings.value(
            "folder", str(Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)) / "Forma")
        )

    def preferences(self):
        page = QWidget()
        lay = box(page, g=16)
        lay.addWidget(lbl("设置", "title"))
        card, r = panel(22, g=16)
        r.addWidget(lbl("日常使用", "h2"))
        self.dark = combo(["浅色", "深色"], self.settings.value("dark", 0, type=int))
        self.dark.currentIndexChanged.connect(self.set_theme)
        r.addWidget(row("外观", None, self.dark))
        self.dir = Location(self)
        r.addWidget(row("默认保存到", self.dir, btn("更改", lambda: self.browse(self.dir), "link")))
        hist = Check("记住最近 60 条保存记录")
        hist.setToolTip("不保存密码。")
        hist.setChecked(self.settings.value("remember", True, type=bool))
        hist.toggled.connect(self.remember)
        r.addWidget(hist)
        r.addWidget(lbl("关闭后，下次打开不再显示之前的记录。已保存的文件会保留。", "muted", True))
        lay.addWidget(card)
        card, r = panel(22, g=14)
        r.addWidget(lbl("本机功能", "h2"))
        missing = []
        features = [
            ("图片和 PDF", True),
            ("手机照片", "heic" in RASTER),
            ("扫描件文字识别", all((TESS / (k + ".traineddata")).exists() for k in ("chi_sim", "eng"))),
        ]
        for name, available in features:
            r.addWidget(
                row(name, None, lbl("可用" if available else "未安装", "badge" if available else "alert"))
            )
            if not available:
                missing.append(name)
        if missing:
            r.addWidget(lbl("需要以上缺少的功能时，请解压完整版并保留同级文件夹。", "muted", True))
        if self.engine in COM_APPS and not any(registered(p) for p in COM_APPS[self.engine].values()):
            self.engine = "auto"
        libreoffice = office()
        if self.engine == "lo" and not libreoffice:
            self.engine = "auto"
        self.engine_choice = combo(list(ENGINES.values()), list(ENGINES).index(self.engine))
        self.engine_choice.currentIndexChanged.connect(self.change_engine)
        r.addWidget(lbl("文档预览与导出 PDF", "h2"))
        r.addWidget(self.engine_choice)
        for key, apps in COM_APPS.items():
            names = [name for name, progid in zip(("文字", "表格", "演示"), apps.values()) if registered(progid)]
            r.addWidget(row(ENGINES[key], None, lbl(" / ".join(names) or "未检测到", "muted")))
            self.engine_choice.model().item(list(ENGINES).index(key)).setEnabled(bool(names))
        self.engine_choice.model().item(1).setEnabled(bool(libreoffice))
        r.addWidget(row("LibreOffice", None, lbl("可用" if libreoffice else "未检测到", "muted")))
        r.addWidget(lbl("自动按 LibreOffice、Microsoft Office、WPS 的顺序选择。后两者会调用本机程序打开 DOCX、XLSX、PPTX 的临时副本，请仅处理可信文件。", "muted", True))
        other = QWidget()
        advanced = box(other, g=12)
        reduced = Check("减少动态效果")
        reduced.setToolTip("关闭后仍会遵循 Windows 的动画设置。")
        reduced.setChecked(self.settings.value("reduceMotion", False, type=bool))
        QApplication.instance().setProperty("reduceMotion", reduced.isChecked())
        reduced.toggled.connect(self.set_motion)
        advanced.addWidget(reduced)
        self.timeout = spin(self.settings.value("timeout", 300, type=int), 3600, " 秒", 10)
        self.timeout.valueChanged.connect(lambda v: self.settings.setValue("timeout", v))
        advanced.addWidget(row("单个任务最长等待", None, self.timeout))
        advanced.addWidget(lbl("LibreOffice  " + str(libreoffice or "未安装"), "muted", True))
        advanced.addWidget(
            lbl(
                "Ctrl + O  选择文件     Ctrl + 1 至 6  切换页面     Ctrl + S  保存副本     Ctrl + Z  撤销",
                "muted",
                True,
            )
        )
        fold(r, "更多设置与快捷键", other)
        lay.addWidget(card)
        lay.addWidget(lbl(f"Forma {__version__}   ·   只在本机处理文件，不会覆盖原件。", "muted"))
        lay.addStretch()
        return scroll(page)

    def change_engine(self, index):
        self.engine = list(ENGINES)[index]
        self.settings.setValue("officeEngine", self.engine)
        for page in (self.home, self.docs):
            page.scope_changed()

    def remember(self, v):
        self.settings.setValue("remember", v)
        self.tasks.persist()

    def change_dir(self):
        if self.dir.text().strip():
            old = self.default()
            self.settings.setValue("folder", self.dir.text())
            for page in (self.home, self.docs, self.pdf, self.editor.project_save):
                if page.folder.text() == old:
                    page.folder.setText(self.dir.text())
            self.message("已更改默认位置，单独指定过的保存位置保持不变。")

    def set_motion(self, reduced):
        self.settings.setValue("reduceMotion", reduced)
        QApplication.instance().setProperty("reduceMotion", reduced)
        if reduced:
            for anim in self.findChildren(Tween):
                if anim.state() != anim.State.Stopped:
                    anim.setCurrentTime(anim.duration())

    def set_theme(self, i):
        self.settings.setValue("dark", i)
        transition(self.centralWidget(), duration=TRAVEL)
        theme(self, i == 1)

    def browse(self, w):
        folder = QFileDialog.getExistingDirectory(self, "选择保存位置", w.text())
        if folder:
            w.setText(folder)
            if w is self.dir:
                self.change_dir()

    def confirm(self, msg):
        dialog = QMessageBox(QMessageBox.Question, "Forma", msg, QMessageBox.NoButton, self)
        stay = dialog.addButton("返回", QMessageBox.RejectRole)
        accept = dialog.addButton("确认", QMessageBox.AcceptRole)
        dialog.setDefaultButton(stay)
        dialog.setEscapeButton(stay)
        dialog.exec()
        return dialog.clickedButton() == accept

    def goto(self, i):
        old = self.stack.currentIndex()
        if old != i:
            if not self.notice_details.isHidden():
                self.close_notice()
            transition(self.stack, -7 if i > old else 7, duration=TRAVEL)
        self.stack.setCurrentIndex(i)
        if old != i and hasattr(self.stack, "_outgoing"):
            self.stack._outgoing.cache_page()
        self.nav[i].setChecked(True)
        self.indicator.select(self.nav[i], self.isVisible() and old != i)
        self.idle.setText(
            [
                "Ctrl + O  添加文件     ·     Ctrl + S  保存副本",
                self.editor.shortcuts(),
                "Ctrl + R  旋转     ·     Ctrl + Z  撤销     ·     Ctrl + S  保存",
                "Ctrl + O  添加文档     ·     Ctrl + S  保存副本",
                "按住 Ctrl 或 Shift 可选择多项",
                "Ctrl + 1 至 6  切换页面",
            ][i]
        )
        if i == 2 and self.pdf.pages.count():
            self.pdf.selected()

    def drop(self, title, sub, mode):
        w, lay = panel(14, g=8, kind="drop")
        lay.addStretch()
        w.art = art = lbl("")
        art.original = QIcon(str(DATA / "files.svg")).pixmap(QSize(222, 128), 2.0)
        art.setPixmap(art.original)
        lay.addWidget(art, 0, Qt.AlignHCenter)
        lay.addSpacing(5)
        w.drop_title = lbl(title, "hero")
        lay.addWidget(w.drop_title, 0, Qt.AlignHCenter)
        line = lbl(sub, "guide", True)
        line.setAlignment(Qt.AlignCenter)
        lay.addWidget(line)
        lay.addSpacing(13)
        choose = btn(" 选择文件", lambda: self.choose(mode), "primary", "plus")
        choose.setIconSize(QSize(19, 19))
        choose.setMinimumWidth(158)
        lay.addWidget(choose, 0, Qt.AlignHCenter)
        if mode in ("image", "pdf"):
            lay.addWidget(lbl("Ctrl + O", "muted"), 0, Qt.AlignHCenter)
        lay.addStretch()
        w.setCursor(Qt.PointingHandCursor)
        w.activate = lambda: self.choose(mode)
        w.original_title = title
        return w

    def read_files(self, page, paths, action=None, replace=False, pw="", *, project_only=False, checks=None):
        if self.reader:
            self.message("正在读取上一批文件。", "取消读取", self.reader.stop.set, timeout=0)
            return
        mode = "pdf" if page is self.pdf else "image" if page is self.editor else ""
        if mode == "pdf" and not replace and page.pw:
            pw = page.pw
        files = paths[:1] if mode == "image" else paths
        options = {"cover": not mode, "view": mode, "pw": pw}
        if project_only:
            options["project_only"] = True
        if mode == "pdf":
            options["remaining"] = page.remaining(replace)
        task = Worker(
            dict(
                target="probe",
                paths=list(map(str, files)),
                options=options,
                **(checks or {}),
            ),
            180,
        )
        self.reader = task
        delay = QTimer(self)
        delay.setSingleShot(True)
        delay.timeout.connect(
            lambda: self.message(f"正在读取 {len(files)} 个文件…", "取消", task.stop.set, timeout=0)
        )
        delay.start(180)

        def ask_password():
            password, ok = QInputDialog.getText(
                self, "打开 PDF", "请输入这份文件的打开密码", QLineEdit.Password
            )
            if ok and password:
                self.read_files(page, paths, action, replace, password, project_only=project_only, checks=checks)

        def done():
            delay.stop()
            delay.deleteLater()
            self.reader = None
            if self.notice_fn == task.stop.set or self.dismiss.isActive():
                self.close_notice()
            if task.stop.is_set():
                self.message("已取消读取")
                return
            if task.error:
                if "PDF 需要正确的打开密码" in task.error:
                    if self.stack.currentWidget() == page and not pw:
                        ask_password()
                    else:
                        self.message(
                            "请检查文件的打开密码。" if pw else "这份 PDF 需要密码。",
                            "输入密码",
                            ask_password,
                        )
                else:
                    self.message("未能打开文件 · " + task.error[:62], details=task.error)
                return

            def apply():
                if mode == "pdf":
                    task.result["pw"] = pw
                    page.open(paths, replace, pw, task.result)
                elif mode == "image":
                    page.open(paths, task.result)
                else:
                    page.loaded(task.result, action)

            if self.stack.currentWidget() != page and mode and (page.dirty() or len(paths) > 1):

                def review():
                    self.goto(self.stack.indexOf(page))
                    apply()

                self.message("文件已读取，返回后继续。", "返回", review, timeout=0)
                return
            apply()
            if self.stack.currentWidget() != page and not self.notice.isVisible():
                self.message("文件已准备好", "查看", lambda: self.goto(self.stack.indexOf(page)))

        # The closure owns the task and its decoded result until it is delivered.
        task.finished.connect(done, Qt.SingleShotConnection)
        task.start()

    def state_icon(self, key):
        dark = self.dark.currentIndex() == 1
        ink = ("#ffb081" if dark else "#b24c22") if key == "error" else ("#8addbc" if dark else "#146553")
        return icon(key, ink)

    def message(self, text, action="", fn=None, timeout=6500, details="", *, owner=None, details_action=None):
        self.notice_details.reset(details, details_action)
        transition(self.bar, -4)
        self.notice_extra.setText(action if details else "")
        self.notice_extra.setToolTip("")
        self.notice_extra.setAccessibleDescription("")
        self.notice_extra.setVisible(bool(details and action and fn))
        self.notice_icon.setVisible(self.notice_extra.isHidden())
        if details:
            action = self.notice_details.action
        self.notice_label.setText(text.replace("\n", " "))
        error = bool(details) or text.startswith(("未完成", "请检查", "未能")) or "项未完成" in text
        key = (
            "error"
            if error
            else "clock"
            if text.startswith("正在")
            else "done"
            if text.startswith("已")
            else "tasks"
        )
        self.notice_icon.setPixmap(self.state_icon(key).pixmap(18, 18))
        self.notice_label.setToolTip(f"<qt>{escape(text)}</qt>")
        self.notice_label.setAccessibleName(text)
        self.notice_action.setText(action)
        self.notice_action.setVisible(bool(action))
        self.notice_fn = fn
        self.notice_owner = owner
        self.notice.show()
        self.notice_details.sync_action()
        self.status.setEnabled(False)
        self.notice.raise_()
        if hasattr(self.bar, "_outgoing"):
            self.bar._outgoing.raise_()
        self.dismiss.stop()
        self.dismiss.setInterval(timeout)
        if timeout:
            self.dismiss.start()

    def close_notice(self):
        self.dismiss.stop()
        self.notice_details.reset()
        # A deferred import can hold the whole decoded document until its action is released.
        self.notice_fn = None
        self.notice_owner = None
        if self.notice.isVisible():
            transition(self.bar, 4)
        self.notice.hide()
        self.notice_extra.hide()
        self.notice_extra.setText("")
        self.notice_label.clear()
        self.notice_label.setToolTip("")
        self.notice_label.setAccessibleName("")
        self.status.setEnabled(True)

    def activate_notice(self):
        if self.notice_details.reasons:
            return self.notice_details.toggle()
        self.perform_notice()

    def perform_notice(self):
        fn = self.notice_fn
        self.close_notice()
        if fn:
            fn()

    def queue_status(self):
        tasks = self.tasks
        pending = sum(r["state"] in ("等待中", "转换中") for r in tasks.rows)
        if self.status.isHidden() == bool(pending) and self.notice.isHidden():
            transition(self.bar, -4 if pending else 4)
        if not pending:
            self.status.hide()
            return
        self.status.show()
        if self.notice.isVisible():
            self.notice.raise_()
        cancelling = tasks.worker and tasks.worker.stop.is_set()
        self.stop_task.setEnabled(not cancelling and tasks.running is not None)
        self.status_text.setText("正在取消…" if cancelling else f"正在处理 · 剩余 {pending} 项")
        current = tasks.running
        value = max(0, tasks.progress.value())
        if current and current.get("batch") and current["state"] == "转换中":
            batch = [r for r in tasks.rows if r.get("batch") == current["batch"]]
            finished = sum(r["state"] not in ("等待中", "转换中") for r in batch)
            value = (100 * finished + value) // len(batch)
        elif not current or current["state"] != "转换中":
            return
        self.status_progress.setValue(value)

    def stop_current(self):
        if self.tasks.worker:
            self.tasks.worker.stop.set()
            self.queue_status()

    def recompress(self, missed):
        width, ok = QInputDialog.getInt(
            self, "重新压缩", f"仅处理超出目标的 {len(missed)} 张图片。\n限制最长边（像素），保留已保存的副本。",
            1280, 1, 30000,
        )
        if ok:
            jobs = []
            for r in missed:
                job = r["job"]
                opts = dict(job["options"], width=0, height=0, max_edge=width)
                jobs.append(dict(job, options=opts))
            self.enqueue(jobs)

    def completed(self, record):
        # Keep an active read, a pending decision or a list the user is reading.
        if self.reader or self.notice_details.isVisible():
            return
        if self.notice.isVisible() and self.notice_fn and not self.dismiss.isActive():
            return
        if record["state"] == "已完成":
            paths = record["paths"]
            group = record.get("batch")
            others = [r for r in self.tasks.rows if r.get("batch") == group] if group else [record]
            done = [r for r in others if r["state"] == "已完成"]
            if len(others) > 1:
                if any(r["state"] in ("等待中", "转换中") for r in others):
                    return
                failed = len(others) - len(done)
                if failed:
                    self.message(
                        f"已保存 {len(done)} 项，还有 {failed} 项未完成", "查看任务", lambda: self.goto(4)
                    )
                    return
                text = f"已保存 {sum(len(r['paths']) for r in done)} 个文件"
            else:
                text = "已保存 " + (Path(paths[0]).name if len(paths) == 1 else f"{len(paths)} 个文件")
                if "未达到" in record["note"]:
                    text += " · " + record["note"]
            missed = [r for r in done if r.get("job", {}).get("options", {}).get("kb") and "未达到" in r["note"]]
            if missed:
                if len(done) > 1:
                    text = f"已保存 {len(done)} 张，{len(done)-len(missed)} 张达标，{len(missed)} 张超出目标"
                self.message(text, "重新压缩", lambda: self.recompress(missed), timeout=14000)
            else:
                self.message(text, "打开文件夹", lambda: open_folder(paths[0]))
        elif record["state"] == "失败":
            self.message("未完成 · " + record["note"][:68], "查看任务", lambda: self.goto(4), timeout=13000)
        else:
            self.message("已取消本次处理", "重新开始", lambda: self.tasks.restart(record))

    def files(self, mode="convert"):
        image_types = (
            "*.jpg *.jpeg *.png *.webp *.tif *.tiff *.heic *.heif *.avif *.bmp *.ico *.svg *.psd "
            "*.psb *.gif *.dng *.arw *.cr2 *.cr3 *.nef *.raf *.rw2 *.orf *.pef"
        )
        photos = f"图片 ({image_types})"
        docs = "*.doc *.docx *.odt *.rtf *.txt *.md *.markdown *.htm *.html"
        office_docs = f"办公文档 ({docs} *.xls *.xlsx *.ods *.csv *.ppt *.pptx *.odp)"
        filters = {
            "image": f"图片和图层工程 ({image_types} *.forma)",
            "overlay": photos,
            "compress": photos,
            "pdf": f"PDF 和图片 (*.pdf {image_types})",
            "merge": f"PDF 和图片 (*.pdf {image_types})",
            "office": office_docs,
            "doc": office_docs.replace("办公文档 (", "文档和 PDF (*.pdf "),
            "docx": f"文字文档和 PDF (*.pdf {docs.replace('*.docx ', '')})",
            "txt": f"文字文档和 PDF (*.pdf {docs.replace('*.txt ', '')})",
        }
        preferred = filters.get(mode)
        start = getattr(
            self, "last_folder", QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        )
        paths = QFileDialog.getOpenFileNames(
            self,
            "选择本地文件",
            start,
            f"{preferred};;所有文件 (*)"
            if preferred
            else f"所有文件 (*);;{photos};;PDF (*.pdf);;{office_docs}",
        )[0]

        if paths:
            self.last_folder = str(Path(paths[0]).parent)
        return paths

    def choose(self, mode, replace=False):
        paths = self.files(mode)
        if paths:
            self.import_paths(paths, mode, replace)

    def import_page(self, paths, mode):
        if any(map(has_project_suffix, paths)):
            if len(paths) != 1:
                self.message("请单独打开一份图层工程。")
                return None
            mode = "image"
        self.goto(["convert", "image", "pdf", "doc"].index(mode))
        return self.stack.currentWidget()

    def import_paths(self, paths, mode, replace=False, pw="", *, project_only=False, checks=None):
        if page := self.import_page(paths, mode):
            self.read_files(page, paths, replace=replace, pw=pw, project_only=project_only, checks=checks)

    def dispatch(self, paths, mode, replace=False):
        page = self.import_page(paths, mode)
        if page is self.pdf:
            self.pdf.open(paths, replace)
        elif page is not None:
            page.open(paths)

    def mark(self, active):
        page = self.stack.currentWidget()
        if hasattr(page, "empty"):
            w = page.empty
            if not hasattr(w, "drop_title") or not w.isVisible():
                return
            transition(w, -3 if active else 3, duration=TAP)
            w.drop_title.setText("松开即可添加文件" if active else w.original_title)
            w.setProperty("active", active)
            w.style().unpolish(w)
            w.style().polish(w)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and all(url.isLocalFile() for url in e.mimeData().urls()):
            self.mark(True)
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.mark(False)

    def dropEvent(self, e):
        self.mark(False)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if not paths:
            return
        e.acceptProposedAction()
        mode = ["convert", "image", "pdf", "doc", "convert", "convert"][self.stack.currentIndex()]
        QTimer.singleShot(0, lambda: self.import_paths(paths, mode))

    def job(self, items, t, opts, name, folder):
        return dict(
            paths=[str(i["path"]) for i in items],
            **source_checks(items),
            target=t,
            options=opts.copy(),
            name=name.strip(),
            folder=folder,
            before=sum(i["bytes"] for i in items),
        )

    def enqueue(self, jobs, saved=None, *, queue_key=None):
        try:
            previous = object()
            for j in jobs:
                safe_name(j["name"])
                folder = j["folder"]
                if folder == previous:
                    continue  # Each publish still resolves the destination afresh.
                if not Path(folder).is_absolute():
                    raise FormaError(OUTPUT_FOLDER)
                local(folder)
                previous = folder
        except (OSError, ValueError, RuntimeError) as e:
            self.message("未能添加任务 · " + error_text(e))
            return False
        # Keep editor revisions in memory only. Most jobs are their own key.
        pending = [r["queue_key"] for r in self.tasks.rows if r["state"] in ("等待中", "转换中")]
        count = len(jobs)
        if pending:
            jobs = [job for job in jobs if (job if queue_key is None else queue_key) not in pending]
            if not jobs:
                self.message("相同的文件正在处理，未重复添加。", "查看进度", lambda: self.goto(4))
                return False
            if count != len(jobs):
                self.message(f"跳过 {count - len(jobs)} 项进行中的任务，新增 {len(jobs)} 项", "查看进度", lambda: self.goto(4))
        batch = time.time_ns()
        for j in jobs:
            title = j["name"] + "  ·  " + label(j["target"])
            if j["target"] == "rename" and len(j["paths"]) > 1:
                title = f"批量重命名 · {len(j['paths'])} 个副本"
            self.tasks.add(
                dict(
                    job=j,
                    queue_key=j if queue_key is None else queue_key,
                    batch=batch,
                    saved=saved,
                    title=title,
                    state="等待中",
                    before=j["before"],
                    note="",
                ),
                sync=False,
            )
        self.tasks.sync_summary()
        if self.dismiss.isActive() and count == len(jobs):
            self.close_notice()
        self.tasks.table.selectRow(len(self.tasks.rows) - len(jobs))
        self.tasks.next()
        return True

    def submit_dialog(self, items, target, opts, name):
        self.enqueue(
            [self.job(items, target, opts, name or Path(items[0]["path"]).stem + "-导出", self.default())]
        )

    def save_image(self, im, src):
        dialog = QDialog(self)
        dialog.setWindowTitle("保存图片")
        dialog.setMinimumWidth(min(440, self.width() - 18))
        layout = box(dialog, m=24, g=13)
        layout.addWidget(lbl("保存图片", "big"))
        name = QLineEdit(Path(src).stem + "-编辑")
        fmt = combo([label(x) for x in RASTER])
        quality = spin(90, 100, " %", 1)
        folder = Location(self)
        layout.addWidget(row(name, fmt))
        layout.addWidget(row("保存到", folder, btn("更改", lambda: self.browse(folder), "link")))
        qual = row("画质", None, quality)
        layout.addWidget(qual)
        hint = lbl("", "muted", True)
        layout.addWidget(hint)

        def show_quality(i):
            qual.setVisible(RASTER[i] in LOSSY)
            note = (
                "透明部分会变白。选择 PNG 可保留透明背景。"
                if RASTER[i] in ("jpg", "bmp") and im.getextrema()[3][0] < 255
                else "只保存画面中可见的内容，原图会保留。"
            )
            if self.editor.project_mode:
                note += "如需保存图层改动，请用「保存图层工程」。"
            hint.setText(note)

        fmt.currentIndexChanged.connect(show_quality)
        show_quality(0)
        layout.addWidget(row(None, btn("取消", dialog.reject), btn("保存副本", dialog.accept, "primary")))
        state = self.editor.state()

        def mark_saved():
            if not self.editor.project_mode and self.editor.state() == state:
                self.editor.saved = state

        if not dialog.exec():
            return
        path = Path(self.temp.name) / (str(time.time_ns()) + ".png")
        im.info.clear()
        im.save(path, compress_level=1)
        target = RASTER[fmt.currentIndex()]
        job = self.job(
            [source_info(path)],
            target,
            dict(quality=quality.value()),
            output_stem(name.text(), target) or Path(src).stem + "-编辑",
            folder.text(),
        )
        # Compare the result to the original, but validate the actual editor snapshot.
        try:
            job["before"] = Path(src).stat().st_size
        except OSError:
            pass
        self.enqueue([job], saved=mark_saved)

    def closeEvent(self, e):
        issues = []
        if self.tasks.running or any(r["state"] == "等待中" for r in self.tasks.rows):
            issues.append("还有任务正在处理，关闭会取消任务。")
        if self.editor.dirty():
            issues.append(self.editor.unsaved_message())
        if self.pdf.dirty():
            issues.append("PDF 改动尚未保存。")
        if issues and not self.confirm("\n".join(issues) + "\n确定关闭吗？"):
            e.ignore()
            return
        for view in (self.home, self.docs):
            view.sample.reset(wait=True)
            view.slide_preview.reset(wait=True)
        for worker in [self.reader, self.tasks.worker, self.pdf.loading]:
            if worker:
                worker.stop.set()
                worker.wait()
        self.settings.sync()
        self.temp.cleanup()
        e.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Forma")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    win = Window()
    win.show()
    if len(sys.argv) > 1:
        paths = [str(Path(p).absolute()) for p in sys.argv[1:] if not p.startswith("--")]
        if paths:
            QTimer.singleShot(0, lambda: win.import_paths(paths, "convert"))
    sys.exit(app.exec())
