from datetime import date
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field

from backtester.config import BacktestConfig
from backtester.engine import BacktestEngine
from backtester.metrics import calculate_portfolio_metrics, calculate_trade_metrics

# --- Serializable Output Models ---

class LegResult(BaseModel):
    action: str
    option_type: str
    strike: float
    expire_date: date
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

class TradeMetrics(BaseModel):
    total_trades: int
    win_rate_pct: float
    wins: int
    losses: int
    average_trade_pnl: float
    profit_factor: float
    average_hold_days: float

class BacktestResult(BaseModel):
    metrics: PortfolioMetrics
    trade_metrics: TradeMetrics
    daily_records: List[DailyRecord]
    trades: List[TradeResult]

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
        max_margin_usage_pct=config.max_margin_usage_pct
    )
    trade_metrics_dict = calculate_trade_metrics(closed_trades)
    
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
                rolled_to=getattr(t, "rolled_to", None)
            )
        )
        
    return BacktestResult(
        metrics=PortfolioMetrics(**port_metrics_dict),
        trade_metrics=TradeMetrics(**trade_metrics_dict),
        daily_records=daily_records_models,
        trades=trades_models
    )
