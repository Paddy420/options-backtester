"""
Pure configuration mutation, leg sanitization, chat parameter extraction,
and 8-domain mapping helpers for the Options Strategy Agent.
"""

import os
import json
import copy
from typing import Any, Dict, List, Optional, Tuple

from backtester.api import resolve_relative_data_paths
from backtester.data_service import DataService
import logging

logger = logging.getLogger(__name__)

VALID_CHAT_PARAM_KEYS = {
    "target_dte", "target_delta", "strike_offset", "initial_capital", "risk_pct",
    "profit_target_pct", "stop_loss_pct", "dte_limit", "weekdays",
    "legs", "roll_rules", "entry_filters", "exit_rules",
    "sizing_mode", "margin_mode", "max_margin_usage_pct",
    "earn_interest", "custom_entry_rules", "custom_exit_rules",
    "min_entry_premium", "min_underlying_price", "sma_period", "atr_period",
    "distance_to_sma_atr_min", "distance_to_sma_atr_max",
    "min_days_between_entries", "max_entries_per_week", "max_entries_per_month",
    "cooldown_after_exit_days", "cooldown_after_loss_days",
    "require_signal_reset", "min_spot_move_pct_since_last_entry",
    "start_date", "end_date", "slippage", "sharpe_frequency",
    "close_open_trades_on_end", "symbol", "policy_code",
    "fixed_contracts", "strategy_name",
    "sub_strategies", "allocation_pct", "activation_rules", "force_exit_on_deactivate", "source_run_id",
    "rebalance", "scale_open_options",
}


def infer_domains_from_changes(
    suggested_changes: Optional[Dict[str, Any]],
    policy_code: Optional[str] = None,
) -> Tuple[str, List[str]]:
    """
    Deterministically maps parameter overrides to primary_domain and secondary_domains
    according to the 8-domain Knowledge Base architecture (`00` through `07`).
    """
    touched = set()
    changes = suggested_changes or {}

    def _scan_keys(d: Dict[str, Any]):
        for k, val in d.items():
            kl = k.lower()
            if kl in ("legs", "target_dte", "target_delta", "strike_offset"):
                touched.add("01_setup_and_legs")
            elif kl in (
                "entry_filters", "weekdays", "custom_entry_rules", "min_entry_premium",
                "sma_period", "atr_period", "distance_to_sma_atr_min", "distance_to_sma_atr_max",
                "min_days_between_entries", "max_entries_per_week", "max_entries_per_month",
                "cooldown_after_exit_days", "cooldown_after_loss_days",
                "require_signal_reset", "min_spot_move_pct_since_last_entry",
            ):
                touched.add("02_entry_and_filters")
            elif kl in ("exit_rules", "roll_rules", "profit_target_pct", "stop_loss_pct", "dte_limit", "custom_exit_rules"):
                touched.add("03_exit_and_rolling")
            elif kl in ("sizing_mode", "risk_pct", "margin_mode", "max_margin_usage_pct", "slippage", "initial_capital", "allocation_pct", "rebalance", "scale_open_options"):
                touched.add("04_sizing_and_risk")
            elif kl in ("activation_rules", "force_exit_on_deactivate"):
                touched.add("05_regime_and_stress")
            elif kl in ("sub_strategies",) and isinstance(val, list):
                touched.add("05_regime_and_stress")
                for sub_item in val:
                    if isinstance(sub_item, dict):
                        _scan_keys(sub_item)
            elif kl in ("policy_code",):
                touched.add("06_custom_policy")

    _scan_keys(changes)

    if policy_code:
        touched.add("06_custom_policy")

    sorted_doms = sorted(list(touched))
    if len(sorted_doms) == 0:
        return "00_strategy_general", []
    if len(sorted_doms) == 1:
        return sorted_doms[0], []
    return "07_multi_factor", sorted_doms


def _coerce_dict(val: Any) -> Dict[str, Any]:
    """Converts a dict or flattened [k, v, k, v, ...] LLM list into a dict safely."""
    if isinstance(val, dict):
        return dict(val)
    if hasattr(val, "model_dump"):
        return dict(val.model_dump())
    if isinstance(val, list) and len(val) >= 2 and len(val) % 2 == 0 and all(isinstance(val[i], str) for i in range(0, len(val), 2)):
        return {val[i]: val[i + 1] for i in range(0, len(val), 2)}
    return {}


