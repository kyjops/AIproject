"""D13 用：从各次真实运行的 JSON 里筛出失败候选，供人工归类。

设计原则：
- 只做「筛」，不做「判类」。四类（没检索到 / 检索到答错 / 格式错 / 编造）靠人看原文归类，
  脚本插手分类就会把「我觉得会失败」写进案例集，那是编。
- 每条都带来源文件，能点回原始记录；没有出处的条目直接不收。
- 除了 verdict 不为 correct 的，还额外筛两类结构问题：
  ① 说有答案但值是空 / 参数名是空；② 给了答案却没出处（或答案里出现两份文档名但只有一条出处）。

用法：
    python src/collect_failures.py            # 汇总所有来源
    python src/collect_failures.py --detail   # 连原始模型输出一起打印
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SOURCES = [
    ("基线A", "eval/baseline_A.json"),
    ("基线B", "eval/baseline_B.json"),
    ("D6批次", "eval/run_v01.json"),
    ("v0.2", "eval/run_v02.json"),
    ("v0.2重跑2", "eval/run_v02_rep2.json"),
    ("v0.2无OCR兜底", "eval/run_v02_no_transcript.json"),
    ("v1", "eval/run_v1.json"),
    ("探针", "eval/run_probe_v1.json"),
]

BAD = {"wrong", "partial", "over_refusal", "hallucination", "error", "unclear"}

# 答案里点了两份文档名，却只回传一条出处 —— 出处不全
DOC_NAMES = ("ABC-200", "XYZ-1000", "DEF-30")


def _results(data: dict) -> list[dict]:
    return data.get("results") or data.get("items") or []


def _value(r: dict) -> str:
    for k in ("pred_answer", "answer", "raw"):
        v = r.get(k)
        if v:
            return str(v)
    return ""


def scan(detail: bool = False) -> list[dict]:
    out: list[dict] = []
    for stage, rel in SOURCES:
        p = ROOT / rel
        if not p.exists():
            continue
        for r in _results(json.loads(p.read_text(encoding="utf-8"))):
            verdict = str(r.get("verdict") or "")
            ans = _value(r)
            flags = []
            if verdict in BAD:
                flags.append(verdict)
            cites = r.get("citations") or []
            # 只有 agent 的结果才有 citations 字段；基线本来就不产出出处，不按这条筛
            if "citations" in r and ans and ans != "资料中未提及" and not cites and verdict != "error":
                flags.append("有答案无出处")
            if r.get("parameter") == "" and "value" in r and r.get("pred_answer") == "":
                flags.append("字段全空")
            # D6 批次的记录结构不同（data 里放解析结果），单独认一下
            data = r.get("data")
            if isinstance(data, dict):
                if not str(data.get("value") or "").strip() and not str(data.get("parameter") or "").strip():
                    flags.append("字段全空")
                elif data.get("found") is False:
                    flags.append("模型判无值")
            if cites and sum(1 for n in DOC_NAMES if n in ans) >= 2 and len(cites) < 2:
                flags.append("跨文档单出处")
            if not flags:
                continue
            out.append({
                "stage": stage,
                "file": rel,
                "qid": r.get("qid") or r.get("question", "")[:12],
                "flags": flags,
                "answer": ans,
                "gold": r.get("gold_answer", ""),
                "note": r.get("verdict_note") or r.get("gate_note") or "",
                "rounds": r.get("rounds"),
                "detail": {"raw": r.get("raw", "")[:300], "citations": cites,
                           "trace": r.get("trace") if detail else None},
            })
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="筛失败候选（只筛不分类）")
    ap.add_argument("--detail", action="store_true", help="连原始输出一起打印")
    args = ap.parse_args(argv)

    rows = scan(detail=args.detail)
    print(f"共筛出 {len(rows)} 条候选，来自 {len({r['file'] for r in rows})} 个结果文件\n")
    for r in rows:
        print(f"[{r['stage']:<12}] {r['qid']:<4} {'/'.join(r['flags'])}")
        print(f"    答案：{r['answer'][:90].replace(chr(10), ' ')}")
        print(f"    标准：{str(r['gold'])[:60]}")
        if r["note"]:
            print(f"    备注：{str(r['note'])[:90]}")
        if args.detail and r["detail"]["raw"]:
            print(f"    原始：{str(r['detail']['raw'])[:160]}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
