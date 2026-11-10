# Vectorized EOD Options Backtester (MVP)

A high-performance, lightweight, pure-Python End-of-Day (EOD) options backtester. It avoids the heavy overhead of event-driven trading frameworks (like LEAN or Backtrader) by combining **Polars-vectorized signal generation** with a **custom hierarchical State Machine** for option trade routing and execution.

---

## 🎯 Vision & Core Philosophy

1. **Lightweight & Fast**: Built for EOD historical research. A full-year SPX options backtest runs in under 3 seconds.
2. **Minimal Dependencies**: Eliminates C-based technical analysis library bloat by using Polars native expressions for index filtering and indicators.
3. **Decoupled API Boundary**: The backtest engine is completely separate from any future frontends (like FastAPI or Streamlit). It runs as a programmatic service taking a JSON-serializable config and returning fully serialized metrics and logs.
4. **Reliable Accounting**: Avoids equity jumps at trade entries by properly separating portfolio cash flow (credits/debits) from net liquidation values (Mark-to-Market of open liabilities).

---

## 🏗️ Architecture & Component Design

The backtester is structured as a modular package:

```mermaid
graph TD
    Frontend[Frontend / CLI / API] -->|Config Dict / JSON| API[API Service: run_backtest_service]
    API --> Config[Pydantic Config Validation]
    Config --> Engine[Backtest Engine]
    IndexFile[Underlying Index File] --> SignalEngine[Polars Signal Engine]
    SignalEngine --> |Entry Mask| Engine
    OptionsDb[Options Parquet DB] --> DataManager[Data Manager: Monthly Batch Cache]
    DataManager --> |Day T Chain| Engine
    Engine --> Portfolio[Portfolio State Machine]
    Portfolio --> Trades[Trades & Legs]
    Engine --> Metrics[Metrics Engine]
    Metrics -->|JSON-serializable Output| API
    API -->|BacktestResult| Frontend
```

### 1. Configuration (`backtester/config.py`)
Uses **Pydantic v2** models to validate and type-safe the strategy parameters:
- `LegConfig`: Defines leg action (`BUY`/`SELL`), option type (`C`/`P`), target Delta, target DTE, and contract sizing.
- `EntryFilters`: Day-of-week entry constraints and minimum index prices.
- `ExitRules`: Combines Profit Target (% of net premium), Stop Loss (% of net premium), and DTE limits.

### 2. Data Manager (`backtester/data_manager.py`)
Handles memory-efficient options data loading:
- Caches option chains in **monthly batches** (filtering yearly Parquet files into memory only for the active month). This keeps the active RAM footprint small (under 200MB) while maintaining fast sub-millisecond daily slices.
- Automatically handles temporal type normalizations (`pl.Date`, `pl.Datetime`, and `YYYYMMDD` string/integer formats) and casts category columns (like `option_type`) to strings for compatibility.

### 3. State Management (`backtester/portfolio.py`)
Tracks positions and cash flows:
- `Leg`: Kapselt options price adjustments, cash value at entry/exit (adjusted for premium slippage), and EOD Greeks.
- `Trade`: Groups multiple legs to represent a strategy (e.g. Credit Spreads, Iron Condors). Supports independent expiration dates per leg (useful for calendars/diagonals).
- `Portfolio`: Manages cash account adjustments and tracks active/closed trades. Calculates true daily liquidation value (`Cash + sum(Leg M2M)`).

### 4. Signal Engine (`backtester/signal_engine.py`)
A Polars-driven engine that processes the separate underlying index history file:
- Sifts through the historical price series to compute technical indicators or weekdays.
- Produces a binary `EntryMask` set of dates, ensuring we only query the heavy options database on signal-hit days.

### 5. Backtest Engine (`backtester/engine.py`)
The main EOD chronological event loop:
- Iterates day-by-day over active trading days.
- **Exits First**: Updates active trade prices and evaluates exits against `ExitRules`.
- **Entries Second**: On signal days, resolves contract selection (minimizing distance to target Delta and DTE for each leg) and enters new positions.
- **Metrics Third**: Records daily portfolio equity, cash, unrealized/realized PNL, and net Greeks path.

### 6. API Service (`backtester/api.py`)
Decouples the backtester runner. It takes a Python dictionary configuration, executes the backtest, and returns a structured `BacktestResult` containing typed Pydantic sub-models.

---

## 📂 Project Structure

