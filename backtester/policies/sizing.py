from typing import Any
import math
from backtester.policies.base import SizingPolicy

class StaticSizingPolicy:
    """Fixed contract size per trade."""
    def __init__(self, contracts: int = 1):
        self.contracts = max(1, contracts)

    def calculate_contracts(self, portfolio: Any, setup: dict, market_data: dict) -> int:
        return self.contracts

class RiskPctSizingPolicy:
    """Sizes contracts so max risk does not exceed a fixed percentage of total equity."""
    def __init__(self, risk_pct: float = 0.01, min_contracts: int = 1):
        self.risk_pct = max(0.0001, min(1.0, risk_pct))
        self.min_contracts = max(1, min_contracts)

    def calculate_contracts(self, portfolio: Any, setup: dict, market_data: dict) -> int:
        alloc_eq = setup.get("allocated_equity")
        equity = float(alloc_eq) if (alloc_eq is not None and alloc_eq > 0) else portfolio.get_total_equity()
        risk_budget = equity * self.risk_pct
        risk_per_unit = setup.get("risk_per_contract", 100.0)
        if risk_per_unit <= 0.0:
            return self.min_contracts
        contracts = int(risk_budget // risk_per_unit)
        return max(self.min_contracts, contracts)

class DynamicVixSizingPolicy:
    """
    Adjusts contract size or risk allocation based on prevailing VIX regime.
    When VIX is high (expanding volatility / wider tail risks), size can be scaled down or adjusted.
    """
    def __init__(
        self,
        base_risk_pct: float = 0.02,
        vix_threshold: float = 25.0,
        high_vix_scale: float = 0.5,
        extreme_vix_threshold: float = 35.0,
        extreme_vix_scale: float = 0.25,
        min_contracts: int = 1
    ):
        self.base_risk_pct = base_risk_pct
        self.vix_threshold = vix_threshold
        self.high_vix_scale = high_vix_scale
        self.extreme_vix_threshold = extreme_vix_threshold
        self.extreme_vix_scale = extreme_vix_scale
        self.min_contracts = min_contracts

    def calculate_contracts(self, portfolio: Any, setup: dict, market_data: dict) -> int:
        alloc_eq = setup.get("allocated_equity")
        equity = float(alloc_eq) if (alloc_eq is not None and alloc_eq > 0) else portfolio.get_total_equity()
        raw_vix = market_data.get("vix", 20.0)
        if raw_vix is None or (isinstance(raw_vix, float) and math.isnan(raw_vix)):
            vix = 20.0
        else:
            vix = float(raw_vix) or 20.0
        
        effective_risk = self.base_risk_pct
        if vix >= self.extreme_vix_threshold:
            effective_risk *= self.extreme_vix_scale
        elif vix >= self.vix_threshold:
            effective_risk *= self.high_vix_scale
            
        risk_budget = equity * effective_risk
        risk_per_unit = setup.get("risk_per_contract", 100.0)
        if risk_per_unit <= 0.0:
            return self.min_contracts
        contracts = int(risk_budget // risk_per_unit)
        return max(self.min_contracts, contracts)
