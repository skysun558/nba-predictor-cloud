# -*- coding: utf-8 -*-
"""nba_evening_report.py — 每日 21:00 终版推荐简报（与 14:00 版对照）
=================================================================
定时任务（每日 21:00）用：出当日比赛日的「终版推荐简报」，核心是与
14:00「NBA预测」任务入账的版本逐项对照，交代不同点与推荐理由。

对照四层：
  ① 伤停：台账入账快照（14:00 网搜直传） vs ESPN 伤病端点最新（EPM 同链折算）
  ② 模型：影子台账重算预测（最新伤停+最新模型状态） → 分差/胜率变化
  ③ 盘口：竞彩让分线/独赢赔率（v1400 简报解析 vs 实时抓取） + DK 线移序列
  ④ 推荐：信号/星级/组合串按最新口径重算 → 维持/调整/翻转 + 理由

实现要点：不改生产 enrich/台账 —— 用「影子台账」deepcopy 后替换当日
margin/p_home/total/inj_audit 再喂 enrich，复用全部信号/星级/简报口径。
另含补结（14:00 未完赛场 21:00 结算）与 v1400 简报复份。

用法:
  python nba_evening_report.py                # 美东今天（北京明晨场次）
  python nba_evening_report.py --date 2026-11-02
产物:
  nba_report_YYYYMMDD_2100.md   # 对照段 + 终版简报全文
  nba_report_YYYYMMDD_v1400.md  # 14:00 版备份（首跑时自动创建）
"""
import argparse
import copy
import os
import re
import shutil
import sys
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import nba_daily_report as R          # enrich/build_report/fetch_jingcai/LEDGER...
import nba_predict as NP              # build_model/predict/team_injury_impact/STATUS_FACTOR
import nba_epm_fetch as EP            # name_key 名字规范化
from nba_injury_alert import fetch_espn_injuries, dk_line_move

WEEK_NUM_RE = re.compile(r"\|\s*(周[一二三四五六日]\d{3})\s*\|\s*([^|]+?)\s*\|\s*([\d.]+|-)\s*/\s*([\d.]+|-)\s*\|")
SEC_NUM_RE = re.compile(r"\*\*(周[一二三四五六日]\d{3})[ *]")
LINE_RE = re.compile(r"让分线\s+\S+\s+([+-]?[\d.]+)")


def _reconf():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _fnum(v, nd=1):
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return None


def margin_txt(margin):
    m = _fnum(margin)
    if m is None:
        return "-"
    return ("主赢 %.1f" % m) if m > 0 else ("客赢 %.1f" % -m)


def fmt_line(v):
    f = _fnum(v)
    if f is None:
        return "-"
    return "%+.1f" % f


# ---------------------------------------------------------------- v1400 简报解析
def parse_v1400(txt):
    """14:00 简报文本 → {编号: {odds:(客,主), line:让分线文本}}"""
    res = {}
    if not txt:
        return res
    for m in WEEK_NUM_RE.finditer(txt):
        res[m.group(1)] = {"odds": (m.group(3), m.group(4)), "line": None}
    cur = None
    for line in txt.splitlines():
        m2 = SEC_NUM_RE.search(line)
        if m2:
            cur = m2.group(1)
        m3 = LINE_RE.search(line)
        if m3 and cur and cur in res:
            res[cur]["line"] = m3.group(1)
    return res


# ---------------------------------------------------------------- 伤停
def _match_team(data, team_en):
    if team_en in data:
        return data[team_en]
    flat = team_en.replace(" ", "").lower()
    tail = team_en.split()[-1].lower()
    for k, v in data.items():
        kf = k.replace(" ", "").lower()
        if kf == flat or kf == tail or tail in kf:
            return v
    return {}


def fetch_latest_injuries(teams_needed):
    """ESPN 伤病端点 → 今日参赛队最新折算 (inj{team:分}, audit{team:[明细]}, err)"""
    try:
        data = fetch_espn_injuries()
    except Exception as e:
        return None, None, "ESPN 伤病端点不可用: %s" % e
    inj, audit = {}, {}
    for t in sorted(teams_needed):
        players = _match_team(data, t)
        plist = [(nm, v.get("status")) for nm, v in players.items()
                 if v.get("status") in NP.STATUS_FACTOR]
        if not plist:
            continue
        pts, details = NP.team_injury_impact(plist, team_en=t)
        if pts <= 0:
            continue
        inj[t] = round(pts, 2)
        audit[t] = [{"player": n, "status": s, "base": round(float(b), 2),
                     "pts": round(float(c), 2), "src": src}
                    for (n, s, b, c, u, src) in details]
    return inj, audit, None


