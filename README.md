# 设备资料回答问题小系统

从一批格式不统一的设备技术文档里抽取结构化参数（型号 / 参数名 / 数值 / 单位 / 是否有依据），
并对没有原文依据的问题明确拒答，不编造。

当前进度：**第 3 周（D11–D13）已完成**
- 第 1 周：目录骨架、`.gitignore`、`src/call_llm.py`（大模型调用的唯一出口：读 Key / 超时重试 / 写日志 / 强制 JSON）
- 第 2 周：`eval/gold/` 人工标注 + 校验脚本、`eval/questions_v0.csv` 20 题题库、`src/baseline.py` 基线 A/B、`src/extract.py` 抽取管线 v0.2
- 第 3 周：`src/agent.py` 工具循环（≤5 轮、每轮日志、出处锚定）、`src/check.py` 三条自动检查、`docs/07_前后对照.md`（含单变量消融）、`docs/08_失败案例集.md`（21 条 / 四类）

---

## 1. 环境要求

- Python **3.10+**（本项目在 Python 3.12 / Windows 11 上验证通过）
- 一个 OpenAI 兼容接口的 API Key（本项目默认用 DeepSeek）
- 无需 GPU，无需本地模型

## 2. 安装（三条命令）

```bash
git clone <你的仓库地址> AIproject
cd AIproject
python -m venv .venv
```

激活虚拟环境：

```bash
# Windows PowerShell
.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate
```

> 如果 PowerShell 报「无法加载文件 ...Activate.ps1，因为在此系统上禁止运行脚本」，先执行一次
> `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`（只对当前窗口生效，不改系统设置）。
> 或者跳过激活，后面所有命令用 `.venv\Scripts\python.exe` 代替 `python`。

安装依赖：

```bash
pip install -r requirements.txt
```

## 3. 配置 Key（必须做，否则跑不了）

`.env` 里有密钥，**不在仓库里**，所以克隆下来必须自己建一个：

```bash
# Windows
copy .env.example .env
# macOS / Linux
cp .env.example .env
```

然后编辑 `.env`，把 `sk-your-key-here` 换成你自己的 Key：

```ini
DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxx
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
LLM_TIMEOUT=30
LLM_MAX_RETRY=3
```

- Key 不要加引号、不要留空格
- `.env` 已被 `.gitignore` 忽略，**不要提交**
- 换供应商（硅基流动、通义等）只改 `DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL`，代码不用动

## 4. 跑起来

### 4.1 离线自检（不联网、不花钱）

```bash
python src/call_llm.py --selftest
```

