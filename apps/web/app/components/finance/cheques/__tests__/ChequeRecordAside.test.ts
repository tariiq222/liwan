import type { FinanceCheque } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createSSRApp, defineComponent, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { formatAmount } from '../../invoices/formatAmount'
import ChequeRecordAside from '../ChequeRecordAside.vue'

afterEach(() => vi.unstubAllGlobals())

const row = (stage: 'estimated' | 'posted' | 'reversed', kind: 'D' | 'G' = 'D') => ({ tax: { id: 61, name: 'WHT' }, kind, base: 1000, amount: 50, currency: 'SAR', stage })
const cheque = (over: Record<string, unknown> = {}) => ({
  id: 44, name: 'CHK/44', cheque_number: '1001', cheque_bank_name: 'Bank', maturity_date: null, amount: 1000, net_amount: 950, currency: 'SAR',
  amount_in_words: 'words', is_sent: false, deposit: null, bounced_move: null, bounce_date: null, bounce_reason: null,
  partner: { id: 20, name: 'Vendor' }, journal: { id: 8, name: 'Bank journal' }, withholding_lines: [], ...over,
}) as unknown as FinanceCheque

async function render(value: FinanceCheque) {
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, locale: ref('en') }))
  const app = createSSRApp(ChequeRecordAside, { record: { cheque: value, backTo: '/finance/cheques', bouncedMoveTo: null } } as never)
    .component('SharedPropertiesPanel', defineComponent({ setup: (_p, { slots }) => () => h('dl', slots.default?.()) }))
    .component('SharedPropertyRow', defineComponent({ props: ['label', 'value'], setup: (p, { slots, attrs }) => () => h('div', { ...attrs, 'data-label': p.label }, slots.default?.() ?? p.value) }))
    .component('SharedStatusBadge', defineComponent({ setup: () => () => h('b') }))
    .component('NuxtLink', defineComponent({ setup: (_p, { slots }) => () => h('a', slots.default?.()) }))
  return await renderToString(app)
}

describe('ChequeRecordAside', () => {
  it('labels the amount gross and adds the amount written on the cheque while a deducted row stands', async () => {
    for (const stage of ['estimated', 'posted'] as const) {
      const html = await render(cheque({ withholding_lines: [row(stage)] }))
      expect(html).toContain('data-label="financeCheques.grossAmount"')
      expect(html).toContain('data-label="financeCheques.writtenAmount"')
      expect(html).toContain('data-label="financeCheques.writtenInWords"')
      expect(html).toContain(formatAmount(950))
    }
  })

  it('keeps the gross label and the words label after the deduction is reversed, without a written amount row', async () => {
    const html = await render(cheque({ withholding_lines: [row('reversed'), row('reversed', 'G')] }))
    expect(html).toContain('data-label="financeCheques.grossAmount"')
    expect(html).toContain('data-label="financeCheques.writtenInWords"')
    expect(html).not.toContain('financeCheques.writtenAmount')
    expect(html).not.toContain('data-label="financeCheques.amountInWords"')
  })

  it('shows one plain amount and the plain words label for a cheque without withholding or with only company-borne rows', async () => {
    for (const lines of [[], [row('posted', 'G')]]) {
      const html = await render(cheque({ withholding_lines: lines }))
      expect(html).toContain('data-label="financeCheques.columns.amount"')
      expect(html).not.toContain('financeCheques.grossAmount')
      expect(html).not.toContain('financeCheques.writtenAmount')
      expect(html).toContain('data-label="financeCheques.amountInWords"')
      expect(html).not.toContain('financeCheques.writtenInWords')
    }
  })
})
