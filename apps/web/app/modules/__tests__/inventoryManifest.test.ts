import { describe, expect, it } from 'vitest'
import { canReachPath } from '../../utils/accessPolicy'
import { manifestForPath, settingsPartForPath } from '../manifests'
import { inventorySectionOf } from '../inventory/routes'

// The inventory manifest: which route needs which capability, which sidebar section a path opens.
const tenant = (capabilities: string[], writable = true) => ({
  capabilities,
  platform: { readable_features: ['inventory.enabled'], writable_features: writable ? ['inventory.enabled'] : [] },
})
const reachable = (path: string, capabilities: string[], writable = true) => canReachPath(tenant(capabilities, writable), path)

describe('inventory manifest', () => {
  it('claims /inventory and its settings page behind inventory.enabled', () => {
    expect(manifestForPath('/inventory/pickings/4')?.id).toBe('inventory')
    expect(manifestForPath('/inventory')?.feature).toBe('inventory.enabled')
    expect(settingsPartForPath('/settings/apps/inventory')?.part.id).toBe('negative-stock')
  })

  it('opens every page to a reader and every create panel to a manager only', () => {
    for (const path of ['/inventory', '/inventory/moves', '/inventory/pickings', '/inventory/pickings/4', '/inventory/adjustments', '/inventory/scraps', '/inventory/warehouses', '/inventory/locations', '/inventory/locations/9']) {
      expect(reachable(path, ['inventory.stock.read'])).toBe(true)
      expect(reachable(path, [])).toBe(false)
    }
    for (const path of ['/inventory/pickings/new', '/inventory/adjustments/new', '/inventory/scraps/new', '/inventory/locations/new']) {
      expect(reachable(path, ['inventory.stock.read'])).toBe(false)
      expect(reachable(path, ['inventory.stock.read', 'inventory.stock.manage'])).toBe(true)
      expect(reachable(path, ['inventory.stock.read', 'inventory.stock.manage'], false)).toBe(false)
    }
  })

  it('opens the settings page to a reader', () => {
    expect(reachable('/settings/apps/inventory', ['inventory.stock.read'])).toBe(true)
    expect(reachable('/settings/apps/inventory', [])).toBe(false)
  })
})

describe('inventory valuation closing', () => {
  const READ = 'inventory.stock.read'
  const CLOSING = 'finance.closing.read'
  const finance = (capabilities: string[]) => canReachPath({
    capabilities,
    platform: { readable_features: ['inventory.enabled', 'finance.enabled'], writable_features: ['inventory.enabled', 'finance.enabled'] },
  }, '/inventory/valuation')

  it('needs the stock read and the finance closing read together', () => {
    expect(finance([READ, CLOSING])).toBe(true)
    expect(finance([READ])).toBe(false)
    expect(finance([CLOSING])).toBe(false)
  })

  it('is closed to a tenant without Finance', () => {
    expect(reachable('/inventory/valuation', [READ, CLOSING])).toBe(false)
  })

  it('opens the valuation settings part to the settings manager, with Finance', () => {
    const manifest = manifestForPath('/inventory')
    const part = manifest?.settings?.parts.find(candidate => candidate.id === 'valuation')
    expect(part).toMatchObject({ capability: 'inventory.settings.manage', feature: 'finance.enabled' })
  })

  it('keeps the page in the stock section of the sidebar', () => {
    expect(inventorySectionOf('/inventory/valuation')).toBe('stock')
  })
})

describe('inventorySectionOf', () => {
  it.each([
    ['/inventory', 'stock'], ['/inventory/moves', 'stock'], ['/inventory/pickings/new', 'operations'], ['/inventory/adjustments', 'operations'],
    ['/inventory/scraps/new', 'operations'], ['/inventory/warehouses', 'places'], ['/inventory/locations/3', 'places'], ['/inventory/locations?archived=true', 'places'],
    [undefined, 'stock'],
  ])('maps %s to %s', (path, section) => {
    expect(inventorySectionOf(path)).toBe(section)
  })
})
