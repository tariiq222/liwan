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

-- A trial ends like a period does: its first invoice is a renewal, and an unpaid one stops the account as it is. The free base, its locks, the
-- separate trial checkout and the ledger of what a trial had already paid are gone.
--
-- What a running trial still owed under the old rules is taken back: nothing is due in a trial, and the first invoice bills the whole agreed
-- configuration. An AI top-up is charged at once as before, and an invoice with a transfer beside it stays for finance or sales to settle.
CREATE TEMP TABLE trial_unpaid ON COMMIT DROP AS
  SELECT o.id,o.subscription_id,o.target_revision_id FROM orders o JOIN subscriptions s ON s.id=o.subscription_id JOIN invoices i ON i.order_id=o.id
  WHERE (s.state='trialing' OR EXISTS (SELECT 1 FROM free_base_locks l WHERE l.subscription_id=s.id AND l.state IN ('pending','ordered')))
    AND s.applied_revision_id IS NOT NULL AND o.payment_state='awaiting_payment' AND NOT o.cancelled AND o.fulfillment_state='not_started' AND i.status='issued'
    AND EXISTS (SELECT 1 FROM invoice_lines n WHERE n.invoice_id=i.id AND n.kind NOT IN ('ai_topup','tax'))
    AND NOT EXISTS (SELECT 1 FROM bank_transfer_claims k WHERE k.invoice_id=i.id);
UPDATE orders SET cancelled=true,automatic_refund=true WHERE id IN (SELECT id FROM trial_unpaid);
UPDATE invoices SET status='void' WHERE status='issued' AND order_id IN (SELECT id FROM trial_unpaid);
UPDATE renewals SET status='superseded' WHERE order_id IN (SELECT id FROM trial_unpaid);
UPDATE commercial_branches SET state='archived',archived_at=now() WHERE kind='extra' AND state='pending' AND order_id IN (SELECT id FROM trial_unpaid);
UPDATE subscriptions s SET target_revision_id=NULL,revision=revision+1 FROM trial_unpaid u WHERE u.subscription_id=s.id AND u.target_revision_id=s.target_revision_id;

-- A trial whose drop to the free base was never delivered is a trial past its end: the renewal run issues its first invoice and the expiry run
-- stops it when that stays unpaid.
UPDATE orders o SET cancelled=true FROM free_base_locks l
  WHERE l.order_id=o.id AND l.state='ordered' AND l.cause IN ('trial_end','first_invoice_unpaid') AND NOT o.cancelled AND o.fulfillment_state<>'applied';
UPDATE subscriptions s SET state='trialing',trial_ends_at=l.trial_ended_at,grace_ends_at=NULL,
    target_revision_id=CASE WHEN s.target_revision_id=o.target_revision_id THEN NULL ELSE s.target_revision_id END,revision=s.revision+1
  FROM free_base_locks l LEFT JOIN orders o ON o.id=l.order_id
  WHERE l.subscription_id=s.id AND l.state IN ('pending','ordered') AND l.cause IN ('trial_end','first_invoice_unpaid') AND s.state<>'cancelled'
    AND (o.id IS NULL OR o.fulfillment_state<>'applied');
UPDATE renewals SET status='superseded' WHERE status='failed';

-- A first period already paid ends its trial. The old payment did so itself, except under a vendor suspension, whose state was not the trial's.
UPDATE subscriptions s SET state='active',grace_ends_at=NULL,revision=revision+1
  WHERE s.state='trialing' AND EXISTS (SELECT 1 FROM renewals r WHERE r.subscription_id=s.id AND r.status='paid');

-- A trial that is over keeps the day it really ended as a fact. One that went on without a paid period was settled at no charge, which is now a
-- period like any other.
UPDATE subscriptions s SET trial_ends_at=COALESCE(s.trial_ended_at,l.trial_ended_at),revision=s.revision+1
  FROM subscriptions x LEFT JOIN free_base_locks l ON l.subscription_id=x.id
  WHERE x.id=s.id AND s.state<>'trialing' AND s.trial_ends_at IS DISTINCT FROM COALESCE(s.trial_ended_at,l.trial_ended_at)
    AND COALESCE(s.trial_ended_at,l.trial_ended_at) IS NOT NULL;
