# Hosting & Security Guide (Media Lens)

This document describes the production hosting architecture for **Media Lens** (`https://neutral-news.me`) running on a personal Linux laptop (`hp`), every security hardening change applied, and the remaining manual steps.

> **Names:** the project was renamed from `neutral-news` to `media-lens`. The domain (`neutral-news.me`), Cloudflare tunnel and its service, the folder on `hp`, the `neutral_news_pgdata` volume and the live database name still use the old name, because they refer to things that already exist. Until `hp` is updated to this version, its containers are also still called `neutral_news_db` and `neutral_news_web`. `scripts/lockdown_db.sh` was a one-time migration written for the old names.

---

## Architecture Overview

```mermaid
flowchart LR
    U[Public Visitors] -->|HTTPS| CF[Cloudflare Edge / WAF / Rate Limit]
    CF -->|QUIC Tunnel| T["cloudflared (neutral-news-tunnel.service)"]
    T -->|http://127.0.0.1:8000| W["media_lens_web (Read-Only Docker Container)"]
    W -->|"media_lens_ro (SELECT only, pooled)"| DB[("media_lens_db (pgvector/pgvector:pg16)")]
    CLI["Local Pipeline CLI (main.py / make run)"] -->|"127.0.0.1:5433 (postgres admin)"| DB
    CLI -.->|Offline only| G[Gemini API]
```

Key design principles:

- **Zero public admin surface:** The web app is strictly read-only. No pipeline triggers, task logs, or table explorers exist on the public site.
- **No LLM calls in the web tier:** Visitors read precomputed articles, quotes, missing-context matrices, and explanations from PostgreSQL. `GEMINI_API_KEY` is never loaded into the web container, so visitors cannot consume API quota and no BYO-API-key system is needed.
- **Least privilege everywhere:** The web container runs as non-root UID `10001`, on a read-only filesystem with all Linux capabilities dropped, zero host mounts, and a read-only PostgreSQL role (`media_lens_ro`).
- **Loopback-only host ports:** Neither port `8000` (web) nor port `5433` (Postgres, after DB lockdown) is exposed to LAN/Wi-Fi. Only `cloudflared` reaches `127.0.0.1:8000`, and only local CLI scripts reach `127.0.0.1:5433`.

---

## Security Changes Applied

### 1. Removed Admin/Debug Panel (Closed Critical Unauthenticated RCE)

Previously, the app exposed an unauthenticated `Pipeline & Debug` UI (`#debug`) and backend routes under `/api/debug/*`. Most critically, `POST /api/debug/run/{target}` forwarded arbitrary user-supplied `args` directly into `make` as the host user (`krish`), and the `Makefile` evaluated `RUN_ARGS` via `$(eval ...)`.

Changes made:

- Deleted `src/media_lens/web/tasks.py` (background `make` subprocess runner).
- Removed all `/api/debug/*` routes from `src/media_lens/web/app.py`:
  - `GET /api/debug/stats`
  - `GET /api/debug/articles`
  - `GET /api/debug/tables/{table_name}`
  - `GET /api/debug/targets`
  - `POST /api/debug/run/{target}`
  - `GET /api/debug/tasks`
  - `GET /api/debug/tasks/{task_id}`
- Removed `get_database_stats()`, `get_debug_articles_table()`, and `get_raw_table_sample()` from `src/media_lens/web/services.py`.
- Removed the `#tab-debug` navigation tab and `#view-debug` section from `src/media_lens/web/templates/index.html`.
- Removed `state.debug`, `#debug` routing, debug listeners, and debug rendering functions from `src/media_lens/web/static/js/app.js`.
- Updated `tests/test_web_app.py` to assert all `/api/debug/*` and doc endpoints return `404`.

### 2. Eliminated API Key Leak in Logs

- Removed `print("API key pool, ", GEMINI_API_KEY_POOL)` from `src/media_lens/config.py`.
- **Action recommended:** If you believe the old `/api/debug/tasks` endpoint could have been accessed while the tunnel was live, rotate `GEMINI_API_KEY` in Google AI Studio.

### 3. Hardened FastAPI (`src/media_lens/web/app.py`)

- Disabled public API schema endpoints: `docs_url=None`, `redoc_url=None`, `openapi_url=None`.
- Removed unnecessary wildcard CORS (`allow_origins=["*"]` with `allow_credentials=True`); the frontend is served from the same origin.
- Added security response headers on all responses:
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy: strict-origin-when-cross-origin`
  - `Content-Security-Policy` restricting scripts to `'self'` and `https://unpkg.com`, fonts/styles to `'self'` and Google Fonts, images to `'self'`/`data:`, `frame-ancestors 'none'`, `base-uri 'self'`, and `form-action 'self'`.
- Added strict input validation:
  - `event_id` on `GET /api/events/{event_id}` is validated as a `UUID` (`400` on invalid input).
  - Query parameter bounds on `GET /api/events` (`search` max 200 chars, `source` max 100 chars, `page` 1..1000, `page_size` 1..100).
