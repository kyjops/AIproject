# 设备资料问答系统（doc-QA）

把一批格式不统一的设备技术文档（扫描 PDF / 文本 PDF / Word）变成**可核查的问答**：
答案带原文出处（文件名 + 页码），原文没有依据就明确拒答，不编造。

| 能做什么 | 做不到什么 |
|---|---|
| 从 1~2 页的设备说明书里抽参数，给出值 + 证据 + 页码 | 跨很多页的长手册（现在只在 3 份 1~2 页的样例上验过） |
| 扫描件配人工转录后可用；不配就明确说"读不了" | 真正的 OCR（还没接） |
| 自己判断该查哪份文档（4 个工具、最多 5 轮） | 跨文档算术（kg 与 g 混着问"相差多少"，它只比较、不换算） |
| 问文档里没有的参数时拒答，并说清查过哪些页 | 跨两份文档的问题只回传一条出处 |

**验证环境**：Python 3.11.4 与 3.13.14 / Windows 11（2026-11-29 两次干净环境实测）。macOS / Linux 未实测，见 `docs/09_换机实测卡点.md`。

---

## 五分钟跑通一道题

克隆下来照着敲，六步，一步不缺：

```bash
# 1 装环境
git clone https://github.com/kyjops/AIproject.git
cd AIproject
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt   # macOS/Linux: .venv/bin/python

# 2 配 Key
copy .env.example .env        # macOS/Linux: cp .env.example .env
#   然后用记事本打开 .env，把 sk-your-key-here 换成你的 Key

# 3 数据已经在库里（data/raw 三份样例文档），这一步不用做

# 4 跑单题
.venv\Scripts\python.exe src/agent.py --qids Q01

# 5 跑批量（20 题，约 1 分钟）
.venv\Scripts\python.exe src/agent.py

# 6 看结果
type eval\run_v1_summary.md   # macOS/Linux: cat eval/run_v1_summary.md
```

**第 4 步的预期输出**（2026-11-29 实跑）：

```
[01/1] Q01 ABC-200 变频器的输入电压是多少？
    → answer  correct        轮数 3 | 三相 380V AC ±15%，频率 50Hz / 60Hz | doc1_scan.pdf p1
```

`answer` 是收口方式，`correct` 是判分结果，`轮数 3` 是模型自己走了 3 步，最后那一段就是**出处**。

> 没有 Key 也能验两步：`src/call_llm.py --selftest`（JSON 解析自检）和 `src/agent.py --selftest`（循环机制自检，用假模型），两者都不联网。

---

## 第 1 步 · 装环境

要求：**Python 3.10+**（实测 3.11.4 与 3.13.14 均通过）、一个 OpenAI 兼容接口的 Key（默认 DeepSeek）、不需要 GPU。

```bash
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt        # Windows
.venv/bin/python -m pip install -r requirements.txt                # macOS / Linux
```

也可以先激活虚拟环境（`Activate.ps1` / `source .venv/bin/activate`），后面就能直接写 `python`。
PowerShell 若报「禁止运行脚本」，执行一次 `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`（只对当前窗口生效）。

依赖分两档：

| 文件 | 装什么 | 什么时候用 |
|---|---|---|
| `requirements.txt` | 6 个直接依赖，全部 `==` 锁版本 | 日常 |
| `requirements.lock.txt` | `pip freeze` 全量快照（含传递依赖） | 要跟我的数字逐位对齐时 |

## 第 2 步 · 配 Key

`.env` 里有密钥，**不在仓库里**，克隆下来必须自己建：

```bash
copy .env.example .env        # Windows
cp .env.example .env          # macOS / Linux
```

编辑 `.env`：

```ini
DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxx
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
LLM_TIMEOUT=30
LLM_MAX_RETRY=3
```

- Key 不加引号、不留空格；`.env` 已被 `.gitignore` 忽略，**不要提交**
- 换供应商（硅基流动、通义等）只改 `DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL`，代码不用动
- 所有对模型的调用只走 `src/call_llm.py` 一个出口，Key 不会被别的脚本重复读

## 第 3 步 · 放数据

仓库自带三份**自制样例文档**（不是任何厂商的正式手册，文件里也这么写），够跑通全部流程：

