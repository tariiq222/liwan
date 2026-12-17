import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import CurrencyRecordBody from '../../app/components/finance/currency/CurrencyRecordBody.vue'
import { currencies, currencyMe, currencyRecordState, usdRates } from './currencyFixtures'
import { storyContext } from '../support/context'

const serve = () => ({
  msw: {
    handlers: {
      currencyRecord: [
        http.get('/api/v1/me', () => HttpResponse.json(currencyMe)),
        http.get('/api/v1/finance/currencies/USD/rates', () => HttpResponse.json(usdRates)),
        http.get('/api/v1/finance/currencies/SAR/rates', () => HttpResponse.json({ items: [], total: 0 })),
      ],
    },
  },
})

const meta = {
  title: 'Finance/CurrencyRecordBody',
  component: CurrencyRecordBody,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...serve(),
    ...storyContext('apps/web/app/pages/settings/apps/finance/currencies/[code]/index.vue:12', 'جسم سجل العملة: بطاقة الهوية بآخر سعر، وتأكيد الإيقاف، وجدول أسعار الصرف بفترة في الرابط.'),
  },
  render: () => ({
    components: { CurrencyRecordBody },
    setup: () => ({ record: currencyRecordState() }),
    template: '<div class="max-w-5xl"><CurrencyRecordBody :record="record" /></div>',
  }),
} satisfies Meta<typeof CurrencyRecordBody>
export default meta
type Story = StoryObj<typeof meta>

export const UsdRecord: Story = { name: 'سجل الدولار الأمريكي' }
export const CompanyCurrency: Story = {
  name: 'عملة الشركة',
  render: () => ({
    components: { CurrencyRecordBody },
    setup: () => ({ record: currencyRecordState(currencies.items[0]!) }),
    template: '<div class="max-w-5xl"><CurrencyRecordBody :record="record" /></div>',
  }),
}
