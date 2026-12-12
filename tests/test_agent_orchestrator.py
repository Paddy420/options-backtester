import unittest
import tempfile
import os
import json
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
        self.orchestrator = StrategyAgentOrchestrator(api_key="", allow_offline_mock=True)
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

        pl.DataFrame([
            {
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
            },
            {
                "quote_date": date(2023, 10, 3),
                "underlying_last": 4280.0,
                "expire_date": date(2023, 11, 3),
                "dte": 31.0,
                "strike": 4200.0,
                "option_type": "P",
                "bid": 1.0,
                "ask": 1.2,
                "last": 1.1,
                "delta": -0.10,
                "gamma": 0.01,
                "theta": -0.05,
                "vega": 0.10,
                "implied_volatility": 0.18
            },
        ]).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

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

        pl.DataFrame([
            {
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
            },
            {
                "quote_date": date(2023, 10, 3),
                "underlying_last": 4280.0,
                "expire_date": date(2023, 11, 3),
                "dte": 31.0,
                "strike": 4200.0,
                "option_type": "P",
                "bid": 1.0,
                "ask": 1.2,
                "last": 1.1,
                "delta": -0.10,
                "gamma": 0.01,
                "theta": -0.05,
                "vega": 0.10,
                "implied_volatility": 0.18
            },
        ]).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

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

        pl.DataFrame([
            {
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
            },
            {
                "quote_date": date(2023, 10, 3),
                "underlying_last": 4280.0,
                "expire_date": date(2023, 11, 3),
                "dte": 31.0,
                "strike": 4200.0,
                "option_type": "P",
                "bid": 1.0,
                "ask": 1.2,
                "last": 1.1,
                "delta": -0.10,
                "gamma": 0.01,
                "theta": -0.05,
                "vega": 0.10,
                "implied_volatility": 0.18
            },
        ]).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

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

        pl.DataFrame([
            {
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
            },
            {
                "quote_date": date(2023, 10, 3),
                "underlying_last": 4280.0,
                "expire_date": date(2023, 11, 3),
                "dte": 31.0,
                "strike": 4200.0,
                "option_type": "P",
                "bid": 1.0,
                "ask": 1.2,
                "last": 1.1,
                "delta": -0.10,
                "gamma": 0.01,
                "theta": -0.05,
                "vega": 0.10,
                "implied_volatility": 0.18
            },
        ]).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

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

    def test_multi_leg_overrides_and_synthesis_merging(self):
        # 1. Verify Iron Condor (4 legs) handles flat target_delta and strike_offset overrides cleanly
        ic_cfg = {
            "legs": [
                {"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 30, "contracts": 1},
                {"action": "BUY", "option_type": "P", "strike_offset": -25.0, "target_dte": 30, "contracts": 1},
                {"action": "SELL", "option_type": "C", "target_delta": 0.20, "target_dte": 30, "contracts": 1},
                {"action": "BUY", "option_type": "C", "strike_offset": 25.0, "target_dte": 30, "contracts": 1},
            ]
        }
        updated_ic = self.orchestrator._apply_config_overrides(
            ic_cfg,
            {"target_delta": 0.15, "strike_offset": 40.0, "target_dte": 45}
        )
        self.assertEqual(updated_ic["legs"][0]["target_delta"], 0.15)
        self.assertEqual(updated_ic["legs"][2]["target_delta"], 0.15)
        self.assertEqual(updated_ic["legs"][1]["strike_offset"], -40.0)
        self.assertEqual(updated_ic["legs"][3]["strike_offset"], 40.0)
        self.assertTrue(all(l["target_dte"] == 45 for l in updated_ic["legs"]))

        # 2. Verify synthesize_strategy merges hypothesis.suggested_changes with synthesis.config_overrides
        hypo = HypothesisProposal(
            hypothesis_text="Test merge",
            economic_rationale="Test rationale",
            suggested_changes={"target_dte": 45, "exit_rules": {"profit_target_pct": 0.50, "stop_loss_pct": 1.50}}
        )
        orig_call = self.orchestrator._call_gemini
        self.orchestrator._call_gemini = lambda p: '{"explanation": "Refined", "config_overrides": {"risk_pct": 0.02, "exit_rules": {"stop_loss_pct": 1.25}}, "policy_code": null}'
        try:
            synth = self.orchestrator.synthesize_strategy(hypo, ic_cfg)
            self.assertEqual(synth.config_overrides["target_dte"], 45)
            self.assertEqual(synth.config_overrides["risk_pct"], 0.02)
            self.assertEqual(synth.config_overrides["exit_rules"]["profit_target_pct"], 0.50)
            self.assertEqual(synth.config_overrides["exit_rules"]["stop_loss_pct"], 1.25)
        finally:
            self.orchestrator._call_gemini = orig_call

    def test_frontend_policy_templates_and_sortino_and_closed_leg_pnl(self):
        from backtester.policies.sandbox import PreFlightValidator
        from backtester.portfolio import Leg, Trade
        from backtester.metrics import calculate_portfolio_metrics

        # 1. Validate frontend policy templates
        vix_sizing_code = """class DynamicVixSizingPolicy:
    def calculate_contracts(self, portfolio, setup, market_data):
        vix = market_data.get("vix", market_data.get("VIX", 18.0))
        equity = portfolio.get_total_equity()
        risk_budget = equity * (0.01 if vix > 25.0 else 0.02)
        risk_per_contract = setup.get("risk_per_contract", 1000.0)
        denom = risk_per_contract if risk_per_contract > 0 else 1000.0
        return max(1, int(risk_budget / denom))"""
        valid_vix, msg_vix, inst_vix = PreFlightValidator.validate(vix_sizing_code)
        self.assertTrue(valid_vix, msg_vix)
        from backtester.portfolio import Portfolio
        mock_port = Portfolio(100000.0)
        self.assertEqual(inst_vix.calculate_contracts(mock_port, {"risk_per_contract": 500.0}, {"vix": 20.0}), 4)
        self.assertEqual(inst_vix.calculate_contracts(mock_port, {"risk_per_contract": 500.0}, {"vix": 30.0}), 2)

        dte_defense_code = """class DteDefenseExitPolicy:
    def evaluate(self, trade, quote_date, chain, market_data):
        if trade.get_dte(quote_date) <= 5:
            return [CloseTradeAction(reason="DTE_DEFENSE_EXIT")]
        return []"""
        valid_dte, msg_dte, inst_dte = PreFlightValidator.validate(dte_defense_code)
        self.assertTrue(valid_dte, msg_dte)

        # 2. Verify Trade.closed_legs_pnl is preserved in get_m2m_pnl() and realized_pnl
        l1 = Leg("SELL", "P", 4200.0, date(2023, 10, 6), 4.0, contracts=1)
        l2 = Leg("BUY", "P", 4150.0, date(2023, 10, 6), 1.5, contracts=1)
        trade = Trade("T_1", date(2023, 10, 2), [l1, l2])
        # Simulate closing leg 2 early at 2.5 (+$100 profit)
        popped = trade.legs.pop(1)
        popped.exit_price = 2.5
        popped.current_price = 2.5
        trade.closed_legs_pnl += popped.get_pnl()
        # Leg 1 expires worthless (+$400 profit)
        l1.exit_price = 0.0
        l1.current_price = 0.0
        self.assertAlmostEqual(trade.get_m2m_pnl(), 500.0)
        self.assertAlmostEqual(trade.realized_pnl, 500.0)

        # 3. Verify sortino_ratio is calculated in calculate_portfolio_metrics
        daily = [
            {"date": date(2023, 10, 2), "equity": 100000.0, "rfr": 0.0},
            {"date": date(2023, 10, 3), "equity": 101000.0, "rfr": 0.0},
            {"date": date(2023, 10, 4), "equity": 100500.0, "rfr": 0.0},
            {"date": date(2023, 10, 5), "equity": 102000.0, "rfr": 0.0},
        ]
        pm = calculate_portfolio_metrics(daily, 100000.0)
        self.assertIn("sortino_ratio", pm)
        self.assertGreater(pm["sortino_ratio"], 0.0)

    def test_fast_path_skips_redundant_synthesis_llm_call(self):
        import threading
        index_file = os.path.join(self.temp_dir, "index_fast.csv")
        options_dir = os.path.join(self.temp_dir, "options_fast")
        os.makedirs(options_dir, exist_ok=True)

        pl.DataFrame({
            "quote_date": ["2023-10-02", "2023-10-03"],
            "underlying_last": [4300.0, 4280.0]
        }).write_csv(index_file)

        pl.DataFrame([
            {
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
            },
            {
                "quote_date": date(2023, 10, 3),
                "underlying_last": 4280.0,
                "expire_date": date(2023, 11, 3),
                "dte": 31.0,
                "strike": 4200.0,
                "option_type": "P",
                "bid": 1.0,
                "ask": 1.2,
                "last": 1.1,
                "delta": -0.10,
                "gamma": 0.01,
                "theta": -0.05,
                "vega": 0.10,
                "implied_volatility": 0.18
            },
        ]).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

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

        llm_calls = []
        orig_call = self.orchestrator._call_gemini

        def counting_gemini(prompt, *args, **kwargs):
            llm_calls.append(prompt)
            return orig_call(prompt, *args, **kwargs)

        self.orchestrator._call_gemini = counting_gemini
        try:
            s_id = self.store.create_session("Fast path LLM count test")
            results = self.orchestrator.run_autonomous_sweep(
                session_id=s_id,
                goal="Optimize Sharpe ratio",
                base_config_dict=base_cfg,
                max_iterations=2,
                store=self.store,
                include_baseline=False,
                focus_areas=["deltas", "exit_rules"]
            )
            self.assertEqual(len(results), 2)
            # 2 calls per iteration (Hypothesize + Critique) + 1 final Phase 4 Session Review = 5 calls (NOT 7)
            self.assertEqual(len(llm_calls), 5)
        finally:
            self.orchestrator._call_gemini = orig_call

    def test_sweep_cancellation_and_policy_clearing_and_nested_chat_params(self):
        import threading
        # 1. Policy clearing in _apply_config_overrides
        cfg_with_pol = {"initial_capital": 100000.0, "policy_code": "class OldPolicy:\n    pass"}
        cleared = self.orchestrator._apply_config_overrides(cfg_with_pol, {"policy_code": None, "risk_pct": 0.02})
        self.assertNotIn("policy_code", cleared)
        self.assertEqual(cleared["risk_pct"], 0.02)

        # 2. Nested entry_filters / exit_rules normalization in discuss_strategy
        nested_reply = """Hier sind die angepassten Filter- und Exit-Parameter:
```json:parameters
{
  "entry_filters": {
    "custom_entry_rules": ["vix < 24"]
  },
  "exit_rules": {
    "profit_target_pct": 0.65,
    "stop_loss_pct": 1.75
  }
}
```
"""
        orig_call = self.orchestrator._call_gemini
        self.orchestrator._call_gemini = lambda p: nested_reply
        try:
            res = self.orchestrator.discuss_strategy("Passe Filter und Exit an", {"initial_capital": 100000.0})
            self.assertEqual(res["suggested_config"]["profit_target_pct"], 0.65)
            self.assertEqual(res["suggested_config"]["stop_loss_pct"], 1.75)
            self.assertEqual(res["suggested_config"]["custom_entry_rules"], ["vix < 24"])
            self.assertIn("profit_target_pct", res["changed_fields"])
            self.assertIn("custom_entry_rules", res["changed_fields"])
        finally:
            self.orchestrator._call_gemini = orig_call

        # 3. Sweep cancellation via cancel_event
        cancel_ev = threading.Event()
        cancel_ev.set()
        s_id = self.store.create_session("Cancelled sweep test")
        results = self.orchestrator.run_autonomous_sweep(
            session_id=s_id,
            goal="Should stop immediately",
            base_config_dict={"initial_capital": 100000.0, "legs": []},
            max_iterations=5,
            store=self.store,
            cancel_event=cancel_ev,
        )
        self.assertEqual(len(results), 0)
        with self.store._get_connection() as conn:
            row = conn.execute("SELECT status FROM sessions WHERE id = ?", (s_id,)).fetchone()
            self.assertEqual(row["status"], "CANCELLED")

    def test_leaderboard_context_injection_in_discuss_and_hypothesis(self):
        # 1. Save a sample run in ExperimentStore
        h_id = self.store.save_hypothesis(
            session_id="studio_manual",
            hypothesis_text="Studio Baseline: 45 DTE 25-pt Put Spread",
            rationale="Manual benchmark run in studio",
            parent_id=None,
            generation=0
        )
        cfg_sample = {
            "initial_capital": 100000.0,
            "legs": [
                {"action": "SELL", "option_type": "P", "target_delta": 0.16, "target_dte": 45, "contracts": 1},
                {"action": "BUY", "option_type": "P", "strike_offset": -25.0, "target_dte": 45, "contracts": 1}
            ],
            "exit_rules": {"profit_target_pct": 0.50, "stop_loss_pct": 2.0}
        }
        self.store.save_run_result(
            hypothesis_id=h_id,
            config_dict=cfg_sample,
            policy_code=None,
            metrics={"sharpe_ratio": 1.75, "cagr": 22.4, "max_drawdown_pct": 6.8, "win_rate": 0.85, "total_trades": 40},
            closed_trades=[],
            shock_results=[]
        )

        # 2. Verify get_leaderboard_context formats properly
        lb_ctx = self.orchestrator.get_leaderboard_context(
            strategy="put_credit_spread",
            exp_store=self.store,
            limit=3
        )
        self.assertIn("1.75", lb_ctx)
        self.assertIn("22.4%", lb_ctx)
        self.assertIn("45 DTE", lb_ctx)
        self.assertIn("Offset -25.0 Pt", lb_ctx)
        self.assertIn("PT 50%", lb_ctx)

        # 3. Verify discuss_strategy includes leaderboard context in prompt
        captured_prompts = []
        orig_call = self.orchestrator._call_gemini
        self.orchestrator._call_gemini = lambda p: captured_prompts.append(p) or "Empfehlung..."
        try:
            self.orchestrator.discuss_strategy(
                user_message="Wie können wir den Spread weiter optimieren?",
                current_config=cfg_sample,
                exp_store=self.store
            )
            self.assertEqual(len(captured_prompts), 1)
            self.assertIn("Prior Leaderboard Benchmarks", captured_prompts[0])
            self.assertIn("1.75", captured_prompts[0])
        finally:
            self.orchestrator._call_gemini = orig_call

        # 4. Verify generate_hypothesis passes leaderboard_context into prompt
        captured_hypo_prompts = []
        orig_invoke = self.orchestrator._invoke_gemini
        self.orchestrator._invoke_gemini = lambda p, **kw: captured_hypo_prompts.append(p) or "{}"
        try:
            self.orchestrator.generate_hypothesis(
                goal="Beat the current benchmark Sharpe",
                base_config=cfg_sample,
                leaderboard_context=lb_ctx
            )
            self.assertEqual(len(captured_hypo_prompts), 1)
            self.assertIn("Historical Benchmark Runs on Leaderboard", captured_hypo_prompts[0])
            self.assertIn("1.75", captured_hypo_prompts[0])
        finally:
            self.orchestrator._invoke_gemini = orig_invoke

    def test_policy_repair_loop_recovers_from_preflight_failure(self):
        from backtester.agent.models import HypothesisProposal

        bad_code = "import os\nclass BadPolicy:\n    def allow_entry(self, quote_date, market_data):\n        return True\n"
        good_code = "class GoodPolicy:\n    def allow_entry(self, quote_date, market_data):\n        return market_data.get('vix', 0) < 30\n"

        prompts_seen = []

        def mock_gemini(prompt):
            prompts_seen.append(prompt)
            if len(prompts_seen) == 1:
                return json.dumps({
                    "explanation": "Initial policy",
                    "config_overrides": {"risk_pct": 0.02},
                    "policy_code": bad_code,
                })
            return json.dumps({
                "explanation": "Fixed policy without os import",
                "config_overrides": {},
                "policy_code": good_code,
            })

        orig_call = self.orchestrator._call_gemini
        self.orchestrator._call_gemini = mock_gemini
        try:
            hypo = HypothesisProposal(
                hypothesis_text="Filter high VIX entries",
                economic_rationale="Avoid vol spikes",
                requires_policy_synthesis=True,
            )
            synthesis = self.orchestrator.synthesize_strategy(hypo, {"initial_capital": 100000.0}, fast_path=False)
            self.assertEqual(len(prompts_seen), 2)
            self.assertIn("Forbidden module import: 'os'", prompts_seen[1])
            self.assertIsNotNone(synthesis.policy_code)
            self.assertIn("GoodPolicy", synthesis.policy_code)
        finally:
            self.orchestrator._call_gemini = orig_call

    def test_config_repair_loop_recovers_from_validation_error(self):
        index_file = os.path.join(self.temp_dir, "index_repair.csv")
        options_dir = os.path.join(self.temp_dir, "options_repair")
        os.makedirs(options_dir, exist_ok=True)
        pl.DataFrame({
            "quote_date": ["2023-10-02", "2023-10-03"],
            "underlying_last": [4300.0, 4280.0],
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
            "implied_volatility": 0.20,
        }]).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

        base_cfg = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-03",
            "initial_capital": 100000.0,
            "index_file_path": index_file,
            "options_dir": options_dir,
            "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30}],
        }

        call_count = {"n": 0}
        repair_prompts = []

        def mock_gemini(prompt, response_schema=None, system_instruction=None):
            call_count["n"] += 1
            schema_name = response_schema.__name__ if response_schema else ""
            if schema_name == "KnowledgeScoutDecision":
                return '{"needed_entry_ids": [], "scout_rationale": "ok"}'
            if schema_name == "HypothesisProposal":
                # Invalid RollRule: missing trigger_value for DTE
                return json.dumps({
                    "hypothesis_text": "Roll at 21 DTE",
                    "economic_rationale": "Avoid gamma",
                    "suggested_changes": {
                        "roll_rules": [{"trigger_event": "DTE", "roll_action": "RECENTER"}]
                    },
                })
            if schema_name == "StrategySynthesis":
                repair_prompts.append(prompt)
                return json.dumps({
                    "explanation": "Added trigger_value for DTE roll",
                    "config_overrides": {
                        "roll_rules": [{"trigger_event": "DTE", "trigger_value": 21.0, "roll_action": "RECENTER", "target_dte": 45}]
                    },
                    "policy_code": None,
                })
            if schema_name == "StrategyCritique":
                return '{"verdict": "PROMISING", "loss_clusters_analysis": "ok"}'
            if schema_name == "SessionReview":
                return '{"verified_best_run_id": 1, "best_run_rationale": "ok", "iteration_budget_exhaustion_analysis": "ok"}'
            return "{}"

        orig_call = self.orchestrator._call_gemini
        self.orchestrator._call_gemini = mock_gemini
        try:
            results = self.orchestrator.run_autonomous_sweep(
                session_id="test_cfg_repair",
                goal="Add 21 DTE roll",
                base_config_dict=base_cfg,
                max_iterations=1,
                store=self.store,
                include_baseline=False,
            )
            self.assertEqual(len(results), 1)
            self.assertEqual(len(repair_prompts), 1)
            self.assertIn("trigger_value", repair_prompts[0])
            self.assertIsNone(results[0]["error"])
        finally:
            self.orchestrator._call_gemini = orig_call

    def test_api_retry_and_error_transparency_without_silent_mock(self):
        # 1. Missing API key with allow_offline_mock=False raises and surfaces api_error in discuss_strategy
        prod_orch = StrategyAgentOrchestrator(api_key="", allow_offline_mock=False, retry_delays=(0.0, 0.0))
        res = prod_orch.discuss_strategy("Suggest parameters", {"initial_capital": 100000.0})
        self.assertIn("api_error", res)
        self.assertIn("GEMINI_API_KEY", res["api_error"])
        self.assertIsNone(res["suggested_config"])

        # 2. Transient 503 error triggers retry and succeeds
        class FakeModels:
            def __init__(self):
                self.calls = 0

            def generate_content(self, model, contents, config):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("503 Service Unavailable")
                return type("Resp", (), {"text": "Recovered response"})()

        class FakeClient:
            def __init__(self):
                self.models = FakeModels()

        prod_orch.client = FakeClient()
        out = prod_orch._call_gemini("Hello")
        self.assertEqual(out, "Recovered response")
        self.assertEqual(prod_orch.client.models.calls, 2)
        self.assertIsNone(prod_orch.last_api_error)

    def test_gemini_developer_api_schema_serialization_uses_response_json_schema(self):
        from google.genai import types, models as gm
        from google.genai._api_client import BaseApiClient
        from google.genai.types import HttpOptions
        from backtester.agent.models import (
            HypothesisProposal,
            StrategySynthesis,
            StrategyCritique,
            KnowledgeScoutDecision,
            SessionReview,
        )

        captured_configs = []

        class CapturingModels:
            def generate_content(self, model, contents, config):
                captured_configs.append(config)
                # Verify real google-genai mldev serialization does NOT fail on additionalProperties
                dummy_api_client = BaseApiClient(vertexai=False, api_key="dummy", http_options=HttpOptions())
                body = gm._GenerateContentConfig_to_mldev(
                    dummy_api_client,
                    types.GenerateContentConfig(**config),
                    {},
                )
                assert "responseJsonSchema" in body
                return type("Resp", (), {"text": "{}"})()

        class CapturingClient:
            def __init__(self):
                self.models = CapturingModels()

        orch = StrategyAgentOrchestrator(api_key="", allow_offline_mock=False, retry_delays=())
        orch.client = CapturingClient()

        for schema_cls in (
            HypothesisProposal,
            StrategySynthesis,
            StrategyCritique,
            KnowledgeScoutDecision,
            SessionReview,
        ):
            orch._call_gemini("Test prompt", response_schema=schema_cls)

        self.assertEqual(len(captured_configs), 5)
        for cfg in captured_configs:
            self.assertIn("response_json_schema", cfg)
            self.assertNotIn("response_schema", cfg)

    def test_discuss_strategy_passes_live_knowledge_tools(self):
        from google.genai import types
        from backtester.knowledge_store import KnowledgeStore

        captured = {}

        class CapturingModels:
            def generate_content(self, model, contents, config):
                captured["contents"] = contents
                captured["config"] = config
                return type("Resp", (), {"text": "Analysiert über KB-Tools."})()

        class CapturingClient:
            def __init__(self):
                self.models = CapturingModels()

        orch = StrategyAgentOrchestrator(api_key="", allow_offline_mock=False, retry_delays=())
        orch.client = CapturingClient()

        kb_dir = os.path.join(self.temp_dir, "kb_tools")
        kb_store = KnowledgeStore(base_dir=kb_dir, db_path=self.db_path)
        entry = kb_store.upsert_hypothesis(
            strategy="put_credit_spread",
            title="Put Spread DTE 30",
            primary_domain="01_entry_and_dte",
            key_finding="30 DTE captured balanced theta decay.",
            body="Detailed dossier notes for H001.",
        )
        entry_id = entry["id"]

        # Attach a temporary experiment run to the store for leaderboard tool execution
        s_id = self.store.create_session("Tool test session")
        h_id = self.store.save_hypothesis(
            session_id=s_id,
            hypothesis_text="Tool test put spread",
            rationale="Verify live tool query",
            parent_id=None,
            generation=0,
        )
        cfg_sample = {
            "initial_capital": 100000.0,
            "legs": [
                {"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 30},
                {"action": "BUY", "option_type": "P", "strike_offset": -25.0, "target_dte": 30},
            ],
        }
        self.store.save_run_result(
            hypothesis_id=h_id,
            config_dict=cfg_sample,
            policy_code=None,
            metrics={"sharpe_ratio": 1.45, "cagr": 14.0, "max_drawdown_pct": 5.0, "win_rate": 0.8, "total_trades": 20},
            closed_trades=[],
            shock_results=[],
        )

        # Ensure _get_kb_store returns our isolated test KB store
        orch.kb_store = kb_store

        res = orch.discuss_strategy(
            user_message="Welche Erkenntnisse haben wir zu put_credit_spread?",
            current_config=cfg_sample,
            exp_store=self.store,
        )
        self.assertEqual(res["reply"], "Analysiert über KB-Tools.")

        cfg = captured["config"]
        self.assertIn("tools", cfg)
        tool_names = [fn.__name__ for fn in cfg["tools"]]
        self.assertEqual(
            tool_names,
            ["search_knowledge_base", "read_knowledge_dossier", "query_leaderboard_benchmarks", "analyze_run_regime"],
        )
        self.assertIsInstance(cfg.get("automatic_function_calling"), types.AutomaticFunctionCallingConfig)
        self.assertEqual(cfg["automatic_function_calling"].maximum_remote_calls, 4)

        # Verify tool callables actually execute cleanly against KnowledgeStore & ExperimentStore
        search_fn, read_fn, lb_fn, _regime_fn = cfg["tools"]
        hits = search_fn(query="30 DTE", strategy="put_credit_spread")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["id"], entry_id)

        dossier = read_fn(entry_id=entry_id, strategy="put_credit_spread")
        self.assertIn("Detailed dossier notes for H001.", dossier["body"])

        lb_text = lb_fn(strategy="put_credit_spread", limit=3)
        self.assertIn("1.45", lb_text)

    def test_autonomous_sweep_explicit_branching_via_parent_run_id(self):
        index_file = os.path.join(self.temp_dir, "spx_branch.csv")
        options_dir = os.path.join(self.temp_dir, "options_parquet_branch")
        os.makedirs(options_dir, exist_ok=True)

        pl.DataFrame({
            "quote_date": ["2023-10-02", "2023-10-03"],
            "underlying_last": [4300.0, 4280.0],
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
            "implied_volatility": 0.20,
        }]).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

        base_cfg = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-03",
            "initial_capital": 100000.0,
            "risk_pct": 0.01,
            "index_file_path": index_file,
            "options_dir": options_dir,
            "legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.25, "target_dte": 30}],
            "entry_filters": {"weekdays": [0]},
            "exit_rules": {"profit_target_pct": 0.50},
        }

        seen_histories = []
        orig_hypo = self.orchestrator.generate_hypothesis
        orig_synth = self.orchestrator.synthesize_strategy

        def mock_hypo(**kwargs):
            hist = kwargs.get("session_history") or []
            seen_histories.append(list(hist))
            if len(hist) <= 1:
                return HypothesisProposal(
                    hypothesis_text="Test 5% risk sizing",
                    economic_rationale="Explore higher risk_pct",
                    expected_impact="Higher exposure",
                    target_domain="position_sizing",
                )
            # Iteration 2 explicitly branches back to baseline run_id (results[0])
            baseline_run_id = hist[0]["run_id"]
            return HypothesisProposal(
                hypothesis_text="Branch back to baseline and set PT 65%",
                economic_rationale="Isolate profit target from baseline",
                expected_impact="Better risk-adjusted return",
                target_domain="exit_take_profit",
                parent_run_id=baseline_run_id,
            )

        syntheses = [
            StrategySynthesis(explanation="Set risk_pct to 0.05", config_overrides={"risk_pct": 0.05}),
            StrategySynthesis(explanation="Set profit_target_pct to 0.65", config_overrides={"profit_target_pct": 0.65}),
        ]
        synth_idx = {"i": 0}

        def mock_synth(hypo, cfg, **kwargs):
            idx = synth_idx["i"]
            synth_idx["i"] += 1
            return syntheses[min(idx, len(syntheses) - 1)]

        self.orchestrator.generate_hypothesis = mock_hypo
        self.orchestrator.synthesize_strategy = mock_synth
        try:
            s_id = self.store.create_session("Test explicit branching")
            results = self.orchestrator.run_autonomous_sweep(
                session_id=s_id,
                goal="Test explicit parent_run_id branching",
                base_config_dict=base_cfg,
                max_iterations=2,
                store=self.store,
                include_baseline=True,
            )
            self.assertEqual(len(results), 3)
            baseline_run_id = results[0]["run_id"]
            self.assertIsNotNone(baseline_run_id)
            # Iteration 1 modifies risk_pct to 0.05 and becomes default parent (sharpe 0.0 >= 0.0)
            self.assertEqual(results[1]["config"]["risk_pct"], 0.05)
            self.assertEqual(results[1]["parent_run_id"], baseline_run_id)
            # Iteration 2 branched back to baseline via parent_run_id, so risk_pct MUST revert to 0.01
            self.assertEqual(results[2]["parent_run_id"], baseline_run_id)
            self.assertEqual(results[2]["config"]["risk_pct"], 0.01)
            self.assertEqual(results[2]["config"]["exit_rules"]["profit_target_pct"], 0.65)
            # Verify session_history seen by Iteration 2 included run_id & parent_run_id
            self.assertEqual(seen_histories[1][1]["parent_run_id"], baseline_run_id)
        finally:
            self.orchestrator.generate_hypothesis = orig_hypo
            self.orchestrator.synthesize_strategy = orig_synth


if __name__ == "__main__":
    unittest.main()
