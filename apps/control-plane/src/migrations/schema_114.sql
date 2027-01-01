-- `operation-retry --clean-up`: an operator's request to remove what one failed provision left on its host and, when no subscription founded
-- it, to run the same job again. `clean_up_attempt_id` is the clean-up flag and the attempt it was given for, one fact: NULL asks for an
-- observation only, and the worker refuses the request once the job has another attempt. `requeued` and `cleaned` end a clean-up only.
ALTER TABLE shared_job_recoveries ADD COLUMN clean_up_attempt_id uuid;
ALTER TABLE shared_job_recoveries DROP CONSTRAINT shared_job_recoveries_state_check;
ALTER TABLE shared_job_recoveries ADD CONSTRAINT shared_job_recoveries_state_check CHECK(state IN ('pending','verified','still_needs_intervention','failed','requeued','cleaned'));
ALTER TABLE shared_job_recoveries ADD CONSTRAINT shared_job_recoveries_clean_up_check CHECK(state NOT IN ('requeued','cleaned') OR clean_up_attempt_id IS NOT NULL);
