"""Local extraction of editable slide content, without a layout engine."""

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


def extract_text(source, output, options, progress):
    from pptx import Presentation

    notes = options.get("speaker_notes", False)
    hidden = options.get("hidden_slides", False)
    require(type(notes) is bool and type(hidden) is bool, "请重新选择 PPTX 提取范围。")
    slides = Presentation(source).slides
    count = len(slides)
    require(count, "演示文稿中没有幻灯片。")
    hidden_count = note_count = 0
    with output.open("w", encoding="utf-8") as text:
        for i, slide in enumerate(slides, 1):
            is_hidden = slide._element.get("show", "1").lower() not in ("1", "true", "on")
            if is_hidden:
                hidden_count += 1
                if not hidden:
                    continue
            print(f"第 {i} 页" + ("（隐藏页）" if is_hidden else ""), file=text)
            for shape in slide_shapes(slide.shapes):
                if shape.has_text_frame:
                    print(plain_text(shape.text), file=text)
                elif shape.has_table:
                    for row in shape.table.rows:
                        print("\t".join(plain_text(c.text) for c in row.cells), file=text)
            if notes and (body := speaker_notes(slide)):
                print("演讲者备注", body, sep="\n", file=text)
                note_count += 1
            progress(25 + i * 70 // count)
    included = count if hidden else count - hidden_count
    require(included, "所有幻灯片都已隐藏。需要提取时，请勾选「包含隐藏页」。")
    summary = [f"已提取 {included} 页的文本框和表格，含组合形状，不含图片"]
    if hidden_count:
        summary.append(f"{'包含' if hidden else '跳过'} {hidden_count} 张隐藏页")
    summary.append(f"含 {note_count} 页演讲者备注" if notes else "未提取演讲者备注")
    return "，".join(summary)
