import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { loadSfc } from '../components/__tests__/sfc'

function errorPage(status: number, capabilities: string[]) {
  const bindings = {
    useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en'), localeProperties: Vue.ref({ dir: 'ltr' }) }),
    useAppearanceHtmlClass: () => {}, useHead: () => {}, clearError: () => {},
    htmlAttrsFor: () => ({}), ar: {}, en: {},
    useVendorContextState: () => ({ can: (capability: string) => capabilities.includes(capability) }),
  }
  return loadSfc('error.vue', bindings).html({ error: { statusCode: status } })
}

describe('the error page', () => {
  it('offers a way back after a refused page to an account that can open the home page', async () => {
    expect(await errorPage(403, ['vendor.read'])).toContain('app.error.home')
  })
  it('does not offer it to an account without any role, or while the service is down', async () => {
    expect(await errorPage(403, [])).not.toContain('app.error.home')
    expect(await errorPage(503, ['vendor.read'])).not.toContain('app.error.home')
  })
})
