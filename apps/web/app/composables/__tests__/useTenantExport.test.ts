import { beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, ref } from 'vue'

vi.mock('@tanstack/vue-query', () => ({ useMutation: (options: unknown) => options, useQuery: (options: unknown) => options, useQueryClient: () => ({}) }))
const { useTenantExport } = await import('../useTenantExport')

const PATH = '/api/v1/admin/tenant-export/7/download'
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
  it('asks with HEAD only, then leaves the file to the browser under the name the server gives', async () => {
    $api.mockImplementation(async () => { expect(clicked).toEqual([]) })
    await start()
    expect($api.mock.calls).toEqual([[PATH, { method: 'HEAD' }]])
    expect(clicked).toEqual([{ href: PATH, download: '' }])
  })
  it('starts nothing when the server refuses', async () => {
    const refusal = Object.assign(new Error('x'), { status: 429 })
    $api.mockRejectedValue(refusal)
    await expect(start()).rejects.toBe(refusal)
    expect(clicked).toEqual([])
  })
})
