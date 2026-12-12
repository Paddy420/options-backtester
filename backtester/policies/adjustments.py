from typing import List, Optional, Any, Literal
from datetime import date
import polars as pl

from backtester.policies.base import (
    AdjustmentPolicy,
    OrderAction,
    DoNothingAction,
    CloseTradeAction,
    RollTradeAction
)

class StandardExitPolicy:
    """
    Standard options trade exit policy:
    1. Profit Target (% of initial net credit)
    2. Stop Loss (% of initial net credit)
    3. DTE limit (minimum days to expiration)
    """
    def __init__(
        self,
        profit_target_pct: Optional[float] = 0.50,
        stop_loss_pct: Optional[float] = 2.00,
        dte_limit: Optional[int] = 2
    ):
        self.profit_target_pct = profit_target_pct
        self.stop_loss_pct = stop_loss_pct
        self.dte_limit = dte_limit

    def evaluate(
        self,
        trade: Any,
        quote_date: date,
        chain: pl.DataFrame,
        market_data: dict
    ) -> List[OrderAction]:
        if getattr(trade, "rebalance_count", 0) > 0 and hasattr(trade, "get_open_pnl") and hasattr(trade, "get_open_net_premium"):
            pnl = trade.get_open_pnl()
            premium_mag = abs(trade.get_open_net_premium())
        else:
            pnl = trade.get_m2m_pnl()
            premium_mag = abs(trade.initial_net_premium)

        # 1. Profit Target Check
        if self.profit_target_pct is not None and premium_mag > 0:
            target_pnl = premium_mag * self.profit_target_pct
            if pnl >= target_pnl:
                return [CloseTradeAction(reason=f"Profit Target ({self.profit_target_pct * 100:.0f}%)")]

        # 2. Stop Loss Check
        if self.stop_loss_pct is not None and premium_mag > 0:
            loss_limit = -premium_mag * self.stop_loss_pct
            if pnl <= loss_limit:
                return [CloseTradeAction(reason=f"Stop Loss ({self.stop_loss_pct * 100:.0f}%)")]

        # 3. DTE Limit Check (option legs only)
        if self.dte_limit is not None and getattr(trade, "has_option_legs", True) and trade.get_dte(quote_date) <= self.dte_limit:
            return [CloseTradeAction(reason=f"DTE Limit ({self.dte_limit})")]

        return []

class DeltaTriggerRollPolicy:
    """
    Triggers a roll when the delta of a short option leg breaches a threshold (e.g. short delta > 0.30).
    """
    def __init__(
        self,
        trigger_delta: float = 0.30,
        target_dte: Optional[int] = 30,
        target_delta: Optional[float] = None,
        roll_action: Literal["RECENTER", "ROLL_OUT", "ROLL_CREDIT"] = "RECENTER",
        min_roll_premium: Optional[float] = None,
        max_roll_delta: Optional[float] = None,
        max_target_dte: Optional[int] = None
    ):
        self.trigger_delta = trigger_delta
        self.target_dte = target_dte
        self.target_delta = target_delta
        self.roll_action = roll_action
        self.min_roll_premium = min_roll_premium
        self.max_roll_delta = max_roll_delta
        self.max_target_dte = max_target_dte

    def evaluate(
        self,
        trade: Any,
        quote_date: date,
        chain: pl.DataFrame,
        market_data: dict
    ) -> List[OrderAction]:
        # Find short option leg delta (skip UNDERLYING legs whose delta is always 1.0)
        for leg in trade.legs:
            if leg.action == "SELL" and getattr(leg, "option_type", "P") != "UNDERLYING":
                current_delta = abs(leg.delta)
                if current_delta >= self.trigger_delta:
                    return [RollTradeAction(
                        action_type=self.roll_action,
                        target_dte=self.target_dte,
                        target_delta=self.target_delta,
                        min_roll_premium=self.min_roll_premium,
                        max_roll_delta=self.max_roll_delta,
                        max_target_dte=self.max_target_dte,
                        reason=f"Delta Roll (Delta {current_delta:.2f} >= {self.trigger_delta:.2f})"
                    )]
        return []

class DteTriggerRollPolicy:
    """
    Triggers a roll when the trade DTE reaches a defense threshold (e.g. roll at 21 DTE out to 45 DTE).
    """
    def __init__(
        self,
        trigger_dte: int = 21,
        target_dte: int = 45,
        target_delta: Optional[float] = None,
        roll_action: Literal["RECENTER", "ROLL_OUT", "ROLL_CREDIT"] = "ROLL_OUT",
        min_roll_premium: Optional[float] = None
    ):
        self.trigger_dte = trigger_dte
        self.target_dte = target_dte
        self.target_delta = target_delta
        self.roll_action = roll_action
        self.min_roll_premium = min_roll_premium

    def evaluate(
        self,
        trade: Any,
        quote_date: date,
        chain: pl.DataFrame,
        market_data: dict
    ) -> List[OrderAction]:
        if not getattr(trade, "has_option_legs", True):
            return []
        if trade.get_dte(quote_date) <= self.trigger_dte:
            return [RollTradeAction(
                action_type=self.roll_action,
                target_dte=self.target_dte,
                target_delta=self.target_delta,
                min_roll_premium=self.min_roll_premium,
                reason=f"DTE Roll (DTE {trade.get_dte(quote_date)} <= {self.trigger_dte})"
            )]
        return []

class CompositeAdjustmentPolicy:
    """
    Evaluates a priority list of AdjustmentPolicies in sequence.
    Returns the actions of the first policy that triggers, or empty list if none trigger.
    """
    def __init__(self, policies: List[AdjustmentPolicy]):
        self.policies = policies

    def evaluate(
        self,
        trade: Any,
        quote_date: date,
        chain: pl.DataFrame,
        market_data: dict
    ) -> List[OrderAction]:
        for policy in self.policies:
            actions = policy.evaluate(trade, quote_date, chain, market_data)
            actionable = [a for a in (actions or []) if not isinstance(a, DoNothingAction)]
            if actionable:
                return actionable
        return []