INSERT INTO renewals(id,subscription_id,period_start,period_end,status)
  SELECT gen_random_uuid(),s.id,p.start,GREATEST(s.renewal_at,p.start+1),'paid' FROM subscriptions s LEFT JOIN free_base_locks l ON l.subscription_id=s.id
    CROSS JOIN LATERAL (SELECT LEAST(COALESCE(l.period_start,(s.trial_ends_at AT TIME ZONE 'Asia/Riyadh')::date),s.renewal_at-1) AS start) p
  WHERE s.state IN ('active','past_due','suspended') AND s.trial_ends_at IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM renewals r WHERE r.subscription_id=s.id AND r.status<>'superseded');

-- A trial that waited for its administrator to sign in starts now. Every trial renews on the day it ends.
UPDATE subscriptions s SET trial_ends_at=now() + make_interval(days => p.trial_days),revision=s.revision+1
  FROM subscription_revisions r JOIN plan_revisions p ON p.id=(r.snapshot->>'plan_revision_id')::uuid
  WHERE r.id=s.applied_revision_id AND s.state='trialing' AND s.trial_ends_at IS NULL;
UPDATE subscriptions SET renewal_at=(trial_ends_at AT TIME ZONE 'Asia/Riyadh')::date,revision=revision+1
  WHERE state='trialing' AND trial_ends_at IS NOT NULL AND renewal_at IS DISTINCT FROM (trial_ends_at AT TIME ZONE 'Asia/Riyadh')::date;

-- A trial checkout paid but not delivered yet bought its period together with a newer configuration. A renewal delivers none now, so the period starts
-- at once and the order becomes the change that brings the configuration.
UPDATE subscriptions s SET renewal_at=GREATEST(s.renewal_at,r.period_end),revision=s.revision+1 FROM orders o JOIN renewals r ON r.order_id=o.id
  WHERE o.subscription_id=s.id AND o.kind='renewal' AND o.target_revision_id=s.target_revision_id AND NOT o.cancelled AND o.payment_state IN ('paid','not_required') AND r.status='paid';
UPDATE orders o SET kind='change' FROM subscriptions s
  WHERE o.subscription_id=s.id AND o.kind='renewal' AND o.target_revision_id=s.target_revision_id AND NOT o.cancelled AND o.payment_state IN ('paid','not_required');

-- A delivery not finished yet that still carries a trial date or a fallback no longer parses, which would also stop the recovery of every other one.
-- It closes and frees its key, and the order it was for is delivered again under the same operation, so what had already reached the workspace is found there.
CREATE TEMP TABLE trial_jobs ON COMMIT DROP AS
  SELECT j.id,j.payload->'authority'->>'order_id' AS order_id FROM shared_jobs j WHERE j.state IN ('queued','running','needs_intervention') AND j.payload->>'operation'='reconfigure'
    AND (j.payload ? 'origin' OR COALESCE(j.payload->'authority'->'trial_ends_at','null'::jsonb)<>'null'::jsonb
      OR j.payload->'authority' ?| ARRAY['post_trial_features','post_trial_modules','post_trial_digest','recoverable_predecessors','ai_expected_post_trial_digest']);
ALTER TABLE shared_jobs DISABLE TRIGGER shared_job_identity;
UPDATE shared_jobs SET state='failed',lease_until=NULL,business_key=business_key||':schema-098' WHERE id IN (SELECT id FROM trial_jobs);
ALTER TABLE shared_jobs ENABLE TRIGGER shared_job_identity;
UPDATE fulfillment_effects SET job_id=NULL WHERE receipt IS NULL AND job_id IN (SELECT id FROM trial_jobs);
UPDATE orders SET fulfillment_state='queued',fulfillment_retries=0,fulfillment_retry_at=NULL,fulfillment_failure_code=NULL
  WHERE id::text IN (SELECT order_id FROM trial_jobs) AND NOT cancelled AND payment_state IN ('paid','not_required') AND fulfillment_state<>'applied';