def _coerce_dict_list(val: Any) -> List[Any]:
    """Converts a list of dicts or a flattened [k, v, ...] list into a list of dicts."""
    if isinstance(val, dict):
        return [dict(val)]
    if not isinstance(val, list):
        return []
    if len(val) >= 2 and len(val) % 2 == 0 and all(isinstance(val[i], str) for i in range(0, len(val), 2)) and not any(isinstance(x, dict) for x in val):
        return [{val[i]: val[i + 1] for i in range(0, len(val), 2)}]
    out: List[Any] = []
    for item in val:
        if isinstance(item, dict):
            out.append(copy.deepcopy(item))
        elif hasattr(item, "model_dump"):
            out.append(item.model_dump())
        elif isinstance(item, list):
            coerced = _coerce_dict(item)
            if coerced:
                out.append(coerced)
    return out


def apply_config_overrides(
    base_cfg_dict: Dict[str, Any],
    overrides: Optional[Dict[str, Any]],
    policy_code: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Merges flat or nested strategy overrides cleanly into a copy of `base_cfg_dict`.
    """
    active_cfg_dict = copy.deepcopy(base_cfg_dict)
    for k, v in (overrides or {}).items():
        if k == "entry_filters":
            v_dict = _coerce_dict(v)
            if v_dict or isinstance(v, dict):
                merged_ef = _coerce_dict(active_cfg_dict.get("entry_filters"))
                merged_ef.update(v_dict)
                active_cfg_dict["entry_filters"] = merged_ef
        elif k == "exit_rules":
            v_dict = _coerce_dict(v)
            if v_dict or isinstance(v, dict):
                merged_er = _coerce_dict(active_cfg_dict.get("exit_rules"))
                merged_er.update(v_dict)
                active_cfg_dict["exit_rules"] = merged_er
        elif k in ("profit_target_pct", "stop_loss_pct", "dte_limit", "custom_exit_rules"):
            merged_er = _coerce_dict(active_cfg_dict.get("exit_rules"))
            merged_er[k] = v
            active_cfg_dict["exit_rules"] = merged_er
        elif k in (
            "weekdays",
            "custom_entry_rules",
            "min_entry_premium",
            "min_underlying_price",
            "sma_period",
            "atr_period",
            "distance_to_sma_atr_min",
            "distance_to_sma_atr_max",
            "min_days_between_entries",
            "max_entries_per_week",
            "max_entries_per_month",
            "cooldown_after_exit_days",
            "cooldown_after_loss_days",
            "require_signal_reset",
            "min_spot_move_pct_since_last_entry",
        ):
            merged_ef = _coerce_dict(active_cfg_dict.get("entry_filters"))
            merged_ef[k] = v
            active_cfg_dict["entry_filters"] = merged_ef
        elif k == "legs" and isinstance(v, (list, dict)):
            active_cfg_dict["legs"] = _coerce_dict_list(v)
        elif k == "roll_rules" and isinstance(v, (list, dict)):
            active_cfg_dict["roll_rules"] = _coerce_dict_list(v)
        elif k in ("target_delta", "target_dte", "strike_offset") and "legs" in active_cfg_dict:
            new_legs = copy.deepcopy(active_cfg_dict["legs"])
            if new_legs and len(new_legs) > 0 and not all(str(l.get("option_type", "")).upper() == "UNDERLYING" for l in new_legs):
                if k == "target_delta":
                    new_delta = float(v)
                    anchor_orig = new_legs[0].get("target_delta")
                    anchor_orig_f = float(anchor_orig) if anchor_orig is not None else None
                    for idx, leg in enumerate(new_legs):
                        is_offset_wing = idx > 0 and leg.get("strike_offset") is not None and leg.get("mode") != "DELTA"
                        if idx == 0:
                            leg["target_delta"] = new_delta
                            leg["strike_offset"] = None
                        elif not is_offset_wing and leg.get("target_delta") is not None:
                            if anchor_orig_f is not None:
                                diff = float(leg["target_delta"]) - anchor_orig_f
                                leg["target_delta"] = max(0.01, min(0.99, round(new_delta + diff, 4)))
                            else:
                                leg["target_delta"] = new_delta
                            leg["strike_offset"] = None
                elif k == "target_dte":
                    new_dte = int(v)
                    orig_dtes = [int(l["target_dte"]) for l in new_legs if l.get("target_dte") is not None]
                    if len(set(orig_dtes)) > 1:
                        # Preserve Calendar/Diagonal expiration spacing by shifting relative to front leg
                        min_dte = min(orig_dtes)
                        shift = new_dte - min_dte
                        for leg in new_legs:
                            if leg.get("target_dte") is not None:
                                leg["target_dte"] = max(1, int(leg["target_dte"]) + shift)
                    else:
                        for leg in new_legs:
                            leg["target_dte"] = new_dte
                elif k == "strike_offset" and len(new_legs) > 1:
                    offset_mag = abs(float(v))
                    updated_any = False
                    for idx, leg in enumerate(new_legs):
                        prev_opt = str(new_legs[idx - 1].get("option_type", "P")).upper() if idx > 0 else None
                        opt_type = str(leg.get("option_type", "P")).upper()
                        if idx > 0 and (
                            leg.get("strike_offset") is not None
                            or (leg.get("action") == "BUY" and opt_type == prev_opt)
                        ):
                            existing_off = leg.get("strike_offset")
                            if existing_off is not None and float(existing_off) != 0.0:
                                leg["strike_offset"] = -offset_mag if float(existing_off) < 0 else offset_mag
                            else:
                                leg["strike_offset"] = -offset_mag if opt_type == "P" else offset_mag
                            leg["target_delta"] = None
                            updated_any = True
                    if not updated_any:
                        opt0 = str(new_legs[0].get("option_type", "P")).upper()
                        opt1 = str(new_legs[1].get("option_type", "P")).upper()
                        act0 = str(new_legs[0].get("action", "")).upper()
                        act1 = str(new_legs[1].get("action", "")).upper()
                        if opt0 == opt1 and act0 != act1:
                            new_legs[1]["strike_offset"] = -offset_mag if opt1 == "P" else offset_mag
                            new_legs[1]["target_delta"] = None
            active_cfg_dict["legs"] = new_legs
        elif k == "sub_strategies" and isinstance(v, list):
            existing_subs = list(active_cfg_dict.get("sub_strategies") or [])
            existing_by_id = {
                str(s.get("id")): s
                for s in existing_subs
                if isinstance(s, dict) and s.get("id")
            }
            new_subs = []
            matched_ids = set()
            for idx, sub_ov in enumerate(v):
                if not isinstance(sub_ov, dict):
                    continue
                sub_id = str(sub_ov.get("id") or f"sub_{idx + 1}")
                base_sub = existing_by_id.get(sub_id)
                if base_sub is None and idx < len(existing_subs) and not sub_ov.get("legs") and not sub_ov.get("source_run_id"):
                    base_sub = existing_subs[idx]
                    sub_id = str(base_sub.get("id") or sub_id)
                matched_ids.add(sub_id)
                merged_sub = apply_config_overrides(base_sub or {}, sub_ov)
                merged_sub["id"] = sub_id
                if not merged_sub.get("name"):
                    merged_sub["name"] = f"Strategie {idx + 1}"
                new_subs.append(merged_sub)

            # If override was a partial patch of existing IDs (e.g. mutating 1 sub-strategy out of 2), preserve untouched slots
            if (
                existing_subs
                and len(new_subs) < len(existing_subs)
                and all(s.get("id") in existing_by_id for s in new_subs)
            ):
                patched_by_id = {s["id"]: s for s in new_subs}
                active_cfg_dict["sub_strategies"] = [
                    patched_by_id.get(str(es.get("id")), copy.deepcopy(es))
                    for es in existing_subs
                ]
            else:
                active_cfg_dict["sub_strategies"] = new_subs
        elif k == "rebalance":
            if v is None:
                active_cfg_dict.pop("rebalance", None)
            else:
                v_dict = _coerce_dict(v)
                base_reb = dict(active_cfg_dict.get("rebalance") or {})
                base_reb.update(v_dict)
                active_cfg_dict["rebalance"] = base_reb
        elif k == "policy_code":
            if v:
                active_cfg_dict["policy_code"] = v
            else:
                active_cfg_dict.pop("policy_code", None)
        else:
            active_cfg_dict[k] = v

    if policy_code:
        active_cfg_dict["policy_code"] = policy_code
    elif policy_code == "" or (overrides and "policy_code" in overrides and not overrides["policy_code"]):
        active_cfg_dict.pop("policy_code", None)
    return active_cfg_dict


def _is_underlying_unit(legs: List[Any]) -> bool:
    return bool(legs) and all(
        isinstance(l, dict) and str(l.get("option_type", "")).upper() == "UNDERLYING"
        for l in legs
    )


def _safe_contracts(val: Any) -> int:
    try:
        c = int(val)
        return c if c >= 1 else 1
    except (TypeError, ValueError):
        return 1


def _sanitize_legs_list(raw_legs: List[Any]) -> List[Any]:
    clean_legs = []
    for idx, leg in enumerate(raw_legs or []):
        if isinstance(leg, dict):
            l_copy = dict(leg)
            mode = l_copy.pop("mode", None)
            opt_type = str(l_copy.get("option_type", "P")).upper()
            l_copy["option_type"] = opt_type
            if opt_type == "UNDERLYING":
                l_copy["target_delta"] = None
                l_copy["strike_offset"] = None
                l_copy["target_dte"] = None
                l_copy["contracts"] = _safe_contracts(l_copy.get("contracts"))
                clean_legs.append(l_copy)
                continue
            if idx == 0:
                l_copy["target_delta"] = l_copy.get("target_delta") or 0.20
                l_copy["strike_offset"] = None
            else:
                if mode == "OFFSET" or (l_copy.get("strike_offset") is not None and mode != "DELTA"):
                    l_copy["target_delta"] = None
                    if l_copy.get("strike_offset") is None:
                        l_copy["strike_offset"] = -25.0 if opt_type == "P" else 25.0
                else:
                    l_copy["strike_offset"] = None
                    l_copy["target_delta"] = l_copy.get("target_delta") or 0.20
            l_copy["contracts"] = _safe_contracts(l_copy.get("contracts"))
            clean_legs.append(l_copy)
        else:
            clean_legs.append(leg)
    return clean_legs


def prepare_clean_config(raw_cfg: Dict[str, Any], valid_keys: set, exp_store: Optional[Any] = None) -> Dict[str, Any]:
    """
    Sanitizes and normalizes configuration dict for BacktestConfig:
    - Resolves relative file paths (index_file_path, options_dir)
    - Auto-downloads missing index OHLC data if necessary
    - Sanitizes option legs & sub_strategies (including hydrating source_run_id templates)
    """
    cfg = copy.deepcopy(raw_cfg)

    symbol = cfg.get("symbol") or "SPX"
    repo_base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    resolved_idx, resolved_opt = resolve_relative_data_paths(
        cfg.get("index_file_path"),
        cfg.get("options_dir"),
        repo_root=repo_base,
    )
    if resolved_idx:
        cfg["index_file_path"] = resolved_idx
        if not os.path.exists(resolved_idx):
            try:
                DataService().download_index_from_yahoo(symbol, start_date="2010-01-01")
            except Exception as sync_err:
                logger.warning(f"Could not auto-sync index data for {symbol}: {sync_err}")
    if resolved_opt:
        cfg["options_dir"] = resolved_opt

    cfg["legs"] = _sanitize_legs_list(_coerce_dict_list(cfg.get("legs", [])))
    cfg["entry_filters"] = _coerce_dict(cfg.get("entry_filters"))
    cfg["exit_rules"] = _coerce_dict(cfg.get("exit_rules"))
    cfg["roll_rules"] = _coerce_dict_list(cfg.get("roll_rules"))

    raw_subs = cfg.get("sub_strategies") or []
    if isinstance(raw_subs, list) and raw_subs:
        clean_subs = []
        for idx, sub in enumerate(raw_subs):
            s_dict = dict(sub) if isinstance(sub, dict) else (sub.model_dump() if hasattr(sub, "model_dump") else {})
            src_id = s_dict.get("source_run_id")
            if src_id and not s_dict.get("legs"):
                try:
                    if exp_store is None:
                        from backtester.experiment_store import ExperimentStore
                        exp_store = ExperimentStore()
                    src_cfg = exp_store.get_run_config_by_id(int(src_id))
                    if src_cfg:
                        template_fields = {
                            k: v for k, v in src_cfg.items()
                            if k in ("legs", "entry_filters", "exit_rules", "roll_rules", "sizing_mode", "risk_pct", "fixed_contracts", "policy_code")
                        }
                        if not s_dict.get("name") and src_cfg.get("strategy_name"):
                            template_fields["name"] = src_cfg["strategy_name"]
                        s_patch = {k: v for k, v in s_dict.items() if k != "legs" or v}
                        s_dict = apply_config_overrides(template_fields, s_patch)
                except Exception as hyd_err:
                    logger.warning(f"Could not hydrate sub_strategy source_run_id={src_id}: {hyd_err}")

            s_dict["id"] = str(s_dict.get("id") or f"sub_{idx + 1}")
            s_dict["name"] = str(s_dict.get("name") or f"Strategie {idx + 1}")
            s_dict["legs"] = _sanitize_legs_list(_coerce_dict_list(s_dict.get("legs") or cfg["legs"]))
            s_dict["entry_filters"] = _coerce_dict(s_dict.get("entry_filters"))
            s_dict["exit_rules"] = _coerce_dict(s_dict.get("exit_rules"))
            s_dict["activation_rules"] = list(s_dict.get("activation_rules") or [])
            s_dict["roll_rules"] = _coerce_dict_list(s_dict.get("roll_rules"))
            if _is_underlying_unit(s_dict["legs"]):
                s_dict["roll_rules"] = []
                s_dict["exit_rules"]["dte_limit"] = None
                if "min_entry_premium" in s_dict["entry_filters"]:
                    s_dict["entry_filters"]["min_entry_premium"] = None
            if "sizing_mode" not in s_dict or not s_dict["sizing_mode"]:
                s_dict["sizing_mode"] = cfg.get("sizing_mode", "STATIC")
            if "risk_pct" not in s_dict or s_dict["risk_pct"] is None:
                s_dict["risk_pct"] = cfg.get("risk_pct", 0.01)
            clean_subs.append(s_dict)
        cfg["sub_strategies"] = clean_subs
        if not cfg["legs"] and clean_subs and clean_subs[0].get("legs"):
            cfg["legs"] = copy.deepcopy(clean_subs[0]["legs"])

    if _is_underlying_unit(cfg.get("legs") or []):
        cfg["roll_rules"] = []
        if isinstance(cfg.get("exit_rules"), dict):
            cfg["exit_rules"]["dte_limit"] = None
        if isinstance(cfg.get("entry_filters"), dict) and "min_entry_premium" in cfg["entry_filters"]:
            cfg["entry_filters"]["min_entry_premium"] = None

    return {k: v for k, v in cfg.items() if k in valid_keys}


def extract_chat_parameter_updates(response_text: str) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """
    Extracts structured parameter overrides from a conversational LLM reply
    containing ```json:parameters or ```json blocks, preferring ```json:parameters
    and the final valid block when multiple blocks appear.
    """
    suggested_config = None
    for tag in ("```json:parameters", "```json"):
        if tag in response_text:
            segments = response_text.split(tag)[1:]
            for seg_raw in reversed(segments):
                try:
                    seg = seg_raw.split("```", 1)[0].strip()
                    parsed = json.loads(seg)
                    if isinstance(parsed, dict) and any(k in parsed for k in VALID_CHAT_PARAM_KEYS):
                        normalized = dict(parsed)
                        for nested_key in ("entry_filters", "exit_rules"):
                            if isinstance(normalized.get(nested_key), dict):
                                for nk, nv in normalized[nested_key].items():
                                    if nk in VALID_CHAT_PARAM_KEYS and nk not in normalized:
                                        normalized[nk] = nv
                        suggested_config = normalized
                        break
                except Exception:
                    pass
            if suggested_config is not None:
                break

    changed_fields = [k for k in (suggested_config or {}).keys() if k not in ("entry_filters", "exit_rules")] or (
        list(suggested_config.keys()) if suggested_config else []
    )
    return suggested_config, changed_fields
