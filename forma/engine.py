"""Private worker. A job only produces files inside its own scratch space."""

import json
import sys
import zipfile
from contextlib import ExitStack, suppress
from pathlib import Path

from .core import (
    COMBINED,
    DOCS,
    IMAGE,
    LOSSY,
    MAX_FILENAME_UNITS,
    MAX_OUTPUT,
    MAX_PACK_FILES,
    MAX_PAGES,
    MAX_WORKSPACE_PAGES,
    PDF_INPUTS,
    PDFOUT,
    check_pixels,
    choices,
    detect,
    local,
    read_text,
    renderer,
    require,
    reserve_name,
    safe_name,
)
from .errors import FormaError, error_text
from .sources import CHECK_FIELDS, check_batch, checked_sources, require_current, source_info, verify_items


def pdf_thumbnails(paths, rows, opts, work, progress):
    from . import images, pdf
    from .pdfbookmarks import chapter_pages, has_bookmarks

    # Validate the entire batch before spending time or disk space rendering it.
    remaining = min(MAX_WORKSPACE_PAGES, opts.get("remaining", MAX_WORKSPACE_PAGES))
    docs = []
    total = 0
    with ExitStack() as stack:
        for path, item in zip(paths, rows, strict=True):
            kind = detect(path)
            require(
                kind in PDF_INPUTS,
                f"「{path.name}」不是 PDF 或图片。请先在「文件转换」另存为 PDF。",
            )
            item["kind"] = kind
            doc = pdf.opened(stack, path, opts.get("pw", "")) if kind == "pdf" else None
            item["count"] = len(doc) if doc is not None else images.page_count(path, kind, remaining - total)
            item["locked"] = doc is not None and bool((doc.metadata or {}).get("encryption"))
            if doc is not None:
                item["has_bookmarks"] = has_bookmarks(doc)
            total += item["count"]
            require(
                total <= remaining,
                f"一次最多整理 {MAX_WORKSPACE_PAGES} 页，当前还可添加 {remaining} 页。请分批打开或使用转换页。",
            )
            docs.append(doc)
        done = 0
        reader = images.PageReader(stack)
        for i, doc in enumerate(docs):
            if rows[i].get("has_bookmarks"):
                rows[i]["chapter_pages"] = chapter_pages(doc)
            for j in range(rows[i]["count"]):
                if doc is None:
                    # Decode only one image page at a time, without building a PDF.
                    im = reader.read(paths[i], rows[i]["kind"], j)
                    im.thumbnail((155, 205))
                    thumb = images.light(im)
                else:
                    thumb = pdf.render(doc[j], width=155, height=205)
                thumb.save(work / f"{i}-{j}.png")
                done += 1
                progress(95 * done // total)
    check_batch(paths, rows)
    return {"items": rows}


def save_cover(work, source, kind):
    from . import images

    # A failed thumbnail must not prevent a valid file from being imported.
    errors = (ValueError, RuntimeError, OSError)
    if kind in ("pdf", "svg"):
        import pymupdf

        errors += (pymupdf.mupdf.FzErrorBase,)
    with suppress(*errors):
        if kind == "pdf":
            from . import pdf

            image = pdf.render(source[0], width=920, height=920)
        else:
            image = images.svg(source, 0) if kind == "svg" else images.oriented_rgba(source)
            image.thumbnail((920, 920))
        image.save(work / "cover.png", compress_level=1)


def text_preview(paths, opts, job):
    csv_input = opts.get("csv_only")
    label = "CSV" if csv_input else "文本"
    require(opts.get("view") == "preview" and len(paths) == 1, f"每次预览一份{label}。")
    path = paths[0]
    changed = f"{label}已变更，请重新读取。"
    try:
        item = source_info(path, "csv" if csv_input else "txt")
        verify_items(job, [item], changed)
        if csv_input:
            from .sheets import read_csv_result

            item.update(read_csv_result(path, opts.get("delimiter")))
        else:
            from .textreader import read_part

            item.update(read_part(path, opts))
        require_current(path, item, changed)
    except FileNotFoundError as error:
        raise FormaError(f"{label}文件已移动或不存在，请检查所在目录。") from error
    return {"items": [item]}


def probe(paths, opts, work, progress, job):
    rows = []
    mode = opts.get("view", "")
    # An ordinary import keeps good files even if a neighbour is missing or replaced.
    checked = mode or any(job.get(key) is not None for key in CHECK_FIELDS)
    sources = checked_sources(job, paths) if checked else None
    if mode == "pdf":
        return pdf_thumbnails(paths, sources, opts, work, progress)
    cover = not mode and opts.get("cover") and len(paths) == 1
    for i, path in enumerate(paths):
        progress(int(i / len(paths) * 90))
        try:
            item = sources[i] if sources is not None else source_info(path)
            item["kind"] = k = detect(path)
            if opts.get("pdf_only"):
                require(k == "pdf", "此文件已不是 PDF，请检查所在目录。")
            if opts.get("image_only"):
                require(k != "forma", "请单独打开图层工程。要叠加图片，可先把工程保存为 PNG。")
                require(k in IMAGE, "此文件已不是图片，请检查所在目录。")
            if opts.get("project_only"):
                require(k == "forma", "此文件已不是图层工程，请检查所在目录。")
            if k == "forma":
                from .project import unpack

                require(mode == "image" and len(paths) == 1, "请在「编辑图片」中单独打开 Forma 图层工程。")
                try:
                    info = unpack(path, work / "layers.rgba", progress)
                    require_current(path, item, "图层工程已变更，请重新打开。")
                except FileNotFoundError as error:
                    raise FormaError("图层工程已移动或不存在，请检查所在目录。") from error
                item.update(project=info, dims=[info["width"], info["height"]])
                return {"items": [item]}
            if not mode and k == "xlsx":
                from .sheets import worksheet_info

                item.update(worksheet_info(path))
            elif not mode and k == "pdf":
                import pymupdf

                from .pdfbookmarks import has_bookmarks

                with pymupdf.open(path, filetype="pdf") as pdf_file:
                    item["locked"] = bool(
                        pdf_file.needs_pass or (pdf_file.metadata or {}).get("encryption")
                    )
                    if not item["locked"]:
                        item["count"] = len(pdf_file)
                        item["has_bookmarks"] = has_bookmarks(pdf_file)
                        if cover and 0 < len(pdf_file) <= MAX_PAGES:
                            save_cover(work, pdf_file, k)
            elif not mode and k in ("png", "jpg", "gif", "webp", "bmp", "tiff", "avif", "ico"):
                from . import images

                with images.open_raster(path) as header:
                    check_pixels(*header.size)
                    item["dims"] = list(header.size)
                    item.update(images.raster_flags(header))
                    if k == "tiff" and item["animated"]:
                        # MAX_PAGES + 1 is a lower bound. Don't scan the rest of a huge file.
                        item["count"] = images.tiff_count(header)
                    if cover:
                        save_cover(work, header, k)
            elif cover and k == "svg":
                save_cover(work, path, k)
            if mode == "sheet":
                from .sheets import preview_sheet

                require(k == "xlsx", "工作表预览只支持 XLSX 文件。")
                item["sample"] = preview_sheet(path, opts.get("sheet", 1))
            elif mode == "slide":
                from .slides import SlideText

                require(k == "pptx", "提取文字预览只支持 PPTX 文件。")
                deck = SlideText(path, opts.get("format", "txt"), opts)
                item["sample"] = deck.sample(opts.get("number", 1))
            elif mode == "compare" and k in IMAGE:
                from . import images

                fmt = opts["format"]
                require(fmt in LOSSY, "此格式不支持压缩对比")
                settings = opts["settings"]
                output = work / ("trial." + fmt)
                before = images.load(path, k, settings.get("width", 0))
                sample = before.copy()
                sample.thumbnail((1360, 960))
                sample.save(work / "before.png", compress_level=1)
                del sample
                item["note"] = images.save(images.edit(before, settings), output, fmt, settings)
                del before
                item["after"] = output.stat().st_size
                after = images.load(output, fmt)
                item["dims"] = list(after.size)
                after.thumbnail((1360, 960))
                after.save(work / "after.png", compress_level=1)
            elif mode in ("image", "preview") and k in IMAGE:
                from . import images

                if mode == "preview":
                    im = images.preview(path, k, item)
                else:
                    im = images.load(path, k, details=item)
                    item["dims"] = list(im.size)
                    item["meta"] = images.metadata(im)
                    require(
                        im.width * im.height <= 24_000_000, "编辑画布上限 2400 万像素，先用转换页缩小图片"
                    )
                im.save(work / "image.png", compress_level=1)
            elif mode in ("preview", "page") and k in PDF_INPUTS:
                from . import images, pdf

                with ExitStack() as stack:
                    index = opts.get("page", 0)
                    if k in IMAGE:
                        # The workspace already counted and validated this source.
                        item["count"] = opts.get("source_count") or images.page_count(path, k, MAX_WORKSPACE_PAGES)
                        require(0 <= index < min(item["count"], MAX_WORKSPACE_PAGES), "图片页码超出范围")
                    d = pdf.opened(stack, path, opts.get("pw", ""), kind=k, page=index)
                    item.setdefault("count", len(d))
                    item["locked"] = bool((d.metadata or {}).get("encryption"))
                    if mode == "page":
                        page = d[0 if k in IMAGE else index]
                        changes = opts.get("changes", {})
                        pdf.apply_page(
                            page,
                            opts.get("rotation", 0),
                            changes,
                            pdf.load_stamp(changes),
                            searchable=changes.get("searchable", False),
                        )
                    else:
                        page = pdf.preview_page(d, item, opts, progress)
                    pdf.render(page, width=1100, height=1600).save(work / "image.png")
            elif mode == "preview" and k in ("txt", "csv", "md", "html"):
                item["text"] = read_text(path)[:30_000]
            elif mode == "preview" and k in DOCS:
                engine = opts.get("engine", "auto") if k in ("docx", "xlsx", "pptx") else "lo"
                if renderer(k, engine):
                    import shutil

                    from . import pdf
                    from .office import render_pdf

                    src = work / ("input." + k)
                    shutil.copyfile(path, src)
                    with ExitStack() as stack:
                        d = pdf.opened(stack, render_pdf(src, work, engine))
                        pdf.render(d[0], width=960).save(work / "image.png")
                else:
                    item["text"] = "缺少版式预览引擎，请在设置中查看本机组件。"
            elif mode:
                if mode == "image":
                    raise FormaError(f"「{path.name}」不是图片。请到「文件转换」选择保存格式。")
                raise FormaError("暂时无法预览这个文件，请打开所在文件夹查看。")
            require_current(path, item)
            rows.append(item)
        except Exception as e:
            if mode:
                raise
            rows.append({"path": str(path), "error": error_text(e)})
    return {"items": rows}


def execute(job, work, progress=lambda n: None):
    target = job["target"]
    limit = MAX_PACK_FILES if target == "pack" else 500
    require(0 < len(job["paths"]) <= limit, f"每次处理 1 到 {limit} 个文件")
    paths = [local(p) for p in job["paths"]]
    o = job.get("options", {})
    if target == "probe":
        if o.get("text_only") or o.get("csv_only"):
            return text_preview(paths, o, job)
        for flag, name in (("pdf_only", "PDF"), ("image_only", "图片"), ("project_only", "图层工程")):
            if o.get(flag):
                require(all(p.is_file() for p in paths), f"{name} 已移动或不存在，请检查所在目录。")
        return probe(paths, o, work, progress, job)
    sources = checked_sources(job, paths)
    outputs = []

    def out(ext, suffix=""):
        name = safe_name(job["name"] + suffix + "." + ext)
        file = work / f"output-{len(outputs)}.{ext}"
        outputs.append([file, name])
        return file

    note = ""
    if target == "forma":
        from .project import pack

        require(len(paths) == 1, "一次保存一份图层工程。")
        info = o.get("project")
        pack(paths[0], info, out("forma"), progress)
        note = f"已保存 {len(info['layers'])} 个图层，可继续编辑。"
    elif target == "rename":
        import shutil

        names = o.get("names", [job["name"]])
        require(len(paths) == len(names), "副本数量与名称不一致")
        require(sum(item["bytes"] for item in sources) <= MAX_OUTPUT, "单次副本总量超过 2 GiB")
        for index, (src, stem) in enumerate(zip(paths, names, strict=True)):
            detect(src)
            require(src.suffix, "请先给文件添加正确的扩展名")
            name = safe_name(safe_name(stem) + src.suffix)
            dest = work / f"copy-{index}.tmp"
            shutil.copyfile(src, dest)
            outputs.append((dest, name))
            progress(95 * (index + 1) // len(paths))
    elif target == "pack":
        used = set()
        counters = {}
        with zipfile.ZipFile(out("zip"), "w", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as z:
            for i, p in enumerate(paths):
                # Earlier releases could append " (2)" to a full 160-character name.
                name = reserve_name(p.name, used, counters, limit=MAX_FILENAME_UNITS)
                z.write(p, name)
                progress(int(95 * (i + 1) / len(paths)))
    else:
        kinds = [detect(p) for p in paths]
        workspace = o.get("pages") is not None
        if workspace:
            require(
                (target in PDFOUT or target == "merge") and PDF_INPUTS.issuperset(kinds),
                "整理页面只支持 PDF 和图片，请检查来源和导出格式",
            )
        else:
            require(target in choices(kinds, o.get("engine", "auto")), "当前引擎不支持这组格式，请检查文件和设置")
            require(
                len(paths) == 1 or target in COMBINED,
                "批量任务需要逐个转换或明确指定合并方式",
            )
        if workspace or kinds[0] == "pdf" or (kinds[0] in IMAGE and target in ("merge", "pdf")):
            from . import pdf

            note = pdf.convert(paths, kinds, target, o, out, progress)
        elif kinds[0] in IMAGE:
            from . import images

            note = images.convert(paths, kinds, target, o, out, progress)
        else:
            from . import office

            note = office.convert(paths[0], kinds[0], target, o, out, progress, work)
    total = 0
    require(outputs, "没有生成文件")
    for path, name in outputs:
        length = path.stat().st_size
        total += length
        require(length > 0 and total <= MAX_OUTPUT, "输出为空或总大小超过 2 GiB")
    check_batch(paths, sources)
    return {"files": [(p.name, n) for p, n in outputs], "note": note, "bytes": total}


def main():
    work = Path.cwd()
    if not work.name.startswith("forma-") or (work / "result.json").exists():
        raise SystemExit(2)
    last = -1

    def progress(n):
        nonlocal last
        n = max(last, min(99, n))
        if n != last:
            last = n
            (work / "progress").write_text(str(n))

    try:
        job = json.loads(sys.stdin.buffer.readline())
        result = execute(job, work, progress)
    except Exception as e:
        result = {"error": error_text(e)}
    (work / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
