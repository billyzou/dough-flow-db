-- The state of each bank login (Plaid Item) as of its latest ingest run, for the Appendix tab.
with latest as (
    select distinct on (enrollment) *
    from {{ source('bronze', 'plaid_items') }}
    order by enrollment, loaded_at desc
)

select
    enrollment,
    institution_name                                                  as institution,
    payload->'item'->'error'->>'error_code'                           as error_code,
    -- when Plaid last got data from the bank; the older of the two where a login has both products
    least(
        (payload->'status'->'transactions'->>'last_successful_update')::timestamptz,
        (payload->'status'->'investments'->>'last_successful_update')::timestamptz
    )                                                                 as last_bank_update,
    -- when the bank will ask for a new sign-in; null if it sets no end date
    (payload->'item'->>'consent_expiration_time')::timestamptz        as access_expires,
    loaded_at                                                         as checked_at
from latest
