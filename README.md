# Options Backtester & Autonomous Research Lab (Studio v2)

A full-stack, End-of-Day (EOD) quantitative options backtesting and AI-assisted research platform. It combines a **Polars-vectorized EOD signal & option chain engine** with a **FastAPI backend**, a **SvelteKit 5 workbench (`Studio v2`)**, an **Autonomous Research Lab** powered by Gemini, and a **modular 8-domain Knowledge Base** stored in Git-friendly Markdown/YAML dossiers.

---

## 🎯 Vision & Core Philosophy

1. **Fast EOD Vector Engine**: Built for multi-year options research without event-driven framework bloat. Monthly Parquet batch caching (`DataManager`) and vectorized Polars signal masks (`SignalEngine`) keep memory low while iterating fast across historical chains.
2. **Accurate Accounting & Realism**: Separates portfolio cash flows from Mark-to-Market (`Cash + sum(Leg M2M)`), models premium slippage per leg, supports `REG_T` and `CASH_SECURED` margin models, `STATIC` (ratio-preserving) or `RISK_PCT` sizing, risk-free cash interest, and multi-rule option rolling (`roll_rules`).
3. **Composable Policy Sandbox**: Supports custom Python entry filters, sizing policies, and trade adjustment hooks validated upfront by a strict AST `PreFlightValidator` (`backtester/policies/sandbox.py`).
4. **Closed-Loop Research & Institutional Memory**: Every manual studio run and autonomous lab iteration is persisted in SQLite (`ExperimentStore`) with full config, metrics, crisis shock stress-tests (`StressTester`), AI critique, and parent-child mutation lineage—feeding distilled hypotheses and guardrails into the 8-domain Knowledge Base (`KnowledgeStore`).

---

## 🏗️ Architecture & Component Design

```mermaid
flowchart TD
    UI["SvelteKit 5 Frontend (Studio v2 / Lab / Leaderboard / Wiki / Data)"] -->|"REST & WebSocket"| API["FastAPI Server (server/main.py)"]
    API -->|"Config & Run"| Service["Backtest Service (backtester/api.py)"]
    API -->|"Chat & Config Sync"| Copilot["Co-Pilot Orchestrator (backtester/agent/orchestrator.py)"]
    API -->|"Autonomous Sweeps"| Lab["Sweep Runner (backtester/agent/sweep_runner.py)"]

    Service --> Config["Pydantic Config (backtester/config.py)"]
    Config --> Engine["Backtest Engine (backtester/engine.py)"]
    Index["Index OHLCV Parquet"] --> Signal["Polars Signal Engine & Rule Parser"]
    Signal -->|"Entry Mask"| Engine
    Options["Yearly Options Parquet DB"] --> DM["Data Manager (Monthly Batch Cache)"]
    DM -->|"Day T Chain"| Engine
    Policies["Policy Sandbox (backtester/policies/)"] --> Engine
    Engine --> Portfolio["Portfolio / Trade / Leg State Machine"]
    Engine --> Metrics["Metrics Engine (Sharpe, CAGR, MaxDD)"]

    Lab --> Service
    Lab --> Stress["Crisis Shock Stress Tester"]
    Lab --> Mutator["Config Mutator & Gemini Critique"]
    Lab --> Curator["Knowledge Curator"]

    API --> Store["SQLite Experiment Store (Lineage & Runs)"]
    Curator --> KB["8-Domain Markdown/YAML Wiki (knowledge_base/)"]
    API --> KB
    DataSvc["Data Service & ThetaData Sync"] --> Index
    DataSvc --> Options
```

### Core Modules

- **Engine & Simulation (`backtester/`)**
  - [`config.py`](backtester/config.py): Pydantic v2 schemas (`BacktestConfig`, `LegConfig`, `EntryFilters`, `ExitRules`, `RollRule`) covering multi-symbol setups, `DELTA`/`OFFSET` strike selection, custom rules, rolling, margin, and Sharpe frequency.
  - [`data_manager.py`](backtester/data_manager.py) & [`data_service.py`](backtester/data_service.py): Monthly Parquet caching, Yahoo Finance OHLCV index download, TradingView CSV import, and ThetaData integration.
  - [`signal_engine.py`](backtester/signal_engine.py) & [`rule_parser.py`](backtester/rule_parser.py): Polars-based indicator computation (`sma`, `ema`, `atr`, `vix`, `vix_rank` / `iv_rank`) and safe expression evaluation.
  - [`portfolio.py`](backtester/portfolio.py) & [`engine.py`](backtester/engine.py): Chronological EOD loop (Exits & Rolls → Entries → MtM & Margin → Metrics) across multi-leg structures (Verticals, Condors, Strangles, Diagonals/LEAPs).
  - [`metrics.py`](backtester/metrics.py) & [`stress_tester.py`](backtester/stress_tester.py): Equity/drawdown curves, `DAILY`/`WEEKLY`/`MONTHLY` Sharpe, trade stats, and historical crisis shock runs (e.g. Volmageddon, COVID-19, 2022 Bear).
  - [`policies/`](backtester/policies/): Sandboxed Python policy hooks (`base.py`, `filters.py`, `sizing.py`, `adjustments.py`, `sandbox.py`).
