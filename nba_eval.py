# -*- coding: utf-8 -*-
"""nba_eval.py — 统一评估口径 (2026-12 审计后新增)

解决原报告把“独赢方向 hit”当成“⭐推荐/让分 fade 兑现”的问题。
所有指标都显式命名:
  - ml_*      : 独赢方向 (p_home>=50 vs actual_margin>0)
  - star_*    : ⭐推荐方向 (dir_hit, 推荐了什么就结什么)
  - ats_*     : 让分覆盖 (actual_margin > -mkt_spread; 平线剔除)
  - gate_*    : 门禁放行腿 (nba_gate_core 单层校准后)
  - market_*  : 收盘线基准 (HF close_home_win_prob / close_spread_home)
  - calib_*   : 校准误差 (ECE/Brier/logloss)
"""
from __future__ import annotations

import csv
import math
import os
from collections import defaultdict

BASE = os.path.dirname(os.path.abspath(__file__))


def wilson(h, n, z=1.96):
    if not n:
        return (None, None)
    p = h / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - r), min(1.0, c + r))


def _clamp(p, lo=1e-6, hi=1 - 1e-6):
    return max(lo, min(hi, float(p)))


def logloss(pairs):
    if not pairs:
        return None
    return sum(-(y * math.log(_clamp(p)) + (1 - y) * math.log(1 - _clamp(p)))
               for p, y in pairs) / len(pairs)


def brier(pairs):
    if not pairs:
        return None
    return sum((p - y) ** 2 for p, y in pairs) / len(pairs)


def ece(pairs, bins=10):
    if not pairs:
        return None
    edges = [i / bins for i in range(bins + 1)]
    total = len(pairs)
    e = 0.0
    for i in range(bins):
        lo, hi = edges[i], edges[i + 1]
        sel = [(p, y) for p, y in pairs if lo <= p < hi or (i == bins - 1 and p == hi)]
        if not sel:
            continue
        pm = sum(p for p, _ in sel) / len(sel)
        ym = sum(y for _, y in sel) / len(sel)
        e += (len(sel) / total) * abs(ym - pm)
    return e


def reliability(pairs, bins=10):
    edges = [i / bins for i in range(bins + 1)]
    out = []
    for i in range(bins):
        lo, hi = edges[i], edges[i + 1]
        sel = [(p, y) for p, y in pairs if lo <= p < hi or (i == bins - 1 and p == hi)]
        if not sel:
            continue
        out.append({"p_mean": sum(p for p, _ in sel) / len(sel),
                    "actual": sum(y for _, y in sel) / len(sel),
                    "n": len(sel)})
    return out


def block_bootstrap_rate(dates, outcomes, block_days=7, reps=1000, seed=42):
    """按日期块重采样; 返回 (low, high) 或 (None, None)."""
    import random
    if not dates or len(dates) != len(outcomes) or len(outcomes) < 10:
        return (None, None)
    order = sorted(range(len(dates)), key=lambda i: dates[i])
    dates = [dates[i] for i in order]
    outcomes = [outcomes[i] for i in order]
    # 连续块
    blocks, cur = [], []
    last = None
    for d, o in zip(dates, outcomes):
        if last is not None and d != last and cur:
            blocks.append(cur); cur = []
        cur.append(o); last = d
    if cur:
        blocks.append(cur)
    if len(blocks) < 3:
        return (None, None)
    rng = random.Random(seed)
    rates = []
    for _ in range(reps):
        sample = []
        for _ in range(len(blocks)):
            b = blocks[rng.randrange(len(blocks))]
            sample.extend(b)
        if sample:
            rates.append(sum(sample) / len(sample))
    rates.sort()
    if not rates:
        return (None, None)
    return (rates[int(0.025 * len(rates))], rates[int(0.975 * len(rates)) - 1])


