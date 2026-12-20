import { ADJUSTMENTS_PATH, LOCATIONS_PATH, PICKINGS_PATH, SCRAPS_PATH, WAREHOUSES_PATH } from '../../composables/inventory/inventoryPaths'

/** The part of the inventory sidebar a path opens: a section with a sub-list, or a plain page. */
export type InventorySection = 'stock' | 'operations' | 'places'

const under = (path: string, base: string) => path === base || path.startsWith(`${base}/`)

const OPERATION_PATHS = [PICKINGS_PATH, ADJUSTMENTS_PATH, SCRAPS_PATH] as const
const PLACE_PATHS = [WAREHOUSES_PATH, LOCATIONS_PATH] as const

export function inventorySectionOf(path: string | undefined): InventorySection {
  const pathname = path?.split(/[?#]/, 1)[0] ?? ''
  if (OPERATION_PATHS.some(base => under(pathname, base))) return 'operations'
  if (PLACE_PATHS.some(base => under(pathname, base))) return 'places'
  return 'stock'
}
