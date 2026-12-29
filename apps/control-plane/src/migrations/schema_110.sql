-- An explicit restriction on retrying the original failed billing-source founding. The job, onboarding and source rows
-- remain the authorities; this row binds one operator request to its original fence and source-owned failure deadline.
CREATE TABLE billing_source_founding_retries (
  job_id uuid PRIMARY KEY REFERENCES shared_jobs(id),
  request_id uuid NOT NULL UNIQUE,
  subscription_id bigint NOT NULL UNIQUE REFERENCES billing_source_subscriptions(subscription_id),
  source_revision bigint NOT NULL CHECK (source_revision > 0),
  queued_fence bigint NOT NULL CHECK (queued_fence >= 0),
  retry_before timestamptz,
  issuer text NOT NULL,
  actor_uid bigint NOT NULL CHECK (actor_uid > 0 OR (issuer='operator' AND actor_uid=0)),
  operator text NOT NULL CHECK (length(operator) BETWEEN 1 AND 100),
  reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 3 AND 1000),
  requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','checking','approved','recovery_requested','refused','stopped')),
  error text,
  completed_at timestamptz,
  CHECK ((state IN ('pending','checking')) = (completed_at IS NULL)),
  CHECK ((state='approved') = (retry_before IS NOT NULL)),
  CHECK ((state='refused') = (error IS NOT NULL))
);

-- The exact physical founding attempt is durable before issue. No operator retry can replace its generation; an uncertain issue is replayed
-- only to obtain the grant for closure. Runtime privileges use schema_087 defaults; no privileged execution or live schema bypass is needed.
CREATE TABLE billing_source_founding_executions (
  job_id uuid PRIMARY KEY REFERENCES shared_jobs(id),
  subscription_id bigint NOT NULL UNIQUE REFERENCES billing_source_subscriptions(subscription_id) CHECK (subscription_id BETWEEN 1 AND 9007199254740991),
  source_revision bigint NOT NULL CHECK (source_revision BETWEEN 1 AND 9007199254740991),
  request_id uuid NOT NULL UNIQUE REFERENCES shared_onboardings(request_id),
  control_tenant_id uuid NOT NULL UNIQUE REFERENCES tenants(id),
  attempt_id uuid NOT NULL UNIQUE,
  fence bigint NOT NULL CHECK (fence BETWEEN 1 AND 9007199254740991),
  payload_digest text NOT NULL CHECK (payload_digest ~ '^[a-f0-9]{64}$'),
  founding_digest text NOT NULL CHECK (founding_digest ~ '^[a-f0-9]{64}$'),
  database_name text NOT NULL CHECK (database_name ~ '^[a-z][a-z0-9_]{0,62}$'),
  filestore text NOT NULL CHECK (filestore ~ '^[a-z][a-z0-9_]{0,62}$'),
  host text NOT NULL CHECK (length(host) <= 253 AND host ~ '^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$'),
  execution_id uuid UNIQUE,
  generation bigint CHECK (generation BETWEEN 1 AND 9007199254740991),
  deadline_at timestamptz CHECK (isfinite(deadline_at) AND date_trunc('second',deadline_at)=deadline_at),
  state text NOT NULL DEFAULT 'issuing' CHECK (state IN ('issuing','issued','consumed','publishing','delivered','confirmed','confirmed_held','closing','closed')),
  closure_receipt_id uuid UNIQUE,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  CHECK ((execution_id IS NULL) = (generation IS NULL)),
  CHECK (execution_id IS NOT NULL OR (deadline_at IS NULL AND state IN ('issuing','closing'))),
  CHECK (state<>'closed' OR closure_receipt_id IS NOT NULL),
  CHECK (closure_receipt_id IS NULL OR state IN ('closing','closed'))
);
-- Shared live identity predicate. Closing deliberately checks the immutable original identity instead, even if a newer snapshot has arrived.
CREATE FUNCTION billing_source_founding_execution_binding_matches(e billing_source_founding_executions) RETURNS boolean LANGUAGE sql VOLATILE AS $$
  SELECT EXISTS (
    SELECT 1 FROM billing_source_subscriptions s
    JOIN customers c ON c.tenant_id=s.control_tenant_id
    JOIN entitlement_state st ON st.control_tenant_id=s.control_tenant_id
    JOIN shared_onboardings o ON o.control_tenant_id=s.control_tenant_id
    JOIN shared_jobs j ON j.id=o.job_id
    JOIN shared_registry_bindings b ON b.control_tenant_id=s.control_tenant_id
    WHERE s.subscription_id=e.subscription_id AND s.control_tenant_id=e.control_tenant_id AND s.revision=e.source_revision
      AND s.pull_seen_revision>=s.revision AND s.status IN ('founding','active') AND st.source='billing_source'
      AND c.enrollment_request_id=e.request_id AND o.request_id=e.request_id AND o.job_id=e.job_id AND o.job_digest=e.payload_digest
      AND o.founding_sha256=e.founding_digest AND o.database_name=e.database_name AND o.host=e.host
      AND j.control_tenant_id=e.control_tenant_id AND j.attempt_id=e.attempt_id AND j.fence=e.fence
      AND j.issuer=o.issuer AND j.actor_uid=o.actor_uid AND j.payload_digest=e.payload_digest
      AND j.payload->>'operation'='provision' AND j.payload->>'requestId'=e.request_id::text
      AND j.payload->>'foundingSha256'=e.founding_digest
      AND j.payload#>>'{binding,database}'=e.database_name AND j.payload#>>'{binding,filestore}'=e.filestore
      AND j.payload#>>'{binding,tenantId}'=o.tenant_slug AND b.tenant_id=o.tenant_slug
      AND b.database_name=e.database_name AND b.filestore=e.filestore AND b.host=e.host AND NOT b.retired
  )
