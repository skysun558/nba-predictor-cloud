# -*- coding: utf-8 -*-
"""Shared expanding-window walk-forward runner and report rendering.

研究回测的核心：训练永远严格 ``date < 当前日``，每 step_days 重拟合一次；
评估用 metrics 的 Wilson CI + 日期 block bootstrap 区间；结果用 artifacts 原子写入。
"""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

import nba_research_metrics as metrics


def _atomic_write_text(path, text, encoding="utf-8"):
    import io, os, tempfile
    from pathlib import Path
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding=encoding, newline="",
                                         dir=path.parent, prefix=f".{path.name}.",
                                         suffix=".tmp", delete=False) as h:
            tmp = Path(h.name)
            h.write(text)
            h.flush()
            os.fsync(h.fileno())
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _atomic_write_json(path, value):
    import json
    _atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def _atomic_write_csv(path, frame):
    import io
    buf = io.StringIO(newline="")
    frame.to_csv(buf, index=False, encoding="utf-8-sig")
    _atomic_write_text(path, buf.getvalue(), encoding="utf-8-sig")


def walkforward(df: pd.DataFrame, season: str, features: list[str],
                target: str, kind: str, model_factory: Callable,
                min_train: int = 300, step_days: int = 14) -> pd.DataFrame:
    """Refit every step_days using strictly date < prediction-day observations."""
    test = df[df["season"] == season].sort_values(["date", "game_id"]).copy()
    if test.empty:
        return pd.DataFrame()
    model = None
    last_fit: str | None = None
    out: list[pd.DataFrame] = []
    for day in sorted(test["date"].unique()):
        train = df[(df["date"] < day) & df[target].notna()]
        if len(train) < min_train:
            continue
        if model is None or last_fit is None or \
                (date.fromisoformat(day) - date.fromisoformat(last_fit)).days >= step_days:
            y = train[target].to_numpy(dtype=float)
            if kind == "cls" and len(np.unique(y)) < 2:
                continue
            model = model_factory(kind)
            model.fit(train[features].to_numpy(dtype=float), y)
            last_fit = day
        day_df = test[test["date"] == day]
        x = day_df[features].to_numpy(dtype=float)
        pred = (model.predict_proba(x)[:, 1] if kind == "cls"
                else model.predict(x))
        out.append(pd.DataFrame({
            "game_id": day_df["game_id"].values,
            "date": day_df["date"].values,
            "pred": pred,
        }))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def run_family(df: pd.DataFrame, output_dir: str | Path, *, seasons,
               feature_sets: dict[str, list[str]], targets, model_factory: Callable,
               prefix: str, write: bool = True) -> tuple[dict, pd.DataFrame]:
    """Run one model family against an already-built dataset."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    result = {"dataset": {"rows": int(len(df)), "seasons": {
        s: int((df["season"] == s).sum()) for s in seasons}}, "runs": {}}
    rows = []
    for season in seasons:
        result["runs"][season] = {}
        for fname, feats in feature_sets.items():
            result["runs"][season][fname] = {}
            for key, target, kind in targets:
                preds = walkforward(df, season, feats, target, kind, model_factory)
                values = metrics.evaluate(df, season, preds, target, kind) if not preds.empty else {}
                result["runs"][season][fname][key] = values
                rows.append({"season": season, "features": fname, "target": key, **values})
    table = pd.DataFrame(rows)
    if write:
        _atomic_write_json(output_dir / f"{prefix}_results.json", result)
        _atomic_write_csv(output_dir / f"{prefix}_results.csv", table)
        _atomic_write_text(output_dir / f"{prefix}_report.md",
                                    markdown_report(result, table, seasons))
    return result, table


def _pct(value, digits: int = 1) -> str:
    return "—" if pd.isna(value) else f"{value:.{digits}%}"


def _count(value) -> str:
    return "—" if pd.isna(value) else str(int(value))


def markdown_report(result: dict, table: pd.DataFrame, seasons) -> str:
    lines = ["# 开盘线目标模型（expanding-window walk-forward）", "",
             f"- 样本：{result['dataset']['rows']} 场",
             "- open：仅用开盘前信息；move：额外用 open→close 移动，只作收盘信息上限诊断。",
             "- 2026-27 已参与本次评估，不再是完全留出集；训练仍严格限制为 date < 当前日。", "",
             "准确率区间为 Wilson 95% CI；日期 block 区间为 7 天 block bootstrap（1000 次，seed=42）。",
             "ATS/OU 已剔除走盘。区间不构成收益或市场优势证明。", ""]
    for season in seasons:
        lines += [f"## {season}", "",
                  "| 目标 | 特征 | n | 准确率/MAE | 准确率 Wilson 95% CI | 基准 MAE | 跑赢率 | ATS/OU (n) | ATS/OU Wilson 95% CI | ATS/OU block 95% CI | log loss |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        for _, r in table[table["season"] == season].iterrows():
            metric = (f"{r['accuracy']:.3f}" if pd.notna(r.get("accuracy"))
                      else f"{r['mae']:.2f}" if pd.notna(r.get("mae")) else "—")
            ci = (f"{r['accuracy_wilson_95_ci_low']:.1%}–{r['accuracy_wilson_95_ci_high']:.1%}"
                  if pd.notna(r.get("accuracy_wilson_95_ci_low")) else "—")
            base = f"{r['baseline_mae']:.2f}" if pd.notna(r.get("baseline_mae")) else "—"
            beat = f"{r['beat_rate']:.1%}" if pd.notna(r.get("beat_rate")) else "—"
            rate = r.get("ats") if pd.notna(r.get("ats")) else r.get("ou")
            rate_n = r.get("ats_n") if pd.notna(r.get("ats_n")) else r.get("ou_n")
            prefix = "ats" if pd.notna(r.get("ats")) else "ou"
            rate_ci = (f"{r[prefix + '_wilson_95_ci_low']:.1%}–{r[prefix + '_wilson_95_ci_high']:.1%}"
                       if pd.notna(r.get(prefix + "_wilson_95_ci_low")) else "—")
            block_ci = (f"{r[prefix + '_date_block_95_ci_low']:.1%}–{r[prefix + '_date_block_95_ci_high']:.1%}"
                        if pd.notna(r.get(prefix + "_date_block_95_ci_low")) else "—")
            rate_text = f"{_pct(rate)} ({_count(rate_n)})" if pd.notna(rate) else "—"
            ll = f"{r['log_loss']:.3f}" if pd.notna(r.get("log_loss")) else "—"
            lines.append(f"| {r['target']} | {r['features']} | {_count(r.get('n'))} | {metric} | {ci} | "
                         f"{base} | {beat} | {rate_text} | {rate_ci} | {block_ci} | {ll} |")
        lines.append("")
    return "\n".join(lines)


def render_summary(family_results: dict[str, tuple[dict, pd.DataFrame]], seasons,
                   rows: int) -> str:
    lines = ["# 开盘线模型结果摘要", "",
             f"- 数据：{rows} 场；赛季：{', '.join(seasons)}。",
             "- 训练：expanding window，严格使用 `date < 当前日` 的比赛。",
             "- 2026-27 已构建、训练前序赛季并完成评估，**不再是完全留出测试集**。",
             "- ATS/OU 已剔除走盘；Wilson 95% CI 为二项区间，日期 block 95% CI 使用 7 天块、1000 次可复现 bootstrap。",
             "- 区间只描述抽样不确定性，不能证明统计显著、可实现收益或市场优势。",
             "- `move` 使用收盘线信息，仅作事后信息上限诊断，不能按开盘价执行。", ""]
    for family, (result, table) in family_results.items():
        lines += [f"## {family}", "",
                  "| 赛季 | 特征 | 目标 | n | accuracy | accuracy Wilson 95% CI | ATS/OU | ATS/OU Wilson 95% CI | ATS/OU block 95% CI | MAE | 开盘 MAE |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        for _, r in table.iterrows():
            accuracy = r.get("accuracy")
            accuracy_ci = (f"{r['accuracy_wilson_95_ci_low']:.1%}–{r['accuracy_wilson_95_ci_high']:.1%}"
                           if pd.notna(r.get("accuracy_wilson_95_ci_low")) else "—")
            rate = r.get("ats") if pd.notna(r.get("ats")) else r.get("ou")
            prefix = "ats" if pd.notna(r.get("ats")) else "ou"
            ci = (f"{r[prefix + '_wilson_95_ci_low']:.1%}–{r[prefix + '_wilson_95_ci_high']:.1%}"
                  if pd.notna(r.get(prefix + "_wilson_95_ci_low")) else "—")
            block = (f"{r[prefix + '_date_block_95_ci_low']:.1%}–{r[prefix + '_date_block_95_ci_high']:.1%}"
                     if pd.notna(r.get(prefix + "_date_block_95_ci_low")) else "—")
            mae = f"{r['mae']:.2f}" if pd.notna(r.get("mae")) else "—"
            baseline = f"{r['baseline_mae']:.2f}" if pd.notna(r.get("baseline_mae")) else "—"
            lines.append(f"| {r['season']} | {r['features']} | {r['target']} | {_count(r.get('n'))} | "
                         f"{_pct(accuracy)} | {accuracy_ci} | {_pct(rate)} | {ci} | {block} | {mae} | {baseline} |")
        lines.append("")
    lines += ["## 使用边界", "",
              "当前只有 open/close 两个盘口时点，没有可执行价、手续费或 P&L 回测；不能据此声称投注收益。",
              "后续若开发新特征，应另设真正未评估的留出赛季，避免反复使用 2026-27 后仍称其为留出集。", ""]
    return "\n".join(lines)
