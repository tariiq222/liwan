import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import LockedApplication from '../../app/components/subscription/LockedApplication.vue'
import { shellMe } from '../fixtures/shell'
import { feedbackAccepted, feedbackConfig } from '../handlers/feedback'
import { storyContext } from '../support/context'
const meta = { title: 'Subscription/LockedApplication', component: LockedApplication, parameters: { layout: 'padded', ...storyContext('apps/web/app/error.vue:79') },
  args: { application: 'إدارة العملاء', cause: 'not_in_plan', audience: 'manager', dataPath: null, heading: true } } satisfies Meta<typeof LockedApplication>
export default meta
type Story = StoryObj<typeof meta>
export const NotInPlanManager: Story = {}
export const NotInPlanMember: Story = { args: { audience: 'member' } }
export const NotInPlanVendorSupport: Story = { args: { audience: 'member', vendorSupport: true } }
export const PaymentSuspendedManager: Story = { args: { cause: 'payment_suspended', dataPath: '/crm' } }
export const PaymentSuspendedMember: Story = { args: { cause: 'payment_suspended', audience: 'member', dataPath: '/crm' } }
export const ReadOnlyReadable: Story = { args: { cause: 'read_only', dataPath: '/crm' } }
export const DemoReadOnly: Story = { args: { cause: 'demo', dataPath: '/inbox' } }
export const DemoVendorSupport: Story = { args: { cause: 'demo', dataPath: '/inbox', vendorSupport: true } }
export const NonSaas: Story = { args: { cause: 'not_enabled', audience: 'non_saas' } }
export const NoApplicationName: Story = { args: { application: null } }
export const UnderPageTitle: Story = { name: 'داخل صفحة لها عنوانها', args: { application: 'ربط المواقع', heading: false } }
export const NotInPlanTrialRequest: Story = {
  name: 'خارج الباقة: يمكن طلب تجربة',
  parameters: { msw: { handlers: { api: [http.get('/api/v1/me', () => HttpResponse.json(shellMe)), feedbackConfig(true), feedbackAccepted] } } },
}
