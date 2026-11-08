from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any

class HypothesisProposal(BaseModel):
    hypothesis_text: str = Field(..., description="Concise statement of the hypothesis (e.g. 'Defend 20 delta put spreads by rolling down and out when delta touches 0.35')")
    economic_rationale: str = Field(..., description="Economic reasoning (e.g. 'Gamma acceleration increases non-linearly; rolling early reduces tail loss clusters')")
    suggested_changes: Dict[str, Any] = Field(default_factory=dict, description="Key parameters to mutate (e.g. {'target_dte': 35, 'risk_pct': 0.015})")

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
