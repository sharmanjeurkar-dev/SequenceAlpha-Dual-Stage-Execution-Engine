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
│      clamped to [1.5%, 4.0%]                           │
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

## Quick Start

### 1. Environment Setup
```bash
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Configure Fyers API credentials in `.env` / `access_token.env`.

### 2. Update Daily Data & Run Forward Inference
```bash
PYTHONPATH=. ./venv/bin/python Data/historical_data/historical_data_scraper.py
PYTHONPATH=. ./venv/bin/python Executables/run_live_inference.py
```

### 3. Run Backtest
```bash
PYTHONPATH=. ./venv/bin/python utility/backtest/engine.py
```

### 4. Start Live Paper-Trading Engine & Dashboard
```bash
# Terminal 1: Live market data & execution scheduler
PYTHONPATH=. ./venv/bin/python -m live-market-trading.live_data

# Terminal 2: Telemetry & WebSocket API server (port 8765)
PYTHONPATH=. ./venv/bin/python -m utility.paper_trade.dashboard_server

# Terminal 3: React Frontend
cd frontend && npm install && npm run dev
```

### 5. Run Tests
```bash
PYTHONPATH=. ./venv/bin/pytest tests/
cd frontend && npm run build
```

---

## Disclaimer
This repository is for quantitative research, backtesting, and paper-trading purposes only. It does not constitute financial advice.
