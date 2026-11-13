from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any, Literal

class KnowledgeScoutDecision(BaseModel):
    needed_entry_ids: List[str] = Field(default_factory=list, description="List of specific entry IDs (e.g. ['H001', 'H003']) needed in full detail")
    scout_rationale: str = Field(..., description="Explanation of why these specific entries are needed or why the index is sufficient")

class HypothesisProposal(BaseModel):
    hypothesis_text: str = Field(..., description="Concise statement of the hypothesis (e.g. 'Defend 20 delta put spreads by rolling down and out when delta touches 0.35')")
    economic_rationale: str = Field(..., description="Economic reasoning (e.g. 'Gamma acceleration increases non-linearly; rolling early reduces tail loss clusters')")
    suggested_changes: Dict[str, Any] = Field(default_factory=dict, description="Key parameters to mutate (e.g. {'target_dte': 35, 'risk_pct': 0.015})")
    policy_code: Optional[str] = Field(None, description="Optional standalone Python policy class if custom programmatic logic is required")
    requires_policy_synthesis: bool = Field(False, description="True ONLY if a custom Python policy class must be synthesized in a separate step")
    kb_hypothesis_id: Optional[str] = Field(None, description="Existing KB hypothesis ID (e.g. 'H001') if continuing an open exploration, or 'NEW'")
    kb_hypothesis_title: Optional[str] = Field(None, description="Short canonical title for the KB hypothesis dossier")
    primary_domain: str = Field("00_strategy_general", description="Primary domain folder (00_strategy_general to 07_multi_factor)")
    secondary_domains: List[str] = Field(default_factory=list, description="Additional domains touched by this test")
    parent_run_id: Optional[int] = Field(None, description="Optional run_id from session_history to branch from (defaults to current best parent)")

class StrategySynthesis(BaseModel):
    explanation: str = Field(..., description="Explanation of how the logic addresses the goal or instruction")
    config_overrides: Dict[str, Any] = Field(default_factory=dict, description="Dictionary of BacktestConfig overrides")
    policy_code: Optional[str] = Field(None, description="Optional standalone Python policy class implementing Composable Policy Protocol")

class StrategyCritique(BaseModel):
    verdict: str = Field(..., description="'PROMISING', 'NEUTRAL', or 'FAILED'")
    strengths: List[str] = Field(default_factory=list, description="Observed strengths (e.g. high win rate, resilient in 2022)")
    weaknesses: List[str] = Field(default_factory=list, description="Observed failure points (e.g. severe drawdown during March 2020)")
    loss_clusters_analysis: str = Field(..., description="Analysis of trade loss patterns")
    next_hypotheses: List[HypothesisProposal] = Field(default_factory=list, description="Refined hypotheses for subsequent iterations")
    supports_hypothesis: Optional[bool] = Field(None, description="True if empirical metrics support the hypothesis, False if contradicted")
    failure_reason: Optional[str] = Field(None, description="Specific root cause if the hypothesis failed or proved to be a dead end")
    untested_blindspots: List[str] = Field(default_factory=list, description="Untested regimes or parameter edge cases remaining")
    open_questions: List[str] = Field(default_factory=list, description="Concrete open questions for subsequent runs/sessions")

class ValidatedInsight(BaseModel):
    insight_id: Optional[str] = Field(
        None,
        description="Existing KB insight ID (e.g. 'I001') to refine/patch in-place, or 'NEW' to create a new insight",
    )
    title: str = Field(..., description="Short canonical title of the verified rule or guardrail")
    insight_type: Literal["RULE", "GUARDRAIL", "PLAYBOOK", "REGIME_CONDITION"] = Field(
        "RULE",
        description="Insight category: 'RULE', 'GUARDRAIL', 'PLAYBOOK', or 'REGIME_CONDITION'",
    )
    primary_domain: str = Field(
        "00_strategy_general",
        description="Primary domain folder (00_strategy_general to 07_multi_factor)",
    )
    secondary_domains: List[str] = Field(default_factory=list, description="Additional domains touched by this insight")
    strategy: Optional[str] = Field(None, description="Target strategy slug (defaults to session base strategy)")
    related_strategies: List[str] = Field(default_factory=list, description="Cross-referenced strategies")
    derived_from: List[str] = Field(
        default_factory=list,
        description="KB hypothesis IDs (e.g. ['H001']) supporting this insight (defaults to session dossiers if empty)",
    )
    supporting_runs_count: Optional[int] = Field(None, ge=0, description="Number of empirical runs backing this insight")
    tested_scope: str = Field("", description="Instrument and date range tested (e.g. 'SPX 2018-2024')")
    boundary_conditions: str = Field("", description="Regimes, parameter limits, or caveats where this holds")
    body: str = Field("", description="Concise markdown explanation with empirical evidence")
    description: Optional[str] = Field(None, description="Optional short summary fallback when body is omitted")

class SessionReview(BaseModel):
    verified_best_run_id: Optional[int] = Field(None, description="Run ID of the strategy that represents the best risk-adjusted and robust setup")
    heuristic_candidate_id: Optional[int] = Field(None, description="Run ID suggested by deterministic Sharpe heuristic")
    heuristic_overridden: bool = Field(False, description="True if the agent vetoed the Sharpe heuristic in favor of robustness/tail risk")
    best_run_rationale: str = Field(..., description="Detailed rationale comparing Sharpe, Drawdowns, Trade Count, and Stress resilience")
    iteration_budget_exhaustion_analysis: str = Field(..., description="Analysis of what could and could not be tested due to iteration limits")
    validated_insights: List[ValidatedInsight] = Field(default_factory=list, description="Economically verified rules/guardrails")
    untested_blindspots: List[str] = Field(default_factory=list, description="Remaining untested regimes or parameters")
    open_questions: List[str] = Field(default_factory=list, description="Concrete open research questions for subsequent sessions")
    next_recommended_hypotheses: List[str] = Field(default_factory=list, description="Concrete next steps for subsequent sweeps")

