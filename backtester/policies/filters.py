from typing import List, Optional, Any
from datetime import date
from backtester.policies.base import FilterPolicy

class WeekdayFilterPolicy:
    """Allows trade entry only on specified weekdays (0=Monday, 6=Sunday)."""
    def __init__(self, weekdays: List[int]):
        self.weekdays = set(weekdays) if weekdays else set()

    def allow_entry(self, quote_date: date, market_data: dict) -> bool:
        if not self.weekdays:
            return True
        return quote_date.weekday() in self.weekdays

class VixRegimeFilterPolicy:
    """Filters entry based on market volatility regime (VIX thresholds)."""
    def __init__(self, min_vix: Optional[float] = None, max_vix: Optional[float] = None):
        self.min_vix = min_vix
        self.max_vix = max_vix

    def allow_entry(self, quote_date: date, market_data: dict) -> bool:
        vix = market_data.get("vix")
        if vix is None:
            return True
        if self.min_vix is not None and vix < self.min_vix:
            return False
        if self.max_vix is not None and vix > self.max_vix:
            return False
        return True

class CompositeFilterPolicy:
    """Combines multiple FilterPolicies via logical AND."""
    def __init__(self, policies: List[FilterPolicy]):
        self.policies = policies

    def allow_entry(self, quote_date: date, market_data: dict) -> bool:
        for policy in self.policies:
            if not policy.allow_entry(quote_date, market_data):
                return False
        return True
