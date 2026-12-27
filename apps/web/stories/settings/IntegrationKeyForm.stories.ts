import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import IntegrationKeyForm from '../../app/components/settings/IntegrationKeyForm.vue'
import { storyContext } from '../support/context'
import { KEY_VALUE, keyBindingOptions, keyCustomerOptions, keyScopes, publishableKey, secretKey, ticketKey } from './integrationFixtures'

const serve = (status: number, body: unknown) => ({
  msw: { handlers: { integrations: [
    http.get('/api/v1/integrations/key-scopes/:scope/binding-options', () => HttpResponse.json(keyBindingOptions)),
    http.get('/api/v1/integrations/key-scopes/:scope/customer-options', ({ request }) => {
      const q = new URL(request.url).searchParams.get('q') ?? ''
      const items = keyCustomerOptions.items.filter(item => item.name.includes(q))
      return HttpResponse.json({ items, total: items.length })
    }),
    http.post('/api/v1/integrations/keys', () => HttpResponse.json(body, { status })),
  ] } },
})

const meta = {
  title: 'Settings/IntegrationKeyForm', component: IntegrationKeyForm,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations/keys/new.vue:19', 'نموذج لوحة مفتاح جديد: الاسم والنوع والنطاقات والسجل المربوط والعميل وحد الطلبات والمصادر، ثم إظهار القيمة مرة واحدة.') },
  args: { scopes: keyScopes.items, backTo: '/settings/integrations' },
  render: args => ({ components: { IntegrationKeyForm }, setup: () => ({ args }), template: '<div class="max-w-xl"><IntegrationKeyForm v-bind="args" /></div>' }),
} satisfies Meta<typeof IntegrationKeyForm>
export default meta
type Story = StoryObj<typeof meta>

export const Empty: Story = { name: 'فارغ', parameters: serve(201, { key: secretKey, value: KEY_VALUE }) }
export const NoScopes: Story = { name: 'لا نطاقات بعد', args: { scopes: [] }, parameters: serve(201, { key: secretKey, value: KEY_VALUE }) }
export const FieldRefused: Story = { name: 'رفض الخادم حقلًا', parameters: serve(422, { code: 'invalid', message: 'السجل المربوط خارج الشركة الحالية.', field: 'bound_record' }) }
export const PublishableCreated: Story = { name: 'مفتاح قابل للنشر', parameters: serve(201, { key: publishableKey, value: KEY_VALUE.replace('_sk_', '_pk_') }) }
export const TicketCustomer: Story = {
  name: 'مفتاح تذاكر: اختيار العميل', parameters: serve(201, { key: ticketKey, value: KEY_VALUE }),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const scope = await canvas.findByRole('checkbox', { name: 'إنشاء تذاكر دعم' })
    await waitFor(() => expect(scope).toBeEnabled())
    await userEvent.click(scope)
    await userEvent.click(await canvas.findByTestId('integration-key-customer-picker-option-52'))
    await userEvent.type(canvas.getByTestId('integration-key-customer-picker-search'), 'النخيل')
    await expect(await canvas.findByTestId('integration-key-customer-selected')).toHaveTextContent('شركة الأفق')
  },
}
