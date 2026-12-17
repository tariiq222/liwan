import type { Meta, StoryObj } from '@storybook/vue3-vite'
import CurrencyRateForm from '../../app/components/finance/currency/CurrencyRateForm.vue'
import { usdRates } from './currencyFixtures'
import { storyContext } from '../support/context'

const meta = {
  title: 'Finance/CurrencyRateForm',
  component: CurrencyRateForm,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/apps/finance/currencies/[code]/rates/new.vue:24', 'نموذج سعر صرف جديد لدولار أمريكي مقابل الريال السعودي داخل لوحة الإنشاء، أو تعديل سعر قائم.'),
  },
  args: { code: 'USD', companyCurrency: 'SAR', backTo: '/settings/apps/finance/currencies/USD' },
  render: args => ({ components: { CurrencyRateForm }, setup: () => ({ args }), template: '<div class="max-w-2xl"><CurrencyRateForm v-bind="args" /></div>' }),
} satisfies Meta<typeof CurrencyRateForm>
export default meta
type Story = StoryObj<typeof meta>

export const Create: Story = { name: 'سعر جديد' }
export const Edit: Story = { name: 'تعديل سعر قائم', args: { rate: usdRates.items[0]! } }
