import os
import json
import inspect
import logging
from typing import Optional, List, Dict, Any, Callable, Tuple

from backtester.agent.models import (
    HypothesisProposal,
    StrategySynthesis,
    StrategyCritique,
    KnowledgeScoutDecision,
    SessionReview,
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
    SESSION_REVIEW_PROMPT,
)
from backtester.agent.config_mutator import (
    apply_config_overrides,
    extract_chat_parameter_updates,
    infer_domains_from_changes,
    prepare_clean_config,
)
from backtester.agent.context_builder import (
    build_leaderboard_context,
    format_dossier_body_for_prompt,
    format_existing_insights_for_review,
    summarize_config_for_history,
)
from backtester.agent.gemini_client import (
    call_gemini_with_retries,
    is_transient_api_error,
    offline_fallback_response,
    parse_json_object,
)
from backtester.agent.sweep_runner import (
    run_autonomous_sweep as run_sweep_loop,
    run_baseline_benchmark,
)
from backtester.policies.sandbox import PreFlightValidator
from backtester.experiment_store import ExperimentStore
from backtester.knowledge_store import KnowledgeStore
from backtester.regime_service import analyze_run_custom_regime
from backtester.strategy_classifier import classify_strategy, extract_constituent_strategy_slugs
from backtester.api import execute_backtest_with_metrics
from backtester.portfolio import extract_trade_pnl
from backtester.stress_tester import ShockStressTester

logger = logging.getLogger(__name__)


def _compact_json(obj: Any) -> str:
    """Serializes prompt context to compact single-line JSON to minimize input tokens."""
    return json.dumps(obj, separators=(",", ":"), default=str)


