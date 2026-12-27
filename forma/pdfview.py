"""Page selections are a list of source/page/rotation triples, never edits to a source."""

import re
from pathlib import Path

from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
    QTransform,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QBoxLayout,
    QComboBox,
    QDialog,
    QFileDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QScrollArea,
    QWidget,
)

from .core import MAX_WORKSPACE_PAGES, PDFOUT, destination, output_stem
from .duplex import DuplexDialog
from .motion import Check, Counter, transition
from .pdfoptions import SplitOptions, bookmark_option, searchable_option
from .sources import source_checks
from .widgets import (
    Location,
    Panes,
    box,
    btn,
    combo,
    focus_input,
    fold,
    lbl,
    panel,
    probe,
    row,
    scroll,
    spin,
    warn,
)


class Signature(QWidget):
    def __init__(self):
        super().__init__()
        self.lines = []
        self.setFixedSize(440, 160)
        self.setCursor(Qt.CrossCursor)

    def point(self, e):
        self.lines[-1].append(
            (
                0.57 + 0.38 * max(0, min(1, e.position().x() / self.width())),
                0.78 + 0.14 * max(0, min(1, e.position().y() / self.height())),
            )
        )
        self.update()

    def mousePressEvent(self, e):
        self.lines.append([])
        self.point(e)

    def mouseMoveEvent(self, e):
        if self.lines:
            self.point(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("white"))
        p.setPen(QPen(QColor("#152847"), 3))
        for line in self.lines:
            pts = [
                (round((x - 0.57) * self.width() / 0.38), round((y - 0.78) * self.height() / 0.14))
                for x, y in line
            ]
            for a, b in zip(pts, pts[1:]):
                p.drawLine(*a, *b)
        p.end()


class Sheet(QWidget):
    """Scale to the viewport in paint, without allocating a zoom-sized bitmap."""

    def __init__(self, scroll):
        super().__init__()
        self.scroll = scroll
        self.page = QPixmap()
        self.zoom = 1
        self.redraw = QTimer(self)
        self.redraw.setSingleShot(True)
        self.redraw.timeout.connect(self.fit)
        scroll.setAlignment(Qt.AlignCenter)
        scroll.setWidget(self)
        scroll.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.scroll and event.type() in (QEvent.Resize, QEvent.Show):
            self.redraw.start(0)
        return False

    def scale(self, factor):
        self.zoom = max(0.4, min(3, self.zoom * factor)) if factor else 1
        self.fit()

    def display(self, page):
        self.page = page
        self.fit()
        self.update()

    def fit(self):
        width = max(10, int((self.scroll.width() - 18) * self.zoom))
        height = max(10, int((self.scroll.height() - 18) * self.zoom))
        self.resize(self.page.size().scaled(width, height, Qt.KeepAspectRatio))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(self.rect(), self.page)
        painter.end()


class PageList(QListWidget):
    def resizeEvent(self, event):
        item = self.currentItem()
        # Keep a visible current page in view when the window loses height.
        # Do not undo a user's scroll to another part of the document.
        old_height = event.oldSize().height()
        follow = (
            item is not None
            and event.size().height() < old_height
            and 0 <= self.visualItemRect(item).top() < old_height
        )
        super().resizeEvent(event)
        if follow:
            self.scrollToItem(item)


