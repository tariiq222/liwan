import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import CrmIntakeKeysCard from '../../../app/components/crm/settings/CrmIntakeKeysCard.vue'
import { storyContext } from '../../support/context'
import { KEY_VALUE, keyScopes, keys, publishableKey } from '../../settings/integrationFixtures'
import { crmSettingsAccess, serverIntake, webFormIntake } from './crmIntakeFixtures'

const serve = (...handlers: ReturnType<typeof http.get>[]) => ({
  msw: { handlers: { api: [
    crmSettingsAccess(),
    http.get('/api/v1/integrations/keys', () => HttpResponse.json(keys)),
    http.get('/api/v1/integrations/key-scopes', () => HttpResponse.json(keyScopes)),
    ...handlers,
  ] } },
})
const created = http.post('/api/v1/integrations/keys', () => HttpResponse.json({ key: publishableKey, value: KEY_VALUE.replace('_sk_', '_pk_') }, { status: 201 }))

const meta = {
  title: 'CRM/CrmIntakeKeysCard',
  component: CrmIntakeKeysCard,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/settings/apps/crm/intakes/[id]/edit.vue:38', 'مفاتيح قناة الاستقبال: المفاتيح المربوطة بها، وإيقاف المفتاح وتدويره، ونموذج مفتاح جديد (سري لقناة الخادم وعام مع مصادره لنموذج الموقع) تظهر قيمته مرة واحدة.'),
    ...serve(created),
  },
  args: { intake: webFormIntake },
  render: args => ({ components: { CrmIntakeKeysCard }, setup: () => ({ args }), template: '<div class="max-w-2xl"><CrmIntakeKeysCard v-bind="args" /></div>' }),
} satisfies Meta<typeof CrmIntakeKeysCard>
export default meta
type Story = StoryObj<typeof meta>

export const WebForm: Story = { name: 'نموذج موقع' }
export const ServerWithoutKeys: Story = { name: 'قناة خادم بلا مفاتيح', args: { intake: serverIntake } }
export const NoScope: Story = { name: 'لا نطاق للمفاتيح', parameters: { msw: { handlers: { api: [crmSettingsAccess(), http.get('/api/v1/integrations/keys', () => HttpResponse.json(keys)), http.get('/api/v1/integrations/key-scopes', () => HttpResponse.json({ items: [], total: 0 }))] } } } }
export const ReadingOnly: Story = { name: 'قراءة فقط', parameters: { msw: { handlers: { api: [crmSettingsAccess(false), http.get('/api/v1/integrations/keys', () => HttpResponse.json(keys))] } } } }
