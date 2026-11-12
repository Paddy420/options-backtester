"""
Knowledge Base curation helpers for recording iteration observations, linking
cross-strategy dossiers, writing session handovers, and distilling insights.
"""

import logging
from typing import Any, Dict, List, Optional

from backtester.agent.models import HypothesisProposal, SessionReview, StrategyCritique
from backtester.experiment_store import ExperimentStore
from backtester.knowledge_store import KnowledgeStore

logger = logging.getLogger(__name__)


def record_iteration_observation(
    kb_store: KnowledgeStore,
    exp_store: ExperimentStore,
    session_kb_hypo_by_strategy: Dict[str, str],
    hypo: HypothesisProposal,
    hypo_id: int,
    run_id: int,
    goal: str,
    base_strat_slug: str,
    run_strat_slug: str,
    prim_domain: str,
    sec_domains: List[str],
    active_cfg_dict: Dict[str, Any],
    metrics: Dict[str, Any],
    shock_results: List[Dict[str, Any]],
    critique: StrategyCritique,
    delta_vs_baseline: Optional[Dict[str, Any]],
) -> Optional[str]:
    """
    Phase 3 KB Update: Creates or appends an empirical observation to the strategy's
    hypothesis dossier (`Hxxx`), links it in `ExperimentStore`, and maintains cross-strategy links.
    """
    verdict_str = critique.verdict if "error" not in metrics else "FAILED"
    is_supported = (
        critique.supports_hypothesis
        if critique.supports_hypothesis is not None
        else (verdict_str == "PROMISING" or (delta_vs_baseline and delta_vs_baseline["sharpe"] > 0 and "error" not in metrics))
    )

    target_kb_id = None
    if hypo.kb_hypothesis_id and hypo.kb_hypothesis_id.upper().startswith("H"):
        cand_entry = kb_store.read_entry(hypo.kb_hypothesis_id)
        if cand_entry and cand_entry.get("strategy") == run_strat_slug:
            target_kb_id = cand_entry["id"]
    if not target_kb_id:
        target_kb_id = session_kb_hypo_by_strategy.get(run_strat_slug)

    sym = active_cfg_dict.get("symbol", "SPX")
    s_dt = active_cfg_dict.get("start_date", "")
    e_dt = active_cfg_dict.get("end_date", "")
    scope_str = f"{sym} ({s_dt} to {e_dt})"
    rel_strats = [base_strat_slug] if run_strat_slug != base_strat_slug else []

    failure_note = None
    if not is_supported and verdict_str == "FAILED":
        failure_note = critique.failure_reason or (
            critique.weaknesses[0] if critique.weaknesses else critique.loss_clusters_analysis
        )

    open_q = list(critique.open_questions or [])
    if not open_q and critique.next_hypotheses:
        open_q = [nh.hypothesis_text for nh in critique.next_hypotheses[:2]]

    blindspots = list(critique.untested_blindspots or [])
    if not blindspots and not shock_results:
        blindspots = ["Multi-Regime Shock Stress Verification (2020/2022)"]

    active_kb_id = target_kb_id
    try:
        is_appending = target_kb_id is not None
        obs_section = (
            f"## Empirical Observation (Run #{run_id})\n"
            f"- **Hypothesis Tested**: {hypo.hypothesis_text}\n"
            f"- **Verdict**: {verdict_str}\n"
            f"- **Sharpe Ratio**: {metrics.get('sharpe_ratio', 0.0):.2f} | "
            f"**CAGR**: {metrics.get('cagr', 0.0):.2f}% | "
            f"**Max Drawdown**: {metrics.get('max_drawdown_pct', 0.0):.2f}%\n"
            f"- **Critique**: {critique.loss_clusters_analysis}\n"
        )
        body_payload = (
            obs_section
            if is_appending
            else (
                f"# {hypo.kb_hypothesis_title or hypo.hypothesis_text}\n\n"
                f"## Economic Rationale\n{hypo.economic_rationale}\n\n"
                f"{obs_section}"
            )
        )
        kb_entry = kb_store.upsert_hypothesis(
            entry_id=target_kb_id,
            strategy=run_strat_slug,
            title=hypo.kb_hypothesis_title or goal[:70] or hypo.hypothesis_text[:70],
            primary_domain=prim_domain,
            secondary_domains=sec_domains,
            related_strategies=rel_strats,
            supporting_runs=[run_id] if is_supported else [],
            contradicting_runs=[] if is_supported else [run_id],
            tested_scope=scope_str,
            key_finding=(
                f"Sharpe {metrics.get('sharpe_ratio', 0.0):.2f}, "
                f"CAGR {metrics.get('cagr', 0.0):.1f}%, "
                f"MaxDD {metrics.get('max_drawdown_pct', 0.0):.1f}%. "
                f"{critique.loss_clusters_analysis}"
            ),
            failure_reason=failure_note,
            untested_blindspots=blindspots,
            open_questions=open_q,
            body=body_payload,
            append_body=is_appending,
        )
        active_kb_id = kb_entry["id"]
        session_kb_hypo_by_strategy[run_strat_slug] = active_kb_id
        exp_store.link_kb_hypothesis(hypo_id, active_kb_id)

        if run_strat_slug != base_strat_slug and base_strat_slug in session_kb_hypo_by_strategy:
            base_kb_id = session_kb_hypo_by_strategy[base_strat_slug]
            base_dossier = kb_store.read_entry(base_kb_id)
            if base_dossier:
                kb_store.upsert_hypothesis(
                    entry_id=base_kb_id,
                    strategy=base_strat_slug,
                    title=base_dossier["title"],
                    primary_domain=base_dossier["primary_domain"],
                    related_strategies=[run_strat_slug],
                )
    except Exception as kb_err:
        logger.warning(f"Failed to update KB hypothesis dossier: {kb_err}")

    return active_kb_id


