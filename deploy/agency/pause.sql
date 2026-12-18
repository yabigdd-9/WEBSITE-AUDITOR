-- Pause only the two agency jobs. Preserve audit history and other scheduled jobs.
select cron.alter_job(jobid,active:=false) from cron.job where jobname in ('agency-review-v1','agency-daily-soak-v1');
