import type { Pool } from 'pg'
import { riyadhDate, trialEndPreviewSchema, type TrialEndPreview } from '@liwan/commercial-contracts'
import { pricingOf } from './quote-sources.js'
import { keptAtTrialEnd } from './free-base.js'
import { getUsage } from './usage.js'
import { CommercialHttpError } from './lifecycle.js'
import { pinnedPolicyIssue } from './policies.js'

const MB = 1024 * 1024

export async function trialEndPreview(pool: Pool, customerId: string, now = new Date()): Promise<TrialEndPreview> {
  const row = (await pool.query(`SELECT s.*,l.state AS lock_state,l.trial_ended_at AS lock_trial_ended_at,l.period_start::text AS lock_start,
      l.next_attempt_at,l.cause AS lock_cause,l.kept,l.order_id,
      r.snapshot,old.snapshot AS before_lock
    FROM subscriptions s JOIN subscription_revisions r ON r.id=s.applied_revision_id
    LEFT JOIN free_base_locks l ON l.subscription_id=s.id AND l.state<>'superseded'
    LEFT JOIN subscription_revisions old ON old.id=l.pre_lock_revision_id WHERE s.customer_id=$1`, [customerId])).rows[0]
  // The preview describes a trial's end. A cancellation drop is not one, even for a customer who once had a trial: it has no preview.
  if (row?.lock_cause === 'cancelled') throw new CommercialHttpError('trial_not_active', 404)
  const cutoff = row?.lock_trial_ended_at ?? row?.trial_ended_at ?? row?.trial_ends_at
  if (!cutoff) throw new CommercialHttpError('trial_not_active', 404)
  const settled = row.lock_state === 'done' || row.trial_outcome === 'converted'
  const status = settled ? 'settled' : row.lock_state ? 'lock_pending' : new Date(cutoff) <= now ? 'trial_ending' : 'trialing'
  const start = row.lock_start ?? riyadhDate(cutoff)
  // A refund lock replaces the configuration applied when the refund was recorded, and keeps what is still paid now.
  const refund = row.lock_cause === 'refund'
  const snapshot = refund ? row.snapshot : row.before_lock ?? row.snapshot
  const lock = await keptAtTrialEnd(pool, { subscription: row, snapshot, cutoff: refund ? now : cutoff, start, forceEmpty: row.lock_cause === 'first_invoice_unpaid' })
  const convertedApplied = row.trial_outcome === 'converted' && row.trial_ends_at === null
  let kept = row.kept?.kept ?? lock.ledger.kept
  let limits = { users: lock.quote.requested_users, storage_mb: lock.quote.requested_storage_mb, extra_branches: lock.quote.requested_extra_branches }
  if (convertedApplied) {
    const pricing = await pricingOf(pool, snapshot)
    const plan = (await pool.query('SELECT included_bundle_revision_ids FROM plan_revisions WHERE id=$1', [snapshot.plan_revision_id])).rows[0]
    kept = { bundle_revision_ids: snapshot.bundle_revision_ids.filter((id: string) => !plan.included_bundle_revision_ids.includes(id)),
      paid_users: pricing.paid_users, paid_storage_gb: pricing.paid_storage_gb, paid_extra_branches: pricing.paid_extra_branches }
    limits = { users: Number(snapshot.entitlement.features['users.limit']), storage_mb: Number(snapshot.entitlement.features['storage.limit_mb']),
      extra_branches: Number(snapshot.included_extra_branches) + pricing.paid_extra_branches }
  }
  const usage = await getUsage(pool, { tenant_id: row.tenant_id, now, limits: {
    'users.limit': limits.users, 'storage.limit_mb': limits.storage_mb,
  } })
  const firstOrder = settled ? (await pool.query(`SELECT q.payload FROM renewals rr JOIN orders o ON o.id=rr.order_id
    JOIN commercial_quotes q ON q.id=o.quote_id WHERE rr.subscription_id=$1 AND rr.period_start=$2 AND rr.kind='renewal'
      AND rr.status<>'superseded' AND NOT o.cancelled`,
  [row.id, start])).rows[0]?.payload : null
  const users = usage.metrics.find(metric => metric.key === 'users.limit')?.used
  const available = usage.freshness === 'fresh'
  const sample = available ? (await pool.query(`SELECT excess,metrics->'attachment_bytes' AS storage_bytes,
      metrics->'over_limit_storage_bytes' AS over_limit_storage_bytes FROM usage_snapshots
    WHERE tenant_id=$1 AND observed_at=$2 ORDER BY id DESC LIMIT 1`, [row.tenant_id, usage.observed_at])).rows[0] : null
  const storageBytes = typeof sample?.storage_bytes === 'number' ? sample.storage_bytes : null
  const overLimit = typeof sample?.over_limit_storage_bytes === 'number' ? sample.over_limit_storage_bytes : null
  const observed = sample?.excess
  // Observed usage is the full-access count. Seats already read-only also consume a position in the preview.
  const totalUsers = users == null ? null : users + Number(observed?.['users.limit'] ?? 0)
  const invoice = row.trial_outcome === 'converted' ? firstOrder : firstOrder ?? lock.quote
  return trialEndPreviewSchema.parse({
    status, trial_ends_at: new Date(cutoff).toISOString(), outcome: settled ? row.trial_outcome : null,
    kept, locked_bundle_revision_ids: convertedApplied ? [] : snapshot.bundle_revision_ids.filter((id: string) => !lock.quote.bundle_revision_ids.includes(id)),
    limits,
    excess: {
      users: available && totalUsers != null ? Math.max(0, totalUsers - limits.users) : null,
      storage_bytes: row.lock_state === 'done' || convertedApplied ? overLimit
        : storageBytes == null ? null : Math.max(0, storageBytes - limits.storage_mb * MB),
      extra_branches: Math.max(0, lock.liveBranches - limits.extra_branches),
      sampled_at: usage.observed_at, source: available ? 'usage_snapshot' : 'unavailable', item_details: 'unavailable',
    },
    first_invoice: invoice?.due_now.minor ? invoice : null,
    // The full chosen configuration at its own cadence, taxes included, whatever the trial keeps or the lock drops.
    // No price is shown for a policy the control plane cannot invoice: converting to it is refused.
    price_after_trial: lock.chosen.next_renewal.minor && !(await pinnedPolicyIssue(pool, snapshot.policy_revision_id)) ? lock.chosen.next_renewal : null,
    next_attempt_at: !settled && row.next_attempt_at ? new Date(row.next_attempt_at).toISOString() : null,
  })
}
