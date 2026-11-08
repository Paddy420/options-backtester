import unittest
import tempfile
import os
import shutil
from datetime import date
import polars as pl

from backtester.agent import (
    StrategyAgentOrchestrator,
    HypothesisProposal,
    StrategySynthesis
)
from backtester.experiment_store import ExperimentStore
from backtester.config import BacktestConfig, LegConfig, EntryFilters, ExitRules

class TestAgentOrchestrator(unittest.TestCase):

    def setUp(self):
        # Use offline mode for deterministic, fast unit tests without network delays
        self.orchestrator = StrategyAgentOrchestrator(api_key="")
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_agent_experiments.db")
        self.store = ExperimentStore(self.db_path)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_discuss_strategy(self):
        config_sample = {"initial_capital": 100000.0, "risk_pct": 0.01}
        response = self.orchestrator.discuss_strategy(
            user_message="Wie können wir Delta-Rollen bei 0.30 Delta einsetzen?",
            current_config=config_sample
        )
        self.assertIn("reply", response)
        self.assertIsInstance(response["reply"], str)
        self.assertTrue(len(response["reply"]) > 10)

    def test_generate_and_synthesize_hypothesis(self):
        hypo = self.orchestrator.generate_hypothesis(goal="Maximize Sharpe ratio on SPX put spreads")
        self.assertIsInstance(hypo, HypothesisProposal)
        self.assertTrue(len(hypo.hypothesis_text) > 5)

        synthesis = self.orchestrator.synthesize_strategy(hypo, {"target_dte": 30})
        self.assertIsInstance(synthesis, StrategySynthesis)
        self.assertTrue(len(synthesis.explanation) > 0)

    def test_autonomous_sweep_offline_loop(self):
        # Create minimal mock backtest environment
        index_file = os.path.join(self.temp_dir, "index_history.csv")
        options_dir = os.path.join(self.temp_dir, "options_parquet")
        os.makedirs(options_dir, exist_ok=True)

        pl.DataFrame({
            "quote_date": ["2023-10-02", "2023-10-03"],
            "underlying_last": [4300.0, 4280.0]
        }).write_csv(index_file)

        pl.DataFrame([{
            "quote_date": date(2023, 10, 2),
            "underlying_last": 4300.0,
            "expire_date": date(2023, 11, 3),
            "dte": 32.0,
            "strike": 4200.0,
            "option_type": "P",
            "bid": 4.0,
            "ask": 4.2,
            "last": 4.1,
            "delta": -0.25,
            "gamma": 0.01,
            "theta": -0.05,
            "vega": 0.10,
            "implied_volatility": 0.20
        }]).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

        base_cfg = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-03",
            "initial_capital": 100000.0,
            "index_file_path": index_file,
            "options_dir": options_dir,
            "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30}],
            "entry_filters": {"weekdays": [0]},
            "exit_rules": {"profit_target_pct": 0.5}
        }

        progress_events = []
        def on_progress(event):
            progress_events.append(event)

        s_id = self.store.create_session("Test autonomous loop")
        results = self.orchestrator.run_autonomous_sweep(
            session_id=s_id,
            goal="Test rapid hypothesis loop",
            base_config_dict=base_cfg,
            max_iterations=2,
            store=self.store,
            progress_callback=on_progress
        )

        self.assertEqual(len(results), 2)
        self.assertTrue(len(progress_events) >= 2)
        top = self.store.get_top_hypotheses(limit=5)
        self.assertEqual(len(top), 2)

if __name__ == "__main__":
    unittest.main()
