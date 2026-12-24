# SEBI orders

One invocation imports listings for an inclusive date range, downloads pending main PDFs, and exits. Run it manually or from `crond`. The scraper is a separate service. This repository contains its [proposed API](docs/scraper.openapi.yaml), a [sample response](docs/example_orders.json) and an HTTP client.

## Run locally

Use Python 3.11+ and PostgreSQL 16. Run commands from the repository root.

1. Create a virtual environment and copy the example configuration.

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install .
   cp .env.example .env
   chmod 600 .env
   ```

2. Create the database and run the [setup SQL](sql/sebi_orders.sql) **once** as the database owner. The example assumes a local PostgreSQL role called `orders`. Adjust the role and host for your installation. The application never creates or alters tables.

   ```sh
   createdb -h localhost -U orders sebi_orders
   psql -X -v ON_ERROR_STOP=1 -h localhost -U orders -d sebi_orders -f sql/sebi_orders.sql
   ```

   If you already applied the four-table date-based SQL, reuse that database. For future schema changes, apply explicit SQL and update the corresponding models and tests.

3. Edit `.env` and configure the scraper before running a live import. Environment variables take priority over the file.

   | Setting | Purpose |
   | --- | --- |
   | `DATABASE_URL` | PostgreSQL URL for the same database used above. Both `postgresql://` and `postgresql+psycopg://` use Psycopg 3. |
   | `START_DATE` | First listing date to request, in YYYY-MM-DD format. Choose a range the scraper can return completely in one response. |
   | `SCRAPER_URL` | HTTPS base URL without the `/v1/orders` path. |
   | `SCRAPER_TOKEN` | Bearer token for the scraper only. |
   | `SCRAPER_TIMEOUT` | HTTP timeout in seconds, default 60. |
   | `STORAGE_ROOT` | Absolute, writable archive directory on a filesystem supporting hard links. |
   | `LOG_LEVEL` | Default INFO. |

4. Run one sync.

   ```sh
   .venv/bin/python -m ingestion.main
   ```

## Schedule

The [crontab example](crontab) runs at 08:00 and 20:00 in the cron host's timezone. Use `crontab -e` as the archive owner to add the line alongside existing jobs. Adjust the checkout path, log location and schedule first. On a UTC host use `30 2,14 * * *` for the same India times. A session-level PostgreSQL advisory lock skips overlapping runs. Use a direct connection or session pooling.

## Data flow

1. Read `sync_state.last_synced_date` or use `START_DATE` on the first run. Request all listings through today in Asia/Kolkata. Repeat the previous end date to catch later publications on the same day.

   ```http
   GET /v1/orders?from_date=2026-12-23&to_date=2026-12-24
   ```

2. Validate the response and load the category map once. Save listings, new main links and the end date in one transaction. The `source_id` uniquely identifies a listing. Replays preserve the original metadata. A later result can supply a missing main link. A complete empty response advances the date. An incomplete scrape must return an error.
3. Attempt each resource with `downloaded_at IS NULL` once, even if the scraper request failed. Only direct HTTPS links on sebi.gov.in and www.sebi.gov.in are accepted. Redirects are disabled. The maximum file size is 50 MiB. Each PDF must parse and contain at least one page.
4. Save the file at `sebi/orders/{order_id}/main.pdf` under the storage root. Record the storage key, SHA-256, byte count, media type and completion time in a separate transaction. A retry verifies an existing file before recording success. An existing file with a different checksum is left untouched.

A run returns 0 on success or overlap and 1 on failure. Failed downloads stay pending. A broken URL must be repaired on the pending resource. If a link appears after its listing has fallen outside the date range, pause scheduling and move `last_synced_date` back to the listing date to recheck it. Existing completed files are skipped.

Check progress in PostgreSQL.

```sql
SELECT * FROM sebi.sync_state;
SELECT file_status, count(*) FROM sebi.order_progress GROUP BY file_status;
```

## Code layout

| Directory | Responsibility |
| --- | --- |
| `common/` | Typed configuration, logging, SQLAlchemy engine, session factory and run lock |
| `models/` | Typed SQLAlchemy mappings and relationships |
| `repositories/` | Database access, bulk inserts and duplicate handling. Services own transactions. |
| `ingestion/` | Pydantic schemas, scraper client, ingestion and download services, entry point |
| `storage/` | Filesystem storage and checksum verification |
| `sql/` | PostgreSQL schema, indexes, seed data and progress view |

## Tests without a live scraper

HTTP is mocked. Files go into temporary directories. PostgreSQL tests use a separately created, randomly named database and remove it afterward. Set `TEST_DATABASE_URL` in the shell to a PostgreSQL maintenance database with a role allowed to create test databases. Without it the database tests are skipped.

```sh
.venv/bin/python -m pip install -e '.[test]'
export TEST_DATABASE_URL=postgresql://orders@localhost:5432/postgres
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

## Docker

The image runs the same single job. Keep the schedule on the host. Apply the SQL separately, set a database host reachable from the container, and set `STORAGE_ROOT=/var/lib/sebi-orders`. The archive mount must be writable by UID 10001.

```sh
docker build -t sebi-orders .
docker run --rm --env-file .env -v /var/lib/sebi-orders:/var/lib/sebi-orders sebi-orders
```
