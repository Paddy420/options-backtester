import os
import sqlite3
from datetime import date, timedelta
import polars as pl
import pytest
from fastapi.testclient import TestClient

from backtester.config import EntryFilters
from backtester.experiment_store import ExperimentStore
from backtester.metrics import evaluate_custom_regime_on_series
from backtester.portfolio import Leg, Trade
from backtester.rule_parser import parse_and_rewrite_rule
from backtester.signal_engine import SignalEngine
from server.main import app


def test_signal_engine_no_lookahead_on_vix_rfr_atr_and_reverse_sorted_input(tmp_path):
    spx_dir = tmp_path / "SPX"
    vix_dir = tmp_path / "VIX"
    rfr_dir = tmp_path / "RFR"
    spx_dir.mkdir()
    vix_dir.mkdir()
    rfr_dir.mkdir()

    # Reverse-chronological index dates (newest first) to verify sorting BEFORE forward_fill
    dates = [date(2023, 1, 2) + timedelta(days=i) for i in range(6)]
    idx_file = spx_dir / "spx_index_history.csv"
    pl.DataFrame({
        "quote_date": [d.isoformat() for d in reversed(dates)],
        "underlying_last": [4050.0, 4040.0, 4030.0, 4020.0, 4010.0, 4000.0],
        "high": [4150.0, 4050.0, 4040.0, 4030.0, 4020.0, 4005.0],
        "low": [3950.0, 4030.0, 4020.0, 4010.0, 4000.0, 3995.0],
    }).write_csv(idx_file)

    # VIX starts only on day 3 (index 2) -> days 0 & 1 MUST remain null (no backward_fill lookahead!)
    # Day 4 is missing -> forward_fill from day 3 (20.0), NOT backward from day 5 (40.0)!
    pl.DataFrame({
        "quote_date": [dates[2].isoformat(), dates[4].isoformat()],
        "vix": [20.0, 40.0],
    }).write_csv(vix_dir / "vix_index_history.csv")

    # RFR starts on day 3 (0.05) -> days 0 & 1 MUST be 0.0 (no backward_fill lookahead!)
    pl.DataFrame({
        "quote_date": [dates[2].isoformat()],
        "rfr": [0.05],
    }).write_csv(rfr_dir / "rfr_index_history.csv")

    se = SignalEngine(str(idx_file), EntryFilters())
    df = se.precalculate_indicators(["atr(5)", "vix > 15"])

    # Sorted chronologically
    assert df["quote_date"].to_list() == dates
    # VIX: [None, None, 20.0, 20.0, 40.0, 40.0]
    vix_list = df["vix"].to_list()
    assert vix_list[0] is None and vix_list[1] is None
    assert vix_list[2] == pytest.approx(20.0)
    assert vix_list[3] == pytest.approx(20.0)
    assert vix_list[4] == pytest.approx(40.0)
    assert vix_list[5] == pytest.approx(40.0)

    # RFR: [0.0, 0.0, 0.05, 0.05, 0.05, 0.05]
    rfr_list = df["rfr"].to_list()
    assert rfr_list[0] == pytest.approx(0.0)
    assert rfr_list[1] == pytest.approx(0.0)
    assert rfr_list[2] == pytest.approx(0.05)

    # ATR(5) on day 0 must be day 0's own TR (4005 - 3995 = 10.0), NOT polluted by day 5's huge 200-pt TR!
    atr_list = df["atr_5"].to_list()
    assert atr_list[0] == pytest.approx(10.0)
    assert atr_list[5] > atr_list[0]


def test_vix_rank_warmup_is_null_not_zero(tmp_path):
    spx_dir = tmp_path / "SPX"
    vix_dir = tmp_path / "VIX"
    spx_dir.mkdir()
    vix_dir.mkdir()

    dates = [date(2023, 1, 2) + timedelta(days=i) for i in range(10)]
    idx_file = spx_dir / "spx_index_history.csv"
    pl.DataFrame({
        "quote_date": [d.isoformat() for d in dates],
        "underlying_last": [4000.0 + i for i in range(10)],
    }).write_csv(idx_file)
    pl.DataFrame({
        "quote_date": [d.isoformat() for d in dates],
        "vix": [20.0 + i for i in range(10)],
    }).write_csv(vix_dir / "vix_index_history.csv")

    se = SignalEngine(str(idx_file), EntryFilters(custom_entry_rules=["vix_rank < 0.2"]))
    df = se.precalculate_indicators(["vix_rank < 0.2"])
    # Fewer than 252 rows -> all vix_rank must be None, so "vix_rank < 0.2" must NOT fire!
    assert all(v is None for v in df["vix_rank"].to_list())
    assert se.generate_entry_signals() == set()


