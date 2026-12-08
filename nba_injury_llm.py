# -*- coding: utf-8 -*-
"""nba_injury_llm.py — 免费模型接入层: 伤病新闻 → --injury 参数串 (2026-11-05)

用途: 把非结构化伤病新闻/网页文本交给免费 LLM, 提取成 nba_predict.py --injury
可直接消化的球员级格式 `中文队名=球员:状态,...`, 并附 EPM 影响值参考。纯标准库, 可跨机迁移。

用法:
  python nba_injury_llm.py --clip                       # 读剪贴板文本 → 提取 → 结果回写剪贴板
  python nba_injury_llm.py --text "新闻文本..."          # 直接传文本
  python nba_injury_llm.py --file news.txt              # 从文件读
  python nba_injury_llm.py --stdin                      # 交互粘贴, 空行输入 END 结束
  可选: --date 2026-11-06 (目标比赛日, 提升时效判断精度)
        --provider zhipu (智谱免费大模型 GLM-4.7-Flash, 默认 siliconflow 硅基流动)
        --model deepseek-ai/DeepSeek-R1-0528-Qwen3-8B (深度模式, 慢)
        --copy (结果回写剪贴板)  --save 文件名 (结果存档)

模型政策: 硅基流动 9B 及以下小模型永久免费(限并发); 智谱 GLM-4-Flash/4.5-Flash/4.7-Flash
永久免费大模型(128K~200K 上下文, 已实测三关: 对话/工具调用/104k 大包)。
凭据: 同目录 siliconflow_config.json / zhipu_config.json {"api_key": ...} — 勿外传。
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(BASE, "siliconflow_config.json")
API_URL = "https://api.siliconflow.cn/v1/chat/completions"
# 多提供商 (2026-11-05): 都走 OpenAI 兼容 /chat/completions; 配置文件里带 base_url 则优先
PROVIDERS = {
    "siliconflow": ("siliconflow_config.json", API_URL),
    "zhipu": ("zhipu_config.json", "https://open.bigmodel.cn/api/paas/v4/chat/completions"),
}

sys.path.insert(0, BASE)
import nba_epm_fetch  # noqa: E402  复用 EPM 缓存/名字规范化/影响折算

DEFAULT_MODEL = "THUDM/GLM-4-9B-0414"
MODEL_TOKENS = {  # reasoning 模型思考链长, 需要更大预算
    "deepseek-ai/DeepSeek-R1-0528-Qwen3-8B": 6000,
}
DEFAULT_TOKENS = 2000

VALID_STATUS = ("Out", "Doubtful", "Questionable", "Probable")
# status ∈ Out/Doubtful/Questionable/Probable; Probable(预计出战)不入 --injury, 仅观察区展示


def load_config(provider="siliconflow"):
    if provider not in PROVIDERS:
        raise SystemExit("[配置] 未知提供商: %s (可选: %s)" % (provider, "/".join(PROVIDERS)))
    fn, default_url = PROVIDERS[provider]
    path = os.path.join(BASE, fn)
    if not os.path.exists(path):
        raise SystemExit("[配置] 未找到 %s — 需含 {\"api_key\": \"...\"}" % path)
    try:
        cfg = json.load(open(path, encoding="utf-8"))
    except Exception as e:
        raise SystemExit("[配置] 读取失败: %s" % e)
    if not cfg.get("api_key"):
        raise SystemExit("[配置] %s 缺 api_key" % fn)
    cfg["_url"] = (cfg["base_url"].rstrip("/") + "/chat/completions") if cfg.get("base_url") else default_url
    return cfg


def chat(api_key, model, system, user, timeout=None, base_url=None, extra_body=None):
    """调用 OpenAI 兼容 chat/completions, 3 次重试退避; 返回 (content, usage) 或抛 SystemExit"""
    url = base_url or API_URL
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "max_tokens": MODEL_TOKENS.get(model, DEFAULT_TOKENS),
        "stream": False,
    }
    if extra_body:
        payload.update(extra_body)
    body = json.dumps(payload).encode("utf-8")
    timeout = timeout or (300 if model in MODEL_TOKENS else 120)
    last = ""
    for att in range(3):
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Authorization": "Bearer " + api_key,
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"] or ""
            return content, data.get("usage", {})
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            last = "HTTP %s %s" % (e.code, detail)
            if e.code in (401, 403):
                raise SystemExit("[API] 鉴权失败(%s): key 无效或被停用" % e.code)
            if e.code == 429:
                last = "HTTP 429 触发免费档并发/限流, 稍后重试"
        except Exception as e:  # noqa: BLE001  网络类一律重试
            last = "%s: %s" % (type(e).__name__, str(e)[:150])
        if att < 2:
            # 智谱免费档高峰限流 429 需长退避 (25~30s 实测可过), 其他错误短退避
            wait = (30 if "429" in last or "限流" in last else 3) * (att + 1)
            print("[API] 第%d次失败(%s), %ds 后重试..." % (att + 1, last[:120], wait))
            time.sleep(wait)
    raise SystemExit("[API] 三次重试均失败: %s" % last[:200])


def parse_llm_json(content):
    """容错解析模型输出的 JSON 数组: 剥围栏、截取首尾方括号"""
    s = content.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    a, b = s.find("["), s.rfind("]")
    if a == -1 or b == -1 or b <= a:
        raise ValueError("输出中未找到 JSON 数组")
    return json.loads(s[a:b + 1])


def normalize_items(items):
    """字段规范化 + 状态归一; 返回 (有效条目, 剔除条目)"""
    ok, dropped = [], []
    smap = {"out": "Out", "doubtful": "Doubtful", "questionable": "Questionable",
            "probable": "Probable", "gtd": "Questionable", "day-to-day": "Questionable",
            "day to day": "Questionable"}
    for it in items:
        if not isinstance(it, dict):
            continue
        team = (it.get("team") or "").strip()
        player = (it.get("player") or "").strip()
        raw_status = (it.get("status") or "").strip()
        note = (it.get("note") or "").strip()
        affects = it.get("affects", True)
        if not team or not player:
            continue
        st = smap.get(raw_status.lower(), None)
        if st is None:
            # 模型输出映射表外状态 → 按关键词兜底, 再不行剔除
            low = raw_status.lower()
            if "doubt" in low:
                st = "Doubtful"
            elif "quest" in low or "gtd" in low or "50" in low:
                st = "Questionable"
            elif "prob" in low or "play" in low or "available" in low:
                st = "Probable"
            else:
                dropped.append((team, player, raw_status, note, "无法映射状态"))
                continue
        if not affects:
            dropped.append((team, player, raw_status, note, "已复出/不影响目标比赛日"))
            continue
        ok.append({"team": team, "player": player, "status": st, "note": note})
    return ok, dropped


def build_injury_arg(items):
    """条目 → `中文队名=球员:状态` 串 (同队合并, 组间逗号, 组内分号)"""
    groups = {}
    for it in items:
        groups.setdefault(it["team"], []).append(it)
    parts = []
    for team in sorted(groups):
        pl = ["%s:%s" % (p["player"], p["status"]) for p in groups[team]]
        parts.append("%s=%s" % (team, ";".join(pl)))
    return ",".join(parts)


def epm_reference(items):
    """EPM 交叉参考: [(player, status, matched_name, impact, miss)]"""
    cache = None
    try:
        cache = nba_epm_fetch.load_cache()  # 当日缓存直接用, 过期才联网
    except Exception as e:  # noqa: BLE001
        print("[EPM] 缓存加载失败(不影响主流程): %s" % e)
    rows, miss = [], []
    for it in items:
        p = nba_epm_fetch.find_player(cache, it["player"]) if cache else None
        if p:
            rows.append((it["player"], it["status"], p["name"], p.get("impact_suggested"), p.get("epm")))
        else:
            miss.append((it["player"], it["status"]))
    return rows, miss


PROMPT_SYSTEM = (
    "你是严谨的 NBA 伤病信息提取器。只输出一个 JSON 数组, 不要任何解释、前后缀或 markdown 代码块围栏。"
)

PROMPT_RULES = """从下面的伤病新闻文本中提取所有 NBA 球员伤病信息, 输出 JSON 数组, 每个元素:
{"team": "中文队名", "player": "球员官方英文全名", "status": "Out|Doubtful|Questionable|Probable", "note": "原文依据一句话", "affects": true或false}

