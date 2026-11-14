import os
import json
import pytest
import polars as pl
from datetime import date

from backtester.knowledge_store import KnowledgeStore
from backtester.experiment_store import ExperimentStore
from backtester.agent.orchestrator import StrategyAgentOrchestrator
from backtester.agent.models import KnowledgeScoutDecision, SessionReview, HypothesisProposal


def test_scout_knowledge_retrieves_agent_selected_dossiers(tmp_path):
    kb_dir = str(tmp_path / "kb")
    db_file = str(tmp_path / "test.db")
    kb = KnowledgeStore(base_dir=kb_dir, db_path=db_file)
    store = ExperimentStore(db_path=db_file)
    orchestrator = StrategyAgentOrchestrator(api_key="", allow_offline_mock=True, kb_store=kb, exp_store=store)

    # 1. Seed two hypotheses in naked_put / 03_exit_and_rolling
    kb.upsert_hypothesis(
        entry_id="H001",
        strategy="naked_put",
        title="50% Profit Target Reduces Tail Exposure",
        primary_domain="03_exit_and_rolling",
        supporting_runs=[1],
        tested_scope="SPX 45 DTE",
        key_finding="Cuts drawdown significantly.",
        body="Detailed empirical observation for H001: high win rate."
    )
    kb.upsert_hypothesis(
        entry_id="H002",
        strategy="naked_put",
        title="Tight Stop Loss Causes Whipsaws",
        primary_domain="03_exit_and_rolling",
        contradicting_runs=[2],
        tested_scope="SPX 45 DTE",
        failure_reason="Frequent stop triggering on noise.",
        body="Detailed empirical observation for H002: negative expectancy."
    )

    # 2. Mock scout decision to request ONLY H001 (supported setup), NOT H002 (failure)
    def mock_gemini(prompt, response_schema=None):
        if response_schema == KnowledgeScoutDecision:
            return json.dumps({
                "needed_entry_ids": ["H001"],
                "scout_rationale": "I want to inspect the successful 50% profit target baseline."
            })
        return orchestrator._offline_fallback_response(prompt)

    orchestrator._call_gemini = mock_gemini

    domain_idx = kb.get_domain_index_markdown("naked_put", "03_exit_and_rolling", "hypotheses")
    scout = orchestrator.scout_knowledge(goal="Test profit targets", domain_indexes=domain_idx)

    assert scout.needed_entry_ids == ["H001"]
    bodies = kb.read_entry_bodies(scout.needed_entry_ids, strategy="naked_put")
    assert len(bodies) == 1
    assert bodies[0]["id"] == "H001"
    assert "high win rate" in bodies[0]["body"]


