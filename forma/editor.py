"""Non-destructive layer settings with copy-on-write pixel history."""

from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageQt
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QImage,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QColorDialog,
    QDialog,
    QFontComboBox,
    QGraphicsScene,
    QGraphicsView,
    QInputDialog,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QSlider,
    QWidget,
)

from .errors import FormaError
from .images import edit
from .motion import Check, Counter, transition
from .project import CANVAS_LIMIT, canvas_fits, clean_layer_name, validate_layer_name
from .projectoptions import ProjectOptions
from .widgets import (
    Panes,
    box,
    btn,
    combo,
    fold,
    lbl,
    panel,
    probe,
    row,
    scroll,
    spin,
    warn,
)


@dataclass(frozen=True)
class Layer:
    im: Image.Image
    name: str
    visible: bool = True
    opacity: int = 100
    # Retain revision identity in save callbacks without retaining old pixel buffers.
    revision: object = field(default_factory=object, init=False, repr=False, compare=False)


def flatten(layers, limit=0):
    w, h = layers[0].im.size
    scale = min(1, limit / max(w, h)) if limit else 1
    dims = max(1, int(w * scale)), max(1, int(h * scale))
    base = Image.new("RGBA", dims)
    for layer in layers:
        if not layer.visible:
            continue
        im = layer.im
        if im.size != dims:
            im = im.resize(dims, Image.Resampling.BILINEAR)
        if layer.opacity < 100:
            im = im.copy()
            im.putalpha(im.getchannel("A").point(lambda a: a * layer.opacity / 100))
        base.alpha_composite(im)
    return base


def adjust(im, values, mode, scale=1):
    if not any(values) and not mode:
        return im
    alpha = im.getchannel("A")
    im = im.convert("RGB")
    bri, con, exp, sat, temp, tint, sharp, blur = values
    if exp:
        im = im.point(lambda a: a * 2 ** (exp / 50))
    for op, value in [
        (ImageEnhance.Brightness, bri),
        (ImageEnhance.Contrast, con),
        (ImageEnhance.Color, sat),
        (ImageEnhance.Sharpness, sharp),
    ]:
        if value:
            im = op(im).enhance(1 + value / 100)
    if temp or tint:
        im = Image.merge(
            "RGB",
            tuple(
                band.point(lambda v: v + delta)
                for band, delta in zip(im.split(), [temp * 0.65, -tint * 0.65, -temp * 0.65])
            ),
        )
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(blur * 0.15 * scale))
    if mode == 1:
        im = ImageOps.grayscale(im).convert("RGB")
    elif mode == 2:
        im = ImageOps.invert(im)
    elif mode == 3:
        im = ImageOps.colorize(ImageOps.grayscale(im), "#271b17", "#ffecbe")
    elif mode == 4:
        im = ImageOps.autocontrast(im)
    im.putalpha(alpha)
    return im