- [backtester/](file:///c:/Users/Paddy/git/option_backtester/backtester/)
  - [config.py](file:///c:/Users/Paddy/git/option_backtester/backtester/config.py): Configuration models.
  - [data_manager.py](file:///c:/Users/Paddy/git/option_backtester/backtester/data_manager.py): Monthly pre-caching options loader.
  - [portfolio.py](file:///c:/Users/Paddy/git/option_backtester/backtester/portfolio.py): Position & portfolio state machine.
  - [signal_engine.py](file:///c:/Users/Paddy/git/option_backtester/backtester/signal_engine.py): Vectorized signal engine.
  - [engine.py](file:///c:/Users/Paddy/git/option_backtester/backtester/engine.py): Chronological event loop.
  - [metrics.py](file:///c:/Users/Paddy/git/option_backtester/backtester/metrics.py): Drawdown, Sharpe, and trade stats calculators.
  - [api.py](file:///c:/Users/Paddy/git/option_backtester/backtester/api.py): Decoupled programmatic service wrapper.
- [scripts/](file:///c:/Users/Paddy/git/option_backtester/scripts/)
  - [extract_underlying.py](file:///c:/Users/Paddy/git/option_backtester/scripts/extract_underlying.py): Underlying index price generator.
- [tests/](file:///c:/Users/Paddy/git/option_backtester/tests/)
  - [test_portfolio.py](file:///c:/Users/Paddy/git/option_backtester/tests/test_portfolio.py): Unit tests for state machine.
  - [test_engine.py](file:///c:/Users/Paddy/git/option_backtester/tests/test_engine.py): EOD event loop integration tests with mock data.
- [run_backtest.py](file:///c:/Users/Paddy/git/option_backtester/run_backtest.py): EOD options backtester simulation CLI tool.

---

## 🚀 How to Run

### 1. Underlying Index & OHLCV Historical Data (Yahoo Finance & TradingView)

For accurate technical indicators (especially **ATR** using J. Welles Wilder's True Range formula: $TR = \max(High - Low, |High - Close_{prev}|, |Low - Close_{prev}|)$), the index dataset requires full daily **Open, High, Low, Close, Volume** bars.

#### Option A: Automatic Download via Yahoo Finance API (Free back to 2010+)
You can download and synchronize full OHLCV daily bars for `SPX` (`^GSPC`), `QQQ`, `SPY`, `VIX` (`^VIX`), and `RFR` (`^IRX`) using the built-in pure-Python utility:
```bash
# Download SPX from 2010 to present
python3 scripts/download_index_data.py --symbol SPX --start 2010-01-01

# Or download all major index tickers at once:
python3 scripts/download_index_data.py --symbol ALL --start 2010-01-01
```
* **Via Web UI**: In the **Marktdaten & Parquet Speicher** tab, simply click the **"Yahoo OHLC laden"** button.
* **Via REST API**: `POST /api/data/download-index?symbol=SPX&start_date=2010-01-01`
* **Output Location**: Saved automatically to `historical_data/SPX/spx_index_history.parquet` and `.csv`.
* **Schema**: `quote_date (Date), open (Float64), high (Float64), low (Float64), underlying_last (Float64), volume (Int64)`.

#### Option B: Export from TradingView (Paid Plans: Essential / Plus / Premium)
If you prefer TradingView's SPX data:
1. Open the **SPX** chart in TradingView.
2. Select the **1D (Daily)** timeframe.
3. Jump back to `2010-01-01` (`Alt + G`) so TradingView buffers the historical daily bars.
4. Click the top-left menu &rarr; **"Export chart data..."** (*Chart-Daten exportieren*).
5. Select format `ISO (YYYY-MM-DD)` or Unix timestamp and export as CSV.
6. In the Web UI **Marktdaten** tab, upload the CSV directly. The parser automatically detects `time`, `open`, `high`, `low`, `close` and merges it into the index parquet.

---

### 2. Extract Underlying Index from Options Parquets (Fallback)
If no external OHLC source is available, you can extract close prices directly from existing options parquets:
```bash
python scripts/extract_underlying.py --options-dir historical_data/SPX/parquet --output-file historical_data/SPX/spx_index_history.parquet
```
*Note: This extraction only contains `underlying_last`. If strategy rules use `atr(...)`, full OHLC data from Option A or B is required.*

---

### 3. Run the Unit Tests
Test state calculations, exits, and mock simulations:
```bash
python -m unittest discover tests/
```

### 3. Run a Backtest Simulation
Execute the default Bull Put Spread strategy over 2023 options data:
```bash
python run_backtest.py --start 2023-01-01 --end 2023-12-31
```
Results (daily equity curves and trade logs) will be saved in `results/` as CSV files.

---

## 📈 Future Roadmap

### Ausbaustufe 1: Dynamisches Sizing & Custom Indikatoren
- Normalizing index price distance to SMA as a multiple of Average True Range (ATR) inside `SignalEngine`.
- Sizing contracts dynamically based on the ATR normalized indicator.
- Margin-tracking (Portfolio margin models) to manage capital allocation and avoid margin calls.

### Ausbaustufe 2: Realitäts-Kalibrierung (Option-Omega-Parität)
- Simulation of execution prices based on historical Bid/Ask spreads instead of mid-prices.
- Broker commission models (fixed cost per contract).
- Single Entry Multi Exit (SEME) to allow independent, asymmetric closing of multi-leg options structures.

### Ausbaustufe 3: Skalierung & UI
- Parallel parameter sweeps (Grid/Random search) for strategy optimization.
- Streamlit web-based UI for strategy configuration and interactive equity/drawdown charting.
