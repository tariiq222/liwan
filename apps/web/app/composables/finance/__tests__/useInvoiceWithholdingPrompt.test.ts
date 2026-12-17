import { describe, expect, it } from 'vitest'
import { effectScope, nextTick, reactive, ref } from 'vue'
import type { FinanceInvoiceWithholdingOption, FinanceInvoiceWithholdingPreview } from '@liwan/contracts'
import { newLine, type InvoiceLineDraft } from '../../../components/finance/invoices/invoiceLines'
import { useInvoiceWithholdingPrompt } from '../useInvoiceWithholdingPrompt'

const option = (id: number, kind: 'D' | 'G', category: FinanceInvoiceWithholdingOption['category']): FinanceInvoiceWithholdingOption =>
  ({ tax: { id, name: `WHT ${id}` }, kind, category, rate: 5, active: true })
const OPTIONS = [option(11, 'D', 'rental'), option(12, 'G', 'rental'), option(21, 'D', 'royalties')]
const prompt = (over: Partial<FinanceInvoiceWithholdingPreview> = {}): FinanceInvoiceWithholdingPreview => ({ mode: 'enforce', applicable: true, options: OPTIONS, missing_line_indexes: [], ...over })

function setup(lines: InvoiceLineDraft[] = [{ ...newLine(), purchaseNature: 'service', taxIds: [12] }]) {
  const fresh = ref<FinanceInvoiceWithholdingPreview | null>(null)
  const key = ref('scope:in_invoice:20')
  const draft = reactive({ lines })
  const scope = effectScope()
  const view = scope.run(() => useInvoiceWithholdingPrompt({ fresh, key, lines: () => draft.lines }))!
  return { fresh, key, draft, view, scope }
}

describe('useInvoiceWithholdingPrompt', () => {
  it('shows no control before any answer exists', () => {
    const { view } = setup()
    expect(view.control.value).toBeNull()
    expect(view.stale.value).toBe(false)
  })

  it('marks a line missing only from the answer to the request on screen', async () => {
    const { fresh, view, draft } = setup([{ ...newLine(), purchaseNature: 'service', taxIds: [7] }])
    fresh.value = prompt({ missing_line_indexes: [0] })
    await nextTick()
    expect(view.state(draft.lines[0]!, 0)).toBe('missing')
    expect(view.stale.value).toBe(false)

    // The next request is loading: the control stays, but the old "missing" mark is not carried over as a requirement.
    fresh.value = null
    await nextTick()
    expect(view.control.value?.options).toEqual(OPTIONS)
    expect(view.stale.value).toBe(true)
    expect(view.state(draft.lines[0]!, 0)).toBe('open')
  })

  it('keeps the control while a refused request has no answer, for the same vendor and company', async () => {
    const { fresh, view, draft } = setup()
    fresh.value = prompt()
    await nextTick()
    fresh.value = null
    await nextTick()
    expect(view.control.value).not.toBeNull()
    expect(view.state(draft.lines[0]!, 0)).toBe('covered')
  })

  it('drops the control when the vendor changes and the new answer has not arrived', async () => {
    const { fresh, key, view } = setup()
    fresh.value = prompt()
    await nextTick()
    fresh.value = null
    key.value = 'scope:in_invoice:21'
    await nextTick()
    expect(view.control.value).toBeNull()
    // Coming back to the first vendor does not resurrect the old answer either.
    key.value = 'scope:in_invoice:20'
    await nextTick()
    expect(view.control.value).toBeNull()
  })

  it('keeps a line that was prompted until a fresh answer decides, even after its withholding is removed', async () => {
    const line: InvoiceLineDraft = { ...newLine(), taxIds: [12] }
    const { fresh, view, draft } = setup([line])
    fresh.value = prompt()
    await nextTick()
    expect(view.state(draft.lines[0]!, 0)).toBe('covered')

    // The user switched to a category whose deducted tax is archived: the tax leaves the line and the old answer is gone.
    draft.lines[0]!.taxIds = []
    fresh.value = null
    await nextTick()
    expect(view.state(draft.lines[0]!, 0)).toBe('open')

    // The fresh answer decides: the line has no withholding now, so it is marked.
    fresh.value = prompt({ missing_line_indexes: [0] })
    await nextTick()
    expect(view.state(draft.lines[0]!, 0)).toBe('missing')
  })

  it('shows nothing when the last answer said the prompt does not apply', async () => {
    const { fresh, view, draft } = setup()
    fresh.value = prompt({ applicable: false, options: [] })
    await nextTick()
    fresh.value = null
    await nextTick()
    expect(view.state(draft.lines[0]!, 0)).toBeNull()
  })
})