def finalize_session_knowledge(
    kb_store: KnowledgeStore,
    session_id: str,
    base_strat_slug: str,
    session_kb_hypo_by_strategy: Dict[str, str],
    session_review: SessionReview,
    final_best_run_id: Optional[int],
    history_results: List[Dict[str, Any]],
) -> None:
    """
    Phase 4 KB Finalization: Appends session handover to touched dossiers, persists
    LLM-validated insights, and distills rules/guardrails once evidence reaches >= 2 runs.
    """
    for strat_kb_id in session_kb_hypo_by_strategy.values():
        try:
            dossier = kb_store.read_entry(strat_kb_id)
            if dossier:
                handover_md = (
                    f"\n\n## Session Handover & Best-Run Review (Session {session_id})\n"
                    f"- **Verified Best Run**: Run #{final_best_run_id} "
                    f"{'(Vetoed Sharpe Heuristic: ' + session_review.best_run_rationale + ')' if session_review.heuristic_overridden else ''}\n"
                    f"- **Best Run Rationale**: {session_review.best_run_rationale}\n"
                    f"- **Iteration Budget Exhaustion**: {session_review.iteration_budget_exhaustion_analysis}\n"
                    f"- **Untested Blindspots**: {'; '.join(session_review.untested_blindspots) if session_review.untested_blindspots else 'None'}\n"
                    f"- **Open Questions**: {'; '.join(session_review.open_questions) if session_review.open_questions else 'None'}\n"
                    f"- **Recommended Next Hypotheses**: {'; '.join(session_review.next_recommended_hypotheses) if session_review.next_recommended_hypotheses else 'None'}\n"
                )
                merged_blindspots = list(dict.fromkeys((dossier.get("untested_blindspots") or []) + session_review.untested_blindspots))
                merged_questions = list(dict.fromkeys((dossier.get("open_questions") or []) + session_review.open_questions))
                kb_store.upsert_hypothesis(
                    entry_id=strat_kb_id,
                    strategy=dossier["strategy"],
                    title=dossier["title"],
                    primary_domain=dossier["primary_domain"],
                    untested_blindspots=merged_blindspots,
                    open_questions=merged_questions,
                    body=handover_md,
                    append_body=True,
                )
        except Exception as kb_handover_err:
            logger.warning(f"Could not write handover into KB dossier {strat_kb_id}: {kb_handover_err}")

    default_derived = list(session_kb_hypo_by_strategy.values())
    for ins in (session_review.validated_insights or []):
        if not isinstance(ins, dict):
            continue
        ins_title = str(ins.get("title") or ins.get("rule") or ins.get("name") or "").strip()
        if not ins_title:
            continue
        derived = ins.get("derived_from") or default_derived
        if not derived:
            continue
        try:
            ins_type = str(ins.get("insight_type") or ins.get("type") or "RULE").upper()
            if ins_type not in ("RULE", "GUARDRAIL", "PLAYBOOK", "REGIME_CONDITION"):
                ins_type = "RULE"
            ins_body = str(ins.get("body") or ins.get("description") or ins.get("rationale") or ins_title).strip()
            kb_store.upsert_insight(
                strategy=str(ins.get("strategy") or base_strat_slug),
                title=ins_title,
                derived_from=list(derived),
                primary_domain=str(ins.get("primary_domain") or "00_strategy_general"),
                secondary_domains=ins.get("secondary_domains") or [],
                related_strategies=ins.get("related_strategies") or [],
                insight_type=ins_type,
                supporting_runs_count=int(ins.get("supporting_runs_count") or len(history_results)),
                tested_scope=str(ins.get("tested_scope") or ""),
                boundary_conditions=str(ins.get("boundary_conditions") or ""),
                body=f"# {ins_title}\n\n{ins_body}\n",
            )
        except Exception as val_ins_err:
            logger.warning(f"Could not persist validated insight '{ins_title}': {val_ins_err}")

    for strat_kb_id in session_kb_hypo_by_strategy.values():
        try:
            dossier = kb_store.read_entry(strat_kb_id)
            if dossier:
                supp_cnt = len(dossier.get("supporting_runs") or [])
                contra_cnt = len(dossier.get("contradicting_runs") or [])
                if supp_cnt >= 2 or contra_cnt >= 2:
                    is_guardrail = contra_cnt > supp_cnt
                    kb_store.upsert_insight(
                        strategy=dossier["strategy"],
                        title=f"{'Guardrail: Avoid ' if is_guardrail else 'Distilled Finding: '}{dossier['title']}",
                        derived_from=[strat_kb_id],
                        primary_domain=dossier["primary_domain"],
                        secondary_domains=dossier.get("secondary_domains") or [],
                        related_strategies=dossier.get("related_strategies") or [],
                        insight_type="GUARDRAIL" if is_guardrail else "RULE",
                        supporting_runs_count=supp_cnt + contra_cnt,
                        tested_scope=dossier.get("tested_scope", ""),
                        boundary_conditions=dossier.get("failure_reason") or "; ".join(dossier.get("untested_blindspots") or []),
                        body=(
                            f"# {dossier['title']}\n\n"
                            f"Derived from Hypothesis `{strat_kb_id}` "
                            f"(Supporting runs: {supp_cnt}, Contradicting runs: {contra_cnt}).\n\n"
                            f"## Core Takeaway\n{dossier.get('key_finding', '')}\n"
                        ),
                    )
        except Exception as ins_err:
            logger.warning(f"Could not distill insight for {strat_kb_id}: {ins_err}")
