# -*- coding: utf-8 -*-
"""把 docx 导出为 markdown，供 GitHub 网页直接阅读。

为什么要这个脚本：仓库里放 .docx，GitHub 只能下载不能预览；再手写一份 md 又会变成
「两份材料对不上」——那正是这次整改要避免的。所以 md 一律从 docx 导出，不手改。

用法：
    python tools/docx_to_md.py docs/整改06_作业完成情况说明.docx
    python tools/docx_to_md.py in.docx -o out.md
"""
import argparse
import os
import sys

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph


def iter_blocks(doc):
    """按文档顺序产出段落与表格（python-docx 默认只给 paragraphs / tables 两个列表）。"""
    body = doc.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, doc)
        elif child.tag == qn("w:tbl"):
            yield Table(child, doc)


def max_size(p):
    sizes = [r.font.size.pt for r in p.runs if r.font.size]
    return max(sizes) if sizes else 0.0


def bold(p):
    return any(r.font.bold for r in p.runs if r.text.strip())


def to_md(doc, header_note=""):
    out = []
    for block in iter_blocks(doc):
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if not text:
                continue
            size, is_bold = max_size(block), bold(block)
            if size >= 18:
                out.append("# " + text)
            elif size >= 12.5 and is_bold:
                out.append("## " + text)
            elif size >= 10.8 and is_bold:
                out.append("### " + text.replace("\u3000", " "))
            elif size >= 10.8 and not is_bold:
                out.append("*" + text + "*")
            else:
                out.append(text)
        else:
            rows = [
                [c.text.strip().replace("\n", " ").replace("|", "\\|") for c in r.cells]
                for r in block.rows
            ]
            if not rows:
                continue
            width = len(rows[0])
            out.append("| " + " | ".join(rows[0]) + " |")
            out.append("|" + "|".join([" --- "] * width) + "|")
            for r in rows[1:]:
                if len(r) < width:
                    r = r + [""] * (width - len(r))
                out.append("| " + " | ".join(r[:width]) + " |")
        out.append("")

    text = "\n".join(out).rstrip() + "\n"
    # 压掉连续空行
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    if header_note:
        lines = text.split("\n")
        text = "\n".join(lines[:1] + ["", header_note] + lines[1:])
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--note", default="", help="插在标题下方的一行说明")
    args = ap.parse_args()

    if not os.path.isfile(args.src):
        sys.exit(f"找不到文件：{args.src}")

    doc = Document(args.src)
    md = to_md(doc, header_note=args.note)

    out = args.out or os.path.splitext(args.src)[0] + ".md"
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(md)
    print(f"已导出：{out}（{len(md)} 字符）")


if __name__ == "__main__":
    main()
