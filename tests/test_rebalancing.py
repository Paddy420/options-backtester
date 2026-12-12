import os
from datetime import date, timedelta
import polars as pl
import pytest

from backtester.config import (
    BacktestConfig,
    EntryFilters,
    ExitRules,
    LegConfig,
    RebalanceConfig,
    SubStrategyConfig,
    compute_config_hash,
)
from backtester.engine import BacktestEngine
from backtester.portfolio import Leg, Portfolio, Trade
from backtester.api import execute_backtest_with_metrics, run_backtest_service


def _create_mock_dataset(tmp_path, rows_index, rows_options):
    index_file = os.path.join(tmp_path, "index_history.csv")
    options_dir = os.path.join(tmp_path, "options_parquet")
    os.makedirs(options_dir, exist_ok=True)

    pl.DataFrame(rows_index).write_csv(index_file)
    pl.DataFrame(rows_options).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))
    return index_file, options_dir


def test_rebalance_config_opt_in_and_hash_backwards_compatibility(tmp_path):
    base = {
        "symbol": "SPX",
        "start_date": "2023-01-03",
        "end_date": "2023-06-30",
        "initial_capital": 100000.0,
        "index_file_path": str(tmp_path / "idx.csv"),
        "options_dir": str(tmp_path / "opts"),
        "legs": [{"action": "BUY", "option_type": "UNDERLYING", "contracts": 1}],
    }
    cfg_none = BacktestConfig(**base)
    assert cfg_none.rebalance is None

    cfg_disabled = BacktestConfig(**{**base, "rebalance": {"enabled": False, "frequency": "MONTHLY"}})
    assert cfg_disabled.rebalance is not None and cfg_disabled.rebalance.enabled is False

    # Disabled rebalance MUST produce the exact same hash as omitted rebalance
    assert compute_config_hash(cfg_none) == compute_config_hash(cfg_disabled)

    cfg_enabled = BacktestConfig(**{**base, "rebalance": {"enabled": True, "trigger_mode": "CALENDAR", "frequency": "MONTHLY"}})
    assert compute_config_hash(cfg_enabled) != compute_config_hash(cfg_none)

    # DRIFT mode requires drift_threshold_pct > 0 when enabled
    with pytest.raises(ValueError, match="drift_threshold_pct"):
        RebalanceConfig(enabled=True, trigger_mode="DRIFT", drift_threshold_pct=None)

    with pytest.raises(ValueError, match="drift_threshold_pct"):
        RebalanceConfig(enabled=True, trigger_mode="CALENDAR_OR_DRIFT", drift_threshold_pct=0.0)


def test_portfolio_adjust_units_underlying_and_butterfly_invariants():
    # 1. Underlying long TRIM & TOP_UP equity invariant
    p = Portfolio(100000.0)
    leg = Leg("BUY", "UNDERLYING", None, None, entry_price=100.0, contracts=500)
    t = p.enter_trade("T1", date(2023, 1, 3), [leg], slippage=0.10, underlying_last=100.0)

    # Price rallies to 120.0
    leg.current_price = 120.0
    eq_before = p.get_total_equity()
    res_trim = p.adjust_trade_units(t, -100, slippage=0.10)
    eq_after = p.get_total_equity()

    assert leg.contracts == 400
    assert res_trim["units_before"] == 500
    assert res_trim["units_after"] == 400
    assert abs((eq_before - eq_after) - res_trim["slippage_cost"]) < 1e-6
    assert t.closed_legs_pnl == pytest.approx(res_trim["realized_pnl"], abs=1e-6)

    # Price drops to 90.0 -> TOP_UP 150 shares
    leg.current_price = 90.0
    eq_before2 = p.get_total_equity()
    res_up = p.adjust_trade_units(t, 150, slippage=0.10)
    eq_after2 = p.get_total_equity()

    assert leg.contracts == 550
    assert abs((eq_before2 - eq_after2) - res_up["slippage_cost"]) < 1e-6
    # Weighted average entry price check
    expected_avg = (100.10 * 400 + 90.10 * 150) / 550
    assert leg.entry_price == pytest.approx(expected_avg, abs=1e-6)

    # 2. Multi-leg 1:2:1 butterfly ratio preservation
    p2 = Portfolio(100000.0)
    b_legs = [
        Leg("BUY", "P", 3950.0, date(2023, 3, 17), entry_price=5.0, contracts=3),
        Leg("SELL", "P", 4000.0, date(2023, 3, 17), entry_price=10.0, contracts=6),
        Leg("BUY", "P", 4050.0, date(2023, 3, 17), entry_price=17.0, contracts=3),
    ]
    bt = p2.enter_trade("B1", date(2023, 1, 3), b_legs, slippage=0.05, underlying_last=4000.0)
    assert bt.get_unit_structure() == (3, [1, 2, 1])

    b_legs[0].current_price = 6.0
    b_legs[1].current_price = 11.0
    b_legs[2].current_price = 19.0
    eq_b_before = p2.get_total_equity()
    res_b = p2.adjust_trade_units(bt, -1, slippage=0.05)
    eq_b_after = p2.get_total_equity()

    assert [l.contracts for l in bt.legs] == [2, 4, 2]
    assert bt.get_unit_structure() == (2, [1, 2, 1])
    assert abs((eq_b_before - eq_b_after) - res_b["slippage_cost"]) < 1e-6


