#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D6：第一个 API 脚本 —— 读 Key、调用大模型、超时重试、写日志、输出结构化 JSON。

用法：
    python src/call_llm.py "从这句话里提取设备型号：ABC-100 工作温度 -20~60℃"
    python src/call_llm.py --batch tests/prompts.txt --out eval/run_v01.json
    python src/call_llm.py --selftest          # 不花钱，只测 JSON 解析逻辑

设计上的四个要点（导师会问，你得能讲）：
1. Key 只从环境变量/.env 读，代码里不出现明文；
2. 所有网络请求都有 timeout，失败按退避策略重试，不会一通就崩；
3. 每次调用都留痕：时间、问题、耗时、token、成功与否、错误原因；
4. 模型的输出不能直接被信任，必须清洗 → 解析 → 校验字段，失败要有兜底。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

# 依赖缺失时不让整个脚本在 import 阶段就崩，方便先跑 --selftest
try:
    from dotenv import load_dotenv
except ModuleNotFoundError:  # 没装 python-dotenv 时退化为手写解析 .env
    load_dotenv = None

# 项目根目录：本文件在 src/ 下，所以父目录的父目录就是仓库根
ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "call_llm.log"

DEFAULT_BASE_URL = "https://api.deepseek.com"  # OpenAI 兼容接口
DEFAULT_MODEL = "deepseek-chat"

# 约定的输出字段。字段少了不算失败，但必须补齐，否则下游代码要到处判空
REQUIRED_KEYS = ("device_model", "parameter", "value", "unit", "found")

SYSTEM_PROMPT = (
    "你是设备技术文档的信息抽取器。"
    "只输出一个 JSON 对象，禁止输出解释、禁止使用 markdown 代码块。"
    "字段固定为："
    "device_model（设备型号，字符串）、"
    "parameter（参数名，如 工作温度/额定电压/防护等级）、"
    "value（数值或范围，字符串）、"
    "unit（单位，字符串）、"
    "found（原文中是否有依据，布尔值）。"
    "原文没有提到的信息一律留空字符串，并把 found 设为 false，不要编造。"
)


# ---------------------------------------------------------------- 日志
class _NoisySdkFilter(logging.Filter):
    """过滤 SDK 自己的逐请求 HTTP 日志，只留我们自己的业务日志。"""

    PREFIXES = ("httpx", "httpcore", "openai")

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name.split(".")[0] in self.PREFIXES:
            return False
        return "HTTP Request:" not in record.getMessage()


