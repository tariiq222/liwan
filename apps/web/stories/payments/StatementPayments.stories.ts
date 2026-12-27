import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import StatementPayments from '../../app/components/payments/StatementPayments.vue'
import { statementAddress, statementPayments } from '../fixtures/statement'
import { storyContext } from '../support/context'

const list = (body: object) => ({ msw: { handlers: { api: [http.get('/api/v1/public/payments/statements/3/payments', () => HttpResponse.json(body))] } } })

const meta = {
  title: 'Payments/StatementPayments',
  component: StatementPayments,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/pay/statement/[id]/index.vue:45', 'ما دفعه العميل وما أُعيد إليه.'),
    ...list({ items: statementPayments, total: statementPayments.length }),
  },
  args: { address: statementAddress },
} satisfies Meta<typeof StatementPayments>
export default meta
type Story = StoryObj<typeof meta>

export const List: Story = {}
export const Empty: Story = { parameters: list({ items: [], total: 0 }) }
