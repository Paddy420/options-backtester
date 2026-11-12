import os
import json
import inspect
import logging
import copy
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
    format_scouted_kb_context,
    summarize_config_for_history,
)
from backtester.agent.gemini_client import (
    call_gemini_with_retries,
    is_transient_api_error,
    offline_fallback_response,
    parse_json_object,
)
from backtester.agent.knowledge_curator import (
    finalize_session_knowledge,
    record_iteration_observation,
)
from backtester.policies.sandbox import PreFlightValidator
from backtester.experiment_store import ExperimentStore
from backtester.knowledge_store import KnowledgeStore
from backtester.strategy_classifier import classify_strategy
from backtester.config import BacktestConfig, compute_config_hash
from backtester.api import execute_backtest_with_metrics
from backtester.portfolio import extract_trade_pnl
from backtester.stress_tester import ShockStressTester

logger = logging.getLogger(__name__)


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

        return [search_knowledge_base, read_knowledge_dossier, query_leaderboard_benchmarks]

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
                "and `query_leaderboard_benchmarks` whenever you need historical findings, dead-ends, or cross-strategy runs.\n"
            )
        else:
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
            base_config=json.dumps(base_config or {}, default=str),
            focus_areas=json.dumps(focus_areas or ["all"], default=str),
            parent_hypothesis=json.dumps(parent_hypothesis or {}, default=str),
            previous_metrics=json.dumps(previous_metrics or {}, default=str),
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
            prompt += f"\nAll Runs in Current Session So Far:\n{json.dumps(compact_hist, indent=2, default=str)}\n"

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
Base Config: {json.dumps(base_config, default=str)}

