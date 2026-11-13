import os
import pytest
from backtester.knowledge_store import KnowledgeStore, parse_markdown_with_frontmatter
from backtester.agent.orchestrator import StrategyAgentOrchestrator


def test_8_domain_structure_and_deep_indexes(tmp_path):
    kb_dir = str(tmp_path / "kb")
    db_file = str(tmp_path / "kb.db")
    kb = KnowledgeStore(base_dir=kb_dir, db_path=db_file)

    expected_domains = [
        "00_strategy_general",
        "01_setup_and_legs",
        "02_entry_and_filters",
        "03_exit_and_rolling",
        "04_sizing_and_risk",
        "05_regime_and_stress",
        "06_custom_policy",
        "07_multi_factor",
    ]
    for dom in expected_domains:
        assert os.path.isdir(os.path.join(kb_dir, "naked_put", dom, "hypotheses"))
        assert os.path.isdir(os.path.join(kb_dir, "naked_put", dom, "insights"))
        assert os.path.isfile(os.path.join(kb_dir, "naked_put", dom, "hypotheses", "_index.md"))
        assert os.path.isfile(os.path.join(kb_dir, "naked_put", dom, "insights", "_index.md"))


def test_dead_ends_and_open_loops_first_without_contradictions(tmp_path):
    kb_dir = str(tmp_path / "kb")
    db_file = str(tmp_path / "kb.db")
    kb = KnowledgeStore(base_dir=kb_dir, db_path=db_file)

    # 1. Create a Supported Hypothesis (>= 3 supporting runs, 0 contradicting, 0 open questions)
    kb.upsert_hypothesis(
        entry_id="H001",
        strategy="naked_put",
        title="50% Profit Target Reduces Tail Exposure",
        primary_domain="03_exit_and_rolling",
        secondary_domains=["01_setup_and_legs"],
        supporting_runs=[10, 11, 12, 13],
        contradicting_runs=[],
        tested_scope="SPX 2020-2024, 45 DTE",
        key_finding="Cuts max drawdown by 30%.",
        untested_blindspots=["7 DTE high slippage"],
        open_questions=[],
    )

    # 2. Create a Contradicted / Dead-End Hypothesis
    kb.upsert_hypothesis(
        entry_id="H002",
        strategy="naked_put",
        title="Tight 100% Stop-Loss on 45 DTE Puts",
        primary_domain="03_exit_and_rolling",
        secondary_domains=["05_regime_and_stress"],
        supporting_runs=[],
        contradicting_runs=[14, 15],
        tested_scope="SPX 2022-2024, 45 DTE",
        failure_reason="Whipsaws on temporary IV spikes before theta recovery.",
    )

    # 3. Create an Open Exploration Hypothesis across sessions
    kb.upsert_hypothesis(
        entry_id="H003",
        strategy="naked_put",
        title="Delta Roll Trigger at 0.35",
        primary_domain="03_exit_and_rolling",
        supporting_runs=[16],
        contradicting_runs=[],
        tested_scope="SPX 2023 Bull Market",
        untested_blindspots=["2022 Bear Market"],
        open_questions=["Does max_roll_delta=0.40 prevent cascading losses in bear markets?"],
    )

    # Verify search_entries orders CONTRADICTED -> OPEN -> SUPPORTED
    entries = kb.search_entries(strategy="naked_put", domain="03_exit_and_rolling", category="hypotheses")
    assert [e["id"] for e in entries] == ["H002", "H003", "H001"]
    assert entries[0]["bucket"] == "CONTRADICTED"
    assert entries[1]["bucket"] == "OPEN"
    assert entries[2]["bucket"] == "SUPPORTED"

    # Verify deep _index.md matches frontmatter 100% and has no emojis
    idx_md = kb.get_domain_index_markdown("naked_put", "03_exit_and_rolling", "hypotheses")
    pos_dead = idx_md.index("## CONTRADICTED / DEAD ENDS")
    pos_open = idx_md.index("## OPEN EXPLORATIONS & BLINDSPOTS")
    pos_supp = idx_md.index("## SUPPORTED IN TESTED SCOPE")
    assert pos_dead < pos_open < pos_supp
    assert "[H002] Tight 100% Stop-Loss on 45 DTE Puts (Supporting: 0 | Contradicting: 2" in idx_md
    assert "[H003] Delta Roll Trigger at 0.35 (Supporting: 1 | Contradicting: 0" in idx_md
    assert "[H001] 50% Profit Target Reduces Tail Exposure (Supporting: 4 | Contradicting: 0" in idx_md

    # Verify Cross-References in secondary_domain (`01_setup_and_legs`)
    sec_idx_md = kb.get_domain_index_markdown("naked_put", "01_setup_and_legs", "hypotheses")
    assert "## CROSS-REFERENCES" in sec_idx_md
    assert "[H001] 50% Profit Target Reduces Tail Exposure" in sec_idx_md

    # Verify session-spanning update merges run IDs, appends body observations, and merges tested_scope
    updated_h3 = kb.upsert_hypothesis(
        entry_id="H003",
        strategy="naked_put",
        title="Delta Roll Trigger at 0.35",
        primary_domain="03_exit_and_rolling",
        supporting_runs=[17, 18],
        tested_scope="SPX 2022 Bear Market",
        open_questions=[],
        body="## Empirical Observation (Run #17 & #18)\n- Verified resilience in 2022 bear market.",
        append_body=True,
    )
    assert updated_h3["supporting_runs"] == [16, 17, 18]
    assert updated_h3["bucket"] == "SUPPORTED"
    assert "SPX 2023 Bull Market; SPX 2022 Bear Market" == updated_h3["tested_scope"]
    assert "Empirical Observation (Run #17 & #18)" in updated_h3["body"]


