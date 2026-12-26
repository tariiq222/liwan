import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SalesOrderSubscriptionForm from '../../app/components/sales/SalesOrderSubscriptionForm.vue'
import { storyContext } from '../support/context'
import { orderSubscription, orderSubscriptionTerms } from './salesFixtures'

const saved = http.put('/api/v1/sales/orders/1/subscription', () => HttpResponse.json(orderSubscription))
const removed = http.delete('/api/v1/sales/orders/1/subscription', () => HttpResponse.json({ terms: null, problem: null, subscription: null }))
const refused = (status: number, body: object) => http.put('/api/v1/sales/orders/1/subscription', () => HttpResponse.json(body, { status }))

const meta = {
  title: 'Sales/SalesOrderSubscriptionForm',
  component: SalesOrderSubscriptionForm,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/sales/[id].vue:341', 'لوحة شروط الاشتراك المضمّنة في صفحة السجل: الدورة وأول يوم فوترة وبيانات المسؤول وعنوان مساحة العمل الاختياري، مع حفظ أو إزالة الشروط.'),
    msw: { handlers: { api: [saved, removed] } },
  },
  args: { orderId: 1, terms: null },
} satisfies Meta<typeof SalesOrderSubscriptionForm>
export default meta
type Story = StoryObj<typeof meta>

export const NewTerms: Story = { name: 'إضافة شروط اشتراك' }
export const EditTerms: Story = { name: 'تعديل أو إزالة الشروط', args: { terms: orderSubscriptionTerms } }
export const FieldRefused: Story = {
  name: 'رفض حقل من الخادم',
  args: { terms: orderSubscriptionTerms },
  parameters: { msw: { handlers: { api: [refused(422, { code: 'invalid', message: 'bad', field: 'workspace_slug' }), removed] } } },
}
export const ReasonRefused: Story = {
  name: 'رفض بسبب عملة العرض',
  args: { terms: orderSubscriptionTerms },
  parameters: { msw: { handlers: { api: [refused(422, { code: 'invalid', message: 'bad', details: { reason: 'currency' } }), removed] } } },
}
export const AdministratorMissing: Story = {
  name: 'بيانات المسؤول ناقصة',
  args: { terms: orderSubscriptionTerms },
  parameters: { msw: { handlers: { api: [refused(422, { code: 'invalid', message: 'bad', details: { reason: 'administrator_missing' } }), removed] } } },
}
