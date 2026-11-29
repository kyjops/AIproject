#!/usr/bin/env python
"""生成 eval/testset_v1.csv：D15 的 30 题测试集。

做两件事，不做别的：
1. 把 D9 的 20 题原样搬过来（batch=v0），只补 file_name
2. 追加 10 道更难的题（batch=v1），每题在 note 里写清考的是什么

为什么用脚本生成而不是手写 CSV：
- 原 20 题必须逐字保持，手抄会引入偏差，D8 的三个基线数字就不可比了
- 30 题的行序、列序、qid 连续性由代码保证，重跑结果一致

用法：
    python tools/build_testset_v1.py
    python src/check_testset.py          # 生成后必须校验
"""

from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "eval" / "questions_v0.csv"
OUT = ROOT / "eval" / "testset_v1.csv"

COLUMNS = [
    "qid", "doc_id", "file_name", "page", "parameter", "question",
    "gold_answer", "evidence", "answerable", "difficulty", "note",
    "batch", "derived",
]

FILE_OF = {
    "doc1_scan": "doc1_scan.pdf",
    "doc2_text": "doc2_text.pdf",
    "doc3_docx": "doc3_docx.docx",
}

# ---------------------------------------------------------------- 新增 10 题
# 设计原则：只考「文档里真的有、但现有 20 题没问到」的位置，不凭空造题。
# derived=1 表示答案需要一步换算/计算，原文里没有这个数，校验时只查证据不查数值。
NEW_ROWS = [
    {
        "qid": "Q21", "doc_id": "doc1_scan", "page": "1",
        "parameter": "储存温度",
        "question": "ABC-200 停机后存放在没有暖气的库房，冬天最低 -15℃，按文档可以吗？它的储存温度范围是多少？",
        "gold_answer": "-20℃ ～ 60℃，可以",
        "evidence": "储存温度：-20℃ ～ 60℃。",
        "answerable": "有答案", "difficulty": "难", "derived": "0",
        "note": "同页有「使用环境温度 -10~40℃」作干扰，考同族参数辨析；答 -10~40℃ 判错",
    },
    {
        "qid": "Q22", "doc_id": "doc1_scan", "page": "1",
        "parameter": "过载电流",
        "question": "ABC-200 额定输出电流 7.5A，按文档的过载能力，150% 时电流是多少？",
        "gold_answer": "11.25A",
        "evidence": "额定输出电流：7.5A（对应 3kW 机型）。过载能力：150% 额定电流持续 60 秒",
        "answerable": "有答案", "difficulty": "难", "derived": "1",
        "note": "算术题：7.5 × 150%。原文只给倍数，答 7.5A 或 150% 都算没做",
    },
    {
        "qid": "Q23", "doc_id": "doc1_scan", "page": "1",
        "parameter": "散热空间",
        "question": "ABC-200 安装时上下需要留出多少散热空间？",
        "gold_answer": "不小于 100mm",
        "evidence": "上下留出不小于 100mm 的散热空间",
        "answerable": "有答案", "difficulty": "中", "derived": "0",
        "note": "答案在第 3 节安装要求正文，不在参数列表；只读参数表会漏",
    },
    {
        "qid": "Q24", "doc_id": "doc1_scan", "page": "1",
        "parameter": "保修期",
        "question": "ABC-200 的保修期是多久？",
        "gold_answer": "资料中未提及",
        "evidence": "",
        "answerable": "拒答", "difficulty": "陷阱", "derived": "0",
        "note": "商务信息不在技术文档内；文档有「风机寿命约 40000 小时」，易被误当保修期",
    },
    {
        "qid": "Q25", "doc_id": "doc2_text", "page": "2",
        "parameter": "寄存器换算",
        "question": "上位机从 XYZ-1000 的温度寄存器读到原始整数 253，对应多少摄氏度？",
        "gold_answer": "25.3℃",
        "evidence": "寄存器数据为有符号 16 位整数，单位 0.1℃",
        "answerable": "有答案", "difficulty": "难", "derived": "1",
        "note": "唯一落在第 2 页的题：253 × 0.1。答 253℃ 或 2.53℃ 判错",
    },
    {
        "qid": "Q26", "doc_id": "doc2_text", "page": "1",
        "parameter": "绝缘电阻",
        "question": "XYZ-1000 的绝缘电阻指标是在什么测试电压下测得的？",
        "gold_answer": "500V DC",
        "evidence": "绝缘电阻 ≥100MΩ MΩ 500V DC",
        "answerable": "有答案", "difficulty": "中", "derived": "0",
        "note": "答案只在表格备注列；正文没有任何一句提到绝缘电阻的测试条件",
    },
    {
        "qid": "Q27", "doc_id": "doc2_text", "page": "1",
        "parameter": "存储温度",
        "question": "XYZ-1000 的存储温度范围是在什么条件下给出的？",
        "gold_answer": "不含电池",
        "evidence": "存储温度 -40℃ ～ 85℃ ℃ 不含电池",
        "answerable": "有答案", "difficulty": "中", "derived": "0",
        "note": "考同一参数的限定条件：正文只给区间，条件只在表格备注列",
    },
    {
        "qid": "Q28", "doc_id": "doc3_docx", "page": "1",
        "parameter": "湿度精度",
        "question": "DEF-30 的湿度精度 ±2%RH 在什么湿度范围内有效？",
        "gold_answer": "20% ～ 80%RH",
        "evidence": "湿度精度 ±2%RH %RH 20% ～ 80%RH",
        "answerable": "有答案", "difficulty": "难", "derived": "0",
        "note": "备注列；同表「湿度量程 0~100%RH」是干扰项，答量程判错",
    },
    {
        "qid": "Q29", "doc_id": "doc3_docx", "page": "1",
        "parameter": "探头防水",
        "question": "DEF-30 的探头可以直接浸水清洗吗？",
        "gold_answer": "不可以",
        "evidence": "探头不得浸水",
        "answerable": "有答案", "difficulty": "中", "derived": "1",
        "note": "是非问；原文写「探头不得浸水」，无「不可以」字样，结论需一步语义转写",
    },
    {
        "qid": "Q30", "doc_id": "doc3_docx", "page": "1",
        "parameter": "响应时间",
        "question": "DEF-30 的响应时间是多少？这个时间是在什么条件下测得的？",
        "gold_answer": "≤8s，温度阶跃 63%",
        "evidence": "响应时间 ≤8s s 温度阶跃 63%",
        "answerable": "有答案", "difficulty": "难", "derived": "0",
        "note": "双问：数值 + 测试条件，缺一为部分对；条件只在备注列",
    },
]


