import os
import re
import json
import time
import inspect
import logging
import copy
from typing import Optional, List, Dict, Any, Callable, Tuple
from datetime import datetime

from backtester.agent.models import (
    HypothesisProposal,
    StrategySynthesis,
    StrategyCritique,
    KnowledgeScoutDecision,
    SessionReview
)
from backtester.agent.prompts import (
    SYSTEM_ORCHESTRATOR_PROMPT,
    SYSTEM_SCOUT_PROMPT,
    SYSTEM_HYPOTHESIS_PROMPT,
    SYSTEM_CRITIQUE_PROMPT,
    SYSTEM_REVIEW_PROMPT,
    HYPOTHESIS_GENERATION_PROMPT,
    CRITIQUE_PROMPT,
    SCOUT_KNOWLEDGE_PROMPT,
    SESSION_REVIEW_PROMPT
)
from backtester.policies.sandbox import PreFlightValidator
from backtester.experiment_store import ExperimentStore
from backtester.knowledge_store import KnowledgeStore
from backtester.strategy_classifier import classify_strategy, get_strategy_label, VALID_DOMAIN_SLUGS
from backtester.config import BacktestConfig, compute_config_hash
from backtester.api import resolve_relative_data_paths, execute_backtest_with_metrics
from backtester.portfolio import extract_trade_pnl
from backtester.stress_tester import ShockStressTester
from backtester.data_service import DataService

logger = logging.getLogger(__name__)

