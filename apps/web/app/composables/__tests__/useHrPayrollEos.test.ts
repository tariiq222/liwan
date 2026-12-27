import { describe, expect, it, vi } from 'vitest'
import { QueryClient } from '@tanstack/vue-query'
import type { HrSettlement } from '@liwan/contracts'
import { hrPayrollKeys } from '../useHrPayrollCompensation'
import {
  confirmHrSettlement,
  fetchHrEosEstimate,
  fetchHrSettlement,
  postHrEosProvision,
  saveHrEosCase,
  saveHrSettlement,
} from '../useHrPayrollEos'

const draft = { employee: { id: 3, name: 'ليلى' }, state: 'draft', case: 'resignation' } as HrSettlement
const confirmed = { ...draft, state: 'confirmed' } as HrSettlement

describe('end of service calls', () => {
  it('the estimate asks for the date and the case', async () => {
    const api = vi.fn().mockResolvedValue({})
    await fetchHrEosEstimate(api, 3, { date: '2026-11-30', case: 'termination' })
    expect(api).toHaveBeenCalledWith('/api/v1/hr/payroll/eos/3/estimate', { query: { date: '2026-11-30', case: 'termination' }, schema: expect.anything() })
  })

  it('an employee without a settlement answers 404: nothing recorded yet', async () => {
    const { ApiError } = await import('../useApi')
    const api = vi.fn().mockRejectedValue(new ApiError(404, 'not_found', 'x'))
    expect(await fetchHrSettlement(api, 3)).toBeNull()
    const broken = vi.fn().mockRejectedValue(new ApiError(500, 'server_error', 'x'))
    await expect(fetchHrSettlement(broken, 3)).rejects.toThrow()
  })

  it('saving PUTs the case and the open deductions and replaces the cached settlement', async () => {
    const qc = new QueryClient()
    const api = vi.fn().mockResolvedValue(draft)
    await saveHrSettlement(api, qc, 3, { case: 'resignation', open_deductions: 300, revision: 0 })
    expect(api).toHaveBeenCalledWith('/api/v1/hr/payroll/eos/3/settlement', { method: 'PUT', body: { case: 'resignation', open_deductions: 300, revision: 0 }, schema: expect.anything() })
    expect(qc.getQueryData<HrSettlement>(hrPayrollKeys.settlement(3))?.state).toBe('draft')
  })

  it('confirm stays pending until the server answers', async () => {
    const qc = new QueryClient()
    qc.setQueryData(hrPayrollKeys.settlement(3), draft)
    let answer!: (value: HrSettlement) => void
    const api = vi.fn(() => new Promise<HrSettlement>((resolve) => { answer = resolve }))
    const pending = confirmHrSettlement(api as never, qc, 3, 2)
    await Promise.resolve()
    expect(api).toHaveBeenCalledWith('/api/v1/hr/payroll/eos/3/settlement/confirm', { method: 'POST', body: { revision: 2 }, schema: expect.anything() })
    expect(qc.getQueryData<HrSettlement>(hrPayrollKeys.settlement(3))?.state).toBe('draft')
    answer(confirmed)
    await pending
    expect(qc.getQueryData<HrSettlement>(hrPayrollKeys.settlement(3))?.state).toBe('confirmed')
  })

  it('a refused confirm leaves the cached settlement untouched', async () => {
    const qc = new QueryClient()
    qc.setQueryData(hrPayrollKeys.settlement(3), draft)
    const api = vi.fn().mockRejectedValue(new Error('transition_forbidden'))
    await expect(confirmHrSettlement(api, qc, 3, 2)).rejects.toThrow('transition_forbidden')
    expect(qc.getQueryData<HrSettlement>(hrPayrollKeys.settlement(3))?.state).toBe('draft')
  })

  it.each([
    ['save', (api: never, qc: QueryClient) => saveHrSettlement(api, qc, 3, { case: 'resignation', open_deductions: 0, revision: 1 })],
    ['confirmation', (api: never, qc: QueryClient) => confirmHrSettlement(api, qc, 3, 1)],
  ])('a read that started before the %s and answers after it does not bring the old revision back', async (_name, write) => {
    const qc = new QueryClient()
    const queryKey = hrPayrollKeys.settlement(3)
    const older = { ...draft, revision: 1 }
    qc.setQueryData(queryKey, older)
    let answerRead!: (value: HrSettlement) => void
    const read = qc.fetchQuery({ queryKey, queryFn: () => new Promise<HrSettlement>((resolve) => { answerRead = resolve }) }).catch(() => null)
    let revisionOnceCancelled: number | undefined
    const cancel = qc.cancelQueries.bind(qc)
    vi.spyOn(qc, 'cancelQueries').mockImplementation(async (...args) => {
      await cancel(...args)
      revisionOnceCancelled = qc.getQueryData<HrSettlement>(queryKey)?.revision
    })
    await write(vi.fn().mockResolvedValue({ ...draft, revision: 2 }) as never, qc)
    answerRead(older)
    await read
    // The answer is stored only once the cancellation is over.
    expect(revisionOnceCancelled).toBe(1)
    expect(qc.cancelQueries).toHaveBeenCalledWith({ queryKey, exact: true })
    expect(qc.getQueryData<HrSettlement>(queryKey)?.revision).toBe(2)
  })

  it('a case mapping PUT refreshes the mapping list', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    const api = vi.fn().mockResolvedValue({ departure_reason: { id: 2, name: 'x' }, case: 'no_award', revision: 1 })
    await saveHrEosCase(api, qc, { departure_reason_id: 2, case: 'no_award', revision: 0 })
    expect(api).toHaveBeenCalledWith('/api/v1/hr/payroll/eos-cases', { method: 'PUT', body: { departure_reason_id: 2, case: 'no_award', revision: 0 }, schema: expect.anything() })
    expect(spy).toHaveBeenCalledWith({ queryKey: hrPayrollKeys.eosCases })
  })

  it('the provision POSTs the month and refreshes the provisions and the runs', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    const api = vi.fn().mockResolvedValue({ month: '2026-10', entry_id: 9, entry_name: 'JE', amount: 5 })
    await postHrEosProvision(api, qc, '2026-10')
    expect(api).toHaveBeenCalledWith('/api/v1/hr/payroll/eos-provisions', { method: 'POST', body: { month: '2026-10' }, schema: expect.anything() })
    expect(spy).toHaveBeenCalledWith({ queryKey: hrPayrollKeys.eosProvisions })
    expect(spy).toHaveBeenCalledWith({ queryKey: hrPayrollKeys.runs })
  })

  it('accepts a staged draft EOS provision response when Finance approval is required', async () => {
    const qc = new QueryClient()
    const staged = { month: '2026-10', entry_id: 12, entry_name: null, amount: 500, state: 'draft' as const }
    const api = vi.fn().mockResolvedValue(staged)
    const result = await postHrEosProvision(api, qc, '2026-10')
    expect(result).toEqual(staged)
  })
})
