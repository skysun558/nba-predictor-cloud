# -*- coding: utf-8 -*-
"""generate_report_html — 科技风 HTML 报告（全中文·简洁·四维度）。

生成独立 HTML 文件，作为邮件附件发送。
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta

TEAM_CN = {
    "Atlanta Hawks": "老鹰", "Boston Celtics": "凯尔特人", "Brooklyn Nets": "篮网",
    "Charlotte Hornets": "黄蜂", "Chicago Bulls": "公牛", "Cleveland Cavaliers": "骑士",
    "Dallas Mavericks": "独行侠", "Denver Nuggets": "掘金", "Detroit Pistons": "活塞",
    "Golden State Warriors": "勇士", "Houston Rockets": "火箭", "Indiana Pacers": "步行者",
    "Los Angeles Clippers": "快船", "Los Angeles Lakers": "湖人", "Memphis Grizzlies": "灰熊",
    "Miami Heat": "热火", "Milwaukee Bucks": "雄鹿", "Minnesota Timberwolves": "森林狼",
    "New Orleans Pelicans": "鹈鹕", "New York Knicks": "尼克斯", "Oklahoma City Thunder": "雷霆",
    "Orlando Magic": "魔术", "Philadelphia 76ers": "76人", "Phoenix Suns": "太阳",
    "Portland Trail Blazers": "开拓者", "Sacramento Kings": "国王", "San Antonio Spurs": "马刺",
    "Toronto Raptors": "猛龙", "Utah Jazz": "爵士", "Washington Wizards": "奇才",
}


def build_compare_section(date_et):
    """逐场赔率比对板块：竞彩 vs DK/预测市场，判竞彩便宜/贵，给入手建议。
    读 nba_odds_compare.json（由 nba_odds_compare.compare_odds 生成）。
    """
    import json as _json
    try:
        cmp = _json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                           "nba_odds_compare.json"), encoding="utf-8"))
    except Exception:
        return ""
    games = cmp.get("games", [])
    if not games:
        return ""

    VC = {"cheap": ("💰 竞彩便宜", "#00ff88"),
          "expensive": ("✗ 竞彩贵", "#ff6666"),
          "neutral": ("○ 平价", "#ffcc00"),
          "unknown": ("— 无对照", "#5a6a85")}
    rows = []
    n_cheap = n_exp = 0
    for g in games:
        verdict = g.get("verdict", "unknown")
        tag, color = VC.get(verdict, VC["unknown"])
        if verdict == "cheap":
            n_cheap += 1
        if verdict == "expensive":
            n_exp += 1
        jc = g.get("jc", {})
        mkt_ph, mkt_pa = g.get("mkt_p_home"), g.get("mkt_p_away")
        # 市场公允赔率 = 1/p
        fair_h = f"{1/mkt_ph:.2f}" if mkt_ph else "—"
        fair_a = f"{1/mkt_pa:.2f}" if mkt_pa else "—"
        edges = g.get("edges", {})
        eh = edges.get("home")
        ea = edges.get("away")
        eh_s = f"{(eh-1)*100:+.1f}%" if eh else "—"
        ea_s = f"{(ea-1)*100:+.1f}%" if ea else "—"
        # 让分/总分线差异
        sd, td = g.get("spread_diff"), g.get("total_diff")
        dk = g.get("dk", {})
        line_parts = []
        if jc.get("rangfen") is not None and dk.get("spread") is not None:
            line_parts.append(f"让分线 竞彩 {jc['rangfen']:+.1f} vs DK {dk['spread']:+.1f}"
                               + (f"（差 {sd:+.1f}）" if sd is not None else ""))
        if jc.get("yszf") is not None and dk.get("total") is not None:
            line_parts.append(f"总分线 竞彩 {jc['yszf']:.1f} vs DK {dk['total']}"
                               + (f"（差 {td:+.1f}）" if td is not None else ""))
        lines_html = "<br>".join(line_parts)
        # 入手建议
        advice = ""
        side_name = "主胜" if g.get("best_side") == "home" else "客胜"
        side_team = g.get("home_cn", "") if g.get("best_side") == "home" else g.get("away_cn", "")
        if verdict == "cheap":
            advice = f"入手建议：💰 {side_name}（{side_team}）—— 竞彩价 {g.get('jc',{}).get('odds_home') if g.get('best_side')=='home' else g.get('jc',{}).get('odds_away')}，比外部市场贵 {( (g.get('best_edge') or 1)-1)*100:.1f}%，有正期望" if g.get("best_edge") else ""
        elif verdict == "expensive":
            advice = "入手建议：✗ 回避竞彩（比外部市场贵，同等方向去 DraftKings 更划算）"
        elif verdict == "neutral":
            advice = "入手建议：观望（竞彩与市场价差在噪声内，无显著错价）"
        srcs = g.get("mkt_sources", 0)
        src_s = f"外部市场 {srcs} 源" if srcs else "无外部市场"
        rows.append(f"""
    <div class="cmp-card">
      <div class="cmp-hdr">
        <span class="cmp-match">{g.get('away_cn','')} @ {g.get('home_cn','')}</span>
        <span class="cmp-badge" style="color:{color};border-color:{color}">{tag}</span>
      </div>
      <div class="cmp-grid">
        <div class="cmp-cell"><div class="cl">主胜赔率</div><div class="cv">竞彩 {jc.get('odds_home') or '—'} <span class="vs">vs</span> 市场 {fair_h}</div><div class="cs">edge {eh_s}</div></div>
        <div class="cmp-cell"><div class="cl">客胜赔率</div><div class="cv">竞彩 {jc.get('odds_away') or '—'} <span class="vs">vs</span> 市场 {fair_a}</div><div class="cs">edge {ea_s}</div></div>
        <div class="cmp-cell"><div class="cl">竞彩让分/总分</div><div class="cv">{jc.get('rangfen') if jc.get('rangfen') is not None else '—'} / {jc.get('yszf') or '—'}</div><div class="cs">{src_s}</div></div>
      </div>
      <div class="cmp-lines">{lines_html}</div>
      <div class="cmp-advice">{advice}</div>
    </div>""")

    if not rows:
        return ""
    return f"""
  <div class="sec-hdr"><h2>赔率比对 · 竞彩贵贱速查</h2><div class="sec-sub">竞彩价 vs DraftKings/预测市场公允价 · edge=竞彩赔率×市场概率</div></div>
  <div class="cmp-bar"><span>便宜 {n_cheap} 场</span><span>平价观望</span><span>贵 {n_exp} 场</span></div>
  {''.join(rows)}
  <div class="cmp-note">判定：edge≥1.05=竞彩便宜（入手）；≤0.95=竞彩贵（回避/去DK）；其余平价观望。市场公允赔率=DK去水概率与预测市场概率均值。竞彩水位约12%，跨家比对仅在不同市场间存在系统性价差时才有机会。</div>"""


def generate(date_et, analyzed) -> str:
    bt = date_et.strftime("%Y-%m-%d")
    bj = (date_et + timedelta(days=1)).strftime("%m月%d日")

    sorted_games = sorted(analyzed, key=lambda x: -(x.get("conf_score", 0) if isinstance(x.get("conf_score"), (int, float)) else 0))

    # 逐场卡片
    cards = []
    for x in sorted_games:
        away = TEAM_CN.get(x.get("away_en", x.get("away", "")), x.get("away_cn", x.get("away", "")))
        home = TEAM_CN.get(x.get("home_en", x.get("home", "")), x.get("home_cn", x.get("home", "")))
        p_home = x.get("p_home", 50) or 50
        p_away = 100 - p_home
        margin = x.get("margin", 0) or 0
        total = x.get("pred_total") or x.get("mkt_total") or 230
        t = total if isinstance(total, (int, float)) else 230
        hs = round((t + margin) / 2)
        as_ = round((t - margin) / 2)
        # 方向
        if p_home >= 65:
            direction, dc = f"主队 {home}", "#00ff88"
        elif p_away >= 65:
            direction, dc = f"客队 {away}", "#00ff88"
        elif p_home >= 55:
            direction, dc = f"主队 {home} 偏热", "#ffcc00"
        elif p_away >= 55:
            direction, dc = f"客队 {away} 偏热", "#ffcc00"
        else:
            direction, dc = "均势", "#888"
        # 信心
        am = abs(margin)
        if am >= 10:
            conf, cc, sigma = "高", "#00ff88", 11
        elif am >= 5:
            conf, cc, sigma = "中", "#ffcc00", 13
        else:
            conf, cc, sigma = "低", "#ff6666", 16
        # 多源共识
        fused = x.get("fused_prob")
        if fused:
            fp = fused["fused"]
            srcs = fused.get("sources", {})
            dirs = [v >= 0.5 for v in srcs.values()]
            if len(dirs) >= 2 and len(set(dirs)) == 1:
                consensus, ccol = "三源同向" if len(dirs) == 3 else "双源同向", "#00ff88"
            else:
                consensus, ccol = "源间分歧", "#ff6666"
            src_names = {"jc": "竞彩", "dk": "DraftKings", "poly": "预测市场"}
            src_parts = " ".join(f"{src_names.get(k,k)} {v:.0%}" for k, v in srcs.items())
            fused_s = f"{fp:.0%}"
        else:
            consensus, ccol, fused_s, src_parts = "待接入", "#888", "—", ""
        # 盘口
        lh = x.get("line_home")
        line_s = f"让分 {home} {'-' if lh and lh < 0 else '+'}{abs(lh) if lh else '—'}"
        # DK 线移
        dk_o = x.get("dk_open")
        dk_c = x.get("dk_cur")
        move_s = ""
        if dk_o is not None and dk_c is not None:
            dmv = dk_c - dk_o
            if abs(dmv) >= 0.5:
                move_s = f"｜DraftKings {dk_o:+.1f}→{dk_c:+.1f}（{'线向主队移' if dmv<0 else '线向客队移'}）"
            else:
                move_s = f"｜DraftKings {dk_o:+.1f}→{dk_c:+.1f}（无明显移动）"
        # 总分
        mkt_t = x.get("mkt_total")
        tot_s = f"预设总分 {mkt_t}" if mkt_t else ""
        # 近况
        away_rec = x.get("away_rec", "")
        home_rec = x.get("home_rec", "")
        # 交手
        h2h = x.get("h2h", ([0, 0], []))
        h2h_s = f"{away} {h2h[0][0]}胜 - {home} {h2h[0][1]}胜"
        # 伤停
        inj = x.get("inj_txt", "")
        # 定价分歧
        div = x.get("div")
        div_s = ""
        if div is not None:
            if div <= -3:
                div_s = f"模型比市场更看好{away} {abs(div):.1f}分（看低热门）"
            elif div >= 3:
                div_s = f"模型比市场更看好{home} {abs(div):.1f}分（看高方向）"
            else:
                div_s = "模型与市场定价一致"
        # 星级
        stars = x.get("stars", "")

        cards.append(f"""
    <div class="card">
      <div class="hdr">
        <span class="num">{x.get('num','')}</span>
        <span class="match">{away} @ {home}</span>
        <span class="time">{x.get('time','')}</span>
        <span class="stars">{stars}</span>
      </div>
      <div class="dims">
        <div class="dim"><div class="dl">方向</div><div class="dv" style="color:{dc}">{direction}</div><div class="ds">主{p_home:.0f}% 客{p_away:.0f}%</div></div>
        <div class="dim"><div class="dl">幅度</div><div class="dv">{away} {as_}:{hs} {home}</div><div class="ds">让分{margin:+.1f} 总分{t:.0f}</div></div>
        <div class="dim"><div class="dl">信心</div><div class="dv" style="color:{cc}">{conf}</div><div class="ds">σ={sigma}</div></div>
        <div class="dim"><div class="dl">多源共识</div><div class="dv" style="color:{ccol}">{fused_s}（{consensus}）</div><div class="ds">{src_parts}</div></div>
      </div>
      <div class="meta">
        <span>{line_s}{move_s}{tot_s}</span>
        <span>{away_rec}｜{home_rec}</span>
      </div>
      <div class="meta">
        <span>交手 {h2h_s}</span>
        <span>伤停 {inj}</span>
      </div>
      {f'<div class="meta"><span>阵容 {x.get("roster_txt","")}</span></div>' if x.get("roster_txt") else ''}
      {f'<div class="meta"><span>定价 {div_s}</span></div>' if div_s else ''}
    </div>""")

    # 最优选择
    best = sorted_games[0] if sorted_games else None
    best_html = ""
    if best:
        away = TEAM_CN.get(best.get("away_en", ""), best.get("away_cn", ""))
        home = TEAM_CN.get(best.get("home_en", ""), best.get("home_cn", ""))
        p_home = best.get("p_home", 50) or 50
        p_away = 100 - p_home
        margin = best.get("margin", 0) or 0
        fav = home if p_home > 50 else away
        stars = best.get("stars", "")
        best_html = f"""
    <div class="best">
      <div class="bl">最优选择</div>
      <div class="bm">{away} @ {home} → <span class="bf">{fav}</span> {'⭐' if stars else ''}</div>
      <div class="bd">
        <span>方向 {fav} {max(p_home,p_away):.0f}%</span>
        <span>幅度 {margin:+.1f}</span>
        <span>信心 {'高' if abs(margin)>=10 else '中' if abs(margin)>=5 else '低'}</span>
      </div>
    </div>"""

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>NBA 预测简报 · {bj}</title>
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{background:#0a0e1a;font-family:'Microsoft YaHei','PingFang SC',sans-serif;color:#e0e6ed;padding:24px 16px}}
.wrap{{max-width:680px;margin:0 auto}}
.hdr{{text-align:center;padding:24px 0 16px;border-bottom:1px solid #1a2540;margin-bottom:20px}}
.hdr h1{{font-size:22px;color:#00d4ff;letter-spacing:1px;text-shadow:0 0 16px rgba(0,212,255,.25)}}
.hdr .sub{{color:#5a6a85;font-size:12px;margin-top:6px}}
.bar{{display:flex;gap:12px;margin-bottom:20px;flex-wrap:wrap}}
.bar .s{{flex:1;min-width:100px;background:#111827;border:1px solid #1a2540;border-radius:8px;padding:12px;text-align:center}}
.bar .s .n{{font-size:20px;color:#00d4ff;font-weight:700}}
.bar .s .l{{font-size:10px;color:#5a6a85;margin-top:3px}}
.best{{background:linear-gradient(135deg,#0d1f3a,#111827);border:2px solid #00d4ff;border-radius:10px;padding:16px;margin-bottom:20px;box-shadow:0 0 24px rgba(0,212,255,.12)}}
.best .bl{{font-size:10px;color:#00d4ff;letter-spacing:2px;margin-bottom:6px}}
.best .bm{{font-size:18px;font-weight:700;margin-bottom:8px}}
.best .bf{{color:#00ff88}}
.best .bd{{display:flex;gap:12px;font-size:12px;color:#8a9ab5;flex-wrap:wrap}}
.card{{background:#111827;border:1px solid #1a2540;border-radius:8px;padding:14px;margin-bottom:12px;transition:border-color .2s}}
.card:hover{{border-color:#00d4ff}}
.card .hd{{display:flex;align-items:center;gap:10px;margin-bottom:10px;padding-bottom:8px;border-bottom:1px solid #1a2540}}
.card .num{{background:#00d4ff;color:#0a0e1a;font-size:10px;font-weight:700;padding:2px 6px;border-radius:3px}}
.card .match{{font-size:15px;font-weight:600;flex:1}}
.card .time{{color:#5a6a85;font-size:11px}}
.card .stars{{color:#ffcc00;font-size:12px}}
.dims{{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:10px}}
.dim{{background:#0d1320;border-radius:5px;padding:8px;text-align:center}}
.dim .dl{{font-size:9px;color:#5a6a85;letter-spacing:1px}}
.dim .dv{{font-size:13px;font-weight:600;margin:3px 0}}
.dim .ds{{font-size:9px;color:#5a6a85}}
.meta{{display:flex;justify-content:space-between;font-size:10px;color:#5a6a85;padding-top:6px;border-top:1px solid #1a2540;margin-top:6px;flex-wrap:wrap;gap:4px}}
.foot{{text-align:center;padding:16px 0;color:#3a4a65;font-size:10px;border-top:1px solid #1a2540;margin-top:16px}}
.sec-hdr{{margin:8px 0 12px;padding-top:12px;border-top:1px dashed #1a2540}}
.sec-hdr h2{{font-size:15px;color:#00d4ff;letter-spacing:1px}}
.sec-hdr .sec-sub{{color:#5a6a85;font-size:10px;margin-top:3px}}
.cmp-bar{{display:flex;gap:12px;font-size:11px;color:#8a9ab5;margin-bottom:12px;flex-wrap:wrap}}
.cmp-card{{background:#111827;border:1px solid #1a2540;border-radius:8px;padding:12px;margin-bottom:10px}}
.cmp-hdr{{display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;padding-bottom:6px;border-bottom:1px solid #1a2540}}
.cmp-match{{font-size:14px;font-weight:600}}
.cmp-badge{{font-size:10px;padding:2px 8px;border:1px solid;border-radius:10px;font-weight:700}}
.cmp-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:8px}}
.cmp-cell{{background:#0d1320;border-radius:5px;padding:8px;text-align:center}}
.cl{{font-size:9px;color:#5a6a85;letter-spacing:1px}}
.cv{{font-size:12px;font-weight:600;margin:3px 0}}
.vs{{color:#3a4a65;font-size:10px}}
.cs{{font-size:9px;color:#5a6a85}}
.cmp-lines{{font-size:10px;color:#8a9ab5;padding:4px 0}}
.cmp-advice{{font-size:11px;padding-top:6px;border-top:1px solid #1a2540;color:#e0e6ed}}
.cmp-note{{font-size:9px;color:#3a4a65;margin:4px 0 12px;line-height:1.5}}
@media(max-width:560px){{.dims{{grid-template-columns:repeat(2,1fr)}}.cmp-grid{{grid-template-columns:1fr}}}}
</style></head><body><div class="wrap">
  <div class="hdr"><h1>NBA 预测简报</h1><div class="sub">{bj} · 模型 v1.0 + 训练闭环 + σ动态化 + 多源融合</div></div>
  <div class="bar">
    <div class="s"><div class="n">{len(analyzed)}</div><div class="l">预测场次</div></div>
    <div class="s"><div class="n">σ动态</div><div class="l">11/13/16</div></div>
    <div class="s"><div class="n">3源</div><div class="l">竞彩+DraftKings+预测市场</div></div>
    <div class="s"><div class="n">训练闭环</div><div class="l">每日进化</div></div>
  </div>
  {best_html}
  {build_compare_section(date_et)}
  {''.join(cards)}
  <div class="foot">预测仅供研究参考，不构成投注建议 · 自动生成 · 数据源: 历史数据集+ESPN+balldontlie+500网+预测市场</div>
</div></body></html>"""


if __name__ == "__main__":
    import json
    BASE = os.path.dirname(os.path.abspath(__file__))
    html = generate(datetime(2026, 12, 4), [])
    out = os.path.join(BASE, "test_report.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"test: {out} ({len(html)} bytes)")
