"""D10 抽取管线 v0.2：一条命令把 20 道题跑完，输出 eval/run_v02.json 与三指标首版。

相对 v0.1（eval/run_v01.json：10 句单句抽取、无出处、无拒答闸门、无判分）改了什么：

  1. 解析：先把三份文档解析成「页 → 文本」。PDF 按页；docx 没有页的概念，按块序拼成 1 页。
     扫描件（pdfplumber 抽到 0 字符）单独识别，标记 needs_ocr，不假装读到了字。
  2. 检索：按页做关键词打分，只把 top-k 页发给模型（默认 2 页），不再整篇塞。
  3. 抽取：强制 JSON {found, value, unit, page, evidence}，evidence 必须是原文里逐字出现的片段。
  4. 闸门（拒答一等公民）：模型说没有 / 证据为空 / 证据在原文里找不到 / 页码越界
     → 一律拒答，并记录原因码。拒答不是「模型说不知道」，是「管线判它没有依据」。
  5. 页码：不采信模型自报，而是把 evidence 锚回原文，取它实际所在页作为最终 cite；
     模型自报的页码另存一列，供对照。
  6. 判分：直接复用 D8 的 baseline.judge_value / judge_page / compute_metrics。
     口径完全一致，v0.2 的数字才能和基线 A/B 放在一张表里比。

用法：
    python src/extract.py                      # 全量 20 题，写出 eval/run_v02.json
    python src/extract.py --limit 3            # 只跑前 3 题（调试，不覆盖正式结果前先看）
    python src/extract.py --parse-only         # 只解析文档，不发请求
    python src/extract.py --no-scan-fallback   # 不启用扫描件人工转录，看「没有 OCR」时的真实下限
    python src/extract.py --rejudge            # 不调接口，按当前闸门与判分规则重算

已知边界（写进 meta.limitations，报告里同样要写）：
    - 不做跨文档路由：题目自带 doc_id，真实场景得先判断该查哪份文档
    - 检索在 1~2 页文档上不起作用，全部页都进了 top-k，所以本批数字不检验检索
    - 20 题全部落在第 1 页，出处正确率无法区分「会定位」与「永远答第 1 页」
    - doc1 的上下文来自人工转录，不是 OCR
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import baseline as base  # noqa: E402  复用同一套判分口径
import call_llm  # noqa: E402

RAW_DIR = ROOT / "data" / "raw"
CTX_DIR = ROOT / "eval" / "context"
Q_PATH = ROOT / "eval" / "questions_v0.csv"
OUT_PATH = ROOT / "eval" / "run_v02.json"
SUM_PATH = ROOT / "eval" / "run_v02_summary.md"
LOG_DIR = ROOT / "logs"

VERSION = "v0.2"
TOP_K = 2
MIN_TEXT_CHARS = 50  # 少于这个字符数，判定「这页没有文字层」

# 三份文档的登记表。kind 决定用哪个解析器，note 会原样写进 JSON 的 meta
DOC_REGISTRY = [
    {
        "doc_id": "doc1_scan",
        "file": "doc1_scan.pdf",
        "kind": "pdf",
        "scan_fallback": CTX_DIR / "doc1_scan_p1.txt",
        "note": "扫描件，无文字层；缺 OCR，默认用人工转录兜底（source=human_transcript）",
    },
    {
        "doc_id": "doc2_text",
        "file": "doc2_text.pdf",
        "kind": "pdf",
        "scan_fallback": None,
        "note": "文本版 PDF（2 页）",
    },
    {
        "doc_id": "doc3_docx",
        "file": "doc3_docx.docx",
        "kind": "docx",
        "scan_fallback": None,
        "note": "docx 无分页概念，按块序拼成 1 页；页码 1 是约定，不是原文标注",
    },
]

SYSTEM = (
    "你是设备资料抽取器。你只会看到某份文档的部分页面，每页以【第 N 页】开头。"
    "任务：只依据这些页面，抽取回答问题所需的参数值，并给出原文证据。"
    "必须输出 JSON 对象，字段固定为："
    '{"found": true|false, "value": "参数值（含单位，照抄原文）", '
    '"unit": "单位", "page": 整数页码, "evidence": "原文片段"}'
    "规则："
    "1) 页面里没有这个参数，found 填 false，value 与 evidence 填空字符串，page 填 null；"
    "2) 不得使用页面以外的知识，不得推测、不得补全；"
    "3) 问题里问了几个东西就写几个：问范围要给全区间两端，问「多少、对应什么型号」要把两者都写进 value，"
    "多个值用「，」分隔；"
    "4) evidence 必须从页面里逐字照抄一句（可跨行，不要改写、不要加省略号、不要拼接两处）；"
    "5) page 填证据所在页的页码；"
    "6) 肯定/否定的问句要正面回答（问「可以吗」，value 里要出现「可以」或「不可以」）；"
    "7) 只输出 JSON，不要解释。"
)

# 拒答闸门：每一条都必须能说清「为什么拒」。统计里按 gate 计数
GATE_LABEL = {
    "ok": "通过",
    "model_says_not_found": "模型判定页面里没有",
    "empty_value": "found=true 但 value 为空",
    "empty_evidence": "没给证据",
    "evidence_too_short": "证据太短，无法核验",
    "evidence_not_found": "证据在所报页面里找不到（疑似改写/编造）",
    "page_out_of_range": "页码不在发出去的页里",
    "no_pages": "该文档解析不出可用页面（无文字层且无兜底）",
    "parse_error": "模型输出不是合法 JSON",
    "api_error": "接口调用失败",
}

REFUSAL_TEXT = "资料中未提及"


# ---------------------------------------------------------------- 解析
def parse_pdf(path: Path) -> dict[int, str]:
    import pdfplumber

    with pdfplumber.open(str(path)) as pdf:
        return {
            no: (page.extract_text() or "").strip()
            for no, page in enumerate(pdf.pages, 1)
        }


def _iter_block_items(doc):
    """按文档里的真实顺序交替产出段落和表格（docx 的段落与表格不在同一个列表里）。"""
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, doc)
        elif child.tag == qn("w:tbl"):
            yield Table(child, doc)


def parse_docx(path: Path) -> dict[int, str]:
    import docx

    d = docx.Document(str(path))
    lines: list[str] = []
    for block in _iter_block_items(d):
        if block.__class__.__name__ == "Table":
            for row in block.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    lines.append(" | ".join(cells))
        else:
            text = block.text.strip()
            if text:
                lines.append(text)
    return {1: "\n".join(lines)}


def load_transcript(path: Path) -> str:
    """人工转录文件：去掉 # 开头的说明行，正文逐行保留。"""
    if not path.exists():
        return ""
    body = [
        ln for ln in path.read_text(encoding="utf-8").splitlines()
        if not ln.startswith("#")
    ]
    return "\n".join(body).strip()


