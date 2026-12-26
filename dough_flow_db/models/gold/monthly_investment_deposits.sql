-- Money put into investment and retirement accounts each month, net of money taken out, so the
-- Net Worth tab can tell market gains apart from money added. A monthly sum of investment_flows,
-- so What Moved Net Worth and What Made Up the Change count the same money.
select
    date_trunc('month', date)::date as month,
    sum(amount)                     as deposits
from {{ ref('investment_flows') }}
group by 1
order by 1 desc
