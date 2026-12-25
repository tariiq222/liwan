import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { delay, http, HttpResponse } from 'msw'
import CustomerOwnerHistory from '../../app/components/customers/CustomerOwnerHistory.vue'
import { storyContext } from '../support/context'
import { ownerHistory } from './customerFixtures'

const history = (answer: Parameters<typeof http.get>[1]) => ({ msw: { handlers: { api: [http.get('/api/v1/customers/1/history', answer)] } } })

const meta = {
  title: 'Customers/CustomerOwnerHistory',
  component: CustomerOwnerHistory,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/customers/[id].vue:112', 'سجل المسؤولية في صفحة العميل، للقراءة فقط: من غيّر الموظف المسؤول ومتى ومن مَن إلى مَن، الأحدث أولًا وبترقيم.'),
    ...history(() => HttpResponse.json(ownerHistory)),
  },
  args: { customerId: 1 },
} satisfies Meta<typeof CustomerOwnerHistory>
export default meta
type Story = StoryObj<typeof meta>

export const Changes: Story = { name: 'تغييرات' }
export const Paged: Story = { name: 'أكثر من صفحة', parameters: history(() => HttpResponse.json({ ...ownerHistory, total: 24 })) }
export const Empty: Story = { name: 'لا توجد تغييرات', parameters: history(() => HttpResponse.json({ items: [], total: 0 })) }
export const Loading: Story = { name: 'جارٍ التحميل', parameters: history(async () => { await delay('infinite'); return HttpResponse.json(ownerHistory) }) }
export const Failed: Story = { name: 'فشل التحميل', parameters: history(() => HttpResponse.json({ code: 'error', message: 'failed' }, { status: 500 })) }