def _pts_sum(lst):
    return round(sum(float(d.get("pts", 0)) for d in (lst or [])), 2)


def injury_diff(base_side, new_side):
    """→ [(name, old_st, new_st, old_pts, new_pts)] 只列有变化的球员"""
    out = []
    bk = {EP.name_key(d.get("player", "")): d for d in (base_side or [])}
    nk = {EP.name_key(d.get("player", "")): d for d in (new_side or [])}
    for k, d in nk.items():
        o = bk.get(k)
        if o is None:
            out.append((d.get("player"), None, d.get("status"), 0.0, float(d.get("pts", 0))))
        elif (o.get("status") or "") != (d.get("status") or ""):
            out.append((d.get("player"), o.get("status"), d.get("status"),
                        float(o.get("pts", 0)), float(d.get("pts", 0))))
    for k, o in bk.items():
        if k not in nk:
            out.append((o.get("player"), o.get("status"), None, float(o.get("pts", 0)), 0.0))
    return out


# ---------------------------------------------------------------- 模型重算
def recompute_all(base, date_et, inj):
    """最新伤停+最新模型状态重算每场 → {(away,home): predict 返回}"""
    try:
        model = NP.build_model()
        NP.patch_model_espn(model, date_et, days=4)
    except Exception as e:
        return None, "模型重算失败: %s" % e
    out = {}
    for (aw, hm) in base:
        try:
            out[(aw, hm)] = NP.predict(aw, hm, model, inj=inj or {}, date=date_et)
        except Exception:
            out[(aw, hm)] = None
    return out, None


def season_records_patched(rows26, date_et, ledger):
    """与 nba_daily_report.main 简报模式同口径的战绩补齐（ESPN 近 4 日+台账已结）"""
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
    for r in ledger:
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
    return rec26


# ---------------------------------------------------------------- 对照
def _div_of(margin, line_home):
    """模型-市场分歧（主队视角, 负=模型看低主队）"""
    if line_home is None or margin is None:
        return None
    return _fnum(margin) - (-_fnum(line_home))


