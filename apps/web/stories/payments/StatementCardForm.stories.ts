import type { Meta, StoryObj } from '@storybook/vue3-vite'
import StatementCardForm from '../../app/components/payments/StatementCardForm.vue'
import { statementAddress } from '../fixtures/statement'
import { storyContext } from '../support/context'

const meta = {
  title: 'Payments/StatementCardForm',
  component: StatementCardForm,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/pay/statement/[id]/card.vue:23', 'حفظ بطاقة: قيمها تذهب إلى البوابة وحدها.'),
  },
  args: { address: statementAddress, providerId: 7, merchant: 'ليوان' },
} satisfies Meta<typeof StatementCardForm>
export default meta
type Story = StoryObj<typeof meta>

export const Empty: Story = {}
