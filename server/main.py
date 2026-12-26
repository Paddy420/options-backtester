import os
import copy
import json
import asyncio
import logging
import tempfile
import threading
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from typing import Optional, List, Dict, Any
import polars as pl
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, UploadFile, File, Form, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backtester.config import BacktestConfig, compute_config_hash
from backtester.api import (
    resolve_relative_data_paths,
    ensure_index_ohlc_synced,
    execute_backtest_with_metrics,
)
from backtester.portfolio import extract_trade_pnl, extract_trade_return_pct
from backtester.policies.sandbox import PreFlightValidator
from backtester.experiment_store import ExperimentStore
from backtester.knowledge_store import KnowledgeStore
from backtester.regime_service import cache_run_regime_from_backtest, ensure_run_regime_cached
from backtester.strategy_classifier import KNOWLEDGE_DOMAINS, STRATEGY_ARCHETYPES, get_strategy_label
from backtester.stress_tester import ShockStressTester
from backtester.agent.orchestrator import StrategyAgentOrchestrator
from backtester.data_service import DataService
from server.auth import BasicAuthASGIMiddleware


logger = logging.getLogger(__name__)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Global instances
store = ExperimentStore()
kb_store = KnowledgeStore(db_path=store.db_path)
orchestrator = StrategyAgentOrchestrator(kb_store=kb_store, exp_store=store)
stress_tester = ShockStressTester()
data_service = DataService(base_data_dir=os.getenv("HISTORICAL_DATA_DIR", os.path.join(REPO_ROOT, "historical_data")))


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        spx_path = os.path.join(data_service.base_data_dir, "SPX", "spx_index_history.parquet")
        needs_sync = False
        if not os.path.exists(spx_path):
            needs_sync = True
        else:
            schema = pl.scan_parquet(spx_path).collect_schema()
            if "high" not in schema or "low" not in schema:
                needs_sync = True
        if needs_sync:
            logger.info("Startup: SPX index history missing or lacks OHLC. Downloading from Yahoo Finance...")
            await asyncio.to_thread(data_service.download_index_from_yahoo, "SPX", start_date="2010-01-01")
    except Exception as e:
        logger.warning(f"Startup index sync check failed: {e}")
    yield


app = FastAPI(
    title="Agentic Options Backtester API",
    version="1.0.0",
    description="Deterministic options engine, cognitive agent layer, and WebSocket streaming server.",
    lifespan=lifespan,
)

app.add_middleware(BasicAuthASGIMiddleware)
_cors_origins_env = os.getenv("CORS_ALLOWED_ORIGINS", "*").strip()
_cors_origins = [o.strip() for o in _cors_origins_env.split(",") if o.strip()] or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=("*" not in _cors_origins),
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Request / Response Schemas
# ---------------------------------------------------------------------------

class DiscussRequest(BaseModel):
    user_message: str
    current_config: Dict[str, Any]
    chat_history: Optional[List[Dict[str, str]]] = None

class PolicyValidationRequest(BaseModel):
    policy_code: str

class StartSweepRequest(BaseModel):
    goal_prompt: str
    base_config: Dict[str, Any]
    max_iterations: int = Field(3, ge=1, le=20)
    session_id: Optional[str] = None

class ThetaDataSyncRequest(BaseModel):
    symbol: str = "SPX"
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    mock: bool = False
    sync_target: str = "all"  # 'all', 'index', or 'options'


class ExtractIndexRequest(BaseModel):
    symbol: str = "SPX"


# ---------------------------------------------------------------------------
# REST Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health():
    return {
        "status": "healthy",
        "agent_live": orchestrator.is_live(),
        "model": orchestrator.model,
        "agent_last_error": getattr(orchestrator, "last_api_error", None),
    }

def _hydrate_sub_strategies(
    cfg_dict: Dict[str, Any],
    explicit_fields_by_sub: Optional[List[set]] = None,
) -> bool:
    """Hydrates sub_strategies with missing legs from referenced source_run_id templates."""
    if not isinstance(cfg_dict, dict):
        return False
    raw_subs = cfg_dict.get("sub_strategies") or []
    if not isinstance(raw_subs, list) or not raw_subs:
        return False

    changed = False
    for idx, s in enumerate(raw_subs):
        if not isinstance(s, dict):
            continue
        src_id = s.get("source_run_id")
        explicit = (
            explicit_fields_by_sub[idx]
            if (explicit_fields_by_sub is not None and idx < len(explicit_fields_by_sub))
            else None
        )
        if src_id and not s.get("legs"):
            src_cfg = store.get_run_config_by_id(int(src_id))
            if src_cfg and src_cfg.get("legs"):
                s["legs"] = copy.deepcopy(src_cfg["legs"])
                if (explicit is not None and "entry_filters" not in explicit) or not s.get("entry_filters") or s["entry_filters"] == {}:
                    s["entry_filters"] = copy.deepcopy(src_cfg.get("entry_filters", {}))
                if (explicit is not None and "exit_rules" not in explicit) or not s.get("exit_rules") or s["exit_rules"] == {}:
                    s["exit_rules"] = copy.deepcopy(src_cfg.get("exit_rules", {}))
                if (explicit is not None and "roll_rules" not in explicit) or not s.get("roll_rules"):
                    s["roll_rules"] = copy.deepcopy(src_cfg.get("roll_rules", []))
                if ((explicit is not None and "sizing_mode" not in explicit) or s.get("sizing_mode") is None) and src_cfg.get("sizing_mode"):
                    s["sizing_mode"] = src_cfg["sizing_mode"]
                if ((explicit is not None and "risk_pct" not in explicit) or s.get("risk_pct") is None) and src_cfg.get("risk_pct") is not None:
                    s["risk_pct"] = src_cfg["risk_pct"]
                if ((explicit is not None and "fixed_contracts" not in explicit) or s.get("fixed_contracts") is None) and src_cfg.get("fixed_contracts") is not None:
                    s["fixed_contracts"] = src_cfg["fixed_contracts"]
                if ((explicit is not None and "policy_code" not in explicit) or not s.get("policy_code")) and src_cfg.get("policy_code"):
                    s["policy_code"] = src_cfg["policy_code"]
                if s.get("name") in (None, "", f"Strategie {idx + 1}", f"Strategy {idx + 1}") and src_cfg.get("strategy_name"):
                    s["name"] = src_cfg["strategy_name"]
                changed = True

    if not cfg_dict.get("legs") and raw_subs and isinstance(raw_subs[0], dict) and raw_subs[0].get("legs"):
        cfg_dict["legs"] = copy.deepcopy(raw_subs[0]["legs"])
        changed = True
    return changed


def _prepare_backtest_config(config: BacktestConfig) -> BacktestConfig:
    """Resolves relative data paths against REPO_ROOT, hydrates source_run_id templates, and ensures OHLC index history is synced."""
    idx_path, opt_dir = resolve_relative_data_paths(
        config.index_file_path,
        config.options_dir,
        repo_root=REPO_ROOT,
    )
    explicit_fields_by_sub = [set(s.model_fields_set) for s in (config.sub_strategies or [])]
    cfg_dict = config.model_dump()
    changed = False
    if idx_path != config.index_file_path or opt_dir != config.options_dir:
        cfg_dict["index_file_path"] = idx_path
        cfg_dict["options_dir"] = opt_dir
        changed = True

    if _hydrate_sub_strategies(cfg_dict, explicit_fields_by_sub=explicit_fields_by_sub):
        changed = True

    if changed:
        config = BacktestConfig(**cfg_dict)

    ensure_index_ohlc_synced(config, data_service=data_service)
    return config


def _safe_round(val: Any, digits: int = 2, default: Optional[float] = None) -> Optional[float]:
    if val is None or not isinstance(val, (int, float)):
        return default
    return round(float(val), digits)


