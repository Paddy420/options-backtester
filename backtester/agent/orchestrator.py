import os
import json
import logging
import copy
from typing import Optional, List, Dict, Any, Callable
from datetime import datetime

from backtester.agent.models import HypothesisProposal, StrategySynthesis, StrategyCritique
from backtester.agent.prompts import (
    SYSTEM_ORCHESTRATOR_PROMPT,
    HYPOTHESIS_GENERATION_PROMPT,
    CRITIQUE_PROMPT
)
from backtester.policies.sandbox import PreFlightValidator
from backtester.experiment_store import ExperimentStore
from backtester.config import BacktestConfig
from backtester.engine import BacktestEngine
from backtester.stress_tester import ShockStressTester
from backtester.metrics import calculate_portfolio_metrics, calculate_trade_metrics
from backtester.data_service import DataService

logger = logging.getLogger(__name__)

class StrategyAgentOrchestrator:
    """
    Lightweight, native Python Orchestrator using Google Gemini API (`GEMINI_API_KEY`).
    Powers conversational strategy discussion, rule synthesis, and the closed-loop autonomous research cycle.
    """

    def __init__(self, api_key: Optional[str] = None, model: str = "gemini-3.8-flash"):
        if api_key is not None:
            self.api_key = api_key
        else:
            self.api_key = os.environ.get("GEMINI_API_KEY")
        self.model = model
        self.client = None

        if self.api_key:
            try:
                from google import genai
                self.client = genai.Client(api_key=self.api_key)
            except Exception as e:
                logger.warning(f"Could not initialize Google GenAI Client: {e}")

    def is_live(self) -> bool:
        return self.client is not None

    def _call_gemini(self, prompt: str, system_instruction: str = SYSTEM_ORCHESTRATOR_PROMPT) -> str:
        """Invokes Gemini model or returns fallback if API key is not configured."""
        if not self.is_live():
            return self._offline_fallback_response(prompt)

        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=prompt,
                config={
                    "system_instruction": system_instruction,
                    "temperature": 0.4
                }
            )
            return response.text or ""
        except Exception as e:
            logger.error(f"Gemini API invocation failed: {e}")
            return self._offline_fallback_response(prompt)

    def _offline_fallback_response(self, prompt: str) -> str:
        """Deterministic offline mock when GEMINI_API_KEY is not set."""
        lower_p = prompt.lower()
        if "economic hypothesis" in lower_p:
            if "drawdown" in lower_p or "crash" in lower_p or "tail" in lower_p:
                return json.dumps({
                    "hypothesis_text": "Mitigate tail risk by filtering entries on VIX > 25 and tightening stop loss",
                    "economic_rationale": "High IV expansion regimes lead to outsized gamma losses on short options.",
                    "suggested_changes": {
                        "exit_rules": {"stop_loss_pct": 1.5, "profit_target_pct": 0.5},
                        "entry_filters": {"custom_entry_rules": ["vix < 25"]}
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
        elif "synthesize" in lower_p or "policy" in lower_p:
            return json.dumps({
                "explanation": "Synthesized strategy parameter updates aligning with economic hypothesis.",
                "config_overrides": {"profit_target_pct": 0.50, "risk_pct": 0.015},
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
        chat_history: Optional[List[Dict[str, str]]] = None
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

        prompt = f"""
Current Strategy Configuration:
{json.dumps(current_config, indent=2, default=str)}

Recent Conversation:
{history_str}

User Instruction / Question:
{user_message}

Task:
1. Provide a sharp, quantitative answer addressing the user's trading logic.
2. If you suggest changing or setting specific strategy parameters (e.g. target_dte, target_delta, initial_capital, risk_pct, sizing_mode, margin_mode, max_margin_usage_pct, earn_interest, custom_entry_rules, custom_exit_rules, profit_target_pct, stop_loss_pct, dte_limit, weekdays, legs), output a JSON block with tag ```json:parameters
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
        response_text = self._call_gemini(prompt)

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
        suggested_config = None
        for tag in ["```json:parameters", "```json"]:
            if tag in response_text:
                try:
                    seg = response_text.split(tag)[1].split("```")[0].strip()
                    parsed = json.loads(seg)
                    if isinstance(parsed, dict) and any(k in parsed for k in [
                        "target_dte", "target_delta", "initial_capital", "risk_pct", 
                        "profit_target_pct", "stop_loss_pct", "dte_limit", "weekdays", 
                        "legs", "sizing_mode", "margin_mode", "max_margin_usage_pct",
                        "earn_interest", "custom_entry_rules", "custom_exit_rules",
                        "start_date", "end_date", "slippage"
                    ]):
                        suggested_config = parsed
                        break
                except Exception:
                    pass

        changed_fields = list(suggested_config.keys()) if suggested_config else []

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
        focus_areas: Optional[List[str]] = None
    ) -> HypothesisProposal:
        """
        Formulates an economic hypothesis based on the research objective, baseline strategy, and previous run results.
        """
        prompt = HYPOTHESIS_GENERATION_PROMPT.format(
            goal=goal,
            base_config=json.dumps(base_config or {}, default=str),
            focus_areas=json.dumps(focus_areas or ["all"], default=str),
            parent_hypothesis=json.dumps(parent_hypothesis or {}, default=str),
            previous_metrics=json.dumps(previous_metrics or {}, default=str)
        )
        prompt += "\nOutput JSON matching format: {\"hypothesis_text\": \"...\", \"economic_rationale\": \"...\", \"suggested_changes\": {...}}"

        raw_resp = self._call_gemini(prompt)
        try:
            # Strip any markdown formatting
            clean_json = raw_resp.replace("```json", "").replace("```", "").strip()
            data = json.loads(clean_json)
            return HypothesisProposal(**data)
        except Exception:
            return HypothesisProposal(
                hypothesis_text=f"Adapt strategy for objective: {goal}",
                economic_rationale="Empirical optimization of risk-reward ratio across volatility regimes.",
                suggested_changes={"risk_pct": 0.015, "profit_target_pct": 0.50}
            )

    def synthesize_strategy(
        self,
        hypothesis: HypothesisProposal,
        base_config: Dict[str, Any]
    ) -> StrategySynthesis:
        """
        Translates a hypothesis into an executable configuration and validated policy code.
        """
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

Output JSON matching:
{{"explanation": "...", "config_overrides": {{...}}, "policy_code": "..."}}
"""
        raw_resp = self._call_gemini(prompt)
        try:
            clean_json = raw_resp.replace("```json", "").replace("```", "").strip()
            data = json.loads(clean_json)
            synthesis = StrategySynthesis(**data)

            # Validate synthesized policy code if present
            if synthesis.policy_code:
                is_valid, msg, _ = PreFlightValidator.validate(synthesis.policy_code)
                if not is_valid:
                    logger.warning(f"Generated policy failed pre-flight validation: {msg}. Discarding policy_code.")
                    synthesis.policy_code = None
            return synthesis
        except Exception:
            return StrategySynthesis(
                explanation="Applied suggested parameter updates.",
                config_overrides=hypothesis.suggested_changes,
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
            pnl = t.realized_pnl if hasattr(t, "realized_pnl") else (t.get_m2m_pnl() if hasattr(t, "get_m2m_pnl") else 0.0)
            if callable(pnl):
                pnl = pnl()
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
        prompt += "\nOutput JSON matching format: {\"verdict\": \"PROMISING|NEUTRAL|FAILED\", \"strengths\": [...], \"weaknesses\": [...], \"loss_clusters_analysis\": \"...\", \"next_hypotheses\": [...]}"

        raw_resp = self._call_gemini(prompt)
        try:
            clean_json = raw_resp.replace("```json", "").replace("```", "").strip()
            data = json.loads(clean_json)
            return StrategyCritique(**data)
        except Exception:
            sharpe = metrics.get("sharpe_ratio", 0.0)
            verdict = "PROMISING" if sharpe >= 1.2 else ("NEUTRAL" if sharpe >= 0.8 else "FAILED")
            return StrategyCritique(
                verdict=verdict,
                strengths=[f"Sharpe ratio achieved: {sharpe:.2f}"],
                weaknesses=["Needs further tail risk mitigation in market shocks."],
                loss_clusters_analysis="Losses primarily observed during rapid market pullbacks.",
                next_hypotheses=[]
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
        idx_path = cfg.get("index_file_path")
        symbol = cfg.get("symbol") or "SPX"
        repo_base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

        if idx_path:
            if not os.path.isabs(idx_path):
                cand1 = os.path.abspath(idx_path)
                cand2 = os.path.join(repo_base, idx_path)
                if os.path.exists(cand2):
                    cfg["index_file_path"] = cand2
                elif os.path.exists(cand1):
                    cfg["index_file_path"] = cand1
                else:
                    cfg["index_file_path"] = cand2
            
            # Auto-sync index file if missing or empty
            if not os.path.exists(cfg["index_file_path"]):
                try:
                    ds = DataService()
                    ds.download_index_from_yahoo(symbol, start_date="2010-01-01")
                except Exception as sync_err:
                    logger.warning(f"Could not auto-sync index data for {symbol}: {sync_err}")

        opt_dir = cfg.get("options_dir")
        if opt_dir and not os.path.isabs(opt_dir):
            cand1 = os.path.abspath(opt_dir)
            cand2 = os.path.join(repo_base, opt_dir)
            cfg["options_dir"] = cand2 if os.path.exists(cand2) else cand1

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
        focus_areas: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """
        Executes a closed-loop research cycle:
        Baseline Run (optional) -> Hypothesize -> Synthesize/Validate -> Backtest & Stress Test -> Critique -> Persist -> Iterate
        """
        exp_store = store or ExperimentStore()
        stress_tester = ShockStressTester()
        history_results = []

        valid_keys = set(BacktestConfig.model_fields.keys())
        current_parent_id = None
        last_metrics = None
        last_hypothesis = None
        baseline_metrics = None

        # 0. Optional Baseline Benchmark Execution
        if include_baseline:
            strat_name = base_config_dict.get("strategy_name") or "Ausgangs-Strategie"
            if progress_callback:
                progress_callback({
                    "iteration": 0,
                    "status": "BASELINE_RUN",
                    "hypothesis": f"Ausgangsbasis: {strat_name}"
                })

            try:
                clean_base_dict = self._prepare_clean_config(base_config_dict, valid_keys)
                base_cfg = BacktestConfig(**clean_base_dict)
                engine = BacktestEngine(base_cfg)
                daily_records, closed_trades = engine.run()
                p_metrics = calculate_portfolio_metrics(
                    daily_records,
                    base_cfg.initial_capital,
                    base_cfg.sharpe_frequency,
                    base_cfg.max_margin_usage_pct
                )
                t_metrics = calculate_trade_metrics(closed_trades)
                baseline_metrics = {**p_metrics, **t_metrics}
                if "cagr" not in baseline_metrics:
                    baseline_metrics["cagr"] = baseline_metrics.get("annualized_return_pct", 0.0)
                if "win_rate" not in baseline_metrics:
                    baseline_metrics["win_rate"] = (baseline_metrics.get("win_rate_pct", 0.0) / 100.0) if "win_rate_pct" in baseline_metrics else 0.0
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
                shock_results=[]
            )

            base_summary = {
                "iteration": 0,
                "hypothesis_id": baseline_hypo_id,
                "run_id": baseline_run_id,
                "hypothesis": f"Ausgangs-Strategie: {strat_name}",
                "rationale": "Unveränderte Ausgangskonfiguration als Referenzpunkt für alle Mutationen.",
                "sharpe_ratio": baseline_metrics.get("sharpe_ratio", 0.0),
                "cagr": baseline_metrics.get("cagr", 0.0),
                "max_drawdown_pct": baseline_metrics.get("max_drawdown_pct", 0.0),
                "win_rate": baseline_metrics.get("win_rate", 0.0),
                "verdict": "BASELINE",
                "error": baseline_metrics.get("error"),
                "is_baseline": True,
                "policy_synthesized": False,
                "config": base_config_dict,
                "policy_code": base_config_dict.get("policy_code"),
                "mutations": {},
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

        for iteration in range(max_iterations):
            step_info = {"iteration": iteration + 1, "status": "HYPOTHESIZING"}
            if progress_callback:
                progress_callback(step_info)

            # 1. Hypothesize
            hypo = self.generate_hypothesis(
                goal=goal,
                parent_hypothesis={"text": last_hypothesis.hypothesis_text} if last_hypothesis else None,
                previous_metrics=last_metrics,
                base_config=base_config_dict,
                focus_areas=focus_areas
            )
            hypo_id = exp_store.save_hypothesis(
                session_id=session_id,
                hypothesis_text=hypo.hypothesis_text,
                rationale=hypo.economic_rationale,
                parent_id=current_parent_id,
                generation=iteration + 1
            )

            # 2. Synthesize & Pre-Flight Check
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "SYNTHESIZING", "hypothesis": hypo.hypothesis_text})
            synthesis = self.synthesize_strategy(hypo, base_config_dict)

            # Merge overrides into config cleanly
            active_cfg_dict = copy.deepcopy(base_config_dict)
            for k, v in synthesis.config_overrides.items():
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
                elif k in ("weekdays", "custom_entry_rules"):
                    merged_ef = dict(active_cfg_dict.get("entry_filters", {}))
                    merged_ef[k] = v
                    active_cfg_dict["entry_filters"] = merged_ef
                elif k == "legs" and isinstance(v, list):
                    active_cfg_dict["legs"] = v
                elif k in ("target_delta", "target_dte") and "legs" in active_cfg_dict:
                    new_legs = copy.deepcopy(active_cfg_dict["legs"])
                    if new_legs and len(new_legs) > 0:
                        if k == "target_delta":
                            new_legs[0]["target_delta"] = float(v)
                            new_legs[0]["strike_offset"] = None
                        elif k == "target_dte":
                            for leg in new_legs:
                                leg["target_dte"] = int(v)
                    active_cfg_dict["legs"] = new_legs
                else:
                    active_cfg_dict[k] = v
            if synthesis.policy_code:
                active_cfg_dict["policy_code"] = synthesis.policy_code

            # 3. Deterministic Backtest Execution
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "RUNNING_BACKTEST"})

            try:
                clean_active_dict = self._prepare_clean_config(active_cfg_dict, valid_keys)
                cfg = BacktestConfig(**clean_active_dict)
                engine = BacktestEngine(cfg)
                daily_records, closed_trades = engine.run()
                p_metrics = calculate_portfolio_metrics(
                    daily_records,
                    cfg.initial_capital,
                    cfg.sharpe_frequency,
                    cfg.max_margin_usage_pct
                )
                t_metrics = calculate_trade_metrics(closed_trades)
                metrics = {**p_metrics, **t_metrics}
                if "cagr" not in metrics:
                    metrics["cagr"] = metrics.get("annualized_return_pct", 0.0)
                if "win_rate" not in metrics:
                    metrics["win_rate"] = (metrics.get("win_rate_pct", 0.0) / 100.0) if "win_rate_pct" in metrics else 0.0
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
            try:
                shock_results = stress_tester.evaluate_strategy(cfg)
            except Exception as e:
                logger.warning(f"Stress test failed: {e}")

            # 5. Persist to Experiment Store
            run_id = exp_store.save_run_result(
                hypothesis_id=hypo_id,
                config_dict=active_cfg_dict,
                policy_code=synthesis.policy_code,
                metrics=metrics,
                closed_trades=closed_trades,
                shock_results=shock_results
            )

            # 6. Critique & Self-Reflect
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "CRITIQUING", "sharpe": metrics.get("sharpe_ratio", 0.0)})
            loss_trades = [
                t for t in closed_trades
                if (t.realized_pnl if hasattr(t, "realized_pnl") else (t.get_m2m_pnl() if hasattr(t, "get_m2m_pnl") else 0.0)) < 0
            ]
            critique = self.critique_results(
                hypothesis=hypo.hypothesis_text,
                metrics=metrics,
                shock_results=shock_results,
                loss_trades=loss_trades
            )

            delta_vs_baseline = None
            if baseline_metrics:
                delta_vs_baseline = {
                    "sharpe": round(metrics.get("sharpe_ratio", 0.0) - baseline_metrics.get("sharpe_ratio", 0.0), 3),
                    "cagr": round(metrics.get("cagr", 0.0) - baseline_metrics.get("cagr", 0.0), 2),
                    "max_dd": round(metrics.get("max_drawdown_pct", 0.0) - baseline_metrics.get("max_drawdown_pct", 0.0), 2),
                    "win_rate": round(metrics.get("win_rate", 0.0) - baseline_metrics.get("win_rate", 0.0), 3)
                }

            result_summary = {
                "iteration": iteration + 1,
                "hypothesis_id": hypo_id,
                "run_id": run_id,
                "hypothesis": hypo.hypothesis_text,
                "rationale": hypo.economic_rationale,
                "sharpe_ratio": metrics.get("sharpe_ratio", 0.0),
                "cagr": metrics.get("cagr", 0.0),
                "max_drawdown_pct": metrics.get("max_drawdown_pct", 0.0),
                "win_rate": metrics.get("win_rate", 0.0),
                "verdict": critique.verdict if "error" not in metrics else "FAILED",
                "error": metrics.get("error"),
                "policy_synthesized": synthesis.policy_code is not None,
                "config": active_cfg_dict,
                "policy_code": synthesis.policy_code,
                "mutations": synthesis.config_overrides,
                "delta_vs_baseline": delta_vs_baseline,
                "is_baseline": False
            }
            history_results.append(result_summary)

            # Update loop pointers
            current_parent_id = hypo_id
            last_metrics = metrics
            last_hypothesis = hypo

        # Automatically identify and mark the best run of this research session
        if history_results and exp_store:
            valid_runs = [r for r in history_results if r.get("run_id") and not r.get("error")]
            if not valid_runs:
                valid_runs = [r for r in history_results if r.get("run_id")]
            if valid_runs:
                best_run = max(valid_runs, key=lambda x: x.get("sharpe_ratio", -999.0))
                best_run_id = best_run.get("run_id")
                if best_run_id:
                    try:
                        exp_store.mark_best_run(session_id, best_run_id)
                        best_run["is_best_in_session"] = True
                    except Exception as e:
                        logger.warning(f"Could not mark best run {best_run_id}: {e}")

        exp_store.update_session_status(session_id, "COMPLETED")
        if progress_callback:
            progress_callback({"status": "FINISHED", "total_runs": len(history_results)})

        return history_results
