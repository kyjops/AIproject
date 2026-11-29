# D4 第一个 GitHub issue

> 目标仓库：https://github.com/jsvine/pdfplumber（就是 D3 里 fork 下来跑通的那个）
> 状态：**正文已备好，等你点提交**。提交后把链接填到第五节，维护者回复记到第六节。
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

## 三、要提交的正文（整段复制，含代码块）

````markdown
### Describe the bug

On one page I draw the same string four times: 0°, +90° (counter-clockwise), 180°, and −90° (clockwise).
`page.extract_text()` returns:

- the 0° line correctly,
- the **+90° line reversed** (`09WCC` instead of `CCW90`),
- the −90° line correctly (`CW90`).

`page.chars` is in content-stream order (`ZeroCCW90Flip180CW90`), so parsing is fine — the reversal
happens during line/word assembly. `extract_words()` and `layout=True` show the same reversal.

Setting `char_dir_rotated="btt"` fixes the +90° line but reverses the −90° one. So on a page that
mixes both directions, no single value works: the default (`line_dir_rotated = char_dir`,
`char_dir_rotated = line_dir`, i.e. "rotated text advances top→bottom") is only correct for
clockwise-rotated text.

Why it matters to me: I extract parameters from device manuals and match the answer against the
page text verbatim, so a reversed string never matches anything.

### Environment

- pdfplumber version: 0.11.11
- Python version: 3.11.4
- OS: Windows 11 (10.0.26200)

### Code to reproduce the problem

Self-contained: the script writes its own PDF, nothing to download.

```python
import io, pdfplumber

def make_pdf(path="repro.pdf"):
    lines = [b"1 0 0 1 60 700", b"0 1 -1 0 200 500", b"-1 0 0 -1 400 500", b"0 -1 1 0 500 200"]
    texts = [b"Zero", b"CCW90", b"Flip180", b"CW90"]
    content = b"".join(b"BT /F1 20 Tf " + m + b" Tm (" + t + b") Tj ET\n"
                       for m, t in zip(lines, texts))
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] "
           b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        4: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        5: b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
    }
    out, off = io.BytesIO(), {}
    out.write(b"%PDF-1.4\n")
    for n in sorted(objs):
        off[n] = out.tell()
        out.write(b"%d 0 obj\n" % n + objs[n] + b"\nendobj\n")
    x = out.tell()
    out.write(b"xref\n0 6\n0000000000 65535 f \n")
    out.write(b"".join(b"%010d 00000 n \n" % off[n] for n in sorted(objs)))
    out.write(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % x)
    open(path, "wb").write(out.getvalue())

make_pdf("repro.pdf")
with pdfplumber.open("repro.pdf") as pdf:
    page = pdf.pages[0]
    print("default :", repr(page.extract_text()))
    print("btt     :", repr(page.extract_text(char_dir_rotated="btt")))
```

Output on my machine:

```text
default : 'Zero\n09WCC\n081pilF\nCW90'
btt     : 'Zero\nCCW90\n081pilF\n09WC'
```

(180° has no single "correct" order, so I don't count it either way.)

### Expected behavior

Each line in its drawing order — `Zero`, `CCW90`, `CW90` — i.e. the direction is decided per line,
since one page can legitimately contain both +90° and −90° text.

### Actual behavior

`CCW90` comes out as `09WCC`. Passing `char_dir_rotated="btt"` gives `CCW90` but turns `CW90`
into `09WC`.

### Related issues

I searched before filing; the closest ones are:

- #848 — same symptom (reversed 90° text) but no code and no PDF, labeled `awaiting-code-or-pdf`.
- #1102 — reversed bottom-to-top text; the maintainer pointed to `vertical_ttb=False`, which is the
  deprecated predecessor of `char_dir_rotated`. That hint fixes one direction; this report is about
  why one global flag cannot fix both.
- #1109 — `autodetect_direction`; if that lands, this case is covered.

If you consider this a duplicate of #848, I'm happy to move the repro there instead.
````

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

## 五、提交步骤（大约 2 分钟）

正文已单独抽成一个干净文件 **`docs/D4_issue_body.md`**（只有正文，没有外层围栏和本文件的说明），打开它 `Ctrl+A` / `Ctrl+C` 全选复制即可，不用再手动挑范围。

1. 打开 https://github.com/jsvine/pdfplumber/issues/new/choose → 选 **Bug report**
2. 标题：复制第二节那一行
3. 正文：打开 `docs/D4_issue_body.md`，全选复制，粘到正文框（第一行应是 `### Describe the bug`，最后一行应是 `instead.`）
4. 右侧 **Labels** 选 `bug`
5. 点 **Submit new issue**
6. 把浏览器地址栏的 URL 填到这里 → **链接：`（待提交后回填）`**

> 为什么不在自己仓库提：D4 的两项要求「先搜后提」和「维护者能看懂、能复现」都指向第三方维护者，提给自己等于自问自答。自己仓库的 issue 可以另提一条记 T1–T6 待办，但那只能补门检 1 ④ 的字面，不能替代 D4。

> 若 GitHub 提示「A issue with this title already exists」，说明撞了别人的标题，在标题后面加个 `(minimal repro)` 再提交。

## 六、维护者回复记录

（提交后按时间顺序追加：日期 / 谁 / 说了什么 / 我怎么回）

| 日期 | 谁 | 内容 | 我的处理 |
|---|---|---|---|
| | | | |

## 七、如果被回「用 `char_dir_rotated="btt"` 就行」，用这段追评

```text
Thanks — `char_dir_rotated="btt"` does fix the +90° line. But it reverses the −90° line on the same
page: default gives CCW90 -> `09WCC` / CW90 -> `CW90`, while btt gives CCW90 -> `CCW90` / CW90 -> `09WC`.
The setting is per call, so a page containing both directions cannot be extracted correctly either way.

Would deciding the direction per line be acceptable here? That seems to be what #1109 is about, and
this page could serve as a test case for it.
```
