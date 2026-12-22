-- The break-glass CLI (`operation-retry`, `operation-cancel`) asks for a shared job's recovery or abandonment as the host
-- operator, the actor `hostOperatorActor()` returns: issuer 'operator', uid 0. The worker re-reads that actor from the stored
-- request, so both request tables must hold it. Every other actor keeps a positive uid.
ALTER TABLE shared_job_recoveries DROP CONSTRAINT shared_job_recoveries_actor_uid_check;
ALTER TABLE shared_job_recoveries ADD CONSTRAINT shared_job_recoveries_actor_uid_check CHECK(actor_uid > 0 OR (issuer = 'operator' AND actor_uid = 0));
ALTER TABLE shared_job_abandonments DROP CONSTRAINT shared_job_abandonments_actor_uid_check;
ALTER TABLE shared_job_abandonments ADD CONSTRAINT shared_job_abandonments_actor_uid_check CHECK(actor_uid > 0 OR (issuer = 'operator' AND actor_uid = 0));
-- The legacy `operations` table has no CHECK on issuer or actor_uid, and nothing writes the host operator there any more. The
-- identity (issuer 'operator') may exist there only as uid 0 on a read kind. NOT VALID: rows that already exist are not
-- rescanned, new and updated rows are enforced.
ALTER TABLE operations ADD CONSTRAINT operations_host_operator_kind_check CHECK (issuer <> 'operator' OR (actor_uid = 0 AND type IN ('tenant.inspect','health'))) NOT VALID;