def _serialize_leg_summary(leg: Any) -> Dict[str, Any]:
    """Serializes a single option leg for Studio Trade Log inspection."""
    entry_px = _safe_round(getattr(leg, "entry_price", None), 2, 0.0) or 0.0
    exit_raw = getattr(leg, "exit_price", None)
    exit_px = _safe_round(exit_raw, 2, None)
    contracts = getattr(leg, "contracts", 1)
    contracts_int = int(contracts) if isinstance(contracts, (int, float)) else 1
    action = str(getattr(leg, "action", ""))
    option_type = str(getattr(leg, "option_type", ""))
    leg_pnl = 0.0
    if exit_px is not None:
        unit_mult = getattr(leg, "multiplier", None)
        if unit_mult is None:
            unit_mult = 1.0 if option_type.upper() == "UNDERLYING" else 100.0
        mult = float(unit_mult) * contracts_int
        leg_pnl = ((exit_px - entry_px) if action == "BUY" else (entry_px - exit_px)) * mult

    return {
        "action": action,
        "option_type": option_type,
        "strike": _safe_round(getattr(leg, "strike", None), 2, 0.0) or 0.0,
        "expire_date": str(getattr(leg, "expire_date", "")),
        "entry_price": entry_px,
        "exit_price": exit_px,
        "contracts": contracts_int,
        "pnl": round(leg_pnl, 2),
        "delta": _safe_round(getattr(leg, "delta", None), 3, 0.0) or 0.0,
        "implied_volatility": _safe_round(getattr(leg, "implied_volatility", None), 4, 0.0) or 0.0,
    }


def _serialize_trade_summary(trade: Any) -> Dict[str, Any]:
    """Serializes a closed trade with leg-level details for the Studio Trade Log."""
    raw_legs = getattr(trade, "legs", None)
    legs_summary = [_serialize_leg_summary(l) for l in raw_legs] if isinstance(raw_legs, list) else []
    init_prem = _safe_round(getattr(trade, "initial_net_premium", None), 2, None)
    return {
        "id": getattr(trade, "id", ""),
        "entry_date": str(getattr(trade, "entry_date", "")),
        "exit_date": str(getattr(trade, "exit_date", "")),
        "pnl": round(extract_trade_pnl(trade), 2),
        "return_pct": round(extract_trade_return_pct(trade), 2),
        "initial_net_premium": init_prem,
        "exit_reason": getattr(trade, "exit_reason", ""),
        "rolled_from": getattr(trade, "rolled_from", None),
        "rolled_to": getattr(trade, "rolled_to", None),
        "strategy_id": getattr(trade, "strategy_id", "main"),
        "strategy_name": getattr(trade, "strategy_name", "Main"),
        "legs": legs_summary,
    }


def _build_run_metrics(metrics: Dict[str, Any], config: BacktestConfig) -> Dict[str, Any]:
    """Normalizes backtest metrics for ExperimentStore persistence."""
    return {
        **metrics,
        "start_date": metrics.get("start_date") or str(config.start_date),
        "end_date": metrics.get("end_date") or str(config.end_date),
        "ending_equity": metrics.get("ending_equity", metrics.get("final_equity", 0.0)),
        "win_rate": metrics.get(
            "win_rate",
            (metrics.get("win_rate_pct", 0.0) / 100.0) if "win_rate_pct" in metrics else 0.0,
        ),
    }


def _build_default_hypothesis_summary(config: BacktestConfig) -> tuple[str, str]:
    """Builds a deterministic hypothesis label and rationale summary from a BacktestConfig."""
    symbol = getattr(config, "symbol", None)
    if not symbol:
        parts = [p for p in config.options_dir.replace("\\", "/").split("/") if p and p != "parquet"]
        symbol = parts[-1].upper() if parts else "SPX"

    def _format_leg(l):
        if str(getattr(l, "option_type", "")).upper() == "UNDERLYING":
            return f"{l.action} UNDERLYING"
        if l.strike_offset is not None:
            try:
                offset_val = int(l.strike_offset) if float(l.strike_offset).is_integer() else l.strike_offset
            except Exception:
                offset_val = l.strike_offset
            return f"{l.action} {l.option_type} (Offset {offset_val})"
        return f"{l.action} {l.option_type} (Delta {l.target_delta})"

    if len(config.sub_strategies) > 1:
        sub_labels = [f"{s.name} ({int(round(s.allocation_pct * 100))}%)" for s in config.sub_strategies]
        hypo_text = f"{symbol} Composite: {' + '.join(sub_labels)}"
    else:
        active_legs = config.sub_strategies[0].legs if config.sub_strategies else config.legs
        legs_summary = " / ".join([_format_leg(l) for l in active_legs])
        hypo_text = f"{symbol} {legs_summary}"

    rationale_parts = [
        f"{config.start_date} bis {config.end_date}",
        f"Sizing: {config.sizing_mode} ({(config.risk_pct*100):.1f}%)",
        f"Margin: {config.margin_mode} (Max {(config.max_margin_usage_pct*100):.0f}%)",
    ]
    if len(config.sub_strategies) > 1:
        for s in config.sub_strategies:
            act_str = f", Regime: {'; '.join(s.activation_rules)}" if s.activation_rules else ""
            rationale_parts.append(f"[{s.name}: {int(round(s.allocation_pct*100))}%{act_str}]")
    if config.entry_filters.custom_entry_rules:
        rationale_parts.append(f"Entries: {'; '.join(config.entry_filters.custom_entry_rules)}")
    if config.exit_rules.custom_exit_rules:
        rationale_parts.append(f"Exits: {'; '.join(config.exit_rules.custom_exit_rules)}")
    if config.roll_rules:
        rationale_parts.append(f"Rolls: {'; '.join([f'{r.trigger_event}->{r.roll_action}' for r in config.roll_rules])}")
    if config.rebalance and config.rebalance.enabled:
        reb = config.rebalance
        reb_desc = f"{reb.trigger_mode}"
        if reb.trigger_mode in ("CALENDAR", "CALENDAR_OR_DRIFT"):
            reb_desc += f"/{reb.frequency}"
        if reb.drift_threshold_pct is not None and reb.drift_threshold_pct > 0:
            reb_desc += f" (±{reb.drift_threshold_pct * 100:.0f}%)"
        rationale_parts.append(f"Rebalance: {reb_desc}")

    return hypo_text, " | ".join(rationale_parts)


def _execute_prepared_backtest(config: BacktestConfig):
    """Shared deterministic backtest execution for Studio and External-Agent endpoints."""
    prepared = _prepare_backtest_config(config)
    daily_records, closed_trades, metrics = execute_backtest_with_metrics(prepared)
    trades_summary = [_serialize_trade_summary(t) for t in closed_trades] if daily_records else []
    return prepared, daily_records, closed_trades, metrics, trades_summary


