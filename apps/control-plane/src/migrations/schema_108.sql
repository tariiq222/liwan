-- Founding: a live subscription of the Liwan instance creates its customer's workspace by itself, once (src/billing-source). Off until the
-- worker is configured for it. The runtime grants on these tables cover their new columns.

-- `founding_mode`: may this subscription create a workspace? 'by_hand': never, the team binds it. 'auto': stored while founding was on.
-- 'confirmed': the team allowed it. Every row that exists now, and every writer that does not name a mode, is 'by_hand'.
-- `erased_at`: the personal values of the snapshot were replaced when the workspace was deleted; later snapshots are stored the same way.
ALTER TABLE billing_source_subscriptions
  ADD COLUMN founding_mode text NOT NULL DEFAULT 'by_hand' CHECK (founding_mode IN ('by_hand','auto','confirmed')),
  ADD COLUMN erased_at timestamptz;
ALTER TABLE billing_source_subscriptions DROP CONSTRAINT billing_source_subscriptions_hold_check;
ALTER TABLE billing_source_subscriptions ADD CONSTRAINT billing_source_subscriptions_hold_check CHECK (hold IN ('unbound','other_source','unmapped_code',
  'compile_refused','awaiting_pull','awaiting_status_push','delivery_in_flight','delivery_failed','tenant_unavailable','founding','founding_held','founding_failed'));

-- `founding`: what the build writes into the new workspace, frozen when it is reserved. It holds the customer's data: never logged, and gone
-- in the update that activates the workspace. Its digest stays. An update that forgets to clear it, or clears it too early, is refused.
ALTER TABLE shared_onboardings
  ADD COLUMN founding jsonb CHECK (jsonb_typeof(founding)='object'),
  ADD COLUMN founding_sha256 text CHECK (founding_sha256 ~ '^[a-f0-9]{64}$'),
  ADD CONSTRAINT shared_onboardings_founding_kept CHECK ((founding IS NOT NULL) = (founding_sha256 IS NOT NULL AND stage <> 'active'));

-- Since when the worker founds workspaces; NULL while founding is off. A subscription first stored while it is set gets the mode 'auto'.
ALTER TABLE control_plane_state ADD COLUMN founding_enabled_since timestamptz;

ALTER TABLE billing_source_issues DROP CONSTRAINT billing_source_issues_kind_check;
ALTER TABLE billing_source_issues ADD CONSTRAINT billing_source_issues_kind_check CHECK (kind IN ('unmapped_code','subscription_held','pull_failing',
  'pull_item_invalid','writeback_failing','credit_held','credit_refused','revision_conflict','revision_regressed','ended_reopen_refused',
  'activation_lapsed','delivery_failed','coverage_unknown','event_gap','invoice_conflict','founding_held','founding_failed','founding_skipped',
  'founding_changed'));
