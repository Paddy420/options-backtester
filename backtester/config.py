from datetime import date
from typing import List, Literal, Optional, Dict, Any
from pydantic import BaseModel, Field, model_validator

class LegConfig(BaseModel):
    action: Literal["BUY", "SELL"]
    option_type: Literal["C", "P"]
    target_delta: Optional[float] = Field(None, description="Target delta (absolute value between 0.0 and 1.0)")
    strike_offset: Optional[float] = Field(None, description="Strike offset relative to previous leg (in index points)")
    target_dte: int = Field(..., description="Target Days to Expiration (DTE)")
    contracts: int = Field(1, ge=1, description="Number of contracts to trade for this leg")

    @model_validator(mode="before")
    @classmethod
    def sanitize_leg_input(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            mode = data.pop("mode", None)
            t_delta = data.get("target_delta")
            s_offset = data.get("strike_offset")
            if t_delta is not None and s_offset is not None:
                if mode == "OFFSET":
                    data["target_delta"] = None
                elif mode == "DELTA":
                    data["strike_offset"] = None
                else:
                    data["target_delta"] = None
            if not data.get("contracts") or data.get("contracts") < 1:
                data["contracts"] = 1
        return data

    @model_validator(mode="after")
    def validate_delta_or_offset(self) -> 'LegConfig':
        if self.target_delta is None and self.strike_offset is None:
            raise ValueError("Either target_delta or strike_offset must be specified.")
        if self.target_delta is not None and self.strike_offset is not None:
            raise ValueError("Cannot specify both target_delta and strike_offset.")
        return self

    class Config:
        frozen = True
        extra = "ignore"

class EntryFilters(BaseModel):
    weekdays: List[int] = Field(default_factory=list, description="Days of the week to allow trade entry (0=Monday, 6=Sunday)")
    min_underlying_price: Optional[float] = Field(None, ge=0.0, description="Minimum price of underlying index to enter trades")
    sma_period: int = Field(50, ge=1, description="Simple Moving Average period for the price trend")
    atr_period: int = Field(14, ge=1, description="Average True Range period for volatility measurement")
    distance_to_sma_atr_min: Optional[float] = Field(None, description="Minimum distance from SMA in units of ATR")
    distance_to_sma_atr_max: Optional[float] = Field(None, description="Maximum distance from SMA in units of ATR")
    custom_entry_rules: List[str] = Field(default_factory=list, description="Custom text-based rules for entry (e.g. close > sma(50))")
    custom_filters: Optional[Dict[str, Any]] = Field(None, description="Optional custom signal parameters")
    min_entry_premium: Optional[float] = Field(None, description="Minimum net premium points required to enter a trade (positive for credit, negative for debit)")

    class Config:
        frozen = True
        extra = "ignore"

class ExitRules(BaseModel):
    profit_target_pct: Optional[float] = Field(0.50, description="Take profit target as a fraction of initial net premium (e.g., 0.50 = 50% profit)")
    stop_loss_pct: Optional[float] = Field(2.00, description="Stop loss limit as a multiple of initial net premium (e.g., 2.00 = 200% loss)")
    dte_limit: Optional[int] = Field(2, ge=0, description="Exit when minimum DTE of active legs drops to or below this value")
    custom_exit_rules: List[str] = Field(default_factory=list, description="Custom text-based rules for exit (e.g. close < ema(21))")

    class Config:
        frozen = True
        extra = "ignore"

class RollRule(BaseModel):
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

    class Config:
        frozen = True

class BacktestConfig(BaseModel):
    symbol: str = Field("SPX", description="Ticker symbol of the underlying asset (e.g. SPX, QQQ)")
    start_date: date
    end_date: date
    initial_capital: float = Field(..., gt=0.0)
    slippage: float = Field(0.05, ge=0.0, description="Constant premium slippage per option leg transaction")
    index_file_path: str = Field(..., description="Path to the Parquet/CSV file containing the underlying index history")
    options_dir: str = Field(..., description="Directory containing yearly options parquet files (e.g., spx_eod_YYYY.parquet)")
    legs: List[LegConfig] = Field(..., description="Strategy option legs")
    entry_filters: EntryFilters = Field(default_factory=EntryFilters)
    exit_rules: ExitRules = Field(default_factory=ExitRules)
    roll_rules: List[RollRule] = Field(default_factory=list, description="Rules to roll active positions")
    sizing_mode: Literal["STATIC", "RISK_PCT"] = Field("STATIC", description="Position sizing mode (STATIC or RISK_PCT)")
    risk_pct: float = Field(0.01, ge=0.0, le=1.0, description="Percentage of portfolio equity risked per trade")
    margin_mode: Literal["REG_T", "CASH_SECURED"] = Field("REG_T", description="Margin requirement model")
    max_margin_usage_pct: float = Field(1.0, ge=0.0, description="Limit of margin to equity ratio allowed (e.g. 1.0 = 100%)")
    earn_interest: bool = Field(True, description="Whether the cash balance earns the daily risk-free rate interest")
    sharpe_frequency: Literal["DAILY", "WEEKLY", "MONTHLY"] = Field("DAILY", description="Frequency of returns for Sharpe ratio calculation")
    policy_code: Optional[str] = Field(None, description="Optional custom Python policy code validated by PreFlightValidator")
    close_open_trades_on_end: bool = Field(False, description="Whether to automatically exit active trades at the end of the simulation period")

    @model_validator(mode="before")
    @classmethod
    def sanitize_backtest_config(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = dict(data)
            raw_legs = data.get("legs")
            if raw_legs and isinstance(raw_legs, list) and len(raw_legs) > 0:
                new_legs = list(raw_legs)
                first = new_legs[0]
                if isinstance(first, dict) and first.get("strike_offset") is not None:
                    first = dict(first)
                    first["target_delta"] = first.get("target_delta") or 0.20
                    first["strike_offset"] = None
                    new_legs[0] = first
                data["legs"] = new_legs
        return data

    @model_validator(mode="after")
    def validate_legs(self) -> 'BacktestConfig':
        if self.legs:
            if self.legs[0].strike_offset is not None:
                raise ValueError("The first option leg cannot have a strike_offset. It must be defined by target_delta.")
        return self

    class Config:
        frozen = True
        extra = "ignore"
