import { describe, expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import type { ClientTurn } from '@liwan/commercial-contracts'
import ar from '../../../i18n/locales/ar/vendor.json'
import en from '../../../i18n/locales/en/vendor.json'
import { pluralRules } from '../../../i18n/pluralRules'
import { flowSentence } from '../../utils/vendorAgreementFlow'
import { daysSince } from '../../utils/vendorAttention'
import { formatBusinessDate } from '../../utils/vendorTime'
import { loadSfc } from './sfc'

const now = new Date('2031-01-03T10:00:00Z')
const turn = (over: Partial<ClientTurn>): ClientTurn => ({ stage: 'draft', turn: 'seller', next: 'issue', reason: null, since: '2031-01-01T08:00:00.000Z', on: null, mine: false, ...over })
async function line(value: ClientTurn, { locale = 'en' as 'ar' | 'en', seller = null as string | null } = {}) {
  const i18n = createI18n({ legacy: false, locale, messages: { ar, en }, pluralRules })
  const sfc = loadSfc('components/vendor/ClientTurn.vue', { useI18n: () => i18n.global, flowSentence, daysSince, formatBusinessDate })
  return (await sfc.html({ turn: value, seller, now })).replaceAll('</span>', ' ').replace(/<[^>]*>|[\u2066\u2069]/g, '').replaceAll('&#39;', '\'').replace(/\s+/g, ' ').trim()
}

describe('a board row\'s turn', () => {
  it('says whose turn it is, for what and for how long, in both languages', async () => {
    expect(await line(turn({}))).toBe('The seller\'s turn issue the deal · for 2 days')
    expect(await line(turn({}), { seller: 'Huda Salem' })).toBe('The seller\'s turn (Huda Salem) issue the deal · for 2 days')
    expect(await line(turn({ stage: 'awaiting_approval', turn: 'owner', next: 'approve', reason: 'below_floor' }))).toBe('The owner\'s turn approve the deal · for 2 days')
    expect(await line(turn({ turn: 'customer', next: 'pay', stage: 'issued', on: '2031-01-10' }))).toContain('The customer\'s turn pay the invoice due on')
    expect(await line(turn({ turn: 'finance', next: 'review_transfer', reason: 'transfer_under_review', stage: 'issued' }))).toBe('Finance\'s turn review the bank transfer · for 2 days')
    expect(await line(turn({ stage: 'awaiting_approval', turn: 'owner', next: 'approve', reason: 'below_floor' }), { locale: 'ar' })).toBe('الدور على المالك الموافقة على الصفقة · منذ يومين')
  })
  it('calls it the reader\'s own when the server says so', async () => {
    expect(await line(turn({ mine: true }), { seller: 'Huda Salem' })).toBe('Your turn issue the deal · for 2 days')
  })
  it('says what happens by itself without naming anyone, and falls back to the stage', async () => {
    expect(await line(turn({ stage: 'active', turn: 'system', next: 'none', on: '2031-02-01' }))).toBe('In force')
    expect(await line(turn({ stage: 'active', turn: 'system', next: 'first_invoice', reason: 'trial', on: '2031-01-09' }))).toMatch(/^Trial until /)
    expect(await line(turn({ stage: 'ended', turn: 'none', next: 'none' }))).toBe('Ended')
    expect(await line(turn({ stage: 'active', turn: 'system', next: 'none' }), { locale: 'ar' })).toBe('سارية')
  })
})
