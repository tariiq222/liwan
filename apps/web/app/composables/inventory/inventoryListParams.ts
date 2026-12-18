import {
  InventoryLocationUsageSchema, InventoryMoveKindSchema, InventoryMoveStateSchema, InventoryPickingKindSchema, InventoryPickingStateSchema,
  type InventoryLocationUsage, type InventoryMoveKind, type InventoryMoveState, type InventoryPickingKind, type InventoryPickingState,
} from '@liwan/contracts'
import { queryPositiveInt, queryText } from '../../utils/routeQuery'

export const INVENTORY_PAGE_SIZE = 25

/** The choice of one enum filter in a route query; anything the contract does not know is dropped. */
function enumFilter<T extends string>(value: unknown, options: readonly T[]): T | null {
  const text = queryText(value)
  return options.find(option => option === text) ?? null
}

const offsetOf = (page: number) => (page - 1) * INVENTORY_PAGE_SIZE

// ---- stock on hand -------------------------------------------------------------------------------------------------

export interface StockFilters { q: string; locationId: number | null; negative: boolean; page: number }
export interface StockParams { q?: string; location_id?: number; negative?: true; limit: number; offset: number }

export function stockFiltersFromQuery(query: Record<string, unknown>): StockFilters {
  return {
    q: queryText(query.q) ?? '',
    locationId: queryPositiveInt(query.location_id),
    negative: queryText(query.negative) === 'true',
    page: queryPositiveInt(query.page) ?? 1,
  }
}
export const stockActiveFilterCount = (filters: StockFilters) => Number(!!filters.q) + Number(!!filters.locationId) + Number(filters.negative)
export function stockParams(filters: StockFilters): StockParams {
  return {
    ...(filters.q ? { q: filters.q } : {}),
    ...(filters.locationId ? { location_id: filters.locationId } : {}),
    ...(filters.negative ? { negative: true as const } : {}),
    limit: INVENTORY_PAGE_SIZE, offset: offsetOf(filters.page),
  }
}

// ---- move ledger ---------------------------------------------------------------------------------------------------

export const MOVE_KINDS = InventoryMoveKindSchema.options
export const MOVE_STATES = InventoryMoveStateSchema.options
export interface MoveFilters { kind: InventoryMoveKind | null; state: InventoryMoveState | null; page: number }
export interface MoveParams { kind?: InventoryMoveKind; state?: InventoryMoveState; limit: number; offset: number }

export function moveFiltersFromQuery(query: Record<string, unknown>): MoveFilters {
  return {
    kind: enumFilter(query.kind, MOVE_KINDS),
    state: enumFilter(query.state, MOVE_STATES),
    page: queryPositiveInt(query.page) ?? 1,
  }
}
export const moveActiveFilterCount = (filters: MoveFilters) => Number(!!filters.kind) + Number(!!filters.state)
export function moveParams(filters: MoveFilters): MoveParams {
  return {
    ...(filters.kind ? { kind: filters.kind } : {}),
    ...(filters.state ? { state: filters.state } : {}),
    limit: INVENTORY_PAGE_SIZE, offset: offsetOf(filters.page),
  }
}

// ---- pickings ------------------------------------------------------------------------------------------------------

export const PICKING_KINDS = InventoryPickingKindSchema.options
export const PICKING_STATES = InventoryPickingStateSchema.options
export interface PickingFilters { q: string; kind: InventoryPickingKind | null; state: InventoryPickingState | null; page: number }
export interface PickingParams { q?: string; kind?: InventoryPickingKind; state?: InventoryPickingState; limit: number; offset: number }

export function pickingFiltersFromQuery(query: Record<string, unknown>): PickingFilters {
  return {
    q: queryText(query.q) ?? '',
    kind: enumFilter(query.kind, PICKING_KINDS),
    state: enumFilter(query.state, PICKING_STATES),
    page: queryPositiveInt(query.page) ?? 1,
  }
}
export const pickingActiveFilterCount = (filters: PickingFilters) => Number(!!filters.q) + Number(!!filters.kind) + Number(!!filters.state)
export function pickingParams(filters: PickingFilters): PickingParams {
  return {
    ...(filters.q ? { q: filters.q } : {}),
    ...(filters.kind ? { kind: filters.kind } : {}),
    ...(filters.state ? { state: filters.state } : {}),
    limit: INVENTORY_PAGE_SIZE, offset: offsetOf(filters.page),
  }
}

// ---- adjustments and scraps (a location and pages only) ------------------------------------------------------------

export interface LocationOnlyFilters { locationId: number | null; page: number }
export interface LocationOnlyParams { location_id?: number; limit: number; offset: number }

export function locationOnlyFiltersFromQuery(query: Record<string, unknown>): LocationOnlyFilters {
  return { locationId: queryPositiveInt(query.location_id), page: queryPositiveInt(query.page) ?? 1 }
}
export const locationOnlyActiveFilterCount = (filters: LocationOnlyFilters) => Number(!!filters.locationId)
export function locationOnlyParams(filters: LocationOnlyFilters): LocationOnlyParams {
  return { ...(filters.locationId ? { location_id: filters.locationId } : {}), limit: INVENTORY_PAGE_SIZE, offset: offsetOf(filters.page) }
}

// ---- locations -----------------------------------------------------------------------------------------------------

export const LOCATION_USAGES = InventoryLocationUsageSchema.options
export interface LocationFilters { q: string; usage: InventoryLocationUsage | null; archived: boolean; page: number }
export interface LocationParams { q?: string; usage?: InventoryLocationUsage; archived?: true; limit: number; offset: number }

export function locationFiltersFromQuery(query: Record<string, unknown>): LocationFilters {
  return {
    q: queryText(query.q) ?? '',
    usage: enumFilter(query.usage, LOCATION_USAGES),
    archived: queryText(query.archived) === 'true',
    page: queryPositiveInt(query.page) ?? 1,
  }
}
export const locationActiveFilterCount = (filters: LocationFilters) => Number(!!filters.q) + Number(!!filters.usage) + Number(filters.archived)
export function locationParams(filters: LocationFilters): LocationParams {
  return {
    ...(filters.q ? { q: filters.q } : {}),
    ...(filters.usage ? { usage: filters.usage } : {}),
    ...(filters.archived ? { archived: true as const } : {}),
    limit: INVENTORY_PAGE_SIZE, offset: offsetOf(filters.page),
  }
}

/** Every internal, live location (the choices of a transfer, a count or a scrap): one request, bounded by the server. */
export const LOCATION_CHOICES_PARAMS = { usage: 'internal', limit: 200, offset: 0 } as const
