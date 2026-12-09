# -*- coding: utf-8 -*-
"""generate_html_from_report — 从 analyzed JSON 或台账生成科技风 HTML。

工作流调用：python generate_html_from_report.py --date 2026-12-04
优先读 nba_analyzed_YYYYMMDD.json（含丰富内容），
不存在时从台账 nba_predictions_log.json 兜底构建。
"""
import os, sys, json, argparse
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.chdir(BASE)

from generate_report_html import generate, TEAM_CN


def build_from_ledger(date_et):
    """从台账兜底构建 analyzed 数据。

    台账 game_date 是美东日期，UTC 日期可能差一天（美东 = UTC-5/-4）。
    依次尝试 date_et 和 date_et-1。
    """
    from datetime import timedelta
    led = json.load(open("nba_predictions_log.json", encoding="utf-8"))
    for delta in (0, -1):
        d = (datetime.strptime(date_et, "%Y-%m-%d") + timedelta(days=delta)).strftime("%Y-%m-%d")
        today = [r for r in led if r.get("game_date") == d]
        if today:
            date_et = d  # 用实际匹配到的日期
            break
    else:
        return []
    analyzed = []
    for r in today:
        away_en = r.get("away", "")
        home_en = r.get("home", "")
        analyzed.append({
            "away_cn": TEAM_CN.get(away_en, away_en),
            "home_cn": TEAM_CN.get(home_en, home_en),
            "away_en": away_en, "home_en": home_en,
            "p_home": r.get("p_home", 50) or 50,
            "margin": r.get("margin", 0) or 0,
            "pred_total": r.get("total") or 230,
            "total": r.get("total") or 230,
            "mkt_total": r.get("mkt_total"),
            "stars": r.get("stars", ""),
            "conf_score": 0.5,
            "div": r.get("div"), "sig": r.get("sig", ""),
            "home_score": r.get("home_score"), "away_score": r.get("away_score"),
            "confidence": r.get("confidence"),
            "sd_dynamic": r.get("sd_dynamic"),
            "fused_prob": r.get("fused_prob"),
            "line_home": r.get("line_home"), "dk_open": r.get("dk_open"),
            "dk_cur": r.get("dk_cur"), "time": r.get("time", ""),
            "num": r.get("num", ""),
            "away_rec": r.get("away_rec", ""), "home_rec": r.get("home_rec", ""),
            "h2h": r.get("h2h", ([0, 0], [])),
            "inj_txt": r.get("inj_txt", ""),
            "roster_txt": r.get("roster_txt", ""),
        })
    return analyzed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="美东日期 YYYY-MM-DD")
    args = ap.parse_args()

    date_et = args.date
    date_obj = datetime.strptime(date_et, "%Y-%m-%d")
    analyzed_fn = f"nba_analyzed_{date_et.replace('-', '')}.json"

    if os.path.exists(analyzed_fn):
        analyzed = json.load(open(analyzed_fn, encoding="utf-8"))
        print(f"[html] 从 analyzed JSON 读取: {analyzed_fn}")
    else:
        analyzed = build_from_ledger(date_et)
        print(f"[html] 从台账兜底构建: {len(analyzed)} 场")

    if not analyzed:
        print(f"[html] 无数据，跳过")
        return

    # 补充融合概率
    from nba_odds_fusion import fuse_prob
    for x in analyzed:
        if not x.get("fused_prob"):
            try:
                x["fused_prob"] = fuse_prob(date_et, x.get("home_en", ""), x.get("away_en", ""))
            except Exception:
                pass

    # 三源赔率比对（竞彩 vs DK vs 预测市场 → 竞彩贵贱判定），供 HTML 比对板块
    try:
        from nba_odds_compare import compare_odds
        cmp = compare_odds(date_et)
        print(f"[html] 赔率比对完成: {len(cmp.get('games', []))} 场 → nba_odds_compare.json")
    except Exception as e:
        print(f"[html] 赔率比对失败(不阻塞): {e}")

    html = generate(date_obj, analyzed)
    fn = f"nba_report_{date_et.replace('-', '')}_tech.html"
    with open(fn, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[html] {fn} ({len(html)} bytes)")


if __name__ == "__main__":
    main()
