import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SupportAccessCard from '../../app/components/access/support/SupportAccessCard.vue'
import PageContainer from '@liwan/ui/app/components/shared/layout/PageContainer.vue'
import { storyContext } from '../support/context'

const off = { support_access_enabled: true, approval_settings: false, version: 'p1-v1' }
const meta = {
  title: 'Access/SupportAccessCard', component: SupportAccessCard,
  parameters: {
    layout: 'fullscreen', ...storyContext('apps/web/app/pages/settings/team/index.vue:129'),
    msw: { handlers: { supportAccess: [http.patch('/api/v1/admin/support-access', async ({ request }) => {
      const body = await request.json() as { support_access_enabled: boolean; approval_settings: boolean }
      return HttpResponse.json({ support_access_enabled: body.support_access_enabled, approval_settings: body.approval_settings, version: 'p1-v2' })
    })] } },
  },
  args: { access: off, canEdit: true, reloadAccess: async () => off },
  render: args => ({ components: { SupportAccessCard, PageContainer }, setup: () => ({ args }), template: '<main class="liwan-shell-main"><PageContainer><SupportAccessCard v-bind="args" /></PageContainer></main>' }),
} satisfies Meta<typeof SupportAccessCard>
export default meta
type Story = StoryObj<typeof meta>
export const Off: Story = {}
export const On: Story = { args: { access: { support_access_enabled: true, approval_settings: true, version: 'p1-v1' } } }
export const ViewOnly: Story = { args: { canEdit: false } }

export const AccessDisabled: Story = { args: { access: { support_access_enabled: false, approval_settings: false, version: 'p1-v1' } } }
