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

describe('inventorySectionOf', () => {
  it.each([
    ['/inventory', 'stock'], ['/inventory/moves', 'stock'], ['/inventory/pickings/new', 'operations'], ['/inventory/adjustments', 'operations'],
    ['/inventory/scraps/new', 'operations'], ['/inventory/warehouses', 'places'], ['/inventory/locations/3', 'places'], ['/inventory/locations?archived=true', 'places'],
    [undefined, 'stock'],
  ])('maps %s to %s', (path, section) => {
    expect(inventorySectionOf(path)).toBe(section)
  })
})