def setup_logging(verbose: bool = False) -> None:
    """同时往控制台和 logs/call_llm.log 写日志。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = "%(asctime)s %(levelname)-7s %(message)s"
    handlers: list[logging.Handler] = [logging.FileHandler(LOG_FILE, encoding="utf-8")]
    if verbose:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.INFO,
        format=fmt,
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
        force=True,
    )
    # SDK 内部的逐请求 HTTP 日志太吵（每次调用刷两三行），过滤掉；
    # 真正有用的失败原因由我们自己在 call fail / result 里记录。
    for handler in handlers:
        handler.addFilter(_NoisySdkFilter())
    for noisy in ("httpx", "httpcore", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ---------------------------------------------------------------- 配置
def _manual_load_env(path: Path) -> None:
    """没装 python-dotenv 时的兜底：按 KEY=VALUE 逐行读，已存在的环境变量优先。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def load_config() -> dict[str, Any]:
    """读 .env / 环境变量。缺少 Key 时直接给出可操作的提示，而不是抛一堆栈。"""
    if load_dotenv is not None:
        load_dotenv(ROOT / ".env")  # 不覆盖已有环境变量
    else:
        _manual_load_env(ROOT / ".env")

    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key or api_key.startswith("sk-your"):
        raise SystemExit(
            "未找到可用的 API Key。\n"
            "把 .env.example 复制为 .env，填入你自己的 Key 后重试：\n"
            f"  copy {ROOT / '.env.example'} {ROOT / '.env'}"
        )

    return {
        "api_key": api_key,
        "base_url": os.getenv("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL,
        "model": os.getenv("DEEPSEEK_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        "timeout": float(os.getenv("LLM_TIMEOUT", "30") or 30),
        "max_retry": max(1, int(os.getenv("LLM_MAX_RETRY", "3") or 3)),
    }


def build_client(cfg: dict[str, Any]):
    """延迟导入 openai：只有真要发请求时才需要这个依赖。"""
    try:
        from openai import OpenAI
    except ModuleNotFoundError:
        raise SystemExit("缺少依赖 openai，请先执行：pip install -r requirements.txt")

    return OpenAI(api_key=cfg["api_key"], base_url=cfg["base_url"], timeout=cfg["timeout"])


# ---------------------------------------------------------------- JSON 处理
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def clean_json_text(text: str) -> str:
    """把模型返回的内容收拾成"看起来像纯 JSON"的样子。

    模型常见的三种脏输出：
      1. 外面包了 ```json ... ``` 代码块
      2. 前面加一句"好的，以下是结果："
      3. 末尾多一段解释
    这里去掉围栏、再截取第一个 { 到最后一个 } 之间的内容。
    """
    s = (text or "").strip()
    s = _FENCE_RE.sub("", s)
    start, end = s.find("{"), s.rfind("}")
    if start != -1 and end != -1 and end > start:
        s = s[start : end + 1]
    return s.strip()


def parse_json(text: str) -> dict[str, Any]:
    """清洗 + json.loads + 字段补齐。解析失败抛 ValueError，由调用方决定怎么兜底。"""
    cleaned = clean_json_text(text)
    if not cleaned:
        raise ValueError("模型返回为空")
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("顶层不是 JSON 对象")

    # 字段缺失不当作失败，补齐默认值即可（否则一句少个字段就整条判失败，指标会失真）
    for key in REQUIRED_KEYS:
        data.setdefault(key, False if key == "found" else "")
    return data


def _is_retryable(exc: Exception) -> bool:
    """判断这个错误值不值得重试：网络抖动、限流、服务端 5xx 值得，401/400 不值得。"""
    name = type(exc).__name__
    if any(k in name for k in ("Timeout", "Connection", "RateLimit", "InternalServer", "ServiceUnavailable")):
        return True
    status = getattr(exc, "status_code", None)
    return status in (408, 429, 500, 502, 503, 504)


# ---------------------------------------------------------------- 调用
def call_with_retry(client, cfg: dict[str, Any], question: str) -> tuple[str, float, dict[str, Any], int]:
    """发一次请求，失败按指数退避重试。返回 (原始文本, 耗时秒, token 用量, 实际尝试次数)。"""
    last_error: Exception | None = None
    for attempt in range(1, cfg["max_retry"] + 1):
        started = time.time()
        try:
            resp = client.chat.completions.create(
                model=cfg["model"],
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": question},
                ],
                temperature=0,  # 抽取任务要稳定，不要发挥
                timeout=cfg["timeout"],
                response_format={"type": "json_object"},  # 让服务端也约束成 JSON
            )
            latency = time.time() - started
            text = (resp.choices[0].message.content or "").strip()
            usage = getattr(resp, "usage", None)
            usage_info = {
                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                "completion_tokens": getattr(usage, "completion_tokens", None),
                "total_tokens": getattr(usage, "total_tokens", None),
            }
            logging.info(
                "call ok | attempt=%d latency=%.2fs tokens=%s",
                attempt, latency, usage_info.get("total_tokens"),
            )
            return text, latency, usage_info, attempt

        except Exception as exc:  # noqa: BLE001 —— 这里就是要兜住所有异常
            last_error = exc
            latency = time.time() - started
            logging.warning(
                "call fail | attempt=%d/%d latency=%.2fs err=%s: %s",
                attempt, cfg["max_retry"], latency, type(exc).__name__, exc,
            )
            if attempt >= cfg["max_retry"] or not _is_retryable(exc):
                break
            wait = min(2 ** (attempt - 1), 8)  # 1s → 2s → 4s，最多 8s
            time.sleep(wait)

    raise RuntimeError(f"调用失败（已尝试 {attempt} 次）：{type(last_error).__name__}: {last_error}")


def repair_json(client, cfg: dict[str, Any], broken: str) -> str:
    """模型输出了非 JSON 时，让它自己改一次。只改格式，不许新增内容。"""
    resp = client.chat.completions.create(
        model=cfg["model"],
        messages=[
            {"role": "system", "content": "你是 JSON 修复器。只输出修正后的 JSON 对象，不要解释，不要新增原文没有的信息。"},
            {"role": "user", "content": f"把下面的内容改成合法 JSON：\n{broken}"},
        ],
        temperature=0,
        timeout=cfg["timeout"],
        response_format={"type": "json_object"},
    )
    return (resp.choices[0].message.content or "").strip()


def ask(question: str, cfg: dict[str, Any], client=None) -> dict[str, Any]:
    """跑一条问题，返回一条可写入评测文件的记录。永远不抛异常，失败也返回结构。"""
    record: dict[str, Any] = {
        "question": question,
        "ok": False,
        "attempts": 0,
        "latency_s": None,
        "data": None,
        "raw": "",
        "error": "",
    }
    try:
        client = client or build_client(cfg)
        text, latency, usage, attempts = call_with_retry(client, cfg, question)
        record.update(attempts=attempts, latency_s=round(latency, 2), raw=text)
        try:
            record["data"] = parse_json(text)
            record["ok"] = True
        except ValueError as first_err:
            # 第一次解析失败：让模型自己修一次格式
            logging.warning("json parse fail, try repair | %s", first_err)
            try:
                fixed = repair_json(client, cfg, text)
                record["data"] = parse_json(fixed)
                record["ok"] = True
                record["repaired"] = True
            except Exception as second_err:  # noqa: BLE001
                record["error"] = f"{first_err} | 修复失败：{second_err}"
    except Exception as exc:  # noqa: BLE001
        record["error"] = f"{type(exc).__name__}: {exc}"

    logging.info("result | ok=%s q=%.40s err=%s", record["ok"], question, record["error"])
    return record


# ---------------------------------------------------------------- 批量
def read_prompts(path: Path) -> list[str]:
    """一行一条问题；空行和 # 开头的行跳过。"""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def run_batch(prompts: list[str], out_path: Path | None, cfg: dict[str, Any]) -> int:
    client = build_client(cfg)
    results = []
    for i, q in enumerate(prompts, 1):
        print(f"[{i}/{len(prompts)}] {q[:40]}", flush=True)
        results.append(ask(q, cfg, client))

    ok = sum(1 for r in results if r["ok"])
    total = len(results)
    rate = ok / total * 100 if total else 0.0

    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "meta": {
                "model": cfg["model"],
                "total": total,
                "parsed_ok": ok,
                "parse_rate": round(rate, 1),
                "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            },
            "items": results,
        }
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结果已写入：{out_path}")

    print(f"解析成功 {ok}/{total}（{rate:.0f}%）")
    return 0 if ok >= max(1, int(total * 0.8)) else 1


# ---------------------------------------------------------------- 自检
SELFTEST_CASES = [
    ('{"device_model":"ABC-100","parameter":"工作温度","value":"-20~60","unit":"℃","found":true}', True),
    ('```json\n{"device_model":"XYZ-220","found":true}\n```', True),
    ('好的，以下是抽取结果：\n{"device_model":"DEF-30","found":false}\n如需调整请告诉我。', True),
    ('设备型号是 ABC-100，工作温度 -20~60℃。', False),   # 纯文本，应判定失败
    ('', False),                                          # 空返回
]


def selftest() -> int:
    """不调用 API，只验证解析逻辑——没配 Key 也能跑，用来确认代码本身没写错。"""
    failed = 0
    for i, (text, should_ok) in enumerate(SELFTEST_CASES, 1):
        try:
            data = parse_json(text)
            got_ok = True
        except ValueError:
            data, got_ok = None, False
        flag = "PASS" if got_ok == should_ok else "FAIL"
        if flag == "FAIL":
            failed += 1
        print(f"[{flag}] case {i}: 期望解析={'成功' if should_ok else '失败'} 实际={'成功' if got_ok else '失败'}")
        if data is not None:
            print(f"        -> {json.dumps(data, ensure_ascii=False)}")
    print(f"\n自检完成：{len(SELFTEST_CASES) - failed}/{len(SELFTEST_CASES)} 通过")
    return 0 if failed == 0 else 1


# ---------------------------------------------------------------- 入口
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="调用大模型，输出结构化 JSON（D6）")
    parser.add_argument("prompt", nargs="?", help="要问的一句话，例如：从这句话里提取设备型号……")
    parser.add_argument("--batch", metavar="FILE", help="批量模式：一行一条问题")
    parser.add_argument("--out", metavar="FILE", help="批量结果写到哪，例如 eval/run_v01.json")
    parser.add_argument("--selftest", action="store_true", help="只跑本地解析自检，不调用 API")
    parser.add_argument("-v", "--verbose", action="store_true", help="日志同时打到终端")
    args = parser.parse_args(argv)

    if args.selftest:
        return selftest()

    setup_logging(args.verbose)

    if not args.prompt and not args.batch:
        parser.print_help()
        return 2

    cfg = load_config()

    if args.batch:
        prompts = read_prompts(Path(args.batch))
        if not prompts:
            print(f"{args.batch} 里没有有效问题", file=sys.stderr)
            return 2
        out = Path(args.out) if args.out else None
        return run_batch(prompts, out, cfg)

    record = ask(args.prompt, cfg)
    print(json.dumps(record["data"], ensure_ascii=False, indent=2) if record["ok"]
          else f"失败：{record['error']}")
    return 0 if record["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