def test_underlying_calendar_and_drift_rebalancing(tmp_path):
    # Price starts at 100 in Jan, rallies to 160 in Feb (overweight -> TRIM), drops to 80 in Mar (underweight -> TOP_UP)
    dates = [
        date(2023, 1, 10),
        date(2023, 1, 20),
        date(2023, 2, 1),   # Month boundary -> rally
        date(2023, 2, 15),
        date(2023, 3, 1),   # Month boundary -> dip
    ]
    spots = [100.0, 105.0, 160.0, 155.0, 80.0]

    rows_index = {"quote_date": [d.isoformat() for d in dates], "underlying_last": spots}
    rows_options = [
        {
            "quote_date": d,
            "underlying_last": s,
            "expire_date": date(2023, 6, 16),
            "dte": (date(2023, 6, 16) - d).days,
            "strike": round(s, 0),
            "option_type": "P",
            "bid": 5.0,
            "ask": 5.2,
            "last": 5.1,
            "delta": -0.30,
            "gamma": 0.01,
            "theta": -0.05,
            "vega": 0.10,
            "implied_volatility": 0.20,
        }
        for d, s in zip(dates, spots)
    ]
    index_file, options_dir = _create_mock_dataset(tmp_path, rows_index, rows_options)

    sub_cfg = SubStrategyConfig(
        id="core",
        name="Core Underlying",
        allocation_pct=0.50,
        legs=[LegConfig(action="BUY", option_type="UNDERLYING", target_dte=None, contracts=1)],
        entry_filters=EntryFilters(max_entries_per_month=1),
        exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=None),
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
    )

    # 1. CALENDAR MONTHLY rebalancing
    cfg_cal = BacktestConfig(
        symbol="SPX",
        start_date=dates[0],
        end_date=dates[-1],
        initial_capital=100000.0,
        slippage=0.05,
        index_file_path=index_file,
        options_dir=options_dir,
        earn_interest=False,
        sub_strategies=[sub_cfg],
        rebalance=RebalanceConfig(enabled=True, trigger_mode="CALENDAR", frequency="MONTHLY"),
    )
    res_cal = run_backtest_service(cfg_cal.model_dump())
    assert res_cal.rebalance_summary is not None
    assert res_cal.rebalance_summary.total_events == 2
    assert res_cal.rebalance_events[0].date == date(2023, 2, 1)
    assert res_cal.rebalance_events[0].action == "TRIM"
    assert res_cal.rebalance_events[1].date == date(2023, 3, 1)
    assert res_cal.rebalance_events[1].action == "TOP_UP"
    # Trade count must NOT be inflated by trims
    assert res_cal.trade_metrics.total_trades == 0  # still open

    # 2. Without rebalance -> no rebalance events, summary is None
    cfg_no_reb = BacktestConfig(
        symbol="SPX",
        start_date=dates[0],
        end_date=dates[-1],
        initial_capital=100000.0,
        slippage=0.05,
        index_file_path=index_file,
        options_dir=options_dir,
        earn_interest=False,
        sub_strategies=[sub_cfg],
    )
    _, _, metrics_no_reb = execute_backtest_with_metrics(cfg_no_reb)
    assert "rebalance_summary" not in metrics_no_reb
    assert "rebalance_events" not in metrics_no_reb


