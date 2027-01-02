import { describe, expect, it } from 'vitest'
import { canReachPath, hasCapability } from '../../../utils/accessPolicy'
import arInbox from '../../../../i18n/locales/ar/inbox.json'
import enInbox from '../../../../i18n/locales/en/inbox.json'
import manifest from '../manifest'
import { inboxShiftBellHref, inboxShiftBellTitle } from '../bell'

// A minimal vue-i18n: dotted keys into the locale file, `{name}` placeholders replaced.
const translator = (messages: object) => (key: string, named: Record<string, unknown> = {}) => {
  const message = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)
  if (typeof message !== 'string') throw new Error(`missing key ${key}`)
  return message.replace(/\{(\w+)\}/g, (_, name: string) => String(named[name]))
}

const applied = { id: 1, kind: 'inbox.shift_request_decided', request_id: 12, user_id: 8, title: 'Noura', outcome: 'applied', reason: null, created_at: '2026-10-29T09:00:00Z', is_read: false }
const rejected = { ...applied, outcome: 'rejected', reason: 'no cover' }

describe('the outcome of a shift request in the inbox bell', () => {
  it('an outcome row opens /inbox/rules?member=<user_id> and is worded with the employee and the reason', () => {
    expect(inboxShiftBellTitle(applied, translator(arInbox))).toBe('طُبّق طلب تغيير دوام Noura')
    expect(inboxShiftBellTitle(applied, translator(enInbox))).toBe('The schedule change for Noura was applied')
    expect(inboxShiftBellTitle(rejected, translator(arInbox))).toBe('رُفض طلب تغيير دوام Noura: no cover')
    expect(inboxShiftBellTitle(rejected, translator(enInbox))).toBe('The schedule change for Noura was rejected: no cover')
    expect(inboxShiftBellHref(rejected)).toBe('/inbox/rules?member=8')
    expect(manifest.bell?.kinds?.find(item => item.kind === 'inbox.shift_request_decided')?.href(applied)).toBe('/inbox/rules?member=8')
    expect(inboxShiftBellTitle({ ...applied, outcome: 'pending' }, translator(enInbox))).toBe('Noura')
  })

  it('a row without a user opens nothing', () => {
    expect(inboxShiftBellHref({ ...applied, user_id: null })).toBeNull()
  })

  it('the bell opens for a user who holds only inbox.settings.manage', () => {
    expect(hasCapability({ capabilities: ['inbox.settings.manage'] }, 'liwan.notifications')).toBe(true)
    expect(canReachPath({ capabilities: ['inbox.settings.manage'] }, '/inbox/rules')).toBe(true)
  })
})
