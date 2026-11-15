import unittest
from datetime import date
from backtester.portfolio import Leg, Trade, Portfolio

class TestMarginModes(unittest.TestCase):
    def test_vertical_spread_margin_reg_t_and_cash_secured(self):
        # 25-point Bull Put Spread: Sell 5000 P, Buy 4975 P
        exp = date(2023, 6, 16)
        legs = [
            Leg(action="SELL", option_type="P", strike=5000.0, expire_date=exp, entry_price=15.0, contracts=2),
            Leg(action="BUY", option_type="P", strike=4975.0, expire_date=exp, entry_price=10.0, contracts=2)
        ]
        trade = Trade("T_SPREAD", date(2023, 5, 1), legs, underlying_last=5050.0)
        
        # In both REG_T and CASH_SECURED, spread margin must be defined risk:
        # width * 100 * contracts = 25 * 100 * 2 = 5000.0
        margin_reg_t = trade.get_margin_requirement("REG_T", 5050.0)
        margin_cash = trade.get_margin_requirement("CASH_SECURED", 5050.0)
        
        self.assertEqual(margin_reg_t, 5000.0)
        self.assertEqual(margin_cash, 5000.0)

    def test_iron_condor_margin_reg_t_and_cash_secured(self):
        # Iron Condor: 25-pt Put Spread and 25-pt Call Spread
        exp = date(2023, 6, 16)
        legs = [
            Leg(action="SELL", option_type="P", strike=4900.0, expire_date=exp, entry_price=10.0, contracts=3),
            Leg(action="BUY", option_type="P", strike=4875.0, expire_date=exp, entry_price=6.0, contracts=3),
            Leg(action="SELL", option_type="C", strike=5100.0, expire_date=exp, entry_price=10.0, contracts=3),
            Leg(action="BUY", option_type="C", strike=5125.0, expire_date=exp, entry_price=6.0, contracts=3)
        ]
        trade = Trade("T_CONDOR", date(2023, 5, 1), legs, underlying_last=5000.0)
        
        # Max of the two wings * 100 * contracts = max(25, 25) * 100 * 3 = 7500.0
        self.assertEqual(trade.get_margin_requirement("REG_T", 5000.0), 7500.0)
        self.assertEqual(trade.get_margin_requirement("CASH_SECURED", 5000.0), 7500.0)

    def test_strangle_margin_reg_t(self):
        # Short Strangle: Sell 4900 P (entry 10) & Sell 5100 C (entry 12), spot 5000
        exp = date(2023, 6, 16)
        p_leg = Leg(action="SELL", option_type="P", strike=4900.0, expire_date=exp, entry_price=10.0, contracts=1)
        c_leg = Leg(action="SELL", option_type="C", strike=5100.0, expire_date=exp, entry_price=12.0, contracts=1)
        trade = Trade("T_STRANGLE", date(2023, 5, 1), [p_leg, c_leg], underlying_last=5000.0)
        
        # Put OTM: 5000 - 4900 = 100
        # Put naked: max(0.10*4900=490, 10 + 0.20*5000 - 100 = 910, 10 + 0.10*4900 = 500) = 910
        # Call OTM: 5100 - 5000 = 100
        # Call naked: max(0.10*5100=510, 12 + 0.20*5000 - 100 = 912, 12 + 0.10*5000 = 512) = 912
        # Call naked > Put naked (912 > 910)
        # Margin = (912 + 10) * 100 * 1 = 922 * 100 = 92200.0
        margin = trade.get_margin_requirement("REG_T", 5000.0)
        self.assertEqual(margin, 92200.0)

    def test_otm_relief_put_and_call(self):
        exp = date(2023, 6, 16)
        # Put 200 pts OTM (strike 4800, spot 5000)
        put_leg = Leg(action="SELL", option_type="P", strike=4800.0, expire_date=exp, entry_price=8.0, contracts=1)
        trade_p = Trade("T_P", date(2023, 5, 1), [put_leg], underlying_last=5000.0)
        # OTM relief = 200
        # naked = max(480, 8 + 1000 - 200 = 808, 8 + 480 = 488) = 808
        self.assertEqual(trade_p.get_margin_requirement("REG_T", 5000.0), 80800.0)

        # Call 200 pts OTM (strike 5200, spot 5000)
        call_leg = Leg(action="SELL", option_type="C", strike=5200.0, expire_date=exp, entry_price=8.0, contracts=1)
        trade_c = Trade("T_C", date(2023, 5, 1), [call_leg], underlying_last=5000.0)
        # OTM relief = 200
        # naked = max(520, 8 + 1000 - 200 = 808, 8 + 500 = 508) = 808
        self.assertEqual(trade_c.get_margin_requirement("REG_T", 5000.0), 80800.0)

    def test_cross_trade_pmcc_diagonal_netting(self):
        # Sub-Strategy 1: Long LEAPS Call 4800 C (entry 350.0, exp 2024-05-17)
        # Sub-Strategy 2: Short Call 5100 C (entry 15.0, exp 2023-06-16)
        portfolio = Portfolio(initial_capital=100000.0)
        long_leg = Leg(action="BUY", option_type="C", strike=4800.0, expire_date=date(2024, 5, 17), entry_price=350.0, contracts=1)
        short_leg = Leg(action="SELL", option_type="C", strike=5100.0, expire_date=date(2023, 6, 16), entry_price=15.0, contracts=1)
        portfolio.enter_trade("T_LONG", date(2023, 5, 1), [long_leg], slippage=0.0, underlying_last=5000.0, strategy_id="sub1")
        portfolio.enter_trade("T_SHORT", date(2023, 5, 1), [short_leg], slippage=0.0, underlying_last=5000.0, strategy_id="sub2")

        # Long Call covers Short Call -> only long debit value (350 * 100 = 35000) is required in both modes
        self.assertEqual(portfolio.get_total_margin("REG_T", spot_price=5000.0), 35000.0)
        self.assertEqual(portfolio.get_total_margin("CASH_SECURED", spot_price=5000.0), 35000.0)

    def test_cross_trade_diagonal_inverted_strikes_and_put_diagonal(self):
        portfolio = Portfolio(initial_capital=100000.0)
        # Call diagonal where long strike (5150) > short strike (5100) -> adds 50-pt strike gap
        long_c = Leg(action="BUY", option_type="C", strike=5150.0, expire_date=date(2024, 5, 17), entry_price=120.0, contracts=1)
        short_c = Leg(action="SELL", option_type="C", strike=5100.0, expire_date=date(2023, 6, 16), entry_price=15.0, contracts=1)
        portfolio.enter_trade("T_LC", date(2023, 5, 1), [long_c], slippage=0.0, underlying_last=5000.0)
        portfolio.enter_trade("T_SC", date(2023, 5, 1), [short_c], slippage=0.0, underlying_last=5000.0)
        self.assertEqual(portfolio.get_total_margin("REG_T", spot_price=5000.0), (120.0 + 50.0) * 100.0)

        # Put diagonal where long strike (5100) >= short strike (4900) -> covered, only long debit
        p2 = Portfolio(initial_capital=100000.0)
        long_p = Leg(action="BUY", option_type="P", strike=5100.0, expire_date=date(2024, 5, 17), entry_price=220.0, contracts=1)
        short_p = Leg(action="SELL", option_type="P", strike=4900.0, expire_date=date(2023, 6, 16), entry_price=12.0, contracts=1)
        p2.enter_trade("T_LP", date(2023, 5, 1), [long_p], slippage=0.0, underlying_last=5000.0)
        p2.enter_trade("T_SP", date(2023, 5, 1), [short_p], slippage=0.0, underlying_last=5000.0)
        self.assertEqual(p2.get_total_margin("REG_T", spot_price=5000.0), 22000.0)

    def test_shorter_dated_long_does_not_cover_longer_dated_short(self):
        portfolio = Portfolio(initial_capital=200000.0)
        long_leg = Leg(action="BUY", option_type="C", strike=4800.0, expire_date=date(2023, 6, 16), entry_price=220.0, contracts=1)
        short_leg = Leg(action="SELL", option_type="C", strike=5200.0, expire_date=date(2023, 9, 15), entry_price=8.0, contracts=1)
        portfolio.enter_trade("T_LONG", date(2023, 5, 1), [long_leg], slippage=0.0, underlying_last=5000.0)
        portfolio.enter_trade("T_SHORT", date(2023, 5, 1), [short_leg], slippage=0.0, underlying_last=5000.0)

        # Long (22000) + Naked Short Call (80800) = 102800
        self.assertEqual(portfolio.get_total_margin("REG_T", spot_price=5000.0), 22000.0 + 80800.0)

    def test_engine_check_margin_limits_allows_covered_sub_strategy_short_call(self):
        import os
        import tempfile
        import polars as pl
        from backtester.config import BacktestConfig, LegConfig, SubStrategyConfig
        from backtester.engine import BacktestEngine

        with tempfile.TemporaryDirectory() as tmpdir:
            idx_path = os.path.join(tmpdir, "idx.parquet")
            pl.DataFrame({
                "date": [date(2023, 5, 1), date(2023, 5, 2)],
                "close": [5000.0, 5010.0],
            }).write_parquet(idx_path)

            cfg = BacktestConfig(
                start_date=date(2023, 5, 1),
                end_date=date(2023, 5, 2),
                initial_capital=100000.0,
                index_file_path=idx_path,
                options_dir=tmpdir,
                max_margin_usage_pct=0.50,  # Global limit = $50,000 (naked short call would be ~$80k+)
                sub_strategies=[
                    SubStrategyConfig(
                        id="long_leaps",
                        name="Long LEAPS",
                        allocation_pct=0.80,
                        legs=[LegConfig(action="BUY", option_type="C", target_delta=0.80, target_dte=365)],
                    ),
                    SubStrategyConfig(
                        id="short_call",
                        name="Short Call",
                        allocation_pct=0.20,  # Sub-limit = $20,000 * 0.50 = $10,000
                        legs=[LegConfig(action="SELL", option_type="C", target_delta=0.25, target_dte=45)],
                    ),
                ],
            )
            engine = BacktestEngine(cfg)
            long_leg = Leg(action="BUY", option_type="C", strike=4800.0, expire_date=date(2024, 5, 17), entry_price=350.0, contracts=1)
            engine.portfolio.enter_trade("T_LEAPS", date(2023, 5, 1), [long_leg], slippage=0.0, underlying_last=5000.0, strategy_id="long_leaps")

            short_leg = Leg(action="SELL", option_type="C", strike=5100.0, expire_date=date(2023, 6, 16), entry_price=15.0, contracts=1)
            proposed_short = Trade("T_SHORT", date(2023, 5, 1), [short_leg], underlying_last=5000.0, strategy_id="short_call")

            short_sub = engine.sub_runtimes[1]
            allowed, msg = engine._check_margin_limits(short_sub, proposed_short, spot_price=5000.0)
            self.assertTrue(allowed, msg)

if __name__ == "__main__":
    unittest.main()
