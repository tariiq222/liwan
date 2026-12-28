import { loaders, pages, shellLoaders } from '#liwan-route-locales'
import { useRouter } from '#app'
import { createRouteLocaleLoader } from '../lib/routeLocaleLoader'
import { createLocaleTransitions } from '../lib/routeLocaleTransitions'
import type { LanguageCode } from '../composables/useLocaleChoice'

// These tables contain build metadata and import functions only. A request's
// installed promises, composer and current route stay inside setup.
const allLoaders = { ...loaders, ...Object.fromEntries(Object.entries(shellLoaders).map(([code, load]) => [`${code}/$shell`, load])) }
type LocaleInjections = { liwanSetLocale: (locale: LanguageCode) => Promise<void> }

export default defineNuxtPlugin<LocaleInjections>({
  name: 'liwan-route-locales',
  // Install before the saved preference calls setLocale, so its awaited hook
  // covers both first-render language selection and later account-menu switches.
  dependsOn: ['i18n:plugin'],
  async setup(nuxtApp): Promise<{ provide: LocaleInjections }> {
    const i18n = nuxtApp.$i18n
    const router = useRouter()
    const loader = createRouteLocaleLoader({
      pages,
      loaders: allLoaders,
      merge: (code, messages) => i18n.mergeLocaleMessage(code, messages),
      fallback: () => i18n.fallbackLocale.value,
      always: ['$shell'],
    })
    const nativeSetLocale = i18n.setLocale.bind(i18n)
    const transitions = createLocaleTransitions({
      currentRoute: () => router.currentRoute.value,
      currentLocale: () => i18n.locale.value,
      ensure: loader.ensure,
      setLocale: nativeSetLocale,
    })
    router.beforeEach(to => { transitions.begin(to) })
    router.afterEach(to => { transitions.finish(to) })
    router.onError((_error, to) => { transitions.finish(to) })
    router.beforeResolve(to => transitions.resolve(to))
    nuxtApp.hook('i18n:beforeLocaleSwitch', ({ newLocale }) => transitions.beforeSwitch(newLocale))
    nuxtApp.hook('i18n:localeSwitched', ({ newLocale }) => transitions.afterSwitch(newLocale))
    await transitions.ready()
    return { provide: { liwanSetLocale: transitions.setLocale } }
  },
})
