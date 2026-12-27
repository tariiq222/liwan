import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { CrmIntakeListSchema } from '@liwan/contracts'
import { useCrmIntakes } from '../useCrmIntakes'

vi.mock('@tanstack/vue-query', () => ({ useQuery: (options: unknown) => options }))
afterEach(() => vi.unstubAllGlobals())

describe('the CRM intake settings list', () => {
  it('requests disabled intakes as well, so switching one off survives reload', async () => {
    const $api = vi.fn()
    vi.stubGlobal('useApi', () => ({ $api }))
    vi.stubGlobal('useAccess', () => ({ can: () => true }))
    vi.stubGlobal('useMe', () => ({ me: ref({ id: 1 }) }))
    const query = useCrmIntakes() as unknown as { queryFn: () => Promise<unknown> }
    await query.queryFn()
    expect($api).toHaveBeenCalledWith('/api/v1/crm/intakes', { query: { active: 'all' }, schema: CrmIntakeListSchema })
  })
})
