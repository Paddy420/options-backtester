import os
import shutil
import tempfile
from datetime import date, timedelta
import polars as pl
from backtester.config import BacktestConfig, LegConfig, EntryFilters, ExitRules
from backtester.engine import BacktestEngine
from backtester.api import run_backtest_service
from backtester.rule_parser import parse_and_rewrite_rule
from backtester.signal_engine import SignalEngine

def test_rule_parser():
    # Test simple sma parsing
    pl_expr, py_expr, ind = parse_and_rewrite_rule("close > sma(50)")
    assert pl_expr == "pl.col('underlying_last') > pl.col('sma_50')"
    assert py_expr == "underlying_last > sma_50"
    assert ind == {"sma_vix3m": [], "ema_vix3m": [], "sma_vix": [], "ema_vix": [], "sma": [50], "ema": [], "atr": []}

    # Test complex formula parsing
    pl_expr, py_expr, ind = parse_and_rewrite_rule("(price - ema(21)) / atr(14) > 1.5")
    assert pl_expr == "(pl.col('underlying_last') - pl.col('ema_21')) / pl.col('atr_14') > 1.5"
    assert py_expr == "(underlying_last - ema_21) / atr_14 > 1.5"
    assert ind == {"sma_vix3m": [], "ema_vix3m": [], "sma_vix": [], "ema_vix": [], "sma": [], "ema": [21], "atr": [14]}

    # Test VIX parsing
    pl_expr, py_expr, ind = parse_and_rewrite_rule("VIX > 15")
    assert pl_expr == "pl.col('vix') > 15"
    assert py_expr == "vix > 15"
    
    pl_expr, py_expr, ind = parse_and_rewrite_rule("vix <= 20")
    assert pl_expr == "pl.col('vix') <= 20"
    assert py_expr == "vix <= 20"

    # Test decimal comma normalization (European notation)
    pl_expr, py_expr, ind = parse_and_rewrite_rule("(price-ema(10))/atr(14)<1,5")
    assert pl_expr == "(pl.col('underlying_last') - pl.col('ema_10')) / pl.col('atr_14') < 1.5"
    assert py_expr == "(underlying_last-ema_10)/atr_14<1.5"

    # Test vix_rank and iv_rank alias parsing
    pl_expr, py_expr, ind = parse_and_rewrite_rule("vix_rank > 0.5")
    assert pl_expr == "pl.col('vix_rank') > 0.5"
    assert py_expr == "vix_rank > 0.5"

    # Test logical 'not' negation parsing
    pl_expr, py_expr, ind = parse_and_rewrite_rule("not (close > sma(50))")
    assert pl_expr == "~(pl.col('underlying_last') > pl.col('sma_50'))"
    assert py_expr == "not (underlying_last > sma_50)"

    pl_expr, py_expr, ind = parse_and_rewrite_rule("IV_Rank <= 0.7")
    assert pl_expr == "pl.col('vix_rank') <= 0.7"
    assert py_expr == "vix_rank <= 0.7"

    # Test VIX indicators parsing
    pl_expr, py_expr, ind = parse_and_rewrite_rule("vix < sma_vix(20)")
    assert pl_expr == "pl.col('vix') < pl.col('sma_vix_20')"
    assert py_expr == "vix < sma_vix_20"
    assert ind["sma_vix"] == [20]

