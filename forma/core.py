"""Content checks, supported routes and job contract."""

import codecs
import csv
import os
import re
import shutil
import stat
import sys
import zipfile
from functools import lru_cache
from pathlib import Path, PurePosixPath

import olefile
from defusedxml import ElementTree as ET

from .errors import BAD_ARCHIVE, MISSING, FormaError

HOME = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
DATA = Path(getattr(sys, "_MEIPASS", HOME)) / "assets"
TESS = DATA / "tessdata"
RASTER = "png jpg webp avif heic heif bmp tiff gif ico".split()
LOSSY = ("jpg", "webp", "avif", "heic", "heif")
WITH_EXIF = LOSSY + ("png", "tiff")
COMBINED = ("merge", "join", "animate")
HEIF = HOME / "HEIF/HEIF.exe" if getattr(sys, "frozen", False) else HOME / "heif_tool.py"
if not HEIF.is_file():
    RASTER = [k for k in RASTER if k not in ("heic", "heif")]
IMAGE = RASTER + "svg psd psb raw".split()
RAW_EXTENSIONS = ("dng", "arw", "cr2", "cr3", "nef", "raf", "rw2", "orf", "pef")
IMAGE_SUFFIXES = tuple("." + k for k in (*IMAGE, "jpeg", "tif", *RAW_EXTENSIONS) if k != "raw")
PDF_INPUTS = frozenset([*IMAGE, "pdf"])
PDF_EXPORTS = ("pdf", "merge", "split")
WORD = "doc docx odt rtf txt html md".split()
SHEET = "xls xlsx ods csv".split()
SLIDE = "ppt pptx odp".split()
DOCS = WORD + SHEET + SLIDE
PDFOUT = "pdf png jpg webp txt md docx csv images split".split()
LABEL = {
    "pdf": "PDF 文档",
    "docx": "Word 文档 (.docx)",
    "doc": "旧版 Word (.doc)",
    "xlsx": "Excel 表格 (.xlsx)",
    "xls": "旧版 Excel (.xls)",
    "pptx": "PowerPoint 演示 (.pptx)",
    "ppt": "旧版演示 (.ppt)",
    "txt": "纯文字 (.txt)",
    "md": "Markdown 文本",
    "html": "网页 (.html)",
    "csv": "表格数据 (.csv)",
    "ods": "开放格式表格 (.ods)",
    "odt": "开放格式文档 (.odt)",
    "odp": "开放格式演示 (.odp)",
    "rtf": "富文本 (.rtf)",
    "png": "PNG 图片",
    "jpg": "JPG 照片",
    "webp": "WebP 图片",
    "gif": "GIF 图片",
    "ico": "图标 (.ico)",
    "forma": "图层工程 (.forma)",
    "images": "提取文档中的图片",
    "frames": "每帧存为一张图片",
    "split": "拆分 PDF",
    "join": "拼成一张长图",
    "animate": "制作 GIF 动图",
    "pack": "压缩包",
    "rename": "重命名副本",
    "merge": "合成一份 PDF",
}


def destination(k, kinds):
    group = set(kinds)
    if k == "frames" and "tiff" in group:
        return "每页转成 PNG 图片" if group == {"tiff"} else "每页或每帧转成 PNG 图片"
    if group == {"pdf"}:
        return {
            "pdf": "另存为 PDF",
            "docx": "转成可编辑的 Word",
            "csv": "提取表格 (.csv)",
            "txt": "提取文字 (.txt)",
            "md": "提取文字 (.md)",
        }.get(k, "每页转成 " + label(k) if k in RASTER else label(k))
    if group <= set(SLIDE) and k in ("jpg", "png"):
        return "每页转成 " + label(k)
    if group == {"pptx"} and k in ("txt", "md"):
        return "按页提取文字 (.txt)" if k == "txt" else "按页提取 Markdown (.md)"
    if k == "pdf" and len(kinds) > 1:
        return "分别存为 PDF"
    return label(k)