def load_corpus(scan_fallback: bool) -> tuple[dict[str, dict], list[dict]]:
    """返回 ({doc_id: {pages, source, needs_ocr}}, meta 列表)。永不抛异常到调用方。"""
    corpus: dict[str, dict] = {}
    meta: list[dict] = []

    for item in DOC_REGISTRY:
        doc_id = item["doc_id"]
        path = RAW_DIR / item["file"]
        entry = {
            "doc_id": doc_id,
            "file": item["file"],
            "kind": item["kind"],
            "exists": path.exists(),
            "pages": {},
            "source": "",
            "needs_ocr": False,
            "chars": 0,
            "note": item["note"],
        }

        if not path.exists():
            entry["source"] = "missing"
            corpus[doc_id] = entry
            meta.append(entry)
            continue

        try:
            pages = parse_pdf(path) if item["kind"] == "pdf" else parse_docx(path)
            entry["source"] = "text_layer" if item["kind"] == "pdf" else "docx_blocks"
        except Exception as exc:  # noqa: BLE001
            entry["source"] = f"parse_failed: {type(exc).__name__}"
            pages = {}

        total = sum(len(t) for t in pages.values())
        if item["kind"] == "pdf" and total < MIN_TEXT_CHARS:
            entry["needs_ocr"] = True
            fallback = item["scan_fallback"]
            if scan_fallback and fallback and fallback.exists():
                body = load_transcript(fallback)
                if len(body) >= MIN_TEXT_CHARS:
                    pages = {1: body}
                    entry["source"] = "human_transcript"
                    entry["note"] += f"；兜底来自 {fallback.relative_to(ROOT).as_posix()}"
            else:
                pages = {}  # 没有兜底就是没有内容，后面按 no_pages 拒答
                entry["source"] = "no_text_layer"

        entry["pages"] = pages
        entry["chars"] = sum(len(t) for t in pages.values())
        corpus[doc_id] = entry
        meta.append(entry)

    return corpus, meta


# ---------------------------------------------------------------- 检索
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9.\-]*|\d+(?:\.\d+)?")


def tokens(query: str) -> list[str]:
    """中文二元组 + 英文/数字词。不引入分词依赖，够用且可解释。"""
    out = [m.upper() for m in _WORD.findall(query)]
    for run in re.findall(r"[\u4e00-\u9fff]+", query):
        if len(run) == 1:
            out.append(run)
        out.extend(run[i : i + 2] for i in range(len(run) - 1))
    return [t for t in out if t]


