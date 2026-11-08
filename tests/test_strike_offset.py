import os
import shutil
import tempfile
from datetime import date
import polars as pl
from pydantic import ValidationError

from backtester.config import BacktestConfig, LegConfig, EntryFilters, ExitRules
from backtester.api import run_backtest_service

def test_config_validation():
    # 1. Test LegConfig validation (cannot have both None)
    try:
        LegConfig(action="BUY", option_type="P", target_delta=None, strike_offset=None, target_dte=30, contracts=1)
        assert False, "Should have raised ValidationError"
    except ValidationError:
        pass
        
    # 2. Test LegConfig validation (cannot have both set)
    try:
        LegConfig(action="BUY", option_type="P", target_delta=0.15, strike_offset=-50.0, target_dte=30, contracts=1)
        assert False, "Should have raised ValidationError"
    except ValidationError:
        pass

    # 3. Test BacktestConfig validation (first leg cannot have strike_offset)
    base_config = {
        "start_date": "2023-10-02",
        "end_date": "2023-10-06",
        "initial_capital": 10000.0,
        "slippage": 0.0,
        "index_file_path": "fake_path.csv",
        "options_dir": "fake_dir",
        "legs": [
            {
                "action": "SELL",
                "option_type": "P",
                "target_delta": None,
                "strike_offset": -50.0,  # Invalid on first leg!
                "target_dte": 30,
                "contracts": 1
            }
        ],
        "entry_filters": {},
        "exit_rules": {},
        "max_margin_usage_pct": 1.0
    }
    try:
        BacktestConfig.model_validate(base_config)
        assert False, "Should have raised ValidationError"
    except ValidationError as e:
        assert "The first option leg cannot have a strike_offset" in str(e)

def test_strike_offset_execution():
    temp_dir = tempfile.mkdtemp()
    try:
        index_file = os.path.join(temp_dir, "index_history.csv")
        options_dir = os.path.join(temp_dir, "options_parquet")
        os.makedirs(options_dir, exist_ok=True)
        
        dates_list = ["2023-10-02"]
        underlyings = [4300.0]
        index_df = pl.DataFrame({
            "quote_date": dates_list,
            "underlying_last": underlyings,
            "high": [u + 10 for u in underlyings],
            "low": [u - 10 for u in underlyings]
        })
        index_df.write_csv(index_file)
        
        records = []
        q_date = date.fromisoformat("2023-10-02")
        exp_date = date.fromisoformat("2023-11-03")
        dte = (exp_date - q_date).days
        
        # Contract 1: Strike 4200 (Put)
        records.append({
            "quote_date": q_date,
            "underlying_last": 4300.0,
            "expire_date": exp_date,
            "dte": float(dte),
            "strike": 4200.0,
            "option_type": "P",
            "bid": 4.0,
            "ask": 4.2,
            "last": 4.1,
            "volume": 100,
            "implied_volatility": 0.18,
            "delta": -0.25,
            "gamma": 0.003,
            "vega": 0.10,
            "theta": -0.12,
            "rho": -0.01
        })
        
        # Contract 2: Strike 4150 (Put, 50 points offset)
        records.append({
            "quote_date": q_date,
            "underlying_last": 4300.0,
            "expire_date": exp_date,
            "dte": float(dte),
            "strike": 4150.0,
            "option_type": "P",
            "bid": 2.0,
            "ask": 2.2,
            "last": 2.1,
            "volume": 100,
            "implied_volatility": 0.19,
            "delta": -0.12,
            "gamma": 0.002,
            "vega": 0.08,
            "theta": -0.09,
            "rho": -0.005
        })
        
        options_df = pl.DataFrame(records)
        options_df.write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))
        
        config_dict = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-02",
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
                },
                {
                    "action": "BUY",
                    "option_type": "P",
                    "target_delta": None,
                    "strike_offset": -50.0,  # 50 points below Leg 1 strike
                    "target_dte": 30,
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
            "max_margin_usage_pct": 1.0
        }
        
        from backtester.engine import BacktestEngine
        config = BacktestConfig.model_validate(config_dict)
        engine = BacktestEngine(config)
        daily_records, closed_trades = engine.run()
        
        assert len(engine.portfolio.active_trades) == 1
        t = engine.portfolio.active_trades[0]
        assert len(t.legs) == 2
        assert t.legs[0].strike == 4200.0
        assert t.legs[1].strike == 4150.0  # Leg 2 strike must be exactly 4150 (offset -50 from 4200)
        assert t.legs[0].expire_date == t.legs[1].expire_date  # Same expiration date
        
    finally:
        shutil.rmtree(temp_dir)