def test_session_review_agent_veto_overrides_sharpe_heuristic(tmp_path):
    kb_dir = str(tmp_path / "kb")
    db_file = str(tmp_path / "test.db")
    kb = KnowledgeStore(base_dir=kb_dir, db_path=db_file)
    store = ExperimentStore(db_path=db_file)
    orchestrator = StrategyAgentOrchestrator(api_key="", allow_offline_mock=True, kb_store=kb, exp_store=store)

    session_id = store.create_session("Tail risk mitigation sweep")

    # Simulate 2 runs:
    # Run 1: Sharpe 1.70, MaxDD 12%, 150 trades (very robust)
    # Run 2: Sharpe 2.10, MaxDD 45%, 4 trades (overfitted outlier)
    hypo1_id = store.save_hypothesis(session_id, "Robust conservative delta", generation=1)
    run1_id = store.save_run_result(
        hypothesis_id=hypo1_id,
        config_dict={"target_delta": 0.15},
        policy_code=None,
        metrics={"sharpe_ratio": 1.70, "cagr": 14.0, "max_drawdown_pct": 12.0, "win_rate": 0.85, "total_trades": 150},
        closed_trades=[]
    )

    hypo2_id = store.save_hypothesis(session_id, "Aggressive high delta", generation=2)
    run2_id = store.save_run_result(
        hypothesis_id=hypo2_id,
        config_dict={"target_delta": 0.35},
        policy_code=None,
        metrics={"sharpe_ratio": 2.10, "cagr": 25.0, "max_drawdown_pct": 45.0, "win_rate": 0.50, "total_trades": 4},
        closed_trades=[]
    )

    history_results = [
        {"run_id": run1_id, "iteration": 1, "sharpe_ratio": 1.70, "cagr": 14.0, "max_drawdown_pct": 12.0, "win_rate": 0.85, "total_trades": 150, "hypothesis": "Robust conservative delta"},
        {"run_id": run2_id, "iteration": 2, "sharpe_ratio": 2.10, "cagr": 25.0, "max_drawdown_pct": 45.0, "win_rate": 0.50, "total_trades": 4, "hypothesis": "Aggressive high delta"},
    ]

    candidate_best = history_results[1]  # Heuristic would pick Run 2 (Sharpe 2.10)

    # Mock agent to VETO Run 2 and pick Run 1 because of tail risk and sample size
    def mock_gemini(prompt, response_schema=None):
        if response_schema == SessionReview:
            return json.dumps({
                "verified_best_run_id": run1_id,
                "heuristic_candidate_id": run2_id,
                "heuristic_overridden": True,
                "best_run_rationale": "Overrode Sharpe heuristic: Run 2 is overfitted (4 trades, 45% drawdown). Run 1 is robust (150 trades, 12% drawdown).",
                "iteration_budget_exhaustion_analysis": "2 iterations were insufficient to optimize delta granularity between 0.15 and 0.25.",
                "validated_insights": [],
                "untested_blindspots": ["Multi-year bear markets (2022)"],
                "open_questions": ["What is optimal strike width when VIX exceeds 30?"],
                "next_recommended_hypotheses": ["Test 0.18-0.22 delta with 15% stop loss"]
            })
        return orchestrator._offline_fallback_response(prompt)

    orchestrator._call_gemini = mock_gemini

    review = orchestrator.review_and_finalize_session(
        goal="Tail risk mitigation",
        base_config={"symbol": "SPX"},
        baseline_metrics=None,
        history_results=history_results,
        candidate_best_run=candidate_best,
        iterations_executed=2,
        max_iterations=2
    )

    assert review.heuristic_overridden is True
    assert review.verified_best_run_id == run1_id
    assert "Overrode Sharpe heuristic" in review.best_run_rationale

    # Now verify saving to SQLite
    store.update_session_review(
        session_id=session_id,
        verified_best_run_id=review.verified_best_run_id,
        review_summary=json.dumps(review.model_dump()),
        heuristic_overridden=review.heuristic_overridden
    )
    store.mark_best_run(session_id, review.verified_best_run_id)

    sess_row = store.get_session(session_id)
    assert sess_row is not None
    assert sess_row["verified_best_run_id"] == run1_id
    assert sess_row["heuristic_overridden"] is True
    assert "2 iterations were insufficient" in sess_row["review_summary"]


def test_autonomous_sweep_end_to_end_with_handover_in_kb(tmp_path):
    kb_dir = str(tmp_path / "kb")
    db_file = str(tmp_path / "test.db")
    kb = KnowledgeStore(base_dir=kb_dir, db_path=db_file)
    store = ExperimentStore(db_path=db_file)
    orchestrator = StrategyAgentOrchestrator(api_key="", allow_offline_mock=True, kb_store=kb, exp_store=store)

    index_file = os.path.join(tmp_path, "index.csv")
    options_dir = os.path.join(tmp_path, "options")
    os.makedirs(options_dir, exist_ok=True)

    pl.DataFrame({
        "quote_date": ["2023-10-02", "2023-10-03"],
        "underlying_last": [4300.0, 4280.0]
    }).write_csv(index_file)

    pl.DataFrame([{
        "quote_date": date(2023, 10, 2),
        "underlying_last": 4300.0,
        "expire_date": date(2023, 11, 3),
        "dte": 32.0,
        "strike": 4200.0,
        "option_type": "P",
        "bid": 4.0,
        "ask": 4.2,
        "last": 4.1,
        "delta": -0.25,
        "gamma": 0.01,
        "theta": -0.05,
        "vega": 0.10,
        "implied_volatility": 0.20
    }]).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

    base_cfg = {
        "start_date": "2023-10-02",
        "end_date": "2023-10-03",
        "initial_capital": 100000.0,
        "index_file_path": index_file,
        "options_dir": options_dir,
        "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30}],
        "entry_filters": {"weekdays": [0]},
        "exit_rules": {"profit_target_pct": 0.50}
    }

    s_id = store.create_session("Autonomous sweep with review")
    progress_events = []

    results = orchestrator.run_autonomous_sweep(
        session_id=s_id,
        goal="Refine put spread rolling",
        base_config_dict=base_cfg,
        max_iterations=1,
        store=store,
        include_baseline=False,
        progress_callback=lambda ev: progress_events.append(ev)
    )

    assert len(results) == 1
    # Check that REVIEWING event was emitted
    reviewing_ev = [ev for ev in progress_events if ev.get("status") == "REVIEWING"]
    assert len(reviewing_ev) == 1

    # Check that FINISHED event contains review payload
    finished_ev = [ev for ev in progress_events if ev.get("status") == "FINISHED"]
    assert len(finished_ev) == 1
    assert "review" in finished_ev[0]

    # Verify session in DB
    sess = store.get_session(s_id)
    assert sess is not None
    assert sess["verified_best_run_id"] is not None
    assert sess["review_summary"] is not None

    # Verify KB dossier updated with Handover section
    all_entries = kb.search_entries(strategy="naked_put")
    assert len(all_entries) >= 1
    dossier = all_entries[0]
    assert "Session Handover & Best-Run Review" in dossier["body"]


