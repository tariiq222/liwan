-- The break-glass CLI (`operation-retry`, `operation-cancel`) asks for a shared job's recovery or abandonment as the host
-- operator, the actor `hostOperatorActor()` returns: issuer 'operator', uid 0. The worker re-reads that actor from the stored
-- request, so both request tables must hold it. Every other actor keeps a positive uid.
ALTER TABLE shared_job_recoveries DROP CONSTRAINT shared_job_recoveries_actor_uid_check;
ALTER TABLE shared_job_recoveries ADD CONSTRAINT shared_job_recoveries_actor_uid_check CHECK(actor_uid > 0 OR (issuer = 'operator' AND actor_uid = 0));
ALTER TABLE shared_job_abandonments DROP CONSTRAINT shared_job_abandonments_actor_uid_check;
ALTER TABLE shared_job_abandonments ADD CONSTRAINT shared_job_abandonments_actor_uid_check CHECK(actor_uid > 0 OR (issuer = 'operator' AND actor_uid = 0));
