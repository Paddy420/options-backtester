"""
Context formatting and retrieval helpers (Leaderboard benchmarks, Knowledge Base
dossier budgeting, and scouted dossier assembly) for the Options Strategy Agent.
"""

import re
import json
import logging
from typing import Any, Dict, List, Optional

from backtester.experiment_store import ExperimentStore

logger = logging.getLogger(__name__)


def build_leaderboard_context(
    exp_store: ExperimentStore,
    strategy: Optional[str] = None,
    limit: int = 5,
) -> str:
    """
    Retrieves top historical backtest runs from ExperimentStore (Studio & Lab)
    to ground conversational discussions and hypothesis generation in empirical benchmarks.
    """
    try:
        strat_filter = strategy if (strategy and strategy != "all") else "all"
        rows = exp_store.get_top_hypotheses(metric="sharpe_ratio", limit=limit, strategy=strat_filter)
        if not rows and strat_filter != "all":
            rows = exp_store.get_top_hypotheses(metric="sharpe_ratio", limit=limit, strategy="all")

        if not rows:
            return "No prior leaderboard runs found."

        strat_title = strategy or "all strategies"
        lines = [f"Prior Top Runs / Benchmarks (Leaderboard for '{strat_title}'):"]
        for idx, r in enumerate(rows, 1):
            run_id = r.get("run_id") or r.get("id") or "?"
            source = r.get("source") or ("STUDIO" if r.get("session_id") == "studio_manual" else "LAB")
            gen = r.get("generation")
            gen_str = f" (Gen {gen})" if source == "LAB" and gen is not None else ""

            sharpe = r.get("sharpe_ratio")
            sharpe_str = f"{sharpe:.2f}" if isinstance(sharpe, (int, float)) else "N/A"
            sortino = r.get("sortino_ratio")
            sortino_str = f"{sortino:.2f}" if isinstance(sortino, (int, float)) else "N/A"
            cagr = r.get("cagr")
            cagr_str = f"{cagr:.1f}%" if isinstance(cagr, (int, float)) else "N/A"
            max_dd = r.get("max_drawdown_pct")
            max_dd_str = f"{max_dd:.1f}%" if isinstance(max_dd, (int, float)) else "N/A"
            win_rate = r.get("win_rate")
            if isinstance(win_rate, (int, float)):
                wr_val = win_rate if win_rate > 1 else win_rate * 100
                win_rate_str = f"{wr_val:.0f}%"
            else:
                win_rate_str = "N/A"
            trades = r.get("total_trades", "-")

            shock_str = ""
            shocks = r.get("shock_results") or []
            if isinstance(shocks, list) and shocks:
                worst_shock = min(
                    shocks,
                    key=lambda s: float(s.get("max_drawdown_pct") if s.get("max_drawdown_pct") is not None else 0.0),
                )
                ws_dd = worst_shock.get("max_drawdown_pct")
                ws_name = worst_shock.get("shock_name", "Shock")
                if isinstance(ws_dd, (int, float)):
                    shock_str = f", WorstShock {ws_name} {ws_dd:.1f}%"

            desc = r.get("hypothesis_text") or "Standard Setup"
            start_d = r.get("start_date") or ""
            end_d = r.get("end_date") or ""
            period_str = f" | {start_d} to {end_d}" if start_d and end_d else ""

            setup_parts = []
            cfg = {}
            if "config_json" in r and r["config_json"]:
                try:
                    cfg = json.loads(r["config_json"]) if isinstance(r["config_json"], str) else r["config_json"]
                except Exception:
                    pass
            elif "config" in r and isinstance(r["config"], dict):
                cfg = r["config"]

            if isinstance(cfg, dict) and cfg:
                subs = cfg.get("sub_strategies") or []
                if isinstance(subs, list) and len(subs) > 1:
                    sub_strs = [
                        f"{s.get('name', 'Sub')} ({int(round(float(s.get('allocation_pct', 1.0)) * 100))}%)"
                        for s in subs if isinstance(s, dict)
                    ]
                    setup_parts.append(f"Composite: {' + '.join(sub_strs)}")
                legs = cfg.get("legs", [])
                if isinstance(legs, list) and legs:
                    anchor = legs[0]
                    if str(anchor.get("option_type", "")).upper() == "UNDERLYING":
                        setup_parts.append(f"{anchor.get('action', 'BUY')} UNDERLYING")
                    else:
                        tdte = anchor.get("target_dte")
                        tdelta = anchor.get("target_delta")
                        if tdte is not None:
                            setup_parts.append(f"{tdte} DTE")
                        if tdelta is not None:
                            setup_parts.append(f"Delta {tdelta}")
                        if len(legs) > 1 and legs[1].get("strike_offset") is not None:
                            setup_parts.append(f"Offset {legs[1]['strike_offset']} Pt")

                exit_rules = cfg.get("exit_rules", {})
                if isinstance(exit_rules, dict):
                    pt = exit_rules.get("profit_target_pct") or cfg.get("profit_target_pct")
                    sl = exit_rules.get("stop_loss_pct") or cfg.get("stop_loss_pct")
                    dte_lim = exit_rules.get("dte_limit") or cfg.get("dte_limit")
                else:
                    pt = cfg.get("profit_target_pct")
                    sl = cfg.get("stop_loss_pct")
                    dte_lim = cfg.get("dte_limit")

                if pt is not None:
                    setup_parts.append(f"PT {int(pt * 100 if pt <= 1 else pt)}%")
                if sl is not None:
                    setup_parts.append(f"SL {int(sl * 100 if sl <= 1 else sl)}%")
                if dte_lim is not None:
                    setup_parts.append(f"Exit-DTE {dte_lim}")

                cer = None
                if isinstance(cfg.get("entry_filters"), dict):
                    cer = cfg["entry_filters"].get("custom_entry_rules")
                if not cer:
                    cer = cfg.get("custom_entry_rules")
                if cer and isinstance(cer, list) and len(cer) > 0:
                    setup_parts.append(f"Filter: {', '.join(str(c) for c in cer[:2])}")

            setup_summary = f" [Setup: {', '.join(setup_parts)}]" if setup_parts else ""

            lines.append(
                f"{idx}. Run #{run_id} ({source}{gen_str}{period_str}): "
                f"Sharpe {sharpe_str}, Sortino {sortino_str}, CAGR {cagr_str}, MaxDD {max_dd_str}, WinRate {win_rate_str} ({trades} Trades{shock_str})"
                f"{setup_summary} - \"{desc}\""
            )
        return "\n".join(lines)
    except Exception as e:
        logger.debug(f"Could not build leaderboard context: {e}")
        return ""


