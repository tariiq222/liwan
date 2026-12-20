-- How an unpaid account is treated is one vendor setting, no longer a property of each plan revision.
--
-- The three values come from the public plan revision on sale (the newest, when there are several), else from the newest one published, else they
-- are the seed's (7 days, suspend, automatic renewal allowed).
ALTER TABLE billing_settings
  ADD COLUMN grace_days integer NOT NULL DEFAULT 7 CHECK(grace_days BETWEEN 0 AND 3650),
  ADD COLUMN auto_suspend boolean NOT NULL DEFAULT true,
  ADD COLUMN auto_renew_allowed boolean NOT NULL DEFAULT true;

-- One setting cannot keep two behaviours. A revision a subscription runs or is moving to, or one still on sale, must already behave as the setting will.
DO $$
DECLARE followed plan_revisions; differing text;
BEGIN
  SELECT * INTO followed FROM plan_revisions WHERE status='published' AND audience_customer_id IS NULL
    ORDER BY available DESC,published_at DESC NULLS LAST,version DESC,id LIMIT 1;
  IF FOUND THEN
    UPDATE billing_settings SET grace_days=followed.grace_days,auto_suspend=followed.auto_suspend,auto_renew_allowed=followed.auto_renew_allowed WHERE singleton;
  END IF;
  SELECT string_agg(format('%s (grace_days %s, auto_suspend %s, auto_renew_allowed %s)',p.id,p.grace_days,p.auto_suspend,p.auto_renew_allowed),', ' ORDER BY p.id) INTO differing
    FROM plan_revisions p CROSS JOIN billing_settings b
    WHERE (p.grace_days,p.auto_suspend,p.auto_renew_allowed) IS DISTINCT FROM (b.grace_days,b.auto_suspend,b.auto_renew_allowed)
      AND (p.available OR EXISTS (SELECT 1 FROM subscriptions s JOIN subscription_revisions r ON r.id IN (s.applied_revision_id,s.target_revision_id)
        WHERE s.state<>'cancelled' AND r.snapshot->>'plan_revision_id'=p.id::text));
  IF differing IS NOT NULL THEN
    RAISE EXCEPTION 'schema_099 stopped, nothing was changed. The billing settings would follow %. These revisions, on sale or run by a customer, differ: %. Bring them to the values followed in the release that runs now, by the steps in section 4.5 of docs/operations/saas-commercial-runbook.md, then migrate again.',
      (SELECT format('%s (grace_days %s, auto_suspend %s, auto_renew_allowed %s)',CASE WHEN followed.id IS NULL THEN 'the built-in values' ELSE 'plan revision '||followed.id END,
        b.grace_days,b.auto_suspend,b.auto_renew_allowed) FROM billing_settings b), differing;
  END IF;
END $$;

ALTER TABLE plan_revisions DROP COLUMN grace_days, DROP COLUMN auto_suspend, DROP COLUMN auto_renew_allowed;
