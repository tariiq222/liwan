import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { StatementLinkSchema } from '@liwan/contracts'
import { statementLinkErrorKey, useStatementLink, type StatementLinkAction } from '../useStatementLink'

const mocks = vi.hoisted(() => ({ api: vi.fn() }))
vi.mock('@tanstack/vue-query', async original => ({
  ...await original<object>(),
  useQuery: (options: unknown) => options,
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({}),
}))

type Result = {
  query: { queryFn: () => Promise<unknown> }
  write: { mutationFn: (action: StatementLinkAction) => Promise<unknown> }
}

const PATH = '/api/v1/payments/statements/5'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('useStatementLink', () => {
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

  it('words the refusals it knows and leaves the rest to the server', () => {
    expect(statementLinkErrorKey({ code: 'statement_off' })).toBe('payments.statementLink.errors.off')
    expect(statementLinkErrorKey({ code: 'link_access_required' })).toBe('payments.statementLink.errors.accessRequired')
    expect(statementLinkErrorKey({ code: 'not_found' })).toBeNull()
  })
})
