# D11 Agent v1 · 首版三指标（自动生成）

- 日期：2026-11-29　模型：deepseek-chat　题数：20　轮数上限：5

| 指标 | 基线 A | 基线 B | v0.2 管线 | **Agent v1** |
|---|---|---|---|---|
| 值准确率 | 29.4% | 94.1% | 94.1% | **100.0%**（17/17） |
| 出处正确率 | 0.0% | 100.0% | 100.0% | **100.0%**（17/17） |
| 拒答正确率 | 33.3% | 100.0% | 100.0% | **100.0%**（3/3） |

- 编造 0 条 | 过度拒答 0 条 | 失败 0 条
- 平均轮数 3.5（最多 5 轮）；≥4 轮的题 9 道；轮数分布 {'3': 11, '4': 8, '5': 1}
- 强制收口（轮数用尽仍无结论）0 条；文档路由正确 100.0%（17 道有出处的题）
- 输入量：单题累计 6772.4 字符（3.5 轮累加），单次请求 1935.0 字符

## 逐题

| 题 | 文档 | 判定 | 轮数 | 工具 | 答案 | 出处 |
|---|---|---|---|---|---|---|
| Q01 | doc1_scan | correct | 3 | list_docs,read | 三相 380V AC ±15%，频率 50Hz  | doc1_scan.pdf p1 |
| Q02 | doc1_scan | correct | 3 | list_docs,read | 0.00 ～ 400.00Hz（分辨率 0.01 | doc1_scan.pdf p1 |
| Q03 | doc1_scan | correct | 3 | list_docs,read | 额定输出电流：7.5A（对应 3kW 机型） | doc1_scan.pdf p1 |
| Q04 | doc1_scan | correct | 3 | list_docs,read | IP20 | doc1_scan.pdf p1 |
| Q05 | doc1_scan | correct | 3 | list_docs,read | -10℃ ～ 40℃（超过 40℃ 需降额使用） | doc1_scan.pdf p1 |
| Q06 | doc1_scan | correct | 3 | list_docs,read | 资料中未提及 | — |
| Q07 | doc2_text | correct | 4 | list_docs,read,search | -20℃ ～ 60℃ | doc2_text.pdf p1 |
| Q08 | doc2_text | correct | 4 | list_docs,read,search | 可以。-40℃ 在存储温度范围内，存储温度为 - | doc2_text.pdf p1 |
| Q09 | doc2_text | correct | 4 | list_docs,read,search | 220V AC | doc2_text.pdf p1 |
| Q10 | doc2_text | correct | 4 | list_docs,read,search | 15W | doc2_text.pdf p1 |
| Q11 | doc2_text | correct | 4 | list_docs,read,search | 通信接口为 RS-485（Modbus RTU） | doc2_text.pdf p1 |
| Q12 | doc2_text | correct | 4 | list_docs,read,search | 0.45kg | doc2_text.pdf p1 |
| Q13 | doc2_text | correct | 5 | list_docs,read,search | 资料中未提及 | — |
| Q14 | doc3_docx | correct | 3 | list_docs,read | -40℃ ～ 80℃ | doc3_docx.docx p1 |
| Q15 | doc3_docx | correct | 4 | list_docs,read,search | ±0.3℃（25℃ 时） | doc3_docx.docx p1 |
| Q16 | doc3_docx | correct | 3 | list_docs,read | 0% ～ 100%RH | doc3_docx.docx p1 |
| Q17 | doc3_docx | correct | 3 | list_docs,read | 可以，24V DC 在供电范围内；供电电压范围为 | doc3_docx.docx p1 |
| Q18 | doc3_docx | correct | 4 | list_docs,read,search | 支持，通信协议为 Modbus RTU（默认 9 | doc3_docx.docx p1 |
| Q19 | doc3_docx | correct | 3 | list_docs,read | 120g | doc3_docx.docx p1 |
| Q20 | doc3_docx | correct | 3 | list_docs,read | 资料中未提及 | — |
