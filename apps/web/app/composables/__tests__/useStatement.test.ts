import { afterEach, describe, expect, it, vi } from 'vitest'
import { CardSetupSchema, StatementCardRemovedSchema, StatementInvoiceListSchema, StatementSchema, StatementSettledSchema } from '@liwan/contracts'
import { statementKeys, useRemoveStatementCard, useSettleByCredit, useStatement, useStatementCardSetup, useStatementInvoices } from '../useStatement'

const mocks = vi.hoisted(() => ({ api: vi.fn(), invalidate: vi.fn() }))
vi.mock('@tanstack/vue-query', async original => ({
  ...await original<object>(),
  useQuery: (options: unknown) => options,
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({ invalidateQueries: mocks.invalidate }),
}))

type Options = { enabled?: { value: boolean }; queryFn: () => Promise<unknown>; mutationFn: (value: number) => Promise<unknown>; onSettled: () => unknown; retry?: boolean }

const ADDRESS = { id: 3, token: 'tok-3' }
const BASE = '/api/v1/public/payments/statements/3'

vi.stubGlobal('useApi', () => ({ $api: mocks.api }))
afterEach(() => vi.clearAllMocks())

describe('the statement portal reads', () => {
  it('reads the statement with its access token, and nothing for a malformed address', async () => {
    const query = useStatement(ADDRESS) as unknown as Options
    mocks.api.mockResolvedValue({})
    await query.queryFn()
    expect(query.retry).toBe(false)
    expect(mocks.api).toHaveBeenCalledWith(BASE, { query: { access_token: 'tok-3' }, schema: StatementSchema })
    expect((useStatement(null) as unknown as Options).enabled!.value).toBe(false)
  })

  it('pages the open invoices', async () => {
    await (useStatementInvoices(ADDRESS, true, 3) as unknown as Options).queryFn()
    expect(mocks.api).toHaveBeenCalledWith(`${BASE}/invoices`, { query: { access_token: 'tok-3', limit: 20, offset: 40, open: true }, schema: StatementInvoiceListSchema })
  })
})

describe('settling an invoice with the credit', () => {
  it('sends the token only and reads the statement again whatever the answer', async () => {
    const settle = useSettleByCredit(ADDRESS) as unknown as Options
    await settle.mutationFn(12)
    expect(mocks.api).toHaveBeenCalledWith(`${BASE}/invoices/12/settlement`, { method: 'POST', body: { access_token: 'tok-3' }, schema: StatementSettledSchema })
    settle.onSettled()
    expect(mocks.invalidate).toHaveBeenCalledWith({ queryKey: statementKeys.all(ADDRESS) })
  })
})

describe('saved cards', () => {
  it('removes one with the token and reads the statement again whatever the answer', async () => {
    const remove = useRemoveStatementCard(ADDRESS) as unknown as Options
    await remove.mutationFn(9)
    expect(mocks.api).toHaveBeenCalledWith(`${BASE}/cards/9/remove`, { method: 'POST', body: { access_token: 'tok-3' }, schema: StatementCardRemovedSchema })
    remove.onSettled()
    expect(mocks.invalidate).toHaveBeenCalledWith({ queryKey: statementKeys.all(ADDRESS) })
  })

  it('records the consent and sends no card value to LiwanOS', async () => {
    await useStatementCardSetup().begin(ADDRESS, 7)
    expect(mocks.api).toHaveBeenCalledWith(`${BASE}/card-setups`, { method: 'POST', body: { access_token: 'tok-3', provider_id: 7, consent: true }, schema: CardSetupSchema })
  })
})
