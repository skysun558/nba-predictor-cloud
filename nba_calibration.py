# -*- coding: utf-8 -*-
"""nba_calibration.py — 单层、单调、可审计的概率校准器 (v2)
================================================================
设计目标（2026-12 审计后重构）:
  1. 只校准一次: 台账存 p_home_raw; 门禁/回测在使用点调用 apply_sym();
     禁止再把校准值写回 p_home, 也禁止在门禁里叠加第二套硬编码分桶.
  2. 单调: 用加权 PAVA 等渗回归, 保证 p 越大校准值不会反而变小.
  3. 抗过拟合: 分箱 + 向名义概率收缩 (prior_strength) + 最小样本门槛;
     n<min_n 时返回 identity, 明确写 note, 绝不硬拟合.
  4. 可审计: 输出 method/n/prior/bins/knots/ECE/Brier/logloss/source/asof/hash.

用法:
  from nba_calibration import load_default, fit_from_ledger, save
  cal = load_default()               # 读 nba_calibration.json; 缺失/旧版 -> identity
  p_cal = cal.apply_sym(p_raw)       # 单侧概率(主队或客队)对称校准
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass, field, asdict
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
CALIB_FILE = os.environ.get("NBA_CALIBRATION", os.path.join(BASE, "nba_calibration.json"))
VERSION = 2


def _clamp(x, lo=1e-6, hi=1 - 1e-6):
    return max(lo, min(hi, float(x)))


def _logit(p):
    p = _clamp(p)
    return math.log(p / (1 - p))


def _sigmoid(z):
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)


def _pava(values, weights):
    """加权保序回归 (pool adjacent violators), 返回非降拟合值."""
    blocks = []  # [sum_w*y, sum_w, count]
    for y, w in zip(values, weights):
        blocks.append([y * w, w, 1])
        while len(blocks) > 1:
            a, b = blocks[-2], blocks[-1]
            if a[0] / a[1] <= b[0] / b[1]:
                break
            blocks[-2:] = [[a[0] + b[0], a[1] + b[1], a[2] + b[2]]]
    out = []
    for s, w, c in blocks:
        out.extend([s / w] * c)
    return out


@dataclass
class Calibrator:
    knots: list = field(default_factory=lambda: [[0.0, 0.0], [1.0, 1.0]])
    n: int = 0
    method: str = "identity"
    asof: str = ""
    prior_strength: float = 50.0
    bins: int = 20
    min_n: int = 80
    note: str = "identity (no fitted calibration)"
    source: str = ""
    metrics: dict = field(default_factory=dict)

    def apply(self, p):
        """单调线性插值; 输入输出均为 0..1."""
        if p is None:
            return None
        p = _clamp(p)
        ks = self.knots
        if not ks:
            return p
        if p <= ks[0][0]:
            return _clamp(ks[0][1])
        if p >= ks[-1][0]:
            return _clamp(ks[-1][1])
        for i in range(1, len(ks)):
            x0, y0 = ks[i - 1]
            x1, y1 = ks[i]
            if p <= x1:
                if x1 <= x0:
                    return _clamp(y1)
                t = (p - x0) / (x1 - x0)
                return _clamp(y0 + t * (y1 - y0))
        return _clamp(ks[-1][1])

    def apply_sym(self, p):
        """单侧概率对称校准: 主队 p 与客队 1-p 用同一映射."""
        if p is None:
            return None
        p = _clamp(p)
        if p < 0.5:
            return _clamp(1.0 - self.apply(1.0 - p))
        return self.apply(p)

    def to_dict(self):
        d = asdict(self)
        d["version"] = VERSION
        payload = json.dumps({"knots": d["knots"], "n": d["n"],
                              "method": d["method"], "prior": d["prior_strength"]},
                             sort_keys=True, ensure_ascii=False)
        d["hash"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
        return d

    @classmethod
    def from_dict(cls, d):
        if not isinstance(d, dict):
            return identity()
        if d.get("version") != VERSION or not d.get("knots"):
            return identity(note="old/invalid calibration schema; identity used")
        return cls(
            knots=[[float(x), float(y)] for x, y in d["knots"]],
            n=int(d.get("n", 0)),
            method=str(d.get("method", "isotonic")),
            asof=str(d.get("asof", "")),
            prior_strength=float(d.get("prior_strength", 50.0)),
            bins=int(d.get("bins", 20)),
            min_n=int(d.get("min_n", 80)),
            note=str(d.get("note", "")),
            source=str(d.get("source", "")),
            metrics=d.get("metrics", {}) or {},
        )


def identity(n=0, note="identity (no fitted calibration)"):
    return Calibrator(n=n, method="identity", note=note,
                      asof=datetime.now().strftime("%Y-%m-%d %H:%M"))


def _bin(pairs, bins=20):
    """按 p 等宽分箱 -> [{p, y, n}]"""
    edges = [i / bins for i in range(bins + 1)]
    out = []
    for i in range(bins):
        lo, hi = edges[i], edges[i + 1]
        sel = [(p, y) for p, y in pairs if (lo <= p < hi) or (i == bins - 1 and p == hi)]
        if not sel:
            continue
        n = len(sel)
        out.append({"p": sum(p for p, _ in sel) / n,
                    "y": sum(y for _, y in sel) / n,
                    "n": n})
    return out


def fit_isotonic(pairs, bins=20, prior_strength=50.0, min_n=80,
                 source="", asof=None):
    """用 (p, y) 拟合单调校准。pairs: [(p_raw, y_binary), ...].

    - 分箱后向名义概率收缩: r' = (n*r + k*p_mid) / (n+k)
    - PAVA 保序
    - 固定端点 (0,0) / (1,1)
    - n < min_n -> identity, 不硬拟合
    """
    pairs = [(float(p), int(y)) for p, y in pairs if p is not None and y in (0, 1)]
    n = len(pairs)
    if n < min_n:
        return identity(n=n, note=f"insufficient n={n} < {min_n}; identity used")

    used = _bin(pairs, bins=bins)
    vals, weights = [], []
    for b in used:
        k = float(prior_strength)
        shrunk = (b["y"] * b["n"] + k * b["p"]) / (b["n"] + k)
        vals.append(_clamp(shrunk, 0.001, 0.999))
        weights.append(b["n"])
    fitted = _pava(vals, weights)

    knots = [[0.0, 0.0]]
    for b, y in zip(used, fitted):
        x = _clamp(b["p"], 0.001, 0.999)
        # 去重/严格递增: 若同 x, 取后一个; 若 y 低于前一个, PAVA 已保证非降
        if knots and abs(x - knots[-1][0]) < 1e-9:
            knots[-1][1] = _clamp(y)
        else:
            knots.append([x, _clamp(y)])
    knots.append([1.0, 1.0])

    cal = Calibrator(knots=knots, n=n, method="isotonic_binned_shrunk",
                     asof=asof or datetime.now().strftime("%Y-%m-%d %H:%M"),
                     prior_strength=prior_strength, bins=bins, min_n=min_n,
                     note="single-layer monotonic calibration", source=source)
    cal.metrics = evaluate(pairs, cal)
    return cal


def _ece(pairs, cal, bins=10):
    if not pairs:
        return None
    total = len(pairs)
    e = 0.0
    for b in _bin(pairs, bins=bins):
        sel = [(p, y) for p, y in pairs if abs(cal.apply(p) - b["p"]) < 1e-9]
        # 重新按校准值分箱更直观; 这里用原始 p 分箱后比较校准均值与实测
        pass
    # 按校准后概率分箱
    cal_pairs = [(cal.apply(p), y) for p, y in pairs]
    for b in _bin(cal_pairs, bins=bins):
        e += (b["n"] / total) * abs(b["y"] - b["p"])
    return e


def _brier(pairs, cal):
    return sum((cal.apply(p) - y) ** 2 for p, y in pairs) / len(pairs) if pairs else None


def _logloss(pairs, cal):
    if not pairs:
        return None
    s = 0.0
    for p, y in pairs:
        q = _clamp(cal.apply(p), 0.001, 0.999)
        s += -(y * math.log(q) + (1 - y) * math.log(1 - q))
    return s / len(pairs)


def evaluate(pairs, cal):
    """返回校准前后指标 (同一批样本, 仅作诊断; 样本外指标请用 holdout)."""
    pairs = [(float(p), int(y)) for p, y in pairs if p is not None and y in (0, 1)]
    ident = identity()
    return {
        "n": len(pairs),
        "ece_before": _ece(pairs, ident),
        "ece_after": _ece(pairs, cal),
        "brier_before": _brier(pairs, ident),
        "brier_after": _brier(pairs, cal),
        "logloss_before": _logloss(pairs, ident),
        "logloss_after": _logloss(pairs, cal),
    }


def reliability(pairs, cal, bins=10):
    """可靠性表: 校准后概率分箱 vs 实测频率."""
    out = []
    cal_pairs = [(cal.apply(p), y) for p, y in pairs]
    for b in _bin(cal_pairs, bins=bins):
        out.append({"p_mean": round(b["p"], 4), "actual": round(b["y"], 4),
                    "n": b["n"]})
    return out


def fit_from_ledger(ledger, before=None, min_n=80, source="ledger:p_home_raw"):
    """从台账拟合; before=YYYY-MM-DD 时只用该日期之前的场 (walk-forward)."""
    pairs, used_raw = [], 0
    for e in ledger or []:
        if not e.get("scored") or e.get("actual_margin") is None:
            continue
        if before and str(e.get("game_date", "")) >= str(before):
            continue
        raw = e.get("p_home_raw")
        if raw is None:
            raw = e.get("p_home")
        else:
            used_raw += 1
        if raw is None:
            continue
        p = float(raw) / 100.0 if float(raw) > 1.0 else float(raw)
        y = 1 if float(e["actual_margin"]) > 0 else 0
        pairs.append((_clamp(p), y))
    src = source if used_raw else source + " (fallback p_home; may be pre-calibrated)"
    return fit_isotonic(pairs, min_n=min_n, source=src)


def save(cal, path=CALIB_FILE):
    d = cal.to_dict()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return path


_CACHE = {}


def load_default(path=None):
    path = path or CALIB_FILE
    if path in _CACHE:
        return _CACHE[path]
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        cal = Calibrator.from_dict(d)
    except Exception:
        cal = identity(note="calibration file missing/unreadable; identity used")
    _CACHE[path] = cal
    return cal


def clear_cache():
    _CACHE.clear()


def main():
    import argparse
    ap = argparse.ArgumentParser(description="NBA 概率校准器 (单层/单调/可审计)")
    ap.add_argument("--ledger", default=os.path.join(BASE, "nba_predictions_log.json"))
    ap.add_argument("--out", default=CALIB_FILE)
    ap.add_argument("--min-n", type=int, default=80)
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    try:
        with open(a.ledger, encoding="utf-8") as f:
            led = json.load(f)
    except Exception as e:
        print(f"[calib] 读台账失败: {e}")
        return 1
    cal = fit_from_ledger(led, min_n=a.min_n)
    save(cal, a.out)
    print(f"[calib] n={cal.n} method={cal.method} -> {a.out}")
    print(f"        ECE {cal.metrics.get('ece_before')} -> {cal.metrics.get('ece_after')}")
    print(f"        Brier {cal.metrics.get('brier_before')} -> {cal.metrics.get('brier_after')}")
    if a.report:
        print("\n| 校准后概率 | 实测 | n |")
        print("|---|---|---|")
        for r in reliability([(float(e.get('p_home_raw', e.get('p_home', 50))) / 100, 1 if e['actual_margin'] > 0 else 0)
                              for e in led if e.get('scored') and e.get('actual_margin') is not None], cal):
            print(f"| {r['p_mean']:.3f} | {r['actual']:.3f} | {r['n']} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
