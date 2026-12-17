import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { ApiError } from '@/composables/useApi'
import {
  useFinancePayment,
  useFinancePaymentPost,
  useFinancePaymentTransition,
  useFinancePaymentUnallocate,
} from '@/composables/finance/useFinancePayments'
import { useFinanceSetup } from '@/composables/finance/useFinanceSetup'
import { FINANCE_APPROVAL_STATUS_TONE } from '../approvalErrors'
import { offeredMenuItems, readFinanceActions } from '../financeActions'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from '../invoices/invoiceErrors'
import { PAYMENTS_PATH, PAYMENT_STATE_TONE } from './paymentModel'

export type PaymentConfirmation = 'cancel' | 'reset-to-draft' | 'unallocate'

export function usePaymentRecord() {
  const route = useRoute()
  const { t } = useI18n()
  const { can } = useAccess()
  const hydrated = useHydrated()

  const id = computed(() => Number(route.params.id))
  const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
  const query = useFinancePayment(computed(() => (validId.value ? id.value : null)))
  const payment = computed(() => query.data.value)
  const setup = useFinanceSetup(() => can('finance.setup.read'))
  const companyCurrency = computed(() => setup.data.value?.company.currency)

  const backTo = computed(() => safeReturnTo(route.query.returnTo, PAYMENTS_PATH, [PAYMENTS_PATH, '/finance']))
  const actions = computed(() => (payment.value ? readFinanceActions(payment.value) : null))
  const title = computed(() => {
    const record = payment.value
    if (!record) return t('financeDocuments.payments.record')
    return record.name || `${t('financeDocuments.payments.draftNumber')} #${record.id}`
  })
  const error = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))

  const tags = computed<PageHeaderTag[]>(() => {
    const record = payment.value
    if (!record) return []
    return [
      statusTag({ tone: PAYMENT_STATE_TONE[record.state], label: t(`financeDocuments.payments.states.${record.state}`) }, 'finance-payment-state'),
      ...(record.approval.status !== 'not_required'
        ? [statusTag({ tone: FINANCE_APPROVAL_STATUS_TONE[record.approval.status], label: t(`finance.approval.status.${record.approval.status}`) }, 'finance-payment-approval-state')]
        : []),
      ...(record.partner ? [{ label: record.partner.name, kind: 'person' as const, icon: 'i-lucide-user', testId: 'finance-payment-partner' }] : []),
    ]
  })

  const editing = ref(false)
  const allocating = ref(false)
  const confirming = ref<PaymentConfirmation | null>(null)
  const actionError = ref('')

  watch(() => !actions.value?.can('edit') || payment.value?.approval.frozen, (blocked) => {
    if (blocked) editing.value = false
  })
  watch(() => !actions.value?.can('allocate'), (blocked) => {
    if (blocked) allocating.value = false
  })

  const postMutation = useFinancePaymentPost()
  const transition = useFinancePaymentTransition()
  const unallocate = useFinancePaymentUnallocate()
  const busy = computed(() => postMutation.isPending.value || transition.isPending.value || unallocate.isPending.value)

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

  const post = () => attempt(() => postMutation.mutateAsync(id.value))
  async function applyConfirmation() {
    const kind = confirming.value
    if (!kind) return
    if (kind === 'unallocate') await attempt(() => unallocate.mutateAsync(id.value))
    else await attempt(() => transition.mutateAsync({ id: id.value, action: kind }))
  }

  const menu = computed(() => {
    const set = actions.value
    if (!set) return []
    return offeredMenuItems(set, [
      ['allocate', { label: t('financeDocuments.payments.allocate.action'), icon: 'i-lucide-link', onSelect: () => { allocating.value = true; editing.value = false; confirming.value = null } }],
      ['unallocate', { label: t('financeDocuments.payments.unallocate.action'), icon: 'i-lucide-unlink', onSelect: () => { confirming.value = 'unallocate' } }],
      ['reset_to_draft', { label: t('financeDocuments.payments.resetToDraft'), icon: 'i-lucide-undo-2', onSelect: () => { confirming.value = 'reset-to-draft' } }],
      ['cancel', { label: t('financeDocuments.payments.cancel'), icon: 'i-lucide-ban', destructive: true, onSelect: () => { confirming.value = 'cancel' } }],
    ])
  })

  const CONFIRM_KEYS = {
    cancel: { title: 'financeDocuments.payments.cancelConfirm', hint: 'financeDocuments.payments.cancelHint', label: 'financeDocuments.payments.cancel', color: 'error' as const },
    'reset-to-draft': { title: 'financeDocuments.payments.resetConfirm', hint: 'financeDocuments.payments.resetHint', label: 'financeDocuments.payments.resetToDraft', color: 'warning' as const },
    unallocate: { title: 'financeDocuments.payments.unallocate.confirm', hint: 'financeDocuments.payments.unallocate.hint', label: 'financeDocuments.payments.unallocate.action', color: 'warning' as const },
  }

  const confirmation = computed(() => {
    const kind = confirming.value
    if (!kind) return null
    const cfg = CONFIRM_KEYS[kind]
    return {
      title: t(cfg.title, { name: title.value }),
      description: t(cfg.hint),
      confirmLabel: t(cfg.label),
      color: cfg.color,
    }
  })

  const pairedTo = computed(() => payment.value?.paired_payment
    ? { path: `${PAYMENTS_PATH}/${payment.value.paired_payment.id}`, query: { returnTo: backTo.value } }
    : null)

  return reactive({
    header: reactive({
      keepContent: computed(() => !!payment.value),
      title,
      tags,
      backTo,
      loading: query.isLoading,
      error,
    }),
    retry: () => { void query.refetch() },
    payment,
    companyCurrency,
    actions,
    menu,
    title,
    backTo,
    pairedTo,
    busy,
    posting: postMutation.isPending,
    hydrated,
    editing,
    allocating,
    confirming,
    confirmation,
    actionError,
    post,
    applyConfirmation,
  })
}

export type PaymentRecordState = ReturnType<typeof usePaymentRecord>
