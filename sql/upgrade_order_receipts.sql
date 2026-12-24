-- Apply once to the previous four-table schema as the database owner.
-- The previous table-level CHECK was named order_resources_check by PostgreSQL.
-- Review any rows listed below against the archive before repairing them.
SELECT id, order_id
FROM sebi.order_resources
WHERE num_nonnulls(object_key, sha256, size_bytes, media_type, downloaded_at) NOT IN (0, 5)
   OR object_key !~ '[^[:space:]]';

-- Validation is atomic. Invalid rows leave the previous constraints and data intact.
BEGIN;
ALTER TABLE sebi.order_resources
    DROP CONSTRAINT order_resources_check,
    ADD CONSTRAINT order_resources_object_key_nonblank CHECK (object_key ~ '[^[:space:]]'),
    ADD CONSTRAINT order_resources_receipt_complete CHECK (
        num_nonnulls(object_key, sha256, size_bytes, media_type, downloaded_at) IN (0, 5)
    );
COMMIT;
