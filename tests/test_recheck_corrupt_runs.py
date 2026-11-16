from datetime import date
from fastapi.testclient import TestClient

from backtester.experiment_store import ExperimentStore
from backtester.portfolio import Trade, Leg
from server.main import app


def test_find_corrupt_pricing_runs_and_dry_run_endpoint(tmp_path, monkeypatch):
    db_path = str(tmp_path / "exp.db")
    store = ExperimentStore(db_path=db_path)
    store.create_session("Test Session", session_id="sess_test")

    bad_trade = Trade(
        trade_id="T_20241224_1",
        entry_date=date(2024, 12, 24),
        legs=[Leg(action="BUY", option_type="C", strike=4000.0, expire_date=date(2025, 3, 21), entry_price=0.05, contracts=1)],
    )
    bad_trade.exit_date = date(2024, 12, 26)
    bad_trade.legs[0].exit_price = 2071.1

    good_trade = Trade(
        trade_id="T_20241220_1",
        entry_date=date(2024, 12, 20),
        legs=[Leg(action="SELL", option_type="P", strike=5600.0, expire_date=date(2025, 1, 17), entry_price=15.0, contracts=1)],
    )
    good_trade.exit_date = date(2024, 12, 23)
    good_trade.legs[0].exit_price = 10.0

    h_bad = store.save_hypothesis("sess_test", "Corrupt Run", "rationale")
    run_bad = store.save_run_result(
        hypothesis_id=h_bad,
        config_dict={"symbol": "SPX"},
        policy_code=None,
        metrics={"cagr": 12.7, "total_return_pct": 500.0, "total_trades": 1},
        closed_trades=[bad_trade],
    )

    h_good = store.save_hypothesis("sess_test", "Clean Run", "rationale")
    store.save_run_result(
        hypothesis_id=h_good,
        config_dict={"symbol": "SPX"},
        policy_code=None,
        metrics={"cagr": 8.0, "total_return_pct": 120.0, "total_trades": 1},
        closed_trades=[good_trade],
    )

    monkeypatch.setattr("server.main.store", store)
    client = TestClient(app)
    auth = ("admin", "options2026")

    resp = client.post("/api/experiments/recheck-corrupt-runs?dry_run=true", auth=auth)
    assert resp.status_code == 200
    body = resp.json()
    assert body["affected_count"] == 1
    assert body["affected_runs"][0]["run_id"] == run_bad
    assert body["affected_runs"][0]["suspicious_trades"][0]["entry_date"] == "2024-12-24"
