import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { ApiError } from '@/composables/useApi'
import { useDeleteFinanceChequeDeposit, useFinanceChequeDeposit, useFinanceChequeDepositAction } from '@/composables/finance/useFinanceCheques'
import { offeredMenuItems, readFinanceActions } from '../financeActions'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from '../invoices/invoiceErrors'
import { CHEQUE_DEPOSITS_PATH, CHEQUES_PATH, DEPOSIT_STATE_TONE } from './chequeModel'

export type DepositConfirmation = 'validate' | 'reset-to-draft' | 'delete'

export function useChequeDepositRecord() {
  const route = useRoute()
  const { t, locale } = useI18n()
  const { can } = useAccess()
  const hydrated = useHydrated()
  const id = computed(() => Number(route.params.id))
  const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
  const query = useFinanceChequeDeposit(computed(() => (validId.value ? id.value : null)))
  const deposit = computed(() => query.data.value)
  const backTo = computed(() => safeReturnTo(route.query.returnTo, CHEQUE_DEPOSITS_PATH, [CHEQUE_DEPOSITS_PATH, CHEQUES_PATH, '/finance']))
  const actions = computed(() => (deposit.value ? readFinanceActions(deposit.value) : null))
  const title = computed(() => deposit.value?.name || t('financeCheques.deposits.record'))
  const error = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
  const tags = computed(() => deposit.value ? [statusTag({ tone: DEPOSIT_STATE_TONE[deposit.value.state], label: t(`financeCheques.deposits.states.${deposit.value.state}`) }, 'finance-deposit-state')] : [])
  const editing = ref(false)
  const confirming = ref<DepositConfirmation | null>(null)
  const actionError = ref('')
  const action = useFinanceChequeDepositAction()
  const remove = useDeleteFinanceChequeDeposit()
  const busy = computed(() => action.isPending.value || remove.isPending.value)
  const pdfHref = computed(() => `/api/v1/finance/cheques/deposits/${id.value}/pdf?lang=${locale.value === 'en' ? 'en' : 'ar'}`)
  // The validated batch's journal entry opens in the accounting journal when the caller may read entries.
  const entryTo = computed(() => {
    const move = deposit.value?.move
    return move && can('finance.entries.read') ? { path: `/finance/accounting/entries/${move.id}`, query: { returnTo: backTo.value } } : null
  })

  watch(() => !actions.value?.can('edit'), (blocked) => { if (blocked) editing.value = false })

  async function applyConfirmation() {
    const kind = confirming.value
    if (!kind || !hydrated.value || busy.value) return
    actionError.value = ''
    try {
      if (kind === 'delete') {
        await remove.mutateAsync(id.value)
        await navigateTo(backTo.value, { replace: true })
        return
      }
      await action.mutateAsync({ id: id.value, action: kind })
      confirming.value = null
      editing.value = false
    } catch (cause) {
      actionError.value = financeErrorMessage(cause, financeErrorKey, t)
    }
  }

  const menu = computed(() => {
    const set = actions.value
    if (!set) return []
    return offeredMenuItems(set, [
      ['reset_to_draft', { label: t('financeCheques.actions.resetToDraft'), icon: 'i-lucide-undo-2', onSelect: () => { confirming.value = 'reset-to-draft' } }],
      ['delete', { label: t('financeCheques.deposits.delete'), icon: 'i-lucide-trash-2', destructive: true, onSelect: () => { confirming.value = 'delete' } }],
    ])
  })

  const confirmation = computed(() => {
    const kind = confirming.value
    if (!kind) return null
    if (kind === 'validate') {
      return { title: t('financeCheques.deposits.validateConfirm'), description: t('financeCheques.deposits.validateHint'), confirmLabel: t('financeCheques.deposits.validate'), color: 'warning' as const }
    }
    if (kind === 'reset-to-draft') {
      return { title: t('financeCheques.confirm.reset', { name: title.value }), description: t('financeCheques.deposits.resetHint'), confirmLabel: t('financeCheques.actions.resetToDraft'), color: 'warning' as const }
    }
    return { title: t('financeCheques.deposits.deleteConfirm'), description: t('financeCheques.deposits.deleteHint'), confirmLabel: t('financeCheques.deposits.delete'), color: 'error' as const }
  })

  return reactive({
    header: reactive({ keepContent: computed(() => !!deposit.value), title, tags, backTo, loading: query.isLoading, error }),
    retry: () => { void query.refetch() },
    deposit, actions, menu, confirmation, title, backTo, busy, hydrated, editing, confirming, actionError, pdfHref, entryTo, applyConfirmation,
  })
}

export type ChequeDepositRecordState = ReturnType<typeof useChequeDepositRecord>
