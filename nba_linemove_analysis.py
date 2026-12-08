# -*- coding: utf-8 -*-
"""
nba_linemove_analysis.py — DK 线移信息量研究（研究层，不进模型，冻结令合规）

背景: 2026-11-04 外部项目 nba-spread-predictor 体检后吸收其"线移特征(spread_change)"思路。
它把线移直接喂模型（无验证）；我们在冻结令内先做纯统计验证，用自有数据回答三个问题：

  Q1 蒸汽方向: 开盘→临场线移向某队后, 该队相对【开盘线】的覆盖率是否 >50%？
      (>50% = 线移携带信息；≈50% = 线移是噪声, 特征无价值)
  Q2 收盘有效性: 全样本相对【临场线】覆盖率 ≈50%？(市场有效性 sanity check, 偏离则数据有问题)
  Q3 模型收敛: 市场朝模型方向收敛 vs 反向偏离的场, 模型方向命中率有无差异？
      (收敛组更高 = 市场事后验证模型 = 模型 CLV 代理为正)

数据源: nba_odds_history.json（14:00/18:00/22:00/06:30 四时点 DK 快照, 均为赛前）
        + nba_predictions_log.json（台账, 已结算场含 actual_margin/hit）
口径: spread 全部为主队视角(负=主队让分)；actual_margin 正=主队赢。
快照时点均为开球前(最早开球=北京次日 08:00, 06:30 快照仍赛前 1.5h)，用
ts <= 比赛日+1 12:00(北京) 保守过滤防混入赛后快照。
n<50 的所有数字只作积累，不作决策依据（冻结令与诚实预期管理双约束）。

用法: python nba_linemove_analysis.py
"""
import json
import os
import sys
from collections import defaultdict

BASE = os.path.dirname(os.path.abspath(__file__))
ODDS_HIST = os.path.join(BASE, "nba_odds_history.json")
LEDGER = os.path.join(BASE, "nba_predictions_log.json")

