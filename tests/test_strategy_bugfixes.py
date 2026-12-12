import math
import os
from datetime import date
import polars as pl
import pytest

from backtester.config import (
    BacktestConfig,
    EntryFilters,
    ExitRules,
    LegConfig,
    RollRule,
    SubStrategyConfig,
)
from backtester.engine import BacktestEngine
from backtester.metrics import calculate_portfolio_metrics, evaluate_custom_regime_on_series
from backtester.portfolio import Leg, Portfolio, Trade, calculate_legs_margin
from backtester.policies.adjustments import (
    CompositeAdjustmentPolicy,
    DeltaTriggerRollPolicy,
    DteTriggerRollPolicy,
    StandardExitPolicy,
)
from backtester.policies.base import CloseTradeAction, DoNothingAction
from backtester.policies.sizing import DynamicVixSizingPolicy, RiskPctSizingPolicy
from backtester.strategy_classifier import classify_strategy
from backtester.agent.config_mutator import apply_config_overrides, _sanitize_legs_list


def _make_index(tmp_path, dates_and_prices):
    idx_path = tmp_path / "idx.parquet"
    pl.DataFrame(
        {
            "quote_date": [d for d, _ in dates_and_prices],
            "open": [p for _, p in dates_and_prices],
            "high": [p + 10.0 for _, p in dates_and_prices],
            "low": [p - 10.0 for _, p in dates_and_prices],
            "underlying_last": [p for _, p in dates_and_prices],
            "volume": [1000] * len(dates_and_prices),
        }
    ).write_parquet(idx_path)
    return str(idx_path)


# ---------------------------------------------------------------------------
# 1. Calendar / Diagonal Spreads
# ---------------------------------------------------------------------------

def test_calendar_expiration_preserves_back_month_extrinsic_value(tmp_path):
    """When front-month expires on a Calendar/Diagonal, back-month leg must close at live M2M, not intrinsic."""
    d1 = date(2023, 6, 15)
    d2 = date(2023, 6, 16)  # Front-month expiration
    front_exp = date(2023, 6, 16)
    back_exp = date(2023, 7, 21)

    idx_path = _make_index(tmp_path, [(d1, 4400.0), (d2, 4400.0)])
    opts_dir = tmp_path / "opts"
    opts_dir.mkdir()

    # On d1: SELL front 4400P @ 10.0, BUY back 4400P @ 55.0 (net debit = 45.0)
    # On d2 (front expiry, spot = 4400): front 4400P intrinsic = 0.0; back 4400P live M2M = 52.0 (intrinsic = 0.0!)
    # True PnL = +10.0 (front) + (52.0 - 55.0) (back) = +7.0 pts = +$700 (NOT -$4,500!)
    rows = [
        {
            "quote_date": d1, "expire_date": front_exp, "option_type": "P", "strike": 4400.0,
            "bid": 9.9, "ask": 10.1, "last": 10.0, "delta": -0.50, "underlying_last": 4400.0,
        },
        {
            "quote_date": d1, "expire_date": back_exp, "option_type": "P", "strike": 4400.0,
            "bid": 54.9, "ask": 55.1, "last": 55.0, "delta": -0.50, "underlying_last": 4400.0,
        },
        {
            "quote_date": d2, "expire_date": front_exp, "option_type": "P", "strike": 4400.0,
            "bid": 0.0, "ask": 0.05, "last": 0.0, "delta": -0.50, "underlying_last": 4400.0,
        },
        {
            "quote_date": d2, "expire_date": back_exp, "option_type": "P", "strike": 4400.0,
            "bid": 51.9, "ask": 52.1, "last": 52.0, "delta": -0.50, "underlying_last": 4400.0,
        },
    ]
    pl.DataFrame(rows).write_parquet(opts_dir / "spx_eod_2023.parquet")

    cfg = BacktestConfig(
        symbol="SPX",
        start_date=d1,
        end_date=d2,
        initial_capital=100_000.0,
        slippage=0.0,
        index_file_path=idx_path,
        options_dir=str(opts_dir),
        legs=[
            LegConfig(action="SELL", option_type="P", target_delta=0.50, target_dte=1, contracts=1),
            LegConfig(action="BUY", option_type="P", strike_offset=0.0, target_dte=36, contracts=1),
        ],
        entry_filters=EntryFilters(weekdays=[3]),  # Thursday d1 only
        exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=None),
        earn_interest=False,
    )
    engine = BacktestEngine(cfg)
    _, closed = engine.run()

    assert len(closed) == 1
    trade = closed[0]
    assert trade.exit_reason == "Expiration"
    # Leg 0 (front) settled at 0.0 intrinsic, Leg 1 (back) closed at 52.0 live M2M
    assert trade.legs[0].expire_date == front_exp
    assert trade.legs[1].expire_date == back_exp
    assert trade.legs[0].exit_price == pytest.approx(0.0)
    assert trade.legs[1].exit_price == pytest.approx(52.0)
    assert trade.realized_pnl == pytest.approx(700.0)


