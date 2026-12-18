select cron.schedule('agency-review-v1','24,54 * * * *','select agency_ops.review(true)');
create view agency_ops.daily with (security_invoker=true) as
select (observed at time zone 'UTC')::date as day,count(*) filter(where origin='scheduled') as scheduled_slots,
count(*) filter(where origin='manual') as manual_slots,
count(*) filter(where verified=0) as no_verified_finding,
max(pending) as peak_pending, count(*) filter(where outbound) as sends_by_review_worker
from agency_ops.cycles group by 1;
revoke all on agency_ops.daily from public,anon,authenticated,service_role;
