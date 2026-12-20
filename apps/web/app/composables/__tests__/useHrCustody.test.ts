import { describe, expect, it, vi } from 'vitest'
import { QueryClient } from '@tanstack/vue-query'
import type { HrCustody } from '@liwan/contracts'
import { ApiError } from '../useApi'
import { hrCustodyKeys } from '../useHrExpenses'
import { cancelHrCustody, closeHrCustody, createHrCustody, hrCustodyQuery, issueHrCustody, patchHrCustody, returnHrCustody } from '../useHrCustody'

const custody = (over: Partial<HrCustody> = {}): HrCustody => ({
  id: 4, name: 'CUS/0004', employee: { id: 7, name: 'Noura' }, amount: 1000, purpose: 'Site visits', state: 'draft', issued_at: null,
  balance: 1000, currency: 'SAR', returns: [], allowed_actions: ['edit', 'cancel'], finance: null, revision: 1, ...over,
})

describe('hrCustodyQuery', () => {
  it('drops unset filters, sends mine as 1 and clamps paging', () => {
    expect(hrCustodyQuery({ state: 'all' })).toEqual({ state: undefined, employee_id: undefined, mine: undefined, limit: 25, offset: 0 })
    expect(hrCustodyQuery({ state: 'issued', employeeId: 7, mine: true, limit: 900, offset: -1 })).toEqual({ state: 'issued', employee_id: 7, mine: '1', limit: 100, offset: 0 })
  })
})

describe('the custody writes', () => {
  it('create a draft, replace the detail and refresh the custody lists', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    const created = custody({ id: 9 })
    const api = vi.fn().mockResolvedValue(created)
    const body = { employee_id: 7, amount: 1000, purpose: 'Site visits' }
    await createHrCustody(api, qc, body)
    expect(api).toHaveBeenCalledWith('/api/v1/hr/expenses/custody', { method: 'POST', body, schema: expect.anything() })
    expect(qc.getQueryData(hrCustodyKeys.detail(9))).toEqual(created)
    expect(spy).toHaveBeenCalledWith({ queryKey: hrCustodyKeys.all })
  })

  it('send every step to its own route with the revision it read', async () => {
    const qc = new QueryClient()
    const api = vi.fn().mockResolvedValue(custody())
    await patchHrCustody(api, qc, 4, { purpose: 'Trips', revision: 2 })
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/custody/4', { method: 'PATCH', body: { purpose: 'Trips', revision: 2 }, schema: expect.anything() })
    await cancelHrCustody(api, qc, 4, 2)
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/custody/4/cancel', { method: 'POST', body: { revision: 2 }, schema: expect.anything() })
    await issueHrCustody(api, qc, 4, { revision: 2, journal_id: 3, date: '2026-12-10' })
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/custody/4/issue', { method: 'POST', body: { revision: 2, journal_id: 3, date: '2026-12-10' }, schema: expect.anything() })
    await returnHrCustody(api, qc, 4, { revision: 3, journal_id: 3, date: '2026-12-12', amount: 250, note: 'Unused' })
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/custody/4/returns', { method: 'POST', body: { revision: 3, journal_id: 3, date: '2026-12-12', amount: 250, note: 'Unused' }, schema: expect.anything() })
    await closeHrCustody(api, qc, 4, 4)
    expect(api).toHaveBeenLastCalledWith('/api/v1/hr/expenses/custody/4/close', { method: 'POST', body: { revision: 4 }, schema: expect.anything() })
  })

  it('refresh the custody on a 409 and let the caller read the error', async () => {
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    const conflict = new ApiError(409, 'conflict', 'stale')
    await expect(closeHrCustody(vi.fn().mockRejectedValue(conflict), qc, 4, 1)).rejects.toBe(conflict)
    expect(spy).toHaveBeenCalledWith({ queryKey: hrCustodyKeys.all })
  })
})
