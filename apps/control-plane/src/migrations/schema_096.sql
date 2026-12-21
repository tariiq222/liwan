-- Public self sign-up is removed: customers are created by the vendor team. The sign-up challenge table (with the setup
-- draft and the handoff secret it carried) and the code delivery history had no other reader, so they go.
-- public_signup_trials goes last, with the administrator mobile column that only sign-up filled and the first-login trial wait
-- (a trial whose clock started at the administrator's first sign-in): see the end of this file.
DROP TABLE public_signup_deliveries;
DROP TABLE public_signups;

-- The handoff invitation (a link shown on the sign-up status page, never emailed) existed only for sign-up, and nothing issues a
-- 'handoff' row any more. An accepted one is a link that was used, which is the 'sent' state. An unaccepted one is a link nobody
-- can reach, so it is deleted instead of relabelled 'sent': a row labelled 'sent' would make the invitation worker answer with it and
-- send nothing, while no email was ever sent.
-- A workspace that holds an unaccepted handoff link, no accepted invitation and no live emailed one (unrevoked, unexpired) is left with
-- only dead rows once the handoff link goes (every handoff issue revoked the earlier links). The worker answers a tenant's latest
-- invitation row as it is, so those dead rows would block the new email: they go with the handoff link. A pending invitation.send
-- row of a deleted invitation is closed by the sender as superseded. A workspace that never held a handoff link is not touched.
DELETE FROM admin_invitations d
  WHERE d.consumed_at IS NULL
    AND d.tenant_id IN (
      SELECT h.tenant_id FROM admin_invitations h
      WHERE h.delivery_status = 'handoff' AND h.consumed_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM admin_invitations a WHERE a.tenant_id = h.tenant_id AND a.consumed_at IS NOT NULL)
        AND NOT EXISTS (SELECT 1 FROM admin_invitations l WHERE l.tenant_id = h.tenant_id AND l.delivery_status <> 'handoff'
          AND l.consumed_at IS NULL AND l.revoked_at IS NULL AND l.expires_at > now()));
UPDATE admin_invitations SET delivery_status='sent' WHERE delivery_status='handoff' AND consumed_at IS NOT NULL;
DELETE FROM admin_invitations WHERE delivery_status='handoff';
-- Every earlier sign-up customer whose workspace is already activated and still live (not deleting, deleted or retired, as
-- tenant-deletion.ts decides it) and who now holds no invitation of any kind for the current login and no accepted one for the workspace (a manager already
-- accepted, then the login was changed) is invited by email through the same first-activation
-- row fulfillment writes (enqueueOutbox: kind, aggregate_id, dedupe_key and payload), so the worker issues and mails the link the
-- normal way. The subscription's own state does not matter: a suspended or cancelled workspace still needs a way in. A first-activation
-- row that already ran (done or failed) is re-armed as a fresh pending row, since the plain conflict would leave the customer with
-- nothing. A customer with no administrator login is left out: the worker would refuse it as not ready on every retry. A subscription
-- not yet activated needs nothing, because its first activation always enqueues.
INSERT INTO commercial_outbox(id, kind, aggregate_id, dedupe_key, payload)
  SELECT gen_random_uuid(), 'invitation.issue', s.id::text, 'first-activation', jsonb_build_object('subscription_id', s.id)
  FROM subscriptions s
  JOIN customers c ON c.id = s.customer_id
  JOIN public_signup_trials t ON t.customer_id = c.id
  JOIN tenants tn ON tn.id = s.tenant_id
  LEFT JOIN shared_registry_bindings b ON b.control_tenant_id = tn.id
  WHERE s.tenant_id IS NOT NULL AND s.applied_revision_id IS NOT NULL AND length(COALESCE(c.admin_login, '')) > 0
    AND NOT (tn.status IN ('deleting','deleted') OR COALESCE(b.retired, false))
    AND NOT EXISTS (SELECT 1 FROM admin_invitations i WHERE i.tenant_id = s.tenant_id AND i.admin_login = c.admin_login)
    AND NOT EXISTS (SELECT 1 FROM admin_invitations a WHERE a.tenant_id = s.tenant_id AND a.consumed_at IS NOT NULL)
  ON CONFLICT (kind, aggregate_id, dedupe_key) DO UPDATE
    SET status='pending', attempts=0, next_attempt_at=now(), processed_at=NULL, created_at=now(), payload=EXCLUDED.payload
    WHERE commercial_outbox.status <> 'pending';
