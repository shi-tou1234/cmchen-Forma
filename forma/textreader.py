"""Plain-text result pages. Never parse markup or return an entire long document."""

import re

from .core import binary_kind, read_text, require

PART_SIZE = 30_000
TEXT_KINDS = {"txt": "txt", "log": "txt", "md": "md", "markdown": "md", "html": "html", "htm": "html"}


def text_kind(path):
    return TEXT_KINDS.get(path.suffix.lower()[1:])


def read_part(path, options):
    kind = text_kind(path)
    require(kind and not binary_kind(path), "此文件已不是可预览的文本，请检查所在目录。")
    text = read_text(path)
    require(not re.search(r"[\0-\x08\x0e-\x1f]", text), "文件内容无法识别")
    # Match Qt's line endings so offsets stay stable across CRLF and LF inputs.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    parts = max(1, (len(text) + PART_SIZE - 1) // PART_SIZE)
    part = options.get("part", 1)
    require(type(part) is int and 1 <= part <= parts, "请选择有效的文本段号。")
    start = (part - 1) * PART_SIZE
    return dict(
        kind=kind, part=part, parts=parts, length=len(text), start=start, text=text[start : start + PART_SIZE]
    )