class PDFView(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.paths = []
        self.items = []
        self.thumbs = {}
        self.photo_rows = set()
        self.tiff_rows = set()
        self.bookmark_rows = set()
        self.chapter_rows = set()
        self.ink = []
        self.marked_pages = set()
        self.cached = None
        self.display_key = None
        self.loading = None
        self.preview_error = None
        lay = box(self)
        self.count = Counter()
        self.count.hide()
        self.heading = row(lbl("整理 PDF", "title"), None, self.count, g=2)
        self.clearbtn = btn("换一份", lambda: host.choose("pdf", True))
        self.addbtn = btn("添加文件", lambda: host.choose("pdf"), pic="plus")
        lay.addWidget(row(self.heading, self.clearbtn, self.addbtn))
        self.empty = host.drop("打开 PDF 或图片", "拖动缩略图排序，选页后可旋转、删除或单独提取。", "pdf")
        lay.addWidget(self.empty, 1)
        self.work = Panes(["选页", "预览", "格式与保存"], 710, 1)
        side, left = panel(8)
        self.renumber = True
        self.pages = PageList()
        self.pages.setObjectName("pdfPages")
        self.pages.setAccessibleName("PDF 页面缩略图")
        self.pages.setAccessibleDescription("按 Ctrl 加上下方向键预览其他页，按 Ctrl 加空格切换当前页的选中状态。")
        for signal in (
            self.pages.model().rowsInserted,
            self.pages.model().rowsRemoved,
            self.pages.model().rowsMoved,
        ):
            signal.connect(self.order_changed)
        self.pages.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.pages.setDragDropMode(QAbstractItemView.InternalMove)
        self.pages.setDefaultDropAction(Qt.MoveAction)
        self.pages.setIconSize(QSize(74, 91))
        self.pages.currentRowChanged.connect(self.selected)
        self.pages.model().rowsAboutToBeMoved.connect(lambda *args: self.checkpoint())
        self.pages.model().rowsMoved.connect(lambda *args: QTimer.singleShot(0, self.selected))
        self.pages.itemSelectionChanged.connect(self.dismiss_selection)
        self.pages.itemSelectionChanged.connect(self.update_count)
        self.pick_more = btn("更多", self.show_selection_menu, "link")
        self.pick_more.setToolTip("按奇偶、来源选页或调整页序")
        self.pick = row(btn("全选", self.pages.selectAll, "link"), None, btn("反选", self.invert, "link"), self.pick_more, g=3)
        left.addWidget(self.pick)
        self.page_range = QLineEdit()
        self.page_range.setAccessibleName("按页码选择页面")
        self.page_range.setMaxLength(2048)
        self.page_range.setMinimumWidth(0)
        self.page_range.setPlaceholderText("1-5,8")
        self.page_range.setToolTip("Ctrl + G 选页。按当前顺序输入页码，例如 1-5,8,12-20，按回车选中。")
        self.page_range.returnPressed.connect(self.select_range)
        self.range_bar = row(self.page_range, btn("选页", self.select_range, "link"))
        left.addWidget(self.range_bar)
        left.addWidget(self.pages, 1)
        self.removebtn = btn("移除", self.delete)
        self.rotatebtn = btn("旋转", self.rotate)
        self.rotatebtn.setToolTip("顺时针旋转选中页 90°（Ctrl + R）")
        left.addWidget(row(self.rotatebtn, self.removebtn))
        self.up = btn("上移", lambda: self.move(-1))
        self.down = btn("下移", lambda: self.move(1))
        self.movebar = row(self.up, self.down)
        left.addWidget(self.movebar)
        # Leave room for a landscape thumbnail, three digits and the scrollbar.
        self.work.add(side, 196)
        mid = QWidget()
        center = box(mid)
        self.undo_btn = btn("撤销", self.undo, "", "undo")
        self.redo_btn = btn("重做", self.redo, "", "redo")
        self.pageinfo = Counter()
        center.addWidget(row(self.undo_btn, self.redo_btn, None, self.pageinfo))
        self.sc = QScrollArea()
        self.sheet = Sheet(self.sc)
        center.addWidget(self.sc, 1)
        self.preview_msg = lbl("", "muted", True)
        center.addWidget(
            row(
                self.preview_msg,
                None,
                btn("−", lambda: self.scale(0.8)),
                btn("适应", lambda: self.scale(0)),
                btn("＋", lambda: self.scale(1.25)),
            )
        )
        self.work.add(mid)
        right, outer = panel(14)
        right.setFixedWidth(285)
        settings = QWidget()
        r = box(settings, g=9)
        r.addWidget(lbl("保存为", "h2"))
        self.target = combo([destination(t, ["pdf"]) for t in PDFOUT])
        self.target.setAccessibleName("保存格式")
        self.target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        r.addWidget(self.target)
        self.only = Check("只保存选中的页面")
        r.addWidget(self.only)
        self.split = SplitOptions()
        self.split.changed.connect(self.update_count)
        r.addWidget(self.split)
        self.ocr = combo(["自动识别扫描页中的文字", "只读取能选中的文字", "重新识别每一页"])
        self.ocr.setAccessibleName("文字识别方式")
        self.ocr.currentIndexChanged.connect(self.target_changed)
        r.addWidget(self.ocr)
        self.compress = Check("减小 PDF 大小")
        r.addWidget(self.compress)
        self.searchable = searchable_option()
        self.searchable.toggled.connect(self.changed)
        r.addWidget(self.searchable)
        self.bookmarks = bookmark_option()
        self.bookmarks.toggled.connect(self.update_count)
        r.addWidget(self.bookmarks)
        self.quality = spin(85, 100, " %", 1)
        self.quality.setAccessibleName("画质")
        self.dpi = spin(144, 600, " dpi", 36)
        self.dpi.setAccessibleName("清晰度")
        self.res = row("清晰度", self.dpi)
        self.qual = row("画质", self.quality)
        r.addWidget(self.res)
        r.addWidget(self.qual)
        advanced = QWidget()
        tools = box(advanced)
        self.scope = Check("只修改选中页")
        self.scope.setChecked(True)
        tools.addWidget(self.scope)
        self.margin = spin(0, 2000, " 毫米")
        self.margin.setAccessibleName("四边各裁掉的宽度")
        tools.addWidget(row("四边各裁掉", self.margin))
        self.water = QLineEdit()
        self.water.setPlaceholderText("文字水印 · 页面中间")
        tools.addWidget(self.water)
        self.stamp = QLineEdit()
        self.stamp.setReadOnly(True)
        self.stamp.setPlaceholderText("图片水印 · 右下角")
        self.stamp_clear = btn("移除", self.stamp.clear, "link")
        self.stamp_clear.setAccessibleName("移除图片水印")
        self.stamp_clear.hide()
        tools.addWidget(row(self.stamp, btn("选图", self.select_stamp), self.stamp_clear))
        self.note = QLineEdit()
        self.note.setPlaceholderText("添加批注 · 左上角")
        tools.addWidget(self.note)
        self.highlight = QLineEdit()
        self.highlight.setPlaceholderText("输入要标黄的文字")
        tools.addWidget(self.highlight)
        for field in (self.water, self.note, self.highlight):
            field.setClearButtonEnabled(True)
        self.sign = btn("手写签名", self.signature)
        self.clear_sign = btn("移除", self.remove_signature, "link")
        self.clear_sign.setAccessibleName("移除手写签名")
        self.clear_sign.hide()
        tools.addWidget(row(self.sign, self.clear_sign))
        self.advanced = advanced
        self.toggle = fold(r, "裁剪、水印、批注和签名", advanced)
        self.protect = combo(["不设密码", "设置打开密码"])
        self.protect.setAccessibleName("PDF 打开密码设置")
        self.newpw = QLineEdit()
        self.newpw.setEchoMode(QLineEdit.Password)
        self.newpw.setPlaceholderText("请输入新的打开密码")
        r.addWidget(self.protect)
        r.addWidget(self.newpw)
        self.explain = lbl("", "muted", True)
        r.addWidget(self.explain)
        r.addWidget(lbl("保存到", "h2"))
        self.folder = Location(host)
        r.addWidget(row(self.folder, btn("更改", lambda: host.browse(self.folder), "link")))
        self.name = QLineEdit()
        self.name.setAccessibleName("保存文件名")
        self.name.setPlaceholderText("文件名，可留空")
        r.addWidget(self.name)
        r.addStretch()
        self.options = scroll(settings)
        outer.addWidget(self.options, 1)
        self.impact = lbl("", "alert", True)
        outer.addWidget(self.impact)
        self.retarget = btn("改为修改当前选中的页面", self.pin_selection, "link")
        outer.addWidget(self.retarget)
        self.save_btn = btn("保存副本", self.save, "primary")
        outer.addWidget(self.save_btn)
        self.work.add(right, 285)
        lay.addWidget(self.work, 1)
        self.work.hide()
        self.clearbtn.hide()
        self.addbtn.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.full_page)
        for key, fn in [
            ("Delete", self.delete),
            ("Ctrl+G", self.focus_range),
            ("Ctrl+R", self.rotate),
            ("Ctrl+S", self.save),
            ("Ctrl+Z", self.undo),
            ("Ctrl+Y", self.redo),
        ]:
            shortcut = QShortcut(QKeySequence(key), self.pages if key == "Delete" else self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(fn)
        self.history = []
        self.future = []
        self.baseline = None
        self.pw = ""
        self.target.currentIndexChanged.connect(self.target_changed)
        self.protect.currentIndexChanged.connect(self.target_changed)
        self.compress.toggled.connect(self.target_changed)
        for field in (self.water, self.stamp, self.note, self.highlight, self.newpw):
            field.textChanged.connect(self.changed)
        self.margin.valueChanged.connect(self.changed)
        self.scope.toggled.connect(self.pin_selection)
        self.only.toggled.connect(self.dismiss_selection)
        self.only.toggled.connect(self.changed)
        self.target_changed()

    def target_changed(self, *args):
        transition(self.options.viewport(), -4)
        t = PDFOUT[self.target.currentIndex()]
        editing = t in ("pdf", "split")
        text = t in ("docx", "md", "txt")
        self.split.setVisible(t == "split")
        self.ocr.setVisible(text)
        self.compress.setVisible(editing)
        self.searchable.setVisible(editing)
        self.res.setVisible(t in ("png", "jpg", "webp") or (editing and self.compress.isChecked()))
        self.qual.setVisible(t in ("jpg", "webp") or (editing and self.compress.isChecked()))
        self.toggle.setVisible(editing)
        self.advanced.setVisible(editing and self.toggle.isChecked())
        self.protect.setVisible(editing)
        self.newpw.setVisible(editing and self.protect.currentIndex() == 1)
        msg = (
            "扫描件会自动识别，复杂排版可能变化。"
            if text and self.ocr.currentIndex() == 0
            else "适合有边框的表格，暂不支持扫描件。"
            if t == "csv"
            else "只取文档里的图片。要保存整页，请选「每页转成 PNG 图片」。"
            if t == "images"
            else "每页单独保存，文件名自动编号。"
            if t in ("png", "webp", "jpg")
            else ""
        )
        self.explain.setText(msg)
        self.explain.setVisible(bool(msg))
        self.changed()

    def remove_signature(self):
        self.ink = []
        self.sign.setText("手写签名")
        self.changed()

    def modifications(self):
        return dict(
            margin=round(self.margin.value() * 72 / 25.4),
            water=self.water.text(),
            stamp=self.stamp.text(),
            note=self.note.text(),
            highlight=self.highlight.text(),
            ink=self.ink,
        )

    def changed(self, *_):
        self.clear_sign.setVisible(bool(self.ink))
        self.stamp_clear.setVisible(bool(self.stamp.text()))
        self.selected()

    def selection_refs(self):
        # Page numbers change when sorting. Source and original page stay together.
        return {tuple(item.data(Qt.UserRole)[:2]) for item in self.pages.selectedItems()}

    def pin_selection(self):
        self.marked_pages = self.selection_refs() if self.scope.isChecked() else set()
        self.changed()

    def marked(self, entry):
        return not self.scope.isChecked() or tuple(entry.data(Qt.UserRole)[:2]) in self.marked_pages

    def plan(self):
        return [self.pages.item(i).data(Qt.UserRole) for i in range(self.pages.count())]

    def state(self):
        plan = self.plan()
        edits = self.modifications()
        protection = self.protect.currentIndex()
        return (
            tuple(self.paths[i] for i, _, _ in plan),
            plan,
            edits,
            protection,
            self.newpw.text() if protection == 1 else "",
            frozenset(self.marked_pages) if self.scope.isChecked() and any(edits.values()) else None,
        )

    def dirty(self):
        return self.baseline is not None and self.baseline != self.state()

    def snapshot(self):
        return self.plan(), self.pages.currentRow(), [idx.row() for idx in self.pages.selectedIndexes()]

    def checkpoint(self, snapshot=None):
        self.history.append(snapshot or self.snapshot())
        self.history = self.history[-50:]
        self.future.clear()
        self.buttons()

    def buttons(self):
        self.undo_btn.setEnabled(bool(self.history))
        self.redo_btn.setEnabled(bool(self.future))

    def entry(self, i, j, r):
        pm = self.thumbs[i, j].transformed(QTransform().rotate(r))
        entry = QListWidgetItem(QIcon(pm), f"第 {j + 1} 页")
        entry.setToolTip(f"{Path(self.paths[i]).name} · 第 {j + 1} 页")
        entry.setData(Qt.UserRole, [i, j, r])
        return entry

    def restore(self, source, dest):
        if not source:
            return
        dest.append(self.snapshot())
        self.show_plan(*source.pop())

    def show_plan(self, plan, current, selected):
        self.pages.blockSignals(True)
        self.pages.clear()
        for ref in plan:
            self.pages.addItem(self.entry(*ref))
        self.pages.setCurrentRow(current, QItemSelectionModel.NoUpdate)
        for i in selected:
            self.pages.item(i).setSelected(True)
        self.pages.blockSignals(False)
        self.buttons()
        self.selected()

    def reorder(self, plan):
        before = self.snapshot()
        original, focus, selected = before
        if original == plan:
            return
        self.checkpoint(before)
        # Moving a page must also move its selection, focus and pinned edits.
        positions = {tuple(ref[:2]): i for i, ref in enumerate(plan)}
        rows = [positions[tuple(ref[:2])] for ref in original]
        self.show_plan(plan, rows[focus] if focus >= 0 else -1, [rows[i] for i in selected])

    def undo(self):
        self.restore(self.history, self.future)

    def redo(self):
        self.restore(self.future, self.history)

    def select_stamp(self):
        p = QFileDialog.getOpenFileName(self, "图片水印")[0]
        if p:
            self.stamp.setText(p)

    def signature(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("手写签名")
        layout = box(dialog, m=15)
        layout.addWidget(lbl("在下方书写，导出在页面右下角。留空确认可移除签名。", wrap=True))
        canvas = Signature()
        canvas.setFixedWidth(min(440, self.window().width() - 50))
        layout.addWidget(canvas)

        def reset():
            canvas.lines = []
            canvas.update()

        layout.addWidget(
            row(btn("重写", reset), None, btn("取消", dialog.reject), btn("确认", dialog.accept, "primary"))
        )
        if dialog.exec():
            self.ink = [line for line in canvas.lines if len(line) > 1]
            self.sign.setText("重新签名" if self.ink else "手写签名")
            self.changed()

    def remaining(self, replace):
        return MAX_WORKSPACE_PAGES if replace else MAX_WORKSPACE_PAGES - self.pages.count()

    def open(self, paths, replace=False, pw="", data=None):
        if (
            replace
            and self.dirty()
            and not self.host.confirm("这份 PDF 有未保存的更改，放弃后打开新文件吗？")
        ):
            return
        fresh = replace or not self.paths
        if not fresh:
            pw = self.pw
        if data is None:
            data = probe(self, paths, "pdf", pw=pw, remaining=self.remaining(replace))
        if not data:
            return
        if not fresh and self.pw and data["pw"] != self.pw:
            return warn(self, "合并的文件使用不同密码，请分别另存后再合并。")
        if sum(row["count"] for row in data["items"]) > self.remaining(fresh):
            return warn(self, f"一次最多整理 {MAX_WORKSPACE_PAGES} 页，请分批打开。")
        self.pages.blockSignals(True)
        if fresh:
            transition(self, -6)
            self.work.select(1)
            self.page_range.clear()
            self.pages.clear()
            self.paths = []
            self.items = []
            self.history = []
            self.future = []
            self.thumbs = {}
            self.marked_pages.clear()
            self.cached = None
            self.preview_error = None
            self.display_key = None
            self.baseline = None
            self.name.setText(Path(paths[0]).stem + "-整理")
            self.folder.setText(self.host.default())
            for field in (self.water, self.stamp, self.note, self.highlight, self.newpw):
                field.clear()
            self.remove_signature()
            self.margin.setValue(0)
            self.only.setChecked(False)
            self.split.reset()
            self.scope.setChecked(True)
            self.target.setCurrentIndex(0)
            self.ocr.setCurrentIndex(0)
            self.compress.setChecked(False)
            self.searchable.setChecked(False)
            self.bookmarks.setChecked(False)
            self.toggle.setChecked(False)
            self.dpi.setValue(144)
            self.quality.setValue(85)
            self.sheet.zoom = 1
        else:
            self.checkpoint()
        self.pw = data["pw"]
        offset = len(self.paths)
        self.paths += list(paths)
        self.items += data["items"]
        self.protect.blockSignals(True)
        if fresh or (self.pw and self.protect.count() == 2):
            self.protect.clear()
            self.protect.addItems(
                ["保留原密码", "更换打开密码", "移除密码"] if self.pw else ["不设密码", "设置打开密码"]
            )
        self.protect.blockSignals(False)
        for i, item in enumerate(data["items"]):
            for j in range(item["count"]):
                pm = QPixmap()
                pm.loadFromData(data["previews"][f"{i}-{j}"])
                self.thumbs[offset + i, j] = pm
                self.pages.addItem(self.entry(offset + i, j, 0))
        self.work.show()
        self.empty.hide()
        self.count.show()
        self.clearbtn.show()
        self.addbtn.show()
        if fresh:
            self.pages.setCurrentRow(0)
        self.pages.blockSignals(False)
        self.buttons()
        self.target_changed()
        if fresh:
            self.baseline = self.state()

    def show_selection_menu(self):
        menu = QMenu(self.pick_more)
        menu.addAction("奇数页", lambda: self.choose_rows(range(0, self.pages.count(), 2)))
        menu.addAction("偶数页", lambda: self.choose_rows(range(1, self.pages.count(), 2)))
        if len(self.paths) > 1 and self.pages.currentItem():
            source = self.pages.currentItem().data(Qt.UserRole)[0]
            menu.addAction("当前页所属文件的全部页面", lambda: self.choose_rows(
                [i for i in range(self.pages.count()) if self.pages.item(i).data(Qt.UserRole)[0] == source]
            ))
        menu.addSeparator()
        menu.addAction("取消选择", self.pages.clearSelection)
        menu.addSeparator()
        menu.addAction("倒排选中页", self.reverse_selection).setEnabled(len(self.pages.selectedIndexes()) > 1)
        menu.addAction("双面扫描排序…", self.duplex)
        menu.exec(self.pick_more.mapToGlobal(self.pick_more.rect().bottomLeft()))
        menu.deleteLater()

    def duplex(self):
        if self.pages.count() < 2:
            return
        original = self.plan()
        sources = {ref[0] for ref in original}
        if all(self.items[i]["kind"] != "pdf" and self.items[i]["count"] == 1 for i in sources):
            sides = [original]
        else:
            groups = {}
            for ref in original:
                groups.setdefault(ref[0], []).append(ref)
            if len(groups) > 2:
                return self.host.message("请使用一叠单页图片、一份合扫文件，或正面和背面各一个文件。")
            sides = [groups[i] for i in sorted(groups)]
        dialog = DuplexDialog(self, sides)
        if dialog.exec():
            if dialog.thumbs is not self.thumbs or original != self.plan():
                self.host.message("页面列表已变化，未应用排序。请重新打开双面扫描排序。")
            else:
                self.reorder(dialog.plan)
        dialog.deleteLater()

    def reverse_selection(self):
        rows = sorted(idx.row() for idx in self.pages.selectedIndexes())
        plan = self.plan()
        for i, ref in zip(rows, [plan[j] for j in reversed(rows)]):
            plan[i] = ref
        self.reorder(plan)

    def focus_range(self):
        if self.pages.count() > 1:
            self.work.select(0)
            focus_input(self.page_range)

    def select_range(self):
        pages = self.pages
        rows = set()
        for part in self.page_range.text().replace("，", ",").split(","):
            match = re.fullmatch(r"\s*([0-9]{1,4})(?:\s*[-–—]\s*([0-9]{1,4}))?\s*", part)
            if match:
                first, last = int(match[1]), int(match[2] or match[1])
            if not match or not 1 <= first <= last <= pages.count():
                focus_input(self.page_range)
                example = "1-3,5" if pages.count() >= 5 else "1-2"
                self.host.message(f"页码须在 1 到 {pages.count()} 之间，例如 {example}")
                return
            rows.update(range(first - 1, last))
        self.choose_rows(rows)
        if self.page_range.hasFocus():
            pages.setFocus(Qt.ShortcutFocusReason)

    def choose_rows(self, rows):
        if not rows:
            return
        pages = self.pages
        chosen = QItemSelection()
        for i in sorted(rows):
            index = pages.model().index(i, 0)
            chosen.select(index, index)
        pages.selectionModel().select(chosen, QItemSelectionModel.ClearAndSelect)
        pages.setCurrentRow(min(rows), QItemSelectionModel.NoUpdate)
        self.page_range.clear()
        if self.host.notice.isVisible() and not self.host.dismiss.isActive():
            return  # Keep a pending import or cancellation action available.
        count = len(pages.selectedIndexes())
        if self.only.isChecked():
            self.host.message(f"只保存所选的 {count} 页", owner=pages)
        else:
            self.host.message(f"已选 {count} 页", "只保存所选页", lambda: self.only.setChecked(True), owner=pages)

    def dismiss_selection(self):
        if self.host.notice_owner is self.pages:
            self.host.close_notice()

    def invert(self):
        model = self.pages.model()
        inverse = QItemSelection()
        for i in range(self.pages.count()):
            if not self.pages.item(i).isSelected():
                index = model.index(i, 0)
                inverse.select(index, index)
        self.pages.selectionModel().select(inverse, QItemSelectionModel.ClearAndSelect)

    def move(self, d):
        ids = self.pages.selectedIndexes()
        if len(ids) > 1:
            plan = self.plan()
            rows = {idx.row() for idx in ids}
            for i in sorted(rows, reverse=d > 0):
                j = i + d
                if 0 <= j < len(plan) and j not in rows:
                    plan[i], plan[j] = plan[j], plan[i]
                    rows.remove(i)
                    rows.add(j)
            self.reorder(plan)
            return
        if not ids:
            return
        i = ids[0].row()
        if 0 <= i + d < self.pages.count():
            self.checkpoint()
            rect = self.pages.visualItemRect(self.pages.item(i))
            transition(self.pages.viewport(), d * rect.height(), rect)
            self.pages.blockSignals(True)
            item = self.pages.takeItem(i)
            self.pages.insertItem(i + d, item)
            self.pages.setCurrentRow(i + d)
            self.pages.blockSignals(False)
            self.selected()

    def delete(self):
        selected = self.pages.selectedItems()
        if not selected:
            return
        if len(selected) >= self.pages.count():
            return warn(self, "至少保留一页。需要重新开始时，请点「换一份」。")
        self.checkpoint()
        self.pages.blockSignals(True)
        for item in selected:
            self.pages.takeItem(self.pages.row(item))
        self.pages.setCurrentRow(max(0, self.pages.currentRow()))
        self.pages.blockSignals(False)
        self.selected()

    def rotate(self):
        selected = self.pages.selectedItems()
        if not selected:
            return
        self.checkpoint()
        for item in selected:
            i, j, r = item.data(Qt.UserRole)
            r = (r + 90) % 360
            item.setData(Qt.UserRole, [i, j, r])
            item.setIcon(QIcon(self.thumbs[i, j].transformed(QTransform().rotate(r))))
        self.selected()

    def order_changed(self, *_):
        if not self.renumber:
            self.dismiss_selection()
        self.renumber = True

    def update_count(self):
        total = self.pages.count()
        if not total:
            return
        rows = {idx.row() for idx in self.pages.selectedIndexes()}
        n = len(rows)
        changes = any(self.modifications().values())
        scoped = changes and self.scope.isChecked()
        current = self.selection_refs() if scoped else set()
        if not changes:
            self.marked_pages.clear()
        elif scoped and not self.marked_pages:
            self.marked_pages = current
            if total == 1:
                self.marked_pages = {tuple(self.pages.item(0).data(Qt.UserRole)[:2])}
        marked = []
        if scoped or self.renumber:
            if self.renumber:
                self.photo_rows.clear()
                self.tiff_rows.clear()
                self.bookmark_rows.clear()
                self.chapter_rows.clear()
                targets = {
                    (source, page - 1) for source, info in enumerate(self.items)
                    for page in info.get("chapter_pages", ())
                }
            for i in range(total):
                item = self.pages.item(i)
                if scoped and self.marked(item):
                    marked.append(i + 1)
                if self.renumber:
                    index, page, _ = item.data(Qt.UserRole)
                    source = self.items[index]
                    kind = source["kind"]
                    if source.get("has_bookmarks"):
                        self.bookmark_rows.add(i)
                    if (index, page) in targets:
                        self.chapter_rows.add(i)
                    if kind == "tiff":
                        self.tiff_rows.add(i)
                    elif kind != "pdf":
                        self.photo_rows.add(i)
                    title = f"第 {i + 1} 页"
                    if item.text() != title:
                        item.setText(title)
            self.renumber = False
        self.count.setText(f"共 {total} 页" + (f"  ·  已选 {n} 页" if total > 1 else ""))
        self.pick.setVisible(total > 1)
        self.range_bar.setVisible(total > 1)
        self.rotatebtn.setEnabled(bool(n))
        self.movebar.setVisible(total > 1)
        self.up.setEnabled(any(i > 0 and i - 1 not in rows for i in rows))
        self.down.setEnabled(any(i + 1 < total and i + 1 not in rows for i in rows))
        self.removebtn.setVisible(total > 1)
        self.removebtn.setEnabled(0 < n < total)
        self.only.setVisible(total > 1)
        self.scope.setVisible(total > 1)
        self.scope.setText("仅修改指定页" if scoped else "只修改选中页")
        t = PDFOUT[self.target.currentIndex()]
        editing = t in ("pdf", "split")
        only = total > 1 and self.only.isChecked()
        self.bookmarks.setVisible(
            editing and bool(self.bookmark_rows) and (not only or not self.bookmark_rows.isdisjoint(rows))
        )
        self.save_btn.setText(
            f"保存选中的 {n} 页" if only else f"保存全部 {total} 页" if total > 1 else "保存副本"
        )
        pinned = editing and scoped
        included = current & self.marked_pages if only and pinned else self.marked_pages
        outside = only and pinned and not included
        self.retarget.setVisible(pinned and bool(n) and current != self.marked_pages)
        self.retarget.setText(
            f"改为修改第 {min(rows) + 1} 页" if n == 1 else f"改为修改选中的 {n} 页"
        )
        split_ok = True
        if t == "split":
            chapters = None
            if self.chapter_rows:
                # The zero-based position of each chapter is the one-based
                # page number after which the preceding part must end.
                chapters = (
                    [i for i, row in enumerate(sorted(rows)) if row in self.chapter_rows]
                    if only else sorted(self.chapter_rows)
                )
            split_ok = self.split.review(n if only else total, chapters=chapters)
        self.save_btn.setEnabled(split_ok and (not only or bool(n)) and not (pinned and not marked) and not outside)
        warnings = []
        if only and not n:
            warnings.append("请选择要保存的页面。")
        if self.photo_rows and (not only or not self.photo_rows.isdisjoint(rows)):
            warnings.append("图片按 144 dpi 放入，动图只取首帧。")
        if self.tiff_rows and (not only or not self.tiff_rows.isdisjoint(rows)):
            warnings.append("TIFF 按 144 dpi 逐页放入。")
        if self.pw and (not editing or self.protect.currentIndex() == 2):
            warnings.append("保存后无需密码即可打开。")
        if editing and self.searchable.isChecked():
            warnings.append("识别中英文，跳过已有文字的页。")
        if not self.bookmarks.isHidden() and self.bookmarks.isChecked():
            warnings.append("仅保留本份书签。")
        if changes:
            if editing:
                if not pinned:
                    warnings.append("修改会应用到所有保存的页面。")
                elif not marked:
                    warnings.append("没有可修改的页面，请重新选页。")
                elif outside and n:
                    warnings.append("选中的页面没有这些修改。请重新选页，或将修改移到所选页。")
                else:
                    numbers = "、".join(map(str, marked[:5]))
                    desc = f"第 {numbers} 页" if len(marked) <= 5 else f"第 {numbers} 等 {len(marked)} 页"
                    warnings.append(f"仅修改{desc}。" if total > 1 else "修改会保存到副本。")
                    if included != self.marked_pages:
                        warnings.append(f"本次只导出其中 {len(included)} 页的修改。")
                if self.margin.value():
                    warnings.append("裁剪只会隐藏页边内容。")
            else:
                warnings.append("此格式不会保留新增标注和裁剪。")
        self.impact.setText(" ".join(warnings))
        self.impact.setVisible(bool(warnings))
        key = self.config()
        if key and self.display_key != key:
            self.draw_page(key)
        if key and (not self.cached or self.cached[0] != key):
            self.timer.start(240)

    def config(self):
        entry = self.pages.currentItem()
        if not entry:
            return None
        i, j, r = entry.data(Qt.UserRole)
        edit = PDFOUT[self.target.currentIndex()] in ("pdf", "split")
        options = self.modifications() if edit and self.marked(entry) else {}
        if options.get("highlight") and self.searchable.isChecked():
            options["searchable"] = True
        return (i, j, r, options)

    def selected(self, *args):
        self.update_count()
        entry = self.pages.currentItem()
        if not entry:
            return
        i, j, _ = entry.data(Qt.UserRole)
        self.pageinfo.setText(f"第 {self.pages.currentRow() + 1} 页")
        self.pageinfo.setToolTip(f"{Path(self.paths[i]).name} · 原第 {j + 1} 页")

    def full_page(self):
        if self.loading or not self.isVisible():
            return
        key = self.config()
        if not key or (self.cached and self.cached[0] == key):
            return
        from .widgets import Worker

        i, j, r, opts = key
        task = Worker(
            dict(
                paths=[str(self.paths[i])],
                **source_checks([self.items[i]]),
                target="probe",
                options=dict(
                    view="page", page=j, source_count=self.items[i]["count"], pw=self.pw, rotation=r, changes=opts
                ),
            ),
            60,
        )
        self.loading = task
        generation = self.thumbs
        self.preview_error = None
        self.preview_msg.setText("正在更新预览…")

        def done():
            self.loading = None
            if generation is not self.thumbs or self.config() != key:
                if not self.timer.isActive():
                    self.full_page()
                return
            if task.result:
                pm = QPixmap()
                pm.loadFromData(task.result["previews"]["image"])
                self.cached = (key, pm)
                transition(self.sc.viewport())
            else:
                self.preview_error = key, task.error[:48] or "预览未完成"
            self.draw_page(key)

        # Keep the display pixmap, not a reference cycle through its completed worker.
        task.finished.connect(done, Qt.SingleShotConnection)
        task.start()

    def draw_page(self, key):
        i, j, r, _ = key
        previous = self.display_key
        if previous and previous[:3] != key[:3]:
            transition(self.sc.viewport(), -6 if key[:2] > previous[:2] else 6)
        self.display_key = key
        if self.preview_error and self.preview_error[0] == key:
            self.sheet.hide()
            self.preview_msg.setText(self.preview_error[1])
            return
        self.sheet.show()
        if self.cached and self.cached[0] == key:
            pm = self.cached[1]
            self.show_zoom()
        else:
            self.preview_msg.setText("正在更新预览…")
            if self.cached and self.cached[0][:3] == key[:3]:
                pm = self.cached[1]
            else:
                pm = self.thumbs[i, j].transformed(QTransform().rotate(r))
        self.sheet.display(pm)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.heading.layout().setDirection(QBoxLayout.TopToBottom if self.width() <= 465 else QBoxLayout.LeftToRight)

    def show_zoom(self):
        zoom = self.sheet.zoom
        self.preview_msg.setText("当前页预览" if zoom == 1 else f"预览 · {zoom:.0%}")

    def scale(self, factor):
        self.sheet.scale(factor)
        if self.cached and self.cached[0] == self.display_key:
            self.show_zoom()

    def save(self):
        if not self.paths or not self.save_btn.isEnabled():
            return
        t = PDFOUT[self.target.currentIndex()]
        edits = self.modifications()
        only = self.pages.count() > 1 and self.only.isChecked()
        pages = []
        scope = [] if t in ("pdf", "split") and self.scope.isChecked() and any(edits.values()) else None
        sources = {}
        for i in range(self.pages.count()):
            entry = self.pages.item(i)
            if only and not entry.isSelected():
                continue
            # Only reopen and validate documents contributing to this export.
            source, page, rotation = entry.data(Qt.UserRole)
            if scope is not None and (source, page) in self.marked_pages:
                scope.append(len(pages))
            pages.append([sources.setdefault(source, len(sources)), page, rotation])
        opts = dict(
            pages=pages,
            pw=self.pw,
            dpi=self.dpi.value(),
            quality=self.quality.value(),
            ocr=[1, 0, 2][self.ocr.currentIndex()],
        )
        if t in ("pdf", "split"):
            if t == "split":
                opts.update(self.split.options())
            if self.protect.currentIndex() == 1 and not self.newpw.text():
                self.work.select(2)
                self.newpw.setFocus()
                self.newpw.setPlaceholderText("请先输入新的打开密码")
                return
            if self.protect.currentIndex() == 2 and not self.host.confirm(
                "新文件将不再需要密码，确定移除保护吗？"
            ):
                return
            opts.update(
                **edits,
                newpw=[self.pw, self.newpw.text(), ""][self.protect.currentIndex()],
                scope=scope,
                compress=self.compress.isChecked(),
                searchable=self.searchable.isChecked(),
                bookmarks=self.bookmarks.isChecked() and not self.bookmarks.isHidden(),
            )
        state = self.state()

        def mark_saved():
            if t == "pdf" and len(pages) == len(state[1]) and self.state() == state:
                self.baseline = state

        self.host.enqueue(
            [
                self.host.job(
                    [self.items[i] for i in sources],
                    t,
                    opts,
                    output_stem(self.name.text(), t) or Path(self.paths[0]).stem + "-整理",
                    self.folder.text(),
                )
            ],
            saved=mark_saved,
        )
