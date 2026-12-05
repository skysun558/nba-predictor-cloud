# -*- coding: utf-8 -*-
"""
nba_value_gate.py — NBA 盈利门禁 (Value Gate)
================================================================
把 2026-10-29 用户定稿的盈利导向判断准则封装为独立脚本。
下注前直接运行（或双击 NBA价值门禁.bat），输出"跟/不跟"最终裁决：

  python nba_value_gate.py                       # 默认美东今天的场次
  python nba_value_gate.py --date 2026-10-29     # 指定美东比赛日

判断准则（宁缺毋滥 · 全部内置，不靠人工自觉；2026-10-29 评审修订版）：
  A 价值日判定：任一场存在 [≥8pp 模型-机构分歧 | 看低信号 fade]
    → 价值日；否则 = 清淡日 → 整体建议空仓
    （⭐星级是模型自评、非独立证据，不作价值信号源——防自循环）
  B 独赢腿准入：价值信号场 + EV≥1.05 + 赔率≥1.20 + 非看高方向
    （EV = 模型概率 × 赔率，纯口径；1.05 留 ~3pp 校准误差缓冲。
     方向可靠性如"看低子集回测76%"仅作展示，不进 EV）
  C 让分腿准入：价值信号场 + 覆盖概率×1.75（保守假设，真实约1.85~1.95）≥ 1.05
  D 组合 EV：准入腿两两相乘；一条合格腿都没有 → 明确输出"今日空仓"
  E ⭐脚本推荐单独展示（主 KPI 跟踪），但不因⭐身份豁免 EV 检查
  F 已开赛场次标注 ⛔ 并排除（竞彩停售）

数据：当日预测台账 + 500 网竞彩最新线（盘口会动，以下注前最新线计算 EV；
      竞彩未挂盘时降级 ESPN/DK 线——此时无独赢赔率，只判让分方向）。
每次运行追加 nba_value_gate_log.json，供日后审计门禁质量
（门禁说"跟"的场实际命中率 vs 门禁说"空仓"的日子的机会成本）。

前置条件：当日预测已入账（nba_daily_report.py --predict），否则提示先跑预测。
预测仅供研究参考，不构成投注建议。
"""
import argparse
import os
import sys
from datetime import datetime, timedelta, timezone

import nba_daily_report as R
import nba_predict as NP
from nba_gate_core import (EV_LINE_BREAK, EV_LINE_ADMIT, MIN_ODDS, SPREAD_ODDS_ASSUME,
                           value_signal, ev_pure, ev_tag, win_leg_admit, spread_leg_admit, calib_ml)

GATE_LOG = os.path.join(R.BASE, "nba_value_gate_log.json")


# ---------------------------------------------------------------- 战绩补齐
def build_rec26(date_et):
    """HF 周更滞后 → 用 ESPN 近 4 日已完赛 + 台账已结算场补齐开季战绩（同 --report）"""
    rows = R.load_csv_rows()
    rows26 = [r for r in rows if r.get("season") == "2026-27"]
    rec26 = R.season_records(rows26)
    csv_max = max((r["date_et"] for r in rows26), default="")
    seen = set()
    for dd in range(1, 5):
        _d = date_et - timedelta(days=dd)
        if _d.isoformat() <= csv_max:
            continue
        try:
            for g in NP.espn_scoreboard(NP.espn_date(_d)):
                away_en, home_en, asc, hsc, status = g
                if "Final" not in (status or ""):
                    continue
                key = (_d.isoformat(), away_en, home_en)
                if key in seen:
                    continue
                seen.add(key)
                if hsc > asc:
                    rec26[home_en][0] += 1; rec26[away_en][1] += 1
                else:
                    rec26[away_en][0] += 1; rec26[home_en][1] += 1
                rec26[home_en][2] += hsc - asc; rec26[away_en][2] += asc - hsc
        except Exception:
            pass
    for r in R.load_json(R.LEDGER, []):
        if (r.get("scored") and r.get("game_date", "") > csv_max
                and r.get("actual_margin") is not None):
            hh, aa = r["home"], r["away"]
            key = (r.get("game_date"), aa, hh)
            if key in seen:
                continue
            seen.add(key)
            am = int(r["actual_margin"])
            if am > 0:
                rec26[hh][0] += 1; rec26[aa][1] += 1
            else:
                rec26[aa][0] += 1; rec26[hh][1] += 1
            rec26[hh][2] += am; rec26[aa][2] -= am
    return rows, rec26


# ---------------------------------------------------------------- 准则计算
# 2026-10-29: 信号/EV/准入线全部改从 nba_gate_core 单点 import (防三脚本双头不一致)

