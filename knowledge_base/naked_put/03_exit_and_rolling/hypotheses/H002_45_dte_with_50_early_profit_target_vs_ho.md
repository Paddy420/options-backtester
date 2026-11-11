---
id: "H002"
title: "45 DTE with 50% Early Profit Target vs Holding to Expiration"
strategy: "naked_put"
related_strategies: []
category: "hypotheses"
primary_domain: "03_exit_and_rolling"
secondary_domains: ["01_setup_and_legs"]
supporting_runs: [4, 5, 6]
contradicting_runs: []
tested_scope: "SPX 2021-2024, DTE 45, Delta 0.16"
key_finding: "Closing at 50% profit captures bulk of theta decay while cutting gamma tail exposure in the final 14 DTE."
failure_reason: null
untested_blindspots:
  - "DTE <= 14 where fixed slippage (0.05) consumes higher % of credit"
  - "2020 COVID liquidity shock"
open_questions:
  - "Does combining 50% TP with a 21 DTE time-exit further improve Sortino ratio?"
created_at: "2026-11-11"
updated_at: "2026-11-11"
---

# 45 DTE with 50% Early Profit Target vs Holding to Expiration

## Economic Rationale
Gamma risk accelerates non-linearly inside 14 DTE. Taking 50% profit recycles margin efficiency and avoids late-cycle gamma whipsaws.
