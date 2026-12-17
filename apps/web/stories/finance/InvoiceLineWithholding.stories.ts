import type { Meta, StoryObj } from '@storybook/vue3-vite'
import type { FinanceInvoiceWithholdingOption } from '@liwan/contracts'
import { ref } from 'vue'
import InvoiceLineWithholding from '../../app/components/finance/invoices/InvoiceLineWithholding.vue'
import { selectedWithholding } from '../../app/components/finance/invoices/invoiceWithholding'
import { storyContext } from '../support/context'

const option = (id: number, kind: 'D' | 'G', category: FinanceInvoiceWithholdingOption['category'], rate: number, active = true): FinanceInvoiceWithholdingOption =>
  ({ tax: { id, name: `استقطاع ${rate}% ${kind}` }, kind, category, rate, active })
// The stock chart ships the deducted taxes archived; the company has activated only the royalties one.
const options = [
  option(11, 'D', 'rental', 5, false), option(12, 'G', 'rental', 5),
  option(21, 'D', 'royalties', 15), option(22, 'G', 'royalties', 15),
  option(31, 'D', 'managerial', 20, false), option(32, 'G', 'managerial', 20, false),
]

const meta = {
  title: 'Finance/InvoiceLineWithholding',
  component: InvoiceLineWithholding,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/components/finance/invoices/InvoiceForm.vue:403', 'اختيار استقطاع بند الخدمات في فاتورة مورّد غير مقيم: الفئة ثم من يتحمل الضريبة (تُخصم من المورّد أو تتحملها الشركة مع شرح كلفتها)، والخيارات المؤرشفة معطلة بسببها، والبند الناقص معلَّم. الضريبة المختارة ضريبة من ضرائب البند ولا حساب في المتصفح.'),
  },
  render: args => ({
    components: { InvoiceLineWithholding },
    setup() {
      const chosen = ref<FinanceInvoiceWithholdingOption | null>(args.selected)
      const choose = (value: FinanceInvoiceWithholdingOption | null) => { chosen.value = value }
      return { args, chosen, choose, selectedWithholding }
    },
    template: '<div class="max-w-xl"><InvoiceLineWithholding v-bind="args" :selected="chosen" @select="choose" /></div>',
  }),
} satisfies Meta<typeof InvoiceLineWithholding>
export default meta
type Story = StoryObj<typeof meta>

const base = { options, mode: 'enforce' as const, selected: null, index: 0, canReadTaxes: true }
export const MissingRequired: Story = { name: 'ناقص — مطلوب قبل الدفع', args: { ...base, state: 'missing' } }
export const MissingSuggested: Story = { name: 'ناقص — مقترح فقط', args: { ...base, mode: 'suggest', state: 'missing' } }
export const DeductedSelected: Story = { name: 'مخصوم من المورّد', args: { ...base, state: 'covered', selected: options[2]! } }
export const CompanyBornSelected: Story = { name: 'تتحملها الشركة — شرح الكلفة والخيار المخصوم مؤرشف', args: { ...base, state: 'covered', selected: options[1]! } }
export const NoRightToTaxes: Story = { name: 'مؤرشفة بلا صلاحية الضرائب', args: { ...base, state: 'covered', selected: options[1]!, canReadTaxes: false } }
export const Disabled: Story = { name: 'معطّل أثناء الحفظ', args: { ...base, state: 'covered', selected: options[2]!, disabled: true } }
export const Updating: Story = { name: 'قيد التحديث — خيارات الإجابة السابقة بلا اختيار', args: { ...base, state: 'open', disabled: true, updating: true } }