def test_calendar_roll_out_preserves_expiration_spacing(tmp_path):
    """ROLL_OUT on a Calendar/Diagonal must preserve front-to-back expiration spacing."""
    qd = date(2023, 6, 1)
    idx_path = _make_index(tmp_path, [(qd, 4400.0)])
    cfg = BacktestConfig(
        symbol="SPX",
        start_date=qd,
        end_date=qd,
        initial_capital=100_000.0,
        slippage=0.0,
        index_file_path=idx_path,
        options_dir=str(tmp_path),
        legs=[
            LegConfig(action="SELL", option_type="P", target_delta=0.50, target_dte=15, contracts=1),
            LegConfig(action="BUY", option_type="P", strike_offset=0.0, target_dte=45, contracts=1),
        ],
    )
    engine = BacktestEngine(cfg)

    old_legs = [
        Leg("SELL", "P", 4400.0, date(2023, 6, 16), 10.0, 1),  # 15 DTE
        Leg("BUY", "P", 4400.0, date(2023, 7, 16), 30.0, 1),   # 45 DTE (+30d spacing)
    ]
    trade = Trade("T1", qd, old_legs, underlying_last=4400.0)
    rule = RollRule(trigger_event="DTE", trigger_value=15.0, roll_action="ROLL_OUT", target_dte=30)

    df_day = pl.DataFrame([
        {"quote_date": qd, "expire_date": date(2023, 7, 1), "option_type": "P", "strike": 4400.0, "bid": 20.0, "ask": 20.0, "last": 20.0, "delta": -0.5, "underlying_last": 4400.0},
        {"quote_date": qd, "expire_date": date(2023, 7, 31), "option_type": "P", "strike": 4400.0, "bid": 40.0, "ask": 40.0, "last": 40.0, "delta": -0.5, "underlying_last": 4400.0},
    ])
    rolled = engine._construct_rolled_legs(trade, rule, qd, df_day, 4400.0)
    assert rolled is not None
    assert rolled[0].expire_date == date(2023, 7, 1)
    assert rolled[1].expire_date == date(2023, 7, 31)


# ---------------------------------------------------------------------------
# 2. Iron Condor, Short Strangle, Butterfly & Ratio Bugs
# ---------------------------------------------------------------------------

def test_roll_credit_refuses_to_drop_legs_on_ic_strangle_butterfly(tmp_path):
    """ROLL_CREDIT must return None instead of silently dropping legs on 4-leg IC, 2-short Strangle, or 3-leg Butterfly."""
    qd = date(2023, 6, 1)
    exp1 = date(2023, 6, 16)
    exp2 = date(2023, 7, 21)
    idx_path = _make_index(tmp_path, [(qd, 4400.0)])
    cfg = BacktestConfig(
        symbol="SPX",
        start_date=qd,
        end_date=qd,
        initial_capital=100_000.0,
        slippage=0.0,
        index_file_path=idx_path,
        options_dir=str(tmp_path),
        legs=[LegConfig(action="SELL", option_type="P", target_delta=0.20, target_dte=30, contracts=1)],
    )
    engine = BacktestEngine(cfg)
    rule = RollRule(trigger_event="DTE", trigger_value=21.0, roll_action="ROLL_CREDIT", target_dte=45)
    df_day = pl.DataFrame([
        {"quote_date": qd, "expire_date": exp2, "option_type": "P", "strike": 4300.0, "bid": 25.0, "ask": 25.0, "last": 25.0, "delta": -0.20, "underlying_last": 4400.0},
        {"quote_date": qd, "expire_date": exp2, "option_type": "C", "strike": 4500.0, "bid": 25.0, "ask": 25.0, "last": 25.0, "delta": 0.20, "underlying_last": 4400.0},
    ])

    # Iron Condor (4 legs)
    ic_trade = Trade("IC", qd, [
        Leg("SELL", "P", 4300.0, exp1, 5.0, 1),
        Leg("BUY", "P", 4250.0, exp1, 2.0, 1),
        Leg("SELL", "C", 4500.0, exp1, 5.0, 1),
        Leg("BUY", "C", 4550.0, exp1, 2.0, 1),
    ], underlying_last=4400.0)
    assert engine._construct_rolled_legs(ic_trade, rule, qd, df_day, 4400.0) is None

    # Short Strangle (2 SELL legs)
    strangle_trade = Trade("STR", qd, [
        Leg("SELL", "P", 4300.0, exp1, 5.0, 1),
        Leg("SELL", "C", 4500.0, exp1, 5.0, 1),
    ], underlying_last=4400.0)
    assert engine._construct_rolled_legs(strangle_trade, rule, qd, df_day, 4400.0) is None

    # Butterfly (3 legs)
    bfly_trade = Trade("BF", qd, [
        Leg("BUY", "P", 4400.0, exp1, 40.0, 1),
        Leg("SELL", "P", 4350.0, exp1, 20.0, 2),
        Leg("BUY", "P", 4300.0, exp1, 8.0, 1),
    ], underlying_last=4400.0)
    assert engine._construct_rolled_legs(bfly_trade, rule, qd, df_day, 4400.0) is None


