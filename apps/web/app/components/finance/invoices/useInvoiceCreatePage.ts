import { FinancePurchaseNatureSchema } from '@liwan/contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { queryText } from '@/utils/routeQuery'
import { INVOICE_KINDS, invoiceRecordPath, type FinanceMoveType } from './invoiceKinds'
import { emptyInvoiceDraft, offersPurchaseNature, type InvoiceFormDraft } from './invoiceLines'
import { useInvoiceListPage } from './useInvoiceListPage'

/**
 * What a document's route-backed create page needs: the list that stays behind the panel (its header hidden), the
 * panel title and its way back, optional prefilled draft from query parameters (such as customs VAT follow-up),
 * and where a saved draft goes: its record page, carrying the same list origin.
 */
export function useInvoiceCreatePage(moveType: FinanceMoveType) {
  const route = useRoute()
  const { t } = useI18n()
  const { can } = useAccess()
  const kind = INVOICE_KINDS[moveType]
  const backTo = computed(() => safeReturnTo(route.query.returnTo, kind.listPath, [kind.listPath]))
  const initial = computed<InvoiceFormDraft | undefined>(() => {
    if (!offersPurchaseNature(moveType)) return undefined
    const parsedNature = FinancePurchaseNatureSchema.safeParse(queryText(route.query.purchase_nature))
    const refText = queryText(route.query.ref)
    if (!parsedNature.success && !refText) return undefined
    const draft = emptyInvoiceDraft()
    if (parsedNature.success && draft.lines[0]) draft.lines[0].purchaseNature = parsedNature.data
    if (refText) draft.ref = refText
    return draft
  })
  function saved(id: number) {
    void navigateTo({ path: invoiceRecordPath(moveType, id), query: { returnTo: backTo.value } }, { replace: true })
  }
  return reactive({
    list: useInvoiceListPage(moveType, true),
    title: t(`financeDocuments.kinds.${moveType}.new`),
    backTo,
    initial,
    allowed: computed(() => can('finance.invoices.manage')),
    saved,
  })
}
