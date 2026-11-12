"""
Gemini transport helpers, retry/backoff logic, JSON extraction, and deterministic
offline test mocks for the Options Strategy Agent.
"""

import re
import json
import time
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def is_transient_api_error(exc: Exception) -> bool:
    """Returns True for transient HTTP/network/rate-limit errors worth retrying."""
    msg = str(exc).lower()
    transient_tokens = (
        "429", "500", "503", "504", "timeout", "timed out",
        "rate limit", "quota", "resourceexhausted", "unavailable", "connection",
    )
    return any(tok in msg for tok in transient_tokens)


def parse_json_object(raw_text: str) -> Dict[str, Any]:
    """
    Robustly parses a JSON dictionary from LLM output even if wrapped in markdown fences or prose.
    """
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Empty response text")

    for tag in ("```json:parameters", "```json", "```"):
        if tag in text:
            candidate = text.split(tag, 1)[1].split("```", 1)[0].strip()
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    start_idx = text.find("{")
    end_idx = text.rfind("}")
    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
        parsed = json.loads(text[start_idx : end_idx + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Could not extract valid JSON object from response")


def call_gemini_with_retries(
    client: Any,
    model: str,
    prompt: str,
    system_instruction: str,
    response_schema: Any = None,
    retry_delays: Tuple[float, ...] = (1.0, 2.0),
    tools: Optional[List[Any]] = None,
    max_tool_calls: int = 4,
) -> str:
    """
    Executes `client.models.generate_content` with `response_json_schema` for Pydantic models
    (preventing Developer API `additionalProperties` rejections), optional automatic function calling
    tools for chat, and exponential retry on transient errors.
    """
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
    elif tools:
        from google.genai import types
        gen_config["tools"] = tools
        gen_config["automatic_function_calling"] = types.AutomaticFunctionCallingConfig(
            maximum_remote_calls=max_tool_calls
        )

    attempts = 1 + len(retry_delays)
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=gen_config,
            )
            return response.text or ""
        except Exception as e:
            last_exc = e
            if attempt < len(retry_delays) and is_transient_api_error(e):
                delay = retry_delays[attempt]
                logger.warning(f"Transient Gemini API error (attempt {attempt + 1}/{attempts}): {e}. Retrying in {delay}s...")
                if delay > 0:
                    time.sleep(delay)
                continue
            logger.error(f"Gemini API invocation failed: {e}")
            raise

    raise RuntimeError(str(last_exc) if last_exc else "Gemini API invocation failed")


def offline_fallback_response(prompt: str) -> str:
    """Deterministic offline mock used only when `allow_offline_mock=True` in tests."""
    lower_p = prompt.lower()
    if "economic hypothesis" in lower_p:
        if "drawdown" in lower_p or "crash" in lower_p or "tail" in lower_p:
            return json.dumps({
                "hypothesis_text": "Mitigate tail risk by tightening stop loss and taking profits at 50%",
                "economic_rationale": "High IV expansion regimes lead to outsized gamma losses on short options.",
                "suggested_changes": {
                    "exit_rules": {"stop_loss_pct": 1.5, "profit_target_pct": 0.50},
                    "risk_pct": 0.015,
                },
            })
        elif "cagr" in lower_p or "rendite" in lower_p or "sharpe" in lower_p:
            return json.dumps({
                "hypothesis_text": "Extend target DTE to 45 and short delta to 0.16 for smoother theta capture",
                "economic_rationale": "45 DTE options maximize the sweet spot of volatility premium decay with reduced gamma risk.",
                "suggested_changes": {
                    "target_dte": 45,
                    "exit_rules": {"profit_target_pct": 0.60, "dte_limit": 14},
                },
            })
        else:
            return json.dumps({
                "hypothesis_text": "Optimize short delta to 0.16 and take profit at 50% to capture volatility risk premium",
                "economic_rationale": "Lower short delta provides a stronger statistical edge and reduces drawdown frequency.",
                "suggested_changes": {"profit_target_pct": 0.50, "risk_pct": 0.015},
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
            "next_hypotheses": [],
        })
    elif "domain leaf indexes" in lower_p or "scout" in lower_p:
        found_ids = re.findall(r"\b([HI]\d{3})\b", prompt)
        return json.dumps({
            "needed_entry_ids": found_ids[:2] if found_ids else [],
            "scout_rationale": "Inspect verified empirical baselines to guide next mutation.",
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
            "next_recommended_hypotheses": ["Test dynamic DTE extension during volatility expansions"],
        })
    elif "synthesize" in lower_p or "policy" in lower_p:
        return json.dumps({
            "explanation": "Synthesized strategy parameter updates aligning with economic hypothesis.",
            "config_overrides": {},
            "policy_code": None,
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