class StrategyAgentOrchestrator:
    """
    Lightweight, native Python Orchestrator using Google Gemini API (`GEMINI_API_KEY`).
    Powers conversational strategy discussion, rule synthesis, and the closed-loop autonomous research cycle.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "gemini-3.8-flash",
        kb_store: Optional[KnowledgeStore] = None,
        exp_store: Optional[ExperimentStore] = None,
        allow_offline_mock: bool = False,
        retry_delays: Tuple[float, ...] = (1.0, 2.0),
    ):
        if api_key is not None:
            self.api_key = api_key
        else:
            self.api_key = os.environ.get("GEMINI_API_KEY")
        self.model = os.environ.get("GEMINI_MODEL", model)
        self.client = None
        self.kb_store = kb_store
        self.exp_store = exp_store
        self.allow_offline_mock = allow_offline_mock
        self.retry_delays = retry_delays
        self.last_api_error: Optional[str] = None

        if self.api_key:
            try:
                from google import genai
                self.client = genai.Client(api_key=self.api_key)
            except Exception as e:
                self.last_api_error = str(e)
                logger.warning(f"Could not initialize Google GenAI Client: {e}")

    def _get_kb_store(self, exp_store: Optional[ExperimentStore] = None) -> KnowledgeStore:
        if self.kb_store is not None:
            return self.kb_store
        db_p = exp_store.db_path if exp_store else (self.exp_store.db_path if self.exp_store else None)
        kb_dir = None
        if db_p:
            abs_db = os.path.abspath(db_p)
            # If running in an isolated test/temp directory (e.g. pytest tmp_path), isolate KB dir there too
            if abs_db.startswith("/tmp/") or "pytest" in abs_db:
                kb_dir = os.path.join(os.path.dirname(abs_db), "knowledge_base")
        return KnowledgeStore(base_dir=kb_dir, db_path=db_p)

    def _get_exp_store(self, exp_store: Optional[ExperimentStore] = None) -> ExperimentStore:
        if exp_store is not None:
            return exp_store
        if self.exp_store is not None:
            return self.exp_store
        return ExperimentStore()

    def get_leaderboard_context(
        self,
        strategy: Optional[str] = None,
        exp_store: Optional[ExperimentStore] = None,
        limit: int = 5,
    ) -> str:
        """
        Retrieves top historical backtest runs from ExperimentStore (Studio & Lab)
        to ground conversational discussions and hypothesis generation in actual empirical benchmarks.
        """
        try:
            store = self._get_exp_store(exp_store)
            strat_filter = strategy if (strategy and strategy != "all") else "all"
            rows = store.get_top_hypotheses(metric="sharpe_ratio", limit=limit, strategy=strat_filter)
            if not rows and strat_filter != "all":
                # Fallback to general top runs if strategy-specific is empty
                rows = store.get_top_hypotheses(metric="sharpe_ratio", limit=limit, strategy="all")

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

                desc = r.get("hypothesis_text") or "Standard Setup"
                start_d = r.get("start_date") or ""
                end_d = r.get("end_date") or ""
                period_str = f" | {start_d} to {end_d}" if start_d and end_d else ""

                # Extract key setup parameter snapshot from config_json if available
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
                    legs = cfg.get("legs", [])
                    if isinstance(legs, list) and legs:
                        anchor = legs[0]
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
                    f"Sharpe {sharpe_str}, CAGR {cagr_str}, MaxDD {max_dd_str}, WinRate {win_rate_str} ({trades} Trades)"
                    f"{setup_summary} - \"{desc}\""
                )
            return "\n".join(lines)
        except Exception as e:
            logger.debug(f"Could not build leaderboard context: {e}")
            return ""

    def search_knowledge(
        self,
        strategy: Optional[str] = None,
        domain: Optional[str] = None,
        category: Optional[str] = None,
        bucket: Optional[str] = None,
        query: Optional[str] = None,
        include_global: bool = True,
    ) -> List[Dict[str, Any]]:
        """Interactive Knowledge Tool: Searches the structured 8-domain Knowledge Base."""
        return self._get_kb_store().search_entries(
            strategy=strategy,
            domain=domain,
            category=category,
            bucket=bucket,
            query=query,
            include_global=include_global,
        )

    def read_knowledge_entry(self, entry_id: str, strategy: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Interactive Knowledge Tool: Reads the full YAML frontmatter and Markdown of Hxxx or Ixxx."""
        return self._get_kb_store().read_entry(entry_id=entry_id, strategy=strategy)

    def upsert_hypothesis(self, **kwargs) -> Dict[str, Any]:
        """Interactive Knowledge Tool: Creates or updates an overarching hypothesis dossier (Hxxx)."""
        return self._get_kb_store().upsert_hypothesis(**kwargs)

    def upsert_insight(self, **kwargs) -> Dict[str, Any]:
        """Interactive Knowledge Tool: Creates or refines a distilled insight (Ixxx) derived from hypotheses."""
        return self._get_kb_store().upsert_insight(**kwargs)

    @staticmethod
    def infer_domains_from_changes(
        suggested_changes: Optional[Dict[str, Any]],
        policy_code: Optional[str] = None
    ) -> Tuple[str, List[str]]:
        """
        Deterministically maps parameter overrides to primary_domain and secondary_domains
        according to our 8-domain architecture (`00` through `07`).
        """
        touched = set()
        changes = suggested_changes or {}

        for k in changes.keys():
            kl = k.lower()
            if kl in ("legs", "target_dte", "target_delta", "strike_offset"):
                touched.add("01_setup_and_legs")
            elif kl in ("entry_filters", "weekdays", "custom_entry_rules", "min_entry_premium", "sma_period", "atr_period", "distance_to_sma_atr_min", "distance_to_sma_atr_max"):
                touched.add("02_entry_and_filters")
            elif kl in ("exit_rules", "roll_rules", "profit_target_pct", "stop_loss_pct", "dte_limit", "custom_exit_rules"):
                touched.add("03_exit_and_rolling")
            elif kl in ("sizing_mode", "risk_pct", "margin_mode", "max_margin_usage_pct", "slippage", "initial_capital"):
                touched.add("04_sizing_and_risk")
            elif kl in ("policy_code",):
                touched.add("06_custom_policy")

        if policy_code:
            touched.add("06_custom_policy")

        sorted_doms = sorted(list(touched))
        if len(sorted_doms) == 0:
            return "00_strategy_general", []
        if len(sorted_doms) == 1:
            return sorted_doms[0], []
        return "07_multi_factor", sorted_doms

    def is_live(self) -> bool:
        return self.client is not None

    @staticmethod
    def _parse_json_object(raw_text: str) -> Dict[str, Any]:
        """
        Robustly parses a JSON dictionary from LLM output even if wrapped in markdown fences or prose.
        """
        text = (raw_text or "").strip()
        if not text:
            raise ValueError("Empty response text")

        # 1. Try fenced ```json ... ``` block first
        for tag in ("```json:parameters", "```json", "```"):
            if tag in text:
                candidate = text.split(tag, 1)[1].split("```", 1)[0].strip()
                try:
                    parsed = json.loads(candidate)
                    if isinstance(parsed, dict):
                        return parsed
                except Exception:
                    pass

        # 2. Try direct json.loads
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

        # 3. Extract outermost { ... } object
        start_idx = text.find("{")
        end_idx = text.rfind("}")
        if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
            parsed = json.loads(text[start_idx : end_idx + 1])
            if isinstance(parsed, dict):
                return parsed

        raise ValueError("Could not extract valid JSON object from response")

    @staticmethod
    def _apply_config_overrides(
        base_cfg_dict: Dict[str, Any],
        overrides: Optional[Dict[str, Any]],
        policy_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Merges flat or nested strategy overrides cleanly into a copy of `base_cfg_dict`.
        """
        active_cfg_dict = copy.deepcopy(base_cfg_dict)
        for k, v in (overrides or {}).items():
            if k == "entry_filters" and isinstance(v, dict):
                merged_ef = dict(active_cfg_dict.get("entry_filters", {}))
                merged_ef.update(v)
                active_cfg_dict["entry_filters"] = merged_ef
            elif k == "exit_rules" and isinstance(v, dict):
                merged_er = dict(active_cfg_dict.get("exit_rules", {}))
                merged_er.update(v)
                active_cfg_dict["exit_rules"] = merged_er
            elif k in ("profit_target_pct", "stop_loss_pct", "dte_limit", "custom_exit_rules"):
                merged_er = dict(active_cfg_dict.get("exit_rules", {}))
                merged_er[k] = v
                active_cfg_dict["exit_rules"] = merged_er
            elif k in (
                "weekdays",
                "custom_entry_rules",
                "min_entry_premium",
                "min_underlying_price",
                "sma_period",
                "atr_period",
                "distance_to_sma_atr_min",
                "distance_to_sma_atr_max",
            ):
                merged_ef = dict(active_cfg_dict.get("entry_filters", {}))
                merged_ef[k] = v
                active_cfg_dict["entry_filters"] = merged_ef
            elif k == "legs" and isinstance(v, list):
                active_cfg_dict["legs"] = copy.deepcopy(v)
            elif k == "roll_rules" and isinstance(v, list):
                active_cfg_dict["roll_rules"] = copy.deepcopy(v)
            elif k in ("target_delta", "target_dte", "strike_offset") and "legs" in active_cfg_dict:
                new_legs = copy.deepcopy(active_cfg_dict["legs"])
                if new_legs and len(new_legs) > 0:
                    if k == "target_delta":
                        new_delta = float(v)
                        for idx, leg in enumerate(new_legs):
                            is_offset_wing = idx > 0 and leg.get("strike_offset") is not None and leg.get("mode") != "DELTA"
                            if idx == 0 or (leg.get("action") == "SELL" and not is_offset_wing):
                                leg["target_delta"] = new_delta
                                leg["strike_offset"] = None
                            elif not is_offset_wing and leg.get("action") == "BUY" and leg.get("target_delta") is not None:
                                # Ensure delta-defined long wing stays strictly below short anchor delta
                                if float(leg["target_delta"]) >= new_delta:
                                    leg["target_delta"] = max(0.01, round(new_delta - 0.05, 4))
                    elif k == "target_dte":
                        for leg in new_legs:
                            leg["target_dte"] = int(v)
                    elif k == "strike_offset" and len(new_legs) > 1:
                        offset_mag = abs(float(v))
                        updated_any = False
                        for idx, leg in enumerate(new_legs):
                            if idx > 0 and (leg.get("strike_offset") is not None or leg.get("action") == "BUY"):
                                opt_type = str(leg.get("option_type", "P")).upper()
                                leg["strike_offset"] = -offset_mag if opt_type == "P" else offset_mag
                                leg["target_delta"] = None
                                updated_any = True
                        if not updated_any:
                            opt_type = str(new_legs[1].get("option_type", "P")).upper()
                            new_legs[1]["strike_offset"] = -offset_mag if opt_type == "P" else offset_mag
                            new_legs[1]["target_delta"] = None
                active_cfg_dict["legs"] = new_legs
            elif k == "policy_code":
                if v:
                    active_cfg_dict["policy_code"] = v
                else:
                    active_cfg_dict.pop("policy_code", None)
            else:
                active_cfg_dict[k] = v

        if policy_code:
            active_cfg_dict["policy_code"] = policy_code
        elif policy_code == "" or (overrides and "policy_code" in overrides and not overrides["policy_code"]):
            active_cfg_dict.pop("policy_code", None)
        return active_cfg_dict

    @staticmethod
    def _is_transient_api_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        transient_tokens = (
            "429", "500", "503", "504", "timeout", "timed out",
            "rate limit", "quota", "resourceexhausted", "unavailable", "connection",
        )
        return any(tok in msg for tok in transient_tokens)

    def _can_attempt_repair(self) -> bool:
        """True if live API is configured or `_call_gemini` has been overridden (e.g. in tests)."""
        if self.is_live():
            return True
        return getattr(self._call_gemini, "__func__", None) is not StrategyAgentOrchestrator._call_gemini

    def _call_gemini(
        self,
        prompt: str,
        system_instruction: str = SYSTEM_ORCHESTRATOR_PROMPT,
        response_schema: Any = None,
    ) -> str:
        """Invokes Gemini model with retry/backoff, or uses offline mock only when explicitly enabled."""
        if not self.is_live():
            if self.allow_offline_mock:
                return self._offline_fallback_response(prompt)
            self.last_api_error = self.last_api_error or "GEMINI_API_KEY is not configured."
            raise RuntimeError(self.last_api_error)

        gen_config: Dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": 0.4,
        }
        if response_schema is not None:
            gen_config["response_mime_type"] = "application/json"
            if hasattr(response_schema, "model_json_schema"):
                gen_config["response_json_schema"] = response_schema.model_json_schema()
            elif isinstance(response_schema, dict):
                gen_config["response_json_schema"] = response_schema
            else:
                gen_config["response_schema"] = response_schema

        attempts = 1 + len(self.retry_delays)
        last_exc: Optional[Exception] = None
        for attempt in range(attempts):
            try:
                response = self.client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=gen_config,
                )
                self.last_api_error = None
                return response.text or ""
            except Exception as e:
                last_exc = e
                self.last_api_error = str(e)
                if attempt < len(self.retry_delays) and self._is_transient_api_error(e):
                    delay = self.retry_delays[attempt]
                    logger.warning(f"Transient Gemini API error (attempt {attempt + 1}/{attempts}): {e}. Retrying in {delay}s...")
                    if delay > 0:
                        time.sleep(delay)
                    continue
                logger.error(f"Gemini API invocation failed: {e}")
                raise

        raise RuntimeError(str(last_exc) if last_exc else "Gemini API invocation failed")

    def _invoke_gemini(
        self,
        prompt: str,
        response_schema: Any = None,
        system_instruction: str = SYSTEM_ORCHESTRATOR_PROMPT,
    ) -> str:
        """
        Calls `self._call_gemini`, passing `response_schema` and `system_instruction` when supported
        while remaining backward-compatible with 1-arg test mocks (`orchestrator._call_gemini = lambda p: ...`).
        """
        kwargs: Dict[str, Any] = {}
        try:
            sig = inspect.signature(self._call_gemini)
            params = sig.parameters
            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            if has_varkw or "response_schema" in params:
                kwargs["response_schema"] = response_schema
            if has_varkw or "system_instruction" in params:
                kwargs["system_instruction"] = system_instruction
        except Exception:
            kwargs = {}
        if kwargs:
            return self._call_gemini(prompt, **kwargs)
        return self._call_gemini(prompt)

    def _offline_fallback_response(self, prompt: str) -> str:
        """Deterministic offline mock when GEMINI_API_KEY is not set."""
        lower_p = prompt.lower()
        if "economic hypothesis" in lower_p:
            if "drawdown" in lower_p or "crash" in lower_p or "tail" in lower_p:
                return json.dumps({
                    "hypothesis_text": "Mitigate tail risk by tightening stop loss and taking profits at 50%",
                    "economic_rationale": "High IV expansion regimes lead to outsized gamma losses on short options.",
                    "suggested_changes": {
                        "exit_rules": {"stop_loss_pct": 1.5, "profit_target_pct": 0.50},
                        "risk_pct": 0.015
                    }
                })
            elif "cagr" in lower_p or "rendite" in lower_p or "sharpe" in lower_p:
                return json.dumps({
                    "hypothesis_text": "Extend target DTE to 45 and short delta to 0.16 for smoother theta capture",
                    "economic_rationale": "45 DTE options maximize the sweet spot of volatility premium decay with reduced gamma risk.",
                    "suggested_changes": {
                        "target_dte": 45,
                        "exit_rules": {"profit_target_pct": 0.60, "dte_limit": 14}
                    }
                })
            else:
                return json.dumps({
                    "hypothesis_text": "Optimize short delta to 0.16 and take profit at 50% to capture volatility risk premium",
                    "economic_rationale": "Lower short delta provides a stronger statistical edge and reduces drawdown frequency.",
                    "suggested_changes": {"profit_target_pct": 0.50, "risk_pct": 0.015}
                })
        elif "analyze the completed backtest run" in lower_p or "sample loss trades:" in lower_p:
            return json.dumps({
                "verdict": "PROMISING",
                "supports_hypothesis": True,
                "failure_reason": None,
                "strengths": ["Consistent volatility risk premium capture with controlled drawdown."],
                "weaknesses": ["Monitor tail exposure during rapid volatility spikes."],
                "loss_clusters_analysis": "Losses primarily observed during sharp market pullbacks.",
                "untested_blindspots": ["High-volatility bear market stress regimes (2020/2022)"],
                "open_questions": ["Does combining an IV regime filter or delta roll improve tail resilience?"],
                "next_hypotheses": []
            })
        elif "domain leaf indexes" in lower_p or "scout" in lower_p:
            found_ids = re.findall(r"\b([HI]\d{3})\b", prompt)
            return json.dumps({
                "needed_entry_ids": found_ids[:2] if found_ids else [],
                "scout_rationale": "Inspect verified empirical baselines to guide next mutation."
            })
        elif "deterministic sharpe candidate" in lower_p or "review and handover" in lower_p:
            cand_m = re.search(r"Run #(\d+)", prompt)
            cand_id = int(cand_m.group(1)) if cand_m else 1
            return json.dumps({
                "verified_best_run_id": cand_id,
                "heuristic_candidate_id": cand_id,
                "heuristic_overridden": False,
                "best_run_rationale": "Candidate verified; optimal risk-adjusted Sharpe performance confirmed across tested regimes.",
                "iteration_budget_exhaustion_analysis": "Completed scheduled research iterations. Multi-regime shock testing and fine strike sensitivity remaining for subsequent sweeps.",
                "validated_insights": [],
                "untested_blindspots": ["Multi-year regime transitions and extreme tail events"],
                "open_questions": ["What is the optimal stop-loss threshold under elevated VIX conditions?"],
                "next_recommended_hypotheses": ["Test dynamic DTE extension during volatility expansions"]
            })
        elif "synthesize" in lower_p or "policy" in lower_p:
            return json.dumps({
                "explanation": "Synthesized strategy parameter updates aligning with economic hypothesis.",
                "config_overrides": {},
                "policy_code": None
            })
        else:
            return """Strategy analysis complete. I recommend testing a delta roll at 0.30 delta to reduce tail drawdowns in high volatility regimes.

```json:parameters
{
  "target_dte": 35,
  "target_delta": 0.20
}
```
"""

    def discuss_strategy(
        self,
        user_message: str,
        current_config: Dict[str, Any],
        chat_history: Optional[List[Dict[str, str]]] = None,
        exp_store: Optional[ExperimentStore] = None
    ) -> Dict[str, Any]:
        """
        Conversational entry point for discussing strategies and translating user ideas into logic.
        Returns markdown reply, optional validated policy code, and structured parameter updates.
        """
        history_str = ""
        if chat_history:
            for msg in chat_history[-6:]:
                role = msg.get("role", "user")
                text = msg.get("content", "")
                history_str += f"{role.upper()}: {text}\n"

        strat_slug, _ = classify_strategy(current_config)

        # Retrieve relevant Leaderboard Benchmarks (historical top runs) for current strategy
        leaderboard_section = ""
        try:
            lb_text = self.get_leaderboard_context(strategy=strat_slug, exp_store=exp_store, limit=5)
            if lb_text and "No prior leaderboard runs" not in lb_text:
                leaderboard_section = f"\nPrior Leaderboard Benchmarks ({strat_slug} & Studio/Lab Top Runs):\n{lb_text}\n"
        except Exception as lb_err:
            logger.debug(f"Could not attach Leaderboard context to discuss_strategy: {lb_err}")

        # Retrieve relevant Knowledge Base context (Dead-Ends, Guardrails & Open Explorations) for current strategy
        kb_section = ""
        try:
            kb = self._get_kb_store(exp_store)
            kb_ctx = kb.get_relevant_context_for_sweep(strategy=strat_slug, max_detailed_files=2)
            deep_idx = kb_ctx.get("deep_indexes_markdown", "")
            if deep_idx and "No prior knowledge entries" not in deep_idx:
                kb_section = f"\nPrior Research Knowledge Base ({strat_slug} & _global — Dead-Ends & Guardrails First):\n{deep_idx[:2500]}\n"
        except Exception as kb_err:
            logger.debug(f"Could not attach KB context to discuss_strategy: {kb_err}")

        prompt = f"""
Current Strategy Configuration:
{json.dumps(current_config, indent=2, default=str)}
{leaderboard_section}
{kb_section}
Recent Conversation:
{history_str}

User Instruction / Question:
{user_message}

Task:
1. Provide a sharp, quantitative answer addressing the user's trading logic (and reference prior Leaderboard benchmark runs and Knowledge Base findings/guardrails if applicable).
2. If you suggest changing or setting specific strategy parameters (e.g. target_dte, target_delta, strike_offset, initial_capital, risk_pct, sizing_mode, margin_mode, max_margin_usage_pct, earn_interest, custom_entry_rules, custom_exit_rules, profit_target_pct, stop_loss_pct, dte_limit, weekdays, legs, roll_rules), output a JSON block with tag ```json:parameters
{{
  "field_name": new_value
}}
```
For legs, wings (leg > 1) can specify `strike_offset` (points offset relative to previous leg, e.g. -25.0) or `target_delta`.
For indicators / market filters, PREFER concise expressions in `custom_entry_rules` or `custom_exit_rules` (e.g. ["(price - sma(200)) / atr(14) < 13", "vix < 25"]).
Only include fields that are newly set or altered.
3. Only if you need advanced programmatic order execution (like rolling legs or dynamic contract sizing), synthesize a Composable Policy (AdjustmentPolicy, SizingPolicy, or FilterPolicy) in a ```python ``` code block.
Return your response in clear markdown format.
"""
        try:
            response_text = self._call_gemini(prompt)
        except Exception as api_err:
            err_msg = str(api_err)
            logger.error(f"discuss_strategy failed: {err_msg}")
            return {
                "reply": f"⚠️ KI-Anfrage fehlgeschlagen: {err_msg}",
                "policy_code": None,
                "suggested_config": None,
                "changed_fields": [],
                "api_error": err_msg,
            }

        # Extract code block if present
        policy_code = None
        if "```python" in response_text:
            parts = response_text.split("```python")
            if len(parts) > 1:
                code_segment = parts[1].split("```")[0].strip()
                # Run pre-flight check
                is_valid, msg, _ = PreFlightValidator.validate(code_segment)
                if is_valid:
                    policy_code = code_segment
                else:
                    logger.warning(f"Extracted policy code failed pre-flight: {msg}")

        # Extract structured parameter updates if present
        valid_param_keys = {
            "target_dte", "target_delta", "strike_offset", "initial_capital", "risk_pct",
            "profit_target_pct", "stop_loss_pct", "dte_limit", "weekdays",
            "legs", "roll_rules", "entry_filters", "exit_rules",
            "sizing_mode", "margin_mode", "max_margin_usage_pct",
            "earn_interest", "custom_entry_rules", "custom_exit_rules",
            "min_entry_premium", "min_underlying_price", "sma_period", "atr_period",
            "distance_to_sma_atr_min", "distance_to_sma_atr_max",
            "start_date", "end_date", "slippage", "sharpe_frequency",
            "close_open_trades_on_end", "symbol", "policy_code",
        }
        suggested_config = None
        for tag in ["```json:parameters", "```json"]:
            if tag in response_text:
                try:
                    seg = response_text.split(tag)[1].split("```")[0].strip()
                    parsed = json.loads(seg)
                    if isinstance(parsed, dict) and any(k in parsed for k in valid_param_keys):
                        # Normalize nested entry_filters / exit_rules so top-level keys are also accessible to the UI
                        normalized = dict(parsed)
                        for nested_key in ("entry_filters", "exit_rules"):
                            if isinstance(normalized.get(nested_key), dict):
                                for nk, nv in normalized[nested_key].items():
                                    if nk in valid_param_keys and nk not in normalized:
                                        normalized[nk] = nv
                        suggested_config = normalized
                        break
                except Exception:
                    pass

        changed_fields = [k for k in (suggested_config or {}).keys() if k not in ("entry_filters", "exit_rules")] or (
            list(suggested_config.keys()) if suggested_config else []
        )

        return {
            "reply": response_text,
            "policy_code": policy_code,
            "suggested_config": suggested_config,
            "changed_fields": changed_fields
        }

    def generate_hypothesis(
        self,
        goal: str,
        parent_hypothesis: Optional[Dict[str, Any]] = None,
        previous_metrics: Optional[Dict[str, Any]] = None,
        base_config: Optional[Dict[str, Any]] = None,
        focus_areas: Optional[List[str]] = None,
        knowledge_context: Optional[str] = None,
        session_history: Optional[List[Dict[str, Any]]] = None,
        leaderboard_context: Optional[str] = None,
    ) -> HypothesisProposal:
        """
        Formulates an economic hypothesis based on the research objective, baseline strategy,
        prior Leaderboard benchmarks (Studio & Lab), prior Knowledge Base entries (Dead-Ends & Open-Loops First),
        and full session run history.
        """
        prompt = HYPOTHESIS_GENERATION_PROMPT.format(
            goal=goal,
            base_config=json.dumps(base_config or {}, default=str),
            focus_areas=json.dumps(focus_areas or ["all"], default=str),
            parent_hypothesis=json.dumps(parent_hypothesis or {}, default=str),
            previous_metrics=json.dumps(previous_metrics or {}, default=str)
        )
        if leaderboard_context:
            prompt += f"\n\nHistorical Benchmark Runs on Leaderboard (Top prior performers from Studio & Lab — learn from their setups and seek to beat them):\n{leaderboard_context}\n"
        if knowledge_context:
            prompt += f"\n\nPrior Knowledge Base Context (Dead-Ends & Open Explorations First - DO NOT repeat Dead Ends; build upon Open Questions):\n{knowledge_context}\n"
        if session_history:
            compact_hist = [
                {
                    "iteration": r.get("iteration"),
                    "hypothesis": r.get("hypothesis"),
                    "mutations": r.get("mutations"),
                    "sharpe_ratio": r.get("sharpe_ratio"),
                    "cagr": r.get("cagr"),
                    "max_drawdown_pct": r.get("max_drawdown_pct"),
                    "verdict": r.get("verdict"),
                }
                for r in session_history
            ]
            prompt += f"\nAll Runs in Current Session So Far:\n{json.dumps(compact_hist, indent=2, default=str)}\n"

        raw_resp = self._invoke_gemini(
            prompt,
            response_schema=HypothesisProposal,
            system_instruction=SYSTEM_HYPOTHESIS_PROMPT,
        )
        try:
            data = self._parse_json_object(raw_resp)
            return HypothesisProposal(**data)
        except Exception:
            return HypothesisProposal(
                hypothesis_text=f"Adapt strategy for objective: {goal}",
                economic_rationale="Empirical optimization of risk-reward ratio across volatility regimes.",
                suggested_changes={"risk_pct": 0.015, "profit_target_pct": 0.50}
            )

    def _repair_policy_code(
        self,
        failed_code: str,
        error_msg: str,
        hypothesis: HypothesisProposal,
        base_config: Dict[str, Any],
    ) -> Optional[str]:
        """Attempts a single LLM repair pass when a generated policy fails PreFlightValidator."""
        if not self._can_attempt_repair():
            return None
        repair_prompt = f"""The Python policy class you generated failed PreFlightValidator with this exact error:
{error_msg}

Failed Policy Code:
```python
{failed_code}
```

Hypothesis: {hypothesis.hypothesis_text}
Base Config: {json.dumps(base_config, default=str)}

Fix ONLY the policy code so it passes PreFlightValidator (allowed modules: math, datetime, typing, polars, dataclasses; must implement evaluate, calculate_contracts, or allow_entry; must handle empty option chains). Return a StrategySynthesis JSON with the fixed `policy_code`."""
        try:
            raw_resp = self._invoke_gemini(
                repair_prompt,
                response_schema=StrategySynthesis,
                system_instruction=SYSTEM_ORCHESTRATOR_PROMPT,
            )
            data = self._parse_json_object(raw_resp)
            repaired_code = data.get("policy_code")
            if isinstance(repaired_code, str) and repaired_code.strip():
                is_valid, msg2, _ = PreFlightValidator.validate(repaired_code)
                if is_valid:
                    logger.info("Policy repair loop succeeded on second attempt.")
                    return repaired_code
                logger.warning(f"Repaired policy still failed pre-flight validation: {msg2}")
        except Exception as e:
            logger.warning(f"Policy repair attempt failed: {e}")
        return None

    def _repair_config_overrides(
        self,
        failed_cfg: Dict[str, Any],
        error_msg: str,
        hypothesis: HypothesisProposal,
    ) -> Optional[Dict[str, Any]]:
        """Attempts a single LLM repair pass when BacktestConfig validation fails."""
        if not self._can_attempt_repair():
            return None
        repair_prompt = f"""The strategy configuration failed BacktestConfig Pydantic validation with this exact error:
{error_msg}

Failing Configuration:
{json.dumps(failed_cfg, indent=2, default=str)}

Hypothesis: {hypothesis.hypothesis_text}
Suggested Changes: {json.dumps(hypothesis.suggested_changes, default=str)}

Return a StrategySynthesis JSON whose `config_overrides` fixes the validation error (e.g., valid RollRule fields or LegConfig target_delta/strike_offset mutual exclusion)."""
        try:
            raw_resp = self._invoke_gemini(
                repair_prompt,
                response_schema=StrategySynthesis,
                system_instruction=SYSTEM_ORCHESTRATOR_PROMPT,
            )
            data = self._parse_json_object(raw_resp)
            overrides = data.get("config_overrides")
            if isinstance(overrides, dict) and overrides:
                return overrides
        except Exception as e:
            logger.warning(f"Config repair attempt failed: {e}")
        return None

    def synthesize_strategy(
        self,
        hypothesis: HypothesisProposal,
        base_config: Dict[str, Any],
        fast_path: bool = False,
        focus_areas: Optional[List[str]] = None,
    ) -> StrategySynthesis:
        """
        Translates a hypothesis into an executable configuration and validated policy code.
        When `fast_path=True` (used in `run_autonomous_sweep`), skips the redundant second LLM call
        whenever `hypothesis.suggested_changes` already defines the mutation and no custom Python
        policy synthesis is explicitly required.
        """
        if fast_path:
            focus_wants_policy = any(
                k in str(f).lower()
                for f in (focus_areas or [])
                for k in ("policy", "06_custom_policy", "code", "python")
            )
            inline_policy = getattr(hypothesis, "policy_code", None)
            if not inline_policy and isinstance(hypothesis.suggested_changes, dict):
                inline_policy = hypothesis.suggested_changes.get("policy_code")

            needs_policy_llm = (
                bool(getattr(hypothesis, "requires_policy_synthesis", False))
                or (focus_wants_policy and not inline_policy)
                or (not hypothesis.suggested_changes and not inline_policy)
            )
            if not needs_policy_llm:
                validated_policy = None
                if inline_policy and isinstance(inline_policy, str) and inline_policy.strip():
                    is_valid, msg, _ = PreFlightValidator.validate(inline_policy)
                    if is_valid:
                        validated_policy = inline_policy
                    else:
                        logger.warning(f"Inline hypothesis policy failed pre-flight validation: {msg}. Attempting 1x repair...")
                        validated_policy = self._repair_policy_code(inline_policy, msg, hypothesis, base_config)
                        if not validated_policy:
                            logger.warning("Discarding inline policy_code after failed repair.")
                return StrategySynthesis(
                    explanation=hypothesis.economic_rationale or "Applied structured hypothesis parameters directly.",
                    config_overrides=dict(hypothesis.suggested_changes or {}),
                    policy_code=validated_policy,
                )

        prompt = f"""
Base Strategy Config:
{json.dumps(base_config, indent=2, default=str)}

Hypothesis to Implement:
Text: {hypothesis.hypothesis_text}
Rationale: {hypothesis.economic_rationale}
Suggested Changes: {json.dumps(hypothesis.suggested_changes)}

Task:
Produce a StrategySynthesis with:
1. explanation: concise explanation of changes.
2. config_overrides: dictionary of parameter overrides (e.g. target_dte, risk_pct).
3. policy_code: optional valid Python policy class (implementing evaluate, calculate_contracts, or allow_entry).
"""
        raw_resp = self._invoke_gemini(
            prompt,
            response_schema=StrategySynthesis,
            system_instruction=SYSTEM_ORCHESTRATOR_PROMPT,
        )
        try:
            data = self._parse_json_object(raw_resp)
            synthesis = StrategySynthesis(**data)

            # Merge hypothesis.suggested_changes as baseline so no proposed parameters are lost
            merged_overrides = dict(hypothesis.suggested_changes or {})
            if synthesis.config_overrides:
                for k, v in synthesis.config_overrides.items():
                    if k in ("entry_filters", "exit_rules") and isinstance(v, dict) and isinstance(merged_overrides.get(k), dict):
                        merged_overrides[k] = {**merged_overrides[k], **v}
                    else:
                        merged_overrides[k] = v
            synthesis.config_overrides = merged_overrides

            # Validate synthesized policy code if present
            if synthesis.policy_code:
                is_valid, msg, _ = PreFlightValidator.validate(synthesis.policy_code)
                if not is_valid:
                    logger.warning(f"Generated policy failed pre-flight validation: {msg}. Attempting 1x repair...")
                    repaired = self._repair_policy_code(synthesis.policy_code, msg, hypothesis, base_config)
                    synthesis.policy_code = repaired
                    if not repaired:
                        logger.warning("Discarding policy_code after failed repair.")
            return synthesis
        except Exception:
            return StrategySynthesis(
                explanation="Applied suggested parameter updates.",
                config_overrides=dict(hypothesis.suggested_changes or {}),
                policy_code=None
            )

    def critique_results(
        self,
        hypothesis: str,
        metrics: Dict[str, Any],
        shock_results: List[Dict[str, Any]],
        loss_trades: List[Any]
    ) -> StrategyCritique:
        """
        Analyzes performance metrics, tail events, and loss clusters to generate critique and follow-up hypotheses.
        """
        loss_summary = []
        for t in loss_trades[:5]:
            pnl = extract_trade_pnl(t)
            reason = getattr(t, "exit_reason", "")
            entry = str(getattr(t, "entry_date", ""))
            exit_d = str(getattr(t, "exit_date", ""))
            loss_summary.append(f"Trade {entry}->{exit_d}: PnL=${pnl:,.2f}, Exit={reason}")

        prompt = CRITIQUE_PROMPT.format(
            hypothesis=hypothesis,
            metrics_summary=json.dumps(metrics, indent=2, default=str),
            shock_summary=json.dumps(shock_results, indent=2, default=str),
            loss_trades_summary="\n".join(loss_summary) if loss_summary else "No major losses."
        )
        raw_resp = self._invoke_gemini(
            prompt,
            response_schema=StrategyCritique,
            system_instruction=SYSTEM_CRITIQUE_PROMPT,
        )
        try:
            data = self._parse_json_object(raw_resp)
            return StrategyCritique(**data)
        except Exception:
            sharpe = metrics.get("sharpe_ratio", 0.0)
            verdict = "PROMISING" if sharpe >= 1.2 else ("NEUTRAL" if sharpe >= 0.8 else "FAILED")
            supports = sharpe >= 0.8 and "error" not in metrics
            return StrategyCritique(
                verdict=verdict,
                supports_hypothesis=supports,
                failure_reason=None if supports else "Insufficient risk-adjusted return or excessive drawdown cluster.",
                strengths=[f"Sharpe ratio achieved: {sharpe:.2f}"],
                weaknesses=["Needs further tail risk mitigation in market shocks."],
                loss_clusters_analysis="Losses primarily observed during rapid market pullbacks.",
                untested_blindspots=["High-volatility bear market stress regimes (2020/2022)"] if not shock_results else [],
                open_questions=["Does combining an IV regime filter or delta roll improve tail resilience?"],
                next_hypotheses=[]
            )

    @staticmethod
    def _format_dossier_body_for_prompt(body: str, max_chars: int = 2000) -> str:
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

    def scout_knowledge(
        self,
        goal: str,
        domain_indexes: str
    ) -> KnowledgeScoutDecision:
        """
        Agentic Scout Step (Weg B):
        Inspects the domain leaf indexes (neutral SUPPORTED, CONTRADICTED, OPEN)
        and decides whether to retrieve full text for specific dossiers.
        """
        if not domain_indexes or "No prior knowledge entries" in domain_indexes:
            return KnowledgeScoutDecision(needed_entry_ids=[], scout_rationale="No prior entries found in domain.")

        prompt = SCOUT_KNOWLEDGE_PROMPT.format(
            goal=goal,
            domain_indexes=domain_indexes
        )
        raw_resp = self._invoke_gemini(
            prompt,
            response_schema=KnowledgeScoutDecision,
            system_instruction=SYSTEM_SCOUT_PROMPT,
        )
        try:
            data = self._parse_json_object(raw_resp)
            return KnowledgeScoutDecision(**data)
        except Exception as e:
            logger.debug(f"Failed to parse scout decision, continuing with index only: {e}")
            return KnowledgeScoutDecision(needed_entry_ids=[], scout_rationale="Proceeding with index summaries.")

    def review_and_finalize_session(
        self,
        goal: str,
        base_config: Dict[str, Any],
        baseline_metrics: Optional[Dict[str, Any]],
        history_results: List[Dict[str, Any]],
        candidate_best_run: Optional[Dict[str, Any]],
        iterations_executed: int,
        max_iterations: int,
    ) -> SessionReview:
        """
        Conducts Phase 4 Session Review & Handover:
        Critically evaluates the deterministic Sharpe candidate against robustness, drawdown,
        trade count, and stress tests. Reflects on iteration budget limits and formulates next steps.
        """
        cand_id = candidate_best_run.get("run_id") if candidate_best_run else None
        cand_sharpe = candidate_best_run.get("sharpe_ratio", 0.0) if candidate_best_run else 0.0
        cand_cagr = candidate_best_run.get("cagr", 0.0) if candidate_best_run else 0.0
        cand_maxdd = candidate_best_run.get("max_drawdown_pct", 0.0) if candidate_best_run else 0.0
        cand_trades = candidate_best_run.get("total_trades", 0) if candidate_best_run else 0

        compact_history = []
        for r in history_results:
            critique_obj = r.get("critique")
            compact_critique = None
            if isinstance(critique_obj, dict):
                compact_critique = {
                    "verdict": critique_obj.get("verdict"),
                    "loss_clusters_analysis": critique_obj.get("loss_clusters_analysis"),
                    "weaknesses": critique_obj.get("weaknesses"),
                    "failure_reason": critique_obj.get("failure_reason"),
                }
            compact_history.append({
                "run_id": r.get("run_id"),
                "iteration": r.get("iteration"),
                "is_baseline": r.get("is_baseline", False),
                "strategy_type": r.get("strategy_type"),
                "hypothesis": r.get("hypothesis"),
                "sharpe_ratio": r.get("sharpe_ratio"),
                "sortino_ratio": r.get("sortino_ratio"),
                "cagr": r.get("cagr"),
                "max_drawdown_pct": r.get("max_drawdown_pct"),
                "win_rate": r.get("win_rate"),
                "total_trades": r.get("total_trades", 0),
                "verdict": r.get("verdict"),
                "shock_results": r.get("shock_results"),
                "mutations": r.get("mutations"),
                "critique": compact_critique,
            })

        prompt = SESSION_REVIEW_PROMPT.format(
            goal=goal,
            base_config=json.dumps(base_config or {}, default=str),
            baseline_metrics=json.dumps(baseline_metrics or {}, default=str),
            session_history=json.dumps(compact_history, indent=2, default=str),
            candidate_id=cand_id if cand_id is not None else "None",
            candidate_sharpe=f"{cand_sharpe:.2f}" if cand_id is not None else "0.00",
            candidate_cagr=f"{cand_cagr:.2f}" if cand_id is not None else "0.00",
            candidate_maxdd=f"{cand_maxdd:.2f}" if cand_id is not None else "0.00",
            candidate_trades=cand_trades if cand_id is not None else 0,
            iterations_executed=iterations_executed,
            max_iterations=max_iterations,
        )
        try:
            raw_resp = self._invoke_gemini(
                prompt,
                response_schema=SessionReview,
                system_instruction=SYSTEM_REVIEW_PROMPT,
            )
            data = self._parse_json_object(raw_resp)
            review = SessionReview(**data)
            all_run_ids = {r.get("run_id") for r in history_results if r.get("run_id") is not None}
            if review.verified_best_run_id not in all_run_ids:
                review.verified_best_run_id = cand_id
            if cand_id is not None:
                review.heuristic_candidate_id = cand_id
                review.heuristic_overridden = (review.verified_best_run_id != cand_id)
            return review
        except Exception as e:
            logger.warning(f"Failed to complete LLM SessionReview, falling back to deterministic candidate: {e}")
            return SessionReview(
                verified_best_run_id=cand_id,
                heuristic_candidate_id=cand_id,
                heuristic_overridden=False,
                best_run_rationale=f"Selected candidate Run #{cand_id} based on optimal Sharpe ratio ({cand_sharpe:.2f}).",
                iteration_budget_exhaustion_analysis=f"Completed {iterations_executed} allocated research iterations. Multi-regime stress testing remaining for follow-up sweeps.",
                validated_insights=[],
                untested_blindspots=["Multi-regime transitions and tail-risk events"],
                open_questions=["How does the strategy behave under sustained volatility spikes?"],
                next_recommended_hypotheses=["Refine stop loss and profit targets dynamically based on VIX"]
            )

    def _prepare_clean_config(self, raw_cfg: Dict[str, Any], valid_keys: set) -> Dict[str, Any]:
        """
        Sanitizes and normalizes configuration dict for BacktestConfig:
        - Resolves relative file paths (index_file_path, options_dir)
        - Auto-downloads missing index OHLC data if necessary
        - Sanitizes option legs (removes mode, resolves conflicting delta/offset)
        - Maps top-level overrides into entry_filters and exit_rules
        """
        cfg = copy.deepcopy(raw_cfg)

        # 1. Resolve index_file_path and options_dir
        symbol = cfg.get("symbol") or "SPX"
        repo_base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        resolved_idx, resolved_opt = resolve_relative_data_paths(
            cfg.get("index_file_path"),
            cfg.get("options_dir"),
            repo_root=repo_base,
        )
        if resolved_idx:
            cfg["index_file_path"] = resolved_idx
            if not os.path.exists(resolved_idx):
                try:
                    DataService().download_index_from_yahoo(symbol, start_date="2010-01-01")
                except Exception as sync_err:
                    logger.warning(f"Could not auto-sync index data for {symbol}: {sync_err}")
        if resolved_opt:
            cfg["options_dir"] = resolved_opt

        # 2. Sanitize legs
        raw_legs = cfg.get("legs", [])
        clean_legs = []
        for idx, leg in enumerate(raw_legs):
            if isinstance(leg, dict):
                l_copy = dict(leg)
                mode = l_copy.pop("mode", None)
                if idx == 0:
                    l_copy["target_delta"] = l_copy.get("target_delta") or 0.20
                    l_copy["strike_offset"] = None
                else:
                    if mode == "OFFSET" or (l_copy.get("strike_offset") is not None and mode != "DELTA"):
                        l_copy["target_delta"] = None
                        if l_copy.get("strike_offset") is None:
                            l_copy["strike_offset"] = -25.0 if l_copy.get("option_type") == "P" else 25.0
                    else:
                        l_copy["strike_offset"] = None
                        l_copy["target_delta"] = l_copy.get("target_delta") or 0.20
                if not l_copy.get("contracts") or l_copy.get("contracts") < 1:
                    l_copy["contracts"] = 1
                clean_legs.append(l_copy)
            else:
                clean_legs.append(leg)
        cfg["legs"] = clean_legs

        # 3. Filter valid keys
        return {k: v for k, v in cfg.items() if k in valid_keys}

    def run_autonomous_sweep(
        self,
        session_id: str,
        goal: str,
        base_config_dict: Dict[str, Any],
        max_iterations: int = 3,
        store: Optional[ExperimentStore] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
        include_baseline: bool = False,
        focus_areas: Optional[List[str]] = None,
        cancel_event: Optional[Any] = None,
    ) -> List[Dict[str, Any]]:
        """
        Executes a closed-loop research cycle:
        Baseline Run (optional) -> Hypothesize -> Synthesize/Validate -> Backtest & Stress Test -> Critique -> Persist -> Iterate
        """
        exp_store = store or ExperimentStore()
        kb_store = self._get_kb_store(exp_store)
        stress_tester = ShockStressTester()
        history_results = []

        def _is_cancelled() -> bool:
            return bool(cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)())

        valid_keys = set(BacktestConfig.model_fields.keys())
        current_parent_id = None
        last_metrics = None
        last_hypothesis = None
        baseline_metrics = None

        base_strat_slug, base_strat_label = classify_strategy(base_config_dict)
        session_kb_hypo_by_strategy: Dict[str, str] = {}

        # Leaderboard Context (Top historical benchmarks across Studio & Lab for this strategy)
        leaderboard_context_str = ""
        try:
            lb_text = self.get_leaderboard_context(strategy=base_strat_slug, exp_store=exp_store, limit=5)
            if lb_text and "No prior leaderboard runs" not in lb_text:
                leaderboard_context_str = lb_text
        except Exception as lb_err:
            logger.debug(f"Could not build leaderboard context for sweep: {lb_err}")

        # Phase 1: Retrieve relevant deep domain indexes (Neutral SUPPORTED, CONTRADICTED, OPEN)
        kb_retrieval = kb_store.get_relevant_context_for_sweep(
            strategy=base_strat_slug,
            focus_areas=focus_areas,
            max_detailed_files=0
        )
        kb_indexes_str = kb_retrieval.get("deep_indexes_markdown", "")

        # Agentic Scout Step (Weg B): Let the agent inspect the neutral index and request specific dossiers
        scout_decision = self.scout_knowledge(goal=goal, domain_indexes=kb_indexes_str)
        selected_entries = []
        if scout_decision and scout_decision.needed_entry_ids:
            selected_entries = kb_store.read_entry_bodies(scout_decision.needed_entry_ids[:3], strategy=base_strat_slug)

        kb_context_str = kb_indexes_str
        for entry in selected_entries:
            formatted_body = self._format_dossier_body_for_prompt(entry.get("body", ""), max_chars=2000)
            kb_context_str += (
                f"\n\n### Detailed File [{entry.get('id')}] {entry.get('title')} ({entry.get('bucket')}):\n"
                f"Scope: {entry.get('tested_scope')}\n"
                f"Open Questions: {entry.get('open_questions')}\n"
                f"Untested Blindspots: {entry.get('untested_blindspots')}\n"
                f"{formatted_body}"
            )
            # If there is an open exploration matching the strategy, allow seamless continuation
            ent_strat = entry.get("strategy", base_strat_slug)
            if ent_strat not in session_kb_hypo_by_strategy and entry.get("category") == "hypotheses" and entry.get("bucket") == "OPEN":
                if goal and any(w in str(entry.get("title", "")).lower() for w in goal.lower().split() if len(w) > 4):
                    session_kb_hypo_by_strategy[ent_strat] = entry.get("id")

        # 0. Optional Baseline Benchmark Execution
        if include_baseline and not _is_cancelled():
            strat_name = base_config_dict.get("strategy_name") or base_strat_label or "Ausgangs-Strategie"
            if progress_callback:
                progress_callback({
                    "iteration": 0,
                    "status": "BASELINE_RUN",
                    "hypothesis": f"Ausgangsbasis: {strat_name}"
                })

            try:
                clean_base_dict = self._prepare_clean_config(base_config_dict, valid_keys)
                base_cfg = BacktestConfig(**clean_base_dict)
                _, closed_trades, baseline_metrics = execute_backtest_with_metrics(base_cfg)
            except Exception as e:
                logger.exception(f"Baseline backtest run failed: {e}")
                baseline_metrics = {
                    "sharpe_ratio": 0.0,
                    "total_return_pct": 0.0,
                    "max_drawdown_pct": 0.0,
                    "cagr": 0.0,
                    "win_rate": 0.0,
                    "error": str(e)
                }
                closed_trades = []

            baseline_hypo_id = exp_store.save_hypothesis(
                session_id=session_id,
                hypothesis_text=f"Ausgangsbasis: {strat_name}",
                rationale="Unveränderte Ausgangs-Konfiguration als Performance-Benchmark für alle nachfolgenden Mutationen.",
                parent_id=None,
                generation=0
            )
            baseline_run_id = exp_store.save_run_result(
                hypothesis_id=baseline_hypo_id,
                config_dict=base_config_dict,
                policy_code=base_config_dict.get("policy_code"),
                metrics=baseline_metrics,
                closed_trades=closed_trades,
                shock_results=[],
                config_hash=compute_config_hash(base_config_dict)
            )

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
                "shock_results": [],
                "critique": None,
                "delta_vs_baseline": None
            }
            history_results.append(base_summary)
            current_parent_id = baseline_hypo_id
            last_metrics = baseline_metrics

            if progress_callback:
                progress_callback({
                    "iteration": 0,
                    "status": "BASELINE_COMPLETED",
                    "hypothesis": f"Ausgangsbasis: {strat_name}",
                    "sharpe": baseline_metrics.get("sharpe_ratio", 0.0),
                    "cagr": baseline_metrics.get("cagr", 0.0),
                    "max_drawdown_pct": baseline_metrics.get("max_drawdown_pct", 0.0)
                })

        parent_config_dict = copy.deepcopy(base_config_dict)
        parent_sharpe = (
            baseline_metrics.get("sharpe_ratio", -999.0)
            if (baseline_metrics and "error" not in baseline_metrics)
            else -999.0
        )

        for iteration in range(max_iterations):
            if _is_cancelled():
                logger.info(f"Sweep session {session_id} cancelled before iteration {iteration + 1}.")
                break

            step_info = {"iteration": iteration + 1, "status": "HYPOTHESIZING"}
            if progress_callback:
                progress_callback(step_info)

            # 1. Hypothesize (building cumulatively on parent_config_dict, Leaderboard benchmarks, KB context, & full session history)
            try:
                hypo = self.generate_hypothesis(
                    goal=goal,
                    parent_hypothesis={"text": last_hypothesis.hypothesis_text} if last_hypothesis else None,
                    previous_metrics=last_metrics,
                    base_config=parent_config_dict,
                    focus_areas=focus_areas,
                    knowledge_context=kb_context_str,
                    session_history=history_results,
                    leaderboard_context=leaderboard_context_str,
                )
            except Exception as api_err:
                logger.error(f"Hypothesis generation failed in iteration {iteration + 1}: {api_err}")
                if progress_callback:
                    progress_callback({
                        "iteration": iteration + 1,
                        "status": "API_ERROR",
                        "error": str(api_err),
                    })
                break
            if _is_cancelled():
                logger.info(f"Sweep session {session_id} cancelled after hypothesis generation in iteration {iteration + 1}.")
                break

            hypo_id = exp_store.save_hypothesis(
                session_id=session_id,
                hypothesis_text=hypo.hypothesis_text,
                rationale=hypo.economic_rationale,
                parent_id=current_parent_id,
                generation=iteration + 1
            )

            # 2. Synthesize & Pre-Flight Check (fast-paths without a 2nd LLM call when structured parameters are already in hypo.suggested_changes)
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "SYNTHESIZING", "hypothesis": hypo.hypothesis_text})
            try:
                synth_sig = inspect.signature(self.synthesize_strategy)
                if "fast_path" in synth_sig.parameters:
                    synthesis = self.synthesize_strategy(hypo, parent_config_dict, fast_path=True, focus_areas=focus_areas)
                else:
                    synthesis = self.synthesize_strategy(hypo, parent_config_dict)
            except Exception:
                synthesis = self.synthesize_strategy(hypo, parent_config_dict)

            if _is_cancelled():
                logger.info(f"Sweep session {session_id} cancelled before backtest in iteration {iteration + 1}.")
                break

            # Merge overrides cumulatively onto parent_config_dict
            active_cfg_dict = self._apply_config_overrides(
                parent_config_dict,
                synthesis.config_overrides,
                synthesis.policy_code,
            )

            # Run-level strategy classification (detects mid-sweep leg mutations!)
            run_strat_slug, run_strat_label = classify_strategy(active_cfg_dict)
            inferred_prim, inferred_sec = self.infer_domains_from_changes(synthesis.config_overrides, synthesis.policy_code)
            prim_domain = hypo.primary_domain if (hypo.primary_domain and hypo.primary_domain != "00_strategy_general") else inferred_prim
            sec_domains = sorted(list(set((hypo.secondary_domains or []) + inferred_sec)))

            # 3. Deterministic Backtest Execution (with 1x Config Repair Loop on validation error)
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "RUNNING_BACKTEST"})

            cfg = None
            try:
                clean_active_dict = self._prepare_clean_config(active_cfg_dict, valid_keys)
                try:
                    cfg = BacktestConfig(**clean_active_dict)
                except Exception as cfg_err:
                    logger.warning(f"BacktestConfig validation failed in iteration {iteration + 1}: {cfg_err}. Attempting 1x repair...")
                    repaired_overrides = self._repair_config_overrides(active_cfg_dict, str(cfg_err), hypo)
                    if repaired_overrides:
                        active_cfg_dict = self._apply_config_overrides(
                            active_cfg_dict,
                            repaired_overrides,
                            repaired_overrides.get("policy_code", synthesis.policy_code),
                        )
                        clean_active_dict = self._prepare_clean_config(active_cfg_dict, valid_keys)
                    cfg = BacktestConfig(**clean_active_dict)
                _, closed_trades, metrics = execute_backtest_with_metrics(cfg)
            except Exception as e:
                logger.exception(f"Backtest iteration {iteration + 1} failed: {e}")
                metrics = {
                    "sharpe_ratio": 0.0,
                    "total_return_pct": 0.0,
                    "max_drawdown_pct": 0.0,
                    "cagr": 0.0,
                    "win_rate": 0.0,
                    "error": str(e)
                }
                closed_trades = []

            # 4. Stress Test
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "STRESS_TESTING"})
            shock_results = []
            if cfg is not None:
                try:
                    shock_results = stress_tester.evaluate_strategy(cfg)
                except Exception as e:
                    logger.warning(f"Stress test failed: {e}")

            # 5. Persist to Experiment Store
            effective_policy_code = active_cfg_dict.get("policy_code")
            run_id = exp_store.save_run_result(
                hypothesis_id=hypo_id,
                config_dict=active_cfg_dict,
                policy_code=effective_policy_code,
                metrics=metrics,
                closed_trades=closed_trades,
                shock_results=shock_results,
                config_hash=compute_config_hash(active_cfg_dict)
            )

            # 6. Critique & Self-Reflect
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "CRITIQUING", "sharpe": metrics.get("sharpe_ratio", 0.0)})
            loss_trades = [t for t in closed_trades if extract_trade_pnl(t) < 0]
            iteration_api_error: Optional[str] = None
            try:
                critique = self.critique_results(
                    hypothesis=hypo.hypothesis_text,
                    metrics=metrics,
                    shock_results=shock_results,
                    loss_trades=loss_trades
                )
            except Exception as api_err:
                iteration_api_error = str(api_err)
                logger.error(f"Critique failed in iteration {iteration + 1}: {api_err}")
                if progress_callback:
                    progress_callback({
                        "iteration": iteration + 1,
                        "status": "API_ERROR",
                        "error": iteration_api_error,
                    })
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
                    "win_rate": round(metrics.get("win_rate", 0.0) - baseline_metrics.get("win_rate", 0.0), 3)
                }

            # Phase 3: Update overarching Knowledge Base Hypothesis Dossier (Hxxx)
            verdict_str = critique.verdict if "error" not in metrics else "FAILED"
            is_supported = (
                critique.supports_hypothesis
                if critique.supports_hypothesis is not None
                else (verdict_str == "PROMISING" or (delta_vs_baseline and delta_vs_baseline["sharpe"] > 0 and "error" not in metrics))
            )

            # Resolve target KB hypothesis ID for this specific run's strategy archetype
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
                failure_note = critique.failure_reason or (critique.weaknesses[0] if critique.weaknesses else critique.loss_clusters_analysis)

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
                    key_finding=f"Sharpe {metrics.get('sharpe_ratio', 0.0):.2f}, CAGR {metrics.get('cagr', 0.0):.1f}%, MaxDD {metrics.get('max_drawdown_pct', 0.0):.1f}%. {critique.loss_clusters_analysis}",
                    failure_reason=failure_note,
                    untested_blindspots=blindspots,
                    open_questions=open_q,
                    body=body_payload,
                    append_body=is_appending,
                )
                active_kb_id = kb_entry["id"]
                session_kb_hypo_by_strategy[run_strat_slug] = active_kb_id
                exp_store.link_kb_hypothesis(hypo_id, active_kb_id)

                # If legs mutated to a different strategy archetype, cross-link the base strategy's dossier as well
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

            result_summary = {
                "iteration": iteration + 1,
                "hypothesis_id": hypo_id,
                "kb_hypothesis_id": active_kb_id,
                "run_id": run_id,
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
                "total_trades": metrics.get("total_trades", len(closed_trades)),
                "verdict": verdict_str,
                "error": metrics.get("error"),
                "api_error": iteration_api_error,
                "policy_synthesized": synthesis.policy_code is not None,
                "config": active_cfg_dict,
                "policy_code": effective_policy_code,
                "mutations": synthesis.config_overrides,
                "shock_results": shock_results,
                "critique": critique.model_dump(),
                "delta_vs_baseline": delta_vs_baseline,
                "is_baseline": False
            }
            history_results.append(result_summary)

            # Update loop pointers cumulatively if this run succeeded and did not degrade parent Sharpe
            run_sharpe = metrics.get("sharpe_ratio", 0.0)
            if "error" not in metrics and (run_sharpe >= parent_sharpe or verdict_str == "PROMISING"):
                parent_config_dict = copy.deepcopy(active_cfg_dict)
                parent_sharpe = max(parent_sharpe, run_sharpe)
                current_parent_id = hypo_id
                last_metrics = metrics
                last_hypothesis = hypo
            elif current_parent_id is None:
                current_parent_id = hypo_id
                last_metrics = metrics
                last_hypothesis = hypo

        # Phase 4: Session Review, Heuristic Cross-Check & Handover
        session_review: Optional[SessionReview] = None
        if history_results and not _is_cancelled():
            valid_runs = [r for r in history_results if r.get("run_id") and not r.get("error")]
            if not valid_runs:
                valid_runs = [r for r in history_results if r.get("run_id")]

            candidate_best = max(valid_runs, key=lambda x: x.get("sharpe_ratio", -999.0)) if valid_runs else None
            candidate_best_id = candidate_best.get("run_id") if candidate_best else None

            if progress_callback:
                progress_callback({
                    "status": "REVIEWING",
                    "candidate_best_run_id": candidate_best_id,
                    "total_runs": len(history_results)
                })

            try:
                session_review = self.review_and_finalize_session(
                    goal=goal,
                    base_config=base_config_dict,
                    baseline_metrics=baseline_metrics,
                    history_results=history_results,
                    candidate_best_run=candidate_best,
                    iterations_executed=len(history_results) - (1 if include_baseline else 0),
                    max_iterations=max_iterations,
                )
            except Exception as rev_err:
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
                    next_recommended_hypotheses=[]
                )

            # Determine final best run (respecting agent veto if set)
            final_best_run_id = session_review.verified_best_run_id or candidate_best_id
            if final_best_run_id and exp_store:
                try:
                    exp_store.mark_best_run(session_id, final_best_run_id)
                    for r in history_results:
                        r["is_best_in_session"] = (r.get("run_id") == final_best_run_id)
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
                        heuristic_overridden=session_review.heuristic_overridden
                    )
                except Exception as e:
                    logger.warning(f"Could not save session review in ExperimentStore: {e}")

            # Append Handover & Review section to strategy Knowledge Base Dossiers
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

            # Persist LLM-validated insights from Phase 4 SessionReview into KB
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

            # If the session produced a clear finding or guardrail in any KB dossier, distill/update its Insight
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
                                )
                            )
                except Exception as ins_err:
                    logger.warning(f"Could not distill insight for {strat_kb_id}: {ins_err}")

        final_status = "CANCELLED" if _is_cancelled() else "COMPLETED"
        exp_store.update_session_status(session_id, final_status)
        if progress_callback:
            progress_callback({
                "status": "CANCELLED" if _is_cancelled() else "FINISHED",
                "total_runs": len(history_results),
                "review": session_review.model_dump() if session_review else None
            })

        return history_results
