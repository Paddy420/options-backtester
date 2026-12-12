import hashlib
import json
from datetime import date
from typing import List, Literal, Optional, Dict, Any
from pydantic import BaseModel, Field, ConfigDict, model_validator

class LegConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    action: Literal["BUY", "SELL"]
    option_type: Literal["C", "P", "UNDERLYING"]
    target_delta: Optional[float] = Field(None, description="Target delta (absolute value between 0.0 and 1.0)")
    strike_offset: Optional[float] = Field(None, description="Strike offset relative to previous leg (in index points)")
    target_dte: Optional[int] = Field(30, description="Target Days to Expiration (DTE)")
    contracts: int = Field(1, ge=1, description="Number of contracts (or shares for UNDERLYING) to trade for this leg")

    @model_validator(mode="after")
    def validate_delta_or_offset(self) -> 'LegConfig':
        if self.option_type == "UNDERLYING":
            return self
        if self.target_dte is None:
            raise ValueError("target_dte must be specified for option legs.")
        if self.target_delta is None and self.strike_offset is None:
            raise ValueError("Either target_delta or strike_offset must be specified.")
        if self.target_delta is not None and self.strike_offset is not None:
            raise ValueError("Cannot specify both target_delta and strike_offset.")
        return self


def _validate_strategy_unit_legs(legs: List[LegConfig], roll_rules: List[Any]) -> None:
    """Validates leg composition and logic-gates option-only rules for UNDERLYING units."""
    if not legs:
        return
    has_underlying = any(l.option_type == "UNDERLYING" for l in legs)
    has_options = any(l.option_type in ("C", "P") for l in legs)
    if has_underlying and has_options:
        raise ValueError("Cannot mix UNDERLYING legs with option legs in the same strategy or sub-strategy.")
    if has_underlying:
        if roll_rules:
            raise ValueError("roll_rules are not supported for UNDERLYING strategies.")
        return
    if legs[0].strike_offset is not None:
        raise ValueError("The first option leg cannot have a strike_offset. It must be defined by target_delta.")

