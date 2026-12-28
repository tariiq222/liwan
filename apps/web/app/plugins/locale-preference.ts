import { LANGUAGES, LOCALE_COOKIE } from '@/composables/useLocaleChoice'

// The language switch in the account menu is saved in a cookie. `detectBrowserLanguage` is off
// (Arabic is the default), so this plugin applies the saved choice before the first render.
export default defineNuxtPlugin({
  name: 'liwan-locale-preference',
  dependsOn: ['i18n:plugin', 'liwan-route-locales'],
  async setup(nuxtApp) {
    const saved = useCookie<string | null>(LOCALE_COOKIE, { default: () => null, path: '/', sameSite: 'lax', maxAge: 60 * 60 * 24 * 365 })
    const code = LANGUAGES.find(language => language.code === saved.value)?.code
    if (code && code !== nuxtApp.$i18n.locale.value) await nuxtApp.$liwanSetLocale(code)
  },
})
