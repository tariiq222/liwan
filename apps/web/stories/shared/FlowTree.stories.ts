import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import FlowTree from '@liwan/ui/app/components/shared/data/FlowTree.vue'
import type { FlowNode } from '@liwan/ui/app/components/shared/data/FlowTree.vue'
import EmptyState from '@liwan/ui/app/components/shared/feedback/EmptyState.vue'
import InlineConfirm from '@liwan/ui/app/components/shared/form/InlineConfirm.vue'
import { storyContext } from '../support/context'

interface SampleNode extends FlowNode { detail?: string; children?: SampleNode[] }

const arabic: SampleNode[] = [
  {
    id: 'a', kind: 'service', label: 'الخدمة أ', detail: 'مدتان', addLabel: 'إضافة مدة', children: [
      {
        id: 'a1', kind: 'duration', label: '45 دقيقة', addLabel: 'إضافة سعر', children: [
          { id: 'a1x', kind: 'price', label: 'المستوى 1', detail: '200' },
          { id: 'a1y', kind: 'price', label: 'المستوى 2', detail: '250' },
        ],
      },
      { id: 'a2', kind: 'duration', label: '60 دقيقة', addLabel: 'إضافة سعر', children: [{ id: 'a2x', kind: 'price', label: 'المستوى 1', detail: '260' }] },
    ],
  },
  { id: 'b', kind: 'service', label: 'خدمة باسم طويل جدًا يلتف على أكثر من سطر داخل بطاقتها دون أن يوسّع العمود', detail: 'بلا مدد', addLabel: 'إضافة مدة' },
  { id: 'c', kind: 'service', label: 'الخدمة ج', detail: 'متوقفة مؤقتًا', disabled: true, addLabel: 'إضافة مدة' },
  { id: 'd', kind: 'service', label: 'الخدمة د', detail: 'مؤرشفة', archived: true, addLabel: 'إضافة مدة' },
]

const english: SampleNode[] = [
  {
    id: 'a', kind: 'service', label: 'Service A', detail: 'Two durations', addLabel: 'Add duration', children: [
      {
        id: 'a1', kind: 'duration', label: '45 min', addLabel: 'Add price', children: [
          { id: 'a1x', kind: 'price', label: 'Level 1', detail: '200' },
          { id: 'a1y', kind: 'price', label: 'Level 2', detail: '250' },
        ],
      },
      { id: 'a2', kind: 'duration', label: '60 min', addLabel: 'Add price', children: [{ id: 'a2x', kind: 'price', label: 'Level 1', detail: '260' }] },
    ],
  },
  { id: 'b', kind: 'service', label: 'A service with a very long name that wraps onto several lines inside its card without widening the column', detail: 'No durations', addLabel: 'Add duration' },
  { id: 'c', kind: 'service', label: 'Service C', detail: 'Paused', disabled: true, addLabel: 'Add duration' },
  { id: 'd', kind: 'service', label: 'Service D', detail: 'Archived', archived: true, addLabel: 'Add duration' },
]

function findNode(nodes: SampleNode[], id: string): SampleNode | undefined {
  for (const node of nodes) {
    const found = node.id === id ? node : node.children && findNode(node.children, id)
    if (found) return found
  }
}

function removeNode(nodes: SampleNode[], id: string) {
  const index = nodes.findIndex(node => node.id === id)
  if (index >= 0) nodes.splice(index, 1)
  else for (const node of nodes) if (node.children) removeNode(node.children, id)
}

const meta = {
  title: 'Shared/FlowTree',
  component: FlowTree,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('unused', 'شجرة تُرسم مخططَ تدفق: عمود لكل مستوى باتجاه القراءة ووصلات منحنية، وقائمة بمسافة بادئة تحت 768px. تُحرَّر العقدة داخل بطاقتها (فتحة `editor`)، والمكوّن لا يحفظ شيئًا: البيانات والحقول وما يضيفه `add` من المستدعي.') },
  args: { nodes: arabic, label: 'الخدمات', addLabel: 'إضافة خدمة', readonly: false, editing: null },
  render: args => ({
    components: { FlowTree, EmptyState },
    setup: () => ({ args, editing: ref(args.editing) }),
    template: `
      <FlowTree v-bind="args" v-model:editing="editing">
        <template #node="{ node }">
          <p class="text-sm font-semibold">{{ node.label }}</p>
          <p v-if="node.detail" class="text-xs text-muted">{{ node.detail }}</p>
        </template>
        <template #editor="{ node, close }">
          <form class="flex flex-col gap-2" @submit.prevent="close">
            <UFormField :label="$i18n.locale === 'en' ? 'Name' : 'الاسم'">
              <UInput :default-value="node.label" class="w-full" />
            </UFormField>
            <div class="flex justify-end gap-2">
              <UButton color="neutral" variant="outline" size="sm" :label="$i18n.locale === 'en' ? 'Cancel' : 'إلغاء'" @click="close" />
              <UButton type="submit" size="sm" :label="$i18n.locale === 'en' ? 'Done' : 'تم'" />
            </div>
          </form>
        </template>
        <template #empty>
          <EmptyState class="w-full" :title="$i18n.locale === 'en' ? 'Nothing here yet' : 'لا توجد عناصر بعد'" />
        </template>
      </FlowTree>`,
  }),
} satisfies Meta<typeof FlowTree>
export default meta
type Story = StoryObj<typeof meta>

