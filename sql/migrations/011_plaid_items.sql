-- Each ingest run already asks Plaid for the state of every bank login; this keeps the answer, for
-- the Bank link health table in the dashboard's Appendix tab (2027-01-01). Adds a table; changes no rows.
-- docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U $POSTGRES_USER -d $POSTGRES_DB' < sql/migrations/011_plaid_items.sql
-- The demo database needs it too: same command with postgres-demo.

BEGIN;

CREATE TABLE IF NOT EXISTS bronze.plaid_items (
    load_id          BIGSERIAL    PRIMARY KEY,
    enrollment       VARCHAR(150) NOT NULL,
    institution_name VARCHAR(100),
    payload          JSONB        NOT NULL,
    loaded_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

COMMIT;
