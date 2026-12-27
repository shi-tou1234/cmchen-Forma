"""Page composition, annotations, text recovery and raster export."""

import csv
import math
import re
from collections import Counter
from contextlib import ExitStack, chdir
from io import BytesIO

import pymupdf as fitz

from . import images
from .core import IMAGE, MAX_PAGES, PDF_EXPORTS, TESS, check_pixels, detect, require, split_ranges
from .pdfbookmarks import Bookmarks, preview_bookmarks


def opened(stack, path, pw="", *, kind="pdf", page=0):
    if kind in IMAGE:
        doc = stack.enter_context(fitz.open())
        add_image(doc, images.PageReader(stack).read(path, kind, page), kind, {})
        return doc
    doc = stack.enter_context(fitz.open(path, filetype="pdf"))
    if doc.needs_pass or (doc.metadata or {}).get("encryption"):
        require(pw and doc.authenticate(pw), "PDF 需要正确的打开密码")
    require(doc.is_pdf and 0 < len(doc) <= MAX_PAGES, "PDF 损坏或超过 2000 页")
    return doc


def render(page, dpi=144, width=0, height=0):
    if height:
        width = min(width, max(1, int(height * page.rect.width / page.rect.height)))
    scale = width / page.rect.width if width else dpi / 72
    check_pixels(round(page.rect.width * scale), round(page.rect.height * scale))
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    return images.Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("RGBA")


