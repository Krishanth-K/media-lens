"""Unit tests for Media Lens web API and services."""

from __future__ import annotations

import unittest
from fastapi.testclient import TestClient

from media_lens.web.app import app


class TestWebAPI(unittest.TestCase):
    """Test suite for FastAPI endpoints."""

    def setUp(self):
        self.client = TestClient(app)

    def test_serve_index_html(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Media Lens", response.text)
        self.assertIn("Evidence Explorer", response.text)

    def test_api_events_feed(self):
        response = self.client.get("/api/events?page=1&page_size=5")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("events", data)
        self.assertIn("pagination", data)
        self.assertGreater(len(data["events"]), 0)

    def test_api_sources_list(self):
        response = self.client.get("/api/sources")
        self.assertEqual(response.status_code, 200)
        sources = response.json()
        self.assertIsInstance(sources, list)

    def test_debug_page_is_gone(self):
        self.assertNotIn("debug", self.client.get("/").text.lower())
        for method, path in [
            ("GET", "/api/debug/stats"),
            ("GET", "/api/debug/articles"),
            ("GET", "/api/debug/tables/articles"),
            ("GET", "/api/debug/targets"),
            ("POST", "/api/debug/run/test"),
            ("GET", "/api/debug/tasks"),
            ("GET", "/api/debug/tasks/123"),
        ]:
            response = self.client.request(method, path)
            self.assertEqual(response.status_code, 404, f"{method} {path} should be 404")


if __name__ == "__main__":
    unittest.main()
