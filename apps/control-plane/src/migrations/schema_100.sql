-- Billing-source adapter (part C2): a second and a third writer of the entitlement seam. `entitlement_state.source` names the one
-- source that feeds a tenant ('billing' today for every tenant, 'billing_source' the Liwan instance, 'manual' the team); the database
-- refuses a release or a status write from any other writer, and a source changes only through the audited switch.
-- Design: src/billing-source/README.md.

-- Three sources feed a tenant; a release may come from any of them (C4 writes 'manual' releases with its own sink).
ALTER TABLE entitlement_releases DROP CONSTRAINT entitlement_releases_source_check;
ALTER TABLE entitlement_releases ADD CONSTRAINT entitlement_releases_source_check CHECK (source IN ('billing','billing_source','manual'));
ALTER TABLE entitlement_state ADD COLUMN source text NOT NULL DEFAULT 'billing' CHECK (source IN ('billing','billing_source','manual'));
-- The switch record: one row per change of source, never updated.
CREATE TABLE entitlement_source_switches (
  id uuid PRIMARY KEY, control_tenant_id uuid NOT NULL REFERENCES tenants(id),
  from_source text NOT NULL CHECK (from_source IN ('billing','billing_source','manual')),
  to_source text NOT NULL CHECK (to_source IN ('billing_source','manual')), CHECK (from_source <> to_source),
  actor text NOT NULL CHECK (length(actor) > 0), reason text NOT NULL CHECK (length(reason) >= 3),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX entitlement_source_switches_tenant ON entitlement_source_switches(control_tenant_id, created_at DESC);
-- A release is inserted or authorized only by the source that feeds its tenant. A tenant without a state row is billing's.
CREATE FUNCTION entitlement_release_source_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE owner text;
BEGIN
  IF TG_OP='UPDATE' AND NOT (NEW.authorized AND NOT OLD.authorized) THEN RETURN NEW; END IF;
  SELECT source INTO owner FROM entitlement_state WHERE control_tenant_id=NEW.control_tenant_id FOR SHARE;
  IF COALESCE(owner,'billing') <> NEW.source THEN RAISE EXCEPTION 'entitlement_source_refused'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER entitlement_release_source_guard BEFORE INSERT OR UPDATE OF authorized ON entitlement_releases
  FOR EACH ROW EXECUTE FUNCTION entitlement_release_source_guard();
-- A status write names its writer in the transaction setting liwan.entitlement_writer (declareWriter in the seam, set_config in
-- billing's trigger). It must be the tenant's source. The source itself changes only under the writer 'switch', never back to billing.
CREATE FUNCTION entitlement_state_writer_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE writer text := current_setting('liwan.entitlement_writer', true);
BEGIN
  IF TG_OP='INSERT' THEN
    IF writer IS DISTINCT FROM NEW.source THEN RAISE EXCEPTION 'entitlement_source_refused'; END IF;
  ELSIF NEW.source <> OLD.source THEN
    IF writer IS DISTINCT FROM 'switch' OR NEW.source='billing' OR OLD.status='ended' THEN RAISE EXCEPTION 'entitlement_source_switch_refused'; END IF;
  ELSIF (NEW.status,NEW.suspension_reason) IS DISTINCT FROM (OLD.status,OLD.suspension_reason) AND writer IS DISTINCT FROM NEW.source THEN
    RAISE EXCEPTION 'entitlement_source_refused';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER a_entitlement_state_writer_guard BEFORE INSERT OR UPDATE ON entitlement_state
  FOR EACH ROW EXECUTE FUNCTION entitlement_state_writer_guard();

-- Billing writers, bodies of schema_098 with the marked lines. With every tenant on 'billing' they behave as before.
-- billing_record_release is unchanged: its insert for a tenant billing does not feed is refused by the release guard.
CREATE OR REPLACE FUNCTION billing_apply_release() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  s subscriptions;
  rel entitlement_releases;
BEGIN
  IF NEW.fulfillment_state<>'applied' OR (TG_OP='UPDATE' AND OLD.fulfillment_state='applied') THEN RETURN NULL; END IF;
  SELECT * INTO s FROM subscriptions WHERE id=NEW.subscription_id;
  IF s.tenant_id IS NULL THEN RETURN NULL; END IF;
  IF NOT EXISTS (SELECT 1 FROM entitlement_releases WHERE id=NEW.id) THEN
    INSERT INTO entitlement_releases(id,control_tenant_id,source,revision_id,entitlement,authorized,created_at)
      SELECT NEW.id, s.tenant_id, 'billing', NEW.target_revision_id,
        jsonb_build_object('modules', r.snapshot#>'{entitlement,modules}', 'features', r.snapshot#>'{entitlement,features}',
          'digest', r.snapshot#>'{entitlement,digest}', 'compiler_version', r.snapshot#>'{entitlement,compiler_version}'),
        billing_release_authorized(NEW), NEW.created_at
      FROM subscription_revisions r WHERE r.id=NEW.target_revision_id
    ON CONFLICT (id) DO NOTHING;
  END IF;
  UPDATE entitlement_releases SET applied_at=now() WHERE id=NEW.id AND applied_at IS NULL RETURNING * INTO rel;
  IF rel.id IS NOT NULL AND rel.revision_id IS NOT DISTINCT FROM s.applied_revision_id THEN
    UPDATE entitlement_state SET applied_release_id=rel.id WHERE control_tenant_id=rel.control_tenant_id
      AND source='billing';
  END IF;
  RETURN NULL;
END $$;
CREATE OR REPLACE FUNCTION billing_follow_applied_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.tenant_id IS NULL THEN RETURN NULL; END IF;
  UPDATE entitlement_state SET applied_release_id=(SELECT rel.id FROM entitlement_releases rel
      WHERE rel.control_tenant_id=NEW.tenant_id AND rel.revision_id=NEW.applied_revision_id AND rel.applied_at IS NOT NULL
      ORDER BY rel.created_at DESC, rel.id DESC LIMIT 1)
    WHERE control_tenant_id=NEW.tenant_id AND source='billing';
  RETURN NULL;
END $$;
CREATE OR REPLACE FUNCTION billing_write_status() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE owner text;
BEGIN
  IF NEW.tenant_id IS NULL THEN RETURN NULL; END IF;
  SELECT source INTO owner FROM entitlement_state WHERE control_tenant_id=NEW.tenant_id;
  IF owner IS NOT NULL AND owner <> 'billing' THEN
    -- Another source feeds the tenant: billing's bookkeeping goes on, a status it newly asks for is refused.
    IF TG_OP='INSERT' OR (billing_tenant_status(NEW),billing_suspension_reason(NEW))
         IS DISTINCT FROM (billing_tenant_status(OLD),billing_suspension_reason(OLD)) THEN
      RAISE EXCEPTION 'entitlement_source_refused';
    END IF;
    RETURN NULL;
  END IF;
  PERFORM set_config('liwan.entitlement_writer','billing',true);
  INSERT INTO entitlement_state(control_tenant_id,status,suspension_reason)
    VALUES (NEW.tenant_id, billing_tenant_status(NEW), billing_suspension_reason(NEW))
  ON CONFLICT (control_tenant_id) DO UPDATE SET status=EXCLUDED.status, suspension_reason=EXCLUDED.suspension_reason
    WHERE entitlement_state.status<>'ended'
      AND (entitlement_state.status, entitlement_state.suspension_reason) IS DISTINCT FROM (EXCLUDED.status, EXCLUDED.suspension_reason);
  RETURN NULL;
END $$;

-- The envelope sequence of every verified event, for the gap alarm (section 9). NULL for an envelope that did not parse.
ALTER TABLE received_events ADD COLUMN sequence bigint CHECK (sequence >= 1);
CREATE INDEX received_events_sequence ON received_events(sequence) WHERE sequence IS NOT NULL;

-- Snapshot store: the latest full snapshot of each Liwan subscription. It holds the portal URL token: never logged.
CREATE TABLE billing_source_subscriptions (
  subscription_id bigint PRIMARY KEY CHECK (subscription_id > 0),
  revision integer NOT NULL CHECK (revision >= 1),
  snapshot jsonb NOT NULL CHECK (jsonb_typeof(snapshot)='object'),
  origin text NOT NULL CHECK (origin IN ('event','pull')),
  stored_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  pull_seen_revision integer CHECK (pull_seen_revision >= 1),  -- the highest revision a reconciliation pull returned for this row: it confirms a restrictive change
  external_ref text GENERATED ALWAYS AS (snapshot->>'external_ref') STORED,
  customer_ref text GENERATED ALWAYS AS (snapshot#>>'{customer,external_ref}') STORED,
  status text GENERATED ALWAYS AS (snapshot->>'status') STORED,
  control_tenant_id uuid UNIQUE REFERENCES tenants(id), bound_at timestamptz,
  hold text CHECK (hold IN ('unbound','other_source','unmapped_code','compile_refused','awaiting_pull','awaiting_status_push',
                            'delivery_in_flight','delivery_failed','tenant_unavailable')),
  held_since timestamptz, evaluated_at timestamptz,
  -- Releases authored in a row for one snapshot revision and mapping (`delivery_attempts_key`, 'revision:fingerprint:digest'), none applied: the retry cap.
  delivery_attempts integer NOT NULL DEFAULT 0 CHECK (delivery_attempts >= 0), delivery_attempts_key text,
  CHECK ((control_tenant_id IS NULL) = (bound_at IS NULL)), CHECK ((hold IS NULL) = (held_since IS NULL))
);
CREATE INDEX billing_source_subscriptions_customer ON billing_source_subscriptions(customer_ref) WHERE customer_ref IS NOT NULL;
CREATE INDEX billing_source_subscriptions_pass ON billing_source_subscriptions(evaluated_at NULLS FIRST) WHERE status <> 'ended' OR hold IS NOT NULL;
-- Activation record. Automatic rows are history; at most one live manual row per subscription.
CREATE TABLE billing_source_activations (
  id uuid PRIMARY KEY,
  subscription_id bigint NOT NULL REFERENCES billing_source_subscriptions(subscription_id),
  kind text NOT NULL CHECK (kind IN ('automatic','manual')),
  actor text NOT NULL CHECK (length(actor) > 0), reason text NOT NULL CHECK (length(reason) >= 3),
  revision integer, valid_until date, created_at timestamptz NOT NULL DEFAULT now(),
  ended_at timestamptz, end_cause text CHECK (end_cause IN ('superseded','revoked','lapsed')), ended_by text,
  CHECK ((kind='automatic') = (revision IS NOT NULL)), CHECK ((kind='manual') = (valid_until IS NOT NULL)),
  CHECK ((ended_at IS NULL) = (end_cause IS NULL))
);
CREATE UNIQUE INDEX billing_source_activations_live ON billing_source_activations(subscription_id) WHERE kind='manual' AND ended_at IS NULL;
-- Write-back outbox, coalesced: one row per subscription and kind, the newest body wins.
CREATE TABLE billing_source_writebacks (
  subscription_id bigint NOT NULL REFERENCES billing_source_subscriptions(subscription_id),
  kind text NOT NULL CHECK (kind IN ('delivery','usage')),
  body jsonb NOT NULL,                             -- the request body without reported_at
  reported_at timestamptz NOT NULL,                -- database clock; set when the body changes or is re-stamped
  acknowledged_at timestamptz,                     -- the reported_at the instance last applied
  attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0), next_attempt_at timestamptz NOT NULL DEFAULT now(),
  last_error text CHECK (last_error ~ '^[a-z0-9_]{1,40}$'),
  PRIMARY KEY (subscription_id, kind)
);
CREATE INDEX billing_source_writebacks_due ON billing_source_writebacks(next_attempt_at) WHERE acknowledged_at IS DISTINCT FROM reported_at;
-- Pull cursor and success watermark.
CREATE TABLE billing_source_pull_state (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  cursor_updated_at text,                          -- verbatim updated_at of the last row of the last successful pass
  last_success_started_at timestamptz,             -- database clock at the start of the last successful pass: the watermark
  last_success_at timestamptz, last_attempt_at timestamptz,
  consecutive_failures integer NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
  last_error text CHECK (last_error ~ '^[a-z0-9_]{1,40}$')
);
INSERT INTO billing_source_pull_state DEFAULT VALUES;
-- Pack-credit ledger: one row per paid invoice line that is a pack or whose code is not mapped yet.
CREATE TABLE billing_source_pack_credits (
  invoice_id bigint NOT NULL CHECK (invoice_id > 0),
  line_no integer NOT NULL CHECK (line_no >= 0),   -- position in the event's `lines`
  customer_ref text, product_code text NOT NULL, quantity numeric NOT NULL CHECK (quantity > 0),
  state text NOT NULL CHECK (state IN ('unmapped','held','credited','refused')),
  cause text CHECK (cause IN ('customer_unknown','customer_ambiguous','other_source','customer_missing','over_cap','quantity_invalid')),
  kind text CHECK (kind IN ('ai','storage')),
  amount bigint CHECK (amount > 0),                -- AI cost units or storage MB, fixed when credited
  control_tenant_id uuid REFERENCES tenants(id),
  created_at timestamptz NOT NULL DEFAULT now(), credited_at timestamptz,
  PRIMARY KEY (invoice_id, line_no),
  CHECK ((state='credited') = (credited_at IS NOT NULL)), CHECK ((state IN ('held','refused')) = (cause IS NOT NULL)),
  CHECK (state<>'credited' OR (kind IS NOT NULL AND amount IS NOT NULL AND control_tenant_id IS NOT NULL))
);
CREATE INDEX billing_source_pack_credits_tenant ON billing_source_pack_credits(control_tenant_id, kind) WHERE state='credited';
CREATE INDEX billing_source_pack_credits_open ON billing_source_pack_credits(customer_ref) WHERE state IN ('unmapped','held','refused');
-- The report: one open row per fact the team must see. The unmapped-codes report is kind 'unmapped_code'.
CREATE TABLE billing_source_issues (
  id uuid PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('unmapped_code','subscription_held','pull_failing','pull_item_invalid','writeback_failing',
    'credit_held','credit_refused','revision_conflict','revision_regressed','ended_reopen_refused','activation_lapsed',
    'delivery_failed','coverage_unknown','event_gap')),
  subject text NOT NULL,                           -- 'code:APP-X', 'subscription:41', 'invoice:7781:1', 'pull', 'sequence:206-208'
  detail jsonb NOT NULL DEFAULT '{}',              -- codes, counts, error class; never a key, a token, a URL or a body
  opened_at timestamptz NOT NULL DEFAULT now(), resolved_at timestamptz
);
CREATE UNIQUE INDEX billing_source_issues_open ON billing_source_issues(kind, subject) WHERE resolved_at IS NULL;
