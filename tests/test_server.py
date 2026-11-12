import unittest
import base64
from fastapi.testclient import TestClient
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


if __name__ == "__main__":
    unittest.main()
