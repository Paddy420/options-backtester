import os
import shutil
import tempfile
from datetime import date
import polars as pl

from backtester.config import (
    BacktestConfig,
    LegConfig,
    EntryFilters,
    ExitRules,
    SubStrategyConfig,
    compute_config_hash,
)
from backtester.engine import BacktestEngine, SubStrategyRuntime
from backtester.agent.config_mutator import (
    apply_config_overrides,
    infer_domains_from_changes,
    VALID_CHAT_PARAM_KEYS,
)


def _make_runtime(temp_dir: str, ef: EntryFilters) -> SubStrategyRuntime:
    index_file = os.path.join(temp_dir, "idx.csv")
    if not os.path.exists(index_file):
        pl.DataFrame({
            "quote_date": ["2023-10-02", "2023-10-03"],
            "underlying_last": [4300.0, 4310.0],
        }).write_csv(index_file)
    sub_cfg = SubStrategyConfig(
        id="test_sub",
        name="Test Sub",
        legs=[LegConfig(action="SELL", option_type="P", target_delta=0.25, target_dte=30, contracts=1)],
        entry_filters=ef,
    )
    return SubStrategyRuntime(cfg=sub_cfg, index_file_path=index_file)


def test_min_days_between_entries_calendar_days():
    temp_dir = tempfile.mkdtemp()
    try:
        rt = _make_runtime(temp_dir, EntryFilters(min_days_between_entries=7))
        assert rt.can_enter_after_throttle(date(2023, 10, 2), 4300.0)[0] is True
        rt.record_entry(date(2023, 10, 2), 4300.0)

        # 1 day, 4 days, 6 days later -> blocked
        assert rt.can_enter_after_throttle(date(2023, 10, 3), 4300.0)[0] is False
        assert rt.can_enter_after_throttle(date(2023, 10, 6), 4300.0)[0] is False
        assert rt.can_enter_after_throttle(date(2023, 10, 8), 4300.0)[0] is False

        # 7 calendar days later -> allowed
        assert rt.can_enter_after_throttle(date(2023, 10, 9), 4300.0)[0] is True
    finally:
        shutil.rmtree(temp_dir)


def test_max_entries_per_week_and_month():
    temp_dir = tempfile.mkdtemp()
    try:
        rt = _make_runtime(temp_dir, EntryFilters(max_entries_per_week=1, max_entries_per_month=2))
        # Week 40 (Mon Oct 2 - Fri Oct 6)
        assert rt.can_enter_after_throttle(date(2023, 10, 2), 4300.0)[0] is True
        rt.record_entry(date(2023, 10, 2), 4300.0)
        assert rt.can_enter_after_throttle(date(2023, 10, 6), 4300.0)[0] is False

        # Week 41 (Mon Oct 9) -> allowed (1st of week, 2nd of month)
        assert rt.can_enter_after_throttle(date(2023, 10, 9), 4300.0)[0] is True
        rt.record_entry(date(2023, 10, 9), 4300.0)

        # Week 42 (Mon Oct 16) -> blocked by max_entries_per_month=2
        assert rt.can_enter_after_throttle(date(2023, 10, 16), 4300.0)[0] is False

        # Next month (Nov 1) -> allowed
        assert rt.can_enter_after_throttle(date(2023, 11, 1), 4300.0)[0] is True
    finally:
        shutil.rmtree(temp_dir)


def test_cooldown_after_exit_and_loss():
    temp_dir = tempfile.mkdtemp()
    try:
        rt = _make_runtime(temp_dir, EntryFilters(cooldown_after_exit_days=2, cooldown_after_loss_days=5))
        # Winning exit on Oct 2 -> 2d exit cooldown, NO loss cooldown
        rt.record_exit(date(2023, 10, 2), realized_pnl=150.0)
        assert rt.can_enter_after_throttle(date(2023, 10, 3), 4300.0)[0] is False
        assert rt.can_enter_after_throttle(date(2023, 10, 4), 4300.0)[0] is True

        # Losing exit on Oct 5 -> 5d loss cooldown
        rt.record_exit(date(2023, 10, 5), realized_pnl=-200.0)
        assert rt.can_enter_after_throttle(date(2023, 10, 7), 4300.0)[0] is False
        assert rt.can_enter_after_throttle(date(2023, 10, 9), 4300.0)[0] is False
        assert rt.can_enter_after_throttle(date(2023, 10, 10), 4300.0)[0] is True
    finally:
        shutil.rmtree(temp_dir)