Fix ONLY the policy code so it passes PreFlightValidator (allowed modules: math, datetime, typing, polars, dataclasses; must implement evaluate, calculate_contracts, or allow_entry; must handle empty option chains). Return a StrategySynthesis JSON with the fixed `policy_code`."""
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
{json.dumps(failed_cfg, indent=2, default=str)}

Hypothesis: {hypothesis.hypothesis_text}
Suggested Changes: {json.dumps(hypothesis.suggested_changes, default=str)}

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
{json.dumps(base_config, indent=2, default=str)}

Hypothesis to Implement:
Text: {hypothesis.hypothesis_text}
Rationale: {hypothesis.economic_rationale}
Suggested Changes: {json.dumps(hypothesis.suggested_changes)}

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
                next_hypotheses=[],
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

    def _prepare_clean_config(self, raw_cfg: Dict[str, Any], valid_keys: set) -> Dict[str, Any]:
        return prepare_clean_config(raw_cfg, valid_keys)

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
        """Executes and persists the optional Iteration 0 baseline benchmark run."""
        strat_name = base_config_dict.get("strategy_name") or base_strat_label or "Ausgangs-Strategie"
        if progress_callback:
            progress_callback({"iteration": 0, "status": "BASELINE_RUN", "hypothesis": f"Ausgangsbasis: {strat_name}"})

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
                "error": str(e),
            }
            closed_trades = []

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
            shock_results=[],
            config_hash=compute_config_hash(base_config_dict),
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
            "delta_vs_baseline": None,
        }

        if progress_callback:
            progress_callback({
                "iteration": 0,
                "status": "BASELINE_COMPLETED",
                "hypothesis": f"Ausgangsbasis: {strat_name}",
                "sharpe": baseline_metrics.get("sharpe_ratio", 0.0),
                "cagr": baseline_metrics.get("cagr", 0.0),
                "max_drawdown_pct": baseline_metrics.get("max_drawdown_pct", 0.0),
            })

        return base_summary, baseline_metrics, baseline_hypo_id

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
        Baseline Run (optional) -> Scout KB -> Hypothesize -> Synthesize/Validate -> Backtest & Stress Test -> Critique -> Persist -> Review
        """
        exp_store = store or ExperimentStore()
        kb_store = self._get_kb_store(exp_store)
        stress_tester = ShockStressTester()
        history_results: List[Dict[str, Any]] = []

        def _is_cancelled() -> bool:
            return bool(cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)())

        valid_keys = set(BacktestConfig.model_fields.keys())
        current_parent_id = None
        last_metrics = None
        last_hypothesis = None
        baseline_metrics = None

        base_strat_slug, base_strat_label = classify_strategy(base_config_dict)

        leaderboard_context_str = ""
        try:
            lb_text = self.get_leaderboard_context(strategy=base_strat_slug, exp_store=exp_store, limit=5)
            if lb_text and "No prior leaderboard runs" not in lb_text:
                leaderboard_context_str = lb_text
        except Exception as lb_err:
            logger.debug(f"Could not build leaderboard context for sweep: {lb_err}")

        kb_retrieval = kb_store.get_relevant_context_for_sweep(
            strategy=base_strat_slug,
            focus_areas=focus_areas,
            max_detailed_files=0,
        )
        kb_indexes_str = kb_retrieval.get("deep_indexes_markdown", "")
        scout_decision = self.scout_knowledge(goal=goal, domain_indexes=kb_indexes_str)
        selected_entries = (
            kb_store.read_entry_bodies(scout_decision.needed_entry_ids[:3], strategy=base_strat_slug)
            if scout_decision and scout_decision.needed_entry_ids
            else []
        )
        kb_context_str = format_scouted_kb_context(
            kb_indexes_str=kb_indexes_str,
            selected_entries=selected_entries,
        )

        session_title_to_kb: Dict[Tuple[str, str], str] = {}
        touched_kb_ids: List[str] = []
        run_id_to_record: Dict[int, Dict[str, Any]] = {}
        seen_config_hashes: Dict[str, Dict[str, Any]] = {}
        current_parent_run_id: Optional[int] = None
        current_parent_kb_id: Optional[str] = None

        if include_baseline and not _is_cancelled():
            base_summary, baseline_metrics, current_parent_id = self._run_baseline_benchmark(
                session_id=session_id,
                base_config_dict=base_config_dict,
                base_strat_slug=base_strat_slug,
                base_strat_label=base_strat_label,
                valid_keys=valid_keys,
                exp_store=exp_store,
                progress_callback=progress_callback,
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
                    "shock_results": [],
                }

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

            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "HYPOTHESIZING"})

            iteration_fallbacks: List[str] = []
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
                if self.last_parse_error:
                    iteration_fallbacks.append(self.last_parse_error)
            except Exception as api_err:
                logger.error(f"Hypothesis generation failed in iteration {iteration + 1}: {api_err}")
                if progress_callback:
                    progress_callback({"iteration": iteration + 1, "status": "API_ERROR", "error": str(api_err)})
                break

            if _is_cancelled():
                logger.info(f"Sweep session {session_id} cancelled after hypothesis generation in iteration {iteration + 1}.")
                break

            # Explicit branching: allow the hypothesis to target any prior valid run_id
            requested_parent_run_id = getattr(hypo, "parent_run_id", None)
            if requested_parent_run_id is not None and requested_parent_run_id in run_id_to_record:
                parent_rec = run_id_to_record[requested_parent_run_id]
                effective_parent_cfg = parent_rec["config"]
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
                synth_sig = inspect.signature(self.synthesize_strategy)
                if "fast_path" in synth_sig.parameters:
                    synthesis = self.synthesize_strategy(hypo, effective_parent_cfg, fast_path=True, focus_areas=focus_areas)
                else:
                    synthesis = self.synthesize_strategy(hypo, effective_parent_cfg)
            except Exception:
                synthesis = self.synthesize_strategy(hypo, effective_parent_cfg)
            if self.last_parse_error:
                iteration_fallbacks.append(self.last_parse_error)

            if _is_cancelled():
                logger.info(f"Sweep session {session_id} cancelled before backtest in iteration {iteration + 1}.")
                break

            active_cfg_dict = self._apply_config_overrides(
                effective_parent_cfg,
                synthesis.config_overrides,
                synthesis.policy_code,
            )

            run_strat_slug, run_strat_label = classify_strategy(active_cfg_dict)
            inferred_prim, inferred_sec = self.infer_domains_from_changes(synthesis.config_overrides, synthesis.policy_code)
            prim_domain = hypo.primary_domain if (hypo.primary_domain and hypo.primary_domain != "00_strategy_general") else inferred_prim
            sec_domains = sorted(list(set((hypo.secondary_domains or []) + inferred_sec)))

            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "RUNNING_BACKTEST"})

            cfg = None
            daily_records: List[Dict[str, Any]] = []
            closed_trades: List[Any] = []
            shock_results: List[Dict[str, Any]] = []
            skipped_backtest = False
            deduplicated_from_run_id: Optional[int] = None
            fast_rejected_zero_trades = False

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

                cfg_hash = compute_config_hash(active_cfg_dict)
                cached_run = seen_config_hashes.get(cfg_hash)
                if cached_run is None and hasattr(exp_store, "find_run_by_config_hash"):
                    db_dup = exp_store.find_run_by_config_hash(cfg_hash)
                    if db_dup:
                        cached_run = {
                            "run_id": db_dup.get("run_id"),
                            "metrics": {
                                "sharpe_ratio": db_dup.get("sharpe_ratio", 0.0),
                                "cagr": db_dup.get("cagr", 0.0),
                                "total_return_pct": db_dup.get("total_return_pct", 0.0),
                                "max_drawdown_pct": db_dup.get("max_drawdown_pct", 0.0),
                                "win_rate": db_dup.get("win_rate", 0.0),
                                "total_trades": db_dup.get("total_trades", 0),
                            },
                            "shock_results": [],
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
                    daily_records, closed_trades, metrics = execute_backtest_with_metrics(cfg)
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

            effective_policy_code = active_cfg_dict.get("policy_code")
            run_id = exp_store.save_run_result(
                hypothesis_id=hypo_id,
                config_dict=active_cfg_dict,
                policy_code=effective_policy_code,
                metrics=metrics,
                closed_trades=closed_trades,
                shock_results=shock_results,
                config_hash=cfg_hash,
            )
            if not skipped_backtest and "error" not in metrics:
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
                    next_hypotheses=[],
                )
            else:
                if progress_callback:
                    progress_callback({"iteration": iteration + 1, "status": "CRITIQUING", "sharpe": metrics.get("sharpe_ratio", 0.0)})
                loss_trades = [t for t in closed_trades if extract_trade_pnl(t) < 0]
                try:
                    critique = self.critique_results(
                        hypothesis=hypo.hypothesis_text,
                        metrics=metrics,
                        shock_results=shock_results,
                        loss_trades=loss_trades,
                    )
                    if self.last_parse_error:
                        iteration_fallbacks.append(self.last_parse_error)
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
                "total_trades": metrics.get("total_trades", len(closed_trades)),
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
                "critique": critique.model_dump(),
                "delta_vs_baseline": delta_vs_baseline,
                "is_baseline": False,
            }
            history_results.append(result_summary)

            run_sharpe = metrics.get("sharpe_ratio", 0.0)
            if "error" not in metrics and run_id:
                run_id_to_record[run_id] = {
                    "config": copy.deepcopy(active_cfg_dict),
                    "hypothesis_id": hypo_id,
                    "run_id": run_id,
                    "kb_hypothesis_id": active_kb_id,
                    "sharpe": run_sharpe,
                }
            if "error" not in metrics and run_sharpe >= parent_sharpe:
                parent_config_dict = copy.deepcopy(active_cfg_dict)
                parent_sharpe = max(parent_sharpe, run_sharpe)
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
                review_fallback_used = bool(self.last_parse_error)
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
