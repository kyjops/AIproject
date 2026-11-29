"""D11 Agent v1：手写工具循环（≤5 轮）+ 出处回传 + 每轮日志。

和 D10 的区别不是「多写了个函数」，是**谁决定下一步**：

    D10（管线）  代码写死「检索 top-2 页 → 抽一次 → 出答案」，模型只负责填空
    D11（Agent） 模型每轮自己决定「查哪个词 / 看哪一页 / 抽哪个参数 / 收口」，
                 代码只提供四个工具、一个轮数上限、和一道出处闸门

四个工具（全部是本地函数，不是外部服务）：

    list_docs()                            有哪些文档、各几页
    search(query)                          跨文档页级检索，返回候选页 + 片段
    read(doc_id, page)                     整页原文
    extract(doc_id, page, question)        走 D10 的抽取 + 证据闸门，返回值/证据/页码

终止动作两个：answer（必须带 doc_id + page + evidence）和 refuse（没有依据）。

出处回传怎么保证不是模型编的：
    模型在 answer 里报的 page 只是「它以为」，真正写进结果的是
    `extract.apply_gates()` 把 evidence 锚回原文得到的页。锚不上 → 不采信，
    把失败原因回给模型让它重来一轮（这就是循环的价值，也是 5 轮上限存在的理由）。

用法：
    python src/agent.py                       # 全量 20 题 → eval/run_v1.json
    python src/agent.py --qids Q01,Q06,Q11,Q13,Q20   # 只跑几题（现场演示用）
    python src/agent.py --limit 5             # 前 5 题
    python src/agent.py --show-trace          # 每题打印每一轮的决策
    python src/agent.py --selftest            # 用脚本化的假模型测循环机制，不发请求
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import random
import re
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import baseline as base  # noqa: E402
import call_llm  # noqa: E402
import extract  # noqa: E402

Q_PATH = ROOT / "eval" / "questions_v0.csv"
OUT_PATH = ROOT / "eval" / "run_v1.json"
LOG_DIR = ROOT / "logs"
MAX_ROUNDS = 5
OBS_LIMIT = 1600  # 单条工具结果回灌给模型的最大字符数

SYSTEM = """你是设备资料问答 Agent。你只能依据工具返回的原文回答，不许使用自己的知识。

每一轮你只能输出一个 JSON 对象，表示你的一个动作。可用动作：

1) {"thought":"...","action":"list_docs","args":{}}
   看有哪些文档、各几页。问句里出现型号时，先用它确认该查哪份文档。

2) {"thought":"...","action":"search","args":{"query":"检索词"}}
   跨文档检索，返回最多 3 个候选页（doc_id / page / 片段）。先用它定位。

3) {"thought":"...","action":"read","args":{"doc_id":"...","page":1}}
   看整页原文。候选页片段不够时用。

4) {"thought":"...","action":"extract","args":{"doc_id":"...","page":1,"question":"要抽什么"}}
   从指定页做严格抽取，返回值 + 原文证据 + 页码；页面里没有会返回 found=false。

5) {"thought":"...","action":"answer","args":{"value":"参数值","doc_id":"...","page":1,"evidence":"原文里逐字出现的一句"}}
   收口。evidence 必须从工具返回的页面原文里逐字照抄，不能改写、不能拼接两处。
   页码报错会被系统按证据重新定位。

6) {"thought":"...","action":"refuse","args":{"reason":"为什么资料里没有"}}
   查过之后确认页面里没有这个参数，才能收口为拒答。

