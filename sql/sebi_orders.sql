-- SEBI order archive | manual setup for a fresh schema | PostgreSQL 16
-- Run once as the application owner. The application never creates tables.
BEGIN;
CREATE SCHEMA sebi;
SET LOCAL search_path = sebi, pg_catalog, pg_temp;

-- Published data. Each source_id denotes one listing, even for a direct PDF.
CREATE TABLE order_categories (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code text NOT NULL UNIQUE,
    label text NOT NULL
);
-- The scraper maps each source category to a stable application code.
INSERT INTO order_categories (code, label) VALUES
    ('SAT', 'Securities Appellate Tribunal'),
    ('CHAIRPERSON_MEMBERS', 'Chairperson or members'),
    ('SETTLEMENT_BOARD', 'Settlement by the Board'),
    ('SETTLEMENT_TRIBUNAL_COURT', 'Settlement by tribunal or court'),
    ('RTI_AA', 'Appellate authority under RTI'),
    ('CORPORATISATION', 'Corporatisation or demutualisation'),
    ('AO', 'Adjudicating officer'),
    ('COURT', 'Courts'),
    ('SPECIAL_COURT', 'Special courts'),
    ('ED_CGM', 'Executive director or chief general manager'),
    ('REGULATION_30A', 'Intermediaries Regulation 30A');

CREATE TABLE orders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_id text UNIQUE NOT NULL CHECK (source_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$'),
    category_id integer NOT NULL REFERENCES order_categories(id),
    title text NOT NULL CHECK (btrim(title) <> ''),
    listing_date date NOT NULL,      -- date displayed on the SEBI website
    order_number text,                -- may be absent or a printed range
    source_url text NOT NULL CHECK (source_url ~ '^https://[^[:space:]]+$'),
    observed_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX orders_latest ON orders (listing_date DESC, id DESC);
CREATE INDEX orders_category_latest ON orders (category_id, listing_date DESC, id DESC);
CREATE INDEX orders_number ON orders (order_number) WHERE order_number IS NOT NULL;

-- At most one main document per order. The order ID is the deduplication key.
CREATE TABLE order_resources (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id uuid NOT NULL REFERENCES orders(id),
    role text NOT NULL CHECK (role = 'main'),
    download_url text NOT NULL CHECK (download_url ~ '^https://[^[:space:]]+$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    sha256 text CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    object_key text CONSTRAINT order_resources_object_key_nonblank CHECK (object_key ~ '[^[:space:]]'),
    size_bytes bigint CHECK (size_bytes > 0),
    media_type text CHECK (btrim(media_type) <> '' AND media_type !~* '^[[:space:]]*text/html'),
    downloaded_at timestamptz,
    CONSTRAINT order_resources_receipt_complete CHECK (
        num_nonnulls(object_key, sha256, size_bytes, media_type, downloaded_at) IN (0, 5)
    ),
    UNIQUE (order_id)
);
CREATE INDEX pending_main_pdfs ON order_resources (created_at, id)
    WHERE downloaded_at IS NULL;

-- Inclusive end of the last date range committed successfully.
CREATE TABLE sync_state (
    feed text PRIMARY KEY CHECK (feed = 'sebi_orders'),
    last_synced_date date,
    last_success_at timestamptz
);
INSERT INTO sync_state(feed) VALUES ('sebi_orders');

-- A missing link and an unfinished download are different cases.
CREATE VIEW order_progress AS
SELECT o.id AS order_id, o.source_id,
       (r.id IS NOT NULL)::integer AS total_files,
       (r.downloaded_at IS NOT NULL)::integer AS stored_files,
       CASE WHEN r.id IS NULL THEN 'no_resources'
            WHEN r.downloaded_at IS NULL THEN 'pending'
            ELSE 'ready' END AS file_status
FROM orders o LEFT JOIN order_resources r ON r.order_id = o.id;

COMMIT;
