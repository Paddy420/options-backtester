from datetime import date
from typing import Any, List, Literal, Optional
import polars as pl
import logging

logger = logging.getLogger(__name__)


def extract_trade_pnl(trade: Any) -> float:
    """Safely extracts realized or mark-to-market PnL from a Trade object or mock."""
    pnl_val = getattr(trade, "realized_pnl", getattr(trade, "pnl", 0.0))
    if callable(pnl_val):
        pnl_val = pnl_val()
    elif (pnl_val is None or pnl_val == 0.0) and hasattr(trade, "get_m2m_pnl"):
        pnl_val = trade.get_m2m_pnl()
    return float(pnl_val or 0.0)


def extract_trade_return_pct(trade: Any) -> float:
    """Safely extracts percentage return from a Trade object or mock."""
    ret_val = getattr(trade, "return_pct", 0.0)
    if callable(ret_val):
        ret_val = ret_val()
    return float(ret_val or 0.0)

class Leg:
    def __init__(self, action: Literal["BUY", "SELL"], option_type: Literal["C", "P"], 
                 strike: float, expire_date: date, entry_price: float, contracts: int = 1):
        self.action = action
        self.option_type = option_type
        self.strike = strike
        self.expire_date = expire_date
        self.entry_price = entry_price
        self.contracts = contracts
        
        # Live state
        self.current_price = entry_price
        self.exit_price = None
        
        # Greeks (live/latest)
        self.delta = 0.0
        self.gamma = 0.0
        self.theta = 0.0
        self.vega = 0.0
        self.implied_volatility = 0.0

    def update_price(self, quote_date: date, df_day: pl.DataFrame, chain_lookup: Optional[dict] = None) -> bool:
        """
        Updates the option's current price and Greeks from the daily options chain.
        Returns True if successful, False if the contract was not found.
        """
        row = None
        if chain_lookup is not None:
            row = chain_lookup.get((self.strike, self.expire_date, self.option_type))
            if row is None:
                row = chain_lookup.get((self.strike, self.expire_date, self.option_type[:1].upper()))

        if row is None:
            # Match by strike, expiration, and option type (optimized for normalized columns)
            is_norm = df_day.height > 0 and len(str(df_day["option_type"][0])) == 1
            if is_norm:
                match_df = df_day.filter(
                    (pl.col("strike") == self.strike) & 
                    (pl.col("expire_date") == self.expire_date) & 
                    (pl.col("option_type") == self.option_type)
                )
            else:
                match_df = df_day.filter(
                    (pl.col("strike") == self.strike) & 
                    (pl.col("expire_date") == self.expire_date) & 
                    (pl.col("option_type").str.to_uppercase().str.slice(0, 1) == self.option_type)
                )
            
            if match_df.height == 0:
                logger.warning(
                    f"Option contract not found on {quote_date}: "
                    f"{self.option_type} Strike {self.strike} Expire {self.expire_date}"
                )
                return False
                
            row = match_df.row(0, named=True)
        
        # Calculate mid price
        bid = row.get("bid")
        ask = row.get("ask")
        mid = None
        if bid is not None and ask is not None and bid >= 0 and ask >= 0:
            mid = (bid + ask) / 2.0
        elif row.get("last") is not None:
            mid = row.get("last")
            
        if mid is not None:
            if mid <= 0.0 and quote_date < self.expire_date:
                logger.warning(
                    f"Option price for strike {self.strike} on {quote_date} is 0.0 before expiration. "
                    f"Keeping previous price {self.current_price:.2f}."
                )
            else:
                self.current_price = mid
            
        # Update Greeks
        self.delta = row.get("delta") or 0.0
        self.gamma = row.get("gamma") or 0.0
        self.theta = row.get("theta") or 0.0
        self.vega = row.get("vega") or 0.0
        self.implied_volatility = row.get("implied_volatility") or 0.0
        return True

    def get_pnl(self) -> float:
        """
        Returns the absolute P&L in USD for this leg.
        """
        price = self.exit_price if self.exit_price is not None else self.current_price
        multiplier = 100.0 * self.contracts
        if self.action == "BUY":
            return (price - self.entry_price) * multiplier
        else:
            return (self.entry_price - price) * multiplier

    def get_m2m(self) -> float:
        """
        Returns the liquidating M2M value of the leg (positive if asset/long, negative if liability/short).
        """
        multiplier = 100.0 * self.contracts
        if self.action == "BUY":
            return self.current_price * multiplier
        else:
            return -self.current_price * multiplier

    def get_entry_value(self) -> float:
        """
        Returns the entry net value of the leg (positive if asset/long, negative if liability/short).
        """
        multiplier = 100.0 * self.contracts
        if self.action == "BUY":
            return self.entry_price * multiplier
        else:
            return -self.entry_price * multiplier

    def get_exit_value(self) -> float:
        """
        Returns the net cash flow value upon exit.
        """
        price = self.exit_price if self.exit_price is not None else self.current_price
        multiplier = 100.0 * self.contracts
        if self.action == "BUY":
            return price * multiplier
        else:
            return -price * multiplier

    def get_dte(self, quote_date: date) -> int:
        return (self.expire_date - quote_date).days


