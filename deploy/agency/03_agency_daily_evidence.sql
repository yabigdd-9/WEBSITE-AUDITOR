create view agency_ops.coverage with (security_invoker=true) as
with cutoff as (select floor(extract(epoch from now())/1800)::bigint as upper_slot),
windows as (select generate_series(upper_slot-48,upper_slot-1) as slot from cutoff),
runs as (select floor(extract(epoch from start_time)/1800)::bigint as slot,
count(*) attempts,count(*) filter(where status='succeeded') successes,
count(*) filter(where status='failed') errors
from cron.job_run_details where jobid=(select jobid from cron.job where jobname='agency-review-v1')
and start_time>now()-interval '25 hours' group by 1)
select to_timestamp(w.slot*1800) as start_utc,coalesce(attempts,0) attempts,
coalesce(successes,0) successes,coalesce(errors,0) errors,c.origin,c.reason,c.outbound,
case when c.origin='scheduled' then 'reviewed'
when successes>0 and c.origin='manual' then 'manual_overlap'
when errors>0 then 'failed' else 'unobserved' end as result
from windows w left join runs using(slot) left join agency_ops.cycles c using(slot);
create view agency_ops.commercial_daily with (security_invoker=true) as
with data as (select left(body->>'timestamp_utc',10)::date as day,body->>'action' as action,
body->>'status' as status,body->>'currency' as currency,(body->>'amount_minor')::bigint as amount
from moneymachine.business_events)
select day,currency,
count(*) filter(where action='send' and status='provider_accepted') as accepted,
count(*) filter(where action='send' and status='delivered') as delivered,
count(*) filter(where action='send' and status='bounced') as bounced,
count(*) filter(where action='response' and status='received') as replies,
count(*) filter(where action='quote' and status='issued') as quotes,
count(*) filter(where action='quote' and status='accepted') as accepted_quotes,
count(*) filter(where action='invoice' and status='issued') as invoices,
sum(case when status='confirmed' then amount when status='refunded' then -amount end) filter(where action='payment') as net_receipts_minor,
sum(amount) filter(where action='cost' and status='confirmed') as expenses_minor
from data group by day,currency;
revoke all on agency_ops.coverage,agency_ops.commercial_daily from public,anon,authenticated,service_role;
