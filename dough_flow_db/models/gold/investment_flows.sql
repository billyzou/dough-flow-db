-- Money moved into (positive) or out of each investment account per day: deposits, transfers and
-- 401K contributions. Dividends, realized gains and fees aren't money moved in or out; they're part
-- of the market result. The Net Worth tab takes these out of an account's change to leave its
-- market gain or loss, by day (What Made Up the Change) and by month (monthly_investment_deposits,
-- for What Moved Net Worth), so both charts count the same money.
-- What counts as a flow is decided in fct_investment_transactions and fct_wealthfront_transfers.
with flows as (
    select transaction_date as date, account_id, account, flow
    from {{ ref('fct_investment_transactions') }}
    where flow <> 0
    union all
    select transaction_date, account_id, account, flow
    from {{ ref('fct_wealthfront_transfers') }}
)

select date, account_id, account, sum(flow) as amount
from flows
group by 1, 2, 3
