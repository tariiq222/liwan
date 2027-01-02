-- `operation-retry` also settles a stopped `billing_source` delivery. `not_applied` ends a request whose read proved the workspace never got the
-- change: the job is closed as failed and a fresh release follows.
ALTER TABLE shared_job_recoveries DROP CONSTRAINT shared_job_recoveries_state_check;
ALTER TABLE shared_job_recoveries ADD CONSTRAINT shared_job_recoveries_state_check CHECK(state IN ('pending','verified','still_needs_intervention','failed','requeued','cleaned','not_applied'));
