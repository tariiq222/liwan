import type { Ref } from 'vue'
import { PURCHASE_LIMITS } from '@liwan/contracts'
import type { LineEditorProduct } from '../../components/shared/form/lineEditor'
import { formatCurrency } from '../../utils/formatCurrency'
import type { PurchaseLineField } from './purchaseErrors'
import { newPurchaseLine, purchaseLineAmount, purchaseLineWithProduct, type PurchaseDraftErrors, type PurchaseLineDraft, type PurchaseLineProblem } from './purchaseOrderDraft'

/** A refusal of the server on one line, shown at its field. */
export interface PurchaseLineRefusal { index: number; field: PurchaseLineField; message: string }

const REFUSED_PROBLEM: Record<PurchaseLineField, PurchaseLineProblem | 'name'> = { product_id: 'product', description: 'name', quantity: 'quantity', unit_price: 'priceUnit' }

/**
 * What the shared line editor needs to edit the lines of a purchase order: product lines only, the messages of the line
 * errors (a server refusal replaces the local one at its field), and the subtotal of the lines whose price is typed.
 * The unit price is typed in the editor's `extra` slot: the editor's own price, discount and amount fields stay hidden.
 */
export function usePurchaseLinesEditor(lines: Ref<PurchaseLineDraft[]>, errors: Ref<PurchaseDraftErrors['lines']>, refused: Ref<PurchaseLineRefusal | null>, currency: Ref<string | null>) {
  const { t, locale } = useI18n()
  const money = (amount: number) => currency.value ? formatCurrency(amount, currency.value, locale.value) : String(amount)
  const messages = computed(() => lines.value.map((_, index) => {
    const result: Partial<Record<'product' | 'name' | 'quantity' | 'priceUnit', string>> = {}
    for (const problem of Object.keys(errors.value[index] ?? {}) as PurchaseLineProblem[]) result[problem] = t(`purchase.lines.errors.${problem}`)
    if (refused.value?.index === index) result[REFUSED_PROBLEM[refused.value.field]] = refused.value.message
    return result
  }))
  const subtotal = computed(() => lines.value.reduce((sum, line) => sum + (purchaseLineAmount(line) ?? 0), 0))
  const priced = computed(() => lines.value.some(line => purchaseLineAmount(line) !== null))

  const editorProps = computed(() => ({
    idPrefix: 'purchase-line',
    productMode: 'required' as const,
    reorderable: true,
    requireQuantity: true,
    hidePrice: true,
    nameMaxLength: PURCHASE_LIMITS.lineName,
    errors: messages.value,
    format: (amount: number) => money(amount),
    heading: (_line: PurchaseLineDraft, index: number) => `${t('purchase.lines.line')} ${index + 1}`,
    createLine: () => newPurchaseLine(),
    addActions: [{ kind: 'product', label: t('purchase.lines.add'), icon: 'i-lucide-plus' }],
    totals: priced.value ? [{ id: 'subtotal', label: t('purchase.lines.subtotal'), amount: subtotal.value, strong: true }] : [],
    totalsNote: t('purchase.lines.taxNote'),
  }))

  function pick(index: number, product: LineEditorProduct | null) {
    lines.value = lines.value.map((line, at) => at === index ? purchaseLineWithProduct(line, product) : line)
  }

  return { editorProps, pick, money }
}