def retrieve(query: str, pages: dict[int, str], top_k: int) -> tuple[list[int], dict]:
    """页级打分：tf × idf，只做排序，不做生成。页数 ≤2 时它就是「全都要」。"""
    if not pages:
        return [], {}

    toks = tokens(query)
    n = len(pages)
    df: dict[str, int] = {}
    for text in pages.values():
        up = text.upper()
        for t in set(toks):
            if t in up:
                df[t] = df.get(t, 0) + 1

    scores: dict[int, float] = {}
    for no, text in pages.items():
        up = text.upper()
        s = 0.0
        for t in toks:
            if t in up:
                idf = 1.0 + (n / (df.get(t, 1) + 0.5))
                s += idf
        scores[no] = round(s, 2)

    order = sorted(pages, key=lambda p: (-scores[p], p))
    return order[:top_k], scores


def build_context(pages: dict[int, str], chosen: list[int]) -> str:
    return "\n\n".join(f"【第 {no} 页】\n{pages[no]}" for no in chosen)


# ---------------------------------------------------------------- 证据核验
def norm(s: str) -> str:
    """只留字母数字汉字，用于「证据是否真的在原文里」的判断。复用 D8 的归一化口径。"""
    return base.norm(s)


def verify_evidence(evidence: str, page_text: str) -> tuple[bool, str]:
    ev = norm(evidence)
    if len(ev) < 6:
        return False, "证据去标点后不足 6 个字符，无法核验"
    if ev in norm(page_text):
        return True, "证据在原文中逐字命中"
    return False, "证据在原文中找不到（改写、拼接或编造）"


def anchor_page(evidence: str, pages: dict[int, str], chosen: list[int], reported) -> int | None:
    """把证据锚回它真正出现的页；多页都命中时优先采信模型自报的那页。"""
    ev = norm(evidence)
    if len(ev) < 6:
        return None
    hits = [no for no in chosen if ev in norm(pages.get(no, ""))]
    if not hits:
        return None
    try:
        rep = int(reported)
    except (TypeError, ValueError):
        rep = -1
    return rep if rep in hits else hits[0]


# ---------------------------------------------------------------- 单题
def extract_answer(question: str, doc_id: str, pages: dict[int, str], chosen: list[int],
                   cfg: dict, client) -> dict:
    """对已选定的页做一次严格 JSON 抽取 + 闸门，返回结构化结果。

    D10 的 extract_one 和 D11 的 agent `extract` 工具都走这一个函数 ——
    两处如果各写一份提示词，迟早会分叉，v0.2 与 v1 的数字就没法比。
    """
    out = {
        "gate": "no_pages", "note": "无可用页面", "evidence_ok": False, "page": None,
        "value": "", "unit": "", "evidence": "", "found": None, "reported": None,
        "raw": "", "latency_s": 0.0, "attempts": 0, "error": "", "context_chars": 0,
    }
    if not chosen:
        return out

    context = build_context(pages, chosen)
    out["context_chars"] = len(context)
    user = (
        f"下面是 {doc_id} 的部分页面：\n\n{context}\n\n"
        f"问题：{question}\n\n"
        "只依据以上页面抽取，页面里没有就 found=false。只输出 JSON。"
    )

    text, latency, attempts, err = base.call_once(client, cfg, SYSTEM, user)
    out.update(latency_s=round(latency, 2), attempts=attempts, raw=text[:800], error=err)

    if not text:
        out.update(gate="api_error", note=err[:200])
        return out

    try:
        obj = json.loads(call_llm.clean_json_text(text))
        if not isinstance(obj, dict):
            raise ValueError("顶层不是对象")
    except Exception as exc:  # noqa: BLE001
        out.update(gate="parse_error", note=f"{type(exc).__name__}: {exc}")
        return out

    found = bool(obj.get("found"))
    value = str(obj.get("value") or "").strip()
    evidence = str(obj.get("evidence") or "").strip()
    reported = obj.get("page")
    out.update(found=found, value=value, unit=str(obj.get("unit") or "").strip(),
               evidence=evidence, reported=reported)

    gate = apply_gates(found, value, evidence, reported, pages, chosen)
    out.update(gate=gate["gate"], note=gate["note"],
               evidence_ok=gate["evidence_ok"], page=gate["page"])
    return out


