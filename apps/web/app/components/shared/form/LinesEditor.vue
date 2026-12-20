<script setup lang="ts" generic="T extends LineEditorLine">
import { lineAmount, moveLine, type LineEditorField, type LineEditorLine, type LineEditorProduct } from './lineEditor'

// The one editor of the lines of a document (an invoice, a bill, a quotation). One card per line with a way to remove
// it, optionally to move it, a product (none, optional or required), a description, quantity, unit price, discount and
// the line's amount before tax. The application owns its draft: this component edits it through `update:modelValue`,
// reports a product pick through `pick` (the application fills the line from it), takes ready messages in `errors`,
// and adds what is its own through slots (`tax` per line, `extra` per line, `totals`). `idPrefix` names the fields
// (`<prefix>-<field>-<index>`) so an error summary can focus them.
interface TextLine { label: string; multiline?: boolean }
interface Total { id: string; label: string; amount: number; strong?: boolean }

const props = withDefaults(defineProps<{
  modelValue: T[]
  /** One entry per line: the message of each field that is wrong. */
  errors?: Array<Partial<Record<LineEditorField, string>>>
  idPrefix: string
  /** Whether a line names a product: not at all, optionally, or it must (then the product is the description). */
  productMode?: 'none' | 'optional' | 'required'
  productHint?: string
  /** A line that is only text (a section title or a note): its label and whether it takes several lines. Null for a normal line. */
  textLine?: (line: T) => TextLine | null
  /** The heading of one card, e.g. "Product 1"; none when absent. */
  heading?: (line: T, index: number) => string
  /** Add buttons, one per kind of line the application can create. */
  addActions: Array<{ kind: string; label: string; icon?: string }>
  createLine: (kind: string) => T
  /** The lines never fall below this count (an invoice keeps one). */
  minLines?: number
  reorderable?: boolean
  /** Marks the quantity field required (a quotation line always has one). */
  requireQuantity?: boolean
  /** Leaves out the unit price, the discount and the amount (a template holds no price). */
  hidePrice?: boolean
  /** Leaves out the quantity field (an accounting entry template has no quantity). */
  hideQuantity?: boolean
  /** Shows the unit price as read-only text (the server prices the line) instead of a typed field. */
  priceText?: (line: T) => string
  priceHint?: string
  /** Placeholder of a blank price on a line that has a product (the server prices it on save). */
  pricePlaceholder?: string
  /** A line's amount before tax; defaults to quantity x price less the discount. */
  amount?: (line: T) => number
  /** Formats an amount of one line or of the totals. */
  format: (amount: number, line?: T) => string
  totals?: Total[]
  totalsNote?: string
  nameMaxLength?: number
  disabled?: boolean
}>(), { productMode: 'none', minLines: 0, errors: () => [], amount: lineAmount, nameMaxLength: 255 })
const emit = defineEmits<{ 'update:modelValue': [lines: T[]]; pick: [index: number, product: LineEditorProduct | null] }>()
defineSlots<{
  /** After the amount of one line: the tax choice of the application. */
  tax?: (scope: { line: T; index: number; disabled: boolean; patch: (change: Partial<T>) => void }) => unknown
  /** A full-width field of the application on one line. */
  extra?: (scope: { line: T; index: number; disabled: boolean; patch: (change: Partial<T>) => void }) => unknown
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const off = computed(() => props.disabled || !hydrated.value)

const set = (lines: readonly T[]) => emit('update:modelValue', [...lines])
const patch = (index: number, change: Partial<T>) => set(props.modelValue.map((line, at) => at === index ? { ...line, ...change } : line))
const add = (kind: string) => set([...props.modelValue, props.createLine(kind)])
const remove = (index: number) => set(props.modelValue.filter((_, at) => at !== index))
const move = (index: number, delta: number) => set(moveLine(props.modelValue, index, delta))
const edit = (index: number, key: 'name' | 'quantity' | 'discount' | 'priceUnit', value: unknown) => patch(index, { [key]: String(value) } as Partial<T>)
// Optional product: a line shows its product (or none) with buttons; the picker opens on demand and closes on a pick or cancel.
const picking = ref<number[]>([])
const isPicking = (line: T) => picking.value.includes(line.key)
const openPicker = (line: T) => { if (!isPicking(line)) picking.value = [...picking.value, line.key] }
const closePicker = (line: T) => { picking.value = picking.value.filter(key => key !== line.key) }
function resolveProduct(index: number, line: T, product: LineEditorProduct | null) {
  emit('pick', index, product)
  closePicker(line)
}
const field = (index: number, name: string) => `${props.idPrefix}-${name}-${index}`
const aria = (index: number, label: string) => t('sharedLines.aria', { number: index + 1, field: label })
</script>

<template>
  <div class="flex flex-col gap-3" :data-testid="`${idPrefix}s`">
    <p v-if="!modelValue.length" class="text-sm text-muted">{{ t('sharedLines.empty') }}</p>
    <SharedSubCard v-for="(line, index) in modelValue" :key="line.key" :data-testid="`${idPrefix}-${index}`">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <span class="text-sm font-medium text-highlighted">{{ heading?.(line, index) }}</span>
        <div class="ms-auto flex items-center gap-1">
          <template v-if="reorderable">
            <UButton type="button" color="neutral" variant="ghost" size="sm" icon="i-lucide-arrow-up" :aria-label="t('sharedLines.moveUp')" :disabled="off || index === 0" @click="move(index, -1)" />
            <UButton type="button" color="neutral" variant="ghost" size="sm" icon="i-lucide-arrow-down" :aria-label="t('sharedLines.moveDown')" :disabled="off || index === modelValue.length - 1" @click="move(index, 1)" />
          </template>
          <UButton type="button" color="error" variant="ghost" size="sm" icon="i-lucide-trash-2" :aria-label="t('sharedLines.remove', { number: index + 1 })" :disabled="off || modelValue.length <= minLines" :data-testid="field(index, 'remove')" @click="remove(index)" />
        </div>
      </div>
      <UFormField v-if="textLine?.(line)" :data-field="field(index, 'name')" :label="textLine(line)!.label" :error="errors[index]?.name" required>
        <UTextarea v-if="textLine(line)!.multiline" :model-value="line.name" class="w-full" :rows="2" autoresize :maxlength="nameMaxLength" :disabled="off" :data-testid="field(index, 'name')" @update:model-value="value => edit(index, 'name', value)" />
        <UInput v-else :model-value="line.name" class="w-full" :maxlength="nameMaxLength" :disabled="off" :data-testid="field(index, 'name')" @update:model-value="value => edit(index, 'name', value)" />
      </UFormField>
      <div v-else class="liwan-auto-grid liwan-field-grid">
        <UFormField v-if="productMode !== 'none'" class="liwan-span-full" :data-field="field(index, 'product')" :label="t('sharedLines.product')" :description="productHint" :error="errors[index]?.product" :required="productMode === 'required'">
          <template v-if="productMode === 'optional'">
            <div class="grid gap-2" :data-testid="field(index, 'product-optional')">
              <div class="flex flex-wrap items-center gap-2">
                <p v-if="line.productId" class="flex min-w-0 items-center gap-2 text-sm" :data-testid="field(index, 'product-chosen')">
                  <UIcon name="i-lucide-package" class="size-4 shrink-0 text-muted" aria-hidden="true" />
                  <span class="truncate font-medium text-highlighted">{{ line.productName }}</span>
                </p>
                <p v-else class="text-sm text-muted">{{ t('sharedLines.productNone') }}</p>
                <UButton v-if="!isPicking(line)" type="button" size="sm" color="neutral" variant="outline" :icon="line.productId ? 'i-lucide-replace' : 'i-lucide-search'" :disabled="off" :label="t(line.productId ? 'sharedLines.changeProduct' : 'sharedLines.pickProduct')" :data-testid="field(index, 'product-open')" @click="openPicker(line)" />
                <UButton v-else type="button" size="sm" color="neutral" variant="ghost" :label="t('app.cancel')" :data-testid="field(index, 'product-close')" @click="closePicker(line)" />
                <UButton v-if="line.productId && !isPicking(line)" type="button" size="sm" color="neutral" variant="ghost" icon="i-lucide-x" :disabled="off" :label="t('sharedLines.removeProduct')" :data-testid="field(index, 'product-clear')" @click="resolveProduct(index, line, null)" />
              </div>
              <SharedProductPicker v-if="isPicking(line)" :model-value="line.productId" :disabled="off" :aria-label="t('sharedLines.productSearch')" @resolve="product => resolveProduct(index, line, product)" />
            </div>
          </template>
          <template v-else>
            <div v-if="line.productId" class="flex flex-wrap items-center justify-between gap-2" :data-testid="field(index, 'product-chosen')">
              <span class="flex min-w-0 items-center gap-2 text-sm font-medium text-highlighted">
                <UIcon name="i-lucide-package" class="size-4 shrink-0 text-muted" aria-hidden="true" />
                <span class="truncate">{{ line.productName }}</span>
              </span>
              <UButton type="button" color="neutral" variant="outline" size="sm" :label="t('sharedLines.changeProduct')" :disabled="off" :data-testid="field(index, 'product-clear')" @click="emit('pick', index, null)" />
            </div>
            <SharedProductPicker v-else :model-value="null" :disabled="off" :aria-label="t('sharedLines.productSearch')" @resolve="product => emit('pick', index, product)" />
          </template>
        </UFormField>
        <UFormField v-if="productMode !== 'required'" class="liwan-span-full" :data-field="field(index, 'name')" :label="t('sharedLines.description')" :error="errors[index]?.name" required>
          <UInput :model-value="line.name" class="w-full" :maxlength="nameMaxLength" :disabled="off" :aria-label="aria(index, t('sharedLines.description'))" :data-testid="field(index, 'name')" @update:model-value="value => edit(index, 'name', value)" />
        </UFormField>
        <div v-if="!hideQuantity || !hidePrice" class="liwan-auto-grid [--liwan-auto-grid-min:10rem]">
          <UFormField v-if="!hideQuantity" :data-field="field(index, 'quantity')" :label="t('sharedLines.quantity')" :error="errors[index]?.quantity" :required="requireQuantity">
            <UInput :model-value="line.quantity" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :disabled="off" :aria-label="aria(index, t('sharedLines.quantity'))" :data-testid="field(index, 'quantity')" @update:model-value="value => edit(index, 'quantity', value)" />
          </UFormField>
          <UFormField v-if="!hidePrice" :data-field="field(index, 'price')" :label="t('sharedLines.unitPrice')" :help="priceHint" :error="errors[index]?.priceUnit">
            <p v-if="priceText" class="py-1.5 text-sm text-highlighted tabular-nums"><bdi dir="ltr">{{ priceText(line) }}</bdi></p>
            <UInput v-else :model-value="line.priceUnit ?? ''" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :placeholder="line.productId ? pricePlaceholder : undefined" :disabled="off" :aria-label="aria(index, t('sharedLines.unitPrice'))" :data-testid="field(index, 'price')" @update:model-value="value => edit(index, 'priceUnit', value)" />
          </UFormField>
          <UFormField v-if="!hidePrice" :data-field="field(index, 'discount')" :label="t('sharedLines.discount')" :error="errors[index]?.discount">
            <UInput :model-value="line.discount" dir="ltr" inputmode="decimal" class="w-full tabular-nums" :disabled="off" :aria-label="aria(index, t('sharedLines.discount'))" :data-testid="field(index, 'discount')" @update:model-value="value => edit(index, 'discount', value)" />
          </UFormField>
          <UFormField v-if="!hidePrice" :label="t('sharedLines.amount')">
            <p class="py-1.5 text-sm font-semibold text-highlighted tabular-nums" :data-testid="field(index, 'amount')"><bdi dir="ltr">{{ format(amount(line), line) }}</bdi></p>
          </UFormField>
        </div>
        <div v-if="$slots.tax" class="liwan-span-full">
          <slot name="tax" :line="line" :index="index" :disabled="off" :patch="(change: Partial<T>) => patch(index, change)" />
        </div>
        <div v-if="$slots.extra" class="liwan-span-full">
          <slot name="extra" :line="line" :index="index" :disabled="off" :patch="(change: Partial<T>) => patch(index, change)" />
        </div>
      </div>
    </SharedSubCard>
    <div class="flex flex-wrap items-start justify-between gap-4">
      <div class="flex flex-wrap gap-2">
        <UButton v-for="action in addActions" :key="action.kind" type="button" color="neutral" variant="outline" size="sm" :icon="action.icon ?? 'i-lucide-plus'" :label="action.label" :disabled="off" :data-testid="`${idPrefix}-add-${action.kind}`" @click="add(action.kind)" />
      </div>
      <dl v-if="totals?.length" class="ms-auto grid min-w-64 gap-1 text-sm tabular-nums" :data-testid="`${idPrefix}s-totals`">
        <div v-for="total in totals" :key="total.id" class="flex items-center justify-between gap-6" :class="total.strong ? 'border-t border-default pt-1 font-semibold text-highlighted' : ''">
          <dt :class="total.strong ? '' : 'text-muted'">{{ total.label }}</dt>
          <dd :class="total.strong ? '' : 'font-medium text-highlighted'"><bdi dir="ltr">{{ format(total.amount) }}</bdi></dd>
        </div>
        <p v-if="totalsNote" class="text-xs text-muted">{{ totalsNote }}</p>
      </dl>
    </div>
  </div>
</template>
