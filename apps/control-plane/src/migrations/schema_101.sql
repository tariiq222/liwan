-- A customer is sold an agreement, one record of its own, instead of a plan, its add-ons, its terms and a quote.
--
-- Every subscription revision becomes one agreement with the capacity, the amount and the dates it already has, and the entitlement, its digest and every
-- invoice stay as they are. A revision that cannot be mapped stops the migration, which then changes nothing.
SET CONSTRAINTS ALL IMMEDIATE;

-- `issue_key` is the idempotency key of the issue. `digest` is of the terms, and an approval covers them only while `approved_digest` equals it.
-- A conversion keeps what was sold before: it may hold no application, and its storage need not be whole gigabytes.
CREATE TABLE agreements (
  id uuid PRIMARY KEY, customer_id uuid NOT NULL REFERENCES customers(id), version integer NOT NULL CHECK(version>=1),
  origin text NOT NULL CHECK(origin IN ('deal','conversion')), seller_account_id bigint REFERENCES vendor_accounts(id),
  status text NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','issued','active','superseded','withdrawn','ended')),
  edit_revision integer NOT NULL DEFAULT 1 CHECK(edit_revision>=1), digest text NOT NULL CHECK(digest ~ '^[a-f0-9]{64}$'),
  issued_at timestamptz, issue_key uuid,
  approver_account_id bigint REFERENCES vendor_accounts(id), approved_at timestamptz, approved_digest text,
  catalog_release_id uuid NOT NULL REFERENCES catalog_releases(id),
  users integer NOT NULL CHECK(users>=1), storage_mb integer NOT NULL CHECK(storage_mb>=0),
  extra_branches integer NOT NULL CHECK(extra_branches>=0), ai_allowance_units bigint CHECK(ai_allowance_units>=0),
  trial_days integer NOT NULL CHECK(trial_days>=0),
  cadence_unit text NOT NULL CHECK(cadence_unit IN ('month','year')), cadence_count integer NOT NULL CHECK(cadence_count>=1),
  term_months integer CHECK(term_months BETWEEN 1 AND 120), end_date date,
  recurring_minor bigint NOT NULL CHECK(recurring_minor>=0), setup_fee_minor bigint NOT NULL CHECK(setup_fee_minor>=0),
  currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'), exponent integer NOT NULL CHECK(exponent BETWEEN 0 AND 4),
  starts text NOT NULL CHECK(starts IN ('now','renewal')), created_at timestamptz NOT NULL DEFAULT now(),
  terms_at timestamptz NOT NULL DEFAULT now(), returned_by_account_id bigint REFERENCES vendor_accounts(id), returned_at timestamptz,
  return_reason text CHECK(length(return_reason) BETWEEN 3 AND 1000),
  UNIQUE(customer_id,version), UNIQUE(customer_id,issue_key),
  CHECK((origin='conversion')=(seller_account_id IS NULL)), CHECK((term_months IS NULL)<>(end_date IS NULL)),
  -- A draft sales gave up is withdrawn without ever having been issued.
  CHECK(CASE status WHEN 'draft' THEN issued_at IS NULL WHEN 'withdrawn' THEN true ELSE issued_at IS NOT NULL END),
  CHECK(origin='conversion' OR (issued_at IS NULL)=(issue_key IS NULL)),
  CHECK(num_nonnulls(returned_by_account_id,returned_at,return_reason) IN (0,3)), CHECK(returned_at IS NULL OR status='draft'),
  CHECK(num_nonnulls(approver_account_id,approved_at,approved_digest) IN (0,3)),
  CHECK(origin='conversion' OR (storage_mb>=1024 AND storage_mb%1024=0 AND extra_branches<=1000 AND trial_days<=90))
);
CREATE UNIQUE INDEX agreements_open ON agreements(customer_id) WHERE status IN ('draft','issued');
CREATE UNIQUE INDEX agreements_active ON agreements(customer_id) WHERE status='active';
CREATE TABLE agreement_applications (
  agreement_id uuid NOT NULL REFERENCES agreements(id), app_id text NOT NULL CHECK(app_id ~ '^[a-z][a-z0-9_]*$'),
  PRIMARY KEY(agreement_id,app_id)
);

