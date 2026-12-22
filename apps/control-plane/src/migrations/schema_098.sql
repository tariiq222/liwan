-- The entitlement seam: what a tenant may run (an immutable release) and the state of its delivery, owned by the delivery
-- engine instead of the billing tables. The shared worker reads only these two tables. Billing writes them through the
-- triggers below ("billing writer"); D4 drops those triggers together with the billing tables.

-- One release per entitlement a source authorized for a tenant. A billing release's id is its order's id, so every stored
-- job payload (authority.order_id) still names it, and its created_at is the order's (the order every re-delivery took
-- before the seam: newest created first). Nothing but `authorized` and `applied_at` ever changes.
CREATE TABLE entitlement_releases (
  id uuid PRIMARY KEY,
  control_tenant_id uuid NOT NULL REFERENCES tenants(id),
  source text NOT NULL CHECK (source IN ('billing')),
  revision_id uuid NOT NULL,
  entitlement jsonb NOT NULL CHECK (jsonb_typeof(entitlement)='object' AND entitlement ?& ARRAY['modules','features','digest','compiler_version']),
  authorized boolean NOT NULL,
  applied_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX entitlement_releases_revision_idx ON entitlement_releases(control_tenant_id, revision_id, created_at DESC, id DESC);

-- One row per tenant: the applied release, the lifecycle status and the delivery state of that status.
-- `applied_release_id` names a release of the subscription's applied revision, never of another one. When
-- billing_follow_applied_revision or the backfill sets it, it is the newest applied release of that revision (created_at DESC, id DESC);
-- billing_apply_release sets the last release applied for that revision. Readers that need the newest one pick it themselves.
-- `coverage_revision` fences commercial expiry pushes (was subscriptions.commercial_expiry_revision); the status_* columns record what Odoo
-- confirmed (were subscriptions.tenant_status_* and tenant_suspension_reason_pushed).
CREATE TABLE entitlement_state (
  control_tenant_id uuid PRIMARY KEY REFERENCES tenants(id),
  applied_release_id uuid REFERENCES entitlement_releases(id),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','ended')),
  suspension_reason text CHECK (suspension_reason IN ('non_payment','vendor')),
  ended_at timestamptz,
  coverage_revision integer NOT NULL DEFAULT 0 CHECK (coverage_revision >= 0),
  status_pushed text DEFAULT 'active' CHECK (status_pushed IN ('active','suspended')),
  suspension_reason_pushed text CHECK (suspension_reason_pushed IN ('non_payment','vendor')),
  status_failures integer NOT NULL DEFAULT 0 CHECK (status_failures >= 0),
  status_next_at timestamptz,
  status_pending_since timestamptz,
  CHECK ((status='suspended') = (suspension_reason IS NOT NULL)),
  CHECK ((status='ended') = (ended_at IS NOT NULL))
);

-- Billing writer: the order rule that lets a release be delivered, copied from subscription-reconfigure.ts (an order is
-- released when paid or free and not cancelled, or reversed after it was applied). An unpaid replacement
-- (awaiting_payment) and an order reversed before delivery are therefore never authorized.
CREATE FUNCTION billing_release_authorized(o orders) RETURNS boolean LANGUAGE sql IMMUTABLE AS $$
  SELECT NOT o.cancelled AND (o.payment_state IN ('paid','not_required') OR (o.payment_state='reversed' AND o.fulfillment_state='applied'))
$$;
-- Billing writer: the tenant status and suspension reason a subscription asks for, copied from commercial/suspension.ts.
CREATE FUNCTION billing_tenant_status(s subscriptions) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN (s.state='suspended' OR s.manual_suspension) THEN 'suspended' ELSE 'active' END
$$;
CREATE FUNCTION billing_suspension_reason(s subscriptions) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE WHEN s.manual_suspension THEN 'vendor' WHEN s.state='suspended' THEN 'non_payment' END
$$;

-- Backfill: a release for every order that reached delivery (it has a fulfillment effect) or was applied (a paid renewal
-- that keeps the applied revision is applied without an effect), on a subscription with a tenant.
INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized,applied_at,created_at)
  SELECT o.id, s.tenant_id, 'billing',
    o.target_revision_id,
    jsonb_build_object('modules', r.snapshot#>'{entitlement,modules}', 'features', r.snapshot#>'{entitlement,features}',
      'digest', r.snapshot#>'{entitlement,digest}', 'compiler_version', r.snapshot#>'{entitlement,compiler_version}'),
    billing_release_authorized(o),
    CASE WHEN o.fulfillment_state='applied' THEN COALESCE(e.applied_at, e.created_at, o.created_at) END,
    o.created_at
  FROM orders o
  JOIN subscriptions s ON s.id=o.subscription_id
  JOIN subscription_revisions r ON r.id=o.target_revision_id
  LEFT JOIN fulfillment_effects e ON e.order_id=o.id
  WHERE s.tenant_id IS NOT NULL AND (e.id IS NOT NULL OR o.fulfillment_state='applied');

-- Backfill: one state row per tenant from its subscription, carrying the delivery state as it is. The applied release is
-- the newest applied order of the applied revision, the order every re-delivery named before the seam.
INSERT INTO entitlement_state(control_tenant_id,applied_release_id,status,suspension_reason,coverage_revision,status_pushed,
    suspension_reason_pushed,status_failures,status_next_at,status_pending_since)
  SELECT DISTINCT ON (s.tenant_id) s.tenant_id,
    (SELECT rel.id FROM entitlement_releases rel WHERE rel.control_tenant_id=s.tenant_id
      AND rel.revision_id=s.applied_revision_id AND rel.applied_at IS NOT NULL ORDER BY rel.created_at DESC, rel.id DESC LIMIT 1),
    billing_tenant_status(s), billing_suspension_reason(s),
    s.commercial_expiry_revision, s.tenant_status_pushed,
    s.tenant_suspension_reason_pushed, s.tenant_status_failures, s.tenant_status_next_at, s.tenant_status_pending_since
  FROM subscriptions s WHERE s.tenant_id IS NOT NULL
  ORDER BY s.tenant_id, s.created_at DESC, s.id DESC;

-- A release is immutable: only its authorization and the time it was first applied change, and it is never deleted.
CREATE FUNCTION entitlement_release_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='DELETE' THEN RAISE EXCEPTION 'entitlement_release_immutable'; END IF;
  IF (to_jsonb(NEW)-'authorized'-'applied_at') IS DISTINCT FROM (to_jsonb(OLD)-'authorized'-'applied_at')
     OR (OLD.applied_at IS NOT NULL AND NEW.applied_at IS DISTINCT FROM OLD.applied_at) THEN
    RAISE EXCEPTION 'entitlement_release_immutable';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER entitlement_release_guard BEFORE UPDATE OR DELETE ON entitlement_releases
  FOR EACH ROW EXECUTE FUNCTION entitlement_release_guard();

-- `ended` is terminal: active and suspended move between each other or to ended, nothing leaves ended, its time stays, and
-- an ended tenant's row is never deleted.
CREATE FUNCTION entitlement_state_transition_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='DELETE' THEN
    IF OLD.status='ended' THEN RAISE EXCEPTION 'entitlement_ended'; END IF;
    RETURN OLD;
  END IF;
  IF OLD.status='ended' AND (NEW.status<>'ended' OR NEW.ended_at IS DISTINCT FROM OLD.ended_at) THEN
    RAISE EXCEPTION 'entitlement_ended';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER a_entitlement_state_transition_guard BEFORE UPDATE OR DELETE ON entitlement_state
  FOR EACH ROW EXECUTE FUNCTION entitlement_state_transition_guard();

-- Delivery of the status to Odoo (was track_suspension_delivery on subscriptions): a new wanted status or reason starts
-- its pushes afresh, and the pending clock runs while Odoo has not confirmed it, in either direction. An ended tenant has
-- nothing to push.
CREATE FUNCTION track_status_delivery() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='UPDATE' AND (NEW.status IS DISTINCT FROM OLD.status OR NEW.suspension_reason IS DISTINCT FROM OLD.suspension_reason) THEN
    NEW.status_failures := 0;
    NEW.status_next_at := NULL;
  END IF;
  IF NEW.status<>'ended' AND (NEW.status_pushed IS DISTINCT FROM NEW.status OR NEW.suspension_reason_pushed IS DISTINCT FROM NEW.suspension_reason) THEN
    NEW.status_pending_since := COALESCE(CASE WHEN TG_OP='UPDATE' THEN OLD.status_pending_since END, NEW.status_pending_since, now());
  ELSE
    NEW.status_pending_since := NULL;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER b_track_status_delivery BEFORE INSERT OR UPDATE ON entitlement_state
  FOR EACH ROW EXECUTE FUNCTION track_status_delivery();

-- Billing writer (D4 drops it): a delivered order becomes a release when its fulfillment effect is first recorded
-- (fulfillment.ts).
CREATE FUNCTION billing_record_release() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  o orders;
  s subscriptions;
BEGIN
  SELECT * INTO o FROM orders WHERE id=NEW.order_id;
  SELECT * INTO s FROM subscriptions WHERE id=o.subscription_id;
  IF s.tenant_id IS NULL THEN RAISE EXCEPTION 'entitlement_release_tenant_required'; END IF;
  IF EXISTS (SELECT 1 FROM entitlement_releases WHERE id=o.id) THEN RETURN NULL; END IF;
  INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized,created_at)
    SELECT o.id, s.tenant_id, 'billing', o.target_revision_id,
      jsonb_build_object('modules', r.snapshot#>'{entitlement,modules}', 'features', r.snapshot#>'{entitlement,features}',
        'digest', r.snapshot#>'{entitlement,digest}', 'compiler_version', r.snapshot#>'{entitlement,compiler_version}'),
      billing_release_authorized(o), o.created_at
    FROM subscription_revisions r WHERE r.id=o.target_revision_id
  ON CONFLICT (id) DO NOTHING;
  RETURN NULL;
END $$;
CREATE TRIGGER billing_record_release AFTER INSERT ON fulfillment_effects
  FOR EACH ROW EXECUTE FUNCTION billing_record_release();

-- Billing writer (D4 drops it): an order that becomes applied is the tenant's applied release when its revision is the
-- subscription's applied revision, as the newest applied order of that revision was before the seam (a replacement order
-- that targets an older revision than the one applied since does not take it over; billing_follow_applied_revision below
-- covers an order applied before its subscription moves). A paid renewal keeping the applied revision is applied without
-- an effect, so its release is created here. The worker's markApplied records the same values and is a no-op after this.
-- The pointer then names the last applied release of the applied revision, which is not always the newest by created_at DESC, id DESC
-- (that is what billing_follow_applied_revision and the backfill pick); readers choose the newest themselves where it matters.
CREATE FUNCTION billing_apply_release() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  s subscriptions;
  rel entitlement_releases;
