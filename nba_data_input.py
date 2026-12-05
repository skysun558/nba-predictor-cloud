# -*- coding: utf-8 -*-
"""nba_data_input — 手动数据输入接口（交易/球员状态/轮休）。

API 受限时（ESPN 403 / balldontlie 付费层），提供手动输入接口：
  1. 球员交易/签约/释出
  2. 球员近 N 场状态（手动录入）
  3. 轮休公告
  4. 临场伤病（区分开季前已挂 Out vs 临场新伤）

数据存 nba_manual_data.json，模型预测时自动读取。
"""
from __future__ import annotations

import json
import os
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
MANUAL_FILE = os.path.join(BASE, "nba_manual_data.json")


def load_manual():
    if not os.path.exists(MANUAL_FILE):
        return {"transactions": [], "player_status": {}, "load_management": [], "injuries_new": []}
    try:
        return json.load(open(MANUAL_FILE, encoding="utf-8"))
    except Exception:
        return {"transactions": [], "player_status": {}, "load_management": [], "injuries_new": []}


def save_manual(data):
    with open(MANUAL_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def add_transaction(date, team, tx_type, players_in, players_out, desc=""):
    """添加一条交易记录。

    date: YYYY-MM-DD
    team: 队名（英文全名或中文简称均可）
    tx_type: trade/signing/release/extension/waiver
    players_in: ["球员名", ...]
    players_out: ["球员名", ...]
    desc: 描述
    """
    data = load_manual()
    data["transactions"].append({
        "date": date, "team": team, "type": tx_type,
        "players_in": players_in, "players_out": players_out,
        "desc": desc, "added": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    save_manual(data)
    print(f"[manual] 交易已记录: {date} {team} {tx_type} 入{'+'.join(players_in[:2])} 出{'+'.join(players_out[:2])}")


def add_player_status(team, player, recent_pts, trend="flat", note=""):
    """手动录入球员近 N 场状态。

    team: 队名
    player: 球员名
    recent_pts: 近5场场均得分
    trend: up/down/flat
    note: 备注（如"刚交易来，状态未知"）
    """
    data = load_manual()
    key = f"{team}|{player}"
    data["player_status"][key] = {
        "team": team, "player": player,
        "recent_pts": recent_pts, "trend": trend,
        "note": note, "updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    save_manual(data)
    print(f"[manual] 球员状态已记录: {team} {player} 场均{recent_pts}分 {trend}")


def add_load_management(date, team, players, reason=""):
    """记录轮休公告。

    date: YYYY-MM-DD
    team: 队名
    players: ["球员名", ...]
    reason: 轮休原因
    """
    data = load_manual()
    data["load_management"].append({
        "date": date, "team": team, "players": players,
        "reason": reason, "added": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    save_manual(data)
    print(f"[manual] 轮休已记录: {date} {team} {', '.join(players)}")


def add_new_injury(date, team, player, status, note=""):
    """记录临场新伤（区别于开季前已挂 Out）。

    status: Out/Doubtful/Questionable
    note: 伤病描述
    """
    data = load_manual()
    data["injuries_new"].append({
        "date": date, "team": team, "player": player,
        "status": status, "note": note,
        "added": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    save_manual(data)
    print(f"[manual] 临场新伤已记录: {date} {team} {player} [{status}]")


def get_team_transactions(team):
    """获取某队近期交易记录。"""
    data = load_manual()
    return [t for t in data["transactions"] if team.lower() in t["team"].lower()]


def get_team_player_status(team):
    """获取某队球员状态记录。"""
    data = load_manual()
    return {k: v for k, v in data["player_status"].items() if team.lower() in v["team"].lower()}


def get_team_load_management(team):
    """获取某队轮休记录。"""
    data = load_manual()
    return [l for l in data["load_management"] if team.lower() in l["team"].lower()]


def get_team_new_injuries(team):
    """获取某队临场新伤记录。"""
    data = load_manual()
    return [i for i in data["injuries_new"] if team.lower() in i["team"].lower()]


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")

    # 交易
    tx = sub.add_parser("tx")
    tx.add_argument("--date", required=True)
    tx.add_argument("--team", required=True)
    tx.add_argument("--type", required=True)
    tx.add_argument("--in", dest="players_in", nargs="+")
    tx.add_argument("--out", dest="players_out", nargs="+")
    tx.add_argument("--desc", default="")

    # 球员状态
    ps = sub.add_parser("ps")
    ps.add_argument("--team", required=True)
    ps.add_argument("--player", required=True)
    ps.add_argument("--pts", type=float, required=True)
    ps.add_argument("--trend", default="flat")
    ps.add_argument("--note", default="")

    # 轮休
    lm = sub.add_parser("lm")
    lm.add_argument("--date", required=True)
    lm.add_argument("--team", required=True)
    lm.add_argument("--players", nargs="+", required=True)
    lm.add_argument("--reason", default="")

    # 新伤
    ni = sub.add_parser("ni")
    ni.add_argument("--date", required=True)
    ni.add_argument("--team", required=True)
    ni.add_argument("--player", required=True)
    ni.add_argument("--status", required=True)
    ni.add_argument("--note", default="")

    args = ap.parse_args()
    if args.cmd == "tx":
        add_transaction(args.date, args.team, args.type, args.players_in or [], args.players_out or [], args.desc)
    elif args.cmd == "ps":
        add_player_status(args.team, args.player, args.pts, args.trend, args.note)
    elif args.cmd == "lm":
        add_load_management(args.date, args.team, args.players, args.reason)
    elif args.cmd == "ni":
        add_new_injury(args.date, args.team, args.player, args.status, args.note)
