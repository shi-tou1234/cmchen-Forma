"""Forma desktop shell and serial task queue."""

import json
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QSettings, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from .core import (
    DATA,
    DOCS,
    IMAGE,
    RASTER,
    TESS,
    choices,
    destination,
    label,
    local,
    office,
    safe_name,
    size,
)
from .editor import Editor
from .pdfview import PDFView
from .widgets import (
    Location,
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
    probe,
    row,
    scroll,
    spin,
    symbol,
    theme,
    warn,
)


def table(headers, stretch):
    w = QTableWidget(0, len(headers))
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
    w.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    return w


def fill(w, index, values, tips=None):
    if index == w.rowCount():
        w.insertRow(index)
    for col, value in enumerate(values):
        item = QTableWidgetItem(value)
        item.setToolTip(tips[col] if tips else value)
        w.setItem(index, col, item)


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


class Convert(QWidget):
    def __init__(self, host, docs=False):
        super().__init__()
        self.host = host
        self.docs = docs
        self.mode = "doc" if docs else "convert"
        self.items = []
        self.outputs = []
        self.last_removed = None
        self.intent = None
        self.whole_target = None
        self.title = lbl("转换文档" if docs else "文件转换", "title")
        self.add = btn("添加文件", lambda: host.choose(self.mode), pic="plus")
        self.summary = lbl("", "muted")
        self.restore = btn("撤销移除", self.restore_files, "link", "undo")
        self.restore.hide()
        layout = box(self, g=19)
        layout.addWidget(row(self.title, None, self.restore, self.summary, self.add))
        self.empty = host.drop(
            "拖入要转换的文档" if docs else "把文件拖到这里",
            "支持 Word、Excel、演示文稿和文本文件" if docs else "图片、PDF、办公文档都可以，一次能选多个",
            self.mode,
        )
        layout.addWidget(self.empty, 5)
        self.quick = QWidget()
        q = box(self.quick, g=12)
        q.addWidget(lbl("常用操作", "h2"))
        cards = QWidget()
        grid = box(cards, True, g=12)
        actions = (
            [
                ("转成 PDF", "保留文档排版", "pdf", "pdf"),
                ("转成 Word", "方便继续编辑", "doc", "docx"),
                ("提取文字", "保存为纯文本", "text", "txt"),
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
            inside.addWidget(symbol(key, fg, bg, 42))
            details = QWidget()
            d = box(details, g=4)
            d.addWidget(lbl(name, "h2"))
            d.addWidget(lbl(sub, "muted", True))
            inside.addWidget(details, 1)
            inside.addWidget(lbl("›", "big"))
            c.setMinimumHeight(92)
            c.setCursor(Qt.PointingHandCursor)
            for child in c.findChildren(QWidget):
                child.setAttribute(Qt.WA_TransparentForMouseEvents)
            c.mouseReleaseEvent = lambda e, a=action: self.quick_open(a)
            grid.addWidget(c, 1)
        q.addWidget(cards)
        layout.addWidget(self.quick)
        self.work = QWidget()
        body = box(self.work, True, g=17)
        mid = QWidget()
        left = box(mid, g=12)
        self.table = table(["文件", "内容", "大小"], [0, 112, 88])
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
        self.file_title = lbl("", "h2")
        self.file_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.file_desc = lbl("", "muted")
        self.cover.setCursor(Qt.PointingHandCursor)
        self.cover.mouseReleaseEvent = lambda e: self.inspect(0)
        single.addWidget(self.cover, 1)
        single.addWidget(self.file_title)
        single.addWidget(self.file_desc)
        left.addWidget(self.card, 1)
        self.inspectbtn = btn("预览", self.inspect)
        self.up = btn("上移", lambda: self.move(-1))
        self.down = btn("下移", lambda: self.move(1))
        self.removebtn = btn("移出列表", self.remove, "quiet")
        left.addWidget(row(self.inspectbtn, None, self.up, self.down, self.removebtn))
        self.hint = lbl("", "alert", True)
        left.addWidget(self.hint)
        body.addWidget(mid, 1)
        side, r = panel(15, g=10)
        content = QWidget()
        props = box(content, g=10)
        props.addWidget(lbl("想要什么结果？", "h2"))
        self.target = combo([])
        self.target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target.currentIndexChanged.connect(self.change)
        props.addWidget(self.target)
        self.msg = lbl("", "muted", True)
        props.addWidget(self.msg)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("输入这份 PDF 的打开密码")
        self.password.setClearButtonEnabled(True)
        props.addWidget(self.password)
        self.ocr = combo(["自动识别扫描页中的文字", "只读取能选中的文字", "重新识别每一页"])
        props.addWidget(self.ocr)
        self.direction = combo(["上下拼接", "左右拼接"])
        props.addWidget(self.direction)
        self.duration = spin(300, 60000, " 毫秒", 20)
        self.frame = row("每张停留", self.duration)
        props.addWidget(self.frame)
        self.kb = spin(0, 999999, " KB")
        self.kb.setSpecialValueText("自动")
        self.limit = row("每张不超过", self.kb)
        props.addWidget(self.limit)
        self.compress = QCheckBox("减小 PDF 大小")
        self.compress.toggled.connect(self.change)
        props.addWidget(self.compress)
        props.addSpacing(3)
        props.addWidget(lbl("保存到", "h2"))
        self.folder = Location(host)
        props.addWidget(row(self.folder, btn("更改", lambda: host.browse(self.folder), "link")))
        self.name = QLineEdit()
        self.name.setClearButtonEnabled(True)
        props.addWidget(self.name)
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
        self.keep = QCheckBox("保持原图比例")
        self.keep.setChecked(True)
        a.addWidget(self.keep)
        self.quality = spin(88, 100, " %", 1)
        self.qual = row("画质", self.quality)
        a.addWidget(self.qual)
        self.dpi = spin(144, 600, " dpi", 36)
        self.res = row("清晰度", self.dpi)
        a.addWidget(self.res)
        self.strip = QCheckBox("移除拍摄时间、位置等信息")
        self.strip.setChecked(True)
        self.cut = QCheckBox("去掉与左上角相同的底色")
        a.addWidget(self.strip)
        a.addWidget(self.cut)
        self.more = more
        self.toggle = fold(props, "更多选项", more)
        self.reset = btn("恢复默认", self.defaults, "link")
        a.addWidget(self.reset)
        props.addStretch()
        r.addWidget(scroll(content), 1)
        self.review = lbl("", "muted", True)
        r.addWidget(self.review)
        self.start = btn("保存", self.submit, "primary")
        r.addWidget(self.start)
        side.setFixedWidth(300)
        body.addWidget(side)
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

    def defaults(self):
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
        self.dpi.setValue(144)
        self.ocr.setCurrentIndex(0)
        self.direction.setCurrentIndex(0)
        self.toggle.setChecked(False)
        self.review_options()

    def quick_open(self, action):
        paths = self.host.files()
        if paths:
            self.host.read_files(self, paths, action)

    def open(self, paths):
        data = probe(self, paths, cover=True)
        if data:
            self.loaded(data)

    def loaded(self, data, action=None):
        valid = []
        errors = []
        for item in data["items"]:
            if "error" in item:
                errors.append(Path(item["path"]).name + " · " + item["error"])
            else:
                valid.append(item)
        if not valid:
            if errors:
                self.host.message(errors[0], details="\n".join(errors))
            return
        if self.docs and any(it["kind"] not in DOCS for it in valid):
            self.host.goto(0)
            self.host.home.loaded(data, action)
            self.host.message("包含图片或 PDF，已一起放到文件转换页。")
            return
        if not self.items:
            self.intent = action
            self.defaults()
            self.folder.setText(self.host.default())
        if len(valid) == 1:
            valid[0]["cover"] = data.get("previews", {}).get("cover")
        if not self.items:
            self.whole_target = None
        self.items.extend(valid)
        self.last_removed = None
        self.refresh()
        if action and action != "compress" and action not in self.outputs:
            self.host.message("这些文件无法直接完成此操作，已列出可以保存的格式。")
        if errors:
            self.host.message(f"{len(errors)} 个文件未能打开", details="\n".join(errors))

    def refresh(self, focus=None):
        n = len(self.items)
        self.work.setVisible(n > 0)
        self.add.setVisible(n > 0)
        self.empty.setVisible(n == 0)
        self.quick.setVisible(n == 0)
        self.restore.setVisible(self.last_removed is not None)
        self.summary.setText(
            f"{n} 个文件  ·  " + size(sum(item["bytes"] for item in self.items)) if n else ""
        )
        self.card.setVisible(n == 1)
        self.table.setVisible(n > 1)
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for i, item in enumerate(self.items):
            p = Path(item["path"])
            k = item["kind"]
            info = k.upper()
            if item.get("locked"):
                info = "有密码"
            elif item.get("count"):
                info = f"{item['count']} 页"
            elif item.get("dims"):
                info = " × ".join(map(str, item["dims"]))
            expected = {"jpeg": "jpg", "tif": "tiff", "heif": "heic", "htm": "html", "markdown": "md"}.get(
                p.suffix[1:].lower(), p.suffix[1:].lower()
            )
            if expected != k and k != "raw":
                info = "实际为 " + k.upper()
            fill(
                self.table, i, [p.name, info, size(item["bytes"])], [str(p), k.upper(), size(item["bytes"])]
            )
            key, color = (
                ("image", "#259177")
                if k in IMAGE
                else ("pdf", "#cd7156")
                if k == "pdf"
                else ("doc", "#517aba")
            )
            self.table.item(i, 0).setIcon(icon(key, color))
            if n == 1:
                self.file_title.setText(p.name)
                self.file_title.setToolTip(p.name)
                self.file_desc.setText(
                    "   ·   ".join(dict.fromkeys([k.upper(), info, size(item["bytes"])]))
                )
                self.cover.show_picture(item.get("cover"))
                if self.cover.original.isNull():
                    self.cover.setPixmap(
                        icon("lock" if item.get("locked") else key, color, 74).pixmap(74, 74)
                    )
        if focus is not None:
            self.table.selectRow(focus)
        self.table.blockSignals(False)
        if not n:
            self.password.clear()
            self.target.clear()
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
        self.outputs = choices(kinds)
        self.target.blockSignals(True)
        self.target.clear()
        for t in self.outputs:
            self.target.addItem(destination(t, kinds), t)
        default = self.intent or (self.whole_target if len(active) == len(self.items) else None) or previous
        if self.intent == "compress" and all(k in IMAGE for k in kinds):
            default = "webp" if any(i.get("alpha") for i in active) else "jpg"
            if any(i.get("animated") for i in active):
                default = "gif"
            self.quality.setValue(78)
        elif default not in self.outputs:
            if len(kinds) == 1 and kinds[0] == "png" and not active[0].get("alpha"):
                default = "jpg"
            elif len(kinds) == 1 and kinds[0] == "gif":
                default = "gif"
            elif kinds == ["pdf"]:
                default = "docx"
        if default in self.outputs:
            self.target.setCurrentIndex(self.outputs.index(default))
        self.intent = None
        self.target.blockSignals(False)
        self.change()

    def change(self, *args):
        if not self.items:
            return
        active = self.current_items()
        ids = self.indices()
        total = len(self.items)
        n = len(active)
        subset = n < total
        t = self.target.currentData()
        if not subset:
            self.whole_target = t
        kinds = {i["kind"] for i in active}
        imgs = kinds <= set(IMAGE)
        pdf = kinds == {"pdf"}
        group = t in ("merge", "join", "animate")
        editing = pdf and t in ("pdf", "merge", "split")
        self.start.setEnabled(bool(t))
        self.scope.setText(f"已选 {n} 个文件" if subset else "待处理文件")
        self.allbtn.setVisible(subset)
        self.removebtn.setVisible(bool(ids) and subset)
        self.clearbtn.setVisible(not subset)
        self.clearbtn.setText("移出文件" if total == 1 else "清空列表")
        self.up.setVisible(total > 1 and len(ids) == 1)
        self.down.setVisible(total > 1 and len(ids) == 1)
        self.up.setEnabled(bool(ids) and ids[0] > 0)
        self.down.setEnabled(bool(ids) and ids[0] < total - 1)
        self.inspectbtn.setVisible(pdf or n == 1)
        self.password.setPlaceholderText("输入打开密码" if n == 1 else "输入这些 PDF 共用的密码")
        self.inspectbtn.setText("编辑图片" if imgs else "整理 PDF 页面" if pdf else "预览文档")
        self.name.setPlaceholderText("文件名，可留空" if group or n == 1 else "统一命名，可留空")
        locked = any(i.get("locked") for i in active)
        self.password.setVisible(locked)
        self.ocr.setVisible(pdf and t in ("txt", "md", "docx"))
        self.frame.setVisible(t == "animate")
        self.direction.setVisible(t == "join")
        self.dims.setVisible(imgs)
        self.keep.setVisible(imgs)
        lossy = t in ("jpg", "webp", "heic", "heif", "avif")
        pdfout = (pdf or imgs) and t in ("pdf", "merge", "split")
        self.compress.setVisible(pdfout)
        self.qual.setVisible(lossy or (pdfout and self.compress.isChecked()))
        self.res.setVisible((pdfout and (imgs or self.compress.isChecked())) or (not imgs and t in RASTER))
        self.strip.setVisible(imgs and t in ("jpg", "png", "webp", "avif", "heic", "heif", "tiff"))
        self.cut.setVisible(imgs and t in ("png", "webp", "avif", "tiff", "ico", "gif", "join"))
        self.limit.setVisible(imgs and lossy)
        has = any(not w.isHidden() for w in (self.dims, self.qual, self.res, self.strip))
        self.toggle.setVisible(has)
        self.more.setVisible(has and self.toggle.isChecked())
        if not t:
            msg = "请先选择同类文件，或到设置查看哪些功能可用。"
        elif group:
            msg = f"按列表顺序把 {n} 个文件合在一起。"
        elif t in ("split", "frames", "images") or (not imgs and t in RASTER):
            msg = "自动按顺序编号，分别保存。"
        elif t == "docx" and pdf:
            msg = "文字可以编辑，复杂排版可能变化。"
        elif t == "csv" and pdf:
            msg = "适合有边框的表格，暂不支持扫描件。"
        elif t == "csv":
            msg = "只保留第一张表中的内容。"
        elif n > 1:
            msg = f"分别保存 {n} 个文件。"
        else:
            msg = ""
        self.msg.setText(msg)
        self.msg.setVisible(bool(msg))
        warnings = []
        if locked:
            warnings.append(
                "保留原密码。需要去掉密码，可在整理页面时选择。"
                if editing
                else "转换后的文件不再需要密码。"
            )
        if imgs and t in ("jpg", "bmp") and any(i.get("alpha") for i in active):
            warnings.append("透明区域会变白，选 PNG 可保留透明背景。")
        if imgs and any(i.get("animated") for i in active) and t not in ("frames", "gif"):
            warnings.append("动图只会保留第一帧。")
        if self.password.isHidden():
            self.password.clear()
        self.hint.setText(" ".join(warnings))
        self.hint.setVisible(bool(warnings))
        action = (
            "合并" if t == "merge" else "拼接" if t == "join" else "制作动图" if t == "animate" else "保存"
        )
        self.start.setText(
            f"{action}选中的 {n} 个文件" if subset else f"{action}全部 {n} 个文件" if n > 1 else "保存副本"
        )
        self.review_options()

    def review_options(self, *_):
        if not self.items:
            return
        hints = []
        if not self.dims.isHidden() and (self.width.value() or self.height.value()):
            hints.append(f"{self.width.value() or '自动'} × {self.height.value() or '自动'}")
        if not self.cut.isHidden() and self.cut.isChecked():
            hints.append("去背景")
        if not self.qual.isHidden() and self.quality.value() != 88:
            hints.append(f"画质 {self.quality.value()}%")
        if not self.strip.isHidden() and not self.strip.isChecked():
            hints.append("保留拍摄信息")
        if not self.res.isHidden() and self.dpi.value() != 144:
            hints.append(f"{self.dpi.value()} dpi")
        self.review.setText("  ·  ".join(hints) if hints else "保留原文件，重名自动编号")

    def clear(self):
        self.last_removed = self.items.copy()
        self.items.clear()
        self.refresh()

    def restore_files(self):
        if self.last_removed is not None:
            self.items = self.last_removed
            self.last_removed = None
            self.refresh()

    def remove(self):
        self.last_removed = self.items.copy()
        for i in reversed(self.indices()):
            self.items.pop(i)
        self.refresh()

    def move(self, d):
        i = self.table.currentRow()
        if i >= 0 and 0 <= i + d < len(self.items):
            self.items.insert(i + d, self.items.pop(i))
            self.refresh()

    def inspect(self, index=None):
        active = [self.items[index]] if index is not None else self.current_items()
        if not active:
            return
        item = active[0]
        if item["kind"] in IMAGE:
            self.host.import_paths([item["path"]], "image")
        elif item["kind"] == "pdf":
            self.host.import_paths(
                [it["path"] for it in active if it["kind"] == "pdf"], "pdf", True, self.password.text()
            )
        else:
            preview(self, item["path"])

    def submit(self):
        t = self.target.currentData()
        if not t:
            return
        if not self.password.isHidden() and not self.password.text():
            self.password.setFocus()
            self.password.setPlaceholderText("请先输入打开密码")
            return
        opts = dict(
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
            ocr=[1, 0, 2][self.ocr.currentIndex()] if not self.ocr.isHidden() else 0,
            pw=self.password.text() if not self.password.isHidden() else "",
        )
        active = self.current_items()
        groups = [active] if t in ("merge", "animate", "join") else [[i] for i in active]
        jobs = []
        for idx, group in enumerate(groups):
            name = self.name.text().strip()
            if name and len(groups) > 1:
                name += f"-{idx + 1:03}"
            if not name:
                name = Path(group[0]["path"]).stem + ("-合成" if len(group) > 1 else "")
            params = opts.copy()
            if not any(x.get("locked") for x in group):
                params["pw"] = ""
            if t in ("pdf", "merge", "split") and params["pw"]:
                params["newpw"] = params["pw"]
            jobs.append(self.host.job(group, t, params, name, self.folder.text()))
        self.host.enqueue(jobs)


class Tasks(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.rows = []
        self.running = None
        self.worker = None
        layout = box(self, g=14)
        self.summary = lbl("", "muted")
        self.clearbtn = btn("清除记录", self.clear, "quiet")
        layout.addWidget(row(lbl("处理记录", "title"), None, self.summary, self.clearbtn))
        self.empty, info = panel(20, g=10)
        info.addStretch()
        info.addWidget(symbol("tasks", size=54), 0, Qt.AlignHCenter)
        info.addWidget(lbl("还没有处理记录", "big"), 0, Qt.AlignHCenter)
        info.addWidget(
            lbl("文件保存后，可以在这里预览、打开文件夹或一起打包。", "muted"), 0, Qt.AlignHCenter
        )
        info.addSpacing(8)
        info.addWidget(btn("选择文件", lambda: host.choose("convert"), "primary"), 0, Qt.AlignHCenter)
        info.addStretch()
        layout.addWidget(self.empty, 1)
        self.table = table(["文件", "进度", "处理前 → 处理后", "说明"], [0, 112, 174, 0])
        self.table.itemDoubleClicked.connect(lambda _: self.show_result())
        self.table.itemSelectionChanged.connect(self.selection)
        layout.addWidget(self.table, 1)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(7)
        self.progress.valueChanged.connect(lambda _: self.host.queue_status())
        self.progress.hide()
        layout.addWidget(self.progress)
        self.detail = lbl("还没有任务。转换完成后可双击预览或选择多项打包。", "muted", True)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.detail)
        self.cancelbtn = btn("取消", self.cancel)
        self.retrybtn = btn("重试", self.retry)
        self.previewbtn = btn("预览", self.show_result)
        self.folderbtn = btn("所在目录", self.folder)
        self.zipbtn = btn("打包所选为 ZIP", self.pack, "primary")
        self.folderbtn.setText("打开文件夹")
        self.zipbtn.setText("打包保存")
        self.actions = row(
            self.cancelbtn, self.retrybtn, None, self.previewbtn, self.folderbtn, self.zipbtn
        )
        layout.addWidget(self.actions)
        self.undo_rows = []
        self.selection()
        try:
            history = json.loads(host.settings.value("history", "[]"))
        except (ValueError, TypeError):
            history = []
        for r in history:
            self.add(r)

    def persist(self):
        if self.host.settings.value("remember", True, type=bool):
            records = [
                {k: r[k] for k in ("title", "state", "before", "after", "note", "paths")}
                for r in self.rows
                if r["state"] == "已完成"
            ]
            self.host.settings.setValue("history", json.dumps(records[-60:], ensure_ascii=False))
        else:
            self.host.settings.remove("history")

    def clear(self):
        self.undo_rows = [r for r in self.rows if r["state"] not in ("等待中", "转换中")]
        self.rows = [r for r in self.rows if r["state"] in ("等待中", "转换中")]
        self.host.message("已清除记录，文件仍在原处", "撤销", self.restore_history)
        self.table.setRowCount(0)
        for i in range(len(self.rows)):
            self.refresh(i)
        self.persist()
        self.selection()

    def restore_history(self):
        self.rows = self.undo_rows + self.rows
        self.undo_rows = []
        self.table.setRowCount(0)
        for i in range(len(self.rows)):
            self.refresh(i)
        self.persist()

    def selected(self):
        return sorted(i.row() for i in self.table.selectionModel().selectedRows())

    def selection(self):
        selected = [self.rows[i] for i in self.selected() if i < len(self.rows)]
        good = [r for r in selected if r.get("paths")]
        self.cancelbtn.setEnabled(any(r["state"] in ("转换中", "等待中") for r in selected))
        self.retrybtn.setEnabled(any(r["state"] in ("失败", "已取消") and r.get("job") for r in selected))
        self.previewbtn.setEnabled(len(good) == 1)
        self.folderbtn.setEnabled(len(good) == 1)
        self.zipbtn.setEnabled(bool(good))
        for button in (self.cancelbtn, self.retrybtn, self.folderbtn, self.previewbtn, self.zipbtn):
            button.setVisible(button.isEnabled())
        self.table.setVisible(bool(self.rows))
        self.empty.setVisible(not self.rows)
        self.actions.setVisible(bool(selected))
        self.clearbtn.setVisible(any(r["state"] not in ("等待中", "转换中") for r in self.rows))
        self.summary.setVisible(bool(self.rows))
        self.detail.setVisible(bool(self.rows))
        self.progress.setVisible(any(r["state"] == "转换中" for r in self.rows))
        if selected:
            r = selected[0]
            paths = r.get("paths", [])
            self.detail.setText(
                f"已选 {len(selected)} 项    "
                + r["note"][:280]
                + (f"\n{len(paths)} 个文件 · {paths[0]}" if paths else "")
            )
        else:
            self.detail.setText("双击已完成任务预览，按 Ctrl 或 Shift 多选后可打包。")

    def refresh(self, i):
        r = self.rows[i]
        sizes = size(r["before"]) + (" → " + size(r["after"]) if r.get("after") else "")
        fill(self.table, i, [r["title"], r["state"], sizes, r["note"]])
        active = sum(x["state"] in ("转换中", "等待中") for x in self.rows)
        self.summary.setText((f"正在处理 {active} 项  ·  " if active else "") + f"{len(self.rows)} 条记录")
        self.host.nav[4].setText("  处理记录" + (f"  {active}" if active else ""))
        self.selection()

    def add(self, r):
        self.rows.append(r)
        self.refresh(len(self.rows) - 1)

    def next(self):
        if self.running is not None:
            return
        self.running = next((r for r in self.rows if r["state"] == "等待中"), None)
        if self.running is None:
            return
        r = self.running
        r["state"] = "转换中"
        r["note"] = "正在本机处理"
        self.refresh(self.rows.index(r))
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
                self.refresh(i)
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
                self.refresh(i)
        self.next()

    def restart(self, record):
        if record in self.rows and record["state"] == "已取消":
            record.update(state="等待中", note="")
            self.refresh(self.rows.index(record))
            self.next()

    def chosen(self):
        return next((self.rows[i] for i in self.selected() if self.rows[i].get("paths")), None)

    def show_result(self):
        r = self.chosen()
        if not r:
            return
        paths = r["paths"]
        path = paths[0]
        if len(paths) > 1:
            name, ok = QInputDialog.getItem(
                self, "预览", "选择文件", [Path(p).name for p in paths], 0, False
            )
            if not ok:
                return
            path = next(p for p in paths if Path(p).name == name)
        if not Path(path).exists():
            return warn(self, "文件已移动或不存在")
        preview(self, path, r.get("job", {}).get("options", {}).get("newpw", ""))

    def folder(self):
        if r := self.chosen():
            open_folder(r["paths"][0])

    def pack(self):
        files = [p for i in self.selected() for p in self.rows[i].get("paths", []) if Path(p).is_file()]
        if not files:
            return warn(self, "结果文件已不存在")
        self.host.submit_dialog(
            [
                {"path": p, "bytes": Path(p).stat().st_size, "mtime": Path(p).stat().st_mtime_ns}
                for p in files
            ],
            "pack",
            {},
            "Forma-结果",
        )


class Window(QMainWindow):
    def __init__(self, settings=None):
        super().__init__()
        self.settings = settings or QSettings(QSettings.IniFormat, QSettings.UserScope, "Forma", "Forma")
        self.temp = tempfile.TemporaryDirectory(prefix="forma-editor-", ignore_cleanup_errors=True)
        self.setWindowTitle("Forma  ·  文件处理")
        self.setWindowIcon(QIcon(str(DATA / "forma.svg")))
        self.setAcceptDrops(True)
        self.resize(1160, 760)
        self.setMinimumSize(940, 610)
        root = QWidget()
        self.setCentralWidget(root)
        root.setObjectName("page")
        shell = box(root, True, g=0)
        rail, menu = panel(m=13, g=7, kind="rail")
        rail.setFixedWidth(184)
        shell.addWidget(rail)
        logo = lbl("")
        logo.setPixmap(self.windowIcon().pixmap(35, 35))
        menu.addSpacing(13)
        menu.addWidget(row(logo, lbl("Forma", "brand"), None, g=11))
        menu.addSpacing(21)
        menu.addWidget(lbl("工具", "small"))
        self.stack = QStackedWidget()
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
                menu.addSpacing(15)
                menu.addWidget(lbl("我的文件", "small"))
            if i == 5:
                menu.addStretch()
            b = btn("  " + t, lambda idx=i: self.goto(idx), "nav", key)
            b.setCheckable(True)
            b.setIconSize(QSize(19, 19))
            b.setShortcut("Ctrl+" + str(i + 1))
            b.setToolTip("Ctrl+" + str(i + 1))
            self.group.addButton(b)
            menu.addWidget(b)
            self.nav.append(b)
        menu.addSpacing(5)
        mark = lbl("")
        mark.setPixmap(icon("lock").pixmap(16, 16))
        menu.addWidget(row(mark, lbl("文件只在本机处理", "muted"), None))
        menu.addSpacing(5)
        stage = QWidget()
        content = box(stage, g=0)
        content.addWidget(self.stack, 1)
        self.reader = None
        self.notice, notice = panel(8, True, g=10, kind="notice")
        self.notice_label = lbl("", "", True)
        self.notice_action = btn("", self.activate_notice, "link")
        self.notice_fn = None
        notice.addWidget(self.notice_label, 1)
        notice.addWidget(self.notice_action)
        notice.addWidget(btn("关闭", self.notice.hide, "quiet"))
        self.dismiss = QTimer(self)
        self.dismiss.setSingleShot(True)
        self.dismiss.timeout.connect(self.notice.hide)
        self.notice.hide()
        self.status, status = panel(7, True, g=12, kind="notice")
        self.status_text = lbl("")
        self.status_progress = QProgressBar()
        self.status_progress.setFixedHeight(6)
        self.status_progress.setTextVisible(False)
        status.addWidget(self.status_text)
        status.addWidget(self.status_progress, 1)
        status.addWidget(btn("查看进度", lambda: self.goto(4), "link"))
        status.addWidget(btn("取消当前任务", self.stop_current, "quiet"))
        self.status.hide()
        content.addWidget(self.status)
        content.addWidget(self.notice)
        shell.addWidget(stage, 1)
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
        theme(self.dark.currentIndex() == 1)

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
        hist = QCheckBox("记住最近 60 条保存记录")
        hist.setToolTip("只记录结果路径和大小，不保存密码。关闭后会移除已保存的历史记录。")
        hist.setChecked(self.settings.value("remember", True, type=bool))
        hist.toggled.connect(self.remember)
        r.addWidget(hist)
        lay.addWidget(card)
        card, r = panel(22, g=14)
        r.addWidget(lbl("本机功能", "h2"))
        missing = []
        features = [
            ("图片和 PDF", True),
            ("手机照片", "heic" in RASTER),
            ("扫描件文字识别", all((TESS / (k + ".traineddata")).exists() for k in ("chi_sim", "eng"))),
            ("办公文档转换", bool(office())),
        ]
        for name, available in features:
            r.addWidget(
                row(name, None, lbl("可用" if available else "未安装", "badge" if available else "alert"))
            )
            if not available:
                missing.append(name)
        if missing:
            r.addWidget(lbl("需要以上缺少的功能时，请解压完整版并保留同级文件夹。", "muted", True))
        other = QWidget()
        advanced = box(other, g=12)
        self.timeout = spin(self.settings.value("timeout", 300, type=int), 3600, " 秒", 10)
        self.timeout.valueChanged.connect(lambda v: self.settings.setValue("timeout", v))
        advanced.addWidget(row("单个任务最长等待", None, self.timeout))
        advanced.addWidget(lbl("文档转换程序  " + str(office() or "未找到 LibreOffice"), "muted", True))
        advanced.addWidget(
            lbl("Ctrl + O  选择文件     Ctrl + 1 至 6  切换页面     Ctrl + S  保存编辑结果", "muted", True)
        )
        fold(r, "更多设置与快捷键", other)
        lay.addWidget(card)
        lay.addWidget(lbl("Forma 1.1   ·   只在本机处理文件，不会覆盖原件。", "muted"))
        lay.addStretch()
        return scroll(page)

    def remember(self, v):
        self.settings.setValue("remember", v)
        self.tasks.persist()

    def change_dir(self):
        if self.dir.text().strip():
            self.settings.setValue("folder", self.dir.text())
            self.home.folder.setText(self.dir.text())
            self.docs.folder.setText(self.dir.text())
            self.pdf.folder.setText(self.dir.text())

    def set_theme(self, i):
        self.settings.setValue("dark", i)
        theme(i == 1)

    def browse(self, w):
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录", w.text())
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
        self.stack.setCurrentIndex(i)
        self.nav[i].setChecked(True)
        if i == 2 and self.pdf.pages.count():
            self.pdf.selected()

    def drop(self, title, sub, mode):
        w, lay = panel(14, g=8, kind="drop")
        lay.addStretch()
        art = lbl("")
        art.setPixmap(QIcon(str(DATA / "files.svg")).pixmap(176, 106))
        lay.addWidget(art, 0, Qt.AlignHCenter)
        lay.addSpacing(5)
        lay.addWidget(lbl(title, "hero"), 0, Qt.AlignHCenter)
        line = lbl(sub, "guide", True)
        line.setAlignment(Qt.AlignCenter)
        lay.addWidget(line)
        lay.addSpacing(13)
        choose = btn("  选择文件  ", lambda: self.choose(mode), "primary")
        choose.setMinimumWidth(148)
        lay.addWidget(choose, 0, Qt.AlignHCenter)
        lay.addWidget(lbl("或按 Ctrl + O", "muted"), 0, Qt.AlignHCenter)
        lay.addStretch()
        w.setCursor(Qt.PointingHandCursor)
        w.mouseReleaseEvent = lambda e: self.choose(mode) if e.button() == Qt.LeftButton else None
        return w

    def read_files(self, page, paths, action=None, replace=False, pw=""):
        if self.reader:
            self.message("正在读取上一批文件。", "取消读取", self.reader.stop.set, timeout=0)
            return
        mode = "pdf" if page is self.pdf else "image" if page is self.editor else ""
        if mode == "pdf" and not replace and page.pw:
            pw = page.pw
        files = paths[:1] if mode == "image" else paths
        task = Worker(
            dict(
                target="probe",
                paths=list(map(str, files)),
                options={"cover": not mode, "view": mode, "pw": pw},
            ),
            180,
        )
        self.reader = task
        self.message(f"正在读取 {len(files)} 个文件…", "取消", task.stop.set, timeout=0)

        def ask_password():
            password, ok = QInputDialog.getText(
                self, "打开 PDF", "请输入这份文件的打开密码", QLineEdit.Password
            )
            if ok and password:
                self.read_files(page, paths, action, replace, password)

        def done():
            self.reader = None
            self.notice.hide()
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

        task.finished.connect(done)
        task.start()

    def message(self, text, action="", fn=None, timeout=6500, details=""):
        if details:
            action = "查看原因"
            fn = lambda: warn(self, details)
        self.notice_label.setText(text.replace("\n", " ")[:92])
        self.notice_label.setToolTip(details or text)
        self.notice_action.setText(action)
        self.notice_action.setVisible(bool(action))
        self.notice_fn = fn
        self.notice.show()
        self.dismiss.stop()
        if timeout:
            self.dismiss.start(timeout)

    def activate_notice(self):
        self.notice.hide()
        fn, self.notice_fn = self.notice_fn, None
        if fn:
            fn()

    def queue_status(self):
        tasks = self.tasks
        pending = sum(r["state"] in ("等待中", "转换中") for r in tasks.rows)
        if not pending:
            self.status.hide()
            return
        self.status.show()
        self.status_text.setText(f"正在处理 · 剩余 {pending} 项")
        self.status_progress.setValue(max(0, tasks.progress.value()))

    def stop_current(self):
        if self.tasks.worker:
            self.tasks.worker.stop.set()
            self.status_text.setText("正在取消…")

    def completed(self, record):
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
            self.message(text, "打开文件夹", lambda: open_folder(paths[0]))
        elif record["state"] == "失败":
            self.message("未完成 · " + record["note"][:68], "查看任务", lambda: self.goto(4), timeout=13000)
        else:
            self.message("已取消本次处理", "重新开始", lambda: self.tasks.restart(record))

    def files(self):
        return QFileDialog.getOpenFileNames(
            self,
            "选择本地文件",
            "",
            "所有文件 (*);;图片 (*.jpg *.jpeg *.png *.webp *.tiff *.heic *.avif *.svg *.psd *.gif);;PDF (*.pdf);;Office (*.doc* *.xls* *.ppt* *.od* *.csv *.md *.txt)",
        )[0]

    def choose(self, mode, replace=False):
        paths = self.files()
        if paths:
            self.import_paths(paths, mode, replace)

    def import_paths(self, paths, mode, replace=False, pw=""):
        self.goto(["convert", "image", "pdf", "doc"].index(mode))
        self.read_files(self.stack.currentWidget(), paths, replace=replace, pw=pw)

    def dispatch(self, paths, mode, replace=False):
        self.goto(["convert", "image", "pdf", "doc"].index(mode))
        if mode == "pdf":
            self.pdf.open(paths, replace)
        else:
            self.stack.currentWidget().open(paths)

    def mark(self, active):
        page = self.stack.currentWidget()
        if hasattr(page, "empty"):
            w = page.empty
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
            mtimes=[i["mtime"] for i in items],
            target=t,
            options=opts.copy(),
            name=name.strip(),
            folder=folder,
            before=sum(i["bytes"] for i in items),
        )

    def enqueue(self, jobs, saved=None):
        try:
            for j in jobs:
                safe_name(j["name"])
                if not Path(j["folder"]).is_absolute():
                    raise ValueError("请设置完整的输出目录")
                local(j["folder"])
        except Exception as e:
            return warn(self, e)
        pending = [r["job"] for r in self.tasks.rows if r["state"] in ("等待中", "转换中")]
        if any(job in pending for job in jobs):
            self.message("相同的文件正在处理，未重复添加。", "查看进度", lambda: self.goto(4))
            return False
        batch = time.time_ns()
        for j in jobs:
            self.tasks.add(
                dict(
                    job=j,
                    batch=batch,
                    saved=saved,
                    title=j["name"] + "  ·  " + label(j["target"]),
                    state="等待中",
                    before=j["before"],
                    note="",
                )
            )
        self.notice.hide()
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
        dialog.setMinimumWidth(440)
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
            qual.setVisible(RASTER[i] in ("jpg", "webp", "avif", "heic", "heif"))
            hint.setText(
                "透明部分会变白。选择 PNG 可保留透明背景。"
                if RASTER[i] in ("jpg", "bmp") and im.getextrema()[3][0] < 255
                else "只保存画面中可见的内容，原图会保留。"
            )

        fmt.currentIndexChanged.connect(show_quality)
        show_quality(0)
        layout.addWidget(row(None, btn("取消", dialog.reject), btn("保存副本", dialog.accept, "primary")))
        state = self.editor.state()

        def mark_saved():
            if self.editor.state() == state:
                self.editor.saved = state

        if not dialog.exec():
            return
        path = Path(self.temp.name) / (str(time.time_ns()) + ".png")
        im.info.clear()
        im.save(path, compress_level=1)
        self.enqueue(
            [
                self.job(
                    [
                        dict(
                            path=path,
                            bytes=Path(src).stat().st_size if Path(src).exists() else path.stat().st_size,
                            mtime=path.stat().st_mtime_ns,
                        )
                    ],
                    RASTER[fmt.currentIndex()],
                    dict(quality=quality.value()),
                    name.text() or Path(src).stem + "-编辑",
                    folder.text(),
                )
            ],
            saved=mark_saved,
        )

    def closeEvent(self, e):
        issues = []
        if self.tasks.running or any(r["state"] == "等待中" for r in self.tasks.rows):
            issues.append("还有任务正在处理，关闭会取消任务。")
        if self.editor.dirty():
            issues.append("图片改动尚未保存。")
        if self.pdf.dirty():
            issues.append("PDF 改动尚未保存。")
        if issues and not self.confirm("\n".join(issues) + "\n确定关闭吗？"):
            e.ignore()
            return
        for worker in [self.reader, self.tasks.worker, getattr(self.pdf, "loading", None)]:
            if worker:
                worker.stop.set()
                worker.wait()
        self.settings.sync()
        self.temp.cleanup()
        e.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Forma")
    app.setStyle("Fusion")
    win = Window()
    win.show()
    if len(sys.argv) > 1:
        paths = [str(Path(p).absolute()) for p in sys.argv[1:] if not p.startswith("--")]
        if paths:
            QTimer.singleShot(0, lambda: win.import_paths(paths, "convert"))
    sys.exit(app.exec())
