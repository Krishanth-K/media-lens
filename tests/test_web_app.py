"""Unit tests for Media Lens web API and services."""

from __future__ import annotations

import unittest
from fastapi.testclient import TestClient

from media_lens.web.app import API_RATE_LIMIT_MAX_REQUESTS, app, rate_limiter


class TestWebAPI(unittest.TestCase):
    """Test suite for FastAPI endpoints."""

    def setUp(self):
        rate_limiter.reset()
        self.client = TestClient(app)

    def test_serve_index_html_and_security_headers(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Media Lens", response.text)
        self.assertIn("Evidence Explorer", response.text)
        self.assertNotIn("tab-debug", response.text)
        self.assertNotIn("view-debug", response.text)
        self.assertEqual(response.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(response.headers.get("x-frame-options"), "DENY")
        self.assertIn("default-src", response.headers.get("content-security-policy", ""))

    def test_no_inline_event_handlers(self):
        """The Content-Security-Policy blocks inline handlers such as onclick="..."."""
        for path in ("/", "/static/js/app.js"):
            self.assertNotRegex(self.client.get(path).text, r"\son[a-z]+=[\"']")

    def test_healthz(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_api_events_feed(self):
        response = self.client.get("/api/events?page=1&page_size=5")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("events", data)
        self.assertIn("pagination", data)

    def test_api_event_invalid_uuid(self):
        response = self.client.get("/api/events/not-a-uuid")
        self.assertEqual(response.status_code, 400)

    def test_api_sources_list(self):
        response = self.client.get("/api/sources")
        self.assertEqual(response.status_code, 200)
        sources = response.json()
        self.assertIsInstance(sources, list)

    def test_rate_limit_api(self):
        headers = {"cf-connecting-ip": "203.0.113.10"}
        for _ in range(API_RATE_LIMIT_MAX_REQUESTS):
            r = self.client.get("/api/sources", headers=headers)
            self.assertEqual(r.status_code, 200)
        r = self.client.get("/api/sources", headers=headers)
        self.assertEqual(r.status_code, 429)
        self.assertIn("retry-after", r.headers)

    def test_admin_and_docs_endpoints_disabled(self):
        for method, path in [
            ("GET", "/api/debug/stats"),
            ("GET", "/api/debug/targets"),
            ("GET", "/api/debug/articles"),
            ("GET", "/api/debug/tables/articles"),
            ("POST", "/api/debug/run/run"),
            ("GET", "/api/debug/tasks"),
            ("GET", "/api/debug/tasks/123"),
            ("GET", "/docs"),
            ("GET", "/redoc"),
            ("GET", "/openapi.json"),
        ]:
            response = self.client.request(method, path)
            self.assertEqual(response.status_code, 404, f"{method} {path} should be 404")


if __name__ == "__main__":
    unittest.main()