STEAM_MIN = 1.0          # 线移≥1分才算"蒸汽"（半分内视为无移动）
TIP_GUARD_HOUR = "12"    # 比赛日次日北京 12:00 前的快照视为赛前


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def fnum(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace") if hasattr(sys.stdout, "reconfigure") else None
    hist = load_json(ODDS_HIST, [])
    ledger = load_json(LEDGER, [])
    if not hist:
        print("[linemove] nba_odds_history.json 无数据")
        return

    # ---- 1) 按 (game_date, away, home) 聚合赛前快照 ----
    snaps = defaultdict(list)
    for h in hist:
        gd = (h.get("game_date") or "")[:10]
        a, hm = h.get("away"), h.get("home")
        sp = fnum(h.get("spread"))
        if not gd or not a or not hm or sp is None:
            continue
        # 赛前过滤: 北京 ts <= 比赛日+1 12:00（字符串序比较对 ISO 格式成立）
        try:
            from datetime import date, timedelta
            gd_d = date.fromisoformat(gd)
            guard = (gd_d + timedelta(days=1)).isoformat() + "T" + TIP_GUARD_HOUR
        except ValueError:
            continue
        if (h.get("ts") or "") > guard:
            continue
        snaps[(gd, a, hm)].append((h.get("ts") or "", sp, fnum(h.get("open_spread"))))

    games = {}
    for k, lst in snaps.items():
        lst.sort(key=lambda t: t[0])
        # 开盘线: 优先 ESPN/DK 记录的 open, 缺失用最早快照当前线兜底
        open_sp = next((op for _, _, op in lst if op is not None), None)
        if open_sp is None:
            open_sp = lst[0][1]
        late_sp = lst[-1][1]
        n_snap = len({t for t, _, _ in lst})
        games[k] = {"open": open_sp, "late": late_sp, "n_snap": n_snap,
                    "first_ts": lst[0][0], "last_ts": lst[-1][0]}

    # ---- 2) join 台账已结算场 ----
    scored = {}
    for e in ledger:
        if not e.get("scored") or e.get("actual_margin") is None:
            continue
        k = ((e.get("game_date") or "")[:10], e.get("away"), e.get("home"))
        scored[k] = e

    joined = []
    for k, g in games.items():
        if k not in scored:
            continue
        e = scored[k]
        am = fnum(e.get("actual_margin"))
        m = fnum(e.get("margin"))
        if am is None:
            continue
        joined.append({
            "k": k, "open": g["open"], "late": g["late"], "am": am,
            "m": m, "hit": bool(e.get("hit")), "sig": e.get("sig"),
            "move": g["late"] - g["open"], "n_snap": g["n_snap"],
        })

    print(f"[linemove] 快照游戏 {len(games)} 场, 其中已结算 {len(joined)} 场可分析"
          f"（其余未结算或快照缺失）")
    if not joined:
        print("[linemove] 样本为 0, 继续积累（06:30/22:00 快照任务自动补）")
        return
    n = len(joined)
    if n < 50:
        print(f"[linemove] ⚠️ n={n} < 50: 以下数字仅作积累, 不构成任何决策依据\n")

    # ---- Q2 收盘有效性 (sanity) ----
    cover_close = sum(1 for r in joined if r["am"] > -r["late"])
    print(f"Q2 收盘有效性: 主队覆盖【临场线】 {cover_close}/{n} = {cover_close / n:.1%}"
          f"  (≈50% 为正常, 大幅偏离=数据口径有问题)")

    # ---- Q1 蒸汽方向 ----
    print(f"\nQ1 蒸汽方向 (线移≥{STEAM_MIN:.0f}分, 相对【开盘线】覆盖):")
    buckets = [("线移向主队", lambda mv: mv <= -STEAM_MIN),
               ("无明显移动", lambda mv: -STEAM_MIN < mv < STEAM_MIN),
               ("线移向客队", lambda mv: mv >= STEAM_MIN)]
    for name, cond in buckets:
        sub = [r for r in joined if cond(r["move"])]
        if not sub:
            print(f"  {name}: n=0")
            continue
        # 线移向主队 → 看主队覆盖开盘线; 向客队 → 看客队覆盖(=主队不覆盖开盘线)
        toward_home = "向主队" in name
        if toward_home or "无明显" in name:
            cov = sum(1 for r in sub if r["am"] > -r["open"])
            side = "主队"
        else:
            cov = sum(1 for r in sub if r["am"] < -r["open"])
            side = "客队"
        print(f"  {name}: n={len(sub)} | {side}覆盖开盘线 {cov}/{len(sub)} = {cov / len(sub):.1%}"
              f"  (>52.4%=线移带信息, ≈50%=噪声)")

    # ---- Q3 模型收敛 vs 命中率 ----
    conv_rows = [r for r in joined if r["m"] is not None and abs(r["m"] + r["open"]) >= 1.0]
    print(f"\nQ3 模型收敛分组 (|模型-开盘分歧|≥1分, n={len(conv_rows)}):")
    if conv_rows:
        # 收敛量 = -sign(分歧) * 线移; 正 = 市场朝模型方向移动
        conv_rows2 = []
        for r in conv_rows:
            div = r["m"] + r["open"]
            r2 = dict(r)
            r2["conv"] = -((1 if div > 0 else -1)) * r["move"]
            conv_rows2.append(r2)
        grp_c = [r for r in conv_rows2 if r["conv"] > 0]    # 市场朝模型方向收敛
        grp_d = [r for r in conv_rows2 if r["conv"] < 0]    # 市场反向偏离模型
        for label, grp in (("市场朝模型收敛", grp_c), ("市场反向偏离模型", grp_d)):
            if not grp:
                print(f"  {label}: n=0")
                continue
            hits = sum(1 for r in grp if r["hit"])
            avg_conv = sum(r["conv"] for r in grp) / len(grp)
            print(f"  {label}: n={len(grp)} | 模型方向命中 {hits}/{len(grp)} = {hits / len(grp):.1%}"
                  f" | 平均收敛量 {avg_conv:+.2f} 分")
        # 模型整体 CLV 代理: 平均收敛量 (正=市场事后朝模型方向走)
        all_conv = sum(r["conv"] for r in conv_rows2) / len(conv_rows2)
        print(f"  模型整体 CLV 代理(平均收敛量): {all_conv:+.2f} 分"
              f"  (正=市场事后朝模型方向移动, 模型有真实信息迹象)")

    print("\n[linemove] 解冻门槛备忘: n≥80 且 (蒸汽覆盖>52.4% 或 收敛组命中差≥5pp) 才立项线移特征")


if __name__ == "__main__":
    main()
