import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import StatementInvoices from '../../app/components/payments/StatementInvoices.vue'
import { statementAddress, statementInvoices } from '../fixtures/statement'
import { storyContext } from '../support/context'

const list = (body: object, status = 200) => ({ msw: { handlers: { api: [http.get('/api/v1/public/payments/statements/3/invoices', () => HttpResponse.json(body, { status }))] } } })

const meta = {
  title: 'Payments/StatementInvoices',
  component: StatementInvoices,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/pay/statement/[id]/index.vue:43', 'فواتير العميل في كشف حسابه: المستحقة أولًا ثم الكل.'),
    ...list({ items: statementInvoices, total: statementInvoices.length }),
  },
  args: { address: statementAddress, open: false },
} satisfies Meta<typeof StatementInvoices>
export default meta
type Story = StoryObj<typeof meta>

export const All: Story = {}
export const Paged: Story = { parameters: list({ items: statementInvoices, total: 45 }) }
export const Empty: Story = { args: { open: true }, parameters: list({ items: [], total: 0 }) }
export const Busy: Story = { parameters: list({ code: 'rate_limited', message: 'too many requests' }, 429) }
