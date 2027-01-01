# Billing-source adapter (part C2)

Status: design, 2026-12-22, revised after an independent review; implemented on branch `cp-billing-source` and inert while `config.billingSource` is unset.
Plan: `docs/superpowers/plans/2026-12-21-liwan-runs-on-itself.md` (row C2).
Contract: `docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md` (sections 4, 6, 7, 10, 17).
This folder is the second writer of the entitlement seam (`src/entitlements/**`). The first writer is today's billing
engine (`commercial/billing-release-sink.ts`, `billing-deletion-holds.ts`, the `billing_*` triggers of `schema_098.sql`).
A third writer, `manual`, is built by part C4 on the seam this part defines (section 15).

## CONTRADICTIONS

The plan row says C2 owns `src/billing-source/**`, `src/config.ts` keys and one migration. The code needs more.

1. The delivery worker is not source-neutral. `shared/commercial-recovery.ts:12` marks `failed` every queued
   reconfigure job whose target is not a revision of the tenant's billing `subscriptions` row, so it kills this writer's
   jobs for a handed-over tenant. `shared/subscription-reconfigure.ts` read `subscriptions.applied_revision_id` to
   decide that an AI push is superseded, so a credited AI pack never reached such a tenant. Both are edited here; the AI
   push now finds the customer through `customers.tenant_id` (section 9).
2. Nothing retries a failed delivery of a new source: a failure leaves the job in `needs_intervention`
   (`subscription-reconfigure.ts:155-170`), which blocks the tenant (`job-dispatcher.ts:31-35`); billing retries
   through its own orders (`paid-fulfillment-recovery.ts`), and a `reconfigure` job cannot be abandoned
   (`job-abandon.ts:19-21`). This source brings its own retry schedule (section 6).
3. Resolved by C6 (section 16). Provisioning authority was billing-only; a subscription bound to its tenant is now a second
   ground for it (`shared/commercial-enrollment-authority.ts`). While founding is off, and for a `by_hand` row, the team still
   creates the workspace as in M3 and hands it over (`handOver`).
4. Resolved by the restore seam reconciliation. Every commercial restore reads the current source and its applied
   entitlement release. Pending or canceled releases may advance the global coverage fence but cannot replace the
   applied release's lifecycle policy. Matching readback and locked publication fences are required before reopening;
   another source's release, missing authority and mismatched lifecycle remain isolated.
5. Resolved. A lost `finance.invoice.paid` is repaired by the paid-invoices pull (contract section 17): the second feed of
   section 8, which credits what the event missed. It cannot repair an invoice announced before the Finance release that
   stores announcements; Liwan's manual redeliver (30 days) still can.
6. `events/catalogue.ts` uses strict objects: a key Liwan adds to the snapshot makes every event `rejected`
   (`invalid_data`, answered 2xx, never retried) and every pulled item unparsable. The pull then records no success, so
   nothing restrictive applies (section 8). For the coordinator: a new snapshot key needs this schema changed first.
   `lines[].options` was added that way. Liwan sends it only on a line with a choice of modules, and from then on always. It
   must raise a subscription's `revision` when it first sends the key: at an unchanged revision it is a second body (`revision_conflict`). A bound row keeps the
   stored snapshot, which grants the application whole; an unbound row takes the pulled body (section 16).
   The same holds after Liwan is rolled back and forward again: each subscription
   edited in between needs another `revision` bump, because the key that returns at an unchanged revision is a
   `revision_conflict` and the `module_choice_withdrawn` hold stays. The catalog that declares the modules (`parent`) must be
   published before any `options` are sent, not only `[]`: against one without `parent` keys an application has no modules,
   so `['fieldwork.maps']` too is accepted as a base boolean and the whole application is granted. The release order guarantees it:
   `catalog-sync` publishes the catalog before `control-api` starts (`deploy/release/README.md`, steps 7 and 8). A catalog
   that turns a base feature into a module closes it for every subscription whose `options` for that application do not
   list it. So releasing one is safe only when they already list the key: Liwan lists it first, with a revision
   bump, then the release is created. `assertReleaseCompatible` (`publication-gate.ts`) enforces it inside `createRelease`, the
   one place that writes the release tenants are compiled against, so `catalog-sync` and `POST /v1/commercial/catalog/releases`
   both pass through it. It compares the new release with the newest one and refuses with 422 `module_declaration_blocked`,
   naming the application, the module and how many subscriptions lack it. A subscription blocks when it has not ended, its
   lines of the application carry `options`, and the union of those options leaves the key out; an application none of whose
   lines carries `options` is granted whole and never blocks. A line whose code the mapping does not name is not judged; with
   no mapping at all, stored options make the release answer 409 `billing_source_mapping_missing` (`catalog-sync` prints a
   message that names `LIWAN_BILLING_SOURCE_MAPPING`). The version of a refused `catalog-sync` stays published without a
   release, so nothing is compiled from it, and a rerun tries the release again. A boolean key that leaves an application (deleted,
   moved to another application, or gone with the whole application) is the second rule of the same function: 409
   `catalog_feature_removed` with the number of subscriptions that have not ended and have a mapped line of that application,
   with or without `options`; the message names each application and key. The base application (`core`, not selectable) is
   included for every subscription whatever its lines, so a boolean removed from it is refused while any subscription has not
   ended, with or without a mapping. With no mapping, any other removed boolean answers `billing_source_mapping_missing` while such a
   row is stored. A limit key that leaves an application (deleted, renamed, moved to another application or turned into a
   boolean) is the third rule: 409 `catalog_limit_removed`, the code of the commercial path, with the number of subscriptions that
   have not ended and have a mapped line of that application whose `limits` name the key; without the refusal each of them would
   be held `compile_refused`. A line that does not set the key blocks nothing. With no mapping a removed limit answers
   `billing_source_mapping_missing` only while a subscription that has not ended has a line whose `limits` name the key. The rules are evaluated in
   the order removed boolean, removed limit, new module, and the first that applies wins. Applications are matched by id, so
   renaming an application and removing one of its features belong in separate releases.
   `lines[].limits` was added the same way: this schema first, then the sender. Liwan sends it only on a line that overrides a
   limit and raises the `revision` when it first sends the key, as on every later change of the map: at an unchanged revision it
   is a `revision_conflict`. Absent and `{}` both mean that the line overrides nothing. A key is a dotted feature key of at most 64
   characters, and a line carries at most 50. This schema must be served on the control plane's host before a Liwan that
   can send the key is. One release may carry both only while the Liwan instance shares that host, where `control-api` starts
   before tenants open (`deploy/release/README.md`, step 8). A separate Liwan host takes every release first, so there the release
   with this schema must be served on the control host before a release with the sender reaches the Liwan host. The platform
   read is strict in the same way (`limits` is required on each application of `module_catalog`): while the web of the Liwan host and
   the control plane run versions on either side of that key, the vendor's modules card is unavailable.
7. `entitlements/lifecycle.ts:7,20` says C2 adds a read-only "ended" reason in Odoo; the plan gives C2 no Odoo file.
   Resolution: an end is written in two steps (read-only `suspended/non_payment` confirmed by Odoo, then `ended`).
8. The keep-or-delete table deletes `commercial/catalog-releases.ts`, but the compiler needs a `CatalogRelease`: D4
   keeps `latestPublishedRelease` and `catalog_releases`. It also tells C2 to move `aiBillingSettings` to operator
   config, which would change today's billing while the keys are unset: C2 only adds its ledger to `grantedUnits`.
9. The seam's `ended` is terminal per tenant, so a returning customer's new subscription cannot reopen the old
   workspace (A8). The seam has no `covered_until` column; this writer keeps it in its snapshot store (A1).

## 1. Model

- One row per Liwan subscription (`billing_source_subscriptions`, key `snapshot.id`) holds the latest full snapshot and
  its `revision`. A higher revision replaces it; an older or equal one changes nothing,
  except that a pulled body at an equal revision replaces that of an unbound row (section 16).
- One function, `evaluateSubscription`, turns the stored snapshot into seam writes. Events, the pull, a pack credit, a
  handover, a manual activation and the periodic pass all end in that call; a second run changes nothing.
- Permissive changes (activate, extend, add) apply at once. Restrictive changes (suspend, end) wait for a
  reconciliation pull pass that started after the snapshot was stored and completed (the gate, section 5).
- A tenant is fed by one source, `entitlement_state.source`: `billing`, `billing_source` or `manual`. The database
  refuses a release or a status write from a writer that does not own the tenant. A source changes only through
  `switchSource`, which records actor and reason.
- Everything here skips a tenant whose source is not `billing_source`: `evaluateSubscription` stops at step 2, the
  write-back sender, the usage report, the delivery recovery and the pack ledger select only such tenants. The pull
  still stores snapshots for them, so a later handover needs no new event.

## 2. Module layout

