# -*- coding: utf-8 -*-
"""nba_injury_alert.py — 伤停突变检测器 (2026-10-29)
=====================================================
轮询 ESPN 官方伤病 JSON 端点 (Rotowire 数据, 分钟~小时级), 与上次快照及
今日已入账预测对比, 检出三类突变: ① 新增伤停 ② 状态变化 ③ 解除/复出。

对每条突变用与预测引擎同一条 EPM 取值链折算影响分 (EPM 主源→手工档→0.3);
对已入账且竞彩在售的比赛给出纯市场口径错价判定:
  - DK 线自下注时点起移动 ≥1.5 分 & 竞彩挂盘固定 → 🎯 竞彩错价候选
  - EPM 影响 ≥1.0 分但 DK 未动 → ⚡ 市场尚未定价 (早期窗口)
设计边界: 电脑关机时段(北京 0:00~7:00=美东下午突发高峰)抓不到, 属硬边界。

用法:
  python nba_injury_alert.py            # 抓取+对比+更新基线 (定时任务用)
  python nba_injury_alert.py --status   # 只看当前基线摘要, 不抓取
状态文件: nba_injury_state.json  |  日志: nba_injury_alert_log.json (cap 500)
"""
import argparse
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta

import nba_daily_report as R          # ET/ODDS_HISTORY/load_json/save_json/fetch_jingcai/CN2EN
import nba_predict as NP              # STATUS_FACTOR/PLAYER_IMPACT/INJ_CAP
import nba_epm_fetch as EP            # EPM 缓存查询

import os
BASE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(BASE, "nba_injury_state.json")
ALERT_LOG = os.path.join(BASE, "nba_injury_alert_log.json")
INJ_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
TEAM_ROSTER = os.path.join(BASE, "nba_team_roster.json")   # 球员→真实球队 权威映射缓存
TEAM_MAP_TTL = 5 * 86400      # 名单缓存 5 天, 赛季内交易极少数; --rebuild 强制刷新
MATERIAL = 1.0              # 加权影响变化 ≥1.0 分视为重大
DK_MOVE_ALERT = 1.5         # DK 线自下注时点移动 ≥1.5 分 & 竞彩在售 → 错价候选
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
EN2CN = {v: k for k, v in R.CN2EN.items()}


def now_str():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


# ---------------------------------------------------------------- 数据源
def fetch_team_map(force=False):
    """按 30 队 id 拉 roster, 构建 球员(规范化名)→真实球队 权威映射并缓存。
    修复 ESPN 伤病接口将球员挂错队分组的已知数据问题 (2026-11-05)。
    roster 按队 id 请求, 顶层 team.displayName 为权威队名 (与记分板/伤停口径一致)。
    失败/未命中时调用方回退原分组名, 不阻塞主流程。
    """
    if not force and os.path.exists(TEAM_ROSTER):
        try:
            c = json.load(open(TEAM_ROSTER, encoding="utf-8"))
            if time.time() - (c.get("updated_ts") or 0) < TEAM_MAP_TTL:
                return c.get("map", {}) or {}
        except Exception:
            pass
    rmap = {}
    for tid in range(1, 31):
        try:
            u = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{tid}/roster"
            d = json.load(urllib.request.urlopen(
                urllib.request.Request(u, headers=UA), timeout=12))
            tdisp = (d.get("team") or {}).get("displayName") or ""
            if not tdisp:
                continue
            for a in (d.get("athletes") or []):
                full = f"{a.get('firstName','')} {a.get('lastName','')}".strip()
                if full:
                    rmap[EP.name_key(full)] = tdisp
        except Exception:
            continue   # 单队失败跳过, 不阻塞
    try:
        R.save_json(TEAM_ROSTER, {"updated_ts": time.time(), "map": rmap})
    except Exception:
        pass
    return rmap