def extract_one(q: dict, corpus: dict, cfg: dict, client, top_k: int = TOP_K) -> dict:
    doc_id = q["doc_id"]
    doc = corpus.get(doc_id, {})
    pages: dict[int, str] = doc.get("pages", {})

    chosen, scores = retrieve(q["question"], pages, top_k)
    row = {
        "qid": q["qid"],
        "doc_id": doc_id,
        "parameter": q.get("parameter", ""),
        "difficulty": q.get("difficulty", ""),
        "question": q["question"],
        "gold_answer": q["gold_answer"],
        "gold_page": int(q["page"]),
        "answerable": q["answerable"],
        "pages_sent": chosen,
        "retrieve_scores": scores,
        "context_chars": 0,
        "pred_answer": "",
        "pred_unit": "",
        "pred_found": None,
        "pred_page_reported": None,
        "pred_page": None,
        "evidence": "",
        "evidence_ok": False,
        "gate": "",
        "gate_note": "",
        "verdict": "",
        "verdict_note": "",
        "page_verdict": "n/a",
        "latency_s": 0.0,
        "attempts": 0,
        "raw": "",
    }

    # 闸门 0：这份文档根本没有可用文本
    if not chosen:
        row.update(
            gate="no_pages",
            gate_note=f"{doc_id} 无可用页面（source={doc.get('source', '?')}）",
            pred_answer=REFUSAL_TEXT,
            verdict="over_refusal" if q["answerable"] == "有答案" else "correct",
            verdict_note="文档不可读，管线直接拒答",
        )
        finish_verdict(row)
        return row

    res = extract_answer(q["question"], doc_id, pages, chosen, cfg, client)
    row.update(
        context_chars=res["context_chars"], pred_answer=res["value"], pred_unit=res["unit"],
        pred_found=res["found"], pred_page_reported=res["reported"], evidence=res["evidence"],
        evidence_ok=res["evidence_ok"], gate=res["gate"], gate_note=res["note"],
        pred_page=res["page"], latency_s=res["latency_s"], attempts=res["attempts"],
        raw=res["raw"],
    )

    if res["gate"] in ("api_error", "parse_error"):
        row.update(pred_answer="", verdict="error", verdict_note=res["note"], page_verdict="error")
        return row
    if row["gate"] != "ok":
        row["pred_page"] = None
        row["pred_answer"] = REFUSAL_TEXT

    finish_verdict(row)
    return row


def apply_gates(found: bool, value: str, evidence: str, reported, pages: dict[int, str],
                chosen: list[int]) -> dict:
    """证据闸门：给定模型的四个字段，判断这条能不能采信、最终 cite 哪一页。

    纯函数，不调接口、不碰文件 —— 所以真实数据上没触发到的分支，也能用 --selftest 测到。
    返回 {gate, note, evidence_ok, page}。
    """
    def out(gate: str, note: str, ok: bool = False, page=None) -> dict:
        return {"gate": gate, "note": note, "evidence_ok": ok, "page": page}

    if not found:
        return out("model_says_not_found", "模型判定页面里没有该参数")
    if not value:
        return out("empty_value", "found=true 但 value 为空")
    if not evidence:
        return out("empty_evidence", "给了值但没给证据，无法核验")
    if len(norm(evidence)) < 6:
        return out("evidence_too_short", f"证据去标点后仅 {len(norm(evidence))} 字符，无法核验")

    # 自报页码在发送范围内 → 就在那一页核验；否则跳过直接去锚定
    rep = _as_int(reported)
    if rep in chosen:
        ok, why = verify_evidence(evidence, pages.get(rep, ""))
        if ok:
            return out("ok", why, True, anchor_page(evidence, pages, chosen, reported) or rep)

    # 自报页没命中（或没报页）：证据在别的发送页里出现过 → 纠正页码，不判编造
    anchor = anchor_page(evidence, pages, chosen, reported)
    if anchor is not None:
        return out("ok", f"证据实际在第 {anchor} 页（自报 {reported}），已按锚定页纠正", True, anchor)
    if rep not in chosen:
        return out("page_out_of_range", f"自报第 {reported} 页不在本次发送的页 {chosen} 内，且证据无处可寻")
    return out("evidence_not_found", "证据在原文中找不到（改写、拼接或编造）")


def _as_int(x) -> int | None:
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def finish_verdict(row: dict) -> None:
    """判分完全交给 D8 的函数：同一把尺子，v0.2 才能和 A/B 放一张表。"""
    if row["verdict"] == "error":
        return
    if row["gate"] != "ok":
        # 管线自己拒答：有答案的题记 over_refusal，本来就该拒答的题记 correct
        row["verdict"] = "correct" if row["answerable"] == "拒答" else "over_refusal"
        row["verdict_note"] = f"管线拒答（{row['gate']}）"
    else:
        row["verdict"], row["verdict_note"] = base.judge_value(row["gold_answer"], row["pred_answer"])
    row["page_verdict"] = (
        "n/a" if row["answerable"] == "拒答"
        else base.judge_page(row["gold_page"], row["pred_page"])
    )