def test_require_signal_reset_and_spot_move():
    temp_dir = tempfile.mkdtemp()
    try:
        rt = _make_runtime(
            temp_dir,
            EntryFilters(require_signal_reset=True, min_spot_move_pct_since_last_entry=2.0),
        )
        assert rt.can_enter_after_throttle(date(2023, 10, 2), 4000.0)[0] is True
        rt.record_entry(date(2023, 10, 2), 4000.0)

        # Signal still True -> blocked by require_signal_reset
        assert rt.can_enter_after_throttle(date(2023, 10, 3), 4200.0)[0] is False

        # Simulate signal turning False on a day
        rt.waiting_for_signal_reset = False

        # Spot only moved 1.0% (4040 vs 4000) -> blocked by min_spot_move_pct_since_last_entry=2.0
        assert rt.can_enter_after_throttle(date(2023, 10, 4), 4040.0)[0] is False

        # Spot moved 2.5% (4100 vs 4000) -> allowed
        assert rt.can_enter_after_throttle(date(2023, 10, 5), 4100.0)[0] is True
    finally:
        shutil.rmtree(temp_dir)


def test_engine_integration_max_entries_per_week_and_premium_skip():
    temp_dir = tempfile.mkdtemp()
    try:
        index_file = os.path.join(temp_dir, "index_history.csv")
        options_dir = os.path.join(temp_dir, "options_parquet")
        os.makedirs(options_dir, exist_ok=True)

        dates_list = ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"]
        pl.DataFrame({
            "quote_date": dates_list,
            "underlying_last": [4300.0] * 5,
        }).write_csv(index_file)

        records = []
        exp_date = date(2023, 11, 3)
        for i, dt_str in enumerate(dates_list):
            q_date = date.fromisoformat(dt_str)
            # Day 0 (Oct 2): low premium (0.50), Days 1..4 (Oct 3..6): high premium (5.00)
            bid = 0.50 if i == 0 else 5.00
            ask = 0.60 if i == 0 else 5.20
            records.append({
                "quote_date": q_date,
                "underlying_last": 4300.0,
                "expire_date": exp_date,
                "dte": float((exp_date - q_date).days),
                "strike": 4200.0,
                "option_type": "P",
                "bid": bid,
                "ask": ask,
                "last": (bid + ask) / 2.0,
                "volume": 100,
                "implied_volatility": 0.15,
                "delta": -0.25,
                "gamma": 0.002,
                "vega": 0.12,
                "theta": -0.15,
            })
        pl.DataFrame(records).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

        cfg = BacktestConfig(
            symbol="SPX",
            start_date=date(2023, 10, 2),
            end_date=date(2023, 10, 6),
            initial_capital=100000.0,
            slippage=0.05,
            index_file_path=index_file,
            options_dir=options_dir,
            legs=[LegConfig(action="SELL", option_type="P", target_delta=0.25, target_dte=30, contracts=1)],
            entry_filters=EntryFilters(
                weekdays=[0, 1, 2, 3, 4],
                min_entry_premium=2.0,
                max_entries_per_week=1,
            ),
            exit_rules=ExitRules(profit_target_pct=0.99, stop_loss_pct=5.0, dte_limit=0),
            close_open_trades_on_end=True,
        )
        engine = BacktestEngine(cfg)
        _, closed_trades = engine.run()

        # Day 0 skipped due to min_entry_premium=2.0 (should NOT consume weekly quota!),
        # Day 1 opens 1 trade, Days 2..4 blocked by max_entries_per_week=1.
        assert len(closed_trades) == 1
        assert closed_trades[0].entry_date == date(2023, 10, 3)
    finally:
        shutil.rmtree(temp_dir)


def test_agent_mutator_and_config_hash():
    for k in (
        "min_days_between_entries",
        "max_entries_per_week",
        "max_entries_per_month",
        "cooldown_after_exit_days",
        "cooldown_after_loss_days",
        "require_signal_reset",
        "min_spot_move_pct_since_last_entry",
    ):
        assert k in VALID_CHAT_PARAM_KEYS

    dom, sec = infer_domains_from_changes({"max_entries_per_week": 1, "cooldown_after_loss_days": 5})
    assert dom == "02_entry_and_filters"
    assert sec == []

    base = {
        "symbol": "SPX",
        "start_date": "2023-10-02",
        "end_date": "2023-10-06",
        "initial_capital": 100000.0,
        "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30, "contracts": 1}],
        "entry_filters": {"weekdays": [0, 1, 2, 3, 4]},
    }
    h_base = compute_config_hash(base)
    mutated = apply_config_overrides(base, {"max_entries_per_week": 1, "require_signal_reset": True})
    assert mutated["entry_filters"]["max_entries_per_week"] == 1
    assert mutated["entry_filters"]["require_signal_reset"] is True
    assert compute_config_hash(mutated) != h_base
