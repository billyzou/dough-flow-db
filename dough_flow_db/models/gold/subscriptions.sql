-- Subscriptions and other fixed repeating charges that are still active, one row each, found from
-- the charges themselves. Monthly: 3+ charges, at least 3 in 4 of them about a month after the one
-- before. Yearly: 2+ charges of the same amount, each a year apart give or take 5 days; not food,
-- where two visits can match by chance. Bills that change every
-- month (e.g. power) and loan payments are left out.
with charges as (
    select
        coalesce(merchant, description) as merchant,
        transaction_date,
        spend                           as amount,
        category_name,
        institution || ' · ' || account_name as account
    from {{ ref('transactions') }}
    where spend > 0
      and coalesce(external_category, '') != 'LOAN_PAYMENTS'
),

merchant_gaps as (
    select
        *,
        transaction_date - lag(transaction_date) over w as gap,
        lag(amount) over w                              as previous_amount
    from charges
    window w as (partition by merchant order by transaction_date, amount)
),

-- merchants that only charge for one subscription: its price can change without starting a new row
single as (
    select merchant
    from merchant_gaps
    group by merchant
    having count(*) >= 3
       and avg((gap between 26 and 35)::int) >= 0.75
       and avg((amount = previous_amount)::int) >= 0.5
),

-- everyone else is split by price, so each Apple subscription, or Uber One among the rides, is its own row
streams as (
    select c.*, case when s.merchant is null then c.amount end as price_key
    from charges c
    left join single s using (merchant)
),

stream_gaps as (
    select
        *,
        transaction_date - lag(transaction_date) over w as gap,
        lag(amount) over w                              as previous_amount
    from streams
    window w as (partition by merchant, price_key order by transaction_date)
),

summarized as (
    select
        merchant,
        case
            when count(*) >= 3 and avg((gap between 26 and 35)::int) >= 0.75 then 'Monthly'
            when count(*) >= 2 and bool_and(gap between 360 and 370)
             and max(category_name) != 'Food & Groceries'                        then 'Yearly'
        end                                                                       as frequency,
        (array_agg(amount order by transaction_date desc))[1]                     as amount,
        (array_agg(category_name order by transaction_date desc))[1]              as category_name,
        (array_agg(account order by transaction_date desc))[1]                    as account,
        max(transaction_date)                                                     as last_charged,
        -- the latest price change, if the price ever changed
        (array_agg(previous_amount order by transaction_date desc)
            filter (where amount != previous_amount))[1]                          as previous_amount,
        max(transaction_date) filter (where amount != previous_amount)            as price_changed_on
    from stream_gaps
    group by merchant, price_key
)

select
    merchant,
    frequency,
    amount,
    amount * case frequency when 'Monthly' then 12 else 1 end as yearly_cost,
    previous_amount,
    price_changed_on,
    last_charged,
    category_name,
    account
from summarized
-- two weeks past due counts as stopped
where (frequency = 'Monthly' and last_charged >= current_date - 45)
   or (frequency = 'Yearly' and last_charged >= current_date - 380)
