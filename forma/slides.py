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


def write_shapes(text, shapes, markdown):
    for shape in slide_shapes(shapes):
        if shape.has_text_frame:
            value = shape.text
            if not markdown:
                print(plain_text(value), file=text)
            elif value.strip():
                print(markdown_text(value), file=text, end="\n\n")
        elif shape.has_table:
            for index, row in enumerate(shape.table.rows):
                if markdown:
                    print("| " + " | ".join(markdown_text(c.text) for c in row.cells) + " |", file=text)
                    if index == 0:
                        print("|" + " --- |" * len(row.cells), file=text)
                else:
                    print("\t".join(plain_text(c.text) for c in row.cells), file=text)
            if markdown:
                print(file=text)


def extract_text(source, output, target, options, progress):
    from pptx import Presentation

    notes = options.get("speaker_notes", False)
    hidden = options.get("hidden_slides", False)
    require(type(notes) is bool and type(hidden) is bool, "请重新选择 PPTX 提取范围。")
    slides = Presentation(source).slides
    count = len(slides)
    require(count, "演示文稿中没有幻灯片。")
    markdown = target == "md"
    hidden_count = note_count = 0
    with output.open("w", encoding="utf-8") as text:
        for i, slide in enumerate(slides, 1):
            is_hidden = slide._element.get("show", "1").lower() not in ("1", "true", "on")
            if is_hidden:
                hidden_count += 1
                if not hidden:
                    continue
            heading = f"第 {i} 页" + ("（隐藏页）" if is_hidden else "")
            print(f"# {heading}\n" if markdown else heading, file=text)
            write_shapes(text, slide.shapes, markdown)
            if notes and (body := speaker_notes(slide)):
                if markdown:
                    print("## 演讲者备注\n\n" + markdown_text(body), file=text, end="\n\n")
                else:
                    print("演讲者备注", body, sep="\n", file=text)
                note_count += 1
            progress(25 + i * 70 // count)
    included = count if hidden else count - hidden_count
    require(included, "所有幻灯片都已隐藏。需要提取时，请勾选「包含隐藏页」。")
    summary = [f"已提取 {included} 页的文本框和表格，含组合形状，不含图片"]
    if markdown:
        summary.append("Markdown 表格首行用作表头")
    if hidden_count:
        summary.append(f"{'包含' if hidden else '跳过'} {hidden_count} 张隐藏页")
    summary.append(f"含 {note_count} 页演讲者备注" if notes else "未提取演讲者备注")
    return "，".join(summary)
