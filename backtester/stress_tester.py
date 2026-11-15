from datetime import date, timedelta
from typing import List, Dict, Any, Optional
import copy
import gc
import logging

from backtester.config import BacktestConfig
from backtester.engine import BacktestEngine
from backtester.metrics import calculate_portfolio_metrics

logger = logging.getLogger(__name__)

DEFAULT_WARMUP_DAYS = 45

# Standard historical shock benchmarks for options trading
STANDARD_SHOCK_PERIODS = [
    {
        "shock_name": "Volmageddon 2018",
        "start_date": date(2018, 1, 26),
        "end_date": date(2018, 3, 2),
        "description": "Historic volatility spike (VIX jumped from 11 to 50+ in days)."
    },
    {
        "shock_name": "COVID-19 Crash 2020",
        "start_date": date(2020, 2, 19),
        "end_date": date(2020, 4, 30),
        "description": "Fastest 35% market drop in modern history with high IV expansion."
    },
    {
        "shock_name": "Bear Market 2022",
        "start_date": date(2022, 1, 3),
        "end_date": date(2022, 10, 14),
        "description": "Persistent multi-month downtrend driven by aggressive Fed rate hikes."
    }
]

class ShockStressTester:
    """
    Evaluates candidate options strategies across historical stress regimes
    to measure tail-risk resilience, maximum drawdown, and recovery behavior.
    Uses a pre-shock warm-up period so the portfolio enters each shock window
    with realistic, already-invested positions while measuring return and drawdown
    strictly from the shock start date onward.
    """

    def __init__(
        self,
        shock_periods: Optional[List[Dict[str, Any]]] = None,
        warmup_days: int = DEFAULT_WARMUP_DAYS,
    ):
        self.shock_periods = shock_periods or STANDARD_SHOCK_PERIODS
        self.warmup_days = max(0, int(warmup_days))

    def evaluate_strategy(self, base_config: BacktestConfig, initial_capital: Optional[float] = None) -> List[Dict[str, Any]]:
        results = []
        coupled_capital = float(initial_capital if (initial_capital is not None and initial_capital > 0) else base_config.initial_capital)
        policy_prototype = None
        if getattr(base_config, "policy_code", None):
            from backtester.policies.sandbox import PreFlightValidator
            is_valid, _, instance = PreFlightValidator.validate(base_config.policy_code)
            if is_valid and instance is not None:
                policy_prototype = instance

        for period in self.shock_periods:
            shock_name = period["shock_name"]
            p_start = period["start_date"]
            p_end = period["end_date"]
            effective_warmup = max(0, int(period.get("warmup_days", self.warmup_days)))
            sim_start = p_start - timedelta(days=effective_warmup)

            # Create sliced config strictly coupled to the backtest's initial_capital,
            # starting early enough for warm-up so positions are already active before p_start.
            cfg_dict = base_config.model_dump()
            cfg_dict["start_date"] = sim_start
            cfg_dict["end_date"] = p_end
            cfg_dict["initial_capital"] = coupled_capital

            engine = None
            try:
                stress_cfg = BacktestConfig(**cfg_dict)
                period_policies = [copy.deepcopy(policy_prototype)] if policy_prototype is not None else None
                engine = BacktestEngine(stress_cfg, policies=period_policies)
                daily_records, closed_trades = engine.run()

                warmup_records = [r for r in daily_records if r["date"] < p_start]
                shock_records = [r for r in daily_records if r["date"] >= p_start]

                if not shock_records:
                    results.append({
                        "shock_name": shock_name,
                        "start_date": str(p_start),
                        "end_date": str(p_end),
                        "warmup_days": effective_warmup,
                        "initial_capital": round(coupled_capital, 2),
                        "max_drawdown_pct": 0.0,
                        "return_pct": 0.0,
                        "trades_count": 0,
                        "status": "NO_DATA"
                    })
                    continue

                shock_baseline_equity = (
                    float(warmup_records[-1]["equity"])
                    if warmup_records
                    else float(stress_cfg.initial_capital)
                )
                metrics = calculate_portfolio_metrics(
                    shock_records,
                    shock_baseline_equity,
                    stress_cfg.sharpe_frequency,
                    stress_cfg.max_margin_usage_pct,
                )

                # Anchor peak at pre-shock close so day-1 shock drops are captured accurately
                peak = shock_baseline_equity
                anchored_min_dd = 0.0
                for rec in shock_records:
                    eq = float(rec.get("equity", 0.0))
                    if eq > peak:
                        peak = eq
                    if peak > 0.0:
                        dd_pct = (eq - peak) / peak * 100.0
                        if dd_pct < anchored_min_dd:
                            anchored_min_dd = dd_pct
                max_dd_pct = min(float(metrics.get("max_drawdown_pct", 0.0)), anchored_min_dd)

                shock_closed_trades = [
                    t for t in closed_trades
                    if getattr(t, "exit_date", None) is None or t.exit_date >= p_start
                ]
                results.append({
                    "shock_name": shock_name,
                    "start_date": str(p_start),
                    "end_date": str(p_end),
                    "warmup_days": effective_warmup,
                    "initial_capital": round(float(stress_cfg.initial_capital), 2),
                    "max_drawdown_pct": round(max_dd_pct, 2),
                    "return_pct": round(metrics.get("total_return_pct", 0.0), 2),
                    "trades_count": len(shock_closed_trades) + len(engine.portfolio.active_trades),
                    "status": "COMPLETED"
                })
            except Exception as e:
                logger.error(f"Error during stress test '{shock_name}': {e}")
                results.append({
                    "shock_name": shock_name,
                    "start_date": str(p_start),
                    "end_date": str(p_end),
                    "warmup_days": effective_warmup,
                    "initial_capital": round(coupled_capital, 2),
                    "max_drawdown_pct": 0.0,
                    "return_pct": 0.0,
                    "trades_count": 0,
                    "status": f"ERROR: {e}"
                })
            finally:
                if engine is not None:
                    del engine
                gc.collect()

        return results
