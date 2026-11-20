from datetime import date, timedelta
import polars as pl

from backtester.config import EntryFilters
from backtester.metrics import compact_daily_series, evaluate_custom_regime_on_series
from backtester.policies.sandbox import PreFlightValidator
from backtester.rule_parser import parse_and_rewrite_rule
from backtester.signal_engine import SignalEngine


def test_rule_parser_vix3m_and_vix_ratio():
    pl_expr, py_expr, ind = parse_and_rewrite_rule("VIX / VIX3M < 1.0 and VIX_RATIO < 0.95")
    assert "pl.col('vix')" in pl_expr
    assert "pl.col('vix3m')" in pl_expr
    assert "pl.col('vix_ratio')" in pl_expr
    assert "vix / vix3m < 1.0" in py_expr
    assert "vix_ratio < 0.95" in py_expr

    pl_expr2, py_expr2, ind2 = parse_and_rewrite_rule("vix3m < sma_vix3m(20) and ema_vix3m(10) > 15")
    assert ind2["sma_vix3m"] == [20]
    assert ind2["ema_vix3m"] == [10]
    assert ind2["sma_vix"] == []
    assert ind2["sma"] == []
    assert "pl.col('sma_vix3m_20')" in pl_expr2
    assert "pl.col('ema_vix3m_10')" in pl_expr2
    assert "sma_vix3m_20" in py_expr2
    assert "ema_vix3m_10" in py_expr2


def test_signal_engine_merges_vix3m_and_computes_ratio(tmp_path):
    spx_dir = tmp_path / "SPX"
    vix_dir = tmp_path / "VIX"
    vix3m_dir = tmp_path / "VIX3M"
    spx_dir.mkdir()
    vix_dir.mkdir()
    vix3m_dir.mkdir()

    dates = [date(2024, 1, 2) + timedelta(days=i) for i in range(5)]
    pl.DataFrame({
        "quote_date": dates,
        "underlying_last": [4700.0, 4710.0, 4720.0, 4730.0, 4740.0],
    }).write_parquet(spx_dir / "spx_index_history.parquet")

    # Days 0,1,2 in contango (vix < vix3m); days 3,4 in backwardation (vix > vix3m)
    pl.DataFrame({
        "quote_date": dates,
        "underlying_last": [14.0, 15.0, 18.0, 26.0, 28.0],
    }).write_parquet(vix_dir / "vix_index_history.parquet")

    pl.DataFrame({
        "quote_date": dates,
        "underlying_last": [16.0, 17.0, 20.0, 24.0, 25.0],
    }).write_parquet(vix3m_dir / "vix3m_index_history.parquet")

    filters = EntryFilters(custom_entry_rules=["vix_ratio < 1.0", "vix3m <= 20", "sma_vix3m(2) > 0"])
    se = SignalEngine(str(spx_dir / "spx_index_history.parquet"), filters)
    df = se.precalculate_indicators(filters.custom_entry_rules)

    assert "vix3m" in df.columns
    assert "vix_ratio" in df.columns
    assert "sma_vix3m_2" in df.columns

    ratios = df["vix_ratio"].to_list()
    assert abs(ratios[0] - (14.0 / 16.0)) < 1e-6
    assert abs(ratios[3] - (26.0 / 24.0)) < 1e-6

    signals = se.generate_entry_signals()
    # Day 0 has null sma_vix3m(2), Days 1 & 2 match vix_ratio < 1.0 & vix3m <= 20
    assert signals == {dates[1], dates[2]}


def test_metrics_compact_and_custom_regime_vix3m():
    daily_records = [
        {"date": date(2024, 1, 2), "equity": 100000.0, "underlying_last": 4700.0, "vix": 15.0, "vix3m": 18.0, "rfr": 0.0, "active_trades_count": 1},
        {"date": date(2024, 1, 3), "equity": 101000.0, "underlying_last": 4720.0, "vix": 16.0, "vix3m": 19.0, "rfr": 0.0, "active_trades_count": 1},
        {"date": date(2024, 1, 4), "equity": 99000.0, "underlying_last": 4650.0, "vix": 25.0, "vix3m": 22.0, "rfr": 0.0, "active_trades_count": 1},
        {"date": date(2024, 1, 5), "equity": 98000.0, "underlying_last": 4600.0, "vix": 28.0, "vix3m": 24.0, "rfr": 0.0, "active_trades_count": 1},
    ]
    series = compact_daily_series(daily_records)
    assert series[0]["v3"] == 18.0

    contango = evaluate_custom_regime_on_series(series, condition="vix_ratio < 1.0", mode="hold")
    assert contango.get("error") is None
    assert contango["days"] == 2

    backwardation = evaluate_custom_regime_on_series(series, condition="vix / vix3m > 1.0", mode="hold")
    assert backwardation.get("error") is None
    assert backwardation["days"] == 2

    # Ensure vix3m-only condition does not falsely require 'vix' to be non-None
    series_no_vix = [{"d": r["d"], "eq": r["eq"], "u": r["u"], "v": None, "v3": r["v3"], "r": 0.0, "a": 1} for r in series]
    v3_only = evaluate_custom_regime_on_series(series_no_vix, condition="vix3m < 20", mode="hold")
    assert v3_only.get("error") is None
    assert v3_only["days"] == 2


def test_sandbox_market_data_includes_vix3m():
    code = """
class TermStructureFilterPolicy:
    def allow_entry(self, current_date, market_data):
        vix = market_data.get("vix", 20.0)
        vix3m = market_data.get("vix3m", 22.0)
        ratio = market_data.get("vix_ratio", vix / vix3m)
        return ratio < 1.0
"""
    ok, msg, policy = PreFlightValidator.validate(code)
    assert ok, msg
    assert policy.allow_entry(date(2024, 1, 2), {"vix": 15.0, "vix3m": 18.0, "vix_ratio": 15.0 / 18.0}) is True
    assert policy.allow_entry(date(2024, 1, 2), {"vix": 25.0, "vix3m": 22.0, "vix_ratio": 25.0 / 22.0}) is False
