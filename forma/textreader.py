"""Plain-text result pages. Never parse markup or return an entire long document."""

import re

from .core import binary_kind, read_text, require

PART_SIZE = 30_000
TEXT_KINDS = {"txt": "txt", "log": "txt", "md": "md", "markdown": "md", "html": "html", "htm": "html"}


def text_kind(path):
    return TEXT_KINDS.get(path.suffix.lower()[1:])


def find_text(text, query, offset, backward):
    """Find one literal occurrence without collecting or case-folding the whole book."""
    if backward:
        # Search from the end without an array of every matching position.
        text, query, offset = text[::-1], query[::-1], len(text) - offset
    pattern = re.compile(re.escape(query), re.IGNORECASE)
    hit = pattern.search(text, offset)
    wrapped = hit is None and offset > 0
    if wrapped:
        hit = pattern.search(text)
    if not hit:
        return None, False
    pos = len(text) - hit.end() if backward else hit.start()
    return [pos, pos + len(query)], wrapped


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
    query = options.get("query", "")
    backward = options.get("backward", False)
    require(
        isinstance(query, str) and len(query) <= 160 and not re.search(r"[\r\n\0]", query),
        "查找内容限单行 160 字以内。",
    )
    require(type(backward) is bool, "查找方向无效。")
    offset = options.get("offset", min(len(text), start + PART_SIZE) if backward else start)
    require(type(offset) is int and 0 <= offset <= len(text), "查找位置超出范围。")
    match, wrapped = find_text(text, query, offset, backward) if query else (None, False)
    if match:
        part = match[0] // PART_SIZE + 1
        # A hit can start in one part and end in the next. Shift just enough
        # to show the entire hit without exceeding the result size limit.
        start = max((part - 1) * PART_SIZE, match[1] - PART_SIZE)
    return dict(
        kind=kind,
        part=part,
        parts=parts,
        length=len(text),
        start=start,
        text=text[start : start + PART_SIZE],
        match=match,
        wrapped=wrapped,
        line=1 + text.count("\n", 0, match[0]) if match else None,
    )
