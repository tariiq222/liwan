import { describe, expect, it } from 'vitest'
import { AccessAuditListSchema } from '@liwan/contracts'
import ar from '../../../../../i18n/locales/ar/access.json'
import en from '../../../../../i18n/locales/en/access.json'
import { AUDIT_ACTION_LABELS } from '../auditActionLabels'

describe('access audit action labels', () => {
  it.each(['company.maintenance_changed', 'login_throttled', 'ai.agent.update', 'ai.setting.apply'])('labels a serialized %s action in both locales', (action) => {
    const event = AccessAuditListSchema.parse({ items: [{ id: 1, occurred_at: '2026-12-26T10:00:00Z', actor: null, action, target: { type: 'company', id: 1, name: 'Liwan' }, result: 'succeeded' }], total: 1 }).items[0]!
    const key = AUDIT_ACTION_LABELS[event.action].split('.').at(-1)!
    for (const locale of [ar, en]) expect(locale.access.audit.actions[key as keyof typeof locale.access.audit.actions]).toBeTruthy()
  })
})
