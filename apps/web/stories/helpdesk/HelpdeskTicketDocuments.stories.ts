import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import HelpdeskTicketDocuments from '../../app/components/helpdesk/HelpdeskTicketDocuments.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const readOnly = ['helpdesk.tickets.read', 'documents.items.read']
const writer = [...readOnly, 'helpdesk.tickets.write', 'documents.items.manage']
const access = (capabilities: string[]) => http.get('/api/v1/me', () => HttpResponse.json({ ...me, capabilities }))
const document = {
  id: 5, name: 'عقد الصيانة', visibility: 'restricted', active: true, expiry_date: null, write_date: '2026-12-01T08:00:00Z', revision: 1,
  file_count: 2, tags: [], context: { kind: 'helpdesk.ticket', id: 4, label: 'HD00004 · عطل الطابعة', href: '/helpdesk/4' },
  allowed_actions: { update: true, archive: true, restore: false, upload_file: true, manage_access: true },
}
const answer = (items: unknown[], capabilities = writer) => ({ parameters: { msw: { handlers: { api: [access(capabilities), http.get('/api/v1/documents', () => HttpResponse.json({ items, total: items.length }))] } } } })

const meta = {
  title: 'Helpdesk/HelpdeskTicketDocuments',
  component: HelpdeskTicketDocuments,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/helpdesk/[id].vue:214', 'المستندات المحفوظة على التذكرة: اسم كل مستند وعدد ملفاته وآخر تعديل مع رابط صفحته في المستندات، وزر يفتح إنشاء مستند جديد على هذه التذكرة لمن يملك صلاحية كتابة التذكرة وإدارة المستندات.'),
    ...answer([document]).parameters,
  },
  args: { ticketId: 4 },
} satisfies Meta<typeof HelpdeskTicketDocuments>
export default meta
type Story = StoryObj<typeof meta>

export const WithDocuments: Story = { name: 'مستندات موجودة' }
export const Empty: Story = { name: 'بلا مستندات', parameters: answer([]).parameters }
export const ReadOnly: Story = { name: 'قراءة فقط', parameters: answer([document], readOnly).parameters }