- Replaced raw exception text in HTTP `500` responses with generic messages while logging tracebacks server-side via `logging`.
- Added `GET /healthz` for container health checks.
- Updated `__main__` entrypoint to bind `127.0.0.1:8000` without `--reload`.
- Added `safeUrl()` in `src/media_lens/web/static/js/app.js` so article links only render `http://` or `https://` URLs (defense-in-depth against `javascript:` URLs).

### 4. DoS & Connection Exhaustion Protection

- **Bounded PostgreSQL connection pool** (`src/media_lens/web/services.py`):
  - Replaced per-request `psycopg.connect(DATABASE_URL)` calls with `psycopg_pool.ConnectionPool(min_size=1, max_size=10, timeout=5.0, max_idle=300.0)` managed via FastAPI `lifespan`.
  - Added `psycopg-pool>=3.2.0,<4` to `requirements.txt` and `requirements-web.txt`.
- **In-app per-IP sliding-window rate limiter** (`src/media_lens/web/app.py`):
  - `/api/*`: `60` requests per `60s` per client IP.
  - `/`: `120` requests per `60s` per client IP.
  - Returns `429 Too Many Requests` with `Retry-After`.
  - Memory-bounded (`MAX_TRACKED_CLIENTS = 10_000`) with stale-key pruning.
  - Only trusts `CF-Connecting-IP` when arriving from a trusted proxy (loopback, Docker private bridge, or `testclient`).
- **Database-level query & connection caps** (on `media_lens_ro`):
  - `CONNECTION LIMIT 15`
  - `statement_timeout = '5s'`

### 5. PostgreSQL Lockdown & Read-Only Web Role

- Created least-privilege role **`media_lens_ro`**:
  - `NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION`
  - `CONNECT` on `neutral_news`, `USAGE` on schema `public`, `SELECT` on all current and future tables (`ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT SELECT ON TABLES TO media_lens_ro`).
  - No `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, or `CREATE` permissions.
- Created `.env.web` (gitignored, mode `0600`) containing **only** `DATABASE_URL` using `media_lens_ro` pointing to the internal Docker DNS name `db:5432` — **no `GEMINI_API_KEY`**.
- Updated `.gitignore` to ignore `.env.*`, `*.dump`, `*.sql`, and `data/`.
- Updated `docker-compose.yml` so `db`:
  - Binds exclusively to `127.0.0.1:5433:5432` (not `0.0.0.0:5433`).
  - Requires `${POSTGRES_PASSWORD}` from `.env` (no hardcoded `postgres` password).
  - Uses a named volume (`neutral_news_pgdata`) instead of an anonymous volume.
  - Sits on the internal Docker network `media_lens_internal`.
- Added `scripts/lockdown_db.sh` to safely migrate an existing database (`pg_dump` -> recreate `db` on `127.0.0.1:5433` with strong `POSTGRES_PASSWORD` & named volume -> `pg_restore` -> verify row counts -> recreate `media_lens_ro` -> bring up `media_lens_web`).

### 6. Container Isolation (`Dockerfile.web`, `.dockerignore`, `docker-compose.yml`)

- Built minimal `python:3.12-slim` image using `requirements-web.txt` (excludes PyTorch, spaCy, sentence-transformers, and Gemini SDK).
- `.dockerignore` excludes `.git`, `.env*`, dumps, tests, docs, and scripts from the build context.
- Container runs with:
  - Non-root user `appuser` (`10001:10001`)
  - `read_only: true` root filesystem + `tmpfs: [/tmp]`
  - `cap_drop: [ALL]`
  - `security_opt: [no-new-privileges:true]`
  - `mem_limit: 512m`, `cpus: "1.0"`, `pids_limit: 128`
  - **Zero host volume mounts**
  - Port published strictly on `127.0.0.1:8000:8000`
  - `--no-server-header` passed to `uvicorn`

### 7. Cloudflare Tunnel Cleanup & Persistence

- Removed the stale `neutral_news_tunnel` Docker container (which referenced a deleted tunnel ID `f0197c64-34db-4ced-a0f4-ebef36948a8b` and logged `Unauthorized: Tunnel not found`).
- Removed the obsolete `cloudflared` service from `docker-compose.yml`.
- Active tunnel `neutral-news-tunnel` (`79545f3f-7d2e-4287-bfaa-007dd3d8acc8`) runs via systemd user unit `~/.config/systemd/user/neutral-news-tunnel.service` (`Linger=yes`, auto-restart):
  ```
  /usr/bin/cloudflared tunnel --config /home/krish/.cloudflared/config.yml run neutral-news-tunnel
  ```
- Ingress config (`~/.cloudflared/config.yml`) routes **only** `neutral-news.me` -> `http://127.0.0.1:8000`, with a catch-all `http_status:404`. None of the host's other Docker services are exposed.

---

## Remaining Manual Steps