class Canvas(QGraphicsView):
    def __init__(self, editor):
        super().__init__()
        self.ed = editor
        s = QGraphicsScene(self)
        self.setScene(s)
        self.setStyleSheet("border:0;border-radius:10px;")
        self.item = s.addPixmap(QPixmap())
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.start = None
        self.drag_layers = None
        self.guide = None
        self.fitmode = True

    def set_tiles(self, dark):
        tile = QPixmap(32, 32)
        tile.fill(QColor("#293339" if dark else "#e6ebee"))
        q = QPainter(tile)
        for i in (0, 16):
            q.fillRect(i, i, 16, 16, QColor("#313d43" if dark else "#f0f3f5"))
        q.end()
        self.setBackgroundBrush(QBrush(tile))

    def display(self, im, full):
        changed = self.sceneRect().size().toSize().toTuple() != full
        self.item.setPixmap(QPixmap.fromImage(ImageQt.ImageQt(im)))
        self.item.setScale(full[0] / im.width)
        if changed:
            self.setSceneRect(0, 0, *full)
        if self.fitmode and changed:
            self.fit()

    def fit(self):
        self.fitmode = True
        self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fitmode:
            self.fit()

    def zoom(self, f):
        if 0.007 < self.transform().m11() * f < 40:
            self.fitmode = False
            self.scale(f, f)

    def wheelEvent(self, e):
        self.zoom(1.18 if e.angleDelta().y() > 0 else 1 / 1.18)

    def point(self, e):
        p = self.mapToScene(e.position().toPoint())
        return int(p.x()), int(p.y())

    def mousePressEvent(self, e):
        if not self.ed.layers or self.ed.tool == "hand" or e.button() != Qt.LeftButton:
            return super().mousePressEvent(e)
        x, y = self.point(e)
        if not (0 <= x < self.sceneRect().width() and 0 <= y < self.sceneRect().height()):
            return
        self.start = x, y
        self.points = [self.start]
        if self.ed.tool in ("text", "pick"):
            self.mouseReleaseEvent(e)

    def mouseMoveEvent(self, e):
        if self.start is None:
            return super().mouseMoveEvent(e)
        p = self.point(e)
        self.points.append(p)
        if self.ed.tool in ("brush", "erase"):
            if not self.guide:
                self.guide = self.scene().createItemGroup([])
            line = self.scene().addLine(
                *self.points[-2],
                *p,
                QPen(
                    QColor(self.ed.color if self.ed.tool == "brush" else "#999999"),
                    self.ed.pen.value(),
                    Qt.SolidLine,
                    Qt.RoundCap,
                ),
            )
            self.guide.addToGroup(line)
        elif self.ed.tool == "move":
            self.ed.preview_move(p[0] - self.start[0], p[1] - self.start[1])
        else:
            rect = QRectF(QPointF(*self.start), QPointF(*p)).normalized()
            if self.ed.tool == "crop":
                rect = QRectF(*self.ed.bounds(self.start, p, True, True))
            draw = self.scene().addEllipse if self.ed.tool == "oval" else self.scene().addRect
            if self.guide:
                self.guide.setRect(rect)
            else:
                self.guide = draw(rect, QPen(QColor("#1d8364"), 0, Qt.DashLine))

    def mouseReleaseEvent(self, e):
        if self.start is None:
            return super().mouseReleaseEvent(e)
        if self.guide:
            self.scene().removeItem(self.guide)
            self.guide = None
        a, self.start = self.start, None
        self.drag_layers = None
        self.ed.perform(a, self.point(e), self.points)


