-- Public self sign-up is removed: customers are created by the vendor team. The sign-up challenge table (with the setup
-- draft and the handoff secret it carried) and the code delivery history had no other reader, so they go.
-- public_signup_trials stays: the customer's accepted terms, the administrator's verified mobile and the first-login trial of
-- a customer who signed up earlier still read it, and a later part retires it with them.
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
