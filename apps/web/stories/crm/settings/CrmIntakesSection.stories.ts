import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import CrmIntakesSection from '../../../app/components/crm/settings/CrmIntakesSection.vue'
import { storyContext } from '../../support/context'
import { crmSettingsAccess, intakeList } from './crmIntakeFixtures'

const list = (body: unknown, status = 200) => http.get('/api/v1/crm/intakes', () => HttpResponse.json(body, { status }))
const serve = (...handlers: ReturnType<typeof http.get>[]) => ({ msw: { handlers: { api: handlers } } })

const meta = {
  title: 'CRM/CrmIntakesSection',
  component: CrmIntakesSection,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/settings/apps/crm/index.vue:63', 'قنوات استقبال العملاء المحتملين في إعدادات إدارة العملاء: الاسم وطريقة الوصول والمصدر والمسؤول، وزر إضافة ومفتاح إيقاف لكل قناة.'),
    ...serve(crmSettingsAccess(), list(intakeList)),
  },
  args: { canEdit: true },
} satisfies Meta<typeof CrmIntakesSection>
export default meta
type Story = StoryObj<typeof meta>

export const Intakes: Story = { name: 'قنوات' }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canEdit: false } }
export const Empty: Story = { name: 'لا قنوات', parameters: serve(crmSettingsAccess(), list({ items: [], total: 0 })) }
export const Failed: Story = { name: 'تعذر التحميل', parameters: serve(crmSettingsAccess(), list({ code: 'server_error', message: 'تعذر التحميل' }, 500)) }
