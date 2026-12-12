import pytest
from backtester.strategy_classifier import classify_strategy, KNOWLEDGE_DOMAINS
from backtester.experiment_store import ExperimentStore


def test_canonical_domains_list():
    slugs = [slug for slug, _ in KNOWLEDGE_DOMAINS]
    assert slugs == [
        "00_strategy_general",
        "01_setup_and_legs",
        "02_entry_and_filters",
        "03_exit_and_rolling",
        "04_sizing_and_risk",
        "05_regime_and_stress",
        "06_custom_policy",
        "07_multi_factor",
    ]


def test_single_leg_strategies():
    assert classify_strategy([{"action": "SELL", "option_type": "P", "target_delta": 0.16}])[0] == "naked_put"
    assert classify_strategy([{"action": "SELL", "option_type": "C", "target_delta": 0.16}])[0] == "naked_call"
    assert classify_strategy([{"action": "BUY", "option_type": "P", "target_delta": 0.30}])[0] == "long_put"
    assert classify_strategy([{"action": "BUY", "option_type": "C", "target_delta": 0.30}])[0] == "long_call"


def test_vertical_spreads_offset_and_delta():
    # Put Credit Spread via negative offset
    pcs_offset = [
        {"action": "SELL", "option_type": "P", "target_delta": 0.20, "contracts": 1},
        {"action": "BUY", "option_type": "P", "strike_offset": -25.0, "contracts": 1},
    ]
    assert classify_strategy(pcs_offset)[0] == "put_credit_spread"

    # Put Debit Spread via negative offset (Long higher strike, Short lower strike)
    pds_offset = [
        {"action": "BUY", "option_type": "P", "target_delta": 0.35, "contracts": 1},
        {"action": "SELL", "option_type": "P", "strike_offset": -25.0, "contracts": 1},
    ]
    assert classify_strategy(pds_offset)[0] == "put_debit_spread"

    # Call Credit Spread via positive offset
    ccs_offset = [
        {"action": "SELL", "option_type": "C", "target_delta": 0.20, "contracts": 1},
        {"action": "BUY", "option_type": "C", "strike_offset": 25.0, "contracts": 1},
    ]
    assert classify_strategy(ccs_offset)[0] == "call_credit_spread"

    # Call Debit Spread via positive offset
    cds_offset = [
        {"action": "BUY", "option_type": "C", "target_delta": 0.40, "contracts": 1},
        {"action": "SELL", "option_type": "C", "strike_offset": 25.0, "contracts": 1},
    ]
    assert classify_strategy(cds_offset)[0] == "call_debit_spread"


def test_combinations_and_ratios():
    # Short Strangle
    strangle = [
        {"action": "SELL", "option_type": "P", "target_delta": 0.16, "contracts": 1},
        {"action": "SELL", "option_type": "C", "target_delta": 0.16, "contracts": 1},
    ]
    assert classify_strategy(strangle)[0] == "short_strangle"

    # Short Straddle (ATM)
    straddle = [
        {"action": "SELL", "option_type": "P", "target_delta": 0.50, "contracts": 1},
        {"action": "SELL", "option_type": "C", "target_delta": 0.50, "contracts": 1},
    ]
    assert classify_strategy(straddle)[0] == "short_straddle"

    # Ratio Spread (1x2)
    ratio = [
        {"action": "BUY", "option_type": "P", "target_delta": 0.30, "contracts": 1},
        {"action": "SELL", "option_type": "P", "target_delta": 0.15, "contracts": 2},
    ]
    assert classify_strategy(ratio)[0] == "ratio_spread"

    # 1-1-2 Trade (3 Put legs: 1 BUY, 2 SELL)
    trade_112 = [
        {"action": "BUY", "option_type": "P", "target_delta": 0.25, "contracts": 1},
        {"action": "SELL", "option_type": "P", "strike_offset": -20.0, "contracts": 1},
        {"action": "SELL", "option_type": "P", "target_delta": 0.08, "contracts": 2},
    ]
    assert classify_strategy(trade_112)[0] == "112_trade"

    # Iron Condor
    ic = [
        {"action": "SELL", "option_type": "P", "target_delta": 0.16, "contracts": 1},
        {"action": "BUY", "option_type": "P", "strike_offset": -25.0, "contracts": 1},
        {"action": "SELL", "option_type": "C", "target_delta": 0.16, "contracts": 1},
        {"action": "BUY", "option_type": "C", "strike_offset": 25.0, "contracts": 1},
    ]
    assert classify_strategy(ic)[0] == "iron_condor"

    # Reverse / Debit 4-Leg structure (BUY closer to ATM, SELL further OTM) -> custom, not iron_condor
    reverse_ic = [
        {"action": "BUY", "option_type": "P", "target_delta": 0.25, "contracts": 1},
        {"action": "SELL", "option_type": "P", "strike_offset": -25.0, "contracts": 1},
        {"action": "BUY", "option_type": "C", "target_delta": 0.25, "contracts": 1},
        {"action": "SELL", "option_type": "C", "strike_offset": 25.0, "contracts": 1},
    ]
    assert classify_strategy(reverse_ic)[0] == "custom"


def test_run_level_strategy_filtering_in_leaderboard(tmp_path):
    db_file = str(tmp_path / "test_strat_leaderboard.db")
    store = ExperimentStore(db_path=db_file)
    sess_id = store.create_session("Test Strategy Mutation")

    # Gen 0: Naked Put
    h0 = store.save_hypothesis(sess_id, "Baseline Naked Put", generation=0, kb_hypothesis_id="H001")
    store.save_run_result(
        hypothesis_id=h0,
        config_dict={"legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 45}]},
        policy_code=None,
        metrics={"sharpe_ratio": 1.1, "cagr": 12.0, "max_drawdown_pct": -18.0, "win_rate": 0.85, "total_trades": 10},
        closed_trades=[],
    )

    # Gen 1: Agent mutates legs by adding protective long put -> becomes Put Credit Spread!
    h1 = store.save_hypothesis(sess_id, "Add 25pt protective wing", parent_id=h0, generation=1, kb_hypothesis_id="H001")
    store.save_run_result(
        hypothesis_id=h1,
        config_dict={
            "legs": [
                {"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 45},
                {"action": "BUY", "option_type": "P", "strike_offset": -25.0, "target_dte": 45},
            ]
        },
        policy_code=None,
        metrics={"sharpe_ratio": 1.5, "cagr": 14.0, "max_drawdown_pct": -7.5, "win_rate": 0.82, "total_trades": 10},
        closed_trades=[],
    )

    all_runs = store.get_top_hypotheses(strategy="all")
    assert len(all_runs) == 2

    np_runs = store.get_top_hypotheses(strategy="naked_put")
    assert len(np_runs) == 1
    assert np_runs[0]["strategy_type"] == "naked_put"
    assert np_runs[0]["strategy_label"] == "Naked Put"
    assert np_runs[0]["kb_hypothesis_id"] == "H001"

    pcs_runs = store.get_top_hypotheses(strategy="put_credit_spread")
    assert len(pcs_runs) == 1
    assert pcs_runs[0]["strategy_type"] == "put_credit_spread"
    assert pcs_runs[0]["strategy_label"] == "Put Credit Spread"
