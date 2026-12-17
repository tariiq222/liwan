import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceSettingsPatchSchema, type FinanceSettings } from '@liwan/contracts'
import { computed } from 'vue'
import FinanceCurrencyCard from '../../app/components/finance/settings/FinanceCurrencyCard.vue'
import { useFinanceSettings } from '../../app/composables/finance/useFinanceSettings'
import { currencyMe, fxSettings } from './currencyFixtures'
import { storyContext } from '../support/context'

function serve(initial: FinanceSettings, me = currencyMe) {
  let current = initial
  return {
    msw: {
      handlers: {
        currencySettings: [
          http.get('/api/v1/me', () => HttpResponse.json(me)),
          http.get('/api/v1/finance/settings', () => HttpResponse.json(current)),
          http.patch('/api/v1/finance/settings', async ({ request }) => {
            const { modules, policy, revision, effective_source_revision: _src, confirm_own: _confirm, ...policies } = FinanceSettingsPatchSchema.parse(await request.json())
            current = {
              ...current,
              ...policies,
              modules: { ...current.modules, ...modules },
              ...(policy ? { policy: { ...current.policy, ...Object.fromEntries(Object.entries(policy).map(([k, v]) => [k, { ...current.policy[k as keyof typeof current.policy], ...v }])) } as FinanceSettings['policy'] } : {}),
              revision: revision + 1,
            }
            return HttpResponse.json(current)
          }),
        ],
      },
    },
  }
}

const meta = {
  title: 'Finance/FinanceCurrencyCard',
  component: FinanceCurrencyCard,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...serve(fxSettings),
    ...storyContext('apps/web/app/pages/settings/apps/finance/index.vue:148', 'سياسات إعادة تقييم العملات الأجنبية وروابط أسعار الصرف وعمليات إعادة التقييم وحسابات فروق العملة، في تبويب الأقسام بإعدادات المالية.'),
  },
  args: { settings: fxSettings, canEdit: true, reloadSettings: async () => fxSettings },
  render: args => ({
    components: { FinanceCurrencyCard },
    setup() {
      const query = useFinanceSettings()
      const current = computed(() => query.data.value ?? args.settings)
      return { args, current }
    },
    template: '<div class="max-w-2xl"><FinanceCurrencyCard v-bind="args" :settings="current" /></div>',
  }),
} satisfies Meta<typeof FinanceCurrencyCard>
export default meta
type Story = StoryObj<typeof meta>

export const Editable: Story = { name: 'قابلة للتعديل' }
export const ReadOnly: Story = {
  name: 'عرض فقط',
  args: { settings: { ...fxSettings, can_manage: false }, canEdit: false },
  parameters: serve({ ...fxSettings, can_manage: false }),
}
export const LinksWithoutRatesPermission: Story = {
  name: 'بلا صلاحية أسعار الصرف',
  args: { canEdit: false },
  parameters: serve(fxSettings, { ...currencyMe, capabilities: ['finance.setup.read'], home_capabilities: ['finance.setup.read'] }),
}