def test_session_review_confirms_superior_heuristic_candidate_and_passes_trades_and_critique(tmp_path):
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb"), db_path=str(tmp_path / "test.db"))
    store = ExperimentStore(db_path=str(tmp_path / "test.db"))
    orchestrator = StrategyAgentOrchestrator(api_key="", allow_offline_mock=True, kb_store=kb, exp_store=store)

    history_results = [
        {
            "run_id": 10,
            "iteration": 1,
            "sharpe_ratio": 1.10,
            "cagr": 9.0,
            "max_drawdown_pct": 18.0,
            "win_rate": 0.72,
            "total_trades": 80,
            "hypothesis": "Baseline delta",
            "critique": {"verdict": "NEUTRAL", "loss_clusters_analysis": "Moderate 2022 drawdown."},
        },
        {
            "run_id": 11,
            "iteration": 2,
            "sharpe_ratio": 1.85,
            "cagr": 16.0,
            "max_drawdown_pct": 9.5,
            "win_rate": 0.88,
            "total_trades": 140,
            "hypothesis": "50% PT + VIX filter",
            "critique": {"verdict": "PROMISING", "loss_clusters_analysis": "Controlled tail losses across 2020/2022."},
        },
    ]

    captured_prompts = []

    def mock_gemini(prompt, response_schema=None):
        captured_prompts.append(prompt)
        return json.dumps({
            "verified_best_run_id": 11,
            "heuristic_candidate_id": 11,
            "heuristic_overridden": False,
            "best_run_rationale": "Run 11 dominates on Sharpe, MaxDD, and sample size (140 trades).",
            "iteration_budget_exhaustion_analysis": "2 iterations covered primary hypothesis.",
            "validated_insights": [],
            "untested_blindspots": [],
            "open_questions": [],
            "next_recommended_hypotheses": [],
        })

    orchestrator._call_gemini = mock_gemini

    review = orchestrator.review_and_finalize_session(
        goal="Improve risk-adjusted return",
        base_config={"symbol": "SPX"},
        baseline_metrics=None,
        history_results=history_results,
        candidate_best_run=history_results[1],
        iterations_executed=2,
        max_iterations=2,
    )

    assert review.verified_best_run_id == 11
    assert review.heuristic_overridden is False
    assert len(captured_prompts) == 1
    assert "Trades: 140" in captured_prompts[0]
    assert "Controlled tail losses across 2020/2022." in captured_prompts[0]


def test_session_review_graceful_fallback_on_api_error(tmp_path):
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb"), db_path=str(tmp_path / "test.db"))
    store = ExperimentStore(db_path=str(tmp_path / "test.db"))
    orchestrator = StrategyAgentOrchestrator(api_key="", allow_offline_mock=True, kb_store=kb, exp_store=store)

    def failing_gemini(prompt, response_schema=None):
        raise RuntimeError("429 Quota exceeded")

    orchestrator._call_gemini = failing_gemini

    history_results = [
        {"run_id": 5, "iteration": 1, "sharpe_ratio": 1.42, "cagr": 12.0, "max_drawdown_pct": 11.0, "total_trades": 95}
    ]
    review = orchestrator.review_and_finalize_session(
        goal="Fallback test",
        base_config={"symbol": "SPX"},
        baseline_metrics=None,
        history_results=history_results,
        candidate_best_run=history_results[0],
        iterations_executed=1,
        max_iterations=1,
    )

    assert review.verified_best_run_id == 5
    assert review.heuristic_overridden is False
    assert "1.42" in review.best_run_rationale