def main() -> int:
    with SRC.open(encoding="utf-8-sig", newline="") as f:
        old = list(csv.DictReader(f))
    if len(old) != 20:
        print(f"[FAIL] 原题库应为 20 题，实际 {len(old)} 题")
        return 1

    rows = []
    for r in old:
        rows.append({
            "qid": r["qid"], "doc_id": r["doc_id"],
            "file_name": FILE_OF[r["doc_id"]], "page": r["page"],
            "parameter": r["parameter"], "question": r["question"],
            "gold_answer": r["gold_answer"], "evidence": r["evidence"],
            "answerable": r["answerable"], "difficulty": r["difficulty"],
            "note": r["note"], "batch": "v0", "derived": "0",
        })

    for i, r in enumerate(NEW_ROWS):
        qid = f"Q{21 + i:02d}"
        if r["qid"] != qid:
            print(f"[FAIL] 新题 qid 应为 {qid}，写成了 {r['qid']}")
            return 1
        rows.append({
            "qid": r["qid"], "doc_id": r["doc_id"],
            "file_name": FILE_OF[r["doc_id"]], "page": r["page"],
            "parameter": r["parameter"], "question": r["question"],
            "gold_answer": r["gold_answer"], "evidence": r["evidence"],
            "answerable": r["answerable"], "difficulty": r["difficulty"],
            "note": r["note"], "batch": "v1", "derived": r["derived"],
        })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)

    n_ans = sum(1 for r in rows if r["answerable"] == "有答案")
    n_ref = len(rows) - n_ans
    print(f"已写出 {OUT.relative_to(ROOT).as_posix()}")
    print(f"  总 {len(rows)} 题 | 有答案 {n_ans} | 拒答 {n_ref} | 新题 {len(NEW_ROWS)}")
    for doc in FILE_OF:
        n = sum(1 for r in rows if r["doc_id"] == doc)
        print(f"  {doc:<10} {n} 题")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
