import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'

const file = resolve(import.meta.dirname, '../index.vue')
const passthrough = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })

const TAX = { registered: true, price_mode: 'included', choice: 'included', locked: false, can_change: true, is_root_session: true }

function renderPage(options: {
  visibleParts: string[]
  profile?: { vat: string | null } | null
  profileError?: unknown
  taxData?: typeof TAX | null
}) {
  const stubs = {
    ...DEFAULT_STUBS,
    SharedSettingsPage: passthrough,
    SharedPageHeader: passthrough,
    SharedForbiddenState: Vue.defineComponent({ setup: () => () => Vue.h('div', { 'data-testid': 'forbidden' }) }),
    SharedPageState: Vue.defineComponent({
      inheritAttrs: false,
      props: ['loading', 'error'],
      setup: (props, { slots }) => () => Vue.h('div', { 'data-testid': 'page-state', 'data-error': props.error ? 'yes' : '' }, slots.default?.()),
    }),
  }
  const CompanyTaxCard = Vue.defineComponent({
    props: ['tax', 'vatNumber'],
    setup: props => () => Vue.h('section', {
      id: 'tax',
      'data-testid': 'company-tax-card',
      'data-vat': props.vatNumber === undefined ? 'unset' : props.vatNumber === null ? 'null' : props.vatNumber,
    }),
  })
  const noopCard = (id: string) => Vue.defineComponent({ setup: () => () => Vue.h('section', { 'data-testid': id }) })

  return renderShared(file, {}, {}, {
    stubs,
    globals: {
      useSettingsPage: () => ({
        parts: Vue.computed(() => options.visibleParts.map(id => ({ id }))),
        shows: (id: string) => options.visibleParts.includes(id),
      }),
      useAccess: () => ({ can: () => false }),
      useRuntimeConfig: () => ({ public: { customerCommercialEnabled: 'false' } }),
    },
    modules: {
      '@/components/settings/BrandingForm.vue': { __esModule: true, default: noopCard('branding-card') },
      '@/components/settings/CompanyHeaderCard.vue': { __esModule: true, default: noopCard('header-card') },
      '@/components/settings/CompanyProfileForm.vue': { __esModule: true, default: noopCard('profile-card') },
      '@/components/settings/CompanyTaxCard.vue': { __esModule: true, default: CompanyTaxCard },
      '@/components/settings/MailDomainCard.vue': { __esModule: true, default: noopCard('mail-card') },
      '@/composables/useBrandingAdmin': { useBrandingAdmin: () => ({ data: Vue.ref(null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }) },
      '@/composables/useCompanyProfile': { useCompanyProfile: () => ({ data: Vue.ref(options.profile ?? null), isLoading: Vue.ref(false), error: Vue.ref(options.profileError ?? null), refetch: vi.fn() }) },
      '@/composables/useCompanyTax': { useCompanyTax: () => ({ data: Vue.ref(options.taxData ?? null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }) },
    },
  })
}

describe('settings/company page', () => {
  it('renders CompanyTaxCard with vatNumber=undefined for tax-only users when company profile is not loaded', async () => {
    const html = await renderPage({ visibleParts: ['tax'], profile: null, taxData: TAX })
    expect(html).toContain('data-testid="company-tax-card"')
    expect(html).toContain('data-vat="unset"')
    expect(html).not.toContain('data-testid="forbidden"')
    expect(html.match(/id="tax"/g)).toHaveLength(1)
  })

  it('keeps CompanyTaxCard visible with vatNumber=undefined when company profile fails to load', async () => {
    const html = await renderPage({ visibleParts: ['profile', 'tax'], profile: null, profileError: new Error('boom'), taxData: TAX })
    expect(html).toContain('data-testid="company-tax-card"')
    expect(html).toContain('data-vat="unset"')
    expect(html.match(/id="tax"/g)).toHaveLength(1)
  })

  it('passes null when profile is loaded without a VAT number, and profile.vat when present', async () => {
    const emptyVat = await renderPage({ visibleParts: ['profile', 'tax'], profile: { vat: null }, taxData: TAX })
    expect(emptyVat).toContain('data-vat="null"')
    const html = await renderPage({ visibleParts: ['profile', 'tax'], profile: { vat: '300000000000003' }, taxData: TAX })
    expect(html).toContain('data-testid="company-tax-card"')
    expect(html).toContain('data-vat="300000000000003"')
  })
})
