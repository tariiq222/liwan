import { beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, ref } from 'vue'

vi.mock('@tanstack/vue-query', () => ({
  useMutation: (options: unknown) => options,
  // As the library: a refetch swallows the failure unless the caller asks for it.
  useQuery: ({ queryFn }: { queryFn: (context: object) => Promise<unknown> }) => ({
    refetch: async ({ throwOnError }: { throwOnError?: boolean } = {}) => { try { await queryFn({}) } catch (error) { if (throwOnError) throw error } },
  }),
  useQueryClient: () => ({}),
}))
const { useTenantExport } = await import('../useTenantExport')

const LIST = '/api/v1/admin/tenant-export'
const PATH = `${LIST}/7/download`
const calls = () => $api.mock.calls.map(([path, options]) => `${options.method ?? 'GET'} ${path}`)
const $api = vi.fn()
const clicked: { href: string; download: string }[] = []
const start = () => (useTenantExport(true).download as unknown as { mutationFn: (id: number) => Promise<void> }).mutationFn(7)

beforeEach(() => {
  $api.mockReset()
  clicked.length = 0
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useMe', () => ({ me: ref(null) }))
  vi.stubGlobal('useApi', () => ({ $api }))
  vi.stubGlobal('document', {
    createElement: () => { const link = { href: '', download: 'unset', click: () => clicked.push({ href: link.href, download: link.download }), remove: () => {} }; return link },
    body: { append: () => {} },
  })
})

describe('useTenantExport download', () => {
  it('reads the list, asks with HEAD, then leaves the file to the browser under the name the server gives', async () => {
    $api.mockImplementation(async () => { expect(clicked).toEqual([]) })
    await start()
    expect(calls()).toEqual([`GET ${LIST}`, `HEAD ${PATH}`])
    expect(clicked).toEqual([{ href: PATH, download: '' }])
  })
  it('lets the list request meet an ended session, so its reason is heard and no HEAD follows', async () => {
    const ended = Object.assign(new Error('x'), { status: 403, code: 'tenant_suspended' })
    $api.mockRejectedValue(ended)
    await expect(start()).rejects.toBe(ended)
    expect(calls()).toEqual([`GET ${LIST}`])
    expect(clicked).toEqual([])
  })
  it('starts nothing when the server refuses the file', async () => {
    const refusal = Object.assign(new Error('x'), { status: 429 })
    $api.mockImplementation(async (path: string) => { if (path === PATH) throw refusal })
    await expect(start()).rejects.toBe(refusal)
    expect(clicked).toEqual([])
  })
})
