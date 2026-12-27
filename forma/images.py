"""Raster loading and loss-aware image export."""

import io
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from defusedxml import ElementTree as ET
from PIL import ExifTags, Image, ImageChops, ImageOps

from .core import HEIF, MAX_PAGES, MAX_PIXELS, check_pixels, require, size
from .errors import BAD_IMAGE, FormaError


def heif(src, dest, q=88, limit=0):
    command = [str(HEIF)] if HEIF.suffix == ".exe" else [sys.executable, str(HEIF)]
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    if os.name == "nt" and getattr(sys, "frozen", False):
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)
    proc = subprocess.run(
        command + [str(src), str(dest), "--quality", str(q), "--limit", str(limit)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    require(
        proc.returncode == 0 and dest.exists(),
        "HEIF 转换失败，请检查图片与独立组件。" + proc.stderr.decode(errors="replace")[-150:],
    )


Image.MAX_IMAGE_PIXELS = MAX_PIXELS


def light(im):
    bg = Image.new("RGB", im.size, "white")
    bg.paste(im, mask=im.getchannel("A"))
    return bg


def svg(path, width):
    import pymupdf as fitz

    require(path.stat().st_size <= 4 * 1024**2, "SVG 上限为 4 MiB")
    data = path.read_bytes()
    root = ET.fromstring(data)
    for el in root.iter():
        tag = el.tag.split("}")[-1].lower()
        require(
            tag
            in "svg g defs rect path circle ellipse line polyline polygon text tspan lineargradient radialgradient stop clippath title desc metadata".split(),
            "SVG 只允许基础形状、文本和渐变",
        )
        for attr, v in el.attrib.items():
            a = attr.split("}")[-1].lower()
            require(
                not a.startswith("on")
                and a not in ("href", "src", "base")
                and not re.search(r"@|\\|url\s*\((?!#[\w-]+\))", v, re.I),
                "SVG 含外部引用或脚本",
            )
    with fitz.open(stream=data, filetype="svg") as doc:
        page = doc[0]
        scale = width / page.rect.width if width else 1
        check_pixels(round(page.rect.width * scale), round(page.rect.height * scale))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=True)
        return Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGBA")


def tiff_count(source, limit=MAX_PAGES):
    """Read page headers up to the first excess page, without decoding pixels."""
    try:
        for index in range(1, limit + 1):
            try:
                source.seek(index)
            except EOFError:
                return index
        return limit + 1
    finally:
        source.seek(0)


def tiff_page(source, index):
    source.seek(index)
    check_pixels(*source.size)
    return ImageOps.exif_transpose(source).convert("RGBA")


def page_count(path, kind, limit=MAX_PAGES):
    if kind != "tiff":
        return 1
    with Image.open(path, formats=["TIFF"]) as source:
        return tiff_count(source, limit)


class PageReader:
    """Reuse the last TIFF directory without holding every decoded scan in memory."""

    def __init__(self, stack):
        self.source = None
        self.path = None
        stack.callback(self.close)

    def close(self):
        if self.source is not None:
            self.source.close()
            self.source = self.path = None

    def read(self, path, kind, index):
        if kind != "tiff":
            require(index == 0, "单张图片只有第一页")
            return load(path, kind)
        if path != self.path:
            self.close()
            self.source = Image.open(path, formats=["TIFF"])
            self.path = path
        return tiff_page(self.source, index)


def raster_flags(image):
    return {
        "alpha": "A" in image.getbands() or "transparency" in image.info,
        "animated": bool(getattr(image, "is_animated", False)),
    }


def load(p, k, width=0, *, details=None):
    p = Path(p)
    if k in ("heic", "heif"):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "image.png"
            heif(p, dest)
            return load(dest, "png")
    if k == "svg":
        return svg(p, width)
    if k == "raw":
        import rawpy

        with rawpy.imread(str(p)) as r:
            check_pixels(r.sizes.width, r.sizes.height)
            return Image.fromarray(r.postprocess(use_camera_wb=True)).convert("RGBA")
    if k in ("psd", "psb"):
        from psd_tools import PSDImage

        with p.open("rb") as f:
            head = f.read(22)
        check_pixels(int.from_bytes(head[18:22], "big"), int.from_bytes(head[14:18], "big"))
        doc = PSDImage.open(p)
        require(doc.has_preview(), "请用兼容模式保存 PSD/PSB 合成预览")
        return doc.topil().convert("RGBA")
    with Image.open(p, formats=["PNG", "JPEG", "WEBP", "AVIF", "BMP", "TIFF", "GIF", "ICO"]) as im:
        check_pixels(*im.size)
        if details is not None:
            details.update(raster_flags(im))
        return ImageOps.exif_transpose(im).convert("RGBA")


def preview(path, kind, details):
    """Decode the current image once and reject a version change during the read."""
    try:
        im = load(path, kind, details=details)
        details["dims"] = list(im.size)
        im.thumbnail((1300, 1000))
        im.info.pop("exif", None)
        current = path.stat()
    except FileNotFoundError as error:
        raise FormaError("图片已移动或不存在，请检查所在目录。") from error
    except OSError as error:
        raise FormaError(BAD_IMAGE) from error
    require(
        current.st_mtime_ns == details["mtime"] and current.st_size == details["bytes"],
        "图片已变更，请重新读取。",
    )
    return im


def metadata(im):
    data = im.getexif()
    result = {
        ExifTags.TAGS.get(tag, str(tag)): str(v)[:300]
        for tag, v in data.items()
        if not isinstance(v, bytes)
    }
    for sub in (ExifTags.IFD.Exif, ExifTags.IFD.GPSInfo):
        if sub in data:
            tags = ExifTags.GPSTAGS if sub == ExifTags.IFD.GPSInfo else ExifTags.TAGS
            result.update(
                {
                    tags.get(tag, str(tag)): str(v)[:300]
                    for tag, v in data.get_ifd(sub).items()
                    if not isinstance(v, bytes)
                }
            )
    return result


def edit(im, o):
    if edge := o.get("max_edge"):
        im.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    w, h = o.get("width", 0), o.get("height", 0)
    if w or h:
        both_specified = bool(w and h)
        if not w:
            w = max(1, round(h * im.width / im.height))
        if not h:
            h = max(1, round(w * im.height / im.width))
        check_pixels(w, h)
        im = (
            ImageOps.contain(im, (w, h), Image.Resampling.LANCZOS)
            if both_specified and o.get("keep", True)
            else im.resize((w, h), Image.Resampling.LANCZOS)
        )
    if o.get("cut"):
        # Remove pixels near a sampled matte colour, preserving existing alpha.
        bg = Image.new("RGB", im.size, o.get("key", im.getpixel((0, 0))[:3]))
        diff = ImageChops.difference(im.convert("RGB"), bg)
        r, g, b = diff.split()
        mask = ImageChops.lighter(r, ImageChops.lighter(g, b)).point(
            lambda x: max(0, min(255, (x - o.get("tol", 25)) * 16))
        )
        im.putalpha(ImageChops.multiply(im.getchannel("A"), mask))
    if o.get("border"):
        im = ImageOps.expand(im, o["border"], o.get("color", "#ffffff"))
    return im


def save(im, dest, fmt, o):
    quality = o.get("quality", 88)
    limit = o.get("kb", 0) * 1024
    extra = {}
    if (
        not o.get("strip", True)
        and im.info.get("exif")
        and fmt in ("jpg", "webp", "png", "heic", "heif", "avif", "tiff")
    ):
        extra["exif"] = im.info["exif"]
    if im.info.get("icc_profile") and fmt in ("jpg", "webp", "png", "tiff", "avif", "heic", "heif"):
        extra["icc_profile"] = im.info["icc_profile"]
    if fmt in ("jpg", "bmp"):
        im = light(im)
    im.info.clear()
    if fmt == "ico":
        box = ImageOps.contain(im, (256, 256), Image.Resampling.LANCZOS)
        im = Image.new("RGBA", (256, 256))
        im.paste(box, ((256 - box.width) // 2, (256 - box.height) // 2))
    if fmt == "tiff":
        extra["compression"] = "tiff_deflate"
    if fmt in ("jpg", "png"):
        extra["optimize"] = True
    if fmt in ("heic", "heif"):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "image.png"
            im.save(src, compress_level=1, **extra)
            heif(src, dest, quality, limit)
            n = dest.stat().st_size
            return "未达到目标，实际 " + size(n) if limit and n > limit else ""

    def encode(q):
        buf = io.BytesIO()
        opts = extra.copy()
        if fmt in ("jpg", "webp", "avif", "heic", "heif"):
            opts["quality"] = q
        if fmt == "avif":
            opts["max_threads"] = 4
        im.save(buf, format={"jpg": "JPEG", "heic": "HEIF"}.get(fmt, fmt.upper()), **opts)
        return buf.getvalue()

    best = encode(quality)
    if limit and len(best) > limit and fmt in ("jpg", "webp", "avif", "heic", "heif"):
        a, b = 1, quality - 1
        while a <= b:
            mid = (a + b) // 2
            data = encode(mid)
            if len(data) <= limit:
                best = data
                a = mid + 1
            else:
                if len(data) < len(best):
                    best = data
                b = mid - 1
    dest.write_bytes(best)
    return "未达到目标，实际 " + size(len(best)) if limit and len(best) > limit else ""


def convert(paths, kinds, target, o, out, progress):
    multi = target in ("join", "animate")
    frames = []
    times = []
    note = ""
    total = 0
    for idx, (p, k) in enumerate(zip(paths, kinds)):
        progress(5 + int(80 * idx / len(paths)))
        if k == "tiff" and target == "frames":
            with Image.open(p, formats=["TIFF"]) as source:
                count = tiff_count(source)
                require(count <= MAX_PAGES, f"一次最多处理 {MAX_PAGES} 页 TIFF")
                for i in range(count):
                    save(edit(tiff_page(source, i), o), out("png", f"-{i + 1:04}"), "png", o)
                    progress(5 + 85 * (i + 1) // count)
                return f"已逐页保存 {count} 张 PNG 图片"
        if k == "gif" and target in ("gif", "frames"):
            with Image.open(p) as gif:
                check_pixels(*gif.size)
                require(gif.n_frames <= 1000, "最多处理 1000 帧")
                for i in range(gif.n_frames):
                    gif.seek(i)
                    frame = edit(gif.convert("RGBA"), o)
                    progress(5 + int(85 * i / gif.n_frames))
                    if target == "frames":
                        save(frame, out("png", f"-{i + 1:04}"), "png", o)
                    else:
                        total += frame.width * frame.height
                        require(total <= 100_000_000, "动画总像素过大")
                        frames.append(frame)
                        times.append(gif.info.get("duration", 100))
                if target == "frames":
                    return ""
                frames[0].save(
                    out("gif"),
                    save_all=True,
                    append_images=frames[1:],
                    duration=times,
                    loop=gif.info.get("loop", 0),
                    disposal=2,
                )
                return ""
        im = edit(load(p, k, o.get("width", 0)), o)
        if not multi:
            if k == "gif":
                note = "静态输出取第一帧"
            return " · ".join(filter(None, [note, save(im, out(target), target, o)]))
        total += im.width * im.height
        require(total <= 100_000_000, "总像素过大，请先缩小尺寸")
        frames.append(im)
    vertical = o.get("vertical", True)
    w = (sum if target == "join" and not vertical else max)(im.width for im in frames)
    h = (sum if target == "join" and vertical else max)(im.height for im in frames)
    check_pixels(w, h)
    if target == "join":
        canvas = Image.new("RGBA", (w, h))
        x = y = 0
        for im in frames:
            canvas.paste(im, (x, y))
            if vertical:
                y += im.height
            else:
                x += im.width
        return save(canvas, out("png"), "png", o)
    require(w * h * len(frames) <= 100_000_000, "动画画布过大")
    seq = [ImageOps.pad(im, (w, h), color=(0, 0, 0, 0)) for im in frames]
    seq[0].save(
        out("gif"),
        save_all=True,
        append_images=seq[1:],
        duration=o.get("duration", 300),
        loop=0,
        disposal=2,
    )
    return ""
