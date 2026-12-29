"""Headless local Office bridge. Never execute a shell or render input HTML."""

import csv
import html
import os
import shutil
import subprocess
from contextlib import suppress

from . import sheets
from .core import COM_APPS, ENGINES, SLIDE, WORD, office, read_text, renderer, require
from .errors import FormaError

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
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=work,
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    result = dest / (src.stem + "." + target)
    require(
        res.returncode == 0 and result.is_file() and result.stat().st_size > 0,
        "LibreOffice 无法转换此文件，请检查文档、格式或密码。",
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
        raise FormaError(
            f"{ENGINES[provider]} 无法导出，请检查组件、激活状态或更换引擎。"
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


def paragraph(text, target, level=0):
    if target == "html":
        tag = f"h{level}" if level else "p"
        return f"<{tag}>{html.escape(text)}</{tag}>"
    if target == "md":
        return ("#" * level + " " if level else "") + html.escape(text) + "\n"
    return text


def document_text(lines, target):
    body = "\n".join(lines)
    if target == "html":
        return '<!doctype html><html><head><meta charset="utf-8"></head><body>' + body + "</body></html>"
    return body


def from_plain(path, target):
    # The old HTML → Word route dropped blank paragraphs but kept all spacing
    # inside non-blank lines. Retain the XML restriction on noncharacters.
    text = read_text(path)
    require("\ufffe" not in text and "\uffff" not in text, "文本包含不支持的字符，请清理后重试。")
    return document_text((paragraph(line, target) for line in text.splitlines() if line.strip()), target)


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
            style = block.style if target != "txt" else None
            style = style.name if style else ""
            level = int(style[-1]) if style.startswith("Heading ") and style[-1].isdigit() else 0
            lines.append(paragraph(block.text, target, level))
    return document_text(lines, target)


def convert(p, k, target, o, out, progress, work):
    progress(12)
    src = work / ("input." + k)
    note = ""
    if k not in ("txt", "md", "html", "csv"):
        shutil.copyfile(p, src)
    if target in ("md", "txt", "html") and k in WORD:
        progress(25)
        if k == "txt":
            result = from_plain(p, target)
        elif k in ("md", "html"):
            result = from_word(to_word(clean_markup(p, k)), target)
        else:
            from docx import Document

            result = from_word(Document(src if k == "docx" else run_lo(src, "docx", work)), target)
        out(target).write_text(result, encoding="utf-8")
        return "正文和表格重排，不含嵌图、公式、页眉页脚"
    if k in ("txt", "md", "html"):
        d = to_word(clean_markup(p, k))
        note = "保留基础文字结构，已过滤脚本和图片引用"
        if target == "docx":
            d.save(out("docx"))
            return note
        src = work / "input.docx"
        d.save(src)
    elif k == "csv":
        auto = o.get("csv_auto_types", False)
        require(type(auto) is bool and (not auto or target == "xlsx"), "请选择有效的 CSV 导入方式。")
        if auto:
            require(office(), "自动识别数字和日期需要 LibreOffice，也可以按文本导入。")
            note = "已由 Calc 识别数字和日期，请核对前导零、长编号和日期"
        literal = target == "xlsx" and not auto
        sheets.prepare_csv(read_text(p), src, o.get("csv_delimiter"), literal=literal)
        if literal:
            progress(25)
            return sheets.import_csv(src, out)
    progress(25)
    if k == "xlsx" and target == "csv":
        if "csv_sheets" in o or not office() or not sheets.visible_first(sheets.worksheet_info(src)):
            return sheets.export_csv(src, o.get("csv_sheets", 1), out, progress)
    if k == "pptx" and target in ("txt", "md"):
        from .slides import extract_text

        return extract_text(src, out(target), target, o, progress)
    if k in SLIDE and target in ("png", "jpg"):
        from . import pdf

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
