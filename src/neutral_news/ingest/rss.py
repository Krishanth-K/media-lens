"""
RSS Feed Polling Module for Neutral News.

Fetches and standardises article metadata (headline, article_url, published_at,
source_name) from configured RSS feeds.
"""

import time
from datetime import datetime, timezone

import feedparser
import httpx

# V1 Outlets as specified in IDEA.md
THE_HINDU_RSS_URL = "https://www.thehindu.com/news/national/feeder/default.rss"
INDIAN_EXPRESS_RSS_URL = "https://indianexpress.com/section/india/feed/"
TIMES_OF_INDIA_RSS_URL = "https://timesofindia.indiatimes.com/rssfeeds/-2128936835.cms"

RSS_FEEDS = {
    "The Hindu": THE_HINDU_RSS_URL,
    "Indian Express": INDIAN_EXPRESS_RSS_URL,
    "Times of India": TIMES_OF_INDIA_RSS_URL,
}

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def _infer_source_name(url: str, feed_title: str | None = None) -> str:
    """Infer the news source name from the URL or feed title."""
    for source_name, feed_url in RSS_FEEDS.items():
        if url == feed_url:
            return source_name

    url_lower = url.lower()
    if "thehindu.com" in url_lower:
        return "The Hindu"
    if "indianexpress.com" in url_lower:
        return "Indian Express"
    if "indiatimes.com" in url_lower:
        return "Times of India"
    if "ndtv.com" in url_lower or "ndtvnews" in url_lower:
        return "NDTV"

    return feed_title or "Unknown Source"


def _format_published_date(entry: feedparser.FeedParserDict) -> str:
    """Format a feedparser entry's published timestamp into an ISO 8601 UTC string."""
    pub_tuple = entry.get("published_parsed") or entry.get("updated_parsed")
    if pub_tuple and isinstance(pub_tuple, (time.struct_time, tuple)) and len(pub_tuple) >= 6:
        try:
            year, month, day, hour, minute, second = (int(pub_tuple[i]) for i in range(6))
            dt = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
            return dt.isoformat()
        except (TypeError, ValueError):
            pass

    pub_val = entry.get("published") or entry.get("updated") or ""
    if isinstance(pub_val, str):
        return pub_val
    return str(pub_val) if pub_val else ""


def fetch_url(url: str, timeout: float = 10.0, headers: dict | None = None) -> str | None:
    """Fetch raw text content from a URL using httpx.

    Args:
        url: The web page or feed URL to fetch.
        timeout: Request timeout in seconds.
        headers: Optional custom HTTP headers (defaults to DEFAULT_HEADERS).

    Returns:
        Response text content if successful, or None if the request failed.
    """
    if headers is None:
        headers = DEFAULT_HEADERS

    try:
        response = httpx.get(
            url,
            headers=headers,
            timeout=timeout,
            follow_redirects=True,
        )
        response.raise_for_status()
        return response.text
    except httpx.HTTPError as exc:
        print(f"[ERROR] Failed to fetch URL {url}: {exc}")
        return None


def poll_rss(url: str, source_name: str | None = None, timeout: float = 10.0) -> list[dict]:
    """Fetch and parse news articles from a single RSS feed URL.

    Args:
        url: The RSS feed URL to fetch.
        source_name: Optional explicit name of the news outlet.
        timeout: Request timeout in seconds.

    Returns:
        List of dicts, each containing headline, article_url, published_at, source_name.
    """
    raw_xml = fetch_url(url, timeout=timeout)
    if not raw_xml:
        return []

    feed = feedparser.parse(raw_xml)
    if feed.bozo and not feed.entries:
        print(f"[WARNING] Feed parsing warning/error for {url}: {feed.bozo_exception}")

    resolved_source = source_name or _infer_source_name(url, feed.feed.get("title"))

    articles = []
    for entry in feed.entries:
        headline = entry.get("title", "").strip()
        article_url = entry.get("link", "").strip()

        if not headline or not article_url:
            continue

        articles.append({
            "headline": headline,
            "article_url": article_url,
            "published_at": _format_published_date(entry),
            "source_name": resolved_source,
        })

    return articles


def poll_all_feeds(timeout: float = 10.0) -> list[dict]:
    """Poll all configured V1 RSS feeds and return a combined list of article metadata."""
    all_articles = []
    for source_name, url in RSS_FEEDS.items():
        articles = poll_rss(url=url, source_name=source_name, timeout=timeout)
        all_articles.extend(articles)
    return all_articles


def ingest_articles(conn=None, limit: int | None = None) -> int:
    """Fetch articles from all configured RSS feeds and insert new ones into the database.

    Args:
        conn: Optional active psycopg connection. If None, connects to DATABASE_URL and closes after completion.
        limit: Optional maximum number of articles to insert from the polled feeds.

    Returns:
        The total number of articles fetched and processed.
    """
    import sys
    import psycopg
    from psycopg import errors
    from neutral_news.config import DATABASE_URL
    from neutral_news.db.articles import insert_article

    articles = poll_all_feeds()
    print(f"[INGEST] Fetched {len(articles)} items across all RSS feeds.")
    if limit is not None:
        articles = articles[:limit]
        print(f"[INGEST] Limiting ingestion to {len(articles)} articles.")

    close_conn = False
    if conn is None:
        try:
            conn = psycopg.connect(DATABASE_URL)
            close_conn = True
        except psycopg.OperationalError as exc:
            print(f"\n[FATAL] Database connection failed or database is unavailable: {exc}")
            print("Please verify that Postgres is running (`make db-up`).")
            sys.exit(1)

    try:
        new_count = 0
        for article in articles:
            if insert_article(article, conn=conn):
                new_count += 1
        conn.commit()
        print(
            f"[INGEST] Saved {len(articles)} records to the database "
            f"({new_count} new, {len(articles) - new_count} duplicates skipped)."
        )
        return len(articles)
    except errors.LockNotAvailable as exc:
        print(f"\n[FATAL] Database lock contention: a table or row is locked by another process: {exc}")
        sys.exit(1)
    except errors.DeadlockDetected as exc:
        print(f"\n[FATAL] Database deadlock detected: {exc}")
        sys.exit(1)
    except psycopg.Error as exc:
        print(f"\n[FATAL] Database error ({exc.__class__.__name__}): {exc}")
        sys.exit(1)
    finally:
        if close_conn and conn is not None and not conn.closed:
            conn.close()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Poll and ingest RSS feeds for Neutral News.")
    parser.add_argument(
        "--ingest",
        action="store_true",
        help="Ingest polled articles into the database.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional limit on number of articles to ingest.",
    )
    args = parser.parse_args()

    if args.ingest:
        ingest_articles(limit=args.limit)
    else:
        print("Testing RSS feed poller...")
        results = poll_all_feeds()
        print(f"\nSuccessfully fetched total {len(results)} articles across all feeds.")
        if results:
            print("\nSample article record:")
            print(results[0])


if __name__ == "__main__":
    main()
