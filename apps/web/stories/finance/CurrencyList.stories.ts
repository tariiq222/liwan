import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import CurrencyList from '../../app/components/finance/currency/CurrencyList.vue'
import { currencies, currencyMe } from './currencyFixtures'
import { storyContext } from '../support/context'

const serve = (body: unknown) => ({
  msw: {
    handlers: {
      currencyList: [
        http.get('/api/v1/me', () => HttpResponse.json(currencyMe)),
        http.get('/api/v1/finance/currencies', () => HttpResponse.json(body)),
      ],
    },
  },
})

const meta = {
  title: 'Finance/CurrencyList',
  component: CurrencyList,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...serve(currencies),
    ...storyContext('apps/web/app/pages/settings/apps/finance/currencies/index.vue:9', 'قائمة العملات وأسعارها في صفحة إعدادات المالية: البحث والحالة في الرابط، والجدول يعرض آخر سعر.'),
  },
  render: () => ({ components: { CurrencyList }, template: '<div class="max-w-5xl"><CurrencyList /></div>' }),
} satisfies Meta<typeof CurrencyList>
export default meta
type Story = StoryObj<typeof meta>

export const Currencies: Story = { name: 'قائمة العملات' }
export const Empty: Story = { name: 'فارغة', parameters: serve({ items: [], total: 0 }) }
