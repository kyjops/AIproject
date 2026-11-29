# D4 第一个 GitHub issue

> 目标仓库：https://github.com/jsvine/pdfplumber（就是 D3 里 fork 下来跑通的那个）
> **已提交 → #1445**：https://github.com/jsvine/pdfplumber/issues/1445
> 状态：`open` · label `bug` · 0 条回复（核对时间 2026-11-29 16:35，经 GitHub API 查得 `state=open`、`comments=0`）
> 复现脚本：`tools/repro_upstream_pdfplumber_rotated.py`，跑一次就出对照表。

---

## 一、先搜后提：搜了什么、命中什么、为什么还提

| 我用的搜索词（`is:issue`） | 命中 | 判断 |
|---|---|---|
| `rotated text` | #1102（已闭）、#848（**开着**，标 `awaiting-code-or-pdf`）、#1109（开着，feature）、#1160、#845、#392 | 有相关，但没有一条讲「同一页两种旋转方向」 |
| `extract_text reversed` | #1102、#848、#794（RTL 顺序） | 同上 |
| `char_dir_rotated` | 只有 #1102 | 说明这个参数几乎没被单独讨论过 |
| `90 degrees text order` | #848、#90（2018 年，已闭） | #90 是别的问题（`extract_words` 报错） |

**结论：不重复，但要主动引用。** 三条最接近的：

| issue | 它讲的是什么 | 和我这件的差别 |
|---|---|---|
| #848 | 90° 旋转页面 `extract_text()` 出乱码，评论里有人贴了「顺序反了」的例子 | 只有标题和一句描述，**没有代码、没有 PDF**，所以维护者打了 `awaiting-code-or-pdf`。我这件是自包含脚本 + 四种角度对照 |
| #1102 | 表格里 bottom-to-top 表头**位置**错了；维护者回 `vertical_ttb=False` 可解 | 那讲的是「位置」，我这件是「顺序」；而且它给的方案正是我这件要证明不够用的那个开关 |
| #1109 | 维护者自己提的 `autodetect_direction` | 还没实现。我这件正好是它的一个用例 |

这一节的意义：**issue 正文里我写了「我先搜过，最接近的是这三条，差别在哪」**。维护者一眼能看出不是没搜就来问，也不是重复提交。如果他还是判重复，我就把脚本贴到 #848 下面——那段 `awaiting-code-or-pdf` 的标签正缺这个。

---

## 二、要提交的标题

```text
extract_text() reverses +90° rotated text but not −90°, and no single char_dir_rotated value handles both
```

## 三、要提交的正文

正文单独放在 **`docs/D4_issue_body.md`**（单一来源，改动只改那份，避免两处不一致）。结构：

| 段 | 内容 |
|---|---|
| `### Describe the bug` | 一页四种角度、默认输出哪里反了、根因落在行/词拼接而非解析 |
| `### Have you tried repairing the PDF?` | 模板要求回答的一节：不是坏文件，`page.chars` 顺序对；`repair=True` 需 Ghostscript，本机没有，报错原文照贴 |
| `### Environment` | 0.11.11 / Python 3.11.4 / Windows 11 |
| `### Code to reproduce the problem` | 自包含脚本，自己写 PDF，不依赖外部文件 |
| `### PDF file` | 模板要求回答的一节：没有附件可贴，脚本自己生成 |
| `### Expected / Actual behavior` | 两个方向的输出都贴，证明不是「不知道用哪个参数」 |
| `### Related issues` | 先搜后提：主动引用 #848 / #1102 / #1109 并说明差别 |

---

## 四、四段分别对应什么（现场被问就这么答）

