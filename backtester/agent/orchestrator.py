import os
import json
import logging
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
from backtester.metrics import calculate_portfolio_metrics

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
        if "economic hypothesis" in prompt.lower():
            return json.dumps({
                "hypothesis_text": "Mitigate delta risk by rolling tested short puts down and out at 0.30 delta",
                "economic_rationale": "Gamma risk explodes as short options move near the money; defending before IV spikes protects equity curve.",
                "suggested_changes": {"risk_pct": 0.015, "profit_target_pct": 0.50}
            })
        elif "synthesize" in prompt.lower() or "policy" in prompt.lower():
            return json.dumps({
                "explanation": "Synthesized a DeltaTriggerRollPolicy defending short delta at 0.30 threshold.",
                "config_overrides": {"risk_pct": 0.015},
                "policy_code": """
class AgentDeltaDefensePolicy:
    def evaluate(self, trade, quote_date, chain, market_data):
        for leg in trade.legs:
            if leg.action == "SELL" and abs(leg.delta) >= 0.30:
                return [RollTradeAction(action_type="RECENTER", target_dte=35, target_delta=0.20, min_roll_premium=0.20)]
        return []
"""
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
        previous_metrics: Optional[Dict[str, Any]] = None
    ) -> HypothesisProposal:
        """
        Formulates an economic hypothesis based on the research objective and previous run results.
        """
        prompt = HYPOTHESIS_GENERATION_PROMPT.format(
            goal=goal,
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
                suggested_changes={"risk_pct": 0.015}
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
            pnl = getattr(t, "realized_pnl", getattr(t, "pnl", 0.0))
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

    def run_autonomous_sweep(
        self,
        session_id: str,
        goal: str,
        base_config_dict: Dict[str, Any],
        max_iterations: int = 3,
        store: Optional[ExperimentStore] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None
    ) -> List[Dict[str, Any]]:
        """
        Executes a closed-loop research cycle:
        Hypothesize -> Synthesize/Validate -> Backtest & Stress Test -> Critique -> Persist -> Iterate
        """
        exp_store = store or ExperimentStore()
        stress_tester = ShockStressTester()
        history_results = []

        current_parent_id = None
        last_metrics = None
        last_hypothesis = None

        for iteration in range(max_iterations):
            step_info = {"iteration": iteration + 1, "status": "HYPOTHESIZING"}
            if progress_callback:
                progress_callback(step_info)

            # 1. Hypothesize
            hypo = self.generate_hypothesis(
                goal=goal,
                parent_hypothesis={"text": last_hypothesis.hypothesis_text} if last_hypothesis else None,
                previous_metrics=last_metrics
            )
            hypo_id = exp_store.save_hypothesis(
                session_id=session_id,
                hypothesis_text=hypo.hypothesis_text,
                rationale=hypo.economic_rationale,
                parent_id=current_parent_id,
                generation=iteration
            )

            # 2. Synthesize & Pre-Flight Check
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "SYNTHESIZING", "hypothesis": hypo.hypothesis_text})
            synthesis = self.synthesize_strategy(hypo, base_config_dict)

            # Merge overrides into config
            active_cfg_dict = dict(base_config_dict)
            active_cfg_dict.update(synthesis.config_overrides)
            if synthesis.policy_code:
                active_cfg_dict["policy_code"] = synthesis.policy_code

            # 3. Deterministic Backtest Execution
            if progress_callback:
                progress_callback({"iteration": iteration + 1, "status": "RUNNING_BACKTEST"})

            try:
                cfg = BacktestConfig(**active_cfg_dict)
                engine = BacktestEngine(cfg)
                daily_records, closed_trades = engine.run()
                metrics = calculate_portfolio_metrics(daily_records, cfg.initial_capital)
            except Exception as e:
                logger.error(f"Backtest iteration {iteration + 1} failed: {e}")
                metrics = {"sharpe_ratio": 0.0, "total_return_pct": 0.0, "max_drawdown_pct": 100.0}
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
            loss_trades = [t for t in closed_trades if getattr(t, "realized_pnl", getattr(t, "pnl", 0.0)) < 0]
            critique = self.critique_results(
                hypothesis=hypo.hypothesis_text,
                metrics=metrics,
                shock_results=shock_results,
                loss_trades=loss_trades
            )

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
                "verdict": critique.verdict,
                "policy_synthesized": synthesis.policy_code is not None
            }
            history_results.append(result_summary)

            # Update loop pointers
            current_parent_id = hypo_id
            last_metrics = metrics
            last_hypothesis = hypo

        exp_store.update_session_status(session_id, "COMPLETED")
        if progress_callback:
            progress_callback({"status": "FINISHED", "total_runs": len(history_results)})

        return history_results