def load_hf_map(seasons=("2024-25", "2025-26", "2026-27")):
    """HF CSV -> {(date_et, away, home): {...}}; 用于市场基准。"""
    out = {}
    for s in seasons:
        fn = os.path.join(BASE, f"hf_ats_{s.replace('-', '_')}.csv")
        if not os.path.exists(fn):
            continue
        try:
            with open(fn, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    try:
                        key = (r["date_et"], r["away_team"], r["home_team"])
                        out[key] = {
                            "close_spread": float(r["close_spread_home"]),
                            "open_spread": float(r["open_spread_home"]),
                            "close_home_prob": float(r["close_home_win_prob"]),
                            "open_home_prob": float(r["open_home_win_prob"]),
                            "close_fair_home": float(r["close_fair_home_odds"]),
                            "close_fair_away": float(r["close_fair_away_odds"]),
                            "ats_margin": float(r["ats_margin"]) if r.get("ats_margin") not in (None, "") else None,
                        }
                    except (KeyError, ValueError, TypeError):
                        continue
        except FileNotFoundError:
            continue
    return out


def _p(e):
    x = e.get("p_home_raw", e.get("p_home"))
    if x is None:
        return None
    x = float(x)
    return x / 100.0 if x > 1 else x


def _line(e):
    x = e.get("mkt_spread")
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def settle_ml(e):
    p, am = _p(e), e.get("actual_margin")
    if p is None or am is None:
        return None
    return (p >= 0.5) == (float(am) > 0)


def settle_ats(e):
    line, am = _line(e), e.get("actual_margin")
    if line is None or am is None:
        return None
    am = float(am)
    if abs(am + line) < 1e-9:
        return None  # 平线
    return am > -line


def summarize(outcomes, dates=None):
    n = len(outcomes)
    h = sum(1 for x in outcomes if x)
    lo, hi = wilson(h, n)
    blo, bhi = block_bootstrap_rate(dates, [1 if x else 0 for x in outcomes]) if dates else (None, None)
    return {"n": n, "hits": h, "rate": (h / n) if n else None,
            "wilson_low": lo, "wilson_high": hi,
            "block_low": blo, "block_high": bhi}


def evaluate_ledger(ledger, hf_map=None):
    hf_map = hf_map or load_hf_map()
    scored = [e for e in ledger if e.get("scored") and e.get("actual_margin") is not None]

    # ML
    ml_pairs, ml_dates, ml_out = [], [], []
    for e in scored:
        p = _p(e)
        am = float(e["actual_margin"])
        if p is None:
            continue
        y = 1 if am > 0 else 0
        ml_pairs.append((p, y))
        ml_out.append((p >= 0.5) == (y == 1))
        ml_dates.append(e.get("game_date", ""))
    ml = summarize(ml_out, ml_dates)
    ml.update({"logloss": logloss(ml_pairs), "brier": brier(ml_pairs),
               "ece": ece(ml_pairs)})

    # ⭐ 推荐方向 (dir_hit)
    star = [e for e in scored if e.get("dir_hit") is not None]
    star_out = [bool(e["dir_hit"]) for e in star]
    star_s = summarize(star_out, [e.get("game_date", "") for e in star])
    star_s["note"] = "dir_hit: 推荐了什么方向就结什么方向"

    # ATS
    ats = [(e, settle_ats(e)) for e in scored]
    ats = [(e, x) for e, x in ats if x is not None]
    ats_s = summarize([x for _, x in ats], [e.get("game_date", "") for e, _ in ats])
    # ROI@1.90
    ret = sum(0.90 if x else -1.0 for _, x in ats)
    ats_s["roi_190"] = (ret / len(ats)) if ats else None

    # 模型 vs 市场
    model_mae = [abs(float(e["actual_margin"]) - float(e.get("margin") or 0))
                 for e in scored if e.get("margin") is not None]
    mkt_mae, mkt_pairs = [], []
    for e in scored:
        hf = hf_map.get((e.get("game_date"), e.get("away"), e.get("home")))
        if not hf:
            continue
        am = float(e["actual_margin"])
        mkt_mae.append(abs(am - (-hf["close_spread"])))
        mkt_pairs.append((hf["close_home_prob"], 1 if am > 0 else 0))
    market = {
        "n": len(mkt_mae),
        "mae": (sum(mkt_mae) / len(mkt_mae)) if mkt_mae else None,
        "logloss": logloss(mkt_pairs),
        "brier": brier(mkt_pairs),
    }
    model = {
        "n": len(model_mae),
        "mae": (sum(model_mae) / len(model_mae)) if model_mae else None,
    }

    # 校准 (raw vs 校准后)
    cal_metrics = {}
    try:
        from nba_calibration import load_default
        cal = load_default()
        cal_pairs = [(cal.apply_sym(p), y) for p, y in ml_pairs]
        cal_metrics = {
            "method": cal.method, "n_fit": cal.n,
            "ece_raw": ece(ml_pairs), "ece_cal": ece(cal_pairs),
            "brier_raw": brier(ml_pairs), "brier_cal": brier(cal_pairs),
            "logloss_raw": logloss(ml_pairs), "logloss_cal": logloss(cal_pairs),
            "reliability": reliability(cal_pairs),
        }
    except Exception:
        pass

    # 信号 (让分覆盖)
    by_sig = {}
    for sig in ("fade", "fade_home", "neutral"):
        sub = [(e, x) for e, x in ats if (e.get("sig") or "") == sig]
        if sub:
            by_sig[sig] = summarize([x for _, x in sub],
                                    [e.get("game_date", "") for e, _ in sub])

    # 门禁放行腿 (单层校准)
    gate = {}
    try:
        from nba_gate_core import value_signal, win_leg_admit, spread_leg_admit, calib_ml
        gw, gs = [], []
        for e in scored:
            p, line = _p(e), _line(e)
            if p is None or line is None:
                continue
            hf = hf_map.get((e.get("game_date"), e.get("away"), e.get("home")))
            edge = None
            if hf:
                fair_h = 1.0 / hf["close_fair_home"] if hf.get("close_fair_home") else None
                edge = (p - fair_h) if fair_h else None
            div = float(e.get("margin") or 0) - (-line)
            sig = "fade" if div <= -3 else ("fade_home" if div >= 3 else "neutral")
            if not value_signal({"sig": sig, "edge": edge}):
                continue
            # 独赢
            if sig != "fade_home" and hf:
                odds = hf["close_fair_home"] if p >= 0.5 else hf["close_fair_away"]
                pp = p if p >= 0.5 else 1 - p
                ok, _ = win_leg_admit(pp, odds, sig)
                if ok:
                    gw.append((e, settle_ml(e), odds))
            # 让分
            cov_home = 0.5 * (1 + math.erf((float(e.get("margin") or 0) + line) / (14.0 * math.sqrt(2))))
            cov = max(cov_home, 1 - cov_home)
            if sig != "fade_home" and spread_leg_admit(cov):
                gs.append((e, settle_ats(e)))
        def _roi_ml(rows):
            rows = [(e, h, o) for e, h, o in rows if h is not None and o]
            if not rows:
                return {"n": 0, "hits": 0, "rate": None, "roi": None}
            ret = sum((o - 1) if h else -1 for _, h, o in rows)
            return {"n": len(rows), "hits": sum(1 for _, h, _ in rows if h),
                    "rate": sum(1 for _, h, _ in rows if h) / len(rows),
                    "roi": ret / len(rows)}
        def _roi_ats(rows):
            rows = [(e, h) for e, h in rows if h is not None]
            if not rows:
                return {"n": 0, "hits": 0, "rate": None, "roi": None}
            ret = sum(0.90 if h else -1 for _, h in rows)
            return {"n": len(rows), "hits": sum(1 for _, h in rows if h),
                    "rate": sum(1 for _, h in rows if h) / len(rows),
                    "roi": ret / len(rows)}
        gate = {"win": _roi_ml(gw), "spread": _roi_ats(gs)}
    except Exception as ex:
        gate = {"error": str(ex)}

    return {"n_scored": len(scored), "ml": ml, "star": star_s, "ats": ats_s,
            "model": model, "market": market, "calibration": cal_metrics,
            "by_signal": by_sig, "gate": gate}


def _pct(x):
    return "—" if x is None else f"{x:.1%}"


def _num(x, d=2):
    return "—" if x is None else f"{x:.{d}f}"


def render_md(res, title="NBA 回测报告 v2"):
    ml, ats, star = res["ml"], res["ats"], res["star"]
    lines = [f"# {title}", "",
             "## 口径 (先看这里)", "",
             "- **ml**: 独赢方向，`p_home>=50` 与 `actual_margin>0` 比较；不是让分兑现。",
             "- **star**: ⭐推荐方向，使用台账 `dir_hit`；推荐让分就结让分。",
             "- **ats**: 让分覆盖，`actual_margin > -mkt_spread`；平线剔除。",
             "- **market**: HF 收盘线基准（`close_home_win_prob` / `close_spread_home`）。",
             "- **ROI**: 独赢按收盘公平赔率，让分按 1.90；未扣水与扣水分开看。",
             "- 区间只描述抽样不确定性，不证明可实现收益。", "",
             "## 1. 独赢方向", "",
             f"- n={ml['n']}，命中 {ml['hits']}（{_pct(ml['rate'])}），"
             f"Wilson 95% CI {_pct(ml['wilson_low'])}–{_pct(ml['wilson_high'])}",
             f"- log loss {_num(ml['logloss'], 4)}，Brier {_num(ml['brier'], 4)}，ECE {_num(ml['ece'], 4)}",
             "",
             "## 2. ⭐推荐方向", "",
             f"- n={star['n']}，命中 {star['hits']}（{_pct(star['rate'])}），"
             f"Wilson 95% CI {_pct(star['wilson_low'])}–{_pct(star['wilson_high'])}",
             f"- {star.get('note', '')}", "",
             "## 3. 让分覆盖", "",
             f"- n={ats['n']}，覆盖 {ats['hits']}（{_pct(ats['rate'])}），"
             f"Wilson 95% CI {_pct(ats['wilson_low'])}–{_pct(ats['wilson_high'])}",
             f"- ROI@1.90 {_pct(ats['roi_190'])}", "",
             "## 4. 模型 vs 市场", "",
             "| 指标 | 模型 | 市场收盘线 |", "|---|---|---|",
             f"| n | {res['model']['n']} | {res['market']['n']} |",
             f"| 分差 MAE | {_num(res['model']['mae'])} | {_num(res['market']['mae'])} |",
             f"| log loss | {_num(ml['logloss'], 4)} | {_num(res['market']['logloss'], 4)} |",
             f"| Brier | {_num(ml['brier'], 4)} | {_num(res['market']['brier'], 4)} |",
             "", "## 5. 校准", ""]
    c = res.get("calibration") or {}
    if c:
        lines += [f"- 方法: `{c.get('method')}` (fit n={c.get('n_fit')})",
                  f"- ECE: raw {_num(c.get('ece_raw'), 4)} → 校准后 {_num(c.get('ece_cal'), 4)}",
                  f"- Brier: raw {_num(c.get('brier_raw'), 4)} → 校准后 {_num(c.get('brier_cal'), 4)}",
                  f"- log loss: raw {_num(c.get('logloss_raw'), 4)} → 校准后 {_num(c.get('logloss_cal'), 4)}"]
    else:
        lines.append("- 无可用校准器 (identity)")
    lines += ["", "## 6. 门禁放行腿", ""]
    g = res.get("gate") or {}
    if "error" in g:
        lines.append(f"- 门禁回放失败: {g['error']}")
    else:
        w, s = g.get("win", {}), g.get("spread", {})
        lines += [f"- 独赢: n={w.get('n')}，命中 {w.get('hits')}（{_pct(w.get('rate'))}），ROI {_pct(w.get('roi'))}",
                  f"- 让分: n={s.get('n')}，覆盖 {s.get('hits')}（{_pct(s.get('rate'))}），ROI {_pct(s.get('roi'))}"]
    lines += ["", "## 7. 信号分桶 (让分覆盖)", "",
              "| 信号 | n | 覆盖 | 覆盖率 | 95% CI |", "|---|---|---|---|---|"]
    for k, v in (res.get("by_signal") or {}).items():
        lines.append(f"| {k} | {v['n']} | {v['hits']} | {_pct(v['rate'])} | "
                     f"{_pct(v['wilson_low'])}–{_pct(v['wilson_high'])} |")
    lines += ["", "> 预测仅供研究参考，不构成投注建议。", ""]
    return "\n".join(lines)
