-- Email and mobile are independent one-time proofs of the same submitted form. Existing ephemeral email-only codes cannot authorize the
-- new protocol and are invalidated; requests, leads, sessions and delivery budgets remain intact.
ALTER TABLE demo_requests ADD COLUMN email_verified_at timestamptz;
DELETE FROM demo_codes;
-- A legacy handoff was granted after email alone. Expire every unfinished handoff so neither its old status secret, a sealed credential
-- box nor an in-flight worker can complete that grant. Keep the sessions and leads; a new paired challenge may re-enter a running demo.
-- status_digest is required by the historical-row contract; its expired state and deadline make that non-secret digest unusable.
UPDATE demo_handoffs SET state='expired', credentials_box=NULL, enter_token_box=NULL, token_hash=NULL,
  expires_at=NULL, status_expires_at=LEAST(status_expires_at,now()) WHERE state IN ('pending','sealed','ready');
ALTER TABLE demo_codes DROP COLUMN exact_email_key,
  ADD COLUMN request_id uuid NOT NULL REFERENCES demo_requests(id) ON DELETE CASCADE,
  ADD COLUMN channel text NOT NULL CHECK (channel IN ('email','sms')),
  ADD COLUMN recipient_key bytea NOT NULL CHECK (octet_length(recipient_key)=32),
  ADD COLUMN issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  ADD PRIMARY KEY (request_id,channel);
ALTER TABLE demo_deliveries RENAME COLUMN email_key TO recipient_key;
ALTER INDEX demo_deliveries_email RENAME TO demo_deliveries_recipient;
ALTER TABLE demo_deliveries ADD COLUMN channel text NOT NULL DEFAULT 'email' CHECK (channel IN ('email','sms'));