| File | Responsibility (one owner each) |
| --- | --- |
| `mapping.ts` | zod schema of the operator mapping file, `loadMapping`, `mapLines`, `optionsByApp` (the union of an application's options, for the compiler and the gate), `packOf` |
| `snapshot-store.ts` | `applySnapshot`: lock the row, compare revisions, store, call `evaluateSubscription` |
| `lifecycle.ts` | pure: `wantedLifecycle`, `restrictiveConfirmed` (the gate) |
| `release-compiler.ts` | `compileRelease`: mapped lines and credits into `compileEntitlements` of `@liwan/commercial-contracts/server` |
| `publication-gate.ts` | `assertReleaseCompatible`: refuses a release that takes a boolean away from an application a stored subscription has a line of or from the base application, takes away a limit a stored line sets, or turns a base boolean into a module the stored options do not list (contradiction 6); `blockedRemovals`, `blockedLimits` and `blockedModules`, the three pure rules |
| `releases.ts` | `authorRelease` (revoke unapplied, insert, queue the delivery), `closeRefusedJobs`, `standingDelivery`, `lastDeliveryError` |
| `evaluate.ts` | `evaluateSubscription`: the ordered steps of section 6; writes `hold`, opens and resolves issues |
| `handlers.ts` | the four `EventHandler`s, `billingSourceHandlers(context)` |
| `activation.ts` | `activateManually`, `revokeActivation`, the automatic activation record |
| `issues.ts` | `openIssue`, `resolveIssue`, `pruneIssues` on `billing_source_issues` |
| `client.ts` | the only reader of the integration key: `pullPage`, `pullPaidInvoices`, `putDelivery`, `putUsage`, `getLogo`; fixed error classes |
| `pull.ts` | `runFeedPass`, the pass both feeds share: lock, paging, cursor, failure count, item isolation; the subscriptions feed (`runPullPass`) and its watermark, `lastPullSuccessStartedAt` |
| `paid-invoices.ts` | `applyPaidInvoice`, the one way a paid invoice is applied (event and pull): cutoff, invoice lock, comparison with the ledger; `applyPaidInvoiceEvent`, the event's own retry of refused credits; the invoices feed (`runInvoicesPullPass`) |
| `writeback.ts` | `reportDelivery`, `reportUsage` (coalescing upserts), `sendDueWritebacks` |
| `usage-report.ts` | the usage lines of one tenant from `usage_snapshots` and the mapping |
| `event-gaps.ts` | `findEventGaps`: persistent gaps in `received_events.sequence` |
| `runner.ts` | `createBillingSourceRunner`: background single-flight jobs for the shared worker |
| `credits.ts` | pack ledger: `recordPaidInvoice` (called by `applyPaidInvoice` only), `resolveHeldCredits`, `storageCreditMb`, `packCreditTotal` |
| `release-sink.ts` | `billingSourceReleaseSink` (`ReleaseSink` for source `billing_source`) |
| `delivery-recovery.ts` | `recoverDeliveries`: the retry schedule of this source's failed delivery jobs; `closeForFreshRelease` |
| `delivery-settlement.ts` | `lockStoppedDelivery`, `settlementOf`, `settleDelivery`: an operator's settlement of a stopped delivery by what the tenant runs; the request and its outcome belong to `shared/job-recovery.ts` |
| `handover.ts` | `handOver` (to `billing_source`), `bindSubscription` (also for `founding.ts`); `parkBillingSubscription` and the settled check live in `commercial/billing-handover.ts` |
| `founding.ts` | `runFoundingPass`: fetch the logo, reserve one workspace in one transaction, publish and queue every reservation (section 16) |
| `founding-state.ts` | what the database says about founding: the switch, `decideFounding` (the held codes), `foundingUnderWay`, `foundingDrift`; `eraseSnapshot` and its mask |
| `founding-profile.ts` | pure: `foundingInput`, a snapshot into the onboarding request and the founding payload |
| `founding-logo.ts` | `fetchFoundingLogo`: one attempt, by type and first bytes |

## 3. Migrations (schema_100; schema_105 for the second feed; schema_108 for founding)

`schema_100.sql`, with the pull state and the issue kinds as `schema_105.sql` leaves them:

```sql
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
      AND source='billing';                                                                   -- added
  END IF;
  RETURN NULL;
END $$;
CREATE OR REPLACE FUNCTION billing_follow_applied_revision() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.tenant_id IS NULL THEN RETURN NULL; END IF;
  UPDATE entitlement_state SET applied_release_id=(SELECT rel.id FROM entitlement_releases rel
      WHERE rel.control_tenant_id=NEW.tenant_id AND rel.revision_id=NEW.applied_revision_id AND rel.applied_at IS NOT NULL
      ORDER BY rel.created_at DESC, rel.id DESC LIMIT 1)
    WHERE control_tenant_id=NEW.tenant_id AND source='billing';                               -- added: AND source='billing'
  RETURN NULL;
END $$;
CREATE OR REPLACE FUNCTION billing_write_status() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE owner text;                                                                           -- added, with the block below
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
  PERFORM set_config('liwan.entitlement_writer','billing',true);                              -- added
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
-- Pull cursor and success watermark, one row per feed.
CREATE TABLE billing_source_pull_state (
  feed text PRIMARY KEY CHECK (feed IN ('subscriptions','invoices')),
  cursor_at text,                                  -- verbatim updated_at (subscriptions) or announced_at (invoices) of the last row of the last successful pass
  last_success_started_at timestamptz,             -- database clock at the start of the last successful pass: the watermark
  last_success_at timestamptz, last_attempt_at timestamptz,
  consecutive_failures integer NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
  last_error text CHECK (last_error ~ '^[a-z0-9_]{1,40}$')
);
INSERT INTO billing_source_pull_state(feed) VALUES ('subscriptions'),('invoices');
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
    'delivery_failed','coverage_unknown','event_gap','invoice_conflict')),
  subject text NOT NULL,                           -- 'code:APP-X', 'subscription:41', 'invoice:7781', 'invoice:7781:1', 'pull', 'pull:invoices', 'sequence:206-208'
  detail jsonb NOT NULL DEFAULT '{}',              -- codes, counts, error class; never a key, a token, a URL or a body
  opened_at timestamptz NOT NULL DEFAULT now(), resolved_at timestamptz
);
CREATE UNIQUE INDEX billing_source_issues_open ON billing_source_issues(kind, subject) WHERE resolved_at IS NULL;
```

`schema_105.sql` keeps the row of the former single feed as `subscriptions` and seeds the row of `invoices`.
`schema_108.sql` adds `founding_mode` and `erased_at` to `billing_source_subscriptions`, the three holds and four issue kinds of
section 16, the frozen payload on `shared_onboardings` and `control_plane_state.founding_enabled_since`.
Runtime grants come from the default privileges of `schema_087`. No backfill: every existing tenant stays `billing`.
The writer setting is a guard against a writer's mistake, not a security boundary: every writer is control-plane code.
Tests that insert `entitlement_state` rows by hand declare a writer first.

## 4. Mapping rules

Operator file (`LIWAN_BILLING_SOURCE_MAPPING`), strict zod, validated at start:

```json
{ "version": 1,
  "base": { "users": 3, "storage_mb": 10240, "extra_branches": 0 },
  "platform_limits": { "<every non-derived platform limit key of the catalog>": null },
  "products": {
    "APP-CRM": { "kind": "app", "app": "crm" },          "SETUP-FEE": { "kind": "ignored" },
    "USERS-EXTRA": { "kind": "users", "per_unit": 1 },   "BRANCH-EXTRA": { "kind": "branches", "per_unit": 1 },
    "STORAGE-10GB": { "kind": "storage", "mb_per_unit": 10240 },
    "AI-CREDIT-100": { "kind": "ai_pack", "units_per_unit": 100000 },
    "STORAGE-PACK-10GB": { "kind": "storage_pack", "mb_per_unit": 10240 } } }
```

- Identity. The link key is the Liwan subscription id (`snapshot.id`, the contract's business key). `external_ref` and
  `customer.external_ref` are stored beside it: operators name a subscription by `external_ref` at handover, and
  `finance.invoice.paid` (which carries only `customer_external_ref`) finds its tenant through `customer_ref`.
- Lines to entitlement. Every line of the snapshot counts. `app` grants the application (its quantity is not read).
  `users`, `storage`, `branches` add `quantity * per_unit` to the base. Then `compileEntitlements({ release: latest
  published, apps, quantities: { users, storage_mb: base + lines + credited storage packs, extra_branches }, limits:
  platform_limits + the limits of the lines })`; the seam entitlement is `{ modules, features, digest, compiler_version }` of the result. The
  compiler is not copied.
- Modules of an application. `lines[].options` is an optional array of feature keys: the full choice of modules for the
  line's application. A module is a boolean of the catalog release that names a `parent`.
  - Key absent: no choice was ever made, and the application is granted whole, every selectable boolean, those a later
    catalog adds included.
  - Once a line carries the key it always carries it. Liwan refuses to clear a choice, and the guard here (`assertChoiceKept`)
    is the receiver's side of that rule. While the applied release of this source names a module of the application closed, a line without
    the key never opens it: `module_choice_withdrawn`, with the `app` and one such `feature`. The applied release stays, a
    status change in the same revision still applies, and a revision that carries `options` clears the hold. While the hold
    is open no new release is authored for the subscription, so its other changes, such as added users or a paid storage
    pack, wait until it clears. A line that is gone closes the application with no hold. A choice of every module closes
    none, so it is no different from the whole application. The guard reads the applied release and not a record of the
    choice, which leaves four residuals:
    - Compiles whole: a choice that was never delivered.
    - Compiles whole: an application whose line was removed, that release applied, and the line then added again without
      the key. This also happens when the removal is still queued as the line comes back: that revision is held, but the
      queued release stays authorized, and once it is applied the next evaluation authors the application whole.
    - Compiles whole: a delivered choice, then a manual grant that is applied, then the tenant handed back while the stored
      snapshot has no key. The applied release is the manual writer's, so the guard ignores it.
    - Held without a choice: a later catalog moves a key of an application the customer did not buy under one they own
      whole, so the applied release shows the parent open and the key closed. Nothing opens or closes; a revision that
      carries `options` clears it.
  - Key present: the root and the other booleans that are not modules are granted as before, listed or not (naming one has
    no effect and leaves the digest as it was), exactly the listed modules are granted, and every other module of the
    application is an explicit `false` in the release. `[]` is the base alone.
  - Two lines of one application grant the union of their options. When only some of them carry the key the choice is
    refused: the whole application and a part of it cannot both be what was sold.
  - Nothing is completed or dropped. A choice that cannot be granted as made is a refusal of section 6 step 5, with the
    code and the `app`, `feature` and `needs` it is about in the issue: `module_unknown` (not a key of the release),
    `module_of_other_app`, `feature_not_module` (a limit of the application), `module_parent_missing`,
    `module_requirement_missing`, `module_choice_without_app` (non-empty options on a line that buys no
    application), `module_choice_mixed`, `module_choice_withdrawn`.
  - The step that completes a release at sending (`entitlements/required-features.ts`) opens only keys the release does
    not name. A later catalog that makes a granted module require a closed one fails the delivery with `features_invalid`.
- Limits of an application. `lines[].limits` is an optional map of limit key to whole number for the line's application
  (`lineLimits`). A listed limit is delivered as that number, and `0` allows none. A limit no line lists keeps the catalog
  value, so an absent key and `{}` are the same.
  - Clearing is allowed, unlike `options`: a revision without the key, or without one of its limits, puts the catalog value
    back. No hold guards it.
  - Nothing is repaired or dropped. An override that cannot be applied is a refusal of section 6 step 5, with the code and the
    `app` and `feature` it is about in the issue: `limit_without_app` (a line that buys no application; `feature` alone),
    `limit_derived` (users, storage, extra branches and the AI balance and allowances, which are never set as limits),
    `limit_of_other_app` (the platform's own limits included), `limit_unknown` (not a limit of the release) and
    `limit_conflict` (two lines of one application with different numbers; the same number twice is accepted).
- A pack code on a subscription line grants nothing and counts as unmapped there.
- An unmapped code is never dropped and never granted. On a subscription: the entitlement of that snapshot is not
  authored (the tenant keeps what it runs), `hold='unmapped_code'`, issue `unmapped_code` with subject `code:<code>`.
  Lifecycle changes of the same snapshot still apply. On an invoice: a ledger row in state `unmapped` (section 9).
  `ignored` is how the operator says a code grants nothing.
- `covered_until`, `founding_ends_on`, `renewal_date` and a line's `free_until` are stored and reported. No date acts
  by itself: a line grants while it is in the snapshot, and the source drops or changes it in a new revision (the
  fixture `subscription.ended.json` still carries a lapsed `free_until` at revision 9).

## 5. Lifecycle

`wantedLifecycle(snapshot, liveManualActivation)`: `ended` when `status='ended'`; `active` when status is `founding`
or `active`, or `suspended` with a live manual activation; otherwise `suspended`.

| Wanted | Seam write (`writeSourceStatus`, source `billing_source`) | When |
| --- | --- | --- |
| `active` | `status='active'`, reason cleared; never lifts a `vendor` suspension | at once; records an automatic activation when it was not active |
| `suspended` | `status='suspended'`, `suspension_reason='non_payment'` | when the gate holds; until then `hold='awaiting_pull'` |
| `ended` | step 1 `suspended/non_payment`, `hold='awaiting_status_push'`; step 2, once Odoo confirmed it (`status_pushed`, `suspension_reason_pushed`), `status='ended'`, `ended_at=now()`, reason cleared | when the gate holds; a `vendor` lockout goes to `ended` directly |

- The hold keeps an ending subscription in the periodic pass (its index covers `hold IS NOT NULL`), so step 2 runs
  without a new event.
- `ended` is terminal and one-way (database guard of `schema_098`). A later snapshot of that subscription with another
  status is refused: `EventRejected('subscription_ended')` from an event, issue `ended_reopen_refused` from the pull. On an unbound row the pull wins: nothing has ended here, and the
  event that said so may have been forged (section 16).
- The gate, `restrictiveConfirmed(row)`: `row.pull_seen_revision >= row.revision`. A restrictive change (suspend, end) is
  confirmed per row, only by a pull that returned that subscription at the stored revision or a later one (the pull sets
  `pull_seen_revision` when it stores the row, or when it sees the stored revision again). A pass that did not return the
  row, such as an empty pass, confirms nothing, so the global watermark no longer gates a suspension. A `covered_until` in
  the future adds no wait to an early suspension or end. The manual-activation lapse also needs the watermark: a pass
  that started after the end of `valid_until` and after the snapshot was stored.
- Activation. Automatic: the source says `founding` or `active` (a paid invoice reaches us as that snapshot). Manual:
  `activateManually(pool, { subscriptionId, actor, reason, validUntil })` overrides a `suspended` status until
  `validUntil`, a later `founding`/`active` snapshot (`superseded`) or `revokeActivation`; it never overrides `ended`.
  Both kinds are rows of `billing_source_activations`. There is no manual-only mode.
- Releases are authored only while the seam status is `active`. Leaving it revokes the unapplied release,
  unless its job may have reached the tenant (section 6, step 6).
- A suspension can wait for a running delivery. That job is no longer withdrawn, and the status is not pushed to Odoo while
  a reconfigure job of the tenant runs (`sharedRuntimeBusy`): until it ends, at most the 30 minutes of the effect's timer
  (`shared/odoo-adapter.ts`), the workspace keeps its access. The seam status itself changes at once.
- Once the seam status is `ended`, `recoverDeliveries` closes every open delivery job of the workspace (section 6).

## 6. Releases, the sink, retries and the flow back

`evaluateSubscription(client, subscriptionId, ctx)`, each step a small function:

1. Locks, in the order of section 7: the subscription row `FOR UPDATE`; when bound, the tenant's unapplied release
   rows `FOR UPDATE`, then its `entitlement_state` row `FOR UPDATE`.
   Unbound: `hold='unbound'`, write-back `pending` with reason `awaiting_workspace`, stop; a row that may be founded takes a
   hold of section 16 instead.
2. `state.source <> 'billing_source'`: `hold='other_source'`, stop. No seam write and no write-back. A founded workspace that
   is not active yet stops here too (section 16).
3. The lifecycle step of section 5. Not `active` afterwards: `retireUnapplied`, stop.
4. `mapLines`: an unmapped code stops here (section 4).
5. `compileRelease`: a `CommercialError` (unknown app, dependency, users cap, missing platform limit, a refused
   choice of modules or limit) sets `hold='compile_refused'` with its code in the issue, stop.
6. Decide the delivery from the compiled digest:
   - it is the digest of the tenant's applied release (of this source): `retireUnapplied` revokes any unapplied release and
     fails its queued jobs; clear the hold, stop. A release whose job may have reached the tenant (it runs, it stopped in
     `needs_intervention`, or it is queued again after an attempt that may have written) is not revoked: hold and issue as in
     step 7, stop. What the subscription says now is delivered by the evaluation after that job landed or
     `recoverDeliveries` closed it. A job that may have written and fails its three retries does neither: the hold stays until the operator settles it;
   - an authorized unapplied release has it and its job is `queued` or `running`: `hold='delivery_in_flight'`, stop;
     its job is in `needs_intervention`: `hold='delivery_failed'`, stop (`recoverDeliveries` owns it);
   - anything else needs a fresh revision: a first release, a changed digest, a revoked release, or a job that ended
     `failed`. The same release is never queued twice, because `enqueueReconfigureJob` answers a dead job as a replay
     of its business key (`shared/job-store.ts:73-79`).
7. `closeRefusedJobs(tenant)`. A non-AI reconfigure job of the tenant that may have reached it (as in step 6): hold
   `delivery_failed` with issue `delivery_failed` when it stopped, `delivery_in_flight` otherwise, stop. The tenant accepts
   a job only from the revision it runs (`subscription_effect.py` refuses `stale_target`), so one release is in flight at a
   time. When the fresh revision repeats the digest of the newest unapplied release (a retry, not a change) it waits 5, 15,
   then 60 minutes after that release's `created_at`, by the count of unapplied releases since the last applied one; from the fourth on, hourly with issue `delivery_failed`.
   The issue's detail carries the error code of the tenant's last stopped or failed delivery (`lastDeliveryError`). The platform read
   gives the team's customer card the code it can settle itself, `downgrade_below_usage`, as `hold.refusal`.
   Only an evaluation closes issue `delivery_failed` of a workspace that goes on, and never while a job stands that may have
   reached the tenant (`standingDelivery`), such as one that stopped after its release was recorded as applied: when the
   tenant runs what the subscription says, before the change after a delivery that landed, and when the workspace is
   suspended. It also closes once the workspace has ended, its deletion is past the point of no return or another source
   feeds it.
8. `authorRelease`: `revokeUnapplied` (`authorized=false`), fail their `queued` jobs, `insertRelease` with a fresh `id`
   and a fresh `revision_id` (the job key is tenant plus target revision, and A to B to A must deliver three times),
   `bumpCoverageRevision`, `enqueueReleaseDelivery` with `previous_revision_id` = the seam's applied revision, the live
   AI keys (`deliveredEntitlement`), `trial_ends_at: null`, `commercial_valid_until: null` and
   `accept_application_excess: true`: an application's limit below its use is applied, and the tenant refuses only new
   additions. Users, storage and branches are still refused (`downgrade_below_usage`). The repair of a restored workspace of
   this source carries it too (`shared/subscription-reconcile.ts`); billing's and the team's deliveries never do.

`billingSourceReleaseSink`:

| Call | Behaviour |
| --- | --- |
| `lock` | `SELECT 1 FROM billing_source_subscriptions WHERE control_tenant_id=$1 FOR SHARE`: the source's row before the seam's rows |
| `verifyTarget` | ordinary delivery targets the newest authorized release; an isolated restore targets the exact applied release, checked by `assertReleaseAuthority`, even when another release is pending. A tenant without this source's bound subscription is refused with `order_not_released` |
| `applied` | own transaction: the subscription row `FOR UPDATE` first, then `markApplied` (release, state), then `reportDelivery('delivered', workspaceUrl = https://<binding host>)`, clear the hold when the release was authored for the stored revision (`delivery_attempts_key`), and ask for the next evaluation (`evaluated_at=NULL`). After a change the hold stays until that evaluation. Issue `delivery_failed` is left to it too, because the job can still stop before it is `verified` |
| `started`, `failed`, `retryQueued`, `retryAbandoned` | nothing to record: the job row and its journal are the record, and `recoverDeliveries` reads them (the engine calls the two retry hooks for `trial-end` jobs only) |
| `verifyPredecessors` | not implemented: this source issues none |
| `requeueUnstarted` | as billing's, joined on authorized unapplied `entitlement_releases` of this source |

Retries, `recoverDeliveries(pool, now)`, run by the runner on each tick. It takes jobs in `needs_intervention` whose
release is of this source (`FOR UPDATE SKIP LOCKED`, the job row only), applied or not: the engine can stop after the sink
recorded the release and before the job is `verified`, and the same operation then replays its receipt. The job of a revoked release
that may have written cannot run again: it is reported at once, as after the third retry.

- The workspace has ended: close the job as `failed`, whatever its journal says, also when it is queued, was reported or its
  release is applied. The engine refuses it (`tenant_ended`), and an open job defers the deletion (`no_shared_job`).
  Its `delivery_failed` issue is resolved, as it is by the evaluation that ends the workspace.
- `may_have_written` is true once the tenant was allowed to change anything (the first permit of the effect), whatever stopped
  the run after it, an authority refusal included, and it stays true for the attempts that follow. An attempt that was
  interrupted after it started counts as one that may have written.
- The job refused before any write (`journal.may_have_written=false` and `error_code` in `PRE_WRITE_REFUSALS`), or refused
  with `downgrade_below_usage` whatever an earlier attempt wrote (the effect raises it only after it observed the revision
  before, so the target is not applied; `stale_target` proves no such thing) and at once, also after it was reported: close it as `failed`. It no longer
  blocks the tenant and step 6 authors a fresh revision under the backoff of step 7.
- Otherwise the same job is queued again (same `operation_id`: the tenant effect observes first and returns the
  existing receipt). The schedule uses `shared_jobs.recovery_attempts` and `recovery_at` (`schema_044`), as
  `commercial-recovery.ts` does for `trial-end` jobs: 5, 15, 60 minutes.
- The cap: after `MAX_DELIVERY_ATTEMPTS` (5) releases authored in a row for the same snapshot revision, mapping
  fingerprint and compiled release digest (`delivery_attempts`, `delivery_attempts_key` = `revision:fingerprint:digest`), none
  applied, step 6 authors no more: `hold='delivery_failed'` and issue `delivery_failed` stay until the revision, the mapping or
  the compiled entitlement changes (a catalog release, a credited storage pack), which restarts the count (as does an applied
  release). The cap is never permanent: once the newest release of this source is `CAPPED_RETRY_INTERVAL_MS` (24 hours) old,
  one more is authored, and the next waits another 24 hours (no column: the age of the newest release is the clock).
- After the third retry the job stays in `needs_intervention` until the operator settles it (below; it may have written, so the
  tenant's revision is unknown): issue `delivery_failed` with the sanitized code. Only then, and only when the tenant has no
  applied release at all (`entitlement_state.applied_release_id IS NULL`), `reportDelivery('failed')` (A5).

Settlement, `settleDelivery` (`operation-retry`, or the recovery request of either API; the operator's steps are in
[OPERATIONS.md](../../../../deploy/control-plane/OPERATIONS.md#settle-a-stopped-delivery)). It decides an ordinary delivery of this source that
stands in `needs_intervention`, whether its release is authorized or revoked. The shared worker reads the tenant (`observeSubscription`,
which grants no permit, so nothing can be written) and what it runs decides:

| Release | The tenant runs | Outcome |
| --- | --- | --- |
| unapplied or applied | the whole target | `verified`: `recordApplied`, and the job is `verified` with a receipt of the observation. A revoked release is recorded, never authorized again |
| unapplied | the revision before (none, before the first delivery) | `not_applied`: `closeForFreshRelease`. The operation is closed; whatever the subscription still needs is delivered next, under the waits and the cap above |
| any | anything else | `still_needs_intervention`: nothing changes |

- The whole target is what the effect's own `verify` asks of a delivery of this source: the revision, its digest, no trial left over, every module,
  every feature of the stored job, and its `commercial_valid_until` with the revision of it. A tenant that cannot store an expiry
  (`commercial_expiry_supported` false) is not asked for one. Three AI keys are left out, because they follow the ledger (`pushAiIfStale` sends newer
  ones as the last step of a `verified` settlement), and so are the two retired base keys the tenant does not store. The
  features the engine adds at run time (`completeRequiredFeatures`) are not compared either: the stored job does not name them.
- This source sends no trial, no settled excess and no branches. A job that carried one would stay `still_needs_intervention`: after a trial's end
  the host reports the state that follows it, and proving that needs the excess checks of the effect, which are not repeated here.
- It is refused, when it is asked for and again when it is carried out: while the attempt did not record its own end (`journal.stage='started'` is
  resumed by the scheduler), for `DELIVERY_EFFECT_OVER_SECONDS` after the newest end of an attempt (the quarantine or the expired lease; refused too when
  neither is recorded), and while another job of the tenant runs, an on-demand backup excepted (`shared_effect_may_still_run`); for an ended
  workspace (`tenant_ended`); while the route is disabled (`tenant_binding_mismatch`); and when the recorded base is no longer the job's
  (`stale_target`). The host refuses the read while any effect container of the project runs (`runtime_writer_present`).
- The wait and the container check are strict for one reason: if something still landed after `not_applied`, the tenant would run a
  revision nobody recorded, and it would refuse every later release with `stale_target`.
- Issue `delivery_failed` is left to the next evaluation, and the hold to `recordApplied` or to the fresh release.

Flow back. A write-back row is written by `applied`, by the holds of steps 1, 4 and 5 while the tenant has no applied
release (`pending` with the reason), and by the exhausted retry; `sendDueWritebacks` sends it. The state is `delivered`
once the tenant has an applied release and never goes back. The `reason` sent to Liwan is one of `awaiting_workspace`,
`unmapped_product_code`, `configuration_refused`, `delivery_failed`, `founding_failed` or a held code of section 16: never a raw
error code or message. Liwan takes any text of at most 500 characters.
A delivery write that changes `delivery_state` makes Liwan emit `subscription.updated`; step 6 ends it.

Sources. `switchSource(client, { tenantId, to, actor, reason })` in the seam is the only way a source changes. It
locks the tenant's unapplied releases, then its state row; refuses an unknown or `ended` tenant, the same source, and
a tenant with a non-AI job queued, running or in intervention; revokes the unapplied releases of the old source;
declares the writer `switch`; updates `source`; inserts the `entitlement_source_switches` row. Allowed: `billing` to
`billing_source` or `manual`, and between `billing_source` and `manual`. Nothing returns to `billing`.

`handOver(pool, { tenantId, subscriptionId, actor, reason })`, one transaction, is this source's caller of it. It is
refused unless the adapter is configured and the snapshot exists, is unbound or bound to this tenant, and is not
`ended`. From `billing` it also requires: the tenant's billing subscription is `active` with no manual suspension, no
cancel request, no pending target revision, no running trial and no `pending` or `ordered` free-base lock; every order
of it is `not_required` or cancelled and none is unapplied; the `customers` row names the tenant; no deletion request
is open; the seam status is `active`. So only the zero-total switch of M0/M3 is taken, never a tenant with money in the
old engine. Then `parkBillingSubscription` sets `renewal_at=NULL` (with `revision+1`), which is what
`generateRenewals` reads (`renewals.ts:177,207`); a sweep that still writes an order for it (one catalog follow) is
refused by the guard and fails in billing's own tables. Then `switchSource`, the binding, and `evaluateSubscription`.
`bindSubscription(client, { subscriptionId, tenantId })` is the binding alone, for a tenant `founding.ts` reserves.

## 7. Ordering and failure rules

Lock order on every path of this writer: event id advisory lock (receiver); invoice id advisory lock
(`applyPaidInvoice`, `billing-source-invoice:<id>`); subscription rows (ascending id); pack-credit
rows; `customers` row; billing's `subscriptions` and `orders` rows (`handOver` only, `FOR SHARE`); the tenant's
`entitlement_releases` rows; its `entitlement_state` row; the tenant-jobs advisory lock; `shared_jobs` inserts.

- A founding takes its own advisory lock first, without waiting for it, then the customer's subscription rows, then rows it
  inserts itself, and its authority check last (section 16).
- The engine holds its job row, then calls `sink.lock` (the subscription row), then locks the release and the state
  (`authority.ts:17`); its completing transaction takes release then state (`markApplied`). So this writer always
  takes releases before the state, and never waits on a `shared_jobs` row: every statement that changes existing job
  rows (`closeRefusedJobs`, the queued jobs of a revoked release, `recoverDeliveries`) selects them
  `FOR UPDATE SKIP LOCKED`, and a skipped job is refused by the engine and closed on the next pass.
- A settlement (`lockStoppedDelivery`) takes the engine's order: its job row, the subscription row, the release, the state, the
  binding `FOR SHARE`. It asks for the tenant-jobs lock only at its very end (`pushAiIfStale`), as an evaluation does, because an
  evaluation waits for that lock while it holds the subscription row. A deadlock leaves the request pending for the next pass.
- The invoice lock makes the comparison with the ledger and the write one step: an event and a pull of the same invoice
  apply one after the other, and the second finds the rows of the first.
- `recordPaidInvoice` reads the candidate subscriptions of the `customer_ref` unlocked, locks them `FOR UPDATE` in id
  order, reads again, and only then touches ledger rows. `handOver` takes the subscription row first too, then the `customers` row `FOR UPDATE` (before the seam's release and state rows, as `creditAi` does later in its transaction; the billing checks then read the subscription and orders `FOR SHARE`).
- Pull-state, write-back and issue rows are leaves: nothing else is requested while one is held.

| Case | Rule |
| --- | --- |
| Out-of-order events | `revision` decides, never arrival order, `sequence` or the event type. A lower revision from an event is a no-op answered handled |
| Replayed event | same envelope id: the receiver answers `duplicate`. A new envelope with a stored revision: no-op |
| Revision tie | equal revision is a no-op, and `updated_at` is no part of the comparison (Odoo's `write_date` moves at the same revision with a usage or delivery write). A body that differs in any other field opens `revision_conflict`. On an unbound row the pull's body replaces the stored one, whatever that said, because a workspace is founded from it (section 16). On a bound row the stored one stays, and a pull that returns the same `status` and `covered_until` still confirms the stored revision, so a future volatile field alerts but cannot freeze a suspension; a different status or coverage confirms nothing |
| Pulled revision lower than stored | the source went backwards (a restore of Liwan): issue `revision_regressed`, the stored snapshot stays, the pass still counts as successful |
| Pull racing an event | both call `applySnapshot`; the row lock serialises them and the second sees an older or equal revision |
| Write-back failing | the row stays due, backoff 1, 2, 4 up to 60 minutes, `last_error` a fixed class, issue `writeback_failing` after the alert delay. Delivery to the tenant never waits for it |
| Delivery to the tenant failing | the retry schedule of section 6; `failed` reaches Liwan only when it is exhausted |
| Paid event, unknown customer | no rejection and no retry: the pack lines are stored `held/customer_unknown`, the event is handled, and `resolveHeldCredits` credits them when a bound subscription with that `customer_ref` appears. Issue `credit_held` after the alert delay |
| Refused pack credit (`over_cap`, `quantity_invalid`) | the row stays `refused` and the event is handled. Issue `credit_refused` opens at once, and the owner alert `billing_source_issue` follows from it. Only the four triggers of section 9 try the row again; no timer does it for a customer whose open rows are all `refused` |
| Lost paid event | the invoices feed credits it on its next pass (section 8); issue `event_gap` still reports the gap once it is persistent |
| The same paid invoice by event and by pull | one credit: the key is `(invoice_id, line position)` and the second arrival changes nothing |
| A paid invoice that differs from its ledger rows (`customer_ref`, `product_code` or `quantity` at a position, or no line there) | nothing of the invoice is written or credited; issue `invoice_conflict` (subject `invoice:<id>`, detail the first difference and how many rows differ). A handled outcome: the event is `handled` and the cursor may move. The issue stays open, as `revision_conflict` does: a later matching copy does not settle which was right |
| Liwan was restored and gives a used invoice id to another invoice | nothing tells the two apart but their content. The same customer, product codes and quantities at the ledger's positions count as a repeated delivery: the new invoice is not credited and no issue opens. A difference opens `invoice_conflict`. The team credits either by hand |
| A paid invoice before the cutoff | nothing is written; the event is `handled` (section 9) |
| Invoices feed failing | issue `pull_failing`, subject `pull:invoices`. Credits wait for the event or a later pass; subscriptions, their watermark and suspensions are not touched |
| Liwan unreachable for a day | no suspension and no end: the gate cannot hold. Inbound events still apply permissive changes. Issues `pull_failing` (one per failing feed: error class, since when) and `coverage_unknown` (how many subscriptions passed their `covered_until` since the last success). Write-backs wait in their rows |
| Unmapped product code | section 4; the issue resolves once the mapping names the code and the pass re-evaluates |
| Event for a tenant another source feeds | the snapshot is stored, `hold='other_source'`, nothing reaches the seam, no write-back, the event is handled |
| The workspace is being deleted | once its access is stopped nothing is evaluated or written for it: `hold='tenant_unavailable'` while the deletion can still be withdrawn, none past its point of no return. A request that is only made, confirmed or due changes nothing. What the outbox still holds for Liwan is sent |
| Another writer on a `billing_source` tenant | its release insert, authorization or status write raises `entitlement_source_refused`; `assertReleaseAuthority` refuses a job whose release source is not the tenant's |
| Restore of such a tenant | the source's applied release and lifecycle are reconciled before reopening; current source ownership, live AI values and publication fences are checked. Missing or mismatched authority stays isolated |
| Handler error that is not a refusal | thrown, 503, the sender retries; nothing was committed |

## 8. Pull and write-back

- Two feeds, subscriptions and paid invoices, run the same pass (`runFeedPass`). Each is its own scheduled job with its own
  session advisory lock, state row (cursor, failure count, last error), backoff and issue subject (`pull`,
  `pull:invoices`), so a failing feed never holds back the other. The rules of a pass below hold for both unless a feed is
  named.
- Subscriptions pass, single flight under its lock. The watermark candidate is the database's
  `clock_timestamp()` read before the first request. `updated_since` = `cursor_at` minus 10 minutes (epoch on
  the first pass), `after_id=0`, `limit=200`, keyset paging until a short page. Each item is parsed with
  `subscriptionSnapshotSchema` and applied in its own transaction (`origin='pull'`).
- A pass is successful only when every item of every page parsed and was applied or was a no-op. An item that fails
  the schema is counted, the paging goes on so the other items are still applied (their permissive changes at once, their
  confirmations as below), and the pass ends unsuccessful with issue `pull_item_invalid`. An item whose apply fails is
  isolated the same way: it is counted (`totals.failed`), only its error class is logged, the walk goes on, and the pass
  ends `apply_failed` at the end. A transport failure, a non-2xx, an unparsable page or a last row whose position cannot be
  read aborts the pass at once. An unsuccessful pass moves neither `cursor_at` nor `last_success_started_at`, so
  the global watermark (which only the manual-activation lapse reads) does not advance past an item this code could not
  read. A restrictive change is confirmed per row (section 5): a row the pass returned and applied at its revision is
  confirmed in its own transaction even when the pass fails later, and a row it did not return, or could not read, is not.
  `404` is the instance's refusal (key, scope, feature): class `http_404`.
- Invoices pass. It asks `GET .../finance/paid-invoices` for the announcements after `(updated_since, after_id)` in the order
  `(announced_at, invoice_id)`. It starts at the later of the cutoff (section 9) and the cursor minus 24 hours, with
  `after_id=0`; the first pass starts at the cutoff. The overlap covers an announcement that commits late, and a repeated row
  changes nothing. Each item goes through `applyPaidInvoice` in its own transaction; no event envelope is made and
  `received_events` is not touched. Moving the cutoff back later does not move the cursor back.
- The watermark (`lastPullSuccessStartedAt`) and `coverage_unknown` read the subscriptions feed only. A key without the scope
  `finance.paid_invoices.read` answers `http_404` on the invoices feed alone.
- Start of the subscriptions walk. `updated_since` is the cursor minus the overlap, or earlier: a row an event stored whose
  `updated_at` is older than that is never returned by the cursor walk and would wait for its confirmation forever. Rows
  with `hold='awaiting_pull'`, `pull_seen_revision` below the revision, held for more than two pull intervals and less
  than seven days (`STUCK_AFTER_INTERVALS`, `STUCK_MAX_AGE_MS`) pull the start back to their oldest stored `updated_at`
  minus the overlap (no schema change). The cursor itself never moves back: it takes the last row only when that row is not
  older than the cursor.
- Write-back. `reportDelivery` and `reportUsage` upsert when the body differs (usage also when the last report is older
  than the usage interval), with `reported_at` from the database clock. `sendDueWritebacks` sends
  `PUT .../subscriptions/{id}/delivery|usage` for subscriptions whose tenant's source is `billing_source` (or that are
  unbound). `{ applied: true }` sets `acknowledged_at`. `{ applied: false }` is not delivered: Liwan holds a newer
  `reported_at`. For usage the row is closed (a fresher report follows). For delivery the row is re-stamped
  (`reported_at = now()`) and sent again with backoff. The evaluate pass also compares `snapshot.delivery_state` with
  the acknowledged body and re-stamps when they differ (a reset on the Liwan side).
- Usage lines: for each subscription line mapped to `users` or `storage`, `{ product_code, used, limit }` from the
  tenant's newest `usage_snapshots` row and the applied entitlement.
- `client.ts`: `https` only (http on loopback), no redirects, 10 s timeout, the `Authorization` header built at the
  call. Errors become `http_<status>`, `timeout`, `tls`, `connect`, `dns` or `invalid_body`. No response body, header
  or request option is logged or stored.

## 9. Pack credits and the gap alarm

A paid invoice arrives as the event `finance.invoice.paid` and in the invoices pull; both end in `applyPaidInvoice`. The
cutoff `LIWAN_BILLING_SOURCE_INVOICES_FROM` judges the event by `occurred_at` and the pull by `announced_at`, to the
millisecond. An instant equal to it counts as at or after it; an earlier one writes nothing and those packs stay manual.
The two instants of one invoice can differ by a moment: the path whose own instant is not before the cutoff credits.
Then the invoice is compared with the ledger rows it already has (section 7). When they match, a line needs
writing only if its position has no row, it has a product code and `packOf` does not call it another kind. An invoice with
no such line, which is a repeated delivery or one without any pack line, records nothing, opens no issue and locks no
subscription; from an event it then tries the customer's `refused` rows again (below). Otherwise (a
first delivery, or a line the mapping has made a pack since) the invoice goes to `recordPaidInvoice`, with the lines that
already have a row passed without their code: they are not touched, and a credited code that has left the mapping opens no
`unmapped_code`. For each line with a product code, `packOf` decides. A pack or an unknown code inserts a ledger
row `ON CONFLICT (invoice_id, line_no) DO NOTHING`; other kinds and null codes are skipped. Then
`resolveHeldCredits(customer_ref)`, which also runs in `handOver` (after the tenant is bound) and in every periodic
evaluate pass for each customer with an open `unmapped` or `held` row: an `unmapped` row is read against the mapping again (now a pack: go on; now another
kind: deleted). A row that stays in the state, cause and kind it has is not written again, so a pass over held rows is reads only. The tenant is the one bound, non-ended subscription of that `customer_ref` whose tenant's source is
`billing_source` (none: `held/customer_unknown` or `held/other_source`; several: `held/customer_ambiguous`). A quantity
that is not a whole number is `refused/quantity_invalid`. Storage: set `credited`, then `evaluateSubscription` (a new
`storage.limit_mb` is a new release). The primary key is the
idempotency. An `unmapped` row keeps an `unmapped_code` issue (subject `invoice:<id>:<line>`) and a refusal opens
`credit_refused`; each closes when its row is credited, held or deleted.

Refused rows. A `refused` row is tried again only when `resolveHeldCredits` runs for its customer, and the evaluate pass
does not select a customer for a `refused` row. The triggers are:

- the customer's next `finance.invoice.paid` event, whatever its lines, unless it is a `duplicate`, occurred before the
  cutoff or conflicts with the ledger. With nothing to record, `applyPaidInvoiceEvent` looks for a `refused` row of the
  customer and locks the subscriptions only when there is one. The pull never does this: it reads a day again on every pass;
- an invoice of the customer, by event or by pull, that adds a pack line or an unmapped one;
- the evaluate pass, while the same customer also has a `held` or `unmapped` row;
- `handOver` of one of the customer's subscriptions to a tenant that does not already follow it.

A retry credits an `over_cap` row once the cap has room. A `quantity_invalid` row is refused again every time, unless the
mapping now calls its code another kind, which deletes the row. For a tenant that already follows its subscription no CLI
command and no Platform API call settles a refused row today: `billing-source-adopt` answers `already adopted` before it
reaches `handOver`. The team learns of the refusal from the `credit_refused` issue and the one owner alert it raises; a
repeated refusal refreshes the open issue and alerts nobody again.

AI. The ledger is keyed on the tenant. Delivery of the balance runs through `commercial/ai-ledger.ts` and
`shared/subscription-reconfigure.ts`, which link a customer and its workspace through `customers.tenant_id` only, so a
workspace needs no row in billing's `subscriptions`. A tenant no customer owns gets `held/customer_missing`, never a
credit that cannot be delivered. With the `customers` row: lock it, refuse `over_cap` above `AI_UNITS_MAX`, set
`credited`, `pushAiEntitlement`. A suspended workspace is credited and pushed like an active one; one being deleted is
credited and nothing is pushed. The usage collector sweeps the balance of a workspace without a billing subscription, and
records neither its usage sample nor its lifecycle, so the usage lines of section 8 stay empty for it (who records seat and
storage usage of such a workspace is undecided).

Gap alarm. The receiver stores `sequence` for every envelope that parsed, whatever its outcome. `findEventGaps` (in the
runner's `issues` job) reports a missing range between two stored sequences once the later one is older than 25 hours
(the sender's retry window is 24), as issue `event_gap` with subject `sequence:<from>-<to>`. The invoices feed
repairs a lost paid event and the subscriptions feed a lost subscription event; the team redelivers any other from Liwan's delivery log. Limits: a lost last event shows only when the next one arrives, and the endpoint Liwan sends to
must subscribe to every event type of the company, or other types look like gaps.

## 10. Config and scheduler

| Key | Process | Validation |
| --- | --- | --- |
| `LIWAN_BILLING_SOURCE_MAPPING` | control API, shared worker | absolute path; the file parses with the mapping schema; requires `LIWAN_SOURCE_URL` |
| `LIWAN_BILLING_SOURCE_KEY` [SECRET] | shared worker only | `^liwan_sk_[A-Za-z0-9_-]{43}$` (a `liwan_pk_` key is refused); distinct from every service key and from `LIWAN_EVENTS_SECRET`; requires the mapping. Scopes on the Liwan side: `subscriptions.read`, `subscriptions.delivery.write`, `subscriptions.usage.write`, `subscriptions.founding.execute`, `finance.paid_invoices.read` |
| `LIWAN_BILLING_SOURCE_INVOICES_FROM` | control API, shared worker (the same value) | a real UTC timestamp ending in `Z`, no default. A malformed value is refused wherever the configuration loads; a missing one is refused by `requireInvoiceCutoff` in the processes that apply paid invoices (`main.ts`, the event handler factory, `shared-worker-main.ts` before it starts anything, `runner.ts`). The CLI applies none and still runs without it |
| `LIWAN_BILLING_SOURCE_PULL_INTERVAL_SEC` | shared worker | integer 60 to 3600, default 300; both feeds |
| `LIWAN_BILLING_SOURCE_ALERT_AFTER_MIN` | shared worker | integer 5 to 1440, default 30: how long a hold, a held credit, a failing pull or write-back waits before its issue opens |
| `LIWAN_FOUNDING_ENABLED` | shared worker | `true` or `false`, default off; the next two are read only when it is `true` |
| `LIWAN_SUPPORT_ACCOUNT_NAME` | shared worker | the team account of every founded workspace: 1 to 120 characters, no control character |
| `LIWAN_SUPPORT_ACCOUNT_LOGIN` | shared worker | a lower-case email address of at most 100 characters |

- With founding on, the worker refuses to start without the mapping, the key, the shared runtime, the registry path, SMTP mail and
  `LIWAN_PAYMENT_RETURN_ORIGINS` (`foundingConfig`): a workspace nobody could be invited to is not founded.
- `Config.billingSource?: { sourceUrl; mapping; key?; pullIntervalMs; alertAfterMs; invoicesFrom? }` from `billingSourceConfig(env)`.
  Errors name the variable, never a value. `liwanEventsConfig` is relaxed in one point: `LIWAN_SOURCE_URL` without
  `LIWAN_EVENTS_SECRET` is valid when `LIWAN_BILLING_SOURCE_KEY` is set (the worker's side of the link). The shared
  worker refuses to start with the mapping and no key; the API needs no key. Both refuse to start with the mapping and no cutoff.
- Unset: `eventHandlers` returns `[]` (the four types are recorded `ignored`, as today), no runner is created and
  `handOver` refuses, so no tenant gets `source='billing_source'` and the sink is never reached.
- Env examples: commented placeholders in `deploy/control-plane/env.example` and `env.production.example` (the
  mapping and the cutoff), `shared-worker.env.example` (all five, the key empty and marked `[SECRET]`), and a new
  `deploy/control-plane/billing-source-mapping.example.json` with the shape of section 4 and invented codes.
- Scheduler: `shared-worker-main.ts` adds the maintenance step `{ name: 'billing-source', run: () =>
  billingSource.tick() }` when `config.billingSource` is set and awaits `idle()` at shutdown. `tick()` never awaits
  the network: like the usage collector it starts background single-flight runs when due: `pull` and `pull-invoices` (the interval),
  `founding` (every 30 seconds, section 16),
  `evaluate-pass` (each tick, 50 rows by `evaluated_at`; it also closes lapsed manual activations),
  `recover-deliveries` (each tick), `writebacks` (each tick, 20 rows), `usage-report` (hourly), `issues` (opens the
  delayed ones, runs `findEventGaps`, prunes resolved rows after 90 days).

## 11. Edits outside this folder (the smallest set)

| File | Edit |
| --- | --- |
| `entitlements/source.ts` (new) | `TenantSource`, `sourceOf`, `declareWriter`, `switchSource` |
| `entitlements/store.ts` | `ReleaseSource = 'billing' \| 'billing_source'` (C4 adds `'manual'` with its sink); add `insertRelease`, `revokeUnapplied`, `newestRelease`, `appliedRevision` |
| `entitlements/providers.ts` | `case 'billing_source'` in `releaseSink`; the sink added to `releaseSinks()` |
| `entitlements/authority.ts` | `lockedRelease` also reads `s.source`; `assertReleaseAuthority` throws `order_not_released` when the release's source is not the tenant's, for a restore job too. An AI push is still authorized by the applied revision |
| `entitlements/lifecycle.ts` | add `writeSourceStatus`: declares the writer, then `UPDATE ... SET status, suspension_reason, ended_at = CASE WHEN status='ended' THEN now() END WHERE source=$2 AND status<>'ended'`; the reason is NULL for `active` and `ended`; a `vendor` reason yields only to `ended` |
| `entitlements/delivery.ts` | add `enqueueReleaseDelivery` (a new revision, where `enqueueDelivery` re-delivers the applied one) |
| `events/handlers.ts` | `return context.config.billingSource ? billingSourceHandlers(context) : []` |
| `events/store.ts`, `events/receiver.ts` | `EventRecord.sequence` (null for a malformed envelope), stored by `recordEvent`; the receiver passes `event.sequence` in its three calls. The data schemas of `catalogue.ts` are used as they are |
| `shared/commercial-recovery.ts` | the stale sweep skips a job whose release exists with a source other than `billing` |
| `shared/subscription-reconfigure.ts` | the claim's superseded check of an AI push reads `appliedRevision(client, tenant)` from the seam |
| `shared/subscription-reconcile.ts` | reconciles all three sources from their applied seam release; non-billing lifecycle policy belongs to that release, while current coverage remains an independent observation/publication fence. Restored suspension requires a known matching subtype |
| `shared/job-recovery.ts`, `admin-cli/operation-retry.ts` | a stopped delivery of this source is accepted (`lockStoppedDelivery`) and settled (`settleDelivery`) by the existing recovery request |
| `shared/subscription-reconcile.ts`, `shared/odoo-adapter.ts` | `ObserveRunner` takes `quiet`, and names the modules and the expiry values that the host already sends |
| `commercial/ai-ledger.ts` | `grantedUnits` adds `packCreditTotal(db, customerId, 'ai')` |
| `commercial/vendor-alerts.ts` | one `EVENTS` entry `billing_source_issue` and one loop in `factCandidates` over issues opened since the lookback |
| `commercial/catalog-releases.ts` | `createRelease` takes the mapping and calls `assertReleaseCompatible` before it inserts; `commercial/http.ts`, `http.ts` and `admin.ts` pass the mapping down |
| `shared-worker-main.ts`, `config.ts`, `admin.ts` | runner registration; the config of section 10; one command `billing-source-adopt <tenant-id> <subscription-id> <reason>` calling `handOver` |

## 12. Acceptance tests

Live tests use `CONTROL_TEST_DATABASE_URL` like `events/__tests__/receiver.live.test.ts` and read the fixtures through
`events/__tests__/fixtures.ts`. Verify: `npm -w apps/control-plane test` and `npm -w apps/control-plane run build`.

| Criterion | Test |
| --- | --- |
| Every fixture handled | post the four signed fixtures in catalogue order: each is `handled`; the row holds revision 9 and status `ended`; the lapsed `free_until` line was granted throughout |
| Replay is a no-op | the same body twice: `duplicate`; a new envelope id with the same revision: no row, release or job changes |
| Older revision ignored | `subscription.updated` (2) then `subscription.created` (1): revision 2 stays, one release |
| Dropped event repaired by the pull | skip an update, run a pass against a stub instance that returns it: the seam matches |
| Pull racing an event | the same revision from both at once: one stored, no deadlock, one release |
| No suspension before the pull succeeded | a `suspended` snapshot with `covered_until` yesterday: status stays `active` with `hold='awaiting_pull'` until a pull returns that subscription at the stored revision or later (`pull_seen_revision >= revision`); an empty or failed pass, or one that did not return the row, confirms nothing; `suspended/non_payment` after that per-row confirmation; a future `covered_until` adds no wait |
| Unreadable pull item | a page with one item carrying an unknown key: cursor and watermark unchanged, issue `pull_item_invalid`, the readable items of the page are still applied (and confirm their rows), the unreadable one is never stored and confirms nothing; an apply error is isolated per item and fails the pass at its end |
| Per-row confirmation | an empty successful pass does not confirm a suspension; a pass that returned the row at its revision does; a same-revision body that differs only in `updated_at` confirms with no issue, a different status confirms nothing and opens `revision_conflict`, another differing field with the same status and coverage opens the issue and confirms |
| Stuck row | a row stored by an event with an `updated_at` older than the cursor minus the overlap, held for more than two pull intervals, is returned by the next pass (the walk starts at its `updated_at` minus the overlap) and confirmed; a row held less than two intervals or more than seven days does not move the start |
| Ended is terminal | the two-step end through `awaiting_status_push`, `ended_at` set; a later `active` snapshot is rejected `subscription_ended` |
| One paid pack credits once | the invoice fixture under two envelope ids, then `resolveHeldCredits` again: one `credited` row, `grantedUnits` rises once, one AI push that is delivered, not superseded |
| Paid event before its subscription | `held/customer_unknown`, credited after binding |
| Unmapped code | a line outside the mapping: no release, a hold and one issue; after the mapping names it: a release, the issue resolved |
| Module declared too early | with stored `options` that lack the key, the release route answers 422 `module_declaration_blocked` and creates no release, and `catalog-sync` fails with the version published and no release; once the options list the key both create it. Without a mapping it answers 409 `billing_source_mapping_missing`. An ended subscription never blocks, and publishing the version is never refused by this rule (`publication-gate.live.test.ts`) |
| Feature removed from an application | with a stored line of the application, options or none, or any stored line when the application is `core`, the release route answers 409 `catalog_feature_removed` with `affected_count` and creates no release, and `catalog-sync` fails with the version published, no release and a `catalog.sync_failed` audit; once the subscription ended both create it (`publication-gate.live.test.ts`) |
| Limit removed from an application | with a stored line of the application whose `limits` name the key, the release route answers 409 `catalog_limit_removed` with `affected_count` and creates no release, and `catalog-sync` fails with the version published and no release; once no line sets it, or the subscription ended, it is created. Without a mapping a stored line that sets the key answers 409 `billing_source_mapping_missing` (`publication-gate.live.test.ts`) |
| One source per tenant | for each of the three sources: a release insert, an authorization or a status write by another writer raises `entitlement_source_refused`; a switch to `billing`, without the writer `switch`, or of an `ended` tenant is refused; `switchSource` writes its row; `handOver` refuses a tenant with a paid order or a manual suspension |
| Skips other sources | after a switch to `manual`: events are stored with `hold='other_source'`, no seam write, no write-back sent, no retry of its jobs |
| Delivery retry | after five refused releases the source authors no more until the revision, the mapping or the compiled entitlement changes, except one release a day (24 hours after the newest); a failing delivery is queued again at 5, 15, 60 minutes; `failed` is written back only after the third and only without an applied release; a pre-write refusal ends `failed` and a fresh revision follows, a revoked release's job included; a job that ended `failed` is never replayed |
| Change during a delivery | a limit cleared, an application switched off then on, or a suspension while the job runs: the release is not revoked, it lands, and the next evaluation delivers what the subscription says; the same for a job that stopped after it may have written and for its queued retry; a job nobody started is withdrawn at once (`delivery-overlap.live.test.ts`) |
| Stopped delivery settled | every row of the table of section 6 with an authorized and a revoked release, the refusals, a requeue during the read, two workers, a fault before the commit; after `not_applied` a fresh release is delivered from the revision the tenant runs (`delivery-settlement.live.test.ts`, `delivery-settlement-request.live.test.ts`) |
| Restore source authority | matching applied state becomes ready; older backups are repaired from the applied release, including while a real writer queues/cancels a replacement. Wrong-source, missing authority, ended state or mismatched/unknown suspension subtype stays isolated; concurrent manual grants do not invert publication locks |
| Write-back | `applied` queues `delivered` with the workspace URL; `{ applied: false }` re-stamps a delivery row; a failing instance leaves the row due with a class; the reconfigure job verifies with the instance down |
| Manual activation | overrides `suspended`; the row has actor and reason; it lapses at `valid_until` through the gate |
| Paid invoice by pull | a pack whose event was never delivered is credited once; event then pull, pull then event and both at once credit once, with one AI push and one release; a differing copy credits nothing and opens `invoice_conflict`; more than a page at one `announced_at`, and one that commits there later, are all read; a failed item leaves the cursor and the next pass repairs it |
| Refused credit | an `over_cap` pack is credited once by the customer's next paid event after the cap has room, with one AI push; the pull of an ordinary invoice, a conflicting event and one before the cutoff leave it `refused`; without a `refused` row an ordinary event locks no subscription |
| Cutoff | an event or an announcement before it writes nothing, one at the very instant credits; the control API and the worker refuse to start without it, the CLI does not |
| Feeds apart | `http_404` on the invoices feed opens `pull_failing` for it alone and the subscriptions watermark advances; neither feed's success closes the other's issue |
| Event gap | sequences 205, 208 stored 26 hours ago: one `event_gap` issue for 206-207 |
| Founding | section 16: a stop before every statement of a pass, two workers, an adoption at the same instant, every held code, a change after the reservation, a forged event, a restore, the first pull and the pause (`founding.live.test.ts`, `founding-evaluation.live.test.ts`, `founding-guards.live.test.ts`) |
| Keys unset means inert | no `billingSource`: the fixtures are `ignored`, every `billing_source_*` table stays empty, the existing seam and billing suites pass unchanged |
| Key never logged | console output, `last_error` and `detail` during a failing pull and write-back never hold the key or its first 12 characters |
| No `@liwan/contracts` import | a source scan of `src/billing-source/**` |
| Config | the cases of section 10, in the style of `events/__tests__/config.test.ts` |

## 13. File split for parallel workers

| Group | Files (tests go with their files) |
| --- | --- |
| A: handlers, mapping, lifecycle | `mapping.ts`, `snapshot-store.ts`, `lifecycle.ts`, `release-compiler.ts`, `releases.ts`, `evaluate.ts`, `handlers.ts`, `activation.ts`, `issues.ts` |
| B: write-back, pull, scheduler, config | `client.ts`, `pull.ts`, `writeback.ts`, `usage-report.ts`, `event-gaps.ts`, `runner.ts`, `src/config.ts`, `src/shared-worker-main.ts`, the four files under `deploy/control-plane/` |
| C: credits, migration, seam edits | the migration, `credits.ts`, `release-sink.ts`, `delivery-recovery.ts`, `handover.ts`, every other row of section 11 |

C writes the migration and the seam functions first; A and B compile against these signatures from the start.
`bigint` columns come back from `pg` as strings: ids are `string` in every signature (`String(snapshot.id)` at the
boundary) and sums are `bigint`.

```ts
// A
export type BillingSourceContext = { mapping: BillingSourceMapping; now: () => Date }
export type Queryable = Pick<PoolClient, 'query'>
export function packOf(mapping: BillingSourceMapping, code: string): { kind: 'ai' | 'storage'; perUnit: number } | 'other' | 'unmapped'
export function applySnapshot(client: PoolClient, snapshot: SubscriptionSnapshot, origin: 'event' | 'pull', ctx: BillingSourceContext): Promise<'stored' | 'unchanged' | 'older'>
export function evaluateSubscription(client: PoolClient, subscriptionId: string, ctx: BillingSourceContext): Promise<void>
export function billingSourceHandlers(context: EventHandlerContext): readonly EventHandler<any>[]
export function activateManually(pool: Pool, input: { subscriptionId: string; actor: string; reason: string; validUntil: string }, ctx: BillingSourceContext): Promise<{ activationId: string } | { already: 'active' }>
export function revokeActivation(pool: Pool, input: { activationId: string; actor: string; reason: string }, ctx: BillingSourceContext): Promise<void>
export function openIssue(client: Queryable, issue: { kind: IssueKind; subject: string; detail?: Record<string, string | number> }): Promise<void>
export function resolveIssue(client: Queryable, kind: IssueKind, subject: string): Promise<void>
// B
export function billingSourceConfig(env: Record<string, string | undefined>): Config['billingSource']
export function lastPullSuccessStartedAt(client: Queryable): Promise<Date | null>
export type WritebackReason = 'awaiting_workspace' | 'unmapped_product_code' | 'configuration_refused' | 'delivery_failed' | 'founding_failed' | FoundingHold
export function reportDelivery(client: Queryable, input: { subscriptionId: string; state: 'pending' | 'delivered' | 'failed'; reason?: WritebackReason; workspaceUrl?: string }): Promise<void>
export function findEventGaps(pool: Pool, now: Date): Promise<{ from: string; to: string }[]>
export function createBillingSourceRunner(options: { pool: Pool; config: Config; signal: AbortSignal; admission?: ReleaseAdmission; log: (message: string, error?: unknown) => void }): { tick(): void; idle(): Promise<void> }
// C
export function recordPaidInvoice(client: PoolClient, invoice: InvoicePaid, ctx: BillingSourceContext): Promise<void> // through applyPaidInvoice of paid-invoices.ts
export function resolveHeldCredits(client: PoolClient, customerRef: string, ctx: BillingSourceContext): Promise<void>
export function storageCreditMb(client: Queryable, tenantId: string): Promise<bigint>
export function packCreditTotal(db: Queryable, customerId: string, kind: 'ai'): Promise<bigint>
export const billingSourceReleaseSink: ReleaseSink
export function recoverDeliveries(pool: Pool, now: Date): Promise<void>
export function handOver(pool: Pool, input: { tenantId: string; subscriptionId: string; actor: string; reason: string }, ctx: BillingSourceContext): Promise<void>
// in commercial/billing-handover.ts, shared with the manual grant: parkBillingSubscription(client, tenantId), assertBillingSettled(client, tenantId, { moneyAllowed, trialEnds? })
export function bindSubscription(client: PoolClient, input: { subscriptionId: string; tenantId: string }): Promise<void>
// seam additions (C): source.ts, store.ts, lifecycle.ts, delivery.ts
export type TenantSource = 'billing' | 'billing_source' | 'manual'
export function sourceOf(client: Queryable, tenantId: string): Promise<TenantSource | undefined>
export function declareWriter(client: Queryable, writer: TenantSource | 'switch'): Promise<void>
export function switchSource(client: PoolClient, input: { tenantId: string; to: Exclude<TenantSource, 'billing'>; actor: string; reason: string }): Promise<void>
export function insertRelease(client: Queryable, release: { id: string; tenantId: string; source: ReleaseSource; revisionId: string; entitlement: ReleaseEntitlement }): Promise<void>
export function revokeUnapplied(client: Queryable, tenantId: string, source: ReleaseSource, keep?: readonly string[]): Promise<string[]>
export function newestRelease(client: Queryable, tenantId: string, source: ReleaseSource): Promise<Release | undefined>
export function appliedRevision(client: Queryable, tenantId: string): Promise<string | null>
export function writeSourceStatus(client: Queryable, source: TenantSource, tenantId: string, wanted: { status: 'active' } | { status: 'suspended'; reason: 'non_payment' } | { status: 'ended' }): Promise<boolean>
export function enqueueReleaseDelivery(client: PoolClient, input: { tenantId: string; releaseId: string; revisionId: string; previousRevisionId: string | null; entitlement: ReleaseEntitlement; binding: Record<string, any>; coverageRevision: number; acceptApplicationExcess?: true }): Promise<{ id: string; state: string; replay: boolean }>
```

## 14. Assumed defaults

- A1. The control plane has no date-driven suspension or removal. Only the source's `status` suspends or ends, through
  the gate, and only a new revision removes a line. Tenants of this source get `commercial_valid_until: null`, so a
  workspace never locks itself on a date.
- A2. The event type is not interpreted; the snapshot's `status` and `revision` are the only inputs.
- A3. P3a bumps the revision when a line's trial ends (it drops or changes the line). Nothing here waits on a date.
- A4. A whole snapshot's entitlement waits on one unmapped code (the safe side of a renamed product code).
- A5. `failed` is written back only before the workspace's first delivery and only after the retries are exhausted (it
  starts Liwan's 72-hour refund clock). A later change that fails keeps `delivered` and alerts the team here.
- A6. A manual activation needs a `valid_until` date and ends by itself.
- A7. A source changes only by `switchSource`, never back to `billing`; from `billing` only zero-total tenants.
- A8. A returning customer's new subscription gets a new workspace; the ended one stays read-only until its deletion.
- A9. A storage pack adds capacity for the life of the workspace. Recurring storage is a subscription line.
- A10. Invoice lines without a product code are skipped. A pack quantity must be a whole number.
- A11. One Liwan instance per control plane; its subscription ids are trusted as stable.

## 15. For C4

- The seam is ready for a third writer. `entitlement_state.source` and the release `source` CHECK both accept
  `manual`: a manual release needs it there, because the release guard requires the release's source to be the
  tenant's and the engine picks the sink by it. C4 adds `'manual'` to `ReleaseSource`, a `case 'manual'` with its own
  `ReleaseSink` in `providers.ts`, and needs no migration for either CHECK.
- A manual grant is `switchSource(client, { to: 'manual', actor, reason })`, then `insertRelease` with source `manual`
  and `enqueueReleaseDelivery`. Status writes go through `writeSourceStatus(client, 'manual', ...)`.
- A switch from `billing` to `manual` should call `parkBillingSubscription` as `handOver` does. Skipping manual tenants
  in billing's sweeps and in the commercial scheduler is C4's.
- A vendor suspension over a tenant another source feeds is not possible yet: the writer guard accepts only the
  tenant's own source. C4 extends `entitlement_state_writer_guard` with an `operator` writer limited to entering or
  leaving `suspension_reason='vendor'`; `writeSourceStatus` of this source already leaves a `vendor` reason alone.
- C4 wires the CLI for `activateManually`, `revokeActivation` and, for a manual tenant that later gets a Liwan
  subscription, `handOver` (from `manual` it skips the billing checks).
- A tenant on `manual` is skipped by everything in this folder; its snapshots are still stored.

The restore reconcile now reads the seam and fences source/lifecycle through publication. D2 owns delivering `customer_portal_url` to the tenant page. D2 delivers `customer_portal_url`; `null` means "no portal yet" (show no link, never an empty string).

## 16. Founding a workspace from a subscription (C6)

With founding on, a live subscription of Liwan creates its customer's workspace by itself, once. `evaluate.ts` decides whether a row may be
founded and writes the hold, the issue and the write-back; `founding.ts` carries it out and decides nothing.

On. The worker sets or clears `control_plane_state.founding_enabled_since` on every pass, so the API, which stores events, follows the worker.
Founding also counts as off while `restored_at` is later than it (`foundingEnabled`, the one answer for every reader): a restored database has
lost what was founded after its copy was taken and would found it again. It resumes once the worker has run with founding off and then on.

Mode. `founding_mode` is stamped when the row is first stored and never by a later snapshot: `auto` while founding is on and a whole pull of the
subscriptions has succeeded (since the restore, if there was one), else `by_hand`. So every row older than the switch, and every subscription the
first pull brings, is the team's: it adopts it, or allows it with `billing-source-founding <id> --confirm` (`confirmed`, which skips the duplicate
check only). A row whose mode is `by_hand`, and every row while founding is off, is evaluated as before (`unbound`).

What is founded is what the pull says. An event is signed with a secret that could leak, so a row is reserved only after a pull returned it at its
revision, and an unbound row takes the pulled body when an event stored another one for that revision (`revision_conflict` stays open for the team).
Known limit: an event forged with a higher revision than the source has keeps its row from being founded until the source passes that revision; nothing
wrong is founded, and `revision_regressed` tells the team.

| State | Hold | Issue | Reported to Liwan |
| --- | --- | --- | --- |
| Waiting, reserved or being built | `founding` | `subscription_held` after the alert delay | `pending`, `awaiting_workspace` |
| Cannot be founded as it is | `founding_held` | `founding_held` with the code | `pending`, the code |
| The build was quarantined | `founding_failed` | `founding_failed` | `failed`, `founding_failed` |
| Active | those of section 6 | | `delivered` after the first release |

Codes of a held row: `company_name_invalid`, `admin_login_invalid`, `admin_login_is_team`, `country_unsupported`, `workspace_slug_invalid`,
`workspace_slug_unavailable`, `customer_has_workspace` (another bound subscription of the same Liwan customer that has not ended, or a customer
here with the same administrator who has a workspace in use or an unfinished first order), `catalog_missing`. Only the worker knows the team
account, so another process leaves a held row to the worker's next evaluation. The issue closes with its hold.

The pass (`runFoundingPass`):

1. Record the switch. While founding is off, go to 5.
2. While another founding is under way, go to 5. A quarantined one does not count: it spoils its own customer only. Two in a row do: when the
   two newest foundings since founding was switched on are both quarantined, the fault is hardly their customers' and a quarantined one cannot be
   built again, so nothing is reserved and `founding_failed` with the subject `founding:paused` is open. Fix the cause, then recover one of the
   two, or run the worker once with founding off and turn it on again.
3. For the longest waiting `founding` row that a pull saw at its revision, fetch the logo outside any transaction, once. Whatever fails, the
   workspace is founded without it. A worker that is stopping reserves nothing.
4. One transaction: the customer's subscription rows, the row again (unbound, the same revision, still allowed, held by nothing), the
   `customers` row, the onboarding with its frozen payload, the binding, the entitlement state as writer `billing_source`, the authority, the
   audit row. A stop leaves nothing or all of it. A row that fails is logged by its code and the next one is tried.
5. Publish the registry binding and queue the provision job of every reservation without a job, from its stored rows. This also finishes what
   a stop, or switching founding off, left behind. One that fails is logged by its code and does not stop the others.

After the reservation:

- The payload, the login and the address are frozen. A later login or address in Liwan changes nothing: issue `founding_changed` names the
  fields (`fields`), and closes once both sides agree. An address that is wrong in Liwan cannot be corrected before the invitation is accepted.
- The subscription's status is not read until the workspace is active. Then it is suspended or ended as any other, without a release and so
  without an invitation. When the subscription of a quarantined build ends, its issue closes and its hold stays, so the pass still ends the
  workspace if the operator recovers the build.
- The first applied release queues `invitation.issue` for the tenant, in the transaction that records the delivery. A tenant that was handed
  over has no founded onboarding, so none is queued.
- `founding_skipped` names what the workspace was founded without: the values and the logo left out here (subject `subscription:<id>`), and after
  the first delivery what Odoo left out (`subscription:<id>:odoo`), an issue of its own so that the team is alerted. Neither closes by itself.
- A permanent failure is not retried by itself. The operator recovers the job when its effect is present. Otherwise the operator cleans it up
  (step 5 of "Admission, handover and closure"), the subscription is ended in Liwan and a new one opened; the chosen address is then lost.

Erasing. The deletion of a workspace calls `eraseSnapshot`, which replaces the snapshot's personal values with Liwan's own mask, and the
chosen address, and sets `erased_at`. `applySnapshot` masks whatever arrives for such a row before it compares or stores it, so the next pull
neither restores the values nor opens `revision_conflict`.

### Admission, handover and closure

The shared worker needs the secret scope `subscriptions.founding.execute` for founding and for closure. Keep it available
when new founding is switched off. A missing scope, a stale identity or loss of the authority leaves the execution held.
The [subscription authority](../../../../odoo-addons/liwan_subscriptions/README.md#durable-founding-execution-authority-local-190170)
owns the decision. Treat its deadline as exclusive. A retry cannot reset the continuous failure clock.

Operator retry and stop previews (`--dry-run`) perform the same identity and authority checks as real requests, but change no
job, execution, onboarding, retry marker, audit entry, deadline or workspace state, including when the preview is refused.
A refused ordinary retry does not stop healthy work. A real request can retain the existing closure behavior only when the
locked original execution independently shows quarantine, an expired worker lease or its original deadline has elapsed.
Stopping a pending operator retry request changes that request alone; it does not stop an approved attempt or a live effect.

1. Bind the original job, subscription revision, attempt, fence, immutable payload and physical destination before requesting
   authority. A second worker cannot consume a different generation. An interrupted response never authorizes a new effect.
2. Verify the physical result and proposed route. A provisional delivery permits this publication only. Read back the
   actual enabled route and active registration under publication serialization before asking the source to confirm.
3. Treat a lost reply as uncertain. Read the exact source state. Never reconstruct a permit from a pending registry
   file or use the arrival time of a retry as evidence of on-time delivery.
4. For closure, publish denial, verify the disabled route and obtain the matching stopped receipt. Verify denial again
   before sending the receipt to the source. Without both proofs, keep the hold even after 72 hours. Record a refund
   already performed outside the system independently of permission to request another payment.
5. Escalate a surviving per-destination `.pending` writer record or an older runtime gate to the operator. Inspect the worker, effect
   units, database sessions and delegated container commands. Merely waiting out the lease or stopping the client cannot establish that
   writing ended. Do not remove the records by hand. The operator's one tool for them is
   [`operation-retry --clean-up`](../../../../deploy/control-plane/OPERATIONS.md#clean-up-a-failed-provision), which refuses while a writer
   is live and removes the failed attempt's database, filestore and records together. It keeps the admission and the stopped receipt.
   A founded job is cleaned and closed, never queued again (owner decision 2027-01-01): with the `.pending` record gone the closure of
   step 4 finishes by itself. The team then ends the subscription in Liwan and opens a new one. The chosen address is lost.
6. Once the execution is `closed` and the clean-up of its attempt ended `cleaned`, in either order, the worker retires the route
   (`retireCleanedRoutes` in `src/shared/job-recovery.ts`, one pass for every cleaned setup): `enabled=false, retired=true`. Its database is
   gone, and only a retired target leaves the list that releases and scheduled backups capture. An enabled route, an active onboarding or a job
   that was queued again is refused. The `cleaned` outcome of an attempt is final: a later `operation-retry` answers `shared_job_cleaned`.
   Retiring is final too. It does not touch the address: its `workspace_slugs` row stays `active` and the host stays reserved, so the address is a
   tombstone and a new subscription that asks for it is held with `workspace_slug_unavailable`.

An exact later status can prove the source had already confirmed before the deadline even when both immediate replies
were lost. If the route was disabled in the meantime, the worker records `confirmed_held` and an audit event under
`billing_source.founding_confirmation_reconciled`. Keep access disabled for manual reconciliation. The audit records the
original delivery. It authorizes neither a new execution nor a refund. Do not use registry recovery to turn it back on.
