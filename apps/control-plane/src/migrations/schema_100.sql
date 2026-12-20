-- What is billed and what is applied are records of their own and no longer point at plans and quotes.
--
-- `charges` holds what each order asks for, immutable. Every quote an order or a subscription revision names becomes a charge with the same id,
-- amounts and digest. Each subscription revision gains what the subscription runs and costs, so no reader needs the plan it was sold from; the ids of
-- the plan, bundles, terms and policy and `pricing` stay in it only for pricing the next renewal. A row that cannot be mapped stops the migration.
SET CONSTRAINTS ALL IMMEDIATE;

CREATE TABLE charges (
  id uuid PRIMARY KEY, customer_id uuid NOT NULL REFERENCES customers(id),
  payload jsonb NOT NULL, digest text NOT NULL CHECK(digest ~ '^[a-f0-9]{64}$'),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(id,customer_id)
);
CREATE TRIGGER charges_guard BEFORE UPDATE OR DELETE ON charges FOR EACH ROW EXECUTE FUNCTION commercial_immutable();

DO $$
DECLARE unmapped text;
BEGIN
  SELECT string_agg(format('%s %s (quote %s)', named.what, named.id, named.quote_id), ', ' ORDER BY named.what, named.id) INTO unmapped
    FROM (SELECT 'order' AS what,o.id,o.quote_id,o.customer_id FROM orders o
      UNION ALL SELECT 'subscription revision',r.id,r.quote_id,s.customer_id FROM subscription_revisions r JOIN subscriptions s ON s.id=r.subscription_id) named
    LEFT JOIN commercial_quotes q ON q.id=named.quote_id AND q.customer_id=named.customer_id::text
    WHERE q.id IS NULL;
  IF unmapped IS NOT NULL THEN RAISE EXCEPTION 'schema_100 stopped, nothing was changed. These name a quote that does not exist or is another customer''s: %', unmapped; END IF;
END $$;

