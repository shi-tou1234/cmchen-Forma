"""Private worker. A job only produces files inside its own scratch space."""

import json
import sys
import zipfile
from contextlib import ExitStack
from pathlib import Path

from .core import (
    DOCS,
    IMAGE,
    MAX_FILENAME_UNITS,
    MAX_OUTPUT,
    MAX_PACK_FILES,
    MAX_WORKSPACE_PAGES,
    choices,
    detect,
    local,
    numbered_name,
    require,
    safe_name,
)


def source_info(path, kind):
    stat = path.stat()
    return {"kind": kind, "path": str(path), "bytes": stat.st_size, "mtime": stat.st_mtime_ns}


def pdf_thumbnails(paths, opts, work, progress):
    from . import pdf

    # Validate the entire batch before spending time or disk space rendering it.
    remaining = min(MAX_WORKSPACE_PAGES, opts.get("remaining", MAX_WORKSPACE_PAGES))
    rows, docs = [], []
    total = 0
    with ExitStack() as stack:
        for path in paths:
            require(detect(path) == "pdf", f"「{path.name}」不是 PDF。请到「文件转换」先转成 PDF。")
            item = source_info(path, "pdf")
            doc = pdf.opened(stack, path, opts.get("pw", ""))
            total += len(doc)
            require(
                total <= remaining,
                f"一次最多整理 {MAX_WORKSPACE_PAGES} 页，当前还可添加 {remaining} 页。请分批打开或使用转换页。",
            )
            item.update(count=len(doc), locked=bool((doc.metadata or {}).get("encryption")))
            rows.append(item)
            docs.append(doc)
        done = 0
        for i, doc in enumerate(docs):
            for j, page in enumerate(doc):
                width = min(155, max(1, int(205 * page.rect.width / page.rect.height)))
                pdf.render(page, width=width).save(work / f"{i}-{j}.png")
                done += 1
                progress(95 * done // total)
    return {"items": rows}


def probe(paths, opts, work, progress):
    rows = []
    mode = opts.get("view", "")
    if mode == "pdf":
        return pdf_thumbnails(paths, opts, work, progress)
    if mode:
        from . import images, pdf
    for i, path in enumerate(paths):
        progress(int(i / len(paths) * 90))
        try:
            k = detect(path)
            item = source_info(path, k)
            if not mode and k == "pdf":
                import pymupdf

                with pymupdf.open(path, filetype="pdf") as pdf_file:
                    item["locked"] = bool(
                        pdf_file.needs_pass or (pdf_file.metadata or {}).get("encryption")
                    )
                    if not item["locked"]:
                        item["count"] = len(pdf_file)
            if mode in ("", "image") and k in ("png", "jpg", "gif", "webp", "bmp", "tiff", "avif", "ico"):
                from PIL import Image

                from .core import check_pixels

                with Image.open(
                    path, formats=["PNG", "JPEG", "GIF", "WEBP", "BMP", "TIFF", "AVIF", "ICO"]
                ) as header:
                    check_pixels(*header.size)
                    item["dims"] = list(header.size)
                    item["alpha"] = "A" in header.getbands() or "transparency" in header.info
                    item["animated"] = bool(getattr(header, "is_animated", False))
            if (
                not mode
                and opts.get("cover")
                and len(paths) == 1
                and not item.get("locked")
                and k in IMAGE + ["pdf"]
            ):
                from . import images, pdf

                try:
                    if k == "pdf":
                        with ExitStack() as stack:
                            doc = pdf.opened(stack, path)
                            page = doc[0]
                            cover = pdf.render(
                                page, width=min(920, max(1, int(920 * page.rect.width / page.rect.height)))
                            )
                    elif item.get("dims") or k == "svg":
                        cover = images.load(path, k)
                        cover.thumbnail((920, 920))
                    else:
                        cover = None
                    if cover is not None:
                        cover.save(work / "cover.png", compress_level=1)
                except Exception:
                    # A thumbnail failure should not prevent an otherwise valid import.
                    pass
            if mode == "compare" and k in IMAGE:
                fmt = opts["format"]
                require(fmt in ("jpg", "webp", "avif", "heic", "heif"), "此格式不支持压缩对比")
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
                im = images.load(path, k)
                item["meta"] = images.metadata(im)
                item["dims"] = list(im.size)
                if mode == "preview":
                    im.thumbnail((1300, 1000))
                else:
                    require(
                        im.width * im.height <= 24_000_000, "编辑画布上限 2400 万像素，先用转换页缩小图片"
                    )
                im.save(work / "image.png", compress_level=1)
            elif mode in ("preview", "page") and k == "pdf":
                with ExitStack() as stack:
                    d = pdf.opened(stack, path, opts.get("pw", ""))
                    item["count"] = len(d)
                    item["locked"] = bool((d.metadata or {}).get("encryption"))
                    if mode == "page":
                        page = d[opts.get("page", 0)]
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
                    pdf.render(
                        page, width=min(1100, max(1, int(1600 * page.rect.width / page.rect.height)))
                    ).save(work / "image.png")
            elif mode == "preview" and k in ("txt", "csv", "md", "html"):
                from .core import read_text

                item["text"] = read_text(path)[:30000]
            elif mode == "preview" and k in DOCS:
                from .core import renderer

                engine = opts.get("engine", "auto") if k in ("docx", "xlsx", "pptx") else "lo"
                if renderer(k, engine):
                    import shutil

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
                    raise ValueError(f"「{path.name}」不是图片。请到「文件转换」选择保存格式。")
                raise ValueError("暂时无法预览这个文件，请打开所在文件夹查看。")
            rows.append(item)
        except Exception as e:
            if mode:
                raise
            rows.append({"path": str(path), "error": str(e)})
    return {"items": rows}


def execute(job, work, progress=lambda n: None):
    target = job["target"]
    limit = MAX_PACK_FILES if target == "pack" else 500
    require(0 < len(job["paths"]) <= limit, f"每次处理 1 到 {limit} 个文件")
    paths = [local(p) for p in job["paths"]]
    o = job.get("options", {})
    if job.get("mtimes"):
        require([p.stat().st_mtime_ns for p in paths] == job["mtimes"], "源文件已变更，请重新导入")
    if target == "probe":
        return probe(paths, o, work, progress)
    outputs = []

    def out(ext, suffix=""):
        name = safe_name(job["name"] + suffix + "." + ext)
        file = work / f"output-{len(outputs)}.{ext}"
        outputs.append([file, name])
        return file

    note = ""
    if target == "rename":
        import shutil

        names = o.get("names", [job["name"]])
        require(len(paths) == len(names), "副本数量与名称不一致")
        require(sum(p.stat().st_size for p in paths) <= MAX_OUTPUT, "单次副本总量超过 2 GiB")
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
                name = safe_name(p.name, limit=MAX_FILENAME_UNITS)
                key = name.casefold()
                j = counters.get(key, 1)
                while name.casefold() in used:
                    j += 1
                    name = numbered_name(p.name, j, limit=MAX_FILENAME_UNITS)
                counters[key] = j
                used.add(name.casefold())
                z.write(p, name)
                progress(int(95 * (i + 1) / len(paths)))
    else:
        kinds = [detect(p) for p in paths]
        require(target in choices(kinds, o.get("engine", "auto")), "当前引擎不支持这组格式，请检查文件和设置")
        require(
            len(paths) == 1
            or target in ("merge", "animate", "join")
            or (o.get("pages") and set(kinds) == {"pdf"}),
            "批量任务需要逐个转换或明确指定合并方式",
        )
        from . import images, office, pdf

        if kinds[0] == "pdf" or (kinds[0] in IMAGE and target in ("merge", "pdf")):
            note = pdf.convert(paths, kinds, target, o, out, progress)
        elif kinds[0] in IMAGE:
            note = images.convert(paths, kinds, target, o, out, progress)
        else:
            note = office.convert(paths[0], kinds[0], target, o, out, progress, work)
    total = 0
    require(outputs, "没有生成文件")
    for path, name in outputs:
        length = path.stat().st_size
        total += length
        require(length > 0 and total <= MAX_OUTPUT, "输出为空或总大小超过 2 GiB")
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
        result = {"error": str(e) or type(e).__name__}
    (work / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
