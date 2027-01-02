import { expect, it } from 'vitest'
import { canManageBuyLinks } from '../useBuyLinks'
const me = { role: 'admin', capabilities: ['payments.links.manage', 'payments.settings.manage'], platform: { readable_features: ['payments.enabled', 'payments.buy_links'], writable_features: ['payments.enabled', 'payments.buy_links'] } }
it('requires both ordinary customer capabilities and writable payments feature for buy links', () => {
  expect(canManageBuyLinks(me as never)).toBe(true)
  for (const capability of me.capabilities) expect(canManageBuyLinks({ ...me, capabilities: [capability] } as never)).toBe(false)
  expect(canManageBuyLinks({ ...me, platform: { ...me.platform, writable_features: [] } } as never)).toBe(false)
  expect(canManageBuyLinks({ ...me, role: 'vendor' } as never)).toBe(false)
  expect(canManageBuyLinks({ ...me, platform: { readable_features: ['payments.enabled'], writable_features: ['payments.enabled'] } } as never)).toBe(false)
  expect(canManageBuyLinks(null)).toBe(false)
})