class Trade:
    def __init__(
        self,
        trade_id: str,
        entry_date: date,
        legs: List[Leg],
        underlying_last: float = 0.0,
        allocation_exceeded: bool = False,
        rolled_from: Optional[str] = None,
        strategy_id: str = "main",
        strategy_name: str = "Main",
    ):
        self.id = trade_id
        self.entry_date = entry_date
        self.legs = legs
        self.exit_date = None
        self.status: Literal["OPEN", "CLOSED"] = "OPEN"
        self.exit_reason = None
        self.underlying_last = underlying_last
        self.allocation_exceeded = allocation_exceeded
        self.rolled_from = rolled_from
        self.rolled_to = None
        self.strategy_id = strategy_id
        self.strategy_name = strategy_name

        # Net cash flow at entry (positive = credit received, negative = debit paid)
        self.initial_net_premium = sum(-leg.get_entry_value() for leg in self.legs)
        # Tracks realized PnL from individual legs closed or rolled prior to full trade exit
        self.closed_legs_pnl: float = 0.0

    def update_state(self, quote_date: date, df_day: pl.DataFrame, chain_lookup: Optional[dict] = None) -> None:
        """
        Update the pricing and Greeks of all legs and current underlying spot price.
        """
        if df_day.height > 0:
            self.underlying_last = df_day["underlying_last"][0]
        for leg in self.legs:
            leg.update_price(quote_date, df_day, chain_lookup=chain_lookup)

    def get_margin_requirement(self, margin_mode: str, spot_price: float) -> float:
        """
        Calculates the margin required for the trade.
        """
        if not self.legs:
            return 0.0

        def _leg_price(l: Leg) -> float:
            p = getattr(l, "current_price", None)
            return p if (p is not None and p > 0) else l.entry_price

        # 1. Vertical Spread: 2 legs, same expiration, same option type, same contracts, opposite actions
        if (len(self.legs) == 2 and 
            self.legs[0].expire_date == self.legs[1].expire_date and 
            self.legs[0].option_type == self.legs[1].option_type and 
            self.legs[0].contracts == self.legs[1].contracts and 
            self.legs[0].action != self.legs[1].action):
            # Defined-risk spread margin is strike difference * 100 * contracts (in both REG_T and CASH_SECURED)
            return abs(self.legs[0].strike - self.legs[1].strike) * 100.0 * self.legs[0].contracts

        # 2. Iron Condor: 4 legs, same expiration, same contracts, 2 Puts (1 BUY, 1 SELL) and 2 Calls (1 BUY, 1 SELL)
        if len(self.legs) == 4:
            same_exp = len({leg.expire_date for leg in self.legs}) == 1
            same_contracts = len({leg.contracts for leg in self.legs}) == 1
            if same_exp and same_contracts:
                puts = [l for l in self.legs if l.option_type == "P"]
                calls = [l for l in self.legs if l.option_type == "C"]
                if (len(puts) == 2 and puts[0].action != puts[1].action and
                    len(calls) == 2 and calls[0].action != calls[1].action):
                    put_width = abs(puts[0].strike - puts[1].strike)
                    call_width = abs(calls[0].strike - calls[1].strike)
                    # Margin is max of the two wings * 100 * contracts (valid for both REG_T and CASH_SECURED)
                    return max(put_width, call_width) * 100.0 * self.legs[0].contracts

        # 3. Short Strangle in REG_T: 2 short legs (1 Call, 1 Put), same expiration, same contracts
        if (margin_mode == "REG_T" and len(self.legs) == 2 and
            self.legs[0].expire_date == self.legs[1].expire_date and
            self.legs[0].contracts == self.legs[1].contracts and
            self.legs[0].action == "SELL" and self.legs[1].action == "SELL" and
            {self.legs[0].option_type, self.legs[1].option_type} == {"P", "C"}):
            put_leg = self.legs[0] if self.legs[0].option_type == "P" else self.legs[1]
            call_leg = self.legs[1] if self.legs[0].option_type == "P" else self.legs[0]
            
            p_price = _leg_price(put_leg)
            p_otm = max(0.0, spot_price - put_leg.strike)
            p_naked = max(0.10 * put_leg.strike, p_price + 0.20 * spot_price - p_otm, p_price + 0.10 * put_leg.strike)
            
            c_price = _leg_price(call_leg)
            c_otm = max(0.0, call_leg.strike - spot_price)
            c_naked = max(0.10 * call_leg.strike, c_price + 0.20 * spot_price - c_otm, c_price + 0.10 * spot_price)
            
            # Greater requirement + premium of other leg
            if p_naked >= c_naked:
                return (p_naked + c_price) * 100.0 * put_leg.contracts
            else:
                return (c_naked + p_price) * 100.0 * call_leg.contracts

        # 4. Mode: CASH_SECURED (for single or non-spread legs)
        if margin_mode == "CASH_SECURED":
            margin = 0.0
            for leg in self.legs:
                price = _leg_price(leg)
                if leg.action == "BUY":
                    margin += price * 100.0 * leg.contracts
                else:  # SELL
                    if leg.option_type == "P":
                        # Cash-secured put = 100% of strike
                        margin += leg.strike * 100.0 * leg.contracts
                    else:  # Short Call fallback to Reg-T naked call margin
                        otm = max(0.0, leg.strike - spot_price)
                        naked = max(0.10 * leg.strike, price + 0.20 * spot_price - otm, price + 0.10 * spot_price)
                        margin += naked * 100.0 * leg.contracts
            return margin

        # 5. REG_T Mode: General case (sum of individual leg requirements)
        margin = 0.0
        for leg in self.legs:
            price = _leg_price(leg)
            if leg.action == "BUY":
                margin += price * 100.0 * leg.contracts
            else:  # SELL (Short option)
                if leg.option_type == "P":
                    # Put is OTM when spot_price > strike
                    otm = max(0.0, spot_price - leg.strike)
                    naked = max(
                        0.10 * leg.strike,
                        price + 0.20 * spot_price - otm,
                        price + 0.10 * leg.strike
                    )
                    margin += naked * 100.0 * leg.contracts
                else:  # C
                    # Call is OTM when spot_price < strike
                    otm = max(0.0, leg.strike - spot_price)
                    naked = max(
                        0.10 * leg.strike,
                        price + 0.20 * spot_price - otm,
                        price + 0.10 * spot_price
                    )
                    margin += naked * 100.0 * leg.contracts
        return margin

    def get_m2m_pnl(self) -> float:
        """
        Returns the total net P&L of the trade so far (including already closed legs).
        """
        return self.closed_legs_pnl + sum(leg.get_pnl() for leg in self.legs)

    def get_dte(self, quote_date: date) -> int:
        """
        Returns the minimum DTE among all active legs in the trade.
        """
        if not self.legs:
            return 0
        return min(leg.get_dte(quote_date) for leg in self.legs)

    def get_net_delta(self) -> float:
        # Sum delta scaled by action and contracts
        return sum((1.0 if leg.action == "BUY" else -1.0) * leg.delta * leg.contracts for leg in self.legs)

    def get_net_gamma(self) -> float:
        return sum((1.0 if leg.action == "BUY" else -1.0) * leg.gamma * leg.contracts for leg in self.legs)

    def get_net_theta(self) -> float:
        return sum((1.0 if leg.action == "BUY" else -1.0) * leg.theta * leg.contracts for leg in self.legs)

    def get_net_vega(self) -> float:
        return sum((1.0 if leg.action == "BUY" else -1.0) * leg.vega * leg.contracts for leg in self.legs)

    def check_exit_conditions(self, quote_date: date, profit_target_pct: Optional[float], 
                              stop_loss_pct: Optional[float], dte_limit: Optional[int]) -> bool:
        """
        Checks if the trade triggers any exit rule (Profit Target, Stop Loss, DTE limit).
        """
        if self.status == "CLOSED":
            return False

        pnl = self.get_m2m_pnl()
        premium_mag = abs(self.initial_net_premium)

        # 1. Profit Target Check
        if profit_target_pct is not None and premium_mag > 0 and pnl >= profit_target_pct * premium_mag:
            self.exit_reason = f"Profit Target ({profit_target_pct * 100:.0f}%)"
            return True

        # 2. Stop Loss Check
        if stop_loss_pct is not None and premium_mag > 0 and pnl <= -stop_loss_pct * premium_mag:
            self.exit_reason = f"Stop Loss ({stop_loss_pct * 100:.0f}%)"
            return True

        # 3. DTE Limit Check
        if dte_limit is not None:
            dte = self.get_dte(quote_date)
            if dte <= dte_limit:
                self.exit_reason = f"DTE Limit ({dte} <= {dte_limit})"
                return True

        return False

    def close_trade(self, quote_date: date, slippage: float, reason: Optional[str] = None) -> float:
        """
        Closes the trade at the current price, adjusting for slippage.
        Returns the net cash inflow/outflow from closing the position.
        """
        self.status = "CLOSED"
        self.exit_date = quote_date
        if reason:
            self.exit_reason = reason

        closing_cash_flow = 0.0
        for leg in self.legs:
            # Slippage adjustment on exit:
            # BUY leg (closing is selling): exit_price = current_price - slippage
            # SELL leg (closing is buying back): exit_price = current_price + slippage
            if leg.action == "BUY":
                leg.exit_price = max(0.0, leg.current_price - slippage)
            else:
                leg.exit_price = max(0.0, leg.current_price + slippage)
            leg.current_price = leg.exit_price
                
            closing_cash_flow += leg.get_exit_value()

        return closing_cash_flow

    @property
    def realized_pnl(self) -> float:
        """
        Returns total realized or current PnL of all legs in USD (including already closed legs).
        """
        return self.closed_legs_pnl + sum(leg.get_pnl() for leg in self.legs)

    @property
    def pnl(self) -> float:
        return self.realized_pnl

    @property
    def return_pct(self) -> float:
        """
        Returns percentage return on the trade.
        For credit or debit trades, calculated against initial premium received/paid.
        For zero-cost structures, calculated against margin requirement.
        """
        basis = abs(self.initial_net_premium)
        if basis > 0:
            return (self.realized_pnl / basis) * 100.0

        margin = self.get_margin_requirement("REG_T", getattr(self, "underlying_last", 0.0))
        if margin > 0:
            return (self.realized_pnl / margin) * 100.0

        return 0.0