def test_short_delta_and_max_roll_delta_check_all_short_legs_on_iron_condor(tmp_path):
    """Custom roll/exit rules and max_roll_delta must inspect the MAX short delta across all short legs."""
    qd = date(2023, 6, 1)
    exp = date(2023, 6, 30)
    idx_path = _make_index(tmp_path, [(qd, 4500.0)])
    cfg = BacktestConfig(
        symbol="SPX",
        start_date=qd,
        end_date=qd,
        initial_capital=100_000.0,
        slippage=0.0,
        index_file_path=idx_path,
        options_dir=str(tmp_path),
        legs=[LegConfig(action="SELL", option_type="P", target_delta=0.20, target_dte=30, contracts=1)],
        roll_rules=[
            RollRule(
                trigger_event="DTE",
                trigger_value=30.0,
                roll_action="ROLL_CREDIT",
                target_dte=45,
                max_roll_delta=0.35,
            )
        ],
    )
    engine = BacktestEngine(cfg)
    engine.indicator_lookup = {}

    # Put side is safe (delta -0.05), but Call side is breached (delta +0.65 >= 0.35)
    p_short = Leg("SELL", "P", 4200.0, exp, 5.0, 1)
    p_short.delta = -0.05
    c_short = Leg("SELL", "C", 4450.0, exp, 5.0, 1)
    c_short.delta = 0.65
    trade = Trade("IC1", qd, [p_short, c_short], underlying_last=4500.0)

    df_day = pl.DataFrame([{"underlying_last": 4500.0}])
    # Guardrail max_roll_delta=0.35 must block the roll because Call short delta is 0.65
    assert engine._check_roll_rules(trade, qd, df_day) is None


def test_short_butterfly_margin_and_debit_spread_margin():
    exp = date(2023, 7, 21)

    # Short Put Butterfly: -1 4500P, +2 4400P, -1 4300P -> max risk is max(100, 100)*100 = $10,000 (not $20,000)
    short_bfly = [
        Leg("SELL", "P", 4500.0, exp, 60.0, 1),
        Leg("BUY", "P", 4400.0, exp, 30.0, 2),
        Leg("SELL", "P", 4300.0, exp, 15.0, 1),
    ]
    assert calculate_legs_margin(short_bfly, "REG_T", 4400.0) == pytest.approx(10_000.0)

    # Bull Call Debit Spread: BUY 4400C @ 50, SELL 4450C @ 35 -> net debit = 15 pts = $1,500 (not $5,000 width!)
    call_debit = [
        Leg("BUY", "C", 4400.0, exp, 50.0, 2),
        Leg("SELL", "C", 4450.0, exp, 35.0, 2),
    ]
    assert calculate_legs_margin(call_debit, "REG_T", 4400.0) == pytest.approx(3_000.0)

    # Bear Put Debit Spread: BUY 4450P @ 55, SELL 4400P @ 35 -> net debit = 20 pts = $2,000 (not $5,000 width!)
    put_debit = [
        Leg("BUY", "P", 4450.0, exp, 55.0, 1),
        Leg("SELL", "P", 4400.0, exp, 35.0, 1),
    ]
    assert calculate_legs_margin(put_debit, "REG_T", 4400.0) == pytest.approx(2_000.0)

    # Long Iron Condor (Put Debit + Call Debit) -> sum of debits = $1,500 + $2,000 = $3,500 (not $5,000 width!)
    long_ic = [
        Leg("BUY", "C", 4400.0, exp, 50.0, 1),
        Leg("SELL", "C", 4450.0, exp, 35.0, 1),
        Leg("BUY", "P", 4450.0, exp, 55.0, 1),
        Leg("SELL", "P", 4400.0, exp, 35.0, 1),
    ]
    assert calculate_legs_margin(long_ic, "REG_T", 4425.0) == pytest.approx(3_500.0)


