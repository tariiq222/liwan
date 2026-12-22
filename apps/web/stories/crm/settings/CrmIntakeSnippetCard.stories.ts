import type { Meta, StoryObj } from '@storybook/vue3-vite'
import CrmIntakeSnippetCard from '../../../app/components/crm/settings/CrmIntakeSnippetCard.vue'
import { storyContext } from '../../support/context'
import { noTurnstileIntake, webFormIntake } from './crmIntakeFixtures'

const meta = {
  title: 'CRM/CrmIntakeSnippetCard',
  component: CrmIntakeSnippetCard,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/settings/apps/crm/intakes/[id]/edit.vue:39', 'شيفرة النموذج القابلة للنسخ لقناة نموذج الموقع: حقول الطلب وأداة Turnstile بمفتاح الموقع العام وإرسال JSON إلى مسار العملاء المحتملين.'),
  },
  args: { intake: webFormIntake },
  render: args => ({ components: { CrmIntakeSnippetCard }, setup: () => ({ args }), template: '<div class="max-w-2xl"><CrmIntakeSnippetCard v-bind="args" /></div>' }),
} satisfies Meta<typeof CrmIntakeSnippetCard>
export default meta
type Story = StoryObj<typeof meta>

export const Snippet: Story = { name: 'شيفرة' }
export const NoSiteKey: Story = { name: 'بلا مفتاح موقع', args: { intake: noTurnstileIntake } }
