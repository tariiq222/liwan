import type { MaybeRefOrGetter } from 'vue'
import { computed, ref, toValue, watch } from 'vue'
import type { FinanceInvoiceWithholdingPreview } from '@liwan/contracts'
import { lineTaxIds, type InvoiceLineDraft } from '../../components/finance/invoices/invoiceLines'
import { withholdingLineState, type WithholdingLineState } from '../../components/finance/invoices/invoiceWithholding'

interface KnownPrompt {
  key: string
  prompt: FinanceInvoiceWithholdingPreview
  /** The lines that carried the control when that answer arrived. */
  prompted: ReadonlySet<number>
}

/**
 * The withholding prompt of a bill editor. Only an answer to exactly the request now on screen (`fresh`) can mark a line
 * missing, resolve a tax or be written into a line. The control itself stays in place from the last answer for the same
 * vendor and company (`key`), so a loading or refused answer never makes it vanish; that old answer only keeps it mounted.
 */
export function useInvoiceWithholdingPrompt(source: {
  fresh: MaybeRefOrGetter<FinanceInvoiceWithholdingPreview | null>
  key: MaybeRefOrGetter<string>
  lines: MaybeRefOrGetter<readonly InvoiceLineDraft[]>
}) {
  const known = ref<KnownPrompt | null>(null)
  const stateOf = (prompt: FinanceInvoiceWithholdingPreview, line: InvoiceLineDraft, index: number) =>
    withholdingLineState(prompt, index, line.purchaseNature, lineTaxIds(line))

  watch(() => [toValue(source.fresh), toValue(source.key)] as const, ([fresh, key]) => {
    if (fresh) {
      const prompted = new Set<number>()
      toValue(source.lines).forEach((line, index) => { if (stateOf(fresh, line, index)) prompted.add(index) })
      known.value = { key, prompt: fresh, prompted }
    } else if (known.value && known.value.key !== key) known.value = null
  }, { immediate: true })

  /** The prompt that shows the control: the fresh answer, or the last one for the same vendor and company. */
  const control = computed(() => {
    const fresh = toValue(source.fresh)
    if (fresh) return fresh
    return known.value?.key === toValue(source.key) ? known.value.prompt : null
  })
  /** True while the control shows an older answer: nothing in it may be written from the answer's figures. */
  const stale = computed(() => !toValue(source.fresh) && control.value !== null)

  function state(line: InvoiceLineDraft, index: number): WithholdingLineState | null {
    const fresh = toValue(source.fresh)
    if (fresh) return stateOf(fresh, line, index)
    const old = control.value
    if (!old?.applicable) return null
    // An old answer marks nothing missing: a line it prompted stays prompted (open) until a fresh answer decides.
    const wasPrompted = known.value?.prompted.has(index) ?? false
    return stateOf({ ...old, missing_line_indexes: [] }, line, index) ?? (wasPrompted ? 'open' : null)
  }

  return { control, stale, state }
}