class StrategyAgentOrchestrator:
    """
    Lightweight, native Python Orchestrator using Google Gemini API (`GEMINI_API_KEY`).
    Coordinates conversational strategy discussion, rule synthesis, and the closed-loop autonomous research cycle
    by delegating config mutation, context building, Gemini transport, and KB curation to focused modules.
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
        self.api_key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY")
        self.model = os.environ.get("GEMINI_MODEL", model)
        self.client = None
        self.kb_store = kb_store
        self.exp_store = exp_store
        self.allow_offline_mock = allow_offline_mock
        self.retry_delays = retry_delays
        self.last_api_error: Optional[str] = None
        self.last_parse_error: Optional[str] = None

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
        return build_leaderboard_context(self._get_exp_store(exp_store), strategy=strategy, limit=limit)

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
        policy_code: Optional[str] = None,
    ) -> Tuple[str, List[str]]:
        return infer_domains_from_changes(suggested_changes, policy_code=policy_code)

    def is_live(self) -> bool:
        return self.client is not None

    @staticmethod
    def _parse_json_object(raw_text: str) -> Dict[str, Any]:
        return parse_json_object(raw_text)

    @staticmethod
    def _apply_config_overrides(
        base_cfg_dict: Dict[str, Any],
        overrides: Optional[Dict[str, Any]],
        policy_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        return apply_config_overrides(base_cfg_dict, overrides, policy_code=policy_code)

    @staticmethod
    def _is_transient_api_error(exc: Exception) -> bool:
        return is_transient_api_error(exc)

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
        tools: Optional[List[Any]] = None,
    ) -> str:
        """Invokes Gemini model with retry/backoff, or uses offline mock only when explicitly enabled."""
        if not self.is_live():
            if self.allow_offline_mock:
                return self._offline_fallback_response(prompt)
            self.last_api_error = self.last_api_error or "GEMINI_API_KEY is not configured."
            raise RuntimeError(self.last_api_error)

        try:
            text = call_gemini_with_retries(
                client=self.client,
                model=self.model,
                prompt=prompt,
                system_instruction=system_instruction,
                response_schema=response_schema,
                retry_delays=self.retry_delays,
                tools=tools,
            )
            self.last_api_error = None
            return text
        except Exception as e:
            self.last_api_error = str(e)
            raise

    def _invoke_gemini(
        self,
        prompt: str,
        response_schema: Any = None,
        system_instruction: str = SYSTEM_ORCHESTRATOR_PROMPT,
        tools: Optional[List[Any]] = None,
    ) -> str:
        """
        Calls `self._call_gemini`, passing `response_schema`, `system_instruction`, and `tools` when supported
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
            if tools is not None and (has_varkw or "tools" in params):
                kwargs["tools"] = tools
        except Exception:
            kwargs = {}
        if kwargs:
            return self._call_gemini(prompt, **kwargs)
        return self._call_gemini(prompt)

    def _build_chat_tools(self, exp_store: Optional[ExperimentStore] = None) -> List[Callable[..., Any]]:
        """Builds read-only Knowledge Base & Leaderboard lookup tools for live chat function calling."""
        kb = self._get_kb_store(exp_store)
        es = self._get_exp_store(exp_store)

        def search_knowledge_base(query: str = "", domain: str = "", strategy: str = "") -> List[Dict[str, Any]]:
            """Search the 8-domain options Knowledge Base for prior hypotheses and insights."""
            entries = kb.search_entries(
                strategy=strategy or None,
                domain=domain or None,
                query=query or None,
                include_global=True,
            )
            return [
                {
                    "id": e.get("id"),
                    "title": e.get("title"),
                    "strategy": e.get("strategy"),
                    "primary_domain": e.get("primary_domain"),
                    "bucket": e.get("bucket"),
                    "key_finding": e.get("key_finding"),
                }
                for e in entries[:8]
            ]

        def read_knowledge_dossier(entry_id: str, strategy: str = "") -> Dict[str, Any]:
            """Read full details and empirical observations for a Knowledge Base entry ID (e.g. H001 or I002)."""
            entry = kb.read_entry(entry_id=entry_id, strategy=strategy or None)
            if not entry:
                return {"error": f"Entry '{entry_id}' not found."}
            return {
                "id": entry.get("id"),
                "title": entry.get("title"),
                "bucket": entry.get("bucket"),
                "tested_scope": entry.get("tested_scope"),
                "failure_reason": entry.get("failure_reason"),
                "open_questions": entry.get("open_questions"),
                "body": format_dossier_body_for_prompt(entry.get("body", ""), max_chars=2000),
            }

        def query_leaderboard_benchmarks(strategy: str = "", limit: int = 5) -> str:
            """Query top historical backtest runs from Studio & Lab for a strategy (or all strategies)."""
            return build_leaderboard_context(es, strategy=strategy or None, limit=max(1, min(int(limit), 10)))

        def analyze_run_regime(run_id: int, condition: str = "vix < 15", mode: str = "hold") -> Dict[str, Any]:
            """
            Evaluates any market regime condition (e.g. 'vix < 15', 'close < sma(200)', 'vix > 20 and close < sma(50)')
            for a specific Leaderboard Run #ID.
            mode='hold' evaluates mark-to-market equity performance on all days matching the condition;
            mode='entry' evaluates stored trades whose entry_date matches the condition.
            """
            return analyze_run_custom_regime(es, run_id=int(run_id), condition=condition, mode=mode)

        return [search_knowledge_base, read_knowledge_dossier, query_leaderboard_benchmarks, analyze_run_regime]

    def _offline_fallback_response(self, prompt: str) -> str:
        return offline_fallback_response(prompt)

    def discuss_strategy(
        self,
        user_message: str,
        current_config: Dict[str, Any],
        chat_history: Optional[List[Dict[str, str]]] = None,
        exp_store: Optional[ExperimentStore] = None,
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

        leaderboard_section = ""
        try:
            lb_text = self.get_leaderboard_context(strategy=strat_slug, exp_store=exp_store, limit=5)
            if lb_text and "No prior leaderboard runs" not in lb_text:
                leaderboard_section = f"\nPrior Leaderboard Benchmarks ({strat_slug} & Studio/Lab Top Runs):\n{lb_text}\n"
        except Exception as lb_err:
            logger.debug(f"Could not attach Leaderboard context to discuss_strategy: {lb_err}")

        chat_tools = self._build_chat_tools(exp_store) if self.is_live() else None
        kb_section = ""
        if chat_tools:
            kb_section = (
                "\nOn-Demand Research Tools: You can call `search_knowledge_base`, `read_knowledge_dossier`, "
                "`query_leaderboard_benchmarks`, and `analyze_run_regime` whenever you need historical findings, dead-ends, cross-strategy runs, or custom VIX/SMA200 regime breakdowns.\n"
            )
        else:
            try:
                kb = self._get_kb_store(exp_store)
                kb_ctx = kb.get_relevant_context_for_sweep(
                    strategy=strat_slug,
                    max_detailed_files=2,
                    constituent_strategies=extract_constituent_strategy_slugs(current_config),
                )
                deep_idx = kb_ctx.get("deep_indexes_markdown", "")
                if deep_idx and "No prior knowledge entries" not in deep_idx:
                    kb_section = f"\nPrior Research Knowledge Base ({strat_slug} & _global — Dead-Ends & Guardrails First):\n{deep_idx[:2500]}\n"
            except Exception as kb_err:
                logger.debug(f"Could not attach KB context to discuss_strategy: {kb_err}")

        prompt = f"""
Current Strategy Configuration:
{_compact_json(current_config)}
{leaderboard_section}
{kb_section}
Recent Conversation:
{history_str}

User Instruction / Question:
{user_message}

Task:
1. Provide a sharp, quantitative answer addressing the user's trading logic (referencing Leaderboard benchmarks and Knowledge Base findings/guardrails if applicable).
2. If you suggest parameter changes, output ONLY the changed fields in a ```json:parameters
{{
  "field_name": new_value
}}
```
block (preferring declarative parameters and `custom_entry_rules`/`custom_exit_rules`).
3. Only if declarative config/rules cannot express the logic, provide a Composable Policy class in a ```python ``` block.
Return your response in clear markdown format.
"""
        try:
            response_text = self._invoke_gemini(
                prompt,
                response_schema=None,
                system_instruction=SYSTEM_ORCHESTRATOR_PROMPT,
                tools=chat_tools,
            )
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

        policy_code = None
        if "```python" in response_text:
            parts = response_text.split("```python")
            if len(parts) > 1:
                code_segment = parts[1].split("```")[0].strip()
                is_valid, msg, _ = PreFlightValidator.validate(code_segment)
                if is_valid:
                    policy_code = code_segment
                else:
                    logger.warning(f"Extracted policy code failed pre-flight: {msg}")
                    repaired_code = self._repair_policy_code(
                        code_segment,
                        msg,
                        HypothesisProposal(
                            hypothesis_text=user_message[:200],
                            economic_rationale="Conversational policy synthesis request.",
                        ),
                        current_config,
                    )
                    if repaired_code:
                        policy_code = repaired_code
                    else:
                        response_text += (
                            f"\n\n> ⚠️ **Hinweis:** Der vorgeschlagene Python-Policy-Code hat die "
                            f"Sandbox-Validierung nicht bestanden ({msg}) und wurde nicht übernommen."
                        )

        suggested_config, changed_fields = extract_chat_parameter_updates(response_text)

        return {
            "reply": response_text,
            "policy_code": policy_code,
            "suggested_config": suggested_config,
            "changed_fields": changed_fields,
        }

    def discuss_lab_session(
        self,
        session_id: str,
        user_message: str,
        session_snapshot: Dict[str, Any],
        exp_store: Optional[ExperimentStore] = None,
    ) -> Dict[str, Any]:
        """
        Conversational entry point for discussing an autonomous Lab session's results,
        gauntlet stress tests, critiques, and next research directions.
        """
        es = self._get_exp_store(exp_store)
        goal_prompt = session_snapshot.get("goal_prompt") or "Autonome Strategie-Forschung"
        results = session_snapshot.get("results") or []
        chat_history = session_snapshot.get("chat_messages") or []

        strat_slug = "custom"
        for r in results:
            if r.get("strategy_type") and r.get("strategy_type") != "custom":
                strat_slug = r["strategy_type"]
                break
            if isinstance(r.get("config"), dict) and r["config"]:
                strat_slug, _ = classify_strategy(r["config"])
                if strat_slug != "custom":
                    break

        compact_runs = []
        session_review_obj = None
        for r in results:
            if r.get("session_review") and not session_review_obj:
                session_review_obj = r["session_review"]
            compact_runs.append({
                "generation": r.get("iteration"),
                "is_baseline": bool(r.get("is_baseline")),
                "is_best_in_session": bool(r.get("is_best_in_session")),
                "run_id": r.get("run_id"),
                "parent_run_id": r.get("parent_run_id"),
                "kb_hypothesis_id": r.get("kb_hypothesis_id"),
                "hypothesis": r.get("hypothesis"),
                "rationale": r.get("rationale"),
                "sharpe_ratio": r.get("sharpe_ratio"),
                "sortino_ratio": r.get("sortino_ratio"),
                "cagr": r.get("cagr"),
                "max_drawdown_pct": r.get("max_drawdown_pct"),
                "win_rate": r.get("win_rate"),
                "total_trades": r.get("total_trades"),
                "verdict": r.get("verdict"),
                "config_summary": summarize_config_for_history(r.get("config")),
                "mutations": r.get("mutations"),
                "shock_results": r.get("shock_results") or [],
                "critique": r.get("critique"),
            })

        history_str = ""
        for msg in chat_history[-8:]:
            role = msg.get("role", "user")
            text = msg.get("content") or msg.get("text") or ""
            history_str += f"{role.upper()}: {text}\n"

        leaderboard_section = ""
        try:
            lb_text = self.get_leaderboard_context(strategy=strat_slug, exp_store=es, limit=5)
            if lb_text and "No prior leaderboard runs" not in lb_text:
                leaderboard_section = f"\nPrior Leaderboard Benchmarks ({strat_slug}):\n{lb_text}\n"
        except Exception as lb_err:
            logger.debug(f"Could not attach Leaderboard context to discuss_lab_session: {lb_err}")

        chat_tools = self._build_chat_tools(es) if self.is_live() else None
        kb_section = ""
        if chat_tools:
            kb_section = (
                "\nOn-Demand Research Tools: You can call `search_knowledge_base`, `read_knowledge_dossier`, "
                "`query_leaderboard_benchmarks`, and `analyze_run_regime` whenever you need historical findings, dead-ends, cross-strategy runs, or custom VIX/SMA200 regime breakdowns.\n"
            )
        else:
            try:
                kb = self._get_kb_store(es)
                kb_ctx = kb.get_relevant_context_for_sweep(strategy=strat_slug, max_detailed_files=3)
                deep_idx = kb_ctx.get("deep_indexes_markdown", "")
                if deep_idx and "No prior knowledge entries" not in deep_idx:
                    kb_section = f"\nPrior Research Knowledge Base ({strat_slug} & _global):\n{deep_idx[:3500]}\n"
            except Exception as kb_err:
                logger.debug(f"Could not attach KB context to discuss_lab_session: {kb_err}")

        review_section = ""
        if session_review_obj:
            review_section = f"\nSession Review Summary:\n{_compact_json(session_review_obj)}\n"

        prompt = f"""
Lab Research Session ID: {session_id}
Strategy Archetype: {strat_slug}
Original Research Goal: {goal_prompt}

Executed Generations / Runs in this Lab Session:
{_compact_json(compact_runs)}
{review_section}
{leaderboard_section}
{kb_section}
Recent Lab Conversation:
{history_str}

User Question / Instruction about this Lab Run:
{user_message}

Task:
1. Answer the user's question in German with sharp quantitative precision, directly referencing the executed generations (Gen 0, Gen 1, ...), their KPIs (Sharpe, CAGR, MaxDD, Trades), Gauntlet stress test performance, and relevant Knowledge Base entries (`[Hxxx]` / `[Ixxx]`).
2. If a concrete next research step or follow-up direction makes sense for continuing this Lab session (`Weiter forschen`), append a concise 1-sentence research directive at the very end inside a fenced block:
```text:follow_up
<konkrete Anweisung für die nächsten Forschungs-Iterationen>
```
Return your response in clear markdown format.
"""
        if not self.is_live():
            best_run = max(compact_runs, key=lambda x: float(x.get("sharpe_ratio") or -999.0)) if compact_runs else None
            best_gen = best_run.get("generation") if best_run else 0
            best_sharpe = float(best_run.get("sharpe_ratio") or 0.0) if best_run else 0.0
            suggested_follow_up = f"Fokussiere auf Exit-Regeln und Drawdown-Reduktion aufbauend auf Gen {best_gen}."
            reply_text = (
                f"**Analyse zu Session `{session_id}` ({len(compact_runs)} Läufe):**\n\n"
                f"- **Bester Lauf bisher:** Gen {best_gen} (Sharpe {best_sharpe:.2f})\n"
                f"- **Deine Frage:** *{user_message}*\n\n"
                f"Empfehlung für die nächsten Iterationen: {suggested_follow_up}"
            )
            return {
                "reply": reply_text,
                "suggested_follow_up": suggested_follow_up,
            }

        try:
            response_text = self._invoke_gemini(
                prompt,
                response_schema=None,
                system_instruction=SYSTEM_ORCHESTRATOR_PROMPT,
                tools=chat_tools,
            )
        except Exception as api_err:
            err_msg = str(api_err)
            logger.error(f"discuss_lab_session failed: {err_msg}")
            return {
                "reply": f"⚠️ KI-Anfrage fehlgeschlagen: {err_msg}",
                "suggested_follow_up": None,
                "api_error": err_msg,
            }

        suggested_follow_up: Optional[str] = None
        clean_reply = response_text
        if "```text:follow_up" in response_text:
            parts = response_text.split("```text:follow_up")
            clean_reply = parts[0].rstrip()
            if len(parts) > 1:
                follow_up_block = parts[1].split("```")[0].strip()
                if follow_up_block:
                    suggested_follow_up = follow_up_block

        return {
            "reply": clean_reply,
            "suggested_follow_up": suggested_follow_up,
        }

    def discuss_leaderboard(
        self,
        user_message: str,
        active_filters: Optional[Dict[str, Any]] = None,
        visible_runs: Optional[List[Dict[str, Any]]] = None,
        selected_runs: Optional[List[Dict[str, Any]]] = None,
        chat_history: Optional[List[Dict[str, str]]] = None,
        exp_store: Optional[ExperimentStore] = None,
    ) -> Dict[str, Any]:
        """
        Conversational entry point for the Leaderboard Chat.
        - When `selected_runs` (checkbox-marked runs) are provided, focuses on comparing those exact runs.
        - Otherwise, reasons over the currently filtered `visible_runs` and `active_filters`.
        Supports live function-calling tools including `analyze_run_regime` for custom VIX/SMA200/rule queries.
        """
        es = self._get_exp_store(exp_store)
        filters = active_filters or {}
        selected = selected_runs or []
        visible = visible_runs or []

        def _compact_run(r: Dict[str, Any], include_full_cfg: bool = False) -> Dict[str, Any]:
            cfg = r.get("config") or {}
            entry: Dict[str, Any] = {
                "run_id": r.get("run_id") or r.get("id"),
                "source": r.get("source") or ("STUDIO" if r.get("session_id") == "studio_manual" else "LAB"),
                "generation": r.get("generation"),
                "strategy_type": r.get("strategy_type"),
                "hypothesis_text": r.get("hypothesis_text"),
                "start_date": r.get("start_date") or cfg.get("start_date"),
                "end_date": r.get("end_date") or cfg.get("end_date"),
                "sharpe_ratio": r.get("sharpe_ratio"),
                "sortino_ratio": r.get("sortino_ratio"),
                "cagr": r.get("cagr"),
                "max_drawdown_pct": r.get("max_drawdown_pct"),
                "win_rate": r.get("win_rate"),
                "total_trades": r.get("total_trades"),
                "kb_hypothesis_id": r.get("kb_hypothesis_id"),
                "shock_results": r.get("shock_results") or [],
                "regime_summary": r.get("regime_summary"),
                "config_summary": summarize_config_for_history(cfg) if cfg else {},
            }
            if include_full_cfg and cfg:
                entry["entry_filters"] = cfg.get("entry_filters")
                entry["exit_rules"] = cfg.get("exit_rules")
            return entry

        is_comparison_mode = len(selected) >= 2
        if is_comparison_mode:
            focus_runs = [_compact_run(r, include_full_cfg=True) for r in selected]
            focus_desc = (
                f"CHECKBOX COMPARISON MODE ({len(focus_runs)} runs selected by user): "
                f"Focus your answer specifically on these {len(focus_runs)} selected runs. "
                "Do NOT drift to unrelated runs unless the user explicitly asks for external benchmarks."
            )
        else:
            focus_runs = [_compact_run(r, include_full_cfg=False) for r in visible[:20]]
            focus_desc = (
                f"FILTERED LEADERBOARD MODE ({len(visible)} visible runs matching current filters): "
                "Answer based on the filtered runs shown below."
            )

        history_str = ""
        for msg in (chat_history or [])[-8:]:
            role = msg.get("role", "user")
            text = msg.get("content") or msg.get("text") or ""
            history_str += f"{role.upper()}: {text}\n"

        chat_tools = self._build_chat_tools(es) if self.is_live() else None
        tools_note = (
            "\nAvailable Tools: `analyze_run_regime(run_id, condition, mode)` (for any custom regime like "
            "`vix < 15`, `close < sma(200)`, `vix > 20 and close < sma(50)`, in `hold` or `entry` mode), "
            "`search_knowledge_base`, `read_knowledge_dossier`, `query_leaderboard_benchmarks`.\n"
            if chat_tools
            else ""
        )

        prompt = f"""
Active Leaderboard Filters:
{_compact_json(filters)}

Context Mode:
{focus_desc}

Runs in Scope:
{_compact_json(focus_runs)}
{tools_note}
Recent Leaderboard Conversation:
{history_str}

User Question:
{user_message}

Task:
1. Answer in German with sharp quantitative precision. Reference exact `Run #ID`, `Sharpe`, `Sortino`, `CAGR`, `MaxDD`, `WinRate`, `shock_results`, `regime_summary`, and parameter differences.
2. In Comparison Mode, explicitly highlight structural trade-offs (e.g., higher CAGR/Sharpe vs. worse Volmageddon/COVID shock DD, lower Win Rate / whipsaw stops, or regime transition risk).
3. If the user asks about a specific market regime not already shown in `regime_summary` (e.g. `close < sma(200)`, `vix < 12`, or entry-level vs hold-level), call `analyze_run_regime` for the relevant `run_id`s before answering.
Return your response in clear markdown format.
"""
        if not self.is_live():
            if is_comparison_mode:
                run_labels = ", ".join(f"Run #{r.get('run_id')}" for r in focus_runs)
                lines = [f"**Offline-Vergleich ({run_labels}):**\n"]
                for r in focus_runs:
                    sr = r.get("sharpe_ratio")
                    so = r.get("sortino_ratio")
                    dd = r.get("max_drawdown_pct")
                    lines.append(
                        f"- **Run #{r.get('run_id')}**: Sharpe `{sr:.2f}` | Sortino `{so:.2f}` | MaxDD `{dd:.1f}%`"
                        if isinstance(sr, (int, float)) and isinstance(so, (int, float)) and isinstance(dd, (int, float))
                        else f"- **Run #{r.get('run_id')}**"
                    )
                return {"reply": "\n".join(lines)}
            return {
                "reply": (
                    f"**Leaderboard-Übersicht ({len(focus_runs)} gefilterte Runs):**\n\n"
                    f"Aktive Filter: `{json.dumps(filters, ensure_ascii=False)}`. "
                    "Setze `GEMINI_API_KEY` für interaktive KI-Analysen und Custom-Regime-Abfragen."
                )
            }

        try:
            response_text = self._invoke_gemini(
                prompt,
                response_schema=None,
                system_instruction=SYSTEM_ORCHESTRATOR_PROMPT,
                tools=chat_tools,
            )
            return {"reply": response_text}
        except Exception as api_err:
            err_msg = str(api_err)
            logger.error(f"discuss_leaderboard failed: {err_msg}")
            return {"reply": f"⚠️ KI-Anfrage fehlgeschlagen: {err_msg}", "api_error": err_msg}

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
        prior Leaderboard benchmarks, Knowledge Base entries, and session run history.
        """
        prompt = HYPOTHESIS_GENERATION_PROMPT.format(
            goal=goal,
            base_config=_compact_json(base_config or {}),
            focus_areas=_compact_json(focus_areas or ["all"]),
            parent_hypothesis=_compact_json(parent_hypothesis or {}),
            previous_metrics=_compact_json(previous_metrics or {}),
        )
        if leaderboard_context:
            prompt += f"\n\nHistorical Benchmark Runs on Leaderboard (Top prior performers from Studio & Lab — learn from their setups and seek to beat them):\n{leaderboard_context}\n"
        if knowledge_context:
            prompt += f"\n\nPrior Knowledge Base Context (Dead-Ends & Open Explorations First - DO NOT repeat Dead Ends; build upon Open Questions):\n{knowledge_context}\n"
        if session_history:
            compact_hist = [
                {
                    "iteration": r.get("iteration"),
                    "run_id": r.get("run_id"),
                    "parent_run_id": r.get("parent_run_id"),
                    "hypothesis": r.get("hypothesis"),
                    "mutations": r.get("mutations"),
                    "config_summary": summarize_config_for_history(r.get("config")),
                    "sharpe_ratio": r.get("sharpe_ratio"),
                    "cagr": r.get("cagr"),
                    "max_drawdown_pct": r.get("max_drawdown_pct"),
                    "verdict": r.get("verdict"),
                }
                for r in session_history
            ]
            prompt += f"\nAll Runs in Current Session So Far:\n{_compact_json(compact_hist)}\n"

        self.last_parse_error = None
        raw_resp = self._invoke_gemini(
            prompt,
            response_schema=HypothesisProposal,
            system_instruction=SYSTEM_HYPOTHESIS_PROMPT,
        )
        try:
            data = self._parse_json_object(raw_resp)
            return HypothesisProposal(**data)
        except Exception as parse_err:
            self.last_parse_error = f"hypothesis: {parse_err}"
            logger.warning(f"Failed to parse HypothesisProposal, using fallback: {parse_err}")
            return HypothesisProposal(
                hypothesis_text=f"Adapt strategy for objective: {goal}",
                economic_rationale="Empirical optimization of risk-reward ratio across volatility regimes.",
                suggested_changes={"risk_pct": 0.015, "profit_target_pct": 0.50},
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
Base Config: {_compact_json(base_config)}

Fix ONLY the policy code so it passes PreFlightValidator (allowed modules: math, datetime, typing, polars, dataclasses, backtester.policies.base; must implement evaluate, calculate_contracts, or allow_entry; must handle empty option chains). Return a StrategySynthesis JSON with the fixed `policy_code`."""
        self.last_parse_error = None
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
{_compact_json(failed_cfg)}

Hypothesis: {hypothesis.hypothesis_text}
Suggested Changes: {_compact_json(hypothesis.suggested_changes)}

Return a StrategySynthesis JSON whose `config_overrides` fixes the validation error (e.g., valid RollRule fields or LegConfig target_delta/strike_offset mutual exclusion)."""
        self.last_parse_error = None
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
        When `fast_path=True`, skips the second LLM call whenever `hypothesis.suggested_changes`
        already defines the mutation and no custom Python policy synthesis is required.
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
{_compact_json(base_config)}

Hypothesis to Implement:
Text: {hypothesis.hypothesis_text}
Rationale: {hypothesis.economic_rationale}
Suggested Changes: {_compact_json(hypothesis.suggested_changes)}

Task:
Translate the hypothesis into deterministic `config_overrides` and, only if declarative parameters/rules are insufficient, a valid Python `policy_code` class implementing `evaluate`, `calculate_contracts`, or `allow_entry`.
"""
        self.last_parse_error = None
        raw_resp = self._invoke_gemini(
            prompt,
            response_schema=StrategySynthesis,
            system_instruction=SYSTEM_ORCHESTRATOR_PROMPT,
        )
        try:
            data = self._parse_json_object(raw_resp)
            synthesis = StrategySynthesis(**data)

            merged_overrides = dict(hypothesis.suggested_changes or {})
            if synthesis.config_overrides:
                for k, v in synthesis.config_overrides.items():
                    if k in ("entry_filters", "exit_rules") and isinstance(v, dict) and isinstance(merged_overrides.get(k), dict):
                        merged_overrides[k] = {**merged_overrides[k], **v}
                    else:
                        merged_overrides[k] = v
            synthesis.config_overrides = merged_overrides

            if synthesis.policy_code:
                is_valid, msg, _ = PreFlightValidator.validate(synthesis.policy_code)
                if not is_valid:
                    logger.warning(f"Generated policy failed pre-flight validation: {msg}. Attempting 1x repair...")
                    repaired = self._repair_policy_code(synthesis.policy_code, msg, hypothesis, base_config)
                    synthesis.policy_code = repaired
                    if not repaired:
                        logger.warning("Discarding policy_code after failed repair.")
            return synthesis
        except Exception as parse_err:
            self.last_parse_error = f"synthesis: {parse_err}"
            logger.warning(f"Failed to parse StrategySynthesis, using fallback: {parse_err}")
            return StrategySynthesis(
                explanation="Applied suggested parameter updates.",
                config_overrides=dict(hypothesis.suggested_changes or {}),
                policy_code=None,
            )

    def critique_results(
        self,
        hypothesis: str,
        metrics: Dict[str, Any],
        shock_results: List[Dict[str, Any]],
        loss_trades: List[Any],
        goal: Optional[str] = None,
        strategy_config: Optional[Dict[str, Any]] = None,
        baseline_metrics: Optional[Dict[str, Any]] = None,
        session_history: Optional[List[Dict[str, Any]]] = None,
        leaderboard_context: Optional[str] = None,
    ) -> StrategyCritique:
        """
        Analyzes performance metrics, tail events, and loss clusters in context of the
        research mandate, active regime filters, and prior Lab runs.
        """
        loss_summary = []
        for t in loss_trades[:5]:
            pnl = extract_trade_pnl(t)
            reason = getattr(t, "exit_reason", "")
            entry = str(getattr(t, "entry_date", ""))
            exit_d = str(getattr(t, "exit_date", ""))
            strat_tag = getattr(t, "strategy_name", "")
            prefix = f"[{strat_tag}] " if strat_tag and strat_tag != "Main" else ""
            loss_summary.append(f"{prefix}Trade {entry}->{exit_d}: PnL=${pnl:,.2f}, Exit={reason}")

        cfg_summary = summarize_config_for_history(strategy_config) if strategy_config else {}
        if isinstance(strategy_config, dict):
            ef = strategy_config.get("entry_filters") if isinstance(strategy_config.get("entry_filters"), dict) else {}
            er = strategy_config.get("exit_rules") if isinstance(strategy_config.get("exit_rules"), dict) else {}
            custom_entry = strategy_config.get("custom_entry_rules") or ef.get("custom_entry_rules")
            custom_exit = strategy_config.get("custom_exit_rules") or er.get("custom_exit_rules")
            if custom_entry:
                cfg_summary["custom_entry_rules"] = custom_entry
            if custom_exit:
                cfg_summary["custom_exit_rules"] = custom_exit
            if strategy_config.get("sub_strategies"):
                cfg_summary["sub_strategies_activation"] = [
                    {
                        "id": s.get("id"),
                        "name": s.get("name"),
                        "activation_rules": s.get("activation_rules"),
                        "force_exit_on_deactivate": s.get("force_exit_on_deactivate"),
                    }
                    for s in (strategy_config.get("sub_strategies") or [])
                    if isinstance(s, dict)
                ]

        prior_ctx: Dict[str, Any] = {}
        if baseline_metrics:
            prior_ctx["session_baseline"] = {
                k: baseline_metrics.get(k)
                for k in ("sharpe_ratio", "sortino_ratio", "cagr", "max_drawdown_pct", "win_rate", "total_trades", "time_in_market_pct")
                if k in baseline_metrics
            }
        if session_history:
            prior_ctx["previous_session_runs"] = [
                {
                    "iteration": r.get("iteration"),
                    "run_id": r.get("run_id"),
                    "is_baseline": r.get("is_baseline", False),
                    "hypothesis": r.get("hypothesis"),
                    "mutations": r.get("mutations"),
                    "sharpe_ratio": r.get("sharpe_ratio"),
                    "cagr": r.get("cagr"),
                    "max_drawdown_pct": r.get("max_drawdown_pct"),
                    "total_trades": r.get("total_trades"),
                    "time_in_market_pct": r.get("time_in_market_pct"),
                    "verdict": r.get("verdict"),
                }
                for r in session_history[-6:]
            ]
        if leaderboard_context:
            prior_ctx["leaderboard_benchmarks"] = leaderboard_context

        prompt = CRITIQUE_PROMPT.format(
            goal=goal or "Not specified (evaluate on general risk-adjusted merit).",
            strategy_config_summary=_compact_json(cfg_summary) if cfg_summary else "Not provided.",
            hypothesis=hypothesis,
            metrics_summary=_compact_json(metrics),
            prior_runs_context=_compact_json(prior_ctx) if prior_ctx else "No prior runs recorded yet.",
            shock_summary=_compact_json(shock_results),
            loss_trades_summary="\n".join(loss_summary) if loss_summary else "No major losses.",
        )
        self.last_parse_error = None
        raw_resp = self._invoke_gemini(
            prompt,
            response_schema=StrategyCritique,
            system_instruction=SYSTEM_CRITIQUE_PROMPT,
        )
        try:
            data = self._parse_json_object(raw_resp)
            return StrategyCritique(**data)
        except Exception as parse_err:
            self.last_parse_error = f"critique: {parse_err}"
            logger.warning(f"Failed to parse StrategyCritique, using fallback: {parse_err}")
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
            )

    @staticmethod
    def _format_dossier_body_for_prompt(body: str, max_chars: int = 2000) -> str:
        return format_dossier_body_for_prompt(body, max_chars=max_chars)

    def scout_knowledge(self, goal: str, domain_indexes: str) -> KnowledgeScoutDecision:
        """
        Agentic Scout Step: Inspects domain leaf indexes and decides whether to retrieve full dossiers.
        """
        if not domain_indexes or "No prior knowledge entries" in domain_indexes:
            return KnowledgeScoutDecision(needed_entry_ids=[], scout_rationale="No prior entries found in domain.")

        prompt = SCOUT_KNOWLEDGE_PROMPT.format(goal=goal, domain_indexes=domain_indexes)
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
        existing_insights: Optional[str] = None,
        leaderboard_context: Optional[str] = None,
    ) -> SessionReview:
        """
        Conducts Phase 4 Session Review & Handover with VETO authority over the Sharpe heuristic.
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
                "time_in_market_pct": r.get("time_in_market_pct"),
                "active_days_benchmark": r.get("active_days_benchmark"),
                "delta_vs_baseline": r.get("delta_vs_baseline"),
                "verdict": r.get("verdict"),
                "shock_results": r.get("shock_results"),
                "mutations": r.get("mutations"),
                "critique": compact_critique,
            })

        if existing_insights is None:
            if self.kb_store is not None:
                strat_slug = classify_strategy(base_config)[0] if base_config else None
                existing_insights_str = format_existing_insights_for_review(self.kb_store, strategy=strat_slug)
            else:
                existing_insights_str = "None recorded yet."
        else:
            existing_insights_str = existing_insights

        prompt = SESSION_REVIEW_PROMPT.format(
            goal=goal,
            base_config=_compact_json(base_config or {}),
            baseline_metrics=_compact_json(baseline_metrics or {}),
            leaderboard_context=leaderboard_context or "None recorded.",
            session_history=_compact_json(compact_history),
            candidate_id=cand_id if cand_id is not None else "None",
            candidate_sharpe=f"{cand_sharpe:.2f}" if cand_id is not None else "0.00",
            candidate_cagr=f"{cand_cagr:.2f}" if cand_id is not None else "0.00",
            candidate_maxdd=f"{cand_maxdd:.2f}" if cand_id is not None else "0.00",
            candidate_trades=cand_trades if cand_id is not None else 0,
            iterations_executed=iterations_executed,
            max_iterations=max_iterations,
            existing_insights=existing_insights_str,
        )

        self.last_parse_error = None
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
                review.heuristic_overridden = review.verified_best_run_id != cand_id
            return review
        except Exception as e:
            self.last_parse_error = f"SessionReview fallback: {e}"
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
                next_recommended_hypotheses=["Refine stop loss and profit targets dynamically based on VIX"],
            )

    def _prepare_clean_config(
        self,
        raw_cfg: Dict[str, Any],
        valid_keys: set,
        exp_store: Optional[ExperimentStore] = None,
    ) -> Dict[str, Any]:
        return prepare_clean_config(raw_cfg, valid_keys, exp_store=exp_store or self.exp_store)

    def _run_baseline_benchmark(
        self,
        session_id: str,
        base_config_dict: Dict[str, Any],
        base_strat_slug: str,
        base_strat_label: str,
        valid_keys: set,
        exp_store: ExperimentStore,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]],
    ) -> Tuple[Dict[str, Any], Dict[str, Any], int]:
        """Delegates Iteration 0 baseline benchmark execution to `sweep_runner`."""
        return run_baseline_benchmark(
            agent=self,
            session_id=session_id,
            base_config_dict=base_config_dict,
            base_strat_slug=base_strat_slug,
            base_strat_label=base_strat_label,
            valid_keys=valid_keys,
            exp_store=exp_store,
            progress_callback=progress_callback,
            execute_backtest_fn=execute_backtest_with_metrics,
        )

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
        existing_results: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Delegates the closed-loop autonomous research sweep to `backtester.agent.sweep_runner`
        while preserving monkeypatch hooks on `backtester.agent.orchestrator`.
        """
        return run_sweep_loop(
            agent=self,
            session_id=session_id,
            goal=goal,
            base_config_dict=base_config_dict,
            max_iterations=max_iterations,
            store=store,
            progress_callback=progress_callback,
            include_baseline=include_baseline,
            focus_areas=focus_areas,
            cancel_event=cancel_event,
            execute_backtest_fn=execute_backtest_with_metrics,
            stress_tester_cls=ShockStressTester,
            existing_results=existing_results,
        )
