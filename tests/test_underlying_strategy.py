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
from backtester.portfolio import Leg, Portfolio, Trade, calculate_legs_margin
from backtester.strategy_classifier import classify_strategy


def test_config_validation_underlying_and_logic_gating():
    # Valid UNDERLYING leg without target_delta, strike_offset, or target_dte
    leg = LegConfig(action="BUY", option_type="UNDERLYING", target_dte=None, contracts=10)
    assert leg.option_type == "UNDERLYING"

    sub = SubStrategyConfig(
        id="sub_eq",
        name="Core Equity",
        legs=[leg],
        exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=None),
    )
    assert sub.legs[0].option_type == "UNDERLYING"

    # Mixing UNDERLYING and option legs in the same sub-strategy must fail
    with pytest.raises(ValueError, match="Cannot mix UNDERLYING"):
        SubStrategyConfig(
            id="bad_mix",
            legs=[
                LegConfig(action="BUY", option_type="UNDERLYING"),
                LegConfig(action="SELL", option_type="C", target_delta=0.30, target_dte=30),
            ],
        )

    # roll_rules are logic-gated (disallowed) for UNDERLYING strategies
    with pytest.raises(ValueError, match="roll_rules are not supported"):
        SubStrategyConfig(
            id="bad_roll",
            legs=[LegConfig(action="BUY", option_type="UNDERLYING")],
            roll_rules=[RollRule(trigger_event="DTE", trigger_value=21.0, roll_action="ROLL_OUT", target_dte=30)],
        )


def test_underlying_leg_portfolio_tp_sl_and_dte_gating():
    leg = Leg(action="BUY", option_type="UNDERLYING", strike=None, expire_date=None, entry_price=100.0, contracts=10)
    assert leg.multiplier == 1.0
    assert leg.delta == 1.0

    trade = Trade("T1", date(2025, 1, 2), [leg], underlying_last=100.0)
    assert not trade.has_option_legs
    assert trade.initial_net_premium == -1000.0  # 10 shares * $100
    assert trade.get_net_delta() == 10.0

    # DTE limit must NOT trigger on underlying-only trades even if dte_limit=2
    assert not trade.check_exit_conditions(date(2025, 1, 2), profit_target_pct=0.20, stop_loss_pct=0.10, dte_limit=2)

    # Update price to $120 -> +20% profit -> Profit Target triggers
    df_up = pl.DataFrame({"underlying_last": [120.0]})
    trade.update_state(date(2025, 1, 3), df_up)
    assert trade.get_m2m_pnl() == pytest.approx(200.0)
    assert trade.check_exit_conditions(date(2025, 1, 3), profit_target_pct=0.20, stop_loss_pct=0.10, dte_limit=2)
    assert "Profit Target (20%)" in trade.exit_reason

    # Stop Loss at -10% ($90)
    leg2 = Leg(action="BUY", option_type="UNDERLYING", strike=None, expire_date=None, entry_price=100.0, contracts=10)
    trade2 = Trade("T2", date(2025, 1, 2), [leg2], underlying_last=100.0)
    df_down = pl.DataFrame({"underlying_last": [90.0]})
    trade2.update_state(date(2025, 1, 3), df_down)
    assert trade2.get_m2m_pnl() == pytest.approx(-100.0)
    assert trade2.check_exit_conditions(date(2025, 1, 3), profit_target_pct=0.20, stop_loss_pct=0.10, dte_limit=2)
    assert "Stop Loss (10%)" in trade2.exit_reason

    # Margin calculation for underlying
    assert calculate_legs_margin([leg], "REG_T", 120.0) == pytest.approx(1200.0)


def test_strategy_classifier_underlying():
    assert classify_strategy({"legs": [{"action": "BUY", "option_type": "UNDERLYING"}]}) == (
        "long_underlying",
        "Long Underlying",
    )
    assert classify_strategy({"legs": [{"action": "SELL", "option_type": "UNDERLYING"}]}) == (
        "short_underlying",
        "Short Underlying",
    )


