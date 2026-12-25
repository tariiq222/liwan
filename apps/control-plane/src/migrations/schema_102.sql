-- Disposable 24-hour demos (src/demo, docs/superpowers/specs/2026-12-21-disposable-24h-demo-design.md). A demo belongs to no customer and
-- no tenant: no table here references one, and nothing here is a billing record. The runtime grants come from schema_087's default
-- privileges. Visitor data lives in demo_requests (and the text of a quote) only, and goes when the demo ends or a day after the request.

-- One row per submitted form. `id` is the challenge id the site holds and the id of the reference on the CRM lead. `email_key` is an HMAC of
-- the lowercase address without its +tag, one per person: it outlives the visitor's fields and names nobody.
CREATE TABLE demo_requests (
  id uuid PRIMARY KEY,
  email_key bytea NOT NULL CHECK (octet_length(email_key) = 32),
  name text, company text, email text, mobile text, lang text CHECK (lang IN ('ar', 'en')), page_url text,
  intake_state text NOT NULL DEFAULT 'pending' CHECK (intake_state IN ('pending', 'received', 'refused', 'expired')),
  lead_id integer CHECK (lead_id > 0),
  verified_at timestamptz,
  -- What the lead was last to be told about this request, and when that became true. NULL: nothing to report.
  reference_state text CHECK (reference_state IN ('pending', 'active', 'ended', 'failed', 'refused')),
  reference_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  purged_at timestamptz,
  CHECK ((intake_state = 'received') = (lead_id IS NOT NULL)),
  CHECK ((reference_state IS NULL) = (reference_at IS NULL)),
  CHECK (reference_state IS NULL OR lead_id IS NOT NULL),
  CHECK (CASE WHEN purged_at IS NULL THEN num_nulls(name, company, email, mobile, lang) = 0
              ELSE num_nonnulls(name, company, email, mobile, lang, page_url) = 0 END)
);
CREATE INDEX demo_requests_email ON demo_requests (email_key, created_at DESC);
CREATE INDEX demo_requests_lead ON demo_requests (lead_id, reference_at DESC) WHERE reference_state IS NOT NULL;
CREATE INDEX demo_requests_unpurged ON demo_requests (created_at) WHERE purged_at IS NULL;

-- The one live code of an address, whichever request asked for it, so the five attempts belong to the code and a new form never adds more.
-- `exact_email_key` is an HMAC of the lowercase address with its +tag: a code proves one address, never another variant of it.
CREATE TABLE demo_codes (
  exact_email_key bytea PRIMARY KEY CHECK (octet_length(exact_email_key) = 32),
  code_digest bytea NOT NULL CHECK (octet_length(code_digest) = 32),
  attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
  expires_at timestamptz NOT NULL
);

