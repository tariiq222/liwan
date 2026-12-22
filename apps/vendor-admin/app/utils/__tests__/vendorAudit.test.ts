import { describe, expect, it } from 'vitest'
import ar from '../../../i18n/locales/ar/vendor.json'
import en from '../../../i18n/locales/en/vendor.json'
import { auditActor, auditActorLabel } from '../vendorAudit'

describe('vendorAudit', () => {
  it('names the actor from the account, a system actor, a former account, or the raw value', () => {
    expect(auditActor({ actor: 'account:2', actor_name: 'Layla' })).toEqual({ kind: 'name', name: 'Layla' })
    expect(auditActor({ actor: 'operator', actor_name: null })).toEqual({ kind: 'system', key: 'operator' })
    expect(auditActor({ actor: 'legacy-uid:liwan:2', actor_name: null })).toEqual({ kind: 'legacy', id: 'liwan:2' })
    expect(auditActor({ actor: 'someone', actor_name: null })).toEqual({ kind: 'raw', id: 'someone' })
  })
  it('words the actor as one line of text', () => {
    const t = (key: string) => `[${key}]`
    expect(auditActorLabel({ actor: 'account:2', actor_name: 'Layla' }, t)).toBe('Layla')
    expect(auditActorLabel({ actor: 'operator', actor_name: null }, t)).toBe('[vendor.audit.actors.operator]')
    expect(auditActorLabel({ actor: 'legacy-uid:liwan:2', actor_name: null }, t)).toBe('[vendor.audit.actors.legacy] liwan:2')
    expect(auditActorLabel({ actor: 'someone', actor_name: null }, t)).toBe('someone')
  })
  it('words every named system actor and the former account, in both locales', () => {
    for (const key of ['operator', 'anonymous', 'system', 'shared-worker', 'legacy']) {
      expect((ar.vendor.audit.actors as Record<string, string>)[key], `ar ${key}`).toBeTruthy()
      expect((en.vendor.audit.actors as Record<string, string>)[key], `en ${key}`).toBeTruthy()
    }
  })
})