def started_game(x, now_bj):
    """准则 F：按竞彩开球时间判断是否已开赛（仅当日场次）"""
    t = x.get("time")
    if not t or not x.get("date"):
        return False
    try:
        if x["date"] != now_bj.strftime("%Y-%m-%d"):
            return False
        hh, mm = map(int, t.split(":"))
        return now_bj.hour * 60 + now_bj.minute >= hh * 60
    except Exception:
        return False


def win_leg(x):
    """独赢腿 → (文本, 赔率或None, 概率, EV或None)
    EV=校准口径: 概率经 calib_ml P 映射 (2026-11-10 解封校准), p 原值仅展示"""
    if x["p_home"] >= 0.5:
        txt, odds, p = f'{x["home_cn"]}胜', x.get("odds_home"), x["p_home"]
    else:
        txt, odds, p = f'{x["away_cn"]}胜', x.get("odds_away"), 1 - x["p_home"]
    return txt, odds, p, ev_pure(calib_ml(p), odds)


def spread_leg(x):
    """让分腿 → (文本, 覆盖概率, EV) 或 None
    赔率用 1.75 保守假设：真实竞彩让分约 1.85~1.95，低估赔率=低估 EV=门槛更严（宁缺毋滥）"""
    if x["line_home"] is None or x["cov_adj"] is None:
        return None
    lv = abs(x["line_home"])
    if x["cov_home"] >= x["cov_away"]:
        sign = "-" if x["line_home"] < 0 else "+"
        txt = f'{x["home_cn"]} {sign}{lv}'
    else:
        sign = "+" if x["line_home"] < 0 else "-"
        txt = f'{x["away_cn"]} {sign}{lv}'
    return txt, x["cov_adj"], x["cov_adj"] * SPREAD_ODDS_ASSUME


def gate_reason(x, now_bj):
    """逐场未准入原因（给用户看的透明度；准入判定见 nba_gate_core.win_leg_admit）"""
    if started_game(x, now_bj):
        return "⛔已开赛(竞彩停售)"
    if not value_signal(x):
        return "无价值信号(清淡)"
    _, odds, p, _ = win_leg(x)
    ok, reason = win_leg_admit(p, odds, x["sig"])
    if ok:
        return None    # None = 准入
    return reason


# ---------------------------------------------------------------- 注码参考 (1/4 Kelly, 展示层)
# 2026-11-04 吸收自外部项目体检: 门禁解决"跟不跟", Kelly 解决"跟多少"。
# 冻结令/预期管理约束: 只展示、绝不实际改变注码; 且必须"门禁放行独赢腿已结算 n≥30 且 ROI>0"才启用。
# (对方项目 Kelly 实现是坏的: 独赢方向按让分赔率结算 → 假 +45%; 本实现按真实独赢赔率结算)
def _kelly_quarter(p, odds):
    """1/4 Kelly → 建议注码比例(资金百分比), 截断 [0, 0.10]。纯展示。"""
    if p is None or odds is None or odds <= 1.0:
        return None
    try:
        f = (p * odds - 1.0) / (odds - 1.0)
        return max(0.0, min(0.10, 0.25 * f))
    except Exception:
        return None


