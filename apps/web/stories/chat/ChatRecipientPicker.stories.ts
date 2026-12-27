import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse, delay } from 'msw'
import ChatRecipientPicker from '../../app/components/chat/ChatRecipientPicker.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const people = [{ id: 7, name: 'سارة' }, { id: 8, name: 'خالد' }]
const recipients = http.get('/api/v1/chat/recipients', ({ request }) => {
  const items = people.filter(person => person.name.includes(new URL(request.url).searchParams.get('q') ?? ''))
  return HttpResponse.json({ items, total: items.length })
})
// A story's `api` list replaces the shared one, so the session the search waits for is served here too.
const session = http.get('/api/v1/me', () => HttpResponse.json(me))
const served = (handler: typeof recipients) => ({ parameters: { msw: { handlers: { api: [session, handler] } } } })

const meta = {
  title: 'Chat/ChatRecipientPicker',
  component: ChatRecipientPicker,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/chat/new.vue:141', 'اختيار المستلمين من المستخدمين المؤهلين للمحادثة، مع البحث في الخادم وإعادة المحاولة عند الفشل.'),
    msw: { handlers: { api: [session, recipients] } },
  },
  args: { selected: [] },
} satisfies Meta<typeof ChatRecipientPicker>
export default meta
type Story = StoryObj<typeof meta>

export const OnePerson: Story = {}
export const SeveralPeople: Story = { args: { multiple: true, selected: [people[0]!] } }
export const Loading: Story = served(http.get('/api/v1/chat/recipients', async () => { await delay(10_000); return HttpResponse.json({ items: [], total: 0 }) }))
export const LoadError: Story = served(http.get('/api/v1/chat/recipients', () => HttpResponse.json({ code: 'unavailable', message: 'تعذّر تحميل الأشخاص' }, { status: 503 })))
export const Disabled: Story = { args: { disabled: true } }
