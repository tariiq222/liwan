import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import StatementCards from '../../app/components/payments/StatementCards.vue'
import { statementAddress } from '../fixtures/statement'
import { storyContext } from '../support/context'

const meta = {
  title: 'Payments/StatementCards',
  component: StatementCards,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/pay/statement/[id]/index.vue:46', 'البطاقات المحفوظة: حذفها يوقف الخصم التلقائي.'),
    msw: { handlers: { api: [http.post('/api/v1/public/payments/statements/3/cards/5/remove', () => HttpResponse.json({ code: 'card_not_removed', message: 'not removed' }, { status: 409 }))] } },
  },
  args: { address: statementAddress, cards: [{ id: 5, brand: 'mada', last_four: '1234' }], canAdd: true },
} satisfies Meta<typeof StatementCards>
export default meta
type Story = StoryObj<typeof meta>

export const WithCard: Story = {}
export const NoCards: Story = { args: { cards: [] } }
export const AddingOff: Story = { args: { canAdd: false } }
