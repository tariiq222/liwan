import { describe, expect, it } from 'vitest'
import { StepUpCancelled } from '../../composables/useStepUp'
import { cancellationErrorKey, cardActionErrorKey, refundErrorKey } from '../vendorSubscriptions'
import { COMMERCIAL_ERROR_CODES, commercialErrorKey } from '../vendorCommercial'

/**
 * A8: every code the control-plane billing surface can refuse with must resolve to its own message in the vendor
 * console, in both languages. A code missing from the known list falls back to "generic", which tells the operator
 * nothing about what to do next.
 */
const RELEASE1_BILLING_CODES = [
  // the 100-user sales cap
  'users_limit_exceeded',
  // bank transfer recording
  'transfer_amount_mismatch', 'transfer_reference_in_use', 'invoice_not_payable', 'order_not_payable',
  'bank_account_unavailable', 'invalid_value_date',
  // step-up, refunds and settlements
  'step_up_required', 'refund_window_closed', 'refund_not_first_payment', 'refund_not_full', 'invoice_already_refunded',
  // first-order and catalog rules
  'admin_login_required', 'storage_step_invalid', 'onboarding_first_order_only', 'onboarding_unavailable',
  'catalog_source_not_publishable', 'tenant_required',
] as const

type VendorLocales = { vendor: { pricing: { errors: Record<string, string> } } }
const GENERIC = 'vendor.pricing.errors.generic'

/**
 * Plan and bundle *issue* codes reach the same `commercialErrorKey` path as route refusals (the plan form shows them
 * from `LifecyclePanel`), so they must be mapped too — a code the console cannot name renders "generic".
 */
const PLAN_ISSUE_CODES = ['storage_step_misaligned', 'storage_step_invalid', 'platform_limit_derived',
  'price_missing', 'branch_price_missing', 'unit_price_missing', 'branch_limit_invalid', 'storage_minimum_not_whole_gb', 'storage_step_not_whole_gb']

describe('commercial error codes', () => {
  it('names every plan issue code the control plane can return', () => {
    for (const code of PLAN_ISSUE_CODES) {
      expect(COMMERCIAL_ERROR_CODES as readonly string[], code).toContain(code)
      expect(commercialErrorKey({ data: { code } }), code).toBe(`vendor.pricing.errors.${code}`)
    }
  })

  it('knows every Release 1 billing refusal code', () => {
    const known = new Set<string>(COMMERCIAL_ERROR_CODES)
    expect(RELEASE1_BILLING_CODES.filter(code => !known.has(code))).toEqual([])
  })

  it('maps each refusal code to its own message key, never the generic one', () => {
    expect(RELEASE1_BILLING_CODES.map(code => [code, commercialErrorKey({ data: { code } })]))
      .toEqual(RELEASE1_BILLING_CODES.map(code => [code, `vendor.pricing.errors.${code}`]))
    expect(RELEASE1_BILLING_CODES.filter(code => commercialErrorKey({ data: { code } }) === GENERIC)).toEqual([])
  })

  it('names the refusals of a retiring workspace and of an invitation that cannot be sent again', () => {
    for (const code of ['tenant_retiring', 'invitation_accepted', 'tenant_hosted_elsewhere', 'not_ready']) expect(commercialErrorKey({ data: { code } }), code).toBe(`vendor.pricing.errors.${code}`)
  })

  it('names the refusal of a release that declares a module some subscriptions have not listed', () => {
    const refusal = { code: 'module_declaration_blocked', affected_count: 2, detail: { app: 'people', feature: 'fieldwork.maps', subscriptions: '2' } }
    expect(commercialErrorKey({ status: 422, data: refusal })).toBe('vendor.pricing.errors.module_declaration_blocked')
  })

  it('names the mapping a release cannot be checked without', () => {
    expect(commercialErrorKey({ status: 409, data: { code: 'billing_source_mapping_missing' } })).toBe('vendor.pricing.errors.billing_source_mapping_missing')
  })

  it('has a non-empty message for each mapped key in both languages, with identical key sets', async () => {
    const en = (await import('../../../i18n/locales/en/vendor.json')).default as VendorLocales
    const ar = (await import('../../../i18n/locales/ar/vendor.json')).default as VendorLocales
    const messages = (locale: VendorLocales) => locale.vendor.pricing.errors
    for (const code of RELEASE1_BILLING_CODES) {
      const key = commercialErrorKey({ data: { code } }).replace('vendor.pricing.errors.', '')
      expect({ code, en: messages(en)[key]?.trim(), ar: messages(ar)[key]?.trim() })
        .toEqual({ code, en: expect.any(String), ar: expect.any(String) })
      expect(messages(en)[key]!.trim()).not.toBe('')
      expect(messages(ar)[key]!.trim()).not.toBe('')
    }
    // The generic fallback itself stays defined in both languages so an unknown code still renders a message.
    expect(messages(en).generic).toBeTruthy()
    expect(messages(ar).generic).toBeTruthy()
    // Every known code, not only the new ones, has both translations: one language cannot drift from the other.
    expect(COMMERCIAL_ERROR_CODES.filter(code => !messages(en)[code] || !messages(ar)[code])).toEqual([])
  })

  it('falls back to the generic key for an unknown code', () => {
    expect(commercialErrorKey({ data: { code: 'not_a_real_code' } })).toBe(GENERIC)
    // A refusal shaped the way the vendor proxy nests it behaves the same way.
    expect(commercialErrorKey({ data: { data: { code: 'not_a_real_code' } } })).toBe(GENERIC)
    expect(commercialErrorKey({})).toBe(GENERIC)
    expect(commercialErrorKey(new Error('offline'))).toBe(GENERIC)
  })

  it('shows one message for a cancelled step-up in every commercial flow, never a failure', () => {
    const cancelled = new StepUpCancelled()
    for (const key of [commercialErrorKey, refundErrorKey, cancellationErrorKey, cardActionErrorKey]) expect(key(cancelled)).toBe('adminAuth.stepUp.cancelled')
  })
})
