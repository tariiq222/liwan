import { readFileSync, readdirSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { SubscriptionCycleSchema, SubscriptionDeliveryStateSchema, SubscriptionLogKindSchema, SubscriptionLogRowSchema, SubscriptionRefundSchema, SubscriptionStatusSchema } from '@liwan/contracts'
import { SUBSCRIPTION_ACTIONS } from '../subscriptionsActions'
import { SUBSCRIPTION_FIELDS } from '../subscriptionsErrors'
import { CHARGE_STANDING_TONE, SUBSCRIPTION_DELIVERY_REASONS } from '../subscriptionsStatus'

const appRoot = resolve(import.meta.dirname, '../../../..')
const read = (code: 'ar' | 'en') => JSON.parse(readFileSync(join(appRoot, `i18n/locales/${code}/subscriptions.json`), 'utf8')) as Record<string, unknown>

function leaves(node: unknown, path = ''): string[] {
  if (typeof node === 'string') return [path]
  if (!node || typeof node !== 'object') return []
  return Object.entries(node).flatMap(([key, value]) => leaves(value, path ? `${path}.${key}` : key))
}

function sources(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) return entry.name === '__tests__' ? [] : sources(path)
    return /\.(vue|ts)$/.test(entry.name) ? [path] : []
  })
}

// The files this application owns in the web layer: every `subscriptions.` key they ask for, literally or as a template
// with its variable part (`subscriptions.status.${x}` asks for any one key under `subscriptions.status.`).
const OWNED = ['app/pages/subscriptions', 'app/pages/settings/apps/subscriptions', 'app/components/subscriptions', 'app/composables/subscriptions', 'app/modules/subscriptions']
const code = OWNED.flatMap(dir => sources(join(appRoot, dir))).map(file => readFileSync(file, 'utf8')).join('\n')
const asked = [...code.matchAll(/(?<![\w.])subscriptions\.[A-Za-z_][\w.$`{}()[\]']*/g)].map(match => match[0])
const patterns = [...new Set(asked.map(key => key.replace(/\.$/, '')))]
  .map(key => key.replace(/\$\{[^}]*\}/g, '\u0000'))
  .map(key => key.replace(/[^A-Za-z0-9_.\u0000]/g, ''))
  .filter(key => key.length > 'subscriptions.'.length)
  .map(key => new RegExp(`^${key.split('\u0000').map(part => part.replace(/\./g, '\\.')).join('[^.]+')}$`))

describe.each(['ar', 'en'] as const)('subscriptions %s messages', (locale) => {
  const keys = leaves(read(locale))

  it('exist in both languages with the same keys', () => {
    expect(keys.sort()).toEqual(leaves(read(locale === 'ar' ? 'en' : 'ar')).sort())
  })

  it('tells a reserved address from a used one, and a missing setup from a missing product', () => {
    const { reasons } = (read(locale).subscriptions as { delivery: { reasons: Record<string, string> } }).delivery
    const [reserved, published] = locale === 'ar' ? ['محجوز', 'لم يُنشر'] : ['reserved', 'not published']
    expect(reasons.workspace_slug_invalid).toContain(reserved)
    expect(reasons.workspace_slug_unavailable).not.toContain(reserved)
    expect(reasons.catalog_missing).toContain(published)
    expect(reasons.unmapped_product_code).not.toContain(published)
  })

  it('has no key the web layer does not ask for', () => {
    expect(keys.filter(key => !patterns.some(pattern => pattern.test(key)))).toEqual([])
  })

  it('names every value of every list the screens print by its key', () => {
    const has = (key: string) => keys.includes(`subscriptions.${key}`)
    const missing = [
      ...SubscriptionStatusSchema.options.map(value => `status.${value}`),
      ...SubscriptionCycleSchema.options.map(value => `cycle.${value}`),
      ...SubscriptionDeliveryStateSchema.options.map(value => `delivery.${value}`),
      ...SubscriptionRefundSchema.shape.reason.options.map(value => `refund.reason.${value}`),
      ...SubscriptionLogKindSchema.options.map(value => `log.kind.${value}`),
      ...SubscriptionLogRowSchema.shape.trigger.options.map(value => `log.trigger.${value}`),
      ...Object.keys(CHARGE_STANDING_TONE).map(value => `charges.standing.${value}`),
      ...SUBSCRIPTION_ACTIONS.flatMap(action => [`actions.${action}`, `panels.${action}.title`, `panels.${action}.confirm`]),
      ...SUBSCRIPTION_FIELDS.map(field => `errors.field.${field}`),
      // Every reason the control plane writes back (`WritebackReason`), and the fallback.
      ...[...SUBSCRIPTION_DELIVERY_REASONS, 'unmapped_product_code', 'configuration_refused', 'delivery_failed', 'unknown'].map(value => `delivery.reasons.${value}`),
    ].filter(key => !has(key))
    expect(missing).toEqual([])
  })
})