-- A quote that owes nothing now has no lines to charge, even when it shows prices, as a trial's does.
INSERT INTO charges(id,customer_id,payload,digest,created_at)
SELECT q.id,q.customer_id::uuid,jsonb_build_object(
    'id',q.payload->'id','customer_id',q.payload->'customer_id','subscription_id',q.payload->'subscription_id',
    'expected_subscription_revision',q.payload->'expected_subscription_revision',
    'currency',q.payload#>'{due_now,currency}','exponent',q.payload#>'{due_now,exponent}',
    'lines',l.lines,'subtotal_minor',l.subtotal,'tax_minor',l.tax,'total_minor',q.payload#>'{due_now,minor}',
    'effective_date',q.payload->'effective_date',
    'period',jsonb_build_object('start',COALESCE(l.lines#>'{0,period_start}',q.payload->'effective_date'),'end',COALESCE(l.lines#>'{0,period_end}',q.payload->'next_renewal_at')),
    'recurring_total_minor',q.payload#>'{next_renewal,minor}','digest',q.payload->'digest'),q.digest,q.created_at
  FROM commercial_quotes q CROSS JOIN LATERAL (
    SELECT COALESCE(jsonb_agg(jsonb_build_object('key',line->'key','kind',line->'kind','description',line->'description','quantity',line->'quantity',
        'amount_minor',line#>'{amount,minor}','period_start',line->'period_start','period_end',line->'period_end','source_id',line->'source_revision_id')
        ||CASE WHEN line ? 'ai_topup' THEN jsonb_build_object('ai_topup',line->'ai_topup') ELSE '{}' END ORDER BY position),'[]') AS lines,
      COALESCE(sum((line#>>'{amount,minor}')::bigint) FILTER (WHERE line->>'kind'<>'tax'),0) AS subtotal,
      COALESCE(sum((line#>>'{amount,minor}')::bigint) FILTER (WHERE line->>'kind'='tax'),0) AS tax
    FROM jsonb_array_elements(q.payload->'lines') WITH ORDINALITY lines(line,position)
    WHERE line->>'timing'='now' AND q.payload#>>'{due_now,minor}'<>'0') l
  WHERE EXISTS (SELECT 1 FROM orders o WHERE o.quote_id=q.id) OR EXISTS (SELECT 1 FROM subscription_revisions r WHERE r.quote_id=q.id);

DO $$
DECLARE unmapped text;
BEGIN
  SELECT string_agg(c.id::text, ', ' ORDER BY c.id) INTO unmapped FROM charges c
    WHERE jsonb_path_exists(c.payload - 'subscription_id', '$.** ? (@ == null)') OR c.payload->>'digest'<>c.digest
      OR (c.payload->>'subtotal_minor')::bigint+(c.payload->>'tax_minor')::bigint<>(c.payload->>'total_minor')::bigint;
  IF unmapped IS NOT NULL THEN RAISE EXCEPTION 'schema_100 stopped, nothing was changed. These quotes miss an amount, a date or a digest, or their lines do not add up: %', unmapped; END IF;
  SELECT string_agg(c.id::text, ', ' ORDER BY c.id) INTO unmapped FROM charges c
    WHERE c.payload#>>'{period,end}'<c.payload#>>'{period,start}'
      OR EXISTS (SELECT 1 FROM jsonb_array_elements(c.payload->'lines') line WHERE line->>'period_end'<line->>'period_start');
  IF unmapped IS NOT NULL THEN RAISE EXCEPTION 'schema_100 stopped, nothing was changed. These quotes hold a period that ends before it starts: %', unmapped; END IF;
  SELECT string_agg(o.id::text, ', ' ORDER BY o.id) INTO unmapped FROM orders o JOIN charges c ON c.id=o.quote_id
    WHERE (c.payload->>'total_minor')::bigint<>o.due_now_minor OR c.payload->>'currency'<>o.currency OR (c.payload->>'exponent')::int<>o.exponent;
  IF unmapped IS NOT NULL THEN RAISE EXCEPTION 'schema_100 stopped, nothing was changed. These orders ask for another amount than their quote: %', unmapped; END IF;
END $$;

-- What each revision runs, worked out from what it was sold from.
CREATE TEMPORARY TABLE applied_configurations ON COMMIT DROP AS
SELECT r.id,r.snapshot,jsonb_build_object(
    'apps',b.apps,'limits',COALESCE(b.limits,'{}')||COALESCE(t.payload->'limits','{}'),
    'users',p.included_users+price.users,'storage_mb',p.included_storage_mb+price.storage_gb*1024,
    'currency',c.payload->'currency','exponent',c.payload->'exponent',
    'recurring_minor',price.base+price.bundles+price.branches*price.branch_unit+price.users*price.user_unit+price.storage_gb*price.storage_unit,
    'extra_branches_minor',price.branches*price.branch_unit,
    'trial_days',p.trial_days,'sold_as',jsonb_build_object('id',p.plan_id,'name',p.name)) AS configuration,
    (SELECT count(*) FROM jsonb_array_elements(r.snapshot->'bundle_revision_ids'))=b.found
      AND (r.snapshot->>'terms_revision_id' IS NULL OR t.id IS NOT NULL) AS complete
  FROM subscription_revisions r JOIN charges c ON c.id=r.quote_id
  LEFT JOIN plan_revisions p ON p.id::text=r.snapshot->>'plan_revision_id'
  LEFT JOIN customer_terms_revisions t ON t.id::text=r.snapshot->>'terms_revision_id'
  -- An older revision was priced before users and storage were sold, so it bought none.
  CROSS JOIN LATERAL (SELECT (r.snapshot#>>'{pricing,base_minor}')::bigint AS base,
      (SELECT COALESCE(sum(value::bigint),0) FROM jsonb_each_text(r.snapshot#>'{pricing,bundle_minor}')) AS bundles,
      COALESCE((r.snapshot#>>'{pricing,paid_extra_branches}')::bigint,0) AS branches,COALESCE((r.snapshot#>>'{pricing,branch_unit_minor}')::bigint,0) AS branch_unit,
      COALESCE((r.snapshot#>>'{pricing,paid_users}')::bigint,0) AS users,COALESCE((r.snapshot#>>'{pricing,user_unit_minor}')::bigint,0) AS user_unit,
      COALESCE((r.snapshot#>>'{pricing,paid_storage_gb}')::bigint,0) AS storage_gb,COALESCE((r.snapshot#>>'{pricing,storage_unit_minor}')::bigint,0) AS storage_unit) price
  CROSS JOIN LATERAL (SELECT count(DISTINCT br.id) AS found,
      COALESCE(jsonb_agg(DISTINCT selection->>'app_id' COLLATE "C" ORDER BY selection->>'app_id' COLLATE "C") FILTER (WHERE selection IS NOT NULL),'[]') AS apps,
      (SELECT jsonb_object_agg(key,value) FROM bundle_revisions lb CROSS JOIN jsonb_each(lb.domain_limits) WHERE r.snapshot->'bundle_revision_ids' ? lb.id::text) AS limits
    FROM bundle_revisions br LEFT JOIN LATERAL jsonb_array_elements(br.selections) selection ON true
    WHERE r.snapshot->'bundle_revision_ids' ? br.id::text) b;

DO $$
DECLARE unmapped text;
BEGIN
  SELECT string_agg(format('%s (subscription %s)', r.id, r.subscription_id), ', ' ORDER BY r.id) INTO unmapped
    FROM subscription_revisions r JOIN applied_configurations a ON a.id=r.id
    WHERE a.complete IS NOT TRUE OR jsonb_path_exists(a.configuration - 'limits', '$.** ? (@ == null)')
      OR NOT a.snapshot ?& ARRAY['entitlement','extra_branch_count','included_extra_branches','cadence','period_start','period_end','term_start','term_end'];
  IF unmapped IS NOT NULL THEN RAISE EXCEPTION 'schema_100 stopped, nothing was changed. These subscription revisions miss their plan, a bundle, their terms, their price or a date: %', unmapped; END IF;
END $$;

ALTER TABLE subscription_revisions DISABLE TRIGGER subscription_revisions_guard;
UPDATE subscription_revisions r SET snapshot=(r.snapshot - 'quote_id')||a.configuration FROM applied_configurations a WHERE a.id=r.id;
ALTER TABLE subscription_revisions ENABLE TRIGGER subscription_revisions_guard;

-- The charge is the column's alone: the snapshot no longer repeats it.
ALTER TABLE subscription_revisions RENAME COLUMN quote_id TO charge_id;
ALTER TABLE subscription_revisions ADD CONSTRAINT subscription_revisions_charge_id_fkey FOREIGN KEY(charge_id) REFERENCES charges(id);
ALTER TABLE orders RENAME COLUMN quote_id TO charge_id;
ALTER TABLE orders ADD CONSTRAINT orders_charge_id_fkey FOREIGN KEY(charge_id,customer_id) REFERENCES charges(id,customer_id);
ALTER INDEX orders_original_quote RENAME TO orders_original_charge;
ALTER INDEX orders_quote RENAME TO orders_charge;
CREATE OR REPLACE FUNCTION order_payment_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.payment_state='paid' AND NEW.payment_state='awaiting_payment' THEN RAISE EXCEPTION 'order_payment_regression'; END IF;
  IF NEW.payment_state<>OLD.payment_state AND (OLD.payment_state='reversed' OR (NEW.payment_state='reversed' AND OLD.payment_state<>'paid')) THEN
    RAISE EXCEPTION 'order_reversal_invalid';
  END IF;
  IF NEW.id<>OLD.id OR NEW.customer_id<>OLD.customer_id OR NEW.charge_id<>OLD.charge_id
    OR NEW.target_revision_id<>OLD.target_revision_id OR NEW.due_now_minor<>OLD.due_now_minor
    OR NEW.idempotency_key<>OLD.idempotency_key OR NEW.request_digest<>OLD.request_digest
    OR NEW.replaces_order_id IS DISTINCT FROM OLD.replaces_order_id THEN
    RAISE EXCEPTION 'order_identity_immutable';
  END IF;
  RETURN NEW;
END $$;

-- An order for an AI balance alone says so. Until now it was told by targeting the configuration already applied.
ALTER TABLE orders DROP CONSTRAINT orders_kind_check,
  ADD CONSTRAINT orders_kind_check CHECK(kind IN ('new','change','renewal','branch_add','branch_archive','branch_restore','ai_topup'));
UPDATE orders SET kind='ai_topup' WHERE kind<>'renewal' AND target_revision_id=expected_applied_revision_id;

-- A branch change is ordered directly: nothing is quoted, so nothing is kept between a quote and its order.
DROP TABLE branch_quote_requests;
