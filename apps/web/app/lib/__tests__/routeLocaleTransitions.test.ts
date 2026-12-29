import { describe, expect, it } from 'vitest'
import { createRouteLocaleLoader } from '../routeLocaleLoader'
import { createLocaleTransitions } from '../routeLocaleTransitions'

function deferred() {
  let resolve!: () => void
  let reject!: (error: Error) => void
  const promise = new Promise<void>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const route = (page: string) => ({ matched: [{ meta: { liwanLocalePage: page } }] })
const tick = async () => { await new Promise<void>(done => setTimeout(done, 0)) }
function fixture(held: string[] = []) {
  const gates = Object.fromEntries(held.map(key => [key, deferred()]))
  const installed = new Set<string>()
  const imports: string[] = []
  let current = route('tasks')
  let locale = 'ar'
  const nativeGate = deferred()
  if (!held.includes('$native')) nativeGate.resolve()
  const loader = createRouteLocaleLoader({
    pages: { tasks: ['tasks'], healthcare: ['healthcare'], hr: ['hr'] },
    loaders: Object.fromEntries(['tasks', 'healthcare', 'hr'].flatMap(page => ['ar', 'en'].map(code => [`${code}/${page}`, async () => {
      const key = `${code}/${page}`
      imports.push(key)
      await gates[key]?.promise
      return { default: { [page]: code } }
    }]))),
    merge: (code, messages) => { for (const page of Object.keys(messages)) installed.add(`${code}/${page}`) },
    fallback: () => false,
  })
  const state = createLocaleTransitions({ currentRoute: () => current, currentLocale: () => locale, ensure: loader.ensure, setLocale: async code => {
    await state.beforeSwitch(code)
    await nativeGate.promise
    locale = code
    await state.afterSwitch(code)
  } })
  async function navigate(to: ReturnType<typeof route>) {
    state.begin(to)
    try { await state.resolve(to); current = to } finally { state.finish(to) }
  }
  return { state, gates, nativeGate, installed, imports, navigate, current: () => current, locale: () => locale }
}

describe('route and locale transition coordination', () => {
  it('covers the new route before English commits when navigation starts during a delayed switch', async () => {
    const f = fixture(['en/tasks', 'en/healthcare'])
    const switching = f.state.setLocale('en')
    await tick()
    const navigation = f.navigate(route('healthcare'))
    await tick()
    f.gates['en/tasks']!.resolve()
    await tick()
    expect(f.locale()).toBe('ar')
    f.gates['en/healthcare']!.resolve()
    await Promise.all([switching, navigation])
    expect(f.locale()).toBe('en')
    expect(f.current().matched[0]!.meta.liwanLocalePage).toBe('healthcare')
    expect(f.installed.has('en/healthcare')).toBe(true)
  })

  it('covers English when a navigation started in Arabic resolves after the switch begins', async () => {
    const f = fixture(['ar/healthcare', 'en/healthcare'])
    const navigation = f.navigate(route('healthcare'))
    await tick()
    const switching = f.state.setLocale('en')
    await tick()
    f.gates['ar/healthcare']!.resolve()
    await tick()
    expect(f.current().matched[0]!.meta.liwanLocalePage).toBe('tasks')
    f.gates['en/healthcare']!.resolve()
    await Promise.all([switching, navigation])
    expect(f.installed.has('en/healthcare')).toBe(true)
    expect(f.locale()).toBe('en')
  })

  it('retires a cancelled route without waiting for its abandoned imports', async () => {
    const f = fixture(['en/tasks', 'en/healthcare'])
    const to = route('healthcare')
    f.state.begin(to)
    const switching = f.state.setLocale('en')
    await tick()
    f.state.finish(to)
    f.gates['en/tasks']!.resolve()
    await switching
    expect(f.locale()).toBe('en')
    expect(f.installed.has('en/tasks')).toBe(true)
    expect(f.installed.has('en/healthcare')).toBe(false)
    f.gates['en/healthcare']!.reject(new Error('abandoned request'))
    await tick()
  })

  it('covers a redirect target and serializes overlapping native switches', async () => {
    const f = fixture(['en/tasks'])
    const oldTarget = route('healthcare')
    f.state.begin(oldTarget)
    const english = f.state.setLocale('en')
    const arabic = f.state.setLocale('ar')
    await tick()
    f.state.finish(oldTarget)
    const navigation = f.navigate(route('hr'))
    f.gates['en/tasks']!.resolve()
    await Promise.all([english, arabic, navigation])
    expect(f.locale()).toBe('ar')
    expect(f.installed.has('en/hr')).toBe(true)
    expect(f.installed.has('ar/hr')).toBe(true)
    expect(f.imports.length).toBe(new Set(f.imports).size)
  })

  it('clears a failed switch so the next navigation and switch can succeed', async () => {
    const f = fixture(['en/tasks'])
    const switching = f.state.setLocale('en')
    await tick()
    f.gates['en/tasks']!.reject(new Error('offline'))
    await expect(switching).rejects.toThrow('offline')
    await f.navigate(route('hr'))
    expect(f.locale()).toBe('ar')
    expect(f.installed.has('ar/hr')).toBe(true)
    // The failed locale has no retained pending ownership.
    expect(f.installed.has('en/hr')).toBe(false)
  })

  it('retains the pending locale across native message loading after the before-switch hook returns', async () => {
    const f = fixture(['$native', 'en/healthcare'])
    const switching = f.state.setLocale('en')
    await tick()
    expect(f.installed.has('en/tasks')).toBe(true)
    const navigation = f.navigate(route('healthcare'))
    await tick()
    f.nativeGate.resolve()
    f.gates['en/healthcare']!.resolve()
    await Promise.all([switching, navigation])
    expect(f.locale()).toBe('en')
    expect(f.installed.has('en/healthcare')).toBe(true)
  })

  it('handles initial detection of the current locale when Nuxt emits no localeSwitched hook', async () => {
    const f = fixture()
    await f.state.beforeSwitch('ar')
    await f.navigate(route('healthcare'))
    expect(f.installed.has('ar/healthcare')).toBe(true)
    expect(f.installed.has('en/healthcare')).toBe(false)
  })
})