def test_options_active_scaling_and_min_dte_guardrail(tmp_path):
    # Option trade opened on Jan 2 with 40 DTE (exp Feb 11).
    # We test:
    # - scale_open_options=False -> no scaling
    # - scale_open_options=True -> scales on Feb 1 (10 DTE >= 7) or blocked if min_dte_for_scale_up=15
    dates = [
        date(2023, 1, 2),
        date(2023, 1, 15),
        date(2023, 2, 1),   # 10 DTE remaining
    ]
    exp = date(2023, 2, 11)
    rows_index = {"quote_date": [d.isoformat() for d in dates], "underlying_last": [4000.0, 4000.0, 4000.0]}
    rows_options = []
    for d in dates:
        dte = (exp - d).days
        rows_options.extend([
            {
                "quote_date": d,
                "underlying_last": 4000.0,
                "expire_date": exp,
                "dte": dte,
                "strike": 3900.0,
                "option_type": "P",
                "bid": 10.0,
                "ask": 10.0,
                "last": 10.0,
                "delta": -0.25,
                "gamma": 0.01,
                "theta": -0.05,
                "vega": 0.10,
                "implied_volatility": 0.20,
            },
            {
                "quote_date": d,
                "underlying_last": 4000.0,
                "expire_date": exp,
                "dte": dte,
                "strike": 3850.0,
                "option_type": "P",
                "bid": 5.0,
                "ask": 5.0,
                "last": 5.0,
                "delta": -0.15,
                "gamma": 0.01,
                "theta": -0.03,
                "vega": 0.08,
                "implied_volatility": 0.20,
            },
        ])
    index_file, options_dir = _create_mock_dataset(tmp_path, rows_index, rows_options)

    def _build_engine(scale_opts: bool, min_dte: int):
        cfg = BacktestConfig(
            symbol="SPX",
            start_date=dates[0],
            end_date=dates[-1],
            initial_capital=100000.0,
            slippage=0.0,
            index_file_path=index_file,
            options_dir=options_dir,
            earn_interest=False,
            legs=[
                LegConfig(action="SELL", option_type="P", target_delta=0.25, target_dte=40, contracts=1),
                LegConfig(action="BUY", option_type="P", strike_offset=-50.0, target_dte=40, contracts=1),
            ],
            entry_filters=EntryFilters(weekdays=[0], min_days_between_entries=30),
            exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=2),
            sizing_mode="RISK_PCT",
            risk_pct=0.10,  # 10% of 100k = 10k -> 50pt spread = 5k margin -> 2 contracts initially
            rebalance=RebalanceConfig(
                enabled=True,
                trigger_mode="CALENDAR",
                frequency="MONTHLY",
                scale_open_options=scale_opts,
                min_dte_for_scale_up=min_dte,
            ),
        )
        return BacktestEngine(cfg)

    # Inject extra cash right before Feb 1 via a small subclass hook to test TOP_UP scaling
    class _EquityBoostEngine(BacktestEngine):
        def _run_rebalancing(self, prev_date, quote_date, spot_price):
            if quote_date == date(2023, 2, 1):
                self.portfolio.cash += 100000.0  # Double equity -> target jumps from 2 to 4 contracts
            return super()._run_rebalancing(prev_date, quote_date, spot_price)

    # 1. scale_open_options=False -> no events
    eng_off = _EquityBoostEngine(_build_engine(False, 7).config)
    eng_off.run()
    assert len(eng_off.rebalance_events) == 0
    assert eng_off.portfolio.active_trades[0].legs[0].contracts == 2

    # 2. scale_open_options=True, min_dte=15 (> 10 DTE) -> TOP_UP blocked by guardrail
    eng_guard = _EquityBoostEngine(_build_engine(True, 15).config)
    eng_guard.run()
    assert len(eng_guard.rebalance_events) == 0
    assert eng_guard.portfolio.active_trades[0].legs[0].contracts == 2

    # 3. scale_open_options=True, min_dte=7 (<= 10 DTE) -> TOP_UP executes from 2 to 4 contracts
    eng_on = _EquityBoostEngine(_build_engine(True, 7).config)
    eng_on.run()
    assert len(eng_on.rebalance_events) == 1
    assert eng_on.rebalance_events[0]["action"] == "TOP_UP"
    assert eng_on.rebalance_events[0]["units_before"] == 2
    assert eng_on.rebalance_events[0]["units_after"] == 4
    assert eng_on.portfolio.active_trades[0].legs[0].contracts == 4


