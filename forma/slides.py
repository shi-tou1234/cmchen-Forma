"""Local extraction of editable slide content, without a layout engine."""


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


def extract_text(source, output, progress):
    from pptx import Presentation

    slides = Presentation(source).slides
    count = len(slides)
    with output.open("w", encoding="utf-8") as text:
        for i, slide in enumerate(slides, 1):
            print(f"第 {i} 页", file=text)
            for shape in slide_shapes(slide.shapes):
                if shape.has_text_frame:
                    print(plain_text(shape.text), file=text)
                elif shape.has_table:
                    for row in shape.table.rows:
                        print("\t".join(plain_text(c.text) for c in row.cells), file=text)
            progress(25 + i * 70 // count)
    return f"已提取 {count} 页的文本框和表格，含组合形状，不含图片和备注"
