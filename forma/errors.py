"""Only messages written for Forma users may cross the worker/UI boundary verbatim."""

import errno
from subprocess import TimeoutExpired
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile


class FormaError(ValueError):
    """A displayable validation error, without paths, diagnostics or document content."""


MISSING = "文件已移动或不存在，请检查所在目录。"
BAD_IMAGE = "图片无法读取，请检查文件是否完整及是否有读取权限。"
BAD_ARCHIVE = "文档包损坏或内容不完整，请重新下载或另存一份。"
CANCELLED = "任务已取消"
TIMEOUT = "任务超时，可在设置中延长时限"
OUTPUT_FOLDER = "请设置完整的输出目录"


def error_text(error):
    if isinstance(error, FormaError):
        return str(error)
    if isinstance(error, InterruptedError):
        return CANCELLED
    if isinstance(error, TimeoutError):
        return TIMEOUT
    if isinstance(error, TimeoutExpired):
        return "处理组件响应超时，请减少单次处理的文件数量后重试。"
    if isinstance(error, FileNotFoundError):
        return MISSING
    if isinstance(error, PermissionError):
        return "无法访问文件，请检查读写权限或关闭占用它的程序。"
    if isinstance(error, MemoryError):
        return "可用内存不足，请减小文件尺寸或分批处理。"
    if isinstance(error, BadZipFile):
        return BAD_ARCHIVE
    if isinstance(error, ParseError):
        return "文档结构不完整，请用原程序重新另存后再导入。"
    if isinstance(error, RuntimeError):
        import pymupdf

        if isinstance(error, pymupdf.FileNotFoundError):
            return MISSING
        if isinstance(error, pymupdf.FileDataError):
            return "PDF 无法读取，请检查文件是否完整或重新下载。"

    from PIL import Image, UnidentifiedImageError

    if isinstance(error, Image.DecompressionBombError):
        return "图片像素过多，请缩小尺寸后再导入。"
    if isinstance(error, UnidentifiedImageError):
        return BAD_IMAGE
    if isinstance(error, OSError):
        if error.errno == errno.ENOSPC:
            return "磁盘空间不足，请清理空间或更换保存位置。"
        return "无法读写文件，请检查文件是否完整及所在目录能否访问。"
    return "未能处理文件，请检查文件是否完整或另存一份后重试。"
