import time
import os
import tempfile
from datetime import date, timedelta
import polars as pl
from backtester.config import BacktestConfig, LegConfig, EntryFilters, ExitRules
from backtester.engine import BacktestEngine

def test_backtest_engine_perf():
    # Setup mock data for 250 trading days
    temp_dir = tempfile.mkdtemp()
    index_file = os.path.join(temp_dir, "index_history.parquet")
    options_dir = os.path.join(temp_dir, "options_parquet")
    os.makedirs(options_dir, exist_ok=True)

    trading_days = 250
    start_dt = date(2023, 1, 2)
    dates = []
    curr = start_dt
    while len(dates) < trading_days:
        if curr.weekday() < 5:
            dates.append(curr)
        curr += timedelta(days=1)

    # Index df
    df_index = pl.DataFrame({
        "quote_date": dates,
        "underlying_last": [4300.0 + (i % 20) * 5.0 for i in range(trading_days)]
    })
    df_index.write_parquet(index_file)

    # Options df: 2000 options per day
    records = []
    for d in dates:
        spot = 4300.0
        for exp_offset in [15, 30, 45, 60]:
            exp_date = d + timedelta(days=exp_offset)
            for strike_offset in [-100, -50, 0, 50, 100]:
                # Put
                records.append({
                    "quote_date": d,
                    "expire_date": exp_date,
                    "strike": spot + strike_offset,
                    "option_type": "P",
                    "bid": 4.0,
                    "ask": 4.5,
                    "last": 4.25,
                    "delta": -0.20 if strike_offset == -50 else (-0.35 if strike_offset == 0 else -0.10),
                    "gamma": 0.002,
                    "theta": -0.10,
                    "vega": 0.08,
                    "implied_volatility": 0.18,
                    "underlying_last": spot
                })
                # Call
                records.append({
                    "quote_date": d,
                    "expire_date": exp_date,
                    "strike": spot + strike_offset,
                    "option_type": "C",
                    "bid": 4.0,
                    "ask": 4.5,
                    "last": 4.25,
                    "delta": 0.20 if strike_offset == 50 else (0.35 if strike_offset == 0 else 0.10),
                    "gamma": 0.002,
                    "theta": -0.10,
                    "vega": 0.08,
                    "implied_volatility": 0.18,
                    "underlying_last": spot
                })

    df_opts = pl.DataFrame(records)
    df_opts.write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

    config = BacktestConfig(
        start_date=dates[0],
        end_date=dates[-1],
        initial_capital=100000.0,
        slippage=0.05,
        index_file_path=index_file,
        options_dir=options_dir,
        legs=[
            LegConfig(action="SELL", option_type="P", target_delta=0.20, target_dte=45, contracts=1)
        ],
        entry_filters=EntryFilters(weekdays=[0, 2, 4]),
        exit_rules=ExitRules(profit_target_pct=0.50, stop_loss_pct=1.00, dte_limit=5)
    )

    t0 = time.time()
    engine = BacktestEngine(config)
    daily_records, closed_trades = engine.run()
    elapsed = time.time() - t0

    assert len(daily_records) == trading_days
    assert len(closed_trades) > 0
    print(f"\nCompleted 250 trading days in {elapsed:.3f}s with {len(closed_trades)} closed trades!")
