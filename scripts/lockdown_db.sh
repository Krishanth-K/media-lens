#!/usr/bin/env bash
set -euo pipefail

# One-time migration, written before the project was renamed to media-lens.
# It uses the old container and database names on purpose.

ROOT="/mnt/data/Dev/neutral-news"
cd "$ROOT"

# Refuse to run while the ingestion pipeline is active
if pgrep -f "python.*main\.py" >/dev/null 2>&1; then
  echo "ERROR: main.py appears to be running. Wait for it to finish before locking down Postgres."
  exit 1
fi

DUMP_FILE="/tmp/neutral_news_lockdown_$(date +%Y%m%d_%H%M%S).dump"
echo "[1/6] Dumping current neutral_news database to $DUMP_FILE ..."
docker exec neutral_news_db pg_dump -U postgres -d neutral_news -Fc > "$DUMP_FILE"
ls -lh "$DUMP_FILE"

echo "[2/6] Recording row counts before migration ..."
BEFORE_COUNTS=$(docker exec neutral_news_db psql -tAU postgres -d neutral_news -c "SELECT table_name, (xpath('/row/cnt/text()', query_to_xml(format('SELECT count(*) AS cnt FROM %I.%I', table_schema, table_name), false, true, '')))[1]::text::int AS row_count FROM information_schema.tables WHERE table_schema = 'public' ORDER BY table_name;")
echo "$BEFORE_COUNTS"

echo "[3/6] Generating strong passwords and updating .env / .env.web ..."
python3 - << 'PYEOF'
import re, secrets
from pathlib import Path

root = Path("/mnt/data/Dev/neutral-news")
pg_pw = secrets.token_urlsafe(24)
ro_pw = secrets.token_urlsafe(24)

env_path = root / ".env"
env_txt = env_path.read_text(encoding="utf-8")

if re.search(r"^POSTGRES_PASSWORD=", env_txt, flags=re.M):
    env_txt = re.sub(r"^POSTGRES_PASSWORD=.*$", f"POSTGRES_PASSWORD={pg_pw}", env_txt, flags=re.M)
else:
    env_txt = env_txt.rstrip() + f"\nPOSTGRES_PASSWORD={pg_pw}\n"

new_db_url = f"DATABASE_URL=postgresql://postgres:{pg_pw}@localhost:5433/neutral_news"
if re.search(r"^DATABASE_URL=", env_txt, flags=re.M):
    env_txt = re.sub(r"^DATABASE_URL=.*$", new_db_url, env_txt, flags=re.M)
else:
    env_txt = env_txt.rstrip() + f"\n{new_db_url}\n"

env_path.write_text(env_txt, encoding="utf-8")
env_path.chmod(0o600)

env_web = root / ".env.web"
env_web.write_text(f"DATABASE_URL=postgresql://media_lens_ro:{ro_pw}@db:5432/neutral_news\n", encoding="utf-8")
env_web.chmod(0o600)
print("Updated .env and .env.web (mode 0600)")
PYEOF

echo "[4/6] Recreating neutral_news_db bound to 127.0.0.1:5433 with named volume neutral_news_pgdata ..."
docker stop neutral_news_web 2>/dev/null || true
docker rm -f neutral_news_web 2>/dev/null || true
docker stop neutral_news_db
docker rm neutral_news_db
docker compose up -d db

echo "Waiting for Postgres health..."
for i in $(seq 1 30); do
  if docker exec neutral_news_db psql -U postgres -d neutral_news -c "SELECT 1" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done
docker exec neutral_news_db psql -U postgres -d neutral_news -c "SELECT 1"

echo "[5/6] Restoring database dump and verifying row counts ..."
docker exec -i neutral_news_db pg_restore -U postgres -d neutral_news --no-owner --no-privileges --clean --if-exists < "$DUMP_FILE"
AFTER_COUNTS=$(docker exec neutral_news_db psql -tAU postgres -d neutral_news -c "SELECT table_name, (xpath('/row/cnt/text()', query_to_xml(format('SELECT count(*) AS cnt FROM %I.%I', table_schema, table_name), false, true, '')))[1]::text::int AS row_count FROM information_schema.tables WHERE table_schema = 'public' ORDER BY table_name;")
echo "$AFTER_COUNTS"
if [ "$BEFORE_COUNTS" != "$AFTER_COUNTS" ]; then
  echo "ERROR: Row counts mismatch! Keeping dump at $DUMP_FILE"
  exit 1
fi
rm -f "$DUMP_FILE"

echo "[6/6] Creating read-only media_lens_ro role and starting neutral_news_web ..."
python3 - << 'PYEOF'
import subprocess
from pathlib import Path

env_web = Path("/mnt/data/Dev/neutral-news/.env.web").read_text(encoding="utf-8").strip()
ro_pw = env_web.split("://media_lens_ro:", 1)[1].split("@db:", 1)[0]

sql = f"""
CREATE ROLE media_lens_ro WITH LOGIN PASSWORD '{ro_pw}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION CONNECTION LIMIT 15;
ALTER ROLE media_lens_ro SET statement_timeout = '5s';
REVOKE ALL ON DATABASE neutral_news FROM media_lens_ro;
GRANT CONNECT ON DATABASE neutral_news TO media_lens_ro;
REVOKE ALL ON SCHEMA public FROM media_lens_ro;
GRANT USAGE ON SCHEMA public TO media_lens_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO media_lens_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public GRANT SELECT ON TABLES TO media_lens_ro;
"""
subprocess.run(
    ["docker", "exec", "-i", "neutral_news_db", "psql", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "neutral_news"],
    input=sql, text=True, check=True,
)
PYEOF

systemctl --user disable --now neutral-news-web.service 2>/dev/null || true
docker compose up -d --no-build web
echo "DONE! Postgres is now locked to 127.0.0.1:5433 and web is running in neutral_news_web."
