from datetime import date, timedelta
from unittest.mock import MagicMock

from backtester.agent.models import (
    HypothesisProposal,
    KnowledgeScoutDecision,
    SessionReview,
    StrategyCritique,
    StrategySynthesis,
)
from backtester.agent.orchestrator import StrategyAgentOrchestrator
from backtester.experiment_store import ExperimentStore
from backtester.knowledge_store import KnowledgeStore
from backtester.metrics import calculate_portfolio_metrics


def test_regime_and_active_days_benchmark_metrics():
    """Verifies exposure metrics, active_days_benchmark, and vix_regime_breakdown."""
    start = date(2024, 1, 2)
    # 4 days:
    # Day 0-1: VIX < 15, strategy active, SPX drops slightly while strategy makes money
    # Day 2-3: VIX >= 25, strategy flat (active_trades_count=0), SPX rallies strongly
    daily_records = [
        {"date": start, "equity": 100000.0, "underlying_last": 5000.0, "rfr": 0.0, "active_trades_count": 1, "margin_utilization_pct": 20.0, "vix": 13.0},
        {"date": start + timedelta(days=1), "equity": 101000.0, "underlying_last": 4950.0, "rfr": 0.0, "active_trades_count": 1, "margin_utilization_pct": 20.0, "vix": 14.0},
        {"date": start + timedelta(days=2), "equity": 101000.0, "underlying_last": 5100.0, "rfr": 0.0, "active_trades_count": 0, "margin_utilization_pct": 0.0, "vix": 26.0},
        {"date": start + timedelta(days=3), "equity": 101000.0, "underlying_last": 5200.0, "rfr": 0.0, "active_trades_count": 0, "margin_utilization_pct": 0.0, "vix": 28.0},
    ]

    metrics = calculate_portfolio_metrics(daily_records, initial_capital=100000.0, symbol="SPX")

    assert metrics["active_days"] == 2
    assert metrics["time_in_market_pct"] == 50.0
    assert metrics["avg_margin_utilization_pct"] == 10.0

    bench = metrics["benchmark"]
    assert bench["total_return_pct"] == 4.0  # Full-period SPX 5000 -> 5200 = +4.0%
    active_bench = bench["active_days_benchmark"]
    assert active_bench["active_days"] == 2
    assert active_bench["time_in_market_pct"] == 50.0
    # Active day return (day 0 -> day 1): SPX -1.0%, strategy +1.0%
    assert active_bench["benchmark_return_pct"] == -1.0
    assert active_bench["strategy_return_pct_while_invested"] == 1.0
    assert active_bench["alpha_while_invested_pct"] == 2.0

    vix_bd = bench["vix_regime_breakdown"]
    assert "vix_lt_15" in vix_bd
    assert "vix_gte_25" in vix_bd
    assert vix_bd["vix_lt_15"]["days"] == 2
    assert vix_bd["vix_lt_15"]["strategy_active_days"] == 2
    assert vix_bd["vix_lt_15"]["strategy_time_in_market_pct"] == 100.0
    assert vix_bd["vix_gte_25"]["days"] == 2
    assert vix_bd["vix_gte_25"]["strategy_active_days"] == 0
    assert vix_bd["vix_gte_25"]["strategy_time_in_market_pct"] == 0.0


