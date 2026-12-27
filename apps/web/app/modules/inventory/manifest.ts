import type { AppContextLink, AppManifest } from '../types'
import { ADJUSTMENTS_PATH, INVENTORY_PATH, INVENTORY_SETTINGS_PATH, LOCATIONS_PATH, MOVES_PATH, PICKINGS_PATH, SCRAPS_PATH, VALUATION_PATH, WAREHOUSES_PATH } from '../../composables/inventory/inventoryPaths'
import { inventorySectionOf, type InventorySection } from './routes'

// Inventory: stock on hand, the move ledger, internal transfers, counts and scrap, and the warehouses and locations that
// hold the stock. The tenant buys it as its own application behind `inventory.enabled`. Reading is `inventory.stock.read`;
// every write (a transfer, a count, a scrap, a location) is `inventory.stock.manage`; the settings are
// `inventory.settings.manage`. The pickings page shows only the moves the server reports in `picking.actions`.
// The valuation closing page exists only with Finance: it reads the finance closing and, to post, holds its manage right.
const READ = 'inventory.stock.read'
const MANAGE = 'inventory.stock.manage'
const CLOSING_READ = 'finance.closing.read'
const FINANCE = 'finance.enabled'

const CREATE: Record<InventorySection, AppContextLink> = {
  stock: { id: 'new-transfer', labelKey: 'inventory.transfer.new', icon: 'i-lucide-plus', to: `${PICKINGS_PATH}/new`, capability: MANAGE, pinned: true },
  operations: { id: 'new-transfer', labelKey: 'inventory.transfer.new', icon: 'i-lucide-plus', to: `${PICKINGS_PATH}/new`, capability: MANAGE, pinned: true },
  places: { id: 'new-location', labelKey: 'inventory.locationForm.new', icon: 'i-lucide-plus', to: `${LOCATIONS_PATH}/new`, capability: MANAGE, pinned: true },
}

// The four top links stay on screen in every section; inside operations or places the pages of that section follow under their own heading.
const TOP: AppContextLink[] = [
  { id: 'inventory-stock', labelKey: 'inventory.stock.title', icon: 'i-lucide-boxes', to: INVENTORY_PATH, capability: READ, exact: true },
  { id: 'inventory-moves', labelKey: 'inventory.moves.title', icon: 'i-lucide-arrow-left-right', to: MOVES_PATH, capability: READ, within: MOVES_PATH },
  { id: 'inventory-operations', labelKey: 'inventory.nav.operations', icon: 'i-lucide-truck', to: PICKINGS_PATH, capability: READ, within: PICKINGS_PATH },
  { id: 'inventory-places', labelKey: 'inventory.nav.places', icon: 'i-lucide-warehouse', to: WAREHOUSES_PATH, capability: READ, within: WAREHOUSES_PATH },
  { id: 'inventory-valuation', labelKey: 'inventory.valuation.title', icon: 'i-lucide-calculator', to: VALUATION_PATH, capability: CLOSING_READ, feature: FINANCE, within: VALUATION_PATH },
]

const SUB_LISTS: Partial<Record<InventorySection, AppContextLink[]>> = {
  operations: [
    { id: 'operations-pickings', labelKey: 'inventory.pickings.title', icon: 'i-lucide-truck', to: PICKINGS_PATH, capability: READ, section: 'inventory.nav.operations' },
    { id: 'operations-adjustments', labelKey: 'inventory.adjustments.title', icon: 'i-lucide-clipboard-check', to: ADJUSTMENTS_PATH, capability: READ, section: 'inventory.nav.operations' },
    { id: 'operations-scraps', labelKey: 'inventory.scraps.title', icon: 'i-lucide-trash-2', to: SCRAPS_PATH, capability: READ, section: 'inventory.nav.operations' },
  ],
  places: [
    { id: 'places-warehouses', labelKey: 'inventory.warehouses.title', icon: 'i-lucide-warehouse', to: WAREHOUSES_PATH, capability: READ, section: 'inventory.nav.places' },
    { id: 'places-locations', labelKey: 'inventory.locations.title', icon: 'i-lucide-map-pin', to: LOCATIONS_PATH, capability: READ, section: 'inventory.nav.places' },
  ],
}

const manifest: AppManifest = {
  id: 'inventory',
  feature: 'inventory.enabled',
  routePrefixes: ['/inventory'],
  rail: [{ id: 'inventory', labelKey: 'inventory.title', icon: 'i-lucide-boxes', to: INVENTORY_PATH, order: 120 }],
  nav: [
    { to: INVENTORY_PATH, labelKey: 'inventory.stock.title', icon: 'i-lucide-boxes', shortcut: '', capability: READ },
    { to: MOVES_PATH, labelKey: 'inventory.moves.title', icon: 'i-lucide-arrow-left-right', shortcut: '', capability: READ },
    { to: PICKINGS_PATH, labelKey: 'inventory.pickings.title', icon: 'i-lucide-truck', shortcut: '', capability: READ },
    { to: ADJUSTMENTS_PATH, labelKey: 'inventory.adjustments.title', icon: 'i-lucide-clipboard-check', shortcut: '', capability: READ },
    { to: SCRAPS_PATH, labelKey: 'inventory.scraps.title', icon: 'i-lucide-trash-2', shortcut: '', capability: READ },
    { to: WAREHOUSES_PATH, labelKey: 'inventory.warehouses.title', icon: 'i-lucide-warehouse', shortcut: '', capability: READ },
    { to: LOCATIONS_PATH, labelKey: 'inventory.locations.title', icon: 'i-lucide-map-pin', shortcut: '', capability: READ },
    { to: VALUATION_PATH, labelKey: 'inventory.valuation.title', icon: 'i-lucide-calculator', shortcut: '', capability: CLOSING_READ, feature: FINANCE },
  ],
  appCard: { category: 'team', plan: 'addon' },
  settings: {
    id: 'inventory', labelKey: 'inventory.title', icon: 'i-lucide-boxes', to: INVENTORY_SETTINGS_PATH,
    domain: 'inventory-purchase', tint: 'amber',
    parts: [
      // Every internal user reads the policy; the manager changes it.
      { id: 'negative-stock', labelKey: 'inventory.settings.negativeStock.title', icon: 'i-lucide-shield-alert', capability: READ },
      // A sector preset sets the policy in one step; it is the manager's card.
      { id: 'presets', labelKey: 'inventory.settings.presets.title', icon: 'i-lucide-wand-sparkles', capability: 'inventory.settings.manage' },
      // How stock is valued is the manager's card, and exists only while the tenant has Finance.
      { id: 'valuation', labelKey: 'inventory.settings.valuation.title', icon: 'i-lucide-calculator', capability: 'inventory.settings.manage', feature: FINANCE },
    ],
  },
  contextLinks: (path) => {
    const section = inventorySectionOf(path)
    return [CREATE[section], ...TOP, ...(SUB_LISTS[section] ?? [])]
  },
  landing: [{ path: INVENTORY_PATH, capability: READ }],
  commands: [{ id: 'inventory.new-transfer', labelKey: 'inventory.transfer.new', icon: 'i-lucide-truck', to: `${PICKINGS_PATH}/new`, capability: MANAGE }],
  routeCapabilities: [
    { pattern: /^\/inventory\/(?:pickings|adjustments|scraps|locations)\/new$/, capability: MANAGE },
    { pattern: /^\/inventory\/valuation$/, capability: CLOSING_READ, requiredCapabilities: [READ] },
    { pattern: /^\/inventory(?:\/|$)/, capability: READ },
  ],
}
export default manifest
