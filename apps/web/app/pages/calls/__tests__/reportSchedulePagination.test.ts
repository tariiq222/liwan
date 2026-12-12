import { computed, ref } from 'vue'
import type { TelephonyReportScheduleList } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useReportSchedules } from '../../../composables/telephony/useReportSchedules'

vi.mock('@tanstack/vue-query', () => ({ useQuery: (options: unknown) => options }))
type Query = { queryFn: (context: { signal?: AbortSignal }) => Promise<TelephonyReportScheduleList> }
const schedule = (id: number) => ({ id, name: `Report ${id}`, frequency: 'daily' as const, time: '08:00', timezone: 'Asia/Riyadh', queue: null, recipients: [{ id: 7, name: 'Nora' }], active: false, nextRunAt: null, lastRunAt: null, lastStatus: 'never' as const })
afterEach(() => vi.unstubAllGlobals())
function query(api: (path: string, options: { query?: { limit: number; offset: number }; signal?: AbortSignal }) => Promise<TelephonyReportScheduleList>) {
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useApi', () => ({ $api: api }))
  return useReportSchedules(ref(true)) as unknown as Query
}
describe('report schedule list pagination', () => {
  it('includes older schedules from page two so direct edit lookup finds them', async () => {
    const api = vi.fn(async (_path: string, options: { query?: { limit: number; offset: number } }) => ({ items: options.query?.offset === 2 ? [schedule(5)] : [schedule(10), schedule(9)], total: 3 }))
    const controller = new AbortController()
    const result = await query(api).queryFn({ signal: controller.signal })
    expect(result.items.map(item => item.id)).toEqual([10, 9, 5])
    expect(result.items.find(item => item.id === 5)?.name).toBe('Report 5')
    expect(api.mock.calls.map(([, options]) => options.query)).toEqual([{ limit: 100, offset: 0 }, { limit: 100, offset: 2 }])
    expect(api.mock.calls.every(([, options]) => (options as { signal?: AbortSignal }).signal === controller.signal)).toBe(true)
  })
  it('stops when the server returns no next rows even if total promises more', async () => {
    const api = vi.fn(async (_path: string, options: { query?: { limit: number; offset: number } }) => ({ items: options.query?.offset === 1 ? [] : [schedule(10)], total: 20 }))
    const result = await query(api).queryFn({})
    expect(result.items.map(item => item.id)).toEqual([10])
    expect(result.total).toBe(20)
    expect(api).toHaveBeenCalledTimes(2)
  })
})