def preview_page(doc, item, opts, progress):
    """Scan on an explicit search only. Subsequent page loads reuse the page list."""
    number = opts.get("page", 0)
    require(0 <= number < len(doc), "页码超出范围，请重新打开文件")
    query = opts.get("query", "").strip()
    require(len(query) <= 160, "查找内容请控制在 160 字以内")
    if query and opts.get("find"):
        matches = []
        for i, page in enumerate(doc):
            if page.search_for(query):
                matches.append(i)
            progress(90 * (i + 1) // len(doc))
        item["matches"] = matches
        if matches:
            number = next((n for n in matches if n >= number), matches[0])
    page = doc[number]
    item["page"] = number
    if opts.get("include_bookmarks"):
        preview_bookmarks(doc, item)
    if opts.get("include_text"):
        if doc.permissions & fitz.PDF_PERM_COPY:
            text = re.sub(r"\n{3,}", "\n\n", page.get_text(sort=True).strip())
            item["text"] = text[:30_000]
            item["text_truncated"] = len(text) > 30_000
        else:
            item["copy_restricted"] = True
    if query:
        # The source document is never saved. Bound the annotation used just for rendering.
        hits = page.search_for(query)
        if hits:
            page.add_highlight_annot(hits[:200])
        item["truncated"] = len(hits) > 200
    return page


def add_image(doc, image, k, o):
    im = images.edit(image, o)
    data = BytesIO()
    if k == "jpg" or o.get("compress"):
        images.light(im).save(data, "JPEG", quality=o.get("quality", 90))
    else:
        im.save(data, "PNG")
    scale = min(72 / o.get("dpi", 144), 14400 / max(im.size))
    page = doc.new_page(width=max(1, im.width * scale), height=max(1, im.height * scale))
    page.insert_image(page.rect, stream=data.getvalue())


def write(doc, path, o):
    opts = dict(garbage=4, deflate=True, use_objstms=1)
    if o.get("newpw"):
        pw = o["newpw"]
        require(len(pw.encode()) <= 39, "PDF 密码请控制在 39 字节内")
        opts.update(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw=pw, user_pw=pw)
    if o.get("compress"):
        dpi = o.get("dpi", 144)
        doc.rewrite_images(dpi_threshold=int(dpi * 1.15), dpi_target=dpi, quality=o.get("quality", 82))
    doc.set_metadata({"producer": "Forma / PyMuPDF (AGPL-3.0)"})
    doc.save(path, **opts)


def scan_dpi(page):
    """Recognize a single page-filling raster, including cropped and quarter-turned scans."""
    pictures = page.get_image_info()
    if len(pictures) != 1:
        return None
    picture = pictures[0]
    visible = page.rect * page.derotation_matrix
    coverage = visible & fitz.Rect(picture["bbox"])
    if coverage.get_area() < 0.98 * visible.get_area():
        return None
    a, b, c, d, _, _ = picture["transform"]
    if not ((a == d == 0) or (b == c == 0)):
        return None
    width, height = math.hypot(a, b), math.hypot(c, d)
    if not width or not height:
        return None
    x, y = 72 * picture["width"] / width, 72 * picture["height"] / height
    if abs(x - y) > 1:
        return None
    return round((x + y) / 2)


def ocr_dpi(page):
    """Limit the temporary OCR raster, not the size of the saved page."""
    w, h = page.rect.width, page.rect.height
    require(w > 0 and h > 0, "页面尺寸为空，无法识别")
    scale = min(240 / 72, math.sqrt(12_000_000 / (w * h)), 16000 / max(w, h))
    dpi = int(scale * 72)
    require(dpi >= 1, "页面尺寸过大，请先裁剪再识别")
    # Avoid interpolation when the scan is already detailed enough. Never
    # exceed the pixel budget or downsample a low-resolution original further.
    if dpi > 144 and 144 <= (native := scan_dpi(page) or 0) < dpi:
        dpi = native
    check_pixels(math.ceil(w * dpi / 72), math.ceil(h * dpi / 72))
    return dpi


def add_text_layer(page):
    """Copy only the invisible OCR layer, keeping the original page artwork."""
    if page.get_text().strip():
        return "已有文字"
    pix = page.get_pixmap(dpi=ocr_dpi(page), alpha=False, annots=False)
    if pix.is_unicolor:
        return "未识别出文字"
    with chdir(TESS):
        data = pix.pdfocr_tobytes(compress=False, language="chi_sim+eng", tessdata=".")
    del pix
    with fitz.open(stream=data, filetype="pdf") as layer:
        if not layer[0].get_text().strip():
            return "未识别出文字"
        # MuPDF's temporary OCR page contains its own raster. Replace each
        # raster with an empty form so no pixels or duplicate images are copied.
        for xref, *_ in layer[0].get_images():
            layer.update_object(xref, "<< /Type /XObject /Subtype /Form /BBox [0 0 1 1] >>")
            layer.update_stream(xref, b" ")
        rotation = page.rotation
        page.set_rotation(0)
        try:
            page.show_pdf_page(page.rect, layer, rotate=rotation, keep_proportion=False)
        finally:
            page.set_rotation(rotation)
    return "新增文字层"


def with_ocr_summary(note, counts):
    parts = [note] if note else []
    parts.extend(f"{key} {n} 页" for key, n in counts.items())
    return " · ".join(parts)


def annotate(page, o, stamp):
    rect = page.rect
    if stamp:
        page.insert_image(
            fitz.Rect(rect.width * 0.56, rect.height * 0.68, rect.width * 0.94, rect.height * 0.92),
            stream=stamp,
            overlay=True,
        )
    if text := o.get("water"):
        sz = min(44, rect.width * 0.83 / max(1, len(text)))
        page.insert_text(
            (
                (rect.width - fitz.Font("china-s").text_length(text, fontsize=sz)) / 2,
                rect.height * 0.5 + sz * 0.32,
            ),
            text,
            fontname="china-s",
            fontsize=sz,
            color=(0.24, 0.32, 0.47),
            fill_opacity=0.34,
        )
    if text := o.get("note"):
        page.add_text_annot((20, 24), text)
    if query := o.get("highlight"):
        for rect in page.search_for(query):
            page.add_highlight_annot(rect)
    if o.get("ink"):
        lines = [[(x * page.rect.width, y * page.rect.height) for x, y in line] for line in o["ink"]]
        annot = page.add_ink_annot(lines)
        annot.set_border(width=1.7)
        annot.set_colors(stroke=(0.05, 0.12, 0.29))
        annot.update()


def text_export(doc, target, o, out, progress):
    from docx import Document
    from docx.oxml.ns import qn

    result = []
    word = Document() if target == "docx" else None
    if word:
        f = word.styles["Normal"]
        f.font.name = "Calibri"
        f.element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    total = 0
    ocr_count = 0
    blanks = []
    for i, p in enumerate(doc):
        progress(30 + int(62 * i / len(doc)))
        mode = o.get("ocr", 0)
        text = p.get_text(sort=True).strip()
        blocks = []
        if mode == 2 or (not text and mode == 1):
            dpi = ocr_dpi(p)
            with chdir(TESS):
                tp = p.get_textpage_ocr(language="chi_sim+eng", dpi=dpi, full=True, tessdata=".")
            text = p.get_text(textpage=tp, sort=True).strip()
            ocr_count += 1
        elif target != "txt":
            for b in p.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES, sort=True)[
                "blocks"
            ]:
                lines = b.get("lines", [])
                spans = [s for line in lines for s in line["spans"] if s["text"].strip()]
                if spans:
                    txt = "\n".join("".join(s["text"] for s in line["spans"]) for line in lines).strip()
                    sz = max(s["size"] for s in spans)
                    blocks.append(
                        (txt, 1 if sz >= 20 and len(txt) < 120 else 2 if sz >= 15 and len(txt) < 120 else 0)
                    )
        if not text:
            blanks.append(str(i + 1))
        total += len(text)
        require(total < 8_000_000, "文本量超出限制")
        if target == "txt":
            result.append(text)
        else:
            if word and i:
                word.add_page_break()
            for txt, level in blocks or [(text, 0)]:
                txt = re.sub("[\x00-\x08\x0b-\x1f]", "", txt)
                if word:
                    if level:
                        word.add_heading(txt, level)
                    else:
                        word.add_paragraph(txt)
                else:
                    result.append(("#" * level + " " if level else "") + txt.replace("<", "&lt;"))
    require(total, "没有找到文字。请检查是否为空白页，或尝试重新识别每一页。")
    if word:
        word.save(out(target))
    else:
        out(target).write_text("\n\n".join(result), encoding="utf-8")
    return (
        "文字重排，需核对公式和分栏"
        + (f" · 已识别 {ocr_count} 张扫描页" if ocr_count else "")
        + (f" · {len(blanks)} 页无文字" if blanks else "")
    )


