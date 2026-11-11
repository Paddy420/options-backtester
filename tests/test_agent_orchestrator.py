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

    def test_discuss_strategy_parameter_extraction(self):
        # Mock _call_gemini to return spread width and margin guardrail parameters
        mock_reply = """Hier ist meine Empfehlung für einen 25-Punkte Bull Put Spread mit Margin-Deckelung:

```json:parameters
{
  "margin_mode": "REG_T",
  "max_margin_usage_pct": 0.75,
  "earn_interest": true,
  "legs": [
    {"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 30, "contracts": 1},
    {"action": "BUY", "option_type": "P", "strike_offset": -25.0, "target_dte": 30, "contracts": 1}
  ]
}
```
"""
        orig_call = self.orchestrator._call_gemini
        self.orchestrator._call_gemini = lambda p: mock_reply
        try:
            res = self.orchestrator.discuss_strategy(
                user_message="Erstelle einen 25 Punkte weiten SPX Put Spread mit maximal 75% Margin",
                current_config={"initial_capital": 100000.0}
            )
            self.assertIsNotNone(res["suggested_config"])
            cfg = res["suggested_config"]
            self.assertEqual(cfg["margin_mode"], "REG_T")
            self.assertEqual(cfg["max_margin_usage_pct"], 0.75)
            self.assertTrue(cfg["earn_interest"])
            self.assertEqual(len(cfg["legs"]), 2)
            self.assertEqual(cfg["legs"][1]["strike_offset"], -25.0)
            self.assertIn("max_margin_usage_pct", res["changed_fields"])
            self.assertIn("legs", res["changed_fields"])
        finally:
            self.orchestrator._call_gemini = orig_call

    def test_discuss_strategy_custom_rules_extraction(self):
        mock_reply = """Ich habe die Entry- und Exit-Filter mit deinen gewünschten SMA- und ATR-Regeln konfiguriert:

```json:parameters
{
  "custom_entry_rules": [
    "(price - sma(200)) / atr(14) < 13",
    "vix < 25"
  ],
  "custom_exit_rules": [
    "delta >= 0.30 and loss_pct > 20"
  ]
}
```
"""
        orig_call = self.orchestrator._call_gemini
        self.orchestrator._call_gemini = lambda p: mock_reply
        try:
            res = self.orchestrator.discuss_strategy(
                user_message="Filtere Einstiege auf maximal 13 ATRs über SMA 200 und steige bei Delta 0.30 aus",
                current_config={"initial_capital": 100000.0}
            )
            self.assertIsNotNone(res["suggested_config"])
            cfg = res["suggested_config"]
            self.assertIn("custom_entry_rules", cfg)
            self.assertEqual(len(cfg["custom_entry_rules"]), 2)
            self.assertEqual(cfg["custom_entry_rules"][0], "(price - sma(200)) / atr(14) < 13")
            self.assertEqual(len(cfg["custom_exit_rules"]), 1)
            self.assertIn("custom_entry_rules", res["changed_fields"])
            self.assertIn("custom_exit_rules", res["changed_fields"])
        finally:
            self.orchestrator._call_gemini = orig_call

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

    def test_autonomous_sweep_with_baseline_and_focus_areas(self):
        index_file = os.path.join(self.temp_dir, "index_history2.csv")
        options_dir = os.path.join(self.temp_dir, "options_parquet2")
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
            "strategy_name": "SPX 25-Delta Put",
            "start_date": "2023-10-02",
            "end_date": "2023-10-03",
            "initial_capital": 100000.0,
            "index_file_path": index_file,
            "options_dir": options_dir,
            "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30}],
            "entry_filters": {"weekdays": [0]},
            "exit_rules": {"profit_target_pct": 0.5}
        }

        s_id = self.store.create_session("Test baseline loop")
        results = self.orchestrator.run_autonomous_sweep(
            session_id=s_id,
            goal="Optimiere Put Spreads",
            base_config_dict=base_cfg,
            max_iterations=2,
            store=self.store,
            include_baseline=True,
            focus_areas=["exit_rules", "deltas"]
        )

        # Baseline (iteration 0) + 2 iterations = 3 total results
        self.assertEqual(len(results), 3)
        self.assertTrue(results[0]["is_baseline"])
        self.assertEqual(results[0]["iteration"], 0)
        self.assertIn("Ausgangs", results[0]["hypothesis"])
        self.assertFalse(results[1]["is_baseline"])
        self.assertEqual(results[1]["iteration"], 1)
        self.assertIn("config", results[1])
        self.assertIsNotNone(results[1]["delta_vs_baseline"])

    def test_autonomous_sweep_with_conflicting_legs_and_kpi_presence(self):
        index_file = os.path.join(self.temp_dir, "index_history3.csv")
        options_dir = os.path.join(self.temp_dir, "options_parquet3")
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

        # Base config with frontend-like conflicting delta & offset, mode field, and top-level overrides
        base_cfg = {
            "strategy_name": "SPX Bull Put Spread Raw",
            "start_date": "2023-10-02",
            "end_date": "2023-10-03",
            "initial_capital": 100000.0,
            "index_file_path": index_file,
            "options_dir": options_dir,
            "legs": [
                {"action": "SELL", "option_type": "P", "mode": "DELTA", "target_delta": 0.20, "target_dte": 30, "contracts": 1},
                {"action": "BUY", "option_type": "P", "mode": "OFFSET", "target_delta": 0.20, "strike_offset": -25.0, "target_dte": 30, "contracts": 1}
            ],
            "entry_filters": {"weekdays": [0]},
            "exit_rules": {"profit_target_pct": 0.5, "stop_loss_pct": 2.0}
        }

        s_id = self.store.create_session("Test sanitize loop")
        results = self.orchestrator.run_autonomous_sweep(
            session_id=s_id,
            goal="Optimiere Put Spreads",
            base_config_dict=base_cfg,
            max_iterations=1,
            store=self.store,
            include_baseline=True
        )

        self.assertEqual(len(results), 2)
        for r in results:
            self.assertIn("cagr", r)
            self.assertIn("win_rate", r)
            self.assertIn("sharpe_ratio", r)
            self.assertIn("max_drawdown_pct", r)
            # Max drawdown must never be 100.0 or -100.0 when no catastrophic loss occurred
            self.assertNotEqual(r["max_drawdown_pct"], 100.0)
            self.assertNotEqual(r["max_drawdown_pct"], -100.0)
            self.assertIsNone(r.get("error"))

    def test_cumulative_evolution_across_sweep_iterations(self):
        index_file = os.path.join(self.temp_dir, "index_history_cum.csv")
        options_dir = os.path.join(self.temp_dir, "options_parquet_cum")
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
            "exit_rules": {"profit_target_pct": 0.50}
        }

        # Iteration 1 mutates target_dte -> 45; Iteration 2 mutates profit_target_pct -> 0.65
        syntheses = [
            StrategySynthesis(explanation="Set DTE to 45", config_overrides={"target_dte": 45}),
            StrategySynthesis(explanation="Set Profit Target to 65%", config_overrides={"profit_target_pct": 0.65}),
        ]
        call_idx = {"i": 0}
        orig_synth = self.orchestrator.synthesize_strategy

        def mock_synth(hypo, cfg):
            idx = call_idx["i"]
            call_idx["i"] += 1
            return syntheses[min(idx, len(syntheses) - 1)]

        self.orchestrator.synthesize_strategy = mock_synth
        try:
            s_id = self.store.create_session("Test cumulative evolution")
            results = self.orchestrator.run_autonomous_sweep(
                session_id=s_id,
                goal="Test cumulative evolution",
                base_config_dict=base_cfg,
                max_iterations=2,
                store=self.store,
                include_baseline=False
            )
            self.assertEqual(len(results), 2)
            # Iteration 1 should have target_dte == 45
            self.assertEqual(results[0]["config"]["legs"][0]["target_dte"], 45)
            # Iteration 2 should retain target_dte == 45 from Iteration 1 AND apply profit_target_pct == 0.65
            self.assertEqual(results[1]["config"]["legs"][0]["target_dte"], 45)
            self.assertEqual(results[1]["config"]["exit_rules"]["profit_target_pct"], 0.65)
        finally:
            self.orchestrator.synthesize_strategy = orig_synth

    def test_discuss_strategy_roll_rules_and_json_parsing(self):
        # Verify _parse_json_object handles surrounding prose
        prose_wrapped = 'Here is my analysis:\n```json\n{"hypothesis_text": "Test", "economic_rationale": "VRP", "suggested_changes": {"risk_pct": 0.02}}\n```\nLet me know!'
        parsed = self.orchestrator._parse_json_object(prose_wrapped)
        self.assertEqual(parsed["hypothesis_text"], "Test")
        self.assertEqual(parsed["suggested_changes"]["risk_pct"], 0.02)

        # Verify discuss_strategy extracts roll_rules and min_entry_premium
        mock_reply = """Ich empfehle eine Roll-Regel bei 21 DTE:
```json:parameters
{
  "min_entry_premium": 1.25,
  "roll_rules": [
    {"trigger_event": "DTE", "trigger_value": 21, "roll_action": "ROLL_OUT", "target_dte": 45}
  ]
}
```
"""
        orig_call = self.orchestrator._call_gemini
        self.orchestrator._call_gemini = lambda p: mock_reply
        try:
            res = self.orchestrator.discuss_strategy("Füge eine Roll-Regel hinzu", {"initial_capital": 100000.0})
            self.assertIsNotNone(res["suggested_config"])
            self.assertIn("roll_rules", res["changed_fields"])
            self.assertIn("min_entry_premium", res["changed_fields"])
        finally:
            self.orchestrator._call_gemini = orig_call

if __name__ == "__main__":
    unittest.main()