def test_custom_indicators_and_signals():
    # Test dynamic indicator precalculation and VIX joining
    temp_dir = tempfile.mkdtemp()
    try:
        os.makedirs(os.path.join(temp_dir, "SPX"), exist_ok=True)
        os.makedirs(os.path.join(temp_dir, "VIX"), exist_ok=True)
        
        index_file = os.path.join(temp_dir, "SPX", "spx_index_history.csv")
        vix_file = os.path.join(temp_dir, "VIX", "vix_index_history.csv")
        
        # Write 260 days of mock index data to have enough data for vix_rank (252 day window)
        dates = [date(2023, 1, 1) + timedelta(days=i) for i in range(260)]
        prices = [float(4000 + i * 5) for i in range(260)] # steadily rising price
        highs = [p + 10.0 for p in prices]
        lows = [p - 10.0 for p in prices]
        
        index_df = pl.DataFrame({
            "quote_date": [d.strftime("%Y-%m-%d") for d in dates],
            "underlying_last": prices,
            "high": highs,
            "low": lows
        })
        index_df.write_csv(index_file)
        
        # Write VIX data: VIX is 14.0 for all days except the last day where it is 18.0
        vix_values = [14.0] * 259 + [18.0]
        vix_df = pl.DataFrame({
            "quote_date": [d.strftime("%Y-%m-%d") for d in dates],
            "vix": vix_values
        })
        vix_df.write_csv(vix_file)
        
        filters = EntryFilters(
            custom_entry_rules=[
                "close > sma(50)", 
                "(price - ema(10)) / atr(14) > 0.0", 
                "iv_rank > 0.50",
                "vix > sma_vix(10)"
            ]
        )
        engine = SignalEngine(index_file, filters)
        df_ind = engine.precalculate_indicators(filters.custom_entry_rules)
        
        # Verify columns exist
        assert "sma_50" in df_ind.columns
        assert "ema_10" in df_ind.columns
        assert "atr_14" in df_ind.columns
        assert "vix" in df_ind.columns
        assert "vix_rank" in df_ind.columns
        assert "sma_vix_10" in df_ind.columns
        
        # Generate entry signals
        signals = engine.generate_entry_signals()
        # Only the last date should be triggered because of the "iv_rank > 0.50" and "vix > sma_vix(10)" rules
        assert len(signals) == 1
        assert dates[-1] in signals
        
    finally:
        shutil.rmtree(temp_dir)

def test_custom_exit_rules():
    # We want to test a trade that exits because of a custom exit rule, e.g. pnl >= 100
    temp_dir = tempfile.mkdtemp()
    try:
        index_file = os.path.join(temp_dir, "index_history.csv")
        options_dir = os.path.join(temp_dir, "options_parquet")
        os.makedirs(options_dir, exist_ok=True)
        
        # 5 days
        dates_list = ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"]
        underlyings = [4300.0, 4280.0, 4310.0, 4320.0, 4350.0]
        # To make SMA/EMA/ATR calculation succeed, we need high/low columns
        index_df = pl.DataFrame({
            "quote_date": dates_list,
            "underlying_last": underlyings,
            "high": [u + 10 for u in underlyings],
            "low": [u - 10 for u in underlyings]
        })
        index_df.write_csv(index_file)
        
        # Create options contracts for these days
        records = []
        expire_date = "2023-11-03"
        for i, dt_str in enumerate(dates_list):
            q_date = date.fromisoformat(dt_str)
            exp_date = date.fromisoformat(expire_date)
            dte = (exp_date - q_date).days
            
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
        options_df.write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))
        
        # We will configure a custom exit rule that triggers on Oct 4:
        # Oct 02: Entry at 4.10 (+410.0 credit)
        # Oct 03: Put price = 5.10 (PnL = -100)
        # Oct 04: Put price = 3.10 (PnL = +100)
        # Let's say we have an exit rule: pnl >= 90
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
                "weekdays": [0]
            },
            "exit_rules": {
                "profit_target_pct": None,
                "stop_loss_pct": None,
                "dte_limit": None,
                "custom_exit_rules": [
                    "pnl >= 90"
                ]
            },
            "max_margin_usage_pct": 10.0
        }
        
        res = run_backtest_service(config_dict)
        assert len(res.trades) == 1
        t = res.trades[0]
        # Verify it closed on Oct 4 exactly when PnL reached 90
        assert t.exit_date == date(2023, 10, 4)
        assert t.exit_reason == "Custom Rule: pnl >= 90"
        
    finally:
        shutil.rmtree(temp_dir)