def test_debit_spread_risk_pct_sizing_uses_net_debit(tmp_path):
    """RISK_PCT sizing for a Debit Spread must size against net debit ($1,000), not full strike width ($5,000)."""
    qd = date(2023, 6, 1)
    exp = date(2023, 7, 1)
    idx_path = _make_index(tmp_path, [(qd, 4400.0)])
    cfg = BacktestConfig(
        symbol="SPX",
        start_date=qd,
        end_date=qd,
        initial_capital=100_000.0,
        slippage=0.0,
        index_file_path=idx_path,
        options_dir=str(tmp_path),
        legs=[
            LegConfig(action="BUY", option_type="C", target_delta=0.55, target_dte=30, contracts=1),
            LegConfig(action="SELL", option_type="C", strike_offset=50.0, target_dte=30, contracts=1),
        ],
        sizing_mode="RISK_PCT",
        risk_pct=0.05,  # $5,000 risk budget -> 5 contracts at $1,000 debit (would be 1 at $5,000 width!)
    )
    engine = BacktestEngine(cfg)
    df_day = pl.DataFrame([
        {"quote_date": qd, "expire_date": exp, "option_type": "C", "strike": 4400.0, "bid": 25.0, "ask": 25.0, "last": 25.0, "delta": 0.55, "underlying_last": 4400.0},
        {"quote_date": qd, "expire_date": exp, "option_type": "C", "strike": 4450.0, "bid": 15.0, "ask": 15.0, "last": 15.0, "delta": 0.35, "underlying_last": 4400.0},
    ])
    legs, alloc_exceeded = engine._select_legs_for_entry(qd, df_day, 4400.0, cfg.legs)
    assert legs is not None
    assert not alloc_exceeded
    assert legs[0].contracts == 5
    assert legs[1].contracts == 5


def test_debit_trade_loss_ratio_in_custom_exit_rule(tmp_path):
    """Custom exit rule using loss_ratio / loss_pct must trigger on Debit trades (initial_net_premium < 0)."""
    d1 = date(2023, 6, 1)
    d2 = date(2023, 6, 2)
    exp = date(2023, 7, 1)
    idx_path = _make_index(tmp_path, [(d1, 4400.0), (d2, 4350.0)])
    opts_dir = tmp_path / "opts"
    opts_dir.mkdir()
    pl.DataFrame([
        {"quote_date": d1, "expire_date": exp, "option_type": "C", "strike": 4400.0, "bid": 20.0, "ask": 20.0, "last": 20.0, "delta": 0.50, "underlying_last": 4400.0},
        {"quote_date": d2, "expire_date": exp, "option_type": "C", "strike": 4400.0, "bid": 8.0, "ask": 8.0, "last": 8.0, "delta": 0.25, "underlying_last": 4350.0},
    ]).write_parquet(opts_dir / "spx_eod_2023.parquet")

    cfg = BacktestConfig(
        symbol="SPX",
        start_date=d1,
        end_date=d2,
        initial_capital=100_000.0,
        slippage=0.0,
        index_file_path=idx_path,
        options_dir=str(opts_dir),
        legs=[LegConfig(action="BUY", option_type="C", target_delta=0.50, target_dte=30, contracts=1)],
        entry_filters=EntryFilters(weekdays=[3]),  # Thursday d1
        exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=None, custom_exit_rules=["loss_pct >= 50"]),
        earn_interest=False,
    )
    engine = BacktestEngine(cfg)
    _, closed = engine.run()
    assert len(closed) == 1
    assert "Custom Rule: loss_pct >= 50" in closed[0].exit_reason