def test_autonomous_sweep_persists_validated_insights_and_caps_scout(tmp_path):
    kb_dir = str(tmp_path / "kb")
    db_file = str(tmp_path / "test.db")
    kb = KnowledgeStore(base_dir=kb_dir, db_path=db_file)
    store = ExperimentStore(db_path=db_file)
    orchestrator = StrategyAgentOrchestrator(api_key="", allow_offline_mock=True, kb_store=kb, exp_store=store)

    # Seed 9 dossiers so we can verify scout caps retrieval at 8
    for i in range(1, 10):
        kb.upsert_hypothesis(
            entry_id=f"H00{i}",
            strategy="naked_put",
            title=f"Prior Hypothesis {i}",
            primary_domain="03_exit_and_rolling",
            supporting_runs=[i],
            body=f"Full body for H00{i}",
        )

    index_file = os.path.join(tmp_path, "index.csv")
    options_dir = os.path.join(tmp_path, "options")
    os.makedirs(options_dir, exist_ok=True)
    pl.DataFrame({"quote_date": ["2023-10-02", "2023-10-03"], "underlying_last": [4300.0, 4280.0]}).write_csv(index_file)
    pl.DataFrame([{
        "quote_date": date(2023, 10, 2), "underlying_last": 4300.0, "expire_date": date(2023, 11, 3),
        "dte": 32.0, "strike": 4200.0, "option_type": "P", "bid": 4.0, "ask": 4.2, "last": 4.1,
        "delta": -0.25, "gamma": 0.01, "theta": -0.05, "vega": 0.10, "implied_volatility": 0.20,
    }]).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

    captured_hypo_prompts = []

    def mock_gemini(prompt, response_schema=None):
        if response_schema == KnowledgeScoutDecision:
            return json.dumps({
                "needed_entry_ids": [f"H00{i}" for i in range(1, 10)],
                "scout_rationale": "Requesting 9 entries to test cap at 8.",
            })
        if response_schema == SessionReview:
            return json.dumps({
                "verified_best_run_id": 1,
                "heuristic_candidate_id": 1,
                "heuristic_overridden": False,
                "best_run_rationale": "Verified best run.",
                "iteration_budget_exhaustion_analysis": "1 iteration executed.",
                "validated_insights": [
                    {
                        "title": "50% Profit Target Guardrail",
                        "insight_type": "RULE",
                        "primary_domain": "03_exit_and_rolling",
                        "description": "Take profit at 50% to cap gamma tail exposure.",
                        "boundary_conditions": "SPX 30-45 DTE short puts",
                    }
                ],
                "untested_blindspots": [],
                "open_questions": [],
                "next_recommended_hypotheses": [],
            })
        if response_schema == HypothesisProposal:
            captured_hypo_prompts.append(prompt)
        return orchestrator._offline_fallback_response(prompt)

    orchestrator._call_gemini = mock_gemini

    base_cfg = {
        "start_date": "2023-10-02",
        "end_date": "2023-10-03",
        "initial_capital": 100000.0,
        "index_file_path": index_file,
        "options_dir": options_dir,
        "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30}],
        "entry_filters": {"weekdays": [0]},
        "exit_rules": {"profit_target_pct": 0.50},
    }

    s_id = store.create_session("Test validated insights")
    orchestrator.run_autonomous_sweep(
        session_id=s_id,
        goal="Test profit target",
        base_config_dict=base_cfg,
        max_iterations=1,
        store=store,
        include_baseline=False,
    )

    assert len(captured_hypo_prompts) == 1
    assert "Full body for H001" in captured_hypo_prompts[0]
    assert "Full body for H008" in captured_hypo_prompts[0]
    assert "Full body for H009" not in captured_hypo_prompts[0]

    insights = kb.search_entries(strategy="naked_put", category="insights")
    assert any(ins["title"] == "50% Profit Target Guardrail" for ins in insights)


