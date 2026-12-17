import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import CurrencyRecordActions from '../../app/components/finance/currency/CurrencyRecordActions.vue'
import { currencies, currencyMe, currencyRecordState } from './currencyFixtures'
import { storyContext } from '../support/context'

const inactiveUsd = { ...currencies.items[1]!, active: false, latest_rate: null }

const serve = () => ({ msw: { handlers: { currencyActions: [http.get('/api/v1/me', () => HttpResponse.json(currencyMe))] } } })

const meta = {
  title: 'Finance/CurrencyRecordActions',
  component: CurrencyRecordActions,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...serve(),
    ...storyContext('apps/web/app/pages/settings/apps/finance/currencies/[code]/index.vue:11', 'إجراءات ترويسة سجل العملة: تفعيل العملة أو طلب إيقافها وإضافة سعر صرف جديد.'),
  },
  render: () => ({
    components: { CurrencyRecordActions },
    setup: () => ({ record: currencyRecordState() }),
    template: '<div class="flex flex-wrap items-center gap-2"><CurrencyRecordActions :record="record" /></div>',
  }),
} satisfies Meta<typeof CurrencyRecordActions>
export default meta
type Story = StoryObj<typeof meta>

export const ActiveCurrency: Story = { name: 'عملة مفعّلة' }
export const InactiveCurrency: Story = {
  name: 'عملة غير مفعّلة',
  render: () => ({
    components: { CurrencyRecordActions },
    setup: () => ({ record: currencyRecordState(inactiveUsd) }),
    template: '<div class="flex flex-wrap items-center gap-2"><CurrencyRecordActions :record="record" /></div>',
  }),
}
export const CompanyCurrency: Story = {
  name: 'عملة الشركة',
  render: () => ({
    components: { CurrencyRecordActions },
    setup: () => ({ record: currencyRecordState(currencies.items[0]!) }),
    template: '<div class="flex flex-wrap items-center gap-2"><CurrencyRecordActions :record="record" /></div>',
  }),
}