| 任务书要求 | 我写了什么 | 一句话解释 |
|---|---|---|
| 环境 | pdfplumber 0.11.11 / Python 3.11.4 / Windows 11 (10.0.26200) | 版本号是我实际装的那个，不是抄的；不同版本默认行为可能不同，缺这行维护者没法判断 |
| 复现步骤 | 一段自包含脚本，自己生成 PDF，不依赖外部文件 | 关键决定：**不用自己的设备手册**（客户资料不能上公网），也让维护者不用下载附件 |
| 期望结果 | 每行按绘制顺序出来，方向按行判定 | 说明「我认为对的是什么」，而不是只说「坏了」 |
| 实际结果 | `CCW90` → `09WCC`；加 `btt` 后 `CW90` → `09WC` | 两个方向的输出都贴，证明不是「我不懂该用哪个参数」，而是**没有参数能同时满足** |

本机实测输出（`python tools/repro_upstream_pdfplumber_rotated.py`）：

```text
pdfplumber 0.11.11 / Python 3.11.4
PDF: repro_rotated.pdf

content stream order (page.chars): ZeroCCW90Flip180CW90
page.extract_text() default    : 'Zero\n09WCC\n081pilF\nCW90'
page.extract_text(char_dir_rotated='btt'): 'Zero\nCCW90\n081pilF\n09WC'

line     angle                        default    btt
-----------------------------------------------------------
Zero     0 deg                        Zero       Zero
CCW90    +90 deg (counter-clockwise)  09WCC      CCW90
Flip180  180 deg                      081pilF    081pilF
CW90     -90 deg (clockwise)          CW90       09WC

只看两条 90 度的行（180 度本身没有唯一正确顺序，不计入）：
  default 读对 1/2
  btt     读对 1/2
```

---

## 五、提交步骤（已完成，留档备查）

**结果：#1445 已提交** — https://github.com/jsvine/pdfplumber/issues/1445

正文单独放在 **`docs/D4_issue_body.md`**（单一来源，只有正文，无外层围栏），提交时是打开它 `Ctrl+A` / `Ctrl+C` 全选粘贴，不用手动挑范围。

实际操作走的六步（留作以后提第二个 issue 的模板）：

1. 打开 https://github.com/jsvine/pdfplumber/issues/new/choose → 选 **Bug report**
2. 标题：复制第二节那一行
3. 正文框里**预填的是模板提示文字**（`*A clear and concise description of what the bug is.*` 那些），要整段换掉：先点进正文框，`Ctrl+A` 全选，`Delete` 清空
4. 打开 `docs/D4_issue_body.md`，`Ctrl+A` 全选 → `Ctrl+C` → 粘进正文框。检查第一行是 `### Describe the bug`、最后一行是 `instead.`
5. 不用管右侧 **Labels**（非协作者没有打标签权限）；实际结果是模板自带 `bug` 标签，提交后自动带上
6. 点右下 **Create** → 地址栏变成 `.../issues/1445`

> 为什么不在自己仓库提：D4 的两项要求「先搜后提」和「维护者能看懂、能复现」都指向第三方维护者，提给自己等于自问自答。自己仓库的 issue 可以另提一条记 T1–T6 待办，但那只能补门检 1 ④ 的字面，不能替代 D4。

## 六、维护者回复记录

（提交后按时间顺序追加：日期 / 谁 / 说了什么 / 我怎么回）

| 日期 | 谁 | 内容 | 我的处理 |
|---|---|---|---|
| 2026-11-29 16:34 | kyjops（我） | 提交 #1445，模板自动带 `bug` 标签，`state=open` | 无需动作 |
| — | — | 截至 2026-11-29 16:35 仍 0 条回复（API `comments=0`） | 不催、不 @、不重复提 |

## 七、如果被回「用 `char_dir_rotated="btt"` 就行」，用这段追评

```text
Thanks — `char_dir_rotated="btt"` does fix the +90° line. But it reverses the −90° line on the same
page: default gives CCW90 -> `09WCC` / CW90 -> `CW90`, while btt gives CCW90 -> `CCW90` / CW90 -> `09WC`.
The setting is per call, so a page containing both directions cannot be extracted correctly either way.

Would deciding the direction per line be acceptable here? That seems to be what #1109 is about, and
this page could serve as a test case for it.
```
