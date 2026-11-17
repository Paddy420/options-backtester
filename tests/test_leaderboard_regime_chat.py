import json
from datetime import date, timedelta
from fastapi.testclient import TestClient

from backtester.agent.context_builder import build_leaderboard_context
from backtester.agent.orchestrator import StrategyAgentOrchestrator
from backtester.experiment_store import ExperimentStore
from backtester.metrics import (
    calculate_benchmark_metrics,
    compact_daily_series,
    evaluate_custom_regime_on_series,
)
from backtester.regime_service import analyze_run_custom_regime


def _make_daily_records(n_days: int = 240):
    start = date(2023, 1, 2)
    records = []
    eq = 100000.0
    price = 4000.0
    for i in range(n_days):
        d = start + timedelta(days=i)
        # First 210 days uptrend (low VIX), last 30 days pullback (high VIX)
        if i < 210:
            price += 4.0
            eq += 30.0
            vix = 13.5 if i % 2 == 0 else 16.5
        else:
            price -= 35.0
            eq -= 120.0
            vix = 28.0
        records.append({
            "date": d.isoformat(),
            "equity": eq,
            "underlying_last": price,
            "rfr": 0.04,
            "vix": vix,
            "active_trades_count": 1 if i % 3 != 0 else 0,
        })
    return records


def test_trend_and_vix_regime_breakdown_and_custom_eval():
    records = _make_daily_records(240)
    bm = calculate_benchmark_metrics(records, initial_capital=100000.0)
    assert bm is not None
    assert "vix_regime_breakdown" in bm
    assert "vix_lt_15" in bm["vix_regime_breakdown"]
    assert "strategy_max_drawdown_pct" in bm["vix_regime_breakdown"]["vix_lt_15"]
    assert "trend_regime_breakdown" in bm
    assert "above_sma200" in bm["trend_regime_breakdown"]
    assert "below_sma200" in bm["trend_regime_breakdown"]
    assert bm["trend_regime_breakdown"]["below_sma200"]["strategy_return_pct"] < 0

    series = compact_daily_series(records)
    assert len(series) == 240

    hold_res = evaluate_custom_regime_on_series(series, condition="vix < 15", mode="hold")
    assert hold_res["mode"] == "hold"
    assert hold_res["days"] > 0
    assert "strategy_max_drawdown_pct" in hold_res

    trades = [
        {"entry_date": records[10]["date"], "pnl": 250.0, "return_pct": 12.0},
        {"entry_date": records[220]["date"], "pnl": -400.0, "return_pct": -18.0},
    ]
    entry_res = evaluate_custom_regime_on_series(series, condition="vix >= 25", trade_summaries=trades, mode="entry")
    assert entry_res["mode"] == "entry"
    assert entry_res["trades_count"] == 1
    assert entry_res["total_pnl"] == -400.0

    bad_res = evaluate_custom_regime_on_series(series, condition="__import__('os').system('ls')", mode="hold")
    assert "error" in bad_res


