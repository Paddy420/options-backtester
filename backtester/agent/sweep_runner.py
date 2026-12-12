"""
Deterministic closed-loop sweep runner for autonomous strategy research.
Coordinates baseline benchmarking, KB scouting, hypothesis/synthesis delegation,
config validation/deduplication, backtesting, stress-testing, critique, and review.
"""

import copy
import inspect
import json
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from backtester.agent.context_builder import (
    format_existing_insights_for_review,
    format_scouted_kb_context,
)
from backtester.agent.knowledge_curator import (
    finalize_session_knowledge,
    record_iteration_observation,
)
from backtester.agent.models import (
    KnowledgeScoutDecision,
    SessionReview,
    StrategyCritique,
)
from backtester.api import execute_backtest_with_metrics
from backtester.config import BacktestConfig, compute_config_hash
from backtester.experiment_store import ExperimentStore
from backtester.metrics import calculate_benchmark_metrics
from backtester.portfolio import extract_trade_pnl
from backtester.regime_service import cache_run_regime_from_backtest
from backtester.strategy_classifier import classify_strategy, extract_constituent_strategy_slugs
from backtester.stress_tester import ShockStressTester

logger = logging.getLogger(__name__)


def _should_promote_parent(
    metrics: Dict[str, Any],
    run_sharpe: float,
    parent_sharpe: float,
    run_trades: int,
    parent_trades: int,
    daily_records_len: int,
    fast_rejected_zero_trades: bool,
) -> bool:
    """Prevents zero-trade or low-sample flukes in multi-month runs from hijacking the parent branch."""
    if "error" in metrics or fast_rejected_zero_trades:
        return False
    if parent_trades > 0 and run_trades == 0:
        return False
    if daily_records_len >= 60 and parent_trades >= 5 and run_trades < 5:
        return False
    return run_sharpe >= parent_sharpe


def _call_prepare_clean_config(
    agent: Any,
    raw_cfg: Dict[str, Any],
    valid_keys: set,
    exp_store: Optional[ExperimentStore] = None,
) -> Dict[str, Any]:
    try:
        sig = inspect.signature(agent._prepare_clean_config)
        if "exp_store" in sig.parameters:
            return agent._prepare_clean_config(raw_cfg, valid_keys, exp_store=exp_store)
    except Exception:
        pass
    return agent._prepare_clean_config(raw_cfg, valid_keys)


def run_baseline_benchmark(
    agent: Any,
    session_id: str,
    base_config_dict: Dict[str, Any],
    base_strat_slug: str,
    base_strat_label: str,
    valid_keys: set,
    exp_store: ExperimentStore,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]],
    execute_backtest_fn: Callable[[BacktestConfig], Any] = execute_backtest_with_metrics,
    stress_tester: Optional[Any] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], int]:
    """Executes and persists the optional Iteration 0 baseline benchmark run."""
    strat_name = base_config_dict.get("strategy_name") or base_strat_label or "Ausgangs-Strategie"
    if progress_callback:
        progress_callback({"iteration": 0, "status": "BASELINE_RUN", "hypothesis": f"Ausgangsbasis: {strat_name}"})

    base_cfg = None
    baseline_shocks: List[Dict[str, Any]] = []
    baseline_daily: List[Dict[str, Any]] = []
    try:
        clean_base_dict = _call_prepare_clean_config(agent, base_config_dict, valid_keys, exp_store=exp_store)
        base_cfg = BacktestConfig(**clean_base_dict)
        baseline_daily, closed_trades, baseline_metrics = execute_backtest_fn(base_cfg)
    except Exception as e:
        logger.exception(f"Baseline backtest run failed: {e}")
        baseline_metrics = {
            "sharpe_ratio": 0.0,
            "total_return_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "cagr": 0.0,
            "win_rate": 0.0,
            "error": str(e),
        }
        closed_trades = []
        baseline_daily = []

    if stress_tester is not None and base_cfg is not None and "error" not in baseline_metrics:
        try:
            baseline_shocks = stress_tester.evaluate_strategy(base_cfg)
        except Exception as e:
            logger.warning(f"Baseline stress test failed: {e}")

    baseline_hypo_id = exp_store.save_hypothesis(
        session_id=session_id,
        hypothesis_text=f"Ausgangsbasis: {strat_name}",
        rationale="Unveränderte Ausgangs-Konfiguration als Performance-Benchmark für alle nachfolgenden Mutationen.",
        parent_id=None,
        generation=0,
    )
    baseline_run_id = exp_store.save_run_result(
        hypothesis_id=baseline_hypo_id,
        config_dict=base_config_dict,
        policy_code=base_config_dict.get("policy_code"),
        metrics=baseline_metrics,
        closed_trades=closed_trades,
        shock_results=baseline_shocks,
        config_hash=compute_config_hash(base_config_dict),
    )
    if baseline_daily and base_cfg is not None and "error" not in baseline_metrics:
        try:
            bm_base = baseline_metrics.get("benchmark_metrics") or calculate_benchmark_metrics(
                baseline_daily,
                base_cfg.initial_capital,
                base_cfg.sharpe_frequency,
                symbol=getattr(base_cfg, "symbol", "SPX") or "SPX",
                strategy_metrics=baseline_metrics,
            )
            cache_run_regime_from_backtest(exp_store, baseline_run_id, baseline_daily, bm_base)
        except Exception as e:
            logger.debug(f"Could not cache baseline regime summary: {e}")

    base_summary = {
        "iteration": 0,
        "hypothesis_id": baseline_hypo_id,
        "run_id": baseline_run_id,
        "strategy_type": base_strat_slug,
        "strategy_label": base_strat_label,
        "hypothesis": f"Ausgangs-Strategie: {strat_name}",
        "rationale": "Unveränderte Ausgangskonfiguration als Referenzpunkt für alle Mutationen.",
        "sharpe_ratio": baseline_metrics.get("sharpe_ratio", 0.0),
        "sortino_ratio": baseline_metrics.get("sortino_ratio", 0.0),
        "cagr": baseline_metrics.get("cagr", 0.0),
        "max_drawdown_pct": baseline_metrics.get("max_drawdown_pct", 0.0),
        "win_rate": baseline_metrics.get("win_rate", 0.0),
        "total_trades": baseline_metrics.get("total_trades", len(closed_trades)),
        "verdict": "BASELINE",
        "error": baseline_metrics.get("error"),
        "is_baseline": True,
        "policy_synthesized": False,
        "config": base_config_dict,
        "policy_code": base_config_dict.get("policy_code"),
        "mutations": {},
        "shock_results": baseline_shocks,
        "sub_strategy_metrics": baseline_metrics.get("sub_strategy_metrics"),
        "critique": None,
        "delta_vs_baseline": None,
    }

    if progress_callback:
        progress_callback({
            "iteration": 0,
            "status": "BASELINE_COMPLETED",
            "hypothesis": f"Ausgangsbasis: {strat_name}",
            "run_id": baseline_run_id,
            "sharpe": baseline_metrics.get("sharpe_ratio", 0.0),
            "cagr": baseline_metrics.get("cagr", 0.0),
            "max_drawdown_pct": baseline_metrics.get("max_drawdown_pct", 0.0),
            "total_trades": base_summary["total_trades"],
            "summary": base_summary,
        })

    return base_summary, baseline_metrics, baseline_hypo_id


