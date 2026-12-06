import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import HelpdeskTicketTasks from '../../app/components/helpdesk/HelpdeskTicketTasks.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const readOnly = ['helpdesk.tickets.read', 'tasks.tasks.read']
const writer = [...readOnly, 'helpdesk.tickets.write', 'tasks.tasks.create']
const access = (capabilities: string[]) => http.get('/api/v1/me', () => HttpResponse.json({ ...me, capabilities }))
const task = { id: 3, name: 'الاتصال بالعميل بعد الإصلاح', state: 'open', priority: 'high', date_deadline: '2026-12-10T00:00:00Z', assignees: [{ id: 2, name: 'سارة القحطاني' }], source: 'personal', project: null, href: '/my-tasks/3' }
const answer = (items: unknown[], capabilities = writer) => ({ parameters: { msw: { handlers: { api: [access(capabilities), http.get('/api/v1/helpdesk/tickets/4/tasks', () => HttpResponse.json({ items, total: items.length }))] } } } })

const meta = {
  title: 'Helpdesk/HelpdeskTicketTasks',
  component: HelpdeskTicketTasks,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/helpdesk/[id].vue:261', 'مهام المتابعة على التذكرة: حالة كل مهمة وموعدها والمكلّفون بها مع رابط صفحتها، ونموذج يضيف مهمة لمن يملك صلاحية كتابة التذكرة وإنشاء المهام. التذكرة المغلقة لا تأخذ مهمة جديدة.'),
    ...answer([task, { ...task, id: 4, name: 'إرسال تقرير الزيارة', state: 'done', priority: 'normal', href: '/my-tasks/4' }]).parameters,
  },
  args: { ticketId: 4, closed: false },
} satisfies Meta<typeof HelpdeskTicketTasks>
export default meta
type Story = StoryObj<typeof meta>

export const WithTasks: Story = { name: 'مهام موجودة' }
export const Empty: Story = { name: 'بلا مهام', parameters: answer([]).parameters }
export const ClosedTicket: Story = { name: 'تذكرة مغلقة', args: { closed: true } }
export const ReadOnly: Story = { name: 'قراءة فقط', parameters: answer([task], readOnly).parameters }
