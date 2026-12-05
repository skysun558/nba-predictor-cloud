# -*- coding: utf-8 -*-
"""nba_transactions — 球员交易/签约/释出数据接入。

数据源：ESPN transactions API（免费公开，无需 key）。
  GET https://site.api.espn.com/apis/site/v2/sports/basketball/nba/transactions

返回近期交易列表，按日期分组。每条含：
  date, type (trade/signing/release/extension),team, players_in, players_out

用途：
  1. 交易后立即更新模型评分（当前模型用历史评分，交易后评分滞后）
  2. 区分"已定价交易"（开季前完成）vs"临场交易"（市场未定价）
  3. 交易影响分 = 入队球员EPM均值 - 出队球员EPM均值 × 出场时间权重
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
TX_FILE = os.path.join(BASE, "nba_transactions.json")
CACHE_DAYS = 7  # 缓存7天


def fetch_transactions(days=7):
    """拉取近 N 天 NBA 交易/签约/释出。

    返回 {date: [tx, ...]}，每条 tx = {type, team, players_in, players_out, desc}。
    失败返回 {}。
    """
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/transactions"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
    except Exception:
        return {}

    out = {}
    for item in data.get("items", []):
        d = item.get("date", "")[:10]
        if not d:
            continue
        tx = {
            "type": item.get("type", ""),
            "team": item.get("team", {}).get("displayName", ""),
            "players_in": [],
            "players_out": [],
            "desc": item.get("description", "")[:200],
        }
        # ESPN transactions 格式：transactions 数组
        for t in item.get("transactions", []):
            if t.get("type") in ("trade", "signing", "release", "extension", "waiver"):
                tx["type"] = t.get("type", tx["type"])
                # 球员列表
                for p in t.get("players", []):
                    name = p.get("shortName") or p.get("firstName", "") + " " + p.get("lastName", "")
                    if t.get("direction") == "in" or "acquired" in t.get("description", "").lower():
                        tx["players_in"].append(name)
                    else:
                        tx["players_out"].append(name)
        if tx["players_in"] or tx["players_out"]:
            out.setdefault(d, []).append(tx)

    return out


def save_transactions(tx_data):
    """缓存交易数据到磁盘。"""
    with open(TX_FILE, "w", encoding="utf-8") as f:
        json.dump({"asof": datetime.now().strftime("%Y-%m-%d"), "transactions": tx_data},
                  f, ensure_ascii=False, indent=1)


def load_transactions():
    """读缓存交易数据，过期返回 {}。"""
    if not os.path.exists(TX_FILE):
        return {}
    try:
        d = json.load(open(TX_FILE, encoding="utf-8"))
        asof = datetime.strptime(d.get("asof", "2000-01-01"), "%Y-%m-%d")
        if (datetime.now() - asof).days > CACHE_DAYS:
            return {}
        return d.get("transactions", {})
    except Exception:
        return {}


def get_recent_transactions(days=7):
    """获取近 N 天交易（优先缓存，缓存过期自动拉取）。"""
    cached = load_transactions()
    if cached:
        return cached
    fresh = fetch_transactions(days)
    if fresh:
        save_transactions(fresh)
    return fresh


def transaction_impact(team, tx_data):
    """计算某队近期交易影响分。

    影响分 = 入队球员 EPM 均值 - 出队球员 EPM 均值
    （EPM 数据从 nba_epm_cache.json 读取，缺失球员记 0）

    返回 {total_impact, n_tx, details}。
    """
    from nba_epm_fetch import load_epm_cache
    epm = load_epm_cache()

    impacts = []
    for date, txs in (tx_data or {}).items():
        for tx in txs:
            if tx["team"].lower() != team.lower():
                continue
            # 入队球员 EPM
            epm_in = []
            for p in tx["players_in"]:
                # EPM 缓存用全名，匹配简化名
                for full, v in epm.items():
                    if p.lower() in full.lower() or full.lower() in p.lower():
                        epm_in.append(v)
                        break
                else:
                    epm_in.append(None)  # EPM 缺失
            epm_out = []
            for p in tx["players_out"]:
                for full, v in epm.items():
                    if p.lower() in full.lower() or full.lower() in p.lower():
                        epm_out.append(v)
                        break
                else:
                    epm_out.append(None)

            # 均值（缺失记 0）
            avg_in = sum(v for v in epm_in if v is not None) / max(1, len([v for v in epm_in if v is not None]))
            avg_out = sum(v for v in epm_out if v is not None) / max(1, len([v for v in epm_out if v is not None]))
            impact = (avg_in or 0) - (avg_out or 0)
            impacts.append({
                "date": date, "type": tx["type"],
                "players_in": tx["players_in"], "players_out": tx["players_out"],
                "impact": round(impact, 2),
                "epm_in": round(avg_in, 2) if epm_in else None,
                "epm_out": round(avg_out, 2) if epm_out else None,
            })

    total = sum(i["impact"] for i in impacts) if impacts else 0
    return {"total_impact": round(total, 2), "n_tx": len(impacts), "details": impacts}


if __name__ == "__main__":
    tx = get_recent_transactions()
    if tx:
        print(f"近7天交易: {sum(len(v) for v in tx.values())} 条")
        for date, txs in sorted(tx.items()):
            for t in txs[:3]:
                print(f"  {date} {t['type']} {t['team']}: 入{'+'.join(t['players_in'][:2])} 出{'+'.join(t['players_out'][:2])}")
    else:
        print("无交易数据（ESPN transactions API 可能 403）")
