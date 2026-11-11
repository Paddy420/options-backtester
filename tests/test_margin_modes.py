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

if __name__ == "__main__":
    unittest.main()
