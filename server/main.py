import os
import json
import asyncio
import logging
import tempfile
import threading
from contextlib import asynccontextmanager
from typing import Optional, List, Dict, Any
import polars as pl
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, BackgroundTasks, UploadFile, File, Form, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backtester.config import BacktestConfig
from backtester.engine import BacktestEngine
from backtester.metrics import calculate_portfolio_metrics, calculate_trade_metrics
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
orchestrator = StrategyAgentOrchestrator(kb_store=kb_store)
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

@app.post("/api/backtest/run")
def run_backtest(config: BacktestConfig):
    try:
        # Resolve relative index_file_path and options_dir against REPO_ROOT if not found in CWD
        idx_path = config.index_file_path
        if not os.path.isabs(idx_path):
            cand_cwd = os.path.abspath(idx_path)
            cand_repo = os.path.join(REPO_ROOT, idx_path)
            idx_path = cand_cwd if os.path.exists(cand_cwd) else cand_repo

        opt_dir = config.options_dir
        if not os.path.isabs(opt_dir):
            cand_cwd = os.path.abspath(opt_dir)
            cand_repo = os.path.join(REPO_ROOT, opt_dir)
            opt_dir = cand_cwd if os.path.exists(cand_cwd) else cand_repo

        if idx_path != config.index_file_path or opt_dir != config.options_dir:
            cfg_dict = config.model_dump()
            cfg_dict["index_file_path"] = idx_path
            cfg_dict["options_dir"] = opt_dir
            config = BacktestConfig(**cfg_dict)

        # Auto-heal / sync OHLC index data if missing or lacking high/low
        has_atr = any("atr(" in r.lower() for r in (config.entry_filters.custom_entry_rules + config.exit_rules.custom_exit_rules))

        needs_sync = not os.path.exists(idx_path)
        if not needs_sync and has_atr:
            try:
                schema = pl.scan_parquet(idx_path).collect_schema()
                if "high" not in schema or "low" not in schema:
                    needs_sync = True
            except Exception:
                needs_sync = True

        if needs_sync:
            symbol = getattr(config, "symbol", "SPX") or "SPX"
            logger.info(f"Auto-syncing OHLC index data for {symbol} to {idx_path}...")
            try:
                data_service.download_index_from_yahoo(symbol, start_date="2010-01-01")
            except Exception as sync_err:
                logger.warning(f"Failed to auto-sync index data: {sync_err}")

        import time
        start_time = time.time()
        engine = BacktestEngine(config)
        daily_records, closed_trades = engine.run()
        execution_time = round(time.time() - start_time, 2)
        if not daily_records:
            return {"status": "EMPTY", "message": "No trading days found", "metrics": {}}

        p_metrics = calculate_portfolio_metrics(
            daily_records, 
            config.initial_capital,
            config.sharpe_frequency,
            config.max_margin_usage_pct
        )
        t_metrics = calculate_trade_metrics(closed_trades)
        metrics = {**p_metrics, **t_metrics}
        metrics["execution_time_seconds"] = execution_time
        if "cagr" not in metrics and "annualized_return_pct" in metrics:
            metrics["cagr"] = metrics["annualized_return_pct"]
        trades_summary = []
        for t in closed_trades:
            pnl_val = getattr(t, "realized_pnl", getattr(t, "pnl", 0.0))
            if callable(pnl_val):
                pnl_val = pnl_val()
            elif pnl_val == 0.0 and hasattr(t, "get_m2m_pnl"):
                pnl_val = t.get_m2m_pnl()

            ret_val = getattr(t, "return_pct", 0.0)
            if callable(ret_val):
                ret_val = ret_val()

            trades_summary.append({
                "id": getattr(t, "id", ""),
                "entry_date": str(getattr(t, "entry_date", "")),
                "exit_date": str(getattr(t, "exit_date", "")),
                "pnl": round(float(pnl_val), 2),
                "return_pct": round(float(ret_val), 2),
                "exit_reason": getattr(t, "exit_reason", ""),
                "rolled_from": getattr(t, "rolled_from", None),
                "rolled_to": getattr(t, "rolled_to", None)
            })

        # Track manual run in ExperimentStore so it permanently appears in the Leaderboard
        try:
            session_id = "studio_manual"
            store.create_session("Studio Manual Runs", session_id=session_id)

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

            h_id = store.save_hypothesis(
                session_id=session_id,
                hypothesis_text=hypo_text,
                rationale=" | ".join(rationale_parts)
            )
            run_metrics = {
                **metrics,
                "start_date": metrics.get("start_date") or str(config.start_date),
                "end_date": metrics.get("end_date") or str(config.end_date),
                "ending_equity": metrics.get("ending_equity", metrics.get("final_equity", 0.0)),
                "win_rate": metrics.get("win_rate", (metrics.get("win_rate_pct", 0.0) / 100.0) if "win_rate_pct" in metrics else 0.0)
            }
            store.save_run_result(
                hypothesis_id=h_id,
                config_dict=config.model_dump(),
                policy_code=config.policy_code,
                metrics=run_metrics,
                closed_trades=closed_trades
            )
            metrics["hypothesis_id"] = h_id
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

def _load_saved_strategies_file() -> Dict[str, Any]:
    paths = [
        os.path.join(os.getenv("DATA_DIR", "/app/data"), "saved_strategies.json"),
        os.path.join(REPO_ROOT, "saved_strategies.json"),
        "saved_strategies.json"
    ]
    for p in paths:
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.warning(f"Error reading {p}: {e}")
    return {}

def _save_saved_strategies_file(strategies: Dict[str, Any]):
    paths = [
        os.path.join(os.getenv("DATA_DIR", "/app/data"), "saved_strategies.json"),
        os.path.join(REPO_ROOT, "saved_strategies.json"),
        "saved_strategies.json"
    ]
    target = None
    for p in paths:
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
        chat_history=req.chat_history
    )
    return result

@app.get("/api/experiments/top")
def get_top_experiments(
    metric: str = "sharpe_ratio",
    limit: int = 50,
    source: Optional[str] = "all",
    best_only: bool = False,
    strategy: Optional[str] = "all"
):
    rows = store.get_top_hypotheses(
        metric=metric,
        limit=limit,
        source=source,
        best_only=best_only,
        strategy=strategy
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
        return {"status": "SUCCESS", "entry": res}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/knowledge/insight")
def create_or_update_kb_insight(req: UpsertInsightRequest):
    try:
        res = kb_store.upsert_insight(**req.model_dump())
        return {"status": "SUCCESS", "entry": res}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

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
                lambda: orchestrator.discuss_strategy(user_msg, cfg, history)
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

        watch_task = asyncio.create_task(_watch_client_disconnect())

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
        if watch_task is not None and not watch_task.done():
            watch_task.cancel()

# ---------------------------------------------------------------------------
# Static SPA Frontend Mounting (for Production Dokploy Deployment)
# ---------------------------------------------------------------------------

frontend_build_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend", "build")
if os.path.exists(frontend_build_path):
    app.mount("/", StaticFiles(directory=frontend_build_path, html=True), name="frontend")
