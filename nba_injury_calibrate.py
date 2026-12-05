# -*- coding: utf-8 -*-
"""
nba_injury_calibrate.py — 球员级伤病影响分校准器
================================================================
把 PLAYER_IMPACT 从"手工分档"进化为"数据校准":
  读取台账已结算场的 inj_audit(球员/状态/折算分) 与实际误差, 回归出
  ① 总体系数(伤病扣减整体偏重/偏轻)
  ② 按状态分桶(Out/Doubtful/Questionable 的真实折算比 — Questionable 0.5 是否合理)
  ③ 按影响档位分桶(核心/主力/轮换的档位是否准确)
  ④ 按来源分桶(手工/EPM/默认 — 2026-10-29 EPM 全面接管后, 对比两代口径的实战误差)

用法: python nba_injury_calibrate.py
数据要求: 台账已结算场 ≥30 条带 inj_audit 的记录才给出调整建议, 否则只报进度
"""
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
LEDGER = os.path.join(BASE, "nba_predictions_log.json")
try:
    import nba_predict as NP
    TIER = {}
    for name, base_pts in NP.PLAYER_IMPACT.items():
        if base_pts >= 2.5: TIER[name] = "核心"
        elif base_pts >= 1.5: TIER[name] = "主力"
        elif base_pts >= 0.6: TIER[name] = "轮换"
        else: TIER[name] = "边缘"
    STATUS_APPLIED = dict(NP.STATUS_FACTOR)
    INJ_CAP = NP.INJ_CAP
except Exception:
    TIER, STATUS_APPLIED, INJ_CAP = {}, {}, {}
    INJ_CAP = 8.0


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    with open(LEDGER, encoding="utf-8") as f:
        led = json.load(f)

    # 2026-12 审计: 先按球队去均值, 去掉“球队实力/系统性偏差”再回归,
    # 避免把球队整体高估/低估误算成伤病影响; 要求 n>=100 才给建议。
    raw = []
    for e in led:
        if not e.get("scored") or not e.get("inj_audit"):
            continue
        am = e.get("actual_margin")
        pm = e.get("margin")
        if am is None or pm is None:
            continue
        err_home = float(am) - float(pm)
        for side in ("away", "home"):
            det = e["inj_audit"].get(side)
            if not det:
                continue
            D = min(sum(float(p.get("pts", 0.0)) for p in det), INJ_CAP)
            if D <= 0:
                continue
            team = e.get("home") if side == "home" else e.get("away")
            err_team = err_home if side == "home" else -err_home
            raw.append((D, err_team, team, det))

    team_mean = {}
    _tmp = {}
    for D, err, team, det in raw:
        _tmp.setdefault(team, []).append(err)
    team_mean = {k: sum(v) / len(v) for k, v in _tmp.items() if v}

    obs, by_status, by_tier, by_src = [], {}, {}, {}
    by_dur = {}   # ⑤ 缺席时长分桶 (2026-11-04 增; nba_injury_days 回填 out_days 后可用)
    for D, err_team, team, det in raw:
        # 残差化: 去掉球队平均误差 (近似控制球队实力/系统性偏差)
        resid = err_team - team_mean.get(team, 0.0)
        obs.append((D, resid))
        for p in det:
            st = p.get("status", "?")
            src = p.get("src", "手工")   # 旧条目无 src = 手工档时代
            by_status.setdefault(st, []).append(resid / max(1e-9, D))
            tier = TIER.get(p.get("player", ""), "未收录")
            by_tier.setdefault(tier, []).append(resid / max(1e-9, D))
            by_src.setdefault(src, []).append(resid / max(1e-9, D))
            od = p.get("out_days")
            if od is not None:
                bucket = "整季≥14天" if od >= 14 else ("中期8~13天" if od >= 8 else "新伤<8天")
                by_dur.setdefault(bucket, []).append(resid / max(1e-9, D))

    n = len(obs)
    print("=" * 64)
    print("  球员级伤病影响校准器 (v2: 球队去均值 + n≥100)")
    print("=" * 64)
    print(f"  可用观测: {n} 条 (要求 ≥100 才给调整建议)")
    print(f"  当前口径: EPM 缓存主源 (2026-10-29 接管) → 手工分档兑底 → 默认 0.3; STATUS_FACTOR {STATUS_APPLIED} × 上限 {INJ_CAP}")
    print()

    if n < 100:
        print(f"  ⏳ 样本不足 ({n}/100): 继续每日 --predict 带 --injury 球员级格式入账,")
        print("     --score 对账后样本自动累积, 满 100 条后本工具输出调整建议。")
        print("     注: 本工具是观察性回归, 不是因果估计; 任何系数变更须人工确认。")
        return

    # ① 总体系数: err_team ~ D 的 OLS 斜率; slope>0 → 模型扣多了, 建议乘 (1-slope)
    sx = sum(o[0] for o in obs); sy = sum(o[1] for o in obs)
    sxx = sum(o[0] ** 2 for o in obs); sxy = sum(o[0] * o[1] for o in obs)
    slope = (n * sxy - sx * sy) / max(1e-9, n * sxx - sx * sx)
    sugg = 1.0 - slope
    print(f"  ① 总体系数: 斜率 {slope:+.3f} → 建议 PLAYER_IMPACT 整体 ×{sugg:.2f}"
          f"（{'当前扣分偏重' if slope > 0.05 else '当前扣分偏轻' if slope < -0.05 else '校准良好, 不动'}）")
    print()

    print("  ② 按状态分桶 (每分扣减的实际回补, ≈0=该状态折算合理; >0=高估了该状态影响):")
    for st in sorted(by_status, key=lambda k: -len(by_status[k])):
        v = by_status[st]
        print(f"     {st:<14} n={len(v):<4} 平均 {sum(v) / len(v):+.3f}"
              f"   当前折算 {STATUS_APPLIED.get(st, 0.5)}")
    print()

    print("  ③ 按档位分桶 (同上, 判断核心/主力/轮换档位是否失准):")
    for tier in ("核心", "主力", "轮换", "边缘", "未收录"):
        if tier in by_tier:
            v = by_tier[tier]
            print(f"     {tier:<6} n={len(v):<4} 平均 {sum(v) / len(v):+.3f}")
    print()

    print("  ④ 按来源分桶 (手工=接管前旧账; EPM=接管后; ≈0=该来源折算准确):")
    for src in sorted(by_src, key=lambda k: -len(by_src[k])):
        v = by_src[src]
        print(f"     {src:<6} n={len(v):<4} 平均 {sum(v) / len(v):+.3f}")
    print()

    print("  ⑤ 按缺席时长分桶 (2026-11-04 增; 判断慢缺/整季缺阵的影响是否被高估):")
    print("     正=模型扣多了(该队实际回补更多); 整季组显著>新伤组 → 长缺伤病影响被高估, 建议长缺×0.7~0.8")
    for b in ("新伤<8天", "中期8~13天", "整季≥14天"):
        if b in by_dur:
            v = by_dur[b]
            print(f"     {b:<10} n={len(v):<4} 平均 {sum(v) / len(v):+.3f}")
    if not by_dur:
        print("     暂无带 out_days 的已结算观测（nba_injury_days.py 每日采集自动累积）")
    print()
    print("  应用方式: 手工把建议系数写回 nba_predict.py 的 PLAYER_IMPACT/STATUS_FACTOR,")
    print("  或等 n≥100 后由 --evolve 自动写入 changes 建议。")


if __name__ == "__main__":
    main()
