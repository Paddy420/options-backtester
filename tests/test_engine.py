import os
import shutil
import tempfile
from datetime import date
import polars as pl
from backtester.config import BacktestConfig, LegConfig, EntryFilters, ExitRules
from backtester.engine import BacktestEngine
from backtester.api import run_backtest_service

def test_backtest_engine_integration():
    # Create a temporary directory for test data
    temp_dir = tempfile.mkdtemp()
    try:
        index_file = os.path.join(temp_dir, "index_history.csv")
        options_dir = os.path.join(temp_dir, "options_parquet")
        os.makedirs(options_dir, exist_ok=True)
        
        # 1. Create Mock Index Data (5 days, SPX around 4300)
        # Weekdays: Oct 2 is Mon (0), Oct 3 is Tue (1), Oct 4 is Wed (2), Oct 5 is Thu (3), Oct 6 is Fri (4)
        index_df = pl.DataFrame({
            "quote_date": [
                "2023-10-02",
                "2023-10-03",
                "2023-10-04",
                "2023-10-05",
                "2023-10-06"
            ],
            "underlying_last": [4300.0, 4280.0, 4310.0, 4320.0, 4350.0]
        })
        index_df.write_csv(index_file)
        
        # 2. Create Mock Options Data
        # We will create standard Call/Put options for each day.
        # Target DTE: 30 days -> Expiration date: Nov 3 (2023-11-03)
        # For simple matching, we'll provide option contracts for expiration 2023-11-03.
        # Strikes: 4200 (Put), 4400 (Call)
        # Bid/Ask prices will decrease for short positions (time decay/market movement)
        
        records = []
        dates_list = ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"]
        underlyings = [4300.0, 4280.0, 4310.0, 4320.0, 4350.0]
        
        # We'll mock:
        # Oct 02: Entry. Call 4400 delta=0.30, Put 4200 delta=-0.25
        # Bid/Ask for Call: Oct 02: 5.00/5.20, Oct 03: 4.00/4.20, Oct 04: 6.00/6.20, Oct 05: 8.00/8.20, Oct 06: 12.00/12.20
        # Bid/Ask for Put:  Oct 02: 4.00/4.20, Oct 03: 5.00/5.20, Oct 04: 3.00/3.20, Oct 05: 2.00/2.20, Oct 06: 1.00/1.20
        
        expire_date = "2023-11-03"
        for i, dt_str in enumerate(dates_list):
            q_date = date.fromisoformat(dt_str)
            exp_date = date.fromisoformat(expire_date)
            dte = (exp_date - q_date).days
            
            # Call option
            records.append({
                "quote_date": q_date,
                "underlying_last": underlyings[i],
                "expire_date": exp_date,
                "dte": float(dte),
                "strike": 4400.0,
                "option_type": "C",
                "bid": [5.0, 4.0, 6.0, 8.0, 12.0][i],
                "ask": [5.2, 4.2, 6.2, 8.2, 12.2][i],
                "last": [5.1, 4.1, 6.1, 8.1, 12.1][i],
                "volume": 100,
                "implied_volatility": 0.15,
                "delta": 0.30,
                "gamma": 0.002,
                "vega": 0.12,
                "theta": -0.15,
                "rho": 0.01
            })
            # Put option
            records.append({
                "quote_date": q_date,
                "underlying_last": underlyings[i],
                "expire_date": exp_date,
                "dte": float(dte),
                "strike": 4200.0,
                "option_type": "P",
                "bid": [4.0, 5.0, 3.0, 2.0, 1.0][i],
                "ask": [4.2, 5.2, 3.2, 2.2, 1.2][i],
                "last": [4.1, 5.1, 3.1, 2.1, 1.1][i],
                "volume": 100,
                "implied_volatility": 0.18,
                "delta": -0.25,
                "gamma": 0.003,
                "vega": 0.10,
                "theta": -0.12,
                "rho": -0.01
            })
            
        options_df = pl.DataFrame(records)
        # Write to spx_eod_2023.parquet
        options_df.write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

        # 3. Formulate Config: Sell a Put spread or sell a single Put on Monday (Oct 2)
        # Entry Filter: Monday only (Oct 2 is Monday, weekday=0)
        # Leg Construction: Sell 1 Put (target delta 0.25, DTE 30)
        # Exit Rules: Profit target 50%, Stop loss 100%, DTE limit 25 days (since Oct 6 has DTE 28, it won't hit DTE exit, but let's test profit target)
        
        config_dict = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-06",
            "initial_capital": 10000.0,
            "slippage": 0.0, # 0 slippage to make checks exact
            "index_file_path": index_file,
            "options_dir": options_dir,
            "legs": [
                {
                    "action": "SELL",
                    "option_type": "P",
                    "target_delta": 0.25,
                    "target_dte": 30,
                    "contracts": 1
                }
            ],
            "entry_filters": {
                "weekdays": [0] # Monday only
            },
            "exit_rules": {
                "profit_target_pct": 0.50, # 50% profit target
                "stop_loss_pct": 2.00,
                "dte_limit": 10
            },
            "max_margin_usage_pct": 10.0
        }
        
        # 4. Run Backtest Service
        res = run_backtest_service(config_dict)
        
        # 5. Assertions
        # Entered trade on Monday (Oct 2)
        # Short Put entry price = (4.00 + 4.20) / 2 = 4.10. Received = +410.0
        # On Tuesday (Oct 3): Put price = 5.10 (PnL = -100) -> Hold
        # On Wednesday (Oct 4): Put price = 3.10 (PnL = +100) -> Hold
        # On Thursday (Oct 5): Put price = 2.10 (PnL = +200 -> 200/410 = 48.7% -> Hold)
        # On Friday (Oct 6): Put price = 1.10 (PnL = +300 -> 300/410 = 73.1% -> Exits due to profit target > 50%)
        
        assert len(res.trades) == 1
        t = res.trades[0]
        assert t.entry_date == date(2023, 10, 2)
        assert t.exit_date == date(2023, 10, 6)
        assert t.status == "CLOSED"
        assert abs(t.pnl - 300.0) < 1e-6
        
        # Verify daily records length (5 days)
        assert len(res.daily_records) == 5
        # Verify underlying_last is recorded for each day
        expected_underlyings = [4300.0, 4280.0, 4310.0, 4320.0, 4350.0]
        for idx, rec in enumerate(res.daily_records):
            assert rec.underlying_last == expected_underlyings[idx]
        assert abs(res.daily_records[-1].equity - 10300.0) < 1e-6
        assert abs(res.metrics.final_equity - 10300.0) < 1e-6
        assert abs(res.metrics.total_return_pct - 3.0) < 1e-6
        assert res.trade_metrics.total_trades == 1
        assert res.trade_metrics.win_rate_pct == 100.0
        
        # Test capital at risk metrics
        assert res.metrics.return_on_capital_at_risk_pct is not None
        assert res.metrics.sharpe_ratio_on_capital_at_risk is not None
        assert res.metrics.max_drawdown_on_capital_at_risk_pct is not None
        
        # Verify correct scaling by max_margin_usage_pct = 10.0
        # total_return_pct = 3.0 -> return_on_car = 3.0 / 10.0 = 0.3%
        assert abs(res.metrics.return_on_capital_at_risk_pct - 0.3) < 1e-6
        # max_dd_pct = -1.0% -> max_dd_car = -1.0 / 10.0 = -0.1%
        assert abs(res.metrics.max_drawdown_on_capital_at_risk_pct - (-0.1)) < 1e-6
        
    finally:
        shutil.rmtree(temp_dir)

