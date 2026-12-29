# SequenceAlpha — Dual-Stage Quantitative Execution Engine

**SequenceAlpha** is an end-to-end quantitative equity research, backtesting, and live paper-trading engine for NSE equities. It pairs a **Temporal Fusion Transformer (TFT)** multi-horizon quantile forecasting model with a **Dual-Stage Monte Carlo + Minimax Optimal Stopping** execution layer, causal pivot-support risk management, macro regime gating, and a real-time React telemetry dashboard.

---

## Core Architecture

```
Daily OHLCV + Macro Data (Fyers / Yahoo Fallback)
        │
        ▼
┌────────────────────────────────────────────────────────┐
│ 1. Signal Generation (5Y Champion TFT)                 │
│    • Quantile return forecasts: p10, p50, p90 (5-day)  │
│    • Conviction Gate: p50 > 0, Upside Skew ≥ 1.25      │
│    • Hygiene Gate: Close ≥ ₹20, 20D Avg Turnover ≥ ₹1Cr│
│    • Universe: Nifty LargeMidcap 250 (toggleable to    │
│      Full 691 Universe via dashboard)                  │
└────────────────────────────────────────────────────────┘
        │
        ▼
┌────────────────────────────────────────────────────────┐
│ 2. Macro Regime & Portfolio Risk Layer                 │
│    • Option A Regime Gate (Nifty 50 + NASDAQ 100 200D) │
│      - Bull: 15% cash reserve, up to 3 picks/day       │
│      - Bear: 50% cash reserve, max 1 pick/day          │
│    • Dynamic Minimax Position Sizing (vol & corr aware)│
│    • Stop-Loss: min(4.0%, Nearest Causal Pivot − 0.5%) │
│      bounded [1.5%, 4.0%] stop (clamped min/max risk)  │
│    • Target 1: +8.5% (book 50%, ratchet stop to +1.0%  │
│      Break-Even + dynamic trailing on remaining 50%)   │
│    • Strict 5-trading-day holding horizon              │
└────────────────────────────────────────────────────────┘
        │
        ▼
┌────────────────────────────────────────────────────────┐
│ 3. Dual-Stage Monte Carlo + Minimax Execution          │
│    • Stage 1 (Morning Entry, 09:15–10:45 IST, 5m bars) │
│      N=10,000, α=0.10, W=0.50, LW=0.35                 │
│      Triggers on 2-bar streak (LTP ≤ P_wait), momentum │
│      + RVOL confirmation, or 10:45 IST hard deadline   │
│    • Stage 2 (Afternoon Exit, 14:50 IST, daily bars)   │
│      N=10,000, α=0.25, W=0.10, 7-day calendar horizon  │
│      Early profit booking when LTP ≥ continuation P_wait│
└────────────────────────────────────────────────────────┘
```

---

## Out-of-Sample Backtest Performance (929 Trading Days, ₹10,00,000 Start)

All results are **net of NSE statutory delivery charges, brokerage, and 5 bps slippage** with **Full Entry MC (`10k`) + Exit MC (`10k`)**, Hygiene Gate, Option A Regime Gate, and Dynamic Position Sizing:

| Configuration | Universe | End Capital | CAGR | Sharpe (`Rf=6.5%`) | Max DD | Avg DD | Days >10% DD | Calmar | Profit Factor |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Tighter Pivot Support SL (≤4.0%) / 8.5% T1** | **Nifty LargeMidcap 250** | ₹42,78,163 | +48.33% | 2.06 | 12.45% | **1.72%** | 1.4% | 3.88 | **1.92** |
| **Tighter Pivot Support SL (≤4.0%) / 8.5% T1** | **Full 691 Universe** | **₹72,19,519** | **+70.95%** | **2.48** | **11.96%** | 2.14% | **1.2%** | **5.93** | 1.81 |

> **Notes:** `Rf = 6.5%` is the India 10Y G-Sec risk-free rate used for Sharpe calculation. **Clamped SL** = bounded `[1.5%, 4.0%]` stop (never tighter than `1.5%` noise floor, never wider than `4.0%` max risk cap).

---

## Repository Structure

| Path | Description |
| :--- | :--- |
| `Data/` | Daily & 5-minute intraday parquet scrapers, Fyers broker client, NSE symbol master, and `nifty_largemidcap250.csv`. |
| `models/` | Saved PyTorch Lightning / `pytorch-forecasting` TFT checkpoints (`saved_production_champion/`). |
| `entry-exit-model/` | Stage-1 intraday feature builders (`premarket_intraday_features.py`, `live_market_intraday_features.py`), `monte_carlo.py` (Entry & Exit MC), and on-demand 5m data prep (`historical_intraday_data.py`). |
| `utility/backtest/` | Event-driven Backtrader engine (`engine.py`), `TFTRollingCohortsStrategy` (`strategy.py`), NSE commission model (`commission.py`), and MC hyperparameter sweeps. |
| `utility/paper_trade/` | Live paper-trading state manager (`state_manager.py`), execution engine (`dual_paper_trader.py`), live MC evaluator (`live_mc_engine.py`), macro regime evaluator (`macro_regime.py`), telemetry service (`telemetry_service.py`), and aiohttp/WebSocket server (`dashboard_server.py`). |
| `live-market-trading/` | Live market WebSocket/REST orchestrator (`live_data.py`) running morning 5m MC entries, intraday stop/target watchdogs, 14:50 Stage-2 exits & rebalance, and 15:35 daily audit. |
| `Executables/` | Daily inference runner (`run_live_inference.py`), manual EOD rebalance (`run_manual_eod_rebalance.py`), and Google Sheets tracker sync (`sync_results_to_gsheet.py`). |
| `frontend/` | React + TypeScript + Vite trading dashboard (Portfolio KPIs, Pending Morning MC Queue, Capital Sufficiency Alerts, Small-Cap Universe Toggle, Interactive Price & Monte Carlo Fan Charts). |
| `tests/` | Unit tests for backtest universe/pivot stops, live MC engine, paper-trade state transitions, and dashboard telemetry. |

