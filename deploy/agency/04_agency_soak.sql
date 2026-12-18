create table agency_ops.soak(
 window_start timestamptz primary key, window_end timestamptz not null,
 scheduled_reviews int not null, failed_attempts int not null, missed int not null,
 duplicate_attempts int not null, no_verified_evidence int not null, worker_sends int not null check(worker_sends=0),
 provider_ids text[] not null default '{}', billed_cost numeric default null);
alter table agency_ops.soak enable row level security;
revoke all on agency_ops.soak from public,anon,authenticated,service_role;
create function agency_ops.snapshot() returns void language plpgsql security invoker set search_path=pg_catalog as $$
begin
 if pg_database_size(current_database())>400000000 then raise exception 'Storage guard'; end if;
 insert into agency_ops.soak(window_start,window_end,scheduled_reviews,failed_attempts,missed,duplicate_attempts,no_verified_evidence,worker_sends)
 select min(start_utc),max(start_utc)+interval '30 minutes',count(*) filter(where result='reviewed'),
 sum(errors),count(*) filter(where result<>'reviewed'),sum(greatest(attempts-1,0)),
 count(*) filter(where reason='no_verified_finding' and origin='scheduled'),count(*) filter(where outbound)
 from agency_ops.coverage having count(*)=48 and min(start_utc)>=(select to_timestamp((min(slot)+1)*1800) from agency_ops.cycles where origin='manual')
 on conflict do nothing;
end $$;
revoke all on function agency_ops.snapshot() from public,anon,authenticated,service_role;
select agency_ops.snapshot();
select cron.schedule('agency-daily-soak-v1','6 16 * * *','select agency_ops.snapshot()');