def summarize_config_for_history(cfg: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Produces a compact, path-free configuration summary for `session_history`
    so `generate_hypothesis` can reason accurately when branching via `parent_run_id`.
    """
    if not isinstance(cfg, dict) or not cfg:
        return {}

    legs_summary = [
        {
            k: leg[k]
            for k in ("action", "option_type", "target_dte", "target_delta", "strike_offset", "contracts")
            if isinstance(leg, dict) and leg.get(k) is not None
        }
        for leg in (cfg.get("legs") or [])
    ]
    ef = cfg.get("entry_filters") if isinstance(cfg.get("entry_filters"), dict) else {}
    er = cfg.get("exit_rules") if isinstance(cfg.get("exit_rules"), dict) else {}

    summary: Dict[str, Any] = {
        "legs": legs_summary,
        "sizing_mode": cfg.get("sizing_mode"),
        "risk_pct": cfg.get("risk_pct"),
        "margin_mode": cfg.get("margin_mode"),
        "has_policy_code": bool(cfg.get("policy_code")),
    }
    clean_er = {k: v for k, v in er.items() if v not in (None, [], {})}
    if clean_er:
        summary["exit_rules"] = clean_er
    clean_ef = {
        k: v
        for k, v in ef.items()
        if k in (
            "weekdays",
            "custom_entry_rules",
            "min_entry_premium",
            "min_underlying_price",
            "min_days_between_entries",
            "max_entries_per_week",
            "max_entries_per_month",
            "cooldown_after_exit_days",
            "cooldown_after_loss_days",
            "require_signal_reset",
            "min_spot_move_pct_since_last_entry",
        )
        and v not in (None, [], {}, False)
    }
    if clean_ef:
        summary["entry_filters"] = clean_ef
    roll_rules = cfg.get("roll_rules") or []
    if roll_rules:
        summary["roll_rules"] = roll_rules
    sub_strategies = cfg.get("sub_strategies") or []
    if isinstance(sub_strategies, list) and len(sub_strategies) > 1:
        summary["sub_strategies"] = [
            {
                "id": s.get("id"),
                "name": s.get("name"),
                "allocation_pct": s.get("allocation_pct", 1.0),
                "max_margin_usage_pct": s.get("max_margin_usage_pct"),
                "activation_rules": s.get("activation_rules") or [],
                "force_exit_on_deactivate": bool(s.get("force_exit_on_deactivate", False)),
                **summarize_config_for_history(s),
            }
            for s in sub_strategies if isinstance(s, dict)
        ]
    return {k: v for k, v in summary.items() if v is not None}


def format_dossier_body_for_prompt(body: str, max_chars: int = 2000) -> str:
    """
    Formats a KB dossier body within `max_chars` without cutting off recent handovers.
    Preserves the intro/Economic Rationale and latest Session Handover, filling remaining
    budget with the most recent sections in chronological order.
    """
    text = (body or "").strip()
    if len(text) <= max_chars:
        return text

    sections = re.split(r"\n(?=## )", text)
    if len(sections) <= 1:
        head_len = max_chars // 4
        marker = "\n\n... [older iterations truncated] ...\n\n"
        tail_len = max(100, max_chars - head_len - len(marker))
        return f"{text[:head_len].rstrip()}{marker}{text[-tail_len:].lstrip()}"

    must_keep = {0}
    for idx, sec in enumerate(sections):
        if sec.startswith("## Economic Rationale"):
            must_keep.add(idx)
            break
    for idx in range(len(sections) - 1, -1, -1):
        if sections[idx].startswith("## Session Handover"):
            must_keep.add(idx)
            break

    marker = "\n\n... [older iterations truncated] ...\n\n"
    selected = set(must_keep)
    used = sum(len(sections[i]) for i in selected) + max(0, len(selected) - 1) * 2

    for idx in range(len(sections) - 1, -1, -1):
        if idx in selected:
            continue
        cost = len(sections[idx]) + 2
        if used + cost + len(marker) <= max_chars:
            selected.add(idx)
            used += cost

    ordered = sorted(selected)
    parts: List[str] = []
    for pos, idx in enumerate(ordered):
        if pos > 0 and idx != ordered[pos - 1] + 1:
            parts.append("... [older iterations truncated] ...")
        parts.append(sections[idx].strip())

    result = "\n\n".join(parts)
    if len(result) > max_chars:
        head_len = max_chars // 4
        tail_len = max(100, max_chars - head_len - len(marker))
        return f"{result[:head_len].rstrip()}{marker}{result[-tail_len:].lstrip()}"
    return result


def format_scouted_kb_context(
    kb_indexes_str: str,
    selected_entries: List[Dict[str, Any]],
) -> str:
    """
    Combines compact domain indexes with scouted dossier bodies so the hypothesis generator
    sees full `[Hxxx]` context without implicitly hijacking unrelated hypotheses.
    """
    kb_context_str = kb_indexes_str

    for entry in selected_entries:
        formatted_body = format_dossier_body_for_prompt(entry.get("body", ""), max_chars=2000)
        kb_context_str += (
            f"\n\n### Detailed File [{entry.get('id')}] {entry.get('title')} ({entry.get('bucket')}):\n"
            f"Scope: {entry.get('tested_scope')}\n"
            f"Open Questions: {entry.get('open_questions')}\n"
            f"Untested Blindspots: {entry.get('untested_blindspots')}\n"
            f"{formatted_body}"
        )

    return kb_context_str


def format_existing_insights_for_review(
    kb_store: Any,
    strategy: Optional[str] = None,
    max_chars: int = 2500,
) -> str:
    """
    Formats a compact list of existing KB insights (`Ixxx`) so the SessionReview agent
    can choose between PATCH (`insight_id='I001'`) and PUT (`insight_id='NEW'`).
    """
    if kb_store is None:
        return "None recorded yet."
    try:
        entries = kb_store.search_entries(
            strategy=strategy or None,
            category="insights",
            include_global=True,
        )
    except Exception:
        return "None recorded yet."
    if not entries:
        return "None recorded yet."

    lines: List[str] = []
    used = 0
    for e in entries:
        derived = ", ".join(e.get("derived_from") or []) or "-"
        bounds = (e.get("boundary_conditions") or "").strip()
        scope = (e.get("tested_scope") or "").strip()
        line = (
            f"- [{e.get('id')}] ({e.get('insight_type') or e.get('bucket') or 'RULE'} | "
            f"{e.get('strategy')}/{e.get('primary_domain')} | derived_from: {derived}) "
            f"{e.get('title')}"
        )
        if scope:
            line += f" | Scope: {scope}"
        if bounds:
            line += f" | Boundaries: {bounds[:160]}"
        if used + len(line) + 1 > max_chars:
            lines.append("... [additional insights truncated]")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines) if lines else "None recorded yet."
