---
id: "H001"
title: "Tight 100% Stop-Loss on Short Puts Causes Whipsaw Drag"
strategy: "naked_put"
related_strategies: []
category: "hypotheses"
primary_domain: "03_exit_and_rolling"
secondary_domains: ["01_setup_and_legs", "05_regime_and_stress"]
supporting_runs: []
contradicting_runs: [1, 2, 3]
tested_scope: "SPX 2020-2024, DTE 30-45, Delta 0.15-0.20"
key_finding: "100% stop loss triggers prematurely on temporary IV spikes before mean reversion."
failure_reason: "Realizes maximum loss at transient volatility peaks, reducing win rate from 84% to 58% and cutting Sharpe by 0.45."
untested_blindspots:
  - "Intraday VIX term structure filter"
open_questions: []
created_at: "2026-11-11"
updated_at: "2026-11-11"
---

# Tight 100% Stop-Loss on Short Puts Causes Whipsaw Drag

## Empirical Observation
Setting `stop_loss_pct` to `1.0` (100% of credit received) on 30-45 DTE Naked Puts repeatedly locks in losses during 1-2 day volatility expansions that subsequently revert.

## Conclusion
Avoid tight 100% premium stops on 45 DTE short puts; prefer either wider stops (200-300%) or delta-based rolling.
