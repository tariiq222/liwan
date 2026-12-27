import { ref } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'

// Startup must work without evaluating the application editors and their query graphs.
vi.mock('../../composables/useAdminUsers', () => { throw new Error('admin editor loaded at startup') })
vi.mock('../../composables/finance/useFinanceSetup', () => { throw new Error('fiscal setup loaded at startup') })
vi.mock('@/composables/finance/useFinanceSettings', () => { throw new Error('finance settings loaded at startup') })

afterEach(() => vi.unstubAllGlobals())

it('registers access refresh without loading the admin editor', async () => {
  vi.stubGlobal('defineNuxtPlugin', (plugin: unknown) => plugin)
  const { default: plugin } = await import('../access-refresh.client')
  expect(plugin).toMatchObject({ name: 'access-refresh', dependsOn: ['vue-query'] })
})

it('owns the finance identity watcher without loading fiscal setup', async () => {
  vi.stubGlobal('defineNuxtPlugin', (plugin: unknown) => plugin)
  const me = ref({ id: 7, company: { id: 3 } })
  vi.stubGlobal('useMe', () => ({ me }))
  const { default: plugin } = await import('../finance-identity')
  let stop!: () => void
  const result = await plugin.setup!({ vueApp: { onUnmount: (callback: () => void) => { stop = callback } } } as never)
  try {
    me.value = { id: 8, company: { id: 3 } }
    expect(result?.provide?.financeIdentityGeneration.value).toBe(1)
    stop()
    me.value = { id: 9, company: { id: 3 } }
    expect(result?.provide?.financeIdentityGeneration.value).toBe(1)
  } finally {
    stop?.()
  }
})

it('skips public route section loading without loading finance settings', async () => {
  vi.stubGlobal('defineNuxtRouteMiddleware', (middleware: unknown) => middleware)
  const { default: middleware } = await import('../../middleware/01.finance-sections.global')
  await expect(middleware({ meta: { access: 'public' } } as never, {} as never)).resolves.toBeUndefined()
})

it('waits for identity and section switches before finishing a private navigation', async () => {
  vi.stubGlobal('defineNuxtRouteMiddleware', (middleware: unknown) => middleware)
  const { default: middleware } = await import('../../middleware/01.finance-sections.global')
  let resolveIdentity!: () => void
  const ready = new Promise<void>((resolve) => { resolveIdentity = resolve })
  let resolveSections!: (body: unknown) => void
  const request = vi.fn(() => new Promise((resolve) => { resolveSections = resolve }))
  const me = ref({ id: 7, company: { id: 3 }, capabilities: ['finance.invoices.read'], entitlements: { 'finance.enabled': true } })
  const state = ref<{ owner: string; switches: Record<string, boolean> } | null>(null)
  vi.stubGlobal('useMe', () => ({ me, ready }))
  vi.stubGlobal('useRequestFetch', () => request)
  vi.stubGlobal('useState', () => state)
  let finished = false
  const navigation = Promise.resolve(middleware({ meta: {} } as never, {} as never)).then(() => { finished = true })
  expect(request).not.toHaveBeenCalled()
  resolveIdentity()
  await Promise.resolve()
  expect(request).toHaveBeenCalledExactlyOnceWith('/api/v1/finance/sections', { retry: 0, headers: { 'X-Liwan-Expected-Company-Id': '3' } })
  expect(finished).toBe(false)
  resolveSections({ modules: { assets: true, budgets: false, analytic: false, multi_currency: false, recurring: false, cheques: false, approvals: false } })
  await navigation
  expect(state.value).toMatchObject({ owner: '7:3', switches: { 'finance.budgets': false, 'finance.assets': true } })
})
