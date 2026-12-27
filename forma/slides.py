"""Local extraction of editable slide content, without a layout engine."""

import html
import re

from .core import require


def slide_shapes(shapes):
    """Expand groups in the shape tree's own order, not screen coordinates."""
    from pptx.shapes.group import GroupShape

    stack = [iter(shapes)]
    while stack:
        shape = next(stack[-1], None)
        if shape is None:
            stack.pop()
        elif isinstance(shape, GroupShape):
            stack.append(iter(shape.shapes))
        else:
            yield shape


def plain_text(value):
    # DrawingML line breaks come back as vertical tabs in python-pptx.
    return value.replace("\v", "\n")


def speaker_notes(slide):
    # Accessing notes_slide on its own creates a notes part on slides without one.
    if slide.has_notes_slide:
        frame = slide.notes_slide.notes_text_frame
        if frame is not None:
            return plain_text(frame.text).strip()
    return ""


def markdown_text(value):
    """Keep slide text literal, including pipes inside a Markdown table cell."""
    text = html.escape(plain_text(value), quote=False)
    text = re.sub(r"([\\`*_\[\]|!])", r"\\\1", text)
    text = re.sub(r"^([ \t]*)(#|[+-](?=\s|$)|-(?=--))", r"\1\\\2", text, flags=re.M)
    text = re.sub(r"^([ \t]*\d+)([.)])(?=\s)", r"\1\\\2", text, flags=re.M)
    text = re.sub(r"~(?=~)", "&#126;", text)
    # A leading tab or four spaces would start a code block.
    text = re.sub(r"^[ \t]+", lambda m: m[0].replace(" ", "&#32;").replace("\t", "&#9;"), text, flags=re.M)
    return text.replace("\n", "<br>")


def shape_text(shapes, markdown):
    for shape in slide_shapes(shapes):
        if shape.has_text_frame:
            value = shape.text
            if not markdown:
                yield plain_text(value) + "\n"
            elif value.strip():
                yield markdown_text(value) + "\n\n"
        elif shape.has_table:
            for index, row in enumerate(shape.table.rows):
                if markdown:
                    yield "| " + " | ".join(markdown_text(c.text) for c in row.cells) + " |\n"
                    if index == 0:
                        yield "|" + " --- |" * len(row.cells) + "\n"
                else:
                    yield "\t".join(plain_text(c.text) for c in row.cells) + "\n"
            if markdown:
                yield "\n"


class SlideText:
    """Map original page numbers once. Only read text from requested slides."""

    def __init__(self, source, target, options):
        from pptx import Presentation

        self.notes = options.get("speaker_notes", False)
        self.hidden = options.get("hidden_slides", False)
        require(type(self.notes) is bool and type(self.hidden) is bool, "请重新选择 PPTX 提取范围。")
        require(target in ("txt", "md"), "提取格式应为 TXT 或 Markdown。")
        self.markdown = target == "md"
        slides = Presentation(source).slides
        self.count = len(slides)
        require(self.count, "演示文稿中没有幻灯片。")
        self.hidden_count = 0
        self.pages = {}
        for number, slide in enumerate(slides, 1):
            is_hidden = slide._element.get("show", "1").lower() not in ("1", "true", "on")
            if is_hidden:
                self.hidden_count += 1
                if not self.hidden:
                    continue
            self.pages[number] = slide, is_hidden
        require(self.pages, "所有幻灯片都已隐藏。需要提取时，请勾选「包含隐藏页」。")

    def note(self, number):
        return speaker_notes(self.pages[number][0]) if self.notes else ""

    def chunks(self, number, body):
        slide, is_hidden = self.pages[number]
        heading = f"第 {number} 页" + ("（隐藏页）" if is_hidden else "")
        yield f"# {heading}\n\n" if self.markdown else heading + "\n"
        yield from shape_text(slide.shapes, self.markdown)
        if body:
            if self.markdown:
                yield "## 演讲者备注\n\n" + markdown_text(body) + "\n\n"
            else:
                yield "演讲者备注\n" + body + "\n"

    def sample(self, number):
        require(type(number) is int and 1 <= number <= self.count, "原稿页码超出范围。")
        pages = list(self.pages)
        # If the user just excluded the current hidden slide, advance to the
        # next included slide or stay at the end of the document.
        number = next((n for n in pages if n >= number), pages[-1])
        parts = []
        remaining = 30_000
        for chunk in self.chunks(number, self.note(number)):
            parts.append(chunk[:remaining])
            remaining -= len(chunk)
            if remaining < 0:
                break
        return dict(
            text="".join(parts), shortened=remaining < 0, number=number,
            pages=pages, hidden_count=self.hidden_count,
        )


def extract_text(source, output, target, options, progress):
    deck = SlideText(source, target, options)
    included = len(deck.pages)
    note_count = 0
    with output.open("w", encoding="utf-8") as text:
        for i, number in enumerate(deck.pages, 1):
            body = deck.note(number)
            note_count += bool(body)
            text.writelines(deck.chunks(number, body))
            progress(25 + i * 70 // included)
    summary = [f"已提取 {included} 页的文本框和表格，含组合形状，不含图片"]
    if deck.markdown:
        summary.append("Markdown 表格首行用作表头")
    if deck.hidden_count:
        summary.append(f"{'包含' if deck.hidden else '跳过'} {deck.hidden_count} 张隐藏页")
    summary.append(f"含 {note_count} 页演讲者备注" if deck.notes else "未提取演讲者备注")
    return "，".join(summary)
