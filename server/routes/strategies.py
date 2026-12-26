import json
import logging
import os
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

logger = logging.getLogger(__name__)


class SaveStrategyRequest(BaseModel):
    name: str
    config: Dict[str, Any]


def create_strategies_router(repo_root: str) -> APIRouter:
    router = APIRouter()

    def _get_saved_strategies_paths() -> List[str]:
        return [
            os.path.join(os.getenv("DATA_DIR", "/app/data"), "saved_strategies.json"),
            os.path.join(repo_root, "saved_strategies.json"),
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

    def _save_saved_strategies_file(strategies: Dict[str, Any]) -> None:
        target = None
        for p in _get_saved_strategies_paths():
            parent = os.path.dirname(os.path.abspath(p))
            if os.path.exists(parent) and os.access(parent, os.W_OK):
                target = p
                break
        if not target:
            target = os.path.join(repo_root, "saved_strategies.json")
        with open(target, "w", encoding="utf-8") as f:
            json.dump(strategies, f, indent=2, default=str)

    @router.get("/api/strategies/saved")
    def get_saved_strategies():
        return _load_saved_strategies_file()

    @router.post("/api/strategies/saved")
    def save_strategy_endpoint(req: SaveStrategyRequest):
        strats = _load_saved_strategies_file()
        strats[req.name] = req.config
        _save_saved_strategies_file(strats)
        return {"status": "SUCCESS", "message": f"Strategy '{req.name}' saved.", "strategies": strats}

    @router.delete("/api/strategies/saved/{name}")
    def delete_strategy_endpoint(name: str):
        strats = _load_saved_strategies_file()
        if name in strats:
            del strats[name]
            _save_saved_strategies_file(strats)
            return {"status": "SUCCESS", "message": f"Strategy '{name}' deleted.", "strategies": strats}
        raise HTTPException(status_code=404, detail=f"Strategy '{name}' not found.")

    return router
