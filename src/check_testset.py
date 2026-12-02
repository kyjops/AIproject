#!/usr/bin/env python
"""校验 eval/testset_v1.csv（D15 的 30 题题库）。

与 src/check_gold.py 的区别：
- check_gold 校验的是 D7 标注表（doc_id/file_name/device_model/value/unit/evidence），
  管的是「人工标注的每个值能不能回原文」。
- 本脚本校验的是题库（qid/question/gold_answer/answerable/derived），
  管的是「题目本身能不能被这套判分口径公平地评」。

两条核心规则：
1. 有答案的题，evidence 必须逐字出现在原文档该页（扫描件抽不到文字层则降级为 WARN）
2. derived=0 的题，gold_answer 里的数字必须能在 evidence 里找到；
   derived=1 表示答案需要一步换算/计算/语义转写，只查证据位置，不查数值来源

用法：
    python src/check_testset.py
    python src/check_testset.py --csv eval/testset_v1.csv --source-dir data/raw

退出码：0 = 全部通过；1 = 有 FAIL；2 = 缺依赖，原文核对未真正执行（不算通过）
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from check_gold import MissingDependency, norm, page_text, value_traceable  # noqa: E402

DEFAULT_CSV = ROOT / "eval" / "testset_v1.csv"

REQUIRED = ["qid", "doc_id", "file_name", "page", "parameter", "question",
            "gold_answer", "evidence", "answerable", "difficulty", "note",
            "batch", "derived"]
KNOWN_DOCS = {"doc1_scan", "doc2_text", "doc3_docx"}
ANSWERABLE = {"有答案", "拒答"}
REFUSAL_TEXT = "资料中未提及"

# 与 src/baseline.py 的 tokens() 同一套切分：只保留字母/数字/汉字，长度 ≥2
_TOKEN_SPLIT = __import__("re").compile(r"[^0-9A-Za-z\u4e00-\u9fff]+")


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_SPLIT.split((text or "").upper()) if len(t) >= 2]


def text_traceable(gold: str, evidence: str) -> tuple[bool, str]:
    """无数字答案的溯源：关键词命中率。

    标准答案是「答案形态」（如「支持，Modbus RTU」），原文是「参数形态」
    （如「通信协议 Modbus RTU」），整串比对必然失败。这里要求至少命中
    一个 ≥2 字的关键词，全部未命中才判为凭空编造；未全命中降级为 WARN。
    """
    g_tokens = tokens(gold)
    if not g_tokens:
        return False, "标准答案里没有可比对的关键词"
    ev = norm(evidence).upper()
    hit = [t for t in g_tokens if t in ev]
    if not hit:
        return False, f"关键词 {g_tokens} 一个都不在 evidence 里"
    if len(hit) < len(g_tokens):
        return True, f"关键词命中 {len(hit)}/{len(g_tokens)}：{hit}"
    return True, ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="校验 30 题题库")
    ap.add_argument("--csv", default=str(DEFAULT_CSV))
    ap.add_argument("--source-dir", default=str(ROOT / "data" / "raw"))
    ap.add_argument("--min-answerable", type=int, default=5, help="每份文档最少有答案题数")
    ap.add_argument("--min-refusal", type=int, default=1, help="每份文档最少拒答题数")
    args = ap.parse_args(argv)

    path = Path(args.csv)
    if not path.exists():
        print(f"[FAIL] 题库不存在：{path}")
        return 1

    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []
        rows = list(reader)

    print(f"题库：{path}（{len(rows)} 题）")
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        print(f"[FAIL] 缺少列：{', '.join(missing)}")
        return 1

    fails: list[str] = []
    warns: list[str] = []
    deps_missing: set[str] = set()
    stats: dict[str, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "answerable": 0, "refusal": 0, "derived": 0})
    seen_qid: dict[str, int] = {}
    source_dir = Path(args.source_dir)

    for idx, row in enumerate(rows, start=2):
        qid = (row.get("qid") or "").strip()
        doc_id = (row.get("doc_id") or "").strip()
        page_raw = (row.get("page") or "").strip()
        question = (row.get("question") or "").strip()
        gold = (row.get("gold_answer") or "").strip()
        evidence = (row.get("evidence") or "").strip()
        answerable = (row.get("answerable") or "").strip()
        note = (row.get("note") or "").strip()
        derived = (row.get("derived") or "0").strip()

        if not qid:
            fails.append(f"第 {idx} 行：qid 为空")
            continue
        if qid in seen_qid:
            fails.append(f"第 {idx} 行：qid {qid} 与第 {seen_qid[qid]} 行重复")
            continue
        seen_qid[qid] = idx

        if doc_id not in KNOWN_DOCS:
            fails.append(f"第 {idx} 行：doc_id「{doc_id}」不认识")
            continue
        if answerable not in ANSWERABLE:
            fails.append(f"第 {idx} 行：answerable「{answerable}」只能是 有答案 / 拒答")
            continue
        if derived not in ("0", "1"):
            fails.append(f"第 {idx} 行：derived「{derived}」只能是 0 / 1")
            continue
        if not question:
            fails.append(f"第 {idx} 行：question 为空")
            continue
        if not note:
            warns.append(f"第 {idx} 行（{qid}）：note 为空，写不出这题考什么")

        try:
            page = int(page_raw)
            if page < 1:
                raise ValueError
        except ValueError:
            fails.append(f"第 {idx} 行：page「{page_raw}」不是正整数")
            continue

        stats[doc_id]["total"] += 1

        # 拒答题：没有 evidence，gold 必须是标准拒答文本，不能标 derived
        if answerable == "拒答":
            stats[doc_id]["refusal"] += 1
            if evidence:
                fails.append(f"第 {idx} 行（{qid}）：拒答题的 evidence 必须留空")
            if norm(gold) != norm(REFUSAL_TEXT):
                fails.append(f"第 {idx} 行（{qid}）：拒答题的 gold_answer 应为「{REFUSAL_TEXT}」")
            if derived == "1":
                fails.append(f"第 {idx} 行（{qid}）：拒答题不能标 derived")
            continue

        stats[doc_id]["answerable"] += 1
        if derived == "1":
            stats[doc_id]["derived"] += 1
        if not evidence:
            fails.append(f"第 {idx} 行（{qid}）：有答案但 evidence 为空")
            continue
        if not gold:
            fails.append(f"第 {idx} 行（{qid}）：有答案但 gold_answer 为空")
            continue

        # 推导题只查证据位置，不要求数值能回原文
        if derived == "0":
            if norm(gold) and any(ch.isdigit() for ch in gold):
                ok, why = value_traceable(gold, evidence)
            else:
                ok, why = text_traceable(gold, evidence)
            if not ok:
                fails.append(f"第 {idx} 行（{qid}）：gold「{gold}」无法回 evidence —— {why}")
            elif why:
                warns.append(f"第 {idx} 行（{qid}）：{why}")
        else:
            warns.append(f"第 {idx} 行（{qid}）：derived=1，跳过数值溯源（算术/换算/语义转写）")

        name = (row.get("file_name") or "").strip()
        if not name:
            warns.append(f"第 {idx} 行（{qid}）：file_name 为空，跳过原文核对")
            continue
        doc_path = source_dir / name
        if not doc_path.exists():
            warns.append(f"第 {idx} 行（{qid}）：找不到原文档 {doc_path}")
            continue
        try:
            text, why = page_text(doc_path, page)
        except MissingDependency as exc:
            deps_missing.add(str(exc))
            continue
        if text is None:
            warns.append(f"第 {idx} 行（{qid}）：{why}")
        elif not text.strip():
            warns.append(f"第 {idx} 行（{qid}）：第 {page} 页无文字层（扫描件），需人工核对 evidence")
        elif norm(evidence) not in norm(text):
            fails.append(f"第 {idx} 行（{qid}）：evidence 在第 {page} 页原文中找不到")

    for doc_id in KNOWN_DOCS:
        st = stats[doc_id]
        if st["total"] == 0:
            fails.append(f"缺少文档 {doc_id} 的题目")
            continue
        if st["answerable"] < args.min_answerable:
            fails.append(f"{doc_id} 有答案题 {st['answerable']} 道，少于 {args.min_answerable}")
        if st["refusal"] < args.min_refusal:
            fails.append(f"{doc_id} 拒答题 {st['refusal']} 道，少于 {args.min_refusal}")

    print("\n每份文档：")
    for doc_id in KNOWN_DOCS:
        st = stats[doc_id]
        print(f"  {doc_id:<10} 共 {st['total']:>2} | 有答案 {st['answerable']:>2} | "
              f"拒答 {st['refusal']:>2} | 其中推导题 {st['derived']:>2}")

    n_ans = sum(s["answerable"] for s in stats.values())
    n_ref = sum(s["refusal"] for s in stats.values())
    n_dev = sum(s["derived"] for s in stats.values())
    print(f"\n合计：{len(rows)} 题 | 有答案 {n_ans} | 拒答 {n_ref} | 推导题 {n_dev}")
    by_batch = defaultdict(int)
    for r in rows:
        by_batch[(r.get("batch") or "?").strip()] += 1
    print("按批次：" + " / ".join(f"{k} {v} 题" for k, v in sorted(by_batch.items())))

    if deps_missing:
        print("\n[FAIL] 原文核对没有真正执行 —— 环境缺依赖：")
        for msg in sorted(deps_missing):
            print(f"  - {msg}")
        print("\n结论：未通过（缺依赖时「evidence 是否真在原文该页」根本没查，不能报通过）。")
        return 2

    if warns:
        print(f"\nWARN（{len(warns)} 条）：")
        for w in warns:
            print(f"  - {w}")
    if fails:
        print(f"\nFAIL（{len(fails)} 条，必须修复）：")
        for f_ in fails:
            print(f"  - {f_}")
        print("\n结论：未通过。")
        return 1

    print("\n结论：通过。题面、标准答案、证据位置三者对得上。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
