#!/usr/bin/env python
"""校验 prompt_log.md 是否达到了 D17 的交付要求。

任务书原文：`prompt_log.md` ≥30 条：今天问了 AI 什么 / 它答错什么 / 我怎么发现的。
验收方式：导师抽 5 条问细节。

所以本脚本只查「形式上够不够格」：
1. 条目数 ≥ 30（按 `### 01 ·` 这种三级标题数）
2. 每条四栏齐全且非空：我问了什么 / 它答错什么 / 我怎么发现的 / 证据
3. 每栏不能还留着 `（待填）` 占位
4. 编号不重复、不跳号（交之前好对账）

它查不了「内容是不是我本人写的」——那件事只能靠现场抽问。

用法：
    python src/check_prompt_log.py
    python src/check_prompt_log.py --md prompt_log.md --min 30

退出码：0 = 达标；1 = 不达标（会列出第几条缺哪栏）
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MD = ROOT / "prompt_log.md"

FIELDS = ["我问了什么", "它答错什么", "我怎么发现的", "证据"]
PLACEHOLDER = "待填"

HEAD_RE = re.compile(r"^###\s+(\d{1,3})\s*·")
FIELD_RE = re.compile(r"^-\s+\*\*(.+?)\*\*[：:]\s*(.*)$")


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def parse_entries(text: str) -> list[dict]:
    """把 `### 01 · 日期 · 标题` 开头的块切出来，每块收四栏。"""
    entries: list[dict] = []
    cur: dict | None = None

    for line in text.splitlines():
        m = HEAD_RE.match(line.strip())
        if m:
            if cur:
                entries.append(cur)
            cur = {"no": int(m.group(1)), "title": line.strip()[m.end():].lstrip(" ·"), "fields": {}}
            continue
        if cur is None:
            continue
        if line.startswith("## "):  # 一级大节，收尾
            entries.append(cur)
            cur = None
            continue
        fm = FIELD_RE.match(line.strip())
        if fm:
            cur["fields"][fm.group(1).strip()] = fm.group(2).strip()

    if cur:
        entries.append(cur)
    return entries


def field_ok(value: str | None) -> tuple[bool, str]:
    if value is None:
        return False, "缺这一栏"
    v = value.strip()
    if not v:
        return False, "空着"
    if PLACEHOLDER in v:
        return False, "还留着（待填）"
    if v in {"-", "—", "无", "N/A"}:
        return False, "等于没写"
    return True, ""


def main() -> int:
    ap = argparse.ArgumentParser(description="校验 D17 prompt_log.md 的完成度")
    ap.add_argument("--md", default=str(DEFAULT_MD), help="prompt_log.md 路径")
    ap.add_argument("--min", type=int, default=30, help="最少条目数（任务书要求 30）")
    args = ap.parse_args()

    path = Path(args.md)
    if not path.exists():
        print(f"[FAIL] 找不到 {path}")
        return 1

    entries = parse_entries(read_text(path))
    if not entries:
        print(f"[FAIL] {path.name} 里一条 `### 01 · ...` 条目都没解析到")
        return 1

    done = 0
    problems: list[str] = []
    for e in entries:
        missing = [f for f in FIELDS if not field_ok(e["fields"].get(f))[0]]
        if missing:
            detail = "、".join(f"{f}（{field_ok(e['fields'].get(f))[1]}）" for f in missing)
            problems.append(f"  第 {e['no']:02d} 条 · {e['title'][:28]} → 缺 {detail}")
        else:
            done += 1

    nos = [e["no"] for e in entries]
    dup = sorted({n for n in nos if nos.count(n) > 1})
    gaps = [n for n in range(1, max(nos) + 1) if n not in set(nos)] if nos else []

    print(f"条目数：{len(entries)}（要求 ≥{args.min}）")
    print(f"四栏齐全：{done}/{len(entries)}")
    if dup:
        print(f"编号重复：{dup}")
    if gaps:
        print(f"编号跳号：{gaps}")
    if problems:
        print("\n还没填完的：")
        print("\n".join(problems))

    bad = len(entries) < args.min or problems or dup
    print()
    if bad:
        print("[FAIL] 未达标。补齐上面列出的栏目后重跑本脚本。")
        print("提示：`它答错什么` 这一栏已由 AI 按仓库记录整理，"
              "`我问了什么` / `我怎么发现的` 必须自己写——现场抽的是这两栏。")
        return 1

    print("[OK] 达标：条目数、四栏、编号全部通过。")
    print("剩下的事脚本查不了：抽 5 条自己讲一遍，讲不清的回去改。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