def load_stamp(o):
    if not o.get("stamp"):
        return None
    s = o["stamp"]
    k = detect(s)
    require(k in IMAGE, "请选择图片水印")
    tmp = BytesIO()
    images.load(s, k).save(tmp, "PNG")
    return tmp.getvalue()


def apply_page(page, rotation, o, stamp, searchable=False):
    page.set_rotation((page.rotation + rotation) % 360)
    edits = any(o.get(x) for x in ("water", "ink", "stamp", "note", "highlight", "margin"))
    if edits and page.rotation:
        page.remove_rotation()
    if m := o.get("margin"):
        r = page.cropbox
        require(r.width > 2 * m and r.height > 2 * m, "裁剪边距过大")
        page.set_cropbox(r + (m, m, -m, -m))
    # Recognize the visible crop, before a new watermark can look like native text.
    status = add_text_layer(page) if searchable else None
    if edits:
        annotate(page, o, stamp)
    return status


def convert(paths, kinds, target, o, out, progress):
    with ExitStack() as stack:
        doc = stack.enter_context(fitz.open())
        counts = Counter()
        pdf_output = target in PDF_EXPORTS
        searchable = pdf_output and o.get("searchable")
        pages = o.get("pages")
        # Count TIFF pages before decoding. A native PDF stays a PDF in a mixed merge.
        reader = images.PageReader(stack)
        inputs, lengths = [], []
        total = 0
        for path, kind in zip(paths, kinds, strict=True):
            source = None if kind in IMAGE else opened(stack, path, o.get("pw", ""))
            limit = MAX_PAGES - total if pages is None else MAX_PAGES
            length = len(source) if source is not None else images.page_count(path, kind, limit)
            require(length <= limit, "合并后超过 2000 页，请分批处理")
            inputs.append(source)
            lengths.append(length)
            total += length
        # Workspace photos use the same 144 dpi layout as the page preview.
        # Changing the export resolution must not change the physical page size.
        photo_options = {} if pages is not None else o
        if pages is None:
            pages = [[i, j, 0] for i, count in enumerate(lengths) for j in range(count)]
        else:
            require(0 < len(pages) <= MAX_PAGES, "请选择 1 至 2000 页")
        if target == "split":
            groups = split_ranges(len(pages), o.get("split_every", 1), o.get("split_after"))
        stamp = load_stamp(o)
        scope = set(o["scope"]) if o.get("scope") is not None else None
        for n, (i, j, rot) in enumerate(pages):
            require(0 <= i < len(inputs) and 0 <= j < lengths[i], "页号无效，源文档可能已变更")
            if inputs[i] is None:
                add_image(doc, reader.read(paths[i], kinds[i], j), kinds[i], photo_options)
            else:
                doc.insert_pdf(inputs[i], from_page=j, to_page=j, links=False, widgets=False, final=0)
            p = doc[-1]
            for a in list(p.annots() or []):
                if a.type[0] in (
                    fitz.PDF_ANNOT_FILE_ATTACHMENT,
                    fitz.PDF_ANNOT_SOUND,
                    fitz.PDF_ANNOT_MOVIE,
                ):
                    p.delete_annot(a)
            apply = pdf_output and (scope is None or n in scope)
            status = apply_page(
                p, rot + o.get("rotate", 0), o if apply else {}, stamp if apply else None, searchable
            )
            if status:
                counts[status] += 1
            progress(5 + (75 if searchable or target in ("pdf", "merge") else 24) * (n + 1) // len(pages))
        bookmarks = Bookmarks(inputs) if pdf_output and o.get("bookmarks") else None
        if target in ("pdf", "merge"):
            progress(85)
            if bookmarks:
                bookmarks.apply(doc, pages)
            write(doc, out("pdf"), o)
            note = "已另存加密副本" if o.get("newpw") else "已另存未加密副本"
            if bookmarks:
                note += " · " + bookmarks.summary()
            if "gif" in kinds:
                note += " · GIF 取首帧"
            return with_ocr_summary(note, counts)
        if target in ("txt", "md", "docx"):
            return text_export(doc, target, o, out, progress)
        if target == "split":
            start_pct = 80 if searchable else 30
            for i, (start, stop) in enumerate(groups, 1):
                with fitz.open() as part:
                    part.insert_pdf(doc, from_page=start, to_page=stop - 1)
                    if bookmarks:
                        bookmarks.apply(part, pages[start:stop])
                    write(part, out("pdf", f"-{i:04}"), o)
                progress(start_pct + (95 - start_pct) * i // len(groups))
            note = f"已拆分为 {len(groups)} 份 PDF"
            if bookmarks:
                note += " · " + bookmarks.summary()
            return with_ocr_summary(note, counts)
        tables = []
        seen = set()
        for i, p in enumerate(doc):
            progress(30 + int(65 * i / len(doc)))
            suffix = f"-{i + 1:04}"
            if target == "images":
                for info in p.get_images():
                    xref = info[0]
                    if not xref or xref in seen:
                        continue
                    seen.add(xref)
                    check_pixels(info[2], info[3])
                    pix = fitz.Pixmap(doc, xref)
                    if pix.colorspace and pix.colorspace.n > 3:
                        pix = fitz.Pixmap(fitz.csRGB, pix)
                    if info[1] and not pix.alpha:
                        pix = fitz.Pixmap(pix, fitz.Pixmap(doc, info[1]))
                    pix.save(out("png", suffix + f"-{xref}"))
            elif target == "csv":
                for t in p.find_tables().tables:
                    tables.append(t.extract())
            else:
                images.save(render(p, o.get("dpi", 144)), out(target, suffix), target, o)
        if target == "csv":
            require(tables, "未检测到线框表格，扫描表格不支持结构还原")
            with out("csv").open("w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                for table in tables:
                    for row in table:
                        w.writerow(
                            [
                                ("'" + s) if s and s.lstrip().startswith(("=", "+", "-", "@")) else s
                                for s in row
                            ]
                        )
                    w.writerow([])
        if target == "images":
            require(seen, "没有找到可单独提取的嵌入位图")
        return ""
