create extension if not exists pg_cron;
create schema agency_ops;
revoke all on schema agency_ops from public, anon, authenticated, service_role;
create table agency_ops.cycles(
 slot bigint primary key,
 observed timestamptz not null default clock_timestamp(),
 origin text not null check(origin in ('scheduled','manual')),
 pending integer not null, completed integer not null, suppressed integer not null,
 verified integer not null, reason text not null, candidate_hash text,
 outbound boolean not null default false check(not outbound)
);
alter table agency_ops.cycles enable row level security;
revoke all on agency_ops.cycles from public,anon,authenticated,service_role;
create function agency_ops.review(scheduled boolean default false) returns text
language plpgsql security invoker set search_path = pg_catalog set statement_timeout='15s' as $$
declare
 s bigint := floor(extract(epoch from now())/1800);
 h jsonb; n int; c int; b int; v int; target text; decision text;
begin
 if not pg_try_advisory_xact_lock(734532334) then return 'busy'; end if;
 if exists(select from agency_ops.cycles where slot=s) then return 'duplicate'; end if;
 select body->'header' into strict h from moneymachine.metadata where singleton=1;
 if h->>'storage_authority' is distinct from 'postgres' or coalesce(h->>'checkpoint_import','') in ('','false') then raise exception 'Unverified source'; end if;
 if pg_database_size(current_database()) > 400000000 then raise exception 'Storage guard'; end if;
 with eligible as (
 select key from jsonb_each(h->'pending_search_review')
 where value->>'status'='pending_policy_review' and value->'audit_authorized'='false'::jsonb
 and value->>'domain'=key and key=lower(key)
 and not exists(select from moneymachine.prospects p where p.body->>'domain'=key)
 and not exists(select from moneymachine.discovery_candidates d where d.body->>'domain'=key)
 )
 select count(*),(array_agg(encode(sha256(convert_to(key,'UTF8')),'hex') order by key))[1+(s%greatest(count(*),1))] into n,target from eligible;
 select count(*) filter(where body->>'status'='complete'),
 count(*) filter(where body->>'status'='suppressed'),
 count(*) filter(where body->>'status'='complete' and body->'audit'->>'domain'=body->>'domain' and exists(
 select from jsonb_array_elements(body->'audit'->'findings') f where f->'independently_verified'='true'::jsonb and f->>'confidence'='observed' and f->>'evidence_check_status'='ok' and length(f->>'evidence_ref')>0))
 into c,b,v from moneymachine.prospects;
 decision:=case when v=0 then 'no_verified_finding' else 'manual_compliance_review' end;
 insert into agency_ops.cycles(slot,origin,pending,completed,suppressed,verified,reason,candidate_hash)
 values(s,case when scheduled then 'scheduled' else 'manual' end,n,c,b,v,decision,target);
 delete from agency_ops.cycles where slot<s-48*35;
 return decision;
end $$;
revoke all on function agency_ops.review(boolean) from public,anon,authenticated,service_role;
select agency_ops.review();
