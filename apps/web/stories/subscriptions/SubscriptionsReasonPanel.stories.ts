import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SubscriptionsReasonPanel from '../../app/components/subscriptions/SubscriptionsReasonPanel.vue'
import { storyContext } from '../support/context'
import { SUBSCRIPTIONS_ALL, activeSubscription, endedSubscription, foundingSubscription, overdueSubscription, subscriptionsMeWith, suspendedSubscription } from './subscriptionsFixtures'

const session = http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith(SUBSCRIPTIONS_ALL)))
const accepted = (path: string, record: object) => ({ msw: { handlers: { api: [session, http.post(`/api/v1/subscriptions/${(record as { id: number }).id}/${path}`, () => HttpResponse.json(record))] } } })
const refused = (id: number, path: string, body: object, status: number) => ({ msw: { handlers: { api: [session, http.post(`/api/v1/subscriptions/${id}/${path}`, () => HttpResponse.json(body, { status }))] } } })

const meta = {
  title: 'Subscriptions/SubscriptionsReasonPanel',
  component: SubscriptionsReasonPanel,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/[id].vue:89', 'سؤال داخل الصفحة لإجراء يحتاج سببًا: نهاية التأسيس، التجديد، التفعيل اليدوي، التغطية، والإنهاء.'), ...accepted('end', endedSubscription) },
  args: { subscription: activeSubscription, kind: 'end' },
} satisfies Meta<typeof SubscriptionsReasonPanel>
export default meta
type Story = StoryObj<typeof meta>

export const End: Story = { name: 'إنهاء الاشتراك (نهائي)' }
export const FoundingEnd: Story = { name: 'نهاية فترة التأسيس', args: { subscription: foundingSubscription, kind: 'foundingEnd' }, parameters: accepted('founding-end', foundingSubscription) }
export const StopRenewal: Story = { name: 'إيقاف التجديد', args: { kind: 'stopRenewal' }, parameters: accepted('renewal/stop', activeSubscription) }
export const ResumeRenewal: Story = { name: 'استئناف التجديد', args: { subscription: { ...activeSubscription, renewal_stopped: true }, kind: 'resumeRenewal' }, parameters: accepted('renewal/resume', activeSubscription) }
export const Activate: Story = { name: 'تفعيل يدوي', args: { subscription: suspendedSubscription, kind: 'activate' }, parameters: accepted('activate', activeSubscription) }
export const Cover: Story = { name: 'تغطية الفترة المستحقة', args: { subscription: overdueSubscription, kind: 'cover' }, parameters: accepted('cover', activeSubscription) }
export const Refused: Story = { name: 'رفض الخادم', args: { subscription: overdueSubscription, kind: 'cover' }, parameters: refused(3, 'cover', { code: 'conflict', message: 'nothing due', details: { reason: 'nothing_due', requested_period_start: '2026-12-01', requested_period_end: '2026-12-31', period_start: null, period_end: null } }, 409) }
export const PeriodChanged: Story = { name: 'تغيّرت الفترة منذ فتح الصفحة', args: { subscription: overdueSubscription, kind: 'cover' }, parameters: refused(3, 'cover', { code: 'conflict', message: 'period changed', details: { reason: 'period_changed', requested_period_start: '2026-12-01', requested_period_end: '2026-12-31', period_start: '2027-01-01', period_end: '2027-01-31' } }, 409) }
