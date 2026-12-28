import { loaders, pages, shellLoaders } from '#liwan-route-locales'
import { createRouteLocaleLoader } from '../lib/routeLocaleLoader'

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
    let target = nuxtApp.$router.currentRoute.value
    nuxtApp.$router.beforeEach(to => { target = to })
    nuxtApp.$router.afterEach((to, _from, failure) => { target = failure ? nuxtApp.$router.currentRoute.value : to })
    nuxtApp.$router.beforeResolve(async to => { await loader.ensure(to, i18n.locale.value) })
    nuxtApp.hook('i18n:beforeLocaleSwitch', async ({ newLocale }) => { await loader.ensure(target, newLocale) })
    await loader.ensure(target, i18n.locale.value)
  },
})