def verdict_of(old, new, d_home, d_away, margin_d, dk, inj_degraded=False):
    """→ (tag, [理由])"""
    reasons = []
    inj_tot = abs(d_home) + abs(d_away)
    if inj_degraded:
        reasons.append("ESPN 伤病端点本次不可用，伤停无法对照（模型沿用 14:00 入账口径）")
    elif inj_tot >= 0.5:
        bits = []
        if abs(d_home) >= 0.5:
            bits.append("主队伤停净 %+0.1f 分" % d_home)
        if abs(d_away) >= 0.5:
            bits.append("客队伤停净 %+0.1f 分" % d_away)
        if not bits:      # 2026-11-02 修: 合计≥0.5 但各队均<0.5 (如 0.3+0.2) 时输出合计, 防空文案
            bits.append("主客合计净 %+0.1f 分（各队均未达单队0.5阈值）" % (d_home + d_away))
        reasons.append("伤停变化（正值=更严重）: " + "、".join(bits))
    else:
        reasons.append("伤停无实质变化（ESPN 最新端点与入账快照一致）")
    if abs(margin_d) >= 0.5:
        reasons.append("最新伤停重算: 模型分差 %s → %s（修正 %+.1f 分）"
                       % (margin_txt(old.get("margin")), margin_txt(new.get("margin")), margin_d))
    if dk:
        at, now, n = dk
        if abs(now - at) >= 0.5:
            model_home_side = _fnum(new.get("margin"), 2) > 0
            mkt_home_side = (now - at) < 0     # 让分更负=市场更信主队
            agree = model_home_side == mkt_home_side
            reasons.append("DK 线移 %.1f → %.1f（%d 时点）: %s" % (
                at, now, n,
                "移动方向与模型一致=市场确认" if agree else "移动方向与模型相左=警示"))
        else:
            reasons.append("DK 线无实质移动（%.1f → %.1f，市场未对伤停变化重新定价）" % (at, now))
    ol, nl = old.get("line"), new.get("line_home")
    if ol is not None and nl is not None and abs(_fnum(ol) - _fnum(nl)) >= 0.5:
        reasons.append("竞彩让分线 %s → %s" % (fmt_line(ol), fmt_line(nl)))
    if old.get("sig") != new["sig"]:
        reasons.append("❗ 信号翻转 %s → %s（伤停/盘口变化传导）" % (old["sig"], new["sig"]))
        return ("❗ 信号翻转", reasons)
    if inj_tot >= 1.0 or abs(margin_d) >= 1.5:
        return ("⚠️ 调整", reasons)
    if old.get("stars") != new["stars"]:
        reasons.append("星级 %s → %s" % (old["stars"], new["stars"]))
        return ("🔺 星级调整", reasons)
    reasons.append("模型-机构分歧维持（fade/看低信号强度不减）" if new["sig"] == "fade"
                   else "模型与市场定价关系维持不变")
    return ("✅ 维持", reasons)


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="美东比赛日 YYYY-MM-DD（默认美东今天）")
    a = ap.parse_args()
    _reconf()
    date_et = (datetime.strptime(a.date, "%Y-%m-%d").date() if a.date
               else datetime.now(R.ET).date())
    dstr = date_et.isoformat()
    stamp = date_et.strftime("%Y%m%d")

    # ---- 0) 基准（补结前抓取）
    ledger = R.load_json(R.LEDGER, [])
    day_recs = R.match_ledger(ledger, date_et)
    if not day_recs:
        print(f"[evening] 台账无 {dstr} 场次（14:00 任务未入账?），无法对照，退出")
        return
    base = {(e["away"], e["home"]): e for e in day_recs}
    base_scored = {k: bool(e.get("scored")) for k, e in base.items()}

    # v1400 简报基准
    fn_main = os.path.join(BASE, "nba_report_%s.md" % stamp)
    fn_v1400 = os.path.join(BASE, "nba_report_%s_v1400.md" % stamp)
    base_note = "台账入账快照（14:00 任务）"
    v1400_txt = None
    if os.path.exists(fn_v1400):
        v1400_txt = open(fn_v1400, encoding="utf-8").read()
    elif os.path.exists(fn_main):
        v1400_txt = open(fn_main, encoding="utf-8").read()
        try:
            shutil.copy2(fn_main, fn_v1400)
            base_note += "；简报已备份 → %s" % os.path.basename(fn_v1400)
        except Exception:
            pass
    else:
        base_note += "（无简报文件，仅按台账对照）"
    jc14 = parse_v1400(v1400_txt)

    # ---- 1) 补结（14:00 未完赛场，21:00 多半已 Final）
    settle_new = []
    try:
        rc, out = R.run_predict(["--score"])
        print(f"[score] rc={rc}")
        ledger = R.load_json(R.LEDGER, [])
        now_recs = R.match_ledger(ledger, date_et)
        for e in now_recs:
            k = (e["away"], e["home"])
            if e.get("scored") and not base_scored.get(k, False):
                settle_new.append(e)
    except Exception as e:
        print(f"[score] 补结失败（继续对照）: {e}")

    # ---- 2) 最新伤停（ESPN 端点 → EPM 同链折算）
    teams_needed = set()
    for (aw, hm) in base:
        teams_needed.update([aw, hm])
    latest_inj, latest_audit, inj_err = fetch_latest_injuries(teams_needed)
    if inj_err:
        print(f"[injury] {inj_err}（伤停对照降级，模型沿用入账口径）")

    # ---- 3) 模型重算（最新伤停）
    recomp, rc_err = (None, None)
    if latest_inj is not None:
        recomp, rc_err = recompute_all(base, date_et, latest_inj)
        if rc_err:
            print(f"[recompute] {rc_err}")

    # ---- 4) 影子台账 → enrich 重算信号/星级
    games = R.fetch_jingcai()
    src_note = "jingcai"
    jc_date = (date_et + timedelta(days=1)).strftime("%Y-%m-%d")
    games_f = [g for g in games if g["date"] == jc_date]
    if not games_f:
        games_f = R.fetch_espn_odds(date_et)
        src_note = "espn"
    rows = R.load_csv_rows()
    rows26 = [r for r in rows if r.get("season") == "2026-27"]
    rec26 = season_records_patched(rows26, date_et, ledger)
    espn_open = R.fetch_espn_odds_full(date_et, archive=True)   # 21:00 CLV 时点归档
    shadow = copy.deepcopy(ledger)
    for e in shadow:
        if e.get("game_date") != dstr:
            continue
        k = (e["away"], e["home"])
        r = (recomp or {}).get(k)
        if not r:
            continue
        e["margin"] = round(r["margin"], 1)
        e["p_home"] = round(r["p"] * 100, 1)
        if r.get("total"):
            e["total"] = round(r["total"])
        aud = {}
        if (latest_audit or {}).get(e["away"]):
            aud["away"] = latest_audit[e["away"]]
        if (latest_audit or {}).get(e["home"]):
            aud["home"] = latest_audit[e["home"]]
        if aud:
            e["inj_audit"] = aud
    shadow_day = [e for e in shadow if e.get("game_date") == dstr]
    analyzed = R.enrich(games_f, shadow_day, rows, rec26, latest_inj or {},
                        R.SIGMA_DEFAULT, None, espn_open=espn_open)
    if not analyzed:
        print("[evening] 竞彩/ESPN 场次与台账匹配为空，无法出终版，退出")
        return
    new_by_num = {x["num"]: x for x in analyzed}

    # ---- 5) 对照段生成
    L = []
    L.append("# 🌙 NBA 终版推荐简报 · 21:00 与 14:00 对照版 · 美东 %s / 北京 %s 晨\n"
             % (dstr, (date_et + timedelta(days=1)).strftime("%m-%d")))
    L.append("> 对照基准：%s｜伤停最新源：ESPN 伤病端点（EPM 同链折算）｜"
             "模型重算：最新伤停+最新模型状态（影子台账，不动入账基准）\n" % base_note)

    # ① 伤停变化
    # 2026-11-03 修: ESPN 端点抓取失败(latest_audit=None)时不再逐人对照——
    # 此前空列表兜底把 14:00 全部伤停误显示为"解除/复出", 误导性极强
    inj_rows, major = [], []
    inj_degraded = latest_audit is None
    if not inj_degraded:
        for x in analyzed:
            aw, hm = x["away_en"], x["home_en"]
            rec = base.get((aw, hm)) or {}
            e_audit = rec.get("inj_audit") or {}
            for side, team_en, cn in (("away", aw, x["away_cn"]), ("home", hm, x["home_cn"])):
                base_side = e_audit.get(side) or []
                new_side = (latest_audit or {}).get(team_en) or []
                diffs = injury_diff(base_side, new_side)
                d_net = round(_pts_sum(new_side) - _pts_sum(base_side), 1)
                if not diffs and abs(d_net) < 0.05:
                    continue
                for (nm, ost, nst, opt, npt) in diffs:
                    chg = round(npt - opt, 1)
                    row = (x["num"], "%s(%s)" % (nm, cn),
                           ("%s %.1f分" % (ost, opt)) if ost else "无",
                           ("%s %.1f分" % (nst, npt)) if nst else "解除/复出",
                           "%+.1f" % chg)
                    inj_rows.append(row)
                    if abs(chg) >= 1.0:
                        major.append("%s %s %s→%s（%+.1f 分）" % (x["num"], nm, ost or "无伤停", nst or "复出", chg))
    L.append("## 一、伤停对照（14:00 入账快照 → 21:00 ESPN 最新）\n")
    if inj_degraded:
        L.append("⚠️ ESPN 伤病端点本次不可用（超时/网络），无法生成伤停对照；模型沿用 14:00 入账口径，"
                 "待后续伤停突变检测/明晨快照补对照。\n")
    elif inj_rows:
        L.append("| 场次 | 球员(队) | 14:00 | 21:00 | 影响分 |")
        L.append("|---|---|---|---|---|")
        for r in inj_rows:
            L.append("| %s | %s | %s | %s | %s |" % r)
        L.append("")
        if major:
            L.append("**重大变化（≥1.0 分）**：%s\n" % "；".join(major))
    else:
        L.append("全部场次伤停无实质变化 ✅\n")

    # ② 盘口/模型/推荐 对照表
    L.append("## 二、模型 / 盘口 / 推荐对照\n")
    L.append("| 场次 | 对阵 | 模型分差 14→21 | 分歧 14→21 | 竞彩让分 14→21 | DK 线 | 独赢赔率 14→21 | 信号 14→21 | 结论 |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    verdicts = []
    for x in sorted(analyzed, key=lambda r: r["num"]):
        k = (x["away_en"], x["home_en"])
        rec = base.get(k) or {}
        j14 = jc14.get(x["num"]) or {}
        old_margin = rec.get("margin")
        old_line = _fnum(j14.get("line")) if j14.get("line") else None
        old_div = _div_of(old_margin, old_line)
        new_div = x.get("div")
        dk = dk_line_move(x["home_en"], x["away_en"], dstr)
        dk_s = ("%.1f→%.1f" % (dk[0], dk[1])) if dk else "-"
        old_odds = "%s/%s" % (j14.get("odds", ("-", "-")))
        new_odds = "%s/%s" % (
            ("%.2f" % x["odds_away"]) if x.get("odds_away") else "-",
            ("%.2f" % x["odds_home"]) if x.get("odds_home") else "-")
        margin_d = (_fnum(x["margin"]) - _fnum(old_margin)) if (old_margin is not None) else 0.0
        old = {"margin": old_margin, "margin_s": margin_txt(old_margin),
               "sig": rec.get("sig") or "neutral", "stars": rec.get("stars") or "⭐",
               "line": old_line}
        d_home = d_away = 0.0
        if latest_audit is not None:
            e_audit = rec.get("inj_audit") or {}
            d_away = round(_pts_sum((latest_audit or {}).get(x["away_en"]) or [])
                           - _pts_sum(e_audit.get("away") or []), 1)
            d_home = round(_pts_sum((latest_audit or {}).get(x["home_en"]) or [])
                           - _pts_sum(e_audit.get("home") or []), 1)
        tag, reasons = verdict_of(old, x, d_home, d_away, margin_d, dk,
                                  inj_degraded=(latest_audit is None))
        verdicts.append((x, tag, reasons, old))
        sig_chg = "" if old["sig"] == x["sig"] else "❗"
        L.append("| %s | %s @ %s | %s → %s | %s → %s | %s → %s | %s | %s → %s | %s → %s%s | %s |" % (
            x["num"], x["away_cn"], x["home_cn"],
            margin_txt(old_margin), margin_txt(x["margin"]),
            ("%.1f" % old_div) if old_div is not None else "-",
            ("%.1f" % new_div) if new_div is not None else "-",
            fmt_line(old_line), fmt_line(x.get("line_home")),
            dk_s, old_odds, new_odds,
            old["sig"], x["sig"], sig_chg, tag))
    L.append("")

    # ③ 逐场结论与理由
    L.append("## 三、逐场结论与推荐理由\n")
    value_sigs = []
    for (x, tag, reasons, old) in verdicts:
        L.append("- **%s %s @ %s**（%s ⭐%s）："
                 % (x["num"], x["away_cn"], x["home_cn"], x["stars"],
                    " 看低信号" if x["sig"] == "fade" else
                    (" 看高打折" if x["sig"] == "fade_home" else "")))
        for rs in reasons:
            L.append("  - %s" % rs)
        if x["sig"] == "fade" or (x.get("edge") is not None and abs(x["edge"]) >= 0.08):
            value_sigs.append("%s（%s，分歧 %.1f 分）" % (
                x["num"], x["sig"], x["div"] if x.get("div") is not None else 0.0))
    L.append("")

    # ④ 对账补结
    L.append("## 四、对账补结（14:00 未完赛 → 21:00 已结）\n")
    if settle_new:
        L.append("| 编号 | 对阵 | 模型 | 实际 | 误差 | 命中 |")
        L.append("|---|---|---|---|---|---|")
        for e in settle_new:
            hit = "✓" if e.get("hit") else "✗"
            err = _fnum((e.get("margin") or 0) - (e.get("actual_margin") or 0))
            L.append("| %s | %s @ %s | %s | %s | %+.1f | %s |" % (
                (jc14.get("") or {}).get("num") or next(
                    (x["num"] for x in analyzed
                     if x["away_en"] == e["away"] and x["home_en"] == e["home"]), "-"),
                e["away"], e["home"], margin_txt(e.get("margin")),
                margin_txt(e.get("actual_margin")), err or 0.0, hit))
        L.append("")
    else:
        L.append("无新增结算（14:00 已全部结清，或场次仍未 Final）\n")

    # ⑤ 价值日与终版推荐摘要
    L.append("## 五、终版价值日判定与推荐摘要\n")
    if value_sigs:
        L.append("- 价值信号场（终版口径）：%s" % "；".join(value_sigs))
        L.append("- 价值日判定：**是**（%d 场价值信号），晚间下注仍须过门禁（EV≥1.05 / 赔率≥1.20 / 非看高方向）" % len(value_sigs))
    else:
        L.append("- 价值信号场（终版口径）：无 → 价值日判定：**否**，清淡日整体空仓为正确输出")
    L.append("- 终版组合推荐见下方简报③节（已按最新伤停/盘口重算）")
    L.append("- 风险提示：美东 13:30/17:00 仍有官方伤停最终更新窗口，"
             "明晨 06:30 收盘快照归档；竞彩停售前如有突发伤停以伤停突变检测提醒为准\n")

    # ---- 6) writeback + 进化 + 终版简报全文
    try:
        R.writeback_stars(date_et, analyzed)          # 终版星级/信号写回台账
    except Exception as e:
        print(f"[writeback] failed: {e}")
    note, evo_md = R.evolve(R.load_json(R.LEDGER, []), rows)
    try:
        bpi = R.fetch_espn_bpi(date_et)
    except Exception as e:
        print(f"[bpi] failed: {e}")
        bpi = {}
    md = R.build_report(date_et, analyzed, evo_md, latest_inj or {}, bpi=bpi)
    L.append("---\n")
    L.append("# 以下为终版简报全文（最新伤停重算口径）\n")
    L.append(md)

    # 2026-11-07 ⭐⭐⭐ 兑现台账: 每日随终版刷新 Excel + 简报附速览段 (失败不影响主流程)
    s3 = None
    try:
        import nba_star3_report as S3
        s3 = S3.run()
        L.append("\n---\n")
        L.append("## ⭐⭐⭐ 重点推荐兑现速览（每日更新 · 明细见 NBA三星推荐台账.xlsx）\n")
        L.append(s3["md"])
    except Exception as _e:
        print(f"[star3] 跳过: {_e}")

    fn_out = os.path.join(BASE, "nba_report_%s_2100.md" % stamp)
    with open(fn_out, "w", encoding="utf-8") as f:
        f.write("\n".join(L))

    # 2026-11-07 竞彩赔率快照 + ⭐重点串100元追踪表 (终版落盘后刷新, 失败不影响主流程)
    try:
        import nba_jc_track as JT
        JT.run(do_snap=True, do_track=True, quiet=True)
        print("[jc-track] 竞彩快照+追踪表已更新")
    except Exception as _e:
        print(f"[jc-track] 跳过: {_e}")

    # ---- 7) stdout 精华
    print("=" * 62)
    print("NBA 终版推荐简报 · 21:00 与 14:00 对照")
    print("=" * 62)
    if settle_new:
        print("[补结] 新结算 %d 场: %s" % (
            len(settle_new),
            "；".join("%s @ %s %s（%s）" % (e["away"], e["home"],
                                          margin_txt(e.get("actual_margin")),
                                          "✓" if e.get("hit") else "✗")
                      for e in settle_new)))
    else:
        print("[补结] 无新增结算")
    if latest_audit is None:
        print("[伤停] ESPN 端点不可用，伤停/模型对照降级")
    elif not inj_rows:
        print("[伤停] 全部场次与 14:00 入账快照一致，无实质变化")
    else:
        print("[伤停] 变化 %d 条%s" % (
            len(inj_rows), ("；重大: " + "；".join(major)) if major else ""))
    chg = [v for v in verdicts if v[1] != "✅ 维持"]
    print("[推荐] 维持 %d / 调整或翻转 %d（共 %d 场）" % (
        len(verdicts) - len(chg), len(chg), len(verdicts)))
    for (x, tag, reasons, old) in chg:
        print("  %s %s @ %s: %s — %s" % (x["num"], x["away_cn"], x["home_cn"], tag, reasons[0]))
    print("[价值日] %s" % ("是: " + "；".join(value_sigs) if value_sigs else "否（清淡日，空仓正确）"))
    if s3:
        print("[star3] ⭐⭐⭐兑现速览: 累计 %d/%d (%.1f%%) | 大分差型 %d/%d | 平盘型 %d/%d | 台账: NBA三星推荐台账.xlsx" % (
            s3["hits"], s3["n"], s3["rate"] * 100, s3["big"][0], s3["big"][1], s3["small"][0], s3["small"][1]))
    print("[evolve] %s" % (note or "updated"))
    print("终版文件: %s" % fn_out)


if __name__ == "__main__":
    main()
