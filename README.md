# SEBI orders

One invocation imports listings for an inclusive date range, archives pending main PDFs in an S3-compatible bucket, and exits. Run it manually or from `crond`. The scraper is a separate service. This repository contains its [proposed API](docs/scraper.openapi.yaml), a [sample response](docs/example_orders.json) and an HTTP client.

## Run locally

Use Python 3.11+, PostgreSQL 16 and an existing private S3-compatible bucket. Run commands from the repository root.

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

   **Existing installations** using the previous four-table schema should apply [the receipt upgrade](sql/upgrade_order_receipts.sql) once instead of running the setup again. Fresh installations already include these constraints.

   ```sh
   psql -X -v ON_ERROR_STOP=1 -h localhost -U orders -d sebi_orders -f sql/upgrade_order_receipts.sql
   ```

   If validation fails, the upgrade leaves the old constraints and data intact. Check the listed resource IDs against the archived files, repair any incomplete receipts and retry. The application never runs SQL upgrades automatically.

3. Edit `.env` and configure the scraper and [PDF bucket](#pdf-bucket) before running a live import. Environment variables take priority over the file.

   | Setting | Purpose |
   | --- | --- |
   | `DATABASE_URL` | PostgreSQL URL for the same database used above. Both `postgresql://` and `postgresql+psycopg://` use Psycopg 3. |
   | `START_DATE` | First listing date to request, in YYYY-MM-DD format. Choose a range the scraper can return completely in one response. |
   | `SCRAPER_URL` | HTTPS base URL without the `/v1/orders` path. |
   | `SCRAPER_TOKEN` | Bearer token for the scraper only. |
   | `SCRAPER_TIMEOUT` | HTTP timeout in seconds, default 60. |
   | `S3_BUCKET` | Required bucket name, without a URL or prefix. |
   | `S3_REGION` | Bucket signing region. Defaults to `us-east-1`. |
   | `S3_ENDPOINT_URL` | Leave empty for AWS. Set the service endpoint for other providers. |
   | `S3_ADDRESSING_STYLE` | `auto` by default, or `path` or `virtual`. |
   | `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Optional pair. Leave both empty for the standard Boto3 credential chain, such as an AWS role. |
   | `S3_SESSION_TOKEN` | Optional session token for temporary credentials supplied with the pair above. |
   | `LOG_LEVEL` | Default INFO. |

4. Run one sync.

   ```sh
   .venv/bin/python -m ingestion.main
   ```

## PDF bucket

Use a private bucket with read and write access limited to `sebi/orders/*`. The job uses `PutObject` and `GetObject`. It never creates buckets, lists objects, deletes files or sets public ACLs. Use a provider that enforces [conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html) with `If-None-Match: *`.

| Provider | Example region | Endpoint | Addressing |
| --- | --- | --- | --- |
| AWS S3 | `ap-south-1` or your bucket's region | Leave empty | `auto` |
| MinIO | `us-east-1` or your configured region | `https://minio.example.org` | `path` |
| Cloudflare R2 | `auto` | `https://<account-id>.r2.cloudflarestorage.com` | `path` |

Use the API endpoint without the bucket name. Use HTTPS for remote endpoints. HTTP is allowed for development on localhost or a loopback address. Keep credentials in the process environment or an untracked, protected `.env` file. The scraper token is used only for listing requests.

Each PDF uses the key `sebi/orders/{order_id}/main.pdf`. The database stores that key and the download receipt. Keep one bucket per archive. A retry that encounters an existing object reads it and checks the size and SHA-256. A mismatch leaves the resource pending and preserves the object.

**Switching from local storage** requires no schema change. Pause cron and wait for the running job to exit. If you already have completed downloads, copy the old archive's `sebi/orders/` directory to the same prefix in the bucket and verify its bytes against the recorded checksums before switching. Completed rows are skipped, so they will not be copied automatically. Keep the originals until verification succeeds. Replace `STORAGE_ROOT` with the S3 settings and reinstall dependencies or rebuild the image before restarting cron.

## Schedule

The [crontab example](crontab) runs at 08:00 and 20:00 in the cron host's timezone. Use `crontab -e` as the archive owner to add the line alongside existing jobs. Adjust the checkout path, log location and schedule first. On a UTC host use `30 2,14 * * *` for the same India times. A session-level PostgreSQL advisory lock skips overlapping runs. Use a direct connection or session pooling.

All database work runs on the connection holding the advisory lock. Scraper requests and SEBI downloads run outside database transactions. The job holds the pending row lock during the conditional bucket write or replay check to keep its URL stable until the receipt is recorded. If that connection drops, ingestion exits with an error on detecting the disconnect. The next cron run acquires a new lock and resumes from committed data.

## Data flow

1. Read `sync_state.last_synced_date` or use `START_DATE` on the first run. Request all listings through today in Asia/Kolkata. Repeat the previous end date to catch later publications on the same day.

   ```http
   GET /v1/orders?from_date=2026-12-23&to_date=2026-12-24
   ```

2. Validate the response and load the category map once. Save listings, new or corrected main links and the end date in one transaction. The `source_id` uniquely identifies a listing. Replays preserve the original metadata. A later result can supply a missing main link or replace the URL of a pending download. A missing link never clears an existing URL. A main URL outside the allowed SEBI hosts fails validation for the range. A complete empty response advances the date. An incomplete scrape must return an error.
3. Attempt each resource with `downloaded_at IS NULL` once, even if the scraper request failed. Only direct HTTPS links on sebi.gov.in and www.sebi.gov.in are accepted. Redirects are disabled. The maximum file size is 50 MiB. Each PDF must parse and contain at least one page.
4. After fetching the PDF, lock the pending row and confirm the URL still matches before uploading the bytes directly to the configured bucket. If the URL changed during transfer, discard those bytes and retry the updated link on a later run. Record the nonblank storage key, SHA-256, byte count, media type and completion time together. Pending rows have all five fields null. Failed uploads are retried on the next run.

A run returns 0 on success or overlap and 1 on failure. Failed downloads stay pending. When the scraper supplies a corrected URL for a pending resource, the same run tries it. Completed downloads keep their original URL and file. If a link appears after its listing has fallen outside the date range, pause scheduling and move `last_synced_date` back to the listing date to recheck it.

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
| `storage/` | S3 client, conditional writes, reads and checksum verification |
| `sql/` | PostgreSQL schema, indexes, seed data and progress view |

## Tests without a live scraper

The scraper and SEBI responses are mocked. Moto supplies an isolated S3 bucket for tests. No live bucket or credentials are required. PostgreSQL tests use a separately created, randomly named database and remove it afterward. Set `TEST_DATABASE_URL` in the shell to a PostgreSQL maintenance database with a role allowed to create test databases. Without it the database tests are skipped.

```sh
.venv/bin/python -m pip install -e '.[test]'
export TEST_DATABASE_URL=postgresql://orders@localhost:5432/postgres
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

## Docker

The image runs the same single job. Keep the schedule on the host. Apply the SQL separately. Configure a database host and S3 endpoint reachable from the container. The job needs no archive volume.

```sh
docker build -t sebi-orders .
docker run --rm --env-file .env sebi-orders
```