class Editor(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.layers = []
        self.original = None
        self.saved = None
        self.project_mode = False
        self.tones = (0,) * 9
        self.adjusting = False
        self.undo = []
        self.redo = []
        self.index = 0
        self.color = "#e55434"
        self.tool = "brush"
        self.busy = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.render)
        lay = box(self)
        self.info = Counter()
        self.openbtn = btn("换一张", lambda: host.choose("image"))
        self.openbtn.hide()
        self.export = btn("保存图片", self.save, "primary")
        self.compare = btn("按住看原图", None)
        self.compare.pressed.connect(lambda: self.view.display(self.original, self.original.size))
        self.compare.released.connect(self.render)
        lay.addWidget(
            row(
                lbl("编辑图片", "title"),
                self.openbtn,
                None,
                self.info,
                self.export,
            )
        )
        self.work = Panes(["工具", "画布", "属性"], 680, 1)
        self.tools = QButtonGroup(self)
        self.tool_buttons = {}
        toolpanel, left = panel(m=6, g=3)
        toolbar = scroll(toolpanel, 98)
        self.work.add(toolbar, 98)
        for key, text in zip(
            "move hand crop brush erase text rect oval mosaic blur pick".split(),
            "移动 平移 裁剪 画笔 橡皮 文字 矩形 椭圆 马赛克 模糊 取色".split(),
        ):
            b = btn(text, lambda k=key: self.set_tool(k), pic=key)
            b.setCheckable(True)
            b.setObjectName("tool")
            b.setText(" " + text)
            self.tools.addButton(b)
            self.tool_buttons[key] = b
            left.addWidget(b)
            if key == self.tool:
                b.setChecked(True)
        left.addStretch()
        mid = QWidget()
        center = box(mid)
        self.view = Canvas(self)
        self.view.setMinimumWidth(230)
        self.back = btn("撤销", self.go_back, pic="undo")
        self.forward = btn("重做", self.go_forward, pic="redo")
        undo_key, redo_key = "Ctrl+Z", "Ctrl+Y"
        self.back.setToolTip("撤销 · " + undo_key)
        self.forward.setToolTip("重做 · " + redo_key)
        center.addWidget(row(self.back, self.forward, None, self.compare))
        center.addWidget(self.view, 1)
        self.hint = lbl("", "muted", True)
        self.hint.setMinimumWidth(94)
        zoom = row(
            self.hint,
            btn("−", lambda: self.view.zoom(0.8)),
            btn("适应", self.view.fit),
            btn("＋", lambda: self.view.zoom(1.25)),
        )
        zoom.layout().setStretch(0, 1)
        center.addWidget(zoom)
        self.work.add(mid)
        right, props = panel(m=12)
        self.toolspec = lbl("画笔", "h2")
        props.addWidget(self.toolspec)
        self.pen = spin(12, 1000, " 像素", 1)
        self.colorbtn = btn(self.color, self.pick_color)
        self.swatch(self.color)
        self.pen_row = row(self.colorbtn, self.pen)
        props.addWidget(self.pen_row)
        self.tolerance = spin(25, 255)
        self.cut_btn = btn("去掉这个颜色", self.cut)
        self.cut_tools = QWidget()
        cut_layout = box(self.cut_tools)
        cut_layout.addWidget(lbl("点图片选背景色。范围越大，去掉的相近颜色越多。", "muted", True))
        cut_layout.addWidget(row("取色范围", None, self.tolerance))
        cut_layout.addWidget(self.cut_btn)
        props.addWidget(self.cut_tools)
        self.ratio = combo(["自由裁剪", "1 : 1", "4 : 3", "3 : 2", "16 : 9", "9 : 16"])
        props.addWidget(self.ratio)
        self.fontbox = QFontComboBox()
        self.fontbox.setCurrentFont(QFont("Microsoft YaHei"))
        self.fontbox.setMaximumWidth(184)
        self.fontsize = spin(48, 1500, " 像素", 1)
        props.addWidget(self.fontbox)
        props.addWidget(self.fontsize)
        layers = QWidget()
        layer_ui = box(layers)
        self.list = QListWidget()
        self.list.setFixedHeight(107)
        self.list.currentRowChanged.connect(self.select)
        self.list.itemChanged.connect(self.toggle)
        layer_ui.addWidget(self.list)
        self.raisebtn = btn("上移", lambda: self.reorder(1))
        self.lowerbtn = btn("下移", lambda: self.reorder(-1))
        self.deletebtn = btn("删除", self.remove, "quiet")
        layer_ui.addWidget(row(self.raisebtn, self.lowerbtn, self.deletebtn))
        self.opacity = spin(100, 100, " %")
        self.opacity.valueChanged.connect(self.alpha)
        layer_ui.addWidget(row("不透明度", None, self.opacity))
        transforms = QWidget()
        geom = box(transforms)
        self.w = spin(1, 30000, "", 1)
        self.h = spin(1, 30000, "", 1)
        for dim in (self.w, self.h):
            dim.setFixedWidth(87)
        geom.addWidget(row("宽", self.w, "高", self.h))
        self.lock = Check("保持原图比例")
        self.lock.setChecked(True)
        self.w.valueChanged.connect(lambda v: self.link(True))
        self.h.valueChanged.connect(lambda v: self.link(False))
        geom.addWidget(self.lock)
        self.scale_btn = btn("缩放图片", lambda: self.resize_all(False))
        self.canvas_btn = btn("调整画布", lambda: self.resize_all(True))
        geom.addWidget(row(self.scale_btn, self.canvas_btn))
        self.size_hint = lbl("", "muted", True)
        geom.addWidget(self.size_hint)
        self.w.valueChanged.connect(self.size_actions)
        self.h.valueChanged.connect(self.size_actions)
        self.lock.toggled.connect(lambda checked: self.link(True) if checked else None)
        geom.addWidget(
            row(
                btn("右转 90°", lambda: self.transform(Image.Transpose.ROTATE_270)),
                btn("左右翻转", lambda: self.transform(Image.Transpose.FLIP_LEFT_RIGHT)),
            )
        )
        geom.addWidget(
            row(
                btn("上下翻转", lambda: self.transform(Image.Transpose.FLIP_TOP_BOTTOM)),
                btn("加边框", self.border),
            )
        )
        props.addWidget(row(btn("添加图片", self.overlay), btn("新建图层", self.add)))
        fold(props, "尺寸和方向", transforms, True)
        controls = QWidget()
        tone = box(controls)
        self.filter = combo(["原色", "黑白", "反色", "暖棕", "自动对比"])
        self.filter.currentIndexChanged.connect(self.schedule)
        tone.addWidget(self.filter)
        self.sliders = []
        for title in "亮度 对比度 曝光 饱和度 冷暖 色调 锐化 模糊".split():
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0 if title in ("锐化", "模糊") else -100, 100)
            slider.setValue(0)
            value = lbl("0", "muted")
            value.setFixedWidth(32)
            slider.valueChanged.connect(lambda v, w=value: w.setText(str(v)))
            slider.valueChanged.connect(self.schedule)
            slider.sliderReleased.connect(self.finish_slider)
            tone.addWidget(row(title, slider, value))
            self.sliders.append(slider)
        self.tone_actions = row(btn("重置", self.reset), btn("合成新图层", self.apply_adjust))
        tone.addWidget(lbl("保存时自动应用调色。合成新图层会隐藏原图层。", "muted", True))
        tone.addWidget(self.tone_actions)
        fold(props, "调色和滤镜", controls)
        self.layers_button = fold(props, "图层", layers)
        self.project_save = ProjectOptions(self)
        self.project_button = fold(props, "保存图层工程", self.project_save)
        self.project_button.clicked.connect(self.project_save.scroll_to_save)
        image_key, project_key = "Ctrl+S", "Ctrl+Shift+S"
        self.image_hint = image_key.replace("+", " + ") + "  保存图片"
        self.project_hint = project_key.replace("+", " + ") + "  保存工程"
        self.project_button.setToolTip("保存为 .forma，稍后继续编辑 · " + project_key)
        self.pick_bg = btn("去纯色背景…", lambda: self.set_tool("pick"))
        props.addWidget(self.pick_bg)
        self.meta_btn = btn("查看拍摄信息", self.exif, "link")
        props.addWidget(self.meta_btn)
        props.addStretch()
        self.properties = scroll(right, 267)
        self.work.add(self.properties, 267)
        lay.addWidget(self.work, 1)
        self.empty = host.drop(
            "打开图片或图层工程", "裁剪、调色或添加水印，也可以打开 .forma 工程继续编辑。", "image"
        )
        lay.addWidget(self.empty, 1)
        self.work.hide()
        self.export.hide()
        self.set_tool("brush")
        for key, fn in [
            (undo_key, self.go_back),
            (redo_key, self.go_forward),
            (image_key, self.save),
            (project_key, self.project_save.reveal),
        ]:
            sh = QShortcut(QKeySequence(key), self)
            sh.setContext(Qt.WidgetWithChildrenShortcut)
            sh.activated.connect(fn)

    def resizeEvent(self, event):
        self.info.setVisible(self.width() >= 535)
        super().resizeEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.project_save.isVisible():
            self.project_save.collapse()
            return
        super().keyPressEvent(event)

    def state(self):
        return (
            tuple(layer.revision for layer in self.layers),
            self.filter.currentIndex(),
            tuple(s.value() for s in self.sliders),
        )

    def dirty(self):
        return bool(self.layers and self.saved != self.state())

    def unsaved_message(self):
        return "图层工程的改动尚未保存。" if self.project_mode else "图片改动尚未保存。"

    def open(self, paths, result=None):
        r = result or probe(self, [paths[0]], "image")
        if not r:
            return
        if len(paths) > 1 and r["items"][0].get("project"):
            return self.host.message("请单独打开一份图层工程。")
        if self.dirty() and not self.host.confirm(self.unsaved_message() + "放弃更改并打开另一个文件吗？"):
            return
        transition(self, -6)
        self.work.select(1)
        self.pending_text = ""
        self.source = paths[0]
        self.cut_btn.setEnabled(False)
        self.tolerance.setValue(25)
        item = r["items"][0]
        project = item.get("project")
        self.project_mode = bool(project)
        self.compare.setDown(False)
        self.compare.setText("按住看初稿" if project else "按住看原图")
        self.compare.setToolTip("与打开工程时的画面对比" if project else "与原图对比")
        if project:
            self.layers = [
                Layer(im, **settings) for im, settings in zip(r["layers"], project["layers"], strict=True)
            ]
            self.index = project["active"]
            self.original = None  # The saved composite becomes the comparison image on first render.
            self.restore_tones(tuple(project["tones"]))
        else:
            self.original = Image.open(BytesIO(r["previews"]["image"])).convert("RGBA")
            self.layers = [Layer(self.original, "原图")]
            self.index = 0
            self.restore_tones((0,) * 9)
        self.animated = item.get("animated", False)
        self.first_frame = "第一页" if item["kind"] == "tiff" else "第一帧"
        self.meta = item.get("meta", {})
        self.meta_btn.setVisible(bool(self.meta))
        self.openbtn.show()
        self.layers_button.setChecked(bool(project))
        self.project_save.reset(self.source)
        self.undo.clear()
        self.redo.clear()
        self.set_tool("brush")
        self.saved = self.state()
        self.empty.hide()
        self.work.show()
        self.export.show()
        self.sync(True)
        QTimer.singleShot(0, self.view.fit)
        if len(paths) > 1:
            self.overlay(paths[1:])

    def check(self, dims, n):
        if not canvas_fits(dims, n):
            warn(self, CANVAS_LIMIT)
            return False
        return True

    def restore_tones(self, tones):
        self.busy = True
        self.tones = tones
        self.tone_actions.setEnabled(any(tones))
        self.filter.setCurrentIndex(tones[0])
        for slider, v in zip(self.sliders, tones[1:]):
            slider.setValue(v)
        self.busy = False
        self.adjusting = False

    def checkpoint(self):
        self.undo.append((self.layers, self.index, self.tones))
        self.redo.clear()
        self.adjusting = False
        while len(self.undo) > 1:
            unique = {id(x.im): x.im for group, _, _ in self.undo for x in group}
            if len(self.undo) <= 40 and sum(i.width * i.height for i in unique.values()) <= 110_000_000:
                break
            self.undo.pop(0)
        self.back.setEnabled(True)
        self.forward.setEnabled(False)

    def commit(self, layers, index=None, clear_tone=False):
        if not self.check(layers[0].im.size, len(layers)):
            return
        fit = layers[0].im.size != self.layers[0].im.size
        self.checkpoint()
        if clear_tone:
            self.restore_tones((0,) * 9)
        if len(layers) > len(self.layers):
            self.layers_button.setChecked(True)
        self.layers = layers
        if index is not None:
            self.index = index
        self.sync(fit)

    def restore_edit(self, source, dest):
        if not source:
            return
        dest.append((self.layers, self.index, self.tones))
        old = self.layers[0].im.size
        self.layers, self.index, tones = source.pop()
        self.restore_tones(tones)
        self.sync(old != self.layers[0].im.size)

    def go_back(self):
        self.restore_edit(self.undo, self.redo)

    def go_forward(self):
        self.restore_edit(self.redo, self.undo)

    def sync(self, fit=False):
        self.busy = True
        if self.list.isVisible():
            transition(self.list.viewport(), -3)
        self.list.clear()
        for l in reversed(self.layers):
            item = QListWidgetItem(l.name)
            item.setCheckState(Qt.Checked if l.visible else Qt.Unchecked)
            self.list.addItem(item)
        self.list.setCurrentRow(len(self.layers) - 1 - self.index)
        self.opacity.setValue(self.layers[self.index].opacity)
        w, h = self.layers[0].im.size
        self.w.setValue(w)
        self.h.setValue(h)
        self.info.setText(f"{w} × {h} 像素")
        if self.animated:
            self.info.setText(self.info.text() + " · 仅编辑" + self.first_frame)
        self.size_actions()
        self.layer_actions()
        self.back.setEnabled(bool(self.undo))
        self.forward.setEnabled(bool(self.redo))
        self.busy = False
        self.render(fit)

    def select(self, row):
        if self.busy or row < 0:
            return
        self.view.drag_layers = None
        self.index = len(self.layers) - row - 1
        self.busy = True
        self.opacity.setValue(self.layers[self.index].opacity)
        self.layer_actions()
        self.busy = False

    def shortcuts(self):
        if not self.layers:
            return "也可以把文件拖入窗口"
        if not self.export.isEnabled():
            return self.project_hint
        return self.image_hint + "     ·     " + self.project_hint

    def layer_actions(self):
        self.deletebtn.setVisible(len(self.layers) > 1)
        self.raisebtn.setVisible(len(self.layers) > 1)
        self.lowerbtn.setVisible(len(self.layers) > 1)
        self.raisebtn.setEnabled(self.index < len(self.layers) - 1)
        self.lowerbtn.setEnabled(self.index > 0)
        visible = any(layer.visible and layer.opacity for layer in self.layers)
        self.export.setEnabled(visible)
        self.export.setText("保存图片" if visible else "没有可见图层")
        if self.host.stack.currentWidget() is self:
            self.host.idle.setText(self.shortcuts())
        self.project_save.refresh()

    def toggle(self, item):
        if self.busy:
            return
        i = len(self.layers) - 1 - self.list.row(item)
        self.update_layer(i, visible=item.checkState() == Qt.Checked)

    def alpha(self, v):
        if not self.busy:
            self.update_layer(self.index, opacity=v)

    def update_layer(self, i, **changes):
        layers = self.layers.copy()
        layers[i] = replace(layers[i], **changes)
        self.commit(layers, i)

    def add(self):
        name, ok = QInputDialog.getText(self, "新图层", "名称", text="图层 " + str(len(self.layers) + 1))
        if ok and name:
            self.append_layer(name)

    def append_layer(self, name, image=None):
        name = clean_layer_name(name)
        try:
            validate_layer_name(name)
        except FormaError as error:
            self.host.message(str(error))
            return
        if image is None:
            image = Image.new("RGBA", self.layers[0].im.size)
        self.commit(self.layers + [Layer(image, name)], len(self.layers))

    def overlay(self, paths=None):
        paths = paths or self.host.files("overlay")
        for path in paths:
            d = probe(self, [path], "image", image_only=True, on_error=self.host.message)
            if not d:
                continue
            im = Image.open(BytesIO(d["previews"]["image"])).convert("RGBA")
            canvas = Image.new("RGBA", self.layers[0].im.size)
            percent, ok = QInputDialog.getInt(self, "叠加图片", "宽度占画布比例 (%)", 40, 1, 100)
            if not ok:
                continue
            im = ImageOps.contain(im, (max(1, int(canvas.width * percent / 100)), canvas.height))
            canvas.paste(im, ((canvas.width - im.width) // 2, (canvas.height - im.height) // 2))
            self.append_layer(Path(path).stem, canvas)

    def reorder(self, d):
        j = self.index + d
        if 0 <= j < len(self.layers):
            layers = self.layers.copy()
            layers.insert(j, layers.pop(self.index))
            self.commit(layers, j)

    def remove(self):
        if len(self.layers) > 1:
            layers = self.layers.copy()
            layers.pop(self.index)
            self.commit(layers, max(0, self.index - 1))

    def swatch(self, s):
        self.color = s
        self.colorbtn.setText("颜色")
        self.colorbtn.setToolTip(s)
        dot = QPixmap(32, 32)
        dot.fill(Qt.transparent)
        p = QPainter(dot)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(100, 113, 121, 120), 1.5))
        p.setBrush(QColor(s))
        p.drawEllipse(2, 2, 28, 28)
        p.end()
        dot.setDevicePixelRatio(2)
        self.colorbtn.setIcon(QIcon(dot))

    def pick_color(self):
        c = QColorDialog.getColor(QColor(self.color), self)
        if c.isValid():
            self.swatch(c.name())
            self.cut_btn.setEnabled(True)

    def set_tool(self, k):
        if self.tool != k:
            transition(self.properties.viewport(), -4)
        self.tool = k
        if self.work.compact and self.work.index == 0:
            self.work.select(1)
        self.tool_buttons[k].setChecked(True)
        self.properties.verticalScrollBar().setValue(0)
        self.view.setDragMode(
            QGraphicsView.DragMode.ScrollHandDrag if k == "hand" else QGraphicsView.DragMode.NoDrag
        )
        self.colorbtn.setVisible(k in ("brush", "rect", "oval", "text", "pick"))
        self.ratio.setVisible(k == "crop")
        self.fontbox.setVisible(k == "text")
        self.fontsize.setVisible(k == "text")
        self.pen.setVisible(k in ("brush", "erase", "rect", "oval", "blur", "mosaic"))
        self.pen_row.setVisible(not self.colorbtn.isHidden() or not self.pen.isHidden())
        self.pick_bg.setVisible(k != "pick")
        self.cut_tools.setVisible(k == "pick")
        if k == "pick":
            self.cut_btn.setEnabled(False)
        self.toolspec.setText(self.tools.checkedButton().text().strip())
        self.hint.setText(
            {
                "crop": "拖动选区，松开裁剪所有图层",
                "move": "拖动当前图层，移出画布的部分会被裁掉",
                "text": "点击插入文字",
                "pick": "点图片取色，再点右侧按钮去背景",
                "blur": "拖框模糊选区，数值越大越模糊",
                "mosaic": "拖框打马赛克，数值越大方块越大",
                "erase": "拖动擦除当前图层",
                "hand": "拖动画布，滚轮缩放",
            }.get(k, "拖动绘制，滚轮缩放")
        )

    def bounds(self, a, b, crop=False, rect=False):
        w, h = self.layers[0].im.size
        x, y = max(0, min(a[0], b[0])), max(0, min(a[1], b[1]))
        u, v = min(w, max(a[0], b[0])), min(h, max(a[1], b[1]))
        ratio = [0, 1, 4 / 3, 1.5, 16 / 9, 9 / 16][self.ratio.currentIndex()]
        if crop and ratio:
            u = min(u, x + round((v - y) * ratio))
            v = min(v, y + round((u - x) / ratio))
        return (x, y, u - x, v - y) if rect else (x, y, u, v)

    def perform(self, a, b, points):
        k = self.tool
        x, y, u, v = self.bounds(a, b, k == "crop")
        if k == "pick":
            color = self.composite().getpixel(a)
            self.cut_btn.setEnabled(True)
            return self.swatch(QColor(*color).name())
        if k not in ("brush", "erase", "text", "move") and (u <= x or v <= y):
            return
        if k == "crop":
            return self.all(lambda im: im.crop((x, y, u, v)))
        layer = self.layers[self.index]
        if not layer.visible:
            return warn(self, "请先勾选当前图层")
        im = layer.im.copy()
        pen = self.pen.value()
        draw = ImageDraw.Draw(im)
        if k == "move":
            if a == b:
                return self.render()
            im = Image.new("RGBA", im.size)
            im.paste(layer.im, (b[0] - a[0], b[1] - a[1]))
        elif k in ("brush", "erase"):
            c = self.color if k == "brush" else (0, 0, 0, 0)
            draw.line(points + [b], fill=c, width=pen, joint="curve")
            if pen > 1:
                r = pen // 2
                for px, py in (a, b):
                    draw.ellipse((px - r, py - r, px + r, py + r), fill=c)
        elif k in ("rect", "oval"):
            fn = draw.rectangle if k == "rect" else draw.ellipse
            fn((x, y, u - 1, v - 1), outline=self.color, width=pen)
        elif k in ("blur", "mosaic"):
            area = im.crop((x, y, u, v))
            if k == "blur":
                area = area.filter(ImageFilter.GaussianBlur(pen))
            else:
                area = area.resize(
                    (max(1, (u - x) // pen), max(1, (v - y) // pen)), Image.Resampling.BOX
                ).resize(area.size, Image.Resampling.NEAREST)
            im.paste(area, (x, y))
        elif k == "text":
            text, ok = QInputDialog.getMultiLineText(self, "添加文字", "输入内容", self.pending_text)
            if not ok or not text:
                return
            font = self.fontbox.currentFont()
            font.setPixelSize(self.fontsize.value())
            flags = Qt.AlignTop | Qt.AlignLeft
            bounds = QFontMetrics(font).boundingRect(0, 0, im.width, im.height, flags, text)
            if bounds.width() > im.width or bounds.height() > im.height:
                self.pending_text = text
                self.work.select(2)
                return self.host.message("文字超出画布，请减小字号或分行后重新添加。")
            self.pending_text = ""
            tx = min(a[0], im.width - bounds.width())
            ty = min(a[1], im.height - bounds.height())
            q = QImage(*im.size, QImage.Format_RGBA8888)
            q.fill(Qt.transparent)
            p = QPainter(q)
            p.setPen(QColor(self.color))
            p.setFont(font)
            p.drawText(QRectF(tx, ty, im.width - tx, im.height - ty), flags, text)
            p.end()
            im = Image.frombytes("RGBA", im.size, bytes(q.bits()))
            return self.append_layer(text[:20], im)
        self.update_layer(self.index, im=im)

    def preview_move(self, dx, dy):
        layer = self.layers[self.index]
        if not layer.visible:
            return
        if len(self.layers) == 1:
            self.view.item.setPos(dx, dy)
            return
        # A flat preview must not move the background along with the selected layer.
        w, h = layer.im.size
        limit = 640 if any(self.tones) else 960
        scale = min(1, limit / max(w, h))
        if self.view.drag_layers is None:

            def preview_layer(group):
                if not group:
                    return None
                im = flatten(group, limit)
                return im if any(self.tones) else QPixmap.fromImage(ImageQt.ImageQt(im))

            self.view.drag_layers = [
                preview_layer(group)
                for group in (self.layers[: self.index], [layer], self.layers[self.index + 1 :])
            ]
        below, moving, above = self.view.drag_layers
        offset = round(dx * scale), round(dy * scale)
        if isinstance(moving, QPixmap):
            # Composite cached premultiplied previews directly in Qt. Tone controls
            # still use the full PIL pipeline, as does the final edit on release.
            preview = below.copy() if below else QPixmap(moving.size())
            if not below:
                preview.fill(Qt.transparent)
            p = QPainter(preview)
            p.drawPixmap(*offset, moving)
            if above:
                p.drawPixmap(0, 0, above)
            p.end()
            self.view.item.setPixmap(preview)
            self.view.item.setScale(w / preview.width())
            return
        preview = below.copy() if below else Image.new("RGBA", moving.size)
        preview.alpha_composite(moving, offset)
        if above:
            preview.alpha_composite(above)
        preview = adjust(preview, self.tones[1:], self.tones[0], scale)
        self.view.display(preview, (w, h))

    def size_actions(self, *_):
        if not self.layers:
            return
        dims = self.w.value(), self.h.value()
        original = self.layers[0].im.size
        changed = dims != original
        self.scale_btn.setEnabled(changed)
        self.canvas_btn.setEnabled(changed)
        self.size_hint.setVisible(changed)
        self.size_hint.setText(
            "缩放会改变图片大小。调整画布会裁掉超出边缘的内容。"
            if any(a < b for a, b in zip(dims, original))
            else "缩放会放大图片。调整画布只在四周留出透明区域。"
        )

    def link(self, width):
        if self.busy or not self.lock.isChecked() or not self.layers:
            return
        self.busy = True
        w, h = self.layers[0].im.size
        if width:
            self.h.setValue(round(h * self.w.value() / w))
        else:
            self.w.setValue(round(w * self.h.value() / h))
        self.busy = False

    def all(self, fn):
        self.commit([replace(l, im=fn(l.im)) for l in self.layers])

    def resize_all(self, canvas):
        dims = self.w.value(), self.h.value()
        if not self.check(dims, len(self.layers)):
            return

        def change(im):
            if not canvas:
                return im.resize(dims, Image.Resampling.LANCZOS)
            result = Image.new("RGBA", dims)
            result.paste(im, ((dims[0] - im.width) // 2, (dims[1] - im.height) // 2))
            return result

        self.all(change)

    def transform(self, op):
        self.all(lambda im: im.transpose(op))

    def border(self):
        n, ok = QInputDialog.getInt(self, "边框", "边框宽度（像素）", 12, 1, 5000)
        w, h = self.layers[0].im.size
        if ok and self.check((w + 2 * n, h + 2 * n), len(self.layers)):
            self.commit(
                [
                    replace(l, im=ImageOps.expand(l.im, n, self.color if i == 0 else (0, 0, 0, 0)))
                    for i, l in enumerate(self.layers)
                ]
            )

    def cut(self):
        layer = self.layers[self.index]
        if not layer.visible or not layer.opacity:
            self.layers_button.setChecked(True)
            return self.host.message("当前图层不可见。请勾选图层，并将不透明度调高。")
        im = edit(layer.im.copy(), dict(cut=True, key=self.color, tol=self.tolerance.value()))
        if im.getchannel("A") == layer.im.getchannel("A"):
            return self.host.message("当前图层没有匹配的颜色。请重新取色或调大范围。")
        self.update_layer(self.index, im=im)
        self.cut_btn.setEnabled(False)

    def exif(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("拍摄信息 · 保存图片时移除")
        w = QPlainTextEdit()
        w.setPlainText("\n".join(f"{k}    {v}" for k, v in self.meta.items()) or "没有拍摄信息")
        w.setReadOnly(True)
        box(dialog, m=12).addWidget(w)
        dialog.resize(500, 400)
        dialog.exec()

    def reset(self):
        if any(self.tones):
            self.checkpoint()
            self.restore_tones((0,) * 9)
            self.render()

    def apply_adjust(self):
        if not any(self.tones):
            return
        im = self.composite()
        self.commit(
            [replace(l, visible=False) for l in self.layers] + [Layer(im, "调色合成")],
            len(self.layers),
            clear_tone=True,
        )

    def schedule(self, *args):
        if self.busy or not self.layers:
            return
        values = (self.filter.currentIndex(), *(s.value() for s in self.sliders))
        if values == self.tones:
            return
        if not self.adjusting:
            self.checkpoint()
        self.adjusting = any(s.isSliderDown() for s in self.sliders)
        self.tones = values
        self.tone_actions.setEnabled(any(values))
        if self.adjusting:
            if not self.timer.isActive() or self.timer.remainingTime() > 16:
                self.timer.start(16)
        else:
            self.timer.start(48)

    def finish_slider(self):
        self.adjusting = False
        self.preview_base = None
        self.timer.start(35)

    def composite(self, limit=0):
        im = flatten(self.layers, limit)
        return adjust(
            im,
            [s.value() for s in self.sliders],
            self.filter.currentIndex(),
            im.width / self.layers[0].im.width,
        )

    def render(self, fit=False):
        self.view.drag_layers = None
        if not self.layers or self.compare.isDown():
            return
        self.view.item.setPos(0, 0)
        if fit:
            self.view.fit()
        if any(s.isSliderDown() for s in self.sliders):
            cache = getattr(self, "preview_base", None)
            if not cache or cache[0] is not self.layers:
                self.preview_base = (self.layers, flatten(self.layers, 720))
            base = self.preview_base[1]
            image = adjust(base, self.tones[1:], self.tones[0], base.width / self.layers[0].im.width)
        else:
            self.preview_base = None
            image = self.composite()
        if self.original is None:
            self.original = image
        self.view.display(image, self.layers[0].im.size)

    def save(self):
        if not self.layers or not self.export.isEnabled():
            return
        self.host.save_image(self.composite(), self.source)
