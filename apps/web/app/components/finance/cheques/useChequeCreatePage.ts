import type { FinanceCheque } from '@liwan/contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { CHEQUES_PATH } from './chequeModel'
import { useChequeListPage } from './useChequeListPage'

/** The list behind the create panel, the way back, and where a saved cheque opens. */
export function useChequeCreatePage() {
  const route = useRoute()
  const { t } = useI18n()
  const { can } = useAccess()
  const backTo = computed(() => safeReturnTo(route.query.returnTo, CHEQUES_PATH, ['/finance']))
  function saved(created: Pick<FinanceCheque, 'id'>) {
    void navigateTo({ path: `${CHEQUES_PATH}/${created.id}`, query: { returnTo: backTo.value } }, { replace: true })
  }
  return reactive({
    list: useChequeListPage(true).header,
    title: computed(() => t('financeCheques.new')),
    backTo,
    allowed: computed(() => can('finance.payments.manage')),
    saved,
  })
}
