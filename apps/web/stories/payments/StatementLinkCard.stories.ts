import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import StatementLinkCard from '../../app/components/payments/StatementLinkCard.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const manage = http.get('/api/v1/me', () => HttpResponse.json({ ...me, capabilities: ['payments.links.manage'] }))
const link = (body: object, status = 200) => ({ msw: { handlers: { api: [manage, http.get('/api/v1/payments/statements/5', () => HttpResponse.json(body, { status }))] } } })
const none = { customer_id: 5, issued_at: null, path: null, can_issue: true }

const meta = {
  title: 'Payments/StatementLinkCard',
  component: StatementLinkCard,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/customers/[id].vue:109', 'رابط كشف حساب العميل في سجله: إنشاء ونسخ وتغيير وإيقاف.'),
    ...link({ customer_id: 5, issued_at: '2026-10-31T10:15:00Z', path: '/pay/statement/3?access_token=tok-3', can_issue: true }),
  },
  args: { customerId: 5 },
} satisfies Meta<typeof StatementLinkCard>
export default meta
type Story = StoryObj<typeof meta>

export const Issued: Story = {}
export const AddressHidden: Story = { parameters: link({ customer_id: 5, issued_at: '2026-10-31T10:15:00Z', path: null, can_issue: false }) }
export const NotIssued: Story = { parameters: link(none) }
export const NotIssuedCannotIssue: Story = { parameters: link({ ...none, can_issue: false }) }
export const AccessRequired: Story = { parameters: link({ code: 'link_access_required', message: 'access required' }, 403) }
