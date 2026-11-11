from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any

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
