"""Rebuild page bookmarks without copying actions or source file paths."""

import pymupdf as fitz

from .core import MAX_PAGES
from .errors import FormaError

OUTLINE_ERRORS = (ValueError, RuntimeError, IndexError, TypeError, fitz.mupdf.FzErrorBase)


def has_bookmarks(doc):
    # A PDF can have an empty Outlines dictionary. Avoid reading every title
    # merely to decide whether an export option is relevant.
    try:
        return doc.xref_get_key(doc.pdf_catalog(), "Outlines/First")[0] in ("xref", "dict")
    except OUTLINE_ERRORS:
        return False


def chapter_pages(doc):
    """Expose only distinct, top-level local page numbers to the workspace."""
    try:
        count = len(doc)
        return sorted({
            page for level, title, page in doc.get_toc()
            if level == 1 and 1 <= page <= count and title.strip()
        })
    except OUTLINE_ERRORS:
        return []


class Outline:
    """Index the page destinations and the end of each subtree once per input."""

    def __init__(self, rows):
        self.rows = rows
        self.by_page = {}
        self.ends = [len(rows)] * len(rows)
        ancestors = []
        for i, (level, title, page) in enumerate(rows):
            # Even a discarded row ends the previous sibling's subtree.
            while ancestors and rows[ancestors[-1]][0] >= level:
                self.ends[ancestors.pop()] = i
            ancestors.append(i)
            if page > 0 and title.strip():
                self.by_page.setdefault(page, []).append(i)

    def remap(self, mapping):
        # Revisit only this part's entries, in the original outline order.
        indices = sorted(i for page in mapping for i in self.by_page.get(page, ()))
        ends = []
        for i in indices:
            while ends and ends[-1] <= i:
                ends.pop()
            ends.append(self.ends[i])
            _, title, page = self.rows[i]
            yield [len(ends), title, mapping[page]]


def preview_bookmarks(doc, item):
    """Send only bounded labels and local page numbers to the read-only picker."""
    labels = item["bookmarks"] = []
    if not has_bookmarks(doc):
        return
    try:
        outline = Outline(doc.get_toc())
    except OUTLINE_ERRORS:
        item["bookmark_error"] = True
        return
    pages = {n: n for n in range(1, len(doc) + 1)}
    for level, title, page in outline.remap(pages):
        if len(labels) >= MAX_PAGES:
            item["bookmarks_truncated"] = True
            break
        title = " ".join(title.split())
        labels.append([level, title[:159] + "…" if len(title) > 160 else title, page])


class Bookmarks:
    def __init__(self, inputs):
        self.inputs = inputs
        self.outlines = {}
        self.count = 0

    def apply(self, doc, pages):
        # Group by the order in which documents first appear in this output.
        # A duplicated page has one destination, its first exported copy.
        positions = {}
        for number, (source, index, _) in enumerate(pages, 1):
            if self.inputs[source] is not None:
                positions.setdefault(source, {}).setdefault(index + 1, number)

        result = []
        for source, mapping in positions.items():
            if source not in self.outlines:
                # The simple form contains only level, title and a local page
                # number. External actions have no positive page to map.
                try:
                    self.outlines[source] = Outline(self.inputs[source].get_toc())
                except OUTLINE_ERRORS as exc:
                    raise FormaError("无法读取书签，请关闭「保留 PDF 书签」后重试。") from exc
            result.extend(self.outlines[source].remap(mapping))
        if result:
            try:
                doc.set_toc(result)
            except OUTLINE_ERRORS as exc:
                raise FormaError("无法写入书签，请关闭「保留 PDF 书签」后重试。") from exc
            self.count += len(result)

    def summary(self):
        return f"保留 {self.count} 条书签" if self.count else "没有指向导出页面的书签"