# ---------------------------------------------------------------- 指标
def compute_metrics(results: list[dict], corpus_meta: list[dict]) -> dict:
    m = base.compute_metrics(results)  # 值/出处/拒答三指标，口径与 D8 一致

    answered = [r for r in results if r["gate"] == "ok"]
    m.update(
        answered=len(answered),
        refused=sum(1 for r in results if r["gate"] not in ("ok", "api_error", "parse_error")),
        page_report_acc=_pct(
            sum(1 for r in results if r["answerable"] == "有答案"
                and base.judge_page(r["gold_page"], r["pred_page_reported"]) == "correct"),
            len([r for r in results if r["answerable"] == "有答案"]),
        ),
        evidence_rate=_pct(sum(1 for r in answered if r["evidence_ok"]), len(answered)),
        gate_counts=_gate_counts(results),
        avg_context_chars=round(
            sum(r["context_chars"] for r in results) / len(results), 1) if results else 0,
        total_context_chars=sum(r["context_chars"] for r in results),
        total_latency_s=round(sum(r["latency_s"] for r in results), 1),
        by_doc=_by_doc(results),
    )
    return m


def _pct(a: int, b: int) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


def _gate_counts(results: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for r in results:
        counts[r["gate"] or "unknown"] = counts.get(r["gate"] or "unknown", 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def _by_doc(results: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for doc_id in sorted({r["doc_id"] for r in results}):
        rows = [r for r in results if r["doc_id"] == doc_id]
        ans = [r for r in rows if r["answerable"] == "有答案"]
        ref = [r for r in rows if r["answerable"] == "拒答"]
        out[doc_id] = {
            "n": len(rows),
            "value_acc": _pct(sum(1 for r in ans if r["verdict"] == "correct"), len(ans)),
            "page_acc": _pct(sum(1 for r in ans if r["page_verdict"] == "correct"), len(ans)),
            "refusal_acc": _pct(sum(1 for r in ref if r["verdict"] == "correct"), len(ref)),
            "answered": sum(1 for r in rows if r["gate"] == "ok"),
        }
    return out


# ---------------------------------------------------------------- 报告
def write_summary(data: dict, b_ref: dict) -> None:
    mt, meta = data["metrics"], data["meta"]
    lines = [
        f"# D10 抽取管线 {VERSION} · 首版三指标（自动生成）",
        "",
        f"- 日期：{meta['date']}　模型：{meta['model']}　temperature=0　题库：{meta['n_questions']} 题",
        f"- 输出：`eval/run_v02.json`　脚本：`src/extract.py`",
        "",
        "## 1. 三指标（判分口径与 D8 完全一致）",
        "",
        "| 指标 | 基线 A（裸问） | 基线 B（给全文） | **v0.2（管线）** |",
        "|---|---|---|---|",
        f"| 值准确率 | {b_ref.get('A', '-')} | {b_ref.get('B', '-')} | **{mt['value_acc']}%**"
        f"（{mt['value_correct']}/{data['meta']['n_answerable']}） |",
        f"| 出处正确率 | {b_ref.get('page_A', '-')} | {b_ref.get('page_B', '-')} | **{mt['page_acc']}%**"
        f"（{mt['page_correct']}/{data['meta']['n_answerable']}） |",
        f"| 拒答正确率 | {b_ref.get('ref_A', '-')} | {b_ref.get('ref_B', '-')} | **{mt['refusal_acc']}%**"
        f"（{mt['refusal_correct']}/{data['meta']['n_refusable']}） |",
        "",
        f"- 编造（该拒答却给值）：{mt['hallucination']} 条　"
        f"过度拒答（有依据却拒）：{mt['over_refusal']} 条　接口/解析失败：{mt['errors']} 条",
        f"- 出处正确率另有两种口径：模型**自报**页码对 {mt['page_report_acc']}%；"
        f"证据可核验率 {mt['evidence_rate']}%（分母是管线实际作答的 {mt['answered']} 题）",
        "",
        "## 2. 拒答闸门命中情况",
        "",
        "| 闸门 | 含义 | 题数 |",
        "|---|---|---|",
    ]
    for gate, cnt in mt["gate_counts"].items():
        lines.append(f"| `{gate}` | {GATE_LABEL.get(gate, '?')} | {cnt} |")

    lines += [
        "",
        "## 3. 成本",
        "",
        f"- 单题平均上下文 {mt['avg_context_chars']} 字符，20 题合计 {mt['total_context_chars']} 字符",
        f"- 基线 B 单题平均 {b_ref.get('b_chars', '-')} 字符（全文塞上下文）",
        f"- 总耗时 {mt['total_latency_s']} 秒（含重试）",
        "",
        "## 4. 分文档",
        "",
        "| 文档 | 题数 | 值准确率 | 出处 | 拒答 | 实作答 |",
        "|---|---|---|---|---|---|",
    ]
    for doc_id, d in mt["by_doc"].items():
        lines.append(
            f"| {doc_id} | {d['n']} | {d['value_acc']}% | {d['page_acc']}% | "
            f"{d['refusal_acc']}% | {d['answered']} |"
        )

    lines += ["", "## 5. 逐题结果", "",
              "| 题 | 文档 | 判定 | 标准答案 | 输出 | 页码(锚定/自报/标准) | 闸门 |",
              "|---|---|---|---|---|---|---|"]
    for r in data["results"]:
        ans = (r["pred_answer"] or "").replace("|", "/")[:26]
        gold = (r["gold_answer"] or "").replace("|", "/")[:22]
        lines.append(
            f"| {r['qid']} | {r['doc_id'].replace('_scan','').replace('_text','').replace('_docx','')} "
            f"| {r['verdict']} | {gold} | {ans} "
            f"| {r['pred_page']}/{r['pred_page_reported']}/{r['gold_page']} | `{r['gate']}` |"
        )

    lines += ["", "## 6. 这批数字不能拿来说的事", ""]
    for item in meta["limitations"]:
        lines.append(f"- {item}")
    lines.append("")

    SUM_PATH.write_text("\n".join(lines), encoding="utf-8")


def baseline_reference() -> dict:
    """把 D8 的 A/B 数字读出来放一张表，顺便算 B 组的单题上下文字符数。"""
    ref: dict = {}
    for m in ("A", "B"):
        p = ROOT / "eval" / f"baseline_{m}.json"
        if not p.exists():
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        ref[m] = f"{d['metrics']['value_acc']}%"
        ref[f"page_{m}"] = f"{d['metrics']['page_acc']}%"
        ref[f"ref_{m}"] = f"{d['metrics']['refusal_acc']}%"
    try:
        pages = base.load_doc_pages()
        with Q_PATH.open(encoding="utf-8-sig") as f:
            qs = list(csv.DictReader(f))
        chars = [len(base.build_context(q["doc_id"], pages[q["doc_id"]])) for q in qs]
        ref["b_chars"] = round(sum(chars) / len(chars), 1)
    except Exception:  # noqa: BLE001
        ref["b_chars"] = "-"
    return ref


# ---------------------------------------------------------------- 主流程
def load_questions() -> list[dict]:
    with Q_PATH.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def run(questions: list[dict], corpus: dict, cfg: dict, client, top_k: int = TOP_K) -> list[dict]:
    results = []
    for i, q in enumerate(questions, 1):
        row = extract_one(q, corpus, cfg, client, top_k)
        results.append(row)
        print(
            f"  [{i:02d}/{len(questions)}] {row['qid']} {row['verdict']:<14}"
            f" gate={row['gate']:<22} p={row['pred_page']} | {(row['pred_answer'] or '')[:30]}"
        )
        logging.info("%s %s %s %s", row["qid"], row["verdict"], row["gate"], row["pred_answer"][:60])
    return results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=f"D10 抽取管线 {VERSION}")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 题（调试用）")
    ap.add_argument("--parse-only", action="store_true", help="只解析文档并打印，不发请求")
    ap.add_argument("--no-scan-fallback", action="store_true",
                    help="不启用扫描件人工转录，看没有 OCR 时的下限")
    ap.add_argument("--rejudge", action="store_true", help="不调接口，按当前规则重算已存结果")
    ap.add_argument("--selftest", action="store_true", help="闸门自测：构造输入走一遍，不发请求")
    ap.add_argument("--out", default="", help="结果写到指定文件（用于重跑波动检查），默认 eval/run_v02.json")
    ap.add_argument("--top-k", type=int, default=TOP_K, help=f"每题最多发几页（默认 {TOP_K}）")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    out_path = Path(args.out) if args.out else OUT_PATH
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    top_k = max(1, args.top_k)

    LOG_DIR.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.FileHandler(LOG_DIR / "extract.log", encoding="utf-8"),
        logging.StreamHandler(),
    ]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
        force=True,
    )
    # SDK 每个请求都会刷一行 "HTTP Request: ..."，不挡住会淹掉逐题进度
    for handler in handlers:
        handler.addFilter(call_llm._NoisySdkFilter())
    for noisy in ("httpx", "httpcore", "openai", "pdfminer", "pdfplumber"):
        lg = logging.getLogger(noisy)
        lg.setLevel(logging.WARNING)
        lg.propagate = False

    corpus, corpus_meta = load_corpus(scan_fallback=not args.no_scan_fallback)
    print("=== 文档解析 ===")
    for d in corpus_meta:
        print(
            f"  {d['doc_id']:<11} 页数 {len(d['pages'])}  字符 {d['chars']:>4}  "
            f"source={d['source']:<18} needs_ocr={d['needs_ocr']}"
        )
    if args.parse_only:
        return 0

    questions = load_questions()
    if args.limit:
        questions = questions[: args.limit]
        if out_path == OUT_PATH:
            # 调试只跑几题，不能把正式结果覆盖成 3 题
            out_path = ROOT / "eval" / "run_v02_debug.json"
            print(f"注意：--limit 是调试模式，结果改写到 {out_path.name}，不动正式文件")

    if args.rejudge:
        data = json.loads(out_path.read_text(encoding="utf-8"))
        changed = 0
        for row in data["results"]:
            before = row["verdict"]
            row["verdict"] = ""  # finish_verdict 会重算
            rewrite_gate(row, corpus)
            finish_verdict(row)
            changed += row["verdict"] != before
        data["metrics"] = compute_metrics(data["results"], corpus_meta)
        data["meta"]["date"] = str(date.today())
        data["meta"]["rejudged"] = True
        out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"重算完成，变更 {changed} 条")
        if out_path == OUT_PATH:
            write_summary(data, baseline_reference())
            print(SUM_PATH.read_text(encoding="utf-8"))
        return 0

    cfg = call_llm.load_config()
    client = call_llm.build_client(cfg)
    print(f"\n题库 {len(questions)} 题 | 模型 {cfg['model']} | temperature=0 | top_k={top_k}\n")

    started = time.time()
    results = run(questions, corpus, cfg, client, top_k)
    metrics = compute_metrics(results, corpus_meta)

    data = {
        "meta": {
            "version": VERSION,
            "date": str(date.today()),
            "model": cfg["model"],
            "base_url": cfg["base_url"],
            "temperature": 0,
            "top_k": top_k,
            "n_questions": len(results),
            "n_answerable": len([r for r in results if r["answerable"] == "有答案"]),
            "n_refusable": len([r for r in results if r["answerable"] == "拒答"]),
            "scan_fallback": not args.no_scan_fallback,
            "docs": [
                {
                    "doc_id": d["doc_id"],
                    "pages": len(d["pages"]),
                    "chars": d["chars"],
                    "source": d["source"],
                    "needs_ocr": d["needs_ocr"],
                    "note": d["note"],
                }
                for d in corpus_meta
            ],
            "pipeline": [
                "解析：PDF 按页抽文字；docx 按块序拼接视为 1 页；扫描件识别 needs_ocr",
                "检索：页级 tf×idf 打分，只发 top-k 页",
                "抽取：强制 JSON {found,value,unit,page,evidence}",
                "闸门：model_says_not_found / empty_value / empty_evidence / evidence_too_short / "
                "evidence_not_found / page_out_of_range / no_pages → 拒答并记原因码；"
                "parse_error / api_error 单独记为失败，不计入拒答",
                "页码：不采信自报，把 evidence 锚回原文所在页",
                "判分：复用 src/baseline.py 的 judge_value / judge_page，口径与 D8 一致",
            ],
            "judge_rule": "与 D8 基线完全相同（数值集合比对 + 极性检查 + 关键词全命中）；"
                          "管线拒答按 over_refusal / correct 处理，不额外加分",
            "changes_vs_v01": [
                "v0.1 是 10 句单句抽取，无出处、无拒答判定、无指标",
                "v0.2 接入 20 题题库，每题带页码与证据，有拒答闸门与三指标",
                "v0.2 的出处来自证据锚定，v0.1 没有出处字段",
            ],
            "limitations": [
                "不做跨文档路由：题目自带 doc_id；真实场景要先判断该查哪份文档（D11）",
                "检索在本批文档上不起作用：每份 1~2 页，全部页都在 top-k 内，检索未被检验",
                f"20 题全部落在第 1 页，出处正确率无法区分「会定位」与「永远答第 1 页」",
                "doc1 的上下文是人工转录（needs_ocr=true 时 source=human_transcript），不是 OCR；"
                "关掉兜底（--no-scan-fallback）该文档 6 题会全部按 no_pages 拒答",
                "docx 无分页，页码 1 是约定；真实 docx 转 PDF 后页码需要重新对齐",
                "20 题规模，单题权重 5%，不下「显著」结论",
                "提示词是在这 20 题上调试的，存在过拟合风险；D13 应换新题复验",
                "temperature=0 不等于确定性：同一提示词重跑 3 次，值准确率 94.1% / 94.1% / 100%，"
                "唯一波动是 Q08 的极性判断；单次数字应报区间，不能只报最好那次",
            ],
        },
        "metrics": metrics,
        "results": results,
    }

    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if out_path == OUT_PATH:
        write_summary(data, baseline_reference())  # 只有正式结果才覆盖报告里的数字

    print(
        f"\n=== v0.2 结果（{time.time() - started:.0f}s）\n"
        f"  值准确率 {metrics['value_acc']}% ({metrics['value_correct']}/{data['meta']['n_answerable']})"
        f" | 出处 {metrics['page_acc']}% | 拒答 {metrics['refusal_acc']}%"
        f"\n  编造 {metrics['hallucination']} 条 | 过度拒答 {metrics['over_refusal']} 条"
        f" | 证据可核验 {metrics['evidence_rate']}% | 失败 {metrics['errors']} 条"
        f"\n  闸门命中：{metrics['gate_counts']}"
        f"\n  单题上下文 {metrics['avg_context_chars']} 字符（B 组全文 {baseline_reference().get('b_chars')}）"
    )
    print(f"\n已写出 {out_path.relative_to(ROOT).as_posix()}")
    return 0


