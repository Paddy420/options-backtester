import os
import shutil
import tempfile
from datetime import date
import pytest
import polars as pl

from backtester.config import (
    BacktestConfig,
    SubStrategyConfig,
    LegConfig,
    EntryFilters,
    ExitRules,
    compute_config_hash,
)
from backtester.api import execute_backtest_with_metrics
from backtester.strategy_classifier import classify_strategy, extract_constituent_strategy_slugs
from backtester.agent.config_mutator import apply_config_overrides, prepare_clean_config
from backtester.experiment_store import ExperimentStore
from backtester.knowledge_store import KnowledgeStore
from backtester.agent.knowledge_curator import record_iteration_observation, finalize_session_knowledge
from backtester.agent.models import HypothesisProposal, StrategyCritique, SessionReview, ValidatedInsight


def _create_synthetic_market(temp_dir: str):
    """Creates 5 trading days of synthetic SPX index + option chains."""
    index_file = os.path.join(temp_dir, "index_history.csv")
    options_dir = os.path.join(temp_dir, "options_parquet")
    os.makedirs(options_dir, exist_ok=True)

    dates_list = ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"]
    underlyings = [4300.0, 4280.0, 4310.0, 4320.0, 4350.0]

    index_df = pl.DataFrame({
        "quote_date": dates_list,
        "underlying_last": underlyings,
    })
    index_df.write_csv(index_file)

    records = []
    expire_date = "2023-11-03"
    for i, dt_str in enumerate(dates_list):
        q_date = date.fromisoformat(dt_str)
        exp_date = date.fromisoformat(expire_date)
        dte = (exp_date - q_date).days

        # Short Call candidate (4400 C, delta 0.30)
        records.append({
            "quote_date": q_date,
            "underlying_last": underlyings[i],
            "expire_date": exp_date,
            "dte": float(dte),
            "strike": 4400.0,
            "option_type": "C",
            "bid": [5.0, 4.0, 2.0, 1.8, 1.5][i],
            "ask": [5.2, 4.2, 2.2, 2.0, 1.7][i],
            "last": [5.1, 4.1, 2.1, 1.9, 1.6][i],
            "volume": 100,
            "implied_volatility": 0.15,
            "delta": 0.30,
            "gamma": 0.002,
            "vega": 0.12,
            "theta": -0.15,
            "rho": 0.01,
        })
        # Long Call wing (4450 C, delta 0.10)
        records.append({
            "quote_date": q_date,
            "underlying_last": underlyings[i],
            "expire_date": exp_date,
            "dte": float(dte),
            "strike": 4450.0,
            "option_type": "C",
            "bid": [1.0, 0.8, 0.4, 0.3, 0.2][i],
            "ask": [1.2, 1.0, 0.6, 0.5, 0.4][i],
            "last": [1.1, 0.9, 0.5, 0.4, 0.3][i],
            "volume": 100,
            "implied_volatility": 0.14,
            "delta": 0.10,
            "gamma": 0.001,
            "vega": 0.06,
            "theta": -0.05,
            "rho": 0.005,
        })
        # Short Put candidate (4200 P, delta -0.25)
        records.append({
            "quote_date": q_date,
            "underlying_last": underlyings[i],
            "expire_date": exp_date,
            "dte": float(dte),
            "strike": 4200.0,
            "option_type": "P",
            "bid": [4.0, 5.0, 1.5, 1.2, 1.0][i],
            "ask": [4.2, 5.2, 1.7, 1.4, 1.2][i],
            "last": [4.1, 5.1, 1.6, 1.3, 1.1][i],
            "volume": 100,
            "implied_volatility": 0.18,
            "delta": -0.25,
            "gamma": 0.003,
            "vega": 0.10,
            "theta": -0.12,
            "rho": -0.01,
        })
        # Long Put wing (4150 P, delta -0.10)
        records.append({
            "quote_date": q_date,
            "underlying_last": underlyings[i],
            "expire_date": exp_date,
            "dte": float(dte),
            "strike": 4150.0,
            "option_type": "P",
            "bid": [1.0, 1.2, 0.3, 0.2, 0.1][i],
            "ask": [1.2, 1.4, 0.5, 0.4, 0.3][i],
            "last": [1.1, 1.3, 0.4, 0.3, 0.2][i],
            "volume": 100,
            "implied_volatility": 0.19,
            "delta": -0.10,
            "gamma": 0.001,
            "vega": 0.05,
            "theta": -0.04,
            "rho": -0.005,
        })

    pl.DataFrame(records).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))
    return index_file, options_dir