def _win_roi():
    """门禁放行独赢腿的已结算 ROI 与 n(启用 Kelly 参考的门槛)。
    用门禁日志记录的实际独赢赔率结算; 按台账 actual_margin 判方向胜负。"""
    log = R.load_json(GATE_LOG, [])
    led = R.load_json(R.LEDGER, [])
    # 同一天多场: 必须按 (日期, 客, 主) 匹配, 不能按日期只取第一场
    by_date = {}
    for e in led:
        if e.get("scored") and e.get("actual_margin") is not None:
            by_date.setdefault((e.get("game_date") or "")[:10], []).append(e)
    wins = 0
    profit = 0.0
    for ent in log:
        gd = (ent.get("game_date") or "")[:10]
        rows = by_date.get(gd) or []
        if not rows:
            continue
        for leg in ent.get("win_legs", []):
            cn = (leg.get("txt") or "").rstrip("胜")
            en = R.CN2EN.get(cn, cn)
            odds = leg.get("odds")
            if not odds:
                continue
            row = next((r for r in rows if en in (r.get("away"), r.get("home"))), None)
            if row is None:
                continue
            bet_home = (en == row["home"])
            win = (float(row["actual_margin"]) > 0) == bet_home
            wins += 1
            profit += (odds if win else 0.0) - 1.0
    return wins, (profit / wins if wins else 0.0)


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="NBA 盈利门禁: 按盈利准则裁决今日跟/不跟")
    ap.add_argument("--date", help="美东比赛日 YYYY-MM-DD（默认美东今天）")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    date_et = (datetime.strptime(a.date, "%Y-%m-%d").date() if a.date
               else datetime.now(R.ET).date())
    bj = date_et + timedelta(days=1)

    # ---- 数据准备
    ledger = R.load_json(R.LEDGER, [])
    day = R.match_ledger(ledger, date_et)
    if not day:
        dates = sorted({r.get("game_date") for r in ledger if r.get("game_date")})[-3:]
        print(f"[门禁] 美东 {date_et} 台账无预测入账，无法裁决。")
        print(f"       先运行: python nba_daily_report.py --predict --date {date_et} --injury \"...\"")
        if dates:
            print(f"       台账最近日期: {', '.join(dates)}")
        return 1

    jc_date = bj.strftime("%Y-%m-%d")
    games = [g for g in R.fetch_jingcai() if g["date"] == jc_date] or \
            [g for g in R.fetch_espn_odds(date_et)]
    if not games:
        print("[门禁] 竞彩未挂盘且 ESPN 无盘口，无法计算 EV；稍后重试或参考当日简报。")
        return 1

    rows, rec26 = build_rec26(date_et)
    analyzed = R.enrich(games, day, rows, rec26, {}, R.SIGMA_DEFAULT)
    if not analyzed:
        print("[门禁] 场次与台账不匹配（队名/日期问题），无法裁决。")
        return 1

    try:
        from zoneinfo import ZoneInfo
        now_bj = datetime.now(ZoneInfo("Asia/Shanghai"))
    except Exception:
        now_bj = datetime.now(timezone(timedelta(hours=8)))
    evo = R.load_json(R.EVO, {})
    st = evo.get("stats", {})

    # ---- 准则 A: 价值日判定
    signals = {x["num"]: value_signal(x) for x in analyzed}
    signals = {k: v for k, v in signals.items() if v}
    value_day = bool(signals)

    # ---- 准则 B/C: 准入腿
    win_ok, sp_ok = [], []
    for x in sorted(analyzed, key=lambda r: r["num"]):
        if gate_reason(x, now_bj) is None:
            txt, odds, p, ev = win_leg(x)
            win_ok.append({"num": x["num"], "txt": txt, "odds": odds, "p": p, "ev": ev})
        sl = spread_leg(x)
        if (sl and value_signal(x) and x["sig"] != "fade_home"
                and not started_game(x, now_bj) and spread_leg_admit(sl[1])):
            sp_ok.append({"num": x["num"], "txt": sl[0], "cov": sl[1], "ev": sl[2]})

    bet_ok = bool(win_ok or sp_ok)

    # ---- 输出
    print("=" * 66)
    print(f"  NBA 盈利门禁 · 美东 {date_et} / 北京 {bj.strftime('%m-%d')} 晨")
    print(f"  准则: 盈利导向·宁缺毋滥 | 准入线 EV≥{EV_LINE_ADMIT}(留校准误差缓冲) | "
          f"赔率<{MIN_ODDS} 无价值 | 看高不作腿")
    print(f"  口径: EV=模型概率×赔率(纯口径,不乘信心系数) | 让分赔率按{SPREAD_ODDS_ASSUME}保守假设")
    if st:
        print(f"  模型实盘: {st.get('scored', 0)} 场 "
              f"{(st.get('rate') or 0) * 100:.0f}% | ⭐推荐 "
              f"{st.get('pick_hit', 0)}/{st.get('pick_scored', 0)}")
    print("=" * 66)

    print("\n■ 价值日判定：%s" % ("价值日（%s）" % "、".join(f"{k}:{v}" for k, v in signals.items())
                                  if value_day else
                                  "清淡日 —— 无 ≥8pp 分歧 · 无看低信号 → 整体建议空仓"))

    print("\n■ 逐场门禁（最新竞彩线）")
    for x in sorted(analyzed, key=lambda r: r["num"]):
        txt, odds, p, ev = win_leg(x)
        ev_s = f"EV={ev:.2f}" if ev is not None else "EV=—"
        odds_s = f"{odds:.2f}" if odds else "—"
        edge_s = f"机构{abs(1 - x['p_fair_home']):.0%}/{x['p_fair_home']:.0%} vs 模型{1 - x['p_home']:.0%}/{x['p_home']:.0%}"
        sig_s = signals.get(x["num"], "无信号")
        reason = gate_reason(x, now_bj)
        verdict_s = "✔ 准入" if reason is None else f"✘ {reason}"
        star_s = " ⭐" if x.get("pick") else ""
        note_s = "（看低子集回测76%，展示参考）" if x["sig"] == "fade" else ""
        print(f"  {x['num']} {x['away_cn']} @ {x['home_cn']}{star_s}")
        print(f"    {edge_s} | {sig_s} | 独赢 {txt} @{odds_s} ×{p:.0%} {ev_s}{note_s} → {verdict_s}")

    print("\n■ ⭐脚本推荐（主 KPI 跟踪，不豁免 EV 检查）")
    star_rows = [r for r in day if r.get("pick")]
    if star_rows:
        for r in star_rows:
            x = next((t for t in analyzed if t["num"] != "-" and
                      t["away_en"] == r["away"] and t["home_en"] == r["home"]), None)
            ev_s = ""
            if x:
                _, odds, _, ev = win_leg(x)
                if ev is not None:
                    ev_s = f" | 独赢 @{odds:.2f} EV={ev:.2f}" + (
                        " ✔" if ev >= EV_LINE_ADMIT else
                        (" ⚠️过保本未达准入线" if ev >= EV_LINE_BREAK else " ⚠️负期望"))
                else:
                    ev_s = " | 无独赢赔率"
            print(f"  {r.get('pick_desc', '?')} [{r.get('pick_dir', '?')}] "
                  f"置信{(r.get('pick_conf') or 0) * 100:.0f}%{ev_s}")
    else:
        print("  （当日无 ⭐ 推荐）")

    # ---- 准则 D: 最终裁决
    print("\n■ 最终裁决：%s" % ("✔ 建议跟单（以下腿通过全部门禁）" if bet_ok else
                              "✘ 今日空仓（宁缺毋滥：无合格腿，不因'看起来稳'破例）"))
    if win_ok:
        print("  独赢腿：")
        for l in sorted(win_ok, key=lambda t: -(t["ev"] or 0)):
            print(f"    {l['num']} {l['txt']} @{l['odds']:.2f} ×{l['p']:.0%} EV={l['ev']:.2f}")
    if sp_ok:
        print(f"  让分腿（赔率按 {SPREAD_ODDS_ASSUME} 保守假设，真实约1.85~1.95、开盘后以实际为准）：")
        for l in sorted(sp_ok, key=lambda t: -t["ev"]):
            print(f"    {l['num']} {l['txt']} 覆盖{ l['cov']:.0%} EV={l['ev']:.2f}")
    if len(win_ok) >= 2:
        top2 = sorted(win_ok, key=lambda t: -(t["ev"] or 0))[:2]
        print(f"  组合串：{top2[0]['txt']} + {top2[1]['txt']} = "
              f"{top2[0]['odds'] * top2[1]['odds']:.2f} 倍，EV={top2[0]['ev'] * top2[1]['ev']:.2f}")
    if len(sp_ok) >= 2:
        t2 = sorted(sp_ok, key=lambda t: -t["ev"])[:2]
        print(f"  让分组合串：{t2[0]['txt']} + {t2[1]['txt']} ≈ "
              f"{SPREAD_ODDS_ASSUME ** 2:.2f} 倍，EV={t2[0]['ev'] * t2[1]['ev']:.2f}")
    if not bet_ok:
        print("  清淡日/负期望的正确操作 = 空仓等分歧日；明日 14:00 简报再见。")

    # ---- 注码参考 (1/4 Kelly, 展示层; 冻结令: 只参考不实改注码)
    g_n, g_roi = _win_roi()
    print("\n■ 注码参考（1/4 Kelly，仅展示·不作为自动下单依据）:")
    if g_n >= 30 and g_roi > 0:
        print(f"  已启用（门禁放行独赢腿已结算 {g_n} 注, ROI {g_roi:+.1%}）:")
        for l in sorted(win_ok, key=lambda t: -(t["ev"] or 0)):
            kf = _kelly_quarter(l["p"], l["odds"])
            if kf is not None:
                print(f"    {l['num']} {l['txt']} 建议注码 ≈ {kf:.1%} 资金（1/4 Kelly, 上限10%）")
    else:
        print(f"  未达启用门槛：门禁独赢腿需已结算 n≥30 且 ROI>0（当前 {g_n} 注, {g_roi:+.2%}）"
              f"—— 维持等额注码，Kelly 仅作研究不启用")

    print("\n" + "=" * 66)
    print("  预测仅供研究参考，不构成投注建议。")

    # ---- 准则审计日志（日后验证门禁质量; 2026-10-29 补记 odds/p 供 100 场后算真实 ROI）
    try:
        log = R.load_json(GATE_LOG, [])
        log.append({
            "ts": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
            "game_date": date_et.isoformat(),
            "value_day": value_day,
            "signals": signals,
            "verdict": "跟单" if bet_ok else "空仓",
            "win_legs": [{"num": l["num"], "txt": l["txt"], "odds": l["odds"],
                          "p": round(l["p"], 4), "ev": round(l["ev"], 3)} for l in win_ok],
            "spread_legs": [{"num": l["num"], "txt": l["txt"], "odds": SPREAD_ODDS_ASSUME,
                             "p": round(l["cov"], 4), "ev": round(l["ev"], 3)} for l in sp_ok],
            "rejects": {x["num"]: (gate_reason(x, now_bj) or "") for x in analyzed
                        if gate_reason(x, now_bj)},
        })
        R.save_json(GATE_LOG, log[-2000:])
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