| 文件 | 类型 | 页数 | 特点 |
|---|---|---|---|
| `data/raw/doc1_scan.pdf` | 扫描件（图片） | 1 | pdfplumber 抽出 **0 个字符**，靠人工转录 `eval/context/doc1_scan_p1.txt` 兜底 |
| `data/raw/doc2_text.pdf` | 文本版 PDF | 2 | 有文字层，带页码标记 |
| `data/raw/doc3_docx.docx` | Word | 1（约定） | 参数在表格里；docx 无分页，页码统一记 1 |

**换成自己的文档**：

1. 把 PDF / docx 放进 `data/raw/`
2. 若是扫描件，按页人工转录成 `eval/context/<文档名>_p<页码>.txt`（格式照抄现有那份，第一行写 `# 人工转录：...`）
3. 在 `eval/questions_v0.csv` 里加题：`qid,doc_id,page,parameter,question,gold_answer,evidence,answerable,difficulty,note`
   - `doc_id` 用**不含扩展名**的文件名，如 `doc2_text`
   - `answerable` 只能是 `有答案` 或 `拒答`
4. 先验标注：`python src/check_gold.py --source-dir data/raw`

> `data/*` 默认被 `.gitignore` 挡住，只有这三份样例和 `data/README.md` 例外。放自己的文档不会误提交。

## 第 4 步 · 跑单题

> 【先看这一条】下面命令里的 `python` 都假设**虚拟环境已激活**。没激活就在前面加 `.venv\Scripts\`（Windows）或 `.venv/bin/`（macOS/Linux），否则会报 `缺少依赖 openai`。

三个层级，按需要选：

```bash
# 最底层：一次 LLM 调用（验证 Key 通不通）
python src/call_llm.py "从这句话里提取设备型号：ABC-100 工作温度 -20~60℃"

# 中间层：一条固定流水线，只抽值不算（D10）
python src/extract.py --limit 3

# 完整：Agent 自己决定查哪份文档、查几轮（D11）
python src/agent.py --qids Q01                 # 跑 1 题
python src/agent.py --qids Q03,Q08,Q13 --show-trace   # 跑 3 题并打印每一轮决策
```

`--show-trace` 打印的是模型的每一步，现场演示用它最直观：

```
r1 list_docs({}) → {"docs": [...三份文档...]}
r2 search({"query": "输入电压"}) → {"hits": [{"doc_id": "doc1_scan", "page": 1, "score": 11.2, ...}]}
r3 read({"doc_id": "doc1_scan", "page": 1}) → {"page": 1, "text": "ABC-200 通用变频器 使用说明书..."}
→ answer  correct  轮数 3 | 三相 380V AC ±15%... | doc1_scan.pdf p1
```

> 只跑部分题时结果写到 `eval/run_v1_demo.json`，**不会覆盖** `eval/run_v1.json` 里的正式数字。

## 第 5 步 · 跑批量

```bash
python src/agent.py                      # 20 题 → eval/run_v1.json + run_v1_summary.md（约 1 分钟）
python src/extract.py                    # 20 题走固定流水线 → eval/run_v02.json
python src/baseline.py --mode all        # 基线 A/B 两组 → baseline_A.json / baseline_B.json
python src/check_gold.py --source-dir data/raw   # 校验人工标注表
```

跑 D15 的 30 题（换题库，结果写到新文件，不动 20 题的正式结果）：

```bash
python tools/build_testset_v1.py                                  # 生成 eval/testset_v1.csv
python src/check_testset.py                                       # 校验题库
python src/baseline.py --questions eval/testset_v1.csv --tag 30   # 基线 A/B 在 30 题上重跑
python src/agent.py --questions eval/testset_v1.csv --out eval/run_v1_30q.json
python src/analyze_testset.py --md eval/report_30q_stats.md        # 分层分析
```

门检要「随机抽 5 题现场跑」时用这条（固定种子，任何人跑抽到同一批）：

```bash
python src/agent.py --questions eval/testset_v1.csv --sample 5 --out eval/run_30q_sample5.json --show-trace
```

（写成一行：Windows 的 cmd 不认 `\` 续行，照抄多行会报错。）

每个脚本都能单独跑，互不依赖；**只有 `src/agent.py` 无参数运行会覆盖正式结果**，其余都有各自的输出文件。

> 【跑完 `git status` 会变脏，这是正常的】全量跑会重写 `eval/run_v1.json` 和 `eval/run_v1_summary.md`。
> `temperature=0` 不等于逐字复现，答案措辞会变（实测 20 题里 3 题措辞不同），文件就会显示为已修改。
> **判定和出处不会变**（实测 20/20 一致）。想恢复成仓库里的版本：
>
> ```bash
> git checkout -- eval/run_v1.json eval/run_v1_summary.md
> ```
>
> 单题跑（`--qids`）写的是 `eval/run_v1_demo.json`，已被 `.gitignore` 忽略，不会弄脏工作区。

## 第 6 步 · 看结果

三个地方，按「想确认什么」选：

**① 想一眼看数字** → `eval/run_v1_summary.md`（自动生成，与 JSON 同源）

```markdown
| 指标 | 基线 A | 基线 B | v0.2 管线 | **Agent v1** |
| 值准确率 | 29.4% | 94.1% | 94.1% | **100.0%**（17/17） |
| 出处正确率 | 0.0% | 100.0% | 100.0% | **100.0%**（17/17） |
| 拒答正确率 | 33.3% | 100.0% | 100.0% | **100.0%**（3/3） |
```

**② 想追某一题** → `eval/run_v1.json` 的 `results[]`，每题这些字段：

| 字段 | 含义 |
|---|---|
| `answer` | 最终答案（拒答时为 `资料中未提及`） |
| `citations` | 出处列表：`doc_id` / `file` / `page` / `page_claimed`（模型自报）/ `evidence`（原文逐字） |
| `rounds` | 用了几轮（上限 5） |
| `tools_used` | 依次调了哪些工具 |
| `terminal` | `answer` 或 `refuse` |
| `verdict` | 判分：`correct` / `wrong` / `partial` / `over_refusal` / `hallucination` |
| `trace` | 每一轮的完整决策与工具返回（调试就看这个） |

**③ 想确认结果没坏** → 三条自动检查

```bash
python src/check.py eval/run_v1.json
```

```
=== eval/run_v1.json   20 题 ===
  [PASS] 1 JSON 合法
  [PASS] 2 字段齐
  [PASS] 3 页码在范围内
