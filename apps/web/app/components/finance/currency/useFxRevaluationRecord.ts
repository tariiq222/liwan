import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { statusTag, type PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { ApiError } from '@/composables/useApi'
import { useFinanceFxRevaluation } from '@/composables/finance/useFinanceFxRevaluations'
import { queryPositiveInt } from '@/utils/routeQuery'
import { FX_PAGE_SIZE, FX_REVALUATIONS_PATH, FX_STATE_TONE, pageOf } from './currencyModel'

/**
 * The state of one revaluation's record page: the run with one page of its basis lines (`?page=`), its totals, and the
 * heading props of SharedRecordPage (date, state and staleness tags, back link to the list with its query). Cancelling
 * needs `finance.currency.manage` and `finance.entries.post`, and the server's `can_cancel` (the latest run, its day open).
 */
export function useFxRevaluationRecord() {
  const route = useRoute()
  const router = useRouter()
  const { t } = useI18n()
  const { can } = useAccess()
  const allowed = computed(() => can('finance.currency.read'))
  const id = computed(() => queryPositiveInt(route.params.id))
  const page = computed(() => pageOf(route.query.page, FX_PAGE_SIZE))
  const query = useFinanceFxRevaluation(id, page, allowed)
  const run = computed(() => query.data.value ?? null)
  const backTo = computed(() => safeReturnTo(route.query.returnTo, FX_REVALUATIONS_PATH, [FX_REVALUATIONS_PATH]))
  const error = computed(() => query.error.value ?? (id.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
  const totals = computed(() => run.value ? { gain: run.value.gain, loss: run.value.loss, net: run.value.gain - run.value.loss } : null)
  const canCancel = computed(() => !!run.value?.can_cancel && can('finance.currency.manage') && can('finance.entries.post'))

  const tags = computed<PageHeaderTag[]>(() => {
    const record = run.value
    if (!record) return []
    return [
      statusTag({ tone: FX_STATE_TONE[record.state], label: t(`financeCurrency.fx.states.${record.state}`) }, 'finance-fx-state'),
      ...(record.stale ? [statusTag({ tone: 'warning', label: t('financeCurrency.fx.stale') }, 'finance-fx-stale')] : []),
    ]
  })

  return reactive({
    header: reactive({
      keepContent: computed(() => !!run.value),
      title: computed(() => run.value ? t('financeCurrency.fx.recordTitle', { date: run.value.date }) : t('financeCurrency.fx.recordKind')),
      tags,
      backTo,
      backLabel: t('financeCurrency.fx.title'),
      loading: query.isLoading,
      error: computed(() => allowed.value ? error.value : new ApiError(403, 'forbidden', t('financeCurrency.forbidden'))),
    }),
    retry: () => { void query.refetch() },
    run,
    totals,
    canCancel,
    cancelling: ref(false),
    linesPage: computed(() => Math.floor(page.value.offset / FX_PAGE_SIZE) + 1),
    linesLoading: computed(() => query.isFetching.value),
    setLinesPage: (value: number) => router.replace({ path: route.path, query: { ...route.query, page: value > 1 ? String(value) : undefined } }),
  })
}

export type FxRevaluationRecordState = ReturnType<typeof useFxRevaluationRecord>
