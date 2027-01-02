-- Permanent platform identity is the verified Liwan issuer plus the account UUID.
-- Existing numeric grants cannot be matched safely: end them, preserve their history and require explicit rematching.
ALTER TABLE platform_actors ADD COLUMN issuer text, ADD COLUMN subject uuid;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM shared_jobs WHERE issuer='platform' AND payload->>'operation'='capture' AND state='running') THEN
    RAISE EXCEPTION 'platform_identity_migration_requires_quiescence: stop admissions and drain running platform captures before migrating';
  END IF;
END $$;
WITH revoked AS (
  UPDATE platform_actors SET revoked_at=clock_timestamp(),revoked_by='migration:111',revoke_reason='Permanent platform identity requires explicit rematching'
    WHERE revoked_at IS NULL RETURNING *
)
INSERT INTO audit_events(id,actor,action,subject,reason,metadata)
  SELECT gen_random_uuid(),'migration:111','platform_actor.revoked','platform-grant:'||id,
    'Permanent platform identity requires explicit rematching',jsonb_build_object('grant_id',id,'user_id',user_id,'capability',capability)
  FROM revoked;
DROP INDEX platform_actors_active;
CREATE UNIQUE INDEX platform_actors_active ON platform_actors(issuer,subject,capability) WHERE revoked_at IS NULL;
ALTER TABLE platform_actors ADD CONSTRAINT platform_actors_identity CHECK (
  (issuer IS NULL AND subject IS NULL AND revoked_at IS NOT NULL) OR
  (issuer IS NOT NULL AND issuer ~ '^[a-zA-Z0-9._-]{1,128}$' AND subject IS NOT NULL));

ALTER TABLE platform_actors ADD CONSTRAINT platform_actors_grant_identity UNIQUE(id,issuer,subject,user_id,capability);
ALTER TABLE platform_audit_events ADD COLUMN issuer text, ADD COLUMN actor_subject uuid, ADD COLUMN grant_id uuid;
ALTER TABLE platform_audit_events ADD CONSTRAINT platform_audit_grant_identity FOREIGN KEY(grant_id,issuer,actor_subject,actor_user_id,capability)
  REFERENCES platform_actors(id,issuer,subject,user_id,capability);
ALTER TABLE platform_audit_events ADD CONSTRAINT platform_audit_identity CHECK (
  (issuer IS NULL AND actor_subject IS NULL AND grant_id IS NULL) OR
  (issuer IS NOT NULL AND actor_subject IS NOT NULL));
CREATE INDEX platform_audit_events_identity ON platform_audit_events(issuer,actor_subject,created_at DESC);

-- An old request keeps its original number as historical evidence, never as future authority.
UPDATE shared_job_recoveries SET state='failed',error='shared_job_forbidden',completed_at=clock_timestamp() WHERE issuer='platform' AND state='pending';
UPDATE shared_job_abandonments SET state='failed',error='shared_job_forbidden',completed_at=clock_timestamp() WHERE issuer='platform' AND state='pending';
UPDATE shared_jobs SET state='failed',lease_until=NULL,journal=COALESCE(journal,'{}'::jsonb)||'{"stage":"failed","error_code":"shared_job_forbidden"}'::jsonb
  WHERE issuer='platform' AND payload->>'operation'='capture' AND state='queued';