$$;
CREATE FUNCTION billing_source_founding_execution_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='DELETE' THEN RAISE EXCEPTION 'founding execution attempts are permanent'; END IF;
  IF TG_OP='INSERT' THEN
    IF NEW.state<>'issuing' OR NEW.execution_id IS NOT NULL OR NEW.generation IS NOT NULL OR NEW.deadline_at IS NOT NULL
      OR NEW.closure_receipt_id IS NOT NULL THEN RAISE EXCEPTION 'founding execution must start issuing'; END IF;
  ELSE
    IF ROW(NEW.job_id,NEW.subscription_id,NEW.source_revision,NEW.request_id,NEW.control_tenant_id,NEW.attempt_id,NEW.fence,
      NEW.payload_digest,NEW.founding_digest,NEW.database_name,NEW.filestore,NEW.host,NEW.created_at)
      IS DISTINCT FROM ROW(OLD.job_id,OLD.subscription_id,OLD.source_revision,OLD.request_id,OLD.control_tenant_id,OLD.attempt_id,OLD.fence,
      OLD.payload_digest,OLD.founding_digest,OLD.database_name,OLD.filestore,OLD.host,OLD.created_at)
      OR (OLD.execution_id IS NOT NULL AND ROW(NEW.execution_id,NEW.generation,NEW.deadline_at) IS DISTINCT FROM ROW(OLD.execution_id,OLD.generation,OLD.deadline_at))
      OR (OLD.closure_receipt_id IS NOT NULL AND NEW.closure_receipt_id IS DISTINCT FROM OLD.closure_receipt_id)
      OR NOT (NEW.state=OLD.state OR NEW.state='closing' AND OLD.state NOT IN ('closed','confirmed','confirmed_held')
        OR OLD.state='issuing' AND NEW.state='issued' OR OLD.state='issued' AND NEW.state='consumed'
        OR OLD.state='consumed' AND NEW.state='publishing' OR OLD.state='publishing' AND NEW.state='delivered'
        OR OLD.state='delivered' AND NEW.state='confirmed' OR OLD.state='closing' AND NEW.state IN ('closed','confirmed_held')) THEN
      RAISE EXCEPTION 'founding execution identity or state is immutable';
    END IF;
  END IF;
  IF NEW.state NOT IN ('closing','closed','confirmed','confirmed_held') THEN
    PERFORM 1 FROM billing_source_subscriptions WHERE subscription_id=NEW.subscription_id FOR SHARE;
    PERFORM 1 FROM customers WHERE tenant_id=NEW.control_tenant_id FOR SHARE;
    PERFORM 1 FROM entitlement_state WHERE control_tenant_id=NEW.control_tenant_id FOR SHARE;
    PERFORM 1 FROM shared_onboardings WHERE request_id=NEW.request_id FOR SHARE;
    PERFORM 1 FROM shared_jobs WHERE id=NEW.job_id FOR SHARE;
    IF NOT billing_source_founding_execution_binding_matches(NEW)
      OR (NEW.deadline_at IS NOT NULL AND NEW.deadline_at<=clock_timestamp()) THEN
      RAISE EXCEPTION 'founding execution live binding changed';
    END IF;
    IF TG_OP='INSERT' AND NOT EXISTS (SELECT 1 FROM shared_jobs WHERE id=NEW.job_id AND state='running' AND lease_until>clock_timestamp()) THEN
      RAISE EXCEPTION 'founding execution current claim required';
    END IF;
  END IF;
  IF NEW.state='confirmed' AND NOT EXISTS (
    SELECT 1 FROM shared_onboardings o JOIN shared_jobs j ON j.id=o.job_id JOIN tenants t ON t.id=o.control_tenant_id
    JOIN shared_registry_bindings b ON b.control_tenant_id=o.control_tenant_id
    WHERE o.request_id=NEW.request_id AND o.control_tenant_id=NEW.control_tenant_id AND o.stage='active' AND t.status='active'
      AND o.job_id=NEW.job_id AND o.job_digest=NEW.payload_digest AND o.founding_sha256=NEW.founding_digest
      AND j.state='verified' AND j.control_tenant_id=NEW.control_tenant_id AND j.attempt_id=NEW.attempt_id AND j.fence=NEW.fence
      AND j.payload_digest=NEW.payload_digest AND j.receipt->>'payloadDigest'=NEW.payload_digest
      AND j.receipt->>'status'='verified' AND j.receipt->>'attemptId'=NEW.attempt_id::text
      AND b.enabled AND NOT b.retired AND b.host=NEW.host AND b.database_name=NEW.database_name AND b.filestore=NEW.filestore
  ) THEN RAISE EXCEPTION 'founding execution confirmation requires active route readback'; END IF;
  IF NEW.state='confirmed_held' AND (NEW.closure_receipt_id IS NOT NULL OR NOT EXISTS (
    SELECT 1 FROM shared_registry_bindings b WHERE b.control_tenant_id=NEW.control_tenant_id AND NOT b.enabled
      AND b.host=NEW.host AND b.database_name=NEW.database_name AND b.filestore=NEW.filestore
  )) THEN RAISE EXCEPTION 'reconciled founding success requires exact disabled route'; END IF;
  RETURN NEW;
