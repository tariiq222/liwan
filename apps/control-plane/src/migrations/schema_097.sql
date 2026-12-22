-- The signed events the Liwan instance sends to POST /v1/liwan/events (src/events): one row per envelope id, so a redelivery of a
-- handled event changes nothing. Only the id, the type and the outcome are kept, never the body or its data. Rows stay at least
-- 35 days (the sender redelivers for 30); the receiver prunes older ones itself. The runtime grants come from schema_087's
-- default privileges.
CREATE TABLE received_events (
  id uuid PRIMARY KEY,
  type text NOT NULL,
  status text NOT NULL CHECK (status IN ('handled', 'ignored', 'rejected')),
  reason text NULL CHECK (reason IS NULL OR reason ~ '^[a-z_]{1,40}$'),
  received_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX received_events_received_at ON received_events (received_at);
