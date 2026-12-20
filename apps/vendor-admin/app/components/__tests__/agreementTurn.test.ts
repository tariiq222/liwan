import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import type { Agreement } from '@liwan/commercial-contracts'
import { AGREEMENT_FLOWS, agreementFlow } from '@liwan/commercial-contracts/testing'
import ar from '../../../i18n/locales/ar/vendor.json'
import en from '../../../i18n/locales/en/vendor.json'
import { pluralRules } from '../../../i18n/pluralRules'
import { dealAgreement } from '../../__tests__/dealFixtures'
import { ltr } from '../../utils/aiProvider'
import { flowSentence, isOwnTurn, limitWords } from '../../utils/vendorAgreementFlow'
import { daysSince } from '../../utils/vendorAttention'
import { formatBusinessDate } from '../../utils/vendorTime'
import { loadSfc } from './sfc'

const SELLER = 3
const now = new Date('2031-01-03T10:00:00Z')
async function line(agreement: Agreement, { locale = 'en' as 'ar' | 'en', grants = [] as string[], id = 9, at = now } = {}) {
  const i18n = createI18n({ legacy: false, locale, messages: { ar, en }, pluralRules })
  const sfc = loadSfc('components/vendor/AgreementTurn.vue', {
    useI18n: () => i18n.global, useVendorContext: () => ({ can: (grant: string) => grants.includes(grant) }), useAdminSession: () => ({ me: Vue.ref({ id }) }),
    flowSentence, isOwnTurn, daysSince, formatBusinessDate,
  })
  return (await sfc.html({ agreement, now: at })).replace(/<[^>]*>|[\u2066\u2069]/g, '').replaceAll('&#39;', '\'')
}
const standing = (name: keyof typeof AGREEMENT_FLOWS, over: Partial<Agreement> = {}) => dealAgreement({ flow: AGREEMENT_FLOWS[name], ...over })

describe('whose turn a deal is', () => {
  it('has a whole sentence for every flow of the contract in both locales, and none for a closed one', async () => {
    for (const locale of ['ar', 'en'] as const) for (const name of Object.keys(AGREEMENT_FLOWS) as (keyof typeof AGREEMENT_FLOWS)[]) {
      const text = await line(standing(name), { locale })
      if (name === 'closed') expect(text).toBe('')
      else { expect(text, name).toBeTruthy(); expect(text, name).not.toMatch(/vendor\.|[{}]/) }
    }
  })
  it('says it is the reader\'s turn only to who takes the step', async () => {
    expect(await line(standing('draft'), { id: SELLER })).toBe('Your turn: issue the deal · for 2 days')
    expect(await line(standing('draft'))).toBe('The seller\'s turn (Huda Salem): issue the deal · for 2 days')
    expect(await line(standing('awaiting_approval'), { id: SELLER })).toBe('The owner\'s turn: approve the deal · for 2 days')
    expect(await line(standing('awaiting_approval'), { grants: ['vendor.deals.approve'] })).toContain('Your turn: approve')
    expect(await line(standing('transfer_under_review'), { grants: ['vendor.billing.manage'] })).toContain('Your turn: review')
    expect(await line(standing('awaiting_payment'), { id: SELLER, grants: ['vendor.deals.approve', 'vendor.billing.manage'] })).toContain('The customer\'s turn')
  })
  it('names who approved, and dates what comes by itself', async () => {
    const approval = { by: { id: 1, display_name: 'Owner' }, at: '2031-01-01T10:00:00.000Z' }
    expect(await line(standing('draft_approved', { approval }), { id: SELLER })).toBe('Approved by Owner · Your turn: issue the deal · for 2 days')
    expect(await line(standing('scheduled'))).toBe('Starts at renewal on 01/02/2031')
  })
  it('counts Riyadh days with the right Arabic form', async () => {
    const after = (days: number) => line(standing('awaiting_payment'), { locale: 'ar', at: new Date(Date.parse('2031-01-01T10:00:00Z') + days * 86_400_000) })
    expect(await after(0)).toContain('منذ أقل من يوم'); expect(await after(1)).toContain('منذ يوم واحد'); expect(await after(2)).toContain('منذ يومين'); expect(await after(3)).toContain('منذ 3 أيام')
    expect(await after(11)).toContain('منذ 11 يومًا'); expect(await after(100)).toContain('منذ 100 يوم')
    // 21:30 UTC is already the next day in Riyadh.
    expect(await line(standing('awaiting_payment'), { at: new Date('2031-01-01T21:30:00Z') })).toContain('for one day')
  })
  it('words the standings the control plane answers with beside the named ones', async () => {
    const at = (over: Parameters<typeof agreementFlow>[0]) => line(dealAgreement({ flow: agreementFlow(over) }))
    expect(await at({ stage: 'issued', next: 'repair_delivery', reason: 'refunded' })).toContain('check the workspace')
    expect(await at({ stage: 'scheduled', turn: 'system', next: 'start_at_renewal', reason: 'deferred', on: '2031-02-01' })).toContain('tried again on 01/02/2031')
    expect(await at({ stage: 'scheduled', turn: 'customer', next: 'fit_usage', reason: 'deferred', on: '2031-02-01' })).toContain('use less')
    expect(await at({ stage: 'active', turn: 'system', next: 'none', reason: 'trial', on: '2031-02-01' })).toBe('Trial until 01/02/2031')
  })
  it('leaves the stage alone for a reason it does not know, or a dated sentence without its day', () => {
    expect(flowSentence({ ...agreementFlow(), reason: 'something_new' as never })).toBeNull()
    expect(flowSentence({ ...AGREEMENT_FLOWS.scheduled, on: null })).toBeNull()
  })
  it('names a limit by its field, with storage in its unit', () => {
    const t = (key: string) => key.split('.').at(-1)!
    expect(limitWords({ key: 'users.limit', used: 12, agreed: 5 }, t, () => false)).toEqual({ limit: 'users', used: '12', agreed: '5' })
    expect(limitWords({ key: 'storage.limit_mb', used: 20480, agreed: 10240 }, t, () => false)).toMatchObject({ used: ltr('20 GB'), agreed: ltr('10 GB') })
  })
})