def _execute_and_stress_candidate(
    agent: Any,
    iteration: int,
    hypo: Any,
    synthesis: Any,
    active_cfg_dict: Dict[str, Any],
    valid_keys: set,
    exp_store: ExperimentStore,
    seen_config_hashes: Dict[str, Dict[str, Any]],
    stress_tester: Any,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]],
    execute_backtest_fn: Callable[[BacktestConfig], Any],
) -> Dict[str, Any]:
    """Validates config (with 1x LLM repair), checks hash dedupe, runs backtest and stress tests."""
    cfg = None
    daily_records: List[Dict[str, Any]] = []
    closed_trades: List[Any] = []
    shock_results: List[Dict[str, Any]] = []
    skipped_backtest = False
    deduplicated_from_run_id: Optional[int] = None
    fast_rejected_zero_trades = False
    persisted_cfg_dict = active_cfg_dict

    try:
        clean_active_dict = _call_prepare_clean_config(agent, active_cfg_dict, valid_keys, exp_store=exp_store)
        try:
            cfg = BacktestConfig(**clean_active_dict)
        except Exception as cfg_err:
            logger.warning(f"BacktestConfig validation failed in iteration {iteration + 1}: {cfg_err}. Attempting 1x repair...")
            repaired_overrides = agent._repair_config_overrides(active_cfg_dict, str(cfg_err), hypo)
            if repaired_overrides:
                active_cfg_dict = agent._apply_config_overrides(
                    active_cfg_dict,
                    repaired_overrides,
                    repaired_overrides.get("policy_code", synthesis.policy_code),
                )
                clean_active_dict = _call_prepare_clean_config(agent, active_cfg_dict, valid_keys, exp_store=exp_store)
            cfg = BacktestConfig(**clean_active_dict)

        persisted_cfg_dict = cfg.model_dump(mode="json")
        cfg_hash = compute_config_hash(persisted_cfg_dict)
        cached_run = seen_config_hashes.get(cfg_hash)
        if cached_run is None and hasattr(exp_store, "find_run_by_config_hash"):
            db_dup = exp_store.find_run_by_config_hash(cfg_hash)
            if db_dup:
                cached_run = {
                    "run_id": db_dup.get("run_id"),
                    "metrics": {
                        "sharpe_ratio": db_dup.get("sharpe_ratio", 0.0),
                        "sortino_ratio": db_dup.get("sortino_ratio", 0.0),
                        "cagr": db_dup.get("cagr", 0.0),
                        "total_return_pct": db_dup.get("total_return_pct", 0.0),
                        "max_drawdown_pct": db_dup.get("max_drawdown_pct", 0.0),
                        "win_rate": db_dup.get("win_rate", 0.0),
                        "total_trades": db_dup.get("total_trades", 0),
                    },
                    "shock_results": db_dup.get("shock_results") or [],
                }

        if cached_run is not None:
            skipped_backtest = True
            deduplicated_from_run_id = cached_run.get("run_id")
            metrics = copy.deepcopy(cached_run["metrics"])
            shock_results = copy.deepcopy(cached_run.get("shock_results") or [])
            logger.info(
                f"Iteration {iteration + 1}: skipped duplicate config (hash={cfg_hash}, matches Run #{deduplicated_from_run_id})."
            )
        else:
            daily_records, closed_trades, metrics = execute_backtest_fn(cfg)
            fast_rejected_zero_trades = (
                len(closed_trades) == 0
                and len(daily_records) >= 30
                and "error" not in metrics
            )
    except Exception as e:
        logger.exception(f"Backtest iteration {iteration + 1} failed: {e}")
        metrics = {
            "sharpe_ratio": 0.0,
            "total_return_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "cagr": 0.0,
            "win_rate": 0.0,
            "error": str(e),
        }
        closed_trades = []
        cfg_hash = compute_config_hash(active_cfg_dict)

    if not skipped_backtest and not fast_rejected_zero_trades and cfg is not None and "error" not in metrics:
        if progress_callback:
            progress_callback({"iteration": iteration + 1, "status": "STRESS_TESTING"})
        try:
            shock_results = stress_tester.evaluate_strategy(cfg)
        except Exception as e:
            logger.warning(f"Stress test failed: {e}")

    return {
        "active_cfg_dict": persisted_cfg_dict,
        "cfg_hash": cfg_hash,
        "daily_records": daily_records,
        "closed_trades": closed_trades,
        "metrics": metrics,
        "shock_results": shock_results,
        "skipped_backtest": skipped_backtest,
        "deduplicated_from_run_id": deduplicated_from_run_id,
        "fast_rejected_zero_trades": fast_rejected_zero_trades,
    }