def test_critique_results_includes_goal_regime_and_prior_runs():
    """Verifies critique_results includes mandate, active vix<15 config, baseline, session_history, and leaderboard."""
    orch = StrategyAgentOrchestrator(api_key=None, allow_offline_mock=True)
    captured = {}

    def fake_invoke(prompt, response_schema=None, system_instruction=None):
        captured["prompt"] = prompt
        captured["system"] = system_instruction
        return StrategyCritique(
            verdict="PROMISING",
            strengths=["Outperformed SPX during VIX < 15"],
            weaknesses=[],
            loss_clusters_analysis="Minimal losses.",
            supports_hypothesis=True,
        ).model_dump_json()

    orch._invoke_gemini = fake_invoke

    critique = orch.critique_results(
        hypothesis="Tighten profit target to 40% in VIX < 15",
        metrics={
            "sharpe_ratio": 1.45,
            "cagr": 6.2,
            "time_in_market_pct": 32.0,
            "benchmark": {
                "cagr": 11.0,
                "active_days_benchmark": {"benchmark_return_pct": 4.0, "strategy_return_pct_while_invested": 9.5},
            },
        },
        shock_results=[],
        loss_trades=[],
        goal="Nur Strategien fuer vix < 15 testen; Regel vix < 15 nicht aendern.",
        strategy_config={"custom_entry_rules": ["vix < 15"], "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 45}]},
        baseline_metrics={"sharpe_ratio": 1.10, "cagr": 5.0, "max_drawdown_pct": -6.0, "time_in_market_pct": 32.0},
        session_history=[{"iteration": 0, "run_id": 10, "is_baseline": True, "sharpe_ratio": 1.10, "cagr": 5.0, "verdict": "BASELINE"}],
        leaderboard_context="Run #7 (put_credit_spread): Sharpe=1.25, CAGR=5.8%",
    )

    assert critique.verdict == "PROMISING"
    assert "vix < 15" in captured["prompt"]
    assert "Nur Strategien fuer vix < 15 testen" in captured["prompt"]
    assert "session_baseline" in captured["prompt"]
    assert "previous_session_runs" in captured["prompt"]
    assert "Run #7 (put_credit_spread)" in captured["prompt"]
    assert "active_days_benchmark" in captured["system"]

    # Backward compatibility with 4 positional arguments
    critique_compat = orch.critique_results("Test", {"sharpe_ratio": 1.0}, [], [])
    assert critique_compat.verdict == "PROMISING"


def test_review_and_finalize_session_includes_leaderboard_and_exposure():
    """Verifies review_and_finalize_session forwards leaderboard_context and exposure metrics."""
    orch = StrategyAgentOrchestrator(api_key=None, allow_offline_mock=True)
    captured = {}

    def fake_invoke(prompt, response_schema=None, system_instruction=None):
        captured["prompt"] = prompt
        captured["system"] = system_instruction
        return SessionReview(
            verified_best_run_id=2,
            heuristic_candidate_id=2,
            heuristic_overridden=False,
            best_run_rationale="Best risk-adjusted return within VIX < 15 mandate.",
            iteration_budget_exhaustion_analysis="Tested 1 mutation.",
        ).model_dump_json()

    orch._invoke_gemini = fake_invoke

    review = orch.review_and_finalize_session(
        goal="Optimize put spread for vix < 15 only",
        base_config={"custom_entry_rules": ["vix < 15"]},
        baseline_metrics={"sharpe_ratio": 1.0, "time_in_market_pct": 30.0},
        history_results=[
            {
                "run_id": 2,
                "iteration": 1,
                "sharpe_ratio": 1.5,
                "cagr": 7.0,
                "max_drawdown_pct": -4.0,
                "total_trades": 40,
                "time_in_market_pct": 30.0,
                "active_days_benchmark": {"alpha_while_invested_pct": 3.2},
                "delta_vs_baseline": {"sharpe": 0.5},
            }
        ],
        candidate_best_run={"run_id": 2, "sharpe_ratio": 1.5, "cagr": 7.0, "max_drawdown_pct": -4.0, "total_trades": 40},
        iterations_executed=1,
        max_iterations=1,
        existing_insights="None recorded yet.",
        leaderboard_context="Run #1: Sharpe=1.20",
    )

    assert review.verified_best_run_id == 2
    assert "Run #1: Sharpe=1.20" in captured["prompt"]
    assert "time_in_market_pct" in captured["prompt"]
    assert "alpha_while_invested_pct" in captured["prompt"]
    assert "delta_vs_baseline" in captured["prompt"]


def test_sweep_runner_passes_context_to_critique_and_review(tmp_path, monkeypatch):
    """Verifies run_autonomous_sweep forwards goal, config, baseline, history, and leaderboard to critique & review."""
    db_file = str(tmp_path / "exp_ctx.db")
    kb = KnowledgeStore(base_dir=str(tmp_path / "kb_ctx"), db_path=db_file)
    exp = ExperimentStore(db_path=db_file)
    s_id = exp.create_session("VIX < 15 Mandate")

    orch = StrategyAgentOrchestrator(api_key=None, kb_store=kb, exp_store=exp, allow_offline_mock=True)

    monkeypatch.setattr(
        orch,
        "scout_knowledge",
        lambda **kwargs: KnowledgeScoutDecision(needed_entry_ids=[], scout_rationale="ok"),
    )
    monkeypatch.setattr(
        orch,
        "generate_hypothesis",
        lambda **kwargs: HypothesisProposal(
            hypothesis_text="Test 40% PT under vix < 15",
            economic_rationale="Lock in low-vol theta faster.",
            suggested_changes={"exit_rules": {"profit_target_pct": 0.40}},
        ),
    )
    monkeypatch.setattr(
        orch,
        "synthesize_strategy",
        lambda *args, **kwargs: StrategySynthesis(
            explanation="Set PT 40%",
            config_overrides={"exit_rules": {"profit_target_pct": 0.40}},
        ),
    )

    critique_calls = []
    review_calls = []

    def spy_critique(
        hypothesis,
        metrics,
        shock_results,
        loss_trades,
        goal=None,
        strategy_config=None,
        baseline_metrics=None,
        session_history=None,
        leaderboard_context=None,
    ):
        critique_calls.append({
            "goal": goal,
            "strategy_config": strategy_config,
            "baseline_metrics": baseline_metrics,
            "session_history": list(session_history or []),
            "leaderboard_context": leaderboard_context,
        })
        return StrategyCritique(
            verdict="PROMISING",
            strengths=["Good"],
            weaknesses=[],
            loss_clusters_analysis="None",
            supports_hypothesis=True,
        )

    def spy_review(leaderboard_context=None, **kwargs):
        review_calls.append({"leaderboard_context": leaderboard_context, **kwargs})
        return SessionReview(
            verified_best_run_id=kwargs["candidate_best_run"]["run_id"],
            best_run_rationale="Aligned with mandate.",
            iteration_budget_exhaustion_analysis="Done.",
        )

    monkeypatch.setattr(orch, "critique_results", spy_critique)
    monkeypatch.setattr(orch, "review_and_finalize_session", spy_review)

    monkeypatch.setattr(
        "backtester.agent.orchestrator.execute_backtest_with_metrics",
        lambda cfg: (
            [{"date": "2023-01-02", "equity": 100000.0, "underlying_last": 4000.0, "active_trades_count": 1, "vix": 13.5}],
            [{"pnl": 150.0}],
            {"sharpe_ratio": 1.3, "cagr": 7.5, "max_drawdown_pct": -3.0, "win_rate": 0.8, "total_trades": 12, "time_in_market_pct": 35.0},
        ),
    )
    monkeypatch.setattr("backtester.agent.orchestrator.ShockStressTester.evaluate_strategy", lambda self, cfg: [])

    results = orch.run_autonomous_sweep(
        session_id=s_id,
        goal="Teste nur Strategien fuer vix < 15",
        base_config_dict={
            "symbol": "SPX",
            "initial_capital": 100000.0,
            "start_date": "2023-01-01",
            "end_date": "2023-02-01",
            "index_file_path": str(tmp_path / "index.csv"),
            "options_dir": str(tmp_path / "options"),
            "entry_filters": {"custom_entry_rules": ["vix < 15"]},
            "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 45}],
        },
        max_iterations=1,
        store=exp,
        include_baseline=True,
    )

    assert len(results) == 2  # baseline + 1 iteration
    assert len(critique_calls) == 1
    assert critique_calls[0]["goal"] == "Teste nur Strategien fuer vix < 15"
    assert critique_calls[0]["strategy_config"]["entry_filters"]["custom_entry_rules"] == ["vix < 15"]
    assert critique_calls[0]["baseline_metrics"] is not None
    assert len(critique_calls[0]["session_history"]) == 1  # baseline run is in history
    assert len(review_calls) == 1
    assert "leaderboard_context" in review_calls[0]