END; $$;
CREATE TRIGGER billing_source_founding_execution_identity BEFORE INSERT OR UPDATE OR DELETE ON billing_source_founding_executions
  FOR EACH ROW EXECUTE FUNCTION billing_source_founding_execution_guard();

-- A closure can call the source outside a row lock because closure intent permanently prevents any concurrent route re-enable.
-- Lock the execution while checking, so an enable waiting for a committed closure reads its current state, not a stale snapshot.
CREATE FUNCTION billing_source_founding_execution_route_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE execution billing_source_founding_executions%ROWTYPE;
BEGIN
  IF NEW.enabled THEN
    SELECT * INTO execution FROM billing_source_founding_executions WHERE control_tenant_id=NEW.control_tenant_id FOR SHARE;
    IF FOUND AND (execution.state NOT IN ('delivered','confirmed')
      OR (execution.state='delivered' AND (NOT billing_source_founding_execution_binding_matches(execution)
          OR execution.deadline_at IS NOT NULL AND execution.deadline_at<=clock_timestamp()))) THEN
      RAISE EXCEPTION 'founding execution does not authorize routing';
    END IF;
    IF NOT FOUND AND EXISTS (SELECT 1 FROM shared_onboardings o JOIN entitlement_state st ON st.control_tenant_id=o.control_tenant_id
      WHERE o.control_tenant_id=NEW.control_tenant_id AND o.stage<>'active' AND st.source='billing_source') THEN
      RAISE EXCEPTION 'founding execution required before first routing';
    END IF;
  END IF;
  RETURN NEW;
END; $$;
CREATE TRIGGER billing_source_founding_execution_route_interlock BEFORE INSERT OR UPDATE ON shared_registry_bindings
  FOR EACH ROW EXECUTE FUNCTION billing_source_founding_execution_route_guard();
