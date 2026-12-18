select jobid,active,schedule from cron.job where jobname='agency-review-v1';
select status,start_time,end_time from cron.job_run_details where jobid=(select jobid from cron.job where jobname='agency-review-v1') order by start_time desc limit 48;
select * from agency_ops.daily order by day desc limit 7;
select result,count(*) slots,sum(errors) errors from agency_ops.coverage group by result;
select * from agency_ops.commercial_daily order by day desc limit 30;
select * from agency_ops.soak order by window_start desc limit 7;
select blocker,count(*) from agency_ops.review_backlog group by blocker;
select * from agency_ops.observed_reviews order by observed desc limit 48;
select * from agency_ops.owner_status;
