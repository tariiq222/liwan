<script lang="ts">
export interface FlowNode {
  id: string
  /** The caller's own type of node, exposed as `data-kind`; the tree gives it no meaning. */
  kind: string
  /** The node's content when there is no `node` slot, and its accessible name while it is being edited. */
  label: string
  children?: FlowNode[]
  /** Reachable by keyboard, but it cannot be edited and offers no add action. */
  disabled?: boolean
  /** Drawn muted and offers no add action. */
  archived?: boolean
  /** Offers "add a child" under the node, with this text. */
  addLabel?: string
}
</script>

<script setup lang="ts" generic="N extends FlowNode & { children?: N[] }">
import SubCard from '../layout/SubCard.vue'

/*
 * A tree drawn as a flow (DESIGN.md §6): one column per level in reading direction, children stacked beside their
 * parent and joined to it by a thin curve measured from the cards. From 768px it is columns and curves; below that the
 * same items are an indented list (CSS only, so the server renders what the client keeps). Nothing is dragged or
 * positioned by hand. One node at a time is edited in place, inside its own card: no floating layer.
 *
 * It is one flat `role="tree"` (level, position and set size on every item) with a roving tab stop: Up/Down and
 * Home/End walk the visible nodes, the arrow that points to the children expands or enters them, the other one
 * collapses or goes back to the parent, Enter or Space opens the editor and Escape closes it and returns to the node.
 * It saves nothing: the caller owns the data, the fields of the editor and what `add` creates. Opening, switching and
 * closing only ask through `v-model:editing`: a caller guarding unsaved fields leaves the value alone, and the open
 * editor keeps its place and the focus. If it accepts later (after a confirm), focus moves then. The caller may also
 * write the model itself (to open the node it just added): collapsed ancestors open and focus enters the editor.
 *
 * Every level column has one width, so opening an editor changes only a node's height; a caller with a wider form
 * sets `--flow-column-width` on the component (16rem by default).
 */
const props = withDefaults(defineProps<{
  nodes: N[]
  /** The accessible name of the tree. */
  label: string
  /** No editor and no add action. */
  readonly?: boolean
  /** Offers "add a root node" under the tree, with this text. */
  addLabel?: string
}>(), { readonly: false })

/** The id of the node being edited. Fully controlled when the caller binds it. */
const editing = defineModel<string | null>('editing', { default: null })
const emit = defineEmits<{
  /** A node the reader asked to open is now open. */
  edit: [id: string]
  /** `null` adds a root node. */
  add: [parentId: string | null]
}>()
defineSlots<{
  node?: (scope: { node: N; level: number }) => unknown
  editor?: (scope: { node: N; close: () => void }) => unknown
  empty?: () => unknown
}>()

interface Item {
  node: N
  parentId: string | null
  level: number
  position: number
  setSize: number
  /** `undefined` for a node without children. */
  expanded: boolean | undefined
  /** First grid row and number of rows of the node and its visible subtree. */
  row: number
  span: number
}

const { t, localeProperties } = useI18n()
const hydrated = useHydrated()

const collapsed = ref(new Set<string>())
const items = computed(() => {
  const list: Item[] = []
  let row = 1
  const walk = (nodes: N[], level: number, parentId: string | null) => {
    nodes.forEach((node, index) => {
      const expanded = node.children?.length ? !collapsed.value.has(node.id) : undefined
      const item: Item = { node, parentId, level, position: index + 1, setSize: nodes.length, expanded, row, span: 1 }
      list.push(item)
      if (expanded) walk(node.children!, level + 1, node.id)
      else row += 1
      item.span = row - item.row
    })
  }
  walk(props.nodes, 1, null)
  return list
})
const find = (id: string | null) => items.value.find(item => item.node.id === id)

const focusedId = ref<string | null>(null)
/** The one node in the tab order. */
const activeId = computed(() => (find(focusedId.value) ?? items.value[0])?.node.id)
const editingId = computed(() => {
  const node = find(editing.value)?.node
  return node && !props.readonly && !node.disabled ? node.id : null
})

const canAdd = (item: Item) => Boolean(item.node.addLabel) && !props.readonly && !item.node.disabled
  && !item.node.archived && item.expanded !== false

