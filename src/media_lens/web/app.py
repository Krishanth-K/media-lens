"""FastAPI web application for Media Lens."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from media_lens.web.services import (
    get_event_detail_with_analysis,
    get_events_feed,
    get_sources_list,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"

app = FastAPI(
    title="Media Lens",
    description="An explainable news comparison platform — not a bias score, an evidence explorer.",
    version="1.0.0",
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def add_no_cache_for_dev(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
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
    return HTMLResponse(
        content=index_path.read_text(encoding="utf-8"),
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


# ------------------------------------------------------------------------------
# News & Event API Routes
# ------------------------------------------------------------------------------


@app.get("/api/events")
async def list_events(
    search: Optional[str] = Query(None, description="Search keyword in headlines or event titles"),
    source: Optional[str] = Query(None, description="Filter by source name"),
    multi_only: bool = Query(False, description="Only return events covered by multiple sources"),
    page: int = Query(1, ge=1, description="Page number"),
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
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to fetch events: {exc}")


@app.get("/api/events/{event_id}")
async def get_event(event_id: str):
    """Fetch deep event details, cross-source articles, quotes, missing context analysis, and related events."""
    try:
        data = get_event_detail_with_analysis(event_id)
        if not data:
            raise HTTPException(status_code=404, detail="Event not found.")
        return data
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to load event details: {exc}")


@app.get("/api/sources")
async def list_sources():
    """List available sources with their article counts."""
    try:
        return get_sources_list()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to fetch sources: {exc}")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("media_lens.web.app:app", host="0.0.0.0", port=8000, reload=True)