-- The mail budget: one row per code mail that was sent or is being sent.
CREATE TABLE demo_deliveries (
  id uuid PRIMARY KEY,
  email_key bytea NOT NULL CHECK (octet_length(email_key) = 32),
  address_key bytea NOT NULL CHECK (octet_length(address_key) = 32),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX demo_deliveries_email ON demo_deliveries (email_key, created_at);
CREATE INDEX demo_deliveries_address ON demo_deliveries (address_key, created_at);
CREATE INDEX demo_deliveries_created ON demo_deliveries (created_at);

-- One demo. The slug's 12 hex characters bind the host, the tenant id and the database, so none of them can name another demo's.
-- `dropped_at` NULL means the database may exist: such a row holds a slot of the pool, whatever its state.
CREATE TABLE demo_sessions (
  id uuid PRIMARY KEY,
  request_id uuid NOT NULL UNIQUE REFERENCES demo_requests(id),
  email_key bytea NOT NULL CHECK (octet_length(email_key) = 32),
  slug text NOT NULL UNIQUE CHECK (slug ~ '^demo-[a-f0-9]{12}$'),
  host text NOT NULL UNIQUE CHECK (host ~ '^demo-[a-f0-9]{12}\.[a-z0-9-]+(\.[a-z0-9-]+)+$' AND split_part(host, '.', 1) = slug),
  tenant_id text NOT NULL GENERATED ALWAYS AS ('demo_' || substr(slug, 6)) STORED,
  database_name text NOT NULL GENERATED ALWAYS AS ('liwan_demo_' || substr(slug, 6)) STORED,
  state text NOT NULL DEFAULT 'provisioning' CHECK (state IN ('provisioning', 'active', 'dropping', 'dropped', 'failed')),
  end_reason text CHECK (end_reason IN ('expired', 'operator', 'drained', 'database_missing', 'clone_failed', 'clone_timeout')),
  registry_published boolean NOT NULL DEFAULT false,
  database_verified_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  applied_expires_at timestamptz,
  extended_count integer NOT NULL DEFAULT 0 CHECK (extended_count >= 0),
  failures integer NOT NULL DEFAULT 0 CHECK (failures >= 0),
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  last_error text CHECK (last_error ~ '^[a-z][a-z0-9_]{2,63}$'),
  ended_at timestamptz,
  dropped_at timestamptz,
  CHECK (expires_at > created_at),
  CHECK ((state IN ('provisioning', 'active')) = (end_reason IS NULL)),
  CHECK ((end_reason IS NULL) = (ended_at IS NULL)),
  CHECK (state <> 'active' OR applied_expires_at IS NOT NULL),
  CHECK (state <> 'provisioning' OR (NOT registry_published AND database_verified_at IS NULL)),
  CHECK (state <> 'dropped' OR dropped_at IS NOT NULL),
  CHECK (dropped_at IS NULL OR (state IN ('dropped', 'failed') AND NOT registry_published))
);
CREATE UNIQUE INDEX demo_sessions_live_email ON demo_sessions (email_key) WHERE state IN ('provisioning', 'active');
CREATE INDEX demo_sessions_open ON demo_sessions (state, next_attempt_at) WHERE dropped_at IS NULL;

-- One entry link. `credentials_box` and `enter_token_box` are AES-256-GCM boxes under a key derived from LIWAN_DEMO_SECRET; they exist only
-- while the link is usable and go in the transaction that redeems, replaces or expires it.
CREATE TABLE demo_handoffs (
  id uuid PRIMARY KEY,
  session_id uuid NOT NULL REFERENCES demo_sessions(id) ON DELETE CASCADE,
  request_id uuid NOT NULL REFERENCES demo_requests(id),
  purpose text NOT NULL CHECK (purpose IN ('initial', 'reenter')),
  state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'sealed', 'ready', 'redeemed', 'expired', 'failed')),
  status_digest bytea NOT NULL CHECK (octet_length(status_digest) = 32),
  status_expires_at timestamptz NOT NULL,
  token_hash bytea UNIQUE CHECK (octet_length(token_hash) = 32),
  credentials_box bytea,
  enter_token_box bytea,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz,
  consumed_at timestamptz,
  CHECK ((state IN ('sealed', 'ready')) = (credentials_box IS NOT NULL)),
  CHECK ((credentials_box IS NULL) = (enter_token_box IS NULL)),
  CHECK (credentials_box IS NULL OR token_hash IS NOT NULL),
  CHECK (state <> 'ready' OR expires_at IS NOT NULL),
  CHECK ((state = 'redeemed') = (consumed_at IS NOT NULL))
);
CREATE UNIQUE INDEX demo_handoffs_initial ON demo_handoffs (session_id) WHERE purpose = 'initial';
CREATE INDEX demo_handoffs_request ON demo_handoffs (request_id);
CREATE INDEX demo_handoffs_open ON demo_handoffs (session_id, created_at) WHERE state IN ('pending', 'sealed', 'ready');

-- The cooldown of an address. At most one is open; a revoked one no longer counts.
CREATE TABLE demo_claims (
  session_id uuid PRIMARY KEY REFERENCES demo_sessions(id) ON DELETE CASCADE,
  email_key bytea NOT NULL CHECK (octet_length(email_key) = 32),
  cooldown_until timestamptz NOT NULL,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX demo_claims_open ON demo_claims (email_key) WHERE revoked_at IS NULL;

-- A quote request made from inside a demo. The text goes once the CRM has it, or with the visitor's fields.
CREATE TABLE demo_quotes (
  id uuid PRIMARY KEY,
  request_id uuid NOT NULL REFERENCES demo_requests(id) ON DELETE CASCADE,
  message text CHECK (length(message) <= 2000),
  created_at timestamptz NOT NULL DEFAULT now(),
  sent_at timestamptz
);
CREATE INDEX demo_quotes_request ON demo_quotes (request_id, created_at);

-- The engine's one row: the revision of the published registry file, and the lease that keeps one effect or publication running at a time,
-- also across a worker that died while its effect was still being stopped.
CREATE TABLE demo_registry_state (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
  lease_holder uuid,
  lease_until timestamptz,
  CHECK ((lease_holder IS NULL) = (lease_until IS NULL))
);
INSERT INTO demo_registry_state DEFAULT VALUES;
