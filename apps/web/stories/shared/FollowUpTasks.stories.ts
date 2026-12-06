import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { fn } from 'storybook/test'
import FollowUpTasks from '@liwan/ui/app/components/shared/data/FollowUpTasks.vue'
import PersonPicker from '../../app/components/shared/form/PersonPicker.vue'
import { storyContext } from '../support/context'

const tasks = [
  { id: 5, name: 'اتصال متابعة بعد العرض', state: 'open', priority: 'high', date_deadline: '2026-11-20T09:00:00Z', assignees: [{ name: 'ليلى الحربي' }], href: '/my-tasks/5' },
  { id: 6, name: 'إرسال عقد الباقة', state: 'done', priority: 'normal', date_deadline: '2026-11-12T09:00:00Z', assignees: [{ name: 'سعد الدوسري' }], href: '/my-tasks/6' },
] as const

const meta = {
  title: 'Shared/FollowUpTasks',
  component: FollowUpTasks,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/components/crm/opportunity/CrmOpportunityTasks.vue:25', 'مهام المتابعة على سجل يملكه تطبيق آخر (فرصة، تذكرة): الحالة والموعد والمكلّفون مع رابط المهمة، ونموذج إضافة مهمة داخل الصفحة. منتقي المكلّفين يأتي من التطبيق عبر خانة `assignees`.') },
  args: { title: 'المهام', emptyText: 'لا توجد مهام لهذا السجل.', assigneesHint: 'إن تركتها فارغة تُسند المهمة إلى مسؤول السجل.', testId: 'story-task', tasks: [...tasks], total: tasks.length, canWrite: true, onCreate: fn(), onRetry: fn() },
  render: args => ({
    components: { FollowUpTasks, PersonPicker },
    setup: () => ({ args }),
    template: '<div class="max-w-3xl"><FollowUpTasks v-bind="args"><template #assignees="picker"><PersonPicker :id="picker.id" :model-value="picker.modelValue" multiple value-key="user_id" :placeholder="picker.placeholder" :aria-label="picker.label" :disabled="picker.disabled" @update:model-value="picker.update" /></template></FollowUpTasks></div>',
  }),
} satisfies Meta<typeof FollowUpTasks>
export default meta
type Story = StoryObj<typeof meta>

export const WithTasks: Story = { name: 'مع مهام' }
export const ReadOnly: Story = { name: 'قراءة فقط', args: { canWrite: false } }
export const Empty: Story = { name: 'فارغ', args: { tasks: [], total: 0 } }
export const Loading: Story = { name: 'جارٍ التحميل', args: { tasks: [], total: 0, loading: true } }
export const MoreThanShown: Story = { name: 'المزيد غير معروض', args: { total: 60 } }
