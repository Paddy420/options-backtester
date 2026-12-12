from typing import Dict, Any, List, Tuple, Union

# Canonical 8 domains for every strategy and _global
KNOWLEDGE_DOMAINS: List[Tuple[str, str]] = [
    ("00_strategy_general", "Strategy General & Playbooks"),
    ("01_setup_and_legs", "Setup & Legs (DTE, Delta, Strikes)"),
    ("02_entry_and_filters", "Entry & Filters"),
    ("03_exit_and_rolling", "Exit & Rolling"),
    ("04_sizing_and_risk", "Sizing & Risk"),
    ("05_regime_and_stress", "Regime & Stress Testing"),
    ("06_custom_policy", "Custom Policy Code"),
    ("07_multi_factor", "Multi-Factor Interactions"),
]

VALID_DOMAIN_SLUGS = {slug for slug, _ in KNOWLEDGE_DOMAINS}
DOMAIN_LABELS = {slug: label for slug, label in KNOWLEDGE_DOMAINS}

STRATEGY_ARCHETYPES: Dict[str, str] = {
    "_global": "Global (Cross-Strategy)",
    "naked_put": "Naked Put",
    "naked_call": "Naked Call",
    "long_put": "Long Put",
    "long_call": "Long Call",
    "long_underlying": "Long Underlying",
    "short_underlying": "Short Underlying",
    "put_credit_spread": "Put Credit Spread",
    "call_credit_spread": "Call Credit Spread",
    "put_debit_spread": "Put Debit Spread",
    "call_debit_spread": "Call Debit Spread",
    "calendar_spread": "Calendar Spread",
    "diagonal_spread": "Diagonal Spread",
    "butterfly": "Butterfly Spread",
    "short_strangle": "Short Strangle",
    "short_straddle": "Short Straddle",
    "long_strangle": "Long Strangle",
    "long_straddle": "Long Straddle",
    "iron_condor": "Iron Condor",
    "iron_butterfly": "Iron Butterfly",
    "ratio_spread": "Ratio Spread",
    "112_trade": "1-1-2 Trade",
    "composite": "Composite Strategy",
    "custom": "Custom Strategy",
}


def _leg_to_dict(leg: Any) -> Dict[str, Any]:
    if isinstance(leg, dict):
        return leg
    if hasattr(leg, "model_dump"):
        return leg.model_dump()
    if hasattr(leg, "dict"):
        return leg.dict()
    return {
        "action": getattr(leg, "action", "SELL"),
        "option_type": getattr(leg, "option_type", "P"),
        "target_delta": getattr(leg, "target_delta", None),
        "strike_offset": getattr(leg, "strike_offset", None),
        "target_dte": getattr(leg, "target_dte", 30),
        "contracts": getattr(leg, "contracts", 1),
    }


def _classify_two_same_type_legs(leg0: Dict[str, Any], leg1: Dict[str, Any], opt_type: str) -> str:
    if opt_type == "UNDERLYING":
        return "custom"

    act0 = str(leg0.get("action", "")).upper()
    act1 = str(leg1.get("action", "")).upper()
    c0 = int(leg0.get("contracts") or 1)
    c1 = int(leg1.get("contracts") or 1)

    if act0 == act1:
        return "custom"

    if c0 != c1:
        return "ratio_spread"

    # Distinguish Calendar / Diagonal spreads when target_dte differs across legs
    dte0 = leg0.get("target_dte")
    dte1 = leg1.get("target_dte")
    if dte0 is not None and dte1 is not None and int(dte0) != int(dte1):
        off1 = leg1.get("strike_offset")
        d0 = leg0.get("target_delta")
        d1 = leg1.get("target_delta")
        same_strike = (
            (off1 is not None and float(off1) == 0.0)
            or (off1 is None and d0 is not None and d1 is not None and abs(float(d0) - float(d1)) < 1e-6)
        )
        return "calendar_spread" if same_strike else "diagonal_spread"

    # Determine whether the SELL leg is closer to ATM (higher premium -> credit spread)
    offset0 = leg0.get("strike_offset")
    offset1 = leg1.get("strike_offset")
    d0 = leg0.get("target_delta")
    d1 = leg1.get("target_delta")

    is_credit = True
    if offset1 is not None:
        off_val = float(offset1)
        if opt_type == "P":
            # For Puts, higher strike = closer to ATM = more expensive
            # leg1 strike = leg0 strike + off_val
            if act0 == "SELL":
                # SELL is leg0; credit if leg1 (BUY) is at lower strike (off_val < 0)
                is_credit = off_val <= 0
            else:
                # BUY is leg0; credit if leg1 (SELL) is at higher strike (off_val > 0)
                is_credit = off_val > 0
        else:
            # For Calls, lower strike = closer to ATM = more expensive
            if act0 == "SELL":
                # SELL is leg0; credit if leg1 (BUY) is at higher strike (off_val > 0)
                is_credit = off_val >= 0
            else:
                # BUY is leg0; credit if leg1 (SELL) is at lower strike (off_val < 0)
                is_credit = off_val < 0
    elif offset0 is not None:
        off_val = float(offset0)
        if opt_type == "P":
            is_credit = (off_val > 0) if act0 == "SELL" else (off_val <= 0)
        else:
            is_credit = (off_val < 0) if act0 == "SELL" else (off_val >= 0)
    elif d0 is not None and d1 is not None:
        abs_d0 = abs(float(d0))
        abs_d1 = abs(float(d1))
        if act0 == "SELL":
            is_credit = abs_d0 >= abs_d1
        else:
            is_credit = abs_d1 >= abs_d0

    if opt_type == "P":
        return "put_credit_spread" if is_credit else "put_debit_spread"
    else:
        return "call_credit_spread" if is_credit else "call_debit_spread"


