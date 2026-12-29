import { SubscriptionSettleRefusalDetailsSchema, type SubscriptionSettlePeriod } from '@liwan/contracts'
import type { z } from 'zod'

interface Refusal { status?: number; code?: string; field?: string; details?: unknown }

/** The fields of the create form and of the actions a 422 can name. */
export const SUBSCRIPTION_FIELDS = ['customer_id', 'lines', 'admin_name', 'admin_login', 'workspace_slug', 'cycle', 'founding_ends_on', 'user_id', 'prices', 'reason'] as const
export type SubscriptionField = typeof SUBSCRIPTION_FIELDS[number]

/** The state conflicts (409 `conflict`, `details.reason`) the screens explain in their own words. */
const CONFLICT_REASONS = [
  'founding_not_ended', 'not_activatable', 'not_active', 'nothing_due', 'period_mismatch', 'period_changed', 'external_ref_taken',
  'customer_has_live_subscription', 'charge_invoiced', 'not_founding', 'ended', 'not_billing', 'already_stopped',
  'revision_changed', 'overdue', 'not_stopped', 'not_editable', 'founding_execution_held',
] as const

/** The 422 reasons that say more than the field alone. */
const INVALID_REASONS = ['unchanged', 'customer_not_commercial', 'product_code_missing'] as const

const reasonOf = (failure: Refusal): string | undefined => (failure.details as { reason?: unknown } | undefined)?.reason as string | undefined
const isOneOf = <T extends string>(list: readonly T[], value: string | undefined): value is T => value !== undefined && (list as readonly string[]).includes(value)

/** What a refused activation or cover says: the period the request named and the one a settlement would cover now (null days: none); null for any other failure. */
export function subscriptionSettleRefusal(error: unknown): z.infer<typeof SubscriptionSettleRefusalDetailsSchema> | null {
  const failure = error as Refusal | null
  const details = failure?.status === 409 ? SubscriptionSettleRefusalDetailsSchema.safeParse(failure.details) : null
  return details?.success ? details.data : null
}

/** The period the server would settle now, when it refused because the one the user saw is no longer it; null otherwise. */
export function subscriptionChangedPeriod(error: unknown): SubscriptionSettlePeriod | null {
  const details = subscriptionSettleRefusal(error)
  if (details?.reason !== 'period_changed') return null
  return { period_start: details.period_start, period_end: details.period_end }
}

/** The field of a form a 422 names; null for any other refusal or a field this application does not know. */
export function subscriptionFormField(error: unknown): SubscriptionField | null {
  const failure = error as Refusal | null
  return failure?.status === 422 && isOneOf(SUBSCRIPTION_FIELDS, failure.field) ? failure.field : null
}

/** The locale key of a refusal the subscription screens explain in their own words; null for one the generic message covers. */
export function subscriptionRefusalKey(error: unknown): string | null {
  const failure = error as Refusal | null
  // A `period_changed` without its period has no dates to say: it is worded as any other conflict.
  const reason = !failure || (reasonOf(failure) === 'period_changed' && !subscriptionChangedPeriod(failure)) ? undefined : reasonOf(failure)
  if (failure?.status === 409 && failure.code === 'conflict') return isOneOf(CONFLICT_REASONS, reason) ? `subscriptions.errors.conflict.${reason}` : 'subscriptions.errors.conflict.other'
  if (failure?.status === 422) {
    if (isOneOf(INVALID_REASONS, reason)) return `subscriptions.errors.invalid.${reason}`
    if (isOneOf(SUBSCRIPTION_FIELDS, failure.field)) return `subscriptions.errors.field.${failure.field}`
    return null
  }
  if (failure?.status === 403 && failure.code === 'feature_not_included') return 'subscriptions.errors.featureNotIncluded'
  if (failure?.status === 403) return 'subscriptions.errors.forbidden'
  if (failure?.status === 404) return 'subscriptions.errors.notFound'
  return null
}
