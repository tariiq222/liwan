import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SubscriptionsDirectory from '../../app/components/subscriptions/SubscriptionsDirectory.vue'
import { __getRouter } from '../../.storybook/nuxt-shims'
import { storyContext } from '../support/context'
import { subscriptionRows, subscriptionsMeWith } from './subscriptionsFixtures'

const reader = http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith(['subscriptions.read', 'subscriptions.manage'])))
const rows = http.get('/api/v1/subscriptions', () => HttpResponse.json({ items: subscriptionRows, total: subscriptionRows.length }))
const empty = http.get('/api/v1/subscriptions', () => HttpResponse.json({ items: [], total: 0 }))
const at = (path: string) => async () => { await __getRouter()!.replace(path); return {} }

const meta = {
  title: 'Subscriptions/SubscriptionsDirectory',
  component: SubscriptionsDirectory,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/index.vue:17', 'بطاقة الاشتراكات: البحث والحالة والصفحة، وكلها في عنوان الصفحة.'), msw: { handlers: { api: [reader, rows] } } },
} satisfies Meta<typeof SubscriptionsDirectory>
export default meta
type Story = StoryObj<typeof meta>

export const Rows: Story = { name: 'اشتراكات', loaders: [at('/subscriptions')] }
export const Active: Story = { name: 'النشطة', loaders: [at('/subscriptions?status=active')] }
export const Empty: Story = { name: 'لا اشتراكات', loaders: [at('/subscriptions')], parameters: { msw: { handlers: { api: [reader, empty] } } } }
export const NoResults: Story = { name: 'لا نتائج للبحث', loaders: [at('/subscriptions?q=x')], parameters: { msw: { handlers: { api: [reader, empty] } } } }
export const Failed: Story = { name: 'فشل التحميل', loaders: [at('/subscriptions')], parameters: { msw: { handlers: { api: [reader, http.get('/api/v1/subscriptions', () => HttpResponse.json({ code: 'unavailable', message: 'down' }, { status: 503 }))] } } } }
export const Forbidden: Story = { name: 'بلا صلاحية', parameters: { msw: { handlers: { api: [http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith([])))] } } } }