### 1. Update `cloudflared` (requires `sudo`)

`cloudflared` is installed via Arch `pacman` (`2026.7.1-1`; Cloudflare reports `2026.12.2` available). Update it when convenient:

```bash
sudo pacman -Syu cloudflared
systemctl --user restart neutral-news-tunnel.service
cloudflared --version
```

### 2. Run DB Lockdown Migration (if `main.py` was still running)

If `scripts/lockdown_db.sh` has not yet been executed (for example, because `main.py` was still running when these changes were applied), run it once the pipeline finishes:

```bash
cd /mnt/data/Dev/neutral-news
./scripts/lockdown_db.sh
```

It dumps the current database, switches `neutral_news_db` to `127.0.0.1:5433:5432` with a strong generated `POSTGRES_PASSWORD` and named volume `neutral_news_pgdata`, restores all rows, verifies counts, updates `.env` and `media_lens_ro`, and starts `media_lens_web`.

### 3. Add Cloudflare Dashboard Rate Limiting & WAF Rules (Free Tier)

In the Cloudflare Dashboard for `neutral-news.me`:

1. **Security -> WAF -> Rate limiting rules -> Create rule**:
   - Name: `Media Lens API limit`
   - If incoming requests match: `URI Path` `starts with` `/api/`
   - Rate: e.g. `30` requests per `10 seconds` (IP characteristic)
   - Action: `Block` (or `Managed Challenge`) for `1 minute`
2. **Security -> Bots**:
   - Enable **Bot Fight Mode** (optional; check that legitimate browsers work).
3. **SSL/TLS -> Overview**:
   - Keep **Full (strict)** or **Full** (tunnel handles origin TLS termination cleanly).
4. **Caching -> Cache Rules (optional, reduces laptop load)**:
   - Cache `/static/*` aggressively at the edge (e.g., 1 day).
   - Optionally cache `GET /api/sources` and `GET /api/events*` briefly (e.g., 30–60s) if you don't need instant freshness.

### 4. Rotate `GEMINI_API_KEY` (Recommended)

Rotate the key in Google AI Studio if you want to guarantee no exposure from before `config.py`'s debug `print` was removed.

---

## Day-to-Day Operations

### Web Server & Database (Docker)

```bash
cd /mnt/data/Dev/neutral-news
make web-build     # rebuild web image after code changes
make web-up        # start hardened web container (and db if needed)
make web-logs      # tail web container logs
make down          # stop db + web (keeps neutral_news_pgdata volume)
```

### Cloudflare Tunnel (systemd user service)

```bash
systemctl --user status neutral-news-tunnel.service
systemctl --user restart neutral-news-tunnel.service
journalctl --user -u neutral-news-tunnel.service -f
```

### Running the Ingestion Pipeline Offline

The pipeline runs locally via CLI (never through the web app):

```bash
cd /mnt/data/Dev/neutral-news
make run           # ingest -> scrape -> embed -> group
make extract
make extract-quotes
make analyse
make explain
```

---

## Verification Checklist

```bash
# 1. Public endpoints work
curl -sS -o /dev/null -w "GET / -> %{http_code}\n" https://neutral-news.me/
curl -sS -o /dev/null -w "GET /api/events -> %{http_code}\n" https://neutral-news.me/api/events
curl -sS -o /dev/null -w "GET /api/sources -> %{http_code}\n" https://neutral-news.me/api/sources

# 2. Admin & docs endpoints are gone
for p in /api/debug/stats /api/debug/targets /api/debug/articles /api/debug/tables/articles /docs /redoc /openapi.json; do
  printf "%s -> " "$p"
  curl -sS -o /dev/null -w "%{http_code}\n" "https://neutral-news.me$p"
done
curl -sS -X POST -o /dev/null -w "POST /api/debug/run/run -> %{http_code}\n" https://neutral-news.me/api/debug/run/run

# 3. Host ports are loopback-only
ss -tln | grep -E ":(8000|5433)\b"

# 4. Web container is hardened & read-only
docker inspect media_lens_web --format "User={{.Config.User}} ReadOnly={{.HostConfig.ReadonlyRootfs}} CapDrop={{.HostConfig.CapDrop}} SecurityOpt={{.HostConfig.SecurityOpt}} Mounts={{.Mounts}}"

# 5. Automated tests
PYTHONPATH=src python3 -m unittest tests/test_web_app.py -v
```

---

## Non-Security Hosting Caveats

- Because this runs on a laptop, sleep/suspend, Wi-Fi drops, or networks that block Cloudflare Tunnel will take `https://neutral-news.me` offline.
- Keep your laptop's other self-hosted services (Immich, OpenCloud, FileBrowser, Dozzle, Open-WebUI, Ollama, Syncthing) completely excluded from `~/.cloudflared/config.yml`.
- Back up `neutral_news_pgdata` periodically with `docker exec media_lens_db pg_dump -U postgres -Fc neutral_news > backup.dump`.