class Portfolio:
    def __init__(self, initial_capital: float):
        self.initial_capital = initial_capital
        self.cash = initial_capital
        self.active_trades: List[Trade] = []
        self.closed_trades: List[Trade] = []

    def get_m2m_value(self) -> float:
        """
        Returns the current net liquidation value of all active trades.
        """
        return sum(leg.get_m2m() for trade in self.active_trades for leg in trade.legs)

    def get_total_equity(self) -> float:
        """
        Total portfolio equity = Cash + M2M value of all active trades.
        """
        return self.cash + self.get_m2m_value()

    def get_total_margin(self, margin_mode: str) -> float:
        """
        Returns the total margin requirement of all active trades.
        """
        return sum(trade.get_margin_requirement(margin_mode, getattr(trade, "underlying_last", 0.0)) for trade in self.active_trades)

    def get_sub_strategy_margin(self, margin_mode: str, strategy_id: str) -> float:
        """
        Returns the margin requirement of active trades belonging to a specific sub-strategy.
        """
        return sum(
            trade.get_margin_requirement(margin_mode, getattr(trade, "underlying_last", 0.0))
            for trade in self.active_trades
            if getattr(trade, "strategy_id", "main") == strategy_id
        )

    def enter_trade(
        self,
        trade_id: str,
        entry_date: date,
        legs: List[Leg],
        slippage: float,
        underlying_last: float = 0.0,
        allocation_exceeded: bool = False,
        strategy_id: str = "main",
        strategy_name: str = "Main",
    ) -> Trade:
        # Adjust entry prices for slippage
        # BUY leg (long): entry_price = mid + slippage
        # SELL leg (short): entry_price = mid - slippage
        for leg in legs:
            if leg.action == "BUY":
                leg.entry_price = leg.entry_price + slippage
            else:
                leg.entry_price = max(0.0, leg.entry_price - slippage)
            leg.current_price = leg.entry_price

        trade = Trade(
            trade_id,
            entry_date,
            legs,
            underlying_last=underlying_last,
            allocation_exceeded=allocation_exceeded,
            strategy_id=strategy_id,
            strategy_name=strategy_name,
        )
        
        # Cash flow at entry:
        # If trade is a net credit, cash increases. If debit, cash decreases.
        self.cash += trade.initial_net_premium
        self.active_trades.append(trade)
        return trade

    def exit_trade(self, trade: Trade, quote_date: date, slippage: float, reason: Optional[str] = None) -> None:
        if trade not in self.active_trades:
            return
            
        # Close position and get the liquidating cash flow
        closing_cash_flow = trade.close_trade(quote_date, slippage, reason)
        
        # Cash is adjusted by the liquidating value:
        # e.g., if we close short leg (cash outflow), we pay. If we close long leg (cash inflow), we receive.
        # This matches the sign of trade.close_trade()
        self.cash += closing_cash_flow
        
        self.active_trades.remove(trade)
        self.closed_trades.append(trade)

    def roll_trade(self, trade: Trade, quote_date: date, slippage: float, reason: str, 
                   new_legs: List[Leg], new_trade_id: str, underlying_last: float = 0.0,
                   allocation_exceeded: bool = False) -> Trade:
        """
        Closes the old trade and enters a new trade, linking them via rolled_from and rolled_to.
        """
        # 1. Close current trade
        closing_cash_flow = trade.close_trade(quote_date, slippage, reason)
        self.cash += closing_cash_flow
        self.active_trades.remove(trade)
        self.closed_trades.append(trade)
        
        # 2. Adjust entry prices for slippage
        for leg in new_legs:
            if leg.action == "BUY":
                leg.entry_price = leg.entry_price + slippage
            else:
                leg.entry_price = max(0.0, leg.entry_price - slippage)
            leg.current_price = leg.entry_price

        # 3. Enter new trade
        new_trade = Trade(
            trade_id=new_trade_id, 
            entry_date=quote_date, 
            legs=new_legs, 
            underlying_last=underlying_last, 
            allocation_exceeded=allocation_exceeded,
            rolled_from=trade.id,
            strategy_id=getattr(trade, "strategy_id", "main"),
            strategy_name=getattr(trade, "strategy_name", "Main"),
        )
        trade.rolled_to = new_trade_id
        
        self.cash += new_trade.initial_net_premium
        self.active_trades.append(new_trade)
        return new_trade
