import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { computed, ref } from 'vue'
import FlowBoard from '@liwan/ui/app/components/shared/data/FlowBoard.vue'
import EmptyState from '@liwan/ui/app/components/shared/feedback/EmptyState.vue'
import type { FlowBoardEdge, FlowBoardNode, FlowBoardPoint } from '@liwan/ui/app/utils/flowBoard'
import { storyContext } from '../support/context'

interface SampleNode extends FlowBoardNode { detail?: string; when?: string; then?: string }

const rule = (id: string, label: string, when: string, then: string, muted = false): SampleNode => ({ id, kind: 'rule', label, when, then, muted, port: true, target: true })
const arabic: SampleNode[] = [
  { id: 'start', kind: 'start', label: 'وصول رسالة', detail: 'من أي قناة مفعّلة', fixed: true },
  { id: 'hours', kind: 'step', label: 'ساعات العمل', detail: 'الأحد إلى الخميس، 9 إلى 5', port: true },
  rule('rule-1', 'أسئلة الأسعار', 'تحتوي على «سعر» أو «كم»', 'يرسل قائمة الأسعار'),
  rule('rule-2', 'طلب موظف', 'تحتوي على «موظف»', 'يحوّل إلى فريق خدمة العملاء', true),
  { id: 'end', kind: 'end', label: 'الصندوق العام', detail: 'تبقى المحادثة مفتوحة للفريق' },
]

/** The connections follow the order of the steps; a rule offers another one after it. */
const edgesOf = (nodes: SampleNode[]): FlowBoardEdge[] => nodes.slice(1).map((node, index) => {
  const from = nodes[index]!
  return { from: from.id, to: node.id, label: from.kind === 'rule' ? 'إن لم تطابق' : undefined, addLabel: from.port ? 'إضافة قاعدة هنا' : undefined }
})

const meta = {
  title: 'Shared/FlowBoard',
  component: FlowBoard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/inbox/board/InboxBoard.vue:207', 'لوحة المسار: خطوات ينفّذها النظام تلقائيًا، تُسحب بحرية ويرسم النظام وصلاتها، وتُحرَّر الخطوة في لوحة مثبّتة داخلها. المكوّن لا يحفظ شيئًا: الترتيب والمواضع وحقول اللوحة من المستدعي. تحت 768px عمود واحد ولوحة بالعرض الكامل.') },
  args: { nodes: arabic, edges: edgesOf(arabic), positions: {}, label: 'مسار الرسالة الواردة', readonly: false, highlighted: null, selected: null },
  render: args => ({
    components: { FlowBoard, EmptyState },
    setup() {
      const nodes = ref<SampleNode[]>([...args.nodes])
      const positions = ref<Record<string, FlowBoardPoint>>({ ...args.positions })
      const selected = ref(args.selected ?? null)
      const edges = computed(() => edgesOf(nodes.value))
      let count = arabic.length

      const place = (step: SampleNode, after: string) => nodes.value.splice(nodes.value.findIndex(node => node.id === after) + 1, 0, step)
      const add = ({ from }: { from: string }) => {
        const step = rule(`rule-${++count}`, 'قاعدة جديدة', 'أي رسالة', 'بلا إجراء')
        place(step, from)
        selected.value = `${step.id}.when`
      }
      const connect = (from: string, to: string) => {
        const [step] = nodes.value.splice(nodes.value.findIndex(node => node.id === to), 1)
        place(step!, from)
      }
      const move = (id: string, point: FlowBoardPoint) => { positions.value = { ...positions.value, [id]: point } }
      const arrange = () => { positions.value = {} }
      return { args, nodes, positions, selected, edges, add, connect, move, arrange }
    },
    template: `
      <FlowBoard
        :nodes="nodes" :edges="edges" :positions="positions" :label="args.label" :readonly="args.readonly" :highlighted="args.highlighted"
        v-model:selected="selected" @add="add" @connect="connect" @move="move" @arrange="arrange"
      >
        <template #node="{ node, stop }">
          <template v-if="node.kind === 'rule'">
            <p class="mb-2 text-sm font-semibold text-highlighted">{{ node.label }}</p>
            <div class="flex gap-2">
              <div v-bind="stop(node.id + '.when')" class="w-44 border border-default p-2">
                <p class="text-xs text-muted">متى تعمل؟</p>
                <p class="text-sm">{{ node.when }}</p>
              </div>
              <div v-bind="stop(node.id + '.then')" class="w-44 border border-default p-2">
                <p class="text-xs text-muted">ماذا تفعل؟</p>
                <p class="text-sm">{{ node.then }}</p>
              </div>
            </div>
          </template>
          <div v-else class="w-56">
            <p class="text-sm font-semibold text-highlighted">{{ node.label }}</p>
            <p class="text-xs text-muted">{{ node.detail }}</p>
          </div>
        </template>
        <template #panel="{ close }">
          <form class="flex flex-col gap-4" @submit.prevent="close">
            <h2 class="text-sm font-semibold text-highlighted">إعداد الخطوة</h2>
            <UFormField label="ملاحظة"><UInput class="w-full" :disabled="args.readonly" /></UFormField>
            <div class="flex justify-end gap-2">
              <UButton color="neutral" variant="outline" size="sm" label="إلغاء" @click="close" />
              <UButton v-if="!args.readonly" type="submit" size="sm" label="حفظ" />
            </div>
          </form>
        </template>
        <template #empty><EmptyState class="w-full" title="لا توجد خطوات بعد" /></template>
      </FlowBoard>`,
  }),
} satisfies Meta<typeof FlowBoard>
export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'مسار بخطوات مرتبة ومسحوبة', args: { positions: { 'rule-2': { x: 260, y: 400 } } } }
export const PanelOpen: Story = { name: 'لوحة الخطوة مفتوحة', args: { selected: 'rule-1.then' } }
export const ReadOnly: Story = { name: 'عرض فقط', args: { readonly: true } }
export const HighlightedPath: Story = { name: 'مسار مضاء', args: { highlighted: ['start', 'hours', 'rule-1'] } }
export const Phone: Story = { name: 'عمود على الهاتف', args: { positions: { 'rule-2': { x: 260, y: 400 } } }, globals: { viewport: { value: 'mobile2' } } }
