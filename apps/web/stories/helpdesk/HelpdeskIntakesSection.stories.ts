import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import HelpdeskIntakesSection from '../../app/components/helpdesk/settings/HelpdeskIntakesSection.vue'
import { storyContext } from '../support/context'
import { intakeRows } from './helpdeskFixtures'

// A switch saves at once with `PATCH /api/v1/helpdesk/intakes/<id>`, which answers the whole saved intake.
const save = http.patch('/api/v1/helpdesk/intakes/:id', async ({ params, request }) => {
  const body = await request.json() as { enabled?: boolean }
  const saved = intakeRows.find(row => row.id === Number(params.id))!
  return HttpResponse.json({ ...saved, ...body })
})

const meta = {
  title: 'Helpdesk/HelpdeskIntakesSection',
  component: HelpdeskIntakesSection,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/settings/apps/helpdesk/index.vue:103', 'بوابات استقبال الدعم في الإعدادات: اسم كل بوابة وفريقها وتصنيفها وأولويتها، ومفتاح تفعيل يحفظ فورًا، وروابط إلى لوحة الإنشاء وصفحة التعديل. البوابة المعطلة ترفض مفتاحها.'),
    msw: { handlers: { api: [save] } },
  },
  args: { rows: intakeRows, canEdit: true },
} satisfies Meta<typeof HelpdeskIntakesSection>
export default meta
type Story = StoryObj<typeof meta>

export const Intakes: Story = { name: 'بوابات' }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canEdit: false } }
export const Empty: Story = { name: 'لا بوابات', args: { rows: [] } }
