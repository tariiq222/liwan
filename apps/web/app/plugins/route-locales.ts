import { loaders, pages, shellLoaders } from '#liwan-route-locales'
import { createRouteLocaleLoader } from '../lib/routeLocaleLoader'
import { createLocaleTransitions } from '../lib/routeLocaleTransitions'

// These tables contain build metadata and import functions only. A request's
// installed promises, composer and current route stay inside setup.
const allLoaders = { ...loaders, ...Object.fromEntries(Object.entries(shellLoaders).map(([code, load]) => [`${code}/$shell`, load])) }

export default defineNuxtPlugin({
  name: 'liwan-route-locales',
  // Install before the saved preference calls setLocale, so its awaited hook
  // covers both first-render language selection and later account-menu switches.
  dependsOn: ['i18n:plugin'],
  async setup(nuxtApp) {
    const i18n = nuxtApp.$i18n
    const loader = createRouteLocaleLoader({
      pages,
      loaders: allLoaders,
      merge: (code, messages) => i18n.mergeLocaleMessage(code, messages),
      fallback: () => i18n.fallbackLocale.value,
      always: ['$shell'],
    })
    const nativeSetLocale = i18n.setLocale.bind(i18n)
    const transitions = createLocaleTransitions({
      currentRoute: () => nuxtApp.$router.currentRoute.value,
      currentLocale: () => i18n.locale.value,
      ensure: loader.ensure,
      setLocale: nativeSetLocale,
    })
    nuxtApp.$router.beforeEach(to => { transitions.begin(to) })
    nuxtApp.$router.afterEach(to => { transitions.finish(to) })
    nuxtApp.$router.onError((_error, to) => { transitions.finish(to) })
    nuxtApp.$router.beforeResolve(to => transitions.resolve(to))
    nuxtApp.hook('i18n:beforeLocaleSwitch', ({ newLocale }) => transitions.beforeSwitch(newLocale))
    nuxtApp.hook('i18n:localeSwitched', ({ newLocale }) => transitions.afterSwitch(newLocale))
    await transitions.ready()
    return { provide: { liwanSetLocale: transitions.setLocale } }
  },
})