def test_format_dossier_body_preserves_rationale_and_latest_handover():
    old_obs = "\n\n".join(
        f"## Empirical Observation (Run #{i})\n" + ("Detail " * 60)
        for i in range(1, 10)
    )
    long_body = (
        "# Delta Roll Hypothesis\n\n"
        "## Economic Rationale\nRolling early caps gamma tail risk.\n\n"
        f"{old_obs}\n\n"
        "## Session Handover & Best-Run Review (Session s_99)\n"
        "- **Verified Best Run**: Run #9\n"
        "- **Recommended Next Hypotheses**: Test 30 DTE vs 45 DTE"
    )

    formatted = StrategyAgentOrchestrator._format_dossier_body_for_prompt(long_body, max_chars=1200)
    assert len(formatted) <= 1200
    assert "## Economic Rationale" in formatted
    assert "Rolling early caps gamma tail risk." in formatted
    assert "## Session Handover & Best-Run Review (Session s_99)" in formatted
    assert "Test 30 DTE vs 45 DTE" in formatted
    assert "older iterations truncated" in formatted


def test_role_specific_system_prompts_and_no_duplicate_json_schema():
    from backtester.agent.prompts import (
        SYSTEM_ORCHESTRATOR_PROMPT,
        SYSTEM_SCOUT_PROMPT,
        SYSTEM_HYPOTHESIS_PROMPT,
        SYSTEM_CRITIQUE_PROMPT,
        SYSTEM_REVIEW_PROMPT,
    )
    from backtester.agent.models import HypothesisProposal

    orchestrator = StrategyAgentOrchestrator(api_key=None)
    calls = []

    def spy_call_gemini(prompt, system_instruction=SYSTEM_ORCHESTRATOR_PROMPT, response_schema=None):
        calls.append({
            "prompt": prompt,
            "system_instruction": system_instruction,
            "response_schema": response_schema,
        })
        if response_schema and response_schema.__name__ == "KnowledgeScoutDecision":
            return '{"needed_entry_ids": [], "scout_rationale": "ok"}'
        if response_schema and response_schema.__name__ == "HypothesisProposal":
            return '{"hypothesis_text": "Test", "economic_rationale": "Test", "suggested_changes": {"risk_pct": 0.01}}'
        if response_schema and response_schema.__name__ == "StrategySynthesis":
            return '{"explanation": "ok", "config_overrides": {}, "policy_code": null}'
        if response_schema and response_schema.__name__ == "StrategyCritique":
            return '{"verdict": "PROMISING", "loss_clusters_analysis": "none"}'
        if response_schema and response_schema.__name__ == "SessionReview":
            return '{"verified_best_run_id": 1, "best_run_rationale": "ok", "iteration_budget_exhaustion_analysis": "ok"}'
        return "{}"

    orchestrator._call_gemini = spy_call_gemini

    orchestrator.scout_knowledge(goal="Reduce DD", domain_indexes="## H001: Test")
    hypo = orchestrator.generate_hypothesis(goal="Reduce DD", base_config={"symbol": "SPX"})
    orchestrator.synthesize_strategy(hypo, {"symbol": "SPX"}, fast_path=False)
    orchestrator.critique_results(hypothesis="Test", metrics={"sharpe_ratio": 1.2}, shock_results=[], loss_trades=[])
    orchestrator.review_and_finalize_session(
        goal="Reduce DD",
        base_config={"symbol": "SPX"},
        baseline_metrics={"sharpe_ratio": 1.0},
        history_results=[{"run_id": 1, "iteration": 1, "sharpe_ratio": 1.2, "cagr": 10.0, "max_drawdown_pct": 5.0}],
        candidate_best_run={"run_id": 1, "sharpe_ratio": 1.2, "cagr": 10.0, "max_drawdown_pct": 5.0, "total_trades": 20},
        iterations_executed=1,
        max_iterations=1,
    )

    assert len(calls) == 5
    assert calls[0]["system_instruction"] == SYSTEM_SCOUT_PROMPT
    assert calls[1]["system_instruction"] == SYSTEM_HYPOTHESIS_PROMPT
    assert calls[2]["system_instruction"] == SYSTEM_ORCHESTRATOR_PROMPT
    assert calls[3]["system_instruction"] == SYSTEM_CRITIQUE_PROMPT
    assert calls[4]["system_instruction"] == SYSTEM_REVIEW_PROMPT

    for c in calls:
        assert "Output JSON matching" not in c["prompt"]