---

## Daily Sequential Pipeline & Orchestrator

**`live-market-trading/live_data.py` is the single master orchestrator** for the entire trading day. Once started before market open, it automatically drives every stage in sequence:

| Time (IST) | Stage | What Runs Automatically |
| :--- | :--- | :--- |
| **09:00** | **Startup** | Start `live_data.py` (master orchestrator), `dashboard_server.py` (telemetry API/WS on port `8765`), and `frontend` UI. |
| **09:15 – 10:45** | **Stage-1 Morning Entry MC** | Every 5 minutes, `live_data.py` fetches live 5m bars for `pending_mc_entries` and runs Entry MC (`10k`). Buys trigger on 2-bar streak (`LTP ≤ P_wait`), momentum + RVOL, or the `10:45` hard deadline. |
| **09:15 – 15:30** | **Intraday Watchdog** | Continuous WebSocket ticks monitor all active holdings for Stop-Loss (`≤4.0%` pivot support), Target 1 (`+8.5%` 50% partial exit + `+1.0%` Break-Even ratchet), and trailing stops. |
| **14:50** | **Inference + Stage-2 Exit MC + Rebalance** | `live_data.py` triggers `Executables/run_live_inference.py` (if today's predictions aren't cached yet), runs Stage-2 Exit MC (`10k`) on held slots, liquidates Day-5 expiring positions, and queues next morning's `pending_mc_entries`. |
| **15:35** | **Daily Audit + Sheet Sync** | `live_data.py` records the daily NAV/P&L summary to `paper_trading_daily_summary_account_1_5y.csv` and auto-runs `Executables/sync_results_to_gsheet.py`. |
| **15:45+** | **EOD Parquet Update** | `live_data.py` runs `update_all_parquet_data()` (`Data/historical_data/historical_data_scraper.py`) to update all 704 daily OHLCV parquets with today's close for the next session. |

---

## Setup Guide (macOS & Windows)

### Prerequisites
- **Python 3.11**
- **Node.js 18+** & `npm` (for the React dashboard)
- **Fyers API v3** credentials configured in `.env` and `access_token.env` in the repository root.

### macOS / Linux
```bash
# 1. Create and activate virtual environment
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 2. Install frontend dependencies
cd frontend && npm install && cd ..

# 3. Start the live orchestrator, dashboard server, and UI (3 terminals)
# Terminal 1 — Master Daily Orchestrator
PYTHONPATH=. ./venv/bin/python -m live-market-trading.live_data

# Terminal 2 — Dashboard Telemetry & WebSocket Server (port 8765)
PYTHONPATH=. ./venv/bin/python -m utility.paper_trade.dashboard_server

# Terminal 3 — React Frontend
cd frontend && npm run dev
```

### Windows (PowerShell)
```powershell
# 1. Create and activate virtual environment
py -3.11 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Install frontend dependencies
cd frontend; npm install; cd ..

# 3. Start the live orchestrator, dashboard server, and UI (3 terminals)
# Terminal 1 — Master Daily Orchestrator
$env:PYTHONPATH="."; .\venv\Scripts\python.exe -m live-market-trading.live_data

# Terminal 2 — Dashboard Telemetry & WebSocket Server (port 8765)
$env:PYTHONPATH="."; .\venv\Scripts\python.exe -m utility.paper_trade.dashboard_server

# Terminal 3 — React Frontend
cd frontend; npm run dev
```

### Manual / Standalone Commands
```bash
# Refresh EOD daily OHLCV parquets manually
PYTHONPATH=. ./venv/bin/python Data/historical_data/historical_data_scraper.py

# Run forward TFT inference + intraday 5m prep + Google Sheet sync manually
PYTHONPATH=. ./venv/bin/python Executables/run_live_inference.py

# Run full Backtrader OOS simulation
PYTHONPATH=. ./venv/bin/python utility/backtest/engine.py

# Run test suite & frontend production build
PYTHONPATH=. ./venv/bin/pytest tests/
cd frontend && npm run build
```

---

## Disclaimer
This repository is for quantitative research, backtesting, and paper-trading purposes only. It does not constitute financial advice.
