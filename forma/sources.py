"""File metadata shared by import, preview and queued jobs. Never hash or reread whole files."""

import os
import stat
from typing import NamedTuple

from .core import require
from .errors import MISSING, FormaError


CHANGED = "源文件已变更，请重新导入。"
CHECK_FIELDS = {"mtimes": "mtime", "sizes": "bytes", "file_ids": "file_id", "change_times": "change_time"}


if os.name == "nt":
    import ctypes as ct

    # FILE_STAT_INFORMATION. Python's Windows st_ctime is the creation time.
    class _FileStat(ct.Structure):
        _fields_ = [
            (name, ct.c_int64)
            for name in ("file_id", "created", "accessed", "written", "changed", "allocated", "size")
        ] + [(name, ct.c_uint32) for name in ("attributes", "reparse", "links", "access")]

    _stat_by_name = getattr(ct.WinDLL("kernel32.dll"), "GetFileInformationByName", None)
    if _stat_by_name:
        _stat_by_name.argtypes = [ct.c_wchar_p, ct.c_int, ct.POINTER(_FileStat), ct.c_uint32]
        _stat_by_name.restype = ct.c_int


def change_time(path, info):
    if os.name != "nt":
        return info.st_ctime_ns
    # Older Windows versions and some volumes only expose the ordinary stat fields.
    if _stat_by_name and stat.S_ISREG(info.st_mode):
        data = _FileStat()
        if _stat_by_name(str(path), 0, ct.byref(data), ct.sizeof(data)):  # FileStatByNameInfo
            return data.changed or None
    return None


def source_info(path, kind=None, *, info=None):
    info = info if info is not None else path.stat()
    # File IDs may exceed a signed 64-bit Qt integer. Some filesystems report no ID.
    identity = f"{info.st_dev}:{info.st_ino}" if info.st_ino else None
    return dict(
        kind=kind, path=str(path), bytes=info.st_size, mtime=info.st_mtime_ns,
        file_id=identity, change_time=change_time(path, info),
    )


class FileVersion(NamedTuple):
    mtime: int
    bytes: int
    file_id: str | None
    change_time: int | None


def file_version(item):
    return FileVersion(item["mtime"], item["bytes"], item.get("file_id"), item.get("change_time"))


def source_key(item):
    return item["path"], file_version(item)


def require_current(path, item, message=CHANGED):
    require(file_version(source_info(path)) == file_version(item), message)


def check_batch(paths, items):
    try:
        for path, item in zip(paths, items, strict=True):
            require_current(path, item)
    except FileNotFoundError as error:
        raise FormaError(MISSING) from error


def source_checks(items):
    return {key: [item.get(field) for item in items] for key, field in CHECK_FIELDS.items()}


def verify_items(job, items, message=CHANGED):
    # Individual worker requests may only have timestamps, or no previous read at all.
    for key, field in CHECK_FIELDS.items():
        expected = job.get(key)
        if expected is None:
            continue
        require(isinstance(expected, list) and len(expected) == len(items), message)
        for old, item in zip(expected, items, strict=True):
            if old is not None or field in ("mtime", "bytes"):
                require(old == item[field], message)


def checked_sources(job, paths):
    try:
        items = [source_info(path) for path in paths]
    except FileNotFoundError as error:
        raise FormaError(MISSING) from error
    verify_items(job, items)
    return items
