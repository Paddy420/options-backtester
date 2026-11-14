import os
import json
import asyncio
import logging
import tempfile
import threading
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
            data_service.download_index_from_yahoo("SPX", start_date="2010-01-01")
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
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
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

def _prepare_backtest_config(config: BacktestConfig) -> BacktestConfig:
    """Resolves relative data paths against REPO_ROOT and ensures OHLC index history is synced."""
    idx_path, opt_dir = resolve_relative_data_paths(
        config.index_file_path,
        config.options_dir,
        repo_root=REPO_ROOT,
    )
    if idx_path != config.index_file_path or opt_dir != config.options_dir:
        cfg_dict = config.model_dump()
        cfg_dict["index_file_path"] = idx_path
        cfg_dict["options_dir"] = opt_dir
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
    leg_pnl = 0.0
    if exit_px is not None:
        mult = 100.0 * contracts_int
        leg_pnl = ((exit_px - entry_px) if action == "BUY" else (entry_px - exit_px)) * mult

    return {
        "action": action,
        "option_type": str(getattr(leg, "option_type", "")),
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
        "legs": legs_summary,
    }


@app.post("/api/backtest/run")
def run_backtest(config: BacktestConfig):
    try:
        config = _prepare_backtest_config(config)

        daily_records, closed_trades, metrics = execute_backtest_with_metrics(config)
        if not daily_records:
            return {"status": "EMPTY", "message": "No trading days found", "metrics": {}}

        trades_summary = [_serialize_trade_summary(t) for t in closed_trades]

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

                run_metrics = {
                    **metrics,
                    "start_date": metrics.get("start_date") or str(config.start_date),
                    "end_date": metrics.get("end_date") or str(config.end_date),
                    "ending_equity": metrics.get("ending_equity", metrics.get("final_equity", 0.0)),
                    "win_rate": metrics.get("win_rate", (metrics.get("win_rate_pct", 0.0) / 100.0) if "win_rate_pct" in metrics else 0.0)
                }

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
                    symbol = getattr(config, "symbol", None)
                    if not symbol:
                        parts = [p for p in config.options_dir.replace("\\", "/").split("/") if p and p != "parquet"]
                        symbol = parts[-1].upper() if parts else "SPX"

                    def _format_leg(l):
                        if l.strike_offset is not None:
                            try:
                                offset_val = int(l.strike_offset) if float(l.strike_offset).is_integer() else l.strike_offset
                            except Exception:
                                offset_val = l.strike_offset
                            return f"{l.action} {l.option_type} (Offset {offset_val})"
                        return f"{l.action} {l.option_type} (Delta {l.target_delta})"

                    legs_summary = " / ".join([_format_leg(l) for l in config.legs])
                    hypo_text = f"{symbol} {legs_summary}"
                    rationale_parts = [
                        f"{config.start_date} bis {config.end_date}",
                        f"Sizing: {config.sizing_mode} ({(config.risk_pct*100):.1f}%)",
                        f"Margin: {config.margin_mode} (Max {(config.max_margin_usage_pct*100):.0f}%)"
                    ]
                    if config.entry_filters.custom_entry_rules:
                        rationale_parts.append(f"Entries: {'; '.join(config.entry_filters.custom_entry_rules)}")
                    if config.exit_rules.custom_exit_rules:
                        rationale_parts.append(f"Exits: {'; '.join(config.exit_rules.custom_exit_rules)}")
                    if config.roll_rules:
                        rationale_parts.append(f"Rolls: {'; '.join([f'{r.trigger_event}->{r.roll_action}' for r in config.roll_rules])}")

                    store.save_hypothesis(
                        session_id=session_id,
                        hypothesis_text=hypo_text,
                        rationale=" | ".join(rationale_parts),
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
            except Exception as e:
                logger.warning(f"Could not persist manual run to experiment store: {e}")

        return {
            "status": "SUCCESS",
            "metrics": metrics,
            "daily_records": daily_records,
            "trades": trades_summary
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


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
            except Exception:
                r["config"] = {}
    return rows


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

# ---------------------------------------------------------------------------
# Historical Data Management & ThetaData Merge Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/data/status")
def get_data_status(symbol: str = "SPX"):
    try:
        return data_service.get_status(symbol)
    except Exception as e:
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
                res = data_service.process_and_merge_parquet(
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

@app.websocket("/ws/research/sweep")
async def websocket_sweep(websocket: WebSocket):
    await websocket.accept()
    cancel_event = threading.Event()
    watch_task = None
    heartbeat_task = None
    try:
        init_data_raw = await websocket.receive_text()
        req = json.loads(init_data_raw)
        goal = req.get("goal_prompt", "Maximize Sharpe Ratio")
        base_cfg = req.get("base_config", {})
        max_iters = min(int(req.get("max_iterations", 3)), 20)
        include_baseline = bool(req.get("include_baseline", True))
        focus_areas = req.get("focus_areas", ["deltas", "dte", "exit_rules"])

        s_id = store.create_session(goal, model=orchestrator.model)
        await websocket.send_json({"type": "SESSION_CREATED", "session_id": s_id})

        loop = asyncio.get_event_loop()

        def on_progress(event):
            if cancel_event.is_set():
                return
            fut = asyncio.run_coroutine_threadsafe(
                websocket.send_json({"type": "PROGRESS", "data": event}),
                loop
            )
            def _check_send_err(f):
                try:
                    f.result()
                except Exception:
                    cancel_event.set()
            fut.add_done_callback(_check_send_err)

        async def _watch_client_disconnect():
            try:
                while not cancel_event.is_set():
                    msg_raw = await websocket.receive_text()
                    try:
                        msg_obj = json.loads(msg_raw)
                        if isinstance(msg_obj, dict) and msg_obj.get("type") in ("STOP", "CANCEL"):
                            cancel_event.set()
                            break
                    except Exception:
                        pass
            except WebSocketDisconnect:
                cancel_event.set()
            except Exception:
                cancel_event.set()

        async def _heartbeat():
            try:
                while not cancel_event.is_set():
                    await asyncio.sleep(15)
                    if cancel_event.is_set():
                        break
                    await websocket.send_json({"type": "PING"})
            except Exception:
                cancel_event.set()

        watch_task = asyncio.create_task(_watch_client_disconnect())
        heartbeat_task = asyncio.create_task(_heartbeat())

        # Run sweep in executor with cooperative cancel_event
        results = await loop.run_in_executor(
            None,
            lambda: orchestrator.run_autonomous_sweep(
                session_id=s_id,
                goal=goal,
                base_config_dict=base_cfg,
                max_iterations=max_iters,
                store=store,
                progress_callback=on_progress,
                include_baseline=include_baseline,
                focus_areas=focus_areas,
                cancel_event=cancel_event,
            )
        )
        if not cancel_event.is_set():
            await websocket.send_json({"type": "COMPLETED", "session_id": s_id, "results": results})
        else:
            try:
                await websocket.send_json({"type": "CANCELLED", "session_id": s_id, "results": results})
            except Exception:
                pass
    except WebSocketDisconnect:
        cancel_event.set()
    except Exception as e:
        cancel_event.set()
        try:
            await websocket.send_json({"type": "ERROR", "error": str(e)})
        except Exception:
            pass
    finally:
        cancel_event.set()
        if heartbeat_task is not None and not heartbeat_task.done():
            heartbeat_task.cancel()
        if watch_task is not None and not watch_task.done():
            watch_task.cancel()

# ---------------------------------------------------------------------------
# Static SPA Frontend Mounting (for Production Dokploy Deployment)
# ---------------------------------------------------------------------------

frontend_build_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend", "build")
if os.path.exists(frontend_build_path):
    app.mount("/", StaticFiles(directory=frontend_build_path, html=True), name="frontend")
