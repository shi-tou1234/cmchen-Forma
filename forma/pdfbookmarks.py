"""Rebuild page bookmarks without copying actions or source file paths."""

from .core import MAX_PAGES


def has_bookmarks(doc):
    # A PDF can have an empty Outlines dictionary. Avoid reading every title
    # merely to decide whether an export option is relevant.
    return doc.xref_get_key(doc.pdf_catalog(), "Outlines/First")[0] in ("xref", "dict")


def remap(rows, mapping):
    levels = []
    for level, title, original in rows:
        # Even a discarded row ends the previous sibling's subtree.
        # Promote descendants of omitted parents to the nearest kept one.
        while levels and levels[-1] >= level:
            levels.pop()
        if original in mapping and title.strip():
            levels.append(level)
            yield [len(levels), title, mapping[original]]


def preview_bookmarks(doc, item):
    """Send only bounded labels and local page numbers to the read-only picker."""
    labels = item["bookmarks"] = []
    if not has_bookmarks(doc):
        return
    pages = {n: n for n in range(1, len(doc) + 1)}
    for level, title, page in remap(doc.get_toc(), pages):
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
                self.outlines[source] = self.inputs[source].get_toc()
            result.extend(remap(self.outlines[source], mapping))
        if result:
            doc.set_toc(result)
            self.count += len(result)

    def summary(self):
        return f"保留 {self.count} 条书签" if self.count else "没有指向导出页面的书签"
