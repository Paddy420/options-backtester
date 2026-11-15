from datetime import date
from typing import List, Dict, Any, Optional
import copy
import logging

from backtester.config import BacktestConfig
from backtester.engine import BacktestEngine
from backtester.metrics import calculate_portfolio_metrics

logger = logging.getLogger(__name__)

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
    """

    def __init__(self, shock_periods: Optional[List[Dict[str, Any]]] = None):
        self.shock_periods = shock_periods or STANDARD_SHOCK_PERIODS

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

            # Create sliced config strictly coupled to the backtest's initial_capital
            cfg_dict = base_config.model_dump()
            cfg_dict["start_date"] = p_start
            cfg_dict["end_date"] = p_end
            cfg_dict["initial_capital"] = coupled_capital

            try:
                stress_cfg = BacktestConfig(**cfg_dict)
                period_policies = [copy.deepcopy(policy_prototype)] if policy_prototype is not None else None
                engine = BacktestEngine(stress_cfg, policies=period_policies)
                daily_records, closed_trades = engine.run()

                if not daily_records:
                    results.append({
                        "shock_name": shock_name,
                        "start_date": str(p_start),
                        "end_date": str(p_end),
                        "initial_capital": round(coupled_capital, 2),
                        "max_drawdown_pct": 0.0,
                        "return_pct": 0.0,
                        "trades_count": 0,
                        "status": "NO_DATA"
                    })
                    continue

                metrics = calculate_portfolio_metrics(
                    daily_records,
                    stress_cfg.initial_capital,
                    stress_cfg.sharpe_frequency,
                    stress_cfg.max_margin_usage_pct,
                )
                results.append({
                    "shock_name": shock_name,
                    "start_date": str(p_start),
                    "end_date": str(p_end),
                    "initial_capital": round(float(stress_cfg.initial_capital), 2),
                    "max_drawdown_pct": round(metrics.get("max_drawdown_pct", 0.0), 2),
                    "return_pct": round(metrics.get("total_return_pct", 0.0), 2),
                    "trades_count": len(closed_trades) + len(engine.portfolio.active_trades),
                    "status": "COMPLETED"
                })
            except Exception as e:
                logger.error(f"Error during stress test '{shock_name}': {e}")
                results.append({
                    "shock_name": shock_name,
                    "start_date": str(p_start),
                    "end_date": str(p_end),
                    "initial_capital": round(coupled_capital, 2),
                    "max_drawdown_pct": 0.0,
                    "return_pct": 0.0,
                    "trades_count": 0,
                    "status": f"ERROR: {e}"
                })

        return results
