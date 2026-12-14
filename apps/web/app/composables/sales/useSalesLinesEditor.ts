import type { Ref } from 'vue'
import { SALES_LIMITS, type SalesLineKind } from '@liwan/contracts'
import type { LineEditorProduct } from '../../components/shared/form/lineEditor'
import type { SalesLineField } from './salesErrors'
import { newSalesLine, salesLineAmount, withPickedProduct, type SalesDraftErrors, type SalesLineDraft, type SalesLineProblem } from './salesOrderDraft'
import { formatCurrency } from '../../utils/formatCurrency'

/** A refusal of the server on one line, shown at its field. */
export interface SalesLineRefusal { index: number; field: SalesLineField; message: string }

const REFUSED_PROBLEM: Record<SalesLineField, SalesLineProblem | null> = { kind: null, product_id: 'product', name: 'name', quantity: 'quantity', discount_percent: 'discount' }

/**
 * What the shared line editor needs to edit the lines of a quotation or of a quotation template: the sales line kinds
 * and labels, the messages of the line errors (a server refusal replaces the local one at its field), read-only
 * prices from the product pick, and the subtotal. A template (`priced` false) holds no price.
 */
export function useSalesLinesEditor(lines: Ref<SalesLineDraft[]>, errors: Ref<SalesDraftErrors['lines']>, refused: Ref<SalesLineRefusal | null>, priced = true) {
  const { t, locale } = useI18n()
  const money = (amount: number, currency: string | null) => currency ? formatCurrency(amount, currency, locale.value) : String(amount)
  const subtotalCurrency = computed(() => lines.value.find(line => line.kind === 'product' && line.currency)?.currency ?? null)
  const messages = computed(() => lines.value.map((_, index) => {
    const result: Partial<Record<'product' | 'name' | 'quantity' | 'discount', string>> = {}
    for (const problem of Object.keys(errors.value[index] ?? {}) as SalesLineProblem[]) result[problem] = t(`sales.lines.errors.${problem}`)
    if (refused.value?.index === index) {
      const problem = REFUSED_PROBLEM[refused.value.field]
      if (problem) result[problem] = refused.value.message
    }
    return result
  }))
  const subtotal = computed(() => lines.value.reduce((sum, line) => sum + salesLineAmount(line), 0))

  const editorProps = computed(() => ({
    idPrefix: 'sales-line',
    productMode: 'required' as const,
    reorderable: true,
    requireQuantity: true,
    hidePrice: !priced,
    nameMaxLength: SALES_LIMITS.lineName,
    errors: messages.value,
    amount: salesLineAmount,
    // A line shows its own currency (a plain number before its product is known); only the subtotal takes the first priced line's.
    format: (amount: number, line?: SalesLineDraft) => money(amount, line ? line.currency : subtotalCurrency.value),
    priceText: (line: SalesLineDraft) => line.unitPrice === null ? '—' : money(line.unitPrice, line.currency),
    priceHint: t('sales.lines.unitPriceHint'),
    textLine: (line: SalesLineDraft) => line.kind === 'product' ? null : { label: t(`sales.lines.text.${line.kind}`), multiline: line.kind === 'note' },
    heading: (line: SalesLineDraft, index: number) => `${t(`sales.lines.kind.${line.kind}`)} ${index + 1}`,
    createLine: (kind: string) => newSalesLine(kind as SalesLineKind),
    addActions: [
      { kind: 'product', label: t('sales.lines.addProduct'), icon: 'i-lucide-plus' },
      { kind: 'section', label: t('sales.lines.addSection'), icon: 'i-lucide-heading' },
      { kind: 'note', label: t('sales.lines.addNote'), icon: 'i-lucide-sticky-note' },
    ],
    totals: priced && lines.value.some(line => line.kind === 'product') ? [{ id: 'subtotal', label: t('sales.lines.subtotal'), amount: subtotal.value, strong: true }] : [],
    totalsNote: t('sales.lines.taxNote'),
  }))

  function pick(index: number, product: LineEditorProduct | null) {
    lines.value = lines.value.map((line, at) => at === index ? withPickedProduct(line, product) : line)
  }

  return { editorProps, pick }
}
