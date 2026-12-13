import unittest
import tempfile
import os
import shutil
from datetime import date
from backtester.experiment_store import ExperimentStore
from backtester.stress_tester import ShockStressTester, STANDARD_SHOCK_PERIODS

class MockTradeSummary:
    def __init__(self, t_id, pnl, exit_reason="Target"):
        self.id = t_id
        self.entry_date = date(2023, 10, 2)
        self.exit_date = date(2023, 10, 15)
        self.realized_pnl = pnl
        self.return_pct = 25.0
        self.exit_reason = exit_reason

class TestExperimentStoreAndStress(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_experiments.db")
        self.store = ExperimentStore(self.db_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_session_and_hypothesis_lineage(self):
        # Create session
        s_id = self.store.create_session("Find optimal SPX credit spreads")
        self.assertTrue(s_id.startswith("sess_"))

        # Save generation 0 hypothesis
        h0 = self.store.save_hypothesis(
            session_id=s_id,
            hypothesis_text="Sell 30 DTE 20 delta put spreads during VRP",
            rationale="Volatility Risk Premium expansion",
            generation=0
        )
        self.assertTrue(h0.startswith("hypo_"))

        # Save generation 1 mutation
        h1 = self.store.save_hypothesis(
            session_id=s_id,
            hypothesis_text="Add delta roll defense at short delta > 0.35",
            rationale="Defend against sharp drops",
            parent_id=h0,
            generation=1
        )

        # Save metrics for h1
        metrics = {
            "start_date": "2020-01-01",
            "end_date": "2023-12-31",
            "initial_capital": 100000.0,
            "ending_equity": 125000.0,
            "total_return_pct": 25.0,
            "cagr": 8.0,
            "max_drawdown_pct": 9.5,
            "sharpe_ratio": 1.45,
            "win_rate": 0.82
        }
        trades = [MockTradeSummary("T1", 500.0), MockTradeSummary("T2", -200.0)]
        shock_results = [{
            "shock_name": "COVID-19 Crash 2020",
            "start_date": "2020-02-19",
            "end_date": "2020-04-30",
            "max_drawdown_pct": 12.0,
            "return_pct": -4.0,
            "trades_count": 5
        }]

        run_id = self.store.save_run_result(
            hypothesis_id=h1,
            config_dict={"sample": "config"},
            policy_code="# custom policy",
            metrics=metrics,
            closed_trades=trades,
            shock_results=shock_results
        )
        self.assertIsInstance(run_id, int)

        # Query top hypotheses
        top = self.store.get_top_hypotheses(metric="sharpe_ratio", limit=5)
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0]["hypothesis_id"], h1)
        self.assertEqual(top[0]["sharpe_ratio"], 1.45)

        # Query lineage
        lineage = self.store.get_hypothesis_lineage(h1)
        self.assertEqual(len(lineage), 2)
        self.assertEqual(lineage[0]["id"], h0)
        self.assertEqual(lineage[1]["id"], h1)

    def test_directory_db_path_fallback(self):
        # Emulate Docker mounting a non-existent file as a directory
        fake_dir_path = os.path.join(self.temp_dir, "docker_created_as_dir.db")
        os.makedirs(fake_dir_path, exist_ok=True)
        store_in_dir = ExperimentStore(fake_dir_path)
        s_id = store_in_dir.create_session("Test in dir mount")
        self.assertTrue(s_id.startswith("sess_"))
        self.assertTrue(os.path.exists(os.path.join(fake_dir_path, "experiments.sqlite")))

    def test_shock_tester_structure(self):
        tester = ShockStressTester()
        self.assertEqual(len(tester.shock_periods), 3)
        self.assertEqual(tester.shock_periods[0]["shock_name"], "Volmageddon 2018")

    def test_leaderboard_drawdown_sorting(self):
        s_id = self.store.create_session("Test Drawdown Sorting")
        h_low_dd = self.store.save_hypothesis(s_id, "Low DD Strat", generation=0)
        h_high_dd = self.store.save_hypothesis(s_id, "High DD Strat", generation=1)
        h_mid_dd = self.store.save_hypothesis(s_id, "Mid DD Strat", generation=2)

        # Drawdowns are negative percentages (e.g. -5%, -50%, -15%)
        self.store.save_run_result(
            hypothesis_id=h_low_dd,
            config_dict={},
            policy_code=None,
            metrics={"max_drawdown_pct": -5.0, "total_trades": 10, "sharpe_ratio": 1.0},
            closed_trades=[MockTradeSummary("T1", 100)]
        )
        self.store.save_run_result(
            hypothesis_id=h_high_dd,
            config_dict={},
            policy_code=None,
            metrics={"max_drawdown_pct": -50.0, "total_trades": 10, "sharpe_ratio": 2.0},
            closed_trades=[MockTradeSummary("T2", 100)]
        )
        self.store.save_run_result(
            hypothesis_id=h_mid_dd,
            config_dict={},
            policy_code=None,
            metrics={"max_drawdown_pct": -15.0, "total_trades": 10, "sharpe_ratio": 1.5},
            closed_trades=[MockTradeSummary("T3", 100)]
        )

        top_by_dd = self.store.get_top_hypotheses(metric="max_drawdown_pct", limit=5)
        # Lowest drawdown (-5.0%) should be 1st, then -15.0%, then -50.0%
        self.assertEqual(len(top_by_dd), 3)
        self.assertEqual(top_by_dd[0]["hypothesis_id"], h_low_dd)
        self.assertEqual(top_by_dd[0]["max_drawdown_pct"], -5.0)
        self.assertEqual(top_by_dd[1]["hypothesis_id"], h_mid_dd)
        self.assertEqual(top_by_dd[1]["max_drawdown_pct"], -15.0)
        self.assertEqual(top_by_dd[2]["hypothesis_id"], h_high_dd)
        self.assertEqual(top_by_dd[2]["max_drawdown_pct"], -50.0)

    def test_win_rate_persistence_and_fallbacks(self):
        s_id = self.store.create_session("Test Win Rate")
        h_from_pct = self.store.save_hypothesis(s_id, "From Win Rate Pct")
        h_from_trades = self.store.save_hypothesis(s_id, "From Trades")

        # Case 1: win_rate_pct = 75.0 (without win_rate)
        self.store.save_run_result(
            hypothesis_id=h_from_pct,
            config_dict={},
            policy_code=None,
            metrics={"win_rate_pct": 75.0, "total_trades": 4},
            closed_trades=[]
        )

        # Case 2: No win_rate or win_rate_pct, but closed_trades (3 wins, 1 loss -> 0.75)
        self.store.save_run_result(
            hypothesis_id=h_from_trades,
            config_dict={},
            policy_code=None,
            metrics={"total_trades": 4},
            closed_trades=[
                MockTradeSummary("T1", 100),
                MockTradeSummary("T2", 200),
                MockTradeSummary("T3", 50),
                MockTradeSummary("T4", -150)
            ]
        )

        top = self.store.get_top_hypotheses(metric="win_rate", limit=10)
        hypo_map = {row["hypothesis_id"]: row["win_rate"] for row in top}

        self.assertAlmostEqual(hypo_map[h_from_pct], 0.75, places=2)
        self.assertAlmostEqual(hypo_map[h_from_trades], 0.75, places=2)

    def test_lab_runs_filtering_and_best_in_session(self):
        # 1. Studio Run
        self.store.create_session("Studio Manual Runs", session_id="studio_manual")
        h_studio = self.store.save_hypothesis("studio_manual", "Manual Studio Run", generation=0)
        self.store.save_run_result(
            hypothesis_id=h_studio,
            config_dict={"source": "studio"},
            policy_code=None,
            metrics={"sharpe_ratio": 1.5, "total_trades": 10},
            closed_trades=[]
        )

        # 2. Lab Campaign 1 with 2 generations
        s1 = self.store.create_session("Lab Optimization Objective A")
        h_lab1 = self.store.save_hypothesis(s1, "Lab Mutation 1", generation=1)
        r_lab1 = self.store.save_run_result(
            hypothesis_id=h_lab1,
            config_dict={"source": "lab"},
            policy_code=None,
            metrics={"sharpe_ratio": 1.2, "total_trades": 12},
            closed_trades=[]
        )
        h_lab2 = self.store.save_hypothesis(s1, "Lab Mutation 2 (Winner)", generation=2)
        r_lab2 = self.store.save_run_result(
            hypothesis_id=h_lab2,
            config_dict={"source": "lab"},
            policy_code=None,
            metrics={"sharpe_ratio": 2.2, "total_trades": 15},
            closed_trades=[]
        )
        # Mark r_lab2 as best in session
        self.store.mark_best_run(s1, r_lab2)

        # Query all
        all_runs = self.store.get_top_hypotheses(source="all", limit=50)
        self.assertEqual(len(all_runs), 3)

        # Query only lab
        lab_runs = self.store.get_top_hypotheses(source="lab", limit=50)
        self.assertEqual(len(lab_runs), 2)
        self.assertEqual(lab_runs[0]["hypothesis_id"], h_lab2)
        self.assertEqual(lab_runs[0]["source"], "LAB")
        self.assertEqual(lab_runs[0]["is_best_in_session"], 1)
        self.assertEqual(lab_runs[1]["is_best_in_session"], 0)

        # Query only studio
        studio_runs = self.store.get_top_hypotheses(source="studio", limit=50)
        self.assertEqual(len(studio_runs), 1)
        self.assertEqual(studio_runs[0]["hypothesis_id"], h_studio)
        self.assertEqual(studio_runs[0]["source"], "STUDIO")

        # Query best only
        best_runs = self.store.get_top_hypotheses(source="lab", best_only=True, limit=50)
        self.assertEqual(len(best_runs), 1)
        self.assertEqual(best_runs[0]["hypothesis_id"], h_lab2)
        self.assertEqual(best_runs[0]["sharpe_ratio"], 2.2)

        # Re-initializing ExperimentStore on the same DB must preserve the single best run per session
        reopened_store = ExperimentStore(self.db_path)
        best_after_reopen = reopened_store.get_top_hypotheses(source="lab", best_only=True, limit=50)
        self.assertEqual(len(best_after_reopen), 1)
        self.assertEqual(best_after_reopen[0]["hypothesis_id"], h_lab2)

    def test_date_and_duration_filtering(self):
        s_id = self.store.create_session("Date Filter Session")

        # Run 1: 1 year test in 2023
        h1 = self.store.save_hypothesis(s_id, "2023 Full Year Test", generation=0)
        self.store.save_run_result(
            hypothesis_id=h1,
            config_dict={"start_date": "2023-01-01", "end_date": "2023-12-31"},
            policy_code=None,
            metrics={"sharpe_ratio": 2.5, "start_date": "2023-01-01", "end_date": "2023-12-31", "total_trades": 10},
            closed_trades=[]
        )

        # Run 2: 15-year test (2010 to 2025)
        h2 = self.store.save_hypothesis(s_id, "15 Year All-Weather Test", generation=1)
        self.store.save_run_result(
            hypothesis_id=h2,
            config_dict={"start_date": "2010-01-01", "end_date": "2025-01-01"},
            policy_code=None,
            metrics={"sharpe_ratio": 1.8, "start_date": "2010-01-01", "end_date": "2025-01-01", "total_trades": 150},
            closed_trades=[]
        )

        # Run 3: Short 3-month test in 2024
        h3 = self.store.save_hypothesis(s_id, "3 Month Test in 2024", generation=2)
        self.store.save_run_result(
            hypothesis_id=h3,
            config_dict={"start_date": "2024-01-01", "end_date": "2024-03-31"},
            policy_code=None,
            metrics={"sharpe_ratio": 3.0, "start_date": "2024-01-01", "end_date": "2024-03-31", "total_trades": 5},
            closed_trades=[]
        )

        # 1. Verify start_date and end_date are retrieved
        all_results = self.store.get_top_hypotheses(metric="sharpe_ratio", limit=10)
        h1_res = next(r for r in all_results if r["hypothesis_id"] == h1)
        self.assertEqual(h1_res["start_date"], "2023-01-01")
        self.assertEqual(h1_res["end_date"], "2023-12-31")

        # 2. Filter by min_days = 365 (should match h1 and h2, but exclude h3)
        long_runs = self.store.get_top_hypotheses(min_days=365, limit=10)
        hypo_ids = [r["hypothesis_id"] for r in long_runs]
        self.assertIn(h1, hypo_ids)
        self.assertIn(h2, hypo_ids)
        self.assertNotIn(h3, hypo_ids)

        # 3. Filter by min_days = 1825 (>= 5 years: should only match h2)
        multi_year_runs = self.store.get_top_hypotheses(min_days=1825, limit=10)
        self.assertEqual(len(multi_year_runs), 1)
        self.assertEqual(multi_year_runs[0]["hypothesis_id"], h2)

        # 4. Filter by start_date >= 2023-01-01 (should exclude 2010 test h2)
        recent_starts = self.store.get_top_hypotheses(start_date="2023-01-01", limit=10)
        recent_ids = [r["hypothesis_id"] for r in recent_starts]
        self.assertIn(h1, recent_ids)
        self.assertIn(h3, recent_ids)
        self.assertNotIn(h2, recent_ids)

        # 5. Filter by end_date <= 2023-12-31 (should only match h1)
        end_2023 = self.store.get_top_hypotheses(start_date="2023-01-01", end_date="2023-12-31", limit=10)
        self.assertEqual(len(end_2023), 1)
        self.assertEqual(end_2023[0]["hypothesis_id"], h1)

    def test_backfill_missing_dates(self):
        s_id = self.store.create_session("Backfill Session")
        h0 = self.store.save_hypothesis(s_id, "Missing Date Hypothesis")
        # Save run without start_date / end_date in metrics, but with start_date / end_date in config_dict
        r_id = self.store.save_run_result(
            hypothesis_id=h0,
            config_dict={"start_date": "2021-06-01", "end_date": "2022-06-01"},
            policy_code=None,
            metrics={"sharpe_ratio": 1.5, "total_trades": 8},  # No start_date, end_date here
            closed_trades=[]
        )

        # Reopen store to trigger _init_db self-healing migration
        reopened = ExperimentStore(self.db_path)
        top = reopened.get_top_hypotheses(limit=5)
        matched = next(r for r in top if r["hypothesis_id"] == h0)
        self.assertEqual(matched["start_date"], "2021-06-01")
        self.assertEqual(matched["end_date"], "2022-06-01")

    def test_compute_config_hash_invariance(self):
        from backtester.config import compute_config_hash

        cfg1 = {
            "symbol": "SPX",
            "start_date": "2023-01-01",
            "end_date": "2023-12-31",
            "initial_capital": 100000.0,
            "options_dir": "/app/historical_data/SPX",
            "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.2, "target_dte": 30}],
            "entry_filters": {"weekdays": [0, 2, 4]}
        }
        cfg2 = {
            "entry_filters": {"weekdays": [4, 0, 2]},
            "legs": [{"action": "SELL", "option_type": "P", "target_dte": 30, "target_delta": 0.2}],
            "options_dir": "/workspace/options-backtester/historical_data/SPX",  # different path
            "symbol": "SPX",
            "initial_capital": 100000.0,
            "end_date": "2023-12-31",
            "start_date": "2023-01-01"
        }
        h1 = compute_config_hash(cfg1)
        h2 = compute_config_hash(cfg2)
        self.assertEqual(h1, h2)

        # Changing delta changes hash
        cfg3 = dict(cfg1)
        cfg3["legs"] = [{"action": "SELL", "option_type": "P", "target_delta": 0.15, "target_dte": 30}]
        self.assertNotEqual(h1, compute_config_hash(cfg3))

    def test_find_run_by_config_hash_and_update(self):
        from backtester.config import compute_config_hash

        s_id = self.store.create_session("Studio Dedup Session")
        cfg = {
            "symbol": "SPX",
            "start_date": "2024-01-01",
            "end_date": "2024-06-30",
            "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.2, "target_dte": 30}]
        }
        cfg_hash = compute_config_hash(cfg)
        h_id = f"studio_{cfg_hash}"
        self.store.save_hypothesis(s_id, "Test Studio Hypo", hypo_id=h_id)

        r_id = self.store.save_run_result(
            hypothesis_id=h_id,
            config_dict=cfg,
            policy_code=None,
            metrics={"sharpe_ratio": 1.2, "cagr": 12.0, "total_trades": 10},
            closed_trades=[MockTradeSummary("T1", 300.0)],
            config_hash=cfg_hash
        )

        found = self.store.find_run_by_config_hash(cfg_hash)
        self.assertIsNotNone(found)
        self.assertEqual(found["run_id"], r_id)
        self.assertEqual(found["hypothesis_id"], h_id)
        self.assertEqual(found["sharpe_ratio"], 1.2)

        # Update run result in-place
        self.store.update_run_result(
            run_id=r_id,
            metrics={"sharpe_ratio": 1.6, "cagr": 15.0, "total_trades": 12},
            closed_trades=[MockTradeSummary("T1", 300.0), MockTradeSummary("T2", 200.0)]
        )
        updated = self.store.find_run_by_config_hash(cfg_hash)
        self.assertEqual(updated["sharpe_ratio"], 1.6)
        self.assertEqual(updated["cagr"], 15.0)

        # Verify only 1 row in leaderboard
        top = self.store.get_top_hypotheses(limit=10)
        self.assertEqual(len(top), 1)

    def test_deduplication_cleanup_migration(self):
        from backtester.config import compute_config_hash

        cfg = {
            "symbol": "SPX",
            "start_date": "2024-01-01",
            "end_date": "2024-06-30",
            "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.2, "target_dte": 30}]
        }
        cfg_hash = compute_config_hash(cfg)

        # Manually create two duplicate runs with the same config_hash
        s_id = self.store.create_session("Legacy Session", session_id="studio_manual")
        h1 = self.store.save_hypothesis(s_id, "Legacy Run 1")
        r1 = self.store.save_run_result(
            hypothesis_id=h1,
            config_dict=cfg,
            policy_code=None,
            metrics={"sharpe_ratio": 1.0, "total_trades": 5},
            closed_trades=[]
        )
        h2 = self.store.save_hypothesis(s_id, "Legacy Run 2")
        r2 = self.store.save_run_result(
            hypothesis_id=h2,
            config_dict=cfg,
            policy_code=None,
            metrics={"sharpe_ratio": 1.5, "total_trades": 8},
            closed_trades=[]
        )

        top_before = self.store.get_top_hypotheses(limit=10)
        self.assertEqual(len(top_before), 2)

        # Reopen store to trigger deduplication cleanup
        reopened = ExperimentStore(self.db_path)
        top_after = reopened.get_top_hypotheses(limit=10)
        self.assertEqual(len(top_after), 1)
        # Verify the newest run (r2) was retained
        self.assertEqual(top_after[0]["run_id"], r2)

    def test_zero_trade_runs_excluded_from_leaderboard(self):
        s_id = self.store.create_session("Zero Trade Filter Test")
        h_zero = self.store.save_hypothesis(s_id, "Zero Trades Run", generation=1)
        h_valid = self.store.save_hypothesis(s_id, "Valid Run", generation=2)

        self.store.save_run_result(
            hypothesis_id=h_zero,
            config_dict={"symbol": "SPX"},
            policy_code=None,
            metrics={"sharpe_ratio": 0.0, "cagr": 0.0, "max_drawdown_pct": 0.0, "total_trades": 0},
            closed_trades=[]
        )
        self.store.save_run_result(
            hypothesis_id=h_valid,
            config_dict={"symbol": "SPX"},
            policy_code=None,
            metrics={"sharpe_ratio": -0.2, "cagr": -1.5, "max_drawdown_pct": -10.0, "total_trades": 12},
            closed_trades=[MockTradeSummary("T1", -100)]
        )

        top = self.store.get_top_hypotheses(metric="sharpe_ratio", limit=10)
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0]["hypothesis_id"], h_valid)

    def test_delete_run_and_prune_zero_trade_runs_preserve_other_data(self):
        s_id = self.store.create_session("Prune Isolation Test")
        h_parent_zero = self.store.save_hypothesis(s_id, "Zero Parent", generation=1)
        h_child_valid = self.store.save_hypothesis(s_id, "Valid Child", parent_id=h_parent_zero, generation=2)
        h_zero_leaf = self.store.save_hypothesis(s_id, "Zero Leaf", generation=3)
        h_valid_leaf = self.store.save_hypothesis(s_id, "Valid Leaf", generation=4)

        r_parent_zero = self.store.save_run_result(
            hypothesis_id=h_parent_zero,
            config_dict={"symbol": "SPX", "dte": 30},
            policy_code=None,
            metrics={"sharpe_ratio": 0.0, "total_trades": 0},
            closed_trades=[]
        )
        r_child_valid = self.store.save_run_result(
            hypothesis_id=h_child_valid,
            config_dict={"symbol": "SPX", "dte": 45},
            policy_code=None,
            metrics={"sharpe_ratio": 1.2, "total_trades": 15},
            closed_trades=[MockTradeSummary("T1", 250)],
            shock_results=[{"shock_name": "COVID", "start_date": "2020-02-19", "end_date": "2020-03-23", "max_drawdown_pct": -12.0, "return_pct": -5.0, "trades_count": 3}]
        )
        r_zero_leaf = self.store.save_run_result(
            hypothesis_id=h_zero_leaf,
            config_dict={"symbol": "SPX", "dte": 60},
            policy_code=None,
            metrics={"sharpe_ratio": 0.0, "total_trades": 0},
            closed_trades=[]
        )
        r_valid_leaf = self.store.save_run_result(
            hypothesis_id=h_valid_leaf,
            config_dict={"symbol": "SPX", "dte": 75},
            policy_code=None,
            metrics={"sharpe_ratio": 0.9, "total_trades": 8},
            closed_trades=[MockTradeSummary("T2", 120)]
        )

        # Prune zero-trade runs
        prune_res = self.store.prune_zero_trade_runs()
        self.assertEqual(prune_res["deleted_runs"], 2)
        self.assertEqual(sorted(prune_res["deleted_run_ids"]), sorted([r_parent_zero, r_zero_leaf]))

        # Verify valid runs and their child tables are completely intact
        with self.store._get_connection() as conn:
            remaining_runs = [r["id"] for r in conn.execute("SELECT id FROM run_metrics ORDER BY id").fetchall()]
            self.assertEqual(remaining_runs, [r_child_valid, r_valid_leaf])

            # Parent hypothesis with child must still exist for lineage integrity; leaf zero-trade hypothesis should be removed
            remaining_hypos = {r["id"] for r in conn.execute("SELECT id FROM hypotheses").fetchall()}
            self.assertIn(h_parent_zero, remaining_hypos)
            self.assertIn(h_child_valid, remaining_hypos)
            self.assertIn(h_valid_leaf, remaining_hypos)
            self.assertNotIn(h_zero_leaf, remaining_hypos)

            # Shock results and trade summaries for valid child run must remain
            shock_cnt = conn.execute("SELECT COUNT(*) FROM shock_stress_results WHERE run_id = ?", (r_child_valid,)).fetchone()[0]
            trade_cnt = conn.execute("SELECT COUNT(*) FROM trade_summaries WHERE run_id = ?", (r_child_valid,)).fetchone()[0]
            self.assertEqual(shock_cnt, 1)
            self.assertEqual(trade_cnt, 1)

        # Delete a single valid run by ID and verify the other valid run remains untouched
        self.assertTrue(self.store.delete_run(r_valid_leaf))
        self.assertFalse(self.store.delete_run(999999))
        top = self.store.get_top_hypotheses(limit=10)
        self.assertEqual([r["run_id"] for r in top], [r_child_valid])

    def test_shock_tester_warmup_measures_only_shock_window(self):
        from unittest.mock import patch, MagicMock
        from backtester.config import BacktestConfig

        shock_period = [{
            "shock_name": "Custom Crash",
            "start_date": date(2020, 2, 19),
            "end_date": date(2020, 2, 21),
        }]
        base_cfg = BacktestConfig(
            symbol="SPX",
            start_date=date(2020, 1, 1),
            end_date=date(2020, 12, 31),
            initial_capital=1_000_000.0,
            index_file_path="dummy_idx.parquet",
            options_dir="dummy_opt",
            legs=[{"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 30, "contracts": 1}],
        )

        # Simulate warm-up growing equity from 1.00M to 1.05M before shock start (2020-02-19),
        # then dropping 10% on day 1 (to 945k) and ending at 997.5k (-5% from 1.05M).
        daily_records = [
            {"date": date(2020, 1, 10), "equity": 1_000_000.0, "underlying_last": 3250.0, "rfr": 0.0},
            {"date": date(2020, 2, 18), "equity": 1_050_000.0, "underlying_last": 3370.0, "rfr": 0.0},
            {"date": date(2020, 2, 19), "equity": 945_000.0, "underlying_last": 3386.0, "rfr": 0.0},
            {"date": date(2020, 2, 21), "equity": 997_500.0, "underlying_last": 3337.0, "rfr": 0.0},
        ]
        # Trade 1 closed before shock (should NOT count), Trade 2 closed during shock, Trade 3 still active
        t_pre = MagicMock(exit_date=date(2020, 2, 10))
        t_shock = MagicMock(exit_date=date(2020, 2, 20))
        t_active = MagicMock()

        captured_configs = []

        class FakeEngine:
            def __init__(self, cfg, policies=None):
                captured_configs.append(cfg)
                self.portfolio = MagicMock(active_trades=[t_active])

            def run(self):
                return daily_records, [t_pre, t_shock]

        with patch("backtester.stress_tester.BacktestEngine", FakeEngine):
            tester = ShockStressTester(shock_periods=shock_period, warmup_days=45)
            res = tester.evaluate_strategy(base_cfg)

        self.assertEqual(len(captured_configs), 1)
        self.assertEqual(captured_configs[0].start_date, date(2020, 1, 5))
        self.assertEqual(captured_configs[0].end_date, date(2020, 2, 21))
        self.assertEqual(captured_configs[0].initial_capital, 1_000_000.0)

        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["status"], "COMPLETED")
        self.assertEqual(res[0]["warmup_days"], 45)
        self.assertEqual(res[0]["initial_capital"], 1_000_000.0)
        # Return measured from pre-shock close (1,050,000 -> 997,500 = -5.00%)
        self.assertAlmostEqual(res[0]["return_pct"], -5.0, places=2)
        # Day-1 drop from 1,050,000 -> 945,000 = -10.00%
        self.assertAlmostEqual(res[0]["max_drawdown_pct"], -10.0, places=2)
        # Only t_shock + t_active counted (t_pre excluded)
        self.assertEqual(res[0]["trades_count"], 2)

    def test_session_snapshot_preserves_and_reconstructs_mutations(self):
        s_id = self.store.create_session("Mutations Persistence Test")
        h0 = self.store.save_hypothesis(s_id, "Baseline", generation=0)
        self.store.save_run_result(
            hypothesis_id=h0,
            config_dict={"symbol": "SPX", "risk_pct": 0.05, "entry_filters": {"min_vix": 12}},
            policy_code=None,
            metrics={"sharpe_ratio": 1.1, "total_trades": 20},
            closed_trades=[],
        )

        # Gen 1: explicit mutations persisted
        h1 = self.store.save_hypothesis(s_id, "Explicit Mutations", parent_id=h0, generation=1)
        explicit_muts = {"risk_pct": 0.08, "entry_filters": {"min_vix": 15, "max_vix": 40}}
        self.store.save_run_result(
            hypothesis_id=h1,
            config_dict={"symbol": "SPX", "risk_pct": 0.08, "entry_filters": {"min_vix": 15, "max_vix": 40}},
            policy_code=None,
            metrics={"sharpe_ratio": 1.4, "total_trades": 22},
            closed_trades=[],
            mutations=explicit_muts,
        )

        # Gen 2: legacy run without mutations_json -> reconstructed minimal nested diff from parent
        h2 = self.store.save_hypothesis(s_id, "Legacy Diff Mutations", parent_id=h1, generation=2)
        self.store.save_run_result(
            hypothesis_id=h2,
            config_dict={"symbol": "SPX", "risk_pct": 0.10, "entry_filters": {"min_vix": 18, "max_vix": 40}},
            policy_code=None,
            metrics={"sharpe_ratio": 1.5, "total_trades": 24},
            closed_trades=[],
        )

        snap = self.store.get_lab_session_snapshot(session_id=s_id)
        self.assertIsNotNone(snap)
        results = snap["results"]
        self.assertEqual(len(results), 3)
        self.assertEqual(results[0]["mutations"], {})
        self.assertEqual(results[1]["mutations"], explicit_muts)
        self.assertEqual(results[2]["mutations"], {"risk_pct": 0.10, "entry_filters": {"min_vix": 18}})

if __name__ == "__main__":
    unittest.main()
