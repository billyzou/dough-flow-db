-- Each investment account's balance change has to be explained by what's recorded for it:
--   balance change = price moves on the shares held + money moved in or out (investment_flows)
--                    + dividends and interest - fees
-- A month that's off by more than $1,000 or 2% of the account's balance, whichever is larger,
-- means a transaction is counted as the wrong kind (a realized gain or dividend taken for a
-- deposit), counted twice, or missing, and the Net Worth tab's market/savings split is wrong.
-- It checks the labels against the balances, so it catches mislabels no rule anticipated.
-- Normal noise is a few hundred dollars: dividends posting a day before or after the balance
-- moves, and the price move on the day a fund is exchanged for another (its old and new
-- tickers don't overlap, so the move can't be priced).
-- Only days with both a Plaid holdings snapshot and a balance snapshot count, from the first
-- holdings snapshot on; accounts without holdings in Plaid can't be checked.
with days as (
    select h.account_id, h.snapshot_date as date, b.balance
    from {{ ref('fct_holdings') }} h
    join {{ ref('fct_account_balances') }} b using (account_id, snapshot_date)
    group by 1, 2, 3
),

steps as (
    select account_id, lag(date) over w as prev, date, lag(balance) over w as prev_balance, balance
    from days
    window w as (partition by account_id order by date)
),

-- the shares held at the previous snapshot times their price change; a security missing on
-- either day (bought, sold, exchanged) has no price move to count
market as (
    select s.account_id, s.date, coalesce(sum(p.quantity * (c.price - p.price)), 0) as amount
    from steps s
    left join {{ ref('fct_holdings') }} p on p.account_id = s.account_id and p.snapshot_date = s.prev
    left join {{ ref('fct_holdings') }} c
        on c.account_id = s.account_id and c.snapshot_date = s.date and c.security_id = p.security_id
    where s.prev is not null
    group by 1, 2
),

-- a transaction dated d shows in the next morning's snapshot
recorded as (
    select account_id, date, amount from {{ ref('investment_flows') }}
    union all
    select account_id, transaction_date, -amount   -- Plaid: negative amount = cash in
    from {{ ref('fct_investment_transactions') }}
    where kind in ('income', 'fee')
),

explained as (
    select s.account_id, s.date, coalesce(sum(r.amount), 0) as amount
    from steps s
    left join recorded r on r.account_id = s.account_id and r.date >= s.prev and r.date < s.date
    where s.prev is not null
    group by 1, 2
),

months as (
    select
        s.account_id,
        date_trunc('month', s.date)::date                   as month,
        (array_agg(s.prev_balance order by s.date))[1]      as start_balance,
        sum(s.balance - s.prev_balance)                     as balance_change,
        sum(m.amount)                                       as market,
        sum(e.amount)                                       as recorded,
        sum(s.balance - s.prev_balance - m.amount - e.amount) as unexplained
    from steps s
    join market m using (account_id, date)
    join explained e using (account_id, date)
    group by 1, 2
)

select a.institution || ' · ' || a.account_name as account, m.*
from months m
join {{ ref('dim_account') }} a using (account_id)
where abs(m.unexplained) > greatest(1000, 0.02 * abs(m.start_balance))
