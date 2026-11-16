from typing import List, Dict, Any, Optional
import polars as pl
import numpy as np

def _compute_masked_return_stats(
    daily_rets: np.ndarray,
    rfrs: np.ndarray,
    mask: np.ndarray,
) -> Dict[str, float]:
    """Computes compounded return, annualized CAGR, and Sharpe for a boolean mask of daily returns."""
    n = int(np.sum(mask))
    if n == 0 or len(daily_rets) == 0:
        return {"days": n, "return_pct": 0.0, "cagr": 0.0, "sharpe": 0.0}
    sel_rets = daily_rets[mask]
    compounded = float(np.prod(1.0 + sel_rets) - 1.0)
    cagr = ((1.0 + compounded) ** (252.0 / n) - 1.0) if (1.0 + compounded) > 0 else -1.0
    sharpe = 0.0
    if n > 1:
        sel_rfr = rfrs[mask]
        excess = sel_rets - (sel_rfr / 252.0)
        vol = float(np.std(excess, ddof=1))
        if vol > 0:
            sharpe = float(np.mean(excess) / vol * np.sqrt(252.0))
    return {
        "days": n,
        "return_pct": round(compounded * 100.0, 2),
        "cagr": round(float(cagr) * 100.0, 2),
        "sharpe": round(sharpe, 2),
    }


