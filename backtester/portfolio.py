from datetime import date
import math
from typing import Any, Dict, List, Literal, Optional, Tuple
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
    def __init__(self, action: Literal["BUY", "SELL"], option_type: Literal["C", "P", "UNDERLYING"], 
                 strike: Optional[float], expire_date: Optional[date], entry_price: float, contracts: int = 1,
                 multiplier: Optional[float] = None):
        self.action = action
        self.option_type = option_type
        self.strike = strike
        self.expire_date = expire_date
        self.entry_price = entry_price
        self.contracts = contracts
        self.multiplier = multiplier if multiplier is not None else (1.0 if option_type == "UNDERLYING" else 100.0)
        
        # Live state
        self.current_price = entry_price
        self.exit_price = None
        
        # Greeks (live/latest)
        self.delta = 1.0 if option_type == "UNDERLYING" else 0.0
        self.gamma = 0.0
        self.theta = 0.0
        self.vega = 0.0
        self.implied_volatility = 0.0

    def update_price(self, quote_date: date, df_day: pl.DataFrame, chain_lookup: Optional[dict] = None) -> bool:
        """
        Updates the option's (or underlying's) current price and Greeks from the daily market data.
        Returns True if successful, False if the contract was not found.
        """
        if self.option_type == "UNDERLYING":
            if df_day.height > 0 and "underlying_last" in df_day.columns:
                spot = df_day["underlying_last"][0]
                if spot is not None and spot > 0:
                    self.current_price = float(spot)
            self.delta = 1.0
            self.gamma = 0.0
            self.theta = 0.0
            self.vega = 0.0
            self.implied_volatility = 0.0
            return True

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
        multiplier = self.multiplier * self.contracts
        if self.action == "BUY":
            return (price - self.entry_price) * multiplier
        else:
            return (self.entry_price - price) * multiplier

    def get_m2m(self) -> float:
        """
        Returns the liquidating M2M value of the leg (positive if asset/long, negative if liability/short).
        """
        multiplier = self.multiplier * self.contracts
        if self.action == "BUY":
            return self.current_price * multiplier
        else:
            return -self.current_price * multiplier

    def get_entry_value(self) -> float:
        """
        Returns the entry net value of the leg (positive if asset/long, negative if liability/short).
        """
        multiplier = self.multiplier * self.contracts
        if self.action == "BUY":
            return self.entry_price * multiplier
        else:
            return -self.entry_price * multiplier

    def get_exit_value(self) -> float:
        """
        Returns the net cash flow value upon exit.
        """
        price = self.exit_price if self.exit_price is not None else self.current_price
        multiplier = self.multiplier * self.contracts
        if self.action == "BUY":
            return price * multiplier
        else:
            return -price * multiplier

    def get_dte(self, quote_date: date) -> int:
        if self.expire_date is None:
            return 0
        return (self.expire_date - quote_date).days


def _leg_price(leg: Leg) -> float:
    p = getattr(leg, "current_price", None)
    return p if (p is not None and p > 0) else leg.entry_price


def _naked_option_margin(
    option_type: str,
    strike: float,
    price: float,
    spot_price: float,
    margin_mode: str,
) -> float:
    """Per-share margin requirement for a single uncovered short option."""
    if margin_mode == "CASH_SECURED" and option_type == "P":
        return strike
    otm = max(0.0, spot_price - strike) if option_type == "P" else max(0.0, strike - spot_price)
    return max(0.10 * strike, price + 0.20 * spot_price - otm, price + 0.10 * strike)