def fetch_espn_injuries():
    """ESPN 伤病 JSON → {team_en: {player_name: {status, date}}}

    用 roster 权威映射把伤员归到真实球队 (ESPN 伤病接口自身会挂错队)。
    """
    team_map = fetch_team_map()
    req = urllib.request.Request(INJ_URL, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.load(r)
    out = {}
    for t in d.get("injuries", []):
        orig = t.get("displayName") or ""
        if not orig:
            continue
        for inj in t.get("injuries", []) or []:
            nm = ((inj.get("athlete") or {}).get("displayName")) or ""
            st = inj.get("status") or ""
            if not nm or not st:
                continue
            # 权威映射纠正: 命中用真实球队, 未命中回退原分组
            team = team_map.get(EP.name_key(nm)) or orig
            out.setdefault(team, {})[nm] = {"status": st, "date": inj.get("date") or ""}
    return out


# ---------------------------------------------------------------- EPM 影响分
def epm_base(name):
    """与预测引擎同链: EPM 缓存 → 手工档 → 0.3 → (base, source)"""
    try:
        cache = EP.load_cache(offline=True)
        p = EP.find_player(cache, name) if cache else None
        if p and p.get("impact_suggested") is not None:
            return float(p["impact_suggested"]), "EPM"
    except Exception:
        pass
    if name in NP.PLAYER_IMPACT:
        return float(NP.PLAYER_IMPACT[name]), "手工"
    return float(NP.UNKNOWN_PLAYER_DEFAULT), "默认"


def w(base, status):
    return base * NP.STATUS_FACTOR.get(status, 0.5)


# ---------------------------------------------------------------- 对比
def diff_injuries(state_players, current):
    """→ [(type, team, player, old_st|None, new_st|None)]"""
    chg = []
    skey = {k: k for k in state_players}
    for team, players in current.items():
        for nm, v in players.items():
            k = EP.name_key(nm)
            old = state_players.get(k)
            if old is None:
                chg.append(("new", team, nm, None, v["status"]))
            elif old.get("status") != v["status"]:
                chg.append(("status", team, nm, old.get("status"), v["status"]))
    cur_keys = {EP.name_key(nm) for t in current.values() for nm in t}
    for k, old in state_players.items():
        if k not in cur_keys:
            chg.append(("off", old.get("team", "?"), old.get("name", k),
                        old.get("status"), None))
    return chg


def ledger_baseline(today_et):
    """今日已入账比赛的预测时伤停基准 → {(away,home): {name_key: status}}"""
    out = {}
    for e in R.load_json(R.LEDGER, []):
        if e.get("game_date") != today_et.strftime("%Y-%m-%d"):
            continue
        aud = e.get("inj_audit") or {}
        base = {}
        for side in ("away", "home"):
            for p in aud.get(side, []) or []:
                if isinstance(p, dict):
                    base[EP.name_key(p.get("player", ""))] = p.get("status", "")
        if base:
            out[(e.get("away"), e.get("home"))] = base
    return out


def dk_line_move(home, away, game_date):
    """odds_history 中该场最早/最新让分 → (at, now, n) 或 None"""
    snaps = [o for o in R.load_json(R.ODDS_HISTORY, [])
             if o.get("game_date") == game_date and o.get("home") == home and o.get("away") == away
             and isinstance(o.get("spread"), (int, float))]
    if len(snaps) < 2:
        return None
    snaps.sort(key=lambda s: s.get("ts", ""))
    return float(snaps[0]["spread"]), float(snaps[-1]["spread"]), len(snaps)


def jc_line(home_en):
    """竞彩在售线 (主视角, 负=让) 或 None"""
    try:
        cn = EN2CN.get(home_en)
        if not cn:
            return None, None
        for g in R.fetch_jingcai():
            if g.get("home_cn") == cn:
                return g.get("rangfen"), g.get("num")
    except Exception:
        pass
    return None, None


# ---------------------------------------------------------------- 主流程
def run():
    today_et = datetime.now(R.ET).date()
    gd = today_et.strftime("%Y-%m-%d")
    state = R.load_json(STATE, {})
    players = state.get("players", {})

    current = fetch_espn_injuries()
    n_cur = sum(len(v) for v in current.values())

    if not players:
        newp = {}
        for team, pmap in current.items():
            for nm, v in pmap.items():
                newp[EP.name_key(nm)] = {"name": nm, "team": team, "status": v["status"],
                                         "date": v["date"], "first_seen": now_str()}
        R.save_json(STATE, {"updated": now_str(), "players": newp})
        print(f"[伤停检测] 基线初始化: {len(newp)} 名伤停球员入库 (本次不产报警, 下次起对比)")
        return

    chg = diff_injuries(players, current)
    ledger_base = ledger_baseline(today_et)
    alerts, minor = [], []
    for typ, team, nm, old_st, new_st in sorted(chg, key=lambda c: c[0]):
        base, src = epm_base(nm)
        if typ == "new":
            delta = w(base, new_st)
            line = f"{nm} ({team}) 新增伤停 [{new_st}] 影响 {delta:.1f} 分({src})"
        elif typ == "status":
            delta = w(base, new_st) - w(base, old_st)
            line = f"{nm} ({team}) 状态 {old_st}→{new_st} 影响 {w(base, old_st):.1f}→{w(base, new_st):.1f} (Δ{delta:+.1f}, {src})"
        else:
            delta = -w(base, old_st or "")
            line = f"{nm} ({team}) 已解除 [{old_st}] (释放 {base:.1f} 分, {src})"
        # 重大判定: 任一状态的加权影响 ≥1.5 (球星状态转变防漏报) 或加权增量 ≥1.0
        mat = abs(delta) >= MATERIAL or max(
            w(base, new_st) if new_st else 0.0,
            w(base, old_st) if old_st else 0.0) >= 1.5
        # 是否命中今日已入账比赛
        game_key, dk, jc, verdict = None, None, (None, None), ""
        for (aw, hm), base_st in ledger_base.items():
            if team in (aw, hm):
                game_key = f"{aw} @ {hm}"
                logged = base_st.get(EP.name_key(nm))
                dk = dk_line_move(hm, aw, gd)
                if new_st and logged and new_st != logged:
                    line += f"  ⚠️预测基准为[{logged}]"
                if typ != "off" and mat:
                    if dk:
                        at, now_, _n = dk
                        mv = now_ - at
                        expect = delta if team == hm else -delta
                        if abs(mv) >= DK_MOVE_ALERT:
                            rf, num = jc_line(hm)
                            verdict = (f"🎯竞彩错价候选(市场已动{mv:+.1f}/EPM预期{expect:+.1f}; "
                                       f"竞彩线{rf if rf is not None else '?'} vs DK {now_:+.1f}"
                                       + (f" 编号{num}" if num else "") + ")")
                        else:
                            verdict = f"⚡市场尚未定价(DK 仅动{mv:+.1f}, EPM 预期{expect:+.1f})"
                    else:
                        verdict = "ℹ️无 DK 两点快照可判线移"
                break
        rec = {"player": nm, "team": team, "type": typ, "old": old_st, "new": new_st,
               "base": round(base, 2), "src": src, "delta": round(delta, 2),
               "game": game_key, "verdict": verdict}
        if mat or verdict:
            alerts.append(rec)
        else:
            minor.append(rec)

    # 更新基线
    cur_keys = {EP.name_key(nm): (t, nm, v) for t, pmap in current.items() for nm, v in pmap.items()}
    newp = {}
    for k, (t, nm, v) in cur_keys.items():
        old = players.get(k, {})
        newp[k] = {"name": nm, "team": t, "status": v["status"], "date": v["date"],
                   "first_seen": old.get("first_seen") or now_str(), "last_seen": now_str()}
    R.save_json(STATE, {"updated": now_str(), "players": newp})

    log = R.load_json(ALERT_LOG, [])
    log.append({"ts": now_str(), "n_current": n_cur, "alerts": alerts, "minor": minor})
    R.save_json(ALERT_LOG, log[-500:])

    print(f"[伤停检测] {now_str()} 现伤停 {n_cur} 人 | 重大 {len(alerts)} 一般 {len(minor)}")
    for a in alerts:
        print(f"  {'🎯' if '错价' in a['verdict'] else '⚡' if '尚未' in a['verdict'] else '❗'} "
              f"{a['player']} ({a['team']}): {a['type']} {a['old'] or ''}→{a['new'] or ''} "
              f"Δ{a['delta']:+.1f}分({a['src']}) {('[' + a['game'] + ']') if a['game'] else ''} {a['verdict']}")
    for m in minor[:8]:
        print(f"  · {m['player']} ({m['team']}): {m['type']} {m['old'] or ''}→{m['new'] or ''} Δ{m['delta']:+.1f}")
    if not chg:
        print("  无变化")


def status_view():
    state = R.load_json(STATE, {})
    ps = state.get("players", {})
    rows = []
    for k, p in ps.items():
        b, src = epm_base(p.get("name", k))
        rows.append((w(b, p.get("status", "")), p))
    rows.sort(key=lambda x: -x[0])
    print(f"[基线] {state.get('updated')} | 共 {len(ps)} 人 | 加权影响 Top:")
    for tot, p in rows[:15]:
        b, src = epm_base(p.get("name", ""))
        print(f"  {tot:4.1f} {p.get('name',''):<26} {p.get('team',''):<24} [{p.get('status','')}] ({src})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="伤停突变检测器")
    ap.add_argument("--status", action="store_true", help="只看基线摘要, 不抓取")
    ap.add_argument("--rebuild-team", action="store_true", help="强制重建球员队名映射缓存后继续运行")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if a.rebuild_team:
        m = fetch_team_map(force=True)
        print(f"[队名映射] 重建完成: {len(m)} 名球员 → 真实球队 (缓存 {os.path.basename(TEAM_ROSTER)})")
    if a.status:
        status_view()
    else:
        run()
