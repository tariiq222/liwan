import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  InventoryAdjustmentListSchema, InventoryLocationListSchema, InventoryLocationSchema, InventoryMoveListSchema, InventoryPickingDetailSchema,
  InventoryPickingListSchema, InventoryScrapListSchema, InventoryScrapSchema, InventoryStockListSchema, InventoryWarehouseListSchema,
  type InventoryAdjustmentCreate, type InventoryLocationCreate, type InventoryLocationPatch, type InventoryPickingCreate,
  type InventoryPickingValidate, type InventoryScrapCreate,
} from '@liwan/contracts'
import { inventoryKeys } from './inventoryKeys'
import type { LocationOnlyParams, LocationParams, MoveParams, PickingParams, StockParams } from './inventoryListParams'
import { LOCATION_CHOICES_PARAMS } from './inventoryListParams'

const API = '/api/v1/inventory'

export function useInventoryStock(params: MaybeRefOrGetter<StockParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inventoryKeys.stock(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`${API}/stock`, { query: { ...toValue(params) }, schema: InventoryStockListSchema }),
  })
}

export function useInventoryMoves(params: MaybeRefOrGetter<MoveParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inventoryKeys.moves(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`${API}/moves`, { query: { ...toValue(params) }, schema: InventoryMoveListSchema }),
  })
}

export function useInventoryPickings(params: MaybeRefOrGetter<PickingParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inventoryKeys.pickings(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`${API}/pickings`, { query: { ...toValue(params) }, schema: InventoryPickingListSchema }),
  })
}

export function useInventoryPicking(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inventoryKeys.picking(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: () => $api(`${API}/pickings/${toValue(id)}`, { schema: InventoryPickingDetailSchema }),
  })
}

export function useInventoryAdjustments(params: MaybeRefOrGetter<LocationOnlyParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inventoryKeys.adjustments(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`${API}/adjustments`, { query: { ...toValue(params) }, schema: InventoryAdjustmentListSchema }),
  })
}

export function useInventoryScraps(params: MaybeRefOrGetter<LocationOnlyParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inventoryKeys.scraps(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`${API}/scraps`, { query: { ...toValue(params) }, schema: InventoryScrapListSchema }),
  })
}

export function useInventoryWarehouses(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: inventoryKeys.warehouses,
    enabled: computed(() => toValue(enabled)),
    queryFn: () => $api(`${API}/warehouses`, { schema: InventoryWarehouseListSchema }),
  })
}

export function useInventoryLocations(params: MaybeRefOrGetter<LocationParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inventoryKeys.locations(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`${API}/locations`, { query: { ...toValue(params) }, schema: InventoryLocationListSchema }),
  })
}

/** The internal live locations a transfer, a count or a scrap chooses among. */
export function useInventoryLocationChoices(enabled: MaybeRefOrGetter<boolean> = true) {
  return useInventoryLocations(() => ({ ...LOCATION_CHOICES_PARAMS }), enabled)
}

export function useInventoryLocation(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => inventoryKeys.location(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: () => $api(`${API}/locations/${toValue(id)}`, { schema: InventoryLocationSchema }),
  })
}

/** Every write waits for the server's answer and then refreshes the whole inventory cache: stock, ledger and documents move together. */
function useInventoryWrite<Variables, Result>(request: (variables: Variables) => Promise<Result>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: () => qc.invalidateQueries({ queryKey: inventoryKeys.all }),
  })
}

export function useCreateInventoryPicking() {
  const { $api } = useApi()
  return useInventoryWrite((body: InventoryPickingCreate) => $api(`${API}/pickings`, { method: 'POST', body, schema: InventoryPickingDetailSchema }))
}

export type PickingAction = 'confirm' | 'reserve' | 'cancel' | 'validate'

/** One transition of a picking; `validate` may carry the done quantities of a partial validation. */
export function useInventoryPickingAction() {
  const { $api } = useApi()
  return useInventoryWrite((input: { id: number; action: PickingAction; body?: InventoryPickingValidate }) =>
    $api(`${API}/pickings/${input.id}/${input.action}`, { method: 'POST', body: input.body ?? {}, schema: InventoryPickingDetailSchema }))
}

export function useCreateInventoryAdjustment() {
  const { $api } = useApi()
  return useInventoryWrite((body: InventoryAdjustmentCreate) => $api(`${API}/adjustments`, { method: 'POST', body, schema: InventoryAdjustmentListSchema }))
}

export function useCreateInventoryScrap() {
  const { $api } = useApi()
  return useInventoryWrite((body: InventoryScrapCreate) => $api(`${API}/scraps`, { method: 'POST', body, schema: InventoryScrapSchema }))
}

export function useCreateInventoryLocation() {
  const { $api } = useApi()
  return useInventoryWrite((body: InventoryLocationCreate) => $api(`${API}/locations`, { method: 'POST', body, schema: InventoryLocationSchema }))
}

export function useUpdateInventoryLocation() {
  const { $api } = useApi()
  return useInventoryWrite((input: { id: number; patch: InventoryLocationPatch }) =>
    $api(`${API}/locations/${input.id}`, { method: 'PATCH', body: input.patch, schema: InventoryLocationSchema }))
}

/** Archiving and restoring take no body; the server refuses an archive while the location holds stock or open moves. */
export function useArchiveInventoryLocation() {
  const { $api } = useApi()
  return useInventoryWrite((input: { id: number; archive: boolean }) =>
    $api(`${API}/locations/${input.id}/${input.archive ? 'archive' : 'restore'}`, { method: 'POST', body: {}, schema: InventoryLocationSchema }))
}
