# -*- coding: utf-8 -*-
"""Dunks & Threes EPM 球员影响值抓取器 (2026-10-29)
====================================================
数据源: https://dunksandthrees.com/epm (SvelteKit SSR, 数据端点 /epm/__data.json)
免费公开、无需登录。EPM = 追踪数据+机器学习驱动的球员影响值 (每100回合对净胜分的贡献)。

用途: 伤病分档的数据驱动校准 (参数冻结令明确允许的通道)
  impact_suggested = (EPM - 替补水准EPM) × 预计上场时间/48
  替补水准 EPM 取 -2.0 (联盟轮换末端典型值); 负值截断为 0 (伤一个负贡献球员不算削弱)

产物: nba_epm_cache.json
  {asof, fetched_at, source, replacement_epm, n_players,
   players: [{name, team, pos, age, epm, off, def, mpg, delta, impact_suggested}],
   aliases: {别名key: 规范key}}

用法:
  python nba_epm_fetch.py                 # 抓取+保存缓存+打印 Top15
  python nba_epm_fetch.py --who "Wembanyama,Jokic"   # 查指定球员的 EPM 建议值
  python nba_epm_fetch.py --offline --who "..."      # 只用缓存不联网
  python nba_epm_fetch.py --alias "坏名=好名"        # 维护别名映射 (名字对不上时用)

注意: 自 2026-10-29 起引擎已全面接管——nba_predict.py 的伤病引擎自动按
EPM 缓存建议值(主源) → PLAYER_IMPACT 手工档(兜底) → 0.3(默认) 解析 --injury
的球员名:状态, 并在审计明细记录来源 (EPM/手工/默认/直传);
本脚本的角色 = 每日刷新缓存 (--who 可手动查询)。名字对不上时用 --alias 维护映射。
PLAYER_IMPACT 手工分档仅作兜底保留; nba_injury_calibrate.py ④ 节按来源分桶
对比两代口径的实战误差。
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(BASE, "nba_epm_cache.json")   # 随脚本所在目录解析 (2026-11-01 归档 NBA项目/ 时修复: 原为纯相对路径, 从其他 cwd 运行会读写错位)
DATA_URL = "https://dunksandthrees.com/epm/__data.json"
REPLACEMENT_EPM = -2.0
MIN_BYTES = 200000          # 数据完整性闸门 (借鉴 soccer --update 教训)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      "Accept": "application/json"}

# ESPN/媒体常见名 → DnT 规范名 (normalized key 层面); 随日常使用增量补充
SEED_ALIASES = {
    "nikola jokic": "nikola jokic",   # DnT 无重音符, ESPN 亦然, 占位
    "pj tucker": "p j tucker",
    "pj washington": "p j washington",
    "nic claxton": "nicolas claxton",
    "dj augustine": "d j augustine",
}


# ---------------------------------------------------------------- devalue 解码
def deref(arr, i, depth=0):
    """devalue 引用数组 → 原生对象 (SvelteKit __data.json 线格式)"""
    if depth > 12:
        return None
    v = arr[i]
    if isinstance(v, dict):
        keys = list(v.keys())
        if keys and all(k.lstrip("-").isdigit() for k in keys):
            return [deref(arr, v[k], depth + 1) for k in keys]
        return {k: (deref(arr, r, depth + 1) if isinstance(r, int) and r >= 0 else r)
                for k, r in v.items()}
    return v


def name_key(s):
    """名字规范化: 小写/去标点/去后缀/折叠空格"""
    s = (s or "").lower().strip()
    s = s.replace(".", " ").replace(",", " ").replace("'", "").replace("-", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"\s+(jr|ii|iii|iv)$", "", s).strip()


def impact_from_epm(epm, mpg):
    """EPM+MPG → 建议伤停影响分 (正=削弱); 负贡献球员缺阵不算削弱, 截 0"""
    try:
        raw = (float(epm) - REPLACEMENT_EPM) * max(float(mpg), 0.0) / 48.0
    except (TypeError, ValueError):
        return None
    return round(max(raw, 0.0), 1)


# ---------------------------------------------------------------- 抓取
def fetch_data(retries=3):
    """抓 __data.json, 校验字节数, 失败重试 (指数退避); 返回 bytes 或 None"""
    for att in range(retries):
        try:
            req = urllib.request.Request(DATA_URL, headers=UA)
            body = urllib.request.urlopen(req, timeout=90).read()
            if len(body) >= MIN_BYTES:
                return body
            print(f"[epm] 第{att+1}次响应过小({len(body)}B < {MIN_BYTES}B), 重试")
        except Exception as e:
            print(f"[epm] 第{att+1}次抓取失败: {type(e).__name__} {str(e)[:80]}")
        if att < retries - 1:
            time.sleep(3 * (att + 1))
    return None


def parse_players(body):
    """bytes → 球员列表"""
    d = json.loads(body)
    node = None
    for n in d.get("nodes", []):
        if not (isinstance(n, dict) and isinstance(n.get("data"), list) and n["data"]):
            continue
        try:
            if isinstance(deref(n["data"], 0), dict) and "stats" in deref(n["data"], 0):
                node = n
                break
        except Exception:
            continue
    if node is None:
        raise ValueError("__data.json 中未找到数据节点")
    arr = node["data"]
    root = deref(arr, 0)
    stats_idx = root.get("stats")
    if not isinstance(stats_idx, list):
        raise ValueError("根对象缺 stats 字段")
    out = []
    for i in stats_idx:
        r = i if isinstance(i, dict) else deref(arr, i)
        if not isinstance(r, dict) or not r.get("player_name"):
            continue
        name = r["player_name"]
        epm, mpg = r.get("tot"), r.get("p_mp_48")
        out.append({
            "name": name,
            "name_key": name_key(name),
            "team": r.get("team_alias") or "",
            "pos": r.get("position") or "",
            "age": r.get("age"),
            "epm": round(float(epm), 2) if isinstance(epm, (int, float)) else None,
            "off": round(float(r["off"]), 2) if isinstance(r.get("off"), (int, float)) else None,
            "def": round(float(r["def"]), 2) if isinstance(r.get("def"), (int, float)) else None,
            "mpg": round(float(mpg), 1) if isinstance(mpg, (int, float)) else None,
            "delta": round(float(r["tot_change"]), 2) if isinstance(r.get("tot_change"), (int, float)) else None,
            "impact_suggested": impact_from_epm(epm, mpg),
        })
    return root.get("date") or "", out


def build_cache(body):
    asof, players = parse_players(body)
    cache = {
        "asof": asof,
        "fetched_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "dunksandthrees.com/epm",
        "replacement_epm": REPLACEMENT_EPM,
        "note": "impact_suggested=(EPM-(-2.0))*MPG/48, 正=削弱; 供伤病分档数据驱动校准",
        "n_players": len(players),
        "players": players,
        "aliases": {},
    }
    # 合并旧缓存的别名 (抓取成功也不丢人工维护的映射)
    try:
        old = json.load(open(CACHE, encoding="utf-8"))
        cache["aliases"] = old.get("aliases", {})
    except Exception:
        pass
    return cache


def _apply_actual_mpg(cache):
    """用 ESPN box score 真实分钟（nba_player_minutes.json）覆盖 EPM 预计 MPG，重算影响分。

    2026-12-08 新增：伤病折算从"预计分钟"变"真实分钟"——
    缺阵分钟少的老将不再按满勤高估影响。无分钟数据时原样返回。
    """
    if not cache or not isinstance(cache.get("players"), list):
        return cache
    try:
        from nba_player_minutes import actual_mpg as _ampg
    except Exception:
        return cache
    n = 0
    for p in cache["players"]:
        try:
            am = _ampg(p.get("name", ""))
        except Exception:
            am = None
        if am is not None and am > 0:
            p["mpg"] = am
            p["impact_suggested"] = impact_from_epm(p.get("epm"), am)
            p["mpg_src"] = "actual"
            n += 1
    cache["n_actual_mpg"] = n
    return cache


def load_cache(offline=False):
    """读缓存; 过期(非今日)且允许联网时自动刷新"""
    try:
        c = json.load(open(CACHE, encoding="utf-8"))
        if c.get("asof") == datetime.now().strftime("%Y-%m-%d") or offline:
            return _apply_actual_mpg(c)
    except Exception:
        if offline:
            return None
    if offline:
        return None
    body = fetch_data()
    if body is None:
        try:
            return _apply_actual_mpg(json.load(open(CACHE, encoding="utf-8")))
        except Exception:
            return None
    c = build_cache(body)
    json.dump(c, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return _apply_actual_mpg(c)


def find_player(cache, query):
    """按名字查球员: 规范键精确 → 别名 → 唯一包含/前缀"""
    qk = name_key(query)
    if not cache:
        return None
    amap = cache.get("aliases", {})
    qk = amap.get(qk, qk)
    by_key = {p["name_key"]: p for p in cache["players"]}
    if qk in by_key:
        return by_key[qk]
    hits = [p for p in cache["players"] if qk in p["name_key"]
            or p["name_key"].startswith(qk)]
    return hits[0] if len(hits) == 1 else None


# ---------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(description="Dunks&Threes EPM 抓取/查询")
    ap.add_argument("--who", default="", help='逗号分隔球员名, 打印 EPM 建议值')
    ap.add_argument("--offline", action="store_true", help="只用缓存, 不联网")
    ap.add_argument("--alias", default="", help='"错误名=正确名" 写入别名映射')
    ap.add_argument("--top", type=int, default=15, help="打印 Top N (默认15, 0=不打印)")
    a = ap.parse_args()

    sys.stdout.reconfigure(encoding="utf-8", errors="replace") if hasattr(sys.stdout, "reconfigure") else None

    if a.alias:
        c = load_cache(offline=True)
        if c is None:
            print("[epm] 无缓存, 先联网抓一次")
            c = load_cache(offline=False)
        bad, good = [x.strip() for x in a.alias.split("=", 1)]
        c.setdefault("aliases", {})[name_key(bad)] = name_key(good)
        json.dump(c, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"[epm] 别名已写入: {name_key(bad)} → {name_key(good)}")
        return

    c = load_cache(offline=a.offline)
    if c is None:
        print("[epm] 抓取失败且无缓存")
        sys.exit(1)

    # 2026-11-10 修复 (模型体检发现): dunksandthrees 加了反爬 (直连 403), 抓取失败时
    # load_cache 静默回落旧缓存且 main 正常退出 → 自动链 ok 判定 (rc==0) 误报成功,
    # EPM 缓存实际多日未刷新而无注记。修复: fetched_at 非今日 = 未成功刷新, 默认抓取
    # 路径如实退出 1 (自动链据 rc 写入简报注记); 手动 --who/--alias 查询仍可用旧缓存退出 0。
    _fresh = str(c.get("fetched_at") or "").startswith(datetime.now().strftime("%Y-%m-%d"))
    _stale_default = (not a.offline) and (not _fresh)
    if _stale_default:
        print(f"[epm] ⚠️ 源抓取失败(403/网络), 沿用旧缓存: fetched_at {c.get('fetched_at')}, 数据日期 {c.get('asof')}")
        print("[epm] 提示: 可用真实浏览器打开 dunksandthrees.com/epm/__data.json 手动救回缓存")

    if a.who:
        miss = []
        for q in [x.strip() for x in a.who.split(",") if x.strip()]:
            p = find_player(c, q)
            if p:
                fmt = lambda v, f: (format(v, f) if isinstance(v, (int, float)) else "?")
                print(f"- {p['name']} ({p['team']} {p['pos']}): EPM {fmt(p['epm'],'+.1f')} "
                      f"(OFF {fmt(p['off'],'+.1f')}/DEF {fmt(p['def'],'+.1f')}), MPG {fmt(p['mpg'],'.1f')}, "
                      f"建议影响 {p['impact_suggested']} 分 (Δ{fmt(p['delta'],'+.1f')})")
            else:
                miss.append(q)
        if miss:
            print(f"[epm] 未匹配: {', '.join(miss)} —— 可用 --alias 维护别名")
        return

    print(f"[epm] {'缓存已更新' if _fresh else '沿用旧缓存'}: {c['asof']} 数据, {c['n_players']} 名球员, "
          f"替补水准 EPM={REPLACEMENT_EPM}")
    if a.top:
        top = sorted([p for p in c["players"] if p["epm"] is not None],
                      key=lambda p: -p["epm"])[:a.top]
        print(f"Top{a.top} EPM:")
        for p in top:
            print(f"  {p['epm']:+5.1f}  {p['name']:<28} {p['team']} MPG {p['mpg']}"
                  f"  建议 {p['impact_suggested']}")
    if _stale_default:
        sys.exit(1)      # 抓取失败如实报错 → 自动链注记 (见 [auto/epm])


if __name__ == "__main__":
    main()