@app.post("/api/backtest/run")
def run_backtest(config: BacktestConfig):
    try:
        config, daily_records, closed_trades, metrics, trades_summary = _execute_prepared_backtest(config)
        if not daily_records:
            return {"status": "EMPTY", "message": "No trading days found", "metrics": {}}

        # Track manual run in ExperimentStore so it permanently appears in the Leaderboard without duplicate entries
        # Skip persisting broken or 0-trade runs so they do not pollute the Leaderboard
        manual_trades_count = int(metrics.get("total_trades", len(closed_trades)) or 0)
        if manual_trades_count > 0 and "error" not in metrics:
            try:
                session_id = "studio_manual"
                store.create_session("Studio Manual Runs", session_id=session_id)

                config_dict = config.model_dump()
                cfg_hash = compute_config_hash(config_dict)
                existing_run = store.find_run_by_config_hash(cfg_hash)
                run_metrics = _build_run_metrics(metrics, config)

                if existing_run:
                    # Existing run with exact same configuration found:
                    # Refresh its metrics/trades instead of inserting duplicate rows into the database
                    h_id = existing_run["hypothesis_id"]
                    run_id = existing_run["run_id"]
                    store.update_run_result(
                        run_id=run_id,
                        metrics=run_metrics,
                        closed_trades=closed_trades
                    )
                    metrics["hypothesis_id"] = h_id
                    metrics["run_id"] = run_id
                else:
                    h_id = f"studio_{cfg_hash}"
                    hypo_text, default_rationale = _build_default_hypothesis_summary(config)
                    store.save_hypothesis(
                        session_id=session_id,
                        hypothesis_text=hypo_text,
                        rationale=default_rationale,
                        hypo_id=h_id
                    )
                    run_id = store.save_run_result(
                        hypothesis_id=h_id,
                        config_dict=config_dict,
                        policy_code=config.policy_code,
                        metrics=run_metrics,
                        closed_trades=closed_trades,
                        config_hash=cfg_hash
                    )
                    metrics["hypothesis_id"] = h_id
                    metrics["run_id"] = run_id

                if run_id and daily_records:
                    cache_run_regime_from_backtest(store, run_id, daily_records, metrics.get("benchmark"))
            except Exception as e:
                logger.warning(f"Could not persist manual run to experiment store: {e}")

        try:
            store.save_latest_studio_backtest(
                config_dict=config.model_dump(),
                metrics=metrics,
                daily_records=daily_records,
                trades=trades_summary,
            )
        except Exception as e:
            logger.warning(f"Could not persist latest studio backtest: {e}")

        return {
            "status": "SUCCESS",
            "metrics": metrics,
            "daily_records": daily_records,
            "trades": trades_summary
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/backtest/latest")
def get_latest_backtest():
    """Return the most recent manual Studio backtest config and full result."""
    latest = store.get_latest_studio_backtest()
    if latest is None:
        return {
            "status": "EMPTY",
            "config": None,
            "metrics": None,
            "daily_records": [],
            "trades": [],
            "updated_at": None,
        }
    return latest


@app.post("/api/backtest/stress-test")
def run_backtest_stress_test(config: BacktestConfig):
    """Runs ShockStressTester (2018 Volmageddon, 2020 COVID, 2022 Bear Market) on demand."""
    try:
        config = _prepare_backtest_config(config)
        results = stress_tester.evaluate_strategy(config)

        cfg_hash = compute_config_hash(config.model_dump())
        matched_run_id = None
        try:
            existing_run = store.find_run_by_config_hash(cfg_hash)
            if existing_run and existing_run.get("run_id"):
                matched_run_id = existing_run["run_id"]
                store.save_shock_stress_results(matched_run_id, results)
        except Exception as e:
            logger.warning(f"Could not persist on-demand stress test results: {e}")

        return {
            "status": "SUCCESS",
            "config_hash": cfg_hash,
            "run_id": matched_run_id,
            "results": results,
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

def _get_saved_strategies_paths() -> List[str]:
    return [
        os.path.join(os.getenv("DATA_DIR", "/app/data"), "saved_strategies.json"),
        os.path.join(REPO_ROOT, "saved_strategies.json"),
        "saved_strategies.json",
    ]


def _load_saved_strategies_file() -> Dict[str, Any]:
    for p in _get_saved_strategies_paths():
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.warning(f"Error reading {p}: {e}")
    return {}


def _save_saved_strategies_file(strategies: Dict[str, Any]):
    target = None
    for p in _get_saved_strategies_paths():
        parent = os.path.dirname(os.path.abspath(p))
        if os.path.exists(parent) and os.access(parent, os.W_OK):
            target = p
            break
    if not target:
        target = os.path.join(REPO_ROOT, "saved_strategies.json")
    with open(target, "w", encoding="utf-8") as f:
        json.dump(strategies, f, indent=2, default=str)

@app.get("/api/strategies/saved")
def get_saved_strategies():
    return _load_saved_strategies_file()

class SaveStrategyRequest(BaseModel):
    name: str
    config: Dict[str, Any]

@app.post("/api/strategies/saved")
def save_strategy_endpoint(req: SaveStrategyRequest):
    strats = _load_saved_strategies_file()
    strats[req.name] = req.config
    _save_saved_strategies_file(strats)
    return {"status": "SUCCESS", "message": f"Strategy '{req.name}' saved.", "strategies": strats}

@app.delete("/api/strategies/saved/{name}")
def delete_strategy_endpoint(name: str):
    strats = _load_saved_strategies_file()
    if name in strats:
        del strats[name]
        _save_saved_strategies_file(strats)
        return {"status": "SUCCESS", "message": f"Strategy '{name}' deleted.", "strategies": strats}
    raise HTTPException(status_code=404, detail=f"Strategy '{name}' not found.")

@app.post("/api/policies/validate")
def validate_policy(req: PolicyValidationRequest):
    is_valid, msg, _ = PreFlightValidator.validate(req.policy_code)
    return {"valid": is_valid, "message": msg}

@app.post("/api/agent/discuss")
def discuss_strategy(req: DiscussRequest):
    result = orchestrator.discuss_strategy(
        user_message=req.user_message,
        current_config=req.current_config,
        chat_history=req.chat_history,
        exp_store=store
    )
    return result

@app.get("/api/experiments/top")
def get_top_experiments(
    metric: str = "sharpe_ratio",
    limit: int = 50,
    source: Optional[str] = "all",
    best_only: bool = False,
    strategy: Optional[str] = "all",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    min_days: Optional[int] = 0
):
    rows = store.get_top_hypotheses(
        metric=metric,
        limit=limit,
        source=source,
        best_only=best_only,
        strategy=strategy,
        start_date=start_date,
        end_date=end_date,
        min_days=min_days
    )
    for r in rows:
        if "config_json" in r and isinstance(r["config_json"], str):
            try:
                r["config"] = json.loads(r["config_json"])
                _hydrate_sub_strategies(r["config"])
            except Exception:
                r["config"] = {}
    return rows


class LeaderboardRegimeRequest(BaseModel):
    run_ids: List[int] = Field(default_factory=list)


@app.post("/api/leaderboard/regime-analysis")
async def get_leaderboard_regime_analysis(req: LeaderboardRegimeRequest):
    """
    Returns cached regime_summary (VIX + SMA200 + active days) for the requested run_ids.
    If a legacy run is not yet cached, calculates it once in the background and caches it.
    """
    clean_ids = []
    for rid in req.run_ids:
        try:
            r_int = int(rid)
            if r_int not in clean_ids:
                clean_ids.append(r_int)
        except Exception:
            continue
    clean_ids = clean_ids[:20]

    def _compute_batch():
        out: Dict[str, Any] = {}
        for rid in clean_ids:
            out[str(rid)] = ensure_run_regime_cached(store, rid, include_series=False)
        return out

    regimes = await asyncio.to_thread(_compute_batch)
    return {"regimes": regimes}


class LeaderboardChatRequest(BaseModel):
    message: str
    chat_history: List[Dict[str, str]] = Field(default_factory=list)
    filters: Dict[str, Any] = Field(default_factory=dict)
    visible_run_ids: List[int] = Field(default_factory=list)
    selected_run_ids: List[int] = Field(default_factory=list)


@app.post("/api/leaderboard/chat")
async def post_leaderboard_chat(req: LeaderboardChatRequest):
    """
    Context-aware Leaderboard Chat:
    - When selected_run_ids (>= 2) are provided, focuses on comparing those marked runs.
    - Otherwise, reasons over the currently filtered visible_run_ids & active filters.
    """
    user_msg = (req.message or "").strip()
    if not user_msg:
        raise HTTPException(status_code=400, detail="Nachricht darf nicht leer sein.")

    def _load_runs_by_ids(id_list: List[int]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for rid in id_list:
            try:
                details = store.get_run_details(int(rid))
                if not details:
                    continue
                if "config_json" in details and isinstance(details["config_json"], str):
                    try:
                        details["config"] = json.loads(details["config_json"])
                        _hydrate_sub_strategies(details["config"])
                    except Exception:
                        details["config"] = {}
                reg = store.get_run_regime_cache(int(rid), include_series=False)
                if reg and reg.get("regime_summary"):
                    details["regime_summary"] = reg["regime_summary"]
                out.append(details)
            except Exception:
                continue
        return out

    selected_runs = await asyncio.to_thread(_load_runs_by_ids, req.selected_run_ids[:15])
    if len(selected_runs) >= 2:
        visible_runs = []
    else:
        if req.visible_run_ids:
            visible_runs = await asyncio.to_thread(_load_runs_by_ids, req.visible_run_ids[:20])
        else:
            f = req.filters or {}
            visible_runs = await asyncio.to_thread(
                get_top_experiments,
                metric="sharpe_ratio",
                limit=int(f.get("limit") or 20),
                source=f.get("source") or "all",
                best_only=bool(f.get("best_only")),
                strategy=f.get("strategy") or "all",
                start_date=f.get("start_date") or None,
                end_date=f.get("end_date") or None,
                min_days=int(f.get("min_days") or 0),
            )

    res = await asyncio.to_thread(
        orchestrator.discuss_leaderboard,
        user_message=user_msg,
        active_filters=req.filters,
        visible_runs=visible_runs,
        selected_runs=selected_runs,
        chat_history=req.chat_history,
        exp_store=store,
    )
    return {
        "reply": res.get("reply") or "Keine Antwort erhalten.",
        "api_error": res.get("api_error"),
        "mode": "comparison" if len(selected_runs) >= 2 else "filtered",
        "selected_count": len(selected_runs),
    }


# ---------------------------------------------------------------------------
# Knowledge Base (LLM-Wiki) Endpoints
# ---------------------------------------------------------------------------

class UpsertHypothesisRequest(BaseModel):
    entry_id: Optional[str] = None
    strategy: str = "naked_put"
    title: str
    primary_domain: str = "00_strategy_general"
    secondary_domains: List[str] = Field(default_factory=list)
    related_strategies: List[str] = Field(default_factory=list)
    supporting_runs: List[int] = Field(default_factory=list)
    contradicting_runs: List[int] = Field(default_factory=list)
    tested_scope: str = ""
    key_finding: str = ""
    failure_reason: Optional[str] = None
    untested_blindspots: List[str] = Field(default_factory=list)
    open_questions: List[str] = Field(default_factory=list)
    body: str = ""
    replace_fields: bool = False


class UpsertInsightRequest(BaseModel):
    entry_id: Optional[str] = None
    strategy: str = "naked_put"
    title: str
    derived_from: List[str]
    primary_domain: str = "00_strategy_general"
    secondary_domains: List[str] = Field(default_factory=list)
    related_strategies: List[str] = Field(default_factory=list)
    insight_type: str = "RULE"
    supporting_runs_count: int = 0
    tested_scope: str = ""
    boundary_conditions: str = ""
    body: str = ""
    replace_fields: bool = False


@app.get("/api/knowledge")
def get_knowledge_base(
    strategy: Optional[str] = "all",
    domain: Optional[str] = "all",
    category: Optional[str] = "all",
    bucket: Optional[str] = "all",
    query: Optional[str] = None,
    include_global: bool = True
):
    entries = kb_store.search_entries(
        strategy=strategy,
        domain=domain,
        category=category,
        bucket=bucket,
        query=query,
        include_global=include_global
    )
    # Strip abs_path from response
    clean_entries = []
    for e in entries:
        item = {k: v for k, v in e.items() if k != "abs_path"}
        item["strategy_label"] = get_strategy_label(item.get("strategy", "custom"))
        clean_entries.append(item)

    domain_index_md = ""
    if strategy and strategy != "all" and domain and domain != "all":
        cat_for_idx = "insights" if category == "insights" else "hypotheses"
        domain_index_md = kb_store.get_domain_index_markdown(strategy, domain, cat_for_idx)

    return {
        "entries": clean_entries,
        "strategies": [{"slug": k, "label": v} for k, v in STRATEGY_ARCHETYPES.items()],
        "domains": [{"slug": slug, "label": label} for slug, label in KNOWLEDGE_DOMAINS],
        "domain_index_markdown": domain_index_md,
    }


@app.get("/api/knowledge/entry/{entry_id}")
def get_knowledge_entry_detail(entry_id: str, strategy: Optional[str] = None):
    entry = kb_store.read_entry(entry_id=entry_id, strategy=strategy)
    if not entry:
        raise HTTPException(status_code=404, detail=f"Knowledge entry '{entry_id}' not found.")
    clean = {k: v for k, v in entry.items() if k != "abs_path"}
    clean["strategy_label"] = get_strategy_label(clean.get("strategy", "custom"))
    clean["domain_index_markdown"] = kb_store.get_domain_index_markdown(
        clean["strategy"],
        clean["primary_domain"],
        clean["category"]
    )
    return clean


@app.post("/api/knowledge/hypothesis")
def create_or_update_kb_hypothesis(req: UpsertHypothesisRequest):
    try:
        res = kb_store.upsert_hypothesis(**req.model_dump())
        res["strategy_label"] = get_strategy_label(res.get("strategy", "custom"))
        res["domain_index_markdown"] = kb_store.get_domain_index_markdown(
            res["strategy"], res["primary_domain"], "hypotheses"
        )
        return {"status": "SUCCESS", "entry": res}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/knowledge/insight")
def create_or_update_kb_insight(req: UpsertInsightRequest):
    try:
        res = kb_store.upsert_insight(**req.model_dump())
        res["strategy_label"] = get_strategy_label(res.get("strategy", "custom"))
        res["domain_index_markdown"] = kb_store.get_domain_index_markdown(
            res["strategy"], res["primary_domain"], "insights"
        )
        return {"status": "SUCCESS", "entry": res}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/api/knowledge/entry/{entry_id}")
def delete_kb_entry(entry_id: str):
    deleted = kb_store.delete_entry(entry_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Knowledge entry '{entry_id}' not found.")
    return {"status": "DELETED", "id": entry_id.strip().upper()}

@app.post("/api/experiments/mark-best/{run_id}")
def mark_experiment_best(run_id: int):
    with store._get_connection() as conn:
        row = conn.execute("""
            SELECT h.session_id FROM hypotheses h
            JOIN run_metrics r ON h.id = r.hypothesis_id
            WHERE r.id = ?
        """, (run_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Run not found")
        sess_id = row["session_id"]
    store.mark_best_run(sess_id, run_id)
    return {"status": "SUCCESS", "run_id": run_id, "session_id": sess_id}

@app.get("/api/experiments/lineage/{hypothesis_id}")
def get_lineage(hypothesis_id: str):
    return store.get_hypothesis_lineage(hypothesis_id)


class CreateExperimentSessionRequest(BaseModel):
    goal_prompt: str
    model: str = "external-agent"
    session_id: Optional[str] = None


class FinalizeExperimentSessionRequest(BaseModel):
    verified_best_run_id: Optional[int] = None
    review_summary: str = ""
    status: str = "COMPLETED"
    heuristic_overridden: bool = False


class ExternalExperimentRunRequest(BaseModel):
    config: BacktestConfig
    session_id: Optional[str] = None
    hypothesis_text: Optional[str] = None
    rationale: str = ""
    kb_hypothesis_id: Optional[str] = None
    parent_hypothesis_id: Optional[str] = None
    generation: int = 0
    mark_best: bool = False
    run_shock_tests: bool = False
    include_daily_records: bool = False
    include_trades: bool = True


@app.post("/api/experiments/sessions")
def create_external_experiment_session(req: CreateExperimentSessionRequest):
    goal = (req.goal_prompt or "").strip()
    if not goal:
        raise HTTPException(status_code=400, detail="goal_prompt darf nicht leer sein.")
    raw_sid = (req.session_id or "").strip()
    if raw_sid:
        sid = raw_sid if raw_sid.startswith("ext_") else f"ext_{raw_sid}"
    else:
        sid = f"ext_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:19]}"
    created_id = store.create_session(goal_prompt=goal, model=req.model or "external-agent", session_id=sid)
    return {"status": "SUCCESS", "session_id": created_id, "session": store.get_session(created_id)}


@app.post("/api/experiments/sessions/{session_id}/finalize")
def finalize_external_experiment_session(session_id: str, req: FinalizeExperimentSessionRequest):
    sess = store.get_session(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    review_payload = req.review_summary
    if isinstance(review_payload, str) and review_payload.strip():
        try:
            json.loads(review_payload)
        except Exception:
            review_payload = json.dumps({"summary": review_payload.strip()})
    store.update_session_review(
        session_id=session_id,
        verified_best_run_id=req.verified_best_run_id,
        review_summary=review_payload or "",
        heuristic_overridden=req.heuristic_overridden,
    )
    if req.verified_best_run_id is not None:
        store.mark_best_run(session_id, req.verified_best_run_id)
    store.update_session_status(session_id, req.status or "COMPLETED")
    return {"status": "SUCCESS", "session": store.get_session(session_id)}


@app.post("/api/experiments/run")
def run_external_experiment(req: ExternalExperimentRunRequest):
    """Dedicated external-agent run endpoint reusing the deterministic backtest engine."""
    try:
        config, daily_records, closed_trades, metrics, trades_summary = _execute_prepared_backtest(req.config)
        if not daily_records:
            return {"status": "EMPTY", "message": "No trading days found", "metrics": {}}

        trades_count = int(metrics.get("total_trades", len(closed_trades)) or 0)
        if trades_count <= 0 or "error" in metrics:
            return {
                "status": "EMPTY",
                "message": metrics.get("error") or "0 trades executed; run not persisted.",
                "metrics": metrics,
            }

        raw_sid = (req.session_id or "").strip()
        if raw_sid:
            session_id = raw_sid if raw_sid.startswith("ext_") else f"ext_{raw_sid}"
        else:
            session_id = "ext_adhoc"
        store.create_session(
            goal_prompt=req.hypothesis_text or "External Agent Ad-hoc Runs",
            model="external-agent",
            session_id=session_id,
        )

        config_dict = config.model_dump()
        cfg_hash = compute_config_hash(config_dict)
        run_metrics = _build_run_metrics(metrics, config)

        default_hypo, default_rationale = _build_default_hypothesis_summary(config)
        hypo_text = (req.hypothesis_text or "").strip() or default_hypo
        rationale = (req.rationale or "").strip() or default_rationale

        h_id = store.save_hypothesis(
            session_id=session_id,
            hypothesis_text=hypo_text,
            rationale=rationale,
            parent_id=req.parent_hypothesis_id,
            generation=req.generation,
            kb_hypothesis_id=req.kb_hypothesis_id,
        )

        shock_results: List[Dict[str, Any]] = []
        if req.run_shock_tests:
            shock_results = stress_tester.evaluate_strategy(config)

        run_id = store.save_run_result(
            hypothesis_id=h_id,
            config_dict=config_dict,
            policy_code=config.policy_code,
            metrics=run_metrics,
            closed_trades=closed_trades,
            shock_results=shock_results or None,
            config_hash=cfg_hash,
        )
        if req.mark_best and run_id:
            store.mark_best_run(session_id, run_id)
        if run_id and daily_records:
            cache_run_regime_from_backtest(store, run_id, daily_records, metrics.get("benchmark"))

        metrics["hypothesis_id"] = h_id
        metrics["run_id"] = run_id

        response: Dict[str, Any] = {
            "status": "SUCCESS",
            "session_id": session_id,
            "hypothesis_id": h_id,
            "run_id": run_id,
            "kb_hypothesis_id": req.kb_hypothesis_id,
            "metrics": metrics,
            "shock_results": shock_results,
        }
        if req.include_trades:
            response["trades"] = trades_summary
        if req.include_daily_records:
            response["daily_records"] = daily_records
        return response
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/experiments/{run_id}")
def get_experiment_run_detail(run_id: int, include_regime_series: bool = False):
    details = store.get_run_details(run_id)
    if not details:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    if "config_json" in details and isinstance(details["config_json"], str):
        try:
            details["config"] = json.loads(details["config_json"])
            _hydrate_sub_strategies(details["config"])
        except Exception:
            details["config"] = {}
    trades = store.get_run_trade_summaries(run_id)
    regime_cache = store.get_run_regime_cache(run_id, include_series=include_regime_series)
    return {
        "run_id": run_id,
        "details": details,
        "trades": trades,
        "regime_cache": regime_cache,
    }

@app.delete("/api/experiments/{run_id}")
def delete_experiment_run(run_id: int):
    deleted = store.delete_run(run_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return {"status": "DELETED", "run_id": run_id}

@app.post("/api/experiments/prune-zero-trades")
def prune_zero_trade_experiments():
    result = store.prune_zero_trade_runs()
    return {"status": "SUCCESS", **result}

@app.post("/api/experiments/recheck-corrupt-runs")
def recheck_corrupt_runs(
    dry_run: bool = True,
    action: str = "recalculate",
    min_return_pct: float = 1000.0,
    limit: int = 0,
    run_ids: Optional[str] = None,
):
    """
    Scan stored runs for 2024-12-24 entries or extreme single-trade return outliers,
    and optionally recalculate them in-place with the fixed engine or delete them.
    """
    if action not in ("recalculate", "delete"):
        raise HTTPException(status_code=400, detail="action must be 'recalculate' or 'delete'")

    affected = store.find_corrupt_pricing_runs(min_return_pct=min_return_pct)
    if run_ids:
        try:
            wanted = {int(x.strip()) for x in run_ids.split(",") if x.strip()}
        except ValueError:
            raise HTTPException(status_code=400, detail="run_ids must be a comma-separated list of integers")
        affected = [r for r in affected if r["run_id"] in wanted]
    total_affected = len(affected)
    if limit and limit > 0:
        affected = affected[:limit]

    summary = [
        {
            "run_id": r["run_id"],
            "session_id": r["session_id"],
            "hypothesis_text": r["hypothesis_text"],
            "old_cagr": r["cagr"],
            "old_total_return_pct": r["total_return_pct"],
            "old_total_trades": r["total_trades"],
            "suspicious_trades": r["suspicious_trades"],
        }
        for r in affected
    ]

    if dry_run:
        return {
            "status": "DRY_RUN",
            "affected_count": total_affected,
            "returned_count": len(summary),
            "affected_runs": summary,
        }

    if action == "delete":
        deleted_ids = [r["run_id"] for r in affected if store.delete_run(r["run_id"])]
        return {
            "status": "DELETED",
            "deleted_count": len(deleted_ids),
            "deleted_run_ids": deleted_ids,
        }

    recalculated = []
    skipped = []
    for r in affected:
        run_id = r["run_id"]
        raw_cfg = r.get("config_json")
        if not raw_cfg:
            skipped.append({"run_id": run_id, "reason": "Missing config_json"})
            continue
        try:
            cfg_dict = json.loads(raw_cfg) if isinstance(raw_cfg, str) else raw_cfg
            cfg = _prepare_backtest_config(BacktestConfig(**cfg_dict))
            daily_records, closed_trades, metrics = execute_backtest_with_metrics(cfg)
            run_metrics = {
                **metrics,
                "start_date": metrics.get("start_date") or str(cfg.start_date),
                "end_date": metrics.get("end_date") or str(cfg.end_date),
                "ending_equity": metrics.get("ending_equity", metrics.get("final_equity", 0.0)),
                "win_rate": metrics.get("win_rate", (metrics.get("win_rate_pct", 0.0) / 100.0) if "win_rate_pct" in metrics else 0.0),
            }
            store.update_run_result(run_id=run_id, metrics=run_metrics, closed_trades=closed_trades)
            if daily_records:
                try:
                    cache_run_regime_from_backtest(store, run_id, daily_records, metrics.get("benchmark"))
                except Exception as cache_err:
                    logger.debug(f"Could not refresh regime cache for recalculated run {run_id}: {cache_err}")
            recalculated.append({
                "run_id": run_id,
                "old_cagr": r["cagr"],
                "new_cagr": metrics.get("cagr", metrics.get("annualized_return_pct")),
                "old_total_return_pct": r["total_return_pct"],
                "new_total_return_pct": metrics.get("total_return_pct"),
                "old_total_trades": r["total_trades"],
                "new_total_trades": metrics.get("total_trades", len(closed_trades)),
            })
        except Exception as e:
            logger.error(f"Failed to recalculate run {run_id}: {e}")
            skipped.append({"run_id": run_id, "reason": str(e)})

    return {
        "status": "RECALCULATED",
        "recalculated_count": len(recalculated),
        "recalculated": recalculated,
        "skipped": skipped,
    }

# ---------------------------------------------------------------------------
# Historical Data Management & ThetaData Merge Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/data/status")
def get_data_status(symbol: str = "SPX"):
    try:
        return data_service.get_status(symbol)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/data/chain")
def get_data_chain(
    quote_date: str,
    symbol: str = "SPX",
    expire_date: Optional[str] = None,
    option_type: Optional[str] = None,
    min_strike: Optional[float] = None,
    max_strike: Optional[float] = None,
    limit: int = 200,
):
    try:
        return data_service.get_option_chain(
            quote_date=quote_date,
            symbol=symbol,
            expire_date=expire_date,
            option_type=option_type,
            min_strike=min_strike,
            max_strike=max_strike,
            limit=limit,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error reading option chain for {symbol} on {quote_date}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/data/download-index")
def download_index_data(symbol: str = "SPX", start_date: str = "2010-01-01"):
    try:
        return data_service.download_index_from_yahoo(symbol=symbol, start_date=start_date)
    except Exception as e:
        logger.error(f"Error downloading index data for {symbol}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/data/upload")
async def upload_parquet_files(
    files: List[UploadFile] = File(...),
    symbol: str = Form("SPX"),
    auto_extract_index: bool = Form(True),
    data_type: str = Form("AUTO"),
    clean_overwrite: bool = Form(False)
):
    try:
        results = []
        total_rows = 0
        all_years = set()

        for file in files:
            filename = file.filename or "unknown.parquet"
            # Read into temporary file
            suffix = os.path.splitext(filename)[1] or ".parquet"
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                while chunk := await file.read(1024 * 1024):
                    tmp.write(chunk)
                tmp_path = tmp.name

            try:
                res = await asyncio.to_thread(
                    data_service.process_and_merge_parquet,
                    file_source=tmp_path,
                    original_filename=filename,
                    symbol=symbol,
                    auto_extract_index=auto_extract_index,
                    data_type=data_type,
                    clean_overwrite=clean_overwrite
                )
                results.append(res)
                total_rows += res.get("rows_uploaded", res.get("rows_processed", 0))
                for y in res.get("years_affected", []):
                    all_years.add(y)
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

        return {
            "status": "SUCCESS",
            "files_processed": len(files),
            "data_type_requested": data_type,
            "clean_overwrite": clean_overwrite,
            "total_rows_uploaded": total_rows,
            "years_affected": sorted(list(all_years)),
            "details": results
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/api/data/file")
def delete_parquet_file_endpoint(symbol: str = "SPX", filename: str = Query(...)):
    try:
        return data_service.delete_parquet_file(symbol=symbol, filename=filename)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/data/prune-mock")
def prune_mock_days_endpoint(symbol: str = "SPX", min_contracts: int = 100):
    try:
        return data_service.prune_incomplete_days(symbol=symbol, min_contracts=min_contracts)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/data/sync-thetadata")
def sync_thetadata_endpoint(req: ThetaDataSyncRequest):
    try:
        return data_service.sync_thetadata(
            symbol=req.symbol,
            start_date=req.start_date,
            end_date=req.end_date,
            mock=req.mock,
            sync_target=req.sync_target
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/data/extract-index")
def extract_index_endpoint(req: ExtractIndexRequest):
    try:
        return data_service.extract_underlying_index(symbol=req.symbol)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# WebSockets: Realtime Agent Streaming & Autonomous Sweep
# ---------------------------------------------------------------------------

@app.websocket("/ws/agent/chat")
async def websocket_chat(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            data_raw = await websocket.receive_text()
            data = json.loads(data_raw)
            user_msg = data.get("user_message", "")
            cfg = data.get("current_config", {})
            history = data.get("chat_history", [])

            # Run in thread pool to not block asyncio event loop
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(
                None,
                lambda: orchestrator.discuss_strategy(user_msg, cfg, history, exp_store=store)
            )
            await websocket.send_json(res)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        await websocket.send_json({"error": str(e)})

def _format_sweep_status_text(event: Dict[str, Any]) -> str:
    st = event.get("status", "")
    if st == "BASELINE_RUN":
        return "Führe Benchmark der Ausgangs-Strategie aus..."
    if st == "BASELINE_COMPLETED":
        sharpe = event.get("sharpe")
        sharpe_str = f"{sharpe:.2f}" if isinstance(sharpe, (int, float)) else "0.00"
        return f"Ausgangs-Benchmark abgeschlossen (Sharpe: {sharpe_str})! Starte Mutation..."
    if st == "REVIEWING":
        return "Phase 4: Agent führt Session-Review & Heuristik-Gegenprüfung durch..."
    if st == "FINISHED":
        return "Forschungszyklus erfolgreich abgeschlossen!"
    if st == "CANCELLED":
        return "Forschung vom Benutzer gestoppt."
    iteration = event.get("iteration", "")
    hypothesis = event.get("hypothesis")
    hypo_part = f" - {hypothesis}" if hypothesis else ""
    return f"Gen {iteration}: {st}{hypo_part}".strip()


class ResearchSweepRequest(BaseModel):
    goal_prompt: str = "Maximize Sharpe Ratio"
    base_config: Dict[str, Any] = Field(default_factory=dict)
    max_iterations: int = 3
    include_baseline: bool = True
    focus_areas: List[str] = Field(default_factory=lambda: ["deltas", "dte", "exit_rules"])


class ContinueSweepRequest(BaseModel):
    session_id: Optional[str] = None
    additional_iterations: int = 3
    follow_up_goal: Optional[str] = None
    focus_areas: Optional[List[str]] = None


class LabChatRequest(BaseModel):
    message: str


class LabRunManager:
    """Manages background autonomous research sweeps decoupled from client connections."""

    def __init__(self):
        self._lock = threading.Lock()
        self._current_job: Optional[Dict[str, Any]] = None
        self._cancel_event: Optional[threading.Event] = None
        self._thread: Optional[threading.Thread] = None
        self._subscribers: set[asyncio.Queue] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    def _broadcast(self, msg: Dict[str, Any]):
        loop = self._loop
        if not loop or loop.is_closed():
            return
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, msg)
            except Exception:
                pass

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        with self._lock:
            self._subscribers.discard(q)

    def start_sweep(self, req: Dict[str, Any], loop: asyncio.AbstractEventLoop) -> Dict[str, Any]:
        goal = req.get("goal_prompt", "Maximize Sharpe Ratio")
        base_cfg = req.get("base_config", {})
        max_iters = min(max(int(req.get("max_iterations", 3)), 1), 20)
        include_baseline = bool(req.get("include_baseline", True))
        focus_areas = req.get("focus_areas") or ["deltas", "dte", "exit_rules"]

        with self._lock:
            if self._current_job and self._current_job.get("status") == "RUNNING":
                raise HTTPException(
                    status_code=409,
                    detail=f"Ein Forschungs-Run ({self._current_job['session_id']}) läuft bereits im Hintergrund."
                )
            self._loop = loop
            s_id = store.create_session(goal, model=orchestrator.model)
            cancel_event = threading.Event()
            self._cancel_event = cancel_event
            self._current_job = {
                "session_id": s_id,
                "status": "RUNNING",
                "status_text": "Hintergrund-Forschung gestartet...",
                "goal_prompt": goal,
                "max_iterations": max_iters,
                "include_baseline": include_baseline,
                "focus_areas": list(focus_areas),
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": None,
                "logs": [],
                "results": [],
                "chat_messages": [],
                "error": None,
            }
            snapshot = copy.deepcopy(self._current_job)

        thread = threading.Thread(
            target=self._execute_sweep_sync,
            kwargs={
                "session_id": s_id,
                "goal": goal,
                "base_cfg": base_cfg,
                "max_iters": max_iters,
                "include_baseline": include_baseline,
                "focus_areas": focus_areas,
                "cancel_event": cancel_event,
                "existing_results": None,
            },
            daemon=True,
        )
        self._thread = thread
        thread.start()
        return snapshot

    def continue_sweep(self, req: Dict[str, Any], loop: asyncio.AbstractEventLoop) -> Dict[str, Any]:
        target_session_id = req.get("session_id")
        additional_iters = min(max(int(req.get("additional_iterations", 3)), 1), 20)
        follow_up = (req.get("follow_up_goal") or "").strip()
        req_focus = req.get("focus_areas")

        with self._lock:
            if self._current_job and self._current_job.get("status") == "RUNNING":
                raise HTTPException(
                    status_code=409,
                    detail=f"Ein Forschungs-Run ({self._current_job['session_id']}) läuft bereits im Hintergrund."
                )

        existing_snap = self.get_session_snapshot(target_session_id)
        if not existing_snap or not existing_snap.get("session_id"):
            raise HTTPException(status_code=404, detail="Keine bestehende Labor-Session zum Fortsetzen gefunden.")

        s_id = existing_snap["session_id"]
        existing_results = copy.deepcopy(existing_snap.get("results") or [])
        base_goal = existing_snap.get("goal_prompt") or "Maximize Sharpe Ratio"
        if follow_up:
            goal = f"{base_goal}\n[Weiterforschen-Fokus]: {follow_up}"
            try:
                store.update_session_goal(s_id, goal)
            except Exception:
                pass
        else:
            goal = base_goal

        focus_areas = list(req_focus) if req_focus else list(existing_snap.get("focus_areas") or ["deltas", "dte", "exit_rules"])

        # Pick best existing config (or last run's config) as anchor
        base_cfg: Dict[str, Any] = {}
        best_r = None
        for r in existing_results:
            if r.get("is_best_in_session") and isinstance(r.get("config"), dict) and r["config"]:
                best_r = r
                break
            if isinstance(r.get("config"), dict) and r["config"]:
                if best_r is None or float(r.get("sharpe_ratio") or -999.0) > float(best_r.get("sharpe_ratio") or -999.0):
                    best_r = r
        if best_r and isinstance(best_r.get("config"), dict):
            base_cfg = copy.deepcopy(best_r["config"])

        try:
            store.update_session_status(s_id, "RUNNING")
        except Exception:
            pass

        with self._lock:
            self._loop = loop
            cancel_event = threading.Event()
            self._cancel_event = cancel_event
            existing_logs = list(existing_snap.get("logs") or [])
            existing_logs.append({
                "iteration": max((int(r.get("iteration") or 0) for r in existing_results), default=0),
                "status": "CONTINUE_SWEEP",
                "hypothesis": f"Setze Forschung fort (+{additional_iters} Generationen){': ' + follow_up if follow_up else ''}",
            })
            self._current_job = {
                "session_id": s_id,
                "status": "RUNNING",
                "status_text": f"Forschung wird fortgesetzt (+{additional_iters} Generationen)...",
                "goal_prompt": goal,
                "max_iterations": additional_iters,
                "include_baseline": False,
                "focus_areas": focus_areas,
                "started_at": existing_snap.get("started_at") or datetime.now(timezone.utc).isoformat(),
                "finished_at": None,
                "logs": existing_logs,
                "results": existing_results,
                "chat_messages": store.get_lab_chat_messages(s_id),
                "error": None,
            }
            snapshot = copy.deepcopy(self._current_job)

        thread = threading.Thread(
            target=self._execute_sweep_sync,
            kwargs={
                "session_id": s_id,
                "goal": goal,
                "base_cfg": base_cfg,
                "max_iters": additional_iters,
                "include_baseline": False,
                "focus_areas": focus_areas,
                "cancel_event": cancel_event,
                "existing_results": existing_results,
            },
            daemon=True,
        )
        self._thread = thread
        thread.start()
        return snapshot

    def _execute_sweep_sync(
        self,
        session_id: str,
        goal: str,
        base_cfg: Dict[str, Any],
        max_iters: int,
        include_baseline: bool,
        focus_areas: List[str],
        cancel_event: threading.Event,
        existing_results: Optional[List[Dict[str, Any]]] = None,
    ):
        def on_progress(event: Dict[str, Any]):
            res_item = None
            if event.get("status") == "ITERATION_RESULT" and "result" in event:
                res_item = event["result"]
            elif event.get("status") in ("BASELINE_COMPLETED", "ITERATION_COMPLETED") and "summary" in event:
                res_item = event["summary"]

            if res_item is not None:
                with self._lock:
                    if self._current_job and self._current_job.get("session_id") == session_id:
                        existing = self._current_job["results"]
                        run_id = res_item.get("run_id")
                        idx = next(
                            (
                                i for i, r in enumerate(existing)
                                if (run_id is not None and r.get("run_id") == run_id)
                                or (r.get("iteration") == res_item.get("iteration"))
                            ),
                            None,
                        )
                        if idx is not None:
                            existing[idx] = res_item
                        else:
                            existing.append(res_item)

            if event.get("status") != "ITERATION_RESULT":
                compact_event = {k: v for k, v in event.items() if k != "summary"}
                with self._lock:
                    if self._current_job and self._current_job.get("session_id") == session_id:
                        self._current_job["logs"].append(compact_event)
                        self._current_job["status_text"] = _format_sweep_status_text(compact_event)
                self._broadcast({"type": "PROGRESS", "data": event})

        try:
            sweep_kwargs: Dict[str, Any] = {
                "session_id": session_id,
                "goal": goal,
                "base_config_dict": base_cfg,
                "max_iterations": max_iters,
                "store": store,
                "progress_callback": on_progress,
                "include_baseline": include_baseline,
                "focus_areas": focus_areas,
                "cancel_event": cancel_event,
            }
            if existing_results:
                sweep_kwargs["existing_results"] = existing_results
            results = orchestrator.run_autonomous_sweep(**sweep_kwargs)
            finished_at = datetime.now(timezone.utc).isoformat()
            was_cancelled = cancel_event.is_set()
            with self._lock:
                if self._current_job and self._current_job.get("session_id") == session_id:
                    self._current_job["results"] = results
                    self._current_job["finished_at"] = finished_at
                    if was_cancelled:
                        self._current_job["status"] = "CANCELLED"
                        self._current_job["status_text"] = "Forschung vom Benutzer gestoppt."
                    else:
                        self._current_job["status"] = "COMPLETED"
                        self._current_job["status_text"] = "Forschungszyklus erfolgreich abgeschlossen!"
            if was_cancelled:
                self._broadcast({"type": "CANCELLED", "session_id": session_id, "results": results})
            else:
                self._broadcast({"type": "COMPLETED", "session_id": session_id, "results": results})
        except Exception as e:
            logger.exception(f"Background sweep {session_id} failed: {e}")
            try:
                store.update_session_status(session_id, "ERROR")
            except Exception:
                pass
            with self._lock:
                if self._current_job and self._current_job.get("session_id") == session_id:
                    self._current_job["status"] = "ERROR"
                    self._current_job["status_text"] = f"Fehler: {e}"
                    self._current_job["error"] = str(e)
                    self._current_job["finished_at"] = datetime.now(timezone.utc).isoformat()
            self._broadcast({"type": "ERROR", "session_id": session_id, "error": str(e)})

    def stop_sweep(self) -> Dict[str, Any]:
        with self._lock:
            if self._current_job and self._current_job.get("status") == "RUNNING" and self._cancel_event:
                self._cancel_event.set()
                self._current_job["status_text"] = "Forschung wird abgebrochen..."
                return {"stopped": True, "session_id": self._current_job["session_id"]}
        return {"stopped": False, "detail": "Keine aktive Forschung."}

    def get_session_snapshot(self, session_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._current_job is not None and (
                session_id is None or self._current_job.get("session_id") == session_id
            ):
                snap = copy.deepcopy(self._current_job)
                s_id = snap.get("session_id")
                if s_id:
                    snap["chat_messages"] = store.get_lab_chat_messages(s_id)
                return snap

        db_snap = store.get_lab_session_snapshot(session_id)
        if not db_snap:
            return None

        st = db_snap.get("status", "COMPLETED")
        if st == "RUNNING":
            # Server restarted while a previous run was in progress
            try:
                store.update_session_status(db_snap["session_id"], "INTERRUPTED")
            except Exception:
                pass
            db_snap["status"] = "INTERRUPTED"
            db_snap["status_text"] = "Vorheriger Lauf wurde durch Server-Neustart unterbrochen."
        elif st == "COMPLETED":
            db_snap["status_text"] = "Forschungszyklus erfolgreich abgeschlossen!"
        elif st == "CANCELLED":
            db_snap["status_text"] = "Forschung vom Benutzer gestoppt."
        elif st == "ERROR":
            db_snap["status_text"] = "Fehler im letzten Forschungszyklus."
        else:
            db_snap["status_text"] = f"Status: {st}"
        return db_snap

    def get_latest_snapshot(self) -> Optional[Dict[str, Any]]:
        return self.get_session_snapshot(None)


lab_manager = LabRunManager()


@app.post("/api/research/sweep/start")
async def start_research_sweep(req: ResearchSweepRequest):
    loop = asyncio.get_running_loop()
    return lab_manager.start_sweep(req.model_dump(), loop)


@app.post("/api/research/sweep/continue")
async def continue_research_sweep(req: ContinueSweepRequest):
    loop = asyncio.get_running_loop()
    return lab_manager.continue_sweep(req.model_dump(), loop)


@app.get("/api/research/sweep/latest")
async def get_latest_research_sweep():
    snap = lab_manager.get_latest_snapshot()
    if snap is None:
        return {
            "session_id": None,
            "status": "IDLE",
            "status_text": "Bereit",
            "goal_prompt": None,
            "logs": [],
            "results": [],
            "chat_messages": [],
            "error": None,
        }
    return snap


@app.get("/api/research/sweep/{session_id}/chat")
async def get_lab_session_chat(session_id: str):
    return {
        "session_id": session_id,
        "messages": store.get_lab_chat_messages(session_id),
    }


@app.post("/api/research/sweep/{session_id}/chat")
async def post_lab_session_chat(session_id: str, req: LabChatRequest):
    user_msg = (req.message or "").strip()
    if not user_msg:
        raise HTTPException(status_code=400, detail="Nachricht darf nicht leer sein.")
    snap = lab_manager.get_session_snapshot(session_id)
    if not snap or not snap.get("session_id"):
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' nicht gefunden.")

    store.append_lab_chat_message(session_id=session_id, role="user", content=user_msg)
    snap["chat_messages"] = store.get_lab_chat_messages(session_id)

    res = await asyncio.to_thread(
        orchestrator.discuss_lab_session,
        session_id=session_id,
        user_message=user_msg,
        session_snapshot=snap,
        exp_store=store,
    )
    reply_text = res.get("reply") or "Keine Antwort erhalten."
    suggested_follow_up = res.get("suggested_follow_up")
    store.append_lab_chat_message(
        session_id=session_id,
        role="assistant",
        content=reply_text,
        suggested_follow_up=suggested_follow_up,
    )
    return {
        "session_id": session_id,
        "reply": reply_text,
        "suggested_follow_up": suggested_follow_up,
        "api_error": res.get("api_error"),
        "messages": store.get_lab_chat_messages(session_id),
    }


@app.post("/api/research/sweep/stop")
async def stop_research_sweep():
    return lab_manager.stop_sweep()


@app.websocket("/ws/research/sweep")
async def websocket_sweep(websocket: WebSocket):
    await websocket.accept()
    queue = lab_manager.subscribe()
    watch_task = None
    try:
        init_data_raw = await websocket.receive_text()
        req = json.loads(init_data_raw)
        loop = asyncio.get_running_loop()

        if req.get("type") == "CONTINUE":
            try:
                job = lab_manager.continue_sweep(req, loop)
                await websocket.send_json({"type": "SESSION_CONTINUED", "session_id": job["session_id"]})
            except HTTPException as he:
                await websocket.send_json({"type": "ERROR", "error": he.detail})
                return
        elif req.get("type") != "ATTACH":
            try:
                job = lab_manager.start_sweep(req, loop)
                await websocket.send_json({"type": "SESSION_CREATED", "session_id": job["session_id"]})
            except HTTPException as he:
                await websocket.send_json({"type": "ERROR", "error": he.detail})
                return

        async def _watch_client_commands():
            try:
                while True:
                    msg_raw = await websocket.receive_text()
                    try:
                        msg_obj = json.loads(msg_raw)
                        if isinstance(msg_obj, dict) and msg_obj.get("type") in ("STOP", "CANCEL"):
                            lab_manager.stop_sweep()
                            break
                    except Exception:
                        pass
            except WebSocketDisconnect:
                pass
            except Exception:
                pass

        watch_task = asyncio.create_task(_watch_client_commands())

        while True:
            msg = await queue.get()
            await websocket.send_json(msg)
            if msg.get("type") in ("COMPLETED", "CANCELLED", "ERROR"):
                break
    except WebSocketDisconnect:
        # Client disconnected (e.g. tab switch / reload); background sweep continues!
        pass
    except Exception as e:
        try:
            await websocket.send_json({"type": "ERROR", "error": str(e)})
        except Exception:
            pass
    finally:
        lab_manager.unsubscribe(queue)
        if watch_task is not None and not watch_task.done():
            watch_task.cancel()

# ---------------------------------------------------------------------------
# Static SPA Frontend Mounting (for Production Dokploy Deployment)
# ---------------------------------------------------------------------------

frontend_build_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend", "build")
if os.path.exists(frontend_build_path):
    app.mount("/", StaticFiles(directory=frontend_build_path, html=True), name="frontend")
