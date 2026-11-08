import os
import shutil
import tempfile
import unittest
from datetime import date
import polars as pl
from backtester.config import BacktestConfig, LegConfig, EntryFilters, ExitRules, RollRule
from backtester.engine import BacktestEngine
from backtester.portfolio import Leg, Trade

class TestPremiumAndStrikeOrder(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.index_file = os.path.join(self.temp_dir, "index_history.csv")
        self.options_dir = os.path.join(self.temp_dir, "options_parquet")
        os.makedirs(self.options_dir, exist_ok=True)
        
    def tearDown(self):
        shutil.rmtree(self.temp_dir)
        
    def test_strike_ordering_puts(self):
        # Create mock options data where 6400 has delta 0.13 and 5900 has delta 0.20
        # If we sell 0.20 delta put and buy 0.13 delta put:
        # Without constraint: 5900 put (SELL) and 6400 put (BUY) would be chosen (inverted strikes).
        # With constraint: 5900 put (SELL) is selected. Then when looking for 0.13 delta put, 
        # the candidates are filtered to strikes < 5900.
        
        index_df = pl.DataFrame({
            "quote_date": ["2023-10-02"],
            "underlying_last": [5800.0]
        })
        index_df.write_csv(self.index_file)
        
        records = [
            # Strike 5900 Put, delta -0.20
            {"quote_date": date(2023, 10, 2), "underlying_last": 5800.0, "expire_date": date(2023, 11, 2), "strike": 5900.0, "option_type": "P", "bid": 10.0, "ask": 10.2, "last": 10.1, "delta": -0.20, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "implied_volatility": 0.2},
            # Strike 6400 Put, delta -0.13 (inverted delta data)
            {"quote_date": date(2023, 10, 2), "underlying_last": 5800.0, "expire_date": date(2023, 11, 2), "strike": 6400.0, "option_type": "P", "bid": 30.0, "ask": 30.2, "last": 30.1, "delta": -0.13, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "implied_volatility": 0.2},
            # Strike 5700 Put, delta -0.13 (correct lower strike for 0.13 delta)
            {"quote_date": date(2023, 10, 2), "underlying_last": 5800.0, "expire_date": date(2023, 11, 2), "strike": 5700.0, "option_type": "P", "bid": 5.0, "ask": 5.2, "last": 5.1, "delta": -0.13, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "implied_volatility": 0.2},
        ]
        pl.DataFrame(records).write_parquet(os.path.join(self.options_dir, "spx_eod_2023.parquet"))
        
        config = BacktestConfig(
            start_date=date(2023, 10, 2),
            end_date=date(2023, 10, 2),
            initial_capital=100000.0,
            slippage=0.0,
            index_file_path=self.index_file,
            options_dir=self.options_dir,
            legs=[
                LegConfig(action="SELL", option_type="P", target_delta=0.20, target_dte=30),
                LegConfig(action="BUY", option_type="P", target_delta=0.13, target_dte=30)
            ],
            entry_filters=EntryFilters(weekdays=[0])
        )
        
        engine = BacktestEngine(config)
        daily_records, closed_trades = engine.run()
        
        # Verify that a trade was entered, and the strikes are 5900 (SELL) and 5700 (BUY)
        # 6400 should NOT be chosen as the BUY leg despite having delta 0.13, because 6400 > 5900 (violates Put strike ordering)
        self.assertEqual(len(engine.portfolio.active_trades), 1)
        trade = engine.portfolio.active_trades[0]
        self.assertEqual(trade.legs[0].strike, 5900.0)
        self.assertEqual(trade.legs[1].strike, 5700.0)

    def test_zero_price_exclusion(self):
        # Provide one put with delta 0.20 and bid/ask > 0, and another put with delta 0.20 but bid=0, ask=0.
        # The zero price contract should be ignored.
        index_df = pl.DataFrame({
            "quote_date": ["2023-10-02"],
            "underlying_last": 5800.0
        })
        index_df.write_csv(self.index_file)
        
        records = [
            # Strike 5900 Put, delta -0.20, zero price
            {"quote_date": date(2023, 10, 2), "underlying_last": 5800.0, "expire_date": date(2023, 11, 2), "strike": 5900.0, "option_type": "P", "bid": 0.0, "ask": 0.0, "last": 0.0, "delta": -0.20, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "implied_volatility": 0.2},
            # Strike 5850 Put, delta -0.21 (slightly worse delta, but valid price)
            {"quote_date": date(2023, 10, 2), "underlying_last": 5800.0, "expire_date": date(2023, 11, 2), "strike": 5850.0, "option_type": "P", "bid": 8.0, "ask": 8.2, "last": 8.1, "delta": -0.21, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "implied_volatility": 0.2},
        ]
        pl.DataFrame(records).write_parquet(os.path.join(self.options_dir, "spx_eod_2023.parquet"))
        
        config = BacktestConfig(
            start_date=date(2023, 10, 2),
            end_date=date(2023, 10, 2),
            initial_capital=1000000.0,
            slippage=0.0,
            index_file_path=self.index_file,
            options_dir=self.options_dir,
            legs=[
                LegConfig(action="SELL", option_type="P", target_delta=0.20, target_dte=30)
            ],
            entry_filters=EntryFilters(weekdays=[0])
        )
        
        engine = BacktestEngine(config)
        daily_records, closed_trades = engine.run()
        
        # Verify that 5850 is selected (not 5900) because 5900 had a price of 0.0
        self.assertEqual(len(engine.portfolio.active_trades), 1)
        trade = engine.portfolio.active_trades[0]
        self.assertEqual(trade.legs[0].strike, 5850.0)

    def test_min_entry_premium(self):
        # Let's enter a trade. Net premium after slippage:
        # Sell leg mid = 1.00. Slippage = 0.10. Sell entry price = 0.90.
        # Buy leg mid = 0.50. Slippage = 0.10. Buy entry price = 0.60.
        # Net premium after slippage = 0.90 - 0.60 = 0.30.
        # If min_entry_premium = 0.40, this trade should be skipped!
        # If min_entry_premium = 0.20, it should be entered.
        index_df = pl.DataFrame({
            "quote_date": ["2023-10-02"],
            "underlying_last": 5800.0
        })
        index_df.write_csv(self.index_file)
        
        records = [
            {"quote_date": date(2023, 10, 2), "underlying_last": 5800.0, "expire_date": date(2023, 11, 2), "strike": 5900.0, "option_type": "P", "bid": 0.95, "ask": 1.05, "last": 1.0, "delta": -0.20, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "implied_volatility": 0.2},
            {"quote_date": date(2023, 10, 2), "underlying_last": 5800.0, "expire_date": date(2023, 11, 2), "strike": 5700.0, "option_type": "P", "bid": 0.45, "ask": 0.55, "last": 0.5, "delta": -0.13, "gamma": 0.0, "vega": 0.0, "theta": 0.0, "implied_volatility": 0.2},
        ]
        pl.DataFrame(records).write_parquet(os.path.join(self.options_dir, "spx_eod_2023.parquet"))
        
        # Test Case A: min_entry_premium = 0.40 -> skipped!
        config_a = BacktestConfig(
            start_date=date(2023, 10, 2),
            end_date=date(2023, 10, 2),
            initial_capital=100000.0,
            slippage=0.10,
            index_file_path=self.index_file,
            options_dir=self.options_dir,
            legs=[
                LegConfig(action="SELL", option_type="P", target_delta=0.20, target_dte=30),
                LegConfig(action="BUY", option_type="P", target_delta=0.13, target_dte=30)
            ],
            entry_filters=EntryFilters(weekdays=[0], min_entry_premium=0.40)
        )
        engine_a = BacktestEngine(config_a)
        engine_a.run()
        self.assertEqual(len(engine_a.portfolio.active_trades), 0)
        
        # Test Case B: min_entry_premium = 0.20 -> entered!
        config_b = BacktestConfig(
            start_date=date(2023, 10, 2),
            end_date=date(2023, 10, 2),
            initial_capital=100000.0,
            slippage=0.10,
            index_file_path=self.index_file,
            options_dir=self.options_dir,
            legs=[
                LegConfig(action="SELL", option_type="P", target_delta=0.20, target_dte=30),
                LegConfig(action="BUY", option_type="P", target_delta=0.13, target_dte=30)
            ],
            entry_filters=EntryFilters(weekdays=[0], min_entry_premium=0.20)
        )
        engine_b = BacktestEngine(config_b)
        engine_b.run()
        self.assertEqual(len(engine_b.portfolio.active_trades), 1)

    def test_pre_expiration_zero_price_holding(self):
        # Buy an option on Day 1 at 5.0. On Day 2, data returns bid=0, ask=0 (0.0 price).
        # Since it is before expiration, Leg should ignore 0.0 price and keep 5.0.
        leg = Leg(action="BUY", option_type="C", strike=4000.0, expire_date=date(2023, 12, 15), entry_price=5.00, contracts=1)
        
        # Mock daily options chain with zero bid/ask
        df_day = pl.DataFrame([{
            "strike": 4000.0,
            "expire_date": date(2023, 12, 15),
            "option_type": "C",
            "bid": 0.0,
            "ask": 0.0,
            "last": 0.0,
            "delta": 0.50
        }])
        
        # Update price on a day before expiration (e.g. Oct 20)
        leg.update_price(quote_date=date(2023, 10, 20), df_day=df_day)
        
        # Price should remain 5.0 (the entry/previous price), not drop to 0.0
        self.assertEqual(leg.current_price, 5.00)
        
        # Update price on expiration day (Dec 15)
        leg.update_price(quote_date=date(2023, 12, 15), df_day=df_day)
        
        # Price should go to 0.0 on expiration day
        self.assertEqual(leg.current_price, 0.00)