规则：
- 最多 5 轮，第 5 轮必须收口（answer 或 refuse），否则系统按「未找到」处理。
- 同一个工具同样的参数不要重复调用，结果不会变。
- 已经 read 或 extract 拿到值时直接 answer，不要为了「再确认一下」重复检索。
__CONCLUSION_RULE__- 数值照抄原文写法（含单位），不要换算、不要四舍五入。
- 不确定参数名时先 search，不要直接猜页码。
- 只输出 JSON，不要输出解释文字。"""

# 单独拎出来，是为了 D12 做单变量消融：只删这一条，其余提示词一字不动
CONCLUSION_RULE = "- 问句里问了两个东西（如「可以吗 + 范围是多少」），value 要同时给出结论和数值。\n"


def system_prompt(ablate: str = "") -> str:
    """按消融开关渲染系统提示词。ablate 为空时就是 v1 的原文。"""
    dropped = {s.strip() for s in ablate.split(",") if s.strip()}
    rule = "" if "conclusion" in dropped else CONCLUSION_RULE
    if "conclusion" in dropped:
        logging.info("消融：已删除「同时给出结论和数值」这一条提示词")
    return SYSTEM.replace("__CONCLUSION_RULE__", rule)


REFUSAL_TEXT = "资料中未提及"


# ---------------------------------------------------------------- 工具
def _best_line(text: str, query: str, width: int = 90) -> str:
    """挑一行最像答案的片段给模型看：命中检索词最多的一行。"""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    toks = [t for t in extract.tokens(query) if len(t) >= 2]
    best, best_hit = lines[0], -1
    for ln in lines:
        up = ln.upper()
        hit = sum(1 for t in toks if t in up)
        if hit > best_hit:
            best, best_hit = ln, hit
    return best[:width]


def tool_list_docs(corpus: dict) -> dict:
    docs = []
    for doc_id, doc in corpus.items():
        pages = doc.get("pages") or {}
        title = ""
        if pages:
            first = next(iter(pages.values()))
            title = next((ln.strip() for ln in first.splitlines() if ln.strip()), "")[:40]
        docs.append({
            "doc_id": doc_id,
            "file": doc.get("file", ""),
            "pages": len(pages),
            "title": title,
            "readable": bool(pages),
            "needs_ocr": doc.get("needs_ocr", False),
            "source": doc.get("source", ""),
        })
    return {"docs": docs}


def tool_search(query: str, corpus: dict, k: int = 3) -> dict:
    hits = []
    for doc_id, doc in corpus.items():
        pages = doc.get("pages") or {}
        if not pages:
            continue
        order, scores = extract.retrieve(query, pages, k)
        for no in order:
            hits.append({
                "doc_id": doc_id,
                "page": no,
                "score": scores.get(no, 0.0),
                "snippet": _best_line(pages[no], query),
            })
    hits.sort(key=lambda h: (-h["score"], h["doc_id"], h["page"]))
    return {"query": query, "hits": hits[:k]}


def tool_read(doc_id: str, page, corpus: dict) -> dict:
    pages = corpus.get(doc_id, {}).get("pages") or {}
    if not pages:
        return {"error": f"{doc_id} 没有可用文本（source={corpus.get(doc_id, {}).get('source', '?')}）"}
    no = extract._as_int(page)
    if no not in pages:
        return {"error": f"{doc_id} 只有第 {sorted(pages)} 页，没有第 {page} 页"}
    text = pages[no]
    truncated = len(text) > OBS_LIMIT
    return {"doc_id": doc_id, "page": no, "text": text[:OBS_LIMIT],
            "truncated": truncated, "chars": len(text)}


def tool_extract(doc_id: str, page, question: str, corpus: dict, cfg: dict, client) -> dict:
    doc = corpus.get(doc_id, {})
    pages = doc.get("pages") or {}
    if not pages:
        return {"gate": "no_pages", "note": f"{doc_id} 没有可用文本"}
    no = extract._as_int(page)
    if no not in pages:
        return {"gate": "page_out_of_range", "note": f"{doc_id} 只有第 {sorted(pages)} 页"}

    res = extract.extract_answer(question, doc_id, pages, [no], cfg, client)
    out = {
        "gate": res["gate"],
        "note": res["note"],
        "found": res["gate"] == "ok",
        "value": res["value"],
        "unit": res["unit"],
        "page": res["page"],
        "evidence": res["evidence"],
        "chars_sent": res["context_chars"],
    }
    return out


# ---------------------------------------------------------------- 一轮
def _call(client, cfg: dict, messages: list[dict], temperature: float = 0) -> tuple[str, float, int, str]:
    last = None
    for attempt in range(1, cfg["max_retry"] + 1):
        started = time.time()
        try:
            resp = client.chat.completions.create(
                model=cfg["model"],
                messages=messages,
                temperature=temperature,
                timeout=cfg["timeout"],
                response_format={"type": "json_object"},
            )
            return (resp.choices[0].message.content or "").strip(), time.time() - started, attempt, ""
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt >= cfg["max_retry"] or not call_llm._is_retryable(exc):
                break
            time.sleep(min(2 ** (attempt - 1), 8))
    return "", 0.0, attempt, f"{type(last).__name__}: {last}"


def parse_decision(text: str) -> tuple[dict | None, str]:
    """把模型这一轮的输出解析成动作。失败返回 (None, 原因)。"""
    if not text:
        return None, "空返回"
    try:
        obj = json.loads(call_llm.clean_json_text(text))
    except Exception as exc:  # noqa: BLE001
        return None, f"JSON 解析失败: {exc}"
    if not isinstance(obj, dict):
        return None, "顶层不是对象"
    action = str(obj.get("action") or "").strip()
    if action not in ("list_docs", "search", "read", "extract", "answer", "refuse"):
        return None, f"未知动作 {action!r}"
    args = obj.get("args")
    if not isinstance(args, dict):
        args = {}
    return {"thought": str(obj.get("thought") or "").strip(), "action": action, "args": args}, ""


def run_question(q: dict, corpus: dict, cfg: dict, client, max_rounds: int = MAX_ROUNDS,
                 show_trace: bool = False, system: str = "") -> dict:
    messages = [
        {"role": "system", "content": system or system_prompt()},
        {"role": "user", "content": f"问题：{q['question']}\n\n先决定第一步做什么，只输出一个 JSON 动作。"},
    ]
    trace: list[dict] = []
    seen: dict[str, int] = {}
    context_chars = 0
    answer, citations, terminal, refuse_reason = "", [], "", ""
    page_claimed = None
    evidence = ""
    started = time.time()

    for rnd in range(1, max_rounds + 1):
        text, latency, attempts, err = _call(client, cfg, messages)
        context_chars += sum(len(m["content"]) for m in messages)

        step = {"round": rnd, "raw": text[:400], "latency_s": round(latency, 2),
                "attempts": attempts, "error": err, "thought": "", "action": "",
                "args": {}, "observation": "", "ok_decision": False}

        if not text:
            step["observation"] = f"接口失败：{err[:160]}"
            trace.append(step)
            messages.append({"role": "assistant", "content": "{}"})
            messages.append({"role": "user", "content": f"[系统] 上一步调用失败（{err[:100]}），请重试一个动作。"})
            continue

        decision, why = parse_decision(text)
        if decision is None:
            step["observation"] = f"动作无效：{why}"
            trace.append(step)
            messages.append({"role": "assistant", "content": text[:600]})
            messages.append({"role": "user",
                             "content": f"[系统] 你的输出不是合法动作（{why}）。只能输出一个 JSON 对象，"
                                        "action 取 list_docs / search / read / extract / answer / refuse。"})
            continue

        step.update(thought=decision["thought"], action=decision["action"],
                    args=decision["args"], ok_decision=True)

        # ---- 终止动作：answer
        if decision["action"] == "answer":
            a = decision["args"]
            value = str(a.get("value") or a.get("answer") or "").strip()
            doc_id = str(a.get("doc_id") or "").strip()
            ev = str(a.get("evidence") or "").strip()
            claimed = a.get("page")
            page_claimed = claimed

            if not value:
                step["observation"] = "answer 的 value 为空"
                messages.append({"role": "assistant", "content": text[:600]})
                messages.append({"role": "user", "content": "[系统] answer 必须给 value。请重试。"})
                trace.append(step)
                continue

            doc = corpus.get(doc_id, {})
            pages = doc.get("pages") or {}
            if not pages:
                step["observation"] = f"doc_id {doc_id!r} 不存在或没有文本"
                messages.append({"role": "assistant", "content": text[:600]})
                messages.append({"role": "user",
                                 "content": f"[系统] doc_id {doc_id!r} 不可用。可用：{sorted(corpus)}"})
                trace.append(step)
                continue

            gate = extract.apply_gates(True, value, ev, claimed, pages, sorted(pages))
            if gate["gate"] != "ok":
                # 出处不可核验：不采信，把原因回给模型，让它自己决定重查还是拒答
                step["observation"] = f"出处未通过核验（{gate['gate']}）：{gate['note']}"
                messages.append({"role": "assistant", "content": text[:600]})
                messages.append({"role": "user",
                                 "content": f"[系统] 你的 answer 没通过出处核验：{gate['note']}。"
                                            "evidence 必须是页面原文里逐字出现的一句。"
                                            "请重新 read 或 extract 那一页，再 answer；"
                                            "若确认没有依据，用 refuse。"})
                trace.append(step)
                continue

            answer, evidence, terminal = value, ev, "answer"
            citations = [{
                "doc_id": doc_id,
                "file": doc.get("file", ""),
                "page": gate["page"],
                "page_claimed": claimed,
                "evidence": ev,
            }]
            step["observation"] = f"收口：{value} @ {doc_id} p{gate['page']}"
            trace.append(step)
            break

        # ---- 终止动作：refuse
        if decision["action"] == "refuse":
            refuse_reason = str(decision["args"].get("reason") or "").strip() or "模型判定资料中没有"
            answer, terminal = REFUSAL_TEXT, "refuse"
            step["observation"] = f"收口：拒答（{refuse_reason[:60]}）"
            trace.append(step)
            break

        # ---- 工具动作
        action, args = decision["action"], decision["args"]
        key = f"{action}:{json.dumps(args, ensure_ascii=False, sort_keys=True)}"
        if key in seen:
            obs = {"note": f"这个调用在第 {seen[key]} 轮已经做过，结果一样。换个动作或收口。"}
        else:
            seen[key] = rnd
            if action == "list_docs":
                obs = tool_list_docs(corpus)
            elif action == "search":
                obs = tool_search(str(args.get("query") or q["question"]), corpus)
            elif action == "read":
                obs = tool_read(str(args.get("doc_id") or ""), args.get("page"), corpus)
            else:  # extract
                obs = tool_extract(str(args.get("doc_id") or ""), args.get("page"),
                                   str(args.get("question") or q["question"]), corpus, cfg, client)

        obs_text = json.dumps(obs, ensure_ascii=False)
        step["observation"] = obs_text[:300]
        trace.append(step)
        messages.append({"role": "assistant", "content": text[:600]})
        messages.append({"role": "user", "content": f"[工具返回] {obs_text[:OBS_LIMIT]}"})

        if show_trace:
            print(f"      r{rnd} {action}({json.dumps(args, ensure_ascii=False)[:60]}) → {obs_text[:110]}")

    forced = False
    if not terminal:
        # 5 轮还没收口：按「未找到」处理，不许硬编一个值
        forced = True
        answer, terminal = REFUSAL_TEXT, "refuse"
        refuse_reason = f"超过 {max_rounds} 轮仍未收口，按未找到处理"
        trace.append({"round": len(trace) + 1, "action": "force_refuse",
                      "observation": refuse_reason, "thought": "", "args": {},
                      "raw": "", "latency_s": 0.0, "attempts": 0, "error": "", "ok_decision": False})

    row = {
        "qid": q["qid"],
        "question": q["question"],
        "doc_id_expected": q["doc_id"],
        "answer": answer,
        "citations": citations,
        "terminal": terminal,
        "refused": terminal == "refuse",
        "refuse_reason": refuse_reason,
        "forced": forced,
        "rounds": len([t for t in trace if t.get("action") != "force_refuse"]),
        "tools_used": sorted({t["action"] for t in trace if t.get("ok_decision")
                              and t["action"] in ("list_docs", "search", "read", "extract")}),
        "page_claimed": page_claimed,
        "evidence": evidence,
        "gold_answer": q["gold_answer"],
        "gold_page": int(q["page"]),
        "answerable": q["answerable"],
        "difficulty": q.get("difficulty", ""),
        "latency_s": round(time.time() - started, 1),
        "context_chars": context_chars,
        "trace": trace,
    }
    judge(row)
    return row


def judge(row: dict) -> None:
    """判分复用 D8：与基线 A/B、v0.2 同一把尺子。"""
    if row["refused"]:
        row["answer"] = REFUSAL_TEXT
    row["verdict"], row["verdict_note"] = base.judge_value(row["gold_answer"], row["answer"])
    if row["answerable"] == "拒答":
        row["page_verdict"] = "n/a"
    else:
        row["page_verdict"] = base.judge_page(row["gold_page"], row["citations"][0]["page"]
                                              if row["citations"] else None)
    row["doc_ok"] = bool(row["citations"]) and row["citations"][0]["doc_id"] == row["doc_id_expected"]


def compute_metrics(results: list[dict]) -> dict:
    m = base.compute_metrics(results)
    answered = [r for r in results if not r["refused"]]
    routed = [r for r in results if r["citations"]]  # 拒答题没有出处，不参与路由统计
    total_chars = sum(r["context_chars"] for r in results)
    total_rounds = sum(r["rounds"] for r in results) or 1
    m.update(
        answered=len(answered),
        refused=sum(1 for r in results if r["refused"]),
        forced_refusal=sum(1 for r in results if r["forced"]),
        avg_rounds=round(total_rounds / len(results), 2) if results else 0,
        max_rounds_used=max((r["rounds"] for r in results), default=0),
        rounds_ge4=sum(1 for r in results if r["rounds"] >= 4),
        doc_route_acc=round(100.0 * sum(1 for r in routed if r["doc_ok"]) / len(routed), 1)
        if routed else 0.0,
        doc_route_n=len(routed),
        total_prompt_chars=total_chars,
        avg_prompt_chars_per_q=round(total_chars / len(results), 1) if results else 0,
        avg_prompt_chars_per_call=round(total_chars / total_rounds, 1),
        rounds_hist={str(k): sum(1 for r in results if r["rounds"] == k)
                     for k in sorted({r["rounds"] for r in results})},
    )
    return m


# ---------------------------------------------------------------- 自测
class _ScriptedClient:
    """假模型：按脚本一行一行吐 JSON，用来测循环机制，不发请求。

    agent 的 extract 工具内部会再发一次「抽取」请求，走的是同一个 client，
    所以这里按 system prompt 区分两类请求：抽取请求回固定的抽取结果，其余按脚本走。
    """

    EXTRACT_REPLY = json.dumps({
        "found": True, "value": "-20℃ ～ 60℃", "unit": "℃",
        "page": 1, "evidence": "工作温度 -20℃ ～ 60℃",
    }, ensure_ascii=False)

    def __init__(self, script: list[str]):
        self.script = list(script)
        self.calls = 0
        self.chat = self
        self.completions = self

    def create(self, **kwargs):
        self.calls += 1
        system = ""
        for m in kwargs.get("messages") or []:
            if m.get("role") == "system":
                system = m.get("content") or ""
                break
        if "设备资料抽取器" in system:
            content = self.EXTRACT_REPLY
        else:
            content = self.script.pop(0) if self.script else "{}"
        msg = type("Msg", (), {"content": content})
        choice = type("Choice", (), {"message": msg})
        return type("Resp", (), {"choices": [choice]})


def selftest() -> int:
    corpus, _ = extract.load_corpus(scan_fallback=True)
    cfg = {"model": "fake", "base_url": "fake", "timeout": 5, "max_retry": 1}
    q = {"qid": "T1", "question": "XYZ-1000 的工作温度范围是多少？", "doc_id": "doc2_text",
         "gold_answer": "-20~60℃", "page": "1", "answerable": "有答案", "difficulty": "简单"}

    good_ev = "工作温度 -20℃ ～ 60℃"

    cases = [
        ("正常三轮回合：search → extract → answer", [
            '{"thought":"先查","action":"search","args":{"query":"XYZ-1000 工作温度"}}',
            '{"thought":"抽这一页","action":"extract","args":{"doc_id":"doc2_text","page":1,"question":"工作温度"}}',
            '{"thought":"有证据了","action":"answer","args":{"value":"-20℃ ～ 60℃",'
            '"doc_id":"doc2_text","page":1,"evidence":"%s"}}' % good_ev,
        ], "answer", 3),
        ("引用了不存在的文档 → 被驳回后拒答", [
            '{"thought":"猜一个","action":"answer","args":{"value":"220V","doc_id":"docX","page":1,'
            '"evidence":"额定电压 220V AC"}}',
            '{"thought":"那就拒答","action":"refuse","args":{"reason":"查不到"}}',
        ], "refuse", 2),
        ("证据是编的 → 驳回，改对后再 answer", [
            '{"thought":"直接答","action":"answer","args":{"value":"220V AC","doc_id":"doc2_text",'
            '"page":1,"evidence":"额定电压为二百二十伏"}}',
            '{"thought":"照抄原文","action":"answer","args":{"value":"220V AC","doc_id":"doc2_text",'
            '"page":1,"evidence":"额定电压 220V AC"}}',
        ], "answer", 2),
        ("一直查不回头 → 第 3 轮强制按未找到收口", [
            '{"thought":"a","action":"search","args":{"query":"噪音"}}',
            '{"thought":"b","action":"read","args":{"doc_id":"doc2_text","page":1}}',
            '{"thought":"c","action":"search","args":{"query":"噪音 分贝"}}',
        ], "refuse", 3),
        ("重复调用同一工具 → 被提示不要重复，然后收口", [
            '{"thought":"a","action":"search","args":{"query":"工作温度"}}',
            '{"thought":"b","action":"search","args":{"query":"工作温度"}}',
            '{"thought":"c","action":"refuse","args":{"reason":"只有同一页"}}',
        ], "refuse", 3),
        ("动作名写错 → 提示后回到正轨", [
            '{"thought":"随便","action":"google","args":{}}',
            '{"thought":"改正","action":"refuse","args":{"reason":"查不到"}}',
        ], "refuse", 2),
    ]

    print("=== 循环机制自测（假模型，不发请求）===")
    bad = 0
    for name, script, want_terminal, want_rounds in cases:
        client = _ScriptedClient(script)
        row = run_question(q, corpus, cfg, client, max_rounds=3)
        ok = row["terminal"] == want_terminal and row["rounds"] == want_rounds
        bad += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<38} "
              f"terminal={row['terminal']:<7} rounds={row['rounds']} "
              f"（期望 {want_terminal}/{want_rounds}）")

    # 出处锚定：模型报第 2 页，证据其实在第 1 页 → 应改写成第 1 页
    client = _ScriptedClient([
        '{"thought":"页码记错","action":"answer","args":{"value":"220V AC","doc_id":"doc2_text",'
        '"page":2,"evidence":"额定电压 220V AC"}}'])
    row = run_question(q, corpus, cfg, client, max_rounds=2)
    ok = row["citations"] and row["citations"][0]["page"] == 1
    bad += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  自报第 2 页但证据在第 1 页 → 锚定为第 1 页"
          f"（实际 {row['citations'][0]['page'] if row['citations'] else None}）")

    print(f"\n{'全部通过' if bad == 0 else f'{bad} 项未通过'}")
    return 0 if bad == 0 else 1


# ---------------------------------------------------------------- 主流程
def load_questions(path: str = "") -> list[dict]:
    p = Path(path) if path else Q_PATH
    if not p.is_absolute():
        p = ROOT / p
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write_report(data: dict) -> None:
    mt = data["metrics"]
    lines = [
        "# D11 Agent v1 · 首版三指标（自动生成）",
        "",
        f"- 日期：{data['meta']['date']}　模型：{data['meta']['model']}　"
        f"题数：{data['meta']['n_questions']}　轮数上限：{data['meta']['max_rounds']}",
        "",
        "| 指标 | 基线 A | 基线 B | v0.2 管线 | **Agent v1** |",
        "|---|---|---|---|---|",
        f"| 值准确率 | 29.4% | 94.1% | 94.1% | **{mt['value_acc']}%**"
        f"（{mt['value_correct']}/{data['meta']['n_answerable']}） |",
        f"| 出处正确率 | 0.0% | 100.0% | 100.0% | **{mt['page_acc']}%**"
        f"（{mt['page_correct']}/{data['meta']['n_answerable']}） |",
        f"| 拒答正确率 | 33.3% | 100.0% | 100.0% | **{mt['refusal_acc']}%**"
        f"（{mt['refusal_correct']}/{data['meta']['n_refusable']}） |",
        "",
        f"- 编造 {mt['hallucination']} 条 | 过度拒答 {mt['over_refusal']} 条 | 失败 {mt['errors']} 条",
        f"- 平均轮数 {mt['avg_rounds']}（最多 {mt['max_rounds_used']} 轮）；"
        f"≥4 轮的题 {mt['rounds_ge4']} 道；轮数分布 {mt['rounds_hist']}",
        f"- 强制收口（轮数用尽仍无结论）{mt['forced_refusal']} 条；"
        f"文档路由正确 {mt['doc_route_acc']}%（{mt['doc_route_n']} 道有出处的题）",
        f"- 输入量：单题累计 {mt['avg_prompt_chars_per_q']} 字符（{mt['avg_rounds']} 轮累加），"
        f"单次请求 {mt['avg_prompt_chars_per_call']} 字符",
        "",
        "## 逐题",
        "",
        "| 题 | 文档 | 判定 | 轮数 | 工具 | 答案 | 出处 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in data["results"]:
        cite = (f"{r['citations'][0]['file']} p{r['citations'][0]['page']}"
                if r["citations"] else "—")
        ans = (r["answer"] or "").replace("|", "/")[:24]
        lines.append(
            f"| {r['qid']} | {r['doc_id_expected']} | {r['verdict']} | {r['rounds']} "
            f"| {','.join(r['tools_used']) or '—'} | {ans} | {cite} |"
        )
    lines.append("")
    (ROOT / "eval" / "run_v1_summary.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="D11 Agent v1（工具循环 ≤5 轮）")
    ap.add_argument("--qids", default="", help="只跑这几题，逗号分隔，如 Q01,Q06,Q11")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 题")
    ap.add_argument("--max-rounds", type=int, default=MAX_ROUNDS, help="轮数上限")
    ap.add_argument("--out", default="", help="结果文件，默认 eval/run_v1.json")
    ap.add_argument("--show-trace", action="store_true", help="打印每一轮的决策")
    ap.add_argument("--selftest", action="store_true", help="用假模型测循环机制，不发请求")
    ap.add_argument("--questions", default="", help="换一份题库 CSV（探针题用），默认 eval/questions_v0.csv")
    ap.add_argument("--sample", type=int, default=0,
                    help="从题库随机抽 N 题（门检现场抽题用；配合 --seed 可复现抽到哪几题）")
    ap.add_argument("--seed", type=int, default=20261129, help="随机种子，默认 20261129")
    ap.add_argument("--ablate", default="",
                    help="消融开关，逗号分隔；conclusion = 删掉「同时给出结论和数值」那条提示词")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()

    out_path = Path(args.out) if args.out else OUT_PATH
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    if (args.limit or args.qids or args.questions or args.ablate or args.sample) and out_path == OUT_PATH:
        out_path = ROOT / "eval" / "run_v1_demo.json"
        print(f"注意：只跑部分题目或做过消融，结果改写到 {out_path.name}，不动正式结果")


    LOG_DIR.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.FileHandler(LOG_DIR / "agent.log", encoding="utf-8"),
        logging.StreamHandler(),
    ]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%H:%M:%S", handlers=handlers, force=True)
    for handler in handlers:
        handler.addFilter(call_llm._NoisySdkFilter())
    for noisy in ("httpx", "httpcore", "openai", "pdfminer", "pdfplumber"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
        logging.getLogger(noisy).propagate = False

    corpus, corpus_meta = extract.load_corpus(scan_fallback=True)
    questions = load_questions(args.questions)
    if args.qids:
        want = {s.strip().upper() for s in args.qids.split(",") if s.strip()}
        questions = [q for q in questions if q["qid"].upper() in want]
    if args.sample:
        # 现场抽题：种子固定，别人用同一套命令能抽到同一批题，避免「专挑会的题」
        rng = random.Random(args.seed)
        questions = sorted(rng.sample(questions, min(args.sample, len(questions))),
                           key=lambda q: q["qid"])
        print(f"随机抽题：{len(questions)} 题（seed={args.seed}）→ "
              f"{', '.join(q['qid'] for q in questions)}")
    if args.limit:
        questions = questions[: args.limit]
    if not questions:
        print("没有匹配的题目")
        return 1

    cfg = call_llm.load_config()
    client = call_llm.build_client(cfg)
    system = system_prompt(args.ablate)
    ablate_note = args.ablate or "无"
    print(f"题库 {len(questions)} 题 | 模型 {cfg['model']} | 轮数上限 {args.max_rounds}"
          f" | 消融 {ablate_note}\n")

    results = []
    started = time.time()
    for i, q in enumerate(questions, 1):
        print(f"[{i:02d}/{len(questions)}] {q['qid']} {q['question'][:42]}")
        row = run_question(q, corpus, cfg, client, max_rounds=args.max_rounds,
                           show_trace=args.show_trace, system=system)
        results.append(row)
        cite = (f"{row['citations'][0]['file']} p{row['citations'][0]['page']}"
                if row["citations"] else "—")
        print(f"    → {row['terminal']:<7} {row['verdict']:<14} 轮数 {row['rounds']} "
              f"| {row['answer'][:34]} | {cite}")
        logging.info("%s %s %s rounds=%s %s", q["qid"], row["terminal"], row["verdict"],
                     row["rounds"], row["answer"][:60])

    data = {
        "meta": {
            "version": "v1",
            "date": str(date.today()),
            "model": cfg["model"],
            "base_url": cfg["base_url"],
            "temperature": 0,
            "max_rounds": args.max_rounds,
            "ablate": args.ablate or "无",
            "questions_file": (args.questions or "eval/questions_v0.csv"),
            "sample": args.sample or 0,
            "seed": args.seed if args.sample else None,
            "n_questions": len(results),
            "n_answerable": len([r for r in results if r["answerable"] == "有答案"]),
            "n_refusable": len([r for r in results if r["answerable"] == "拒答"]),
            "docs": [{"doc_id": d["doc_id"], "pages": len(d["pages"]),
                      "source": d["source"], "needs_ocr": d["needs_ocr"]} for d in corpus_meta],
            "tools": ["list_docs", "search", "read", "extract"],
            "citation_rule": "answer 里的 page 不直接采信；把 evidence 锚回原文得到最终页码，"
                             "锚不上则不收口、把原因回给模型重来",
            "judge_rule": "复用 src/baseline.py，与 D8 / v0.2 完全一致",
            "note": "extract 工具直接调用 D10 的 extract.extract_answer，"
                    "所以值准确率的增量不来自抽取能力，而来自路由与多轮纠错",
        },
        "metrics": compute_metrics(results),
        "results": results,
    }

    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    mt = data["metrics"]
    n_ref = data["meta"]["n_refusable"]
    # 没有拒答题时 refusal_acc 是 0/0，直接打「0.0%」会让人以为拒答能力为零
    ref_txt = f"{mt['refusal_acc']}%" if n_ref else "无拒答题"
    print(
        f"\n=== Agent v1（{time.time() - started:.0f}s）\n"
        f"  值 {mt['value_acc']}% ({mt['value_correct']}/{data['meta']['n_answerable']})"
        f" | 出处 {mt['page_acc']}% | 拒答 {ref_txt}"
        f"\n  编造 {mt['hallucination']} | 过度拒答 {mt['over_refusal']} | 失败 {mt['errors']}"
        f"\n  平均轮数 {mt['avg_rounds']}（最多 {mt['max_rounds_used']}）"
        f" | ≥4 轮 {mt['rounds_ge4']} 道 | 强制收口 {mt['forced_refusal']}"
        f" | 单题累计输入 {mt['avg_prompt_chars_per_q']} 字符"
        f"\n  已写出 {out_path.relative_to(ROOT).as_posix()}"
    )
    if out_path == OUT_PATH:
        write_report(data)
        print("  已写出 eval/run_v1_summary.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