def test_min_entry_premium_weights_ratio_legs(tmp_path):
    """min_entry_premium must weight 1:2:1 Butterfly legs by ratio (not sum 1x per leg)."""
    d1 = date(2023, 6, 1)
    exp = date(2023, 7, 1)
    idx_path = _make_index(tmp_path, [(d1, 4400.0)])
    opts_dir = tmp_path / "opts"
    opts_dir.mkdir()
    # +1 4450P @ 60, -2 4400P @ 35, +1 4350P @ 8 -> true net credit = 2*35 - 60 - 8 = +2.0 pts
    # (Unweighted bug would compute 35 - 60 - 8 = -33.0 pts and wrongly reject min_entry_premium=1.0!)
    pl.DataFrame([
        {"quote_date": d1, "expire_date": exp, "option_type": "P", "strike": 4450.0, "bid": 60.0, "ask": 60.0, "last": 60.0, "delta": -0.60, "underlying_last": 4400.0},
        {"quote_date": d1, "expire_date": exp, "option_type": "P", "strike": 4400.0, "bid": 35.0, "ask": 35.0, "last": 35.0, "delta": -0.50, "underlying_last": 4400.0},
        {"quote_date": d1, "expire_date": exp, "option_type": "P", "strike": 4350.0, "bid": 8.0, "ask": 8.0, "last": 8.0, "delta": -0.30, "underlying_last": 4400.0},
    ]).write_parquet(opts_dir / "spx_eod_2023.parquet")

    cfg = BacktestConfig(
        symbol="SPX",
        start_date=d1,
        end_date=d1,
        initial_capital=100_000.0,
        slippage=0.0,
        index_file_path=idx_path,
        options_dir=str(opts_dir),
        legs=[
            LegConfig(action="BUY", option_type="P", target_delta=0.60, target_dte=30, contracts=1),
            LegConfig(action="SELL", option_type="P", strike_offset=-50.0, target_dte=30, contracts=2),
            LegConfig(action="BUY", option_type="P", strike_offset=-50.0, target_dte=30, contracts=1),
        ],
        entry_filters=EntryFilters(weekdays=[3], min_entry_premium=1.0),
        exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=None),
        earn_interest=False,
    )
    engine = BacktestEngine(cfg)
    engine.run()
    assert len(engine.portfolio.active_trades) == 1


# ---------------------------------------------------------------------------
# 3. Metrics, Policies, Classifier, Config Mutator & Server Serialization
# ---------------------------------------------------------------------------

def test_negative_equity_blowup_does_not_produce_complex_cagr():
    daily = [
        {"date": date(2023, 6, 1), "equity": 100_000.0, "total_margin": 50_000.0, "rfr": 0.0, "underlying_last": 4400.0},
        {"date": date(2023, 6, 2), "equity": -25_000.0, "total_margin": 80_000.0, "rfr": 0.0, "underlying_last": 4000.0},
    ]
    res = calculate_portfolio_metrics(daily, initial_capital=100_000.0)
    assert isinstance(res["cagr"], float)
    assert not math.isnan(res["cagr"])
    assert res["cagr"] == pytest.approx(-100.0)


def test_regime_service_supports_vix_rank():
    series = []
    for i in range(260):
        series.append({
            "d": f"2023-01-{(i % 28) + 1:02d}",
            "eq": 100_000.0 + i * 10.0,
            "u": 4000.0 + i,
            "v": 15.0 + (i % 10),
            "r": 0.0,
            "a": 1,
        })
    res = evaluate_custom_regime_on_series(series, condition="vix_rank >= 0.5", mode="hold")
    assert "error" not in res
    assert res["days"] > 0


