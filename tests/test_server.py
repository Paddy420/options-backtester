import unittest
from fastapi.testclient import TestClient
from server.main import app

class TestServerEndpoints(unittest.TestCase):

    def setUp(self):
        self.client = TestClient(app)

    def test_health_check(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get("status"), "healthy")
        self.assertIn("agent_live", data)

    def test_policy_validation_endpoint(self):
        valid_policy = """
class SimpleExit:
    def evaluate(self, trade, quote_date, chain, market_data):
        return []
"""
        resp = self.client.post("/api/policies/validate", json={"policy_code": valid_policy})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json().get("valid"))

        bad_policy = "import os\n"
        resp_bad = self.client.post("/api/policies/validate", json={"policy_code": bad_policy})
        self.assertEqual(resp_bad.status_code, 200)
        self.assertFalse(resp_bad.json().get("valid"))

    def test_top_experiments_endpoint(self):
        response = self.client.get("/api/experiments/top")
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.json(), list)

if __name__ == "__main__":
    unittest.main()
