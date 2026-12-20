import { agreementSchema, agreementTermsSchema, guidePriceSchema, type Agreement, type AgreementTerms, type CatalogRelease, type GuidePrice } from '@liwan/commercial-contracts'
import { agreementFlow } from '@liwan/commercial-contracts/testing'

// A fictional deal, parsed by the contract so a test never works on a shape the control plane would not send.
export const dealId = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`
const digest = (n: number) => String(n % 10).repeat(64)
const app = (id: string, over: Partial<CatalogRelease['applications'][number]> = {}) => ({ id, name_ar: id, name_en: id, modules: [], requires_apps: [], conflicts_with_apps: [], selectable: true, sellable: true, features: [], ...over })
export const dealRelease = {
  id: dealId(1), version: '2026.12', source_digest: digest(1), artifact_digest: digest(2),
  applications: [app('core', { selectable: false, sellable: false }), app('crm'), app('sales', { requires_apps: ['crm'] }), app('hr', { conflicts_with_apps: ['crm'] })],
} as CatalogRelease
export const dealTerms = (over: Partial<AgreementTerms> = {}): AgreementTerms => agreementTermsSchema.parse({
  catalog_release_id: dealRelease.id, apps: ['crm'], users: 5, storage_mb: 20480, extra_branches: 0, ai_allowance_units: null, trial_days: 0, cadence: { unit: 'month', count: 1 },
  term_months: 12, end_date: null, recurring_minor: 50000, setup_fee_minor: 20000, currency: 'SAR', exponent: 2, starts: 'now', ...over,
})
export const dealAgreement = (over: Partial<Agreement> = {}): Agreement => agreementSchema.parse({
  id: dealId(20), customer_id: dealId(10), version: 1, origin: 'deal', status: 'draft', edit_revision: 1, seller: { id: 3, display_name: 'Huda Salem' }, terms: dealTerms(),
  digest: digest(3), issued_at: null, guide_minor: 60000, floor_minor: 45000, needs_approval: false, approval: null, withdrawable: over.status === 'issued', flow: agreementFlow(!over.status || over.status === 'draft' ? {} : { stage: over.status, turn: 'none', next: 'none' }), created_at: '2026-12-18T08:00:00.000Z', ...over,
})
export const guidePrice = (item: string, guide: number, floor: number, included = 0, unit: GuidePrice['unit'] = 'month'): GuidePrice =>
  guidePriceSchema.parse({ item, unit, guide_minor: guide, floor_minor: floor, currency: 'SAR', exponent: 2, included })