结论：三条全过
```

第三条检查能抓真问题：模型说「见第 7 页」而文档只有 2 页，会当场 FAIL 并退出码 1。

---

## 现在到底准不准（数字 + 怎么读）

30 题测试集（`eval/testset_v1.csv`，老 20 题 + 新 10 题），三套系统同一张卷子：

| 指标 | 基线 A（裸问） | 基线 B（给全文） | Agent v1 |
|---|---|---|---|
| 值准确率 | 34.6%（9/26） | 96.2%（25/26） | **100%（26/26）** |
| 出处正确率 | 0.0% | 100.0% | **100%（26/26）** |
| 拒答正确率 | 50.0%（2/4） | 100.0% | **100%（4/4）** |
| 编造 | 2 条 | 0 | 0 |
| 过度拒答 | 5 条 | 0 | 0 |
| 单题输入字符 | — | 全文 | 6,922 |
| 单题调用次数 | 1 | 1 | 3.57 |

老 20 题子集仍与 D8 一致（A 29.4% / B 94.1% / v1 100%）——扩题库没有改坏原题，两套数字可比。

**这几条要一起读，挑一个看就会读错：**

1. **100% 里真正有价值的是 17 道题。** 按「不给文档能不能答对」分层：9 道题基线 A 也答对（靠常识蒙得出来），Agent 答对不算证据；剩下 17 道基线 A **一道都没对**（0/17），Agent **全对**（17/17）。这 17 道必须打开文档才能答，才是检索能力的证据。
2. **新加的 10 道题没有压出失败，而且平均轮数还降了**（3.40 vs 老题 3.65）。它们难在「去哪儿找」（4 道表格备注列、1 道第 2 页、1 道算术），不难在「找到后怎么想」。题库变难 ≠ 系统被验证，详见 `docs/10_评测报告.md` 第 6 节。
3. **出处 100% 仍未真正被考验。** 30 题里只有 1 道答案在第 2 页，其余全在第 1 页；Agent 自报页与锚定页 0 次不一致，锚定逻辑一次也没纠正过。
4. **数字带「扫描件有人工转录」前提。** 关掉兜底（`--no-scan-fallback`）实测掉到 64.7%，doc1 的题全按「文档不可读」拒答。报数字时必须同时报这个。

题库外还有 10 道探针（`eval/probes_v1.csv`），8 道有答案里对 7 道，暴露出「跨文档只回传一条出处」「跨文档算术只抄不算」两个真问题——见 `docs/08_失败案例集.md`。

## 已知限制

按「会不会咬到使用者」排序，前三条是必须知道的：

| # | 限制 | 具体表现 | 绕过办法 |
|---|---|---|---|
| 1 | **没有 OCR** | 扫描件抽出 0 字符，只能靠人工转录兜底；不转录则该文档的题全按「不可读」拒答，实测 64.7% | 用 `data/raw` 里的文本版 PDF，或自己转录 `eval/context/*.txt` |
| 2 | **题库仍太窄，指标虚高** | 30 题里 29 道落在第 1 页；多数问句直接含文档里的参数名；文档只有 1~2 页；新加的 10 道难题没压出一次失败 | 换自己的文档、换 5 页以上的手册再看一次，数字一定会掉 |
| 3 | **出处机制没被验证** | 30 题里只有 1 道在第 2 页，26 道题 0 次触发锚定纠正 | 用答案在第 2 页之后、且页数多的文档测 |
| 4 | 跨文档算术答不了 | 问「两份重量相差多少」，答案老实说「0.45kg 与 120g 单位不同，无法直接相减」；单文档的 7.5A×150% 能算对 | 自己算，或后续加 `calc` 工具 |
| 5 | 跨文档答案只回传一条出处 | 答案同时给两份文档的值，`citations` 只有一条，`check.py` 抓不到 | 逐条人工核对 `citations` |
| 6 | 判断题靠框架运气 | Q08「-40℃ 能存放吗」在 v0.2 里 6 次错 5 次，v1 里 4 次全对，但原因是「先读整页再整句作答」，不是针对性修复 | 看到「能不能 / 是否」类问题，明确要求它把结论单独说出来 |
| 7 | 成本 7.4 倍 | 每轮重发全部历史，单题 6,772 字符、3.5 次调用、约 3.5 秒 | 减少轮数（`--max-rounds 3`）或只跑必要题 |
| 8 | 判分有单位盲区 | `numbers()` 只比数字不比单位，`7.5 kW` 会命中 gold 里的 `7.5A` | 关键题人工核对 `verdict` |
| 9 | **旋转文字读出来是倒序** | pdfplumber 0.11.11 按 `top` 升序拼字，逆时针 90° 的文字顺序被读反（`CCW90` → `09WCC`），顺时针 90° 正常；`char_dir_rotated` 只能二选一，同一页两种方向无法同时读对 | 侧排 / 竖排页先转成正常朝向再抽；复现已提上游 [pdfplumber#1445](https://github.com/jsvine/pdfplumber/issues/1445)，本地脚本 `tools/repro_upstream_pdfplumber_rotated.py` |

每条限制的原始证据在 `docs/08_失败案例集.md`；未闭环的已转成 6 条待办（T1–T6）。

## 换一台机器怎么走

先在**空目录**克隆，按上面「五分钟」敲一遍。已知的三类翻车点：

1. **路径分隔符**：README 里 Windows 用 `\`、macOS/Linux 用 `/`；代码内全部 `pathlib`，不用手动改
2. **换行符**：`.gitattributes` 已把 `*.pdf/*.docx/*.xlsx/*.png/*.jpg` 标成 binary，不会被 CRLF 破坏
3. **Python 版本**：3.10 以下会因 `tuple[list[int], dict]` 这类类型标注报语法错

实测记录（含我这次踩到的每一个坑）在 `docs/09_换机实测卡点.md`。结论先给：**空目录克隆 + 全新 venv（Python 3.13.14）+ 照 README 敲，一步没改代码就跑通了单题和 20 题批量，三项指标与 README 表格一致**；发现 4 个卡点，都已修在 v1.1。

## 目录结构

```
AIproject/
├─ src/
│  ├─ call_llm.py        大模型调用的唯一出口（读 Key / 超时重试 / 强制 JSON / 日志）
│  ├─ baseline.py        D8 基线 A/B + 判分函数（judge_value 被后面所有脚本复用）
│  ├─ extract.py         D10 固定流水线 v0.2（解析→检索→抽取→证据闸门→判分）
│  ├─ agent.py           D11 Agent v1（4 工具 + 6 动作 + 最多 5 轮 + 出处锚定）
│  ├─ check.py           D11 三条自动检查（JSON 合法 / 字段齐 / 页码在范围）
│  ├─ check_gold.py      D7 标注表校验
│  ├─ check_testset.py   D15 题库校验（证据位置 / 推导题豁免 / 每文档配额）
│  ├─ analyze_testset.py D15 分层分析（可蒙题 / 依赖文档题 / 出处 / 成本）
│  ├─ collect_failures.py D13 从结果 JSON 筛失败候选（只筛不分类）
│  └─ check_prompt_log.py D17 检查 prompt_log.md 是否 ≥30 条且四栏齐全
├─ eval/
│  ├─ questions_v0.csv   20 题题库（D9，17 有答案 + 3 拒答）
│  ├─ testset_v1.csv     30 题题库（D15，老 20 + 新 10，含 batch / derived）
│  ├─ probes_v1.csv      题库外探针 10 题（不计入三指标）
│  ├─ gold/              D7 人工标注（D7_gold.csv + 标注规则）
│  ├─ context/           扫描件的人工转录（B 组上下文 / 扫描件兜底）
│  ├─ run_v1.json        Agent v1 正式结果（含每轮 trace）
│  ├─ run_v1_summary.md  Agent v1 指标表（自动生成）
│  ├─ run_v02.json       D10 正式结果
│  ├─ baseline_A/B.json  基线 A/B 逐题结果（20 题）
│  ├─ baseline_A_30.json / baseline_B_30.json  30 题基线
│  ├─ run_v1_30q.json    Agent 在 30 题上的结果
│  ├─ run_30q_sample5.json  门检「随机抽 5 题」的演示结果
│  ├─ report_30q_stats.md   D15 分层分析（自动生成）
│  └─ run_v02_no_transcript.json  关掉扫描件兜底的对照（64.7%）
├─ data/
│  ├─ README.md          数据目录规则
│  └─ raw/               三份自制样例文档
├─ docs/                 交付物文档（见下）
├─ tools/
│  ├─ make_sample_docs.py   重新生成样例文档
│  ├─ build_testset_v1.py   D15 生成 30 题题库
│  └─ repro_upstream_pdfplumber_rotated.py  D4 给 pdfplumber 提 issue 的最小复现（不属管线）
├─ logs/                 运行日志（不进仓库）
├─ requirements.txt      直接依赖（锁版本）
├─ requirements.lock.txt 完整环境快照
├─ .env.example          Key 配置模板
├─ .gitattributes        二进制文件不做换行转换
└─ prompt_log.md         AI 使用记录
```

文档索引：

| 文件 | 内容 |
|---|---|
| `docs/D2_问题定义卡.md` | 六栏（场景 / 输入 / 输出 / 成功判据 / 边界 / 红线），后面所有口径的源头 |
| `docs/D8_基线评测卡.md` | 基线 A/B 的判定口径与结果 |
| `docs/D10_抽取管线v0.2.md` | 六步流程、七条拒答闸门、三指标、局限 |
| `docs/D11_Agent_v1.md` | 工具循环、Q13 五轮 trace、与 D10 的区别 |
| `docs/07_前后对照.md` | v0.2 → v1 每个变化指向哪次改动（含消融实验） |
| `docs/08_失败案例集.md` | 21 条失败，四类，每条含根因与防复发 |
| `docs/09_换机实测卡点.md` | 干净环境实测记录 |
| `docs/10_评测报告.md` | 30 题：基线 / 现在 / 变化 / 口径 + 价值账 + 新题为何没压出失败 |
| `docs/D16_复盘.md` | 一页复盘：三件白做 / 三件最值，每条带证据；含 10 页演示的存放与换肤说明 |
| `docs/D16项目演示/D16项目演示.pptx` | 10 页演示（自制版式，待换组内模板）：问题 / 现场命令 / 结果 / 分层 / 代价 / 限制 / 复盘 / 交接 |
| `docs/D4_issue草稿.md` | 先搜后提的搜索记录 + 可直接提交的 issue 正文 + 维护者回复记录 |
| `docs/D5_工具使用记录.md` | 两个工具版本与自检 + 三个动作（抓错 / 改一处 / 改坏回滚）的实跑记录 |
| `docs/11_任务书核对表.md` | 18 项 / 五条验收动作 / 两道门检逐条对账，标出还差什么、断在哪 |
| `docs/整改01_门检1真实调用记录.md` | 2026-12-02 干净克隆 + 全新 venv 的真实 API 调用证据（机器 / Python / 日期 / 日志 / 结果文件） |
| `docs/整改02_校验脚本缺依赖漏洞修复.md` | 缺 pdfplumber / python-docx 时原本静默报「通过」，改为退出码 2 硬失败 |
| `eval/gold/README.md` | 标注口径（6 字段定义、7 条规则） |

## 常见问题

**Q：`pip install` 报 `UnicodeDecodeError: 'gbk' codec can't decode`**
`requirements.txt` 里有中文注释，老版本 pip 在 Windows 上按 GBK 解码会崩。本项目已把注释改成英文并锁版本；若仍有问题，用 `pip install -r requirements.txt --encoding utf-8`。

**Q：`git status` 里 `.venv/` 一直冒出来**
`.gitignore` 里已有 `.venv/`。若仍出现，检查是不是在子目录里又建了一个虚拟环境。

**Q：Publish 一直转圈 / `CONNECT tunnel failed, response 502`**
本机若开了游戏加速器（会改 hosts），GitHub 的 TLS 会走到代理证书上。两个办法：关加速器；或 `git config --global http.sslBackend openssl` + 指定合并了本地根证书的 `http.sslCAInfo`。

**Q：`python` 命令报找不到**
虚拟环境没激活。直接写全路径：`.venv\Scripts\python.exe`（Windows）/ `.venv/bin/python`（macOS/Linux）。

**Q：跑出来数字和 README 不一样**
`temperature=0` 不等于确定性。同一提示词重跑，值准确率会在这几个点之间抖（实测 94.1 / 94.1 / 100）。差 1 题属于正常，差 3 题以上才说明环境或文档变了。

**Q：为什么 `doc1_scan.pdf` 能答出来？**
它是扫描件，抽出 0 字符。`src/extract.py` 的 `load_corpus` 发现 `needs_ocr` 时会去读 `eval/context/doc1_scan_p1.txt`（人工转录）。这正是「已知限制 1」，不是 OCR。

## 安全约定

- Key 只进 `.env`，`.env` 被 `.gitignore` 忽略；`.env.example` 里只有占位符
- 真实设备文档不要提交到公开仓库（`data/*` 已默认忽略，仅三份自制样例例外）
- 日志写 `logs/`，不进仓库
- 所有回答必须带原文出处；找不到依据一律拒答，宁可说「资料中未提及」

---

## 材料索引

仓库里的文档比较多，怕找不到入口，这里列一张表。

| 材料 | 位置 | 看什么 |
|---|---|---|
| 作业完成情况说明（重写稿） | `docs/整改06_作业完成情况说明.md` | 做了什么 / 证据在哪 / 数字是什么，每条带仓库路径；Word 版是同目录的 `.docx` |
| 任务书 18 项对账 | `docs/11_任务书核对表.md` | 哪项交了、哪项没交、哪项打了折扣，逐条对 |
| 投入工时说明 | `docs/整改05_投入工时说明.md` | 63 / 40 / 24.5 三档口径，以及差距原因与补齐排期 |
| 前 3 周留痕 | `docs/整改03_前3周留痕与时间线.md` | 时间线证据、只读取证脚本，以及 W2 为什么空白 |
| 门检① 真实调用 | `docs/整改01_门检1真实调用记录.md` | 干净目录克隆 + 全新 venv 的真实 API 调用日志 |
| 失败案例集 | `docs/08_失败案例集.md` | 21 条四类，每条能点回 `qid` 与来源文件 |