def test_insight_derivation_and_refinement(tmp_path):
    kb_dir = str(tmp_path / "kb")
    db_file = str(tmp_path / "kb.db")
    kb = KnowledgeStore(base_dir=kb_dir, db_path=db_file)

    with pytest.raises(ValueError):
        kb.upsert_insight(
            strategy="naked_put",
            title="Orphan Insight without derived_from",
            derived_from=[],
            primary_domain="03_exit_and_rolling",
        )

    ins = kb.upsert_insight(
        entry_id="I001",
        strategy="naked_put",
        title="Avoid 100% Stop-Loss on 45 DTE Puts",
        derived_from=["H002"],
        primary_domain="03_exit_and_rolling",
        related_strategies=["put_credit_spread"],
        insight_type="GUARDRAIL",
        supporting_runs_count=2,
        tested_scope="SPX 2022-2024",
        boundary_conditions="Applies to unhedged 30-45 DTE short puts.",
    )
    assert ins["id"] == "I001"
    assert ins["bucket"] == "GUARDRAIL"

    # Subsequent distillation without entry_id for the same (strategy, domain, derived_from) refines I001 in-place
    ins_refined = kb.upsert_insight(
        strategy="naked_put",
        title="Avoid 100% Stop-Loss on 45 DTE Puts",
        derived_from=["H002"],
        primary_domain="03_exit_and_rolling",
        insight_type="GUARDRAIL",
        supporting_runs_count=5,
        tested_scope="SPX 2020-2024",
        boundary_conditions="Applies to unhedged 30-45 DTE short puts across all VIX regimes.",
    )
    assert ins_refined["id"] == "I001"
    assert ins_refined["supporting_runs_count"] == 5

    # Cross-reference in related strategy (`put_credit_spread`)
    pcs_ins_idx = kb.get_domain_index_markdown("put_credit_spread", "03_exit_and_rolling", "insights")
    assert "[I001] Avoid 100% Stop-Loss on 45 DTE Puts" in pcs_ins_idx


def test_orchestrator_domain_inference():
    # Single domain change -> that specific domain
    prim, sec = StrategyAgentOrchestrator.infer_domains_from_changes({"profit_target_pct": 0.50})
    assert prim == "03_exit_and_rolling"
    assert sec == []

    # Multi-domain change -> 07_multi_factor with secondary_domains
    prim2, sec2 = StrategyAgentOrchestrator.infer_domains_from_changes(
        {"target_dte": 45, "profit_target_pct": 0.50, "risk_pct": 0.02}
    )
    assert prim2 == "07_multi_factor"
    assert sec2 == ["01_setup_and_legs", "03_exit_and_rolling", "04_sizing_and_risk"]


