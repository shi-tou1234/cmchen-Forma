"""Headless local Office bridge. Never execute a shell or render input HTML."""

import csv
import html
import io
import os
import shutil
import subprocess
from contextlib import suppress

from . import pdf
from .core import COM_APPS, ENGINES, SLIDE, WORD, office, read_text, renderer, require

PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting">
<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>
<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>
<prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop>
</item>
<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>
<item oor:path="/org.openoffice.Office.Jobs/Jobs/UpdateCheck/Arguments"><prop oor:name="AutoCheckEnabled" oor:op="fuse"><value>false</value></prop></item>
</oor:items>"""


def run_lo(src, target, work):
    exe = office()
    require(exe, "未找到 LibreOffice，请查看设置")
    profile = work / "profile"
    user = profile / "user"
    user.mkdir(parents=True, exist_ok=True)
    (user / "registrymodifications.xcu").write_text(PROFILE, encoding="utf-8")
    dest = work / ("to-" + target)
    dest.mkdir(exist_ok=True)
    filters = {
        "csv": "csv:Text - txt - csv (StarCalc):44,34,76,1",
        "txt": "txt:Text (encoded):UTF8",
        "doc": "doc:MS Word 97",
        "docx": "docx:Office Open XML Text",
        "xlsx": "xlsx:Calc Office Open XML",
        "pptx": "pptx:Impress MS PowerPoint 2007 XML",
        "ppt": "ppt:MS PowerPoint 97",
        "xls": "xls:MS Excel 97",
    }
    args = [
        str(exe),
        "-env:UserInstallation=" + profile.as_uri(),
        "-env:BUNDLED_EXTENSIONS=" + (work / "noext").as_uri(),
        "--headless",
        "--norestore",
        "--nodefault",
        "--nofirststartwizard",
        "--nolockcheck",
    ]
    if src.suffix == ".csv":
        args += ["--infilter=Text - txt - csv (StarCalc):44,34,76,1,,0,true,true,false,false,false,0,false"]
    args += ["--convert-to", filters.get(target, target), "--outdir", str(dest), str(src)]
    env = os.environ.copy()
    if "LD_LIBRARY_PATH_ORIG" in env:
        env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
    else:
        env.pop("LD_LIBRARY_PATH", None)
    if os.name == "nt":
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)
    res = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=work,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    result = dest / (src.stem + "." + target)
    require(
        res.returncode == 0 and result.exists() and result.stat().st_size > 0,
        "LibreOffice 无法转换此文件，请检查文档、格式或密码。" + res.stdout.decode(errors="replace")[-300:],
    )
    return result


def desktop_pdf(src, kind, provider, dest):
    """Use only a new automation instance and a local, prechecked OOXML copy."""
    import pythoncom
    import win32ts
    from win32com.client import dynamic

    # Presentation and WPS applications can share the interactive process.
    shared = {"wps.exe", "et.exe", "wpp.exe"} if provider == "wps" else {"powerpnt.exe"}
    if provider == "wps" or kind == "pptx":
        running = {name.lower() for _, _, name, _ in win32ts.WTSEnumerateProcesses(None, 1, 0) if name}
        require(not shared & running, f"{ENGINES[provider]} 正在运行。请关闭对应程序或改用 LibreOffice。")
    progid = COM_APPS[provider][kind]
    app = doc = collection = None
    owned = False
    try:
        dispatch = pythoncom.CoCreateInstance(
            progid, None, pythoncom.CLSCTX_LOCAL_SERVER, pythoncom.IID_IDispatch
        )
        app = dynamic.Dispatch(dispatch)
        collection = getattr(app, {"docx": "Documents", "xlsx": "Workbooks", "pptx": "Presentations"}[kind])
        require(collection.Count == 0, "检测到已有文档，请改用其他引擎")
        owned = True
        app.AutomationSecurity = 3
        app.DisplayAlerts = 1 if kind == "pptx" else 0
        if kind == "docx":
            doc = collection.Open(str(src), False, True, False)
            doc.ExportAsFixedFormat(str(dest), 17)
        elif kind == "xlsx":
            app.EnableEvents = False
            doc = collection.Open(str(src), 0, True)
            doc.ExportAsFixedFormat(0, str(dest))
        else:
            doc = collection.Open(str(src), -1, 0, 0)
            doc.SaveAs(str(dest), 32)
    except pythoncom.com_error as exc:
        raise ValueError(
            f"{ENGINES[provider]} 无法导出，请检查组件、激活状态或更换引擎 ({exc.hresult})"
        ) from exc
    finally:
        if doc is not None:
            with suppress(Exception):
                doc.Close() if kind == "pptx" else doc.Close(False)
        if owned:
            with suppress(Exception):
                if collection.Count == 0:
                    app.Quit()
    require(dest.is_file() and dest.stat().st_size, "办公组件未生成 PDF")
    return dest


def render_pdf(src, work, engine):
    kind = src.suffix[1:].lower()
    provider = renderer(kind, engine) if kind in COM_APPS["ms"] else renderer(kind, "lo")
    require(provider, "缺少可用的文档引擎，请在设置中切换")
    if provider == "lo":
        return run_lo(src, "pdf", work)
    return desktop_pdf(src, kind, provider, work / "render.pdf")


def sheet_data(src, kind, out):
    import openpyxl

    if kind == "csv":
        from openpyxl.cell import WriteOnlyCell

        book = openpyxl.Workbook(write_only=True)
        sheet = book.create_sheet()
        with src.open(encoding="utf-8", newline="") as stream:
            for i, values in enumerate(csv.reader(stream)):
                require(i < 1048576 and len(values) <= 16384, "数据超过 Excel 行列上限")
                row = []
                for value in values:
                    require(len(value) <= 32767, "单元格超过 Excel 文字上限")
                    cell = WriteOnlyCell(sheet, value=value)
                    cell.data_type = "s"
                    row.append(cell)
                sheet.append(row)
        book.save(out("xlsx"))
        return "已按文本导入，保留前导零"
    book = openpyxl.load_workbook(src, read_only=True, data_only=True, keep_links=False)
    try:
        sheet = book.worksheets[0]
        require((sheet.max_row or 0) * (sheet.max_column or 0) <= 5_000_000, "表格范围过大")
        with out("csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            for values in sheet.values:
                writer.writerow(
                    [
                        "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                        for v in values
                    ]
                )
    finally:
        book.close()
    return "仅首张工作表，公式取缓存值，未缓存的结果为空"


def clean_markup(p, k):
    import markdown
    from bs4 import BeautifulSoup

    s = read_text(p)
    if k == "md":
        s = markdown.markdown(s, extensions=["tables", "fenced_code"])
    if k == "txt":
        s = "".join("<p>" + html.escape(line) + "</p>" for line in s.splitlines())
    soup = BeautifulSoup(s, "html.parser")
    for t in soup.find_all(["script", "style", "iframe", "object", "svg", "template", "head", "form"]):
        t.decompose()
    allowed = "h1 h2 h3 h4 h5 h6 p br strong b i em pre code ul ol li blockquote table th td tr thead tbody hr sub sup".split()
    for tag in soup.find_all(True):
        if tag.name not in allowed:
            tag.unwrap()
        else:
            tag.attrs = {}
    from bs4 import Comment, Doctype, ProcessingInstruction

    for node in soup.find_all(string=lambda x: isinstance(x, (Comment, Doctype, ProcessingInstruction))):
        node.extract()
    return soup


def to_word(soup):
    from docx import Document
    from docx.oxml.ns import qn

    d = Document()
    d.styles["Normal"].font.name = "Calibri"
    d.styles["Normal"].element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
    for tag in soup.contents:
        name = tag.name or ""
        text = tag.get_text().strip()
        if not text:
            continue
        if name == "table":
            rows = [[c.get_text() for c in row.find_all(["td", "th"])] for row in tag.find_all("tr")]
            if rows and max(map(len, rows)):
                require(len(rows) * max(map(len, rows)) < 30000, "表格过大")
                table = d.add_table(rows=len(rows), cols=max(map(len, rows)))
                table.style = "Table Grid"
                for tr, row in zip(table.rows, rows):
                    for cell, v in zip(tr.cells, row):
                        cell.text = v
        elif name in ("ol", "ul"):
            for li in tag.find_all("li"):
                d.add_paragraph(li.get_text(), "List Number" if name == "ol" else "List Bullet")
        elif name.startswith("h") and name[-1].isdigit():
            d.add_heading(text, int(name[-1]))
        else:
            para = d.add_paragraph()
            for item in getattr(tag, "contents", [tag]):
                if item.name == "br":
                    para.add_run().add_break()
                else:
                    run = para.add_run(item.get_text())
                    run.bold = item.name in ("strong", "b")
                    run.italic = item.name in ("i", "em")
    return d


def from_word(d, target):
    from docx.table import Table

    lines = []
    for block in d.iter_inner_content():
        if isinstance(block, Table):
            rows = [[c.text for c in row.cells] for row in block.rows]
            if target == "html":
                lines.append(
                    '<table border="1">'
                    + "".join(
                        "<tr>" + "".join("<td>" + html.escape(c) + "</td>" for c in r) + "</tr>" for r in rows
                    )
                    + "</table>"
                )
            elif target == "txt":
                lines.extend("\t".join(row) for row in rows)
            elif rows:
                data = [
                    "| " + " | ".join(c.replace("|", r"\|").replace("\n", " ") for c in row) + " |"
                    for row in rows
                ]
                data.insert(1, "|" + "---|" * len(rows[0]))
                lines.extend(data + [""])
        else:
            s = block.text
            style = block.style.name if block.style else ""
            level = int(style[-1]) if style.startswith("Heading ") and style[-1].isdigit() else 0
            if target == "html":
                tag = f"h{level}" if level else "p"
                lines.append(f"<{tag}>{html.escape(s)}</{tag}>")
            elif target == "md":
                lines.extend([("#" * level + " " if level else "") + html.escape(s), ""])
            else:
                lines.append(s)
    return (
        ('<!doctype html><html><head><meta charset="utf-8"></head><body>' if target == "html" else "")
        + "\n".join(lines)
        + ("</body></html>" if target == "html" else "")
    )


def convert(p, k, target, o, out, progress, work):
    from docx import Document

    progress(12)
    src = work / ("input." + k)
    d = None
    note = ""
    if k in ("txt", "md", "html"):
        d = to_word(clean_markup(p, k))
        if target == "docx":
            d.save(out("docx"))
            return "保留基础文字结构，已过滤脚本和图片引用"
        src = work / "input.docx"
        d.save(src)
        note = "保留基础文字结构，已过滤脚本和图片引用"
    elif k == "csv":
        text = read_text(p)
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = "excel"
        with src.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            for row in csv.reader(io.StringIO(text), dialect):
                w.writerow(
                    [
                        (
                            "'" + s
                            if s.lstrip().startswith(("=", "+", "@", "-"))
                            and not s.strip().lstrip("-").replace(".", "", 1).isdigit()
                            else s
                        )
                        for s in row
                    ]
                )
    else:
        shutil.copyfile(p, src)
    progress(25)
    if target in ("md", "txt", "html") and k in WORD:
        if d is None:
            d = Document(src if k == "docx" else run_lo(src, "docx", work))
        out(target).write_text(from_word(d, target), encoding="utf-8")
        return "正文和表格重排，不含嵌图、公式、页眉页脚"
    if (k, target) in (("csv", "xlsx"), ("xlsx", "csv")) and not office():
        return sheet_data(src, k, out)
    if k == "pptx" and target == "txt":
        from pptx import Presentation

        with out("txt").open("w", encoding="utf-8") as text:
            for i, slide in enumerate(Presentation(src).slides, 1):
                print(f"第 {i} 页", file=text)
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        print(shape.text, file=text)
                    elif shape.has_table:
                        for row in shape.table.rows:
                            print("\t".join(c.text for c in row.cells), file=text)
        return "已提取各页文本框和表格，不含图片、组合形状及备注"
    if k in SLIDE and target in ("png", "jpg"):
        slides = render_pdf(src, work, o.get("engine", "auto"))
        return pdf.convert([slides], ["pdf"], target, o, out, progress)
    if target == "pdf":
        result = render_pdf(src, work, o.get("engine", "auto") if k in COM_APPS["ms"] else "lo")
    else:
        result = run_lo(src, target, work)
    progress(90)
    if target == "csv":
        with (
            result.open(encoding="utf-8-sig", newline="") as f,
            out(target).open("w", encoding="utf-8-sig", newline="") as dest,
        ):
            w = csv.writer(dest)
            for row in csv.reader(f):
                w.writerow([("'" + v if v.lstrip().startswith(("=", "+", "@")) else v) for v in row])
        return "CSV 仅导出首张工作表的值"
    shutil.copyfile(result, out(target))
    return note or "请核对字体、分页与公式"
