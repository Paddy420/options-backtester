from datetime import date, timedelta
import polars as pl
from backtester.portfolio import Leg, Trade, Portfolio

def test_leg_pnl_and_m2m():
    # Buy 1 call option contract at $5.00 entry price
    leg_long = Leg(
        action="BUY",
        option_type="C",
        strike=4000.0,
        expire_date=date(2023, 12, 15),
        entry_price=5.00,
        contracts=1
    )
    
    assert leg_long.get_m2m() == 500.0
    assert leg_long.get_entry_value() == 500.0
    assert leg_long.get_pnl() == 0.0
    
    # Value increases to $7.50
    leg_long.current_price = 7.50
    assert leg_long.get_m2m() == 750.0
    assert leg_long.get_pnl() == 250.0 # (7.50 - 5.00) * 100 * 1 = $250
    
    # Sell 2 put option contracts at $3.00 entry price
    leg_short = Leg(
        action="SELL",
        option_type="P",
        strike=3800.0,
        expire_date=date(2023, 12, 15),
        entry_price=3.00,
        contracts=2
    )
    
    assert leg_short.get_m2m() == -600.0 # -3.00 * 100 * 2 = -$600
    assert leg_short.get_entry_value() == -600.0
    assert leg_short.get_pnl() == 0.0
    
    # Value decreases to $1.00 (profitable for short option)
    leg_short.current_price = 1.00
    assert leg_short.get_m2m() == -200.0
    assert leg_short.get_pnl() == 400.0 # (3.00 - 1.00) * 100 * 2 = $400

def test_trade_m2m_pnl():
    # Construct a Vertical Credit Spread (Sell 4000 Put, Buy 3990 Put)
    short_leg = Leg("SELL", "P", 4000.0, date(2023, 10, 20), entry_price=10.00, contracts=1)
    long_leg = Leg("BUY", "P", 3990.0, date(2023, 10, 20), entry_price=6.00, contracts=1)
    
    trade = Trade(trade_id="T1", entry_date=date(2023, 9, 15), legs=[short_leg, long_leg])
    
    # Initial Premium: Sell leg yields +1000, Buy leg costs -600 = +400 Net Credit
    assert trade.initial_net_premium == 400.0
    assert trade.get_m2m_pnl() == 0.0
    
    # Prices move: Sell leg drops to 3.00 (profit +700), Buy leg drops to 1.50 (loss -450)
    # Net profit: +700 - 450 = +250
    short_leg.current_price = 3.00
    long_leg.current_price = 1.50
    
    assert trade.get_m2m_pnl() == 250.0

def test_trade_exit_conditions():
    short_leg = Leg("SELL", "P", 4000.0, date(2023, 10, 20), entry_price=10.00, contracts=1)
    trade = Trade(trade_id="T1", entry_date=date(2023, 9, 15), legs=[short_leg])
    
    # Test Profit Target (50%)
    # Initial credit = 10.00 * 100 * 1 = 1000
    # Profit target at 50% = +500
    short_leg.current_price = 4.00 # PnL = (10 - 4) * 100 = +600
    assert trade.check_exit_conditions(
        quote_date=date(2023, 9, 20),
        profit_target_pct=0.50,
        stop_loss_pct=2.00,
        dte_limit=2
    ) is True
    assert "Profit Target" in trade.exit_reason
    
    # Test Stop Loss (200% loss)
    # Loss target at -200% of 1000 = -2000
    # Current price = 32.00 -> PnL = (10 - 32) * 100 = -2200
    short_leg.current_price = 32.00
    trade.exit_reason = None # reset
    assert trade.check_exit_conditions(
        quote_date=date(2023, 9, 20),
        profit_target_pct=0.50,
        stop_loss_pct=2.00,
        dte_limit=2
    ) is True
    assert "Stop Loss" in trade.exit_reason
    
    # Test DTE Limit (exit when DTE <= 2)
    short_leg.current_price = 10.00 # reset price (PnL = 0)
    trade.exit_reason = None
    
    # Expiration is 2023-10-20. quote_date is 2023-10-19 -> DTE = 1
    assert trade.check_exit_conditions(
        quote_date=date(2023, 10, 19),
        profit_target_pct=0.50,
        stop_loss_pct=2.00,
        dte_limit=2
    ) is True
    assert "DTE Limit" in trade.exit_reason

def test_portfolio_cash_and_equity():
    portfolio = Portfolio(initial_capital=10000.0)
    
    # Enter a credit spread (Sell 10.00, Buy 6.00, Net Credit = +4.00 * 100 = +400)
    # Apply 0.05 slippage:
    # Sell Leg Entry: 10.00 - 0.05 = 9.95 (received +995)
    # Buy Leg Entry: 6.00 + 0.05 = 6.05 (paid -605)
    # Net Initial Premium = +390
    leg1 = Leg("SELL", "P", 4000.0, date(2023, 10, 20), entry_price=10.00, contracts=1)
    leg2 = Leg("BUY", "P", 3990.0, date(2023, 10, 20), entry_price=6.00, contracts=1)
    
    trade = portfolio.enter_trade(
        trade_id="T1",
        entry_date=date(2023, 9, 15),
        legs=[leg1, leg2],
        slippage=0.05
    )
    
    assert portfolio.cash == 10000.0 + 390.0 # 10390.0
    assert portfolio.get_total_equity() == 10000.0 # Net P&L is 0 at entry (before slippage? Wait, total equity is cash + trade PnL. Trade PnL is based on entry price, which already includes slippage. So PnL starts at 0 relative to entry prices).
    
    # Market moves. Sell Leg mid goes to 3.00, Buy Leg mid goes to 1.50
    # Long Leg P&L (relative to entry 6.05): (1.50 - 6.05) * 100 = -455.0
    # Short Leg P&L (relative to entry 9.95): (9.95 - 3.00) * 100 = +695.0
    # Net trade PnL = +240.0
    leg1.current_price = 3.00
    leg2.current_price = 1.50
    
    assert portfolio.get_total_equity() == 10000.0 + 240.0 # 10240.0
    
    # Exit trade. Exit mid prices are Sell Leg: 3.00, Buy Leg: 1.50
    # Apply 0.05 slippage on exit:
    # Long leg sold at: 1.50 - 0.05 = 1.45 (receive +145)
    # Short leg bought back at: 3.00 + 0.05 = 3.05 (pay -305)
    # Net closing cash flow = -160.0
    portfolio.exit_trade(trade, quote_date=date(2023, 9, 20), slippage=0.05)
    
    assert portfolio.cash == 10390.0 - 160.0 # 10230.0
    assert portfolio.get_total_equity() == 10230.0 # No active trades, equity == cash
    
    # Double check total realized profit/loss:
    # Entry premium received: +390
    # Exit premium paid: -160
    # Total PnL = +230
    # Initial cash: 10000. Final cash: 10230. Correct!
