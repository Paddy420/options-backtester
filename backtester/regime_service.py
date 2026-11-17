"""
Shared service for extracting, caching, and on-demand backtesting of
regime breakdowns (VIX, SMA200, active-days) and custom regime queries.
"""

import json
import logging
from typing import Any, Dict, List, Optional

from backtester.api import execute_backtest_with_metrics
from backtester.config import BacktestConfig
from backtester.experiment_store import ExperimentStore
from backtester.metrics import (
    calculate_benchmark_metrics,
    compact_daily_series,
    evaluate_custom_regime_on_series,
)

logger = logging.getLogger(__name__)


def extract_regime_summary(benchmark_metrics: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Extracts the regime-relevant sections from benchmark_metrics."""
    if not isinstance(benchmark_metrics, dict):
        return {}
    out: Dict[str, Any] = {}
    if benchmark_metrics.get("active_days_benchmark"):
        out["active_days_benchmark"] = benchmark_metrics["active_days_benchmark"]
    if benchmark_metrics.get("vix_regime_breakdown"):
        out["vix_regime_breakdown"] = benchmark_metrics["vix_regime_breakdown"]
    if benchmark_metrics.get("trend_regime_breakdown"):
        out["trend_regime_breakdown"] = benchmark_metrics["trend_regime_breakdown"]
    return out


def cache_run_regime_from_backtest(
    exp_store: ExperimentStore,
    run_id: int,
    daily_records: List[Dict[str, Any]],
    benchmark_metrics: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Saves regime summary and compact daily series for a completed backtest."""
    summary = extract_regime_summary(benchmark_metrics)
    series = compact_daily_series(daily_records)
    try:
        exp_store.save_run_regime_cache(run_id=run_id, regime_summary=summary, daily_series=series)
    except Exception as exc:
        logger.warning(f"Failed to save regime cache for run #{run_id}: {exc}")
    return {"run_id": int(run_id), "regime_summary": summary, "daily_series": series}


def ensure_run_regime_cached(
    exp_store: ExperimentStore,
    run_id: int,
    include_series: bool = False,
) -> Dict[str, Any]:
    """
    Returns cached regime_summary (and daily_series if requested) for run_id.
    If missing in SQLite, loads the run's config_json, executes the backtest once,
    computes benchmark/regime metrics, and caches the result.
    """
    cached = exp_store.get_run_regime_cache(run_id, include_series=include_series)
    if cached and cached.get("regime_summary"):
        if not include_series or cached.get("daily_series"):
            return cached

    details = exp_store.get_run_details(run_id)
    if not details:
        return {"run_id": int(run_id), "error": f"Run #{run_id} not found."}

    cfg_raw = details.get("config_json")
    if isinstance(cfg_raw, str):
        try:
            cfg_dict = json.loads(cfg_raw)
        except Exception as exc:
            return {"run_id": int(run_id), "error": f"Invalid config JSON for Run #{run_id}: {exc}"}
    elif isinstance(cfg_raw, dict):
        cfg_dict = cfg_raw
    else:
        cfg_dict = details.get("config") or {}

    if not cfg_dict:
        return {"run_id": int(run_id), "error": f"No config found for Run #{run_id}."}

    try:
        cfg = BacktestConfig(**cfg_dict)
        daily_records, _closed_trades, metrics = execute_backtest_with_metrics(cfg)
        if not daily_records:
            return {"run_id": int(run_id), "error": f"Backtest produced no daily records for Run #{run_id}."}
        bm = calculate_benchmark_metrics(
            daily_records,
            cfg.initial_capital,
            cfg.sharpe_frequency,
            symbol=getattr(cfg, "symbol", "SPX") or "SPX",
            strategy_metrics=metrics,
        )
        res = cache_run_regime_from_backtest(exp_store, run_id, daily_records, bm)
        if not include_series:
            res.pop("daily_series", None)
        return res
    except Exception as exc:
        logger.warning(f"On-demand regime backtest failed for Run #{run_id}: {exc}")
        return {"run_id": int(run_id), "error": str(exc)}


def analyze_run_custom_regime(
    exp_store: ExperimentStore,
    run_id: int,
    condition: str = "vix < 15",
    mode: str = "hold",
) -> Dict[str, Any]:
    """
    Ensures daily_series is cached for run_id and evaluates an arbitrary
    rule_parser condition in 'hold' or 'entry' mode.
    """
    cached = ensure_run_regime_cached(exp_store, run_id, include_series=True)
    if cached.get("error"):
        return cached
    series = cached.get("daily_series") or []
    trades = exp_store.get_run_trade_summaries(run_id) if (mode or "hold").strip().lower() == "entry" else None
    result = evaluate_custom_regime_on_series(
        daily_series=series,
        condition=condition,
        trade_summaries=trades,
        mode=mode,
    )
    result["run_id"] = int(run_id)
    return result