def test_regime_cache_and_leaderboard_context_sortino_shock(tmp_path):
    db_file = str(tmp_path / "test_lb_regime.db")
    store = ExperimentStore(db_path=db_file)
    store.create_session("Test Session", session_id="sess_1")
    h_id = store.save_hypothesis("sess_1", "VIX < 15 Short Put", "Low VIX edge", generation=1)
    run_id = store.save_run_result(
        hypothesis_id=h_id,
        config_dict={"legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.15, "target_dte": 30}]},
        policy_code=None,
        metrics={
            "sharpe_ratio": 0.85,
            "sortino_ratio": 1.24,
            "cagr": 6.2,
            "max_drawdown_pct": -11.4,
            "win_rate": 0.89,
            "total_trades": 120,
        },
        closed_trades=[],
        shock_results=[
            {"shock_name": "Volmageddon 2018", "start_date": "2018-01-26", "end_date": "2018-02-15", "max_drawdown_pct": -5.86, "return_pct": -4.2, "trades_count": 3}
        ],
    )

    records = _make_daily_records(220)
    series = compact_daily_series(records)
    summary = {"vix_regime_breakdown": {"vix_lt_15": {"strategy_return_pct": 4.2, "strategy_sharpe": 1.5, "strategy_max_drawdown_pct": -2.1, "strategy_time_in_market_pct": 66.0}}}
    store.save_run_regime_cache(run_id, summary, series)

    top = store.get_top_hypotheses(limit=10)
    assert len(top) == 1
    assert top[0]["has_regime_cache"] is True
    assert top[0]["regime_summary"]["vix_regime_breakdown"]["vix_lt_15"]["strategy_sharpe"] == 1.5

    ctx = build_leaderboard_context(store, limit=5)
    assert "Sortino 1.24" in ctx
    assert "WorstShock Volmageddon 2018 -5.9%" in ctx

    custom = analyze_run_custom_regime(store, run_id=run_id, condition="vix < 15", mode="hold")
    assert custom["run_id"] == run_id
    assert custom["days"] > 0


def test_orchestrator_discuss_leaderboard_and_api_endpoints(tmp_path, monkeypatch):
    import base64
    import server.main as srv_main
    from server.auth import BASIC_AUTH_USER, BASIC_AUTH_PASSWORD

    db_file = str(tmp_path / "test_api_lb.db")
    test_store = ExperimentStore(db_path=db_file)
    test_store.create_session("Test", session_id="sess_api")

    h1 = test_store.save_hypothesis("sess_api", "Run A 15D", "Low delta", generation=1)
    r1 = test_store.save_run_result(
        h1,
        {"legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.15, "target_dte": 30}]},
        None,
        {"sharpe_ratio": 0.59, "sortino_ratio": 0.72, "cagr": 4.35, "max_drawdown_pct": -14.56, "win_rate": 0.896, "total_trades": 443},
        [],
        shock_results=[{"shock_name": "Volmageddon", "start_date": "2018-01-26", "end_date": "2018-02-15", "max_drawdown_pct": -5.86, "return_pct": -4.0, "trades_count": 3}],
    )
    h2 = test_store.save_hypothesis("sess_api", "Run B 20D", "Tight SL", generation=2)
    r2 = test_store.save_run_result(
        h2,
        {"legs": [{"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 30}]},
        None,
        {"sharpe_ratio": 0.60, "sortino_ratio": 0.74, "cagr": 4.90, "max_drawdown_pct": -14.95, "win_rate": 0.854, "total_trades": 453},
        [],
        shock_results=[{"shock_name": "Volmageddon", "start_date": "2018-01-26", "end_date": "2018-02-15", "max_drawdown_pct": -14.05, "return_pct": -11.0, "trades_count": 3}],
    )
    test_store.save_run_regime_cache(r1, {"vix_regime_breakdown": {"vix_lt_15": {"strategy_return_pct": 5.0}}}, [])
    test_store.save_run_regime_cache(r2, {"vix_regime_breakdown": {"vix_lt_15": {"strategy_return_pct": 6.0}}}, [])

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(srv_main, "store", test_store)
    monkeypatch.setattr(srv_main, "orchestrator", StrategyAgentOrchestrator(api_key=None, exp_store=test_store))

    auth_b64 = base64.b64encode(f"{BASIC_AUTH_USER}:{BASIC_AUTH_PASSWORD}".encode()).decode()
    client = TestClient(srv_main.app, headers={"Authorization": f"Basic {auth_b64}"})

    reg_resp = client.post("/api/leaderboard/regime-analysis", json={"run_ids": [r1, r2]})
    assert reg_resp.status_code == 200
    reg_data = reg_resp.json()
    assert str(r1) in reg_data["regimes"]
    assert reg_data["regimes"][str(r1)]["regime_summary"]["vix_regime_breakdown"]["vix_lt_15"]["strategy_return_pct"] == 5.0

    chat_cmp = client.post(
        "/api/leaderboard/chat",
        json={
            "message": "Vergleiche beide Runs",
            "filters": {"source": "all"},
            "visible_run_ids": [r1, r2],
            "selected_run_ids": [r1, r2],
        },
    )
    assert chat_cmp.status_code == 200
    assert chat_cmp.json()["mode"] == "comparison"
    assert f"Run #{r1}" in chat_cmp.json()["reply"]

    chat_flt = client.post(
        "/api/leaderboard/chat",
        json={
            "message": "Welche Runs sind sichtbar?",
            "filters": {"source": "lab"},
            "visible_run_ids": [r1, r2],
            "selected_run_ids": [],
        },
    )
    assert chat_flt.status_code == 200
    assert chat_flt.json()["mode"] == "filtered"