def _finalize_sweep_review(
    agent: Any,
    session_id: str,
    goal: str,
    base_config_dict: Dict[str, Any],
    baseline_metrics: Optional[Dict[str, Any]],
    history_results: List[Dict[str, Any]],
    include_baseline: bool,
    max_iterations: int,
    base_strat_slug: str,
    touched_kb_ids: List[str],
    exp_store: ExperimentStore,
    kb_store: Any,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]],
    leaderboard_context: Optional[str] = None,
) -> Tuple[SessionReview, bool]:
    """Runs Phase 4 SessionReview, persists best-run selection, and finalizes KB handover/insights."""
    valid_runs = [r for r in history_results if r.get("run_id") and not r.get("error")]
    if not valid_runs:
        valid_runs = [r for r in history_results if r.get("run_id")]

    candidate_best = max(valid_runs, key=lambda x: x.get("sharpe_ratio", -999.0)) if valid_runs else None
    candidate_best_id = candidate_best.get("run_id") if candidate_best else None

    if progress_callback:
        progress_callback({
            "status": "REVIEWING",
            "candidate_best_run_id": candidate_best_id,
            "total_runs": len(history_results),
        })

    review_fallback_used = False
    existing_insights_str = format_existing_insights_for_review(kb_store, strategy=base_strat_slug)
    try:
        review_sig = inspect.signature(agent.review_and_finalize_session)
        review_kwargs: Dict[str, Any] = {
            "goal": goal,
            "base_config": base_config_dict,
            "baseline_metrics": baseline_metrics,
            "history_results": history_results,
            "candidate_best_run": candidate_best,
            "iterations_executed": len(history_results) - (1 if include_baseline else 0),
            "max_iterations": max_iterations,
        }
        if "existing_insights" in review_sig.parameters:
            review_kwargs["existing_insights"] = existing_insights_str
        if "leaderboard_context" in review_sig.parameters:
            review_kwargs["leaderboard_context"] = leaderboard_context
        session_review = agent.review_and_finalize_session(**review_kwargs)
        review_fallback_used = bool(getattr(agent, "last_parse_error", None))
    except Exception as rev_err:
        review_fallback_used = True
        logger.warning(f"Session review failed: {rev_err}")
        session_review = SessionReview(
            verified_best_run_id=candidate_best_id,
            heuristic_candidate_id=candidate_best_id,
            heuristic_overridden=False,
            best_run_rationale=f"Selected candidate Run #{candidate_best_id} based on optimal Sharpe ratio.",
            iteration_budget_exhaustion_analysis="Completed research sweep.",
            validated_insights=[],
            untested_blindspots=["Multi-regime transitions"],
            open_questions=["Further stress test verification"],
            next_recommended_hypotheses=[],
        )

    final_best_run_id = session_review.verified_best_run_id or candidate_best_id
    if final_best_run_id and exp_store:
        try:
            exp_store.mark_best_run(session_id, final_best_run_id)
            for r in history_results:
                r["is_best_in_session"] = r.get("run_id") == final_best_run_id
                if r.get("run_id") == final_best_run_id:
                    r["session_review"] = session_review.model_dump()
        except Exception as e:
            logger.warning(f"Could not mark best run {final_best_run_id}: {e}")

        try:
            review_summary_str = json.dumps(session_review.model_dump(), default=str)
            exp_store.update_session_review(
                session_id=session_id,
                verified_best_run_id=final_best_run_id,
                review_summary=review_summary_str,
                heuristic_overridden=session_review.heuristic_overridden,
            )
        except Exception as e:
            logger.warning(f"Could not save session review in ExperimentStore: {e}")

    finalize_session_knowledge(
        kb_store=kb_store,
        session_id=session_id,
        base_strat_slug=base_strat_slug,
        touched_kb_ids=touched_kb_ids,
        session_review=session_review,
        final_best_run_id=final_best_run_id,
        history_results=history_results,
    )
    return session_review, review_fallback_used