def test_custom_rules_delta_and_loss():
    # We want to test a trade that exits because of a custom exit rule referencing delta and loss_pct
    temp_dir = tempfile.mkdtemp()
    try:
        index_file = os.path.join(temp_dir, "index_history.csv")
        options_dir = os.path.join(temp_dir, "options_parquet")
        os.makedirs(options_dir, exist_ok=True)
        
        # 5 days
        dates_list = ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"]
        underlyings = [4300.0, 4280.0, 4310.0, 4320.0, 4350.0]
        index_df = pl.DataFrame({
            "quote_date": dates_list,
            "underlying_last": underlyings,
            "high": [u + 10 for u in underlyings],
            "low": [u - 10 for u in underlyings]
        })
        index_df.write_csv(index_file)
        
        # Create options contracts:
        # Oct 02: delta = -0.20
        # Oct 03: delta = -0.32, loss = 100 / 410 = 24.4%
        records = []
        expire_date = "2023-11-03"
        for i, dt_str in enumerate(dates_list):
            q_date = date.fromisoformat(dt_str)
            exp_date = date.fromisoformat(expire_date)
            dte = (exp_date - q_date).days
            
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
                "delta": [-0.20, -0.32, -0.20, -0.15, -0.10][i],
                "gamma": 0.003,
                "vega": 0.10,
                "theta": -0.12,
                "rho": -0.01
            })
            
        options_df = pl.DataFrame(records)
        options_df.write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))
        
        # Custom rule: trigger when delta >= 0.30 and loss_pct > 20.0 (triggers on Oct 3!)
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
                    "target_delta": 0.20,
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
                "dte_limit": None,
                "custom_exit_rules": [
                    "delta >= 0.30 and loss_pct > 20"
                ]
            },
            "max_margin_usage_pct": 10.0
        }
        
        res = run_backtest_service(config_dict)
        assert len(res.trades) == 1
        t = res.trades[0]
        # Verify it closed on Oct 3 exactly
        assert t.exit_date == date(2023, 10, 3)
        assert t.exit_reason == "Custom Rule: delta >= 0.30 and loss_pct > 20"
        
    finally:
        shutil.rmtree(temp_dir)


def test_rule_ast_security_validation():
    import pytest
    from backtester.rule_parser import validate_rule_ast

    # Safe expressions should pass
    parse_and_rewrite_rule("abs(price - sma(50)) / atr(14) <= 2.5 and vix < 30")
    validate_rule_ast("max(delta, 0.1) < 0.35")

    # Unsafe expressions must raise ValueError
    for unsafe_rule in [
        "().__class__.__mro__",
        "price.__class__",
        "__import__('os').system('echo pwned')",
        "eval('1+1')",
        "[x for x in (1, 2)]",
        "(lambda: 1)() > 0",
        "_secret > 1",
    ]:
        with pytest.raises(ValueError):
            parse_and_rewrite_rule(unsafe_rule)


def test_vix_auto_download_when_missing():
    import pytest
    from unittest.mock import patch

    temp_dir = tempfile.mkdtemp()
    try:
        spx_dir = os.path.join(temp_dir, "SPX")
        os.makedirs(spx_dir, exist_ok=True)
        index_file = os.path.join(spx_dir, "spx_index_history.csv")

        dates = [date(2023, 1, 2) + timedelta(days=i) for i in range(5)]
        pl.DataFrame({
            "quote_date": dates,
            "underlying_last": [4000.0 + i * 10 for i in range(5)],
        }).write_csv(index_file)

        def fake_download(self, symbol="SPX", start_date="2010-01-01"):
            assert symbol == "VIX"
            vix_dir = os.path.join(temp_dir, "VIX")
            os.makedirs(vix_dir, exist_ok=True)
            pl.DataFrame({
                "quote_date": dates,
                "underlying_last": [18.0, 19.0, 20.0, 21.0, 22.0],
            }).write_parquet(os.path.join(vix_dir, "vix_index_history.parquet"))
            return {"status": "ok"}

        filters = EntryFilters(custom_entry_rules=["vix < 21"])
        se = SignalEngine(index_file, filters)
        with patch("backtester.data_service.DataService.download_index_from_yahoo", fake_download):
            signals = se.generate_entry_signals()

        assert signals == {date(2023, 1, 2), date(2023, 1, 3), date(2023, 1, 4)}

        # If VIX is still missing after failed download, raise a clear ValueError
        temp_dir_fail = tempfile.mkdtemp()
        try:
            spx_dir_fail = os.path.join(temp_dir_fail, "SPX")
            os.makedirs(spx_dir_fail, exist_ok=True)
            index_file_fail = os.path.join(spx_dir_fail, "spx_index_history.csv")
            pl.DataFrame({
                "quote_date": dates,
                "underlying_last": [4000.0] * 5,
            }).write_csv(index_file_fail)

            se_fail = SignalEngine(index_file_fail, EntryFilters(custom_entry_rules=["vix < 21"]))
            with patch("backtester.data_service.DataService.download_index_from_yahoo", side_effect=RuntimeError("offline")):
                with pytest.raises(ValueError, match="VIX-Daten fehlen"):
                    se_fail.generate_entry_signals()
        finally:
            shutil.rmtree(temp_dir_fail)
    finally:
        shutil.rmtree(temp_dir)



