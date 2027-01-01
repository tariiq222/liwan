import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { MeSchema } from '@liwan/contracts'
import { http, HttpResponse } from 'msw'
import InboxChannelOffNotice from '../../app/components/inbox/InboxChannelOffNotice.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

// The tenant may write in Customer Messages, and neither channel module is writable: the state in which the notice draws.
const identity = MeSchema.parse({
  ...me,
  platform: {
    schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null, read_only: false,
    readable_features: ['inbox.enabled', 'inbox.whatsapp', 'inbox.tiktok'], writable_features: ['inbox.enabled'],
  },
})

const meta = {
  title: 'Inbox/InboxChannelOffNotice',
  component: InboxChannelOffNotice,
  parameters: {
    layout: 'padded',
    msw: { handlers: { api: [http.get('/api/v1/me', () => HttpResponse.json(identity))] } },
    ...storyContext('apps/web/app/components/inbox/InboxComposer.vue:404', 'تنبيه يظهر حين تكون قناة واتساب أو TikTok غير مفعّلة في مساحة العمل، فيشرح لماذا لا يظهر إجراء يرسل أو يغيّر شيئًا عند المزوّد. لا يرسم شيئًا في غير هذه الحالة.'),
  },
} satisfies Meta<typeof InboxChannelOffNotice>
export default meta
type Story = StoryObj<typeof meta>

export const WhatsApp: Story = { name: 'واتساب', args: { kind: 'whatsapp', description: 'المحادثة السابقة متاحة للقراءة، ويمكنك كتابة ملاحظات داخلية.' } }
export const TikTok: Story = { name: 'تيك توك', args: { kind: 'tiktok' } }
