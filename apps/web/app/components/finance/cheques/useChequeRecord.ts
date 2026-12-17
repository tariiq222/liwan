import type { FinanceChequeBounce } from '@liwan/contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { ApiError } from '@/composables/useApi'
import { useFinanceCheque, useFinanceChequeAction, useFinanceChequeBounce, useFinanceChequeMarkPrinted } from '@/composables/finance/useFinanceCheques'
import { offeredMenuItems, readFinanceActions } from '../financeActions'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from '../invoices/invoiceErrors'
import { CHEQUES_PATH, CHEQUE_STATUS_TONE, chequeTitle } from './chequeModel'

export type ChequeConfirmation = 'cancel' | 'reset-to-draft' | 'bounce' | 'mark-printed'

export function useChequeRecord() {
  const route = useRoute()
  const { t, locale } = useI18n()
  const { can } = useAccess()
  const hydrated = useHydrated()
  const id = computed(() => Number(route.params.id))
  const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
  const query = useFinanceCheque(computed(() => (validId.value ? id.value : null)))
  const cheque = computed(() => query.data.value)
  const backTo = computed(() => safeReturnTo(route.query.returnTo, CHEQUES_PATH, [CHEQUES_PATH, '/finance']))
  const actions = computed(() => (cheque.value ? readFinanceActions(cheque.value) : null))
  const title = computed(() => cheque.value ? chequeTitle(cheque.value, t('financeCheques.draftNumber')) : t('financeCheques.record'))
  const error = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
  const tags = computed<PageHeaderTag[]>(() => {
    const record = cheque.value
    if (!record) return []
    return [
      statusTag({ tone: CHEQUE_STATUS_TONE[record.cheque_status], label: t(`financeCheques.statuses.${record.cheque_status}`) }, 'finance-cheque-status'),
      statusTag({ tone: record.payment_type === 'inbound' ? 'info' : 'neutral', label: t(`financeCheques.directions.${record.payment_type}`) }, 'finance-cheque-direction'),
    ]
  })

  const editing = ref(false)
  const confirming = ref<ChequeConfirmation | null>(null)
  const bounceDate = ref(new Date().toLocaleDateString('en-CA'))
  const bounceReason = ref('')
  const printNumber = ref('')
  const actionError = ref('')
  const action = useFinanceChequeAction()
  const bounce = useFinanceChequeBounce()
  const printed = useFinanceChequeMarkPrinted()
  const busy = computed(() => action.isPending.value || bounce.isPending.value || printed.isPending.value)
  const pdfHref = computed(() => `/api/v1/finance/cheques/${id.value}/pdf?lang=${locale.value === 'en' ? 'en' : 'ar'}`)
  // The bounce reversal entry opens in the accounting journal when the caller may read entries; otherwise its name alone is shown.
  const bouncedMoveTo = computed(() => {
    const move = cheque.value?.bounced_move
    return move && can('finance.entries.read') ? { path: `/finance/accounting/entries/${move.id}`, query: { returnTo: backTo.value } } : null
  })

  watch(() => !actions.value?.can('edit'), (blocked) => { if (blocked) editing.value = false })

  async function attempt(work: () => Promise<unknown>) {
    if (!hydrated.value || busy.value) return false
    actionError.value = ''
    try {
      await work()
      confirming.value = null
      return true
    } catch (cause) {
      actionError.value = financeErrorMessage(cause, financeErrorKey, t)
      return false
    }
  }

  const post = () => attempt(() => action.mutateAsync({ id: id.value, action: 'post' }))
  async function applyConfirmation() {
    const kind = confirming.value
    if (!kind) return
    if (kind === 'bounce') {
      const body: FinanceChequeBounce = { bounce_date: bounceDate.value, reason: bounceReason.value.trim() }
      if (!body.bounce_date || !body.reason) {
        actionError.value = t('financeCheques.bounce.required')
        return
      }
      await attempt(() => bounce.mutateAsync({ id: id.value, body }))
      return
    }
    if (kind === 'mark-printed') {
      const number = printNumber.value.trim()
      if (number && !/^[0-9]{1,18}$/.test(number)) {
        actionError.value = t('financeCheques.form.errors.format')
        return
      }
      await attempt(() => printed.mutateAsync({ id: id.value, body: number ? { check_number: number } : {} }))
      return
    }
    await attempt(() => action.mutateAsync({ id: id.value, action: kind }))
  }

  const menu = computed(() => {
    const set = actions.value
    if (!set) return []
    return offeredMenuItems(set, [
      ['mark_printed', { label: t('financeCheques.actions.markPrinted'), icon: 'i-lucide-printer', onSelect: () => { confirming.value = 'mark-printed' } }],
      ['bounce', { label: t('financeCheques.actions.bounce'), icon: 'i-lucide-undo-2', onSelect: () => { confirming.value = 'bounce' } }],
      ['reset_to_draft', { label: t('financeCheques.actions.resetToDraft'), icon: 'i-lucide-undo-2', onSelect: () => { confirming.value = 'reset-to-draft' } }],
      ['cancel', { label: t('financeCheques.actions.cancel'), icon: 'i-lucide-ban', destructive: true, onSelect: () => { confirming.value = 'cancel' } }],
    ])
  })

  const confirmation = computed(() => {
    const kind = confirming.value
    if (!kind || kind === 'bounce' || kind === 'mark-printed') return null
    const keys = {
      cancel: { title: 'financeCheques.confirm.cancel', hint: 'financeCheques.confirm.cancelHint', label: 'financeCheques.actions.cancel', color: 'error' as const },
      'reset-to-draft': { title: 'financeCheques.confirm.reset', hint: 'financeCheques.confirm.resetHint', label: 'financeCheques.actions.resetToDraft', color: 'warning' as const },
    }[kind]
    return { title: t(keys.title, { name: title.value }), description: t(keys.hint), confirmLabel: t(keys.label), color: keys.color }
  })

  return reactive({
    header: reactive({ keepContent: computed(() => !!cheque.value), title, tags, backTo, loading: query.isLoading, error }),
    retry: () => { void query.refetch() },
    cheque,
    actions,
    menu,
    title,
    backTo,
    busy,
    posting: action.isPending,
    hydrated,
    editing,
    confirming,
    confirmation,
    bounceDate,
    bounceReason,
    printNumber,
    actionError,
    pdfHref,
    bouncedMoveTo,
    canRead: computed(() => can('finance.payments.read')),
    post,
    applyConfirmation,
  })
}

export type ChequeRecordState = ReturnType<typeof useChequeRecord>
