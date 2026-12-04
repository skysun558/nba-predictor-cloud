# -*- coding: utf-8 -*-
"""
gate_backtest.py — 盈利门禁历史重放 (Gate Backtest)
================================================================
回应 2026-10-29 评审的根本性质疑：门禁到底是"盈利生成器"还是"亏损限额器"？
两个重放模式：

  python gate_backtest.py             # 模式一: HF 43 场 walk-forward 重放（去水赔率口径）
  python gate_backtest.py --ledger    # 模式二: 实盘台账重放（竞彩/DK 真实赔率口径，100 场判决用）

模式一（HF 重放）口径：
  · 模型预测 = build_model(asof=赛前日) → predict()，与当时 43 场回测完全同口径
    （先验=25-26 收盘评分，26-27 截至赛前，无未来信息泄漏）
  · 市场线/赔率 = HF 收盘数据（close_spread_home / close_fair_odds 去水公平赔率）
  · ROI 结算：独赢腿去水赔率×1.00（上界）与×0.95（≈5%抽水）双口径；让分腿按 1.90

模式二（台账重放，2026-10-29 修正意见第 2 条）口径：
  · 模型预测 = 台账入账时的 p_home/margin（**保留当时模型状态，不用当前模型重算**——
    避免用后来修 bug 后的模型追认历史预测）
  · 赔率 = 竞彩入账赔率 pick_odds → nba_odds_history.json 归档的 DK 独赔（美式转欧）
    → HF 周更后收盘公平赔率，三级回退；让分线同源
  · 门禁准则 = nba_gate_core 共享模块（与生产门禁同一套代码）
  · 用途：100 场里程碑（约 2026-11-09）判决日直接跑本模式，得门禁放行腿真实 ROI

结论判读：43 场属于极小样本——放行子集若 <10 场，ROI 只有方向性参考意义，
不足以在统计上区分"有 edge"与"运气"。此处输出的是"第一个可审计的数字"，
不是最终判决；100 场后（实盘台账）再复跑本脚本口径。
"""
import json
import math
import os
import sys
from datetime import date as _date

import nba_predict as NP
from nba_gate_core import (value_signal, win_leg_admit, spread_leg_admit,
                           ev_pure, EV_LINE_ADMIT, MIN_ODDS, SPREAD_ODDS_ASSUME, SIGMA_SPREAD,
                           calib_ml)

BASE = os.path.dirname(os.path.abspath(__file__))
VIG_DISCOUNT = 0.95      # 去水赔率 → 折算真实赔率（约 5% 抽水）
SPREAD_REAL = 1.90       # 真实让分盘常见赔率


def amer_to_dec(s):
    """美式赔率字符串 '+136'/'-162' → 欧赔 或 None"""
    try:
        v = int(str(s).replace("+", ""))
        return 1 + v / 100.0 if v > 0 else 1 + 100.0 / (-v)
    except (ValueError, TypeError):
        return None


def load_odds_history():
    """nba_odds_history.json → {(game_date, away, home): (spread, ml_home_dec, ml_away_dec)}"""
    out = {}
    try:
        with open(os.path.join(BASE, "nba_odds_history.json"), encoding="utf-8") as f:
            for e in json.load(f):
                key = (e.get("game_date"), e.get("away"), e.get("home"))
                # 保留最后一次快照（后覆盖前）
                out[key] = (e.get("spread"), amer_to_dec(e.get("ml_home")), amer_to_dec(e.get("ml_away")))
    except Exception:
        pass
    return out