def test_rfr_cash_interest():
    temp_dir = tempfile.mkdtemp()
    try:
        os.makedirs(os.path.join(temp_dir, "SPX"), exist_ok=True)
        os.makedirs(os.path.join(temp_dir, "RFR"), exist_ok=True)
        
        index_file = os.path.join(temp_dir, "SPX", "spx_index_history.csv")
        rfr_file = os.path.join(temp_dir, "RFR", "rfr_index_history.csv")
        options_dir = os.path.join(temp_dir, "options_parquet")
        os.makedirs(options_dir, exist_ok=True)
        
        # 5 days
        dates_list = ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"]
        
        index_df = pl.DataFrame({
            "quote_date": dates_list,
            "underlying_last": [4300.0] * 5
        })
        index_df.write_csv(index_file)
        
        # Write RFR data: 10% interest rate
        rfr_df = pl.DataFrame({
            "quote_date": dates_list,
            "rfr": [0.10] * 5
        })
        rfr_df.write_csv(rfr_file)
        
        # Write mock option data so options loading doesn't fail
        records = []
        for dt_str in dates_list:
            records.append({
                "quote_date": date.fromisoformat(dt_str),
                "underlying_last": 4300.0,
                "expire_date": date(2023, 11, 3),
                "dte": 30.0,
                "strike": 4200.0,
                "option_type": "P",
                "bid": 1.0,
                "ask": 1.2,
                "last": 1.1,
                "volume": 100,
                "implied_volatility": 0.18,
                "delta": -0.25,
                "gamma": 0.0,
                "vega": 0.0,
                "theta": 0.0,
                "rho": 0.0
            })
        options_df = pl.DataFrame(records)
        options_df.write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))
        
        # Backtest Config: earn_interest=True, but weekdays=[5] (Saturday) so no trades entered
        config_dict = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-06",
            "initial_capital": 10000.0,
            "slippage": 0.0,
            "index_file_path": index_file,
            "options_dir": options_dir,
            "legs": [
                {
                    "action": "SELL",
                    "option_type": "P",
                    "target_delta": 0.25,
                    "target_dte": 30,
                    "contracts": 1
                }
            ],
            "entry_filters": {
                "weekdays": [5] # Saturday (no entry)
            },
            "exit_rules": {
                "profit_target_pct": 0.50,
                "stop_loss_pct": 2.00,
                "dte_limit": 10
            },
            "max_margin_usage_pct": 10.0,
            "earn_interest": True,
            "sharpe_frequency": "DAILY"
        }
        
        res = run_backtest_service(config_dict)
        
        # Verify no trades entered
        assert len(res.trades) == 0
        
        # Cash should have grown from 10000.0 to approx 10010.96
        # Day 2 (Oct 3): 10000.0 * 0.10 * (1/365) = 2.7397 interest -> 10002.7397
        # Day 3 (Oct 4): 10002.7397 * 0.10 * (1/365) = 2.7405 interest -> 10005.4802
        # Day 4 (Oct 5): 10005.4802 * 0.10 * (1/365) = 2.7412 interest -> 10008.2214
        # Day 5 (Oct 6): 10008.2214 * 0.10 * (1/365) = 2.7420 interest -> 10010.9634
        final_cash = res.daily_records[-1].cash
        assert abs(final_cash - 10010.9634) < 1e-2
        
        # Verify daily records recorded RFR of 0.10
        for rec in res.daily_records:
            assert abs(rec.rfr - 0.10) < 1e-6
            
    finally:
        shutil.rmtree(temp_dir)