ALTER TABLE admin_invitations DROP CONSTRAINT admin_invitations_delivery_status_check;
ALTER TABLE admin_invitations
  ADD CONSTRAINT admin_invitations_delivery_status_check
  CHECK(delivery_status IN ('queued','sent','failed','local_capture'));

-- The owner alert of a completed sign-up is gone with the event. A stored one (held in a burst, pending, failed or done) names an event
-- the alert scan no longer knows: it would stop the scan and render an empty message, so every one is deleted, in every state.
DELETE FROM commercial_outbox WHERE kind='vendor.alert' AND payload->>'event'='signup';

-- A slug was held from sign-up completion until the workspace existed; nothing holds one now. A held slug is released so the label is free
-- again (the customer's workspace is created with a label derived from its request), and the state leaves the check.
DELETE FROM workspace_slugs WHERE state='held';
ALTER TABLE workspace_slugs DROP CONSTRAINT workspace_slugs_state_check;
ALTER TABLE workspace_slugs ADD CONSTRAINT workspace_slugs_state_check CHECK (state IN ('active','retired'));

-- A sign-up customer's trial waited for its administrator's first sign-in: the subscription is trialing with no end date, or is
-- suspended by the vendor out of that state (suspended_from='trialing', the reading fulfillment and usage use) and returns to it
-- with no date on resume. The sign-in surface is gone, so the wait ends here and the subscription holds what a vendor-started trial holds.
-- A delivered workspace already runs on the free base (it was delivered with a past cutoff), so its trial ends now and the normal
-- expiry job lapses it the way it lapses any ended trial; the vendor can reopen a trial by hand. An undelivered one gets the plan's
-- trial days from now (the target revision's plan, as the trial start reads it), and delivery restarts that clock if provisioning is late.
UPDATE subscriptions s
  SET trial_ends_at = now() + CASE WHEN s.applied_revision_id IS NULL THEN COALESCE((
        SELECT p.trial_days FROM subscription_revisions r JOIN plan_revisions p ON p.id = (r.snapshot->>'plan_revision_id')::uuid
        WHERE r.id = s.target_revision_id), 0) * interval '24 hours' ELSE interval '0' END,
    revision = revision + 1
  WHERE (s.state = 'trialing' OR s.suspended_from = 'trialing') AND s.trial_ends_at IS NULL
    AND EXISTS (SELECT 1 FROM public_signup_trials t WHERE t.customer_id = s.customer_id AND t.requires_first_login);

-- The administrator mobile only sign-up filled is part of the onboarding request's digest: dropping it changes the digest a replay
-- computes, so an onboarding that a replay can still reach and that holds a mobile would answer idempotency_conflict for good. It is
-- refused here, naming the requests, rather than guessed at. Which orders exist or how they stand does not matter: a failed order is
-- retried, a later new order of the customer reads the stored onboarding, and an order awaiting payment becomes paid. What decides is
-- reachability from the customer, as enrollNewOrder reads it: the customer's enrollment_request_id names the onboarding, and the
-- onboarding has no job yet or the customer's subscription is not linked to a workspace. enrollNewOrder is the only writer of the
-- mobile and it sets that request id first, so an onboarding no customer owns holds none. The remedy is in the operations runbook
-- (4.1.5): finish the onboarding, or detach one that will never be delivered by clearing the customer's request id.
DO $$
DECLARE stranded text;
BEGIN
  SELECT string_agg(o.request_id::text, ', ') INTO stranded FROM shared_onboardings o
    WHERE o.admin_mobile IS NOT NULL AND EXISTS (
      SELECT 1 FROM customers c WHERE c.enrollment_request_id = o.request_id
        AND (o.job_id IS NULL OR NOT EXISTS (SELECT 1 FROM subscriptions s WHERE s.customer_id = c.id AND s.tenant_id IS NOT NULL)));
  IF stranded IS NOT NULL THEN
    RAISE EXCEPTION 'shared_onboarding_unfinished_with_mobile: finish these onboardings with the running release, or detach the ones that will never be delivered (runbook 4.1.5), then migrate again: %', stranded;
  END IF;
END $$;
ALTER TABLE shared_onboardings DROP COLUMN admin_mobile;
DROP TABLE public_signup_trials;
