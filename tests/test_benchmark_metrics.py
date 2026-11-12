import unittest
from datetime import date
from backtester.metrics import calculate_benchmark_metrics, calculate_portfolio_metrics


class TestBenchmarkMetrics(unittest.TestCase):
    def test_basic_buy_and_hold_metrics(self):
        daily = [
            {"date": date(2023, 1, 2), "equity": 100000.0, "underlying_last": 4000.0, "rfr": 0.04},
            {"date": date(2023, 1, 3), "equity": 101000.0, "underlying_last": 4100.0, "rfr": 0.04},
            {"date": date(2023, 1, 4), "equity": 102000.0, "underlying_last": 4200.0, "rfr": 0.04},
            {"date": date(2023, 1, 5), "equity": 101500.0, "underlying_last": 4150.0, "rfr": 0.04},
            {"date": date(2023, 1, 6), "equity": 103000.0, "underlying_last": 4400.0, "rfr": 0.04},
        ]
        initial_capital = 100000.0
        strat_metrics = {
            "cagr": 15.0,
            "total_return_pct": 3.0,
            "sharpe_ratio": 2.1,
            "sortino_ratio": 3.0,
            "max_drawdown_pct": -0.5,
            "annualized_volatility_pct": 8.0,
        }

        bnh = calculate_benchmark_metrics(
            daily,
            initial_capital,
            symbol="SPX",
            strategy_metrics=strat_metrics,
        )

        self.assertIsNotNone(bnh)
        self.assertEqual(bnh["symbol"], "SPX")
        self.assertEqual(bnh["initial_capital"], 100000.0)
        self.assertEqual(bnh["start_price"], 4000.0)
        self.assertEqual(bnh["end_price"], 4400.0)
        # 4400 / 4000 = 1.10 -> 110,000.0 final equity
        self.assertEqual(bnh["final_equity"], 110000.0)
        self.assertEqual(bnh["total_return_pct"], 10.0)
        self.assertGreater(bnh["cagr"], 0.0)
        self.assertGreater(bnh["annualized_volatility_pct"], 0.0)

        # Check underlying_equity populated on daily records
        self.assertEqual(daily[0]["underlying_equity"], 100000.0)
        self.assertEqual(daily[1]["underlying_equity"], 102500.0)
        self.assertEqual(daily[4]["underlying_equity"], 110000.0)

        # Alpha deltas
        self.assertIn("alpha_cagr", bnh)
        self.assertIn("alpha_total_return", bnh)
        self.assertEqual(bnh["alpha_total_return"], round(3.0 - 10.0, 2))
        self.assertIn("sharpe_delta", bnh)
        self.assertIn("max_drawdown_delta", bnh)

    def test_benchmark_drawdown_detection(self):
        # 4000 -> 5000 (peak) -> 4000 (-20% drawdown) -> 4500
        daily = [
            {"date": date(2023, 1, 2), "equity": 100000.0, "underlying_last": 4000.0},
            {"date": date(2023, 1, 3), "equity": 100000.0, "underlying_last": 5000.0},
            {"date": date(2023, 1, 4), "equity": 100000.0, "underlying_last": 4000.0},
            {"date": date(2023, 1, 5), "equity": 100000.0, "underlying_last": 4500.0},
        ]
        bnh = calculate_benchmark_metrics(daily, 100000.0, symbol="SPX")
        self.assertIsNotNone(bnh)
        # Peak was 5000 (equity 125,000), fell to 4000 (equity 100,000): -20%
        self.assertAlmostEqual(bnh["max_drawdown_pct"], -20.0, places=1)

    def test_missing_or_no_underlying_prices(self):
        daily_empty = [
            {"date": date(2023, 1, 2), "equity": 100000.0},
            {"date": date(2023, 1, 3), "equity": 101000.0},
        ]
        self.assertIsNone(calculate_benchmark_metrics(daily_empty, 100000.0))

        # Forward fill test
        daily_sparse = [
            {"date": date(2023, 1, 2), "equity": 100000.0, "underlying_last": 4000.0},
            {"date": date(2023, 1, 3), "equity": 101000.0, "underlying_last": None},
            {"date": date(2023, 1, 4), "equity": 102000.0, "underlying_last": 4400.0},
        ]
        bnh = calculate_benchmark_metrics(daily_sparse, 100000.0)
        self.assertIsNotNone(bnh)
        self.assertEqual(daily_sparse[1]["underlying_equity"], 100000.0)
        self.assertEqual(daily_sparse[2]["underlying_equity"], 110000.0)

    def test_portfolio_metrics_embeds_benchmark(self):
        daily = [
            {"date": date(2023, 1, 2), "equity": 100000.0, "underlying_last": 4000.0},
            {"date": date(2023, 1, 3), "equity": 102000.0, "underlying_last": 4200.0},
        ]
        pm = calculate_portfolio_metrics(daily, 100000.0, symbol="SPX")
        self.assertIn("benchmark", pm)
        self.assertEqual(pm["benchmark"]["symbol"], "SPX")
        self.assertIn("benchmark_cagr", pm)
        self.assertIn("benchmark_max_drawdown_pct", pm)
        self.assertIn("benchmark_total_return_pct", pm)

    def test_end_to_end_backtest_service_benchmark(self):
        import os
        import tempfile
        import shutil
        import polars as pl
        from backtester.api import run_backtest_service

        temp_dir = tempfile.mkdtemp()
        try:
            index_file = os.path.join(temp_dir, "index_history.csv")
            options_dir = os.path.join(temp_dir, "options_parquet")
            os.makedirs(options_dir, exist_ok=True)

            pl.DataFrame({
                "quote_date": ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"],
                "underlying_last": [4300.0, 4280.0, 4310.0, 4320.0, 4350.0]
            }).write_csv(index_file)

            records = []
            dates_list = ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"]
            underlyings = [4300.0, 4280.0, 4310.0, 4320.0, 4350.0]
            expire_date = "2023-11-03"

            for i, dt_str in enumerate(dates_list):
                q_date = date.fromisoformat(dt_str)
                exp_date = date.fromisoformat(expire_date)
                records.append({
                    "quote_date": q_date,
                    "underlying_last": underlyings[i],
                    "expire_date": exp_date,
                    "dte": float((exp_date - q_date).days),
                    "strike": 4200.0,
                    "option_type": "P",
                    "bid": [4.0, 5.0, 3.0, 2.0, 1.0][i],
                    "ask": [4.2, 5.2, 3.2, 2.2, 1.2][i],
                    "last": [4.1, 5.1, 3.1, 2.1, 1.1][i],
                    "volume": 100,
                    "implied_volatility": 0.18,
                    "delta": -0.25,
                    "gamma": 0.003,
                    "vega": 0.10,
                    "theta": -0.12,
                    "rho": -0.01
                })

            pl.DataFrame(records).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

            cfg = {
                "symbol": "SPX",
                "start_date": "2023-10-02",
                "end_date": "2023-10-06",
                "initial_capital": 10000.0,
                "slippage": 0.0,
                "index_file_path": index_file,
                "options_dir": options_dir,
                "legs": [{
                    "action": "SELL",
                    "option_type": "P",
                    "target_delta": 0.25,
                    "target_dte": 30,
                    "contracts": 1
                }],
                "entry_filters": {"weekdays": [0]},
                "exit_rules": {"profit_target_pct": 0.50, "stop_loss_pct": 2.00, "dte_limit": 10},
                "max_margin_usage_pct": 10.0
            }

            res = run_backtest_service(cfg)
            self.assertIsNotNone(res.metrics.benchmark)
            self.assertEqual(res.metrics.benchmark["symbol"], "SPX")
            self.assertEqual(res.metrics.benchmark["start_price"], 4300.0)
            self.assertEqual(res.metrics.benchmark["end_price"], 4350.0)
            # underlying_equity on daily_records
            self.assertEqual(len(res.daily_records), 5)
            self.assertIsNotNone(res.daily_records[0].underlying_equity)
            self.assertEqual(res.daily_records[0].underlying_equity, 10000.0)
            self.assertAlmostEqual(res.daily_records[-1].underlying_equity, round(10000.0 * (4350.0 / 4300.0), 2))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
