import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import CrmIntakeSnippetCard from '../../../app/components/crm/settings/CrmIntakeSnippetCard.vue'
import { storyContext } from '../../support/context'
import { crmSettingsAccess, intakeSites, uncheckedIntakeSites, webFormIntake } from './crmIntakeFixtures'

const serve = (sites: unknown) => ({ msw: { handlers: { api: [crmSettingsAccess(), http.get('/api/v1/integrations/sites', () => HttpResponse.json(sites as Record<string, unknown>))] } } })

const meta = {
  title: 'CRM/CrmIntakeSnippetCard',
  component: CrmIntakeSnippetCard,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/settings/apps/crm/intakes/[id]/edit.vue:43', 'شيفرة نموذج موقع يرسل إلى هذه القناة: اختيار النموذج وحقول الطلب وأداة Turnstile بمفتاح الموقع العام وإرسال JSON إلى مسار العملاء المحتملين.'),
    ...serve(intakeSites),
  },
  args: { intake: webFormIntake },
  render: args => ({ components: { CrmIntakeSnippetCard }, setup: () => ({ args }), template: '<div class="max-w-2xl"><CrmIntakeSnippetCard v-bind="args" /></div>' }),
} satisfies Meta<typeof CrmIntakeSnippetCard>
export default meta
type Story = StoryObj<typeof meta>

export const Snippet: Story = { name: 'شيفرة' }
export const NoSiteKey: Story = { name: 'موقع بلا Turnstile', parameters: serve(uncheckedIntakeSites) }
