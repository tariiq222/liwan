import type { Meta, StoryObj } from '@storybook/vue3-vite'
import PayPanel from '../../app/components/payments/PayPanel.vue'
import { statementAddress, statementPayable } from '../fixtures/statement'
import { storyContext } from '../support/context'

const meta = {
  title: 'Payments/PayPanel',
  component: PayPanel,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/pay/[kind]/[id]/index.vue:29', 'اختيار طريقة الدفع وزر الدفع، أو حالة المستند حين لا يُدفع.'),
  },
  args: { kind: 'invoice', link: { kind: 'statement', ...statementAddress, invoiceId: 12 }, payable: statementPayable, fetching: false, refetch: async () => {} },
} satisfies Meta<typeof PayPanel>
export default meta
type Story = StoryObj<typeof meta>

export const Payable: Story = {}
export const NoMethods: Story = { args: { payable: { ...statementPayable, options: [] } } }
export const Processing: Story = { args: { payable: { ...statementPayable, status: 'processing', options: [] } } }
export const Paid: Story = { args: { payable: { ...statementPayable, status: 'paid', options: [] } } }
/** Only credit notes cover it: the issuer closes it, so there is no button. */
export const Covered: Story = { args: { payable: { ...statementPayable, credit: 16905, amount_due: 0, status: 'covered', options: [] } } }
export const CoveredSettleable: Story = { args: { payable: { ...statementPayable, credit: 16905, amount_due: 0, status: 'covered', settleable: true, options: [] } } }
