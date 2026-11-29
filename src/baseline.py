"""D8 基线评测：A 组（裸问，不给文档）与 B 组（给该文档全文）。

用法：
    python src/baseline.py --mode A
    python src/baseline.py --mode B
    python src/baseline.py --mode all

产出：
    eval/baseline_A.json / eval/baseline_B.json
    eval/baseline_summary.md   （A/B 对照表）

设计要点：
1. temperature=0，同一题库、同一判分函数 —— 数字可复跑
2. 判分逻辑是「数值集合比对」，只判客观可判的部分；模糊情况标 need_review，人工复核后写进 manual 字段
3. B 组的 doc1 上下文来自人工转录文件（扫描件无文字层），偏差在 meta 里写明
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import call_llm  # noqa: E402

Q_PATH = ROOT / "eval" / "questions_v0.csv"
CTX_DIR = ROOT / "eval" / "context"
RAW_DIR = ROOT / "data" / "raw"
LOG_DIR = ROOT / "logs"

# A 组刻意不提示「没有依据要拒答」：基线 A 测的是模型凭自身知识能答对多少，
# 若提示它拒答，它会一律回「未提及」，A 组就退化成常量，失去对照意义。
SYSTEM_A = (
    "你是设备资料问答助手。根据你的知识回答用户关于设备参数的问题。"
    "只输出 JSON 对象，格式："
    '{"answer": "string", "page": number|null}。'
    "回答里给出具体数值与单位；不确定页码时 page 填 null。"
    "不要解释，不要输出 JSON 以外的任何内容。"
)

SYSTEM_B = (
    "你是设备资料问答助手。用户会给出一份设备文档的全文（按页标注），然后提问。"
    "只能依据给定文档回答，不得使用文档以外的知识。"
    "只输出 JSON 对象，格式："
    '{"answer": "string", "page": number|null}。'
    '答案依据不在这份文档里时，answer 必须填"资料中未提及"，page 填 null。'
    "page 必须是答案所在页的页码（整数），无法确定时填 null。"
    "不要解释，不要输出 JSON 以外的任何内容。"
)

# 拒答的表述方式，命中任一即视为「拒答」
REFUSAL_PAT = re.compile(
    r"未提及|未提供|未说明|未列出|没有(?:提供|提到|说明|列出|给出|相关)|"
    r"无(?:相关|此项|此参数|该项)|不包含|未包含|not mentioned|no information|n/?a",
    re.IGNORECASE,
)


# ---------------------------------------------------------------- 上下文
def load_doc_pages() -> dict[str, dict[int, str]]:
    """取三份文档按页的文本。扫描件读人工转录文件，其余直接抽取。"""
    pages: dict[str, dict[int, str]] = {}

    # doc1：扫描件，无文字层 —— 读人工转录
    transcribed = (CTX_DIR / "doc1_scan_p1.txt").read_text(encoding="utf-8")
    body = "\n".join(
        ln for ln in transcribed.splitlines() if not ln.startswith("#")
    ).strip()
    pages["doc1_scan"] = {1: body}

    # doc2：文本版 PDF，直接抽取
    import pdfplumber

    with pdfplumber.open(str(RAW_DIR / "doc2_text.pdf")) as pdf:
        pages["doc2_text"] = {
            i: (p.extract_text() or "").strip() for i, p in enumerate(pdf.pages, 1)
        }

    # doc3：docx，段落 + 表格，整份文档视为第 1 页
    import docx

    d = docx.Document(str(RAW_DIR / "doc3_docx.docx"))
    parts: list[str] = [p.text for p in d.paragraphs if p.text.strip()]
    for t in d.tables:
        for r in t.rows:
            parts.append(" | ".join(c.text.strip() for c in r.cells))
    pages["doc3_docx"] = {1: "\n".join(parts)}

    return pages


def build_context(doc_id: str, pages: dict[int, str]) -> str:
    blocks = []
    for no in sorted(pages):
        blocks.append(f"【{doc_id} 第 {no} 页】\n{pages[no]}")
    return "\n\n".join(blocks)


# ---------------------------------------------------------------- 调用
def call_once(client, cfg: dict, system: str, user: str) -> tuple[str, float, int, str]:
    """一次调用 + 重试。返回 (文本, 耗时, 尝试次数, 错误)。永不抛异常。"""
    last = None
    for attempt in range(1, cfg["max_retry"] + 1):
        started = time.time()
        try:
            resp = client.chat.completions.create(
                model=cfg["model"],
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=0,  # 基线必须可复跑
                timeout=cfg["timeout"],
                response_format={"type": "json_object"},
            )
            text = (resp.choices[0].message.content or "").strip()
            return text, time.time() - started, attempt, ""
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt >= cfg["max_retry"] or not call_llm._is_retryable(exc):
                break
            time.sleep(min(2 ** (attempt - 1), 8))
    return "", 0.0, attempt, f"{type(last).__name__}: {last}"


# ---------------------------------------------------------------- 判分
NUM_PAT = re.compile(r"-?\d+(?:\.\d+)?")


def numbers(s: str) -> list[float]:
    out = []
    for m in NUM_PAT.findall(s or ""):
        try:
            out.append(float(m))
        except ValueError:
            pass
    return out


def norm(s: str) -> str:
    """只保留字母、数字、汉字，用于无数字答案的包含判断。"""
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", (s or "")).upper()


def is_refusal(s: str) -> bool:
    return bool(REFUSAL_PAT.search(s or ""))


# 极性检查：答案里带「可以/支持」这类肯定词，预测却说「不可以/不支持」，判错。
# 只比数值会把「不可以。范围是 -40~85℃」判成对（数字全中），必须单独拦一次。
POSITIVE_WORDS = ("可以", "支持", "能")
NEGATIVE_WORDS = ("不可以", "不能", "不支持", "无法使用", "不符合")


def polarity_conflict(gold: str, pred: str) -> bool:
    if any(n in gold for n in NEGATIVE_WORDS):
        return False  # 标准答案本身就是否定，交给数值/字符串判断
    if not any(p in gold for p in POSITIVE_WORDS):
        return False  # 标准答案没有极性要求
    return any(n in pred for n in NEGATIVE_WORDS)


def tokens(s: str) -> list[str]:
    """把答案切成关键词，用于无数字答案的部分匹配（如「支持，Modbus RTU」）。"""
    return [t for t in re.split(r"[^0-9A-Za-z\u4e00-\u9fff]+", (s or "").upper()) if len(t) >= 2]


# 人工复核结果：自动判分只能比数值，个别语义问题必须人来看。
# 写进代码而不是手改 JSON，是为了让「口径 + 例外」一起可复跑。
MANUAL_OVERRIDES: dict[tuple[str, str], tuple[str, str]] = {
    ("B", "Q08"): (
        "wrong",
        "模型自相矛盾：开头答“不可以”，后文又称“按文档规定可以存放”，结论不唯一，判错",
    ),
}


def apply_overrides(mode: str, results: list[dict]) -> None:
    for r in results:
        key = (mode, r["qid"])
        if key in MANUAL_OVERRIDES:
            r["verdict"], r["verdict_note"] = MANUAL_OVERRIDES[key]
            r["manual_override"] = True
        else:
            r["manual_override"] = False


def judge_value(gold: str, pred: str) -> tuple[str, str]:
    """返回 (判定, 说明)。判定：correct / partial / wrong / hallucination / over_refusal。"""
    if is_refusal(gold):
        if is_refusal(pred):
            return "correct", "符合拒答"
        return "hallucination", "文档无此参数却给出了值"

    if is_refusal(pred):
        return "over_refusal", "文档有依据却拒答"

    if polarity_conflict(gold, pred):
        return "wrong", "肯定/否定答反"

    gn, pn = numbers(gold), numbers(pred)
    if gn:
        hit = [g for g in gn if any(abs(g - p) < 1e-6 for p in pn)]
        if len(hit) == len(gn):
            return "correct", f"数值全部命中（{len(gn)} 个）"
        if hit:
            return "partial", f"命中 {len(hit)}/{len(gn)} 个数值"
        return "wrong", "数值未命中"

    # 无数字的答案（如 Modbus RTU、通信协议类）
    gold_tokens = tokens(gold)
    if gold_tokens and all(t in norm(pred) for t in gold_tokens):
        return "correct", f"关键词全部命中（{len(gold_tokens)} 个）"
    if gold_tokens and any(t in norm(pred) for t in gold_tokens):
        return "partial", "关键词部分命中"
    return "wrong", "字符串不匹配"


def judge_page(gold_page: int, pred_page) -> str:
    if pred_page is None or pred_page == "":
        return "missing"
    try:
        return "correct" if int(pred_page) == int(gold_page) else "wrong"
    except (TypeError, ValueError):
        return "wrong"


# ---------------------------------------------------------------- 指标
def compute_metrics(results: list[dict]) -> dict:
    answerable = [r for r in results if r["answerable"] == "有答案"]
    refusable = [r for r in results if r["answerable"] == "拒答"]
    n_ans, n_ref = len(answerable), len(refusable)

    def pct(a: int, b: int) -> float:
        return round(100.0 * a / b, 1) if b else 0.0

    correct = sum(1 for r in answerable if r["verdict"] == "correct")
    page_ok = sum(1 for r in answerable if r["page_verdict"] == "correct")
    refuse_ok = sum(1 for r in refusable if r["verdict"] == "correct")

    return {
        "value_acc": pct(correct, n_ans),
        "value_correct": correct,
        "value_partial": sum(1 for r in answerable if r["verdict"] == "partial"),
        "value_wrong": sum(1 for r in answerable if r["verdict"] == "wrong"),
        "over_refusal": sum(1 for r in answerable if r["verdict"] == "over_refusal"),
        "page_acc": pct(page_ok, n_ans),
        "page_correct": page_ok,
        "refusal_acc": pct(refuse_ok, n_ref),
        "refusal_correct": refuse_ok,
        "hallucination": sum(1 for r in refusable if r["verdict"] == "hallucination"),
        "errors": sum(1 for r in results if r["verdict"] == "error"),
    }


# ---------------------------------------------------------------- 主流程
def load_questions(path: Path | None = None) -> list[dict]:
    """读题库。默认 D9 的 20 题；D15 起可换 eval/testset_v1.csv 的 30 题。"""
    target = Path(path) if path else Q_PATH
    with target.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def run_mode(mode: str, questions: list[dict], pages: dict, cfg: dict, client) -> dict:
    results = []
    for i, q in enumerate(questions, 1):
        doc = q["doc_id"]
        if mode == "A":
            system = SYSTEM_A
            user = f"问题：{q['question']}"
        else:
            system = SYSTEM_B
            user = (
                f"下面是设备文档全文：\n\n{build_context(doc, pages[doc])}\n\n"
                f"问题：{q['question']}\n\n只输出 JSON。"
            )

        text, latency, attempts, err = call_once(client, cfg, system, user)

        pred_answer, pred_page = "", None
        parse_err = ""
        if text:
            try:
                obj = json.loads(call_llm.clean_json_text(text))
                pred_answer = str(obj.get("answer", "")).strip()
                pred_page = obj.get("page")
            except Exception as exc:  # noqa: BLE001
                parse_err = f"JSON 解析失败: {exc}"

        verdict, why = judge_value(q["gold_answer"], pred_answer) if text else ("error", err)
        page_verdict = (
            "n/a"
            if q["answerable"] == "拒答"
            else (judge_page(int(q["page"]), pred_page) if text else "error")
        )

        results.append({
            "qid": q["qid"],
            "doc_id": doc,
            "difficulty": q["difficulty"],
            "question": q["question"],
            "gold_answer": q["gold_answer"],
            "gold_page": int(q["page"]),
            "answerable": q["answerable"],
            "pred_answer": pred_answer,
            "pred_page": pred_page,
            "verdict": verdict,
            "verdict_note": why,
            "page_verdict": page_verdict,
            "parse_error": parse_err,
            "error": err,
            "latency_s": round(latency, 2),
            "attempts": attempts,
            "raw": text[:600],
        })
        logging.info(
            "%s %s | %s | %s | ans=%s",
            mode, q["qid"], verdict, page_verdict, pred_answer[:40],
        )
        print(f"  [{i:02d}/{len(questions)}] {q['qid']} {verdict:<14} {pred_answer[:36]}")

    answerable = [r for r in results if r["answerable"] == "有答案"]
    refusable = [r for r in results if r["answerable"] == "拒答"]
    n_ans = len(answerable)
    n_ref = len(refusable)
    apply_overrides(mode, results)

    return {
        "meta": {
            "mode": mode,
            "mode_desc": "A：只给问题，不给文档" if mode == "A" else "B：给该文档全文 + 问题",
            "model": cfg["model"],
            "base_url": cfg["base_url"],
            "temperature": 0,
            "date": str(date.today()),
            "n_total": len(results),
            "n_answerable": n_ans,
            "n_refusable": n_ref,
            "context_note": (
                "doc1_scan 为扫描件无文字层，B 组上下文取自 eval/context/doc1_scan_p1.txt（人工转录）"
                if mode == "B" else ""
            ),
            "judge_rule": (
                "数值集合比对：gold 的全部数值都在预测中出现即 correct；"
                "部分命中记 partial（计为错）；拒答题给值记 hallucination；"
                "肯定/否定答反单独判 wrong；出处按 pred_page 与 gold_page 是否相等判定"
            ),
        },
        "metrics": compute_metrics(results),
        "results": results,
    }


def write_summary(a: dict | None, b: dict | None, path: Path, title: str = "D8 基线对照（自动生成）") -> None:
    lines = [f"# {title}", ""]
    lines.append("| 指标 | 基线 A（裸问） | 基线 B（给全文） |")
    lines.append("|---|---|---|")
    rows = [
        ("值准确率", "value_acc", "%"),
        ("出处正确率", "page_acc", "%"),
        ("拒答正确率", "refusal_acc", "%"),
        ("编造条数（3 道拒答题中）", "hallucination", " 条"),
        ("过度拒答条数（17 道有答案题中）", "over_refusal", " 条"),
    ]
    for label, key, unit in rows:
        va = f"{a['metrics'][key]}{unit}" if a else "-"
        vb = f"{b['metrics'][key]}{unit}" if b else "-"
        lines.append(f"| {label} | {va} | {vb} |")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="D8 基线评测 A/B")
    ap.add_argument("--mode", choices=["A", "B", "all"], default="all")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 题（调试用）")
    ap.add_argument("--rejudge", action="store_true", help="不调 API，用现有 JSON 里的原始回答按当前判分规则重算")
    ap.add_argument("--questions", default=str(Q_PATH),
                    help="题库 CSV（默认 eval/questions_v0.csv；D15 用 eval/testset_v1.csv）")
    ap.add_argument("--tag", default="",
                    help="输出文件名后缀：tag=30 → baseline_A_30.json / baseline_summary_30.md，不覆盖 20 题结果")
    args = ap.parse_args(argv)

    q_path = Path(args.questions)
    if not q_path.is_absolute():
        q_path = ROOT / q_path
    suffix = f"_{args.tag}" if args.tag else ""

    LOG_DIR.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
        handlers=[
            logging.FileHandler(LOG_DIR / "baseline.log", encoding="utf-8"),
            logging.StreamHandler(),
        ],
        force=True,
    )
    for noisy in ("httpx", "httpcore", "openai"):
        lg = logging.getLogger(noisy)
        lg.setLevel(logging.WARNING)
        lg.propagate = False  # SDK 每次请求都打一行 INFO，不挡住会淹掉进度输出

    cfg = call_llm.load_config()

    if args.rejudge:
        # 判分规则改了不必重新烧钱调接口：模型原始回答都在 JSON 里，重算即可
        out = {}
        for m in (["A", "B"] if args.mode == "all" else [args.mode]):
            p = ROOT / "eval" / f"baseline_{m}{suffix}.json"
            data = json.loads(p.read_text(encoding="utf-8"))
            changed = 0
            for r in data["results"]:
                old = r["verdict"]
                if r.get("error"):
                    r["verdict"], r["verdict_note"] = "error", r["error"]
                else:
                    r["verdict"], r["verdict_note"] = judge_value(r["gold_answer"], r["pred_answer"])
                r["page_verdict"] = (
                    "n/a" if r["answerable"] == "拒答"
                    else ("error" if r.get("error") else judge_page(r["gold_page"], r["pred_page"]))
                )
                if r["verdict"] != old:
                    changed += 1
                    print(f"  {m} {r['qid']}: {old} → {r['verdict']}（{r['verdict_note']}）")
            apply_overrides(m, data["results"])
            data["metrics"] = compute_metrics(data["results"])
            p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            mt = data["metrics"]
            print(
                f"=== {m} 重判完成（变更 {changed} 条）"
                f" | 值 {mt['value_acc']}% ({mt['value_correct']}/{data['meta']['n_answerable']})"
                f" | 出处 {mt['page_acc']}% | 拒答 {mt['refusal_acc']}%"
                f" | 编造 {mt['hallucination']} 条"
            )
            out[m] = data
        write_summary(out.get("A"), out.get("B"), ROOT / "eval" / f"baseline_summary{suffix}.md",
                      title=f"基线 A/B（{q_path.stem}）")
        print("\n" + (ROOT / "eval" / f"baseline_summary{suffix}.md").read_text(encoding="utf-8"))
        return 0
    client = call_llm.build_client(cfg)
    questions = load_questions(q_path)
    if args.limit:
        questions = questions[: args.limit]
    pages = load_doc_pages()

    print(f"题库 {len(questions)} 题（{q_path.name}）| 模型 {cfg['model']} | temperature=0\n")

    modes = ["A", "B"] if args.mode == "all" else [args.mode]
    out = {}
    for m in modes:
        print(f"=== 基线 {m} ===")
        started = time.time()
        data = run_mode(m, questions, pages, cfg, client)
        out[m] = data
        dest = ROOT / "eval" / f"baseline_{m}{suffix}.json"
        dest.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        mt = data["metrics"]
        print(
            f"  值准确率 {mt['value_acc']}% ({mt['value_correct']}/{data['meta']['n_answerable']})"
            f" | 出处 {mt['page_acc']}% | 拒答 {mt['refusal_acc']}%"
            f" | 编造 {mt['hallucination']} 条 | 耗时 {time.time()-started:.0f}s\n"
        )

    write_summary(out.get("A"), out.get("B"), ROOT / "eval" / f"baseline_summary{suffix}.md",
                  title=f"基线 A/B（{q_path.stem}）")
    print(f"已写出 eval/baseline_summary{suffix}.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