def calculate_legs_margin(legs: List[Leg], margin_mode: str, spot_price: float) -> float:
    """
    Calculates netted margin requirement across an arbitrary collection of option legs.

    Netting order:
    1. Same-expiration vertical spreads & iron condors (defined-risk width).
    2. Cross-expiration diagonals/calendars where long.expire_date > short.expire_date
       (long covers short; adds strike gap only if long is less favorable than short).
    3. Same-expiration short strangles (REG_T only).
    4. Residual unmatched single long/short legs.
    """
    if not legs:
        return 0.0

    margin = 0.0
    option_legs: List[Leg] = []
    for l in legs:
        if l.contracts <= 0:
            continue
        if l.option_type == "UNDERLYING":
            px = spot_price if (l.action == "SELL" and spot_price > 0) else _leg_price(l)
            margin += px * getattr(l, "multiplier", 1.0) * l.contracts
        else:
            option_legs.append(l)

    if not option_legs:
        return margin

    longs: List[List[Any]] = [[l, l.contracts] for l in option_legs if l.action == "BUY"]
    shorts: List[List[Any]] = [[l, l.contracts] for l in option_legs if l.action == "SELL"]

    # 0. Same-expiration 3-Leg Long Butterfly netting (+1 K_low, -2 K_mid, +1 K_high)
    # True defined max risk per unit = max(0, net_debit + broken_wing_excess) * 100
    for opt_type in ("C", "P"):
        exp_dates = sorted({s[0].expire_date for s in shorts if s[0].option_type == opt_type and s[1] >= 2})
        for exp in exp_dates:
            exp_shorts = sorted(
                [s for s in shorts if s[0].option_type == opt_type and s[0].expire_date == exp and s[1] >= 2],
                key=lambda x: x[0].strike,
            )
            for s_item in exp_shorts:
                s_leg = s_item[0]
                while s_item[1] >= 2:
                    low_cands = sorted(
                        [l for l in longs if l[0].option_type == opt_type and l[0].expire_date == exp and l[1] > 0 and l[0].strike < s_leg.strike],
                        key=lambda x: x[0].strike,
                        reverse=True,  # closest strike below short body first
                    )
                    high_cands = sorted(
                        [l for l in longs if l[0].option_type == opt_type and l[0].expire_date == exp and l[1] > 0 and l[0].strike > s_leg.strike],
                        key=lambda x: x[0].strike,  # closest strike above short body first
                    )
                    if not low_cands or not high_cands:
                        break
                    low_item, high_item = low_cands[0], high_cands[0]
                    b_qty = min(low_item[1], s_item[1] // 2, high_item[1])
                    if b_qty <= 0:
                        break
                    low_item[1] -= b_qty
                    s_item[1] -= 2 * b_qty
                    high_item[1] -= b_qty

                    low_leg, high_leg = low_item[0], high_item[0]
                    net_debit = _leg_price(low_leg) + _leg_price(high_leg) - 2.0 * _leg_price(s_leg)
                    upper_wing = high_leg.strike - s_leg.strike
                    lower_wing = s_leg.strike - low_leg.strike
                    if opt_type == "P":
                        broken_wing_excess = max(0.0, lower_wing - upper_wing)
                    else:
                        broken_wing_excess = max(0.0, upper_wing - lower_wing)
                    margin += max(0.0, net_debit + broken_wing_excess) * 100.0 * b_qty

    # 0b. Same-expiration 3-Leg Short Butterfly netting (-1 K_low, +2 K_mid, -1 K_high)
    # Worst-case payoff is bounded by max(lower_wing, upper_wing) * 100 (not lower_wing + upper_wing)
    for opt_type in ("C", "P"):
        exp_dates = sorted({l[0].expire_date for l in longs if l[0].option_type == opt_type and l[1] >= 2})
        for exp in exp_dates:
            exp_longs_mid = sorted(
                [l for l in longs if l[0].option_type == opt_type and l[0].expire_date == exp and l[1] >= 2],
                key=lambda x: x[0].strike,
            )
            for m_item in exp_longs_mid:
                m_leg = m_item[0]
                while m_item[1] >= 2:
                    low_cands = sorted(
                        [s for s in shorts if s[0].option_type == opt_type and s[0].expire_date == exp and s[1] > 0 and s[0].strike < m_leg.strike],
                        key=lambda x: x[0].strike,
                        reverse=True,
                    )
                    high_cands = sorted(
                        [s for s in shorts if s[0].option_type == opt_type and s[0].expire_date == exp and s[1] > 0 and s[0].strike > m_leg.strike],
                        key=lambda x: x[0].strike,
                    )
                    if not low_cands or not high_cands:
                        break
                    low_item, high_item = low_cands[0], high_cands[0]
                    b_qty = min(low_item[1], m_item[1] // 2, high_item[1])
                    if b_qty <= 0:
                        break
                    low_item[1] -= b_qty
                    m_item[1] -= 2 * b_qty
                    high_item[1] -= b_qty

                    upper_wing = high_item[0].strike - m_leg.strike
                    lower_wing = m_leg.strike - low_item[0].strike
                    margin += max(lower_wing, upper_wing) * 100.0 * b_qty

    # 1. Same-expiration vertical spreads (distinguishing Credit vs. Debit spreads)
    credit_verticals_by_exp: dict[date, dict[str, List[Tuple[float, int]]]] = {}
    for opt_type in ("C", "P"):
        # Group by expiration and match sorted by strike to pair spreads deterministically
        exp_dates = sorted({s[0].expire_date for s in shorts if s[0].option_type == opt_type and s[1] > 0})
        for exp in exp_dates:
            exp_shorts = sorted(
                [s for s in shorts if s[0].option_type == opt_type and s[0].expire_date == exp and s[1] > 0],
                key=lambda x: x[0].strike,
            )
            exp_longs = sorted(
                [l for l in longs if l[0].option_type == opt_type and l[0].expire_date == exp and l[1] > 0],
                key=lambda x: x[0].strike,
            )
            li = 0
            for s_item in exp_shorts:
                while s_item[1] > 0 and li < len(exp_longs):
                    l_item = exp_longs[li]
                    if l_item[1] <= 0:
                        li += 1
                        continue
                    matched = min(s_item[1], l_item[1])
                    s_item[1] -= matched
                    l_item[1] -= matched
                    s_leg, l_leg = s_item[0], l_item[0]
                    is_credit_spread = (
                        (opt_type == "P" and s_leg.strike > l_leg.strike)
                        or (opt_type == "C" and s_leg.strike < l_leg.strike)
                    )
                    if is_credit_spread:
                        width = abs(l_leg.strike - s_leg.strike)
                        credit_verticals_by_exp.setdefault(exp, {"C": [], "P": []})[opt_type].append((width, matched))
                    else:
                        # Debit vertical spread: max risk is the net debit paid (not full strike width)
                        debit_val = max(0.0, _leg_price(l_leg) - _leg_price(s_leg))
                        margin += debit_val * 100.0 * matched
                    if l_item[1] == 0:
                        li += 1

    # Pair Put & Call CREDIT verticals on the same expiration into Iron Condors
    for exp, sides in credit_verticals_by_exp.items():
        puts = sorted(sides["P"], key=lambda x: x[0], reverse=True)
        calls = sorted(sides["C"], key=lambda x: x[0], reverse=True)
        p_rem = [[w, c] for w, c in puts]
        c_rem = [[w, c] for w, c in calls]
        pi, ci = 0, 0
        while pi < len(p_rem) and ci < len(c_rem):
            matched = min(p_rem[pi][1], c_rem[ci][1])
            margin += max(p_rem[pi][0], c_rem[ci][0]) * 100.0 * matched
            p_rem[pi][1] -= matched
            c_rem[ci][1] -= matched
            if p_rem[pi][1] == 0:
                pi += 1
            if c_rem[ci][1] == 0:
                ci += 1
        for w, c in p_rem + c_rem:
            if c > 0:
                margin += w * 100.0 * c

    # 2. Cross-expiration Diagonal / Calendar netting (long.expire_date > short.expire_date)
    for opt_type in ("C", "P"):
        rem_shorts = sorted(
            [s for s in shorts if s[0].option_type == opt_type and s[1] > 0],
            key=lambda x: (x[0].expire_date, x[0].strike),
        )
        for s_item in rem_shorts:
            s_leg = s_item[0]
            # Prefer longs that fully cover the short strike first, then smallest strike gap
            candidates = [
                l for l in longs
                if l[0].option_type == opt_type and l[1] > 0 and l[0].expire_date > s_leg.expire_date
            ]
            if opt_type == "C":
                candidates.sort(key=lambda l: (0 if l[0].strike <= s_leg.strike else 1, l[0].strike - s_leg.strike, -l[0].expire_date.toordinal()))
            else:
                candidates.sort(key=lambda l: (0 if l[0].strike >= s_leg.strike else 1, s_leg.strike - l[0].strike, -l[0].expire_date.toordinal()))

            for l_item in candidates:
                if s_item[1] <= 0:
                    break
                matched = min(s_item[1], l_item[1])
                s_item[1] -= matched
                l_item[1] -= matched
                l_leg = l_item[0]
                l_price = _leg_price(l_leg)
                strike_gap = max(0.0, l_leg.strike - s_leg.strike) if opt_type == "C" else max(0.0, s_leg.strike - l_leg.strike)
                margin += (l_price + strike_gap) * 100.0 * matched

    # 3. Same-expiration Short Strangle netting (REG_T only)
    if margin_mode == "REG_T":
        short_exp_dates = sorted({s[0].expire_date for s in shorts if s[1] > 0})
        for exp in short_exp_dates:
            p_shorts = [s for s in shorts if s[0].option_type == "P" and s[0].expire_date == exp and s[1] > 0]
            c_shorts = [s for s in shorts if s[0].option_type == "C" and s[0].expire_date == exp and s[1] > 0]
            pi, ci = 0, 0
            while pi < len(p_shorts) and ci < len(c_shorts):
                p_item, c_item = p_shorts[pi], c_shorts[ci]
                matched = min(p_item[1], c_item[1])
                p_leg, c_leg = p_item[0], c_item[0]
                p_price, c_price = _leg_price(p_leg), _leg_price(c_leg)
                p_naked = _naked_option_margin("P", p_leg.strike, p_price, spot_price, margin_mode)
                c_naked = _naked_option_margin("C", c_leg.strike, c_price, spot_price, margin_mode)
                strangle_req = (p_naked + c_price) if p_naked >= c_naked else (c_naked + p_price)
                margin += strangle_req * 100.0 * matched
                p_item[1] -= matched
                c_item[1] -= matched
                if p_item[1] == 0:
                    pi += 1
                if c_item[1] == 0:
                    ci += 1

    # 4. Residual unmatched single legs
    for l_leg, rem in longs:
        if rem > 0:
            margin += _leg_price(l_leg) * 100.0 * rem
    for s_leg, rem in shorts:
        if rem > 0:
            req = _naked_option_margin(s_leg.option_type, s_leg.strike, _leg_price(s_leg), spot_price, margin_mode)
            margin += req * 100.0 * rem

    return margin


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
        # Tracks realized PnL from individual legs closed, rolled, or trimmed prior to full trade exit
        self.closed_legs_pnl: float = 0.0
        # Tracks how many in-place rebalancing adjustments have been applied to this trade
        self.rebalance_count: int = 0

    def get_unit_structure(self) -> Tuple[int, List[int]]:
        """
        Returns (current_units, leg_ratios) preserving exact multi-leg ratios via GCD.
        For example, a 1:2:1 butterfly with contracts [3, 6, 3] returns (3, [1, 2, 1]).
        """
        if not self.legs:
            return 0, []
        counts = [max(0, int(leg.contracts)) for leg in self.legs]
        if any(c <= 0 for c in counts):
            return 0, [0 for _ in counts]
        g = counts[0]
        for c in counts[1:]:
            g = math.gcd(g, c)
        if g <= 0:
            return 0, [0 for _ in counts]
        return g, [c // g for c in counts]

    def get_open_pnl(self) -> float:
        """Returns M2M P&L of currently open legs (excluding previously realized trims)."""
        return sum(leg.get_pnl() for leg in self.legs)

    def get_open_net_premium(self) -> float:
        """Returns net entry value basis of currently open legs."""
        return sum(-leg.get_entry_value() for leg in self.legs)

    def adjust_units(self, delta_units: int, slippage: float) -> Dict[str, float]:
        """
        Adjusts the trade size in-place by `delta_units` whole ratio-units (positive = top-up, negative = trim).
        Does NOT allow reducing to 0 or below (caller should close the trade instead).
        Returns dict with: cash_flow, realized_pnl, slippage_cost, turnover, units_before, units_after.
        """
        current_units, ratios = self.get_unit_structure()
        if current_units <= 0 or delta_units == 0:
            return {
                "cash_flow": 0.0,
                "realized_pnl": 0.0,
                "slippage_cost": 0.0,
                "turnover": 0.0,
                "units_before": current_units,
                "units_after": current_units,
            }

        new_units = current_units + delta_units
        if new_units <= 0:
            raise ValueError(
                f"Cannot adjust trade {self.id} by {delta_units} units from {current_units}; use close_trade instead."
            )

        cash_flow = 0.0
        realized_pnl = 0.0
        slippage_cost = 0.0
        turnover = 0.0

        if delta_units < 0:
            k = -delta_units
            for leg, ratio in zip(self.legs, ratios):
                delta_c = k * ratio
                if leg.action == "BUY":
                    exec_px = max(0.0, leg.current_price - slippage)
                    cf = exec_px * leg.multiplier * delta_c
                    slice_pnl = (exec_px - leg.entry_price) * leg.multiplier * delta_c
                else:
                    exec_px = max(0.0, leg.current_price + slippage)
                    cf = -exec_px * leg.multiplier * delta_c
                    slice_pnl = (leg.entry_price - exec_px) * leg.multiplier * delta_c

                leg.contracts -= delta_c
                cash_flow += cf
                realized_pnl += slice_pnl
                slippage_cost += abs(exec_px - leg.current_price) * leg.multiplier * delta_c
                turnover += abs(exec_px * leg.multiplier * delta_c)

            self.closed_legs_pnl += realized_pnl
        else:
            k = delta_units
            for leg, ratio in zip(self.legs, ratios):
                delta_c = k * ratio
                if leg.action == "BUY":
                    exec_px = leg.current_price + slippage
                    cf = -exec_px * leg.multiplier * delta_c
                else:
                    exec_px = max(0.0, leg.current_price - slippage)
                    cf = exec_px * leg.multiplier * delta_c

                new_c = leg.contracts + delta_c
                leg.entry_price = (leg.entry_price * leg.contracts + exec_px * delta_c) / new_c
                leg.contracts = new_c
                cash_flow += cf
                slippage_cost += abs(exec_px - leg.current_price) * leg.multiplier * delta_c
                turnover += abs(exec_px * leg.multiplier * delta_c)

            self.initial_net_premium += cash_flow

        self.rebalance_count += 1
        return {
            "cash_flow": cash_flow,
            "realized_pnl": realized_pnl,
            "slippage_cost": slippage_cost,
            "turnover": turnover,
            "units_before": current_units,
            "units_after": new_units,
        }

    def update_state(self, quote_date: date, df_day: pl.DataFrame, chain_lookup: Optional[dict] = None) -> None:
        """
        Update the pricing and Greeks of all legs and current underlying spot price.
        """
        if df_day.height > 0:
            self.underlying_last = df_day["underlying_last"][0]
        for leg in self.legs:
            leg.update_price(quote_date, df_day, chain_lookup=chain_lookup)

    def get_margin_requirement(self, margin_mode: str, spot_price: float) -> float:
        """Calculates the margin required for the trade."""
        return calculate_legs_margin(self.legs, margin_mode, spot_price)

    def get_m2m_pnl(self) -> float:
        """
        Returns the total net P&L of the trade so far (including already closed legs).
        """
        return self.closed_legs_pnl + sum(leg.get_pnl() for leg in self.legs)

    @property
    def has_option_legs(self) -> bool:
        return any(leg.option_type in ("C", "P") for leg in self.legs)

    def get_dte(self, quote_date: date) -> int:
        """
        Returns the minimum DTE among all active option legs in the trade.
        """
        dtes = [leg.get_dte(quote_date) for leg in self.legs if leg.option_type != "UNDERLYING" and leg.expire_date is not None]
        if not dtes:
            return 0
        return min(dtes)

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

        if getattr(self, "rebalance_count", 0) > 0:
            pnl = self.get_open_pnl()
            premium_mag = abs(self.get_open_net_premium())
        else:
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

        # 3. DTE Limit Check (option legs only)
        if dte_limit is not None and self.has_option_legs:
            dte = self.get_dte(quote_date)
            if dte <= dte_limit:
                self.exit_reason = f"DTE Limit ({dte} <= {dte_limit})"
                return True

        return False

    def close_trade(
        self,
        quote_date: date,
        slippage: float,
        reason: Optional[str] = None,
        per_leg_slippage: Optional[List[float]] = None,
    ) -> float:
        """
        Closes the trade at the current price, adjusting for slippage.
        Returns the net cash inflow/outflow from closing the position.
        """
        self.status = "CLOSED"
        self.exit_date = quote_date
        if reason:
            self.exit_reason = reason

        closing_cash_flow = 0.0
        for idx, leg in enumerate(self.legs):
            leg_slip = (
                per_leg_slippage[idx]
                if (per_leg_slippage is not None and idx < len(per_leg_slippage))
                else slippage
            )
            # Slippage adjustment on exit:
            # BUY leg (closing is selling): exit_price = current_price - slippage
            # SELL leg (closing is buying back): exit_price = current_price + slippage
            if leg.action == "BUY":
                leg.exit_price = max(0.0, leg.current_price - leg_slip)
            else:
                leg.exit_price = max(0.0, leg.current_price + leg_slip)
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

    def get_total_margin(
        self,
        margin_mode: str,
        spot_price: Optional[float] = None,
        extra_trade: Optional[Trade] = None,
        exclude_trade: Optional[Trade] = None,
    ) -> float:
        """
        Returns the netted portfolio-level margin requirement across all active trades
        (optionally including `extra_trade` and/or excluding `exclude_trade`).
        """
        legs: List[Leg] = []
        resolved_spot = spot_price if spot_price is not None else 0.0
        for trade in self.active_trades:
            if exclude_trade is not None and trade is exclude_trade:
                continue
            legs.extend(trade.legs)
            if spot_price is None:
                t_spot = getattr(trade, "underlying_last", 0.0)
                if t_spot:
                    resolved_spot = t_spot
        if extra_trade is not None:
            legs.extend(extra_trade.legs)
            if spot_price is None:
                t_spot = getattr(extra_trade, "underlying_last", 0.0)
                if t_spot:
                    resolved_spot = t_spot
        return calculate_legs_margin(legs, margin_mode, resolved_spot)

    def get_sub_strategy_margin(
        self,
        margin_mode: str,
        strategy_id: str,
        spot_price: Optional[float] = None,
        exclude_trade: Optional[Trade] = None,
    ) -> float:
        """
        Returns the netted margin requirement of active trades belonging to a specific sub-strategy.
        """
        legs: List[Leg] = []
        resolved_spot = spot_price if spot_price is not None else 0.0
        for trade in self.active_trades:
            if getattr(trade, "strategy_id", "main") != strategy_id:
                continue
            if exclude_trade is not None and trade is exclude_trade:
                continue
            legs.extend(trade.legs)
            if spot_price is None:
                t_spot = getattr(trade, "underlying_last", 0.0)
                if t_spot:
                    resolved_spot = t_spot
        return calculate_legs_margin(legs, margin_mode, resolved_spot)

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

    def exit_trade(
        self,
        trade: Trade,
        quote_date: date,
        slippage: float,
        reason: Optional[str] = None,
        per_leg_slippage: Optional[List[float]] = None,
    ) -> None:
        if trade not in self.active_trades:
            return
            
        # Close position and get the liquidating cash flow
        closing_cash_flow = trade.close_trade(quote_date, slippage, reason, per_leg_slippage=per_leg_slippage)
        
        # Cash is adjusted by the liquidating value:
        # e.g., if we close short leg (cash outflow), we pay. If we close long leg (cash inflow), we receive.
        # This matches the sign of trade.close_trade()
        self.cash += closing_cash_flow
        
        self.active_trades.remove(trade)
        self.closed_trades.append(trade)

    def adjust_trade_units(self, trade: Trade, delta_units: int, slippage: float) -> Dict[str, float]:
        """
        Applies an in-place unit adjustment (partial trim or top-up) to an active trade
        and updates portfolio cash accordingly.
        """
        if trade not in self.active_trades:
            raise ValueError(f"Trade {trade.id} is not active in portfolio.")
        res = trade.adjust_units(delta_units, slippage)
        self.cash += res["cash_flow"]
        return res

    def get_sub_strategy_underlying_value(self, strategy_id: str) -> float:
        """
        Returns the total absolute mark-to-market notional value of active UNDERLYING legs
        belonging to a specific sub-strategy.
        """
        total = 0.0
        for trade in self.active_trades:
            if getattr(trade, "strategy_id", "main") != strategy_id:
                continue
            for leg in trade.legs:
                if leg.option_type == "UNDERLYING" and leg.contracts > 0:
                    total += abs(leg.get_m2m())
        return total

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