MAX_SIZE = 512 * 1024**2
INVALID_PROJECT = "图层工程损坏或内容不完整，请尝试打开另一份副本。"
MAX_PIXELS = 60_000_000
MAX_PAGES = 2000
MAX_WORKSPACE_PAGES = 500
MAX_PACK_FILES = MAX_PAGES  # One ZIP can contain a complete page-by-page export.
MAX_OUTPUT = 2 * 1024**3
MAX_NAME = 160
MAX_FILENAME_UNITS = 255


def label(k):
    return LABEL.get(k, k.upper())


def has_project_suffix(path):
    """Hint for routing and error messages. The worker identifies the container independently."""
    return Path(path).suffix.lower() == ".forma"


def require(ok, why):
    if not ok:
        raise FormaError(why)


def split_ranges(count, every=1, after=None):
    """Half-open page intervals, in the order actually exported."""
    require(1 <= count <= MAX_PAGES, "请选择 1 至 2000 页")
    if after is not None:
        require(count > 1, "至少需要两页才能指定拆分位置")
        require(isinstance(after, str) and len(after) <= 2048, "拆分位置格式无效")
        bounds = [0]
        for part in after.replace("，", ",").split(","):
            part = part.strip()
            require(re.fullmatch("[0-9]{1,4}", part), "请输入拆分页码，用逗号隔开")
            end = int(part)
            require(1 <= end < count, f"拆分位置须在第 1 至 {count - 1} 页之间")
            require(end > bounds[-1], "拆分页码须从小到大填写，不能重复")
            bounds.append(end)
        bounds.append(count)
        return list(zip(bounds, bounds[1:]))
    require(type(every) is int and 1 <= every <= MAX_PAGES, "每份页数应在 1 到 2000 之间")
    return [(start, min(start + every, count)) for start in range(0, count, every)]


def check_pixels(w, h):
    require(
        0 < w <= 60000 and 0 < h <= 60000 and w * h <= MAX_PIXELS,
        "尺寸过大或为空，单张最多 6000 万像素，单边 ≤ 60000",
    )


def output_stem(name, target):
    ext = {
        "merge": "pdf",
        "join": "png",
        "animate": "gif",
        "frames": "png",
        "split": "pdf",
        "pack": "zip",
    }.get(target, target)
    name = name.strip()
    suffix = Path(name).suffix[1:].lower()
    if {"jpeg": "jpg", "tif": "tiff", "htm": "html"}.get(suffix, suffix) == ext:
        return name[: -(len(suffix) + 1)].rstrip()
    return name


def safe_name(name, *, limit=MAX_NAME):
    name = name.strip()
    require(
        0 < len(name) <= limit
        and len(name.encode("utf-16-le")) <= 2 * MAX_FILENAME_UNITS
        and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
        and not name.endswith(".")
        and not re.match(r"(?i)^(?:con|nul|prn|aux|com\d|lpt\d)(?:\.|$)", name),
        "请使用有效的文件名，不能含路径、系统保留字或特殊符号",
    )
    return name


