import { describe, expect, it, vi } from 'vitest'
import { createRouteLocaleLoader } from '../routeLocaleLoader'

const route = (page: string) => ({ matched: [{ meta: { liwanLocalePage: page } }] })
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(done => { resolve = done })
  return { promise, resolve }
}

describe('request scoped route locale loader', () => {
  it('loads only the active route and fallback before first render, then reuses its own loads', async () => {
    const load = vi.fn(async () => ({ default: { tasks: { title: 'Tasks' } } }))
    const finance = vi.fn()
    const merge = vi.fn()
    const loader = createRouteLocaleLoader({ pages: { 'pages/tasks.vue': ['tasks'] }, loaders: { 'en/tasks': load, 'ar/tasks': load, 'en/finance': finance }, merge, fallback: () => 'ar' })
    await loader.ensure(route('pages/tasks.vue'), 'en')
    expect(load).toHaveBeenCalledTimes(2)
    expect(finance).not.toHaveBeenCalled()
    expect(merge.mock.calls.map(call => call[0]).sort()).toEqual(['ar', 'en'])
    await loader.ensure(route('pages/tasks.vue'), 'en')
    expect(load).toHaveBeenCalledTimes(2)
  })

  it('keeps concurrent SSR installations separate even with shared import functions', async () => {
    const pending = deferred<{ default: Record<string, unknown> }>()
    const load = vi.fn(() => pending.promise)
    const merges = [vi.fn(), vi.fn()]
    const options = { pages: { 'pages/tasks.vue': ['tasks'] }, loaders: { 'ar/tasks': load }, fallback: () => false as const }
    const a = createRouteLocaleLoader({ ...options, merge: merges[0]! })
    const b = createRouteLocaleLoader({ ...options, merge: merges[1]! })
    const work = [a.ensure(route('pages/tasks.vue'), 'ar'), b.ensure(route('pages/tasks.vue'), 'ar')]
    pending.resolve({ default: { tasks: { title: 'Tasks' } } })
    await Promise.all(work)
    expect(load).toHaveBeenCalledTimes(2)
    for (const merge of merges) expect(merge).toHaveBeenCalledOnce()
  })

  it('awaits navigation and language changes and deduplicates overlapping loads', async () => {
    const pending = deferred<{ default: Record<string, unknown> }>()
    const load = vi.fn(() => pending.promise)
    const merge = vi.fn()
    const loader = createRouteLocaleLoader({ pages: { 'pages/hr/[id].vue': ['hr'] }, loaders: { 'en/hr': load }, merge, fallback: () => false })
    const work = [loader.ensure(route('pages/hr/[id].vue'), 'en'), loader.ensure(route('pages/hr/[id].vue'), 'en')]
    expect(merge).not.toHaveBeenCalled()
    pending.resolve({ default: { hr: { title: 'People' } } })
    await Promise.all(work)
    expect(load).toHaveBeenCalledOnce()
    expect(merge).toHaveBeenCalledWith('en', { hr: { title: 'People' } })
  })

  it('preserves nested parent page messages and fails explicitly for missing loaders', async () => {
    const merge = vi.fn()
    const loader = createRouteLocaleLoader({ pages: { parent: ['tasks'], child: ['hr'] }, loaders: { 'ar/tasks': async () => ({ default: {} }) }, merge, fallback: () => false })
    await expect(loader.ensure({ matched: [{ meta: { liwanLocalePage: 'parent' } }, { meta: { liwanLocalePage: 'child' } }] }, 'ar')).rejects.toThrow('Missing locale namespace ar/hr')
  })

  it('retries a failed import on the next navigation without caching failure', async () => {
    const load = vi.fn().mockRejectedValueOnce(new Error('network')).mockResolvedValue({ default: { tasks: {} } })
    const loader = createRouteLocaleLoader({ pages: { tasks: ['tasks'] }, loaders: { 'ar/tasks': load }, merge: vi.fn(), fallback: () => false })
    await expect(loader.ensure(route('tasks'), 'ar')).rejects.toThrow('network')
    await loader.ensure(route('tasks'), 'ar')
    expect(load).toHaveBeenCalledTimes(2)
  })

  it('installs the shared shell on a source-less route without loading an application', async () => {
    const shell = vi.fn(async () => ({ default: { nav: { tasks: 'Tasks' } } }))
    const app = vi.fn()
    const loader = createRouteLocaleLoader({ pages: {}, loaders: { 'en/$shell': shell, 'en/tasks': app }, merge: vi.fn(), fallback: () => false, always: ['$shell'] })
    await loader.ensure({ matched: [] }, 'en')
    expect(shell).toHaveBeenCalledOnce()
    expect(app).not.toHaveBeenCalled()
  })

  it('clones cached JSON before a request composer can mutate it', async () => {
    const cached = { tasks: { title: 'Original' } }
    const loader = createRouteLocaleLoader({ pages: { tasks: ['tasks'] }, loaders: { 'ar/tasks': async () => ({ default: cached }) }, merge: (_code, messages) => { (messages.tasks as { title: string }).title = 'Compiled' }, fallback: () => false })
    await loader.ensure(route('tasks'), 'ar')
    expect(cached.tasks.title).toBe('Original')
  })

  it('loads the configured array or decision-map fallback without forcing Arabic', async () => {
    for (const fallback of [['en'], { ar: ['en'], default: ['en'] }] as const) {
      const merge = vi.fn()
      const load = async () => ({ default: {} })
      const loader = createRouteLocaleLoader({ pages: { tasks: ['tasks'] }, loaders: { 'ar/tasks': load, 'en/tasks': load }, merge, fallback: () => fallback })
      await loader.ensure(route('tasks'), 'ar')
      expect(merge.mock.calls.map(call => call[0]).sort()).toEqual(['ar', 'en'])
    }
  })
})
