#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""generate_report_html — 科技风 HTML 报告生成器。

生成独立 HTML 文件，作为邮件附件发送。
风格：深色科技底 + 霓虹强调 + 数据卡片 + 四维度清晰呈现。
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta


def generate(date_et, analyzed, evo_text="", bpi=None) -> str:
    """生成科技风 HTML 报告。"""
    bt = date_et.strftime("%Y-%m-%d")
    bj = (date_et + timedelta(days=1)).strftime("%m-%d")

    # 排序：按置信分降序
    sorted_games = sorted(analyzed, key=lambda x: -(x.get("conf_score", 0) if isinstance(x.get("conf_score"), (int, float)) else 0))

    # 逐场卡片
    game_cards = []
    for x in sorted_games:
        away_cn = x.get("away_cn", x.get("away", ""))
        home_cn = x.get("home_cn", x.get("home", ""))
        p_home = x.get("p_home", 50) or 50
        p_away = 100 - p_home
        margin = x.get("margin", 0) or 0
        total = x.get("pred_total") or x.get("mkt_total") or 230
        # 预测比分
        t = total if isinstance(total, (int, float)) else 230
        hs = round((t + margin) / 2)
        as_ = round((t - margin) / 2)
        # 方向
        if p_home >= 65:
            direction, dir_color = f"主队 {home_cn}", "#00ff88"
        elif p_away >= 65:
            direction, dir_color = f"客队 {away_cn}", "#00ff88"
        elif p_home >= 55:
            direction, dir_color = f"主队 {home_cn} 偏热", "#ffcc00"
        elif p_away >= 55:
            direction, dir_color = f"客队 {away_cn} 偏热", "#ffcc00"
        else:
            direction, dir_color = "均势", "#aaa"
        # 信心
        abs_m = abs(margin)
        if abs_m >= 10:
            conf, conf_color, conf_sigma = "高", "#00ff88", 11
        elif abs_m >= 5:
            conf, conf_color, conf_sigma = "中", "#ffcc00", 13
        else:
            conf, conf_color, conf_sigma = "低", "#ff6666", 16
        # 多源共识
        fused = x.get("fused_prob")
        if fused:
            fp = fused["fused"]
            srcs = fused.get("sources", {})
            ws = fused.get("weights", {})
            src_names = {"jc": "竞彩", "dk": "DraftKings", "poly": "预测市场"}
            dirs = [v >= 0.5 for v in srcs.values()]
            if len(dirs) >= 2 and len(set(dirs)) == 1:
                consensus = "三源同向" if len(dirs) == 3 else "双源同向"
                cons_color = "#00ff88"
            else:
                consensus = "源间分歧"
                cons_color = "#ff6666"
            src_parts = " ".join(f"{src_names.get(k,k)} {v:.0%}" for k, v in srcs.items())
            fused_s = f"{fp:.0%}"
        else:
            consensus, cons_color, fused_s = "待接入", "#888", "—"
            src_parts = ""
        # 星级
        stars = x.get("stars", "")
        # 盘口
        line_home = x.get("line_home")
        line_s = f"让分 {home_cn} {'-' if line_home and line_home < 0 else '+'}{abs(line_home) if line_home else '—'}"
        # 近况
        away_rec = x.get("away_rec", "")
        home_rec = x.get("home_rec", "")

        game_cards.append(f"""
    <div class="game-card">
      <div class="game-header">
        <span class="game-num">{x.get('num','')}</span>
        <span class="game-match">{away_cn} @ {home_cn}</span>
        <span class="game-time">{x.get('time','')}</span>
        {'<span class="stars">'+stars+'</span>' if stars else ''}
      </div>
      <div class="dim-grid">
        <div class="dim dim-direction">
          <div class="dim-label">方向</div>
          <div class="dim-value" style="color:{dir_color}">{direction}</div>
          <div class="dim-sub">主 {p_home:.0f}% / 客 {p_away:.0f}%</div>
        </div>
        <div class="dim dim-margin">
          <div class="dim-label">幅度</div>
          <div class="dim-value">{away_cn} {as_} : {hs} {home_cn}</div>
          <div class="dim-sub">让分 {margin:+.1f}｜总分 {t:.0f}</div>
        </div>
        <div class="dim dim-confidence">
          <div class="dim-label">信心</div>
          <div class="dim-value" style="color:{conf_color}">{conf}</div>
          <div class="dim-sub">σ={conf_sigma}</div>
        </div>
        <div class="dim dim-consensus">
          <div class="dim-label">多源共识</div>
          <div class="dim-value" style="color:{cons_color}">{fused_s}（{consensus}）</div>
          <div class="dim-sub">{src_parts}</div>
        </div>
      </div>
      <div class="game-footer">
        <span>{line_s}</span>
        <span>{away_rec}｜{home_rec}</span>
      </div>
    </div>""")

    # 最优选择
    best = sorted_games[0] if sorted_games else None
    best_html = ""
    if best:
        away_cn = best.get("away_cn", "")
        home_cn = best.get("home_cn", "")
        p_home = best.get("p_home", 50) or 50
        p_away = 100 - p_home
        margin = best.get("margin", 0) or 0
        fav = home_cn if p_home > 50 else away_cn
        stars = best.get("stars", "")
        best_html = f"""
    <div class="best-card">
      <div class="best-label">最优选择</div>
      <div class="best-match">{away_cn} @ {home_cn} → <span class="best-fav">{fav}</span></div>
      <div class="best-dims">
        <span>方向 {fav} {max(p_home,p_away):.0f}%</span>
        <span>幅度 {margin:+.1f}</span>
        <span>信心 {'高' if abs(margin)>=10 else '中' if abs(margin)>=5 else '低'}</span>
        <span>{'⭐' if stars else ''} {stars}</span>
      </div>
    </div>"""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NBA 预测简报 · {bj}</title>
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{
  background: #0a0e1a;
  font-family: 'SF Mono', 'Cascadia Code', 'Consolas', 'Microsoft YaHei', monospace;
  color: #e0e6ed;
  padding: 30px 20px;
}}
.container {{ max-width: 800px; margin: 0 auto; }}
.header {{
  text-align: center;
  padding: 30px 0 20px;
  border-bottom: 1px solid #1a2540;
  margin-bottom: 24px;
}}
.header h1 {{
  font-size: 26px;
  color: #00d4ff;
  letter-spacing: 2px;
  text-shadow: 0 0 20px rgba(0,212,255,0.3);
}}
.header .sub {{
  color: #5a6a85;
  font-size: 13px;
  margin-top: 8px;
}}
.stats-bar {{
  display: flex;
  gap: 16px;
  margin-bottom: 24px;
  flex-wrap: wrap;
}}
.stat {{
  flex: 1;
  min-width: 120px;
  background: #111827;
  border: 1px solid #1a2540;
  border-radius: 8px;
  padding: 14px;
  text-align: center;
}}
.stat .num {{ font-size: 24px; color: #00d4ff; font-weight: 700; }}
.stat .label {{ font-size: 11px; color: #5a6a85; margin-top: 4px; }}
.game-card {{
  background: #111827;
  border: 1px solid #1a2540;
  border-radius: 10px;
  padding: 18px;
  margin-bottom: 16px;
  transition: border-color 0.2s;
}}
.game-card:hover {{ border-color: #00d4ff; }}
.game-header {{
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 14px;
  padding-bottom: 10px;
  border-bottom: 1px solid #1a2540;
}}
.game-num {{
  background: #00d4ff;
  color: #0a0e1a;
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 4px;
}}
.game-match {{ font-size: 16px; font-weight: 600; color: #e0e6ed; flex: 1; }}
.game-time {{ color: #5a6a85; font-size: 12px; }}
.stars {{ color: #ffcc00; font-size: 14px; }}
.dim-grid {{
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 10px;
  margin-bottom: 12px;
}}
.dim {{
  background: #0d1320;
  border-radius: 6px;
  padding: 10px;
  text-align: center;
}}
.dim-label {{ font-size: 10px; color: #5a6a85; text-transform: uppercase; letter-spacing: 1px; }}
.dim-value {{ font-size: 14px; font-weight: 600; margin: 4px 0; }}
.dim-sub {{ font-size: 10px; color: #5a6a85; }}
.game-footer {{
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  color: #5a6a85;
  padding-top: 8px;
  border-top: 1px solid #1a2540;
}}
.best-card {{
  background: linear-gradient(135deg, #0d1f3a, #111827);
  border: 2px solid #00d4ff;
  border-radius: 12px;
  padding: 20px;
  margin-bottom: 24px;
  box-shadow: 0 0 30px rgba(0,212,255,0.15);
}}
.best-label {{
  font-size: 11px;
  color: #00d4ff;
  letter-spacing: 2px;
  margin-bottom: 8px;
}}
.best-match {{ font-size: 20px; font-weight: 700; margin-bottom: 10px; }}
.best-fav {{ color: #00ff88; }}
.best-dims {{
  display: flex;
  gap: 16px;
  font-size: 13px;
  color: #8a9ab5;
  flex-wrap: wrap;
}}
.footer {{
  text-align: center;
  padding: 20px 0;
  color: #3a4a65;
  font-size: 11px;
  border-top: 1px solid #1a2540;
  margin-top: 20px;
}}
@media (max-width: 600px) {{
  .dim-grid {{ grid-template-columns: repeat(2, 1fr); }}
}}
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <h1>NBA 预测简报</h1>
    <div class="sub">北京 {bj} · 模型 v1.0 + 训练闭环校准 + σ动态化 + 多源融合</div>
  </div>
  <div class="stats-bar">
    <div class="stat"><div class="num">{len(analyzed)}</div><div class="label">预测场次</div></div>
    <div class="stat"><div class="num">σ动态</div><div class="label">11/13/16</div></div>
    <div class="stat"><div class="num">3源</div><div class="label">竞彩+DraftKings+预测市场</div></div>
    <div class="stat"><div class="num">训练闭环</div><div class="label">每日进化</div></div>
  </div>
  {best_html}
  {''.join(game_cards)}
  <div class="footer">
    预测仅供研究参考，不构成投注建议 · 自动生成 · 数据源: 历史数据集+ESPN+balldontlie+500网+预测市场
  </div>
</div>
</body>
</html>"""
    return html


if __name__ == "__main__":
    import json
    BASE = os.path.dirname(os.path.abspath(__file__))
    led = json.load(open(os.path.join(BASE, "nba_predictions_log.json"), encoding="utf-8"))
    from datetime import datetime
    html = generate(datetime(2026, 12, 4), [])
    out = os.path.join(BASE, "test_report.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"test: {out} ({len(html)} bytes)")
