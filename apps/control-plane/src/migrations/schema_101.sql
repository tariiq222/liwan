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

-- Break-glass vendor suspension of a tenant any source feeds (C4). The writer guard of schema_100 accepts a status write only from the
-- tenant's own source. This is that body plus one writer, 'operator' (the host CLI), which may only enter `suspension_reason='vendor'`
-- (active -> suspended/vendor) or leave it (suspended/vendor -> active) on a tenant that is not ended. Every other write by it, and a
-- release or a source change by it, is refused as before.
CREATE OR REPLACE FUNCTION entitlement_state_writer_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE writer text := current_setting('liwan.entitlement_writer', true);
BEGIN
  IF TG_OP='INSERT' THEN
    IF writer IS DISTINCT FROM NEW.source THEN RAISE EXCEPTION 'entitlement_source_refused'; END IF;
  ELSIF NEW.source <> OLD.source THEN
    IF writer IS DISTINCT FROM 'switch' OR NEW.source='billing' OR OLD.status='ended' THEN RAISE EXCEPTION 'entitlement_source_switch_refused'; END IF;
  ELSIF (NEW.status,NEW.suspension_reason) IS DISTINCT FROM (OLD.status,OLD.suspension_reason) AND writer IS DISTINCT FROM NEW.source
    AND NOT (writer IS NOT DISTINCT FROM 'operator' AND ((OLD.status='active' AND NEW.status='suspended' AND NEW.suspension_reason='vendor')
      OR (OLD.status='suspended' AND OLD.suspension_reason='vendor' AND NEW.status='active' AND NEW.suspension_reason IS NULL))) THEN
    RAISE EXCEPTION 'entitlement_source_refused';
  END IF;
  RETURN NEW;
END $$;
-- The release guard of schema_100 compares the release's source with the tenant's and nothing else: the operator writer, which feeds
-- no release, is refused outright.
CREATE OR REPLACE FUNCTION entitlement_release_source_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE owner text;
BEGIN
  IF TG_OP='UPDATE' AND NOT (NEW.authorized AND NOT OLD.authorized) THEN RETURN NEW; END IF;
  IF current_setting('liwan.entitlement_writer', true) = 'operator' THEN RAISE EXCEPTION 'entitlement_source_refused'; END IF;
  SELECT source INTO owner FROM entitlement_state WHERE control_tenant_id=NEW.control_tenant_id FOR SHARE;
  IF COALESCE(owner,'billing') <> NEW.source THEN RAISE EXCEPTION 'entitlement_source_refused'; END IF;
  RETURN NEW;
END $$;