export const Levels: Story = { name: 'ثلاثة مستويات' }
export const Editing: Story = { name: 'عقدة قيد التعديل', args: { editing: 'a1' } }
export const Unsaved: Story = {
  name: 'حقل غير محفوظ (المستدعي يرفض حتى التأكيد)',
  args: { editing: 'a1' },
  render: args => ({
    components: { FlowTree, InlineConfirm },
    setup() {
      const editing = ref<string | null>(args.editing ?? null)
      const draft = ref<string>()
      // What the reader asked for while the draft was unsaved.
      const asked = ref<{ id: string | null }>()
      const request = (id: string | null) => {
        if (draft.value === undefined) editing.value = id
        else asked.value = { id }
      }
      const finish = (id: string | null) => {
        draft.value = undefined
        asked.value = undefined
        editing.value = id
      }
      return { args, editing, draft, asked, request, finish }
    },
    template: `
      <FlowTree v-bind="args" :editing="editing" @update:editing="request">
        <template #editor="{ node, close }">
          <form class="flex flex-col gap-2" @submit.prevent="finish(null)">
            <UFormField label="الاسم">
              <UInput :model-value="draft ?? node.label" class="w-full" @update:model-value="draft = $event" />
            </UFormField>
            <InlineConfirm v-if="asked" title="تجاهل التغييرات؟" confirm-label="تجاهل" @confirm="finish(asked.id)" @cancel="asked = undefined" />
            <div v-else class="flex justify-end gap-2">
              <UButton color="neutral" variant="outline" size="sm" label="إلغاء" @click="close" />
              <UButton type="submit" size="sm" label="تم" />
            </div>
          </form>
        </template>
      </FlowTree>`,
  }),
}
export const AddThenEdit: Story = {
  name: 'إضافة ثم تعديل',
  render: args => ({
    components: { FlowTree },
    setup() {
      const nodes = ref(structuredClone(arabic))
      const editing = ref<string | null>(null)
      // The node `add` created and the reader has not confirmed yet.
      const added = ref<string>()
      let count = 0
      const add = (parentId: string | null) => {
        const node: SampleNode = { id: `new-${++count}`, kind: 'item', label: 'عنصر جديد' }
        const parent = parentId === null ? undefined : findNode(nodes.value, parentId)
        if (parent) (parent.children ??= []).push(node)
        else nodes.value.push(node)
        added.value = node.id
        editing.value = node.id
      }
      const cancel = (id: string, close: () => void) => {
        close()
        if (id === added.value) removeNode(nodes.value, id)
      }
      return { args, nodes, editing, added, add, cancel }
    },
    template: `
      <FlowTree v-bind="args" v-model:editing="editing" :nodes="nodes" @add="add">
        <template #editor="{ node, close }">
          <form class="flex flex-col gap-2" @submit.prevent="added = undefined; close()">
            <UFormField label="الاسم">
              <UInput v-model="node.label" class="w-full" />
            </UFormField>
            <div class="flex justify-end gap-2">
              <UButton color="neutral" variant="outline" size="sm" label="إلغاء" @click="cancel(node.id, close)" />
              <UButton type="submit" size="sm" label="تم" />
            </div>
          </form>
        </template>
      </FlowTree>`,
  }),
}
export const ReadOnly: Story = { name: 'عرض فقط', args: { readonly: true } }
export const Empty: Story = { name: 'فارغة', args: { nodes: [] } }
export const English: Story = { name: 'إنجليزية (LTR)', args: { nodes: english, label: 'Services', addLabel: 'Add service' }, globals: { locale: 'en' } }
export const Phone: Story = { name: 'قائمة على الهاتف', globals: { viewport: { value: 'mobile2' } } }