def test_policies_allocated_equity_nan_vix_underlying_and_do_nothing():
    class DummyPortfolio:
        def get_total_equity(self):
            return 100_000.0

    # RiskPctSizingPolicy must respect allocated_equity (20% = $20k -> 20k * 0.05 / 500 = 2, not 10!)
    pol_r = RiskPctSizingPolicy(risk_pct=0.05)
    assert pol_r.calculate_contracts(DummyPortfolio(), {"allocated_equity": 20_000.0, "risk_per_contract": 500.0}, {}) == 2

    # DynamicVixSizingPolicy must respect allocated_equity and handle NaN vix safely
    pol_v = DynamicVixSizingPolicy(base_risk_pct=0.05)
    assert pol_v.calculate_contracts(DummyPortfolio(), {"allocated_equity": 20_000.0, "risk_per_contract": 500.0}, {"vix": float("nan")}) == 2

    # DeltaTriggerRollPolicy & DteTriggerRollPolicy must ignore UNDERLYING trades
    u_trade = Trade("U1", date(2023, 6, 1), [Leg("SELL", "UNDERLYING", None, None, 4400.0, 10)], underlying_last=4400.0)
    assert DeltaTriggerRollPolicy(trigger_delta=0.30).evaluate(u_trade, date(2023, 6, 2), pl.DataFrame(), {}) == []
    assert DteTriggerRollPolicy(trigger_dte=21).evaluate(u_trade, date(2023, 6, 2), pl.DataFrame(), {}) == []

    # CompositeAdjustmentPolicy must not short-circuit on [DoNothingAction()]
    class NoOpPolicy:
        def evaluate(self, trade, quote_date, chain, market_data):
            return [DoNothingAction()]

    class AlwaysClosePolicy:
        def evaluate(self, trade, quote_date, chain, market_data):
            return [CloseTradeAction(reason="SL")]

    comp = CompositeAdjustmentPolicy([NoOpPolicy(), AlwaysClosePolicy()])
    actions = comp.evaluate(u_trade, date(2023, 6, 2), pl.DataFrame(), {})
    assert len(actions) == 1 and isinstance(actions[0], CloseTradeAction)


