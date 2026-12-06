import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import HelpdeskTicketQuotations from '../../app/components/helpdesk/HelpdeskTicketQuotations.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const readOnly = ['helpdesk.tickets.read', 'sales.read']
const writer = [...readOnly, 'helpdesk.tickets.write', 'sales.quotations.manage']
const access = (capabilities: string[]) => http.get('/api/v1/me', () => HttpResponse.json({ ...me, capabilities }))
const quotation = { id: 8, name: 'S00008', state: 'sent', amount_total: 1150, currency: 'SAR' }
const answer = (items: unknown[], capabilities = writer) => ({ parameters: { msw: { handlers: { api: [access(capabilities), http.get('/api/v1/helpdesk/tickets/4/quotations', () => HttpResponse.json({ items, total: items.length }))] } } } })

const meta = {
  title: 'Helpdesk/HelpdeskTicketQuotations',
  component: HelpdeskTicketQuotations,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/helpdesk/[id].vue:213', 'عروض أسعار التذكرة: رقم كل عرض وحالته وإجماليه مع رابط صفحته في المبيعات، وزر يكتب عرضًا جديدًا لعميل التذكرة. التذكرة المغلقة أو التي بلا عميل لا تأخذ عرضًا والبطاقة تذكر السبب.'),
    ...answer([quotation, { ...quotation, id: 9, name: 'S00009', state: 'draft', amount_total: 420 }]).parameters,
  },
  args: { ticketId: 4, closed: false, hasCustomer: true },
} satisfies Meta<typeof HelpdeskTicketQuotations>
export default meta
type Story = StoryObj<typeof meta>

export const WithQuotations: Story = { name: 'عروض موجودة' }
export const Empty: Story = { name: 'بلا عروض', parameters: answer([]).parameters }
export const NoCustomer: Story = { name: 'تذكرة بلا عميل', args: { hasCustomer: false }, parameters: answer([]).parameters }
export const ClosedTicket: Story = { name: 'تذكرة مغلقة', args: { closed: true } }
export const ReadOnly: Story = { name: 'قراءة فقط', parameters: answer([quotation], readOnly).parameters }