def test_config_validation_and_hash_stability():
    # Single strategy config hash stability
    single_dict = {
        "start_date": "2023-10-02",
        "end_date": "2023-10-06",
        "initial_capital": 100000.0,
        "index_file_path": "dummy_index.csv",
        "options_dir": "dummy_options",
        "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30}],
    }
    cfg_single = BacktestConfig(**single_dict)
    assert compute_config_hash(cfg_single.model_dump()) == compute_config_hash(cfg_single)

    # Composite strategy without top-level legs succeeds
    comp_dict = {
        "start_date": "2023-10-02",
        "end_date": "2023-10-06",
        "initial_capital": 100000.0,
        "index_file_path": "dummy_index.csv",
        "options_dir": "dummy_options",
        "sub_strategies": [
            {
                "id": "sub_1",
                "name": "Put Credit Spread",
                "allocation_pct": 0.6,
                "legs": [
                    {"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30},
                    {"action": "BUY", "option_type": "P", "target_delta": 0.10, "target_dte": 30},
                ],
            },
            {
                "id": "sub_2",
                "name": "Call Credit Spread",
                "allocation_pct": 0.4,
                "legs": [
                    {"action": "SELL", "option_type": "C", "target_delta": 0.30, "target_dte": 30},
                    {"action": "BUY", "option_type": "C", "target_delta": 0.10, "target_dte": 30},
                ],
            },
        ],
    }
    cfg_comp = BacktestConfig(**comp_dict)
    assert len(cfg_comp.sub_strategies) == 2
    assert compute_config_hash(comp_dict) != compute_config_hash(single_dict)

    slug, label = classify_strategy(comp_dict)
    assert slug == "composite"
    assert label == "Composite Strategy"
    constituents = extract_constituent_strategy_slugs(comp_dict)
    assert constituents == ["put_credit_spread", "call_credit_spread"]


def test_parallel_composite_execution_and_attribution():
    temp_dir = tempfile.mkdtemp()
    try:
        index_file, options_dir = _create_synthetic_market(temp_dir)
        cfg = BacktestConfig(
            start_date="2023-10-02",
            end_date="2023-10-06",
            initial_capital=100000.0,
            slippage=0.0,
            index_file_path=index_file,
            options_dir=options_dir,
            sub_strategies=[
                SubStrategyConfig(
                    id="pcs_core",
                    name="PCS Core",
                    allocation_pct=0.6,
                    legs=[
                        LegConfig(action="SELL", option_type="P", target_delta=0.25, target_dte=30, contracts=2),
                        LegConfig(action="BUY", option_type="P", target_delta=0.10, target_dte=30, contracts=2),
                    ],
                    entry_filters=EntryFilters(weekdays=[0], max_active_trades=1),
                    exit_rules=ExitRules(profit_target_pct=0.40, stop_loss_pct=2.0, dte_limit=5),
                    sizing_mode="STATIC",
                ),
                SubStrategyConfig(
                    id="ccs_satellite",
                    name="CCS Satellite",
                    allocation_pct=0.4,
                    legs=[
                        LegConfig(action="SELL", option_type="C", target_delta=0.30, target_dte=30, contracts=1),
                        LegConfig(action="BUY", option_type="C", target_delta=0.10, target_dte=30, contracts=1),
                    ],
                    entry_filters=EntryFilters(weekdays=[0], max_active_trades=1),
                    exit_rules=ExitRules(profit_target_pct=0.40, stop_loss_pct=2.0, dte_limit=5),
                    sizing_mode="STATIC",
                ),
            ],
        )

        daily_records, closed_trades, metrics = execute_backtest_with_metrics(cfg)
        assert len(closed_trades) == 2
        strat_ids = {t.strategy_id for t in closed_trades}
        strat_names = {t.strategy_name for t in closed_trades}
        assert strat_ids == {"pcs_core", "ccs_satellite"}
        assert strat_names == {"PCS Core", "CCS Satellite"}

        sub_metrics = metrics.get("sub_strategy_metrics")
        assert isinstance(sub_metrics, dict)
        assert "pcs_core" in sub_metrics
        assert "ccs_satellite" in sub_metrics
        assert sub_metrics["pcs_core"]["total_trades"] == 1
        assert sub_metrics["ccs_satellite"]["total_trades"] == 1
        assert sub_metrics["pcs_core"]["allocation_pct"] == 0.6
        assert sub_metrics["ccs_satellite"]["allocation_pct"] == 0.4
    finally:
        shutil.rmtree(temp_dir)


def test_regime_activation_and_force_exit_on_deactivate():
    temp_dir = tempfile.mkdtemp()
    try:
        index_file, options_dir = _create_synthetic_market(temp_dir)
        # Underlying path: Oct 2=4300, Oct 3=4280, Oct 4=4310, Oct 5=4320, Oct 6=4350
        # Sub 1 activates when close <= 4300 (active on Oct 2 & Oct 3, deactivates on Oct 4 when close=4310)
        # With force_exit_on_deactivate=True, Sub 1's open trade must close on Oct 4 with "Regime Deactivated"
        cfg = BacktestConfig(
            start_date="2023-10-02",
            end_date="2023-10-06",
            initial_capital=200000.0,
            slippage=0.0,
            index_file_path=index_file,
            options_dir=options_dir,
            sub_strategies=[
                SubStrategyConfig(
                    id="bear_regime",
                    name="Low Price Regime",
                    allocation_pct=0.5,
                    activation_rules=["close <= 4300"],
                    force_exit_on_deactivate=True,
                    legs=[LegConfig(action="SELL", option_type="P", target_delta=0.25, target_dte=30)],
                    entry_filters=EntryFilters(weekdays=[0], max_active_trades=1),
                    exit_rules=ExitRules(profit_target_pct=0.99, stop_loss_pct=9.0, dte_limit=1),
                ),
                SubStrategyConfig(
                    id="bull_regime",
                    name="High Price Regime",
                    allocation_pct=0.5,
                    activation_rules=["close > 4305"],
                    force_exit_on_deactivate=False,
                    legs=[LegConfig(action="SELL", option_type="C", target_delta=0.30, target_dte=30)],
                    entry_filters=EntryFilters(weekdays=[2], max_active_trades=1),  # Wednesday Oct 4
                    exit_rules=ExitRules(profit_target_pct=0.10, stop_loss_pct=9.0, dte_limit=1),
                ),
            ],
        )

        _, closed_trades, _ = execute_backtest_with_metrics(cfg)
        bear_trades = [t for t in closed_trades if t.strategy_id == "bear_regime"]
        bull_trades = [t for t in closed_trades if t.strategy_id == "bull_regime"]
        assert len(bear_trades) == 1
        assert bear_trades[0].exit_reason == "Regime Deactivated"
        assert str(bear_trades[0].exit_date) == "2023-10-04"
        assert len(bull_trades) == 1
        assert str(bull_trades[0].entry_date) == "2023-10-04"
    finally:
        shutil.rmtree(temp_dir)


def test_source_run_id_hydration_and_partial_sub_strategy_overrides(tmp_path):
    db_path = str(tmp_path / "exp.db")
    exp_store = ExperimentStore(db_path=db_path)
    session_id = exp_store.create_session("Test Session")
    hypo_id = exp_store.save_hypothesis(session_id, "Run 1", "Rationale")
    saved_cfg = {
        "symbol": "SPX",
        "start_date": "2023-10-02",
        "end_date": "2023-10-06",
        "legs": [
            {"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 45},
            {"action": "BUY", "option_type": "P", "target_delta": 0.05, "target_dte": 45},
        ],
        "entry_filters": {"weekdays": [0, 2], "min_iv": 0.15},
        "exit_rules": {"profit_target_pct": 0.5, "stop_loss_pct": 1.5, "dte_limit": 14},
        "sizing_mode": "RISK_PCT",
        "risk_pct": 0.02,
    }
    run_id = exp_store.save_run_result(
        hypothesis_id=hypo_id,
        config_dict=saved_cfg,
        policy_code=None,
        metrics={"sharpe_ratio": 1.8, "total_trades": 12},
        closed_trades=[],
    )

    raw_composite = {
        "symbol": "SPX",
        "start_date": "2023-10-02",
        "end_date": "2023-10-06",
        "sub_strategies": [
            {
                "id": "slot_1",
                "name": "Hydrated Leaderboard PCS",
                "source_run_id": run_id,
                "allocation_pct": 0.7,
                "legs": [],
            },
            {
                "id": "slot_2",
                "name": "Hedge Put",
                "allocation_pct": 0.3,
                "legs": [{"action": "BUY", "option_type": "P", "target_delta": 0.10, "target_dte": 60}],
            },
        ],
    }

    valid_keys = set(BacktestConfig.model_fields.keys())
    cleaned = prepare_clean_config(raw_composite, valid_keys, exp_store=exp_store)
    assert len(cleaned["sub_strategies"][0]["legs"]) == 2
    assert cleaned["sub_strategies"][0]["entry_filters"]["min_iv"] == 0.15

    # Partial override of slot_1 only should preserve slot_2 and slot_1's legs
    patched = apply_config_overrides(
        cleaned,
        {
            "sub_strategies": [
                {
                    "id": "slot_1",
                    "allocation_pct": 0.55,
                    "activation_rules": ["vix < 25"],
                    "exit_rules": {"profit_target_pct": 0.65},
                }
            ]
        },
    )
    assert len(patched["sub_strategies"]) == 2
    assert patched["sub_strategies"][0]["allocation_pct"] == 0.55
    assert patched["sub_strategies"][0]["activation_rules"] == ["vix < 25"]
    assert patched["sub_strategies"][0]["exit_rules"]["profit_target_pct"] == 0.65
    assert patched["sub_strategies"][0]["exit_rules"]["stop_loss_pct"] == 1.5
    assert len(patched["sub_strategies"][0]["legs"]) == 2
    assert patched["sub_strategies"][1]["id"] == "slot_2"


def test_knowledge_base_composite_cross_linking(tmp_path):
    db_path = str(tmp_path / "kb_test.db")
    kb_dir = str(tmp_path / "kb_files")
    exp_store = ExperimentStore(db_path=db_path)
    kb_store = KnowledgeStore(base_dir=kb_dir, db_path=db_path)

    # Seed an insight on put_credit_spread
    kb_store.upsert_insight(
        strategy="put_credit_spread",
        title="Early Profit Take at 50%",
        derived_from=["H001"],
        primary_domain="03_exit_rules",
        insight_type="RULE",
        supporting_runs_count=3,
        body="Taking profit at 50% improves Sharpe.",
    )

    comp_cfg = {
        "sub_strategies": [
            {
                "id": "s1",
                "name": "PCS",
                "allocation_pct": 0.7,
                "legs": [
                    {"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30},
                    {"action": "BUY", "option_type": "P", "target_delta": 0.10, "target_dte": 30},
                ],
            },
            {
                "id": "s2",
                "name": "Long Put Hedge",
                "allocation_pct": 0.3,
                "legs": [{"action": "BUY", "option_type": "P", "target_delta": 0.10, "target_dte": 60}],
            },
        ]
    }
    constituents = extract_constituent_strategy_slugs(comp_cfg)
    assert constituents == ["put_credit_spread", "long_put"]

    # Scouting for composite should include constituent strategy indexes
    ctx = kb_store.get_relevant_context_for_sweep(
        strategy="composite",
        focus_areas=["composite", "exit_rules"],
        constituent_strategies=constituents,
    )
    assert "put_credit_spread" in ctx["deep_indexes_markdown"]

    # Recording an iteration observation on composite links related_strategies
    hypo = HypothesisProposal(
        hypothesis_text="Test 70/30 PCS + Long Put Hedge",
        economic_rationale="Tail protection in crashes",
        kb_hypothesis_title="Composite PCS + Long Put Tail Hedge",
        primary_domain="05_sizing_and_risk",
    )
    critique = StrategyCritique(
        verdict="PROMISING",
        supports_hypothesis=True,
        strengths=["Reduced drawdown"],
        weaknesses=[],
        loss_clusters_analysis="Minimal losses.",
    )
    touched = []
    kb_id = record_iteration_observation(
        kb_store=kb_store,
        exp_store=exp_store,
        session_title_to_kb={},
        touched_kb_ids=touched,
        hypo=hypo,
        hypo_id=1,
        run_id=10,
        goal="Optimize composite",
        base_strat_slug="composite",
        run_strat_slug="composite",
        prim_domain="05_sizing_and_risk",
        sec_domains=["01_entry_filters"],
        active_cfg_dict=comp_cfg,
        metrics={
            "sharpe_ratio": 1.75,
            "cagr": 14.2,
            "max_drawdown_pct": 6.5,
            "win_rate": 0.82,
            "total_trades": 20,
            "sub_strategy_metrics": {
                "s1": {"name": "PCS", "allocation_pct": 0.7, "total_trades": 15, "win_rate": 0.86, "total_pnl": 12000.0},
                "s2": {"name": "Long Put Hedge", "allocation_pct": 0.3, "total_trades": 5, "win_rate": 0.40, "total_pnl": 2200.0},
            },
        },
        shock_results=[],
        critique=critique,
        delta_vs_baseline=None,
        parent_kb_id=None,
    )
    assert kb_id is not None
    entry = kb_store.read_entry(kb_id)
    assert entry["strategy"] == "composite"
    assert set(entry["related_strategies"]) == {"put_credit_spread", "long_put"}
    assert "Sub-Strategy Breakdown" in entry["body"]

    # Searching from put_credit_spread finds this composite hypothesis via related_strategies!
    pcs_entries = kb_store.search_entries(strategy="put_credit_spread", include_global=False)
    pcs_ids = {e["id"] for e in pcs_entries}
    assert kb_id in pcs_ids


def test_apply_config_overrides_and_prepare_clean_config_handles_none_fields():
    from backtester.agent.config_mutator import apply_config_overrides, prepare_clean_config

    base_cfg = {
        "symbol": "SPX",
        "start_date": "2023-05-01",
        "end_date": "2023-05-10",
        "initial_capital": 100000.0,
        "index_file_path": "historical_data/SPX/spx_index_history.parquet",
        "options_dir": "historical_data",
        "legs": None,
        "entry_filters": None,
        "exit_rules": None,
        "sub_strategies": [
            {
                "id": "sub_1",
                "name": "Long LEAPS",
                "allocation_pct": 0.7,
                "legs": [{"action": "BUY", "option_type": "C", "target_delta": 0.80, "target_dte": 365}],
                "entry_filters": None,
                "exit_rules": None,
                "roll_rules": None,
                "activation_rules": None,
            },
            {
                "id": "sub_2",
                "name": "Short Call",
                "allocation_pct": 0.3,
                "legs": [{"action": "SELL", "option_type": "C", "target_delta": 0.25, "target_dte": 45}],
                "entry_filters": None,
                "exit_rules": None,
                "roll_rules": None,
                "activation_rules": None,
            },
        ],
    }

    overrides = {
        "sub_strategies": [
            {"id": "sub_2", "exit_rules": {"profit_target_pct": 0.50}, "entry_filters": {"min_days_between_entries": 3}},
        ]
    }
    mutated = apply_config_overrides(base_cfg, overrides)
    assert mutated["sub_strategies"][1]["exit_rules"]["profit_target_pct"] == 0.50
    assert mutated["sub_strategies"][1]["entry_filters"]["min_days_between_entries"] == 3

    valid_keys = set(BacktestConfig.model_fields.keys())
    cleaned = prepare_clean_config(mutated, valid_keys)
    parsed = BacktestConfig(**cleaned)
    assert len(parsed.sub_strategies) == 2


def test_apply_config_overrides_coerces_flattened_llm_kv_lists():
    from backtester.agent.config_mutator import apply_config_overrides, prepare_clean_config
    from backtester.config import compute_config_hash

    base_cfg = {
        "symbol": "SPX",
        "start_date": "2023-05-01",
        "end_date": "2023-05-10",
        "initial_capital": 100000.0,
        "index_file_path": "historical_data/SPX/spx_index_history.parquet",
        "options_dir": "historical_data",
        "legs": [],
        "sub_strategies": [
            {"id": "sub_1", "name": "Long LEAPS", "allocation_pct": 0.7, "legs": [{"action": "BUY", "option_type": "C", "target_delta": 0.80, "target_dte": 365}]},
            {"id": "sub_2", "name": "Short Call", "allocation_pct": 0.3, "legs": [{"action": "SELL", "option_type": "C", "target_delta": 0.25, "target_dte": 45}]},
        ],
    }

    # Exact flattened [k, v, k, v, ...] format sometimes emitted by Gemini for nested objects
    llm_overrides = {
        "sub_strategies": [
            {
                "id": "sub_1",
                "legs": ["action", "BUY", "option_type", "C", "target_delta", 0.80, "target_dte", 90, "contracts", 1],
                "entry_filters": ["min_days_between_entries", 7, "max_entries_per_month", 1],
                "exit_rules": ["profit_target_pct", None, "dte_limit", 60],
                "roll_rules": ["trigger_event", "DTE", "roll_action", "ROLL_OUT", "trigger_value", 30.0, "target_dte", 90],
            }
        ]
    }

    mutated = apply_config_overrides(base_cfg, llm_overrides)
    assert isinstance(mutated["sub_strategies"][0]["legs"][0], dict)
    assert mutated["sub_strategies"][0]["legs"][0]["target_dte"] == 90
    assert mutated["sub_strategies"][0]["entry_filters"]["min_days_between_entries"] == 7
    assert mutated["sub_strategies"][0]["exit_rules"]["dte_limit"] == 60
    assert mutated["sub_strategies"][0]["roll_rules"][0]["roll_action"] == "ROLL_OUT"

    # Must hash and validate cleanly without raising ValueError: dictionary update sequence element #0
    h = compute_config_hash(mutated)
    assert len(h) == 16
    cleaned = prepare_clean_config(mutated, set(BacktestConfig.model_fields.keys()))
    parsed = BacktestConfig(**cleaned)
    assert parsed.sub_strategies[0].legs[0].target_dte == 90
