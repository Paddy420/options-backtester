import os
import tempfile
import unittest
from unittest.mock import patch
import base64
from fastapi.testclient import TestClient
from backtester.experiment_store import ExperimentStore
from server.main import app
from server.auth import (
    BASIC_AUTH_USER,
    BASIC_AUTH_PASSWORD,
    COOKIE_NAME,
    get_auth_token,
)


class TestServerEndpoints(unittest.TestCase):

    def setUp(self):
        self.raw_client = TestClient(app)
        auth_b64 = base64.b64encode(f"{BASIC_AUTH_USER}:{BASIC_AUTH_PASSWORD}".encode()).decode()
        self.auth_headers = {"Authorization": f"Basic {auth_b64}"}
        self.auth_client = TestClient(app, headers=self.auth_headers)

    def test_health_check_exempt_from_auth(self):
        # Health check should always return 200 without credentials
        response = self.raw_client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get("status"), "healthy")
        self.assertIn("agent_live", data)

    def test_unauthenticated_request_rejected(self):
        # Unauthenticated request to protected endpoint must return 401 with WWW-Authenticate header
        response = self.raw_client.get("/api/experiments/top")
        self.assertEqual(response.status_code, 401)
        self.assertIn("WWW-Authenticate", response.headers)
        self.assertIn('Basic realm="Options Backtester"', response.headers["WWW-Authenticate"])

    def test_invalid_credentials_rejected(self):
        bad_auth_b64 = base64.b64encode(b"admin:invalid_password").decode()
        bad_client = TestClient(app, headers={"Authorization": f"Basic {bad_auth_b64}"})
        response = bad_client.get("/api/experiments/top")
        self.assertEqual(response.status_code, 401)

    def test_authenticated_request_succeeds_and_sets_cookie(self):
        response = self.auth_client.get("/api/experiments/top")
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.json(), list)
        # Verify Set-Cookie header contains session cookie
        self.assertIn("set-cookie", response.headers)
        self.assertIn(COOKIE_NAME, response.headers["set-cookie"])

    def test_cookie_authenticated_request_succeeds(self):
        token = get_auth_token()
        cookie_client = TestClient(app, cookies={COOKIE_NAME: token})
        response = cookie_client.get("/api/experiments/top")
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.json(), list)

    def test_websocket_unauthenticated_rejected(self):
        # WebSocket connection without auth should be disconnected / rejected
        from starlette.websockets import WebSocketDisconnect
        with self.assertRaises(WebSocketDisconnect):
            with self.raw_client.websocket_connect("/ws/agent/chat") as ws:
                ws.receive_text()

    def test_websocket_authenticated_accepted(self):
        # WebSocket connection with Basic Auth header should connect cleanly
        with self.auth_client.websocket_connect("/ws/agent/chat") as ws:
            # Successfully connected
            pass

    def test_websocket_cookie_authenticated_accepted(self):
        # WebSocket connection with session cookie should connect cleanly
        token = get_auth_token()
        cookie_client = TestClient(app, cookies={COOKIE_NAME: token})
        with cookie_client.websocket_connect("/ws/agent/chat") as ws:
            pass

    def test_policy_validation_endpoint(self):
        valid_policy = """
class SimpleExit:
    def evaluate(self, trade, quote_date, chain, market_data):
        return []
"""
        resp = self.auth_client.post("/api/policies/validate", json={"policy_code": valid_policy})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json().get("valid"))

        bad_policy = "import os\n"
        resp_bad = self.auth_client.post("/api/policies/validate", json={"policy_code": bad_policy})
        self.assertEqual(resp_bad.status_code, 200)
        self.assertFalse(resp_bad.json().get("valid"))

    def test_top_experiments_endpoint(self):
        response = self.auth_client.get("/api/experiments/top")
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.json(), list)

    def test_backtest_deduplication(self):
        from unittest.mock import patch, MagicMock
        from datetime import date

        mock_trade = MagicMock()
        mock_trade.id = "T101"
        mock_trade.entry_date = date(2023, 1, 5)
        mock_trade.exit_date = date(2023, 1, 20)
        mock_trade.realized_pnl = 150.0
        mock_trade.return_pct = 15.0
        mock_trade.exit_reason = "Profit Target"

        mock_metrics = {
            "start_date": "2023-01-01",
            "end_date": "2023-01-31",
            "initial_capital": 100000.0,
            "ending_equity": 100150.0,
            "total_return_pct": 0.15,
            "cagr": 1.8,
            "max_drawdown_pct": 0.05,
            "sharpe_ratio": 1.4,
            "sortino_ratio": 1.6,
            "win_rate": 1.0,
            "total_trades": 1,
            "profit_factor": 2.0,
            "execution_time_seconds": 0.1
        }
        mock_records = [{"date": "2023-01-05", "portfolio_value": 100150.0}]

        payload = {
            "symbol": "SPX",
            "start_date": "2023-01-01",
            "end_date": "2023-01-31",
            "initial_capital": 100000.0,
            "slippage": 0.05,
            "index_file_path": "historical_data/SPX/spx_index_history.parquet",
            "options_dir": "historical_data/SPX",
            "legs": [
                {
                    "action": "SELL",
                    "option_type": "P",
                    "target_delta": 0.2,
                    "target_dte": 30,
                    "contracts": 1
                }
            ]
        }

        with patch("server.main.ensure_index_ohlc_synced"), \
             patch("server.main.execute_backtest_with_metrics", return_value=(mock_records, [mock_trade], mock_metrics)):
            # First backtest run
            resp1 = self.auth_client.post("/api/backtest/run", json=payload)
            self.assertEqual(resp1.status_code, 200)
            data1 = resp1.json()
            h_id1 = data1["metrics"]["hypothesis_id"]
            run_id1 = data1["metrics"]["run_id"]
            self.assertTrue(h_id1.startswith("studio_"))

            # Second backtest run with exact same configuration
            resp2 = self.auth_client.post("/api/backtest/run", json=payload)
            self.assertEqual(resp2.status_code, 200)
            data2 = resp2.json()
            h_id2 = data2["metrics"]["hypothesis_id"]
            run_id2 = data2["metrics"]["run_id"]

            # Must reuse existing hypothesis and run without duplicating
            self.assertEqual(h_id1, h_id2)
            self.assertEqual(run_id1, run_id2)

            # Check leaderboard has only 1 entry for this studio run
            top_resp = self.auth_client.get("/api/experiments/top?source=studio")
            self.assertEqual(top_resp.status_code, 200)
            studio_runs = [r for r in top_resp.json() if r["hypothesis_id"] == h_id1]
            self.assertEqual(len(studio_runs), 1)

    def test_backtest_trade_leg_serialization(self):
        from unittest.mock import patch
        from datetime import date
        from backtester.portfolio import Leg, Trade

        leg_short = Leg("SELL", "P", 4400.0, date(2023, 2, 17), entry_price=4.50, contracts=2)
        leg_short.exit_price = 2.00
        leg_short.delta = -0.18
        leg_short.implied_volatility = 0.195

        leg_long = Leg("BUY", "P", 4350.0, date(2023, 2, 17), entry_price=2.10, contracts=2)
        leg_long.exit_price = 0.90
        leg_long.delta = -0.09
        leg_long.implied_volatility = 0.21

        trade = Trade("T_20230110_1", date(2023, 1, 10), [leg_short, leg_long], underlying_last=4520.0)
        trade.exit_date = date(2023, 1, 25)
        trade.exit_reason = "Profit Target (50%)"

        mock_metrics = {
            "start_date": "2023-01-01",
            "end_date": "2023-01-31",
            "initial_capital": 100000.0,
            "ending_equity": 100260.0,
            "total_return_pct": 0.26,
            "cagr": 3.1,
            "max_drawdown_pct": 0.0,
            "sharpe_ratio": 1.8,
            "sortino_ratio": 2.1,
            "win_rate": 1.0,
            "total_trades": 1,
            "profit_factor": 99.0,
            "execution_time_seconds": 0.05,
        }
        mock_records = [{"date": "2023-01-10", "equity": 100000.0}]

        payload = {
            "symbol": "SPX",
            "start_date": "2023-01-01",
            "end_date": "2023-01-31",
            "initial_capital": 100000.0,
            "index_file_path": "historical_data/SPX/spx_index_history.parquet",
            "options_dir": "historical_data/SPX",
            "legs": [
                {"action": "SELL", "option_type": "P", "target_delta": 0.2, "target_dte": 38, "contracts": 2},
                {"action": "BUY", "option_type": "P", "strike_offset": -50.0, "target_dte": 38, "contracts": 2},
            ],
        }

        with patch("server.main.ensure_index_ohlc_synced"), \
             patch("server.main.execute_backtest_with_metrics", return_value=(mock_records, [trade], mock_metrics)):
            resp = self.auth_client.post("/api/backtest/run", json=payload)

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(len(body["trades"]), 1)
        t_out = body["trades"][0]
        self.assertEqual(len(t_out["legs"]), 2)
        self.assertEqual(t_out["legs"][0]["action"], "SELL")
        self.assertEqual(t_out["legs"][0]["strike"], 4400.0)
        self.assertEqual(t_out["legs"][0]["expire_date"], "2023-02-17")
        self.assertEqual(t_out["legs"][0]["entry_price"], 4.5)
        self.assertEqual(t_out["legs"][0]["exit_price"], 2.0)
        self.assertEqual(t_out["legs"][0]["contracts"], 2)
        self.assertEqual(t_out["legs"][0]["pnl"], 500.0)
        self.assertEqual(t_out["legs"][1]["pnl"], -240.0)

    def test_on_demand_stress_test_endpoint_persists_results(self):
        from unittest.mock import patch, MagicMock
        from datetime import date

        mock_trade = MagicMock()
        mock_trade.id = "T_STRESS_1"
        mock_trade.entry_date = date(2023, 2, 1)
        mock_trade.exit_date = date(2023, 2, 15)
        mock_trade.realized_pnl = 120.0
        mock_trade.return_pct = 12.0
        mock_trade.exit_reason = "Profit Target"

        mock_metrics = {
            "start_date": "2023-02-01",
            "end_date": "2023-02-28",
            "initial_capital": 100000.0,
            "ending_equity": 100120.0,
            "total_return_pct": 0.12,
            "cagr": 1.5,
            "max_drawdown_pct": 0.1,
            "sharpe_ratio": 1.2,
            "sortino_ratio": 1.5,
            "win_rate": 1.0,
            "total_trades": 1,
            "profit_factor": 2.0,
            "execution_time_seconds": 0.04,
        }
        mock_records = [{"date": "2023-02-01", "equity": 100120.0}]
        mock_stress = [
            {
                "shock_name": "Volmageddon 2018",
                "start_date": "2018-01-26",
                "end_date": "2018-03-02",
                "max_drawdown_pct": -6.4,
                "return_pct": -3.1,
                "trades_count": 4,
                "status": "COMPLETED",
            },
            {
                "shock_name": "COVID-19 Crash 2020",
                "start_date": "2020-02-19",
                "end_date": "2020-04-30",
                "max_drawdown_pct": -14.2,
                "return_pct": -8.5,
                "trades_count": 7,
                "status": "COMPLETED",
            },
        ]

        payload = {
            "symbol": "SPX",
            "start_date": "2023-02-01",
            "end_date": "2023-02-28",
            "initial_capital": 100000.0,
            "index_file_path": "historical_data/SPX/spx_index_history.parquet",
            "options_dir": "historical_data/SPX",
            "legs": [
                {"action": "SELL", "option_type": "P", "target_delta": 0.16, "target_dte": 45, "contracts": 1}
            ],
        }

        with patch("server.main.ensure_index_ohlc_synced"), \
             patch("server.main.execute_backtest_with_metrics", return_value=(mock_records, [mock_trade], mock_metrics)):
            run_resp = self.auth_client.post("/api/backtest/run", json=payload)
        self.assertEqual(run_resp.status_code, 200)
        run_id = run_resp.json()["metrics"]["run_id"]

        with patch("server.main.ensure_index_ohlc_synced"), \
             patch("server.main.stress_tester.evaluate_strategy", return_value=mock_stress):
            stress_resp = self.auth_client.post("/api/backtest/stress-test", json=payload)

        self.assertEqual(stress_resp.status_code, 200)
        s_body = stress_resp.json()
        self.assertEqual(s_body["status"], "SUCCESS")
        self.assertEqual(s_body["run_id"], run_id)
        self.assertEqual(len(s_body["results"]), 2)
        self.assertEqual(s_body["results"][0]["shock_name"], "Volmageddon 2018")

        top_resp = self.auth_client.get("/api/experiments/top?source=studio")
        self.assertEqual(top_resp.status_code, 200)
        matching = [r for r in top_resp.json() if r["run_id"] == run_id]
        self.assertEqual(len(matching), 1)
        self.assertEqual(len(matching[0]["shock_results"]), 2)
        self.assertEqual(matching[0]["shock_results"][1]["max_drawdown_pct"], -14.2)

    def test_delete_and_prune_zero_trade_endpoints(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_store = ExperimentStore(db_path=os.path.join(tmpdir, "test_prune_api.db"))
            s_id = tmp_store.create_session("API Prune Test")
            h_zero = tmp_store.save_hypothesis(s_id, "Zero API Run", generation=1)
            h_valid1 = tmp_store.save_hypothesis(s_id, "Valid API Run 1", generation=2)
            h_valid2 = tmp_store.save_hypothesis(s_id, "Valid API Run 2", generation=3)

            r_zero = tmp_store.save_run_result(
                hypothesis_id=h_zero,
                config_dict={"symbol": "SPX", "dte": 30},
                policy_code=None,
                metrics={"sharpe_ratio": 0.0, "total_trades": 0},
                closed_trades=[]
            )
            r_valid1 = tmp_store.save_run_result(
                hypothesis_id=h_valid1,
                config_dict={"symbol": "SPX", "dte": 45},
                policy_code=None,
                metrics={"sharpe_ratio": 1.1, "total_trades": 5},
                closed_trades=[]
            )
            r_valid2 = tmp_store.save_run_result(
                hypothesis_id=h_valid2,
                config_dict={"symbol": "SPX", "dte": 60},
                policy_code=None,
                metrics={"sharpe_ratio": 1.4, "total_trades": 9},
                closed_trades=[]
            )

            with patch("server.main.store", tmp_store):
                prune_resp = self.auth_client.post("/api/experiments/prune-zero-trades")
                self.assertEqual(prune_resp.status_code, 200)
                self.assertEqual(prune_resp.json()["status"], "SUCCESS")
                self.assertEqual(prune_resp.json()["deleted_runs"], 1)
                self.assertEqual(prune_resp.json()["deleted_run_ids"], [r_zero])

                top_resp = self.auth_client.get("/api/experiments/top?limit=50")
                self.assertEqual(top_resp.status_code, 200)
                self.assertEqual({r["run_id"] for r in top_resp.json()}, {r_valid1, r_valid2})

                del_resp = self.auth_client.delete(f"/api/experiments/{r_valid1}")
                self.assertEqual(del_resp.status_code, 200)
                self.assertEqual(del_resp.json(), {"status": "DELETED", "run_id": r_valid1})

                missing_resp = self.auth_client.delete(f"/api/experiments/{r_valid1}")
                self.assertEqual(missing_resp.status_code, 404)

                top_after = self.auth_client.get("/api/experiments/top?limit=50").json()
                self.assertEqual([r["run_id"] for r in top_after], [r_valid2])

    def test_ws_research_sweep_stop_returns_cancelled_with_partial_results(self):
        import time

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_store = ExperimentStore(db_path=os.path.join(tmpdir, "test_ws_cancel.db"))

            def fake_sweep(**kwargs):
                cb = kwargs.get("progress_callback")
                cancel_ev = kwargs.get("cancel_event")
                partial = [{"iteration": 0, "is_baseline": True, "sharpe_ratio": 1.25}]
                if cb:
                    cb({"iteration": 0, "status": "BASELINE_COMPLETED", "sharpe": 1.25, "summary": partial[0]})
                for _ in range(50):
                    if cancel_ev and cancel_ev.is_set():
                        break
                    time.sleep(0.02)
                return partial

            with patch("server.main.store", tmp_store), patch("server.main.orchestrator.run_autonomous_sweep", side_effect=fake_sweep):
                with self.auth_client.websocket_connect("/ws/research/sweep") as ws:
                    ws.send_json({"goal_prompt": "Test WS Cancel", "base_config": {}, "max_iterations": 2})
                    msg1 = ws.receive_json()
                    self.assertEqual(msg1["type"], "SESSION_CREATED")

                    msg2 = ws.receive_json()
                    self.assertEqual(msg2["type"], "PROGRESS")
                    self.assertEqual(msg2["data"]["status"], "BASELINE_COMPLETED")
                    self.assertEqual(msg2["data"]["summary"]["iteration"], 0)

                    ws.send_json({"type": "STOP"})
                    msg3 = ws.receive_json()
                    self.assertEqual(msg3["type"], "CANCELLED")
                    self.assertEqual(len(msg3["results"]), 1)
                    self.assertEqual(msg3["results"][0]["iteration"], 0)

    def test_latest_backtest_endpoint_persists_and_returns_last_run(self):
        from unittest.mock import MagicMock
        from datetime import date

        mock_trade = MagicMock()
        mock_trade.id = "T999"
        mock_trade.entry_date = date(2023, 2, 1)
        mock_trade.exit_date = date(2023, 2, 15)
        mock_trade.realized_pnl = 240.0
        mock_trade.return_pct = 24.0
        mock_trade.exit_reason = "Profit Target"

        mock_daily = [{"quote_date": "2023-02-01", "total_equity": 100240.0}]
        mock_metrics = {
            "start_date": "2023-02-01",
            "end_date": "2023-02-28",
            "initial_capital": 100000.0,
            "ending_equity": 100240.0,
            "total_return_pct": 0.24,
            "cagr": 3.0,
            "max_drawdown_pct": 0.1,
            "sharpe_ratio": 1.8,
            "sortino_ratio": 2.4,
            "win_rate_pct": 100.0,
            "total_trades": 1,
            "profit_factor": 99.0,
            "execution_time_seconds": 0.42,
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_store = ExperimentStore(db_path=os.path.join(tmpdir, "test_latest_bt.db"))
            with patch("server.main.store", tmp_store), \
                 patch("server.main.ensure_index_ohlc_synced"), \
                 patch("server.main.execute_backtest_with_metrics", return_value=(mock_daily, [mock_trade], mock_metrics)):
                # Initially empty
                empty_resp = self.auth_client.get("/api/backtest/latest")
                self.assertEqual(empty_resp.status_code, 200)
                self.assertEqual(empty_resp.json()["status"], "EMPTY")
                self.assertIsNone(empty_resp.json()["config"])

                # Run first backtest
                payload_1 = {
                    "symbol": "SPX",
                    "start_date": "2023-02-01",
                    "end_date": "2023-02-28",
                    "initial_capital": 100000.0,
                    "slippage": 0.05,
                    "index_file_path": "historical_data/SPX/spx_index_history.parquet",
                    "options_dir": "historical_data/SPX/parquet",
                    "legs": [
                        {"action": "SELL", "option_type": "P", "target_delta": 0.20, "target_dte": 30, "contracts": 1}
                    ],
                }
                run_resp = self.auth_client.post("/api/backtest/run", json=payload_1)
                self.assertEqual(run_resp.status_code, 200)
                self.assertEqual(run_resp.json()["status"], "SUCCESS")

                latest_resp = self.auth_client.get("/api/backtest/latest")
                self.assertEqual(latest_resp.status_code, 200)
                latest_data = latest_resp.json()
                self.assertEqual(latest_data["status"], "SUCCESS")
                self.assertEqual(latest_data["config"]["initial_capital"], 100000.0)
                self.assertEqual(latest_data["metrics"]["sharpe_ratio"], 1.8)
                self.assertEqual(latest_data["daily_records"], mock_daily)
                self.assertEqual(len(latest_data["trades"]), 1)
                self.assertEqual(latest_data["trades"][0]["id"], "T999")

                # Run second backtest with updated capital and verify it overwrites latest
                payload_2 = {**payload_1, "initial_capital": 250000.0}
                run_resp_2 = self.auth_client.post("/api/backtest/run", json=payload_2)
                self.assertEqual(run_resp_2.status_code, 200)

                latest_resp_2 = self.auth_client.get("/api/backtest/latest")
                self.assertEqual(latest_resp_2.status_code, 200)
                self.assertEqual(latest_resp_2.json()["config"]["initial_capital"], 250000.0)

    def test_top_experiments_hydrates_composite_source_run_ids(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_store = ExperimentStore(db_path=os.path.join(tmpdir, "test_hydrate_api.db"))
            s_id = tmp_store.create_session("Hydrate Test")
            h_src = tmp_store.save_hypothesis(s_id, "Source Bear Call", generation=1)
            r_src = tmp_store.save_run_result(
                hypothesis_id=h_src,
                config_dict={
                    "symbol": "SPX",
                    "legs": [
                        {"action": "SELL", "option_type": "C", "target_delta": 0.20, "target_dte": 30, "contracts": 1},
                        {"action": "BUY", "option_type": "C", "strike_offset": 25.0, "target_dte": 30, "contracts": 1},
                    ],
                    "entry_filters": {"weekdays": [0, 2, 4]},
                    "exit_rules": {"profit_target_pct": 0.65, "stop_loss_pct": 1.5, "dte_limit": 2},
                    "sizing_mode": "RISK_PCT",
                    "risk_pct": 0.02,
                },
                policy_code=None,
                metrics={"sharpe_ratio": 1.2, "total_trades": 10},
                closed_trades=[],
            )
            h_comp = tmp_store.save_hypothesis(s_id, "Composite Run", generation=2)
            r_comp = tmp_store.save_run_result(
                hypothesis_id=h_comp,
                config_dict={
                    "symbol": "SPX",
                    "legs": [],
                    "sub_strategies": [
                        {"id": "sub_1", "name": "Bear Call Slot", "source_run_id": r_src, "allocation_pct": 0.6, "legs": []},
                        {
                            "id": "sub_2",
                            "name": "Hedge Slot",
                            "allocation_pct": 0.4,
                            "legs": [{"action": "BUY", "option_type": "P", "target_delta": 0.05, "target_dte": 60, "contracts": 1}],
                        },
                    ],
                },
                policy_code=None,
                metrics={"sharpe_ratio": 1.9, "total_trades": 15},
                closed_trades=[],
            )

            with patch("server.main.store", tmp_store):
                top_resp = self.auth_client.get("/api/experiments/top?limit=10")
                self.assertEqual(top_resp.status_code, 200)
                comp_row = next(r for r in top_resp.json() if r["run_id"] == r_comp)
                subs = comp_row["config"]["sub_strategies"]
                self.assertEqual(len(subs[0]["legs"]), 2)
                self.assertEqual(subs[0]["legs"][0]["option_type"], "C")
                self.assertEqual(subs[0]["entry_filters"]["weekdays"], [0, 2, 4])
                self.assertEqual(subs[0]["exit_rules"]["profit_target_pct"], 0.65)
                self.assertEqual(len(comp_row["config"]["legs"]), 2)


if __name__ == "__main__":
    unittest.main()