BEGIN
  IF NEW.fulfillment_state<>'applied' OR (TG_OP='UPDATE' AND OLD.fulfillment_state='applied') THEN RETURN NULL; END IF;
  SELECT * INTO s FROM subscriptions WHERE id=NEW.subscription_id;
  IF s.tenant_id IS NULL THEN RETURN NULL; END IF;
  IF NOT EXISTS (SELECT 1 FROM entitlement_releases WHERE id=NEW.id) THEN
    INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized,created_at)
      SELECT NEW.id, s.tenant_id, 'billing', NEW.target_revision_id,
        jsonb_build_object('modules', r.snapshot#>'{entitlement,modules}', 'features', r.snapshot#>'{entitlement,features}',
          'digest', r.snapshot#>'{entitlement,digest}', 'compiler_version', r.snapshot#>'{entitlement,compiler_version}'),
        billing_release_authorized(NEW), NEW.created_at
      FROM subscription_revisions r WHERE r.id=NEW.target_revision_id
    ON CONFLICT (id) DO NOTHING;
  END IF;
  UPDATE entitlement_releases SET applied_at=now() WHERE id=NEW.id AND applied_at IS NULL RETURNING * INTO rel;
  IF rel.id IS NOT NULL AND rel.revision_id IS NOT DISTINCT FROM s.applied_revision_id THEN
    UPDATE entitlement_state SET applied_release_id=rel.id WHERE control_tenant_id=rel.control_tenant_id;
  END IF;
  RETURN NULL;
END $$;
CREATE TRIGGER billing_apply_release AFTER INSERT OR UPDATE OF fulfillment_state ON orders
  FOR EACH ROW EXECUTE FUNCTION billing_apply_release();

-- Billing writer (D4 drops it): when the subscription's applied revision changes, the tenant's applied release is the
-- newest applied release of the new revision (none: NULL). Receipts apply the order before they move the subscription,
-- so billing_apply_release has skipped it. The writer holds the subscription row, and the state row comes after it.
CREATE FUNCTION billing_follow_applied_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.tenant_id IS NULL THEN RETURN NULL; END IF;
  UPDATE entitlement_state SET applied_release_id=(SELECT rel.id FROM entitlement_releases rel
      WHERE rel.control_tenant_id=NEW.tenant_id AND rel.revision_id=NEW.applied_revision_id AND rel.applied_at IS NOT NULL
      ORDER BY rel.created_at DESC, rel.id DESC LIMIT 1)
    WHERE control_tenant_id=NEW.tenant_id;
  RETURN NULL;
END $$;
CREATE TRIGGER billing_follow_applied_revision AFTER UPDATE OF applied_revision_id ON subscriptions
  FOR EACH ROW WHEN (OLD.applied_revision_id IS DISTINCT FROM NEW.applied_revision_id)
  EXECUTE FUNCTION billing_follow_applied_revision();

-- Billing writer (D4 drops it): a change of payment, cancellation or fulfillment recomputes whether the release may be delivered.
CREATE FUNCTION billing_authorize_release() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE entitlement_releases SET authorized=billing_release_authorized(NEW)
    WHERE id=NEW.id AND authorized IS DISTINCT FROM billing_release_authorized(NEW);
  RETURN NULL;
END $$;
CREATE TRIGGER billing_authorize_release AFTER UPDATE OF payment_state, cancelled, fulfillment_state ON orders
  FOR EACH ROW EXECUTE FUNCTION billing_authorize_release();

-- Billing writer (D4 drops it): the subscription's state and manual suspension set the tenant's status and reason. The
-- row is created when the subscription is bound to its tenant. Billing never reopens an ended tenant.
CREATE FUNCTION billing_write_status() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.tenant_id IS NULL THEN RETURN NULL; END IF;
  INSERT INTO entitlement_state(control_tenant_id,status,suspension_reason)
    VALUES (NEW.tenant_id, billing_tenant_status(NEW), billing_suspension_reason(NEW))
  ON CONFLICT (control_tenant_id) DO UPDATE SET status=EXCLUDED.status, suspension_reason=EXCLUDED.suspension_reason
    WHERE entitlement_state.status<>'ended'
      AND (entitlement_state.status, entitlement_state.suspension_reason) IS DISTINCT FROM (EXCLUDED.status, EXCLUDED.suspension_reason);
  RETURN NULL;
END $$;
CREATE TRIGGER billing_write_status AFTER INSERT OR UPDATE OF state, manual_suspension, tenant_id ON subscriptions
  FOR EACH ROW EXECUTE FUNCTION billing_write_status();

-- The moved columns leave subscriptions with their delivery trigger, index and statistics.
DROP TRIGGER a_track_suspension_delivery ON subscriptions;
DROP FUNCTION track_suspension_delivery();
DROP STATISTICS subscriptions_tenant_status_pending_stats;
DROP INDEX subscriptions_tenant_status_pending;
ALTER TABLE subscriptions
  DROP COLUMN commercial_expiry_revision,
  DROP COLUMN tenant_status_pushed,
  DROP COLUMN tenant_suspension_reason_pushed,
  DROP COLUMN tenant_status_failures,
  DROP COLUMN tenant_status_next_at,
  DROP COLUMN tenant_status_pending_since;

-- The guard without the moved columns. Billing bumps the revision when it advances the seam's coverage counter
-- (entitlement_state.coverage_revision): no column of the row changes then, so a bump alone is allowed.
CREATE OR REPLACE FUNCTION subscription_revision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.id<>OLD.id OR NEW.customer_id<>OLD.customer_id THEN RAISE EXCEPTION 'subscription_identity_immutable'; END IF;
  IF (to_jsonb(NEW)-'revision'-'billing_blocked_at'-'renewal_failure'-'renewal_failed_at'-'left_service_at')
     IS DISTINCT FROM (to_jsonb(OLD)-'revision'-'billing_blocked_at'-'renewal_failure'-'renewal_failed_at'-'left_service_at') THEN
    IF NEW.revision<>OLD.revision+1 THEN RAISE EXCEPTION 'subscription_revision_conflict'; END IF;
  ELSIF NEW.revision<>OLD.revision AND NEW.revision<>OLD.revision+1 THEN RAISE EXCEPTION 'subscription_revision_conflict';
  END IF;
  RETURN NEW;
END $$;

-- The pending-push scan (entitlements/lifecycle.ts PENDING_STATUS_SQL), as schema_089 made it for subscriptions: vendor
-- suspensions first, no SQL LIMIT, the predicate wrapped in one boolean CASE with extended statistics so the planner sees
-- the true pending fraction and picks the partial index.
CREATE INDEX entitlement_state_status_pending ON entitlement_state((suspension_reason IS NOT DISTINCT FROM 'vendor') DESC, status_next_at NULLS FIRST, control_tenant_id)
  WHERE (CASE WHEN (status<>'ended' AND (status_pushed IS DISTINCT FROM status OR suspension_reason_pushed IS DISTINCT FROM suspension_reason))
    THEN true ELSE false END);
CREATE STATISTICS entitlement_state_status_pending_stats ON (
  CASE WHEN (status<>'ended' AND (status_pushed IS DISTINCT FROM status OR suspension_reason_pushed IS DISTINCT FROM suspension_reason))
    THEN true ELSE false END
) FROM entitlement_state;
