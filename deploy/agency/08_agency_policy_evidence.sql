create table agency_ops.policy_evidence(
 candidate_hash text primary key references agency_ops.source_reviews(candidate_hash),
 observed_at timestamptz not null default now(),
 evidence_url text not null check(evidence_url like 'https://%'),
 result text not null check(result in ('reuse_restricted','terms_unavailable','permission_unconfirmed'))
);
alter table agency_ops.policy_evidence enable row level security;
revoke all on agency_ops.policy_evidence from public,anon,authenticated,service_role;
create view agency_ops.policy_queue with (security_invoker=true) as
select d.candidate_hash,
 case when d.disposition <> 'terms_and_audit_permission_required' then d.disposition
 when e.observed_at is null or e.observed_at < now()-interval '30 days' then 'terms_review_due'
 else e.result end as hold_reason,
 false as can_audit,false as can_send
from agency_ops.source_decisions d left join agency_ops.policy_evidence e using(candidate_hash);
revoke all on agency_ops.policy_queue from public,anon,authenticated,service_role;
create view agency_ops.owner_status with (security_invoker=true) as
select c.observed as last_review,c.pending,c.completed,c.suppressed,c.verified,
 (select jsonb_object_agg(hold_reason,n) from (select hold_reason,count(*) n from agency_ops.policy_queue group by hold_reason) summary) as holds,
 (select count(*) from agency_ops.cycles where origin='scheduled' and observed>now()-interval '24 hours') as scheduled_last_day,
 (select count(*) from agency_ops.cycles where outbound) as review_worker_sends,
 (select jsonb_agg(to_jsonb(e)) from agency_ops.commercial_daily e where e.day=(now() at time zone 'UTC')::date) as recorded_commercial_events_today,
 false as outreach_enabled from agency_ops.cycles c order by c.observed desc limit 1;
revoke all on agency_ops.owner_status from public,anon,authenticated,service_role;
