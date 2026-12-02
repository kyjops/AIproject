#!/usr/bin/env python
"""D7 人工标注表校验脚本。

只做一件事：把 eval/gold/D7_gold.csv 逐行检查一遍，告诉你哪些行不满足
「每个值都能回原文指认；不含推测」这条验收标准。

用法：
    python src/check_gold.py
    python src/check_gold.py --csv eval/gold/D7_gold.csv
    python src/check_gold.py --source-dir data/raw      # 额外核对 evidence 是否真在原文档该页
    python src/check_gold.py --min-filled 5 --min-refusal 1

退出码：0 = 全部通过；1 = 有 FAIL 行；2 = 缺依赖，原文核对未真正执行（不算通过）
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CSV = ROOT / "eval" / "gold" / "D7_gold.csv"

COLUMNS = ["doc_id", "file_name", "page", "device_model", "parameter", "value", "unit", "evidence"]
EXPECTED_DOCS = {"doc1_scan": "扫描版 PDF", "doc2_text": "文本版 PDF", "doc3_docx": "Word 文档"}

# 各种连字符/波浪号/破折号统一成一个 '-'，避免全角半角差异导致误判
_DASHES = dict.fromkeys(map(ord, "~～〜﹏-−–—－"), "-")
_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


class MissingDependency(RuntimeError):
    """原文核对所需的第三方库缺失。

    这一项必须是硬错误，不能降级成 WARN：缺 pdfplumber / python-docx 时
    「evidence 是否真在原文该页」这一步根本没执行，任何「结论：通过」都是假的。
    """


def norm(text: str) -> str:
    """归一化：全角转半角、统一波浪号、去掉所有空白。"""
    s = unicodedata.normalize("NFKC", text or "")
    s = s.translate(_DASHES)
    return re.sub(r"\s+", "", s)


def numbers(text: str) -> list[str]:
    """抽出所有数字（含小数、负号），用于「数值能否回原文指认」的判断。"""
    out = []
    for m in _NUM_RE.findall(norm(text)):
        out.append(m.lstrip("+"))
    return out


def value_traceable(value: str, evidence: str) -> tuple[bool, str]:
    """value 能否在 evidence 里找到依据。

    优先按数字比对（范围值、带单位的数值都适用），没有数字时退回整串子串比对。
    """
    v, e = norm(value), norm(evidence)
    v_nums, e_nums = numbers(value), numbers(evidence)
    if v_nums:
        pos = 0
        for n in v_nums:
            try:
                pos = e_nums.index(n, pos) + 1
            except ValueError:
                return False, f"数字 {n} 在原文片段中找不到"
        return True, ""
    if v and v in e:
        return True, ""
    return False, "该值不是原文片段的子串"


def page_text(path: Path, page: int) -> tuple[str | None, str]:
    """尽力抽取某一页的文字，返回 (文本, 说明)。取不到时文本为 None。

    缺依赖（pdfplumber / python-docx）时抛 MissingDependency，而不是返回 None：
    「核对没做」和「核对做不了」是两件事，前者不能算通过。
    """
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            import pdfplumber  # type: ignore
        except ModuleNotFoundError as exc:
            raise MissingDependency(
                "未安装 pdfplumber，PDF 原文核对无法执行（pip install -r requirements.txt）"
            ) from exc
        try:
            with pdfplumber.open(str(path)) as pdf:
                if page < 1 or page > len(pdf.pages):
                    return None, f"页码 {page} 超出范围（该 PDF 共 {len(pdf.pages)} 页）"
                return (pdf.pages[page - 1].extract_text() or ""), ""
        except Exception as exc:  # 文件损坏、加密等
            return None, f"读取原文档失败：{type(exc).__name__}: {exc}"
    if suffix in (".docx", ".doc"):
        try:
            import docx  # type: ignore
        except ModuleNotFoundError as exc:
            raise MissingDependency(
                "未安装 python-docx，Word 原文核对无法执行（pip install -r requirements.txt）"
            ) from exc
        try:
            d = docx.Document(str(path))
            parts = [p.text for p in d.paragraphs]
            for table in d.tables:
                for row in table.rows:
                    parts.extend(cell.text for cell in row.cells)
            return "\n".join(parts), ""
        except Exception as exc:  # 文件损坏、加密等
            return None, f"读取原文档失败：{type(exc).__name__}: {exc}"
    return None, f"不支持的文件类型：{suffix}"


def main() -> int:
    ap = argparse.ArgumentParser(description="校验 D7 人工标注表")
    ap.add_argument("--csv", default=str(DEFAULT_CSV), help="标注表路径")
    ap.add_argument("--source-dir", default=str(ROOT / "data" / "raw"),
                    help="原始文档目录，用于额外核对 evidence 是否真在该页出现")
    ap.add_argument("--min-filled", type=int, default=5, help="每份文档最少有效标注行数")
    ap.add_argument("--min-refusal", type=int, default=1, help="每份文档最少拒答行数")
    args = ap.parse_args()

    csv_path = Path(args.csv)
    if not csv_path.exists():
        print(f"[FAIL] 标注表不存在：{csv_path}")
        return 1

    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []
        rows = list(reader)

    missing_cols = [c for c in COLUMNS if c not in header]
    print(f"标注表：{csv_path}（{len(rows)} 行）")
    if missing_cols:
        print(f"[FAIL] 缺少列：{', '.join(missing_cols)}")
        print(f"       表头应为：{','.join(COLUMNS)}")
        return 1

    fails: list[str] = []
    warns: list[str] = []
    deps_missing: set[str] = set()
    stats: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "filled": 0, "refusal": 0})
    seen: dict[tuple, int] = {}
    source_dir = Path(args.source_dir)

    for idx, row in enumerate(rows, start=2):  # 第 1 行是表头
        doc_id = (row.get("doc_id") or "").strip()
        page_raw = (row.get("page") or "").strip()
        value = (row.get("value") or "").strip()
        unit = (row.get("unit") or "").strip()
        evidence = (row.get("evidence") or "").strip()
        model = (row.get("device_model") or "").strip()
        param = (row.get("parameter") or "").strip()

        if doc_id == "example":
            fails.append(f"第 {idx} 行：示例行未删除（doc_id=example），正式提交前必须删掉")
            continue
        if doc_id not in EXPECTED_DOCS:
            fails.append(f"第 {idx} 行：doc_id「{doc_id}」不认识，应为 {' / '.join(EXPECTED_DOCS)}")
            continue

        stats[doc_id]["total"] += 1

        try:
            page = int(page_raw)
            if page < 1:
                raise ValueError
        except ValueError:
            fails.append(f"第 {idx} 行：page「{page_raw}」不是正整数（要填 PDF 物理页）")
            continue

        # 拒答行：evidence 为空，value/unit 也必须为空
        if not evidence:
            stats[doc_id]["refusal"] += 1
            if value or unit:
                fails.append(f"第 {idx} 行：evidence 为空但填了 value/unit，拒答行这两列必须留空")
            continue

        stats[doc_id]["filled"] += 1
        if not model:
            fails.append(f"第 {idx} 行：device_model 为空")
        if not param:
            fails.append(f"第 {idx} 行：parameter 为空")
        if not value:
            warns.append(f"第 {idx} 行：evidence 有内容但 value 为空，确认不是漏填")

        if value:
            ok, why = value_traceable(value, evidence)
            if not ok:
                fails.append(f"第 {idx} 行：value「{value}」无法回原文指认 —— {why}")
        if unit and unit != "-" and norm(unit) not in norm(evidence):
            warns.append(f"第 {idx} 行：unit「{unit}」没出现在 evidence 里，确认出处")

        key = (doc_id, page, norm(param), norm(value))
        if key in seen:
            fails.append(f"第 {idx} 行：与第 {seen[key]} 行重复（同文档/页/参数/值）")
        else:
            seen[key] = idx

        # 可选：拿原文档核对 evidence 是否真在该页
        name = (row.get("file_name") or "").strip()
        if name and source_dir.is_dir():
            path = source_dir / name
            if not path.exists():
                warns.append(f"第 {idx} 行：找不到原文档 {path}，跳过原文核对")
            else:
                try:
                    text, note = page_text(path, page)
                except MissingDependency as exc:
                    # 缺依赖 = 这一步没执行，不能降级成 WARN，最后要硬失败
                    deps_missing.add(str(exc))
                    continue
                if text is None:
                    warns.append(f"第 {idx} 行：{note}")
                elif not text.strip():
                    warns.append(f"第 {idx} 行：第 {page} 页抽不到文字层（扫描件需先 OCR），请人工核对 eviden\
ce")
                elif norm(evidence) not in norm(text):
                    fails.append(f"第 {idx} 行：evidence 在第 {page} 页原文中找不到（逐字摘录才对）")

    # 每份文档的数量要求
    for doc_id, label in EXPECTED_DOCS.items():
        st = stats[doc_id]
        if st["total"] == 0:
            fails.append(f"缺少文档 {doc_id}（{label}）的标注：一行都没有")
            continue
        if st["filled"] < args.min_filled:
            fails.append(f"{doc_id}（{label}）有效标注 {st['filled']} 行，少于要求的 {args.min_filled} 行")
        if st["refusal"] < args.min_refusal:
            fails.append(f"{doc_id}（{label}）拒答行 {st['refusal']} 行，至少要 {args.min_refusal} 行")

    # 输出
    print("\n每份文档统计：")
    for doc_id in EXPECTED_DOCS:
        st = stats[doc_id]
        print(f"  {doc_id:<11} 共 {st['total']:>2} 行 | 有效 {st['filled']:>2} | 拒答 {st['refusal']:>2}")

    filled_total = sum(s["filled"] for s in stats.values())
    refusal_total = sum(s["refusal"] for s in stats.values())
    print(f"\n合计：有效标注 {filled_total} 行，拒答 {refusal_total} 行")

    if deps_missing:
        print("\n[FAIL] 原文核对没有真正执行 —— 环境缺依赖：")
        for msg in sorted(deps_missing):
            print(f"  - {msg}")
        print("\n结论：未通过（缺依赖时「evidence 是否真在原文该页」根本没查，不能报通过）。")
        return 2

    if warns:
        print(f"\nWARN（{len(warns)} 条，可选择接受）：")
        for w in warns:
            print(f"  - {w}")
    if fails:
        print(f"\nFAIL（{len(fails)} 条，必须修复）：")
        for f_ in fails:
            print(f"  - {f_}")
        print("\n结论：未通过。按上面 FAIL 逐条改，改完重跑。")
        return 1

    print("\n结论：通过。所有值都能回原文指认，可以提交。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
