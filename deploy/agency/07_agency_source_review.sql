create table agency_ops.source_reviews(
 candidate_hash text primary key, observed_at timestamptz not null default now(),
 source_url text not null check(source_url like 'https://%'),
 category text not null check(category in ('service_candidate','adjacent_sector','location_unconfirmed','directory_or_marketplace')),
 audit_authorized boolean default false not null check(not audit_authorized),
 outreach_authorized boolean default false not null check(not outreach_authorized)
);
alter table agency_ops.source_reviews enable row level security;
revoke all on agency_ops.source_reviews from public,anon,authenticated,service_role;
create table agency_ops.finding_reviews(
 site_hash text not null, defect text not null, checked_at timestamptz not null,
 body_sha256 text not null, status text not null check(status='not_reproduced'),
 primary key(site_hash,defect,checked_at));
alter table agency_ops.finding_reviews enable row level security;
revoke all on agency_ops.finding_reviews from public,anon,authenticated,service_role;
create view agency_ops.source_decisions with (security_invoker=true) as
select b.candidate_hash,r.category,
case when b.blocker<>'needs_source_permission' then b.blocker
when r.observed_at is null or r.observed_at<now()-interval '30 days' then 'source_review_due'
when r.category='service_candidate' then 'terms_and_audit_permission_required'
else 'defer' end as disposition,false as can_contact
from agency_ops.review_backlog b left join agency_ops.source_reviews r using(candidate_hash);
revoke all on agency_ops.source_decisions from public,anon,authenticated,service_role;
