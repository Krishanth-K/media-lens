"""Database query services for the Neutral News / Media Lens web application."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Dict, List, Optional
from contextlib import contextmanager
import psycopg
from psycopg_pool import ConnectionPool

from neutral_news.analyse.analysis import analyse_event
from neutral_news.config import DATABASE_URL
from neutral_news.db.articles import (
    get_all_events,
    get_articles_for_event,
    get_event_analysis,
    get_event_explanation,
    retrieve_entities_by_article_id,
    retrieve_quotes_for_event,
)


_pool: Optional[ConnectionPool] = None


def open_pool() -> None:
    """Initialize the bounded PostgreSQL connection pool."""
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            conninfo=DATABASE_URL,
            min_size=1,
            max_size=10,
            timeout=5.0,
            max_idle=300.0,
            open=True,
        )


def close_pool() -> None:
    """Close the PostgreSQL connection pool cleanly."""
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def _get_conn():
    if _pool is None:
        open_pool()
    with _pool.connection() as conn:
        yield conn


def get_events_feed(
    search: Optional[str] = None,
    source: Optional[str] = None,
    multi_source_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """Fetch paginated events for the main news feed with metadata and source badges."""
    offset = max(0, (page - 1) * page_size)

    with _get_conn() as conn:
        with conn.cursor() as cur:
            # Query events with aggregated source names and article counts
            base_query = """
                SELECT 
                    e.id,
                    e.title,
                    e.created_at,
                    COUNT(DISTINCT a.id) as article_count,
                    ARRAY_AGG(DISTINCT a.source_name) FILTER (WHERE a.source_name IS NOT NULL) as sources,
                    MIN(a.published_at) as earliest_pub,
                    MAX(a.published_at) as latest_pub,
                    COUNT(DISTINCT q.id) as quote_count,
                    COUNT(DISTINCT ent.id) as entity_count
                FROM events e
                JOIN event_articles ea ON ea.event_id = e.id
                JOIN articles a ON ea.article_id = a.id
                LEFT JOIN quotes q ON q.article_id = a.id
                LEFT JOIN entities ent ON ent.article_id = a.id
            """

            conditions = []
            params: list[Any] = []

            if search and search.strip():
                conditions.append("(e.title ILIKE %s OR a.headline ILIKE %s)")
                term = f"%{search.strip()}%"
                params.extend([term, term])

            if source and source.strip() and source.lower() != "all":
                conditions.append("a.source_name = %s")
                params.append(source.strip())

            if conditions:
                base_query += " WHERE " + " AND ".join(conditions)

            base_query += """
                GROUP BY e.id, e.title, e.created_at
            """

            if multi_source_only:
                base_query += " HAVING COUNT(DISTINCT a.source_name) > 1"

            # Total count query using CTE
            count_query = f"WITH event_list AS ({base_query}) SELECT COUNT(*) FROM event_list;"
            cur.execute(count_query, params)
            total_items = cur.fetchone()[0]

            # Fetch paginated items, sorting by multi-source first then latest publication/creation
            data_query = f"""
                WITH event_list AS ({base_query})
                SELECT 
                    id,
                    title,
                    created_at,
                    article_count,
                    sources,
                    earliest_pub,
                    latest_pub,
                    quote_count,
                    entity_count,
                    CARDINALITY(sources) as source_count
                FROM event_list
                ORDER BY source_count DESC, COALESCE(latest_pub, created_at) DESC
                LIMIT %s OFFSET %s;
            """
            cur.execute(data_query, params + [page_size, offset])
            rows = cur.fetchall()

            events = []
            for r in rows:
                events.append({
                    "id": str(r[0]),
                    "title": r[1],
                    "created_at": r[2].isoformat() if r[2] else None,
                    "article_count": r[3],
                    "sources": sorted(list(r[4] or [])),
                    "source_count": len(r[4] or []),
                    "earliest_pub": r[5].isoformat() if r[5] else None,
                    "latest_pub": r[6].isoformat() if r[6] else None,
                    "quote_count": r[7],
                    "entity_count": r[8],
                })

            total_pages = (total_items + page_size - 1) // page_size if total_items > 0 else 1

            return {
                "events": events,
                "pagination": {
                    "page": page,
                    "page_size": page_size,
                    "total_items": total_items,
                    "total_pages": total_pages,
                    "has_next": page < total_pages,
                    "has_prev": page > 1,
                },
            }


def get_event_detail_with_analysis(event_id: str) -> Optional[dict[str, Any]]:
    """Fetch complete event information, articles, quotes, entities, analysis, and related news."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            # 1. Fetch Event metadata
            cur.execute(
                """
                SELECT id, title, created_at, updated_at
                FROM events
                WHERE id = %s;
                """,
                (event_id,),
            )
            event_row = cur.fetchone()
            if not event_row:
                return None

            event = {
                "id": str(event_row[0]),
                "title": event_row[1],
                "created_at": event_row[2].isoformat() if event_row[2] else None,
                "updated_at": event_row[3].isoformat() if event_row[3] else None,
            }

            # 2. Fetch all Articles for this event
            cur.execute(
                """
                SELECT 
                    a.id,
                    a.source_name,
                    a.headline,
                    a.article_url,
                    a.published_at,
                    a.authors,
                    a.full_text,
                    a.scrape_status,
                    a.scraped_at
                FROM event_articles ea
                JOIN articles a ON ea.article_id = a.id
                WHERE ea.event_id = %s
                ORDER BY a.source_name ASC, a.published_at ASC NULLS LAST;
                """,
                (event_id,),
            )
            article_rows = cur.fetchall()
            articles = []
            article_ids = []
            for ar in article_rows:
                aid = str(ar[0])
                article_ids.append(aid)
                # Compute snippet preview
                full_text = ar[6] or ""
                snippet = full_text[:350] + "..." if len(full_text) > 350 else full_text
                articles.append({
                    "id": aid,
                    "source_name": ar[1],
                    "headline": ar[2],
                    "article_url": ar[3],
                    "published_at": ar[4].isoformat() if ar[4] else None,
                    "authors": ar[5] or [],
                    "snippet": snippet,
                    "full_text_length": len(full_text),
                    "scrape_status": ar[7],
                    "scraped_at": ar[8].isoformat() if ar[8] else None,
                })

            # 3. Fetch Quotes for this event
            cur.execute(
                """
                SELECT 
                    q.id,
                    q.article_id,
                    a.source_name,
                    q.quote_text,
                    q.speaker,
                    q.role,
                    q.created_at
                FROM quotes q
                JOIN articles a ON q.article_id = a.id
                WHERE q.article_id = ANY(%s)
                ORDER BY a.source_name, q.created_at ASC;
                """,
                (article_ids,),
            )
            quote_rows = cur.fetchall()
            quotes = []
            for qr in quote_rows:
                quotes.append({
                    "id": str(qr[0]),
                    "article_id": str(qr[1]),
                    "source_name": qr[2],
                    "quote_text": qr[3],
                    "speaker": qr[4] or "Unidentified speaker",
                    "role": qr[5] or "other",
                    "created_at": qr[6].isoformat() if qr[6] else None,
                })

            # 4. Fetch Entities for this event
            cur.execute(
                """
                SELECT 
                    e.id,
                    e.article_id,
                    a.source_name,
                    e.text,
                    e.label
                FROM entities e
                JOIN articles a ON e.article_id = a.id
                WHERE e.article_id = ANY(%s)
                ORDER BY e.text ASC;
                """,
                (article_ids,),
            )
            entity_rows = cur.fetchall()
            entities = []
            for er in entity_rows:
                entities.append({
                    "id": str(er[0]),
                    "article_id": str(er[1]),
                    "source_name": er[2],
                    "text": er[3],
                    "label": er[4],
                })

            # 5. Compute Analysis (use live analysis for latest accurate metrics)
            analysis = analyse_event(event_id, conn=conn)

            # 6. Fetch Related Events (events sharing similar timeline or entities)
            cur.execute(
                """
                SELECT 
                    e2.id,
                    e2.title,
                    COUNT(ea2.article_id) as article_count,
                    ARRAY_AGG(DISTINCT a2.source_name) as sources,
                    MAX(a2.published_at) as latest_pub,
                    e2.created_at
                FROM events e2
                JOIN event_articles ea2 ON ea2.event_id = e2.id
                JOIN articles a2 ON ea2.article_id = a2.id
                WHERE e2.id != %s
                GROUP BY e2.id, e2.title, e2.created_at
                ORDER BY COUNT(ea2.article_id) DESC, e2.created_at DESC
                LIMIT 4;
                """,
                (event_id,),
            )
            related_rows = cur.fetchall()
            related_events = []
            for rr in related_rows:
                related_events.append({
                    "id": str(rr[0]),
                    "title": rr[1],
                    "article_count": rr[2],
                    "sources": sorted(list(rr[3] or [])),
                    "latest_pub": rr[4].isoformat() if rr[4] else None,
                })

            # 7. Fetch LLM explanation (if already generated)
            explanation = get_event_explanation(event_id, conn=conn)

            return {
                "event": event,
                "articles": articles,
                "quotes": quotes,
                "entities": entities,
                "analysis": analysis,
                "explanation": explanation,
                "related_events": related_events,
            }


def get_sources_list() -> list[dict[str, Any]]:
    """Return available news sources and their article counts."""
    with _get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT source_name, COUNT(*) as count, MAX(published_at) as latest_published
                FROM articles
                GROUP BY source_name
                ORDER BY count DESC;
                """
            )
            rows = cur.fetchall()
            return [
                {
                    "name": r[0],
                    "count": r[1],
                    "latest_published": r[2].isoformat() if r[2] else None,
                }
                for r in rows
            ]