const itemElements = new Map<string, HTMLElement>()
const cardElements = new Map<string, HTMLElement>()
function keep(map: Map<string, HTMLElement>, id: string, element: unknown) {
  if (element) {
    map.set(id, element as HTMLElement)
    return
  }
  // A function ref gets `null` only when its element is removed.
  const removed = map.get(id)
  if (removed) observer?.unobserve(removed)
  map.delete(id)
}

function focusNode(id: string) {
  focusedId.value = id
  itemElements.get(id)?.focus()
}

function isBelow(id: string, ancestorId: string): boolean {
  const parentId = find(id)?.parentId
  return Boolean(parentId) && (parentId === ancestorId || isBelow(parentId!, ancestorId))
}

async function setExpanded(id: string, expanded: boolean) {
  // Collapsing over the open editor closes it first, and a caller may refuse that.
  if (!expanded && editingId.value && isBelow(editingId.value, id) && !await request(null)) return
  const next = new Set(collapsed.value)
  if (expanded) next.delete(id)
  else next.add(id)
  collapsed.value = next
  // The collapse can hide the node holding the tab stop.
  if (focusedId.value && !find(focusedId.value)) focusNode(id)
}

let lastEditorFocus: HTMLElement | undefined
/** The id (`null`: close) the reader asked for and the model has not taken (yet); `undefined` when nothing is asked. */
let asked: string | null | undefined
/** The parent of the node last open, to give focus to when that node is gone. */
let openParentId: string | null = null

function onEditorFocusin(event: FocusEvent) {
  lastEditorFocus = event.target as HTMLElement
}

function focusEditor(id: string) {
  const card = cardElements.get(id)
  const target = lastEditorFocus && card?.contains(lastEditorFocus)
    ? lastEditorFocus
    : card?.querySelector<HTMLElement>('[data-slot="flow-editor"] :is(input, textarea, select, button, [tabindex="0"]):not([disabled])')
  target?.focus()
}

/** After a close: the closed node, else (removed or hidden) its parent, else the node in the tab order. */
function focusAfterClose(id: string) {
  const target = [id, openParentId].find(candidate => find(candidate)) ?? activeId.value
  if (target) focusNode(target)
}

/** Asks to open a node (or, with `null`, to close the editor) and says whether the caller accepted. */
async function request(id: string | null) {
  const from = editingId.value
  asked = id
  editing.value = id
  await nextTick()
  const accepted = editingId.value === id
  if (!accepted && from) focusEditor(from)
  return accepted
}

/** The ids of a node's ancestors, searched in the whole tree: a collapsed node's children are not among `items`. */
function ancestorsOf(id: string, nodes: N[] = props.nodes): string[] | undefined {
  for (const node of nodes) {
    if (node.id === id) return []
    const below = node.children && ancestorsOf(id, node.children)
    if (below) return [node.id, ...below]
  }
}

// A caller may open a node under a collapsed one. (The reader's own collapse closes the editor first.)
const concealing = computed(() => (editing.value ? ancestorsOf(editing.value) ?? [] : []).filter(id => collapsed.value.has(id)))
watch(concealing, (ids) => {
  if (ids.length) collapsed.value = new Set([...collapsed.value].filter(id => !ids.includes(id)))
})

watch(() => find(editingId.value), (item) => {
  if (item) openParentId = item.parentId
}, { immediate: true })

// Runs before the DOM changes, while the editor being left still holds whatever focus it had.
watch(editingId, async (id, previous) => {
  const requested = asked === id
  asked = undefined
  const heldFocus = previous !== null && Boolean(itemElements.get(previous)?.contains(document.activeElement))
  await nextTick()
  if (id !== null) {
    focusEditor(id)
    if (requested) emit('edit', id)
  }
  // A close the caller made on its own never pulls focus from elsewhere on the page.
  else if (requested || heldFocus) focusAfterClose(previous!)
})

function open(node: N) {
  if (props.readonly || node.disabled || !hydrated.value) return
  if (editingId.value === node.id) focusEditor(node.id)
  else request(node.id)
}

function close() {
  if (editingId.value !== null) request(null)
}

/** The open editor keeps its own clicks, and so do controls inside a node's content. */
const ownsClick = (event: MouseEvent, node: N) => editingId.value === node.id
  || Boolean((event.target as HTMLElement).closest('a, button, input, select, textarea, label'))

