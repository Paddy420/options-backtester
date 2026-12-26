from typing import Any, Callable, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backtester.strategy_classifier import KNOWLEDGE_DOMAINS, STRATEGY_ARCHETYPES, get_strategy_label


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


def create_knowledge_router(get_kb_store: Callable[[], Any]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/knowledge")
    def get_knowledge_base(
        strategy: Optional[str] = "all",
        domain: Optional[str] = "all",
        category: Optional[str] = "all",
        bucket: Optional[str] = "all",
        query: Optional[str] = None,
        include_global: bool = True,
    ):
        kb_store = get_kb_store()
        entries = kb_store.search_entries(
            strategy=strategy,
            domain=domain,
            category=category,
            bucket=bucket,
            query=query,
            include_global=include_global,
        )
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

    @router.get("/api/knowledge/entry/{entry_id}")
    def get_knowledge_entry_detail(entry_id: str, strategy: Optional[str] = None):
        kb_store = get_kb_store()
        entry = kb_store.read_entry(entry_id=entry_id, strategy=strategy)
        if not entry:
            raise HTTPException(status_code=404, detail=f"Knowledge entry '{entry_id}' not found.")
        clean = {k: v for k, v in entry.items() if k != "abs_path"}
        clean["strategy_label"] = get_strategy_label(clean.get("strategy", "custom"))
        clean["domain_index_markdown"] = kb_store.get_domain_index_markdown(
            clean["strategy"],
            clean["primary_domain"],
            clean["category"],
        )
        return clean

    @router.post("/api/knowledge/hypothesis")
    def create_or_update_kb_hypothesis(req: UpsertHypothesisRequest):
        kb_store = get_kb_store()
        try:
            res = kb_store.upsert_hypothesis(**req.model_dump())
            res["strategy_label"] = get_strategy_label(res.get("strategy", "custom"))
            res["domain_index_markdown"] = kb_store.get_domain_index_markdown(
                res["strategy"], res["primary_domain"], "hypotheses"
            )
            return {"status": "SUCCESS", "entry": res}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @router.post("/api/knowledge/insight")
    def create_or_update_kb_insight(req: UpsertInsightRequest):
        kb_store = get_kb_store()
        try:
            res = kb_store.upsert_insight(**req.model_dump())
            res["strategy_label"] = get_strategy_label(res.get("strategy", "custom"))
            res["domain_index_markdown"] = kb_store.get_domain_index_markdown(
                res["strategy"], res["primary_domain"], "insights"
            )
            return {"status": "SUCCESS", "entry": res}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @router.delete("/api/knowledge/entry/{entry_id}")
    def delete_kb_entry(entry_id: str):
        kb_store = get_kb_store()
        deleted = kb_store.delete_entry(entry_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Knowledge entry '{entry_id}' not found.")
        return {"status": "DELETED", "id": entry_id.strip().upper()}

    return router
