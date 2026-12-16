import { useKpiVisibility } from '@liwan/ui/app/composables/useKpiVisibility'
import { useFinanceChequeSummary, useFinanceCheques } from '@/composables/finance/useFinanceCheques'
import { useListFilterQuery, useListLocation } from '../invoices/listLocation'
import { CHEQUES_PATH, chequeFiltersFromQuery, chequeKpiTiles, chequeListParams, chequeSummaryParams } from './chequeModel'

/** The heading of the cheques page: title, count, KPI strip and the create link carrying the list's filters. */
export function useChequeListPage(background = false) {
  const { t } = useI18n()
  const { can } = useAccess()
  const kpis = useKpiVisibility()
  const filterQuery = useListFilterQuery(CHEQUES_PATH, background)
  const filters = computed(() => chequeFiltersFromQuery(filterQuery.value))
  const allowed = computed(() => can('finance.payments.read'))
  const query = useFinanceCheques(() => chequeListParams(filters.value), allowed)
  const summary = useFinanceChequeSummary(() => chequeSummaryParams(filters.value), () => allowed.value && kpis.shown.value && !background)
  const location = useListLocation(CHEQUES_PATH, background)
  const total = computed(() => query.data.value?.total ?? 0)
  const tags = computed(() => query.data.value ? [{ label: t('financeDocuments.countTag', { count: total.value }, total.value), kind: 'count' as const }] : [])
  const createTo = computed(() => can('finance.payments.manage') ? { path: `${CHEQUES_PATH}/new`, query: { returnTo: location.value } } : undefined)
  return reactive({
    title: t('financeCheques.title'),
    tags,
    createTo,
    createLabel: t('financeCheques.new'),
    createTestId: 'finance-cheque-new',
    hideHeader: background,
    filters,
    summary,
    kpis: reactive({
      shown: kpis.shown,
      loading: summary.isLoading,
      error: summary.error,
      label: t('financeCheques.kpi.label'),
      tiles: computed(() => chequeKpiTiles(filters.value, summary.data.value, t)),
    }),
  })
}
