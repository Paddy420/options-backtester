---
id: "I001"
title: "Guardrail: Avoid 100% Stop-Loss on 30-45 DTE Short Puts"
strategy: "naked_put"
related_strategies: ["put_credit_spread"]
category: "insights"
primary_domain: "03_exit_and_rolling"
secondary_domains: ["05_regime_and_stress"]
insight_type: "GUARDRAIL"
derived_from: ["H001"]
supporting_runs_count: 3
tested_scope: "SPX 2020-2024, DTE 30-45"
boundary_conditions: "Do not use stop_loss_pct <= 1.0 on 30-45 DTE short puts without an IV regime filter."
created_at: "2026-11-11"
updated_at: "2026-11-11"
---

# Guardrail: Avoid 100% Stop-Loss on 30-45 DTE Short Puts

Derived from `H001`. Tight 1.0x credit stop-losses turn temporary mark-to-market IV expansions into realized losses.
