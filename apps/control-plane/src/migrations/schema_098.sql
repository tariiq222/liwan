-- One stopped-account mechanism: the subscription's own state, with the vendor's suspension beside it.
--
-- `cancelled` now stops the tenant the way an unpaid subscription does: read-only, with export. The status the tenant is sent, the
-- pending-push index and its statistics change together with commercial/suspension.ts.
CREATE OR REPLACE FUNCTION track_suspension_delivery() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  wanted text := CASE WHEN NEW.state IN ('suspended','cancelled') OR NEW.manual_suspension THEN 'suspended' ELSE 'active' END;
  previous text := CASE WHEN OLD.state IN ('suspended','cancelled') OR OLD.manual_suspension THEN 'suspended' ELSE 'active' END;
  wanted_reason text := CASE WHEN NEW.manual_suspension THEN 'vendor' WHEN NEW.state IN ('suspended','cancelled') THEN 'non_payment' END;
  previous_reason text := CASE WHEN OLD.manual_suspension THEN 'vendor' WHEN OLD.state IN ('suspended','cancelled') THEN 'non_payment' END;
BEGIN
  IF wanted <> previous OR wanted_reason IS DISTINCT FROM previous_reason THEN
    NEW.tenant_status_failures := 0;
    NEW.tenant_status_next_at := NULL;
  END IF;
  IF NEW.tenant_status_pushed IS DISTINCT FROM wanted OR NEW.tenant_suspension_reason_pushed IS DISTINCT FROM wanted_reason THEN
    NEW.tenant_status_pending_since := COALESCE(OLD.tenant_status_pending_since,now());
  ELSE
    NEW.tenant_status_pending_since := NULL;
  END IF;
  RETURN NEW;
END $$;

-- A vendor suspension no longer changes the state, so it is its own way out of service. A move between two ways out keeps the first time.
CREATE OR REPLACE FUNCTION track_left_service() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT (NEW.state IN ('suspended','cancelled') OR NEW.manual_suspension) THEN
    NEW.left_service_at := NULL;
  ELSIF TG_OP='INSERT' THEN
    NEW.left_service_at := COALESCE(NEW.left_service_at,now());
  ELSIF NOT (OLD.state IN ('suspended','cancelled') OR OLD.manual_suspension) THEN
    NEW.left_service_at := now();
  END IF;
  RETURN NEW;
END $$;

-- A subscription the vendor suspended goes back to the state it had; `manual_suspension` alone keeps it stopped.
UPDATE subscriptions SET state=COALESCE(suspended_from,'active'),suspended_from=NULL,revision=revision+1
  WHERE state='suspended' AND manual_suspension;
ALTER TABLE subscriptions DROP COLUMN suspended_from;

-- A refund or a cancellation that was about to drop its subscription to the free base ends the subscription instead.
UPDATE orders o SET cancelled=true FROM free_base_locks l
  WHERE l.order_id=o.id AND l.state='ordered' AND l.cause IN ('refund','cancelled') AND NOT o.cancelled AND o.fulfillment_state<>'applied';
UPDATE subscriptions s SET state='cancelled',grace_ends_at=NULL,target_revision_id=CASE WHEN l.state='ordered' THEN NULL ELSE s.target_revision_id END,
    cancel_requested_at=NULL,cancel_requested_by=NULL,cancel_reason=NULL,auto_renew_enabled=false,revision=s.revision+1
  FROM free_base_locks l WHERE l.subscription_id=s.id AND l.state IN ('pending','ordered') AND l.cause IN ('refund','cancelled') AND s.state<>'cancelled';
UPDATE free_base_locks SET state='superseded',reason=NULL WHERE state IN ('pending','ordered') AND cause IN ('refund','cancelled');

-- A subscription that was already cancelled has a stop to deliver: its clock starts now.
UPDATE subscriptions SET tenant_status_pending_since=now()
  WHERE state='cancelled' AND tenant_status_pushed IS DISTINCT FROM 'suspended' AND tenant_status_pending_since IS NULL;

DROP STATISTICS subscriptions_tenant_status_pending_stats;
DROP INDEX subscriptions_tenant_status_pending;
CREATE INDEX subscriptions_tenant_status_pending ON subscriptions(manual_suspension DESC, tenant_status_next_at NULLS FIRST, id)
  WHERE (CASE WHEN (tenant_status_pushed IS DISTINCT FROM CASE WHEN (state IN ('suspended','cancelled') OR manual_suspension) THEN 'suspended' ELSE 'active' END
    OR tenant_suspension_reason_pushed IS DISTINCT FROM CASE WHEN manual_suspension THEN 'vendor' WHEN state IN ('suspended','cancelled') THEN 'non_payment' END)
    THEN true ELSE false END);
CREATE STATISTICS subscriptions_tenant_status_pending_stats ON (
  CASE WHEN (tenant_status_pushed IS DISTINCT FROM CASE WHEN (state IN ('suspended','cancelled') OR manual_suspension) THEN 'suspended' ELSE 'active' END
    OR tenant_suspension_reason_pushed IS DISTINCT FROM CASE WHEN manual_suspension THEN 'vendor' WHEN state IN ('suspended','cancelled') THEN 'non_payment' END)
    THEN true ELSE false END
) FROM subscriptions;
