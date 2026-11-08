from dataclasses import dataclass
from typing import List, Optional, Protocol, runtime_checkable, Literal, Any
from datetime import date
import polars as pl

# ---------------------------------------------------------------------------
# Order Actions: Standardized atomic actions emitted by AdjustmentPolicies
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class OrderAction:
    """Base class for all discrete portfolio actions."""
    pass

@dataclass(frozen=True)
class DoNothingAction(OrderAction):
    """Explicitly signals no adjustment needed today."""
    pass

@dataclass(frozen=True)
class CloseLegAction(OrderAction):
    """Closes an individual leg by index in the trade."""
    leg_index: int
    reason: str = "Policy Exit"

@dataclass(frozen=True)
class OpenLegAction(OrderAction):
    """Adds a new leg to an existing trade or creates a hedge leg."""
    action: Literal["BUY", "SELL"]
    option_type: Literal["C", "P"]
    target_delta: Optional[float] = None
    strike_offset: Optional[float] = None
    target_dte: int = 30
    contracts: int = 1

@dataclass(frozen=True)
class RollLegAction(OrderAction):
    """Rolls an individual leg out or to a new strike."""
    closing_leg_index: int
    target_delta: Optional[float] = None
    target_dte: int = 30
    min_credit: Optional[float] = None

@dataclass(frozen=True)
class CloseTradeAction(OrderAction):
    """Closes all legs of the active trade."""
    reason: str = "Exit Condition Met"

@dataclass(frozen=True)
class RollTradeAction(OrderAction):
    """Rolls the entire multi-leg trade structure."""
    action_type: Literal["RECENTER", "ROLL_OUT", "ROLL_CREDIT"] = "RECENTER"
    target_dte: Optional[int] = None
    target_delta: Optional[float] = None
    min_roll_premium: Optional[float] = None
    max_roll_delta: Optional[float] = None
    max_target_dte: Optional[int] = None
    keep_expiration: bool = False
    reason: str = "Roll Triggered"

# ---------------------------------------------------------------------------
# Composable Policy Protocols (Type-Safe Contracts)
# ---------------------------------------------------------------------------

@runtime_checkable
class FilterPolicy(Protocol):
    """
    Evaluates whether the market environment allows entering a new trade on quote_date.
    """
    def allow_entry(self, quote_date: date, market_data: dict) -> bool:
        ...

@runtime_checkable
class SizingPolicy(Protocol):
    """
    Calculates the number of contracts to trade based on portfolio capital and market context.
    """
    def calculate_contracts(
        self,
        portfolio: Any,
        setup: dict,
        market_data: dict
    ) -> int:
        ...

@runtime_checkable
class AdjustmentPolicy(Protocol):
    """
    Evaluates open trades daily and returns a list of OrderActions (e.g. exit, roll, hedge).
    """
    def evaluate(
        self,
        trade: Any,
        quote_date: date,
        chain: pl.DataFrame,
        market_data: dict
    ) -> List[OrderAction]:
        ...
