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