function onCardMousedown(event: MouseEvent, node: N) {
  // Pressing another card must not pull focus out of an editor the caller may keep open.
  if (editingId.value !== null && !ownsClick(event, node)) event.preventDefault()
}

function onCardClick(event: MouseEvent, node: N) {
  if (!ownsClick(event, node)) open(node)
}

function onEditorKeydown(event: KeyboardEvent) {
  // A control inside the editor that used Escape itself has already prevented it.
  if (event.key !== 'Escape' || event.defaultPrevented) return
  event.preventDefault()
  event.stopPropagation()
  close()
}

function onKeydown(event: KeyboardEvent, item: Item) {
  // Keys typed in the node's own controls belong to them.
  if (event.target !== event.currentTarget || event.altKey || event.ctrlKey || event.metaKey) return
  const { node, expanded } = item
  const list = items.value
  const index = list.indexOf(item)
  const [inward, outward] = localeProperties.value.dir === 'rtl' ? ['ArrowLeft', 'ArrowRight'] : ['ArrowRight', 'ArrowLeft']
  const go = (target: Item | undefined) => { if (target) focusNode(target.node.id) }
  if (event.key === 'ArrowUp') go(list[index - 1])
  else if (event.key === 'ArrowDown') go(list[index + 1])
  else if (event.key === 'Home') go(list[0])
  else if (event.key === 'End') go(list.at(-1))
  else if (event.key === inward) {
    if (expanded === false) setExpanded(node.id, true)
    else if (expanded) go(list[index + 1])
  }
  else if (event.key === outward) {
    if (expanded) setExpanded(node.id, false)
    else go(find(item.parentId))
  }
  else if (event.key === 'Enter' || event.key === ' ') open(node)
  else if (event.key === 'Escape' && editingId.value === node.id) close()
  else return
  event.preventDefault()
  event.stopPropagation()
}

const canvas = useTemplateRef<HTMLElement>('canvas')
const connectors = shallowRef<{ id: string; path: string }[]>([])
let observer: ResizeObserver | undefined

function drawConnectors() {
  const origin = canvas.value?.getBoundingClientRect()
  if (!origin) return
  const rtl = localeProperties.value.dir === 'rtl'
  const next = items.value.flatMap((item) => {
    const parent = item.parentId === null ? undefined : cardElements.get(item.parentId)?.getBoundingClientRect()
    const child = cardElements.get(item.node.id)?.getBoundingClientRect()
    if (!parent || !child) return []
    const startX = (rtl ? parent.left : parent.right) - origin.left
    const endX = (rtl ? child.right : child.left) - origin.left
    const startY = parent.top + parent.height / 2 - origin.top
    const endY = child.top + child.height / 2 - origin.top
    const middleX = (startX + endX) / 2
    return [{ id: item.node.id, path: `M ${startX} ${startY} C ${middleX} ${startY} ${middleX} ${endY} ${endX} ${endY}` }]
  })
  // Assigning an unchanged drawing would update the component, which draws again.
  if (next.map(line => line.path).join() !== connectors.value.map(line => line.path).join()) connectors.value = next
  // A card can change size without this component updating (its content is the caller's); observing twice is a no-op.
  for (const card of cardElements.values()) observer?.observe(card)
}