def numbered_name(name, n, *, limit=MAX_NAME):
    """Number a valid filename, keeping its extension and any trailing page number."""
    original = safe_name(name, limit=limit)
    if n == 1:
        return original
    path = Path(original)
    stem = path.stem
    suffix = f" ({n}){path.suffix}"
    room = min(len(stem), limit - len(suffix))
    while room > 0:
        if room == len(stem):
            candidate = stem
        else:
            tail = min(16, (room - 1) // 2)
            candidate = stem[: room - tail - 1] + "…" + (stem[-tail:] if tail else "")
        if len((candidate + suffix).encode("utf-16-le")) <= 2 * MAX_FILENAME_UNITS:
            return safe_name(candidate + suffix, limit=limit)
        room -= 1
    raise FormaError("文件扩展名过长，无法自动编号")


def reserve_name(name, used, counters, *, existing=(), limit=MAX_NAME):
    """Reserve the next available name for a rename preview or ZIP entry."""
    key = name.casefold()
    n = counters.get(key, 1)
    while True:
        filename = numbered_name(name, n, limit=limit)
        folded = filename.casefold()
        if folded not in used and folded not in existing:
            used.add(folded)
            counters[key] = n + 1
            return filename
        n += 1


def local(path):
    p = Path(path).expanduser()
    require(not str(p).startswith(("\\\\", "//")), "只支持本地文件")
    p = p.resolve()
    require(not str(p).startswith(("\\\\", "//")), "请先复制到本机磁盘")
    return p


def office():
    # PATH can contain many slow locations. Search it only as a fallback.
    for exe in [
        HOME / "LibreOffice/program/soffice.exe",
        Path(os.environ.get("PROGRAMFILES", "/")) / "LibreOffice/program/soffice.exe",
        Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
    ]:
        if exe.is_file():
            return exe.resolve()
    fallback = shutil.which("soffice")
    if fallback and Path(fallback).is_file():
        return Path(fallback).resolve()


ENGINES = {"auto": "自动选择", "lo": "LibreOffice", "ms": "Microsoft Office", "wps": "WPS Office"}
COM_APPS = {
    "ms": {"docx": "Word.Application", "xlsx": "Excel.Application", "pptx": "PowerPoint.Application"},
    "wps": {"docx": "KWPS.Application", "xlsx": "KET.Application", "pptx": "KWPP.Application"},
}


@lru_cache
def registered(progid):
    if os.name != "nt":
        return False
    import winreg

    try:
        clsid = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, progid + r"\CLSID")
        return bool(winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, "CLSID\\" + clsid + r"\LocalServer32"))
    except OSError:
        return False


def renderer(kind, engine="auto", *, has_lo=None):
    if engine in ("auto", "lo") and (office() if has_lo is None else has_lo):
        return "lo"
    for key, apps in COM_APPS.items():
        if engine in ("auto", key) and kind in apps and registered(apps[kind]):
            return key
    return None


def targets(k, engine="auto", *, has_lo=None):
    if k in IMAGE:
        return RASTER + ["pdf"] + (["frames"] if k in ("gif", "tiff") else [])
    if k == "pdf":
        return PDFOUT.copy()
    if k not in DOCS:
        return []
    if has_lo is None:
        has_lo = bool(office())
    groups = (WORD, SHEET, SLIDE) if has_lo else (("txt", "md", "html", "docx"), ("xlsx", "csv"))
    group = next((g for g in groups if k in g), ())
    result = [x for x in group if x != k]
    # Only Office formats supported by COM follow the user's engine selection.
    if (has_lo and k not in COM_APPS["ms"]) or renderer(k, engine, has_lo=has_lo):
        result.insert(0, "pdf")
        if k in SLIDE:
            result.extend(["png", "jpg"])
    if k == "pptx":
        result.extend(["txt", "md"])
    return result


def choices(kinds, engine="auto"):
    if not kinds:
        return []
    # Share detection only within this calculation. Recheck on the next action.
    unique = set(kinds)
    has_lo = not unique.isdisjoint(DOCS) and bool(office())
    common = targets(kinds[0], engine, has_lo=has_lo)
    for k in unique - {kinds[0]}:
        allowed = targets(k, engine, has_lo=has_lo)
        common = [x for x in common if x in allowed]
    if len(kinds) > 1:
        if all(k in IMAGE for k in kinds):
            common = [*COMBINED, *common]
        elif PDF_INPUTS.issuperset(kinds):
            common = ["merge"] + common
    return common


def read_text(path):
    require(path.stat().st_size <= 16 * 1024**2, "纯文本上限为 16 MiB")
    return decode_text(path.read_bytes())


