import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import BranchStrictCard from '../../app/components/access/branches/BranchStrictCard.vue'
import PageContainer from '@liwan/ui/app/components/shared/layout/PageContainer.vue'
import { storyContext } from '../support/context'

const handler = (scope: string, enabled: boolean) => [
  http.get(`/api/v1/hr/payroll/branch-strictness`, () => HttpResponse.json({ scope, enabled })),
  http.patch(`/api/v1/hr/payroll/branch-strictness`, async ({ request }) => HttpResponse.json({ scope, ...(await request.json() as { enabled: boolean }) })),
]
const meta = {
  title: 'Access/BranchStrictCard', component: BranchStrictCard,
  parameters: { layout: 'fullscreen', ...storyContext('apps/web/app/pages/settings/apps/hr/index.vue:257'), msw: { handlers: { strict: handler('payroll', false) } } },
  args: { scope: 'payroll', path: '/api/v1/hr/payroll/branch-strictness', canRead: true, canEdit: true },
  render: args => ({ components: { BranchStrictCard, PageContainer }, setup: () => ({ args }), template: '<main class="liwan-shell-main"><PageContainer><BranchStrictCard v-bind="args" /></PageContainer></main>' }),
} satisfies Meta<typeof BranchStrictCard>
export default meta
type Story = StoryObj<typeof meta>
export const Off: Story = {}
export const On: Story = { parameters: { msw: { handlers: { strict: handler('payroll', true) } } } }
export const ViewOnly: Story = { args: { canEdit: false }, parameters: { msw: { handlers: { strict: handler('payroll', true) } } } }

const healthcare = (scope: 'healthcare' | 'healthcare_records', path: string, enabled: boolean): Story => ({
  args: { scope, path },
  parameters: { msw: { handlers: { strict: [
    http.get(path, () => HttpResponse.json({ scope, enabled })),
    http.patch(path, async ({ request }) => HttpResponse.json({ scope, ...(await request.json() as { enabled: boolean }) })),
  ] } } },
})
// The application switch starts off and the clinical records switch starts on.
export const Healthcare = healthcare('healthcare', '/api/v1/healthcare/branch-strictness', false)
export const HealthcareRecords = healthcare('healthcare_records', '/api/v1/healthcare/records/branch-strictness', true)
