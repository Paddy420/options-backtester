import os
import shutil
import tempfile
import unittest
from datetime import date, timedelta
import polars as pl
from backtester.config import BacktestConfig, LegConfig, EntryFilters, ExitRules, RollRule
from backtester.engine import BacktestEngine
from backtester.api import run_backtest_service
from backtester.portfolio import Leg, Trade

class TestRollStrategies(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.index_file = os.path.join(self.temp_dir, "index_history.csv")
        self.options_dir = os.path.join(self.temp_dir, "options_parquet")
        os.makedirs(self.options_dir, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def test_pydantic_roll_validation(self):
        # 1. max_roll_delta must only be set when roll_action is ROLL_CREDIT
        with self.assertRaises(ValueError):
            RollRule(trigger_event="DTE", trigger_value=21, roll_action="RECENTER", max_roll_delta=0.35)
            
        # 2. trigger_rule must be set when trigger_event is CUSTOM
        with self.assertRaises(ValueError):
            RollRule(trigger_event="CUSTOM", roll_action="RECENTER")
            
        # 3. trigger_value must be set when trigger_event is not CUSTOM/UNDERLYING_TOUCH
        with self.assertRaises(ValueError):
            RollRule(trigger_event="DTE", roll_action="RECENTER")

        # Valid configurations should pass
        r1 = RollRule(trigger_event="DTE", trigger_value=21, roll_action="RECENTER")
        self.assertEqual(r1.roll_action, "RECENTER")
        
        r2 = RollRule(trigger_event="UNDERLYING_TOUCH", roll_action="ROLL_CREDIT", max_roll_delta=0.35)
        self.assertEqual(r2.max_roll_delta, 0.35)

    def test_dte_roll_execution(self):
        # Create mock index history: 5 days
        dates_list = ["2023-10-02", "2023-10-03", "2023-10-04", "2023-10-05", "2023-10-06"]
        index_df = pl.DataFrame({
            "quote_date": dates_list,
            "underlying_last": [4300.0] * 5
        })
        index_df.write_csv(self.index_file)

        # Create option chains:
        # Day 1 (Oct 2): Entry option has expiry Nov 3 (32 DTE)
        # Day 4 (Oct 5): Option DTE drops to 29 DTE
        # We will set a roll rule with trigger DTE = 30. So on Oct 5 (DTE 29), it should roll.
        # Rolled option should be at a further expiry, e.g. Dec 8 (approx 64 DTE from quote_date)
        records = []
        for dt_str in dates_list:
            q_date = date.fromisoformat(dt_str)
            
            # Original Option (Nov 3 expiration)
            dte1 = (date(2023, 11, 3) - q_date).days
            records.append({
                "quote_date": q_date,
                "underlying_last": 4300.0,
                "expire_date": date(2023, 11, 3),
                "dte": float(dte1),
                "strike": 4200.0,
                "option_type": "P",
                "bid": 2.0, "ask": 2.2, "last": 2.1,
                "volume": 100, "implied_volatility": 0.18,
                "delta": -0.25, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
            })
            
            # Rolled Option (Dec 8 expiration)
            dte2 = (date(2023, 12, 8) - q_date).days
            records.append({
                "quote_date": q_date,
                "underlying_last": 4300.0,
                "expire_date": date(2023, 12, 8),
                "dte": float(dte2),
                "strike": 4200.0,
                "option_type": "P",
                "bid": 4.0, "ask": 4.2, "last": 4.1,
                "volume": 100, "implied_volatility": 0.18,
                "delta": -0.25, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
            })

        options_df = pl.DataFrame(records)
        options_df.write_parquet(os.path.join(self.options_dir, "spx_eod_2023.parquet"))

        # Setup configuration with a roll rule for DTE <= 30
        config_dict = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-06",
            "initial_capital": 10000.0,
            "slippage": 0.0,
            "index_file_path": self.index_file,
            "options_dir": self.options_dir,
            "legs": [
                {
                    "action": "SELL",
                    "option_type": "P",
                    "target_delta": 0.25,
                    "target_dte": 32,
                    "contracts": 1
                }
            ],
            "entry_filters": {
                "weekdays": [0] # Mon only
            },
            "exit_rules": {
                "profit_target_pct": None,
                "stop_loss_pct": None,
                "dte_limit": 10
            },
            "roll_rules": [
                {
                    "trigger_event": "DTE",
                    "trigger_value": 30.0,
                    "roll_action": "ROLL_OUT",
                    "target_dte": 64
                }
            ],
            "max_margin_usage_pct": 10.0
        }

        res = run_backtest_service(config_dict)
        
        # Verify roll execution
        # Entered trade 1 on Monday (Oct 2)
        # On Tuesday (Oct 3, DTE=31): Hold
        # On Wednesday (Oct 4, DTE=30): Triggers roll! DTE <= 30.
        # Trade 1 closes, Trade 2 is entered.
        self.assertEqual(len(res.trades), 2)
        
        t1 = res.trades[0]
        t2 = res.trades[1]
        
        self.assertEqual(t1.status, "CLOSED")
        self.assertEqual(t1.exit_reason, "Rolled (DTE -> ROLL_OUT)")
        self.assertEqual(t1.exit_date, date(2023, 10, 4))
        self.assertEqual(t1.rolled_to, t2.id)
        
        self.assertEqual(t2.status, "OPEN") # At the end of backtest on Oct 6
        self.assertEqual(t2.rolled_from, t1.id)
        self.assertEqual(t2.legs[0].expire_date, date(2023, 12, 8))

    def test_roll_credit_and_delta_guardrail(self):
        # Create mock index history
        dates_list = ["2023-10-02", "2023-10-03"]
        index_df = pl.DataFrame({
            "quote_date": dates_list,
            "underlying_last": [4300.0, 4190.0]
        })
        index_df.write_csv(self.index_file)

        # Day 1 (Oct 2): underlying = 4300. Short Put at 4200 strike (mid = 2.10)
        # Day 2 (Oct 3): underlying drops to 4190. Option gets touched (spot 4190 <= 4200 strike).
        # We roll out to Dec 8 expiration (closest to target DTE 60) for a credit.
        # At Dec 8 expiration:
        # Strike 4200: mid = 8.10
        # Strike 4150: mid = 5.10
        # Strike 4100: mid = 2.10
        # Exit cost of current Put on Day 2: mid is 5.10.
        # If we roll to 4200: credit = 8.10 - 5.10 = +3.00 (credit)
        # If we roll to 4150: credit = 5.10 - 5.10 = 0.00 (flat, credit >= 0)
        # If we roll to 4100: credit = 2.10 - 5.10 = -3.00 (debit, invalid)
        # Furthest OTM strike with credit >= 0 should be 4150 strike!
        records = []
        for i, dt_str in enumerate(dates_list):
            q_date = date.fromisoformat(dt_str)
            
            # Original Option (Nov 3 expiry)
            records.append({
                "quote_date": q_date,
                "underlying_last": index_df["underlying_last"][i],
                "expire_date": date(2023, 11, 3),
                "dte": float((date(2023, 11, 3) - q_date).days),
                "strike": 4200.0,
                "option_type": "P",
                "bid": [2.0, 5.0][i], "ask": [2.2, 5.2][i], "last": [2.1, 5.1][i],
                "volume": 100, "implied_volatility": 0.18,
                "delta": [-0.25, -0.40][i], "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
            })
            
            # Rolled options (Dec 8 expiry)
            # Strikes 4200, 4150, 4100
            for strike, (bid, ask) in [(4200.0, (8.0, 8.2)), (4150.0, (5.0, 5.2)), (4100.0, (2.0, 2.2))]:
                records.append({
                    "quote_date": q_date,
                    "underlying_last": index_df["underlying_last"][i],
                    "expire_date": date(2023, 12, 8),
                    "dte": float((date(2023, 12, 8) - q_date).days),
                    "strike": strike,
                    "option_type": "P",
                    "bid": bid, "ask": ask, "last": (bid+ask)/2,
                    "volume": 100, "implied_volatility": 0.18,
                    "delta": -0.20, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
                })

        options_df = pl.DataFrame(records)
        options_df.write_parquet(os.path.join(self.options_dir, "spx_eod_2023.parquet"))

        # Setup configuration with UNDERLYING_TOUCH and ROLL_CREDIT
        config_dict = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-03",
            "initial_capital": 10000.0,
            "slippage": 0.0,
            "index_file_path": self.index_file,
            "options_dir": self.options_dir,
            "legs": [
                {
                    "action": "SELL",
                    "option_type": "P",
                    "target_delta": 0.25,
                    "target_dte": 32,
                    "contracts": 1
                }
            ],
            "entry_filters": {
                "weekdays": [0]
            },
            "exit_rules": {
                "profit_target_pct": None,
                "stop_loss_pct": None,
                "dte_limit": 10
            },
            "roll_rules": [
                {
                    "trigger_event": "UNDERLYING_TOUCH",
                    "roll_action": "ROLL_CREDIT",
                    "target_dte": 60,
                    "max_roll_delta": 0.45
                }
            ],
            "max_margin_usage_pct": 10.0
        }

        # 1. Run with max_roll_delta = 0.45 (underlying_last = 4220, delta is -0.40. Since 0.40 < 0.45, it should roll!)
        res = run_backtest_service(config_dict)
        self.assertEqual(len(res.trades), 2)
        self.assertEqual(res.trades[0].exit_reason, "Rolled (UNDERLYING_TOUCH -> ROLL_CREDIT)")
        # verify rolled to strike 4150 (furthest OTM that maintains credit)
        self.assertEqual(res.trades[1].legs[0].strike, 4150.0)

        # 2. Run with max_roll_delta = 0.35 (underlying_last = 4220, delta is -0.40. Since 0.40 >= 0.35, it should NOT roll!)
        config_dict["roll_rules"][0]["max_roll_delta"] = 0.35
        res_guardrail = run_backtest_service(config_dict)
        # Should not roll, hence only 1 trade (still open)
        self.assertEqual(len(res_guardrail.trades), 1)
        self.assertEqual(res_guardrail.trades[0].status, "OPEN")

    def test_roll_credit_multi_expiration_scan(self):
        # Create mock index history
        dates_list = ["2023-10-02", "2023-10-03"]
        index_df = pl.DataFrame({
            "quote_date": dates_list,
            "underlying_last": [4300.0, 4190.0]
        })
        index_df.write_csv(self.index_file)

        # We will create two expirations on Day 2:
        # Exp A: 2023-11-02 (30 DTE on Oct 3)
        # Exp B: 2023-12-02 (60 DTE on Oct 3)
        #
        # Exit cost of current option on Oct 3: 5.10
        # Target Delta: 0.10
        #
        # Exp A (30 DTE):
        # - Strike 4200: mid = 4.50 (credit = 4.50 - 5.10 = -0.60 -> debit)
        # - Strike 4100 (closest to 0.10 delta): mid = 1.00 (credit = 1.00 - 5.10 = -4.10 -> debit)
        # -> Exp A is rejected because we cannot roll for a credit.
        #
        # Exp B (60 DTE):
        # - Strike 4200: mid = 8.50 (credit = 8.50 - 5.10 = +3.40)
        # - Strike 4100 (closest to 0.10 delta, say delta = -0.10): mid = 5.20 (credit = 5.20 - 5.10 = +0.10 -> credit >= 0)
        # - Strike 4050 (delta = -0.05): mid = 2.10 (credit = 2.10 - 5.10 = -3.00 -> debit)
        # -> Exp B yields a credit at strike 4100!
        
        records = []
        for i, dt_str in enumerate(dates_list):
            q_date = date.fromisoformat(dt_str)
            
            # Original Option (Nov 3 expiry)
            records.append({
                "quote_date": q_date,
                "underlying_last": index_df["underlying_last"][i],
                "expire_date": date(2023, 11, 3),
                "dte": float((date(2023, 11, 3) - q_date).days),
                "strike": 4200.0,
                "option_type": "P",
                "bid": [2.0, 5.0][i], "ask": [2.2, 5.2][i], "last": [2.1, 5.1][i],
                "volume": 100, "implied_volatility": 0.18,
                "delta": [-0.25, -0.40][i], "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
            })
            
            # Exp A (Nov 2 expiry, 30 DTE on Oct 3)
            # Strike 4200, 4100
            for strike, (bid, ask), delta in [(4200.0, (4.4, 4.6), -0.35), (4100.0, (0.9, 1.1), -0.10)]:
                records.append({
                    "quote_date": q_date,
                    "underlying_last": index_df["underlying_last"][i],
                    "expire_date": date(2023, 11, 2),
                    "dte": float((date(2023, 11, 2) - q_date).days),
                    "strike": strike,
                    "option_type": "P",
                    "bid": bid, "ask": ask, "last": (bid+ask)/2,
                    "volume": 100, "implied_volatility": 0.18,
                    "delta": delta, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
                })
                
            # Exp B (Dec 2 expiry, 60 DTE on Oct 3)
            # Strike 4200, 4100, 4050
            for strike, (bid, ask), delta in [(4200.0, (8.4, 8.6), -0.28), (4100.0, (5.1, 5.3), -0.10), (4050.0, (2.0, 2.2), -0.05)]:
                records.append({
                    "quote_date": q_date,
                    "underlying_last": index_df["underlying_last"][i],
                    "expire_date": date(2023, 12, 2),
                    "dte": float((date(2023, 12, 2) - q_date).days),
                    "strike": strike,
                    "option_type": "P",
                    "bid": bid, "ask": ask, "last": (bid+ask)/2,
                    "volume": 100, "implied_volatility": 0.18,
                    "delta": delta, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
                })

        options_df = pl.DataFrame(records)
        options_df.write_parquet(os.path.join(self.options_dir, "spx_eod_2023.parquet"))

        # Setup configuration with multi-expiration Credit Roll
        config_dict = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-03",
            "initial_capital": 10000.0,
            "slippage": 0.0,
            "index_file_path": self.index_file,
            "options_dir": self.options_dir,
            "legs": [
                {
                    "action": "SELL",
                    "option_type": "P",
                    "target_delta": 0.25,
                    "target_dte": 32,
                    "contracts": 1
                }
            ],
            "entry_filters": {
                "weekdays": [0]
            },
            "exit_rules": {
                "profit_target_pct": None,
                "stop_loss_pct": None,
                "dte_limit": 10
            },
            "roll_rules": [
                {
                    "trigger_event": "UNDERLYING_TOUCH",
                    "roll_action": "ROLL_CREDIT",
                    "target_dte": 30,
                    "max_target_dte": 60,
                    "target_delta": 0.10
                }
            ],
            "max_margin_usage_pct": 99.0
        }

        res = run_backtest_service(config_dict)
        
        # Verify it rolled successfully to Exp B (Dec 2 expiry) and strike 4100
        self.assertEqual(len(res.trades), 2)
        t1 = res.trades[0]
        t2 = res.trades[1]
        
        self.assertEqual(t1.exit_reason, "Rolled (UNDERLYING_TOUCH -> ROLL_CREDIT)")
        self.assertEqual(t2.legs[0].expire_date, date(2023, 12, 2))
        self.assertEqual(t2.legs[0].strike, 4100.0)
    def test_roll_delta_difference_preservation(self):
        # Create mock index history
        dates_list = ["2023-10-02", "2023-10-03"]
        index_df = pl.DataFrame({
            "quote_date": dates_list,
            "underlying_last": [4300.0, 4190.0]
        })
        index_df.write_csv(self.index_file)

        # Day 1 (Oct 2): underlying = 4300. 
        # Day 2 (Oct 3): underlying drops to 4190. Option gets touched.
        # Original: Short 4200 Put (delta -0.20), Long 4150 Put (delta -0.13). Strike width = 50.
        # Rolled expiry Dec 8 (60 DTE from Oct 3).
        # We target short delta 0.30 (Strike 4100).
        # Original delta difference = 0.20 - 0.13 = 0.07.
        # Rolled long target delta = 0.30 - 0.07 = 0.23.
        # We set Strike 4060 to have delta -0.23, and Strike 4050 to have delta -0.20.
        # If we maintain delta difference, the long strike selected should be 4060.
        # If we maintain strike width (50 points), the long strike selected would be 4050.
        records = []
        for i, dt_str in enumerate(dates_list):
            q_date = date.fromisoformat(dt_str)
            
            # Original Short Put (Strike 4200)
            records.append({
                "quote_date": q_date,
                "underlying_last": index_df["underlying_last"][i],
                "expire_date": date(2023, 11, 3),
                "dte": float((date(2023, 11, 3) - q_date).days),
                "strike": 4200.0,
                "option_type": "P",
                "bid": [8.0, 15.0][i], "ask": [8.2, 15.2][i], "last": [8.1, 15.1][i],
                "volume": 100, "implied_volatility": 0.18,
                "delta": -0.20, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
            })
            
            # Original Long Put (Strike 4150)
            records.append({
                "quote_date": q_date,
                "underlying_last": index_df["underlying_last"][i],
                "expire_date": date(2023, 11, 3),
                "dte": float((date(2023, 11, 3) - q_date).days),
                "strike": 4150.0,
                "option_type": "P",
                "bid": [3.0, 8.0][i], "ask": [3.2, 8.2][i], "last": [3.1, 8.1][i],
                "volume": 100, "implied_volatility": 0.18,
                "delta": -0.13, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
            })
            
            # Rolled options (Dec 8 expiry)
            # Strikes 4100 (delta -0.30), 4060 (delta -0.23), 4050 (delta -0.20)
            for strike, (bid, ask), delta in [
                (4100.0, (12.0, 12.2), -0.30), 
                (4060.0, (4.8, 5.0), -0.23), 
                (4050.0, (4.0, 4.2), -0.20)
            ]:
                records.append({
                    "quote_date": q_date,
                    "underlying_last": index_df["underlying_last"][i],
                    "expire_date": date(2023, 12, 8),
                    "dte": float((date(2023, 12, 8) - q_date).days),
                    "strike": strike,
                    "option_type": "P",
                    "bid": bid, "ask": ask, "last": (bid+ask)/2,
                    "volume": 100, "implied_volatility": 0.18,
                    "delta": delta, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
                })

        options_df = pl.DataFrame(records)
        options_df.write_parquet(os.path.join(self.options_dir, "spx_eod_2023.parquet"))

        # Setup configuration with Credit Spread (SELL 0.20, BUY 0.13)
        config_dict = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-03",
            "initial_capital": 100000.0,
            "slippage": 0.0,
            "index_file_path": self.index_file,
            "options_dir": self.options_dir,
            "legs": [
                {
                    "action": "SELL",
                    "option_type": "P",
                    "target_delta": 0.20,
                    "target_dte": 32,
                    "contracts": 1
                },
                {
                    "action": "BUY",
                    "option_type": "P",
                    "target_delta": 0.13,
                    "target_dte": 32,
                    "contracts": 1
                }
            ],
            "entry_filters": {
                "weekdays": [0]
            },
            "exit_rules": {
                "profit_target_pct": None,
                "stop_loss_pct": None,
                "dte_limit": 10
            },
            "roll_rules": [
                {
                    "trigger_event": "UNDERLYING_TOUCH",
                    "roll_action": "ROLL_CREDIT",
                    "target_dte": 60,
                    "target_delta": 0.30
                }
            ],
            "max_margin_usage_pct": 10.0
        }

        res = run_backtest_service(config_dict)
        self.assertEqual(len(res.trades), 2)
        rolled_trade = res.trades[1]
        
        # Verify the rolled trade strikes:
        # Short leg should be 4100
        # Long leg should be 4060 (preserving the 0.07 delta difference)
        short_strike = None
        long_strike = None
        for leg in rolled_trade.legs:
            if leg.action == "SELL":
                short_strike = leg.strike
            else:
                long_strike = leg.strike
                
        self.assertEqual(short_strike, 4100.0)
        self.assertEqual(long_strike, 4060.0)  # If it failed to preserve delta difference, it would be 4050

    def test_recenter_keep_expiration(self):
        # Create mock index history: 2 days
        dates_list = ["2023-10-02", "2023-10-03"]
        index_df = pl.DataFrame({
            "quote_date": dates_list,
            "underlying_last": [4300.0, 4190.0]
        })
        index_df.write_csv(self.index_file)

        # Day 1: underlying = 4300. Short Put 4200 (delta -0.20), Long Put 4150 (delta -0.13). Expiry = Nov 3 (32 DTE)
        # Day 2: underlying = 4190. Short Put gets touched.
        # We roll with RECENTER + keep_expiration = True.
        # The new position should recenter back to 20/13 delta, but keep the SAME expiration (Nov 3).
        # On Nov 3 (at new spot 4190):
        # Strike 4090: delta = -0.20
        # Strike 4040: delta = -0.13
        records = []
        for i, dt_str in enumerate(dates_list):
            q_date = date.fromisoformat(dt_str)
            
            # Original Short Put (Strike 4200, Expiry Nov 3)
            records.append({
                "quote_date": q_date,
                "underlying_last": index_df["underlying_last"][i],
                "expire_date": date(2023, 11, 3),
                "dte": float((date(2023, 11, 3) - q_date).days),
                "strike": 4200.0,
                "option_type": "P",
                "bid": [8.0, 15.0][i], "ask": [8.2, 15.2][i], "last": [8.1, 15.1][i],
                "volume": 100, "implied_volatility": 0.18,
                "delta": [-0.20, -0.45][i], "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
            })
            
            # Original Long Put (Strike 4150, Expiry Nov 3)
            records.append({
                "quote_date": q_date,
                "underlying_last": index_df["underlying_last"][i],
                "expire_date": date(2023, 11, 3),
                "dte": float((date(2023, 11, 3) - q_date).days),
                "strike": 4150.0,
                "option_type": "P",
                "bid": [3.0, 8.0][i], "ask": [3.2, 8.2][i], "last": [3.1, 8.1][i],
                "volume": 100, "implied_volatility": 0.18,
                "delta": [-0.13, -0.30][i], "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
            })
            
            # New strikes at same expiration Nov 3 (for Day 2)
            for strike, delta in [(4090.0, -0.20), (4040.0, -0.13)]:
                records.append({
                    "quote_date": q_date,
                    "underlying_last": index_df["underlying_last"][i],
                    "expire_date": date(2023, 11, 3),
                    "dte": float((date(2023, 11, 3) - q_date).days),
                    "strike": strike,
                    "option_type": "P",
                    "bid": 2.0, "ask": 2.2, "last": 2.1,
                    "volume": 100, "implied_volatility": 0.18,
                    "delta": delta, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
                })

            # Also provide a different expiration (Dec 8) to prove it was NOT selected
            for strike, delta in [(4090.0, -0.20), (4040.0, -0.13)]:
                records.append({
                    "quote_date": q_date,
                    "underlying_last": index_df["underlying_last"][i],
                    "expire_date": date(2023, 12, 8),
                    "dte": float((date(2023, 12, 8) - q_date).days),
                    "strike": strike,
                    "option_type": "P",
                    "bid": 4.0, "ask": 4.2, "last": 4.1,
                    "volume": 100, "implied_volatility": 0.18,
                    "delta": delta, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "rho": 0.0
                })

        options_df = pl.DataFrame(records)
        options_df.write_parquet(os.path.join(self.options_dir, "spx_eod_2023.parquet"))

        config_dict = {
            "start_date": "2023-10-02",
            "end_date": "2023-10-03",
            "initial_capital": 100000.0,
            "slippage": 0.0,
            "index_file_path": self.index_file,
            "options_dir": self.options_dir,
            "legs": [
                {
                    "action": "SELL",
                    "option_type": "P",
                    "target_delta": 0.20,
                    "target_dte": 32,
                    "contracts": 1
                },
                {
                    "action": "BUY",
                    "option_type": "P",
                    "target_delta": 0.13,
                    "target_dte": 32,
                    "contracts": 1
                }
            ],
            "entry_filters": {
                "weekdays": [0]
            },
            "exit_rules": {
                "profit_target_pct": None,
                "stop_loss_pct": None,
                "dte_limit": 10
            },
            "roll_rules": [
                {
                    "trigger_event": "UNDERLYING_TOUCH",
                    "roll_action": "RECENTER",
                    "keep_expiration": True
                }
            ],
            "max_margin_usage_pct": 10.0
        }

        res = run_backtest_service(config_dict)
        self.assertEqual(len(res.trades), 2)
        rolled_trade = res.trades[1]
        
        # Verify it recentered strikes on the SAME expiration date (Nov 3)
        self.assertEqual(rolled_trade.legs[0].expire_date, date(2023, 11, 3))
        
        short_strike = None
        long_strike = None
        for leg in rolled_trade.legs:
            if leg.action == "SELL":
                short_strike = leg.strike
            else:
                long_strike = leg.strike
                
        self.assertEqual(short_strike, 4090.0)
        self.assertEqual(long_strike, 4040.0)

if __name__ == "__main__":
    unittest.main()

