# NBA 云端自进化部署指南

## 概述

NBA项目在 GitHub Actions 上定时运行，实现预测→对账→进化→严谨回测的完整闭环。
US 节点可绕开 ESPN 记分板 403（Akamai CDN 对中国 IP 屏蔽）。

## 两个定时任务

| 任务 | 频率 | 执行内容 | 产出 |
|---|---|---|---|
| `nba-daily` | 每天 14:00 北京 | `--predict`：ESPN/balldontlie 取赛程→模型预测→入账→对账→进化 | 每日简报 + 台账更新 |
| `nba-weekly` | 每周一 08:00 北京 | `--backtest`：Wilson CI + block bootstrap + 模型vs市场对比 | 严谨回测报告 |

## 部署步骤

### 1. 创建 GitHub 仓库

```bash
# 在 GitHub 上创建新仓库（如 nba-predictor-cloud）
# 推送 NBA项目 目录内容
cd NBA项目
git init
git add .
git commit -m "initial: NBA predictor with cloud evolution"
git remote add origin https://github.com/<你的用户名>/nba-predictor-cloud.git
git push -u origin main
```

### 2. 配置 balldontlie API Key（可选但推荐）

在 GitHub 仓库 Settings → Secrets and variables → Actions → New repository secret：
- Name: `BDL_API_KEY`
- Value: `39c23f8f-4e38-41e3-94a5-34d710ca8d40`（你的免费 key）

### 3. 手动触发验证

在 GitHub 仓库 Actions 页面，手动触发 `NBA Daily Evolution` 工作流，
确认预测+进化+自动提交跑通。

## 数据持久化策略

状态文件在每次运行后自动 commit 回仓库：

| 文件 | 内容 | 频率 |
|---|---|---|
| `nba_predictions_log.json` | 预测台账（所有预测+赛果） | 每日 |
| `nba_evolution_log.json` | 进化引擎统计 | 每日 |
| `nba_odds_history.json` | 盘口快照历史（CLV 数据源） | 每日 |
| `nba_injury_state.json` | 伤病基线状态 | 每日 |
| `nba_backtest_report.md` | 严谨回测报告 | 每周 |

数据文件（HF CSV）直接提交在仓库中：
- `hf_ats_2024_25.csv`（1,315 场）
- `hf_ats_2025_26.csv`（1,315 场）
- `hf_ats_2026_27.csv`（296 场）

## 网络依赖

| 数据源 | 用途 | GitHub Actions 可达性 |
|---|---|---|
| HF 镜像 (hf-mirror.com) | 历史 CSV | ✅ |
| ESPN sports.core | 实时盘口 | ✅（US 节点） |
| ESPN site.api | 记分板 | ⚠️ 可能 403（有 balldontlie 兜底） |
| balldontlie.io v1 | 赛程赛果兜底 | ✅ |

## 进化闭环架构

```
GitHub Actions (US 节点)
  │
  ├─ 每日 14:00 北京
  │   ├─ ESPN/balldontlie 取赛程
  │   ├─ nba_predict.py --pick 预测入账
  │   ├─ nba_predict.py --score 对账
  │   ├─ nba_daily_report.py --evolve 进化（Wilson CI）
  │   └─ git commit + push 状态文件
  │
  └─ 每周一 08:00 北京
      ├─ nba_daily_report.py --backtest 严谨回测
      │   ├─ Wilson 95% CI（整体/推荐/fade）
      │   ├─ block bootstrap（fade 滑窗）
      │   ├─ 模型 vs 市场 log loss 对比
      │   └─ 落盘 nba_backtest_report.md
      └─ git commit + push 回测报告
```

## 本地 vs 云端

| 维度 | 本地（当前） | 云端（GitHub Actions） |
|---|---|---|
| 定时任务 | TeleAgent scheduler | GitHub Actions cron |
| ESPN 403 | ❌ 记分板 403 | ✅ US 节点可能通 |
| balldontlie | ✅ 已接入 | ✅ 同 |
| 数据持久化 | 本地文件 | git commit 回仓库 |
| 手动触发 | 双击 bat | Actions 页面按钮 |
| 网络要求 | 需翻墙 | US 节点无墙 |

> AI生成
