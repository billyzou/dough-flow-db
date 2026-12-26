-- Plaid sometimes replaces an investment transaction with a new ID (a re-issued transfer, a sign
-- correction) and stops returning the old one. bronze.plaid_investment_transactions keeps every ID
-- it has seen, so both copies counted. This records which IDs each pull returned, so staging can
-- drop the ones the latest pull no longer has (2026-12-26). Adds a table; changes no rows.
-- docker compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U $POSTGRES_USER -d $POSTGRES_DB' < sql/migrations/010_plaid_investment_pulls.sql

BEGIN;

CREATE TABLE IF NOT EXISTS bronze.plaid_investment_pulls (
    enrollment      VARCHAR(150)  NOT NULL,
    pulled_at       TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    start_date      DATE          NOT NULL,
    end_date        DATE          NOT NULL,
    transaction_ids TEXT[]        NOT NULL,
    PRIMARY KEY (enrollment, pulled_at)
);

COMMIT;