INSERT INTO commercial_outbox(id,kind,aggregate_id,dedupe_key,payload)
  SELECT gen_random_uuid(),'fulfillment.enqueue',o.id::text,'schema-098',jsonb_build_object('order_id',o.id,'subscription_id',o.subscription_id,'target_revision_id',o.target_revision_id)
  FROM orders o WHERE o.id::text IN (SELECT order_id FROM trial_jobs) AND NOT o.cancelled AND o.fulfillment_state='queued';

-- Mails and alerts of events that no longer exist.
DELETE FROM commercial_outbox WHERE kind='free_base.locked' OR (kind='vendor.alert' AND payload->>'event' IN ('trial_converted','trial_free_base'));

-- The deferred checks of the rows changed above run now: a table with checks waiting cannot be altered.
SET CONSTRAINTS ALL IMMEDIATE;
DROP TABLE free_base_locks;
ALTER TABLE subscriptions DROP COLUMN trial_outcome, DROP COLUMN trial_ended_at, DROP COLUMN trial_paid_through;
ALTER TABLE tenants DROP COLUMN post_trial_supported, DROP COLUMN excess_supported;
DROP INDEX shared_jobs_trial_end_open;
ALTER TABLE shared_jobs DROP COLUMN recovery_attempts, DROP COLUMN recovery_at;
ALTER TABLE renewals DROP CONSTRAINT renewals_status_check,
  ADD CONSTRAINT renewals_status_check CHECK(status IN ('invoiced','charging','paid','past_due','suspended','superseded'));
ALTER TABLE payment_attempts DROP CONSTRAINT payment_attempts_review_complete, DROP COLUMN trial_ends_at,
  ADD CONSTRAINT payment_attempts_review_complete CHECK (CASE WHEN review_state IS NULL
    THEN num_nonnulls(receipt_id,recorded_by,reviewed_by,reviewed_at,review_reason)=0
    ELSE kind='bank_transfer' AND receipt_id IS NOT NULL AND recorded_by IS NOT NULL
      AND (review_state='pending') = (reviewed_by IS NULL) AND (review_state='pending') = (reviewed_at IS NULL)
      AND (review_state='rejected') = (review_reason IS NOT NULL) AND (review_state<>'rejected' OR status='canceled') END);

-- The sign-up claim goes with public sign-up. What is still read moves to the customer: the accepted terms, and the administrator's verified
-- mobile for a workspace that is not created yet. The email was the customer's `admin_login` already; the company domain had no reader.
ALTER TABLE customers
  ADD COLUMN terms_version text, ADD COLUMN terms_accepted_at timestamptz, ADD COLUMN terms_accepted_ip inet,
  ADD COLUMN admin_mobile text CHECK (admin_mobile ~ '^\+[1-9][0-9]{7,14}$'),
  ADD CONSTRAINT customers_terms_check CHECK (num_nulls(terms_version,terms_accepted_at,terms_accepted_ip) IN (0,3));
UPDATE customers c SET terms_version=t.terms_version,terms_accepted_at=t.terms_accepted_at,terms_accepted_ip=t.terms_accepted_ip,
    admin_mobile=CASE WHEN t.mobile ~ '^\+[1-9][0-9]{7,14}$' THEN t.mobile END
  FROM public_signup_trials t WHERE t.customer_id=c.id;
DROP TABLE public_signup_trials;

-- More trial time, the end of a subscription, and a transfer claim finance dismissed, are steps of the customer's log.
ALTER TABLE audit_events DROP CONSTRAINT audit_events_step_check,
  ADD CONSTRAINT audit_events_step_check CHECK (step IN ('receipt.uploaded','transfer.recorded','transfer.approved','transfer.rejected','transfer.claim_dismissed',
    'payment.bank_transfer_received','invoice.replaced','invoice.voided','subscription.suspended','subscription.resumed','subscription.ended','trial.extended','trial.reopened'));
