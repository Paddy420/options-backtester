import asyncio
import copy
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from fastapi import HTTPException

logger = logging.getLogger(__name__)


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


class LabRunManager:
    """Manages background autonomous research sweeps decoupled from client connections."""

    def __init__(
        self,
        get_store: Callable[[], Any],
        get_orchestrator: Callable[[], Any],
    ):
        self._get_store = get_store
        self._get_orchestrator = get_orchestrator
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
        store = self._get_store()
        orchestrator = self._get_orchestrator()
        goal = req.get("goal_prompt", "Maximize Sharpe Ratio")
        base_cfg = req.get("base_config", {})
        max_iters = min(max(int(req.get("max_iterations", 3)), 1), 20)
        include_baseline = bool(req.get("include_baseline", True))
        focus_areas = req.get("focus_areas") or ["deltas", "dte", "exit_rules"]

        with self._lock:
            if self._current_job and self._current_job.get("status") == "RUNNING":
                raise HTTPException(
                    status_code=409,
                    detail=f"Ein Forschungs-Run ({self._current_job['session_id']}) läuft bereits im Hintergrund.",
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
        store = self._get_store()
        target_session_id = req.get("session_id")
        additional_iters = min(max(int(req.get("additional_iterations", 3)), 1), 20)
        follow_up = (req.get("follow_up_goal") or "").strip()
        req_focus = req.get("focus_areas")

        with self._lock:
            if self._current_job and self._current_job.get("status") == "RUNNING":
                raise HTTPException(
                    status_code=409,
                    detail=f"Ein Forschungs-Run ({self._current_job['session_id']}) läuft bereits im Hintergrund.",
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

        focus_areas = (
            list(req_focus)
            if req_focus
            else list(existing_snap.get("focus_areas") or ["deltas", "dte", "exit_rules"])
        )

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
            existing_logs.append(
                {
                    "iteration": max((int(r.get("iteration") or 0) for r in existing_results), default=0),
                    "status": "CONTINUE_SWEEP",
                    "hypothesis": f"Setze Forschung fort (+{additional_iters} Generationen){': ' + follow_up if follow_up else ''}",
                }
            )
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
        store = self._get_store()
        orchestrator = self._get_orchestrator()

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
                                i
                                for i, r in enumerate(existing)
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
        store = self._get_store()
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
