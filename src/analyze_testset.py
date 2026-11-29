#!/usr/bin/env python
"""D15 的 30 题结果分析：把「100%」拆开看。

回答三个问题：
1. 新加的 10 题到底难在哪 —— 按「无文档的基线 A 能否答对」分成可蒙题 / 依赖文档题
2. Agent 的 100% 是不是靠常识蒙的 —— 在依赖文档题上的正确率才是检索能力的证据
3. 出处机制这次有没有被真正考验 —— 第 2 页的题出现了，自报页与锚定页是否一致

只读结果文件，不调接口、不改结果。

用法：
    python src/analyze_testset.py
    python src/analyze_testset.py --md eval/report_30q_stats.md
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTSET = ROOT / "eval" / "testset_v1.csv"
BASE_A = ROOT / "eval" / "baseline_A_30.json"
BASE_B = ROOT / "eval" / "baseline_B_30.json"
AGENT = ROOT / "eval" / "run_v1_30q.json"


def load_json(path: Path) -> dict:
    if not path.exists():
        print(f"[FAIL] 缺少结果文件：{path}")
        raise SystemExit(1)
    return json.loads(path.read_text(encoding="utf-8"))


def pct(a: int, b: int) -> str:
    return f"{100.0 * a / b:.1f}%" if b else "—"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="D15 30 题分层分析")
    ap.add_argument("--md", default="", help="把结果另存为 markdown 文件")
    args = ap.parse_args(argv)

    with TESTSET.open(encoding="utf-8-sig") as f:
        qrows = {r["qid"]: r for r in csv.DictReader(f)}
    a = {r["qid"]: r for r in load_json(BASE_A)["results"]}
    b = {r["qid"]: r for r in load_json(BASE_B)["results"]}
    g = {r["qid"]: r for r in load_json(AGENT)["results"]}

    qids = list(qrows)
    assert set(qids) == set(a) == set(b) == set(g), "四个文件的题目集合不一致"

    out: list[str] = []
    out.append("# 30 题分层分析（自动生成）")
    out.append("")
    out.append("「可蒙题」= 不给文档的基线 A 也答对；「依赖文档题」= 基线 A 答错。")
    out.append("")

    # ---- 1. 按批次
    out.append("## 1. 按批次（老 20 题 / 新 10 题）")
    out.append("")
    out.append("| 批次 | 题数 | 有答案 | 基线A 值 | 基线B 值 | Agent 值 | Agent 平均轮数 |")
    out.append("|---|---|---|---|---|---|---|")
    for batch, label in (("v0", "老 20 题"), ("v1", "新 10 题")):
        sub = [q for q in qids if qrows[q]["batch"] == batch]
        ans = [q for q in sub if qrows[q]["answerable"] == "有答案"]

        def acc(store: dict) -> str:
            return pct(sum(1 for q in ans if store[q]["verdict"] == "correct"), len(ans))

        rounds = statistics.mean([g[q]["rounds"] for q in sub])
        out.append(f"| {label} | {len(sub)} | {len(ans)} | {acc(a)} | {acc(b)} | {acc(g)} | {rounds:.2f} |")
    out.append("")

    # ---- 2. 按「是否可蒙」
    out.append("## 2. 按「能不能靠常识蒙对」分层")
    out.append("")
    out.append("划分依据是基线 A（只给问题、不给文档）的判定：")
    out.append("")
    out.append("| 层 | 题数 | 有答案 | 基线A | 基线B | Agent | 说明 |")
    out.append("|---|---|---|---|---|---|---|")
    layers = {
        "可蒙题": [q for q in qids if a[q]["verdict"] == "correct" and qrows[q]["answerable"] == "有答案"],
        "依赖文档题": [q for q in qids if a[q]["verdict"] != "correct" and qrows[q]["answerable"] == "有答案"],
    }
    for label, sub in layers.items():
        note = "不看文档也能答对，Agent 答对不构成证据" if label == "可蒙题" else "必须打开文档才能答对，这才是检索能力的证据"
        out.append(
            f"| {label} | {len(sub)} | {len(sub)} | "
            f"{pct(sum(1 for q in sub if a[q]['verdict'] == 'correct'), len(sub))} | "
            f"{pct(sum(1 for q in sub if b[q]['verdict'] == 'correct'), len(sub))} | "
            f"{pct(sum(1 for q in sub if g[q]['verdict'] == 'correct'), len(sub))} | {note} |"
        )
    refusals = [q for q in qids if qrows[q]["answerable"] == "拒答"]
    out.append(
        f"| 拒答题 | {len(refusals)} | 0 | "
        f"{pct(sum(1 for q in refusals if a[q]['verdict'] == 'correct'), len(refusals))} | "
        f"{pct(sum(1 for q in refusals if b[q]['verdict'] == 'correct'), len(refusals))} | "
        f"{pct(sum(1 for q in refusals if g[q]['verdict'] == 'correct'), len(refusals))} | 三套系统都要判断「文档里没有」 |"
    )
    out.append("")

    # ---- 3. 新题逐题：三套系统各自怎么答
    out.append("## 3. 新 10 题逐题对照")
    out.append("")
    out.append("| qid | 难点 | 基线A | 基线B | Agent | Agent 轮数 |")
    out.append("|---|---|---|---|---|---|")
    for q in qids:
        if qrows[q]["batch"] != "v1":
            continue
        out.append(
            f"| {q} | {qrows[q]['note'][:26]} | {a[q]['verdict']} | {b[q]['verdict']} | "
            f"{g[q]['verdict']} | {g[q]['rounds']} |"
        )
    out.append("")

    # ---- 4. 出处机制
    out.append("## 4. 出处机制有没有被考验")
    out.append("")
    second = [q for q in qids if str(qrows[q]["page"]) not in ("1", "")]
    out.append(f"- 答案不在第 1 页的题：**{len(second)} 道**（{', '.join(second) if second else '无'}）")
    mism = [(q, g[q].get("page_claimed"), (g[q].get("citations") or [{}])[0].get("page"))
            for q in qids if g[q].get("citations") and g[q].get("page_claimed") != g[q]["citations"][0].get("page")]
    out.append(f"- Agent 自报页与锚定页不一致：**{len(mism)} 道**"
               + (f"（{mism}）" if mism else "（锚定从未纠正过，说明模型这次没报错页）"))
    page_ok = sum(1 for q in qids if qrows[q]["answerable"] == "有答案" and g[q]["page_verdict"] == "correct")
    page_n = sum(1 for q in qids if qrows[q]["answerable"] == "有答案")
    out.append(f"- Agent 出处正确：{page_ok}/{page_n}（{pct(page_ok, page_n)}）")
    out.append("")

    # ---- 5. 成本
    out.append("## 5. 成本")
    out.append("")
    lat = sum(r["latency_s"] for r in g.values())
    out.append(f"- Agent 30 题总耗时（模型调用累计）：{lat:.0f}s，单题 {lat / len(qids):.2f}s")
    out.append(f"- Agent 单题累计输入：{statistics.mean([r['context_chars'] for r in g.values()]):.0f} 字符")
    out.append(f"- 基线 B 30 题耗时：{sum(r['latency_s'] for r in b.values()):.0f}s")
    out.append("")

    text = "\n".join(out)
    print(text)
    if args.md:
        Path(args.md).write_text(text, encoding="utf-8")
        print(f"\n已写出 {args.md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
