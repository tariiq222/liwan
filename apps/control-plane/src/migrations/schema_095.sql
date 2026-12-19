-- Public self sign-up is removed: customers are created by the vendor team. The sign-up challenge table (with the setup
-- draft and the handoff secret it carried) and the code delivery history had no other reader, so they go.
-- public_signup_trials stays: customers, fulfillment, the first-login trial and the deletion scrub still read it (the
-- trial claim the owner keeps, the accepted terms, the administrator's verified mobile), and a later part retires it with them.
DROP TABLE public_signup_deliveries;
DROP TABLE public_signups;

-- The handoff invitation (a link shown on the sign-up status page, never emailed) existed only for sign-up. An accepted or
-- expired one is a link that was handed over, which is the 'sent' state; nothing issues a 'handoff' row any more.
UPDATE admin_invitations SET delivery_status='sent' WHERE delivery_status='handoff';
ALTER TABLE admin_invitations DROP CONSTRAINT admin_invitations_delivery_status_check;
ALTER TABLE admin_invitations
  ADD CONSTRAINT admin_invitations_delivery_status_check
  CHECK(delivery_status IN ('queued','sent','failed','local_capture'));
