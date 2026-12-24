from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from projects.researchpilot.service import app


class ResearchServiceTests(unittest.TestCase):
    def test_health_does_not_expose_credentials(self):
        with TestClient(app) as client:
            response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("api_key", response.text.lower())

    def test_requires_long_bearer_key_before_research(self):
        with (patch.dict(os.environ, {"RESEARCHPILOT_SERVICE_API_KEY": "short"}),
              TestClient(app) as client):
            response = client.post("/v1/research", json={"question": "hello"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("short", response.text)

    def test_rejects_wrong_bearer_key(self):
        with (patch.dict(os.environ, {"RESEARCHPILOT_SERVICE_API_KEY": "x" * 32}),
              TestClient(app) as client):
            response = client.post("/v1/research", json={"question": "hello"},
                                   headers={"Authorization": "Bearer " + "y" * 32})
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
