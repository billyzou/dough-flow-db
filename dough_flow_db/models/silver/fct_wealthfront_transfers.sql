-- Money moved between the Wealthfront cash account and its investing accounts, from the cash
-- account's side, which records every one. The investing accounts' own transfer rows miss
-- deposits into Stock Investing since Sep 2026 (they show only as buys), so those rows are
-- left out of flows (fct_investment_transactions marks them mirrored_transfer).
-- flow: money into the investing account. The description names it, and Wealthfront has renamed
-- it over time; a name not listed leaves account_id null, which fails a test.
select
    t.transaction_id,
    t.transaction_date,
    t.description,
    i.account_id,
    i.institution || ' · ' || i.account_name as account,
    -t.amount                                as flow   -- out of the cash account = into investing
from {{ ref('fct_transactions') }} t
join {{ ref('dim_account') }} c on c.account_id = t.account_id and c.institution = 'Wealthfront'
left join {{ ref('dim_account') }} i
    on i.institution = 'Wealthfront'
   and i.account_name = case
        when t.description ilike 'Money RoboCop %' then 'Money RoboCop'
        when t.description ilike 'Stocks & ETFs %'
          or t.description ilike 'Stock Investing Account %'
          or t.description ilike 'Brokerage Account %' then 'Stock Investing Account'
    end
where t.description ilike '%CROSS_ACCOUNT_TRANSFER%'