def test_knowledge_api_endpoints():
    from fastapi.testclient import TestClient
    from server.main import app

    client = TestClient(app)
    res = client.get("/api/knowledge?strategy=naked_put", auth=("admin", "options2026"))
    assert res.status_code == 200
    data = res.json()
    assert "entries" in data
    assert len(data["domains"]) == 8
    assert any(d["slug"] == "00_strategy_general" for d in data["domains"])
    assert any(d["slug"] == "01_setup_and_legs" for d in data["domains"])
    assert any(d["slug"] == "03_exit_and_rolling" for d in data["domains"])

    if data["entries"]:
        first_id = data["entries"][0]["id"]
        detail_res = client.get(f"/api/knowledge/entry/{first_id}", auth=("admin", "options2026"))
        assert detail_res.status_code == 200
        detail = detail_res.json()
        assert detail["id"] == first_id
        assert "domain_index_markdown" in detail


def test_knowledge_replace_fields_and_delete(tmp_path):
    kb_dir = str(tmp_path / "kb")
    db_file = str(tmp_path / "kb.db")
    kb = KnowledgeStore(base_dir=kb_dir, db_path=db_file)

    h = kb.upsert_hypothesis(
        strategy="naked_put",
        title="Test Editable Hypothesis",
        primary_domain="03_exit_and_rolling",
        secondary_domains=["02_entry_and_filters"],
        supporting_runs=[101],
        contradicting_runs=[102],
        tested_scope="SPX 2022-2024",
        key_finding="Initial finding",
        failure_reason="Old failure reason",
        untested_blindspots=["Crash 2020"],
        open_questions=["Test VIX > 30?"],
        body="# Initial\n\nInitial body content",
    )
    hid = h["id"]
    h_path = os.path.join(kb.base_dir, h["file_path"])
    assert os.path.exists(h_path)

    # Editing with replace_fields=True must allow clearing optional/list fields
    h_updated = kb.upsert_hypothesis(
        entry_id=hid,
        strategy="naked_put",
        title="Edited Hypothesis Title",
        primary_domain="03_exit_and_rolling",
        secondary_domains=[],
        supporting_runs=[101],
        contradicting_runs=[],
        tested_scope="",
        key_finding="Updated finding",
        failure_reason=None,
        untested_blindspots=[],
        open_questions=[],
        body="# Edited Hypothesis Title\n\nReplaced body content",
        replace_fields=True,
    )
    assert h_updated["id"] == hid
    assert h_updated["title"] == "Edited Hypothesis Title"
    assert h_updated["failure_reason"] is None
    assert h_updated["tested_scope"] == ""
    assert h_updated["secondary_domains"] == []
    assert h_updated["contradicting_runs"] == []
    assert h_updated["open_questions"] == []
    assert "Replaced body content" in h_updated["body"]

    ins = kb.upsert_insight(
        strategy="naked_put",
        title="Test Editable Insight",
        derived_from=[hid],
        primary_domain="03_exit_and_rolling",
        insight_type="RULE",
        supporting_runs_count=3,
        tested_scope="SPX 2022-2024",
        boundary_conditions="VIX < 25",
        body="# Initial insight\n\nInitial insight body",
    )
    iid = ins["id"]
    ins_updated = kb.upsert_insight(
        entry_id=iid,
        strategy="naked_put",
        title="Edited Insight Title",
        derived_from=[hid],
        primary_domain="03_exit_and_rolling",
        insight_type="PLAYBOOK",
        supporting_runs_count=4,
        tested_scope="",
        boundary_conditions="",
        body="# Edited Insight Title\n\nUpdated insight body",
        replace_fields=True,
    )
    assert ins_updated["id"] == iid
    assert ins_updated["insight_type"] == "PLAYBOOK"
    assert ins_updated["tested_scope"] == ""
    assert ins_updated["boundary_conditions"] == ""
    assert "Updated insight body" in ins_updated["body"]

    # Create a second hypothesis & insight referencing both to verify partial reference cleanup
    h2 = kb.upsert_hypothesis(
        strategy="naked_put",
        title="Surviving Hypothesis",
        primary_domain="03_exit_and_rolling",
        key_finding="Survives",
        body="# Surviving\n\nSurvives",
    )
    h2id = h2["id"]
    ins_multi = kb.upsert_insight(
        strategy="naked_put",
        title="Multi Source Insight",
        derived_from=[hid, h2id],
        primary_domain="03_exit_and_rolling",
        insight_type="RULE",
        supporting_runs_count=2,
        body="# Multi Source\n\nUses both",
    )

    # Delete removes markdown file, cleans derived_from in other files, updates index, and returns False if missing
    assert kb.delete_entry(hid) is True
    assert not os.path.exists(h_path)
    assert kb.read_entry(hid) is None
    assert kb.delete_entry(hid) is False
    idx_md = kb.get_domain_index_markdown("naked_put", "03_exit_and_rolling", "hypotheses")
    assert hid not in idx_md

    # Structured derived_from references cleaned cleanly
    reloaded_ins = kb.read_entry(iid)
    assert reloaded_ins is not None
    assert reloaded_ins["derived_from"] == []
    reloaded_multi = kb.read_entry(ins_multi["id"])
    assert reloaded_multi is not None
    assert reloaded_multi["derived_from"] == [h2id]
    ins_idx_md = kb.get_domain_index_markdown("naked_put", "03_exit_and_rolling", "insights")
    assert hid not in ins_idx_md

    # Re-saving an orphaned insight with replace_fields=True succeeds even with derived_from=[]
    resaved_ins = kb.upsert_insight(
        entry_id=iid,
        strategy="naked_put",
        title="Orphaned Insight Re-saved",
        derived_from=[],
        primary_domain="03_exit_and_rolling",
        insight_type="PLAYBOOK",
        body="# Orphaned Insight Re-saved\n\nStill editable",
        replace_fields=True,
    )
    assert resaved_ins["derived_from"] == []
    assert resaved_ins["title"] == "Orphaned Insight Re-saved"