def test_two_phase_trim_before_top_up_under_tight_margin(tmp_path):
    # Portfolio starts at 100k with max_margin_usage_pct=1.0:
    # Sub A (50%) buys 500 shares @ 100 = 50k.
    # Sub B (50%) buys 500 shares @ 100 = 50k.
    # On Feb 1: Sub A rallies to 140 (70k), Sub B drops to 60 (30k) — simulated directly on Portfolio!
    # Total equity = 100k, total margin = 100k (100% utilized, 0 headroom!).
    # Phase 1 MUST trim Sub A first (releasing 20k margin) so Phase 2 can top up Sub B!
    dates = [date(2023, 1, 10), date(2023, 2, 1)]
    rows_index = {"quote_date": [d.isoformat() for d in dates], "underlying_last": [100.0, 100.0]}
    rows_options = [
        {
            "quote_date": d,
            "underlying_last": 100.0,
            "expire_date": date(2023, 6, 16),
            "dte": 120,
            "strike": 100.0,
            "option_type": "P",
            "bid": 1.0,
            "ask": 1.0,
            "last": 1.0,
            "delta": -0.2,
            "gamma": 0.01,
            "theta": -0.01,
            "vega": 0.05,
            "implied_volatility": 0.2,
        }
        for d in dates
    ]
    index_file, options_dir = _create_mock_dataset(tmp_path, rows_index, rows_options)

    sub_a = SubStrategyConfig(
        id="sub_a",
        name="Sub A",
        allocation_pct=0.50,
        legs=[LegConfig(action="BUY", option_type="UNDERLYING", target_dte=None, contracts=1)],
        exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=None),
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
    )
    sub_b = SubStrategyConfig(
        id="sub_b",
        name="Sub B",
        allocation_pct=0.50,
        legs=[LegConfig(action="BUY", option_type="UNDERLYING", target_dte=None, contracts=1)],
        exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=None),
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
    )
    cfg = BacktestConfig(
        symbol="SPX",
        start_date=dates[0],
        end_date=dates[-1],
        initial_capital=100000.0,
        slippage=0.0,
        max_margin_usage_pct=1.0,
        index_file_path=index_file,
        options_dir=options_dir,
        earn_interest=False,
        sub_strategies=[sub_a, sub_b],
        rebalance=RebalanceConfig(enabled=True, trigger_mode="CALENDAR", frequency="MONTHLY"),
    )
    eng = BacktestEngine(cfg)
    t_a = eng.portfolio.enter_trade(
        "TA", dates[0], [Leg("BUY", "UNDERLYING", None, None, 100.0, contracts=500)], 0.0, 100.0, strategy_id="sub_a", strategy_name="Sub A"
    )
    t_b = eng.portfolio.enter_trade(
        "TB", dates[0], [Leg("BUY", "UNDERLYING", None, None, 100.0, contracts=500)], 0.0, 100.0, strategy_id="sub_b", strategy_name="Sub B"
    )
    # Simulate divergent prices: Sub A up to 140 (70k), Sub B down to 60 (30k)
    t_a.legs[0].current_price = 140.0
    t_b.legs[0].current_price = 60.0

    # Call _run_rebalancing directly with spot_price=0 so it uses each leg's current_price
    eng._run_rebalancing(dates[0], dates[1], spot_price=0.0)

    assert len(eng.rebalance_events) == 2
    assert eng.rebalance_events[0]["strategy_id"] == "sub_a"
    assert eng.rebalance_events[0]["action"] == "TRIM"
    assert eng.rebalance_events[1]["strategy_id"] == "sub_b"
    assert eng.rebalance_events[1]["action"] == "TOP_UP"
    assert t_a.legs[0].contracts < 500
    assert t_b.legs[0].contracts > 500


