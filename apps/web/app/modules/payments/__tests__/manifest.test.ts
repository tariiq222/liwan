import { describe, expect, it } from 'vitest'
import manifest from '../manifest'
import { appManifests, manifestForPath, settingsPartForPath } from '../../manifests'
import { featureForPath } from '../../registry'
import { canReach, canReachPath, canView, firstAllowedPath, planDenialCode, requiredCapabilityForPath } from '../../../utils/accessPolicy'
import { visibleSettingsPages } from '../../../composables/nav/shellModules'

const MANAGE = 'payments.providers.manage'
const open = { readable_features: ['payments.enabled'], writable_features: ['payments.enabled'] }
const admin = { role: 'admin', capabilities: [MANAGE], platform: open }

describe('payments manifest', () => {
  it('is discovered and adds only a settings page: no rail entry, navigation item or route of its own', () => {
    expect(appManifests.map(item => item.id)).toContain('payments')
    expect(manifest.feature).toBe('payments.enabled')
    expect(manifest.rail).toEqual([])
    expect(manifest.nav).toEqual([])
    expect(manifestForPath('/settings/apps/payments')).toBeNull()
    expect(settingsPartForPath('/settings/apps/payments')?.part.id).toBe('providers')
  })

  it('gates the page by the capability and the feature behind it', () => {
    expect(requiredCapabilityForPath('/settings/apps/payments')).toBe(MANAGE)
    expect(featureForPath('/settings/apps/payments')).toBe('payments.enabled')
    expect(canReachPath(admin, '/settings/apps/payments')).toBe(true)
    expect(canReachPath({ ...admin, capabilities: [] }, '/settings/apps/payments')).toBe(false)
    expect(canReachPath({ ...admin, platform: { readable_features: ['hr.enabled'], writable_features: [] } }, '/settings/apps/payments')).toBe(false)
  })

  it('opens the page read-only to an ordinary tenant that can only read the feature', () => {
    const readOnly = { ...admin, platform: { readable_features: ['payments.enabled'], writable_features: [], is_demo: false } }
    expect(canReachPath(readOnly, '/settings/apps/payments')).toBe(true)
    expect(planDenialCode(readOnly, '/settings/apps/payments')).toBeNull()
    expect(visibleSettingsPages(readOnly).map(({ page }) => page.id)).toContain('payments')
    expect(canView(readOnly, MANAGE)).toBe(true)
    // Connecting and saving a gateway still need the feature writable.
    expect(canReach(readOnly, MANAGE)).toBe(false)
  })

  it.each([{ writable: [] }, { writable: open.writable_features }])('refuses demo gateway settings even with stale management grants and writable features $writable', ({ writable }) => {
    const demo = { ...admin, capabilities: [MANAGE, 'payments.settings.manage'], platform: { ...open, writable_features: writable, is_demo: true } }
    expect(canReachPath(demo, '/settings/apps/payments')).toBe(false)
    expect(visibleSettingsPages(demo).map(({ page }) => page.id)).not.toContain('payments')
    expect(canReach(demo, MANAGE, '/settings/apps/payments')).toBe(false)
  })

  it('offers a writer both changes: connecting a gateway and saving the order settings', () => {
    const writer = { ...admin, capabilities: [MANAGE, 'payments.settings.manage'] }
    for (const capability of writer.capabilities) expect(canReach(writer, capability), capability).toBe(true)
  })

  it('appears in the settings pages of an administrator only, and is somewhere to land', () => {
    expect(visibleSettingsPages(admin).map(({ page }) => page.id)).toContain('payments')
    expect(visibleSettingsPages({ ...admin, capabilities: [] }).map(({ page }) => page.id)).not.toContain('payments')
    expect(firstAllowedPath(admin)).toBe('/settings/apps/payments')
  })
})

const BUY_ROUTE = '/settings/apps/payments/buy-links/new'
const buyWriter = { role: 'admin', capabilities: ['payments.links.manage', 'payments.settings.manage'], platform: { readable_features: ['payments.enabled', 'payments.buy_links'], writable_features: ['payments.enabled', 'payments.buy_links'] } }
it('buy creation needs both grants and the optional buy-links feature', () => {
  expect(settingsPartForPath(BUY_ROUTE)?.part.id).toBe('buy-links')
  expect(canReachPath(buyWriter, BUY_ROUTE)).toBe(true)
  for (const capability of buyWriter.capabilities) expect(canReachPath({ ...buyWriter, capabilities: [capability] }, BUY_ROUTE)).toBe(false)
  const baseOnly = { ...buyWriter, platform: open }
  expect(canReachPath(baseOnly, BUY_ROUTE)).toBe(false)
  expect(planDenialCode(baseOnly, BUY_ROUTE)).toBe('feature_not_included')
  expect(visibleSettingsPages(baseOnly).find(entry => entry.page.id === 'payments')?.parts.map(part => part.id)).not.toContain('buy-links')
  const readonly = { ...buyWriter, platform: { ...buyWriter.platform, writable_features: [] } }
  expect(canReachPath(readonly, BUY_ROUTE)).toBe(false)
  expect(visibleSettingsPages(buyWriter).find(entry => entry.page.id === 'payments')?.parts.map(part => part.id)).toContain('buy-links')
})

const ORDERS = '/settings/apps/payments/orders'
const READ = 'payments.orders.read'
const reader = { role: 'member', capabilities: [READ], platform: open }
it('adds the online-order list last, as a part with pages of its own', () => {
  expect(manifest.settings?.parts.at(-1)).toMatchObject({ id: 'order-list', to: ORDERS, capability: READ })
  for (const path of [ORDERS, `${ORDERS}/7`]) {
    expect(settingsPartForPath(path)?.part.id).toBe('order-list')
    expect(requiredCapabilityForPath(path)).toBe(READ)
    expect(featureForPath(path)).toBe('payments.enabled')
  }
})

it.each([ORDERS, `${ORDERS}/7`])('opens %s to an order reader, read-only tenant included, and not to a demo', (path) => {
  expect(canReachPath(reader, path)).toBe(true)
  expect(canReachPath({ ...reader, platform: { ...open, writable_features: [] } }, path)).toBe(true)
  expect(canReachPath({ ...reader, capabilities: [MANAGE, 'payments.settings.manage'] }, path)).toBe(false)
  expect(canReachPath({ ...reader, platform: { readable_features: ['hr.enabled'], writable_features: [] } }, path)).toBe(false)
  expect(canReachPath({ ...reader, platform: { ...open, is_demo: true } }, path)).toBe(false)
})

it('does not open the parent settings page to an order reader, who lands on the list', () => {
  expect(canReachPath(reader, '/settings/apps/payments')).toBe(false)
  expect(visibleSettingsPages(reader).find(entry => entry.page.id === 'payments')?.parts.map(part => part.id)).toEqual(['order-list'])
  expect(firstAllowedPath(reader)).toBe(ORDERS)
})
