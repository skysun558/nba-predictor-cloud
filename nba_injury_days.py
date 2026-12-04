# -*- coding: utf-8 -*-
"""
nba_injury_days.py — 伤病缺席时长(out_days)侧挂采集器 (2026-11-02 建, 冻结期合法通道)
==========================================================================================
动机: "双重计费偏差"假设——整季缺席球员的缺阵已被收盘线吸收进评分先验, 再全额扣
EPM 影响分=重复收费(实例: 勇士 Butler/Moody 开季前挂 Out, 10-28 快船@勇士模型误差
-12.6)。裁决需要"缺席时长×实际误差"回归, 而 ESPN 伤停端点的 date 字段(伤病起始日)
在球员复出后即湮灭——今天 Coby White 复出, 他的起始日已不可查。不每日快照, 数据
永久丢失。

设计(零侵入生产线, 不改任何既有脚本/字段):
  · 快照: ESPN injuries 端点(含 date)→ nba_injury_days_log.json, 键=快照日
  · 回填: 台账 inj_audit 条目缺 out_days 时, 按"≤比赛日的最新快照"取起始日计算
    out_days = 比赛日 - 伤病起始日; 只新增字段、绝不覆盖既有数据(幂等)
  · 摘要: 整季型/中期/新增型分桶统计(阈值暂定, 11-09 解冻日随校准器第⑤分桶定稿)

边界(如实):
  · 快照起点 2026-11-02; 此前复出的球员起始日已不可查→跳过(待回填计数可见)
  · ESPN date 为 UTC、台账 game_date 为美东, ±1 天误差在分桶粒度下可接受
  · inj_date 晚于比赛日(数据错位)跳过不写; 无伤停审计的旧条目不动
用法: python nba_injury_days.py                  (快照+回填+摘要, 14:00 任务挂载)
      python nba_injury_days.py --backfill-only  (离线: 只回填已有快照)
      python nba_injury_days.py --report         (只读摘要)
"""
import argparse
import json
import os
import sys
import urllib.request
from datetime import date, datetime

BASE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(BASE, "nba_injury_days_log.json")
LEDGER_PATH = os.path.join(BASE, "nba_predictions_log.json")

INJ_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# 分桶阈值(暂定, 随校准器第⑤分桶数据定稿): ≥14=整季型(开季前挂伤), 8~13=中期, ≤7=新增型
BUCKET_LONG, BUCKET_MID = 14, 8


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- 快照
def fetch_injuries(retries=3):
    """ESPN injuries 端点 → [(队名, 球员, 状态, 起始日YYYY-MM-DD)]"""
    for att in range(retries):
        try:
            req = urllib.request.Request(INJ_URL, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r)
            out = []
            for t in d.get("injuries", []):
                team = t.get("displayName") or ""
                for inj in t.get("injuries", []) or []:
                    nm = ((inj.get("athlete") or {}).get("displayName")) or ""
                    st = inj.get("status") or ""
                    dt = (inj.get("date") or "")[:10]     # "2026-10-16T16:11Z" → "2026-10-16"
                    if team and nm and st and dt:
                        out.append((team, nm, st, dt))
            return out
        except Exception as e:
            print(f"[inj-days] 第{att+1}次抓取失败: {type(e).__name__} {str(e)[:80]}")
    return None


def take_snapshot(log, rows, snap_date=None):
    """rows → log[快照日][队][球员] = {status, inj_date}; 返回更新后的 log
    inj_date 在此边界归一化为 YYYY-MM-DD(取前10位)——不依赖调用方预处理"""
    snap_date = snap_date or date.today().isoformat()
    day = log.setdefault(snap_date, {})
    n = 0
    for team, player, status, inj_date in rows:
        day.setdefault(team, {})[player] = {"status": status, "inj_date": (inj_date or "")[:10]}
        n += 1
    # 自修剪: 只留最近 200 个快照日 (体量极小, 200 天足够覆盖整个赛季)
    for k in sorted(log.keys())[:-200]:
        del log[k]
    return log, n


# ---------------------------------------------------------------- 回填
def pick_snapshot_date(log, game_date):
    """选 ≤比赛日的最新快照; 比赛日早于全部快照时用最早的一份(尽力回填)"""
    dates = sorted(log.keys())
    if not dates:
        return None
    cand = [d for d in dates if d <= game_date]
    return cand[-1] if cand else dates[0]


