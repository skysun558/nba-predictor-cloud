# -*- coding: utf-8 -*-
"""generate_html_from_report — 从 analyzed JSON 生成科技风 HTML。

工作流调用：python generate_html_from_report.py --date 2026-12-04
读取 nba_analyzed_YYYYMMDD.json（含近况/交手/伤停/盘口/定价/融合概率），
生成科技风 HTML 报告。
"""
import os, sys, json, argparse
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.chdir(BASE)

from generate_report_html import generate, TEAM_CN


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="美东日期 YYYY-MM-DD")
    args = ap.parse_args()

    date_et = args.date
    date_obj = datetime.strptime(date_et, "%Y-%m-%d")
    analyzed_fn = f"nba_analyzed_{date_et.replace('-', '')}.json"

    if not os.path.exists(analyzed_fn):
        print(f"[html] analyzed 数据不存在: {analyzed_fn}，跳过")
        return

    analyzed = json.load(open(analyzed_fn, encoding="utf-8"))

    # 补充融合概率（analyzed 里可能没有，回填）
    from nba_odds_fusion import fuse_prob
    for x in analyzed:
        if not x.get("fused_prob"):
            try:
                x["fused_prob"] = fuse_prob(date_et, x.get("home_en", ""), x.get("away_en", ""))
            except Exception:
                pass

    html = generate(date_obj, analyzed)
    fn = f"nba_report_{date_et.replace('-', '')}_tech.html"
    with open(fn, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[html] {fn} ({len(html)} bytes)")


if __name__ == "__main__":
    main()