def test_strategy_classifier_calendars_butterflies_and_underlying():
    # Calendar & Diagonal
    cal = [
        {"action": "SELL", "option_type": "P", "target_delta": 0.50, "target_dte": 30, "contracts": 1},
        {"action": "BUY", "option_type": "P", "strike_offset": 0.0, "target_dte": 60, "contracts": 1},
    ]
    assert classify_strategy(cal)[0] == "calendar_spread"

    diag = [
        {"action": "BUY", "option_type": "C", "target_delta": 0.80, "target_dte": 180, "contracts": 1},
        {"action": "SELL", "option_type": "C", "target_delta": 0.30, "target_dte": 30, "contracts": 1},
    ]
    assert classify_strategy(diag)[0] == "diagonal_spread"

    # Long & Short 3-leg Butterflies
    long_bf = [
        {"action": "BUY", "option_type": "P", "target_delta": 0.45, "target_dte": 45, "contracts": 1},
        {"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 45, "contracts": 2},
        {"action": "BUY", "option_type": "P", "target_delta": 0.10, "target_dte": 45, "contracts": 1},
    ]
    assert classify_strategy(long_bf)[0] == "butterfly"

    short_bf = [
        {"action": "SELL", "option_type": "P", "target_delta": 0.45, "target_dte": 45, "contracts": 1},
        {"action": "BUY", "option_type": "P", "target_delta": 0.25, "target_dte": 45, "contracts": 2},
        {"action": "SELL", "option_type": "P", "target_delta": 0.10, "target_dte": 45, "contracts": 1},
    ]
    assert classify_strategy(short_bf)[0] == "butterfly"

    # Protective Put (UNDERLYING + Option) must NOT be misclassified as long_strangle
    prot_put = [
        {"action": "BUY", "option_type": "UNDERLYING", "contracts": 10},
        {"action": "BUY", "option_type": "P", "target_delta": 0.20, "target_dte": 30, "contracts": 1},
    ]
    assert classify_strategy(prot_put)[0] == "custom"


def test_config_mutator_preserves_calendar_debit_spread_asymmetric_ic_and_strangle():
    # 1. Calendar target_dte shift preserves spacing
    cal_cfg = {
        "legs": [
            {"action": "SELL", "option_type": "P", "target_delta": 0.50, "target_dte": 30, "contracts": 1},
            {"action": "BUY", "option_type": "P", "strike_offset": 0.0, "target_dte": 60, "contracts": 1},
        ]
    }
    m_cal = apply_config_overrides(cal_cfg, {"target_dte": 20})
    assert m_cal["legs"][0]["target_dte"] == 20
    assert m_cal["legs"][1]["target_dte"] == 50

    # 2. Debit Spread target_delta does NOT collapse both legs to same delta
    debit_cfg = {
        "legs": [
            {"action": "BUY", "option_type": "C", "target_delta": 0.60, "target_dte": 30, "contracts": 1},
            {"action": "SELL", "option_type": "C", "target_delta": 0.40, "target_dte": 30, "contracts": 1},
        ]
    }
    m_debit = apply_config_overrides(debit_cfg, {"target_delta": 0.70})
    assert m_debit["legs"][0]["target_delta"] == pytest.approx(0.70)
    assert m_debit["legs"][1]["target_delta"] == pytest.approx(0.50)

    # 3. Asymmetric IC preserves skew asymmetry
    ic_cfg = {
        "legs": [
            {"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 30, "contracts": 1},
            {"action": "BUY", "option_type": "P", "target_delta": 0.10, "target_dte": 30, "contracts": 1},
            {"action": "SELL", "option_type": "C", "target_delta": 0.12, "target_dte": 30, "contracts": 1},
            {"action": "BUY", "option_type": "C", "target_delta": 0.05, "target_dte": 30, "contracts": 1},
        ]
    }
    m_ic = apply_config_overrides(ic_cfg, {"target_delta": 0.25})
    assert m_ic["legs"][0]["target_delta"] == pytest.approx(0.25)
    assert m_ic["legs"][2]["target_delta"] == pytest.approx(0.17)  # skew preserved!

    # 4. Strangle strike_offset does NOT corrupt Call leg into offset from Put
    strangle_cfg = {
        "legs": [
            {"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 30, "contracts": 1},
            {"action": "SELL", "option_type": "C", "target_delta": 0.20, "target_dte": 30, "contracts": 1},
        ]
    }
    m_str = apply_config_overrides(strangle_cfg, {"strike_offset": 50})
    assert m_str["legs"][1].get("strike_offset") is None
    assert m_str["legs"][1]["target_delta"] == 0.20

    # 5. _sanitize_legs_list handles lowercase option_type and string contracts
    sanitized = _sanitize_legs_list([
        {"action": "SELL", "option_type": "p", "target_delta": 0.20, "contracts": "2"},
        {"action": "BUY", "option_type": "p", "mode": "OFFSET", "contracts": "2"},
    ])
    assert sanitized[0]["option_type"] == "P"
    assert sanitized[0]["contracts"] == 2
    assert sanitized[1]["strike_offset"] == -25.0
    assert sanitized[1]["contracts"] == 2


def test_server_serialize_underlying_leg_and_hydrate_source_run_id(monkeypatch, tmp_path):
    from server import main as server_main

    # 1. UNDERLYING leg summary uses multiplier=1.0, NOT 100.0
    u_leg = Leg("BUY", "UNDERLYING", None, None, entry_price=4000.0, contracts=10)
    u_leg.exit_price = 4100.0
    summary = server_main._serialize_leg_summary(u_leg)
    assert summary["pnl"] == pytest.approx(1000.0)  # (4100-4000)*10*1.0, NOT 100,000!

    # 2. _prepare_backtest_config hydrates entry_filters, exit_rules, sizing_mode, risk_pct, fixed_contracts
    src_cfg = {
        "strategy_name": "Template PCS",
        "legs": [
            {"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 45, "contracts": 1},
            {"action": "BUY", "option_type": "P", "strike_offset": -25.0, "target_dte": 45, "contracts": 1},
        ],
        "entry_filters": {"weekdays": [0, 2], "custom_entry_rules": ["vix > 15"]},
        "exit_rules": {"profit_target_pct": 0.75, "stop_loss_pct": 1.5, "dte_limit": 7},
        "sizing_mode": "RISK_PCT",
        "risk_pct": 0.04,
        "fixed_contracts": 3,
    }
    monkeypatch.setattr(server_main.store, "get_run_config_by_id", lambda rid: src_cfg if rid == 42 else None)
    monkeypatch.setattr(server_main, "ensure_index_ohlc_synced", lambda cfg, data_service=None: None)

    cfg = BacktestConfig(
        symbol="SPX",
        start_date=date(2023, 1, 1),
        end_date=date(2023, 6, 1),
        initial_capital=100_000.0,
        index_file_path=str(tmp_path / "idx.parquet"),
        options_dir=str(tmp_path),
        sub_strategies=[SubStrategyConfig(id="sub_1", name="Strategie 1", source_run_id=42, allocation_pct=0.5)],
    )
    prepared = server_main._prepare_backtest_config(cfg)
    sub = prepared.sub_strategies[0]
    assert len(sub.legs) == 2
    assert sub.entry_filters.weekdays == [0, 2]
    assert sub.entry_filters.custom_entry_rules == ["vix > 15"]
    assert sub.exit_rules.profit_target_pct == pytest.approx(0.75)
    assert sub.exit_rules.dte_limit == 7
    assert sub.sizing_mode == "RISK_PCT"
    assert sub.risk_pct == pytest.approx(0.04)
    assert sub.fixed_contracts == 3


def test_butterfly_strike_offset_mutation_preserves_wing_signs():
    """Mutating strike_offset on a Put Butterfly with [-25, +25] wings must keep opposite signs."""
    bf_cfg = {
        "legs": [
            {"action": "SELL", "option_type": "P", "target_delta": 0.50, "target_dte": 30, "contracts": 2},
            {"action": "BUY", "option_type": "P", "strike_offset": -25.0, "target_dte": 30, "contracts": 1},
            {"action": "BUY", "option_type": "P", "strike_offset": 25.0, "target_dte": 30, "contracts": 1},
        ]
    }
    mutated = apply_config_overrides(bf_cfg, {"strike_offset": 30})
    assert mutated["legs"][0].get("strike_offset") is None
    assert mutated["legs"][1]["strike_offset"] == pytest.approx(-30.0)
    assert mutated["legs"][2]["strike_offset"] == pytest.approx(30.0)


def test_hybrid_underlying_plus_option_unit_risk_separates_option_margin(tmp_path):
    """_estimate_unit_risk_usd must not treat option legs as UNDERLYING notional on hybrid trades."""
    qd = date(2023, 6, 1)
    exp = date(2023, 7, 1)
    idx_path = _make_index(tmp_path, [(qd, 4400.0)])
    cfg = BacktestConfig(
        symbol="SPX",
        start_date=qd,
        end_date=qd,
        initial_capital=100_000.0,
        slippage=0.0,
        index_file_path=idx_path,
        options_dir=str(tmp_path),
        legs=[LegConfig(action="BUY", option_type="UNDERLYING", contracts=1)],
        exit_rules=ExitRules(stop_loss_pct=0.10),
    )
    engine = BacktestEngine(cfg)
    selected_legs_data = [
        {"cfg": LegConfig(action="BUY", option_type="UNDERLYING", contracts=1), "row": {"strike": 4400.0, "expire_date": None}, "mid": 4400.0},
        {"cfg": LegConfig(action="BUY", option_type="P", target_delta=0.20, target_dte=30, contracts=1), "row": {"strike": 4200.0, "expire_date": exp}, "mid": 12.0},
    ]
    risk = engine._estimate_unit_risk_usd(selected_legs_data, 4400.0, engine.sub_runtimes[0])
    # UNDERLYING risk = 4400 * 0.10 = 440; Long Put risk = 12 * 100 = 1200 -> total = 1640 (not 440 + 440 = 880!)
    assert risk == pytest.approx(1640.0)


def test_calendar_recenter_preserves_expiration_spacing(tmp_path):
    """RECENTER with rule.target_dte on a Calendar/Diagonal must preserve relative DTE spacing."""
    qd = date(2023, 6, 1)
    idx_path = _make_index(tmp_path, [(qd, 4400.0)])
    cfg = BacktestConfig(
        symbol="SPX",
        start_date=qd,
        end_date=qd,
        initial_capital=100_000.0,
        slippage=0.0,
        index_file_path=idx_path,
        options_dir=str(tmp_path),
        legs=[
            LegConfig(action="SELL", option_type="P", target_delta=0.50, target_dte=15, contracts=1),
            LegConfig(action="BUY", option_type="P", strike_offset=0.0, target_dte=45, contracts=1),
        ],
    )
    engine = BacktestEngine(cfg)
    old_legs = [
        Leg("SELL", "P", 4350.0, date(2023, 6, 16), 10.0, 1),
        Leg("BUY", "P", 4350.0, date(2023, 7, 16), 30.0, 1),
    ]
    trade = Trade("T_CAL", qd, old_legs, underlying_last=4400.0)
    rule = RollRule(trigger_event="DTE", trigger_value=15.0, roll_action="RECENTER", target_dte=30)

    df_day = pl.DataFrame([
        {"quote_date": qd, "expire_date": date(2023, 7, 1), "option_type": "P", "strike": 4400.0, "bid": 20.0, "ask": 20.0, "last": 20.0, "delta": -0.50, "underlying_last": 4400.0},
        {"quote_date": qd, "expire_date": date(2023, 7, 31), "option_type": "P", "strike": 4400.0, "bid": 40.0, "ask": 40.0, "last": 40.0, "delta": -0.50, "underlying_last": 4400.0},
    ])
    rolled = engine._construct_rolled_legs(trade, rule, qd, df_day, 4400.0)
    assert rolled is not None
    assert rolled[0].expire_date == date(2023, 7, 1)
    assert rolled[1].expire_date == date(2023, 7, 31)
