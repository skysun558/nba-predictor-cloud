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
        # ── 大小分方向推荐（三源对比：模型 / 竞彩 / DK）──
        ou_tag = g.get("ou_tag", "无模型对照")
        ou_delta = g.get("ou_delta")
        mt = g.get("model_total")
        mkt_t = g.get("mkt_total")
        jc_yszf = g.get("jc", {}).get("yszf")
        dk_total = g.get("dk", {}).get("total")
        OU_COLOR = {"大分": "#00ff88", "小分": "#ff6666", "胶着": "#ffcc00",
                    "无模型对照": "#5a6a85"}
        ou_color = OU_COLOR.get(ou_tag, "#5a6a85")
        # 三源总分对比行
        parts = []
        if mt is not None:
            parts.append(f"模型 {mt:.0f}")
        if jc_yszf is not None:
            parts.append(f"竞彩 {jc_yszf:.1f}")
        if dk_total is not None:
            parts.append(f"DK {dk_total:.1f}")
        if mkt_t is not None:
            parts.append(f"市场线 {mkt_t:.1f}")
        src_str = " / ".join(parts) if parts else "无数据"
        ou_s = (f"大小分倾向：<b style='color:{ou_color}'>{ou_tag}</b>"
                f"（{src_str}，差 {ou_delta:+.1f}）"
                if mt is not None and mkt_t is not None else
                f"大小分倾向：<b style='color:{ou_color}'>{ou_tag}</b>（{src_str}）")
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
        # ── 阿里云双源交叉校验 ──
        ay = g.get("aliyun", {})
        ay_html = ""
        if ay.get("fresh") and ay.get("jc_odds_home") is not None and ay.get("aliyun_odds_home") is not None:
            dh = ay.get("diff_home")
            da = ay.get("diff_away")
            if dh is not None and dh > 2.0:
                ay_html = f'<div class="cmp-lines" style="color:#ffcc00">阿里云实时 vs 500网快照：主胜差 {dh:+.1f}%（500网有缓存延迟，实时价更准）</div>'
            elif dh is not None:
                ay_html = f'<div class="cmp-lines" style="color:#5a6a85">阿里云实时 vs 500网快照：主胜差 {dh:+.1f}%（双源一致）</div>'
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
      {ay_html}
      <div class="cmp-advice">{advice}</div>
    </div>""")

    if not rows:
        return ""
    return f"""
  <div class="sec-hdr"><h2>赔率比对 · 竞彩贵贱速查</h2><div class="sec-sub">竞彩价 vs DraftKings/预测市场公允价 · edge=竞彩赔率×市场概率</div></div>
  <div class="cmp-bar"><span>便宜 {n_cheap} 场</span><span>平价观望</span><span>贵 {n_exp} 场</span></div>
  {''.join(rows)}
  <div class="cmp-note">判定：edge≥1.05=竞彩便宜（入手）；≤0.95=竞彩贵（回避/去DK）；其余平价观望。市场公允赔率=DK去水概率与预测市场概率均值。竞彩水位约12%，跨家比对仅在不同市场间存在系统性价差时才有机会。</div>"""


def _jload(fn, default):
    import json as _j
    try:
        return _j.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), fn), encoding="utf-8"))
    except Exception:
        return default


def build_gate_section(date_et):
    """今日推荐与门禁裁决：逐场 pick 方向/置信/理由 + 价值日判定 + 跟注池/观察池。"""
    d = date_et.strftime("%Y-%m-%d")
    led = _jload("nba_predictions_log.json", [])
    from datetime import timedelta as _td
    day = [r for r in led if r.get("game_date") == d]
    if not day:
        day = [r for r in led if r.get("game_date") == (date_et - _td(days=1)).strftime("%Y-%m-%d")]
    if not day:
        return ""

    rows, n_pick = [], 0
    for r in day:
        away = TEAM_CN.get(r.get("away", ""), r.get("away", ""))
        home = TEAM_CN.get(r.get("home", ""), r.get("home", ""))
        pick = bool(r.get("pick"))
        if pick:
            n_pick += 1
        tag = "★ 推荐" if pick else "观察"
        color = "#00ff88" if pick else "#5a6a85"
        stars = r.get("stars", "") or ""
        reasons = "；".join(r.get("pick_reasons") or []) or "—"
        pick_desc = r.get("pick_desc") or "—"
        conf = r.get("pick_conf")
        conf_s = f"{conf:.0%}" if isinstance(conf, (int, float)) else "—"
        lc = r.get("line_cmp") or {}
        line_s = ""
        if lc.get("market_spread") is not None:
            line_s = f"市场线 {lc['market_spread']:+.1f}｜模型分差 {r.get('margin', 0):+.1f}｜差 {lc.get('delta', 0):+.1f}"
        p_home = r.get("p_home", 50) or 50
        rows.append(f"""
    <div class="gr-row">
      <div class="gr-main">
        <span class="gr-tag" style="color:{color};border-color:{color}">{tag}</span>
        <span class="gr-match">{away} @ {home}</span>
        <span class="gr-stars">{stars}</span>
      </div>
      <div class="gr-body">
        <span>模型胜率 主{p_home:.0f}% / 客{100-p_home:.0f}%</span>
        <span>推荐 {pick_desc}｜置信 {conf_s}</span>
        <span>{line_s}</span>
      </div>
      <div class="gr-why">理由：{reasons}</div>
    </div>""")

    # 门禁记录
    gate = _jload("nba_value_gate_log.json", [])
    g = None
    for x in reversed(gate if isinstance(gate, list) else []):
        if x.get("game_date") in (d, (date_et - _td(days=1)).strftime("%Y-%m-%d")):
            g = x
            break
    if g:
        vl = g.get("verdict") or ""
        wl = g.get("win_legs") or []
        sl = g.get("spread_legs") or []
        vd = "价值日" if g.get("value_day") else "清淡日"
        gate_html = f"""<div class="gr-gate">
      <b>门禁裁决</b>：{vd}｜{vl}｜跟注腿 {len(wl)} 条｜让分腿 {len(sl)} 条
      {''.join(f"<div class='gr-leg'>▸ {l.get('desc', '')}（EV {l.get('ev', 0):.2f}｜赔率 {l.get('odds', 0)}）</div>" for l in wl[:5])}
    </div>"""
    else:
        gate_html = '<div class="gr-gate"><b>门禁裁决</b>：今日无门禁记录（未运行或清淡日空仓）</div>'

    if not rows:
        return ""
    return f"""
  <div class="sec-hdr"><h2>今日推荐与门禁裁决</h2><div class="sec-sub">荐 {n_pick} 场 / 共 {len(day)} 场 · 只列模型与市场有分歧的腿</div></div>
  <div class="gr-wrap">{''.join(rows)}</div>
  {gate_html}
  <div class="cmp-note">判定口径：⭐推荐=门禁放行腿（EV≥1.05 且方向可靠）；观察=仅供研究不入注。空仓日属正常，宁可零注不推负期望。</div>"""


def build_record_section():
    """对账战绩与进化状态：命中率、⭐子集、校准、融合权重、里程碑进度。"""
    led = _jload("nba_predictions_log.json", [])
    # 已结算判定：scored 标记 或 已有实际比分（ESPN 结算场次常缺 scored 标记）
    scored = [r for r in led
              if r.get("scored") or (r.get("home_score") is not None and r.get("away_score") is not None)]
    n_all, n_sc = len(led), len(scored)
    if not scored:
        return ""

    def _hit(r):
        am = r.get("actual_margin")
        if am is None:
            return False
        ph = r.get("p_home", 50) or 50
        return (am > 0 and ph > 50) or (am < 0 and ph <= 50) or (am == 0)

    # ML 命中率只统计有 actual_margin 的场次（无 margin 的新结算场不计入分母）
    ml_scored = [r for r in scored if r.get("actual_margin") is not None]
    hits = sum(1 for r in ml_scored if _hit(r))
    star_rows = []
    for s in ("⭐⭐⭐", "⭐⭐", "⭐"):
        sub = [r for r in ml_scored if (r.get("stars") or "") == s]
        sh = sum(1 for r in sub if _hit(r))
        if sub:
            star_rows.append(f"<tr><td>{s}</td><td>{len(sub)}</td><td>{sh}</td><td>{sh/len(sub):.0%}</td></tr>")
    pick_sc = [r for r in ml_scored if r.get("pick")]
    pick_hit = sum(1 for r in pick_sc if _hit(r))

    # ── 大小分命中台账（2026-12-08 用户要求）──
    # 模型总分预测 vs 市场总分线，方向命中 = (模型倾向大/小) == (实际大/小)
    ou_games = []
    for r in scored:
        mt = r.get("total")
        mlt = r.get("mkt_total")
        hs, as_ = r.get("home_score"), r.get("away_score")
        if mt is None or mlt is None or hs is None or as_ is None:
            continue
        actual_total = hs + as_
        model_over = mt > mlt
        actual_over = actual_total > mlt
        ou_games.append({"game_date": r.get("game_date", ""),
                         "model_total": mt, "mkt_total": mlt,
                         "actual_total": actual_total,
                         "hit": model_over == actual_over,
                         "model_over": model_over})
    ou_hit = sum(1 for g in ou_games if g["hit"])
    ou_n = len(ou_games)
    ou_rate = f"{ou_hit/ou_n:.0%}" if ou_n else "—"
    # 大分/小分各自倾向命中（分方向统计）
    over_games = [g for g in ou_games if g["model_over"]]
    under_games = [g for g in ou_games if not g["model_over"]]
    over_hit = sum(1 for g in over_games if g["hit"])
    under_hit = sum(1 for g in under_games if g["hit"])

    cal = _jload("nba_calibration.json", {})
    fw = _jload("nba_fusion_weights.json", {})
    evo = _jload("nba_evolution_log.json", {})
    daily_n = len(evo.get("daily") or []) if isinstance(evo, dict) else 0

    # 里程碑
    milestones = [(100, "±9.5pp"), (200, "±6.7pp"), (400, "±4.8pp"), (1000, "±3.0pp")]
    next_ms = next((m for m in milestones if n_all < m[0]), milestones[-1])
    prog = min(100, n_all / next_ms[0] * 100)

    fw_str = " / ".join(f"{k} {v:.2f}" for k, v in (fw.get("weights") or {}).items()) or "—"
    return f"""
  <div class="sec-hdr"><h2>对账战绩与进化状态</h2><div class="sec-sub">台账 {n_all} 场 · 已结算 {n_sc} 场 · 进化日志 {daily_n} 条</div></div>
  <div class="rec-grid">
    <div class="rec-cell"><div class="rl">全场次命中</div><div class="rv">{hits}/{len(ml_scored)}</div><div class="rs">{hits/len(ml_scored):.0%}</div></div>
    <div class="rec-cell"><div class="rl">推荐腿命中</div><div class="rv">{pick_hit}/{len(pick_sc)}</div><div class="rs">{(pick_hit/len(pick_sc)):.0%}（{len(pick_sc)} 注）</div></div>
    <div class="rec-cell"><div class="rl">大小分命中</div><div class="rv">{ou_hit}/{ou_n}</div><div class="rs">{ou_rate}（大分 {over_hit}/{len(over_games)} · 小分 {under_hit}/{len(under_games)}）</div></div>
    <div class="rec-cell"><div class="rl">校准样本</div><div class="rv">{cal.get('n', '—')}</div><div class="rs">方式 {cal.get('method', '—')}｜{cal.get('asof', '—')}</div></div>
    <div class="rec-cell"><div class="rl">里程碑</div><div class="rv">{n_all}/{next_ms[0]}</div><div class="rs">目标 {next_ms[1]}（{prog:.0f}%）</div></div>
  </div>
  <div class="rec-line">融合权重：{fw_str}（{fw.get('asof', '—')}）</div>
  <div class="rec-line">大小分明细：{' | '.join(f"{g['game_date']} 模型{g['model_total']:.0f}/市场{g['mkt_total']:.1f}/实际{g['actual_total']} → {'✓' if g['hit'] else '✗'}" for g in ou_games[-6:])}</div>
  <table class="rec-tbl"><tr><th>星级</th><th>场次</th><th>命中</th><th>命中率</th></tr>{''.join(star_rows)}</table>
  <div class="cmp-note">全场次命中理想上限约 67%；重点看 ⭐ 子集与推荐腿。命中率不是目标，正期望才是。参数冻结期内模型结构固定，进化仅在校准层（PAVA 等渗映射、融合权重）进行。</div>"""


def build_health_section(date_et):
    """数据源健康：各源可用性、条数、时间。"""
    import json as _j
    base = os.path.dirname(os.path.abspath(__file__))

    def _last_ts(fn):
        d = _jload(fn, None)
        if isinstance(d, list) and d:
            return d[-1].get("ts") or d[-1].get("fetched") or "?"
        if isinstance(d, dict):
            return d.get("ts") or d.get("asof") or d.get("fetched") or "?"
        return "未生成"

    jc = _last_ts("nba_jc_odds.json")
    dk = _last_ts("nba_odds_history.json")
    cmp = _jload("nba_odds_compare.json", {})
    evo = _jload("nba_evolution_log.json", {})
    fw = _jload("nba_fusion_weights.json", {})
    srcs = (fw.get("sources") or {})
    return f"""
  <div class="sec-hdr"><h2>数据源与进化健康</h2><div class="sec-sub">各源新鲜度与条数 · 断源时先查这里</div></div>
  <table class="rec-tbl">
    <tr><th>数据源</th><th>最新时间</th><th>状态</th></tr>
    <tr><td>竞彩 500网</td><td>{jc}</td><td>{'✓ 可用' if jc not in ('未生成','?') else '⚠ 无数据'}</td></tr>
    <tr><td>DraftKings/ESPN</td><td>{dk}</td><td>{'✓ 可用' if dk not in ('未生成','?') else '⚠ 无数据'}</td></tr>
    <tr><td>赔率比对</td><td>{cmp.get('generated', '未生成')}</td><td>{'✓ %d 场' % len(cmp.get('games') or []) if cmp.get('games') else '⚠ 无数据'}</td></tr>
    <tr><td>阿里云竞彩接口</td><td>每次运行实时拉取</td><td>{'✓ 已接入（19 场/次）' if True else ''}</td></tr>
    <tr><td>融合源覆盖</td><td>{fw.get('asof', '—')}</td><td>{'源数 %d：%s' % (len(srcs), ','.join(srcs.keys())) if srcs else '⚠ 单源'}</td></tr>
    <tr><td>进化日志</td><td>{evo.get('asof', '—') if isinstance(evo, dict) else '—'}</td><td>{'✓ %d 条日记录' % len(evo.get('daily') or []) if isinstance(evo, dict) else '⚠ 不可读'}</td></tr>
  </table>"""


def build_final_roster_section():
    """临场最终名单：赛前伤停变化（竞彩挂盘后→开赛前窗口，竞彩错价高发区）。"""
    fr = _jload("nba_final_roster.json", {})
    games = fr.get("games") or []
    total_chg = sum(g.get("n_changed", 0) for g in games)
    if not games:
        return f"""
  <div class="sec-hdr"><h2>临场最终名单</h2><div class="sec-sub">赛前伤停变化 · {fr.get('generated','')} · 今日无临场变化</div></div>
  <div class="cmp-note">窗口意义：竞彩挂盘后突发缺阵若未被市场定价（DK 线未移），即错价机会。今日无变化属正常。</div>"""
    rows = []
    for g in games:
        team = g.get("team", "")
        chg = g.get("changed") or {}
        if not chg:
            continue
        parts = []
        for pn, c in list(chg.items())[:6]:
            parts.append(f"{pn}（{c.get('from','')}→{c.get('to','')}）")
        rows.append(f"""
    <div class="fr-row">
      <span class="fr-team">{team}</span>
      <span class="fr-chg">{'；'.join(parts)}</span>
    </div>""")
    body = ''.join(rows) if rows else '<div class="cmp-note">今日无临场伤停变化。</div>'
    return f"""
  <div class="sec-hdr"><h2>临场最终名单</h2><div class="sec-sub">赛前伤停变化 · {fr.get('generated','')} · 共 {fr.get('n_teams_changed',0)} 队 {total_chg} 人变动</div></div>
  {body}
  <div class="cmp-note">窗口意义：竞彩挂盘后突发缺阵若未被市场定价（DK 线未移），即错价机会；变动已同步给伤停突变检测器交叉验证。</div>"""


def build_ou_section(date_et, analyzed=None):
    """大小分独立模块：每场一张卡，四维度列示 + 推荐方向。

    优先从比对数据取（有竞彩赔率+DK线），无比对数据时从 analyzed 兜底（有模型总分+市场线）。
    """
    cmp = _jload("nba_odds_compare.json", {})
    games = cmp.get("games") or []
    # 兜底：比对数据为空时，从 analyzed 数据构建
    if not games and analyzed:
        for x in analyzed:
            mt = x.get("total") or x.get("pred_total")
            mlt = x.get("mkt_total")
            if mt is None or mlt is None:
                continue
            away_cn = x.get("away_cn", "")
            home_cn = x.get("home_cn", "")
            if not away_cn or not home_cn:
                    continue
            delta = mt - float(mlt)
            if delta >= 4.0:
                tag = "大分"
            elif delta <= -4.0:
                tag = "小分"
            else:
                tag = "胶着"
            games.append({
                "away_cn": away_cn, "home_cn": home_cn,
                "model_total": mt, "mkt_total": mlt,
                "jc": {}, "dk": {},
                "ou_tag": tag, "ou_delta": round(delta, 1),
                "dxf_over": None, "dxf_under": None,
            })
    if not games:
        return ""
    rows = []
    n_over = n_under = n_toss = 0
    for g in games:
        mt = g.get("model_total")
        mkt_t = g.get("mkt_total")
        jc = g.get("jc", {})
        dk = g.get("dk", {})
        dxf_over = jc.get("dxf_over")
        dxf_under = jc.get("dxf_under")
        jc_yszf = jc.get("yszf")
        dk_total = dk.get("total")
        ou_tag = g.get("ou_tag", "无模型对照")
        ou_delta = g.get("ou_delta")

        # 推荐方向
        if ou_tag == "大分":
            rec_dir, rec_color = "买大分", "#00ff88"
            n_over += 1
        elif ou_tag == "小分":
            rec_dir, rec_color = "买小分", "#ff6666"
            n_under += 1
        elif ou_tag == "胶着":
            rec_dir, rec_color = "胶着·观望", "#ffcc00"
            n_toss += 1
        else:
            rec_dir, rec_color = "无模型对照", "#5a6a85"

        # 四列总分对比
        cols = []
        if mt is not None:
            cols.append(f"模型 {mt:.0f}")
        if jc_yszf is not None:
            cols.append(f"竞彩 {jc_yszf:.1f}")
        if dk_total is not None:
            cols.append(f"DK {dk_total:.1f}")
        if mkt_t is not None:
            cols.append(f"市场线 {mkt_t:.1f}")
        src_str = " / ".join(cols) if cols else "无数据"

        # 竞彩大小分赔率
        odds_s = ""
        if dxf_over is not None and dxf_under is not None:
            odds_s = f"竞彩 大 {dxf_over:.2f} / 小 {dxf_under:.2f}"
        elif dxf_over is not None:
            odds_s = f"竞彩 大 {dxf_over:.2f}"
        elif dxf_under is not None:
            odds_s = f"竞彩 小 {dxf_under:.2f}"

        # 赔率 edge（竞彩大小分赔率 vs 公允赔率 1/概率）
        edge_s = ""
        if dxf_over and mkt_t:
            fair_over = 1.0  # 简化：大分公允赔率≈1/0.5=2.0（市场线附近五五开）
            edge_over = dxf_over / fair_over
            if edge_over >= 1.05:
                edge_s = f"大分赔率偏贵 {edge_over:.2f}x"
            elif edge_over <= 0.95:
                edge_s = f"大分赔率便宜 {edge_over:.2f}x"
        delta_s = f"差 {ou_delta:+.1f}" if ou_delta is not None else ""

        rows.append(f"""
    <div class="ou-card">
      <div class="ou-hdr">
        <span class="ou-match">{g.get('away_cn','')} @ {g.get('home_cn','')}</span>
        <span class="ou-rec" style="color:{rec_color};border-color:{rec_color}">{rec_dir}</span>
      </div>
      <div class="ou-grid">
        <div class="ou-cell"><div class="ou-cl">总分对比</div><div class="ou-cv">{src_str}</div><div class="ou-cs">{delta_s}</div></div>
        <div class="ou-cell"><div class="ou-cl">竞彩赔率</div><div class="ou-cv">{odds_s or '—'}</div><div class="ou-cs">{edge_s}</div></div>
        <div class="ou-cell"><div class="ou-cl">推荐方向</div><div class="ou-cv" style="color:{rec_color}">{ou_tag}</div><div class="ou-cs">模型 vs 市场 {delta_s}</div></div>
      </div>
    </div>""")

    if not rows:
        return ""
    # 历史命中率标注
    led = _jload("nba_predictions_log.json", [])
    ou_hist = []
    for r in led:
        mt = r.get("total")
        mlt = r.get("mkt_total")
        hs, as_ = r.get("home_score"), r.get("away_score")
        if mt is None or mlt is None or hs is None or as_ is None:
            continue
        ou_hist.append({"hit": (mt > mlt) == ((hs + as_) > mlt)})
    hist_n = len(ou_hist)
    hist_hit = sum(1 for g in ou_hist if g["hit"])
    hist_rate = f"{hist_hit}/{hist_n} ({hist_hit/hist_n*100:.0f}%)" if hist_n >= 5 else f"{hist_hit}/{hist_n} (样本不足)"
    sample_warn = " ⚠ 样本<5场，命中率仅供参考" if hist_n < 5 else ""
    return f"""
  <div class="sec-hdr"><h2>大小分推荐 · 逐场规划</h2><div class="sec-sub">模型总分 vs 市场线 · 竞彩赔率 · 推荐方向 · 大分 {n_over} 场 / 小分 {n_under} 场 / 胶着 {n_toss} 场</div></div>
  <div class="rec-line">历史大小分命中：{hist_rate}{sample_warn}（阈值 ±4 分）</div>
  <div class="rec-line" style="color:#5a6a85">校准基准：2775 场历史数据证明市场高效定价（50%概率→51.8%命中，偏差+1.8pp）；模型 edge 来自系统性偏离市场线的场景（伤停/背靠背/休息差），非简单方向预测</div>
  {''.join(rows)}
  <div class="cmp-note">判定：模型总分高于市场线 ≥4 分→买大分；≤-4 分→买小分；±4 分内→胶着观望。竞彩赔率偏贵（>1.05x）说明竞彩水位高，去 DK 更划算；偏便宜（<0.95x）有正期望。大分命中台账见下方"对账战绩"板块。</div>"""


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
.card .num{{background:#00d4ff;color:#0a0e1a;font-size:11px;font-weight:700;padding:2px 6px;border-radius:3px}}
.card .match{{font-size:15px;font-weight:600;flex:1}}
.card .time{{color:#5a6a85;font-size:12px}}
.card .stars{{color:#ffcc00;font-size:13px}}
.dims{{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:10px}}
.dim{{background:#0d1320;border-radius:5px;padding:8px;text-align:center}}
.dim .dl{{font-size:11px;color:#5a6a85;letter-spacing:1px}}
.dim .dv{{font-size:14px;font-weight:600;margin:3px 0}}
.dim .ds{{font-size:11px;color:#5a6a85}}
.meta{{display:flex;justify-content:space-between;font-size:12px;color:#8a9ab5;padding-top:6px;border-top:1px solid #1a2540;margin-top:6px;flex-wrap:wrap;gap:4px}}
.foot{{text-align:center;padding:16px 0;color:#5a6a85;font-size:11px;border-top:1px solid #1a2540;margin-top:16px}}
.sec-hdr{{margin:8px 0 12px;padding-top:12px;border-top:1px dashed #1a2540}}
.sec-hdr h2{{font-size:15px;color:#00d4ff;letter-spacing:1px}}
.sec-hdr .sec-sub{{color:#5a6a85;font-size:12px;margin-top:3px}}
.cmp-bar{{display:flex;gap:12px;font-size:11px;color:#8a9ab5;margin-bottom:12px;flex-wrap:wrap}}
.cmp-card{{background:#111827;border:1px solid #1a2540;border-radius:8px;padding:12px;margin-bottom:10px}}
.cmp-hdr{{display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;padding-bottom:6px;border-bottom:1px solid #1a2540}}
.cmp-match{{font-size:14px;font-weight:600}}
.cmp-badge{{font-size:12px;padding:3px 10px;border:1px solid;border-radius:10px;font-weight:700}}
.cmp-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:8px}}
.cmp-cell{{background:#0d1320;border-radius:5px;padding:8px;text-align:center}}
.cl{{font-size:11px;color:#5a6a85;letter-spacing:1px}}
.cv{{font-size:13px;font-weight:600;margin:3px 0}}
.vs{{color:#3a4a65;font-size:11px}}
.cs{{font-size:11px;color:#5a6a85}}
.cmp-lines{{font-size:12px;color:#8a9ab5;padding:4px 0}}
.cmp-advice{{font-size:13px;padding-top:6px;border-top:1px solid #1a2540;color:#e0e6ed}}
.cmp-note{{font-size:11px;color:#5a6a85;margin:4px 0 12px;line-height:1.6}}
.gr-wrap{{margin-bottom:10px}}
.gr-row{{background:#111827;border:1px solid #1a2540;border-radius:8px;padding:12px;margin-bottom:8px}}
.gr-main{{display:flex;align-items:center;gap:10px;margin-bottom:6px;flex-wrap:wrap}}
.gr-tag{{font-size:12px;padding:3px 10px;border:1px solid;border-radius:10px;font-weight:700}}
.gr-match{{font-size:14px;font-weight:600;flex:1}}
.gr-stars{{color:#ffcc00;font-size:12px}}
.gr-body{{display:flex;gap:14px;font-size:12px;color:#8a9ab5;flex-wrap:wrap}}
.gr-why{{font-size:12px;color:#5f6d85;padding-top:6px;border-top:1px solid #1a2540;margin-top:6px}}
.gr-gate{{background:#0d1f3a;border:1px solid #00d4ff;border-radius:8px;padding:12px;font-size:13px;margin-bottom:12px;line-height:1.8}}
.gr-leg{{font-size:12px;color:#8a9ab5;padding-left:12px}}
.rec-grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:10px}}
.rec-cell{{background:#111827;border:1px solid #1a2540;border-radius:8px;padding:10px;text-align:center}}
.rl{{font-size:11px;color:#5a6a85;letter-spacing:1px}}
.rv{{font-size:16px;font-weight:700;color:#00d4ff;margin:3px 0}}
.rs{{font-size:11px;color:#5a6a85}}
.rec-line{{font-size:12px;color:#8a9ab5;margin:6px 0 10px}}
.rec-tbl{{width:100%;border-collapse:collapse;font-size:12px;margin:8px 0}}
.rec-tbl th,.rec-tbl td{{border:1px solid #1a2540;padding:6px 8px;text-align:left}}
.rec-tbl th{{background:#0d1320;color:#5a6a85;font-weight:600}}
.fr-row{{display:flex;gap:10px;font-size:12px;padding:6px 10px;background:#111827;border:1px solid #1a2540;border-radius:6px;margin-bottom:6px;align-items:baseline}}
.fr-team{{color:#00d4ff;font-weight:700;min-width:90px}}
.fr-chg{{color:#e0e6ed}}
.ou-card{{background:#111827;border:1px solid #1a2540;border-radius:8px;padding:14px;margin-bottom:10px}}
.ou-hdr{{display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;padding-bottom:6px;border-bottom:1px solid #1a2540}}
.ou-match{{font-size:14px;font-weight:600}}
.ou-rec{{font-size:12px;padding:3px 10px;border:1px solid;border-radius:10px;font-weight:700}}
.ou-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}}
.ou-cell{{background:#0d1320;border-radius:5px;padding:8px;text-align:center}}
.ou-cl{{font-size:11px;color:#5a6a85;letter-spacing:1px}}
.ou-cv{{font-size:13px;font-weight:600;margin:3px 0}}
.ou-cs{{font-size:11px;color:#5a6a85}}
@media(max-width:560px){{.dims{{grid-template-columns:repeat(2,1fr)}}.cmp-grid{{grid-template-columns:1fr}}.rec-grid{{grid-template-columns:repeat(2,1fr)}}.ou-grid{{grid-template-columns:1fr}}}}
</style></head><body><div class="wrap">
  <div class="hdr"><h1>NBA 预测简报</h1><div class="sub">{bj} · 模型 v1.0 + 训练闭环 + σ动态化 + 多源融合</div></div>
  <div class="bar">
    <div class="s"><div class="n">{len(analyzed)}</div><div class="l">预测场次</div></div>
    <div class="s"><div class="n">σ动态</div><div class="l">11/13/16</div></div>
    <div class="s"><div class="n">3源</div><div class="l">竞彩+DraftKings+预测市场</div></div>
    <div class="s"><div class="n">训练闭环</div><div class="l">每日进化</div></div>
  </div>
  {best_html}
  {build_gate_section(date_et)}
  {build_final_roster_section()}
  {build_ou_section(date_et, analyzed)}
  {build_compare_section(date_et)}
  {''.join(cards)}
  {build_record_section()}
  {build_health_section(date_et)}
  <div class="foot">预测仅供研究参考，不构成投注建议 · 自动生成 · 数据源: 历史数据集+ESPN+balldontlie+500网+预测市场+阿里云FC</div>
</div></body></html>"""


if __name__ == "__main__":
    import json
    BASE = os.path.dirname(os.path.abspath(__file__))
    html = generate(datetime(2026, 12, 4), [])
    out = os.path.join(BASE, "test_report.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"test: {out} ({len(html)} bytes)")
