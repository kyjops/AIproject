#!/usr/bin/env python3
"""前 3 周留痕取证脚本（整改 P0-2 配套工具）。

只读：不修改、不移动、不删除任何文件。作用是把「整改 03」文档里引用的每条证据
当场打印出来——路径、是否存在、大小、修改时间、docx/xlsx 的内部创建时间、git 首末提交。

用法：
    python tools/evidence_timeline.py          # 竖排详情
    python tools/evidence_timeline.py --md     # Markdown 表格，便于贴进文档
    python tools/evidence_timeline.py --all    # 连同「当天在做别的事」的对照项一起打印

设计约束：只用标准库；Windows 上直接用系统 python 即可，不需要装 requirements.txt。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import zipfile
from datetime import datetime
from xml.etree import ElementTree as ET

# (周次, 结论文本, 路径, 类型, 备注)
# 类型：file=文件  dir=目录  git=本地仓库  gone=目标已不存在（只剩快捷方式痕迹）
ANCHORS = [
    # ---- W1：准备周 / 第 1 周 ----
    ("W1", "任务书 v2 落到本机", r"C:\Users\LENOVO\Desktop\AI Agent\任务书_一个月AI_Agent开发入门_零基础研究生_v2_2026-11-03.docx", "file", "下达 11-03，19:02 落盘"),
    ("W1", "24 天作战表（3 个 sheet）", r"D:\WorkBuddycunchu\2026-11-04-21-03-38\24天日粒度作战表_AI_Agent入门.xlsx", "file", "11-04 21:11 建成"),
    ("W1", "建表脚本 openpyxl 直写", r"D:\WorkBuddycunchu\2026-11-04-21-03-38\.24天日粒度作战表_AI_Agent入门.ref\build.py", "file", "同目录，34 KB"),
    ("W1", "11-04 工作日志（任务书分析）", r"D:\WorkBuddycunchu\2026-11-04-21-03-38\.workbuddy\memory\2026-11-04.md", "file", "记了任务书 6 处问题"),
    ("W1", "Git for Windows 安装目录", r"D:\Git", "dir", "11-04 22:48 装好"),
    ("W1", "骨架仓 agent-1m（首个 commit + 已 push）", r"D:\agent-1m", "git", "11-04 23:25 chore: 初始化仓库骨架"),
    ("W1", "pdfplumber 试跑脚本", r"C:\Users\LENOVO\Desktop\test_pdf.py", "file", "11-07 14:06"),
    ("W1", "试跑输入：长城记 PDF", r"C:\Users\LENOVO\Desktop\长城记_20261107135827.pdf", "file", "11-07 13:58 生成"),
    ("W1", "试跑输出：字符结构 CSV", r"C:\Users\LENOVO\Desktop\长城记_结构.csv", "file", "11-07 14:29 输出"),
    ("W1", "D3 三库判读卡（docx）", r"C:\Users\LENOVO\Desktop\D3GitHub 项目判读卡.docx", "file", "pdfplumber / RapidOCR / instructor"),
    ("W1", "判读卡曾写进 agent-1m/docs（现仅剩快捷方式）", r"C:\Users\LENOVO\AppData\Roaming\Microsoft\Windows\Recent\03_项目判读卡.md.lnk", "gone", "11-07 18:42 打开过，目标 D:\\agent-1m\\docs"),

    # ---- W2：门检 1 时点（11-15）落在这一周 ----
    ("W2", "11-10 ~ 11-16：无本任务证据", "", "blank", "门检 1（约 11-15）未做，如实记为缺失"),

    # ---- W3：门检 2 时点（11-22）落在这一周 ----
    ("W3", "把任务书整份发给 AI 问「老师让我干什么」", r"C:\Users\LENOVO\.workbuddy\projects\d-WorkBuddycunchu-2026-11-21-18-18-39\f5422e83-aa15-4a1c-aead-cc820c91d1a1.jsonl", "file", "11-21 18:19-18:21，唯一一次重读"),
    ("W3", "11-17 ~ 11-23 其余：无本任务证据", "", "blank", "门检 2（约 11-22）未做，如实记为缺失"),

    # ---- W4：集中实现 ----
    ("W4", "git 基本操作练习仓（3 次提交）", r"D:\gitstudy", "git", "11-27 18:46 / 18:49 / 19:39"),
    ("W4", "11-28 提炼任务书要点会话", r"C:\Users\LENOVO\.workbuddy\projects\d-WorkBuddycunchu-2026-11-28-11-05-19\d843737e-2c45-4bd4-afdb-eb1bac9d7724.jsonl", "file", "11-28 11:07-11:20"),
    ("W4", "AIproject 仓库（本仓）", r"D:\AIproject", "git", "11-28 12:13 git init，17:04 首个 commit"),
    ("W4", "本仓第一个源码文件", r"D:\AIproject\src\call_llm.py", "file", "11-28 18:26"),
]

# 对照项：证明「那几天在做别的事」，不构成本任务的进展，只用于说明时间去哪了
OTHERS = [
    ("C-1", "11-12 入党材料 PDF 去水印（另一条线）", r"D:\WorkBuddycunchu\2026-11-12-15-01-05\.workbuddy\memory\2026-11-12.md", "file"),
    ("C-2", "11-14 电源课设报告", r"D:\WorkBuddycunchu\2026-11-14-20-39-39\程控型直流稳压电源 课程设计报告.pdf", "file"),
    ("C-3", "11-15 通信原理作业", r"D:\WorkBuddycunchu\2026-11-14-12-01-37\通信原理_MSK与QPSK_作业答案.html", "file"),
]

CORE_NS = {
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dcterms": "http://purl.org/dc/terms/",
    "dc": "http://purl.org/dc/elements/1.1/",
}


def office_core(path: str) -> dict:
    """从 docx/xlsx 的 docProps/core.xml 读创建/修改时间（不依赖 python-docx）。"""
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("docProps/core.xml")
    except Exception:
        return {}
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return {}
    out = {}
    for key, tag in (("created", "dcterms:created"), ("modified", "dcterms:modified"), ("author", "dc:creator")):
        node = root.find(tag, CORE_NS)
        if node is not None and node.text:
            val = node.text
            if key != "author":
                try:
                    val = datetime.fromisoformat(val.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
                except ValueError:
                    pass
            out[key] = val
    return out


def mtime(path: str):
    try:
        return datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return ""


def sha12(path: str) -> str:
    try:
        if os.path.getsize(path) > 8 * 1024 * 1024:
            return "(>8MB 跳过)"
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:12]
    except OSError:
        return ""


def git_info(path: str) -> str:
    try:
        first = subprocess.run(
            ["git", "-C", path, "log", "--reverse", "--date=format:%Y-%m-%d %H:%M", "--pretty=%h %ad %s"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
        last = subprocess.run(
            ["git", "-C", path, "log", "-1", "--date=format:%Y-%m-%d %H:%M", "--pretty=%h %ad %s"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
        cnt = subprocess.run(
            ["git", "-C", path, "rev-list", "--count", "HEAD"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"(git 调用失败：{exc})"
    lines = (first.stdout or "").strip().splitlines()
    if not lines:
        return "(空仓库)"
    return f"共 {cnt.stdout.strip()} 次提交；首：{lines[0]}；末：{(last.stdout or '').strip()}"


def describe(week, what, path, kind, note):
    if kind == "blank":
        return dict(week=week, what=what, path="", status="—", time="", size="", detail=note, exists=None)
    exists = os.path.exists(path)
    detail_parts = []
    size = ""
    if exists:
        try:
            n = os.path.getsize(path)
            size = "" if not os.path.isfile(path) else (f"{n} B" if n < 1024 else f"{n / 1024:.0f} KB")
        except OSError:
            size = ""
        if kind == "git":
            detail_parts.append(git_info(path))
        elif kind == "file" and path.lower().endswith((".docx", ".xlsx")):
            core = office_core(path)
            created = core.get("created", "")
            if core and created[:4].isdigit() and int(created[:4]) >= 2020:
                detail_parts.append(
                    f"文档内部：创建 {created} / 最后保存 {core.get('modified', '?')} / 作者 {core.get('author', '?')}"
                )
            else:
                detail_parts.append("文档内部属性为模板默认值（不早于 2020 才采信），以文件修改时间为准")
            detail_parts.append(f"sha256 {sha12(path)}")
        else:
            detail_parts.append(f"sha256 {sha12(path)}")
    else:
        if kind == "gone":
            detail_parts.append("目标文件已不存在（11-07 曾打开，见备注）")
        else:
            detail_parts.append("文件不存在")
    if note:
        detail_parts.insert(0, note)
    return dict(
        week=week, what=what, path=path, status="有" if exists else "缺",
        time=mtime(path) if exists else "", size=size,
        detail=" ｜ ".join(detail_parts), exists=exists,
    )


def main(argv):
    as_md = "--md" in argv
    show_all = "--all" in argv
    rows = [describe(*a) for a in ANCHORS]
    if show_all:
        rows += [describe("对照", w, p, k, "另一条线，不计入本任务") for _, w, p, k in OTHERS]

    if as_md:
        print("| 周 | 证据 | 时间戳 | 大小 | 状态 | 说明 |")
        print("|---|---|---|---|---|---|")
        for r in rows:
            what = r["what"] if r["status"] != "—" else f"**{r['what']}**"
            print(f"| {r['week']} | {what} | {r['time'] or '—'} | {r['size'] or '—'} | {r['status']} | {r['detail']} |")
    else:
        for r in rows:
            print(f"[{r['week']}] {r['status']}  {r['what']}")
            if r.get("path"):
                print(f"       路径：{r['path']}")
            print(f"       时间：{r['time'] or '—'}   大小：{r['size'] or '—'}")
            print(f"       详情：{r['detail']}")
            print()

    ok = sum(1 for r in rows if r["exists"])
    miss = sum(1 for r in rows if r["exists"] is False and r["status"] == "缺")
    print(f"—— 合计 {len(rows)} 条：存在 {ok}，缺失 {miss}，空白 {sum(1 for r in rows if r['status'] == '—')} ——")
    print(f"取证时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}（本机时区）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
