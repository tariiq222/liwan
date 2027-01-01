import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import TimeSelect from '@liwan/ui/app/components/shared/form/TimeSelect.vue'
import PageContainer from '@liwan/ui/app/components/shared/layout/PageContainer.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Shared/TimeSelect',
  component: TimeSelect,
  parameters: { layout: 'fullscreen', ...storyContext('apps/web/app/components/inbox/InboxWorkingHoursEditor.vue:53', 'بداية فترة دوام ونهايتها في محرر ساعات العمل.') },
  args: { modelValue: '09:00', closing: false, disabled: false },
} satisfies Meta<typeof TimeSelect>
export default meta
type Story = StoryObj<typeof meta>

const range: Story['render'] = args => ({
  components: { PageContainer, TimeSelect },
  setup: () => ({ args, t: useI18n().t, from: ref(args.modelValue), to: ref('17:00') }),
  template: `<main class="liwan-shell-main"><PageContainer><div class="flex flex-wrap items-center gap-2"><TimeSelect v-model="from" class="w-32" :disabled="args.disabled" :aria-label="t('inbox.automation.hours.from', { day: t('inbox.automation.hours.weekdays.6') })" /><span class="text-muted" aria-hidden="true">–</span><TimeSelect v-model="to" closing class="w-32" :disabled="args.disabled" :aria-label="t('inbox.automation.hours.to', { day: t('inbox.automation.hours.weekdays.6') })" /></div></PageContainer></main>`,
})

export const Range: Story = { name: 'فترة دوام', render: range }
export const BetweenSteps: Story = { name: 'وقت محفوظ بين خطوتين', args: { modelValue: '08:10' }, render: range }
export const Disabled: Story = { name: 'معطّل', args: { disabled: true }, render: range }