onMounted(() => {
  if (typeof ResizeObserver !== 'undefined') observer = new ResizeObserver(drawConnectors)
  if (canvas.value) observer?.observe(canvas.value)
  drawConnectors()
})
onUpdated(drawConnectors)
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div data-slot="flow-tree" class="flex min-w-0 flex-col items-start gap-(--liwan-gap-card)">
    <slot v-if="!items.length" name="empty" />
    <!-- The padding keeps focus outlines inside the horizontal scroller. -->
    <div v-else class="w-full p-1 md:overflow-x-auto">
      <div ref="canvas" class="relative md:w-max">
        <svg aria-hidden="true" class="pointer-events-none absolute inset-0 hidden size-full overflow-visible text-(--ui-border-accented) md:block" fill="none">
          <path v-for="line in connectors" :key="line.id" :d="line.path" stroke="currentColor" stroke-width="1.5" />
        </svg>
        <ul role="tree" :aria-label="props.label" class="relative flex flex-col gap-(--liwan-gap-card) md:grid md:auto-cols-[var(--flow-column-width,16rem)] md:gap-x-12">
          <li
            v-for="item in items"
            :key="item.node.id"
            :ref="element => keep(itemElements, item.node.id, element)"
            role="treeitem"
            :tabindex="item.node.id === activeId ? 0 : -1"
            :aria-level="item.level"
            :aria-posinset="item.position"
            :aria-setsize="item.setSize"
            :aria-expanded="item.expanded"
            :aria-disabled="item.node.disabled || undefined"
            :aria-label="editingId === item.node.id ? item.node.label : undefined"
            :data-node-id="item.node.id"
            :data-kind="item.node.kind"
            class="group/node relative flex min-w-0 flex-col items-start gap-1 ps-[calc(var(--flow-depth)*1.5rem)] outline-none md:self-start md:ps-0 md:[grid-column:var(--flow-column)] md:[grid-row:var(--flow-row)/span_var(--flow-span)]"
            :style="{ '--flow-depth': item.level - 1, '--flow-column': item.level, '--flow-row': item.row, '--flow-span': item.span }"
            @focusin="focusedId = item.node.id"
            @keydown="onKeydown($event, item)"
          >
            <!-- The list's guides, one per ancestor, reaching over the gap to the row above. -->
            <span
              v-for="step in item.level - 1"
              :key="step"
              data-slot="flow-guide"
              aria-hidden="true"
              class="pointer-events-none absolute -top-(--liwan-gap-card) bottom-0 border-s border-default md:hidden"
              :style="{ insetInlineStart: `calc(${step - 1} * 1.5rem + 0.5rem)` }"
            />
            <div
              :ref="element => keep(cardElements, item.node.id, element)"
              data-slot="flow-card"
              class="w-full rounded-control group-focus-visible/node:outline-2 group-focus-visible/node:outline-primary"
              :class="!props.readonly && !item.node.disabled && editingId !== item.node.id && 'cursor-pointer'"
              @mousedown="onCardMousedown($event, item.node)"
              @click="onCardClick($event, item.node)"
            >
              <SubCard
                :tone="item.node.archived && editingId !== item.node.id ? 'tinted' : 'default'"
                :selected="editingId === item.node.id"
                :class="[item.node.archived && 'text-muted', item.node.disabled && 'opacity-60']"
              >
                <div v-if="editingId === item.node.id && $slots.editor" data-slot="flow-editor" @keydown="onEditorKeydown" @focusin="onEditorFocusin">
                  <slot name="editor" :node="item.node" :close="close" />
                </div>
                <div v-else class="flex items-start gap-2">
                  <div class="min-w-0 flex-1 wrap-anywhere">
                    <slot name="node" :node="item.node" :level="item.level">{{ item.node.label }}</slot>
                    <span v-if="item.node.archived" class="sr-only">{{ t('app.list.archived') }}</span>
                  </div>
                  <!-- The pointer's way to collapse; the keyboard uses the arrows and `aria-expanded` says the state. -->
                  <UButton
                    v-if="item.expanded !== undefined"
                    data-slot="flow-toggle"
                    color="neutral"
                    variant="ghost"
                    size="xs"
                    square
                    :icon="item.expanded ? 'i-lucide-chevron-down' : 'i-lucide-chevron-right'"
                    :class="['pointer-coarse:size-11 pointer-coarse:justify-center', !item.expanded && 'rtl:rotate-180']"
                    tabindex="-1"
                    aria-hidden="true"
                    :disabled="!hydrated"
                    @mousedown.prevent
                    @click.stop="setExpanded(item.node.id, !item.expanded)"
                  />
                </div>
              </SubCard>
            </div>
            <UButton
              v-if="canAdd(item)"
              data-slot="flow-add"
              color="neutral"
              variant="ghost"
              size="sm"
              icon="i-lucide-plus"
              class="max-md:min-h-11"
              :label="item.node.addLabel"
              :tabindex="item.node.id === activeId ? 0 : -1"
              :disabled="!hydrated"
              @click.stop="emit('add', item.node.id)"
            />
          </li>
        </ul>
      </div>
    </div>
    <UButton
      v-if="props.addLabel && !props.readonly"
      data-slot="flow-add-root"
      color="neutral"
      variant="outline"
      size="sm"
      icon="i-lucide-plus"
      class="max-md:min-h-11"
      :label="props.addLabel"
      :disabled="!hydrated"
      @click="emit('add', null)"
    />
  </div>
</template>
