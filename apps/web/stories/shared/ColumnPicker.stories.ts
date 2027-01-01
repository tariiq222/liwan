import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref, watch } from 'vue'
import ColumnPicker from '@liwan/ui/app/components/shared/data/ColumnPicker.vue'
import FilterBar from '@liwan/ui/app/components/shared/data/FilterBar.vue'
import type { ColumnState } from '@liwan/ui/app/composables/useTableColumns'
import { storyContext } from '../support/context'

const columns: ColumnState[] = [
  { id: 'department', label: 'القسم', visible: true },
  { id: 'job', label: 'المسمى الوظيفي', visible: true },
  { id: 'email', label: 'البريد', defaultHidden: true, visible: false },
]
const name: ColumnState = { id: 'name', label: 'الاسم', locked: true, visible: true }

const meta = {
  title: 'Shared/ColumnPicker',
  component: ColumnPicker,
  parameters: storyContext('unused', 'زر «الأعمدة» في صف فلاتر بطاقة القائمة: خانة لكل عمود، والعمود الثابت مؤشّر ومعطّل. يغذّيه `useTableColumns`.'),
  args: { choices: columns },
  render: args => ({
    components: { ColumnPicker, FilterBar },
    setup() {
      const choices = ref(args.choices)
      watch(() => args.choices, value => (choices.value = value))
      function toggle(id: string, visible: boolean) {
        choices.value = choices.value.map(column => (column.id === id ? { ...column, visible } : column))
      }
      return { choices, toggle }
    },
    template: `
      <div class="w-full max-w-3xl">
        <FilterBar embedded>
          <template #search><UInput icon="i-lucide-search" placeholder="ابحث عن موظف بالاسم" /></template>
          <template #actions><ColumnPicker :choices="choices" @toggle="toggle" /></template>
        </FilterBar>
      </div>`,
  }),
} satisfies Meta<typeof ColumnPicker>
export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الافتراضي' }
export const LockedColumn: Story = { name: 'بعمود ثابت', args: { choices: [name, ...columns] } }
export const OptionalHidden: Story = {
  name: 'كل الاختياري مخفي',
  args: { choices: [name, ...columns.map(column => ({ ...column, visible: false }))] },
}
