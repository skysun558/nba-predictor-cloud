# -*- coding: utf-8 -*-
"""⭐⭐⭐ 重点推荐兑现台账 → NBA三星推荐台账.xlsx
用法: python nba_star3_report.py          # CLI: 生成/刷新 Excel
被 import: nba_evening_report.run() 调用  # 晚间终版流程每日自动刷新 + 返回 md 速览段
读 nba_predictions_log.json, 筛 stars 含 ⭐⭐⭐ 的场次:
  已结算 → 明细区(结果/误差/档位用公式), 统计区全公式(COUNTIF/COUNTIFS/AVERAGE)
  未结算 → 待结算区
依赖 openpyxl (2026-11-07 安装于 TeleAgent 运行时 Python; 换机需 pip install openpyxl)
"""
import json, os, sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
LEDGER = os.path.join(BASE, 'nba_predictions_log.json')
OUT = os.path.join(BASE, 'NBA三星推荐台账.xlsx')

EN2CN = {
    "Atlanta Hawks": "老鹰", "Boston Celtics": "凯尔特人", "Brooklyn Nets": "篮网",
    "Charlotte Hornets": "黄蜂", "Chicago Bulls": "公牛", "Cleveland Cavaliers": "骑士",
    "Dallas Mavericks": "独行侠", "Denver Nuggets": "掘金", "Detroit Pistons": "活塞",
    "Golden State Warriors": "勇士", "Houston Rockets": "火箭", "Indiana Pacers": "步行者",
    "LA Clippers": "快船", "Los Angeles Clippers": "快船", "Los Angeles Lakers": "湖人",
    "Memphis Grizzlies": "灰熊", "Milwaukee Bucks": "雄鹿", "Minnesota Timberwolves": "森林狼",
    "New Orleans Pelicans": "鹈鹕", "New York Knicks": "尼克斯", "Oklahoma City Thunder": "雷霆",
    "Orlando Magic": "魔术", "Philadelphia 76ers": "76人", "Phoenix Suns": "太阳",
    "Portland Trail Blazers": "开拓者", "Sacramento Kings": "国王", "San Antonio Spurs": "马刺",
    "Toronto Raptors": "猛龙", "Utah Jazz": "爵士", "Washington Wizards": "奇才",
    "Miami Heat": "热火",
}
CN = lambda en: EN2CN.get(en, en)


