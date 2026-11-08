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

if __name__ == "__main__":
    unittest.main()
