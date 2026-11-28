#!/usr/bin/env python
"""生成 D7 需要的三份样例文档（自制资料，非厂商真实手册）。

产出到 data/raw/ 下：
    doc1_scan.pdf   扫描版 PDF —— 纯图片，没有文字层，必须 OCR 才能取字
    doc2_text.pdf   文本版 PDF —— 有文字层，可直接选中复制
    doc3_docx.docx  Word 文档 —— 含一个参数表格

三份文档描述三种不同的设备，参数值各异，避免标注时照抄。
运行：
    python tools/make_sample_docs.py
"""

from __future__ import annotations

import io
import random
from pathlib import Path

from docx import Document
from docx.shared import Pt
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "raw"
FONT_CN = "C:/Windows/Fonts/msyh.ttc"
DISCLAIMER = "本文档为学习用自制样例资料，非任何厂商的正式手册。"

pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))


# ----------------------------------------------------------------- 文本版 PDF
def build_text_pdf(path: Path) -> None:
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontName="STSong-Light", fontSize=18, spaceAfter=12)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName="STSong-Light", fontSize=13, spaceAfter=8)
    body = ParagraphStyle("body", parent=ss["BodyText"], fontName="STSong-Light", fontSize=10.5,
                          leading=18, firstLineIndent=21)
    cell = ParagraphStyle("cell", parent=body, fontSize=9, leading=13, firstLineIndent=0)

    story = [
        Paragraph("XYZ-1000 工业温控器 安装与使用说明书", h1),
        Paragraph("文档编号 XYZ-1000-UM &nbsp;&nbsp; 版本 V1.2 &nbsp;&nbsp; 发布日期 2026-03-10", body),
        Spacer(1, 8 * mm),
        Paragraph("1 产品概述", h2),
        Paragraph("XYZ-1000 是一款用于工业现场的智能温度控制器，支持单路 PT100 输入与继电器输出，"
                  "可独立完成温度采集、显示与开关控制。控制器采用导轨安装方式，适用于配电柜、"
                  "恒温箱、注塑机辅机等场景。", body),
        Paragraph("本机默认出厂参数为常温控制模式，首次上电前请确认供电电压与负载容量，"
                  "避免因接线错误导致设备损坏。", body),
        Paragraph("2 技术参数", h2),
    ]

    rows = [["参数名称", "参数值", "单位", "备注"],
            ["工作温度", "-20℃ ～ 60℃", "℃", "环境温度，非控制温度"],
            ["存储温度", "-40℃ ～ 85℃", "℃", "不含电池"],
            ["额定电压", "220V AC", "V", "50Hz / 60Hz"],
            ["额定功率", "15W", "W", "不含负载"],
            ["防护等级", "IP65", "-", "面板正面"],
            ["外形尺寸", "96mm × 96mm × 78mm", "mm", "宽 × 高 × 深"],
            ["整机重量", "0.45kg", "kg", "不含包装"],
            ["通信接口", "RS-485（Modbus RTU）", "-", "波特率可设"],
            ["控制精度", "±0.5℃", "℃", "25℃ 环境"],
            ["绝缘电阻", "≥100MΩ", "MΩ", "500V DC"]]
    data = [[Paragraph(c, cell) for c in r] for r in rows]
    t = Table(data, colWidths=[38 * mm, 52 * mm, 18 * mm, 52 * mm])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#888888")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8e8e8")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story += [t, Spacer(1, 6 * mm),
              Paragraph("3 安装与接线", h2),
              Paragraph("控制器采用 35mm 标准导轨安装。接线端子位于机身后侧，1、2 号端子接 PT100 传感器，"
                        "3、4 号端子接 220V AC 电源，5、6 号端子为继电器常开输出。接线前必须断电，"
                        "并用万用表确认端子无残压。", body),
              Paragraph("传感器引线应与动力线分开走线，间距不小于 100mm，以减少工频干扰。"
                        "若现场电磁环境复杂，建议使用屏蔽双绞线，屏蔽层单端接地。", body),
              Paragraph("4 通信与参数设置", h2),
              Paragraph("长按 SET 键 3 秒进入参数菜单，使用上下键切换参数项，SET 键确认。"
                        "通信地址范围为 1 ～ 247，出厂默认 1；波特率支持 9600、19200、38400，默认 9600。", body),
              Paragraph("上位机可通过 Modbus RTU 读取当前温度（寄存器 0x0000）与设定值（寄存器 0x0001），"
                        "寄存器数据为有符号 16 位整数，单位 0.1℃。", body),
              Paragraph("5 注意事项", h2),
              Paragraph("严禁在通电状态下插拔传感器端子；清洁时请使用干布，不得使用有机溶剂；"
                        "长期停用应断开电源并置于干燥环境。", body),
              Spacer(1, 4 * mm),
              Paragraph(f"注：{DISCLAIMER}", body)]

    def footer(canvas, doc):
        canvas.setFont("STSong-Light", 8)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawString(20 * mm, 12 * mm, "XYZ-1000 安装与使用说明书")
        canvas.drawRightString(A4[0] - 20 * mm, 12 * mm, f"第 {doc.page} 页")

    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                      topMargin=20 * mm, bottomMargin=22 * mm,
                      title="XYZ-1000 工业温控器安装与使用说明书").build(
        story, onFirstPage=footer, onLaterPages=footer)


