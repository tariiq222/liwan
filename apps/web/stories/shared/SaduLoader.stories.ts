import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SaduLoader from '@liwan/ui/app/components/shared/feedback/SaduLoader.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Shared/SaduLoader',
  component: SaduLoader,
  parameters: { a11y: { test: 'error' }, ...storyContext('packages/ui/app/components/shared/data/ChartPanel.vue:63', 'علامة التحميل الموحدة للصفحات والقوائم واللوحات، وعرض صامت داخل منطقة تعلن حالتها. نقاط السدو تبقى للكتابة بجانب النص.') },
  args: { variant: 'mark' },
} satisfies Meta<typeof SaduLoader>
export default meta
type Story = StoryObj<typeof meta>

export const Mark: Story = { name: 'علامة التحميل الموحدة' }
export const Dots: Story = { name: 'النقاط (بجانب النص)', args: { variant: 'dots' } }

export const Decorative: Story = { name: 'داخل منطقة تعلن التحميل', args: { decorative: true }, render: args => ({ components: { SaduLoader }, setup: () => ({ args }), template: '<div role="status" aria-label="جارٍ التحميل"><SaduLoader v-bind="args" /></div>' }) }
