from typing import List, Dict, Any
import polars as pl
import numpy as np

def calculate_portfolio_metrics(daily_records: List[Dict[str, Any]], initial_capital: float, sharpe_frequency: str = "DAILY", max_margin_usage_pct: float = 1.0) -> Dict[str, Any]:
    """
    Computes portfolio-level performance metrics from daily backtest records.
    """
    if not daily_records:
        return {}
        
    df = pl.DataFrame(daily_records, infer_schema_length=None)
    
    # 1. Equity Curve & Returns
    final_equity = df["equity"].tail(1)[0]
    total_return = (final_equity - initial_capital) / initial_capital
    
    # Identify date column
    date_col = None
    for col in ["date", "quote_date", "Date", "QUOTE_DATE"]:
        if col in df.columns:
            date_col = col
            break
            
    if date_col and df.schema[date_col] not in (pl.Date,):
        df = df.with_columns(pl.col(date_col).cast(pl.Date))
        
    # Calculate daily returns for standardized annualized volatility
    df_daily = df.with_columns(
        pl.col("equity").pct_change().alias("daily_return")
    )
    daily_rets = df_daily["daily_return"].drop_nulls().to_numpy()
    daily_vol = np.std(daily_rets, ddof=1) if len(daily_rets) > 1 else 0.0
    ann_vol = daily_vol * np.sqrt(252)
    
    # Calculate peak margin (capital at risk) - kept as informational metric
    peak_margin = df["total_margin"].max() if "total_margin" in df.columns else 0.0
    
    # Resample and calculate Sharpe & Sortino based on frequency (using excess returns)
    sharpe = 0.0
    sortino = 0.0
    sharpe_car = 0.0
    if len(df) > 1:
        if "rfr" not in df.columns:
            df = df.with_columns(pl.lit(0.0).alias("rfr"))
            
        freq = sharpe_frequency.upper()
        if freq == "WEEKLY" and date_col:
            df_resampled = df.with_columns(
                pl.col(date_col).dt.year().alias("year"),
                pl.col(date_col).dt.week().alias("week")
            ).group_by(["year", "week"]).last().sort(date_col)
            
            df_resampled = df_resampled.with_columns(
                pl.col("equity").pct_change().alias("return")
            )
            df_resampled = df_resampled.with_columns(
                (pl.col("return") / max_margin_usage_pct).alias("return_car") if max_margin_usage_pct > 0.0 else pl.lit(0.0).alias("return_car")
            )
            rets = df_resampled["return"].drop_nulls().to_numpy()
            rets_car = df_resampled["return_car"].drop_nulls().to_numpy()
            rfrs = df_resampled["rfr"].drop_nulls().to_numpy()
            if len(rets) > 1:
                excess_rets = rets - (rfrs[1:] / 52.0)
                mean_excess = np.mean(excess_rets)
                vol_excess = np.std(excess_rets, ddof=1)
                sharpe = (mean_excess / vol_excess * np.sqrt(52)) if vol_excess > 0 else 0.0
                downside_diff = np.minimum(0.0, excess_rets)
                downside_dev = np.sqrt(np.mean(downside_diff ** 2))
                sortino = (mean_excess / downside_dev * np.sqrt(52)) if downside_dev > 0 else 0.0
                
            if len(rets_car) > 1 and max_margin_usage_pct > 0.0:
                excess_rets_car = rets_car - (rfrs[1:] / 52.0)
                mean_excess_car = np.mean(excess_rets_car)
                vol_excess_car = np.std(excess_rets_car, ddof=1)
                sharpe_car = (mean_excess_car / vol_excess_car * np.sqrt(52)) if vol_excess_car > 0 else 0.0
        elif freq == "MONTHLY" and date_col:
            df_resampled = df.with_columns(
                pl.col(date_col).dt.year().alias("year"),
                pl.col(date_col).dt.month().alias("month")
            ).group_by(["year", "month"]).last().sort(date_col)
            
            df_resampled = df_resampled.with_columns(
                pl.col("equity").pct_change().alias("return")
            )
            df_resampled = df_resampled.with_columns(
                (pl.col("return") / max_margin_usage_pct).alias("return_car") if max_margin_usage_pct > 0.0 else pl.lit(0.0).alias("return_car")
            )
            rets = df_resampled["return"].drop_nulls().to_numpy()
            rets_car = df_resampled["return_car"].drop_nulls().to_numpy()
            rfrs = df_resampled["rfr"].drop_nulls().to_numpy()
            if len(rets) > 1:
                excess_rets = rets - (rfrs[1:] / 12.0)
                mean_excess = np.mean(excess_rets)
                vol_excess = np.std(excess_rets, ddof=1)
                sharpe = (mean_excess / vol_excess * np.sqrt(12)) if vol_excess > 0 else 0.0
                downside_diff = np.minimum(0.0, excess_rets)
                downside_dev = np.sqrt(np.mean(downside_diff ** 2))
                sortino = (mean_excess / downside_dev * np.sqrt(12)) if downside_dev > 0 else 0.0
                
            if len(rets_car) > 1 and max_margin_usage_pct > 0.0:
                excess_rets_car = rets_car - (rfrs[1:] / 12.0)
                mean_excess_car = np.mean(excess_rets_car)
                vol_excess_car = np.std(excess_rets_car, ddof=1)
                sharpe_car = (mean_excess_car / vol_excess_car * np.sqrt(12)) if vol_excess_car > 0 else 0.0
        else:  # DAILY (Default)
            rfrs = df["rfr"].drop_nulls().to_numpy()
            if len(daily_rets) > 1:
                excess_rets = daily_rets - (rfrs[1:] / 252.0)
                mean_excess = np.mean(excess_rets)
                vol_excess = np.std(excess_rets, ddof=1)
                sharpe = (mean_excess / vol_excess * np.sqrt(252)) if vol_excess > 0 else 0.0
                downside_diff = np.minimum(0.0, excess_rets)
                downside_dev = np.sqrt(np.mean(downside_diff ** 2))
                sortino = (mean_excess / downside_dev * np.sqrt(252)) if downside_dev > 0 else 0.0
                
            if max_margin_usage_pct > 0.0:
                df_daily_car = df_daily.with_columns(
                    (pl.col("daily_return") / max_margin_usage_pct).alias("daily_return_car")
                )
                daily_rets_car = df_daily_car["daily_return_car"].drop_nulls().to_numpy()
                if len(daily_rets_car) > 1:
                    excess_rets_car = daily_rets_car - (rfrs[1:] / 252.0)
                    mean_excess_car = np.mean(excess_rets_car)
                    vol_excess_car = np.std(excess_rets_car, ddof=1)
                    sharpe_car = (mean_excess_car / vol_excess_car * np.sqrt(252)) if vol_excess_car > 0 else 0.0
    else:
        ann_vol = 0.0
        sharpe = 0.0
        sortino = 0.0
        sharpe_car = 0.0
        
    # 2. Drawdown Calculation
    df = df.with_columns(
        pl.col("equity").cum_max().alias("peak")
    )
    df = df.with_columns(
        ((pl.col("equity") - pl.col("peak")) / pl.col("peak")).alias("drawdown"),
        (pl.col("equity") - pl.col("peak")).alias("drawdown_usd")
    )
    max_dd = df["drawdown"].min() or 0.0
    
    # Drawdown relative to capital at risk
    max_dd_car = 0.0
    if max_margin_usage_pct > 0.0:
        max_dd_car = max_dd / max_margin_usage_pct
        if max_dd_car is None:
            max_dd_car = 0.0
            
    # Return on Capital at Risk
    return_on_car = 0.0
    if max_margin_usage_pct > 0.0:
        return_on_car = total_return / max_margin_usage_pct
        
    # Calculate number of trading days
    trading_days = df.height
    ann_return = ((final_equity / initial_capital) ** (252.0 / trading_days) - 1.0) if trading_days > 0 else 0.0

    return {
        "initial_capital": initial_capital,
        "final_equity": final_equity,
        "total_return_pct": total_return * 100.0,
        "annualized_return_pct": ann_return * 100.0,
        "cagr": ann_return * 100.0,
        "annualized_volatility_pct": ann_vol * 100.0,
        "sharpe_ratio": float(sharpe),
        "sortino_ratio": float(sortino),
        "max_drawdown_pct": max_dd * 100.0,
        "trading_days": trading_days,
        "return_on_capital_at_risk_pct": return_on_car * 100.0,
        "sharpe_ratio_on_capital_at_risk": sharpe_car,
        "max_drawdown_on_capital_at_risk_pct": max_dd_car * 100.0
    }

