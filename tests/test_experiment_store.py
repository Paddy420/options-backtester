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

if __name__ == "__main__":
    unittest.main()
