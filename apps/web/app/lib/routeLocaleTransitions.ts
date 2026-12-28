type Route = { matched: readonly { meta: Record<string, unknown> }[] }
type Options<R extends Route, Language extends string> = {
  currentRoute: () => R
  currentLocale: () => string
  ensure: (route: R, locale: string) => Promise<void>
  setLocale: (locale: Language) => Promise<void>
}

/** One mounted Nuxt app owns this state. The finite page/locale table deduplicates
 * imports; revision notifications wake barriers when a route is retired, without
 * polling or waiting for an abandoned network request. */
export function createLocaleTransitions<R extends Route, Language extends string = string>(options: Options<R, Language>) {
  const targets = new Set<R>()
  const internalLocales = new Set<string>()
  const work = new Map<string, Promise<void>>()
  let switching: string | undefined
  let queue = Promise.resolve()
  let notify!: () => void
  let changed: Promise<void>
  const resetNotification = () => { changed = new Promise<void>(resolve => { notify = resolve }) }
  resetNotification()
  const invalidate = () => { notify(); resetNotification() }
  const job = (route: R, locale: string) => {
    const key = JSON.stringify([locale, route.matched.map(record => record.meta.liwanLocalePage ?? null)])
    let pending = work.get(key)
    if (!pending) {
      pending = options.ensure(route, locale).catch(error => { work.delete(key); throw error })
      // A superseded barrier still observes failures, even when its route has
      // been retired and nobody needs to await that import anymore.
      void pending.catch(() => {})
      work.set(key, pending)
    }
    return pending
  }
  async function cover(extraLocale?: string) {
    while (true) {
      const notification = changed!
      const locales = new Set([options.currentLocale(), ...internalLocales, ...(switching ? [switching] : []), ...(extraLocale ? [extraLocale] : [])])
      const routes = new Set([options.currentRoute(), ...targets])
      const jobs = [...routes].flatMap(route => [...locales].map(locale => job(route, locale)))
      const outcome = await Promise.race([
        Promise.all(jobs).then(() => 'loaded' as const),
        notification.then(() => 'changed' as const),
      ])
      if (outcome === 'loaded' && notification === changed!) return
    }
  }
  const begin = (route: R) => { targets.clear(); targets.add(route); invalidate() }
  const finish = (route: R) => { targets.delete(route); invalidate() }
  async function resolve(route: R) {
    targets.add(route)
    await cover()
  }
  async function beforeSwitch(locale: string) {
    const internal = switching !== locale && locale !== options.currentLocale()
    if (internal) { internalLocales.add(locale); invalidate() }
    try { await cover(locale) } catch (error) {
      if (internal) { internalLocales.delete(locale); invalidate() }
      throw error
    }
  }
  async function afterSwitch(locale: string) {
    internalLocales.delete(locale)
    invalidate()
    await cover(locale)
  }
  function setLocale(locale: Language) {
    const request = queue.then(async () => {
      switching = locale
      invalidate()
      try { await options.setLocale(locale) } finally {
        switching = undefined
        invalidate()
      }
    })
    // The caller receives request's failure; a failed request must not poison
    // the queue and prevent a later explicit locale choice.
    queue = request.catch(() => {})
    return request
  }
  return { begin, finish, resolve, beforeSwitch, afterSwitch, setLocale, ready: () => cover() }
}