def run_autonomous_sweep(
    agent: Any,
    session_id: str,
    goal: str,
    base_config_dict: Dict[str, Any],
    max_iterations: int = 3,
    store: Optional[ExperimentStore] = None,
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    include_baseline: bool = False,
    focus_areas: Optional[List[str]] = None,
    cancel_event: Optional[Any] = None,
    execute_backtest_fn: Callable[[BacktestConfig], Any] = execute_backtest_with_metrics,
    stress_tester_cls: Any = ShockStressTester,
    existing_results: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Executes a closed-loop research cycle:
    Baseline Run (optional) -> Scout KB -> Hypothesize -> Synthesize/Validate -> Backtest & Stress Test -> Critique -> Persist -> Review
    Supports continuing an existing session via `existing_results`.
    """
    exp_store = store or ExperimentStore()
    kb_store = agent._get_kb_store(exp_store)
    stress_tester = stress_tester_cls()
    history_results: List[Dict[str, Any]] = copy.deepcopy(existing_results) if existing_results else []

    def _is_cancelled() -> bool:
        return bool(cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)())

    valid_keys = set(BacktestConfig.model_fields.keys())
    current_parent_id = None
    last_metrics = None
    last_hypothesis = None
    baseline_metrics = None

    base_strat_slug, base_strat_label = classify_strategy(base_config_dict)
    constituent_slugs = extract_constituent_strategy_slugs(base_config_dict)

    leaderboard_context_str = ""
    try:
        lb_text = agent.get_leaderboard_context(strategy=base_strat_slug, exp_store=exp_store, limit=8)
        if lb_text and "No prior leaderboard runs" not in lb_text:
            leaderboard_context_str = lb_text
    except Exception as lb_err:
        logger.debug(f"Could not build leaderboard context for sweep: {lb_err}")

    kb_retrieval = kb_store.get_relevant_context_for_sweep(
        strategy=base_strat_slug,
        focus_areas=focus_areas,
        max_detailed_files=6,
        constituent_strategies=constituent_slugs,
    )
    kb_indexes_str = kb_retrieval.get("deep_indexes_markdown", "")
    start_generation = max((int(r.get("iteration") or 0) for r in history_results), default=0)
    if progress_callback:
        progress_callback({"iteration": start_generation, "status": "SCOUTING", "hypothesis": "Durchsuche Knowledge Base..."})
    try:
        scout_decision = agent.scout_knowledge(goal=goal, domain_indexes=kb_indexes_str)
    except Exception as scout_err:
        logger.warning(f"Knowledge scout failed, proceeding with index summaries only: {scout_err}")
        scout_decision = KnowledgeScoutDecision(
            needed_entry_ids=[],
            scout_rationale=f"Scout fallback after error: {scout_err}",
        )

    selected_entries = (
        kb_store.read_entry_bodies(scout_decision.needed_entry_ids[:8], strategy=base_strat_slug)
        if scout_decision and scout_decision.needed_entry_ids
        else []
    )
    kb_context_str = format_scouted_kb_context(
        kb_indexes_str=kb_indexes_str,
        selected_entries=selected_entries,
    )

    session_initial_capital = float(base_config_dict.get("initial_capital") or 100000.0)
    session_title_to_kb: Dict[Tuple[str, str], str] = {}
    touched_kb_ids: List[str] = []
    run_id_to_record: Dict[int, Dict[str, Any]] = {}
    seen_config_hashes: Dict[str, Dict[str, Any]] = {}
    current_parent_run_id: Optional[int] = None
    current_parent_kb_id: Optional[str] = None

    # Pre-populate cross-session config hashes & parent branching records for the same strategy & window
    if hasattr(exp_store, "get_prior_strategy_runs_for_sweep"):
        try:
            prior_runs = exp_store.get_prior_strategy_runs_for_sweep(
                strategy=base_strat_slug,
                start_date=str(base_config_dict.get("start_date", "")) or None,
                end_date=str(base_config_dict.get("end_date", "")) or None,
                limit=50,
            )
            for pr in prior_runs:
                pr_id = pr.get("run_id")
                pr_cfg = pr.get("config")
                pr_hash = pr.get("config_hash")
                if pr_id and isinstance(pr_cfg, dict) and pr_cfg:
                    coupled_pr_cfg = copy.deepcopy(pr_cfg)
                    coupled_pr_cfg["initial_capital"] = session_initial_capital
                    run_id_to_record[int(pr_id)] = {
                        "config": coupled_pr_cfg,
                        "hypothesis_id": pr.get("hypothesis_id"),
                        "run_id": int(pr_id),
                        "kb_hypothesis_id": pr.get("kb_hypothesis_id"),
                        "sharpe": float(pr.get("sharpe_ratio") or 0.0),
                    }
                if pr_hash and pr_id and isinstance(pr_cfg, dict) and round(float(pr_cfg.get("initial_capital") or 100000.0), 2) == round(session_initial_capital, 2):
                    seen_config_hashes[str(pr_hash)] = {
                        "run_id": int(pr_id),
                        "metrics": {
                            "sharpe_ratio": float(pr.get("sharpe_ratio") or 0.0),
                            "sortino_ratio": float(pr.get("sortino_ratio") or 0.0),
                            "cagr": float(pr.get("cagr") or 0.0),
                            "total_return_pct": float(pr.get("total_return_pct") or 0.0),
                            "max_drawdown_pct": float(pr.get("max_drawdown_pct") or 0.0),
                            "win_rate": float(pr.get("win_rate") or 0.0),
                            "total_trades": int(pr.get("total_trades") or 0),
                        },
                        "shock_results": copy.deepcopy(pr.get("shock_results") or []),
                    }
        except Exception as pr_err:
            logger.debug(f"Could not pre-populate prior strategy runs: {pr_err}")

    # Restore state when continuing an existing session
    if history_results:
        include_baseline = False
        best_existing: Optional[Dict[str, Any]] = None
        for r in history_results:
            r_metrics = {
                "sharpe_ratio": float(r.get("sharpe_ratio") or 0.0),
                "sortino_ratio": float(r.get("sortino_ratio") or 0.0),
                "cagr": float(r.get("cagr") or 0.0),
                "max_drawdown_pct": float(r.get("max_drawdown_pct") or 0.0),
                "win_rate": float(r.get("win_rate") or 0.0),
                "total_trades": int(r.get("total_trades") or 0),
            }
            if r.get("is_baseline") or int(r.get("iteration") or 0) == 0:
                baseline_metrics = r_metrics
            kb_hid = r.get("kb_hypothesis_id")
            if kb_hid and kb_hid not in touched_kb_ids:
                touched_kb_ids.append(kb_hid)
            rid = r.get("run_id")
            rcfg = r.get("config")
            if rid and isinstance(rcfg, dict) and rcfg:
                rid_int = int(rid)
                run_id_to_record[rid_int] = {
                    "config": copy.deepcopy(rcfg),
                    "hypothesis_id": r.get("hypothesis_id"),
                    "run_id": rid_int,
                    "kb_hypothesis_id": kb_hid,
                    "sharpe": r_metrics["sharpe_ratio"],
                }
                ch = r.get("config_hash") or compute_config_hash(rcfg)
                seen_config_hashes[ch] = {
                    "run_id": rid_int,
                    "metrics": copy.deepcopy(r_metrics),
                    "shock_results": copy.deepcopy(r.get("shock_results") or []),
                }
                if r.get("is_best_in_session") or best_existing is None or (
                    r_metrics["total_trades"] > 0
                    and r_metrics["sharpe_ratio"] > float(best_existing.get("sharpe_ratio") or -999.0)
                    and not best_existing.get("is_best_in_session")
                ):
                    best_existing = r

        if best_existing and isinstance(best_existing.get("config"), dict) and best_existing["config"]:
            base_config_dict = copy.deepcopy(best_existing["config"])
            session_initial_capital = float(base_config_dict.get("initial_capital") or session_initial_capital)
            current_parent_id = best_existing.get("hypothesis_id")
            current_parent_run_id = int(best_existing["run_id"]) if best_existing.get("run_id") else None
            current_parent_kb_id = best_existing.get("kb_hypothesis_id")
            last_metrics = {
                "sharpe_ratio": float(best_existing.get("sharpe_ratio") or 0.0),
                "sortino_ratio": float(best_existing.get("sortino_ratio") or 0.0),
                "cagr": float(best_existing.get("cagr") or 0.0),
                "max_drawdown_pct": float(best_existing.get("max_drawdown_pct") or 0.0),
                "win_rate": float(best_existing.get("win_rate") or 0.0),
                "total_trades": int(best_existing.get("total_trades") or 0),
            }

    if include_baseline and not _is_cancelled():
        base_summary, baseline_metrics, current_parent_id = run_baseline_benchmark(
            agent=agent,
            session_id=session_id,
            base_config_dict=base_config_dict,
            base_strat_slug=base_strat_slug,
            base_strat_label=base_strat_label,
            valid_keys=valid_keys,
            exp_store=exp_store,
            progress_callback=progress_callback,
            execute_backtest_fn=execute_backtest_fn,
            stress_tester=stress_tester,
        )
        history_results.append(base_summary)
        last_metrics = baseline_metrics
        if baseline_metrics and "error" not in baseline_metrics and base_summary.get("run_id"):
            current_parent_run_id = base_summary["run_id"]
            run_id_to_record[current_parent_run_id] = {
                "config": copy.deepcopy(base_config_dict),
                "hypothesis_id": current_parent_id,
                "run_id": current_parent_run_id,
                "sharpe": baseline_metrics.get("sharpe_ratio", -999.0),
            }
            seen_config_hashes[compute_config_hash(base_config_dict)] = {
                "run_id": current_parent_run_id,
                "metrics": copy.deepcopy(baseline_metrics),
                "shock_results": copy.deepcopy(base_summary.get("shock_results") or []),
            }

    parent_config_dict = copy.deepcopy(base_config_dict)
    active_ref_metrics = last_metrics or baseline_metrics
    parent_sharpe = (
        active_ref_metrics.get("sharpe_ratio", -999.0)
        if (active_ref_metrics and "error" not in active_ref_metrics)
        else -999.0
    )
    parent_trades = (
        int(active_ref_metrics.get("total_trades", 0) or 0)
        if (active_ref_metrics and "error" not in active_ref_metrics)
        else 0
    )

    for step_idx in range(max_iterations):
        gen_num = start_generation + step_idx + 1
        iteration = gen_num - 1
        if _is_cancelled():
            logger.info(f"Sweep session {session_id} cancelled before iteration {gen_num}.")
            break

        if progress_callback:
            progress_callback({"iteration": gen_num, "status": "HYPOTHESIZING"})

        iteration_fallbacks: List[str] = []
        try:
            hypo = agent.generate_hypothesis(
                goal=goal,
                parent_hypothesis={"text": last_hypothesis.hypothesis_text} if last_hypothesis else None,
                previous_metrics=last_metrics,
                base_config=parent_config_dict,
                focus_areas=focus_areas,
                knowledge_context=kb_context_str,
                session_history=history_results,
                leaderboard_context=leaderboard_context_str,
            )
            if agent.last_parse_error:
                iteration_fallbacks.append(agent.last_parse_error)
        except Exception as api_err:
            logger.error(f"Hypothesis generation failed in iteration {iteration + 1}: {api_err}")
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "API_ERROR", "error": str(api_err)})
            break

        if _is_cancelled():
            logger.info(f"Sweep session {session_id} cancelled after hypothesis generation in iteration {iteration + 1}.")
            break

        requested_parent_run_id = getattr(hypo, "parent_run_id", None)
        if requested_parent_run_id is not None and requested_parent_run_id in run_id_to_record:
            parent_rec = run_id_to_record[requested_parent_run_id]
            effective_parent_cfg = copy.deepcopy(parent_rec["config"])
            effective_parent_cfg["initial_capital"] = session_initial_capital
            effective_parent_hypo_id = parent_rec["hypothesis_id"]
            effective_parent_run_id = parent_rec["run_id"]
            effective_parent_kb_id = parent_rec.get("kb_hypothesis_id")
        else:
            effective_parent_cfg = parent_config_dict
            effective_parent_hypo_id = current_parent_id
            effective_parent_run_id = current_parent_run_id
            effective_parent_kb_id = current_parent_kb_id

        hypo_id = exp_store.save_hypothesis(
            session_id=session_id,
            hypothesis_text=hypo.hypothesis_text,
            rationale=hypo.economic_rationale,
            parent_id=effective_parent_hypo_id,
            generation=iteration + 1,
        )

        if progress_callback:
            progress_callback({"iteration": iteration + 1, "status": "SYNTHESIZING", "hypothesis": hypo.hypothesis_text})
        try:
            synth_sig = inspect.signature(agent.synthesize_strategy)
            if "fast_path" in synth_sig.parameters:
                synthesis = agent.synthesize_strategy(hypo, effective_parent_cfg, fast_path=True, focus_areas=focus_areas)
            else:
                synthesis = agent.synthesize_strategy(hypo, effective_parent_cfg)
        except Exception:
            synthesis = agent.synthesize_strategy(hypo, effective_parent_cfg)
        if agent.last_parse_error:
            iteration_fallbacks.append(agent.last_parse_error)

        if _is_cancelled():
            logger.info(f"Sweep session {session_id} cancelled before backtest in iteration {iteration + 1}.")
            break

        active_cfg_dict = agent._apply_config_overrides(
            effective_parent_cfg,
            synthesis.config_overrides,
            synthesis.policy_code,
        )
        active_cfg_dict["initial_capital"] = session_initial_capital

        run_strat_slug, run_strat_label = classify_strategy(active_cfg_dict)
        inferred_prim, inferred_sec = agent.infer_domains_from_changes(synthesis.config_overrides, synthesis.policy_code)
        prim_domain = hypo.primary_domain if (hypo.primary_domain and hypo.primary_domain != "00_strategy_general") else inferred_prim
        sec_domains = sorted(list(set((hypo.secondary_domains or []) + inferred_sec)))

        if progress_callback:
            progress_callback({"iteration": iteration + 1, "status": "RUNNING_BACKTEST"})

        eval_res = _execute_and_stress_candidate(
            agent=agent,
            iteration=iteration,
            hypo=hypo,
            synthesis=synthesis,
            active_cfg_dict=active_cfg_dict,
            valid_keys=valid_keys,
            exp_store=exp_store,
            seen_config_hashes=seen_config_hashes,
            stress_tester=stress_tester,
            progress_callback=progress_callback,
            execute_backtest_fn=execute_backtest_fn,
        )
        active_cfg_dict = eval_res["active_cfg_dict"]
        cfg_hash = eval_res["cfg_hash"]
        daily_records = eval_res["daily_records"]
        closed_trades = eval_res["closed_trades"]
        metrics = eval_res["metrics"]
        shock_results = eval_res["shock_results"]
        skipped_backtest = eval_res["skipped_backtest"]
        deduplicated_from_run_id = eval_res["deduplicated_from_run_id"]
        fast_rejected_zero_trades = eval_res["fast_rejected_zero_trades"]

        effective_policy_code = active_cfg_dict.get("policy_code")
        if skipped_backtest and deduplicated_from_run_id is not None:
            # Reuse the existing persisted run_id instead of inserting an empty duplicate row with closed_trades=[]
            run_id = int(deduplicated_from_run_id)
        else:
            run_id = exp_store.save_run_result(
                hypothesis_id=hypo_id,
                config_dict=active_cfg_dict,
                policy_code=effective_policy_code,
                metrics=metrics,
                closed_trades=closed_trades,
                shock_results=shock_results,
                config_hash=cfg_hash,
                mutations=synthesis.config_overrides,
            )
        if not skipped_backtest and "error" not in metrics:
            if daily_records:
                try:
                    bm_iter = metrics.get("benchmark_metrics") or calculate_benchmark_metrics(
                        daily_records,
                        float(active_cfg_dict.get("initial_capital") or 100000.0),
                        str(active_cfg_dict.get("sharpe_frequency") or "DAILY"),
                        symbol=str(active_cfg_dict.get("symbol") or "SPX"),
                        strategy_metrics=metrics,
                    )
                    cache_run_regime_from_backtest(exp_store, run_id, daily_records, bm_iter)
                except Exception as e:
                    logger.debug(f"Could not cache iteration regime summary: {e}")
            seen_config_hashes[cfg_hash] = {
                "run_id": run_id,
                "metrics": copy.deepcopy(metrics),
                "shock_results": copy.deepcopy(shock_results),
            }

        iteration_api_error: Optional[str] = None
        if fast_rejected_zero_trades:
            critique = StrategyCritique(
                verdict="FAILED",
                supports_hypothesis=False,
                failure_reason="Zero closed trades across backtest window; entry criteria too restrictive or no matching contracts.",
                strengths=[],
                weaknesses=["No completed trades were executed."],
                loss_clusters_analysis="0 trades executed; stress testing and LLM critique skipped via fast-reject.",
                untested_blindspots=["Relax entry filters or target_delta/DTE constraints to generate trade samples."],
                open_questions=["Which entry constraint prevented trade execution?"],
            )
        elif _is_cancelled():
            sharpe_val = metrics.get("sharpe_ratio", 0.0)
            critique = StrategyCritique(
                verdict="FAILED" if "error" in metrics else ("PROMISING" if sharpe_val >= 1.2 else "NEUTRAL"),
                supports_hypothesis=None,
                failure_reason=None,
                strengths=[],
                weaknesses=[],
                loss_clusters_analysis="LLM critique skipped because the sweep was cancelled after backtest completion.",
                untested_blindspots=[],
                open_questions=[],
            )
        else:
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "CRITIQUING", "sharpe": metrics.get("sharpe_ratio", 0.0)})
            loss_trades = [t for t in closed_trades if extract_trade_pnl(t) < 0]
            try:
                critique_sig = inspect.signature(agent.critique_results)
                critique_kwargs: Dict[str, Any] = {
                    "hypothesis": hypo.hypothesis_text,
                    "metrics": metrics,
                    "shock_results": shock_results,
                    "loss_trades": loss_trades,
                }
                optional_critique_ctx = {
                    "goal": goal,
                    "strategy_config": active_cfg_dict,
                    "baseline_metrics": baseline_metrics,
                    "session_history": history_results,
                    "leaderboard_context": leaderboard_context_str,
                }
                for param_name, param_val in optional_critique_ctx.items():
                    if param_name in critique_sig.parameters:
                        critique_kwargs[param_name] = param_val
                critique = agent.critique_results(**critique_kwargs)
                if agent.last_parse_error:
                    iteration_fallbacks.append(agent.last_parse_error)
            except Exception as api_err:
                iteration_api_error = str(api_err)
                logger.error(f"Critique failed in iteration {iteration + 1}: {api_err}")
                if progress_callback:
                    progress_callback({"iteration": iteration + 1, "status": "API_ERROR", "error": iteration_api_error})
                sharpe_val = metrics.get("sharpe_ratio", 0.0)
                critique = StrategyCritique(
                    verdict="FAILED" if "error" in metrics else ("PROMISING" if sharpe_val >= 1.2 else "NEUTRAL"),
                    supports_hypothesis=None,
                    failure_reason=f"Critique API error: {iteration_api_error}",
                    strengths=[],
                    weaknesses=[],
                    loss_clusters_analysis=f"Critique skipped due to API error: {iteration_api_error}",
                )

        delta_vs_baseline = None
        if baseline_metrics:
            delta_vs_baseline = {
                "sharpe": round(metrics.get("sharpe_ratio", 0.0) - baseline_metrics.get("sharpe_ratio", 0.0), 3),
                "cagr": round(metrics.get("cagr", 0.0) - baseline_metrics.get("cagr", 0.0), 2),
                "max_dd": round(metrics.get("max_drawdown_pct", 0.0) - baseline_metrics.get("max_drawdown_pct", 0.0), 2),
                "win_rate": round(metrics.get("win_rate", 0.0) - baseline_metrics.get("win_rate", 0.0), 3),
            }

        verdict_str = critique.verdict if "error" not in metrics else "FAILED"
        active_kb_id = record_iteration_observation(
            kb_store=kb_store,
            exp_store=exp_store,
            session_title_to_kb=session_title_to_kb,
            touched_kb_ids=touched_kb_ids,
            hypo=hypo,
            hypo_id=hypo_id,
            run_id=run_id,
            goal=goal,
            base_strat_slug=base_strat_slug,
            run_strat_slug=run_strat_slug,
            prim_domain=prim_domain,
            sec_domains=sec_domains,
            active_cfg_dict=active_cfg_dict,
            metrics=metrics,
            shock_results=shock_results,
            critique=critique,
            delta_vs_baseline=delta_vs_baseline,
            parent_kb_id=effective_parent_kb_id,
        )

        run_trades = int(metrics.get("total_trades", len(closed_trades)) or 0)
        bench_dict = metrics.get("benchmark") if isinstance(metrics.get("benchmark"), dict) else {}
        result_summary = {
            "iteration": iteration + 1,
            "hypothesis_id": hypo_id,
            "kb_hypothesis_id": active_kb_id,
            "run_id": run_id,
            "parent_run_id": effective_parent_run_id,
            "strategy_type": run_strat_slug,
            "strategy_label": run_strat_label,
            "primary_domain": prim_domain,
            "secondary_domains": sec_domains,
            "hypothesis": hypo.hypothesis_text,
            "rationale": hypo.economic_rationale,
            "sharpe_ratio": metrics.get("sharpe_ratio", 0.0),
            "sortino_ratio": metrics.get("sortino_ratio", 0.0),
            "cagr": metrics.get("cagr", 0.0),
            "max_drawdown_pct": metrics.get("max_drawdown_pct", 0.0),
            "win_rate": metrics.get("win_rate", 0.0),
            "total_trades": run_trades,
            "time_in_market_pct": metrics.get("time_in_market_pct"),
            "active_days_benchmark": bench_dict.get("active_days_benchmark"),
            "verdict": verdict_str,
            "error": metrics.get("error"),
            "api_error": iteration_api_error,
            "fallback_used": bool(iteration_fallbacks),
            "parse_error": "; ".join(iteration_fallbacks) if iteration_fallbacks else None,
            "skipped_backtest": skipped_backtest,
            "deduplicated_from_run_id": deduplicated_from_run_id,
            "fast_rejected_zero_trades": fast_rejected_zero_trades,
            "policy_synthesized": synthesis.policy_code is not None,
            "config": active_cfg_dict,
            "policy_code": effective_policy_code,
            "mutations": synthesis.config_overrides,
            "shock_results": shock_results,
            "sub_strategy_metrics": metrics.get("sub_strategy_metrics"),
            "critique": critique.model_dump(),
            "delta_vs_baseline": delta_vs_baseline,
            "is_baseline": False,
        }
        history_results.append(result_summary)
        if progress_callback:
            progress_callback({
                "iteration": iteration + 1,
                "status": "ITERATION_COMPLETED",
                "hypothesis": hypo.hypothesis_text,
                "run_id": run_id,
                "sharpe": metrics.get("sharpe_ratio", 0.0),
                "cagr": metrics.get("cagr", 0.0),
                "max_drawdown_pct": metrics.get("max_drawdown_pct", 0.0),
                "total_trades": run_trades,
                "verdict": verdict_str,
                "summary": result_summary,
            })

        run_sharpe = metrics.get("sharpe_ratio", 0.0)
        if "error" not in metrics and run_id:
            run_id_to_record[run_id] = {
                "config": copy.deepcopy(active_cfg_dict),
                "hypothesis_id": hypo_id,
                "run_id": run_id,
                "kb_hypothesis_id": active_kb_id,
                "sharpe": run_sharpe,
            }
        if _should_promote_parent(
            metrics=metrics,
            run_sharpe=run_sharpe,
            parent_sharpe=parent_sharpe,
            run_trades=run_trades,
            parent_trades=parent_trades,
            daily_records_len=len(daily_records),
            fast_rejected_zero_trades=fast_rejected_zero_trades,
        ):
            parent_config_dict = copy.deepcopy(active_cfg_dict)
            parent_sharpe = max(parent_sharpe, run_sharpe)
            parent_trades = run_trades
            current_parent_id = hypo_id
            current_parent_run_id = run_id
            current_parent_kb_id = active_kb_id
            last_metrics = metrics
            last_hypothesis = hypo
        elif current_parent_id is None:
            current_parent_id = hypo_id
            current_parent_run_id = run_id
            current_parent_kb_id = active_kb_id
            last_metrics = metrics
            last_hypothesis = hypo

    session_review: Optional[SessionReview] = None
    review_fallback_used = False
    if history_results and not _is_cancelled():
        has_baseline = bool(include_baseline or any(r.get("is_baseline") or int(r.get("iteration") or 0) == 0 for r in history_results))
        session_review, review_fallback_used = _finalize_sweep_review(
            agent=agent,
            session_id=session_id,
            goal=goal,
            base_config_dict=base_config_dict,
            baseline_metrics=baseline_metrics,
            history_results=history_results,
            include_baseline=has_baseline,
            max_iterations=start_generation + max_iterations,
            base_strat_slug=base_strat_slug,
            touched_kb_ids=touched_kb_ids,
            exp_store=exp_store,
            kb_store=kb_store,
            progress_callback=progress_callback,
            leaderboard_context=leaderboard_context_str,
        )
    elif history_results and _is_cancelled() and exp_store:
        valid_runs = [
            r for r in history_results
            if r.get("run_id") and not r.get("error") and int(r.get("total_trades", 0) or 0) > 0
        ]
        if not valid_runs:
            valid_runs = [r for r in history_results if r.get("run_id") and not r.get("error")]
        if valid_runs:
            best_partial = max(valid_runs, key=lambda x: x.get("sharpe_ratio", -999.0))
            best_partial_id = best_partial.get("run_id")
            if best_partial_id:
                try:
                    exp_store.mark_best_run(session_id, best_partial_id)
                    for r in history_results:
                        r["is_best_in_session"] = r.get("run_id") == best_partial_id
                except Exception as e:
                    logger.warning(f"Could not mark best partial run {best_partial_id}: {e}")

    final_status = "CANCELLED" if _is_cancelled() else "COMPLETED"
    exp_store.update_session_status(session_id, final_status)
    if progress_callback:
        progress_callback({
            "status": "CANCELLED" if _is_cancelled() else "FINISHED",
            "total_runs": len(history_results),
            "review": session_review.model_dump() if session_review else None,
            "review_fallback_used": review_fallback_used,
        })

    return history_results
