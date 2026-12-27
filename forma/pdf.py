"""Page composition, annotations, text recovery and raster export."""

import csv
import re
from contextlib import ExitStack
from io import BytesIO

import pymupdf as fitz

from . import images
from .core import IMAGE, MAX_PAGES, TESS, check_pixels, detect, require, split_ranges


def opened(stack, path, pw=""):
    doc = stack.enter_context(fitz.open(path, filetype="pdf"))
    if doc.needs_pass or (doc.metadata or {}).get("encryption"):
        require(pw and doc.authenticate(pw), "PDF 需要正确的打开密码")
    require(doc.is_pdf and 0 < len(doc) <= MAX_PAGES, "PDF 损坏或超过 2000 页")
    return doc


def render(page, dpi=144, width=0):
    scale = width / page.rect.width if width else dpi / 72
    check_pixels(round(page.rect.width * scale), round(page.rect.height * scale))
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    return images.Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("RGBA")


def add_image(doc, p, k, o):
    im = images.edit(images.load(p, k), o)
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


def annotate(page, o, stamp):
    if o.get("margin"):
        m = o["margin"]
        r = page.cropbox
        require(r.width > 2 * m and r.height > 2 * m, "裁剪边距过大")
        page.set_cropbox(r + (m, m, -m, -m))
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
            check_pixels(round(p.rect.width * 3.5), round(p.rect.height * 3.5))
            from contextlib import chdir

            with chdir(TESS):
                tp = p.get_textpage_ocr(language="chi_sim+eng", dpi=240, full=True, tessdata=".")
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


def apply_page(page, rotation, o, stamp):
    page.set_rotation((page.rotation + rotation) % 360)
    if any(o.get(x) for x in ("water", "ink", "stamp", "note", "highlight", "margin")):
        if page.rotation:
            page.remove_rotation()
        annotate(page, o, stamp)


def convert(paths, kinds, target, o, out, progress):
    with ExitStack() as stack:
        doc = stack.enter_context(fitz.open())
        if kinds[0] in IMAGE:
            for i, (p, k) in enumerate(zip(paths, kinds)):
                add_image(doc, p, k, o)
                progress(5 + int(80 * (i + 1) / len(paths)))
            write(doc, out("pdf"), o)
            return "动画和多帧图片取首帧" if "gif" in kinds else ""
        inputs = [opened(stack, p, o.get("pw", "")) for p in paths]
        pages = o.get("pages")
        if pages is None:
            pages = [[i, j, 0] for i, d in enumerate(inputs) for j in range(len(d))]
        require(0 < len(pages) <= MAX_PAGES, "请选择 1 至 2000 页")
        if target == "split":
            groups = split_ranges(len(pages), o.get("split_every", 1), o.get("split_after"))
        stamp = load_stamp(o)
        for n, (i, j, rot) in enumerate(pages):
            require(0 <= i < len(inputs) and 0 <= j < len(inputs[i]), "页号无效，源文档可能已变更")
            doc.insert_pdf(inputs[i], from_page=j, to_page=j, links=False, widgets=False, final=0)
            p = doc[-1]
            for a in list(p.annots() or []):
                if a.type[0] in (
                    fitz.PDF_ANNOT_FILE_ATTACHMENT,
                    fitz.PDF_ANNOT_SOUND,
                    fitz.PDF_ANNOT_MOVIE,
                ):
                    p.delete_annot(a)
            apply = target in ("pdf", "merge", "split") and (o.get("scope") is None or n in o["scope"])
            apply_page(p, rot + o.get("rotate", 0), o if apply else {}, stamp if apply else None)
            progress(5 + int(24 * (n + 1) / len(pages)))
        if target in ("pdf", "merge"):
            progress(55)
            write(doc, out("pdf"), o)
            return "已另存加密副本" if o.get("newpw") else "已另存未加密副本"
        if target in ("txt", "md", "docx"):
            return text_export(doc, target, o, out, progress)
        if target == "split":
            for i, (start, stop) in enumerate(groups, 1):
                with fitz.open() as part:
                    part.insert_pdf(doc, from_page=start, to_page=stop - 1)
                    write(part, out("pdf", f"-{i:04}"), o)
                progress(30 + 65 * i // len(groups))
            return f"已拆分为 {len(groups)} 份 PDF"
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
