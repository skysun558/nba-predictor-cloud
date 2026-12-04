# -*- coding: utf-8 -*-
"""
nba_line_watch.py — 竞彩线重挂监测 + 跨书盘口分歧告警
========================================================
背景: 2026-11-04 竞彩约 15:00 重挂让分线(303/304 方向翻转、多场加深 1 分),
直接改写了当日推荐腿。本工具把"线是不是又变了"自动化, 供 21:00 终版/临场前复核。

两类告警:
  1) 竞彩重挂: 上次快照 vs 本次 500网让分线, |Δ|>=1.0 分 → 提示"线已重挂, 建议重看推荐"
  2) 跨书分歧: 同一场 竞彩让分线方向 ≠ DK 让分线方向 且 两侧 |线|≥1.0
     → "跨书分歧·回避"(两边对谁让分看法相反, 无净优势, 让分盘建议回避)

口径: 竞彩 rangfen 与 DK spread 均为主队视角(负=主队让分, 正=主队受让)。
状态: 首次运行只建基线, 不告警; 之后每次对比上次。审计追加 nba_line_watch_log.json。

用法: python nba_line_watch.py [--reset]     (--reset 清空基线重新初始化)
"""
import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nba_daily_report as R

BASE = R.BASE
STATE = os.path.join(BASE, "nba_line_watch_state.json")
LOG = os.path.join(BASE, "nba_line_watch_log.json")
REHANG_MIN = 1.0     # 让分线变化 ≥1 分 = 重挂
CROSS_MIN = 1.0      # 两侧 |线| ≥1 分才判跨书方向分歧(避免平盘翻转噪声)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = sys.argv
    reset = "--reset" in ap[1:]
    jing = R.fetch_jingcai()
    if not jing:
        print("[linewatch] 竞彩页抓取失败(网络/编码); 跳过本次。")
        return 1

    # 竞彩 → 按北京比赛日分组, 取对应美东日期拉 DK 线
    dk = {}
    for g in jing:
        gd = (g.get("date") or "")[:10]
        try:
            bj = datetime.date.fromisoformat(gd)
        except ValueError:
            continue
        et = bj - datetime.timedelta(days=1)   # 北京比赛日 -1 = 美东比赛日
        k = et.isoformat()
        if k not in dk:
            try:
                dk[k] = R.fetch_espn_odds_full(et, archive=False)
            except Exception:
                dk[k] = {}
    # dk: {et: {(away_en, home_en): {spread,...}}}

    state = {} if reset else R.load_json(STATE, {})
    alerts = []          # (类型, num, 文本)
    rows = []            # 结构化输出

    for g in jing:
        num = g["num"]; hc = g["home_cn"]; ac = g["away_cn"]
        jl = g.get("rangfen")
        gd = (g.get("date") or "")[:10]
        if jl is None:
            continue
        he = R.CN2EN.get(hc); ae = R.CN2EN.get(ac)
        if not he or not ae:
            continue   # 非 NBA 或映射缺失, 跳过
        et = (datetime.date.fromisoformat(gd) - datetime.timedelta(days=1)).isoformat()
        dkv = (dk.get(et) or {}).get((ae, he)) or (dk.get(et) or {}).get((he, ae))
        dk_sp = dkv.get("spread") if dkv else None

        # ---- 1) 竞彩重挂监测 ----
        old = state.get(num)
        rehang = ""
        if old is not None and old.get("line") is not None:
            if abs(jl - old["line"]) >= REHANG_MIN:
                rehang = "🔁竞彩重挂"
                alerts.append((num, f"{num} 竞彩让分 {old['line']:+.1f} → {jl:+.1f} (Δ{jl - old['line']:+.1f}), 推荐需重看"))
        state[num] = {"num": num, "date": gd, "line": jl,
                      "ts": datetime.datetime.now().isoformat(timespec="seconds")}

        # ---- 2) 跨书分歧 ----
        cross = ""
        if dk_sp is not None and abs(jl) >= CROSS_MIN and abs(dk_sp) >= CROSS_MIN:
            if (jl > 0) != (dk_sp > 0):
                cross = "⚠跨书方向分歧"
                alerts.append((num, f"{num} {ac}@{hc} 竞彩主队线 {jl:+.1f} vs DK {dk_sp:+.1f} —— 让分方向相反, 建议回避"))
            elif abs(jl - dk_sp) >= 2.0:
                cross = "差距偏大"
                alerts.append((num, f"{num} {ac}@{hc} 竞彩 {jl:+.1f} vs DK {dk_sp:+.1f} 差{abs(jl - dk_sp):.1f}分"))

        rows.append({"num": num, "home": hc, "away": ac, "jc_line": jl, "dk_line": dk_sp,
                     "flag": rehang or cross or ""})

    R.save_json(STATE, state)
    # 审计日志 (追加, 供事后验证监控有效)
    log = R.load_json(LOG, [])
    log.append({"ts": datetime.datetime.now().isoformat(timespec="seconds"),
                "alerts": [a[1] for a in alerts], "rows": rows})
    R.save_json(LOG, log[-500:])

    # ---- 输出 ----
    print("=" * 66)
    print(f"  NBA 线位监控 · 竞彩重挂 + 跨书分歧 · {datetime.datetime.now():%Y-%m-%d %H:%M}")
    print(f"  口径: 主队视角(负=主队让分) | 重挂Δ≥{REHANG_MIN} | 跨书分歧两侧|Δ|≥{CROSS_MIN}")
    print("=" * 66)
    print("\n■ 今日竞彩线 vs DK 线:")
    for r in rows:
        flag = r["flag"] or ("—" if r["flag"] is None else "")
        print(f"  {r['num']} {r['away']} @ {r['home']:<8} 竞彩 {r['jc_line']:+.1f} | DK {str(r['dk_line']):>5} | {flag}")
    print("\n■ 告警:")
    if alerts:
        for _, t in alerts:
            print(f"  🔔 {t}")
    else:
        print("  （无重挂/跨书分歧；基线已更新，下次对比）" if not reset else "  （已重置基线）")
    if not alerts and state:
        print("\n  提示: 竞彩线不动 = 推荐稳定；如需重看推荐仍可运行 NBA价值门禁.bat 复核 EV。")
    print("\n  预测仅供研究参考，不构成投注建议。")
    return 0


if __name__ == "__main__":
    sys.exit(main())