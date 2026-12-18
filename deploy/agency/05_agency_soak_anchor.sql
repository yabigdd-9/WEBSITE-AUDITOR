create or replace function agency_ops.snapshot() returns void language plpgsql security invoker set search_path=pg_catalog as $$
begin
 if pg_database_size(current_database())>400000000 then raise exception 'Storage guard'; end if;
 insert into agency_ops.soak(window_start,window_end,scheduled_reviews,failed_attempts,missed,duplicate_attempts,no_verified_evidence,worker_sends)
 select min(start_utc),max(start_utc)+interval '30 minutes',count(*) filter(where result='reviewed'),
 sum(errors),count(*) filter(where result<>'reviewed'),sum(greatest(attempts-1,0)),
 count(*) filter(where reason='no_verified_finding' and origin='scheduled'),count(*) filter(where outbound)
 from agency_ops.coverage having count(*)=48 and min(start_utc)>=timestamptz '2026-12-18 16:00:00+00'
 on conflict do nothing;
end $$;
select agency_ops.snapshot();
