// Nuxt i18n replaces these values for both its message fetcher and this server
// plugin. A copied hash or a second message URL would miss the browser's cache.
declare const __I18N_SERVER_ROUTE__: string
declare const __I18N_LOCALE_HASHES__: Record<string, string>
declare const __I18N_CDN__: boolean

export default defineNuxtPlugin({
  name: 'liwan-locale-message-preload',
  dependsOn: ['liwan-locale-preference', 'i18n:plugin:route-locale-detect'],
  setup(nuxtApp) {
    // Development loads message modules directly; only production fetches JSON.
    if (import.meta.dev) return
    const { locale } = nuxtApp.$i18n
    const hash = __I18N_LOCALE_HASHES__[locale.value]
    if (!hash) return
    const cdn = __I18N_CDN__ ? useRuntimeConfig().app.cdnURL : ''
    const prefix = `${cdn.replace(/\/+$/, '')}/${__I18N_SERVER_ROUTE__.replace(/^\/+|\/+$/g, '')}`
    useHead({
      link: [{
        rel: 'preload',
        as: 'fetch',
        fetchpriority: 'low',
        type: 'application/json',
        crossorigin: 'anonymous',
        href: `${prefix}/${hash}/${locale.value}/messages.json`,
      }],
    })
  },
})
