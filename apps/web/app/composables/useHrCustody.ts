import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/vue-query'
import {
  HrCustodyListSchema,
  HrCustodySchema,
  type HrCustody,
  type HrCustodyCreate,
  type HrCustodyIssue,
  type HrCustodyPatch,
  type HrCustodyReturnCreate,
  type HrCustodyState,
} from '@liwan/contracts'
import { hrCustodyKeys, isHrExpenseConflict, type HrCustodyQuery } from './useHrExpenses'

type Api = ReturnType<typeof useApi>['$api']

/** The page size the custody list asks for; the server caps it at 200. */
export const HR_CUSTODY_PAGE_SIZE = 25
const MAX_LIMIT = 100
const CUSTODY_PATH = '/api/v1/hr/expenses/custody'

export interface HrCustodyInput {
  state?: HrCustodyState | 'all'
  employeeId?: number | null
  mine?: boolean
  limit?: number
  offset?: number
}

/** The query string of one custody list request: unset filters are absent and paging is clamped. */
export function hrCustodyQuery(input: HrCustodyInput): HrCustodyQuery {
  const asked = input.limit
  const limit = Number.isFinite(asked) && (asked as number) > 0 ? Math.min(Math.trunc(asked as number), MAX_LIMIT) : HR_CUSTODY_PAGE_SIZE
  const offset = Number.isInteger(input.offset) && (input.offset as number) > 0 ? (input.offset as number) : 0
  return {
    state: input.state && input.state !== 'all' ? input.state : undefined,
    employee_id: input.employeeId ?? undefined,
    mine: input.mine ? '1' : undefined,
    limit,
    offset,
  }
}

/** A write answers with the full custody: replace it in the cache, then refresh every custody list. */
function replaceCustody(qc: QueryClient, custody: HrCustody) {
  qc.setQueryData(hrCustodyKeys.detail(custody.id), custody)
  void qc.invalidateQueries({ queryKey: hrCustodyKeys.all })
}

/** A 409 means the cached revision is stale: refresh the custody, then let the caller show the message. */
async function refreshOnConflict<T>(qc: QueryClient, run: () => Promise<T>): Promise<T> {
  try {
    return await run()
  } catch (error) {
    if (isHrExpenseConflict(error)) void qc.invalidateQueries({ queryKey: hrCustodyKeys.all })
    throw error
  }
}

function writeCustody($api: Api, qc: QueryClient, path: string, method: 'POST' | 'PATCH', body: object) {
  return refreshOnConflict(qc, async () => {
    const custody = await $api(path, { method, body, schema: HrCustodySchema })
    replaceCustody(qc, custody)
    return custody
  })
}

export async function createHrCustody($api: Api, qc: QueryClient, body: HrCustodyCreate) {
  const custody = await $api(CUSTODY_PATH, { method: 'POST', body, schema: HrCustodySchema })
  replaceCustody(qc, custody)
  return custody
}

export const patchHrCustody = ($api: Api, qc: QueryClient, id: number, body: HrCustodyPatch) =>
  writeCustody($api, qc, `${CUSTODY_PATH}/${id}`, 'PATCH', body)
export const cancelHrCustody = ($api: Api, qc: QueryClient, id: number, revision: number) =>
  writeCustody($api, qc, `${CUSTODY_PATH}/${id}/cancel`, 'POST', { revision })
export const issueHrCustody = ($api: Api, qc: QueryClient, id: number, body: HrCustodyIssue) =>
  writeCustody($api, qc, `${CUSTODY_PATH}/${id}/issue`, 'POST', body)
export const returnHrCustody = ($api: Api, qc: QueryClient, id: number, body: HrCustodyReturnCreate) =>
  writeCustody($api, qc, `${CUSTODY_PATH}/${id}/returns`, 'POST', body)
export const closeHrCustody = ($api: Api, qc: QueryClient, id: number, revision: number) =>
  writeCustody($api, qc, `${CUSTODY_PATH}/${id}/close`, 'POST', { revision })

/** The custody list. The server answers 409 `custody_off` while the company has custody switched off, which the page reads as its empty state. */
export function useHrCustodyList(input: MaybeRefOrGetter<HrCustodyInput>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => hrCustodyKeys.list(hrCustodyQuery(toValue(input)))),
    placeholderData: keepPreviousData,
    enabled: computed(() => toValue(enabled)),
    retry: false,
    queryFn: () => $api(CUSTODY_PATH, { query: { ...hrCustodyQuery(toValue(input)) }, schema: HrCustodyListSchema }),
  })
}

export function useHrCustody(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => hrCustodyKeys.detail(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: () => $api(`${CUSTODY_PATH}/${toValue(id)}`, { schema: HrCustodySchema }),
  })
}

export function useCreateHrCustody() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: (body: HrCustodyCreate) => createHrCustody($api, qc, body) })
}

export function usePatchHrCustody() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: ({ id, body }: { id: number; body: HrCustodyPatch }) => patchHrCustody($api, qc, id, body) })
}

export function useCancelHrCustody() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: ({ id, revision }: { id: number; revision: number }) => cancelHrCustody($api, qc, id, revision) })
}

export function useIssueHrCustody() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: ({ id, body }: { id: number; body: HrCustodyIssue }) => issueHrCustody($api, qc, id, body) })
}

export function useReturnHrCustody() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: ({ id, body }: { id: number; body: HrCustodyReturnCreate }) => returnHrCustody($api, qc, id, body) })
}

export function useCloseHrCustody() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: ({ id, revision }: { id: number; revision: number }) => closeHrCustody($api, qc, id, revision) })
}