# ----------------------------------------------------------------- 扫描版 PDF
def _wrap(draw, text: str, font, max_w: int) -> list[str]:
    lines, cur = [], ""
    for ch in text:
        if draw.textlength(cur + ch, font=font) > max_w:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def build_scan_pdf(path: Path) -> None:
    """把文字画成图片再存成 PDF —— 没有文字层，等同于扫描件。"""
    random.seed(20261128)
    W, H = 1240, 1754          # A4 @150dpi
    margin = 90
    pages: list[Image.Image] = []

    content = [
        ("title", "ABC-200 通用变频器 使用说明书"),
        ("meta", "文档编号 ABC-200-UM   版本 V2.0   发布 2026-05-18"),
        ("h", "1 产品简介"),
        ("p", "ABC-200 系列变频器用于三相异步电机的调速控制，支持 V/F 控制与无速度传感器矢量控制，"
              "内置 PID 与多段速功能，适用于风机、水泵、传送带等负载。"),
        ("h", "2 主要技术参数"),
        ("p", "输入电压：三相 380V AC ±15%，频率 50Hz / 60Hz。"),
        ("p", "输出频率范围：0.00 ～ 400.00Hz，分辨率 0.01Hz。"),
        ("p", "额定输出电流：7.5A（对应 3kW 机型）。"),
        ("p", "过载能力：150% 额定电流持续 60 秒，180% 持续 3 秒。"),
        ("p", "防护等级：IP20，需安装在电控柜内使用。"),
        ("p", "使用环境温度：-10℃ ～ 40℃，超过 40℃ 需降额使用。"),
        ("p", "储存温度：-20℃ ～ 60℃。"),
        ("p", "冷却方式：强制风冷，风机寿命约 40000 小时。"),
        ("p", "整机重量：2.8kg。"),
        ("h", "3 安装要求"),
        ("p", "变频器应垂直安装于阻燃材质的面板上，上下留出不小于 100mm 的散热空间。"
              "多台并排安装时应横向排列，避免热风相互影响。"),
        ("p", "主回路配线请使用屏蔽电缆，电机线长度超过 30m 时应加装输出电抗器。"
              "接地端子必须可靠接地，接地电阻不大于 4Ω。"),
        ("h", "4 操作与显示"),
        ("p", "面板提供四位数字显示与五个按键。上电后显示设定频率，按 MODE 键可切换显示"
              "输出频率、输出电流、母线电压与故障代码。"),
        ("p", "参数分为 P0 ～ P9 共十组，修改参数前请先将 P0.01 设置为 1 解锁，"
              "修改完成后恢复为 0，防止误操作。"),
        ("h", "5 故障与处理"),
        ("p", "显示 OC 表示过流，应检查负载是否卡阻或加速时间设置过短；"
              "显示 OH 表示过热，应清理风道并检查环境温度；"
              "显示 LU 表示母线欠压，应检查输入电源是否缺相。"),
        ("h", "6 注意事项"),
        ("p", "变频器断电后母线电容仍存有高压，必须等待充电指示灯熄灭（约 10 分钟）后方可开盖。"
              "严禁在运行中测量主回路绝缘。"),
        ("note", DISCLAIMER),
    ]

    font_title = ImageFont.truetype(FONT_CN, 34)
    font_h = ImageFont.truetype(FONT_CN, 26)
    font_p = ImageFont.truetype(FONT_CN, 21)
    font_s = ImageFont.truetype(FONT_CN, 17)
    max_w = W - 2 * margin

    # 先量出每个块的真实高度，再按可用高度切页（避免切出几乎空白的页）
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))

    def block_height(kind: str, text: str) -> int:
        if kind == "title":
            return 48 * len(_wrap(probe, text, font_title, max_w)) + 10
        if kind == "meta":
            return 44
        if kind == "h":
            return 48
        if kind == "p":
            return 34 * len(_wrap(probe, text, font_p, max_w)) + 6
        return 42  # note

    body_limit = H - 130  # 留出页脚空间

    per_page: list[list[tuple[str, str]]] = []
    buf: list[tuple[str, str]] = []
    used = margin
    for kind, text in content:
        h = block_height(kind, text)
        if buf and used + h > body_limit:
            # 标题不留在页底当孤儿
            if buf[-1][0] == "h":
                carry = buf.pop()
                per_page.append(buf)
                buf, used = [carry], margin + block_height(*carry)
            else:
                per_page.append(buf)
                buf, used = [], margin
        buf.append((kind, text))
        used += h
    if buf:
        per_page.append(buf)

    for pno, blocks in enumerate(per_page, start=1):
        img = Image.new("RGB", (W, H), (252, 251, 248))
        d = ImageDraw.Draw(img)
        y = margin
        for kind, text in blocks:
            if kind == "title":
                for ln in _wrap(d, text, font_title, W - 2 * margin):
                    d.text((margin, y), ln, font=font_title, fill=(20, 20, 20))
                    y += 48
                y += 10
            elif kind == "meta":
                d.text((margin, y), text, font=font_s, fill=(90, 90, 90))
                y += 44
            elif kind == "h":
                y += 8
                d.text((margin, y), text, font=font_h, fill=(25, 25, 25))
                y += 40
            elif kind == "p":
                for ln in _wrap(d, text, font_p, W - 2 * margin):
                    d.text((margin, y), ln, font=font_p, fill=(35, 35, 35))
                    y += 34
                y += 6
            else:  # note
                y += 12
                d.line([margin, y, W - margin, y], fill=(180, 180, 180), width=1)
                y += 12
                d.text((margin, y), text, font=font_s, fill=(110, 110, 110))

        # 页脚页码
        d.text((W - margin - 60, H - 70), f"- {pno} -", font=font_s, fill=(80, 80, 80))
        # 轻微倾斜 → 加噪点 → 上下亮度不均 → JPEG 压缩痕迹，模拟真实扫描
        img = img.rotate(0.35, resample=Image.BICUBIC, fillcolor=(250, 250, 248))
        edge = Image.new("RGB", (W, H), (250, 250, 248))
        edge.paste(img, (3, 2))

        noise = Image.effect_noise((W, H), 14).convert("RGB")
        edge = Image.blend(edge, noise, 0.05)
        mask = Image.linear_gradient("L").resize((W, H)).point(lambda v: 255 - int(v * 0.16))
        edge = Image.composite(edge, Image.new("RGB", (W, H), (236, 236, 230)), mask)
        jpg = io.BytesIO()
        edge.save(jpg, "JPEG", quality=72)
        jpg.seek(0)
        pages.append(Image.open(jpg).convert("RGB"))

    pages[0].save(str(path), "PDF", resolution=150.0, save_all=True, append_images=pages[1:])