预期输出 `自检完成：5/5 通过`。它检查的是 JSON 清洗与解析逻辑：带 ```json 围栏、前后有废话、纯文本、空返回。

### 4.2 单条调用

```bash
python src/call_llm.py "从这句话里提取设备型号：ABC-100 工作温度 -20~60℃"
```

预期输出：

```json
{
  "device_model": "ABC-100",
  "parameter": "工作温度",
  "value": "-20~60",
  "unit": "℃",
  "found": true
}
```

### 4.3 批量跑 + 出评测文件

```bash
python src/call_llm.py --batch tests/prompts.txt --out eval/run_v01.json
```

预期输出末尾两行：

```
结果已写入: eval/run_v01.json
解析成功 10/10 (100%)
```

## 5. 输出字段定义

| 字段 | 类型 | 含义 |
|---|---|---|
| `device_model` | string | 设备型号，原文没提到则为空 |
| `parameter` | string | 参数名，如 工作温度 / 额定电压 / 防护等级 |
| `value` | string | 数值或范围，保持原文写法（如 `-20~60`） |
| `unit` | string | 单位，如 `℃` / `V` / `IP65` |
| `found` | bool | 原文是否有依据。**`false` 表示拒答，不是失败** |

`found=false` 是拒答机制的判定依据：文档里没有的信息一律留空并置 `false`，不允许编造。

## 6. 实测数字（可复现）

| 指标 | 结果 | 日期 | 怎么复算 |
|---|---|---|---|
| 解析成功率（10 句） | **10/10（100%）** | 2026-11-28 | 跑 4.3，看 `eval/run_v01.json` 的 `meta.parse_rate` |

> 口径说明：这里测的是**能否解析出合法 JSON**（格式层面），不是**抽出来的值对不对**（内容层面）。
> 后者要等 D7 定完 6 个字段、人工标注标准答案后才能测，见第 2 周。

`eval/run_v01.json` 的 `meta` 段：

```json
{
  "model": "deepseek-chat",
  "total": 10,
  "parsed_ok": 10,
  "parse_rate": 100.0,
  "generated_at": "2026-11-28 21:16:11"
}
```

## 7. D7 人工标注表与校验

`eval/gold/` 是后续所有指标的**评分基准**：3 份文档 × 6 个字段的标准答案，每行都带原文出处。

```bash
python src/check_gold.py --source-dir data/raw
```

脚本会检查六件事，任一不满足就 FAIL：字段是否齐全、`page` 是否正整数、`value` 能否在 `evidence` 里找到、
`evidence` 是否真出现在原文该页、有无重复行、每份文档有效行与拒答行够不够。

当前结果：

| 文档 | 有效标注 | 拒答 |
|---|---|---|
| `doc1_scan.pdf`（扫描件，无文字层） | 6 | 1 |
| `doc2_text.pdf`（文本版） | 7 | 1 |
| `doc3_docx.docx`（Word 表格） | 7 | 1 |

标注口径（字段定义、7 条规则、为什么 `value` 不写 `±15%`）见 `eval/gold/README.md`。
`doc1_scan.pdf` 无文字层，脚本只能给 WARN，那 6 行需人工对着图核对。

## 8. D8 基线评测

题库 `eval/questions_v0.csv`（20 题：17 有道答案 + 3 道文档里没有），两组跑法对比：

```bash
python src/baseline.py --mode A        # 裸问，不给文档
python src/baseline.py --mode B        # 给该文档全文 + 问题
python src/baseline.py --mode all      # 两组一起跑
python src/baseline.py --mode all --rejudge   # 只按当前判分规则重算，不调接口
```

当前结果（`temperature=0`，判定口径见 `docs/D8_基线评测卡.md`）：

| 指标 | 基线 A（裸问） | 基线 B（给全文） |
|---|---|---|
| 值准确率 | 29.4%（5/17） | 94.1%（16/17） |
| 出处正确率 | 0.0% | 100.0% |
| 拒答正确率 | 33.3%（1/3） | 100.0%（3/3） |
| 编造条数 | 2 | 0 |

B 组的 94.1% 是**上限参照**，不是 D10 要超过的目标——它的四个前提（页标记由人加、扫描件由人转录、文档仅 2 页、每题重发全文）在真实场景里都不成立。详见评测卡第 5 节。

## 9. D10 抽取管线 v0.2

一条命令跑完 20 题，每题输出「值 + 原文证据 + 页码」，**证据在原文里找不到就拒答**：

```bash
python src/extract.py                 # 正式跑，写 eval/run_v02.json
python src/extract.py --limit 3       # 只跑前 3 题（调试）
python src/extract.py --parse-only    # 只看文档解析，不发请求
python src/extract.py --selftest      # 闸门自测，不发请求
python src/extract.py --rejudge       # 不调接口，按当前规则重算
```

当前结果（判分函数直接复用 `src/baseline.py`，与 A/B 同一把尺子）：

| 指标 | 基线 A | 基线 B | v0.2 |
|---|---|---|---|
| 值准确率 | 29.4% | 94.1% | **94.1%（16/17）** |
| 出处正确率 | 0.0% | 100.0% | **100.0%（17/17）** |
| 拒答正确率 | 33.3% | 100.0% | **100.0%（3/3）** |
| 编造 | 2 条 | 0 条 | **0 条** |

三件事必须一起说清楚：

1. **94.1% 不是「超过基线」**，是和 B 组打平（差 0 题）。B 组的前提是本批文档只有 1~2 页、页标记由人加、扫描件由人转录；v0.2 去掉的是「整篇塞上下文」这个前提，不是数字。
2. **唯一错的那题是判断题**（Q08「-40℃ 能存放吗」），值抄对了、证据引对了、结论答反了。同一提示词重跑 3 次得 94.1% / 94.1% / 100%——`temperature=0` 不等于确定性，数字应报区间。
3. **没有 OCR 会掉到 64.7%**：`doc1_scan.pdf` 是扫描件，正式结果用了人工转录兜底；`--no-scan-fallback` 实测值是 64.7%（11/17），5 道题按 `no_pages` 拒答。

数字、闸门命中、三次重跑与全部局限见 `docs/D10_抽取管线v0.2.md`；逐题原始输出在 `eval/run_v02.json`。

## 10. D11 Agent v1（工具循环）

和 D10 的区别不是「多写了个函数」，是**谁决定下一步**：D10 的流程写死在代码里，Agent 的流程写在模型每一轮的输出里。

```bash
python src/agent.py                                   # 20 题 → eval/run_v1.json
python src/agent.py --qids Q03,Q08,Q11,Q13,Q18 --show-trace   # 现场演示 5 题，打印每轮决策
python src/agent.py --selftest                        # 循环机制自测（假模型，不发请求）
python src/check.py eval/run_v1.json                  # 三条自动检查
```

四个工具：`list_docs`（有哪些文档）、`search`（跨文档页级检索）、`read`（整页原文）、`extract`（调 D10 的抽取 + 证据闸门）。六个动作：上面四个 + `answer` / `refuse`。每轮一个 JSON，最多 5 轮。

出处回传的做法：模型在 `answer` 里报的页码只当参考，**结果里写的是证据锚定出来的页**；锚不上就不收口，把原因回给模型让它重查——这是循环真正有用的地方。

| 指标 | 基线 A | 基线 B | v0.2 | **v1** |
|---|---|---|---|---|
| 值准确率 | 29.4% | 94.1% | 94.1% | **100%（17/17）** |
| 出处正确率 | 0.0% | 100.0% | 100.0% | **100%（17/17）** |
| 拒答正确率 | 33.3% | 100.0% | 100.0% | **100%（3/3）** |

三条必须一起说的：

1. **100% 不是抽取变强了**：`extract` 工具就是 D10 那条管线。增量在路由（自己认文档）、多轮纠错（出处错了能重来）、以及答案是一句完整的话。
2. **答案变长本身占便宜**：19.8 字 vs v0.2 的 10.1 字。Q08 在 v0.2 里输出 `不可以，-40℃ ～ 85℃` 被判错，在 v1 里输出 `可以。-40℃ 在存储温度范围内……` 被判对——证据两边都对，差别在有没有把结论说出来。
3. **代价是 7.4 倍输入**：单题累计 6,772 字符 vs v0.2 的 915。每轮都重发全部历史。

细节、Q13 的完整 trace、`check.py` 坏样本验证见 `docs/D11_Agent_v1.md`。

## 11. D12 前后对照 / D13 失败案例

两份文档：

- `docs/07_前后对照.md`：v0.2 → v1 每个指标变化指向哪次改动
- `docs/08_失败案例集.md`：21 条失败，四类（没检索到 5 / 检索到答错 8 / 格式错 6 / 编造 2）

```bash
python src/agent.py --ablate conclusion --out eval/run_v1_ablate_conclusion.json  # 单变量消融
python src/agent.py --questions eval/probes_v1.csv --out eval/run_probe_v1.json    # 题库外探针 10 题
python src/collect_failures.py --detail                                            # 从结果 JSON 筛失败候选
```

三条结论，看到 100% 时要一起说：

1. **100% 不是提升。** +5.9pp 就是 Q08 一题，而 v0.2 三次跑是 94.1 / 94.1 / 100——v1 的 100 落在 v0.2 自己的波动区间里。
2. **消融否掉了最直觉的解释。** 删掉「同时给出结论和数值」那条提示词（diff 只有 1 行），20 题仍然 100%。真正变的是「先读整页再整句作答」这个框架差异，样本 4 次，不够下结论。
3. **题库外才有真失败。** 20 题 v1 全对，加 10 道探针立刻挖出 2 条：跨文档答案只回传 1 条出处（P03）、算术题只抄不算（P07）。0 失败是题库的属性，不是系统的属性。

## 12. 目录结构

```
AIproject/
├─ src/
│  ├─ call_llm.py      大模型调用的唯一出口
│  ├─ check_gold.py    D7 标注表校验脚本
│  ├─ baseline.py      D8 基线评测（A/B 两组 + 判分）
│  ├─ extract.py       D10 抽取管线 v0.2（解析→检索→抽取→证据闸门→判分）
│  ├─ agent.py         D11 Agent v1（工具循环 ≤5 轮 + 出处锚定）
│  ├─ check.py         D11 三条自动检查（JSON 合法/字段齐/页码在范围）
│  └─ collect_failures.py  D13 从结果 JSON 筛失败候选（只筛不分类）
├─ eval/
│  ├─ run_v01.json     D6 批量跑分结果
│  ├─ questions_v0.csv D9 二十题测试集
│  ├─ context/         扫描件的人工转录（B 组上下文 / 扫描件兜底）
│  ├─ baseline_A.json  基线 A 逐题结果
│  ├─ baseline_B.json  基线 B 逐题结果
│  ├─ run_v02.json     D10 正式结果（逐题值/证据/页码/闸门）
│  ├─ run_v02_summary.md   D10 自动生成的指标表
│  ├─ run_v02_rep2/3.json  D10 重跑波动（Q08 极性翻转）
│  ├─ run_v02_no_transcript.json  关掉扫描件兜底的对照
│  ├─ run_v1.json      D11 20 题结果（含每轮 trace）
│  ├─ run_v1_rep2.json     D11 重跑（看稳定性）
│  ├─ run_v1_ablate_conclusion.json  D12 消融：删掉「同时给出结论和数值」
│  ├─ run_agent_5q.json    D11 现场演示的 5 题
│  ├─ probes_v1.csv    D13 题库外探针 10 题（不计入三指标）
│  ├─ run_probe_v1.json    D13 探针结果
│  └─ gold/            D7 标准答案（D7_gold.csv + 标注规则）
├─ tests/prompts.txt   10 句设备领域测试题
├─ data/
│  ├─ README.md        数据目录规则
│  └─ raw/             D7 用的三份自制样例文档（其余文件被 ignore）
├─ tools/              样例文档生成脚本
├─ docs/               交付物文档（D2 问题定义卡、D3 判读卡、D8 基线评测卡、D10 管线说明、
│                      D11 Agent 说明、07_前后对照、08_失败案例集…）
├─ logs/               运行日志（不进仓库）
├─ requirements.txt    依赖清单
├─ .env.example        Key 配置模板
├─ .gitattributes      二进制文件不做换行转换
└─ prompt_log.md       AI 使用记录（全程 ≥30 条）
```

## 13. 设计要点

**为什么 Key 从环境变量读？** 写死在代码里，一次 push 就泄露，泄露等于替别人付钱。

**为什么区分可重试与不可重试错误？** 超时、限流（429）、服务端 5xx 值得重试，退避 1s→2s→4s；
401（Key 错）、400（请求格式错）重试一百次也是失败，直接放弃并报原因，不浪费时间。

**为什么要清洗模型输出？** 模型经常包 ```json 围栏、前面加「好的，以下是结果：」。
`clean_json_text()` 去围栏并截取第一个 `{` 到最后一个 `}`，解析失败再让模型自我修复一次，
仍失败就连原文一起记进结果文件（`ok=false`），不吞掉、不崩掉。

**为什么每次都写日志？** 第 3 周要回答「指标为什么涨」，靠的是 `logs/call_llm.log` 里的
时间、耗时、尝试次数、错误原因，而不是回忆。

## 14. 常见问题

| 现象 | 原因与处理 |
|---|---|
| `未找到可用的 API Key` | 没建 `.env`，或 Key 还是占位符 `sk-your-key-here` |
| `401 Authentication Fails` | Key 复制错了（多空格 / 少字符 / 已被删除），重新创建 |
| `402 Insufficient Balance` | 账户余额不足，去控制台充值 |
| `ModuleNotFoundError: No module named 'openai'` | 没装依赖，或没激活虚拟环境 |
| `UnicodeDecodeError: 'gbk' codec can't decode` | Windows 下 pip 按 GBK 读文件，文件里不能有中文注释。本项目 `requirements.txt` 已全英文 |
| 输出被截断 / 只返回半截 JSON | 调大 `.env` 里的 `LLM_TIMEOUT`，或减少单次输入长度 |

## 15. 安全约定

- API Key 只存在于本地 `.env`，不进仓库、不外发、不共用
- `data/` 下的真实文档不进公网仓库
- 日志只记录问题与耗时，不记录 Key