- **AI Co-Pilot & Autonomous Research Lab (`backtester/agent/`)**
  - [`orchestrator.py`](backtester/agent/orchestrator.py) & [`gemini_client.py`](backtester/agent/gemini_client.py): Interactive Strategy Co-Pilot with bidirectional studio config suggestions.
  - [`sweep_runner.py`](backtester/agent/sweep_runner.py), [`config_mutator.py`](backtester/agent/config_mutator.py), [`models.py`](backtester/agent/models.py): Hypothesis-driven parameter/rule sweeps streamed via WebSocket with per-iteration AI critique and shock checks.
  - [`knowledge_curator.py`](backtester/agent/knowledge_curator.py) & [`context_builder.py`](backtester/agent/context_builder.py): Distills validated insights, guardrails, and dead-ends back into the wiki.
- **Persistence & Web Layer**
  - [`experiment_store.py`](backtester/experiment_store.py): SQLite storage for studio/lab runs, leaderboard queries, shock results, and hypothesis mutation lineage.
  - [`knowledge_store.py`](backtester/knowledge_store.py): Reads/writes YAML-frontmatter Markdown files in [`knowledge_base/`](knowledge_base/) and deterministically regenerates `_index.md` files.
  - [`server/main.py`](server/main.py) & [`server/auth.py`](server/auth.py): FastAPI REST/WebSocket API, Basic Auth middleware, and static serving of the built SvelteKit frontend.
  - [`frontend/`](frontend/): SvelteKit 5 + Svelte 5 + Tailwind CSS v4 (`Studio v2`, `Research Lab`, `Leaderboard`, `Knowledge Base`, `Daten & Parquet`).

---

## 📂 Project Structure

```text
.
├── backtester/
│   ├── agent/               # Co-Pilot, Sweep Runner, Config Mutator, Critique & Knowledge Curator
│   ├── policies/            # Composable Python policy base classes & AST PreFlightValidator
│   ├── api.py               # Programmatic run_backtest_service wrapper
│   ├── config.py            # Pydantic v2 configuration models
│   ├── data_manager.py      # Monthly batch Parquet options loader
│   ├── data_service.py      # Market data management, Yahoo/TradingView/ThetaData helpers
│   ├── engine.py            # EOD simulation loop & roll execution
│   ├── experiment_store.py  # SQLite persistence, leaderboard & lineage queries
│   ├── knowledge_store.py   # 8-domain Markdown/YAML wiki store & index generator
│   ├── metrics.py           # Return, drawdown, Sharpe & trade statistics
│   ├── portfolio.py         # Leg, Trade & Portfolio state machine
│   ├── rule_parser.py       # Safe indicator expression parser
│   ├── strategy_classifier.py
│   └── stress_tester.py     # Historical crisis shock stress-test runner
├── server/
│   ├── main.py              # FastAPI app, REST/WS endpoints & static frontend serving
│   └── auth.py              # HTTP Basic Auth helper
├── frontend/                # SvelteKit 5 + Tailwind v4 Web UI (Studio v2)
├── knowledge_base/          # Modular 8-domain Markdown/YAML dossiers & _index.md files
├── scripts/
│   ├── download_index_data.py
│   └── extract_underlying.py
├── tests/                   # Pytest unit & integration test suite
├── pull_thetadata.py        # ThetaData options EOD downloader
├── saved_strategies.json    # Persisted studio strategy presets
├── Dockerfile               # Multi-stage build (Node 22 frontend -> Python 3.12 FastAPI)
└── docker-compose.yml       # Dokploy/Docker Compose service definition (`web` on port 3000)
```

---

## 🚀 How to Run

### 1. Local Development (Backend + Frontend)

```bash
# 1. Python Backend (FastAPI on port 3000)
pip install -r requirements.txt
export GEMINI_API_KEY="your-key"
uvicorn server.main:app --host 0.0.0.0 --port 3000 --reload

# 2. Frontend Dev Server (in a separate terminal)
cd frontend
npm ci
npm run dev
```

Or build the static frontend so FastAPI serves everything from port `3000`:

```bash
cd frontend && npm run build
```

### 2. Docker / Dokploy Production Build

The [`Dockerfile`](Dockerfile) builds the SvelteKit frontend in Stage 1 (`node:22-alpine`) and runs FastAPI (`uvicorn server.main:app --host 0.0.0.0 --port 3000`) in Stage 2 (`python:3.12-slim`).

```bash
docker compose up --build
```

Key environment variables configured in [`docker-compose.yml`](docker-compose.yml):
- `GEMINI_API_KEY` — enables the Co-Pilot and Autonomous Research Lab
- `DB_PATH` — SQLite path (default `/app/data/experiments.db` in container)
- `BASIC_AUTH_USER` / `BASIC_AUTH_PASSWORD` — optional UI/API authentication
- `THETADATA_EMAIL` / `THETADATA_PASSWORD` — optional ThetaData sync credentials

### 3. Market Data Setup

Full daily **OHLCV** bars are required for technical indicators such as Wilder's ATR (`sma`, `ema`, `atr`):

- **Yahoo Finance OHLCV (2010+)**:
  ```bash
  python3 scripts/download_index_data.py --symbol SPX --start 2010-01-01
  # Or all configured symbols:
  python3 scripts/download_index_data.py --symbol ALL --start 2010-01-01
  ```
  Also available directly in the **Daten & Parquet** tab (*„Yahoo OHLC laden“*) or via `POST /api/data/download-index`.
- **TradingView CSV Export**: Export daily `1D` chart data as CSV and upload it in the **Daten & Parquet** tab.
- **Fallback from Options Parquets** (`underlying_last` only):
  ```bash
  python3 scripts/extract_underlying.py --options-dir historical_data/SPX/parquet --output-file historical_data/SPX/spx_index_history.parquet
  ```

### 4. Tests & Verification

```bash
# Backend test suite
PYTHONPATH=. pytest -q tests

# Frontend type-checking & production build
cd frontend && npm run check && npm run build
```