def test_hard_expiration_settlement():
    temp_dir = tempfile.mkdtemp()
    try:
        index_file = os.path.join(temp_dir, "index_history.csv")
        options_dir = os.path.join(temp_dir, "options_parquet")
        os.makedirs(options_dir, exist_ok=True)
        
        # 1. Mock index data
        index_df = pl.DataFrame({
            "quote_date": ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"],
            "underlying_last": [4300.0, 4280.0, 4310.0, 4320.0, 4350.0]
        })
        index_df.write_csv(index_file)
        
        # 2. Mock options data: expiring on 2023-10-06 (Friday)
        # Sell 4300 Call on Monday (Oct 2), expire on Friday (Oct 6)
        # On Friday (Oct 6), underlying is 4350.0. The Call strike is 4300.0, so it expires ITM by 50.0 pts.
        # Short Call payoff = -50.0 * 100 * 1 = -$5000 (plus initial premium received).
        records = []
        dates_list = ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"]
        underlyings = [4300.0, 4280.0, 4310.0, 4320.0, 4350.0]
        expire_date = "2023-10-06"
        
        # Call option bids/asks (Oct 2: entry at 15.00, Oct 6: not in option chain or doesn't matter since we settle at intrinsic)
        for i, dt_str in enumerate(dates_list):
            q_date = date.fromisoformat(dt_str)
            exp_date = date.fromisoformat(expire_date)
            dte = (exp_date - q_date).days
            
            records.append({
                "quote_date": q_date,
                "underlying_last": underlyings[i],
                "expire_date": exp_date,
                "dte": float(dte),
                "strike": 4300.0,
                "option_type": "C",
                "bid": 14.9,
                "ask": 15.1,
                "last": 15.0,
                "volume": 100,
                "implied_volatility": 0.15,
                "delta": 0.50,
                "gamma": 0.002,
                "vega": 0.12,
                "theta": -0.15,
                "rho": 0.01
            })
            
        options_df = pl.DataFrame(records)
        options_df.write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))
        
        # Config: No DTE exit rule (dte_limit = None), no profit target or stop loss
        config_dict = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-06",
            "initial_capital": 10000.0,
            "slippage": 0.10, # positive slippage to verify it's NOT applied at expiration
            "index_file_path": index_file,
            "options_dir": options_dir,
            "legs": [
                {
                    "action": "SELL",
                    "option_type": "C",
                    "target_delta": 0.50,
                    "target_dte": 4,
                    "contracts": 1
                }
            ],
            "entry_filters": {
                "weekdays": [0]
            },
            "exit_rules": {
                "profit_target_pct": None,
                "stop_loss_pct": None,
                "dte_limit": None
            },
            "max_margin_usage_pct": 99.0
        }
        
        res = run_backtest_service(config_dict)
        
        # Assertions
        assert len(res.trades) == 1
        t = res.trades[0]
        assert t.entry_date == date(2023, 10, 2)
        assert t.exit_date == date(2023, 10, 6)
        assert t.status == "CLOSED"
        assert t.exit_reason == "Expiration"
        
        # Check payoff/PnL:
        # Entry price: mid is 15.0. Sell leg entry price with 0.10 slippage is 15.0 - 0.10 = 14.90.
        # Initial premium received = 14.90 * 100 * 1 = +$1490.
        # Settlement: underlying on Oct 6 is 4350. Strike is 4300.
        # Intrinsic value = 4350 - 4300 = 50.0.
        # Payoff for short call at settlement = -50.0 * 100 * 1 = -$5000 (0 slippage on expiration).
        # Total PnL = +1490 - 5000 = -$3510.
        assert abs(t.pnl - (-3510.0)) < 1e-6
        assert abs(res.metrics.final_equity - 6490.0) < 1e-6
        
    finally:
        shutil.rmtree(temp_dir)


def test_missing_options_data_raises_file_not_found():
    """BacktestEngine.run() must raise FileNotFoundError when no options parquet files exist for any trading day."""
    import pytest

    temp_dir = tempfile.mkdtemp()
    try:
        index_df = pl.DataFrame({
            "quote_date": [date(2023, 10, 2), date(2023, 10, 3)],
            "underlying_last": [430.0, 431.0],
        })
        index_file = os.path.join(temp_dir, "spy_index.parquet")
        index_df.write_parquet(index_file)

        empty_options_dir = os.path.join(temp_dir, "options_parquet")
        os.makedirs(empty_options_dir, exist_ok=True)

        config_dict = {
            "symbol": "SPY",
            "start_date": "2023-10-02",
            "end_date": "2023-10-03",
            "initial_capital": 10000.0,
            "slippage": 0.05,
            "index_file_path": index_file,
            "options_dir": empty_options_dir,
            "legs": [
                {
                    "action": "BUY",
                    "option_type": "C",
                    "target_delta": 0.75,
                    "target_dte": 210,
                    "contracts": 1,
                }
            ],
        }

        with pytest.raises(FileNotFoundError, match="SPY"):
            run_backtest_service(config_dict)
    finally:
        shutil.rmtree(temp_dir)


