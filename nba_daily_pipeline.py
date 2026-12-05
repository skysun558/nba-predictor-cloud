# -*- coding: utf-8 -*-
"""nba_daily_pipeline — 一键全流程：预测→进化→校准→分池→HTML→邮件。

用法：
  python nba_daily_pipeline.py              # 今日全流程
  python nba_daily_pipeline.py --date 2026-12-05  # 指定日期
  python nba_daily_pipeline.py --no-email  # 不发邮件（调试）
"""
import os, sys, json, subprocess
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:
    ET = timezone(timedelta(hours=-5))

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.chdir(BASE)

def run(cmd, label):
    print(f"\n{'='*50}\n[{label}]\n{'='*50}")
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    print(r.stdout[-2000:] if r.stdout else "")
    if r.returncode != 0:
        print(f"[WARN] {label} 返回码 {r.returncode}")
        if r.stderr:
            print(r.stderr[-500:])
    return r.returncode == 0

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="美东日期 YYYY-MM-DD")
    ap.add_argument("--no-email", action="store_true")
    args = ap.parse_args()

    date_et = args.date or datetime.now(ET).strftime("%Y-%m-%d")
    print(f"NBA 每日全流程 · 美东 {date_et}")

    # 1. 预测 + 入账 + 简报
    run([sys.executable, "nba_daily_report.py", "--predict", "--date", date_et], "1. 预测+入账+简报")

    # 2. 对账 + 进化
    run([sys.executable, "nba_daily_report.py", "--score"], "2. 对账+进化")

    # 3. 校准（训练闭环）
    run([sys.executable, "nba_calibrate.py"], "3. 校准（训练闭环）")

    # 4. 分池台账
    run([sys.executable, "nba_pool_ledger.py", "add", "--date", date_et], "4. 分池建腿")
    run([sys.executable, "nba_pool_ledger.py", "settle"], "5. 分池结算")

    # 6. 生成科技风 HTML 报告
    from generate_report_html import generate
    from nba_daily_report import load_json, LEDGER
    led = load_json(LEDGER, [])
    today = [r for r in led if r.get("game_date") == date_et]
    TEAM_CN = {
        "Atlanta Hawks": "亚特兰大老鹰", "Boston Celtics": "波士顿凯尔特人",
        "Brooklyn Nets": "布鲁克林篮网", "Charlotte Hornets": "夏洛特黄蜂",
        "Chicago Bulls": "芝加哥公牛", "Cleveland Cavaliers": "克利夫兰骑士",
        "Dallas Mavericks": "达拉斯独行侠", "Denver Nuggets": "丹佛掘金",
        "Detroit Pistons": "底特律活塞", "Golden State Warriors": "金州勇士",
        "Houston Rockets": "休斯顿火箭", "Indiana Pacers": "印第安纳步行者",
        "Los Angeles Clippers": "洛杉矶快船", "Los Angeles Lakers": "洛杉矶湖人",
        "Memphis Grizzlies": "孟菲斯灰熊", "Miami Heat": "迈阿密热火",
        "Milwaukee Bucks": "密尔沃基雄鹿", "Minnesota Timberwolves": "明尼苏达森林狼",
        "New Orleans Pelicans": "新奥尔良鹈鹕", "New York Knicks": "纽约尼克斯",
        "Oklahoma City Thunder": "俄克拉荷马雷霆", "Orlando Magic": "奥兰多魔术",
        "Philadelphia 76ers": "费城76人", "Phoenix Suns": "菲尼克斯太阳",
        "Portland Trail Blazers": "波特兰开拓者", "Sacramento Kings": "萨克拉门托国王",
        "San Antonio Spurs": "圣安东尼奥马刺", "Toronto Raptors": "多伦多猛龙",
        "Utah Jazz": "犹他爵士", "Washington Wizards": "华盛顿奇才",
    }
    analyzed = []
    for r in today:
        analyzed.append({
            "away_cn": TEAM_CN.get(r.get("away",""), r.get("away","")),
            "home_cn": TEAM_CN.get(r.get("home",""), r.get("home","")),
            "away_en": r.get("away",""), "home_en": r.get("home",""),
            "p_home": r.get("p_home",50), "margin": r.get("margin",0),
            "pred_total": r.get("total"), "total": r.get("total"),
            "stars": "", "conf_score": 0.5, "div": None, "sig": "",
            "home_score": r.get("home_score"), "away_score": r.get("away_score"),
            "confidence": r.get("confidence"), "sd_dynamic": r.get("sd_dynamic"),
            "fused_prob": r.get("fused_prob"),
            "line_home": None, "dk_open": None, "dk_cur": None,
            "time": "", "num": "",
            "away_rec": "", "home_rec": "", "h2h": ([0,0],[]),
            "inj_txt": "",
        })
    date_obj = datetime.strptime(date_et, "%Y-%m-%d")
    html = generate(date_obj, analyzed)
    html_fn = f"nba_report_{date_et.replace('-','')}_tech.html"
    with open(html_fn, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[6] HTML 报告已生成 → {html_fn}")

    # 7. 发邮件
    if not args.no_email:
        md_fn = f"nba_report_{date_et.replace('-','')}.md"
        if os.path.exists(md_fn):
            env = os.environ.copy()
            run([sys.executable, "send_email.py",
                 "--subject", f"NBA 每日简报 {date_et}",
                 "--body-file", md_fn,
                 "--attach", html_fn], "7. 发送邮件")

    print(f"\n{'='*50}\n全流程完成 · {date_et}\n{'='*50}")

if __name__ == "__main__":
    main()
