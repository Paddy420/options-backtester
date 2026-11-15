from backtester.agent.config_mutator import (
    apply_config_overrides,
    extract_chat_parameter_updates,
    infer_domains_from_changes,
)
from backtester.agent.context_builder import (
    format_dossier_body_for_prompt,
    format_scouted_kb_context,
    summarize_config_for_history,
)
from backtester.agent.gemini_client import (
    is_transient_api_error,
    parse_json_object,
)
from backtester.agent.knowledge_curator import (
    finalize_session_knowledge,
    record_iteration_observation,
)
from backtester.agent.models import (
    HypothesisProposal,
    SessionReview,
    StrategyCritique,
    ValidatedInsight,
)
from backtester.experiment_store import ExperimentStore
from backtester.knowledge_store import KnowledgeStore


def test_config_mutator_overrides_and_chat_extraction():
    base = {
        "legs": [
            {"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 45},
            {"action": "BUY", "option_type": "P", "strike_offset": -25.0, "target_dte": 45},
        ],
        "exit_rules": {"profit_target_pct": 0.50},
    }
    updated = apply_config_overrides(
        base,
        {"target_delta": 0.20, "strike_offset": 30.0, "stop_loss_pct": 1.5},
    )
    assert updated["legs"][0]["target_delta"] == 0.20
    assert updated["legs"][1]["strike_offset"] == -30.0
    assert updated["exit_rules"]["stop_loss_pct"] == 1.5

    reply = """Use 35 DTE and VIX filter.
```json:parameters
{
  "target_dte": 35,
  "entry_filters": {"custom_entry_rules": ["vix < 25"]}
}
```"""
    suggested, changed = extract_chat_parameter_updates(reply)
    assert suggested is not None
    assert suggested["target_dte"] == 35
    assert suggested["custom_entry_rules"] == ["vix < 25"]
    assert "target_dte" in changed

    prim, sec = infer_domains_from_changes({"target_dte": 35, "profit_target_pct": 0.5})
    assert prim == "07_multi_factor"
    assert sec == ["01_setup_and_legs", "03_exit_and_rolling"]


def test_context_builder_scout_formatting_and_truncation():
    entries = [
        {
            "id": "H001",
            "title": "Rolling Put Spread Delta",
            "bucket": "OPEN",
            "category": "hypotheses",
            "strategy": "put_credit_spread",
            "tested_scope": "SPX 2020-2023",
            "open_questions": ["Try 21 DTE?"],
            "untested_blindspots": [],
            "body": "## Economic Rationale\nEarly defense cuts tail risk.",
        }
    ]
    ctx = format_scouted_kb_context(
        kb_indexes_str="# Index",
        selected_entries=entries,
    )
    assert "### Detailed File [H001]" in ctx
    assert "Rolling Put Spread Delta" in ctx

    short = format_dossier_body_for_prompt("Short body", max_chars=100)
    assert short == "Short body"


def test_gemini_client_parsing_and_transient_error_detection():
    parsed = parse_json_object('Here is the JSON:\n```json\n{"a": 1, "b": "ok"}\n```')
    assert parsed == {"a": 1, "b": "ok"}
    assert is_transient_api_error(RuntimeError("503 Service Unavailable")) is True
    assert is_transient_api_error(ValueError("Invalid syntax")) is False


def test_knowledge_curator_records_observations_and_distills_guardrail(tmp_path):
    db_file = str(tmp_path / "exp.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)
    s_id = exp.create_session("Test curator")
    session_title_to_kb = {}
    touched_kb_ids = []

    for i in (1, 2):
        hypo = HypothesisProposal(
            hypothesis_text=f"Test tight stop {i}",
            economic_rationale="Cut losses early",
            kb_hypothesis_title="Tight Stop Loss",
        )
        hypo_id = exp.save_hypothesis(s_id, hypo.hypothesis_text, hypo.economic_rationale, generation=i)
        run_id = exp.save_run_result(
            hypothesis_id=hypo_id,
            config_dict={"symbol": "SPX"},
            policy_code=None,
            metrics={"sharpe_ratio": 0.3, "cagr": 2.0, "max_drawdown_pct": 25.0},
            closed_trades=[],
            shock_results=[],
        )
        critique = StrategyCritique(
            verdict="FAILED",
            supports_hypothesis=False,
            failure_reason="Whipsawed during normal pullbacks",
            loss_clusters_analysis="Frequent stop-outs.",
        )
        kb_id = record_iteration_observation(
            kb_store=kb,
            exp_store=exp,
            session_title_to_kb=session_title_to_kb,
            touched_kb_ids=touched_kb_ids,
            hypo=hypo,
            hypo_id=hypo_id,
            run_id=run_id,
            goal="Reduce DD",
            base_strat_slug="put_credit_spread",
            run_strat_slug="put_credit_spread",
            prim_domain="03_exit_and_rolling",
            sec_domains=[],
            active_cfg_dict={"symbol": "SPX", "start_date": "2020-01-01", "end_date": "2023-12-31"},
            metrics={"sharpe_ratio": 0.3, "cagr": 2.0, "max_drawdown_pct": 25.0},
            shock_results=[],
            critique=critique,
            delta_vs_baseline=None,
        )
        assert kb_id == "H001"

    review = SessionReview(
        verified_best_run_id=1,
        best_run_rationale="Best available",
        iteration_budget_exhaustion_analysis="Ran 2 iterations",
    )
    finalize_session_knowledge(
        kb_store=kb,
        session_id=s_id,
        base_strat_slug="put_credit_spread",
        touched_kb_ids=touched_kb_ids,
        session_review=review,
        final_best_run_id=1,
        history_results=[],
    )

    insights = kb.search_entries(strategy="put_credit_spread", category="insights")
    assert len(insights) >= 1
    assert any("Guardrail" in ins["title"] for ins in insights)


def test_knowledge_curator_separates_distinct_hypotheses_and_validates_insights(tmp_path):
    db_file = str(tmp_path / "exp2.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb2"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)
    s_id = exp.create_session("Test distinct hypotheses")
    session_title_to_kb = {}
    touched_kb_ids = []

    hypotheses = [
        HypothesisProposal(
            hypothesis_text="Extend target DTE to 45",
            economic_rationale="Smoother theta capture",
            kb_hypothesis_title="45 DTE Theta Capture",
        ),
        HypothesisProposal(
            hypothesis_text="Add VIX < 25 entry filter",
            economic_rationale="Avoid high vol whipsaws",
            kb_hypothesis_id="NEW",
            kb_hypothesis_title="VIX 25 Regime Filter",
        ),
    ]

    for idx, hypo in enumerate(hypotheses, 1):
        hypo_id = exp.save_hypothesis(s_id, hypo.hypothesis_text, hypo.economic_rationale, generation=idx)
        run_id = exp.save_run_result(
            hypothesis_id=hypo_id,
            config_dict={"symbol": "SPX"},
            policy_code=None,
            metrics={"sharpe_ratio": 1.1 + idx * 0.1, "cagr": 10.0, "max_drawdown_pct": 12.0},
            closed_trades=[],
            shock_results=[],
        )
        critique = StrategyCritique(
            verdict="PROMISING",
            supports_hypothesis=True,
            loss_clusters_analysis="Controlled drawdowns.",
        )
        record_iteration_observation(
            kb_store=kb,
            exp_store=exp,
            session_title_to_kb=session_title_to_kb,
            touched_kb_ids=touched_kb_ids,
            hypo=hypo,
            hypo_id=hypo_id,
            run_id=run_id,
            goal="Improve Sharpe",
            base_strat_slug="put_credit_spread",
            run_strat_slug="put_credit_spread",
            prim_domain="01_setup_and_legs" if idx == 1 else "02_entry_and_filters",
            sec_domains=[],
            active_cfg_dict={"symbol": "SPX", "start_date": "2020-01-01", "end_date": "2023-12-31"},
            metrics={"sharpe_ratio": 1.1 + idx * 0.1, "cagr": 10.0, "max_drawdown_pct": 12.0},
            shock_results=[],
            critique=critique,
            delta_vs_baseline=None,
        )

    assert touched_kb_ids == ["H001", "H002"]

    review = SessionReview(
        verified_best_run_id=2,
        best_run_rationale="Run 2 has best Sharpe",
        iteration_budget_exhaustion_analysis="Tested 2 distinct hypotheses",
        validated_insights=[
            ValidatedInsight(
                title="Prefer VIX < 25 Filter on Put Credit Spreads",
                insight_type="REGIME_CONDITION",
                primary_domain="02_entry_and_filters",
                boundary_conditions="SPX 2020-2023",
                body="VIX < 25 avoids tail whipsaws.",
            )
        ],
    )
    finalize_session_knowledge(
        kb_store=kb,
        session_id=s_id,
        base_strat_slug="put_credit_spread",
        touched_kb_ids=touched_kb_ids,
        session_review=review,
        final_best_run_id=2,
        history_results=[],
    )

    h1 = kb.read_entry("H001")
    h2 = kb.read_entry("H002")
    assert h1 is not None and h2 is not None
    assert "Session Handover & Best-Run Review" in h1["body"]
    assert "Session Handover & Best-Run Review" in h2["body"]
    assert "Add VIX < 25 entry filter" not in h1["body"]

    insights = kb.search_entries(strategy="put_credit_spread", category="insights")
    assert any(ins["title"] == "Prefer VIX < 25 Filter on Put Credit Spreads" and ins["bucket"] == "REGIME_CONDITION" for ins in insights)


def test_summarize_config_for_history_strips_paths_and_keeps_strategy_shape():
    cfg = {
        "index_file_path": "/tmp/secret/spx.csv",
        "options_dir": "/tmp/secret/options",
        "legs": [{"action": "SELL", "option_type": "P", "target_dte": 45, "target_delta": 0.2}],
        "entry_filters": {"weekdays": [0, 2], "custom_entry_rules": ["vix < 25"]},
        "exit_rules": {"profit_target_pct": 0.5, "stop_loss_pct": 2.0},
        "sizing_mode": "RISK_PCT",
        "risk_pct": 0.015,
        "policy_code": "class MyPol: pass",
    }
    summary = summarize_config_for_history(cfg)
    assert "index_file_path" not in summary
    assert "options_dir" not in summary
    assert summary["has_policy_code"] is True
    assert summary["legs"][0]["target_dte"] == 45
    assert summary["entry_filters"]["custom_entry_rules"] == ["vix < 25"]
    assert summary["exit_rules"]["profit_target_pct"] == 0.5


def test_sweep_deduplicates_config_hash_and_exposes_parse_fallback(tmp_path, monkeypatch):
    import json
    from datetime import date
    import polars as pl
    from backtester.agent.orchestrator import StrategyAgentOrchestrator
    from backtester.agent.models import HypothesisProposal

    db_file = str(tmp_path / "exp3.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb3"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)
    orch = StrategyAgentOrchestrator(api_key="", allow_offline_mock=True, kb_store=kb, exp_store=exp)

    idx_path = str(tmp_path / "idx.csv")
    opt_dir = str(tmp_path / "opt")
    import os
    os.makedirs(opt_dir, exist_ok=True)
    pl.DataFrame({"quote_date": ["2023-10-02", "2023-10-03"], "underlying_last": [4300.0, 4290.0]}).write_csv(idx_path)
    pl.DataFrame([{
        "quote_date": date(2023, 10, 2), "underlying_last": 4300.0, "expire_date": date(2023, 11, 3),
        "dte": 32.0, "strike": 4200.0, "option_type": "P", "bid": 4.0, "ask": 4.2, "last": 4.1,
        "delta": -0.25, "gamma": 0.01, "theta": -0.05, "vega": 0.10, "implied_volatility": 0.20,
    }]).write_parquet(os.path.join(opt_dir, "spx_eod_2023.parquet"))

    exec_count = {"n": 0}
    def fake_exec(cfg):
        exec_count["n"] += 1
        return (
            [{"date": "2023-10-02"}],
            [{"pnl": 100.0}],
            {"sharpe_ratio": 1.35, "cagr": 12.0, "max_drawdown_pct": 8.0, "win_rate": 1.0, "total_trades": 1},
        )

    monkeypatch.setattr("backtester.agent.orchestrator.execute_backtest_with_metrics", fake_exec)
    monkeypatch.setattr("backtester.agent.orchestrator.ShockStressTester.evaluate_strategy", lambda self, cfg: [])

    captured_hist_prompts = []
    def mock_gemini(prompt, response_schema=None, **kwargs):
        if response_schema == HypothesisProposal:
            captured_hist_prompts.append(prompt)
            return json.dumps({
                "hypothesis_text": "Same 45 DTE mutation",
                "economic_rationale": "Test dedupe",
                "suggested_changes": {"target_dte": 45},
            })
        if "analyze the completed backtest run" in prompt.lower():
            return "NOT VALID JSON AT ALL"
        return orch._offline_fallback_response(prompt)

    orch._call_gemini = mock_gemini

    base_cfg = {
        "start_date": "2023-10-02",
        "end_date": "2023-10-03",
        "initial_capital": 100000.0,
        "index_file_path": idx_path,
        "options_dir": opt_dir,
        "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30}],
    }
    s_id = exp.create_session("Test dedupe and fallback")
    results = orch.run_autonomous_sweep(
        session_id=s_id,
        goal="Optimize Sharpe",
        base_config_dict=base_cfg,
        max_iterations=2,
        store=exp,
        include_baseline=False,
    )

    assert len(results) == 2
    assert exec_count["n"] == 1
    assert results[0]["skipped_backtest"] is False
    assert results[1]["skipped_backtest"] is True
    assert results[1]["deduplicated_from_run_id"] == results[0]["run_id"]
    assert results[0]["fallback_used"] is True
    assert "critique:" in results[0]["parse_error"]
    assert len(captured_hist_prompts) == 2
    assert "config_summary" in captured_hist_prompts[1]


def test_sweep_fast_rejects_zero_trade_runs(tmp_path, monkeypatch):
    import os
    import json
    from datetime import date
    import polars as pl
    from backtester.agent.orchestrator import StrategyAgentOrchestrator
    from backtester.agent.models import HypothesisProposal

    db_file = str(tmp_path / "exp4.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb4"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)
    orch = StrategyAgentOrchestrator(api_key="", allow_offline_mock=True, kb_store=kb, exp_store=exp)

    idx_path = str(tmp_path / "idx.csv")
    opt_dir = str(tmp_path / "opt")
    os.makedirs(opt_dir, exist_ok=True)
    pl.DataFrame({"quote_date": ["2023-10-02", "2023-10-03"], "underlying_last": [4300.0, 4290.0]}).write_csv(idx_path)
    pl.DataFrame([{
        "quote_date": date(2023, 10, 2), "underlying_last": 4300.0, "expire_date": date(2023, 11, 3),
        "dte": 32.0, "strike": 4200.0, "option_type": "P", "bid": 4.0, "ask": 4.2, "last": 4.1,
        "delta": -0.25, "gamma": 0.01, "theta": -0.05, "vega": 0.10, "implied_volatility": 0.20,
    }]).write_parquet(os.path.join(opt_dir, "spx_eod_2023.parquet"))

    def zero_trade_exec(cfg):
        return (
            [{"date": f"2023-01-{i:02d}"} for i in range(1, 32)],
            [],
            {"sharpe_ratio": 0.0, "cagr": 0.0, "max_drawdown_pct": 0.0, "win_rate": 0.0, "total_trades": 0},
        )

    stress_calls = {"n": 0}
    def spy_stress(self, cfg):
        stress_calls["n"] += 1
        return []

    critique_calls = {"n": 0}
    def mock_gemini(prompt, response_schema=None, **kwargs):
        if response_schema == HypothesisProposal:
            return json.dumps({
                "hypothesis_text": "Overly strict filter",
                "economic_rationale": "Test 0-trade fast reject",
                "suggested_changes": {"custom_entry_rules": ["vix > 999"]},
            })
        if "analyze the completed backtest run" in prompt.lower():
            critique_calls["n"] += 1
        return orch._offline_fallback_response(prompt)

    monkeypatch.setattr("backtester.agent.orchestrator.execute_backtest_with_metrics", zero_trade_exec)
    monkeypatch.setattr("backtester.agent.orchestrator.ShockStressTester.evaluate_strategy", spy_stress)
    orch._call_gemini = mock_gemini

    base_cfg = {
        "start_date": "2023-10-02",
        "end_date": "2023-10-03",
        "initial_capital": 100000.0,
        "index_file_path": idx_path,
        "options_dir": opt_dir,
        "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30}],
    }
    s_id = exp.create_session("Test 0-trade fast reject")
    results = orch.run_autonomous_sweep(
        session_id=s_id,
        goal="Test 0 trades",
        base_config_dict=base_cfg,
        max_iterations=1,
        store=exp,
        include_baseline=False,
    )

    assert len(results) == 1
    assert results[0]["fast_rejected_zero_trades"] is True
    assert results[0]["verdict"] == "FAILED"
    assert stress_calls["n"] == 0
    assert critique_calls["n"] == 0


def test_chat_parameter_extraction_prefers_last_parameters_block_and_new_keys():
    reply = """Old setup:
```json
{"target_dte": 30}
```
First draft:
```json:parameters
{"target_dte": 35}
```
Final recommendation:
```json:parameters
{"target_dte": 45, "fixed_contracts": 2, "strategy_name": "SPX 45 DTE"}
```"""
    suggested, changed = extract_chat_parameter_updates(reply)
    assert suggested is not None
    assert suggested["target_dte"] == 45
    assert suggested["fixed_contracts"] == 2
    assert suggested["strategy_name"] == "SPX 45 DTE"
    assert "fixed_contracts" in changed


def test_discuss_strategy_warns_or_repairs_invalid_policy_and_prompts_have_roll_fields():
    import json
    from backtester.agent.orchestrator import StrategyAgentOrchestrator
    from backtester.agent.prompts import SYSTEM_HYPOTHESIS_PROMPT, SYSTEM_ORCHESTRATOR_PROMPT

    assert "trigger_rule" in SYSTEM_HYPOTHESIS_PROMPT
    assert "min_roll_premium" in SYSTEM_ORCHESTRATOR_PROMPT

    orch = StrategyAgentOrchestrator(api_key=None)
    orch._call_gemini = lambda p, **kw: "Try this:\n```python\nimport os\nclass BadPolicy:\n    def allow_entry(self, q, m): return True\n```"
    res = orch.discuss_strategy("Write a filter policy", {"initial_capital": 100000.0})
    assert res["policy_code"] is None
    assert "Sandbox-Validierung nicht bestanden" in res["reply"]

    valid_code = "class GoodFilter:\n    def allow_entry(self, quote_date, market_data):\n        return True\n"
    calls = {"n": 0}
    def repair_mock(p, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return "Try this:\n```python\nimport os\nclass BadPolicy:\n    def allow_entry(self, q, m): return True\n```"
        return json.dumps({"explanation": "Fixed", "config_overrides": {}, "policy_code": valid_code})

    orch._call_gemini = repair_mock
    res_repaired = orch.discuss_strategy("Write a filter policy", {"initial_capital": 100000.0})
    assert res_repaired["policy_code"] == valid_code
    assert "Sandbox-Validierung nicht bestanden" not in res_repaired["reply"]


def test_validated_insights_gated_by_traded_non_error_runs(tmp_path):
    db_file = str(tmp_path / "exp_gate.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb_gate"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)
    s_id = exp.create_session("Gate Test")

    kb.upsert_hypothesis(
        entry_id="H001",
        strategy="put_credit_spread",
        title="Test Gate Hypothesis",
        primary_domain="01_setup_and_legs",
        body="Initial body",
    )

    review = SessionReview(
        verified_best_run_id=1,
        best_run_rationale="Only run",
        iteration_budget_exhaustion_analysis="Done",
        validated_insights=[
            ValidatedInsight(
                title="Do Not Persist Without Trades",
                insight_type="RULE",
                primary_domain="01_setup_and_legs",
                body="Should be skipped when no run has trades.",
            )
        ],
    )

    # All runs either 0-trade or errored -> insight must NOT be persisted
    finalize_session_knowledge(
        kb_store=kb,
        session_id=s_id,
        base_strat_slug="put_credit_spread",
        touched_kb_ids=["H001"],
        session_review=review,
        final_best_run_id=1,
        history_results=[
            {"run_id": 1, "total_trades": 0, "error": None, "fast_rejected_zero_trades": True, "verdict": "FAILED"},
            {"run_id": 2, "total_trades": 10, "error": "Backtest crashed"},
        ],
    )
    assert kb.search_entries(strategy="put_credit_spread", category="insights") == []

    # One valid non-error run with trades -> insight IS persisted
    finalize_session_knowledge(
        kb_store=kb,
        session_id=s_id,
        base_strat_slug="put_credit_spread",
        touched_kb_ids=["H001"],
        session_review=review,
        final_best_run_id=3,
        history_results=[{"run_id": 3, "total_trades": 12, "error": None}],
    )
    insights = kb.search_entries(strategy="put_credit_spread", category="insights")
    assert len(insights) == 1
    assert insights[0]["title"] == "Do Not Persist Without Trades"


def test_sweep_kb_index_budget_and_review_fallback_flag(tmp_path):
    from backtester.agent.orchestrator import StrategyAgentOrchestrator

    db_file = str(tmp_path / "exp_budget.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb_budget"), db_path=db_file)
    for i in range(1, 15):
        kb.upsert_hypothesis(
            entry_id=f"H{i:03d}",
            strategy="put_credit_spread",
            title=f"Long Hypothesis Title Number {i} With Extra Words For Size",
            primary_domain="01_setup_and_legs",
            body="Detailed body",
        )

    res = kb.get_relevant_context_for_sweep(
        strategy="put_credit_spread",
        focus_areas=["01_setup_and_legs"],
        max_index_chars=300,
    )
    assert len(res["deep_indexes_markdown"]) <= 360
    assert "[KB index truncated to fit context budget]" in res["deep_indexes_markdown"]

    orch = StrategyAgentOrchestrator(api_key=None)
    orch._invoke_gemini = lambda *a, **kw: "{not valid json"
    review = orch.review_and_finalize_session(
        goal="Test fallback",
        base_config={},
        baseline_metrics=None,
        history_results=[{"run_id": 1, "sharpe_ratio": 1.0, "total_trades": 5}],
        candidate_best_run={"run_id": 1, "sharpe_ratio": 1.0, "total_trades": 5},
        iterations_executed=1,
        max_iterations=1,
    )
    assert review.verified_best_run_id == 1
    assert orch.last_parse_error is not None
    assert "SessionReview fallback" in orch.last_parse_error


def test_scout_knowledge_api_error_graceful_fallback(tmp_path, monkeypatch):
    from backtester.agent.orchestrator import StrategyAgentOrchestrator

    db_file = str(tmp_path / "exp_scout_err.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb_scout_err"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)
    s_id = exp.create_session("Scout Error Fallback")

    orch = StrategyAgentOrchestrator(api_key=None, kb_store=kb, exp_store=exp, allow_offline_mock=True)
    monkeypatch.setattr(orch, "scout_knowledge", lambda **kwargs: (_ for _ in ()).throw(RuntimeError("503 unavailable")))
    monkeypatch.setattr(
        "backtester.agent.orchestrator.execute_backtest_with_metrics",
        lambda cfg: (
            [{"date": "2023-01-02"}],
            [{"pnl": 100.0}],
            {"sharpe_ratio": 1.1, "cagr": 8.0, "max_drawdown_pct": 5.0, "win_rate": 0.7, "total_trades": 5},
        ),
    )
    monkeypatch.setattr("backtester.agent.orchestrator.ShockStressTester.evaluate_strategy", lambda self, cfg: [])

    results = orch.run_autonomous_sweep(
        session_id=s_id,
        goal="Improve Sharpe",
        base_config_dict={"symbol": "SPX", "start_date": "2023-01-01", "end_date": "2023-02-01", "legs": []},
        max_iterations=1,
        store=exp,
        include_baseline=False,
    )
    assert len(results) == 1
    assert results[0]["error"] is None
    assert results[0]["sharpe_ratio"] == 1.1


def test_sweep_parent_promotion_guards_low_sample_and_zero_trade_runs():
    from backtester.agent.sweep_runner import _should_promote_parent

    assert not _should_promote_parent(
        metrics={"sharpe_ratio": 3.0},
        run_sharpe=3.0,
        parent_sharpe=1.0,
        run_trades=0,
        parent_trades=20,
        daily_records_len=250,
        fast_rejected_zero_trades=False,
    )
    assert not _should_promote_parent(
        metrics={"sharpe_ratio": 3.5},
        run_sharpe=3.5,
        parent_sharpe=1.0,
        run_trades=2,
        parent_trades=20,
        daily_records_len=250,
        fast_rejected_zero_trades=False,
    )
    assert _should_promote_parent(
        metrics={"sharpe_ratio": 1.5},
        run_sharpe=1.5,
        parent_sharpe=1.0,
        run_trades=18,
        parent_trades=20,
        daily_records_len=250,
        fast_rejected_zero_trades=False,
    )


def test_knowledge_curator_skips_duplicate_distillation_when_validated_insight_covers_dossier(tmp_path):
    db_file = str(tmp_path / "exp_dedup_ins.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb_dedup_ins"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)
    s_id = exp.create_session("Dedup insight")
    session_title_to_kb = {}
    touched_kb_ids = []

    for i in (1, 2):
        hypo = HypothesisProposal(
            hypothesis_text=f"Use 45 DTE iteration {i}",
            economic_rationale="Better theta",
            kb_hypothesis_title="45 DTE Setup",
        )
        hypo_id = exp.save_hypothesis(s_id, hypo.hypothesis_text, hypo.economic_rationale, generation=i)
        run_id = exp.save_run_result(
            hypothesis_id=hypo_id,
            config_dict={"symbol": "SPX"},
            policy_code=None,
            metrics={"sharpe_ratio": 1.3, "cagr": 11.0, "max_drawdown_pct": 10.0, "total_trades": 15},
            closed_trades=[],
            shock_results=[],
        )
        critique = StrategyCritique(
            verdict="PROMISING",
            supports_hypothesis=True,
            loss_clusters_analysis="Low tail losses.",
        )
        record_iteration_observation(
            kb_store=kb,
            exp_store=exp,
            session_title_to_kb=session_title_to_kb,
            touched_kb_ids=touched_kb_ids,
            hypo=hypo,
            hypo_id=hypo_id,
            run_id=run_id,
            goal="Improve Sharpe",
            base_strat_slug="put_credit_spread",
            run_strat_slug="put_credit_spread",
            prim_domain="01_setup_and_legs",
            sec_domains=[],
            active_cfg_dict={"symbol": "SPX", "start_date": "2020-01-01", "end_date": "2023-12-31"},
            metrics={"sharpe_ratio": 1.3, "cagr": 11.0, "max_drawdown_pct": 10.0},
            shock_results=[],
            critique=critique,
            delta_vs_baseline=None,
        )

    review = SessionReview(
        verified_best_run_id=2,
        best_run_rationale="Run 2 optimal",
        iteration_budget_exhaustion_analysis="Done",
        validated_insights=[
            ValidatedInsight(
                title="Prefer 45 DTE Entry on Put Credit Spreads",
                insight_type="RULE",
                primary_domain="01_setup_and_legs",
                derived_from=["H001"],
                body="Empirically verified across 2 runs.",
            )
        ],
    )
    finalize_session_knowledge(
        kb_store=kb,
        session_id=s_id,
        base_strat_slug="put_credit_spread",
        touched_kb_ids=touched_kb_ids,
        session_review=review,
        final_best_run_id=2,
        history_results=[{"run_id": 1, "total_trades": 15, "error": None}, {"run_id": 2, "total_trades": 15, "error": None}],
    )
    insights = kb.search_entries(strategy="put_credit_spread", category="insights")
    assert len(insights) == 1
    assert insights[0]["title"] == "Prefer 45 DTE Entry on Put Credit Spreads"


def test_read_entry_and_bodies_include_global_and_cross_references(tmp_path):
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb_xref"), db_path=str(tmp_path / "xref.db"))
    kb.upsert_hypothesis(
        entry_id="H001",
        strategy="_global",
        title="High VIX Contango Improves Short Premium",
        primary_domain="05_regime_and_stress",
        body="Global regime study.",
    )
    kb.upsert_hypothesis(
        entry_id="H002",
        strategy="naked_put",
        related_strategies=["put_credit_spread"],
        title="45 DTE Theta Sweet Spot",
        primary_domain="03_exit_and_rolling",
        body="Naked put finding relevant for put credit spreads.",
    )
    kb.upsert_hypothesis(
        entry_id="H003",
        strategy="iron_condor",
        title="Unrelated Call Wing Skew",
        primary_domain="01_setup_and_legs",
        body="Iron condor specific.",
    )

    bodies = kb.read_entry_bodies(["H001", "H002", "H003"], strategy="put_credit_spread")
    ids = [b["id"] for b in bodies]
    assert ids == ["H001", "H002"]


def test_insight_put_vs_patch_and_fallback_dedup(tmp_path):
    db_file = str(tmp_path / "exp_put_patch.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb_put_patch"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)
    s_id = exp.create_session("Put vs Patch")

    kb.upsert_hypothesis(
        entry_id="H001",
        strategy="put_credit_spread",
        title="Exit Timing Study",
        primary_domain="03_exit_and_rolling",
        body="Exit study.",
    )

    # Distinct insight_type and distinct titles under same (strategy, domain, derived_from) must NOT overwrite each other
    ins1 = kb.upsert_insight(
        strategy="put_credit_spread",
        title="Take Profit at 50% Credit",
        derived_from=["H001"],
        primary_domain="03_exit_and_rolling",
        insight_type="RULE",
        supporting_runs_count=2,
        boundary_conditions="Normal VIX",
    )
    ins2 = kb.upsert_insight(
        strategy="put_credit_spread",
        title="Avoid 100% Stop Loss",
        derived_from=["H001"],
        primary_domain="03_exit_and_rolling",
        insight_type="GUARDRAIL",
        supporting_runs_count=2,
        boundary_conditions="All regimes",
    )
    ins3 = kb.upsert_insight(
        strategy="put_credit_spread",
        title="Close by 21 DTE",
        derived_from=["H001"],
        primary_domain="03_exit_and_rolling",
        insight_type="RULE",
        supporting_runs_count=2,
        boundary_conditions="45 DTE entries",
    )
    assert {ins1["id"], ins2["id"], ins3["id"]} == {"I001", "I002", "I003"}

    # Explicit PATCH via insight_id="I001" updates I001 in-place even when title is refined, while "NEW" creates I004
    review = SessionReview(
        verified_best_run_id=1,
        best_run_rationale="Solid",
        iteration_budget_exhaustion_analysis="Done",
        validated_insights=[
            ValidatedInsight(
                insight_id="I001",
                title="Take Profit at 50% Credit (Sharpened)",
                insight_type="RULE",
                primary_domain="03_exit_and_rolling",
                derived_from=["H001"],
                supporting_runs_count=5,
                boundary_conditions="VIX < 30 only",
                body="Refined with bear market runs.",
            ),
            ValidatedInsight(
                insight_id="NEW",
                title="Avoid Earnings Week Entries",
                insight_type="GUARDRAIL",
                primary_domain="03_exit_and_rolling",
                derived_from=["H001"],
                supporting_runs_count=3,
                boundary_conditions="Macro event weeks",
                body="New guardrail.",
            ),
        ],
    )
    finalize_session_knowledge(
        kb_store=kb,
        session_id=s_id,
        base_strat_slug="put_credit_spread",
        touched_kb_ids=["H001"],
        session_review=review,
        final_best_run_id=1,
        history_results=[{"run_id": 1, "total_trades": 20, "error": None}],
    )
    patched = kb.read_entry("I001")
    created = kb.read_entry("I004")
    assert patched is not None
    assert patched["title"] == "Take Profit at 50% Credit (Sharpened)"
    assert patched["boundary_conditions"] == "VIX < 30 only"
    assert patched["supporting_runs_count"] == 5
    assert created is not None
    assert created["title"] == "Avoid Earnings Week Entries"


def test_review_prompt_includes_existing_insights_and_hypothesis_prompt_mentions_kb_id(tmp_path):
    from backtester.agent.orchestrator import StrategyAgentOrchestrator
    from backtester.agent.prompts import HYPOTHESIS_GENERATION_PROMPT

    assert "kb_hypothesis_id" in HYPOTHESIS_GENERATION_PROMPT

    db_file = str(tmp_path / "exp_rev_ins.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb_rev_ins"), db_path=db_file)
    kb.upsert_hypothesis(
        entry_id="H001",
        strategy="put_credit_spread",
        title="Base Hypothesis",
        primary_domain="03_exit_and_rolling",
        body="Body",
    )
    kb.upsert_insight(
        entry_id="I001",
        strategy="put_credit_spread",
        title="Existing Guardrail Title",
        derived_from=["H001"],
        primary_domain="03_exit_and_rolling",
        insight_type="GUARDRAIL",
        boundary_conditions="VIX > 25",
    )

    orch = StrategyAgentOrchestrator(api_key=None, kb_store=kb)
    captured_prompts = []

    def spy_gemini(prompt, **kwargs):
        captured_prompts.append(prompt)
        return json.dumps({
            "verified_best_run_id": 1,
            "best_run_rationale": "ok",
            "iteration_budget_exhaustion_analysis": "ok",
            "validated_insights": [],
        })

    orch._call_gemini = spy_gemini
    orch.review_and_finalize_session(
        goal="Test review",
        base_config={"legs": [{"action": "SELL", "option_type": "P"}, {"action": "BUY", "option_type": "P"}]},
        baseline_metrics=None,
        history_results=[{"run_id": 1, "sharpe_ratio": 1.0, "total_trades": 10}],
        candidate_best_run={"run_id": 1, "sharpe_ratio": 1.0, "total_trades": 10},
        iterations_executed=1,
        max_iterations=1,
    )
    assert len(captured_prompts) == 1
    assert "[I001]" in captured_prompts[0]
    assert "Existing Guardrail Title" in captured_prompts[0]


def test_sweep_streams_summaries_and_preserves_partial_results_on_cancel(tmp_path, monkeypatch):
    import threading
    from backtester.agent.orchestrator import StrategyAgentOrchestrator

    db_file = str(tmp_path / "exp_cancel_partial.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb_cancel_partial"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)
    s_id = exp.create_session("Cancel Partial Results")

    orch = StrategyAgentOrchestrator(api_key="", kb_store=kb, exp_store=exp, allow_offline_mock=True)
    cancel_event = threading.Event()
    progress_events = []

    def on_progress(ev):
        progress_events.append(ev)
        if ev.get("status") == "ITERATION_COMPLETED":
            cancel_event.set()

    monkeypatch.setattr(
        "backtester.agent.orchestrator.execute_backtest_with_metrics",
        lambda cfg: (
            [{"date": "2023-01-02"}],
            [{"pnl": 150.0, "entry_date": "2023-01-02", "exit_date": "2023-01-03"}],
            {"sharpe_ratio": 1.35, "cagr": 11.0, "max_drawdown_pct": -4.0, "win_rate": 0.8, "total_trades": 5},
        ),
    )
    monkeypatch.setattr("backtester.agent.orchestrator.ShockStressTester.evaluate_strategy", lambda self, cfg: [])

    results = orch.run_autonomous_sweep(
        session_id=s_id,
        goal="Test cancel preserves partial results",
        base_config_dict={
            "symbol": "SPX",
            "start_date": "2023-01-01",
            "end_date": "2023-02-01",
            "initial_capital": 100000.0,
            "index_file_path": str(tmp_path / "index.parquet"),
            "options_dir": str(tmp_path / "options"),
            "legs": [],
        },
        max_iterations=3,
        store=exp,
        progress_callback=on_progress,
        include_baseline=True,
        cancel_event=cancel_event,
    )

    # Gen 0 (baseline) + Gen 1 completed before cancel stopped Gen 2
    assert len(results) == 2
    statuses = [e.get("status") for e in progress_events]
    assert "SCOUTING" in statuses
    assert "BASELINE_COMPLETED" in statuses
    assert "ITERATION_COMPLETED" in statuses
    assert "CANCELLED" in statuses

    baseline_ev = next(e for e in progress_events if e.get("status") == "BASELINE_COMPLETED")
    assert baseline_ev["summary"]["iteration"] == 0
    assert baseline_ev["summary"]["is_baseline"] is True

    iter_ev = next(e for e in progress_events if e.get("status") == "ITERATION_COMPLETED")
    assert iter_ev["summary"]["iteration"] == 1

    sess = exp.get_session(s_id)
    assert sess is not None
    assert sess["status"] == "CANCELLED"

    # Best partial run is marked so Leaderboard (even with best_only=True) shows it
    top_best = exp.get_top_hypotheses(best_only=True)
    assert len(top_best) == 1
    assert top_best[0]["session_id"] == s_id


def test_sweep_couples_stress_test_initial_capital_across_parent_branches(tmp_path, monkeypatch):
    import json
    from backtester.agent.orchestrator import StrategyAgentOrchestrator

    db_file = str(tmp_path / "exp.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)

    # Prior session run in DB had $100,000 initial_capital
    old_sess = exp.create_session("Old 100k run")
    old_hypo = exp.save_hypothesis(old_sess, "Old naked put", "Old", generation=1)
    old_cfg = {
        "symbol": "SPX",
        "start_date": "2023-01-01",
        "end_date": "2023-02-01",
        "initial_capital": 100000.0,
        "index_file_path": str(tmp_path / "index.parquet"),
        "options_dir": str(tmp_path / "options"),
        "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 30, "contracts": 1}],
    }
    old_run_id = exp.save_run_result(
        hypothesis_id=old_hypo,
        config_dict=old_cfg,
        policy_code=None,
        metrics={"sharpe_ratio": 1.5, "cagr": 12.0, "max_drawdown_pct": -10.0, "total_trades": 8},
        closed_trades=[],
        shock_results=[],
    )

    orch = StrategyAgentOrchestrator(api_key="", kb_store=kb, exp_store=exp, allow_offline_mock=True)
    observed_backtest_caps = []
    observed_stress_caps = []

    def mock_backtest(cfg):
        observed_backtest_caps.append(cfg.initial_capital)
        return (
            [{"date": "2023-01-02"}],
            [{"pnl": 200.0, "entry_date": "2023-01-02", "exit_date": "2023-01-03"}],
            {"sharpe_ratio": 1.6, "cagr": 14.0, "max_drawdown_pct": -8.0, "win_rate": 0.85, "total_trades": 6},
        )

    def mock_stress(self, cfg):
        observed_stress_caps.append(cfg.initial_capital)
        return [
            {
                "shock_name": "COVID-19 Crash 2020",
                "start_date": "2020-02-19",
                "end_date": "2020-04-30",
                "initial_capital": cfg.initial_capital,
                "max_drawdown_pct": -22.5,
                "return_pct": -12.0,
                "trades_count": 4,
                "status": "COMPLETED",
            }
        ]

    def mock_gemini(prompt, response_schema=None):
        if response_schema == HypothesisProposal:
            return json.dumps({
                "hypothesis_text": "Branch from old run but try 0.16 delta",
                "economic_rationale": "Lower delta tail risk",
                "parent_run_id": old_run_id,
                "suggested_changes": {"target_delta": 0.16, "initial_capital": 100000.0},
            })
        return orch._offline_fallback_response(prompt)

    monkeypatch.setattr("backtester.agent.orchestrator.execute_backtest_with_metrics", mock_backtest)
    monkeypatch.setattr("backtester.agent.orchestrator.ShockStressTester.evaluate_strategy", mock_stress)
    orch._call_gemini = mock_gemini

    new_sess = exp.create_session("New 1M sweep")
    base_1m_cfg = dict(old_cfg)
    base_1m_cfg["initial_capital"] = 1000000.0

    results = orch.run_autonomous_sweep(
        session_id=new_sess,
        goal="Optimize on $1M capital",
        base_config_dict=base_1m_cfg,
        max_iterations=1,
        store=exp,
        include_baseline=True,
    )

    assert len(results) == 2
    assert observed_backtest_caps == [1000000.0, 1000000.0]
    assert observed_stress_caps == [1000000.0, 1000000.0]
    assert results[0]["shock_results"][0]["initial_capital"] == 1000000.0
    assert results[1]["config"]["initial_capital"] == 1000000.0
    assert results[1]["shock_results"][0]["initial_capital"] == 1000000.0




