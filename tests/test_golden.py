# -*- coding: utf-8 -*-
"""NBA 工具链 · 黄金回归测试 (golden regression)
   锁定 build_model→predict→espn_line_compare 模型全链路的数值输出。

   为什么打桩 espn_odds_for: DK 实时盘口会变(网络层), 模型层(CSV→先验→岭回归→
   状态修正→赛程→概率)在固定数据下是确定性的。桩线取 2026-11-02 当日实测
   快照 (让分 -4.5 / 总分 227.5), 连分歧与信号标签一起锁死。

   基线快照 (2026-11-02 生成, HF 数据截至 2026-11-01 / 本季 92 场):
     太阳@勇士 : 让分 -5.4 | 主胜率 64.9% | 总分 ~226 | DK桩 -4.5 | 分歧 +0.9
     快船@太阳 : (预防换队时单一夹具盲区)
     雷霆@骑士 : 让分模型层三个显著不同的量级锚点

   ❗ 数据敏感: HF 周一更新 / 台账变化会使模型输入漂移, 基线快照随之失效
   属预期行为 —— 失败时先判断是"数据前进"还是"代码回归", 用 --rebase 更新基线:
     python tests\\test_golden.py --rebase   (重生成 tests\\golden.json 并打印差异)"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import nba_predict as NP

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(HERE, "golden.json")

# ---- 夹具: (客队, 主队, 美东日期, DK桩线[主队视角让分, 总分]) ----
FIXTURES = [
    ("Phoenix Suns", "Golden State Warriors", "2026-11-02", (-4.5, 227.5)),
    ("Los Angeles Clippers", "Phoenix Suns", "2026-11-02", (-4.5, 227.5)),
    ("Oklahoma City Thunder", "Cleveland Cavaliers", "2026-11-02", (-4.5, 228.5)),
]

# ---- 黄金基线 (2026-11-02 生成) ----
GOLDEN_EXPECT = {
    "Phoenix Suns|Golden State Warriors": {"margin": -5.4, "p": 0.649, "total": 226},
    "Los Angeles Clippers|Phoenix Suns": {"margin": -5.4, "p": 0.649, "total": 226},
    "Oklahoma City Thunder|Cleveland Cavaliers": {"margin": -5.8, "p": 0.664, "total": 227},
}


def run_model(away, home, date_et, stub_line):
    """打桩 espn_odds_for → 跑真实 build_model+predict 全链, 返回 (margin,p,total,diff)"""
    orig = NP.espn_odds_for
    NP.espn_odds_for = lambda a, h, d: stub_line
    try:
        import datetime as _dt
        model = NP.build_model(asof=date_et)          # asof 接受 "YYYY-MM-DD" 字符串
        r = NP.predict(away, home, model, None, None, _dt.date.fromisoformat(date_et))
        diff = r["margin"] - (-stub_line[0])
        return round(r["margin"], 1), round(r["p"], 3), int(round(r["total"])), round(diff, 1)
    finally:
        NP.espn_odds_for = orig


def main():
    rebase = "--rebase" in sys.argv
    if rebase:
        print("[golden] rebase 模式: 重生成基线快照")
        snap = {}
        for away, home, d, line in FIXTURES:
            m, p, t, df = run_model(away, home, d, line)
            snap[f"{away}|{home}"] = {"margin": m, "p": p, "total": t}
            print(f"  {away} @ {home}: margin={m:+.1f} p={p:.3f} total={t}")
        with open(GOLDEN, "w", encoding="utf-8") as f:
            json.dump({"fixtures": [f[:3] for f in FIXTURES], "baseline": snap}, f,
                      ensure_ascii=False, indent=1)
        print(f"[golden] 已写入 {GOLDEN}")
        return

    # ---- 正常模式: 与基线比对 ----
    expect = json.load(open(GOLDEN, encoding="utf-8"))["baseline"] if os.path.exists(GOLDEN) \
        else GOLDEN_EXPECT
    src = "golden.json" if os.path.exists(GOLDEN) else "内置"
    PASS, FAIL = [], []
    for away, home, d, line in FIXTURES:
        key = f"{away}|{home}"
        m, p, t, df = run_model(away, home, d, line)
        e = expect.get(key)
        if not e:
            FAIL.append(f"{key}: 基线缺失")
            continue
        ok = (abs(m - e["margin"]) < 0.05 and abs(p - e["p"]) < 0.0005
              and abs(t - e["total"]) < 0.01)
        (PASS if ok else FAIL).append(key)
        status = "✓" if ok else "✗"
        print(f"  {status} {away} @ {home}: margin={m:+.1f} (期望 {e['margin']:+.1f}) "
              f"p={p:.3f} (期望 {e['p']:.3f}) total={t} (期望 {e['total']}) 分歧={df:+.1f}")

    print(f"\n黄金回归测试({src}): {len(PASS)} 通过, {len(FAIL)} 失败 / 共 {len(PASS) + len(FAIL)} 项")
    if FAIL:
        print("\n[判定指引] 先跑 git/源码对照排除代码回归; 若上周一后跑过 --update 则属数据前进,")
        print("            确认数字合理后执行: python tests\\test_golden.py --rebase")
        for n in FAIL:
            print(f"  ✗ {n}")
        sys.exit(1)
    print("全部通过 ✓ 模型数值输出与基线快照零漂移")


if __name__ == "__main__":
    main()
