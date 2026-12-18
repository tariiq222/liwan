import type { Meta, StoryObj } from '@storybook/vue3-vite'
import ExpensePostingPreview from '../../../app/components/hr/expenses/ExpensePostingPreview.vue'
import PageContainer from '@liwan/ui/app/components/shared/layout/PageContainer.vue'
import { storyContext } from '../../support/context'
import { previewFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/ExpensePostingPreview',
  component: ExpensePostingPreview,
  parameters: {
    layout: 'fullscreen',
    ...storyContext('apps/web/app/pages/hr/expenses/[claimId].vue:160', 'القيد المقترح داخل صفحة المطالبة قبل تأكيد الترحيل: التاريخ والدفتر والتنبيهات وأسطر القيد ومجموعه.'),
  },
  args: { preview: previewFixture, currency: 'SAR' },
  render: args => ({
    components: { ExpensePostingPreview, PageContainer },
    setup: () => ({ args }),
    template: '<main class="liwan-shell-main"><PageContainer><ExpensePostingPreview v-bind="args" /></PageContainer></main>',
  }),
} satisfies Meta<typeof ExpensePostingPreview>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const Blocked: Story = { name: 'مع ما يمنع الترحيل', args: { preview: { ...previewFixture, warnings: [{ code: 'period_locked' }] } } }