字段规则:
- team: NBA 球队中文简称, 如 湖人、凯尔特人、太阳、勇士 (球员现属球队, 不是新闻提到的对手队)
- player: 必须用官方英文全名, 昵称/俗称要展开 (如 "字母哥"→"Giannis Antetokounmpo", "Wemby"→"Victor Wembanyama", "PJ华盛顿"→"PJ Washington"); 用球员最广为人知的英文名(如 "Gui Santos" 不用冷门全名), 名字里的 Jr/III 后缀可省略
- status 映射: 缺阵/伤停/赛季报销/无限期缺阵/手术→Out; 大概率不会出战/预计缺席/出战概率低(25%)→Doubtful; 出战成疑/五五开/GTD/每日观察/day-to-day(50%)→Questionable; 预计出战/大概率出战(75%)→Probable
- affects: 该伤病是否仍影响目标比赛日。已复出、已解除、纯属历史回顾、或明显晚于目标比赛日才复出的 → false; 不确定时 → true
- 没有伤病信息就输出 []"""

CROSS_CHECK_RULE = """交叉校验提示(优先级高于原文): 若下文"已确认伤停名单"与新闻文本冲突, 以名单为准(名单中已列出且状态一致的可省略, 名单中没有的新闻条目才需要你判断)。"""


def build_prompt(text, date=None, cross=""):
    u = PROMPT_RULES + "\n"
    if date:
        u += "目标比赛日: %s (美东比赛日)。只提取届时仍伤停/存疑的球员。\n" % date
    if cross:
        u += CROSS_CHECK_RULE + "\n已确认伤停名单:\n" + cross + "\n"
    u += "\n新闻文本:\n" + text.strip()
    return u


def read_clipboard():
    """Windows 剪贴板读取 (ctypes, 纯标准库)"""
    import ctypes
    CF_UNICODETEXT = 13
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    # 64 位进程句柄是指针宽: 不声明 restype 会被截断成 32 位导致 GlobalLock 失败
    u32.OpenClipboard.argtypes = [ctypes.c_void_p]
    u32.GetClipboardData.restype = ctypes.c_void_p
    u32.GetClipboardData.argtypes = [ctypes.c_uint]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not u32.OpenClipboard(None):
        return ""
    try:
        h = u32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        p = k32.GlobalLock(h)
        if not p:
            return ""
        try:
            return ctypes.c_wchar_p(p).value or ""
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def write_clipboard(text):
    """Windows 剪贴板写入 (ctypes, 纯标准库); 成功 True"""
    import ctypes
    CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x0002
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    u32.OpenClipboard.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.restype = ctypes.c_void_p
    u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    data = text.encode("utf-16-le") + b"\x00\x00"
    if not u32.OpenClipboard(None):
        return False
    try:
        u32.EmptyClipboard()
        h = k32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return False
        p = k32.GlobalLock(h)
        if not p:
            return False
        ctypes.memmove(p, data, len(data))
        k32.GlobalUnlock(h)
        u32.SetClipboardData(CF_UNICODETEXT, h)  # 所有权移交系统, 不再释放
        return True
    finally:
        u32.CloseClipboard()


def render(items, dropped, rows, miss, arg, model, usage, date=None):
    out = []
    out.append("=" * 62)
    out.append("免费LLM伤病解析  模型: %s  (tokens: %s)" % (model, usage.get("total_tokens", "?")))
    if date:
        out.append("目标比赛日: %s" % date)
    out.append("=" * 62)
    if not items:
        out.append("未提取到仍影响目标比赛日的伤停 — 若新闻确有伤停信息, 检查时效或换 --model 深度模式重试")
    for it in items:
        out.append("• %-6s %-28s [%s]  %s" % (it["team"], it["player"], it["status"], it["note"]))
    if rows:
        out.append("-" * 62)
        out.append("EPM 影响参考 (正=削弱该队, 已由引擎按此口径自动取值):")
        for q, st, nm, imp, epm in rows:
            out.append("  %-26s %-12s → %-26s 建议 %s 分 (EPM %s)" % (q, st, nm, imp, epm))
    if miss:
        out.append("  [未匹配EPM] " + ", ".join("%s[%s]" % (q, st) for q, st in miss)
                   + "  — 影响值走手工档/默认, 可用 nba_epm_fetch.py --alias 维护")
    if dropped:
        out.append("-" * 62)
        out.append("已剔除 (不影响目标比赛日或无法映射):")
        for team, player, st, note, why in dropped:
            out.append("  ✗ %-6s %-24s [%s] %s — %s" % (team, player, st, note, why))
    if arg:
        out.append("-" * 62)
        out.append("--injury 参数串 (可直接复制):")
        out.append(arg)
        cmd = 'python nba_daily_report.py --predict --date %s --injury "%s"' % (date or "美东比赛日", arg)
        out.append("")
        out.append("完整命令示例 (日期请按美东比赛日替换):")
        out.append(cmd)
        out.append("快速单场: python nba_predict.py --date %s \"客 @ 主\" --injury \"%s\"" % (date or "...", arg))
    out.append("")
    out.append("⚠️ 提取结果请在下注前与 ESPN 官方伤病页 (espn.com/nba/injuries) 人工复核;")
    out.append("   Probable(预计出战)不入参数串; 预测仅供研究参考, 不构成投注建议")
    return "\n".join(out)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="硅基流动免费模型: 伤病新闻 → --injury 参数串")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--text", help="直接传新闻文本")
    src.add_argument("--file", help="从文件读文本")
    src.add_argument("--clip", action="store_true", help="读 Windows 剪贴板文本")
    src.add_argument("--stdin", action="store_true", help="交互粘贴, 单独一行 END 结束")
    ap.add_argument("--date", default="", help="目标比赛日 (美东, 如 2026-11-06)")
    ap.add_argument("--provider", default="siliconflow", help="LLM 提供商: siliconflow(默认) 或 zhipu(智谱免费大模型)")
    ap.add_argument("--model", default="", help="覆盖配置中的模型")
    ap.add_argument("--copy", action="store_true", help="结果回写剪贴板")
    ap.add_argument("--save", default="", help="结果另存文件")
    ap.add_argument("--cross", default="", help="已确认伤停名单文本, 供模型交叉校验(ESPN 端点输出可直接粘贴)")
    a = ap.parse_args()

    if a.text:
        text = a.text
    elif a.file:
        text = open(a.file, encoding="utf-8", errors="replace").read()
    elif a.clip:
        text = read_clipboard()
        if not text.strip():
            raise SystemExit("[剪贴板] 剪贴板无文本 — 先复制伤病新闻再运行")
    else:
        print("粘贴伤病新闻文本, 结束时单独一行输入 END 后回车:")
        lines = []
        for line in sys.stdin:
            if line.strip() == "END":
                break
            lines.append(line.rstrip("\n"))
        text = "\n".join(lines)
    if not text.strip():
        raise SystemExit("[输入] 文本为空")

    cfg = load_config(a.provider)
    model = a.model or cfg.get("model") or DEFAULT_MODEL
    print("[LLM] 调用 %s (%s) 提取中..." % (model, a.provider))
    # 智谱 GLM-4.5+/5.x 默认开思考, 复杂任务思考耗尽 max_tokens 致 content 空 → 统一关闭
    extra = {"thinking": {"type": "disabled"}} if a.provider == "zhipu" else None
    content, usage = chat(cfg["api_key"], model, PROMPT_SYSTEM, build_prompt(text, a.date or None, a.cross),
                          base_url=cfg["_url"], extra_body=extra)
    try:
        items = parse_llm_json(content)
    except (ValueError, json.JSONDecodeError) as e:
        print("[解析] 模型输出无法解析(%s), 原始输出前 600 字:\n%s" % (e, content[:600]))
        raise SystemExit(1)
    ok, dropped = normalize_items(items)
    rows, miss = epm_reference(ok)
    arg = build_injury_arg(ok)
    report = render(ok, dropped, rows, miss, arg, model, usage, a.date or None)
    print(report)
    if a.copy:
        print("[剪贴板] 结果%s回写剪贴板" % ("已" if write_clipboard(arg or report) else "未"))
    if a.save:
        with open(a.save, "w", encoding="utf-8") as f:
            f.write(report + "\n")
        print("[存档] %s" % a.save)


if __name__ == "__main__":
    main()