def calculate_trade_metrics(closed_trades: List[Any]) -> Dict[str, Any]:
    """
    Computes trade-level performance metrics from closed trades.
    """
    if not closed_trades:
        return {
            "total_trades": 0,
            "win_rate": 0.0,
            "win_rate_pct": 0.0,
            "wins": 0,
            "losses": 0,
            "average_trade_pnl": 0.0,
            "profit_factor": 0.0,
            "average_hold_days": 0.0
        }
        
    pnls = [t.get_m2m_pnl() for t in closed_trades]
    hold_times = [(t.exit_date - t.entry_date).days for t in closed_trades]
    
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    
    total_trades = len(closed_trades)
    win_rate = (len(wins) / total_trades) if total_trades > 0 else 0.0
    
    avg_pnl = np.mean(pnls) if pnls else 0.0
    
    sum_wins = sum(wins)
    sum_losses = abs(sum(losses))
    profit_factor = (sum_wins / sum_losses) if sum_losses > 0 else float('inf') if sum_wins > 0 else 1.0
    
    avg_hold = np.mean(hold_times) if hold_times else 0.0
    
    return {
        "total_trades": total_trades,
        "win_rate": float(win_rate),
        "win_rate_pct": float(win_rate * 100.0),
        "wins": len(wins),
        "losses": len(losses),
        "average_trade_pnl": float(avg_pnl),
        "profit_factor": float(profit_factor),
        "average_hold_days": float(avg_hold)
    }
