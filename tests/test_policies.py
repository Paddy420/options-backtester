import unittest
from datetime import date
import polars as pl

from backtester.policies import (
    PreFlightValidator,
    StaticSizingPolicy,
    RiskPctSizingPolicy,
    DynamicVixSizingPolicy,
    WeekdayFilterPolicy,
    VixRegimeFilterPolicy,
    CompositeFilterPolicy,
    StandardExitPolicy,
    DeltaTriggerRollPolicy,
    DteTriggerRollPolicy,
    CompositeAdjustmentPolicy,
    CloseTradeAction,
    RollTradeAction
)

class MockLeg:
    def __init__(self, action, opt_type, strike, expire_date, delta, contracts=1):
        self.action = action
        self.option_type = opt_type
        self.strike = strike
        self.expire_date = expire_date
        self.delta = delta
        self.contracts = contracts
        self.entry_price = 3.0
        self.current_price = 2.0

class MockTrade:
    def __init__(self, pnl=50.0, dte=20, short_delta=0.35, net_credit=200.0):
        self.id = "T_MOCK_1"
        self.legs = [
            MockLeg("SELL", "P", 4000.0, date(2023, 11, 3), short_delta),
            MockLeg("BUY", "P", 3950.0, date(2023, 11, 3), -0.15)
        ]
        self._pnl = pnl
        self._dte = dte
        self.initial_net_premium = net_credit

    def get_m2m_pnl(self):
        return self._pnl

    def get_dte(self, quote_date):
        return self._dte

class MockPortfolio:
    def __init__(self, equity=100000.0):
        self.equity = equity

    def get_total_equity(self):
        return self.equity

