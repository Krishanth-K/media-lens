"""FastAPI web application for Media Lens."""

from __future__ import annotations

import ipaddress
import logging
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from media_lens.web.services import (
    close_pool,
    get_event_detail_with_analysis,
    get_events_feed,
    get_sources_list,
    open_pool,
)

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"

# Rate limiter settings (sliding window per client IP)
RATE_LIMIT_WINDOW_SECONDS = 60.0
API_RATE_LIMIT_MAX_REQUESTS = 60
PAGE_RATE_LIMIT_MAX_REQUESTS = 120
MAX_TRACKED_CLIENTS = 10_000

CSP_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://unpkg.com",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' data:",
    "connect-src 'self'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
])


class _SlidingWindowRateLimiter:
    """Thread-safe, memory-bounded per-IP sliding-window rate limiter."""

    def __init__(self, window_seconds: float = RATE_LIMIT_WINDOW_SECONDS, max_clients: int = MAX_TRACKED_CLIENTS):
        self.window = window_seconds
        self.max_clients = max_clients
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, limit: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window
        with self._lock:
            if len(self._hits) >= self.max_clients and key not in self._hits:
                # Prune stale keys first; if still full, drop oldest key.
                stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
                for k in stale:
                    del self._hits[k]
                if len(self._hits) >= self.max_clients:
                    oldest_key = next(iter(self._hits))
                    del self._hits[oldest_key]

            dq = self._hits.setdefault(key, deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                retry_after = max(1, int(self.window - (now - dq[0])) + 1)
                return False, retry_after

            dq.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


rate_limiter = _SlidingWindowRateLimiter()


def _client_ip(request: Request) -> str:
    # Only trust CF-Connecting-IP when arriving from local cloudflared (loopback / Docker bridge / testclient).
    peer = request.client.host if request.client else "unknown"
    trusted_proxy = peer == "testclient"
    if not trusted_proxy:
        try:
            addr = ipaddress.ip_address(peer)
            trusted_proxy = addr.is_loopback or addr.is_private
        except ValueError:
            trusted_proxy = False
    if trusted_proxy:
        cf_ip = request.headers.get("cf-connecting-ip", "").strip()
        if cf_ip and len(cf_ip) <= 45:
            return cf_ip
    return peer


@asynccontextmanager
async def lifespan(app: FastAPI):
    open_pool()
    try:
        yield
    finally:
        close_pool()


app = FastAPI(
    title="Media Lens",
    description="An explainable news comparison platform — not a bias score, an evidence explorer.",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


@app.middleware("http")
async def security_and_rate_limit(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/"):
        ip = _client_ip(request)
        allowed, retry_after = rate_limiter.allow(f"api:{ip}", API_RATE_LIMIT_MAX_REQUESTS)
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please slow down."},
                headers={"Retry-After": str(retry_after)},
            )
    elif path == "/":
        ip = _client_ip(request)
        allowed, retry_after = rate_limiter.allow(f"page:{ip}", PAGE_RATE_LIMIT_MAX_REQUESTS)
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please slow down."},
                headers={"Retry-After": str(retry_after)},
            )

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = CSP_POLICY
    if path == "/" or path.startswith("/static/"):
        # Let browsers keep a copy, but check for a newer one every time.
        response.headers["Cache-Control"] = "no-cache"
    return response


# Mount static files if directory exists
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
async def serve_index(request: Request):
    """Serve the single-page application."""
    index_path = TEMPLATES_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Template index.html not found.")
    return HTMLResponse(content=index_path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------
# Health Check (used by Docker / local monitoring)
# ------------------------------------------------------------------------------


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


# ------------------------------------------------------------------------------
# News & Event API Routes
# ------------------------------------------------------------------------------


@app.get("/api/events")
async def list_events(
    search: Optional[str] = Query(None, max_length=200, description="Search keyword in headlines or event titles"),
    source: Optional[str] = Query(None, max_length=100, description="Filter by source name"),
    multi_only: bool = Query(False, description="Only return events covered by multiple sources"),
    page: int = Query(1, ge=1, le=1000, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
):
    """Fetch paginated event feed."""
    try:
        data = get_events_feed(
            search=search,
            source=source,
            multi_source_only=multi_only,
            page=page,
            page_size=page_size,
        )
        return data
    except Exception:
        logger.exception("Failed to fetch events")
        raise HTTPException(status_code=500, detail="Failed to fetch events.")


@app.get("/api/events/{event_id}")
async def get_event(event_id: str):
    """Fetch deep event details, cross-source articles, quotes, missing context analysis, and related events."""
    try:
        UUID(event_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid event ID.")

    try:
        data = get_event_detail_with_analysis(event_id)
        if not data:
            raise HTTPException(status_code=404, detail="Event not found.")
        return data
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to load event details for %s", event_id)
        raise HTTPException(status_code=500, detail="Failed to load event details.")


@app.get("/api/sources")
async def list_sources():
    """List available sources with their article counts."""
    try:
        return get_sources_list()
    except Exception:
        logger.exception("Failed to fetch sources")
        raise HTTPException(status_code=500, detail="Failed to fetch sources.")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("media_lens.web.app:app", host="127.0.0.1", port=8000)
