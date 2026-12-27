"""Resolve repeated and updated files in the conversion list without changing the disk."""

from pathlib import Path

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


def skipped_names(duplicates):
    return [f"{Path(item['path']).name} · 重复文件，已跳过" for item in duplicates]


def report_import(page, errors, duplicates=(), changes=()):
    """A skipped duplicate must not hide a failed read, or vice versa."""
    if changes:
        return offer_updates(page, changes, errors, duplicates)
    if not duplicates:
        if errors:
            title = errors[0] if len(errors) == 1 else f"{len(errors)} 个文件未能打开"
            page.host.message(title, details="\n".join(errors))
        return

    def include():
        page.loaded({"items": duplicates}, allow_duplicates=True)
        report_import(page, errors)

    title = f"已跳过 {len(duplicates)} 个重复文件"
    details = ""
    if errors:
        title = f"未打开{len(errors)} · 重复{len(duplicates)}"
        details = "\n".join([*errors, *skipped_names(duplicates)])
    page.host.message(title, "仍然添加", include, details=details)
    if errors:
        tip = f"只添加跳过的 {len(duplicates)} 个重复文件"
        page.host.notice_extra.setToolTip(tip)
        page.host.notice_extra.setAccessibleDescription(tip)


def offer_updates(page, changes, errors, repeated):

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
            page.refresh(selected)
        if errors or repeated:
            report_import(page, errors, repeated)
        elif targets:
            page.host.message(f"列表已更新 {len(targets)} 项，请核对保存选项。", owner=page)
        else:
            page.host.message("原来的文件已移出列表。")

    skipped = len(errors) + len(repeated)
    title = f"变更{len(changes)} · 跳过{skipped}" if skipped else f"{len(changes)} 个文件已变更"
    lines = []
    for item, rows in changes:
        note = "更新后保留原位置" if len(rows) == 1 else f"列表中的 {len(rows)} 处将一起更新"
        lines.append(f"{Path(item['path']).name} · {note}")
    details = "\n".join([*lines, *errors, *skipped_names(repeated)])
    page.host.message(title, "更新列表", update, timeout=0, details=details, details_action="查看变更")
    tip = "保留原来的顺序和选择，只更新列表中已变更的文件"
    page.host.notice_extra.setToolTip(tip)
    page.host.notice_extra.setAccessibleDescription(tip)
