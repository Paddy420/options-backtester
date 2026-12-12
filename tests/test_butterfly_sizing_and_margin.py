from datetime import date
import polars as pl
import pytest

from backtester.config import BacktestConfig, EntryFilters, ExitRules, LegConfig
from backtester.engine import BacktestEngine
from backtester.portfolio import Leg, calculate_legs_margin


def _make_engine(tmp_path, legs, sizing_mode="RISK_PCT", risk_pct=0.04, initial_capital=1_000_000.0):
    idx_path = tmp_path / "idx.parquet"
    pl.DataFrame(
        {
            "quote_date": [date(2022, 6, 1), date(2022, 6, 2)],
            "open": [4500.0, 4500.0],
            "high": [4520.0, 4520.0],
            "low": [4480.0, 4480.0],
            "underlying_last": [4500.0, 4500.0],
            "volume": [1000, 1000],
        }
    ).write_parquet(idx_path)
    cfg = BacktestConfig(
        symbol="SPX",
        start_date=date(2022, 6, 1),
        end_date=date(2022, 6, 30),
        initial_capital=initial_capital,
        slippage=0.0,
        index_file_path=str(idx_path),
        options_dir=str(tmp_path),
        legs=legs,
        entry_filters=EntryFilters(weekdays=[0, 1, 2, 3, 4]),
        exit_rules=ExitRules(profit_target_pct=2.0, stop_loss_pct=0.99, dte_limit=7),
        sizing_mode=sizing_mode,
        risk_pct=risk_pct,
        margin_mode="REG_T",
        max_margin_usage_pct=1.0,
    )
    return BacktestEngine(cfg)


def _mock_put_chain(quote_date: date, expire_date: date, rows: list[dict]) -> pl.DataFrame:
    return pl.DataFrame(
        [
            {
                "quote_date": quote_date,
                "expire_date": expire_date,
                "option_type": "P",
                "strike": float(r["strike"]),
                "delta": float(r["delta"]),
                "bid": float(r["mid"]) - 0.1,
                "ask": float(r["mid"]) + 0.1,
                "mid": float(r["mid"]),
                "gamma": 0.0,
                "theta": 0.0,
                "vega": 0.0,
                "implied_volatility": 0.22,
                "underlying_last": 4500.0,
            }
            for r in rows
        ]
    )


def test_balanced_put_butterfly_margin():
    exp = date(2022, 7, 15)
    # +1 4500P @ 60, -2 4400P @ 30, +1 4300P @ 15 => net_debit = 15, wings 100/100 => risk = $1,500 per unit
    legs = [
        Leg("BUY", "P", 4500.0, exp, entry_price=60.0, contracts=3),
        Leg("SELL", "P", 4400.0, exp, entry_price=30.0, contracts=6),
        Leg("BUY", "P", 4300.0, exp, entry_price=15.0, contracts=3),
    ]
    margin = calculate_legs_margin(legs, "REG_T", spot_price=4500.0)
    assert margin == pytest.approx(15.0 * 100.0 * 3)


def test_broken_wing_put_butterfly_margin_debit_and_credit():
    exp = date(2022, 7, 15)
    # Debit BWB: +1 4500P @ 60, -2 4400P @ 30, +1 4200P @ 8 => net_debit = 8, upper=100, lower=200 => excess=100 => risk=108
    legs_debit = [
        Leg("BUY", "P", 4500.0, exp, entry_price=60.0, contracts=2),
        Leg("SELL", "P", 4400.0, exp, entry_price=30.0, contracts=4),
        Leg("BUY", "P", 4200.0, exp, entry_price=8.0, contracts=2),
    ]
    assert calculate_legs_margin(legs_debit, "REG_T", spot_price=4500.0) == pytest.approx(108.0 * 100.0 * 2)

    # Credit BWB: +1 4500P @ 55, -2 4400P @ 32, +1 4200P @ 5 => net_debit = -4, excess=100 => risk=96
    legs_credit = [
        Leg("BUY", "P", 4500.0, exp, entry_price=55.0, contracts=2),
        Leg("SELL", "P", 4400.0, exp, entry_price=32.0, contracts=4),
        Leg("BUY", "P", 4200.0, exp, entry_price=5.0, contracts=2),
    ]
    assert calculate_legs_margin(legs_credit, "REG_T", spot_price=4500.0) == pytest.approx(96.0 * 100.0 * 2)


def test_call_butterfly_broken_wing_margin():
    exp = date(2022, 7, 15)
    # +1 4300C @ 60, -2 4400C @ 30, +1 4550C @ 10 => net_debit=10, lower=100, upper=150 => excess=50 => risk=60
    legs = [
        Leg("BUY", "C", 4300.0, exp, entry_price=60.0, contracts=1),
        Leg("SELL", "C", 4400.0, exp, entry_price=30.0, contracts=2),
        Leg("BUY", "C", 4550.0, exp, entry_price=10.0, contracts=1),
    ]
    assert calculate_legs_margin(legs, "REG_T", spot_price=4400.0) == pytest.approx(60.0 * 100.0)


def test_risk_pct_butterfly_preserves_ratio_and_defined_risk_sizing(tmp_path):
    qd = date(2022, 6, 1)
    exp = date(2022, 7, 15)
    legs_cfg = [
        LegConfig(action="BUY", option_type="P", target_delta=0.45, target_dte=45, contracts=1),
        LegConfig(action="SELL", option_type="P", target_delta=0.25, target_dte=45, contracts=2),
        LegConfig(action="BUY", option_type="P", target_delta=0.10, target_dte=45, contracts=1),
    ]
    engine = _make_engine(tmp_path, legs_cfg, sizing_mode="RISK_PCT", risk_pct=0.04, initial_capital=1_000_000.0)
    # Balanced 100-pt wings, net_debit = 60 + 15 - 2*30 = 15 pts => $1,500 risk per butterfly unit
    # 4% of $1,000,000 = $40,000 => floor(40,000 / 1,500) = 26 units => legs must be 26 / 52 / 26!
    df_day = _mock_put_chain(
        qd, exp,
        [
            {"strike": 4500.0, "delta": -0.45, "mid": 60.0},
            {"strike": 4400.0, "delta": -0.25, "mid": 30.0},
            {"strike": 4300.0, "delta": -0.10, "mid": 15.0},
        ],
    )
    selected_legs, alloc_exceeded = engine._select_legs_for_entry(qd, df_day, 4500.0, legs_cfg)
    assert selected_legs is not None
    assert alloc_exceeded is False
    assert [l.contracts for l in selected_legs] == [26, 52, 26]
    assert calculate_legs_margin(selected_legs, "REG_T", 4500.0) == pytest.approx(26 * 1500.0)


def test_single_leg_force_contracts_not_squared(tmp_path):
    qd = date(2022, 6, 1)
    exp = date(2022, 7, 15)
    leg_cfg = [LegConfig(action="BUY", option_type="P", target_delta=0.10, target_dte=45, contracts=5)]
    engine = _make_engine(tmp_path, leg_cfg, sizing_mode="STATIC")
    df_day = _mock_put_chain(qd, exp, [{"strike": 4300.0, "delta": -0.10, "mid": 15.0}])
    selected_legs, _ = engine._select_legs_for_entry(qd, df_day, 4500.0, leg_cfg, force_contracts=5)
    assert selected_legs is not None
    assert selected_legs[0].contracts == 5
