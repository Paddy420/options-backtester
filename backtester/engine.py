from datetime import date
import math
from typing import List, Dict, Any, Tuple, Optional
import polars as pl
import logging

from backtester.config import BacktestConfig, LegConfig, SubStrategyConfig
from backtester.data_manager import DataManager
from backtester.signal_engine import SignalEngine
from backtester.portfolio import Portfolio, Leg, Trade, calculate_legs_margin

logger = logging.getLogger(__name__)


def _resolve_valid_mid(row_dict: Dict[str, Any], option_type: str, spot_price: float) -> Optional[float]:
    """
    Resolve a valid option mid price from bid/ask (only if at least one side > 0)
    or fall back to last > 0, and reject deep-ITM quotes priced below 90% of intrinsic value.
    """
    bid = row_dict.get("bid")
    ask = row_dict.get("ask")
    mid: Optional[float] = None

    if bid is not None and ask is not None and bid >= 0 and ask >= 0 and (bid > 0 or ask > 0):
        mid = (bid + ask) / 2.0
    elif row_dict.get("last") is not None and row_dict.get("last") > 0:
        mid = float(row_dict["last"])

    if mid is None or mid <= 0.0:
        return None

    strike = float(row_dict.get("strike") or 0.0)
    if spot_price > 0.0 and strike > 0.0:
        intrinsic = max(0.0, spot_price - strike) if option_type == "C" else max(0.0, strike - spot_price)
        if intrinsic > 10.0 and mid < 0.50:
            return None

    return mid


def _filter_plausible_contracts(df_exp: pl.DataFrame, option_type: str, spot_price: float) -> pl.DataFrame:
    """Filter out zero-price and placeholder deep-ITM quotes before contract selection."""
    has_last = "last" in df_exp.columns
    price_cond = (pl.col("bid") > 0.0) | (pl.col("ask") > 0.0)
    if has_last:
        price_cond = price_cond | (pl.col("last") > 0.0)
    df_filtered = df_exp.filter(price_cond)

    if df_filtered.height == 0 or spot_price <= 0.0:
        return df_filtered

    mid_expr = (
        pl.when((pl.col("bid") >= 0.0) & (pl.col("ask") >= 0.0) & ((pl.col("bid") > 0.0) | (pl.col("ask") > 0.0)))
        .then((pl.col("bid") + pl.col("ask")) / 2.0)
        .otherwise(pl.col("last") if has_last else pl.lit(0.0))
    )
    intrinsic_expr = (
        pl.max_horizontal(pl.lit(0.0), pl.lit(spot_price) - pl.col("strike"))
        if option_type == "C"
        else pl.max_horizontal(pl.lit(0.0), pl.col("strike") - pl.lit(spot_price))
    )
    return df_filtered.filter((intrinsic_expr <= 10.0) | (mid_expr >= 0.50))


class SubStrategyRuntime:
    """Encapsulates runtime state, signals, rules, and policies for a single strategy unit (standalone or composite slot)."""

    def __init__(
        self,
        cfg: SubStrategyConfig,
        index_file_path: str,
        explicit_policies: Optional[List[Any]] = None,
    ):
        self.cfg = cfg
        self.id = cfg.id
        self.name = cfg.name
        self.signal_engine = SignalEngine(index_file_path, cfg.entry_filters)
        self.signal_dates: set = set()

        self.adjustment_policies: List[Any] = []
        self.sizing_policy: Optional[Any] = None
        self.filter_policies: List[Any] = []

        # Stateful Entry-Stop / Entry-Throttling tracking (per sub-strategy)
        self.last_entry_date: Optional[date] = None
        self.last_entry_spot: Optional[float] = None
        self.last_exit_date: Optional[date] = None
        self.last_loss_exit_date: Optional[date] = None
        self.entries_by_week: Dict[Tuple[int, int], int] = {}
        self.entries_by_month: Dict[Tuple[int, int], int] = {}
        self.waiting_for_signal_reset: bool = False

        if explicit_policies:
            for p in explicit_policies:
                self.register_policy(p)
        elif getattr(cfg, "policy_code", None):
            from backtester.policies import PreFlightValidator
            is_valid, msg, instance = PreFlightValidator.validate(cfg.policy_code)
            if not is_valid:
                raise ValueError(f"Invalid policy_code in BacktestConfig/SubStrategy '{cfg.name}': {msg}")
            self.register_policy(instance)

        from backtester.rule_parser import parse_and_rewrite_rule

        self.parsed_activation_rules: List[Tuple[str, Any]] = []
        for rule in getattr(cfg, "activation_rules", []) or []:
            if not rule or not rule.strip():
                continue
            try:
                _, py_expr_str, _ = parse_and_rewrite_rule(rule)
                self.parsed_activation_rules.append((rule, compile(py_expr_str, "<activation_rule>", "eval")))
            except Exception as e:
                logger.error(f"Failed to parse activation rule '{rule}' for '{cfg.name}': {e}")

        self.parsed_exit_rules: List[Tuple[str, Any]] = []
        for rule in cfg.exit_rules.custom_exit_rules:
            if not rule.strip():
                continue
            try:
                _, py_expr_str, _ = parse_and_rewrite_rule(rule)
                self.parsed_exit_rules.append((rule, compile(py_expr_str, "<exit_rule>", "eval")))
            except Exception as e:
                logger.error(f"Failed to parse custom exit rule '{rule}': {e}")

        self.parsed_roll_rules: List[Tuple[str, Any, Any]] = []
        for r_rule in getattr(cfg, "roll_rules", []) or []:
            if r_rule.trigger_event == "CUSTOM" and r_rule.trigger_rule:
                if not r_rule.trigger_rule.strip():
                    continue
                try:
                    _, py_expr_str, _ = parse_and_rewrite_rule(r_rule.trigger_rule)
                    self.parsed_roll_rules.append((r_rule.trigger_rule, compile(py_expr_str, "<roll_rule>", "eval"), r_rule))
                except Exception as e:
                    logger.error(f"Failed to parse custom roll rule '{r_rule.trigger_rule}': {e}")

    def register_policy(self, p: Any) -> None:
        if hasattr(p, "evaluate"):
            self.adjustment_policies.append(p)
        if hasattr(p, "calculate_contracts"):
            self.sizing_policy = p
        if hasattr(p, "allow_entry"):
            self.filter_policies.append(p)

    def collect_custom_rules(self) -> List[str]:
        rules = (
            list(self.cfg.entry_filters.custom_entry_rules)
            + list(self.cfg.exit_rules.custom_exit_rules)
            + list(self.cfg.activation_rules or [])
        )
        for r_rule in getattr(self.cfg, "roll_rules", []) or []:
            if r_rule.trigger_event == "CUSTOM" and r_rule.trigger_rule:
                rules.append(r_rule.trigger_rule)
        if (
            self.cfg.entry_filters.distance_to_sma_atr_min is not None
            or self.cfg.entry_filters.distance_to_sma_atr_max is not None
        ):
            rules.append(f"sma({self.cfg.entry_filters.sma_period})")
            rules.append(f"atr({self.cfg.entry_filters.atr_period})")
        return rules

    def is_active(self, quote_date: date, indicator_lookup: Dict[date, Dict[str, Any]], spot_price: float = 0.0) -> bool:
        """Evaluates regime/market activation_rules on `quote_date` (True if empty)."""
        if not self.parsed_activation_rules:
            return True
        namespace: Dict[str, Any] = {}
        day_indicators = indicator_lookup.get(quote_date, {})
        for k, v in day_indicators.items():
            if k != "quote_date":
                namespace[k] = v
        if "underlying_last" in namespace and namespace["underlying_last"] is not None:
            namespace["price"] = namespace["underlying_last"]
            namespace["close"] = namespace["underlying_last"]
        else:
            namespace["underlying_last"] = spot_price
            namespace["price"] = spot_price
            namespace["close"] = spot_price

        for orig_rule, py_expr_str in self.parsed_activation_rules:
            try:
                val = eval(py_expr_str, {"__builtins__": {}, "abs": abs, "min": min, "max": max}, namespace)
                if isinstance(val, tuple) or not bool(val):
                    return False
            except Exception as e:
                logger.error(f"Error evaluating activation rule '{orig_rule}' for '{self.name}' on {quote_date}: {e}")
                return False
        return True

    def can_enter_after_throttle(self, quote_date: date, spot_price: float) -> Tuple[bool, str]:
        """Evaluates stateful Entry-Stop / Entry-Throttling rules for this sub-strategy."""
        ef = self.cfg.entry_filters

        if ef.require_signal_reset and self.waiting_for_signal_reset:
            return False, "require_signal_reset active (signal has not turned False since last entry)"

        if ef.min_days_between_entries is not None and self.last_entry_date is not None:
            elapsed = (quote_date - self.last_entry_date).days
            if elapsed < ef.min_days_between_entries:
                return False, f"min_days_between_entries ({elapsed}d < {ef.min_days_between_entries}d)"

        if ef.max_entries_per_week is not None:
            iso = quote_date.isocalendar()
            wk = (iso[0], iso[1])
            if self.entries_by_week.get(wk, 0) >= ef.max_entries_per_week:
                return False, f"max_entries_per_week ({self.entries_by_week[wk]} >= {ef.max_entries_per_week})"

        if ef.max_entries_per_month is not None:
            mk = (quote_date.year, quote_date.month)
            if self.entries_by_month.get(mk, 0) >= ef.max_entries_per_month:
                return False, f"max_entries_per_month ({self.entries_by_month[mk]} >= {ef.max_entries_per_month})"

        if ef.cooldown_after_exit_days is not None and self.last_exit_date is not None:
            elapsed = (quote_date - self.last_exit_date).days
            if elapsed < ef.cooldown_after_exit_days:
                return False, f"cooldown_after_exit_days ({elapsed}d < {ef.cooldown_after_exit_days}d)"

        if ef.cooldown_after_loss_days is not None and self.last_loss_exit_date is not None:
            elapsed = (quote_date - self.last_loss_exit_date).days
            if elapsed < ef.cooldown_after_loss_days:
                return False, f"cooldown_after_loss_days ({elapsed}d < {ef.cooldown_after_loss_days}d)"

        if (
            ef.min_spot_move_pct_since_last_entry is not None
            and self.last_entry_spot is not None
            and self.last_entry_spot > 0
            and spot_price > 0
        ):
            move_pct = abs(spot_price - self.last_entry_spot) / self.last_entry_spot * 100.0
            if move_pct < ef.min_spot_move_pct_since_last_entry:
                return (
                    False,
                    f"min_spot_move_pct_since_last_entry ({move_pct:.2f}% < {ef.min_spot_move_pct_since_last_entry:.2f}%)",
                )

        return True, ""

    def record_entry(self, quote_date: date, spot_price: float) -> None:
        """Records an actually opened trade for Entry-Stop state tracking."""
        self.last_entry_date = quote_date
        if spot_price and spot_price > 0:
            self.last_entry_spot = float(spot_price)
        iso = quote_date.isocalendar()
        wk = (iso[0], iso[1])
        self.entries_by_week[wk] = self.entries_by_week.get(wk, 0) + 1
        mk = (quote_date.year, quote_date.month)
        self.entries_by_month[mk] = self.entries_by_month.get(mk, 0) + 1
        if self.cfg.entry_filters.require_signal_reset:
            self.waiting_for_signal_reset = True

    def record_exit(self, quote_date: date, realized_pnl: float) -> None:
        """Records a closed trade for post-exit / post-loss cooldowns."""
        self.last_exit_date = quote_date
        if realized_pnl < 0:
            self.last_loss_exit_date = quote_date


