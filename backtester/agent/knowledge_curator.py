"""
Knowledge Base curation helpers for recording iteration observations, linking
cross-strategy dossiers, writing session handovers, and distilling insights.
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

from backtester.agent.models import HypothesisProposal, SessionReview, StrategyCritique
from backtester.experiment_store import ExperimentStore
from backtester.knowledge_store import KnowledgeStore
from backtester.strategy_classifier import extract_constituent_strategy_slugs

logger = logging.getLogger(__name__)


def record_iteration_observation(
    kb_store: KnowledgeStore,
    exp_store: ExperimentStore,
    session_title_to_kb: Dict[Tuple[str, str], str],
    touched_kb_ids: List[str],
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
    parent_kb_id: Optional[str] = None,
) -> Optional[str]:
    """
    Phase 3 KB Update: Creates or appends an empirical observation to a hypothesis dossier (`Hxxx`),
    preserving distinct hypotheses within the same strategy as separate dossiers unless explicitly
    continued via `kb_hypothesis_id` or an identical in-session `kb_hypothesis_title`.
    """
    verdict_str = critique.verdict if "error" not in metrics else "FAILED"
    is_supported = (
        critique.supports_hypothesis
        if critique.supports_hypothesis is not None
        else (verdict_str == "PROMISING" or (delta_vs_baseline and delta_vs_baseline["sharpe"] > 0 and "error" not in metrics))
    )

    raw_kb_id = (hypo.kb_hypothesis_id or "").strip().upper()
    target_kb_id = None
    if raw_kb_id.startswith("H"):
        cand_entry = kb_store.read_entry(raw_kb_id)
        if cand_entry and cand_entry.get("strategy") == run_strat_slug:
            target_kb_id = cand_entry["id"]
    elif raw_kb_id != "NEW":
        title_key = (hypo.kb_hypothesis_title or "").strip().lower()
        if title_key:
            target_kb_id = session_title_to_kb.get((run_strat_slug, title_key))

    sym = active_cfg_dict.get("symbol", "SPX")
    s_dt = active_cfg_dict.get("start_date", "")
    e_dt = active_cfg_dict.get("end_date", "")
    scope_str = f"{sym} ({s_dt} to {e_dt})"
    rel_strats = [base_strat_slug] if run_strat_slug != base_strat_slug else []
    for cs in extract_constituent_strategy_slugs(active_cfg_dict):
        if cs != run_strat_slug and cs not in rel_strats:
            rel_strats.append(cs)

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
        sub_metrics = metrics.get("sub_strategy_metrics") or {}
        sub_breakdown_md = ""
        if isinstance(sub_metrics, dict) and len(sub_metrics) > 1:
            sub_lines = ["- **Sub-Strategy Breakdown**:"]
            for sm in sub_metrics.values():
                if isinstance(sm, dict):
                    s_name = sm.get("name", sm.get("id", "Sub"))
                    s_alloc = int(round(float(sm.get("allocation_pct", 1.0)) * 100))
                    s_trades = sm.get("total_trades", 0)
                    s_wr = sm.get("win_rate_pct", 0.0)
                    s_pnl = sm.get("total_pnl", 0.0)
                    s_rules = ", ".join(sm.get("activation_rules") or []) or "always active"
                    sub_lines.append(
                        f"  - *{s_name}* ({s_alloc}% | {s_rules}): {s_trades} Trades, Win Rate {s_wr:.1f}%, PnL ${s_pnl:,.2f}"
                    )
            sub_breakdown_md = "\n".join(sub_lines) + "\n"

        obs_section = (
            f"## Empirical Observation (Run #{run_id})\n"
            f"- **Hypothesis Tested**: {hypo.hypothesis_text}\n"
            f"- **Verdict**: {verdict_str}\n"
            f"- **Sharpe Ratio**: {metrics.get('sharpe_ratio', 0.0):.2f} | "
            f"**CAGR**: {metrics.get('cagr', 0.0):.2f}% | "
            f"**Max Drawdown**: {metrics.get('max_drawdown_pct', 0.0):.2f}%\n"
            f"{sub_breakdown_md}"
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
        canonical_title = hypo.kb_hypothesis_title or hypo.hypothesis_text[:70] or goal[:70]
        kb_entry = kb_store.upsert_hypothesis(
            entry_id=target_kb_id,
            strategy=run_strat_slug,
            title=canonical_title,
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
        if active_kb_id not in touched_kb_ids:
            touched_kb_ids.append(active_kb_id)
        if hypo.kb_hypothesis_title and hypo.kb_hypothesis_title.strip():
            session_title_to_kb[(run_strat_slug, hypo.kb_hypothesis_title.strip().lower())] = active_kb_id
        exp_store.link_kb_hypothesis(hypo_id, active_kb_id)

        if run_strat_slug != base_strat_slug and parent_kb_id:
            parent_dossier = kb_store.read_entry(parent_kb_id)
            if parent_dossier and parent_dossier.get("strategy") != run_strat_slug:
                kb_store.upsert_hypothesis(
                    entry_id=parent_kb_id,
                    strategy=parent_dossier["strategy"],
                    title=parent_dossier["title"],
                    primary_domain=parent_dossier["primary_domain"],
                    related_strategies=[run_strat_slug],
                )
    except Exception as kb_err:
        logger.warning(f"Failed to update KB hypothesis dossier: {kb_err}")

    return active_kb_id


def finalize_session_knowledge(
    kb_store: KnowledgeStore,
    session_id: str,
    base_strat_slug: str,
    touched_kb_ids: List[str],
    session_review: SessionReview,
    final_best_run_id: Optional[int],
    history_results: List[Dict[str, Any]],
) -> None:
    """
    Phase 4 KB Finalization: Appends session handover to all touched dossiers, persists
    LLM-validated insights, and distills rules/guardrails once evidence reaches >= 2 runs.
    """
    unique_kb_ids = list(dict.fromkeys(kid for kid in touched_kb_ids if kid))
    for strat_kb_id in unique_kb_ids:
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

    default_derived = unique_kb_ids
    has_valid_traded_run = (
        not history_results
        or any(
            not r.get("error")
            and not r.get("fast_rejected_zero_trades")
            and (int(r.get("total_trades") or 0) > 0 or r.get("verdict") != "FAILED")
            for r in history_results
        )
    )
    if not has_valid_traded_run and session_review.validated_insights:
        logger.info(
            f"Session {session_id}: skipping {len(session_review.validated_insights)} validated_insights "
            "because no non-error run executed trades."
        )
    default_related_strats: List[str] = []
    for r in history_results:
        cfg_r = r.get("config")
        if isinstance(cfg_r, dict):
            for c_slug in extract_constituent_strategy_slugs(cfg_r):
                if c_slug not in default_related_strats:
                    default_related_strats.append(c_slug)

    covered_kb_ids = set()
    for ins in (session_review.validated_insights or [] if has_valid_traded_run else []):
        ins_dict = ins.model_dump() if hasattr(ins, "model_dump") else (ins if isinstance(ins, dict) else {})
        if not ins_dict:
            continue
        ins_title = str(ins_dict.get("title") or ins_dict.get("rule") or ins_dict.get("name") or "").strip()
        if not ins_title:
            continue
        raw_insight_id = str(ins_dict.get("insight_id") or "").strip().upper()
        target_insight_id = None
        cand_ins = None
        if raw_insight_id.startswith("I"):
            cand_ins = kb_store.read_entry(raw_insight_id)
            if cand_ins and cand_ins.get("category") == "insights":
                target_insight_id = cand_ins["id"]

        derived = ins_dict.get("derived_from") or default_derived or (cand_ins.get("derived_from") if cand_ins else [])
        if not derived:
            continue
        try:
            ins_type = str(ins_dict.get("insight_type") or ins_dict.get("type") or "RULE").upper()
            if ins_type not in ("RULE", "GUARDRAIL", "PLAYBOOK", "REGIME_CONDITION"):
                ins_type = "RULE"
            ins_body = str(ins_dict.get("body") or ins_dict.get("description") or ins_dict.get("rationale") or ins_title).strip()
            sup_count = ins_dict.get("supporting_runs_count")
            merged_related = list(dict.fromkeys(list(ins_dict.get("related_strategies") or []) + default_related_strats))
            kb_store.upsert_insight(
                entry_id=target_insight_id,
                strategy=str(ins_dict.get("strategy") or base_strat_slug),
                title=ins_title,
                derived_from=list(derived),
                primary_domain=str(ins_dict.get("primary_domain") or "00_strategy_general"),
                secondary_domains=ins_dict.get("secondary_domains") or [],
                related_strategies=merged_related,
                insight_type=ins_type,
                supporting_runs_count=int(sup_count if sup_count is not None else len(history_results)),
                tested_scope=str(ins_dict.get("tested_scope") or ""),
                boundary_conditions=str(ins_dict.get("boundary_conditions") or ""),
                body=f"# {ins_title}\n\n{ins_body}\n",
            )
            covered_kb_ids.update(str(d) for d in derived if d)
        except Exception as val_ins_err:
            logger.warning(f"Could not persist validated insight '{ins_title}': {val_ins_err}")

    for strat_kb_id in unique_kb_ids:
        if strat_kb_id in covered_kb_ids:
            continue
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
