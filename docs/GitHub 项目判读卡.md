# D3 GitHub 项目判读卡

> 目的：为「从设备资料里抽结构化参数」这件事，判断哪些开源项目能直接拿来用。
> 判读时间：2026-11-28

## 一、我用的搜索语法

以下是我实际在 GitHub 搜索框里用过的组合，以及为什么这么筛：

| 搜索语法 | 我为什么要这样写 |
|---|---|
| `pdf extract language:python stars:>1000` | 先按语言和热度缩范围，避免翻到一堆几百星的实验仓库 |
| `ocr language:python stars:>3000 pushed:>2026-06-01` | 扫描件要 OCR，`pushed` 过滤掉半年没动的项目 |
| `json extraction llm stars:>1000` | 后面要让大模型输出固定字段，找现成的约束库 |
| `in:name` / `topic:` 没用 | 前三条已经筛出候选，再收紧反而搜不到 |

---

## 二、三个项目的判断

### 1. pdfplumber

- **链接**：https://github.com/jsvine/pdfplumber
- **我的 fork**：https://github.com/kyjops/pdfplumber

**是什么**：下载 PDF 获取每个字符、矩形和行的详细信息。

**最近提交**：Updated 23 days ago。

**issue 状态**：85 个 open issues，537 个 closed issues。

**License**：MIT license。

**能不能跑**：能跑。已提取本地《长城记》PDF 的字符坐标数据并输出 CSV（见下方跑通记录）。

**结论**：项目活跃且协议友好，可用。文本型 PDF 的字符级定位靠它，是后续「答案带出处页码」的基础。

### 2. RapidOCR

- **链接**：https://github.com/RapidAI/RapidOCR

**是什么**：把图片、照片、扫描件里"人眼能看见但电脑选不中"的文字，变成"能复制、能搜索的文本"。

**最近提交**：Updated 6 hours ago。

**issue 状态**：23 个 open issues，311 个 closed issues。

**License**：Apache-2.0 license。

**能不能跑**：能跑（本地装 onnxruntime 版本即可，不需要 GPU）。

**结论**：项目星标高（8.5k）、更新频繁，适合多语言 OCR 需求。扫描版 PDF 必须先过它，否则没有文字层，后面全都抽不出来。

### 3. instructor

- **链接**：https://github.com/567-labs/instructor

**是什么**：从任何大型语言模型获取可靠的 JSON。

**最近提交**：Updated 11 hours ago。

**issue 状态**：Open 9 / Closed 748。

**License**：MIT license。

**能不能跑**：能跑（依赖 pydantic，与我现有的 openai 库兼容）。

**结论**：维护活跃、协议友好（MIT），适合作为后续"大模型结构化抽取"工具。目前我自己写的 JSON 清洗 + 解析已经够用，等字段变多、要强制类型校验时再引入。

---

## 三、fork 跑通记录（pdfplumber）

- **我 fork 的仓库**：https://github.com/kyjops/pdfplumber
- **环境**：Windows 11 / Python 3.12 / `pip install pdfplumber`
- **输入**：本地《长城记》PDF（文本型，非扫描件）
- **做的事**：遍历每页的 `chars`，逐字符取出 `x0/x1/top/bottom/width/height/size/upright` 等字段，导出为 CSV
- **输出**：13 列字符级坐标表，中文内容正常显示、未乱码

![pdfplumber 逐字符提取《长城记》PDF 输出的 CSV（13 列字符坐标）](img/pdfplumber-char-output.jpg)

**这一步证明了什么**：pdfplumber 能拿到每个字的精确坐标。有了坐标才能反查"这个参数出现在第几页的哪个位置"，
也就是 D2 里要求的「答案必须带出处页码」。

**卡在哪、怎么解决**：初版直接把 PDF 里的中文打印到终端，Windows 控制台按 GBK 解码导致乱码；
改成把结果写入 UTF-8 编码的 CSV 文件，再用 Excel 打开就正常了。这也解释了为什么输出要落成文件而不是打印。
