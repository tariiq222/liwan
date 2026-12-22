import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import CrmIntakeForm from '../../../app/components/crm/settings/CrmIntakeForm.vue'
import { storyContext } from '../../support/context'
import { crmSettingsAccess, crmSources, noTurnstileIntake, serverIntake, webFormIntake } from './crmIntakeFixtures'

const serve = (...handlers: ReturnType<typeof http.get>[]) => ({ msw: { handlers: { api: [crmSettingsAccess(), crmSources, ...handlers] } } })
const create = (status: number, body: unknown) => http.post('/api/v1/crm/intakes', () => HttpResponse.json(body, { status }))
const patch = (status: number, body: unknown) => http.patch('/api/v1/crm/intakes/:id', () => HttpResponse.json(body, { status }))

const meta = {
  title: 'CRM/CrmIntakeForm',
  component: CrmIntakeForm,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/settings/apps/crm/intakes/new.vue:23', 'نموذج لوحة الإنشاء وصفحة تعديل قناة الاستقبال: الاسم وطريقة الوصول والمصدر والمسؤول ومطابقة المكرر وبريد العمل والتحقق من الزائر والحدود.'),
    ...serve(create(201, webFormIntake)),
  },
  render: args => ({ components: { CrmIntakeForm }, setup: () => ({ args }), template: '<div class="max-w-xl"><CrmIntakeForm v-bind="args" /></div>' }),
} satisfies Meta<typeof CrmIntakeForm>
export default meta
type Story = StoryObj<typeof meta>

export const New: Story = { name: 'جديدة' }
export const EditServer: Story = { name: 'تعديل قناة خادم', args: { intake: serverIntake }, parameters: serve(patch(200, serverIntake)) }
export const EditWebForm: Story = { name: 'تعديل نموذج موقع', args: { intake: webFormIntake }, parameters: serve(patch(200, webFormIntake)) }
export const TurnstileMissing: Story = { name: 'Turnstile غير مربوط', args: { intake: noTurnstileIntake }, parameters: serve(patch(200, noTurnstileIntake)) }
export const FieldRefused: Story = { name: 'رفض الخادم حقلًا', parameters: serve(create(422, { code: 'invalid', message: 'اسم القناة مستخدم.', field: 'name' })) }
export const Conflict: Story = { name: 'تعارض في النسخة', args: { intake: webFormIntake }, parameters: serve(patch(409, { code: 'conflict', message: 'تغيّرت القناة.' })) }