def rewrite_gate(row: dict, corpus: dict) -> None:
    """--rejudge 用：用已存的证据与自报页码，按当前闸门规则重新走一遍（不调接口）。"""
    doc = corpus.get(row["doc_id"], {})
    pages = doc.get("pages", {})
    chosen = row.get("pages_sent") or []

    if not chosen or not pages:
        row.update(gate="no_pages", gate_note="文档不可读")
        return
    if row.get("error"):
        row.update(gate="api_error", gate_note=row["error"][:200])
        return
    if not row.get("raw"):
        row.update(gate="parse_error", gate_note="无原始输出")
        return

    found = row.get("pred_found")
    if found is None:  # 兼容没有 pred_found 的旧 JSON
        found = bool(row.get("pred_answer") or row.get("evidence"))
    gate = apply_gates(found, row.get("pred_answer") or "", row.get("evidence") or "",
                       row.get("pred_page_reported"), pages, chosen)
    row.update(gate=gate["gate"], gate_note=gate["note"],
               evidence_ok=gate["evidence_ok"], pred_page=gate["page"])
    if row["gate"] != "ok":
        row["pred_page"] = None
        row["pred_answer"] = REFUSAL_TEXT


# ---------------------------------------------------------------- 自测
def selftest() -> int:
    """闸门自测：真实数据上只触发了 model_says_not_found 一条分支，
    其余分支用构造输入逐个走一遍，证明它们不是死代码。不调接口。"""
    p1 = "工作温度 -20℃ ～ 60℃ 环境温度，非控制温度\n额定电压 220V AC V 50Hz / 60Hz"
    p2 = "上位机可通过 Modbus RTU 读取当前温度（寄存器 0x0000）与设定值（寄存器 0x0001）"
    pages = {1: p1, 2: p2}
    chosen = [1, 2]

    cases = [
        ("模型说没有", False, "", "", None, "model_says_not_found"),
        ("found=true 但值为空", True, "", "工作温度 -20℃ ～ 60℃", 1, "empty_value"),
        ("不给证据", True, "220V AC", "", 1, "empty_evidence"),
        ("证据太短", True, "220V AC", "220V", 1, "evidence_too_short"),
        ("证据是改写不是原文", True, "220V AC", "额定电压为二百二十伏交流电", 1, "evidence_not_found"),
        ("证据拼接两处", True, "220V AC", "工作温度 -20℃ ～ 60℃ 额定电压 220V AC", 1,
         "evidence_not_found"),
        ("证据真实", True, "220V AC", "额定电压 220V AC", 1, "ok"),
        ("自报页码错，证据在第 2 页", True, "Modbus RTU", "寄存器 0x0000", 1, "ok"),
        ("自报页码越界，证据在第 1 页", True, "220V AC", "额定电压 220V AC", 9, "ok"),
        ("页码越界且证据不存在", True, "220V AC", "额定功率 15W", 9, "page_out_of_range"),
    ]

    print("=== 闸门自测（不调接口） ===")
    bad = 0
    for name, found, value, ev, rep, expect in cases:
        got = apply_gates(found, value, ev, rep, pages, chosen)["gate"]
        ok = got == expect
        bad += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<26} 期望 {expect:<22} 实际 {got}")

    # 归一化：全角/半角、换行、空格不能影响证据核验
    norm_cases = [
        ("跨行证据", "工作温度 -20℃ ～ 60℃\n环境温度，非控制温度", True),
        ("半角波浪号", "工作温度 -20℃ ~ 60℃", True),
        ("全角空格", "额定电压  220V AC", True),
    ]
    print("\n=== 证据归一化 ===")
    for name, ev, expect in norm_cases:
        ok = verify_evidence(ev, p1)[0] is expect
        bad += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")

    print(f"\n{'全部通过' if bad == 0 else f'{bad} 项未通过'}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