def run(quiet=False):
    """刷新 Excel 台账并返回速览 dict {md, stats}；quiet=True 时不打印摘要行"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    with open(LEDGER, encoding='utf-8') as f:
        ledger = json.load(f)

    star3 = [r for r in ledger if '⭐⭐⭐' in (r.get('stars') or '')]
    settled = sorted([r for r in star3 if r.get('scored')], key=lambda x: x.get('game_date', ''))
    pending = sorted([r for r in star3 if not r.get('scored')], key=lambda x: x.get('game_date', ''))

    wb = Workbook()
    ws = wb.active
    ws.title = "三星兑现明细"

    GREEN = Font(color="FF006100", bold=True)
    RED = Font(color="FF9C0006", bold=True)
    HDR_FILL = PatternFill("solid", start_color="FF1F4E79")
    HDR_FONT = Font(color="FFFFFFFF", bold=True)
    SUB_FILL = PatternFill("solid", start_color="FFD9E1F2")
    GRAY_FILL = PatternFill("solid", start_color="FFF2F2F2")
    THIN = Border(*[Side(style="thin", color="FFBFBFBF")] * 4)
    C = Alignment(horizontal="center", vertical="center")
    L = Alignment(horizontal="left", vertical="center")

    # ---- 标题 ----
    ws.merge_cells("A1:H1")
    ws["A1"] = "⭐⭐⭐ 重点推荐兑现台账（主队视角分差：正值=主队赢）"
    ws["A1"].font = Font(bold=True, size=14)
    ws.merge_cells("A2:H2")
    ws["A2"] = "数据源: nba_predictions_log.json · 生成时间 %s · 每日 21:00 终版流程自动刷新" % datetime.now().strftime("%Y-%m-%d %H:%M")
    ws["A2"].font = Font(color="FF808080", size=9)

    # ---- 表头 ----
    HDR = ["日期(美东)", "对阵 (客 @ 主)", "模型预测分差", "实际分差", "方向结果", "误差(分)", "信号", "档位"]
    HDR_ROW = 4
    for j, h in enumerate(HDR, 1):
        c = ws.cell(row=HDR_ROW, column=j, value=h)
        c.font = HDR_FONT; c.fill = HDR_FILL; c.alignment = C; c.border = THIN

    R0 = HDR_ROW + 1
    for i, r in enumerate(settled):
        row = R0 + i
        ws.cell(row=row, column=1, value=r.get("game_date", "")[5:]).alignment = C
        ws.cell(row=row, column=2, value="%s @ %s" % (CN(r.get("away", "")), CN(r.get("home", "")))).alignment = L
        pm = r.get("margin", 0.0); am = float(r.get("actual_margin", 0))
        ws.cell(row=row, column=3, value=pm).number_format = "+0.0;-0.0;0.0"
        ws.cell(row=row, column=4, value=am).number_format = "+0;-0;0"
        hit = "中" if r.get("hit") else "不中"
        hc = ws.cell(row=row, column=5, value=hit); hc.alignment = C
        hc.font = GREEN if hit == "中" else RED
        ws.cell(row=row, column=6, value="=ABS(D%d-C%d)" % (row, row)).number_format = "0.0"
        ws.cell(row=row, column=6).alignment = C
        ws.cell(row=row, column=7, value=r.get("sig") or "-").alignment = C
        ws.cell(row=row, column=8, value='=IF(ABS(C%d)>=4,"大分差型","平盘型")' % row).alignment = C
        for j in range(1, 9):
            ws.cell(row=row, column=j).border = THIN
    RE = R0 + len(settled) - 1  # 数据区末行

    # ---- 统计区（全公式）----
    S = RE + 2
    stats = [
        ("累计统计", None, None),
        ("已结算场次", "=COUNTA($B$%d:$B$%d)" % (R0, RE), "0"),
        ("命中场次", '=COUNTIF($E$%d:$E$%d,"中")' % (R0, RE), "0"),
        ("命中率", '=COUNTIF($E$%d:$E$%d,"中")/COUNTA($B$%d:$B$%d)' % (R0, RE, R0, RE), "0.0%"),
        ("平均误差(分)", "=AVERAGE($F$%d:$F$%d)" % (R0, RE), "0.0"),
        ("分层统计", None, None),
        ("大分差型(预测≥4分) 场次", '=COUNTIF($H$%d:$H$%d,"大分差型")' % (R0, RE), "0"),
        ("大分差型 命中", '=COUNTIFS($H$%d:$H$%d,"大分差型",$E$%d:$E$%d,"中")' % (R0, RE, R0, RE), "0"),
        ("大分差型 命中率", '=COUNTIFS($H$%d:$H$%d,"大分差型",$E$%d:$E$%d,"中")/COUNTIF($H$%d:$H$%d,"大分差型")' % (R0, RE, R0, RE, R0, RE), "0.0%"),
        ("平盘型(预测<4分) 场次", '=COUNTIF($H$%d:$H$%d,"平盘型")' % (R0, RE), "0"),
        ("平盘型 命中", '=COUNTIFS($H$%d:$H$%d,"平盘型",$E$%d:$E$%d,"中")' % (R0, RE, R0, RE), "0"),
        ("平盘型 命中率", '=COUNTIFS($H$%d:$H$%d,"平盘型",$E$%d:$E$%d,"中")/COUNTIF($H$%d:$H$%d,"平盘型")' % (R0, RE, R0, RE, R0, RE), "0.0%"),
    ]
    for k, (label, formula, fmt) in enumerate(stats):
        row = S + k
        ws.cell(row=row, column=1, value=label)
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
        if formula is None:
            ws.cell(row=row, column=1).font = Font(bold=True, color="FF1F4E79")
            for j in range(1, 5):
                ws.cell(row=row, column=j).fill = SUB_FILL
        else:
            fc = ws.cell(row=row, column=3, value=formula)
            fc.number_format = fmt; fc.font = Font(bold=True); fc.alignment = C
            ws.merge_cells(start_row=row, start_column=3, end_row=row, end_column=4)
            ws.cell(row=row, column=1).font = Font(bold=True)

    # ---- 待结算区 ----
    if pending:
        P = S + len(stats) + 1
        ws.merge_cells(start_row=P, start_column=1, end_row=P, end_column=8)
        pc = ws.cell(row=P, column=1, value="待结算 ⭐⭐⭐")
        pc.font = Font(bold=True, color="FF1F4E79"); pc.fill = SUB_FILL
        for j in range(1, 9):
            ws.cell(row=P, column=j).fill = SUB_FILL
        for j, h in enumerate(HDR, 1):
            c = ws.cell(row=P + 1, column=j, value=h)
            c.font = HDR_FONT; c.fill = HDR_FILL; c.alignment = C; c.border = THIN
        for i, r in enumerate(pending):
            row = P + 2 + i
            ws.cell(row=row, column=1, value=r.get("game_date", "")[5:]).alignment = C
            ws.cell(row=row, column=2, value="%s @ %s" % (CN(r.get("away", "")), CN(r.get("home", "")))).alignment = L
            ws.cell(row=row, column=3, value=r.get("margin", 0.0)).number_format = "+0.0;-0.0;0.0"
            ws.cell(row=row, column=4, value="待结算").alignment = C
            ws.cell(row=row, column=5, value="-").alignment = C
            ws.cell(row=row, column=6, value="-").alignment = C
            ws.cell(row=row, column=7, value=r.get("sig") or "-").alignment = C
            ws.cell(row=row, column=8, value='=IF(ABS(C%d)>=4,"大分差型","平盘型")' % row).alignment = C
            for j in range(1, 9):
                ws.cell(row=row, column=j).border = THIN
                if i % 2 == 1:
                    ws.cell(row=row, column=j).fill = GRAY_FILL

    # ---- 脚注 ----
    FN = ws.max_row + 2
    notes = [
        "注1: 方向结果=模型预测分差与实际分差同号即中; 误差=|实际-预测|; 档位按模型预测分差绝对值分层。",
        "注2: 让分盘 1.75~1.90 保本需 57%~59% 覆盖率, ⭐⭐⭐ 当前命中率对该水位为盈利区间。",
        "注3: 样本量 n=%d 仍属小样本, 分层结论(大分差型/平盘型)只作方向参考; 参数冻结令至 2026-11-09。" % len(settled),
        "注4: 每日 21:00 终版流程自动刷新; 也可随时手跑 python nba_star3_report.py。",
    ]
    for k, t in enumerate(notes):
        ws.merge_cells(start_row=FN + k, start_column=1, end_row=FN + k, end_column=8)
        ws.cell(row=FN + k, column=1, value=t).font = Font(color="FF808080", size=9)

    for col, w in zip("ABCDEFGH", [12, 22, 13, 11, 10, 10, 9, 12]):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A5"

    wb.save(OUT)

    # ---- 统计与 md 速览（Python 独立口径, 与 Excel 公式互为交叉校验）----
    n = len(settled)
    hits = sum(1 for r in settled if r.get("hit"))
    errs = [abs(r.get("err") or (r.get("actual_margin", 0) - r.get("margin", 0))) for r in settled]
    avg_err = sum(errs) / len(errs) if errs else 0.0
    big = [r for r in settled if abs(r.get("margin", 0)) >= 4]
    small = [r for r in settled if abs(r.get("margin", 0)) < 4]
    bh = sum(1 for r in big if r.get("hit")); sh = sum(1 for r in small if r.get("hit"))
    rate = hits / n if n else 0.0

    md = ["**累计**：%d 场 %d 中（%.1f%%）｜平均误差 %.1f 分｜大分差型（预测≥4分）%d/%d（%.0f%%）｜平盘型（预测<4分）%d/%d（%.0f%%）" % (
        n, hits, rate * 100, avg_err, bh, len(big), 100 * bh / max(len(big), 1), sh, len(small), 100 * sh / max(len(small), 1))]
    if settled:
        md.append("\n最近 5 场：")
        md.append("| 日期 | 对阵（客@主） | 模型预测 | 实际 | 结果 |")
        md.append("|---|---|---|---|---|")
        for r in settled[-5:]:
            md.append("| %s | %s @ %s | %+.1f | %+.0f | %s |" % (
                r.get("game_date", "")[5:], CN(r.get("away", "")), CN(r.get("home", "")),
                r.get("margin", 0.0), r.get("actual_margin", 0) or 0,
                "✅ 中" if r.get("hit") else "❌ 不中"))
    if pending:
        md.append("\n**待结算**：%s" % "；".join(
            "%s %s @ %s（%+.1f，%s）" % (r.get("game_date", "")[5:], CN(r.get("away", "")), CN(r.get("home", "")),
                                        r.get("margin", 0.0),
                                        "大分差型" if abs(r.get("margin", 0)) >= 4 else "平盘型")
            for r in pending))
    md.append("\n> 明细与全量统计见 `NBA三星推荐台账.xlsx`（每日自动刷新）；小样本分层仅作方向参考。")

    if not quiet:
        print("[star3] ⭐⭐⭐ 累计 %d/%d (%.1f%%) | 大分差 %d/%d | 平盘 %d/%d | Excel 已刷新: %s" % (
            hits, n, rate * 100, bh, len(big), sh, len(small), os.path.basename(OUT)))
    return {"md": "\n".join(md), "n": n, "hits": hits, "rate": rate, "avg_err": avg_err,
            "big": (bh, len(big)), "small": (sh, len(small)), "pending": pending, "out": OUT}


if __name__ == "__main__":
    run()
