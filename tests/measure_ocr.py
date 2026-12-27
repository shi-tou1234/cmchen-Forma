"""Compare sampling choices on generated scans. This measures field hits, not OCR accuracy."""

import os
import re
import sys
import time
from contextlib import chdir
from pathlib import Path

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from forma.core import TESS
from forma.pdf import ocr_dpi

RESOLUTIONS = (144, 150, 160, 168, 180, 192, 200, 210, 216, 224, 230, 239)
LINES = (
    "FORMA SAMPLE 2026",
    "Document 144",
    "中文识别",
    "姓名编号",
    "联系电话",
    "中文测试",
    "编号 A718",
    "院系信息",
    "Total 365.23",
    "Invoice 476",
    "Extra 240",
    "Form 2983",
    "学号 2387",
    "第一学期",
    "课程名称",
    "Office 15",
    "页码 123",
    "坐标 348",
)


def form(page, number):
    green, dark, mute, white = (0.03, 0.37, 0.32), (0.12, 0.18, 0.22), (0.35, 0.44, 0.48), (1, 1, 1)
    page.draw_rect((20, 20, 400, 135), width=0, fill=green)
    page.insert_text((42, 55), "FORMA    /    2026", fontsize=13, color=white)
    page.insert_text((42, 103), "报名登记表", fontname="china-s", fontsize=27, color=white)
    page.insert_text((322, 103), f"{number:02}", fontsize=39, color=white)
    header = "信息登记" if number == 1 else "补充信息"
    page.insert_text((41, 188), header, fontname="china-s", fontsize=19, color=green)
    page.insert_text((269, 188), "APPLICATION", fontsize=12, color=mute)
    page.draw_line((41, 205), (379, 205), color=green, width=1.4)
    labels = (
        ("姓名", "年级", "院系", "联系方式", "备注")
        if number == 1
        else ("活动日期", "地点", "课程名称", "小组编号", "备注")
    )
    for j, label in enumerate(labels):
        y = 245 + 48 * j
        page.insert_text((41, y), label, fontname="china-s", fontsize=14, color=dark)
        page.draw_line((123, y + 3), (379, y + 3), color=(0.71, 0.78, 0.77), width=1)
    page.draw_rect((20, 488, 400, 535), width=0, fill=(0.93, 0.96, 0.95))
    page.insert_text((41, 517), "示例表单", fontname="china-s", fontsize=13, color=green)
    page.insert_text((279, 517), f"FORM  /  {number:02}  OF 05", fontsize=11, color=green)
    # Include context to avoid matching the footer number when the header is wrong.
    return ("FORMA", "2026", "报名登记表", f"登记表{number:02}", header, "APPLICATION", *labels, "示例表单")


def print_lines(page, size):
    for j, text in enumerate(LINES):
        page.insert_text(
            (40, 35 + 27 * j), text, fontname="helv" if text.isascii() else "china-s", fontsize=size + j % 3
        )
    return LINES


def measure(page, dpi, fields):
    start = time.perf_counter()
    pix = page.get_pixmap(dpi=dpi, alpha=False, annots=False)
    with chdir(TESS):
        data = pix.pdfocr_tobytes(compress=False, language="chi_sim+eng", tessdata=".")
    with fitz.open(stream=data, filetype="pdf") as result:
        text = re.sub(r"\s+", "", result[0].get_text())
    hits = sum(field.replace(" ", "") in text for field in fields)
    return hits, time.perf_counter() - start


def main():
    os.environ["OMP_NUM_THREADS"] = "3"
    hits = [0, 0]
    elapsed = [0.0, 0.0]
    total = 0
    print("Source DPI | Sampled DPI | Fields | 240 dpi hits | Adaptive hits")
    for source in RESOLUTIONS:
        group = [0, 0]
        count = 0
        for n, size in enumerate((None, None, 8, 10, 13), 1):
            with fitz.open() as art, fitz.open() as scan:
                page = art.new_page(width=420, height=560)
                fields = form(page, n) if size is None else print_lines(page, size)
                count += len(fields)
                target = scan.new_page(width=420, height=560)
                target.insert_image(target.rect, stream=page.get_pixmap(dpi=source).tobytes("png"))
                adaptive = ocr_dpi(target)
                for i, dpi in enumerate((240, adaptive)):
                    matched, duration = measure(target, dpi, fields)
                    group[i] += matched
                    hits[i] += matched
                    elapsed[i] += duration
        total += count
        print(source, adaptive, count, *group, sep=" | ", flush=True)
    print(f"Matches out of {total} fields: 240 dpi {hits[0]}, adaptive {hits[1]}")
    print(f"Render and OCR: 240 dpi {elapsed[0]:.2f}s, adaptive {elapsed[1]:.2f}s")


if __name__ == "__main__":
    main()
