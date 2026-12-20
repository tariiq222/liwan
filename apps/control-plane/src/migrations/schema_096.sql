-- Public self sign-up is removed: customers are created by the vendor team. The sign-up challenge table (with the setup
-- draft and the handoff secret it carried) and the code delivery history had no other reader, so they go.
-- public_signup_trials stays: the customer's accepted terms, the administrator's verified mobile and the first-login trial of
-- a customer who signed up earlier still read it, and a later part retires it with them.
DROP TABLE public_signup_deliveries;
DROP TABLE public_signups;

-- The handoff invitation (a link shown on the sign-up status page, never emailed) existed only for sign-up. An accepted or
-- expired one is a link that was handed over, which is the 'sent' state; nothing issues a 'handoff' row any more.
UPDATE admin_invitations SET delivery_status='sent' WHERE delivery_status='handoff';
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
