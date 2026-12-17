import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import FxRevaluationPreview from '../../app/components/finance/currency/FxRevaluationPreview.vue'
import { currencyMe, fxBlockedPreview, fxPreview } from './currencyFixtures'
import { storyContext } from '../support/context'

const serve = (body: unknown, me = currencyMe) => ({
  msw: {
    handlers: {
      fxPreview: [
        http.get('/api/v1/me', () => HttpResponse.json(me)),
        http.get('/api/v1/finance/fx-revaluations/preview', () => HttpResponse.json(body)),
      ],
    },
  },
})
const withoutPost = {
  ...currencyMe,
  capabilities: currencyMe.capabilities.filter(capability => capability !== 'finance.entries.post'),
  home_capabilities: currencyMe.home_capabilities.filter(capability => capability !== 'finance.entries.post'),
}

const meta = {
  title: 'Finance/FxRevaluationPreview',
  component: FxRevaluationPreview,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...serve(fxPreview),
    ...storyContext('apps/web/app/pages/finance/accounting/fx-revaluations/new.vue:23', 'لوحة إنشاء إعادة تقييم العملات: التاريخ ثم المعاينة بمجاميعها وبنودها وموانعها، والترحيل يرسل بصمة المعاينة.'),
  },
  args: { backTo: '/finance/accounting/fx-revaluations' },
  render: args => ({ components: { FxRevaluationPreview }, setup: () => ({ args }), template: '<div class="max-w-6xl"><FxRevaluationPreview v-bind="args" /></div>' }),
} satisfies Meta<typeof FxRevaluationPreview>
export default meta
type Story = StoryObj<typeof meta>

export const ReadyToPost: Story = { name: 'جاهزة للترحيل' }
export const Blocked: Story = { name: 'محجوبة بموانع', parameters: serve(fxBlockedPreview) }
export const WithoutPostingPermission: Story = { name: 'بلا صلاحية ترحيل القيود', parameters: serve(fxPreview, withoutPost) }
