type Messages = Record<string, unknown>
type Route = { matched: readonly { meta: Record<string, unknown> }[] }
type Fallback = string | readonly string[] | false | Record<string, string | readonly string[] | false>
type Options = {
  pages: Record<string, readonly string[]>
  loaders: Record<string, () => Promise<{ default: Messages }>>
  merge: (locale: string, messages: Messages) => void
  fallback: () => Fallback
  always?: readonly string[]
}

function localesFor(locale: string, fallback: Fallback): string[] {
  const result = new Set([locale])
  const add = (value: string | readonly string[] | false | undefined) => {
    if (typeof value === 'string') result.add(value)
    else if (Array.isArray(value)) value.forEach(code => result.add(code))
  }
  if (typeof fallback === 'object' && !Array.isArray(fallback)) {
    const map = fallback as Record<string, string | readonly string[] | false>
    add(map[locale]); add(map.default)
  } else add(fallback as string | readonly string[] | false)
  return [...result]
}

/** One instance per Nuxt app: only immutable imported JSON is process cached. */
export function createRouteLocaleLoader(options: Options) {
  const installed = new Map<string, Promise<void>>()
  async function load(locale: string, namespace: string) {
    const key = `${locale}/${namespace}`
    const current = installed.get(key)
    if (current) return current
    const importMessages = options.loaders[key]
    if (!importMessages) throw new Error(`Missing locale namespace ${key}`)
    const pending = importMessages().then(module => {
      // vue-i18n may compile/normalise messages. Never pass process-cached JSON
      // objects by reference into a request's composer.
      options.merge(locale, structuredClone(module.default))
    }).catch(error => { installed.delete(key); throw error })
    installed.set(key, pending)
    return pending
  }
  async function ensure(route: Route, locale: string) {
    const namespaces = new Set([...(options.always ?? []), ...route.matched.flatMap(record => {
      const page = record.meta.liwanLocalePage
      return typeof page === 'string' ? options.pages[page] ?? [] : []
    })])
    await Promise.all(localesFor(locale, options.fallback()).flatMap(code => [...namespaces].map(namespace => load(code, namespace))))
  }
  return { ensure }
}
