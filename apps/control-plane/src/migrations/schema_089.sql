-- Index hygiene on hot control-plane queries, and an invoice number that no longer truncates.

-- shared_jobs: the dispatcher picks the oldest queued job (job-dispatcher.ts), the lease sweep scans running jobs by
-- lease_until (job-worker.ts), and the operation feed counts and pages by state then created_at (operation-feed.ts).
CREATE INDEX shared_jobs_queued_idx ON shared_jobs(created_at, id) WHERE state='queued';
CREATE INDEX shared_jobs_running_lease_idx ON shared_jobs(lease_until) WHERE state='running';
CREATE INDEX shared_jobs_state_idx ON shared_jobs(state, created_at DESC, id DESC);

-- The dispatcher's reconfigure recovery and the fulfillment reads join effects by job.
CREATE INDEX fulfillment_effects_job_idx ON fulfillment_effects(job_id);

-- The expiry delete in http.ts and shared-worker-main.ts.
CREATE INDEX service_nonces_expires_idx ON service_nonces(expires_at);

-- The pending-push scan (commercial/suspension.ts PENDING_TENANT_STATUS_SQL) compares the pushed status and reason with
-- the wanted ones and orders vendor suspensions first without a SQL LIMIT (the caller skips tenants with a running
-- reconfigure without counting them toward the batch limit). The old index (schema_030) ignored the reason column and
-- manual_suspension, and without a LIMIT PostgreSQL cannot estimate the selectivity of a raw `IS DISTINCT FROM ... OR ...`
-- predicate so it fell back to a sequential scan of subscriptions. Wrapping the predicate in a single boolean CASE
-- expression and recording extended statistics on it lets the planner see the true pending fraction and choose the
-- partial index (ordered Index Scan when few rows are pending, Bitmap Index Scan during a larger backlog).
DROP INDEX subscriptions_tenant_status_pending;
CREATE INDEX subscriptions_tenant_status_pending ON subscriptions(manual_suspension DESC, tenant_status_next_at NULLS FIRST, id)
  WHERE (CASE WHEN (tenant_status_pushed IS DISTINCT FROM CASE WHEN (state='suspended' OR manual_suspension) THEN 'suspended' ELSE 'active' END
    OR tenant_suspension_reason_pushed IS DISTINCT FROM CASE WHEN manual_suspension THEN 'vendor' WHEN state='suspended' THEN 'non_payment' END)
    THEN true ELSE false END);
CREATE STATISTICS subscriptions_tenant_status_pending_stats ON (
  CASE WHEN (tenant_status_pushed IS DISTINCT FROM CASE WHEN (state='suspended' OR manual_suspension) THEN 'suspended' ELSE 'active' END
    OR tenant_suspension_reason_pushed IS DISTINCT FROM CASE WHEN manual_suspension THEN 'vendor' WHEN state='suspended' THEN 'non_payment' END)
    THEN true ELSE false END
) FROM subscriptions;

-- schema_013 padded the sequence with lpad(..., 6), which cuts the number at 999999 + 1 (1000000 became 100000 and
-- collided with an earlier invoice). Pad to at least six digits and never cut.
CREATE FUNCTION invoice_next_number() RETURNS text LANGUAGE sql AS $$
  SELECT 'NSQ-' || to_char(now() AT TIME ZONE 'Asia/Riyadh','YYYY') || '-' || lpad(n::text, GREATEST(6, length(n::text)), '0')
  FROM (SELECT nextval('invoice_number_seq') AS n) next
$$;
CREATE OR REPLACE FUNCTION invoice_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='DELETE' THEN
    IF OLD.status<>'draft' THEN RAISE EXCEPTION 'invoice_immutable'; END IF;
    RETURN OLD;
  END IF;
  IF TG_OP='INSERT' THEN
    IF NEW.status<>'draft' AND NEW.number IS NULL THEN
      NEW.number := invoice_next_number();
      NEW.issued_at := COALESCE(NEW.issued_at, now());
    END IF;
    RETURN NEW;
  END IF;
  IF OLD.status='draft' THEN
    IF NEW.status<>'draft' AND NEW.number IS NULL THEN
      NEW.number := invoice_next_number();
      NEW.issued_at := COALESCE(NEW.issued_at, now());
    END IF;
    RETURN NEW;
  END IF;
  IF (to_jsonb(NEW)-'status'-'paid_at') IS DISTINCT FROM (to_jsonb(OLD)-'status'-'paid_at') THEN RAISE EXCEPTION 'invoice_immutable'; END IF;
  IF NEW.status<>OLD.status AND NOT (
    (OLD.status='issued' AND NEW.status IN ('paid','void','credit_pending')) OR (OLD.status='paid' AND NEW.status='credit_pending')
  ) THEN RAISE EXCEPTION 'invoice_transition_invalid'; END IF;
  RETURN NEW;
END $$;
