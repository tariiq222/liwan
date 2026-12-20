import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { FinanceBankRuleProposalSchema, type FinanceBankRuleProposal } from '@liwan/contracts'
import { reactive } from 'vue'
import BankRuleProposalCard from '../../app/components/finance/bank/BankRuleProposalCard.vue'
import type { BankReconcileState } from '../../app/components/finance/bank/useBankReconcilePage'
import { storyContext } from '../support/context'

const proposal = FinanceBankRuleProposalSchema.parse({
  id: 5,
  state: 'pending',
  rule: { id: 2, name: 'رسوم بنكية' },
  total: 57.5,
  company_total: 57.5,
  balanced: true,
  lines: [
    { account: { id: 40, name: '540001 رسوم بنكية' }, partner: null, label: 'رسوم تحويل', amount: 50, company_amount: 50, taxes: [{ id: 5, name: 'ضريبة القيمة المضافة 15%' }], analytic_distribution: [{ account: { id: 9, name: 'الفرع الرئيسي', code: 'CC1' }, percent: 100 }] },
    { account: { id: 41, name: '240001 ضريبة المدخلات' }, partner: null, label: 'ضريبة القيمة المضافة 15%', amount: 7.5, company_amount: 7.5, taxes: [], analytic_distribution: [] },
  ],
})

function pageState(overrides: { proposal?: FinanceBankRuleProposal; foreign?: string; deciding?: 'confirm' | 'reject' | null } = {}) {
  return reactive({
    line: { foreign_currency: overrides.foreign ?? null },
    statement: { currency: 'SAR' },
    currency: overrides.foreign ?? 'SAR',
    deciding: overrides.deciding ?? null,
    rejectReason: '',
    pending: false,
    hydrated: true,
    decide: () => Promise.resolve(),
  }) as unknown as BankReconcileState
}

const meta = {
  title: 'Finance/BankRuleProposalCard',
  component: BankRuleProposalCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/finance/bank/ReconcileBody.vue:67', 'اقتراح قاعدة المطابقة على سطر كشف بنكي في صفحة تسوية السطر: القيود التي ستُسجَّل، وتأكيد الاقتراح أو رفضه.') },
  render: args => ({
    components: { BankRuleProposalCard },
    setup: () => ({ args }),
    template: '<div class="max-w-4xl"><BankRuleProposalCard v-bind="args" /></div>',
  }),
} satisfies Meta<typeof BankRuleProposalCard>
export default meta
type Story = StoryObj<typeof meta>

export const Pending: Story = { name: 'اقتراح بانتظار القرار', args: { page: pageState(), proposal } }
export const ConfirmQuestion: Story = { name: 'سؤال التأكيد', args: { page: pageState({ deciding: 'confirm' }), proposal } }
export const RejectQuestion: Story = { name: 'سؤال الرفض بسبب اختياري', args: { page: pageState({ deciding: 'reject' }), proposal } }
export const ForeignCurrency: Story = {
  name: 'سطر بعملة أجنبية',
  args: {
    page: pageState({ foreign: 'USD' }),
    proposal: { ...proposal, total: 15.33, company_total: 57.5, lines: proposal.lines.map(line => ({ ...line, amount: Math.round(line.amount / 3.75 * 100) / 100 })) },
  },
}
// A bank fee is money out: the bank line is a credit, so the rule books debits (positive) and a refund would be a credit (negative).
export const CreditSide: Story = {
  name: 'قيد دائن في القاعدة',
  args: { page: pageState(), proposal: { ...proposal, total: 0, company_total: 0, lines: [{ ...proposal.lines[0]!, amount: 50, company_amount: 50 }, { ...proposal.lines[1]!, amount: -50, company_amount: -50 }] } },
}
export const NotBalanced: Story = { name: 'القاعدة لا تغطي المبلغ', args: { page: pageState(), proposal: { ...proposal, balanced: false } } }
