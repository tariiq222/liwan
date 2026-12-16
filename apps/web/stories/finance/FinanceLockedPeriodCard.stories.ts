import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceSettingsPatchSchema, FinanceSettingsSchema, type FinanceSettings } from '@liwan/contracts'
import { computed } from 'vue'
import FinanceLockedPeriodCard from '../../app/components/finance/settings/FinanceLockedPeriodCard.vue'
import { useFinanceSettings } from '../../app/composables/finance/useFinanceSettings'
import { storyContext } from '../support/context'

const settings = FinanceSettingsSchema.parse({
  modules: { assets: true, budgets: true, analytic: true, multi_currency: false, recurring: false, cheques: false, approvals: false },
  statement_locked_lines: 'refuse_file', locked_depreciation: 'carry_forward', locked_bill_date: 'first_open_period', can_manage: true, revision: 1,
})

const meta = {
  title: 'Finance/FinanceLockedPeriodCard', component: FinanceLockedPeriodCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/apps/finance/index.vue:139', 'سياستا ترحيل الإهلاك ومستندات المشتريات عند قفل الفترة، في تبويب الأقسام بإعدادات المالية.') },
  render: args => ({
    components: { FinanceLockedPeriodCard },
    setup() {
      const query = useFinanceSettings()
      const current = computed(() => query.data.value ?? args.settings)
      return { args, current }
    },
    template: '<div class="max-w-2xl"><FinanceLockedPeriodCard v-bind="args" :settings="current" /></div>',
  }),
} satisfies Meta<typeof FinanceLockedPeriodCard>
export default meta
type Story = StoryObj<typeof meta>

function serve(initial: FinanceSettings) {
  let current = initial
  return { msw: { handlers: { settings: [
    http.get('/api/v1/finance/settings', () => HttpResponse.json(current)),
    http.patch('/api/v1/finance/settings', async ({ request }) => {
      const { modules, revision, ...policies } = FinanceSettingsPatchSchema.parse(await request.json())
      current = { ...current, ...policies, modules: { ...current.modules, ...modules }, revision: revision + 1 }
      return HttpResponse.json(current)
    }),
  ] } } }
}

export const Editable: Story = {
  name: 'قابلة للتعديل',
  args: { settings, canEdit: true, reloadSettings: async () => settings },
  parameters: serve(settings),
}
const readOnlySettings = { ...settings, can_manage: false }
export const ReadOnly: Story = {
  name: 'عرض فقط',
  args: { settings: readOnlySettings, canEdit: false, reloadSettings: async () => readOnlySettings },
  parameters: serve(readOnlySettings),
}