-- What sales is guided by. It starts empty: until the owner sets prices, every deal needs the owner's approval.
CREATE TABLE guide_prices (
  item text NOT NULL CHECK(item ~ '^(app:[a-z][a-z0-9_]*|user|storage_gb|branch)$'), unit text NOT NULL CHECK(unit IN ('month','year')),
  guide_minor bigint NOT NULL, floor_minor bigint NOT NULL CHECK(floor_minor>=0), included integer NOT NULL CHECK(included>=0),
  currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'), exponent integer NOT NULL CHECK(exponent BETWEEN 0 AND 4),
  PRIMARY KEY(item,unit), CHECK(guide_minor>=floor_minor), CHECK(included=0 OR item NOT LIKE 'app:%')
);

ALTER TABLE subscription_revisions ADD COLUMN agreement_id uuid REFERENCES agreements(id);

-- What each revision agreed. One whose branch change or catalog release is still to be delivered has the agreement already applied, as a new one does, unless the
-- branch it waits for raised the amount: that is an agreement of its own, which its delivery applies.
-- The amount is the last one billed for the same purchase, since a renewal could bill a newer published price than the revision holds.
CREATE TEMPORARY TABLE converted_agreements ON COMMIT DROP AS
WITH revisions AS (SELECT r.id AS revision_id,r.revision,r.created_at,s.id AS subscription_id,s.customer_id,gen_random_uuid() AS agreement_id,
    CASE WHEN r.id=s.applied_revision_id THEN CASE s.state WHEN 'cancelled' THEN 'ended' ELSE 'active' END
      WHEN r.id=s.target_revision_id THEN 'issued' WHEN delivered.yes THEN 'superseded' ELSE 'withdrawn' END AS status,
    CASE WHEN s.applied_revision_id IS NOT NULL AND r.id<>s.applied_revision_id AND NOT delivered.yes AND EXISTS (SELECT 1 FROM orders o WHERE o.target_revision_id=r.id
      AND (o.kind LIKE 'branch\_%' OR o.idempotency_key LIKE 'catalog-release:%')) THEN s.applied_revision_id END AS placed_under_id,
    CASE WHEN jsonb_typeof(r.snapshot->'apps')='array' THEN r.snapshot->'apps' END AS apps,
    release.id AS catalog_release_id,(r.snapshot->>'users')::int AS users,(r.snapshot->>'storage_mb')::int AS storage_mb,
    GREATEST((r.snapshot->>'extra_branch_count')::int,(r.snapshot->>'included_extra_branches')::int) AS extra_branches,(r.snapshot->>'trial_days')::int AS trial_days,
    r.snapshot#>>'{cadence,unit}' AS cadence_unit,(r.snapshot#>>'{cadence,count}')::int AS cadence_count,(r.snapshot->>'term_end')::date AS end_date,
    COALESCE(billed.subtotal_minor,(r.snapshot->>'recurring_minor')::bigint) AS recurring_minor,
    COALESCE(billed.currency,r.snapshot->>'currency')=r.snapshot->>'currency' AS one_currency,
    r.snapshot->>'currency' AS currency,(r.snapshot->>'exponent')::int AS exponent
  FROM subscription_revisions r JOIN subscriptions s ON s.id=r.subscription_id
  LEFT JOIN catalog_releases release ON release.id::text=r.snapshot#>>'{entitlement,catalog_release_id}'
  CROSS JOIN LATERAL (SELECT EXISTS (SELECT 1 FROM orders o WHERE o.target_revision_id=r.id AND o.kind<>'renewal' AND o.fulfillment_state='applied') AS yes) delivered
  LEFT JOIN LATERAL (SELECT (c.payload->>'subtotal_minor')::bigint AS subtotal_minor,c.payload->>'currency' AS currency
    FROM renewals n JOIN orders o ON o.id=n.order_id JOIN charges c ON c.id=o.charge_id JOIN subscription_revisions b ON b.id=o.target_revision_id
    WHERE n.subscription_id=s.id AND n.status<>'superseded' AND b.revision<=r.revision
      AND NOT EXISTS (SELECT 1 FROM subscription_revisions v JOIN orders p ON p.target_revision_id=v.id WHERE v.subscription_id=s.id AND v.revision>b.revision AND v.revision<=r.revision
        AND (p.kind IN ('new','change') AND p.idempotency_key NOT LIKE 'catalog-release:%' OR p.kind IN ('branch_add','branch_restore') AND p.due_now_minor>0) AND (v.id=r.id OR p.fulfillment_state='applied'))
    ORDER BY n.period_start DESC,n.created_at DESC LIMIT 1) billed ON true)
