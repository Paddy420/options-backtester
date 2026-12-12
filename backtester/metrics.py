from typing import List, Dict, Any, Optional
import polars as pl
import numpy as np

def _compute_masked_return_stats(
    daily_rets: np.ndarray,
    rfrs: np.ndarray,
    mask: np.ndarray,
) -> Dict[str, float]:
    """Computes compounded return, annualized CAGR, Sharpe, and regime-internal MaxDD for a boolean mask of daily returns."""
    n = int(np.sum(mask))
    if n == 0 or len(daily_rets) == 0:
        return {"days": n, "return_pct": 0.0, "cagr": 0.0, "sharpe": 0.0, "max_drawdown_pct": 0.0}
    sel_rets = daily_rets[mask]
    eq_curve = np.cumprod(1.0 + sel_rets)
    compounded = float(eq_curve[-1] - 1.0)
    cagr = ((1.0 + compounded) ** (252.0 / n) - 1.0) if (1.0 + compounded) > 0 else -1.0
    peaks = np.maximum.accumulate(np.insert(eq_curve, 0, 1.0))
    dds = np.where(peaks > 0, (np.insert(eq_curve, 0, 1.0) - peaks) / peaks, 0.0)
    max_dd = float(np.min(dds)) if len(dds) > 0 else 0.0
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
        "max_drawdown_pct": round(max_dd * 100.0, 2),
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
            # Use prior-close VIX (vix_vals[:-1]) to classify day t->t+1 return without 1-day lookahead bias
            vix_ret_arr = np.array([float(v) if v is not None else np.nan for v in vix_vals[:-1]], dtype=float)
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
                    "strategy_max_drawdown_pct": strat_seg["max_drawdown_pct"],
                    "benchmark_return_pct": bnh_seg["return_pct"],
                    "benchmark_sharpe": bnh_seg["sharpe"],
                }
            if vix_breakdown:
                benchmark_dict["vix_regime_breakdown"] = vix_breakdown

        # Trend Regime Breakdown (SPX / Underlying vs. SMA200)
        if len(bnh_equities) >= 200:
            prices_arr = np.array([
                float(r.get("underlying_last") or r.get("underlying_price") or r.get("close") or np.nan)
                for r in daily_records
            ], dtype=float)
            # Compute rolling 200-day SMA on valid prices
            sma200 = np.full(len(prices_arr), np.nan, dtype=float)
            if not np.any(np.isnan(prices_arr)):
                cumsum = np.cumsum(np.insert(prices_arr, 0, 0.0))
                sma200[199:] = (cumsum[200:] - cumsum[:-200]) / 200.0
            else:
                for idx in range(199, len(prices_arr)):
                    win = prices_arr[idx - 199:idx + 1]
                    if not np.any(np.isnan(win)):
                        sma200[idx] = float(np.mean(win))

            valid_sma = ~np.isnan(sma200) & ~np.isnan(prices_arr)
            if np.any(valid_sma):
                above_all = valid_sma & (prices_arr >= sma200)
                below_all = valid_sma & (prices_arr < sma200)
                trend_buckets = [
                    ("above_sma200", above_all, above_all[:-1]),
                    ("below_sma200", below_all, below_all[:-1]),
                ]
                trend_breakdown: Dict[str, Any] = {}
                valid_days_total = int(np.sum(valid_sma))
                for label, day_mask, ret_mask in trend_buckets:
                    day_count = int(np.sum(day_mask))
                    if day_count == 0:
                        continue
                    bucket_active = int(np.sum(active_flags & day_mask))
                    bnh_seg = _compute_masked_return_stats(daily_rets, rfr_ret_arr, ret_mask)
                    strat_seg = _compute_masked_return_stats(strat_rets, rfr_ret_arr, ret_mask)
                    trend_breakdown[label] = {
                        "days": day_count,
                        "pct_of_period": round(day_count / max(1, valid_days_total) * 100.0, 2),
                        "strategy_active_days": bucket_active,
                        "strategy_time_in_market_pct": round(bucket_active / day_count * 100.0, 2),
                        "strategy_return_pct": strat_seg["return_pct"],
                        "strategy_sharpe": strat_seg["sharpe"],
                        "strategy_max_drawdown_pct": strat_seg["max_drawdown_pct"],
                        "benchmark_return_pct": bnh_seg["return_pct"],
                        "benchmark_sharpe": bnh_seg["sharpe"],
                    }
                if trend_breakdown:
                    benchmark_dict["trend_regime_breakdown"] = trend_breakdown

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
    if trading_days > 0 and initial_capital > 0:
        if final_equity > 0:
            ann_return = (final_equity / initial_capital) ** (252.0 / trading_days) - 1.0
        else:
            ann_return = -1.0
    else:
        ann_return = 0.0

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


