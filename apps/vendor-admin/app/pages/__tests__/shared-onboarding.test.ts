import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { sharedTenantLoginUrl, type SharedTenantProgress } from '../../composables/useSharedTenantOnboarding'
import { mountPage } from '../../__tests__/pageHarness'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { cadenceKey, commercialErrorKey } from '../../utils/vendorCommercial'
import { failureKey } from '../../composables/useStepUp'
import { cadenceLabel, formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'
import { planRequestBody, planTenantCustomerBody, planTenantQuoteBody } from '../../utils/vendorTenantPlan'
import { orderOutcomeUnknown } from '../../utils/vendorSubscriptions'
import { publishedVersions } from '../../utils/vendorCatalogVersions'
import { ownerOnlyAccess } from '../../utils/ownerOnly'

const webRoot = resolve(import.meta.dirname, '../../..')
const form = readFileSync(resolve(webRoot, 'app/pages/customers/new.vue'), 'utf8')
const detail = ['app/components/vendor/WorkspacePanel.vue', 'app/composables/useWorkspaceProvisioning.ts'].map(file => readFileSync(resolve(webRoot, file), 'utf8')).join('\n')
const ready: SharedTenantProgress = { tenant_id: 'tenant', job_id: 'job', status: 'active', host: 'tenant.liwan.test', admin_login: 'admin@example.test', stage: 'active', error_code: null }

const mounted: { stop: () => void }[] = []
afterEach(() => mounted.splice(0).forEach(page => page.stop()))

const PLAN = {
  id: 'plan-rev-1',
  name: 'Business',
  trial_days: 0,
  audience: { kind: 'public' as const },
  included_bundle_revision_ids: [],
  included_users: 5,
  included_storage_mb: 1024,
  prices: [{ cadence: { count: 1, unit: 'month' as const }, amount: { amount_minor: 50000, currency: 'SAR' } }],
}

async function mountCustomerNew(over: {
  sharedEnabled?: boolean
  createCustomer?: () => Promise<{ id: string }>
  changeQuote?: () => Promise<{ id: string }>
  placeOrder?: () => Promise<unknown>
  request?: (path: string) => Promise<unknown>
} = {}) {
  const shared = Vue.ref(over.sharedEnabled ?? true)
  const createCustomer = vi.fn(over.createCustomer ?? (async () => ({ id: 'cust-1' })))
  const changeQuote = vi.fn(over.changeQuote ?? (async () => ({ id: 'quote-1' })))
  const placeOrder = vi.fn(over.placeOrder ?? (async () => ({ id: 'order-1' })))
  const request = vi.fn(over.request ?? (async (path: string) => (path === 'targets' ? { items: [{ id: 'srv-1', kind: 'shared' }], total: 1 } : { id: 'ten-1' })))
  const navigateTo = vi.fn(async () => undefined)
  const modal = { next: vi.fn(), prev: vi.fn(), clearError: vi.fn(), jumpToStep: vi.fn(), reset: vi.fn() }
  const page = await mountPage('customers/new.vue', {
    safeReturnTo, cadenceKey, commercialErrorKey, failureKey, cadenceLabel, formatCommercialMoney,
    planRequestBody, planTenantCustomerBody, planTenantQuoteBody, orderOutcomeUnknown, publishedVersions, ownerOnlyAccess,
    useRoute: () => ({ query: {} }),
    useVendorApi: () => ({ request }),
    useVendorContext: () => ({ can: () => true, sharedOnboardingEnabled: shared, ready: Promise.resolve() }),
    useVendorSubscriptions: () => ({ createCustomer, changeQuote, placeOrder }),
    useVendorCommercial: () => ({ listPlans: async () => ({ items: [PLAN] }), releases: async () => [{ id: 'rel-1' }] }),
    useVendorCatalogVersions: () => ({
      load: async () => ({
        data: Vue.ref([{ version: '1.0.0', status: 'published', solution: { tiers: [{ id: 'core', name: 'Core' }] } }]),
        error: Vue.ref(null),
        refresh: vi.fn(),
      }),
    }),
    navigateTo,
  })
  page.state.modalRef.value = modal
  mounted.push(page)
  return { page, modal, createCustomer, changeQuote, placeOrder, request, navigateTo }
}

describe('shared tenant onboarding browser contract', () => {
  it('creates a shared tenant from a plan (customer, quote, order) and retains dedicated registration', () => {
    expect(form).toContain('sharedOnboardingEnabled: sharedEnabled')
    expect(form).toContain('sharedEnabled.value ? Promise.resolve({ items: [], total: 0 })')
    // Shared onboarding picks a plan, not a catalog version, so it does not read the versions at all.
    expect(form).toContain('useVendorCatalogVersions().load(!sharedEnabled.value)')
    for (const field of ['mode', 'hosting', 'target']) expect(form).toContain(`<UFormField :label="t('vendor.tenants.fields.${field}')"`)
    // Identity fields lock once the customer exists so a retry never diverges from it.
    expect((form.match(/:disabled="Boolean\(createdCustomer\)"/g) ?? []).length).toBe(3)
    expect(form).toContain('subscriptions.createCustomer(planTenantCustomerBody(form, creationRequestId.value))')
    expect(form).toContain('planTenantQuoteBody(createdCustomer.value, selectedPlan.value, selectedCadence.value)')
    expect(form).toContain('subscriptions.placeOrder(')
    // A4: a vendor-added customer never starts a trial, so no trial path exists here at all.
    expect(form).not.toContain('subscriptions.startTrial')
    expect(form).not.toContain('plan-trial')
    expect(form).toContain("const startablePlans = computed(() => (plans.value ?? []).filter(p => p.trial_days === 0 && p.audience.kind === 'public'))")
    // Every offered plan places its first order, free or paid, and the onboarding is an optional extra on it.
    expect(form).toContain('await subscriptions.placeOrder({')
    expect(form).toContain('data-testid="onboarding-choice"')
    expect(form).toContain('admin_login')
    expect(form).toContain('startablePlans.map(p => ({ label: p.name, value: p.id }))')
    expect(form).toContain("request<{ id: string }>('tenants'")
    expect(form).toContain('<SharedUnsavedChanges :dirty="dirty"')
    expect(form).toContain("can('vendor.tenants.manage')")
    expect(form).toContain("can('vendor.subscriptions.manage')")
  })

  it('reuses the created customer when a later step fails, so a retry creates no duplicate', () => {
    expect(form).toContain('createdCustomer.value ??= (await subscriptions.createCustomer(planTenantCustomerBody(form, creationRequestId.value))).id')
    // A lost create response is retried with the same server-side request id.
    expect(form).toContain('creationRequestId.value ??= crypto.randomUUID()')
  })

  it('stops the form before any write when the catalog has no release, so no empty customer is left behind', () => {
    expect(form).toContain("commercial.releases()")
    expect(form).toContain('const noRelease = computed(() => sharedEnabled.value && releases.value !== null && releases.value !== undefined && releases.value.length === 0)')
    expect(form).toContain(`<UAlert v-if="noRelease" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('vendor.customers.newPage.noRelease')" :description="t('vendor.customers.newPage.noReleaseHint')" />`)
    expect(form).toContain(':disabled="!hydrated || busy || noRelease ||')
    for (const locale of ['ar', 'en']) {
      const strings = JSON.parse(readFileSync(resolve(webRoot, `i18n/locales/${locale}/vendor.json`), 'utf8')).vendor.customers.newPage
      expect(strings.noRelease).toBeTruthy()
      expect(strings.noReleaseHint).toBeTruthy()
    }
  })

  it('does not publish a customer link for failed, stale, or partially activated progress', () => {
    expect(sharedTenantLoginUrl(ready)).toBe('https://tenant.liwan.test/login')
    expect(sharedTenantLoginUrl(null)).toBeNull()
    expect(sharedTenantLoginUrl({ ...ready, error_code: 'verification_failed' })).toBeNull()
    for (const status of ['registered', 'provisioning', 'needs_intervention', 'failed', 'ready']) expect(sharedTenantLoginUrl({ ...ready, status })).toBeNull()
    for (const stage of ['activating', 'verifying', 'needs_intervention', null]) expect(sharedTenantLoginUrl({ ...ready, stage })).toBeNull()
    for (const host of ['https://tenant.test', 'tenant.test/private', 'user@tenant.test', 'javascript:alert(1)', 'tenant..test']) expect(sharedTenantLoginUrl({ ...ready, host })).toBeNull()
  })

  it('localizes failure and unknown stages without displaying raw errors or private values', () => {
    expect(detail).toContain("vendor.tenants.provisioning.failed")
    expect(detail).toContain("vendor.tenants.provisioning.unavailable")
    expect(detail).toContain("? current : 'pending'")
    expect(detail).not.toContain('{{ provisioning.error_code }}')
    expect(detail).toContain('disposed = true')
    for (const lang of ['ar', 'en']) {
      const locale = JSON.parse(readFileSync(resolve(webRoot, `i18n/locales/${lang}/vendor.json`), 'utf8')).vendor.tenants.provisioning
      expect(locale.failed).toBeTruthy()
      expect(locale.stages.pending).toBeTruthy()
    }
  })

  it('uses 2 steps (customer -> plan) in shared mode, validates each step, and submits on plan', async () => {
    const { page, modal, createCustomer, changeQuote, placeOrder, navigateTo } = await mountCustomerNew({ sharedEnabled: true })
    expect(page.state.steps.value.map((item: { id: string }) => item.id)).toEqual(['customer', 'plan'])
    expect(page.state.validateStep('customer')).toBe(false)
    expect(page.state.nameFieldError.value).toBe('vendor.errors.field.name')
    expect(page.state.adminNameFieldError.value).toBe('vendor.errors.field.admin_name')
    expect(page.state.adminLoginFieldError.value).toBe('vendor.errors.field.admin_login')

    Object.assign(page.state.form, { name: 'Acme', admin_name: 'Noura', admin_login: 'noura@acme.test' })
    expect(page.state.validateStep('customer')).toBe(true)

    await page.state.onFormSubmit()
    expect(modal.next).toHaveBeenCalledOnce()
    expect(createCustomer).not.toHaveBeenCalled()

    page.state.step.value = 'plan'
    expect(page.state.validateStep('plan')).toBe(false)
    expect(page.state.planFieldError.value).toBe('vendor.errors.field.plan_revision_id')

    page.state.form.plan_revision_id = PLAN.id
    await Vue.nextTick()
    page.state.form.cadence = cadenceKey(PLAN.prices[0]!.cadence)
    expect(page.state.validateStep('plan')).toBe(true)

    await page.state.onFormSubmit()
    expect(createCustomer).toHaveBeenCalledOnce()
    expect(changeQuote).toHaveBeenCalledOnce()
    expect(placeOrder).toHaveBeenCalledOnce()
    expect(navigateTo).toHaveBeenCalledWith('/customers/cust-1')
  })

  it('uses 3 steps (customer -> hosting -> catalog) in legacy mode and jumps to owning step on server error', async () => {
    const { page, modal } = await mountCustomerNew({
      sharedEnabled: false,
      request: async (path: string) => {
        if (path === 'targets') return { items: [{ id: 'srv-1', kind: 'shared' }], total: 1 }
        throw { data: { field: 'inventory_target' } }
      },
    })
    expect(page.state.steps.value.map((item: { id: string }) => item.id)).toEqual(['customer', 'hosting', 'catalog'])
    expect(page.state.validateStep('customer')).toBe(false)
    page.state.form.name = 'Legacy Co'
    expect(page.state.validateStep('customer')).toBe(true)

    expect(page.state.validateStep('hosting')).toBe(false)
    page.state.form.inventory_target = 'srv-1'
    expect(page.state.validateStep('hosting')).toBe(true)

    page.state.step.value = 'catalog'
    page.state.form.catalog_version = '1.0.0'
    await Vue.nextTick()
    page.state.form.catalog_tier = 'core'
    page.state.form.reason = 'Initial rollout'
    expect(page.state.validateStep('catalog')).toBe(true)

    await page.state.submit()
    expect(modal.clearError).toHaveBeenCalledOnce()
    expect(modal.jumpToStep).toHaveBeenCalledWith('hosting', { markAsError: true })
    expect(page.state.step.value).toBe('hosting')
  })

  it('jumps back to customer on identity error before creation, and stays on plan once the customer exists', async () => {
    const beforeCreate = await mountCustomerNew({
      sharedEnabled: true,
      createCustomer: async () => { throw { data: { field: 'admin_login' } } },
    })
    Object.assign(beforeCreate.page.state.form, { name: 'Acme', admin_name: 'Noura', admin_login: 'noura@acme.test', plan_revision_id: PLAN.id })
    await Vue.nextTick()
    beforeCreate.page.state.form.cadence = cadenceKey(PLAN.prices[0]!.cadence)
    beforeCreate.page.state.step.value = 'plan'
    await beforeCreate.page.state.submit()
    expect(beforeCreate.modal.jumpToStep).toHaveBeenCalledWith('customer', { markAsError: true })
    expect(beforeCreate.page.state.step.value).toBe('customer')

    const afterCreate = await mountCustomerNew({
      sharedEnabled: true,
      changeQuote: async () => { throw { data: { field: 'admin_login' } } },
    })
    Object.assign(afterCreate.page.state.form, { name: 'Acme', admin_name: 'Noura', admin_login: 'noura@acme.test', plan_revision_id: PLAN.id })
    await Vue.nextTick()
    afterCreate.page.state.form.cadence = cadenceKey(PLAN.prices[0]!.cadence)
    afterCreate.page.state.step.value = 'plan'
    await afterCreate.page.state.submit()
    expect(afterCreate.page.state.createdCustomer.value).toBe('cust-1')
    expect(afterCreate.modal.jumpToStep).not.toHaveBeenCalled()
    expect(afterCreate.page.state.step.value).toBe('plan')
  })
})
