import os
import json
import argparse
from datetime import datetime
import polars as pl
from backtester.api import run_backtest_service

def main():
    parser = argparse.ArgumentParser(description="Run an options strategy backtest.")
    parser.add_argument("--start", type=str, default="2023-01-01", help="Start date (YYYY-MM-DD)")
    parser.add_argument("--end", type=str, default="2023-12-31", help="End date (YYYY-MM-DD)")
    parser.add_argument("--capital", type=float, default=100000.0, help="Initial capital")
    parser.add_argument("--slippage", type=float, default=0.05, help="Constant premium slippage per contract")
    parser.add_argument("--symbol", type=str, default="SPX", help="Underlying symbol")
    parser.add_argument("--sizing", type=str, choices=["STATIC", "RISK_PCT"], default="STATIC", help="Sizing mode")
    parser.add_argument("--risk-pct", type=float, default=0.01, help="Risk percentage of equity per trade (e.g. 0.01 = 1%%)")
    parser.add_argument("--margin-mode", type=str, choices=["REG_T", "CASH_SECURED"], default="REG_T", help="Margin model")
    parser.add_argument("--max-margin", type=float, default=1.0, help="Maximum margin utilization allowed (e.g. 1.0 = 100%%)")
    parser.add_argument("--sma", type=int, default=50, help="SMA period for indicator")
    parser.add_argument("--atr", type=int, default=14, help="ATR period for indicator")
    parser.add_argument("--dist-min", type=float, default=None, help="Min SMA/ATR normalized distance to enter trades")
    parser.add_argument("--dist-max", type=float, default=None, help="Max SMA/ATR normalized distance to enter trades")
    args = parser.parse_args()

    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    index_file = os.path.join(BASE_DIR, "historical_data", args.symbol.upper(), f"{args.symbol.lower()}_index_history.parquet")
    options_dir = os.path.join(BASE_DIR, "historical_data", args.symbol.upper(), "parquet")

    # Define strategy config:
    # - Entry on Mon, Wed, Fri (0, 2, 4)
    # - Target DTE: 45 days
    # - Exit: 50% Profit Target, 200% Stop Loss, 2 DTE Limit
    config_dict = {
        "start_date": args.start,
        "end_date": args.end,
        "initial_capital": args.capital,
        "slippage": args.slippage,
        "index_file_path": index_file,
        "options_dir": options_dir,
        "legs": [
            {
                "action": "SELL",
                "option_type": "P",
                "target_delta": 0.30,
                "target_dte": 45,
                "contracts": 10
            },
            {
                "action": "BUY",
                "option_type": "P",
                "target_delta": 0.15,
                "target_dte": 45,
                "contracts": 10
            }
        ],
        "entry_filters": {
            "weekdays": [0, 2, 4],  # Mon, Wed, Fri
            "sma_period": args.sma,
            "atr_period": args.atr,
            "distance_to_sma_atr_min": args.dist_min,
            "distance_to_sma_atr_max": args.dist_max
        },
        "exit_rules": {
            "profit_target_pct": 0.50, # 50% Profit Target
            "stop_loss_pct": 2.00,      # 200% Stop Loss
            "dte_limit": 2
        },
        "sizing_mode": args.sizing,
        "risk_pct": args.risk_pct,
        "margin_mode": args.margin_mode,
        "max_margin_usage_pct": args.max_margin
    }

    print(f"=== Running Backtest for {args.symbol} from {args.start} to {args.end} ===")
    print(f"Strategy: Bull Put Spread (Sell 30d Put, Buy 15d Put, 45 DTE, Mon/Wed/Fri)")
    print(f"Sizing: {args.sizing} (Risk: {args.risk_pct * 100:.1f}%%) | Margin Model: {args.margin_mode}")
    print(f"Slippage: {args.slippage} per leg | Initial Capital: ${args.capital:,.2f}")
    
    start_time = datetime.now()
    res = run_backtest_service(config_dict)
    elapsed = (datetime.now() - start_time).total_seconds()
    
    print(f"\nBacktest completed in {elapsed:.2f} seconds.")

    # Calculate Peak Margin Usage
    records_list = [r.model_dump() for r in res.daily_records]
    df_daily = pl.DataFrame(records_list, infer_schema_length=None)
    peak_margin_util = df_daily["margin_utilization_pct"].max() if "margin_utilization_pct" in df_daily.columns else 0.0

    # Print Summary Metrics
    print("\n" + "="*45)
    print("           PORTFOLIO PERFORMANCE")
    print("="*45)
    print(f"Initial Capital:        ${res.metrics.initial_capital:,.2f}")
    print(f"Final Equity:           ${res.metrics.final_equity:,.2f}")
    print(f"Total Return:           {res.metrics.total_return_pct:.2f}%")
    print(f"Annualized Return:      {res.metrics.annualized_return_pct:.2f}%")
    print(f"Annualized Volatility:  {res.metrics.annualized_volatility_pct:.2f}%")
    print(f"Sharpe Ratio:           {res.metrics.sharpe_ratio:.2f}")
    print(f"Max Drawdown:           {res.metrics.max_drawdown_pct:.2f}%")
    print(f"Return on Capital at Risk: {res.metrics.return_on_capital_at_risk_pct:.2f}%")
    print(f"Sharpe Ratio (Capital at Risk): {res.metrics.sharpe_ratio_on_capital_at_risk:.2f}")
    print(f"Max Drawdown (Capital at Risk): {res.metrics.max_drawdown_on_capital_at_risk_pct:.2f}%")
    print(f"Peak Margin Usage:      {peak_margin_util:.2f}%")
    print(f"Trading Days:           {res.metrics.trading_days}")
    
    print("\n" + "="*45)
    print("               TRADE STATISTICS")
    print("="*45)
    print(f"Total Trades:           {res.trade_metrics.total_trades}")
    print(f"Wins:                   {res.trade_metrics.wins}")
    print(f"Losses:                 {res.trade_metrics.losses}")
    print(f"Win Rate:               {res.trade_metrics.win_rate_pct:.2f}%")
    print(f"Profit Factor:          {res.trade_metrics.profit_factor:.2f}")
    print(f"Average Trade PnL:      ${res.trade_metrics.average_trade_pnl:,.2f}")
    print(f"Average Hold Time:      {res.trade_metrics.average_hold_days:.1f} days")
    print("="*45)

    # Save outputs to CSV/JSON in a new 'results' directory
    results_dir = os.path.join(BASE_DIR, "results")
    os.makedirs(results_dir, exist_ok=True)
    
    # 1. Daily Records
    df_daily.write_csv(os.path.join(results_dir, "daily_equity_curve.csv"))
    
    # 2. Trades Logs
    trades_list = []
    for t in res.trades:
        t_dict = t.model_dump()
        # Flatten legs into strings for CSV formatting
        t_dict["legs_summary"] = "; ".join([f"{l['action']} {l['option_type']} {l['strike']} {l['expire_date']} @ {l['entry_price']:.2f}" for l in t_dict["legs"]])
        del t_dict["legs"]
        trades_list.append(t_dict)
        
    df_trades = pl.DataFrame(trades_list, infer_schema_length=None)
    df_trades.write_csv(os.path.join(results_dir, "trades_log.csv"))
    
    print(f"\nSaved daily equity curve and trades log in '{os.path.relpath(results_dir)}/'.")

if __name__ == "__main__":
    main()