def test_knowledge_crud_api_endpoints(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import server.main as server_main

    temp_kb = KnowledgeStore(base_dir=str(tmp_path / "kb"), db_path=str(tmp_path / "kb.db"))
    monkeypatch.setattr(server_main, "kb_store", temp_kb)

    client = TestClient(server_main.app)
    auth = ("admin", "options2026")

    # Create hypothesis via API
    res_create = client.post(
        "/api/knowledge/hypothesis",
        auth=auth,
        json={
            "strategy": "naked_put",
            "title": "API Hypothesis",
            "primary_domain": "02_entry_and_filters",
            "failure_reason": "Temporary failure",
            "body": "# API Hypothesis\n\nOriginal API body",
        },
    )
    assert res_create.status_code == 200
    created = res_create.json()["entry"]
    hid = created["id"]
    assert created["failure_reason"] == "Temporary failure"
    assert "domain_index_markdown" in created

    # Update via API with replace_fields=True clearing failure_reason and changing body
    res_edit = client.post(
        "/api/knowledge/hypothesis",
        auth=auth,
        json={
            "entry_id": hid,
            "strategy": "naked_put",
            "title": "API Hypothesis Updated",
            "primary_domain": "02_entry_and_filters",
            "failure_reason": None,
            "body": "# API Hypothesis Updated\n\nEdited API body",
            "replace_fields": True,
        },
    )
    assert res_edit.status_code == 200
    edited = res_edit.json()["entry"]
    assert edited["id"] == hid
    assert edited["title"] == "API Hypothesis Updated"
    assert edited["failure_reason"] is None
    assert "Edited API body" in edited["body"]

    # Delete via API
    res_del = client.delete(f"/api/knowledge/entry/{hid}", auth=auth)
    assert res_del.status_code == 200
    assert res_del.json() == {"status": "DELETED", "id": hid}

    # Missing entry -> 404
    res_missing = client.delete(f"/api/knowledge/entry/{hid}", auth=auth)
    assert res_missing.status_code == 404