class BacktestEngine:
    def __init__(self, config: BacktestConfig, policies: Optional[List[Any]] = None):
        self.config = config
        self.portfolio = Portfolio(config.initial_capital)
        self.data_manager = DataManager(config.options_dir)
        self.signal_engine = SignalEngine(config.index_file_path, config.entry_filters)
        self.daily_records: List[Dict[str, Any]] = []
        self.rebalance_events: List[Dict[str, Any]] = []

        # Build unified SubStrategyRuntime list (1 element for standalone, N for composite)
        self.sub_runtimes: List[SubStrategyRuntime] = []
        if getattr(config, "sub_strategies", None):
            for idx, sub_cfg in enumerate(config.sub_strategies):
                sub_id = sub_cfg.id or f"sub_{idx + 1}"
                normalized_sub = sub_cfg.model_copy(update={"id": sub_id}) if sub_cfg.id != sub_id else sub_cfg
                use_explicit = policies if (idx == 0 and not getattr(normalized_sub, "policy_code", None)) else None
                self.sub_runtimes.append(
                    SubStrategyRuntime(
                        cfg=normalized_sub,
                        index_file_path=config.index_file_path,
                        explicit_policies=use_explicit,
                    )
                )
        else:
            single_sub_cfg = SubStrategyConfig(
                id="main",
                name="Main",
                allocation_pct=1.0,
                max_margin_usage_pct=config.max_margin_usage_pct,
                activation_rules=[],
                force_exit_on_deactivate=False,
                legs=config.legs,
                entry_filters=config.entry_filters,
                exit_rules=config.exit_rules,
                roll_rules=config.roll_rules,
                sizing_mode=config.sizing_mode,
                risk_pct=config.risk_pct,
                fixed_contracts=getattr(config, "fixed_contracts", None),
                policy_code=None if policies else getattr(config, "policy_code", None),
            )
            self.sub_runtimes.append(
                SubStrategyRuntime(
                    cfg=single_sub_cfg,
                    index_file_path=config.index_file_path,
                    explicit_policies=policies,
                )
            )

        self.sub_runtime_map: Dict[str, SubStrategyRuntime] = {s.id: s for s in self.sub_runtimes}

        # Expose primary runtime attributes on BacktestEngine for backwards compatibility
        primary = self.sub_runtimes[0]
        self.adjustment_policies = primary.adjustment_policies
        self.sizing_policy = primary.sizing_policy
        self.filter_policies = primary.filter_policies
        self.parsed_exit_rules = primary.parsed_exit_rules
        self.parsed_roll_rules = primary.parsed_roll_rules

        # Precalculate technical indicators once for the union of all custom rules across all sub-strategies
        all_rules: List[str] = []
        for sub in self.sub_runtimes:
            all_rules.extend(sub.collect_custom_rules())
        self.signal_engine.precalculate_indicators(all_rules)
        for sub in self.sub_runtimes:
            sub.signal_engine.df_index = self.signal_engine.df_index

    def _register_policy(self, p: Any):
        """Registers a composable policy component on the primary sub-strategy."""
        if self.sub_runtimes:
            self.sub_runtimes[0].register_policy(p)
            self.adjustment_policies = self.sub_runtimes[0].adjustment_policies
            self.sizing_policy = self.sub_runtimes[0].sizing_policy
            self.filter_policies = self.sub_runtimes[0].filter_policies


    def _get_trading_dates(self) -> List[date]:
        """
        Extracts sorted list of trading dates from index data within backtest range.
        """
        df = self.signal_engine.df_index if self.signal_engine.df_index is not None else self.signal_engine._load_index_data()
        
        # Filter dates within range
        df_filtered = df.filter(
            (pl.col("quote_date") >= self.config.start_date) & 
            (pl.col("quote_date") <= self.config.end_date)
        )
        
        trading_dates = df_filtered["quote_date"].unique().sort().to_list()
        logger.info(f"Identified {len(trading_dates)} trading dates for the backtest.")
        return trading_dates

    def _get_sub_runtime_for_trade(self, trade: Optional[Trade] = None) -> SubStrategyRuntime:
        if trade is not None:
            sid = getattr(trade, "strategy_id", "main")
            if sid in self.sub_runtime_map:
                return self.sub_runtime_map[sid]
        return self.sub_runtimes[0]

    def _close_trade_and_record_exit(
        self,
        trade: Trade,
        sub: SubStrategyRuntime,
        quote_date: date,
        slippage: float,
        reason: Optional[str] = None,
        per_leg_slippage: Optional[List[float]] = None,
    ) -> None:
        self.portfolio.exit_trade(
            trade,
            quote_date,
            slippage=slippage,
            reason=reason,
            per_leg_slippage=per_leg_slippage,
        )
        sub.record_exit(quote_date, trade.get_m2m_pnl())

    def _check_margin_limits(
        self,
        sub: SubStrategyRuntime,
        proposed_trade: Trade,
        spot_price: float,
        exclude_trade: Optional[Trade] = None,
    ) -> Tuple[bool, str]:
        """Validates both the sub-strategy margin budget and the global portfolio margin cap using netted portfolio margin."""
        current_equity = self.portfolio.get_total_equity()
        base_total_margin = self.portfolio.get_total_margin(
            self.config.margin_mode, spot_price=spot_price, exclude_trade=exclude_trade
        )
        projected_total_margin = self.portfolio.get_total_margin(
            self.config.margin_mode, spot_price=spot_price, extra_trade=proposed_trade, exclude_trade=exclude_trade
        )
        incremental_margin = max(0.0, projected_total_margin - base_total_margin)
        global_limit = current_equity * self.config.max_margin_usage_pct

        if len(self.sub_runtimes) == 1:
            sub_other_margin = base_total_margin
        else:
            sub_other_margin = self.portfolio.get_sub_strategy_margin(
                self.config.margin_mode, sub.id, spot_price=spot_price, exclude_trade=exclude_trade
            )
        sub_cap_pct = (
            sub.cfg.max_margin_usage_pct
            if sub.cfg.max_margin_usage_pct is not None
            else self.config.max_margin_usage_pct
        )
        sub_limit = current_equity * sub.cfg.allocation_pct * sub_cap_pct

        if sub_other_margin + incremental_margin > sub_limit + 1e-6:
            return (
                False,
                f"Sub-Strategy '{sub.name}' Margin Limit: Current ${sub_other_margin:,.2f} + Incremental ${incremental_margin:,.2f} > Sub-Limit ${sub_limit:,.2f}",
            )
        if projected_total_margin > global_limit + 1e-6:
            return (
                False,
                f"Portfolio Margin Limit: Projected ${projected_total_margin:,.2f} > Global Limit ${global_limit:,.2f}",
            )
        return True, ""

    @staticmethod
    def _is_calendar_rebalance_day(
        prev_date: Optional[date],
        quote_date: date,
        frequency: str,
    ) -> bool:
        """Returns True on the first trading day of a new calendar period."""
        if prev_date is None:
            return False
        freq = str(frequency or "MONTHLY").upper()
        if freq == "WEEKLY":
            return quote_date.isocalendar()[:2] != prev_date.isocalendar()[:2]
        if freq == "MONTHLY":
            return (quote_date.year, quote_date.month) != (prev_date.year, prev_date.month)
        if freq == "QUARTERLY":
            return (quote_date.year, (quote_date.month - 1) // 3) != (prev_date.year, (prev_date.month - 1) // 3)
        if freq == "YEARLY":
            return quote_date.year != prev_date.year
        return False

    def _compute_sub_exposure_and_target(
        self,
        sub: SubStrategyRuntime,
        sub_trades: List[Trade],
        total_equity: float,
        spot_price: float,
    ) -> Tuple[bool, float, float]:
        """
        Returns (is_underlying, current_exposure, target_exposure) for a sub-strategy.
        - UNDERLYING: M2M notional vs. target allocation value.
        - OPTIONS: Margin requirement vs. target risk/margin budget.
        """
        is_underlying = any(l.option_type == "UNDERLYING" for l in sub.cfg.legs)
        allocated_equity = total_equity * sub.cfg.allocation_pct
        sub_cap_pct = (
            sub.cfg.max_margin_usage_pct
            if sub.cfg.max_margin_usage_pct is not None
            else self.config.max_margin_usage_pct
        )
        sub_margin_cap = allocated_equity * sub_cap_pct

        if is_underlying:
            current_val = self.portfolio.get_sub_strategy_underlying_value(sub.id)
            if sub.cfg.sizing_mode == "RISK_PCT":
                sl = sub.cfg.exit_rules.stop_loss_pct
                if sl is not None and sl > 0:
                    target_val = min(allocated_equity, allocated_equity * sub.cfg.risk_pct / sl)
                else:
                    target_val = allocated_equity * min(1.0, sub.cfg.risk_pct)
            else:
                target_val = allocated_equity
            target_val = min(target_val, sub_margin_cap) if sub_margin_cap > 0 else target_val
            return True, current_val, target_val

        current_margin = self.portfolio.get_sub_strategy_margin(
            self.config.margin_mode, sub.id, spot_price=spot_price
        )
        if sub.cfg.sizing_mode == "RISK_PCT":
            target_margin = min(sub_margin_cap, allocated_equity * sub.cfg.risk_pct * max(1, len(sub_trades)))
        else:
            target_margin = sub_margin_cap
        return False, current_margin, target_margin

    def _run_rebalancing(self, prev_date: Optional[date], quote_date: date, spot_price: float) -> None:
        """
        Executes optional 2-phase portfolio & position-sizing rebalancing:
        Phase 1: Trim/reduce overweight positions (frees cash & margin).
        Phase 2: Top-up/increase underweight positions (respecting global & sub-strategy margin caps).
        """
        reb_cfg = self.config.rebalance
        if reb_cfg is None or not reb_cfg.enabled:
            return

        total_equity = self.portfolio.get_total_equity()
        if total_equity <= 0:
            return

        is_cal_day = self._is_calendar_rebalance_day(prev_date, quote_date, reb_cfg.frequency)
        trigger_mode = str(reb_cfg.trigger_mode).upper()
        drift_thresh = reb_cfg.drift_threshold_pct

        # Fast-path: CALENDAR mode on non-calendar days does nothing
        if trigger_mode == "CALENDAR" and not is_cal_day:
            return

        trim_actions: List[Dict[str, Any]] = []
        top_up_actions: List[Dict[str, Any]] = []

        for sub in self.sub_runtimes:
            sub_trades = [t for t in self.portfolio.active_trades if getattr(t, "strategy_id", "main") == sub.id]
            if not sub_trades:
                continue
            if not sub.is_active(quote_date, getattr(self, "indicator_lookup", {}), spot_price):
                continue

            is_underlying = any(l.option_type == "UNDERLYING" for l in sub.cfg.legs)
            if not is_underlying:
                scale_opts = (
                    sub.cfg.scale_open_options
                    if sub.cfg.scale_open_options is not None
                    else reb_cfg.scale_open_options
                )
                if not scale_opts:
                    continue

            _, current_exp, target_exp = self._compute_sub_exposure_and_target(
                sub, sub_trades, total_equity, spot_price
            )
            if target_exp <= 0:
                continue

            rel_drift = (current_exp - target_exp) / target_exp
            abs_rel_drift = abs(rel_drift)
            drift_hit = (drift_thresh is not None and drift_thresh > 0.0 and abs_rel_drift >= drift_thresh)

            # Gate by trigger mode
            if trigger_mode == "CALENDAR":
                if not is_cal_day:
                    continue
                if drift_thresh is not None and drift_thresh > 0.0 and not drift_hit:
                    continue
                trigger_label = "CALENDAR+DRIFT" if drift_hit else "CALENDAR"
            elif trigger_mode == "DRIFT":
                if not drift_hit:
                    continue
                trigger_label = "DRIFT"
            else:  # CALENDAR_OR_DRIFT
                if not is_cal_day and not drift_hit:
                    continue
                if is_cal_day and drift_hit:
                    trigger_label = "CALENDAR+DRIFT"
                elif is_cal_day:
                    trigger_label = "CALENDAR"
                else:
                    trigger_label = "DRIFT"

            allocated_equity = total_equity * sub.cfg.allocation_pct

            if is_underlying:
                ref_px = spot_price
                if ref_px <= 0:
                    for t in sub_trades:
                        for l in t.legs:
                            if l.option_type == "UNDERLYING" and l.current_price > 0:
                                ref_px = l.current_price
                                break
                if ref_px <= 0:
                    continue

                target_shares = max(1, int(target_exp / ref_px))
                current_shares = sum(
                    l.contracts for t in sub_trades for l in t.legs if l.option_type == "UNDERLYING"
                )
                delta_shares = target_shares - current_shares
                if delta_shares == 0:
                    continue

                target_trade = max(sub_trades, key=lambda t: t.get_unit_structure()[0])
                cur_units, _ = target_trade.get_unit_structure()
                if delta_shares < 0:
                    adj_units = max(delta_shares, -(cur_units - 1))
                    if adj_units < 0:
                        trim_actions.append({
                            "sub": sub,
                            "trade": target_trade,
                            "delta_units": adj_units,
                            "is_underlying": True,
                            "trigger": trigger_label,
                            "rel_drift": rel_drift,
                        })
                else:
                    top_up_actions.append({
                        "sub": sub,
                        "trade": target_trade,
                        "delta_units": delta_shares,
                        "is_underlying": True,
                        "trigger": trigger_label,
                        "rel_drift": rel_drift,
                    })
            else:
                sub_cap_pct = (
                    sub.cfg.max_margin_usage_pct
                    if sub.cfg.max_margin_usage_pct is not None
                    else self.config.max_margin_usage_pct
                )
                sub_margin_cap = allocated_equity * sub_cap_pct

                for trade in sub_trades:
                    cur_units, _ = trade.get_unit_structure()
                    if cur_units <= 0:
                        continue
                    trade_margin = trade.get_margin_requirement(self.config.margin_mode, spot_price)
                    margin_per_unit = trade_margin / cur_units if cur_units > 0 else 0.0
                    if margin_per_unit <= 0:
                        continue

                    if sub.cfg.sizing_mode == "RISK_PCT":
                        per_trade_budget = min(
                            sub_margin_cap / max(1, len(sub_trades)),
                            allocated_equity * sub.cfg.risk_pct,
                        )
                    else:
                        per_trade_budget = sub_margin_cap / max(1, len(sub_trades))

                    target_units = max(1, int(per_trade_budget / margin_per_unit))
                    delta_units = target_units - cur_units
                    if delta_units == 0:
                        continue

                    if delta_units < 0:
                        adj_units = max(delta_units, -(cur_units - 1))
                        if adj_units < 0:
                            trim_actions.append({
                                "sub": sub,
                                "trade": trade,
                                "delta_units": adj_units,
                                "is_underlying": False,
                                "trigger": trigger_label,
                                "rel_drift": rel_drift,
                            })
                    else:
                        min_dte = reb_cfg.min_dte_for_scale_up
                        if min_dte > 0 and trade.get_dte(quote_date) < min_dte:
                            continue
                        top_up_actions.append({
                            "sub": sub,
                            "trade": trade,
                            "delta_units": delta_units,
                            "is_underlying": False,
                            "trigger": trigger_label,
                            "rel_drift": rel_drift,
                        })

        # Phase 1: Execute all reductions (TRIM) first to release cash & margin
        for act in trim_actions:
            sub = act["sub"]
            trade = act["trade"]
            delta_units = act["delta_units"]
            if trade not in self.portfolio.active_trades:
                continue
            cur_units, _ = trade.get_unit_structure()
            delta_units = max(delta_units, -(cur_units - 1))
            if delta_units >= 0:
                continue

            res = self.portfolio.adjust_trade_units(trade, delta_units, self.config.slippage)
            eq_after = self.portfolio.get_total_equity()
            sub_trades_now = [t for t in self.portfolio.active_trades if getattr(t, "strategy_id", "main") == sub.id]
            _, cur_after, tgt_after = self._compute_sub_exposure_and_target(sub, sub_trades_now, eq_after, spot_price)
            drift_after = (cur_after - tgt_after) / tgt_after if tgt_after > 0 else 0.0

            self.rebalance_events.append({
                "date": quote_date,
                "trigger": act["trigger"],
                "strategy_id": sub.id,
                "strategy_name": sub.name,
                "trade_id": trade.id,
                "asset_type": "UNDERLYING" if act["is_underlying"] else "OPTIONS",
                "action": "TRIM",
                "units_before": int(res["units_before"]),
                "units_after": int(res["units_after"]),
                "delta_units": int(delta_units),
                "realized_pnl": round(res["realized_pnl"], 2),
                "cash_flow": round(res["cash_flow"], 2),
                "slippage_cost": round(res["slippage_cost"], 2),
                "turnover": round(res["turnover"], 2),
                "drift_before_pct": round(act["rel_drift"] * 100.0, 2),
                "drift_after_pct": round(drift_after * 100.0, 2),
            })

        # Phase 2: Execute all increases (TOP_UP) respecting global & sub-strategy margin limits
        for act in top_up_actions:
            sub = act["sub"]
            trade = act["trade"]
            desired_add = act["delta_units"]
            if trade not in self.portfolio.active_trades or desired_add <= 0:
                continue

            cur_units, _ = trade.get_unit_structure()
            if cur_units <= 0:
                continue

            eq_now = self.portfolio.get_total_equity()
            if eq_now <= 0:
                continue

            trade_margin = trade.get_margin_requirement(self.config.margin_mode, spot_price)
            margin_per_unit = trade_margin / cur_units if cur_units > 0 else 0.0

            total_margin = self.portfolio.get_total_margin(self.config.margin_mode, spot_price=spot_price)
            global_limit = eq_now * self.config.max_margin_usage_pct
            global_headroom = max(0.0, global_limit - total_margin)

            sub_cap_pct = (
                sub.cfg.max_margin_usage_pct
                if sub.cfg.max_margin_usage_pct is not None
                else self.config.max_margin_usage_pct
            )
            sub_limit = eq_now * sub.cfg.allocation_pct * sub_cap_pct
            sub_margin = (
                total_margin
                if len(self.sub_runtimes) == 1
                else self.portfolio.get_sub_strategy_margin(self.config.margin_mode, sub.id, spot_price=spot_price)
            )
            sub_headroom = max(0.0, sub_limit - sub_margin)

            headroom = min(global_headroom, sub_headroom)
            if margin_per_unit > 0:
                max_add = int(headroom / margin_per_unit)
                actual_add = min(desired_add, max_add)
            else:
                actual_add = desired_add

            if actual_add <= 0:
                continue

            res = self.portfolio.adjust_trade_units(trade, actual_add, self.config.slippage)
            eq_after = self.portfolio.get_total_equity()
            sub_trades_now = [t for t in self.portfolio.active_trades if getattr(t, "strategy_id", "main") == sub.id]
            _, cur_after, tgt_after = self._compute_sub_exposure_and_target(sub, sub_trades_now, eq_after, spot_price)
            drift_after = (cur_after - tgt_after) / tgt_after if tgt_after > 0 else 0.0

            self.rebalance_events.append({
                "date": quote_date,
                "trigger": act["trigger"],
                "strategy_id": sub.id,
                "strategy_name": sub.name,
                "trade_id": trade.id,
                "asset_type": "UNDERLYING" if act["is_underlying"] else "OPTIONS",
                "action": "TOP_UP",
                "units_before": int(res["units_before"]),
                "units_after": int(res["units_after"]),
                "delta_units": int(actual_add),
                "realized_pnl": round(res["realized_pnl"], 2),
                "cash_flow": round(res["cash_flow"], 2),
                "slippage_cost": round(res["slippage_cost"], 2),
                "turnover": round(res["turnover"], 2),
                "drift_before_pct": round(act["rel_drift"] * 100.0, 2),
                "drift_after_pct": round(drift_after * 100.0, 2),
            })

    def get_rebalance_summary(self) -> Optional[Dict[str, Any]]:
        """Returns aggregate rebalancing metrics if rebalancing was enabled or events occurred."""
        reb_cfg = getattr(self.config, "rebalance", None)
        if not self.rebalance_events and (reb_cfg is None or not reb_cfg.enabled):
            return None
        events = self.rebalance_events
        return {
            "total_events": len(events),
            "rebalance_days": len({e["date"] for e in events}),
            "trim_count": sum(1 for e in events if e["action"] == "TRIM"),
            "top_up_count": sum(1 for e in events if e["action"] == "TOP_UP"),
            "total_turnover": round(sum(e["turnover"] for e in events), 2),
            "total_slippage_cost": round(sum(e["slippage_cost"] for e in events), 2),
            "total_realized_pnl": round(sum(e["realized_pnl"] for e in events), 2),
        }

    def run(self) -> Tuple[List[Dict[str, Any]], List[Any]]:
        """
        Executes the EOD chronological backtest.
        Returns a tuple of (daily_records, closed_trades).
        """
        trading_dates = self._get_trading_dates()
        if not trading_dates:
            logger.warning("No trading dates found in the specified range!")
            return [], []

        # Generate entry signals for each sub-strategy
        for sub in self.sub_runtimes:
            sub.signal_dates = sub.signal_engine.generate_entry_signals()

        # Build indicator lookup for exits & activation rules
        indicator_lookup = {}
        df_index = self.signal_engine.df_index
        if df_index is not None:
            for row in df_index.to_dicts():
                indicator_lookup[row["quote_date"]] = row
        self.indicator_lookup = indicator_lookup

        # Chronological Event Loop
        prev_date = None
        days_with_options_data = 0
        missing_option_years = set()
        for quote_date in trading_dates:
            logger.debug(f"Processing day: {quote_date}")
            
            # Calculate and credit cash interest overnight
            if self.config.earn_interest and prev_date is not None:
                rfr = self.indicator_lookup.get(prev_date, {}).get("rfr", 0.0)
                days_elapsed = (quote_date - prev_date).days
                interest_earned = self.portfolio.cash * rfr * (days_elapsed / 365.0)
                self.portfolio.cash += interest_earned
                logger.debug(f"Credited ${interest_earned:,.2f} interest for {days_elapsed} days at rate {rfr*100:.2f}% (Cash: ${self.portfolio.cash:,.2f})")
            
            # Retrieve option chain for this day
            try:
                df_day = self.data_manager.get_day_chain(quote_date)
                days_with_options_data += 1
            except FileNotFoundError as e:
                if quote_date.year not in missing_option_years:
                    logger.error(str(e))
                    missing_option_years.add(quote_date.year)
                # Skip if we can't find data for this year, but keep recording metrics (static)
                self._record_day_metrics(quote_date)
                prev_date = quote_date
                continue

            if df_day.height == 0:
                logger.warning(f"No option contracts found in database on {quote_date}. Skipping.")
                self._record_day_metrics(quote_date)
                prev_date = quote_date
                continue

            spot_price_day = df_day["underlying_last"][0] if df_day.height > 0 else 0.0

            # ----------------------------------------------------
            # Step 1: Update & Evaluate Exits/Rolls on Active Trades
            # ----------------------------------------------------
            # Pre-filter batch lookup for all active legs on this day to eliminate repeated O(N) table scans
            chain_lookup = None
            if self.portfolio.active_trades and df_day.height > 0:
                active_legs = [
                    leg for t in self.portfolio.active_trades for leg in t.legs
                    if leg.option_type != "UNDERLYING" and leg.strike is not None and leg.expire_date is not None
                ]
                active_strikes = list({leg.strike for leg in active_legs})
                active_expirations = list({leg.expire_date for leg in active_legs})
                if active_strikes and active_expirations:
                    matched_df = df_day.filter(
                        pl.col("strike").is_in(active_strikes) & 
                        pl.col("expire_date").is_in(active_expirations)
                    )
                    if matched_df.height > 0:
                        chain_lookup = {}
                        for row in matched_df.to_dicts():
                            opt_char = str(row["option_type"])[:1].upper()
                            chain_lookup[(row["strike"], row["expire_date"], opt_char)] = row

            # Iterate on a copy of the list since we mutate the original list during exit_trade/roll_trade
            for trade in list(self.portfolio.active_trades):
                sub = self._get_sub_runtime_for_trade(trade)
                # Check for physical expiration (option contracts expire at EOD)
                if trade.has_option_legs and trade.get_dte(quote_date) <= 0:
                    spot_price = df_day["underlying_last"][0] if df_day.height > 0 else trade.underlying_last
                    trade.underlying_last = spot_price
                    per_leg_slip: List[float] = []
                    for leg in trade.legs:
                        if leg.option_type in ("C", "P") and leg.expire_date is not None and leg.get_dte(quote_date) <= 0:
                            # Expiring leg: settle at intrinsic value with 0 slippage
                            if leg.option_type == "C":
                                leg.current_price = max(0.0, spot_price - leg.strike)
                            else:
                                leg.current_price = max(0.0, leg.strike - spot_price)
                            per_leg_slip.append(0.0)
                        else:
                            # Non-expiring leg (e.g. Calendar/Diagonal back-month): update to live M2M price
                            leg.update_price(quote_date, df_day, chain_lookup=chain_lookup)
                            per_leg_slip.append(self.config.slippage)
                    logger.info(f"Settle expired trade {trade.id} on {quote_date} at expiration (underlying: {spot_price})")
                    self._close_trade_and_record_exit(
                        trade,
                        sub,
                        quote_date,
                        slippage=0.0,
                        reason="Expiration",
                        per_leg_slippage=per_leg_slip,
                    )
                    continue

                trade.update_state(quote_date, df_day, chain_lookup=chain_lookup)

                # Check regime deactivation force-exit if configured on the sub-strategy
                if sub.cfg.force_exit_on_deactivate and not sub.is_active(quote_date, self.indicator_lookup, spot_price_day):
                    logger.info(f"Closing trade {trade.id} ({sub.name}) on {quote_date} due to: Regime Deactivated")
                    self._close_trade_and_record_exit(trade, sub, quote_date, slippage=self.config.slippage, reason="Regime Deactivated")
                    continue

                # Check composable adjustment policies first (if provided)
                if sub.adjustment_policies:
                    market_ctx = self.indicator_lookup.get(quote_date, {}) if hasattr(self, "indicator_lookup") else {}
                    handled_by_policy = False
                    spot_price = df_day["underlying_last"][0] if df_day.height > 0 else trade.underlying_last
                    for adj_policy in sub.adjustment_policies:
                        actions = adj_policy.evaluate(trade, quote_date, df_day, market_ctx)
                        for action in actions:
                            from backtester.policies.base import (
                                CloseTradeAction,
                                RollTradeAction,
                                CloseLegAction,
                                OpenLegAction,
                                RollLegAction,
                            )
                            if isinstance(action, CloseTradeAction):
                                self._close_trade_and_record_exit(trade, sub, quote_date, slippage=self.config.slippage, reason=action.reason)
                                handled_by_policy = True
                                break
                            elif isinstance(action, RollTradeAction):
                                from backtester.config import RollRule
                                policy_roll_rule = RollRule(
                                    trigger_event="CUSTOM",
                                    trigger_rule="policy",
                                    roll_action=action.action_type,
                                    target_dte=action.target_dte,
                                    target_delta=action.target_delta,
                                    max_roll_delta=action.max_roll_delta if action.action_type == "ROLL_CREDIT" else None,
                                    max_target_dte=action.max_target_dte if action.action_type == "ROLL_CREDIT" else None,
                                    keep_expiration=action.keep_expiration,
                                    min_roll_premium=action.min_roll_premium
                                )
                                rolled_legs = self._construct_rolled_legs(trade, policy_roll_rule, quote_date, df_day, spot_price, sub=sub)
                                if rolled_legs is not None and policy_roll_rule.min_roll_premium is not None:
                                    if self._calculate_net_roll_credit(trade, rolled_legs) < policy_roll_rule.min_roll_premium:
                                        rolled_legs = None

                                if rolled_legs is not None:
                                    reason = f"Policy Rolled ({action.reason})"
                                    if self._try_execute_roll(trade, rolled_legs, quote_date, spot_price, reason, sub=sub):
                                        handled_by_policy = True
                                        break
                            elif isinstance(action, CloseLegAction):
                                if 0 <= action.leg_index < len(trade.legs):
                                    if len(trade.legs) == 1:
                                        self._close_trade_and_record_exit(trade, sub, quote_date, slippage=self.config.slippage, reason=action.reason)
                                        handled_by_policy = True
                                        break
                                    leg_to_close = trade.legs.pop(action.leg_index)
                                    if leg_to_close.action == "BUY":
                                        leg_to_close.exit_price = max(0.0, leg_to_close.current_price - self.config.slippage)
                                    else:
                                        leg_to_close.exit_price = max(0.0, leg_to_close.current_price + self.config.slippage)
                                    leg_to_close.current_price = leg_to_close.exit_price
                                    self.portfolio.cash += leg_to_close.get_exit_value()
                                    trade.closed_legs_pnl += leg_to_close.get_pnl()
                            elif isinstance(action, OpenLegAction):
                                leg_cfg = LegConfig(
                                    action=action.action,
                                    option_type=action.option_type,
                                    target_delta=action.target_delta if action.strike_offset is None else None,
                                    strike_offset=action.strike_offset,
                                    target_dte=action.target_dte,
                                    contracts=action.contracts,
                                )
                                new_legs, _ = self._select_legs_for_entry(
                                    quote_date, df_day, spot_price, [leg_cfg], force_contracts=action.contracts, sub=sub
                                )
                                if new_legs:
                                    nl = new_legs[0]
                                    if nl.action == "BUY":
                                        nl.entry_price += self.config.slippage
                                    else:
                                        nl.entry_price = max(0.0, nl.entry_price - self.config.slippage)
                                    nl.current_price = nl.entry_price
                                    candidate_legs = list(trade.legs) + [nl]
                                    temp_trade = Trade(
                                        trade.id,
                                        quote_date,
                                        candidate_legs,
                                        underlying_last=spot_price,
                                        strategy_id=sub.id,
                                        strategy_name=sub.name,
                                    )
                                    within_margin, _ = self._check_margin_limits(sub, temp_trade, spot_price, exclude_trade=trade)
                                    if within_margin:
                                        self.portfolio.cash += (-nl.get_entry_value())
                                        trade.initial_net_premium += (-nl.get_entry_value())
                                        trade.legs.append(nl)
                            elif isinstance(action, RollLegAction):
                                if 0 <= action.closing_leg_index < len(trade.legs):
                                    old_leg = trade.legs[action.closing_leg_index]
                                    leg_cfg = LegConfig(
                                        action=old_leg.action,
                                        option_type=old_leg.option_type,
                                        target_delta=action.target_delta or abs(old_leg.delta) or 0.20,
                                        target_dte=action.target_dte,
                                        contracts=old_leg.contracts,
                                    )
                                    new_legs, _ = self._select_legs_for_entry(
                                        quote_date, df_day, spot_price, [leg_cfg], force_contracts=old_leg.contracts, sub=sub
                                    )
                                    if new_legs:
                                        nl = new_legs[0]
                                        exit_px = max(0.0, old_leg.current_price - self.config.slippage) if old_leg.action == "BUY" else max(0.0, old_leg.current_price + self.config.slippage)
                                        entry_px = (nl.entry_price + self.config.slippage) if nl.action == "BUY" else max(0.0, nl.entry_price - self.config.slippage)
                                        net_credit = (entry_px - exit_px) if old_leg.action == "SELL" else (exit_px - entry_px)
                                        if action.min_credit is None or net_credit >= action.min_credit:
                                            nl.entry_price = entry_px
                                            nl.current_price = entry_px
                                            candidate_legs = list(trade.legs)
                                            candidate_legs[action.closing_leg_index] = nl
                                            temp_trade = Trade(
                                                trade.id,
                                                quote_date,
                                                candidate_legs,
                                                underlying_last=spot_price,
                                                strategy_id=sub.id,
                                                strategy_name=sub.name,
                                            )
                                            within_margin, _ = self._check_margin_limits(
                                                sub, temp_trade, spot_price, exclude_trade=trade
                                            )
                                            if within_margin:
                                                old_leg.exit_price = exit_px
                                                old_leg.current_price = exit_px
                                                self.portfolio.cash += old_leg.get_exit_value()
                                                trade.closed_legs_pnl += old_leg.get_pnl()
                                                self.portfolio.cash += (-nl.get_entry_value())
                                                trade.initial_net_premium += (-nl.get_entry_value())
                                                trade.legs[action.closing_leg_index] = nl
                        if handled_by_policy:
                            break
                    if handled_by_policy:
                        continue
                
                # Check roll rules first
                triggered_roll_rule = self._check_roll_rules(trade, quote_date, df_day, sub=sub)
                
                if triggered_roll_rule is not None:
                    # Execute roll!
                    spot_price = df_day["underlying_last"][0] if df_day.height > 0 else 0.0
                    rolled_legs = self._construct_rolled_legs(trade, triggered_roll_rule, quote_date, df_day, spot_price, sub=sub)
                    
                    if rolled_legs is not None and triggered_roll_rule.min_roll_premium is not None:
                        net_roll_credit = self._calculate_net_roll_credit(trade, rolled_legs)
                        if net_roll_credit < triggered_roll_rule.min_roll_premium:
                            logger.info(
                                f"Skipping roll of trade {trade.id} on {quote_date} due to minimum roll premium constraint: "
                                f"Roll Credit {net_roll_credit:.2f} < Min {triggered_roll_rule.min_roll_premium:.2f}"
                            )
                            rolled_legs = None

                    if rolled_legs is not None:
                        reason = f"Rolled ({triggered_roll_rule.trigger_event} -> {triggered_roll_rule.roll_action})"
                        if self._try_execute_roll(trade, rolled_legs, quote_date, spot_price, reason, sub=sub):
                            continue
                    else:
                        logger.warning(f"Roll rule {triggered_roll_rule.trigger_event} triggered for trade {trade.id} on {quote_date}, but could not find suitable options chain legs to roll.")

                # If no roll occurred, check standard exit conditions
                triggered = trade.check_exit_conditions(
                    quote_date=quote_date,
                    profit_target_pct=sub.cfg.exit_rules.profit_target_pct,
                    stop_loss_pct=sub.cfg.exit_rules.stop_loss_pct,
                    dte_limit=sub.cfg.exit_rules.dte_limit
                )
                
                if not triggered and sub.parsed_exit_rules:
                    # Build local namespace for evaluation
                    namespace = {}
                    # 1. Fetch indicators for today
                    day_indicators = indicator_lookup.get(quote_date, {})
                    for k, v in day_indicators.items():
                        if k != "quote_date":
                            namespace[k] = v
                    # 2. Add price/close aliases
                    if "underlying_last" in namespace:
                        namespace["price"] = namespace["underlying_last"]
                        namespace["close"] = namespace["underlying_last"]
                    else:
                        namespace["underlying_last"] = trade.underlying_last
                        namespace["price"] = trade.underlying_last
                        namespace["close"] = trade.underlying_last

                    # 3. Add trade variables
                    pnl = trade.get_m2m_pnl()
                    initial_premium = trade.initial_net_premium
                    namespace["pnl"] = pnl
                    namespace["dte"] = trade.get_dte(quote_date)
                    namespace["initial_premium"] = initial_premium
                    
                    short_delta = max(
                        (abs(leg.delta) for leg in trade.legs if leg.action == "SELL" and leg.option_type != "UNDERLYING"),
                        default=0.0,
                    )
                    namespace["short_delta"] = short_delta
                    namespace["delta"] = short_delta
                    
                    prem_mag = abs(initial_premium)
                    loss_ratio = (-pnl / prem_mag) if prem_mag > 0 else 0.0
                    namespace["loss_ratio"] = loss_ratio
                    namespace["loss_pct"] = loss_ratio * 100.0

                    # 4. Evaluate each parsed custom exit rule
                    for original_rule, py_expr_str in sub.parsed_exit_rules:
                        try:
                            val = eval(py_expr_str, {"__builtins__": {}, "abs": abs, "min": min, "max": max}, namespace)
                            if isinstance(val, tuple):
                                logger.error(f"Custom exit rule '{original_rule}' evaluated to a tuple: {val}. Skipping exit trigger.")
                                continue
                            if val:
                                triggered = True
                                trade.exit_reason = f"Custom Rule: {original_rule}"
                                break
                        except Exception as e:
                            logger.error(f"Error evaluating custom exit rule '{original_rule}' for trade {trade.id} on {quote_date}: {e}")

                if triggered:
                    logger.info(f"Closing trade {trade.id} on {quote_date} due to: {trade.exit_reason}")
                    self._close_trade_and_record_exit(trade, sub, quote_date, slippage=self.config.slippage)

            # ----------------------------------------------------
            # Step 1.5: Optional Portfolio & Position-Sizing Rebalancing
            # ----------------------------------------------------
            reb_cfg = getattr(self.config, "rebalance", None)
            if reb_cfg is not None and reb_cfg.enabled and self.portfolio.active_trades:
                self._run_rebalancing(prev_date, quote_date, spot_price_day)

            # ----------------------------------------------------
            # Step 2: Evaluate New Entries across Sub-Strategies
            # ----------------------------------------------------
            for sub in self.sub_runtimes:
                if not sub.cfg.legs:
                    continue
                if not sub.is_active(quote_date, self.indicator_lookup, spot_price_day):
                    continue
                allow_entry = quote_date in sub.signal_dates
                if allow_entry and sub.filter_policies:
                    market_ctx = self.indicator_lookup.get(quote_date, {}) if hasattr(self, "indicator_lookup") else {}
                    for f_pol in sub.filter_policies:
                        if not f_pol.allow_entry(quote_date, market_ctx):
                            allow_entry = False
                            break

                if not allow_entry:
                    sub.waiting_for_signal_reset = False
                    continue

                spot_price = df_day["underlying_last"][0] if df_day.height > 0 else spot_price_day
                throttle_ok, throttle_reason = sub.can_enter_after_throttle(quote_date, spot_price)
                if not throttle_ok:
                    logger.debug(f"Skipping entry on {quote_date} ({sub.name}) due to Entry-Stop: {throttle_reason}")
                    continue

                if allow_entry:
                    spot_price = df_day["underlying_last"][0] if df_day.height > 0 else 0.0
                    selected_legs, allocation_exceeded = self._select_legs_for_entry(
                        quote_date, df_day, spot_price, sub.cfg.legs, sub=sub
                    )
                    if selected_legs is not None:
                        # Minimum Entry Premium check (option strategies only; logic-gated for UNDERLYING)
                        has_opt = any(leg.option_type != "UNDERLYING" for leg in selected_legs)
                        if has_opt and sub.cfg.entry_filters.min_entry_premium is not None:
                            counts = [max(1, int(leg.contracts)) for leg in selected_legs]
                            unit_gcd = counts[0]
                            for c in counts[1:]:
                                unit_gcd = math.gcd(unit_gcd, c)
                            net_prem_after_slippage = 0.0
                            for leg in selected_legs:
                                ratio = max(1, int(leg.contracts)) // max(1, unit_gcd)
                                if leg.action == "BUY":
                                    net_prem_after_slippage -= (leg.entry_price + self.config.slippage) * ratio
                                else:
                                    net_prem_after_slippage += max(0.0, leg.entry_price - self.config.slippage) * ratio
                            
                            if net_prem_after_slippage < sub.cfg.entry_filters.min_entry_premium:
                                logger.info(
                                    f"Skipping trade on {quote_date} ({sub.name}) due to minimum premium constraint: "
                                    f"Premium {net_prem_after_slippage:.2f} < Min {sub.cfg.entry_filters.min_entry_premium:.2f}"
                                )
                                continue

                        # Estimate proposed margin of this trade
                        trade_idx = len(self.portfolio.active_trades) + len(self.portfolio.closed_trades) + 1
                        trade_id = f"T_{quote_date.strftime('%Y%m%d')}_{trade_idx}"
                        temp_trade = Trade(
                            trade_id,
                            quote_date,
                            selected_legs,
                            underlying_last=spot_price,
                            allocation_exceeded=allocation_exceeded,
                            strategy_id=sub.id,
                            strategy_name=sub.name,
                        )
                        # Two-tier Margin Enforcement Check (Sub-Strategy budget + Portfolio global limit)
                        within_margin, margin_msg = self._check_margin_limits(sub, temp_trade, spot_price)
                        if within_margin:
                            logger.info(
                                f"Opening trade {trade_id} ({sub.name}) on {quote_date} with {len(selected_legs)} legs (contracts={selected_legs[0].contracts})."
                            )
                            self.portfolio.enter_trade(
                                trade_id,
                                quote_date,
                                selected_legs,
                                self.config.slippage,
                                underlying_last=spot_price,
                                allocation_exceeded=allocation_exceeded,
                                strategy_id=sub.id,
                                strategy_name=sub.name,
                            )
                            sub.record_entry(quote_date, spot_price)
                        else:
                            logger.warning(f"Skipping trade {trade_id} on {quote_date} due to margin limit ({margin_msg})")
                    else:
                        logger.debug(f"Entry signal on {quote_date} ({sub.name}) but leg selection failed or is incomplete.")
 
            # ----------------------------------------------------
            # Step 3: Record Daily Portfolio Metrics
            # ----------------------------------------------------
            self._record_day_metrics(quote_date)
            prev_date = quote_date

        # Close any active trades remaining at the end of the simulation period if configured
        if getattr(self.config, "close_open_trades_on_end", False) and trading_dates and self.portfolio.active_trades:
            final_date = trading_dates[-1]
            for trade in list(self.portfolio.active_trades):
                logger.info(f"Closing remaining active trade {trade.id} on final date {final_date} (End of Backtest).")
                self.portfolio.exit_trade(trade, final_date, slippage=self.config.slippage, reason="End of Backtest")

        self.missing_option_years = sorted(missing_option_years)
        if missing_option_years and days_with_options_data == 0:
            years_str = ", ".join(str(y) for y in self.missing_option_years)
            raise FileNotFoundError(
                f"Keine Optionsdaten-Parquet-Dateien für {self.config.symbol} im Zeitraum "
                f"{self.config.start_date} bis {self.config.end_date} gefunden "
                f"(fehlende Jahre: {years_str} in '{self.data_manager.options_dir}'). "
                f"Bitte lade zuerst die Optionsdaten herunter oder lege sie hoch."
            )

        logger.info("Backtest engine execution completed successfully.")
        return self.daily_records, self.portfolio.closed_trades
 
    def _calculate_net_roll_credit(self, trade: Trade, rolled_legs: List[Leg]) -> float:
        """Calculates net credit (points per strategy unit) of closing `trade.legs` and opening `rolled_legs` after slippage."""
        def _unit_ratios(legs_list: List[Leg]) -> List[int]:
            if not legs_list:
                return []
            counts = [max(1, int(l.contracts)) for l in legs_list]
            g = counts[0]
            for c in counts[1:]:
                g = math.gcd(g, c)
            return [c // max(1, g) for c in counts]

        old_ratios = _unit_ratios(trade.legs)
        new_ratios = _unit_ratios(rolled_legs)
        exit_val = sum(
            (max(0.0, l.current_price - self.config.slippage) if l.action == "BUY"
             else -max(0.0, l.current_price + self.config.slippage)) * ratio
            for l, ratio in zip(trade.legs, old_ratios)
        )
        entry_val = sum(
            (-(l.entry_price + self.config.slippage) if l.action == "BUY"
             else max(0.0, l.entry_price - self.config.slippage)) * ratio
            for l, ratio in zip(rolled_legs, new_ratios)
        )
        return entry_val + exit_val

    def _try_execute_roll(
        self,
        trade: Trade,
        rolled_legs: List[Leg],
        quote_date: date,
        spot_price: float,
        reason: str,
        sub: Optional[SubStrategyRuntime] = None,
    ) -> bool:
        """Validates margin constraints for a proposed roll and executes `portfolio.roll_trade` if within limits."""
        sub = sub or self._get_sub_runtime_for_trade(trade)
        trade_idx = len(self.portfolio.active_trades) + len(self.portfolio.closed_trades) + 1
        new_trade_id = f"T_{quote_date.strftime('%Y%m%d')}_{trade_idx}"
        temp_trade = Trade(
            new_trade_id,
            quote_date,
            rolled_legs,
            underlying_last=spot_price,
            strategy_id=sub.id,
            strategy_name=sub.name,
        )
        within_margin, margin_msg = self._check_margin_limits(sub, temp_trade, spot_price, exclude_trade=trade)

        if within_margin:
            logger.info(f"Rolling trade {trade.id} ({sub.name}) on {quote_date} to {new_trade_id} ({reason}).")
            self.portfolio.roll_trade(
                trade=trade,
                quote_date=quote_date,
                slippage=self.config.slippage,
                reason=reason,
                new_legs=rolled_legs,
                new_trade_id=new_trade_id,
                underlying_last=spot_price,
                allocation_exceeded=trade.allocation_exceeded,
            )
            return True

        logger.warning(f"Skipping roll of trade {trade.id} on {quote_date} due to margin limit ({margin_msg})")
        return False

    @staticmethod
    def _get_defined_spread_width(selected_legs_data: List[Dict[str, Any]]) -> Optional[float]:
        """Returns the spread width in strike points if `selected_legs_data` forms a vertical spread or iron condor."""
        if len(selected_legs_data) == 2:
            leg0, leg1 = selected_legs_data[0], selected_legs_data[1]
            if (
                leg0["row"]["expire_date"] == leg1["row"]["expire_date"]
                and leg0["cfg"].option_type == leg1["cfg"].option_type
                and leg0["cfg"].action != leg1["cfg"].action
            ):
                return abs(leg0["row"]["strike"] - leg1["row"]["strike"])
        elif len(selected_legs_data) == 4:
            if len({l["row"]["expire_date"] for l in selected_legs_data}) == 1:
                puts = [l for l in selected_legs_data if l["cfg"].option_type == "P"]
                calls = [l for l in selected_legs_data if l["cfg"].option_type == "C"]
                if (
                    len(puts) == 2 and puts[0]["cfg"].action != puts[1]["cfg"].action
                    and len(calls) == 2 and calls[0]["cfg"].action != calls[1]["cfg"].action
                ):
                    put_w = abs(puts[0]["row"]["strike"] - puts[1]["row"]["strike"])
                    call_w = abs(calls[0]["row"]["strike"] - calls[1]["row"]["strike"])
                    return max(put_w, call_w)
        return None

    @staticmethod
    def _get_defined_butterfly_risk_points(selected_legs_data: List[Dict[str, Any]]) -> Optional[float]:
        """
        Returns the defined max risk in option points per 1 strategy unit if `selected_legs_data`
        forms a same-expiration, same-option-type 3-leg Long Butterfly (+k K_low, -2k K_mid, +k K_high).
        """
        if len(selected_legs_data) != 3:
            return None
        opt_types = {l["cfg"].option_type for l in selected_legs_data}
        if len(opt_types) != 1 or next(iter(opt_types)) not in ("C", "P"):
            return None
        exp_dates = {l["row"]["expire_date"] for l in selected_legs_data}
        if len(exp_dates) != 1:
            return None

        opt_type = next(iter(opt_types))
        longs = [l for l in selected_legs_data if l["cfg"].action == "BUY"]
        shorts = [l for l in selected_legs_data if l["cfg"].action == "SELL"]
        if len(longs) != 2 or len(shorts) != 1:
            return None

        longs.sort(key=lambda l: l["row"]["strike"])
        low_l, high_l = longs[0], longs[1]
        mid_s = shorts[0]
        if not (low_l["row"]["strike"] < mid_s["row"]["strike"] < high_l["row"]["strike"]):
            return None

        k_low = low_l["cfg"].contracts
        k_high = high_l["cfg"].contracts
        k_mid = mid_s["cfg"].contracts
        if k_low != k_high or k_mid != 2 * k_low:
            return None

        net_debit = low_l["mid"] + high_l["mid"] - 2.0 * mid_s["mid"]
        upper_wing = high_l["row"]["strike"] - mid_s["row"]["strike"]
        lower_wing = mid_s["row"]["strike"] - low_l["row"]["strike"]
        if opt_type == "P":
            broken_wing_excess = max(0.0, lower_wing - upper_wing)
        else:
            broken_wing_excess = max(0.0, upper_wing - lower_wing)

        risk_pts = max(0.05, net_debit + broken_wing_excess) * k_low
        return risk_pts

    def _estimate_unit_risk_usd(
        self,
        selected_legs_data: List[Dict[str, Any]],
        spot_price: float,
        sub: SubStrategyRuntime,
    ) -> float:
        """
        Estimates the defined risk / netted margin requirement (in USD) for 1 strategy unit
        using `calculate_legs_margin` for options (handling Credit/Debit verticals, Iron Condors,
        Long/Short Butterflies, Calendars/Diagonals, Short Strangles, and Naked legs) and
        stop-loss-adjusted notional risk for UNDERLYING units.
        """
        underlying_risk = 0.0
        option_unit_legs: List[Leg] = []
        sl = sub.cfg.exit_rules.stop_loss_pct
        for d in selected_legs_data:
            ratio = max(1, int(d["cfg"].contracts))
            if d["cfg"].option_type == "UNDERLYING":
                underlying_risk += ((spot_price * sl) if (sl is not None and sl > 0) else spot_price) * ratio
            else:
                option_unit_legs.append(
                    Leg(
                        action=d["cfg"].action,
                        option_type=d["cfg"].option_type,
                        strike=d["row"]["strike"],
                        expire_date=d["row"]["expire_date"],
                        entry_price=d["mid"],
                        contracts=ratio,
                    )
                )

        if not option_unit_legs:
            return underlying_risk

        margin_req = calculate_legs_margin(option_unit_legs, self.config.margin_mode, spot_price)
        # Preserve minimum $5 floor (0.05 pts) for zero-cost / credit butterflies to avoid division-by-zero
        if margin_req <= 0.0:
            bfly_risk_pts = self._get_defined_butterfly_risk_points(
                [d for d in selected_legs_data if d["cfg"].option_type != "UNDERLYING"]
            )
            if bfly_risk_pts is not None:
                margin_req = bfly_risk_pts * 100.0
            else:
                margin_req = 5.0
        return underlying_risk + margin_req

    def _select_legs_for_entry(
        self,
        quote_date: date,
        df_day: pl.DataFrame,
        spot_price: float,
        legs_cfg: List[LegConfig],
        force_contracts: Optional[int] = None,
        force_expiration: Optional[date] = None,
        sub: Optional[SubStrategyRuntime] = None,
    ) -> Tuple[Optional[List[Leg]], bool]:
        """
        Filters and selects the option legs for entry.
        Returns a tuple of (selected_legs, allocation_exceeded).
        """
        sub = sub or self.sub_runtimes[0]
        selected_legs_data = []
        leg_matching_failed = False
        
        is_normalized = df_day.height > 0 and len(str(df_day["option_type"][0])) == 1
        for leg_cfg in legs_cfg:
            if leg_cfg.option_type == "UNDERLYING":
                if spot_price <= 0:
                    leg_matching_failed = True
                    break
                selected_legs_data.append({
                    "cfg": leg_cfg,
                    "row": {"strike": None, "expire_date": None, "delta": 1.0},
                    "mid": float(spot_price),
                })
                continue

            # Filter by option type (fast path when normalized)
            if is_normalized:
                df_leg = df_day.filter(pl.col("option_type") == leg_cfg.option_type)
            else:
                df_leg = df_day.filter(pl.col("option_type").str.to_uppercase().str.slice(0, 1) == leg_cfg.option_type)
            if df_leg.height == 0:
                leg_matching_failed = True
                break
                
            # Find unique expirations
            expirations = df_leg["expire_date"].unique().to_list()
            if not expirations:
                leg_matching_failed = True
                break
                
            # Find closest expiration date to target DTE
            if leg_cfg.strike_offset is not None:
                if not selected_legs_data:
                    leg_matching_failed = True
                    break
                prev_leg_data = selected_legs_data[-1]
                # Preserve Calendar/Diagonal DTE when leg_cfg.target_dte explicitly differs from previous leg
                if force_expiration is not None:
                    closest_expire = force_expiration
                elif (
                    leg_cfg.target_dte is not None
                    and prev_leg_data["cfg"].target_dte is not None
                    and leg_cfg.target_dte != prev_leg_data["cfg"].target_dte
                ):
                    closest_expire = min(expirations, key=lambda d: abs((d - quote_date).days - leg_cfg.target_dte))
                else:
                    closest_expire = prev_leg_data["row"]["expire_date"]
                
                # Filter by selected expiration and remove zero-price / arbitrage-violating quotes
                df_exp = _filter_plausible_contracts(
                    df_leg.filter(pl.col("expire_date") == closest_expire),
                    leg_cfg.option_type,
                    spot_price,
                )
                
                if df_exp.height == 0:
                    leg_matching_failed = True
                    break
                    
                # Calculate target strike relative to previous leg's strike
                target_strike = selected_legs_data[-1]["row"]["strike"] + leg_cfg.strike_offset
                
                # Find contract closest to target strike
                best_row = df_exp.with_columns(
                    (pl.col("strike") - target_strike).abs().alias("strike_diff")
                ).sort("strike_diff").head(1)
            else:
                # Find closest expiration date to target DTE (or use forced expiration)
                if force_expiration is not None:
                    closest_expire = force_expiration
                else:
                    closest_expire = min(expirations, key=lambda d: abs((d - quote_date).days - leg_cfg.target_dte))
                
                # Filter by selected expiration and remove zero-price / arbitrage-violating quotes
                df_exp = _filter_plausible_contracts(
                    df_leg.filter(pl.col("expire_date") == closest_expire),
                    leg_cfg.option_type,
                    spot_price,
                )
                
                # Enforce strike ordering constraints relative to previously selected legs
                if leg_cfg.target_delta is not None:
                    for prev_leg in selected_legs_data:
                        prev_cfg = prev_leg["cfg"]
                        prev_row = prev_leg["row"]
                        if prev_cfg.target_delta is not None and prev_cfg.option_type == leg_cfg.option_type:
                            j_delta = prev_cfg.target_delta
                            i_delta = leg_cfg.target_delta
                            j_strike = prev_row["strike"]
                            
                            if leg_cfg.option_type == "P":
                                if j_delta > i_delta:
                                    # Leg j has higher absolute delta, so it must have higher strike
                                    df_exp = df_exp.filter(pl.col("strike") < j_strike)
                                elif j_delta < i_delta:
                                    df_exp = df_exp.filter(pl.col("strike") > j_strike)
                            else:  # Call
                                if j_delta > i_delta:
                                    # Leg j has higher absolute delta, so it must have lower strike
                                    df_exp = df_exp.filter(pl.col("strike") > j_strike)
                                elif j_delta < i_delta:
                                    df_exp = df_exp.filter(pl.col("strike") < j_strike)
                
                # Require valid deltas when matching by target_delta (do not fall back to arbitrary strikes)
                df_exp_valid = df_exp.filter(pl.col("delta").is_not_null() & pl.col("delta").is_not_nan())
                if df_exp_valid.height == 0:
                    if leg_cfg.target_delta is not None:
                        leg_matching_failed = True
                        break
                    df_exp_valid = df_exp
                    
                if df_exp_valid.height == 0:
                    leg_matching_failed = True
                    break
                    
                # Find contract closest to target_delta
                best_row = df_exp_valid.with_columns(
                    (pl.col("delta").abs() - leg_cfg.target_delta).abs().alias("delta_diff")
                ).sort("delta_diff").head(1)
            
            if best_row.height == 0:
                leg_matching_failed = True
                break
                
            row_dict = best_row.row(0, named=True)
            mid = _resolve_valid_mid(row_dict, leg_cfg.option_type, spot_price)
            if mid is None:
                leg_matching_failed = True
                break
                
            selected_legs_data.append({
                "cfg": leg_cfg,
                "row": row_dict,
                "mid": mid
            })
            
        if leg_matching_failed or len(selected_legs_data) != len(legs_cfg):
            return None, False

        # Resolve contracts count
        allocation_exceeded = False
        sizing_policy = sub.sizing_policy if sub.sizing_policy is not None else (self.sizing_policy if sub == self.sub_runtimes[0] else None)
        if force_contracts is not None:
            contracts = force_contracts
        elif sizing_policy is not None:
            risk_per_contract = self._estimate_unit_risk_usd(selected_legs_data, spot_price, sub)
            setup = {
                "risk_per_contract": risk_per_contract,
                "spot_price": spot_price,
                "allocation_pct": sub.cfg.allocation_pct,
                "allocated_equity": self.portfolio.get_total_equity() * sub.cfg.allocation_pct,
            }
            market_data = self.indicator_lookup.get(quote_date, {}) if hasattr(self, "indicator_lookup") else {}
            contracts = sizing_policy.calculate_contracts(self.portfolio, setup, market_data)
            contracts = max(1, contracts)
        elif sub.cfg.sizing_mode == "RISK_PCT":
            risk_per_contract = self._estimate_unit_risk_usd(selected_legs_data, spot_price, sub)
            if risk_per_contract > 0.0:
                allocated_equity = self.portfolio.get_total_equity() * sub.cfg.allocation_pct
                raw_contracts = allocated_equity * sub.cfg.risk_pct / risk_per_contract
                if any(d["cfg"].option_type == "UNDERLYING" for d in selected_legs_data) and spot_price > 0:
                    max_affordable = int(allocated_equity / spot_price)
                    contracts = min(int(raw_contracts), max_affordable)
                else:
                    contracts = int(raw_contracts)
                if contracts < 1:
                    allocation_exceeded = True
                contracts = max(1, contracts)
            else:
                contracts = 1
        else:
            contracts = sub.cfg.fixed_contracts if getattr(sub.cfg, "fixed_contracts", None) else None  # Use each leg's static contracts count
            
        # Create actual Leg objects (preserve multi-leg ratios via contracts * cfg.contracts)
        selected_legs = []
        for leg_data in selected_legs_data:
            cfg = leg_data["cfg"]
            row = leg_data["row"]
            mid = leg_data["mid"]
            if force_contracts is not None:
                if len(selected_legs_data) == 1 and cfg.contracts == force_contracts:
                    leg_contracts = force_contracts
                else:
                    leg_contracts = contracts * cfg.contracts
            else:
                leg_contracts = (contracts * cfg.contracts) if contracts is not None else cfg.contracts
            
            leg = Leg(
                action=cfg.action,
                option_type=cfg.option_type,
                strike=row["strike"],
                expire_date=row["expire_date"],
                entry_price=mid,
                contracts=leg_contracts
            )
            leg.delta = row.get("delta") or 0.0
            leg.gamma = row.get("gamma") or 0.0
            leg.theta = row.get("theta") or 0.0
            leg.vega = row.get("vega") or 0.0
            leg.implied_volatility = row.get("implied_volatility") or 0.0
            selected_legs.append(leg)

        return selected_legs, allocation_exceeded

    def _check_roll_rules(self, trade: Trade, quote_date: date, df_day: pl.DataFrame, sub: Optional[SubStrategyRuntime] = None) -> Optional[Any]:
        """
        Evaluates roll rules for a trade. Returns the triggered RollRule, or None.
        """
        if not getattr(trade, "has_option_legs", True):
            return None
        sub = sub or self._get_sub_runtime_for_trade(trade)
        roll_rules = getattr(sub.cfg, "roll_rules", [])
        if not roll_rules:
            return None

        spot_price = df_day["underlying_last"][0] if df_day.height > 0 else 0.0
        pnl = trade.get_m2m_pnl()
        premium_mag = abs(trade.initial_net_premium)

        for rule in roll_rules:
            triggered = False
            
            if rule.trigger_event == "DTE":
                dte = trade.get_dte(quote_date)
                if dte <= rule.trigger_value:
                    triggered = True
            elif rule.trigger_event == "PROFIT":
                if premium_mag > 0 and pnl >= rule.trigger_value * premium_mag:
                    triggered = True
            elif rule.trigger_event == "LOSS":
                if premium_mag > 0 and pnl <= -rule.trigger_value * premium_mag:
                    triggered = True
            elif rule.trigger_event == "DELTA":
                # Check absolute delta of any short leg
                for leg in trade.legs:
                    if leg.action == "SELL" and abs(leg.delta) >= rule.trigger_value:
                        triggered = True
                        break
            elif rule.trigger_event == "UNDERLYING_TOUCH":
                # Spot price touches or breaches short strikes
                for leg in trade.legs:
                    if leg.action == "SELL":
                        if leg.option_type == "P" and spot_price <= leg.strike:
                            triggered = True
                            break
                        elif leg.option_type == "C" and spot_price >= leg.strike:
                            triggered = True
                            break
            elif rule.trigger_event == "CUSTOM":
                # Evaluate custom roll rule
                # Build namespace
                namespace = {}
                day_indicators = self.indicator_lookup.get(quote_date, {})
                for k, v in day_indicators.items():
                    if k != "quote_date":
                        namespace[k] = v
                if "underlying_last" in namespace:
                    namespace["price"] = namespace["underlying_last"]
                    namespace["close"] = namespace["underlying_last"]
                else:
                    namespace["underlying_last"] = trade.underlying_last
                    namespace["price"] = trade.underlying_last
                    namespace["close"] = trade.underlying_last

                namespace["pnl"] = pnl
                namespace["dte"] = trade.get_dte(quote_date)
                namespace["initial_premium"] = trade.initial_net_premium
                
                short_delta = max(
                    (abs(leg.delta) for leg in trade.legs if leg.action == "SELL" and leg.option_type != "UNDERLYING"),
                    default=0.0,
                )
                namespace["short_delta"] = short_delta
                namespace["delta"] = short_delta
                
                prem_mag = abs(trade.initial_net_premium)
                loss_ratio = (-pnl / prem_mag) if prem_mag > 0 else 0.0
                namespace["loss_ratio"] = loss_ratio
                namespace["loss_pct"] = loss_ratio * 100.0

                # Find the py_expr_str in parsed_roll_rules
                for orig_rule, py_expr_str, r_obj in sub.parsed_roll_rules:
                    if r_obj == rule:
                        try:
                            val = eval(py_expr_str, {"__builtins__": {}, "abs": abs, "min": min, "max": max}, namespace)
                            if val and not isinstance(val, tuple):
                                triggered = True
                        except Exception as e:
                            logger.error(f"Error evaluating custom roll rule '{orig_rule}': {e}")
                        break

            if triggered:
                # If triggered, check max_roll_delta guardrail across ALL short option legs
                if rule.max_roll_delta is not None:
                    short_deltas = [
                        abs(leg.delta)
                        for leg in trade.legs
                        if leg.action == "SELL" and leg.option_type != "UNDERLYING"
                    ]
                    if short_deltas:
                        max_short_delta = max(short_deltas)
                        if max_short_delta >= rule.max_roll_delta:
                            logger.info(f"Roll rule {rule.trigger_event} triggered for trade {trade.id} on {quote_date}, but skipped due to guardrail (max short leg delta {max_short_delta:.3f} >= max {rule.max_roll_delta:.3f})")
                            continue  # Skip this rule, check other rules
                return rule

        return None

    def _construct_rolled_legs(
        self,
        trade: Trade,
        rule: Any,
        quote_date: date,
        df_day: pl.DataFrame,
        spot_price: float,
        sub: Optional[SubStrategyRuntime] = None,
    ) -> Optional[List[Leg]]:
        """
        Constructs the new legs for the rolled trade based on the roll action.
        """
        sub = sub or self._get_sub_runtime_for_trade(trade)
        sub_legs = sub.cfg.legs or self.config.legs
        # Determine target DTE: default to the original target_dte of the first leg or config if not specified
        target_dte = rule.target_dte if rule.target_dte is not None else (sub_legs[0].target_dte if sub_legs else 30)
        
        if rule.roll_action == "RECENTER":
            # Recenter: use original strategy config but override target_dte and/or target_delta/strike_offset if specified in the rule.
            modified_legs_cfg = []
            
            # Find the anchor leg's original target delta
            anchor_orig_delta = None
            for leg_cfg in sub_legs:
                if leg_cfg.target_delta is not None:
                    anchor_orig_delta = leg_cfg.target_delta
                    break
            
            orig_dtes = [
                int(l.target_dte)
                for l in sub_legs
                if l.option_type != "UNDERLYING" and l.target_dte is not None
            ]
            has_multi_dte = len(set(orig_dtes)) > 1
            dte_shift = (int(rule.target_dte) - min(orig_dtes)) if (rule.target_dte is not None and has_multi_dte) else None

            is_first_delta_leg = True
            for leg_cfg in sub_legs:
                new_kwargs = leg_cfg.model_dump()
                if rule.target_dte is not None and leg_cfg.option_type != "UNDERLYING":
                    if dte_shift is not None and leg_cfg.target_dte is not None:
                        new_kwargs["target_dte"] = max(1, int(leg_cfg.target_dte) + dte_shift)
                    else:
                        new_kwargs["target_dte"] = rule.target_dte
                if rule.target_delta is not None and leg_cfg.target_delta is not None:
                    if is_first_delta_leg:
                        new_kwargs["target_delta"] = rule.target_delta
                        is_first_delta_leg = False
                    else:
                        # For subsequent legs with target_delta, maintain the original delta difference
                        if anchor_orig_delta is not None:
                            diff = abs(anchor_orig_delta) - abs(leg_cfg.target_delta)
                            new_kwargs["target_delta"] = max(0.01, abs(rule.target_delta) - diff)
                        else:
                            new_kwargs["target_delta"] = rule.target_delta
                modified_legs_cfg.append(LegConfig(**new_kwargs))
            
            # Select new legs using our helper, preserving exact unit multiplier for multi-leg ratio structures
            base_ratio = max(1, sub.cfg.legs[0].contracts) if (sub and sub.cfg.legs) else 1
            force_sz = max(1, trade.legs[0].contracts // base_ratio) if trade.legs else 1
            force_exp = trade.legs[0].expire_date if getattr(rule, "keep_expiration", False) and trade.legs else None
            new_legs, _ = self._select_legs_for_entry(
                quote_date, df_day, spot_price, modified_legs_cfg, force_contracts=force_sz, force_expiration=force_exp, sub=sub
            )
            return new_legs

        elif rule.roll_action == "ROLL_OUT":
            # ROLL_OUT: keep the exact same strikes, rolling out to target DTE while preserving
            # relative expiration spacing for multi-expiration structures (Calendars / Diagonals).
            expirations = df_day["expire_date"].unique().to_list()
            if not expirations:
                return None

            opt_exp_dates = [l.expire_date for l in trade.legs if l.option_type != "UNDERLYING" and l.expire_date is not None]
            min_orig_exp = min(opt_exp_dates) if opt_exp_dates else None

            # 2. For each leg in the current trade, find the contract on its rolled expiration with the same strike and option type
            new_legs = []
            is_normalized = df_day.height > 0 and len(str(df_day["option_type"][0])) == 1
            for leg in trade.legs:
                extra_days = (leg.expire_date - min_orig_exp).days if (min_orig_exp is not None and leg.expire_date is not None) else 0
                leg_target_dte = target_dte + extra_days
                leg_expire = min(expirations, key=lambda d: abs((d - quote_date).days - leg_target_dte))
                if is_normalized:
                    df_match = df_day.filter(
                        (pl.col("expire_date") == leg_expire) & 
                        (pl.col("strike") == leg.strike) & 
                        (pl.col("option_type") == leg.option_type)
                    )
                else:
                    df_match = df_day.filter(
                        (pl.col("expire_date") == leg_expire) & 
                        (pl.col("strike") == leg.strike) & 
                        (pl.col("option_type").str.to_uppercase().str.slice(0, 1) == leg.option_type)
                    )
                if df_match.height == 0:
                    logger.warning(f"Could not find matching contract for ROLL_OUT: {leg.option_type} strike {leg.strike} exp {leg_expire}")
                    return None
                    
                row_dict = df_match.row(0, named=True)
                spot_day = float(df_day["underlying_last"][0]) if df_day.height > 0 else 0.0
                mid = _resolve_valid_mid(row_dict, leg.option_type, spot_day)
                if mid is None:
                    return None
                    
                new_leg = Leg(
                    action=leg.action,
                    option_type=leg.option_type,
                    strike=leg.strike,
                    expire_date=leg_expire,
                    entry_price=mid,
                    contracts=leg.contracts
                )
                new_leg.delta = row_dict.get("delta") or 0.0
                new_leg.gamma = row_dict.get("gamma") or 0.0
                new_leg.theta = row_dict.get("theta") or 0.0
                new_leg.vega = row_dict.get("vega") or 0.0
                new_leg.implied_volatility = row_dict.get("implied_volatility") or 0.0
                new_legs.append(new_leg)
            return new_legs

        elif rule.roll_action == "ROLL_CREDIT":
            # ROLL_CREDIT (Roll for a Credit):
            expirations = df_day["expire_date"].unique().to_list()
            if not expirations:
                return None
            
            # Guard: ROLL_CREDIT only supports 1-leg short options or 2-leg same-type vertical spreads.
            # Never silently drop legs on Iron Condors, Short Strangles, Butterflies, or 3+ leg structures!
            sell_legs = [l for l in trade.legs if l.action == "SELL" and l.option_type != "UNDERLYING"]
            buy_legs = [l for l in trade.legs if l.action == "BUY" and l.option_type != "UNDERLYING"]
            if len(sell_legs) != 1 or len(buy_legs) > 1 or len(trade.legs) > 2:
                logger.warning(
                    f"ROLL_CREDIT does not support {len(trade.legs)}-leg structure "
                    f"({len(sell_legs)} SELL, {len(buy_legs)} BUY) for trade {trade.id}; skipping roll to avoid dropping legs."
                )
                return None
            if buy_legs and (
                buy_legs[0].option_type != sell_legs[0].option_type
                or buy_legs[0].expire_date != sell_legs[0].expire_date
            ):
                logger.warning(
                    f"ROLL_CREDIT requires same option_type and expiration for 2-leg spreads (trade {trade.id}); skipping roll."
                )
                return None

            short_leg = sell_legs[0]
            long_leg = buy_legs[0] if buy_legs else None

            # Compute per-unit leg ratios (handles 1x2 ratio spreads properly)
            _, leg_ratios = trade.get_unit_structure()
            ratio_map = {id(l): r for l, r in zip(trade.legs, leg_ratios)} if leg_ratios else {}
            short_ratio = ratio_map.get(id(short_leg), 1)
            long_ratio = ratio_map.get(id(long_leg), 1) if long_leg is not None else 0

            # Exit cost of current position per strategy unit (buy back short, sell long)
            exit_cost_per_contract = 0.0
            for leg in trade.legs:
                r = ratio_map.get(id(leg), 1)
                if leg.action == "BUY":
                    exit_cost_per_contract -= max(0.0, leg.current_price - self.config.slippage) * r
                else:  # SELL
                    exit_cost_per_contract += max(0.0, leg.current_price + self.config.slippage) * r
            
            # Determine candidate expirations to scan
            if rule.max_target_dte is not None:
                candidate_expirations = [
                    d for d in expirations 
                    if target_dte <= (d - quote_date).days <= rule.max_target_dte
                ]
                candidate_expirations.sort(key=lambda d: (d - quote_date).days)
            else:
                closest_expire = min(expirations, key=lambda d: abs((d - quote_date).days - target_dte))
                candidate_expirations = [closest_expire]
                
            # Resolve roll target delta
            roll_target_delta = rule.target_delta
            if roll_target_delta is None:
                for leg_cfg in sub_legs:
                    if leg_cfg.action == "SELL" and leg_cfg.target_delta is not None:
                        roll_target_delta = leg_cfg.target_delta
                        break
            if roll_target_delta is None:
                roll_target_delta = 0.15
                
            # ----------------------------------------------------
            # Phase 1: Search within the target delta corridor (DTE ascending)
            # ----------------------------------------------------
            max_corridor_delta = roll_target_delta + 0.05
            
            for expire in candidate_expirations:
                df_opt = df_day.filter(
                    (pl.col("expire_date") == expire) & 
                    (pl.col("option_type").str.to_uppercase().str.slice(0, 1) == short_leg.option_type)
                )
                if df_opt.height == 0:
                    continue
                    
                df_valid_delta = df_opt.filter(pl.col("delta").is_not_null() & pl.col("delta").is_not_nan())
                if df_valid_delta.height == 0:
                    df_valid_delta = df_opt
                    
                best_row = df_valid_delta.with_columns(
                    (pl.col("delta").abs() - roll_target_delta).abs().alias("delta_diff")
                ).sort("delta_diff").head(1)
                
                if best_row.height > 0:
                    best_row_dict = best_row.row(0, named=True)
                    best_delta = best_row_dict.get("delta") or 0.0
                    if abs(best_delta) <= max_corridor_delta:
                        strike_target = best_row_dict["strike"]
                        available_strikes = df_opt["strike"].unique().sort().to_list()
                        
                        if short_leg.option_type == "P":
                            candidate_strikes = [s for s in available_strikes if s <= strike_target]
                            candidate_strikes.sort(reverse=True)
                        else:  # Call
                            candidate_strikes = [s for s in available_strikes if s >= strike_target]
                            candidate_strikes.sort()
                            
                        best_candidate_legs = None
                        for target_short_strike in candidate_strikes:
                            df_short_match = df_opt.filter(pl.col("strike") == target_short_strike)
                            if df_short_match.height == 0:
                                continue
                            short_row = df_short_match.row(0, named=True)

                            if long_leg is not None:
                                # Check if the long leg was originally defined by target_delta
                                if len(sub_legs) > 1 and sub_legs[1].target_delta is not None:
                                    anchor_orig = abs(sub_legs[0].target_delta)
                                    long_orig = abs(sub_legs[1].target_delta)
                                    delta_diff = anchor_orig - long_orig
                                    
                                    short_delta_val = abs(short_row.get("delta") or 0.0)
                                    target_long_delta = max(0.01, short_delta_val - delta_diff)
                                    
                                    # Find the strike in df_opt with delta closest to target_long_delta
                                    df_valid_long = df_opt.filter(pl.col("delta").is_not_null() & pl.col("delta").is_not_nan())
                                    if short_leg.option_type == "P":
                                        df_valid_long = df_valid_long.filter(pl.col("strike") < target_short_strike)
                                    else:
                                        df_valid_long = df_valid_long.filter(pl.col("strike") > target_short_strike)
                                        
                                    if df_valid_long.height > 0:
                                        best_long_row = df_valid_long.with_columns(
                                            (pl.col("delta").abs() - target_long_delta).abs().alias("delta_diff")
                                        ).sort("delta_diff").head(1)
                                        target_long_strike = best_long_row.row(0, named=True)["strike"]
                                    else:
                                        # Fallback to strike width if no delta data available
                                        width = long_leg.strike - short_leg.strike
                                        target_long_strike = target_short_strike + width
                                else:
                                    # Default to keeping the strike width constant (in points)
                                    width = long_leg.strike - short_leg.strike
                                    target_long_strike = target_short_strike + width
                            else:
                                target_long_strike = None
                                
                            df_long_match = None
                            if target_long_strike is not None:
                                df_long_match = df_opt.filter(pl.col("strike") == target_long_strike)
                                if df_long_match.height == 0:
                                    continue
                            short_mid = _resolve_valid_mid(short_row, short_leg.option_type, spot_price)
                            if short_mid is None:
                                continue
                                
                            long_mid = 0.0
                            long_row = None
                            if df_long_match is not None:
                                long_row = df_long_match.row(0, named=True)
                                long_mid = _resolve_valid_mid(long_row, long_leg.option_type, spot_price)
                                if long_mid is None:
                                    continue
                            
                            new_premium = max(0.0, short_mid - self.config.slippage) * short_ratio
                            if target_long_strike is not None:
                                new_premium -= (long_mid + self.config.slippage) * long_ratio
                                
                            net_roll_credit = new_premium - exit_cost_per_contract
                            min_credit = rule.min_roll_premium if rule.min_roll_premium is not None else 0.0
                            if net_roll_credit >= min_credit:
                                candidate_legs = [
                                    Leg(short_leg.action, short_leg.option_type, target_short_strike, expire, short_mid, short_leg.contracts),
                                ]
                                candidate_legs[0].delta = short_row.get("delta") or 0.0
                                candidate_legs[0].gamma = short_row.get("gamma") or 0.0
                                candidate_legs[0].theta = short_row.get("theta") or 0.0
                                candidate_legs[0].vega = short_row.get("vega") or 0.0
                                candidate_legs[0].implied_volatility = short_row.get("implied_volatility") or 0.0
                                
                                if long_row is not None:
                                    l_leg = Leg(long_leg.action, long_leg.option_type, target_long_strike, expire, long_mid, long_leg.contracts)
                                    l_leg.delta = long_row.get("delta") or 0.0
                                    l_leg.gamma = long_row.get("gamma") or 0.0
                                    l_leg.theta = long_row.get("theta") or 0.0
                                    l_leg.vega = long_row.get("vega") or 0.0
                                    l_leg.implied_volatility = long_row.get("implied_volatility") or 0.0
                                    candidate_legs.append(l_leg)
                                    
                                best_candidate_legs = candidate_legs
                            else:
                                break
                                
                        if best_candidate_legs is not None:
                            return best_candidate_legs
                            
            # ----------------------------------------------------
            # Phase 2: Gradual delta expansion up to max_roll_delta (prefer lowest delta first)
            # ----------------------------------------------------
            limit_delta = rule.max_roll_delta if rule.max_roll_delta is not None else 0.35
            possible_rolls = []
            
            for expire in candidate_expirations:
                df_opt = df_day.filter(
                    (pl.col("expire_date") == expire) & 
                    (pl.col("option_type").str.to_uppercase().str.slice(0, 1) == short_leg.option_type)
                )
                if df_opt.height == 0:
                    continue
                    
                available_strikes = df_opt["strike"].unique().sort().to_list()
                if short_leg.option_type == "P":
                    candidate_strikes = sorted(available_strikes)
                else:
                    candidate_strikes = sorted(available_strikes, reverse=True)
                    
                for target_short_strike in candidate_strikes:
                    df_short_match = df_opt.filter(pl.col("strike") == target_short_strike)
                    if df_short_match.height == 0:
                        continue
                    short_row = df_short_match.row(0, named=True)
                    s_delta = abs(short_row.get("delta") or 0.0)
                    
                    if s_delta > limit_delta:
                        continue
                        
                    if long_leg is not None:
                        width = long_leg.strike - short_leg.strike
                        target_long_strike = target_short_strike + width
                        df_long_match = df_opt.filter(pl.col("strike") == target_long_strike)
                        if df_long_match.height == 0:
                            continue
                        long_row = df_long_match.row(0, named=True)
                    else:
                        target_long_strike = None
                        long_row = None
                        
                    short_mid = _resolve_valid_mid(short_row, short_leg.option_type, spot_price)
                    if short_mid is None:
                        continue
                        
                    long_mid = 0.0
                    if long_row is not None:
                        long_mid = _resolve_valid_mid(long_row, long_leg.option_type, spot_price)
                        if long_mid is None:
                            continue
                            
                    new_premium = max(0.0, short_mid - self.config.slippage) * short_ratio
                    if target_long_strike is not None:
                        new_premium -= (long_mid + self.config.slippage) * long_ratio
                        
                    net_roll_credit = new_premium - exit_cost_per_contract
                    min_credit = rule.min_roll_premium if rule.min_roll_premium is not None else 0.0
                    if net_roll_credit >= min_credit:
                        candidate_legs = [
                            Leg(short_leg.action, short_leg.option_type, target_short_strike, expire, short_mid, short_leg.contracts),
                        ]
                        candidate_legs[0].delta = short_row.get("delta") or 0.0
                        candidate_legs[0].gamma = short_row.get("gamma") or 0.0
                        candidate_legs[0].theta = short_row.get("theta") or 0.0
                        candidate_legs[0].vega = short_row.get("vega") or 0.0
                        candidate_legs[0].implied_volatility = short_row.get("implied_volatility") or 0.0
                        
                        if long_row is not None:
                            l_leg = Leg(long_leg.action, long_leg.option_type, target_long_strike, expire, long_mid, long_leg.contracts)
                            l_leg.delta = long_row.get("delta") or 0.0
                            l_leg.gamma = long_row.get("gamma") or 0.0
                            l_leg.theta = long_row.get("theta") or 0.0
                            l_leg.vega = long_row.get("vega") or 0.0
                            l_leg.implied_volatility = long_row.get("implied_volatility") or 0.0
                            candidate_legs.append(l_leg)
                            
                        possible_rolls.append((expire, candidate_legs, s_delta))
                        break
                        
            if possible_rolls:
                # Sort by absolute short delta ascending (lowest delta first), then DTE ascending (shortest DTE first)
                possible_rolls.sort(key=lambda x: (x[2], (x[0] - quote_date).days))
                return possible_rolls[0][1]

        return None

    def _record_day_metrics(self, quote_date: date) -> None:
        """
        Computes and records portfolio values and Greeks for the daily timeseries.
        """
        equity = self.portfolio.get_total_equity()
        open_pnl = sum(trade.get_m2m_pnl() for trade in self.portfolio.active_trades)
        realized_pnl = self.portfolio.cash - self.portfolio.initial_capital - sum(trade.initial_net_premium for trade in self.portfolio.active_trades)
        
        net_delta = sum(trade.get_net_delta() for trade in self.portfolio.active_trades)
        net_gamma = sum(trade.get_net_gamma() for trade in self.portfolio.active_trades)
        net_theta = sum(trade.get_net_theta() for trade in self.portfolio.active_trades)
        net_vega = sum(trade.get_net_vega() for trade in self.portfolio.active_trades)
        
        total_margin = self.portfolio.get_total_margin(self.config.margin_mode)
        margin_utilization = (total_margin / equity * 100.0) if equity > 0 else 0.0
        
        underlying_last = None
        rfr = 0.0
        vix = None
        vix3m = None
        vix_ratio = None
        if hasattr(self, "indicator_lookup") and quote_date in self.indicator_lookup:
            underlying_last = self.indicator_lookup[quote_date].get("underlying_last")
            rfr = self.indicator_lookup[quote_date].get("rfr", 0.0)
            vix = self.indicator_lookup[quote_date].get("vix")
            vix3m = self.indicator_lookup[quote_date].get("vix3m")
            vix_ratio = self.indicator_lookup[quote_date].get("vix_ratio")

        self.daily_records.append({
            "date": quote_date,
            "cash": self.portfolio.cash,
            "equity": equity,
            "unrealized_pnl": open_pnl,
            "realized_pnl": realized_pnl,
            "net_delta": net_delta,
            "net_gamma": net_gamma,
            "net_theta": net_theta,
            "net_vega": net_vega,
            "active_trades_count": len(self.portfolio.active_trades),
            "total_margin": total_margin,
            "margin_utilization_pct": margin_utilization,
            "underlying_last": underlying_last,
            "rfr": rfr,
            "vix": vix,
            "vix3m": vix3m,
            "vix_ratio": vix_ratio,
        })
