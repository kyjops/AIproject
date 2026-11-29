"""D4 用：给 pdfplumber 提 issue 的最小复现脚本（不属于抽取管线，生产代码不要 import 它）。

背景：同一页里画四种角度的同一串字，看 pdfplumber 默认把它们读成什么顺序。
目的：证明「逆时针 90 度」会被读反，而「顺时针 90 度」不会；
      且 char_dir_rotated="btt" 只能修好其中一个、同时弄坏另一个。

用法（项目 venv 内）：
    python tools/repro_upstream_pdfplumber_rotated.py
输出：
    当前目录下生成 repro_rotated.pdf（自包含，不需要外部 PDF）
    终端打印四种角度的对照表 + PASS/FAIL
"""

import io
import sys

import pdfplumber
from pdfplumber.utils import extract_text as extract_text_from_chars

# (标签, 文本矩阵, 绘制起点)
LINES = [
    ("Zero", b"1 0 0 1 60 700", "0 deg"),
    ("CCW90", b"0 1 -1 0 200 500", "+90 deg (counter-clockwise)"),
    ("Flip180", b"-1 0 0 -1 400 500", "180 deg"),
    ("CW90", b"0 -1 1 0 500 200", "-90 deg (clockwise)"),
]


def make_pdf(path: str) -> None:
    """写一页 PDF，四种角度各一行，字号 20，Helvetica。"""
    parts = []
    for text, matrix, _ in LINES:
        parts.append(b"BT /F1 20 Tf " + matrix + b" Tm (" + text.encode() + b") Tj ET\n")
    content = b"".join(parts)

    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] "
           b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        5: b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
    }

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = {}
    for num in sorted(objs):
        offsets[num] = out.tell()
        out.write(b"%d 0 obj\n" % num + objs[num] + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n" % (max(objs) + 1))
    out.write(b"0000000000 65535 f \n")
    for num in range(1, max(objs) + 1):
        out.write(b"%010d 00000 n \n" % offsets[num])
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
              % (max(objs) + 1, xref))
    with open(path, "wb") as f:
        f.write(out.getvalue())


def split_by_line(page):
    """按 content stream 顺序切出每一行的 chars（本页四行长度已知，不重不漏）。"""
    out, i = [], 0
    for text, _, _ in LINES:
        out.append(page.chars[i:i + len(text)])
        i += len(text)
    return out


def main() -> int:
    path = "repro_rotated.pdf"
    make_pdf(path)

    print("pdfplumber", pdfplumber.__version__, "/ Python", sys.version.split()[0])
    print("PDF:", path)
    print()

    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        print("content stream order (page.chars):", "".join(c["text"] for c in page.chars))
        print("page.extract_text() default    :", repr(page.extract_text()))
        print("page.extract_text(char_dir_rotated='btt'):",
              repr(page.extract_text(char_dir_rotated="btt")))
        print()

        header = f"{'line':8} {'angle':28} {'default':10} {'btt':10}"
        print(header)
        print("-" * len(header))
        bad_default = bad_btt = 0
        for (text, _, angle), chars in zip(LINES, split_by_line(page)):
            got_default = extract_text_from_chars(chars)
            got_btt = extract_text_from_chars(chars, char_dir_rotated="btt")
            if angle.startswith(("+90", "-90")):
                bad_default += got_default != text
                bad_btt += got_btt != text
            print(f"{text:8} {angle:28} {got_default:10} {got_btt:10}")

    print()
    print("只看两条 90 度的行（180 度本身没有唯一正确顺序，不计入）：")
    print(f"  default 读对 {2 - bad_default}/2")
    print(f"  btt     读对 {2 - bad_btt}/2")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