def test_engine_underlying_substrategy_end_to_end(tmp_path):
    # Create minimal synthetic underlying index CSV (3 days: 110 -> 115 -> 95)
    index_csv = tmp_path / "index.csv"
    index_csv.write_text(
        "date,close,high,low,open\n"
        "2025-01-02,110.0,111.0,109.0,110.0\n"
        "2025-01-03,115.0,116.0,114.0,115.0\n"
        "2025-01-06,95.0,96.0,94.0,95.0\n"
    )
    options_dir = tmp_path / "options"
    options_dir.mkdir()
    # Minimal 2025 options parquet so DataLoader loads trading dates cleanly
    df_opt = pl.DataFrame(
        {
            "quote_date": [date(2025, 1, 2), date(2025, 1, 3), date(2025, 1, 6)],
            "expire_date": [date(2025, 2, 21), date(2025, 2, 21), date(2025, 2, 21)],
            "option_type": ["P", "P", "P"],
            "strike": [100.0, 100.0, 100.0],
            "bid": [1.0, 0.8, 3.0],
            "ask": [1.2, 1.0, 3.4],
            "delta": [-0.20, -0.15, -0.45],
            "gamma": [0.01, 0.01, 0.02],
            "theta": [-0.05, -0.05, -0.06],
            "vega": [0.10, 0.10, 0.12],
            "implied_volatility": [0.20, 0.19, 0.25],
            "underlying_last": [110.0, 115.0, 95.0],
        }
    )
    df_opt.write_parquet(options_dir / "spx_eod_2025.parquet")

    cfg = BacktestConfig(
        symbol="SPY",
        start_date=date(2025, 1, 2),
        end_date=date(2025, 1, 6),
        initial_capital=10000.0,
        slippage=0.0,
        index_file_path=str(index_csv),
        options_dir=str(options_dir),
        sub_strategies=[
            SubStrategyConfig(
                id="sub_underlying",
                name="Trend Underlying",
                allocation_pct=1.0,
                activation_rules=["close > 100"],
                force_exit_on_deactivate=True,
                legs=[LegConfig(action="BUY", option_type="UNDERLYING")],
                sizing_mode="RISK_PCT",
                risk_pct=0.50,  # 50% of 10,000 = 5,000 -> int(5000 / 110) = 45 shares
                exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=None),
            )
        ],
    )

    engine = BacktestEngine(cfg)
    engine.run()

    assert len(engine.portfolio.closed_trades) == 1
    trade = engine.portfolio.closed_trades[0]
    assert trade.legs[0].option_type == "UNDERLYING"
    assert trade.legs[0].contracts == 45
    assert trade.exit_reason == "Regime Deactivated"
    # Entry 110 -> Exit 95 => -15 * 45 = -675
    assert trade.realized_pnl == pytest.approx(-675.0)


def test_agent_config_mutator_and_sanitizer_for_underlying(tmp_path):
    from backtester.agent.config_mutator import apply_config_overrides, prepare_clean_config

    index_csv = tmp_path / "index.csv"
    index_csv.write_text("date,close,high,low,open\n2025-01-02,100.0,101.0,99.0,100.0\n")
    options_dir = tmp_path / "options"
    options_dir.mkdir()

    base_cfg = {
        "symbol": "SPY",
        "start_date": "2025-01-02",
        "end_date": "2025-01-03",
        "initial_capital": 10000.0,
        "index_file_path": str(index_csv),
        "options_dir": str(options_dir),
        "legs": [{"action": "BUY", "option_type": "UNDERLYING", "contracts": 1}],
        "exit_rules": {"profit_target_pct": None, "stop_loss_pct": None, "dte_limit": 2},
        "roll_rules": [{"trigger_event": "DTE", "trigger_value": 21.0, "roll_action": "ROLL_OUT", "target_dte": 30}],
    }

    # Mutating target_dte / target_delta must NOT corrupt UNDERLYING legs
    mutated = apply_config_overrides(base_cfg, {"target_dte": 45, "target_delta": 0.25, "stop_loss_pct": 0.10})
    assert mutated["legs"][0]["option_type"] == "UNDERLYING"
    assert mutated["exit_rules"]["stop_loss_pct"] == 0.10

    # prepare_clean_config must logic-gate roll_rules, dte_limit, target_delta, target_dte
    clean = prepare_clean_config(mutated, set(BacktestConfig.model_fields.keys()))
    assert clean["legs"][0]["target_delta"] is None
    assert clean["legs"][0]["target_dte"] is None
    assert clean["roll_rules"] == []
    assert clean["exit_rules"]["dte_limit"] is None
    validated = BacktestConfig(**clean)
    assert validated.legs[0].option_type == "UNDERLYING"