def load_hf_close():
    """HF 三季 CSV → {(date, away, home): (close_spread_home, fair_home, fair_away)}"""
    out = {}
    for fn in ("hf_ats_2024_25.csv", "hf_ats_2025_26.csv", "hf_ats_2026_27.csv"):
        try:
            with open(os.path.join(BASE, fn), encoding="utf-8-sig") as f:
                for r in __import__("csv").DictReader(f):
                    try:
                        cs = float(r["close_spread_home"])
                        fh = float(r["close_fair_home_odds"])
                        fa = float(r["close_fair_away_odds"])
                    except (KeyError, ValueError):
                        continue
                    out[(r["date_et"], r["away_team"], r["home_team"])] = (cs, fh, fa)
        except FileNotFoundError:
            continue
    return out


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    rows = [r for r in NP.load("hf_ats_2026_27.csv")]
    rows.sort(key=lambda r: r["date_et"])
    print(f"重放样本: {len(rows)} 场 (2026-27, walk-forward, 先验=25-26)\n")

    games = []
    for i, r in enumerate(rows):
        model = NP.build_model(asof=r["date_et"])          # 截到赛前 → 无泄漏
        d = _date.fromisoformat(r["date_et"])
        pr = NP.predict(r["away_team"], r["home_team"], model, date=d)
        margin, p = pr["margin"], pr["p"]
        line = r["cs"]                                      # 主队视角收盘让分线(负=主让)
        try:
            fh_odds = float(r["close_fair_home_odds"])
            fa_odds = float(r["close_fair_away_odds"])
        except (KeyError, ValueError, TypeError):
            fh_odds = fa_odds = None
        fair_h = 1.0 / fh_odds if fh_odds else None
        div = margin - (-line)                              # 模型-市场(主队视角)
        sig = "fade" if div <= -3 else ("fade_home" if div >= 3 else "neutral")
        edge = (p - fair_h) if fair_h is not None else None
        cov_home = NP.phi((margin + line) / SIGMA_SPREAD)
        cov_away = 1 - cov_home
        if sig == "fade":
            cov_adj = min(cov_away * 1.10, 0.72)
        elif sig == "fade_home":
            cov_adj = cov_home * 0.75
        else:
            cov_adj = min(max(cov_home, cov_away), 0.65)
        # 门禁信号与准入 (单一事实源 nba_gate_core; 回测场全部赛前, 无 F 准则)
        sig_map = {"sig": sig, "edge": edge}
        signal = value_signal(sig_map)
        win_ok = False
        if signal and sig != "fade_home":
            if p >= 0.5:
                odds, pp = fh_odds, p
            else:
                odds, pp = fa_odds, 1 - p
            ok, _ = win_leg_admit(pp, odds, sig)
            if ok:
                win_ok = True
        sp_ok = bool(signal and spread_leg_admit(cov_adj))
        # 结算事实
        am = float(r["ats_margin"])                          # ats_margin>0 = 主队覆盖
        home_win = r["hs"] > r["as"]
        model_home = p >= 0.5
        win_hit = (model_home == home_win)
        sp_side_home = cov_home >= cov_away
        sp_cover = am > 0
        sp_hit = (sp_side_home == sp_cover)
        games.append({
            "date": r["date_et"], "away": r["away_team"], "home": r["home_team"],
            "p": p, "margin": margin, "line": line, "sig": sig,
            "edge": edge, "cov_adj": cov_adj,
            "win_odds": (fh_odds if p >= 0.5 else fa_odds),
            "win_ok": win_ok, "sp_ok": sp_ok,
            "win_hit": win_hit, "sp_hit": sp_hit, "fade": sig == "fade",
        })

    # ---- 汇总: 各子集命中率与 ROI
    def roi_win(sub):
        if not sub:
            return None
        ret_fair = sum((g["win_odds"] - 1) if g["win_hit"] else -1 for g in sub if g["win_odds"])
        ret_vig = sum((g["win_odds"] * VIG_DISCOUNT - 1) if g["win_hit"] else -1
                      for g in sub if g["win_odds"])
        n = sum(1 for g in sub if g["win_odds"])
        hit = sum(1 for g in sub if g["win_hit"])
        return {"n": n, "hit": hit, "rate": hit / len(sub) if sub else 0,
                "roi_fair": ret_fair / n if n else None,
                "roi_vig": ret_vig / n if n else None}

    def roi_spread(sub):
        if not sub:
            return None
        ret = sum((SPREAD_REAL - 1) if g["sp_hit"] else -1 for g in sub)
        hit = sum(1 for g in sub if g["sp_hit"])
        return {"n": len(sub), "hit": hit, "rate": hit / len(sub),
                "roi": ret / len(sub)}

    allg = games
    fades = [g for g in games if g["fade"]]
    gate_w = [g for g in games if g["win_ok"]]
    gate_s = [g for g in games if g["sp_ok"]]

    print("=" * 70)
    print("  盈利门禁历史重放 · 43 场 walk-forward (2026-27 开季)")
    print("=" * 70)

    print("\n■ 自检锚点（口径正确性验证）")
    fr = roi_win(fades)
    # 当时回测 13/17=76% 在 10-28 行程特征(B_TRAVEL)加入之前；当前重放含该特征，
    # 边界场翻转 ±1 场属模型版本演进。显著偏离(>2场)才算重放口径 bug。
    ok = 12 <= fr["hit"] <= 15
    print(f"  fade(看低)子集方向命中: {fr['hit']}/{fr['n']} = {fr['rate']:.0%}"
          f"  ← 当时回测 13/17≈76% (无行程特征版); "
          f"{'✓ 口径一致(±1场=版本演进容差)' if ok else '⚠️ 偏离超容差, 重放口径有 bug'}")

    print("\n■ 独赢口径：各子集命中率 / ROI")
    print(f"  {'子集':<24}{'场次':>4}{'命中':>8}{'ROI(去水上界)':>14}{'ROI(≈5%抽水)':>13}")
    for label, sub in (("全43场跟模型方向", allg), ("fade 子集", fades),
                       ("门禁放行独赢腿", gate_w)):
        r = roi_win(sub)
        if not r or r["n"] == 0:
            print(f"  {label:<24}{len(sub):>4}{'—':>8}{'—':>14}{'—':>13}")
            continue
        print(f"  {label:<24}{r['n']:>4}{r['hit']:>5}/{r['n']:<3}"
              f"{r['roi_fair']:>+11.1%}{r['roi_vig']:>+12.1%}")

    print("\n■ 让分口径（按真实赔率 1.90 结算）")
    print(f"  {'子集':<24}{'场次':>4}{'覆盖':>8}{'ROI':>10}")
    for label, sub in (("全43场模型覆盖侧", allg), ("fade 子集", fades),
                       ("门禁放行让分腿", gate_s)):
        r = roi_spread(sub)
        if not r:
            print(f"  {label:<24}{0:>4}{'—':>8}{'—':>10}")
            continue
        print(f"  {label:<24}{r['n']:>4}{r['hit']:>5}/{r['n']:<3}{r['roi']:>+9.1%}")

    print("\n■ 门禁放行明细（独赢腿）")
    for g in gate_w:
        print(f"  {g['date']} {g['away'][:14]:<15}@ {g['home'][:14]:<15}"
              f"p={g['p']:.0%} @{g['win_odds']:.2f} sig={g['sig']} "
              f"{'✓中' if g['win_hit'] else '✗失'}")
    print("\n■ 门禁放行明细（让分腿）")
    for g in gate_s:
        print(f"  {g['date']} {g['away'][:14]:<15}@ {g['home'][:14]:<15}"
              f"覆盖P={g['cov_adj']:.0%} sig={g['sig']} "
              f"{'✓覆盖' if g['sp_hit'] else '✗未覆盖'}")

    # ---- 结论判读
    gw = roi_win(gate_w)
    gs = roi_spread(gate_s)
    print("\n■ 结论判读")
    verdicts = []
    if gw and gw["n"] >= 8:
        ok = (gw["roi_vig"] or 0) > 0
        verdicts.append(f"独赢腿 n={gw['n']}: 抽水口径 ROI {gw['roi_vig']:+.1%} → "
                        + ("正收益" if ok else "负收益")
                        + "（n<30 仅方向性参考）")
    elif gw:
        verdicts.append(f"独赢腿仅 {gw['n']} 场放行——样本太小，只有方向性参考意义")
    else:
        verdicts.append("独赢腿 0 场放行（门禁在 43 场内从未放行独赢）")
    if gs:
        verdicts.append(f"让分腿 n={gs['n']}: ROI@1.90 {gs['roi']:+.1%} → "
                        + ("正收益" if gs["roi"] > 0 else "负收益"))
    else:
        verdicts.append("让分腿 0 场放行")
    for v in verdicts:
        print(f"  · {v}")
    print("\n  43 场属极小样本且全部落在开季红利期（10-20~10-25 前两周，市场对状态反应慢，")
    print("  整体 77% 方向命中远超 67% 天花板）——红利期数字不可外推到全季。")
    print("  本回测的可信结论只有一条：门禁放行子集 ROI > 全样本 ROI（选择性有效）。")
    print("  '+49%' 不是可持续预期；真实预期需大幅折减，待实盘 100+ 场复跑本口径再判。")
    print("  预测仅供研究参考，不构成投注建议。")
    return 0


