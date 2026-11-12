from backtester.agent.config_mutator import (
    apply_config_overrides,
    extract_chat_parameter_updates,
    infer_domains_from_changes,
)
from backtester.agent.context_builder import (
    format_dossier_body_for_prompt,
    format_scouted_kb_context,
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
