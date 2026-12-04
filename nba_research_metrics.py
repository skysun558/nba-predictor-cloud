# -*- coding: utf-8 -*-
"""Classification/regression metrics with uncertainty intervals.

研究严谨性的核心：每个比率都附 Wilson 95% CI，每个时间序列指标都附
日期 block bootstrap 区间（7 天块、1000 次、seed=42 可复现）。
区间只描述抽样不确定性，不能证明统计显著、可实现收益或市场优势。
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd


def wilson_interval(successes: int, n: int, z: float = 1.959963984540054) -> tuple[float | None, float | None]:
    """Two-sided Wilson score 95% interval for a binomial proportion."""
    if n <= 0:
        return None, None
    if not 0 <= successes <= n:
        raise ValueError("successes must be between zero and n")
    p = successes / n
    denominator = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denominator
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return float(max(0.0, center - half)), float(min(1.0, center + half))


def date_block_bootstrap_interval(dates, outcomes, block_days: int = 7,
                                  repetitions: int = 1000,
                                  seed: int = 42) -> tuple[float | None, float | None]:
    """Percentile interval from a reproducible circular date-block bootstrap.

    Games on the same date stay together. Blocks are consecutive calendar days;
    blocks are sampled circularly with replacement, retaining within-day order.
    """
    outcomes = np.asarray(outcomes, dtype=float)
    dates = np.asarray(dates, dtype=str)
    if len(outcomes) != len(dates):
        raise ValueError("dates and outcomes must have equal length")
    if block_days < 1 or repetitions < 1:
        raise ValueError("block_days and repetitions must be positive")
    if len(outcomes) == 0:
        return None, None
    unique_days = sorted(set(dates.tolist()))
    by_day = {day: outcomes[dates == day] for day in unique_days}
    start = date.fromisoformat(unique_days[0])
    end = date.fromisoformat(unique_days[-1])
    blocks = []
    for offset in range(0, (end - start).days + 1, block_days):
        days = [by_day[day] for day in unique_days
                if start + timedelta(days=offset) <= date.fromisoformat(day)
                < start + timedelta(days=offset + block_days)]
        if days:
            blocks.append(np.concatenate(days))
    if not blocks:
        return None, None
    sizes = np.array([len(block) for block in blocks])
    rng = np.random.default_rng(seed)
    draws = np.empty(repetitions)
    batch_size = max(1, int(np.ceil(len(outcomes) / sizes.mean())))
    for i in range(repetitions):
        pieces = []
        sampled = 0
        while sampled < len(outcomes):
            indices = rng.integers(0, len(blocks), size=batch_size)
            selected = [blocks[index] for index in indices]
            sampled += sum(len(block) for block in selected)
            pieces.extend(selected)
        sample = np.concatenate(pieces)[:len(outcomes)]
        draws[i] = sample.mean()
    return float(np.quantile(draws, 0.025)), float(np.quantile(draws, 0.975))


def _rate_metrics(frame: pd.DataFrame, outcome: str, prefix: str = "") -> dict:
    n = len(frame)
    successes = int(np.asarray(frame[outcome], dtype=float).sum())
    low, high = wilson_interval(successes, n)
    block_low, block_high = date_block_bootstrap_interval(
        frame["date"], frame[outcome])
    return {
        f"{prefix}n": n,
        f"{prefix}wilson_95_ci_low": low,
        f"{prefix}wilson_95_ci_high": high,
        f"{prefix}date_block_95_ci_low": block_low,
        f"{prefix}date_block_95_ci_high": block_high,
    }


def cls_metrics(y, p, dates=None) -> dict:
    y = np.asarray(y, dtype=float)
    p = np.clip(np.asarray(p, dtype=float), 1e-12, 1 - 1e-12)
    if len(y) == 0:
        return {}
    correct = ((p >= 0.5) == y).astype(int)
    out = {
        "n": int(len(y)),
        "accuracy": float(correct.mean()),
        "log_loss": float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean()),
        "brier": float(((p - y) ** 2).mean()),
    }
    low, high = wilson_interval(int(correct.sum()), len(y))
    out.update({"accuracy_wilson_95_ci_low": low, "accuracy_wilson_95_ci_high": high})
    if dates is not None:
        low, high = date_block_bootstrap_interval(dates, correct)
        out.update({"accuracy_date_block_95_ci_low": low,
                    "accuracy_date_block_95_ci_high": high})
    return out


def reg_metrics(y, pred, base) -> dict:
    y = np.asarray(y, dtype=float)
    pred = np.asarray(pred, dtype=float)
    base = np.asarray(base, dtype=float)
    if len(y) == 0:
        return {}
    return {
        "n": int(len(y)),
        "mae": float(np.mean(np.abs(pred - y))),
        "baseline_mae": float(np.mean(np.abs(base - y))),
        "beat_rate": float(np.mean(np.abs(pred - y) < np.abs(base - y))),
    }


def evaluate(df: pd.DataFrame, season: str, preds: pd.DataFrame,
             target: str, kind: str) -> dict:
    test = df[df["season"] == season]
    # Predictions carry provenance dates, but evaluation dates come from the dataset.
    prediction_values = preds[["game_id", "pred"]]
    merged = test.merge(prediction_values, on="game_id", how="inner").dropna(subset=[target, "pred"])
    if merged.empty:
        return {}
    y = merged[target].to_numpy(dtype=float)
    p = merged["pred"].to_numpy(dtype=float)
    if kind == "cls":
        out = cls_metrics(y, p, merged["date"])
        if target == "home_covers_open":
            out.update(_rate_metrics(merged.assign(correct=((p >= 0.5) == y).astype(int)),
                                     "correct", "ats_"))
            out["ats"] = out["accuracy"]
        elif target == "over_open":
            out.update(_rate_metrics(merged.assign(correct=((p >= 0.5) == y).astype(int)),
                                     "correct", "ou_"))
            out["ou"] = out["accuracy"]
        elif target == "home_won":
            q = np.clip(merged["open_home_win_prob"].to_numpy(dtype=float), 1e-12, 1 - 1e-12)
            ll_model = -(y * np.log(np.clip(p, 1e-12, 1 - 1e-12)) +
                         (1 - y) * np.log(1 - np.clip(p, 1e-12, 1 - 1e-12)))
            ll_open = -(y * np.log(q) + (1 - y) * np.log(1 - q))
            out["open_log_loss"] = float(ll_open.mean())
            out["log_loss_diff"] = float((ll_model - ll_open).mean())
            out["beat_open_rate"] = float((ll_model < ll_open).mean())
        return out

    base = (-merged["open_spread_home"] if target == "margin" else merged["open_total"]).to_numpy(dtype=float)
    out = reg_metrics(y, p, base)
    if target == "margin":
        push = np.abs(merged["margin"] + merged["open_spread_home"]) < 1e-9
        keep = ~push
        if keep.any():
            line = -merged["open_spread_home"].to_numpy()[keep]
            correct = ((p[keep] > line) == (y[keep] > line)).astype(int)
            graded = merged.loc[keep].assign(correct=correct)
            out["ats"] = float(correct.mean())
            out.update(_rate_metrics(graded, "correct", "ats_"))
    elif target == "total":
        push = np.abs(merged["total"] - merged["open_total"]) < 1e-9
        keep = ~push
        if keep.any():
            correct = ((p[keep] > merged["open_total"].to_numpy()[keep]) ==
                       (y[keep] > merged["open_total"].to_numpy()[keep])).astype(int)
            graded = merged.loc[keep].assign(correct=correct)
            out["ou"] = float(correct.mean())
            out.update(_rate_metrics(graded, "correct", "ou_"))
    return out