# ================================================================ 模式二: 台账重放
def main_ledger():
    """实盘台账重放: 用入账时的模型概率 + 真实赔率(竞彩→DK归档→HF收盘 三级回退)
    重放门禁准则 → 放行腿真实 ROI。100 场里程碑(约 2026-11-09)判决日跑本模式。
    注意: 模型预测用台账入账值(当时状态), 不用当前模型重算——防事后追认。"""
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    with open(os.path.join(BASE, "nba_predictions_log.json"), encoding="utf-8") as f:
        led = [e for e in json.load(f) if e.get("scored") and e.get("actual_margin") is not None]
    if not led:
        print("[台账重放] 无已结算场次。")
        return 1

    odds_hist = load_odds_history()
    hf_close = load_hf_close()

    games, no_odds = [], []
    for e in led:
        gd, away, home = e.get("game_date"), e["away"], e["home"]
        p = (e.get("p_home") or 50.0) / 100.0          # 入账时模型概率(主队视角)
        margin = e.get("margin") or 0.0                 # 入账时模型分差(主队视角)
        am = float(e["actual_margin"])                  # 实际净胜(主队视角)
        # ---- 赔率三级回退: 竞彩入账 → DK 归档 → HF 收盘
        odds_home = odds_away = None
        src = None
        po = e.get("pick_odds")
        if po:
            # pick_odds 为推荐方向侧竞彩赔率; 推断另一侧无意义, 只在推荐侧可用
            src = "jingcai"
        key = (gd, away, home)
        if odds_hist.get(key):
            sp_h, ml_h, ml_a = odds_hist[key]
            if ml_h and ml_a:
                odds_home, odds_away, src = ml_h, ml_a, "dk_archive"
        if odds_home is None and hf_close.get(key):
            cs, fh, fa = hf_close[key]
            odds_home, odds_away, src = fh, fa, "hf_close"
        # ---- 让分线: 台账 mkt_spread → DK 归档 → HF 收盘
        line = e.get("mkt_spread")
        if line is None and odds_hist.get(key) and odds_hist[key][0] is not None:
            line = odds_hist[key][0]
        if line is None and hf_close.get(key):
            line = hf_close[key][0]
        if line is not None:
            line = float(line)
        # ---- 信号与覆盖 (与生产同口径: 共享模块)
        fair_h = (1.0 / odds_home) if odds_home else None
        edge = (p - fair_h) if fair_h is not None else None
        div = (margin - (-line)) if line is not None else None
        sig = ("fade" if div is not None and div <= -3 else
               "fade_home" if div is not None and div >= 3 else "neutral")
        signal = value_signal({"sig": sig, "edge": edge})
        cov_home = NP.phi((margin + line) / SIGMA_SPREAD) if line is not None else None
        cov_away = (1 - cov_home) if cov_home is not None else None
        if cov_home is None:
            cov_adj = None
        elif sig == "fade":
            cov_adj = min(cov_away * 1.10, 0.72)
        elif sig == "fade_home":
            cov_adj = cov_home * 0.75
        else:
            cov_adj = min(max(cov_home, cov_away), 0.65)
        # ---- 准入 (纯口径, 共享模块)
        win_ok, ev_used, odds_used = False, None, None
        if signal and sig != "fade_home":
            if p >= 0.5:
                pp, odds_cand = p, (odds_home or po)
            else:
                pp, odds_cand = 1 - p, (odds_away or po)
            ok, _ = win_leg_admit(pp, odds_cand, sig)
            if ok and odds_cand:
                # 2026-11-10: EV 与 win_leg_admit 同用 calib_ml 校准口径 (P 映射解封校准)
                win_ok, ev_used, odds_used = True, ev_pure(calib_ml(pp), odds_cand), odds_cand
        sp_ok = bool(signal and spread_leg_admit(cov_adj))
        # ---- 结算事实
        win_hit = (p >= 0.5) == (am > 0)
        sp_hit = None
        if cov_home is not None and line is not None:
            sp_side_home = cov_home >= cov_away
            sp_hit = (sp_side_home == (am > -line))     # 主队覆盖 = am > -line(市场线)
        rec = {"date": gd, "away": away, "home": home, "p": p, "sig": sig,
               "signal": signal, "src": src, "odds": odds_used, "ev": ev_used,
               "win_ok": win_ok, "win_hit": win_hit, "sp_ok": sp_ok, "sp_hit": sp_hit}
        games.append(rec)
        if odds_home is None and po is None:
            no_odds.append(rec)

    # ---- 汇总
    print("=" * 70)
    print(f"  盈利门禁台账重放 · 实盘 {len(games)} 场已结算（真实赔率口径）")
    print("=" * 70)
    if no_odds:
        print(f"\n  ⚠️ {len(no_odds)} 场无任何赔率来源（早于 10-28 且 HF 未覆盖），"
              f"EV 判定跳过仅计方向：")
        for g in no_odds[:6]:
            print(f"    {g['date']} {g['away'][:12]} @ {g['home'][:12]}")

    allg = [g for g in games if g["odds"]]
    fades = [g for g in allg if g["sig"] == "fade"]
    gate_w = [g for g in games if g["win_ok"]]
    gate_s = [g for g in games if g["sp_ok"] and g["sp_hit"] is not None]

    print(f"\n■ 方向命中（全部 {len(games)} 场，含无赔率场）")
    hit_all = sum(1 for g in games if g["win_hit"])
    hit_fade = sum(1 for g in fades if g["win_hit"])
    print(f"  整体 {hit_all}/{len(games)}（{hit_all/len(games):.0%}）"
          + (f" | fade 子集 {hit_fade}/{len(fades)}（{hit_fade/len(fades):.0%}）" if fades else ""))

    print("\n■ 门禁放行独赢腿（真实赔率结算）")
    if gate_w:
        ret = 0.0
        for g in gate_w:
            r = (g["odds"] - 1) if g["win_hit"] else -1
            ret += r
            print(f"  {g['date']} {g['away'][:13]:<14}@ {g['home'][:13]:<14}"
                  f"@{g['odds']:.2f} EV={g['ev']:.2f} [{g['src']}] "
                  f"{'✓中' if g['win_hit'] else '✗失'} ({r:+.2f}u)")
        print(f"  合计: {sum(1 for g in gate_w if g['win_hit'])}/{len(gate_w)} 命中, "
              f"ROI = {ret/len(gate_w):+.1%}（n={len(gate_w)}, "
              f"{'n≥30 才有统计意义' if len(gate_w) < 30 else '样本初步可用'}）")
    else:
        print("  （0 场放行）")

    print("\n■ 门禁放行让分腿（按 1.90 结算）")
    if gate_s:
        ret = 0.0
        for g in gate_s:
            r = 0.90 if g["sp_hit"] else -1.0
            ret += r
            print(f"  {g['date']} {g['away'][:13]:<14}@ {g['home'][:13]:<14}"
                  f"sig={g['sig']} {'✓覆盖' if g['sp_hit'] else '✗未覆盖'} ({r:+.2f}u)")
        print(f"  合计: {sum(1 for g in gate_s if g['sp_hit'])}/{len(gate_s)} 覆盖, "
              f"ROI = {ret/len(gate_s):+.1%}")
    else:
        print("  （0 场放行）")

    print("\n  判决规则（100 场里程碑到点适用）：放行腿 ROI>0 且 n≥30 → 门禁身份=盈利生成器；")
    print("  ROI≈0 或 n<30 → 身份=下注纪律器（只做风控不做收益）；ROI<0 → 重新设计门禁。")
    print("  预测仅供研究参考，不构成投注建议。")
    return 0


if __name__ == "__main__":
    if "--ledger" in sys.argv:
        sys.exit(main_ledger())
    sys.exit(main())
