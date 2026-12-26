-- One row per investment transaction, with what kind of money movement it is. Plaid's type and
-- subtype can't be taken at their word: Fidelity reports a sale's realized gain, and Wealthfront a
-- dividend, as a cash "deposit", though no money comes in. Each kind below is matched on
-- purpose; anything else is 'unclassified', which fails a test, so a new shape gets looked at
-- instead of counting as money added.
--
-- flow is money moved into (positive) or out of the account from outside it; 0 for the rest.
with classified as (
    select
        t.*,
        a.account_id,
        a.institution,
        a.institution || ' · ' || a.account_name as account,
        case
            -- a 401K contribution buys shares with payroll money, so it comes in as a buy
            when t.transaction_subtype = 'contribution' then 'contribution'
            when t.transaction_type in ('buy', 'sell') then 'trade'
            when t.transaction_type = 'fee' then 'fee'
            -- Wealthfront's transfers to and from its cash account come from that account's
            -- side (see fct_wealthfront_transfers): this side misses deposits made since Sep 2026
            when t.transaction_type = 'transfer' and a.institution = 'Wealthfront' then 'mirrored_transfer'
            when t.transaction_type = 'transfer' then 'transfer'
            when t.transaction_type = 'cash' and t.transaction_subtype in ('dividend', 'interest') then 'income'
            -- bookkeeping for a sale; no money moves
            when t.transaction_type = 'cash' and t.description ilike '%realizedGainLoss' then 'realized_gain'
            -- a "deposit" tied to a security is that security paying out (Wealthfront's dividends)
            when t.transaction_type = 'cash' and t.transaction_subtype = 'deposit'
                 and t.security_id is not null then 'income'
            when t.transaction_type = 'cash' and t.transaction_subtype in ('deposit', 'withdrawal')
                 and t.security_id is null then 'transfer'
            else 'unclassified'
        end as kind
    from {{ ref('stg_plaid__investment_transactions') }} t
    join {{ ref('dim_account') }} a using (external_account_id)
)

select
    investment_transaction_id,
    account_id,
    account,
    institution,
    transaction_date,
    transaction_type,
    transaction_subtype,
    description,
    security_id,
    quantity,
    price,
    amount,
    kind,
    case kind
        -- the buy's amount is the money contributed (Plaid: positive = spent on shares)
        when 'contribution' then case when transaction_type = 'buy' then amount else -amount end
        when 'transfer' then -amount   -- Plaid: negative amount = cash in
        else 0
    end as flow
from classified