SELECT r.*,applied.revision_id AS shares_revision_id FROM revisions r LEFT JOIN revisions applied ON applied.revision_id=r.placed_under_id AND applied.recurring_minor=r.recurring_minor;

DO $$
DECLARE unmapped text;
BEGIN
  SELECT string_agg(format('%s (subscription %s)', revision_id, subscription_id), ', ' ORDER BY subscription_id, revision) INTO unmapped FROM converted_agreements a
    WHERE num_nulls(apps,catalog_release_id,users,storage_mb,extra_branches,trial_days,cadence_unit,cadence_count,end_date,recurring_minor,currency,exponent)>0
      OR users<1 OR one_currency IS NOT TRUE OR cadence_unit NOT IN ('month','year') OR cadence_count<1;
  IF unmapped IS NOT NULL THEN RAISE EXCEPTION 'schema_101 stopped, nothing was changed. These subscription revisions miss their applications, capacity, release, price or a date: %', unmapped; END IF;
END $$;

-- The plans, their add-ons, the customers' terms and the quotes are dropped at the end, so what only they hold stops the migration: another price than the
-- subscription's, another amount than the charge, or a promise to one customer that their subscription does not have. A quote nobody ordered promises nothing.
-- A subscription sold with VAT stops it as well: an agreement renews without.
DO $$
DECLARE held text;
BEGIN
  SELECT string_agg(format('%s %s: %s', what, id, why), '; ' ORDER BY what, id) INTO held FROM (
    SELECT 'subscription revision' AS what,r.id,'its price parts do not add up to its recurring amount' AS why FROM subscription_revisions r WHERE r.snapshot ? 'pricing'
      AND (r.snapshot->>'recurring_minor')::bigint IS DISTINCT FROM (r.snapshot#>>'{pricing,base_minor}')::bigint
        +(SELECT COALESCE(sum(value::bigint),0) FROM jsonb_each_text(r.snapshot#>'{pricing,bundle_minor}'))
        +COALESCE((r.snapshot#>>'{pricing,paid_extra_branches}')::bigint*(r.snapshot#>>'{pricing,branch_unit_minor}')::bigint,0)
        +COALESCE((r.snapshot#>>'{pricing,paid_users}')::bigint*(r.snapshot#>>'{pricing,user_unit_minor}')::bigint,0)
        +COALESCE((r.snapshot#>>'{pricing,paid_storage_gb}')::bigint*(r.snapshot#>>'{pricing,storage_unit_minor}')::bigint,0)
    UNION ALL SELECT 'quote',q.id,'its charge asks for something else' FROM commercial_quotes q JOIN charges c ON c.id=q.id
      WHERE q.digest<>c.digest OR q.payload#>'{due_now,minor}'<>c.payload->'total_minor' OR q.payload#>'{next_renewal,minor}'<>c.payload->'recurring_total_minor'
    UNION ALL SELECT 'customer terms',t.id,'the audit log does not hold them' FROM customer_terms_revisions t
      WHERE NOT EXISTS (SELECT 1 FROM audit_events e WHERE e.action='customer_terms.created' AND e.metadata->>'terms_revision_id'=t.id::text)
    UNION ALL SELECT 'customer terms',t.id,'the customer''s subscription was not sold with them; sell them, or record terms with a reason only' FROM
      (SELECT DISTINCT ON (customer_id) id,customer_id,payload-ARRAY['id','customer_id','reason'] AS agreed FROM customer_terms_revisions ORDER BY customer_id,created_at DESC,id DESC) t
      WHERE t.agreed NOT IN ('{}','{"limits":{}}') AND NOT EXISTS (SELECT 1 FROM subscriptions s JOIN subscription_revisions r ON r.id IN (s.applied_revision_id,s.target_revision_id)
        JOIN customer_terms_revisions sold ON sold.id::text=r.snapshot->>'terms_revision_id' WHERE s.customer_id=t.customer_id AND sold.payload-ARRAY['id','customer_id','reason']=t.agreed)
    UNION ALL SELECT 'subscription revision',r.id,'it was sold with VAT, which its next renewal would leave out; move the customer to a plan without VAT' FROM subscriptions s
      JOIN subscription_revisions r ON r.id IN (s.applied_revision_id,s.target_revision_id) JOIN pricing_policy_revisions p ON p.id::text=r.snapshot->>'policy_revision_id'
      WHERE s.state<>'cancelled' AND p.tax_rate_bps>0
    UNION ALL SELECT 'plan revision',p.id,'it is on sale to one customer who never bought it; withdraw it' FROM plan_revisions p WHERE p.available AND p.audience_customer_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM subscription_revisions r WHERE r.snapshot->>'plan_revision_id'=p.id::text)
    UNION ALL SELECT 'bundle revision',b.id,'it is on sale to one customer who never bought it; withdraw it' FROM bundle_revisions b WHERE b.available AND b.audience_customer_id IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM subscription_revisions r WHERE r.snapshot->'bundle_revision_ids' ? b.id::text)) h;
  IF held IS NOT NULL THEN RAISE EXCEPTION 'schema_101 stopped, nothing was changed. These hold what no agreement, charge or audit row does; settle them in the release that runs now, then migrate again: %', held; END IF;
END $$;

INSERT INTO agreements(id,customer_id,version,origin,status,digest,issued_at,catalog_release_id,users,storage_mb,extra_branches,trial_days,cadence_unit,cadence_count,end_date,
    recurring_minor,setup_fee_minor,currency,exponent,starts,created_at,terms_at)
  SELECT agreement_id,customer_id,row_number() OVER (PARTITION BY customer_id ORDER BY revision),'conversion',status,
    encode(sha256(convert_to(jsonb_build_array(apps,catalog_release_id,users,storage_mb,extra_branches,trial_days,cadence_unit,cadence_count,end_date,recurring_minor,currency,exponent)::text,'UTF8')),'hex'),
    created_at,catalog_release_id,users,storage_mb,extra_branches,trial_days,cadence_unit,cadence_count,end_date,recurring_minor,0,currency,exponent,'now',created_at,created_at
  FROM converted_agreements WHERE shares_revision_id IS NULL;
INSERT INTO agreement_applications(agreement_id,app_id)
  SELECT a.agreement_id,app.id FROM converted_agreements a CROSS JOIN LATERAL jsonb_array_elements_text(a.apps) app(id) WHERE a.shares_revision_id IS NULL;

-- The applied revision shows the amount its agreement bills, and none says any more what it was sold from.
ALTER TABLE subscription_revisions DISABLE TRIGGER subscription_revisions_guard;
UPDATE subscription_revisions r SET agreement_id=owner.agreement_id,
    snapshot=(CASE WHEN a.status='active' THEN jsonb_set(r.snapshot,'{recurring_minor}',to_jsonb(a.recurring_minor)) ELSE r.snapshot END)
      - ARRAY['plan_revision_id','bundle_revision_ids','terms_revision_id','policy_revision_id','pricing','sold_as']
  FROM converted_agreements a JOIN converted_agreements owner ON owner.revision_id=COALESCE(a.shares_revision_id,a.revision_id) WHERE a.revision_id=r.id;
ALTER TABLE subscription_revisions ENABLE TRIGGER subscription_revisions_guard;
ALTER TABLE subscription_revisions ALTER COLUMN agreement_id SET NOT NULL;
CREATE INDEX subscription_revisions_agreement ON subscription_revisions(agreement_id);

-- When a renewal first found no usage sample to start its scheduled agreement with. Like the failure beside it, it demands no revision of its own.
ALTER TABLE subscriptions ADD COLUMN usage_awaited_since timestamptz;
CREATE OR REPLACE FUNCTION subscription_revision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE unversioned text[] := ARRAY['revision','tenant_status_pushed','tenant_suspension_reason_pushed','tenant_status_failures','tenant_status_next_at','tenant_status_pending_since',
  'billing_blocked_at','renewal_failure','renewal_failed_at','usage_awaited_since','left_service_at'];
BEGIN
  IF NEW.id<>OLD.id OR NEW.customer_id<>OLD.customer_id THEN RAISE EXCEPTION 'subscription_identity_immutable'; END IF;
  IF to_jsonb(NEW)-unversioned IS DISTINCT FROM to_jsonb(OLD)-unversioned THEN
    IF NEW.revision<>OLD.revision+1 THEN RAISE EXCEPTION 'subscription_revision_conflict'; END IF;
  ELSIF NEW.revision<>OLD.revision THEN RAISE EXCEPTION 'subscription_revision_conflict';
  END IF;
  RETURN NEW;
END $$;

-- Once issued only the state moves, and only forward, except that a trial reopened after its end runs again. A draft keeps whose it is.
CREATE FUNCTION agreement_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='DELETE' THEN RAISE EXCEPTION 'agreement_immutable'; END IF;
  IF (NEW.id,NEW.customer_id,NEW.version,NEW.origin,NEW.seller_account_id,NEW.created_at) IS DISTINCT FROM (OLD.id,OLD.customer_id,OLD.version,OLD.origin,OLD.seller_account_id,OLD.created_at)
    OR (OLD.status<>'draft' AND to_jsonb(NEW)-'status'<>to_jsonb(OLD)-'status') THEN RAISE EXCEPTION 'agreement_immutable'; END IF;
  IF NEW.status<>OLD.status AND (OLD.status,NEW.status) NOT IN (('draft','issued'),('draft','withdrawn'),('issued','active'),('issued','withdrawn'),('active','superseded'),('active','ended'),('ended','active')) THEN
    RAISE EXCEPTION 'agreement_transition_invalid';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER agreements_guard BEFORE UPDATE OR DELETE ON agreements FOR EACH ROW EXECUTE FUNCTION agreement_guard();
CREATE FUNCTION agreement_applications_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='UPDATE' OR (SELECT status FROM agreements WHERE id=COALESCE(NEW.agreement_id,OLD.agreement_id))<>'draft' THEN RAISE EXCEPTION 'agreement_immutable'; END IF;
  RETURN COALESCE(NEW,OLD);
END $$;
CREATE TRIGGER agreement_applications_guard BEFORE INSERT OR UPDATE OR DELETE ON agreement_applications FOR EACH ROW EXECUTE FUNCTION agreement_applications_guard();

ALTER TABLE audit_events DROP CONSTRAINT audit_events_step_check,
  ADD CONSTRAINT audit_events_step_check CHECK(step IN ('receipt.uploaded','transfer.recorded','transfer.approved','transfer.rejected','transfer.claim_dismissed',
    'payment.bank_transfer_received','invoice.replaced','invoice.voided','subscription.suspended','subscription.resumed','subscription.ended','trial.extended','trial.reopened',
    'agreement.created','agreement.approved','agreement.returned','agreement.discarded','agreement.issued','agreement.withdrawn','agreement.activated','agreement.scheduled','agreement.deferred','agreement.ended'));

-- The setup fee and the trial are agreed with each customer, so neither is a setting or a mark on the customer any more.
ALTER TABLE billing_settings DROP COLUMN onboarding_fee_minor, DROP COLUMN onboarding_currency, DROP COLUMN onboarding_exponent;
ALTER TABLE customers DROP COLUMN trial_used_at;

-- Nothing reads what was sold before agreements. Its audit rows stay.
DROP TABLE commercial_quotes, customer_terms_revisions, revision_references, plan_revisions, commercial_plans, bundle_revisions, commercial_bundles, pricing_policy_revisions;
DROP FUNCTION protect_commercial_quote(), protect_commercial_revision(), protect_pricing_policy(), commercial_users_limit_admits_admin(jsonb);