def decode_text(data, *, partial=False):
    """An incomplete prefix may end in the middle of an encoded character."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    else:
        require(b"\0" not in data, "无法识别的二进制内容。若为文本，请另存为 UTF-8 后重试。")
        encodings = ("utf-8-sig", "gb18030")
    for enc in encodings:
        try:
            return codecs.getincrementaldecoder(enc)().decode(data, final=not partial)
        except UnicodeError:
            pass
    raise FormaError("无法识别文本编码，请另存为 UTF-8、UTF-16 或 GB18030。")


def inspect_zip(p):
    from .project import MANIFEST, inspect_archive

    with zipfile.ZipFile(p) as z:
        names = set()
        total = 0
        require(len(z.filelist) <= 10000, "文档含过多压缩项")
        members = z.namelist()
        if MANIFEST in members and "layers/00.rgba" in members:
            inspect_archive(z)
            return "forma"
        for info in z.infolist():
            s = info.filename.replace("\\", "/").lower()
            total += info.file_size
            require(
                total <= 768 * 1024**2
                and info.file_size <= 256 * 1024**2
                and info.file_size <= max(1024**2, info.compress_size * 500),
                "压缩比或展开尺寸过大",
            )
            require(
                ".." not in PurePosixPath(s).parts
                and not s.startswith("/")
                and ":" not in s
                and s not in names,
                "文档包路径异常",
            )
            require(
                not info.flag_bits & 1
                and not re.search(
                    r"(vbaproject|macrosheets/|activex/|^basic/|^scripts/|externallinks/|embeddings/|connections\.xml)",
                    s,
                ),
                "不支持加密包、宏、外部数据或嵌入对象",
            )
            names.add(s)
            if s.endswith(".rels"):
                require(info.file_size <= 4 * 1024**2, "关系文件过大")
                for rel in ET.fromstring(z.read(info)):
                    if rel.get("TargetMode", "").lower() == "external":
                        require(
                            rel.get("Type", "").endswith("/hyperlink")
                            and rel.get("Target", "").lower().startswith(("mailto:", "https://", "http://")),
                            "文档引用外部资源",
                        )
            if s.endswith(".xml"):
                with z.open(info) as fh:
                    prev = b""
                    while part := fh.read(262144):
                        chunk = prev + part.lower()
                        require(
                            not any(
                                x in chunk
                                for x in (
                                    b"<!doctype",
                                    b"<!entity",
                                    b"macroenabled",
                                    b"ddeauto",
                                    b"ddelink",
                                    b"webservice(",
                                    b"includepicture ",
                                    b"includetext ",
                                    b"<office:scripts>",
                                    b"<script:event-listener",
                                    b"<table:table-source",
                                )
                            ),
                            "文档包含活动内容或外部数据",
                        )
                        if s == "content.xml":
                            require(
                                not re.search(
                                    rb'<(?:draw:image|text:section-source|draw:object)\b[^>]+xlink:href="(?:[a-z]+:|/|\.\.)',
                                    chunk,
                                ),
                                "文档引用外部资源",
                            )
                        prev = chunk[-512:]
        if "[content_types].xml" in names:
            for key, k in [
                ("word/document.xml", "docx"),
                ("xl/workbook.xml", "xlsx"),
                ("ppt/presentation.xml", "pptx"),
            ]:
                if key in names:
                    return k
        if "mimetype" in names and "content.xml" in names:
            mime = z.read("mimetype").decode()
            for k, s in [("odt", "text"), ("ods", "spreadsheet"), ("odp", "presentation")]:
                if mime == "application/vnd.oasis.opendocument." + s:
                    return k
    raise FormaError(INVALID_PROJECT if has_project_suffix(p) else "无法识别的 Office 文档包")


def binary_kind(p):
    try:
        info = p.stat()
    except FileNotFoundError as error:
        raise FormaError(MISSING) from error
    require(stat.S_ISREG(info.st_mode), "请选择普通文件，不能直接打开文件夹或设备。")
    require(info.st_size > 0, "文件为空，请重新下载或另存一份。")
    require(info.st_size <= MAX_SIZE, f"文件超过 {MAX_SIZE // 1024**2} MiB，请选择较小的副本。")
    with p.open("rb") as f:
        b = f.read(8192)
    ext = p.suffix.lower()[1:]
    if b.startswith(b"%PDF-"):
        return "pdf"
    if b.startswith(b"PK\x03\x04"):
        try:
            return inspect_zip(p)
        except zipfile.BadZipFile as error:
            raise FormaError(INVALID_PROJECT if has_project_suffix(p) else BAD_ARCHIVE) from error
    if b.startswith(olefile.MAGIC):
        with olefile.OleFileIO(str(p)) as db:
            require(
                not any(
                    any(
                        x.lower() in ("vba", "macros", "_vba_project_cur", "encryptedpackage", "objectpool")
                        for x in a
                    )
                    for a in db.listdir()
                ),
                "不支持宏、嵌入对象或加密 Office",
            )
            for s, k in [
                ("WordDocument", "doc"),
                ("Workbook", "xls"),
                ("Book", "xls"),
                ("PowerPoint Document", "ppt"),
            ]:
                if db.exists(s):
                    return k
        raise FormaError("未知的复合文档")
    if b.startswith(b"{\\rtf"):
        require(
            p.stat().st_size < 32 * 1024**2
            and not re.search(rb"\\(?:object|objdata|field|filetbl|datastore)\b", p.read_bytes(), re.I),
            "RTF 含活动字段或过大",
        )
        return "rtf"
    if b.startswith(b"8BPS"):
        return "psb" if b[4:6] == b"\0\2" else "psd"
    if ext in RAW_EXTENSIONS and b.startswith((b"II", b"MM", b"FUJIFILM", b"\0\0\0")):
        return "raw"
    if b[4:8] == b"ftyp":
        if b"avif" in b[:64] or b"avis" in b[:64]:
            return "avif"
        if b[8:12] in (b"mif1", b"heic", b"heix", b"msf1", b"hevc"):
            require(HEIF.is_file(), "未找到本机 HEIF 组件")
            return "heic"
    for sig, k in [
        (b"\x89PNG\r\n\x1a\n", "png"),
        (b"\xff\xd8\xff", "jpg"),
        (b"GIF87a", "gif"),
        (b"GIF89a", "gif"),
        (b"BM", "bmp"),
        (b"II*\0", "tiff"),
        (b"MM\0*", "tiff"),
        (b"\0\0\1\0", "ico"),
    ]:
        if b.startswith(sig):
            # Text such as BM001 shares BMP's prefix, but not its binary header.
            if k == "bmp" and b"\0" not in b[:18]:
                continue
            return k
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    return None


def check_text_controls(text, *, csv_input=False):
    # A text document may contain form feeds and vertical tabs. An XLSX cell cannot.
    pattern = r"[\0-\x08\x0b\x0c\x0e-\x1f]" if csv_input else r"[\0-\x08\x0e-\x1f]"
    require(not re.search(pattern, text), "文件内容含不支持的控制字符，请清理后重新导入。")


def check_csv_text(text):
    check_text_controls(text, csv_input=True)
    require(any(x in text for x in ",;\t\r\n"), "CSV 缺少字段或行分隔符")


def detect(p):
    p = local(p)
    if kind := binary_kind(p):
        return kind
    ext = p.suffix.lower()[1:]
    s = read_text(p)
    if ext == "csv":
        # Markup and heading characters are ordinary CSV cell contents.
        check_csv_text(s)
        return "csv"
    check_text_controls(s)
    if re.search(r"<svg(?:\s|>)", s[:4096], re.I):
        require(ET.fromstring(s).tag.split("}")[-1] == "svg", "SVG 结构不正确")
        return "svg"
    require(ext != "forma", INVALID_PROJECT)
    if re.search(r"^\s*(?:<!doctype html|<html\b|<head\b|<body\b|<p\b|<h[1-6]\b|<table\b)", s, re.I):
        return "html"
    if ext in ("md", "markdown") or re.search(r"^#{1,6} ", s, re.M):
        return "md"
    if ext in ("txt", "htm", "html", "log"):
        return "txt"
    try:
        csv.Sniffer().sniff(s[:4096], delimiters=",;\t")
        return "csv"
    except csv.Error:
        raise FormaError("不支持的格式，纯文本请使用 .txt 或 .md") from None


def size(n):
    for u in ["B", "KB", "MB", "GB"]:
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"