def calculate_benchmark_metrics(
    daily_records: List[Dict[str, Any]],
    initial_capital: float,
    sharpe_frequency: str = "DAILY",
    symbol: str = "SPX",
    strategy_metrics: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Computes Buy & Hold benchmark metrics for the underlying asset (e.g. SPX)
    over the exact same trading dates as the backtest.
    Also populates 'underlying_equity' in each daily record for plotting.
    """
    if not daily_records or initial_capital <= 0:
        return None

    # Search for first valid underlying price
    valid_entries = []
    for i, r in enumerate(daily_records):
        p = r.get("underlying_last")
        if p is None:
            p = r.get("underlying_price") or r.get("close")
        if p is not None and isinstance(p, (int, float)) and p > 0:
            valid_entries.append((i, float(p)))

    if not valid_entries:
        return None

    _, p0 = valid_entries[0]
    last_p = p0
    bnh_equities = []
    rfrs = []

    for r in daily_records:
        p = r.get("underlying_last")
        if p is None:
            p = r.get("underlying_price") or r.get("close")
        if p is not None and isinstance(p, (int, float)) and p > 0:
            last_p = float(p)
        bnh_eq = initial_capital * (last_p / p0)
        r["underlying_equity"] = round(bnh_eq, 2)
        bnh_equities.append(bnh_eq)
        rfrs.append(float(r.get("rfr") or 0.0))

    trading_days = len(bnh_equities)
    final_equity = bnh_equities[-1]
    total_return = (final_equity - initial_capital) / initial_capital
    ann_return = ((final_equity / initial_capital) ** (252.0 / trading_days) - 1.0) if (trading_days > 0 and final_equity > 0) else 0.0

    bnh_eq_arr = np.array(bnh_equities, dtype=float)
    if len(bnh_eq_arr) > 1:
        daily_rets = np.diff(bnh_eq_arr) / bnh_eq_arr[:-1]
        daily_vol = np.std(daily_rets, ddof=1) if len(daily_rets) > 1 else 0.0
        ann_vol = daily_vol * np.sqrt(252)
    else:
        daily_rets = np.array([], dtype=float)
        ann_vol = 0.0

    peaks = np.maximum.accumulate(bnh_eq_arr)
    drawdowns = np.where(peaks > 0, (bnh_eq_arr - peaks) / peaks, 0.0)
    max_dd = float(np.min(drawdowns)) if len(drawdowns) > 0 else 0.0

    sharpe = 0.0
    sortino = 0.0
    if len(daily_rets) > 1:
        rfr_arr = np.array(rfrs[1:], dtype=float)
        excess_rets = daily_rets - (rfr_arr / 252.0)
        mean_excess = np.mean(excess_rets)
        vol_excess = np.std(excess_rets, ddof=1)
        sharpe = float(mean_excess / vol_excess * np.sqrt(252)) if vol_excess > 0 else 0.0
        downside = np.minimum(0.0, excess_rets)
        downside_dev = np.sqrt(np.mean(downside ** 2))
        sortino = float(mean_excess / downside_dev * np.sqrt(252)) if downside_dev > 0 else 0.0

    benchmark_dict = {
        "symbol": symbol,
        "initial_capital": float(initial_capital),
        "final_equity": round(float(final_equity), 2),
        "total_return_pct": round(float(total_return * 100.0), 2),
        "annualized_return_pct": round(float(ann_return * 100.0), 2),
        "cagr": round(float(ann_return * 100.0), 2),
        "annualized_volatility_pct": round(float(ann_vol * 100.0), 2),
        "sharpe_ratio": round(float(sharpe), 2),
        "sortino_ratio": round(float(sortino), 2),
        "max_drawdown_pct": round(float(max_dd * 100.0), 2),
        "start_price": round(float(p0), 2),
        "end_price": round(float(last_p), 2),
        "trading_days": int(trading_days),
    }

    if strategy_metrics:
        strat_cagr = strategy_metrics.get("cagr", 0.0)
        strat_tot = strategy_metrics.get("total_return_pct", 0.0)
        strat_sharpe = strategy_metrics.get("sharpe_ratio", 0.0)
        strat_max_dd = strategy_metrics.get("max_drawdown_pct", 0.0)
        strat_sortino = strategy_metrics.get("sortino_ratio", 0.0)
        strat_vol = strategy_metrics.get("annualized_volatility_pct", 0.0)

        benchmark_dict["alpha_cagr"] = round(float(strat_cagr - benchmark_dict["cagr"]), 2)
        benchmark_dict["alpha_total_return"] = round(float(strat_tot - benchmark_dict["total_return_pct"]), 2)
        benchmark_dict["sharpe_delta"] = round(float(strat_sharpe - benchmark_dict["sharpe_ratio"]), 2)
        benchmark_dict["sortino_delta"] = round(float(strat_sortino - benchmark_dict["sortino_ratio"]), 2)
        benchmark_dict["max_drawdown_delta"] = round(float(strat_max_dd - benchmark_dict["max_drawdown_pct"]), 2)
        benchmark_dict["volatility_delta"] = round(float(strat_vol - benchmark_dict["annualized_volatility_pct"]), 2)

    # Regime- & Exposure-Aware Benchmarking (active days + VIX regime segmentation)
    if len(daily_rets) > 0:
        rfr_ret_arr = np.array(rfrs[1:], dtype=float)
        strat_equities = [float(r.get("equity") or initial_capital) for r in daily_records]
        strat_eq_arr = np.array(strat_equities, dtype=float)
        if len(strat_eq_arr) > 1:
            strat_rets = np.where(strat_eq_arr[:-1] > 0, np.diff(strat_eq_arr) / strat_eq_arr[:-1], 0.0)
        else:
            strat_rets = np.zeros_like(daily_rets)

        active_flags = np.array([(r.get("active_trades_count") or 0) > 0 for r in daily_records], dtype=bool)
        active_ret_mask = active_flags[1:]
        active_days_count = int(np.sum(active_flags))
        if active_days_count > 0 and np.any(active_ret_mask):
            bnh_active = _compute_masked_return_stats(daily_rets, rfr_ret_arr, active_ret_mask)
            strat_active = _compute_masked_return_stats(strat_rets, rfr_ret_arr, active_ret_mask)
            benchmark_dict["active_days_benchmark"] = {
                "active_days": active_days_count,
                "time_in_market_pct": round(active_days_count / trading_days * 100.0, 2),
                "benchmark_return_pct": bnh_active["return_pct"],
                "benchmark_cagr_while_invested": bnh_active["cagr"],
                "benchmark_sharpe_while_invested": bnh_active["sharpe"],
                "strategy_return_pct_while_invested": strat_active["return_pct"],
                "strategy_cagr_while_invested": strat_active["cagr"],
                "strategy_sharpe_while_invested": strat_active["sharpe"],
                "alpha_while_invested_pct": round(strat_active["return_pct"] - bnh_active["return_pct"], 2),
            }

        vix_vals = [r.get("vix") for r in daily_records]
        if any(v is not None for v in vix_vals):
            vix_ret_arr = np.array([float(v) if v is not None else np.nan for v in vix_vals[1:]], dtype=float)
            vix_all_arr = np.array([float(v) if v is not None else np.nan for v in vix_vals], dtype=float)
            buckets = [
                ("vix_lt_15", (vix_all_arr < 15.0), (vix_ret_arr < 15.0)),
                ("vix_15_25", (vix_all_arr >= 15.0) & (vix_all_arr < 25.0), (vix_ret_arr >= 15.0) & (vix_ret_arr < 25.0)),
                ("vix_gte_25", (vix_all_arr >= 25.0), (vix_ret_arr >= 25.0)),
            ]
            vix_breakdown: Dict[str, Any] = {}
            for label, day_mask, ret_mask in buckets:
                day_count = int(np.sum(day_mask))
                if day_count == 0:
                    continue
                bucket_active = int(np.sum(active_flags & day_mask))
                bnh_seg = _compute_masked_return_stats(daily_rets, rfr_ret_arr, ret_mask)
                strat_seg = _compute_masked_return_stats(strat_rets, rfr_ret_arr, ret_mask)
                vix_breakdown[label] = {
                    "days": day_count,
                    "pct_of_period": round(day_count / trading_days * 100.0, 2),
                    "strategy_active_days": bucket_active,
                    "strategy_time_in_market_pct": round(bucket_active / day_count * 100.0, 2),
                    "strategy_return_pct": strat_seg["return_pct"],
                    "strategy_sharpe": strat_seg["sharpe"],
                    "benchmark_return_pct": bnh_seg["return_pct"],
                    "benchmark_sharpe": bnh_seg["sharpe"],
                }
            if vix_breakdown:
                benchmark_dict["vix_regime_breakdown"] = vix_breakdown

    return benchmark_dict

def calculate_portfolio_metrics(daily_records: List[Dict[str, Any]], initial_capital: float, sharpe_frequency: str = "DAILY", max_margin_usage_pct: float = 1.0, symbol: str = "SPX") -> Dict[str, Any]:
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

    benchmark = calculate_benchmark_metrics(
        daily_records,
        initial_capital,
        sharpe_frequency=sharpe_frequency,
        symbol=symbol,
        strategy_metrics={
            "cagr": ann_return * 100.0,
            "total_return_pct": total_return * 100.0,
            "sharpe_ratio": float(sharpe),
            "sortino_ratio": float(sortino),
            "max_drawdown_pct": max_dd * 100.0,
            "annualized_volatility_pct": ann_vol * 100.0,
        }
    )

    active_days_count = sum(1 for r in daily_records if (r.get("active_trades_count") or 0) > 0)
    time_in_market_pct = round(active_days_count / trading_days * 100.0, 2) if trading_days > 0 else 0.0
    margin_utils = [float(r.get("margin_utilization_pct") or 0.0) for r in daily_records]
    avg_margin_util = round(sum(margin_utils) / len(margin_utils), 2) if margin_utils else 0.0

    metrics_res = {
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
        "active_days": active_days_count,
        "time_in_market_pct": time_in_market_pct,
        "avg_margin_utilization_pct": avg_margin_util,
        "return_on_capital_at_risk_pct": return_on_car * 100.0,
        "sharpe_ratio_on_capital_at_risk": sharpe_car,
        "max_drawdown_on_capital_at_risk_pct": max_dd_car * 100.0
    }
    if benchmark:
        metrics_res["benchmark"] = benchmark
        metrics_res["benchmark_cagr"] = benchmark.get("cagr", 0.0)
        metrics_res["benchmark_total_return_pct"] = benchmark.get("total_return_pct", 0.0)
        metrics_res["benchmark_max_drawdown_pct"] = benchmark.get("max_drawdown_pct", 0.0)
        metrics_res["benchmark_sharpe_ratio"] = benchmark.get("sharpe_ratio", 0.0)

    return metrics_res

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
