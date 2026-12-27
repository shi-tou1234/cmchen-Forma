"""File metadata shared by import, preview and queued jobs. Never hash or reread whole files."""

from .core import require
from .errors import MISSING, FormaError


CHANGED = "源文件已变更，请重新导入。"


def source_info(path, kind=None, *, info=None):
    info = info if info is not None else path.stat()
    # File IDs may exceed a signed 64-bit Qt integer. Some filesystems report no ID.
    identity = f"{info.st_dev}:{info.st_ino}" if info.st_ino else None
    return dict(kind=kind, path=str(path), bytes=info.st_size, mtime=info.st_mtime_ns, file_id=identity)


def source_checks(items):
    return dict(
        mtimes=[item["mtime"] for item in items],
        sizes=[item["bytes"] for item in items],
        file_ids=[item.get("file_id") for item in items],
    )


def verify_sources(job, paths, message=CHANGED):
    # Individual worker requests may only have timestamps, or no previous read at all.
    if not any(job.get(key) is not None for key in ("mtimes", "sizes", "file_ids")):
        return
    try:
        current = source_checks([source_info(path) for path in paths])
    except FileNotFoundError as error:
        raise FormaError(MISSING) from error
    for key, actual in current.items():
        expected = job.get(key)
        if expected is None:
            continue
        require(isinstance(expected, list) and len(expected) == len(paths), message)
        for old, new in zip(expected, actual, strict=True):
            if key != "file_ids" or old is not None:
                require(old == new, message)
