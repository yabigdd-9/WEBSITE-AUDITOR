create view agency_ops.review_backlog with (security_invoker=true) as
with source as (select key as domain,value as item from moneymachine.metadata m cross join lateral jsonb_each(m.body->'header'->'pending_search_review') where singleton=1)
select encode(sha256(convert_to(domain,'UTF8')),'hex') as candidate_hash,
case when exists(select from moneymachine.prospects p where p.body->>'domain'=source.domain)
or exists(select from moneymachine.discovery_candidates d where d.body->>'domain'=source.domain) then 'known_domain'
when (item->>'domain') is distinct from domain or (item->>'source_url') is distinct from ('https://'||domain||'/')
or (item->>'source_lane') is distinct from 'searxng'
or (item->>'status') is distinct from 'pending_policy_review'
or (item->'audit_authorized') is distinct from 'false'::jsonb then 'invalid_provenance'
when coalesce(item->>'last_seen','') < to_char((now() at time zone 'UTC') - interval '30 days','YYYY-MM-DD') then 'stale'
else 'needs_source_permission' end as blocker,
false as can_contact from source;
revoke all on agency_ops.review_backlog from public,anon,authenticated,service_role;
create view agency_ops.observed_reviews with (security_invoker=true) as
select slot,observed,origin,reason,coalesce(b.blocker,'absent_or_changed') as current_policy,
pending,completed,suppressed,verified,outbound from agency_ops.cycles c left join agency_ops.review_backlog b using(candidate_hash);
revoke all on agency_ops.observed_reviews from public,anon,authenticated,service_role;
