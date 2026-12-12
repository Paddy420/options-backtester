import os
import time
import logging
from datetime import date
from typing import List, Dict, Any, Optional, Tuple
import polars as pl
from pydantic import BaseModel, Field

from backtester.config import BacktestConfig
from backtester.engine import BacktestEngine
from backtester.metrics import calculate_portfolio_metrics, calculate_trade_metrics

logger = logging.getLogger(__name__)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resolve_relative_data_paths(
    index_file_path: Optional[str],
    options_dir: Optional[str],
    repo_root: str = REPO_ROOT,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolves relative `index_file_path` and `options_dir` against CWD or `repo_root`."""
    resolved_idx = index_file_path
    if resolved_idx and not os.path.isabs(resolved_idx):
        cand_cwd = os.path.abspath(resolved_idx)
        cand_repo = os.path.join(repo_root, resolved_idx)
        if os.path.exists(cand_repo):
            resolved_idx = cand_repo
        elif os.path.exists(cand_cwd):
            resolved_idx = cand_cwd
        else:
            resolved_idx = cand_repo

    resolved_opt = options_dir
    if resolved_opt and not os.path.isabs(resolved_opt):
        cand_cwd = os.path.abspath(resolved_opt)
        cand_repo = os.path.join(repo_root, resolved_opt)
        resolved_opt = cand_repo if os.path.exists(cand_repo) else cand_cwd

    return resolved_idx, resolved_opt


def ensure_index_ohlc_synced(
    config: BacktestConfig,
    data_service: Optional[Any] = None,
) -> None:
    """Auto-downloads index OHLC data from Yahoo Finance if the index file is missing or lacks high/low needed for ATR."""
    idx_path = config.index_file_path
    if not idx_path:
        return

    all_custom_rules = (
        list(config.entry_filters.custom_entry_rules)
        + list(config.exit_rules.custom_exit_rules)
    )
    for sub in getattr(config, "sub_strategies", []) or []:
        all_custom_rules.extend(sub.entry_filters.custom_entry_rules)
        all_custom_rules.extend(sub.exit_rules.custom_exit_rules)
        all_custom_rules.extend(sub.activation_rules or [])
    has_atr = any("atr(" in r.lower() for r in all_custom_rules)

    needs_sync = not os.path.exists(idx_path)
    if not needs_sync and has_atr and idx_path.lower().endswith(".parquet"):
        try:
            schema = pl.scan_parquet(idx_path).collect_schema()
            if "high" not in schema or "low" not in schema:
                needs_sync = True
        except Exception:
            needs_sync = True

    if needs_sync:
        symbol = getattr(config, "symbol", "SPX") or "SPX"
        logger.info(f"Auto-syncing OHLC index data for {symbol} to {idx_path}...")
        try:
            if data_service is None:
                from backtester.data_service import DataService
                data_service = DataService()
            data_service.download_index_from_yahoo(symbol, start_date="2010-01-01")
        except Exception as sync_err:
            logger.warning(f"Failed to auto-sync index data for {symbol}: {sync_err}")


def _compute_sub_strategy_metrics(engine: BacktestEngine, closed_trades: List[Any]) -> Dict[str, Dict[str, Any]]:
    """Computes per-sub-strategy trade & PnL breakdown by reusing `calculate_trade_metrics`."""
    breakdown: Dict[str, Dict[str, Any]] = {}
    for sub in getattr(engine, "sub_runtimes", []) or []:
        sub_trades = [t for t in closed_trades if getattr(t, "strategy_id", "main") == sub.id]
        tm = calculate_trade_metrics(sub_trades)
        total_pnl = round(sum(t.get_m2m_pnl() for t in sub_trades), 2)
        breakdown[sub.id] = {
            "id": sub.id,
            "name": sub.name,
            "allocation_pct": sub.cfg.allocation_pct,
            "activation_rules": list(sub.cfg.activation_rules or []),
            "force_exit_on_deactivate": bool(sub.cfg.force_exit_on_deactivate),
            "total_pnl": total_pnl,
            **tm,
        }
    return breakdown


def execute_backtest_with_metrics(
    config: BacktestConfig,
) -> Tuple[List[Dict[str, Any]], List[Any], Dict[str, Any]]:
    """
    Runs `BacktestEngine(config)` and returns `(daily_records, closed_trades, normalized_metrics)`.
    Includes `execution_time_seconds`, `cagr`, `win_rate` (0.0-1.0 ratio), and `sub_strategy_metrics`.
    """
    start_time = time.time()
    engine = BacktestEngine(config)
    daily_records, closed_trades = engine.run()
    execution_time = round(time.time() - start_time, 2)

    if not daily_records:
        return [], closed_trades, {}

    p_metrics = calculate_portfolio_metrics(
        daily_records,
        config.initial_capital,
        config.sharpe_frequency,
        config.max_margin_usage_pct,
        symbol=getattr(config, "symbol", "SPX") or "SPX",
    )
    t_metrics = calculate_trade_metrics(closed_trades)
    sub_metrics = _compute_sub_strategy_metrics(engine, closed_trades)
    reb_summary = engine.get_rebalance_summary() if hasattr(engine, "get_rebalance_summary") else None
    reb_events = [
        {**ev, "date": str(ev["date"])}
        for ev in getattr(engine, "rebalance_events", [])
    ]
    metrics = {
        **p_metrics,
        **t_metrics,
        "execution_time_seconds": execution_time,
        "sub_strategy_metrics": sub_metrics,
    }
    if reb_summary is not None:
        metrics["rebalance_summary"] = reb_summary
        metrics["rebalance_events"] = reb_events
    if "cagr" not in metrics and "annualized_return_pct" in metrics:
        metrics["cagr"] = metrics["annualized_return_pct"]
    if "win_rate" not in metrics:
        metrics["win_rate"] = (metrics.get("win_rate_pct", 0.0) / 100.0) if "win_rate_pct" in metrics else 0.0
    return daily_records, closed_trades, metrics


# --- Serializable Output Models ---

class LegResult(BaseModel):
    action: str
    option_type: str
    strike: Optional[float] = None
    expire_date: Optional[date] = None
    entry_price: float
    exit_price: Optional[float] = None
    contracts: int
    delta: float
    gamma: float
    theta: float
    vega: float
    implied_volatility: float

class TradeResult(BaseModel):
    id: str
    entry_date: date
    exit_date: Optional[date] = None
    status: str
    initial_net_premium: float
    exit_reason: Optional[str] = None
    pnl: float
    legs: List[LegResult]
    allocation_exceeded: bool = False
    rolled_from: Optional[str] = None
    rolled_to: Optional[str] = None
    strategy_id: str = "main"
    strategy_name: str = "Main"

class DailyRecord(BaseModel):
    date: date
    cash: float
    equity: float
    unrealized_pnl: float
    realized_pnl: float
    net_delta: float
    net_gamma: float
    net_theta: float
    net_vega: float
    active_trades_count: int
    total_margin: float = 0.0
    margin_utilization_pct: float = 0.0
    underlying_last: Optional[float] = None
    underlying_equity: Optional[float] = None
    rfr: float = 0.0

class PortfolioMetrics(BaseModel):
    initial_capital: float
    final_equity: float
    total_return_pct: float
    annualized_return_pct: float
    annualized_volatility_pct: float
    sharpe_ratio: float
    sortino_ratio: float = 0.0
    max_drawdown_pct: float
    trading_days: int
    return_on_capital_at_risk_pct: float
    sharpe_ratio_on_capital_at_risk: float
    max_drawdown_on_capital_at_risk_pct: float
    benchmark: Optional[Dict[str, Any]] = None
    benchmark_cagr: Optional[float] = None
    benchmark_total_return_pct: Optional[float] = None
    benchmark_max_drawdown_pct: Optional[float] = None
    benchmark_sharpe_ratio: Optional[float] = None

class TradeMetrics(BaseModel):
    total_trades: int
    win_rate_pct: float
    wins: int
    losses: int
    average_trade_pnl: float
    profit_factor: float
    average_hold_days: float

class RebalanceEvent(BaseModel):
    date: date
    trigger: str
    strategy_id: str
    strategy_name: str
    trade_id: str
    asset_type: str
    action: str
    units_before: int
    units_after: int
    delta_units: int
    realized_pnl: float
    cash_flow: float
    slippage_cost: float
    turnover: float
    drift_before_pct: float
    drift_after_pct: float


class RebalanceSummary(BaseModel):
    total_events: int
    rebalance_days: int
    trim_count: int
    top_up_count: int
    total_turnover: float
    total_slippage_cost: float
    total_realized_pnl: float


class BacktestResult(BaseModel):
    metrics: PortfolioMetrics
    trade_metrics: TradeMetrics
    daily_records: List[DailyRecord]
    trades: List[TradeResult]
    sub_strategy_metrics: Optional[Dict[str, Dict[str, Any]]] = None
    rebalance_events: List[RebalanceEvent] = Field(default_factory=list)
    rebalance_summary: Optional[RebalanceSummary] = None

# --- API Service Function ---

def run_backtest_service(config_dict: Dict[str, Any]) -> BacktestResult:
    """
    Programmatic entrypoint to validate configuration, run the options backtester,
    calculate performance metrics, and return a JSON-serializable BacktestResult.
    """
    # 1. Parse and validate config
    config = BacktestConfig.model_validate(config_dict)
    
    # 2. Run Backtest
    engine = BacktestEngine(config)
    daily_records, closed_trades = engine.run()
    
    # 3. Calculate Metrics
    port_metrics_dict = calculate_portfolio_metrics(
        daily_records, 
        config.initial_capital, 
        config.sharpe_frequency,
        max_margin_usage_pct=config.max_margin_usage_pct,
        symbol=getattr(config, "symbol", "SPX") or "SPX",
    )
    trade_metrics_dict = calculate_trade_metrics(closed_trades)
    sub_metrics_dict = _compute_sub_strategy_metrics(engine, closed_trades)
    
    # 4. Map outputs to Pydantic schemas
    daily_records_models = [DailyRecord(**r) for r in daily_records]
    
    trades_models = []
    all_trades = closed_trades + engine.portfolio.active_trades
    for t in all_trades:
        legs_models = [
            LegResult(
                action=leg.action,
                option_type=leg.option_type,
                strike=leg.strike,
                expire_date=leg.expire_date,
                entry_price=leg.entry_price,
                exit_price=leg.exit_price,
                contracts=leg.contracts,
                delta=leg.delta,
                gamma=leg.gamma,
                theta=leg.theta,
                vega=leg.vega,
                implied_volatility=leg.implied_volatility
            )
            for leg in t.legs
        ]
        
        trades_models.append(
            TradeResult(
                id=t.id,
                entry_date=t.entry_date,
                exit_date=t.exit_date,
                status=t.status,
                initial_net_premium=t.initial_net_premium,
                exit_reason=t.exit_reason,
                pnl=t.get_m2m_pnl(),
                legs=legs_models,
                allocation_exceeded=getattr(t, "allocation_exceeded", False),
                rolled_from=getattr(t, "rolled_from", None),
                rolled_to=getattr(t, "rolled_to", None),
                strategy_id=getattr(t, "strategy_id", "main"),
                strategy_name=getattr(t, "strategy_name", "Main"),
            )
        )
        
    reb_events_models = [RebalanceEvent(**ev) for ev in getattr(engine, "rebalance_events", [])]
    reb_summary_raw = engine.get_rebalance_summary() if hasattr(engine, "get_rebalance_summary") else None
    reb_summary_model = RebalanceSummary(**reb_summary_raw) if reb_summary_raw is not None else None

    return BacktestResult(
        metrics=PortfolioMetrics(**port_metrics_dict),
        trade_metrics=TradeMetrics(**trade_metrics_dict),
        daily_records=daily_records_models,
        trades=trades_models,
        sub_strategy_metrics=sub_metrics_dict,
        rebalance_events=reb_events_models,
        rebalance_summary=reb_summary_model,
    )