class TestPolicies(unittest.TestCase):

    def test_sizing_policies(self):
        portfolio = MockPortfolio(100000.0)
        setup = {"risk_per_contract": 500.0}

        # Static sizing
        static_s = StaticSizingPolicy(contracts=3)
        self.assertEqual(static_s.calculate_contracts(portfolio, setup, {}), 3)

        # Risk percentage sizing (1% of 100k = $1000 / $500 = 2 contracts)
        risk_s = RiskPctSizingPolicy(risk_pct=0.01)
        self.assertEqual(risk_s.calculate_contracts(portfolio, setup, {}), 2)

        # Dynamic VIX sizing (low VIX = full risk, extreme VIX = scale down)
        vix_s = DynamicVixSizingPolicy(base_risk_pct=0.02, vix_threshold=25.0, extreme_vix_threshold=35.0)
        # VIX 18: 2% of 100k = $2000 / $500 = 4 contracts
        self.assertEqual(vix_s.calculate_contracts(portfolio, setup, {"vix": 18.0}), 4)
        # VIX 28: high VIX -> 50% scale -> 1% of 100k = $1000 / $500 = 2 contracts
        self.assertEqual(vix_s.calculate_contracts(portfolio, setup, {"vix": 28.0}), 2)
        # VIX 40: extreme VIX -> 25% scale -> 0.5% of 100k = $500 / $500 = 1 contract
        self.assertEqual(vix_s.calculate_contracts(portfolio, setup, {"vix": 40.0}), 1)

    def test_filter_policies(self):
        # Monday = 0, Friday = 4
        mon_filter = WeekdayFilterPolicy([0, 2, 4])
        self.assertTrue(mon_filter.allow_entry(date(2023, 10, 2), {}))   # Monday
        self.assertFalse(mon_filter.allow_entry(date(2023, 10, 3), {}))  # Tuesday

        # VIX regime filter
        vix_filter = VixRegimeFilterPolicy(min_vix=15.0, max_vix=30.0)
        self.assertTrue(vix_filter.allow_entry(date(2023, 10, 2), {"vix": 20.0}))
        self.assertFalse(vix_filter.allow_entry(date(2023, 10, 2), {"vix": 12.0}))
        self.assertFalse(vix_filter.allow_entry(date(2023, 10, 2), {"vix": 35.0}))

        # Composite filter
        composite = CompositeFilterPolicy([mon_filter, vix_filter])
        self.assertTrue(composite.allow_entry(date(2023, 10, 2), {"vix": 20.0}))
        self.assertFalse(composite.allow_entry(date(2023, 10, 3), {"vix": 20.0}))
        self.assertFalse(composite.allow_entry(date(2023, 10, 2), {"vix": 12.0}))

    def test_adjustment_policies(self):
        quote_date = date(2023, 10, 13)
        chain = pl.DataFrame()

        # Profit target exit: initial credit $200.00 (2.00 pts * 100), target 50% -> pnl >= $100
        trade_winning = MockTrade(pnl=120.0, dte=25, short_delta=0.15, net_credit=200.0)
        exit_policy = StandardExitPolicy(profit_target_pct=0.50, stop_loss_pct=2.00, dte_limit=2)
        actions = exit_policy.evaluate(trade_winning, quote_date, chain, {})
        self.assertEqual(len(actions), 1)
        self.assertIsInstance(actions[0], CloseTradeAction)
        self.assertIn("Profit Target", actions[0].reason)

        # Delta trigger roll
        trade_threatened = MockTrade(pnl=-50.0, dte=25, short_delta=0.36, net_credit=200.0)
        delta_roll = DeltaTriggerRollPolicy(trigger_delta=0.30, target_dte=35, roll_action="RECENTER")
        actions = delta_roll.evaluate(trade_threatened, quote_date, chain, {})
        self.assertEqual(len(actions), 1)
        self.assertIsInstance(actions[0], RollTradeAction)
        self.assertEqual(actions[0].action_type, "RECENTER")
        self.assertEqual(actions[0].target_dte, 35)

        # Composite adjustment priority (Roll before Exit or vice versa)
        comp_adj = CompositeAdjustmentPolicy([delta_roll, exit_policy])
        actions = comp_adj.evaluate(trade_threatened, quote_date, chain, {})
        self.assertEqual(len(actions), 1)
        self.assertIsInstance(actions[0], RollTradeAction)

    def test_preflight_validator_valid_policy(self):
        valid_code = """
class VixSkewAdjustmentPolicy:
    def evaluate(self, trade, quote_date, chain, market_data):
        vix = market_data.get("vix", 20.0)
        short_delta = 0.0
        for leg in trade.legs:
            if leg.action == "SELL":
                short_delta = abs(leg.delta)
                break
        if vix > 30.0 and short_delta > 0.25:
            return [RollTradeAction(action_type="ROLL_CREDIT", target_dte=45, min_roll_premium=0.5)]
        return []
"""
        is_valid, msg, instance = PreFlightValidator.validate(valid_code)
        self.assertTrue(is_valid, f"Validation failed: {msg}")
        self.assertIsNotNone(instance)

    def test_preflight_validator_security_blocks(self):
        # Test forbidden module
        bad_code_import = """
import os
class MaliciousPolicy:
    def evaluate(self, trade, quote_date, chain, market_data):
        os.system("echo hacked")
        return []
"""
        is_valid, msg, _ = PreFlightValidator.validate(bad_code_import)
        self.assertFalse(is_valid)
        self.assertIn("Forbidden module import", msg)

        # Test forbidden call
        bad_code_eval = """
class EvalPolicy:
    def evaluate(self, trade, quote_date, chain, market_data):
        eval("1+1")
        return []
"""
        is_valid, msg, _ = PreFlightValidator.validate(bad_code_eval)
        self.assertFalse(is_valid)
        self.assertIn("Forbidden function call", msg)

        # Test forbidden dunder attribute access
        bad_code_dunder = """
class DunderEscapePolicy:
    def evaluate(self, trade, quote_date, chain, market_data):
        x = ().__class__.__bases__
        return []
"""
        is_valid, msg, _ = PreFlightValidator.validate(bad_code_dunder)
        self.assertFalse(is_valid)
        self.assertIn("Forbidden dunder attribute access", msg)

    def test_standard_exit_policy_with_real_trade(self):
        from backtester.portfolio import Leg, Trade
        leg = Leg(action="SELL", option_type="P", strike=4000.0, expire_date=date(2023, 11, 3), entry_price=2.0, contracts=1)
        leg.current_price = 1.0  # +$100 PnL on $200 initial credit (50% profit)
        real_trade = Trade("T_REAL_1", date(2023, 10, 2), [leg])
        self.assertEqual(real_trade.initial_net_premium, 200.0)
        self.assertEqual(real_trade.get_m2m_pnl(), 100.0)

        exit_policy = StandardExitPolicy(profit_target_pct=0.50, stop_loss_pct=2.00, dte_limit=2)
        actions = exit_policy.evaluate(real_trade, date(2023, 10, 13), pl.DataFrame(), {})
        self.assertEqual(len(actions), 1)
        self.assertIsInstance(actions[0], CloseTradeAction)
        self.assertIn("Profit Target (50%)", actions[0].reason)

    def test_preflight_validator_runtime_crash_caught(self):
        # Runtime division by zero
        crash_code = """
class CrashingPolicy:
    def evaluate(self, trade, quote_date, chain, market_data):
        return 1 / 0
"""
        is_valid, msg, _ = PreFlightValidator.validate(crash_code)
        self.assertFalse(is_valid)
        self.assertIn("Smoke test failed", msg)

    def test_engine_integration_with_agent_policy_code(self):
        import tempfile
        import os
        import shutil
        from backtester.config import BacktestConfig, LegConfig, EntryFilters, ExitRules
        from backtester.engine import BacktestEngine

        temp_dir = tempfile.mkdtemp()
        try:
            index_file = os.path.join(temp_dir, "index_history.csv")
            options_dir = os.path.join(temp_dir, "options_parquet")
            os.makedirs(options_dir, exist_ok=True)

            pl.DataFrame({
                "quote_date": ["2023-10-02", "2023-10-03", "2023-10-04"],
                "underlying_last": [4300.0, 4280.0, 4310.0]
            }).write_csv(index_file)

            records = []
            exp_date = date(2023, 11, 3)
            for d_str, und in [("2023-10-02", 4300.0), ("2023-10-03", 4280.0), ("2023-10-04", 4310.0)]:
                q_d = date.fromisoformat(d_str)
                records.append({
                    "quote_date": q_d,
                    "underlying_last": und,
                    "expire_date": exp_date,
                    "dte": float((exp_date - q_d).days),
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
                })
            pl.DataFrame(records).write_parquet(os.path.join(options_dir, "spx_eod_2023.parquet"))

            # Agent generated policy that exits when DTE <= 31
            agent_policy_code = """
class EarlyDteExitPolicy:
    def evaluate(self, trade, quote_date, chain, market_data):
        if trade.get_dte(quote_date) <= 31:
            return [CloseTradeAction(reason="Agent Early DTE Exit")]
        return []
"""
            config = BacktestConfig(
                start_date=date(2023, 10, 2),
                end_date=date(2023, 10, 4),
                initial_capital=100000.0,
                index_file_path=index_file,
                options_dir=options_dir,
                legs=[LegConfig(action="SELL", option_type="P", target_delta=0.25, target_dte=30)],
                entry_filters=EntryFilters(weekdays=[0]), # Monday entry
                exit_rules=ExitRules(profit_target_pct=None, stop_loss_pct=None, dte_limit=None),
                policy_code=agent_policy_code
            )

            engine = BacktestEngine(config)
            daily_records, closed_trades = engine.run()

            # Trade entered on Oct 02 (Monday) with DTE 32.
            # On Oct 03 (Tuesday), DTE is 31 -> Agent policy triggers CloseTradeAction!
            self.assertEqual(len(closed_trades), 1)
            self.assertEqual(closed_trades[0].exit_reason, "Agent Early DTE Exit")
            self.assertEqual(closed_trades[0].exit_date, date(2023, 10, 3))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_preflight_validator_blocks_infinite_loops_with_timeout(self):
        loop_in_eval = """
class InfiniteEvalPolicy:
    def evaluate(self, trade, quote_date, chain, market_data):
        while True:
            pass
        return []
"""
        is_valid, msg, inst = PreFlightValidator.validate(loop_in_eval, timeout_sec=0.05)
        self.assertFalse(is_valid)
        self.assertIsNone(inst)
        self.assertIn("timed out", msg.lower())

        loop_in_compile = """
while True:
    pass
class InfiniteTopLevelPolicy:
    def allow_entry(self, quote_date, market_data):
        return True
"""
        is_valid2, msg2, inst2 = PreFlightValidator.validate(loop_in_compile, timeout_sec=0.05)
        self.assertFalse(is_valid2)
        self.assertIsNone(inst2)
        self.assertIn("timed out", msg2.lower())

    def test_preflight_validator_restricts_backtester_submodule_imports(self):
        bad_submod = """
from backtester.experiment_store import ExperimentStore
class BadSubmodPolicy:
    def allow_entry(self, quote_date, market_data):
        return True
"""
        is_valid, msg, _ = PreFlightValidator.validate(bad_submod)
        self.assertFalse(is_valid)
        self.assertIn("Unauthorized module import", msg)

        bad_sandbox = """
from backtester.policies import sandbox
class BadSandboxPolicy:
    def allow_entry(self, quote_date, market_data):
        return True
"""
        is_valid_sb, msg_sb, _ = PreFlightValidator.validate(bad_sandbox)
        self.assertFalse(is_valid_sb)
        self.assertIn("Unauthorized import", msg_sb)

        # AST check allows backtester.policies.base
        PreFlightValidator.validate_code_ast("from backtester.policies.base import CloseTradeAction")

if __name__ == "__main__":
    unittest.main()
