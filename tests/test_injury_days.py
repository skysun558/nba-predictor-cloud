# -*- coding: utf-8 -*-
"""NBA 工具链 · 伤病缺席时长采集器桩测试 (nba_injury_days) + 晚间简报空文案修复断言
   纯字典注入, 无网络; 验证快照/回填/幂等/边界 与 verdict_of 修复"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import nba_injury_days as ID
import nba_evening_report as ER

PASS, FAIL = [], []


def chk(name, cond):
    (PASS if cond else FAIL).append(name)


# ================================ 1. 快照 ================================
rows = [("Golden State Warriors", "Jimmy Butler III", "Out", "2026-10-16T16:11Z"),
        ("Golden State Warriors", "Stephen Curry", "Out", "2026-10-31T19:48Z"),
        ("Phoenix Suns", "Mark Williams", "Out", "2026-09-11T16:03Z")]
log, n = ID.take_snapshot({}, rows, snap_date="2026-11-02")
chk("快照-条目数", n == 3 and len(log["2026-11-02"]) == 2)
chk("快照-日期归一化(取前10位)", log["2026-11-02"]["Golden State Warriors"]["Jimmy Butler III"]["inj_date"] == "2026-10-16")
chk("快照-状态留存", log["2026-11-02"]["Phoenix Suns"]["Mark Williams"]["status"] == "Out")

# ================================ 2. 回填 ================================
# 台账: 316 太阳@勇士 (美东 2026-11-02) —— GSW 整季型证据场
ledger = [{"game_date": "2026-11-02", "away": "Phoenix Suns", "home": "Golden State Warriors",
           "inj_audit": {
               "away": [{"player": "Mark Williams", "status": "Out", "pts": 0.6, "src": "EPM"}],
               "home": [{"player": "Stephen Curry", "status": "Out", "pts": 5.6, "src": "EPM"},
                        {"player": "Jimmy Butler III", "status": "Out", "pts": 3.6, "src": "EPM"},
                        {"player": "Coby White", "status": "Out", "pts": 2.3, "src": "EPM"}]}}]

filled, unmatched, touched = ID.backfill(ledger, log)
gs = ledger[0]["inj_audit"]["home"]
aw = ledger[0]["inj_audit"]["away"]
chk("回填-数量与涉及场次", filled == 3 and touched == 1)
chk("回填-Butler整季17天", gs[1].get("out_days") == 17)      # 11-02 - 10-16
chk("回填-Curry新增2天", gs[0].get("out_days") == 2)          # 11-02 - 10-31
chk("回填-MarkWilliams52天", aw[0].get("out_days") == 52)     # 11-02 - 09-11
chk("回填-复出湮灭球员跳过且无字段", "out_days" not in gs[2] and unmatched == 1)

# 幂等: 二次回填零新增、既有值不覆盖
filled2, _, _ = ID.backfill(ledger, log)
chk("回填-幂等(二次零新增)", filled2 == 0 and gs[1]["out_days"] == 17)

# ================================ 3. 快照选择 ================================
log2 = {"2026-11-01": {"Golden State Warriors": {"Draymond Green": {"status": "Out", "inj_date": "2026-10-31"}}},
        "2026-11-02": {"Golden State Warriors": {"Draymond Green": {"status": "Out", "inj_date": "2026-11-01"}}}}
chk("快照选择-取≤比赛日的最新", ID.pick_snapshot_date(log2, "2026-11-02") == "2026-11-02")
chk("快照选择-比赛日早于全部快照用最早", ID.pick_snapshot_date(log2, "2026-10-28") == "2026-11-01")
chk("快照选择-空log返回None", ID.pick_snapshot_date({}, "2026-11-02") is None)

# 数据错位: inj_date 晚于比赛日 → 跳过
log3 = {"2026-11-02": {"Golden State Warriors": {"Klay Thompson": {"status": "Out", "inj_date": "2026-11-05"}}}}
led3 = [{"game_date": "2026-11-02", "away": "A", "home": "Golden State Warriors",
         "inj_audit": {"home": [{"player": "Klay Thompson", "status": "Out", "pts": 1.0}]}}]
f3, u3, _ = ID.backfill(led3, log3)
chk("回填-起始日晚于比赛日跳过", f3 == 0 and u3 == 1)

# 既有 out_days 绝不覆盖
led4 = [{"game_date": "2026-11-02", "away": "A", "home": "Golden State Warriors",
         "inj_audit": {"home": [{"player": "Draymond Green", "status": "Out", "pts": 0.8, "out_days": 99}]}}]
ID.backfill(led4, log2)
chk("回填-既有值不被覆盖", led4[0]["inj_audit"]["home"][0]["out_days"] == 99)

# ================================ 4. 摘要分桶 ================================
buckets, detail, pending = ID.summarize(ledger)
chk("摘要-整季型桶含Butler(52/17)", len(buckets["long"]) == 2)
chk("摘要-新增型桶含Curry(2)", len(buckets["new"]) == 1)
chk("摘要-待回填计数含Coby White", pending == 1)
chk("摘要-最新比赛日明细降序首名", detail[0]["player"] == "Mark Williams")

# ================================ 5. 晚间简报空文案修复 (2026-11-02 bug) ================================
new = {"sig": "neutral", "margin": 1.0, "line_home": -2.5, "stars": "⭐"}
old = {"sig": "neutral", "margin": 1.0, "line": -2.5, "stars": "⭐"}
tag, reasons = ER.verdict_of(old, new, 0.3, 0.2, 0.0, None)     # 314 场实际形态: 0.3+0.2
inj_reason = [r for r in reasons if r.startswith("伤停变化")]
chk("bug修复-合计≥0.5各队<0.5不再空文案", inj_reason and "合计" in inj_reason[0] and inj_reason[0].rstrip().endswith("分）") is False)
chk("bug修复-文案含具体数值", inj_reason and "0.5" in inj_reason[0])

tag2, reasons2 = ER.verdict_of(old, new, -2.3, 0.0, 0.0, None)   # 303 场形态: 主队净-2.3
inj2 = [r for r in reasons2 if r.startswith("伤停变化")]
chk("bug修复-常规路径不受影响", inj2 and "主队伤停净 -2.3" in inj2[0])

# ================================ 汇总 ================================
print(f"\n{'=' * 60}")
print(f"采集器桩测试: {len(PASS)} 通过, {len(FAIL)} 失败 / 共 {len(PASS) + len(FAIL)} 项")
if FAIL:
    print("失败项:")
    for n in FAIL:
        print(f"  ✗ {n}")
    sys.exit(1)
print("全部通过 ✓")
