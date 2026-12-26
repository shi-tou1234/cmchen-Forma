"""Private worker. A job only produces files inside its own scratch space."""

import json
import sys
import zipfile
from pathlib import Path

from .core import DOCS, IMAGE, MAX_OUTPUT, choices, detect, local, require, safe_name


def probe(paths, opts, work, progress):
    from contextlib import ExitStack

    rows = []
    mode = opts.get("view", "")
    if mode:
        from . import images, pdf
    for i, path in enumerate(paths):
        progress(int(i / len(paths) * 90))
        try:
            k = detect(path)
            item = {
                "kind": k,
                "path": str(path),
                "bytes": path.stat().st_size,
                "mtime": path.stat().st_mtime_ns,
            }
            if not mode and k == "pdf":
                import pymupdf

                with pymupdf.open(path, filetype="pdf") as pdf_file:
                    item["locked"] = bool(
                        pdf_file.needs_pass or (pdf_file.metadata or {}).get("encryption")
                    )
                    if not item["locked"]:
                        item["count"] = len(pdf_file)
            if not mode and k in ("png", "jpg", "gif", "webp", "bmp", "tiff", "avif", "ico"):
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
            if mode in ("image", "preview") and k in IMAGE:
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
            elif mode in ("pdf", "preview", "page") and k == "pdf":
                with ExitStack() as stack:
                    d = pdf.opened(stack, path, opts.get("pw", ""))
                    item["count"] = len(d)
                    item["locked"] = bool((d.metadata or {}).get("encryption"))
                    if mode == "pdf":
                        require(len(d) <= 500, "缩略图工作台最多载入 500 页，更多页请使用转换页")
                        for j, page in enumerate(d):
                            if j % 5 == 0:
                                progress(int(95 * (i + j / len(d)) / len(paths)))
                            pdf.render(
                                page, width=min(155, max(1, int(205 * page.rect.width / page.rect.height)))
                            ).save(work / f"{i}-{j}.png")
                    else:
                        page = d[opts.get("page", 0)]
                        if mode == "page":
                            changes = opts.get("changes", {})
                            pdf.apply_page(page, opts.get("rotation", 0), changes, pdf.load_stamp(changes))
                        pdf.render(
                            page, width=min(1100, max(1, int(1600 * page.rect.width / page.rect.height)))
                        ).save(work / "image.png")
            elif mode == "preview" and k in ("txt", "csv", "md", "html"):
                from .core import read_text

                item["text"] = read_text(path)[:30000]
            elif mode == "preview" and k in DOCS:
                from .core import office

                if office():
                    import shutil

                    from .office import run_lo

                    src = work / ("input." + k)
                    shutil.copyfile(path, src)
                    with ExitStack() as stack:
                        d = pdf.opened(stack, run_lo(src, "pdf", work))
                        pdf.render(d[0], width=960).save(work / "image.png")
                else:
                    item["text"] = "预览需要 LibreOffice"
            elif mode:
                raise ValueError("所选文件不适合当前工作台")
            rows.append(item)
        except Exception as e:
            if mode:
                raise
            rows.append({"path": str(path), "error": str(e)})
    return {"items": rows}


def execute(job, work, progress=lambda n: None):
    paths = [local(p) for p in job["paths"]]
    require(0 < len(paths) <= 500, "每次处理 1 到 500 个文件")
    o = job.get("options", {})
    target = job["target"]
    if target == "probe":
        return probe(paths, o, work, progress)
    if job.get("mtimes"):
        require([p.stat().st_mtime_ns for p in paths] == job["mtimes"], "源文件已变更，请重新导入")
    outputs = []

    def out(ext, suffix=""):
        name = safe_name(job["name"] + suffix + "." + ext)
        file = work / f"output-{len(outputs)}.{ext}"
        outputs.append([file, name])
        return file

    note = ""
    if target == "pack":
        used = set()
        with zipfile.ZipFile(out("zip"), "w", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as z:
            for i, p in enumerate(paths):
                name = safe_name(p.name)
                j = 1
                while name.lower() in used:
                    j += 1
                    name = f"{p.stem} ({j}){p.suffix}"
                used.add(name.lower())
                z.write(p, name)
                progress(int(95 * (i + 1) / len(paths)))
    else:
        kinds = [detect(p) for p in paths]
        require(target in choices(kinds), "当前引擎不支持这组格式，请检查文件和设置")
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