def test_cross_strategy_related_entries_in_sweep_context(tmp_path):
    kb_dir = str(tmp_path / "kb_cross")
    db_file = str(tmp_path / "test_cross.db")
    kb = KnowledgeStore(base_dir=kb_dir, db_path=db_file)

    kb.upsert_insight(
        entry_id="I010",
        strategy="put_credit_spread",
        title="Avoid 100% SL on Short Put Legs in High VIX",
        primary_domain="03_exit_and_rolling",
        insight_type="GUARDRAIL",
        derived_from=["H001"],
        related_strategies=["naked_put"],
        boundary_conditions="Applies to all short put structures including naked puts.",
        body="Empirical guardrail from credit spreads that also applies to naked puts.",
    )

    ctx = kb.get_relevant_context_for_sweep(strategy="naked_put", focus_areas=["exit_rules"])
    assert "I010" in ctx["deep_indexes_markdown"]
    assert "Cross-Strategy Related Knowledge" in ctx["deep_indexes_markdown"]


def test_continue_sweep_and_lab_session_chat(tmp_path, monkeypatch):
    kb_dir = str(tmp_path / "kb_cont")
    db_file = str(tmp_path / "test_cont.db")
    kb = KnowledgeStore(base_dir=kb_dir, db_path=db_file)
    store = ExperimentStore(db_path=db_file)
    orchestrator = StrategyAgentOrchestrator(api_key="", allow_offline_mock=True, kb_store=kb, exp_store=store)

    monkeypatch.setattr(
        "backtester.agent.orchestrator.execute_backtest_with_metrics",
        lambda cfg: (
            [{"date": "2023-01-02"}],
            [{"pnl": 120.0}],
            {"sharpe_ratio": 1.4, "cagr": 12.0, "max_drawdown_pct": 6.0, "win_rate": 0.8, "total_trades": 12},
        ),
    )
    monkeypatch.setattr("backtester.agent.orchestrator.ShockStressTester.evaluate_strategy", lambda self, cfg: [])

    s_id = store.create_session("Optimize Naked Puts")
    base_cfg = {
        "symbol": "SPX",
        "start_date": "2023-01-01",
        "end_date": "2023-06-01",
        "legs": [{"action": "SELL", "option_type": "PUT", "target_dte": 45, "target_delta": -0.20, "contracts": 1}],
    }

    # Initial sweep: 1 iteration + baseline (Gen 0, Gen 1)
    res1 = orchestrator.run_autonomous_sweep(
        session_id=s_id,
        goal="Optimize Naked Puts",
        base_config_dict=base_cfg,
        max_iterations=1,
        store=store,
        include_baseline=True,
    )
    assert len(res1) == 2
    assert [r["iteration"] for r in res1] == [0, 1]

    # Continue sweep on the same session: +2 iterations (Gen 2, Gen 3) without re-running baseline
    snap = store.get_lab_session_snapshot(s_id)
    assert snap is not None
    res2 = orchestrator.run_autonomous_sweep(
        session_id=s_id,
        goal="Optimize Naked Puts\n[Weiterforschen-Fokus]: Test tighter profit targets",
        base_config_dict=base_cfg,
        max_iterations=2,
        store=store,
        include_baseline=False,
        existing_results=snap["results"],
    )
    assert len(res2) == 4
    assert [r["iteration"] for r in res2] == [0, 1, 2, 3]

    # Discuss Lab Session & persist chat messages
    store.append_lab_chat_message(s_id, "user", "Warum war Gen 1 solide und was testen wir als Nächstes?")
    snap_after = store.get_lab_session_snapshot(s_id)
    chat_res = orchestrator.discuss_lab_session(
        session_id=s_id,
        user_message="Warum war Gen 1 solide und was testen wir als Nächstes?",
        session_snapshot=snap_after,
        exp_store=store,
    )
    assert "reply" in chat_res
    assert chat_res.get("suggested_follow_up")
    store.append_lab_chat_message(
        s_id,
        "assistant",
        chat_res["reply"],
        suggested_follow_up=chat_res.get("suggested_follow_up"),
    )

    msgs = store.get_lab_chat_messages(s_id)
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    assert msgs[1]["role"] == "assistant"
    assert msgs[1]["suggested_follow_up"] == chat_res["suggested_follow_up"]




