import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { StatementLinkSchema } from '@liwan/contracts'
import { statementLinkErrorKey, useStatementLink, type StatementLinkAction } from '../useStatementLink'

const mocks = vi.hoisted(() => ({ api: vi.fn(), data: { value: undefined as unknown }, error: { value: null as unknown } }))
vi.mock('@tanstack/vue-query', async original => ({
  ...await original<object>(),
  useQuery: (options: object) => ({ ...options, data: mocks.data, error: mocks.error }),
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({}),
}))

type Result = {
  shown: { value: boolean }
  writable: { value: boolean }
  query: { queryFn: () => Promise<unknown> }
  write: { mutationFn: (action: StatementLinkAction) => Promise<unknown> }
}

const PATH = '/api/v1/payments/statements/5'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  mocks.data.value = undefined
  mocks.error.value = null
})

const read = (data: unknown, error: unknown) => {
  vi.stubGlobal('useApi', () => ({ $api: mocks.api }))
  vi.stubGlobal('useMe', () => ({ me: ref({ capabilities: ['payments.links.manage'] }) }))
  mocks.data.value = data
  mocks.error.value = error
  return (useStatementLink(5) as unknown as Result).shown.value
}

describe('useStatementLink', () => {
  it('keeps an existing link readable while the tenant is read-only', () => {
    vi.stubGlobal('useApi', () => ({ $api: mocks.api }))
    vi.stubGlobal('useMe', () => ({ me: ref({
      capabilities: ['payments.links.manage'],
      platform: { readable_features: ['payments.enabled'], writable_features: [], read_only: true },
    }) }))
    const link = useStatementLink(5) as unknown as Result
    expect(link.shown.value).toBe(true)
    expect(link.writable.value).toBe(false)
  })

  it('reads, issues, replaces and withdraws the link of one customer', async () => {
    vi.stubGlobal('useApi', () => ({ $api: mocks.api }))
    vi.stubGlobal('useMe', () => ({ me: ref(null) }))
    const { query, write } = useStatementLink(5) as unknown as Result
    await query.queryFn()
    expect(mocks.api).toHaveBeenLastCalledWith(PATH, { schema: StatementLinkSchema })
    for (const [action, path, method] of [['issue', PATH, 'POST'], ['rotate', `${PATH}/rotate`, 'POST'], ['revoke', PATH, 'DELETE']] as const) {
      await write.mutationFn(action)
      expect(mocks.api).toHaveBeenLastCalledWith(path, { method, schema: StatementLinkSchema })
    }
  })

  it('hides the card when the read is refused for lack of access, and only then', () => {
    expect(read(undefined, null)).toBe(true)
    expect(read(undefined, { code: 'link_access_required' })).toBe(false)
    expect(read(undefined, { code: 'unavailable' })).toBe(true)
    expect(read({ path: null }, { code: 'link_access_required' })).toBe(true)
    expect(read({ customer_id: 5, issued_at: '2026-10-31T10:15:00Z', path: null, can_issue: false }, null)).toBe(true)
  })

  it('words the refusals it knows and leaves the rest to the server', () => {
    expect(statementLinkErrorKey({ code: 'statement_off' })).toBe('payments.statementLink.errors.off')
    expect(statementLinkErrorKey({ code: 'link_access_required' })).toBe('payments.statementLink.errors.accessRequired')
    expect(statementLinkErrorKey({ code: 'not_found' })).toBeNull()
  })
})
