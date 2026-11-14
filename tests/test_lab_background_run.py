import base64
import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backtester.experiment_store import ExperimentStore
from server import main as server_main
from server.auth import BASIC_AUTH_PASSWORD, BASIC_AUTH_USER


class TestLabBackgroundRun(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_lab.db")
        self.test_store = ExperimentStore(db_path=self.db_path)

        auth_b64 = base64.b64encode(f"{BASIC_AUTH_USER}:{BASIC_AUTH_PASSWORD}".encode()).decode()
        self.auth_headers = {"Authorization": f"Basic {auth_b64}"}
        self.client = TestClient(server_main.app, headers=self.auth_headers)

        # Reset LabRunManager state between tests
        with server_main.lab_manager._lock:
            server_main.lab_manager._current_job = None
            server_main.lab_manager._cancel_event = None
            server_main.lab_manager._subscribers.clear()

    def tearDown(self):
        with server_main.lab_manager._lock:
            if server_main.lab_manager._cancel_event:
                server_main.lab_manager._cancel_event.set()
            server_main.lab_manager._current_job = None
        self.tmp_dir.cleanup()

    def test_start_poll_intermediate_and_complete(self):
        gate = threading.Event()
        gen1_ready = threading.Event()

        def fake_sweep(**kwargs):
            cb = kwargs["progress_callback"]
            cb({"iteration": 0, "status": "BASELINE_RUN", "hypothesis": "Baseline"})
            cb({
                "iteration": 0,
                "status": "ITERATION_RESULT",
                "result": {"iteration": 0, "run_id": 101, "sharpe_ratio": 1.1, "is_baseline": True},
            })
            gen1_ready.set()
            gate.wait(timeout=5)
            final = [
                {"iteration": 0, "run_id": 101, "sharpe_ratio": 1.1, "is_baseline": True},
                {"iteration": 1, "run_id": 102, "sharpe_ratio": 1.5, "is_baseline": False, "is_best_in_session": True},
            ]
            cb({"status": "FINISHED", "total_runs": 2})
            return final

        with patch.object(server_main, "store", self.test_store), \
             patch.object(server_main.orchestrator, "run_autonomous_sweep", side_effect=fake_sweep):
            res = self.client.post(
                "/api/research/sweep/start",
                json={"goal_prompt": "Test Background Goal", "max_iterations": 2},
            )
            self.assertEqual(res.status_code, 200)
            start_data = res.json()
            self.assertEqual(start_data["status"], "RUNNING")
            self.assertTrue(start_data["session_id"])

            # Starting a second sweep while running returns 409
            conflict = self.client.post(
                "/api/research/sweep/start",
                json={"goal_prompt": "Duplicate", "max_iterations": 1},
            )
            self.assertEqual(conflict.status_code, 409)

            self.assertTrue(gen1_ready.wait(timeout=3))
            mid = self.client.get("/api/research/sweep/latest").json()
            self.assertEqual(mid["status"], "RUNNING")
            self.assertEqual(len(mid["results"]), 1)
            self.assertEqual(mid["results"][0]["run_id"], 101)

            gate.set()
            for _ in range(30):
                done = self.client.get("/api/research/sweep/latest").json()
                if done["status"] == "COMPLETED":
                    break
                time.sleep(0.05)

            self.assertEqual(done["status"], "COMPLETED")
            self.assertEqual(len(done["results"]), 2)
            self.assertEqual(done["results"][1]["run_id"], 102)

    def test_websocket_disconnect_does_not_cancel_background_sweep(self):
        ws_disconnected = threading.Event()
        completed_flag = threading.Event()

        def fake_sweep(**kwargs):
            cancel_event = kwargs["cancel_event"]
            cb = kwargs["progress_callback"]
            cb({"iteration": 1, "status": "HYPOTHESIZING"})
            # Wait until client WebSocket has disconnected
            ws_disconnected.wait(timeout=3)
            time.sleep(0.05)
            # Must NOT be cancelled just because WS disconnected
            self.assertFalse(cancel_event.is_set())
            res = [{"iteration": 1, "run_id": 201, "sharpe_ratio": 1.4}]
            cb({"status": "FINISHED", "total_runs": 1})
            completed_flag.set()
            return res

        with patch.object(server_main, "store", self.test_store), \
             patch.object(server_main.orchestrator, "run_autonomous_sweep", side_effect=fake_sweep):
            with self.client.websocket_connect("/ws/research/sweep") as ws:
                ws.send_text(json.dumps({"goal_prompt": "WS Disconnect Test", "max_iterations": 1}))
                msg = ws.receive_json()
                self.assertEqual(msg["type"], "SESSION_CREATED")
            # WS closed here
            ws_disconnected.set()

            self.assertTrue(completed_flag.wait(timeout=3))
            for _ in range(30):
                latest = self.client.get("/api/research/sweep/latest").json()
                if latest["status"] == "COMPLETED":
                    break
                time.sleep(0.05)
            self.assertEqual(latest["status"], "COMPLETED")
            self.assertEqual(len(latest["results"]), 1)

    def test_stop_endpoint_cancels_running_sweep(self):
        started = threading.Event()

        def fake_sweep(**kwargs):
            cancel_event = kwargs["cancel_event"]
            started.set()
            for _ in range(100):
                if cancel_event.is_set():
                    break
                time.sleep(0.02)
            return [{"iteration": 0, "run_id": 301, "sharpe_ratio": 0.9}]

        with patch.object(server_main, "store", self.test_store), \
             patch.object(server_main.orchestrator, "run_autonomous_sweep", side_effect=fake_sweep):
            res = self.client.post("/api/research/sweep/start", json={"goal_prompt": "Stop Test"})
            self.assertEqual(res.status_code, 200)
            self.assertTrue(started.wait(timeout=3))

            stop_res = self.client.post("/api/research/sweep/stop")
            self.assertEqual(stop_res.status_code, 200)
            self.assertTrue(stop_res.json()["stopped"])

            for _ in range(30):
                latest = self.client.get("/api/research/sweep/latest").json()
                if latest["status"] == "CANCELLED":
                    break
                time.sleep(0.05)
            self.assertEqual(latest["status"], "CANCELLED")
            self.assertEqual(len(latest["results"]), 1)

    def test_db_fallback_reconstructs_latest_lab_session(self):
        s_id = self.test_store.create_session("DB Fallback Goal", session_id="sess_fallback_1")
        h_id = self.test_store.save_hypothesis(s_id, "Hypo 1", generation=1)
        run_id = self.test_store.save_run_result(
            hypothesis_id=h_id,
            config_dict={"symbol": "SPX", "legs": []},
            policy_code=None,
            metrics={"sharpe_ratio": 1.75, "cagr": 12.5, "max_drawdown_pct": 6.2, "win_rate": 0.72, "total_trades": 24},
            closed_trades=[],
            shock_results=[],
        )
        self.test_store.mark_best_run(s_id, run_id)
        self.test_store.update_session_status(s_id, "COMPLETED")

        with patch.object(server_main, "store", self.test_store):
            latest = self.client.get("/api/research/sweep/latest").json()
            self.assertEqual(latest["session_id"], s_id)
            self.assertEqual(latest["status"], "COMPLETED")
            self.assertEqual(latest["goal_prompt"], "DB Fallback Goal")
            self.assertEqual(len(latest["results"]), 1)
            self.assertEqual(latest["results"][0]["run_id"], run_id)
            self.assertTrue(latest["results"][0]["is_best_in_session"])


if __name__ == "__main__":
    unittest.main()
