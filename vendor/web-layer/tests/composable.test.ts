import { describe, expect, it, vi } from 'vitest'
import { z } from 'zod'

const calls = vi.hoisted(() => ({ fetch: [] as Array<{ url: string; options?: Record<string, unknown> }>, asyncData: [] as Array<{ key: string; lazy?: boolean }> }))
vi.mock('nuxt/app', () => ({
  useRequestFetch: () => async (url: string, options?: Record<string, unknown>) => {
    calls.fetch.push({ url, options })
    return url.includes('/deletion/withdraw') ? { deletion: null } : { id: 1 }
  },
  useAsyncData: (key: () => string, run: () => Promise<unknown>, options: { lazy?: boolean }) => {
    calls.asyncData.push({ key: key(), lazy: options.lazy })
    return run()
  },
}))

describe('usePlatformCenterApi', () => {
  it('fetches the route with its query, parses the answer with the schema and keys it by URL', async () => {
    const { usePlatformCenterApi } = await import('../app/composables/usePlatformCenterApi')
    const result = await usePlatformCenterApi('/workspaces', z.object({ id: z.number() }), { query: { page: 2 }, lazy: true })
    expect(result).toEqual({ id: 1 })
    expect(calls.fetch[0]!.url).toBe('/api/platform-center/workspaces?page=2')
    expect(calls.asyncData[0]).toEqual({ key: 'platform-center:/api/platform-center/workspaces?page=2', lazy: true })
  })

  it('rejects an answer the schema does not accept', async () => {
    const { usePlatformCenterApi } = await import('../app/composables/usePlatformCenterApi')
    await expect(usePlatformCenterApi('/workspaces', z.object({ id: z.string() }))).rejects.toThrow()
  })
})

describe('usePlatformCenterWithdraw', () => {
  it('posts the reason and nothing else to the customer\'s withdraw route', async () => {
    const { usePlatformCenterWithdraw } = await import('../app/composables/usePlatformCenterApi')
    const result = await usePlatformCenterWithdraw()('11111111-2222-4333-8444-555555555555', 'asked to stop')
    expect(result).toEqual({ deletion: null })
    const call = calls.fetch.at(-1)!
    expect(call.url).toBe('/api/platform-center/workspaces/11111111-2222-4333-8444-555555555555/deletion/withdraw')
    expect(call.options).toEqual({ method: 'POST', body: { reason: 'asked to stop' } })
  })
})
