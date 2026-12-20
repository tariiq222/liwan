export const INVENTORY_PATH = '/inventory'
export const MOVES_PATH = '/inventory/moves'
export const PICKINGS_PATH = '/inventory/pickings'
export const ADJUSTMENTS_PATH = '/inventory/adjustments'
export const SCRAPS_PATH = '/inventory/scraps'
export const WAREHOUSES_PATH = '/inventory/warehouses'
export const LOCATIONS_PATH = '/inventory/locations'
export const VALUATION_PATH = '/inventory/valuation'
export const INVENTORY_SETTINGS_PATH = '/settings/apps/inventory'

export const pickingPath = (id: number) => `${PICKINGS_PATH}/${id}`
export const locationPath = (id: number) => `${LOCATIONS_PATH}/${id}`
/** The finance entry a closing posted: the page that explains its lines. */
export const closingEntryPath = (id: number) => `/finance/accounting/entries/${id}`