def backfill(ledger, log):
    """台账 inj_audit 缺 out_days 的条目按快照起始日回填(只新增, 幂等)
    → (回填数, 未匹配数, 修改过的条目数)"""
    filled = unmatched = touched = 0
    for e in ledger:
        ia = e.get("inj_audit") or {}
        gd = e.get("game_date")
        if not gd or not isinstance(ia, dict):
            continue
        snap_d = pick_snapshot_date(log, gd)
        if not snap_d:
            continue
        snap = log[snap_d]
        entry_touched = False
        for side in ("away", "home"):
            items = ia.get(side)
            team = e.get(side)
            if not isinstance(items, list) or not team:
                continue
            tmap = snap.get(team) or {}
            for it in items:
                if not isinstance(it, dict) or "out_days" in it:
                    continue                          # 已有→绝不覆盖
                rec = tmap.get(it.get("player"))
                if not rec:
                    unmatched += 1
                    continue                          # 快照无此人(复出湮灭/未收录)
                try:
                    od = (date.fromisoformat(gd) - date.fromisoformat(rec["inj_date"])).days
                except Exception:
                    unmatched += 1
                    continue
                if od < 0:
                    unmatched += 1
                    continue                          # 起始日晚于比赛日=数据错位
                it["out_days"] = od
                filled += 1
                entry_touched = True
        if entry_touched:
            touched += 1
    return filled, unmatched, touched


# ---------------------------------------------------------------- 摘要
def summarize(ledger):
    """→ (分桶统计 dict, 最新比赛日的明细行 list, 待回填计数)"""
    buckets = {"long": [], "mid": [], "new": []}
    pending = 0
    latest_gd = max((e.get("game_date") or "" for e in ledger), default="")
    detail = []
    for e in ledger:
        ia = e.get("inj_audit") or {}
        if not isinstance(ia, dict) or not ia:
            continue
        for side in ("away", "home"):
            for it in ia.get(side) or []:
                if not isinstance(it, dict):
                    continue
                od = it.get("out_days")
                if od is None:
                    pending += 1
                    continue
                rec = {"game": f"{e.get('away','?')} @ {e.get('home','?')}",
                       "player": it.get("player"), "out_days": od,
                       "pts": it.get("pts")}
                if od >= BUCKET_LONG:
                    buckets["long"].append(rec)
                elif od >= BUCKET_MID:
                    buckets["mid"].append(rec)
                else:
                    buckets["new"].append(rec)
                if e.get("game_date") == latest_gd:
                    detail.append(rec)
    return buckets, sorted(detail, key=lambda r: -r["out_days"]), pending


def print_summary(ledger, log):
    buckets, detail, pending = summarize(ledger)
    print("===== 伤病缺席时长摘要 (out_days 回填状态) =====")
    nsnap = len(log)
    print(f"快照天数: {nsnap} (最早 {min(log.keys()) if log else '-'}) | "
          f"已回填 {sum(len(v) for v in buckets.values())} 条 | 待回填(快照无此人/数据错位) {pending} 条")
    for key, label in (("long", f"整季型 ≥{BUCKET_LONG}天(双重计费高危)"),
                       ("mid", f"中期 {BUCKET_MID}~{BUCKET_LONG-1}天"),
                       ("new", f"新增型 <{BUCKET_MID}天")):
        v = buckets[key]
        if v:
            print(f"  {label}: {len(v)} 条, 平均影响分 "
                  f"{sum(x['pts'] or 0 for x in v) / len(v):.1f}")
    latest_gd = max((e.get("game_date") or "" for e in ledger), default="")
    if detail:
        print(f"\n最新比赛日 {latest_gd} 的伤停缺席时长(降序):")
        for r in detail[:12]:
            print(f"  {r['player']:<24} 缺席 {r['out_days']:>3} 天 | 影响分 {r['pts']}")


# ---------------------------------------------------------------- 入口
def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="伤病缺席时长(out_days)侧挂采集器")
    ap.add_argument("--backfill-only", action="store_true", help="离线: 只回填已有快照")
    ap.add_argument("--report", action="store_true", help="只读摘要, 不抓取不写台账")
    args = ap.parse_args()

    log = load_json(LOG_PATH, {})
    ledger = load_json(LEDGER_PATH, [])

    if args.report:
        print_summary(ledger, log)
        return

    if not args.backfill_only:
        rows = fetch_injuries()
        if rows is None:
            print("[inj-days] 抓取失败, 沿用已有快照继续回填")
        elif not rows:
            print("[inj-days] 端点返回空, 沿用已有快照继续回填")
        else:
            log, n = take_snapshot(log, rows)
            save_json(LOG_PATH, log)
            print(f"[inj-days] 快照落盘: {n} 名伤员 → {LOG_PATH}")

    filled, unmatched, touched = backfill(ledger, log)
    if filled:
        save_json(LEDGER_PATH, ledger)
        print(f"[inj-days] 台账回填: 新增 out_days {filled} 条 (涉及 {touched} 场), "
              f"未匹配 {unmatched} 条(复出湮灭/数据错位)")
    else:
        print(f"[inj-days] 台账无新增回填 (未匹配 {unmatched} 条)")
    print_summary(ledger, log)


if __name__ == "__main__":
    main()
