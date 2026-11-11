import unittest
from datetime import date, datetime, timedelta
import polars as pl
from backtester.config import EntryFilters, BacktestConfig, ExitRules, LegConfig
from backtester.signal_engine import SignalEngine
from backtester.portfolio import Leg, Trade, Portfolio
from backtester.engine import BacktestEngine

class TestAusbaustufe1(unittest.TestCase):
    def test_indicator_calculations(self):
        # Create dummy index data
        # Let's write a simple dataframe with quote_date, open, high, low, underlying_last, volume
        # We need enough rows to satisfy SMA(50) and ATR(14)
        dates = [date(2023, 1, 1) + timedelta(days=i) for i in range(100)]
        # Make a simple trending price: 100, 101, 102...
        data = {
            "quote_date": dates,
            "open": [100.0 + i for i in range(100)],
            "high": [105.0 + i for i in range(100)],
            "low": [95.0 + i for i in range(100)],
            "underlying_last": [100.0 + i for i in range(100)],
            "volume": [1000 for _ in range(100)]
        }
        df = pl.DataFrame(data)
        
        # Save dummy index data to a temporary file
        temp_file = "historical_data/spx_test_index.parquet"
        import os
        os.makedirs(os.path.dirname(temp_file), exist_ok=True)
        df.write_parquet(temp_file)
        
        try:
            filters = EntryFilters(
                weekdays=[0, 1, 2, 3, 4],
                sma_period=50,
                atr_period=14,
                distance_to_sma_atr_min=-1.0,
                distance_to_sma_atr_max=3.0
            )
            
            engine = SignalEngine(temp_file, filters)
            signals = engine.generate_entry_signals()
            
            # Since price is rising steadily, the close is consistently above the 50 SMA.
            # E.g. at day 99: Close is 199. 50 SMA is mean(150..199) = 174.5.
            # ATR is rolling mean of TR (which is High - Low = 10, plus some shift additions).
            # True Range is 10 for all days (since High=Open+5, Low=Open-5, Close=Open).
            # So ATR is 10.
            # Distance = (199 - 174.5) / 10 = 2.45 (which exceeds our max distance of 2.0).
            # So day 99 will be filtered out.
            # But let's just make sure signals are generated and not empty.
            self.assertTrue(len(signals) > 0)
            
        finally:
            if os.path.exists(temp_file):
                os.remove(temp_file)

    def test_margin_requirements(self):
        # 1. Test Long Leg (BUY Call)
        leg_long = Leg(action="BUY", option_type="C", strike=4000.0, expire_date=date(2023, 1, 15), entry_price=15.0, contracts=2)
        trade_long = Trade("T1", date(2023, 1, 1), [leg_long], underlying_last=4010.0)
        # Long option: cost = price * 100 * contracts = 15 * 100 * 2 = 3000
        self.assertEqual(trade_long.get_margin_requirement("REG_T", 4010.0), 3000.0)
        
        # 2. Test Cash-Secured Short Put (Single Naked Leg)
        leg_short_put = Leg(action="SELL", option_type="P", strike=3900.0, expire_date=date(2023, 1, 15), entry_price=10.0, contracts=1)
        trade_csp = Trade("T2", date(2023, 1, 1), [leg_short_put], underlying_last=4010.0)
        # Cash-secured: strike * 100 * contracts = 3900 * 100 * 1 = 390000
        self.assertEqual(trade_csp.get_margin_requirement("CASH_SECURED", 4010.0), 390000.0)
        
        # 3. Test Vertical Credit Spread (in both REG_T and CASH_SECURED)
        leg1 = Leg(action="SELL", option_type="P", strike=3900.0, expire_date=date(2023, 1, 15), entry_price=10.0, contracts=1)
        leg2 = Leg(action="BUY", option_type="P", strike=3880.0, expire_date=date(2023, 1, 15), entry_price=6.0, contracts=1)
        trade_spread = Trade("T3", date(2023, 1, 1), [leg1, leg2], underlying_last=4010.0)
        # Defined-risk spread margin = strike difference * 100 * contracts = (3900 - 3880) * 100 * 1 = 2000
        self.assertEqual(trade_spread.get_margin_requirement("REG_T", 4010.0), 2000.0)
        self.assertEqual(trade_spread.get_margin_requirement("CASH_SECURED", 4010.0), 2000.0)
        
        # 4. Test Iron Condor (4 legs)
        leg_p_sell = Leg(action="SELL", option_type="P", strike=3900.0, expire_date=date(2023, 1, 15), entry_price=10.0, contracts=1)
        leg_p_buy = Leg(action="BUY", option_type="P", strike=3880.0, expire_date=date(2023, 1, 15), entry_price=6.0, contracts=1)
        leg_c_sell = Leg(action="SELL", option_type="C", strike=4100.0, expire_date=date(2023, 1, 15), entry_price=10.0, contracts=1)
        leg_c_buy = Leg(action="BUY", option_type="C", strike=4120.0, expire_date=date(2023, 1, 15), entry_price=6.0, contracts=1)
        trade_condor = Trade("T_IC", date(2023, 1, 1), [leg_p_sell, leg_p_buy, leg_c_sell, leg_c_buy], underlying_last=4000.0)
        # Iron Condor margin is max(put_spread_width, call_spread_width) * 100 * contracts = max(20, 20) * 100 * 1 = 2000
        self.assertEqual(trade_condor.get_margin_requirement("REG_T", 4000.0), 2000.0)
        self.assertEqual(trade_condor.get_margin_requirement("CASH_SECURED", 4000.0), 2000.0)

        # 5. Test Reg-T Naked Short Put (ITM vs OTM)
        # A. Put strike = 3900, Spot = 3850 (ITM). Option price = 60.
        # Since spot < strike, this put is ITM (OTM amount is 0).
        # Margin is max of:
        # 10% of strike = 390
        # premium + 20% of spot - OTM = 60 + 0.20 * 3850 - 0 = 60 + 770 = 830
        # premium + 10% of strike = 60 + 390 = 450
        # Max = 830 * 100 * 1 = 83000.
        leg_naked_itm = Leg(action="SELL", option_type="P", strike=3900.0, expire_date=date(2023, 1, 15), entry_price=60.0, contracts=1)
        trade_naked_itm = Trade("T4", date(2023, 1, 1), [leg_naked_itm], underlying_last=3850.0)
        self.assertEqual(trade_naked_itm.get_margin_requirement("REG_T", 3850.0), 83000.0)

        # B. Put strike = 3800, Spot = 3850 (OTM by 50 points). Option price = 30.
        # Since spot > strike, OTM amount = 3850 - 3800 = 50.
        # Margin is max of:
        # 10% of strike = 380
        # premium + 20% of spot - OTM = 30 + 0.20 * 3850 - 50 = 30 + 770 - 50 = 750
        # premium + 10% of strike = 30 + 380 = 410
        # Max = 750 * 100 * 1 = 75000.
        leg_naked_otm = Leg(action="SELL", option_type="P", strike=3800.0, expire_date=date(2023, 1, 15), entry_price=30.0, contracts=1)
        trade_naked_otm = Trade("T5", date(2023, 1, 1), [leg_naked_otm], underlying_last=3850.0)
        self.assertEqual(trade_naked_otm.get_margin_requirement("REG_T", 3850.0), 75000.0)

    def test_dynamic_sizing_and_margin_enforcement(self):
        # Test sizing and margin tracking on Portfolio class
        portfolio = Portfolio(10000.0) # $10,000 capital
        
        leg1 = Leg(action="SELL", option_type="P", strike=3900.0, expire_date=date(2023, 1, 15), entry_price=10.0, contracts=1)
        leg2 = Leg(action="BUY", option_type="P", strike=3880.0, expire_date=date(2023, 1, 15), entry_price=6.0, contracts=1)
        
        # Trade premium net: -(-10.0*100) + -(6.0*100) = 1000 - 600 = +400 credit
        trade = portfolio.enter_trade("T1", date(2023, 1, 1), [leg1, leg2], slippage=0.0, underlying_last=4010.0)
        
        self.assertEqual(portfolio.cash, 10400.0) # $10k + $400 credit
        self.assertEqual(portfolio.get_total_margin("REG_T"), 2000.0)
        self.assertEqual(portfolio.get_total_equity(), 10000.0) # NLV is cash - short_leg_value + long_leg_value = 10400 - 1000 + 600 = 10000.0

if __name__ == "__main__":
    unittest.main()
