"""D11 三条自动检查：JSON 合法 / 字段齐 / 页码在范围内。

任务书要求 `check.py` 做三条检查，这里就只做三条，不夹带别的：

  1. JSON 合法   —— 结果文件能被解析；每轮成功决策的原始输出也能解析成 JSON 对象
  2. 字段齐     —— question / answer / citations 三个字段都在；有答案的必须给出处；
                   出处的每一项要有 doc_id、file、page
  3. 页码在范围内 —— citations 的 page 必须是整数，且 1 ≤ page ≤ 该文档真实页数；
                   doc_id 必须在文档表里

为什么不查「证据对不对」：证据核验在 Agent 运行时已经做过（`extract.apply_gates`），
锚不上就不收口。检查脚本只查**产出文件本身**的结构问题，不重复跑一遍业务逻辑。

用法：
    python src/check.py                            # 默认检查 eval/run_v1.json
    python src/check.py eval/run_agent_5q.json     # 检查现场演示的 5 题
    python src/check.py eval/run_v1.json eval/run_agent_5q.json
    python src/check.py --list                     # 列出 eval/ 下可检查的文件

退出码 0 = 三条全过；1 = 有不合格项（可用于 CI / 门检）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import call_llm  # noqa: E402
import extract  # noqa: E402

REQUIRED_FIELDS = ("question", "answer", "citations")
CITE_FIELDS = ("doc_id", "file", "page")


def check_json(raw: str) -> tuple[bool, str]:
    """检查 1：输出文件是不是合法 JSON，以及每条 trace 的成功决策能不能解析。"""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return False, [f"文件不是合法 JSON：{exc}"]

    problems: list[str] = []
    if not isinstance(data, dict) or "results" not in data:
        return False, ["顶层缺少 results"]

    results = data["results"]
    if not results:
        problems.append("results 为空")

    for r in results:
        qid = r.get("qid", "?")
        if not isinstance(r.get("trace", []), list):
            problems.append(f"{qid}: trace 不是数组")
            continue
        for step in r["trace"]:
            if not step.get("ok_decision"):
                continue  # 被驳回的那几轮本来就是坏输出，不算不合格
            text = step.get("raw") or ""
            try:
                obj = json.loads(call_llm.clean_json_text(text))
            except Exception:  # noqa: BLE001
                problems.append(f"{qid} r{step.get('round')}: 决策原文无法解析")
                continue
            if not isinstance(obj, dict):
                problems.append(f"{qid} r{step.get('round')}: 决策原文顶层不是对象")
    return not problems, problems


def check_fields(data: dict) -> tuple[bool, list[str]]:
    """检查 2：三字段是否齐全、有答案的是否带了出处。"""
    problems: list[str] = []
    for r in data.get("results", []):
        qid = r.get("qid", "?")
        missing = [f for f in REQUIRED_FIELDS if f not in r]
        if missing:
            problems.append(f"{qid}: 缺字段 {missing}")
            continue
        if not str(r.get("answer") or "").strip():
            problems.append(f"{qid}: answer 为空")
        cites = r.get("citations")
        if not isinstance(cites, list):
            problems.append(f"{qid}: citations 不是数组")
            continue
        if r.get("refused") is not True and not cites:
            problems.append(f"{qid}: 非拒答却没给出处")
        for i, c in enumerate(cites):
            if not isinstance(c, dict):
                problems.append(f"{qid}: 第 {i + 1} 条出处不是对象")
                continue
            lack = [f for f in CITE_FIELDS if c.get(f) in (None, "")]
            if lack:
                problems.append(f"{qid}: 第 {i + 1} 条出处缺 {lack}")
    return not problems, problems


def check_pages(data: dict, page_counts: dict[str, int]) -> tuple[bool, list[str]]:
    """检查 3：页码是不是整数、在 1..真实页数内、doc_id 是否存在于文档表。"""
    problems: list[str] = []
    for r in data.get("results", []):
        qid = r.get("qid", "?")
        for i, c in enumerate(r.get("citations") or []):
            if not isinstance(c, dict):
                continue
            doc_id = c.get("doc_id")
            if doc_id not in page_counts:
                problems.append(f"{qid}: 出处 doc_id {doc_id!r} 不在文档表里")
                continue
            page = c.get("page")
            if not isinstance(page, int) or isinstance(page, bool):
                problems.append(f"{qid}: 页码 {page!r} 不是整数")
                continue
            total = page_counts[doc_id]
            if not 1 <= page <= total:
                problems.append(f"{qid}: 第 {page} 页超出 {doc_id} 的范围 1~{total}")
    return not problems, problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="D11 三条自动检查")
    ap.add_argument("files", nargs="*", help="要检查的结果文件，默认 eval/run_v1.json")
    ap.add_argument("--list", action="store_true", help="列出 eval/ 下像 agent 结果的文件")
    args = ap.parse_args(argv)

    eval_dir = ROOT / "eval"
    if args.list:
        for p in sorted(eval_dir.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            rows = d.get("results") or []
            if rows and "citations" in rows[0]:
                print(f"  {p.relative_to(ROOT).as_posix():<34} {len(rows)} 题")
        return 0

    targets = [Path(f) for f in args.files] or [eval_dir / "run_v1.json"]
    corpus, _ = extract.load_corpus(scan_fallback=True)
    page_counts = {doc_id: len(doc.get("pages") or {}) for doc_id, doc in corpus.items()}

    print(f"文档表：{ {k: v for k, v in page_counts.items()} }\n")
    all_ok = True
    for path in targets:
        if not path.is_absolute():
            path = ROOT / path
        if not path.exists():
            print(f"[跳过] {path} 不存在")
            all_ok = False
            continue

        raw = path.read_text(encoding="utf-8")
        ok1, p1 = check_json(raw)
        data = json.loads(raw) if ok1 else {}
        ok2, p2 = check_fields(data) if data else (False, ["文件不可解析，跳过"])
        ok3, p3 = check_pages(data, page_counts) if data else (False, ["文件不可解析，跳过"])

        rows = data.get("results", [])
        print(f"=== {path.relative_to(ROOT).as_posix()}   {len(rows)} 题 ===")
        for name, ok, problems in (
            ("1 JSON 合法", ok1, p1),
            ("2 字段齐", ok2, p2),
            ("3 页码在范围内", ok3, p3),
        ):
            print(f"  [{'PASS' if ok else 'FAIL'}] {name}"
                  + ("" if ok else f"（{len(problems)} 处问题）"))
            for msg in problems[:8]:
                print(f"         - {msg}")
            if len(problems) > 8:
                print(f"         - ……另有 {len(problems) - 8} 处")
        all_ok = all_ok and ok1 and ok2 and ok3
        print()

    print("结论：" + ("三条全过" if all_ok else "有不合格项"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