def test_drift_mode_and_calendar_band_filtering(tmp_path):
    # Jan 10: spot 100 -> 50% alloc buys 500 shares ($50k / $100k)
    # Jan 15: spot 104 -> $52k / $102k -> target $51k -> rel drift = +1.96% (below 10%)
    # Jan 20: spot 130 -> $65k / $115k -> target $57.5k -> rel drift = +13.04% (>= 10% -> DRIFT triggers mid-month!)
    # Feb 1:  spot 132 -> small drift (< 10% -> CALENDAR+Band skips!)
    dates = [
        date(2023, 1, 10),
        date(2023, 1, 15),
        date(2023, 1, 20),
        date(2023, 2, 1),
    ]
    spots = [100.0, 104.0, 130.0, 132.0]
    rows_index = {"quote_date": [d.isoformat() for d in dates], "underlying_last": spots}
    rows_options = [
        {
            "quote_date": d,
            "underlying_last": s,
            "expire_date": date(2023, 6, 16),
            "dte": 120,
            "strike": round(s, 0),
            "option_type": "P",
            "bid": 2.0,
            "ask": 2.0,
            "last": 2.0,
            "delta": -0.25,
            "gamma": 0.01,
            "theta": -0.02,
            "vega": 0.05,
            "implied_volatility": 0.2,
        }
        for d, s in zip(dates, spots)
    ]
    index_file, options_dir = _create_mock_dataset(tmp_path, rows_index, rows_options)
    sub_cfg = SubStrategyConfig(
        id="core",
        name="Core",
        allocation_pct=0.50,
        legs=[LegConfig(action="BUY", option_type="UNDERLYING", target_dte=None, contracts=1)],
        entry_filters=EntryFilters(max_entries_per_month=1),
        exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=None),
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
    )

    # 1. Pure DRIFT mode (10% threshold): triggers immediately on Jan 20, skips Jan 15 and Feb 1
    cfg_drift = BacktestConfig(
        symbol="SPX",
        start_date=dates[0],
        end_date=dates[-1],
        initial_capital=100000.0,
        slippage=0.0,
        index_file_path=index_file,
        options_dir=options_dir,
        earn_interest=False,
        sub_strategies=[sub_cfg],
        rebalance=RebalanceConfig(enabled=True, trigger_mode="DRIFT", drift_threshold_pct=0.10),
    )
    res_drift = run_backtest_service(cfg_drift.model_dump())
    assert len(res_drift.rebalance_events) == 1
    assert res_drift.rebalance_events[0].date == date(2023, 1, 20)
    assert res_drift.rebalance_events[0].trigger == "DRIFT"

    # 2. CALENDAR + Band (20% threshold): Jan 20 not calendar day, Feb 1 drift is ~13.7% (< 20%) -> 0 events!
    cfg_band = BacktestConfig(
        symbol="SPX",
        start_date=dates[0],
        end_date=dates[-1],
        initial_capital=100000.0,
        slippage=0.0,
        index_file_path=index_file,
        options_dir=options_dir,
        earn_interest=False,
        sub_strategies=[sub_cfg],
        rebalance=RebalanceConfig(
            enabled=True,
            trigger_mode="CALENDAR",
            frequency="MONTHLY",
            drift_threshold_pct=0.20,
        ),
    )
    res_band = run_backtest_service(cfg_band.model_dump())
    assert len(res_band.rebalance_events) == 0
    assert res_band.rebalance_summary is not None
    assert res_band.rebalance_summary.total_events == 0

