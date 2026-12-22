import { ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { HelpdeskRequestAnswerSchema } from '@liwan/contracts'
import { helpdeskRequestErrorKey, helpdeskRequestKeys, useHelpdeskRequest } from '../useHelpdeskRequest'

const mocks = vi.hoisted(() => ({ api: vi.fn() }))

// A vue-query stand-in with the parts the composable reads: the config query's options and state, and a mutation that
// runs its function and keeps the answer or the error.
const queries = vi.hoisted(() => ({ options: undefined as any, data: undefined as any, loading: undefined as any }))
vi.mock('@tanstack/vue-query', async () => {
  const { ref } = await import('vue')
  return {
    useQuery: (options: unknown) => {
      queries.options = options
      queries.data = ref(undefined)
      queries.loading = ref(false)
      return { data: queries.data, isLoading: queries.loading }
    },
    useMutation: (options: { mutationFn: (input: unknown) => Promise<unknown> }) => {
      const data = ref<unknown>(undefined)
      const error = ref<unknown>(null)
      const isPending = ref(false)
      return {
        data, error, isPending,
        mutateAsync: async (input: unknown) => {
          isPending.value = true
          error.value = null
          try { data.value = await options.mutationFn(input); return data.value } catch (cause) { error.value = cause; throw cause } finally { isPending.value = false }
        },
        reset: () => { data.value = undefined; error.value = null },
      }
    },
  }
})

const answer = { ticket_number: 'TCK-1', follow_up_url: 'https://support.example.com/t/1', next_step: 'We will reply.' }

function setup(hydrated = true, back?: unknown) {
  vi.stubGlobal('useApi', () => ({ $api: mocks.api }))
  vi.stubGlobal('useRoute', () => ({ fullPath: '/tasks?view=board' }))
  vi.stubGlobal('useRouter', () => ({ options: { history: { state: { back } } } }))
  vi.stubGlobal('useHydrated', () => ref(hydrated))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  return useHelpdeskRequest()
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('configured', () => {
  it('is false while loading, after a failure and until the server says true', () => {
    const request = setup()
    expect(request.configured.value).toBe(false)
    queries.data.value = { configured: false }
    expect(request.configured.value).toBe(false)
    queries.data.value = { configured: true }
    expect(request.configured.value).toBe(true)
  })

  it('reads the config route after hydration, once, and keeps it five minutes', async () => {
    setup()
    expect(queries.options.queryKey).toEqual(helpdeskRequestKeys.config)
    expect(queries.options.enabled.value).toBe(true)
    expect(queries.options.retry).toBe(false)
    expect(queries.options.staleTime).toBe(5 * 60_000)
    mocks.api.mockResolvedValue({ configured: true })
    const signal = new AbortController().signal
    await queries.options.queryFn({ signal })
    expect(mocks.api).toHaveBeenCalledWith('/api/feedback/config', { signal })
  })

  it('makes no request before hydration and reports loading until then', () => {
    const request = setup(false)
    expect(queries.options.enabled.value).toBe(false)
    expect(request.configLoading.value).toBe(true)
  })
})

describe('submit', () => {
  it('sends exactly the five fields, the page defaulting to the current route when there is no previous page', async () => {
    const request = setup()
    mocks.api.mockResolvedValue(answer)
    const result = await request.submit({ type: 'issue', subject: 'Subject', body: 'Body' })
    expect(mocks.api).toHaveBeenCalledWith('/api/feedback', { method: 'POST', body: { type: 'issue', subject: 'Subject', body: 'Body', page: '/tasks' }, schema: HelpdeskRequestAnswerSchema })
    expect(result).toEqual(answer)
    expect(request.answer.value).toEqual(answer)
    expect(request.errorKey.value).toBeNull()
  })

  it('sends the page the user came from, and falls back for anything that is not a local path', async () => {
    mocks.api.mockResolvedValue(answer)
    await setup(true, '/crm/leads?stage=won').submit({ type: 'issue', subject: 'S', body: 'B' })
    await setup(true, 'https://evil.test/x').submit({ type: 'issue', subject: 'S', body: 'B' })
    await setup(true, '/' + 'a'.repeat(3000)).submit({ type: 'issue', subject: 'S', body: 'B' })
    await setup().submit({ type: 'issue', subject: 'S', body: 'B', page: 'no-slash' })
    const pages = mocks.api.mock.calls.map(call => call[1].body.page)
    expect(pages[0]).toBe('/crm/leads')
    expect(pages[1]).toBe('/tasks')
    expect(pages[2]).toHaveLength(2048)
    expect(pages[3]).toBe('/')
  })

  it('sends the path of the page only, without query or fragment', async () => {
    mocks.api.mockResolvedValue(answer)
    await setup().submit({ type: 'issue', subject: 'S', body: 'B' })
    await setup().submit({ type: 'issue', subject: 'S', body: 'B', page: '/crm/leads#token=secret' })
    expect(mocks.api.mock.calls.map(call => call[1].body.page)).toEqual(['/tasks', '/crm/leads'])
  })

  it('sends the application and an explicit page when given, and never an identity field', async () => {
    const request = setup()
    mocks.api.mockResolvedValue(answer)
    await request.submit({ type: 'feedback', subject: 'S', body: 'B', application: 'crm', page: '/crm/leads', ...({ user: { name: 'x' }, tenant: 'y' } as object) } as never)
    const body = mocks.api.mock.calls[0]![1].body
    expect(body).toEqual({ type: 'feedback', subject: 'S', body: 'B', application: 'crm', page: '/crm/leads' })
    expect(Object.keys(body).sort()).toEqual(['application', 'body', 'page', 'subject', 'type'])
  })

  it('answers undefined and names the failure by key instead of throwing', async () => {
    const request = setup()
    mocks.api.mockRejectedValue({ status: 502, code: 'feedback_unavailable' })
    expect(await request.submit({ type: 'feedback', subject: 'S', body: 'B' })).toBeUndefined()
    expect(request.errorKey.value).toBe('helpdeskRequest.errors.unavailable')
    expect(request.errorMessage.value).toBe('helpdeskRequest.errors.unavailable')
    expect(request.answer.value).toBeNull()
    request.reset()
    expect(request.errorKey.value).toBeNull()
  })
})

describe('helpdeskRequestErrorKey', () => {
  it.each([
    [{ status: 429, code: 'rate_limited' }, 'rateLimited'],
    [{ status: 429, code: 'http_error' }, 'rateLimited'],
    [{ status: 422, code: 'invalid', field: 'subject' }, 'invalid'],
    [{ status: 422, code: 'http_error' }, 'invalid'],
    [{ status: 422, code: 'email_required' }, 'emailRequired'],
    [{ status: 403, code: 'forbidden' }, 'forbidden'],
    [{ status: 403, code: 'http_error' }, 'forbidden'],
    [{ status: 502, code: 'feedback_unavailable' }, 'unavailable'],
    [{ status: 404, code: 'not_found' }, 'unavailable'],
    [{ status: 401, code: 'unauthorized' }, 'unavailable'],
    [new Error('network'), 'unavailable'],
    [undefined, 'unavailable'],
  ])('maps %j to %s', (error, key) => {
    expect(helpdeskRequestErrorKey(error)).toBe(`helpdeskRequest.errors.${key}`)
  })
})