def compact_daily_series(daily_records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Converts full daily_records into a compact serializable list for SQLite regime caching:
    d=date, eq=equity, u=underlying_last, v=vix, v3=vix3m, r=rfr, a=active_trades_count.
    """
    out: List[Dict[str, Any]] = []
    for r in daily_records or []:
        d_val = r.get("date")
        d_str = d_val.isoformat() if hasattr(d_val, "isoformat") else str(d_val or "")
        u_val = r.get("underlying_last")
        if u_val is None:
            u_val = r.get("underlying_price") or r.get("close")
        v_val = r.get("vix")
        v3_val = r.get("vix3m")
        row_obj = {
            "d": d_str[:10],
            "eq": round(float(r.get("equity") or 0.0), 2),
            "u": round(float(u_val), 2) if u_val is not None else None,
            "v": round(float(v_val), 2) if v_val is not None else None,
            "r": round(float(r.get("rfr") or 0.0), 5),
            "a": int(r.get("active_trades_count") or 0),
        }
        if v3_val is not None:
            row_obj["v3"] = round(float(v3_val), 2)
        out.append(row_obj)
    return out


def _rolling_sma(arr: np.ndarray, window: int) -> np.ndarray:
    res = np.full(len(arr), np.nan, dtype=float)
    w = max(1, int(window))
    if len(arr) < w:
        return res
    for i in range(w - 1, len(arr)):
        sl = arr[i - w + 1:i + 1]
        if not np.any(np.isnan(sl)):
            res[i] = float(np.mean(sl))
    return res


def _rolling_ema(arr: np.ndarray, window: int) -> np.ndarray:
    res = np.full(len(arr), np.nan, dtype=float)
    w = max(1, int(window))
    alpha = 2.0 / (w + 1.0)
    prev = np.nan
    for i, val in enumerate(arr):
        if np.isnan(val):
            continue
        if np.isnan(prev):
            prev = float(val)
        else:
            prev = alpha * float(val) + (1.0 - alpha) * prev
        if i >= w - 1:
            res[i] = prev
    return res


def evaluate_custom_regime_on_series(
    daily_series: List[Dict[str, Any]],
    condition: str = "vix < 15",
    trade_summaries: Optional[List[Dict[str, Any]]] = None,
    mode: str = "hold",
) -> Dict[str, Any]:
    """
    Evaluates an arbitrary rule_parser condition (e.g. 'vix < 15', 'close < sma(200)')
    on a compact daily_series.
    mode='hold' evaluates mark-to-market daily performance on all days matching the condition.
    mode='entry' evaluates stored trade_summaries whose entry_date matches the condition.
    """
    if not daily_series or len(daily_series) < 2:
        return {"error": "No daily series available for regime analysis."}

    from backtester.rule_parser import parse_and_rewrite_rule, validate_rule_ast

    cond_str = (condition or "").strip()
    if not cond_str:
        return {"error": "Condition must not be empty."}

    try:
        _, py_expr, indicators = parse_and_rewrite_rule(cond_str)
        tree = validate_rule_ast(py_expr, cond_str)
        code_obj = compile(tree, "<custom_regime>", "eval")
    except Exception as exc:
        return {"error": f"Invalid regime condition '{cond_str}': {exc}"}

    n = len(daily_series)
    dates = [str(r.get("d") or "")[:10] for r in daily_series]
    equities = np.array([float(r.get("eq") or 0.0) for r in daily_series], dtype=float)
    prices = np.array([float(r["u"]) if r.get("u") is not None else np.nan for r in daily_series], dtype=float)
    vix_arr = np.array([float(r["v"]) if r.get("v") is not None else np.nan for r in daily_series], dtype=float)
    vix3m_arr = np.array([float(r["v3"]) if r.get("v3") is not None else np.nan for r in daily_series], dtype=float)
    vix_ratio_arr = np.where((~np.isnan(vix_arr)) & (~np.isnan(vix3m_arr)) & (vix3m_arr > 0), vix_arr / vix3m_arr, np.nan)
    vix_rank_arr = np.full(n, np.nan, dtype=float)
    if n >= 252:
        for idx in range(251, n):
            win = vix_arr[idx - 251:idx + 1]
            if not np.any(np.isnan(win)):
                lo, hi = float(np.min(win)), float(np.max(win))
                vix_rank_arr[idx] = ((vix_arr[idx] - lo) / (hi - lo)) if hi > lo else 0.0
    rfrs = np.array([float(r.get("r") or 0.0) for r in daily_series], dtype=float)
    active_flags = np.array([int(r.get("a") or 0) > 0 for r in daily_series], dtype=bool)

    computed_ind: Dict[str, np.ndarray] = {}
    for w in indicators.get("sma", []):
        computed_ind[f"sma_{w}"] = _rolling_sma(prices, w)
    for w in indicators.get("ema", []):
        computed_ind[f"ema_{w}"] = _rolling_ema(prices, w)
    for w in indicators.get("sma_vix", []):
        computed_ind[f"sma_vix_{w}"] = _rolling_sma(vix_arr, w)
    for w in indicators.get("ema_vix", []):
        computed_ind[f"ema_vix_{w}"] = _rolling_ema(vix_arr, w)
    for w in indicators.get("sma_vix3m", []):
        computed_ind[f"sma_vix3m_{w}"] = _rolling_sma(vix3m_arr, w)
    for w in indicators.get("ema_vix3m", []):
        computed_ind[f"ema_vix3m_{w}"] = _rolling_ema(vix3m_arr, w)
    for w in indicators.get("atr", []):
        # Approximate daily true range from close-to-close moves when OHLC is not stored
        tr = np.full(n, np.nan, dtype=float)
        if n > 1:
            tr[1:] = np.abs(np.diff(prices))
        computed_ind[f"atr_{w}"] = _rolling_sma(tr, w)

    import re as _re
    uses_vix = bool(_re.search(r"\bvix\b", py_expr))
    uses_vix3m = bool(_re.search(r"\bvix3m\b", py_expr))
    uses_vix_ratio = bool(_re.search(r"\bvix_ratio\b", py_expr))
    uses_vix_rank = bool(_re.search(r"\bvix_rank\b", py_expr))
    uses_underlying = bool(_re.search(r"\bunderlying_last\b", py_expr))

    safe_builtins = {"abs": abs, "min": min, "max": max, "round": round}
    day_mask = np.zeros(n, dtype=bool)
    for i in range(n):
        u_i = prices[i]
        v_i = vix_arr[i]
        v3_i = vix3m_arr[i]
        vr_i = vix_ratio_arr[i]
        vrk_i = vix_rank_arr[i]
        env: Dict[str, Any] = {
            "underlying_last": None if np.isnan(u_i) else float(u_i),
            "vix": None if np.isnan(v_i) else float(v_i),
            "vix3m": None if np.isnan(v3_i) else float(v3_i),
            "vix_ratio": None if np.isnan(vr_i) else float(vr_i),
            "vix_rank": None if np.isnan(vrk_i) else float(vrk_i),
        }
        skip_day = False
        for k, arr in computed_ind.items():
            val = arr[i]
            if np.isnan(val):
                skip_day = True
                break
            env[k] = float(val)
        if skip_day:
            continue
        if (
            (uses_vix and env["vix"] is None)
            or (uses_vix3m and env["vix3m"] is None)
            or (uses_vix_ratio and env["vix_ratio"] is None)
            or (uses_vix_rank and env["vix_rank"] is None)
            or (uses_underlying and env["underlying_last"] is None)
        ):
            continue
        try:
            day_mask[i] = bool(eval(code_obj, {"__builtins__": safe_builtins}, env))
        except Exception:
            day_mask[i] = False

    mode_norm = (mode or "hold").strip().lower()
    if mode_norm == "entry":
        matching_dates = {dates[i] for i in range(n) if day_mask[i]}
        trades = trade_summaries or []
        matched_trades = [t for t in trades if str(t.get("entry_date") or "")[:10] in matching_dates]
        t_count = len(matched_trades)
        pnls = [float(t.get("pnl") or 0.0) for t in matched_trades]
        rets = [float(t.get("return_pct") or 0.0) for t in matched_trades]
        wins = sum(1 for p in pnls if p > 0)
        return {
            "condition": cond_str,
            "mode": "entry",
            "matching_regime_days": int(np.sum(day_mask)),
            "total_days": n,
            "trades_count": t_count,
            "win_rate_pct": round((wins / t_count * 100.0) if t_count > 0 else 0.0, 2),
            "total_pnl": round(sum(pnls), 2),
            "avg_pnl": round((sum(pnls) / t_count) if t_count > 0 else 0.0, 2),
            "avg_return_pct": round((sum(rets) / t_count) if t_count > 0 else 0.0, 2),
        }

    # Default: 'hold' (mark-to-market daily performance)
    strat_rets = np.where(equities[:-1] > 0, np.diff(equities) / equities[:-1], 0.0)
    valid_prices = ~np.isnan(prices)
    bnh_rets = np.where(
        valid_prices[:-1] & valid_prices[1:] & (prices[:-1] > 0),
        (prices[1:] - prices[:-1]) / prices[:-1],
        0.0,
    )
    # Use day_mask[:-1] so day t->t+1 return is attributed to the regime known at close of day t (no 1-day lookahead)
    ret_mask = day_mask[:-1]
    rfr_ret_arr = rfrs[1:]
    strat_stats = _compute_masked_return_stats(strat_rets, rfr_ret_arr, ret_mask)
    bnh_stats = _compute_masked_return_stats(bnh_rets, rfr_ret_arr, ret_mask)
    day_count = int(np.sum(day_mask))
    active_in_regime = int(np.sum(active_flags & day_mask))
    return {
        "condition": cond_str,
        "mode": "hold",
        "days": day_count,
        "pct_of_period": round(day_count / n * 100.0, 2),
        "strategy_active_days": active_in_regime,
        "strategy_time_in_market_pct": round((active_in_regime / day_count * 100.0) if day_count > 0 else 0.0, 2),
        "strategy_return_pct": strat_stats["return_pct"],
        "strategy_sharpe": strat_stats["sharpe"],
        "strategy_max_drawdown_pct": strat_stats["max_drawdown_pct"],
        "benchmark_return_pct": bnh_stats["return_pct"],
        "benchmark_sharpe": bnh_stats["sharpe"],
    }