def test_rule_parser_functions_and_signal_engine_eval(tmp_path):
    # Multi-arg functions without spaces must not be corrupted by decimal-comma replacement
    pl_e, py_e, _ = parse_and_rewrite_rule("vix > min(15,20) and abs(close - sma(20)) < max(10,25) and round(vix,1) > 1,5")
    assert "min(15, 20)" in pl_e or "min(15,20)" in pl_e
    assert "max(10, 25)" in pl_e or "max(10,25)" in pl_e
    assert "round(" in pl_e
    assert "1.5" in pl_e and "1.5" in py_e

    # Zero-period indicator must raise ValueError
    with pytest.raises(ValueError, match="positive period"):
        parse_and_rewrite_rule("close > sma(0)")

    # Polars entry evaluation with abs/min/max/round actually executes
    spx_dir = tmp_path / "SPX"
    vix_dir = tmp_path / "VIX"
    spx_dir.mkdir()
    vix_dir.mkdir()
    dates = [date(2023, 1, 2) + timedelta(days=i) for i in range(5)]
    idx_file = spx_dir / "spx_index_history.csv"
    pl.DataFrame({
        "quote_date": [d.isoformat() for d in dates],
        "underlying_last": [4000.0, 4010.0, 4020.0, 4030.0, 4040.0],
    }).write_csv(idx_file)
    pl.DataFrame({
        "quote_date": [d.isoformat() for d in dates],
        "vix": [12.0, 18.0, 22.0, 14.0, 25.0],
    }).write_csv(vix_dir / "vix_index_history.csv")

    se = SignalEngine(
        str(idx_file),
        EntryFilters(custom_entry_rules=["abs(vix - 20) <= min(3,5) and round(vix,0) >= max(17,18)"]),
    )
    sigs = se.generate_entry_signals()
    # vix=18 (|18-20|=2 <= 3, >=18) and vix=22 (|22-20|=2 <= 3, >=18) match!
    assert sigs == {dates[1], dates[2]}


def test_regime_hold_mode_has_no_1day_lookahead_bias():
    # Day 0: VIX=15, equity=100k
    # Day 1: Crash! equity drops to 90k (-10%) AND VIX spikes to 30 at Day 1 close
    # Day 2: Calm at VIX=30, equity stays 90k (0%)
    series = [
        {"d": "2023-01-02", "eq": 100_000.0, "u": 4000.0, "v": 15.0, "r": 0.0, "a": 1},
        {"d": "2023-01-03", "eq": 90_000.0, "u": 3600.0, "v": 30.0, "r": 0.0, "a": 1},
        {"d": "2023-01-04", "eq": 90_000.0, "u": 3600.0, "v": 30.0, "r": 0.0, "a": 1},
    ]
    res = evaluate_custom_regime_on_series(series, condition="vix < 20", mode="hold")
    # The -10% crash return on Day 0->Day 1 MUST be attributed to vix < 20 (known at Day 0 close = 15),
    # NOT excluded via Day 1's ex-post VIX=30!
    assert res["strategy_return_pct"] == pytest.approx(-10.0)


def test_experiment_store_migration7_preserves_trades_closes_conns_and_guards_cycles(tmp_path):
    db_path = str(tmp_path / "exp.db")
    store = ExperimentStore(db_path=db_path)
    sess_id = store.create_session("Dedup Test", session_id="sess_dedup")

    t1 = Trade("T1", date(2023, 6, 1), [Leg("SELL", "P", 4200.0, date(2023, 6, 30), 10.0, 1)])
    t1.exit_date = date(2023, 6, 15)
    t1.legs[0].exit_price = 5.0

    h1 = store.save_hypothesis(sess_id, "Real Run", "has trades")
    real_run_id = store.save_run_result(
        hypothesis_id=h1,
        config_dict={"legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.2, "target_dte": 30}]},
        policy_code=None,
        metrics={"sharpe_ratio": 1.5, "cagr": 12.0, "total_trades": 1},
        closed_trades=[t1],
        config_hash="deadbeef12345678",
    )
    store.save_run_regime_cache(real_run_id, {"vix_regime_breakdown": {}}, [{"d": "2023-06-01", "eq": 100000.0}])

    # Simulate an empty newer duplicate row with the same config_hash
    h2 = store.save_hypothesis(sess_id, "Empty Dedup Run", "no trades")
    empty_run_id = store.save_run_result(
        hypothesis_id=h2,
        config_dict={"legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.2, "target_dte": 30}]},
        policy_code=None,
        metrics={"sharpe_ratio": 1.5, "cagr": 12.0, "total_trades": 1},
        closed_trades=[],
        config_hash="deadbeef12345678",
    )

    # Re-initializing ExperimentStore runs Migration #7 -> MUST keep real_run_id and delete empty_run_id!
    store2 = ExperimentStore(db_path=db_path)
    with store2._get_connection() as conn:
        remaining = [r["id"] for r in conn.execute("SELECT id FROM run_metrics").fetchall()]
        ts_count = conn.execute("SELECT COUNT(*) FROM trade_summaries WHERE run_id = ?", (real_run_id,)).fetchone()[0]
    assert remaining == [real_run_id]
    assert ts_count == 1

    # Verify _ClosingConnection actually closed `conn` upon exiting `with` block
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")

    # Verify deleting real_run_id also deletes run_regime_cache
    assert store2.delete_run(real_run_id) is True
    with store2._get_connection() as conn:
        rc_left = conn.execute("SELECT COUNT(*) FROM run_regime_cache WHERE run_id = ?", (real_run_id,)).fetchone()[0]
    assert rc_left == 0

    # Verify get_hypothesis_lineage handles cycles without infinite loop
    ha = store2.save_hypothesis(sess_id, "A", "r")
    hb = store2.save_hypothesis(sess_id, "B", "r", parent_id=ha)
    with store2._get_connection() as conn:
        conn.execute("UPDATE hypotheses SET parent_id = ? WHERE id = ?", (hb, ha))
    lineage = store2.get_hypothesis_lineage(hb)
    assert len(lineage) == 2


def test_recheck_corrupt_runs_invalid_run_ids_returns_400():
    client = TestClient(app)
    resp = client.post(
        "/api/experiments/recheck-corrupt-runs?dry_run=true&run_ids=abc,123",
        auth=("admin", "options2026"),
    )
    assert resp.status_code == 400