# ----------------------------------------------------------------- Word 文档
def build_docx(path: Path) -> None:
    doc = Document()
    doc.styles["Normal"].font.name = "微软雅黑"
    doc.styles["Normal"].font.size = Pt(10.5)

    doc.add_heading("DEF-30 温湿度传感器 技术说明书", level=0)
    p = doc.add_paragraph("文档编号 DEF-30-DS　　版本 V1.0　　发布日期 2026-06-02")
    p.runs[0].font.size = Pt(9)

    doc.add_heading("一、产品概述", level=1)
    doc.add_paragraph(
        "DEF-30 为一体化温湿度变送器，采用数字式 Sensirion 级传感元件，输出 RS-485 数字信号，"
        "可直接接入 PLC 或数据采集网关。外壳为 ABS 阻燃材料，适用于机房、仓库、温室等室内环境。")

    doc.add_heading("二、技术参数表", level=1)
    table = doc.add_table(rows=1, cols=4)
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, name in enumerate(["参数名称", "参数值", "单位", "备注"]):
        hdr[i].text = name
    rows = [
        ("温度量程", "-40℃ ～ 80℃", "℃", "默认"),
        ("温度精度", "±0.3℃", "℃", "25℃ 时"),
        ("湿度量程", "0% ～ 100%RH", "%RH", "非凝露"),
        ("湿度精度", "±2%RH", "%RH", "20% ～ 80%RH"),
        ("供电电压", "12V DC ～ 24V DC", "V", "纹波 <100mV"),
        ("平均功耗", "0.8W", "W", "典型值"),
        ("防护等级", "IP54", "-", "仅室内"),
        ("外形尺寸", "85mm × 60mm × 28mm", "mm", "不含探头"),
        ("整机重量", "120g", "g", "含线缆 0.5m"),
        ("通信协议", "Modbus RTU", "-", "默认 9600-8-N-1"),
        ("响应时间", "≤8s", "s", "温度阶跃 63%"),
    ]
    for r in rows:
        cells = table.add_row().cells
        for i, v in enumerate(r):
            cells[i].text = v

    doc.add_heading("三、安装说明", level=1)
    doc.add_paragraph(
        "传感器应安装在空气流通、避免阳光直射与热源辐射的位置，距地面高度建议 1.5m 左右，"
        "距墙面不小于 200mm。探头不得浸水，长期在高湿环境使用时建议加装防护罩。")
    doc.add_paragraph(
        "接线采用四线制：红色为电源正，黑色为电源负，黄色为 485-A，绿色为 485-B。"
        "总线首末两端需并联 120Ω 终端电阻，总线上设备数量不超过 32 台。")

    doc.add_heading("四、使用与维护", level=1)
    doc.add_paragraph(
        "设备上电后约 3 秒进入正常测量状态，面板指示灯常亮表示通信正常，慢闪表示通信中断。"
        "建议每 12 个月送检一次，长期在粉尘环境使用时应用压缩空气吹扫探头滤网。")
    doc.add_paragraph(
        "设备内部无可维修部件，请勿自行拆卸。若测量值持续异常，应先排查供电电压与总线接线，"
        "再用替换法确认是否为传感器故障。")

    p = doc.add_paragraph()
    run = p.add_run(f"注：{DISCLAIMER}")
    run.italic = True
    run.font.size = Pt(9)

    doc.save(str(path))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    build_text_pdf(OUT / "doc2_text.pdf")
    build_scan_pdf(OUT / "doc1_scan.pdf")
    build_docx(OUT / "doc3_docx.docx")
    for f in sorted(OUT.glob("doc*")):
        print(f"{f.name:<18} {f.stat().st_size / 1024:>7.1f} KB")


if __name__ == "__main__":
    main()
