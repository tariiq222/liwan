-- Preserve published revisions and existing subscriptions; only replace a sellable seed plan without a trial.
-- No-op when any published revision of that plan already carries a trial (available or superseded):
-- that means an operator managed the trial on purpose.
-- Match vendor availability changes' lock order and read revisions in a later statement with a fresh snapshot.
-- If the vendor has taken the plan off sale, there is no available revision to replace.
SELECT id FROM commercial_plans
WHERE id = '00000000-0000-4000-8000-0000000000b1'
FOR UPDATE;

CREATE TEMP TABLE liwan_seed_trial AS
  SELECT p.* FROM plan_revisions p
  WHERE p.plan_id = '00000000-0000-4000-8000-0000000000b1' AND p.status = 'published' AND p.available
  ORDER BY p.version DESC LIMIT 1;

CREATE TEMP TABLE liwan_seed_trial_map AS
  SELECT r.id AS old_id, gen_random_uuid() AS new_id FROM liwan_seed_trial r
  WHERE r.trial_days < 1
    AND NOT EXISTS (
      SELECT 1 FROM plan_revisions x
      WHERE x.plan_id = r.plan_id AND x.status = 'published' AND x.trial_days >= 1);

UPDATE plan_revisions SET available = false, edit_revision = edit_revision + 1
WHERE id IN (SELECT old_id FROM liwan_seed_trial_map);

-- The version comes from the plan's own allocator (the column and update the commercial lifecycle uses), never from
-- max(version)+1: a version an operator took as a draft and deleted must not be published again.
WITH allocated AS (
  UPDATE commercial_plans SET next_version = next_version + 1
  WHERE id = '00000000-0000-4000-8000-0000000000b1'
    AND EXISTS (SELECT 1 FROM liwan_seed_trial_map)
  RETURNING next_version - 1 AS version
)
INSERT INTO plan_revisions(
  id, plan_id, version, name, audience, audience_customer_id, status, available, term_months, currency,
  prices, platform_limits, included_bundle_revision_ids, optional_bundle_revision_ids,
  included_extra_branches, extra_branch_prices, extra_branches_limit,
  included_users, included_storage_mb, storage_step_mb, storage_step_threshold_mb, storage_large_step_mb,
  user_prices, storage_prices, policy_revision_id, trial_days, grace_days, auto_suspend, auto_renew_allowed,
  content_digest, validated_digest, published_at)
SELECT m.new_id, r.plan_id, a.version, r.name, r.audience, r.audience_customer_id,
       'published', true, r.term_months, r.currency,
       r.prices, r.platform_limits, r.included_bundle_revision_ids, r.optional_bundle_revision_ids,
       r.included_extra_branches, r.extra_branch_prices, r.extra_branches_limit,
       r.included_users, r.included_storage_mb, r.storage_step_mb, r.storage_step_threshold_mb, r.storage_large_step_mb,
       r.user_prices, r.storage_prices, r.policy_revision_id, 14, r.grace_days, r.auto_suspend, r.auto_renew_allowed,
       encode(sha256(convert_to('liwan-seed-trial-14:'||r.id::text,'UTF8')),'hex'),
       encode(sha256(convert_to('liwan-seed-trial-14:'||r.id::text,'UTF8')),'hex'), now()
FROM liwan_seed_trial r JOIN liwan_seed_trial_map m ON m.old_id = r.id CROSS JOIN allocated a;

INSERT INTO revision_references(revision_id,revision_kind,referenced_by_kind,referenced_by_id)
SELECT (jsonb_array_elements_text(r.included_bundle_revision_ids || r.optional_bundle_revision_ids))::uuid, 'bundle', 'plan', m.new_id::text
FROM liwan_seed_trial r JOIN liwan_seed_trial_map m ON m.old_id = r.id
ON CONFLICT DO NOTHING;

DROP TABLE liwan_seed_trial_map, liwan_seed_trial;