class EntryFilters(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    weekdays: List[int] = Field(default_factory=list, description="Days of the week to allow trade entry (0=Monday, 6=Sunday)")
    min_underlying_price: Optional[float] = Field(None, ge=0.0, description="Minimum price of underlying index to enter trades")
    sma_period: int = Field(50, ge=1, description="Simple Moving Average period for the price trend")
    atr_period: int = Field(14, ge=1, description="Average True Range period for volatility measurement")
    distance_to_sma_atr_min: Optional[float] = Field(None, description="Minimum distance from SMA in units of ATR")
    distance_to_sma_atr_max: Optional[float] = Field(None, description="Maximum distance from SMA in units of ATR")
    custom_entry_rules: List[str] = Field(default_factory=list, description="Custom text-based rules for entry (e.g. close > sma(50))")
    custom_filters: Optional[Dict[str, Any]] = Field(None, description="Optional custom signal parameters")
    min_entry_premium: Optional[float] = Field(None, description="Minimum net premium points required to enter a trade (positive for credit, negative for debit)")
    min_days_between_entries: Optional[int] = Field(None, ge=1, description="Minimum calendar days between opened entries (e.g., 7 = at most once every 7 days)")
    max_entries_per_week: Optional[int] = Field(None, ge=1, description="Maximum opened entries per ISO calendar week")
    max_entries_per_month: Optional[int] = Field(None, ge=1, description="Maximum opened entries per calendar month")
    cooldown_after_exit_days: Optional[int] = Field(None, ge=1, description="Minimum calendar days after any closed trade before new entry")
    cooldown_after_loss_days: Optional[int] = Field(None, ge=1, description="Minimum calendar days after a losing trade before new entry")
    require_signal_reset: bool = Field(False, description="Require entry signal to become False at least once after an entry before allowing another")
    min_spot_move_pct_since_last_entry: Optional[float] = Field(None, ge=0.0, description="Minimum absolute percentage move in underlying since last entry (e.g., 2.0 = 2%)")

class ExitRules(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    profit_target_pct: Optional[float] = Field(0.50, description="Take profit target as a fraction of initial net premium (e.g., 0.50 = 50% profit)")
    stop_loss_pct: Optional[float] = Field(2.00, description="Stop loss limit as a multiple of initial net premium (e.g., 2.00 = 200% loss)")
    dte_limit: Optional[int] = Field(2, ge=0, description="Exit when minimum DTE of active legs drops to or below this value")
    custom_exit_rules: List[str] = Field(default_factory=list, description="Custom text-based rules for exit (e.g. close < ema(21))")

class RollRule(BaseModel):
    model_config = ConfigDict(frozen=True)

    trigger_event: Literal["DTE", "PROFIT", "LOSS", "UNDERLYING_TOUCH", "DELTA", "CUSTOM"]
    trigger_value: Optional[float] = Field(None, description="Numeric threshold value for trigger (e.g. 21.0 for DTE, 0.5 for PROFIT, 0.35 for DELTA)")
    trigger_rule: Optional[str] = Field(None, description="Custom expression string for CUSTOM trigger event")
    roll_action: Literal["RECENTER", "ROLL_OUT", "ROLL_CREDIT"] = Field("RECENTER", description="Rolling strategy action")
    target_dte: Optional[int] = Field(None, description="Target DTE for the rolled position")
    target_delta: Optional[float] = Field(None, description="Target delta for the rolled position")
    max_roll_delta: Optional[float] = Field(None, description="Absolute delta limit guardrail for rolling, e.g. 0.35")
    max_target_dte: Optional[int] = Field(None, description="Maximum DTE allowed when rolling for credit")
    keep_expiration: bool = Field(False, description="Whether to keep the exact same expiration date of the rolled trade rather than rolling out in time")
    min_roll_premium: Optional[float] = Field(None, description="Minimum net premium points required to execute a roll (positive for credit, negative for debit)")

    @model_validator(mode="after")
    def validate_roll_combination(self) -> 'RollRule':
        if self.max_roll_delta is not None and self.roll_action != "ROLL_CREDIT":
            raise ValueError("max_roll_delta can only be specified when roll_action is 'ROLL_CREDIT'.")
        if self.max_target_dte is not None and self.roll_action != "ROLL_CREDIT":
            raise ValueError("max_target_dte can only be specified when roll_action is 'ROLL_CREDIT'.")
        if self.max_target_dte is not None and self.target_dte is not None and self.max_target_dte < self.target_dte:
            raise ValueError("max_target_dte must be greater than or equal to target_dte.")
        if self.trigger_event == "CUSTOM" and not self.trigger_rule:
            raise ValueError("trigger_rule must be specified if trigger_event is 'CUSTOM'.")
        if self.trigger_event != "CUSTOM" and self.trigger_value is None and self.trigger_event != "UNDERLYING_TOUCH":
            raise ValueError(f"trigger_value must be specified for trigger_event '{self.trigger_event}'.")
        return self

class RebalanceConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    enabled: bool = Field(False, description="Enable portfolio / position-sizing rebalancing (opt-in, disabled by default)")
    trigger_mode: Literal["CALENDAR", "DRIFT", "CALENDAR_OR_DRIFT"] = Field(
        "CALENDAR",
        description="Trigger mode: CALENDAR (scheduled, optionally gated by drift band), DRIFT (immediate when relative drift >= threshold), CALENDAR_OR_DRIFT (either)",
    )
    frequency: Literal["WEEKLY", "MONTHLY", "QUARTERLY", "YEARLY"] = Field(
        "MONTHLY",
        description="Calendar rebalance frequency when trigger_mode is CALENDAR or CALENDAR_OR_DRIFT",
    )
    drift_threshold_pct: Optional[float] = Field(
        None,
        ge=0.0,
        le=1.0,
        description="Relative drift threshold vs. target allocation (e.g., 0.10 = ±10% relative to target). Required for DRIFT / CALENDAR_OR_DRIFT; optional band filter for CALENDAR.",
    )
    scale_open_options: bool = Field(
        False,
        description="Whether to actively scale (partial close / add-on) already-open option trades during rebalance. UNDERLYING positions are always actively rebalanced.",
    )
    min_dte_for_scale_up: int = Field(
        7,
        ge=0,
        description="Minimum remaining DTE required to scale UP an open option trade (0 = no limit). Scaling DOWN is always allowed.",
    )

    @model_validator(mode="after")
    def validate_rebalance(self) -> 'RebalanceConfig':
        if self.enabled and self.trigger_mode in ("DRIFT", "CALENDAR_OR_DRIFT"):
            if self.drift_threshold_pct is None or self.drift_threshold_pct <= 0.0:
                raise ValueError("drift_threshold_pct (> 0) must be specified when trigger_mode is 'DRIFT' or 'CALENDAR_OR_DRIFT'.")
        return self


class SubStrategyConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    id: str = Field("sub_1", description="Unique identifier of the sub-strategy within the composite")
    name: str = Field("Strategie 1", description="Display name of the sub-strategy")
    source_run_id: Optional[int] = Field(None, description="Optional Leaderboard run_id used as template")
    allocation_pct: float = Field(1.0, gt=0.0, le=1.0, description="Capital & risk budget share allocated to this sub-strategy (0.0 to 1.0)")
    max_margin_usage_pct: Optional[float] = Field(None, ge=0.0, description="Optional sub-strategy margin cap relative to allocated capital")
    activation_rules: List[str] = Field(default_factory=list, description="Regime/market rules required for this sub-strategy to be active (empty = always active)")
    force_exit_on_deactivate: bool = Field(False, description="Whether to immediately close open trades of this sub-strategy when activation_rules evaluate to False")
    scale_open_options: Optional[bool] = Field(None, description="Optional per-sub-strategy override for actively scaling open option trades during rebalance")
    legs: List[LegConfig] = Field(default_factory=list, description="Strategy option legs")
    entry_filters: EntryFilters = Field(default_factory=EntryFilters)
    exit_rules: ExitRules = Field(default_factory=ExitRules)
    roll_rules: List[RollRule] = Field(default_factory=list, description="Rules to roll active positions")
    sizing_mode: Literal["STATIC", "RISK_PCT"] = Field("STATIC", description="Position sizing mode (STATIC or RISK_PCT)")
    risk_pct: float = Field(0.01, ge=0.0, le=1.0, description="Percentage of allocated equity risked per trade")
    fixed_contracts: Optional[int] = Field(None, ge=1, description="Optional fixed contract count override")
    policy_code: Optional[str] = Field(None, description="Optional custom Python policy code for this sub-strategy")

    @model_validator(mode="after")
    def validate_legs(self) -> 'SubStrategyConfig':
        _validate_strategy_unit_legs(self.legs, self.roll_rules)
        return self


class BacktestConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    symbol: str = Field("SPX", description="Ticker symbol of the underlying asset (e.g. SPX, QQQ)")
    start_date: date
    end_date: date
    initial_capital: float = Field(..., gt=0.0)
    slippage: float = Field(0.05, ge=0.0, description="Constant premium slippage per option leg transaction")
    index_file_path: str = Field(..., description="Path to the Parquet/CSV file containing the underlying index history")
    options_dir: str = Field(..., description="Directory containing yearly options parquet files (e.g., spx_eod_YYYY.parquet)")
    legs: List[LegConfig] = Field(default_factory=list, description="Strategy option legs")
    entry_filters: EntryFilters = Field(default_factory=EntryFilters)
    exit_rules: ExitRules = Field(default_factory=ExitRules)
    roll_rules: List[RollRule] = Field(default_factory=list, description="Rules to roll active positions")
    sizing_mode: Literal["STATIC", "RISK_PCT"] = Field("STATIC", description="Position sizing mode (STATIC or RISK_PCT)")
    risk_pct: float = Field(0.01, ge=0.0, le=1.0, description="Percentage of portfolio equity risked per trade")
    fixed_contracts: Optional[int] = Field(None, ge=1, description="Optional fixed contract count override")
    margin_mode: Literal["REG_T", "CASH_SECURED"] = Field("REG_T", description="Margin requirement model")
    max_margin_usage_pct: float = Field(1.0, ge=0.0, description="Limit of margin to equity ratio allowed (e.g. 1.0 = 100%)")
    earn_interest: bool = Field(True, description="Whether the cash balance earns the daily risk-free rate interest")
    sharpe_frequency: Literal["DAILY", "WEEKLY", "MONTHLY"] = Field("DAILY", description="Frequency of returns for Sharpe ratio calculation")
    policy_code: Optional[str] = Field(None, description="Optional custom Python policy code validated by PreFlightValidator")
    close_open_trades_on_end: bool = Field(False, description="Whether to automatically exit active trades at the end of the simulation period")
    sub_strategies: List[SubStrategyConfig] = Field(default_factory=list, description="Optional list of sub-strategies for composite portfolio execution")
    rebalance: Optional[RebalanceConfig] = Field(None, description="Optional portfolio & position-sizing rebalancing configuration (disabled by default)")

    @model_validator(mode="after")
    def validate_legs(self) -> 'BacktestConfig':
        _validate_strategy_unit_legs(self.legs, self.roll_rules)
        return self


def _canonicalize_strategy_unit(unit_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Canonicalizes legs, entry_filters, exit_rules, roll_rules, sizing, and policy_code for hashing."""
    legs = []
    for l in unit_dict.get("legs", []) or []:
        if isinstance(l, dict):
            l_dict = l
        elif hasattr(l, "model_dump"):
            l_dict = l.model_dump()
        else:
            continue
        legs.append({
            "action": str(l_dict.get("action", "")).upper(),
            "option_type": str(l_dict.get("option_type", "")).upper(),
            "contracts": int(l_dict.get("contracts", 1)),
            "target_dte": int(l_dict["target_dte"]) if l_dict.get("target_dte") is not None else None,
            "target_delta": round(float(l_dict["target_delta"]), 4) if l_dict.get("target_delta") is not None else None,
            "strike_offset": round(float(l_dict["strike_offset"]), 2) if l_dict.get("strike_offset") is not None else None,
        })

    ef = unit_dict.get("entry_filters") or {}
    if hasattr(ef, "model_dump"):
        ef = ef.model_dump()
    elif not isinstance(ef, dict):
        ef = {}
    entry_filters = {
        "weekdays": sorted(list(ef.get("weekdays") or [])),
        "min_underlying_price": round(float(ef["min_underlying_price"]), 2) if ef.get("min_underlying_price") is not None else None,
        "sma_period": int(ef.get("sma_period", 50)),
        "atr_period": int(ef.get("atr_period", 14)),
        "distance_to_sma_atr_min": round(float(ef["distance_to_sma_atr_min"]), 4) if ef.get("distance_to_sma_atr_min") is not None else None,
        "distance_to_sma_atr_max": round(float(ef["distance_to_sma_atr_max"]), 4) if ef.get("distance_to_sma_atr_max") is not None else None,
        "custom_entry_rules": sorted([str(r).strip() for r in (ef.get("custom_entry_rules") or []) if str(r).strip()]),
        "min_entry_premium": round(float(ef["min_entry_premium"]), 4) if ef.get("min_entry_premium") is not None else None,
    }
    for opt_int_key in (
        "min_days_between_entries",
        "max_entries_per_week",
        "max_entries_per_month",
        "cooldown_after_exit_days",
        "cooldown_after_loss_days",
    ):
        if ef.get(opt_int_key) is not None:
            entry_filters[opt_int_key] = int(ef[opt_int_key])
    if ef.get("require_signal_reset"):
        entry_filters["require_signal_reset"] = True
    if ef.get("min_spot_move_pct_since_last_entry") is not None:
        entry_filters["min_spot_move_pct_since_last_entry"] = round(float(ef["min_spot_move_pct_since_last_entry"]), 6)

    er = unit_dict.get("exit_rules") or {}
    if hasattr(er, "model_dump"):
        er = er.model_dump()
    elif not isinstance(er, dict):
        er = {}
    exit_rules = {
        "profit_target_pct": round(float(er["profit_target_pct"]), 4) if er.get("profit_target_pct") is not None else None,
        "stop_loss_pct": round(float(er["stop_loss_pct"]), 4) if er.get("stop_loss_pct") is not None else None,
        "dte_limit": int(er["dte_limit"]) if er.get("dte_limit") is not None else None,
        "custom_exit_rules": sorted([str(r).strip() for r in (er.get("custom_exit_rules") or []) if str(r).strip()]),
    }

    rr_list = []
    for r in unit_dict.get("roll_rules", []) or []:
        if isinstance(r, dict):
            r_dict = r
        elif hasattr(r, "model_dump"):
            r_dict = r.model_dump()
        else:
            continue
        rr_list.append({
            "trigger_event": str(r_dict.get("trigger_event", "")).upper(),
            "trigger_value": round(float(r_dict["trigger_value"]), 4) if r_dict.get("trigger_value") is not None else None,
            "trigger_rule": str(r_dict.get("trigger_rule", "")).strip() or None,
            "roll_action": str(r_dict.get("roll_action", "")).upper(),
            "target_dte": int(r_dict["target_dte"]) if r_dict.get("target_dte") is not None else None,
            "target_delta": round(float(r_dict["target_delta"]), 4) if r_dict.get("target_delta") is not None else None,
            "max_roll_delta": round(float(r_dict["max_roll_delta"]), 4) if r_dict.get("max_roll_delta") is not None else None,
            "max_target_dte": int(r_dict["max_target_dte"]) if r_dict.get("max_target_dte") is not None else None,
            "keep_expiration": bool(r_dict.get("keep_expiration", False)),
            "min_roll_premium": round(float(r_dict["min_roll_premium"]), 4) if r_dict.get("min_roll_premium") is not None else None,
        })
    rr_list.sort(key=lambda x: (x["trigger_event"], str(x["trigger_value"]), x["roll_action"]))

    return {
        "sizing_mode": str(unit_dict.get("sizing_mode", "STATIC")).upper(),
        "risk_pct": round(float(unit_dict.get("risk_pct", 0.01)), 4),
        "fixed_contracts": int(unit_dict.get("fixed_contracts", 1)) if unit_dict.get("fixed_contracts") is not None else 1,
        "legs": legs,
        "entry_filters": entry_filters,
        "exit_rules": exit_rules,
        "roll_rules": rr_list,
        "policy_code": (unit_dict.get("policy_code") or "").strip() or None,
    }


def compute_config_hash(cfg: Any) -> str:
    """
    Computes a deterministic 16-character SHA-256 fingerprint for a strategy configuration.
    Canonicalizes all parameters that affect backtesting logic, ignoring runtime file paths.
    """
    if hasattr(cfg, "model_dump"):
        cfg_dict = cfg.model_dump()
    elif isinstance(cfg, dict):
        cfg_dict = cfg
    else:
        cfg_dict = dict(cfg)

    symbol = cfg_dict.get("symbol")
    if not symbol and "options_dir" in cfg_dict:
        parts = [p for p in str(cfg_dict["options_dir"]).replace("\\", "/").split("/") if p and p != "parquet"]
        symbol = parts[-1].upper() if parts else "SPX"
    symbol = str(symbol or "SPX").upper()

    base_unit = _canonicalize_strategy_unit(cfg_dict)
    raw_subs = cfg_dict.get("sub_strategies") or []
    canon_subs = []
    for idx, s in enumerate(raw_subs):
        s_dict = s if isinstance(s, dict) else (s.model_dump() if hasattr(s, "model_dump") else dict(s))
        s_unit = _canonicalize_strategy_unit(s_dict)
        act_rules = sorted([str(r).strip() for r in (s_dict.get("activation_rules") or []) if str(r).strip()])
        sub_canon = {
            "id": str(s_dict.get("id") or f"sub_{idx+1}"),
            "allocation_pct": round(float(s_dict.get("allocation_pct", 1.0)), 4),
            "max_margin_usage_pct": round(float(s_dict["max_margin_usage_pct"]), 4) if s_dict.get("max_margin_usage_pct") is not None else None,
            "activation_rules": act_rules,
            "force_exit_on_deactivate": bool(s_dict.get("force_exit_on_deactivate", False)),
            **s_unit,
        }
        if s_dict.get("scale_open_options") is not None:
            sub_canon["scale_open_options"] = bool(s_dict["scale_open_options"])
        canon_subs.append(sub_canon)

    is_composite = (
        len(canon_subs) > 1
        or (
            len(canon_subs) == 1
            and (
                canon_subs[0]["allocation_pct"] != 1.0
                or bool(canon_subs[0]["activation_rules"])
                or canon_subs[0]["max_margin_usage_pct"] is not None
            )
        )
    )

    canonical = {
        "symbol": symbol,
        "start_date": str(cfg_dict.get("start_date", "")),
        "end_date": str(cfg_dict.get("end_date", "")),
        "initial_capital": round(float(cfg_dict.get("initial_capital", 100000.0)), 2),
        "slippage": round(float(cfg_dict.get("slippage", 0.05)), 4),
        "margin_mode": str(cfg_dict.get("margin_mode", "REG_T")).upper(),
        "max_margin_usage_pct": round(float(cfg_dict.get("max_margin_usage_pct", 1.0)), 4),
        "earn_interest": bool(cfg_dict.get("earn_interest", True)),
        "close_open_trades_on_end": bool(cfg_dict.get("close_open_trades_on_end", False)),
        **base_unit,
    }
    if is_composite:
        canonical["sub_strategies"] = canon_subs

    reb = cfg_dict.get("rebalance")
    if reb is not None:
        reb_dict = reb if isinstance(reb, dict) else (reb.model_dump() if hasattr(reb, "model_dump") else dict(reb))
        if bool(reb_dict.get("enabled", False)):
            canonical["rebalance"] = {
                "enabled": True,
                "trigger_mode": str(reb_dict.get("trigger_mode", "CALENDAR")).upper(),
                "frequency": str(reb_dict.get("frequency", "MONTHLY")).upper(),
                "drift_threshold_pct": round(float(reb_dict["drift_threshold_pct"]), 4) if reb_dict.get("drift_threshold_pct") is not None else None,
                "scale_open_options": bool(reb_dict.get("scale_open_options", False)),
                "min_dte_for_scale_up": int(reb_dict.get("min_dte_for_scale_up", 7)),
            }

    encoded = json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]