def classify_strategy(config_or_legs: Union[Dict[str, Any], List[Any], Any]) -> Tuple[str, str]:
    """
    Deterministically classifies an option strategy from its leg structure or sub_strategies.
    Returns (strategy_slug, strategy_label).
    """
    sub_strategies = []
    if isinstance(config_or_legs, dict):
        sub_strategies = config_or_legs.get("sub_strategies") or []
    elif hasattr(config_or_legs, "sub_strategies"):
        sub_strategies = getattr(config_or_legs, "sub_strategies") or []

    if len(sub_strategies) > 1:
        return "composite", STRATEGY_ARCHETYPES["composite"]

    if isinstance(config_or_legs, list):
        raw_legs = config_or_legs
    elif isinstance(config_or_legs, dict):
        raw_legs = config_or_legs.get("legs") or (sub_strategies[0].get("legs") if sub_strategies and isinstance(sub_strategies[0], dict) else []) or []
    elif hasattr(config_or_legs, "legs"):
        raw_legs = getattr(config_or_legs, "legs") or (getattr(sub_strategies[0], "legs", []) if sub_strategies else []) or []
    else:
        raw_legs = []

    legs = [_leg_to_dict(l) for l in raw_legs]
    n = len(legs)

    if n == 0:
        return "custom", STRATEGY_ARCHETYPES["custom"]

    if n == 1:
        act = str(legs[0].get("action", "SELL")).upper()
        otype = str(legs[0].get("option_type", "P")).upper()
        if act == "SELL" and otype == "P":
            return "naked_put", STRATEGY_ARCHETYPES["naked_put"]
        if act == "SELL" and otype == "C":
            return "naked_call", STRATEGY_ARCHETYPES["naked_call"]
        if act == "BUY" and otype == "P":
            return "long_put", STRATEGY_ARCHETYPES["long_put"]
        if act == "BUY" and otype == "C":
            return "long_call", STRATEGY_ARCHETYPES["long_call"]
        if act == "BUY" and otype == "UNDERLYING":
            return "long_underlying", STRATEGY_ARCHETYPES["long_underlying"]
        if act == "SELL" and otype == "UNDERLYING":
            return "short_underlying", STRATEGY_ARCHETYPES["short_underlying"]
        return "custom", STRATEGY_ARCHETYPES["custom"]

    if n == 2:
        t0 = str(legs[0].get("option_type", "P")).upper()
        t1 = str(legs[1].get("option_type", "P")).upper()
        a0 = str(legs[0].get("action", "SELL")).upper()
        a1 = str(legs[1].get("action", "SELL")).upper()

        if t0 == t1:
            slug = _classify_two_same_type_legs(legs[0], legs[1], t0)
            return slug, STRATEGY_ARCHETYPES[slug]
        elif "UNDERLYING" in (t0, t1):
            return "custom", STRATEGY_ARCHETYPES["custom"]
        else:
            # One Put, One Call
            d0 = abs(float(legs[0].get("target_delta") or 0.20))
            d1 = abs(float(legs[1].get("target_delta") or 0.20))
            off1 = legs[1].get("strike_offset")
            is_atm = (d0 >= 0.45 and d1 >= 0.45) or (off1 is not None and float(off1) == 0.0 and d0 >= 0.45)

            if a0 == "SELL" and a1 == "SELL":
                slug = "short_straddle" if is_atm else "short_strangle"
                return slug, STRATEGY_ARCHETYPES[slug]
            if a0 == "BUY" and a1 == "BUY":
                slug = "long_straddle" if is_atm else "long_strangle"
                return slug, STRATEGY_ARCHETYPES[slug]
            return "custom", STRATEGY_ARCHETYPES["custom"]

    if n == 3:
        types = [str(l.get("option_type", "")).upper() for l in legs]
        actions = [str(l.get("action", "")).upper() for l in legs]
        contracts = [int(l.get("contracts") or 1) for l in legs]
        # 3-leg Butterfly (+k, -2k, +k or -k, +2k, -k) on same option type
        if len(set(types)) == 1 and types[0] in ("C", "P"):
            buy_cs = [c for a, c in zip(actions, contracts) if a == "BUY"]
            sell_cs = [c for a, c in zip(actions, contracts) if a == "SELL"]
            is_long_bfly = len(buy_cs) == 2 and len(sell_cs) == 1 and buy_cs[0] == buy_cs[1] and sell_cs[0] == 2 * buy_cs[0]
            is_short_bfly = len(sell_cs) == 2 and len(buy_cs) == 1 and sell_cs[0] == sell_cs[1] and buy_cs[0] == 2 * sell_cs[0]
            if is_long_bfly or is_short_bfly:
                return "butterfly", STRATEGY_ARCHETYPES["butterfly"]
        # 1-1-2 Trade: 3 Put legs with 1 BUY and 2 SELL (or 1 debit spread + naked short puts)
        if all(t == "P" for t in types) and actions.count("BUY") == 1 and actions.count("SELL") == 2:
            return "112_trade", STRATEGY_ARCHETYPES["112_trade"]
        if len(set(types)) == 1 and types[0] in ("C", "P") and ("BUY" in actions and "SELL" in actions):
            return "ratio_spread", STRATEGY_ARCHETYPES["ratio_spread"]
        return "custom", STRATEGY_ARCHETYPES["custom"]

    if n == 4:
        puts = [l for l in legs if str(l.get("option_type", "")).upper() == "P"]
        calls = [l for l in legs if str(l.get("option_type", "")).upper() == "C"]
        if len(puts) == 2 and len(calls) == 2:
            put_spread_type = _classify_two_same_type_legs(puts[0], puts[1], "P")
            call_spread_type = _classify_two_same_type_legs(calls[0], calls[1], "C")
            if put_spread_type == "put_credit_spread" and call_spread_type == "call_credit_spread":
                short_legs = [l for l in legs if str(l.get("action", "")).upper() == "SELL"]
                short_deltas = [
                    abs(float(l["target_delta"]))
                    for l in short_legs
                    if l.get("target_delta") is not None
                ]
                if short_deltas and all(d >= 0.45 for d in short_deltas):
                    return "iron_butterfly", STRATEGY_ARCHETYPES["iron_butterfly"]
                return "iron_condor", STRATEGY_ARCHETYPES["iron_condor"]

    return "custom", STRATEGY_ARCHETYPES["custom"]


def get_strategy_label(slug: str) -> str:
    return STRATEGY_ARCHETYPES.get(slug, slug.replace("_", " ").title())


def extract_constituent_strategy_slugs(config_or_dict: Any) -> List[str]:
    """
    Returns deduplicated archetype slugs for each sub-strategy inside a composite config.
    """
    sub_strategies = []
    if isinstance(config_or_dict, dict):
        sub_strategies = config_or_dict.get("sub_strategies") or []
    elif hasattr(config_or_dict, "sub_strategies"):
        sub_strategies = getattr(config_or_dict, "sub_strategies") or []

    slugs: List[str] = []
    for sub in sub_strategies:
        sub_legs = sub.get("legs") if isinstance(sub, dict) else getattr(sub, "legs", [])
        if sub_legs:
            slug, _ = classify_strategy(sub_legs)
            if slug and slug not in ("composite", "_global") and slug not in slugs:
                slugs.append(slug)
    return slugs
