import type { FinanceBankRuleProposal } from '@liwan/contracts'
import { afterEach, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import BankRuleProposalCard from '../BankRuleProposalCard.vue'

const proposal: FinanceBankRuleProposal = {
  id: 5,
  state: 'pending',
  rule: { id: 2, name: 'رسوم بنكية' },
  total: 57.5,
  company_total: 215.63,
  balanced: true,
  lines: [
    { account: { id: 40, name: '540001 رسوم بنكية' }, partner: null, label: 'رسوم', amount: 50, company_amount: 187.5, taxes: [{ id: 5, name: 'ضريبة 15%' }], analytic_distribution: [] },
    { account: { id: 41, name: '240001 ضريبة المدخلات' }, partner: null, label: '', amount: 7.5, company_amount: 28.13, taxes: [], analytic_distribution: [] },
  ],
}

afterEach(() => vi.unstubAllGlobals())

async function render(overrides: { proposal?: FinanceBankRuleProposal; foreign?: boolean; deciding?: 'confirm' | 'reject' | null } = {}) {
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, locale: ref('en') }))
  const page = {
    line: { foreign_currency: overrides.foreign ? 'USD' : null },
    statement: { currency: 'SAR' },
    currency: overrides.foreign ? 'USD' : 'SAR',
    deciding: overrides.deciding ?? null,
    rejectReason: '',
    pending: false,
    hydrated: true,
    decide: vi.fn(),
  }
  const pass = defineComponent({ props: ['title', 'rows'], setup: (props, { slots }) => () => h('section', [h('h3', props.title), slots.default?.(), ...(props.rows ?? []).map((row: { id: number }) => h('div', { 'data-row': row.id }, slots['mobile-row']?.({ row })))]) })
  const button = defineComponent({ props: ['label', 'disabled'], setup: (props, attrs) => () => h('button', { disabled: props.disabled, 'data-testid': (attrs.attrs as Record<string, string>)['data-testid'] }, props.label) })
  const app = createSSRApp(BankRuleProposalCard, { page, proposal: overrides.proposal ?? proposal } as never)
  app.component('SharedRecordSection', pass).component('SharedDataTable', pass).component('SharedInlineConfirm', pass).component('UButton', button)
    .component('UAlert', defineComponent({ props: ['title'], setup: props => () => h('p', props.title) }))
    .component('SharedStatusBadge', defineComponent({ props: ['label'], setup: props => () => h('span', props.label) })).component('UFormField', pass).component('UInput', defineComponent({ setup: () => () => h('input') }))
  return renderToString(app)
}

it('shows the rule, what it would book and the decision', async () => {
  const html = await render()
  expect(html).toContain('رسوم بنكية')
  expect(html).toContain('540001 رسوم بنكية')
  expect(html).toContain('240001 ضريبة المدخلات')
  expect(html).toContain('ضريبة 15%')
  expect(html).toContain('finance-bank-rule-proposal-confirm')
  expect(html).not.toContain('finance-bank-rule-proposal-unbalanced')
})

it('cannot be confirmed when the rule no longer clears the line', async () => {
  const html = await render({ proposal: { ...proposal, balanced: false } })
  expect(html).toContain('finance-bank-rule-proposal-unbalanced')
  expect(html).toMatch(/<button[^>]*disabled[^>]*>financeBank\.proposal\.actions\.confirm<\/button>/)
})

it('asks inline instead of showing the buttons while a decision is open', async () => {
  const html = await render({ deciding: 'reject' })
  expect(html).toContain('financeBank.proposal.reject.title')
  expect(html).not.toContain('finance-bank-rule-proposal-confirm')
})

it('names the side of each booked line and keeps the sign the server gives', async () => {
  const html = await render({ proposal: { ...proposal, total: 0, lines: [proposal.lines[0]!, { ...proposal.lines[1]!, amount: -50 }] } })
  expect(html).toContain('financeBank.proposal.sides.debit')
  expect(html).toContain('financeBank.proposal.sides.credit')
})

it('says a proposal the server could not work out in time is not computed, rather than that the rule does not clear the line', async () => {
  const html = await render({ proposal: { ...proposal, lines: [], total: 0, company_total: 0, balanced: false } })
  expect(html).toContain('financeBank.proposal.notComputed')
  expect(html).not.toContain('>financeBank.proposal.unbalanced<')
})
