import type { FinancePaymentDetail } from '@liwan/contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { PAYMENTS_PATH, prefilledInvoiceIds } from './paymentModel'
import { usePaymentListPage } from './usePaymentListPage'

/**
 * What the payment create page needs: the payments list behind the panel, the panel's way back (the record the link
 * came from, or the list) and the documents `?invoice_ids=3,5` preselects. Draft payments open their detail page so
 * the caller can review intended allocations and approval actions; immediately posted payments return to the caller.
 */
export function usePaymentCreatePage(mode: 'register' | 'transfer' = 'register') {
  const route = useRoute()
  const { t } = useI18n()
  const { can } = useAccess()
  const backTo = computed(() => safeReturnTo(route.query.returnTo, PAYMENTS_PATH, ['/finance']))
  function saved(created?: FinancePaymentDetail) {
    if (created?.state === 'draft') {
      void navigateTo({ path: `${PAYMENTS_PATH}/${created.id}`, query: { returnTo: backTo.value } }, { replace: true })
      return
    }
    void navigateTo(backTo.value, { replace: true })
  }
  return reactive({
    list: usePaymentListPage(true),
    standalone: computed(() => mode === 'register' && route.query.kind === 'standalone'),
    title: computed(() => t(mode === 'transfer' ? 'financeDocuments.payments.transfer.title' : route.query.kind === 'standalone' ? 'financeDocuments.payments.standalone.title' : 'financeDocuments.payments.new')),
    backTo,
    invoiceIds: computed(() => prefilledInvoiceIds(route.query.invoice_ids)),
    allowed: computed(() => can('finance.payments.manage')),
    saved,
  })
}
