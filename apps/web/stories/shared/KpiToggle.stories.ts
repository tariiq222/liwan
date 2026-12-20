import { onBeforeUnmount } from 'vue'
import type { Meta, StoryObj } from '@storybook/vue3-vite'
import KpiToggle from '@liwan/ui/app/components/shared/layout/KpiToggle.vue'
import { useKpiVisibility } from '@liwan/ui/app/composables/useKpiVisibility'
import { storyContext } from '../support/context'

const meta = {
  title: 'Shared/KpiToggle',
  component: KpiToggle,
  parameters: storyContext('packages/ui/app/components/shared/layout/PageHeader.vue:130', 'زر `kpi-toggle` واحد في ترويسة الصفحة يخفي/يُظهر شريط المؤشرات في كل الصفحات؛ يُحفظ الاختيار في الكوكي `liwan-kpis` ويُقرأ على الخادم حتى لا يومض الشريط. زر أيقونة بحجم مقابض الهيكل يقرأ مضمومًا (`aria-pressed`) والاسم الوصولي ثابت، ومعطّل قبل الامتلاء المائي.'),
  render: () => ({ components: { KpiToggle }, template: '<div class="flex items-center gap-3 p-4"><KpiToggle /></div>' }),
} satisfies Meta<typeof KpiToggle>
export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'المؤشرات ظاهرة' }
export const Hidden: Story = {
  name: 'المؤشرات مطفأة',
  // The shared preference lives in useState, so the story sets it through the composable and restores it on unmount.
  render: () => ({
    components: { KpiToggle },
    setup() {
      const { set } = useKpiVisibility()
      set(false)
      onBeforeUnmount(() => set(true))
    },
    template: '<div class="flex items-center gap-3 p-4"><KpiToggle /></div>',
  }),
}
