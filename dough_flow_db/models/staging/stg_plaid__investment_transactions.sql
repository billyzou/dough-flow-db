-- Latest version of each Plaid investment transaction (buy, sell, dividend, fee, ...).
-- Plaid sometimes replaces a transaction with a new ID (a re-issued transfer, a sign correction)
-- and stops returning the old one, so an ID inside the latest pull's dates that the pull didn't
-- return is dropped. Older dates, which Plaid no longer returns, keep every ID.
with latest as (
    select distinct on (investment_transaction_id) *
    from {{ source('bronze', 'plaid_investment_transactions') }}
    order by investment_transaction_id, loaded_at desc
),

last_pull as (
    select distinct on (enrollment) enrollment, start_date, end_date, transaction_ids
    from {{ source('bronze', 'plaid_investment_pulls') }}
    order by enrollment, pulled_at desc
),

current as (
    select l.*
    from latest l
    left join last_pull p using (enrollment)
    where p.enrollment is null
       or (l.payload->>'date')::date not between p.start_date and p.end_date
       or l.investment_transaction_id = any(p.transaction_ids)
)

select
    investment_transaction_id,
    payload->>'account_id'                   as external_account_id,
    payload->>'security_id'                  as security_id,
    (payload->>'date')::date                 as transaction_date,
    payload->>'type'                         as transaction_type,
    payload->>'subtype'                      as transaction_subtype,
    payload->>'name'                         as description,
    (payload->>'quantity')::numeric          as quantity,
    (payload->>'price')::numeric             as price,
    -- Plaid: positive = cash out of the account (a buy), negative = cash in (a sale, dividend)
    (payload->>'amount')::numeric(15, 2)     as amount,
    (payload->>'fees')::numeric(15, 2)       as fees,
    loaded_at
from current
