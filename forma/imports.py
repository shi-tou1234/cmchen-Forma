"""Resolve repeated and updated files in the conversion list without changing the disk."""

from pathlib import Path

from .notice import report_import
from .sources import file_version


def partition(items, incoming):
    """One incoming path can refresh several intentional copies in the list."""
    known = {}
    for row in items:
        known.setdefault(Path(row["path"]), []).append(row)
    added, repeated, changes = [], [], []
    for item in incoming:
        path = Path(item["path"])
        rows = known.get(path)
        if rows is None:
            added.append(item)
        else:
            stale = [
                row for row in rows
                if "mtime" in row and "mtime" in item and file_version(row) != file_version(item)
            ]
            if stale:
                changes.append((item, stale))
            else:
                repeated.append(item)
        # Repeated paths within this import are still opt-in.
        known[path] = []
    return added, repeated, changes


def finish_import(page, errors, repeated, changes):
    if not changes:
        return report_import(page, errors, repeated)

    def update():
        # The list can move or shrink while the notice is open. Only update
        # the rows which were present when the user saw the offer.
        replacements = {id(old): new for new, rows in changes for old in rows}
        targets = {i: replacements[id(row)] for i, row in enumerate(page.items) if id(row) in replacements}
        if targets:
            selected = page.indices()
            page.checkpoint("更新")
            for i, item in targets.items():
                page.items[i] = item.copy()
            page.refresh(selected, updating=True)
        if errors or repeated:
            report_import(page, errors, repeated)
        elif targets:
            page.host.message(f"已更新 {len(targets)} 行，请核对保存选项。")
        else:
            page.host.message("原来的文件已移出列表。")

    skipped = len(errors) + len(repeated)
    title = f"变更{len(changes)} · 跳过{skipped}" if skipped else f"{len(changes)} 个文件已变更"
    lines = [f"{Path(item['path']).name} · 已变更，可原位更新 {len(rows)} 行" for item, rows in changes]
    lines.extend(errors)
    lines.extend(f"{Path(item['path']).name} · 重复文件，已跳过" for item in repeated)
    page.host.message(title, "更新列表", update, timeout=0, details="\n".join(lines))
    tip = "保留原来的顺序和选择，只更新列表中已变更的文件"
    page.host.notice_extra.setToolTip(tip)
    page.host.notice_extra.setAccessibleDescription(tip)
