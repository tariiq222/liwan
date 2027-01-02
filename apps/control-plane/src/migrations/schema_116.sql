-- Worker-only CRM pair verification, consumed by the API without giving it the quote key.
-- A new worker revokes the old generation before probing. No credential or CRM identity is stored.
CREATE TABLE demo_crm_readiness (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  worker_id uuid NOT NULL,
  binding_hash bytea CHECK (binding_hash IS NULL OR octet_length(binding_hash)=32),
  verified_relation oid,
  verified_at timestamptz,
  expires_at timestamptz,
  CHECK ((binding_hash IS NULL AND verified_relation IS NULL AND verified_at IS NULL AND expires_at IS NULL)
    OR (binding_hash IS NOT NULL AND verified_relation IS NOT NULL AND verified_at IS NOT NULL AND expires_at IS NOT NULL
      AND expires_at > verified_at AND expires_at <= verified_at + interval '60 seconds'))
);
GRANT SELECT, INSERT, UPDATE ON demo_crm_readiness TO liwan_control_app;
